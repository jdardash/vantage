# ruff: noqa: E501  (embedded JavaScript)
"""Where the camera stands relative to the ground (static/js/groundview.js).

An old share link's height was written on a globe with no terrain, and with terrain on the
Kano link (465 m, ground 460 m) opened on the street (seen 2026-11-29).
"""

from __future__ import annotations

import pytest

from tests.globe_vm import JS_DIR, NODE, run_scenarios, value

PAGE = JS_DIR.parent.parent / "worldview.html"
pytestmark = pytest.mark.skipif(NODE is None, reason="node is not installed")

PRELUDE = r"""
var D = Math.PI / 180;
Cesium.Math = { toRadians: function (d) { return d * D; } };
Cesium.EllipsoidTerrainProvider = function () { this.tilingScheme = {}; };
Cesium.Cartesian3.fromDegrees = function (lon, lat, h) { return [lon, lat, h]; };
Cesium.Cartographic = { fromDegrees: function (lon, lat) { return { lon: lon, lat: lat }; } };
var GROUND = function () { return 460; }, SAMPLED = 0;
Cesium.sampleTerrain = function (tp, level, cs) {
  SAMPLED += cs.length;
  cs.forEach(function (c) { c.height = GROUND(c.lon, c.lat); });
  return Promise.resolve(cs);
};
function view(terrain) {
  var subs = [];
  var v = { sets: [], scene: { globe: { getHeight: function () { return v.drawn; },
    terrainProviderChanged: { addEventListener: function (f) { subs.push(f);
      return function () { subs.splice(subs.indexOf(f), 1); }; }, subs: subs } } },
    terrainProvider: terrain ? { tilingScheme: {} } : new Cesium.EllipsoidTerrainProvider(),
    camera: { setView: function (o) {
      v.sets.push([Math.round(o.destination[2]), Math.round(o.orientation.pitch / D)]);
      v.camera.positionCartographic = { longitude: o.destination[0] * D, latitude: o.destination[1] * D };
    } } };
  v.turnOn = function () { v.terrainProvider = { tilingScheme: {} }; subs.slice().forEach(function (f) { f(); }); };
  return v;
}
var KANO = { v: '1', c: '8.52,12.0,465,0.00,-35.00,0.00' };
"""

SCENARIOS = {
    "old_link": r"""
  var v = view(true); var h = await window.SDAGroundView.applyCamera(Cesium, v, KANO);
  return { h: h, sets: v.sets };
""",
    "old_link_before_terrain": r"""
  var v = view(false); var job = window.SDAGroundView.applyCamera(Cesium, v, KANO);
  var first = v.sets.slice(); v.turnOn(); var h = await job;
  return { first: first, h: h, left: v.scene.globe.terrainProviderChanged.addEventListener.length };
""",
    "moved_meanwhile": r"""
  var v = view(false); var job = window.SDAGroundView.applyCamera(Cesium, v, KANO);
  v.camera.positionCartographic = { longitude: 9 * D, latitude: 12 * D }; v.turnOn(); await job;
  return v.sets.length;
""",
    "new_links": r"""
  var G = window.SDAGroundView, v = view(true), out = [];
  for (var more of [{ ag: '300' }, { e: '1' }, { ag: '5' }, { ag: 'x' }]) {
    out.push(await G.applyCamera(Cesium, v, Object.assign({}, KANO, more)));
  }
  out.push(await G.applyCamera(Cesium, v, { c: '8,12,20000000' }), await G.applyCamera(Cesium, v, { c: 'a,b' }));
  return out;
""",
    "written": r"""
  var G = window.SDAGroundView, v = view(true), at = { height: 1000.4 };
  v.drawn = 460; var known = G.shareFields(Cesium, v, at);
  v.drawn = undefined; var unknown = G.shareFields(Cesium, v, at);
  return [known, unknown, G.shareFields(Cesium, view(false), at), G.shareFields(Cesium, v, null)];
""",
    "a_wall_to_the_south": r"""
  var G = window.SDAGroundView, v = view(true);
  GROUND = function (lon, lat) { return lat < 37.735 ? 2400 : 1200; };  // a valley wall south of it
  var r = await G.clearView(Cesium, v, -119.6, 37.74, { range: 9000, pitch: -30 });
  GROUND = function () { return 1200; };
  var open = await G.clearView(Cesium, v, -119.6, 37.74, { range: 9000, pitch: -30 });
  GROUND = function (lon, lat) { return Math.hypot(lon + 119.6, lat - 37.74) > 0.005 ? 3500 : 1200; };
  var pit = await G.clearView(Cesium, v, -119.6, 37.74, { range: 4000, pitch: -20 });
  var off = await G.clearView(Cesium, view(false), 0, 0, { range: 4000, pitch: -20 });
  return { wall: r, open: open, pit: pit, off: off };
""",
}


@pytest.fixture(scope="module")
def ran(tmp_path_factory: pytest.TempPathFactory) -> dict:
    return run_scenarios(tmp_path_factory.mktemp("gv"), ["groundview.js"], SCENARIOS, PRELUDE)


def test_an_old_link_keeps_its_height_above_the_ground(ran: dict) -> None:
    r = value(ran, "old_link")
    assert r["h"] == 925 and r["sets"] == [[465, -35], [925, -35]]


def test_an_old_link_is_lifted_when_the_terrain_arrives(ran: dict) -> None:
    r = value(ran, "old_link_before_terrain")
    assert r["first"] == [[465, -35]] and r["h"] == 925


def test_a_view_the_person_has_moved_is_left_alone(ran: dict) -> None:
    assert value(ran, "moved_meanwhile") == 1


def test_a_new_link_says_what_its_height_is_from_and_never_lands_in_the_ground(ran: dict) -> None:
    # 300 above ground; a fixed 465 m is 5 m up, so 30; 5 above, so 30; a bad ag is an old link.
    assert value(ran, "new_links") == [760, 490, 490, 925, 20000000, None]
    assert value(ran, "written") == [["ag=540"], ["e=1"], ["ag=1000"], []]


def test_a_place_is_seen_from_the_side_nothing_hides_it_from(ran: dict) -> None:
    r = value(ran, "a_wall_to_the_south")
    assert r["open"]["heading"] == 0 and r["open"]["pitch"] == -30 and r["open"]["ground"] == 1200
    assert r["wall"]["heading"] != 0 and r["wall"]["pitch"] == -30
    assert r["pit"]["pitch"] < -50
    assert r["off"] == {"heading": 0, "pitch": -20, "range": 4000, "ground": 0}


def test_the_page_opens_and_writes_links_through_it() -> None:
    page = PAGE.read_text(encoding="utf-8")
    assert "if (q.c) SDAGroundView.applyCamera(Cesium, viewer, q);" in page
    assert "SDAGroundView.shareFields(Cesium, viewer, carto)" in page
