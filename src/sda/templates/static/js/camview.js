// Camera viewshed: the ground a public camera can see, drawn on the globe.
//
// A camera row ({rid, name, lat, lon}) and a pose the user sets on the camera
// card ({heading, pitch, hfov, rangeM, mountM}) become two things on the globe:
//   - a ground footprint: rays every 2 degrees across the field of view (the
//     full circle while the heading is unknown), each cut short where the
//     terrain hides what lies behind (24 samples per ray, a line-of-sight walk
//     from an eye mountM above the camera's ground), draped on the ground;
//   - when the heading is known, the frustum wireframe in the camera's hue.
// Both are entities named "View of <camera>" with properties.type "Camera view"
// and detail_rows, so a click on either says what it is. With no terrain on the
// globe every ray keeps its full range and the card says the cone is not clipped.
//
// Poses are saved per camera in localStorage under 'sda.camview.v1' (at most
// 500 cameras, the least recently set dropped). Feeds carry no facing, so the
// heading starts unknown; a travel direction in the name ("NB", "Westbound")
// is offered as a one-click guess, never applied on its own.
//
// Adapted from gods-eye-view (MIT, Bilawal Sidhu), commit fca2c81d:
// src/data/cctvViewshed.js cameraHue (golden-angle hue) and the viewshed alpha
// levels; src/data/cctvFootprint.js planeDimensions (pose limits, vertical FOV
// from 16:9, the pitched far plane whose top tilts forward); and the travel
// tier of src/data/directionText.js directionToHeading. The terrain-clipped
// ground footprint is ours. See THIRD_PARTY.md.
//
// Loaded by worldview.html and started from EXTENSIONS with mount 'ext-camview';
// static/js/cameras.js adds the "View cone" control to its camera card through
// SDACamView.attach(cam, bar, frame).
(function (global) {
  'use strict';

  var STORE_KEY = 'sda.camview.v1';
  var MAX_POSES = 500;
  var MAX_CONES = 12;
  var SAMPLES_PER_RAY = 24;
  var STEP_DEG = 2;
  var R_MEAN = 6371008.8;
  // Standard refraction: the line of sight bends with the ground a little, as
  // maptools.js assumes for its own line-of-sight check.
  var REFRACTION_K = 0.13;
  var ASPECT = 16 / 9;
  var GOLDEN_ANGLE_DEG = 137.50776405003785;
  var FILL_ALPHA_IDLE = 0.12;
  var FILL_ALPHA_ACTIVE = 0.22;
  var LINE_ALPHA_IDLE = 0.85;
  var LINE_ALPHA_ACTIVE = 1.0;
  var TERRAIN_TIMEOUT_MS = 30000;
  var REDRAW_DELAY_MS = 250;
  var TYPE = 'Camera view';
  var NO_TERRAIN = 'No terrain: the cone is not clipped';
  var NO_TERRAIN_ANSWER = 'Terrain did not answer: the cone is not clipped';
  var CHECKING = 'Checking the terrain: the cone is not clipped yet';
  var UNKNOWN_HEADING = 'unknown, all directions shown';
  var STYLE_ID = 'sdacamview-style';
  var CREDIT = 'Frustum, hues and pose limits adapted from gods-eye-view (MIT). ' +
    'Ground heights from the globe terrain.';

  var CSS = [
    '.camview-ctl { padding: 5px 8px 6px; border-top: 1px solid rgba(255,176,0,0.15);',
    '  font-size: 9px; color: var(--hud-color, #ffb000); }',
    '.camview-row { display: flex; align-items: center; gap: 6px; margin: 3px 0; }',
    '.camview-lab { flex: 0 0 34px; color: var(--hud-dim, #7a5500); }',
    '.camview-row input[type=range] { flex: 1; min-width: 0; accent-color: var(--hud-color, #ffb000); }',
    '.camview-val { flex: 0 0 46px; text-align: right; }',
    '.camview-chk { display: inline-flex; align-items: center; gap: 3px; cursor: pointer; }',
    '.camview-note { color: var(--hud-dim, #7a5500); min-height: 11px; margin-top: 3px; }',
    '.camview-hint { background: none; border: 1px solid rgba(255,176,0,0.3); font: inherit;',
    '  font-size: 8px; color: var(--hud-color, #ffb000); padding: 1px 5px; cursor: pointer;',
    '  border-radius: 2px; }',
    '.camview-list { margin-top: 4px; }',
    '.camview-item { display: flex; align-items: center; gap: 5px; font-size: 9px; padding: 2px 0;',
    '  border-bottom: 1px solid rgba(255,176,0,0.08); }',
    '.camview-item .camview-name { flex: 1; min-width: 0; overflow: hidden;',
    '  text-overflow: ellipsis; white-space: nowrap; }',
    '.camview-dot { width: 8px; height: 8px; border-radius: 2px; flex: 0 0 8px; }',
    '.camview-small { background: none; border: 1px solid rgba(255,176,0,0.25); font: inherit;',
    '  font-size: 8px; color: var(--hud-color, #ffb000); padding: 1px 4px; cursor: pointer; }',
    '.camview-help { font-size: 9px; color: var(--hud-dim, #7a5500); line-height: 1.4; }',
    '.camview-status { font-size: 9px; min-height: 11px; margin-top: 4px; }',
    '.camview-credit { font-size: 8px; color: var(--hud-dim, #7a5500); margin-top: 4px; }'
  ].join('\n');

  // ---------------------------------------------------------------- pure maths

  function isNum(x) { return typeof x === 'number' && isFinite(x); }
  function clamp(v, lo, hi) { return Math.max(lo, Math.min(hi, v)); }
  function toRad(d) { return d * Math.PI / 180; }
  function toDeg(r) { return r * 180 / Math.PI; }
  function norm360(x) {
    var r = ((x % 360) + 360) % 360;
    r = Math.round(r * 1e9) / 1e9;
    return r >= 360 ? 0 : r;
  }

  function defaultPose() {
    return { heading: null, pitch: -15, hfov: 60, rangeM: 300, mountM: 6 };
  }

  // Any value in, a pose inside the limits out. A heading that is missing or
  // not a number means "unknown", never 0.
  function cleanPose(p) {
    var d = defaultPose();
    p = p || {};
    function num(v) {
      if (v === null || v === undefined || v === '' || typeof v === 'boolean') return NaN;
      return Number(v);
    }
    var h = num(p.heading);
    var pitch = num(p.pitch);
    var hfov = num(p.hfov);
    var range = num(p.rangeM);
    var mount = num(p.mountM);
    return {
      heading: isFinite(h) ? norm360(h) : null,
      pitch: isFinite(pitch) ? clamp(pitch, -89, 89) : d.pitch,
      hfov: isFinite(hfov) ? clamp(hfov, 10, 120) : d.hfov,
      rangeM: isFinite(range) ? clamp(range, 20, 3000) : d.rangeM,
      mountM: isFinite(mount) ? clamp(mount, 0, 300) : d.mountM
    };
  }

  function copyPose(p) {
    return { heading: p.heading, pitch: p.pitch, hfov: p.hfov, rangeM: p.rangeM, mountM: p.mountM };
  }

  function memoryStorage() {
    var data = {};
    return {
      getItem: function (k) { return Object.prototype.hasOwnProperty.call(data, k) ? data[k] : null; },
      setItem: function (k, v) { data[k] = String(v); },
      removeItem: function (k) { delete data[k]; }
    };
  }

  function pickStorage() {
    try {
      var ls = global.localStorage;
      if (ls) {
        ls.setItem(STORE_KEY + '.probe', '1');
        ls.removeItem(STORE_KEY + '.probe');
        return ls;
      }
    } catch (e) { /* private mode or blocked: keep poses for this page only */ }
    return memoryStorage();
  }

  // Poses per camera id, oldest set first, at most MAX_POSES.
  function poseStore(storage) {
    var st = storage || memoryStorage();
    var entries = [];
    try {
      var raw = JSON.parse(st.getItem(STORE_KEY) || '[]');
      if (Object.prototype.toString.call(raw) === '[object Array]') {
        raw.forEach(function (e) {
          if (e && e.length === 2 && typeof e[0] === 'string') entries.push([e[0], cleanPose(e[1])]);
        });
      }
    } catch (e) { entries = []; }
    if (entries.length > MAX_POSES) entries = entries.slice(entries.length - MAX_POSES);

    function at(id) {
      for (var i = 0; i < entries.length; i++) if (entries[i][0] === id) return i;
      return -1;
    }
    function save() {
      try { st.setItem(STORE_KEY, JSON.stringify(entries)); } catch (e) { /* storage full */ }
    }
    return {
      get: function (id) {
        var i = at(String(id));
        return i >= 0 ? copyPose(entries[i][1]) : defaultPose();
      },
      set: function (id, pose) {
        var key = String(id);
        var i = at(key);
        if (i >= 0) entries.splice(i, 1);
        var clean = cleanPose(pose);
        entries.push([key, clean]);
        while (entries.length > MAX_POSES) entries.shift();
        save();
        return copyPose(clean);
      },
      has: function (id) { return at(String(id)) >= 0; },
      size: function () { return entries.length; }
    };
  }

  // Compass bearings for the rays: the full circle while the heading is
  // unknown, else across the field of view, both edges included.
  function bearings(pose, stepDeg) {
    var step = isNum(stepDeg) && stepDeg > 0 ? stepDeg : STEP_DEG;
    var p = cleanPose(pose);
    var out = [];
    var k;
    if (p.heading === null) {
      for (k = 0; k * step < 360 - 1e-9; k++) out.push(norm360(k * step));
      return out;
    }
    var start = p.heading - p.hfov / 2;
    var end = p.heading + p.hfov / 2;
    var n = Math.floor((end - start) / step + 1e-9);
    for (k = 0; k <= n; k++) out.push(norm360(start + k * step));
    if (start + n * step < end - 1e-9) out.push(norm360(end));
    return out;
  }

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

  function gap(a, b) { return ((b - a) % 360 + 360) % 360; }

  function fullCircle(bs) {
    if (!bs || bs.length < 3) return false;
    return gap(bs[bs.length - 1], bs[0]) <= gap(bs[0], bs[1]) + 1e-6;
  }

  // Closed ring [[lon, lat], ...]: camera, the rim along the rays, camera. A
  // full circle is the rim alone, closed on its first point.
  function footprint(lon, lat, bs, ranges) {
    var ring = [];
    var full = fullCircle(bs);
    if (!full) ring.push([lon, lat]);
    for (var i = 0; i < bs.length; i++) ring.push(destination(lon, lat, bs[i], ranges[i]));
    if (ring.length) ring.push(ring[0].slice());
    return ring;
  }

  // Copied from gods-eye-view cameraHue: golden-angle spacing keeps
  // neighbouring cameras apart on the hue wheel.
  function hue(index) {
    var i = isNum(index) ? Math.max(0, Math.floor(index)) : 0;
    return (i * GOLDEN_ANGLE_DEG) % 360;
  }

  // Travel tier of gods-eye-view directionToHeading only: in a name, a bare
  // "NE" or "West" is usually a street, so only "NB" / "Northbound" forms count.
  function nameHeading(name) {
    var t = String(name || '').toUpperCase();
    var forms = [[/\bNORTHBOUND\b|\bNB\b/, 0], [/\bSOUTHBOUND\b|\bSB\b/, 180],
      [/\bEASTBOUND\b|\bEB\b/, 90], [/\bWESTBOUND\b|\bWB\b/, 270]];
    var hits = [];
    forms.forEach(function (f) { if (f[0].test(t)) hits.push(f[1]); });
    return hits.length === 1 ? hits[0] : null;
  }

  // Corners of the frustum's far plane at distance len, in east-north-up
  // metres from the mount (the plane's top tilts forward on a downward pitch,
  // as in gods-eye-view planeDimensions).
  function frustumCorners(pose, len) {
    var h = toRad(pose.heading);
    var p = toRad(pose.pitch);
    var hf = toRad(pose.hfov);
    var vf = 2 * Math.atan(Math.tan(hf / 2) / ASPECT);
    var halfW = len * Math.tan(hf / 2);
    var halfH = len * Math.tan(vf / 2);
    var dir = [Math.sin(h) * Math.cos(p), Math.cos(h) * Math.cos(p), Math.sin(p)];
    var right = [Math.cos(h), -Math.sin(h), 0];
    var up = [-Math.sin(h) * Math.sin(p), -Math.cos(h) * Math.sin(p), Math.cos(p)];
    function c(sx, sy) {
      return [0, 1, 2].map(function (k) {
        return len * dir[k] + sx * halfW * right[k] + sy * halfH * up[k];
      });
    }
    return { tl: c(-1, 1), tr: c(1, 1), br: c(1, -1), bl: c(-1, -1) };
  }

  // How far to draw the wireframe: to where the centre ray meets level ground
  // when the camera looks down, else the whole range.
  function frustumLength(pose) {
    if (pose.pitch < -1) {
      return clamp(pose.mountM / Math.sin(toRad(-pose.pitch)), 15, pose.rangeM);
    }
    return pose.rangeM;
  }

  // Tile level for the terrain samples: about 10 to 40 m between heights,
  // near the spacing of the samples along a ray.
  function terrainLevel(rangeM) {
    if (rangeM <= 1000) return 15;
    if (rangeM <= 2000) return 14;
    return 13;
  }

  function hsla(h, s, l, a) {
    return 'hsla(' + Math.round(h * 10) / 10 + ', ' + s + '%, ' + l + '%, ' + a + ')';
  }

  // ---------------------------------------------------------------- module

  function el(tag, cls, text) {
    var n = global.document.createElement(tag);
    if (cls) n.className = cls;
    if (text !== undefined && text !== null) n.textContent = String(text);
    return n;
  }

  function button(cls, text, title) {
    var b = el('button', cls, text);
    b.setAttribute('type', 'button');
    if (title) b.setAttribute('title', title);
    return b;
  }

  function camId(cam) {
    if (!cam) return null;
    if (cam.rid !== undefined && cam.rid !== null) return String(cam.rid);
    if (cam.id !== undefined && cam.id !== null) return String(cam.id);
    return null;
  }

  function camName(cam) {
    var n = cam && cam.name !== undefined && cam.name !== null ? String(cam.name).trim() : '';
    return n || 'camera';
  }

  function injectStyle() {
    var doc = global.document;
    if (!doc || !doc.head || (doc.getElementById && doc.getElementById(STYLE_ID))) return;
    var s = doc.createElement('style');
    s.id = STYLE_ID;
    s.textContent = CSS;
    doc.head.appendChild(s);
  }

  function createModule(ctx) {
    var C = global.Cesium;
    var viewer = ctx.viewer;
    var m = { ctx: ctx, enabled: true, cones: {}, order: [], seq: {}, cards: {},
      store: poseStore(ctx.storage || pickStorage()), active: null };

    m.ds = new C.CustomDataSource('camview');
    try { viewer.dataSources.add(m.ds); } catch (e) { /* drawn nowhere, panel still says so */ }

    function render() {
      try { if (viewer.scene && viewer.scene.requestRender) viewer.scene.requestRender(); } catch (e) { /* next frame */ }
    }

    function setStatus(msg) { if (m.statusEl) m.statusEl.textContent = msg || ''; }

    function terrainProvider() {
      var tp = viewer.terrainProvider;
      if (!tp) return null;
      if (typeof C.EllipsoidTerrainProvider === 'function' && tp instanceof C.EllipsoidTerrainProvider) return null;
      if (typeof C.sampleTerrainMostDetailed !== 'function' && typeof C.sampleTerrain !== 'function') return null;
      return tp;
    }

    // The height of the terrain tiles already on screen, 0 when none are.
    function loadedHeight(lon, lat) {
      try {
        var h = viewer.scene.globe.getHeight(C.Cartographic.fromDegrees(lon, lat));
        return isNum(h) ? h : 0;
      } catch (e) { return 0; }
    }

    // Heights at a fixed tile level matched to the ray spacing (range / 24):
    // sampleTerrainMostDetailed walks to the deepest level and took 119 s for
    // one 865-point cone on Esri World Elevation in a headless check, against
    // 2 to 7 s at levels 13 to 15. The most detailed walk stays as the fallback
    // for a provider that has no tiles at the chosen level.
    function sampleHeights(provider, cartos, level) {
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
      var timeout = new Promise(function (resolve, reject) {
        timer = global.setTimeout(function () { reject(new Error('terrain timed out')); }, TERRAIN_TIMEOUT_MS);
      });
      return Promise.race([sampled, timeout]).then(function (res) {
        global.clearTimeout(timer);
        return (res || cartos).map(function (c) { return c && isNum(c.height) ? c.height : 0; });
      }, function (err) { global.clearTimeout(timer); throw err; });
    }

    // Rays, the range each one reaches, and a sentence about the ground.
    function compute(lon, lat, pose) {
      var bs = bearings(pose, STEP_DEG);
      var full = bs.map(function () { return pose.rangeM; });
      var provider = terrainProvider();
      if (!provider) {
        return Promise.resolve({ bearings: bs, ranges: full, clipped: false, groundH: 0,
          note: NO_TERRAIN });
      }
      var cartos = [C.Cartographic.fromDegrees(lon, lat)];
      bs.forEach(function (b) {
        for (var i = 1; i <= SAMPLES_PER_RAY; i++) {
          var q = destination(lon, lat, b, pose.rangeM * i / SAMPLES_PER_RAY);
          cartos.push(C.Cartographic.fromDegrees(q[0], q[1]));
        }
      });
      return sampleHeights(provider, cartos, terrainLevel(pose.rangeM)).then(function (hs) {
        var ground = hs[0];
        var eye = ground + pose.mountM;
        var rEff = R_MEAN / (1 - REFRACTION_K);
        var ranges = bs.map(function (b, j) {
          var profile = [];
          for (var i = 1; i <= SAMPLES_PER_RAY; i++) {
            var d = pose.rangeM * i / SAMPLES_PER_RAY;
            profile.push({ d: d, h: hs[j * SAMPLES_PER_RAY + i] - d * d / (2 * rEff) });
          }
          return visibleRange(profile, eye);
        });
        var short = ranges.filter(function (r) { return r < pose.rangeM - 1e-6; });
        var note;
        if (short.length) {
          var nearest = Math.min.apply(null, short);
          note = 'Clipped by terrain: ' + short.length + ' of ' + ranges.length +
            ' directions end before ' + Math.round(pose.rangeM) + ' m, the nearest at ' +
            Math.round(nearest) + ' m';
        } else {
          note = 'Terrain checked: nothing within ' + Math.round(pose.rangeM) + ' m hides the view';
        }
        return { bearings: bs, ranges: ranges, clipped: short.length > 0, groundH: ground,
          note: note };
      }, function () {
        return { bearings: bs, ranges: full, clipped: false, groundH: 0, note: NO_TERRAIN_ANSWER };
      });
    }

    function rowsFor(name, pose, res) {
      var known = pose.heading !== null;
      var rows = [
        ['CAMERA', name],
        ['HEADING', known ? Math.round(pose.heading) + ' deg' : UNKNOWN_HEADING],
        ['FIELD OF VIEW', known ? Math.round(pose.hfov) + ' deg' : 'not used while the heading is unknown'],
        ['RANGE', Math.round(pose.rangeM) + ' m'],
        ['GROUND', res.note],
        ['MOUNT', Math.round(pose.mountM) + ' m above the ground (assumed)']
      ];
      if (known) rows.push(['AIM', Math.round(-pose.pitch) + ' deg below level (assumed)']);
      rows.push(['POSE', 'Set on the camera card, saved in this browser']);
      return rows;
    }

    function colours(h, active) {
      return {
        fill: C.Color.fromCssColorString(hsla(h, 85, 60, active ? FILL_ALPHA_ACTIVE : FILL_ALPHA_IDLE)),
        line: C.Color.fromCssColorString(hsla(h, 90, active ? 70 : 65, active ? LINE_ALPHA_ACTIVE : LINE_ALPHA_IDLE))
      };
    }

    function restyle(cone, active) {
      var col = colours(cone.hue, active);
      try {
        if (cone.footprint.polygon) cone.footprint.polygon.material = col.fill;
        if (cone.footprint.polyline) cone.footprint.polyline.material = col.line;
        cone.frustum.forEach(function (e) { if (e.polyline) e.polyline.material = col.line; });
      } catch (e) { /* keep the old colour */ }
    }

    function clearEntities(cone) {
      if (!cone) return;
      [cone.footprint].concat(cone.frustum).forEach(function (e) {
        try { if (e) m.ds.entities.remove(e); } catch (err) { /* already gone */ }
      });
    }

    function draw(id, cam, lon, lat, pose, res) {
      var name = camName(cam);
      var old = m.cones[id];
      clearEntities(old);
      var h = hue(Number(cam.rid !== undefined ? cam.rid : cam.id));
      var col = colours(h, true);
      var label = 'View of ' + name;
      var rows = rowsFor(name, pose, res);
      var ring = footprint(lon, lat, res.bearings, res.ranges);
      var positions = ring.map(function (q) { return C.Cartesian3.fromDegrees(q[0], q[1]); });
      var hierarchy = typeof C.PolygonHierarchy === 'function' ? new C.PolygonHierarchy(positions) : positions;
      var fp = m.ds.entities.add({
        name: label,
        polygon: { hierarchy: hierarchy, material: col.fill },
        polyline: { positions: positions, clampToGround: true, width: 2, material: col.line },
        properties: { type: TYPE, detail_rows: rows, camera_id: id }
      });
      var frustum = [];
      if (pose.heading !== null) {
        var mountH = res.groundH + pose.mountM;
        var mount = C.Cartesian3.fromDegrees(lon, lat, mountH);
        var frame = C.Transforms.eastNorthUpToFixedFrame(mount);
        var k = frustumCorners(pose, frustumLength(pose));
        var at = function (v) {
          return C.Matrix4.multiplyByPoint(frame, new C.Cartesian3(v[0], v[1], v[2]), new C.Cartesian3());
        };
        var c = { tl: at(k.tl), tr: at(k.tr), br: at(k.br), bl: at(k.bl) };
        var lines = [[mount, c.tl], [mount, c.tr], [mount, c.br], [mount, c.bl],
          [c.tl, c.tr], [c.tr, c.br], [c.br, c.bl], [c.bl, c.tl]];
        lines.forEach(function (pair) {
          frustum.push(m.ds.entities.add({
            name: label,
            polyline: { positions: pair, width: 1.5, material: col.line },
            properties: { type: TYPE, detail_rows: rows, camera_id: id }
          }));
        });
      }
      var cone = { id: id, cam: cam, lon: lon, lat: lat, name: name, hue: h, pose: pose,
        footprint: fp, frustum: frustum, bearings: res.bearings, ranges: res.ranges,
        clipped: res.clipped, note: res.note };
      m.cones[id] = cone;
      if (m.active && m.active !== id && m.cones[m.active]) restyle(m.cones[m.active], false);
      m.active = id;
      var at2 = m.order.indexOf(id);
      if (at2 >= 0) m.order.splice(at2, 1);
      m.order.push(id);
      while (m.order.length > MAX_CONES) remove(m.order[0]);
      renderList();
      cardNote(id, res.note);
      render();
      return cone;
    }

    function cardNote(id, text) {
      var card = m.cards[id];
      if (card && card.note) card.note.textContent = text || '';
    }

    function show(cam) {
      var id = camId(cam);
      var lat = cam ? parseFloat(cam.lat) : NaN;
      var lon = cam ? parseFloat(cam.lon) : NaN;
      if (id === null || !isFinite(lat) || !isFinite(lon) || Math.abs(lat) > 90 || Math.abs(lon) > 180) {
        setStatus('That camera has no position, so no view cone.');
        return Promise.resolve(false);
      }
      var pose = m.store.get(id);
      var seq = (m.seq[id] || 0) + 1;
      m.seq[id] = seq;
      // With terrain on, the first sample of an area can take seconds: the
      // unclipped cone goes up at once and is replaced when the heights arrive.
      if (terrainProvider()) {
        var bs = bearings(pose, STEP_DEG);
        draw(id, cam, lon, lat, pose, { bearings: bs, clipped: false, note: CHECKING,
          groundH: loadedHeight(lon, lat), ranges: bs.map(function () { return pose.rangeM; }) });
      }
      return compute(lon, lat, pose).then(function (res) {
        if (m.seq[id] !== seq) return false;
        draw(id, cam, lon, lat, pose, res);
        setStatus('View of ' + camName(cam) + ': ' + res.note + '.');
        return true;
      }).catch(function (err) {
        setStatus('The view cone could not be drawn: ' + ((err && err.message) || 'unknown error') + '.');
        return false;
      });
    }

    function remove(id) {
      id = String(id);
      m.seq[id] = (m.seq[id] || 0) + 1;
      var cone = m.cones[id];
      if (!cone) return false;
      clearEntities(cone);
      delete m.cones[id];
      var at = m.order.indexOf(id);
      if (at >= 0) m.order.splice(at, 1);
      if (m.active === id) m.active = null;
      var card = m.cards[id];
      if (card) { card.paint(); cardNote(id, ''); }
      renderList();
      render();
      return true;
    }

    function toggle(cam) {
      var id = camId(cam);
      if (id !== null && m.cones[id]) { remove(id); return Promise.resolve(false); }
      return show(cam);
    }

    function setPose(id, pose) {
      var merged = m.store.get(id);
      Object.keys(pose || {}).forEach(function (k) { merged[k] = pose[k]; });
      return m.store.set(id, merged);
    }

    function flyTo(cone) {
      try {
        viewer.camera.flyTo({
          destination: C.Cartesian3.fromDegrees(cone.lon, cone.lat, Math.max(400, cone.pose.rangeM * 3)),
          duration: 1.5
        });
      } catch (e) { /* stay */ }
    }

    // ---- sidebar panel: the cones on the globe

    function renderList() {
      if (!m.list) return;
      m.list.replaceChildren();
      if (!m.order.length) {
        m.list.appendChild(el('div', 'camview-help', 'No view cones yet.'));
        if (m.clearBtn) m.clearBtn.style.display = 'none';
        return;
      }
      m.order.slice().reverse().forEach(function (id) {
        var cone = m.cones[id];
        if (!cone) return;
        var row = el('div', 'camview-item');
        var dot = el('span', 'camview-dot');
        dot.style.background = hsla(cone.hue, 85, 60, 1);
        row.appendChild(dot);
        var nm = el('span', 'camview-name', cone.name);
        nm.setAttribute('title', cone.note);
        row.appendChild(nm);
        var fly = button('camview-small', 'Fly', 'Fly to this view cone');
        fly.addEventListener('click', function () { flyTo(cone); });
        var rm = button('camview-small', 'Remove', 'Take this view cone off the globe');
        rm.addEventListener('click', function () { remove(id); });
        row.appendChild(fly);
        row.appendChild(rm);
        m.list.appendChild(row);
      });
      if (m.clearBtn) m.clearBtn.style.display = '';
    }

    function buildPanel() {
      var root = el('div', 'panel camview');
      root.appendChild(el('h3', '', 'CAMERA VIEW CONES'));
      var body = el('div', 'panel-body');
      root.appendChild(body);
      body.appendChild(el('div', 'camview-help',
        'Open a camera and press View cone. Set its heading, field of view and range; ' +
        'with terrain on, the cone stops where the ground hides the view.'));
      m.list = el('div', 'camview-list');
      body.appendChild(m.list);
      var clear = button('camview-small', 'Clear all', 'Take every view cone off the globe');
      clear.style.marginTop = '4px';
      clear.addEventListener('click', function () {
        m.order.slice().forEach(remove);
        setStatus('View cones cleared.');
      });
      body.appendChild(clear);
      m.clearBtn = clear;
      m.statusEl = el('div', 'camview-status', '');
      body.appendChild(m.statusEl);
      body.appendChild(el('div', 'camview-credit', CREDIT));
      return root;
    }

    // ---- the camera card control

    function attach(cam, bar, frame) {
      var id = camId(cam);
      if (id === null || !bar || !frame) return null;
      var btn = button('cams-btn', 'View cone', 'Draw the ground this camera can see');
      var last = bar.lastElementChild ||
        (bar.children && bar.children.length ? bar.children[bar.children.length - 1] : null);
      if (last) bar.insertBefore(btn, last); else bar.appendChild(btn);

      var pose = m.store.get(id);
      var guess = nameHeading(cam.name);
      var ctl = el('div', 'camview-ctl');
      ctl.style.display = 'none';

      function slider(label, min, max, step, val, unit) {
        var row = el('div', 'camview-row');
        row.appendChild(el('span', 'camview-lab', label));
        var input = el('input');
        input.type = 'range';
        input.min = String(min);
        input.max = String(max);
        input.step = String(step);
        input.value = String(val);
        input.setAttribute('aria-label', label);
        row.appendChild(input);
        var out = el('span', 'camview-val', Math.round(val) + unit);
        row.appendChild(out);
        ctl.appendChild(row);
        return { row: row, input: input, out: out, unit: unit };
      }

      var hs = slider('HDG', 0, 359, 1, pose.heading === null ? (guess !== null ? guess : 0) : pose.heading, ' deg');
      var unknownLab = el('label', 'camview-chk');
      var unknown = el('input');
      unknown.type = 'checkbox';
      unknown.checked = pose.heading === null;
      unknownLab.appendChild(unknown);
      unknownLab.appendChild(el('span', '', 'Unknown'));
      hs.row.appendChild(unknownLab);
      var fs = slider('FOV', 10, 120, 1, pose.hfov, ' deg');
      var rs = slider('RANGE', 20, 3000, 10, pose.rangeM, ' m');
      if (guess !== null) {
        var hintRow = el('div', 'camview-row');
        var hint = button('camview-hint', 'From name: ' + guess,
          'The name gives a travel direction; the camera may face it or the other way');
        hint.addEventListener('click', function () {
          unknown.checked = false;
          hs.input.value = String(guess);
          changed();
        });
        hintRow.appendChild(hint);
        ctl.appendChild(hintRow);
      }
      var note = el('div', 'camview-note', '');
      ctl.appendChild(note);
      frame.appendChild(ctl);

      function paintInputs() {
        var p = m.store.get(id);
        var known = p.heading !== null;
        hs.input.disabled = !known;
        fs.input.disabled = !known;
        hs.out.textContent = known ? Math.round(p.heading) + hs.unit : '--';
        fs.out.textContent = Math.round(p.hfov) + fs.unit;
        rs.out.textContent = Math.round(p.rangeM) + rs.unit;
      }

      function paint() {
        var on = !!m.cones[id];
        btn.setAttribute('aria-pressed', on ? 'true' : 'false');
        btn.textContent = 'View cone';
        btn.style.background = on ? 'rgba(255,176,0,0.18)' : '';
        ctl.style.display = on ? '' : 'none';
      }

      var timer = null;
      function changed() {
        setPose(id, {
          heading: unknown.checked ? null : Number(hs.input.value),
          hfov: Number(fs.input.value),
          rangeM: Number(rs.input.value)
        });
        paintInputs();
        if (timer) global.clearTimeout(timer);
        timer = global.setTimeout(function () {
          timer = null;
          if (m.cones[id] || ctl.style.display !== 'none') show(cam);
        }, REDRAW_DELAY_MS);
      }
      [hs.input, fs.input, rs.input].forEach(function (i) { i.addEventListener('input', changed); });
      unknown.addEventListener('change', changed);

      btn.addEventListener('click', function () {
        if (m.cones[id]) { remove(id); paint(); return; }
        ctl.style.display = '';
        btn.setAttribute('aria-pressed', 'true');
        show(cam).then(function () { paint(); });
      });

      m.cards[id] = { note: note, paint: paint };
      paintInputs();
      paint();
      if (m.cones[id]) note.textContent = m.cones[id].note;
      return { button: btn, panel: ctl };
    }

    function setEnabled(on) {
      m.enabled = !!on;
      m.ds.show = m.enabled;
      render();
    }

    m.root = buildPanel();
    renderList();
    m.show = show;
    m.remove = remove;
    m.toggle = toggle;
    m.attach = attach;
    m.setPose = setPose;
    m.setEnabled = setEnabled;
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
      try { if (ctx && ctx.addIntelItem) ctx.addIntelItem('Camera view cones did not start: ' + err.message); } catch (e) { /* quiet */ }
      return false;
    }
  }

  global.SDACamView = {
    init: init,
    setEnabled: function (on) { if (current) current.setEnabled(on); },
    show: function (cam) { return current ? current.show(cam) : Promise.resolve(false); },
    toggle: function (cam) { return current ? current.toggle(cam) : Promise.resolve(false); },
    remove: function (id) { return current ? current.remove(id) : false; },
    attach: function (cam, bar, frame) { return current ? current.attach(cam, bar, frame) : null; },
    isShown: function (id) { return !!(current && current.cones[String(id)]); },
    cone: function (id) { return (current && current.cones[String(id)]) || null; },
    getPose: function (id) { return current ? current.store.get(id) : defaultPose(); },
    setPose: function (id, pose) { return current ? current.setPose(id, pose) : null; },
    defaultPose: defaultPose,
    cleanPose: cleanPose,
    poseStore: poseStore,
    bearings: bearings,
    visibleRange: visibleRange,
    destination: destination,
    footprint: footprint,
    hue: hue,
    nameHeading: nameHeading,
    frustumCorners: frustumCorners,
    terrainLevel: terrainLevel,
    STORE_KEY: STORE_KEY,
    MAX_POSES: MAX_POSES
  };
})(typeof window !== 'undefined' ? window : this);
