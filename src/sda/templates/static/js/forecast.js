// A 16-day temperature and rain forecast over the WorldView globe, the free
// counterpart of Google Earth's 15-day weather overlay.
//
// GET /api/weather/forecast (sda/routes/forecast.py) answers one Open-Meteo
// grid of at most 12 by 8 cells over the view, at 6-hour steps (00, 06, 12
// and 18 UTC) for 16 days. The cells are one GroundPrimitive of rectangles
// (a Primitive where GroundPrimitive is missing) whose per-instance colours
// are rewritten when the step changes, so the slider and PLAY never rebuild
// geometry. Each cell carries its temperature or rain as a label.
//
// Colours: temperature on a blue-to-red scale from -30 C to 45 C, eleven
// stops of Google's Turbo colormap between 0.1 and 0.95 (its near-black ends
// vanish over night imagery); values beyond the ends take the end colour.
// Rain is one blue whose opacity grows with the millimetres in the six hours
// after the step, clear below 0.1 mm.
//
// A click on a cell opens a card (ctx.showInfoCard) with the step's values,
// the 16-day range and rain total, and draws that point's whole series as a
// small chart in the panel: temperature line, rain bars, a mark at the step.
// Cells are drawn under everything (id.sdaBackground), so a ship or aircraft
// inside one still answers its own click.
//
//   SDAForecast.tempColour(c) -> [r, g, b]        SDAForecast.rainAlpha(mm) -> 0..0.85
//   SDAForecast.stepNear(times, ms) -> index      SDAForecast.pointCard(point, data, step)
//   SDAForecast.setEnabled(on) / setMode('temp' | 'rain') / setStep(i) / play(on)
//
// The static demo build has no /api routes; there the panel says so and asks
// nothing. Text is only ever set with textContent. Geodetic degrees only.
(function (global) {
  'use strict';

  var PANEL_TITLE = '16-day forecast';
  var STYLE_ID = 'sda-forecast-style';
  var TEMP_MIN = -30;
  var TEMP_MAX = 45;
  // Turbo (Anton Mikhailov, Google LLC, Apache-2.0; his polynomial fit) sampled
  // at 0.1 + 0.085 k for k = 0..10, spread evenly from -30 to 45 C.
  var TEMP_RAMP = [
    [73, 88, 221], [51, 148, 248], [37, 200, 214], [55, 237, 159], [104, 253, 108],
    [170, 246, 71], [229, 215, 48], [255, 166, 35], [252, 107, 26], [207, 50, 14],
    [155, 15, 0]
  ];
  var RAIN_RGB = [30, 110, 255];
  var RAIN_MIN_MM = 0.1;
  var RAIN_FULL_MM = 20;
  var RAIN_ALPHA_MIN = 0.2;
  var RAIN_ALPHA_MAX = 0.85;
  var TEMP_ALPHA = 0.6;
  var LABEL_LIFT_M = 150;
  var LABEL_EYE_OFFSET_M = -4000;
  var PLAY_MS = 450;
  var MOVE_DEBOUNCE_MS = 900;
  // limitBox: half the box spans 1.2 degrees per 111 km of camera height, 0.5 to 75.
  var VIEW_RADIUS_PER_DEG_HEIGHT = 1.2;
  var VIEW_MIN_RADIUS_DEG = 0.5;
  var VIEW_MAX_RADIUS_DEG = 75;
  var DEG = '\u00b0';
  var DAY_NAMES = ['Sun', 'Mon', 'Tue', 'Wed', 'Thu', 'Fri', 'Sat'];
  var MONTHS = ['Jan', 'Feb', 'Mar', 'Apr', 'May', 'Jun', 'Jul', 'Aug', 'Sep', 'Oct', 'Nov', 'Dec'];
  var CREDIT = 'Forecast: Open-Meteo.com (CC BY 4.0), best-match models (ECMWF IFS, GFS, ' +
    'ICON and national models). Temperature colours: Turbo (Google, Apache 2.0).';
  var STATIC_TEXT = 'The forecast needs the live server.';

  var current = null;
  var wanted = { on: false, mode: 'temp' };

  // ------------------------------------------------------------------ pure parts

  function isNum(v) { return typeof v === 'number' && isFinite(v); }

  function tempColour(c) {
    if (!isNum(c)) return null;
    var f = (Math.max(TEMP_MIN, Math.min(TEMP_MAX, c)) - TEMP_MIN) / (TEMP_MAX - TEMP_MIN);
    var x = f * (TEMP_RAMP.length - 1);
    var i = Math.min(TEMP_RAMP.length - 2, Math.floor(x));
    var t = x - i;
    var a = TEMP_RAMP[i], b = TEMP_RAMP[i + 1];
    return [0, 1, 2].map(function (k) { return Math.round(a[k] + (b[k] - a[k]) * t); });
  }

  function rainAlpha(mm) {
    if (!isNum(mm) || mm < RAIN_MIN_MM) return 0;
    var f = Math.sqrt(Math.min(mm, RAIN_FULL_MM) / RAIN_FULL_MM);
    return Math.round((RAIN_ALPHA_MIN + (RAIN_ALPHA_MAX - RAIN_ALPHA_MIN) * f) * 1000) / 1000;
  }

  // [r, g, b, alpha 0..1] for one cell, or null where the model gave no value.
  function cellColour(point, step, mode) {
    if (!point) return null;
    if (mode === 'rain') {
      var mm = point.p ? point.p[step] : null;
      if (!isNum(mm)) return null;
      return RAIN_RGB.concat([rainAlpha(mm)]);
    }
    var rgb = tempColour(point.t ? point.t[step] : null);
    return rgb ? rgb.concat([TEMP_ALPHA]) : null;
  }

  function cellLabel(point, step, mode) {
    if (!point) return '';
    if (mode === 'rain') {
      var mm = point.p ? point.p[step] : null;
      if (!isNum(mm) || mm < 0.5) return '';
      return mm >= 10 ? String(Math.round(mm)) : mm.toFixed(1);
    }
    var c = point.t ? point.t[step] : null;
    return isNum(c) ? Math.round(c) + DEG : '';
  }

  function parseTime(iso) {
    var text = String(iso || '');
    var ms = Date.parse(/Z$/.test(text) ? text : text + 'Z');
    return isFinite(ms) ? ms : null;
  }

  function stepNear(times, ms) {
    if (!times || !times.length) return 0;
    var best = 0, bestGap = Infinity;
    for (var i = 0; i < times.length; i++) {
      var t = parseTime(times[i]);
      if (t === null) continue;
      var gap = Math.abs(t - ms);
      if (gap < bestGap) { best = i; bestGap = gap; }
    }
    return best;
  }

  function two(n) { return n < 10 ? '0' + n : String(n); }

  function stepLabel(iso) {
    var ms = parseTime(iso);
    if (ms === null) return '--';
    var d = new Date(ms);
    return DAY_NAMES[d.getUTCDay()] + ' ' + d.getUTCDate() + ' ' + MONTHS[d.getUTCMonth()] + ' ' +
      two(d.getUTCHours()) + ':00 UTC';
  }

  function dayOf(times, step) {
    var first = parseTime(times && times[0]);
    var t = parseTime(times && times[step]);
    if (first === null || t === null) return null;
    return Math.floor((t - first) / 86400000) + 1;
  }

  function fmtLatLon(lat, lon) {
    return Math.abs(lat).toFixed(2) + (lat >= 0 ? ' N, ' : ' S, ') +
      Math.abs(lon).toFixed(2) + (lon >= 0 ? ' E' : ' W');
  }

  function stats(point) {
    var ts = (point.t || []).filter(isNum);
    var ps = (point.p || []).filter(isNum);
    return {
      tMin: ts.length ? Math.min.apply(null, ts) : null,
      tMax: ts.length ? Math.max.apply(null, ts) : null,
      rain: ps.length ? Math.round(ps.reduce(function (a, b) { return a + b; }, 0) * 10) / 10 : null,
      pMax: ps.length ? Math.max.apply(null, ps) : 0
    };
  }

  function pointCard(point, data, step) {
    var times = (data && data.times) || [];
    var s = stats(point);
    var t = point.t ? point.t[step] : null;
    var p = point.p ? point.p[step] : null;
    var rows = [
      ['TIME', stepLabel(times[step]) + (dayOf(times, step) ? ' (day ' + dayOf(times, step) +
        ' of 16)' : '')],
      ['TEMPERATURE', isNum(t) ? t.toFixed(1) + ' ' + DEG + 'C' : 'no value from the model'],
      ['RAIN, NEXT 6 H', isNum(p) ? p.toFixed(1) + ' mm' : 'no value for this window'],
      ['16-DAY RANGE', isNum(s.tMin) ? s.tMin.toFixed(1) + ' to ' + s.tMax.toFixed(1) + ' ' + DEG + 'C'
        : null],
      ['16-DAY RAIN', isNum(s.rain) ? s.rain.toFixed(1) + ' mm' : null],
      ['CELL', (data && data.step_deg ? data.step_deg + DEG + ' around ' : '') +
        fmtLatLon(point.lat, point.lon)],
      ['MODEL ELEVATION', isNum(point.elevation_m) ? point.elevation_m + ' m' : null],
      ['SOURCE', (data && data.attribution) || 'Open-Meteo.com (CC BY 4.0)']
    ];
    var name = (isNum(t) ? Math.round(t) + ' ' + DEG + 'C' : 'Forecast') +
      (isNum(p) && p >= RAIN_MIN_MM ? ', ' + p.toFixed(1) + ' mm rain' : '') +
      ' at ' + fmtLatLon(point.lat, point.lon);
    return { name: name, type: 'Weather forecast', rows: rows };
  }

  function lonSpan(west, east) { return east >= west ? east - west : east + 360 - west; }

  function wrapLon(lon) { return ((lon + 180) % 360 + 360) % 360 - 180; }

  // A box (degrees) cut down to the ground a camera at heightM can usefully
  // show around (lat, lon): a tilted view's rectangle runs to the horizon and
  // would spread the 96 cells over half the planet.
  function limitBox(box, lat, lon, heightM) {
    if (!isNum(lat) || !isNum(lon) || !isNum(heightM)) return box;
    var r = Math.max(VIEW_MIN_RADIUS_DEG, Math.min(VIEW_MAX_RADIUS_DEG,
      heightM / 111000 * VIEW_RADIUS_PER_DEG_HEIGHT));
    var out = { south: box.south, west: box.west, north: box.north, east: box.east };
    if (box.north - box.south > 2 * r) {
      out.south = Math.max(-90, Math.max(box.south, lat - r));
      out.north = Math.min(90, Math.min(box.north, lat + r));
      if (out.north - out.south < 0.01) { out.south = Math.max(-90, lat - r); out.north = Math.min(90, lat + r); }
    }
    var rl = r / Math.max(0.2, Math.cos(lat * Math.PI / 180));
    if (rl < 180 && lonSpan(box.west, box.east) > 2 * rl) {
      out.west = wrapLon(lon - rl);
      out.east = wrapLon(lon + rl);
    }
    return out;
  }

  // The view as a south/west/north/east box in degrees, cut down by limitBox
  // around the ground at the screen centre; the whole globe when the camera
  // cannot say.
  function viewBox(viewer) {
    var C = global.Cesium;
    var d = 180 / Math.PI;
    var r = null;
    var ell = viewer.scene && viewer.scene.globe ? viewer.scene.globe.ellipsoid : undefined;
    try {
      r = viewer.camera.computeViewRectangle ? viewer.camera.computeViewRectangle(ell) : null;
    } catch (e) { r = null; }
    var box = (!r || !isNum(r.west) || !isNum(r.north))
      ? { south: -90, west: -180, north: 90, east: 180 }
      : { south: r.south * d, west: r.west * d, north: r.north * d, east: r.east * d };
    var centre = null;
    try {
      var canvas = viewer.scene.canvas;
      if (C && C.Cartesian2 && viewer.camera.pickEllipsoid && canvas) {
        var hit = viewer.camera.pickEllipsoid(new C.Cartesian2((canvas.clientWidth || canvas.width) / 2,
          (canvas.clientHeight || canvas.height) / 2), ell);
        if (hit) centre = C.Cartographic.fromCartesian(hit);
      }
    } catch (e) { centre = null; }
    var cam = viewer.camera.positionCartographic;
    if (!centre && cam) centre = cam;
    if (centre && cam) box = limitBox(box, centre.latitude * d, centre.longitude * d, cam.height);
    ['south', 'north'].forEach(function (k) { box[k] = Math.max(-90, Math.min(90, box[k])); });
    ['west', 'east'].forEach(function (k) { box[k] = Math.max(-180, Math.min(180, box[k])); });
    if (box.north - box.south < 0.01) box.north = Math.min(90, box.south + 0.01);
    var rounded = {};
    Object.keys(box).forEach(function (k) { rounded[k] = Math.round(box[k] * 1000) / 1000; });
    return rounded;
  }

  // ------------------------------------------------------------------ module

  function el(tag, cls, text) {
    var e = global.document.createElement(tag);
    if (cls) e.className = cls;
    if (text !== undefined && text !== null) e.textContent = String(text);
    return e;
  }

  var STYLE_CSS = [
    '.fcst-note { font-size: 9px; color: var(--hud-dim, #7a5500); margin-bottom: 5px; line-height: 1.4; }',
    '.fcst-row { display: flex; gap: 3px; margin-bottom: 5px; align-items: center; }',
    '.fcst-row .mode-btn { flex: 1; font-size: 8px; padding: 3px 2px; }',
    '.fcst-time { font-size: 10px; color: var(--hud-text, #ffb000); letter-spacing: 0.5px; }',
    '.fcst-range { width: 100%; margin: 0 0 4px 0; }',
    '.fcst-legend { height: 7px; border-radius: 2px; margin-top: 2px; }',
    '.fcst-ticks { display: flex; justify-content: space-between; font-size: 8px; ' +
      'color: var(--hud-dim, #7a5500); margin-bottom: 4px; }',
    '.fcst-status { font-size: 9px; color: var(--hud-text, #ffb000); min-height: 11px; line-height: 1.4; }',
    '.fcst-chart-head { font-size: 9px; color: var(--hud-text, #ffb000); margin-top: 5px; }',
    '.fcst-chart { width: 100%; height: 96px; display: block; margin-top: 3px; ' +
      'background: rgba(0,0,0,0.35); border: 1px solid rgba(255,176,0,0.25); }',
    '.fcst-credit { font-size: 8px; color: var(--hud-dim, #7a5500); opacity: 0.8; margin-top: 5px; line-height: 1.3; }'
  ].join('\n');

  function injectStyle() {
    var doc = global.document;
    if (!doc || !doc.head || (doc.getElementById && doc.getElementById(STYLE_ID))) return;
    var s = doc.createElement('style');
    s.id = STYLE_ID;
    s.textContent = STYLE_CSS;
    doc.head.appendChild(s);
  }

  function tempGradient() {
    return 'linear-gradient(to right, ' + TEMP_RAMP.map(function (c, i) {
      return 'rgb(' + c.join(',') + ') ' + Math.round(i * 100 / (TEMP_RAMP.length - 1)) + '%';
    }).join(', ') + ')';
  }

  function rainGradient() {
    return 'linear-gradient(to right, rgba(30,110,255,0) 0%, rgba(30,110,255,' + RAIN_ALPHA_MIN +
      ') 8%, rgba(30,110,255,' + RAIN_ALPHA_MAX + ') 100%)';
  }

  function createModule(ctx) {
    var viewer = ctx.viewer;
    var scene = viewer.scene;
    var C = global.Cesium;
    var m = {
      on: false, mode: wanted.mode, data: null, step: 0, playing: false, timer: null,
      prim: null, ids: [], labels: null, applied: null, selected: null, status: '',
      seq: 0, moveTimer: null, destroyed: false, ground: false
    };
    var ui = {};
    var unhook = [];

    function setStatus(text) {
      m.status = text || '';
      if (ui.status) ui.status.textContent = m.status;
    }

    function setPressed(btn, on) {
      if (!btn) return;
      btn.classList.toggle('active', !!on);
      btn.setAttribute('aria-pressed', on ? 'true' : 'false');
    }

    function button(label, title, fn) {
      var b = el('button', 'mode-btn', label);
      b.setAttribute('type', 'button');
      if (title) b.setAttribute('title', title);
      b.addEventListener('click', fn);
      return b;
    }

    // -------- drawing

    function colourValue(rgba) {
      var col = rgba
        ? (C.Color.fromBytes ? C.Color.fromBytes(rgba[0], rgba[1], rgba[2], Math.round(rgba[3] * 255))
          : new C.Color(rgba[0] / 255, rgba[1] / 255, rgba[2] / 255, rgba[3]))
        : (C.Color.TRANSPARENT || new C.Color(0, 0, 0, 0));
      return col;
    }

    function removeCells() {
      if (m.prim) {
        try {
          if (m.ground && scene.groundPrimitives) scene.groundPrimitives.remove(m.prim);
          else scene.primitives.remove(m.prim);
        } catch (e) { /* gone */ }
      }
      if (m.labels) { try { scene.primitives.remove(m.labels); } catch (e) { /* gone */ } }
      m.prim = null;
      m.labels = null;
      m.ids = [];
      m.applied = null;
    }

    function cellPick(index) {
      return {
        type: 'forecast-cell',
        index: index,
        sdaBackground: true,
        sdaPick: function () { pick(index); }
      };
    }

    function drawCells() {
      removeCells();
      var data = m.data;
      if (!m.on || !data || !data.points || !data.points.length) return;
      if (!C.GeometryInstance || !C.RectangleGeometry || !C.Rectangle ||
          !C.PerInstanceColorAppearance || !C.ColorGeometryInstanceAttribute) {
        setStatus('This Cesium build cannot draw the forecast cells.');
        return;
      }
      var half = (data.step_deg || 1) / 2;
      var instances = [];
      data.points.forEach(function (p, i) {
        var id = cellPick(i);
        m.ids.push(id);
        var south = Math.max(-90, p.lat - half), north = Math.min(90, p.lat + half);
        var west = p.lon - half, east = p.lon + half;
        if (west < -180) west += 360;
        if (east > 180) east -= 360;
        instances.push(new C.GeometryInstance({
          geometry: new C.RectangleGeometry({
            rectangle: C.Rectangle.fromDegrees(west, south, east, north),
            vertexFormat: C.PerInstanceColorAppearance.VERTEX_FORMAT
          }),
          id: id,
          attributes: { color: C.ColorGeometryInstanceAttribute.fromColor(colourValue(
            cellColour(p, m.step, m.mode))) }
        }));
      });
      var opts = {
        geometryInstances: instances,
        appearance: new C.PerInstanceColorAppearance({ flat: true, translucent: true }),
        releaseGeometryInstances: false,
        asynchronous: true
      };
      m.ground = !!(C.GroundPrimitive && scene.groundPrimitives);
      m.prim = m.ground ? scene.groundPrimitives.add(new C.GroundPrimitive(opts))
        : scene.primitives.add(new C.Primitive(opts));
      m.applied = m.step + ':' + m.mode;
      if (C.LabelCollection) {
        m.labels = scene.primitives.add(new C.LabelCollection({ scene: scene }));
        data.points.forEach(function (p, i) {
          // At the model's ground height and pulled toward the eye, so the
          // terrain does not cut the text while the globe still hides the far side.
          var spec = {
            position: C.Cartesian3.fromDegrees(p.lon, p.lat,
              (isNum(p.elevation_m) ? Math.max(0, p.elevation_m) : 0) + LABEL_LIFT_M),
            text: cellLabel(p, m.step, m.mode),
            font: '600 13px sans-serif',
            fillColor: C.Color.WHITE,
            outlineColor: C.Color.BLACK,
            outlineWidth: 3,
            showBackground: true,
            backgroundColor: C.Color.BLACK.withAlpha(0.45),
            id: m.ids[i]
          };
          if (C.LabelStyle) spec.style = C.LabelStyle.FILL_AND_OUTLINE;
          if (C.HorizontalOrigin) spec.horizontalOrigin = C.HorizontalOrigin.CENTER;
          if (C.VerticalOrigin) spec.verticalOrigin = C.VerticalOrigin.CENTER;
          spec.eyeOffset = new C.Cartesian3(0, 0, LABEL_EYE_OFFSET_M);
          m.labels.add(spec);
        });
      }
      if (scene.requestRender) scene.requestRender();
    }

    // Per-instance colours can be written only once the primitive is ready,
    // so a step change is applied on the next frame that finds it so.
    function applyColours() {
      var key = m.step + ':' + m.mode;
      if (!m.prim || !m.data || m.applied === key || !m.prim.ready) return false;
      var data = m.data;
      for (var i = 0; i < m.ids.length; i++) {
        var attrs = null;
        try { attrs = m.prim.getGeometryInstanceAttributes(m.ids[i]); } catch (e) { attrs = null; }
        if (!attrs) continue;
        attrs.color = C.ColorGeometryInstanceAttribute.toValue(
          colourValue(cellColour(data.points[i], m.step, m.mode)), attrs.color);
      }
      if (m.labels && m.labels.length !== undefined) {
        for (var j = 0; j < m.labels.length; j++) {
          var lab = m.labels.get(j);
          if (lab) lab.text = cellLabel(data.points[j], m.step, m.mode);
        }
      }
      m.applied = key;
      return true;
    }

    function onFrame() {
      if (applyColours() && scene.requestRender) scene.requestRender();
    }

    // -------- chart

    function drawChart() {
      var canvas = ui.chart;
      var point = m.data && m.selected !== null ? m.data.points[m.selected] : null;
      if (!canvas) return false;
      canvas.style.display = point ? 'block' : 'none';
      if (ui.chartHead) {
        ui.chartHead.textContent = point ? 'Point ' + fmtLatLon(point.lat, point.lon) +
          ': temperature (line) and rain per 6 h (bars)' : '';
      }
      if (!point || typeof canvas.getContext !== 'function') return false;
      var g = canvas.getContext('2d');
      if (!g) return false;
      var w = canvas.width = 300, h = canvas.height = 110;
      var pad = { l: 26, r: 22, t: 8, b: 16 };
      var n = (point.t || []).length;
      if (!n) return false;
      var s = stats(point);
      var tMin = isNum(s.tMin) ? Math.floor(s.tMin - 1) : 0;
      var tMax = isNum(s.tMax) ? Math.ceil(s.tMax + 1) : 1;
      var pTop = Math.max(5, Math.ceil(s.pMax));
      var x = function (i) { return pad.l + (w - pad.l - pad.r) * i / Math.max(1, n - 1); };
      var yT = function (v) { return pad.t + (h - pad.t - pad.b) * (1 - (v - tMin) / (tMax - tMin)); };
      var yP = function (v) { return pad.t + (h - pad.t - pad.b) * (1 - v / pTop); };
      g.clearRect(0, 0, w, h);
      g.font = '8px sans-serif';
      // day lines and labels
      g.strokeStyle = 'rgba(255,176,0,0.15)';
      g.fillStyle = 'rgba(255,176,0,0.7)';
      for (var d = 0; d < n; d += 4) {
        g.beginPath(); g.moveTo(x(d), pad.t); g.lineTo(x(d), h - pad.b); g.stroke();
        if ((d / 4) % 2 === 0) {
          var ms = parseTime(m.data.times[d]);
          if (ms !== null) g.fillText(String(new Date(ms).getUTCDate()), x(d) + 1, h - 5);
        }
      }
      // rain bars
      g.fillStyle = 'rgba(30,110,255,0.75)';
      var bw = Math.max(1, (w - pad.l - pad.r) / n - 0.5);
      (point.p || []).forEach(function (v, i) {
        if (isNum(v) && v > 0) g.fillRect(x(i), yP(v), bw, h - pad.b - yP(v));
      });
      // temperature line
      g.strokeStyle = '#ffb000';
      g.lineWidth = 1.5;
      g.beginPath();
      var started = false;
      (point.t || []).forEach(function (v, i) {
        if (!isNum(v)) { started = false; return; }
        if (!started) { g.moveTo(x(i), yT(v)); started = true; } else g.lineTo(x(i), yT(v));
      });
      g.stroke();
      // axes text
      g.fillStyle = '#ffb000';
      g.fillText(tMax + DEG, 2, pad.t + 6);
      g.fillText(tMin + DEG, 2, h - pad.b);
      g.fillStyle = 'rgb(120,170,255)';
      g.fillText(pTop + 'mm', w - pad.r + 1, pad.t + 6);
      // the step
      g.strokeStyle = '#ffffff';
      g.lineWidth = 1;
      g.beginPath(); g.moveTo(x(m.step), pad.t); g.lineTo(x(m.step), h - pad.b); g.stroke();
      return true;
    }

    // -------- interaction

    function pick(index) {
      if (!m.data || !m.data.points[index]) return null;
      m.selected = index;
      var card = pointCard(m.data.points[index], m.data, m.step);
      if (ctx.showInfoCard) ctx.showInfoCard(card);
      drawChart();
      return card;
    }

    function showTime() {
      var times = m.data ? m.data.times : [];
      if (ui.time) {
        var day = dayOf(times, m.step);
        ui.time.textContent = times.length
          ? (day ? 'Day ' + day + ' of 16, ' : '') + stepLabel(times[m.step]) : '--';
      }
      if (ui.slider) {
        ui.slider.setAttribute('max', String(Math.max(0, times.length - 1)));
        ui.slider.value = String(m.step);
      }
    }

    function setStep(i) {
      var n = m.data && m.data.times ? m.data.times.length : 0;
      if (!n) return m.step;
      i = Math.max(0, Math.min(n - 1, Math.round(Number(i) || 0)));
      m.step = i;
      showTime();
      if (!applyColours() && scene.requestRender) scene.requestRender();
      drawChart();
      return m.step;
    }

    function play(on) {
      m.playing = !!on && !!(m.data && m.data.times && m.data.times.length);
      if (m.timer) { clearInterval(m.timer); m.timer = null; }
      if (m.playing) {
        m.timer = setInterval(function () {
          var n = m.data && m.data.times ? m.data.times.length : 0;
          if (!n || !m.on) { play(false); return; }
          setStep((m.step + 1) % n);
        }, PLAY_MS);
      }
      if (ui.play) {
        ui.play.textContent = m.playing ? 'PAUSE' : 'PLAY';
        setPressed(ui.play, m.playing);
      }
      return m.playing;
    }

    function showLegend() {
      if (!ui.legend) return;
      var rain = m.mode === 'rain';
      ui.legend.style.background = rain ? rainGradient() : tempGradient();
      ui.ticks.replaceChildren();
      (rain ? ['0.1', '1', '5', '10', '20+ mm / 6 h']
        : ['-30', '-15', '0', '15', '30', '45 ' + DEG + 'C']).forEach(function (t) {
        ui.ticks.appendChild(el('span', null, t));
      });
    }

    function setMode(mode) {
      m.mode = wanted.mode = mode === 'rain' ? 'rain' : 'temp';
      setPressed(ui.tempBtn, m.mode === 'temp');
      setPressed(ui.rainBtn, m.mode === 'rain');
      showLegend();
      if (!applyColours() && scene.requestRender) scene.requestRender();
      return m.mode;
    }

    // -------- data

    function load() {
      if (!m.on || m.destroyed) return Promise.resolve(null);
      if (ctx.isStatic) { setStatus(STATIC_TEXT); return Promise.resolve(null); }
      var box = viewBox(viewer);
      var seq = ++m.seq;
      var url = (ctx.api || '') + '/api/weather/forecast?south=' + box.south + '&west=' + box.west +
        '&north=' + box.north + '&east=' + box.east;
      setStatus('Loading the 16-day forecast for this view...');
      return global.fetch(url).then(function (r) {
        if (!r.ok) {
          return r.json().catch(function () { return {}; }).then(function (b) {
            throw new Error((b && typeof b.detail === 'string') ? b.detail : 'HTTP ' + r.status);
          });
        }
        return r.json();
      }).then(function (body) {
        if (seq !== m.seq || !m.on) return null;
        if (!body || !body.points || !body.points.length) {
          setStatus((body && body.error) || 'The forecast came back empty for this view.');
          return null;
        }
        var keepTime = m.data && m.data.times ? m.data.times[m.step] : null;
        m.data = body;
        var at = keepTime ? body.times.indexOf(keepTime) : -1;
        m.step = at >= 0 ? at : stepNear(body.times, Date.now());
        if (m.selected !== null && m.selected >= body.points.length) m.selected = null;
        drawCells();
        showTime();
        drawChart();
        setStatus(body.cols + ' by ' + body.rows + ' cells of ' + body.step_deg + DEG +
          (body.fetched ? ', fetched ' + body.fetched.replace('T', ' ').replace('Z', ' UTC') : '') +
          '. Click a cell for its 16 days.');
        return body;
      }).catch(function (err) {
        if (seq !== m.seq) return null;
        setStatus('The forecast did not load (' + ((err && err.message) || 'no answer') +
          '); move the map to try again.');
        return null;
      });
    }

    function onMoveEnd() {
      if (!m.on || ctx.isStatic) return;
      if (m.moveTimer) clearTimeout(m.moveTimer);
      m.moveTimer = setTimeout(function () { m.moveTimer = null; load(); }, MOVE_DEBOUNCE_MS);
    }

    function setEnabled(on) {
      m.on = wanted.on = !!on;
      setPressed(ui.onBtn, m.on);
      if (ui.onBtn) ui.onBtn.textContent = m.on ? 'FORECAST ON' : 'SHOW FORECAST';
      if (!m.on) {
        play(false);
        m.seq++;
        removeCells();
        setStatus('');
        return Promise.resolve(null);
      }
      if (m.data) drawCells();
      return load();
    }

    // -------- panel

    function buildPanel() {
      injectStyle();
      var root = el('div', 'panel collapsed');
      var head = el('h3', null, PANEL_TITLE);
      var body = el('div', 'panel-body');
      body.appendChild(el('div', 'fcst-note', 'Temperature and rain for the next 16 days in ' +
        '6-hour steps, on a grid over the view. Drag the slider or press PLAY; click a cell ' +
        'for its whole forecast.'));

      var row = el('div', 'fcst-row');
      ui.onBtn = button('SHOW FORECAST', 'Draw the forecast grid over the view',
        function () { setEnabled(!m.on); });
      row.appendChild(ui.onBtn);
      body.appendChild(row);

      var mrow = el('div', 'fcst-row');
      ui.tempBtn = button('TEMPERATURE', '2 m air temperature', function () { setMode('temp'); });
      ui.rainBtn = button('RAIN', 'Precipitation in the six hours after the step',
        function () { setMode('rain'); });
      mrow.appendChild(ui.tempBtn);
      mrow.appendChild(ui.rainBtn);
      body.appendChild(mrow);

      var prow = el('div', 'fcst-row');
      ui.play = button('PLAY', 'Step through the 16 days', function () { play(!m.playing); });
      ui.play.style.flex = '0 0 54px';
      ui.time = el('span', 'fcst-time', '--');
      prow.appendChild(ui.play);
      prow.appendChild(ui.time);
      body.appendChild(prow);

      ui.slider = el('input', 'fcst-range');
      ui.slider.setAttribute('type', 'range');
      ui.slider.setAttribute('min', '0');
      ui.slider.setAttribute('max', '0');
      ui.slider.setAttribute('step', '1');
      ui.slider.setAttribute('title', 'Forecast time, 6-hour steps');
      ui.slider.addEventListener('input', function (e) {
        var t = e && e.target ? e.target : ui.slider;
        play(false);
        setStep(Number(t.value));
      });
      body.appendChild(ui.slider);

      ui.legend = el('div', 'fcst-legend');
      body.appendChild(ui.legend);
      ui.ticks = el('div', 'fcst-ticks');
      body.appendChild(ui.ticks);

      ui.status = el('div', 'fcst-status', ctx.isStatic ? STATIC_TEXT : '');
      ui.status.setAttribute('role', 'status');
      body.appendChild(ui.status);

      ui.chartHead = el('div', 'fcst-chart-head', '');
      body.appendChild(ui.chartHead);
      ui.chart = el('canvas', 'fcst-chart');
      ui.chart.style.display = 'none';
      body.appendChild(ui.chart);

      body.appendChild(el('div', 'fcst-credit', CREDIT));
      root.appendChild(head);
      root.appendChild(body);
      ctx.mount.appendChild(root);
      ui.root = root;
      setMode(m.mode);
    }

    function destroy() {
      m.destroyed = true;
      play(false);
      if (m.moveTimer) clearTimeout(m.moveTimer);
      removeCells();
      unhook.forEach(function (fn) { try { fn(); } catch (e) { /* gone */ } });
      if (ui.root && ui.root.parentNode) ui.root.parentNode.removeChild(ui.root);
    }

    buildPanel();
    if (viewer.camera.moveEnd && typeof viewer.camera.moveEnd.addEventListener === 'function') {
      unhook.push(viewer.camera.moveEnd.addEventListener(onMoveEnd));
    }
    if (scene.postRender && typeof scene.postRender.addEventListener === 'function') {
      unhook.push(scene.postRender.addEventListener(onFrame));
    }

    return {
      m: m, ui: ui, setEnabled: setEnabled, setMode: setMode, setStep: setStep, play: play,
      pick: pick, load: load, applyColours: applyColours, drawChart: drawChart, destroy: destroy
    };
  }

  function init(ctx) {
    if (!ctx || !ctx.viewer || !ctx.viewer.scene || !ctx.mount || !global.Cesium) return false;
    if (current) { current.destroy(); current = null; }
    current = createModule(ctx);
    if (wanted.on) current.setEnabled(true);
    return true;
  }

  global.SDAForecast = {
    init: init,
    setEnabled: function (on) {
      wanted.on = !!on;
      return current ? current.setEnabled(wanted.on) : Promise.resolve(null);
    },
    setMode: function (mode) { return current ? current.setMode(mode) : (wanted.mode = mode); },
    setStep: function (i) { return current ? current.setStep(i) : null; },
    play: function (on) { return current ? current.play(on) : false; },
    pick: function (i) { return current ? current.pick(i) : null; },
    state: function () {
      if (!current) return { on: false, mode: wanted.mode, step: 0, steps: 0, status: '' };
      var m = current.m;
      return { on: m.on, mode: m.mode, step: m.step, playing: m.playing,
        steps: m.data && m.data.times ? m.data.times.length : 0,
        cells: m.ids.length, selected: m.selected, status: m.status };
    },
    instance: function () { return current; },
    destroy: function () { if (current) current.destroy(); current = null; },

    tempColour: tempColour,
    rainAlpha: rainAlpha,
    cellColour: cellColour,
    cellLabel: cellLabel,
    stepNear: stepNear,
    stepLabel: stepLabel,
    pointCard: pointCard,
    viewBox: viewBox,
    limitBox: limitBox,
    TEMP_MIN: TEMP_MIN,
    TEMP_MAX: TEMP_MAX
  };
})(typeof window !== 'undefined' ? window : this);
