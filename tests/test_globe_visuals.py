"""Tests for the globe visual-quality module (static/js/visuals.js).

Runs under Node's `vm` with the DOM stub and fake Cesium from tests/globe_vm.py, plus
fakes for post-process stages and imagery layers. Shaders cannot compile here, so their
text is checked for the constructs the page's styles.js relies on and for the automatic
uniforms the night mask needs; the render-error path that removes them is exercised.
"""

from __future__ import annotations

import pytest

from tests.globe_vm import JS_DIR, NODE, run_scenarios, value

MODULE = JS_DIR / "visuals.js"
needs_node = pytest.mark.skipif(NODE is None, reason="node is not installed")

EXTRA = r"""
function PostProcessStage(o) { var s = this; Object.keys(o).forEach(function (k) { s[k] = o[k]; });
  this.enabled = true; this.kind = 'stage'; }
function PostProcessStageComposite(o) { var s = this;
  Object.keys(o).forEach(function (k) { s[k] = o[k]; });
  if (this.inputPreviousStageTexture === undefined) this.inputPreviousStageTexture = true;
  this.enabled = true; this.kind = 'composite'; }
function ImageryLayer(provider) { this.provider = provider; this.alpha = 1; }
function UrlTemplateImageryProvider(o) { this.url = o.url; this.maximumLevel = o.maximumLevel; }
function Credit(t) { this.text = t; }
Cesium.PostProcessStage = PostProcessStage;
Cesium.PostProcessStageComposite = PostProcessStageComposite;
Cesium.ImageryLayer = ImageryLayer;
Cesium.UrlTemplateImageryProvider = UrlTemplateImageryProvider;
Cesium.Credit = Credit;
Cesium.SceneMode = { SCENE2D: 2, COLUMBUS_VIEW: 1, SCENE3D: 3 };
Cesium.DynamicAtmosphereLightingType = { NONE: 0, SCENE_LIGHT: 1, SUNLIGHT: 2 };
function DirectionalLight(o) { this.direction = Cesium.Cartesian3.clone(o.direction);
  this.intensity = o.intensity === undefined ? 1 : o.intensity; this.kind = 'directional'; }
Cesium.DirectionalLight = DirectionalLight;

function Layers() { this.list = []; }
Layers.prototype.add = function (l, i) { if (i === undefined) this.list.push(l);
  else this.list.splice(i, 0, l); return l; };
Layers.prototype.remove = function (l) { var at = this.list.indexOf(l);
  if (at >= 0) this.list.splice(at, 1); return at >= 0; };
Object.defineProperty(Layers.prototype, 'length',
  { get: function () { return this.list.length; } });

// Sun lighting chosen: the module's own default is daylight, tested on its own below.
var STORE = { 'sda.visuals.v1': JSON.stringify({ rev: 2, opts: { daylight: false } }) };
var localStorage = { getItem: function (k) { return k in STORE ? STORE[k] : null; },
  setItem: function (k, v) { STORE[k] = String(v); } };
this.localStorage = localStorage;

var NOW = 1000;
SDAVisuals._setClock(function () { return NOW; });
var BUDGETS = [];
window.SDAModels = { setBudget: function (b) { BUDGETS.push(b); } };
window.BASEMAPS = { earth: { lighting: false }, daynight: { lighting: true } };
window.currentBasemap = 'earth';
var v = makeViewer();
v.imageryLayers = new Layers();
var base1 = new ImageryLayer('blue'), base2 = new ImageryLayer('esri');
v.imageryLayers.add(base1); v.imageryLayers.add(base2);
window.basemapLayers = [base1, base2];
v.scene.skyAtmosphere.perFragmentAtmosphere = false;
v.scene.atmosphere = { dynamicLighting: 0 };
v.scene.globe.maximumScreenSpaceError = 2;
var SUN = { kind: 'sun' };
v.scene.light = SUN;
var ctx = { viewer: v, mount: new El('div') };
var g = v.scene.globe;
function glowStage() {
  return v.scene.postProcessStages.list.filter(function (s) {
    return s.name === 'sdaVisualsGlow'; })[0];
}
function frames(n, fps) {
  // n post-render callbacks spread over one 2 s window at the given rate.
  for (var i = 0; i < n; i++) { NOW += 1000 / fps; SDAVisuals._postRender(); }
}
"""

SCENARIOS: dict[str, str] = {}


def scenario(name: str, body: str) -> None:
    assert name not in SCENARIOS
    SCENARIOS[name] = body


scenario("adapt_pure", r"""
var a = SDAVisuals.adaptScale;
var s = { scale: 1.0 };
var out = [];
s = a(s, 20, 1.0); out.push([s.scale, s.changed]);
s = a(s, 20, 1.0); out.push([s.scale, s.changed]);
s = a(s, 40, 1.0); out.push([s.scale, s.changed]);
for (var i = 0; i < 3; i++) { s = a(s, 60, 1.0); }
out.push([s.scale, s.changed]);
s = a(a({ scale: 0.5, low: 1 }, 10, 1.0), 10, 1.0); out.push([s.scale]);
s = a({ scale: 1.0, high: 2 }, 60, 1.0); out.push([s.scale, s.changed]);
s = a({ scale: 0.8 }, NaN, 1.0); out.push([s.scale, s.changed]);
return out;
""")

scenario("status_text", r"""
return [SDAVisuals.statusText({ fps: 59.6, scale: 0.85, preset: 'medium', auto: true, note: '' }),
  SDAVisuals.statusText({ fps: 0, scale: 1, preset: 'high', auto: false,
    note: 'Glow switched off after a render error' })];
""")

scenario("init_defaults", r"""
var ok = SDAVisuals.init(ctx);
var glow = glowStage();
return { ok: ok, lighting: g.enableLighting, ground: g.showGroundAtmosphere,
  dyn: g.dynamicAtmosphereLightingFromSun, atmo: v.scene.atmosphere.dynamicLighting,
  fog: v.scene.fog.enabled, fxaa: v.scene.postProcessStages.fxaa.enabled,
  builtInBloom: v.scene.postProcessStages.bloom.enabled,
  glow: !!glow && glow.enabled, sse: g.maximumScreenSpaceError, scale: v.resolutionScale,
  fades: [g.lightingFadeOutDistance, g.lightingFadeInDistance, g.nightFadeOutDistance,
    g.nightFadeInDistance],
  layers: v.imageryLayers.list.map(function (l) {
    return l === base1 ? 'blue' : l === base2 ? 'esri' : l.provider.url; }),
  night: { day: v.imageryLayers.list[2].dayAlpha, night: v.imageryLayers.list[2].nightAlpha },
  budgets: BUDGETS, title: byTag(ctx.mount, 'H3')[0].textContent,
  options: byTag(ctx.mount, 'OPTION').map(function (o) { return o.textContent; }),
  boxes: byTag(ctx.mount, 'INPUT').length };
""")

scenario("glow_structure", r"""
SDAVisuals.init(ctx);
var glow = glowStage();
var gen = glow.stages[0], combine = glow.stages[1];
return { names: [gen.name, combine.name].concat(gen.stages.map(function (s) { return s.name; })),
  input: glow.inputPreviousStageTexture, genInput: gen.inputPreviousStageTexture,
  glowTexture: combine.uniforms.glowTexture, scales: gen.stages.map(function (s) {
    return s.textureScale; }),
  dirs: [gen.stages[1].uniforms.direction.x, gen.stages[2].uniforms.direction.y],
  threshold: gen.stages[0].uniforms.threshold };
""")

scenario("basemap_changes_reassert", r"""
SDAVisuals.init(ctx);
var out = {};
window.currentBasemap = 'daynight';
g.enableLighting = true;
NOW += 1500; SDAVisuals._preUpdate();
out.daynightLayers = v.imageryLayers.length;
out.daynightNight = SDAVisuals.state().nightLayer;
window.currentBasemap = 'earth';
g.enableLighting = false;          // what setBasemap('earth') writes
NOW += 1500; SDAVisuals._preUpdate();
out.earthLighting = g.enableLighting;
out.earthNight = SDAVisuals.state().nightLayer;
g.enableLighting = false;          // something else turned it off
NOW += 300; SDAVisuals._preUpdate();
out.throttled = g.enableLighting;
NOW += 1000; SDAVisuals._preUpdate();
out.again = g.enableLighting;
return out;
""")

scenario("lighting_off_follows_basemap", r"""
SDAVisuals.init(ctx);
SDAVisuals.setOption('lighting', false);
var earth = { lighting: g.enableLighting, night: SDAVisuals.state().nightLayer,
  fade: g.lightingFadeOutDistance };
SDAVisuals.setOption('atmosphere', false);
SDAVisuals.setOption('fog', false);
return { earth: earth, ground: g.showGroundAtmosphere, fog: v.scene.fog.enabled,
  stored: JSON.parse(STORE['sda.visuals.v1']).opts };
""")

scenario("presets", r"""
SDAVisuals.init(ctx);
SDAVisuals.setPreset('low');
var low = { scale: v.resolutionScale, fxaa: v.scene.postProcessStages.fxaa.enabled,
  glow: glowStage().enabled, sse: g.maximumScreenSpaceError,
  native: v.useBrowserRecommendedResolution };
SDAVisuals.setPreset('high');
var high = { scale: v.resolutionScale, fxaa: v.scene.postProcessStages.fxaa.enabled,
  glow: glowStage().enabled, sse: g.maximumScreenSpaceError,
  native: v.useBrowserRecommendedResolution,
  perFragment: v.scene.skyAtmosphere.perFragmentAtmosphere };
SDAVisuals.setPreset('bogus');
return { low: low, high: high, budgets: BUDGETS, preset: SDAVisuals.state().preset,
  select: byTag(ctx.mount, 'SELECT')[0].value };
""")

scenario("auto_adapts_to_fps", r"""
SDAVisuals.init(ctx);
SDAVisuals._postRender();                 // opens the first window
frames(40, 20); frames(40, 20);           // two slow windows
var down = v.resolutionScale;
frames(40, 20); frames(40, 20);
var down2 = v.resolutionScale;
for (var i = 0; i < 12; i++) frames(120, 60);   // three steps of three fast windows
var up = v.resolutionScale;
SDAVisuals.setAuto(false);
frames(40, 20); frames(40, 20);
var manual = v.resolutionScale;
var status = byClass(ctx.mount, 'sdavis-status')[0].textContent;
return { down: down, down2: down2, up: up, manual: manual, status: status };
""")

scenario("no_card_reader", r"""
SDAVisuals.init(ctx);
SDAVisuals._postRender();
for (var i = 0; i < 8; i++) frames(20, 10);
return { text: byClass(ctx.mount, 'sdavis-card')[0].textContent, card: SDAVisuals.state().card };
""")

scenario("still_view", r"""
var d = SDAVisuals.detailSse;
var pure = [d(2, true, 5000, -0.5), d(2, false, 5000, -0.5), d(2, true, 5000, -1.5),
  d(2, true, 200000, -0.5), d(1.2, true, 5000, -0.5), d(2, true, 5000)];
v.scene.fog = { enabled: true, density: 2e-4 };
v.camera.positionCartographic = { longitude: 0, latitude: 0, height: 5000 };
v.camera.pitch = -0.5;
SDAVisuals.init(ctx);
SDAVisuals._postRender();
v.camera.moveStart.raiseEvent();
frames(40, 20); v.camera.positionCartographic.height = 5100; frames(40, 20);
var moving = [v.resolutionScale, g.maximumScreenSpaceError];
v.camera.moveEnd.raiseEvent();
var before = v.resolutionScale;
await new Promise(function (r) { setTimeout(r, 420); });
var still = [v.resolutionScale, Math.round(g.maximumScreenSpaceError * 100) / 100];
var fog = v.scene.fog.density;
frames(40, 10); frames(40, 10); frames(40, 10);   // slow, but nothing is moving
var kept = v.resolutionScale;
v.camera.moveStart.raiseEvent();
var again = v.resolutionScale;
frames(45, 20); frames(45, 20); frames(45, 20);   // moveEnd never comes
var lost = v.resolutionScale;
SDAVisuals.setEnabled(false);
return { pure: pure, moving: moving, before: before, still: still, kept: kept, again: again,
  lost: lost, fog: fog, off: [g.maximumScreenSpaceError, v.scene.fog.density] };
""")

scenario("rest_on_a_phone", r"""
window.devicePixelRatio = 3;
v.canvas = { clientWidth: 390, clientHeight: 844 };
var rs = SDAVisuals.restScale || function () { return null; };
var p = { scale: 1, native: false };
var pure = [rs(p, 3, 390 * 844), rs(p, 1, 1920 * 1080), rs(p, 2, 1920 * 1080),
  rs({ scale: 0.75, native: false }, 1, 1e6), rs({ scale: 1, native: true }, 3, 390 * 844)];
SDAVisuals.init(ctx);
SDAVisuals._postRender();
v.camera.moveStart.raiseEvent();
var moving = v.resolutionScale;
v.camera.moveEnd.raiseEvent();
await new Promise(function (r) { setTimeout(r, 420); });
var still = v.resolutionScale;
frames(45, 20);
var kept = v.resolutionScale;
frames(14, 5);   // five frames a second, standing still
var slow = v.resolutionScale;
v.camera.moveStart.raiseEvent(); v.camera.moveEnd.raiseEvent();
await new Promise(function (r) { setTimeout(r, 420); });
return { pure: pure, seen: [moving, still, kept, slow, v.resolutionScale] };
""")

scenario("hidden_tab_does_not_adapt", r"""
SDAVisuals.init(ctx);
document.hidden = true;
SDAVisuals._postRender();
frames(40, 10); frames(40, 10); frames(40, 10);
return v.resolutionScale;
""")

scenario("render_error_drops_glow", r"""
SDAVisuals.init(ctx);
v.scene.renderError.raiseEvent(v.scene, new Error('shader'));
var after = { stages: v.scene.postProcessStages.list.length, state: SDAVisuals.state(),
  box: byTag(ctx.mount, 'INPUT').filter(function (b) { return b.checked === false; }).length };
SDAVisuals.setOption('glow', true);
return { after: after, rebuilt: !!glowStage() && glowStage().enabled };
""")

scenario("no_post_processing", r"""
delete Cesium.PostProcessStageComposite;
var ok = SDAVisuals.init(ctx);
return { ok: ok, state: SDAVisuals.state() };
""")

scenario("glow_off_outside_3d", r"""
SDAVisuals.init(ctx);
v.scene.mode = Cesium.SceneMode.SCENE2D;
NOW += 1500; SDAVisuals._preUpdate();
var flat = glowStage().enabled;
v.scene.mode = Cesium.SceneMode.SCENE3D;
NOW += 1500; SDAVisuals._preUpdate();
return [flat, glowStage().enabled];
""")

scenario("disable_restores_page_defaults", r"""
g.lightingFadeOutDistance = 1e7; g.lightingFadeInDistance = 2e7;
SDAVisuals.init(ctx);
SDAVisuals.setPreset('high');
SDAVisuals.setEnabled(false);
return { lighting: g.enableLighting, ground: g.showGroundAtmosphere, fog: v.scene.fog.enabled,
  fxaa: v.scene.postProcessStages.fxaa.enabled, scale: v.resolutionScale,
  native: v.useBrowserRecommendedResolution, sse: g.maximumScreenSpaceError,
  glow: glowStage().enabled, layers: v.imageryLayers.length,
  fades: [g.lightingFadeOutDistance, g.lightingFadeInDistance],
  status: byClass(ctx.mount, 'sdavis-status')[0].textContent, on: SDAVisuals.isEnabled() };
""")

scenario("sun_and_moon", r"""
// The page hides both before the modules start.
v.scene.sun.show = false; v.scene.moon.show = false;
SDAVisuals.init(ctx);
var shown = function () { return [v.scene.sun.show, v.scene.moon.show]; };
var out = { init: shown() };
SDAVisuals.setOption('sunMoon', false); out.off = shown();
SDAVisuals.setOption('sunMoon', true); out.on = shown();
// The sky view owns them while it is open and restores its own copy on exit.
window.SDASkyView = { isActive: function () { return true; } };
SDAVisuals.setOption('sunMoon', false); out.skyOpen = shown();
window.SDASkyView = { isActive: function () { return false; } };
NOW += 1500; SDAVisuals._preUpdate(); out.afterSky = shown();
SDAVisuals.setOption('sunMoon', true);
SDAVisuals.setEnabled(false); out.disabled = shown();
out.stored = JSON.parse(STORE['sda.visuals.v1']).opts.sunMoon;
return out;
""")

scenario("stored_settings_load", r"""
STORE['sda.visuals.v1'] = JSON.stringify({ preset: 'low', auto: false,
  opts: { glow: false, fog: false } });
SDAVisuals.init(ctx);
var s = SDAVisuals.state();
return { preset: s.preset, auto: s.auto, glow: s.opts.glow, fog: s.opts.fog,
  lighting: s.opts.lighting, fogOn: v.scene.fog.enabled };
""")


scenario("daylight_on", r"""
SDAVisuals.init(ctx);
SDAVisuals.setOption('daylight', true);
var s = SDAVisuals.state();
return { lighting: g.enableLighting, dyn: g.dynamicAtmosphereLighting,
  fromSun: g.dynamicAtmosphereLightingFromSun, atmo: v.scene.atmosphere.dynamicLighting,
  night: s.nightLayer, layers: v.imageryLayers.length,
  light: v.scene.light === SUN ? 'sun' : v.scene.light.kind, mode: s.lightMode,
  daylight: SDAVisuals.isDaylight(), glow: s.glow,
  first: byTag(ctx.mount, 'LABEL')[1].textContent };
""")

scenario("daylight_off_restores", r"""
setCamera(v, 8.52, 12.0, 1.5e7);
SDAVisuals.init(ctx);
SDAVisuals.setOption('daylight', true);
SDAVisuals.setOption('daylight', false);
var s = SDAVisuals.state();
return { lighting: g.enableLighting, sunBack: v.scene.light === SUN, mode: s.lightMode,
  atmo: v.scene.atmosphere.dynamicLighting, night: s.nightLayer,
  daylight: SDAVisuals.isDaylight() };
""")

scenario("flashlight_follows", r"""
SDAVisuals.init(ctx);
SDAVisuals.setOption('daylight', true);
v.camera.directionWC = new Cesium.Cartesian3(0, 0, -1);
v.scene.preRender.raiseEvent(v.scene, {});
var a = v.scene.light.direction;
a = [a.x, a.y, a.z];
v.camera.directionWC = new Cesium.Cartesian3(1, 0, 0);
v.scene.preRender.raiseEvent(v.scene, {});
var b = v.scene.light.direction;
return [a, [b.x, b.y, b.z]];
""")

scenario("close_view_lit_at_night", r"""
SDAVisuals.init(ctx);
var out = {};
function snap() { var s = SDAVisuals.state(); return { mode: s.lightMode,
  atmo: v.scene.atmosphere.dynamicLighting, dyn: g.dynamicAtmosphereLighting,
  lighting: g.enableLighting, light: v.scene.light === SUN ? 'sun' : v.scene.light.kind,
  glow: s.glow }; }
setCamera(v, 8.52, 12.0, 465); SDAVisuals._preUpdate(); out.close = snap();
setCamera(v, 8.52, 12.0, 1.5e7); SDAVisuals._preUpdate(); out.far = snap();
setCamera(v, 8.52, 12.0, 2.1e6); SDAVisuals._preUpdate(); out.band = snap();
setCamera(v, 8.52, 12.0, 1.9e6); SDAVisuals._preUpdate(); out.under = snap();
setCamera(v, 8.52, 12.0, 2.1e6); SDAVisuals._preUpdate(); out.bandFromClose = snap();
// A frame with the mode unchanged writes nothing.
g.dynamicAtmosphereLighting = 'untouched';
SDAVisuals._preUpdate(); out.untouched = g.dynamicAtmosphereLighting;
return out;
""")

scenario("daynight_black_marble", r"""
window.currentBasemap = 'daynight';
var bm = new ImageryLayer('black-marble'); bm.dayAlpha = 0; bm.show = true;
base2.dayAlpha = 1; base2.show = true;
window.basemapLayers = [base1, base2, bm];
v.imageryLayers.add(bm);
SDAVisuals.init(ctx);
var before = bm.show;
SDAVisuals.setOption('daylight', true);
var on = [bm.show, base2.show];
SDAVisuals.setOption('daylight', false);
var off = bm.show;
// The NIGHT basemap's own layer (dayAlpha 1) is never hidden.
window.currentBasemap = 'night';
var nightBase = new ImageryLayer('black-marble'); nightBase.show = true;
window.basemapLayers = [nightBase];
SDAVisuals.setOption('daylight', true);
return { before: before, on: on, off: off, nightBasemap: nightBase.show,
  lighting: g.enableLighting };
""")

scenario("daylight_is_the_default", r"""
delete STORE['sda.visuals.v1'];
SDAVisuals.init(ctx);
var s = SDAVisuals.state();
return { daylight: SDAVisuals.isDaylight(), mode: s.lightMode, lighting: g.enableLighting };
""")

scenario("old_store_takes_the_new_default", r"""
STORE['sda.visuals.v1'] = JSON.stringify(
  { preset: 'high', opts: { daylight: false, fog: false } });
SDAVisuals.init(ctx);
var first = SDAVisuals.state();
SDAVisuals.setOption('daylight', false);
SDAVisuals.init({ viewer: v, mount: new El('div') });
var again = SDAVisuals.state();
return { first: first.opts.daylight, fog: first.opts.fog, preset: first.preset,
  chosen: again.opts.daylight };
""")

scenario("daylight_persists", r"""
SDAVisuals.init(ctx);
SDAVisuals.setOption('daylight', true);
var stored = JSON.parse(STORE['sda.visuals.v1']).opts.daylight;
var ctx2 = { viewer: v, mount: new El('div') };
SDAVisuals.init(ctx2);
var s = SDAVisuals.state();
return { stored: stored, again: s.opts.daylight, mode: s.lightMode, lighting: g.enableLighting,
  box: byTag(ctx2.mount, 'INPUT')[1].checked };
""")

scenario("day_button_listener", r"""
var seen = [];
var off = SDAVisuals.onChange(function (on) { seen.push(on); });
SDAVisuals.init(ctx);
SDAVisuals.setOption('daylight', true);
// The panel checkbox drives the same option.
var box = byTag(ctx.mount, 'INPUT')[1];
box.checked = false; box.listeners.change.forEach(function (fn) { fn({}); });
var afterBox = SDAVisuals.isDaylight();
off();
SDAVisuals.setOption('daylight', true);
return { seen: seen, afterBox: afterBox };
""")

scenario("sky_view_keeps_mode", r"""
setCamera(v, 8.52, 12.0, 465);
SDAVisuals.init(ctx);
var out = { before: SDAVisuals.state().lightMode };
var open = true;
window.SDASkyView = { isActive: function () { return open; } };
// What skyview.js does on entry: save the flags, light the globe from the sun.
var saved = [g.enableLighting, g.dynamicAtmosphereLighting, g.dynamicAtmosphereLightingFromSun];
g.enableLighting = true; g.dynamicAtmosphereLighting = true;
g.dynamicAtmosphereLightingFromSun = true;
setCamera(v, 8.52, 12.0, 2);
NOW += 1500; SDAVisuals._preUpdate();
out.whileOpen = [g.enableLighting, g.dynamicAtmosphereLighting, SDAVisuals.state().lightMode];
// And on exit: put the saved flags and the camera back.
open = false;
g.enableLighting = saved[0]; g.dynamicAtmosphereLighting = saved[1];
g.dynamicAtmosphereLightingFromSun = saved[2];
setCamera(v, 8.52, 12.0, 465);
NOW += 1500; SDAVisuals._preUpdate();
out.after = [g.enableLighting, g.dynamicAtmosphereLighting, SDAVisuals.state().lightMode];
// Daylight switched on while the sky is open still lands once it closes.
open = true;
g.enableLighting = true; g.dynamicAtmosphereLighting = true;
SDAVisuals.setOption('daylight', true);
out.toggledOpen = g.enableLighting;
open = false;
g.enableLighting = saved[0]; g.dynamicAtmosphereLighting = saved[1];
NOW += 1500; SDAVisuals._preUpdate();
out.toggledAfter = [g.enableLighting, g.dynamicAtmosphereLighting, SDAVisuals.state().lightMode];
return out;
""")

scenario("disable_puts_sun_back", r"""
setCamera(v, 8.52, 12.0, 465);
SDAVisuals.init(ctx);
var close = v.scene.light !== SUN;
SDAVisuals.setEnabled(false);
return { close: close, sunBack: v.scene.light === SUN, mode: SDAVisuals.state().lightMode };
""")


# ---- which card draws it (gpuname.js loaded ahead of visuals.js, as on the page) ----

CARD = r"""
var SNACKS = [];
var snackUp = true;
window.SDAEarthUI = { snack: function (text, ms) {
  if (!snackUp) return false;
  SNACKS.push([text, ms]); return true; } };
function card(name) {
  v.scene.context = { _gl: { RENDERER: 1,
    getParameter: function (k) { return k === 1 ? 'WebKit WebGL' : name; },
    getExtension: function () { return { UNMASKED_RENDERER_WEBGL: 2 }; } } };
}
function cardEl() { return byClass(ctx.mount, 'sdavis-card')[0]; }
// One 2 s window with the camera somewhere new, so the view does not come to rest.
function moved(n, fps) { v.camera.positionCartographic.height += 100; frames(n, fps); }
function startMoving() {
  v.camera.positionCartographic = { longitude: 0, latitude: 0, height: 5000 };
  v.camera.moveStart.raiseEvent();
}
var D3D = ' Direct3D11 vs_5_0 ps_5_0, D3D11)';
var UHD = 'ANGLE (Intel, Intel(R) UHD Graphics (0x00009BC4)' + D3D;
var RTX = 'ANGLE (NVIDIA, NVIDIA GeForce RTX 5060 Laptop GPU (0x00002D19)' + D3D;
var SWIFT = 'ANGLE (Google, Vulkan 1.3.0 (SwiftShader Device (Subzero) (0x0000C0DE)), ' +
  'SwiftShader driver)';
"""

CARD_SCENARIOS = {
    "pure": r"""
var due = SDAVisuals.cardAdviceDue, text = SDAVisuals.cardText;
var soft = { kind: 'software', name: 'SwiftShader', advice: 'A' };
var built = { kind: 'built-in', name: 'Intel UHD Graphics', advice: 'B' };
var fast = { kind: 'separate', name: 'NVIDIA GeForce RTX 5060 Laptop GPU', advice: '' };
return {
  due: [due(soft, 0), due(built, 0), due(built, 4), due(built, 5), due(fast, 99), due(null, 99)],
  text: [text(soft, true), text(built, false), text(built, true), text(fast, true),
    text(null, true), text({ kind: 'unknown', name: '', advice: '' }, false)] };
""",
    "separate_card_is_named_and_nothing_more": r"""
card(RTX);
SDAVisuals.init(ctx);
SDAVisuals._postRender();
for (var i = 0; i < 8; i++) frames(20, 10);
return { text: cardEl().textContent, cls: cardEl().className, snacks: SNACKS.length,
  card: SDAVisuals.state().card, stored: STORE['sda.visuals.cardtold'] || null };
""",
    "built_in_card_is_named_only_once_it_stays_slow": r"""
card(UHD);
SDAVisuals.init(ctx);
SDAVisuals._postRender();
var start = [cardEl().textContent, cardEl().className];
for (var i = 0; i < 8; i++) frames(20, 10);   // slow before anyone has moved the camera
var untouched = SDAVisuals.state().card.due;
startMoving();
for (i = 0; i < 4; i++) moved(20, 10);
var four = SDAVisuals.state().card.due;
moved(100, 50);                               // one good window starts the count again
for (i = 0; i < 4; i++) moved(20, 10);
var again = SDAVisuals.state().card.due;
moved(20, 10);
var five = [SDAVisuals.state().card.due, cardEl().textContent, cardEl().className];
for (i = 0; i < 6; i++) moved(100, 50);       // it stays said, and is not said twice
return { start: start, untouched: untouched, four: four, again: again, five: five, snacks: SNACKS,
  after: cardEl().className, stored: STORE['sda.visuals.cardtold'] };
""",
    "a_still_view_is_not_counted": r"""
card(UHD);
SDAVisuals.init(ctx);
SDAVisuals._postRender();
startMoving();
for (var i = 0; i < 8; i++) frames(20, 10);   // the camera does not move: the view comes to rest
return { due: SDAVisuals.state().card.due, snacks: SNACKS.length };
""",
    "a_tab_that_was_away_is_not_a_slow_card": r"""
card(UHD);
SDAVisuals.init(ctx);
SDAVisuals._postRender();
startMoving();
for (var i = 0; i < 8; i++) {
  // 1.9 s at 60 fps, then the tab is away for 30 s and comes back in the same window.
  v.camera.positionCartographic.height += 100;
  frames(95, 50);
  NOW += 30000; SDAVisuals._postRender();
}
var away = SDAVisuals.state().card.due;
for (i = 0; i < 5; i++) moved(20, 10);        // and real slowness is still counted afterwards
return { away: away, after: SDAVisuals.state().card.due };
""",
    "software_drawing_is_said_at_once_and_once_a_browser": r"""
card(SWIFT);
snackUp = false;                               // the shell is not up yet
SDAVisuals.init(ctx);
var atInit = cardEl().textContent;
SDAVisuals._postRender();
frames(100, 50);
var before = [SDAVisuals.state().card.due, SNACKS.length, STORE['sda.visuals.cardtold'] || null];
snackUp = true;
frames(100, 50); frames(100, 50);
return { atInit: atInit, before: before, snacks: SNACKS, cls: cardEl().className,
  stored: STORE['sda.visuals.cardtold'] };
""",
    "a_browser_already_told_gets_the_panel_line_only": r"""
STORE['sda.visuals.cardtold'] = '1';
card(SWIFT);
SDAVisuals.init(ctx);
SDAVisuals._postRender();
frames(100, 50); frames(100, 50);
return { snacks: SNACKS.length, warned: cardEl().className, text: cardEl().textContent };
""",
    "no_name_no_line": r"""
card(null);
SDAVisuals.init(ctx);
SDAVisuals._postRender();
for (var i = 0; i < 8; i++) frames(20, 10);
return { text: cardEl().textContent, card: SDAVisuals.state().card, snacks: SNACKS.length };
""",
}


@pytest.fixture(scope="module")
def ran_card(tmp_path_factory):
    bodies = {k: EXTRA + CARD + body for k, body in CARD_SCENARIOS.items()}
    tmp = tmp_path_factory.mktemp("visuals_card")
    return run_scenarios(tmp, ["gpuname.js", "visuals.js"], bodies)


@needs_node
def test_card_advice_rule(ran_card):
    r = value(ran_card, "pure")
    assert r["due"] == [True, False, False, True, False, False]
    assert r["text"] == ["A", "Drawn by Intel UHD Graphics", "B",
                         "Drawn by NVIDIA GeForce RTX 5060 Laptop GPU", "", ""]


@needs_node
def test_a_separate_card_is_named_and_nothing_more(ran_card):
    r = value(ran_card, "separate_card_is_named_and_nothing_more")
    assert r["text"] == "Drawn by NVIDIA GeForce RTX 5060 Laptop GPU" and r["cls"] == "sdavis-card"
    assert r["snacks"] == 0 and r["stored"] is None
    assert r["card"] == {
        "name": "NVIDIA GeForce RTX 5060 Laptop GPU", "kind": "separate", "due": False}


@needs_node
def test_built_in_graphics_are_named_as_the_cause_only_once_the_view_stays_slow(ran_card):
    r = value(ran_card, "built_in_card_is_named_only_once_it_stays_slow")
    assert r["start"] == ["Drawn by Intel UHD Graphics", "sdavis-card"]
    assert r["untouched"] is False and r["four"] is False and r["again"] is False
    due, text, cls = r["five"]
    assert due is True and cls == "sdavis-card sdavis-warn"
    assert text.startswith(
        "The globe is running on this computer's built-in graphics (Intel UHD Graphics)")
    assert len(r["snacks"]) == 1 and r["snacks"][0] == [text, 15000]
    assert r["after"] == "sdavis-card sdavis-warn" and r["stored"] == "1"


@needs_node
def test_a_view_at_rest_does_not_count_against_the_card(ran_card):
    assert value(ran_card, "a_still_view_is_not_counted") == {"due": False, "snacks": 0}


@needs_node
def test_software_drawing_is_said_at_once_and_once_a_browser(ran_card):
    r = value(ran_card, "software_drawing_is_said_at_once_and_once_a_browser")
    assert r["atInit"] == "Drawn by SwiftShader"
    assert r["before"] == [True, 0, None]            # shown in the panel; the snackbar was not up
    assert len(r["snacks"]) == 1 and "hardware acceleration" in r["snacks"][0][0]
    assert r["cls"] == "sdavis-card sdavis-warn" and r["stored"] == "1"
    again = value(ran_card, "a_browser_already_told_gets_the_panel_line_only")
    assert again["snacks"] == 0 and again["warned"] == "sdavis-card sdavis-warn"
    assert "hardware acceleration" in again["text"]


@needs_node
def test_a_browser_that_gives_no_name_gets_no_line(ran_card):
    r = value(ran_card, "no_name_no_line")
    assert r["text"] == "" and r["snacks"] == 0
    assert r["card"] == {"name": "", "kind": "unknown", "due": False}


@needs_node
def test_a_tab_that_was_away_does_not_count_as_a_slow_card(ran_card):
    r = value(ran_card, "a_tab_that_was_away_is_not_a_slow_card")
    assert r == {"away": False, "after": True}


@needs_node
def test_without_the_card_reader_there_is_no_card_line(ran):
    # The first fixture loads visuals.js alone, as a page without gpuname.js would.
    assert value(ran, "no_card_reader") == {"text": "", "card": None}


@pytest.fixture(scope="module")
def ran(tmp_path_factory):
    # EXTRA calls SDAVisuals._setClock, so it runs after the module loads: each
    # scenario body starts with it.
    bodies = {k: EXTRA + body for k, body in SCENARIOS.items()}
    return run_scenarios(tmp_path_factory.mktemp("visuals"), ["visuals.js"], bodies)


@needs_node
def test_adapt_scale(ran):
    assert value(ran, "adapt_pure") == [
        [1.0, False], [0.85, True], [0.85, False], [0.95, True], [0.5], [1.0, False],
        [0.8, False]]


@needs_node
def test_status_text(ran):
    assert value(ran, "status_text") == [
        "60 fps | render scale 0.85 | MEDIUM AUTO",
        "render scale 1.00 | HIGH. Glow switched off after a render error"]


@needs_node
def test_defaults_on_init(ran):
    r = value(ran, "init_defaults")
    assert r["ok"] and r["lighting"] and r["ground"] and r["dyn"] and r["atmo"] == 2
    assert r["fog"] and r["fxaa"] and r["glow"]
    assert r["builtInBloom"] is False          # the page's detection glow is left alone
    assert r["sse"] == 2 and r["scale"] == 1.0
    assert r["fades"] == [2.0e6, 6.0e6, 1.0e7, 2.0e8]
    assert r["layers"][:2] == ["blue", "esri"]
    assert "VIIRS_Black_Marble" in r["layers"][2] and len(r["layers"]) == 3
    assert r["night"] == {"day": 0, "night": 1}
    assert r["budgets"] == ["medium"]
    assert r["title"] == "Visual quality" and r["options"] == ["LOW", "MEDIUM", "HIGH"]
    assert r["boxes"] == 9


@needs_node
def test_glow_is_a_two_level_composite(ran):
    r = value(ran, "glow_structure")
    assert r["names"] == ["sdaVisualsGlowGenerate", "sdaVisualsGlowCombine",
                          "sdaVisualsGlowBright", "sdaVisualsGlowBlurX", "sdaVisualsGlowBlurY"]
    assert r["input"] is False and r["genInput"] is True
    assert r["glowTexture"] == "sdaVisualsGlowGenerate"
    assert r["scales"] == [0.5, 0.5, 0.5] and r["dirs"] == [1, 1]
    assert r["threshold"] == pytest.approx(0.78)


def test_shader_text():
    text = MODULE.read_text(encoding="utf-8")
    for needed in ("czm_sunDirectionEC", "czm_inverseProjection", "czm_view", "out_FragColor",
                   "in vec2 v_textureCoordinates", "uniform sampler2D glowTexture"):
        assert needed in text
    for banned in ("#version", "texture2D", "gl_FragColor", "innerHTML"):
        assert banned not in text
    assert text.isascii()


@needs_node
def test_basemap_switch_keeps_lighting(ran):
    r = value(ran, "basemap_changes_reassert")
    assert r == {"daynightLayers": 2, "daynightNight": False, "earthLighting": True,
                 "earthNight": True, "throttled": False, "again": True}


@needs_node
def test_options_turn_off_cleanly(ran):
    r = value(ran, "lighting_off_follows_basemap")
    assert r["earth"] == {"lighting": False, "night": False, "fade": 1e7}
    assert r["ground"] is False and r["fog"] is False
    assert r["stored"]["lighting"] is False and r["stored"]["fog"] is False


@needs_node
def test_presets(ran):
    r = value(ran, "presets")
    assert r["low"] == {"scale": 0.75, "fxaa": False, "glow": False, "sse": 3, "native": True}
    assert r["high"] == {"scale": 1.0, "fxaa": True, "glow": True, "sse": 1.5, "native": False,
                         "perFragment": True}
    assert r["budgets"] == ["medium", "low", "high"]
    assert r["preset"] == "high" and r["select"] == "high"


@needs_node
def test_a_view_that_stands_still_is_drawn_in_full(ran):
    r = value(ran, "still_view")
    assert r["pure"] == [pytest.approx(4 / 3), 2, 2, 2, 1, 2]
    assert r["moving"] == [pytest.approx(0.85), 2] and r["before"] == r["moving"][0]
    assert r["still"] == [1, 1.33] and r["kept"] == 1
    assert r["again"] == pytest.approx(0.85)  # moving again takes the adapted scale back
    assert r["lost"] == 1
    assert r["fog"] == pytest.approx(1.2e-4) and r["off"] == [2, 2e-4]


@needs_node
def test_at_rest_a_phone_is_drawn_at_its_own_pixels(ran):
    r = value(ran, "rest_on_a_phone")
    assert r["pure"] == [2, 1, 1.3, 1, 1]
    # And not again on a machine that could not keep it up.
    assert r["seen"] == [1, 2, 2, 1, 1]


def test_auto_scale(ran):
    r = value(ran, "auto_adapts_to_fps")
    assert r["down"] == pytest.approx(0.85) and r["down2"] == pytest.approx(0.7)
    assert r["up"] == pytest.approx(1.0)
    assert r["manual"] == pytest.approx(1.0)
    assert r["status"].endswith("| MEDIUM")
    assert value(ran, "hidden_tab_does_not_adapt") == 1.0


@needs_node
def test_render_error_removes_glow(ran):
    r = value(ran, "render_error_drops_glow")
    assert r["after"]["stages"] == 0
    assert r["after"]["state"]["glow"] is False
    assert r["after"]["state"]["note"] == "Glow switched off after a render error"
    assert r["after"]["box"] == 2               # glow, and Always daylight (off by default)
    assert r["rebuilt"] is True


@needs_node
def test_without_post_processing(ran):
    r = value(ran, "no_post_processing")
    assert r["ok"] is True and r["state"]["glow"] is False
    assert r["state"]["note"] == "Glow needs Cesium post-processing"


@needs_node
def test_glow_only_in_3d(ran):
    assert value(ran, "glow_off_outside_3d") == [False, True]


@needs_node
def test_disable_restores(ran):
    r = value(ran, "disable_restores_page_defaults")
    assert r["lighting"] is False and r["ground"] is False and r["fog"] is False
    assert r["fxaa"] is False and r["scale"] == 1.0 and r["native"] is True
    assert r["sse"] == 2 and r["glow"] is False and r["layers"] == 2
    assert r["fades"] == [1e7, 2e7]
    assert r["status"].startswith("Off") and r["on"] is False


@needs_node
def test_stored_settings(ran):
    assert value(ran, "stored_settings_load") == {"preset": "low", "auto": False, "glow": False,
                                                  "fog": False, "lighting": True,
                                                  "fogOn": False}


@needs_node
def test_the_sun_and_moon_show_on_the_globe(ran):
    # Both are drawn by default so a click on either can say what it is; the
    # checkbox and switching the module off give the page's hidden state back,
    # and the sky view is left alone while it is open.
    assert value(ran, "sun_and_moon") == {
        "init": [True, True], "off": [False, False], "on": [True, True],
        "skyOpen": [True, True], "afterSky": [False, False],
        "disabled": [False, False], "stored": True}


@needs_node
def test_daylight_is_the_default_view(ran):
    assert value(ran, "daylight_is_the_default") == {
        "daylight": True, "mode": "daylight", "lighting": False}


@needs_node
def test_settings_from_before_the_default_changed(ran):
    """The old stored false was never a choice; a false stored since then is."""
    assert value(ran, "old_store_takes_the_new_default") == {
        "first": True, "fog": False, "preset": "high", "chosen": False}


@needs_node
def test_daylight_option_turns_night_off(ran):
    r = value(ran, "daylight_on")
    assert r["lighting"] is False and r["dyn"] is False and r["fromSun"] is False
    assert r["atmo"] == 0                       # DynamicAtmosphereLightingType.NONE
    assert r["night"] is False and r["layers"] == 2
    assert r["light"] == "directional" and r["mode"] == "daylight"
    assert r["daylight"] is True and r["glow"] is False
    assert r["first"] == "Always daylight"


@needs_node
def test_daylight_off_restores_sun(ran):
    assert value(ran, "daylight_off_restores") == {
        "lighting": True, "sunBack": True, "mode": "sun-far", "atmo": 2, "night": True,
        "daylight": False}


@needs_node
def test_flashlight_follows_camera(ran):
    assert value(ran, "flashlight_follows") == [[0, 0, -1], [1, 0, 0]]


@needs_node
def test_close_view_is_lit_at_night(ran):
    r = value(ran, "close_view_lit_at_night")
    assert r["close"] == {"mode": "sun-close", "atmo": 0, "dyn": False, "lighting": True,
                          "light": "directional", "glow": False}
    assert r["far"] == {"mode": "sun-far", "atmo": 2, "dyn": True, "lighting": True,
                        "light": "sun", "glow": True}
    assert r["band"]["mode"] == "sun-far" and r["band"]["light"] == "sun"   # hysteresis
    assert r["under"]["mode"] == "sun-close"
    assert r["bandFromClose"]["mode"] == "sun-close"
    assert r["untouched"] == "untouched"


@needs_node
def test_daynight_basemap_black_marble_hidden_in_daylight(ran):
    assert value(ran, "daynight_black_marble") == {
        "before": True, "on": [False, True], "off": True, "nightBasemap": True,
        "lighting": False}


@needs_node
def test_daylight_persists(ran):
    assert value(ran, "daylight_persists") == {
        "stored": True, "again": True, "mode": "daylight", "lighting": False, "box": True}


@needs_node
def test_day_button_mirrors_the_option(ran):
    r = value(ran, "day_button_listener")
    assert r["seen"][-2:] == [True, False] and r["afterBox"] is False
    assert len(r["seen"]) == 3                  # init, on, off; nothing after unsubscribe


@needs_node
def test_sky_view_leaves_the_mode_in_force(ran):
    assert value(ran, "sky_view_keeps_mode") == {
        "before": "sun-close", "whileOpen": [True, True, "sun-close"],
        "after": [True, False, "sun-close"], "toggledOpen": True,
        "toggledAfter": [False, False, "daylight"]}


@needs_node
def test_disabling_the_module_puts_the_sun_back(ran):
    assert value(ran, "disable_puts_sun_back") == {"close": True, "sunBack": True, "mode": "off"}


# ---- the cel-shaded style in styles.js, next to "Always daylight" ----------

STYLES_JS = JS_DIR / "styles.js"
PAGE = JS_DIR.parent.parent / "worldview.html"

CEL_SCENARIOS: dict[str, str] = {
    "cel_with_daylight": r"""
SDAVisuals.init(ctx);
SDAVisuals.setOption('daylight', true);
var fx = WorldViewStyles.create(Cesium, v.scene, {});
var picked = fx.setStyle('cel');
var stages = v.scene.postProcessStages.list;
var cel = fx.stages.cel;
var enabled = stages.filter(function (s) {
  return s.enabled && s.name.indexOf('worldviewStyle_') === 0; }).map(function (s) {
  return s.name; });
var hasDepth = fx.setUniform('cel', 'edgeThick', 0.8);
fx.tick(0.5);
return { supported: fx.supported, picked: picked, enabled: enabled,
  celIndex: stages.indexOf(cel), glowKept: !!glowStage() && glowStage().enabled === false,
  mode: SDAVisuals.state().lightMode, daylight: SDAVisuals.isDaylight(),
  uniforms: Object.keys(cel.uniforms).sort(), edge: cel.uniforms.edgeThick,
  noTime: !('time' in cel.uniforms), set: hasDepth,
  key: WorldViewStyles.styleForKey('-'), seven: WorldViewStyles.styleForKey('7'),
  last: WorldViewStyles.ORDER[WorldViewStyles.ORDER.length - 1],
  back: fx.setStyle('normal'), offAfter: cel.enabled };
""",
}


@pytest.fixture(scope="module")
def ran_cel(tmp_path_factory):
    bodies = {k: EXTRA + body for k, body in CEL_SCENARIOS.items()}
    return run_scenarios(tmp_path_factory.mktemp("cel"), ["visuals.js", "styles.js"], bodies)


def test_cel_style_registered():
    src = STYLES_JS.read_text(encoding="utf-8")
    assert "id: 'cel', label: 'CEL', key: '-'" in src
    shader = src.split("var CEL_SHADER")[1].split(";\n")[0]
    for needed in ("uniform sampler2D colorTexture", "uniform sampler2D depthTexture",
                   "czm_readDepth", "out_FragColor", "in vec2 v_textureCoordinates",
                   "bands = mix(256.0, 4.0, k)", "vec3(1.02, 1.0, 0.95)", "#ifdef LOG_DEPTH"):
        assert needed in shader
    for banned in ("#version", "texture2D", "gl_FragColor", "for (", "while ("):
        assert banned not in shader
    assert src.isascii() and "\u2014" not in src


def test_cel_on_the_page():
    page = PAGE.read_text(encoding="utf-8")
    assert "case '-': setViewMode('cel'); break;" in page
    # 7 to 0 stay the camera modes.
    assert "case '7': setCameraMode(" in page
    assert 'data-mode="cel"' in page and "cel:    { bloom: 0," in page
    assert "body.mode-cel #cesiumContainer canvas" in page


@needs_node
def test_cel_runs_beside_always_daylight(ran_cel):
    r = value(ran_cel, "cel_with_daylight")
    assert r["supported"] is True and r["picked"] == "cel"
    assert r["enabled"] == ["worldviewStyle_cel"]
    assert r["celIndex"] >= 0
    assert r["mode"] == "daylight" and r["daylight"] is True
    assert r["glowKept"] is True        # daylight turned the glow off; the style leaves it be
    assert r["uniforms"] == ["edgeThick", "intensity", "saturation"]
    assert r["edge"] == 0.8 and r["set"] is True and r["noTime"] is True
    assert r["key"] == "cel" and r["seven"] is None and r["last"] == "cel"
    assert r["back"] == "normal" and r["offAfter"] is False
