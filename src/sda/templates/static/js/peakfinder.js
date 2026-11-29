// Peaks in view: the name of every summit you can see from a point, as
// PeakVisor PRO sells it, free and from any point on the globe.
//
// An observer (the view centre, a clicked point, the camera, or a call to
// SDAPeakFinder.fromPoint) is sent to GET /api/peaks/visible, which answers the
// catalog summits within range with distance, bearing and elevation angle
// (curvature and refraction k = 0.13 included). Nothing there is called visible
// yet: this module walks the globe's own terrain along the line of sight to
// every candidate (64 samples, denser near the observer), and names a summit
// only when its ray clears every sample by 0.1 deg or more. A summit behind a
// ridge is counted as hidden and never labelled. With no terrain on the globe
// the module turns the keyless terrain on (SDAMapTools.setTerrain, as
// terrainviz.js does); when that fails it says so and names nothing.
//
// The peaks in view are labelled twice:
//   - on the globe: an entity per summit (point and name) with properties.type
//     'Peak in view' and detail_rows, plus a 'Viewpoint' entity at the observer;
//   - on a horizon strip along the bottom of the screen: the skyline drawn from
//     the same terrain (one ray per degree), with each name over its summit.
//     The strip turns with the 3D camera (FOLLOW VIEW, on after STAND HERE), or
//     on a phone with the compass, through the orientation code in skyview.js.
// Optionally a photo can be dropped on: matching two named summits to their
// spots in the picture fixes its heading and field of view, and every peak in
// view is labelled on the photo. The photo never leaves the browser.
//
// Heights: the catalog gives metres above sea level, the terrain its own
// datum; the tens of metres between them are absorbed by taking the higher of
// the catalog height and the terrain at the summit as the target.
//
// Loaded by worldview.html and started from EXTENSIONS with mount 'ext-peakfinder'.
(function (global) {
  'use strict';

  var PANEL_TITLE = 'Peaks in View';
  var STYLE_ID = 'sdapeakfinder-style';
  var TYPE = 'Peak in view';
  var SAMPLES_PER_RAY = 64;
  var CLEAR_DEG = 0.1;
  var REFRACTION_K = 0.13;
  var R_MEAN = 6371008.8;
  var EYE_M = 2;
  var LIMIT = 300;
  var SKYLINE_STEP_DEG = 1;
  var SKYLINE_SAMPLES = 48;
  var TERRAIN_TIMEOUT_MS = 90000;
  var CAMERA_MAX_M = 15000;
  var RADII = [25, 50, 100, 200];
  var PROMS = [30, 100, 300, 1000];
  var FOVS = [60, 120, 180, 360];
  var LABEL_ROWS = 3;
  var LABEL_ROW_PX = 14;
  var FOLLOW_MS = 120;
  var STRIP_H = 150;
  var PEAK_COLOR = '#ffd166';
  var NOT_IMPORTED = 'The peak catalog is not imported on this server, so no peak can be ' +
    'named; run python -m sda.peaks import there first.';
  var STATIC_LINE = 'Naming the peaks in view needs the live server and its peak catalog.';
  var NO_TERRAIN = 'Terrain did not load, so no line of sight can be checked and no peak is ' +
    'named.';
  var TERRAIN_FAILED = 'The terrain did not answer for this area, so no line of sight can be ' +
    'checked and no peak is named.';
  var CREDIT = 'Summits: Kirmse and de Ferranti 2023 prominence list (Copernicus GLO-30), ' +
    'names from GeoNames (CC BY 4.0). Lines of sight on the globe terrain.';
  var CHECK_TEXT = SAMPLES_PER_RAY + ' terrain samples on the line of sight, clear by ' +
    CLEAR_DEG + ' deg or more; curvature and refraction k = ' + REFRACTION_K;
  var COMPASS = ['N', 'NNE', 'NE', 'ENE', 'E', 'ESE', 'SE', 'SSE', 'S', 'SSW', 'SW', 'WSW',
    'W', 'WNW', 'NW', 'NNW'];

  var CSS = [
    '.pkf-help { font-size: 9px; color: var(--hud-dim, #a5abb3); line-height: 1.4; margin-bottom: 5px; }',
    '.pkf-row { display: flex; flex-wrap: wrap; gap: 4px; margin: 4px 0; align-items: center; }',
    '.pkf-lab { font-size: 8px; color: var(--hud-dim, #a5abb3); letter-spacing: 1px; flex: 0 0 64px; }',
    '.pkf-status { font-size: 9px; min-height: 11px; margin-top: 4px; line-height: 1.4; }',
    '.pkf-list { max-height: 180px; overflow-y: auto; margin-top: 4px; }',
    '.pkf-item { display: flex; width: 100%; gap: 6px; background: none; border: none;',
    '  border-bottom: 1px solid rgba(138,180,248,0.08); color: var(--hud-color, #8ab4f8);',
    '  font: inherit; font-size: 9px; padding: 2px 0; cursor: pointer; text-align: left; }',
    '.pkf-item .pkf-name { flex: 1; min-width: 0; overflow: hidden; text-overflow: ellipsis;',
    '  white-space: nowrap; }',
    '.pkf-credit { font-size: 8px; color: var(--hud-dim, #a5abb3); margin-top: 5px; line-height: 1.4; }',
    '.pkf-strip { position: fixed; left: 260px; right: 320px; bottom: 68px; height: ' + STRIP_H + 'px;',
    '  background: rgba(0,0,0,0.78); border: 1px solid rgba(138,180,248,0.25); border-radius: 3px;',
    '  z-index: 40; display: none; font-family: Roboto, "Segoe UI", sans-serif;',
    '  color: var(--hud-color, #8ab4f8); backdrop-filter: blur(4px); overflow: hidden; }',
    '.pkf-strip.on { display: block; }',
    '@media (max-width: 900px) { .pkf-strip { left: 4px; right: 4px; bottom: 64px; } }',
    '.pkf-bar { display: flex; align-items: center; gap: 4px; height: 22px; padding: 0 6px;',
    '  border-bottom: 1px solid rgba(138,180,248,0.12); font-size: 9px; }',
    '.pkf-title { flex: 1; min-width: 0; overflow: hidden; text-overflow: ellipsis; white-space: nowrap;',
    '  letter-spacing: 1px; }',
    '.pkf-btn { background: none; border: 1px solid rgba(138,180,248,0.3); color: var(--hud-color, #8ab4f8);',
    '  font: inherit; font-size: 8px; padding: 1px 5px; cursor: pointer; border-radius: 2px; }',
    '.pkf-btn.on { background: rgba(138,180,248,0.2); }',
    '.pkf-stage { position: absolute; left: 0; right: 0; top: 22px; bottom: 0; }',
    '.pkf-sky { position: absolute; left: 0; top: 0; width: 100%; height: 100%; }',
    '.pkf-tick { position: absolute; bottom: 1px; font-size: 8px; color: var(--hud-dim, #a5abb3);',
    '  transform: translateX(-50%); pointer-events: none; }',
    '.pkf-lbl { position: absolute; transform: translateX(-50%); background: none; border: none;',
    '  color: #ffe6a8; font: inherit; font-size: 9px; padding: 0 2px; cursor: pointer;',
    '  white-space: nowrap; text-shadow: 0 0 3px #000, 0 0 2px #000; }',
    '.pkf-lbl:hover { color: #fff; }',
    '.pkf-lead { position: absolute; width: 1px; background: rgba(255,230,168,0.55); pointer-events: none; }',
    '.pkf-dot { position: absolute; width: 5px; height: 5px; margin: -2px 0 0 -2px; border-radius: 50%;',
    '  background: ' + PEAK_COLOR + '; pointer-events: none; }',
    '.pkf-photo { position: fixed; left: 260px; right: 320px; top: 60px; bottom: 226px; z-index: 41;',
    '  background: rgba(0,0,0,0.9); border: 1px solid rgba(138,180,248,0.3); border-radius: 3px;',
    '  display: none; flex-direction: column; color: var(--hud-color, #8ab4f8); font-size: 9px; }',
    '.pkf-photo.on { display: flex; }',
    '@media (max-width: 900px) { .pkf-photo { left: 4px; right: 4px; } }',
    '.pkf-photo-main { flex: 1; display: flex; min-height: 0; }',
    '.pkf-photo-pics { flex: 1; position: relative; overflow: hidden; display: flex;',
    '  align-items: center; justify-content: center; }',
    '.pkf-photo-frame { position: relative; display: inline-block; }',
    '.pkf-photo-frame img { display: block; max-width: 100%; max-height: 100%; cursor: crosshair; }',
    '.pkf-photo-list { flex: 0 0 150px; overflow-y: auto; border-left: 1px solid rgba(138,180,248,0.15); }',
    '.pkf-photo-note { padding: 3px 6px; min-height: 12px; }'
  ].join('\n');

  // ---------------------------------------------------------------- pure maths

  function isNum(x) { return typeof x === 'number' && isFinite(x); }
  function toRad(d) { return d * Math.PI / 180; }
  function toDeg(r) { return r * 180 / Math.PI; }
  function norm360(x) {
    var r = ((x % 360) + 360) % 360;
    return r >= 360 ? 0 : r;
  }
  function wrap180(x) { return ((((x + 180) % 360) + 360) % 360) - 180; }
  function rEff() { return R_MEAN / (1 - REFRACTION_K); }

  function compassPoint(b) { return COMPASS[Math.round(norm360(b) / 22.5) % 16]; }

  // Angle above the observer's level of ground height h at distance d (metres),
  // with the curve of an Earth of effective radius R / (1 - k).
  function angleTo(d, h, eyeH) {
    if (!(d > 0)) return 0;
    return toDeg(Math.atan2(h - d * d / (2 * rEff()) - eyeH, d));
  }

  // Where along a ray the samples fall, as fractions of its length: denser
  // near the observer, where a small rise hides the most sky.
  function rayFractions(n) {
    var out = [];
    for (var i = 1; i <= n; i++) {
      var t = i / (n + 1);
      out.push(0.5 * t + 0.5 * t * t);
    }
    return out;
  }

  /**
   * Line of sight from an eye eyeH above sea level to a target targetH high at
   * distance targetD (metres), over profile [{d, h}] of ground heights.
   * Samples on the target's own last stretch (the larger of 300 m and 1.5% of
   * the distance) belong to its flank and are not tested. The target is
   * visible when its angle clears the highest sample angle by CLEAR_DEG or more.
   */
  function lineOfSight(eyeH, targetD, targetH, profile) {
    var target = angleTo(targetD, targetH, eyeH);
    var flank = Math.max(300, 0.015 * targetD);
    var block = -Infinity;
    var blockD = null;
    var tested = 0;
    for (var i = 0; i < (profile || []).length; i++) {
      var s = profile[i] || {};
      if (!(s.d > 0) || s.d >= targetD - flank || !isNum(s.h)) continue;
      tested++;
      var a = angleTo(s.d, s.h, eyeH);
      if (a > block) { block = a; blockD = s.d; }
    }
    if (!tested) return { visible: false, targetDeg: target, clearanceDeg: null, blockD: null };
    var clearance = target - block;
    return { visible: clearance >= CLEAR_DEG, targetDeg: target, clearanceDeg: clearance,
      blockD: blockD };
  }

  // The skyline angle along one bearing: the highest sample angle.
  function skylineAngle(eyeH, profile) {
    var best = -Infinity;
    for (var i = 0; i < profile.length; i++) {
      var s = profile[i];
      if (s.d > 0 && isNum(s.h)) best = Math.max(best, angleTo(s.d, s.h, eyeH));
    }
    return isFinite(best) ? best : null;
  }

  // Strip x (pixels) of a bearing, for a strip `width` wide showing `fov`
  // degrees centred on `centre`; null when the bearing is outside the strip.
  function stripX(bearing, centre, fov, width) {
    var f = Math.max(1, Math.min(360, fov));
    var diff = wrap180(bearing - centre);
    if (f >= 360) {
      if (diff === 180) diff = -180;
    } else if (Math.abs(diff) > f / 2) {
      return null;
    }
    return width / 2 + diff * width / f;
  }

  function stripY(angle, lo, hi, top, bottom) {
    var span = Math.max(1e-6, hi - lo);
    return bottom - (angle - lo) / span * (bottom - top);
  }

  // Labels [{x, w}] placed greedily in their given order (most prominent first)
  // on the lowest of `rows` text rows where they do not overlap; returns the
  // row of each, or -1 for a label left out.
  function layoutLabels(items, rows, gap) {
    var taken = [];
    for (var r = 0; r < rows; r++) taken.push([]);
    var g = isNum(gap) ? gap : 4;
    return items.map(function (it) {
      var a = it.x - it.w / 2 - g;
      var b = it.x + it.w / 2 + g;
      for (var row = 0; row < rows; row++) {
        var free = taken[row].every(function (s) { return b <= s[0] || a >= s[1]; });
        if (free) { taken[row].push([a, b]); return row; }
      }
      return -1;
    });
  }

  /**
   * A photo's heading and field of view from two summits matched to it: each
   * pair is {bearing, angle} on the globe and {x, y} in photo pixels. The photo
   * is taken as a level pinhole camera with square pixels and its centre on the
   * optical axis, so a summit at bearing b sits at x = W/2 + f tan(b - c) and
   * y = horizon - f tan(angle) / cos(b - c). The heading c is the root of the
   * two x equations (scanned, then bisected); f and the horizon follow. Returns
   * {centre, fov, focalPx, horizonY, width} or null when the two do not fix a
   * view (same spot, same bearing, mirrored, or wider than 170 deg).
   */
  function fitPhoto(a, b, width) {
    if (!a || !b || !(width > 0)) return null;
    if (wrap180(b.bearing - a.bearing) < 0) { var t = a; a = b; b = t; }
    var db = wrap180(b.bearing - a.bearing);
    if (db < 0.5 || db >= 170 || b.x - a.x < 5) return null;
    var cx = width / 2;
    function tanOff(bearing, c) { return Math.tan(toRad(wrap180(bearing - c))); }
    function h(c) { return (a.x - cx) * tanOff(b.bearing, c) - (b.x - cx) * tanOff(a.bearing, c); }
    var lo = db - 85;
    var hi = 85;
    var step = 0.05;
    var root = null;
    var prev = h(a.bearing + lo);
    if (prev === 0) root = a.bearing + lo;
    for (var u = lo + step; root === null && u <= hi + 1e-9; u += step) {
      var cur = h(a.bearing + u);
      if (cur === 0) { root = a.bearing + u; break; }
      if ((prev < 0) !== (cur < 0)) {
        var l = a.bearing + u - step;
        var r = a.bearing + u;
        for (var k = 0; k < 60; k++) {
          var mid = (l + r) / 2;
          if ((h(l) < 0) === (h(mid) < 0)) l = mid; else r = mid;
        }
        var c = (l + r) / 2;
        var ref = Math.abs(a.x - cx) >= Math.abs(b.x - cx) ? a : b;
        var tf = tanOff(ref.bearing, c);
        var fTry = Math.abs(tf) > 1e-9 ? (ref.x - cx) / tf : NaN;
        if (fTry > 0 && isFinite(fTry)) root = c;
      }
      prev = cur;
    }
    if (root === null) return null;
    var refPt = Math.abs(a.x - cx) >= Math.abs(b.x - cx) ? a : b;
    var f = (refPt.x - cx) / tanOff(refPt.bearing, root);
    if (!(f > 0) || !isFinite(f)) return null;
    var fov = 2 * toDeg(Math.atan(cx / f));
    if (fov >= 170) return null;
    function horizonOf(q) {
      return q.y + f * Math.tan(toRad(q.angle)) / Math.cos(toRad(wrap180(q.bearing - root)));
    }
    return { centre: norm360(root), fov: fov, focalPx: f, horizonY: (horizonOf(a) + horizonOf(b)) / 2,
      width: width };
  }

  function photoXY(fit, bearing, angle) {
    var d = wrap180(bearing - fit.centre);
    if (Math.abs(d) >= 89) return null;
    var cd = Math.cos(toRad(d));
    return { x: fit.width / 2 + fit.focalPx * Math.tan(toRad(d)),
      y: fit.horizonY - fit.focalPx * Math.tan(toRad(angle)) / cd };
  }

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

  // Terrain tiles at a level matched to the range: about 100 m a height cell
  // over 100 km, without fetching the hundreds of deep tiles a most-detailed
  // walk would (see camview.js for the timings that set this pattern).
  function terrainLevel(radiusKm) {
    if (radiusKm >= 75) return 10;
    if (radiusKm >= 35) return 11;
    return 12;
  }

  function query(pairs) {
    var parts = [];
    pairs.forEach(function (p) {
      if (p[1] === '' || p[1] === null || p[1] === undefined) return;
      parts.push(encodeURIComponent(p[0]) + '=' + encodeURIComponent(String(p[1])));
    });
    return parts.length ? '?' + parts.join('&') : '';
  }

  function fmtInt(n) {
    var s = String(Math.round(n));
    return s.replace(/\B(?=(\d{3})+(?!\d))/g, ',');
  }
  function fmtElev(m) { return isNum(m) ? fmtInt(m) + ' m (' + fmtInt(m / 0.3048) + ' ft)' : ''; }
  function fmtKm(km) { return isNum(km) ? (km < 10 ? km.toFixed(1) : fmtInt(km)) + ' km' : ''; }
  function peakName(p) {
    var n = p && typeof p.name === 'string' ? p.name.trim() : '';
    return n || ('Unnamed summit, ' + fmtInt(p && isNum(p.elev_m) ? p.elev_m : 0) + ' m');
  }
  function fmtLatLon(lat, lon) {
    return Math.abs(lat).toFixed(4) + (lat >= 0 ? ' N, ' : ' S, ') +
      Math.abs(lon).toFixed(4) + (lon >= 0 ? ' E' : ' W');
  }

  function peakRows(p) {
    var where = [p.region, p.country].filter(Boolean).join(', ');
    return [
      ['ELEVATION', fmtElev(p.elev_m)],
      ['PROMINENCE', isNum(p.prom_m) ? fmtInt(p.prom_m) + ' m' : 'unknown'],
      ['DISTANCE', fmtKm(p.distance_km)],
      ['BEARING', norm360(p.bearing_deg).toFixed(1) + ' deg ' + compassPoint(p.bearing_deg)],
      ['ELEVATION ANGLE', (isNum(p.angleDeg) ? p.angleDeg : p.elev_angle_deg).toFixed(2) + ' deg'],
      ['CLEARS TERRAIN BY', isNum(p.clearanceDeg) ? p.clearanceDeg.toFixed(2) + ' deg' : ''],
      ['REGION', where],
      ['CHECK', CHECK_TEXT],
      ['SOURCE', 'Kirmse and de Ferranti 2023, GeoNames names']
    ];
  }

  // ---------------------------------------------------------------- DOM helpers

  function el(tag, className, text) {
    var node = global.document.createElement(tag);
    if (className) node.className = className;
    if (text !== null && text !== undefined) node.textContent = text;
    return node;
  }

  function button(className, text, title) {
    var node = el('button', className, text);
    node.setAttribute('type', 'button');
    if (title) node.setAttribute('title', title);
    return node;
  }

  function injectStyle() {
    var doc = global.document;
    if (!doc || !doc.head || (doc.getElementById && doc.getElementById(STYLE_ID))) return;
    var s = doc.createElement('style');
    s.id = STYLE_ID;
    s.textContent = CSS;
    doc.head.appendChild(s);
  }

  function errMsg(e) { return (e && e.message) ? e.message : String(e); }

  // ---------------------------------------------------------------- module

  function createModule(ctx) {
    var C = global.Cesium;
    var viewer = ctx.viewer;
    var api = ctx.api || '';
    var m = {
      ctx: ctx, seq: 0, radiusKm: 100, minProm: 100, observer: null, result: null,
      centre: 0, fov: 120, followView: false, followPhone: null, picking: null,
      photo: { url: null, pending: null, pairs: [], fit: null }, lastFollow: 0
    };

    m.ds = new C.CustomDataSource('peakfinder');
    try { viewer.dataSources.add(m.ds); } catch (e) { /* the strip still works */ }

    function render() {
      try { if (viewer.scene && viewer.scene.requestRender) viewer.scene.requestRender(); } catch (e) { /* next frame */ }
    }
    function setStatus(msg) { m.statusEl.textContent = msg || ''; }
    function note(msg) { try { if (ctx.addIntelItem) ctx.addIntelItem(msg); } catch (e) { /* quiet */ } }

    function getJson(path) {
      return global.fetch(api + path).then(function (r) {
        if (r.status === 503) {
          var err = new Error('not imported');
          err.notImported = true;
          throw err;
        }
        if (!r.ok) throw new Error('HTTP ' + r.status);
        return r.json();
      });
    }

    // -- terrain ---------------------------------------------------------

    function hasRealTerrain() {
      var tp = viewer.terrainProvider;
      if (!tp) return false;
      if (typeof C.EllipsoidTerrainProvider === 'function' && tp instanceof C.EllipsoidTerrainProvider) return false;
      return typeof C.sampleTerrain === 'function' || typeof C.sampleTerrainMostDetailed === 'function';
    }

    function ensureTerrain() {
      if (hasRealTerrain()) return Promise.resolve(true);
      var tools = global.SDAMapTools;
      if (!tools || typeof tools.setTerrain !== 'function') return Promise.resolve(false);
      var p;
      try { p = Promise.resolve(tools.setTerrain(true)); } catch (e) { p = Promise.reject(e); }
      return p.then(function () { return hasRealTerrain(); }, function () { return false; });
    }

    function sampleHeights(cartos, level) {
      var provider = viewer.terrainProvider;
      function strict(res) {
        var list = res || cartos;
        var good = 0;
        for (var i = 0; i < list.length; i++) if (list[i] && isNum(list[i].height)) good++;
        if (good < list.length * 0.9) throw new Error('no heights at level ' + level);
        return list;
      }
      function at(lv) {
        try { return Promise.resolve(C.sampleTerrain(provider, lv, cartos)).then(strict); } catch (e) { return Promise.reject(e); }
      }
      var sampled = typeof C.sampleTerrain === 'function'
        ? at(level).catch(function () { return at(Math.max(0, level - 2)); })
        : Promise.resolve(C.sampleTerrainMostDetailed(provider, cartos));
      var timer = null;
      var timeout = new Promise(function (resolve, reject) {
        timer = global.setTimeout(function () { reject(new Error('terrain timed out')); }, TERRAIN_TIMEOUT_MS);
      });
      return Promise.race([sampled, timeout]).then(function (res) {
        global.clearTimeout(timer);
        return (res || cartos).map(function (c) { return c && isNum(c.height) ? c.height : NaN; });
      }, function (err) { global.clearTimeout(timer); throw err; });
    }

    function carto(lon, lat) { return C.Cartographic.fromDegrees(lon, lat); }

    // -- the run ---------------------------------------------------------

    function run(obs) {
      var seq = ++m.seq;
      if (ctx.isStatic) { setStatus(STATIC_LINE); return Promise.resolve(false); }
      if (!obs || !isNum(obs.lat) || !isNum(obs.lon)) {
        setStatus('That point is off the globe.');
        return Promise.resolve(false);
      }
      clearDrawn();
      setStatus('Checking the terrain...');
      var radiusM = m.radiusKm * 1000;
      var level = terrainLevel(m.radiusKm);
      var observer = { lat: obs.lat, lon: obs.lon, name: obs.name || '', eyeM: null,
        groundM: null, fixedEye: isNum(obs.elev_m) };
      return ensureTerrain().then(function (ok) {
        if (seq !== m.seq) return false;
        if (!ok) { setStatus(NO_TERRAIN); return false; }
        var ground = isNum(obs.elev_m) ? Promise.resolve([obs.elev_m])
          : sampleHeights([carto(obs.lon, obs.lat)], Math.min(14, level + 3)).catch(function () {
            var err = new Error('no terrain');
            err.terrain = true;
            throw err;
          });
        return ground.then(function (hs) {
          if (seq !== m.seq) return false;
          var g = isNum(hs[0]) ? hs[0] : 0;
          observer.groundM = isNum(obs.elev_m) ? null : g;
          observer.eyeM = isNum(obs.elev_m) ? obs.elev_m : g + EYE_M;
          setStatus('Finding the summits within ' + m.radiusKm + ' km...');
          return getJson('/api/peaks/visible' + query([
            ['lat', obs.lat.toFixed(5)], ['lon', obs.lon.toFixed(5)],
            ['elev_m', Math.max(-500, Math.min(12000, observer.eyeM)).toFixed(1)],
            ['radius_km', m.radiusKm], ['min_prom_m', m.minProm], ['limit', LIMIT]
          ]));
        }).then(function (data) {
          if (seq !== m.seq || !data) return false;
          var cands = (data.candidates || []).filter(function (p) {
            return p && isNum(p.distance_km) && isNum(p.bearing_deg) && isNum(p.elev_m);
          });
          setStatus('Walking the terrain to ' + cands.length + ' summits...');
          var cartos = [];
          var fr = rayFractions(SAMPLES_PER_RAY);
          cands.forEach(function (p) {
            var D = p.distance_km * 1000;
            fr.forEach(function (f) {
              var q = destination(obs.lon, obs.lat, p.bearing_deg, D * f);
              cartos.push(carto(q[0], q[1]));
            });
            cartos.push(carto(p.lon, p.lat));
          });
          var skyFr = [];
          for (var i = 1; i <= SKYLINE_SAMPLES; i++) {
            var t = i / SKYLINE_SAMPLES;
            skyFr.push(t * t);
          }
          var bearings = [];
          for (var b = 0; b < 360; b += SKYLINE_STEP_DEG) bearings.push(b);
          bearings.forEach(function (bb) {
            skyFr.forEach(function (f) {
              var q = destination(obs.lon, obs.lat, bb, radiusM * f);
              cartos.push(carto(q[0], q[1]));
            });
          });
          return sampleHeights(cartos, level).then(function (hs) {
            if (seq !== m.seq) return false;
            var k = 0;
            var shown = [];
            var hidden = 0;
            var eye = observer.eyeM;
            cands.forEach(function (p) {
              var D = p.distance_km * 1000;
              var profile = fr.map(function (f) { return { d: D * f, h: hs[k++] }; });
              var top = hs[k++];
              var targetH = isNum(top) ? Math.max(p.elev_m, top) : p.elev_m;
              var los = lineOfSight(eye, D, targetH, profile);
              if (los.visible) {
                var q = {};
                Object.keys(p).forEach(function (key) { q[key] = p[key]; });
                q.angleDeg = los.targetDeg;
                q.clearanceDeg = los.clearanceDeg;
                shown.push(q);
              } else {
                hidden++;
              }
            });
            var skyline = bearings.map(function (bb) {
              var profile = skyFr.map(function (f) { return { d: radiusM * f, h: hs[k++] }; });
              return { bearing: bb, angle: skylineAngle(eye, profile) };
            });
            m.observer = observer;
            m.result = { peaks: shown, hidden: hidden, total: data.total || cands.length,
              capped: !!data.capped, candidates: cands.length, skyline: skyline };
            draw();
            var msg = shown.length + ' of ' + cands.length + ' summits within ' + m.radiusKm +
              ' km are in view from here; ' + hidden + ' are hidden behind terrain.';
            if (data.capped) msg += ' The ' + cands.length + ' most prominent of ' +
              fmtInt(data.total) + ' were checked; raise the prominence filter for others.';
            setStatus(msg);
            note('Peaks in view: ' + shown.length + ' named from ' + fmtLatLon(obs.lat, obs.lon));
            return true;
          }, function () {
            if (seq === m.seq) setStatus(TERRAIN_FAILED);
            return false;
          });
        });
      }).catch(function (err) {
        if (seq !== m.seq) return false;
        if (err && err.terrain) setStatus(TERRAIN_FAILED);
        else setStatus(err && err.notImported ? NOT_IMPORTED : 'Peaks did not load: ' + errMsg(err) + '.');
        return false;
      });
    }

    // -- drawing on the globe -------------------------------------------

    function clearDrawn() {
      m.ds.entities.removeAll();
      m.result = null;
      m.list.replaceChildren();
      drawStrip();
      render();
    }

    function enumOr(group, key) {
      return C[group] && C[group][key] !== undefined ? C[group][key] : undefined;
    }

    function viewpointRows() {
      var o = m.observer;
      var r = m.result;
      return [
        ['POSITION', fmtLatLon(o.lat, o.lon)],
        ['EYE', fmtInt(o.eyeM) + ' m above sea level' + (o.fixedEye ? '' : ' (ground + ' + EYE_M + ' m)')],
        ['RANGE', m.radiusKm + ' km, prominence ' + m.minProm + ' m or more'],
        ['IN VIEW', String(r.peaks.length)],
        ['HIDDEN', r.hidden + ' behind terrain'],
        ['CHECK', CHECK_TEXT]
      ];
    }

    function draw() {
      var r = m.result;
      var o = m.observer;
      m.ds.entities.removeAll();
      var font = '11px Roboto, "Segoe UI", sans-serif';
      m.ds.entities.add({
        name: 'Viewpoint' + (o.name ? ': ' + o.name : ''),
        position: C.Cartesian3.fromDegrees(o.lon, o.lat, o.eyeM),
        point: { pixelSize: 9, color: C.Color.fromCssColorString('#4dd0e1'),
          outlineColor: C.Color.BLACK, outlineWidth: 2,
          disableDepthTestDistance: Number.POSITIVE_INFINITY },
        properties: { type: 'Viewpoint', detail_rows: viewpointRows() }
      });
      r.peaks.forEach(function (p) {
        var label = peakName(p) + ' ' + fmtInt(p.elev_m) + ' m';
        m.ds.entities.add({
          id: 'pkf-' + p.id,
          name: peakName(p),
          position: C.Cartesian3.fromDegrees(p.lon, p.lat, p.elev_m + 20),
          point: { pixelSize: 6, color: C.Color.fromCssColorString(PEAK_COLOR),
            outlineColor: C.Color.BLACK, outlineWidth: 1,
            disableDepthTestDistance: Number.POSITIVE_INFINITY },
          label: { text: label, font: font, fillColor: C.Color.fromCssColorString('#ffe6a8'),
            outlineColor: C.Color.BLACK, outlineWidth: 3,
            style: enumOr('LabelStyle', 'FILL_AND_OUTLINE'),
            verticalOrigin: enumOr('VerticalOrigin', 'BOTTOM'),
            pixelOffset: new C.Cartesian2(0, -8),
            disableDepthTestDistance: Number.POSITIVE_INFINITY },
          properties: { type: TYPE, detail_rows: peakRows(p) }
        });
      });
      fillList();
      if (!m.followView && !m.followPhone) {
        // Face the most prominent peak in view the first time round.
        if (r.peaks.length) m.centre = norm360(r.peaks[0].bearing_deg);
      }
      showStrip(true);
      drawStrip();
      drawPhotoLabels();
      render();
    }

    function openCard(p) {
      try {
        if (ctx.showInfoCard) ctx.showInfoCard({ name: peakName(p), type: TYPE, rows: peakRows(p) });
      } catch (e) { /* the label still shows */ }
    }

    function fillList() {
      m.list.replaceChildren();
      var r = m.result;
      if (!r) return;
      r.peaks.slice().sort(function (a, b) { return a.bearing_deg - b.bearing_deg; })
        .forEach(function (p) {
          var b = button('pkf-item');
          b.appendChild(el('span', null, compassPoint(p.bearing_deg)));
          b.appendChild(el('span', 'pkf-name', peakName(p)));
          b.appendChild(el('span', null, fmtInt(p.elev_m) + ' m'));
          b.appendChild(el('span', null, fmtKm(p.distance_km)));
          b.setAttribute('title', 'Turn the strip to ' + peakName(p) + ' and show its card');
          b.addEventListener('click', function () {
            m.centre = norm360(p.bearing_deg);
            drawStrip();
            openCard(p);
          });
          m.list.appendChild(b);
        });
    }

    // -- the horizon strip ----------------------------------------------

    function stripWidth() {
      var w = 0;
      try { w = m.stage.getBoundingClientRect().width; } catch (e) { w = 0; }
      return w > 0 ? w : 800;
    }
    function stripHeight() {
      var h = 0;
      try { h = m.stage.getBoundingClientRect().height; } catch (e) { h = 0; }
      return h > 40 ? h : STRIP_H - 22;
    }

    function showStrip(on) {
      if (on) m.strip.classList.add('on'); else m.strip.classList.remove('on');
    }

    function drawStrip() {
      if (!m.strip) return;
      m.labels.replaceChildren();
      m.ticks.replaceChildren();
      m.fovBtn.textContent = 'FOV ' + Math.round(m.fov);
      var r = m.result;
      var o = m.observer;
      m.title.textContent = r && o
        ? 'VIEW FROM ' + (o.name ? o.name.toUpperCase() + ', ' : '') + fmtLatLon(o.lat, o.lon) +
          ' | ' + r.peaks.length + ' IN VIEW | FACING ' + Math.round(m.centre) + ' ' + compassPoint(m.centre)
        : 'PEAKS IN VIEW';
      var w = stripWidth();
      var h = stripHeight();
      for (var b = 0; b < 360; b += 10) {
        var x = stripX(b, m.centre, m.fov, w);
        if (x === null || x < 8 || x > w - 8) continue;
        var major = b % 45 === 0;
        if (!major && m.fov > 180 && b % 30 !== 0) continue;
        var t = el('div', 'pkf-tick', major ? compassPoint(b) : String(b));
        t.style.left = x.toFixed(1) + 'px';
        m.ticks.appendChild(t);
      }
      if (!r) { paintSky(null, w, h, 0, 1); return; }
      // The vertical scale: the skyline and the summits in the strip, padded.
      var lo = Infinity;
      var hi = -Infinity;
      r.skyline.forEach(function (s) {
        if (s.angle === null || stripX(s.bearing, m.centre, m.fov, w) === null) return;
        lo = Math.min(lo, s.angle); hi = Math.max(hi, s.angle);
      });
      var inStrip = r.peaks.filter(function (p) {
        return stripX(p.bearing_deg, m.centre, m.fov, w) !== null;
      });
      inStrip.forEach(function (p) { lo = Math.min(lo, p.angleDeg); hi = Math.max(hi, p.angleDeg); });
      if (!isFinite(lo)) { lo = -1; hi = 1; }
      if (hi - lo < 2) { var mid = (hi + lo) / 2; lo = mid - 1; hi = mid + 1; }
      lo -= (hi - lo) * 0.15;
      var topY = LABEL_ROWS * LABEL_ROW_PX + 10;
      var botY = h - 14;
      paintSky(r.skyline, w, h, lo, hi, topY, botY);
      var ranked = inStrip.slice().sort(function (a, b) {
        return (isNum(b.prom_m) ? b.prom_m : 0) - (isNum(a.prom_m) ? a.prom_m : 0);
      });
      var items = ranked.map(function (p) {
        return { x: stripX(p.bearing_deg, m.centre, m.fov, w), w: peakName(p).length * 6 + 8 };
      });
      var rows = layoutLabels(items, LABEL_ROWS, 4);
      ranked.forEach(function (p, i) {
        if (rows[i] < 0) return;
        var x = items[i].x;
        var y = stripY(p.angleDeg, lo, hi, topY, botY);
        var ty = (LABEL_ROWS - 1 - rows[i]) * LABEL_ROW_PX + 2;
        var lead = el('div', 'pkf-lead');
        lead.style.left = x.toFixed(1) + 'px';
        lead.style.top = (ty + LABEL_ROW_PX - 1) + 'px';
        lead.style.height = Math.max(0, y - ty - LABEL_ROW_PX + 1).toFixed(1) + 'px';
        var dot = el('div', 'pkf-dot');
        dot.style.left = x.toFixed(1) + 'px';
        dot.style.top = y.toFixed(1) + 'px';
        var lbl = button('pkf-lbl', peakName(p));
        lbl.style.left = x.toFixed(1) + 'px';
        lbl.style.top = ty + 'px';
        lbl.setAttribute('title', peakName(p) + ', ' + fmtElev(p.elev_m) + ', ' + fmtKm(p.distance_km) +
          ' at ' + Math.round(p.bearing_deg) + ' deg');
        lbl.setAttribute('data-peak', String(p.id));
        lbl.addEventListener('click', function () { openCard(p); });
        m.labels.appendChild(lead);
        m.labels.appendChild(dot);
        m.labels.appendChild(lbl);
      });
    }

    function paintSky(skyline, w, h, lo, hi, topY, botY) {
      var cv = m.canvas;
      if (!cv || typeof cv.getContext !== 'function') return;
      var g;
      try { g = cv.getContext('2d'); } catch (e) { g = null; }
      if (!g) return;
      var dpr = global.devicePixelRatio || 1;
      cv.width = Math.round(w * dpr);
      cv.height = Math.round(h * dpr);
      g.setTransform(dpr, 0, 0, dpr, 0, 0);
      g.clearRect(0, 0, w, h);
      var sky = g.createLinearGradient(0, 0, 0, h);
      sky.addColorStop(0, 'rgba(20,40,70,0.55)');
      sky.addColorStop(1, 'rgba(60,70,90,0.35)');
      g.fillStyle = sky;
      g.fillRect(0, 0, w, h);
      if (!skyline) return;
      // One point per pixel column, from the nearest skyline bearing either side.
      var n = skyline.length;
      var step = 360 / n;
      g.beginPath();
      g.moveTo(0, h);
      for (var px = 0; px <= w; px += 2) {
        var bearing = norm360(m.centre + (px - w / 2) * Math.min(360, m.fov) / w);
        var i0 = Math.floor(bearing / step) % n;
        var i1 = (i0 + 1) % n;
        var f = (bearing - i0 * step) / step;
        var a0 = skyline[i0].angle;
        var a1 = skyline[i1].angle;
        var a = a0 === null ? a1 : a1 === null ? a0 : a0 + (a1 - a0) * f;
        g.lineTo(px, a === null ? h : stripY(a, lo, hi, topY, botY));
      }
      g.lineTo(w, h);
      g.closePath();
      var land = g.createLinearGradient(0, topY, 0, h);
      land.addColorStop(0, 'rgba(120,110,90,0.95)');
      land.addColorStop(1, 'rgba(40,36,30,0.95)');
      g.fillStyle = land;
      g.fill();
      g.strokeStyle = 'rgba(255,230,168,0.8)';
      g.lineWidth = 1;
      g.stroke();
    }

    function turn(deg) {
      m.centre = norm360(m.centre + deg);
      drawStrip();
    }

    // The strip follows the 3D camera's heading and its horizontal field of view.
    function followCamera() {
      if (!m.followView) return;
      var now = Date.now();
      if (now - m.lastFollow < FOLLOW_MS) return;
      m.lastFollow = now;
      var cam = viewer.camera;
      if (!cam || !isNum(cam.heading)) return;
      var heading = norm360(toDeg(cam.heading));
      var fov = m.fov;
      try {
        var fr = cam.frustum;
        if (fr && isNum(fr.fov)) {
          var aspect = isNum(fr.aspectRatio) ? fr.aspectRatio : 1;
          fov = toDeg(aspect >= 1 ? fr.fov : 2 * Math.atan(Math.tan(fr.fov / 2) * aspect));
        }
      } catch (e) { /* keep the strip's own */ }
      if (Math.abs(wrap180(heading - m.centre)) < 0.2 && Math.abs(fov - m.fov) < 0.2) return;
      m.centre = heading;
      m.fov = Math.max(10, Math.min(360, fov));
      drawStrip();
    }

    function setFollowView(on) {
      m.followView = !!on;
      if (on) stopPhone();
      m.followBtn.classList.toggle('on', m.followView);
      m.lastFollow = 0;
      if (on) followCamera();
    }

    // -- following the phone (orientation code from skyview.js) ----------

    function stopPhone() {
      var f = m.followPhone;
      if (f && f.type) {
        try { global.removeEventListener(f.type, f.fn); } catch (e) { /* gone */ }
      }
      m.followPhone = null;
      if (m.phoneBtn) m.phoneBtn.classList.remove('on');
    }

    function startPhone() {
      var S = global.SDASkyView;
      if (!S || typeof S.lookFromOrientation !== 'function') {
        setStatus('The compass needs the sky view module, which is not on this page.');
        return Promise.resolve(false);
      }
      function attach() {
        setFollowView(false);
        var f = { look: null };
        f.type = ('ondeviceorientationabsolute' in global) ? 'deviceorientationabsolute' : 'deviceorientation';
        f.fn = function (ev) {
          var alpha = S.orientationAlpha(ev);
          if (alpha === null || !isNum(ev.beta) || !isNum(ev.gamma)) return;
          var look = S.lookFromOrientation(alpha, ev.beta, ev.gamma);
          if (look.az === null) return;
          f.look = f.look ? S.smoothLook(f.look, look, 0.25) : look;
          m.centre = norm360(f.look.az);
          drawStrip();
        };
        global.addEventListener(f.type, f.fn);
        m.followPhone = f;
        m.phoneBtn.classList.add('on');
        setStatus('The strip turns with the phone: point it at the mountains.');
        return true;
      }
      var DOE = global.DeviceOrientationEvent;
      if (DOE && typeof DOE.requestPermission === 'function') {
        var asked;
        try { asked = Promise.resolve(DOE.requestPermission()); } catch (e) { asked = Promise.reject(e); }
        return asked.then(function (state) {
          if (state === 'granted') return attach();
          setStatus(S.FOLLOW_REFUSED || 'The compass was not allowed.');
          return false;
        }, function () {
          setStatus(S.FOLLOW_REFUSED || 'The compass was not allowed.');
          return false;
        });
      }
      return Promise.resolve(attach());
    }

    // -- standing at the viewpoint ----------------------------------------

    function standHere() {
      var o = m.observer;
      if (!o) { setStatus('Choose a viewpoint first.'); return; }
      try {
        viewer.camera.flyTo({
          destination: C.Cartesian3.fromDegrees(o.lon, o.lat, o.eyeM + 30),
          orientation: { heading: toRad(m.centre), pitch: toRad(1), roll: 0 },
          duration: 2,
          complete: function () { setFollowView(true); }
        });
      } catch (e) {
        setStatus('The camera could not move there: ' + errMsg(e) + '.');
      }
    }

    // -- the photo --------------------------------------------------------

    function photoNote(msg) { m.photoNote.textContent = msg || ''; }

    function photoScale() {
      var img = m.photoImg;
      var nat = img.naturalWidth || 0;
      var shown = 0;
      try { shown = img.getBoundingClientRect().width; } catch (e) { shown = 0; }
      return nat > 0 && shown > 0 ? shown / nat : 1;
    }

    function drawPhotoLabels() {
      if (!m.photoLayer) return;
      m.photoLayer.replaceChildren();
      var fit = m.photo.fit;
      var r = m.result;
      if (!fit || !r) return;
      var s = photoScale();
      var natH = m.photoImg.naturalHeight || 0;
      r.peaks.forEach(function (p) {
        var at = photoXY(fit, p.bearing_deg, p.angleDeg);
        if (!at || at.x < 0 || at.x > fit.width || at.y < 0 || (natH && at.y > natH)) return;
        var dot = el('div', 'pkf-dot');
        dot.style.left = (at.x * s).toFixed(1) + 'px';
        dot.style.top = (at.y * s).toFixed(1) + 'px';
        var lbl = button('pkf-lbl', peakName(p));
        lbl.style.left = (at.x * s).toFixed(1) + 'px';
        lbl.style.top = Math.max(0, at.y * s - 18).toFixed(1) + 'px';
        lbl.addEventListener('click', function (ev) {
          try { ev.stopPropagation(); } catch (e) { /* fine */ }
          openCard(p);
        });
        m.photoLayer.appendChild(dot);
        m.photoLayer.appendChild(lbl);
      });
    }

    function photoList() {
      m.photoListEl.replaceChildren();
      var r = m.result;
      if (!r) return;
      r.peaks.slice().sort(function (a, b) { return a.bearing_deg - b.bearing_deg; })
        .forEach(function (p) {
          var b = button('pkf-item');
          b.appendChild(el('span', 'pkf-name', peakName(p)));
          b.appendChild(el('span', null, compassPoint(p.bearing_deg)));
          b.addEventListener('click', function () {
            m.photo.pending = p;
            photoNote('Now click the summit of ' + peakName(p) + ' in the photo.');
          });
          m.photoListEl.appendChild(b);
        });
    }

    function onPhotoClick(ev) {
      var p = m.photo.pending;
      if (!p) { photoNote('Pick a summit from the list first, then click it in the photo.'); return; }
      var s = photoScale();
      var x = (isNum(ev.offsetX) ? ev.offsetX : 0) / s;
      var y = (isNum(ev.offsetY) ? ev.offsetY : 0) / s;
      m.photo.pairs = m.photo.pairs.filter(function (q) { return q.id !== p.id; });
      m.photo.pairs.push({ id: p.id, bearing: p.bearing_deg, angle: p.angleDeg, x: x, y: y });
      if (m.photo.pairs.length > 2) m.photo.pairs.shift();
      m.photo.pending = null;
      if (m.photo.pairs.length < 2) {
        photoNote(peakName(p) + ' placed. Now pick a second summit, well to one side of it.');
        return;
      }
      var a = m.photo.pairs[0].x <= m.photo.pairs[1].x ? m.photo.pairs[0] : m.photo.pairs[1];
      var b = a === m.photo.pairs[0] ? m.photo.pairs[1] : m.photo.pairs[0];
      var fit = fitPhoto(a, b, m.photoImg.naturalWidth || 1000);
      m.photo.fit = fit;
      if (!fit) {
        photoNote('Those two do not fix a view: pick two summits far apart, left one on the left.');
      } else {
        photoNote('Photo faces ' + Math.round(fit.centre) + ' deg ' + compassPoint(fit.centre) +
          ' with a ' + fit.fov.toFixed(0) + ' deg field of view. Every peak in view is labelled.');
      }
      drawPhotoLabels();
    }

    function loadPhoto(file) {
      if (!file) return;
      if (!m.result) { setStatus('Choose a viewpoint first, then add the photo taken there.'); return; }
      try {
        if (m.photo.url && global.URL && global.URL.revokeObjectURL) global.URL.revokeObjectURL(m.photo.url);
        m.photo.url = global.URL.createObjectURL(file);
      } catch (e) {
        setStatus('This browser could not open the photo.');
        return;
      }
      m.photo.pairs = [];
      m.photo.fit = null;
      m.photo.pending = null;
      m.photoImg.setAttribute('src', m.photo.url);
      m.photoBox.classList.add('on');
      photoList();
      photoNote('Pick a summit from the list, then click it in the photo; do it for two summits. ' +
        'The photo stays in this browser.');
      drawPhotoLabels();
    }

    function closePhoto() {
      m.photoBox.classList.remove('on');
      m.photoLayer.replaceChildren();
    }

    // -- picking a viewpoint ----------------------------------------------

    function pickAt(pos) {
      try {
        var scene = viewer.scene;
        var cart = null;
        if (scene.globe && typeof scene.globe.pick === 'function' && viewer.camera.getPickRay) {
          var ray = viewer.camera.getPickRay(pos);
          if (ray) cart = scene.globe.pick(ray, scene);
        }
        if (!cart && viewer.camera.pickEllipsoid) {
          cart = viewer.camera.pickEllipsoid(pos, scene.globe && scene.globe.ellipsoid);
        }
        if (!cart) return null;
        var c = C.Cartographic.fromCartesian(cart);
        return { lat: toDeg(c.latitude), lon: toDeg(c.longitude) };
      } catch (e) {
        return null;
      }
    }

    function fromCentre() {
      var canvas = viewer.scene && viewer.scene.canvas;
      var w = canvas ? (canvas.clientWidth || canvas.width) : 0;
      var h = canvas ? (canvas.clientHeight || canvas.height) : 0;
      var at = C.Cartesian2 ? pickAt(new C.Cartesian2(w / 2, h / 2)) : null;
      if (!at) { setStatus('The centre of the view is off the globe.'); return Promise.resolve(false); }
      return run(at);
    }

    function fromCamera() {
      var c = viewer.camera && viewer.camera.positionCartographic;
      if (!c) { setStatus('The camera has no position yet.'); return Promise.resolve(false); }
      var lat = toDeg(c.latitude);
      var lon = toDeg(c.longitude);
      var ground = null;
      try {
        var gh = viewer.scene.globe.getHeight(C.Cartographic.fromDegrees(lon, lat));
        if (isNum(gh)) ground = gh;
      } catch (e) { ground = null; }
      var above = c.height - (ground === null ? 0 : ground);
      if (above > CAMERA_MAX_M) {
        setStatus('The camera is ' + fmtInt(above / 1000) + ' km up; fly below ' +
          (CAMERA_MAX_M / 1000) + ' km, or use VIEW CENTRE.');
        return Promise.resolve(false);
      }
      var eye = ground === null ? Math.max(c.height, EYE_M) : Math.max(c.height, ground + EYE_M);
      return run({ lat: lat, lon: lon, elev_m: eye, name: 'the camera' });
    }

    function stopPicking() {
      if (m.picking) {
        try { m.picking.destroy(); } catch (e) { /* gone */ }
        m.picking = null;
      }
      m.pickBtn.classList.remove('on');
    }

    function startPicking() {
      if (m.picking) { stopPicking(); setStatus(''); return; }
      if (!C.ScreenSpaceEventHandler || !viewer.scene) {
        setStatus('This page cannot take a click on the globe; use VIEW CENTRE.');
        return;
      }
      m.picking = new C.ScreenSpaceEventHandler(viewer.scene.canvas);
      m.pickBtn.classList.add('on');
      setStatus('Click the globe where you stand.');
      m.picking.setInputAction(function (ev) {
        var at = pickAt(ev && ev.position);
        stopPicking();
        if (!at) { setStatus('That point is off the globe.'); return; }
        run(at);
      }, C.ScreenSpaceEventType.LEFT_CLICK);
    }

    // -- panel and strip --------------------------------------------------

    function choiceRow(label, values, unit, get, set) {
      var row = el('div', 'pkf-row');
      row.appendChild(el('span', 'pkf-lab', label));
      var btns = values.map(function (v) {
        var b = button('mode-btn' + (v === get() ? ' active' : ''), v + ' ' + unit);
        b.addEventListener('click', function () {
          set(v);
          btns.forEach(function (x, i) { x.className = 'mode-btn' + (values[i] === v ? ' active' : ''); });
          if (m.observer) {
            var o = m.observer;
            run({ lat: o.lat, lon: o.lon, name: o.name, elev_m: o.fixedEye ? o.eyeM : undefined });
          }
        });
        row.appendChild(b);
        return b;
      });
      return row;
    }

    function buildPanel() {
      var root = el('div', 'panel collapsed');
      root.appendChild(el('h3', null, PANEL_TITLE));
      var body = el('div', 'panel-body');
      body.appendChild(el('div', 'pkf-help',
        'Names every summit you can see from a point. Each line of sight is checked against ' +
        'the terrain, so a peak behind a ridge is never named.'));
      var row = el('div', 'pkf-row');
      m.centreBtn = button('mode-btn', 'VIEW CENTRE', 'Name the peaks seen from the point at the centre of the view');
      m.pickBtn = button('mode-btn', 'PICK POINT', 'Click the globe where you stand');
      m.camBtn = button('mode-btn', 'CAMERA', 'Name the peaks seen from where the camera is');
      m.centreBtn.addEventListener('click', function () { fromCentre(); });
      m.pickBtn.addEventListener('click', function () { startPicking(); });
      m.camBtn.addEventListener('click', function () { fromCamera(); });
      [m.centreBtn, m.pickBtn, m.camBtn].forEach(function (b) { row.appendChild(b); });
      body.appendChild(row);
      body.appendChild(choiceRow('RANGE', RADII, 'KM', function () { return m.radiusKm; },
        function (v) { m.radiusKm = v; }));
      body.appendChild(choiceRow('PROMINENCE', PROMS, 'M', function () { return m.minProm; },
        function (v) { m.minProm = v; }));
      m.statusEl = el('div', 'pkf-status', ctx.isStatic ? STATIC_LINE : '');
      m.statusEl.setAttribute('role', 'status');
      m.list = el('div', 'pkf-list');
      body.appendChild(m.statusEl);
      body.appendChild(m.list);
      body.appendChild(el('div', 'pkf-credit', CREDIT));
      root.appendChild(body);
      return root;
    }

    function buildStrip() {
      var s = el('div', 'pkf-strip');
      s.setAttribute('aria-label', 'Horizon strip with the names of the peaks in view');
      var bar = el('div', 'pkf-bar');
      m.title = el('span', 'pkf-title', 'PEAKS IN VIEW');
      bar.appendChild(m.title);
      var left = button('pkf-btn', '<', 'Turn left 30 deg');
      var right = button('pkf-btn', '>', 'Turn right 30 deg');
      left.addEventListener('click', function () { setFollowView(false); turn(-30); });
      right.addEventListener('click', function () { setFollowView(false); turn(30); });
      m.fovBtn = button('pkf-btn', 'FOV 120', 'Field of view of the strip');
      m.fovBtn.addEventListener('click', function () {
        var i = FOVS.indexOf(Math.round(m.fov));
        m.fov = FOVS[(i + 1) % FOVS.length];
        setFollowView(false);
        drawStrip();
      });
      m.followBtn = button('pkf-btn', 'FOLLOW VIEW', 'Turn the strip with the 3D camera');
      m.followBtn.addEventListener('click', function () { setFollowView(!m.followView); });
      var stand = button('pkf-btn', 'STAND HERE', 'Put the camera at the viewpoint, at eye height');
      stand.addEventListener('click', standHere);
      [left, right, m.fovBtn, m.followBtn, stand].forEach(function (b) { bar.appendChild(b); });
      var S = global.SDASkyView;
      if (S && typeof S.canFollow === 'function' && S.canFollow()) {
        m.phoneBtn = button('pkf-btn', 'COMPASS', 'Turn the strip with the phone');
        m.phoneBtn.addEventListener('click', function () {
          if (m.followPhone) stopPhone(); else startPhone();
        });
        bar.appendChild(m.phoneBtn);
      }
      var photoBtn = button('pkf-btn', 'PHOTO', 'Label a photo taken here (it stays in this browser)');
      m.fileInput = el('input');
      m.fileInput.setAttribute('type', 'file');
      m.fileInput.setAttribute('accept', 'image/*');
      m.fileInput.style.display = 'none';
      m.fileInput.addEventListener('change', function () {
        var f = m.fileInput.files && m.fileInput.files[0];
        loadPhoto(f);
      });
      photoBtn.addEventListener('click', function () { try { m.fileInput.click(); } catch (e) { /* no picker */ } });
      var close = button('pkf-btn', 'CLOSE', 'Hide the strip and the labels');
      close.addEventListener('click', function () {
        showStrip(false);
        closePhoto();
        setFollowView(false);
        stopPhone();
        m.ds.entities.removeAll();
        render();
      });
      bar.appendChild(photoBtn);
      bar.appendChild(m.fileInput);
      bar.appendChild(close);
      s.appendChild(bar);
      m.stage = el('div', 'pkf-stage');
      m.canvas = el('canvas', 'pkf-sky');
      m.labels = el('div');
      m.ticks = el('div');
      m.stage.appendChild(m.canvas);
      m.stage.appendChild(m.ticks);
      m.stage.appendChild(m.labels);
      s.appendChild(m.stage);
      return s;
    }

    function buildPhoto() {
      var box = el('div', 'pkf-photo');
      var bar = el('div', 'pkf-bar');
      bar.appendChild(el('span', 'pkf-title', 'PHOTO LABELS'));
      var reset = button('pkf-btn', 'RESET', 'Match two summits again');
      reset.addEventListener('click', function () {
        m.photo.pairs = []; m.photo.fit = null; m.photo.pending = null;
        drawPhotoLabels();
        photoNote('Pick a summit from the list, then click it in the photo; do it for two summits.');
      });
      var close = button('pkf-btn', 'CLOSE', 'Close the photo');
      close.addEventListener('click', closePhoto);
      bar.appendChild(reset);
      bar.appendChild(close);
      m.photoNote = el('div', 'pkf-photo-note');
      var main = el('div', 'pkf-photo-main');
      var pics = el('div', 'pkf-photo-pics');
      var frame = el('div', 'pkf-photo-frame');
      m.photoImg = el('img');
      m.photoImg.setAttribute('alt', 'Your photo, labelled with the peaks in view');
      m.photoImg.addEventListener('click', onPhotoClick);
      m.photoImg.addEventListener('load', drawPhotoLabels);
      m.photoLayer = el('div');
      frame.appendChild(m.photoImg);
      frame.appendChild(m.photoLayer);
      pics.appendChild(frame);
      m.photoListEl = el('div', 'pkf-photo-list');
      main.appendChild(pics);
      main.appendChild(m.photoListEl);
      box.appendChild(bar);
      box.appendChild(m.photoNote);
      box.appendChild(main);
      return box;
    }

    m.root = buildPanel();
    m.strip = buildStrip();
    m.photoBox = buildPhoto();
    if (global.SDAPhotoRule) [m.strip, m.photoBox].forEach(global.SDAPhotoRule.card);
    try {
      global.document.body.appendChild(m.strip);
      global.document.body.appendChild(m.photoBox);
    } catch (e) { /* the panel and globe labels still work */ }
    try {
      if (viewer.scene && viewer.scene.postRender) viewer.scene.postRender.addEventListener(followCamera);
    } catch (e) { /* no follow */ }
    try { global.addEventListener('resize', function () { drawStrip(); drawPhotoLabels(); }); } catch (e) { /* fine */ }

    m.run = run;
    m.fromCentre = fromCentre;
    m.fromCamera = fromCamera;
    m.drawStrip = drawStrip;
    m.setFollowView = setFollowView;
    m.turn = turn;
    m.onPhotoClick = onPhotoClick;
    m.loadPhoto = loadPhoto;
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
      try { if (ctx && ctx.addIntelItem) ctx.addIntelItem('Peaks in view did not start: ' + err.message); } catch (e) { /* quiet */ }
      return false;
    }
  }

  global.SDAPeakFinder = {
    init: init,
    // Name the peaks seen from {lat, lon[, elev_m, name]}; elev_m is the eye
    // height above sea level, else the terrain there plus 2 m.
    fromPoint: function (obs) { return current ? current.run(obs) : Promise.resolve(false); },
    fromCentre: function () { return current ? current.fromCentre() : Promise.resolve(false); },
    fromCamera: function () { return current ? current.fromCamera() : Promise.resolve(false); },
    setFollowView: function (on) { if (current) current.setFollowView(on); },
    turn: function (deg) { if (current) current.turn(deg); },
    state: function () {
      if (!current) return null;
      return { centre: current.centre, fov: current.fov, followView: current.followView,
        observer: current.observer, result: current.result, photo: current.photo };
    },
    _module: function () { return current; },
    angleTo: angleTo,
    rayFractions: rayFractions,
    lineOfSight: lineOfSight,
    skylineAngle: skylineAngle,
    stripX: stripX,
    stripY: stripY,
    layoutLabels: layoutLabels,
    fitPhoto: fitPhoto,
    photoXY: photoXY,
    destination: destination,
    terrainLevel: terrainLevel,
    compassPoint: compassPoint,
    query: query,
    SAMPLES_PER_RAY: SAMPLES_PER_RAY,
    CLEAR_DEG: CLEAR_DEG,
    REFRACTION_K: REFRACTION_K,
    NOT_IMPORTED: NOT_IMPORTED,
    NO_TERRAIN: NO_TERRAIN,
    TERRAIN_FAILED: TERRAIN_FAILED,
    STATIC_LINE: STATIC_LINE
  };
})(typeof window !== 'undefined' ? window : this);
