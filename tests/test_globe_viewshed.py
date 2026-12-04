"""Tests for the viewshed globe module (static/js/viewshed.js).

Runs under Node's `vm` with the DOM stub and fake Cesium from tests/globe_vm.py, plus a
fake terrain sampler. Nothing is fetched: the viewshed is worked out from the heights the
globe's terrain provider (and, when shown, the 3D tiles) answer.
"""

from __future__ import annotations

import math

import pytest

from tests.globe_vm import NODE, run_scenarios, value

needs_node = pytest.mark.skipif(NODE is None, reason="node is not installed")

R_EFF = 6371008.8 / (1 - 0.13)

EXTRA = r"""
Cesium.Cartographic.fromDegrees = function (lon, lat, h) {
  return { longitude: lon * Math.PI / 180, latitude: lat * Math.PI / 180, height: h || 0 };
};
Cesium.Cartographic.fromRadians = function (lon, lat, h) {
  return { longitude: lon, latitude: lat, height: h || 0 };
};
function EllipsoidTerrainProvider() {}
Cesium.EllipsoidTerrainProvider = EllipsoidTerrainProvider;
function Cesium3DTileset() { this.show = true; }
Cesium.Cesium3DTileset = Cesium3DTileset;
Cesium.ScreenSpaceEventType = { LEFT_CLICK: 'LEFT_CLICK' };
var HANDLERS = [];
Cesium.ScreenSpaceEventHandler = function () { this.actions = {}; HANDLERS.push(this); };
Cesium.ScreenSpaceEventHandler.prototype.setInputAction = function (fn, t) {
  this.actions[t] = fn; };
Cesium.ScreenSpaceEventHandler.prototype.destroy = function () { this.destroyed = true; };
// Terrain: flat at 0 m unless a scenario sets GROUND(lonDeg, latDeg).
var GROUND = function () { return 0; };
var LEVELS = [];
var SAMPLED = 0;
Cesium.sampleTerrain = function (provider, level, cartos) {
  LEVELS.push(level);
  SAMPLED += cartos.length;
  cartos.forEach(function (c) { c.height = GROUND(c.longitude * 180 / Math.PI,
    c.latitude * 180 / Math.PI); });
  return Promise.resolve(cartos);
};
Cesium.sampleTerrainMostDetailed = function (provider, cartos) {
  return Cesium.sampleTerrain(provider, 99, cartos);
};
var INTEL = [];
var v = makeViewer();
v.terrainProvider = new EllipsoidTerrainProvider();
var ctx = { viewer: v, mount: new El('div'), addIntelItem: function (t) { INTEL.push(t); } };
function prop(p) { return p && typeof p.getValue === 'function' ? p.getValue() : p; }
function rowsOf(e) {
  var o = {};
  prop(e.properties.detail_rows).forEach(function (r) { o[r[0]] = r[1]; });
  return o;
}
function shed() { return v.dataSources.list.filter(function (d) { return d.name === 'viewshed';
  })[0]; }
function rayAt(res, bearing) { return res.rays.filter(function (r) {
  return r.bearing === bearing; })[0]; }
"""

SCENARIOS: dict[str, str] = {
    "flat_full_circle": r"""
        SDAViewshed.init(ctx);
        var out = await SDAViewshed.run(0, 0, { heightM: 2, radiusM: 2000 });
        var res = out.res;
        var full = res.rays.every(function (r) {
          return r.runs.length === 1 && r.runs[0][0] === 0 && Math.abs(r.runs[0][1] - 2000) < 1e-6;
        });
        return { rays: res.rays.length, full: full, visible: res.visibleKm2, total: res.totalKm2,
          fraction: res.fraction, polygons: out.polygons };
    """,
    "horizon": r"""
        SDAViewshed.init(ctx);
        var out = await SDAViewshed.run(0, 0, { heightM: 2, radiusM: 20000 });
        var reach = out.res.rays.map(function (r) { return r.reach; });
        return { min: Math.min.apply(null, reach), max: Math.max.apply(null, reach),
          fraction: out.res.fraction, spacing: SDAViewshed.rayPlan(20000).spacingM };
    """,
    "wall_blocks": r"""
        // A wall 60 m high from 500 m to 600 m east of the observer, a few rays wide;
        // a hill 400 m high from 1500 m to 1700 m east rises back above the wall's angle.
        var M_PER_DEG = 6371008.8 * Math.PI / 180;
        GROUND = function (lon, lat) {
          var x = lon * M_PER_DEG, y = lat * M_PER_DEG;
          if (Math.abs(y) > 40) return 0;
          if (x > 490 && x < 610) return 60;
          if (x > 1490 && x < 1710) return 400;
          return 0;
        };
        v.terrainProvider = {};
        SDAViewshed.init(ctx);
        var out = await SDAViewshed.run(0, 0, { heightM: 2, radiusM: 2000 });
        var east = rayAt(out.res, 90), west = rayAt(out.res, 270);
        return { east: east.runs, eastReach: east.reach, west: west.runs,
          fraction: out.res.fraction, levels: LEVELS, sampled: SAMPLED };
    """,
    "click_contract": r"""
        SDAViewshed.init(ctx);
        await SDAViewshed.run(-105.5, 40.25, { heightM: 10, radiusM: 1000 });
        var ents = shed().entities.values;
        var polys = ents.filter(function (e) { return e.polygon; });
        var obs = ents.filter(function (e) { return e.point; })[0];
        var untyped = ents.filter(function (e) {
          return !prop(e.properties.type) || !prop(e.properties.detail_rows); });
        var rows = rowsOf(polys[0]);
        return { polys: polys.length, name: polys[0].name, type: prop(polys[0].properties.type),
          obsName: obs.name, obsType: prop(obs.properties.type), untyped: untyped.length,
          observer: rows['OBSERVER'], eye: rows['EYE HEIGHT'], radius: rows['RADIUS'],
          visible: rows['VISIBLE'], ground: rows['GROUND'],
          result: byClass(ctx.mount, 'vs-result')[0].textContent };
    """,
    "plan": r"""
        var p20 = SDAViewshed.rayPlan(20000), p1 = SDAViewshed.rayPlan(1000);
        var big = SDAViewshed.cleanOptions({ heightM: 9999, radiusM: 99999 });
        var small = SDAViewshed.cleanOptions({ heightM: -5, radiusM: 1 });
        return { n20: p20.samples, rays: p20.bearings.length,
          step: p20.bearings[1] - p20.bearings[0],
          level20: p20.level, n1: p1.samples, level1: p1.level, big: big, small: small,
          levels: [SDAViewshed.levelForSpacing(10), SDAViewshed.levelForSpacing(40),
            SDAViewshed.levelForSpacing(170), SDAViewshed.levelForSpacing(5000)] };
    """,
    "runs_and_area": r"""
        var runs = SDAViewshed.visibleRuns([true, true, false, false, true, false, true], 10);
        var flags = SDAViewshed.visibility([{ d: 10, h: 0 }, { d: 20, h: 50 }, { d: 30, h: 0 },
          { d: 40, h: 200 }], 2);
        return { runs: runs, flags: flags, wedge: SDAViewshed.wedgeArea(0, 1000, 360) };
    """,
    "tiles_raise_the_ground": r"""
        // A building 40 m tall standing 200 m to 260 m north, only in the 3D tiles.
        var M_PER_DEG = 6371008.8 * Math.PI / 180;
        v.terrainProvider = {};
        v.scene.primitives.list.push(new Cesium3DTileset());
        var ASKED = 0;
        v.scene.sampleHeightMostDetailed = function (cartos) {
          ASKED = cartos.length;
          return Promise.resolve(cartos.map(function (c) {
            var x = c.longitude * 180 / Math.PI * M_PER_DEG,
              y = c.latitude * 180 / Math.PI * M_PER_DEG;
            return { longitude: c.longitude, latitude: c.latitude,
              height: (Math.abs(x) < 30 && y > 195 && y < 265) ? 40 : undefined };
          }));
        };
        SDAViewshed.init(ctx);
        var out = await SDAViewshed.run(0, 0, { heightM: 2, radiusM: 1000 });
        var north = rayAt(out.res, 0), south = rayAt(out.res, 180);
        var shown = SDAViewshed.tilesShown(v);
        var far = await SDAViewshed.run(0, 0, { heightM: 2, radiusM: 5000 });
        return { asked: ASKED, northReach: north.reach, southReach: south.reach, shown: shown,
          ground: out.ground, farStatus: byClass(ctx.mount, 'vs-status')[0].textContent };
    """,
    "google_tiles_are_not_read": r"""
        v.terrainProvider = {};
        v.scene.primitives.list.push(new Cesium3DTileset());
        var ASKED = 0, on = true, reply = null;
        window.SDAPhotoRule = { on: function () { return on; }, own: function (x) { return x; } };
        v.scene.sampleHeightMostDetailed = function (cartos) {
          ASKED++;
          return new Promise(function (ok) {
            reply = function () { ok(cartos.map(function () { return { height: 900 }; })); };
            if (on) reply(); });
        };
        SDAViewshed.init(ctx);
        await SDAViewshed.run(0, 0, { heightM: 2, radiusM: 1000 });
        var asked = ASKED;
        on = false;
        var late = SDAViewshed.run(0, 0, { heightM: 2, radiusM: 1000 });
        await settle();
        on = true; reply();
        var out = await late;
        return { asked: asked, ground: out.ground };
    """,
    "terrain_fails": r"""
        v.terrainProvider = {};
        Cesium.sampleTerrain = function () { return Promise.reject(new Error('down')); };
        Cesium.sampleTerrainMostDetailed = function () {
          return Promise.reject(new Error('down')); };
        SDAViewshed.init(ctx);
        var out = await SDAViewshed.run(0, 0, { heightM: 2, radiusM: 1000 });
        return { ground: out.ground, status: byClass(ctx.mount, 'vs-status')[0].textContent };
    """,
    "bad_point": r"""
        SDAViewshed.init(ctx);
        var out = await SDAViewshed.run(0, 95);
        return { out: out, status: byClass(ctx.mount, 'vs-status')[0].textContent };
    """,
    "pick_on_globe": r"""
        v.scene.globe.pick = function () { return Cesium.Cartesian3.fromDegrees(10, 20); };
        v.camera.getPickRay = function () { return {}; };
        SDAViewshed.init(ctx);
        buttonNamed(ctx.mount, 'PICK POINT').fire('click');
        var armed = byClass(ctx.mount, 'vs-status')[0].textContent;
        HANDLERS[0].actions.LEFT_CLICK({ position: new Cesium.Cartesian2(5, 5) });
        await settle();
        var last = SDAViewshed.last();
        return { armed: armed, lon: Math.round(last.lon * 1e6) / 1e6,
          lat: Math.round(last.lat * 1e6) / 1e6,
          destroyed: !!HANDLERS[0].destroyed };
    """,
    "my_location_needed": r"""
        SDAViewshed.init(ctx);
        buttonNamed(ctx.mount, 'MY LOCATION').fire('click');
        await settle();
        var before = byClass(ctx.mount, 'vs-status')[0].textContent;
        window.SDAMyLocation = { current: function () { return { lon: 2, lat: 3 }; } };
        buttonNamed(ctx.mount, 'MY LOCATION').fire('click');
        await settle();
        return { before: before, at: [SDAViewshed.last().lon, SDAViewshed.last().lat] };
    """,
}


@pytest.fixture(scope="module")
def ran(tmp_path_factory):
    if NODE is None:
        pytest.skip("node is not installed")
    return run_scenarios(tmp_path_factory.mktemp("viewshed"), ["viewshed.js"], SCENARIOS, EXTRA)


@needs_node
def test_viewshed_flat_ground_full_circle(ran):
    r = value(ran, "flat_full_circle")
    assert r["rays"] == 360 and r["full"] is True
    assert r["visible"] == pytest.approx(math.pi * 4, rel=1e-9)
    assert r["total"] == pytest.approx(math.pi * 4, rel=1e-9)
    assert r["fraction"] == pytest.approx(1.0, rel=1e-9)
    assert r["polygons"] == 360


@needs_node
def test_viewshed_stops_at_the_horizon(ran):
    r = value(ran, "horizon")
    horizon = math.sqrt(2 * R_EFF * 2)
    assert abs(r["min"] - horizon) <= r["spacing"] and r["min"] == r["max"]
    assert r["fraction"] < 0.1


@needs_node
def test_viewshed_wall_blocks(ran):
    r = value(ran, "wall_blocks")
    # East: seen up to the wall, hidden behind it, the hill's face seen again.
    assert r["eastReach"] < 620
    assert r["east"][0][0] == 0 and r["east"][0][1] < 620
    assert len(r["east"]) == 2 and 1480 < r["east"][1][0] < 1720
    assert r["west"] == [[0, 2000]]
    assert r["fraction"] < 1
    assert r["levels"] == [15] and r["sampled"] == 1 + 360 * 120


@needs_node
def test_viewshed_answers_a_click(ran):
    r = value(ran, "click_contract")
    assert r["polys"] == 360 and r["untyped"] == 0
    assert r["name"] == "Viewshed" and r["type"] == "Viewshed"
    assert r["obsName"] == "Viewshed observer" and r["obsType"] == "Viewshed observer"
    assert r["observer"] == "40.25000 N, 105.50000 W"
    assert r["eye"] == "10 m above the ground" and r["radius"] == "1 km"
    assert r["visible"].endswith("(100%)") and "km2" in r["visible"]
    assert r["ground"].startswith("No terrain on the globe")
    assert r["result"].startswith("Visible: 3.14 km2 of 3.14 km2 (100%)")


@needs_node
def test_ray_plan_and_limits(ran):
    r = value(ran, "plan")
    assert r["n20"] == 120 and r["rays"] == 360 and r["step"] == 1
    assert r["n1"] == 100 and r["level1"] == 15 and r["level20"] == 11
    assert r["big"] == {"heightM": 500, "radiusM": 20000}
    assert r["small"] == {"heightM": 0, "radiusM": 100}
    assert r["levels"] == [15, 13, 11, 10]


@needs_node
def test_visible_runs_and_wedge_area(ran):
    r = value(ran, "runs_and_area")
    assert r["runs"] == [[0, 20], [40, 50], [60, 70]]
    assert r["flags"] == [True, True, False, True]
    assert r["wedge"] == pytest.approx(math.pi * 1e6)


@needs_node
def test_3d_tiles_raise_the_ground(ran):
    r = value(ran, "tiles_raise_the_ground")
    assert r["shown"] is True and r["asked"] == 1 + 360 * 100
    assert r["northReach"] < 270 and r["southReach"] == 1000
    assert "3D buildings" in r["ground"]
    assert "terrain only" in r["farStatus"] and "2 km" in r["farStatus"]


@needs_node
def test_terrain_failure_says_so(ran):
    r = value(ran, "terrain_fails")
    assert r["ground"].startswith("Terrain did not answer")
    assert "Terrain did not answer" in r["status"]


@needs_node
def test_bad_point_says_so(ran):
    r = value(ran, "bad_point")
    assert r["out"] is None and "no usable position" in r["status"]


@needs_node
def test_pick_on_globe_runs_there(ran):
    r = value(ran, "pick_on_globe")
    assert "Click the ground" in r["armed"]
    assert r["lon"] == 10 and r["lat"] == 20 and r["destroyed"] is True


@needs_node
def test_my_location_button(ran):
    r = value(ran, "my_location_needed")
    assert "No position yet" in r["before"]
    assert r["at"] == [2, 3]


def test_a_viewshed_reads_no_height_off_google(ran):
    r = value(ran, "google_tiles_are_not_read")
    assert r["asked"] == 0 and "3D buildings" not in r["ground"]
