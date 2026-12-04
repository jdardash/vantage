// Features that wait for a key: the Keys panel lists every one with a link to the page
// that gives it, and a message anywhere in the panels that names a key gets the same
// link beside it, so no button is left dead without saying why.
(function (global) {
  'use strict';

  var LINKS = {
    CESIUM_ION_TOKEN: 'https://ion.cesium.com/tokens',
    TOMTOM_API_KEY: 'https://developer.tomtom.com',
    AISSTREAM_API_KEY: 'https://aisstream.io',
    FIRMS_MAP_KEY: 'https://firms.modaps.eosdis.nasa.gov/api/map_key/',
    MAPILLARY_TOKEN: 'https://www.mapillary.com/dashboard/developers',
    LINZ_API_KEY: 'https://data.linz.govt.nz',
    ACLED_EMAIL: 'https://acleddata.com',
    ACLED_PASSWORD: 'https://acleddata.com',
    SDA_SPACETRACK_USER: 'https://www.space-track.org',
    ANTHROPIC_API_KEY: 'https://console.anthropic.com',
    GOOGLE_MAPS_API_KEY: 'https://console.cloud.google.com'
  };
  var NAME = new RegExp('\\b(' + Object.keys(LINKS).join('|') + ')\\b');

  var STYLE_CSS = [
    '.nk-link { display: inline-block; margin-left: 6px; color: #8ab4f8; text-decoration: none; white-space: nowrap; }',
    '.nk-link:hover { text-decoration: underline; }',
    '.nk-row { padding: 8px 2px; border-top: 1px solid rgba(255,255,255,0.08); }',
    '.nk-state { display: inline-block; margin-right: 8px; padding: 1px 8px; border-radius: 9px; background: rgba(255,255,255,0.1); color: #bdc1c6; }',
    '.nk-state.nk-set { background: rgba(129,201,149,0.2); color: #81c995; }',
    '.nk-env { color: #9aa0a6; }'
  ].join('\n');

  function el(tag, cls, text) {
    var e = global.document.createElement(tag);
    if (cls) e.className = cls;
    if (text) e.textContent = text;
    return e;
  }

  // The page for the key a sentence names, or null.
  function pageFor(text) {
    var hit = NAME.exec(String(text || ''));
    return hit ? { name: hit[1], url: LINKS[hit[1]] } : null;
  }

  function host(url) { return String(url).replace(/^https:\/\/(www\.)?/, '').replace(/\/.*$/, ''); }

  function link(url, text) {
    var a = el('a', 'nk-link', text);
    a.setAttribute('href', url);
    a.setAttribute('target', '_blank');
    a.setAttribute('rel', 'noopener');
    return a;
  }

  // A line that names a key gets its link once; a module that rewrites the line drops it.
  function mark(node) {
    if (!node || !node.appendChild || /^(BUTTON|OPTION|SELECT|INPUT|TEXTAREA|SUMMARY|LABEL|A|H3|SCRIPT|STYLE)$/.test(node.tagName || '')) return false;
    if (node.children && node.children.length) return false;
    if (node.className === 'nk-env') return false; // its row carries the link
    var hit = pageFor(node.textContent);
    if (!hit) return false;
    node.appendChild(link(hit.url, 'Get a key at ' + host(hit.url)));
    return true;
  }

  function sweep(root) {
    var n = 0;
    if (!root || typeof root.querySelectorAll !== 'function') return 0;
    Array.prototype.slice.call(root.querySelectorAll('div, span, p, td, li')).forEach(function (e) { if (mark(e)) n++; });
    return n;
  }

  function watch(root) {
    if (!root || typeof global.MutationObserver !== 'function') return;
    new global.MutationObserver(function (list) {
      list.forEach(function (rec) {
        var t = rec.target && rec.target.nodeType === 3 ? rec.target.parentNode : rec.target;
        if (t && pageFor(t.textContent)) { if (!mark(t)) sweep(t); }
      });
    }).observe(root, { subtree: true, childList: true, characterData: true });
  }

  function row(k) {
    var r = el('div', 'nk-row');
    var top = el('div');
    top.appendChild(el('span', k.set ? 'nk-state nk-set' : 'nk-state', k.set ? 'Set' : 'Needs a key'));
    top.appendChild(el('span', null, k.adds));
    r.appendChild(top);
    if (!k.set) {
      var how = el('div');
      how.appendChild(el('span', 'nk-env', (k.env || []).join(' and ') + (k.cost === 'paid' ? ' (paid)' : ' (free)')));
      if (/^https:\/\//.test(k.page || '')) how.appendChild(link(k.page, 'Get it at ' + host(k.page)));
      r.appendChild(how);
    }
    return r;
  }

  var started = false;

  function init(ctx) {
    var doc = global.document;
    if (!ctx || !ctx.mount || !doc) return false;
    if (!doc.getElementById('needskey-style') && doc.head) {
      var css = el('style');
      css.id = 'needskey-style';
      css.textContent = STYLE_CSS;
      doc.head.appendChild(css);
    }
    var p = el('div', 'panel collapsed');
    p.appendChild(el('h3', null, 'Keys'));
    var body = el('div', 'panel-body');
    var say = el('div', 'nk-say', ctx.isStatic ? 'Keys belong to the live server; this is the static demo.' : 'Reading which keys are set...');
    body.appendChild(say);
    p.appendChild(body);
    ctx.mount.appendChild(p);
    if (!started) {
      started = true;
      watch(doc.getElementById('controls'));
    }
    if (ctx.isStatic) return true;
    var asked = false;
    function load() {
      if (asked) return Promise.resolve(false);
      asked = true;
      return global.fetch((ctx.api || '') + '/api/keys').then(function (r) {
        if (!r.ok) throw new Error('HTTP ' + r.status);
        return r.json();
      }).then(function (j) {
        var keys = j.keys || [];
        var n = keys.filter(function (k) { return k.set; }).length;
        say.textContent = n + ' of ' + keys.length + ' optional keys are set. Everything else works without them. ' +
          'To add one, run scripts/launch.ps1 -SetKeys, paste it there and start the server again.';
        keys.forEach(function (k) { body.appendChild(row(k)); });
        return true;
      }).catch(function (e) { asked = false; say.textContent = 'The list of keys did not load (' + e.message + ').'; return false; });
    }
    p.sdaOnOpen = load;
    var h = p.children[0];
    h.addEventListener('click', load);
    global.SDANeedsKey.load = load;
    return true;
  }

  global.SDANeedsKey = { init: init, pageFor: pageFor, mark: mark, sweep: sweep, LINKS: LINKS };
})(typeof window !== 'undefined' ? window : this);
