// Cesium ion and Google content: off until a person turns it on, in this tab, this load.
//
// The launcher (scripts/launch.ps1 -UseMapKeys) opens the page with a secret made for
// that run after the # of the address, which a browser does not send. It is taken out of
// the address here, before anything else reads it, and kept for the tab. GET /api/config
// gives the keys only to a request that carries it, and that request is made only when a
// person presses the button: a click the browser itself marks as a person's (isTrusted).
// A share link, a saved view, a saved setting, a reload or the assistant has no such
// click, and a browser under automation (navigator.webdriver) is refused outright.
//
//   SDAIonGate.person(event)          a real click or key press by a person
//   SDAIonGate.turnOn(what, event)    'google' (3D cities) or 'terrain' -> {ok, reason}
//   SDAIonGate.turnOff(what)
//   SDAIonGate.allows(what)           may it draw now
//   SDAIonGate.config()               the keys, null unless something is on
//   SDAIonGate.available()            this tab was opened by the launcher
//   SDAIonGate.onChange(fn)

(function (global) {
  'use strict';

  var HEADER = 'X-Vantage-Launch';
  var STORE = 'sda.launch';        // sessionStorage: this tab only, gone with the server's run
  var SECRET = /^[A-Za-z0-9_-]{32,128}$/;
  var WHAT = { google: true, terrain: true };
  var NO_SECRET = 'Cesium and Google content needs the page the launcher opens: start the server with ' +
    'scripts/launch.ps1 -UseMapKeys.';
  var NOT_A_PERSON = 'Cesium and Google content is turned on by hand, with the button in this tab.';
  var AUTOMATED = 'Cesium and Google content does not draw in a browser under automation.';
  var NO_KEY = 'This server was not handed a key for that. scripts/launch.ps1 -SetKeys saves one.';

  var m = { secret: '', on: {}, config: null, fns: [], gen: { google: 0, terrain: 0 } };

  function automated() {
    var nav = global.navigator;
    return !nav || nav.webdriver === true;
  }

  function session(value) {
    try {
      var s = global.sessionStorage;
      if (value === undefined) return s.getItem(STORE) || '';
      if (value) s.setItem(STORE, value);
      else s.removeItem(STORE);
    } catch (e) { /* no storage: the secret lives until the next load */ }
    return '';
  }

  // Out of the address and the tab's history before another script can read it.
  function takeSecret() {
    var loc = global.location;
    var found = '';
    var rest = [];
    String((loc && loc.hash) || '').replace(/^#/, '').split('&').forEach(function (part) {
      if (part.indexOf('launch=') === 0) found = part.slice(7);
      else if (part) rest.push(part);
    });
    if (found) {
      var hash = rest.length ? '#' + rest.join('&') : '';
      try {
        global.history.replaceState(null, '', String(loc.pathname || '') + String(loc.search || '') + hash);
      } catch (e) { loc.hash = hash; }
    }
    if (automated()) { session(''); return; }
    if (SECRET.test(found)) session(found);
    else found = session();
    m.secret = SECRET.test(found) ? found : '';
  }

  function person(event) {
    return !!event && event.isTrusted === true;
  }

  function hasKey(what, config) {
    if (what === 'terrain') return !!config.cesium_ion_token;
    return !!(config.google_maps_api_key || config.cesium_ion_token);
  }

  function changed() {
    m.fns.forEach(function (fn) { try { fn(); } catch (e) { /* the gate stands */ } });
  }

  function no(reason) { return Promise.resolve({ ok: false, reason: reason }); }

  function turnOn(what, event) {
    if (WHAT[what] !== true) return no('There is nothing called that.');
    if (automated()) return no(AUTOMATED);
    if (!person(event)) return no(NOT_A_PERSON);
    if (!m.secret) return no(NO_SECRET);
    var gen = ++m.gen[what];
    var headers = {};
    headers[HEADER] = m.secret;
    return Promise.resolve(global.fetch('/api/config', { headers: headers, cache: 'no-store',
      credentials: 'omit', redirect: 'error', referrerPolicy: 'same-origin' })).then(function (r) {
      return r.ok ? r.json() : {};
    }).then(function (config) {
      if (!config || !hasKey(what, config)) return { ok: false, reason: NO_KEY };
      // Turned off, or asked again, while the server was answering.
      if (gen !== m.gen[what]) return { ok: false, reason: '' };
      m.config = config;
      m.on[what] = true;
      changed();
      return { ok: true, reason: '' };
    }, function () { return { ok: false, reason: 'The server did not answer, so nothing was turned on.' }; });
  }

  function turnOff(what) {
    if (WHAT[what] !== true) return;
    m.gen[what]++;
    delete m.on[what];
    if (!Object.keys(m.on).length) {
      m.config = null;
      var C = global.Cesium;
      if (C && C.Ion) C.Ion.defaultAccessToken = undefined;
    }
    changed();
  }

  function allows(what) {
    return m.on[what] === true && !!m.config && !automated();
  }

  takeSecret();

  global.SDAIonGate = {
    person: person, turnOn: turnOn, turnOff: turnOff, allows: allows,
    available: function () { return !!m.secret && !automated(); },
    config: function () { return Object.keys(m.on).length && !automated() ? m.config : null; },
    onChange: function (fn) { m.fns.push(fn); },
    NO_SECRET: NO_SECRET, NOT_A_PERSON: NOT_A_PERSON, AUTOMATED: AUTOMATED, NO_KEY: NO_KEY, HEADER: HEADER
  };
})(typeof window !== 'undefined' ? window : this);
