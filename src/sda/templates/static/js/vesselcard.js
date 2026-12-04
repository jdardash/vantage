// Ship card details and port boards on the WorldView globe: particulars from the
// ship's own AIS static reports (IMO, call sign, type, size, draught), the crew's
// destination and ETA, a sea-route ETA estimate drawn as a dashed line, inferred
// port calls drawn as hollow rings, and a board per port (in port now, arrived and
// departed in 24 h, expected).
//
// Data: the server's vessel routes (sda/routes/vessels.py, sda/vesselinfo.py,
// sda/ports.py) over the shared AISStream subscription:
//
//   GET /api/vessels/{mmsi}     particulars, destination, ETA block, port calls
//   GET /api/ports/{id}/board   in port, arrived, departed, expected
//
// Estimates look like estimates: the route ETA and every port call say so in
// text, the route is dashed and port calls and the destination are hollow.
//
// The card is built from SECTIONS, an ordered list of functions that each take
// the /api/vessels answer and return rows ({ text, cls, href }). Another module
// adds its own section with SDAVesselCard.addSection(name, fn, after).
//
// maritime.js calls SDAVesselCard.attach(cardElement, mmsi) when a vessel is
// selected. No text is ever set as HTML. Frames: geodetic degrees only.

(function (global) {
  'use strict';

  var PANEL_TITLE = 'Ports and ship details';
  var STYLE_ID = 'sda-vesselcard-style';
  var EST = 'ESTIMATE';
  var COLORS = { route: '#7fd1ff', call: '#ffd166', dest: '#7fd1ff', port: '#ffd166' };
  var CALLS_SHOWN = 10;
  var BOARD_LIST_MAX = 25;

  // ---------------------------------------------------------------------
  // Pure helpers (exported for the Node tests)
  // ---------------------------------------------------------------------
  function isNum(x) { return typeof x === 'number' && isFinite(x); }
  function str(x) { return typeof x === 'string' ? x : ''; }

  function fmtTime(iso) {
    var s = str(iso);
    var m = /^(\d{4}-\d{2}-\d{2})T(\d{2}:\d{2})/.exec(s);
    return m ? m[1] + ' ' + m[2] + ' UTC' : s;
  }

  function fmtHours(h) {
    if (!isNum(h)) return '';
    if (h < 48) return (Math.round(h * 10) / 10) + ' h';
    var d = Math.floor(h / 24);
    return d + ' d ' + Math.round(h - d * 24) + ' h';
  }

  function fmtAge(seconds) {
    if (!isNum(seconds)) return '';
    if (seconds < 3600) return Math.max(1, Math.round(seconds / 60)) + ' min';
    if (seconds < 172800) return Math.round(seconds / 3600) + ' h';
    return Math.round(seconds / 86400) + ' d';
  }

  function safeUrl(u) { return typeof u === 'string' && /^https:\/\/[^\s]+$/.test(u) ? u : ''; }

  function shipName(d) {
    return str(d && d.name) || (d && d.mmsi ? 'MMSI ' + d.mmsi : 'Unnamed vessel');
  }

  // -- card sections ----------------------------------------------------

  function sectionParticulars(d) {
    var p = d.particulars;
    if (!p) {
      return [{ text: str(d.particulars_note) ||
        'No static report received for this vessel yet.', cls: 'dim' }];
    }
    var rows = [];
    var ids = [];
    if (str(p.imo)) ids.push('IMO ' + p.imo);
    if (str(p.callsign)) ids.push('call sign ' + p.callsign);
    if (str(p.ais_class)) ids.push('class ' + p.ais_class);
    if (ids.length) rows.push({ text: ids.join(' | '), cls: '' });
    var kind = [];
    if (str(p.type_name)) kind.push(p.type_name);
    var size = [];
    if (isNum(p.length_m)) size.push(Math.round(p.length_m) + ' m long');
    if (isNum(p.beam_m)) size.push(Math.round(p.beam_m) + ' m beam');
    if (isNum(p.draught_m)) size.push('draught ' + p.draught_m.toFixed(1) + ' m');
    if (kind.length || size.length) rows.push({ text: kind.concat(size).join(' | '), cls: '' });
    if (isNum(p.age_s)) {
      rows.push({ text: 'Static report ' + fmtAge(p.age_s) + ' ago (AIS, crew-entered)',
        cls: 'dim' });
    }
    return rows;
  }

  function sectionVoyage(d) {
    var dest = d.destination || {};
    var rows = [];
    if (dest.stale) {
      rows.push({ text: 'Destination: none current. Last reported "' + str(dest.text) +
        '" on ' + fmtTime(dest.reported_at) + '.', cls: 'warn' });
      if (str(dest.note)) rows.push({ text: dest.note, cls: 'dim' });
      return rows;
    }
    if (str(dest.current)) {
      var port = dest.port;
      rows.push({ text: 'Destination: ' + dest.current +
        (port ? ' (' + str(port.name) + (str(port.locode) ? ', ' + port.locode : '') + ')' : ''),
        cls: '' });
    } else if (str(dest.note)) {
      rows.push({ text: dest.note, cls: 'dim' });
    }
    var eta = d.eta || {};
    if (str(eta.eta_reported)) {
      rows.push({ text: 'ETA reported by the crew: ' + fmtTime(eta.eta_reported), cls: '' });
    }
    return rows;
  }

  function sectionEta(d) {
    var eta = d.eta;
    if (!eta) return [];
    if (str(eta.eta_estimate)) {
      var parts = [];
      if (isNum(eta.distance_nm)) parts.push(Math.round(eta.distance_nm) + ' nm by sea');
      if (isNum(eta.mean_speed_kn)) parts.push(eta.mean_speed_kn.toFixed(1) + ' kn 6 h mean');
      if (isNum(eta.hours)) parts.push(fmtHours(eta.hours) + ' to go');
      return [
        { text: EST + ': ETA ' + fmtTime(eta.eta_estimate), cls: 'est' },
        { text: parts.join(' | '), cls: 'dim' },
        { text: str(eta.sentence) || 'Estimate from a sea route and recent speed', cls: 'dim' }
      ];
    }
    if (str(eta.reason) && (d.destination || {}).current) {
      return [{ text: 'No ETA estimate: ' + eta.reason, cls: 'dim' }];
    }
    return [];
  }

  function sectionPortCalls(d) {
    var calls = Array.isArray(d.port_calls) ? d.port_calls : [];
    var rows = [{ text: 'Port calls (inferred from positions)', cls: 'head' }];
    if (!calls.length) {
      rows.push({ text: 'None seen in the positions held.', cls: 'dim' });
      return rows;
    }
    calls.slice(0, CALLS_SHOWN).forEach(function (c) {
      rows.push({ text: str(c.port) + ': in ' + fmtTime(c.arrived) +
        (str(c.departed) ? ', out ' + fmtTime(c.departed) : ', still there') +
        ' (inferred)', cls: 'est' });
    });
    return rows;
  }

  function sectionSanctions(d) {
    // An MMSI match is already on the maritime card; an IMO match comes from the
    // vessel's own static report and only shows here.
    var s = d.sanction;
    if (!s || s.matched_on !== 'imo') return [];
    return [{ text: 'SANCTIONED (IMO ' + str(s.imo) + ' match): ' + str(s.source) + ', ' +
      str(s.programme), cls: 'bad', href: safeUrl(s.url) }];
  }

  function sectionLinks(d) {
    return (Array.isArray(d.links) ? d.links : []).filter(function (l) {
      return l && safeUrl(l.url);
    }).map(function (l) { return { text: str(l.label) || l.url, cls: 'link', href: l.url }; });
  }

  var SECTIONS = [
    { name: 'particulars', fn: sectionParticulars },
    { name: 'voyage', fn: sectionVoyage },
    { name: 'eta', fn: sectionEta },
    { name: 'portcalls', fn: sectionPortCalls },
    { name: 'sanctions', fn: sectionSanctions },
    { name: 'links', fn: sectionLinks }
  ];

  function addSection(name, fn, after) {
    if (typeof fn !== 'function') return false;
    for (var i = 0; i < SECTIONS.length; i++) {
      if (SECTIONS[i].name === name) { SECTIONS[i].fn = fn; return true; }
    }
    var at = SECTIONS.length;
    for (var j = 0; j < SECTIONS.length; j++) {
      if (SECTIONS[j].name === after) { at = j + 1; break; }
    }
    SECTIONS.splice(at, 0, { name: name, fn: fn });
    return true;
  }

  // The card rows for one /api/vessels answer.
  function rows(d) {
    if (!d || typeof d !== 'object') return [];
    if (d.found === false) {
      return [{ text: str(d.message) || 'Nothing received for this vessel yet.', cls: 'dim' }];
    }
    var out = [];
    SECTIONS.forEach(function (s) {
      try {
        var got = s.fn(d);
        if (Array.isArray(got)) out = out.concat(got);
      } catch (e) { /* one broken section never blanks the card */ }
    });
    return out;
  }

  function boardLine(r, mode) {
    var name = str(r.name) || 'MMSI ' + str(r.mmsi);
    if (str(r.at) && mode !== 'in' && mode !== 'expected') name += ' at ' + r.at;
    if (mode === 'in') return name + (str(r.type_name) ? ' | ' + r.type_name : '');
    if (mode === 'arrived') return name + ' | in ' + fmtTime(r.arrived) + ' (inferred)';
    if (mode === 'departed') return name + ' | out ' + fmtTime(r.departed) + ' (inferred)';
    var eta = str(r.eta_estimate) ? EST + ' ' + fmtTime(r.eta_estimate) :
      (str(r.eta_reported) ? 'reported ' + fmtTime(r.eta_reported) : 'no ETA');
    return name + ' | ' + eta;
  }

  // Sections of a /api/ports/{id}/board answer: [{ title, mode, items }].
  function boardSections(b) {
    if (!b || !b.port) return [];
    return [
      { title: 'In port now', mode: 'in', items: b.in_port || [] },
      { title: 'Arrived, last 24 h (inferred)', mode: 'arrived', items: b.arrived_24h || [] },
      { title: 'Departed, last 24 h (inferred)', mode: 'departed', items: b.departed_24h || [] },
      { title: 'Expected (destination names this port)', mode: 'expected',
        items: b.expected || [] }
    ];
  }

  // Rows for the globe info card when the route or a port call is clicked.
  function routeInfo(d) {
    var eta = d.eta || {};
    return { name: 'Sea route to ' + str((eta.port || {}).name), type: 'ETA estimate',
      rows: [['VESSEL', shipName(d)], ['ETA (ESTIMATE)', fmtTime(eta.eta_estimate)],
        ['DISTANCE', isNum(eta.distance_nm) ? Math.round(eta.distance_nm) + ' nm' : ''],
        ['MEAN SPEED', isNum(eta.mean_speed_kn) ? eta.mean_speed_kn.toFixed(1) + ' kn' : ''],
        ['ETA REPORTED', fmtTime(eta.eta_reported)],
        ['NOTE', str(eta.sentence) || 'Estimate from a sea route and recent speed']] };
  }

  function shipInfo(d) {
    var p = d.particulars || {};
    var pos = d.position || {};
    return { name: shipName(d), type: str(p.type_name) || 'Vessel',
      rows: [['MMSI', str(d.mmsi)], ['IMO', str(p.imo)], ['CALL SIGN', str(p.callsign)],
        ['SPEED', isNum(pos.sog_kn) ? pos.sog_kn.toFixed(1) + ' kn' : ''],
        ['DESTINATION', str((d.destination || {}).current)],
        ['SOURCE', 'AIS position report']] };
  }

  function callInfo(d, c) {
    return { name: str(c.port), type: 'Port call (inferred)',
      rows: [['VESSEL', shipName(d)], ['ARRIVED', fmtTime(c.arrived)],
        ['DEPARTED', str(c.departed) ? fmtTime(c.departed) : 'still there'],
        ['UN/LOCODE', str(c.locode)], ['NOTE', 'Inferred from positions, not reported']] };
  }

  function portInfo(b) {
    var p = b.port || {};
    return { name: str(p.name), type: 'Port',
      rows: [['UN/LOCODE', str(p.locode)], ['COUNTRY', str(p.country)],
        ['HARBOUR', str(p.size)], ['AREA', isNum(p.radius_km) ? p.radius_km + ' km circle' : ''],
        ['IN PORT NOW', String((b.in_port || []).length)],
        ['EXPECTED', String((b.expected || []).length)], ['SOURCE', str(b.source)]] };
  }

  // ---------------------------------------------------------------------
  // DOM helpers and style
  // ---------------------------------------------------------------------

  var STYLE_CSS = [
    '.vc-rows { font-size: 9px; line-height: 1.4; color: var(--hud-color, #8ab4f8);',
    '  margin-top: 4px; border-top: 1px solid rgba(138,180,248,0.15); padding-top: 3px; }',
    '.vc-rows .dim { color: var(--hud-dim, #a5abb3); }',
    '.vc-rows .est { color: #7fd1ff; font-style: italic; }',
    '.vc-rows .warn { color: #c58cff; }',
    '.vc-rows .bad { color: #ff4040; font-weight: 600; }',
    '.vc-rows .head { font-size: 8px; letter-spacing: 1px; color: var(--hud-dim, #a5abb3);',
    '  margin-top: 4px; text-transform: uppercase; }',
    '.vc-rows a, .vc-panel a { color: var(--hud-color, #8ab4f8); }',
    '.vc-panel { font-size: 9px; color: var(--hud-color, #8ab4f8); }',
    '.vc-panel .vc-status { color: var(--hud-dim, #a5abb3); margin-bottom: 4px; line-height: 1.4; }',
    '.vc-panel .vc-row { display: flex; gap: 4px; margin-bottom: 4px; }',
    '.vc-panel input { flex: 1; min-width: 0; background: rgba(0,0,0,0.4); color: inherit;',
    '  border: 1px solid rgba(138,180,248,0.3); font: inherit; padding: 2px 4px; }',
    '.vc-panel button.vc-btn { background: none; border: 1px solid rgba(138,180,248,0.4);',
    '  color: inherit; font: inherit; cursor: pointer; padding: 2px 6px; }',
    '.vc-panel .vc-head { font-size: 8px; letter-spacing: 1px; color: var(--hud-dim, #a5abb3);',
    '  margin: 5px 0 2px; text-transform: uppercase; }',
    '.vc-panel .vc-item { display: block; width: 100%; text-align: left; background: none;',
    '  border: 0; border-bottom: 1px solid rgba(138,180,248,0.08); color: inherit; font: inherit;',
    '  padding: 2px; cursor: pointer; overflow: hidden; text-overflow: ellipsis;',
    '  white-space: nowrap; }',
    '.vc-panel .vc-item:hover { background: rgba(138,180,248,0.08); }',
    '.vc-panel .vc-title { font-weight: 600; letter-spacing: 1px; }',
    '.vc-panel .vc-rule { font-size: 8px; color: var(--hud-dim, #a5abb3); margin-top: 4px;',
    '  line-height: 1.3; }'
  ].join('\n');

  function injectStyle() {
    if (!global.document || global.document.getElementById(STYLE_ID)) return;
    var s = global.document.createElement('style');
    s.id = STYLE_ID;
    s.textContent = STYLE_CSS;
    (global.document.head || global.document.body).appendChild(s);
  }

  function el(tag, className, text) {
    var n = global.document.createElement(tag);
    if (className) n.className = className;
    if (text !== undefined && text !== null) n.textContent = String(text);
    return n;
  }

  // Append rows to a container; links open in a new tab, never as HTML.
  function render(target, list) {
    var box = el('div', 'vc-rows');
    (list || []).forEach(function (r) {
      var url = safeUrl(r.href);
      if (url) {
        var a = el('a', r.cls || null, r.text);
        a.setAttribute('href', url);
        a.setAttribute('target', '_blank');
        a.setAttribute('rel', 'noopener noreferrer');
        var wrap = el('div', null);
        wrap.appendChild(a);
        box.appendChild(wrap);
      } else {
        box.appendChild(el('div', r.cls || null, r.text));
      }
    });
    target.appendChild(box);
    return box;
  }

  // ---------------------------------------------------------------------

  var current = null;

  function getJson(path) {
    var ctx = current && current.ctx;
    if (ctx && ctx.isStatic) return Promise.reject(new Error('static build'));
    var api = (ctx && ctx.api) || '';
    return global.fetch(api + path).then(function (r) {
      return r.json().catch(function () { return {}; }).then(function (body) {
        if (!r.ok) {
          var err = new Error((body && body.detail) || ('HTTP ' + r.status));
          err.status = r.status;
          throw err;
        }
        return body;
      });
    });
  }

  function load(mmsi) {
    return getJson('/api/vessels/' + encodeURIComponent(String(mmsi)));
  }

  function loadBoard(id) {
    return getJson('/api/ports/' + encodeURIComponent(String(id)) + '/board');
  }

  function createModule(ctx) {
    var C = global.Cesium;
    var viewer = ctx.viewer;
    var m = { ctx: ctx, seq: 0, layers: null, vessel: null, board: null };

    function ensureLayers() {
      if (m.layers || !viewer || !C) return;
      var prims = viewer.scene.primitives;
      m.layers = {
        lines: prims.add(new C.PolylineCollection()),
        points: prims.add(new C.PointPrimitiveCollection()),
        labels: prims.add(new C.LabelCollection())
      };
    }

    function dash(css) {
      var color = C.Color.fromCssColorString(css).withAlpha(0.85);
      try { return C.Material.fromType('PolylineDash', { color: color, dashLength: 14 }); }
      catch (e) { return undefined; }
    }

    function pick(type, card) {
      return { type: type, sdaPick: function () {
        try { ctx.showInfoCard(card); } catch (e) { /* keep going */ }
      } };
    }

    function hollow(lon, lat, css, size, id) {
      var color = C.Color.fromCssColorString(css);
      m.layers.points.add({ position: C.Cartesian3.fromDegrees(lon, lat, 20),
        pixelSize: size, color: color.withAlpha(0), outlineColor: color, outlineWidth: 2,
        id: id });
    }

    function label(lon, lat, text, css, id) {
      m.layers.labels.add({ position: C.Cartesian3.fromDegrees(lon, lat, 20), text: text,
        font: '10px monospace', fillColor: C.Color.fromCssColorString(css),
        outlineColor: C.Color.BLACK, outlineWidth: 2, style: C.LabelStyle.FILL_AND_OUTLINE,
        horizontalOrigin: C.HorizontalOrigin.CENTER, verticalOrigin: C.VerticalOrigin.BOTTOM,
        pixelOffset: new C.Cartesian2(0, -10), id: id });
    }

    function clear() {
      if (!m.layers) return;
      m.layers.lines.removeAll();
      m.layers.points.removeAll();
      m.layers.labels.removeAll();
    }

    // The ETA route (dashed), the destination (hollow) and port calls (hollow).
    function drawVessel(d) {
      ensureLayers();
      if (!m.layers) return;
      clear();
      var eta = d.eta || {};
      var route = Array.isArray(eta.route) ? eta.route : [];
      if (route.length >= 2 && str(eta.eta_estimate)) {
        var flat = [];
        route.forEach(function (c) { flat.push(c[0], c[1]); });
        var id = pick('eta-route', routeInfo(d));
        m.layers.lines.add({ positions: C.Cartesian3.fromDegreesArray(flat), width: 2,
          material: dash(COLORS.route), id: id });
        var end = route[route.length - 1];
        hollow(end[0], end[1], COLORS.dest, 12, id);
        label(end[0], end[1], 'ETA ' + fmtTime(eta.eta_estimate) + ' (estimate)', COLORS.dest,
          id);
      }
      (Array.isArray(d.port_calls) ? d.port_calls : []).forEach(function (c) {
        if (!isNum(c.lat) || !isNum(c.lon)) return;
        hollow(c.lon, c.lat, COLORS.call, 10, pick('port-call', callInfo(d, c)));
      });
      // The last reported position is a report, so it is drawn solid.
      var pos = d.position;
      if (pos && isNum(pos.lat) && isNum(pos.lon)) {
        m.layers.points.add({ position: C.Cartesian3.fromDegrees(pos.lon, pos.lat, 20),
          pixelSize: 8, color: C.Color.fromCssColorString(COLORS.route),
          outlineColor: C.Color.BLACK, outlineWidth: 1, id: pick('vessel', shipInfo(d)) });
      }
    }

    function drawBoard(b) {
      ensureLayers();
      if (!m.layers) return;
      clear();
      var p = b.port || {};
      var id = pick('port', portInfo(b));
      if (Array.isArray(p.polygon) && p.polygon.length > 2) {
        var flat = [];
        p.polygon.forEach(function (c) { flat.push(c[0], c[1]); });
        m.layers.lines.add({ positions: C.Cartesian3.fromDegreesArray(flat), width: 2,
          material: dash(COLORS.port), id: id });
      }
      if (isNum(p.lon) && isNum(p.lat)) {
        label(p.lon, p.lat, str(p.name).toUpperCase() + '  ' + (b.in_port || []).length +
          ' IN / ' + (b.expected || []).length + ' EXPECTED', COLORS.port, id);
      }
    }

    function flyTo(lon, lat, h) {
      try {
        viewer.camera.flyTo({ destination: C.Cartesian3.fromDegrees(lon, lat, h), duration: 1.4 });
      } catch (e) { /* keep going */ }
    }

    // -- panel --------------------------------------------------------

    m.root = el('div', 'panel');
    var head = el('h3', null, PANEL_TITLE);
    var body = el('div', 'panel-body vc-panel');
    m.status = el('div', 'vc-status', ctx.isStatic ?
      'Static demo: port boards and ship details need the live server.' :
      'Click a ship on the Maritime layer for its details, or open a port board.');
    var row = el('div', 'vc-row');
    m.input = el('input');
    m.input.setAttribute('placeholder', 'Port: UN/LOCODE or name (NLRTM, Singapore)');
    m.input.setAttribute('aria-label', 'Port UN/LOCODE or name');
    var go = el('button', 'vc-btn', 'Board');
    go.setAttribute('type', 'button');
    row.appendChild(m.input);
    row.appendChild(go);
    m.out = el('div', null);
    m.card = el('div', null);
    m.rule = el('div', 'vc-rule', 'Port calls and arrivals are inferred from positions; ' +
      'route ETAs are estimates from a sea route and the last 6 h mean speed. Ports: NGA ' +
      'World Port Index (public domain). Routes: searoute (Apache-2.0).');
    [m.status, row, m.out, m.card, m.rule].forEach(function (n) { body.appendChild(n); });
    m.root.appendChild(head);
    m.root.appendChild(body);

    function openBoard(id) {
      var ident = str(id).trim();
      if (!ident) { m.status.textContent = 'Type a UN/LOCODE (NLRTM) or a port name.'; return null; }
      var seq = ++m.seq;
      m.status.textContent = 'Loading the board for ' + ident + '...';
      return loadBoard(ident).then(function (b) {
        if (seq !== m.seq) return;
        m.board = b;
        renderBoard(b);
        drawBoard(b);
        var p = b.port || {};
        if (isNum(p.lon)) flyTo(p.lon, p.lat, 60000);
      }).catch(function (err) {
        if (seq !== m.seq) return;
        m.out.replaceChildren();
        m.status.textContent = ctx.isStatic ?
          'Static demo: port boards need the live server.' :
          'No board: ' + (err && err.message ? err.message : 'the server did not answer.');
      });
    }

    function renderBoard(b) {
      m.out.replaceChildren();
      var p = b.port || {};
      m.status.textContent = b.key_configured === false ?
        'Live vessels need AISSTREAM_API_KEY on the server (a free key from aisstream.io).' :
        str(b.note);
      m.out.appendChild(el('div', 'vc-title', str(p.name) +
        (str(p.locode) ? ' (' + p.locode + ')' : '') + (str(p.country) ? ', ' + p.country : '')));
      boardSections(b).forEach(function (sec) {
        m.out.appendChild(el('div', 'vc-head', sec.title + ': ' + sec.items.length));
        sec.items.slice(0, BOARD_LIST_MAX).forEach(function (r) {
          var btn = el('button', 'vc-item', boardLine(r, sec.mode));
          btn.setAttribute('type', 'button');
          btn.addEventListener('click', function () { showVessel(r.mmsi); });
          m.out.appendChild(btn);
        });
      });
      m.out.appendChild(el('div', 'vc-rule', str(b.rule)));
    }

    // Details of one vessel in this panel's own card (from a board row).
    function showVessel(mmsi) {
      return attach(m.card, mmsi, true);
    }

    go.addEventListener('click', function () { openBoard(m.input.value); });
    m.input.addEventListener('keydown', function (e) {
      if (e && e.key === 'Enter') openBoard(m.input.value);
    });

    m.openBoard = openBoard;
    m.showVessel = showVessel;
    m.drawVessel = drawVessel;
    m.clear = clear;
    return m;
  }

  // Fetch one vessel and append its rows to *target*; draws the route too.
  // A newer attach for the same target wins, so a slow answer never lands on
  // another ship's card.
  function attach(target, mmsi, replace) {
    if (!target || !mmsi) return Promise.resolve(null);
    var token = {};
    target.__vcToken = token;
    var holder = el('div', 'vc-rows');
    holder.appendChild(el('div', 'dim', 'Loading ship details...'));
    if (replace) target.replaceChildren();
    target.appendChild(holder);
    return load(mmsi).then(function (d) {
      if (target.__vcToken !== token) return null;
      if (holder.parentNode) holder.parentNode.removeChild(holder);
      if (replace) {
        target.replaceChildren();
        target.appendChild(el('div', 'vc-title', shipName(d)));
      }
      render(target, rows(d));
      if (current) { current.vessel = d; current.drawVessel(d); }
      return d;
    }).catch(function (err) {
      if (target.__vcToken !== token) return null;
      holder.replaceChildren();
      holder.appendChild(el('div', 'dim', 'Ship details unavailable: ' +
        (err && err.message ? err.message : 'the server did not answer.')));
      return null;
    });
  }

  function init(ctx) {
    try {
      if (!ctx || !ctx.mount || typeof ctx.mount.appendChild !== 'function') return false;
      injectStyle();
      current = createModule(ctx);
      ctx.mount.appendChild(current.root);
      return true;
    } catch (err) {
      return false;
    }
  }

  global.SDAVesselCard = {
    init: init,
    attach: attach,
    load: load,
    loadBoard: loadBoard,
    render: render,
    rows: rows,
    addSection: addSection,
    SECTIONS: SECTIONS,
    boardSections: boardSections,
    boardLine: boardLine,
    routeInfo: routeInfo,
    callInfo: callInfo,
    shipInfo: shipInfo,
    portInfo: portInfo,
    fmtTime: fmtTime,
    fmtHours: fmtHours,
    safeUrl: safeUrl,
    openBoard: function (id) { return current ? current.openBoard(id) : null; },
    showVessel: function (mmsi) { return current ? current.showVessel(mmsi) : null; },
    clear: function () { if (current) current.clear(); },
    _module: function () { return current; }
  };
})(typeof window !== 'undefined' ? window : this);
