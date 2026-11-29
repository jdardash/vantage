// Viewshed from any point: the ground an observer standing there can see.
//
// Google Earth Pro's "Show viewshed", free and with the numbers: pick a point
// (or use the map centre, or your own position from My location), set the
// observer's height above the ground and a radius up to 20 km, and the visible
// ground is drawn as translucent polygons with its area in km2.
//
// Method: rays every 1 degree, each sampled outward against the globe terrain
// at a fixed tile level matched to the sample spacing (the approach camview.js
// measured: sampleTerrainMostDetailed took 119 s for one cone, a fixed level
// 13 to 15 took 2 to 7 s). Heights drop with the curve of the Earth under
// standard refraction (k = 0.13). Walking out from the eye, a sample is seen
// while its elevation angle is at least the largest angle of every nearer
// sample, so ground beyond a ridge that rises back into view is counted too,
// not only the ground up to the first ridge. When 3D tiles are on the globe and
// the radius is at most 2 km, the same points are also sampled against the
// tiles (scene.sampleHeightMostDetailed) and the higher of the two is used.
//
// Every polygon is an entity named "Viewshed" with properties.type "Viewshed"
// and detail_rows (observer, height, radius, visible area), and the observer is
// a point that says the same, so a click on either says what it is.
//
// The shared core (visibleRange, visibility, destination, sampleHeights,
// usableTerrain) is also what static/js/camview.js uses for camera cones, so
// both draw the ground the same way. Load this file before camview.js.
//
// Written for this project; nothing adapted. Loaded by worldview.html and
// started from EXTENSIONS with mount 'ext-viewshed'.
(function (global) {
  'use strict';

  var R_MEAN = 6371008.8;
  var REFRACTION_K = 0.13;
  var EQUATOR_M = 40075016.7;
  var TERRAIN_TIMEOUT_MS = 30000;
  var TILES_TIMEOUT_MS = 60000;
  var TILES_MAX_RADIUS_M = 2000;
  var STEP_DEG = 1;
  var MAX_RADIUS_M = 20000;
  var MIN_RADIUS_M = 100;
  var MAX_HEIGHT_M = 500;
  var MIN_SAMPLES = 20;
  var DENSE_UNIFORM_M = 2000;
  var NEAR_POWER = 1.6;
  var MAX_SAMPLES = 120;
  var TYPE = 'Viewshed';
  var OBSERVER_TYPE = 'Viewshed observer';
  var STYLE_ID = 'sdaviewshed-style';
  var FILL = 'rgba(64, 255, 128, 0.32)';
  var RIM = 'rgba(255, 176, 0, 0.9)';
  var CREDIT = 'Ground heights from the globe terrain (and 3D tiles when shown). ' +
    'Earth curve and standard refraction included.';

  var CSS = [
    '.vs-row { display: flex; align-items: center; gap: 6px; margin: 4px 0; font-size: 10px; }',
    '.vs-lab { flex: 0 0 52px; color: var(--hud-dim, #a5abb3); }',
    '.vs-row input[type=range] { flex: 1; min-width: 0; accent-color: var(--hud-color, #8ab4f8); }',
    '.vs-val { flex: 0 0 52px; text-align: right; }',
    '.vs-btns { display: flex; flex-wrap: wrap; gap: 4px; margin: 4px 0; }',
    '.vs-btn { background: none; border: 1px solid rgba(138,180,248,0.35); font: inherit; font-size: 9px;',
    '  color: var(--hud-color, #8ab4f8); padding: 2px 6px; cursor: pointer; border-radius: 2px; }',
    '.vs-btn[aria-pressed=true] { background: rgba(138,180,248,0.18); }',
    '.vs-help { font-size: 9px; color: var(--hud-dim, #a5abb3); line-height: 1.4; }',
    '.vs-result { font-size: 10px; margin-top: 4px; min-height: 12px; }',
    '.vs-status { font-size: 9px; margin-top: 3px; min-height: 11px; }',
    '.vs-chk { display: flex; align-items: center; gap: 4px; font-size: 9px; margin: 3px 0; }',
    '.vs-credit { font-size: 8px; color: var(--hud-dim, #a5abb3); margin-top: 4px; }'
  ].join('\n');

  // ---------------------------------------------------------------- pure maths

  // Nothing is measured on, or read off, Google's 3D tiles (photorule.js).
  function onGoogle() { return !!(global.SDAPhotoRule && global.SDAPhotoRule.on()); }

  function isNum(x) { return typeof x === 'number' && isFinite(x); }
  function clamp(v, lo, hi) { return Math.max(lo, Math.min(hi, v)); }
  function toRad(d) { return d * Math.PI / 180; }
  function toDeg(r) { return r * 180 / Math.PI; }

  // Walking outward from the eye, a sample is seen while its elevation angle is
  // at least the largest angle of every nearer sample. The answer is the
  // distance of the last sample seen before the first hidden one.
  function visibleRange(profile, eyeH) {
    var best = -Infinity;
    var seen = 0;
    var eye = isNum(eyeH) ? eyeH : 0;
    for (var i = 0; i < (profile || []).length; i++) {
      var s = profile[i] || {};
      var d = Number(s.d);
      if (!(d > 0)) continue;
      var h = isNum(s.h) ? s.h : 0;
      var ang = Math.atan2(h - eye, d);
      if (ang < best) break;
      best = ang;
      seen = d;
    }
    return seen;
  }

  // The same walk, without stopping at the first ridge: one flag per sample,
  // true where the ground is in view (ground behind a ridge that climbs above
  // the ridge's angle is seen again).
  function visibility(profile, eyeH) {
    var best = -Infinity;
    var eye = isNum(eyeH) ? eyeH : 0;
    return (profile || []).map(function (s) {
      s = s || {};
      var d = Number(s.d);
      if (!(d > 0)) return false;
      var h = isNum(s.h) ? s.h : 0;
      var ang = Math.atan2(h - eye, d);
      var seen = ang >= best - 1e-12;
      if (ang > best) best = ang;
      return seen;
    });
  }

  // Destination point on a sphere of radius R_MEAN: [lon, lat] in degrees.
  function destination(lon, lat, bearingDeg, distM) {
    if (!(distM > 0)) return [lon, lat];
    var b = toRad(bearingDeg);
    var la = toRad(lat);
    var lo = toRad(lon);
    var ad = distM / R_MEAN;
    var la2 = Math.asin(Math.sin(la) * Math.cos(ad) + Math.cos(la) * Math.sin(ad) * Math.cos(b));
    var lo2 = lo + Math.atan2(Math.sin(b) * Math.sin(ad) * Math.cos(la),
      Math.cos(ad) - Math.sin(la) * Math.sin(la2));
    var lonOut = toDeg(lo2);
    lonOut = ((lonOut + 540) % 360) - 180;
    return [lonOut, toDeg(la2)];
  }

  // Height lost to the curve of the Earth at distance d, under refraction k.
  function curveDrop(d, k) {
    var kk = isNum(k) ? k : REFRACTION_K;
    return d * d / (2 * R_MEAN / (1 - kk));
  }

  // Tile level whose heightmap posts (65 a tile, two tiles across level 0) are
  // no further apart than the samples along a ray, between 10 and 15.
  function levelForSpacing(spacingM) {
    var s = isNum(spacingM) && spacingM > 0 ? spacingM : 100;
    var level = Math.ceil(Math.log(EQUATOR_M / (64 * s)) / Math.LN2 - 1);
    return clamp(level, 10, 15);
  }

  function cleanOptions(o) {
    o = o || {};
    var h = Number(o.heightM);
    var r = Number(o.radiusM);
    return {
      heightM: isFinite(h) ? clamp(h, 0, MAX_HEIGHT_M) : 2,
      radiusM: isFinite(r) ? clamp(r, MIN_RADIUS_M, MAX_RADIUS_M) : 5000
    };
  }

  // How many samples along each ray and where: about one every 10 m out to
  // 2 km, never more than 120 a ray (43,200 heights at 20 km). Beyond 2 km the
  // samples crowd in toward the observer (distance grows as (i / n) ^ 1.6), so
  // the ground that decides what is hidden, the near shoulder of a summit or
  // the lip of a cliff, is read at 10 to 20 m and the far ground at 150 to 270 m.
  // Each sample is read at the tile level that matches its own spacing.
  function rayPlan(radiusM) {
    var r = clamp(Number(radiusM) || 5000, MIN_RADIUS_M, MAX_RADIUS_M);
    var n = clamp(Math.round(r / Math.max(10, r / MAX_SAMPLES)), MIN_SAMPLES, MAX_SAMPLES);
    var power = r > DENSE_UNIFORM_M ? NEAR_POWER : 1;
    var dists = [];
    var levels = [];
    for (var i = 1; i <= n; i++) {
      var d = power === 1 ? r * i / n : r * Math.pow(i / n, power);
      dists.push(Math.round(d * 1000) / 1000);
      levels.push(levelForSpacing(d - (i > 1 ? dists[i - 2] : 0)));
    }
    var bearings = [];
    for (var k = 0; k * STEP_DEG < 360 - 1e-9; k++) bearings.push(k * STEP_DEG);
    return { radiusM: r, samples: n, dists: dists, levels: levels,
      nearSpacingM: dists[0], spacingM: dists[n - 1] - (n > 1 ? dists[n - 2] : 0),
      stepDeg: STEP_DEG, bearings: bearings, level: levels[n - 1] };
  }

  // Runs of visible samples along one ray as [inner, outer] distances. Sample i
  // stands for the ground from the sample before it out to itself; the first
  // one covers the ground under the observer. `dists` is each sample's
  // distance, or one number for evenly spaced samples.
  function visibleRuns(flags, dists) {
    function at(i) {
      if (i <= 0) return 0;
      var d = typeof dists === 'number' ? dists * i : dists[i - 1];
      return Math.round(d * 1000) / 1000;
    }
    var runs = [];
    var start = -1;
    for (var i = 0; i <= flags.length; i++) {
      var on = i < flags.length && flags[i];
      if (on && start < 0) start = i;
      if (!on && start >= 0) {
        runs.push([at(start), at(i)]);
        start = -1;
      }
    }
    return runs;
  }

  // Area of a wedge of the ring between r1 and r2, stepDeg wide, in m2.
  function wedgeArea(r1, r2, stepDeg) {
    return toRad(stepDeg) / 2 * (r2 * r2 - r1 * r1);
  }

  // The viewshed from heights already sampled: heights[0] is the observer's
  // ground, then plan.samples heights per ray in bearing order.
  function fromHeights(plan, heights, heightM, refractionK) {
    var hs = heights || [];
    var ground = isNum(hs[0]) ? hs[0] : 0;
    var eye = ground + (isNum(heightM) ? heightM : 2);
    var n = plan.samples;
    var visibleM2 = 0;
    var rays = plan.bearings.map(function (b, j) {
      var profile = [];
      for (var i = 1; i <= n; i++) {
        var d = plan.dists[i - 1];
        var h = hs[1 + j * n + (i - 1)];
        profile.push({ d: d, h: (isNum(h) ? h : 0) - curveDrop(d, refractionK) });
      }
      var flags = visibility(profile, eye);
      var runs = visibleRuns(flags, plan.dists);
      runs.forEach(function (r) { visibleM2 += wedgeArea(r[0], r[1], plan.stepDeg); });
      return { bearing: b, runs: runs, reach: visibleRange(profile, eye) };
    });
    var totalM2 = Math.PI * plan.radiusM * plan.radiusM;
    return { rays: rays, groundH: ground, eyeH: eye, visibleKm2: visibleM2 / 1e6,
      totalKm2: totalM2 / 1e6, fraction: totalM2 > 0 ? visibleM2 / totalM2 : 0 };
  }

  // One polygon ring [[lon, lat], ...] per visible run, closed.
  function runPolygons(lon, lat, res, stepDeg) {
    var half = (isNum(stepDeg) ? stepDeg : STEP_DEG) / 2;
    var out = [];
    res.rays.forEach(function (ray) {
      ray.runs.forEach(function (r) {
        var a = ray.bearing - half;
        var b = ray.bearing + half;
        var ring = [];
        if (r[0] <= 0) ring.push([lon, lat]);
        else ring.push(destination(lon, lat, a, r[0]));
        ring.push(destination(lon, lat, a, r[1]));
        ring.push(destination(lon, lat, ray.bearing, r[1]));
        ring.push(destination(lon, lat, b, r[1]));
        if (r[0] > 0) {
          ring.push(destination(lon, lat, b, r[0]));
          ring.push(destination(lon, lat, ray.bearing, r[0]));
        }
        ring.push(ring[0].slice());
        out.push(ring);
      });
    });
    return out;
  }

  function areaText(km2) {
    if (!isNum(km2)) return '--';
    if (km2 < 1) return (Math.round(km2 * 1e6 / 100) * 100).toLocaleString('en-US') + ' m2 (' + km2.toFixed(3) + ' km2)';
    return km2.toFixed(km2 < 10 ? 2 : 1) + ' km2';
  }

  function distText(m) {
    return m >= 1000 ? (Math.round(m / 100) / 10) + ' km' : Math.round(m) + ' m';
  }

  // ---------------------------------------------------------------- terrain

  // The terrain provider to sample, or null when the globe has none (the
  // smooth ellipsoid) or this Cesium has no sampler.
  function usableTerrain(viewer) {
    var C = global.Cesium;
    var tp = viewer && viewer.terrainProvider;
    if (!tp || !C) return null;
    if (typeof C.EllipsoidTerrainProvider === 'function' && tp instanceof C.EllipsoidTerrainProvider) return null;
    if (typeof C.sampleTerrainMostDetailed !== 'function' && typeof C.sampleTerrain !== 'function') return null;
    return tp;
  }

  // Heights at a fixed tile level matched to the sample spacing, falling back
  // to the most detailed walk for a provider with no tiles at that level, with
  // a timeout. Resolves to one height per cartographic (0 where none).
  function sampleHeights(provider, cartos, level, timeoutMs) {
    var C = global.Cesium;
    function strict(res) {
      var list = res || cartos;
      for (var i = 0; i < list.length; i++) {
        if (!list[i] || !isNum(list[i].height)) throw new Error('no height at level ' + level);
      }
      return list;
    }
    var first;
    try { first = Promise.resolve(C.sampleTerrain(provider, level, cartos)).then(strict); } catch (e) { first = Promise.reject(e); }
    var sampled = first.catch(function () { return C.sampleTerrainMostDetailed(provider, cartos); });
    var timer = null;
    var limit = isNum(timeoutMs) ? timeoutMs : TERRAIN_TIMEOUT_MS;
    var timeout = new Promise(function (resolve, reject) {
      timer = global.setTimeout(function () { reject(new Error('terrain timed out')); }, limit);
    });
    return Promise.race([sampled, timeout]).then(function (res) {
      global.clearTimeout(timer);
      return (res || cartos).map(function (c) { return c && isNum(c.height) ? c.height : 0; });
    }, function (err) { global.clearTimeout(timer); throw err; });
  }

  // Heights for a ray plan's points (cartos[0] the observer, then plan.samples
  // per ray): one fixed-level request per tile level, run together.
  function sampleByLevel(provider, cartos, plan) {
    var groups = {};
    cartos.forEach(function (c, idx) {
      var lvl = idx === 0 ? plan.levels[0] : plan.levels[(idx - 1) % plan.samples];
      (groups[lvl] = groups[lvl] || []).push(idx);
    });
    var out = new Array(cartos.length);
    return Promise.all(Object.keys(groups).map(function (lvl) {
      var idxs = groups[lvl];
      return sampleHeights(provider, idxs.map(function (i) { return cartos[i]; }), Number(lvl)).then(function (hs) {
        idxs.forEach(function (i, j) { out[i] = hs[j]; });
      });
    })).then(function () { return out; });
  }

  // Any 3D tileset shown on the globe.
  function tilesShown(viewer) {
    var C = global.Cesium;
    var prims = viewer && viewer.scene && viewer.scene.primitives;
    if (!prims || !C || typeof C.Cesium3DTileset !== 'function') return false;
    var n = typeof prims.length === 'number' ? prims.length : (prims.list || []).length;
    for (var i = 0; i < n; i++) {
      var p = typeof prims.get === 'function' ? prims.get(i) : prims.list[i];
      if (p && p instanceof C.Cesium3DTileset && p.show !== false) return true;
    }
    return false;
  }

  // ---------------------------------------------------------------- module

  function el(tag, cls, text) {
    var n = global.document.createElement(tag);
    if (cls) n.className = cls;
    if (text !== undefined && text !== null) n.textContent = String(text);
    return n;
  }

  function button(text, title) {
    var b = el('button', 'vs-btn', text);
    b.setAttribute('type', 'button');
    if (title) b.setAttribute('title', title);
    return b;
  }

  function injectStyle() {
    var doc = global.document;
    if (!doc || !doc.head || (doc.getElementById && doc.getElementById(STYLE_ID))) return;
    var s = doc.createElement('style');
    s.id = STYLE_ID;
    s.textContent = CSS;
    doc.head.appendChild(s);
  }

  function fmtLatLon(lat, lon) {
    return Math.abs(lat).toFixed(5) + (lat >= 0 ? ' N, ' : ' S, ') +
      Math.abs(lon).toFixed(5) + (lon >= 0 ? ' E' : ' W');
  }

  function createModule(ctx) {
    var C = global.Cesium;
    var viewer = ctx.viewer;
    var m = { ctx: ctx, enabled: true, opts: cleanOptions({}), seq: 0, last: null,
      observer: null, handler: null, useTiles: true };

    m.ds = new C.CustomDataSource('viewshed');
    try { viewer.dataSources.add(m.ds); } catch (e) { /* the panel still says what happened */ }

    function render() {
      try { if (viewer.scene && viewer.scene.requestRender) viewer.scene.requestRender(); } catch (e) { /* next frame */ }
    }
    function setStatus(msg) { if (m.statusEl) m.statusEl.textContent = msg || ''; }
    function setResult(msg) { if (m.resultEl) m.resultEl.textContent = msg || ''; }

    function rowsFor(lon, lat, opts, res, ground) {
      return [
        ['OBSERVER', fmtLatLon(lat, lon)],
        ['EYE HEIGHT', Math.round(opts.heightM * 10) / 10 + ' m above the ground'],
        ['RADIUS', distText(opts.radiusM)],
        ['VISIBLE', areaText(res.visibleKm2) + ' of ' + areaText(res.totalKm2) + ' (' +
          Math.round(res.fraction * 1000) / 10 + '%)'],
        ['GROUND', ground],
        ['METHOD', 'Rays every 1 deg, ' + rayPlan(opts.radiusM).samples +
          ' samples each; Earth curve and refraction included']
      ];
    }

    function clear() {
      m.seq++;
      try { m.ds.entities.removeAll(); } catch (e) { /* gone */ }
      m.last = null;
      setResult('');
      render();
    }

    function draw(lon, lat, opts, res, ground) {
      try { m.ds.entities.removeAll(); } catch (e) { /* gone */ }
      var rows = rowsFor(lon, lat, opts, res, ground);
      var fill = C.Color.fromCssColorString(FILL);
      var rim = C.Color.fromCssColorString(RIM);
      var rings = runPolygons(lon, lat, res, STEP_DEG);
      rings.forEach(function (ring) {
        var pos = ring.map(function (q) { return C.Cartesian3.fromDegrees(q[0], q[1]); });
        m.ds.entities.add({
          name: TYPE,
          polygon: { hierarchy: typeof C.PolygonHierarchy === 'function' ? new C.PolygonHierarchy(pos) : pos,
            material: fill },
          properties: { type: TYPE, detail_rows: rows }
        });
      });
      var rimPts = [];
      for (var b = 0; b <= 360; b += 2) {
        var q = destination(lon, lat, b, opts.radiusM);
        rimPts.push(C.Cartesian3.fromDegrees(q[0], q[1]));
      }
      m.ds.entities.add({
        name: TYPE + ' radius',
        polyline: { positions: rimPts, clampToGround: true, width: 1.5, material: rim },
        properties: { type: TYPE, detail_rows: rows }
      });
      m.ds.entities.add({
        name: OBSERVER_TYPE,
        position: C.Cartesian3.fromDegrees(lon, lat, res.groundH + opts.heightM),
        point: { pixelSize: 9, color: rim, outlineColor: C.Color.BLACK, outlineWidth: 1.5,
          disableDepthTestDistance: Number.POSITIVE_INFINITY },
        properties: { type: OBSERVER_TYPE, detail_rows: rows }
      });
      m.last = { lon: lon, lat: lat, opts: opts, res: res, ground: ground, polygons: rings.length };
      setResult('Visible: ' + areaText(res.visibleKm2) + ' of ' + areaText(res.totalKm2) + ' (' +
        Math.round(res.fraction * 1000) / 10 + '%) from ' + fmtLatLon(lat, lon) + '.');
      render();
      return m.last;
    }

    // The viewshed at (lon, lat): terrain first, then 3D tiles when shown.
    function run(lon, lat, options) {
      lon = Number(lon);
      lat = Number(lat);
      if (!isFinite(lon) || !isFinite(lat) || Math.abs(lat) > 90 || Math.abs(lon) > 180) {
        setStatus('That point has no usable position, so no viewshed.');
        return Promise.resolve(null);
      }
      var opts = cleanOptions(Object.assign({}, m.opts, options || {}));
      m.opts = opts;
      syncSliders();
      var plan = rayPlan(opts.radiusM);
      var seq = ++m.seq;
      m.observer = { lon: lon, lat: lat };
      var cartos = [C.Cartographic.fromDegrees(lon, lat)];
      plan.bearings.forEach(function (b) {
        for (var i = 1; i <= plan.samples; i++) {
          var q = destination(lon, lat, b, plan.dists[i - 1]);
          cartos.push(C.Cartographic.fromDegrees(q[0], q[1]));
        }
      });
      var provider = usableTerrain(viewer);
      var heightsP;
      var ground;
      if (!provider) {
        ground = 'No terrain on the globe: the ground is taken as the smooth Earth, so only its curve hides anything';
        heightsP = Promise.resolve(cartos.map(function () { return 0; }));
      } else {
        setStatus('Sampling ' + cartos.length.toLocaleString('en-US') + ' terrain heights...');
        heightsP = sampleByLevel(provider, cartos, plan).then(function (hs) {
          var lo = Math.min.apply(null, plan.levels);
          var hi = Math.max.apply(null, plan.levels);
          ground = 'Terrain heights at tile level' + (lo === hi ? ' ' + hi : 's ' + hi + ' to ' + lo) + ', ' +
            (plan.nearSpacingM === plan.spacingM ? 'about ' + distText(plan.spacingM) + ' apart' :
              distText(plan.nearSpacingM) + ' apart near the observer, ' + distText(plan.spacingM) + ' at the edge');
          return hs;
        }, function () {
          ground = 'Terrain did not answer: the ground is taken as the smooth Earth';
          return cartos.map(function () { return 0; });
        });
      }
      return heightsP.then(function (hs) {
        if (seq !== m.seq) return null;
        var res = fromHeights(plan, hs, opts.heightM);
        var drawn = draw(lon, lat, opts, res, ground);
        var scene = viewer.scene;
        var withTiles = m.useTiles && !onGoogle() && tilesShown(viewer) && scene && typeof scene.sampleHeightMostDetailed === 'function';
        if (!withTiles) {
          setStatus('Viewshed drawn: ' + ground + '.');
          return drawn;
        }
        if (opts.radiusM > TILES_MAX_RADIUS_M) {
          setStatus('Viewshed drawn on terrain only: 3D buildings are counted up to a 2 km radius.');
          return drawn;
        }
        setStatus('Terrain viewshed drawn; checking 3D buildings for ' +
          cartos.length.toLocaleString('en-US') + ' points...');
        var copies = cartos.map(function (c) { return C.Cartographic.fromRadians ? C.Cartographic.fromRadians(c.longitude, c.latitude, 0) : { longitude: c.longitude, latitude: c.latitude, height: 0 }; });
        var timer = null;
        var timeout = new Promise(function (resolve, reject) {
          timer = global.setTimeout(function () { reject(new Error('3D buildings did not answer within 60 s')); }, TILES_TIMEOUT_MS);
        });
        return Promise.race([Promise.resolve(scene.sampleHeightMostDetailed(copies)), timeout]).then(function (out) {
          global.clearTimeout(timer);
          if (seq !== m.seq) return null;
          if (onGoogle()) { setStatus('Viewshed drawn: ' + ground + '.'); return drawn; }
          var merged = hs.map(function (h, i) {
            var t = out && out[i] && isNum(out[i].height) ? out[i].height : null;
            return t !== null && t > h ? t : h;
          });
          var res2 = fromHeights(plan, merged, opts.heightM);
          var g2 = ground + ', raised to the 3D buildings where they stand';
          setStatus('Viewshed drawn with 3D buildings.');
          return draw(lon, lat, opts, res2, g2);
        }, function (err) {
          global.clearTimeout(timer);
          if (seq === m.seq) setStatus('Viewshed drawn on terrain only: ' + ((err && err.message) || '3D buildings did not answer') + '.');
          return drawn;
        });
      }).catch(function (err) {
        setStatus('The viewshed could not be drawn: ' + ((err && err.message) || 'unknown error') + '.');
        return null;
      });
    }

    // ---- picking a point on the globe

    function pickedLonLat(position) {
      var scene = viewer.scene;
      var cart = null;
      if (onGoogle()) return null;
      try {
        if (scene.pickPositionSupported && scene.pickPosition) cart = scene.pickPosition(position);
      } catch (e) { cart = null; }
      if (!cart) {
        try {
          var ray = viewer.camera.getPickRay(position);
          cart = scene.globe.pick(ray, scene);
        } catch (e) { cart = null; }
      }
      if (!cart) {
        try { cart = viewer.camera.pickEllipsoid(position, scene.globe.ellipsoid); } catch (e) { cart = null; }
      }
      if (!cart) return null;
      var c = C.Cartographic.fromCartesian(cart);
      return c ? { lon: toDeg(c.longitude), lat: toDeg(c.latitude) } : null;
    }

    function stopPicking() {
      if (m.handler) { try { m.handler.destroy(); } catch (e) { /* gone */ } }
      m.handler = null;
      if (m.pickBtn) m.pickBtn.setAttribute('aria-pressed', 'false');
    }

    function startPicking() {
      if (m.handler) { stopPicking(); setStatus('Picking cancelled.'); return false; }
      if (typeof C.ScreenSpaceEventHandler !== 'function' || !viewer.scene) {
        setStatus('This globe cannot take a click here; use the map centre instead.');
        return false;
      }
      m.handler = new C.ScreenSpaceEventHandler(viewer.scene.canvas);
      m.handler.setInputAction(function (ev) {
        var p = pickedLonLat(ev.position);
        stopPicking();
        if (!p) { setStatus('That click missed the ground. Try again.'); return; }
        run(p.lon, p.lat);
      }, C.ScreenSpaceEventType.LEFT_CLICK);
      if (m.pickBtn) m.pickBtn.setAttribute('aria-pressed', 'true');
      setStatus('Click the ground where the observer stands.');
      return true;
    }

    function centre() {
      try {
        var canvas = viewer.scene.canvas;
        var p = pickedLonLat(new C.Cartesian2(canvas.clientWidth / 2, canvas.clientHeight / 2));
        if (p) return p;
      } catch (e) { /* below */ }
      var c = viewer.camera && viewer.camera.positionCartographic;
      return c ? { lon: toDeg(c.longitude), lat: toDeg(c.latitude) } : null;
    }

    function runAtCentre() {
      var p = centre();
      if (!p) { setStatus('The map centre is off the Earth.'); return Promise.resolve(null); }
      return run(p.lon, p.lat);
    }

    function runAtMyLocation() {
      var loc = global.SDAMyLocation && global.SDAMyLocation.current ? global.SDAMyLocation.current() : null;
      if (!loc) { setStatus('No position yet: press My location (or connect a GPS) first.'); return Promise.resolve(null); }
      return run(loc.lon, loc.lat);
    }

    // ---- panel

    function slider(body, label, min, max, step, val, fmt, onChange) {
      var row = el('div', 'vs-row');
      row.appendChild(el('span', 'vs-lab', label));
      var input = el('input');
      input.type = 'range';
      input.min = String(min);
      input.max = String(max);
      input.step = String(step);
      input.value = String(val);
      input.setAttribute('aria-label', label);
      row.appendChild(input);
      var out = el('span', 'vs-val', fmt(val));
      row.appendChild(out);
      input.sdaOut = out;
      input.sdaFmt = fmt;
      input.addEventListener('input', function () {
        var v = Number(input.value);
        out.textContent = fmt(v);
        onChange(v);
      });
      body.appendChild(row);
      return input;
    }

    function syncSliders() {
      [[m.heightInput, m.opts.heightM], [m.radiusInput, m.opts.radiusM]].forEach(function (pair) {
        var input = pair[0];
        if (!input) return;
        input.value = String(pair[1]);
        if (input.sdaOut) input.sdaOut.textContent = input.sdaFmt(pair[1]);
      });
    }

    function rerunSoon() {
      if (!m.observer || !m.last) return;
      if (m.timer) global.clearTimeout(m.timer);
      m.timer = global.setTimeout(function () { m.timer = null; run(m.observer.lon, m.observer.lat); }, 400);
    }

    function buildPanel() {
      var root = el('div', 'panel collapsed viewshed');
      root.appendChild(el('h3', '', 'VIEWSHED'));
      var body = el('div', 'panel-body');
      root.appendChild(body);
      body.appendChild(el('div', 'vs-help',
        'What can be seen from a point: pick it on the globe, set the eye height and radius. ' +
        'Green is ground in view.'));
      m.heightInput = slider(body, 'EYE', 0, MAX_HEIGHT_M, 1, m.opts.heightM,
        function (v) { return Math.round(v) + ' m'; },
        function (v) { m.opts.heightM = v; rerunSoon(); });
      m.radiusInput = slider(body, 'RADIUS', MIN_RADIUS_M, MAX_RADIUS_M, 100, m.opts.radiusM,
        distText, function (v) { m.opts.radiusM = v; rerunSoon(); });
      var chkRow = el('label', 'vs-chk');
      var chk = el('input');
      chk.type = 'checkbox';
      chk.checked = true;
      chk.addEventListener('change', function () { m.useTiles = !!chk.checked; rerunSoon(); });
      chkRow.appendChild(chk);
      chkRow.appendChild(el('span', '', 'Count 3D buildings when shown (radius up to 2 km)'));
      body.appendChild(chkRow);
      var btns = el('div', 'vs-btns');
      m.pickBtn = button('PICK POINT', 'Click the globe where the observer stands');
      m.pickBtn.setAttribute('aria-pressed', 'false');
      m.pickBtn.addEventListener('click', startPicking);
      var ctr = button('MAP CENTRE', 'Viewshed from the point at the centre of the view');
      ctr.addEventListener('click', runAtCentre);
      var me = button('MY LOCATION', 'Viewshed from your own position (from My location)');
      me.addEventListener('click', runAtMyLocation);
      var clr = button('CLEAR', 'Take the viewshed off the globe');
      clr.addEventListener('click', function () { clear(); setStatus('Viewshed cleared.'); });
      [m.pickBtn, ctr, me, clr].forEach(function (b) { btns.appendChild(b); });
      body.appendChild(btns);
      m.resultEl = el('div', 'vs-result', '');
      body.appendChild(m.resultEl);
      m.statusEl = el('div', 'vs-status', '');
      body.appendChild(m.statusEl);
      body.appendChild(el('div', 'vs-credit', CREDIT));
      return root;
    }

    function setEnabled(on) {
      m.enabled = !!on;
      m.ds.show = m.enabled;
      if (!m.enabled) stopPicking();
      render();
    }

    m.root = buildPanel();
    m.run = run;
    m.clear = clear;
    m.startPicking = startPicking;
    m.runAtCentre = runAtCentre;
    m.setEnabled = setEnabled;
    m.setOptions = function (o) { m.opts = cleanOptions(Object.assign({}, m.opts, o || {})); return m.opts; };
    return m;
  }

  var current = null;

  function init(ctx) {
    try {
      if (!ctx || !ctx.viewer || !global.Cesium) return false;
      injectStyle();
      current = createModule(ctx);
      if (ctx.mount && typeof ctx.mount.appendChild === 'function') ctx.mount.appendChild(current.root);
      return true;
    } catch (err) {
      try { if (ctx && ctx.addIntelItem) ctx.addIntelItem('Viewshed did not start: ' + err.message); } catch (e) { /* quiet */ }
      return false;
    }
  }

  var core = {
    R_MEAN: R_MEAN,
    REFRACTION_K: REFRACTION_K,
    visibleRange: visibleRange,
    visibility: visibility,
    destination: destination,
    curveDrop: curveDrop,
    usableTerrain: usableTerrain,
    sampleHeights: sampleHeights
  };

  global.SDAViewshed = {
    init: init,
    setEnabled: function (on) { if (current) current.setEnabled(on); },
    run: function (lon, lat, opts) { return current ? current.run(lon, lat, opts) : Promise.resolve(null); },
    clear: function () { if (current) current.clear(); },
    last: function () { return current ? current.last : null; },
    setOptions: function (o) { return current ? current.setOptions(o) : cleanOptions(o); },
    startPicking: function () { return current ? current.startPicking() : false; },
    core: core,
    visibleRange: visibleRange,
    visibility: visibility,
    destination: destination,
    curveDrop: curveDrop,
    levelForSpacing: levelForSpacing,
    cleanOptions: cleanOptions,
    rayPlan: rayPlan,
    visibleRuns: visibleRuns,
    wedgeArea: wedgeArea,
    fromHeights: fromHeights,
    runPolygons: runPolygons,
    tilesShown: tilesShown,
    TYPE: TYPE
  };
})(typeof window !== 'undefined' ? window : this);
