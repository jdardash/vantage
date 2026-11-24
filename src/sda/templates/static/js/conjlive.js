// Live conjunctions on the WorldView globe: the server screens the whole catalog
// after each element refresh (sda/livescreen.py) and pushes the result over
// /ws/conjunctions (sda/routes/conjlive.py). This module keeps the page's
// conjunction markers in step with it, posts one intel line per new HIGH or
// CRITICAL approach, and words a status line: when the last screen ran, its
// error when one failed (the last good events stay on the globe), or that the
// live screen is off.
//
// Socket protocol: the page sends {norad_ids: null}; the server answers with a
// snapshot {type: 'snapshot', generated, running, error, events, enabled,
// automatic, hours, threshold_km}, then one {type: 'update', generated, error,
// new, changed, cleared} per finished screen. Events are matched by key(): both
// NORAD ids sorted and the TCA minute in UTC, the same string as
// sda.livescreen.event_key.
//
// The socket drops and comes back with a backoff from 5 s doubling to 60 s. The
// static demo build has no server, so init returns at once there. Text is only
// ever set with textContent.
//
// Page wiring: EXTENSIONS entry { global: 'SDAConjLive', mount: 'ext-conjlive' };
// it calls ctx.setConjunctions(rawEvents) (the page normalizes and draws them,
// each marker answering a click with the pair, risk, miss and TCA) and
// ctx.addIntelItem.

(function (global) {
  'use strict';

  var PANEL_TITLE = 'Live conjunctions';
  var WS_PATH = '/ws/conjunctions';
  var RUN_PATH = '/api/live-screen/run';
  var BACKOFF_FIRST_MS = 5000;
  var BACKOFF_MAX_MS = 60000;
  var MAX_INTEL_PER_UPDATE = 5;
  var LOUD = { CRITICAL: true, HIGH: true };

  // ---------------------------------------------------------------------
  // Pure helpers (exported for the tests)
  // ---------------------------------------------------------------------

  function pad2(n) { return (n < 10 ? '0' : '') + n; }

  function parseIso(text) {
    var ms = Date.parse(text);
    // Python isoformat with six fraction digits is not read everywhere; drop three.
    if (!isFinite(ms)) ms = Date.parse(text.replace(/(\.\d{3})\d+/, '$1'));
    return ms;
  }

  function utcMinute(tca) {
    var text = String(tca == null ? '' : tca);
    var ms = parseIso(text);
    if (!isFinite(ms)) return text.slice(0, 16);
    var d = new Date(ms);
    return d.getUTCFullYear() + '-' + pad2(d.getUTCMonth() + 1) + '-' + pad2(d.getUTCDate()) +
      'T' + pad2(d.getUTCHours()) + ':' + pad2(d.getUTCMinutes());
  }

  function key(event) {
    var a = Number(event.primary_norad_id);
    var b = Number(event.secondary_norad_id);
    var lo = a <= b ? a : b;
    var hi = a <= b ? b : a;
    return lo + '-' + hi + '-' + utcMinute(event.tca) + 'Z';
  }

  // Apply one update to the events held: drop the cleared, replace the changed,
  // add the new. Returns a new array; the input is left alone.
  function merge(events, update) {
    var u = update || {};
    var gone = {};
    (u.cleared || []).forEach(function (k) { gone[String(k)] = true; });
    var changed = {};
    (u.changed || []).forEach(function (e) { changed[key(e)] = e; });
    var out = [];
    var seen = {};
    (events || []).forEach(function (e) {
      var k = key(e);
      if (gone[k] || seen[k]) return;
      seen[k] = true;
      out.push(changed[k] || e);
    });
    (u['new'] || []).concat(u.changed || []).forEach(function (e) {
      var k = key(e);
      if (seen[k] || gone[k]) return;
      seen[k] = true;
      out.push(e);
    });
    return out;
  }

  function hhmm(iso) {
    var ms = parseIso(String(iso == null ? '' : iso));
    if (!isFinite(ms)) return '--:--';
    var d = new Date(ms);
    return pad2(d.getUTCHours()) + ':' + pad2(d.getUTCMinutes());
  }

  function nameOf(event, which) {
    var n = event[which + '_name'];
    return n ? String(n) : 'NORAD ' + event[which + '_norad_id'];
  }

  function intelLine(event) {
    var miss = Number(event.miss_distance_km);
    return 'New ' + event.risk + ' conjunction: ' + nameOf(event, 'primary') + ' and ' +
      nameOf(event, 'secondary') + ' at ' + hhmm(event.tca) + ' UTC, ' +
      (isFinite(miss) ? miss.toFixed(2) : '?') + ' km';
  }

  // The status line from what the server last said and what the socket is doing.
  function statusText(s) {
    var st = s || {};
    if (st.enabled === false) return 'Live screen off on this server (SDA_LIVE_SCREEN=0).';
    if (st.socket === 'retrying') {
      return 'Live screen: connection lost, retrying in ' + Math.round((st.retryMs || 0) / 1000) +
        ' s' + (st.generated ? ' (showing the run of ' + hhmm(st.generated) + ' UTC)' : '') + '.';
    }
    if (st.socket !== 'live') return 'Live screen: connecting...';
    var n = st.count || 0;
    var total = st.total > n ? st.total : n;
    var head = '';
    if (st.generated) {
      head = 'Live screen: ' + total + ' event' + (total === 1 ? '' : 's') +
        (total > n ? ' (the ' + n + ' most urgent shown)' : '') +
        (st.formations ? ' (' + st.formations + ' in docked or co-orbiting sets)' : '') +
        ', run ' + hhmm(st.generated) + ' UTC';
    }
    if (st.error) {
      return 'Live screen failed: ' + st.error + (head ? '. Still showing ' + n +
        ' events from ' + hhmm(st.generated) + ' UTC.' : '. No earlier run to show.');
    }
    if (st.running) return (head ? head + '. ' : '') + 'Screening the catalog now...';
    if (head) return head + '.';
    if (st.automatic === false) {
      return 'Live screen idle: this server is offline, so no refresh starts one. ' +
        'RUN NOW screens the catalog it holds.';
    }
    return 'Live screen: first run after the catalog loads.';
  }

  function backoff(previousMs) {
    if (!previousMs) return BACKOFF_FIRST_MS;
    return Math.min(BACKOFF_MAX_MS, previousMs * 2);
  }

  function wsUrl(loc) {
    var proto = loc && loc.protocol === 'https:' ? 'wss:' : 'ws:';
    return proto + '//' + (loc ? loc.host : 'localhost') + WS_PATH;
  }

  function el(tag, cls, text) {
    var e = global.document.createElement(tag);
    if (cls) e.className = cls;
    if (text !== undefined && text !== null) e.textContent = String(text);
    return e;
  }

  // ---------------------------------------------------------------------
  // The module
  // ---------------------------------------------------------------------

  function createModule(ctx) {
    var m = {
      events: [], follow: true, stopped: false, sock: null, timer: null, retryMs: 0,
      state: { socket: 'connecting', enabled: true, automatic: true, generated: null,
        error: null, running: false, count: 0 },
      statusEl: null, followBox: null, runBtn: null, scopeEl: null
    };

    function note(msg) {
      try { if (typeof ctx.addIntelItem === 'function') ctx.addIntelItem(msg); } catch (e) {
        /* keep going */
      }
    }

    function render() {
      m.state.count = m.events.length;
      m.state.formations = m.events.filter(function (e) { return e.formation_excluded; }).length;
      if (m.statusEl) m.statusEl.textContent = statusText(m.state);
      if (m.runBtn) {
        m.runBtn.disabled = !!m.state.running || m.state.enabled === false ||
          m.state.socket !== 'live';
      }
      if (m.scopeEl && m.state.hours) {
        m.scopeEl.textContent = 'Whole catalog, next ' + m.state.hours + ' h, under ' +
          m.state.threshold_km + ' km. SGP4 (WGS72); Pc from a TLE-age covariance ' +
          'estimate. Elements: ' + (m.state.catalog || 'the server catalog') + '.';
      }
    }

    function push() {
      if (!m.follow || typeof ctx.setConjunctions !== 'function') return;
      try { ctx.setConjunctions(m.events.slice()); } catch (e) { /* the page keeps its own */ }
    }

    function onMessage(raw) {
      var msg;
      try { msg = typeof raw === 'string' ? JSON.parse(raw) : raw; } catch (e) { return; }
      if (!msg || typeof msg !== 'object') return;
      m.retryMs = 0;
      if (msg.type === 'snapshot') {
        m.state.enabled = msg.enabled !== false;
        m.state.automatic = msg.automatic !== false;
        m.state.hours = msg.hours;
        m.state.threshold_km = msg.threshold_km;
        m.state.catalog = msg.catalog;
        m.state.generated = msg.generated || null;
        m.state.error = msg.error || null;
        m.state.running = !!msg.running;
        m.state.total = msg.total;
        m.events = Array.isArray(msg.events) ? msg.events.slice() : [];
        if (m.state.generated) push();
      } else if (msg.type === 'update') {
        m.state.running = false;
        m.state.error = msg.error || null;
        if (msg.generated) m.state.generated = msg.generated;
        if (typeof msg.total === 'number') m.state.total = msg.total;
        m.events = merge(m.events, msg);
        // Docked and co-orbiting sets are flagged by the pipeline; they stay on the
        // globe but are not announced as new threats.
        var loud = (msg['new'] || []).filter(function (e) {
          return LOUD[e.risk] && !e.formation_excluded;
        });
        loud.slice(0, MAX_INTEL_PER_UPDATE).forEach(function (e) { note(intelLine(e)); });
        if (loud.length > MAX_INTEL_PER_UPDATE) {
          note('Live screen: ' + (loud.length - MAX_INTEL_PER_UPDATE) +
            ' more new HIGH or CRITICAL conjunctions');
        }
        if (msg.error) note('Live conjunction screen failed: ' + msg.error);
        else push();
      }
      render();
    }

    function schedule() {
      if (m.stopped || m.state.enabled === false) return;
      m.retryMs = backoff(m.retryMs);
      m.state.socket = 'retrying';
      m.state.retryMs = m.retryMs;
      render();
      m.timer = global.setTimeout(connect, m.retryMs);
    }

    function connect() {
      m.timer = null;
      if (m.stopped || typeof global.WebSocket !== 'function') return;
      var sock;
      try { sock = new global.WebSocket(wsUrl(global.location)); } catch (e) {
        schedule();
        return;
      }
      m.sock = sock;
      sock.onopen = function () {
        m.state.socket = 'live';
        try { sock.send(JSON.stringify({ norad_ids: null })); } catch (e) { /* closes next */ }
        render();
      };
      sock.onmessage = function (ev) { if (sock === m.sock) onMessage(ev.data); };
      sock.onclose = function () {
        if (sock !== m.sock) return;
        m.sock = null;
        if (m.state.enabled === false) { render(); return; }
        // A socket that never opened keeps doubling; one that delivered starts over.
        schedule();
      };
      sock.onerror = function () { /* onclose follows */ };
    }

    function runNow() {
      if (typeof global.fetch !== 'function') return;
      m.state.running = true;
      m.state.error = null;
      render();
      global.fetch((ctx.api || '') + RUN_PATH, { method: 'POST' }).then(function (r) {
        if (r.status === 409) return;
        if (!r.ok) throw new Error('HTTP ' + r.status);
      }).catch(function (e) {
        m.state.running = false;
        m.state.error = 'the run did not start (' + e.message + ')';
        render();
      });
    }

    function setFollow(on) {
      m.follow = !!on;
      if (m.followBox) m.followBox.checked = m.follow;
      if (m.follow && m.state.generated) push();
    }

    function buildPanel() {
      if (!ctx.mount || typeof ctx.mount.appendChild !== 'function') return;
      var root = el('div', 'panel');
      var body = el('div', 'panel-body');
      m.statusEl = el('div', 'cl-status', '');
      m.statusEl.style.fontSize = '10px';
      var row = el('div', 'cl-row');
      var lab = el('label', null, '');
      m.followBox = el('input', null, null);
      m.followBox.type = 'checkbox';
      m.followBox.checked = true;
      m.followBox.addEventListener('change', function () { setFollow(!!m.followBox.checked); });
      lab.appendChild(m.followBox);
      lab.appendChild(global.document.createTextNode(' Show on globe'));
      lab.title = 'Draw each pushed screen as the conjunction markers on the globe';
      // The page's own button style, sized to sit beside the checkbox.
      m.runBtn = el('button', 'btn-action cl-run', 'RUN NOW');
      m.runBtn.setAttribute('type', 'button');
      m.runBtn.title = 'Screen the whole catalog now; the result is pushed when it finishes';
      m.runBtn.style.marginLeft = '8px';
      m.runBtn.style.width = 'auto';
      m.runBtn.style.padding = '3px 10px';
      m.runBtn.style.fontSize = '9px';
      m.runBtn.style.marginTop = '0';
      row.style.display = 'flex';
      row.style.alignItems = 'center';
      row.style.margin = '6px 0';
      m.runBtn.addEventListener('click', runNow);
      row.appendChild(lab);
      row.appendChild(m.runBtn);
      m.scopeEl = el('div', 'cl-scope', '');
      m.scopeEl.style.fontSize = '9px';
      m.scopeEl.style.opacity = '0.7';
      body.appendChild(m.statusEl);
      body.appendChild(row);
      body.appendChild(m.scopeEl);
      root.appendChild(el('h3', null, PANEL_TITLE));
      root.appendChild(body);
      ctx.mount.appendChild(root);
    }

    function stop() {
      m.stopped = true;
      if (m.timer) { global.clearTimeout(m.timer); m.timer = null; }
      if (m.sock) {
        var s = m.sock;
        m.sock = null;
        try { s.close(); } catch (e) { /* already closed */ }
      }
    }

    buildPanel();
    render();
    m.connect = connect;
    m.stop = stop;
    m.onMessage = onMessage;
    m.setFollow = setFollow;
    m.runNow = runNow;
    return m;
  }

  var current = null;

  function init(ctx) {
    try {
      if (!ctx || typeof ctx !== 'object' || ctx.isStatic) return false;
      if (current) current.stop();
      current = createModule(ctx);
      current.connect();
      return true;
    } catch (err) {
      return false;
    }
  }

  global.SDAConjLive = {
    init: init,
    setEnabled: function (on) { if (current) current.setFollow(on); },
    stop: function () { if (current) current.stop(); },
    events: function () { return current ? current.events.slice() : []; },
    _module: function () { return current; },
    key: key,
    merge: merge,
    intelLine: intelLine,
    statusText: statusText,
    backoff: backoff,
    wsUrl: wsUrl,
    BACKOFF_FIRST_MS: BACKOFF_FIRST_MS,
    BACKOFF_MAX_MS: BACKOFF_MAX_MS
  };
})(typeof window !== 'undefined' ? window : this);
