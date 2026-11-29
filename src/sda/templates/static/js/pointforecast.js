// Point forecast for the WorldView globe: every model side by side, the
// ensemble spread, a Skew-T sounding, the nearest METAR against the forecast,
// and weather along a route from the directions panel.
//
// What Windy Premium ($24.99/yr) sells as hourly model comparison and its
// route planner, from keyless Open-Meteo (CC BY 4.0):
//   GET  /api/forecast/point?lat=&lon=&models=   hourly series per model for 16
//        days, plus the ECMWF ensemble's 10th, 50th and 90th percentiles
//   GET  /api/forecast/sounding?lat=&lon=&time=&model=   ten pressure levels
//   POST /api/forecast/route   samples every 25 km at the time of passage
// (sda/routes/pointforecast.py).
//
// The panel draws a meteogram (one line per model, the ensemble band behind
// temperature and precipitation, a mark at the chosen hour), a Skew-T log-P
// for the chosen hour (temperature red, dew point green, isotherms skewed 45
// degrees, dry adiabats, levels under the ground left out) and, where an
// aviation weather module answers, the nearest METAR within 30 km beside the
// forecast for its hour. The METAR comes from B5: window.SDAAvWx.nearestMetar
// (lat, lon, km) returning a METAR object or a promise of one, else GET
// /api/avwx/metar?south=&west=&north=&east= (B5's {items: [{id, raw, obs_time,
// lat, lon, temp_c, wdir, wspd_kt}]}, or a list, or GeoJSON features); when neither answers the row is simply left out.
//
// Everything drawn says what it is when clicked: the place marker and each
// route sample are Entities with properties.type and detail_rows.
//
//   SDAPointForecast.open({lat, lon, time}) / setModels([...]) / setVariable(id)
//   SDAPointForecast.setHour(i) / routeWeather(route, {mount, depart}) / clearRoute()
//   SDAPointForecast.skewtAxes(w, h), meteogramSeries(data, id), nearestMetar(list, lat, lon)
//
// Page wiring: an EXTENSIONS entry { global: 'SDAPointForecast', mount:
// 'ext-pointforecast' } with a mount div. Text is only ever set with
// textContent. Geodetic degrees only.
(function (global) {
  'use strict';

  var STYLE_ID = 'sda-pointforecast-style';
  var PANEL_TITLE = 'Point forecast';
  var DEG = '\u00b0';
  var STATIC_TEXT = 'The point forecast needs the live server.';
  var CREDIT = 'Forecasts: Open-Meteo.com (CC BY 4.0): ECMWF IFS and ensemble, NOAA GFS, ' +
    'DWD ICON and the regional models named. METAR: aviationweather.gov when present.';
  var MODEL_CHOICES = [
    { id: 'ecmwf_ifs025', label: 'ECMWF' }, { id: 'gfs_seamless', label: 'GFS' },
    { id: 'icon_seamless', label: 'ICON' }, { id: 'best', label: 'BEST' },
    { id: 'icon_d2', label: 'ICON-D2' }, { id: 'meteofrance_arome_france_hd', label: 'AROME' },
    { id: 'ncep_hrrr_conus', label: 'HRRR' }, { id: 'ukmo_uk_deterministic_2km', label: 'UKV' }
  ];
  var DEFAULT_MODELS = ['ecmwf_ifs025', 'gfs_seamless', 'icon_seamless'];
  var MAX_MODELS = 4;
  var MODEL_COLOURS = ['#ffb000', '#4da3ff', '#38d39f', '#ff6b9b'];
  var SERIES = [
    { id: 'temperature_2m', label: 'Temperature', units: DEG + 'C', band: true },
    { id: 'precipitation', label: 'Precipitation', units: 'mm/h', band: true, floor: 0 },
    { id: 'wind_speed_10m', label: 'Wind, 10 m', units: 'km/h', floor: 0 },
    { id: 'wind_gusts_10m', label: 'Gusts, 10 m', units: 'km/h', floor: 0 },
    { id: 'cloud_cover', label: 'Cloud cover', units: '%', floor: 0 },
    { id: 'pressure_msl', label: 'Pressure, sea level', units: 'hPa' }
  ];
  var METAR_KM = 30;
  var SKEW_P_BOTTOM = 1050;
  var SKEW_P_TOP = 200;
  var SKEW_T_MIN = -40;
  var SKEW_T_MAX = 40;
  var SKEW_ISOBARS = [1000, 850, 700, 500, 400, 300, 250, 200];
  var LEVEL_COLOURS = { ok: '#38d39f', watch: '#ffb000', warn: '#ff4d4d' };
  var SOUNDING_DEBOUNCE_MS = 400;

  var current = null;
  var wanted = { models: DEFAULT_MODELS.slice(), variable: 'temperature_2m' };

  // ------------------------------------------------------------------ pure parts

  function isNum(v) { return typeof v === 'number' && isFinite(v); }

  function parseTime(iso) {
    var text = String(iso || '');
    var ms = Date.parse(/Z$|[+-]\d\d:?\d\d$/.test(text) ? text : text + 'Z');
    return isFinite(ms) ? ms : null;
  }

  function two(n) { return n < 10 ? '0' + n : String(n); }

  function hourLabel(iso) {
    var ms = parseTime(iso);
    if (ms === null) return '--';
    var d = new Date(ms);
    var days = ['Sun', 'Mon', 'Tue', 'Wed', 'Thu', 'Fri', 'Sat'];
    return days[d.getUTCDay()] + ' ' + d.getUTCDate() + ' ' + two(d.getUTCHours()) + ':00 UTC';
  }

  // A passage time to the minute: 'Tue 24 08:25 UTC'.
  function clockLabel(iso) {
    var ms = parseTime(iso);
    if (ms === null) return '--';
    var d = new Date(ms);
    return hourLabel(iso).replace(/\d\d:00 UTC$/, two(d.getUTCHours()) + ':' +
      two(d.getUTCMinutes()) + ' UTC');
  }

  function fmtLatLon(lat, lon) {
    return Math.abs(lat).toFixed(2) + (lat >= 0 ? ' N, ' : ' S, ') +
      Math.abs(lon).toFixed(2) + (lon >= 0 ? ' E' : ' W');
  }

  function nearestIndex(times, ms) {
    var best = 0, gap = Infinity;
    (times || []).forEach(function (t, i) {
      var x = parseTime(t);
      if (x !== null && Math.abs(x - ms) < gap) { gap = Math.abs(x - ms); best = i; }
    });
    return best;
  }

  function seriesSpec(id) {
    for (var i = 0; i < SERIES.length; i++) if (SERIES[i].id === id) return SERIES[i];
    return SERIES[0];
  }

  // The meteogram's lines: one per model that answered, with its colour, plus
  // the ensemble band aligned to the models' hours where the variable has one.
  function meteogramSeries(data, id) {
    var spec = seriesSpec(id);
    var out = { label: spec.label, units: spec.units, lines: [], band: null };
    if (!data || !data.series) return out;
    (data.models || Object.keys(data.series)).forEach(function (model, i) {
      var s = data.series[model];
      if (!s || !s[spec.id]) return;
      out.lines.push({ model: model,
        label: (data.model_labels && data.model_labels[model]) || model,
        colour: MODEL_COLOURS[i % MODEL_COLOURS.length], values: s[spec.id] });
    });
    var ens = data.ensemble;
    if (spec.band && ens && ens[spec.id] && ens.times) {
      var at = {};
      ens.times.forEach(function (t, i) { at[t] = i; });
      var band = { p10: [], p50: [], p90: [] };
      (data.times || []).forEach(function (t) {
        var i = at[t];
        ['p10', 'p50', 'p90'].forEach(function (k) {
          var v = i === undefined ? null : ens[spec.id][k][i];
          band[k].push(isNum(v) ? v : null);
        });
      });
      out.band = band;
    }
    return out;
  }

  // Skew-T log-P geometry for a w by h canvas: y is log pressure (1050 hPa at
  // the bottom, 200 at the top); an isotherm leans right one pixel per pixel
  // of height, so the 45-degree skew of the standard chart.
  function skewtAxes(w, h) {
    var pad = { l: 28, r: 44, t: 8, b: 18 };
    var W = w - pad.l - pad.r, H = h - pad.t - pad.b;
    var lnB = Math.log(SKEW_P_BOTTOM), lnT = Math.log(SKEW_P_TOP);
    function y(p) { return pad.t + H * (Math.log(p) - lnT) / (lnB - lnT); }
    function x(t, p) {
      return pad.l + W * (t - SKEW_T_MIN) / (SKEW_T_MAX - SKEW_T_MIN) + (pad.t + H - y(p));
    }
    var isotherms = [];
    for (var t = -100; t <= SKEW_T_MAX; t += 10) isotherms.push(t);
    return { pad: pad, width: w, height: h, x: x, y: y, pTop: SKEW_P_TOP, pBottom: SKEW_P_BOTTOM,
      tMin: SKEW_T_MIN, tMax: SKEW_T_MAX, isobars: SKEW_ISOBARS.slice(), isotherms: isotherms };
  }

  // Temperature (C) on the dry adiabat of potential temperature theta (K).
  function dryAdiabat(theta, p) { return theta * Math.pow(p / 1000, 0.2857) - 273.15; }

  function haversineKm(lat1, lon1, lat2, lon2) {
    var r = Math.PI / 180;
    var a = Math.sin((lat2 - lat1) * r / 2), b = Math.sin((lon2 - lon1) * r / 2);
    var h = a * a + Math.cos(lat1 * r) * Math.cos(lat2 * r) * b * b;
    return 2 * 6371.0088 * Math.asin(Math.min(1, Math.sqrt(h)));
  }

  function pick() {
    for (var i = 0; i < arguments.length; i++) {
      if (arguments[i] !== undefined && arguments[i] !== null && arguments[i] !== '') {
        return arguments[i];
      }
    }
    return null;
  }

  // One METAR in whatever shape B5 answers (aviationweather.gov's JSON names,
  // or snake_case, or a GeoJSON feature) as {station, raw, lat, lon, ...}.
  function normaliseMetar(o) {
    if (!o || typeof o !== 'object') return null;
    var props = o.properties && typeof o.properties === 'object' ? o.properties : o;
    var coords = o.geometry && Array.isArray(o.geometry.coordinates)
      ? o.geometry.coordinates : null;
    var lat = Number(pick(props.lat, props.latitude, coords ? coords[1] : null));
    var lon = Number(pick(props.lon, props.longitude, coords ? coords[0] : null));
    var raw = pick(props.rawOb, props.raw_text, props.raw, props.rawText);
    if (!isFinite(lat) || !isFinite(lon) || typeof raw !== 'string') return null;
    var obs = pick(props.obsTime, props.obs_time, props.observation_time, props.observed,
      props.reportTime, props.time);
    var obsMs = typeof obs === 'number' ? (obs < 1e12 ? obs * 1000 : obs) : parseTime(obs);
    function num(v) {
      var n = Number(v);
      return v === null || v === undefined || !isFinite(n) ? null : n;
    }
    return { station: String(pick(props.icaoId, props.station_id, props.station, props.id,
      props.icao) || 'METAR'), name: pick(props.name, props.site) || '', raw: raw, lat: lat,
      lon: lon, obs_ms: obsMs, temp_c: num(pick(props.temp, props.temp_c)),
      dewp_c: num(pick(props.dewp, props.dewp_c, props.dewpoint_c)),
      wind_dir: num(pick(props.wdir, props.wind_dir_degrees, props.wind_dir)),
      wind_kt: num(pick(props.wspd, props.wspd_kt, props.wind_speed_kt, props.wind_kt)) };
  }

  function metarList(body) {
    if (Array.isArray(body)) return body;
    if (!body || typeof body !== 'object') return [];
    return body.metars || body.stations || body.features || body.items || body.data || [];
  }

  // The nearest METAR within maxKm (default 30) of the place, with distance_km.
  function nearestMetar(list, lat, lon, maxKm) {
    var limit = isNum(maxKm) ? maxKm : METAR_KM;
    var best = null;
    metarList(list).forEach(function (o) {
      var mt = normaliseMetar(o);
      if (!mt) return;
      var d = haversineKm(lat, lon, mt.lat, mt.lon);
      if (d <= limit && (!best || d < best.distance_km)) {
        mt.distance_km = Math.round(d * 10) / 10;
        best = mt;
      }
    });
    return best;
  }

  function routeRows(s) {
    function v(x, units, digits) { return isNum(x) ? x.toFixed(digits || 0) + ' ' + units : null; }
    return [
      ['AT', 'km ' + s.km + ', ' + clockLabel(s.time)],
      ['WEATHER', s.words || null],
      ['TEMPERATURE', v(s.temperature_2m, DEG + 'C', 1)],
      ['PRECIPITATION', v(s.precipitation, 'mm in the hour', 1)],
      ['WIND', v(s.wind_speed_10m, 'km/h')],
      ['GUSTS', v(s.wind_gusts_10m, 'km/h')],
      ['VISIBILITY', isNum(s.visibility) ? (s.visibility / 1000).toFixed(1) + ' km' : null],
      ['CLOUD', v(s.cloud_cover, '%')],
      ['DRIVING', s.level === 'warn' ? 'warning: thunder, ice, heavy snow, gusts or fog'
        : s.level === 'watch' ? 'take care: rain, snow, wind or poor visibility' : 'no concern'],
      ['PLACE', fmtLatLon(s.lat, s.lon)],
      ['SOURCE', 'Open-Meteo.com (CC BY 4.0), the forecast hour nearest the passage']
    ];
  }

  function routeSummary(samples) {
    if (!samples || !samples.length) return 'No weather along this route.';
    var warn = samples.filter(function (s) { return s.level === 'warn'; }).length;
    var watch = samples.filter(function (s) { return s.level === 'watch'; }).length;
    var temps = samples.filter(function (s) { return isNum(s.temperature_2m); });
    var gusts = samples.filter(function (s) { return isNum(s.wind_gusts_10m); });
    var parts = [samples.length + ' places'];
    parts.push(warn ? warn + ' with a warning' : 'no warnings');
    if (watch) parts.push(watch + ' to watch');
    if (temps.length) {
      var cold = temps.reduce(function (a, b) {
        return b.temperature_2m < a.temperature_2m ? b : a;
      });
      parts.push('coldest ' + cold.temperature_2m.toFixed(0) + ' ' + DEG + 'C at km ' + cold.km);
    }
    if (gusts.length) {
      var g = gusts.reduce(function (a, b) { return b.wind_gusts_10m > a.wind_gusts_10m ? b : a; });
      parts.push('strongest gusts ' + Math.round(g.wind_gusts_10m) + ' km/h at km ' + g.km);
    }
    return 'Weather along the route: ' + parts.join(', ') + '.';
  }

  // ------------------------------------------------------------------ module

  function el(tag, cls, text) {
    var e = global.document.createElement(tag);
    if (cls) e.className = cls;
    if (text !== undefined && text !== null) e.textContent = String(text);
    return e;
  }

  var STYLE_CSS = [
    '.pfc-note { font-size: 9px; color: var(--hud-dim, #a5abb3); margin-bottom: 5px; ' +
      'line-height: 1.4; }',
    '.pfc-row { display: flex; gap: 3px; margin-bottom: 4px; align-items: center; ' +
      'flex-wrap: wrap; }',
    '.pfc-row .mode-btn { flex: 1; font-size: 8px; padding: 3px 2px; }',
    '.pfc-select { flex: 1; font-size: 9px; background: rgba(0,0,0,0.6); ' +
      'color: var(--hud-text, #8ab4f8); ' +
      'border: 1px solid rgba(138,180,248,0.35); padding: 2px; }',
    '.pfc-head { font-size: 9px; color: var(--hud-text, #8ab4f8); margin-top: 4px; }',
    '.pfc-canvas { width: 100%; display: block; margin-top: 3px; background: rgba(0,0,0,0.35); ' +
      'border: 1px solid rgba(138,180,248,0.25); }',
    '.pfc-keys { display: flex; flex-wrap: wrap; gap: 6px; font-size: 8px; margin-top: 2px; }',
    '.pfc-status { font-size: 9px; color: var(--hud-text, #8ab4f8); min-height: 11px; ' +
      'line-height: 1.4; }',
    '.pfc-metar { font-size: 9px; color: #cfe6ff; margin-top: 4px; line-height: 1.4; ' +
      'word-break: break-word; }',
    '.pfc-credit { font-size: 8px; color: var(--hud-dim, #a5abb3); opacity: 0.8; ' +
      'margin-top: 5px; line-height: 1.3; }',
    '.pfc-route { font-size: 9px; margin-top: 4px; line-height: 1.4; }',
    '.pfc-route-row { display: flex; gap: 4px; align-items: baseline; cursor: pointer; }',
    '.pfc-dot { width: 7px; height: 7px; border-radius: 50%; flex: 0 0 7px; }'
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
    var C = global.Cesium;
    var m = {
      place: null, data: null, hour: 0, models: wanted.models.slice(), variable: wanted.variable,
      seq: 0, sounding: null, soundingSeq: 0, soundingTimer: null, metar: null, status: '',
      ds: null, routeDs: null, route: null, routeSeq: 0, destroyed: false
    };
    var ui = { modelBtns: {} };

    function setStatus(text) {
      m.status = text || '';
      if (ui.status) ui.status.textContent = m.status;
    }

    function button(label, title, fn) {
      var b = el('button', 'mode-btn', label);
      b.setAttribute('type', 'button');
      if (title) b.setAttribute('title', title);
      b.addEventListener('click', fn);
      return b;
    }

    function setPressed(btn, on) {
      if (!btn) return;
      btn.classList.toggle('active', !!on);
      btn.setAttribute('aria-pressed', on ? 'true' : 'false');
    }

    // -------- globe

    function dataSource(name, key) {
      if (m[key] || !C || !C.CustomDataSource || !viewer.dataSources) return m[key];
      m[key] = new C.CustomDataSource(name);
      viewer.dataSources.add(m[key]);
      return m[key];
    }

    function markPlace() {
      var ds = dataSource('sda-pointforecast', 'ds');
      if (!ds || !m.place) return;
      ds.entities.removeAll();
      var p = m.place;
      var g = { pixelSize: 11, color: C.Color.fromCssColorString('#7fd0ff'),
        outlineColor: C.Color.BLACK, outlineWidth: 2,
        disableDepthTestDistance: Number.POSITIVE_INFINITY };
      if (C.HeightReference) g.heightReference = C.HeightReference.CLAMP_TO_GROUND;
      ds.entities.add({
        id: 'sdapfc-place', name: 'Point forecast at ' + fmtLatLon(p.lat, p.lon),
        position: C.Cartesian3.fromDegrees(p.lon, p.lat), point: g,
        properties: { type: 'Point forecast', detail_rows: [
          ['PLACE', fmtLatLon(p.lat, p.lon)],
          ['MODELS', m.models.join(', ')],
          ['HOUR', m.data && m.data.times ? hourLabel(m.data.times[m.hour]) : null],
          ['SOURCE', 'Open-Meteo.com (CC BY 4.0)']] }
      });
    }

    function mapCentre() {
      var d = 180 / Math.PI;
      try {
        var canvas = viewer.scene.canvas;
        if (C.Cartesian2 && viewer.camera.pickEllipsoid && canvas) {
          var mid = new C.Cartesian2((canvas.clientWidth || canvas.width) / 2,
            (canvas.clientHeight || canvas.height) / 2);
          var hit = viewer.camera.pickEllipsoid(mid,
            viewer.scene.globe && viewer.scene.globe.ellipsoid);
          if (hit) {
            var c = C.Cartographic.fromCartesian(hit);
            return { lat: c.latitude * d, lon: c.longitude * d };
          }
        }
      } catch (e) { /* fall through */ }
      var cam = viewer.camera.positionCartographic;
      return cam ? { lat: cam.latitude * d, lon: cam.longitude * d } : null;
    }

    // -------- drawing

    function drawMeteogram() {
      var canvas = ui.meteogram;
      if (!canvas || typeof canvas.getContext !== 'function' || !m.data) return null;
      var g = canvas.getContext('2d');
      if (!g) return null;
      var w = canvas.width = 300, h = canvas.height = 130;
      var pad = { l: 30, r: 6, t: 8, b: 16 };
      var ser = meteogramSeries(m.data, m.variable);
      var spec = seriesSpec(m.variable);
      var all = [];
      ser.lines.forEach(function (ln) {
        ln.values.forEach(function (v) { if (isNum(v)) all.push(v); });
      });
      if (ser.band) {
        ser.band.p10.concat(ser.band.p90).forEach(function (v) { if (isNum(v)) all.push(v); });
      }
      g.clearRect(0, 0, w, h);
      if (!all.length) return ser;
      var lo = Math.min.apply(null, all), hi = Math.max.apply(null, all);
      if (isNum(spec.floor)) lo = Math.min(lo, spec.floor);
      if (hi - lo < 1) hi = lo + 1;
      var n = (m.data.times || []).length;
      var x = function (i) { return pad.l + (w - pad.l - pad.r) * i / Math.max(1, n - 1); };
      var y = function (v) { return pad.t + (h - pad.t - pad.b) * (1 - (v - lo) / (hi - lo)); };
      g.font = '8px sans-serif';
      g.strokeStyle = 'rgba(138,180,248,0.15)';
      g.fillStyle = 'rgba(138,180,248,0.7)';
      for (var d = 0; d < n; d += 24) {
        g.beginPath(); g.moveTo(x(d), pad.t); g.lineTo(x(d), h - pad.b); g.stroke();
        var ms = parseTime(m.data.times[d]);
        if (ms !== null && (d / 24) % 2 === 0) {
          g.fillText(String(new Date(ms).getUTCDate()), x(d) + 1, h - 5);
        }
      }
      if (ser.band) {
        g.fillStyle = 'rgba(200,200,220,0.22)';
        g.beginPath();
        var started = false, back = [];
        ser.band.p90.forEach(function (v, i) {
          var lo10 = ser.band.p10[i];
          if (!isNum(v) || !isNum(lo10)) return;
          if (!started) { g.moveTo(x(i), y(v)); started = true; } else g.lineTo(x(i), y(v));
          back.push([x(i), y(lo10)]);
        });
        for (var k = back.length - 1; k >= 0; k--) g.lineTo(back[k][0], back[k][1]);
        if (started) g.fill();
      }
      ser.lines.forEach(function (ln) {
        g.strokeStyle = ln.colour;
        g.lineWidth = 1.3;
        g.beginPath();
        var on = false;
        ln.values.forEach(function (v, i) {
          if (!isNum(v)) { on = false; return; }
          if (!on) { g.moveTo(x(i), y(v)); on = true; } else g.lineTo(x(i), y(v));
        });
        g.stroke();
      });
      g.fillStyle = '#8ab4f8';
      g.fillText(hi.toFixed(hi - lo < 10 ? 1 : 0), 2, pad.t + 6);
      g.fillText(lo.toFixed(hi - lo < 10 ? 1 : 0), 2, h - pad.b);
      g.strokeStyle = '#ffffff';
      g.lineWidth = 1;
      g.beginPath(); g.moveTo(x(m.hour), pad.t); g.lineTo(x(m.hour), h - pad.b); g.stroke();
      return ser;
    }

    function drawSkewT() {
      var canvas = ui.skewt;
      if (!canvas || typeof canvas.getContext !== 'function') return false;
      var snd = m.sounding;
      canvas.style.display = snd && snd.levels ? 'block' : 'none';
      if (!snd || !snd.levels) return false;
      var g = canvas.getContext('2d');
      if (!g) return false;
      var w = canvas.width = 300, h = canvas.height = 260;
      var ax = skewtAxes(w, h);
      var left = ax.pad.l, right = w - ax.pad.r, top = ax.pad.t, bottom = h - ax.pad.b;
      g.clearRect(0, 0, w, h);
      g.save();
      g.beginPath(); g.rect(left, top, right - left, bottom - top); g.clip();
      g.lineWidth = 1;
      ax.isotherms.forEach(function (t) {
        g.strokeStyle = t === 0 ? 'rgba(90,160,255,0.8)' : 'rgba(138,180,248,0.18)';
        g.beginPath(); g.moveTo(ax.x(t, ax.pBottom), ax.y(ax.pBottom));
        g.lineTo(ax.x(t, ax.pTop), ax.y(ax.pTop)); g.stroke();
      });
      g.strokeStyle = 'rgba(120,200,120,0.15)';
      for (var th = 250; th <= 420; th += 10) {
        g.beginPath();
        for (var p = ax.pBottom; p >= ax.pTop; p -= 25) {
          var px = ax.x(dryAdiabat(th, p), p), py = ax.y(p);
          if (p === ax.pBottom) g.moveTo(px, py); else g.lineTo(px, py);
        }
        g.stroke();
      }
      var above = snd.levels.filter(function (lv) { return !lv.below_ground; });
      [['t', '#ff4d4d'], ['td', '#38d39f']].forEach(function (pair) {
        g.strokeStyle = pair[1];
        g.lineWidth = 2;
        g.beginPath();
        var on = false;
        above.forEach(function (lv) {
          var v = lv[pair[0]];
          if (!isNum(v)) { on = false; return; }
          if (!on) { g.moveTo(ax.x(v, lv.hpa), ax.y(lv.hpa)); on = true; }
          else g.lineTo(ax.x(v, lv.hpa), ax.y(lv.hpa));
        });
        g.stroke();
      });
      g.restore();
      g.font = '8px sans-serif';
      g.fillStyle = 'rgba(138,180,248,0.8)';
      g.strokeStyle = 'rgba(138,180,248,0.3)';
      ax.isobars.forEach(function (p) {
        g.beginPath(); g.moveTo(left, ax.y(p)); g.lineTo(right, ax.y(p)); g.stroke();
        g.fillText(String(p), 2, ax.y(p) + 3);
      });
      g.fillStyle = '#cfe6ff';
      above.forEach(function (lv) {
        if (isNum(lv.wind_kmh) && isNum(lv.wind_dir)) {
          g.fillText(Math.round(lv.wind_dir) + '/' + Math.round(lv.wind_kmh), right + 2,
            ax.y(lv.hpa) + 3);
        }
      });
      for (var t = ax.tMin; t <= ax.tMax; t += 20) {
        g.fillText(String(t), ax.x(t, ax.pBottom) - 6, h - 5);
      }
      return true;
    }

    function showHour() {
      var times = m.data ? m.data.times : [];
      if (ui.hourText) ui.hourText.textContent = times.length ? hourLabel(times[m.hour]) : '--';
      if (ui.slider) {
        ui.slider.setAttribute('max', String(Math.max(0, times.length - 1)));
        ui.slider.value = String(m.hour);
      }
      drawMeteogram();
      showMetar();
    }

    function showKeys() {
      if (!ui.keys) return;
      ui.keys.replaceChildren();
      var ser = meteogramSeries(m.data, m.variable);
      ser.lines.forEach(function (ln) {
        var k = el('span', null, ln.label);
        k.style.color = ln.colour;
        ui.keys.appendChild(k);
      });
      if (ser.band) {
        var b = el('span', null, 'ECMWF ensemble 10 to 90%' +
          (m.data.ensemble && m.data.ensemble.members
            ? ' (' + m.data.ensemble.members + ' members)' : ''));
        b.style.color = '#c8c8dc';
        ui.keys.appendChild(b);
      }
    }

    // -------- METAR (B5) beside the forecast

    function findMetar(lat, lon) {
      var av = global.SDAAvWx;
      if (av && typeof av.nearestMetar === 'function') {
        try {
          return Promise.resolve(av.nearestMetar(lat, lon, METAR_KM)).then(function (o) {
            var mt = normaliseMetar(o);
            if (mt) mt.distance_km = Math.round(haversineKm(lat, lon, mt.lat, mt.lon) * 10) / 10;
            return mt && mt.distance_km <= METAR_KM ? mt : null;
          }, function () { return null; });
        } catch (e) { return Promise.resolve(null); }
      }
      if (ctx.isStatic || typeof global.fetch !== 'function') return Promise.resolve(null);
      var dLat = METAR_KM / 111;
      var dLon = METAR_KM / (111 * Math.max(0.2, Math.cos(lat * Math.PI / 180)));
      var url = (ctx.api || '') + '/api/avwx/metar?south=' + (lat - dLat).toFixed(3) + '&west=' +
        (lon - dLon).toFixed(3) + '&north=' + (lat + dLat).toFixed(3) + '&east=' +
        (lon + dLon).toFixed(3);
      return global.fetch(url).then(function (r) {
        return r.ok ? r.json() : null;
      }).then(function (body) {
        return body ? nearestMetar(body, lat, lon, METAR_KM) : null;
      }).catch(function () { return null; });
    }

    function showMetar() {
      if (!ui.metar) return;
      var mt = m.metar;
      ui.metar.replaceChildren();
      ui.metar.style.display = mt ? 'block' : 'none';
      if (!mt || !m.data) return;
      var i = mt.obs_ms ? nearestIndex(m.data.times, mt.obs_ms) : m.hour;
      var first = m.models[0];
      var s = m.data.series && m.data.series[first];
      var ft = s && s.temperature_2m ? s.temperature_2m[i] : null;
      var fw = s && s.wind_speed_10m ? s.wind_speed_10m[i] : null;
      ui.metar.appendChild(el('div', null, 'Observed at ' + mt.station +
        (mt.name ? ' (' + mt.name + ')' : '') + ', ' + mt.distance_km + ' km away' +
        (mt.obs_ms ? ', ' + hourLabel(new Date(mt.obs_ms).toISOString()) : '') + ':'));
      ui.metar.appendChild(el('div', null, mt.raw));
      var obs = [];
      if (isNum(mt.temp_c)) obs.push(mt.temp_c + ' ' + DEG + 'C');
      if (isNum(mt.wind_kt)) {
        obs.push('wind ' + (isNum(mt.wind_dir) ? mt.wind_dir + DEG + ' ' : '') +
          mt.wind_kt + ' kt (' + Math.round(mt.wind_kt * 1.852) + ' km/h)');
      }
      var fc = [];
      if (isNum(ft)) fc.push(ft.toFixed(1) + ' ' + DEG + 'C');
      if (isNum(fw)) fc.push('wind ' + Math.round(fw) + ' km/h');
      ui.metar.appendChild(el('div', null, 'Observed ' + (obs.join(', ') || 'see the report') +
        '; ' + ((m.data.model_labels && m.data.model_labels[first]) || first) + ' for ' +
        hourLabel(m.data.times[i]) + ': ' + (fc.join(', ') || 'no value') + '.'));
    }

    // -------- data

    function loadSounding() {
      if (!m.place || !m.data || ctx.isStatic) return Promise.resolve(null);
      var seq = ++m.soundingSeq;
      var t = m.data.times[m.hour];
      var model = m.models[0] || 'best';
      var url = (ctx.api || '') + '/api/forecast/sounding?lat=' + m.place.lat +
        '&lon=' + m.place.lon +
        '&time=' + encodeURIComponent(t) + '&model=' + encodeURIComponent(model);
      if (ui.skewHead) ui.skewHead.textContent = 'Skew-T for ' + hourLabel(t) + ': loading...';
      return global.fetch(url).then(function (r) { return r.json(); }).then(function (body) {
        if (seq !== m.soundingSeq) return null;
        if (!body || body.error || !body.levels) {
          m.sounding = null;
          if (ui.skewHead) {
            ui.skewHead.textContent = 'Skew-T: ' + ((body && (body.error || body.detail)) ||
              'no sounding for this hour.');
          }
          drawSkewT();
          return null;
        }
        m.sounding = body;
        if (ui.skewHead) {
          ui.skewHead.textContent = 'Skew-T log-P, ' + hourLabel(body.time) + ', ' +
            (body.model_label || model) + ': temperature red, dew point green, 0 ' + DEG +
            'C blue; wind dir/km/h at right' +
            (body.levels.some(function (lv) { return lv.below_ground; })
              ? '; levels under the ground left out' : '');
        }
        drawSkewT();
        return body;
      }).catch(function () {
        if (seq !== m.soundingSeq) return null;
        if (ui.skewHead) ui.skewHead.textContent = 'Skew-T: the sounding did not load.';
        return null;
      });
    }

    function scheduleSounding() {
      if (m.soundingTimer) clearTimeout(m.soundingTimer);
      m.soundingTimer = setTimeout(function () { m.soundingTimer = null; loadSounding(); },
        SOUNDING_DEBOUNCE_MS);
    }

    function load(timeIso) {
      if (!m.place) {
        setStatus('Pick a place: a forecast cell, or the map centre.');
        return Promise.resolve(null);
      }
      if (ctx.isStatic) { setStatus(STATIC_TEXT); return Promise.resolve(null); }
      var seq = ++m.seq;
      var p = m.place;
      var url = (ctx.api || '') + '/api/forecast/point?lat=' + p.lat + '&lon=' + p.lon +
        '&models=' + encodeURIComponent(m.models.join(','));
      setStatus('Loading ' + m.models.length + ' models and the ensemble for ' +
        fmtLatLon(p.lat, p.lon) + '...');
      if (ui.root && ui.root.classList) ui.root.classList.remove('collapsed');
      return global.fetch(url).then(function (r) {
        if (!r.ok) {
          return r.json().catch(function () { return {}; }).then(function (b) {
            throw new Error((b && typeof b.detail === 'string') ? b.detail : 'HTTP ' + r.status);
          });
        }
        return r.json();
      }).then(function (body) {
        if (seq !== m.seq) return null;
        if (!body || body.error || !body.times) {
          setStatus((body && body.error) || 'The point forecast came back empty.');
          return null;
        }
        var keep = m.data && m.data.times ? m.data.times[m.hour] : null;
        m.data = body;
        var want = timeIso ? parseTime(timeIso) : (keep ? parseTime(keep) : Date.now());
        m.hour = nearestIndex(body.times, want === null ? Date.now() : want);
        var runs = body.model_runs || {};
        var runText = Object.keys(runs).map(function (k) {
          return ((body.model_labels && body.model_labels[k]) || k) + ' run ' +
            runs[k].replace('T', ' ').replace('Z', ' UTC');
        }).join('; ');
        setStatus(fmtLatLon(body.lat, body.lon) + (isNum(body.elevation_m) ? ', model ground ' +
          body.elevation_m + ' m' : '') + '. ' + (runText ? runText + '. ' : '') +
          (body.ensemble_error ? body.ensemble_error : ''));
        markPlace();
        showKeys();
        showHour();
        m.metar = null;
        findMetar(body.lat, body.lon).then(function (mt) {
          if (seq !== m.seq) return;
          m.metar = mt;
          showMetar();
        });
        loadSounding();
        return body;
      }).catch(function (err) {
        if (seq !== m.seq) return null;
        setStatus('The point forecast did not load (' + ((err && err.message) || 'no answer') +
          ').');
        return null;
      });
    }

    function open(place) {
      if (!place || !isNum(place.lat) || !isNum(place.lon)) return Promise.resolve(null);
      m.place = { lat: Math.round(place.lat * 100) / 100, lon: Math.round(place.lon * 100) / 100 };
      m.data = null;
      m.sounding = null;
      return load(place.time || null);
    }

    function setHour(i) {
      var n = m.data && m.data.times ? m.data.times.length : 0;
      if (!n) return m.hour;
      m.hour = Math.max(0, Math.min(n - 1, Math.round(Number(i) || 0)));
      showHour();
      scheduleSounding();
      return m.hour;
    }

    function setVariable(id) {
      m.variable = wanted.variable = seriesSpec(id).id;
      if (ui.varSelect) ui.varSelect.value = m.variable;
      showKeys();
      drawMeteogram();
      return m.variable;
    }

    function setModels(list) {
      var ok = (list || []).filter(function (id) {
        return MODEL_CHOICES.some(function (c) { return c.id === id; });
      }).slice(0, MAX_MODELS);
      m.models = wanted.models = ok.length ? ok : DEFAULT_MODELS.slice();
      Object.keys(ui.modelBtns).forEach(function (id) {
        setPressed(ui.modelBtns[id], m.models.indexOf(id) >= 0);
      });
      return m.models;
    }

    function toggleModel(id) {
      var at = m.models.indexOf(id);
      var next = m.models.slice();
      if (at >= 0) { if (next.length > 1) next.splice(at, 1); }
      else if (next.length < MAX_MODELS) next.push(id);
      else { setStatus('Up to four models at once.'); return m.models; }
      setModels(next);
      if (m.place) load();
      return m.models;
    }

    // -------- route weather (the directions panel's button)

    function clearRoute() {
      m.routeSeq++;
      m.route = null;
      if (m.routeDs) m.routeDs.entities.removeAll();
    }

    function drawRoute(samples) {
      var ds = dataSource('sda-route-weather', 'routeDs');
      if (!ds) return 0;
      ds.entities.removeAll();
      samples.forEach(function (s, i) {
        var g = { pixelSize: 10,
          color: C.Color.fromCssColorString(LEVEL_COLOURS[s.level] || '#38d39f'),
          outlineColor: C.Color.BLACK, outlineWidth: 2,
          disableDepthTestDistance: Number.POSITIVE_INFINITY };
        if (C.HeightReference) g.heightReference = C.HeightReference.CLAMP_TO_GROUND;
        var label = { text: (isNum(s.temperature_2m) ? Math.round(s.temperature_2m) + DEG : '') ,
          font: '600 11px sans-serif', fillColor: C.Color.WHITE, outlineColor: C.Color.BLACK,
          outlineWidth: 3, pixelOffset: new C.Cartesian2(0, -14),
          disableDepthTestDistance: Number.POSITIVE_INFINITY };
        if (C.LabelStyle) label.style = C.LabelStyle.FILL_AND_OUTLINE;
        if (C.HeightReference) label.heightReference = C.HeightReference.CLAMP_TO_GROUND;
        ds.entities.add({
          id: 'sdapfc-route-' + i,
          name: 'Weather at km ' + s.km + ', ' + clockLabel(s.time),
          position: C.Cartesian3.fromDegrees(s.lon, s.lat),
          point: g, label: label,
          properties: { type: 'Route weather', detail_rows: routeRows(s) }
        });
      });
      return samples.length;
    }

    function renderRouteList(mount, body) {
      if (!mount || typeof mount.appendChild !== 'function') return;
      mount.replaceChildren();
      var box = el('div', 'pfc-route');
      if (body.error) {
        box.appendChild(el('div', null, body.error));
        mount.appendChild(box);
        return;
      }
      box.appendChild(el('div', null, routeSummary(body.samples)));
      body.samples.forEach(function (s) {
        var row = el('div', 'pfc-route-row');
        var dot = el('span', 'pfc-dot');
        dot.style.background = LEVEL_COLOURS[s.level] || '#38d39f';
        row.appendChild(dot);
        var when = clockLabel(s.time).replace(/^\w+ \d+ /, '');
        row.appendChild(el('span', null, 'km ' + s.km + ', ' + when +
          ': ' + (isNum(s.temperature_2m) ? s.temperature_2m.toFixed(0) + ' ' + DEG + 'C' : '--') +
          (s.words ? ', ' + s.words.toLowerCase() : '') +
          (isNum(s.wind_gusts_10m) ? ', gusts ' + Math.round(s.wind_gusts_10m) + ' km/h' : '')));
        row.addEventListener('click', function () {
          if (viewer.camera && viewer.camera.flyTo && C.Cartesian3) {
            viewer.camera.flyTo({ destination: C.Cartesian3.fromDegrees(s.lon, s.lat, 40000),
              duration: 1.2 });
          }
          if (ctx.showInfoCard) {
            ctx.showInfoCard({ name: 'Weather at km ' + s.km, type: 'Route weather',
              rows: routeRows(s) });
          }
        });
        box.appendChild(row);
      });
      box.appendChild(el('div', 'pfc-credit', 'Each place at the hour it is passed. ' +
        'Weather: Open-Meteo.com (CC BY 4.0).'));
      mount.appendChild(box);
    }

    // route: the directions answer ({geometry, distance_m, duration_s, steps}).
    function routeWeather(route, opts) {
      opts = opts || {};
      var mount = opts.mount || null;
      if (!route || !route.geometry || route.geometry.length < 2) return Promise.resolve(null);
      if (ctx.isStatic) {
        renderRouteList(mount, { error: STATIC_TEXT, samples: [] });
        return Promise.resolve(null);
      }
      var seq = ++m.routeSeq;
      if (mount) {
        mount.replaceChildren();
        mount.appendChild(el('div', 'pfc-route', 'Asking for the weather along the route...'));
      }
      var body = {
        geometry: route.geometry, distance_m: route.distance_m || 0,
        duration_s: route.duration_s || 0,
        steps: (route.steps || []).map(function (s) {
          return { distance_m: s.distance_m || 0, duration_s: s.duration_s || 0 };
        })
      };
      var depart = opts.depart || (route.legs && route.legs[0] && route.legs[0].depart) || null;
      if (depart) body.depart = depart;
      return global.fetch((ctx.api || '') + '/api/forecast/route', {
        method: 'POST', headers: { 'Content-Type': 'application/json' }, body: JSON.stringify(body)
      }).then(function (r) {
        return r.json().then(function (b) {
          if (!r.ok) {
            throw new Error((b && typeof b.detail === 'string') ? b.detail : 'HTTP ' + r.status);
          }
          return b;
        });
      }).then(function (answer) {
        if (seq !== m.routeSeq) return null;
        m.route = answer;
        if (!answer.error) drawRoute(answer.samples || []);
        renderRouteList(mount, answer);
        return answer;
      }).catch(function (err) {
        if (seq !== m.routeSeq) return null;
        renderRouteList(mount, { error: 'The weather along the route did not load (' +
          ((err && err.message) || 'no answer') + ').', samples: [] });
        return null;
      });
    }

    // -------- panel

    function buildPanel() {
      injectStyle();
      var root = el('div', 'panel collapsed');
      var body = el('div', 'panel-body');
      body.appendChild(el('div', 'pfc-note', 'Every model side by side for 16 days, the ECMWF ' +
        'ensemble spread, a Skew-T for any hour and, where a station is near, its METAR. Open it ' +
        'from a forecast cell or for the map centre.'));
      var row = el('div', 'pfc-row');
      ui.centreBtn = button('FORECAST AT MAP CENTRE', 'Point forecast for the middle of the view',
        function () { var c = mapCentre(); if (c) open(c); });
      row.appendChild(ui.centreBtn);
      body.appendChild(row);
      var mrow = el('div', 'pfc-row');
      MODEL_CHOICES.forEach(function (c) {
        var b = button(c.label, 'Compare ' + c.label + ' (up to four models)',
          function () { toggleModel(c.id); });
        ui.modelBtns[c.id] = b;
        mrow.appendChild(b);
      });
      body.appendChild(mrow);
      ui.varSelect = el('select', 'pfc-select');
      ui.varSelect.setAttribute('title', 'Meteogram variable');
      SERIES.forEach(function (s) {
        var o = el('option', null, s.label + ' (' + s.units + ')');
        o.value = s.id;
        o.setAttribute('value', s.id);
        ui.varSelect.appendChild(o);
      });
      ui.varSelect.addEventListener('change', function (e) {
        setVariable((e && e.target ? e.target : ui.varSelect).value);
      });
      var vrow = el('div', 'pfc-row');
      vrow.appendChild(ui.varSelect);
      body.appendChild(vrow);
      ui.status = el('div', 'pfc-status', ctx.isStatic ? STATIC_TEXT : '');
      ui.status.setAttribute('role', 'status');
      body.appendChild(ui.status);
      ui.meteogram = el('canvas', 'pfc-canvas pfc-meteogram');
      body.appendChild(ui.meteogram);
      ui.keys = el('div', 'pfc-keys');
      body.appendChild(ui.keys);
      var hrow = el('div', 'pfc-row');
      ui.hourText = el('span', 'pfc-head', '--');
      hrow.appendChild(ui.hourText);
      body.appendChild(hrow);
      ui.slider = el('input', 'fcst-range');
      ui.slider.setAttribute('type', 'range');
      ui.slider.setAttribute('min', '0');
      ui.slider.setAttribute('max', '0');
      ui.slider.setAttribute('step', '1');
      ui.slider.setAttribute('title', 'The hour for the Skew-T and the METAR comparison');
      ui.slider.addEventListener('input', function (e) {
        setHour(Number((e && e.target ? e.target : ui.slider).value));
      });
      body.appendChild(ui.slider);
      ui.metar = el('div', 'pfc-metar');
      ui.metar.style.display = 'none';
      body.appendChild(ui.metar);
      ui.skewHead = el('div', 'pfc-head', '');
      body.appendChild(ui.skewHead);
      ui.skewt = el('canvas', 'pfc-canvas pfc-skewt');
      ui.skewt.style.display = 'none';
      body.appendChild(ui.skewt);
      body.appendChild(el('div', 'pfc-credit', CREDIT));
      root.appendChild(el('h3', null, PANEL_TITLE));
      root.appendChild(body);
      ctx.mount.appendChild(root);
      ui.root = root;
      setModels(m.models);
      setVariable(m.variable);
    }

    function destroy() {
      m.destroyed = true;
      m.seq++;
      m.routeSeq++;
      if (m.soundingTimer) clearTimeout(m.soundingTimer);
      [m.ds, m.routeDs].forEach(function (ds) {
        if (!ds || !viewer.dataSources) return;
        try { viewer.dataSources.remove(ds, true); } catch (e) { /* gone */ }
      });
      if (ui.root && ui.root.parentNode) ui.root.parentNode.removeChild(ui.root);
    }

    buildPanel();
    return {
      m: m, ui: ui, open: open, load: load, setHour: setHour, setVariable: setVariable,
      setModels: setModels, toggleModel: toggleModel, routeWeather: routeWeather,
      clearRoute: clearRoute, loadSounding: loadSounding, drawSkewT: drawSkewT,
      drawMeteogram: drawMeteogram, destroy: destroy
    };
  }

  function init(ctx) {
    if (!ctx || !ctx.viewer || !ctx.viewer.scene || !ctx.mount || !global.Cesium) return false;
    if (current) { current.destroy(); current = null; }
    current = createModule(ctx);
    return true;
  }

  global.SDAPointForecast = {
    init: init,
    open: function (place) { return current ? current.open(place) : Promise.resolve(null); },
    setHour: function (i) { return current ? current.setHour(i) : 0; },
    setVariable: function (id) {
      return current ? current.setVariable(id) : (wanted.variable = id);
    },
    setModels: function (list) {
      return current ? current.setModels(list) : (wanted.models = list);
    },
    routeWeather: function (route, opts) {
      return current ? current.routeWeather(route, opts) : Promise.resolve(null);
    },
    clearRoute: function () { if (current) current.clearRoute(); },
    state: function () {
      if (!current) return { place: null, hour: 0, hours: 0, status: '' };
      var m = current.m;
      return { place: m.place, hour: m.hour,
        hours: m.data && m.data.times ? m.data.times.length : 0,
        models: m.models.slice(), variable: m.variable, status: m.status,
        sounding: !!m.sounding, metar: m.metar,
        route: m.route ? (m.route.samples || []).length : 0 };
    },
    instance: function () { return current; },
    destroy: function () { if (current) current.destroy(); current = null; },

    meteogramSeries: meteogramSeries,
    skewtAxes: skewtAxes,
    dryAdiabat: dryAdiabat,
    nearestMetar: nearestMetar,
    normaliseMetar: normaliseMetar,
    routeRows: routeRows,
    routeSummary: routeSummary,
    hourLabel: hourLabel,
    clockLabel: clockLabel,
    MODEL_CHOICES: MODEL_CHOICES,
    SERIES: SERIES,
    LEVEL_COLOURS: LEVEL_COLOURS
  };
})(typeof window !== 'undefined' ? window : this);
