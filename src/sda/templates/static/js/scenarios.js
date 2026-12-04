// Saved scenarios for the Vantage globe: a named snapshot of the whole page
// that can be opened again later, or handed to someone else as a file.
//
// A scenario is the share-link hash (camera, simulation time and speed, visible
// layers, selected satellite, pinned contacts, catalog group, camera mode,
// basemap) plus every setting the globe modules keep in localStorage under
// `sda.` keys (map tools, orbit colours, watchlist, camera favourites, ...).
// Opening one writes those settings back, then sets the hash and reloads, so
// each module starts the way it was saved and the page applies the hash the
// same way it applies a shared link.
//
//   Scenario = {v: 1, id, name, saved: ISO string, hash, settings: {key: text}}
//
// Imported files are someone else's text. Only `sda.` keys with string values
// get in, never the scenario list's own key, and nothing over 64 KB. Names are
// only ever put on the page with textContent. Ideas (not code) from the
// scenario manager in keeptrack.space (AGPL): a named scenario with its own
// simulation time, exported as a file.

(function (global) {
  'use strict';

  var STORE_KEY = 'sda.scenarios.v1';
  var PREFIX = 'sda.';
  var VERSION = 1;
  var MAX_SCENARIOS = 50;
  var MAX_CHARS = 65536;
  var MAX_NAME = 80;
  var STYLE_ID = 'sda-scenarios-style';
  var CONFIRM_MS = 4000;

  var MSG = {
    notScenario: 'Not a scenario file.',
    tooBig: 'The file is larger than 64 KB.',
    limit: MAX_SCENARIOS + ' scenarios is the limit; delete one first.',
    ownKey: 'A scenario cannot replace the scenario list.',
    full: 'The browser would not store it: its storage is full or blocked.',
    viewTooBig: 'This view is larger than 64 KB and cannot be saved.'
  };

  var seq = 0;
  function newId() {
    seq += 1;
    return Date.now().toString(36) + '-' + seq.toString(36);
  }

  function isObject(o) { return !!o && typeof o === 'object' && !Array.isArray(o); }

  function shortKey(k) { return k.length > 60 ? k.slice(0, 57) + '...' : k; }

  function cleanName(name) {
    return String(name == null ? '' : name).replace(/[\u0000-\u001f\u007f]+/g, ' ')
      .replace(/\s+/g, ' ').trim().slice(0, MAX_NAME);
  }

  function cleanHash(hash) {
    return String(hash == null ? '' : hash).replace(/^#/, '')
      .replace(/[\u0000-\u001f\u007f\s]+/g, '');
  }

  // The first thing wrong with a settings object, as a sentence, or null.
  function settingsError(settings) {
    if (!isObject(settings)) return MSG.notScenario;
    var keys = Object.keys(settings);
    for (var i = 0; i < keys.length; i++) {
      var k = keys[i];
      if (k === STORE_KEY) return MSG.ownKey;
      if (k.indexOf(PREFIX) !== 0) return 'Setting ' + shortKey(k) + " is not one of this app's.";
      if (typeof settings[k] !== 'string') return 'Setting ' + shortKey(k) + ' is not text.';
    }
    return null;
  }

  function copySettings(settings) {
    var out = {};
    Object.keys(settings).sort().forEach(function (k) { out[k] = settings[k]; });
    return out;
  }

  // A parsed object as a clean scenario, or {error}. Used for stored and
  // imported scenarios alike, so a list edited by hand is checked the same way.
  function normalize(o) {
    if (!isObject(o) || o.v !== VERSION || typeof o.name !== 'string' ||
        typeof o.hash !== 'string') {
      return { error: MSG.notScenario };
    }
    var bad = settingsError(o.settings);
    if (bad) return { error: bad };
    var saved = typeof o.saved === 'string' ? new Date(o.saved) : null;
    return { scenario: {
      v: VERSION,
      id: typeof o.id === 'string' && o.id ? o.id.slice(0, 40) : newId(),
      name: cleanName(o.name) || 'Imported scenario',
      saved: saved && !isNaN(saved.getTime()) ? saved.toISOString() : new Date().toISOString(),
      hash: cleanHash(o.hash),
      settings: copySettings(o.settings)
    } };
  }

  function size(s) { return JSON.stringify(s).length; }

  // ---------------------------------------------------------------------
  // Settings, store, restore
  // ---------------------------------------------------------------------

  // Every `sda.` key in a Web Storage object except the scenario list itself
  // (and the write probes some modules set and remove at once).
  function captureSettings(storage) {
    var out = {};
    if (!storage) return out;
    var keys = [];
    var n = 0;
    try { n = Number(storage.length) || 0; } catch (e) { n = 0; }
    for (var i = 0; i < n; i++) {
      var k = null;
      try { k = storage.key(i); } catch (e) { k = null; }
      if (typeof k !== 'string' || k.indexOf(PREFIX) !== 0 || k === STORE_KEY) continue;
      if (/\.probe$/.test(k)) continue;
      keys.push(k);
    }
    keys.sort().forEach(function (k) {
      var v = null;
      try { v = storage.getItem(k); } catch (e) { v = null; }
      if (typeof v === 'string') out[k] = v;
    });
    return out;
  }

  function createStore(storage) {
    function read() {
      var raw = null;
      try { raw = storage.getItem(STORE_KEY); } catch (e) { raw = null; }
      var arr;
      try { arr = raw ? JSON.parse(raw) : []; } catch (e) { arr = []; }
      if (!Array.isArray(arr)) arr = [];
      var out = [];
      var seen = {};
      arr.forEach(function (o) {
        var r = normalize(o);
        if (!r.scenario || seen[r.scenario.id]) return;
        seen[r.scenario.id] = true;
        out.push(r.scenario);
      });
      return out.slice(0, MAX_SCENARIOS);
    }

    function write(list) {
      try {
        storage.setItem(STORE_KEY, JSON.stringify(list));
        return true;
      } catch (e) {
        return false;
      }
    }

    function find(list, id) {
      for (var i = 0; i < list.length; i++) if (list[i].id === id) return i;
      return -1;
    }

    function defaultName(list) {
      var taken = {};
      list.forEach(function (s) { taken[s.name] = true; });
      var n = list.length + 1;
      while (taken['Scenario ' + n]) n += 1;
      return 'Scenario ' + n;
    }

    function add(list, scenario) {
      list.push(scenario);
      if (!write(list)) return { ok: false, error: MSG.full };
      return { ok: true, scenario: scenario };
    }

    return {
      list: function () { return read(); },

      save: function (name, hash, settings) {
        var list = read();
        if (list.length >= MAX_SCENARIOS) return { ok: false, error: MSG.limit };
        settings = settings || {};
        var bad = settingsError(settings);
        if (bad) return { ok: false, error: bad };
        var s = { v: VERSION, id: newId(), name: cleanName(name) || defaultName(list),
          saved: new Date().toISOString(), hash: cleanHash(hash),
          settings: copySettings(settings) };
        // A setting too large for one scenario (a big drawing set) is left out
        // and named, largest first, rather than failing the whole save.
        var skipped = [];
        while (size(s) > MAX_CHARS) {
          var keys = Object.keys(s.settings);
          if (!keys.length) return { ok: false, error: MSG.viewTooBig };
          keys.sort(function (a, b) { return s.settings[b].length - s.settings[a].length; });
          skipped.push(keys[0]);
          delete s.settings[keys[0]];
        }
        var r = add(list, s);
        if (r.ok) r.skipped = skipped;
        return r;
      },

      remove: function (id) {
        var list = read();
        var at = find(list, id);
        if (at < 0) return false;
        list.splice(at, 1);
        return write(list);
      },

      rename: function (id, name) {
        var clean = cleanName(name);
        if (!clean) return false;
        var list = read();
        var at = find(list, id);
        if (at < 0) return false;
        list[at].name = clean;
        return write(list);
      },

      // Indented when that still fits under 64 KB, so the file reads well and
      // always imports again.
      exportJson: function (id) {
        var list = read();
        var at = find(list, id);
        if (at < 0) return '';
        var pretty = JSON.stringify(list[at], null, 2);
        return pretty.length <= MAX_CHARS ? pretty : JSON.stringify(list[at]);
      },

      importJson: function (text) {
        if (typeof text !== 'string') return { ok: false, error: MSG.notScenario };
        if (text.length > MAX_CHARS) return { ok: false, error: MSG.tooBig };
        var o;
        try { o = JSON.parse(text); } catch (e) { return { ok: false, error: MSG.notScenario }; }
        var r = normalize(o);
        if (!r.scenario) return { ok: false, error: r.error };
        var list = read();
        if (list.length >= MAX_SCENARIOS) return { ok: false, error: MSG.limit };
        r.scenario.id = newId();
        return add(list, r.scenario);
      }
    };
  }

  // Writes the scenario's settings, then opens its hash. A scenario that fails
  // the import checks (a list edited by hand) is refused before anything is written.
  function restore(storage, scenario, open) {
    var bad = isObject(scenario) ? settingsError(scenario.settings) : MSG.notScenario;
    if (bad) return { ok: false, error: bad };
    var failed = [];
    Object.keys(scenario.settings).forEach(function (k) {
      try { storage.setItem(k, scenario.settings[k]); } catch (e) { failed.push(k); }
    });
    open('#' + cleanHash(scenario.hash));
    return { ok: true, failed: failed };
  }

  // ---------------------------------------------------------------------
  // A one-line summary of what a scenario holds
  // ---------------------------------------------------------------------

  function parseHash(hash) {
    var out = {};
    cleanHash(hash).split('&').forEach(function (p) {
      var eq = p.indexOf('=');
      if (eq <= 0) return;
      try { out[p.slice(0, eq)] = decodeURIComponent(p.slice(eq + 1)); } catch (e) { /* drop */ }
    });
    return out;
  }

  function plural(n, word) { return n + ' ' + word + (n === 1 ? '' : 's'); }

  function describe(scenario) {
    if (!isObject(scenario)) return '';
    var q = parseHash(scenario.hash);
    var parts = [];
    if (q.c) {
      var c = q.c.split(',').map(Number);
      if (c.length >= 3 && isFinite(c[0]) && isFinite(c[1]) && isFinite(c[2])) {
        parts.push(Math.abs(c[1]).toFixed(2) + (c[1] >= 0 ? 'N ' : 'S ') +
          Math.abs(c[0]).toFixed(2) + (c[0] >= 0 ? 'E' : 'W') + ' at ' +
          (c[2] >= 10000 ? Math.round(c[2] / 1000) + ' km' : Math.round(c[2]) + ' m'));
      }
    }
    if (q.l !== undefined) {
      var n = q.l ? q.l.split(',').filter(Boolean).length : 0;
      parts.push(n ? plural(n, 'layer') : 'no layers');
    }
    if (q.sel && /^\d+$/.test(q.sel)) parts.push('satellite ' + q.sel);
    if (q.r) parts.push(plural(q.r.split(',').filter(Boolean).length, 'contact'));
    if (q.g) parts.push('group ' + q.g.slice(0, 40));
    var when = '';
    if (q.t === 'live') {
      when = 'live time';
    } else if (q.t) {
      var d = new Date(q.t);
      if (!isNaN(d.getTime())) {
        var iso = d.toISOString();
        when = iso.slice(0, 10) + ' ' + iso.slice(11, 16) + ' UTC';
      }
    }
    if (when && q.x && isFinite(Number(q.x))) when += ' at x' + Number(q.x);
    if (when) parts.push(when);
    var settings = isObject(scenario.settings) ? Object.keys(scenario.settings).length : 0;
    parts.push(plural(settings, 'module setting'));
    return parts.join('; ');
  }

  function fileName(name) {
    var base = String(name || '').replace(/[^A-Za-z0-9 ._-]+/g, '_').replace(/\s+/g, ' ')
      .replace(/^[ ._]+|[ ._]+$/g, '').slice(0, 60);
    return (base || 'scenario') + '.vantage.json';
  }

  // ---------------------------------------------------------------------
  // Panel
  // ---------------------------------------------------------------------

  var CSS = [
    '.sdascen-row { display: flex; gap: 6px; align-items: center; margin: 4px 0; }',
    '.sdascen-row input[type=text], .sdascen-rename { flex: 1; min-width: 0;',
    '  background: rgba(0,0,0,0.6); color: inherit; border: 1px solid rgba(138,180,248,0.35);',
    '  font: inherit; font-size: 10px; padding: 3px 6px; }',
    '.sdascen button { background: rgba(0,0,0,0.6); color: inherit; cursor: pointer;',
    '  border: 1px solid rgba(138,180,248,0.35); font: inherit; font-size: 9px;',
    '  letter-spacing: 1px; padding: 2px 6px; }',
    '.sdascen button:hover { border-color: var(--hud-color, #8ab4f8); }',
    '.sdascen button.sdascen-warn { border-color: #ff4040; color: #ff6060; }',
    '.sdascen-list { max-height: 340px; overflow-y: auto; margin: 6px 0; }',
    '.sdascen-item { border-top: 1px solid rgba(138,180,248,0.15); padding: 5px 0; }',
    '.sdascen-name { color: var(--hud-color, #8ab4f8); font-size: 11px; word-break: break-word; }',
    '.sdascen-meta, .sdascen-hint { color: var(--hud-dim, #a5abb3); font-size: 9px;',
    '  line-height: 1.4; margin: 2px 0; word-break: break-word; }',
    '.sdascen-status { font-size: 9px; min-height: 12px; margin-top: 4px; }',
    '.sdascen-file { display: none; }'
  ].join('\n');

  function el(doc, tag, className, text) {
    var n = doc.createElement(tag);
    if (className) n.className = className;
    if (text !== undefined) n.textContent = text;
    return n;
  }

  function ensureStyle(doc) {
    if (doc.getElementById(STYLE_ID)) return;
    var s = el(doc, 'style');
    s.id = STYLE_ID;
    s.textContent = CSS;
    (doc.head || doc.body).appendChild(s);
  }

  // localStorage when it works (private windows and sandboxed frames can
  // throw), else a memory store that lasts until the page closes.
  function pickStorage() {
    try {
      var s = global.localStorage;
      if (s) {
        s.setItem(STORE_KEY + '.probe', '1');
        s.removeItem(STORE_KEY + '.probe');
        return { storage: s, persistent: true };
      }
    } catch (e) { /* fall through */ }
    var data = {};
    var order = [];
    return { persistent: false, storage: {
      getItem: function (k) { return Object.prototype.hasOwnProperty.call(data, k) ? data[k] : null; },
      setItem: function (k, v) {
        if (!Object.prototype.hasOwnProperty.call(data, k)) order.push(k);
        data[k] = String(v);
      },
      removeItem: function (k) {
        if (!Object.prototype.hasOwnProperty.call(data, k)) return;
        delete data[k];
        order.splice(order.indexOf(k), 1);
      },
      key: function (i) { return i < order.length ? order[i] : null; },
      get length() { return order.length; }
    } };
  }

  function defaultOpen(hash) {
    global.location.hash = hash;
    global.location.reload();
  }

  var state = null;

  function init(ctx) {
    var doc = global.document;
    if (!ctx || !ctx.mount || !doc) return;
    ensureStyle(doc);
    var picked = pickStorage();
    var storage = picked.storage;
    var store = createStore(storage);
    var ui = {};
    var confirmTimer = null;
    var enabled = true;

    function say(text) { ui.status.textContent = text; }
    function intel(text) { if (typeof ctx.addIntelItem === 'function') ctx.addIntelItem(text); }

    function currentHash() {
      if (typeof ctx.getShareHash === 'function') return ctx.getShareHash();
      return global.location ? String(global.location.hash || '') : '';
    }

    function button(text, title, fn) {
      var b = el(doc, 'button', '', text);
      b.type = 'button';
      if (title) b.title = title;
      b.addEventListener('click', fn);
      return b;
    }

    function download(name, text) {
      try {
        var url;
        var revoke = false;
        if (global.Blob && global.URL && typeof global.URL.createObjectURL === 'function') {
          url = global.URL.createObjectURL(new global.Blob([text], { type: 'application/json' }));
          revoke = true;
        } else {
          url = 'data:application/json;charset=utf-8,' + encodeURIComponent(text);
        }
        var a = doc.createElement('a');
        a.href = url;
        a.download = name;
        a.style.display = 'none';
        doc.body.appendChild(a);
        a.click();
        doc.body.removeChild(a);
        if (revoke) global.setTimeout(function () { global.URL.revokeObjectURL(url); }, 4000);
        return true;
      } catch (e) {
        return false;
      }
    }

    function saveNow() {
      var r = store.save(ui.name.value, currentHash(), captureSettings(storage));
      if (!r.ok) { say(r.error); return r; }
      ui.name.value = '';
      var msg = 'Saved "' + r.scenario.name + '".';
      if (r.skipped && r.skipped.length) {
        msg += ' Left out as too large: ' + r.skipped.join(', ') + '.';
      }
      if (!picked.persistent) msg += ' This browser will forget it when the page closes.';
      say(msg);
      intel('Scenario saved: ' + r.scenario.name);
      render();
      return r;
    }

    function openScenario(s) {
      var open = typeof ctx.openShareHash === 'function' ? ctx.openShareHash : defaultOpen;
      say('Opening "' + s.name + '"...');
      var r = restore(storage, s, open);
      if (!r.ok) { say(r.error); return; }
      if (r.failed.length) say('Opened "' + s.name + '", but ' + plural(r.failed.length,
        'setting') + ' could not be written.');
    }

    function startRename(row, s, nameEl) {
      var box = el(doc, 'input', 'sdascen-rename');
      box.type = 'text';
      box.value = s.name;
      box.maxLength = MAX_NAME;
      box.setAttribute('aria-label', 'New name for ' + s.name);
      var done = false;
      function commit() {
        if (done) return;
        done = true;
        if (store.rename(s.id, box.value)) {
          say('Renamed to "' + cleanName(box.value) + '".');
        } else {
          say('A name needs at least one letter or number.');
        }
        render();
      }
      box.addEventListener('keydown', function (e) {
        if (e.key === 'Enter') { e.preventDefault(); commit(); }
        if (e.key === 'Escape') { e.preventDefault(); done = true; render(); }
      });
      box.addEventListener('blur', commit);
      row.insertBefore(box, nameEl);
      row.removeChild(nameEl);
      if (typeof box.focus === 'function') box.focus();
    }

    function askDelete(b, s) {
      if (b.textContent.toUpperCase() !== 'CONFIRM') {
        b.textContent = 'CONFIRM';
        b.className = 'sdascen-warn';
        b.title = 'Click again to delete ' + s.name;
        if (confirmTimer) global.clearTimeout(confirmTimer);
        confirmTimer = global.setTimeout(function () {
          b.textContent = 'DELETE';
          b.className = '';
        }, CONFIRM_MS);
        return;
      }
      if (confirmTimer) global.clearTimeout(confirmTimer);
      store.remove(s.id);
      say('Deleted "' + s.name + '".');
      render();
    }

    function render() {
      var list = store.list();
      ui.list.replaceChildren();
      ui.count.textContent = list.length
        ? plural(list.length, 'scenario') + ' saved in this browser (at most ' + MAX_SCENARIOS + ').'
        : 'No scenarios yet. Set up the view, name it and press SAVE.';
      list.slice().reverse().forEach(function (s) {
        var row = el(doc, 'div', 'sdascen-item');
        var name = el(doc, 'div', 'sdascen-name', s.name);
        row.appendChild(name);
        var saved = new Date(s.saved);
        var stamp = isNaN(saved.getTime()) ? ''
          : 'Saved ' + saved.toISOString().slice(0, 16).replace('T', ' ') + ' UTC. ';
        row.appendChild(el(doc, 'div', 'sdascen-meta', stamp + describe(s)));
        var bar = el(doc, 'div', 'sdascen-row');
        bar.appendChild(button('OPEN', 'Restore this view and its settings (reloads the page)',
          function () { openScenario(s); }));
        bar.appendChild(button('RENAME', 'Give this scenario a new name',
          function () { startRename(row, s, name); }));
        bar.appendChild(button('EXPORT', 'Download it as a file to keep or hand on',
          function () {
            if (download(fileName(s.name), store.exportJson(s.id))) {
              say('Exported "' + s.name + '" as ' + fileName(s.name) + '.');
            } else {
              say('The browser would not start the download.');
            }
          }));
        var del = button('DELETE', 'Delete this scenario (click twice)', function () {
          askDelete(del, s);
        });
        bar.appendChild(del);
        row.appendChild(bar);
        ui.list.appendChild(row);
      });
    }

    function importText(text) {
      var r = store.importJson(text);
      if (!r.ok) { say(r.error); return r; }
      say('Imported "' + r.scenario.name + '". OPEN applies it.');
      intel('Scenario imported: ' + r.scenario.name);
      render();
      return r;
    }

    function importFile(f) {
      if (f.size > MAX_CHARS) { say(MSG.tooBig); return Promise.resolve(null); }
      var read = typeof f.text === 'function' ? f.text() : new Promise(function (res, rej) {
        var fr = new global.FileReader();
        fr.onload = function () { res(String(fr.result)); };
        fr.onerror = function () { rej(fr.error); };
        fr.readAsText(f);
      });
      return read.then(importText, function () {
        say('The file could not be read.');
        return null;
      });
    }

    var root = el(doc, 'div', 'panel collapsed sdascen');
    root.appendChild(el(doc, 'h3', '', 'Saved scenarios'));
    var body = el(doc, 'div', 'panel-body');
    root.appendChild(body);
    body.appendChild(el(doc, 'div', 'sdascen-hint',
      'A scenario keeps the camera, simulation time and speed, layers, selected satellite, ' +
      'contacts and catalog group, and every panel setting.'));
    var row = el(doc, 'div', 'sdascen-row');
    ui.name = el(doc, 'input');
    ui.name.type = 'text';
    ui.name.maxLength = MAX_NAME;
    ui.name.placeholder = 'Name (optional)';
    ui.name.setAttribute('aria-label', 'Scenario name');
    ui.name.addEventListener('keydown', function (e) {
      if (e.key === 'Enter') { e.preventDefault(); saveNow(); }
    });
    row.appendChild(ui.name);
    row.appendChild(button('SAVE', 'Save the current view and every panel setting', saveNow));
    body.appendChild(row);
    ui.count = el(doc, 'div', 'sdascen-hint');
    body.appendChild(ui.count);
    ui.list = el(doc, 'div', 'sdascen-list');
    body.appendChild(ui.list);
    ui.file = el(doc, 'input', 'sdascen-file');
    ui.file.type = 'file';
    ui.file.setAttribute('accept', '.json,application/json');
    ui.file.addEventListener('change', function () {
      var f = ui.file.files && ui.file.files[0];
      if (f) importFile(f);
      ui.file.value = '';
    });
    body.appendChild(ui.file);
    var row2 = el(doc, 'div', 'sdascen-row');
    row2.appendChild(button('IMPORT', 'Add a scenario from a .vantage.json file',
      function () { ui.file.click(); }));
    body.appendChild(row2);
    ui.status = el(doc, 'div', 'sdascen-status',
      picked.persistent ? '' : 'This browser keeps nothing between visits here; scenarios ' +
        'last until the page closes. EXPORT keeps one as a file.');
    body.appendChild(ui.status);
    ctx.mount.appendChild(root);

    // Another tab saving or deleting shows up here too.
    if (typeof global.addEventListener === 'function') {
      global.addEventListener('storage', function (e) {
        if (e && e.key === STORE_KEY && enabled) render();
      });
    }
    render();

    state = {
      root: root, store: store, render: render, save: saveNow, importText: importText,
      setEnabled: function (on) { enabled = !!on; root.style.display = on ? '' : 'none'; }
    };
  }

  global.SDAScenarios = {
    STORE_KEY: STORE_KEY,
    MAX_SCENARIOS: MAX_SCENARIOS,
    MAX_CHARS: MAX_CHARS,
    captureSettings: captureSettings,
    createStore: createStore,
    restore: restore,
    describe: describe,
    parseHash: parseHash,
    fileName: fileName,
    init: init,
    setEnabled: function (on) { if (state) state.setEnabled(on); },
    _state: function () { return state; }
  };
})(this);
