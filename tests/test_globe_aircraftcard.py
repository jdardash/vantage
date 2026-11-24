"""Tests for the uncapped Aircraft layer and the card rows (static/js/aircraftcard.js).

Runs under Node's `vm` with the DOM stub and fake Cesium from tests/globe_vm.py, plus a
fake point and label collection. The card answers come from the real server routes
(the aviation card and /api/aircraft/{hex}/details) over the recorded adsb.lol /v2/hex
answer in tests/data/aviation and the trimmed registries in tests/data/aircraftdb, so
the browser module is held to the server's contract. Skips when Node is missing.
"""

from __future__ import annotations

import json
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

import sda.aviation as av
from sda import aircraftdb as adb
from sda.api import app
from tests.globe_vm import JS_DIR, NODE, run_scenarios, value

MODULE = JS_DIR / "aircraftcard.js"
DATA = Path(__file__).resolve().parent / "data"
needs_node = pytest.mark.skipif(NODE is None, reason="node is not installed")


def _payloads(tmp: Path) -> dict:
    """The aviation card and the details answer for one aircraft, from the real routes."""
    raw = json.loads((DATA / "aviation" / "adsblol_hex_airdata.json").read_text("utf-8"))
    ac = dict(raw["ac"][0], hex="4ca7b4", dbFlags=0, flight="RYR4CT  ", r="EI-EFY", t="B738")
    private = dict(ac, hex="4ca7b5", dbFlags=8)
    with pytest.MonkeyPatch.context() as mp:
        mp.setenv("SDA_AIRCRAFTDB_DIR", str(tmp))
        mp.delenv("SDA_CONTACT_URL", raising=False)
        adb.reset_photos()
        adb.build_db(
            adb.db_path(),
            adb.parse_opensky((DATA / "aircraftdb" / "opensky_trimmed.csv")
                              .read_text("utf-8").splitlines(keepends=True)),
            [],
        )
        av.reset_state()
        av.ingest({"ac": [ac, private], "now": raw["now"]}, now_s=raw["now"] / 1000)

        async def no_upstream(path, priority):
            return None, "offline"

        async def no_route(callsign):
            return None

        mp.setattr(av, "_get_adsblol", no_upstream)
        mp.setattr(av, "lookup_route", no_route)
        mp.setattr(av.time, "time", lambda: raw["now"] / 1000 + 5)
        c = TestClient(app)
        out = {
            "card": c.get("/api/aviation/aircraft/4ca7b4").json(),
            "details": c.get("/api/aircraft/4ca7b4/details").json(),
            "card_private": c.get("/api/aviation/aircraft/4ca7b5").json(),
            "details_private": c.get("/api/aircraft/4ca7b5/details").json(),
        }
        av.reset_state()
        adb._TYPE_MEMO.clear()
    return out


EXTRA = r"""
function PointPrimitiveCollection() { this.list = []; this.show = true; }
PointPrimitiveCollection.prototype.add = function (o) {
  var p = { position: o.position, id: o.id, show: true, pixelSize: 1, color: null };
  this.list.push(p); return p; };
PointPrimitiveCollection.prototype.remove = function (p) {
  var at = this.list.indexOf(p); if (at >= 0) this.list.splice(at, 1); return at >= 0; };
PointPrimitiveCollection.prototype.removeAll = function () { this.list = []; };
function LabelCollection() { this.list = []; this.show = true; }
LabelCollection.prototype.add = function (o) { this.list.push(o); return o; };
LabelCollection.prototype.removeAll = function () { this.list = []; };
function PropertyBag(o) { var s = this; Object.keys(o).forEach(function (k) { s[k] = o[k]; }); }
Cesium.PointPrimitiveCollection = PointPrimitiveCollection;
Cesium.LabelCollection = LabelCollection;
Cesium.PropertyBag = PropertyBag;
Cesium.LabelStyle = { FILL_AND_OUTLINE: 2 };
Cesium.Cartesian3.distanceSquared = function (a, b) {
  var d = Cesium.Cartesian3.distance(a, b); return d * d; };

var FIELDS = ['icao24', 'callsign', 'country', 'lat', 'lon', 'alt_m', 'on_ground', 'velocity',
  'heading', 'vertical_rate', 'squawk', 'source', 'category', 'type', 'military'];
function payload(n, extra) {
  var rows = [];
  for (var i = 0; i < n; i++) {
    var hex = (0x3c0000 + i).toString(16);
    rows.push([hex, 'TST' + i, 'Germany', 50 + (i % 100) * 0.01, 8 + Math.floor(i / 100) * 0.01,
      i % 7 === 0 ? 0 : 3000 + (i % 40) * 300, i % 7 === 0, 200, 90, -2, '1000',
      i % 5 === 0 ? 'mlat' : 'adsb', i % 3 === 0 ? 'A3' : null, i % 2 ? 'B738' : 'A320',
      i % 11 === 0]);
  }
  (extra || []).forEach(function (r) { rows.push(r); });
  return { time: 1, fields: FIELDS, rows: rows, count: rows.length, stale: false };
}
var OPENED = [];
window.SDAAviation = { openCard: function (hex, hints) { OPENED.push([hex, hints.callsign]); } };
var SELECTED = [];
window.selectEntity = function (e) { SELECTED.push(e.id); };
var v = makeViewer();
var ctx = { viewer: v, mount: new El('div'), api: '' };
function pts() { return v.scene.primitives.list[0]; }
function labels() { return v.scene.primitives.list[1]; }
function shown() { return pts().list.filter(function (p) { return p.show; }).length; }
// The harness decodes node output with the console code page, so non-ASCII text
// travels as an escaped JSON string that the test decodes with json.loads.
function asc(x) {
  return JSON.stringify(x).replace(/[^\x00-\x7f]/g, function (c) {
    return '\\u' + ('0000' + c.charCodeAt(0).toString(16)).slice(-4); });
}
"""

SCENARIOS = {
    "units": r"""
      var A = SDAAircraftCard;
      var r = A.rows({ air: { baro_rate: -1408, wd: 214, ws: 15, ias: 250.4, tas: 336,
        mach: 0.5521, oat: -29, tat: -14, alt_geom: 20275, nav_altitude_mcp: 10000,
        nav_qnh: 1012.8, nav_modes: ['autopilot', 'vnav', 'lnav', 'tcas'] } });
      var climb = A.rows({ air: { geom_rate: 960 } });
      var level = A.rows({ air: { baro_rate: 32, nav_modes: [] } });
      return asc({ rows: r, climb: climb, level: level });
    """,
    "filters": r"""
      var m = SDAAircraftCard.matches;
      var hi = { alt_m: 11000, on_ground: false, type: 'B738', category: 'A3', source: 'adsb',
                 military: false };
      var gnd = { alt_m: 0, on_ground: true, type: 'A320', category: 'C2', source: 'mlat',
                  military: true };
      var noalt = { alt_m: null, on_ground: false, type: '', category: null, source: 'other' };
      return {
        none: [m(hi, {}), m(gnd, null), m(noalt, {})],
        alt: [m(hi, { alt: 'high' }), m(hi, { alt: 'mid' }), m(gnd, { alt: 'ground' }),
              m(hi, { alt: 'ground' }), m(noalt, { alt: 'low' }),
              m({ alt_m: 2000 }, { alt: 'low' }), m({ alt_m: 3100 }, { alt: 'mid' })],
        type: [m(hi, { type: 'b73' }), m(hi, { type: 'B7' }), m(gnd, { type: ' a32 ' }),
               m(noalt, { type: 'B' })],
        cat: [m(hi, { category: 'A3' }), m(hi, { category: 'A5' }), m(gnd, { category: 'C' }),
              m(hi, { category: 'C' }), m(noalt, { category: 'A3' })],
        src: [m(hi, { source: 'adsb' }), m(gnd, { source: 'adsb' }), m(gnd, { source: 'mlat' }),
              m(noalt, { source: 'tisb' }), m({ source: 'tisb' }, { source: 'tisb' })],
        mil: [m(gnd, { military: 'only' }), m(hi, { military: 'only' }),
              m(hi, { military: 'none' }), m(gnd, { military: 'none' })],
        both: m(gnd, { alt: 'ground', source: 'mlat', military: 'only', type: 'A3' })
      };
    """,
    "layer": r"""
      SDAAircraftCard.init(ctx);
      SDAAircraftCard.setFlights(payload(5000));
      var all = { points: pts().list.length, shown: shown(), count: SDAAircraftCard.count() };
      var grid = ctx.mount.children[0].children[1].children[0];
      var alt = grid.children[0];
      alt.value = 'ground';
      alt.listeners.change[0]();
      var ground = shown();
      alt.value = 'any';
      alt.listeners.change[0]();
      var typeIn = grid.children[1];
      typeIn.value = 'b73';
      typeIn.listeners.input[0]();
      var b73 = shown();
      var status = ctx.mount.children[0].children[1].children[1].textContent;
      typeIn.value = '';
      typeIn.listeners.input[0]();
      // labels: none from orbit, a capped few hundred when close
      var farLabels = labels().list.length;
      setCamera(v, 8.2, 50.5, 200000);
      v.camera.moveEnd.raiseEvent();
      var nearLabels = labels().list.length;
      // the next poll drops half the aircraft and moves one
      var next = payload(2500);
      next.rows[1][3] = 51.5;
      SDAAircraftCard.setFlights(next);
      return { all: all, ground: ground, b73: b73, status: status, farLabels: farLabels,
               nearLabels: nearLabels, after: pts().list.length,
               moved: pts().list[1].position.z > pts().list[2].position.z };
    """,
    "pick": r"""
      SDAAircraftCard.init(ctx);
      SDAAircraftCard.setFlights(payload(20));
      var p = pts().list[3];
      p.id.sdaPick();
      var ent = window.flightEntities['flight-3c0003'];
      var info = { type: p.id.type, icao24: p.id.icao24, opened: OPENED.slice(),
        selected: SELECTED.slice(), name: ent.name, props: ent.properties.type,
        entities: v.entities.values.length, picks: typeof ent.sdaPick,
        model: [ent.properties.aircraft_type, ent.properties.category, ent.properties.alt_m] };
      var moved = payload(20);
      moved.rows[3][3] = 52.0;
      SDAAircraftCard.setFlights(moved);
      var followed = ent.position === pts().list[3].position;
      SDAAircraftCard.setFlights(payload(3));  // it left the feed
      var gone = !window.flightEntities['flight-3c0003'] && v.entities.values.length === 0;
      for (var i = 0; i < 12; i++) { pts().list[i % 3].id.sdaPick(); }
      SDAAircraftCard.setFlights(payload(20));
      for (var j = 0; j < 12; j++) { pts().list[j].id.sdaPick(); }
      return { info: info, followed: followed, gone: gone,
               capped: Object.keys(window.flightEntities).length };
    """,
    "hidden": r"""
      SDAAircraftCard.init(ctx);
      SDAAircraftCard.setFlights(payload(50));
      pts().list[0].id.sdaPick();
      SDAAircraftCard.setVisible(false);
      var off = { points: pts().list.length, entities: Object.keys(window.flightEntities).length,
                  status: ctx.mount.children[0].children[1].children[1].textContent };
      SDAAircraftCard.setVisible(true);
      SDAAircraftCard.setFlights(payload(50));
      return { off: off, on: shown() };
    """,
    "photo": r"""
      var A = SDAAircraftCard;
      var good = { details: { privacy: 'public', photo: {
        url: 'https://t.plnspttrs.net/1/1_280.jpg', thumb: 'https://t.plnspttrs.net/1/1_t.jpg',
        photographer: 'A Spotter', link: 'https://www.planespotters.net/photo/1/x' } } };
      var node = A.photoNode(good);
      var bad = { details: { photo: { thumb: 'https://evil.example/x.jpg',
        link: 'https://www.planespotters.net/photo/1' } } };
      var badLink = { details: { photo: { thumb: 'https://t.plnspttrs.net/x.jpg',
        link: 'javascript:alert(1)' } } };
      var priv = { private: true, details: good.details };
      return asc({
        href: node.children[0].attrs.href, src: node.children[0].children[0].attrs.src,
        rel: node.children[0].attrs.rel, credit: node.children[1].textContent,
        row: A.rows(good).filter(function (r) { return r[0] === 'Photo'; })[0],
        bad: A.photoNode(bad), badLink: A.photoNode(badLink), priv: A.photoNode(priv),
        hosts: [A.hostOk('https://plnspttrs.net.evil.com/x', ['plnspttrs.net']),
                A.hostOk('https://cdn.plnspttrs.net/x', ['plnspttrs.net'])]
      });
    """,
}


@pytest.fixture(scope="module")
def ran(tmp_path_factory):
    if NODE is None:
        pytest.skip("node is not installed")
    tmp = tmp_path_factory.mktemp("aircraftcard")
    payloads = _payloads(tmp / "db")
    scenarios = dict(SCENARIOS)
    scenarios["card"] = r"""
      // route() puts the newest prefix first, so the specific ones go last.
      route('/api/aviation/aircraft/', PAYLOADS.card);
      route('/api/aircraft/', PAYLOADS.details);
      route('/api/aviation/aircraft/4ca7b5', PAYLOADS.card_private);
      route('/api/aircraft/4ca7b5/details', PAYLOADS.details_private);
      route('/api/aviation/status', { note: '' });
      SDAAircraftCard.init(ctx);
      var actx = { viewer: v, mount: new El('div'), api: '', addIntelItem: function () {} };
      SDAAviation.init(actx);
      function rowsOf() {
        var card = actx.mount.children[0].children[1].children[7];
        var out = {};
        function walk(n) {
          if (n.className === 'avi-card-row') {
            out[n.children[0].textContent] = n.children[1].textContent; return; }
          n.children.forEach(walk);
        }
        walk(card);
        return out;
      }
      await SDAAviation.openCard('4ca7b4', { callsign: 'RYR4CT' });
      await settle();
      var pub = rowsOf();
      await SDAAviation.openCard('4ca7b5', {});
      await settle();
      return { pub: pub, priv: rowsOf(), asked: REQUESTS.slice() };
    """
    extra = EXTRA + "\nvar PAYLOADS = " + json.dumps(payloads) + ";\n"
    out = run_scenarios(tmp, ["aircraftcard.js"], {k: v for k, v in scenarios.items()
                                                     if k != "card"}, extra)
    out.update(run_scenarios(tmp / "card", ["aircraftcard.js", "aviation.js"],
                             {"card": scenarios["card"]}, extra))
    out["_payloads"] = {"ok": True, "value": payloads}
    return out


@needs_node
def test_card_rows_units(ran):
    r = json.loads(value(ran, "units"))
    rows = dict(r["rows"])
    assert rows["Vertical speed"].startswith("-1,408 ft/min")
    assert "\u2193" in rows["Vertical speed"] and "descending" in rows["Vertical speed"]
    assert rows["Wind"] == "214 deg / 15 kt"
    assert rows["IAS"] == "250 kt" and rows["TAS"] == "336 kt" and rows["Mach"] == "0.552"
    assert rows["OAT"] == "-29 \u00b0C (TAT -14 \u00b0C)"
    assert rows["GPS altitude"] == "20,275 ft (6,180 m)"
    assert rows["Selected alt"] == "10,000 ft" and rows["QNH"] == "1012.8 hPa"
    assert rows["Autopilot"] == "AP, VNAV, LNAV, TCAS"
    assert dict(r["climb"])["Vertical speed"] == "960 ft/min \u2191 climbing (GPS)"
    level = dict(r["level"])
    assert level["Vertical speed"] == "32 ft/min \u2192 level"
    assert level["Autopilot"] == "none engaged"


@needs_node
def test_filter_matches(ran):
    r = value(ran, "filters")
    assert r["none"] == [True, True, True]
    assert r["alt"] == [True, False, True, False, False, True, True]
    assert r["type"] == [True, True, True, False]
    assert r["cat"] == [True, False, True, False, False]
    assert r["src"] == [True, False, True, False, True]
    assert r["mil"] == [True, False, True, False]
    assert r["both"] is True


@needs_node
def test_every_aircraft_is_drawn_and_filtered(ran):
    r = value(ran, "layer")
    assert r["all"]["points"] == 5000 and r["all"]["shown"] == 5000
    assert r["all"]["count"] == {"total": 5000, "shown": 5000}
    assert r["ground"] == len([i for i in range(5000) if i % 7 == 0])
    assert r["b73"] == 2500
    assert r["status"].startswith("Showing 2,500 of 5,000 aircraft")
    assert r["farLabels"] == 0  # from 20,000 km nothing is labelled
    assert 0 < r["nearLabels"] <= 150  # level of detail: the nearest few only
    assert r["after"] == 2500 and r["moved"] is True


@needs_node
def test_click_selects_and_opens_the_card(ran):
    r = value(ran, "pick")
    info = r["info"]
    assert (info["type"], info["icao24"]) == ("aircraft", "3c0003")
    assert info["opened"] == [["3c0003", "TST3"]]
    assert info["selected"] == ["flight-3c0003"]
    assert info["name"] == "TST3" and info["props"] == "aircraft" and info["entities"] == 1
    assert info["picks"] == "function"
    # models.js reads these to pick the 3D model (an opened R44 drew as an airliner).
    assert info["model"] == ["B738", "A3", 3900]
    assert r["followed"] is True
    assert r["gone"] is True  # left the feed: aviation.js may carry it as an estimate
    assert r["capped"] == 8


@needs_node
def test_layer_off_clears_points(ran):
    r = value(ran, "hidden")
    assert r["off"]["points"] == 0 and r["off"]["entities"] == 0
    assert "Turn on the Aircraft layer" in r["off"]["status"]
    assert r["on"] == 50


@needs_node
def test_photo_credit_and_hosts(ran):
    r = json.loads(value(ran, "photo"))
    assert r["href"] == "https://www.planespotters.net/photo/1/x"
    assert r["src"] == "https://t.plnspttrs.net/1/1_280.jpg"
    assert r["rel"] == "noopener noreferrer"
    assert r["credit"] == "Photo \u00a9 A Spotter, planespotters.net"
    assert r["row"] == ["Photo", "A Spotter / planespotters.net"]
    assert r["bad"] is None and r["badLink"] is None and r["priv"] is None
    assert r["hosts"] == [False, True]


@needs_node
def test_card_from_the_real_routes(ran):
    r = value(ran, "card")
    pub = r["pub"]
    assert pub["Vertical speed"].startswith("-960 ft/min")
    assert pub["Wind"] == "257 deg / 25 kt"
    assert pub["Mach"] == "0.552" and pub["Autopilot"] == "AP, VNAV, LNAV, TCAS"
    assert pub["Country"] == "Ireland (address block)"
    assert pub["Serial"] == "35020"
    assert pub["Model"] == "The Boeing Company BOEING 737-8AS"
    assert pub["Owner"] == "Ryanair Designated Activity Company"
    assert "SDA_CONTACT_URL" in pub["Photo"]
    priv = r["priv"]
    assert priv["Privacy"].startswith("The owner asked for privacy")
    assert priv["Country"] == "Ireland (address block)"
    for key in ("Serial", "Owner", "Photo", "Registration", "Model"):
        assert key not in priv
    assert "/api/aircraft/4ca7b4/details" in r["asked"]


def test_module_text_is_ascii_and_never_sets_html():
    text = MODULE.read_text(encoding="utf-8")
    assert "innerHTML" not in text
    assert "insertAdjacentHTML" not in text and "outerHTML" not in text
    assert all(ord(ch) < 127 for ch in text), "aircraftcard.js must stay ASCII"


def test_page_wires_the_module():
    page = (JS_DIR.parent.parent / "worldview.html").read_text(encoding="utf-8")
    assert page.count("{ global: 'SDAAircraftCard', mount: 'ext-aircraftcard' }") == 1
    assert page.count('<div id="ext-aircraftcard"></div>') == 1
    assert page.count('<script src="static/js/aircraftcard.js"></script>') == 1
    assert "SDAAircraftCard.setFlights(data)" in page
    route = JS_DIR.parent.parent.parent / "routes" / "worldview.py"
    assert "states[:2000]" not in route.read_text(encoding="utf-8")
