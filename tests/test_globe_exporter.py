"""Tests for the export module (static/js/exporter.js, task B13) and its playback hook.

Runs under Node's `vm` with the DOM stub and fake Cesium from tests/globe_vm.py. The
export answers come from the real server routes over a temporary archive, so the
browser module is held to the server's contract (headers included). Skips when
Node is missing.
"""

from __future__ import annotations

import json
import time

import pytest
from fastapi.testclient import TestClient

import sda.aviation as av
import sda.routes.worldview as wv
from sda import trackstore
from sda.api import app
from tests.globe_vm import NODE, run_scenarios, value

needs_node = pytest.mark.skipif(NODE is None, reason="node is not installed")


def _answer(c: TestClient, path: str) -> dict:
    r = c.get(path)
    return {"status": r.status_code, "body": r.text,
            "headers": {k.lower(): v for k, v in r.headers.items()}}


def _answers(tmp, monkeypatch) -> dict:
    monkeypatch.setenv(trackstore.DIR_ENV, str(tmp))
    trackstore.reset()
    av.reset_state()
    monkeypatch.setattr(wv, "_FLIGHTS_CACHE", None)
    now = int(time.time())
    av.ingest({"ac": [
        {"hex": "3c6444", "lat": 50.0, "lon": 8.0, "dbFlags": 0, "alt_baro": 30000,
         "flight": "DLH1"},
        {"hex": "3c6555", "lat": 51.0, "lon": 9.0, "dbFlags": 8, "alt_baro": 30000},
    ]}, now_s=now)
    s = trackstore.store()
    assert s is not None
    s.import_rows("ac", [{"hex": "3c6444", "t": now - 600 + 60 * i, "lat": 50.0 + i * 0.01,
                          "lon": 8.0, "alt_m": 10000.0, "spd": 450.0, "hdg": 0.0}
                         for i in range(5)], src="adsb.lol")
    s.flush()
    c = TestClient(app)
    out = {
        "track": _answer(c, f"/api/export/track/ac/3c6444?format=kml&start={now - 3600}"),
        "private": _answer(c, "/api/export/track/ac/3c6555?format=kml"),
        "view": _answer(c, "/api/export/view?layers=aircraft&south=40&west=0&north=60"
                           "&east=20&format=geojson"),
        "hour": _answer(c, f"/api/export/tracks?kind=ac&start={now - 3600}&end={now}"
                           "&format=gpx"),
        "bad": _answer(c, "/api/export/view?layers=cameras"),
        "now": now,
    }
    trackstore.reset()
    av.reset_state()
    return out


def _extra(a: dict) -> str:
    return r"""
var ANSWERS = """ + json.dumps(a) + r""";
var SAVED = [];
function pick(url) {
  if (url.indexOf('/api/export/track/ac/3c6555') === 0) return ANSWERS['private'];
  if (url.indexOf('/api/export/track/ac/') === 0) return ANSWERS['track'];
  if (url.indexOf('/api/export/view?layers=cameras') === 0) return ANSWERS['bad'];
  if (url.indexOf('/api/export/view') === 0) return ANSWERS['view'];
  if (url.indexOf('/api/export/tracks') === 0) return ANSWERS['hour'];
  return null;
}
var baseFetch = fetch;
fetch = function (url) {
  var a = pick(String(url));
  if (!a) return baseFetch(url);
  REQUESTS.push(String(url));
  return Promise.resolve({ ok: a.status < 400, status: a.status,
    headers: { get: function (k) { var v = a.headers[String(k).toLowerCase()];
      return v === undefined ? null : v; } },
    json: function () { return Promise.resolve(JSON.parse(a.body)); },
    text: function () { return Promise.resolve(a.body); } });
};
this.fetch = fetch;
window.fetch = fetch;
var v = makeViewer();
var ctx = { viewer: v, mount: new El('div'), api: '',
  getVisibleLayers: function () { return ['flights', 'satellites', 'conflict']; } };
function texts(root) { return all(root).map(function (n) { return n._text; })
  .filter(function (s) { return s; }); }
function boxes() { return byTag(ctx.mount, 'INPUT').filter(function (i) {
  return i.attrs.type === 'checkbox'; }); }
"""


def _scenarios(now: int) -> dict:
    return {
        "pure": r"""
          var E = SDAExport;
          return { track: E.trackUrl('ac', '3c6444', 'gpx', 10.4, 20.2),
            trackBad: E.trackUrl('sat', '25544', 'shp'),
            archive: E.archiveUrl('ship', 1, 2, { south: -1, west: 170, north: 1, east: -170 },
              'csv'),
            view: E.viewUrl(['aircraft', 'quakes'], { south: 1, west: 2, north: 3, east: 4 },
              'geojson'),
            visible: E.layersFromVisible(['maritime', 'flights', 'military', 'satellites',
              'quakes']),
            notes: E.parseNotes('["a", "b"]'), notesBad: E.parseNotes('nope'),
            name: E.fileName('attachment; filename="vantage-x.kml"', 'f.kml'),
            nameMissing: E.fileName(null, 'f.kml'),
            one: E.summary(1, 'a.kml', ['x']), none: E.summary(0, 'a.kml', ['why']),
            world: E.viewBox(undefined),
            facing: E.viewBox(undefined, { latitude: 10 * Math.PI / 180,
              longitude: 170 * Math.PI / 180, height: 9.0e6 }),
            whole: E.viewBox({ west: -Math.PI, south: -Math.PI / 2, east: Math.PI,
              north: Math.PI / 2 }, { latitude: 0, longitude: 0, height: 9.0e6 }),
            pole: E.viewBox(undefined, { latitude: 80 * Math.PI / 180, longitude: 0,
              height: 9.0e6 }) };
        """,
        "panel_and_view": r"""
          SDAExport._setSaver(function (data, name, type) {
            SAVED.push({ name: name, type: type, size: String(data).length }); });
          SDAExport.init(ctx);
          var ticked = boxes().filter(function (b) { return b.checked; }).length;
          var r = await SDAExport.exportView();
          var shown = texts(ctx.mount).join(' | ');
          boxes().forEach(function (b) { b.checked = false; });
          var empty = await SDAExport.exportView();
          return { ticked: ticked, result: r, saved: SAVED,
            asked: REQUESTS.filter(function (u) { return u.indexOf('/api/export/view') === 0; }),
            shown: shown, text: texts(ctx.mount).join(' | '), empty: empty };
        """,
        "card_rows": r"""
          SDAExport._setSaver(function (data, name) { SAVED.push(name); });
          SDAExport.init(ctx);
          var card = new El('div');
          var row = SDAExport.attach(card, 'ac', '3c6444');
          buttonNamed(card, 'EXPORT TRACK').fire('click');
          await settle();
          var priv = new El('div');
          SDAExport.attach(priv, 'ac', '3c6555');
          buttonNamed(priv, 'EXPORT TRACK').fire('click');
          await settle();
          var none = SDAExport.attach(new El('div'), 'bus', '1');
          return { made: !!row, saved: SAVED, note: texts(card).join(' | '),
            privNote: texts(priv).join(' | '), none: none };
        """,
        "satellite_row": r"""
          SDAExport._setSaver(function (data, name) { SAVED.push(name); });
          SDAExport.init(ctx);
          var btn = buttonNamed(ctx.mount, 'EXPORT PATH (NEXT 3 H)');
          var before = !!btn.disabled;
          SDAExport.selectSatellite(25544, 'ISS (ZARYA)');
          btn.fire('click');
          await settle();
          return { before: before, after: !!btn.disabled,
            asked: REQUESTS.filter(function (u) {
              return u.indexOf('/api/export/track/sat/') === 0; }),
            label: texts(ctx.mount).filter(function (s) { return /^Satellite:/.test(s); }) };
        """,
        "playback_hook": r"""
          SDAExport._setSaver(function (data, name) { SAVED.push(name); });
          route('/api/tracks/span', { enabled: true, span: { ac: [""" + str(now - 3600) + ", "
        + str(now) + r"""] }, ac: [""" + str(now - 3600) + ", " + str(now) + r"""],
            ship: null, bytes: 1, max_bytes: 10, notes: [] });
          SDAPlayback.init(ctx);
          SDAExport.init({ viewer: v, mount: new El('div'), api: '' });
          var card = new El('div');
          SDAPlayback.attachTrack(card, 'ac', '3c6444');
          var labels = byTag(card, 'BUTTON').map(function (b) { return b._text; });
          buttonNamed(card, 'EXPORT TRACK').fire('click');
          await settle();
          return { labels: labels, saved: SAVED.slice() };
        """,
        "static_copy": r"""
          SDAExport.init({ viewer: v, mount: ctx.mount, api: '', isStatic: true });
          var card = new El('div');
          SDAExport.attach(card, 'ship', '244660000');
          buttonNamed(card, 'EXPORT TRACK').fire('click');
          await settle();
          return { note: texts(card).join(' | '),
            asked: REQUESTS.filter(function (u) {
              return u.indexOf('/api/export') === 0; }).length };
        """,
    }


@pytest.fixture(scope="module")
def results(tmp_path_factory):
    if NODE is None:
        pytest.skip("node is not installed")
    tmp = tmp_path_factory.mktemp("exporter")
    with pytest.MonkeyPatch.context() as mp:
        answers = _answers(tmp / "archive", mp)
    return run_scenarios(tmp / "vm", ["playback.js", "exporter.js"],
                         _scenarios(answers["now"]), _extra(answers))


@needs_node
def test_pure_helpers(results):
    got = value(results, "pure")
    assert got["track"] == "/api/export/track/ac/3c6444?format=gpx&start=10&end=21"
    assert got["trackBad"] == "/api/export/track/sat/25544?format=kml"
    assert got["archive"] == ("/api/export/tracks?kind=ship&start=1&end=2&south=-1&west=170"
                              "&north=1&east=-170&format=csv")
    assert got["view"] == ("/api/export/view?layers=aircraft%2Cquakes&south=1&west=2&north=3"
                           "&east=4&format=geojson")
    assert got["visible"] == ["aircraft", "vessels", "quakes"]
    assert got["notes"] == ["a", "b"] and got["notesBad"] == []
    assert got["name"] == "vantage-x.kml" and got["nameMissing"] == "f.kml"
    assert got["one"] == "1 feature saved as a.kml. x"
    assert got["none"] == "Nothing to save. why"
    assert got["world"] == {"south": -90, "west": -180, "north": 90, "east": 180}
    # Whole globe on screen: the horizon box around the camera, across 180 here.
    f = got["facing"]
    assert f["south"] == pytest.approx(-55.513, abs=0.002)
    assert f["north"] == pytest.approx(75.513, abs=0.002)
    assert f["west"] == pytest.approx(104.487, abs=0.002)
    assert f["east"] == pytest.approx(-124.487, abs=0.002)
    assert got["whole"]["west"] == pytest.approx(-65.513, abs=0.002)
    assert got["pole"]["west"] == -180 and got["pole"]["east"] == 180


@needs_node
def test_view_export_saves_and_says_what_was_withheld(results):
    got = value(results, "panel_and_view")
    assert got["ticked"] == 2  # aircraft (flights) and conflict were on the page
    assert got["result"]["saved"] is True and got["result"]["count"] == 1
    assert got["saved"][0]["name"].endswith(".geojson")
    assert got["saved"][0]["type"].startswith("application/geo+json")
    assert "1 aircraft withheld at their owners' request" in got["result"]["notes"]
    assert "1 aircraft withheld at their owners' request" in got["shown"]
    assert "Tick at least one layer." in got["text"]
    assert got["empty"] is None
    assert len(got["asked"]) == 1


@needs_node
def test_card_export_and_private_aircraft(results):
    got = value(results, "card_rows")
    assert got["made"] is True and got["none"] is None
    assert len(got["saved"]) == 1 and got["saved"][0].endswith(".kml")
    assert "1 feature saved as" in got["note"]
    assert "Nothing to save. 1 aircraft withheld at their owners' request" in got["privNote"]


@needs_node
def test_satellite_row(results):
    got = value(results, "satellite_row")
    assert got["before"] is True and got["after"] is False
    assert got["asked"] == ["/api/export/track/sat/25544?format=kml"]
    assert got["label"] == ["Satellite: ISS (ZARYA)"]


@needs_node
def test_playback_track_box_gets_export(results):
    got = value(results, "playback_hook")
    assert "TRACK (LAST 24 H)" in got["labels"] and "EXPORT TRACK" in got["labels"]
    assert len(got["saved"]) == 1


@needs_node
def test_static_copy_says_why(results):
    got = value(results, "static_copy")
    assert "Export needs the Vantage server" in got["note"]
    assert got["asked"] == 0
