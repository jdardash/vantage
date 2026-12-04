// Watch lists, areas and alerts on the WorldView globe.
//
// Rules live on the server (GET/POST/DELETE /api/watch/rules, sda/watch.py), which
// checks them every 60 s against the live layers: aircraft by hex, registration,
// callsign prefix, type or operator; ships by MMSI, IMO or name; an area with a
// filter (military, emergency squawk, sanctioned, a ship type, any); two ships
// stopped together outside port areas; weather at a saved point (gusts, rain,
// temperature, AQI, a cyclone cone); and conflict, earthquake, fire or outage
// events near a point. There is no limit on how many.
//
// This page polls GET /api/watch/events?since= every 30 s and raises a browser
// notification for each new enter or leave while it is open. The notification
// path is the one static/js/passnotify.js uses: the service worker registration
// when there is one, else new Notification. Permission is asked only from the
// ENABLE ALERTS click. The last sequence number seen is kept in localStorage, so
// a reload never repeats an alert, and a first visit does not replay old ones.
// Webhooks are the server's business: a rule posts only when created with the
// webhook box ticked, and only to the URLs the owner configured (SDA_WEBHOOK_URLS).
//
// Every rule with a place is drawn (areas outlined, points with their radius)
// and says what it is when clicked: properties.type 'watch rule' and detail_rows.
// Alerts in the list fly to where they happened and open a card.
//
// Pure helpers are exported for tests/test_globe_watch.py. Text is only ever set
// with textContent.

(function (global) {
  'use strict';

  var STYLE_ID = 'sda-watch-style';
  var LS_SEQ = 'sda.watch.seq';
  var LS_SETTINGS = 'sda.watch.settings';
  var EVENTS_MS = 30 * 1000;
  var RULES_MS = 60 * 1000;
  var LIST_MAX = 30;
  var NOTIFY_MAX = 5;
  var COLOR = '#ffb000';
  var ALERT_COLOR = '#ff5a36';

  var KINDS = [
    ['area', 'Area'], ['aircraft', 'Aircraft'], ['vessel', 'Ship'],
    ['proximity', 'Ships meeting'], ['weather', 'Weather at a point'],
    ['event', 'Events near a point']
  ];
  var AIRCRAFT_FIELDS = [['hex', 'Hex address'], ['registration', 'Registration'],
    ['callsign', 'Callsign prefix'], ['type', 'Type code'], ['operator', 'Operator']];
  var VESSEL_FIELDS = [['mmsi', 'MMSI'], ['imo', 'IMO'], ['name', 'Name']];
  var FILTERS = [['any', 'Anything'], ['military', 'Military aircraft'],
    ['emergency', 'Emergency squawk (7500, 7600, 7700)'], ['sanctioned', 'Sanctioned ships'],
    ['ship_type', 'Ship type']];
  var TARGETS = [['both', 'Aircraft and ships'], ['aircraft', 'Aircraft'], ['vessels', 'Ships']];
  var METRICS = [['gust', 'Wind gusts over (m/s)'], ['rain', 'Rain over (mm in an hour)'],
    ['temp_above', 'Temperature over (C)'], ['temp_below', 'Temperature under (C)'],
    ['aqi', 'US AQI over'], ['cyclone', 'Cyclone cone covers it']];
  var METRIC_DEFAULT = { gust: 20, rain: 10, temp_above: 35, temp_below: -10, aqi: 150,
    cyclone: 0 };
  var SOURCES = [['conflict', 'Conflict'], ['earthquake', 'Earthquakes'], ['fire', 'Fires'],
    ['outage', 'Internet outages']];

  var TEXT = {
    staticDemo: 'Watch rules need the live server; they are not available in the static demo.',
    denied: 'Notifications are blocked for this site in the browser settings.',
    unsupported: 'This browser cannot show notifications; alerts still appear in the list.',
    dismissed: 'Notifications were not allowed. Click ENABLE ALERTS to ask again.',
    openOnly: 'Notifications fire while this page is open. The server keeps checking ' +
      'and keeps the alerts when it is closed.',
    webhook: 'Also post to the webhooks set in SDA_WEBHOOK_URLS (off unless ticked; ' +
      'nothing is sent anywhere else)',
    noRules: 'No rules yet. Add one below: there is no limit on how many.',
    offline: 'The server did not answer; trying again in 30 s.',
    pickPoint: 'Click the map where to watch.',
    drawArea: 'Click the corners of the area on the map, then FINISH.',
    needArea: 'Draw the area or click USE VIEW first.',
    needPoint: 'Pick the point first: USE VIEW CENTRE or CLICK MAP.',
    needValue: 'Enter what to watch for.'
  };

  // ---------------------------------------------------------------------
  // Pure helpers
  // ---------------------------------------------------------------------

  function isNum(v) { return typeof v === 'number' && isFinite(v); }

  function round(v, places) {
    var f = Math.pow(10, places);
    return Math.round(v * f) / f;
  }

  // A closed-by-the-server ring for a view box, [lon, lat] corners.
  function rectPolygon(west, south, east, north) {
    if (![west, south, east, north].every(isNum) || north <= south) return null;
    return [[round(west, 4), round(south, 4)], [round(east, 4), round(south, 4)],
      [round(east, 4), round(north, 4)], [round(west, 4), round(north, 4)]];
  }

  function num(text) {
    if (text === '' || text === null || text === undefined) return NaN;
    var n = Number(text);
    return isFinite(n) ? n : NaN;
  }

  // The POST body for a rule from the form values, or { error: sentence }.
  function buildRule(kind, f) {
    f = f || {};
    var body = { kind: kind, label: String(f.label || '').trim().slice(0, 80),
      webhook: f.webhook === true };
    if (kind === 'aircraft' || kind === 'vessel') {
      var value = String(f.value || '').trim();
      if (!value) return { error: TEXT.needValue };
      body.field = f.field || (kind === 'aircraft' ? 'hex' : 'mmsi');
      body.value = value;
      return { rule: body };
    }
    if (kind === 'area' || kind === 'proximity') {
      var poly = Array.isArray(f.polygon) ? f.polygon : [];
      if (kind === 'area' && poly.length < 3) return { error: TEXT.needArea };
      if (poly.length >= 3) body.polygon = poly;
      if (kind === 'area') {
        body.filter = f.filter || 'any';
        body.targets = f.targets || 'both';
        if (body.filter === 'ship_type') {
          body.ship_type = String(f.shipType || '').trim();
          if (!body.ship_type) return { error: 'Name the ship type, such as tanker or cargo.' };
        }
      } else {
        var m = num(f.distanceM);
        if (!(m >= 10 && m <= 20000)) return { error: 'Distance is 10 to 20000 m.' };
        body.distance_m = m;
      }
      return { rule: body };
    }
    if (!isNum(f.lat) || !isNum(f.lon)) return { error: TEXT.needPoint };
    body.lat = round(f.lat, 4);
    body.lon = round(f.lon, 4);
    if (kind === 'weather') {
      body.metric = f.metric || 'gust';
      if (body.metric !== 'cyclone') {
        var t = num(f.threshold);
        if (!isNum(t)) return { error: 'Enter the threshold.' };
        body.threshold = t;
      }
      var h = num(f.horizonH);
      body.horizon_h = isNum(h) ? Math.max(0, Math.min(72, Math.round(h))) : 24;
      return { rule: body };
    }
    var r = num(f.radiusKm);
    if (!(r > 0 && r <= 2000)) return { error: 'Radius is up to 2000 km.' };
    body.radius_km = r;
    body.sources = (f.sources || []).filter(function (s) {
      return SOURCES.some(function (p) { return p[0] === s; });
    });
    if (!body.sources.length) return { error: 'Pick at least one kind of event.' };
    var mag = num(f.minMagnitude);
    body.min_magnitude = isNum(mag) ? mag : 4;
    return { rule: body };
  }

  function pairLabel(list, key) {
    for (var i = 0; i < list.length; i++) if (list[i][0] === key) return list[i][1];
    return key;
  }

  // One line under a rule's name in the list.
  function describeRule(r) {
    if (!r) return '';
    var inside = isNum(r.inside_count) ? r.inside_count : 0;
    var word = r.kind === 'weather' || r.kind === 'event' ? 'active' : 'inside';
    var what;
    if (r.kind === 'aircraft' || r.kind === 'vessel') {
      what = pairLabel(r.kind === 'aircraft' ? AIRCRAFT_FIELDS : VESSEL_FIELDS, r.field) +
        ' ' + r.value;
      word = 'seen';
    } else if (r.kind === 'area') {
      what = (r.polygon || []).length + '-point area, ' +
        (r.filter === 'ship_type' ? r.ship_type + ' ships' : pairLabel(FILTERS, r.filter));
    } else if (r.kind === 'proximity') {
      what = 'two ships within ' + r.distance_m + ' m, both under 1 kn' +
        ((r.polygon || []).length ? ', in an area' : ', anywhere');
    } else if (r.kind === 'weather') {
      what = pairLabel(METRICS, r.metric) + (r.metric === 'cyclone' ? '' : ' ' + r.threshold) +
        (r.metric === 'cyclone' ? '' : ', next ' + r.horizon_h + ' h');
    } else {
      what = (r.sources || []).map(function (s) { return pairLabel(SOURCES, s); }).join(', ') +
        ' within ' + r.radius_km + ' km';
    }
    return what + ' | ' + inside + ' ' + word + (r.webhook ? ' | webhook' : '');
  }

  // Events after the last one already seen, oldest first.
  function newEvents(events, lastSeq) {
    return (Array.isArray(events) ? events : []).filter(function (e) {
      return e && isNum(e.seq) && e.seq > lastSeq;
    }).sort(function (a, b) { return a.seq - b.seq; });
  }

  // Two event lists as one, each sequence number once, oldest first.
  function mergeEvents(a, b) {
    var by = {};
    (a || []).concat(b || []).forEach(function (e) { if (e && isNum(e.seq)) by[e.seq] = e; });
    return Object.keys(by).map(function (k) { return by[k]; })
      .sort(function (x, y) { return x.seq - y.seq; });
  }

  var VERB = { enter: 'ENTERED', leave: 'LEFT', start: 'STARTED', end: 'ENDED' };

  function notifyTitle(ev) {
    return 'Watch: ' + (ev.rule_label || 'rule') + ' (' + (VERB[ev.transition] ||
      String(ev.transition || '').toUpperCase()) + ')';
  }

  // Rows for the card of an alert.
  function eventRows(ev) {
    var rows = [['ALERT', ev.text || ''], ['RULE', ev.rule_label || ''],
      ['CHANGE', VERB[ev.transition] || ev.transition || ''], ['TIME', ev.time || '']];
    if (isNum(ev.lat) && isNum(ev.lon)) {
      rows.push(['WHERE', ev.lat.toFixed(4) + ', ' + ev.lon.toFixed(4)]);
    }
    rows.push(['SOURCE', 'Vantage watch rules over the live layers']);
    return rows;
  }

  // Rows for the card of a drawn rule.
  function ruleRows(r) {
    var rows = [['RULE', r.label || ''], ['KIND', pairLabel(KINDS, r.kind)],
      ['WATCHING', describeRule(r)], ['CREATED', r.created || '']];
    (r.inside || []).slice(0, 5).forEach(function (o) {
      rows.push(['INSIDE', (o.label || o.key) + ' since ' + (o.since || '')]);
    });
    rows.push(['WEBHOOK', r.webhook ? 'posts to SDA_WEBHOOK_URLS' : 'off']);
    return rows;
  }

  // Where to fly for a rule: [west, south, east, north] or a point.
  function ruleFocus(r) {
    var poly = r && r.polygon;
    if (Array.isArray(poly) && poly.length >= 3) {
      var lons = poly.map(function (p) { return p[0]; });
      var lats = poly.map(function (p) { return p[1]; });
      return { box: [Math.min.apply(null, lons), Math.min.apply(null, lats),
        Math.max.apply(null, lons), Math.max.apply(null, lats)] };
    }
    if (r && isNum(r.lat) && isNum(r.lon)) {
      return { lat: r.lat, lon: r.lon, height: Math.max(20000, (r.radius_km || 20) * 4000) };
    }
    return null;
  }

  function permissionText(state) {
    if (state === 'granted') return '';
    if (state === 'denied') return TEXT.denied;
    if (state === 'unsupported') return TEXT.unsupported;
    return TEXT.dismissed;
  }

  // ---------------------------------------------------------------------
  // Page
  // ---------------------------------------------------------------------

  var CSS = [
    '.wt-row { display: flex; align-items: center; gap: 6px; padding: 2px 0; font-size: 10px; }',
    '.wt-row label { flex: 0 0 62px; font-size: 9px; letter-spacing: 1px;',
    '  color: var(--hud-dim, #a5abb3); }',
    '.wt-row input, .wt-row select { flex: 1 1 auto; min-width: 0;',
    '  background: rgba(138,180,248,0.05); border: 1px solid rgba(138,180,248,0.15);',
    '  color: var(--hud-color, #8ab4f8); padding: 3px 5px; font-size: 10px;',
    '  font-family: inherit; border-radius: 2px; outline: none; }',
    '.wt-row input[type=checkbox] { flex: 0 0 auto; }',
    '.wt-buttons { display: grid; grid-template-columns: 1fr 1fr 1fr; gap: 4px; margin: 6px 0; }',
    '.wt-two { display: grid; grid-template-columns: 1fr 1fr; gap: 4px; margin: 4px 0; }',
    '.wt-on { color: #4dd27a; border-color: rgba(77,210,122,0.5); }',
    '.wt-note, .wt-source { font-size: 9px; margin-top: 4px; line-height: 1.4;',
    '  color: var(--hud-dim, #a5abb3); }',
    '.wt-status { font-size: 10px; margin-top: 4px; color: var(--hud-color, #8ab4f8); }',
    '.wt-error { color: #ff8800; }',
    '.wt-head { font-size: 9px; letter-spacing: 1px; margin-top: 8px;',
    '  color: var(--hud-dim, #a5abb3); border-top: 1px solid rgba(138,180,248,0.12);',
    '  padding-top: 4px; }',
    '.wt-list { max-height: 220px; overflow-y: auto; scrollbar-width: thin;',
    '  scrollbar-color: rgba(138,180,248,0.3) transparent; }',
    '.wt-item { display: flex; gap: 6px; align-items: flex-start; padding: 4px 0;',
    '  border-top: 1px solid rgba(138,180,248,0.06); }',
    '.wt-main { flex: 1 1 auto; min-width: 0; cursor: pointer; }',
    '.wt-main:hover .wt-name { text-decoration: underline; }',
    '.wt-name { font-size: 10px; font-weight: 600; letter-spacing: 0.5px; }',
    '.wt-sub { font-size: 9px; color: var(--hud-dim, #a5abb3); word-break: break-word; }',
    '.wt-del { flex: 0 0 auto; background: none; border: 1px solid rgba(138,180,248,0.2);',
    '  color: var(--hud-dim, #a5abb3); font-size: 9px; cursor: pointer; padding: 1px 5px; }',
    '.wt-enter .wt-name { color: #ff8a65; }',
    '.wt-leave .wt-name { color: #4dd27a; }',
    '.wt-active { box-shadow: inset 0 0 0 1px #4dd27a; }'
  ].join('\n');

  function el(tag, className, content) {
    var node = global.document.createElement(tag);
    if (className) node.className = className;
    if (content != null) node.textContent = content;
    return node;
  }

  function injectStyle() {
    var doc = global.document;
    if (!doc || doc.getElementById(STYLE_ID)) return;
    var style = el('style', '', CSS);
    style.id = STYLE_ID;
    if (doc.head) doc.head.appendChild(style);
  }

  function storage() {
    try { return global.localStorage || null; } catch (e) { return null; }
  }

  function loadJson(key) {
    try {
      var s = storage();
      var raw = s ? s.getItem(key) : null;
      return raw ? JSON.parse(raw) : null;
    } catch (e) { return null; }
  }

  function saveJson(key, value) {
    try { var s = storage(); if (s) s.setItem(key, JSON.stringify(value)); }
    catch (e) { /* private mode or full */ }
  }

  function notificationState() {
    var N = global.Notification;
    if (!N || (typeof N !== 'function' && typeof N !== 'object')) return 'unsupported';
    return N.permission || 'default';
  }

  function select(options, value) {
    var s = el('select', '');
    options.forEach(function (o) {
      var opt = el('option', '', o[1]);
      opt.value = o[0];
      s.appendChild(opt);
    });
    if (value) s.value = value;
    return s;
  }

  function row(label, control, unit) {
    var r = el('div', 'wt-row');
    r.appendChild(el('label', '', label));
    r.appendChild(control);
    if (unit) r.appendChild(el('span', 'wt-sub', unit));
    return r;
  }

  function input(type, value, placeholder) {
    var i = el('input', '');
    i.type = type;
    if (value !== undefined && value !== null) i.value = String(value);
    if (placeholder) i.placeholder = placeholder;
    return i;
  }

  var current = null;

  function init(ctx) {
    try {
      if (current) current.destroy();
      current = mountPanel(ctx || {});
      return current;
    } catch (e) {
      if (global.console && global.console.warn) global.console.warn('SDAWatch: init failed', e);
      return null;
    }
  }

  function mountPanel(ctx) {
    var mount = ctx.mount;
    if (!mount) return null;
    injectStyle();
    var panel = el('div', 'panel collapsed');
    panel.appendChild(el('h3', '', 'Watch and alerts'));
    var body = el('div', 'panel-body');
    panel.appendChild(body);
    mount.appendChild(panel);

    if (ctx.isStatic) {
      body.appendChild(el('div', 'wt-note', TEXT.staticDemo));
      return { destroy: function () { mount.textContent = ''; }, state: function () {
        return { static: true }; } };
    }

    var C = global.Cesium;
    var viewer = ctx.viewer;
    var api = ctx.api || '';
    var saved = loadJson(LS_SETTINGS) || {};
    var stored = loadJson(LS_SEQ);
    var s = {
      on: saved.on === true, show: saved.show !== false,
      lastSeq: isNum(stored) ? stored : null,
      rules: [], events: [], info: null, error: '', permNote: '', notified: 0,
      polygon: [], point: null, drawing: null, handler: null,
      entities: [], draft: [], timers: [], destroyed: false
    };

    // ---- top: status and main buttons --------------------------------
    var buttons = el('div', 'wt-buttons');
    var enableBtn = el('button', 'mode-btn', 'ENABLE ALERTS');
    var checkBtn = el('button', 'mode-btn', 'CHECK NOW');
    var showBtn = el('button', 'mode-btn', 'SHOW ON MAP');
    enableBtn.title = 'Ask the browser to allow notifications, then notify on each alert';
    checkBtn.title = 'Ask the server to check every rule now';
    showBtn.title = 'Draw the rules\' areas and points on the globe';
    [enableBtn, checkBtn, showBtn].forEach(function (b) { buttons.appendChild(b); });
    var status = el('div', 'wt-status');
    body.appendChild(buttons);
    body.appendChild(status);

    // ---- rules list -----------------------------------------------------
    body.appendChild(el('div', 'wt-head', 'RULES'));
    var ruleList = el('div', 'wt-list');
    body.appendChild(ruleList);

    // ---- add form ---------------------------------------------------------
    body.appendChild(el('div', 'wt-head', 'ADD A RULE'));
    var kindSel = select(KINDS, saved.kind || 'area');
    body.appendChild(row('WATCH', kindSel));
    var form = el('div', '');
    body.appendChild(form);
    var labelIn = input('text', '', 'name (optional)');
    labelIn.maxLength = 80;
    body.appendChild(row('NAME', labelIn));
    var hookBox = input('checkbox');
    var hookRow = el('div', 'wt-row');
    hookRow.appendChild(hookBox);
    hookRow.appendChild(el('span', 'wt-sub', TEXT.webhook));
    body.appendChild(hookRow);
    var addBtn = el('button', 'mode-btn', 'ADD RULE');
    addBtn.style.width = '100%';
    body.appendChild(addBtn);
    var formNote = el('div', 'wt-note');
    body.appendChild(formNote);

    // ---- alerts list --------------------------------------------------------
    body.appendChild(el('div', 'wt-head', 'RECENT ALERTS'));
    var eventList = el('div', 'wt-list');
    body.appendChild(eventList);

    var storageNote = el('div', 'wt-note');
    var sourcesNote = el('div', 'wt-note');
    var limitsNote = el('div', 'wt-note');
    var openNote = el('div', 'wt-note', TEXT.openOnly);
    var credits = el('div', 'wt-source');
    [storageNote, sourcesNote, limitsNote, openNote, credits].forEach(function (n) {
      body.appendChild(n);
    });

    var f = {};  // current form controls

    function say(text, isError) {
      status.className = isError ? 'wt-status wt-error' : 'wt-status';
      status.textContent = text || '';
    }

    function sayForm(text, isError) {
      formNote.className = isError ? 'wt-note wt-error' : 'wt-note';
      formNote.textContent = text || '';
    }

    function saveSettings() {
      saveJson(LS_SETTINGS, { on: s.on, show: s.show, kind: kindSel.value });
    }

    function paintButtons() {
      enableBtn.textContent = s.on ? 'ALERTS ON' : 'ENABLE ALERTS';
      enableBtn.className = s.on ? 'mode-btn wt-on' : 'mode-btn';
      showBtn.className = s.show ? 'mode-btn wt-on' : 'mode-btn';
    }

    // ---- map helpers ---------------------------------------------------
    function radToDeg(r) { return r * 180 / Math.PI; }

    function pickLatLon(position) {
      try {
        var hit = viewer.camera.pickEllipsoid(position, viewer.scene.globe.ellipsoid);
        if (!hit) return null;
        var c = C.Cartographic.fromCartesian(hit);
        return { lat: radToDeg(c.latitude), lon: radToDeg(c.longitude) };
      } catch (e) { return null; }
    }

    function viewCenter() {
      if (!viewer || !viewer.camera || !C) return null;
      try {
        var canvas = viewer.scene.canvas;
        if (canvas && C.Cartesian2) {
          var p = pickLatLon(new C.Cartesian2(canvas.clientWidth / 2, canvas.clientHeight / 2));
          if (p) return p;
        }
      } catch (e) { /* fall through */ }
      var c = viewer.camera.positionCartographic;
      return c ? { lat: radToDeg(c.latitude), lon: radToDeg(c.longitude) } : null;
    }

    function viewPolygon() {
      try {
        var rect = viewer.camera.computeViewRectangle(viewer.scene.globe.ellipsoid);
        if (rect) {
          return rectPolygon(radToDeg(rect.west), radToDeg(rect.south), radToDeg(rect.east),
            radToDeg(rect.north));
        }
      } catch (e) { /* fall back to a box round the centre */ }
      var c = viewCenter();
      if (!c) return null;
      return rectPolygon(c.lon - 0.5, c.lat - 0.5, c.lon + 0.5, c.lat + 0.5);
    }

    function stopPicking() {
      if (s.handler) { try { s.handler.destroy(); } catch (e) { /* gone */ } }
      s.handler = null;
      s.drawing = null;
    }

    function clearDraft() {
      s.draft.forEach(function (e) { try { viewer.entities.remove(e); } catch (x) { /* gone */ } });
      s.draft = [];
    }

    function drawDraft() {
      clearDraft();
      if (!viewer || !viewer.entities || !C) return;
      var colour = C.Color.fromCssColorString('#4dd27a');
      try {
        if (s.polygon.length >= 2) {
          var ring = s.polygon.concat([s.polygon[0]]).map(function (p) {
            return C.Cartesian3.fromDegrees(p[0], p[1], 0);
          });
          s.draft.push(viewer.entities.add({ name: 'New watch area (not saved yet)',
            polyline: { positions: ring, width: 2, material: colour, clampToGround: true },
            properties: { type: 'watch rule draft', detail_rows: [['DRAFT',
              s.polygon.length + ' points; click ADD RULE to save it']] } }));
        }
        if (s.point) {
          s.draft.push(viewer.entities.add({ name: 'New watch point (not saved yet)',
            position: C.Cartesian3.fromDegrees(s.point.lon, s.point.lat, 0),
            point: { pixelSize: 9, color: colour, outlineColor: C.Color.BLACK, outlineWidth: 2,
              disableDepthTestDistance: Number.POSITIVE_INFINITY },
            properties: { type: 'watch rule draft', detail_rows: [['DRAFT',
              s.point.lat.toFixed(4) + ', ' + s.point.lon.toFixed(4) +
              '; click ADD RULE to save it']] } }));
        }
      } catch (e) { /* drawing is optional */ }
    }

    function startPicking(mode) {
      stopPicking();
      if (!C || !C.ScreenSpaceEventHandler || !viewer || !viewer.scene) {
        sayForm('Picking on the map needs the 3D globe; use the view buttons instead.', true);
        return;
      }
      s.handler = new C.ScreenSpaceEventHandler(viewer.scene.canvas);
      s.drawing = mode;
      if (mode === 'area') s.polygon = [];
      sayForm(mode === 'area' ? TEXT.drawArea : TEXT.pickPoint);
      s.handler.setInputAction(function (ev) {
        var p = pickLatLon(ev.position);
        if (!p) return;
        if (s.drawing === 'point') {
          s.point = p;
          stopPicking();
          paintPick();
          drawDraft();
          return;
        }
        s.polygon.push([round(p.lon, 5), round(p.lat, 5)]);
        paintPick();
        drawDraft();
      }, C.ScreenSpaceEventType.LEFT_CLICK);
    }

    var pickInfo = el('div', 'wt-sub');

    function paintPick() {
      var k = kindSel.value;
      if (k === 'area' || k === 'proximity') {
        pickInfo.textContent = s.polygon.length ? s.polygon.length + ' points' +
          (s.drawing === 'area' ? ' (drawing)' : '') : (k === 'proximity' ?
          'No area: anywhere' : 'No area yet');
      } else if (k === 'weather' || k === 'event') {
        pickInfo.textContent = s.point ? s.point.lat.toFixed(4) + ', ' +
          s.point.lon.toFixed(4) : 'No point yet';
      } else {
        pickInfo.textContent = '';
      }
    }

    function areaButtons(optional) {
      var two = el('div', 'wt-buttons');
      var viewBtn = el('button', 'mode-btn', 'USE VIEW');
      var drawBtn = el('button', 'mode-btn', 'DRAW');
      var doneBtn = el('button', 'mode-btn', optional ? 'CLEAR' : 'FINISH');
      viewBtn.title = 'Use the part of the globe on screen as the area';
      drawBtn.title = 'Click the corners on the map';
      viewBtn.onclick = function () {
        stopPicking();
        var poly = viewPolygon();
        if (!poly) { sayForm('The view is not on the ground.', true); return; }
        s.polygon = poly;
        sayForm('');
        paintPick();
        drawDraft();
      };
      drawBtn.onclick = function () { startPicking('area'); paintPick(); };
      doneBtn.onclick = function () {
        stopPicking();
        if (optional) s.polygon = [];
        sayForm('');
        paintPick();
        drawDraft();
      };
      two.appendChild(viewBtn);
      two.appendChild(drawBtn);
      two.appendChild(doneBtn);
      return two;
    }

    function pointButtons() {
      var two = el('div', 'wt-two');
      var centreBtn = el('button', 'mode-btn', 'USE VIEW CENTRE');
      var clickBtn = el('button', 'mode-btn', 'CLICK MAP');
      centreBtn.onclick = function () {
        stopPicking();
        var c = viewCenter();
        if (!c) { sayForm('The middle of the view is not on the ground.', true); return; }
        s.point = c;
        sayForm('');
        paintPick();
        drawDraft();
      };
      clickBtn.onclick = function () { startPicking('point'); };
      two.appendChild(centreBtn);
      two.appendChild(clickBtn);
      return two;
    }

    function buildForm() {
      stopPicking();
      form.textContent = '';
      pickInfo = el('div', 'wt-sub');
      f = {};
      var k = kindSel.value;
      if (k === 'aircraft' || k === 'vessel') {
        f.field = select(k === 'aircraft' ? AIRCRAFT_FIELDS : VESSEL_FIELDS);
        f.value = input('text', '', k === 'aircraft' ? 'a1b2c3, G-ABCD, BAW, A320...' :
          '9 digits, 7 digits or a name');
        form.appendChild(row('BY', f.field));
        form.appendChild(row('VALUE', f.value));
        if (k === 'aircraft') {
          form.appendChild(el('div', 'wt-note', 'Aircraft whose owners opted out of ' +
            'tracking (PIA, LADD) are never watched, and a rule naming one is refused.'));
        }
      } else if (k === 'area') {
        f.filter = select(FILTERS);
        f.targets = select(TARGETS);
        f.shipType = input('text', '', 'tanker, cargo, fishing...');
        form.appendChild(areaButtons(false));
        form.appendChild(pickInfo);
        form.appendChild(row('FILTER', f.filter));
        form.appendChild(row('OF', f.targets));
        form.appendChild(row('SHIP TYPE', f.shipType));
      } else if (k === 'proximity') {
        f.distanceM = input('number', 500);
        f.distanceM.min = '10';
        f.distanceM.max = '20000';
        form.appendChild(row('WITHIN', f.distanceM, 'm'));
        form.appendChild(el('div', 'wt-note', 'Two ships this close, both under 1 kn, ' +
          'neither in a port area: a likely ship-to-ship transfer. Optional area:'));
        form.appendChild(areaButtons(true));
        form.appendChild(pickInfo);
      } else if (k === 'weather') {
        form.appendChild(pointButtons());
        form.appendChild(pickInfo);
        f.metric = select(METRICS);
        f.threshold = input('number', METRIC_DEFAULT.gust);
        f.horizonH = input('number', 24);
        f.horizonH.min = '0';
        f.horizonH.max = '72';
        f.metric.onchange = function () { f.threshold.value = String(METRIC_DEFAULT[f.metric.value]); };
        form.appendChild(row('ALERT ON', f.metric));
        form.appendChild(row('THRESHOLD', f.threshold));
        form.appendChild(row('WITHIN', f.horizonH, 'hours ahead (0 is now)'));
      } else {
        form.appendChild(pointButtons());
        form.appendChild(pickInfo);
        f.radiusKm = input('number', 50);
        f.minMagnitude = input('number', 4.5);
        form.appendChild(row('RADIUS', f.radiusKm, 'km'));
        f.sources = SOURCES.map(function (p) {
          var box = input('checkbox');
          box.checked = true;
          box.value = p[0];
          form.appendChild(row(p[1].toUpperCase().slice(0, 10), box));
          return box;
        });
        form.appendChild(row('MIN MAG', f.minMagnitude, 'for earthquakes'));
      }
      paintPick();
    }

    function formValues() {
      var v = { label: labelIn.value, webhook: hookBox.checked === true, polygon: s.polygon };
      if (s.point) { v.lat = s.point.lat; v.lon = s.point.lon; }
      Object.keys(f).forEach(function (k) {
        if (k === 'sources') {
          v.sources = f.sources.filter(function (b) { return b.checked; })
            .map(function (b) { return b.value; });
        } else {
          v[k] = f[k].value;
        }
      });
      return v;
    }

    // ---- drawing saved rules ----------------------------------------------
    function clearRules() {
      s.entities.forEach(function (e) { try { viewer.entities.remove(e); } catch (x) { /* gone */ } });
      s.entities = [];
    }

    function drawRules() {
      clearRules();
      if (!s.show || !viewer || !viewer.entities || !C) return;
      s.rules.forEach(function (r) {
        var active = (r.inside_count || 0) > 0;
        var colour = C.Color.fromCssColorString(active ? ALERT_COLOR : COLOR);
        var props = { type: 'watch rule', rule_id: r.id, detail_rows: ruleRows(r) };
        try {
          if (Array.isArray(r.polygon) && r.polygon.length >= 3) {
            var ring = r.polygon.concat([r.polygon[0]]).map(function (p) {
              return C.Cartesian3.fromDegrees(p[0], p[1], 0);
            });
            s.entities.push(viewer.entities.add({ name: 'Watch: ' + r.label,
              polyline: { positions: ring, width: active ? 3 : 2, clampToGround: true,
                material: colour },
              properties: props }));
            var lp = r.polygon[0];
            s.entities.push(viewer.entities.add({ name: 'Watch: ' + r.label,
              position: C.Cartesian3.fromDegrees(lp[0], lp[1], 0),
              label: { text: 'WATCH ' + r.label.toUpperCase().slice(0, 40),
                font: 'bold 10px monospace', fillColor: colour, outlineColor: C.Color.BLACK,
                outlineWidth: 3, style: C.LabelStyle ? C.LabelStyle.FILL_AND_OUTLINE : undefined,
                pixelOffset: new C.Cartesian2(4, -10),
                disableDepthTestDistance: Number.POSITIVE_INFINITY },
              properties: props }));
          } else if (isNum(r.lat) && isNum(r.lon)) {
            var opts = { name: 'Watch: ' + r.label,
              position: C.Cartesian3.fromDegrees(r.lon, r.lat, 0),
              point: { pixelSize: 9, color: colour, outlineColor: C.Color.BLACK, outlineWidth: 2,
                disableDepthTestDistance: Number.POSITIVE_INFINITY },
              label: { text: 'WATCH ' + r.label.toUpperCase().slice(0, 40),
                font: 'bold 10px monospace', fillColor: colour, outlineColor: C.Color.BLACK,
                outlineWidth: 3, style: C.LabelStyle ? C.LabelStyle.FILL_AND_OUTLINE : undefined,
                pixelOffset: new C.Cartesian2(0, -16),
                disableDepthTestDistance: Number.POSITIVE_INFINITY },
              properties: props };
            if (r.kind === 'event' && isNum(r.radius_km)) {
              opts.ellipse = { semiMajorAxis: r.radius_km * 1000, semiMinorAxis: r.radius_km * 1000,
                material: colour.withAlpha(0.08), outline: true, outlineColor: colour, height: 0 };
            }
            s.entities.push(viewer.entities.add(opts));
          }
        } catch (e) { /* one bad rule does not stop the rest */ }
      });
      if (viewer.scene && viewer.scene.requestRender) viewer.scene.requestRender();
    }

    function flyTo(target) {
      if (!target || !viewer || !viewer.camera || !C) return;
      try {
        if (target.box && C.Rectangle) {
          var b = target.box;
          var pad = Math.max(0.05, (b[2] - b[0]) * 0.15);
          viewer.camera.flyTo({ destination: C.Rectangle.fromDegrees(b[0] - pad, b[1] - pad,
            b[2] + pad, b[3] + pad), duration: 1.5 });
        } else if (target.box) {
          viewer.camera.flyTo({ destination: C.Cartesian3.fromDegrees((target.box[0] +
            target.box[2]) / 2, (target.box[1] + target.box[3]) / 2, 400000), duration: 1.5 });
        } else {
          viewer.camera.flyTo({ destination: C.Cartesian3.fromDegrees(target.lon, target.lat,
            target.height || 60000), duration: 1.5 });
        }
      } catch (e) { /* flying is a nicety */ }
    }

    // ---- painting lists ---------------------------------------------------
    function paintRules() {
      ruleList.textContent = '';
      if (!s.rules.length) {
        ruleList.appendChild(el('div', 'wt-sub', TEXT.noRules));
        return;
      }
      s.rules.forEach(function (r) {
        var item = el('div', 'wt-item' + ((r.inside_count || 0) > 0 ? ' wt-active' : ''));
        var main = el('div', 'wt-main');
        main.appendChild(el('div', 'wt-name', r.label));
        main.appendChild(el('div', 'wt-sub', describeRule(r)));
        (r.inside || []).slice(0, 3).forEach(function (o) {
          main.appendChild(el('div', 'wt-sub', '+ ' + (o.label || o.key)));
        });
        main.title = 'Fly to this rule';
        main.onclick = function () {
          flyTo(ruleFocus(r) || ((r.inside || [])[0] && isNum(r.inside[0].lat) ?
            { lat: r.inside[0].lat, lon: r.inside[0].lon, height: 80000 } : null));
          if (ctx.showInfoCard) {
            try { ctx.showInfoCard({ name: r.label, type: 'watch rule', rows: ruleRows(r) }); }
            catch (e) { /* no card */ }
          }
        };
        var del = el('button', 'wt-del', 'X');
        del.title = 'Remove this rule';
        del.onclick = function () { removeRule(r.id); };
        item.appendChild(main);
        item.appendChild(del);
        ruleList.appendChild(item);
      });
    }

    function paintEvents() {
      eventList.textContent = '';
      if (!s.events.length) {
        eventList.appendChild(el('div', 'wt-sub', 'No alerts yet.'));
        return;
      }
      s.events.slice().reverse().slice(0, LIST_MAX).forEach(function (ev) {
        var cls = ev.transition === 'enter' || ev.transition === 'start' ? 'wt-enter' : 'wt-leave';
        var item = el('div', 'wt-item ' + cls);
        var main = el('div', 'wt-main');
        main.appendChild(el('div', 'wt-name', (VERB[ev.transition] || ev.transition) + ' ' +
          String(ev.time || '').slice(5, 16).replace('T', ' ') + ' UTC'));
        main.appendChild(el('div', 'wt-sub', ev.text || ''));
        main.onclick = function () { openEvent(ev); };
        item.appendChild(main);
        eventList.appendChild(item);
      });
    }

    function paintInfo() {
      var info = s.info || {};
      storageNote.textContent = info.storage_note || '';
      if (info.error) storageNote.textContent += ' ' + info.error;
      limitsNote.textContent = info.limits || '';
      credits.textContent = info.credits ? 'Sources: ' + info.credits : '';
      var problems = [];
      Object.keys(info.sources || {}).forEach(function (k) {
        var src = info.sources[k];
        if (src && src.ok === false) problems.push(k + ': ' + (src.note || 'no answer'));
      });
      sourcesNote.className = problems.length ? 'wt-note wt-error' : 'wt-note';
      sourcesNote.textContent = problems.length ? 'Not answering now: ' + problems.join(' ') : '';
    }

    function paintStatus() {
      if (s.error) { say(s.error, true); return; }
      var parts = [s.rules.length + ' rule' + (s.rules.length === 1 ? '' : 's')];
      var active = s.rules.filter(function (r) { return (r.inside_count || 0) > 0; }).length;
      if (active) parts.push(active + ' with something inside');
      if (s.info && s.info.last_run) parts.push('checked ' + s.info.last_run.slice(11, 16) + ' UTC');
      if (s.permNote) parts.push(s.permNote);
      say(parts.join(', ') + '.');
    }

    // ---- notifications ------------------------------------------------------
    function openEvent(ev) {
      if (isNum(ev.lat) && isNum(ev.lon)) flyTo({ lat: ev.lat, lon: ev.lon, height: 80000 });
      if (ctx.showInfoCard) {
        try { ctx.showInfoCard({ name: notifyTitle(ev), type: 'watch alert', rows: eventRows(ev) }); }
        catch (e) { /* no card */ }
      }
    }

    function plainNotification(title, opts, ev) {
      try {
        var n = new global.Notification(title, opts);
        n.onclick = function () {
          try { if (global.focus) global.focus(); } catch (e) { /* none */ }
          openEvent(ev);
          if (n.close) n.close();
        };
        return true;
      } catch (e) { return false; }
    }

    function show(ev) {
      var title = notifyTitle(ev);
      var opts = { body: ev.text || '', tag: 'sda-watch-' + ev.seq, icon: 'static/icon.svg',
        data: { watch_seq: ev.seq } };
      s.notified++;
      var sw = global.navigator && global.navigator.serviceWorker;
      if (sw && typeof sw.getRegistration === 'function') {
        return Promise.resolve().then(function () { return sw.getRegistration(); })
          .then(function (reg) {
            if (reg && typeof reg.showNotification === 'function') {
              return reg.showNotification(title, opts).then(function () { return 'sw'; });
            }
            return plainNotification(title, opts, ev) ? 'plain' : 'none';
          })
          .catch(function () { return plainNotification(title, opts, ev) ? 'plain' : 'none'; });
      }
      return Promise.resolve(plainNotification(title, opts, ev) ? 'plain' : 'none');
    }

    function announce(fresh) {
      fresh.forEach(function (ev) {
        if (ctx.addIntelItem) {
          try { ctx.addIntelItem('WATCH: ' + (ev.text || '')); } catch (e) { /* none */ }
        }
      });
      if (!s.on || notificationState() !== 'granted' || !fresh.length) return;
      fresh.slice(-NOTIFY_MAX).forEach(show);
      if (fresh.length > NOTIFY_MAX) {
        show({ seq: fresh[fresh.length - 1].seq + 0.5, rule_label: 'several rules',
          transition: 'enter', text: (fresh.length - NOTIFY_MAX) +
          ' more alerts are in the Watch panel.' });
      }
    }

    // ---- server ---------------------------------------------------------
    function getJson(path, opts) {
      return global.fetch(api + path, opts).then(function (r) {
        return r.json().then(function (body) { return { ok: r.ok, status: r.status, body: body }; },
          function () { return { ok: r.ok, status: r.status, body: {} }; });
      });
    }

    function takeRules(body) {
      s.info = body;
      s.rules = Array.isArray(body.rules) ? body.rules : [];
      s.error = '';
      paintRules();
      paintInfo();
      paintStatus();
      drawRules();
    }

    function loadRules() {
      return getJson('/api/watch/rules').then(function (r) {
        if (s.destroyed) return null;
        if (!r.ok) { s.error = TEXT.offline; paintStatus(); return null; }
        takeRules(r.body);
        return r.body;
      }, function () { s.error = TEXT.offline; paintStatus(); return null; });
    }

    function pollEvents() {
      var since = s.lastSeq === null ? 0 : s.lastSeq;
      return getJson('/api/watch/events?since=' + since + '&limit=200').then(function (r) {
        if (s.destroyed || !r.ok) return [];
        var events = Array.isArray(r.body.events) ? r.body.events : [];
        var fresh = newEvents(events, since);
        var first = s.lastSeq === null;
        s.events = mergeEvents(s.events, fresh).slice(-LIST_MAX * 2);
        var top = isNum(r.body.last_seq) ? r.body.last_seq : since;
        fresh.forEach(function (e) { if (e.seq > top) top = e.seq; });
        // A first visit shows past alerts in the list but does not notify them.
        if (!first) announce(fresh);
        var changed = top !== s.lastSeq;
        s.lastSeq = top;
        saveJson(LS_SEQ, top);
        paintEvents();
        if (fresh.length && !first) loadRules();
        return changed ? fresh : [];
      }, function () { return []; });
    }

    function loadHistory() {
      // The list shows recent alerts even on a first visit.
      return getJson('/api/watch/events?since=0&limit=' + LIST_MAX).then(function (r) {
        if (s.destroyed || !r.ok) return;
        s.events = mergeEvents(Array.isArray(r.body.events) ? r.body.events : [], s.events);
        paintEvents();
      }, function () { /* the poll says so */ });
    }

    function addRule() {
      var built = buildRule(kindSel.value, formValues());
      if (built.error) { sayForm(built.error, true); return Promise.resolve(null); }
      addBtn.disabled = true;
      sayForm('Saving...');
      return getJson('/api/watch/rules', { method: 'POST',
        headers: { 'Content-Type': 'application/json' }, body: JSON.stringify(built.rule) })
        .then(function (r) {
          addBtn.disabled = false;
          if (!r.ok) {
            var d = r.body && r.body.detail;
            sayForm(typeof d === 'string' ? d : 'The rule was not saved (' + r.status + ').', true);
            return null;
          }
          sayForm('Saved: ' + r.body.label + '. Checking it now.');
          labelIn.value = '';
          s.polygon = [];
          s.point = null;
          clearDraft();
          paintPick();
          return checkNow().then(function () { return r.body; });
        }, function () {
          addBtn.disabled = false;
          sayForm(TEXT.offline, true);
          return null;
        });
    }

    function removeRule(id) {
      return getJson('/api/watch/rules/' + encodeURIComponent(id), { method: 'DELETE' })
        .then(function () { return loadRules(); }, function () { s.error = TEXT.offline; paintStatus(); });
    }

    function checkNow() {
      checkBtn.disabled = true;
      return getJson('/api/watch/run', { method: 'POST' }).then(function (r) {
        checkBtn.disabled = false;
        if (r.ok) takeRules(r.body);
        return pollEvents();
      }, function () { checkBtn.disabled = false; s.error = TEXT.offline; paintStatus(); });
    }

    function enableClick() {
      if (s.on) {
        s.on = false;
        s.permNote = '';
        saveSettings(); paintButtons(); paintStatus();
        return Promise.resolve(false);
      }
      var N = global.Notification;
      var perm = notificationState();
      if (perm === 'unsupported' || perm === 'denied') {
        s.permNote = permissionText(perm);
        paintStatus();
        return Promise.resolve(false);
      }
      var ask = perm === 'granted' ? Promise.resolve('granted') : new Promise(function (resolve) {
        var r = N.requestPermission(resolve);
        if (r && typeof r.then === 'function') r.then(resolve, function () { resolve('default'); });
      });
      return ask.then(function (result) {
        s.on = result === 'granted';
        s.permNote = permissionText(result);
        saveSettings(); paintButtons(); paintStatus();
        return s.on;
      });
    }

    enableBtn.onclick = enableClick;
    checkBtn.onclick = checkNow;
    showBtn.onclick = function () {
      s.show = !s.show;
      saveSettings(); paintButtons(); drawRules();
    };
    kindSel.onchange = function () {
      saveSettings();
      s.polygon = [];
      s.point = null;
      clearDraft();
      sayForm('');
      buildForm();
    };
    addBtn.onclick = addRule;

    buildForm();
    paintButtons();
    paintEvents();
    if (s.on && notificationState() !== 'granted') {
      s.permNote = permissionText(notificationState());
    }
    say('Loading rules...');
    var ready = Promise.all([loadRules(), loadHistory()]).then(function () { return pollEvents(); });
    s.timers.push(global.setInterval(pollEvents, EVENTS_MS));
    s.timers.push(global.setInterval(loadRules, RULES_MS));

    return {
      ready: ready,
      destroy: function () {
        s.destroyed = true;
        s.timers.forEach(function (t) { global.clearInterval(t); });
        stopPicking();
        clearDraft();
        clearRules();
        mount.textContent = '';
      },
      state: function () {
        return { on: s.on, show: s.show, lastSeq: s.lastSeq, rules: s.rules.length,
          events: s.events.length, notified: s.notified, entities: s.entities.length,
          polygon: s.polygon.slice(), point: s.point, error: s.error };
      },
      setShow: function (on) { s.show = on !== false; saveSettings(); paintButtons(); drawRules(); },
      setKind: function (k) { kindSel.value = k; kindSel.onchange(); },
      setPolygon: function (p) { s.polygon = p; paintPick(); drawDraft(); },
      setPoint: function (p) { s.point = p; paintPick(); drawDraft(); },
      form: function () { return f; },
      add: addRule,
      enable: enableClick,
      poll: pollEvents,
      check: checkNow,
      remove: removeRule,
      entities: function () { return s.entities.slice(); },
      formNote: function () { return formNote.textContent; }
    };
  }

  function setEnabled(on) {
    if (current && current.setShow) current.setShow(on);
  }

  global.SDAWatch = {
    init: init,
    setEnabled: setEnabled,
    rectPolygon: rectPolygon,
    buildRule: buildRule,
    describeRule: describeRule,
    newEvents: newEvents,
    mergeEvents: mergeEvents,
    notifyTitle: notifyTitle,
    eventRows: eventRows,
    ruleRows: ruleRows,
    ruleFocus: ruleFocus,
    permissionText: permissionText,
    TEXT: TEXT
  };
})(typeof window !== 'undefined' ? window : this);
