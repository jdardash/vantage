"""Tests for the globe's open parcels and zoning module (static/js/cadastre.js).

The JavaScript runs under Node's `vm` with the DOM stub and vector fake Cesium from
tests/globe_vm.py; nothing touches the network. /api/cadastre/* answer from the
fake fetch table with bodies shaped like sda.cadastre's.
"""

from __future__ import annotations

from pathlib import Path

import pytest

from tests.globe_vm import JS_DIR, NODE, run_scenarios, value

MODULE = JS_DIR / "cadastre.js"

pytestmark = pytest.mark.skipif(NODE is None, reason="node is not installed")

PRELUDE = r"""
Cesium.HeightReference = { NONE: 0, CLAMP_TO_GROUND: 1 };
Cesium.LabelStyle = { FILL: 0, FILL_AND_OUTLINE: 2 };
Cesium.DistanceDisplayCondition = function (a, b) { this.near = a; this.far = b; };
var INTEL = [];
var CARDS = [];
var v = makeViewer();
var mount = new El('div');
document.body.appendChild(mount);
var ctx = { viewer: v, mount: mount, api: '', isStatic: false,
  addIntelItem: function (t) { INTEL.push(t); },
  showInfoCard: function (c) { CARDS.push(c); } };
var RING = [[151.2094, -33.8679], [151.2097, -33.8679], [151.2097, -33.8676],
  [151.2094, -33.8676], [151.2094, -33.8679]];
var LOT = { service: 'au-nsw-lots', source: 'NSW Cadastre lots', kind: 'parcel',
  title: 'Lot 7005 DP1120403', attributes: [['planlabel', 'DP1120403'], ['lotnumber', '7005'],
  ['planlotarea', '548.3461']], withheld: 0, polygons: [[RING]],
  credit: 'Spatial Services NSW, Department of Customer Service', licence: 'CC BY 4.0',
  terms_url: 'https://www.spatial.nsw.gov.au/copyright_and_disclaimer' };
var ZONE = { service: 'au-nsw-zoning', source: 'NSW Land Zoning (LEP)', kind: 'zoning',
  title: 'SP5 Metropolitan Centre', attributes: [['SYM_CODE', 'SP5']], withheld: 0,
  polygons: [[RING]], credit: 'NSW Department of Planning, Housing and Infrastructure',
  licence: 'CC BY 4.0', terms_url: 'javascript:alert(1)' };
var SRC = { id: 'au-nsw-lots', name: 'NSW Cadastre lots', region: 'New South Wales, Australia',
  kind: 'parcel', licence: 'CC BY 4.0', credit: LOT.credit, terms_url: LOT.terms_url,
  bboxes: [[140.99, -37.51, 159.35, -28.15]], area_query: true, needs_key: null,
  available: true };
var LINZ = { id: 'nz-linz-parcels', name: 'LINZ NZ Primary Parcels', region: 'New Zealand',
  kind: 'parcel', licence: 'CC BY 4.0', credit: 'LINZ', terms_url: 'https://data.linz.govt.nz/',
  bboxes: [[166.3, -47.4, 178.7, -34.3]], area_query: true, needs_key: 'LINZ_API_KEY',
  available: false };
route('/api/cadastre/sources', { sources: [SRC, LINZ], dropped: [],
  no_data: 'No open parcel data here' });
route('/api/cadastre/view', { kind: 'parcel', features: [LOT], notes: [], sources: [SRC],
  covered: true, message: null });
route('/api/cadastre/at', { lat: -33.8678, lon: 151.2095, parcels: [LOT], zoning: [ZONE],
  notes: [], sources: [SRC], covered: true, message: null });
function calls(prefix) {
  return REQUESTS.filter(function (u) { return u.indexOf(prefix) === 0; });
}
function ents(tag) {
  var ds = v.dataSources.list.filter(function (d) { return d.name === 'sda-cadastre'; })[0];
  return ds ? ds.entities.values.filter(function (e) { return !tag || e.sdaTag === tag; }) : [];
}
function statusText() { return byClass(mount, 'cad-status')[0].textContent; }
function attrText() { return byClass(mount, 'cad-attr')[0].textContent; }
function near() { setCamera(v, 151.2095, -33.8678, 800); }
function qs(u) {
  var out = {};
  u.split('?')[1].split('&').forEach(function (kv) {
    var p = kv.split('='); out[p[0]] = isNaN(Number(p[1])) ? p[1] : Number(p[1]); });
  return out;
}
"""

SCENARIOS: dict[str, str] = {}


def scenario(name: str, body: str) -> None:
    assert name not in SCENARIOS
    SCENARIOS[name] = body


scenario("helpers", r"""
var K = SDACadastre;
var wide = K.viewBox({ lat: -33.8678, lon: 151.2095 }, 2400, null);
var small = K.viewBox({ lat: -33.8678, lon: 151.2095 }, 300, null);
var clipped = K.viewBox({ lat: 0, lon: 0 }, 2000, { south: -0.001, north: 0.001,
  west: -0.002, east: 0.002 });
var wrap = K.viewBox({ lat: -17, lon: 179.999 }, 1000, null);
var none = K.lookupCard({ covered: false, message: 'No open parcel data here', parcels: [],
  zoning: [], notes: [] }, 12, 8.5);
var full = K.lookupCard({ covered: true, parcels: [LOT], zoning: [ZONE],
  notes: ['Owner names and mailing addresses are left out on purpose.'] }, -33.8678, 151.2095);
var onlyZone = K.lookupCard({ covered: true, parcels: [], zoning: [ZONE], notes: [] }, 1, 2);
var road = K.lookupCard({ covered: true, parcels: [], zoning: [], notes: [],
  message: 'No parcel at this spot in NSW Cadastre lots; it may be a road.' }, 1, 2);
return {
  wide: [wide.north - wide.south, wide.east - wide.west],
  small: small.north - small.south,
  clipped: [clipped.south, clipped.north, clipped.west, clipped.east],
  wrap: [wrap.west, wrap.east],
  same: [K.sameBox(wide, K.viewBox({ lat: -33.8678, lon: 151.2095 }, 2400, null)),
    K.sameBox(wide, small), K.sameBox(null, wide)],
  rows: K.featureRows(Object.assign({}, LOT, { withheld: 3 })),
  none: none, full: { name: full.name, type: full.type, rows: full.rows },
  onlyZone: [onlyZone.name, onlyZone.type], road: [road.name, road.rows.length],
  credit: K.creditLine([SRC, SRC, LINZ]),
  centre: K.ringCentre(RING),
  links: [K.safeLink('https://x.example/terms'), K.safeLink('javascript:alert(1)'),
    K.safeLink('http://x.example/')],
  pos: K.formatPosition(-33.8678, 151.2095)
};
""")

scenario("far", r"""
SDACadastre.init(ctx);
await SDACadastre.setEnabled(true);
await settle();
var cover = ents('cover');
cover[0].sdaPick();
return { views: calls('/api/cadastre/view').length, sources: calls('/api/cadastre/sources').length,
  cover: cover.length, names: cover.map(function (e) { return e.name; }),
  types: cover.map(function (e) { return e.properties.type; }),
  far: cover[0].polyline.distanceDisplayCondition.near,
  keyRow: cover[1].properties.detail_rows.filter(function (r) { return r[0] === 'Key'; }),
  card: CARDS[0].name, status: statusText(), attr: attrText(),
  pressed: byTag(mount, 'BUTTON')[0].getAttribute('aria-pressed') };
""")

scenario("near", r"""
near();
SDACadastre.init(ctx);
await SDACadastre.setEnabled(true);
await settle();
var lines = ents('parcel');
var q = qs(calls('/api/cadastre/view')[0]);
lines[0].sdaPick();
var link = byTag(mount, 'A')[0];
return { q: q, spanOk: q.north - q.south <= 0.012 && q.east - q.west <= 0.012,
  inside: q.south < -33.8678 && q.north > -33.8678 && q.west < 151.2095 && q.east > 151.2095,
  count: lines.length, name: lines[0].name, type: lines[0].properties.type,
  rows: lines[0].properties.detail_rows.map(function (r) { return r[0]; }),
  clamped: lines[0].polyline.clampToGround, points: lines[0].polyline.positions.length,
  card: [CARDS[0].name, CARDS[0].type], status: statusText(), attr: attrText(),
  href: link && link.getAttribute('href'), cover: ents('cover').length };
""")

scenario("no_refetch_same_view", r"""
near();
SDACadastre.init(ctx);
await SDACadastre.setEnabled(true);
await settle();
await SDACadastre._state().refresh(false);
await settle();
return calls('/api/cadastre/view').length;
""")

scenario("zoning", r"""
route('/api/cadastre/view', { kind: 'zoning', features: [ZONE], notes: [],
  sources: [], covered: true, message: null });
near();
SDACadastre.init(ctx);
await SDACadastre.setZoning(true);
await settle();
var z = ents('zoning');
return { url: calls('/api/cadastre/view')[0], count: z.length,
  labels: z.filter(function (e) { return !!e.label; }).map(function (e) { return e.label.text; }),
  types: z.map(function (e) { return e.properties.type; }),
  width: z[0].polyline.width, enabled: SDACadastre.isEnabled() };
""")

scenario("lookup_parcel", r"""
near();
SDACadastre.init(ctx);
await SDACadastre.setEnabled(true);
await settle();
await SDACadastre.lookupAt(-33.8678, 151.2095);
var hit = ents('hit');
return { card: CARDS[CARDS.length - 1], hit: hit.length, hitType: hit[0].properties.type,
  url: calls('/api/cadastre/at')[0], status: statusText(),
  href: byTag(mount, 'A')[0].getAttribute('href') };
""")

scenario("lookup_no_data", r"""
route('/api/cadastre/at', { lat: 12, lon: 8.5, parcels: [], zoning: [], notes: [],
  sources: [], covered: false, message: 'No open parcel data here' });
SDACadastre.init(ctx);
await SDACadastre.setEnabled(true);
await settle();
await SDACadastre.lookupAt(12, 8.5);
var c = CARDS[CARDS.length - 1];
return { name: c.name, type: c.type, rows: c.rows.map(function (r) { return r[0]; }),
  status: statusText(), hit: ents('hit').length, links: byTag(mount, 'A').length };
""")

scenario("click", r"""
near();
SDACadastre.init(ctx);
var st = SDACadastre._state();
v.scene.pick = function () { return undefined; };
v.scene.globe.ellipsoid = {};
v.camera.pickEllipsoid = function () {
  return Cesium.Cartesian3.fromDegrees(151.2095, -33.8678, 0); };
var off = st.onGlobeClick({ position: {} });
await SDACadastre.setEnabled(true);
await settle();
await st.onGlobeClick({ position: {} });
var asked = calls('/api/cadastre/at').slice();
v.scene.pick = function () { return { id: { name: 'something' } }; };
var owned = st.onGlobeClick({ position: {} });
return { off: off, asked: asked.length, lat: qs(asked[0]).lat, lon: qs(asked[0]).lon,
  owned: owned, after: calls('/api/cadastre/at').length, card: CARDS[CARDS.length - 1].name };
""")

scenario("view_error", r"""
route('/api/cadastre/view', {}, 503);
near();
SDACadastre.init(ctx);
await SDACadastre.setEnabled(true);
await settle();
var said = statusText();
route('/api/cadastre/view', { kind: 'parcel', features: [], covered: true, message: null,
  sources: [], notes: ['NSW Cadastre lots asked the app to slow down (HTTP 429); ' +
  'try again in a minute.'] });
await SDACadastre.refresh();
await settle();
return { said: said, then: statusText(), lines: ents('parcel').length };
""")

scenario("off_clears", r"""
near();
SDACadastre.init(ctx);
await SDACadastre.setEnabled(true);
await settle();
await SDACadastre.lookupAt(-33.8678, 151.2095);
var before = ents().length;
await SDACadastre.setEnabled(false);
return { before: before, after: ents().length, status: statusText(),
  pressed: byTag(mount, 'BUTTON')[0].getAttribute('aria-pressed') };
""")

scenario("static", r"""
ctx.isStatic = true;
near();
SDACadastre.init(ctx);
await SDACadastre.setEnabled(true);
await settle();
await SDACadastre.lookupAt(1, 2);
return { requests: REQUESTS.length, status: statusText() };
""")


@pytest.fixture(scope="module")
def results(tmp_path_factory: pytest.TempPathFactory) -> dict:
    tmp: Path = tmp_path_factory.mktemp("cadastre")
    return run_scenarios(tmp, [str(MODULE)], SCENARIOS, extra_prelude=PRELUDE)


def test_helpers(results: dict):
    r = value(results, "helpers")
    assert r["wide"][0] <= 0.012 and r["wide"][1] <= 0.012
    assert r["small"] < 0.006
    assert r["clipped"] == [-0.001, 0.001, -0.002, 0.002]
    assert r["wrap"][0] > 179 and r["wrap"][1] < -179
    assert r["same"] == [True, False, False]
    keys = [x[0] for x in r["rows"]]
    assert keys == ["planlabel", "lotnumber", "planlotarea", "Owner fields", "Source",
                    "Licence", "Credit"]
    assert r["rows"][3][1] == "3 left out on purpose"
    assert r["none"]["name"] == "No open parcel data here"
    assert r["none"]["type"] == "Parcel lookup" and r["none"]["feature"] is None
    assert [x[0] for x in r["none"]["rows"]] == ["Position", "Coverage"]
    assert r["full"]["name"] == "Lot 7005 DP1120403" and r["full"]["type"] == "Land parcel"
    full_keys = [x[0] for x in r["full"]["rows"]]
    assert full_keys[:2] == ["Position", "Zoning"] and full_keys[-1] == "Note"
    assert r["full"]["rows"][1][1] == "SP5 Metropolitan Centre (NSW Land Zoning (LEP))"
    assert r["onlyZone"] == ["SP5 Metropolitan Centre", "Zoning district"]
    assert r["road"] == ["No parcel at this spot in NSW Cadastre lots; it may be a road.", 1]
    assert r["credit"] == ("Data: Spatial Services NSW, Department of Customer Service "
                           "(CC BY 4.0); LINZ (CC BY 4.0).")
    assert r["centre"]["lon"] == pytest.approx(151.20955)
    assert r["links"] == ["https://x.example/terms", None, None]
    assert r["pos"] == "33.86780 S, 151.20950 E"


def test_far_draws_coverage_not_lines(results: dict):
    r = value(results, "far")
    assert r["views"] == 0 and r["sources"] == 1
    assert r["cover"] == 2 and r["names"] == ["NSW Cadastre lots", "LINZ NZ Primary Parcels"]
    assert r["types"] == ["Open parcel coverage", "Open parcel coverage"]
    assert r["far"] == 2500
    assert r["keyRow"] == [["Key", "Needs the free key LINZ_API_KEY on the server"]]
    assert r["card"] == "NSW Cadastre lots"
    assert r["status"].startswith("Zoom in below 2.5 km")
    assert r["pressed"] == "true"


def test_near_draws_clickable_lines(results: dict):
    r = value(results, "near")
    assert r["q"]["kind"] == "parcel" and r["spanOk"] and r["inside"]
    assert r["count"] == 1 and r["name"] == "Lot 7005 DP1120403"
    assert r["type"] == "Land parcel" and "Licence" in r["rows"] and "Credit" in r["rows"]
    assert r["clamped"] is True and r["points"] == 5
    assert r["card"] == ["Lot 7005 DP1120403", "Land parcel"]
    assert r["status"] == "1 parcels in view."
    assert "Spatial Services NSW" in r["attr"] and "CC BY 4.0" in r["attr"]
    assert r["href"] == "https://www.spatial.nsw.gov.au/copyright_and_disclaimer"
    assert r["cover"] == 0


def test_same_view_is_not_asked_twice(results: dict):
    assert value(results, "no_refetch_same_view") == 1


def test_zoning_layer(results: dict):
    r = value(results, "zoning")
    assert r["url"].endswith("&kind=zoning")
    assert r["count"] == 2 and r["labels"] == ["SP5 Metropolitan Centre"]
    assert r["types"] == ["Zoning district", "Zoning district"]
    assert r["width"] == 3 and r["enabled"] is False


def test_lookup_opens_the_parcel_card(results: dict):
    r = value(results, "lookup_parcel")
    card = r["card"]
    assert card["name"] == "Lot 7005 DP1120403" and card["type"] == "Land parcel"
    assert ["planlabel", "DP1120403"] in card["rows"]
    assert ["Zoning", "SP5 Metropolitan Centre (NSW Land Zoning (LEP))"] in card["rows"]
    assert r["hit"] == 1 and r["hitType"] == "Land parcel"
    assert r["url"] == "/api/cadastre/at?lat=-33.867800&lon=151.209500"
    assert r["status"] == "Parcel record opened."
    assert r["href"].startswith("https://")


def test_out_of_coverage_card(results: dict):
    r = value(results, "lookup_no_data")
    assert r["name"] == "No open parcel data here" and r["type"] == "Parcel lookup"
    assert r["rows"] == ["Position", "Coverage"]
    assert r["status"] == "No open parcel data here"
    assert r["hit"] == 0 and r["links"] == 0


def test_ground_click(results: dict):
    r = value(results, "click")
    assert r["off"] is None
    assert r["asked"] == 1
    assert r["lat"] == pytest.approx(-33.8678, abs=1e-5)
    assert r["lon"] == pytest.approx(151.2095, abs=1e-5)
    assert r["owned"] is None and r["after"] == 1
    assert r["card"] == "Lot 7005 DP1120403"


def test_failures_are_sentences(results: dict):
    r = value(results, "view_error")
    assert r["said"] == "The parcel service did not answer; move the map to try again."
    assert r["then"] == ("NSW Cadastre lots asked the app to slow down (HTTP 429); "
                         "try again in a minute.")
    assert r["lines"] == 0


def test_off_clears_everything(results: dict):
    r = value(results, "off_clears")
    assert r["before"] >= 2 and r["after"] == 0
    assert r["status"] == "" and r["pressed"] == "false"


def test_static_demo_says_so(results: dict):
    r = value(results, "static")
    assert r["requests"] == 0
    assert r["status"] == "Parcels and zoning need the live server; this static demo cannot ask."


def test_module_text_rules():
    text = MODULE.read_text(encoding="utf-8")
    assert text.isascii()
    assert "innerHTML" not in text
    assert "\u2014" not in text
