// Site watch for the WorldView globe: which imaging satellites see a place.
//
// Pick a place (the point under the crosshair, or typed coordinates) and the panel
// asks POST /api/site-watch (sda.routes.sitewatch) for every pass of Landsat 8 and 9,
// Sentinel-2A/B/C, Terra and Aqua (MODIS) and Suomi NPP, NOAA-20 and NOAA-21 (VIIRS)
// in the window: when, how close the ground track comes, whether the place is inside
// the swath or only at its edge, and whether it is daylight there. All the orbital
// work is on the server; this file builds the request and draws the answer.
//
// A daylight, in-swath pass on a day NASA GIBS already holds offers "NASA imagery for
// <date>", which calls SDANasaImagery.showDate(date, layer): the MODIS or VIIRS layer
// of that very satellite where GIBS has one (Terra, Aqua, Suomi NPP, NOAA-20), else
// MODIS Terra true colour of that day.
//
// The place is one Entity on the globe; clicking it says what it is and how many
// passes were found. Text is only ever set with textContent.
//
// Ideas, no code: "alerts for passes or imagery over a watched site" from worldmonitor
// (AGPL, ideas only); swath widths cross checked against gods-eye-view's imaging
// sensor pack (MIT).

(function (global) {
  'use strict';

  var STYLE_ID = 'sitewatch-style';
  var MARKER_COLOR = '#4fc3f7';
  var DAY_MS = 86400000;
  var MAX_START_OFFSET_MS = 6.5 * DAY_MS;  // the route allows 7 days either side of now
  var WINDOWS = [
    { id: 'next24', label: 'Next 24 h', hours: 24, back: 0 },
    { id: 'next48', label: 'Next 48 h', hours: 48, back: 0 },
    { id: 'next72', label: 'Next 72 h', hours: 72, back: 0 },
    { id: 'past48', label: 'Past 48 h', hours: 48, back: 48 }
  ];
  var DEFAULT_WINDOW = 'next48';

  // NORAD id -> the SDANasaImagery layer drawn from that satellite's own imager.
  var GIBS_LAYERS = {
    25994: 'modis_terra',
    27424: 'modis_aqua',
    37849: 'viirs_snpp',
    43013: 'viirs_noaa20'
  };
  var DEFAULT_GIBS_LAYER = 'modis_terra';

  var CREDIT = 'Orbits: SGP4 on the loaded TLE catalog (CelesTrak or its fallbacks). ' +
    'Swaths: published widths from USGS (Landsat OLI), ESA (Sentinel-2 MSI), NASA (MODIS) ' +
    'and NOAA (VIIRS). Imagery: NASA GIBS.';

  // ---------------------------------------------------------------------
  // Pure helpers (exported for tests/test_globe_sitewatch.py)
  // ---------------------------------------------------------------------

  function parseNumber(value) {
    if (typeof value === 'number') return isFinite(value) ? value : NaN;
    if (typeof value !== 'string') return NaN;
    var text = value.replace(/^\s+|\s+$/g, '');
    if (!/^[+-]?(\d+\.?\d*|\.\d+)$/.test(text)) return NaN;
    return parseFloat(text);
  }

  function round(x, digits) {
    var f = Math.pow(10, digits);
    return Math.round(x * f) / f;
  }

  // { ok: true, lat, lon } or { ok: false, error }. Longitude is wrapped into
  // -180..180 so a point read off a spun globe is still accepted.
  function validateSite(raw) {
    var r = raw || {};
    var lat = parseNumber(r.lat);
    if (isNaN(lat)) return { ok: false, error: 'Enter the latitude as a number of degrees.' };
    if (lat < -90 || lat > 90) {
      return { ok: false, error: 'Latitude must be between -90 and 90 degrees.' };
    }
    var lon = parseNumber(r.lon);
    if (isNaN(lon)) return { ok: false, error: 'Enter the longitude as a number of degrees.' };
    if (lon < -360 || lon > 360) {
      return { ok: false, error: 'Longitude must be between -360 and 360 degrees.' };
    }
    var wrapped = ((lon + 180) % 360 + 360) % 360 - 180;
    if (wrapped === -180 && lon > 0) wrapped = 180;
    return { ok: true, lat: round(lat, 4), lon: round(wrapped, 4) };
  }

  function windowById(id) {
    for (var i = 0; i < WINDOWS.length; i++) if (WINDOWS[i].id === id) return WINDOWS[i];
    return null;
  }

  // The POST body. The window starts at the simulation clock when that is within
  // the route's 7 days of now, else at now. `nowMs` and `simMs` are epoch ms.
  function buildRequest(site, windowId, nowMs, simMs) {
    var w = windowById(windowId) || windowById(DEFAULT_WINDOW);
    var base = (typeof simMs === 'number' && isFinite(simMs) &&
      Math.abs(simMs - nowMs) <= MAX_START_OFFSET_MS) ? simMs : nowMs;
    var start = base - w.back * 3600000;
    if (Math.abs(start - nowMs) > MAX_START_OFFSET_MS) start = nowMs - w.back * 3600000;
    return { lat: site.lat, lon: site.lon, hours: w.hours,
             start: new Date(start).toISOString() };
  }

  function isoDay(ms) {
    if (typeof ms !== 'number' || !isFinite(ms)) return null;
    var d = new Date(ms);
    if (isNaN(d.getTime())) return null;
    return d.toISOString().slice(0, 10);
  }

  // epoch ms -> '24 Nov 19:04 UTC'
  var MONTHS = ['Jan', 'Feb', 'Mar', 'Apr', 'May', 'Jun', 'Jul', 'Aug', 'Sep', 'Oct', 'Nov',
    'Dec'];
  function utcText(ms) {
    var d = new Date(ms);
    if (isNaN(d.getTime())) return '--';
    function two(n) { return (n < 10 ? '0' : '') + n; }
    return d.getUTCDate() + ' ' + MONTHS[d.getUTCMonth()] + ' ' + two(d.getUTCHours()) + ':' +
      two(d.getUTCMinutes()) + ' UTC';
  }

  function layerFor(noradId) {
    return GIBS_LAYERS[noradId] || DEFAULT_GIBS_LAYER;
  }

  function str(v, max) {
    if (v == null) return '';
    var s = String(v);
    return s.length > max ? s.slice(0, max) : s;
  }

  // Display rows from the route's answer. `nowMs` decides which daylight in-swath
  // passes already have a GIBS day (the newest day GIBS holds is yesterday, UTC).
  function passRows(body, nowMs) {
    var passes = body && Array.isArray(body.passes) ? body.passes : [];
    var newest = isoDay(nowMs - DAY_MS);
    var rows = [];
    passes.forEach(function (p) {
      if (!p || typeof p !== 'object') return;
      var ms = Date.parse(p.time);
      if (!isFinite(ms)) return;
      var dist = Number(p.ground_distance_km);
      var norad = Number(p.norad_id);
      var day = isoDay(ms);
      var inSwath = p.in_swath === true;
      var daylight = p.daylight === true;
      var imageryDay = null;
      var imageryLater = null;
      if (inSwath && daylight) {
        if (newest && day <= newest) imageryDay = day;
        else imageryLater = day;
      }
      rows.push({
        noradId: isFinite(norad) && norad > 0 ? norad : null,
        name: str(p.name, 40) || ('NORAD ' + str(p.norad_id, 12)),
        instrument: str(p.instrument, 20),
        timeMs: ms,
        when: utcText(ms),
        solar: /^\d{2}:\d{2}$/.test(p.local_solar_time) ? p.local_solar_time : null,
        distance: isFinite(dist) && p.ground_distance_km !== null
          ? Math.round(dist) + ' km' : '--',
        inSwath: inSwath,
        swathLabel: inSwath ? 'in swath' : 'edge',
        daylight: daylight,
        light: daylight ? 'daylight' : 'dark',
        imageryDay: imageryDay,
        imageryLater: imageryLater,
        imageryLayer: layerFor(norad)
      });
    });
    rows.sort(function (a, b) { return a.timeMs - b.timeMs; });
    return rows;
  }

  function describeError(status, body) {
    var detail = body && body.detail;
    if (typeof detail === 'string' && detail) return str(detail, 200);
    if (status === 0) return 'The server did not answer; site watch needs the live server.';
    if (status === 422) return 'The server refused that place or window.';
    if (status === 429) return 'Too many requests; try again in a minute.';
    return 'Site watch failed (HTTP ' + status + ').';
  }

  function summaryLine(body, rows) {
    var msg = body && typeof body.message === 'string' ? str(body.message, 240) : '';
    return msg || (rows.length + ' passes.');
  }

  // ---------------------------------------------------------------------
  // Page
  // ---------------------------------------------------------------------

  var CSS = [
    '.sitewatch-row { display: flex; align-items: center; gap: 6px; padding: 2px 0;',
    '  font-size: 10px; }',
    '.sitewatch-row label { flex: 0 0 36px; font-size: 9px; letter-spacing: 1px;',
    '  color: var(--hud-dim, #a5abb3); }',
    '.sitewatch-row input, .sitewatch-row select { flex: 1; min-width: 0;',
    '  background: rgba(138,180,248,0.05); border: 1px solid rgba(138,180,248,0.15);',
    '  color: var(--hud-color, #8ab4f8); padding: 3px 5px; font-size: 10px;',
    '  font-family: inherit; border-radius: 2px; outline: none; }',
    '.sitewatch-buttons { display: grid; grid-template-columns: 1fr 1fr; gap: 4px;',
    '  margin: 6px 0 4px; }',
    '.sitewatch-intro, .sitewatch-status, .sitewatch-head { font-size: 10px; margin-top: 6px; }',
    '.sitewatch-error { color: #ff8800; }',
    '.sitewatch-credit, .sitewatch-note, .sitewatch-missing { font-size: 9px; margin-top: 4px;',
    '  color: var(--hud-dim, #a5abb3); }',
    '.sitewatch-list { margin-top: 6px; max-height: 340px; overflow-y: auto;',
    '  scrollbar-width: thin; scrollbar-color: rgba(138,180,248,0.3) transparent; }',
    '.sitewatch-pass { padding: 5px 0; border-top: 1px solid rgba(138,180,248,0.08);',
    '  font-size: 10px; }',
    '.sitewatch-pass-head { display: flex; justify-content: space-between; gap: 6px; }',
    '.sitewatch-sat { background: none; border: none; padding: 0; color: inherit;',
    '  font: inherit; font-weight: 600; cursor: pointer; text-align: left; }',
    '.sitewatch-sat:hover { text-decoration: underline; }',
    '.sitewatch-tag { font-size: 9px; letter-spacing: 1px; padding: 0 4px;',
    '  border: 1px solid rgba(138,180,248,0.3); border-radius: 2px; }',
    '.sitewatch-in { color: #7CFC9A; border-color: rgba(124,252,154,0.5); }',
    '.sitewatch-edge { color: var(--hud-dim, #a5abb3); }',
    '.sitewatch-detail { font-size: 9px; color: var(--hud-dim, #a5abb3); margin-top: 1px; }',
    '.sitewatch-img { margin-top: 3px; font-size: 9px; padding: 2px 6px; }',
    '.sitewatch-later { margin-top: 2px; font-size: 9px; color: var(--hud-dim, #a5abb3); }'
  ].join('\n');

  function el(tag, className, content) {
    var node = global.document.createElement(tag);
    if (className) node.className = className;
    if (content != null) node.textContent = content;
    return node;
  }

  function injectStyle() {
    var doc = global.document;
    if (doc.getElementById(STYLE_ID)) return;
    var style = el('style', '', CSS);
    style.id = STYLE_ID;
    (doc.head || doc.body).appendChild(style);
  }

  function radToDeg(r) { return r * 180 / Math.PI; }

  function createModule(ctx) {
    var mount = ctx.mount;
    var api = String(ctx.api || '');
    var m = { marker: null, token: 0, enabled: true, last: null, rows: [] };
    injectStyle();

    var panel = el('div', 'panel collapsed');
    panel.appendChild(el('h3', '', 'SITE WATCH'));
    var body = el('div', 'panel-body');
    panel.appendChild(body);
    mount.appendChild(panel);
    m.panel = panel;

    body.appendChild(el('div', 'sitewatch-intro',
      'Which imaging satellites (Landsat, Sentinel-2, MODIS, VIIRS) pass over a place, ' +
      'and whether it falls inside their swath.'));

    if (ctx.isStatic) {
      body.appendChild(el('div', 'sitewatch-status',
        'Site watch needs the live server; it is not available in the static demo.'));
      m.api = { destroy: function () { mount.textContent = ''; } };
      return m;
    }

    function field(label, name, placeholder) {
      var row = el('div', 'sitewatch-row');
      var lab = el('label', '', label);
      var input = el('input', '');
      input.id = 'sitewatch-' + name;
      lab.htmlFor = input.id;
      input.type = 'text';
      input.placeholder = placeholder;
      input.setAttribute('inputmode', 'decimal');
      input.setAttribute('autocomplete', 'off');
      input.setAttribute('aria-label', name);
      row.appendChild(lab);
      row.appendChild(input);
      body.appendChild(row);
      return input;
    }

    var latIn = field('LAT', 'latitude', 'deg north');
    var lonIn = field('LON', 'longitude', 'deg east');
    var winRow = el('div', 'sitewatch-row');
    var winLab = el('label', '', 'SPAN');
    var winSel = el('select', 'sitewatch-window');
    winSel.id = 'sitewatch-window';
    winLab.htmlFor = winSel.id;
    WINDOWS.forEach(function (w) {
      var o = el('option', '', w.label);
      o.value = w.id;
      winSel.appendChild(o);
    });
    winSel.value = DEFAULT_WINDOW;
    winRow.appendChild(winLab);
    winRow.appendChild(winSel);
    body.appendChild(winRow);

    var buttons = el('div', 'sitewatch-buttons');
    var crossBtn = el('button', 'mode-btn sitewatch-cross',
      'Watch the point under the crosshair');
    var goBtn = el('button', 'mode-btn sitewatch-go', 'Watch these coordinates');
    buttons.appendChild(crossBtn);
    buttons.appendChild(goBtn);
    body.appendChild(buttons);

    var status = el('div', 'sitewatch-status');
    var list = el('div', 'sitewatch-list');
    var noteEl = el('div', 'sitewatch-note');
    body.appendChild(status);
    body.appendChild(list);
    body.appendChild(noteEl);
    body.appendChild(el('div', 'sitewatch-credit', CREDIT));

    function say(text, isError) {
      status.className = isError ? 'sitewatch-status sitewatch-error' : 'sitewatch-status';
      status.textContent = text || '';
    }

    function feed(text) {
      try { if (typeof ctx.addIntelItem === 'function') ctx.addIntelItem(text); } catch (e) {
        /* keep going */
      }
    }

    function simMs() {
      try {
        if (typeof ctx.simNow === 'function') {
          var d = ctx.simNow();
          var t = d && typeof d.getTime === 'function' ? d.getTime() : NaN;
          if (isFinite(t)) return t;
        }
      } catch (e) { /* fall through */ }
      return NaN;
    }

    // The point under the middle of the screen, or the camera's own sub-point when
    // the middle of the screen is sky.
    function viewCenter() {
      var viewer = ctx.viewer;
      var C = global.Cesium;
      if (!viewer || !viewer.camera || !C) return null;
      try {
        var canvas = viewer.scene.canvas;
        var hit = viewer.camera.pickEllipsoid(
          new C.Cartesian2(canvas.clientWidth / 2, canvas.clientHeight / 2),
          viewer.scene.globe.ellipsoid);
        if (hit) {
          var c = C.Cartographic.fromCartesian(hit);
          return { lat: radToDeg(c.latitude), lon: radToDeg(c.longitude) };
        }
      } catch (e) { /* fall through to the camera position */ }
      var p = viewer.camera.positionCartographic;
      return p ? { lat: radToDeg(p.latitude), lon: radToDeg(p.longitude) } : null;
    }

    function removeMarker() {
      if (!m.marker) return;
      try { ctx.viewer.entities.remove(m.marker); } catch (e) { /* gone with the viewer */ }
      m.marker = null;
    }

    function markerRows(site, rows, answer) {
      var inside = rows.filter(function (r) { return r.inSwath; });
      var out = [
        ['PLACE', site.lat.toFixed(3) + ', ' + site.lon.toFixed(3)],
        ['WINDOW', answer && answer.site ? str(answer.site.start, 20) + ' + ' +
          str(answer.site.hours, 6) + ' h' : '--'],
        ['PASSES', String(rows.length)],
        ['IN SWATH', String(inside.length)]
      ];
      if (inside[0]) out.push(['FIRST IN SWATH', inside[0].name + ', ' + inside[0].when]);
      out.push(['SOURCE', 'Site watch: SGP4 passes of Landsat, Sentinel-2, MODIS, VIIRS']);
      return out;
    }

    function placeMarker(site, rows, answer) {
      removeMarker();
      var viewer = ctx.viewer;
      var C = global.Cesium;
      if (!viewer || !viewer.entities || !C) return;
      try {
        var colour = C.Color.fromCssColorString(MARKER_COLOR);
        m.marker = viewer.entities.add({
          name: 'Site watch ' + site.lat.toFixed(3) + ', ' + site.lon.toFixed(3),
          position: C.Cartesian3.fromDegrees(site.lon, site.lat, 0),
          show: m.enabled,
          point: { pixelSize: 10, color: colour, outlineColor: C.Color.BLACK,
            outlineWidth: 2, disableDepthTestDistance: Number.POSITIVE_INFINITY },
          label: { text: 'SITE WATCH', font: 'bold 11px monospace', fillColor: colour,
            outlineColor: C.Color.BLACK, outlineWidth: 3,
            style: C.LabelStyle ? C.LabelStyle.FILL_AND_OUTLINE : undefined,
            pixelOffset: new C.Cartesian2(0, -16),
            disableDepthTestDistance: Number.POSITIVE_INFINITY },
          properties: { type: 'site watch', detail_rows: markerRows(site, rows, answer) }
        });
      } catch (e) {
        m.marker = null;
      }
    }

    function showImagery(row) {
      var mod = global.SDANasaImagery;
      if (!mod || typeof mod.showDate !== 'function') {
        say('The NASA imagery module is not loaded on this page.', true);
        return null;
      }
      var shown = mod.showDate(row.imageryDay, row.imageryLayer);
      if (!shown) {
        say('NASA GIBS has no imagery for ' + row.imageryDay + '.', true);
        return null;
      }
      say('NASA imagery for ' + shown + ' is on the globe (see the NASA imagery panel).');
      return shown;
    }

    function passBlock(row) {
      var block = el('div', 'sitewatch-pass');
      var head = el('div', 'sitewatch-pass-head');
      var sat = el('button', 'sitewatch-sat', row.name + ' ' + row.instrument);
      sat.title = 'Select this satellite on the globe';
      sat.addEventListener('click', function () {
        try {
          if (row.noradId && typeof ctx.selectSatellite === 'function') {
            ctx.selectSatellite(row.noradId);
          }
        } catch (e) { /* keep the panel */ }
      });
      head.appendChild(sat);
      head.appendChild(el('span', 'sitewatch-tag ' +
        (row.inSwath ? 'sitewatch-in' : 'sitewatch-edge'), row.swathLabel));
      block.appendChild(head);
      var parts = [row.when];
      if (row.solar) parts.push(row.solar + ' local solar');
      parts.push(row.distance + ' from the track');
      parts.push(row.light);
      block.appendChild(el('div', 'sitewatch-detail', parts.join(', ')));
      if (row.imageryDay) {
        var b = el('button', 'mode-btn sitewatch-img', 'NASA imagery for ' + row.imageryDay);
        b.addEventListener('click', function () { showImagery(row); });
        block.appendChild(b);
      } else if (row.imageryLater) {
        block.appendChild(el('div', 'sitewatch-later',
          'NASA daily imagery for ' + row.imageryLater + ' arrives the day after.'));
      }
      return block;
    }

    function render(site, answer) {
      var rows = passRows(answer, Date.now());
      m.rows = rows;
      list.textContent = '';
      list.appendChild(el('div', 'sitewatch-head', summaryLine(answer, rows)));
      rows.forEach(function (r) { list.appendChild(passBlock(r)); });
      var missing = answer && Array.isArray(answer.missing) ? answer.missing : [];
      if (missing.length) {
        list.appendChild(el('div', 'sitewatch-missing', 'Not in the loaded catalog: ' +
          missing.map(function (n) { return str(n, 30); }).join(', ') + '.'));
      }
      noteEl.textContent = answer && typeof answer.note === 'string'
        ? str(answer.note, 400) : '';
      placeMarker(site, rows, answer);
      return rows;
    }

    function post(payload) {
      var req;
      try {
        req = global.fetch(api + '/api/site-watch', {
          method: 'POST', headers: { 'Content-Type': 'application/json' },
          body: JSON.stringify(payload)
        });
      } catch (e) {
        return Promise.resolve({ ok: false, status: 0, body: null });
      }
      return Promise.resolve(req).then(function (resp) {
        return resp.json().then(
          function (d) { return { ok: resp.ok, status: resp.status, body: d }; },
          function () { return { ok: resp.ok, status: resp.status, body: null }; });
      }, function () { return { ok: false, status: 0, body: null }; });
    }

    function run() {
      m.token += 1;
      var token = m.token;
      var checked = validateSite({ lat: latIn.value, lon: lonIn.value });
      if (!checked.ok) {
        say(checked.error, true);
        return Promise.resolve(null);
      }
      var payload = buildRequest(checked, winSel.value, Date.now(), simMs());
      say('Finding imaging passes...');
      list.textContent = '';
      return post(payload).then(function (res) {
        if (token !== m.token) return null;
        if (!res.ok) {
          say(describeError(res.status, res.body), true);
          return null;
        }
        m.last = res.body;
        var rows = render(checked, res.body);
        say('');
        var inside = rows.filter(function (r) { return r.inSwath; }).length;
        feed('SITE WATCH ' + checked.lat.toFixed(2) + ', ' + checked.lon.toFixed(2) + ': ' +
          rows.length + ' imaging passes, ' + inside + ' in swath');
        return rows;
      }).then(null, function () {
        if (token === m.token) say('Site watch hit an error.', true);
        return null;
      });
    }

    function watchCrosshair() {
      var p = viewCenter();
      if (!p || !isFinite(p.lat) || !isFinite(p.lon)) {
        say('Could not read the point under the crosshair.', true);
        return Promise.resolve(null);
      }
      latIn.value = p.lat.toFixed(4);
      lonIn.value = p.lon.toFixed(4);
      return run();
    }

    function watch(lat, lon) {
      latIn.value = String(lat);
      lonIn.value = String(lon);
      return run();
    }

    crossBtn.addEventListener('click', function () { watchCrosshair(); });
    goBtn.addEventListener('click', function () { run(); });
    // Typing must not reach the page's single-key shortcuts; Enter runs the query.
    [latIn, lonIn].forEach(function (input) {
      input.addEventListener('keydown', function (e) {
        if (e && typeof e.stopPropagation === 'function') e.stopPropagation();
        if (e && e.key === 'Enter') run();
      });
      input.addEventListener('keyup', function (e) {
        if (e && typeof e.stopPropagation === 'function') e.stopPropagation();
      });
    });

    function setEnabled(on) {
      m.enabled = !!on;
      if (m.marker) m.marker.show = m.enabled;
    }

    function destroy() {
      m.token += 1;
      removeMarker();
      mount.textContent = '';
    }

    m.api = {
      run: run, watch: watch, watchCrosshair: watchCrosshair, setEnabled: setEnabled,
      destroy: destroy, showImagery: showImagery,
      rows: function () { return m.rows.slice(); },
      marker: function () { return m.marker; }
    };
    return m;
  }

  var current = null;

  function init(ctx) {
    try {
      if (!ctx || !ctx.mount || !global.document) return false;
      if (current && current.api) current.api.destroy();
      current = createModule(ctx);
      return true;
    } catch (e) {
      return false;
    }
  }

  function call(name) {
    return function (a, b) {
      return current && current.api && current.api[name] ? current.api[name](a, b) : undefined;
    };
  }

  global.SDASiteWatch = {
    init: init,
    setEnabled: call('setEnabled'),
    run: call('run'),
    watch: call('watch'),
    watchCrosshair: call('watchCrosshair'),
    rows: function () { return current && current.api && current.api.rows ? current.api.rows()
      : []; },
    marker: function () { return current && current.api && current.api.marker
      ? current.api.marker() : null; },
    WINDOWS: WINDOWS,
    GIBS_LAYERS: GIBS_LAYERS,
    validateSite: validateSite,
    buildRequest: buildRequest,
    passRows: passRows,
    layerFor: layerFor,
    utcText: utcText,
    describeError: describeError
  };
})(typeof window !== 'undefined' ? window : this);
