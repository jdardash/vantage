// Marks on the ground stay on the ground when the globe has terrain. Modules
// place their dots and labels at height 0; seen at a tilt over Denver (1,600 m)
// a dot at 0 sits most of a mile from the thing it marks. Once the camera is
// low and still, every mark near it is put on the terrain: point, billboard
// and label collections by moving the point, entities by a height reference.
//
// Nothing happens without real terrain or above LOW_M, where the offset is
// smaller than the mark. Only marks stored within GROUND_M of the ellipsoid
// are touched; satellites and aircraft are far above it.
(function (global) {
  'use strict';

  var LOW_M = 120000;
  var GROUND_M = 60;
  var MIN_TERRAIN_M = 12; // the sea, and coasts where the dot already sits right
  var MAX_MARKS = 3000;
  var MAX_ENTITIES = 400;
  var WAIT_MS = 250;

  // Metres around the camera worth correcting: more when higher, never the whole planet.
  function reachM(heightM) { return Math.max(20000, Math.min(400000, heightM * 5)); }

  function isNum(v) { return typeof v === 'number' && isFinite(v); }

  function create(ctx) {
    var C = global.Cesium;
    var viewer = ctx.viewer;
    var scene = viewer.scene;
    var m = { lifted: [], entities: [], timer: null, off: [], enabled: true };

    function realTerrain() {
      var tp = viewer.terrainProvider;
      return !!tp && !(C.EllipsoidTerrainProvider && tp instanceof C.EllipsoidTerrainProvider);
    }

    // Every collection of marks under a primitive collection.
    function collections(root, out, depth) {
      for (var i = 0; i < root.length; i++) {
        var p = root.get(i);
        if (!p || p.show === false) continue;
        if ((C.PointPrimitiveCollection && p instanceof C.PointPrimitiveCollection) ||
            (C.BillboardCollection && p instanceof C.BillboardCollection) ||
            (C.LabelCollection && p instanceof C.LabelCollection)) out.push(p);
        else if (C.PrimitiveCollection && p instanceof C.PrimitiveCollection && depth < 4) {
          collections(p, out, depth + 1);
        }
      }
      return out;
    }

    function near(pos, eye, reach) {
      var dx = pos.x - eye.x;
      var dy = pos.y - eye.y;
      var dz = pos.z - eye.z;
      return dx * dx + dy * dy + dz * dz <= reach * reach;
    }

    // Where a mark at this stored height belongs, or null to leave it alone.
    function lift(pos) {
      var carto = C.Cartographic.fromCartesian(pos);
      if (!carto || carto.height < -1 || carto.height > GROUND_M) return null;
      // Up to MAX_MARKS of these a pass: off the tile's grid (static/js/ground.js)
      // where it can be read, since Cesium's own answer costs 10 ms a mark.
      var quick = global.SDAGround;
      var ground = quick && typeof quick.height === 'function' ? quick.height(scene, carto) : scene.globe.getHeight(carto);
      if (!isNum(ground) || Math.abs(ground) < MIN_TERRAIN_M) return null;
      return C.Cartesian3.fromRadians(carto.longitude, carto.latitude, ground + Math.max(2, carto.height));
    }

    function restoreMarks() {
      m.lifted.forEach(function (r) {
        // Moved since by its own module: the new position is the right one.
        try { if (C.Cartesian3.equals(r.mark.position, r.to)) r.mark.position = r.base; } catch (e) { /* removed */ }
        delete r.mark.sdaSnap;
      });
      m.lifted = [];
    }

    function restore() {
      restoreMarks();
      m.entities.forEach(function (r) {
        if (r.g.sdaClamped) { r.g.heightReference = r.was; delete r.g.sdaClamped; }
      });
      m.entities = [];
    }

    function snapMarks(eye, reach) {
      // Finer tiles arrive while the camera is still, so a lifted mark is put
      // right again rather than trusted.
      var kept = [];
      m.lifted.forEach(function (r) {
        var live = false;
        try { live = C.Cartesian3.equals(r.mark.position, r.to); } catch (e) { live = false; }
        if (!live) { delete r.mark.sdaSnap; return; }
        if (near(r.base, eye, reach)) {
          var to = lift(r.base);
          if (to) { r.to = to; r.mark.position = to; }
          kept.push(r);
        } else {
          r.mark.position = r.base;
          delete r.mark.sdaSnap;
        }
      });
      m.lifted = kept;
      collections(scene.primitives, [], 0).forEach(function (coll) {
        for (var i = 0; i < coll.length && m.lifted.length < MAX_MARKS; i++) {
          var mark = coll.get(i);
          if (!mark || mark.sdaSnap || mark.show === false || !mark.position) continue;
          if (!near(mark.position, eye, reach)) continue;
          var to = lift(mark.position);
          if (!to) continue;
          var r = { mark: mark, base: C.Cartesian3.clone(mark.position), to: to };
          mark.position = to;
          mark.sdaSnap = true;
          m.lifted.push(r);
        }
      });
    }

    function snapEntities(eye, reach) {
      if (!C.HeightReference) return;
      var lists = [viewer.entities];
      var ds = viewer.dataSources;
      for (var i = 0; ds && i < ds.length; i++) { if (ds.get(i).entities) lists.push(ds.get(i).entities); }
      var now = viewer.clock && viewer.clock.currentTime;
      lists.forEach(function (list) {
        (list.values || []).forEach(function (e) {
          if (m.entities.length >= MAX_ENTITIES || !e.position || e.position.isConstant === false) return;
          var parts = [e.point, e.billboard, e.label].filter(function (g) {
            return g && !g.sdaClamped && !g.heightReference;
          });
          if (!parts.length) return;
          var pos = null;
          try { pos = e.position.getValue ? e.position.getValue(now) : e.position; } catch (err) { pos = null; }
          if (!pos || !near(pos, eye, reach)) return;
          var carto = C.Cartographic.fromCartesian(pos);
          if (!carto || carto.height < -1 || carto.height > GROUND_M) return;
          parts.forEach(function (g) {
            m.entities.push({ g: g, was: g.heightReference });
            g.sdaClamped = true;
            g.heightReference = carto.height < 1 ? C.HeightReference.CLAMP_TO_GROUND
              : C.HeightReference.RELATIVE_TO_GROUND;
          });
        });
      });
    }

    function run() {
      m.timer = null;
      var cam = viewer.camera;
      var h = cam && cam.positionCartographic ? cam.positionCartographic.height : NaN;
      if (!m.enabled || !realTerrain()) { restore(); return 0; }
      if (!isNum(h) || h > LOW_M) { restoreMarks(); return 0; }
      var reach = reachM(h);
      try {
        snapMarks(cam.positionWC || cam.position, reach);
        snapEntities(cam.positionWC || cam.position, reach);
      } catch (e) { /* a collection destroyed mid-walk: the next stop does it */ }
      if (scene.requestRender) scene.requestRender();
      return m.lifted.length;
    }

    function queue() {
      if (m.timer) global.clearTimeout(m.timer);
      m.timer = global.setTimeout(run, WAIT_MS);
    }

    function listen(ev, fn) {
      if (ev && typeof ev.addEventListener === 'function') m.off.push(ev.addEventListener(fn));
    }
    listen(viewer.camera && viewer.camera.moveEnd, queue);
    listen(scene.globe && scene.globe.tileLoadProgressEvent, function (n) { if (!n) queue(); });
    listen(scene.globe && scene.globe.terrainProviderChanged, queue);

    m.run = run;
    m.restore = restore;
    m.destroy = function () {
      m.off.forEach(function (f) { if (typeof f === 'function') f(); });
      if (m.timer) global.clearTimeout(m.timer);
      restore();
    };
    return m;
  }

  var instance = null;

  global.SDAGroundSnap = {
    init: function (ctx) {
      try {
        if (!ctx || !ctx.viewer || !ctx.viewer.scene || !global.Cesium) return false;
        if (instance) instance.destroy();
        instance = create(ctx);
        return true;
      } catch (e) { instance = null; return false; }
    },
    run: function () { return instance ? instance.run() : 0; },
    setEnabled: function (on) { if (instance) { instance.enabled = !!on; instance.run(); } },
    count: function () { return instance ? instance.lifted.length : 0; },
    reachM: reachM
  };
})(typeof window !== 'undefined' ? window : this);
