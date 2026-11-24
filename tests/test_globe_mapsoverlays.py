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
                           "Air quality (US AQI)"]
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
    assert r["on"]["on"] == {"traffic": False, "transit": True, "air": True}
    assert r["on"]["airPoints"] == 3
    assert r["off"]["on"] == {"traffic": False, "transit": False, "air": False}


def test_module_text_rules():
    text = MODULE.read_text(encoding="utf-8")
    assert text.isascii() and "innerHTML" not in text
    assert "TOMTOM_API_KEY" in text and "api.tomtom.com" not in text  # the key stays server-side
