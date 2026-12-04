// How high the ground is, asked cheaply. Cesium's own globe.getHeight and
// globe.pick find the answer by testing a ray against every triangle of a
// terrain tile, and a tile of Esri's elevation has about 131,000 of them: 10 ms
// a question, so a module that asks once per name or per mark freezes the page
// for seconds (29 s over Mount Rainier before this file).
//
// A loaded tile also keeps its heights as a grid. height() walks down to the
// deepest drawn tile over the point, the same walk globe.getHeight does, and
// reads the grid there: a few microseconds. blocked() answers "is there ground
// between these two points" by reading that grid along the line of sight, and
// pick() walks a ray down to the ground the same way.
//
// Cesium asks itself the same slow questions: the camera's height over the
// ground once a frame, the ground under every clamped mark and extruded building
// as it is made (Billboard and TerrainOffsetProperty call scene.getHeight), the
// same again each time a finer tile draws (QuadtreePrimitive.updateHeights, one
// triangle test per mark per tile), and the point under the pointer when a drag
// starts. 3,000 OpenStreetMap buildings over Paris were one 37 s freeze that way.
// install() puts the grid under those three calls, each with Cesium's own kept
// as its fallback; uninstall() puts them back.
//
// The walk leans on fields Cesium does not document (_surface, _levelZeroTiles,
// the _xxChild tiles). The page pins its Cesium version; if a later one moves
// them, usable() turns false and every call falls back to Cesium's own.
(function (global) {
  'use strict';

  var SIGHT_STEPS_MIN = 6;
  var SIGHT_STEPS_MAX = 32;
  var SIGHT_STEP_M = 400;
  var SIGHT_CLEAR_M = 5;      // ground this little above the line is the grid's roughness
  var SIGHT_END = 0.97;       // the last stretch is the ground the far point stands on
  var SIGHT_END_M = 60;
  var PICK_STEPS = 320;
  var PICK_STEP = 0.35;       // of the height left over the ground: steep ground is not stepped through
  var PICK_MIN_M = 2;
  var PICK_HALVINGS = 18;
  var PICK_CEILING_M = 9500;  // a ray climbing above every mountain has missed
  var PICK_FLOOR_M = -11000;  // the deepest sea floor: the top of the world under a negative exaggeration
  var SWEEP_MS = 2;           // a frame's share of re-reading clamped marks: Cesium's own figure
  var SWEEP_SETTLE = 3;       // frames after the last change: a tile that finished loading draws in the next one
  var SWEEP_ANYWAY = 300;     // frames between rounds nothing asked for

  var I = null;               // the scene install() was given
  var answered = null;        // the tile fromGrid last read

  function isNum(v) { return typeof v === 'number' && isFinite(v); }

  function inside(tile, lon, lat) {
    var r = tile && tile.rectangle;
    return !!r && lon >= r.west && lon <= r.east && lat >= r.south && lat <= r.north;
  }

  function roots(globe) {
    var s = globe && globe._surface;
    var z = s && s._levelZeroTiles;
    return z && typeof z.length === 'number' ? z : null;
  }

  function usable(scene) { return !!roots(scene && scene.globe); }

  function exaggerate(scene, h) {
    var ex = scene && scene.verticalExaggeration;
    if (!isNum(ex) || ex === 1) return h;
    var rel = isNum(scene.verticalExaggerationRelativeHeight) ? scene.verticalExaggerationRelativeHeight : 0;
    return rel + (h - rel) * ex;
  }

  // The height no drawn ground reaches. The grid's heights are exaggerated before a ray is
  // compared with them, so the ceiling is too: at x3 a 4,400 m ridge stands 13,200 m high.
  function ceiling(scene) {
    return Math.max(PICK_CEILING_M, exaggerate(scene, PICK_CEILING_M), exaggerate(scene, PICK_FLOOR_M));
  }

  function drawn(tile) {
    var d = tile.data;
    return !!d && !!d.renderedMesh && !!d.terrainData && typeof d.terrainData.interpolateHeight === 'function';
  }

  // The deepest drawn tile over a point; every drawn tile on the way down goes
  // into chain when one is given.
  function walk(scene, lon, lat, chain) {
    var z = roots(scene.globe);
    var tile = null;
    var best = null;
    for (var i = 0; i < z.length; i++) { if (inside(z[i], lon, lat)) { tile = z[i]; break; } }
    while (tile) {
      if (drawn(tile)) { best = tile; if (chain) chain.push(tile); }
      var next = tile._southwestChild;
      if (!inside(next, lon, lat)) {
        next = tile._southeastChild;
        if (!inside(next, lon, lat)) {
          next = tile._northwestChild;
          if (!inside(next, lon, lat)) {
            next = tile._northeastChild;
            if (!inside(next, lon, lat)) next = null;
          }
        }
      }
      tile = next;
    }
    return best;
  }

  // Height from the grids, or undefined where no drawn tile can say.
  function fromGrid(scene, lon, lat) {
    answered = null;
    var best = walk(scene, lon, lat, null);
    if (!best) return undefined;
    var h = best.data.terrainData.interpolateHeight(best.rectangle, lon, lat);
    if (isNum(h)) { answered = best; return exaggerate(scene, h); }
    // A tile whose grid is not readable yet leaves it to its parent.
    var chain = [];
    walk(scene, lon, lat, chain);
    for (var i = chain.length - 2; i >= 0; i--) {
      h = chain[i].data.terrainData.interpolateHeight(chain[i].rectangle, lon, lat);
      if (isNum(h)) { answered = chain[i]; return exaggerate(scene, h); }
    }
    return undefined;
  }

  // carto: { longitude, latitude } in radians. Metres, or undefined.
  function height(scene, carto) {
    if (!scene || !scene.globe || !carto) return undefined;
    if (usable(scene)) {
      try { return fromGrid(scene, carto.longitude, carto.latitude); } catch (e) { /* Cesium's own below */ }
    }
    var own = I && I.globe === scene.globe ? I.getHeight0 : scene.globe.getHeight;
    var h = typeof own === 'function' ? own.call(scene.globe, carto) : undefined;
    return isNum(h) ? h : undefined;
  }

  // True when terrain stands between two Cartesian points. null when the grids
  // cannot be read at all, so the caller can ask Cesium instead.
  function blocked(scene, from, to) {
    var C = global.Cesium;
    if (!C || !scene || !usable(scene) || !from || !to) return null;
    try {
      var far = C.Cartesian3.distance(from, to);
      if (!(far > 0)) return false;
      var last = Math.min(SIGHT_END, 1 - SIGHT_END_M / far);
      if (!(last > 0)) return false;
      var steps = Math.max(SIGHT_STEPS_MIN, Math.min(SIGHT_STEPS_MAX, Math.ceil(far / SIGHT_STEP_M)));
      var p = new C.Cartesian3();
      for (var i = 1; i <= steps; i++) {
        var t = last * i / (steps + 1);
        C.Cartesian3.lerp(from, to, t, p);
        var c = C.Cartographic.fromCartesian(p);
        if (!c) continue;
        var g = fromGrid(scene, c.longitude, c.latitude);
        if (isNum(g) && g > c.height + SIGHT_CLEAR_M) return true;
      }
      return false;
    } catch (e) { return null; }
  }

  function along(C, ray, t, out) {
    out.x = ray.origin.x + ray.direction.x * t;
    out.y = ray.origin.y + ray.direction.y * t;
    out.z = ray.origin.z + ray.direction.z * t;
    return C.Cartographic.fromCartesian(out);
  }

  // Where a ray from the camera meets the ground, in the 3D view: a Cartesian3,
  // null for a ray that leaves without touching it, undefined when this cannot
  // say (no grids, another view mode, a ray too long to walk) and Cesium should.
  function pick(scene, ray) {
    var C = global.Cesium;
    if (!C || !scene || !usable(scene) || !ray || !ray.origin || !ray.direction) return undefined;
    if (C.SceneMode && scene.mode !== C.SceneMode.SCENE3D) return undefined;
    try {
      var p = new C.Cartesian3();
      var t = 0;
      var before = 0;
      var wasHigh = Infinity;
      var ground = 0;
      var top = ceiling(scene);
      for (var i = 0; i < PICK_STEPS; i++) {
        var c = along(C, ray, t, p);
        if (!c) return undefined;
        var g = fromGrid(scene, c.longitude, c.latitude);
        if (isNum(g)) ground = g;
        var over = c.height - ground;
        if (over <= 0) {
          if (i === 0) return undefined;    // the camera is under the ground it knows
          var lo = before;
          var hi = t;
          for (var k = 0; k < PICK_HALVINGS; k++) {
            var mid = (lo + hi) / 2;
            var cm = along(C, ray, mid, p);
            var gm = cm ? fromGrid(scene, cm.longitude, cm.latitude) : undefined;
            if (cm && cm.height - (isNum(gm) ? gm : ground) > 0) lo = mid; else hi = mid;
          }
          along(C, ray, hi, p);
          return p;
        }
        if (c.height > wasHigh && c.height > top) return null;
        wasHigh = c.height;
        before = t;
        t += Math.max(PICK_MIN_M, over * PICK_STEP);
      }
      return undefined;
    } catch (e) { return undefined; }
  }

  // -------- under Cesium's own readers

  function clock() {
    return global.performance && typeof global.performance.now === 'function' ? global.performance.now() : Date.now();
  }

  function moved(s) {
    var cam = s.scene.camera;
    var p = cam && cam.positionWC;
    var d = cam && cam.directionWC;
    if (!p || !d) return false;
    var v = s.view;
    if (v[0] === p.x && v[1] === p.y && v[2] === p.z && v[3] === d.x && v[4] === d.y && v[5] === d.z) return false;
    v[0] = p.x; v[1] = p.y; v[2] = p.z; v[3] = d.x; v[4] = d.y; v[5] = d.z;
    return true;
  }

  // One mark: tell its owner when a finer tile than the last one it heard of is
  // drawn over it. A tile cut from its parent's grid says nothing new.
  function recheck(s, e) {
    var h;
    try { h = fromGrid(s.scene, e.lon, e.lat); } catch (err) { return; }
    var tile = answered;
    if (!isNum(h) || !tile) return;
    var level = isNum(tile.level) ? tile.level : 0;
    if (level <= e.level) return;
    var data = tile.data.terrainData;
    if (typeof data.wasCreatedByUpsampling === 'function' && data.wasCreatedByUpsampling()) return;
    e.level = level;
    var C = global.Cesium;
    var p = C && C.Cartesian3 && typeof C.Cartesian3.fromRadians === 'function'
      ? C.Cartesian3.fromRadians(e.lon, e.lat, h, undefined, s.scratch) : s.scratch;
    try { e.callback(p); } catch (err) { /* one mark's trouble is not the others' */ }
  }

  function compact(s) {
    if (s.dead < 64) return;
    s.list = s.list.filter(function (e) { return !!e.callback; });
    s.dead = 0;
  }

  // Once a frame, for SWEEP_MS: round the marks while the view or the tiles are
  // changing, one whole round after they stop, then nothing until they change.
  function sweep(budget) {
    var s = I;
    if (!s || !s.list.length) return;
    var z = roots(s.globe);
    if (!z) return;
    var i;
    if (z !== s.roots) {     // another terrain: every mark hears of it from the top
      s.roots = z;
      for (i = 0; i < s.list.length; i++) s.list[i].level = -1;
      s.stamp++;
    }
    if (s.globe.tilesLoaded === false || moved(s)) s.settle = SWEEP_SETTLE;
    if (++s.frames >= SWEEP_ANYWAY) { s.frames = 0; s.settle = Math.max(s.settle, 1); }
    if (s.settle > 0) { s.settle--; s.stamp++; }
    if (s.idle) {
      if (s.passStamp === s.stamp) return;
      s.idle = false;
      s.at = 0;
      s.passStamp = s.stamp;
      compact(s);
    }
    var end = clock() + (isNum(budget) ? budget : SWEEP_MS);
    var n = 0;
    for (;;) {
      if (s.at >= s.list.length) {
        s.at = 0;
        if (s.passStamp === s.stamp) { s.idle = true; return; }
        s.passStamp = s.stamp;   // it changed during the round: once more, from the next frame
        compact(s);
        return;
      }
      var e = s.list[s.at++];
      if (e.callback) recheck(s, e);
      if ((++n & 7) === 0 && clock() >= end) return;
    }
  }

  // Cesium's surface.updateHeight(cartographic, callback): the same promise,
  // kept by reading grids in sweep() instead of testing triangles.
  function watch(s, carto, callback) {
    var e = { lon: carto.longitude, lat: carto.latitude, level: -1, callback: callback, carto: carto, undo: null };
    s.list.push(e);
    s.stamp++;
    return function () {
      if (!e.callback) return;
      e.callback = undefined;
      if (e.undo) { var undo = e.undo; e.undo = null; undo(); return; }
      s.dead++;
    };
  }

  // Put the grid under globe.getHeight, globe.pickWorldCoordinates (globe.pick
  // goes through it) and the surface's updateHeight. True when it took.
  function install(scene) {
    if (I) return I.scene === scene;
    var globe = scene && scene.globe;
    var surface = globe && globe._surface;
    if (!surface || typeof globe.getHeight !== 'function' || typeof surface.updateHeight !== 'function') return false;
    var C = global.Cesium;
    var s = { scene: scene, globe: globe, surface: surface, list: [], at: 0, dead: 0, stamp: 1, passStamp: 0,
      idle: true, settle: 0, frames: 0, roots: roots(globe), view: [0, 0, 0, 0, 0, 0], scratch: C && C.Cartesian3 ? new C.Cartesian3() : {},
      getHeight0: globe.getHeight, pick0: globe.pickWorldCoordinates, updateHeight0: surface.updateHeight, off: null };
    globe.getHeight = function (carto) {
      if (carto && usable(scene)) {
        try {
          var h = fromGrid(scene, carto.longitude, carto.latitude);
          if (isNum(h)) return h;
        } catch (err) { /* Cesium's own below */ }
      }
      return s.getHeight0.call(globe, carto);
    };
    if (typeof s.pick0 === 'function') {
      globe.pickWorldCoordinates = function (ray, where, cullBackFaces, result) {
        var p = !where || where === scene ? pick(scene, ray) : undefined;
        if (p === null) return undefined;
        if (p && C && C.Cartesian3 && typeof C.Cartesian3.clone === 'function') return C.Cartesian3.clone(p, result);
        if (p) return p;
        return s.pick0.call(globe, ray, where, cullBackFaces, result);
      };
    }
    surface.updateHeight = function (carto, callback) {
      if (!carto || typeof callback !== 'function' || !usable(scene)) return s.updateHeight0.call(surface, carto, callback);
      return watch(s, carto, callback);
    };
    var tick = function () { sweep(); };
    var evt = scene.postRender;
    if (evt && typeof evt.addEventListener === 'function') {
      var off = evt.addEventListener(tick);
      s.off = typeof off === 'function' ? off : function () {
        if (typeof evt.removeEventListener === 'function') evt.removeEventListener(tick);
      };
    }
    I = s;
    return true;
  }

  // Cesium's own calls back in place; the marks being watched go back to it too.
  function uninstall() {
    var s = I;
    if (!s) return;
    I = null;
    s.globe.getHeight = s.getHeight0;
    if (typeof s.pick0 === 'function') s.globe.pickWorldCoordinates = s.pick0;
    s.surface.updateHeight = s.updateHeight0;
    if (s.off) { try { s.off(); } catch (err) { /* the scene is gone */ } }
    s.list.forEach(function (e) {
      if (!e.callback) return;
      try { e.undo = s.updateHeight0.call(s.surface, e.carto, e.callback); } catch (err) { e.undo = null; }
    });
    s.list = [];
  }

  // Cesium's own answers, whatever is installed: for measuring one against the other.
  var slow = {
    height: function (scene, carto) {
      var g = scene.globe;
      return (I && I.globe === g ? I.getHeight0 : g.getHeight).call(g, carto);
    },
    pick: function (scene, ray) {
      var g = scene.globe;
      return I && I.globe === g && I.pick0 ? I.pick0.call(g, ray, scene, true) : g.pick(ray, scene);
    }
  };

  global.SDAGround = { height: height, blocked: blocked, pick: pick, usable: usable,
    install: install, uninstall: uninstall, installed: function () { return !!I; },
    watching: function () { return I ? I.list.length - I.dead : 0; }, sweep: sweep, slow: slow };
})(typeof window !== 'undefined' ? window : this);
