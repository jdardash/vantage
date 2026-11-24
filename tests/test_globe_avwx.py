"""Tests for the globe's aviation weather and airspace module (static/js/avwx.js).

The JavaScript runs under Node's `vm` with the DOM stub and vector fake Cesium
from tests/globe_vm.py; the API answers come from the fake fetch table, shaped
like the server's (sda/routes/avwx.py). Nothing touches the network.
"""

from __future__ import annotations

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
Cesium.PointPrimitiveCollection = function () { this.list = []; this.show = true; };
Cesium.PointPrimitiveCollection.prototype.add = function (o) { this.list.push(o); return o; };
Cesium.PointPrimitiveCollection.prototype.removeAll = function () { this.list = []; };
Cesium.PointPrimitiveCollection.prototype.get = function (i) { return this.list[i]; };
Object.defineProperty(Cesium.PointPrimitiveCollection.prototype, 'length',
  { get: function () { return this.list.length; } });
var v = makeViewer();
v.camera.computeViewRectangle = function () { return VIEW_RECT; };
var D = Math.PI / 180;
var VIEW_RECT = { west: -124 * D, south: 36 * D, east: -120 * D, north: 39 * D };
var mount = new El('div');
document.body.appendChild(mount);
var CARDS = [];
var INTEL = [];
var ctx = { viewer: v, mount: mount, api: '', isStatic: false,
  showInfoCard: function (c) { CARDS.push(c); },
  addIntelItem: function (t) { INTEL.push(t); } };
var METAR = { items: [
  { id: 'KSFO', type: 'METAR', lat: 37.62, lon: -122.37, category: 'VFR',
    rows: [['Flight category', 'VFR'], ['Raw', 'METAR KSFO 240656Z 00000KT 10SM CLR']] },
  { id: 'KMCE', type: 'SPECI', lat: 37.29, lon: -120.52, category: 'LIFR',
    rows: [['Flight category', 'LIFR (ceiling 200 ft)']] } ],
  count: 2, in_view: 2, left_out: 0, categories: { VFR: 1, MVFR: 0, IFR: 0, LIFR: 1 },
  status: { age_s: 30 }, error: null };
var TAF = { id: 'KSFO', taf: { id: 'KSFO' }, rows: [['TAF valid', '24 Nov 06:00 UTC to ...']] };
var HAZ = { items: [
  { kind: 'isigmet', id: 'isig-1', name: 'SIGMET YBBB BRISBANE: Turbulence', hazard: 'TURB',
    base_ft: 22000, top_ft: 36000, rings: [[[125, -22], [126, -23], [127, -23], [125, -22]]],
    rows: [['Hazard', 'SEV Turbulence']] },
  { kind: 'gairmet', id: 'g-1', name: 'G-AIRMET Sierra: IFR conditions', hazard: 'IFR',
    base_ft: null, top_ft: null, rings: [[[-120, 40], [-119, 40], [-119, 41]]],
    rows: [['Hazard', 'IFR conditions']], line: null },
  { kind: 'gairmet', id: 'g-2', name: 'G-AIRMET Zulu: Freezing level', hazard: 'FZLVL',
    level_ft: 8000, rings: [], line: [[-120, 40], [-118, 41]],
    rows: [['Freezing level', '8,000 ft']] },
  { kind: 'tfr', id: 'tfr-6/9661', name: 'TFR 6/9661: VIP movement', hazard: 'TFR',
    base_ft: 0, top_ft: 4999, base_ref: 'AGL', top_ref: 'AGL',
    rings: [[[-84.7, 39.0], [-84.6, 39.0], [-84.6, 39.1]]], rows: [['NOTAM', 'FDC 6/9661']] } ],
  count: 4, counts: { isigmet: 1, gairmet: 2, tfr: 1 }, tfr_unshaped: [{ notam_id: '0/0367' }],
  error: null };
var NOW_AGE = 0;
var LIGHT = { fields: ['lat', 'lon', 'age_s', 'energy_fj', 'area_km2', 'sat'],
  flashes: [[31.5, -71.75, 5, 114.3, 396.6, 'G19'], [10, -80, 540, null, null, 'G18']],
  count: 2, minutes: 10, error: null };
var NAT = { tracks: [{ letter: 'T', name: 'NAT track T (eastbound)', direction: 'eastbound',
  valid_from: '2026-11-24T01:00:00Z', line: [[-50, 54], [-40, 55], [-30, 55]],
  rows: [['Track', 'T, eastbound']] }], count: 1, note: null, error: null };
var FIRS = { type: 'FeatureCollection', caveat: 'not an official source', features: [
  { properties: { id: 'KZKC', parent: 'KZKC', name: 'Kansas City', sector: false,
    label_lat: 38.1, label_lon: -95.3 }, geometry: { type: 'MultiPolygon', coordinates:
    [[[[-102, 36], [-88, 36], [-88, 40], [-102, 40], [-102, 36]]]] } } ] };
route('/api/avwx/metar', METAR);
route('/api/avwx/taf/', TAF);
route('/api/avwx/hazards', HAZ);
route('/api/avwx/lightning', LIGHT);
route('/api/avwx/nat', NAT);
route('/api/airspace/firs', FIRS);
function ds(key) {
  return v.dataSources.list.filter(function (d) { return d.name === 'sda-avwx-' + key; })[0];
}
function ents(key) { return ds(key).entities.values; }
"""

SCENARIOS: dict[str, str] = {}


def scenario(name: str, body: str) -> None:
    assert name not in SCENARIOS
    SCENARIOS[name] = body


@pytest.fixture(scope="module")
def ran(tmp_path_factory) -> dict:
    return run_scenarios(tmp_path_factory.mktemp("avwx"), ["avwx.js"], SCENARIOS,
                         extra_prelude=PRELUDE)


scenario("colours", r"""
var A = SDAAvWx;
return {
  cats: ['VFR', 'MVFR', 'IFR', 'LIFR', 'UNKN', 'junk', null].map(A.categoryColour),
  haz: [A.hazardColour('TS'), A.hazardColour('turb-lo'), A.hazardColour('XX'),
        A.hazardColour('ICE', 'tfr')],
  cls: [A.classColour('B'), A.classColour('c'), A.classColour('')]
};
""")


def test_category_colours(ran):
    r = value(ran, "colours")
    # FAA convention: VFR green, MVFR blue, IFR red, LIFR magenta.
    assert r["cats"][:4] == ["#00c853", "#2979ff", "#ff1744", "#d500f9"]
    assert r["cats"][4] == r["cats"][5] == r["cats"][6] == "#9e9e9e"
    assert len(set(r["cats"][:5])) == 5
    assert r["haz"][0] == "#ff5252" and r["haz"][1] == "#ffd740"
    assert r["haz"][2] == "#ffeb3b" and r["haz"][3] == "#ff1744"
    assert r["cls"] == ["#2962ff", "#d500f9", "#b0bec5"]


scenario("helpers", r"""
var A = SDAAvWx;
return {
  alpha: [A.ageAlpha(0, 600), A.ageAlpha(300, 600), A.ageAlpha(600, 600), A.ageAlpha(601, 600)],
  span: [A.boxSpan({ west: -124, east: -120, south: 36, north: 39 }),
         A.boxSpan({ west: 170, east: -170, south: 0, north: 5 })],
  world: A.boxFromRect(undefined),
  vol: [A.volumeHeights({ base_ft: 1000, top_ft: 2000 }), A.volumeHeights({ top_ft: null }),
        A.volumeHeights({ base_ft: 5000, top_ft: 4000 })],
  flat: A.flatRing([[1, 2], [3, 4], [5, 6], [1, 2]]),
  alt: A.altText({ base_ft: 0, top_ft: 18000 })
};
""")


def test_helpers(ran):
    r = value(ran, "helpers")
    assert r["alpha"][0] == 1 and r["alpha"][1] == pytest.approx(0.575)
    assert r["alpha"][2] == pytest.approx(0.15) and r["alpha"][3] == 0
    assert r["span"] == [4, 20]
    assert r["world"] == {"south": -90, "west": -180, "north": 90, "east": 180}
    assert r["vol"][0] == {"flat": False, "base": pytest.approx(304.8),
                           "top": pytest.approx(609.6)}
    assert r["vol"][1]["flat"] and r["vol"][2]["flat"]
    assert r["flat"] == [1, 2, 3, 4, 5, 6]
    assert r["alt"] == "surface to 18,000 ft"


scenario("metar_click", r"""
SDAAvWx.init(ctx);
SDAAvWx.setLayer('metar', true);
await settle();
var e = ents('metar');
var url = REQUESTS.filter(function (u) { return u.indexOf('/api/avwx/metar') === 0; })[0];
e[1].sdaPick();
var firstCard = JSON.parse(JSON.stringify(CARDS[CARDS.length - 1]));
await settle();
var last = CARDS[CARDS.length - 1];
return { n: e.length, show: ds('metar').show, url: url,
  colours: e.map(function (x) { return x.point.color.css; }),
  type: e[0].properties.type, rows0: e[0].properties.detail_rows, name: e[1].name,
  first: firstCard, last: last, tafUrl: REQUESTS.filter(function (u) {
    return u.indexOf('/api/avwx/taf/') === 0; }),
  note: SDAAvWx.state().status.metar.text };
""")


def test_metar_dots_and_card(ran):
    r = value(ran, "metar_click")
    assert r["n"] == 2 and r["show"] is True
    assert "south=36" in r["url"] and "west=-124" in r["url"] and "north=39" in r["url"]
    assert r["colours"] == ["#00c853", "#d500f9"]
    assert r["type"] == "metar" and r["rows0"][1][0] == "Raw"
    assert r["name"] == "SPECI KMCE"
    assert r["first"]["type"] == "metar" and r["first"]["rows"][0][1].startswith("LIFR")
    assert r["tafUrl"] == ["/api/avwx/taf/KMCE"]
    assert r["last"]["rows"][-1][0] == "TAF valid"
    assert "VFR 1" in r["note"] and "LIFR 1" in r["note"]


scenario("hazards", r"""
SDAAvWx.init(ctx);
SDAAvWx.setLayer('hazards', true);
SDAAvWx.setLayer('tfr', true);
await settle();
var h = ents('hazards'), t = ents('tfr');
var sig = h.filter(function (e) { return e.name.indexOf('SIGMET') === 0; })[0];
var ifr = h.filter(function (e) { return e.name.indexOf('IFR') >= 0; })[0];
var fz = h.filter(function (e) { return !!e.polyline; })[0];
t[0].sdaPick();
return {
  nh: h.length, nt: t.length,
  sig: { height: sig.polygon.height, ext: sig.polygon.extrudedHeight, bg: !!sig.sdaBackground,
    colour: sig.polygon.material.css, alpha: sig.polygon.material.alpha,
    type: sig.properties.type },
  ifr: { ext: ifr.polygon.extrudedHeight === undefined,
    drawn: ifr.properties.detail_rows[ifr.properties.detail_rows.length - 1] },
  fz: { n: fz.polyline.positions.length, z: Math.round(Cesium.Cartographic.fromCartesian(
    fz.polyline.positions[0]).height) },
  tfr: { ref: t[0].polygon.heightReference, extRef: t[0].polygon.extrudedHeightReference,
    ext: t[0].polygon.extrudedHeight, bg: !!t[0].sdaBackground,
    ring: t[0].polygon.hierarchy.positions.length },
  card: CARDS[CARDS.length - 1],
  notes: [SDAAvWx.state().status.hazards.text, SDAAvWx.state().status.tfr.text],
  hazardCalls: REQUESTS.filter(function (u) { return u === '/api/avwx/hazards'; }).length
};
""")


def test_hazard_volumes(ran):
    r = value(ran, "hazards")
    assert r["nh"] == 3 and r["nt"] == 1
    s = r["sig"]
    assert s["height"] == pytest.approx(22000 * 0.3048)
    assert s["ext"] == pytest.approx(36000 * 0.3048)
    assert s["bg"] is True and s["colour"] == "#ffab00" and s["type"] == "isigmet"
    assert r["ifr"]["ext"] is True                 # no ceiling: drawn flat, and says so
    assert r["ifr"]["drawn"][0] == "Drawn"
    assert r["fz"]["n"] == 2 and r["fz"]["z"] == pytest.approx(8000 * 0.3048, abs=1)
    t = r["tfr"]
    assert t["ref"] == 2 and t["extRef"] == 2      # AGL floors and ceilings follow terrain
    assert t["ext"] == pytest.approx(4999 * 0.3048) and t["bg"] is False
    assert t["ring"] == 3
    assert r["card"]["name"] == "TFR 6/9661: VIP movement" and r["card"]["type"] == "tfr"
    assert "SIGMET 1" in r["notes"][0] and "G-AIRMET 2" in r["notes"][0]
    assert "1 TFRs drawn, 1 more without a published shape" in r["notes"][1]


scenario("lightning", r"""
SDAAvWx.init(ctx);
SDAAvWx.setLayer('lightning', true);
await settle();
var coll = v.scene.primitives.list.filter(function (p) { return p instanceof
  Cesium.PointPrimitiveCollection; })[0];
coll.list[0].id.sdaPick();
var card = CARDS[CARDS.length - 1];
SDAAvWx.setLayer('lightning', false);
return { n: coll.list.length, alphas: coll.list.map(function (p) { return p.color.alpha; }),
  card: card, hidden: coll.show === false,
  note: SDAAvWx.state().status.lightning };
""")


def test_lightning_fades_and_answers(ran):
    r = value(ran, "lightning")
    assert r["n"] == 2
    assert r["alphas"][0] > 0.95 and 0.15 < r["alphas"][1] < 0.3
    assert r["card"]["type"] == "lightning"
    rows = dict(r["card"]["rows"])
    assert rows["Seen by"] == "GOES-19 (East)" and rows["Radiant energy"] == "114.3 fJ"
    assert "Americas" in rows["Coverage"]
    assert r["hidden"] is True


scenario("nat_firs", r"""
SDAAvWx.init(ctx);
SDAAvWx.setLayer('nat', true);
SDAAvWx.setLayer('firs', true);
await settle();
var n = ents('nat'), f = ents('firs');
var label = f.filter(function (e) { return !!e.label; })[0];
label.sdaPick();
return { nat: n.map(function (e) { return [e.name, e.properties.type, !!e.polyline,
  e.label ? e.label.text : null]; }),
  firs: f.length, fname: label.name, card: CARDS[CARDS.length - 1] };
""")


def test_nat_and_firs(ran):
    r = value(ran, "nat_firs")
    assert r["nat"][0] == ["NAT track T (eastbound)", "nat track", True, None]
    assert r["nat"][1][3] == "T"
    assert r["firs"] == 2 and r["fname"] == "FIR KZKC Kansas City"
    rows = dict(r["card"]["rows"])
    assert "VATSpy" in rows["Source"] and rows["Note"] == "not an official source"


scenario("failure", r"""
route('/api/avwx/hazards', { detail: 'upstream down' }, 503);
SDAAvWx.init(ctx);
SDAAvWx.setLayer('hazards', true);
await settle();
return { note: SDAAvWx.state().status.hazards, intel: INTEL };
""")


def test_failure_is_a_sentence(ran):
    r = value(ran, "failure")
    assert r["note"]["error"] is True
    assert r["note"]["text"] == "Could not load: upstream down"
    assert any("Aviation weather" in t for t in r["intel"])


scenario("zoomed_out", r"""
VIEW_RECT = { west: -130 * D, south: 20 * D, east: -60 * D, north: 55 * D };
SDAAvWx.init(ctx);
SDAAvWx.setLayer('runways', true);
SDAAvWx.setLayer('classes', true);
await settle();
return { calls: REQUESTS.filter(function (u) { return u.indexOf('/api/airspace/') === 0; }),
  notes: [SDAAvWx.state().status.runways.text, SDAAvWx.state().status.classes.text] };
""")


def test_view_layers_wait_for_zoom(ran):
    r = value(ran, "zoomed_out")
    assert r["calls"] == []
    assert r["notes"][0] == "Zoom in to see runways."
    assert r["notes"][1].startswith("Zoom in")


scenario("panel_static", r"""
ctx.isStatic = true;
SDAAvWx.init(ctx);
SDAAvWx.setEnabled(true);
await settle();
var boxes = byTag(mount, 'INPUT');
return { n: boxes.length, disabled: boxes.every(function (b) { return b.disabled; }),
  requests: REQUESTS.length, text: mount.textContent,
  note: SDAAvWx.state().status.metar.text };
""")


def test_panel_and_static_demo(ran):
    r = value(ran, "panel_static")
    assert r["n"] == 9 and r["disabled"] is True
    assert r["requests"] == 0
    assert "needs the live server" in r["note"]
    assert "Aviation Weather Center" in r["text"] and "VATSpy" in r["text"]
    assert "LIFR: ceiling under 500 ft" in r["text"]


def test_page_registers_module():
    html = PAGE.read_text(encoding="utf-8")
    assert '<div id="ext-avwx"></div>' in html
    assert '<script src="static/js/avwx.js"></script>' in html
    assert "{ global: 'SDAAvWx', mount: 'ext-avwx' }" in html
    assert html.count("SDAAvWx") == 1
