// Where the camera stands relative to the ground it looks at.
//
// Share links. A link's camera height (c=lon,lat,height,...) was written on a globe with no
// terrain, so it has always meant metres above the ground as drawn. That is still what it
// means: with terrain on, the ground's own height is added, so a link from 465 m over Kano
// (ground 460 m) opens 465 m over Kano and not on the street. A link written now also
// carries ag=, the height above the ground it was made at, or e=1 when the ground was not
// known, and then the height is taken as it is. Never closer than MIN_CLEAR to the ground.
//
// Search. clearView() picks the side a place is looked at from: the ground along the line
// of sight is read for a ring of headings and the first one that sees the place is used,
// steeper if every side is hidden by a ridge.

(function (global) {
  'use strict';

  var MIN_CLEAR = 30;
  var HIGH = 60000;            // above this the ground makes no difference
  var WAIT_MS = 15000;
  var STEPS = 10;              // points along a line of sight
  var HEADINGS = [0, 45, -45, 90, -90, 135, -135, 180];

  function isNum(v) { return typeof v === 'number' && isFinite(v); }

  function hasTerrain(C, viewer) {
    var tp = viewer && viewer.terrainProvider;
    return !!(tp && tp.tilingScheme && !(C.EllipsoidTerrainProvider && tp instanceof C.EllipsoidTerrainProvider));
  }

  // Heights in metres for [lon, lat] degrees, zeros without terrain or when it fails.
  function heights(C, viewer, points, level) {
    if (!hasTerrain(C, viewer)) return Promise.resolve(points.map(function () { return 0; }));
    var cs = points.map(function (p) { return C.Cartographic.fromDegrees(p[0], p[1]); });
    var job;
    try {
      job = level === undefined && viewer.terrainProvider.availability && C.sampleTerrainMostDetailed
        ? C.sampleTerrainMostDetailed(viewer.terrainProvider, cs)
        : C.sampleTerrain(viewer.terrainProvider, level === undefined ? 11 : level, cs);
    } catch (e) { job = Promise.reject(e); }
    return Promise.resolve(job).then(function (out) {
      return out.map(function (c) { return isNum(c.height) ? c.height : 0; });
    }, function () { return points.map(function () { return 0; }); });
  }

  // Resolves when the globe has terrain, at once if it has, and gives up after a while.
  function whenTerrain(C, viewer, ms) {
    if (hasTerrain(C, viewer)) return Promise.resolve(true);
    var ev = viewer.scene && viewer.scene.globe && viewer.scene.globe.terrainProviderChanged;
    if (!ev || typeof ev.addEventListener !== 'function') return Promise.resolve(false);
    return new Promise(function (resolve) {
      var off;
      function done(v) {
        if (typeof off === 'function') off();
        global.clearTimeout(t);
        resolve(v);
      }
      var t = global.setTimeout(function () { done(false); }, isNum(ms) ? ms : WAIT_MS);
      off = ev.addEventListener(function () { if (hasTerrain(C, viewer)) done(true); });
    });
  }

  // What a link says: { c: [...], above: metres above the ground } or { c, fixed: true }.
  function parseCamera(q) {
    var c = String((q && q.c) || '').split(',').map(Number);
    if (c.length < 3 || !isNum(c[0]) || !isNum(c[1]) || !isNum(c[2])) return null;
    if (q.ag !== undefined && q.ag !== '' && isNum(Number(q.ag))) return { c: c, above: Number(q.ag) };
    if (q.e === '1') return { c: c, fixed: true };
    return { c: c, above: c[2] };
  }

  function cameraHeight(cam, ground) {
    var h = cam.fixed ? cam.c[2] : ground + cam.above;
    return Math.max(h, ground + MIN_CLEAR);
  }

  function setView(C, viewer, c, height) {
    viewer.camera.setView({
      destination: C.Cartesian3.fromDegrees(c[0], c[1], height),
      orientation: {
        heading: C.Math.toRadians(isNum(c[3]) ? c[3] : 0),
        pitch: C.Math.toRadians(isNum(c[4]) ? c[4] : -45),
        roll: C.Math.toRadians(isNum(c[5]) ? c[5] : 0)
      }
    });
  }

  // Put the camera where a link says, now, and again once the ground is known unless the
  // person has moved it meanwhile. Resolves with the height used, or null.
  function applyCamera(C, viewer, q) {
    var cam = parseCamera(q);
    if (!cam) return Promise.resolve(null);
    var first = cameraHeight(cam, 0);
    setView(C, viewer, cam.c, first);
    if (first > HIGH) return Promise.resolve(first);
    return whenTerrain(C, viewer).then(function (on) {
      if (!on) return first;
      return heights(C, viewer, [[cam.c[0], cam.c[1]]]).then(function (got) {
        var at = viewer.camera.positionCartographic;
        // Cesium itself may lift the camera out of the ground; only a sideways move is the person's.
        if (at && (Math.abs(at.longitude * 180 / Math.PI - cam.c[0]) > 1e-4 ||
            Math.abs(at.latitude * 180 / Math.PI - cam.c[1]) > 1e-4)) return first;
        var h = cameraHeight(cam, got[0]);
        setView(C, viewer, cam.c, h);
        return h;
      });
    });
  }

  // The link fields that say what the height is measured from.
  function shareFields(C, viewer, carto) {
    if (!carto) return [];
    if (!hasTerrain(C, viewer)) return ['ag=' + Math.round(carto.height)];
    var g;
    try { g = viewer.scene.globe.getHeight(carto); } catch (e) { g = undefined; }
    return isNum(g) ? ['ag=' + Math.round(carto.height - g)] : ['e=1'];
  }

  // ---------------------------------------------------------------------
  // A view of a place that nothing hides
  // ---------------------------------------------------------------------

  var R = 6371000;

  function offset(lon, lat, headingDeg, metres) {
    var a = headingDeg * Math.PI / 180;
    return [lon + metres * Math.sin(a) / (R * Math.cos(lat * Math.PI / 180)) * 180 / Math.PI,
      lat + metres * Math.cos(a) / R * 180 / Math.PI];
  }

  // Points on the ground under the line from the target to a camera that looks along
  // heading, and the line's height over the target at each of them.
  function sightLine(lon, lat, view, heading) {
    var pitch = Math.abs(view.pitch) * Math.PI / 180;
    var flat = view.range * Math.cos(pitch);
    var out = [];
    for (var i = 1; i <= STEPS; i++) {
      var d = flat * i / STEPS;
      out.push({ at: offset(lon, lat, heading + 180, d), up: d * Math.tan(pitch) + d * d / (2 * R) });
    }
    return out;
  }

  // line heights against ground heights: metres of room at the tightest point.
  function room(line, ground, target) {
    var least = Infinity;
    line.forEach(function (p, i) { least = Math.min(least, target + p.up - ground[i]); });
    return least;
  }

  // { heading, pitch, range, ground } for a place; heading 0 unless something is in the way.
  function clearView(C, viewer, lon, lat, view) {
    var plain = { heading: 0, pitch: view.pitch, range: view.range, ground: 0 };
    if (!hasTerrain(C, viewer)) return Promise.resolve(plain);
    if (view.pitch <= -70 || view.range > HIGH) {
      return heights(C, viewer, [[lon, lat]], 9).then(function (g) { plain.ground = g[0]; return plain; });
    }
    var lines = HEADINGS.map(function (h) { return sightLine(lon, lat, view, h); });
    var points = [[lon, lat]];
    lines.forEach(function (l) { l.forEach(function (p) { points.push(p.at); }); });
    // Fine enough to see a valley wall, few enough tiles to be quick.
    var level = view.range < 8000 ? 12 : view.range < 25000 ? 11 : 9;
    return heights(C, viewer, points, level).then(function (g) {
      plain.ground = g[0];
      var need = Math.max(20, view.range * 0.03);
      var rooms = lines.map(function (l, i) { return room(l, g.slice(1 + i * STEPS, 1 + (i + 1) * STEPS), g[0]); });
      for (var i = 0; i < rooms.length; i++) {
        if (rooms[i] >= need) { plain.heading = HEADINGS[i]; return plain; }
      }
      // Hidden from every side: from the side with the most room, steeply enough to see in.
      var best = rooms.indexOf(Math.max.apply(null, rooms));
      var steep = 0;
      lines[best].forEach(function (p, k) {
        var flat = view.range * Math.cos(view.pitch * Math.PI / 180) * (k + 1) / STEPS;
        steep = Math.max(steep, Math.atan2(g[1 + best * STEPS + k] - g[0] + need, flat));
      });
      plain.heading = HEADINGS[best];
      plain.pitch = -Math.min(80, Math.max(Math.abs(view.pitch), steep * 180 / Math.PI + 4));
      return plain;
    });
  }

  global.SDAGroundView = {
    applyCamera: applyCamera, parseCamera: parseCamera, cameraHeight: cameraHeight, shareFields: shareFields,
    heights: heights, hasTerrain: hasTerrain, whenTerrain: whenTerrain, clearView: clearView,
    sightLine: sightLine, room: room, MIN_CLEAR: MIN_CLEAR
  };
})(typeof window !== 'undefined' ? window : this);
