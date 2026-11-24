"""Tests for the playback module (static/js/playback.js, Task B2).

Runs under Node's `vm` with the DOM stub and fake Cesium from tests/globe_vm.py plus a
fake point collection. The span, snapshot, track and GPS-hour answers come from the
real server routes over a temporary archive, so the browser module is held to the
server's contract. Skips when Node is missing.
"""

from __future__ import annotations

import json

import pytest
from fastapi.testclient import TestClient

import sda.aviation as av
from sda import trackstore
from sda.api import app
from tests.globe_vm import JS_DIR, NODE, run_scenarios, value

MODULE = JS_DIR / "playback.js"
needs_node = pytest.mark.skipif(NODE is None, reason="node is not installed")
T0 = 1_795_392_000


def _answers(tmp, monkeypatch) -> dict:
    monkeypatch.setenv(trackstore.DIR_ENV, str(tmp))
    trackstore.reset()
    av.reset_state()
    t = T0 + 3600
    trackstore.record_aircraft(
        [{"hex": "4ca7b4", "t": t - 3600 + i * 60, "lat": 53.0 + i * 0.01, "lon": -6.0,
          "alt_m": 300.0 * i, "spd": 250.0 + i, "hdg": 0.0, "ground": i == 0}
         for i in range(60)])
    trackstore.record_aircraft([{"hex": "3c6444", "t": t - 30, "lat": 50.0, "lon": 8.0,
                                 "alt_m": 11000.0, "spd": 460.0, "hdg": 90.0}])
    trackstore.record_ships([{"mmsi": "244123000", "t": t - 20, "lat": 51.9, "lon": 4.0,
                              "sog_kn": 12.5, "hdg": 270.0}])
    trackstore.record_gps(t - 600, [{"id": "1,2", "lat": 50.0, "lon": 8.0, "aircraft": 9,
                                     "degraded": 3, "pct": 22.2, "level": "high",
                                     "boundary": [[7, 49], [9, 49], [9, 51], [7, 51]]}])
    c = TestClient(app)
    out = {
        "span": c.get("/api/tracks/span").json(),
        "snap_ac": c.get(f"/api/tracks/snapshot?kind=ac&t={t}").json(),
        "snap_ship": c.get(f"/api/tracks/snapshot?kind=ship&t={t}").json(),
        "track": c.get(f"/api/tracks/ac/4ca7b4?start={t - 86400}&end={t}").json(),
        "gps": c.get(f"/api/aviation/gps-interference?at={t - 600}").json(),
        "t": t,
    }
    av.ingest({"ac": [{"hex": "a00001", "lat": 50.0, "lon": 8.0, "dbFlags": 8,
                       "alt_baro": 30000}], "now": t * 1000}, now_s=t)
    out["track_private"] = c.get("/api/tracks/ac/a00001").json()
    monkeypatch.delenv(trackstore.DIR_ENV)
    trackstore.reset()
    out["span_off"] = c.get("/api/tracks/span").json()
    av.reset_state()
    return out


EXTRA = r"""
function PointPrimitiveCollection() { this.list = []; this.show = true; }
PointPrimitiveCollection.prototype.add = function (o) {
  var p = { position: o.position, id: o.id, show: true, pixelSize: o.pixelSize, color: null };
  this.list.push(p); return p; };
PointPrimitiveCollection.prototype.remove = function (p) {
  var at = this.list.indexOf(p); if (at >= 0) this.list.splice(at, 1); return at >= 0; };
PointPrimitiveCollection.prototype.removeAll = function () { this.list = []; };
Cesium.PointPrimitiveCollection = PointPrimitiveCollection;

var LIVE = { ac: [], ships: [] };
window.SDAAircraftCard = { setVisible: function (on) { LIVE.ac.push(on); } };
var SHIPS_ON = true;
window.SDAMaritime = { isEnabled: function () { return SHIPS_ON; },
  setEnabled: function (on) { SHIPS_ON = on; LIVE.ships.push(on); } };
var CARDS = [];
var v = makeViewer();
var ctx = { viewer: v, mount: new El('div'), api: '',
  showInfoCard: function (c) { CARDS.push(c); },
  getVisibleLayers: function () { return ['flights', 'satellites']; } };
function pts() { return v.scene.primitives.list[0]; }
function texts(root) { return all(root).map(function (n) { return n._text; })
  .filter(function (s) { return s; }); }
function dsNamed(name) {
  return v.dataSources.list.filter(function (d) { return d.name === name; })[0];
}
"""


def _scenarios(a: dict) -> dict:
    j = json.dumps
    routes = (
        f"route('/api/tracks/span', {j(a['span'])});"
        f"route('/api/tracks/snapshot?kind=ac', {j(a['snap_ac'])});"
        f"route('/api/tracks/snapshot?kind=ship', {j(a['snap_ship'])});"
        f"route('/api/tracks/ac/4ca7b4', {j(a['track'])});"
        f"route('/api/tracks/ac/a00001', {j(a['track_private'])});"
        f"route('/api/aviation/gps-interference', {j(a['gps'])});"
    )
    t = a["t"]
    return {
        "speed_steps": r"""
          var P = SDAPlayback;
          var seq = [1]; for (var i = 0; i < 4; i++) seq.push(P.nextSpeed(seq[seq.length - 1]));
          return { speeds: P.SPEEDS, seq: seq, adv: [P.advance(1000, 0.25, 1),
            P.advance(1000, 0.25, 600), P.advance(1000, 2, 60)],
            gaps: P.SPEEDS.map(P.fetchGap) };
        """,
        "altitude_colour_ramp": r"""
          var P = SDAPlayback;
          return { none: P.altColor(null, false), ground: P.altColor(5000, true),
            zero: P.altColor(0, false), neg: P.altColor(-50, false),
            mid: P.altColor(750, false), a4500: P.altColor(4500, false),
            a9000: P.altColor(9000, false), top: P.altColor(12000, false),
            above: P.altColor(20000, false),
            slow: P.speedColor(0.2), fast: P.speedColor(30), nan: P.speedColor(null) };
        """,
        "segments_and_reckoning": r"""
          var P = SDAPlayback;
          var pts = [{ t: 0, lat: 0, lon: 0, alt_m: 0, ground: true },
            { t: 60, lat: 0, lon: 0.1, alt_m: 100 }, { t: 120, lat: 0, lon: 0.2, alt_m: 120 },
            { t: 180, lat: 0, lon: 0.3, alt_m: 11000 },
            { t: 5000, lat: 0, lon: 1, alt_m: 11000 },
            { t: 5060, lat: 0, lon: 1.1, alt_m: 11000 }];
          var segs = P.segments(pts, P.trackColor('altitude'));
          var ship = P.segments([{ t: 0, lat: 0, lon: 0, spd: 11.2 }, { t: 60, lat: 0, lon: 0.1,
            spd: 12.4 }, { t: 120, lat: 0, lon: 0.2, spd: 0.1 }], P.trackColor('speed'));
          var dr = P.deadReckon({ lat: 0, lon: 0, spd: 600, hdg: 90 }, 60);
          var capped = P.deadReckon({ lat: 0, lon: 0, spd: 600, hdg: 90 }, 6000);
          var still = P.deadReckon({ lat: 1, lon: 2, spd: 600, hdg: 90, ground: true }, 60);
          return { ship: ship.map(function (s) { return [s.color, s.points.length]; }),
            n: segs.length, lens: segs.map(function (s) { return s.points.length; }),
            colors: segs.map(function (s) { return s.color; }), dr: dr, capped: capped,
            still: still, utc: P.fmtUtc(1795392000), parsed: P.parseUtc('2026-11-23T01:30'),
            bad: P.parseUtc('soon'), box: P.viewBox({ west: 3, south: -0.5, east: -3,
              north: 0.5 }) };
        """,
        "playback_flow": routes + r"""
          SDAPlayback.init(ctx);
          await settle();
          var status = texts(ctx.mount).join(' | ');
          SDAPlayback.start(""" + str(t) + r""");
          await settle();
          var st = SDAPlayback.state();
          var ids = pts().list.map(function (p) { return p.id.type; }).sort();
          var colors = pts().list.map(function (p) { return p.color && p.color.css; }).sort();
          var ship = pts().list.filter(function (p) { return p.id.type === 'vessel'; })[0];
          var plane = pts().list.filter(function (p) { return p.id.icao24 === '4ca7b4'; })[0];
          var dateShown = byTag(ctx.mount, 'INPUT').filter(function (i) {
            return i.attrs.type === 'datetime-local'; })[0].value;
          function snaps() {
            return REQUESTS.filter(function (r) { return r.indexOf('/snapshot?') >= 0; }).length;
          }
          var snapsBefore = snaps();
          v.camera.moveEnd.raiseEvent();
          await new Promise(function (r) { setTimeout(r, 400); });
          await settle();
          var refetched = snaps() - snapsBefore;
          plane.id.sdaPick();
          await settle();
          var trackDs = dsNamed('sda-playback-track');
          var lines = trackDs.entities.values;
          var counted = texts(ctx.mount).filter(function (s) { return /aircraft and/.test(s); });
          var speedBtn = buttonNamed(ctx.mount, '1x');
          speedBtn.fire('click'); speedBtn.fire('click');
          var speedNow = SDAPlayback.state().speed;
          buttonNamed(ctx.mount, 'LIVE').fire('click');
          return { status: status, on: st.on, objects: st.objects, ids: ids, colors: colors,
            live: LIVE, shipsOn: SHIPS_ON, card: CARDS[0], lines: lines.length,
            lineType: lines[0].properties.type, lineRows: lines[0].properties.detail_rows,
            counted: counted, speedNow: speedNow, after: SDAPlayback.state(),
            left: pts().list.length, shipPick: typeof ship.id.sdaPick, dateShown: dateShown,
            refetched: refetched };
        """,
        "gps_hour": routes + r"""
          SDAPlayback.init(ctx);
          await settle();
          var boxes = byTag(ctx.mount, 'INPUT').filter(function (i) {
            return i.attrs.type === 'checkbox'; });
          boxes[2].checked = true;
          SDAPlayback.start(""" + str(t) + r""");
          await settle();
          var ds = dsNamed('sda-playback-gps');
          var e = ds.entities.values[0];
          var n = ds.entities.values.length;
          SDAPlayback.stop();
          return { n: n, type: e.properties.type,
            rows: e.properties.detail_rows, after: ds.entities.values.length,
            asked: REQUESTS.filter(function (r) { return r.indexOf('gps-interference?at=') >= 0; })
              .length };
        """,
        "card_track_button": routes + r"""
          SDAPlayback.init(ctx);
          await settle();
          var card = new El('div');
          SDAPlayback.attachTrack(card, 'ac', '4ca7b4');
          buttonNamed(card, 'TRACK (LAST 24 H)').fire('click');
          await settle();
          var drawn = dsNamed('sda-playback-track').entities.values.length;
          var note = texts(card).join(' | ');
          var priv = new El('div');
          SDAPlayback.attachTrack(priv, 'ac', 'a00001');
          buttonNamed(priv, 'TRACK (LAST 24 H)').fire('click');
          await settle();
          var none = SDAPlayback.attachTrack(new El('div'), 'bus', '1');
          return { drawn: drawn, note: note, privNote: texts(priv).join(' | '),
            privDrawn: dsNamed('sda-playback-track').entities.values.length, none: none };
        """,
        "archive_off": (
            f"route('/api/tracks/span', {j(a['span_off'])});" + r"""
          SDAPlayback.init(ctx);
          await settle();
          var started = SDAPlayback.start(1795392000);
          var go = buttonNamed(ctx.mount, 'GO');
          return { text: texts(ctx.mount).join(' | '), started: started,
            disabled: !!go.disabled, live: LIVE };
        """),
    }


@pytest.fixture(scope="module")
def results(tmp_path_factory):
    if NODE is None:
        pytest.skip("node is not installed")
    tmp = tmp_path_factory.mktemp("playback")
    with pytest.MonkeyPatch.context() as mp:
        answers = _answers(tmp / "archive", mp)
    return run_scenarios(tmp / "vm", ["playback.js"], _scenarios(answers), EXTRA)


@needs_node
def test_speed_steps(results):
    got = value(results, "speed_steps")
    assert got["speeds"] == [1, 10, 60, 600]
    assert got["seq"] == [1, 10, 60, 600, 1]
    assert got["adv"] == [1000.25, 1150, 1120]
    assert got["gaps"] == [30, 30, 60, 600]


@needs_node
def test_altitude_colour_ramp(results):
    ramp = value(results, "altitude_colour_ramp")
    assert ramp["none"] == ramp["ground"] == "#8a8f98"
    assert ramp["zero"] == ramp["neg"] == "#ff6a00"
    assert ramp["mid"] == "#ff9d00"  # halfway from orange (ff6a00) to yellow (ffd000)
    assert ramp["a4500"] == "#5ee35e" and ramp["a9000"] == "#2ec4ff"
    assert ramp["top"] == ramp["above"] == "#b366ff"
    assert ramp["slow"] == ramp["nan"] == "#8a8f98" and ramp["fast"] == "#b366ff"


@needs_node
def test_segments_and_dead_reckoning(results):
    seg = value(results, "segments_and_reckoning")
    # 100 m and 120 m share the 0 km band; 11 km is another; a 20 min gap starts afresh.
    assert seg["lens"] == [3, 2, 2]
    assert seg["colors"][0] == "#ff6a00" and seg["colors"][1] == seg["colors"][2] == "#8785ff"
    # 11.2 and 12.4 kn share the 12 kn band; under 0.5 kn is grey.
    assert seg["ship"] == [[seg["ship"][0][0], 2], ["#8a8f98", 2]]
    assert seg["dr"][0] == pytest.approx(0, abs=1e-9)
    assert seg["dr"][1] == pytest.approx(10 / 60, rel=1e-3)  # 600 kn for 60 s = 10 NM
    assert seg["capped"][1] == pytest.approx(20 / 60, rel=1e-3)
    assert seg["still"] == [1, 2]
    assert seg["utc"] == "2026-11-23 00:00:00 UTC"
    assert seg["parsed"] == 1795392000 + 5400 and seg["bad"] is None
    assert seg["box"]["west"] > seg["box"]["east"]  # antimeridian box kept for the server


@needs_node
def test_playback_replaces_live_layers(results):
    flow = value(results, "playback_flow")
    assert "Archive holds 2026-11-23 00:00:00 UTC" in flow["status"]
    assert flow["on"] is True and flow["objects"] == 3
    assert flow["ids"] == ["aircraft", "aircraft", "vessel"]
    assert "#b366ff" in flow["colors"]  # 11,000 m on the altitude ramp
    assert flow["live"] == {"ac": [False, True], "ships": [False, True]}
    assert flow["shipsOn"] is True
    card = flow["card"]
    assert card["type"].endswith("(archived fix)")
    assert dict(card["rows"])["Source"].startswith("Local track archive")
    assert flow["lines"] >= 2 and flow["lineType"] == "track"
    assert dict(flow["lineRows"])["Fixes"] == "60"
    assert flow["counted"] and "2 aircraft and 1 ships" in flow["counted"][0]
    assert flow["speedNow"] == 60
    assert flow["after"]["on"] is False and flow["left"] == 0
    assert flow["shipPick"] == "function"
    assert flow["dateShown"] == "2026-11-23T00:59"  # the moment played, clamped to the span
    assert flow["refetched"] >= 1  # panning while paused asks for the new view


@needs_node
def test_gps_interference_hour(results):
    gps = value(results, "gps_hour")
    assert gps["n"] == 1 and gps["type"] == "gps-interference" and gps["after"] == 0
    assert dict(gps["rows"])["Degraded"] == "22.2% (high)" and gps["asked"] == 1


@needs_node
def test_card_track_button(results):
    btn = value(results, "card_track_button")
    assert btn["drawn"] >= 2
    assert "60 fixes" in btn["note"] and "coloured by altitude" in btn["note"]
    assert trackstore.PRIVATE_NOTE in btn["privNote"] and btn["privDrawn"] == 0
    assert btn["none"] is None


@needs_node
def test_archive_off_says_so(results):
    off = value(results, "archive_off")
    assert trackstore.OFF_NOTE in off["text"]
    assert off["started"] is False and off["disabled"] is True
    assert off["live"] == {"ac": [], "ships": []}
