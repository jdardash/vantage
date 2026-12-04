# ruff: noqa: E501  (embedded JavaScript)
"""Ground height off the tiles' grids (static/js/ground.js) under Node.

The world here is flat: x is longitude, y is latitude, z is height, so a height read and a ray
can be checked by eye. The tile tree has the fields Cesium's Globe.getHeight walks.
"""

from __future__ import annotations

import json
import shutil
import subprocess

import pytest

from tests.globe_vm import JS_DIR

RUN = r"""
var fs = require('fs'); var vm = require('vm');
global.window = global;
function V(x, y, z) { this.x = x || 0; this.y = y || 0; this.z = z || 0; }
global.Cesium = {
  SceneMode: { SCENE3D: 3, SCENE2D: 2 },
  Cartesian3: Object.assign(V, {
    distance: function (a, b) { return Math.hypot(a.x - b.x, a.y - b.y, a.z - b.z); },
    lerp: function (a, b, t, r) { r.x = a.x + (b.x - a.x) * t; r.y = a.y + (b.y - a.y) * t;
      r.z = a.z + (b.z - a.z) * t; return r; },
    clone: function (a, r) { r = r || new V(); r.x = a.x; r.y = a.y; r.z = a.z; return r; },
    fromRadians: function (lon, lat, h, e, r) { r = r || new V(); r.x = lon; r.y = lat; r.z = h; return r; } }),
  Cartographic: { fromCartesian: function (p) { return { longitude: p.x, latitude: p.y, height: p.z }; } }
};
new vm.Script(fs.readFileSync(process.argv[2], 'utf8')).runInThisContext();
var G = global.SDAGround; var out = {};
var reads = 0; var slow = 0;
function tile(w, s, e, n, fn, drawn, level) {
  return { rectangle: { west: w, south: s, east: e, north: n }, level: level === undefined ? 1 : level,
    data: fn ? { renderedMesh: drawn === false ? undefined : {},
      terrainData: { interpolateHeight: function (r, lon, lat) { reads++; return fn(lon, lat); } } } : undefined };
}
// A plain at 100 m with a 1,000 m ridge between x = 400 and x = 600, known only to the finer tile.
function ridge(lon) { return lon >= 400 && lon <= 600 ? 1000 : 100; }
function world() {
  var root = tile(0, 0, 1000, 1000, function () { return 100; }, true, 0);
  root._southwestChild = tile(0, 0, 500, 500, ridge);
  root._southeastChild = tile(500, 0, 1000, 500, ridge);
  root._northwestChild = tile(0, 500, 500, 1000, ridge, false);                        // loaded, not drawn
  root._northeastChild = tile(500, 500, 1000, 1000, function () { return undefined; }); // grid not readable yet
  var other = tile(1000, 0, 2000, 1000, null);                                         // nothing loaded
  return { mode: 3, globe: { _surface: { _levelZeroTiles: [root, other] },
    getHeight: function () { slow++; return 77; },
    pick: function () { slow++; return new V(1, 1, 1); } } };
}
var s = world();
function at(x, y) { return G.height(s, { longitude: x, latitude: y }); }
out.usable = G.usable(s);
out.heights = [at(450, 100), at(100, 100), at(550, 100), at(450, 700), at(700, 700), at(1500, 10), at(5000, 10)];
out.slowAfterHeights = slow;
s.verticalExaggeration = 2;
out.exaggerated = at(450, 100);
s.verticalExaggerationRelativeHeight = 100;
out.exaggeratedFrom100 = at(450, 100);
s.verticalExaggeration = 1;

// Line of sight: over the ridge from high up, through it from low down, and nothing in the way.
out.sight = [G.blocked(s, new V(100, 100, 300), new V(900, 100, 108)),
  G.blocked(s, new V(100, 100, 5000), new V(900, 100, 4000)),
  G.blocked(s, new V(100, 100, 300), new V(350, 100, 108)),
  G.blocked(s, new V(100, 100, 300), new V(100, 100, 300))];
// The slope the far point stands on is not "in the way".
out.standsOnIt = G.blocked(s, new V(100, 100, 2000), new V(500, 100, 1008));

// Rays: straight down, down the slope onto the ridge, up and away, from under the ground.
function ray(o, d) { var n = Math.hypot(d[0], d[1], d[2]);
  return { origin: new V(o[0], o[1], o[2]), direction: new V(d[0] / n, d[1] / n, d[2] / n) }; }
function show(p) { return p ? [Math.round(p.x * 10) / 10, Math.round(p.y * 10) / 10, Math.round(p.z * 10) / 10] : p; }
var before = reads;
out.down = show(G.pick(s, ray([100, 100, 5000], [0, 0, -1])));
out.downReads = reads - before;
out.slant = show(G.pick(s, ray([100, 100, 1100], [1, 0, -1])));
out.ontoRidge = show(G.pick(s, ray([100, 100, 1100], [3, 0, -1])));
out.away = G.pick(s, ray([100, 100, 5000], [0, 0, 1]));
out.under = G.pick(s, ray([100, 100, 50], [0, 0, -1]));
// Exaggerated ground stands above the height no real mountain reaches: a ray climbing past
// 9,500 m has not missed a ridge drawn 96,000 m high, and one above that ridge's world has.
s.verticalExaggeration = 96; s.verticalExaggerationRelativeHeight = 0;
out.climbsIntoExaggerated = show(G.pick(s, ray([390, 100, 9620], [1, 0, 0.05])));
out.awayExaggerated = [String(G.pick(s, ray([100, 100, 9620], [0, 0, 1]))), String(G.pick(s, ray([100, 100, 920000], [0, 0, 1])))];
s.verticalExaggeration = -1;
out.upsideDown = G.pick(s, ray([100, 100, 9620], [0, 0, 1]));
s.verticalExaggeration = 1; s.verticalExaggerationRelativeHeight = 100;
s.mode = 2;
out.flatMap = G.pick(s, ray([100, 100, 5000], [0, 0, -1]));
s.mode = 3;
out.slowAfterRays = slow;

// A Cesium whose tile tree is somewhere else: its own answers are used, and said to be.
var old = { mode: 3, globe: { getHeight: function () { slow++; return 77; } } };
out.fallback = [G.usable(old), G.height(old, { longitude: 1, latitude: 1 }), G.blocked(old, new V(), new V(1, 1, 1)),
  G.pick(old, ray([1, 1, 9], [0, 0, -1])), slow];
out.bad = [G.height(null, {}), G.height(s, null), G.blocked(s, null, null), G.pick(s, null), G.usable(null)];
// A tile that throws (a Cesium that renamed a field half way) falls back as well.
var broken = world();
broken.globe._surface._levelZeroTiles[0].data.terrainData.interpolateHeight = function () { throw new Error('moved'); };
broken.globe._surface._levelZeroTiles[0]._southwestChild = undefined;
out.broken = [G.height(broken, { longitude: 100, latitude: 100 }), G.pick(broken, ray([100, 100, 500], [0, 0, -1]))];

// Under Cesium's own readers: its getHeight, its pick and its "tell me when finer ground draws".
var w = world(); var theirs = []; var frames = [];
w.globe._surface.updateHeight = function (c, cb) { theirs.push(cb); return function () { theirs.splice(theirs.indexOf(cb), 1); }; };
w.globe.pickWorldCoordinates = function () { slow++; return new V(1, 1, 1); };
w.globe.tilesLoaded = true;
w.camera = { positionWC: new V(0, 0, 9), directionWC: new V(0, 0, -1) };
w.postRender = { addEventListener: function (fn) { frames.push(fn); return function () { frames.splice(frames.indexOf(fn), 1); }; } };
function frame(n) { for (var k = 0; k < (n || 1); k++) frames.forEach(function (fn) { fn(); }); }
var slow0 = slow;
out.install = [G.installed(), G.install(w), G.installed(), frames.length, G.install(world())];
out.theirHeights = [w.globe.getHeight({ longitude: 450, latitude: 100 }), w.globe.getHeight({ longitude: 1500, latitude: 10 }),
  G.height(w, { longitude: 450, latitude: 100 }), slow - slow0];
slow0 = slow;
out.theirPicks = [show(w.globe.pickWorldCoordinates(ray([100, 100, 5000], [0, 0, -1]), w, true, new V())),
  w.globe.pickWorldCoordinates(ray([100, 100, 5000], [0, 0, 1]), w, true, new V()),
  show(w.globe.pickWorldCoordinates(ray([100, 100, 50], [0, 0, -1]), w, true, new V())), slow - slow0];
var heard = [];
var stop = w.globe._surface.updateHeight({ longitude: 450, latitude: 700 }, function (p) { heard.push('nw ' + p.z); });
w.globe._surface.updateHeight({ longitude: 100, latitude: 100 }, function (p) { heard.push('sw ' + p.z); });
out.watching = [G.watching(), theirs.length];
frame(); out.first = heard.splice(0);
frame(5); out.quiet = heard.splice(0);
// The finer tile over the first mark finishes loading and draws.
var root = w.globe._surface._levelZeroTiles[0];
w.globe.tilesLoaded = false; frame(); w.globe.tilesLoaded = true;
root._northwestChild.data.renderedMesh = {};
frame(); out.finer = heard.splice(0);
// A tile cut out of its parent's grid has nothing new to say; a real one below it has.
var cut = tile(0, 0, 250, 250, function () { return 100; }, true, 2);
cut.data.terrainData.wasCreatedByUpsampling = function () { return true; };
root._southwestChild._southwestChild = cut;
w.camera.positionWC = new V(5, 5, 9); frame(4); out.upsampled = heard.splice(0);
cut._southwestChild = tile(0, 0, 125, 125, function () { return 140; }, true, 3);
w.camera.positionWC = new V(6, 5, 9); frame(4); out.below = heard.splice(0);
// With nothing moving the marks are left alone, bar a round every so often that finds nothing.
var before2 = reads; frame(40); out.idleReads = reads - before2;
stop(); stop(); out.afterStop = G.watching();
// Another terrain: the tiles start over and so does what each mark has heard.
w.globe._surface._levelZeroTiles = world().globe._surface._levelZeroTiles;
frame(4); out.newTerrain = heard.splice(0);
// A mark whose owner throws does not stop the others.
w.globe._surface.updateHeight({ longitude: 100, latitude: 100 }, function () { throw new Error('gone'); });
w.globe._surface.updateHeight({ longitude: 550, latitude: 100 }, function (p) { heard.push('se ' + p.z); });
frame(4); out.afterThrow = heard.splice(0);
G.uninstall();
out.uninstalled = [G.installed(), theirs.length, frames.length, w.globe.getHeight({ longitude: 450, latitude: 100 }), G.watching()];
console.log(JSON.stringify(out));
"""


@pytest.fixture(scope="module")
def ran(tmp_path_factory) -> dict:
    node = shutil.which("node")
    if not node:
        pytest.skip("node is not installed")
    path = tmp_path_factory.mktemp("ground") / "run.js"
    path.write_text(RUN, encoding="utf-8")
    res = subprocess.run([node, str(path), str(JS_DIR / "ground.js")], capture_output=True,
                         text=True, encoding="utf-8", timeout=60)
    assert res.returncode == 0, res.stderr
    return json.loads(res.stdout)


def test_height_comes_from_the_deepest_drawn_tile_that_can_say(ran):
    assert ran["usable"] is True
    ridge, plain, east, undrawn, unreadable, unloaded, nowhere = ran["heights"]
    assert (ridge, plain, east) == (1000, 100, 1000)
    assert undrawn == 100      # the finer tile is loaded but not on screen yet: its parent's ground
    assert unreadable == 100   # a grid still packed leaves it to the parent
    assert unloaded is None and nowhere is None
    assert ran["slowAfterHeights"] == 0  # never Cesium's triangle test


def test_exaggerated_terrain_reads_exaggerated(ran):
    assert ran["exaggerated"] == 2000 and ran["exaggeratedFrom100"] == 1900


def test_a_ridge_blocks_the_view_and_the_ground_underfoot_does_not(ran):
    assert ran["sight"] == [True, False, False, False]
    assert ran["standsOnIt"] is False


def test_a_ray_finds_the_ground_it_would_hit(ran):
    assert ran["down"] == [100, 100, 100]
    assert ran["downReads"] < 120  # 131,000 triangles a tile the other way
    x, y, z = ran["slant"]
    # 45 degrees down from 1,100 m meets the ridge's wall at x = 400, 800 m up, not the plain behind it.
    assert y == 100 and x == pytest.approx(400, abs=1) and z == pytest.approx(800, abs=1)
    x, y, z = ran["ontoRidge"]
    assert z == pytest.approx(1000, abs=1) and 400 <= x <= 401
    assert ran["away"] is None
    assert "under" not in ran and "flatMap" not in ran  # undefined: Cesium is asked
    assert ran["slowAfterRays"] == 0


def test_a_climbing_ray_still_finds_exaggerated_ground(ran):
    """The slider goes to x10: ground drawn above 9,500 m is still ground (skeptic, 2026-11-30)."""
    x, y, z = ran["climbsIntoExaggerated"]
    assert x == pytest.approx(400, abs=0.2) and y == 100 and z == pytest.approx(9620.5, abs=0.2)
    assert ran["awayExaggerated"] == ["null", "null"]  # a miss, not "cannot say" (undefined)
    assert ran["upsideDown"] is None


def test_without_the_tile_tree_cesium_answers(ran):
    usable, height, blocked, picked, slow = ran["fallback"]
    assert usable is False and height == 77 and blocked is None and picked is None and slow == 1
    assert ran["bad"] == [None, None, None, None, False]
    assert ran["broken"] == [77, None]


def test_cesiums_own_readers_get_the_grid(ran):
    assert ran["install"] == [False, True, True, 1, False]  # one scene; a second is refused
    on_grid, unloaded, direct, slow = ran["theirHeights"]
    assert (on_grid, unloaded, direct, slow) == (1000, 77, 1000, 1)  # Cesium's own only where no grid can say
    down, away, under, slow = ran["theirPicks"]
    assert down == [100, 100, 100] and away is None
    assert under == [1, 1, 1] and slow == 1  # from under the ground it is Cesium's to answer


def test_marks_hear_of_finer_ground_once(ran):
    assert ran["watching"] == [2, 0]  # none of them handed to Cesium's triangle test
    assert sorted(ran["first"]) == ["nw 100", "sw 100"]
    assert ran["quiet"] == []
    assert ran["finer"] == ["nw 1000"]
    assert ran["upsampled"] == [] and ran["below"] == ["sw 140"]
    assert ran["idleReads"] == 0
    assert ran["afterStop"] == 1
    assert ran["newTerrain"] == ["sw 100"]
    assert ran["afterThrow"] == ["se 1000"]


def test_uninstall_hands_everything_back(ran):
    installed, theirs, frames, height, watching = ran["uninstalled"]
    assert installed is False and frames == 0 and watching == 0
    assert theirs == 3      # the marks still watched are Cesium's again
    assert height == 77     # and so is the height


def test_registered_on_the_page():
    page = (JS_DIR.parent.parent / "worldview.html").read_text(encoding="utf-8")
    assert '<script src="static/js/ground.js"></script>' in page
    assert "SDAGround.install(viewer.scene)" in page
    assert "./static/js/ground.js" in (JS_DIR.parent / "sw.js").read_text(encoding="utf-8")
    text = (JS_DIR / "ground.js").read_text(encoding="utf-8")
    assert all(ord(ch) < 127 for ch in text) and "innerHTML" not in text
