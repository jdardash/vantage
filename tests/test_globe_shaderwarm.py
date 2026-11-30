# ruff: noqa: E501  (embedded JavaScript)
"""The globe's shader programs, fewer and built ahead (static/js/shaderwarm.js) under Node.

The shader set here keeps Cesium's shape: a program per count of imagery tiles and per set
of flags, written on first request, with the tile told which one it got. The WebGL context
records every call, and counts a link status asked of a program that is still building,
which is the wait this module exists to avoid.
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
var NONE = 0, BITS12 = 1;
var binds = [];
function prog(name, at) { return { name: name, _vertexShaderText: 'vs ' + name, _fragmentShaderText: 'fs ' + name,
  _attributeLocations: at, _program: undefined, gone: false, isDestroyed: function () { return this.gone; },
  _bind: function () { if (!this._program) { this._program = { byCesium: true }; binds.push(global.frameNo); } } }; }
global.Cesium = {
  TerrainQuantization: { NONE: NONE, BITS12: BITS12 },
  DrawCommand: function (o) { this.shaderProgram = o.shaderProgram; },
  DerivedCommand: { createLogDepthCommand: function (cmd) { var sp = cmd.shaderProgram;
    if (!sp.log) sp.log = prog(sp.name + ' log', sp._attributeLocations);
    return { command: { shaderProgram: sp.log } }; } },
  _shadersBrdfLutGeneratorFS: 'brdf text'
};
new vm.Script(fs.readFileSync(process.argv[2], 'utf8')).runInThisContext();
var W = global.SDAShaderWarm; var out = {};

function encoding(q) { return { quantization: q, getAttributeLocations: function () {
  return this.quantization === BITS12 ? { compressed0: 0, compressed1: 1 } : { position3DAndHeight: 0, textureCoordAndEncodedNormals: 1 }; } }; }
var FLAGS = ['applyBrightness', 'applyContrast', 'applyHue', 'applySaturation', 'applyGamma', 'applyAlpha', 'enableFog', 'perFragmentGroundAtmosphere'];
function makeSet() {
  var set = { material: { m: 1 }, baseFragmentShaderSource: { b: 1 }, _shadersByTexturesFlags: [], written: 0 };
  set.getShaderProgram = function (o) {
    var flags = o.surfaceTile.renderedMesh.encoding.quantization === BITS12 ? 256 : 0;
    FLAGS.forEach(function (k, i) { if (o[k]) flags |= 1 << i; });
    var n = o.numberOfDayTextures;
    var by = this._shadersByTexturesFlags[n] || (this._shadersByTexturesFlags[n] = {});
    var sh = by[flags];
    if (!sh || sh.material !== this.material) {
      this.written++;
      sh = by[flags] = { numberOfDayTextures: n, flags: flags, material: this.material, clippingShaderState: 0,
        clippingPolygonShaderState: 0,
        shaderProgram: prog('u' + n + ' f' + flags, o.surfaceTile.renderedMesh.encoding.getAttributeLocations()) };
    }
    o.surfaceTile.surfaceShader = sh;
    return sh.shaderProgram;
  };
  return set;
}
function makeGl(parallel) {
  var gl = { VERTEX_SHADER: 1, FRAGMENT_SHADER: 2, LINK_STATUS: 3, MAX_TEXTURE_IMAGE_UNITS: 4, programs: [], waited: 0, deleted: 0 };
  gl.getExtension = function (n) { return parallel && n === 'KHR_parallel_shader_compile' ? { COMPLETION_STATUS_KHR: 9 } : null; };
  gl.getParameter = function () { return 16; };
  gl.createShader = function (k) { return { kind: k }; };
  gl.shaderSource = function (s, t) { s.text = t; };
  gl.compileShader = function () {};
  gl.deleteShader = function () {};
  gl.createProgram = function () { var p = { texts: [], names: [], done: false }; gl.programs.push(p); return p; };
  gl.attachShader = function (p, s) { p.texts.push(s.text); };
  gl.bindAttribLocation = function (p, i, n) { p.names.push(n); };
  gl.linkProgram = function (p) { p.linked = true; };
  gl.getProgramParameter = function (p, w) { if (w === 9) return p.done; if (w === 3 && !p.done) gl.waited++; return true; };
  gl.deleteProgram = function (p) { p.gone = true; gl.deleted++; };
  gl.isContextLost = function () { return false; };
  gl.building = function () { return gl.programs.filter(function (p) { return !p.done; }).length; };
  gl.finish = function () { gl.programs.forEach(function (p) { p.done = true; }); };
  return gl;
}
function makeScene(parallel) {
  var frames = []; var gl = makeGl(parallel); var set = makeSet();
  var s = { globe: { _surfaceShaderSet: set, tilesLoaded: true, lightingFadeOutDistance: 1.0e7 },
    context: { _gl: gl, createViewportQuadCommand: function (t) { s.brdf = s.brdf || prog(t, { position: 0 }); return { shaderProgram: s.brdf }; } },
    postRender: { addEventListener: function (fn) { frames.push(fn); return function () { frames.splice(frames.indexOf(fn), 1); }; } },
    frameState: { useLogDepth: true, mode: 3, frameNumber: 1, cameraUnderground: false, fog: { enabled: true, renderable: true },
      camera: { positionWC: { x: 6.4e6, y: 0, z: 0 } } },
    highDynamicRange: false, frames: frames, gl: gl, set: set };
  s.frame = function (n) { for (var k = 0; k < (n || 1); k++) { s.frameState.frameNumber++; global.frameNo = (global.frameNo || 0) + 1; frames.slice().forEach(function (fn) { fn(); }); } };
  // Frames until nothing is queued or building, finishing what is building after each.
  s.drain = function () { for (var k = 0; k < 2000; k++) { s.frame(); gl.finish(); var st = W.stats(); if (!st.queued && !st.building && !st.waiting) break; } s.frame(); };
  return s;
}
function ask(s, n, over, q) {
  var o = { frameState: s.frameState, surfaceTile: { renderedMesh: { encoding: encoding(q || NONE) } }, numberOfDayTextures: n,
    showGroundAtmosphere: true, perFragmentGroundAtmosphere: false, enableFog: false };
  FLAGS.slice(0, 6).forEach(function (k) { o[k] = false; });
  for (var k in (over || {})) o[k] = over[k];
  var sp = s.set.getShaderProgram(o);
  return { name: sp.name, sp: sp, o: o };
}

// --- fewer sets of options -------------------------------------------------
var a = makeScene(true);
out.badScenes = [W.install(null), W.install({}), W.install({ globe: {} }), W.stats().on];
out.installed = [W.install(a), W.install(a), W.install(makeScene(true)), W.stats().on, a.frames.length];
var marble = ask(a, 16, { applyBrightness: true, applySaturation: true, applyContrast: true });
var esri = ask(a, 16, { applySaturation: true, applyContrast: true, applyGamma: true, applyHue: true });
var plain = ask(a, 16, {});
var bare = ask(a, 0, {});
out.oneTone = [marble.name === esri.name, esri.name === plain.name, marble.name, bare.name];
out.tileTold = marble.o.surfaceTile.surfaceShader.shaderProgram === marble.sp;
// Fog: on for every tile while the picture stays the same.
function fog(change) { var before = JSON.stringify([a.frameState.fog, a.frameState.cameraUnderground, a.frameState.mode,
    a.frameState.camera.positionWC.x, a.globe.lightingFadeOutDistance]);
  var over = { enableFog: false }; if (change) change(over); a.frameState.frameNumber++;
  var got = ask(a, 4, over).o.enableFog;
  var b = JSON.parse(before); a.frameState.fog = b[0]; a.frameState.cameraUnderground = b[1]; a.frameState.mode = b[2];
  a.frameState.camera.positionWC.x = b[3]; a.globe.lightingFadeOutDistance = b[4]; return got; }
out.fog = {
  low: fog(),
  alreadyOn: ask(a, 4, { enableFog: true }).o.enableFog,
  highUp: fog(function () { a.frameState.fog.enabled = false; }),
  notDrawn: fog(function () { a.frameState.fog.renderable = false; }),
  underground: fog(function () { a.frameState.cameraUnderground = true; }),
  flatMap: fog(function () { a.frameState.mode = 2; }),
  litGlobe: fog(function () { a.globe.lightingFadeOutDistance = 2.0e6; }),          // Day / night: the atmosphere is mixed in down here
  litNoAtmosphere: fog(function (o) { a.globe.lightingFadeOutDistance = 2.0e6; o.showGroundAtmosphere = false; }),
  farOut: fog(function () { a.frameState.camera.positionWC.x = 2.0e7; })
};
W.uninstall();
out.uninstalled = [W.stats().on, a.frames.length, ask(a, 16, { applyHue: true }).name === marble.name];

// --- built ahead ------------------------------------------------------------
var b = makeScene(true);
W.install(b);
b.frameState.fog.enabled = false; b.frameState.camera.positionWC.x = 2.0e7;   // the globe from far out: no fog up here
var seen = ask(b, 16, { perFragmentGroundAtmosphere: true });
seen.sp.log = prog(seen.sp.name + ' log', seen.sp._attributeLocations);
seen.sp.log._program = {};                                              // the map has built this one itself
out.queued = W.stats().queued;                                          // 3 heights x 2 packings x 17 counts + the reflectance table
b.globe.tilesLoaded = false; b.frame(3);
out.whileLoading = b.gl.building();
b.globe.tilesLoaded = true; b.frame(3);
out.settled = b.gl.building();
var destroyed = ask(b, 7, { perFragmentGroundAtmosphere: true });      // Cesium destroys one before it is handed over
b.gl.finish(); b.frame(2);
destroyed.sp.log = destroyed.sp.log || prog(destroyed.name + ' log', destroyed.sp._attributeLocations); destroyed.sp.log.gone = true;
binds.length = 0;
b.drain();
out.handed = { stats: W.stats(), binds: binds.length, onePerFrame: binds.every(function (f, i) { return i === 0 || f > binds[i - 1]; }),
  destroyedLeftAlone: destroyed.sp.log._program === undefined };
var texts = b.gl.programs.map(function (p) { return p.texts.join(' | '); });
out.built = { programs: b.gl.programs.length, distinct: Object.keys(texts.reduce(function (m, t) { m[t] = 1; return m; }, {})).length,
  waited: b.gl.waited, deleted: b.gl.deleted, stats: W.stats(),
  allLogDepth: texts.filter(function (t) { return / log$/.test(t); }).length,
  reflectance: texts.filter(function (t) { return t === 'vs brdf text | fs brdf text'; }).length,
  theMapsOwn: texts.filter(function (t) { return t.indexOf('fs ' + seen.sp.name + ' log') >= 0; }).length,
  packed: b.gl.programs.filter(function (p) { return p.names.join() === 'compressed0,compressed1'; }).length,
  unpacked: b.gl.programs.filter(function (p) { return p.names.join() === 'position3DAndHeight,textureCoordAndEncodedNormals'; }).length,
  first: texts.slice(0, 3), bareHasNoTone: texts.filter(function (t) { return /fs u0 f(128|64|0|384|320|256) log/.test(t); }).length };
// What the map asks for on the way down is among them: close in, fog on, the other packing.
b.frameState.fog.enabled = true; b.frameState.camera.positionWC.x = 6.4e6; b.frameState.frameNumber++;
var down = ask(b, 8, { applySaturation: true }, BITS12);
out.down = [down.o.enableFog, texts.indexOf('vs ' + down.name + ' log | fs ' + down.name + ' log') >= 0, W.stats().queued,
  !!(down.sp.log && down.sp.log._program && down.sp.log._program.byCesium)];
var mid = ask(b, 1, {}); b.frameState.fog.enabled = false; b.frameState.frameNumber++;
var between = ask(b, 3, {});
out.between = [between.o.enableFog, texts.indexOf('vs ' + between.name + ' log | fs ' + between.name + ' log') >= 0, W.stats().queued];
b.frameState.fog.enabled = true;
// Another material: every program is written again, so every one is built again.
var before = b.gl.programs.length;
b.set.material = { m: 2 };
ask(b, 16, {});
out.newMaterial = W.stats().queued;
b.drain();
out.rebuilt = b.gl.programs.length - before;
// Leaving with builds under way frees them.
ask(b, 2, { applySplit: true, perFragmentGroundAtmosphere: true }); b.set.material = { m: 3 }; ask(b, 2, {}); b.frame();
var flying = b.gl.building(); var gone = b.gl.deleted;
W.uninstall();
out.left = [flying > 0, b.gl.deleted - gone === flying, b.frames.length];

// --- where it cannot build ahead ---------------------------------------------
var c = makeScene(false);                                               // no KHR_parallel_shader_compile
out.noExtension = [W.install(c), W.stats().ahead, c.frames.length];
var c1 = ask(c, 16, { applyHue: true }); var c2 = ask(c, 16, {});
c.frame(5);
out.noExtensionStill = [c1.name === c2.name, c.gl.programs.length, W.stats().queued];
W.uninstall();
var d = makeScene(true); d.highDynamicRange = true; W.install(d); ask(d, 16, {}); d.drain();
out.hdr = d.gl.programs.map(function (p) { return p.texts[1]; });
W.uninstall();
var e = makeScene(true); e.frameState.useLogDepth = false; W.install(e); ask(e, 16, {}); e.drain();
out.plainDepth = [e.gl.programs.length, e.gl.programs.filter(function (p) { return / log$/.test(p.texts[1]); }).length];
W.uninstall();
// A shader set that throws on the stand-in tile: counted, and the map is not disturbed.
var f = makeScene(true); W.install(f);
var real = f.set.getShaderProgram; var own = null;
var g = makeScene(true); W.uninstall();
var inner = g.set.getShaderProgram;
g.set.getShaderProgram = function (o) { if (!o.surfaceTile.real) throw new Error('moved'); return inner.call(this, o); };
W.install(g);
var o = { frameState: g.frameState, surfaceTile: { real: true, renderedMesh: { encoding: encoding(NONE) } }, numberOfDayTextures: 2,
  showGroundAtmosphere: true, perFragmentGroundAtmosphere: false, enableFog: true };
var got = g.set.getShaderProgram(o);
g.drain();
out.throws = [!!got, W.stats().failed > 0, g.gl.programs.length, g.gl.waited];
W.uninstall();
console.log(JSON.stringify(out));
"""


@pytest.fixture(scope="module")
def ran(tmp_path_factory) -> dict:
    node = shutil.which("node")
    if not node:
        pytest.skip("node is not installed")
    path = tmp_path_factory.mktemp("shaderwarm") / "run.js"
    path.write_text(RUN, encoding="utf-8")
    res = subprocess.run([node, str(path), str(JS_DIR / "shaderwarm.js")], capture_output=True,
                         text=True, encoding="utf-8", timeout=60)
    assert res.returncode == 0, res.stderr
    return json.loads(res.stdout)


def test_installs_once_and_only_on_a_scene_it_knows(ran):
    assert ran["badScenes"] == [False, False, False, False]
    # the same scene again is fine, another scene is refused, one frame listener
    assert ran["installed"] == [True, True, False, True, 1]


def test_tiles_with_imagery_share_one_tone(ran):
    marble_is_esri, esri_is_plain, name, bare = ran["oneTone"]
    assert marble_is_esri and esri_is_plain
    assert name == "u16 f127"   # six tone flags and fog, 16 textures
    assert bare == "u0 f64"     # nothing to tone on a tile without imagery
    assert ran["tileTold"] is True


def test_fog_is_on_for_every_tile_only_where_it_changes_nothing(ran):
    fog = ran["fog"]
    assert fog["low"] is True and fog["alreadyOn"] is True
    assert fog["litNoAtmosphere"] is True
    for case in ("highUp", "notDrawn", "underground", "flatMap", "litGlobe", "farOut"):
        assert fog[case] is False, case


def test_uninstall_gives_cesium_its_own_back(ran):
    on, listeners, still_levelled = ran["uninstalled"]
    assert on is False and listeners == 0 and still_levelled is False


def test_every_count_height_and_packing_is_built_ahead_without_waiting(ran):
    assert ran["queued"] == 3 * 2 * 17 + 1
    assert ran["whileLoading"] == 1 and ran["settled"] == 3
    built = ran["built"]
    assert built["waited"] == 0                      # never asked how a build went before it was done
    assert built["programs"] == built["distinct"] == 3 * 2 * 17 - 1 + 1   # less the one the map built itself
    assert built["theMapsOwn"] == 0 and built["reflectance"] == 1
    assert built["allLogDepth"] == built["programs"] - 1                  # the version a tile is drawn with
    assert built["packed"] == 51 and built["unpacked"] == 50
    assert built["bareHasNoTone"] == 6
    assert built["deleted"] == built["programs"]
    assert built["stats"]["queued"] == 0 and built["stats"]["building"] == 0 and built["stats"]["failed"] == 0
    assert built["first"][0] == "vs brdf text | fs brdf text"
    assert built["first"][1].endswith("fs u1 f191 log")    # the height it was seen at first, most used counts first


def test_what_the_map_asks_for_next_is_already_built(ran):
    fog, built, queued, cesium_has_it = ran["down"]
    assert fog is True and built is True and queued == 0   # nothing new to queue either
    assert cesium_has_it is True                           # and Cesium's own copy is built: no wait at all
    fog, built, queued = ran["between"]
    assert fog is False and built is True and queued == 0


def test_finished_programs_go_to_cesium_one_a_frame(ran):
    handed = ran["handed"]
    assert handed["stats"]["waiting"] == 0 and handed["stats"]["failed"] == 0
    assert handed["binds"] >= 3 * 2 * 17 - 6 and handed["onePerFrame"] is True
    assert handed["stats"]["handed"] >= handed["binds"]
    assert handed["destroyedLeftAlone"] is True


def test_a_new_material_is_built_again(ran):
    assert ran["newMaterial"] == 3 * 2 * 17
    assert ran["rebuilt"] == 3 * 2 * 17
    in_flight, freed, listeners = ran["left"]
    assert in_flight and freed and listeners == 0


def test_without_parallel_compile_it_only_levels(ran):
    assert ran["noExtension"] == [True, False, 0]
    same, built, queued = ran["noExtensionStill"]
    assert same is True and built == 0 and queued == 0


def test_hdr_is_left_alone_and_plain_depth_builds_the_plain_program(ran):
    assert ran["hdr"] == ["fs brdf text"]
    programs, log_depth = ran["plainDepth"]
    assert programs == 3 * 2 * 17 + 1 and log_depth == 0


def test_a_cesium_that_moved_is_counted_not_fatal(ran):
    got, failed, built, waited = ran["throws"]
    assert got is True and failed is True and waited == 0
    assert built == 1   # the reflectance table only


def test_registered_on_the_page():
    page = (JS_DIR.parent.parent / "worldview.html").read_text(encoding="utf-8")
    assert '<script src="static/js/shaderwarm.js"></script>' in page
    assert "SDAShaderWarm.install(viewer.scene)" in page and "shaders=cesium" in page
    assert "./static/js/shaderwarm.js" in (JS_DIR.parent / "sw.js").read_text(encoding="utf-8")
    text = (JS_DIR / "shaderwarm.js").read_text(encoding="utf-8")
    assert "KHR_parallel_shader_compile" in text and "—" not in text
