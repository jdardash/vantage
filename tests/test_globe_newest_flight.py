# ruff: noqa: E501  (embedded JavaScript)
"""The newest pick, drag, wheel, key or Escape wins (static/js/flight.js, omnisearch.js).

Pick Paris, then the space station: the flight to Paris must not arrive later. The real
search, flight, place card and map tools run under Node with a camera that records where it
was sent. The clear view of a place, its place search and its route are answered by hand, so
the second pick falls into the wait each time.
"""

from __future__ import annotations

import json
import subprocess

import pytest

from tests import globe_ux_harness as h
from tests import test_globe_directions, test_globe_maptools
from tests.globe_vm import run_scenarios, value

pytestmark = pytest.mark.skipif(h.NODE is None, reason="node is not installed")

EXTRA = r"""
var PARIS = { kind: 'place', id: 'p', name: 'Paris', tier: 0, lat: 48.85, lon: 2.35, detail: 'France', extra: {} };
var ISS = { kind: 'satellite', id: '25544', name: 'ISS', extra: { norad_id: 25544 } };
var SATS = [{ noradId: 25544, name: 'ISS (ZARYA)', lastLat: 10, lastLon: 20, lastAlt: 420, regime: 'LEO' }];
// The page with the real modules on it; `clear()` answers the wait for Paris's clear view.
function world() {
  var k = makeCtx({});
  k.ctx.satEngine = { sats: SATS, byNoradId: { 25544: SATS[0] }, selectedId: null };
  var w = { k: k, cam: k.ctx.viewer.camera, canvas: k.ctx.viewer.scene.canvas, flew: [], answer: null, went: 0 };
  k.ctx.selectSatellite = function () {};
  if (window.SDAFlight.watch) window.SDAFlight.watch(Cesium, k.ctx.viewer);
  window.SDAGroundView = { clearView: function () { return new Promise(function (ok) { w.answer = ok; }); } };
  window.SDAFlight.go = function (viewer, to) { w.flew.push([to.lat, to.lon]); return 3; };
  window.SDAOmniSearch.init(k.ctx);
  window.SDAWhatsHere.init(k.ctx);
  w.clear = async function () { if (w.answer) w.answer({ heading: 0, pitch: -40, range: 9000, ground: 10 }); await settle(); };
  w.card = function () { return byClass(document.body, 'wh-card').length; };
  return w;
}
var answer = null;
// The one request that matters is answered by hand; everything else is off.
function hold(part, body) {
  window.fetch = function (u) { return String(u).indexOf(part) < 0 ? Promise.reject(new Error('off')) :
    new Promise(function (ok) { answer = function () { ok({ ok: true, status: 200, json: function () { return Promise.resolve(body); } }); }; }); };
}
var BOX = new El('div'); BOX.id = 'search-box';
var BOX_IN = new El('input'); BOX_IN.id = 'search-input'; BOX.appendChild(BOX_IN);
var BOX_OUT = new El('div'); BOX_OUT.id = 'search-results'; BOX.appendChild(BOX_OUT);
document.body.appendChild(BOX);
function where(f) { var d = f.destination; return d ? [d.lat, d.lon] : null; }
"""

FLIGHT = (h.JS_DIR / "flight.js").read_text(encoding="utf-8")
SCENARIOS: dict[str, str] = {}


def scenario(name: str, body: str) -> None:
    SCENARIOS[name] = body


scenario("iss", r"""
  var w = world();
  window.SDAOmniSearch.pick(PARIS);
  window.SDAOmniSearch.pick(ISS);
  await w.clear();
  return { flew: w.flew, last: where(w.cam.flights[w.cam.flights.length - 1]), card: w.card() };
""")

for how, act in {
    "press": "w.canvas.fire('pointerdown', {});", "wheel": "w.canvas.fire('wheel', {});",
    "touch": "w.canvas.fire('touchstart', {});",
    "key": "fire(document, 'keydown', { key: 'ArrowLeft' });",
    "escape": "fire(document, 'keydown', { key: 'Escape' });",
    "preset": "w.cam.flyTo({ destination: Cesium.Cartesian3.fromDegrees(139.7, 35.7, 9000) });",
    "rail": "w.cam.flyToBoundingSphere({ center: Cesium.Cartesian3.fromDegrees(139.7, 35.7, 0) }, {});",
    "share": "w.cam.cancelFlight();",
    "chosen": "fire(document, 'sda:satellite-selected', {});",
}.items():
    scenario("then_" + how, f"""
  var w = world();
  window.SDAOmniSearch.pick(PARIS);
  var before = w.card();
  {act}
  await w.clear();
  return [before, w.flew.length, w.card()];
""")

for how, act in {
    "shift": "fire(document, 'keydown', { key: 'Shift' });",
    "tab": "fire(document, 'keydown', { key: 'Tab' });",
    "typing": "fire(document, 'keydown', { key: 'a', target: new El('input') });",
    "held_enter": "fire(document, 'keydown', { key: 'x', repeat: true });",
    "layer": "window.SDAOmniSearch.pick({ kind: 'layer', id: 'x', name: 'X' });",
}.items():
    scenario("not_" + how, f"""
  var w = world();
  window.SDAOmniSearch.pick(PARIS);
  {act}
  await w.clear();
  return [w.flew.length, w.card()];
""")

scenario("arrived_card_stays", r"""
  var w = world(), done;
  window.SDAFlight.go = function (viewer, to, o) { done = (o || {}).complete || function () {}; return 3; };
  window.SDAOmniSearch.pick(PARIS);
  await w.clear(); done();
  w.canvas.fire('wheel', {});
  var afterWheel = w.card();
  w.cam.flyTo({ destination: Cesium.Cartesian3.fromDegrees(2.36, 48.86, 3000) });
  var afterZoom = w.card();
  w.cam.flyTo({ destination: Cesium.Cartesian3.fromDegrees(139.7, 35.7, 9000) });
  return [afterWheel, afterZoom, w.card()];
""")

MAPTOOLS: dict[str, str] = {}
ROUTE: dict[str, str] = {}
MOVED = {"nothing": "", "iss": "cam.flyTo({ destination: null, duration: 1 }); cam.flown = null;",
         "drag": "cam.canvas_.fire('pointerdown', {});"}
MEANWHILE = {
    "nothing": "", "iss": "window.SDAOmniSearch.pick(ISS);",
    "drag": "w.canvas.fire('pointerdown', {});",
    "escape": "fire(document, 'keydown', { key: 'Escape', target: document.body });",
}

for act, js in MEANWHILE.items():
    scenario("search_" + act, f"""
  hold('/api/search', {{ results: [PARIS] }});
  var w = world();
  var box = document.getElementById('search-input');
  box.value = 'paris'; box.fire('keydown', {{ key: 'Enter' }}); await settle();
  {js}
  answer(); await settle(); await w.clear();
  return [w.flew.length, w.card()];
""")
    scenario("random_" + act, f"""
  hold('/api/cameras/random', {{ rid: 3, lat: 48.85, lon: 2.35, name: 'C' }});
  var w = world();
  function Points() {{}}
  Points.prototype = {{ add: function () {{ return {{}}; }}, removeAll: function () {{}} }};
  Cesium.PointPrimitiveCollection = Cesium.LabelCollection = Points;
  window.SDACameras.init(w.k.ctx); await settle();
  all(document.body).filter(function (x) {{ return x.tagName === 'BUTTON' && /random/i.test(x.textContent); }})[0].fire('click');
  await settle();
  {js}
  answer(); await settle();
  return w.cam.flights.some(function (f) {{ var at = where(f); return at && at[0] === 48.85; }});
""")
    if act not in MOVED:
        continue
    MAPTOOLS[act] = f"""
  var s = start({{ api: 'http://x' }}), cam = s.ctx.viewer.camera;
  cam.canvas_ = s.ctx.viewer.scene.canvas;
  if (window.SDAFlight.watch) window.SDAFlight.watch(Cesium, s.ctx.viewer);
  route('http://x/api/geocode?q=Paris', {{ results: [{{ name: 'Paris', type: 'city', lat: 48.8566, lon: 2.3522 }}] }});
  var asked = s.mt.goTo('Paris');
  {MOVED[act]}
  await asked;
  return calls.some(function (c) {{ return c[0] === 'flyTo' && c[1].duration === 1.6; }});
"""
    ROUTE[act] = f"""
  route('/api/directions', DRIVE);
  var cam = v.camera; cam.canvas_ = v.canvas;
  if (window.SDAFlight.watch) window.SDAFlight.watch(Cesium, v);
  SDADirections.init(ctx);
  inputs()[0].value = '12.0, 8.52'; inputs()[1].value = '12.1, 8.60';
  buttonNamed(ctx.mount, 'GET DIRECTIONS').fire('click');
  {MOVED[act]}
  await settle();
  return [!!SDADirections._state().route, !!cam.flown];
"""

MAPTOOLS["pin"] = """
  var s = start({ api: 'http://x' });
  await s.mt.goTo('48.8584, 2.2945');
  function pin() { return s.mt.dataSources.drawings.entities.values.filter(function (e) { return e.id === 'mt-goto'; }).length; }
  var before = pin();
  (window.SDAFlight.begin || function () {})();
  return [before, pin()];
"""

@pytest.fixture(scope="module")
def ran(tmp_path_factory):
    return h.run(tmp_path_factory.mktemp("newest"),
                 ["flight.js", "satsearch.js", "maptools.js", "omnisearch.js", "whatshere.js", "cameras.js", "directions.js"],
                 SCENARIOS, extra_prelude=EXTRA)


def test_paris_then_the_station_stays_at_the_station(ran):
    assert ran["iss"] == {"flew": [], "last": [10, 20], "card": 0}


@pytest.mark.parametrize("how", ["press", "wheel", "touch", "key", "escape", "preset", "rail", "share", "chosen"])
def test_whatever_comes_after_calls_off_the_flight_the_card_and_the_pin(ran, how):
    assert ran["then_" + how] == [1, 0, 0]


@pytest.mark.parametrize("how", ["shift", "tab", "typing", "held_enter", "layer"])
def test_what_is_not_about_the_view_does_not(ran, how):
    assert ran["not_" + how] == [1, 1]


def test_a_card_whose_place_was_reached_goes_only_with_another_place(ran):
    assert ran["arrived_card_stays"] == [1, 1, 0]


@pytest.mark.parametrize(("act", "want"), [("nothing", [1, 1]), ("iss", [0, 0]), ("drag", [0, 0]), ("escape", [0, 0])])
def test_a_search_still_out_does_not_fly_later(ran, act, want):
    assert ran["search_" + act] == want


@pytest.fixture(scope="module")
def maptools(tmp_path_factory):
    work = tmp_path_factory.mktemp("newest_mt")
    (work / "driver.js").write_text(test_globe_maptools.DRIVER, encoding="utf-8")
    (work / "prelude.js").write_text(test_globe_maptools.PRELUDE + FLIGHT, encoding="utf-8")
    (work / "scenarios.json").write_text(json.dumps(MAPTOOLS), encoding="utf-8")
    out = subprocess.run([h.NODE, str(work / "driver.js"), str(work / "prelude.js"),
                          str(h.JS_DIR / "maptools.js"), str(work / "scenarios.json")],
                         capture_output=True, text=True, encoding="utf-8", timeout=120, check=False)
    assert out.returncode == 0, out.stderr
    return h.Ran(json.loads(out.stdout))


@pytest.fixture(scope="module")
def routed(tmp_path_factory):
    return run_scenarios(tmp_path_factory.mktemp("newest_dir"), ["flight.js", "directions.js"], ROUTE,
                         (
        test_globe_directions.EXTRA
        .replace("__DRIVE__", test_globe_directions._route("osrm_car_kano.json", test_globe_directions.parse_osrm))
        .replace("__TRANSIT__", test_globe_directions._route("transitous_plan.json", test_globe_directions.parse_transit))))


@pytest.mark.parametrize("act", list(MOVED))
def test_a_place_the_map_tools_looked_up(maptools, act):
    assert maptools[act] is (act == "nothing")


@pytest.mark.parametrize("act", list(MEANWHILE))
def test_a_camera_the_server_chose(ran, act):
    assert ran["random_" + act] is (act == "nothing")


@pytest.mark.parametrize("act", list(MOVED))
def test_a_route_is_drawn_and_only_flown_to_when_nothing_came_after(routed, act):
    assert value(routed, act) == [True, act == "nothing"]


def test_the_map_tools_pin_goes_with_the_next_pick(maptools):
    assert maptools["pin"] == [1, 0]
