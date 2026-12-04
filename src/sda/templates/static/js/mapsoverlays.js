// Google Maps style overlays on the Vantage globe: live traffic, transit lines
// and air quality, each one checkbox in the "Traffic, transit and air" panel.
//
//   Live traffic   TomTom Traffic Flow tiles through this app's server
//                  (/api/tiles/traffic/{z}/{x}/{y}.png), because the key stays
//                  server-side. TOMTOM_API_KEY is free and asks for no card.
//                  Without it the panel says what the key adds and turns on the
//                  simulated traffic layer [T] instead, which animates cars on
//                  OpenStreetMap roads and measures nothing.
//   Transit lines  OpenRailwayMap's keyless raster tiles, straight from its
//                  servers (they send Access-Control-Allow-Origin: *): main and
//                  high-speed lines, branch lines, metro, light rail and tram.
//   Air quality    /api/airquality: Open-Meteo's CAMS model on a 12 by 8 grid
//                  over the view, each cell tinted in the US EPA AQI colours and
//                  labelled with its AQI. Reloaded when the camera stops on a new
//                  box and every 30 minutes. A "Colour by" choice swaps the AQI
//                  for one pollen species (alder, birch, grass, mugwort, olive,
//                  ragweed) from CAMS's European pollen forecast, in grains per
//                  cubic metre; it covers Europe only, so elsewhere the cells
//                  say no data. Every cell's card lists all six species.
//
// Movement group (where trips are not free to measure):
//   GPS traces     OpenStreetMap's public GPS traces tiles, keyless and straight
//                  from gps-tile.openstreetmap.org (Access-Control-Allow-Origin: *):
//                  every trace people uploaded as public or identifiable, so the
//                  lines show where people actually travel, paths and tracks too.
//   Live congestion  the Live traffic box above (TomTom flow), not a second layer.
//   Traffic counts /api/traffic-counts: annual average daily traffic from the US
//                  state DOTs that publish it free (sda.trafficcounts), one dot per
//                  count, each card naming the count's year. Signal level of
//                  service stays out: nobody publishes it free.
//
// Everything drawn answers a click: an air-quality cell is an Entity with
// properties.type and detail_rows; a click on bare ground while a tile overlay
// is on shows a card naming the overlay and its colour key. Tile overlays lie on
// the globe surface, so the photorealistic 3D city (globe hidden) hides them and
// the panel says so. Text is only ever set with textContent.

(function (global) {
  'use strict';

  var PANEL_TITLE = 'Traffic, transit and air';
  var STYLE_ID = 'sda-mapsoverlays-style';

  var AQI_COLOURS = ['#00e400', '#ffff00', '#ff7e00', '#ff0000', '#8f3f97', '#7e0023'];
  var AQI_TOPS = [50, 100, 150, 200, 300];
  var AQI_NAMES = ['Good', 'Moderate', 'Unhealthy for sensitive groups', 'Unhealthy',
    'Very unhealthy', 'Hazardous'];
  var NO_DATA_COLOUR = '#808080';

  var POLLEN_SPECIES = ['alder', 'birch', 'grass', 'mugwort', 'olive', 'ragweed'];
  // Lower edge of each band in grains per cubic metre; one general scale for all six.
  var POLLEN_LOWS = [1, 10, 50, 200];
  var POLLEN_NAMES = ['None', 'Low', 'Moderate', 'High', 'Very high'];
  var POLLEN_COLOURS = ['#c6dbef', '#a1d99b', '#fed976', '#fd8d3c', '#e31a1c'];
  var POLLEN_NOTE = 'CAMS European pollen forecast: Europe only, and each species only in its season';

  var ORM_URL = 'https://{s}.tiles.openrailwaymap.org/standard/{z}/{x}/{y}.png';
  var ORM_CREDIT = 'Transit lines: OpenRailwayMap (CC BY-SA 2.0), data OpenStreetMap contributors (ODbL)';
  var ORM_KEY = 'Orange: main lines; red: high-speed lines; olive: branch lines; blue: ' +
    'metro and subway, paler where it runs in a tunnel; green: light rail; pink: tram; grey: ' +
    'sidings, yards and disused track';
  var TOMTOM_CREDIT = 'Traffic: TomTom';
  var TRAFFIC_KEY = 'Green: free flow; orange: slower than usual; red: queuing; ' +
    'dark red: closed or standing';
  var AQ_SOURCE = 'Open-Meteo (CC BY 4.0) from CAMS, the Copernicus Atmosphere Monitoring Service';

  var GPS_URL = 'https://gps-tile.openstreetmap.org/lines/{z}/{x}/{y}.png';
  var GPS_CREDIT = 'GPS traces: OpenStreetMap contributors (public GPS uploads, openstreetmap.org/traces)';
  var GPS_KEY = 'Each line is part of a GPS trace someone uploaded to OpenStreetMap; its colour shows ' +
    'the direction of travel, and dense colour means many trips';
  var COUNT_COLOURS = ['#4daf4a', '#a6d96a', '#fee08b', '#fc8d59', '#d73027'];
  var COUNT_TOPS = [5000, 20000, 50000, 100000];
  var COUNT_SPAN_DEG = 1.0;
  var COUNTS_CREDIT = 'Traffic counts: US state DOTs (Caltrans, TxDOT, WSDOT, NCDOT, FDOT, UDOT, WVDOT), ' +
    'public data';

  var timing = { trafficMs: 120000, aqMs: 30 * 60000, settleMs: 800, swapMs: 4000 };
  var clockFn = function () { return Date.now(); };

  // ---------------------------------------------------------------------
  // Pure helpers
  // ---------------------------------------------------------------------

  function aqiIndex(v) {
    if (v === null || v === undefined || typeof v !== 'number' || !isFinite(v) || v < 0) return -1;
    for (var i = 0; i < AQI_TOPS.length; i++) if (v <= AQI_TOPS[i]) return i;
    return AQI_TOPS.length;
  }

  function aqiColour(v) { var i = aqiIndex(v); return i < 0 ? NO_DATA_COLOUR : AQI_COLOURS[i]; }

  function pollenIndex(v) {
    if (v === null || v === undefined || typeof v !== 'number' || !isFinite(v) || v < 0) return -1;
    var i = 0;
    while (i < POLLEN_LOWS.length && v >= POLLEN_LOWS[i]) i++;
    return i;
  }

  function pollenColour(v) { var i = pollenIndex(v); return i < 0 ? NO_DATA_COLOUR : POLLEN_COLOURS[i]; }
  function pollenBand(v) { var i = pollenIndex(v); return i < 0 ? 'No data' : POLLEN_NAMES[i]; }
  function pollenOf(p, species) {
    var v = p && p.pollen ? p.pollen[species] : null;
    return typeof v === 'number' && isFinite(v) ? v : null;
  }
  function cap1(s) { return s.charAt(0).toUpperCase() + s.slice(1); }
  function aqiBand(v) { var i = aqiIndex(v); return i < 0 ? 'No data' : AQI_NAMES[i]; }

  function utcClock(ms) {
    var d = new Date(ms);
    return ('0' + d.getUTCHours()).slice(-2) + ':' + ('0' + d.getUTCMinutes()).slice(-2) + ' UTC';
  }

  function hourOf(iso) {
    var m = /T(\d\d:\d\d)/.exec(String(iso || ''));
    return m ? m[1] + ' UTC' : 'unknown hour';
  }

  function wrapLon(lon) {
    var out = ((lon + 180) % 360 + 360) % 360 - 180;
    return out === -180 && lon > 0 ? 180 : out;
  }

  function countIndex(n) {
    if (typeof n !== 'number' || !isFinite(n) || n <= 0) return -1;
    for (var i = 0; i < COUNT_TOPS.length; i++) if (n < COUNT_TOPS[i]) return i;
    return COUNT_TOPS.length;
  }

  function countColour(n) { var i = countIndex(n); return i < 0 ? NO_DATA_COLOUR : COUNT_COLOURS[i]; }

  // 5610 -> '5,610'; 293000 -> '293,000'.
  function formatCount(n) {
    if (typeof n !== 'number' || !isFinite(n)) return 'no count';
    var s = String(Math.round(n)), out = '';
    while (s.length > 3) { out = ',' + s.slice(-3) + out; s = s.slice(0, -3); }
    return s + out;
  }

  // 5610 -> '5.6k'; 293000 -> '293k': the label on the globe.
  function shortCount(n) {
    if (typeof n !== 'number' || !isFinite(n)) return '';
    if (n < 1000) return String(Math.round(n));
    var k = n / 1000;
    return (k < 10 ? Math.round(k * 10) / 10 : Math.round(k)) + 'k';
  }

  function fmt(v, unit) {
    return v === null || v === undefined ? 'no data' : (Math.round(v * 10) / 10) + ' ' + unit;
  }

  function median(list) {
    if (!list.length) return null;
    var s = list.slice().sort(function (a, b) { return a - b; });
    var mid = Math.floor(s.length / 2);
    return s.length % 2 ? s[mid] : Math.round((s[mid - 1] + s[mid]) / 2);
  }

  // The camera's view as a degree box; a horizon view or a camera in space falls
  // back to a box around the point below the camera, sized by its height.
  function viewBox(viewer) {
    var C = global.Cesium;
    var cam = viewer.camera;
    var rect = null;
    try { rect = cam.computeViewRectangle(viewer.scene.globe.ellipsoid); } catch (e) { rect = null; }
    if (rect && isFinite(rect.west) && isFinite(rect.north)) {
      var deg = C.Math.toDegrees;
      return { south: deg(rect.south), west: deg(rect.west), north: deg(rect.north),
        east: deg(rect.east) };
    }
    var c = cam.positionCartographic;
    if (!c) return null;
    var lat = C.Math.toDegrees(c.latitude), lon = C.Math.toDegrees(c.longitude);
    var half = Math.max(0.05, Math.min(60, (c.height || 0) / 111000));
    return { south: Math.max(-89.9, lat - half), north: Math.min(89.9, lat + half),
      west: wrapLon(lon - half * 1.5), east: wrapLon(lon + half * 1.5) };
  }

  var NEAR_HEIGHT_M = 60000;
  var NEAR_HALF_DEG = 0.3;
  function nearBox(viewer) {
    var C = global.Cesium;
    var cam = viewer.camera;
    var c = cam.positionCartographic;
    if (!c || !(c.height < NEAR_HEIGHT_M)) return null;
    try {
      var canvas = viewer.scene.canvas;
      var hit = cam.pickEllipsoid(new C.Cartesian2(canvas.clientWidth / 2, canvas.clientHeight / 2),
        viewer.scene.globe.ellipsoid);
      var at = hit && C.Cartographic.fromCartesian(hit);
      if (at && isFinite(at.latitude)) c = at;
    } catch (e) { /* the ground under the camera, then */ }
    var lat = C.Math.toDegrees(c.latitude), lon = C.Math.toDegrees(c.longitude);
    var half = NEAR_HALF_DEG, halfLon = Math.min(0.45, half / Math.max(0.2, Math.cos(c.latitude)));
    return { south: Math.max(-89.9, lat - half), north: Math.min(89.9, lat + half),
      west: wrapLon(lon - halfLon), east: wrapLon(lon + halfLon) };
  }

  function boxQuery(b) {
    function r(x) { return (Math.round(x * 1000) / 1000).toFixed(3); }
    var s = Math.max(-90, Math.min(90, b.south)), n = Math.max(-90, Math.min(90, b.north));
    return 'south=' + r(s) + '&west=' + r(Math.max(-180, Math.min(180, b.west))) +
      '&north=' + r(n) + '&east=' + r(Math.max(-180, Math.min(180, b.east)));
  }

  // ---------------------------------------------------------------------
  // DOM
  // ---------------------------------------------------------------------

  var CSS = [
    '.sdamo-row { display: flex; align-items: center; gap: 6px; margin: 4px 0; font-size: 10px; }',
    '.sdamo-row label { display: flex; align-items: center; gap: 6px; cursor: pointer; }',
    '.sdamo-status { font-size: 9px; color: var(--hud-dim, #a5abb3); margin: 0 0 6px 18px; }',
    '.sdamo-legend { display: flex; flex-wrap: wrap; gap: 3px; margin: 2px 0 6px 18px; }',
    '.sdamo-chip { font-size: 8px; padding: 1px 4px; color: #000; border-radius: 2px; }',
    '.sdamo-cchip { font-size: 8px; padding: 1px 4px; color: #000; border-radius: 2px; }',
    '.sdamo-credit { font-size: 8px; color: var(--hud-dim, #a5abb3); margin-top: 4px; }',
    '.sdamo-group { font-size: 10px; font-weight: bold; letter-spacing: 1px; margin: 10px 0 2px; ' +
      'border-top: 1px solid var(--hud-dim, #a5abb3); padding-top: 6px; }'
  ].join('\n');

  function el(doc, tag, className, text) {
    var n = doc.createElement(tag);
    if (className) n.className = className;
    if (text !== undefined) n.textContent = text;
    return n;
  }

  // ---------------------------------------------------------------------
  // Module
  // ---------------------------------------------------------------------

  function createModule(ctx) {
    var C = global.Cesium;
    var doc = global.document;
    var viewer = ctx.viewer;
    var api = ctx.api || '';
    var m = {
      on: { traffic: false, transit: false, air: false, gps: false, counts: false },
      gpsLayer: null, countsSource: null, countsKey: null, countsNote: '', countsSeq: 0,
      countsShown: 0,
      trafficLayers: [], transitLayer: null, trafficSlot: null, trafficErrors: 0,
      trafficLive: null, trafficNote: '', simTurnedOn: false,
      airSource: null, airKey: null, airAt: 0, airNote: '', airSeq: 0, airPoints: [],
      airMetric: 'aqi', airData: null, metricSel: null, legendEl: null,
      timers: {}, boxes: {}, statusEls: {}
    };

    function intel(msg) { if (typeof ctx.addIntelItem === 'function') ctx.addIntelItem(msg); }
    function imagery() { return viewer.imageryLayers; }
    function globeHidden() {
      return !!(viewer.scene && viewer.scene.globe && viewer.scene.globe.show === false);
    }

    function setStatus(name, text) {
      var s = m.statusEls[name];
      if (s) s.textContent = text;
    }

    function hiddenNote(name) {
      return m.on[name] && globeHidden()
        ? ' Hidden in photorealistic 3D: it lies on the globe surface, which the 3D tiles replace.'
        : '';
    }

    // ----------------------------------------------------------- transit

    function transitStatus() {
      if (!m.on.transit) { setStatus('transit', 'Off. OpenRailwayMap rail, metro and tram lines.'); return; }
      setStatus('transit', ORM_KEY + '.' + hiddenNote('transit'));
    }

    function setTransit(on) {
      m.on.transit = !!on;
      if (m.boxes.transit) m.boxes.transit.checked = m.on.transit;
      var coll = imagery();
      if (m.on.transit && !m.transitLayer && coll) {
        var p = new C.UrlTemplateImageryProvider({ url: ORM_URL, subdomains: ['a', 'b', 'c'],
          maximumLevel: 19, credit: new C.Credit(ORM_CREDIT) });
        m.transitLayer = new C.ImageryLayer(p);
        coll.add(m.transitLayer);
      } else if (!m.on.transit && m.transitLayer && coll) {
        try { coll.remove(m.transitLayer, true); } catch (e) { /* gone */ }
        m.transitLayer = null;
      }
      transitStatus();
    }

    // ----------------------------------------------------------- traffic

    function trafficStatus() {
      if (!m.on.traffic) {
        setStatus('traffic', 'Off. Live road speeds from TomTom (free key).');
        return;
      }
      if (m.trafficLive === null) { setStatus('traffic', 'Asking the server for live traffic...'); return; }
      if (!m.trafficLive) { setStatus('traffic', m.trafficNote); return; }
      var s = TRAFFIC_KEY + '. TomTom, refreshed every ' + Math.round(timing.trafficMs / 60000) +
        ' min (tiles from ' + utcClock(m.trafficSlot) + ').';
      if (m.trafficNote) s += ' ' + m.trafficNote;
      else if (m.trafficErrors > 0) s += ' ' + m.trafficErrors + ' tiles failed to load.';
      setStatus('traffic', s + hiddenNote('traffic'));
    }

    function simulatedBox() { return doc && doc.getElementById ? doc.getElementById('layer-traffic') : null; }

    function setSimulated(on) {
      var box = simulatedBox();
      if (!box || !!box.checked === !!on || typeof box.click !== 'function') return false;
      box.click();
      return true;
    }

    function removeTraffic(list) {
      var coll = imagery();
      (list || []).forEach(function (l) { try { coll.remove(l, true); } catch (e) { /* gone */ } });
    }

    function onTileError() {
      m.trafficErrors += 1;
      if (m.trafficErrors === 1 || m.trafficErrors % 25 === 0) refreshTrafficStatus();
      trafficStatus();
    }

    function addTrafficLayer() {
      if (!m.on.traffic || !m.trafficLive || !imagery()) return;
      var slot = Math.floor(clockFn() / timing.trafficMs) * timing.trafficMs;
      if (slot === m.trafficSlot && m.trafficLayers.length) return;
      var old = m.trafficLayers;
      var p = new C.UrlTemplateImageryProvider({
        url: api + '/api/tiles/traffic/{z}/{x}/{y}.png?_=' + slot, maximumLevel: 18,
        credit: new C.Credit(TOMTOM_CREDIT) });
      if (p.errorEvent && p.errorEvent.addEventListener) p.errorEvent.addEventListener(onTileError);
      var layer = new C.ImageryLayer(p);
      m.trafficSlot = slot;
      m.trafficErrors = 0;
      m.trafficLayers = [layer];
      imagery().add(layer);
      if (old.length) global.setTimeout(function () { removeTraffic(old); }, timing.swapMs);
      trafficStatus();
    }

    function refreshTrafficStatus() {
      return fetch(api + '/api/tiles/traffic/status').then(function (r) {
        if (!r.ok) throw new Error('HTTP ' + r.status);
        return r.json();
      }).then(function (s) {
        if (!m.on.traffic) return;
        m.trafficLive = !!s.live_traffic;
        if (!m.trafficLive) {
          m.trafficNote = String(s.message || 'Set TOMTOM_API_KEY for live traffic.') +
            ' Showing the simulated traffic layer [T] meanwhile: cars animated on major roads, ' +
            'not measurements.';
          if (setSimulated(true)) m.simTurnedOn = true;
        } else {
          m.trafficNote = s.error ? String(s.error) : '';
          addTrafficLayer();
        }
        trafficStatus();
      }).catch(function () {
        if (!m.on.traffic) return;
        m.trafficLive = false;
        m.trafficNote = 'Live traffic needs this app\'s server, which did not answer.';
        trafficStatus();
      });
    }

    function setTraffic(on) {
      m.on.traffic = !!on;
      if (m.boxes.traffic) m.boxes.traffic.checked = m.on.traffic;
      if (m.on.traffic) {
        if (ctx.isStatic) {
          m.trafficLive = false;
          m.trafficNote = 'Live traffic needs the app\'s server; the static demo has none.';
        } else {
          m.trafficLive = null;
          m.trafficNote = '';
          refreshTrafficStatus();
        }
        if (!m.timers.traffic) {
          m.timers.traffic = global.setInterval(function () { addTrafficLayer(); trafficStatus(); },
            Math.min(timing.trafficMs, 60000));
        }
      } else {
        removeTraffic(m.trafficLayers);
        m.trafficLayers = [];
        m.trafficSlot = null;
        m.trafficLive = null;
        if (m.simTurnedOn) { setSimulated(false); m.simTurnedOn = false; }
        if (m.timers.traffic) { global.clearInterval(m.timers.traffic); m.timers.traffic = null; }
      }
      trafficStatus();
    }

    // ----------------------------------------------------------- air quality

    function airStatus() {
      if (!m.on.air) {
        setStatus('air', 'Off. US AQI and European pollen from the CAMS model over the view.');
        return;
      }
      setStatus('air', m.airNote);
    }

    function clearAir() {
      if (m.airSource) m.airSource.entities.removeAll();
      m.airPoints = [];
    }

    function airRows(p, data) {
      return [
        ['US AQI', p.us_aqi === null || p.us_aqi === undefined ? 'no data' : String(p.us_aqi)],
        ['BAND', aqiBand(p.us_aqi)],
        ['PM2.5', fmt(p.pm2_5, 'ug/m3')],
        ['PM10', fmt(p.pm10, 'ug/m3')],
        ['OZONE', fmt(p.ozone, 'ug/m3')],
        ['HOUR', hourOf(p.time)]
      ].concat(POLLEN_SPECIES.map(function (sp) {
        var v = pollenOf(p, sp);
        return [sp.toUpperCase() + ' POLLEN', v === null ? 'no data (CAMS pollen covers Europe only)'
          : (Math.round(v * 10) / 10) + ' grains/m3 (' + pollenBand(v) + ')'];
      })).concat([
        ['CELL', p.lat.toFixed(3) + ', ' + p.lon.toFixed(3) + ' (' + data.cell_deg[0].toFixed(3) +
          ' x ' + data.cell_deg[1].toFixed(3) + ' deg)'],
        ['MEANING', 'Model value for this cell (CAMS), not a ground station reading'],
        ['POLLEN BANDS', 'None under 1, low 1-9, moderate 10-49, high 50-199, very high 200+ ' +
          'grains/m3; one general scale, and sensitivity differs by species and person'],
        ['SOURCE', AQ_SOURCE]
      ]);
    }

    function drawAir(data) {
      clearAir();
      if (!m.airSource) return;
      m.airData = data;
      var dl = data.cell_deg[0] / 2, dn = data.cell_deg[1] / 2;
      var labels = data.cell_deg[1] < 5;
      var sp = m.airMetric === 'aqi' ? null : m.airMetric;
      (data.points || []).forEach(function (p) {
        var pv = sp ? pollenOf(p, sp) : null;
        var col = C.Color.fromCssColorString(sp ? pollenColour(pv) : aqiColour(p.us_aqi));
        var s = Math.max(-90, p.lat - dl), n = Math.min(90, p.lat + dl);
        var w = wrapLon(p.lon - dn), e = wrapLon(p.lon + dn);
        var opts = {
          name: sp ? cap1(sp) + ' pollen: ' + pollenBand(pv) +
            (pv === null ? '' : ' (' + (Math.round(pv * 10) / 10) + ' grains/m3)')
            : 'Air quality: ' + aqiBand(p.us_aqi) +
            (p.us_aqi === null || p.us_aqi === undefined ? '' : ' (US AQI ' + p.us_aqi + ')'),
          position: C.Cartesian3.fromDegrees(p.lon, p.lat, 0),
          rectangle: { coordinates: C.Rectangle.fromDegrees(w, s, e, n),
            material: col.withAlpha(0.33) },
          properties: { type: sp ? 'pollen' : 'air quality', detail_rows: airRows(p, data) }
        };
        if (C.ClassificationType) opts.rectangle.classificationType = C.ClassificationType.BOTH;
        if (sp) {
          if (labels && pv !== null) {
            opts.label = { text: String(Math.round(pv)), font: 'bold 13px sans-serif',
              fillColor: pollenIndex(pv) <= 2 ? C.Color.BLACK : C.Color.WHITE,
              showBackground: true, backgroundColor: col.withAlpha(0.85),
              disableDepthTestDistance: Number.POSITIVE_INFINITY };
          }
        } else if (labels && p.us_aqi !== null && p.us_aqi !== undefined) {
          // A chip in the band colour; dark text on the three light bands.
          opts.label = { text: String(p.us_aqi), font: 'bold 13px sans-serif',
            fillColor: aqiIndex(p.us_aqi) <= 2 ? C.Color.BLACK : C.Color.WHITE,
            showBackground: true, backgroundColor: col.withAlpha(0.85),
            disableDepthTestDistance: Number.POSITIVE_INFINITY };
        }
        m.airSource.entities.add(opts);
        m.airPoints.push(p);
      });
      if (viewer.scene && viewer.scene.requestRender) viewer.scene.requestRender();
    }

    function pollenSummary(data, sp) {
      var vals = (data.points || []).map(function (p) { return pollenOf(p, sp); })
        .filter(function (v) { return v !== null; });
      if (!vals.length) {
        return 'No ' + sp + ' pollen values for this view: the CAMS pollen forecast covers Europe only.';
      }
      var worst = Math.max.apply(null, vals), mid = median(vals);
      return 'In view: ' + sp + ' pollen median ' + (Math.round(mid * 10) / 10) + ' grains/m3 (' +
        pollenBand(mid) + '), worst ' + (Math.round(worst * 10) / 10) + ' (' + pollenBand(worst) +
        '). CAMS model hour ' + hourOf(data.time) + '; ' + POLLEN_NOTE + '.';
    }

    function summary(data) {
      if (m.airMetric !== 'aqi') return pollenSummary(data, m.airMetric);
      var vals = (data.points || []).map(function (p) { return p.us_aqi; })
        .filter(function (v) { return typeof v === 'number'; });
      if (!vals.length) return 'No air-quality values for this view.';
      var worst = Math.max.apply(null, vals), mid = median(vals);
      return 'In view: median US AQI ' + mid + ' (' + aqiBand(mid) + '), worst ' + worst + ' (' +
        aqiBand(worst) + '). CAMS model hour ' + hourOf(data.time) +
        '; a model estimate, not station readings.';
    }

    function loadAir(force) {
      if (!m.on.air) return Promise.resolve();
      if (ctx.isStatic) {
        m.airNote = 'Air quality needs the app\'s server; the static demo has none.';
        airStatus();
        return Promise.resolve();
      }
      var box = viewBox(viewer);
      if (!box) return Promise.resolve();
      var q = boxQuery(box);
      if (!force && q === m.airKey && clockFn() - m.airAt < timing.aqMs) return Promise.resolve();
      var seq = ++m.airSeq;
      m.airNote = 'Loading air quality for the view...';
      airStatus();
      return fetch(api + '/api/airquality?' + q).then(function (r) {
        if (!r.ok) {
          return r.json().catch(function () { return {}; }).then(function (b) {
            throw new Error(b && b.detail ? String(b.detail) : 'the server answered HTTP ' + r.status);
          });
        }
        return r.json();
      }).then(function (data) {
        if (seq !== m.airSeq || !m.on.air) return;
        if (data && data.error) {
          m.airNote = String(data.error);
          clearAir();
        } else if (!data || !Array.isArray(data.points) || !Array.isArray(data.cell_deg)) {
          m.airNote = 'Air quality did not load (the answer was not understood).';
          clearAir();
        } else {
          m.airKey = q;
          m.airAt = clockFn();
          drawAir(data);
          m.airNote = summary(data);
        }
        airStatus();
      }).catch(function (err) {
        if (seq !== m.airSeq || !m.on.air) return;
        m.airNote = 'Air quality did not load (' + (err && err.message ? err.message
          : 'no connection to this app\'s server') + ').';
        airStatus();
      });
    }

    function setAir(on) {
      m.on.air = !!on;
      if (m.boxes.air) m.boxes.air.checked = m.on.air;
      if (m.on.air) {
        if (!m.airSource) {
          m.airSource = new C.CustomDataSource('Air quality');
          viewer.dataSources.add(m.airSource);
        }
        m.airSource.show = true;
        loadAir(true);
        if (!m.timers.air) m.timers.air = global.setInterval(function () { loadAir(true); }, timing.aqMs);
      } else {
        m.airSeq++;
        clearAir();
        m.airKey = null;
        m.airData = null;
        if (m.airSource) m.airSource.show = false;
        if (m.timers.air) { global.clearInterval(m.timers.air); m.timers.air = null; }
      }
      airStatus();
    }

    // ----------------------------------------------------------- GPS traces

    function gpsStatus() {
      if (!m.on.gps) { setStatus('gps', 'Off. OpenStreetMap public GPS traces: where people really go.'); return; }
      setStatus('gps', GPS_KEY + '.' + hiddenNote('gps'));
    }

    function setGps(on) {
      m.on.gps = !!on;
      if (m.boxes.gps) m.boxes.gps.checked = m.on.gps;
      var coll = imagery();
      if (m.on.gps && !m.gpsLayer && coll) {
        var p = new C.UrlTemplateImageryProvider({ url: GPS_URL, maximumLevel: 20,
          credit: new C.Credit(GPS_CREDIT) });
        m.gpsLayer = new C.ImageryLayer(p);
        m.gpsLayer.alpha = 0.85;
        coll.add(m.gpsLayer);
      } else if (!m.on.gps && m.gpsLayer && coll) {
        try { coll.remove(m.gpsLayer, true); } catch (e) { /* gone */ }
        m.gpsLayer = null;
      }
      gpsStatus();
    }

    // ----------------------------------------------------------- traffic counts

    function countsStatus() {
      if (!m.on.counts) {
        setStatus('counts', 'Off. Official vehicles-a-day counts, with their year, where a state publishes them.');
        return;
      }
      setStatus('counts', m.countsNote);
    }

    function clearCounts() {
      if (m.countsSource) m.countsSource.entities.removeAll();
      m.countsShown = 0;
    }

    function countRows(c, src) {
      var rows = [
        ['VEHICLES A DAY', formatCount(c.aadt) + ' (annual average daily traffic)'],
        ['YEAR', c.year ? String(c.year) + (c.year_basis === 'dataset'
          ? ' (the year of the whole published dataset)' : ' (the year of this count)')
          : 'not published'],
        ['ROAD', c.road || 'not named'],
        ['PLACE', c.place || 'not named']
      ];
      (c.extra || []).forEach(function (x) { rows.push([String(x[0]), String(x[1])]); });
      rows.push(['MEANING', 'Vehicles past this point on an average day of the count year; ' +
        'a yearly figure, not live traffic']);
      rows.push(['SOURCE', src ? src.credit : c.agency]);
      if (src && src.licence) rows.push(['LICENCE', src.licence]);
      if (src && src.page) rows.push(['DATASET', src.page]);
      rows.push(['AT', c.lat.toFixed(5) + ', ' + c.lon.toFixed(5)]);
      return rows;
    }

    function drawCounts(data) {
      clearCounts();
      if (!m.countsSource) return;
      var bySrc = {};
      (data.sources || []).forEach(function (s) { bySrc[s.agency] = s; });
      var list = data.counts || [];
      var labels = list.length <= 150;
      list.forEach(function (c) {
        if (typeof c.lat !== 'number' || typeof c.lon !== 'number') return;
        var col = C.Color.fromCssColorString(countColour(c.aadt));
        var opts = {
          name: 'Traffic count: ' + formatCount(c.aadt) + ' vehicles a day' +
            (c.year ? ' (' + c.year + ')' : '') + (c.road ? ', ' + c.road : ''),
          position: C.Cartesian3.fromDegrees(c.lon, c.lat, 0),
          point: { pixelSize: 9, color: col, outlineColor: C.Color.BLACK, outlineWidth: 1,
            disableDepthTestDistance: Number.POSITIVE_INFINITY },
          properties: { type: 'traffic count', detail_rows: countRows(c, bySrc[c.agency]) }
        };
        if (C.HeightReference) opts.point.heightReference = C.HeightReference.CLAMP_TO_GROUND;
        if (labels) {
          opts.label = { text: shortCount(c.aadt) + (c.year ? ' (' + c.year + ')' : ''),
            font: '11px sans-serif', fillColor: C.Color.WHITE, showBackground: true,
            backgroundColor: C.Color.BLACK.withAlpha(0.6), pixelOffset: new C.Cartesian2(0, -14),
            disableDepthTestDistance: Number.POSITIVE_INFINITY };
          if (C.DistanceDisplayCondition) {
            opts.label.distanceDisplayCondition = new C.DistanceDisplayCondition(0, 25000);
          }
        }
        m.countsSource.entities.add(opts);
        m.countsShown += 1;
      });
      if (viewer.scene && viewer.scene.requestRender) viewer.scene.requestRender();
    }

    function countsSummary(data) {
      var list = data.counts || [];
      var notes = (data.notes || []).join(' ');
      if (data.error) return String(data.error) + '. ' + notes;
      if (!list.length) return 'No published counts in this view.' + (notes ? ' ' + notes : '');
      var years = list.map(function (c) { return c.year; }).filter(function (y) { return !!y; });
      var lo = years.length ? Math.min.apply(null, years) : null;
      var hi = years.length ? Math.max.apply(null, years) : null;
      var who = (data.sources || []).filter(function (s) { return s.count > 0; })
        .map(function (s) { return s.credit; }).join('; ');
      return list.length + ' counts in view' + (hi ? (lo === hi ? ', year ' + hi : ', years ' + lo + ' to ' + hi) : '') +
        '. Vehicles a day, yearly averages, not live. ' + who + '.' + (notes ? ' ' + notes : '');
    }

    var countsTold = '';
    function tellCounts(text) {
      var shell = global.SDAEarthUI;
      if (text === countsTold || !shell || typeof shell.snack !== 'function') return;
      countsTold = text;
      shell.snack(text, 9000);
    }

    function loadCounts(force) {
      if (!m.on.counts) return Promise.resolve();
      if (ctx.isStatic) {
        m.countsNote = 'Traffic counts need the app\'s server; the static demo has none.';
        countsStatus();
        return Promise.resolve();
      }
      var box = viewBox(viewer);
      if (!box) return Promise.resolve();
      var wide = box.north - box.south > COUNT_SPAN_DEG ||
        ((box.east - box.west + 360) % 360) > COUNT_SPAN_DEG;
      // A tilted view reaches the horizon, so its box is wide from any height: close to
      // the ground the counts are those around the middle of the picture.
      if (wide) {
        var near = nearBox(viewer);
        if (near) { box = near; wide = false; }
      }
      if (wide) {
        m.countsSeq++;
        clearCounts();
        m.countsKey = null;
        m.countsNote = 'Zoom in to see traffic counts (the view is wider than 1 degree).';
        countsStatus();
        if (force) { countsTold = ''; tellCounts(m.countsNote); }
        return Promise.resolve();
      }
      var q = boxQuery(box);
      if (!force && q === m.countsKey) return Promise.resolve();
      var seq = ++m.countsSeq;
      m.countsNote = 'Loading traffic counts for the view...';
      countsStatus();
      return fetch(api + '/api/traffic-counts?' + q).then(function (r) {
        if (!r.ok) {
          return r.json().catch(function () { return {}; }).then(function (b) {
            throw new Error(b && b.detail ? String(b.detail) : 'the server answered HTTP ' + r.status);
          });
        }
        return r.json();
      }).then(function (data) {
        if (seq !== m.countsSeq || !m.on.counts) return;
        if (!data || !Array.isArray(data.counts)) {
          m.countsNote = 'Traffic counts did not load (the answer was not understood).';
          clearCounts();
        } else {
          m.countsKey = q;
          drawCounts(data);
          m.countsNote = countsSummary(data);
          // Said over the globe too: an empty map looks like a broken switch.
          if (!data.counts.length) tellCounts(m.countsNote);
        }
        countsStatus();
      }).catch(function (err) {
        if (seq !== m.countsSeq || !m.on.counts) return;
        m.countsNote = 'Traffic counts did not load (' + (err && err.message ? err.message
          : 'no connection to this app\'s server') + ').';
        countsStatus();
      });
    }

    function setCounts(on) {
      m.on.counts = !!on;
      if (m.boxes.counts) m.boxes.counts.checked = m.on.counts;
      if (m.on.counts) {
        if (!m.countsSource) {
          m.countsSource = new C.CustomDataSource('Traffic counts');
          viewer.dataSources.add(m.countsSource);
        }
        m.countsSource.show = true;
        loadCounts(true);
      } else {
        m.countsSeq++;
        clearCounts();
        m.countsKey = null;
        if (m.countsSource) m.countsSource.show = false;
      }
      countsStatus();
    }

    function fillLegend() {
      var legend = m.legendEl;
      if (!legend) return;
      legend.textContent = '';
      if (m.airMetric === 'aqi') {
        AQI_COLOURS.forEach(function (c, i) {
          var chip = el(doc, 'span', 'sdamo-chip',
            (i === 0 ? '0' : String(AQI_TOPS[i - 1] + 1)) + (i < AQI_TOPS.length ? '-' + AQI_TOPS[i] : '+'));
          chip.style.background = c;
          if (i >= 4) chip.style.color = '#fff';
          chip.title = AQI_NAMES[i];
          legend.appendChild(chip);
        });
        return;
      }
      POLLEN_COLOURS.forEach(function (c, i) {
        var lo = i === 0 ? 0 : POLLEN_LOWS[i - 1];
        var chip = el(doc, 'span', 'sdamo-chip', i < POLLEN_LOWS.length
          ? (i === 0 ? '<1' : lo + '-' + (POLLEN_LOWS[i] - 1)) : lo + '+');
        chip.style.background = c;
        if (i >= 4) chip.style.color = '#fff';
        chip.title = POLLEN_NAMES[i] + ' (grains/m3)';
        legend.appendChild(chip);
      });
    }

    // AQI or one pollen species; redraws the cells already loaded, no new request.
    function setAirMetric(metric) {
      m.airMetric = POLLEN_SPECIES.indexOf(metric) >= 0 ? metric : 'aqi';
      if (m.metricSel && m.metricSel.value !== m.airMetric) m.metricSel.value = m.airMetric;
      fillLegend();
      if (m.on.air && m.airData) {
        drawAir(m.airData);
        m.airNote = summary(m.airData);
      }
      airStatus();
    }

    function onMoveEnd() {
      if (m.timers.move) global.clearTimeout(m.timers.move);
      m.timers.move = global.setTimeout(function () {
        m.timers.move = null;
        loadAir(false);
        loadCounts(false);
        gpsStatus();
        transitStatus();
        trafficStatus();
      }, timing.settleMs);
    }

    // ----------------------------------------------------------- clicks on tiles

    // What a click on bare ground means while a tile overlay is on.
    function describeAt(lon, lat) {
      var rows = [];
      var names = [];
      if (m.on.transit && m.transitLayer) {
        names.push('Transit lines');
        rows.push(['TRANSIT KEY', ORM_KEY]);
        rows.push(['TRANSIT SOURCE', 'OpenRailwayMap tiles, OpenStreetMap data']);
      }
      if (m.on.traffic && m.trafficLayers.length) {
        names.push('Live traffic');
        rows.push(['TRAFFIC KEY', TRAFFIC_KEY]);
        rows.push(['TRAFFIC TILES', 'TomTom, ' + utcClock(m.trafficSlot) + ', every ' +
          Math.round(timing.trafficMs / 60000) + ' min']);
      }
      if (m.on.gps && m.gpsLayer) {
        names.push('GPS traces');
        rows.push(['GPS TRACES KEY', GPS_KEY]);
        rows.push(['GPS TRACES SOURCE', 'OpenStreetMap public GPS traces tiles (gps-tile.openstreetmap.org)']);
      }
      if (!names.length) return null;
      rows.push(['AT', lat.toFixed(4) + ', ' + lon.toFixed(4)]);
      rows.push(['NOTE', 'A map overlay drawn as tiles; zoom in to read the lines under the click']);
      return { name: names.join(' and ') + ' overlay', type: 'map overlay', rows: rows };
    }

    function wireClicks() {
      if (!C.ScreenSpaceEventHandler || !viewer.scene || !viewer.scene.canvas) return;
      var handler = new C.ScreenSpaceEventHandler(viewer.scene.canvas);
      handler.setInputAction(function (click) {
        if (!(m.on.transit || m.on.traffic || m.on.gps)) return;
        if (global.SDAMapTools && global.SDAMapTools.isActive && global.SDAMapTools.isActive()) return;
        var picked = viewer.scene.pick(click.position);
        if (C.defined(picked)) return;
        var cart = viewer.camera.pickEllipsoid(click.position, viewer.scene.globe.ellipsoid);
        if (!cart) return;
        var carto = C.Cartographic.fromCartesian(cart);
        var card = describeAt(C.Math.toDegrees(carto.longitude), C.Math.toDegrees(carto.latitude));
        // After the page's own click handler, which hides the card on bare ground.
        if (card) global.setTimeout(function () { ctx.showInfoCard(card); }, 0);
      }, C.ScreenSpaceEventType.LEFT_CLICK);
      m.handler = handler;
    }

    // ----------------------------------------------------------- panel

    function addToggle(body, name, label, onChange) {
      var row = el(doc, 'div', 'sdamo-row');
      var lab = el(doc, 'label', '');
      var box = el(doc, 'input', '');
      box.type = 'checkbox';
      box.addEventListener('change', function () { onChange(!!box.checked); });
      lab.appendChild(box);
      lab.appendChild(doc.createTextNode(label));
      row.appendChild(lab);
      body.appendChild(row);
      m.boxes[name] = box;
      var st = el(doc, 'div', 'sdamo-status', '');
      m.statusEls[name] = st;
      return st;
    }

    function buildPanel() {
      var root = el(doc, 'div', 'panel sdamapsoverlays');
      var h = el(doc, 'h3', '', PANEL_TITLE);
      root.appendChild(h);
      var body = el(doc, 'div', 'panel-body');
      root.appendChild(body);
      body.appendChild(addToggle(body, 'traffic', 'Live traffic (TomTom)', setTraffic));
      body.appendChild(addToggle(body, 'transit', 'Transit lines (OpenRailwayMap)', setTransit));
      body.appendChild(addToggle(body, 'air', 'Air quality (US AQI) and pollen', setAir));
      var metricRow = el(doc, 'div', 'sdamo-row sdamo-metric');
      metricRow.appendChild(el(doc, 'span', '', 'Colour by'));
      var sel = el(doc, 'select', 'sdamo-metric-select');
      [['aqi', 'US AQI']].concat(POLLEN_SPECIES.map(function (sp) {
        return [sp, cap1(sp) + ' pollen (Europe)'];
      })).forEach(function (o) {
        var opt = el(doc, 'option', '', o[1]);
        opt.value = o[0];
        sel.appendChild(opt);
      });
      sel.addEventListener('change', function () { setAirMetric(sel.value); });
      metricRow.appendChild(sel);
      body.appendChild(metricRow);
      m.metricSel = sel;
      var legend = el(doc, 'div', 'sdamo-legend');
      m.legendEl = legend;
      fillLegend();
      body.appendChild(legend);
      body.appendChild(el(doc, 'div', 'sdamo-credit',
        'Traffic: TomTom. Transit: OpenRailwayMap, OpenStreetMap contributors. Air: ' + AQ_SOURCE + '.'));
      body.appendChild(el(doc, 'div', 'sdamo-group', 'Movement'));
      body.appendChild(addToggle(body, 'gps', 'Public GPS traces (OpenStreetMap)', setGps));
      body.appendChild(addToggle(body, 'counts', 'Traffic counts with year (state DOTs)', setCounts));
      var countLegend = el(doc, 'div', 'sdamo-legend');
      COUNT_COLOURS.forEach(function (c, i) {
        var lo = i === 0 ? 0 : COUNT_TOPS[i - 1];
        var chip = el(doc, 'span', 'sdamo-cchip', i < COUNT_TOPS.length
          ? shortCount(lo || 0) + '-' + shortCount(COUNT_TOPS[i]) : shortCount(lo) + '+');
        chip.style.background = c;
        chip.title = 'Vehicles a day';
        countLegend.appendChild(chip);
      });
      body.appendChild(countLegend);
      body.appendChild(el(doc, 'div', 'sdamo-status',
        'Live congestion: the Live traffic (TomTom) box above. Signal level of service is not ' +
        'shown: no free source publishes it.'));
      body.appendChild(el(doc, 'div', 'sdamo-credit sdamo-movement-credit',
        GPS_CREDIT + '. ' + COUNTS_CREDIT + '.'));
      return root;
    }

    if (doc && !doc.getElementById(STYLE_ID)) {
      var st = doc.createElement('style');
      st.id = STYLE_ID;
      st.textContent = CSS;
      (doc.head || doc.body).appendChild(st);
    }
    m.root = buildPanel();
    transitStatus();
    trafficStatus();
    airStatus();
    gpsStatus();
    countsStatus();
    if (viewer.camera && viewer.camera.moveEnd && viewer.camera.moveEnd.addEventListener) {
      viewer.camera.moveEnd.addEventListener(onMoveEnd);
    }
    wireClicks();

    m.setLayer = function (name, on) {
      if (name === 'traffic') setTraffic(on);
      else if (name === 'transit') setTransit(on);
      else if (name === 'air') setAir(on);
      else if (name === 'gps') setGps(on);
      else if (name === 'counts') setCounts(on);
    };
    m.loadAir = loadAir;
    m.setAirMetric = setAirMetric;
    m.loadCounts = loadCounts;
    m.describeAt = describeAt;
    m.tick = function () { addTrafficLayer(); transitStatus(); trafficStatus(); gpsStatus(); };
    m.state = function () {
      return { on: { traffic: m.on.traffic, transit: m.on.transit, air: m.on.air, gps: m.on.gps,
        counts: m.on.counts },
        trafficLive: m.trafficLive, trafficLayers: m.trafficLayers.length,
        trafficSlot: m.trafficSlot, transit: !!m.transitLayer, airPoints: m.airPoints.length,
        airKey: m.airKey, airMetric: m.airMetric, simTurnedOn: m.simTurnedOn, gps: !!m.gpsLayer, gpsOn: m.on.gps,
        countsOn: m.on.counts, counts: m.countsShown, countsKey: m.countsKey };
    };
    intel('Traffic, transit and air overlays ready');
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

  global.SDAMapsOverlays = {
    init: init,
    // On: transit lines and air quality (both keyless); off: every overlay, Movement too.
    setEnabled: function (on) {
      if (!current) return;
      if (on) { current.setLayer('transit', true); current.setLayer('air', true); }
      else {
        ['traffic', 'transit', 'air', 'gps', 'counts'].forEach(function (n) { current.setLayer(n, false); });
      }
    },
    setLayer: function (name, on) { if (current) current.setLayer(name, on); },
    loadAir: function (force) { return current ? current.loadAir(force) : Promise.resolve(); },
    setAirMetric: function (metric) { if (current) current.setAirMetric(metric); },
    loadCounts: function (force) { return current ? current.loadCounts(force) : Promise.resolve(); },
    describeAt: function (lon, lat) { return current ? current.describeAt(lon, lat) : null; },
    state: function () { return current ? current.state() : null; },
    _tick: function () { if (current) current.tick(); },
    _setClock: function (fn) { clockFn = typeof fn === 'function' ? fn : function () { return Date.now(); }; },
    _setTiming: function (t) {
      Object.keys(t || {}).forEach(function (k) { if (k in timing && t[k] >= 0) timing[k] = t[k]; });
    },
    aqiColour: aqiColour,
    aqiBand: aqiBand,
    pollenColour: pollenColour,
    pollenBand: pollenBand,
    POLLEN_SPECIES: POLLEN_SPECIES,
    POLLEN_COLOURS: POLLEN_COLOURS,
    boxQuery: boxQuery,
    wrapLon: wrapLon,
    AQI_COLOURS: AQI_COLOURS,
    ORM_URL: ORM_URL,
    countColour: countColour,
    formatCount: formatCount,
    shortCount: shortCount,
    COUNT_COLOURS: COUNT_COLOURS,
    GPS_URL: GPS_URL,
    GPS_CREDIT: GPS_CREDIT
  };
})(typeof window !== 'undefined' ? window : this);
