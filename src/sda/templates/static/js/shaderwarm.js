/* shaderwarm.js: the globe's shader programs, fewer of them and built before the map needs one.
 *
 * Cesium writes one shader program for every number of imagery tiles a terrain tile is
 * drawn with (0 to 16) times every set of options, and builds each the first time a tile
 * needs it, waiting for the graphics driver: 60 to 600 ms with nothing drawn, about 18
 * times on the way down to a city (measured 2026-11-29, tools/shaders.py in the brief).
 *
 * Two things are done about it, both under Cesium's own getShaderProgram.
 *
 * Fewer sets of options. A tile's tone options (brightness, contrast, hue, saturation,
 * gamma, alpha) are switched on whenever it has imagery: a layer left at 1.0 then costs
 * a multiplication by one, and Blue Marble, Esri and tiles carrying both share a program.
 * Fog is switched on for every tile while the camera is low enough to have fog at all,
 * as long as that leaves the picture alone (see foggy()).
 *
 * Built ahead. The browser keeps a finished program by its text. When the map first asks
 * for one set of options, this asks Cesium for the same options at every other count, at
 * the other two camera heights (far out, in between, close) and for the other of the two
 * ways a tile's vertices are packed, builds each on the
 * browser's own threads (KHR_parallel_shader_compile; the page keeps drawing) and throws
 * the result away. Cesium's own build of the same text then finds it in the browser's
 * cache: about 5 to 15 ms instead of 60 to 600 (tools/warmtest.py, warmcap.py: 200 kept,
 * worst frame 21 ms while building). That short build is asked for here too, one program
 * a frame, so a view that needs twenty of them at once does not pay for twenty in one frame.
 *
 * What a tile is drawn with is not the program the shader set hands out but the
 * logarithmic-depth version Cesium derives from it, so that is the one built ahead, made
 * by Cesium's own DerivedCommand so the text is the same to the letter.
 *
 * One more is built ahead the same way: the program that fills Cesium's reflectance table
 * the first time a 3D model is drawn. Its 1,024-step loop took the driver 340 ms.
 *
 * Where building ahead is not free. The figures above came from the headless shell. In
 * the full browser on an Intel integrated card the slowest hand-over of a load waited
 * 0.5 to 0.7 s, where an RTX 5060 is usually under 15 ms, and one cold load's long tasks
 * added up to 7.6 to 8.2 s against 1.9 to 2.7 s for Cesium alone (tools/stall.py in the
 * brief, 2026-11-30); in the shell the same card froze for 2.2 s in about one load in
 * five. So each hand-over is timed. Over 50 ms, and nothing is built or handed over for
 * 3 s. The third such, or one over half a second, and building ahead stops for the
 * session: the map builds what it needs when it needs it, as Cesium does alone, still
 * with fewer sets of options. stats() says so (slowHands, stopped).
 *
 * It reads Cesium 1.119 internals (globe._surfaceShaderSet, a program's shader text and
 * attribute locations, DerivedCommand, _shadersBrdfLutGeneratorFS). Anything missing and install() returns false and changes nothing.
 * The first program of a set of options never seen before is still built the old way.
 */
(function (global) {
  'use strict';

  var IN_FLIGHT_LOADING = 1;   // programs building at once while the map is loading tiles
  var IN_FLIGHT_SETTLED = 3;   // and once it has what it needs
  var BUILD_MS = 3;            // page time a frame may spend having Cesium write shader text
  var SLOW_HAND_MS = 50;       // a hand-over is 5 to 15 ms where building ahead is free
  var REST_MS = 3000;          // after a slower one nothing is built or handed over for this long
  var SLOW_HANDS = 3;          // and at this many, building ahead stops for good
  var STOP_HAND_MS = 500;      // as it does after one this long: that was a freeze, not a hitch
  var MAX_UNITS = 16;          // most imagery tiles Cesium draws on a terrain tile in one pass
  // The counts tiles ask for on arriving somewhere, most often first; then the rest.
  var COUNTS = [16, 1, 8, 0, 4, 2, 12, 3, 6, 9, 5, 7, 10, 11, 13, 14, 15];
  var TONES = ['applyBrightness', 'applyContrast', 'applyHue', 'applySaturation', 'applyGamma', 'applyAlpha'];
  var SCENE3D = 3;

  var state = null;

  function now() {
    return global.performance && typeof performance.now === 'function' ? performance.now() : Date.now();
  }

  function has(o, k) { return Object.prototype.hasOwnProperty.call(o, k); }

  // Whether turning fog on for a tile Cesium left it off for changes nothing to see.
  // Cesium leaves it off where the fog would be under a thousandth. A tile without it
  // gets the ground atmosphere mixed in instead, by a factor that is zero while the
  // camera is nearer the Earth's centre than globe.lightingFadeOutDistance (GlobeFS.glsl).
  // So: fog on for this frame, 3D, above ground, and either no ground atmosphere or
  // that factor at zero.
  function foggy(s, options) {
    var fs = options.frameState;
    var fog = fs && fs.fog;
    if (!fog || !fog.enabled || fog.renderable === false || fs.cameraUnderground || fs.mode !== SCENE3D) return false;
    if (!options.showGroundAtmosphere) return true;
    if (fs.frameNumber !== s.fogFrame) {
      s.fogFrame = fs.frameNumber;
      var p = fs.camera && fs.camera.positionWC;
      var out = s.scene.globe.lightingFadeOutDistance;
      s.fogSame = !!p && typeof out === 'number' && Math.sqrt(p.x * p.x + p.y * p.y + p.z * p.z) <= out;
    }
    return s.fogSame;
  }

  function tone(options, on) {
    for (var i = 0; i < TONES.length; i++) options[TONES[i]] = on;
  }

  // The options Cesium is about to choose a program by, with fewer ways to differ.
  function level(s, options) {
    if (options.numberOfDayTextures > 0) tone(options, true);
    if (options.enableFog === false && foggy(s, options)) options.enableFog = true;
  }

  // The calls of Cesium's createAndLinkProgram, in its order, without asking how it went.
  function build(gl, sp) {
    var vs = gl.createShader(gl.VERTEX_SHADER);
    gl.shaderSource(vs, sp._vertexShaderText);
    gl.compileShader(vs);
    var fs = gl.createShader(gl.FRAGMENT_SHADER);
    gl.shaderSource(fs, sp._fragmentShaderText);
    gl.compileShader(fs);
    var p = gl.createProgram();
    gl.attachShader(p, vs);
    gl.attachShader(p, fs);
    var at = sp._attributeLocations;
    if (at) {
      for (var name in at) if (has(at, name)) gl.bindAttribLocation(p, at[name], name);
    }
    gl.linkProgram(p);
    p.__sdaAhead = true;   // so a measurement can tell these from the map's own
    gl.deleteShader(vs);
    gl.deleteShader(fs);
    return p;
  }

  function known(s, flags) {
    var f = s.families[flags];
    return !!f && f.material === s.set.material && f.base === s.set.baseFragmentShaderSource;
  }

  function remember(s, flags) {
    s.families[flags] = { material: s.set.material, base: s.set.baseFragmentShaderSource };
  }

  function copy(options, encoding) {
    var snap = {};
    for (var k in options) if (has(options, k)) snap[k] = options[k];
    // A stand-in tile: Cesium reads the mesh's encoding and writes the shader it chose.
    snap.surfaceTile = { renderedMesh: { encoding: encoding }, surfaceShader: undefined };
    return snap;
  }

  // A tile's vertices come packed in 12 bits or not at all, by how tall the tile is, and
  // the two take different programs. This is the encoding with the other packing: the
  // shader set reads the packing and the attribute names that follow from it, no more.
  function packings(encoding) {
    var Q = global.Cesium && global.Cesium.TerrainQuantization;
    if (!Q || typeof Q.NONE !== 'number' || typeof Q.BITS12 !== 'number' ||
        (encoding.quantization !== Q.NONE && encoding.quantization !== Q.BITS12) ||
        typeof encoding.getAttributeLocations !== 'function') return [encoding];
    var twin = Object.create(encoding);
    twin.quantization = encoding.quantization === Q.NONE ? Q.BITS12 : Q.NONE;
    return [encoding, twin];
  }

  // The three camera heights the options change with: far out the atmosphere is worked
  // out per pixel and there is no fog, close in there is fog, and between them neither.
  function heights(options) {
    var here = [!!options.perFragmentGroundAtmosphere, !!options.enableFog];
    var all = options.showGroundAtmosphere ? [[false, true], [false, false], [true, false]] : [[false, true], [false, false]];
    var out = [here];
    for (var i = 0; i < all.length; i++) {
      if (all[i][0] !== here[0] || all[i][1] !== here[1]) out.push(all[i]);
    }
    return out;
  }

  // The map has just been handed a program this has not seen.
  function first(s, options, sp) {
    s.seen.add(sp);
    var tile = options.surfaceTile;
    var sh = tile && tile.surfaceShader;
    if (!sh || sh.shaderProgram !== sp || !tile.renderedMesh || !tile.renderedMesh.encoding) return;
    // Clipped globes are rare here and their text depends on more than the options.
    if (sh.clippingShaderState || sh.clippingPolygonShaderState) return;
    if (known(s, sh.flags)) return;
    remember(s, sh.flags);
    var mode = options.frameState ? options.frameState.mode : undefined;
    var hs = heights(options);
    var packs = packings(tile.renderedMesh.encoding);
    for (var h = 0; h < hs.length; h++) {
      for (var q = 0; q < packs.length; q++) {
        var snap = copy(options, packs[q]);
        snap.perFragmentGroundAtmosphere = hs[h][0];
        snap.enableFog = hs[h][1];
        for (var i = 0; i < COUNTS.length; i++) {
          if (COUNTS[i] > s.maxUnits) continue;
          s.queue.push({ snap: snap, units: COUNTS[i], mode: mode, material: s.set.material,
            base: s.set.baseFragmentShaderSource });
        }
      }
    }
  }

  // Has Cesium write (or find) the program of one queued entry; null when it is out of date.
  function program(s, e) {
    var set = s.set;
    var snap = e.snap;
    if (set.material !== e.material || set.baseFragmentShaderSource !== e.base) return null;
    if (snap.frameState && snap.frameState.mode !== e.mode) return null;
    snap.numberOfDayTextures = e.units;
    tone(snap, e.units > 0);
    snap.surfaceTile.surfaceShader = undefined;
    var sp = s.own.call(set, snap);
    var sh = snap.surfaceTile.surfaceShader;
    if (sh && !known(s, sh.flags)) remember(s, sh.flags);
    if (sp) s.seen.add(sp);
    return sp;
  }

  // The program a tile is drawn with, given the one the shader set chose: Scene swaps in
  // the logarithmic-depth version when that depth buffer is in use. Null when this
  // cannot tell (HDR adds a further version; it is off in this app).
  function drawn(s, sp) {
    var scene = s.scene;
    if (scene.highDynamicRange) return null;
    var fs = scene.frameState;
    if (!fs || !fs.useLogDepth) return sp;
    var C = global.Cesium;
    if (!C || !C.DerivedCommand || typeof C.DerivedCommand.createLogDepthCommand !== 'function' ||
        typeof C.DrawCommand !== 'function') return null;
    var made = C.DerivedCommand.createLogDepthCommand(new C.DrawCommand({ shaderProgram: sp }), scene.context);
    return made && made.command && made.command.shaderProgram ? made.command.shaderProgram : null;
  }

  // Cesium's BrdfLutGenerator makes its program with exactly this call, so the shader
  // cache hands it the one built here.
  function reflectance(s) {
    var C = global.Cesium;
    var text = C && C._shadersBrdfLutGeneratorFS;
    var context = s.scene.context;
    if (typeof text !== 'string' || !context || typeof context.createViewportQuadCommand !== 'function') return null;
    var command = context.createViewportQuadCommand(text);
    return command && command.shaderProgram ? command.shaderProgram : null;
  }

  // A hand-over the page had to wait for: on this machine building ahead is not free.
  // Rest, in case the driver was only busy with the page loading; the third time, give
  // up and leave the map to build what it needs when it needs it, as Cesium does alone.
  function slow(s, took) {
    s.slowHands++;
    if (took <= STOP_HAND_MS && s.slowHands < SLOW_HANDS) { s.restUntil = now() + REST_MS; return; }
    s.stopped = true;
    s.queue.length = 0;
    s.ready.length = 0;
  }

  function pump() {
    var s = state;
    if (!s) return;
    var gl = s.gl;
    var i;
    for (i = s.flying.length - 1; i >= 0; i--) {
      var done = true;
      try {
        done = !!gl.getProgramParameter(s.flying[i], s.ext.COMPLETION_STATUS_KHR) ||
          (typeof gl.isContextLost === 'function' && gl.isContextLost());
      } catch (err) { done = true; }
      if (!done) continue;
      var ok = false;
      try {
        ok = !!gl.getProgramParameter(s.flying[i], gl.LINK_STATUS);   // finished: this no longer waits
        gl.deleteProgram(s.flying[i]);
      } catch (err2) { /* a lost context has nothing to free */ }
      // Once building ahead has stopped, what was still under way is freed and goes to nobody.
      if (ok && !s.stopped && s.flying[i].__sdaFor) s.ready.push(s.flying[i].__sdaFor);
      s.flying.splice(i, 1);
      s.warmed++;
    }
    if (now() < s.restUntil) return;
    // One finished program a frame is given to Cesium to build for itself, out of the cache.
    while (s.ready.length) {
      var next = s.ready.shift();
      try {
        if (next._program || typeof next._bind !== 'function' ||
            (typeof next.isDestroyed === 'function' && next.isDestroyed())) continue;
        var t0 = now();
        next._bind();
        s.handed++;
        var took = now() - t0;
        s.handMs = Math.max(s.handMs, took);
        if (took > SLOW_HAND_MS) { slow(s, took); return; }
      } catch (err7) { s.failed++; }
      break;
    }
    if (!s.queue.length) return;
    // While tiles are loading Cesium is building programs of its own; one at a time beside it.
    var room = s.scene.globe.tilesLoaded === false ? IN_FLIGHT_LOADING : IN_FLIGHT_SETTLED;
    var t = now();
    while (s.queue.length && s.flying.length < room && now() - t < BUILD_MS) {
      var e = s.queue.shift();
      try {
        var sp = e.other ? e.other(s) : program(s, e);
        if (sp && !e.other) sp = drawn(s, sp);
        if (!sp || sp._program || s.started.has(sp)) continue;   // stale, built already, or under way
        if (typeof sp._vertexShaderText !== 'string' || typeof sp._fragmentShaderText !== 'string') continue;
        s.started.add(sp);
        var p = build(gl, sp);
        p.__sdaFor = sp;
        s.flying.push(p);
      } catch (err3) { s.failed++; }
    }
  }

  function install(scene) {
    if (state) return state.scene === scene;
    var globe = scene && scene.globe;
    var set = globe && globe._surfaceShaderSet;
    var gl = scene && scene.context && scene.context._gl;
    if (!set || typeof set.getShaderProgram !== 'function' || !gl || typeof gl.getExtension !== 'function' ||
        typeof WeakSet !== 'function' || !scene.postRender ||
        typeof scene.postRender.addEventListener !== 'function') return false;
    var ext = null;
    try { ext = gl.getExtension('KHR_parallel_shader_compile'); } catch (err) { ext = null; }
    var limit = MAX_UNITS;
    try {
      var units = gl.getParameter(gl.MAX_TEXTURE_IMAGE_UNITS);
      if (typeof units === 'number' && units > 0) limit = Math.min(MAX_UNITS, units);
    } catch (err4) { /* keep the default */ }
    var s = state = { scene: scene, set: set, gl: gl, ext: ext, own: set.getShaderProgram, maxUnits: limit,
      seen: new WeakSet(), started: new WeakSet(), families: {}, queue: [], flying: [], ready: [], warmed: 0, handed: 0,
      handMs: 0, slowHands: 0, restUntil: 0, stopped: false, failed: 0,
      last: null, fogFrame: -1, fogSame: false };
    set.getShaderProgram = function (options) {
      try { level(s, options); } catch (err5) { s.failed++; }
      var sp = s.own.call(set, options);
      // Without the extension a build ahead would stall the page the way Cesium's does.
      if (s.ext && !s.stopped && sp && sp !== s.last) {
        s.last = sp;
        if (!s.seen.has(sp)) {
          try { first(s, options, sp); } catch (err6) { s.failed++; }
        }
      }
      return sp;
    };
    s.wrapped = set.getShaderProgram;
    if (ext) {
      s.queue.push({ other: reflectance });
      s.remove = scene.postRender.addEventListener(pump);
    }
    return true;
  }

  function uninstall() {
    var s = state;
    if (!s) return;
    state = null;
    if (s.set.getShaderProgram === s.wrapped) s.set.getShaderProgram = s.own;
    if (typeof s.remove === 'function') s.remove();
    else if (s.ext && s.scene.postRender.removeEventListener) s.scene.postRender.removeEventListener(pump);
    for (var i = 0; i < s.flying.length; i++) {
      try { s.gl.deleteProgram(s.flying[i]); } catch (err) { /* context gone */ }
    }
  }

  function stats() {
    var s = state;
    if (!s) return { on: false };
    return { on: true, ahead: !!s.ext, families: Object.keys(s.families).length, queued: s.queue.length,
      building: s.flying.length, warmed: s.warmed, waiting: s.ready.length, handed: s.handed,
      worstHandMs: Math.round(s.handMs), slowHands: s.slowHands, stopped: s.stopped, failed: s.failed };
  }

  var api = { install: install, uninstall: uninstall, stats: stats, pump: pump, COUNTS: COUNTS };
  global.SDAShaderWarm = api;
  if (typeof module !== 'undefined' && module.exports) module.exports = api;
})(typeof window !== 'undefined' ? window : globalThis);
