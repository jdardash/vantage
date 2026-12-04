// Conjunction heatmap on the WorldView globe: where in the sky the screened
// close approaches happen, as a smooth heat field weighted by collision
// probability, so a cluster of 1e-4 events reads hotter than a crowd of 1e-9s.
//
// Data: nothing is fetched. The field is built from the events the page already
// holds (ctx.getConjunctions(): the ANALYZE CONJUNCTIONS screen, or the live
// screen when static/js/conjlive.js is on the page). Each event is placed at the
// primary's sub-satellite point at TCA (primary_lat / primary_lon from
// /api/conjunction-globe-data). Events with no position are counted and skipped.
//
// Donor (reuse first, MIT): cesabici-bit/satguard, https://github.com/cesabici-bit/satguard,
// commit 07a86ce, web/src/utils/heatmap.ts (makeKernel, heatColor,
// renderHeatmapCanvas): the Gaussian kernel (radius 40 px, sigma = radius / 2.5), the five
// stop colour ramp, the 1024x512 equirectangular accumulator that wraps across
// the antimeridian, the normalisation to the hottest texel and the 0.05
// transparency floor, and the Pc weight max(0.3, min(1, (log10 Pc + 8) / 5)).
// MIT License, Copyright (c) 2026 Genius Lab. Extended here: events without a Pc
// are weighted by their risk class instead of being treated as Pc 1e-8, and the
// kernel is widened by 1 / cos(latitude) so each splat stays round on the globe
// rather than squeezed near the poles, where sun-synchronous traffic meets.
//
// Click: the field is one Rectangle entity marked sdaBackground (the page's click
// handler looks under it first, so a satellite or a marker beneath still opens
// its own card) with an sdaPick that names the events within 500 km of the click.
//
// Frames: geodetic degrees only, display use. Text is only ever set with
// textContent.

(function (global) {
  'use strict';

  var PANEL_TITLE = 'Conjunction heatmap';
  var STYLE_ID = 'sdaconjheat-style';
  var W = 1024;
  var H = 512;
  var KERNEL_RADIUS_PX = 40;      // about 14 degrees at this resolution (satguard)
  var MAX_RX_PX = 256;            // the widest a splat may grow near the poles
  var FLOOR = 0.05;               // below this share of the hottest texel: transparent
  var CHECK_MS = 5000;
  var PICK_RADIUS_KM = 500;
  var R_EARTH_KM = 6371.0;
  var NAME = 'Conjunction heat';

  var RISK_WEIGHT = { CRITICAL: 1.0, HIGH: 0.8, MODERATE: 0.55, LOW: 0.35, NEGLIGIBLE: 0.2 };
  var RISK_ORDER = { CRITICAL: 4, HIGH: 3, MODERATE: 2, LOW: 1, NEGLIGIBLE: 0 };

  var CSS = [
    '.sdaconjheat-row{display:flex;align-items:center;gap:6px;margin:4px 0;font-size:10px;}',
    '.sdaconjheat-status{font-size:9px;color:var(--hud-dim,#8aa);margin-top:4px;line-height:1.4;}',
    '.sdaconjheat-ramp{height:8px;border-radius:2px;margin-top:6px;background:linear-gradient(90deg,',
    'rgba(0,0,180,0.8),rgba(0,220,255,0.9),rgba(255,255,100,0.9),rgba(255,100,0,0.95),',
    'rgba(255,40,60,0.96));}',
    '.sdaconjheat-scale{display:flex;justify-content:space-between;font-size:8px;',
    'color:var(--hud-dim,#8aa);letter-spacing:1px;}',
    '.sdaconjheat-credit{font-size:8px;color:var(--hud-dim,#8aa);margin-top:4px;}'
  ].join('');

  // ---------------------------------------------------------------------
  // Pure helpers (exported for tests/test_globe_conjheat.py)
  // ---------------------------------------------------------------------

  function isNum(v) { return typeof v === 'number' && isFinite(v); }

  function round4(v) { return Math.round(v * 1e4) / 1e4; }

  function riskOf(event) {
    var r = event && typeof event.risk === 'string' ? event.risk.toUpperCase() : '';
    return RISK_ORDER.hasOwnProperty(r) ? r : '';
  }

  // Pc on a log scale when there is one (0 gives the floor), else the risk class.
  function weightOf(event) {
    var pc = event ? event.pc : null;
    if (isNum(pc)) {
      if (pc <= 0) return 0.3;
      return round4(Math.max(0.3, Math.min(1.0, (Math.log(pc) / Math.LN10 + 8) / 5)));
    }
    var r = riskOf(event);
    return r ? RISK_WEIGHT[r] : 0.2;
  }

  function wrapLon(lon) {
    var l = ((lon + 180) % 360 + 360) % 360 - 180;
    return l === -180 && lon > 0 ? 180 : l;
  }

  function points(events) {
    var out = [];
    (events || []).forEach(function (e) {
      if (!e || !isNum(e.primary_lat) || !isNum(e.primary_lon)) return;
      if (e.primary_lat < -90 || e.primary_lat > 90) return;
      out.push({ lon: wrapLon(e.primary_lon), lat: e.primary_lat, w: weightOf(e) });
    });
    return out;
  }

  // Equirectangular: (-180, 90) is the top-left corner, (180, -90) the bottom-right.
  function toPixel(lon, lat, width, height) {
    return [(lon + 180) / 360 * width, (90 - lat) / 180 * height];
  }

  function haversineKm(lon1, lat1, lon2, lat2) {
    var rad = Math.PI / 180;
    var dLat = (lat2 - lat1) * rad;
    var dLon = (lon2 - lon1) * rad;
    var a = Math.sin(dLat / 2) * Math.sin(dLat / 2) +
      Math.cos(lat1 * rad) * Math.cos(lat2 * rad) * Math.sin(dLon / 2) * Math.sin(dLon / 2);
    return 2 * R_EARTH_KM * Math.asin(Math.min(1, Math.sqrt(a)));
  }

  // Positive when a is worse than b: higher Pc first, a missing Pc last, ties by risk.
  function worseThan(a, b) {
    var pa = isNum(a.pc) ? a.pc : -1;
    var pb = isNum(b.pc) ? b.pc : -1;
    if (pa !== pb) return pa > pb;
    var ra = RISK_ORDER[riskOf(a)] || 0;
    var rb = RISK_ORDER[riskOf(b)] || 0;
    return ra > rb;
  }

  function summaryAt(events, lon, lat, radiusKm) {
    var count = 0;
    var worst = null;
    (events || []).forEach(function (e) {
      if (!e || !isNum(e.primary_lat) || !isNum(e.primary_lon)) return;
      if (haversineKm(lon, lat, e.primary_lon, e.primary_lat) > radiusKm) return;
      count += 1;
      if (!worst || worseThan(e, worst)) worst = e;
    });
    return { count: count, worst: worst };
  }

  // satguard's five-stop ramp: transparent blue, cyan, yellow, orange, red.
  function heatColor(t) {
    var s;
    if (t < 0.2) {
      s = t / 0.2;
      return [0, 0, Math.round(s * 180), Math.round(s * 200)];
    }
    if (t < 0.4) {
      s = (t - 0.2) / 0.2;
      return [0, Math.round(s * 220), 180 + Math.round(s * 75), 200 + Math.round(s * 30)];
    }
    if (t < 0.6) {
      s = (t - 0.4) / 0.2;
      return [Math.round(s * 255), 220 + Math.round(s * 35), 255 - Math.round(s * 155), 230];
    }
    if (t < 0.8) {
      s = (t - 0.6) / 0.2;
      return [255, 255 - Math.round(s * 155), 100 - Math.round(s * 100), 230 + Math.round(s * 15)];
    }
    s = (Math.min(t, 1) - 0.8) / 0.2;
    return [255, 100 - Math.round(s * 60), Math.round(s * 60), 245];
  }

  // The accumulated field, width * height, each point's splat widened east-west
  // by 1 / cos(lat) so it covers the same ground distance in every direction.
  function accumulate(pts, width, height) {
    var acc = new Float32Array(width * height);
    var ry = Math.max(1, Math.round(KERNEL_RADIUS_PX * height / 512));
    var sigma = ry / 2.5;           // satguard's makeKernel
    var s2 = 2 * sigma * sigma;
    // The Gaussian is separable, so each splat is one column of north-south
    // factors times one row of east-west factors: two short exp() tables per
    // point instead of one exp() per texel.
    var ky = new Float32Array(2 * ry + 1);
    for (var j = -ry; j <= ry; j++) ky[j + ry] = Math.exp(-(j * j) / s2);
    pts.forEach(function (p) {
      var xy = toPixel(p.lon, p.lat, width, height);
      var cx = Math.round(xy[0]);
      var cy = Math.round(xy[1]);
      var c = Math.max(Math.cos(p.lat * Math.PI / 180), ry / MAX_RX_PX);
      var rx = Math.min(MAX_RX_PX, Math.ceil(ry / c), Math.floor(width / 2));
      var kx = new Float32Array(2 * rx + 1);
      for (var i = -rx; i <= rx; i++) kx[i + rx] = Math.exp(-(i * c) * (i * c) / s2) * p.w;
      for (var dy = -ry; dy <= ry; dy++) {
        var py = cy + dy;
        if (py < 0 || py >= height) continue;
        var row = py * width;
        var fy = ky[dy + ry];
        for (var dx = -rx; dx <= rx; dx++) {
          var px = cx + dx;
          if (px < 0) px += width;
          if (px >= width) px -= width;
          acc[row + px] += fy * kx[dx + rx];
        }
      }
    });
    return acc;
  }

  // RGBA bytes for the field, or null when nothing is hot.
  function rasterize(pts, width, height) {
    if (!pts.length) return null;
    var acc = accumulate(pts, width, height);
    var max = 0;
    for (var i = 0; i < acc.length; i++) if (acc[i] > max) max = acc[i];
    if (!(max > 0)) return null;
    var rgba = new Uint8ClampedArray(width * height * 4);
    for (var j = 0; j < acc.length; j++) {
      var t = acc[j] / max;
      if (t < FLOOR) continue;
      var c = heatColor(t);
      rgba[j * 4] = c[0];
      rgba[j * 4 + 1] = c[1];
      rgba[j * 4 + 2] = c[2];
      rgba[j * 4 + 3] = c[3];
    }
    return rgba;
  }

  function signature(events) {
    var list = events || [];
    if (!list.length) return '0';
    var live = global.SDAConjLive && typeof global.SDAConjLive.key === 'function'
      ? global.SDAConjLive.key : null;
    function k(e) {
      try { return live ? live(e) : String(e && e.tca); } catch (err) { return String(e && e.tca); }
    }
    return list.length + '|' + k(list[0]) + '|' + k(list[list.length - 1]);
  }

  function formatPc(p) {
    if (!isNum(p)) return 'none';
    return p === 0 ? '0' : p.toExponential(1);
  }

  function nameOf(e, which) {
    var n = e[which + '_name'];
    var id = e[which + '_norad_id'];
    if (id === undefined) id = e[which];
    if (typeof n === 'string' && n.trim()) return n.trim();
    return id !== undefined && id !== null ? 'NORAD ' + id : 'unknown';
  }

  function worstText(e) {
    if (!e) return 'none';
    var miss = isNum(e.miss_distance_km) ? e.miss_distance_km.toFixed(2) + ' km' : 'miss unknown';
    return nameOf(e, 'primary') + ' and ' + nameOf(e, 'secondary') + ', ' + miss + ', ' +
      (riskOf(e) || 'risk unknown');
  }

  function latLonText(lat, lon) {
    return Math.abs(lat).toFixed(1) + (lat >= 0 ? ' N, ' : ' S, ') +
      Math.abs(lon).toFixed(1) + (lon >= 0 ? ' E' : ' W');
  }

  function cardAt(events, lon, lat) {
    var s = summaryAt(events, lon, lat, PICK_RADIUS_KM);
    var rows = [
      ['Within 500 km', String(s.count)],
      ['Highest Pc', s.worst ? formatPc(s.worst.pc) : 'none'],
      ['Worst', worstText(s.worst)]
    ];
    if (s.worst && s.worst.tca) rows.push(['Worst TCA', String(s.worst.tca).replace('+00:00', 'Z')]);
    rows.push(['Position', latLonText(lat, lon)]);
    rows.push(['On the map', String(points(events).length) + ' events']);
    rows.push(['Weight', 'Pc on a log scale, else the risk class']);
    rows.push(['Placed at', 'the primary\'s ground point at TCA']);
    rows.push(['Source', 'this server\'s conjunction screen; kernel and ramp from satguard (MIT)']);
    return { name: NAME, type: 'Conjunction heatmap', rows: rows, summary: s };
  }

  // ---------------------------------------------------------------------
  // Page module
  // ---------------------------------------------------------------------

  function el(doc, tag, cls, text) {
    var e = doc.createElement(tag);
    if (cls) e.className = cls;
    if (text !== undefined) e.textContent = text;
    return e;
  }

  function createModule(ctx) {
    var C = global.Cesium;
    var viewer = ctx.viewer;
    var doc = global.document;
    var m = { enabled: false, entity: null, sig: null, timer: null, placed: 0, skipped: 0,
      root: null, statusEl: null, enableBox: null, runBtn: null };

    function events() {
      try { return typeof ctx.getConjunctions === 'function' ? (ctx.getConjunctions() || []) : []; }
      catch (e) { return []; }
    }

    function canvasFor(rgba) {
      var cv = doc.createElement('canvas');
      cv.width = W;
      cv.height = H;
      var g = cv.getContext('2d');
      var img = g.createImageData(W, H);
      img.data.set(rgba);
      g.putImageData(img, 0, 0);
      return cv;
    }

    function pickAt(pos) {
      var lat = null;
      var lon = null;
      try {
        var hit = pos ? viewer.camera.pickEllipsoid(pos, viewer.scene.globe.ellipsoid) : null;
        if (hit) {
          var g = C.Cartographic.fromCartesian(hit);
          lat = g.latitude * 180 / Math.PI;
          lon = g.longitude * 180 / Math.PI;
        }
      } catch (e) { lat = null; }
      var card;
      if (lat === null) {
        card = { name: NAME, type: 'Conjunction heatmap', rows: [
          ['On the map', String(m.placed) + ' events'],
          ['Weight', 'Pc on a log scale, else the risk class'],
          ['Source', 'this server\'s conjunction screen']] };
      } else {
        card = cardAt(events(), lon, lat);
        delete card.summary;
      }
      if (typeof ctx.showInfoCard === 'function') ctx.showInfoCard(card);
      return card;
    }

    function ensureEntity() {
      if (m.entity) return m.entity;
      var ent = viewer.entities.add({
        name: NAME,
        rectangle: {
          // Clamped to the ground: it sits on the terrain like imagery and
          // never parts from the surface when the view tilts.
          coordinates: C.Rectangle.fromDegrees(-180, -90, 180, 90),
          material: C.Color.TRANSPARENT
        },
        properties: { type: 'Conjunction heatmap' }
      });
      ent.sdaBackground = true;
      ent.sdaPick = pickAt;
      ent.show = false;
      m.entity = ent;
      return ent;
    }

    function removeEntity() {
      if (m.entity) {
        try { viewer.entities.remove(m.entity); } catch (e) { /* already gone */ }
        m.entity = null;
      }
    }

    function draw() {
      var list = events();
      var pts = points(list);
      m.placed = pts.length;
      m.skipped = list.length - pts.length;
      m.sig = signature(list);
      var rgba = rasterize(pts, W, H);
      if (!rgba) {
        removeEntity();
        setStatus();
        return 0;
      }
      var ent = ensureEntity();
      ent.rectangle.material = new C.ImageMaterialProperty({ image: canvasFor(rgba),
        transparent: true });
      ent.show = true;
      if (viewer.scene && typeof viewer.scene.requestRender === 'function') {
        viewer.scene.requestRender();
      }
      setStatus();
      return pts.length;
    }

    function check() {
      if (!m.enabled) return;
      if (signature(events()) !== m.sig) draw();
    }

    function setEnabled(on) {
      m.enabled = !!on;
      if (m.enableBox) m.enableBox.checked = m.enabled;
      if (m.enabled) {
        draw();
        if (!m.timer) m.timer = global.setInterval(check, CHECK_MS);
      } else {
        removeEntity();
        m.sig = null;
        if (m.timer) { global.clearInterval(m.timer); m.timer = null; }
      }
      setStatus();
    }

    function setStatus() {
      if (!m.statusEl) return;
      var text;
      if (!m.enabled) {
        text = 'Off. Shows where the screened close approaches happen, hotter where Pc is higher.';
      } else if (!m.placed && !m.skipped) {
        text = 'No conjunctions screened yet. Press ANALYZE CONJUNCTIONS, or wait for the live ' +
          'screen; the map redraws on its own.';
      } else if (!m.placed) {
        text = m.skipped + ' conjunctions, none with a position at TCA to place on the map.';
      } else {
        text = m.placed + ' conjunctions placed at the primary\'s ground point at TCA' +
          (m.skipped ? ', ' + m.skipped + ' without a position skipped' : '') +
          '. Colour is relative to the hottest spot. Click the heat for what is under it.';
      }
      m.statusEl.textContent = text;
      if (m.runBtn) m.runBtn.style.display = m.enabled && !m.placed ? '' : 'none';
    }

    function runScreen() {
      var btn = doc.getElementById ? doc.getElementById('btn-analyze') : null;
      if (btn && typeof btn.click === 'function') btn.click();
      else if (typeof ctx.addIntelItem === 'function') {
        ctx.addIntelItem('Conjunction heatmap: the page has no conjunction screen to start.');
      }
    }

    function buildPanel() {
      var root = el(doc, 'div', 'panel sdaconjheat');
      var h = el(doc, 'h3', '', PANEL_TITLE);
      root.appendChild(h);
      var body = el(doc, 'div', 'panel-body');
      root.appendChild(body);

      var r1 = el(doc, 'div', 'sdaconjheat-row');
      var lab = el(doc, 'label', '');
      var box = el(doc, 'input', '');
      box.type = 'checkbox';
      box.checked = m.enabled;
      box.addEventListener('change', function () { setEnabled(!!box.checked); });
      lab.appendChild(box);
      lab.appendChild(el(doc, 'span', '', 'Show conjunction heat'));
      r1.appendChild(lab);
      body.appendChild(r1);
      m.enableBox = box;

      body.appendChild(el(doc, 'div', 'sdaconjheat-ramp'));
      var scale = el(doc, 'div', 'sdaconjheat-scale');
      scale.appendChild(el(doc, 'span', '', 'FEW / LOW PC'));
      scale.appendChild(el(doc, 'span', '', 'MANY / HIGH PC'));
      body.appendChild(scale);

      m.statusEl = el(doc, 'div', 'sdaconjheat-status', '');
      body.appendChild(m.statusEl);

      var run = el(doc, 'button', 'btn-action', 'ANALYZE CONJUNCTIONS');
      run.style.display = 'none';
      run.style.marginTop = '6px';
      run.addEventListener('click', runScreen);
      body.appendChild(run);
      m.runBtn = run;

      body.appendChild(el(doc, 'div', 'sdaconjheat-credit',
        'Kernel and colour ramp adapted from satguard (MIT).'));
      return root;
    }

    if (doc && doc.getElementById && !doc.getElementById(STYLE_ID)) {
      var s = doc.createElement('style');
      s.id = STYLE_ID;
      s.textContent = CSS;
      (doc.head || doc.body).appendChild(s);
    }
    m.root = buildPanel();
    setStatus();

    m.setEnabled = setEnabled;
    m.check = check;
    m.draw = draw;
    m.pickAt = pickAt;
    m.state = function () {
      return { enabled: m.enabled, placed: m.placed, skipped: m.skipped, sig: m.sig,
        drawn: !!(m.entity && m.entity.show) };
    };
    return m;
  }

  var current = null;

  function init(ctx) {
    try {
      if (!ctx || !ctx.mount || typeof ctx.mount.appendChild !== 'function') return false;
      if (!ctx.viewer || !global.Cesium) return false;
      current = createModule(ctx);
      ctx.mount.appendChild(current.root);
      return true;
    } catch (err) {
      if (ctx && typeof ctx.addIntelItem === 'function') {
        ctx.addIntelItem('Conjunction heatmap did not start: ' + err.message);
      }
      return false;
    }
  }

  global.SDAConjHeat = {
    init: init,
    setEnabled: function (on) { if (current) current.setEnabled(on); },
    isEnabled: function () { return !!(current && current.enabled); },
    state: function () { return current ? current.state() : null; },
    entity: function () { return current ? current.entity : null; },
    _check: function () { if (current) current.check(); },
    weightOf: weightOf,
    points: points,
    toPixel: toPixel,
    summaryAt: summaryAt,
    haversineKm: haversineKm,
    heatColor: heatColor,
    rasterize: rasterize,
    signature: signature,
    cardAt: cardAt,
    W: W,
    H: H
  };
})(typeof window !== 'undefined' ? window : this);
