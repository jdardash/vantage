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
// Windy-class layers (B6). Beside temperature and rain the panel offers gusts,
// sea-level pressure (drawn as isobars every 4 hPa, a PolylineCollection
// rebuilt per step by marching squares over the grid), humidity, low, mid and
// high cloud, CAPE, freezing level, visibility, snow depth and wind at 850,
// 700, 500, 300 and 250 hPa, in 1, 3 or 6 hour steps, from the best match or
// a named model (ECMWF, GFS, ICON, and the 2 km regional ICON-D2, AROME HD,
// HRRR and UKV), with the model's run time on the status line. Each variable
// has its own colour scale and legend (VARIABLES, legendFor). Wind aloft can
// drive the weather panel's particles (SDAWeather.useForecastWind) for the
// chosen hour and level. A clicked cell can open the point forecast panel
// (SDAPointForecast.open) for models side by side, the ensemble and a Skew-T.
//
//   SDAForecast.setVariable(id) / setStepHours(1 | 3 | 6) / setModel(name) / setFlow(on)
//   SDAForecast.legendFor(id, stepHours) -> { gradient, ticks, units, label }
//   SDAForecast.isobarLines(data, step, levels) -> [{ level, coords: [[lon, lat], ...] }]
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

  var STEP_CHOICES = [1, 3, 6];
  var WIND_RAMP = [[50, 90, 200], [40, 160, 220], [60, 200, 140], [150, 220, 60],
    [250, 210, 50], [250, 130, 40], [220, 50, 50], [160, 40, 140]];
  var PRESSURE_RAMP = [[40, 70, 200], [110, 160, 240], [230, 230, 230], [245, 160, 110],
    [200, 50, 40]];
  var HUMID_RAMP = [[170, 110, 40], [220, 190, 120], [200, 230, 200], [90, 180, 220],
    [30, 90, 200]];
  var CAPE_RAMP = [[250, 240, 120], [250, 170, 50], [230, 70, 40], [180, 30, 120],
    [120, 40, 200]];
  var FREEZE_RAMP = [[120, 40, 160], [60, 90, 220], [60, 190, 220], [120, 220, 120],
    [240, 220, 80], [240, 120, 40]];
  // One entry per layer. min / max / ticks are in the display units (scale
  // turns the server's value into them). kind: 'ramp' colours by value at a
  // fixed alpha; 'fade' is one colour whose alpha grows with the value (clear
  // below clearBelow); 'fog' is one colour whose alpha grows as the value falls.
  var VARIABLES = [
    { id: 'temp', label: 'Temperature, 2 m', units: DEG + 'C', legacy: true },
    { id: 'rain', label: 'Rain and snow (water)', units: 'mm', legacy: true },
    { id: 'wind_gusts_10m', label: 'Wind gusts, 10 m', units: 'km/h', kind: 'ramp', min: 0,
      max: 150, ramp: WIND_RAMP, ticks: [0, 30, 60, 90, 120, 150], digits: 0 },
    { id: 'pressure_msl', label: 'Pressure at sea level (isobars every 4 hPa)', units: 'hPa',
      kind: 'ramp', min: 970, max: 1050, ramp: PRESSURE_RAMP, alpha: 0.35,
      ticks: [970, 990, 1010, 1030, 1050], digits: 0, isobars: true },
    { id: 'relative_humidity_2m', label: 'Relative humidity, 2 m', units: '%', kind: 'ramp',
      min: 0, max: 100, ramp: HUMID_RAMP, ticks: [0, 25, 50, 75, 100], digits: 0 },
    { id: 'cloud_cover_low', label: 'Low cloud (below about 2 km)', units: '%', kind: 'fade',
      min: 0, max: 100, rgb: [240, 240, 245], clearBelow: 10, ticks: [10, 25, 50, 75, 100],
      digits: 0 },
    { id: 'cloud_cover_mid', label: 'Mid cloud (about 2 to 6 km)', units: '%', kind: 'fade',
      min: 0, max: 100, rgb: [215, 220, 235], clearBelow: 10, ticks: [10, 25, 50, 75, 100],
      digits: 0 },
    { id: 'cloud_cover_high', label: 'High cloud (above about 6 km)', units: '%', kind: 'fade',
      min: 0, max: 100, rgb: [190, 210, 245], clearBelow: 10, ticks: [10, 25, 50, 75, 100],
      digits: 0 },
    { id: 'cape', label: 'CAPE (energy for thunderstorms)', units: 'J/kg', kind: 'ramp', min: 0,
      max: 4000, ramp: CAPE_RAMP, clearBelow: 100, ticks: [0, 1000, 2000, 3000, 4000],
      digits: 0 },
    { id: 'freezing_level_height', label: 'Freezing level', units: 'm', kind: 'ramp', min: 0,
      max: 5000, ramp: FREEZE_RAMP, ticks: [0, 1000, 2000, 3000, 4000, 5000], digits: 0 },
    { id: 'visibility', label: 'Visibility', units: 'km', kind: 'fog', scale: 0.001, min: 0,
      max: 20, rgb: [200, 200, 210], ticks: [0, 5, 10, 15, 20], digits: 1 },
    { id: 'snow_depth', label: 'Snow depth', units: 'cm', kind: 'fade', scale: 100, min: 0,
      max: 200, rgb: [225, 240, 255], clearBelow: 1, ticks: [1, 50, 100, 150, 200], digits: 0 },
    { id: 'wind_speed_850hPa', label: 'Wind at 850 hPa (about 1.5 km)', units: 'km/h',
      kind: 'ramp', min: 0, max: 200, ramp: WIND_RAMP, ticks: [0, 50, 100, 150, 200], digits: 0,
      aloft: 850 },
    { id: 'wind_speed_700hPa', label: 'Wind at 700 hPa (about 3 km)', units: 'km/h',
      kind: 'ramp', min: 0, max: 200, ramp: WIND_RAMP, ticks: [0, 50, 100, 150, 200], digits: 0,
      aloft: 700 },
    { id: 'wind_speed_500hPa', label: 'Wind at 500 hPa (about 5.5 km)', units: 'km/h',
      kind: 'ramp', min: 0, max: 250, ramp: WIND_RAMP, ticks: [0, 50, 100, 150, 200, 250],
      digits: 0, aloft: 500 },
    { id: 'wind_speed_300hPa', label: 'Wind at 300 hPa (about 9 km, jet stream)', units: 'km/h',
      kind: 'ramp', min: 0, max: 300, ramp: WIND_RAMP, ticks: [0, 100, 200, 300], digits: 0,
      aloft: 300 },
    { id: 'wind_speed_250hPa', label: 'Wind at 250 hPa (about 10.5 km, jet stream)',
      units: 'km/h', kind: 'ramp', min: 0, max: 300, ramp: WIND_RAMP, ticks: [0, 100, 200, 300],
      digits: 0, aloft: 250 }
  ];
  var MODELS = [
    { id: 'best', label: 'Best match' },
    { id: 'ecmwf_ifs025', label: 'ECMWF IFS' },
    { id: 'gfs_seamless', label: 'NOAA GFS' },
    { id: 'icon_seamless', label: 'DWD ICON' },
    { id: 'icon_d2', label: 'ICON-D2 2 km (Central Europe)' },
    { id: 'meteofrance_arome_france_hd', label: 'AROME HD 1.5 km (France)' },
    { id: 'ncep_hrrr_conus', label: 'HRRR 3 km (US)' },
    { id: 'ukmo_uk_deterministic_2km', label: 'UKV 2 km (UK)' }
  ];
  var ISOBAR_HEIGHT_M = 1500;
  var ISOBAR_DENSIFY_DEG = 1;

  var current = null;
  var wanted = { on: false, mode: 'temp', stepHours: 6, model: 'best', flow: false };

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

  function varSpec(id) {
    for (var i = 0; i < VARIABLES.length; i++) if (VARIABLES[i].id === id) return VARIABLES[i];
    return null;
  }

  function isLegacy(mode) { return mode === 'temp' || mode === 'rain'; }

  // The value of the layer `mode` at a step: t for temperature, p for rain,
  // v for every other variable; null where the model gave none.
  function valueOf(point, step, mode) {
    if (!point) return null;
    var list = mode === 'temp' ? point.t : (mode === 'rain' ? point.p : point.v);
    var x = list ? list[step] : null;
    return isNum(x) ? x : null;
  }

  function display(spec, raw) {
    return isNum(raw) ? raw * (spec.scale || 1) : null;
  }

  function ramp(stops, f) {
    var x = Math.max(0, Math.min(1, f)) * (stops.length - 1);
    var i = Math.min(stops.length - 2, Math.floor(x));
    var t = x - i;
    var a = stops[i], b = stops[i + 1];
    return [0, 1, 2].map(function (k) { return Math.round(a[k] + (b[k] - a[k]) * t); });
  }

  // [r, g, b, alpha 0..1] for a variable's value (server units), or null.
  function variableColour(id, raw) {
    var spec = varSpec(id);
    if (!spec || spec.legacy) return null;
    var d = display(spec, raw);
    if (d === null) return null;
    var f = (d - spec.min) / (spec.max - spec.min);
    if (spec.kind === 'fade') {
      if (d < (spec.clearBelow || 0)) return spec.rgb.concat([0]);
      var a = 0.15 + 0.7 * Math.max(0, Math.min(1, f));
      return spec.rgb.concat([Math.round(a * 1000) / 1000]);
    }
    if (spec.kind === 'fog') {
      var fa = 0.85 * (1 - Math.max(0, Math.min(1, f)));
      return spec.rgb.concat([Math.round(fa * 1000) / 1000]);
    }
    if (spec.clearBelow && d < spec.clearBelow) return ramp(spec.ramp, 0).concat([0]);
    return ramp(spec.ramp, f).concat([spec.alpha || TEMP_ALPHA]);
  }

  // [r, g, b, alpha 0..1] for one cell, or null where the model gave no value.
  function cellColour(point, step, mode) {
    if (!point) return null;
    if (mode === 'rain') {
      var mm = point.p ? point.p[step] : null;
      if (!isNum(mm)) return null;
      return RAIN_RGB.concat([rainAlpha(mm)]);
    }
    if (mode !== 'temp') return variableColour(mode, valueOf(point, step, mode));
    var rgb = tempColour(point.t ? point.t[step] : null);
    return rgb ? rgb.concat([TEMP_ALPHA]) : null;
  }

  function fmtValue(spec, d) {
    if (spec.id === 'visibility') return d >= 10 ? String(Math.round(d)) : d.toFixed(1);
    return spec.digits ? d.toFixed(spec.digits) : String(Math.round(d));
  }

  function cellLabel(point, step, mode) {
    if (!point) return '';
    if (mode === 'rain') {
      var mm = point.p ? point.p[step] : null;
      if (!isNum(mm) || mm < 0.5) return '';
      return mm >= 10 ? String(Math.round(mm)) : mm.toFixed(1);
    }
    if (mode !== 'temp') {
      var spec = varSpec(mode);
      var d = spec ? display(spec, valueOf(point, step, mode)) : null;
      if (d === null || (spec.clearBelow && d < spec.clearBelow)) return '';
      return fmtValue(spec, d);
    }
    var c = point.t ? point.t[step] : null;
    return isNum(c) ? Math.round(c) + DEG : '';
  }

  function gradientOf(stops) {
    return 'linear-gradient(to right, ' + stops.map(function (c, i) {
      return 'rgb(' + c.join(',') + ') ' + Math.round(i * 100 / (stops.length - 1)) + '%';
    }).join(', ') + ')';
  }

  // The legend for a layer: a CSS gradient, tick texts (the last with units)
  // and the label. Rain's ticks say how long the step is.
  function legendFor(id, stepHours) {
    var hours = stepHours || 6;
    if (id === 'rain') {
      return { label: 'Rain and snow (water)', units: 'mm / ' + hours + ' h',
        gradient: 'linear-gradient(to right, rgba(30,110,255,0) 0%, rgba(30,110,255,' +
          RAIN_ALPHA_MIN + ') 8%, rgba(30,110,255,' + RAIN_ALPHA_MAX + ') 100%)',
        ticks: ['0.1', '1', '5', '10', '20+ mm / ' + hours + ' h'] };
    }
    if (id === 'temp' || !varSpec(id)) {
      return { label: 'Temperature, 2 m', units: DEG + 'C', gradient: gradientOf(TEMP_RAMP),
        ticks: ['-30', '-15', '0', '15', '30', '45 ' + DEG + 'C'] };
    }
    var spec = varSpec(id);
    var gradient;
    if (spec.kind === 'fade' || spec.kind === 'fog') {
      var rgb = spec.rgb.join(',');
      gradient = spec.kind === 'fade'
        ? 'linear-gradient(to right, rgba(' + rgb + ',0.15) 0%, rgba(' + rgb + ',0.85) 100%)'
        : 'linear-gradient(to right, rgba(' + rgb + ',0.85) 0%, rgba(' + rgb + ',0) 100%)';
    } else {
      gradient = gradientOf(spec.ramp);
    }
    var ticks = spec.ticks.map(function (t, i) {
      return String(t) + (i === spec.ticks.length - 1 ? ' ' + spec.units : '');
    });
    return { label: spec.label, units: spec.units, gradient: gradient, ticks: ticks };
  }

  // Marching squares over the grid's cell centres for each level: segments
  // joined into lines. Points run rows south to north, columns west to east
  // from box.west, so a grid across the antimeridian stays continuous (lon may
  // pass 180). A saddle is split by the mean of its four corners.
  function isobarLines(data, step, levels) {
    var out = [];
    if (!data || !data.points || !data.cols || !data.rows || !levels) return out;
    var cols = data.cols, rows = data.rows, size = data.step_deg || 1;
    var west = data.box && isNum(data.box.west) ? data.box.west : data.points[0].lon - size / 2;
    var south = data.box && isNum(data.box.south) ? data.box.south : data.points[0].lat - size / 2;
    function val(r, c) {
      var p = data.points[r * cols + c];
      var x = p ? valueOf(p, step, 'pressure_msl') : null;
      return x;
    }
    function at(r, c) { return [west + (c + 0.5) * size, south + (r + 0.5) * size]; }
    function lerp(a, b, va, vb, level) {
      var t = (level - va) / (vb - va);
      return [a[0] + (b[0] - a[0]) * t, a[1] + (b[1] - a[1]) * t];
    }
    levels.forEach(function (level) {
      var segs = [];
      for (var r = 0; r + 1 < rows; r++) {
        for (var c = 0; c + 1 < cols; c++) {
          var v0 = val(r, c), v1 = val(r, c + 1), v2 = val(r + 1, c + 1), v3 = val(r + 1, c);
          if (v0 === null || v1 === null || v2 === null || v3 === null) continue;
          var p0 = at(r, c), p1 = at(r, c + 1), p2 = at(r + 1, c + 1), p3 = at(r + 1, c);
          var idx = (v0 >= level ? 1 : 0) | (v1 >= level ? 2 : 0) | (v2 >= level ? 4 : 0) |
            (v3 >= level ? 8 : 0);
          if (idx === 0 || idx === 15) continue;
          var e = {
            s: function () { return lerp(p0, p1, v0, v1, level); },
            e: function () { return lerp(p1, p2, v1, v2, level); },
            n: function () { return lerp(p3, p2, v3, v2, level); },
            w: function () { return lerp(p0, p3, v0, v3, level); }
          };
          var high = (v0 + v1 + v2 + v3) / 4 >= level;
          var pairs = {
            1: [['w', 's']], 2: [['s', 'e']], 3: [['w', 'e']], 4: [['e', 'n']],
            5: high ? [['w', 'n'], ['s', 'e']] : [['w', 's'], ['e', 'n']],
            6: [['s', 'n']], 7: [['w', 'n']], 8: [['n', 'w']], 9: [['n', 's']],
            10: high ? [['s', 'w'], ['n', 'e']] : [['s', 'e'], ['n', 'w']],
            11: [['n', 'e']], 12: [['e', 'w']], 13: [['e', 's']], 14: [['s', 'w']]
          }[idx];
          pairs.forEach(function (pr) { segs.push([e[pr[0]](), e[pr[1]]()]); });
        }
      }
      joinSegments(segs).forEach(function (coords) { out.push({ level: level, coords: coords }); });
    });
    return out;
  }

  function ptKey(p) { return Math.round(p[0] * 1e5) + ',' + Math.round(p[1] * 1e5); }

  // Segments [[a, b], ...] chained into polylines where their ends meet.
  function joinSegments(segs) {
    var ends = {};
    var used = [];
    segs.forEach(function (sg, i) {
      [0, 1].forEach(function (k) {
        var key = ptKey(sg[k]);
        (ends[key] = ends[key] || []).push(i);
      });
      used.push(false);
    });
    function next(point) {
      var list = ends[ptKey(point)] || [];
      for (var j = 0; j < list.length; j++) if (!used[list[j]]) return list[j];
      return -1;
    }
    var lines = [];
    segs.forEach(function (sg, i) {
      if (used[i]) return;
      used[i] = true;
      var line = [sg[0], sg[1]];
      var j;
      while ((j = next(line[line.length - 1])) >= 0) {
        used[j] = true;
        var o = segs[j];
        line.push(ptKey(o[0]) === ptKey(line[line.length - 1]) ? o[1] : o[0]);
      }
      while ((j = next(line[0])) >= 0) {
        used[j] = true;
        var q = segs[j];
        line.unshift(ptKey(q[0]) === ptKey(line[0]) ? q[1] : q[0]);
      }
      lines.push(line);
    });
    return lines;
  }

  // u, v (m/s, toward east and north) from a speed (km/h) and the direction
  // the wind comes from (degrees).
  function windUV(kmh, fromDeg) {
    if (!isNum(kmh) || !isNum(fromDeg)) return null;
    var s = kmh / 3.6, r = fromDeg * Math.PI / 180;
    return [-s * Math.sin(r), -s * Math.cos(r)];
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

  function runText(data) {
    if (!data || !data.model_run) return null;
    return data.model_run.replace('T', ' ').replace('Z', ' UTC');
  }

  function variableCard(point, data, step, mode) {
    var spec = varSpec(mode);
    var times = (data && data.times) || [];
    var raw = valueOf(point, step, mode);
    var d = display(spec, raw);
    var all = ((point && point.v) || []).filter(isNum).map(function (x) { return display(spec, x); });
    var dirs = point && point.d ? point.d[step] : null;
    var hours = (data && data.step_hours) || 6;
    var valueText = d === null ? 'no value from the model'
      : fmtValue(spec, d) + ' ' + spec.units +
        (isNum(dirs) ? ', from ' + Math.round(dirs) + DEG : '');
    var rows = [
      ['TIME', stepLabel(times[step]) + (dayOf(times, step) ? ' (day ' + dayOf(times, step) +
        ' of 16)' : '')],
      [spec.label.toUpperCase().split(' (')[0], valueText],
      ['RANGE, ALL STEPS', all.length ? fmtValue(spec, Math.min.apply(null, all)) + ' to ' +
        fmtValue(spec, Math.max.apply(null, all)) + ' ' + spec.units : null],
      ['STEP', hours + ' h'],
      ['MODEL', (data && data.model_label) || 'Best match'],
      ['MODEL RUN', runText(data)],
      ['CELL', (data && data.step_deg ? data.step_deg + DEG + ' around ' : '') +
        fmtLatLon(point.lat, point.lon)],
      ['MODEL ELEVATION', isNum(point.elevation_m) ? point.elevation_m + ' m' : null],
      ['SOURCE', (data && data.attribution) || 'Open-Meteo.com (CC BY 4.0)']
    ];
    var name = (d === null ? spec.label : spec.label.split(' (')[0] + ' ' + fmtValue(spec, d) +
      ' ' + spec.units) + ' at ' + fmtLatLon(point.lat, point.lon);
    return { name: name, type: 'Weather forecast', rows: rows };
  }

  function pointCard(point, data, step, mode) {
    if (mode && !isLegacy(mode) && varSpec(mode)) return variableCard(point, data, step, mode);
    var times = (data && data.times) || [];
    var s = stats(point);
    var t = point.t ? point.t[step] : null;
    var p = point.p ? point.p[step] : null;
    var rows = [
      ['TIME', stepLabel(times[step]) + (dayOf(times, step) ? ' (day ' + dayOf(times, step) +
        ' of 16)' : '')],
      ['TEMPERATURE', isNum(t) ? t.toFixed(1) + ' ' + DEG + 'C' : 'no value from the model'],
      ['RAIN, NEXT ' + ((data && data.step_hours) || 6) + ' H',
        isNum(p) ? p.toFixed(1) + ' mm' : 'no value for this window'],
      ['16-DAY RANGE', isNum(s.tMin) ? s.tMin.toFixed(1) + ' to ' + s.tMax.toFixed(1) + ' ' + DEG + 'C'
        : null],
      ['16-DAY RAIN', isNum(s.rain) ? s.rain.toFixed(1) + ' mm' : null],
      ['CELL', (data && data.step_deg ? data.step_deg + DEG + ' around ' : '') +
        fmtLatLon(point.lat, point.lon)],
      ['MODEL ELEVATION', isNum(point.elevation_m) ? point.elevation_m + ' m' : null],
      ['MODEL', data && data.model_label && data.model !== 'best' ? data.model_label : null],
      ['MODEL RUN', runText(data)],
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
    '.fcst-note { font-size: 9px; color: var(--hud-dim, #a5abb3); margin-bottom: 5px; line-height: 1.4; }',
    '.fcst-row { display: flex; gap: 3px; margin-bottom: 5px; align-items: center; }',
    '.fcst-row .mode-btn { flex: 1; font-size: 8px; padding: 3px 2px; }',
    '.fcst-select { flex: 1; min-width: 0; font-size: 9px; background: rgba(0,0,0,0.6); ' +
      'color: var(--hud-text, #8ab4f8); border: 1px solid rgba(138,180,248,0.35); padding: 2px; }',
    '.fcst-time { font-size: 10px; color: var(--hud-text, #8ab4f8); letter-spacing: 0.5px; }',
    '.fcst-range { width: 100%; margin: 0 0 4px 0; }',
    '.fcst-legend-label { font-size: 9px; color: var(--hud-text, #8ab4f8); margin-top: 2px; }',
    '.fcst-legend { height: 7px; border-radius: 2px; margin-top: 2px; }',
    '.fcst-ticks { display: flex; justify-content: space-between; font-size: 8px; ' +
      'color: var(--hud-dim, #a5abb3); margin-bottom: 4px; }',
    '.fcst-status { font-size: 9px; color: var(--hud-text, #8ab4f8); min-height: 11px; line-height: 1.4; }',
    '.fcst-chart-head { font-size: 9px; color: var(--hud-text, #8ab4f8); margin-top: 5px; }',
    '.fcst-chart { width: 100%; height: 96px; display: block; margin-top: 3px; ' +
      'background: rgba(0,0,0,0.35); border: 1px solid rgba(138,180,248,0.25); }',
    '.fcst-credit { font-size: 8px; color: var(--hud-dim, #a5abb3); opacity: 0.8; margin-top: 5px; line-height: 1.3; }'
  ].join('\n');

  function injectStyle() {
    var doc = global.document;
    if (!doc || !doc.head || (doc.getElementById && doc.getElementById(STYLE_ID))) return;
    var s = doc.createElement('style');
    s.id = STYLE_ID;
    s.textContent = STYLE_CSS;
    doc.head.appendChild(s);
  }

  function createModule(ctx) {
    var viewer = ctx.viewer;
    var scene = viewer.scene;
    var C = global.Cesium;
    var m = {
      on: false, mode: wanted.mode, data: null, step: 0, playing: false, timer: null,
      prim: null, ids: [], labels: null, applied: null, selected: null, status: '',
      seq: 0, moveTimer: null, destroyed: false, ground: false,
      stepHours: wanted.stepHours, model: wanted.model, flow: wanted.flow, iso: null,
      isoLabels: null, isoKey: null, retryTimer: null, flowKey: null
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
      removeIsobars();
    }

    // -------- isobars (pressure) and the particle hand-off (wind aloft)

    function removeIsobars() {
      [m.iso, m.isoLabels].forEach(function (c) {
        if (c) { try { scene.primitives.remove(c); } catch (e) { /* gone */ } }
      });
      m.iso = null;
      m.isoLabels = null;
      m.isoKey = null;
    }

    function isobarPick(level) {
      return {
        type: 'isobar', level: level, sdaBackground: true,
        sdaPick: function () {
          var card = { name: level + ' hPa isobar', type: 'Isobar', rows: [
            ['PRESSURE', level + ' hPa at sea level'],
            ['TIME', stepLabel(m.data && m.data.times ? m.data.times[m.step] : null)],
            ['SPACING', 'every 4 hPa; lines close together mean strong wind'],
            ['MODEL', (m.data && m.data.model_label) || 'Best match'],
            ['SOURCE', (m.data && m.data.attribution) || 'Open-Meteo.com (CC BY 4.0)']] };
          if (ctx.showInfoCard) ctx.showInfoCard(card);
          return card;
        }
      };
    }

    function densify(coords) {
      var out = [];
      for (var i = 0; i < coords.length; i++) {
        if (i > 0) {
          var a = coords[i - 1], b = coords[i];
          var n = Math.ceil(Math.max(Math.abs(b[0] - a[0]), Math.abs(b[1] - a[1])) /
            ISOBAR_DENSIFY_DEG);
          for (var k = 1; k < n; k++) {
            out.push([a[0] + (b[0] - a[0]) * k / n, a[1] + (b[1] - a[1]) * k / n]);
          }
        }
        out.push(coords[i]);
      }
      return out;
    }

    function drawIsobars() {
      var spec = varSpec(m.mode);
      var data = m.data;
      if (!m.on || !spec || !spec.isobars || !data || data.variable !== m.mode ||
          !C.PolylineCollection) {
        if (m.iso) removeIsobars();
        return 0;
      }
      var key = m.step + ':' + m.mode + ':' + data.times.length;
      if (m.isoKey === key) return -1;
      removeIsobars();
      var lines = isobarLines(data, m.step, data.isobar_levels || []);
      m.iso = scene.primitives.add(new C.PolylineCollection());
      if (C.LabelCollection) m.isoLabels = scene.primitives.add(new C.LabelCollection({ scene: scene }));
      var labelled = {};
      lines.forEach(function (ln) {
        if (ln.coords.length < 2) return;
        var pts = densify(ln.coords).map(function (c) {
          return C.Cartesian3.fromDegrees(c[0], c[1], ISOBAR_HEIGHT_M);
        });
        var major = ln.level % 20 === 0;
        m.iso.add({ positions: pts, width: major ? 2.5 : 1.5, id: isobarPick(ln.level),
          material: C.Material && C.Material.fromType
            ? C.Material.fromType('Color', { color: C.Color.WHITE.withAlpha(major ? 0.95 : 0.75) })
            : undefined });
        if (m.isoLabels && !labelled[ln.level] && ln.coords.length >= 3) {
          labelled[ln.level] = true;
          var mid = ln.coords[Math.floor(ln.coords.length / 2)];
          var spec2 = { position: C.Cartesian3.fromDegrees(mid[0], mid[1], ISOBAR_HEIGHT_M),
            text: String(ln.level), font: '600 12px sans-serif', fillColor: C.Color.WHITE,
            outlineColor: C.Color.BLACK, outlineWidth: 3, id: isobarPick(ln.level) };
          if (C.LabelStyle) spec2.style = C.LabelStyle.FILL_AND_OUTLINE;
          m.isoLabels.add(spec2);
        }
      });
      m.isoKey = key;
      if (scene.requestRender) scene.requestRender();
      return lines.length;
    }

    // The forecast wind at the step as a field for SDAWeather's particles.
    function flowField() {
      var data = m.data, spec = varSpec(m.mode);
      if (!data || !spec || !spec.aloft || data.variable !== m.mode) return null;
      var u = [], v = [];
      data.points.forEach(function (p) {
        var uv = windUV(p.v ? p.v[m.step] : null, p.d ? p.d[m.step] : null);
        u.push(uv ? uv[0] : null);
        v.push(uv ? uv[1] : null);
      });
      return { west: data.box ? data.box.west : data.points[0].lon - data.step_deg / 2,
        south: data.box ? data.box.south : data.points[0].lat - data.step_deg / 2,
        step: data.step_deg, cols: data.cols, rows: data.rows, u: u, v: v,
        label: spec.label.split(' (')[0] + ', ' + stepLabel(data.times[m.step]) + ', ' +
          (data.model_label || 'Best match') };
    }

    function pushFlow() {
      var wx = global.SDAWeather;
      var spec = varSpec(m.mode);
      var want = m.on && m.flow && spec && spec.aloft;
      if (ui.flowBtn) ui.flowBtn.style.display = spec && spec.aloft ? '' : 'none';
      if (!wx || typeof wx.useForecastWind !== 'function') return false;
      if (!want) {
        if (m.flowKey !== null) { wx.useForecastWind(null); m.flowKey = null; }
        return false;
      }
      var field = flowField();
      if (!field) return false;
      var key = m.mode + ':' + m.step + ':' + (m.data && m.data.fetched);
      if (key === m.flowKey) return true;
      wx.useForecastWind(field);
      if (typeof wx.setLayer === 'function' && typeof wx.isLayerOn === 'function' &&
          !wx.isLayerOn('wind')) wx.setLayer('wind', true);
      m.flowKey = key;
      return true;
    }

    function refreshOverlays() {
      drawIsobars();
      pushFlow();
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
      refreshOverlays();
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
      var vspec = isLegacy(m.mode) ? null : varSpec(m.mode);
      if (ui.chartHead) {
        ui.chartHead.textContent = !point ? '' : 'Point ' + fmtLatLon(point.lat, point.lon) +
          (vspec ? ': ' + vspec.label.split(' (')[0].toLowerCase() + ' (' + vspec.units + ')'
            : ': temperature (line) and rain per ' + ((m.data && m.data.step_hours) || 6) +
              ' h (bars)');
      }
      if (ui.pointBtn) {
        ui.pointBtn.style.display = point && global.SDAPointForecast &&
          typeof global.SDAPointForecast.open === 'function' ? '' : 'none';
      }
      if (!point || typeof canvas.getContext !== 'function') return false;
      if (vspec) return drawVariableChart(canvas, point, vspec);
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
      g.strokeStyle = 'rgba(138,180,248,0.15)';
      g.fillStyle = 'rgba(138,180,248,0.7)';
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
      g.strokeStyle = '#8ab4f8';
      g.lineWidth = 1.5;
      g.beginPath();
      var started = false;
      (point.t || []).forEach(function (v, i) {
        if (!isNum(v)) { started = false; return; }
        if (!started) { g.moveTo(x(i), yT(v)); started = true; } else g.lineTo(x(i), yT(v));
      });
      g.stroke();
      // axes text
      g.fillStyle = '#8ab4f8';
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

    function drawVariableChart(canvas, point, spec) {
      var g = canvas.getContext('2d');
      if (!g) return false;
      var w = canvas.width = 300, h = canvas.height = 110;
      var pad = { l: 30, r: 8, t: 8, b: 16 };
      var vals = (point.v || []).map(function (x) { return display(spec, x); });
      var n = vals.length;
      var ok = vals.filter(isNum);
      if (!n || !ok.length) return false;
      var lo = Math.min.apply(null, ok), hi = Math.max.apply(null, ok);
      if (hi - lo < 1e-6) { lo -= 1; hi += 1; }
      var x = function (i) { return pad.l + (w - pad.l - pad.r) * i / Math.max(1, n - 1); };
      var y = function (v) { return pad.t + (h - pad.t - pad.b) * (1 - (v - lo) / (hi - lo)); };
      g.clearRect(0, 0, w, h);
      g.font = '8px sans-serif';
      var perDay = Math.max(1, Math.round(24 / ((m.data && m.data.step_hours) || 6)));
      g.strokeStyle = 'rgba(138,180,248,0.15)';
      g.fillStyle = 'rgba(138,180,248,0.7)';
      for (var d = 0; d < n; d += perDay) {
        g.beginPath(); g.moveTo(x(d), pad.t); g.lineTo(x(d), h - pad.b); g.stroke();
        if ((d / perDay) % 2 === 0) {
          var ms = parseTime(m.data.times[d]);
          if (ms !== null) g.fillText(String(new Date(ms).getUTCDate()), x(d) + 1, h - 5);
        }
      }
      g.strokeStyle = '#7fd0ff';
      g.lineWidth = 1.5;
      g.beginPath();
      var started = false;
      vals.forEach(function (v, i) {
        if (!isNum(v)) { started = false; return; }
        if (!started) { g.moveTo(x(i), y(v)); started = true; } else g.lineTo(x(i), y(v));
      });
      g.stroke();
      g.fillStyle = '#7fd0ff';
      g.fillText(fmtValue(spec, hi), 2, pad.t + 6);
      g.fillText(fmtValue(spec, lo), 2, h - pad.b);
      g.strokeStyle = '#ffffff';
      g.lineWidth = 1;
      g.beginPath(); g.moveTo(x(m.step), pad.t); g.lineTo(x(m.step), h - pad.b); g.stroke();
      return true;
    }

    // -------- interaction

    function pick(index) {
      if (!m.data || !m.data.points[index]) return null;
      m.selected = index;
      var card = pointCard(m.data.points[index], m.data, m.step, m.mode);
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
        ui.slider.setAttribute('title', 'Forecast time, ' + m.stepHours + '-hour steps');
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
      refreshOverlays();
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
        ui.play.textContent = m.playing ? 'Pause' : 'Play';
        setPressed(ui.play, m.playing);
      }
      return m.playing;
    }

    function showLegend() {
      if (!ui.legend) return;
      var lg = legendFor(m.mode, m.stepHours);
      ui.legend.style.background = lg.gradient;
      ui.ticks.replaceChildren();
      lg.ticks.forEach(function (t) { ui.ticks.appendChild(el('span', null, t)); });
      if (ui.legendLabel) ui.legendLabel.textContent = lg.label;
    }

    // Whether the data held answers the layer, step and model asked for.
    function dataFits(mode) {
      var d = m.data;
      if (!d) return false;
      if ((d.step_hours || 6) !== m.stepHours || (d.model || 'best') !== m.model) return false;
      return isLegacy(mode) ? !d.variable : d.variable === mode;
    }

    function setMode(mode) {
      m.mode = wanted.mode = (isLegacy(mode) || varSpec(mode)) ? mode : 'temp';
      setPressed(ui.tempBtn, m.mode === 'temp');
      setPressed(ui.rainBtn, m.mode === 'rain');
      if (ui.varSelect) ui.varSelect.value = m.mode;
      showLegend();
      if (m.on && m.data && !dataFits(m.mode)) {
        removeCells();
        load();
        return m.mode;
      }
      if (m.prim) m.applied = null;
      if (!applyColours() && scene.requestRender) scene.requestRender();
      refreshOverlays();
      drawChart();
      return m.mode;
    }

    function setStepHours(hours) {
      var h = Number(hours);
      m.stepHours = wanted.stepHours = STEP_CHOICES.indexOf(h) >= 0 ? h : 6;
      if (ui.stepSelect) ui.stepSelect.value = String(m.stepHours);
      showLegend();
      if (m.on && m.data && !dataFits(m.mode)) load();
      return m.stepHours;
    }

    function setModel(name) {
      var ok = MODELS.some(function (x) { return x.id === name; });
      m.model = wanted.model = ok ? name : 'best';
      if (ui.modelSelect) ui.modelSelect.value = m.model;
      if (m.on && m.data && !dataFits(m.mode)) load();
      return m.model;
    }

    function setFlow(on) {
      m.flow = wanted.flow = !!on;
      setPressed(ui.flowBtn, m.flow);
      if (ui.flowBtn) ui.flowBtn.textContent = m.flow ? 'PARTICLES ON' : 'PARTICLES';
      return pushFlow();
    }

    function forecastUrl(box) {
      var url = (ctx.api || '') + '/api/weather/forecast?south=' + box.south + '&west=' + box.west +
        '&north=' + box.north + '&east=' + box.east;
      if (!isLegacy(m.mode)) url += '&variable=' + encodeURIComponent(m.mode);
      if (m.stepHours !== 6) url += '&step_hours=' + m.stepHours;
      if (m.model !== 'best') url += '&model=' + encodeURIComponent(m.model);
      return url;
    }

    // -------- data

    function load() {
      if (!m.on || m.destroyed) return Promise.resolve(null);
      if (ctx.isStatic) { setStatus(STATIC_TEXT); return Promise.resolve(null); }
      var box = viewBox(viewer);
      var seq = ++m.seq;
      var url = forecastUrl(box);
      if (m.retryTimer) { clearTimeout(m.retryTimer); m.retryTimer = null; }
      var spec = varSpec(m.mode);
      setStatus('Loading ' + (spec && !spec.legacy ? spec.label.split(' (')[0].toLowerCase()
        : 'the 16-day forecast') + ' for this view...');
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
          if (body && isNum(body.retry_after_s) && body.retry_after_s > 0) {
            m.retryTimer = setTimeout(function () {
              m.retryTimer = null;
              if (seq === m.seq && m.on) load();
            }, body.retry_after_s * 1000);
          }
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
        var run = runText(body);
        setStatus(body.cols + ' by ' + body.rows + ' cells of ' + body.step_deg + DEG + ', ' +
          (body.step_hours || 6) + '-hour steps, ' + (body.model_label || 'best match') +
          (run ? ' (run ' + run + ')' : '') +
          (body.fetched ? ', fetched ' + body.fetched.replace('T', ' ').replace('Z', ' UTC') : '') +
          '. Click a cell for its ' + (body.times.length * (body.step_hours || 6) > 72
            ? '16 days.' : 'forecast.'));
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
        if (m.retryTimer) { clearTimeout(m.retryTimer); m.retryTimer = null; }
        removeCells();
        pushFlow();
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
      body.appendChild(el('div', 'fcst-note', 'Temperature, rain and fourteen more layers for ' +
        'the next 16 days in 1, 3 or 6-hour steps, on a grid over the view, from the model you ' +
        'pick. Drag the slider or press Play; click a cell for its whole forecast.'));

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

      function select(cls, title, options, onChange) {
        var sel = el('select', 'fcst-select ' + cls);
        sel.setAttribute('title', title);
        options.forEach(function (o) {
          var opt = el('option', null, o[1]);
          opt.value = o[0];
          opt.setAttribute('value', o[0]);
          sel.appendChild(opt);
        });
        sel.addEventListener('change', function (e) {
          var t = e && e.target ? e.target : sel;
          onChange(t.value);
        });
        return sel;
      }
      ui.varSelect = select('fcst-var', 'Forecast layer', VARIABLES.map(function (v) {
        return [v.id, v.label];
      }), function (v) { setMode(v); });
      var vrow = el('div', 'fcst-row');
      vrow.appendChild(ui.varSelect);
      body.appendChild(vrow);
      var srow = el('div', 'fcst-row');
      ui.stepSelect = select('fcst-step', 'Time step', STEP_CHOICES.map(function (h) {
        return [String(h), h + ' h steps'];
      }), function (v) { setStepHours(v); });
      ui.modelSelect = select('fcst-model', 'Forecast model', MODELS.map(function (x) {
        return [x.id, x.label];
      }), function (v) { setModel(v); });
      srow.appendChild(ui.stepSelect);
      srow.appendChild(ui.modelSelect);
      body.appendChild(srow);

      var prow = el('div', 'fcst-row');
      ui.play = button('Play', 'Step through the 16 days', function () { play(!m.playing); });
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

      ui.legendLabel = el('div', 'fcst-legend-label', '');
      body.appendChild(ui.legendLabel);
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

      var xrow = el('div', 'fcst-row');
      ui.flowBtn = button('PARTICLES', 'Animate this wind level with the weather panel\'s ' +
        'particles, for the hour on the slider', function () { setFlow(!m.flow); });
      ui.flowBtn.style.display = 'none';
      ui.pointBtn = button('MODELS, ENSEMBLE, SKEW-T', 'Open the point forecast for this cell: ' +
        'every model side by side, the ensemble spread and a sounding', function () {
        var pt = m.data && m.selected !== null ? m.data.points[m.selected] : null;
        if (pt && global.SDAPointForecast && typeof global.SDAPointForecast.open === 'function') {
          global.SDAPointForecast.open({ lat: pt.lat, lon: pt.lon,
            time: m.data.times ? m.data.times[m.step] : null });
        }
      });
      ui.pointBtn.style.display = 'none';
      xrow.appendChild(ui.flowBtn);
      xrow.appendChild(ui.pointBtn);
      body.appendChild(xrow);

      body.appendChild(el('div', 'fcst-credit', CREDIT));
      root.appendChild(head);
      root.appendChild(body);
      ctx.mount.appendChild(root);
      ui.root = root;
      ui.stepSelect.value = String(m.stepHours);
      ui.modelSelect.value = m.model;
      setMode(m.mode);
      setFlow(m.flow);
    }

    function destroy() {
      m.destroyed = true;
      play(false);
      if (m.moveTimer) clearTimeout(m.moveTimer);
      if (m.retryTimer) clearTimeout(m.retryTimer);
      var wasOn = m.on;
      m.on = false;
      pushFlow();
      m.on = wasOn;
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
      pick: pick, load: load, applyColours: applyColours, drawChart: drawChart, destroy: destroy,
      setStepHours: setStepHours, setModel: setModel, setFlow: setFlow, drawIsobars: drawIsobars,
      flowField: flowField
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
    setVariable: function (id) { return current ? current.setMode(id) : (wanted.mode = id); },
    setStepHours: function (h) {
      return current ? current.setStepHours(h) : (wanted.stepHours = Number(h) || 6);
    },
    setModel: function (name) { return current ? current.setModel(name) : (wanted.model = name); },
    setFlow: function (on) { return current ? current.setFlow(on) : (wanted.flow = !!on); },
    setStep: function (i) { return current ? current.setStep(i) : null; },
    play: function (on) { return current ? current.play(on) : false; },
    pick: function (i) { return current ? current.pick(i) : null; },
    state: function () {
      if (!current) return { on: false, mode: wanted.mode, step: 0, steps: 0, status: '' };
      var m = current.m;
      return { on: m.on, mode: m.mode, step: m.step, playing: m.playing,
        steps: m.data && m.data.times ? m.data.times.length : 0,
        cells: m.ids.length, selected: m.selected, status: m.status,
        stepHours: m.stepHours, model: m.model, flow: m.flow,
        isobars: m.iso && m.iso.length !== undefined ? m.iso.length : 0 };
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
    TEMP_MAX: TEMP_MAX,
    VARIABLES: VARIABLES,
    MODELS: MODELS,
    STEP_CHOICES: STEP_CHOICES,
    legendFor: legendFor,
    variableColour: variableColour,
    valueOf: valueOf,
    isobarLines: isobarLines,
    joinSegments: joinSegments,
    windUV: windUV
  };
})(typeof window !== 'undefined' ? window : this);
