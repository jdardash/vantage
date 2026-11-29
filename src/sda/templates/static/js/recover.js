// When the picture stops: a lost WebGL context, a render error, or no WebGL at all.
//
// A graphics driver restart, a GPU process that ran out of memory or a laptop changing
// graphics cards takes the WebGL context away, and everything drawn with it. Cesium has no
// way back from that: it stops and lays a grey error panel over the page. Here the panel is
// off (showRenderLoopErrors), a card says what happened, the whole view (camera, layers,
// time, basemap, what is selected) is written to the address, and the page and viewer are
// built again from it. A render error with the context still there is tried again first.
//
// Three losses in three minutes, or five in the tab's life, is a machine that cannot draw
// this, so the card stays and asks instead of going round and round. It also asks when the
// browser keeps nothing for the tab (the count would be lost, and the page would reload for
// ever), and when a reload would lose work: a module says what it holds with unsaved(), and
// what it can hand over as plain data is put back after the reload without asking.
//
//   SDARecover.unsaved(key, read, put, save)
//     read() -> null, or { what: 'a recording', state: plain data or undefined }
//     put(state)   after the reload
//     save()       for what can be saved now and not handed over; may return a promise

(function (global) {
  'use strict';

  var STORE = 'sda.recover.v1';
  var WINDOW_MS = 180000;
  var MAX_LOSSES = 3;
  var MAX_LIFE = 5;
  var STATE_CHARS = 1500000;
  var MAX_RETRIES = 3;
  var RETRY_WINDOW_MS = 20000;
  var WAIT_MS = 2500;     // for the browser to give the context back before building again
  var CHECK_MS = 500;
  var SHOW_MS = 900;      // the card is never only a flash

  var m = { card: null, lost: false, losses: 0, retries: [], opts: {}, work: {}, back: null };

  function store(v) {
    try {
      var s = global.sessionStorage;
      if (v === undefined) return JSON.parse(s.getItem(STORE) || 'null') || {};
      s.setItem(STORE, JSON.stringify(v));
      return JSON.parse(s.getItem(STORE)) ? v : null;
    } catch (e) { return v === undefined ? {} : null; }
  }

  function unsaved(key, read, put, save) {
    m.work[key] = { read: read, put: put, save: save };
    giveBack(key);
  }

  function giveBack(key) {
    var w = m.work[key];
    if (!m.back || !w || typeof w.put !== 'function' || !Object.prototype.hasOwnProperty.call(m.back, key)) return;
    var state = m.back[key];
    delete m.back[key];
    try { w.put(state); } catch (e) { /* the page has changed; the rest is back */ }
  }

  // What a reload would take: { state by key, words for what cannot be handed over, savers }.
  function held() {
    var out = { state: {}, lost: [], save: [] };
    Object.keys(m.work).forEach(function (key) {
      var w = m.work[key], r = null;
      try { r = w.read(); } catch (e) { r = null; }
      if (!r) return;
      var text = r.state === undefined || typeof w.put !== 'function' ? '' : JSON.stringify(r.state);
      if (text && text.length < STATE_CHARS) { out.state[key] = r.state; return; }
      out.lost.push(r.what);
      if (typeof w.save === 'function') out.save.push({ what: r.what, run: w.save });
    });
    return out;
  }

  function el(tag, cls, text) {
    var n = global.document.createElement(tag);
    if (cls) n.className = cls;
    if (text) n.textContent = text;
    return n;
  }

  // action: one button, a list of them, or none (a bar that says it is under way).
  function card(title, text, action) {
    var doc = global.document;
    if (m.card && m.card.parentNode) m.card.parentNode.removeChild(m.card);
    var back = el('div', 'sda-recover');
    var box = el('div', 'sda-recover-card');
    box.setAttribute('role', 'alertdialog');
    box.setAttribute('aria-label', title);
    box.appendChild(el('h2', '', title));
    box.appendChild(el('p', '', text));
    if (action) {
      [].concat(action).forEach(function (a) {
        var b = el('button', '', a.label);
        b.setAttribute('type', 'button');
        b.addEventListener('click', a.run);
        box.appendChild(b);
      });
    } else box.appendChild(el('div', 'sda-recover-bar'));
    back.appendChild(box);
    doc.body.appendChild(back);
    m.card = back;
    return back;
  }

  function keepView() {
    var hash = '';
    try { hash = m.opts.save ? m.opts.save() : ''; } catch (e) { hash = ''; }
    if (hash) {
      try { global.history.replaceState(null, '', global.location.pathname + global.location.search + '#' + hash); }
      catch (e) { try { global.location.hash = hash; } catch (err) { /* the view is lost, the page is not */ } }
    }
    var on = global.document.querySelector ? global.document.querySelector('.eu-rail-btn.eu-on[data-group]') : null;
    return on ? on.getAttribute('data-group') : '';
  }

  function again() { global.location.reload(); }

  function lost(why) {
    if (m.lost) return;
    m.lost = true;
    m.losses++;
    var now = Date.now();
    var s = store();
    var times = (s.times || []).filter(function (t) { return now - t < WINDOW_MS; });
    times.push(now);
    var life = (s.life || 0) + 1;
    var work = held();
    var kept = { times: times, life: life, group: keepView(), back: true, work: work.state };
    var often = times.length > MAX_LOSSES || life > MAX_LIFE;
    if (often) kept.times = [];
    var works = store(kept) !== null;
    if (!works && Object.keys(work.state).length) {
      // Too big for the tab's storage, or none: then it is lost like the rest.
      Object.keys(work.state).forEach(function (key) { work.lost.push(read(key)); });
      kept.work = {};
      works = store(kept) !== null;
    }
    var left = work.lost.length ? ' Reloading loses ' + work.lost.join(' and ') + '.' : '';
    if (often || !works || left) {
      var buttons = work.save.map(function (w) {
        return { label: 'Save ' + w.what + ' first', run: function () {
          Promise.resolve().then(w.run).then(again, function () {
            card('That could not be saved', 'Reloading loses ' + w.what + '.', { label: 'Reload now', run: again });
          });
        } };
      });
      buttons.push({ label: left ? 'Reload and lose it' : 'Try again', run: again });
      card(often ? 'The globe keeps stopping' : 'The globe stopped',
        (often ? 'The graphics driver has stopped drawing ' + (times.length > MAX_LOSSES ? times.length + ' times in three minutes'
          : life + ' times in this tab') + ', most often because the computer is short of memory. Close other heavy ' +
          'tabs or programs, then try again. '
          : 'The picture is gone and the page has to load again to draw it. ') +
        'Your view is kept in the address.' + left, buttons);
      return;
    }
    card('Putting your view back', why === 'error' ?
      'Drawing stopped on an error. The globe is starting again where you were.' :
      'The graphics driver restarted, which wipes the picture. The globe is starting again where you were.');
    var went = false;
    function go() { if (!went) { went = true; again(); } }
    m.restored = function () { global.setTimeout(go, SHOW_MS); };
    global.setTimeout(go, why === 'error' ? SHOW_MS : WAIT_MS);
  }

  function read(key) {
    try { return m.work[key].read().what; } catch (e) { return key; }
  }

  function isLost(scene) {
    try { return !!scene.context._gl.isContextLost(); } catch (e) { return false; }
  }

  function start(C, viewer, opts) {
    m.opts = opts || {};
    var scene = viewer.scene;
    var canvas = scene.canvas;
    canvas.addEventListener('webglcontextlost', function (e) {
      if (e && e.preventDefault) e.preventDefault(); // lets the browser give it back
      viewer.useDefaultRenderLoop = false;
      lost('context');
    });
    canvas.addEventListener('webglcontextrestored', function () { if (m.restored) m.restored(); });
    var due = false; // a retry is on its way
    function stopped(error) {
      if (m.lost || due) return;
      // The event for a lost context comes after the render that met it.
      if (isLost(scene)) { lost('context'); return; }
      var now = Date.now();
      m.retries = m.retries.filter(function (t) { return now - t < RETRY_WINDOW_MS; });
      m.retries.push(now);
      try { global.console.warn('Vantage: render error, drawing again. ' + error); } catch (e) { /* quiet */ }
      if (m.retries.length > MAX_RETRIES) { lost('error'); return; }
      due = true;
      global.setTimeout(function () { due = false; if (!m.lost) viewer.useDefaultRenderLoop = true; }, 50);
    }
    scene.renderError.addEventListener(function (sc, error) { stopped(error); });
    // An error thrown by a listener (preRender, clock tick) stops the loop without raising
    // renderError, and nothing would ever start it again.
    global.setInterval(function () {
      if (!viewer.useDefaultRenderLoop && !(viewer.isDestroyed && viewer.isDestroyed())) stopped('the loop had stopped');
    }, CHECK_MS);
    return true;
  }

  // After the page is built again: the drawer that was open, and one quiet line.
  function restore() {
    var s = store();
    if (!s.back) return false;
    store({ times: s.times || [], life: s.life || 0 });
    m.back = s.work || null;
    Object.keys(m.work).forEach(giveBack);
    var ui = global.SDAEarthUI;
    if (ui && s.group && typeof ui.open === 'function') ui.open(s.group);
    if (ui && typeof ui.snack === 'function') ui.snack('Your view is back. The graphics driver had restarted.');
    return true;
  }

  // The viewer could not be made at all. True when it was about graphics and a card is up.
  function failed(error) {
    var text = String((error && error.message) || error || '');
    if (!/webgl|context|gpu/i.test(text)) return false;
    card('3D graphics did not start', 'The globe needs WebGL, and this browser would not give it. Turn on hardware ' +
      'acceleration in the browser settings, or close other 3D pages, then try again.', { label: 'Try again', run: again });
    return true;
  }

  global.SDARecover = { start: start, restore: restore, failed: failed, lost: lost, unsaved: unsaved,
    count: function () { return m.losses; }, MAX_LOSSES: MAX_LOSSES, MAX_LIFE: MAX_LIFE, MAX_RETRIES: MAX_RETRIES };
})(typeof window !== 'undefined' ? window : this);
