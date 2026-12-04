"""Marks put on the terrain (static/js/groundsnap.js), run under Node without a browser."""

from __future__ import annotations

import json
import shutil
import subprocess

import pytest

from tests.globe_vm import JS_DIR

SETUP = r"""
var fs = require('fs'); var vm = require('vm');
function Pos(lon, lat, h) { this.lon = lon; this.lat = lat; this.h = h || 0;
  this.x = lon * 111000; this.y = lat * 111000; this.z = this.h; }
function Coll() { this.items = []; }
Coll.prototype.get = function (i) { return this.items[i]; };
Object.defineProperty(Coll.prototype, 'length', {
  get: function () { return this.items.length; } });
function Prims() { Coll.call(this); } Prims.prototype = Object.create(Coll.prototype);
function Points() { Coll.call(this); } Points.prototype = Object.create(Coll.prototype);
function Ellipsoid() {}
function Ev() { this.f = []; }
Ev.prototype.addEventListener = function (fn) { var f = this.f; f.push(fn);
  return function () { f.splice(f.indexOf(fn), 1); }; };
Ev.prototype.raise = function (v) { this.f.slice().forEach(function (fn) { fn(v); }); };
var Cesium = {
  EllipsoidTerrainProvider: Ellipsoid, PrimitiveCollection: Prims,
  PointPrimitiveCollection: Points, HeightReference: { NONE: 0, CLAMP_TO_GROUND: 1,
    RELATIVE_TO_GROUND: 2 },
  Cartographic: { fromCartesian: function (p) { return { longitude: p.lon, latitude: p.lat,
    height: p.h }; } },
  Cartesian3: { fromRadians: function (a, b, h) { return new Pos(a, b, h); },
    equals: function (a, b) { return a.lon === b.lon && a.lat === b.lat && a.h === b.h; },
    clone: function (p) { return new Pos(p.lon, p.lat, p.h); } }
};
var ground = 1600;
function mark(lon, h) { return { position: new Pos(lon, 0, h), show: true }; }
function world() {
  var inner = new Points(); var sub = new Prims(); sub.items.push(inner);
  var root = new Prims(); root.items.push(sub);
  var entity = function (h, constant) { return { point: {}, position: { isConstant: constant,
    getValue: function () { return new Pos(0, 0, h); } } }; };
  var viewer = { terrainProvider: {}, scene: { primitives: root, tileEvent: new Ev(),
    globe: { getHeight: function () { return ground; }, tileLoadProgressEvent: new Ev() } },
    camera: { moveEnd: new Ev(), position: new Pos(0, 0, 4000),
      positionCartographic: { height: 4000 } },
    clock: { currentTime: 0 }, dataSources: { length: 0 },
    entities: { values: [entity(0, true), entity(15, true), entity(9000, true),
      entity(0, false)] } };
  return { viewer: viewer, coll: inner };
}
global.window = global; global.Cesium = Cesium;
new vm.Script(fs.readFileSync(process.argv[2], 'utf8')).runInThisContext();
var S = global.SDAGroundSnap; var out = {};
var w = world();
w.coll.items = [mark(0, 0), mark(0.01, 20), mark(0, 420000), mark(50, 0)];
out.init = S.init({ viewer: w.viewer });
out.lifted = S.run();
out.heights = w.coll.items.map(function (m) { return m.position.h; });
out.refs = w.viewer.entities.values.map(function (e) { return e.point.heightReference || 0; });
ground = 1650; S.run();
out.finer = w.coll.items[0].position.h;
w.coll.items[0].position = new Pos(0.001, 0, 0);  // its module moved it
S.run();
out.moved = [w.coll.items[0].position.lon, w.coll.items[0].position.h];
ground = 2; w.coll.items.push(mark(0, 0)); S.run();
out.sea = w.coll.items[4].position.h;
w.viewer.camera.positionCartographic.height = 500000; S.run();
out.high = [S.count(), w.coll.items[1].position.h];
ground = 1600; w.viewer.camera.positionCartographic.height = 4000; S.run();
w.viewer.terrainProvider = new Ellipsoid(); S.run();
out.flat = [S.count(), w.coll.items[1].position.h,
  w.viewer.entities.values.map(function (e) { return e.point.heightReference || 0; })];
out.off = (S.setEnabled(false), S.count());
out.listeners = [w.viewer.camera.moveEnd.f.length,
  w.viewer.scene.globe.tileLoadProgressEvent.f.length];
out.reach = [S.reachM(100), S.reachM(10000), S.reachM(1e6)];
out.bad = [S.init(null), S.init({ viewer: {} })];
console.log(JSON.stringify(out));
"""


@pytest.fixture(scope="module")
def ran(tmp_path_factory) -> dict:
    node = shutil.which("node")
    if not node:
        pytest.skip("node is not installed")
    path = tmp_path_factory.mktemp("groundsnap") / "run.js"
    path.write_text(SETUP, encoding="utf-8")
    res = subprocess.run([node, str(path), str(JS_DIR / "groundsnap.js")], capture_output=True,
                         text=True, timeout=60)
    assert res.returncode == 0, res.stderr
    return json.loads(res.stdout)


def test_ground_marks_near_the_camera_are_lifted(ran):
    assert ran["init"] is True and ran["lifted"] == 2
    # 2 m above the ground, a mark stored at 20 m keeps its 20 m, and neither a
    # satellite nor a dot 5,000 km away is touched.
    assert ran["heights"] == [1602, 1620, 420000, 0]
    assert ran["refs"] == [1, 2, 0, 0]  # clamp, relative, high up, moving


def test_marks_follow_finer_terrain_and_their_own_module(ran):
    assert ran["finer"] == 1652
    assert ran["moved"] == [0.001, 1652]
    assert ran["sea"] == 0


def test_marks_go_back_when_high_up_or_without_terrain(ran):
    assert ran["high"] == [0, 20]
    assert ran["flat"] == [0, 20, [0, 0, 0, 0]]
    assert ran["off"] == 0


def test_listens_once_and_refuses_a_page_without_a_globe(ran):
    assert ran["listeners"] == [1, 1]
    assert ran["reach"] == [20000, 50000, 400000]
    assert ran["bad"] == [False, False]


def test_registered_on_the_page():
    page = (JS_DIR.parent.parent / "worldview.html").read_text(encoding="utf-8")
    assert "{ global: 'SDAGroundSnap', mount: 'ext-groundsnap' }" in page
    assert '<div id="ext-groundsnap"></div>' in page
    assert '<script src="static/js/groundsnap.js"></script>' in page
    sw = (JS_DIR.parent / "sw.js").read_text(encoding="utf-8")
    assert "./static/js/groundsnap.js" in sw
    text = (JS_DIR / "groundsnap.js").read_text(encoding="utf-8")
    assert all(ord(ch) < 127 for ch in text) and "innerHTML" not in text
