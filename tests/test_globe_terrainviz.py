"""Tests for the globe's contours and slope module (static/js/terrainviz.js).

The JavaScript runs under Node's `vm` with the DOM stub and vector fake Cesium from
tests/globe_vm.py; nothing touches the network. The elevation tiles a click reads come
from a fake tile loader, and the terrain switch is a fake SDAMapTools.
"""

from __future__ import annotations

from pathlib import Path

import pytest

from tests.globe_vm import JS_DIR, NODE, run_scenarios, value

ROOT = Path(__file__).resolve().parent.parent
PAGE = ROOT / "src" / "sda" / "templates" / "worldview.html"
MODULE = JS_DIR / "terrainviz.js"

pytestmark = pytest.mark.skipif(NODE is None, reason="node is not installed")

PRELUDE = r"""
function Material(o) { this.opts = o; this.uniforms = {}; this.materials = {};
  var subs = (o && o.fabric && o.fabric.materials) || {};
  var self = this;
  Object.keys(subs).forEach(function (k) {
    self.materials[k] = { type: subs[k].type, uniforms: subs[k].uniforms }; });
}
Material.fromType = function (t) { var mm = new Material({ fabric: { type: t } }); mm.plain = t;
  return mm; };
Cesium.Material = Material;
function Ellipsoidal() {}
Cesium.EllipsoidTerrainProvider = Ellipsoidal;
var HANDLERS = [];
Cesium.ScreenSpaceEventType = { LEFT_CLICK: 'left' };
Cesium.ScreenSpaceEventHandler = function () { this.actions = {}; this.destroyed = false;
  HANDLERS.push(this); };
Cesium.ScreenSpaceEventHandler.prototype.setInputAction = function (fn, t) {
  this.actions[t] = fn; };
Cesium.ScreenSpaceEventHandler.prototype.destroy = function () { this.destroyed = true; };
Cesium.UrlTemplateImageryProvider = function (o) { this.opts = o; this.errorEvent = new Event(); };
Cesium.Resource = function (o) { this.url = o.url; };
Cesium.Resource.prototype.fetchBlob = function () { return undefined; };
function Layers() { this.list = []; }
Layers.prototype.addImageryProvider = function (p) { var l = { provider: p, alpha: 1 };
  this.list.push(l); return l; };
Layers.prototype.remove = function (l) { var at = this.list.indexOf(l);
  if (at >= 0) this.list.splice(at, 1); return at >= 0; };
var INTEL = [];
var CARDS = [];
var v = makeViewer();
v.imageryLayers = new Layers();
v.terrainProvider = new Ellipsoidal();
var mount = new El('div');
document.body.appendChild(mount);
var ctx = { viewer: v, mount: mount, api: '', isStatic: false,
  addIntelItem: function (t) { INTEL.push(t); },
  showInfoCard: function (c) { CARDS.push(c); } };
var TERRAIN_CALLS = [];
function fakeTools(ok) {
  window.SDAMapTools = {
    setTerrain: function (on) {
      TERRAIN_CALLS.push(on);
      if (ok) v.terrainProvider = { kind: 'esri' };
      return Promise.resolve(ok);
    },
    instance: function () { return { state: { terrainSource: 'Esri World Elevation 3D' } }; },
    isActive: function () { return false; }
  };
}
// A terrain pick: every ray lands at the same place, at a height that varies by
// call so the relief on screen is HEIGHTS max minus min.
var PICK_HEIGHTS = [1200, 3400];
var pickN = 0;
v.camera.getPickRay = function (p) { return { p: p }; };
v.scene.globe.pick = function () {
  var h = PICK_HEIGHTS[pickN++ % PICK_HEIGHTS.length];
  return Cesium.Cartesian3.fromDegrees(7.9725, 46.5577, h);
};
v.scene.pick = function () { return undefined; };
// A 256 by 256 tile that rises 1 m east per 1 m north... set per scenario.
function rampTile(riseEastPerPx, base) {
  var w = 256, hs = new Float32Array(w * w);
  for (var y = 0; y < w; y++) for (var x = 0; x < w; x++) hs[y * w + x] = base + riseEastPerPx * x;
  return { heights: hs, width: w, dem: ['EU-DEM (Copernicus)'] };
}
"""

SCENARIOS: dict[str, str] = {}


def scenario(name: str, body: str) -> None:
    assert name not in SCENARIOS
    SCENARIOS[name] = body


scenario("decode", r"""
var f = SDATerrainViz.terrariumHeight;
return [f(128, 0, 0), f(131, 232, 0)];
""")

scenario("ramp", r"""
var hs = new Float32Array([0, 10, 20, 0, 10, 20, 0, 10, 20]);
var s = SDATerrainViz.slopeDeg(hs, 3, 10);
return Math.round(s[4] * 1e6) / 1e6;
""")

scenario("ramp_edges", r"""
// Edges are clamped: the one-pixel span at an edge still reads the true slope.
var hs = new Float32Array([0, 10, 20, 0, 10, 20, 0, 10, 20]);
var s = SDATerrainViz.slopeDeg(hs, 3, 10);
var flat = SDATerrainViz.slopeDeg(new Float32Array(9).fill(500), 3, 10);
var north = SDATerrainViz.slopeDeg(new Float32Array([20, 20, 20, 10, 10, 10, 0, 0, 0]), 3, 10);
var perRow = SDATerrainViz.slopeDeg(hs, 3, [10, 10, 10]);
return { all: Array.prototype.map.call(s, function (d) { return Math.round(d * 1e6) / 1e6; }),
  flat: Array.prototype.slice.call(flat), north: Math.round(north[4] * 1e6) / 1e6,
  perRow: Math.round(perRow[4] * 1e6) / 1e6,
  empty: SDATerrainViz.slopeDeg(new Float32Array(0), 3, 10).length };
""")

scenario("aspect_north", r"""
// Rows run north to south: 0 m on the north row, 20 m on the south row, so the
// ground falls to the north and faces north.
var hs = new Float32Array([0, 0, 0, 10, 10, 10, 20, 20, 20]);
var a = SDATerrainViz.aspectDeg(hs, 3, 10);
return Array.prototype.map.call(a, function (d) { return Math.round(d * 1e6) / 1e6; });
""")

scenario("aspect_compass", r"""
function centre(hs) {
  return Math.round(SDATerrainViz.aspectDeg(new Float32Array(hs), 3, 10)[4] * 1e6) / 1e6;
}
return {
  east: centre([20, 10, 0, 20, 10, 0, 20, 10, 0]),         // falls to the east
  south: centre([20, 20, 20, 10, 10, 10, 0, 0, 0]),        // falls to the south
  west: centre([0, 10, 20, 0, 10, 20, 0, 10, 20]),         // falls to the west
  northEast: centre([10, 0, -10, 20, 10, 0, 30, 20, 10]),  // falls north and east alike
  flat: centre([500, 500, 500, 500, 500, 500, 500, 500, 500]),
  gentle: centre([0, 0, 0, 0.05, 0.05, 0.05, 0.1, 0.1, 0.1]),   // 0.29 deg: flat
  perRow: Math.round(SDATerrainViz.aspectDeg(
    new Float32Array([0, 0, 0, 10, 10, 10, 20, 20, 20]), 3, [10, 10, 10])[4] * 1e6) / 1e6,
  empty: SDATerrainViz.aspectDeg(new Float32Array(0), 3, 10).length
};
""")

scenario("aspect_bands", r"""
var b = function (d) { return SDATerrainViz.aspectBand(d).name; };
var colours = [0, 45, 90, 135, 180, 225, 270, 315].map(SDATerrainViz.aspectColour);
return { names: [0, 45, 90, 135, 180, 225, 270, 315, 359.9, 22.49, 22.5, 337.5, -1, NaN].map(b),
  colours: colours, flat: SDATerrainViz.aspectColour(-1),
  legend: SDATerrainViz.ASPECT_BANDS.map(function (x) { return x.label; }) };
""")

scenario("aspect_card", r"""
var f = function (a) {
  var c = SDATerrainViz.pointCard({ lat: 46.5577, lon: 7.9725, elevationM: 1840, slopeDeg: 32,
    aspectDeg: a });
  var rows = {};
  c.rows.forEach(function (r) { rows[r[0]] = r[1]; });
  return [rows.ASPECT, c.rows.map(function (r) { return r[0]; }).indexOf('ASPECT')];
};
var tile = SDATerrainViz.pointFromTile(
  new Float32Array([20, 20, 20, 10, 10, 10, 0, 0, 0]), 3, 1, 1, 10);
return { ne: f(44.6), flat: f(-1), none: f(undefined), tile: Math.round(tile.aspectDeg) };
""")

scenario("aspect_layer", r"""
SDATerrainViz.init(ctx);
await SDATerrainViz.setSlope(true);
var slopeLayer = v.imageryLayers.list[0];
await SDATerrainViz.setAspect(true);
var afterAspect = { n: v.imageryLayers.list.length,
  gone: v.imageryLayers.list.indexOf(slopeLayer) < 0, state: SDATerrainViz.state(),
  said: INTEL.slice(-1)[0] };
// A 4 by 4 tile falling to the north: every pixel north red.
var w = 4, rgba = new Uint8ClampedArray(w * w * 4);
for (var p = 0; p < w * w; p++) {
  var h = 1000 + 10 * Math.floor(p / w) + 32768;
  rgba[p * 4] = Math.floor(h / 256); rgba[p * 4 + 1] = h % 256;
  rgba[p * 4 + 2] = 0; rgba[p * 4 + 3] = 255;
}
var px = SDATerrainViz.shadePixels('aspect', rgba, w, w, 10);
var handlers = HANDLERS.length;
await SDATerrainViz.setAspect(false);
var off = { n: v.imageryLayers.list.length, state: SDATerrainViz.state(),
  gone: HANDLERS[0].destroyed };
await SDATerrainViz.setAspect(true);
await SDATerrainViz.setEnabled(false);
return { afterAspect: afterAspect, px: Array.prototype.slice.call(px, 20, 24),
  handlers: handlers, off: off, allOff: v.imageryLayers.list.length,
  state: SDATerrainViz.state() };
""")

scenario("bands", r"""
return [2, 10, 20, 40, 50].map(function (d) { return SDATerrainViz.slopeBand(d).name; });
""")

scenario("band_edges", r"""
var b = function (d) { return SDATerrainViz.slopeBand(d).name; };
var colours = [2, 10, 20, 40, 50].map(SDATerrainViz.slopeColour);
return { edges: [b(4.99), b(5), b(14.99), b(15), b(29.99), b(30), b(45), b(45.01), b(NaN), b(-3)],
  colours: colours };
""")

scenario("spacing", r"""
return [50, 250, 500, 2500, 25000].map(SDATerrainViz.contourSpacing);
""")

scenario("spacing_odd", r"""
var f = SDATerrainViz.contourSpacing;
return [f(0), f(59), f(60), f(5000), f(29999), f(30000), f(900000), f(NaN), f(-1), f(undefined)];
""")

scenario("mpp", r"""
var T = SDATerrainViz;
var rows = T.rowMetres(0, 0, 256);
return { z0: Math.round(T.metresPerPixel(0, 0, 256) * 100) / 100,
  z14_alps: Math.round(T.metresPerPixel(14, 5792, 256) * 100) / 100,
  rowsMiddle: Math.round(rows[128] * 100) / 100, rowsTopSmaller: rows[0] < rows[128] };
""")

scenario("tile_at", r"""
var T = SDATerrainViz;
return { origin: T.tileAt(0, 0, 1), jungfrau: T.tileAt(7.9625, 46.5372, 12),
  url: T.tileUrl(12, 2138, 1448), dateline: T.tileAt(180, 0, 2).x, west: T.tileAt(-180, 0, 2).x };
""")

scenario("shade", r"""
// A 4 by 4 Terrarium tile: a 10 m-per-pixel east ramp at 10 m pixels is 45 deg (orange).
var w = 4, rgba = new Uint8ClampedArray(w * w * 4);
for (var p = 0; p < w * w; p++) {
  var h = 1000 + 10 * (p % w) + 32768;
  rgba[p * 4] = Math.floor(h / 256); rgba[p * 4 + 1] = h % 256; rgba[p * 4 + 2] = 0;
  rgba[p * 4 + 3] = 255;
}
var out = SDATerrainViz.shadePixels('slope', rgba, w, w, 10);
var err = null;
try { SDATerrainViz.shadePixels('nope', rgba, w, w, 10); } catch (e) { err = e.message; }
return { first: Array.prototype.slice.call(out, 20, 24), length: out.length, err: err,
  modes: Object.keys(SDATerrainViz.RASTER_MODES) };
""")

scenario("card", r"""
return SDATerrainViz.pointCard({ lat: 46.5577, lon: 7.9725, elevationM: 1840.4, slopeDeg: 32.2,
  pixelM: 6.6, dem: ['EU-DEM (Copernicus)'], contourM: 50 });
""")

scenario("dem", r"""
var f = SDATerrainViz.demSources;
return [f('eudem/eudem_dem_5deg_n45e005.tif'),
  f('srtm/N46E007.hgt, gmted/30N000E_20101117_gmted_mea075.tif, srtm/N46E008.hgt'),
  f('mystery/x.tif'), f(''), f(null)];
""")

scenario("thousands", r"""
var g = SDATerrainViz.groupThousands;
return [g(1840.4), g(5895), g(999), g(-10994.6), g(0), g(1234567)];
""")

scenario("contours_turn_terrain_on", r"""
fakeTools(true);
SDATerrainViz.init(ctx);
var r = await SDATerrainViz.setContours(true);
var mat = v.scene.globe.material;
var s = SDATerrainViz.state();
return { r: r, calls: TERRAIN_CALLS, said: INTEL.slice(), status: s.status,
  hasMaterial: !!mat, fabric: mat && mat.opts.fabric.type,
  minor: mat && mat.materials.minorLines.uniforms.spacing,
  index: mat && mat.materials.indexLines.uniforms.spacing, spacing: s.spacing,
  relief: s.relief, handlers: HANDLERS.length,
  note: mount.textContent.indexOf('index line every 250 m') >= 0 };
""")

scenario("contours_terrain_already_on", r"""
fakeTools(true);
v.terrainProvider = { kind: 'page' };
SDATerrainViz.init(ctx);
await SDATerrainViz.setContours(true);
return { calls: TERRAIN_CALLS, said: INTEL.slice() };
""")

scenario("contours_terrain_fails", r"""
fakeTools(false);
SDATerrainViz.init(ctx);
var r = await SDATerrainViz.setContours(true);
return { r: r, contours: SDATerrainViz.state().contours,
  material: v.scene.globe.material === undefined,
  said: INTEL.slice(), handlers: HANDLERS.length };
""")

scenario("contours_off_keeps_other_material", r"""
fakeTools(true);
SDATerrainViz.init(ctx);
await SDATerrainViz.setContours(true);
await SDATerrainViz.setContours(false);
var mine = v.scene.globe.material;
await SDATerrainViz.setContours(true);
var other = { other: true };
v.scene.globe.material = other;
await SDATerrainViz.setContours(false);
return { clearedMine: mine === undefined, keptOther: v.scene.globe.material === other,
  handlerGone: HANDLERS.every(function (h) { return h.destroyed; }) };
""")

scenario("fixed_spacing", r"""
fakeTools(true);
SDATerrainViz.init(ctx);
await SDATerrainViz.setContours(true);
SDATerrainViz.setSpacing(10);
var mat = v.scene.globe.material;
var fixed = [mat.materials.minorLines.uniforms.spacing, mat.materials.indexLines.uniforms.spacing];
SDATerrainViz.setSpacing(7);   // not a choice: back to AUTO
var s = SDATerrainViz.state();
var btn = buttonNamed(mount, '10');
return { fixed: fixed, after: s.spacingChoice, spacing: s.spacing,
  autoActive: buttonNamed(mount, 'AUTO').has('active'), tenActive: btn.has('active') };
""")

scenario("terrain_turned_off", r"""
fakeTools(true);
SDATerrainViz.init(ctx);
await SDATerrainViz.setContours(true);
v.terrainProvider = new Ellipsoidal();
v.camera.moveEnd.raiseEvent();
return SDATerrainViz.state().status;
""")

scenario("photoreal", r"""
fakeTools(true);
v.scene.globe.show = false;
SDATerrainViz.init(ctx);
await SDATerrainViz.setContours(true);
await SDATerrainViz.setSlope(true);
var said = INTEL.slice();
var clicked = await HANDLERS[0].actions.left({ position: new Cartesian2(10, 10) });
return { said: said.map(function (t) { return t.indexOf(SDATerrainViz.PHOTOREAL_TEXT) >= 0; }),
  clicked: clicked };
""")

scenario("slope_layer", r"""
SDATerrainViz.init(ctx);
await SDATerrainViz.setSlope(true);
var layer = v.imageryLayers.list[0];
var p = layer.provider;
var throttled = p.requestImage(1, 2, 3, {});
SDATerrainViz.instance().setOpacity(0.8);
var alpha = layer.alpha;
p.errorEvent.raiseEvent({ error: new Error('HTTP 503') });
var status = SDATerrainViz.state().status;
await SDATerrainViz.setSlope(false);
return { url: p.opts.url, max: p.opts.maximumLevel, throttled: throttled === undefined,
  alpha: alpha, status: status, removed: v.imageryLayers.list.length,
  said: INTEL[0], handlers: HANDLERS.length, gone: HANDLERS[0].destroyed };
""")

scenario("click", r"""
SDATerrainViz.init(ctx);
var asked = [];
// 32 deg: tan(32 deg) * pixel metres of rise per pixel east.
SDATerrainViz._setTileLoader(function (z, x, y) {
  asked.push([z, x, y]);
  var mpp = 40075016.686 * Math.cos(46.5577 * Math.PI / 180) / (256 * Math.pow(2, 14));
  var rise = Math.tan(32 * Math.PI / 180) * mpp;
  var px = SDATerrainViz.tileAt(7.9725, 46.5577, 14).px;
  return Promise.resolve(rampTile(rise, 1840 - rise * px));   // 1,840 m at the clicked pixel
});
await SDATerrainViz.setSlope(true);
var card = await HANDLERS[0].actions.left({ position: new Cartesian2(700, 450) });
await HANDLERS[0].actions.left({ position: new Cartesian2(700, 450) });   // cached tile
return { name: card.name, type: card.type, rows: card.rows, shown: CARDS.length,
  asked: asked, elevNear: card.rows[0][1] };
""")

scenario("click_skips", r"""
SDATerrainViz.init(ctx);
SDATerrainViz._setTileLoader(function () { return Promise.resolve(rampTile(0, 0)); });
await SDATerrainViz.setSlope(true);
v.scene.pick = function () { return { id: { name: 'ISS' } }; };
var owned = await HANDLERS[0].actions.left({ position: new Cartesian2(1, 1) });
v.scene.pick = function () { return undefined; };
window.SDAMapTools = { isActive: function () { return true; } };
var drawing = await HANDLERS[0].actions.left({ position: new Cartesian2(1, 1) });
return { owned: owned, drawing: drawing, cards: CARDS.length };
""")

scenario("click_fails", r"""
SDATerrainViz.init(ctx);
SDATerrainViz._setTileLoader(function () { return Promise.reject(new Error('HTTP 403')); });
await SDATerrainViz.setSlope(true);
var r = await HANDLERS[0].actions.left({ position: new Cartesian2(5, 5) });
return { r: r, status: SDATerrainViz.state().status, cards: CARDS.length };
""")

scenario("panel", r"""
var noMount = SDATerrainViz.init({ viewer: v });
var noViewer = SDATerrainViz.init({ mount: mount });
var ok = SDATerrainViz.init(ctx);
var root = mount.children[0];
var buttons = byTag(mount, 'BUTTON').map(function (b) { return b.textContent; });
var style = !!document.getElementById('sda-terrainviz-style');
var credits = mount.textContent.indexOf('AWS Terrain Tiles') >= 0 &&
  mount.textContent.indexOf('Esri World Elevation 3D') >= 0;
SDATerrainViz.destroy();
return { noMount: noMount, noViewer: noViewer, ok: ok, collapsed: root.has('collapsed'),
  title: root.children[0].textContent, buttons: buttons, style: style, credits: credits,
  removed: mount.children.length };
""")


@pytest.fixture(scope="module")
def ran(tmp_path_factory):
    return run_scenarios(tmp_path_factory.mktemp("terrainviz"), ["terrainviz.js"], SCENARIOS,
                         extra_prelude=PRELUDE)


def test_terrarium_decode(ran):
    assert value(ran, "decode") == [0.0, 1000.0]          # (128,0,0) and (131,232,0)


def test_slope_of_a_ramp(ran):
    assert value(ran, "ramp") == 45.0                     # rises 10 m per 10 m pixel, centre pixel


def test_slope_edges_clamped_and_directions(ran):
    r = value(ran, "ramp_edges")
    assert r["all"] == [45.0] * 9
    assert r["flat"] == [0.0] * 9
    assert r["north"] == 45.0
    assert r["perRow"] == 45.0
    assert r["empty"] == 0


def test_aspect_north_facing(ran):
    # A slope falling to the north faces north: 0 deg at every pixel, edges clamped.
    assert value(ran, "aspect_north") == [0.0] * 9


def test_aspect_compass_directions_and_flat(ran):
    r = value(ran, "aspect_compass")
    assert r["east"] == 90.0 and r["south"] == 180.0 and r["west"] == 270.0
    assert r["northEast"] == 45.0
    assert r["flat"] == -1.0 and r["gentle"] == -1.0
    assert r["perRow"] == 0.0 and r["empty"] == 0


def test_aspect_eight_compass_colours(ran):
    r = value(ran, "aspect_bands")
    assert r["names"] == ["north", "north-east", "east", "south-east", "south", "south-west",
                          "west", "north-west", "north", "north", "north-east", "north", "flat",
                          "flat"]
    assert len({tuple(c) for c in r["colours"]}) == 8
    assert all(c[3] == 255 for c in r["colours"])
    assert r["flat"][3] == 0
    assert r["legend"] == ["FLAT", "N", "NE", "E", "SE", "S", "SW", "W", "NW"]


def test_click_card_gives_the_facing(ran):
    r = value(ran, "aspect_card")
    assert r["ne"] == ["faces north-east (45 deg)", 2]
    assert r["flat"] == ["flat, under 1 deg", 2]
    assert r["none"] == [None, -1]
    assert r["tile"] == 180                     # 20 m north row, 0 m south row: faces south


def test_aspect_layer_replaces_slope_and_turns_off(ran):
    r = value(ran, "aspect_layer")
    a = r["afterAspect"]
    assert a["n"] == 1 and a["gone"] is True
    assert a["state"]["aspect"] is True and a["state"]["slope"] is False
    assert a["said"].startswith("Aspect shading on.")
    assert r["px"] == [230, 40, 40, 255]                  # pixel 5 faces north: red
    assert r["handlers"] == 1
    assert r["off"]["n"] == 0 and r["off"]["state"]["aspect"] is False and r["off"]["gone"] is True
    assert r["allOff"] == 0 and r["state"]["aspect"] is False and r["state"]["slope"] is False


def test_slope_bands(ran):
    # 2, 10, 20, 40, 50 deg
    assert value(ran, "bands") == ["clear", "green", "yellow", "orange", "red"]


def test_slope_band_edges_and_colours(ran):
    r = value(ran, "band_edges")
    assert r["edges"] == ["clear", "green", "green", "yellow", "yellow", "orange", "orange", "red",
                          "clear", "clear"]
    colours = r["colours"]
    assert colours[0][3] == 0                             # flat ground stays clear
    assert all(c[3] == 255 for c in colours[1:])
    assert len({tuple(c) for c in colours}) == 5


def test_contour_spacing(ran):
    assert value(ran, "spacing") == [1, 5, 10, 50, 500]   # relief 50, 250, 500, 2500, 25000 m


def test_contour_spacing_edges(ran):
    # Under 60 lines: 60 m of relief needs 5 m; beyond 500 m spacing there is no coarser step.
    assert value(ran, "spacing_odd") == [1, 1, 5, 100, 500, 500, 500, 50, 50, 50]


def test_metres_per_pixel(ran):
    r = value(ran, "mpp")
    assert r["z0"] == pytest.approx(156543.03, abs=0.01)
    assert 6.0 < r["z14_alps"] < 7.0                      # level 14 at 46.5 N
    assert r["rowsMiddle"] == pytest.approx(r["z0"], rel=0.01)
    assert r["rowsTopSmaller"] is True


def test_tile_at(ran):
    r = value(ran, "tile_at")
    assert r["origin"] == {"level": 1, "x": 1, "y": 1, "px": 0, "py": 0}
    assert r["jungfrau"]["x"] == 2138 and r["jungfrau"]["y"] == 1448
    assert r["url"] == "https://s3.amazonaws.com/elevation-tiles-prod/terrarium/12/2138/1448.png"
    assert r["dateline"] == 0 and r["west"] == 0


def test_shade_pixels(ran):
    r = value(ran, "shade")
    assert r["length"] == 64
    assert r["first"] == [245, 140, 20, 255]              # pixel 5, 45 deg: orange
    assert r["err"] == "No shading called nope"
    assert r["modes"] == ["slope", "aspect"]


def test_click_card_text(ran):
    card = value(ran, "card")
    assert card["name"] == "Slope 32 deg, elevation 1,840 m"
    assert card["type"] == "Terrain point"
    rows = dict(card["rows"])
    assert rows["ELEVATION"] == "1,840 m (6,038 ft)"
    assert rows["SLOPE"] == "32 deg, orange, 30 to 45 deg: avalanche terrain"
    assert rows["POSITION"] == "46.5577 N, 7.9725 E"
    assert rows["ELEVATION MODEL"] == "EU-DEM (Copernicus)"
    assert rows["CONTOURS"] == "every 50 m, index line every 250 m"
    assert "AWS Terrain Tiles" in rows["SOURCE"]


def test_dem_sources(ran):
    assert value(ran, "dem") == [["EU-DEM (Copernicus)"], ["SRTM (NASA)", "GMTED2010 (USGS)"],
                                 ["mystery"], [], []]


def test_group_thousands(ran):
    assert value(ran, "thousands") == ["1,840", "5,895", "999", "-10,995", "0", "1,234,567"]


def test_contours_turn_terrain_on_and_say_so(ran):
    r = value(ran, "contours_turn_terrain_on")
    assert r["r"] is True and r["calls"] == [True]
    expected = "Contours need terrain, so TERRAIN is now on (Esri World Elevation 3D, keyless)."
    assert r["said"] == [expected] and r["status"] == expected
    assert r["hasMaterial"] and r["fabric"] == "SDATerrainContours"
    assert r["relief"] == pytest.approx(2200) and r["spacing"] == 50     # 2,200 m relief: 44 lines
    assert r["minor"] == 50 and r["index"] == 250
    assert r["handlers"] == 1 and r["note"] is True


def test_contours_with_terrain_on_leave_it_alone(ran):
    r = value(ran, "contours_terrain_already_on")
    assert r["calls"] == [] and r["said"] == ["Contours on."]


def test_contours_without_terrain_say_why(ran):
    r = value(ran, "contours_terrain_fails")
    assert r["r"] is False and r["contours"] is False and r["material"] is True
    assert r["said"] == [
        "Contours need terrain, and it did not load; try TERRAIN in Map tools again."]
    assert r["handlers"] == 0


def test_contours_off_leaves_another_material(ran):
    assert value(ran, "contours_off_keeps_other_material") == {
        "clearedMine": True, "keptOther": True, "handlerGone": True}


def test_fixed_spacing(ran):
    r = value(ran, "fixed_spacing")
    assert r["fixed"] == [10, 50]
    assert r["after"] == "auto" and r["spacing"] == 50
    assert r["autoActive"] is True and r["tenActive"] is False


def test_terrain_turned_off_later_is_said(ran):
    assert value(ran, "terrain_turned_off") == (
        "TERRAIN is off, so the ground is flat and draws no contours; turn it on in Map tools.")


def test_photoreal_mode_says_the_surface_is_hidden(ran):
    r = value(ran, "photoreal")
    assert r["said"] == [True, True]
    assert r["clicked"] is None


def test_slope_layer(ran):
    r = value(ran, "slope_layer")
    assert r["url"] == "https://s3.amazonaws.com/elevation-tiles-prod/terrarium/{z}/{x}/{y}.png"
    assert r["max"] == 14 and r["throttled"] is True
    assert r["alpha"] == 0.8
    assert r["status"].startswith(
        "Some elevation tiles did not load from AWS Terrain Tiles (HTTP 503)")
    assert r["removed"] == 0
    assert r["said"].startswith("Slope shading on.")
    assert r["handlers"] == 1 and r["gone"] is True


def test_click_gives_slope_and_elevation(ran):
    r = value(ran, "click")
    assert r["name"] == "Slope 32 deg, elevation 1,840 m"
    assert r["type"] == "Terrain point" and r["shown"] == 2
    assert r["asked"] == [[14, 8554, 5792]]               # one tile, cached for the second click
    rows = dict(r["rows"])
    assert rows["ELEVATION MODEL"] == "EU-DEM (Copernicus)"
    assert rows["SLOPE"].startswith("32 deg, orange")
    assert rows["ASPECT"] == "faces west (270 deg)"      # the test tile rises to the east


def test_click_on_something_else_or_while_drawing_is_not_ours(ran):
    assert value(ran, "click_skips") == {"owned": None, "drawing": None, "cards": 0}


def test_click_tile_failure_is_a_sentence(ran):
    r = value(ran, "click_fails")
    assert r["r"] is None and r["cards"] == 0
    assert r["status"] == "Could not read the slope there: elevation tile did not load (HTTP 403)."


def test_panel(ran):
    r = value(ran, "panel")
    assert r["noMount"] is False and r["noViewer"] is False and r["ok"] is True
    assert r["collapsed"] is True and r["title"] == "Contours, slope and aspect"
    assert r["buttons"] == ["CONTOURS", "SLOPE", "ASPECT", "AUTO", "1", "5", "10", "50", "100",
                            "500", "AMBER", "WHITE", "BROWN"]
    assert r["style"] is True and r["credits"] is True and r["removed"] == 0


def test_page_registers_the_module():
    page = PAGE.read_text(encoding="utf-8")
    assert "{ global: 'SDATerrainViz', mount: 'ext-terrainviz' }" in page
    assert '<div id="ext-terrainviz"></div>' in page
    assert '<script src="static/js/terrainviz.js"></script>' in page
    # After map tools, whose terrain switch it calls.
    assert page.index("'SDAMapTools'") < page.index("'SDATerrainViz'")


def test_module_text_is_ascii_and_never_sets_html():
    text = MODULE.read_text(encoding="utf-8")
    assert "innerHTML" not in text
    assert "insertAdjacentHTML" not in text and "outerHTML" not in text
    assert all(ord(ch) < 127 for ch in text), "terrainviz.js must stay ASCII"
