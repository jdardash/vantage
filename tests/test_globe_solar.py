"""Tests for the globe's solar site check (static/js/solar.js).

The JavaScript runs under Node's `vm` with the DOM stub and vector fake Cesium from
tests/globe_vm.py; nothing touches the network. /api/solar answers from the fake
fetch table, clicks go through a fake ScreenSpaceEventHandler, and the globe point
under a click is its position read as (longitude, latitude).
"""

from __future__ import annotations

import re
from pathlib import Path

import pytest

from tests.globe_vm import NODE, run_scenarios, value

ROOT = Path(__file__).resolve().parent.parent
PAGE = ROOT / "src" / "sda" / "templates" / "worldview.html"

pytestmark = pytest.mark.skipif(NODE is None, reason="node is not installed")

PRELUDE = r"""
Cesium.HeightReference = { NONE: 0, CLAMP_TO_GROUND: 1, RELATIVE_TO_GROUND: 2 };
Cesium.PolygonHierarchy = function (positions) { this.positions = positions; };
Cesium.Cartesian3.fromDegreesArray = function (flat) {
  var out = [];
  for (var i = 0; i + 1 < flat.length; i += 2) {
    out.push(Cesium.Cartesian3.fromDegrees(flat[i], flat[i + 1], 0));
  }
  return out;
};
Cesium.ScreenSpaceEventType = { LEFT_CLICK: 'lc', LEFT_DOUBLE_CLICK: 'ldc', RIGHT_CLICK: 'rc',
  MOUSE_MOVE: 'mm' };
var HANDLERS = [];
Cesium.ScreenSpaceEventHandler = function () { this.actions = {}; HANDLERS.push(this); };
Cesium.ScreenSpaceEventHandler.prototype.setInputAction = function (fn, t) {
  this.actions[t] = fn; };
Cesium.ScreenSpaceEventHandler.prototype.destroy = function () { this.destroyed = true; };
var VIEWER_DBL = function () {};
var v = makeViewer();
v.screenSpaceEventHandler = { acts: { ldc: VIEWER_DBL },
  getInputAction: function (t) { return this.acts[t]; },
  removeInputAction: function (t) { delete this.acts[t]; },
  setInputAction: function (fn, t) { this.acts[t] = fn; } };
var PICKED_ENTITY = null;
v.scene.pick = function () { return PICKED_ENTITY ? { id: PICKED_ENTITY } : undefined; };
v.camera.pickEllipsoid = function (pos) {
  return Cesium.Cartesian3.fromDegrees(pos.x, pos.y, 0); };
var mount = new El('div');
document.body.appendChild(mount);
var INTEL = [];
var ctx = { viewer: v, mount: mount, api: '', isStatic: false,
  addIntelItem: function (t) { INTEL.push(t); } };
var ANSWER = { lat: 12.0, lon: 8.52, area_m2: 50, panel_area_m2: 35, peak_power_kw: 7,
  tilt_deg: 30, azimuth_deg: 180, aspect_deg: 0, yearly_kwh: 11991.4,
  monthly_kwh: [1227.3, 1098, 1102.1, 960.8, 852.6, 762.5, 767.5, 781.2, 909.8, 1100.4,
    1182.1, 1247.3], specific_yield_kwh_per_kwp: 1713.1, radiation_db: 'PVGIS-SARAH3',
  years: '2005 to 2023', source: 'PVGIS',
  attribution: 'Solar estimate: PVGIS 5.3, (c) European Union, Joint Research Centre',
  assumptions: 'Panels cover 70% of the roof at 20% efficiency, 14% system loss.' };
route('/api/solar', ANSWER);
function h() { return HANDLERS[HANDLERS.length - 1]; }
function click(lon, lat) { h().actions.lc({ position: { x: lon, y: lat } }); }
function ents() {
  var ds = v.dataSources.list.filter(function (d) { return d.name === 'sda-solar'; })[0];
  return ds ? ds.entities.values : [];
}
function solarCalls() {
  return REQUESTS.filter(function (u) { return u.indexOf('/api/solar') === 0; });
}
// About 20 m east-west by 10 m north-south at Kano.
var D_LON = 20 / (111195 * Math.cos(12 * Math.PI / 180));
var D_LAT = 10 / 111195;
"""

SCENARIOS: dict[str, str] = {}


def scenario(name: str, body: str) -> None:
    assert name not in SCENARIOS
    SCENARIOS[name] = body


@pytest.fixture(scope="module")
def ran(tmp_path_factory) -> dict:
    return run_scenarios(tmp_path_factory.mktemp("solar"), ["solar.js"], SCENARIOS,
                         extra_prelude=PRELUDE)


def q_param(url: str, key: str) -> float | None:
    m = re.search(rf"[?&]{key}=([^&]+)", url)
    return float(m.group(1)) if m else None


scenario("helpers", r"""
var S = SDASolar;
var rect = [[8.52, 12], [8.52 + D_LON, 12], [8.52 + D_LON, 12 + D_LAT], [8.52, 12 + D_LAT]];
var tall = [[8.52, 12], [8.52 + D_LON / 2, 12], [8.52 + D_LON / 2, 12 + 4 * D_LAT],
  [8.52, 12 + 4 * D_LAT]];
var south = rect.map(function (p) { return [p[0], p[1] - 46]; });
return {
  area: S.ringAreaM2(rect), areaClosed: S.ringAreaM2(rect.concat([rect[0]])),
  wide: S.longSideAzimuth(rect).azimuth, tall: S.longSideAzimuth(tall).azimuth,
  south: S.longSideAzimuth(south).azimuth,
  compass: [0, 44, 90, 180, 225, 359].map(S.compassName),
  bars: S.monthBars([1, 2, 4]).map(function (b) { return b.frac; }),
  url: S.solarUrl('', { lat: 12.000001, lon: 8.52, area_m2: 50.04, tilt_deg: 30,
    azimuth_deg: 180 }),
  kwh: S.fmtKwh(11991.4), notBuilding: S.ringFromEntity({ id: 'aircraft-1' })
};
""")


def test_helpers(ran):
    r = value(ran, "helpers")
    assert r["area"] == pytest.approx(200, rel=0.01)
    assert r["areaClosed"] == pytest.approx(r["area"])
    # A roof wider east-west faces south in the north and north in the south.
    assert r["wide"] == 180 and r["south"] == 0
    # A roof whose long side runs north-south faces east or west, never along the ridge.
    assert r["tall"] in (90, 270)
    assert r["compass"] == ["N", "NE", "E", "S", "SW", "N"]
    assert r["bars"] == [0.25, 0.5, 1]
    assert r["url"] == "/api/solar?lat=12&lon=8.52&area_m2=50&tilt_deg=30&azimuth_deg=180"
    assert r["kwh"] == "11,991 kWh" and r["notBuilding"] is None


scenario("draw_roof", r"""
SDASolar.init(ctx);
var before = { active: SDASolar.isActive(), dbl: !!v.screenSpaceEventHandler.acts.ldc };
SDASolar.startDraw();
var during = { active: SDASolar.isActive(), dbl: !!v.screenSpaceEventHandler.acts.ldc };
click(8.52, 12); click(8.52 + D_LON, 12); click(8.52 + D_LON, 12 + D_LAT);
click(8.52 + D_LON, 12 + D_LAT);  // a double-click's second click adds nothing
click(8.52, 12 + D_LAT);
var corners = SDASolar.state().corners;
h().actions.ldc({});
await settle();
var st = SDASolar.state();
var roof = ents().filter(function (e) { return e.id === 'solar-roof'; })[0];
var card = byClass(mount, 'solar-card')[0];
return {
  before: before, during: during, corners: corners, after: SDASolar.isActive(),
  dblBack: v.screenSpaceEventHandler.acts.ldc === VIEWER_DBL,
  calls: solarCalls(), area: st.roof.area_m2, longSide: st.roof.longSide,
  yearly: st.result && st.result.yearly_kwh,
  roofName: roof && roof.name, roofType: roof && roof.properties.type,
  rows: roof && roof.properties.detail_rows,
  cardText: card.textContent, cardShown: card.style.display,
  bars: byClass(card, 'solar-bar').length,
  sketchGone: ents().every(function (e) { return e.id !== 'solar-sketch'; }),
  rightClick: !!h().actions.rc, intel: INTEL
};
""")


def test_draw_roof_and_card(ran):
    r = value(ran, "draw_roof")
    assert r["before"] == {"active": False, "dbl": True}
    assert r["during"] == {"active": True, "dbl": False}
    assert r["corners"] == 4 and r["after"] is False and r["dblBack"] is True
    assert len(r["calls"]) == 1
    url = r["calls"][0]
    assert q_param(url, "tilt_deg") == 30 and q_param(url, "azimuth_deg") == 180
    assert q_param(url, "area_m2") == pytest.approx(200, rel=0.02)
    assert r["area"] == pytest.approx(200, rel=0.02) and r["longSide"] == 180
    assert r["yearly"] == 11991.4
    # The roof on the globe says what it is when clicked.
    assert r["roofName"] == "Solar roof" and r["roofType"] == "Solar roof"
    rows = dict(r["rows"])
    assert rows["Yearly yield"] == "11,991 kWh" and rows["Peak power"] == "7 kW"
    assert "PVGIS" in rows["Source"]
    # The card: yearly kWh, a bar per month, the panel area and the source credit.
    assert r["cardShown"] == "" and r["bars"] == 12
    for text in ("11,991 kWh a year", "35 m2 of 50 m2 roof", "7 kW", "180 deg S (long side)",
                 "PVGIS-SARAH3, 2005 to 2023",
                 "Solar estimate: PVGIS 5.3, (c) European Union, Joint Research Centre"):
        assert text in r["cardText"]
    assert r["sketchGone"] is True
    # Right-click stays with the map's own menus; it never finishes a roof.
    assert r["rightClick"] is False
    assert any("11,991 kWh a year" in t for t in r["intel"])


scenario("snap_building", r"""
SDASolar.init(ctx);
var ring = [[8.587, 12.009], [8.5872, 12.009], [8.5872, 12.0092], [8.587, 12.0092]];
var flat = []; ring.forEach(function (p) { flat.push(p[0], p[1]); });
PICKED_ENTITY = { id: 'bld-way/1', name: 'Kano Central Mosque',
  polygon: { hierarchy: new ConstantProperty(new Cesium.PolygonHierarchy(
    Cesium.Cartesian3.fromDegreesArray(flat))), extrudedHeight: new ConstantProperty(9.6) } };
SDASolar.startDraw();
click(8.5871, 12.0091);
await settle();
var st = SDASolar.state();
var roof = ents().filter(function (e) { return e.id === 'solar-roof'; })[0];
return { drawing: st.drawing, name: st.roof.name, from: st.roof.from,
  area: st.roof.area_m2, height: roof.polygon.height, ref: roof.polygon.heightReference,
  roofName: roof.name, calls: solarCalls().length,
  card: byClass(mount, 'solar-card')[0].textContent };
""")


def test_click_on_a_3d_building_takes_its_outline(ran):
    r = value(ran, "snap_building")
    assert r["drawing"] is False and r["calls"] == 1
    assert r["name"] == "Kano Central Mosque" and r["from"] == "OpenStreetMap building"
    assert r["roofName"] == "Solar roof: Kano Central Mosque"
    assert r["area"] == pytest.approx(21.8 * 22.2, rel=0.03)
    # Drawn on top of the extruded building, not on the ground under it.
    assert r["height"] == pytest.approx(9.9) and r["ref"] == 2
    assert "Roof outline: OpenStreetMap contributors (ODbL)" in r["card"]


scenario("no_data", r"""
SDASolar.init(ctx);
route('/api/solar', { detail: 'PVGIS has no data here (PVGIS says: Location over the sea).' },
  404);
SDASolar.startDraw();
click(-140, 0); click(-140 + 0.0002, 0); click(-140 + 0.0002, 0.0001);
fireDoc('keydown', { key: 'Enter' });
await settle();
var st = SDASolar.state();
var roof = ents().filter(function (e) { return e.id === 'solar-roof'; })[0];
return { status: st.status, error: st.error, result: st.result,
  rows: roof.properties.detail_rows, card: byClass(mount, 'solar-card')[0].textContent };
""")


def test_no_data_is_a_sentence_on_screen(ran):
    r = value(ran, "no_data")
    want = "PVGIS has no data here (PVGIS says: Location over the sea)."
    assert r["status"] == want and r["error"] == want and r["result"] is None
    assert dict(r["rows"])["Estimate"] == want
    assert want in r["card"]


scenario("offline_and_failures", r"""
SDASolar.init(ctx);
route('/api/solar', null, 0);
var ring = [[8.52, 12], [8.52 + D_LON, 12], [8.52 + D_LON, 12 + D_LAT]];
await SDASolar.checkRoof({ ring: ring });
var down = SDASolar.state().status;
ctx.isStatic = true;
SDASolar.init(ctx);
await SDASolar.checkRoof({ ring: ring });
var stat = SDASolar.state().status;
ctx.isStatic = false;
SDASolar.init(ctx);
SDASolar.startDraw();
click(8.52, 12); click(8.53, 12);
h().actions.ldc({});
var tooFew = SDASolar.state();
fireDoc('keydown', { key: 'Escape' });
var esc = SDASolar.state();
await SDASolar.checkRoof({ ring: [[8.52, 12], [8.52, 12], [8.52, 12]] });
return { down: down, stat: stat, tooFew: { drawing: tooFew.drawing, status: tooFew.status },
  esc: { drawing: esc.drawing, status: esc.status }, flat: SDASolar.state().status,
  panels: byTag(mount, 'H3').length };
""")


def test_failures_are_sentences(ran):
    r = value(ran, "offline_and_failures")
    assert r["down"] == "The solar request failed; try again."
    assert r["stat"].startswith("The solar estimate needs the live server")
    assert r["tooFew"] == {"drawing": True,
                           "status": "A roof needs at least 3 corners; 2 so far."}
    assert r["esc"] == {"drawing": False, "status": "Roof drawing cancelled."}
    assert r["flat"] == "That outline has no area; draw the roof again."
    # Each init replaces the panel rather than stacking a second one.
    assert r["panels"] == 1


scenario("typed_facing_and_tilt", r"""
SDASolar.init(ctx);
var inputs = byTag(mount, 'INPUT');
inputs[0].value = '15';
inputs[1].value = '135';
var ring = [[8.52, 12], [8.52 + D_LON, 12], [8.52 + D_LON, 12 + D_LAT], [8.52, 12 + D_LAT]];
await SDASolar.checkRoof({ ring: ring });
inputs[1].value = '';
inputs[1].fire('change');
await settle();
return solarCalls();
""")


def test_typed_tilt_and_facing_reach_the_server(ran):
    calls = value(ran, "typed_facing_and_tilt")
    assert len(calls) == 2
    assert q_param(calls[0], "tilt_deg") == 15 and q_param(calls[0], "azimuth_deg") == 135
    # Clearing the facing goes back to the long side towards the equator.
    assert q_param(calls[1], "azimuth_deg") == 180


def test_page_registers_the_module():
    page = PAGE.read_text(encoding="utf-8")
    assert '<script src="static/js/solar.js"></script>' in page
    assert "{ global: 'SDASolar', mount: 'ext-solar' }" in page
    assert '<div id="ext-solar"></div>' in page
    # While a roof is drawn, the page's own click handler leaves clicks alone.
    assert "if (window.SDASolar && SDASolar.isActive()) return;" in page
