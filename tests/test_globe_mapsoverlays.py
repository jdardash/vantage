# ruff: noqa: E501  (embedded JavaScript)
"""Tests for the traffic, transit and air-quality overlays (static/js/mapsoverlays.js).

Runs under Node's `vm` with the DOM stub and fake Cesium from tests/globe_vm.py, plus a
fake imagery stack, so no tile or API call leaves the process. The OpenRailwayMap tile
URL was confirmed by hand on 2026-11-24 (200, image/png, Access-Control-Allow-Origin: *).
"""

from __future__ import annotations

from datetime import UTC, datetime

import pytest

from tests.globe_vm import JS_DIR, NODE, run_scenarios, value

MODULE = JS_DIR / "mapsoverlays.js"
needs_node = pytest.mark.skipif(NODE is None, reason="node is not installed")

EXTRA = r"""
function UrlTemplateImageryProvider(o) {
  this.url = o.url; this.maximumLevel = o.maximumLevel; this.credit = o.credit;
  this.subdomains = o.subdomains; this.errorEvent = new Cesium.Event();
}
function ImageryLayer(p) { this.imageryProvider = p; this.alpha = 1; }
function Credit(t) { this.text = t; }
Cesium.UrlTemplateImageryProvider = UrlTemplateImageryProvider;
Cesium.ImageryLayer = ImageryLayer;
Cesium.Credit = Credit;
Cesium.Rectangle = { fromDegrees: function (w, s, e, n) { return { w: w, s: s, e: e, n: n }; } };
Cesium.LabelStyle = { FILL_AND_OUTLINE: 2 };
Cesium.ClassificationType = { BOTH: 2 };
function Layers() { this.list = []; this.removed = 0; }
Layers.prototype.add = function (l) { this.list.push(l); return l; };
Layers.prototype.remove = function (l) { var at = this.list.indexOf(l);
  if (at >= 0) { this.list.splice(at, 1); this.removed++; } return at >= 0; };

var NOW = Date.UTC(2026, 10, 24, 2, 13, 0);
SDAMapsOverlays._setClock(function () { return NOW; });
SDAMapsOverlays._setTiming({ swapMs: 0, settleMs: 0 });
var v = makeViewer();
v.imageryLayers = new Layers();
setCamera(v, 77.2, 28.6, 40000);
v.camera.computeViewRectangle = function () {
  var r = Math.PI / 180;
  return { south: 28.4 * r, west: 76.9 * r, north: 28.88 * r, east: 77.5 * r };
};
var cards = [], intel = [];
var ctx = { viewer: v, mount: new El('div'), api: '',
  addIntelItem: function (m) { intel.push(m); },
  showInfoCard: function (c) { cards.push(c); } };
function status(i) { return byClass(ctx.mount, 'sdamo-status')[i].textContent; }
function box(i) { return byTag(ctx.mount, 'INPUT')[i]; }
function urls() {
  return v.imageryLayers.list.map(function (l) { return l.imageryProvider.url; });
}

// The page's simulated traffic checkbox.
var sim = new El('input'); sim.type = 'checkbox'; sim.id = 'layer-traffic'; sim.checked = false;
sim.clicks = 0;
sim.click = function () { sim.checked = !sim.checked; sim.clicks++; sim.fire('change'); };
document.body.appendChild(sim);

var AQ = { box: { south: 28.4, west: 76.9, north: 28.9, east: 77.5 }, cols: 12, rows: 8,
  cell_deg: [0.0625, 0.05], attribution: 'Air quality: Open-Meteo',
  time: '2026-11-24T02:00Z', count: 3, points: [
    { lat: 28.43, lon: 76.92, us_aqi: 157, pm2_5: 59.6, pm10: 61, ozone: 34,
      time: '2026-11-24T02:00Z', band: 'Unhealthy' },
    { lat: 28.43, lon: 76.97, us_aqi: 169, pm2_5: 70.04, pm10: 72, ozone: null,
      time: '2026-11-24T02:00Z', band: 'Unhealthy' },
    { lat: 28.43, lon: 77.02, us_aqi: null, pm2_5: null, pm10: null, ozone: null, time: null,
      band: 'No data' }
  ] };
"""

SCENARIOS: dict[str, str] = {}


def scenario(name: str, body: str) -> None:
    assert name not in SCENARIOS
    SCENARIOS[name] = EXTRA + body


scenario("colours", r"""
return [10, 75, 120, 180, 250, 400].map(SDAMapsOverlays.aqiColour);
""")

scenario("bands_and_edges", r"""
var A = SDAMapsOverlays;
return { edges: [0, 50, 51, 100, 101, 150, 151, 200, 201, 300, 301].map(A.aqiColour),
  none: [null, undefined, -1, NaN, 'x'].map(A.aqiColour),
  bands: [50, 101, 301, null].map(A.aqiBand),
  q: A.boxQuery({ south: -95, west: 179.0004, north: 10.12345, east: -181 }),
  wrap: [190, -190, 180, -180].map(A.wrapLon) };
""")

scenario("panel", r"""
var ok = SDAMapsOverlays.init(ctx);
return { ok: ok, title: byTag(ctx.mount, 'H3')[0].textContent,
  labels: byTag(ctx.mount, 'LABEL').map(function (l) { return l.textContent; }),
  status: [status(0), status(1), status(2)],
  chips: byClass(ctx.mount, 'sdamo-chip').map(function (c) {
    return [c.textContent, c.style.background]; }),
  credit: byClass(ctx.mount, 'sdamo-credit')[0].textContent, layers: v.imageryLayers.list.length };
""")

scenario("transit_on_off", r"""
SDAMapsOverlays.init(ctx);
box(1).checked = true; box(1).fire('change');
var on = { urls: urls(), sub: v.imageryLayers.list[0].imageryProvider.subdomains,
  credit: v.imageryLayers.list[0].imageryProvider.credit.text, status: status(1) };
v.scene.globe.show = false;
SDAMapsOverlays._tick();
var hidden = status(1);
v.scene.globe.show = true;
var card = SDAMapsOverlays.describeAt(77.2, 28.6);
box(1).checked = false; box(1).fire('change');
return { on: on, hidden: hidden, card: card, after: v.imageryLayers.list.length, status: status(1),
  none: SDAMapsOverlays.describeAt(0, 0) };
""")

scenario("traffic_without_key", r"""
route('/api/tiles/traffic/status', { live_traffic: false, error: null,
  message: 'Live traffic needs a free TomTom key: set TOMTOM_API_KEY (developer.tomtom.com, ' +
    'no card). It adds measured road speeds worldwide, refreshed every two minutes.' });
SDAMapsOverlays.init(ctx);
box(0).checked = true; box(0).fire('change');
var asking = status(0);
await settle();
var on = { status: status(0), sim: sim.checked, layers: v.imageryLayers.list.length,
  state: SDAMapsOverlays.state() };
SDAMapsOverlays.setLayer('traffic', false);
return { asking: asking, on: on, simAfter: sim.checked, clicks: sim.clicks, status: status(0) };
""")

scenario("traffic_keeps_users_simulated_layer", r"""
route('/api/tiles/traffic/status', { live_traffic: false, message: 'Set it.' });
sim.checked = true;
SDAMapsOverlays.init(ctx);
SDAMapsOverlays.setLayer('traffic', true);
await settle();
SDAMapsOverlays.setLayer('traffic', false);
return { sim: sim.checked, clicks: sim.clicks };
""")

scenario("traffic_with_key", r"""
route('/api/tiles/traffic/status', { live_traffic: true, message: null, error: null });
SDAMapsOverlays.init(ctx);
SDAMapsOverlays.setLayer('traffic', true);
await settle();
var first = { urls: urls(), credit: v.imageryLayers.list[0].imageryProvider.credit.text,
  status: status(0), sim: sim.checked };
SDAMapsOverlays._tick();
var same = urls();
NOW += 120000;
SDAMapsOverlays._tick();
await settle();
var next = urls();
route('/api/tiles/traffic/status', { live_traffic: true, message: null,
  error: "TomTom's free daily traffic allowance is used up; live traffic returns tomorrow." });
v.imageryLayers.list[0].imageryProvider.errorEvent.raiseEvent({});
await settle();
var refused = status(0);
var card = SDAMapsOverlays.describeAt(-0.1, 51.5);
SDAMapsOverlays.setLayer('traffic', false);
return { first: first, same: same, next: next, refused: refused, card: card,
  after: v.imageryLayers.list.length };
""")

scenario("traffic_server_down", r"""
ROUTES.unshift({ prefix: '/api/tiles/traffic/status', body: {}, status: 0 });
SDAMapsOverlays.init(ctx);
SDAMapsOverlays.setLayer('traffic', true);
await settle();
return status(0);
""")

scenario("air_draws_cells", r"""
route('/api/airquality', AQ);
SDAMapsOverlays.init(ctx);
box(2).checked = true; box(2).fire('change');
await settle();
var ds = v.dataSources.list[0];
var ents = ds.entities.values;
var e = ents[0];
return { name: ds.name, n: ents.length, names: ents.map(function (x) { return x.name; }),
  first: { rect: e.rectangle.coordinates, colour: e.rectangle.material.css,
    alpha: e.rectangle.material.alpha, label: e.label.text, type: e.properties.type,
    rows: e.properties.detail_rows, cls: e.rectangle.classificationType,
    text: e.label.fillColor.css, chip: e.label.backgroundColor.css },
  noLabel: ents[2].label === undefined, greyed: ents[2].rectangle.material.css,
  status: status(2), req: REQUESTS.slice() };
""")

scenario("air_pollen_choice", r"""
// Madrid-like cells with the pollen fields /api/airquality now carries.
var AQP = JSON.parse(JSON.stringify(AQ));
AQP.points[0].pollen = { alder: 0, birch: 25.4, grass: 0, mugwort: 0.7, olive: 0, ragweed: 0 };
AQP.points[1].pollen = { alder: 0, birch: 0, grass: 0, mugwort: 0, olive: 0, ragweed: 0 };
AQP.points[2].pollen = { alder: null, birch: null, grass: null, mugwort: null, olive: null,
  ragweed: null };
route('/api/airquality', AQP);
SDAMapsOverlays.init(ctx);
var sel = byTag(ctx.mount, 'SELECT')[0];
var options = sel.children.map(function (o) { return [o.value, o.textContent]; });
SDAMapsOverlays.setLayer('air', true);
await settle();
var reqs = REQUESTS.length;
sel.value = 'birch'; sel.fire('change');
var ents = v.dataSources.list[0].entities.values;
var out = { options: options, names: ents.map(function (x) { return x.name; }),
  colours: ents.map(function (x) { return x.rectangle.material.css; }),
  label: ents[0].label.text, type: ents[0].properties.type,
  rows: ents[0].properties.detail_rows, status: status(2),
  chips: byClass(ctx.mount, 'sdamo-chip').slice(0, 5).map(function (c) { return c.textContent; }),
  sameRequests: REQUESTS.length === reqs, state: SDAMapsOverlays.state().airMetric };
SDAMapsOverlays.setAirMetric('olive');
out.oliveStatus = status(2);
out.oliveNames = v.dataSources.list[0].entities.values.map(function (x) { return x.name; });
route('/api/airquality', AQ);
SDAMapsOverlays.setAirMetric('aqi');
out.back = v.dataSources.list[0].entities.values[0].name;
out.bogus = (SDAMapsOverlays.setAirMetric('pine'), SDAMapsOverlays.state().airMetric);
return out;
""")

scenario("air_pollen_outside", r"""
route('/api/airquality', AQ);   // the Delhi grid: no pollen field at all
SDAMapsOverlays.init(ctx);
SDAMapsOverlays.setLayer('air', true);
await settle();
SDAMapsOverlays.setAirMetric('grass');
return status(2);
""")

scenario("air_reload_rules", r"""
route('/api/airquality', AQ);
SDAMapsOverlays.init(ctx);
SDAMapsOverlays.setLayer('air', true);
await settle();
v.camera.moveEnd.raiseEvent();       // same box, fresh: no new request
await settle();
var same = REQUESTS.length;
v.camera.computeViewRectangle = function () {
  var r = Math.PI / 180;
  return { south: 51.3 * r, west: -0.5 * r, north: 51.7 * r, east: 0.3 * r };
};
v.camera.moveEnd.raiseEvent();
await settle();
var moved = REQUESTS.length;
NOW += 31 * 60000;
v.camera.moveEnd.raiseEvent();
await settle();
var stale = REQUESTS.length;
SDAMapsOverlays.setLayer('air', false);
return { same: same, moved: moved, stale: stale, last: REQUESTS[REQUESTS.length - 1],
  cleared: v.dataSources.list[0].entities.values.length, show: v.dataSources.list[0].show,
  status: status(2) };
""")

scenario("air_failures_are_sentences", r"""
SDAMapsOverlays.init(ctx);
route('/api/airquality', Object.assign({}, AQ, { points: [], count: 0,
  error: "Open-Meteo's free air-quality allowance is used up for now; try again in an hour." }));
SDAMapsOverlays.setLayer('air', true);
await settle();
var upstream = status(2);
route('/api/airquality', { detail: 'Empty bounding box' }, 400);
await SDAMapsOverlays.loadAir(true);
var bad = status(2);
route('/api/airquality', { odd: true });
await SDAMapsOverlays.loadAir(true);
var odd = status(2);
ROUTES.unshift({ prefix: '/api/airquality', body: {}, status: 0 });
await SDAMapsOverlays.loadAir(true);
return { upstream: upstream, bad: bad, odd: odd, offline: status(2),
  n: v.dataSources.list[0].entities.values.length };
""")

scenario("static_build", r"""
ctx.isStatic = true;
SDAMapsOverlays.init(ctx);
SDAMapsOverlays.setLayer('air', true);
SDAMapsOverlays.setLayer('traffic', true);
await settle();
return { air: status(2), traffic: status(0), req: REQUESTS.length };
""")

scenario("set_enabled", r"""
route('/api/airquality', AQ);
SDAMapsOverlays.init(ctx);
SDAMapsOverlays.setEnabled(true);
await settle();
var on = SDAMapsOverlays.state();
SDAMapsOverlays.setEnabled(false);
return { on: on, off: SDAMapsOverlays.state() };
""")

# ---------------------------------------------------------------- Movement (task P9)

COUNTS = r"""
var COUNTS = { box: { south: 34.03, west: -118.3, north: 34.07, east: -118.22 }, count: 3,
  meaning: 'Annual average daily traffic: vehicles past this point on an average day',
  notes: [], counts: [
    { id: 'us-ca/1001', lat: 34.05282, lon: -118.25882, aadt: 293000, year: 2024,
      year_basis: 'dataset', road: '110', place: 'LOS ANGELES, 5TH/6TH STREETS',
      agency: 'Caltrans', region: 'California',
      extra: [['AHEAD AADT', '293000'], ['BACK AADT', '279000']] },
    { id: 'us-ca/1002', lat: 34.06, lon: -118.24, aadt: 4200, year: 2024, year_basis: 'dataset',
      road: '101', place: 'ALAMEDA ST', agency: 'Caltrans', region: 'California', extra: [] },
    { id: 'us-tx/9', lat: 34.05, lon: -118.25, aadt: 61000, year: 2025, year_basis: 'count',
      road: 'IH0035', place: 'Travis', agency: 'TxDOT', region: 'Texas', extra: [] }
  ],
  sources: [{ key: 'us-ca', region: 'California', agency: 'Caltrans', count: 2,
    credit: 'Traffic counts: Caltrans Traffic Census Program',
    licence: 'Public data from the State of California (Caltrans)',
    page: 'https://www.arcgis.com/home/item.html?id=d8833219913c44358f2a9a71bda57f76' },
    { key: 'us-tx', region: 'Texas', agency: 'TxDOT', count: 1,
      credit: 'Traffic counts: TxDOT', licence: 'Public data from TxDOT', page: 'x' }] };
v.camera.computeViewRectangle = function () {
  var r = Math.PI / 180;
  return { south: 34.03 * r, west: -118.30 * r, north: 34.07 * r, east: -118.22 * r };
};
"""

scenario("gps_traces_on_off", r"""
SDAMapsOverlays.init(ctx);
var off = status(3);
box(3).checked = true; box(3).fire('change');
var p = v.imageryLayers.list[0].imageryProvider;
var on = { urls: urls(), credit: p.credit.text, max: p.maximumLevel, status: status(3),
  alpha: v.imageryLayers.list[0].alpha, state: SDAMapsOverlays.state() };
v.scene.globe.show = false;
SDAMapsOverlays._tick();
var hidden = status(3);
v.scene.globe.show = true;
var card = SDAMapsOverlays.describeAt(-0.1, 51.5);
SDAMapsOverlays.setLayer('gps', false);
return { off: off, on: on, hidden: hidden, card: card, after: v.imageryLayers.list.length,
  status: status(3), credit: byClass(ctx.mount, 'sdamo-movement-credit')[0].textContent,
  helpers: [SDAMapsOverlays.GPS_URL, SDAMapsOverlays.GPS_CREDIT] };
""")

scenario("counts_draw_with_year", COUNTS + r"""
route('/api/traffic-counts', COUNTS);
SDAMapsOverlays.init(ctx);
var off = status(4);
box(4).checked = true; box(4).fire('change');
await settle();
var ds = v.dataSources.list.filter(function (d) { return d.name === 'Traffic counts'; })[0];
var ents = ds.entities.values;
var e = ents[0];
return { n: ents.length, off: off, names: ents.map(function (x) { return x.name; }),
  type: e.properties.type, rows: e.properties.detail_rows, label: e.label.text,
  colour: e.point.color.css, colours: ents.map(function (x) { return x.point.color.css; }),
  tx: ents[2].properties.detail_rows, status: status(4), req: REQUESTS.slice(),
  state: SDAMapsOverlays.state(),
  fmt: [5610, 293000, 999, 0].map(SDAMapsOverlays.formatCount),
  short: [5610, 293000, 999, 12345].map(SDAMapsOverlays.shortCount) };
""")

scenario("counts_rules_and_failures", COUNTS + r"""
route('/api/traffic-counts', COUNTS);
SDAMapsOverlays.init(ctx);
SDAMapsOverlays.setLayer('counts', true);
await settle();
var first = REQUESTS.length;
v.camera.moveEnd.raiseEvent();         // same box: no new request
await settle();
var same = REQUESTS.length;
v.camera.computeViewRectangle = function () {
  var r = Math.PI / 180;
  return { south: 30 * r, west: -120 * r, north: 36 * r, east: -114 * r };
};
v.camera.positionCartographic = { longitude: -2, latitude: 0.6, height: 900000 };
v.camera.moveEnd.raiseEvent();
await settle();
var wide = { status: status(4), req: REQUESTS.length,
  n: v.dataSources.list.filter(function (d) {
    return d.name === 'Traffic counts'; })[0].entities.values.length };
v.camera.computeViewRectangle = function () {
  var r = Math.PI / 180;
  return { south: 11.9 * r, west: 8.4 * r, north: 12.1 * r, east: 8.6 * r };
};
route('/api/traffic-counts', { counts: [],
  notes: ['Free official counts are published for: California, Texas.'],
  sources: [], count: 0, error: 'No free official traffic counts here' });
v.camera.moveEnd.raiseEvent();
await settle();
var none = status(4);
route('/api/traffic-counts', { detail: 'Zoom in to see traffic counts' }, 400);
await SDAMapsOverlays.loadCounts(true);
var bad = status(4);
ROUTES.unshift({ prefix: '/api/traffic-counts', body: {}, status: 0 });
await SDAMapsOverlays.loadCounts(true);
var offline = status(4);
SDAMapsOverlays.setLayer('counts', false);
return { first: first, same: same, wide: wide, none: none, bad: bad, offline: offline,
  after: status(4), state: SDAMapsOverlays.state() };
""")

scenario("counts_tilted", r"""
var said = null;
window.SDAEarthUI = { snack: function (t) { said = t; } };
route('/api/traffic-counts', { counts: [],
  notes: ['Free official counts are published for: California, Texas.'],
  sources: [], count: 0, error: 'No free official traffic counts here' });
var v = ctx.viewer;
v.camera.computeViewRectangle = function () {
  var r = Math.PI / 180;
  return { south: 33 * r, west: -119 * r, north: 36 * r, east: -116 * r };
};
v.camera.positionCartographic = { longitude: -118.2 * Math.PI / 180, latitude: 34.05 * Math.PI / 180, height: 9000 };
SDAMapsOverlays.init(ctx);
SDAMapsOverlays.setLayer('counts', true);
await settle();
return { asked: REQUESTS[REQUESTS.length - 1], said: said };
""")

scenario("counts_static_build", r"""
ctx.isStatic = true;
SDAMapsOverlays.init(ctx);
SDAMapsOverlays.setLayer('counts', true);
await settle();
return { status: status(4), req: REQUESTS.length };
""")


@pytest.fixture(scope="module")
def ran(tmp_path_factory):
    return run_scenarios(tmp_path_factory.mktemp("mapsoverlays"), ["mapsoverlays.js"], SCENARIOS)


@needs_node
def test_aqi_colours(ran):
    assert value(ran, "colours") == [
        "#00e400", "#ffff00", "#ff7e00", "#ff0000", "#8f3f97", "#7e0023"]


@needs_node
def test_aqi_edges_and_helpers(ran):
    r = value(ran, "bands_and_edges")
    assert r["edges"] == ["#00e400", "#00e400", "#ffff00", "#ffff00", "#ff7e00", "#ff7e00",
                          "#ff0000", "#ff0000", "#8f3f97", "#8f3f97", "#7e0023"]
    assert r["none"] == ["#808080"] * 5
    assert r["bands"] == ["Good", "Unhealthy for sensitive groups", "Hazardous", "No data"]
    assert r["q"] == "south=-90.000&west=179.000&north=10.123&east=-180.000"
    assert r["wrap"] == [-170, 170, 180, -180]


@needs_node
def test_panel(ran):
    r = value(ran, "panel")
    assert r["ok"] and r["title"] == "Traffic, transit and air"
    assert r["labels"] == ["Live traffic (TomTom)", "Transit lines (OpenRailwayMap)",
                           "Air quality (US AQI) and pollen", "Public GPS traces (OpenStreetMap)",
                           "Traffic counts with year (state DOTs)"]
    assert r["status"][0].startswith("Off.") and "free key" in r["status"][0]
    assert r["status"][1].startswith("Off.") and r["status"][2].startswith("Off.")
    assert [c[0] for c in r["chips"]] == [
        "0-50", "51-100", "101-150", "151-200", "201-300", "301+"]
    assert r["chips"][5][1] == "#7e0023"
    assert "TomTom" in r["credit"] and "OpenRailwayMap" in r["credit"]
    assert "OpenStreetMap" in r["credit"] and "CAMS" in r["credit"]
    assert r["layers"] == 0


@needs_node
def test_transit(ran):
    r = value(ran, "transit_on_off")
    assert r["on"]["urls"] == ["https://{s}.tiles.openrailwaymap.org/standard/{z}/{x}/{y}.png"]
    assert r["on"]["sub"] == ["a", "b", "c"]
    assert "OpenRailwayMap" in r["on"]["credit"] and "ODbL" in r["on"]["credit"]
    assert r["on"]["status"].startswith("Orange: main lines")
    assert "Hidden in photorealistic 3D" in r["hidden"]
    assert r["card"]["type"] == "map overlay" and r["card"]["name"] == "Transit lines overlay"
    assert dict(map(tuple, r["card"]["rows"]))["AT"] == "28.6000, 77.2000"
    assert r["after"] == 0 and r["status"].startswith("Off.") and r["none"] is None


@needs_node
def test_traffic_without_key_falls_back_to_simulated(ran):
    r = value(ran, "traffic_without_key")
    assert r["asking"] == "Asking the server for live traffic..."
    on = r["on"]
    assert "TOMTOM_API_KEY" in on["status"] and "measured road speeds" in on["status"]
    assert "simulated traffic layer [T]" in on["status"] and "not measurements" in on["status"]
    assert on["sim"] is True and on["layers"] == 0 and on["state"]["simTurnedOn"] is True
    assert r["simAfter"] is False and r["clicks"] == 2 and r["status"].startswith("Off.")


@needs_node
def test_traffic_leaves_a_simulated_layer_the_user_turned_on(ran):
    assert value(ran, "traffic_keeps_users_simulated_layer") == {"sim": True, "clicks": 0}


@needs_node
def test_traffic_with_key(ran):
    r = value(ran, "traffic_with_key")
    slot = int(datetime(2026, 11, 24, 2, 12, tzinfo=UTC).timestamp() * 1000)
    assert r["first"]["urls"] == [f"/api/tiles/traffic/{{z}}/{{x}}/{{y}}.png?_={slot}"]
    assert r["first"]["credit"] == "Traffic: TomTom" and r["first"]["sim"] is False
    assert r["first"]["status"].startswith("Green: free flow")
    assert "refreshed every 2 min (tiles from 02:12 UTC)" in r["first"]["status"]
    assert r["same"] == r["first"]["urls"]
    assert r["next"] == [f"/api/tiles/traffic/{{z}}/{{x}}/{{y}}.png?_={slot + 120000}"]
    assert r["refused"].endswith("live traffic returns tomorrow.")
    assert r["card"]["name"] == "Live traffic overlay"
    assert dict(map(tuple, r["card"]["rows"]))["TRAFFIC KEY"].startswith("Green: free flow")
    assert r["after"] == 0


@needs_node
def test_traffic_server_down(ran):
    assert value(ran, "traffic_server_down") == (
        "Live traffic needs this app's server, which did not answer.")


@needs_node
def test_air_cells(ran):
    r = value(ran, "air_draws_cells")
    assert r["name"] == "Air quality" and r["n"] == 3
    assert r["names"] == ["Air quality: Unhealthy (US AQI 157)",
                          "Air quality: Unhealthy (US AQI 169)", "Air quality: No data"]
    f = r["first"]
    assert f["rect"] == pytest.approx({"w": 76.895, "s": 28.39875, "e": 76.945, "n": 28.46125})
    assert f["colour"] == "#ff0000" and f["alpha"] == pytest.approx(0.33) and f["label"] == "157"
    assert f["type"] == "air quality" and f["cls"] == 2
    assert f["text"] == "#fff" and f["chip"] == "#ff0000"
    rows = dict(map(tuple, f["rows"]))
    assert rows["US AQI"] == "157" and rows["BAND"] == "Unhealthy"
    assert rows["PM2.5"] == "59.6 ug/m3"
    assert rows["OZONE"] == "34 ug/m3" and rows["HOUR"] == "02:00 UTC"
    assert "not a ground station" in rows["MEANING"] and "CAMS" in rows["SOURCE"]
    assert r["noLabel"] and r["greyed"] == "#808080"
    assert r["status"] == ("In view: median US AQI 163 (Unhealthy), worst 169 (Unhealthy). "
                           "CAMS model hour 02:00 UTC; a model estimate, not station readings.")
    assert r["req"] == ["/api/airquality?south=28.400&west=76.900&north=28.880&east=77.500"]


@needs_node
def test_air_pollen_choice(ran):
    r = value(ran, "air_pollen_choice")
    assert r["options"][0] == ["aqi", "US AQI"]
    assert [o[0] for o in r["options"][1:]] == ["alder", "birch", "grass", "mugwort", "olive",
                                                "ragweed"]
    assert r["options"][2][1] == "Birch pollen (Europe)"
    # Switching species redraws the cells already loaded: no second request.
    assert r["sameRequests"] and r["state"] == "birch"
    assert r["names"] == ["Birch pollen: Moderate (25.4 grains/m3)",
                          "Birch pollen: None (0 grains/m3)", "Birch pollen: No data"]
    assert r["colours"] == ["#fed976", "#c6dbef", "#808080"]
    assert r["label"] == "25" and r["type"] == "pollen"
    rows = dict(map(tuple, r["rows"]))
    assert rows["BIRCH POLLEN"] == "25.4 grains/m3 (Moderate)"
    assert rows["MUGWORT POLLEN"] == "0.7 grains/m3 (None)"
    assert "one general scale" in rows["POLLEN BANDS"] and rows["US AQI"] == "157"
    # The median of the two cells with values (25.4 and 0) is 12.7, shown as 13.
    assert r["status"].startswith("In view: birch pollen median 13 grains/m3 (Moderate), "
                                  "worst 25.4 (Moderate).")
    assert "Europe only" in r["status"]
    assert r["chips"] == ["<1", "1-9", "10-49", "50-199", "200+"]
    assert r["oliveNames"][0].startswith("Olive pollen: None")
    assert "olive pollen median 0" in r["oliveStatus"]
    assert r["back"].startswith("Air quality: ") and r["bogus"] == "aqi"


@needs_node
def test_air_pollen_no_data_outside_europe(ran):
    r = value(ran, "air_pollen_outside")
    assert r == ("No grass pollen values for this view: the CAMS pollen forecast covers Europe "
                 "only.")


@needs_node
def test_air_reload_rules(ran):
    r = value(ran, "air_reload_rules")
    assert r["same"] == 1 and r["moved"] == 2 and r["stale"] == 3
    assert r["last"] == "/api/airquality?south=51.300&west=-0.500&north=51.700&east=0.300"
    assert r["cleared"] == 0 and r["show"] is False and r["status"].startswith("Off.")


@needs_node
def test_air_failures(ran):
    r = value(ran, "air_failures_are_sentences")
    assert r["upstream"].startswith("Open-Meteo's free air-quality allowance is used up")
    assert r["bad"] == "Air quality did not load (Empty bounding box)."
    assert r["odd"] == "Air quality did not load (the answer was not understood)."
    assert r["offline"] == "Air quality did not load (offline)."
    assert r["n"] == 0


@needs_node
def test_static_build(ran):
    r = value(ran, "static_build")
    assert "static demo" in r["air"] and "static demo" in r["traffic"] and r["req"] == 0


@needs_node
def test_set_enabled(ran):
    r = value(ran, "set_enabled")
    assert r["on"]["on"] == {"traffic": False, "transit": True, "air": True, "gps": False,
                             "counts": False}
    assert r["on"]["airPoints"] == 3
    assert r["off"]["on"] == {"traffic": False, "transit": False, "air": False, "gps": False,
                              "counts": False}


def test_module_text_rules():
    text = MODULE.read_text(encoding="utf-8")
    assert text.isascii() and "innerHTML" not in text
    assert "TOMTOM_API_KEY" in text and "api.tomtom.com" not in text  # the key stays server-side


@needs_node
def test_gps_traces_layer_with_credit(ran):
    r = value(ran, "gps_traces_on_off")
    assert r["off"].startswith("Off.") and "GPS traces" in r["off"]
    assert r["on"]["urls"] == ["https://gps-tile.openstreetmap.org/lines/{z}/{x}/{y}.png"]
    assert r["on"]["credit"].startswith("GPS traces: OpenStreetMap contributors")
    assert r["on"]["max"] == 20 and r["on"]["state"]["gps"] is True
    assert "direction of travel" in r["on"]["status"]
    assert "Hidden in photorealistic 3D" in r["hidden"]
    assert r["card"]["type"] == "map overlay" and r["card"]["name"] == "GPS traces overlay"
    rows = dict(map(tuple, r["card"]["rows"]))
    assert "gps-tile.openstreetmap.org" in rows["GPS TRACES SOURCE"]
    assert r["after"] == 0 and r["status"].startswith("Off.")
    assert "OpenStreetMap contributors" in r["credit"] and "Caltrans" in r["credit"]
    assert r["helpers"][0] == r["on"]["urls"][0] and r["helpers"][1] == r["on"]["credit"]


@needs_node
def test_counts_draw_with_year(ran):
    r = value(ran, "counts_draw_with_year")
    assert r["off"].startswith("Off.") and "year" in r["off"]
    assert r["n"] == 3 and r["type"] == "traffic count"
    assert r["names"][0] == "Traffic count: 293,000 vehicles a day (2024), 110"
    rows = dict(map(tuple, r["rows"]))
    assert rows["VEHICLES A DAY"].startswith("293,000")
    assert rows["YEAR"] == "2024 (the year of the whole published dataset)"
    assert rows["SOURCE"] == "Traffic counts: Caltrans Traffic Census Program"
    assert rows["LICENCE"].startswith("Public data") and rows["DATASET"].startswith("https://")
    assert rows["AHEAD AADT"] == "293000" and "not live" in rows["MEANING"]
    assert dict(map(tuple, r["tx"]))["YEAR"] == "2025 (the year of this count)"
    assert r["label"] == "293k (2024)"
    assert r["colours"] == ["#d73027", "#4daf4a", "#fc8d59"]
    assert r["status"].startswith("3 counts in view, years 2024 to 2025")
    assert "Caltrans Traffic Census Program" in r["status"] and "not live" in r["status"]
    assert r["req"][-1].startswith("/api/traffic-counts?south=34.030&west=-118.300")
    assert r["state"]["counts"] == 3 and r["state"]["countsOn"] is True
    assert r["fmt"] == ["5,610", "293,000", "999", "0"]
    assert r["short"] == ["5.6k", "293k", "999", "12k"]


@needs_node
def test_counts_reload_rules_and_failures(ran):
    r = value(ran, "counts_rules_and_failures")
    assert r["same"] == r["first"]
    assert r["wide"]["req"] == r["first"] and r["wide"]["n"] == 0
    assert r["wide"]["status"] == (
        "Zoom in to see traffic counts (the view is wider than 1 degree).")
    assert r["none"].startswith("No free official traffic counts here.")
    assert "California" in r["none"]
    assert r["bad"] == "Traffic counts did not load (Zoom in to see traffic counts)."
    assert r["offline"].startswith("Traffic counts did not load (")
    assert r["after"].startswith("Off.") and r["state"]["counts"] == 0


@needs_node
def test_counts_static_build(ran):
    r = value(ran, "counts_static_build")
    assert r["status"] == "Traffic counts need the app's server; the static demo has none."
    assert r["req"] == 0


def test_movement_text_rules():
    text = MODULE.read_text(encoding="utf-8")
    assert "gps-tile.openstreetmap.org/lines/{z}/{x}/{y}.png" in text
    assert "GPS traces: OpenStreetMap contributors" in text
    assert "/api/traffic-counts" in text and "Live congestion" in text
    assert "level of service" in text  # said to be out, never drawn


@needs_node
def test_counts_in_a_tilted_view_and_a_place_with_none_is_said(ran):
    r = value(ran, "counts_tilted")
    assert "south=33.750&west=-118.562&north=34.350&east=-117.838" in r["asked"]
    assert r["said"].startswith("No free official traffic counts here")
