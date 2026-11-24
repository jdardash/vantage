// Airport board on the WorldView globe: arrivals and departures, the runway in use,
// landings and departures over the last 24 hours, movements per hour, METAR and TAF,
// for any airport, built from live positions. Nothing on it comes from an airline
// schedule, so every time is an estimate and the board says so at the top.
//
// Data: /api/airports/<icao>/board (sda/airportboard.py). Positions are the OpenSky
// states the Aircraft layer already holds plus adsb.lol (ODbL); routes are the VRS
// standing data per callsign (CC0); runways OurAirports (public domain); weather
// aviationweather.gov (public domain). The server spaces every upstream request.
//
// Opening a board: the panel's code box, the "Airport board" button this module adds
// to an airport's infrastructure card (infra.js calls attach), and the board buttons
// it adds under an aircraft's route (aviation.js calls attachRoute).
//
// Click contract: the airport, the 5 km ground zone, the runway in use and every
// inbound aircraft carry name, properties.type and detail_rows, and an sdaPick. The
// estimates are drawn as estimates: inbound aircraft are hollow rings joined to the
// airport by dashed lines, and the ground zone is dashed. No text is set as HTML.

(function (global) {
  'use strict';

  var PANEL_TITLE = 'Airport board';
  var HEADLINE = 'Estimated from live positions; no airline schedules';
  var REFRESH_MS = 60000;
  var GROUND_RADIUS_M = 5000;
  var MAX_SHOWN = 25;
  var BOARD_ID = 'apb-board';
  var COLOURS = { inbound: '#ffb300', zone: '#ffd54f', runway: '#00e5ff', airport: '#ffffff' };
  var STATIC_NOTE = 'The airport board needs the live server; the static demo has no backend.';
  var CREDIT = 'Positions: OpenSky Network, adsb.lol (ODbL). Routes: VRS standing data (CC0). ' +
    'Airports and runways: OurAirports. Weather: NOAA Aviation Weather Center.';

  function isNum(v) { return typeof v === 'number' && isFinite(v); }
  function isStr(v) { return typeof v === 'string' && v.length > 0; }

  function normCode(code) {
    var c = String(code == null ? '' : code).trim().toUpperCase();
    return /^[A-Z0-9]{3,4}$/.test(c) ? c : null;
  }

  function pad2(n) { return (n < 10 ? '0' : '') + n; }

  // "14:05Z" from an ISO time, '' when there is none.
  function hhmm(iso) {
    if (!isStr(iso)) return '';
    var d = new Date(iso);
    if (isNaN(d.getTime())) return '';
    return pad2(d.getUTCHours()) + ':' + pad2(d.getUTCMinutes()) + 'Z';
  }

  function withCommas(n) {
    return String(Math.round(n)).replace(/\B(?=(\d{3})+(?!\d))/g, ',');
  }

  function flightName(r) {
    return isStr(r.callsign) ? r.callsign : (isStr(r.hex) ? r.hex.toUpperCase() : 'unknown');
  }

  function placeName(a) {
    if (!a || !isStr(a.icao)) return '';
    var city = isStr(a.location) ? a.location : (isStr(a.name) ? a.name : '');
    return a.icao + (city ? ' ' + city : '');
  }

  // "est. 14:05Z (in 12 min)", or "est. due 14:05Z" once the estimate has passed.
  function etaText(r) {
    if (!r || !isStr(r.eta)) return 'est. unknown';
    var mins = isNum(r.minutes) ? r.minutes : null;
    if (mins !== null && mins <= 0) return 'est. due ' + hhmm(r.eta);
    return 'est. ' + hhmm(r.eta) + (mins !== null ? ' (in ' + mins + ' min)' : '');
  }

  function altText(ft, onGround) {
    if (!isNum(ft)) return onGround === false ? 'not reported' : 'ground';
    return ft < 100 ? 'under 100 ft' : withCommas(ft) + ' ft';
  }

  // The board's plain model: every string the overlay shows, built without the DOM.
  function boardModel(d) {
    if (!d || !d.airport) return null;
    var ap = d.airport;
    var title = (ap.icao || '') + (isStr(ap.iata) ? ' / ' + ap.iata : '') + '  ' + (ap.name || '');
    var sub = [ap.municipality, ap.country, ap.type,
      isNum(ap.elevation_ft) ? 'elevation ' + withCommas(ap.elevation_ft) + ' ft' : '']
      .filter(isStr).join(', ');
    var inbound = (d.inbound || []).slice(0, MAX_SHOWN).map(function (r) {
      return {
        hex: r.hex, lat: r.lat, lon: r.lon, callsign: r.callsign || '',
        cells: [etaText(r), flightName(r),
          r.basis === 'track' ? 'no route (inferred from track)' : placeName(r.origin),
          r.type || '', isNum(r.distance_nm) ? r.distance_nm.toFixed(0) + ' nm' : '',
          altText(r.alt_ft, !!r.on_ground)],
        basis: r.basis
      };
    });
    var outbound = (d.outbound || []).slice(0, MAX_SHOWN).map(function (r) {
      return {
        hex: r.hex, lat: r.lat, lon: r.lon, callsign: r.callsign || '',
        cells: [flightName(r), placeName(r.destination), r.type || '', r.status || '']
      };
    });
    var last = d.last_24h || {};
    function moveCells(m) { return [hhmm(m.time), flightName(m), m.type || '']; }
    var rwy = d.runway_in_use || {};
    var hourly = (d.movements_per_hour || []).map(function (h) {
      return { hour: hhmm(h.hour).slice(0, 2), landings: h.landings || 0,
        departures: h.departures || 0 };
    });
    var wx = d.weather || {};
    var metar = wx.metar || null;
    var notes = [];
    if (d.positions && isStr(d.positions.note)) notes.push(d.positions.note);
    if (isStr(d.coverage)) notes.push(d.coverage);
    if (isStr(d.withheld_note)) notes.push(d.withheld_note + '.');
    if (d.routes && isStr(d.routes.note)) notes.push(d.routes.note);
    if (isStr(d.runway_note)) notes.push(d.runway_note);
    return {
      icao: ap.icao, lat: ap.lat, lon: ap.lon, title: title, subtitle: sub,
      headline: isStr(d.headline) ? d.headline : HEADLINE,
      inbound: inbound, inboundTotal: d.inbound_total || inbound.length,
      outbound: outbound, outboundTotal: d.outbound_total || outbound.length,
      onGround: d.on_ground || 0,
      landings: (last.landings || []).slice(0, 10).map(moveCells),
      departures: (last.departures || []).slice(0, 10).map(moveCells),
      landingCount: last.landing_count || 0, departureCount: last.departure_count || 0,
      runway: isStr(rwy.sentence) ? rwy.sentence : 'Runway in use not known yet.',
      runwayEnds: Array.isArray(rwy.ends) ? rwy.ends : [],
      hourly: hourly,
      metarLine: metar ? (metar.category ? metar.category + '  ' : '') + (metar.raw || '') : '',
      metarNote: metar && isStr(metar.note) ? metar.note : (wx.metar_note || ''),
      tafLine: wx.taf && isStr(wx.taf.raw) ? wx.taf.raw :
        (wx.taf && isStr(wx.taf.note) ? wx.taf.note : ''),
      notes: notes,
      method: d.method || '',
      sources: (d.sources || []).filter(isStr).join('; '),
      generated: hhmm(d.generated_at)
    };
  }

  // Bar heights (0..1) for the movements-per-hour strip.
  function hourBars(hourly) {
    var max = 0;
    hourly.forEach(function (h) { max = Math.max(max, h.landings + h.departures); });
    return hourly.map(function (h) {
      var n = h.landings + h.departures;
      return { hour: h.hour, n: n, frac: max ? n / max : 0,
        title: h.hour + ':00Z  ' + h.landings + ' landings, ' + h.departures + ' departures' };
    });
  }

  // Points of a circle of radius r metres around (lat, lon), as degree pairs.
  function circle(lat, lon, r, n) {
    var pts = [];
    var dlat = r / 111320;
    var dlon = dlat / Math.max(0.05, Math.cos(lat * Math.PI / 180));
    for (var i = 0; i <= n; i++) {
      var a = 2 * Math.PI * i / n;
      pts.push([lon + dlon * Math.sin(a), lat + dlat * Math.cos(a)]);
    }
    return pts;
  }

  var current = null;

  function createModule(ctx) {
    var C = global.Cesium;
    var doc = global.document;
    var viewer = ctx.viewer;
    var scene = viewer.scene;
    var base = typeof ctx.api === 'string' ? ctx.api : '';
    var m = { code: null, data: null, model: null, timer: null, seq: 0, destroyed: false };
    var ui = {};
    var ds = new C.CustomDataSource('sda-airportboard');
    viewer.dataSources.add(ds);

    function el(tag, cls, text) {
      var e = doc.createElement(tag);
      if (cls) e.className = cls;
      if (text != null) e.textContent = text;
      return e;
    }

    function intel(text) {
      if (typeof ctx.addIntelItem === 'function') {
        try { ctx.addIntelItem(text); } catch (err) { /* optional */ }
      }
    }

    function render() { if (typeof scene.requestRender === 'function') scene.requestRender(); }

    function setNote(text, isError) {
      if (!ui.note) return;
      ui.note.textContent = text || '';
      ui.note.style.color = isError ? '#ff8a80' : '';
    }

    function getJson(path) {
      return global.fetch(base + path).then(function (r) {
        if (!r.ok) {
          return r.json().then(function (b) {
            throw new Error((b && typeof b.detail === 'string') ? b.detail : 'HTTP ' + r.status);
          }, function () { throw new Error('HTTP ' + r.status); });
        }
        return r.json();
      });
    }

    function flyTo(lat, lon, height) {
      if (!isNum(lat) || !isNum(lon) || !viewer.camera) return;
      viewer.camera.flyTo({ destination: C.Cartesian3.fromDegrees(lon, lat, height || 60000),
        duration: 1.5 });
    }

    // Fly so the airport sits left of centre, clear of the board on the right: the
    // camera looks straight down, Cesium's 60 deg field of view spans the width, so
    // the view is 2 h tan(30 deg) wide and a third of a half-width east does it.
    function flyBeside(lat, lon, height) {
      if (!isNum(lat) || !isNum(lon)) return;
      var shiftKm = 0.45 * height / 1000 * Math.tan(Math.PI / 6);
      var dlon = shiftKm / (111.32 * Math.max(0.05, Math.cos(lat * Math.PI / 180)));
      flyTo(lat, lon + dlon, height);
    }

    function showCard(name, type, rows) {
      if (typeof ctx.showInfoCard === 'function') {
        ctx.showInfoCard({ name: name, type: type, rows: rows });
      }
    }

    function pickable(spec, name, type, rows) {
      spec.name = name;
      spec.properties = { type: type, detail_rows: rows };
      var ent = ds.entities.add(spec);
      ent.sdaPick = function () { showCard(name, type, rows); };
      return ent;
    }

    function openAircraft(r) {
      var av = global.SDAAviation;
      if (av && typeof av.openCard === 'function' && /^[0-9a-f]{6}$/.test(r.hex || '')) {
        av.openCard(r.hex, { callsign: r.callsign, lat: r.lat, lon: r.lon });
      }
      flyTo(r.lat, r.lon, 40000);
    }

    // -------- globe

    function draw(d, model) {
      ds.entities.removeAll();
      if (!d || !model || !isNum(model.lat) || !isNum(model.lon)) { render(); return; }
      var ap = d.airport;
      var apPos = C.Cartesian3.fromDegrees(model.lon, model.lat, 0);
      pickable({
        position: apPos,
        point: { pixelSize: 9, color: C.Color.fromCssColorString(COLOURS.airport),
          outlineColor: C.Color.BLACK, outlineWidth: 2,
          disableDepthTestDistance: Number.POSITIVE_INFINITY },
        label: { text: model.icao + ' board', font: '12px monospace', pixelOffset:
          new C.Cartesian2(0, -18), fillColor: C.Color.WHITE, showBackground: true,
          disableDepthTestDistance: Number.POSITIVE_INFINITY }
      }, model.title, 'airport board', [
        ['Board', model.headline],
        ['Arrivals (estimated)', String(model.inboundTotal)],
        ['Departures (estimated)', String(model.outboundTotal)],
        ['On the ground within 5 km', String(model.onGround)],
        ['Runway in use (estimate)', model.runway],
        ['METAR', model.metarLine || model.metarNote || 'none'],
        ['Source', ap.source || '']
      ]);
      var ring = circle(model.lat, model.lon, GROUND_RADIUS_M, 72);
      pickable({
        polyline: { positions: C.Cartesian3.fromDegreesArray([].concat.apply([], ring)),
          width: 2, clampToGround: true,
          material: new C.PolylineDashMaterialProperty({
            color: C.Color.fromCssColorString(COLOURS.zone).withAlpha(0.9), dashLength: 12 }) }
      }, model.icao + ' ground zone (5 km)', 'airport ground zone', [
        ['Meaning', 'Aircraft on the ground inside this ring count as at ' + model.icao +
          '; a change between ground and air inside it is a landing or a departure.'],
        ['Estimate', 'Inferred from positions, not reported by the airport']
      ]);
      (d.runways || []).forEach(function (r) {
        var ends = String(r.runway || '').split('/');
        var inUse = ends.some(function (e) { return model.runwayEnds.indexOf(e) >= 0; });
        if (!inUse || !Array.isArray(r.line) || r.line.length !== 2) return;
        pickable({
          polyline: { positions: C.Cartesian3.fromDegreesArray([r.line[0][0], r.line[0][1],
            r.line[1][0], r.line[1][1]]), width: 6, clampToGround: true,
            material: C.Color.fromCssColorString(COLOURS.runway).withAlpha(0.85) }
        }, model.icao + ' runway ' + r.runway + ' (in use, estimated)', 'runway in use',
        [['Runway in use', model.runway]].concat(Array.isArray(r.rows) ? r.rows : []));
      });
      (d.inbound || []).slice(0, MAX_SHOWN).forEach(function (r) {
        if (!isNum(r.lat) || !isNum(r.lon)) return;
        var h = isNum(r.alt_ft) ? r.alt_ft * 0.3048 : 0;
        var pos = C.Cartesian3.fromDegrees(r.lon, r.lat, h);
        var rows = [
          ['Bound for', model.icao + ' (estimate)'],
          ['From', r.basis === 'track' ? 'no route on file; inferred from its track' :
            placeName(r.origin)],
          ['Estimated arrival', etaText(r)],
          ['Distance', isNum(r.distance_nm) ? r.distance_nm.toFixed(1) + ' nm' : ''],
          ['Altitude', altText(r.alt_ft, !!r.on_ground)],
          ['Ground speed', isNum(r.gs_kt) ? r.gs_kt + ' kt' : ''],
          ['Position age', isNum(r.position_age_s) ? (r.position_age_s < 90 ?
            r.position_age_s + ' s' : Math.round(r.position_age_s / 60) + ' min') : ''],
          ['Method', 'Distance over ground speed' + (r.allowance_min ?
            ', plus ' + r.allowance_min + ' min for the approach' : '') +
            '. Not from an airline schedule.']
        ];
        var ent = pickable({
          position: pos,
          point: { pixelSize: 11, color: C.Color.TRANSPARENT,
            outlineColor: C.Color.fromCssColorString(COLOURS.inbound), outlineWidth: 2,
            disableDepthTestDistance: Number.POSITIVE_INFINITY },
          label: { text: flightName(r) + ' ' + etaText(r), font: '11px monospace',
            pixelOffset: new C.Cartesian2(0, -14),
            fillColor: C.Color.fromCssColorString(COLOURS.inbound),
            disableDepthTestDistance: Number.POSITIVE_INFINITY }
        }, flightName(r) + ' inbound to ' + model.icao, 'inbound aircraft (estimate)', rows);
        ent.sdaPick = function () { showCard(ent.name, 'inbound aircraft (estimate)', rows);
          openAircraft(r); };
        ds.entities.add({
          polyline: { positions: [pos, apPos], width: 1.5,
            material: new C.PolylineDashMaterialProperty({
              color: C.Color.fromCssColorString(COLOURS.inbound).withAlpha(0.7),
              dashLength: 16 }) },
          name: flightName(r) + ' to ' + model.icao + ' (estimated path)',
          properties: { type: 'inbound path (estimate)', detail_rows: rows }
        });
      });
      render();
    }

    // -------- overlay

    function table(head, rows, onRow) {
      var t = el('table', 'apb-table');
      var tr = el('tr');
      head.forEach(function (h) { tr.appendChild(el('th', null, h)); });
      t.appendChild(tr);
      rows.forEach(function (r) {
        var row = el('tr', onRow ? 'apb-click' : null);
        (r.cells || r).forEach(function (c) { row.appendChild(el('td', null, c)); });
        if (onRow) {
          row.title = 'Open the aircraft card';
          row.addEventListener('click', function () { onRow(r); });
        }
        t.appendChild(row);
      });
      return t;
    }

    function section(box, title) {
      box.appendChild(el('div', 'apb-h', title));
    }

    function renderBoard(model) {
      var box = ui.board;
      if (!box) return;
      box.replaceChildren();
      box.style.display = model ? 'block' : 'none';
      if (!model) return;
      var head = el('div', 'apb-head');
      head.appendChild(el('span', 'apb-title', model.title));
      var close = el('button', 'apb-close', 'X');
      close.title = 'Close the board';
      close.addEventListener('click', function () { closeBoard(); });
      head.appendChild(close);
      box.appendChild(head);
      if (model.subtitle) box.appendChild(el('div', 'apb-sub', model.subtitle));
      box.appendChild(el('div', 'apb-estimate', 'ESTIMATE  ' + model.headline));
      if (model.metarLine) box.appendChild(el('div', 'apb-metar', model.metarLine));
      if (model.metarNote) box.appendChild(el('div', 'apb-note', model.metarNote));
      var tools = el('div', 'apb-tools');
      var fly = el('button', 'mode-btn', 'FLY TO');
      fly.addEventListener('click', function () { flyBeside(model.lat, model.lon, 25000); });
      var again = el('button', 'mode-btn', 'REFRESH');
      again.addEventListener('click', function () { load(m.code); });
      tools.appendChild(fly);
      tools.appendChild(again);
      tools.appendChild(el('span', 'apb-note', model.generated ? 'as of ' + model.generated : ''));
      box.appendChild(tools);

      section(box, 'Arrivals, estimated (' + model.inboundTotal + ')');
      if (model.inbound.length) {
        box.appendChild(table(['Arrival', 'Flight', 'From', 'Type', 'Dist', 'Alt'],
          model.inbound, openAircraft));
      } else {
        box.appendChild(el('div', 'apb-note', 'No aircraft seen bound here right now.'));
      }
      section(box, 'Departures, estimated (' + model.outboundTotal + ' of ' + model.onGround +
        ' on the ground)');
      if (model.outbound.length) {
        box.appendChild(table(['Flight', 'To', 'Type', 'Status'], model.outbound,
          openAircraft));
      } else {
        box.appendChild(el('div', 'apb-note', 'No aircraft on the ground here with a route ' +
          'that starts here.'));
      }
      section(box, 'Runway in use (estimate)');
      box.appendChild(el('div', 'apb-line', model.runway));
      section(box, 'Last 24 h: ' + model.landingCount + ' landings, ' + model.departureCount +
        ' departures');
      if (model.landings.length || model.departures.length) {
        var two = el('div', 'apb-two');
        var l = el('div');
        l.appendChild(el('div', 'apb-sub', 'Landed'));
        l.appendChild(table(['Time', 'Flight', 'Type'], model.landings));
        var r = el('div');
        r.appendChild(el('div', 'apb-sub', 'Departed'));
        r.appendChild(table(['Time', 'Flight', 'Type'], model.departures));
        two.appendChild(l);
        two.appendChild(r);
        box.appendChild(two);
      }
      section(box, 'Movements per hour (UTC)');
      var strip = el('div', 'apb-bars');
      hourBars(model.hourly).forEach(function (b) {
        var col = el('div', 'apb-bar');
        col.title = b.title;
        var fill = el('div', 'apb-fill');
        fill.style.height = Math.max(1, Math.round(b.frac * 40)) + 'px';
        if (!b.n) fill.style.opacity = '0.25';
        col.appendChild(fill);
        col.appendChild(el('div', 'apb-hour', b.hour));
        strip.appendChild(col);
      });
      box.appendChild(strip);
      if (model.tafLine) {
        section(box, 'TAF');
        box.appendChild(el('div', 'apb-metar', model.tafLine));
      }
      model.notes.forEach(function (n) { box.appendChild(el('div', 'apb-note', n)); });
      if (model.method) box.appendChild(el('div', 'apb-note', 'Method: ' + model.method));
      if (model.sources) box.appendChild(el('div', 'apb-src', 'Sources: ' + model.sources));
    }

    function stopTimer() {
      if (m.timer) global.clearInterval(m.timer);
      m.timer = null;
    }

    function closeBoard() {
      stopTimer();
      m.code = null;
      m.data = null;
      m.model = null;
      m.seq += 1;
      renderBoard(null);
      draw(null, null);
      setNote('');
    }

    function load(code) {
      var c = normCode(code);
      if (!c) { setNote('Type an airport code: 4 letters (KSFO) or 3 (SFO).', true); return Promise.resolve(null); }
      if (ctx.isStatic) { setNote(STATIC_NOTE, true); return Promise.resolve(null); }
      var seq = ++m.seq;
      var first = m.code !== c;
      m.code = c;
      setNote('Loading the board for ' + c + '...');
      return getJson('/api/airports/' + encodeURIComponent(c) + '/board').then(function (d) {
        if (m.destroyed || seq !== m.seq) return null;
        m.data = d;
        m.model = boardModel(d);
        renderBoard(m.model);
        draw(d, m.model);
        setNote(m.model ? m.model.title + ': ' + m.model.inboundTotal + ' arriving, ' +
          m.model.outboundTotal + ' departing (estimated).' : '');
        if (first && m.model) {
          flyBeside(m.model.lat, m.model.lon, 120000);
          intel('Airport board: ' + m.model.title);
        }
        return d;
      }, function (e) {
        if (m.destroyed || seq !== m.seq) return null;
        setNote('The board for ' + c + ' did not load: ' + e.message, true);
        return null;
      });
    }

    function open(code) {
      var c = normCode(code);
      stopTimer();
      var p = load(c);
      if (c && !ctx.isStatic) {
        m.timer = global.setInterval(function () { if (m.code) load(m.code); }, REFRESH_MS);
      }
      if (ui.input && c) ui.input.value = c;
      if (ui.root) ui.root.classList.remove('collapsed');
      return p;
    }

    function addStyles() {
      if (doc.getElementById('apb-style')) return;
      var s = el('style');
      s.id = 'apb-style';
      s.textContent = [
        '#' + BOARD_ID + '{position:fixed;top:70px;right:70px;width:540px;max-height:80vh;',
        'overflow-y:auto;z-index:40;background:rgba(10,12,16,0.94);color:#ffd54f;',
        'font:11px monospace;border:1px solid #444;border-radius:4px;padding:8px 10px;',
        'display:none;box-shadow:0 4px 18px rgba(0,0,0,0.6)}',
        '.apb-head{display:flex;justify-content:space-between;align-items:center}',
        '.apb-title{font-size:14px;color:#fff;font-weight:bold}',
        '.apb-close{background:none;border:1px solid #666;color:#ccc;cursor:pointer}',
        '.apb-sub{color:#b0bec5;margin:2px 0}',
        '.apb-estimate{border:1px dashed #ffb300;color:#ffb300;padding:3px 6px;margin:6px 0;',
        'letter-spacing:0.5px}',
        '.apb-metar{color:#e0f7fa;margin:3px 0;word-break:break-word}',
        '.apb-tools{display:flex;gap:6px;align-items:center;margin:4px 0}',
        '.apb-h{color:#fff;border-bottom:1px solid #333;margin:8px 0 3px;font-weight:bold}',
        '.apb-table{width:100%;border-collapse:collapse}',
        '.apb-table th{color:#90a4ae;text-align:left;font-weight:normal;padding:1px 4px}',
        '.apb-table td{padding:1px 4px;border-top:1px solid #222;font-style:italic}',
        '.apb-click{cursor:pointer}.apb-click:hover{background:rgba(255,213,79,0.12)}',
        '.apb-two{display:flex;gap:10px}.apb-two>div{flex:1}',
        '.apb-bars{display:flex;align-items:flex-end;gap:2px;height:56px}',
        '.apb-bar{flex:1;display:flex;flex-direction:column;justify-content:flex-end;',
        'align-items:center}',
        '.apb-fill{width:100%;background:transparent;border:1px dashed #ffb300}',
        '.apb-hour{font-size:8px;color:#78909c}',
        '.apb-line{color:#e0f7fa}',
        '.apb-note{color:#90a4ae;font-size:10px;margin-top:3px}',
        '.apb-src{color:#78909c;font-size:9px;margin-top:6px}'
      ].join('');
      (doc.head || doc.body).appendChild(s);
    }

    function buildPanel() {
      if (!ctx.mount || typeof ctx.mount.appendChild !== 'function') return;
      addStyles();
      var root = el('div', 'panel collapsed');
      root.appendChild(el('h3', null, PANEL_TITLE));
      var body = el('div', 'panel-body');
      var row = el('div', 'apb-row');
      row.style.display = 'flex';
      row.style.gap = '6px';
      row.style.marginTop = '4px';
      var input = el('input');
      input.type = 'text';
      input.placeholder = 'ICAO or IATA, e.g. KSFO';
      input.setAttribute('aria-label', 'Airport code');
      input.style.width = '120px';
      input.disabled = !!ctx.isStatic;
      var go = el('button', 'mode-btn', 'OPEN');
      go.disabled = !!ctx.isStatic;
      go.addEventListener('click', function () { open(input.value); });
      input.addEventListener('keydown', function (e) { if (e.key === 'Enter') open(input.value); });
      row.appendChild(input);
      row.appendChild(go);
      body.appendChild(row);
      var note = el('div', 'apb-note');
      note.style.fontSize = '10px';
      body.appendChild(note);
      body.appendChild(el('div', 'apb-note', 'Arrivals, departures, runway in use and ' +
        'movements, estimated from live positions; no airline schedules.'));
      if (ctx.isStatic) body.appendChild(el('div', 'apb-note', STATIC_NOTE));
      var credit = el('div', 'apb-src', CREDIT);
      body.appendChild(credit);
      root.appendChild(body);
      ctx.mount.appendChild(root);
      var board = el('div');
      board.id = BOARD_ID;
      board.style.display = 'none';
      doc.body.appendChild(board);
      ui.root = root;
      ui.input = input;
      ui.note = note;
      ui.board = board;
    }

    function destroy() {
      m.destroyed = true;
      stopTimer();
      viewer.dataSources.remove(ds);
      if (ui.root && ui.root.parentNode) ui.root.parentNode.removeChild(ui.root);
      if (ui.board && ui.board.parentNode) ui.board.parentNode.removeChild(ui.board);
    }

    buildPanel();

    return { m: m, ui: ui, ds: ds, open: open, load: load, close: closeBoard,
      destroy: destroy };
  }

  function init(ctx) {
    if (!ctx || !ctx.viewer || !ctx.viewer.scene || !global.Cesium) return false;
    if (current) { current.destroy(); current = null; }
    current = createModule(ctx);
    return true;
  }

  function boardButton(code, label) {
    var doc = global.document;
    var b = doc.createElement('button');
    b.className = 'mode-btn';
    b.textContent = label;
    b.title = 'Open the estimated arrivals and departures board for ' + code;
    b.addEventListener('click', function () { if (current) current.open(code); });
    return b;
  }

  // For infra.js: an "Airport board" button on an airport's card.
  function attach(card, code) {
    var c = normCode(code);
    if (!card || !c || typeof card.appendChild !== 'function') return null;
    var b = boardButton(c, 'AIRPORT BOARD ' + c);
    card.appendChild(b);
    return b;
  }

  // For aviation.js: board buttons for the origin and destination of a route.
  function attachRoute(row, route) {
    if (!row || !route || typeof row.appendChild !== 'function') return [];
    var out = [];
    [route.origin, route.destination].forEach(function (a) {
      var c = a && normCode(a.icao);
      if (!c) return;
      var b = boardButton(c, 'BOARD ' + c);
      row.appendChild(b);
      out.push(b);
    });
    return out;
  }

  global.SDAAirportBoard = {
    init: init,
    open: function (code) { return current ? current.open(code) : Promise.resolve(null); },
    close: function () { if (current) current.close(); },
    state: function () {
      if (!current) return null;
      return { code: current.m.code, model: current.m.model,
        entities: current.ds.entities.values.length };
    },
    attach: attach,
    attachRoute: attachRoute,
    boardModel: boardModel,
    hourBars: hourBars,
    etaText: etaText,
    altText: altText,
    hhmm: hhmm,
    normCode: normCode,
    circle: circle,
    HEADLINE: HEADLINE,
    CREDIT: CREDIT
  };
})(typeof window !== 'undefined' ? window : this);
