// Marine weather, tides, nautical charts and vessel traffic density on the
// WorldView globe (task B8): the free counterpart of Windy's wave and tide tab,
// VesselFinder Premium's charts and density map, MarineTraffic's weather on the
// track and Gaia GPS's OpenSeaMap overlay.
//
// Data (sda/routes/marine.py, sda/marine.py):
//   /api/marine/grid      waves, sea temperature and currents, 3-hour steps for
//                         7 days on at most 12 by 8 cells over the view
//   /api/marine/point     a place's 7-day series with the model's highs and lows
//   /api/marine/along     wind, waves and swell at places along a ship's track
//   /api/marine/charts    which chart and density layers have data in the view
//   /api/marine/density/sample  Vantage's own sample of the ships it has heard
//   /api/tides/stations, /api/tides/{id}  NOAA CO-OPS and CHS tide tables
// Chart tiles come straight from their servers in the browser: OpenSeaMap sea
// marks (CC BY-SA), NOAA ENC charts as WMS (US waters, public domain) and
// EMODnet vessel density as WMS (Europe, CC BY 4.0). Where the view is outside
// a layer's coverage its coverage is drawn as a dashed outline and the panel
// says why, never a blank layer.
//
// The ship card (vesselcard.js) gains a "Weather here" section through
// SDAVesselCard.addSection: wind, waves and swell at the ship now and at
// points along its estimated route (or its course held), each marked as model
// and not for navigation.
//
// Click contract: grid cells (sdaBackground, so ships inside still answer
// first), current arrows, tide stations and sample cells carry name,
// properties.type, detail_rows and an sdaPick that opens the shared info card.
// No text is ever set as HTML. Frames: geodetic degrees only.

(function (global) {
  'use strict';

  var PANEL_TITLE = 'Marine: waves, tides, charts';
  var NOT_FOR_NAV = 'Not for navigation. These are model forecasts; Open-Meteo says its ' +
    'marine data is not suitable for coastal navigation and that accuracy near coasts is ' +
    'limited. Use official charts, tide tables and notices to mariners.';
  var OWN_SAMPLE_LABEL = "Vantage's own sample, not global density";
  var STATIC_NOTE = 'The static demo has no server, so the marine layers are off here.';
  var MOVE_DELAY_MS = 800;
  var TIDE_MAX_SPAN = 20;
  var SAMPLE_MAX_SPAN = 60;
  var CELL_ALPHA = 0.5;
  var DEG = '°';
  var POINTS = ['N', 'NNE', 'NE', 'ENE', 'E', 'ESE', 'SE', 'SSE', 'S', 'SSW', 'SW', 'WSW', 'W',
    'WNW', 'NW', 'NNW'];
  var DAYS = ['Sun', 'Mon', 'Tue', 'Wed', 'Thu', 'Fri', 'Sat'];
  var MONTHS = ['Jan', 'Feb', 'Mar', 'Apr', 'May', 'Jun', 'Jul', 'Aug', 'Sep', 'Oct', 'Nov',
    'Dec'];
  // Wave height, metres: calm to phenomenal (Douglas sea state, roughly).
  var WAVE_STOPS = [[0, '#2c7bb6'], [0.5, '#00a6ca'], [1.25, '#00ccbc'], [2.5, '#90eb9d'],
    [4, '#ffff8c'], [6, '#f9d057'], [9, '#f29e2e'], [14, '#d7191c']];
  var SST_STOPS = [[-2, '#313695'], [5, '#4575b4'], [10, '#74add1'], [15, '#abd9e9'],
    [20, '#fee090'], [25, '#fdae61'], [28, '#f46d43'], [31, '#a50026']];
  var CURRENT_COLOUR = '#e0f7ff';
  var TIDE_COLOUR = '#4dd0e1';
  var OUTLINE_COLOUR = '#ffcc80';
  var SAMPLE_COLOUR = '#ff7043';
  var TRACK_HOURS = [6, 12, 24, 48, 72, 120];

  var LAYERS = [
    { key: 'waves', label: 'Wave height, 7-day forecast', grid: true },
    { key: 'sst', label: 'Sea surface temperature', grid: true },
    { key: 'currents', label: 'Ocean currents (arrows)', grid: true },
    { key: 'tides', label: 'Tide stations (US, Canada)' },
    { key: 'seamarks', label: 'Sea marks (OpenSeaMap)' },
    { key: 'enc', label: 'Nautical charts (NOAA, US waters)' },
    { key: 'density', label: 'Vessel density (EMODnet, Europe)' },
    { key: 'sample', label: "Ships heard by Vantage (own sample)" }
  ];

  var CREDITS = {
    grid: 'Marine forecast: Open-Meteo.com (CC BY 4.0); Meteo-France MFWAM, ECMWF WAM, ' +
      'NOAA GFS Wave, DWD, Copernicus Marine currents',
    tides: 'Tides: NOAA CO-OPS (public domain); Canadian Hydrographic Service (OGL Canada)',
    seamarks: 'Sea marks: OpenSeaMap contributors (CC BY-SA 2.0), OpenStreetMap (ODbL)',
    enc: 'Charts: NOAA Office of Coast Survey ENC display (public domain)',
    density: 'Vessel density: EMODnet Human Activities, Cogea; AIS from CLS, ORBCOMM, ' +
      'vesseltracker.com (CC BY 4.0)'
  };

  // ---------------------------------------------------------------------
  // Pure helpers (exported for the Node tests)
  // ---------------------------------------------------------------------

  function isNum(x) { return typeof x === 'number' && isFinite(x); }
  function str(x) { return typeof x === 'string' ? x : ''; }

  function compass(deg) {
    if (!isNum(deg)) return '';
    var i = Math.round((((deg % 360) + 360) % 360) / 22.5) % 16;
    return POINTS[i];
  }

  function hexRgb(h) {
    return [parseInt(h.slice(1, 3), 16), parseInt(h.slice(3, 5), 16), parseInt(h.slice(5, 7), 16)];
  }

  function ramp(stops, v) {
    if (!isNum(v)) return null;
    if (v <= stops[0][0]) return stops[0][1];
    for (var i = 1; i < stops.length; i++) {
      if (v <= stops[i][0]) {
        var a = stops[i - 1], b = stops[i];
        var f = (v - a[0]) / (b[0] - a[0]);
        var ca = hexRgb(a[1]), cb = hexRgb(b[1]);
        var out = '#';
        for (var k = 0; k < 3; k++) {
          var c = Math.round(ca[k] + (cb[k] - ca[k]) * f);
          out += (c < 16 ? '0' : '') + c.toString(16);
        }
        return out;
      }
    }
    return stops[stops.length - 1][1];
  }

  function waveColour(m) { return ramp(WAVE_STOPS, m); }
  function sstColour(c) { return ramp(SST_STOPS, c); }

  function fmtTime(iso) {
    var d = new Date(iso);
    if (!isFinite(d.getTime())) return str(iso);
    var hh = d.getUTCHours(), mm = d.getUTCMinutes();
    return DAYS[d.getUTCDay()] + ' ' + d.getUTCDate() + ' ' + MONTHS[d.getUTCMonth()] + ' ' +
      (hh < 10 ? '0' : '') + hh + ':' + (mm < 10 ? '0' : '') + mm + ' UTC';
  }

  function fmtLatLon(lat, lon) {
    return Math.abs(lat).toFixed(2) + (lat >= 0 ? 'N' : 'S') + ' ' +
      Math.abs(lon).toFixed(2) + (lon >= 0 ? 'E' : 'W');
  }

  function windText(r) {
    if (!r || !isNum(r.wind_kn)) return '';
    var t = 'wind ' + Math.round(r.wind_kn) + ' kn';
    if (isNum(r.wind_dir)) t += ' from ' + compass(r.wind_dir);
    if (isNum(r.gust_kn) && r.gust_kn >= r.wind_kn + 3) t += ', gusts ' + Math.round(r.gust_kn);
    return t;
  }

  function seaText(label, m, dir, s) {
    if (!isNum(m)) return '';
    var t = label + ' ' + m.toFixed(1) + ' m';
    if (isNum(dir)) t += ' from ' + compass(dir);
    if (isNum(s)) t += ', ' + Math.round(s) + ' s';
    return t;
  }

  function currentText(kn, dir) {
    if (!isNum(kn)) return '';
    return 'current ' + kn.toFixed(1) + ' kn' + (isNum(dir) ? ' towards ' + compass(dir) : '');
  }

  // One line of wind, waves and swell for a row of /api/marine/along.
  function wxSummary(r) {
    if (!r) return '';
    if (r.note && !isNum(r.wind_kn) && !isNum(r.wave_m)) return r.note;
    var parts = [windText(r), seaText('waves', r.wave_m, r.wave_dir, r.wave_s),
      seaText('swell', r.swell_m, r.swell_dir, r.swell_s)].filter(Boolean);
    if (r.sea === false) parts.push('no wave model here (land or sheltered water)');
    return parts.join('; ') || 'No forecast values here.';
  }

  function sliceSeries(series, key, i) {
    var s = series && series[key];
    return Array.isArray(s) && i >= 0 && i < s.length ? s[i] : null;
  }

  function stepNear(times, ms) {
    var best = 0, bestD = Infinity;
    (times || []).forEach(function (t, i) {
      var d = Math.abs(Date.parse(t) - ms);
      if (d < bestD) { bestD = d; best = i; }
    });
    return best;
  }

  // The info-card rows for an /api/marine/point answer at the hour nearest ms.
  function pointRows(a, ms) {
    var rows = [];
    if (!a) return rows;
    if (a.error) rows.push(['Status', a.error]);
    if (a.message) rows.push(['Status', a.message]);
    var times = Array.isArray(a.times) ? a.times : [];
    if (times.length) {
      var i = stepNear(times, ms);
      var s = a.series || {};
      var at = function (k) { return sliceSeries(s, k, i); };
      rows.push(['Valid', fmtTime(times[i])]);
      var w = windText({ wind_kn: at('wind_kn'), wind_dir: at('wind_dir'), gust_kn: at('gust_kn') });
      if (w) rows.push(['Wind', w.replace(/^wind /, '')]);
      var wv = seaText('', at('wave_m'), at('wave_dir'), at('wave_s'));
      if (wv) rows.push(['Waves', wv.trim()]);
      var sw = seaText('', at('swell_m'), at('swell_dir'), at('swell_s'));
      if (sw) rows.push(['Swell', sw.trim()]);
      var cur = currentText(at('current_kn'), at('current_dir'));
      if (cur) rows.push(['Current', cur.replace(/^current /, '')]);
      if (isNum(at('sst_c'))) rows.push(['Sea temperature', at('sst_c').toFixed(1) + ' ' + DEG + 'C']);
      if (isNum(at('sea_level_m'))) {
        rows.push(['Sea level (model)', at('sea_level_m').toFixed(2) + ' m from mean sea level']);
      }
      var waves = (s.wave_m || []).filter(isNum);
      if (waves.length) {
        var top = Math.max.apply(null, waves);
        var ti = (s.wave_m || []).indexOf(top);
        rows.push(['Highest waves, 7 days', top.toFixed(1) + ' m on ' + fmtTime(times[ti])]);
      }
    }
    var ext = (Array.isArray(a.tide_extremes) ? a.tide_extremes : []).filter(function (e) {
      return Date.parse(e.t) >= ms - 3600000;
    }).slice(0, 4);
    ext.forEach(function (e) {
      rows.push([(e.type === 'H' ? 'High water' : 'Low water') + ' (model)',
        fmtTime(e.t) + ', ' + e.h_m.toFixed(2) + ' m']);
    });
    if (ext.length && a.tide_note) rows.push(['Tide note', a.tide_note]);
    if (a.model_cell) rows.push(['Model cell', fmtLatLon(a.model_cell.lat, a.model_cell.lon)]);
    rows.push(['Not for navigation', a.not_for_navigation || NOT_FOR_NAV]);
    rows.push(['Source', (a.credit || [CREDITS.grid]).join('; ')]);
    return rows;
  }

  // Info-card rows for an /api/tides/{id} answer.
  function tideRows(a, ms) {
    var rows = [];
    if (!a) return rows;
    if (a.error) rows.push(['Status', a.error]);
    if (a.next) {
      rows.push(['Next', (a.next.type === 'H' ? 'High ' : 'Low ') + fmtTime(a.next.t) + ', ' +
        a.next.h_m.toFixed(2) + ' m']);
    }
    (a.events || []).filter(function (e) { return Date.parse(e.t) >= ms - 6 * 3600000; })
      .slice(0, 10).forEach(function (e) {
        rows.push([e.type === 'H' ? 'High' : 'Low', fmtTime(e.t) + ', ' + e.h_m.toFixed(2) + ' m']);
      });
    if (a.datum) rows.push(['Datum', a.datum]);
    if (a.kind) rows.push(['Station kind', a.kind === 'subordinate' ?
      'subordinate (offsets from a reference station)' : 'harmonic reference']);
    if (a.note) rows.push(['Note', a.note]);
    if (a.credit) rows.push(['Source', a.credit]);
    return rows;
  }

  // Great-circle point at distance d_nm on bearing brg from (lat, lon).
  function destPoint(lat, lon, brg, dNm) {
    var R = 3440.065;
    var r = Math.PI / 180;
    var d = dNm / R, b = brg * r, p1 = lat * r, l1 = lon * r;
    var p2 = Math.asin(Math.sin(p1) * Math.cos(d) + Math.cos(p1) * Math.sin(d) * Math.cos(b));
    var l2 = l1 + Math.atan2(Math.sin(b) * Math.sin(d) * Math.cos(p1),
      Math.cos(d) - Math.sin(p1) * Math.sin(p2));
    var lonOut = ((l2 / r + 540) % 360) - 180;
    return [p2 / r, lonOut];
  }

  function hav(a, b) {
    var r = Math.PI / 180;
    var dl = (b[1] - a[1]) * r, dp = (b[0] - a[0]) * r;
    var h = Math.sin(dp / 2) * Math.sin(dp / 2) +
      Math.cos(a[0] * r) * Math.cos(b[0] * r) * Math.sin(dl / 2) * Math.sin(dl / 2);
    return 2 * 3440.065 * Math.asin(Math.min(1, Math.sqrt(h)));
  }

  // The point a fraction f of the way along a [[lon, lat], ...] line.
  function alongLine(route, f) {
    var pts = route.map(function (c) { return [c[1], c[0]]; });
    var legs = [], total = 0;
    for (var i = 1; i < pts.length; i++) { var d = hav(pts[i - 1], pts[i]); legs.push(d); total += d; }
    var want = Math.max(0, Math.min(1, f)) * total;
    for (var j = 0; j < legs.length; j++) {
      if (want <= legs[j] || j === legs.length - 1) {
        var g = legs[j] > 0 ? Math.min(1, want / legs[j]) : 0;
        return [pts[j][0] + (pts[j + 1][0] - pts[j][0]) * g, pts[j][1] + (pts[j + 1][1] - pts[j][1]) * g];
      }
      want -= legs[j];
    }
    return pts[pts.length - 1];
  }

  // Where to ask for "Weather here": now at the ship, then along its estimated
  // route, or along its course held at its speed, or the same spot later.
  // Returns { how, points: [{ lat, lon, t (ms), label }] }.
  function trackPoints(d, nowMs) {
    var pos = d && d.position;
    if (!pos || !isNum(pos.lat) || !isNum(pos.lon)) return { how: 'none', points: [] };
    var out = [{ lat: pos.lat, lon: pos.lon, t: nowMs, label: 'Now at the ship' }];
    var eta = d.eta || {};
    var route = Array.isArray(eta.route) ? eta.route : [];
    if (route.length >= 2 && str(eta.eta_estimate) && isNum(eta.hours) && eta.hours > 0) {
      TRACK_HOURS.forEach(function (h) {
        if (h >= eta.hours || out.length >= 6) return;
        var p = alongLine(route, h / eta.hours);
        out.push({ lat: p[0], lon: p[1], t: nowMs + h * 3600000,
          label: '+' + h + ' h on the estimated route' });
      });
      if (eta.hours <= 168 && out.length < 7) {
        var end = route[route.length - 1];
        out.push({ lat: end[1], lon: end[0], t: nowMs + eta.hours * 3600000,
          label: 'At the destination (estimated arrival)' });
      }
      return { how: 'route', points: out };
    }
    if (isNum(pos.sog_kn) && pos.sog_kn >= 1 && isNum(pos.cog_deg)) {
      [3, 6, 12, 24].forEach(function (h) {
        var p = destPoint(pos.lat, pos.lon, pos.cog_deg, pos.sog_kn * h);
        out.push({ lat: p[0], lon: p[1], t: nowMs + h * 3600000,
          label: '+' + h + ' h if it holds course and speed' });
      });
      return { how: 'course', points: out };
    }
    [6, 12, 24].forEach(function (h) {
      out.push({ lat: pos.lat, lon: pos.lon, t: nowMs + h * 3600000, label: 'Here in ' + h + ' h' });
    });
    return { how: 'here', points: out };
  }

  function alongQuery(points) {
    return points.map(function (p) {
      return p.lat.toFixed(3) + ',' + p.lon.toFixed(3) + ',' + Math.round(p.t / 1000);
    }).join(';');
  }

  // Card rows ({ text, cls }) for the vessel card from an /api/marine/along answer.
  function alongRows(a, plan) {
    if (!a) return [{ text: 'Weather here did not load.', cls: 'dim' }];
    if (a.error) return [{ text: 'Weather here: ' + a.error, cls: 'dim' }];
    var rows = [];
    (a.points || []).forEach(function (r, i) {
      var p = plan.points[i] || {};
      var where = i === 0 ? '' : ' (' + fmtLatLon(r.lat, r.lon) + ')';
      var label = (p.label || fmtTime(r.t)) + where;
      if (plan.how !== 'here' && i > 0) label = 'ESTIMATE ' + label;
      rows.push({ text: label + ': ' + wxSummary(r), cls: i === 0 ? '' : 'dim' });
    });
    rows.push({ text: a.not_for_navigation || NOT_FOR_NAV, cls: 'dim' });
    rows.push({ text: 'Source: Open-Meteo.com (CC BY 4.0) wind and marine models', cls: 'dim' });
    return rows;
  }

  function boxFromRect(rect) {
    if (!rect || !isNum(rect.west)) return null;
    var d = 180 / Math.PI;
    return { s: rect.south * d, w: rect.west * d, n: rect.north * d, e: rect.east * d };
  }

  function boxSpan(b) {
    if (!b) return { lat: 180, lon: 360 };
    return { lat: b.n - b.s, lon: b.e >= b.w ? b.e - b.w : b.e + 360 - b.w };
  }

  function boxQuery(b) {
    return '?south=' + Math.max(-90, b.s).toFixed(3) + '&west=' + Math.max(-180, b.w).toFixed(3) +
      '&north=' + Math.min(90, b.n).toFixed(3) + '&east=' + Math.min(180, b.e).toFixed(3);
  }

  // The panel sentence for a chart layer from an /api/marine/charts answer.
  function coverageNote(key, cov) {
    var c = cov && cov[key];
    if (!c) return '';
    if (!c.in) return c.sentence || 'No coverage in this view.';
    if (key === 'density') {
      return 'Annual average ' + c.year + ', ' + c.unit + '. Europe only.';
    }
    if (key === 'enc') return 'NOAA ENC chart display, US waters.';
    return '';
  }

  // ---------------------------------------------------------------------
  // The vessel card section
  // ---------------------------------------------------------------------

  var shared = { api: '', isStatic: false, seq: 0 };

  function kids(n) {
    var c = n && n.children;
    if (!c) return [];
    return Array.isArray(c) ? c : Array.prototype.slice.call(c);
  }

  function findByClass(root, cls) {
    if (!root) return null;
    var names = String(root.className || '').split(/\s+/);
    if (names.indexOf(cls) >= 0) return root;
    var list = kids(root);
    for (var i = 0; i < list.length; i++) {
      var hit = findByClass(list[i], cls);
      if (hit) return hit;
    }
    return null;
  }

  function fillPlaceholder(cls, rows, tries) {
    var doc = global.document;
    var node = doc ? findByClass(doc.body, cls) : null;
    if (!node) {
      // The card renders right after the section returns; give it a moment.
      if ((tries || 0) < 5) global.setTimeout(function () { fillPlaceholder(cls, rows, (tries || 0) + 1); }, 50);
      return false;
    }
    var parent = node.parentNode;
    node.textContent = rows.length ? rows[0].text : '';
    node.className = rows.length && rows[0].cls ? rows[0].cls : '';
    var after = kids(parent);
    var at = after.indexOf(node) + 1;
    for (var i = 1; i < rows.length; i++) {
      var n = doc.createElement('div');
      if (rows[i].cls) n.className = rows[i].cls;
      n.textContent = rows[i].text;
      var ref = kids(parent)[at] || null;
      if (ref) parent.insertBefore(n, ref); else parent.appendChild(n);
      at++;
    }
    return true;
  }

  function loadAlong(plan) {
    var url = shared.api + '/api/marine/along?points=' + encodeURIComponent(alongQuery(plan.points));
    return global.fetch(url).then(function (r) {
      return r.json().catch(function () { return {}; }).then(function (b) {
        if (!r.ok) throw new Error((b && b.detail) || ('HTTP ' + r.status));
        return b;
      });
    });
  }

  function weatherSection(d) {
    if (shared.isStatic || typeof global.fetch !== 'function') return [];
    var plan = trackPoints(d, Date.now());
    if (!plan.points.length) return [];
    var cls = 'mw-wx-' + (++shared.seq);
    loadAlong(plan).then(function (a) {
      fillPlaceholder(cls, alongRows(a, plan));
    }).catch(function (err) {
      fillPlaceholder(cls, [{ text: 'Weather here did not load: ' +
        String((err && err.message) || err) + '.', cls: 'dim' }]);
    });
    return [
      { text: 'Weather here (model forecast, not for navigation)', cls: 'head' },
      { text: 'Loading wind, waves and swell...', cls: 'dim ' + cls }
    ];
  }

  function registerSection() {
    var vc = global.SDAVesselCard;
    if (vc && typeof vc.addSection === 'function') {
      return vc.addSection('weather', weatherSection, 'eta');
    }
    return false;
  }

  // ---------------------------------------------------------------------
  // The globe module
  // ---------------------------------------------------------------------

  var current = null;

  function createModule(ctx) {
    var C = global.Cesium;
    var viewer = ctx.viewer;
    var scene = viewer.scene;
    var doc = global.document;
    var base = typeof ctx.api === 'string' ? ctx.api : '';
    var m = { on: {}, status: {}, grid: null, step: 0, cov: null, timer: null, seq: {},
      destroyed: false, imagery: {} };
    var ui = { checks: {}, notes: {}, root: null, slider: null, when: null };
    var sources = {};
    ['cells', 'currents', 'tides', 'outlines', 'sample'].forEach(function (k) {
      var ds = new C.CustomDataSource('sda-marine-' + k);
      viewer.dataSources.add(ds);
      sources[k] = ds;
    });

    function el(tag, cls, text) {
      var e = doc.createElement(tag);
      if (cls) e.className = cls;
      if (text != null) e.textContent = text;
      return e;
    }

    function render() { if (typeof scene.requestRender === 'function') scene.requestRender(); }

    function colour(css, a) {
      var c = C.Color.fromCssColorString(css);
      return a === undefined ? c : c.withAlpha(a);
    }

    function note(key, text, isError) {
      m.status[key] = { text: text || '', error: !!isError };
      var n = ui.notes[key];
      if (n) {
        n.textContent = text || '';
        n.style.color = isError ? '#ff8a80' : '';
      }
    }

    function showCard(name, type, rows) {
      if (typeof ctx.showInfoCard === 'function') ctx.showInfoCard({ name: name, type: type, rows: rows });
    }

    function getJson(path) {
      return global.fetch(base + path).then(function (r) {
        return r.json().catch(function () { return {}; }).then(function (b) {
          if (!r.ok) {
            var e = new Error((b && b.detail) || ('HTTP ' + r.status));
            e.status = r.status;
            throw e;
          }
          return b;
        });
      });
    }

    function viewBox() {
      var rect = null;
      try {
        if (viewer.camera && typeof viewer.camera.computeViewRectangle === 'function') {
          rect = viewer.camera.computeViewRectangle(scene.globe && scene.globe.ellipsoid);
        }
      } catch (e) { rect = null; }
      return boxFromRect(rect);
    }

    // With the whole globe on screen Cesium gives no view rectangle. A box around
    // the horizon seen from the camera's height then stands in for it, so a chart
    // on the far side of the Earth is not called "in view".
    function facingBox() {
      var c = null;
      try { c = viewer.camera && viewer.camera.positionCartographic; } catch (e) { c = null; }
      if (!c || !isNum(c.latitude) || !isNum(c.longitude) || !isNum(c.height) || c.height <= 0) {
        return { s: -90, w: -180, n: 90, e: 180 };
      }
      var d = 180 / Math.PI;
      var r = 6371000;
      var a = Math.acos(r / (r + c.height)) * d;
      var lat = c.latitude * d;
      var lon = c.longitude * d;
      var wrap = function (x) { return ((x + 540) % 360) - 180; };
      // West greater than east crosses 180 degrees; the server reads it that way.
      var b = { s: Math.max(-90, lat - a), n: Math.min(90, lat + a), w: wrap(lon - a),
        e: wrap(lon + a) };
      // Over a pole every longitude is in sight.
      if (b.n >= 90 || b.s <= -90) { b.w = -180; b.e = 180; }
      return b;
    }

    function addPickable(ds, spec, name, type, rows, onPick, background) {
      spec.name = name;
      spec.properties = { type: type, detail_rows: rows };
      var ent = ds.entities.add(spec);
      ent.sdaPick = onPick || function () { showCard(name, type, rows); };
      if (background) ent.sdaBackground = true;
      return ent;
    }

    function nowMs() {
      var t = null;
      try { t = typeof ctx.simNow === 'function' ? ctx.simNow() : null; } catch (e) { t = null; }
      var ms = t && typeof t.getTime === 'function' ? t.getTime() : NaN;
      return isFinite(ms) ? ms : Date.now();
    }

    // -------- the forecast grid: waves, sea temperature, currents

    function gridOn() { return !!(m.on.waves || m.on.sst || m.on.currents); }

    function pickPoint(lat, lon, name) {
      showCard(name, 'marine forecast', [['Status', 'Loading the 7-day forecast here...']]);
      return getJson('/api/marine/point?lat=' + lat.toFixed(3) + '&lon=' + lon.toFixed(3))
        .then(function (a) {
          var at = m.grid && m.grid.times && m.grid.times[m.step] ? Date.parse(m.grid.times[m.step]) : nowMs();
          showCard(name, 'marine forecast', pointRows(a, at));
          return a;
        }).catch(function (err) {
          showCard(name, 'marine forecast', [['Status', 'The forecast did not load: ' +
            String((err && err.message) || err) + '.'], ['Not for navigation', NOT_FOR_NAV]]);
          return null;
        });
    }

    function cellRows(p, i) {
      var rows = [['Valid', fmtTime(m.grid.times[i])]];
      var wv = seaText('', p.h[i], p.hd[i], null);
      if (wv) rows.push(['Waves', wv.trim()]);
      if (isNum(p.sst[i])) rows.push(['Sea temperature', p.sst[i].toFixed(1) + ' ' + DEG + 'C']);
      var cur = currentText(p.cur[i], p.cd[i]);
      if (cur) rows.push(['Current', cur.replace(/^current /, '')]);
      rows.push(['Cell', m.grid.step_deg + DEG + ' around ' + fmtLatLon(p.lat, p.lon)]);
      rows.push(['Not for navigation', NOT_FOR_NAV]);
      return rows;
    }

    function drawGrid() {
      var g = m.grid;
      sources.cells.entities.removeAll();
      sources.currents.entities.removeAll();
      if (!g || !Array.isArray(g.points)) { render(); return; }
      var i = Math.max(0, Math.min(m.step, (g.times || []).length - 1));
      var half = (g.step_deg || 1) / 2;
      var mode = m.on.waves ? 'waves' : (m.on.sst ? 'sst' : null);
      g.points.forEach(function (p) {
        var name = 'Sea ' + fmtLatLon(p.lat, p.lon);
        var rows = cellRows(p, i);
        var pick = function () { return pickPoint(p.lat, p.lon, name); };
        if (mode && C.Rectangle) {
          var css = mode === 'waves' ? waveColour(p.h[i]) : sstColour(p.sst[i]);
          if (css) {
            addPickable(sources.cells, {
              id: 'marine-cell-' + p.lat + '-' + p.lon,
              rectangle: { coordinates: C.Rectangle.fromDegrees(p.lon - half, p.lat - half,
                p.lon + half, p.lat + half), material: colour(css, CELL_ALPHA), height: 0 }
            }, name, mode === 'waves' ? 'wave forecast' : 'sea temperature', rows, pick, true);
          }
        }
        if (m.on.currents && isNum(p.cur[i]) && isNum(p.cd[i]) && p.cur[i] > 0.05) {
          var len = (g.step_deg || 1) * (0.2 + 0.3 * Math.min(1, p.cur[i] / 2));
          var a = destPoint(p.lat, p.lon, p.cd[i] + 180, len * 60 / 2);
          var b = destPoint(p.lat, p.lon, p.cd[i], len * 60 / 2);
          var mat = C.PolylineArrowMaterialProperty ?
            new C.PolylineArrowMaterialProperty(colour(CURRENT_COLOUR, 0.9)) : colour(CURRENT_COLOUR);
          addPickable(sources.currents, {
            id: 'marine-current-' + p.lat + '-' + p.lon,
            polyline: { positions: C.Cartesian3.fromDegreesArray([a[1], a[0], b[1], b[0]]),
              width: 8, material: mat, clampToGround: false, arcType: C.ArcType ? C.ArcType.GEODESIC : undefined }
          }, 'Current ' + fmtLatLon(p.lat, p.lon), 'ocean current', rows, pick, false);
        }
      });
      if (ui.when && g.times && g.times[i]) ui.when.textContent = fmtTime(g.times[i]);
      render();
    }

    function setStep(i) {
      if (!m.grid || !m.grid.times) return;
      m.step = Math.max(0, Math.min(m.grid.times.length - 1, Math.round(Number(i)) || 0));
      if (ui.slider) ui.slider.value = String(m.step);
      drawGrid();
    }

    function gridNote() {
      var g = m.grid;
      if (!g) return '';
      var t = g.points.length + ' sea cells of ' + g.step_deg + DEG + ', 3-hour steps for 7 days.';
      if (g.land) t += ' ' + g.land + ' land cells left out.';
      if (g.message) t += ' ' + g.message;
      return t;
    }

    function loadGrid() {
      if (!gridOn()) return Promise.resolve(null);
      var b = viewBox();
      if (!b) { ['waves', 'sst', 'currents'].forEach(function (k) { if (m.on[k]) note(k, 'Point the camera at the sea.'); }); return Promise.resolve(null); }
      var seq = m.seq.grid = (m.seq.grid || 0) + 1;
      ['waves', 'sst', 'currents'].forEach(function (k) { if (m.on[k]) note(k, 'Loading the marine forecast...'); });
      return getJson('/api/marine/grid' + boxQuery(b)).then(function (g) {
        if (m.destroyed || seq !== m.seq.grid) return null;
        m.grid = g;
        if (ui.slider) {
          ui.slider.max = String(Math.max(0, (g.times || []).length - 1));
          ui.slider.disabled = !(g.times || []).length;
        }
        var keep = m.step;
        m.step = (g.times || []).length ? stepNear(g.times, nowMs()) : 0;
        if (keep && keep < (g.times || []).length) m.step = keep;
        if (ui.slider) ui.slider.value = String(m.step);
        drawGrid();
        var text = g.error ? g.error : gridNote();
        ['waves', 'sst', 'currents'].forEach(function (k) { if (m.on[k]) note(k, text, !!g.error); });
        return g;
      }).catch(function (err) {
        if (m.destroyed || seq !== m.seq.grid) return null;
        var t = 'The marine forecast did not load: ' + String((err && err.message) || err) + '.';
        ['waves', 'sst', 'currents'].forEach(function (k) { if (m.on[k]) note(k, t, true); });
        return null;
      });
    }

    // -------- tides

    function pickTide(s) {
      var name = s.name + ' tides';
      showCard(name, 'tide station', [['Status', 'Loading predictions...']]);
      return getJson('/api/tides/' + encodeURIComponent(s.id)).then(function (a) {
        showCard(name, 'tide station', [['Station', s.id + ' (' + s.source + ')']]
          .concat(tideRows(a, nowMs())));
        return a;
      }).catch(function (err) {
        showCard(name, 'tide station', [['Status', 'The tide table did not load: ' +
          String((err && err.message) || err) + '.']]);
        return null;
      });
    }

    function loadTides() {
      if (!m.on.tides) return Promise.resolve(null);
      var b = viewBox();
      var sp = boxSpan(b);
      if (!b || sp.lat > TIDE_MAX_SPAN || sp.lon > TIDE_MAX_SPAN) {
        sources.tides.entities.removeAll();
        note('tides', 'Zoom in to a coast to see tide stations (views up to ' + TIDE_MAX_SPAN +
          ' by ' + TIDE_MAX_SPAN + ' degrees). Elsewhere, switch on wave height and click the sea ' +
          'for the model\'s highs and lows.');
        return Promise.resolve(null);
      }
      var seq = m.seq.tides = (m.seq.tides || 0) + 1;
      note('tides', 'Loading tide stations...');
      return getJson('/api/tides/stations' + boxQuery(b)).then(function (a) {
        if (m.destroyed || seq !== m.seq.tides) return null;
        sources.tides.entities.removeAll();
        (a.stations || []).forEach(function (s) {
          if (!isNum(s.lat) || !isNum(s.lon)) return;
          var rows = [['Station', s.id + ' (' + s.source + ', ' + s.kind + ')'],
            ['Position', fmtLatLon(s.lat, s.lon)]];
          addPickable(sources.tides, {
            id: 'marine-tide-' + s.id,
            position: C.Cartesian3.fromDegrees(s.lon, s.lat, 0),
            point: { pixelSize: 7, color: colour(TIDE_COLOUR), outlineColor: colour('#003040'),
              outlineWidth: 1, heightReference: C.HeightReference ? C.HeightReference.CLAMP_TO_GROUND : undefined }
          }, s.name, 'tide station', rows, function () { return pickTide(s); }, false);
        });
        var text = (a.count || 0) + ' tide stations in view.';
        if (a.truncated) text += ' More exist; zoom in.';
        if (!a.count) text = 'No US or Canadian tide station in view. ' + (a.note || '');
        if (a.error) text += ' ' + a.error;
        note('tides', text, !!a.error && !a.count);
        render();
        return a;
      }).catch(function (err) {
        if (m.destroyed || seq !== m.seq.tides) return null;
        note('tides', 'Tide stations did not load: ' + String((err && err.message) || err) + '.', true);
        return null;
      });
    }

    // -------- charts and density

    function imageryLayers() { return viewer.imageryLayers || null; }

    function addImagery(key, provider) {
      var layers = imageryLayers();
      if (!layers || !provider) return null;
      var layer = C.ImageryLayer ? new C.ImageryLayer(provider, {}) : null;
      if (!layer) return null;
      layers.add(layer);
      m.imagery[key] = layer;
      return layer;
    }

    function removeImagery(key) {
      var layer = m.imagery[key];
      var layers = imageryLayers();
      if (layer && layers) { try { layers.remove(layer, true); } catch (e) { /* gone */ } }
      m.imagery[key] = null;
    }

    function wmsProvider(url, layers, params, credit) {
      if (!C.WebMapServiceImageryProvider) return null;
      return new C.WebMapServiceImageryProvider({ url: url, layers: layers,
        parameters: params, credit: C.Credit ? new C.Credit(credit) : credit });
    }

    function ensureImagery(key) {
      if (m.imagery[key] || !m.cov) return;
      var c = m.cov[key];
      if (!c) return;
      var provider = null;
      if (key === 'seamarks' && C.UrlTemplateImageryProvider) {
        provider = new C.UrlTemplateImageryProvider({ url: c.tiles, maximumLevel: 18,
          credit: C.Credit ? new C.Credit(CREDITS.seamarks) : CREDITS.seamarks });
      } else if (key === 'enc') {
        provider = wmsProvider(c.wms, c.layers, { transparent: true, format: 'image/png' }, CREDITS.enc);
      } else if (key === 'density') {
        provider = wmsProvider(c.wms, c.layer, { transparent: true, format: 'image/png', time: c.time },
          CREDITS.density);
      }
      var layer = addImagery(key, provider);
      if (layer && key === 'density') layer.alpha = 0.8;
    }

    function drawOutlines() {
      sources.outlines.entities.removeAll();
      if (!m.cov) return;
      var boxes = [];
      if (m.on.enc && !m.cov.enc.in) {
        m.cov.enc.boxes.forEach(function (b) { boxes.push({ b: b, what: 'NOAA chart coverage (US waters)', key: 'enc' }); });
      }
      if (m.on.density && !m.cov.density.in) {
        boxes.push({ b: m.cov.density.box, what: 'EMODnet vessel density coverage (Europe)', key: 'density' });
      }
      boxes.forEach(function (x, i) {
        var b = x.b;
        var flat = [b[0], b[1], b[2], b[1], b[2], b[3], b[0], b[3], b[0], b[1]];
        var mat = C.PolylineDashMaterialProperty ?
          new C.PolylineDashMaterialProperty({ color: colour(OUTLINE_COLOUR, 0.9) }) : colour(OUTLINE_COLOUR);
        addPickable(sources.outlines, {
          id: 'marine-outline-' + x.key + '-' + i,
          polyline: { positions: C.Cartesian3.fromDegreesArray(flat), width: 2, material: mat }
        }, x.what, 'coverage outline', [['Coverage', x.what], ['Why', m.cov[x.key].sentence]], null, true);
      });
      render();
    }

    function applyCoverage() {
      ['seamarks', 'enc', 'density'].forEach(function (k) {
        if (!m.on[k]) { removeImagery(k); return; }
        ensureImagery(k);
        var layer = m.imagery[k];
        var inside = !!(m.cov && m.cov[k] && m.cov[k].in);
        if (layer) layer.show = inside;
        var text = coverageNote(k, m.cov);
        if (!layer && inside) text = 'This browser cannot draw map tiles.';
        note(k, text, false);
      });
      drawOutlines();
    }

    function loadCoverage() {
      if (!(m.on.seamarks || m.on.enc || m.on.density)) { applyCoverage(); return Promise.resolve(null); }
      var b = viewBox() || facingBox();
      var seq = m.seq.cov = (m.seq.cov || 0) + 1;
      return getJson('/api/marine/charts' + boxQuery(b)).then(function (c) {
        if (m.destroyed || seq !== m.seq.cov) return null;
        m.cov = c;
        applyCoverage();
        return c;
      }).catch(function (err) {
        if (m.destroyed || seq !== m.seq.cov) return null;
        ['seamarks', 'enc', 'density'].forEach(function (k) {
          if (m.on[k]) note(k, 'Chart coverage did not load: ' + String((err && err.message) || err) + '.', true);
        });
        return null;
      });
    }

    function loadSample() {
      if (!m.on.sample) return Promise.resolve(null);
      var b = viewBox();
      var sp = boxSpan(b);
      if (!b || sp.lat > SAMPLE_MAX_SPAN || sp.lon > SAMPLE_MAX_SPAN) {
        sources.sample.entities.removeAll();
        note('sample', 'Zoom in to see the ships Vantage has heard (views up to ' + SAMPLE_MAX_SPAN +
          ' degrees). ' + OWN_SAMPLE_LABEL + '.');
        return Promise.resolve(null);
      }
      var seq = m.seq.sample = (m.seq.sample || 0) + 1;
      return getJson('/api/marine/density/sample' + boxQuery(b)).then(function (a) {
        if (m.destroyed || seq !== m.seq.sample) return null;
        sources.sample.entities.removeAll();
        var cells = a.cells || [];
        var top = cells.reduce(function (x, c) { return Math.max(x, c.reports || 0); }, 1);
        cells.forEach(function (c, i) {
          if (!C.Rectangle) return;
          var f = Math.sqrt((c.reports || 0) / top);
          var rows = [['What this is', a.label || OWN_SAMPLE_LABEL],
            ['Ships heard', String(c.ships)], ['Reports (5 min each)', String(c.reports)],
            ['Ship hours', String(c.ship_hours)], ['Window', (a.window_hours || 12) + ' h'],
            ['Note', a.note || '']];
          addPickable(sources.sample, {
            id: 'marine-sample-' + i,
            rectangle: { coordinates: C.Rectangle.fromDegrees(c.west, c.south, c.east, c.north),
              material: colour(SAMPLE_COLOUR, 0.15 + 0.55 * f), height: 0 }
          }, 'Ships heard by Vantage', 'own density sample', rows, null, true);
        });
        var text = cells.length ? (a.ships + ' ships heard here in the last ' + (a.window_hours || 12) +
          ' h. ' + OWN_SAMPLE_LABEL + '.') : (a.message || 'No ships heard here.');
        note('sample', text, false);
        render();
        return a;
      }).catch(function (err) {
        if (m.destroyed || seq !== m.seq.sample) return null;
        note('sample', 'The sample did not load: ' + String((err && err.message) || err) + '.', true);
        return null;
      });
    }

    // -------- switching

    function load(key) {
      if (key === 'tides') return loadTides();
      if (key === 'sample') return loadSample();
      if (key === 'seamarks' || key === 'enc' || key === 'density') return loadCoverage();
      return loadGrid();
    }

    function setLayer(key, on) {
      on = !!on;
      if (ctx.isStatic && on) { note(key, STATIC_NOTE); return Promise.resolve(null); }
      m.on[key] = on;
      if (ui.checks[key]) ui.checks[key].checked = on;
      if (on && key === 'waves' && m.on.sst) { m.on.sst = false; if (ui.checks.sst) ui.checks.sst.checked = false; note('sst', ''); }
      if (on && key === 'sst' && m.on.waves) { m.on.waves = false; if (ui.checks.waves) ui.checks.waves.checked = false; note('waves', ''); }
      if (!on) note(key, '');
      if (key === 'tides' || key === 'sample') {
        if (on) return load(key);
        sources[key].entities.removeAll();
        render();
        return Promise.resolve(null);
      }
      if (key === 'seamarks' || key === 'enc' || key === 'density') {
        if (!on) { applyCoverage(); return Promise.resolve(null); }
        return loadCoverage();
      }
      if (!gridOn()) { m.grid = null; drawGrid(); if (ui.timeRow) ui.timeRow.style.display = 'none'; return Promise.resolve(null); }
      if (ui.timeRow) ui.timeRow.style.display = '';
      if (m.grid) {
        drawGrid();
        var text = m.grid.error || gridNote();
        ['waves', 'sst', 'currents'].forEach(function (k) { if (m.on[k]) note(k, text, !!m.grid.error); });
        return Promise.resolve(m.grid);
      }
      return loadGrid();
    }

    function onMoveEnd() {
      if (m.timer) global.clearTimeout(m.timer);
      m.timer = global.setTimeout(function () {
        m.timer = null;
        if (gridOn()) loadGrid();
        if (m.on.tides) loadTides();
        if (m.on.sample) loadSample();
        if (m.on.seamarks || m.on.enc || m.on.density) loadCoverage();
      }, MOVE_DELAY_MS);
    }

    var removeMove = viewer.camera && viewer.camera.moveEnd ?
      viewer.camera.moveEnd.addEventListener(onMoveEnd) : null;

    // -------- panel

    function buildPanel() {
      if (!ctx.mount || typeof ctx.mount.appendChild !== 'function') return;
      var root = el('div', 'panel collapsed');
      root.appendChild(el('h3', null, PANEL_TITLE));
      var body = el('div', 'panel-body');
      LAYERS.forEach(function (l) {
        var row = el('label', 'marine-layer');
        row.style.display = 'flex';
        row.style.alignItems = 'center';
        row.style.gap = '6px';
        row.style.fontSize = '11px';
        row.style.marginTop = '4px';
        var box = el('input');
        box.type = 'checkbox';
        box.disabled = !!ctx.isStatic;
        box.addEventListener('change', function () { setLayer(l.key, box.checked); });
        ui.checks[l.key] = box;
        row.appendChild(box);
        row.appendChild(el('span', null, l.label));
        body.appendChild(row);
        var n = el('div', 'marine-note');
        n.style.fontSize = '10px';
        n.style.opacity = '0.85';
        n.style.marginLeft = '20px';
        ui.notes[l.key] = n;
        body.appendChild(n);
      });
      var timeRow = el('div', 'marine-time');
      timeRow.style.marginTop = '6px';
      timeRow.style.fontSize = '10px';
      timeRow.style.display = 'none';
      var slider = el('input', 'marine-step');
      slider.type = 'range';
      slider.min = '0';
      slider.max = '0';
      slider.value = '0';
      slider.style.width = '100%';
      slider.setAttribute('aria-label', 'Forecast time');
      slider.addEventListener('input', function () { setStep(slider.value); });
      ui.slider = slider;
      ui.when = el('div', 'marine-when', '');
      ui.timeRow = timeRow;
      timeRow.appendChild(slider);
      timeRow.appendChild(ui.when);
      body.appendChild(timeRow);
      var nav = el('div', 'marine-nav', NOT_FOR_NAV);
      nav.style.fontSize = '10px';
      nav.style.marginTop = '6px';
      nav.style.color = '#ffcc80';
      body.appendChild(nav);
      if (ctx.isStatic) {
        var s = el('div', 'marine-static', STATIC_NOTE);
        s.style.fontSize = '10px';
        body.appendChild(s);
      }
      Object.keys(CREDITS).forEach(function (k) {
        var c = el('div', 'marine-credit', CREDITS[k]);
        c.style.fontSize = '9px';
        c.style.opacity = '0.7';
        c.style.marginTop = '3px';
        body.appendChild(c);
      });
      root.appendChild(body);
      ctx.mount.appendChild(root);
      ui.root = root;
    }

    function destroy() {
      m.destroyed = true;
      if (m.timer) global.clearTimeout(m.timer);
      if (typeof removeMove === 'function') removeMove();
      ['seamarks', 'enc', 'density'].forEach(removeImagery);
      Object.keys(sources).forEach(function (k) { viewer.dataSources.remove(sources[k]); });
      if (ui.root) ui.root.remove();
    }

    buildPanel();

    return { m: m, ui: ui, sources: sources, setLayer: setLayer, setStep: setStep, load: load,
      onMoveEnd: onMoveEnd, destroy: destroy, pickPoint: pickPoint, pickTide: pickTide };
  }

  function init(ctx) {
    if (!ctx || !ctx.viewer || !ctx.viewer.scene || !global.Cesium) return false;
    shared.api = typeof ctx.api === 'string' ? ctx.api : '';
    shared.isStatic = !!ctx.isStatic;
    registerSection();
    if (current) { current.destroy(); current = null; }
    current = createModule(ctx);
    return true;
  }

  registerSection();

  global.SDAMarine = {
    init: init,
    setLayer: function (key, on) { return current ? current.setLayer(key, on) : Promise.resolve(null); },
    setStep: function (i) { if (current) current.setStep(i); },
    refresh: function (key) { return current ? current.load(key) : Promise.resolve(null); },
    state: function () {
      if (!current) return null;
      var counts = {};
      Object.keys(current.sources).forEach(function (k) { counts[k] = current.sources[k].entities.values.length; });
      return { on: current.m.on, counts: counts, status: current.m.status, step: current.m.step,
        imagery: Object.keys(current.m.imagery).filter(function (k) { return !!current.m.imagery[k]; }),
        coverage: current.m.cov };
    },
    _module: function () { return current; },
    compass: compass,
    waveColour: waveColour,
    sstColour: sstColour,
    pointRows: pointRows,
    tideRows: tideRows,
    trackPoints: trackPoints,
    alongQuery: alongQuery,
    alongRows: alongRows,
    wxSummary: wxSummary,
    weatherSection: weatherSection,
    coverageNote: coverageNote,
    boxSpan: boxSpan,
    destPoint: destPoint,
    NOT_FOR_NAV: NOT_FOR_NAV,
    OWN_SAMPLE_LABEL: OWN_SAMPLE_LABEL,
    LAYERS: LAYERS,
    CREDITS: CREDITS
  };
})(typeof window !== 'undefined' ? window : this);
