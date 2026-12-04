// Directions for the WorldView globe: drive, walk, cycle, hike and transit
// between two to ten places, drawn on the ground with turn-by-turn steps.
//
// Where the answers come from:
//   POST /api/directions   FOSSGIS OSRM for drive, walk and cycle; the public
//                          BRouter server for hike (OpenStreetMap paths and
//                          trails); Transitous (MOTIS) for transit
//                          (routes/directions.py)
//   GET  /api/geocode      the omnibox's Nominatim geocoder for place names
//   SDAMapTools.parseCoordinate  typed coordinates (decimal, DMS, UTM, MGRS,
//                          plus codes, map links) when map tools are loaded
//
// The panel has one box per stop (start, up to eight stops, end), each taking
// a place name, a coordinate or "Use map centre"; a mode row; a departure time
// for transit; then the totals, the step list (a click flies to the step) and,
// for transit, each leg with its line, direction and times. A hike adds a
// profile choice (mountain paths or trekking) and a fitness row, the ascent,
// descent and hardest SAC grade, the walking time with the rule it comes from
// (Naismith with Tranter's correction), an elevation chart with Map tools'
// profileStats (click it to mark that point on the route) and a GPX track
// through SDAMapTools.trackToGPX. Everything drawn
// says what it is when clicked: the route line, each transit leg, each stop
// marker and the step marker are Entities with properties.type and detail_rows.
// The route line is clamped to the ground, so it lies on the photorealistic
// 3D city as well as on the imagery.
//
// Page wiring: an EXTENSIONS entry { global: 'SDADirections', mount:
// 'ext-directions' } with a mount div. Other modules can hand it places with
// SDADirections.setFrom / setTo ({lon, lat, name}).

(function (global) {
  'use strict';

  var STYLE_ID = 'sda-directions-style';
  var MAX_POINTS = 10;
  var MODES = [
    { id: 'drive', label: 'Drive', words: 'by car', color: '#4da3ff' },
    { id: 'walk', label: 'Walk', words: 'on foot', color: '#38d39f' },
    { id: 'cycle', label: 'Cycle', words: 'by bicycle', color: '#ffb000' },
    { id: 'hike', label: 'Hike', words: 'on trails', color: '#7bd148' },
    { id: 'transit', label: 'Transit', words: 'by transit', color: '#c58cff' }
  ];
  var TRANSIT_WORDS = {
    WALK: 'Walk', BIKE: 'Cycle', CAR: 'Drive', BUS: 'Bus', COACH: 'Coach', TRAM: 'Tram',
    SUBWAY: 'Underground', METRO: 'Metro', SUBURBAN: 'Suburban rail', RAIL: 'Rail',
    REGIONAL_RAIL: 'Regional rail', REGIONAL_FAST_RAIL: 'Regional rail',
    HIGHSPEED_RAIL: 'High-speed rail', LONG_DISTANCE: 'Long-distance rail',
    NIGHT_RAIL: 'Night train', FERRY: 'Ferry', AIRPLANE: 'Flight', FUNICULAR: 'Funicular',
    AERIAL_LIFT: 'Cable car', ODM: 'On-demand', FLEX: 'On-demand'
  };
  var STATIC_LINE = 'Directions need the server: the free routers are reached through it.';
  var START_LINE = 'Type a place or coordinates, or use the map centre, then GET DIRECTIONS.';
  var OSRM_CREDIT = 'Routes: OSRM on the FOSSGIS servers, map data OpenStreetMap contributors (ODbL)';
  var HIKE_PROFILES = [
    { id: 'hiking-mountain', label: 'Mountain paths' },
    { id: 'trekking', label: 'Trekking' }
  ];
  var FITNESS = [
    { id: 15, label: 'Very fit (15 min)' }, { id: 20, label: 'Fit (20 min)' },
    { id: 25, label: 'Average (25 min)' }, { id: 30, label: 'Steady (30 min)' },
    { id: 40, label: 'Slow (40 min)' }, { id: 50, label: 'Unfit (50 min)' }
  ];
  var FITNESS_TITLE = 'Your fitness for Tranter\'s correction: the minutes you take to climb ' +
    '300 m over 800 m';
  var CHART_W = 280;
  var CHART_H = 90;

  var STYLE_CSS = [
    '.sdadir-row { display: flex; gap: 4px; align-items: center; margin: 3px 0; }',
    '.sdadir-row .mode-btn { flex: 1; font-size: 9px; padding: 4px 2px; }',
    '.sdadir-tag { width: 14px; font-size: 10px; font-weight: 700; text-align: center; }',
    '.sdadir-input { flex: 1; min-width: 0; background: rgba(138,180,248,0.05);',
    '  border: 1px solid rgba(138,180,248,0.2); color: var(--hud-color, #8ab4f8);',
    '  padding: 4px; font-family: inherit; font-size: 10px; border-radius: 2px; }',
    '.sdadir-small { font-size: 8px; padding: 3px 5px; background: transparent; cursor: pointer;',
    '  border: 1px solid rgba(138,180,248,0.25); color: var(--hud-color, #8ab4f8);',
    '  font-family: inherit; border-radius: 2px; }',
    '.sdadir-small:hover { background: rgba(138,180,248,0.12); }',
    '.sdadir-status { font-size: 9px; line-height: 1.45; margin: 5px 0; color: var(--hud-dim, #a5abb3); }',
    '.sdadir-status.bad { color: #ff6b6b; }',
    '.sdadir-total { font-size: 12px; font-weight: 700; margin: 6px 0 2px; }',
    '.sdadir-sub { font-size: 9px; color: var(--hud-dim, #a5abb3); margin-bottom: 4px; }',
    '.sdadir-legs { margin: 4px 0; }',
    '.sdadir-leg { display: flex; gap: 6px; align-items: flex-start; font-size: 9px; margin: 3px 0; }',
    '.sdadir-chip { min-width: 34px; text-align: center; font-weight: 700; padding: 2px 4px;',
    '  border-radius: 3px; color: #000; font-size: 9px; }',
    '.sdadir-steps { list-style: none; margin: 4px 0; padding: 0; max-height: 260px; overflow-y: auto; }',
    '.sdadir-step { display: flex; gap: 6px; justify-content: space-between; font-size: 10px;',
    '  padding: 4px 3px; border-bottom: 1px solid rgba(138,180,248,0.1); cursor: pointer; }',
    '.sdadir-step:hover, .sdadir-step.on { background: rgba(138,180,248,0.12); }',
    '.sdadir-step .n { color: var(--hud-dim, #a5abb3); min-width: 16px; }',
    '.sdadir-step .t { flex: 1; }',
    '.sdadir-step .d { color: var(--hud-dim, #a5abb3); white-space: nowrap; }',
    '.sdadir-credit { font-size: 8px; line-height: 1.4; color: var(--hud-dim, #a5abb3); margin-top: 6px; }',
    '.sdadir-select { flex: 1; min-width: 0; background: #0a0a0a; color: var(--hud-color, #8ab4f8);',
    '  border: 1px solid rgba(138,180,248,0.2); font-family: inherit; font-size: 9px; padding: 3px; }',
    '.sdadir-hike { margin: 4px 0; }',
    '.sdadir-chart { display: block; width: 100%; height: 90px; cursor: crosshair;',
    '  background: rgba(123,209,72,0.04); border: 1px solid rgba(123,209,72,0.25); margin: 4px 0 2px; }',
    '.sdadir-elev { font-size: 9px; line-height: 1.45; white-space: pre-line; }',
    '.sdadir-rule { font-size: 8px; line-height: 1.4; color: var(--hud-dim, #a5abb3); margin: 3px 0; }'
  ].join('\n');

  // ---------------------------------------------------------------------
  // Pure helpers (exported for the Node tests)
  // ---------------------------------------------------------------------

  // Nothing is measured on, or read off, Google's 3D tiles (photorule.js).
  function onGoogle() { return !!(global.SDAPhotoRule && global.SDAPhotoRule.on()); }

  function isNum(x) { return typeof x === 'number' && isFinite(x); }

  function pad2(n) { return (n < 10 ? '0' : '') + n; }

  // "12 min", "1 h 05 min"; under half a minute is still "1 min".
  function formatDuration(s) {
    var min = Math.max(1, Math.round((isNum(s) ? Math.max(0, s) : 0) / 60));
    if (min < 60) return min + ' min';
    return Math.floor(min / 60) + ' h ' + pad2(min % 60) + ' min';
  }

  // "850 m" (to 10 m), "12.4 km", "245 km" from 100 km up.
  function formatDistance(m) {
    var v = isNum(m) ? Math.max(0, m) : 0;
    if (v < 995) return Math.max(10, Math.round(v / 10) * 10) + ' m';
    var km = v / 1000;
    if (km < 99.95) return km.toFixed(1) + ' km';
    return Math.round(km) + ' km';
  }

  // "08:07" in the viewer's local time, or '' for a bad stamp.
  function formatClock(iso) {
    var t = typeof iso === 'string' ? Date.parse(iso) : NaN;
    if (!isFinite(t)) return '';
    var d = new Date(t);
    return pad2(d.getHours()) + ':' + pad2(d.getMinutes());
  }

  function modeInfo(id) {
    for (var i = 0; i < MODES.length; i++) if (MODES[i].id === id) return MODES[i];
    return MODES[0];
  }

  function transitWord(mode) {
    var key = String(mode || '').toUpperCase();
    if (TRANSIT_WORDS[key]) return TRANSIT_WORDS[key];
    return key ? key.charAt(0) + key.slice(1).toLowerCase().replace(/_/g, ' ') : 'Transit';
  }

  function totalLine(route) {
    if (!route) return '';
    return formatDuration(route.duration_s) + ', ' + formatDistance(route.distance_m) + ' ' +
      modeInfo(route.mode).words;
  }

  // "3,402 m"
  function formatHeight(h) {
    if (!isNum(h)) return '--';
    return String(Math.round(h)).replace(/\B(?=(\d{3})+(?!\d))/g, ',') + ' m';
  }

  // A hike's elevation profile from the route: [{ d, h, i }] (metres along,
  // height, index into the route line), or [] for any other route.
  function elevationSamples(route) {
    var raw = route && route.extra && Array.isArray(route.extra.elevation) ? route.extra.elevation : [];
    var out = [];
    raw.forEach(function (e) {
      if (Array.isArray(e) && isNum(e[0]) && isNum(e[1])) {
        out.push({ d: e[0], h: e[1], i: isNum(e[2]) ? e[2] : out.length });
      }
    });
    return out;
  }

  // Chart pixels for a profile: { pts: [[x, y]], min, max, dist } in a w by h
  // box, 4 px in from the sides and clear of the height labels above and below,
  // or null under two samples.
  function chartPoints(samples, w, h) {
    if (!samples || samples.length < 2) return null;
    var min = Infinity;
    var max = -Infinity;
    samples.forEach(function (s) { if (s.h < min) min = s.h; if (s.h > max) max = s.h; });
    var dist = samples[samples.length - 1].d - samples[0].d;
    var span = Math.max(1, max - min);
    var pad = 4;
    var pts = samples.map(function (s) {
      var x = pad + (dist > 0 ? (s.d - samples[0].d) / dist : 0) * (w - 2 * pad);
      var y = 13 + (1 - (s.h - min) / span) * (h - 27);
      return [Math.round(x * 10) / 10, Math.round(y * 10) / 10];
    });
    return { pts: pts, min: min, max: max, dist: dist };
  }

  // The sample nearest to a point along the route (metres).
  function nearestSample(samples, d) {
    var best = null;
    (samples || []).forEach(function (s) {
      if (!best || Math.abs(s.d - d) < Math.abs(best.d - d)) best = s;
    });
    return best;
  }

  // Statistics of the profile with Map tools' profileStats, or min and max alone.
  function hikeStats(samples) {
    var tools = global.SDAMapTools;
    if (tools && typeof tools.profileStats === 'function') {
      return tools.profileStats(samples.map(function (s) { return { d: s.d, h: s.h }; }));
    }
    if (!samples.length) return null;
    var hs = samples.map(function (s) { return s.h; });
    return { min: Math.min.apply(null, hs), max: Math.max.apply(null, hs), maxSlopeDeg: null,
      meanSlopeDeg: null };
  }

  // The hike's lines for the panel: climb, walking time with its rule, heights.
  function hikeLines(route, stats) {
    var ex = (route && route.extra) || {};
    var wt = ex.walking_time || {};
    var climbText = 'Ascent ' + formatHeight(route.ascent_m) + ', descent ' + formatHeight(route.descent_m) +
      (ex.hardest ? '; hardest grade ' + ex.hardest : '');
    var time = 'Walking time ' + formatDuration(route.duration_s) +
      (isNum(wt.naismith_s) && isNum(wt.tranter_s) ? ' (Naismith alone ' + formatDuration(wt.naismith_s) + ')' : '');
    var heights = stats ? 'Lowest ' + formatHeight(stats.min) + ', highest ' + formatHeight(stats.max) +
      (isNum(stats.maxSlopeDeg) ? '; steepest ' + stats.maxSlopeDeg.toFixed(0) + ' deg, mean ' +
        (isNum(stats.meanSlopeDeg) ? stats.meanSlopeDeg.toFixed(0) : '--') + ' deg between route points' : '')
      : '';
    return { climb: climbText, time: time, heights: heights,
      rule: (wt.rule ? 'Time from ' + wt.rule + '.' : '') + (wt.note ? ' ' + wt.note + '.' : '') };
  }

  // The route as a GPX track (heights for a hike) through Map tools, or null.
  function routeGPX(route) {
    var tools = global.SDAMapTools;
    if (!route || !tools || typeof tools.trackToGPX !== 'function') return null;
    var line = route.geometry || [];
    var hs = null;
    var samples = elevationSamples(route);
    if (samples.length) {
      hs = line.map(function () { return null; });
      samples.forEach(function (s) { if (s.i >= 0 && s.i < hs.length) hs[s.i] = s.h; });
    }
    var info = modeInfo(route.mode);
    var name = 'Route ' + info.words + ', ' + formatDistance(route.distance_m);
    var desc = totalLine(route) + (route.mode === 'hike' && isNum(route.ascent_m)
      ? ', ascent ' + formatHeight(route.ascent_m) : '') + '. ' + (route.attribution || '');
    return tools.trackToGPX(name, line, { elevations: hs, desc: desc, creator: 'Vantage directions' });
  }

  // A typed coordinate as {lon, lat}, or null for a place name.
  function parsePoint(text) {
    var src = String(text == null ? '' : text).trim();
    if (!src) return null;
    var tools = global.SDAMapTools;
    if (tools && typeof tools.parseCoordinate === 'function') {
      try {
        var hit = tools.parseCoordinate(src);
        if (hit && isNum(hit.lat) && isNum(hit.lon)) return { lon: hit.lon, lat: hit.lat };
      } catch (e) { /* fall through to the plain form */ }
    }
    var m = /^\s*(-?\d{1,2}(?:\.\d+)?)\s*[, ]\s*(-?\d{1,3}(?:\.\d+)?)\s*$/.exec(src);
    if (!m) return null;
    var lat = Number(m[1]);
    var lon = Number(m[2]);
    if (Math.abs(lat) > 90 || Math.abs(lon) > 180) return null;
    return { lon: lon, lat: lat };
  }

  function coordText(p) {
    return p.lat.toFixed(5) + ', ' + p.lon.toFixed(5);
  }

  // The first two parts of a Nominatim display name: "Kano, Kano State".
  function shortName(name) {
    var parts = String(name || '').split(',').map(function (s) { return s.trim(); })
      .filter(Boolean);
    return parts.slice(0, 2).join(', ');
  }

  function bounds(line) {
    var b = null;
    (line || []).forEach(function (p) {
      if (!p || !isNum(p[0]) || !isNum(p[1])) return;
      if (!b) { b = { w: p[0], s: p[1], e: p[0], n: p[1] }; return; }
      b.w = Math.min(b.w, p[0]); b.e = Math.max(b.e, p[0]);
      b.s = Math.min(b.s, p[1]); b.n = Math.max(b.n, p[1]);
    });
    return b;
  }

  // The rectangle to look at so that a box of the ground fills the part of the window
  // nothing covers: left, top, right and bottom are the covered pixels of a W by H window.
  function frameRect(b, W, H, cover) {
    var c = cover || {};
    var left = c.left || 0, right = c.right || 0, top = c.top || 0, bottom = c.bottom || 0;
    var fw = Math.max(0.2, (W - left - right) / W);
    var fh = Math.max(0.2, (H - top - bottom) / H);
    var k = Math.max(0.05, Math.cos((b.s + b.n) / 2 * Math.PI / 180));
    var dx = Math.max((b.e - b.w) * k, 0.004) * 1.24;
    var dy = Math.max(b.n - b.s, 0.004) * 1.24;
    var A = W / H;
    var high = Math.max(dy / fh, dx / (A * fw));
    var wide = high * A;
    var lon = (b.w + b.e) / 2 - (left - right) / 2 / W * wide / k;
    var lat = (b.s + b.n) / 2 - (bottom - top) / 2 / H * high;
    return { w: lon - wide / k / 2, e: lon + wide / k / 2, s: Math.max(-89, lat - high / 2), n: Math.min(89, lat + high / 2) };
  }

  // What lies over the globe now: the drawer at the left, or the sheet on a phone.
  function covered(W, H) {
    var doc = global.document;
    var out = { left: 0, right: 0, top: 0, bottom: 0 };
    var d = doc && doc.getElementById ? doc.getElementById('controls') : null;
    if (!d || typeof d.getBoundingClientRect !== 'function') return out;
    var r = d.getBoundingClientRect();
    if (!r || !(r.width > 0) || !(r.height > 0)) return out;
    if (r.width > W * 0.7) { out.bottom = Math.max(0, H - r.top); out.top = 60; } else { out.left = Math.max(0, r.right); out.right = 70; }
    return out;
  }

  function letter(i) { return String.fromCharCode(65 + i); }

  // ---------------------------------------------------------------------
  // DOM
  // ---------------------------------------------------------------------

  function el(tag, cls, text) {
    var e = global.document.createElement(tag);
    if (cls) e.className = cls;
    if (text !== undefined && text !== null) e.textContent = String(text);
    return e;
  }

  function button(cls, text, title) {
    var b = el('button', cls, text);
    b.setAttribute('type', 'button');
    if (title) b.setAttribute('title', title);
    return b;
  }

  function injectStyle() {
    var doc = global.document;
    if (!doc || !doc.head || (doc.getElementById && doc.getElementById(STYLE_ID))) return;
    var style = doc.createElement('style');
    style.id = STYLE_ID;
    style.textContent = STYLE_CSS;
    doc.head.appendChild(style);
  }

  // ---------------------------------------------------------------------
  // The module
  // ---------------------------------------------------------------------

  function createModule(ctx) {
    var C = global.Cesium;
    var viewer = ctx.viewer || null;
    var m = {
      api: ctx.api || '', isStatic: !!ctx.isStatic, mode: 'drive', stops: [], seq: 0,
      route: null, ds: null, stepEntity: null, modeButtons: {}, enabled: true
    };

    function setStatus(msg, bad) {
      if (!m.statusEl) return;
      m.statusEl.textContent = msg || '';
      m.statusEl.className = 'sdadir-status' + (bad ? ' bad' : '');
    }

    function note(msg) {
      try { if (typeof ctx.addIntelItem === 'function') ctx.addIntelItem(msg); } catch (e) {
        /* keep going */
      }
    }

    // -- places ---------------------------------------------------------

    function mapCentre() {
      try {
        if (!viewer || !C || !viewer.scene) return null;
        var canvas = viewer.scene.canvas;
        var w = canvas.clientWidth || canvas.width;
        var h = canvas.clientHeight || canvas.height;
        var pos = new C.Cartesian2(w / 2, h / 2);
        var cart = null;
        if (onGoogle()) return null;
        if (viewer.scene.pickPositionSupported && viewer.scene.globe &&
            viewer.scene.globe.show === false && typeof viewer.scene.pickPosition === 'function') {
          cart = viewer.scene.pickPosition(pos);
        }
        if (!cart && typeof viewer.camera.pickEllipsoid === 'function') {
          cart = viewer.camera.pickEllipsoid(pos, viewer.scene.globe && viewer.scene.globe.ellipsoid);
        }
        if (!cart) return null;
        var c = C.Cartographic.fromCartesian(cart);
        return { lon: C.Math.toDegrees(c.longitude), lat: C.Math.toDegrees(c.latitude) };
      } catch (e) {
        return null;
      }
    }

    function setStop(stop, p) {
      stop.point = p;
      stop.input.value = p.name || coordText(p);
      stop.text = stop.input.value;
    }

    function geocode(text) {
      var url = m.api + '/api/geocode?q=' + encodeURIComponent(text);
      return global.fetch(url).then(function (res) {
        if (!res || !res.ok) throw new Error('geocoder');
        return res.json();
      }).then(function (data) {
        var r = data && Array.isArray(data.results) ? data.results[0] : null;
        if (!r || !isNum(r.lat) || !isNum(r.lon)) return null;
        return { lon: r.lon, lat: r.lat, name: shortName(r.name) || text };
      });
    }

    // Resolve one box to a point: the stored one while the text is unchanged,
    // a typed coordinate, else the geocoder's first answer.
    function resolve(stop) {
      var text = String(stop.input.value || '').trim();
      if (stop.point && text === stop.text) return Promise.resolve(stop.point);
      stop.point = null;
      if (!text) return Promise.resolve(null);
      var typed = parsePoint(text);
      if (typed) {
        typed.name = '';
        setStop(stop, typed);
        return Promise.resolve(typed);
      }
      return geocode(text).then(function (p) {
        if (!p) throw new Error('Could not find "' + text + '".');
        setStop(stop, p);
        return p;
      }, function () {
        throw new Error('The place search did not answer; type coordinates instead.');
      });
    }

    // -- drawing --------------------------------------------------------

    function source() {
      if (m.ds || !viewer || !C || !C.CustomDataSource) return m.ds;
      m.ds = new C.CustomDataSource('sda-directions');
      viewer.dataSources.add(m.ds);
      return m.ds;
    }

    function color(css, alpha) {
      var c = C.Color.fromCssColorString(css);
      return alpha === undefined ? c : c.withAlpha(alpha);
    }

    function flat(line) {
      var out = [];
      (line || []).forEach(function (p) { out.push(Number(p[0]), Number(p[1])); });
      return out;
    }

    function lineEntity(id, name, type, line, css, dashed, rows) {
      if (!line || line.length < 2) return null;
      var material = color(css);
      if (dashed && C.PolylineDashMaterialProperty) {
        material = new C.PolylineDashMaterialProperty({ color: color(css), dashLength: 12 });
      }
      return m.ds.entities.add({
        id: id,
        name: name,
        polyline: {
          positions: C.Cartesian3.fromDegreesArray(flat(line)),
          width: dashed ? 4 : 6,
          material: material,
          clampToGround: true
        },
        properties: { type: type, detail_rows: rows }
      });
    }

    function pointGraphics(css, size) {
      var g = { pixelSize: size, color: color(css), outlineColor: color('#000000'),
        outlineWidth: 2, disableDepthTestDistance: Number.POSITIVE_INFINITY };
      if (C.HeightReference) g.heightReference = C.HeightReference.CLAMP_TO_GROUND;
      return g;
    }

    function stopEntity(i, n, p, css) {
      var role = i === 0 ? 'start' : i === n - 1 ? 'end' : 'stop ' + i;
      var label = { text: letter(i), font: 'bold 12px monospace', fillColor: color('#ffffff'),
        pixelOffset: new C.Cartesian2(0, -16),
        disableDepthTestDistance: Number.POSITIVE_INFINITY };
      if (C.HeightReference) label.heightReference = C.HeightReference.CLAMP_TO_GROUND;
      return m.ds.entities.add({
        id: 'sdadir-stop-' + i,
        name: (p.name || coordText(p)) + ' (' + role + ')',
        position: C.Cartesian3.fromDegrees(p.lon, p.lat),
        point: pointGraphics(css, 12),
        label: label,
        properties: { type: 'Route stop', detail_rows: [
          ['STOP', letter(i) + ', ' + role],
          ['PLACE', p.name || 'Typed coordinates'],
          ['LAT, LON', coordText(p)]
        ] }
      });
    }

    function legRows(leg) {
      var rows = [['MODE', transitWord(leg.mode)]];
      if (leg.name && leg.mode !== 'WALK') rows.push(['LINE', leg.name]);
      if (leg.headsign) rows.push(['TOWARDS', leg.headsign]);
      if (leg.from_name) rows.push(['FROM', leg.from_name]);
      rows.push(['TO', leg.to_name || 'Your destination']);
      if (leg.depart) rows.push(['DEPARTS', formatClock(leg.depart)]);
      if (leg.arrive) rows.push(['ARRIVES', formatClock(leg.arrive)]);
      if (leg.stops) rows.push(['STOPS', String(leg.stops)]);
      if (leg.agency) rows.push(['OPERATOR', leg.agency]);
      if (leg.distance_m) rows.push(['DISTANCE', formatDistance(leg.distance_m)]);
      rows.push(['SOURCE', 'Transitous (MOTIS), operator timetables']);
      return rows;
    }

    function draw(route, points) {
      clearDrawing();
      if (!source()) return;
      var info = modeInfo(route.mode);
      if (route.mode === 'transit' && Array.isArray(route.legs) && route.legs.length) {
        route.legs.forEach(function (leg, i) {
          var walk = leg.mode === 'WALK';
          var name = walk ? 'Walk ' + formatDistance(leg.distance_m) + ' to ' +
            (leg.to_name || 'your destination')
            : transitWord(leg.mode) + ' ' + leg.name + (leg.headsign ? ' towards ' + leg.headsign : '');
          lineEntity('sdadir-leg-' + i, name, 'Transit leg', leg.geometry,
            walk ? '#d0d0d0' : (leg.color || info.color), walk, legRows(leg));
        });
      } else {
        var rows = [
          ['MODE', info.label],
          ['DISTANCE', formatDistance(route.distance_m)],
          ['TIME', formatDuration(route.duration_s)],
          ['STEPS', String((route.steps || []).length)]
        ];
        if (route.mode === 'hike') {
          var ex = route.extra || {};
          rows.push(['ASCENT', formatHeight(route.ascent_m)], ['DESCENT', formatHeight(route.descent_m)]);
          if (ex.hardest) rows.push(['HARDEST', ex.hardest]);
          if (ex.brouter_profile) rows.push(['PROFILE', ex.brouter_profile]);
          if (ex.walking_time && ex.walking_time.rule) rows.push(['TIME RULE', ex.walking_time.rule]);
        }
        rows.push(['SOURCE', route.attribution || OSRM_CREDIT]);
        lineEntity('sdadir-route', 'Route ' + info.words + ': ' + totalLine(route), 'Route',
          route.geometry, info.color, false, rows);
      }
      points.forEach(function (p, i) { stopEntity(i, points.length, p, info.color); });
      // Asked for, and then gone elsewhere while the router worked: the line waits there.
      var FL = global.SDAFlight;
      if (m.turn !== -1 && (!m.turn || !FL || !FL.holds || FL.holds(m.turn))) flyToRoute(route.geometry);
      if (viewer && viewer.scene && viewer.scene.requestRender) viewer.scene.requestRender();
    }

    function clearDrawing() {
      if (m.ds) m.ds.entities.removeAll();
      m.stepEntity = null;
      m.elevEntity = null;
    }

    function flyToRoute(line) {
      var b = bounds(line);
      if (!b || !viewer || !viewer.camera || !C) return;
      var canvas = viewer.scene && viewer.scene.canvas;
      var W = (canvas && canvas.clientWidth) || 1440;
      var H = (canvas && canvas.clientHeight) || 900;
      var r = frameRect(b, W, H, covered(W, H));
      try {
        if (C.Rectangle && C.Rectangle.fromDegrees) {
          viewer.camera.flyTo({ destination: C.Rectangle.fromDegrees(r.w, r.s, r.e, r.n), duration: 1.5 });
        } else {
          viewer.camera.flyTo({ destination: C.Cartesian3.fromDegrees((b.w + b.e) / 2,
            (b.s + b.n) / 2, 5000), duration: 1.5 });
        }
      } catch (e) { /* camera busy */ }
    }

    function showStep(step, i) {
      if (!step || !viewer || !C) return;
      if (m.ds) {
        if (m.stepEntity) m.ds.entities.remove(m.stepEntity);
        m.stepEntity = m.ds.entities.add({
          id: 'sdadir-step',
          name: 'Step ' + (i + 1) + ': ' + step.instruction,
          position: C.Cartesian3.fromDegrees(step.lon, step.lat),
          point: pointGraphics('#ffffff', 10),
          properties: { type: 'Route step', detail_rows: [
            ['STEP', String(i + 1)],
            ['DO', step.instruction],
            ['THEN', step.distance_m ? formatDistance(step.distance_m) : '--']
          ] }
        });
      }
      try {
        viewer.camera.flyTo({ destination: C.Cartesian3.fromDegrees(step.lon, step.lat, 700),
          duration: 1.2 });
      } catch (e) { /* camera busy */ }
      (m.stepItems || []).forEach(function (li, k) { li.className = 'sdadir-step' + (k === i ? ' on' : ''); });
    }

    // -- results --------------------------------------------------------

    function renderRoute(route) {
      m.totalEl.textContent = totalLine(route);
      var sub = [];
      if (route.mode === 'transit') {
        var legs = route.legs || [];
        if (legs.length && legs[0].depart) {
          sub.push('Leave ' + formatClock(legs[0].depart) + ', arrive ' +
            formatClock(legs[legs.length - 1].arrive));
        }
        var rides = legs.filter(function (l) { return l.mode !== 'WALK'; }).length;
        sub.push(rides ? (rides - 1) + ' change' + (rides - 1 === 1 ? '' : 's') : 'walking only');
      }
      if (route.note) sub.push(route.note);
      if (route.cached) sub.push('from the last hour\'s answer');
      m.subEl.textContent = sub.join('; ');
      renderLegs(route);
      renderHike(route);
      renderSteps(route.steps || []);
      m.creditEl.textContent = route.attribution || OSRM_CREDIT;
      showRouteWeather();
      m.gpxRow.style.display = route.geometry && route.geometry.length > 1 ? 'flex' : 'none';
    }

    // -- hike: climb, rule, elevation chart -----------------------------

    function renderHike(route) {
      var samples = route.mode === 'hike' ? elevationSamples(route) : [];
      m.samples = samples;
      if (route.mode !== 'hike') {
        m.hikeEl.style.display = 'none';
        return;
      }
      var lines = hikeLines(route, hikeStats(samples));
      m.hikeEl.style.display = 'block';
      m.elevEl.textContent = lines.climb + '\n' + lines.time + (lines.heights ? '\n' + lines.heights : '');
      m.ruleEl.textContent = lines.rule;
      m.chartEl.style.display = samples.length > 1 ? 'block' : 'none';
      drawChart(samples, null);
    }

    function drawChart(samples, mark) {
      var cv = m.chartEl;
      var g = cv && typeof cv.getContext === 'function' ? cv.getContext('2d') : null;
      var geo = chartPoints(samples, CHART_W, CHART_H);
      m.chartGeo = geo;
      if (!g || !geo) return;
      g.clearRect(0, 0, CHART_W, CHART_H);
      g.beginPath();
      g.moveTo(geo.pts[0][0], CHART_H);
      geo.pts.forEach(function (p) { g.lineTo(p[0], p[1]); });
      g.lineTo(geo.pts[geo.pts.length - 1][0], CHART_H);
      g.closePath();
      g.fillStyle = 'rgba(123,209,72,0.25)';
      g.fill();
      g.beginPath();
      geo.pts.forEach(function (p, i) { if (i) g.lineTo(p[0], p[1]); else g.moveTo(p[0], p[1]); });
      g.strokeStyle = '#7bd148';
      g.lineWidth = 1.5;
      g.stroke();
      if (mark) {
        var k = samples.indexOf(mark);
        if (k >= 0) {
          g.beginPath();
          g.moveTo(geo.pts[k][0], 0);
          g.lineTo(geo.pts[k][0], CHART_H);
          g.strokeStyle = '#ffffff';
          g.lineWidth = 1;
          g.stroke();
        }
      }
      g.fillStyle = '#8ab4f8';
      g.font = '9px monospace';
      g.fillText(formatHeight(geo.max), 4, 10);
      g.fillText(formatHeight(geo.min), 4, CHART_H - 3);
      g.fillText(formatDistance(geo.dist), CHART_W - 48, CHART_H - 3);
    }

    // Mark the point under a chart click on the route, saying what it is.
    function markAlong(d) {
      var s = nearestSample(m.samples, d);
      var line = m.route && m.route.geometry;
      if (!s || !line || !line[s.i]) return null;
      var p = line[s.i];
      drawChart(m.samples, s);
      m.chartInfoEl.textContent = formatDistance(s.d) + ' along: ' + formatHeight(s.h);
      if (m.ds && C && viewer) {
        if (m.elevEntity) m.ds.entities.remove(m.elevEntity);
        m.elevEntity = m.ds.entities.add({
          id: 'sdadir-elev',
          name: 'Hike point ' + formatDistance(s.d) + ' along, ' + formatHeight(s.h),
          position: C.Cartesian3.fromDegrees(p[0], p[1]),
          point: pointGraphics('#ffffff', 9),
          properties: { type: 'Hike profile point', detail_rows: [
            ['ALONG', formatDistance(s.d)],
            ['HEIGHT', formatHeight(s.h)],
            ['LAT, LON', coordText({ lon: p[0], lat: p[1] })],
            ['SOURCE', 'BRouter route heights (SRTM-based)']
          ] }
        });
        if (viewer.scene && viewer.scene.requestRender) viewer.scene.requestRender();
      }
      return s;
    }

    function chartClick(ev) {
      if (!m.chartGeo || !m.samples.length) return;
      var rect = m.chartEl.getBoundingClientRect();
      var x = isNum(ev.offsetX) ? ev.offsetX : (isNum(ev.clientX) ? ev.clientX - rect.left : NaN);
      if (!isNum(x) || !(rect.width > 0)) return;
      var frac = Math.max(0, Math.min(1, (x * CHART_W / rect.width - 4) / (CHART_W - 8)));
      markAlong(m.samples[0].d + frac * m.chartGeo.dist);
    }

    function saveGPX() {
      var text = routeGPX(m.route);
      if (!text) {
        setStatus('GPX needs Map tools on the page and a route.', true);
        return null;
      }
      var name = 'vantage-' + (m.route.mode || 'route') + '-' +
        Math.round(m.route.distance_m / 100) / 10 + 'km.gpx';
      try {
        if (global.Blob && global.URL && typeof global.URL.createObjectURL === 'function' &&
            global.document && typeof global.document.createElement === 'function') {
          var url = global.URL.createObjectURL(new global.Blob([text], { type: 'application/gpx+xml' }));
          var a = global.document.createElement('a');
          a.href = url;
          a.download = name;
          if (global.document.body) global.document.body.appendChild(a);
          if (typeof a.click === 'function') a.click();
          if (a.parentNode) a.parentNode.removeChild(a);
          global.setTimeout(function () { global.URL.revokeObjectURL(url); }, 1000);
          setStatus('Saved ' + name + '.');
        } else {
          setStatus('This browser cannot save files.', true);
        }
      } catch (e) {
        setStatus('The GPX file could not be saved.', true);
      }
      return text;
    }

    // Weather along the route (B6): the point forecast module samples the line
    // every 25 km at the time each place is passed. Additive and optional: with
    // no SDAPointForecast on the page the button never shows.
    function routeWeatherModule() {
      var pf = global.SDAPointForecast;
      return pf && typeof pf.routeWeather === 'function' ? pf : null;
    }

    function showRouteWeather() {
      if (!m.wxBtn) return;
      m.wxEl.replaceChildren();
      var pf = routeWeatherModule();
      if (pf && typeof pf.clearRoute === 'function') pf.clearRoute();
      m.wxBtn.style.display = m.route && pf && !m.isStatic ? '' : 'none';
    }

    function weatherAlongRoute() {
      var pf = routeWeatherModule();
      if (!pf || !m.route) return Promise.resolve(null);
      return pf.routeWeather(m.route, { mount: m.wxEl, depart: departIso() });
    }

    function renderLegs(route) {
      m.legsEl.replaceChildren();
      if (route.mode !== 'transit') return;
      (route.legs || []).forEach(function (leg) {
        var row = el('div', 'sdadir-leg');
        var walk = leg.mode === 'WALK';
        var chip = el('span', 'sdadir-chip', walk ? 'Walk' : leg.name || transitWord(leg.mode));
        chip.style.background = walk ? '#d0d0d0' : (leg.color || modeInfo('transit').color);
        var text = walk
          ? 'Walk ' + formatDistance(leg.distance_m) + ' to ' + (leg.to_name || 'your destination')
          : transitWord(leg.mode) + (leg.headsign ? ' towards ' + leg.headsign : '') +
            (leg.from_name ? ', from ' + leg.from_name : '') +
            (leg.stops ? ', ' + leg.stops + ' stop' + (leg.stops === 1 ? '' : 's') : '');
        var times = formatClock(leg.depart) + (leg.arrive ? '-' + formatClock(leg.arrive) : '');
        row.appendChild(chip);
        row.appendChild(el('span', null, text + (times ? ' (' + times + ')' : '')));
        m.legsEl.appendChild(row);
      });
    }

    function renderSteps(steps) {
      m.stepsEl.replaceChildren();
      m.stepItems = steps.map(function (step, i) {
        var li = el('li', 'sdadir-step');
        li.appendChild(el('span', 'n', String(i + 1)));
        li.appendChild(el('span', 't', step.instruction));
        li.appendChild(el('span', 'd', step.distance_m ? formatDistance(step.distance_m) : ''));
        li.setAttribute('title', 'Fly to this step');
        li.addEventListener('click', function () { showStep(step, i); });
        m.stepsEl.appendChild(li);
        return li;
      });
    }

    function clearResults() {
      m.route = null;
      if (m.totalEl) {
        m.totalEl.textContent = '';
        m.subEl.textContent = '';
        m.legsEl.replaceChildren();
        m.stepsEl.replaceChildren();
        m.creditEl.textContent = '';
        m.hikeEl.style.display = 'none';
        m.gpxRow.style.display = 'none';
        m.chartInfoEl.textContent = '';
      }
      showRouteWeather();
      m.stepItems = [];
      m.samples = [];
      m.chartGeo = null;
    }

    function errorText(res) {
      return res.json().then(function (body) {
        var d = body && body.detail;
        if (typeof d === 'string' && d) return d;
        if (Array.isArray(d)) return 'Those points are not a valid request.';
        return 'Directions failed (HTTP ' + res.status + ').';
      }, function () { return 'Directions failed (HTTP ' + res.status + ').'; });
    }

    function departIso() {
      var v = m.departEl ? String(m.departEl.value || '').trim() : '';
      if (!v) return null;
      var t = Date.parse(v);
      return isFinite(t) ? new Date(t).toISOString() : null;
    }

    function go() {
      if (m.isStatic) { setStatus(STATIC_LINE, true); return Promise.resolve(null); }
      var seq = ++m.seq;
      m.turn = global.SDAFlight && global.SDAFlight.turn ? global.SDAFlight.turn() : 0;
      var filled = m.stops.filter(function (s) { return String(s.input.value || '').trim(); });
      if (filled.length < 2) {
        setStatus('Give a start and an end.', true);
        return Promise.resolve(null);
      }
      setStatus('Finding places...');
      return Promise.all(filled.map(resolve)).then(function (points) {
        if (seq !== m.seq) return null;
        var mode = m.mode;
        setStatus('Asking the free router for a route ' + modeInfo(mode).words + '...');
        var body = { mode: mode, points: points.map(function (p) { return [p.lon, p.lat]; }) };
        var depart = mode === 'transit' ? departIso() : null;
        if (depart) body.depart = depart;
        if (mode === 'hike') {
          body.profile = m.profileEl.value || HIKE_PROFILES[0].id;
          body.fitness = Number(m.fitnessEl.value) || 25;
        }
        return global.fetch(m.api + '/api/directions', {
          method: 'POST', headers: { 'Content-Type': 'application/json' },
          body: JSON.stringify(body)
        }).then(function (res) {
          if (seq !== m.seq) return null;
          if (!res.ok) {
            return errorText(res).then(function (msg) {
              if (seq !== m.seq) return null;
              clearResults();
              clearDrawing();
              setStatus(msg, true);
              return null;
            });
          }
          return res.json().then(function (route) {
            if (seq !== m.seq) return null;
            m.route = route;
            m.routePoints = points;
            setStatus('');
            renderRoute(route);
            draw(route, points);
            note('Directions ' + modeInfo(route.mode).words + ': ' + totalLine(route));
            return route;
          });
        }, function () {
          if (seq !== m.seq) return null;
          setStatus('The server did not answer; is it running?', true);
          return null;
        });
      }, function (err) {
        if (seq !== m.seq) return null;
        setStatus(err && err.message ? err.message : 'A place could not be found.', true);
        return null;
      });
    }

    // -- panel ----------------------------------------------------------

    function setMode(id) {
      m.mode = modeInfo(id).id;
      Object.keys(m.modeButtons).forEach(function (k) {
        m.modeButtons[k].className = 'mode-btn' + (k === m.mode ? ' active' : '');
      });
      if (m.departRow) m.departRow.style.display = m.mode === 'transit' ? 'flex' : 'none';
      if (m.hikeRow) m.hikeRow.style.display = m.mode === 'hike' ? 'flex' : 'none';
    }

    function select(options, value, title) {
      var s = el('select', 'sdadir-select');
      s.setAttribute('title', title);
      options.forEach(function (o) {
        var opt = el('option', null, o.label);
        opt.setAttribute('value', String(o.id));
        opt.value = String(o.id);
        s.appendChild(opt);
      });
      s.value = String(value);
      return s;
    }

    function placeholder(i, n) {
      return i === 0 ? 'From: place or lat, lon' : i === n - 1 ? 'To: place or lat, lon'
        : 'Stop: place or lat, lon';
    }

    function renderStops() {
      m.stopsEl.replaceChildren();
      var n = m.stops.length;
      m.stops.forEach(function (stop, i) {
        var row = el('div', 'sdadir-row');
        row.appendChild(el('span', 'sdadir-tag', letter(i)));
        stop.input.setAttribute('placeholder', placeholder(i, n));
        row.appendChild(stop.input);
        var centre = button('sdadir-small', 'Centre', 'Use map centre');
        centre.addEventListener('click', function () {
          var p = mapCentre();
          if (!p) { setStatus('The map centre is off the globe.', true); return; }
          p.name = 'Map centre ' + coordText(p);
          setStop(stop, p);
        });
        row.appendChild(centre);
        if (i > 0 && i < n - 1) {
          var drop = button('sdadir-small', 'x', 'Remove this stop');
          drop.addEventListener('click', function () {
            m.stops.splice(m.stops.indexOf(stop), 1);
            renderStops();
          });
          row.appendChild(drop);
        }
        m.stopsEl.appendChild(row);
      });
      if (m.addBtn) m.addBtn.disabled = n >= MAX_POINTS;
    }

    function newStop() {
      var input = el('input', 'sdadir-input');
      input.setAttribute('type', 'text');
      input.setAttribute('autocomplete', 'off');
      var stop = { input: input, point: null, text: '' };
      input.addEventListener('keydown', function (ev) {
        if (ev && ev.key === 'Enter') { if (ev.preventDefault) ev.preventDefault(); go(); }
      });
      return stop;
    }

    function buildPanel() {
      if (!ctx.mount || typeof ctx.mount.appendChild !== 'function') return;
      injectStyle();
      var root = el('div', 'panel');
      var body = el('div', 'panel-body');
      var modes = el('div', 'sdadir-row');
      MODES.forEach(function (mi) {
        var b = button('mode-btn', mi.label, 'Directions ' + mi.words);
        b.addEventListener('click', function () { setMode(mi.id); });
        m.modeButtons[mi.id] = b;
        modes.appendChild(b);
      });
      body.appendChild(modes);
      m.stopsEl = el('div');
      m.stops = [newStop(), newStop()];
      body.appendChild(m.stopsEl);

      var tools = el('div', 'sdadir-row');
      m.addBtn = button('sdadir-small', '+ Stop', 'Add a stop before the end (up to 10 places)');
      m.addBtn.addEventListener('click', function () {
        if (m.stops.length >= MAX_POINTS) return;
        m.stops.splice(m.stops.length - 1, 0, newStop());
        renderStops();
      });
      var swap = button('sdadir-small', 'Reverse', 'Swap start and end');
      swap.addEventListener('click', function () { m.stops.reverse(); renderStops(); });
      var clear = button('sdadir-small', 'Clear', 'Clear the route');
      clear.addEventListener('click', function () {
        m.seq++;
        m.stops = [newStop(), newStop()];
        renderStops();
        clearResults();
        clearDrawing();
        setStatus(START_LINE);
      });
      tools.appendChild(m.addBtn);
      tools.appendChild(swap);
      tools.appendChild(clear);
      body.appendChild(tools);

      m.departRow = el('div', 'sdadir-row');
      m.departRow.appendChild(el('span', 'sdadir-sub', 'Leave at'));
      m.departEl = el('input', 'sdadir-input');
      m.departEl.setAttribute('type', 'datetime-local');
      m.departEl.setAttribute('title', 'Empty means now');
      m.departRow.appendChild(m.departEl);
      body.appendChild(m.departRow);

      m.hikeRow = el('div', 'sdadir-row');
      m.profileEl = select(HIKE_PROFILES, HIKE_PROFILES[0].id,
        'BRouter profile: mountain paths (any SAC grade) or trekking (easier ways)');
      m.fitnessEl = select(FITNESS, 25, FITNESS_TITLE);
      m.hikeRow.appendChild(m.profileEl);
      m.hikeRow.appendChild(m.fitnessEl);
      body.appendChild(m.hikeRow);

      var goBtn = button('btn-action', 'GET DIRECTIONS', 'Route between the places above');
      goBtn.addEventListener('click', function () { go(); });
      body.appendChild(goBtn);
      m.statusEl = el('div', 'sdadir-status', m.isStatic ? STATIC_LINE : START_LINE);
      m.totalEl = el('div', 'sdadir-total');
      m.subEl = el('div', 'sdadir-sub');
      m.legsEl = el('div', 'sdadir-legs');
      m.hikeEl = el('div', 'sdadir-hike');
      m.elevEl = el('div', 'sdadir-elev');
      m.chartEl = el('canvas', 'sdadir-chart');
      m.chartEl.setAttribute('width', String(CHART_W));
      m.chartEl.setAttribute('height', String(CHART_H));
      m.chartEl.width = CHART_W;
      m.chartEl.height = CHART_H;
      m.chartEl.setAttribute('title', 'Elevation along the route: click to mark that point on the map');
      m.chartEl.addEventListener('click', chartClick);
      m.chartInfoEl = el('div', 'sdadir-sub');
      m.ruleEl = el('div', 'sdadir-rule');
      [m.elevEl, m.chartEl, m.chartInfoEl, m.ruleEl].forEach(function (x) { m.hikeEl.appendChild(x); });
      m.hikeEl.style.display = 'none';
      m.stepsEl = el('ol', 'sdadir-steps');
      m.gpxRow = el('div', 'sdadir-row');
      var gpxBtn = button('sdadir-small', 'Save GPX', 'Save this route as a GPX track for a GPS unit or another app');
      gpxBtn.addEventListener('click', function () { saveGPX(); });
      m.gpxRow.appendChild(gpxBtn);
      m.gpxRow.style.display = 'none';
      m.creditEl = el('div', 'sdadir-credit');
      m.wxBtn = button('btn-action', 'WEATHER ALONG THIS ROUTE',
        'Forecast every 25 km at the time you pass it');
      m.wxBtn.style.display = 'none';
      m.wxBtn.addEventListener('click', function () { weatherAlongRoute(); });
      m.wxEl = el('div', 'sdadir-weather');
      [m.statusEl, m.totalEl, m.subEl, m.legsEl, m.hikeEl, m.wxBtn, m.wxEl, m.stepsEl,
       m.gpxRow, m.creditEl]
        .forEach(function (x) { body.appendChild(x); });
      root.appendChild(el('h3', null, 'Directions'));
      root.appendChild(body);
      ctx.mount.appendChild(root);
      m.root = root;
      renderStops();
      setMode('drive');
    }

    function setPoint(which, p) {
      if (!p || !isNum(p.lat) || !isNum(p.lon)) return false;
      var stop = which === 'from' ? m.stops[0] : m.stops[m.stops.length - 1];
      setStop(stop, { lon: p.lon, lat: p.lat, name: p.name || '' });
      if (m.root && m.root.classList && m.root.classList.remove) m.root.classList.remove('collapsed');
      return true;
    }

    function setEnabled(on) {
      m.enabled = !!on;
      if (m.ds) m.ds.show = m.enabled;
    }

    // The route asked for comes back after a graphics loss (recover.js), drawn from what is here.
    if (global.SDARecover && global.SDARecover.unsaved) {
      global.SDARecover.unsaved('directions', function () {
        var typed = m.stops.map(function (s) { return String(s.input.value || ''); });
        if (!m.route && !typed.some(Boolean)) return null;
        return { what: 'the route', state: { mode: m.mode, typed: typed, route: m.route || null, points: m.routePoints || [] } };
      }, function (s) {
        if (m.mode !== s.mode) setMode(s.mode);
        while (m.stops.length < Math.min(s.typed.length, MAX_POINTS)) m.stops.splice(m.stops.length - 1, 0, newStop());
        renderStops();
        s.typed.forEach(function (t, i) { if (m.stops[i]) m.stops[i].input.value = t; });
        if (!s.route || !s.points.length) return;
        m.turn = -1; // drawn where it is: the view comes back on its own
        m.route = s.route;
        m.routePoints = s.points;
        setStatus('');
        renderRoute(s.route);
        draw(s.route, s.points);
      });
    }

    function destroy() {
      m.seq++;
      if (m.ds && viewer) { try { viewer.dataSources.remove(m.ds, true); } catch (e) { /* gone */ } }
      m.ds = null;
      if (m.root && m.root.parentNode) m.root.parentNode.removeChild(m.root);
    }

    buildPanel();

    return {
      go: go, setMode: setMode, setPoint: setPoint, setEnabled: setEnabled, destroy: destroy,
      showStep: function (i) {
        var steps = m.route && m.route.steps ? m.route.steps : [];
        showStep(steps[i], i);
      },
      route: function () { return m.route; },
      markAlong: markAlong,
      gpx: function () { return routeGPX(m.route); },
      saveGPX: saveGPX,
      weatherAlongRoute: weatherAlongRoute,
      state: m
    };
  }

  var current = null;

  function init(ctx) {
    try {
      if (!ctx) return false;
      if (current) current.destroy();
      current = createModule(ctx);
      return true;
    } catch (err) {
      return false;
    }
  }

  global.SDADirections = {
    init: init,
    setEnabled: function (on) { if (current) current.setEnabled(on); },
    setFrom: function (p) { return current ? current.setPoint('from', p) : false; },
    setTo: function (p) { return current ? current.setPoint('to', p) : false; },
    setMode: function (id) { if (current) current.setMode(id); },
    go: function () { return current ? current.go() : Promise.resolve(null); },
    showStep: function (i) { if (current) current.showStep(i); },
    markAlong: function (d) { return current ? current.markAlong(d) : null; },
    gpx: function () { return current ? current.gpx() : null; },
    weatherAlongRoute: function () {
      return current ? current.weatherAlongRoute() : Promise.resolve(null);
    },
    _state: function () { return current ? current.state : null; },
    MODES: MODES,
    STATIC_LINE: STATIC_LINE,
    formatDuration: formatDuration,
    formatDistance: formatDistance,
    formatClock: formatClock,
    transitWord: transitWord,
    totalLine: totalLine,
    parsePoint: parsePoint,
    shortName: shortName,
    bounds: bounds,
    frameRect: frameRect,
    formatHeight: formatHeight,
    elevationSamples: elevationSamples,
    chartPoints: chartPoints,
    nearestSample: nearestSample,
    hikeLines: hikeLines,
    routeGPX: routeGPX,
    HIKE_PROFILES: HIKE_PROFILES,
    FITNESS: FITNESS
  };
})(typeof window !== 'undefined' ? window : this);
