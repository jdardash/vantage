// Observing conditions on the Vantage globe: what SkySafari, Sky Guide PLUS and
// Stellarium Plus charge for, from free sources.
//
//   Conditions     /api/observing: 72 hours in 3-hour steps for the view centre or a
//                  clicked spot. Cloud cover in three layers (Open-Meteo), seeing and
//                  transparency (7Timer! ASTRO; model estimates, labelled so), the
//                  Moon's altitude and illumination, astronomical darkness, and a
//                  0 to 100 score whose formula is printed under the table.
//   Light pollution  /api/observing/light/{z}/{x}/{y}.png: Bortle class from the World
//                  Atlas of Artificial Night Sky Brightness (Falchi et al. 2016, CC BY-NC
//                  4.0), built locally by scripts/build_lightpollution.py. When it has
//                  not been built the layer shows NASA Black Marble night lights and
//                  says that is emitted light, not sky brightness.
//   Dark-sky finder  /api/observing/darksky: the darkest atlas place within 100 km by
//                  road (OSRM on the FOSSGIS servers), with drive time and route line.
//
// Everything drawn answers a click: the spot, the dark-sky site and the route are
// Entities with properties.type and detail_rows; a click on bare ground while the
// light layer is on opens a card with SQM in mag/arcsec2 and the Bortle class.
// Text is only ever set with textContent.

(function (global) {
  'use strict';

  var PANEL_TITLE = 'Observing conditions';
  var STYLE_ID = 'sda-observing-style';

  // Bortle classes by total zenith brightness (approximate SQM bands of the Bortle
  // scale); the same rows as sda.observing.BORTLE, darkest first.
  var BORTLE = [
    { bortle: '1', title: 'Excellent dark-sky site', colour: '#000000', sqmMin: 21.75, sqmMax: null },
    { bortle: '2', title: 'Typical truly dark site', colour: '#4d4d4d', sqmMin: 21.6, sqmMax: 21.75 },
    { bortle: '3', title: 'Rural sky', colour: '#1f3fa8', sqmMin: 21.3, sqmMax: 21.6 },
    { bortle: '4', title: 'Brighter rural', colour: '#2e8b2e', sqmMin: 20.8, sqmMax: 21.3 },
    { bortle: '4.5', title: 'Semi-suburban or transition sky', colour: '#9acd32', sqmMin: 20.3, sqmMax: 20.8 },
    { bortle: '5', title: 'Suburban sky', colour: '#f2e21c', sqmMin: 19.25, sqmMax: 20.3 },
    { bortle: '6', title: 'Bright suburban sky', colour: '#f28c1c', sqmMin: 18.5, sqmMax: 19.25 },
    { bortle: '7', title: 'Suburban or urban transition', colour: '#e0281c', sqmMin: 18.0, sqmMax: 18.5 },
    { bortle: '8 to 9', title: 'City or inner-city sky', colour: '#ffffff', sqmMin: null, sqmMax: 18.0 }
  ];
  var SEEING_COLOURS = ['#003d99', '#0050c8', '#2a6fdb', '#5b8fe6', '#8fb0ea', '#b9c9e6',
    '#d6dbe3', '#eeeeee'];
  var BLACK_MARBLE_URL = 'https://gibs.earthdata.nasa.gov/wmts/epsg3857/best/' +
    'VIIRS_Black_Marble/default/2016-01-01/GoogleMapsCompatible_Level8/{z}/{y}/{x}.png';
  var ATLAS_CREDIT = 'Light pollution: Falchi et al. 2016, The New World Atlas of Artificial ' +
    'Night Sky Brightness, Science Advances 2:e1600377; data doi:10.5880/GFZ.1.4.2016.001 (CC BY-NC 4.0)';
  var BLACK_MARBLE_CREDIT = 'Night lights: NASA Black Marble (VIIRS), via NASA GIBS';
  var CREDITS = 'Seeing and transparency: 7Timer! ASTRO (Ye 2011, PASP 123, 113), free for ' +
    'non-commercial use. Clouds: Open-Meteo.com (CC BY 4.0). Moon and Sun computed here. ' +
    ATLAS_CREDIT + '. Routes: OSRM on the FOSSGIS servers, OpenStreetMap contributors (ODbL).';
  var ESTIMATE_NOTE = 'Seeing and transparency are model estimates (7Timer! from GFS), not ' +
    'measurements.';
  var STATIC_NOTE = 'Observing conditions need the app\'s server; the static demo has none.';

  var CSS = [
    '.sdaobs-row { display: flex; flex-wrap: wrap; align-items: center; gap: 6px; margin: 4px 0; font-size: 10px; }',
    '.sdaobs-row label { display: flex; align-items: center; gap: 6px; cursor: pointer; }',
    '.sdaobs-status { font-size: 9px; color: var(--hud-dim, #7a5500); margin: 2px 0 6px; }',
    '.sdaobs-summary { font-size: 10px; margin: 4px 0; }',
    '.sdaobs-scroll { overflow-x: auto; max-width: 100%; }',
    '.sdaobs-table { border-collapse: collapse; font-size: 8px; }',
    '.sdaobs-table td, .sdaobs-table th { padding: 1px 2px; min-width: 16px; text-align: center; ' +
      'border: 1px solid rgba(0,0,0,0.4); color: #000; }',
    '.sdaobs-table th { color: var(--hud-text, #ffb000); text-align: left; white-space: nowrap; }',
    '.sdaobs-legend { margin: 2px 0 6px; }',
    '.sdaobs-lrow { display: flex; align-items: center; gap: 4px; font-size: 9px; margin: 1px 0; }',
    '.sdaobs-chip { display: inline-block; width: 14px; height: 9px; border: 1px solid #666; }',
    '.sdaobs-note { font-size: 8px; color: var(--hud-dim, #7a5500); margin: 3px 0; }',
    '.sdaobs-credit { font-size: 8px; color: var(--hud-dim, #7a5500); margin-top: 6px; }',
    '.sdaobs-group { font-size: 10px; font-weight: bold; letter-spacing: 1px; margin: 10px 0 2px; ' +
      'border-top: 1px solid var(--hud-dim, #7a5500); padding-top: 6px; }'
  ].join('\n');

  function el(doc, tag, className, text) {
    var n = doc.createElement(tag);
    if (className) n.className = className;
    if (text !== undefined) n.textContent = text;
    return n;
  }

  function num(v) { return typeof v === 'number' && isFinite(v) ? v : null; }

  function hex2(v) { var s = Math.round(v).toString(16); return s.length < 2 ? '0' + s : s; }

  function mix(a, b, t) {
    t = Math.max(0, Math.min(1, t));
    var pa = [1, 3, 5].map(function (i) { return parseInt(a.substr(i, 2), 16); });
    var pb = [1, 3, 5].map(function (i) { return parseInt(b.substr(i, 2), 16); });
    return '#' + pa.map(function (x, i) { return hex2(x + (pb[i] - x) * t); }).join('');
  }

  function scoreColour(s) {
    s = num(s);
    if (s === null) return '#333333';
    if (s < 20) return '#5a1d1d';
    if (s < 40) return '#8a5a1d';
    if (s < 60) return '#8a8a1d';
    if (s < 80) return '#2f8a2f';
    return '#1dc34a';
  }

  // Clear sky dark blue, overcast pale grey.
  function cloudColour(pct) {
    pct = num(pct);
    return pct === null ? '#333333' : mix('#0b2a5a', '#d8d8d8', pct / 100);
  }

  function indexColour(i) {
    i = num(i);
    return i === null || i < 1 || i > 8 ? '#333333' : SEEING_COLOURS[i - 1];
  }

  function bortleOf(label) {
    for (var i = 0; i < BORTLE.length; i++) if (BORTLE[i].bortle === String(label)) return BORTLE[i];
    return null;
  }

  function sqmBand(row) {
    if (row.sqmMax === null) return row.sqmMin.toFixed(2) + '+';
    if (row.sqmMin === null) return 'below ' + row.sqmMax.toFixed(2);
    return row.sqmMin.toFixed(2) + ' to ' + row.sqmMax.toFixed(2);
  }

  function legendRows() {
    return BORTLE.map(function (r) {
      return { bortle: r.bortle, title: r.title, colour: r.colour, sqm: sqmBand(r) };
    });
  }

  var DAYS = ['Sun', 'Mon', 'Tue', 'Wed', 'Thu', 'Fri', 'Sat'];
  function pad2(n) { return (n < 10 ? '0' : '') + n; }
  // Local time of this browser, "Tue 21:00".
  function fmtTime(iso) {
    var d = new Date(iso);
    if (isNaN(d.getTime())) return String(iso || '');
    return DAYS[d.getDay()] + ' ' + pad2(d.getHours()) + ':' + pad2(d.getMinutes());
  }
  function fmtHour(iso) {
    var d = new Date(iso);
    return isNaN(d.getTime()) ? '' : pad2(d.getHours());
  }
  function fmtDrive(s) {
    s = num(s);
    if (s === null) return 'no road time';
    var h = Math.floor(s / 3600), mi = Math.round((s % 3600) / 60);
    return h ? h + ' h ' + mi + ' min' : mi + ' min';
  }
  function range(a, unit) {
    if (!a || a.length !== 2) return 'unknown';
    return a[1] === null ? 'over ' + a[0] + unit : a[0] + ' to ' + a[1] + unit;
  }
  function wrapLon(lon) { return ((lon + 180) % 360 + 360) % 360 - 180; }
  function fmtPos(lat, lon) {
    return Math.abs(lat).toFixed(3) + (lat >= 0 ? ' N, ' : ' S, ') +
      Math.abs(lon).toFixed(3) + (lon >= 0 ? ' E' : ' W');
  }

  function skyRows(s) {
    if (!s || s.error) return [];
    var f = s.falchi || {};
    return [
      ['SQM', s.sqm.toFixed(2) + ' mag/arcsec2 at the zenith (model, 2015 VIIRS data)'],
      ['BORTLE', s.bortle + ' (' + s.bortle_title + ')'],
      ['ARTIFICIAL', s.artificial_ucd + ' ucd/m2, ' + (num(f.ratio) !== null ? f.ratio.toFixed(2) : '?') +
        ' x the natural sky (174 ucd/m2)'],
      ['FALCHI LEVEL', (f.colour || '?') + ' (' + f.low + (f.high === null ? '+' : ' to ' + f.high) +
        ' x natural, Falchi et al. Table 1)']
    ];
  }

  function stepNow(report) {
    var steps = (report && report.steps) || [];
    return steps[0] || null;
  }

  // ---------------------------------------------------------------------
  // Module
  // ---------------------------------------------------------------------

  function createModule(ctx) {
    var C = global.Cesium;
    var viewer = ctx.viewer;
    var doc = global.document;
    var api = ctx.api || '';
    var m = { on: { light: false }, lightLayer: null, lightBuilt: null, spot: null, report: null,
      picking: false, dark: null, handler: null };
    var ds = new C.CustomDataSource('observing');
    if (viewer.dataSources && viewer.dataSources.add) viewer.dataSources.add(ds);
    m.ds = ds;

    function intel(msg) { if (ctx.addIntelItem) { try { ctx.addIntelItem(msg); } catch (e) { /* none */ } } }

    function getJson(path) {
      return global.fetch(api + path).then(function (r) {
        return r.json().catch(function () { return {}; }).then(function (b) {
          if (!r.ok) throw new Error((b && b.detail) || ('HTTP ' + r.status));
          return b;
        });
      });
    }

    // ---- conditions -----------------------------------------------------

    function spotRows(rep) {
      var now = stepNow(rep) || {};
      var rows = [['POSITION', fmtPos(rep.lat, rep.lon)]];
      if (rep.best) rows.push(['BEST STEP', fmtTime(rep.best.time) + ', score ' + rep.best.score]);
      rows.push(['SCORE NOW', String(now.score)]);
      var n = (rep.nights || [])[0];
      rows.push(['DARK', n ? fmtTime(n.start) + ' to ' + fmtTime(n.end) + ' (' + n.hours.toFixed(1) +
        ' h, ' + n.moon_free_hours.toFixed(1) + ' h without the Moon)' : 'no astronomical darkness in 72 h']);
      if (rep.moon_now) {
        rows.push(['MOON NOW', Math.round(rep.moon_now.illum * 100) + '% lit, ' +
          (rep.moon_now.waxing ? 'waxing' : 'waning') + ', ' + rep.moon_now.alt.toFixed(0) + ' deg ' +
          (rep.moon_now.alt > 0 ? 'up' : 'below the horizon')]);
      }
      if (now.cloud) {
        rows.push(['CLOUD NOW', now.cloud.total === null ? 'unknown' : Math.round(now.cloud.total) +
          '% total (low ' + (now.cloud.low === null ? '?' : now.cloud.low) + ', mid ' +
          (now.cloud.mid === null ? '?' : now.cloud.mid) + ', high ' + (now.cloud.high === null ? '?' :
          now.cloud.high) + '), ' + now.cloud.source]);
      }
      rows.push(['SEEING (ESTIMATE)', range(now.seeing_arcsec, ' arcsec')]);
      rows.push(['TRANSPARENCY (ESTIMATE)', range(now.transparency_mag, ' mag extinction')]);
      skyRows(rep.sky).forEach(function (r) { rows.push(r); });
      rows.push(['SCORE FORMULA', rep.score_formula]);
      rows.push(['SOURCE', rep.attribution]);
      return rows;
    }

    function placeSpot(rep) {
      if (m.spotEntity) ds.entities.remove(m.spotEntity);
      var best = rep.best ? rep.best.score : null;
      m.spotEntity = ds.entities.add({
        name: 'Observing conditions',
        position: C.Cartesian3.fromDegrees(rep.lon, rep.lat, 0),
        point: { pixelSize: 9, color: C.Color.fromCssColorString('#7fb2ff'),
          outlineColor: C.Color.BLACK, outlineWidth: 1 },
        label: { text: 'Observing' + (best !== null ? ': best ' + best : ''), font: '11px monospace',
          pixelOffset: new C.Cartesian2(0, -16),
          fillColor: C.Color.fromCssColorString('#cfe0ff') },
        properties: { type: 'observing spot', detail_rows: spotRows(rep) }
      });
    }

    function renderTable(rep) {
      m.tableBox.replaceChildren();
      var steps = rep.steps || [];
      var table = el(doc, 'table', 'sdaobs-table');
      function row(name, fill) {
        var tr = el(doc, 'tr', '');
        tr.appendChild(el(doc, 'th', '', name));
        steps.forEach(function (s) {
          var td = el(doc, 'td', '');
          fill(td, s);
          tr.appendChild(td);
        });
        table.appendChild(tr);
      }
      row('Hour', function (td, s) { td.textContent = fmtHour(s.time); td.title = fmtTime(s.time);
        td.style.background = mix('#2a5aa8', '#000000', s.darkness); td.style.color = '#ddd'; });
      row('Score', function (td, s) { td.textContent = String(s.score);
        td.style.background = scoreColour(s.score); td.style.color = '#fff'; });
      ['high', 'mid', 'low'].forEach(function (k) {
        row('Cloud ' + k, function (td, s) {
          var v = s.cloud ? s.cloud[k] : null;
          td.textContent = v === null ? '' : String(Math.round(v));
          td.style.background = cloudColour(v);
        });
      });
      row('Seeing*', function (td, s) {
        td.textContent = s.seeing_index === null ? '' : String(s.seeing_index);
        td.title = range(s.seeing_arcsec, ' arcsec');
        td.style.background = indexColour(s.seeing_index);
      });
      row('Transp.*', function (td, s) {
        td.textContent = s.transparency_index === null ? '' : String(s.transparency_index);
        td.title = range(s.transparency_mag, ' mag');
        td.style.background = indexColour(s.transparency_index);
      });
      row('Moon', function (td, s) {
        var up = s.moon_alt > 0;
        td.textContent = up ? String(Math.round(s.moon_illum * 100)) : '';
        td.title = 'Moon ' + s.moon_alt.toFixed(0) + ' deg, ' + Math.round(s.moon_illum * 100) + '% lit';
        td.style.background = up ? mix('#222222', '#f5e9a0', s.moon_illum) : '#111111';
      });
      var scroll = el(doc, 'div', 'sdaobs-scroll');
      scroll.appendChild(table);
      m.tableBox.appendChild(scroll);
      m.tableBox.appendChild(el(doc, 'div', 'sdaobs-note',
        'Hours in this browser\'s local time. Seeing and transparency are 7Timer! indices, 1 best ' +
        'to 8 worst (hover for arcseconds and magnitudes). Cloud in percent. Moon: percent lit ' +
        'while it is up. * ' + ESTIMATE_NOTE));
      m.tableBox.appendChild(el(doc, 'div', 'sdaobs-note', rep.score_formula));
    }

    function summary(rep) {
      var parts = [];
      if (rep.best) parts.push('Best: ' + fmtTime(rep.best.time) + ', score ' + rep.best.score + '.');
      var n = (rep.nights || [])[0];
      parts.push(n ? 'Dark ' + fmtTime(n.start) + ' to ' + fmtTime(n.end) + ', ' +
        n.moon_free_hours.toFixed(1) + ' h of it without the Moon.' :
        'No astronomical darkness in the next 72 hours.');
      if (rep.sky && !rep.sky.error) {
        parts.push('Sky: SQM ' + rep.sky.sqm.toFixed(2) + ', Bortle ' + rep.sky.bortle + '.');
      }
      return parts.join(' ');
    }

    function checkAt(lat, lon) {
      if (ctx.isStatic) { m.status.textContent = STATIC_NOTE; return Promise.resolve(null); }
      lat = Math.max(-90, Math.min(90, lat));
      lon = wrapLon(lon);
      m.spot = { lat: lat, lon: lon };
      m.status.textContent = 'Asking for conditions at ' + fmtPos(lat, lon) + '...';
      return getJson('/api/observing?lat=' + lat.toFixed(4) + '&lon=' + lon.toFixed(4))
        .then(function (rep) {
          m.report = rep;
          var errs = [];
          Object.keys(rep.errors || {}).forEach(function (k) { if (rep.errors[k]) errs.push(rep.errors[k]); });
          m.status.textContent = 'Conditions at ' + fmtPos(rep.lat, rep.lon) + '.' +
            (errs.length ? ' ' + errs.join(' ') : '');
          m.summary.textContent = summary(rep);
          renderTable(rep);
          placeSpot(rep);
          if (viewer.scene && viewer.scene.requestRender) viewer.scene.requestRender();
          return rep;
        }).catch(function (e) {
          m.status.textContent = 'Observing conditions did not load (' + e.message + ').';
          return null;
        });
    }

    function viewCentre() {
      var canvas = viewer.scene && viewer.scene.canvas;
      if (canvas && viewer.camera.pickEllipsoid && C.Cartesian2) {
        var cart = viewer.camera.pickEllipsoid(new C.Cartesian2(canvas.clientWidth / 2,
          canvas.clientHeight / 2), viewer.scene.globe && viewer.scene.globe.ellipsoid);
        if (cart) {
          var c = C.Cartographic.fromCartesian(cart);
          return { lat: C.Math.toDegrees(c.latitude), lon: C.Math.toDegrees(c.longitude) };
        }
      }
      var pc = viewer.camera.positionCartographic;
      return pc ? { lat: C.Math.toDegrees(pc.latitude), lon: C.Math.toDegrees(pc.longitude) } : null;
    }

    // ---- light pollution ----------------------------------------------------

    function removeLight() {
      if (m.lightLayer && viewer.imageryLayers) viewer.imageryLayers.remove(m.lightLayer, true);
      m.lightLayer = null;
    }

    function setLight(on) {
      m.on.light = !!on;
      if (m.lightBox) m.lightBox.checked = m.on.light;
      if (!on) {
        removeLight();
        m.lightStatus.textContent = 'Off.';
        return Promise.resolve();
      }
      if (ctx.isStatic) { m.lightStatus.textContent = STATIC_NOTE; return Promise.resolve(); }
      m.lightStatus.textContent = 'Loading...';
      return getJson('/api/observing/light/status').then(function (st) {
        if (!m.on.light) return;
        removeLight();
        var provider;
        m.lightBuilt = !!st.built;
        if (st.built) {
          provider = new C.UrlTemplateImageryProvider({
            url: api + '/api/observing/light/{z}/{x}/{y}.png',
            tilingScheme: C.GeographicTilingScheme ? new C.GeographicTilingScheme() : undefined,
            maximumLevel: st.max_level || 6,
            credit: new C.Credit(ATLAS_CREDIT)
          });
          m.lightStatus.textContent = 'Bortle class from the 2015 atlas (cells of ' +
            Math.round((st.cell_deg || 0.0167) * 111) + ' km). Click the ground for SQM.';
        } else {
          provider = new C.UrlTemplateImageryProvider({ url: BLACK_MARBLE_URL, maximumLevel: 8,
            credit: new C.Credit(BLACK_MARBLE_CREDIT) });
          m.lightStatus.textContent = (st.message || 'The atlas is not built.');
        }
        var layer = viewer.imageryLayers.addImageryProvider
          ? viewer.imageryLayers.addImageryProvider(provider)
          : viewer.imageryLayers.add(new C.ImageryLayer(provider));
        layer.alpha = st.built ? 0.75 : 0.9;
        m.lightLayer = layer;
      }).catch(function (e) {
        m.lightStatus.textContent = 'The light pollution layer did not load (' + e.message + ').';
      });
    }

    function describeAt(lon, lat) {
      if (ctx.isStatic) return Promise.resolve(null);
      return getJson('/api/observing/sky?lat=' + lat.toFixed(4) + '&lon=' + wrapLon(lon).toFixed(4))
        .then(function (s) {
          var rows = [['POSITION', fmtPos(lat, wrapLon(lon))]];
          if (s.error) {
            if (m.lightBuilt === false) {
              rows.push(['SHOWING', 'NASA Black Marble: light emitted upward, seen from orbit. It is ' +
                'not sky brightness, so it gives no SQM or Bortle class.']);
            }
            rows.push(['NOTE', s.error]);
            rows.push(['SOURCE', s.attribution]);
            return { name: 'Night lights', type: 'light pollution', rows: rows };
          }
          skyRows(s).forEach(function (r) { rows.push(r); });
          rows.push(['METHOD', s.method]);
          rows.push(['SOURCE', s.attribution]);
          return { name: 'Night sky brightness: Bortle ' + s.bortle, type: 'light pollution',
            rows: rows };
        }).catch(function (e) {
          return { name: 'Night sky brightness', type: 'light pollution',
            rows: [['NOTE', 'The sky brightness did not load (' + e.message + ').']] };
        });
    }

    // ---- dark-sky finder --------------------------------------------------

    function clearDark() {
      (m.darkEntities || []).forEach(function (e) { ds.entities.remove(e); });
      m.darkEntities = [];
    }

    function findDark() {
      if (ctx.isStatic) { m.darkStatus.textContent = STATIC_NOTE; return Promise.resolve(null); }
      var at = m.spot || viewCentre();
      if (!at) { m.darkStatus.textContent = 'Point the globe at a place first.'; return Promise.resolve(null); }
      m.darkStatus.textContent = 'Searching within 100 km of ' + fmtPos(at.lat, at.lon) + '...';
      return getJson('/api/observing/darksky?lat=' + at.lat.toFixed(4) + '&lon=' +
          wrapLon(at.lon).toFixed(4)).then(function (r) {
        clearDark();
        m.dark = r;
        var p = r.pick;
        if (!p) {
          m.darkStatus.textContent = r.note || r.error || 'No darker sky within reach.';
          return r;
        }
        var drive = p.drive_s === null || p.drive_s === undefined ? 'no road time' :
          fmtDrive(p.drive_s) + ', ' + (p.drive_m / 1000).toFixed(0) + ' km by road';
        var from = r.origin ? 'SQM ' + r.origin.sqm.toFixed(2) + ' (Bortle ' + r.origin.bortle + ') here' : '';
        var rows = [['POSITION', fmtPos(p.lat, p.lon)]].concat(skyRows(p));
        rows.push(['DRIVE', drive]);
        if (from) rows.push(['START', from]);
        rows.push(['METHOD', r.method]);
        if (r.error) rows.push(['NOTE', r.error]);
        rows.push(['SOURCE', r.attribution]);
        var colour = (bortleOf(p.bortle) || BORTLE[0]).colour;
        m.darkEntities.push(ds.entities.add({
          name: 'Darkest sky by road: Bortle ' + p.bortle,
          position: C.Cartesian3.fromDegrees(p.lon, p.lat, 0),
          point: { pixelSize: 12, color: C.Color.fromCssColorString(colour),
            outlineColor: C.Color.fromCssColorString('#7fb2ff'), outlineWidth: 2 },
          label: { text: 'Dark sky: SQM ' + p.sqm.toFixed(2), font: '11px monospace',
            pixelOffset: new C.Cartesian2(0, -18), fillColor: C.Color.fromCssColorString('#cfe0ff') },
          properties: { type: 'dark-sky site', detail_rows: rows }
        }));
        if (r.route && r.route.length > 1) {
          var flat = [];
          r.route.forEach(function (pt) { flat.push(pt[0], pt[1]); });
          m.darkEntities.push(ds.entities.add({
            name: 'Drive to the dark-sky site',
            polyline: { positions: C.Cartesian3.fromDegreesArray ? C.Cartesian3.fromDegreesArray(flat) : flat,
              width: 3, clampToGround: true, material: C.Color.fromCssColorString('#7fb2ff') },
            properties: { type: 'route', detail_rows: [['DRIVE', drive],
              ['TO', fmtPos(p.lat, p.lon) + ', SQM ' + p.sqm.toFixed(2)],
              ['SOURCE', 'OSRM on the FOSSGIS servers, OpenStreetMap contributors (ODbL)']] }
          }));
        }
        m.darkStatus.textContent = 'Darkest by road: SQM ' + p.sqm.toFixed(2) + ', Bortle ' + p.bortle +
          ', ' + drive + '.' + (r.error ? ' ' + r.error : '');
        if (viewer.scene && viewer.scene.requestRender) viewer.scene.requestRender();
        return r;
      }).catch(function (e) {
        m.darkStatus.textContent = 'The dark-sky finder did not answer (' + e.message + ').';
        return null;
      });
    }

    // ---- clicks -------------------------------------------------------------

    function groundAt(position) {
      var cart = viewer.camera.pickEllipsoid(position, viewer.scene.globe && viewer.scene.globe.ellipsoid);
      if (!cart) return null;
      var c = C.Cartographic.fromCartesian(cart);
      return { lat: C.Math.toDegrees(c.latitude), lon: C.Math.toDegrees(c.longitude) };
    }

    function onClick(click) {
      if (!(m.picking || m.on.light)) return null;
      if (global.SDAMapTools && global.SDAMapTools.isActive && global.SDAMapTools.isActive()) return null;
      var picked = viewer.scene.pick ? viewer.scene.pick(click.position) : undefined;
      if (C.defined(picked) && !m.picking) return null;
      var at = groundAt(click.position);
      if (!at) return null;
      if (m.picking) {
        m.picking = false;
        if (m.pickBtn) m.pickBtn.textContent = 'Pick a spot';
        return checkAt(at.lat, at.lon);
      }
      return describeAt(at.lon, at.lat).then(function (card) {
        // After the page's own click handler, which hides the card on bare ground.
        if (card) global.setTimeout(function () { ctx.showInfoCard(card); }, 0);
        return card;
      });
    }

    function wireClicks() {
      if (!C.ScreenSpaceEventHandler || !viewer.scene || !viewer.scene.canvas) return;
      var handler = new C.ScreenSpaceEventHandler(viewer.scene.canvas);
      handler.setInputAction(onClick, C.ScreenSpaceEventType.LEFT_CLICK);
      m.handler = handler;
    }

    // ---- panel ----------------------------------------------------------------

    function button(text, fn) {
      var b = el(doc, 'button', 'mode-btn sdaobs-btn', text);
      b.type = 'button';
      b.addEventListener('click', function () { fn(); });
      return b;
    }

    function buildPanel() {
      var root = el(doc, 'div', 'panel sdaobserving');
      var h = el(doc, 'h3', '', PANEL_TITLE);
      root.appendChild(h);
      var body = el(doc, 'div', 'panel-body');
      root.appendChild(body);

      var row = el(doc, 'div', 'sdaobs-row');
      row.appendChild(button('Conditions at view centre', function () {
        var c = viewCentre();
        if (c) checkAt(c.lat, c.lon); else m.status.textContent = 'Point the globe at a place first.';
      }));
      m.pickBtn = button('Pick a spot', function () {
        m.picking = !m.picking;
        m.pickBtn.textContent = m.picking ? 'Click the globe...' : 'Pick a spot';
        m.status.textContent = m.picking ? 'Click the globe where you want to observe.' : '';
      });
      row.appendChild(m.pickBtn);
      body.appendChild(row);
      m.status = el(doc, 'div', 'sdaobs-status', ctx.isStatic ? STATIC_NOTE :
        'Cloud layers, seeing, transparency, the Moon and darkness for 72 hours.');
      body.appendChild(m.status);
      m.summary = el(doc, 'div', 'sdaobs-summary', '');
      body.appendChild(m.summary);
      m.tableBox = el(doc, 'div', 'sdaobs-tablebox');
      body.appendChild(m.tableBox);

      body.appendChild(el(doc, 'div', 'sdaobs-group', 'Light pollution'));
      var lrow = el(doc, 'div', 'sdaobs-row');
      var lab = el(doc, 'label', '');
      m.lightBox = el(doc, 'input', '');
      m.lightBox.type = 'checkbox';
      m.lightBox.addEventListener('change', function () { setLight(!!m.lightBox.checked); });
      lab.appendChild(m.lightBox);
      lab.appendChild(doc.createTextNode('Light pollution (Bortle class)'));
      lrow.appendChild(lab);
      body.appendChild(lrow);
      m.lightStatus = el(doc, 'div', 'sdaobs-status', 'Off.');
      body.appendChild(m.lightStatus);
      var legend = el(doc, 'div', 'sdaobs-legend');
      legendRows().forEach(function (r) {
        var line = el(doc, 'div', 'sdaobs-lrow');
        var chip = el(doc, 'span', 'sdaobs-chip');
        chip.style.background = r.colour;
        line.appendChild(chip);
        line.appendChild(el(doc, 'span', 'sdaobs-ltext', 'Bortle ' + r.bortle + ': ' + r.title +
          ', SQM ' + r.sqm));
        legend.appendChild(line);
      });
      body.appendChild(legend);
      body.appendChild(el(doc, 'div', 'sdaobs-note', 'Total zenith brightness = the atlas\'s ' +
        'artificial light + a natural 22.0 mag/arcsec2 sky; Bortle bands are approximate.'));
      var drow = el(doc, 'div', 'sdaobs-row');
      drow.appendChild(button('Find the darkest sky within 100 km by road', findDark));
      body.appendChild(drow);
      m.darkStatus = el(doc, 'div', 'sdaobs-status', '');
      body.appendChild(m.darkStatus);
      body.appendChild(el(doc, 'div', 'sdaobs-credit', CREDITS));
      h.addEventListener('click', function (evt) {
        if (evt && evt.target && evt.target.tagName === 'INPUT') return;
        root.classList.toggle('collapsed');
      });
      return root;
    }

    if (doc && !doc.getElementById(STYLE_ID)) {
      var st = doc.createElement('style');
      st.id = STYLE_ID;
      st.textContent = CSS;
      (doc.head || doc.body).appendChild(st);
    }
    m.root = buildPanel();
    wireClicks();
    m.checkAt = checkAt;
    m.setLight = setLight;
    m.describeAt = describeAt;
    m.findDark = findDark;
    m.onClick = onClick;
    m.clear = function () { clearDark(); if (m.spotEntity) ds.entities.remove(m.spotEntity); m.spotEntity = null; };
    m.state = function () {
      return { light: m.on.light, lightLayer: !!m.lightLayer, lightBuilt: m.lightBuilt,
        spot: m.spot, entities: ds.entities.values.length, picking: m.picking,
        steps: m.report ? (m.report.steps || []).length : 0 };
    };
    intel('Observing conditions ready');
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
      return false;
    }
  }

  global.SDAObserving = {
    init: init,
    // On: the light pollution layer; off: the layer and everything drawn.
    setEnabled: function (on) {
      if (!current) return;
      current.setLight(!!on);
      if (!on) current.clear();
    },
    checkAt: function (lat, lon) { return current ? current.checkAt(lat, lon) : Promise.resolve(null); },
    setLight: function (on) { return current ? current.setLight(on) : Promise.resolve(); },
    describeAt: function (lon, lat) { return current ? current.describeAt(lon, lat) : Promise.resolve(null); },
    findDark: function () { return current ? current.findDark() : Promise.resolve(null); },
    _click: function (click) { return current ? current.onClick(click) : null; },
    state: function () { return current ? current.state() : null; },
    BORTLE: BORTLE,
    legendRows: legendRows,
    scoreColour: scoreColour,
    cloudColour: cloudColour,
    indexColour: indexColour,
    fmtDrive: fmtDrive,
    BLACK_MARBLE_URL: BLACK_MARBLE_URL
  };
})(typeof window !== 'undefined' ? window : this);
