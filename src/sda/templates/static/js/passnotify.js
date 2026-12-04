// Pass alerts for watched satellites on the WorldView globe: a browser
// notification a set number of minutes before a watchlist object rises over the
// observer, and a panel listing the next passes of every watched object.
//
// Inputs are the two things the orbit visuals module (orbitviz.js) already keeps
// in localStorage: the watchlist ('sda.orbitviz.watchlist', an array of NORAD
// ids or of {id, name} objects) and the observer ('sda.orbitviz.observer',
// {lat, lon, altM}). Passes come from POST /passes (sda.routes.passes), so the
// browser never does orbital math of its own. The request asks for passes from
// the horizon up (min_elevation_deg 0), so "rises" means rises; the minimum
// elevation set here filters on each pass's highest point instead, and changing
// it needs no new request.
//
// Timing: the pass list is fetched again every 30 minutes while the module is
// enabled (24 hours ahead, at most 10 objects), and checked against the clock
// every 15 seconds. Each pass alerts once; the keys of passes already alerted
// are kept in localStorage so a reload does not repeat them. Alerts only fire
// while this page is open, and the panel says so.
//
// Permission is asked only from the ENABLE ALERTS click, never on load. The
// notification goes through the service worker registration when the page has
// one (the only route on Android Chrome), else through new Notification. That
// route and the one-alert-per-pass guard follow satvis's PushManager
// (Flowm/satvis src/modules/util/PushManager.ts, MIT); the code is written here.
//
// The pure helpers are exported for tests/test_globe_passnotify.py. Text is only
// ever set with textContent.

(function (global) {
  'use strict';

  var STYLE_ID = 'sda-passnotify-style';
  var LS_WATCH = 'sda.orbitviz.watchlist';
  var LS_OBSERVER = 'sda.orbitviz.observer';
  var LS_SETTINGS = 'sda.passnotify.settings';
  var LS_SENT = 'sda.passnotify.sent';

  var WATCH_CAP = 10;
  var HOURS = 24;
  var POLL_MS = 30 * 60 * 1000;
  var CHECK_MS = 15 * 1000;
  var SENT_KEEP_MS = 12 * 3600 * 1000;
  var PASSES_PER_OBJECT = 4;
  var LEAD_RANGE = [1, 60];
  var LEAD_DEFAULT = 10;
  var MIN_EL_RANGE = [0, 89];
  var MIN_EL_DEFAULT = 10;

  var TEXT = {
    denied: 'Notifications are blocked for this site in the browser settings.',
    unsupported: 'This browser cannot show notifications.',
    dismissed: 'Notifications were not allowed. Click ENABLE ALERTS to ask again.',
    reask: 'Alerts are on, but the browser needs permission again. Click ENABLE ALERTS.',
    openOnly: 'Only while this page is open: the browser shows the alert, ' +
      'but this tab must stay open for it to fire.',
    noWatch: 'The watchlist is empty. Star objects under Orbit visuals, Watchlist ' +
      '(the first ' + WATCH_CAP + ' are watched here).',
    noObserver: 'No observer yet. Set one under Orbit visuals, Visible tonight, ' +
      'or use MY LOCATION.',
    staticDemo: 'Pass alerts need the live server; they are not available in the static demo.',
    source: 'Passes: SGP4 on this server from the loaded element sets. Times are local.'
  };

  // ---------------------------------------------------------------------
  // Pure helpers (exported for the tests)
  // ---------------------------------------------------------------------

  function isNum(v) { return typeof v === 'number' && isFinite(v); }

  function toMs(iso) {
    if (iso == null || iso === '') return NaN;
    var ms = typeof iso === 'number' ? iso : Date.parse(String(iso));
    return isNum(ms) ? ms : NaN;
  }

  function clampInt(v, range, fallback) {
    var n = typeof v === 'string' && /^\s*-?\d+(\.\d+)?\s*$/.test(v) ? Number(v) : v;
    if (!isNum(n)) return fallback;
    return Math.min(range[1], Math.max(range[0], Math.round(n)));
  }

  function clampLead(v) { return clampInt(v, LEAD_RANGE, LEAD_DEFAULT); }
  function clampMinEl(v) { return clampInt(v, MIN_EL_RANGE, MIN_EL_DEFAULT); }

  // "<norad>-<rise ISO>": one key per pass, stable however the server spells
  // the time.
  function passKey(p) {
    var id = p ? p.norad_id : '';
    var ms = toMs(p ? p.rise_time : null);
    var rise = isNum(ms) ? new Date(ms).toISOString() : String(p ? p.rise_time : '');
    return id + '-' + rise;
  }

  function wasSent(sent, key) {
    if (!sent) return false;
    if (Array.isArray(sent)) return sent.indexOf(key) >= 0;
    if (typeof sent.has === 'function') return sent.has(key);
    return Object.prototype.hasOwnProperty.call(sent, key);
  }

  // Passes whose alert is due now: the rise is no more than leadMs away and has
  // not happened yet, the pass climbs to minElDeg or higher, and it has not
  // alerted before.
  function dueAlerts(passes, nowMs, leadMs, sent, minElDeg) {
    var minEl = isNum(minElDeg) ? minElDeg : MIN_EL_DEFAULT;
    var lead = isNum(leadMs) ? leadMs : LEAD_DEFAULT * 60000;
    return (Array.isArray(passes) ? passes : []).filter(function (p) {
      if (!p || typeof p !== 'object') return false;
      var rise = toMs(p.rise_time);
      if (!isNum(rise) || !isNum(nowMs)) return false;
      if (nowMs < rise - lead || nowMs >= rise) return false;
      var top = Number(p.max_elevation_deg);
      if (!isNum(top) || top < minEl) return false;
      return !wasSent(sent, passKey(p));
    });
  }

  function storageGet(storage, key) {
    try {
      return storage && typeof storage.getItem === 'function' ? storage.getItem(key) : null;
    } catch (e) { return null; }
  }

  function parseJson(raw) {
    if (raw == null || raw === '') return null;
    try { return JSON.parse(raw); } catch (e) { return null; }
  }

  // The watchlist as {id, name} entries: orbitviz writes [{id, name}], older
  // copies and hand edits may hold bare ids. Positive whole ids only, no
  // repeats, the first WATCH_CAP kept.
  function readWatch(storage) {
    var raw = parseJson(storageGet(storage, LS_WATCH));
    var out = [];
    var seen = {};
    (Array.isArray(raw) ? raw : []).forEach(function (w) {
      var id = Number(w && typeof w === 'object' ? w.id : w);
      if (!isNum(id) || id <= 0 || id !== Math.floor(id) || seen[id]) return;
      seen[id] = true;
      var name = w && typeof w === 'object' && typeof w.name === 'string' ?
        w.name.slice(0, 80) : '';
      out.push({ id: id, name: name });
    });
    return out.slice(0, WATCH_CAP);
  }

  function readWatchlist(storage) {
    return readWatch(storage).map(function (w) { return w.id; });
  }

  // The observer as the /passes body wants it, or null. Accepts orbitviz's
  // {lat, lon, altM} and the route's own {latitude_deg, longitude_deg,
  // altitude_km}.
  function readObserver(storage) {
    var o = parseJson(storageGet(storage, LS_OBSERVER));
    if (!o || typeof o !== 'object') return null;
    var lat, lon, altKm;
    if (o.lat != null && o.lon != null && o.lat !== '' && o.lon !== '') {
      lat = Number(o.lat); lon = Number(o.lon); altKm = Number(o.altM || 0) / 1000;
    } else if (o.latitude_deg != null && o.longitude_deg != null) {
      lat = Number(o.latitude_deg); lon = Number(o.longitude_deg);
      altKm = Number(o.altitude_km || 0);
    } else {
      return null;
    }
    if (!isNum(lat) || !isNum(lon) || lat < -90 || lat > 90 || lon < -360 || lon > 360) {
      return null;
    }
    if (lon > 180) lon -= 360;
    if (!isNum(altKm) || altKm < -0.5 || altKm > 100) altKm = 0;
    return { latitude_deg: lat, longitude_deg: lon, altitude_km: altKm };
  }

  // Local date and 24-hour time of an instant, as passpanel.js's localParts
  // does it. timeZone is for the tests; the page passes nothing (the browser's
  // own zone).
  function localParts(iso, timeZone) {
    var ms = toMs(iso);
    if (!isNum(ms)) return { date: '--', time: '--:--', weekday: '' };
    var base = { hourCycle: 'h23', year: 'numeric', month: '2-digit', day: '2-digit',
      hour: '2-digit', minute: '2-digit', weekday: 'short' };
    var fmt;
    try {
      fmt = new Intl.DateTimeFormat('en-US', Object.assign({ timeZone: timeZone || undefined },
        base));
    } catch (e) {
      fmt = new Intl.DateTimeFormat('en-US', base);
    }
    var p = {};
    fmt.formatToParts(new Date(ms)).forEach(function (part) { p[part.type] = part.value; });
    return { date: p.year + '-' + p.month + '-' + p.day, time: p.hour + ':' + p.minute,
      weekday: p.weekday || '' };
  }

  function satName(p) {
    var name = p && typeof p.satellite_name === 'string' ? p.satellite_name.trim() : '';
    return name ? name.slice(0, 60) : 'NORAD ' + (p ? p.norad_id : '?');
  }

  function compass(v) {
    return typeof v === 'string' && /^[NESW]{1,3}$/.test(v) ? v : '?';
  }

  function untilText(ms) {
    if (!isNum(ms) || ms < 30000) return 'now';
    var min = Math.round(ms / 60000);
    if (min < 60) return 'in ' + min + ' min';
    var h = Math.floor(min / 60);
    var rest = min - h * 60;
    return 'in ' + h + ' h' + (rest ? ' ' + rest + ' min' : '');
  }

  // "ISS rises in 10 min, NW to SE, max 54 deg at 21:42": the time is when it
  // is highest, in local time.
  function message(p, nowMs, timeZone) {
    var now = isNum(nowMs) ? nowMs : Date.now();
    var until = toMs(p && p.rise_time) - now;
    var when = untilText(until);
    var top = Number(p && p.max_elevation_deg);
    return satName(p) + ' rises ' + when + ', ' + compass(p && p.rise_compass) + ' to ' +
      compass(p && p.set_compass) + ', max ' + (isNum(top) ? Math.round(top) : '?') +
      ' deg at ' + localParts(p && p.culmination_time, timeZone).time;
  }

  // The sentence for a Notification permission state, or '' when granted.
  function permissionText(state) {
    if (state === 'granted') return '';
    if (state === 'denied') return TEXT.denied;
    if (state === 'unsupported') return TEXT.unsupported;
    return TEXT.dismissed;
  }

  // Sent keys newer than the keep window, so the store never grows.
  function pruneSent(sent, nowMs) {
    var out = {};
    Object.keys(sent && typeof sent === 'object' ? sent : {}).forEach(function (k) {
      var ms = Number(sent[k]);
      if (isNum(ms) && ms > nowMs - SENT_KEEP_MS) out[k] = ms;
    });
    return out;
  }

  // Upcoming passes (not yet set) grouped by object in watchlist order, each
  // group sorted by rise, the first few kept, low passes dropped.
  function groupPasses(watch, passes, nowMs, minElDeg) {
    var by = {};
    (Array.isArray(passes) ? passes : []).forEach(function (p) {
      if (!p || !isNum(toMs(p.rise_time))) return;
      if (toMs(p.set_time) <= nowMs) return;
      if (!(Number(p.max_elevation_deg) >= minElDeg)) return;
      (by[p.norad_id] = by[p.norad_id] || []).push(p);
    });
    return watch.map(function (w) {
      var list = (by[w.id] || []).sort(function (a, b) {
        return toMs(a.rise_time) - toMs(b.rise_time);
      });
      var name = w.name || (list[0] ? satName(list[0]) : 'NORAD ' + w.id);
      return { id: w.id, name: name, passes: list.slice(0, PASSES_PER_OBJECT) };
    });
  }

  // "Satellite 12345 not found" from a /passes 404, so that one object can be
  // dropped and the rest asked for again.
  function missingId(detail) {
    var m = /Satellite (\d+) not found/.exec(String(detail || ''));
    return m ? Number(m[1]) : null;
  }

  // ---------------------------------------------------------------------
  // Page
  // ---------------------------------------------------------------------

  var CSS = [
    '.pn-row { display: flex; align-items: center; gap: 6px; padding: 2px 0; font-size: 10px; }',
    '.pn-row label { flex: 0 0 54px; font-size: 9px; letter-spacing: 1px;',
    '  color: var(--hud-dim, #a5abb3); }',
    '.pn-row input { width: 48px; background: rgba(138,180,248,0.05);',
    '  border: 1px solid rgba(138,180,248,0.15); color: var(--hud-color, #8ab4f8);',
    '  padding: 3px 5px; font-size: 10px; font-family: inherit; border-radius: 2px;',
    '  outline: none; }',
    '.pn-unit { font-size: 9px; color: var(--hud-dim, #a5abb3); }',
    '.pn-buttons { display: grid; grid-template-columns: 1fr 1fr 1fr; gap: 4px; margin: 6px 0; }',
    '.pn-on { color: #4dd27a; border-color: rgba(77,210,122,0.5); }',
    '.pn-note, .pn-status, .pn-source { font-size: 9px; margin-top: 4px;',
    '  color: var(--hud-dim, #a5abb3); line-height: 1.4; }',
    '.pn-status { color: var(--hud-color, #8ab4f8); font-size: 10px; }',
    '.pn-error { color: #ff8800; }',
    '.pn-list { margin-top: 6px; max-height: 340px; overflow-y: auto;',
    '  scrollbar-width: thin; scrollbar-color: rgba(138,180,248,0.3) transparent; }',
    '.pn-sat { padding: 5px 0; border-top: 1px solid rgba(138,180,248,0.08); }',
    '.pn-name { font-size: 10px; font-weight: 600; cursor: pointer; letter-spacing: 1px; }',
    '.pn-name:hover { text-decoration: underline; }',
    '.pn-pass { font-size: 10px; padding: 2px 0 2px 6px; }',
    '.pn-line { display: flex; justify-content: space-between; gap: 6px; }',
    '.pn-sub { font-size: 9px; color: var(--hud-dim, #a5abb3); }',
    '.pn-vis { color: #4dd27a; }',
    '.pn-soon { color: #4dd27a; }',
    '.pn-none { font-size: 9px; padding-left: 6px; color: var(--hud-dim, #a5abb3); }'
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

  function saveJson(key, value) {
    try { var s = storage(); if (s) s.setItem(key, JSON.stringify(value)); }
    catch (e) { /* private mode or full: keep going */ }
  }

  function notificationState() {
    var N = global.Notification;
    if (typeof N !== 'function' && typeof N !== 'object') return 'unsupported';
    if (!N) return 'unsupported';
    return N.permission || 'default';
  }

  var current = null;

  function init(ctx) {
    try {
      if (current) current.destroy();
      current = mountPanel(ctx || {});
      return current;
    } catch (e) {
      if (global.console && global.console.warn) {
        global.console.warn('SDAPassNotify: init failed', e);
      }
      return null;
    }
  }

  function mountPanel(ctx) {
    var mount = ctx.mount;
    if (!mount) return null;
    injectStyle();
    var panel = el('div', 'panel collapsed');
    panel.appendChild(el('h3', '', 'Pass alerts'));
    var body = el('div', 'panel-body');
    panel.appendChild(body);
    mount.appendChild(panel);

    if (ctx.isStatic) {
      body.appendChild(el('div', 'pn-note', TEXT.staticDemo));
      return { destroy: function () { mount.textContent = ''; }, state: function () {
        return {}; } };
    }

    var saved = parseJson(storageGet(storage(), LS_SETTINGS)) || {};
    var s = {
      on: saved.on === true,
      lead: clampLead(saved.lead),
      minEl: clampMinEl(saved.minEl),
      sent: pruneSent(parseJson(storageGet(storage(), LS_SENT)) || {}, Date.now()),
      passes: [], fetchedAt: NaN, missing: [], key: '', busy: false, seq: 0,
      enabled: true, pollTimer: null, checkTimer: null, error: '', permNote: ''
    };

    var leadRow = el('div', 'pn-row');
    leadRow.appendChild(el('label', '', 'LEAD'));
    var leadInput = el('input', '');
    leadInput.type = 'number';
    leadInput.min = String(LEAD_RANGE[0]);
    leadInput.max = String(LEAD_RANGE[1]);
    leadInput.value = String(s.lead);
    leadInput.setAttribute('aria-label', 'Minutes of warning before a pass rises');
    leadRow.appendChild(leadInput);
    leadRow.appendChild(el('span', 'pn-unit', 'min before it rises (1 to 60)'));

    var elRow = el('div', 'pn-row');
    elRow.appendChild(el('label', '', 'MIN EL'));
    var elInput = el('input', '');
    elInput.type = 'number';
    elInput.min = String(MIN_EL_RANGE[0]);
    elInput.max = String(MIN_EL_RANGE[1]);
    elInput.value = String(s.minEl);
    elInput.setAttribute('aria-label', 'Lowest peak elevation worth an alert, degrees');
    elRow.appendChild(elInput);
    elRow.appendChild(el('span', 'pn-unit', 'deg at its highest'));

    var buttons = el('div', 'pn-buttons');
    var enableBtn = el('button', 'mode-btn', 'ENABLE ALERTS');
    var refreshBtn = el('button', 'mode-btn', 'REFRESH');
    var locBtn = el('button', 'mode-btn', 'MY LOCATION');
    enableBtn.title = 'Ask the browser to allow notifications, then alert before each pass';
    refreshBtn.title = 'Fetch the next 24 hours of passes again';
    locBtn.title = 'Use this device\'s position as the observer';
    buttons.appendChild(enableBtn);
    buttons.appendChild(refreshBtn);
    buttons.appendChild(locBtn);

    var status = el('div', 'pn-status');
    var where = el('div', 'pn-note');
    var list = el('div', 'pn-list');
    var note = el('div', 'pn-note', TEXT.openOnly);
    var source = el('div', 'pn-source', TEXT.source);
    [leadRow, elRow, buttons, status, where, list, note, source].forEach(function (n) {
      body.appendChild(n);
    });

    function say(text, isError) {
      status.className = isError ? 'pn-status pn-error' : 'pn-status';
      status.textContent = text || '';
    }

    function saveSettings() {
      saveJson(LS_SETTINGS, { on: s.on, lead: s.lead, minEl: s.minEl });
    }

    function paintButton() {
      enableBtn.textContent = s.on ? 'ALERTS ON' : 'ENABLE ALERTS';
      enableBtn.className = s.on ? 'mode-btn active pn-on' : 'mode-btn';
      enableBtn.title = s.on ? 'Click to stop alerts' :
        'Ask the browser to allow notifications, then alert before each pass';
    }

    function describeState() {
      if (s.on) {
        return 'Alerts on: ' + s.lead + ' min before each pass that climbs to ' + s.minEl +
          ' deg or higher.';
      }
      return 'Alerts off. The list below still updates.';
    }

    function paintStatus() {
      if (!s.on && s.permNote) { say(s.permNote, true); return; }
      if (s.error) { say(s.error, true); return; }
      var perm = notificationState();
      if (s.on && perm !== 'granted') {
        say(perm === 'denied' ? TEXT.denied : perm === 'unsupported' ? TEXT.unsupported :
          TEXT.reask, true);
        return;
      }
      say(describeState(), false);
    }

    function paintWhere(watch, obs) {
      var parts = [];
      if (obs) {
        parts.push('Observer ' + obs.latitude_deg.toFixed(3) + ', ' +
          obs.longitude_deg.toFixed(3) + ', ' + Math.round(obs.altitude_km * 1000) + ' m.');
      }
      if (watch.length) {
        parts.push('Watching ' + watch.length + (watch.length === 1 ? ' object' : ' objects') +
          ' from the watchlist.');
      }
      if (isNum(s.fetchedAt)) {
        parts.push('Passes fetched ' + localParts(s.fetchedAt).time + '.');
      }
      if (s.missing.length) {
        parts.push('Not in the loaded catalog: ' + s.missing.join(', ') + '.');
      }
      where.textContent = parts.join(' ');
    }

    function paintList() {
      var store = storage();
      var watch = readWatch(store);
      var obs = readObserver(store);
      paintWhere(watch, obs);
      list.textContent = '';
      if (!watch.length) { list.appendChild(el('div', 'pn-none', TEXT.noWatch)); return; }
      if (!obs) { list.appendChild(el('div', 'pn-none', TEXT.noObserver)); return; }
      var now = Date.now();
      var today = localParts(now).date;
      groupPasses(watch, s.passes, now, s.minEl).forEach(function (g) {
        var box = el('div', 'pn-sat');
        var name = el('div', 'pn-name', g.name + '  #' + g.id);
        name.title = 'Select this object on the globe';
        name.addEventListener('click', function () {
          try { if (ctx.selectSatellite) ctx.selectSatellite(g.id); } catch (e) { /* none */ }
        });
        box.appendChild(name);
        if (s.missing.indexOf(g.id) >= 0) {
          box.appendChild(el('div', 'pn-none', 'Not in the loaded catalog, so no passes.'));
        } else if (!isNum(s.fetchedAt)) {
          box.appendChild(el('div', 'pn-none', 'Waiting for passes.'));
        } else if (!g.passes.length) {
          box.appendChild(el('div', 'pn-none', 'No pass above ' + s.minEl + ' deg in the next ' +
            HOURS + ' h.'));
        }
        g.passes.forEach(function (p) {
          // Two lines: when it rises and how high it gets, then its path and
          // how long until it rises.
          var rise = localParts(p.rise_time);
          var row = el('div', 'pn-pass');
          var until = toMs(p.rise_time) - now;
          if (until <= s.lead * 60000) row.className = 'pn-pass pn-soon';
          var top = el('div', 'pn-line');
          top.appendChild(el('span', '', (rise.date !== today ? rise.weekday + ' ' : '') +
            rise.time));
          top.appendChild(el('span', '', 'max ' + Math.round(Number(p.max_elevation_deg)) +
            ' deg'));
          var sub = el('div', 'pn-line pn-sub');
          sub.appendChild(el('span', '', compass(p.rise_compass) + ' > ' +
            compass(p.set_compass)));
          var tag = el('span', '', until <= 0 ? 'up now' : untilText(until));
          if (p.visible) tag.appendChild(el('span', 'pn-vis', ', visible'));
          sub.appendChild(tag);
          row.appendChild(top);
          row.appendChild(sub);
          row.title = message(p, now);
          box.appendChild(row);
        });
        list.appendChild(box);
      });
    }

    function inputKey(watch, obs) {
      return JSON.stringify([watch.map(function (w) { return w.id; }), obs]);
    }

    function postPasses(obs, ids) {
      return global.fetch(String(ctx.api || '') + '/passes', {
        method: 'POST', headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify({ observer: obs, norad_ids: ids, hours: HOURS,
          min_elevation_deg: 0 })
      }).then(function (r) {
        return r.json().then(function (b) { return { status: r.status, ok: r.ok, body: b }; },
          function () { return { status: r.status, ok: r.ok, body: null }; });
      });
    }

    // Fetch the next 24 hours for the watched objects. An id the server does
    // not hold is dropped and the rest asked for again, so one decayed object
    // never empties the list. A failure keeps the last good list.
    function refresh() {
      var store = storage();
      var watch = readWatch(store);
      var obs = readObserver(store);
      s.key = inputKey(watch, obs);
      if (!watch.length || !obs) {
        s.passes = []; s.missing = []; s.fetchedAt = NaN; s.error = '';
        paintStatus(); paintList();
        return Promise.resolve(false);
      }
      var seq = ++s.seq;
      var ids = watch.map(function (w) { return w.id; });
      var missing = [];
      s.busy = true;
      refreshBtn.disabled = true;

      function attempt(left) {
        if (!ids.length) return Promise.resolve({ ok: true, body: { passes: [] } });
        return postPasses(obs, ids).then(function (r) {
          var gone = r.status === 404 ? missingId(r.body && r.body.detail) : null;
          if (gone != null && ids.indexOf(gone) >= 0 && left > 0) {
            missing.push(gone);
            ids = ids.filter(function (id) { return id !== gone; });
            return attempt(left - 1);
          }
          return r;
        });
      }

      return attempt(WATCH_CAP).then(function (r) {
        if (seq !== s.seq) return false;
        if (!r.ok || !r.body || !Array.isArray(r.body.passes)) {
          var detail = r.body && typeof r.body.detail === 'string' ? ' ' +
            r.body.detail.slice(0, 120) : '';
          s.error = 'Passes could not be fetched (HTTP ' + r.status + ').' + detail +
            (isNum(s.fetchedAt) ? ' The list below is from ' + localParts(s.fetchedAt).time +
              '.' : '');
          return false;
        }
        s.passes = r.body.passes;
        s.missing = missing;
        s.fetchedAt = Date.now();
        s.error = '';
        return true;
      }, function () {
        if (seq !== s.seq) return false;
        s.error = 'The server did not answer, so passes could not be fetched.' +
          (isNum(s.fetchedAt) ? ' The list below is from ' + localParts(s.fetchedAt).time +
            '.' : '');
        return false;
      }).then(function (ok) {
        if (seq === s.seq) {
          s.busy = false;
          refreshBtn.disabled = false;
          paintStatus();
          paintList();
          check();
        }
        return ok;
      });
    }

    function onNotificationClick(id) {
      try { if (global.focus) global.focus(); } catch (e) { /* none */ }
      try { if (ctx.selectSatellite) ctx.selectSatellite(id); } catch (e) { /* none */ }
    }

    function plainNotification(title, opts, id) {
      try {
        var n = new global.Notification(title, opts);
        n.onclick = function () { onNotificationClick(id); if (n.close) n.close(); };
        return true;
      } catch (e) {
        return false;
      }
    }

    function show(p) {
      var text = message(p, Date.now());
      var title = 'Pass alert: ' + satName(p);
      var opts = { body: text, tag: passKey(p), icon: 'static/icon.svg',
        data: { norad_id: p.norad_id } };
      var sw = global.navigator && global.navigator.serviceWorker;
      if (ctx.addIntelItem) {
        try { ctx.addIntelItem('PASS ALERT: ' + text); } catch (e) { /* none */ }
      }
      if (sw && typeof sw.getRegistration === 'function') {
        return Promise.resolve().then(function () { return sw.getRegistration(); })
          .then(function (reg) {
            if (reg && typeof reg.showNotification === 'function') {
              return reg.showNotification(title, opts).then(function () { return 'sw'; });
            }
            return plainNotification(title, opts, p.norad_id) ? 'plain' : 'none';
          })
          .catch(function () {
            return plainNotification(title, opts, p.norad_id) ? 'plain' : 'none';
          });
      }
      return Promise.resolve(plainNotification(title, opts, p.norad_id) ? 'plain' : 'none');
    }

    // Fire every alert that is due, once each, and repaint the countdowns.
    function check() {
      var now = Date.now();
      var store = storage();
      var key = inputKey(readWatch(store), readObserver(store));
      if (key !== s.key && !s.busy) { refresh(); return []; }
      var fired = [];
      if (s.on && notificationState() === 'granted') {
        dueAlerts(s.passes, now, s.lead * 60000, s.sent, s.minEl).forEach(function (p) {
          s.sent[passKey(p)] = toMs(p.rise_time);
          fired.push(p);
          show(p);
        });
        if (fired.length) {
          s.sent = pruneSent(s.sent, now);
          saveJson(LS_SENT, s.sent);
        }
      }
      paintList();
      return fired;
    }

    function startTimers() {
      stopTimers();
      s.pollTimer = global.setInterval(refresh, POLL_MS);
      s.checkTimer = global.setInterval(check, CHECK_MS);
    }

    function stopTimers() {
      if (s.pollTimer) global.clearInterval(s.pollTimer);
      if (s.checkTimer) global.clearInterval(s.checkTimer);
      s.pollTimer = null;
      s.checkTimer = null;
    }

    // Permission is asked here and nowhere else.
    function enableClick() {
      if (s.on) {
        s.on = false;
        s.permNote = '';
        saveSettings(); paintButton(); paintStatus();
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
        // Older Safari takes a callback and returns nothing.
        var r = N.requestPermission(resolve);
        if (r && typeof r.then === 'function') r.then(resolve, function () { resolve('default'); });
      });
      return ask.then(function (result) {
        if (result !== 'granted') {
          s.on = false;
          s.permNote = permissionText(result);
          saveSettings(); paintButton(); paintStatus();
          return false;
        }
        s.on = true;
        s.permNote = '';
        saveSettings(); paintButton(); paintStatus();
        check();
        return true;
      });
    }

    function readNumber(input, clamp) {
      var v = clamp(input.value);
      input.value = String(v);
      return v;
    }

    function stopKeys(input) {
      ['keydown', 'keyup', 'keypress'].forEach(function (t) {
        input.addEventListener(t, function (e) { e.stopPropagation(); });
      });
    }
    stopKeys(leadInput);
    stopKeys(elInput);
    leadInput.addEventListener('change', function () {
      s.lead = readNumber(leadInput, clampLead); saveSettings(); paintStatus(); paintList();
    });
    elInput.addEventListener('change', function () {
      s.minEl = readNumber(elInput, clampMinEl); saveSettings(); paintStatus(); paintList();
    });
    enableBtn.addEventListener('click', function () { enableClick(); });
    refreshBtn.addEventListener('click', function () { refresh(); });
    locBtn.addEventListener('click', function () {
      var geo = global.navigator && global.navigator.geolocation;
      if (!geo) { say('This browser cannot report its location.', true); return; }
      say('Asking the browser for this device\'s location.', false);
      geo.getCurrentPosition(function (pos) {
        var c = pos && pos.coords;
        if (!c || !isNum(c.latitude) || !isNum(c.longitude)) {
          say('The browser gave no usable location.', true);
          return;
        }
        // The same key and shape orbitviz.js uses, so both panels share one
        // observer (orbitviz reads it on its next load).
        saveJson(LS_OBSERVER, { lat: c.latitude, lon: c.longitude,
          altM: isNum(c.altitude) ? c.altitude : 0 });
        refresh();
      }, function (err) {
        say(err && err.code === 1 ? 'Location is blocked for this site in the browser settings.'
          : 'The browser could not find this device\'s location.', true);
      }, { timeout: 15000, maximumAge: 600000 });
    });

    paintButton();
    paintStatus();
    paintList();
    refresh();
    startTimers();

    var api = {
      destroy: function () {
        stopTimers();
        s.seq += 1;
        mount.textContent = '';
      },
      setEnabled: function (on) {
        s.enabled = !!on;
        if (s.enabled) { startTimers(); refresh(); } else { stopTimers(); }
      },
      refresh: refresh,
      check: check,
      enableClick: enableClick,
      state: function () {
        return { on: s.on, lead: s.lead, minEl: s.minEl, passes: s.passes.length,
          sent: Object.keys(s.sent), missing: s.missing.slice(), error: s.error,
          status: status.textContent, enabled: s.enabled };
      }
    };
    return api;
  }

  global.SDAPassNotify = {
    init: init,
    setEnabled: function (on) { if (current && current.setEnabled) current.setEnabled(on); },
    passKey: passKey,
    dueAlerts: dueAlerts,
    readWatchlist: readWatchlist,
    readObserver: readObserver,
    message: message,
    permissionText: permissionText,
    clampLead: clampLead,
    clampMinEl: clampMinEl,
    groupPasses: groupPasses,
    pruneSent: pruneSent,
    missingId: missingId,
    localParts: localParts,
    TEXT: TEXT
  };
})(typeof window !== 'undefined' ? window : this);
