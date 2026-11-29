# ruff: noqa: E501  (embedded JavaScript)
"""Flights to a place (static/js/flight.js) and how far off a search stops.

The path is arithmetic and checked as such: it starts and ends exactly where it should,
climbs on a long trip, looks straight down while it is high, and the ground it looks at
goes one way. The camera part runs under Node's `vm` with a fake camera.
"""

from __future__ import annotations

import pytest

from tests.globe_vm import NODE, run_scenarios, value

pytestmark = pytest.mark.skipif(NODE is None, reason="node is not installed")

PRELUDE = r"""
var DENVER = { lat: 39.74, lon: -104.99, ground: 1600, range: 15000, heading: 350, pitch: -45 };
var PARIS = { lat: 48.86, lon: 2.35, ground: 35, range: 12000, heading: 20, pitch: -40 };
function run(a, b, n) { var p = window.SDAFlight.plan(a, b), out = [];
  for (var i = 0; i <= n; i++) out.push(p.at(i / n)); return { seconds: p.seconds, at: out }; }
var FRAMES = []; window.requestAnimationFrame = function (f) { FRAMES.push(f); };
function tick(t) { FRAMES.splice(0).forEach(function (f) { f(t); }); }
function globe() {
  var canvas = new El('canvas'); canvas.clientWidth = 1440; canvas.clientHeight = 900;
  var looks = [];
  var cam = { positionCartographic: { latitude: 0.5, longitude: 0.2, height: 2e7 }, heading: 0, pitch: -1.57,
    right: { x: 1, y: 0, z: 0 }, directionWC: { x: 0, y: 0, z: -1 }, upWC: { x: 0, y: 1, z: 0 }, direction: { x: 0, y: 0, z: -1 }, up: { x: 0, y: 1, z: 0 },
    getPickRay: function () { return null; }, pickEllipsoid: function () { return null; },
    lookAt: function (c, hpr) { looks.push(hpr); }, lookAtTransform: function () {}, setView: function () {},
    cancelFlight: function () {} };
  return { camera: cam, looks: looks, scene: { canvas: canvas, mode: 3, globe: { ellipsoid: {} }, requestRender: function () {} } };
}
Cesium.SceneMode = { SCENE3D: 3, SCENE2D: 2 };
Cesium.HeadingPitchRange = function (h, p, r) { this.h = h; this.p = p; this.r = r; };
Cesium.Cartesian3.lerp = Cesium.Cartesian3.lerp || function (a) { return a; };
Cesium.Cartesian3.normalize = Cesium.Cartesian3.normalize || function (a) { return a; };
Cesium.Cartesian3.clone = Cesium.Cartesian3.clone || function (a) { return a; };
Cesium.Matrix4 = Cesium.Matrix4 || { IDENTITY: {} };
Cesium.Cartesian3.dot = function (a, b) { return a.x * b.x + a.y * b.y + a.z * b.z; };
"""

SCENARIOS = {
    "ocean": "return run(DENVER, PARIS, 40);",
    "next_door": "return run(DENVER, { lat: 39.76, lon: -105.0, ground: 1600, range: 9000, heading: 0, pitch: -30 }, 40);",
    "zoom_only": "return run(DENVER, Object.assign({}, DENVER, { range: 500 }), 20);",
    "opposite": "return run({ lat: 10, lon: 20, ground: 0, range: 2e6, heading: 0, pitch: -90 }, { lat: -10, lon: -160, ground: 0, range: 2e6, heading: 0, pitch: -90 }, 20);",
    "arrives": r"""
  var v = globe(), done = 0;
  var s = window.SDAFlight.go(v, PARIS, { complete: function () { done++; } });
  tick(0); tick(s * 500); tick(s * 1000 + 1);
  var last = v.looks[v.looks.length - 1];
  return { s: s, done: done, r: last.r, p: last.p, left: FRAMES.length, flying: window.SDAFlight.flying(),
    listening: (v.scene.canvas.listeners.wheel || []).length };
""",
    "a_press_stops_it": r"""
  var v = globe(), cancelled = 0;
  window.SDAFlight.go(v, PARIS, { cancel: function () { cancelled++; } });
  tick(0); tick(100); var n = v.looks.length;
  v.scene.canvas.listeners.pointerdown.slice().forEach(function (f) { f({}); });
  tick(200); tick(9000);
  return { n: n, after: v.looks.length, cancelled: cancelled, flying: window.SDAFlight.flying() };
""",
    "another_module_takes_the_camera": r"""
  var v = globe(), cancelled = 0;
  window.SDAFlight.go(v, PARIS, { cancel: function () { cancelled++; } });
  tick(0); tick(100); var n = v.looks.length;
  v.camera._currentFlight = {};
  tick(200); tick(9000);
  return { n: n, after: v.looks.length, cancelled: cancelled, left: FRAMES.length, flying: window.SDAFlight.flying() };
""",
    "reduced_motion": r"""
  window.matchMedia = function () { return { matches: true }; };
  var v = globe(); var s = window.SDAFlight.go(v, PARIS);
  return { s: s, looks: v.looks.length, r: v.looks[0].r, frames: FRAMES.length };
""",
    "flat_map": "var v = globe(); v.scene.mode = 2; return window.SDAFlight.go(v, PARIS);",
    "search_uses_it": r"""
  var v = globe(), went = [];
  window.SDAFlight.go = function (viewer, to) { went.push(to); return 3; };
  window.SDAGroundView = { clearView: function () { return Promise.resolve({ heading: 45, pitch: -38, range: 9000, ground: 1210 }); } };
  var ok = window.SDAOmniSearch.flyToTarget(v, -119.6, 37.74, { range: 9000, pitch: -30 });
  await Promise.resolve(); await Promise.resolve();
  return { ok: ok, to: went };
""",
    "countries": r"""
  function f(name, box, aspect) { return window.SDAOmniSearch.placeView({ kind: 'place', name: name,
    extra: { type: 'country', bbox: box } }, aspect); }
  return { france: f('France', [-178, -50, 172, 51.1], 1.6), us: f('United States', [-180, 18, 180, 72], 1.6),
    phone: f('France', [-178, -50, 172, 51.1], 0.46), swiss: f('Switzerland', [5.96, 45.8, 10.5, 47.8], 1.6) };
""",
}


@pytest.fixture(scope="module")
def ran(tmp_path_factory: pytest.TempPathFactory) -> dict:
    return run_scenarios(tmp_path_factory.mktemp("fl"), ["omnisearch.js", "flight.js"], SCENARIOS, PRELUDE)


def test_a_long_flight_starts_and_ends_exactly_and_looks_down_at_the_top(ran: dict) -> None:
    r = value(ran, "ocean")
    a, b, top = r["at"][0], r["at"][-1], max(r["at"], key=lambda p: p["range"])
    assert (a["lat"], a["lon"]) == (pytest.approx(39.74), pytest.approx(-104.99))
    assert (a["range"], a["pitch"]) == (pytest.approx(15000), pytest.approx(-45))
    assert (b["lat"], b["lon"]) == (pytest.approx(48.86), pytest.approx(2.35))
    assert (b["range"], b["pitch"]) == (pytest.approx(12000), pytest.approx(-40))
    assert (b["heading"] - 20) % 360 == pytest.approx(0, abs=1e-6)
    # The place is never swung out of the frame: from 600 km up the view looks straight down.
    assert all(p["pitch"] < -80 for p in r["at"] if p["range"] > 1e6)
    assert 2e6 < top["range"] <= 1.5e7 and top["pitch"] < -85
    assert 3 < r["seconds"] <= 5.5


def test_the_ground_looked_at_goes_one_way_along_the_great_circle(ran: dict) -> None:
    pts = value(ran, "ocean")["at"]
    lons = [p["lon"] for p in pts]
    assert lons == sorted(lons)
    assert max(p["lat"] for p in pts) > 52  # the great circle, not the parallel
    for p in value(ran, "opposite")["at"]:
        assert -90 <= p["lat"] <= 90


def test_a_short_hop_neither_climbs_out_nor_turns_down(ran: dict) -> None:
    r = value(ran, "next_door")
    assert max(p["range"] for p in r["at"]) < 16000
    assert min(p["pitch"] for p in r["at"]) >= -45.01
    assert r["seconds"] < 2.5
    zoom = value(ran, "zoom_only")["at"]
    assert zoom[-1]["range"] == pytest.approx(500)
    assert all(a["range"] >= b["range"] for a, b in zip(zoom, zoom[1:], strict=False))


def test_it_arrives_a_press_stops_it_and_reduced_motion_jumps(ran: dict) -> None:
    r = value(ran, "arrives")
    assert r["done"] == 1 and r["r"] == 12000 and r["p"] == pytest.approx(-40 * 3.141592653589793 / 180)
    assert r["left"] == 0 and r["flying"] is False and r["listening"] == 0
    p = value(ran, "a_press_stops_it")
    assert p["n"] == p["after"] and p["cancelled"] == 1 and p["flying"] is False
    m = value(ran, "reduced_motion")
    assert m["s"] == 0 and m["looks"] == 1 and m["r"] == 12000 and m["frames"] == 0
    assert value(ran, "flat_map") is None


def test_a_flight_the_camera_is_on_already_ends_ours(ran: dict) -> None:
    r = value(ran, "another_module_takes_the_camera")
    assert r["n"] == r["after"] and r["cancelled"] == 1
    assert r["left"] == 0 and r["flying"] is False


def test_a_search_flies_to_the_side_nothing_hides(ran: dict) -> None:
    r = value(ran, "search_uses_it")
    assert r["ok"] is True
    assert r["to"] == [{"lon": -119.6, "lat": 37.74, "ground": 1210, "range": 9000,
                        "heading": 45, "pitch": -38}]


def test_a_country_is_its_mainland_and_fits_the_window(ran: dict) -> None:
    r = value(ran, "countries")
    assert 1.5e6 < r["france"]["range"] < 2.6e6 and r["france"]["at"] == [pytest.approx(2.2), pytest.approx(46.2)]
    assert 3.5e6 < r["us"]["range"] < 6.5e6
    assert r["phone"]["range"] > r["france"]["range"] * 0.8
    assert 2.5e5 < r["swiss"]["range"] < 6e5 and "at" not in r["swiss"]
