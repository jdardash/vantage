// Areas of interest and their digest on the WorldView globe.
//
// An area of interest is a watch area (static/js/watch.js, sda/watch.py) marked
// IN DIGEST. For each one the server (GET /api/digest?format=json&since=, in
// sda/digest.py) lists what happened since a moment: conflict events, earthquakes,
// fires, internet outages and weather warnings inside it; military, emergency and
// sanctioned aircraft and ships that entered it (from the watch log); and the
// change in the instability heuristic of each country it touches.
//
// The panel opens on "since your last visit": the time of the previous visit is
// kept in localStorage, and a reload within 30 minutes counts as the same visit.
// The visit is only recorded once a digest has been shown, so a page load that
// never opens the panel does not hide anything.
//
// Nothing is sent anywhere. OPEN PAGE opens the same digest as a page, SAVE FILE
// writes digest-YYYY-MM-DD.md to SDA_DIGEST_DIR on the server's machine.
//
// Every area drawn says what it is when clicked (properties.type 'area of
// interest' and detail_rows); items in the list fly to where they happened and
// open a card. Pure helpers are exported for tests/test_globe_digest.py. Text is
// only ever set with textContent.

(function (global) {
  'use strict';

  var STYLE_ID = 'sda-digest-style';
  var LS_VISIT = 'sda.digest.visit';
  var LS_SETTINGS = 'sda.digest.settings';
  var SESSION_MS = 30 * 60 * 1000;
  var DAY_MS = 24 * 3600 * 1000;
  var REFRESH_MS = 10 * 60 * 1000;
  var LIST_MAX = 60;
  var COLOR = '#7fd3ff';

  var WINDOWS = [['visit', 'Since your last visit'], ['24h', 'Last 24 hours'],
    ['7d', 'Last 7 days']];
  var FILTERS = [['military', 'Military aircraft entering'],
    ['emergency', 'Emergency squawks entering'], ['sanctioned', 'Sanctioned ships entering'],
    ['any', 'Any aircraft or ship entering']];
  var COUNTS = [
    ['conflict', 'Conflict'], ['earthquake', 'Quakes'], ['fire', 'Fires'],
    ['outage', 'Outages'], ['weather', 'Warnings'], ['military', 'Military'],
    ['emergency', 'Emergency'], ['sanctioned', 'Sanctioned'], ['aircraft', 'Aircraft'],
    ['vessels', 'Ships']
  ];
  var SOURCE_NAMES = {
    conflict: 'Conflict event', earthquake: 'Earthquake', fire: 'Fire',
    outage: 'Internet outage', weather: 'Weather warning', military: 'Military aircraft',
    emergency: 'Emergency squawk', sanctioned: 'Sanctioned ship', aircraft: 'Aircraft',
    vessels: 'Ship'
  };

  var TEXT = {
    staticDemo: 'The digest needs the live server; it is not available in the static demo.',
    local: 'Kept on this machine. Nothing is emailed or posted.',
    noAreas: 'No areas of interest yet. Tick IN DIGEST on a watch area below, or add the ' +
      'current view.',
    noWatchAreas: 'No watch areas yet. Add the current view, or draw one in the Watch panel.',
    offline: 'The server did not answer; press REFRESH to try again.',
    loading: 'Reading the feeds...',
    nothing: 'Nothing in this window.'
  };

  // ---------------------------------------------------------------------
  // Pure helpers
  // ---------------------------------------------------------------------

  function isNum(v) { return typeof v === 'number' && isFinite(v); }

  // The window for "since your last visit", and what to store for next time.
  function visitWindow(stored, nowMs) {
    var cur = stored && isNum(stored.current) ? stored.current : null;
    var prev = stored && isNum(stored.prev) ? stored.prev : null;
    if (cur === null) return { since: null, store: { prev: null, current: nowMs } };
    if (nowMs - cur < SESSION_MS) return { since: prev, store: { prev: prev, current: nowMs } };
    return { since: cur, store: { prev: cur, current: nowMs } };
  }

  function sinceFor(choice, visitSince, nowMs) {
    if (choice === '7d') return nowMs - 7 * DAY_MS;
    if (choice === 'visit' && isNum(visitSince)) return Math.max(visitSince, nowMs - 90 * DAY_MS);
    return nowMs - DAY_MS;
  }

  function isoMinute(ms) {
    return new Date(ms).toISOString().slice(0, 16).replace('T', ' ') + ' UTC';
  }

  function agoText(ms, nowMs) {
    var h = (nowMs - ms) / 3600000;
    if (h < 1) return Math.max(1, Math.round(h * 60)) + ' min ago';
    if (h < 48) return Math.round(h) + ' h ago';
    return Math.round(h / 24) + ' days ago';
  }

  function windowText(choice, visitSince, sinceMs, nowMs) {
    var when = isoMinute(sinceMs) + ', ' + agoText(sinceMs, nowMs);
    if (choice === 'visit') {
      return isNum(visitSince) ? 'Since your last visit (' + when + ')'
        : 'First visit: the last 24 hours (' + when + ')';
    }
    return 'Since ' + when;
  }

  function countChips(counts) {
    var out = [];
    COUNTS.forEach(function (c) {
      var n = counts && isNum(counts[c[0]]) ? counts[c[0]] : 0;
      if (n > 0) out.push([c[0], c[1], n]);
    });
    return out;
  }

  function digestUrl(api, sinceMs, format, area) {
    var q = 'since=' + encodeURIComponent(new Date(sinceMs).toISOString().slice(0, 19) + 'Z');
    if (format) q += '&format=' + format;
    if (area) q += '&area=' + encodeURIComponent(area);
    return (api || '') + '/api/digest?' + q;
  }

  function rectPolygon(w, s, e, n) {
    function r(v) { return Math.round(v * 1e5) / 1e5; }
    return [[r(w), r(s)], [r(e), r(s)], [r(e), r(n)], [r(w), r(n)]];
  }

  function itemRows(item, areaLabel) {
    var rows = [['WHAT', SOURCE_NAMES[item.source] || item.source]];
    if (item.time) rows.push(['WHEN', item.time]);
    else if (item.lasting) rows.push(['WHEN', 'ongoing']);
    if (item.detail) rows.push(['NOTE', item.detail]);
    if (item.lasting && item.new === true) rows.push(['STATUS', 'new since the last reading']);
    rows.push(['AREA', areaLabel || '']);
    if (isNum(item.lat) && isNum(item.lon)) {
      rows.push(['POSITION', item.lat.toFixed(4) + ', ' + item.lon.toFixed(4)]);
    }
    if (item.url) rows.push(['SOURCE', item.url]);
    return rows;
  }

  function areaRows(a) {
    var rows = [['TYPE', 'area of interest (a watch area marked IN DIGEST)']];
    if (a.counts) {
      var chips = countChips(a.counts).map(function (c) { return c[1] + ' ' + c[2]; });
      rows.push(['IN WINDOW', chips.length ? chips.join(', ') : 'nothing']);
    }
    rows.push(['POINTS', String((a.polygon || []).length)]);
    return rows;
  }

  // ---------------------------------------------------------------------
  // DOM helpers
  // ---------------------------------------------------------------------

  var CSS = [
    '.dg-row { display: flex; align-items: center; gap: 6px; padding: 2px 0; font-size: 10px; }',
    '.dg-row label { flex: 0 0 52px; font-size: 9px; letter-spacing: 1px;',
    '  color: var(--hud-dim, #7a5500); }',
    '.dg-row input, .dg-row select { flex: 1 1 auto; min-width: 0;',
    '  background: rgba(255,176,0,0.05); border: 1px solid rgba(255,176,0,0.15);',
    '  color: var(--hud-color, #ffb000); padding: 3px 5px; font-size: 10px;',
    '  font-family: inherit; border-radius: 2px; outline: none; }',
    '.dg-buttons { display: grid; grid-template-columns: 1fr 1fr 1fr; gap: 4px; margin: 6px 0; }',
    '.dg-status { font-size: 10px; margin-top: 4px; color: var(--hud-color, #ffb000); }',
    '.dg-error { color: #ff8800; }',
    '.dg-note, .dg-source { font-size: 9px; margin-top: 4px; line-height: 1.4;',
    '  color: var(--hud-dim, #7a5500); }',
    '.dg-head { font-size: 9px; letter-spacing: 1px; margin-top: 8px;',
    '  color: var(--hud-dim, #7a5500); border-top: 1px solid rgba(255,176,0,0.12);',
    '  padding-top: 4px; }',
    '.dg-area { font-size: 11px; font-weight: 600; margin-top: 6px; color: ' + COLOR + '; }',
    '.dg-chips { display: flex; flex-wrap: wrap; gap: 3px; margin: 3px 0; }',
    '.dg-chip { font-size: 9px; padding: 1px 5px; border: 1px solid rgba(127,211,255,0.35);',
    '  border-radius: 2px; color: ' + COLOR + '; }',
    '.dg-list { max-height: 240px; overflow-y: auto; scrollbar-width: thin; }',
    '.dg-item { padding: 3px 0; border-top: 1px solid rgba(255,176,0,0.06); cursor: pointer; }',
    '.dg-item:hover .dg-name { text-decoration: underline; }',
    '.dg-name { font-size: 10px; word-break: break-word; }',
    '.dg-sub { font-size: 9px; color: var(--hud-dim, #7a5500); }',
    '.dg-new { color: #4dd27a; }',
    '.dg-change { font-size: 10px; padding: 1px 0; }',
    '.dg-areaitem { display: flex; gap: 6px; align-items: center; font-size: 10px; padding: 2px 0; }',
    '.dg-areaitem span { flex: 1 1 auto; min-width: 0; word-break: break-word; }'
  ].join('\n');

  function el(tag, className, content) {
    var node = global.document.createElement(tag);
    if (className) node.className = className;
    if (content != null) node.textContent = content;
    return node;
  }

  function injectStyle() {
    var doc = global.document;
    if (!doc || (doc.getElementById && doc.getElementById(STYLE_ID))) return;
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

  function select(options, value) {
    var sel = el('select');
    options.forEach(function (o) {
      var opt = el('option', '', o[1]);
      opt.value = o[0];
      sel.appendChild(opt);
    });
    sel.value = value;
    return sel;
  }

  function row(label, control) {
    var r = el('div', 'dg-row');
    r.appendChild(el('label', '', label));
    r.appendChild(control);
    return r;
  }

  function detailOf(res) {
    return res.json().then(function (j) {
      return j && typeof j.detail === 'string' ? j.detail : 'the server answered ' + res.status;
    }, function () { return 'the server answered ' + res.status; });
  }

  // ---------------------------------------------------------------------
  // Panel
  // ---------------------------------------------------------------------

  var current = null;

  function init(ctx) {
    try {
      if (current) current.destroy();
      current = mountPanel(ctx || {});
      return current;
    } catch (e) {
      if (global.console && global.console.warn) global.console.warn('SDADigest: init failed', e);
      return null;
    }
  }

  function mountPanel(ctx) {
    var mount = ctx.mount;
    if (!mount) return null;
    injectStyle();
    var panel = el('div', 'panel collapsed');
    var h3 = el('h3', '', 'Areas of interest');
    panel.appendChild(h3);
    var body = el('div', 'panel-body');
    panel.appendChild(body);
    mount.appendChild(panel);

    if (ctx.isStatic) {
      body.appendChild(el('div', 'dg-note', TEXT.staticDemo));
      return { destroy: function () { mount.textContent = ''; },
        refresh: function () { return Promise.resolve(null); },
        state: function () { return { static: true }; } };
    }

    var C = global.Cesium;
    var viewer = ctx.viewer;
    var api = ctx.api || '';
    var saved = loadJson(LS_SETTINGS) || {};
    var s = {
      choice: saved.choice || 'visit', show: saved.show === true, visitSince: null,
      visitTaken: false, since: null, report: null, areas: [], error: '', loading: false,
      entities: [], timer: null, destroyed: false, loaded: false
    };

    var status = el('div', 'dg-status');
    var winSel = select(WINDOWS, s.choice);
    body.appendChild(row('WINDOW', winSel));
    var buttons = el('div', 'dg-buttons');
    var refreshBtn = el('button', 'mode-btn', 'REFRESH');
    var pageBtn = el('button', 'mode-btn', 'OPEN PAGE');
    var saveBtn = el('button', 'mode-btn', 'SAVE FILE');
    refreshBtn.title = 'Read the feeds again for this window';
    pageBtn.title = 'Open this digest as a page in a new tab';
    saveBtn.title = 'Write digest-YYYY-MM-DD.md to SDA_DIGEST_DIR on the server machine';
    [refreshBtn, pageBtn, saveBtn].forEach(function (b) { buttons.appendChild(b); });
    body.appendChild(buttons);
    body.appendChild(status);
    var digestBox = el('div', 'dg-list');
    body.appendChild(digestBox);

    body.appendChild(el('div', 'dg-head', 'AREAS'));
    var areaList = el('div', '');
    body.appendChild(areaList);
    var showBtn = el('button', 'mode-btn', '');
    showBtn.style.width = '100%';
    body.appendChild(showBtn);

    body.appendChild(el('div', 'dg-head', 'ADD THE CURRENT VIEW'));
    var nameIn = el('input');
    nameIn.type = 'text';
    nameIn.maxLength = 80;
    nameIn.placeholder = 'name (optional)';
    body.appendChild(row('NAME', nameIn));
    var filterSel = select(FILTERS, saved.filter || 'military');
    body.appendChild(row('ENTRIES', filterSel));
    var addBtn = el('button', 'mode-btn', 'ADD VIEW AS AREA');
    addBtn.style.width = '100%';
    body.appendChild(addBtn);
    var formNote = el('div', 'dg-note');
    body.appendChild(formNote);

    var localNote = el('div', 'dg-note', TEXT.local);
    var credits = el('div', 'dg-source');
    body.appendChild(localNote);
    body.appendChild(credits);

    function say(text, isError) {
      status.className = isError ? 'dg-status dg-error' : 'dg-status';
      status.textContent = text || '';
    }

    function sayForm(text, isError) {
      formNote.className = isError ? 'dg-note dg-error' : 'dg-note';
      formNote.textContent = text || '';
    }

    function saveSettings() {
      saveJson(LS_SETTINGS, { choice: s.choice, show: s.show, filter: filterSel.value });
    }

    function nowMs() { return Date.now(); }

    function takeVisit() {
      if (s.visitTaken) return;
      var w = visitWindow(loadJson(LS_VISIT), nowMs());
      s.visitSince = w.since;
      s.visitTaken = true;
      saveJson(LS_VISIT, w.store);
    }

    // ---- map ---------------------------------------------------------------
    function clearMap() {
      s.entities.forEach(function (e) { try { viewer.entities.remove(e); } catch (x) { /* gone */ } });
      s.entities = [];
    }

    function drawAreas() {
      clearMap();
      showBtn.textContent = s.show ? 'HIDE AREAS ON MAP' : 'SHOW AREAS ON MAP';
      if (!s.show || !viewer || !viewer.entities || !C) return;
      var colour = C.Color.fromCssColorString(COLOR);
      var counts = {};
      ((s.report && s.report.areas) || []).forEach(function (d) { counts[d.area.id] = d.counts; });
      s.areas.forEach(function (a) {
        if (!a.digest || !a.polygon || a.polygon.length < 3) return;
        try {
          var ring = a.polygon.concat([a.polygon[0]]).map(function (p) {
            return C.Cartesian3.fromDegrees(p[0], p[1], 0);
          });
          var shown = { polygon: a.polygon, counts: counts[a.id] };
          s.entities.push(viewer.entities.add({ name: a.label,
            polyline: { positions: ring, width: 3, material: colour, clampToGround: true },
            properties: { type: 'area of interest', detail_rows: areaRows(shown) } }));
        } catch (e) { /* drawing is optional */ }
      });
    }

    function flyTo(item) {
      if (!viewer || !viewer.camera || !C || !isNum(item.lat) || !isNum(item.lon)) return;
      try {
        viewer.camera.flyTo({ destination: C.Cartesian3.fromDegrees(item.lon, item.lat, 250000),
          duration: 1.5 });
      } catch (e) { /* no camera */ }
    }

    // ---- rendering ---------------------------------------------------------
    function renderDigest() {
      digestBox.replaceChildren();
      var r = s.report;
      if (!r) return;
      credits.textContent = r.credits || '';
      if (!r.areas || !r.areas.length) {
        digestBox.appendChild(el('div', 'dg-note', TEXT.noAreas));
      }
      (r.areas || []).forEach(function (d) {
        digestBox.appendChild(el('div', 'dg-area', d.area.label));
        if (d.countries && d.countries.length) {
          digestBox.appendChild(el('div', 'dg-sub', 'Touches ' + d.countries.map(function (c) {
            return c.name; }).join(', ')));
        }
        var chips = el('div', 'dg-chips');
        var list = countChips(d.counts);
        if (!list.length) chips.appendChild(el('span', 'dg-sub', TEXT.nothing));
        list.forEach(function (c) { chips.appendChild(el('span', 'dg-chip', c[1] + ' ' + c[2])); });
        digestBox.appendChild(chips);
        (d.changes || []).forEach(function (c) {
          digestBox.appendChild(el('div', 'dg-change', c.text));
        });
        (d.items || []).slice(0, LIST_MAX).forEach(function (item) {
          var it = el('div', 'dg-item');
          var name = el('div', 'dg-name', item.title);
          var sub = el('div', 'dg-sub', (SOURCE_NAMES[item.source] || item.source) + ', ' +
            (item.time || (item.lasting ? 'ongoing' : '')));
          if (item.lasting && item.new === true) sub.appendChild(el('span', 'dg-new', '  NEW'));
          it.appendChild(name);
          it.appendChild(sub);
          it.addEventListener('click', function () {
            flyTo(item);
            if (ctx.showInfoCard) {
              try {
                ctx.showInfoCard({ name: item.title, type: 'digest item',
                  rows: itemRows(item, d.area.label) });
              } catch (e) { /* card optional */ }
            }
          });
          digestBox.appendChild(it);
        });
        (d.notes || []).forEach(function (n) { digestBox.appendChild(el('div', 'dg-note', n)); });
      });
      (r.notes || []).forEach(function (n) {
        if (r.areas && r.areas.length) digestBox.appendChild(el('div', 'dg-note', n));
      });
    }

    function renderAreas() {
      areaList.replaceChildren();
      if (!s.areas.length) {
        areaList.appendChild(el('div', 'dg-note', TEXT.noWatchAreas));
        return;
      }
      s.areas.forEach(function (a) {
        var item = el('div', 'dg-areaitem');
        var box = el('input');
        box.type = 'checkbox';
        box.checked = !!a.digest;
        box.title = 'In the digest';
        box.addEventListener('change', function () { setFlag(a, box.checked); });
        item.appendChild(box);
        item.appendChild(el('span', '', a.label));
        item.appendChild(el('span', 'dg-sub', a.digest ? 'IN DIGEST' : ''));
        areaList.appendChild(item);
      });
    }

    // ---- server calls --------------------------------------------------------
    function loadAreas() {
      return global.fetch(api + '/api/digest/areas').then(function (res) {
        if (!res.ok) return detailOf(res).then(function (d) { throw new Error(d); });
        return res.json();
      }).then(function (j) {
        if (s.destroyed) return;
        s.areas = (j && j.areas) || [];
        renderAreas();
        drawAreas();
      }).catch(function () {
        if (!s.destroyed) say(TEXT.offline, true);
      });
    }

    function refresh() {
      if (s.destroyed) return Promise.resolve(null);
      takeVisit();
      var now = nowMs();
      s.since = sinceFor(s.choice, s.visitSince, now);
      s.loading = true;
      say(TEXT.loading);
      refreshBtn.disabled = true;
      var areasDone = loadAreas();
      var got = global.fetch(digestUrl(api, s.since, 'json')).then(function (res) {
        if (!res.ok) return detailOf(res).then(function (d) { throw new Error(d); });
        return res.json();
      }).then(function (j) {
        if (s.destroyed) return null;
        s.report = j;
        s.error = '';
        s.loaded = true;
        say(windowText(s.choice, s.visitSince, s.since, now) + '. ' +
          (j.count || 0) + ' area' + (j.count === 1 ? '' : 's') + ' of interest.');
        renderDigest();
        return j;
      }).catch(function (e) {
        if (s.destroyed) return null;
        s.error = (e && e.message) || TEXT.offline;
        say(s.error === 'Failed to fetch' ? TEXT.offline : 'The digest did not load: ' +
          s.error, true);
        return null;
      });
      return Promise.all([got, areasDone]).then(function (both) {
        s.loading = false;
        refreshBtn.disabled = false;
        drawAreas();
        return both[0];
      });
    }

    function setFlag(a, on) {
      return global.fetch(api + '/api/digest/areas/' + encodeURIComponent(a.id), {
        method: 'POST', headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify({ digest: !!on })
      }).then(function (res) {
        if (!res.ok) return detailOf(res).then(function (d) { throw new Error(d); });
        return res.json();
      }).then(function () {
        sayForm(on ? a.label + ' is in the digest.' : a.label + ' left the digest.');
        return refresh();
      }).catch(function (e) {
        sayForm('Could not change ' + a.label + ': ' + ((e && e.message) || 'no answer'), true);
        return loadAreas();
      });
    }

    function viewPolygon() {
      if (!viewer || !viewer.camera) return null;
      try {
        var rect = viewer.camera.computeViewRectangle(viewer.scene.globe.ellipsoid);
        if (rect) {
          var d = 180 / Math.PI;
          return rectPolygon(rect.west * d, rect.south * d, rect.east * d, rect.north * d);
        }
      } catch (e) { /* fall back to a box round the centre */ }
      var c = viewer.camera.positionCartographic;
      if (!c) return null;
      var lat = c.latitude * 180 / Math.PI;
      var lon = c.longitude * 180 / Math.PI;
      return rectPolygon(lon - 0.5, lat - 0.5, lon + 0.5, lat + 0.5);
    }

    function addView() {
      var poly = viewPolygon();
      if (!poly) { sayForm('The view has no ground in it; zoom in on a place first.', true); return null; }
      var rule = { kind: 'area', polygon: poly, digest: true, filter: filterSel.value,
        targets: 'both', label: nameIn.value.trim() };
      saveSettings();
      return global.fetch(api + '/api/watch/rules', {
        method: 'POST', headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify(rule)
      }).then(function (res) {
        if (!res.ok) return detailOf(res).then(function (d) { throw new Error(d); });
        return res.json();
      }).then(function (made) {
        nameIn.value = '';
        sayForm('Added ' + made.label + '. It is also a watch area, checked every minute.');
        return refresh();
      }).catch(function (e) {
        sayForm('Could not add the view: ' + ((e && e.message) || 'no answer'), true);
        return null;
      });
    }

    function saveFile() {
      var since = s.since || sinceFor(s.choice, s.visitSince, nowMs());
      var url = api + '/api/digest/write?since=' +
        encodeURIComponent(new Date(since).toISOString().slice(0, 19) + 'Z');
      return global.fetch(url, { method: 'POST' }).then(function (res) {
        if (!res.ok) return detailOf(res).then(function (d) { throw new Error(d); });
        return res.json();
      }).then(function (j) {
        say('Saved ' + j.name + ' in ' + String(j.path).replace(/[\\/][^\\/]*$/, '') +
          '. Nothing was sent.');
        return j;
      }).catch(function (e) {
        say('The file was not written: ' + ((e && e.message) || 'no answer'), true);
        return null;
      });
    }

    function openPage() {
      var since = s.since || sinceFor(s.choice, s.visitSince, nowMs());
      try { global.open(digestUrl(api, since, ''), '_blank', 'noopener'); }
      catch (e) { say('The browser blocked the new tab.', true); }
    }

    // ---- wiring ------------------------------------------------------------
    winSel.addEventListener('change', function () {
      s.choice = winSel.value;
      saveSettings();
      refresh();
    });
    refreshBtn.addEventListener('click', function () { refresh(); });
    pageBtn.addEventListener('click', openPage);
    saveBtn.addEventListener('click', function () { saveFile(); });
    addBtn.addEventListener('click', function () { addView(); });
    filterSel.addEventListener('change', saveSettings);
    showBtn.addEventListener('click', function () {
      s.show = !s.show;
      saveSettings();
      drawAreas();
    });
    // The page toggles 'collapsed' on the heading; the digest is read on first open.
    h3.addEventListener('click', function () {
      setTimeout(function () {
        if (!s.destroyed && !s.loaded && !s.loading && !panel.classList.contains('collapsed')) {
          refresh();
        }
      }, 0);
    });
    s.timer = setInterval(function () {
      var doc = global.document;
      if (s.loaded && !(doc && doc.hidden) && !panel.classList.contains('collapsed')) refresh();
    }, REFRESH_MS);

    showBtn.textContent = s.show ? 'HIDE AREAS ON MAP' : 'SHOW AREAS ON MAP';
    loadAreas();

    return {
      refresh: refresh,
      addView: addView,
      saveFile: saveFile,
      state: function () {
        return { choice: s.choice, since: s.since, visitSince: s.visitSince,
          areas: s.areas.length, report: s.report, error: s.error, show: s.show,
          drawn: s.entities.length };
      },
      destroy: function () {
        s.destroyed = true;
        if (s.timer) clearInterval(s.timer);
        clearMap();
        mount.textContent = '';
      }
    };
  }

  global.SDADigest = {
    init: init,
    refresh: function () { return current ? current.refresh() : Promise.resolve(null); },
    state: function () { return current ? current.state() : null; },
    destroy: function () { if (current) { current.destroy(); current = null; } },
    visitWindow: visitWindow,
    sinceFor: sinceFor,
    windowText: windowText,
    countChips: countChips,
    digestUrl: digestUrl,
    rectPolygon: rectPolygon,
    itemRows: itemRows,
    areaRows: areaRows,
    SESSION_MS: SESSION_MS
  };
})(typeof window !== 'undefined' ? window : this);
