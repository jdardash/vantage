// The globe's shell: a clean, full-bleed planet with everything tucked behind a thin
// rail at the left, a search pill on top of it, and a strip of scale, coordinates and
// eye altitude at the bottom right.
//
// Nothing is rewritten. layout() moves the page's own panels and the ext-* mounts into
// one drawer, one group per rail button, so every id, listener and module keeps working.
// Anything in #controls that no group names lands in Tools, so a panel added later is
// always reachable. Without this file the page keeps its older always-open sidebar: the
// look hangs on the body class "earth-ui", which only layout() sets.
//
// Body classes: earth-ui (the look), eu-open (drawer open), eu-filtering (filter box
// in use), eu-time, eu-feed, eu-cross, eu-dms (the Screen switches).
// Text is only ever set with textContent.

(function (global) {
  'use strict';

  var STORE_KEY = 'sda.earthui.v1';
  var NS = 'http://www.w3.org/2000/svg';
  var SNACK_MS = 5000;
  var ACTION_MS = 2500;        // a feed line this soon after a click or key is its answer
  var DEFAULTS = { time: false, feed: false, crosshair: false, dms: false };
  var SWITCHES = [
    ['time', 'eu-time', 'Time bar', 'Play, scrub and speed up time. It opens by itself when the time is not live'],
    ['feed', 'eu-feed', 'Event feed', 'The running log of what the app did'],
    ['crosshair', 'eu-cross', 'Crosshair', 'A mark at the middle of the screen'],
    ['dms', 'eu-dms', 'Degrees, minutes, seconds and MGRS', 'More coordinate formats in the strip']
  ];

  // Icon paths, drawn here on a 24 by 24 grid.
  var ICONS = {
    layers: ['M12 4 3.5 8.6 12 13.2l8.5-4.6z', 'M3.5 12.3 12 16.9l8.5-4.6', 'M3.5 15.9 12 20.5l8.5-4.6'],
    places: ['M12 21c4-5 6.5-8.2 6.5-11.2a6.5 6.5 0 1 0-13 0C5.5 12.8 8 16 12 21z', 'M12 12.2a2.4 2.4 0 1 0 0-4.8 2.4 2.4 0 0 0 0 4.8z'],
    measure: ['M3.5 15.5 15.5 3.5l5 5-12 12z', 'M7 12l2.2 2.2', 'M10 9l3 3', 'M13 6l2.2 2.2'],
    history: ['M4.5 8.5A8.5 8.5 0 1 1 3.5 13', 'M4 4v4.7h4.7', 'M12 7.5V12.3l3.3 2'],
    threed: ['M12 3.5 4.5 7.7v8.6L12 20.5l7.5-4.2V7.7z', 'M4.5 7.7 12 12l7.5-4.3', 'M12 12v8.5'],
    space: ['M8.5 15.5 15.5 8.5', 'M13.2 6.2l2-2 4.6 4.6-2 2z', 'M4.2 15.2l2-2 4.6 4.6-2 2z', 'M16 15.5a4 4 0 0 1-3 3', 'M19.5 16a7.5 7.5 0 0 1-6 5'],
    live: ['M12 14a2 2 0 1 0 0-4 2 2 0 0 0 0 4z', 'M8.2 15.8a5.4 5.4 0 0 1 0-7.6', 'M15.8 8.2a5.4 5.4 0 0 1 0 7.6', 'M5.3 18.7a9.5 9.5 0 0 1 0-13.4', 'M18.7 5.3a9.5 9.5 0 0 1 0 13.4'],
    tools: ['M14.5 6.5a4 4 0 0 1 5-1.5l-2.7 2.7 2 2L21.5 7a4 4 0 0 1-5.2 5L8 20.3 4.2 16.5 12.5 8.2', 'M14.5 6.5 12.5 8.2'],
    settings: ['M4 7h9', 'M17 7h3', 'M15 9a2 2 0 1 0 0-4 2 2 0 0 0 0 4z', 'M4 17h3', 'M11 17h9', 'M9 19a2 2 0 1 0 0-4 2 2 0 0 0 0 4z', 'M4 12h16']
  };
  var MARK = ['M12 20.5a8.5 8.5 0 1 0 0-17 8.5 8.5 0 0 0 0 17z', 'M7.8 8.5 12 16l4.2-7.5', 'M1.8 15.5C4.5 18.5 19 14 22.2 7.5'];

  // Every entry is an element id, or the data-eu name of a panel that has no id.
  var GROUPS = [
    { id: 'layers', title: 'Map layers', icon: 'layers', items: ['basemap', 'data-layers', 'ext-datalayers',
      'ext-mapsoverlays', 'ext-weather', 'ext-clouds', 'ext-forecast', 'ext-pointforecast', 'ext-feeds'] },
    { id: 'places', title: 'Places and directions', icon: 'places', items: ['ext-omnisearch', 'locations', 'ext-directions',
      'ext-places', 'ext-knowledge', 'ext-streetlevel', 'ext-mylocation', 'ext-peaks', 'ext-summit', 'ext-peakfinder', 'ext-casnow',
      'ext-areasearch'] },
    { id: 'measure', title: 'Measure and analyse', icon: 'measure', items: ['ext-maptools', 'ext-terrainviz', 'ext-viewshed',
      'ext-sunshadow', 'ext-solar', 'ext-landclassify', 'ext-cadastre'] },
    { id: 'history', title: 'History', icon: 'history', items: ['ext-imagehistory', 'ext-nasaimagery', 'ext-loops',
      'ext-playback'] },
    { id: '3d', title: '3D and camera', icon: 'threed', items: ['ext-buildings3d', 'projection', 'camera', 'ext-models',
      'ext-flightsim', 'ext-tour'] },
    { id: 'space', title: 'Space', icon: 'space', items: ['ext-satsearch', 'orbit-legend', 'ext-categories', 'ext-dossier',
      'ext-orbitviz', 'catalog', 'detection', 'roster-panel', 'ext-passes', 'ext-passnotify', 'ext-sitewatch',
      'ext-skyview', 'ext-skyevents', 'ext-observing', 'ext-isscam', 'ext-relmotion', 'conjunctions', 'ext-conjheat',
      'ext-conjlive', 'ext-spaceweather', 'ext-aurora'] },
    { id: 'live', title: 'Live feeds', icon: 'live', items: ['ext-aircraftcard', 'ext-aviation', 'ext-avwx',
      'ext-airportboard', 'ext-maritime', 'ext-vesselcard', 'ext-marine', 'ext-cameras', 'ext-camview', 'ext-camwall',
      'ext-intel', 'ext-conflict', 'ext-infra'] },
    { id: 'tools', title: 'Tools', icon: 'tools', items: ['ext-agent', 'ext-scenarios', 'ext-watch', 'ext-digest',
      'ext-whatshere', 'ext-importer', 'ext-exporter', 'ext-capture', 'ext-presentation', 'ext-offline', 'links'] },
    { id: 'settings', title: 'Settings', icon: 'settings', items: ['ext-earthui', 'ext-needskey', 'view-mode', 'ext-visuals',
      'post-processing'] }
  ];

  function hasClass(n, c) { return !!(n && n.classList && n.classList.contains(c)); }

  // ---------------------------------------------------------------------
  // Pure helpers
  // ---------------------------------------------------------------------

  // Which group an id belongs to; a panel nobody named is under Tools.
  function groupOf(id) {
    for (var i = 0; i < GROUPS.length; i++) {
      if (GROUPS[i].items.indexOf(id) >= 0) return GROUPS[i].id;
    }
    return 'tools';
  }

  // Every word of the filter has to be somewhere in the text.
  function matches(text, query) {
    var t = String(text || '').toLowerCase();
    return String(query || '').toLowerCase().split(/\s+/).every(function (w) { return !w || t.indexOf(w) >= 0; });
  }

  function mergeOpts(stored) {
    var out = {};
    Object.keys(DEFAULTS).forEach(function (k) {
      out[k] = stored && typeof stored[k] === 'boolean' ? stored[k] : DEFAULTS[k];
    });
    return out;
  }

  function readStore() {
    try { return mergeOpts(JSON.parse(global.localStorage.getItem(STORE_KEY))); } catch (e) { return mergeOpts(null); }
  }

  function writeStore(opts) {
    try { global.localStorage.setItem(STORE_KEY, JSON.stringify(opts)); } catch (e) { /* private window */ }
  }

  // ---------------------------------------------------------------------
  // Layout
  // ---------------------------------------------------------------------

  var ui = null;
  var opts = mergeOpts(null);
  var lastAction = 0;

  function el(tag, className, text) {
    var n = global.document.createElement(tag);
    if (className) n.className = className;
    if (text !== undefined) n.textContent = text;
    return n;
  }

  function icon(paths, size) {
    var doc = global.document;
    var svg = typeof doc.createElementNS === 'function' ? doc.createElementNS(NS, 'svg') : doc.createElement('svg');
    svg.setAttribute('viewBox', '0 0 24 24');
    svg.setAttribute('width', String(size || 24));
    svg.setAttribute('height', String(size || 24));
    svg.setAttribute('aria-hidden', 'true');
    paths.forEach(function (d) {
      var p = typeof doc.createElementNS === 'function' ? doc.createElementNS(NS, 'path') : doc.createElement('path');
      p.setAttribute('d', d);
      svg.appendChild(p);
    });
    return svg;
  }

  function railButton(title, paths, onClick, className) {
    var b = el('button', 'eu-rail-btn' + (className ? ' ' + className : ''));
    b.type = 'button';
    b.title = title;
    b.setAttribute('aria-label', title);
    b.appendChild(icon(paths));
    b.addEventListener('click', onClick);
    return b;
  }

  // A direct child of #controls by id or data-eu name.
  function childNamed(controls, name) {
    var kids = controls.children;
    for (var i = 0; i < kids.length; i++) {
      var k = kids[i];
      if (k.id === name || (k.getAttribute && k.getAttribute('data-eu') === name)) return k;
    }
    return null;
  }

  function isMovable(node) {
    return !hasClass(node, 'eu-head') && !hasClass(node, 'eu-group') && !hasClass(node, 'sda-sheet-handle');
  }

  function buildHead() {
    var head = el('div', 'eu-head');
    ui.title = el('div', 'eu-title', '');
    ui.filter = el('input', 'eu-filter');
    ui.filter.setAttribute('type', 'search');
    ui.filter.setAttribute('placeholder', 'Filter every panel');
    ui.filter.setAttribute('aria-label', 'Filter every panel');
    ui.filter.addEventListener('input', function () { filter(ui.filter.value); });
    ui.filter.addEventListener('keydown', function (e) {
      if (e.key !== 'Escape') return;
      e.stopPropagation();
      if (ui.filter.value) { ui.filter.value = ''; filter(''); } else { close(); }
    });
    var x = el('button', 'eu-close', '\u00d7');
    x.type = 'button';
    x.title = 'Close';
    x.setAttribute('aria-label', 'Close the panel');
    x.addEventListener('click', close);
    var row = el('div', 'eu-head-row');
    row.appendChild(ui.title);
    row.appendChild(x);
    head.appendChild(row);
    head.appendChild(ui.filter);
    ui.empty = el('div', 'eu-empty', 'No panel mentions that.');
    head.appendChild(ui.empty);
    return head;
  }

  function buildRail() {
    var rail = el('nav', 'eu-rail');
    rail.setAttribute('aria-label', 'Panels');
    rail.appendChild(railButton('Whole Earth', MARK, function () {
      var v = global.viewer;
      if (v && v.camera && typeof v.camera.flyHome === 'function') v.camera.flyHome(1.8);
    }, 'eu-mark'));
    GROUPS.forEach(function (g) {
      var b = railButton(g.title, ICONS[g.icon], function () { toggle(g.id); });
      b.setAttribute('aria-pressed', 'false');
      b.setAttribute('data-group', g.id);
      if (g.id === 'settings') b.className += ' eu-last';
      ui.buttons[g.id] = b;
      rail.appendChild(b);
    });
    return rail;
  }

  // The bottom strip: imagery date, scale, coordinates and height under the pointer,
  // eye altitude. The scale and coordinates are map tools' own readout, moved in when
  // that module has built it.
  function buildStrip(doc) {
    ui.strip = el('div', 'eu-strip');
    ui.credit = el('button', 'eu-credit');
    ui.credit.type = 'button';
    ui.credit.setAttribute('aria-label', 'Map sources');
    ui.credit.addEventListener('click', toggleSources);
    ui.strip.appendChild(ui.credit);
    ['imagery-date', 'cam-alt'].forEach(function (id) {
      var n = doc.getElementById(id);
      if (n) ui.strip.appendChild(n);
    });
    var logos = doc.getElementById('cesium-credits');
    if (logos) ui.strip.appendChild(logos);
    doc.body.appendChild(ui.strip);
    // Google's credits change with every tile, and a narrow window wraps the line.
    if (typeof global.ResizeObserver === 'function') new global.ResizeObserver(stripHeight).observe(ui.strip);
    ui.snack = el('div', 'eu-snack');
    ui.snack.setAttribute('role', 'status');
    doc.body.appendChild(ui.snack);
  }

  function layout() {
    var doc = global.document;
    var controls = doc && doc.getElementById('controls');
    if (!controls || ui) return false;
    ui = { controls: controls, groups: {}, buttons: {}, group: null, booted: false, snackTimer: null };
    var head = buildHead();
    var sections = GROUPS.map(function (g) {
      var s = el('section', 'eu-group');
      s.setAttribute('data-group', g.id);
      ui.groups[g.id] = s;
      g.items.forEach(function (name) {
        var n = childNamed(controls, name);
        if (n) s.appendChild(n);
      });
      return s;
    });
    var rest = [];
    for (var i = 0; i < controls.children.length; i++) {
      if (isMovable(controls.children[i])) rest.push(controls.children[i]);
    }
    rest.forEach(function (n) { ui.groups.tools.appendChild(n); });
    controls.appendChild(head);
    sections.forEach(function (s) { controls.appendChild(s); });
    ui.rail = buildRail();
    doc.body.appendChild(ui.rail);
    buildStrip(doc);
    doc.body.classList.add('earth-ui');
    opts = readStore();
    applyOpts();
    return true;
  }

  function applyOpts() {
    SWITCHES.forEach(function (s) { global.document.body.classList.toggle(s[1], !!opts[s[0]]); });
  }

  function setOption(key, on) {
    if (!Object.prototype.hasOwnProperty.call(DEFAULTS, key)) return false;
    opts[key] = !!on;
    writeStore(opts);
    if (ui) {
      applyOpts();
      if (ui.checks && ui.checks[key]) ui.checks[key].checked = opts[key];
    }
    return true;
  }

  // ---------------------------------------------------------------------
  // Drawer
  // ---------------------------------------------------------------------

  function paint() {
    var open = ui.group !== null;
    global.document.body.classList.toggle('eu-open', open);
    GROUPS.forEach(function (g) {
      var on = ui.group === g.id;
      ui.groups[g.id].classList.toggle('eu-on', on);
      ui.buttons[g.id].classList.toggle('eu-on', on);
      ui.buttons[g.id].setAttribute('aria-pressed', on ? 'true' : 'false');
      if (on) ui.title.textContent = g.title;
    });
    if (hasClass(global.document.body, 'eu-filtering')) ui.title.textContent = 'All panels';
  }

  function open(id) {
    if (!ui || !ui.groups[id]) return false;
    ui.group = id;
    if (ui.filter.value) { ui.filter.value = ''; filter(''); }
    paint();
    ui.controls.scrollTop = 0;
    return true;
  }

  function close() {
    if (!ui) return false;
    ui.group = null;
    if (ui.filter.value) { ui.filter.value = ''; filter(''); }
    paint();
    return true;
  }

  function toggle(id) {
    if (!ui) return false;
    return ui.group === id ? close() : open(id);
  }

  function panelsIn(node) {
    return Array.prototype.slice.call(node.querySelectorAll('.panel')).filter(function (p) {
      for (var up = p.parentNode; up && up !== node; up = up.parentNode) if (hasClass(up, 'panel')) return false;
      return true;
    });
  }

  function filter(text) {
    if (!ui) return 0;
    var q = String(text || '').trim();
    var on = q.length > 0;
    var shown = 0;
    global.document.body.classList.toggle('eu-filtering', on);
    GROUPS.forEach(function (g) {
      var section = ui.groups[g.id];
      var some = false;
      panelsIn(section).forEach(function (p) {
        var hit = !on || matches(p.textContent, q);
        p.classList.toggle('eu-miss', !hit);
        if (on && hit) { shown++; some = true; }
      });
      section.classList.toggle('eu-none', on && !some);
    });
    ui.empty.style.display = on && !shown ? 'block' : 'none';
    paint();
    return shown;
  }

  // Open the group that holds an element (an id or a node) and scroll to it.
  function reveal(what) {
    if (!ui) return false;
    var node = typeof what === 'string' ? global.document.getElementById(what) : what;
    var section = node;
    while (section && !hasClass(section, 'eu-group')) section = section.parentNode;
    if (!section) return false;
    var id = section.getAttribute('data-group');
    if (ui.group !== id) open(id);
    if (typeof node.scrollIntoView === 'function') node.scrollIntoView({ block: 'nearest' });
    return true;
  }

  // "SUN AND SHADOWS" reads "Sun and shadows" in the drawer.
  function sentenceCase(t) {
    var s = String(t || '');
    if (s.length < 5 || s !== s.toUpperCase() || s === s.toLowerCase()) return s;
    return s.charAt(0) + s.slice(1).toLowerCase();
  }

  function calmTitle(h) {
    if (!h || h.children.length) return;
    var t = sentenceCase(h.textContent);
    if (t !== h.textContent) h.textContent = t;
  }

  var KEEP = /^(NORAD|ID|TLE|TLES|ISS|NASA|NOAA|USGS|ESA|UTC|GPS|MGRS|UTM|DMS|KML|KMZ|CZML|CSV|PNG|GPX|JSON|GEOJSON|3D|2D|TCA|PC|RCS|LEO|MEO|GEO|HEO|SDA|FAA|AIS|ADS-B|METAR|TAF|SIGMET|NOTAM|VHF|AI|API|URL|PDF|RSS|CCTV|FLIR|CRT|NVG|GIBS|ENU|RIC|AOS|GMT|AQI|UV|IR|OK|VR|GTFS|OSM|HUD|FOV|FPS|XYZ|WMS|WMTS|COG|H3|S2)$/;

  // "START TRACKING [T]" reads "Start tracking". Initials stay, data is not touched.
  function calmText(t) {
    var s = String(t || '').replace(/\s*\[[A-Z0-9?+\/ ]{1,9}\](?=\s*$)/, '');
    var letters = s.replace(/[^A-Za-z]/g, '');
    if (letters.length < 3 || s !== s.toUpperCase()) return s;
    if (/[0-9]/.test(s) && !/\s/.test(s.trim())) return s; // a designation, not a word
    var first = true;
    return s.split(/(\s+|[\/(),:])/).map(function (w) {
      if (!/[A-Z]/.test(w)) return w;
      if (KEEP.test(w)) { first = false; return w; }
      var out = first ? w.charAt(0) + w.slice(1).toLowerCase() : w.toLowerCase();
      first = false;
      return out;
    }).join('');
  }

  var WORDS = 'button, summary, h3, h4, h5, label, label > span, legend, option, .info-label, .section-label, .sub-head';

  // Once the panels stand: their own words, never rows a module adds later from data.
  function calmWords(root) {
    if (!root || typeof root.querySelectorAll !== 'function') return 0;
    var n = 0;
    Array.prototype.slice.call(root.querySelectorAll(WORDS)).forEach(function (e) {
      // An option with no value of its own is its text, so its text is data.
      if (e.tagName === 'OPTION' && !e.hasAttribute('value')) return;
      e.euCalm = true;
      if (e.children && e.children.length) {
        Array.prototype.slice.call(e.childNodes || []).forEach(function (c) {
          if (c.nodeType === 3 && calmText(c.nodeValue) !== c.nodeValue) { c.nodeValue = calmText(c.nodeValue); n++; }
        });
        return;
      }
      var t = calmText(e.textContent);
      if (t !== e.textContent) { e.textContent = t; n++; }
    });
    return n;
  }

  // A button that changes its word when pressed is read again after the press.
  function calmAgain(root) {
    if (!root || typeof root.addEventListener !== 'function') return;
    root.addEventListener('click', function () {
      [0, 700].forEach(function (ms) {
        global.setTimeout(function () {
          Array.prototype.slice.call(root.querySelectorAll(WORDS)).forEach(function (e) {
            if (e.euCalm && !(e.children && e.children.length) && calmText(e.textContent) !== e.textContent) {
              e.textContent = calmText(e.textContent);
            }
          });
        }, ms);
      });
    });
  }

  // Every field has a name a screen reader can say.
  function nameFields(root) {
    if (!root || typeof root.querySelectorAll !== 'function') return 0;
    var n = 0;
    Array.prototype.slice.call(root.querySelectorAll('input, select, textarea')).forEach(function (f) {
      if (f.type === 'hidden' || f.type === 'file' || f.getAttribute('aria-label') || f.getAttribute('aria-labelledby')) return;
      if (f.labels && f.labels.length) return;
      var row = f.parentNode;
      var by = row && row.querySelector ? row.querySelector('label, .mt-label, span') : null;
      var h = null;
      for (var up = row; up && !h && up !== root; up = up.parentNode) h = up.querySelector ? up.querySelector('h3') : null;
      var name = f.title || f.getAttribute('placeholder') || (by && by !== f && by.textContent.trim()) || (h && h.textContent);
      if (name) { f.setAttribute('aria-label', String(name).slice(0, 120)); n++; }
    });
    return n;
  }

  // Called once the modules have built their panels: each group starts with its first
  // panel open, and from here on a module that opens its own panel brings it into view.
  function ready() {
    if (!ui || ui.booted) return false;
    ui.booted = true;
    adopt();
    GROUPS.forEach(function (g) {
      panelsIn(ui.groups[g.id]).forEach(function (p, i) {
        calmTitle(p.querySelector('h3'));
        if (i > 0 && p.querySelector('h3')) p.classList.add('collapsed');
        else p.classList.remove('collapsed');
      });
    });
    ['controls', 'info-panel', 'conj-detail', 'keyboard-help', 'time-control'].forEach(function (id) {
      var part = global.document.getElementById(id);
      calmWords(part);
      calmAgain(part);
      nameFields(part);
    });
    if (typeof global.MutationObserver === 'function') {
      var obs = new global.MutationObserver(function (list) {
        list.forEach(function (rec) {
          var n = rec.target;
          if (!hasClass(n, 'panel') || hasClass(n, 'collapsed')) return;
          if (String(rec.oldValue || '').split(/\s+/).indexOf('collapsed') < 0) return;
          if (hasClass(global.document.body, 'eu-filtering')) return;
          reveal(n);
        });
      });
      obs.takeRecords();
      obs.observe(ui.controls, { subtree: true, attributes: true, attributeOldValue: true, attributeFilter: ['class'] });
    }
    return true;
  }

  // Floating widgets other modules put on the body, moved to where the shell shows them.
  function adopt() {
    var doc = global.document;
    var readout = doc.querySelector('.mt-readout');
    if (readout && ui.strip && readout.parentNode !== ui.strip) {
      ui.strip.insertBefore(readout, doc.getElementById('cam-alt'));
    }
    var vm = doc.querySelector('.vm-float');
    var slot = doc.getElementById('eu-viewmode');
    if (vm && slot) slot.appendChild(vm);
  }

  // ---------------------------------------------------------------------
  // Module: the Screen and Status panels, the credit line and the snackbar
  // ---------------------------------------------------------------------

  function screenPanel() {
    var p = el('div', 'panel');
    p.appendChild(el('h3', null, 'Screen'));
    var body = el('div', 'panel-body');
    ui.checks = {};
    SWITCHES.forEach(function (s) {
      var row = el('label', 'layer-toggle');
      row.title = s[3];
      var box = el('input');
      box.type = 'checkbox';
      box.checked = !!opts[s[0]];
      box.addEventListener('change', function () { setOption(s[0], box.checked); });
      ui.checks[s[0]] = box;
      row.appendChild(box);
      row.appendChild(el('span', null, s[2]));
      body.appendChild(row);
    });
    p.appendChild(body);
    return p;
  }

  function statusPanel(doc) {
    var p = el('div', 'panel collapsed eu-status');
    p.appendChild(el('h3', null, 'Status'));
    var body = el('div', 'panel-body');
    ['utc-clock', 'coords', 'layer-status', 'prop-source', 'server-track', 'fps-display', 'stat-sat', 'stat-air',
      'stat-mil', 'stat-sei', 'stat-conj'].forEach(function (id) {
      var n = doc.getElementById(id);
      if (n) body.appendChild(n);
    });
    var mark = doc.querySelector('#header .classification');
    if (mark) body.appendChild(mark);
    p.appendChild(body);
    return p;
  }

  function watchCredit(doc) {
    var src = doc.getElementById('basemap-credit');
    if (!src) return;
    function copy() {
      ui.credit.textContent = src.textContent;
      ui.credit.title = src.textContent;
      stripHeight();
      if (ui.sources) fillSources();
    }
    copy();
    ui.copyCredit = copy;
    if (typeof global.MutationObserver === 'function') {
      new global.MutationObserver(copy).observe(src, { childList: true, characterData: true, subtree: true });
    }
  }

  function snack(text, ms) {
    if (!ui || !text) return false;
    ui.snack.textContent = text;
    ui.snack.classList.add('eu-on');
    if (ui.snackTimer) global.clearTimeout(ui.snackTimer);
    ui.snackTimer = global.setTimeout(function () { ui.snack.classList.remove('eu-on'); }, ms || SNACK_MS);
    return true;
  }

  // The credit line wraps rather than cut a source off; what floats ends above it (--sda-band).
  function stripHeight() {
    var h = ui.strip.offsetHeight;
    if (h && h !== ui.stripH && global.document.body.style.setProperty) {
      ui.stripH = h;
      global.document.body.style.setProperty('--sda-band', h + 'px');
    }
  }

  // The full list behind the credit line.
  function fillSources() {
    var credits = global.SDACredits;
    var list = credits ? credits.list() : [];
    ui.sources.replaceChildren();
    ui.sources.appendChild(el('div', 'eu-sources-title', 'Map sources'));
    list.forEach(function (c) {
      ui.sources.appendChild(el('div', 'eu-sources-kind', c.kind));
      ui.sources.appendChild(el('div', 'eu-sources-text', c.full));
    });
    if (!list.length) ui.sources.appendChild(el('div', 'eu-sources-text', ui.credit.textContent));
  }

  function toggleSources() {
    if (ui.sources) {
      ui.sources.remove();
      ui.sources = null;
    } else {
      ui.sources = el('div', 'eu-sources');
      fillSources();
      global.document.body.appendChild(ui.sources);
    }
    ui.credit.setAttribute('aria-expanded', ui.sources ? 'true' : 'false');
  }

  // With the feed hidden, the answer to something the user just did still shows.
  function onFeedLine(text, now) {
    if (opts.feed || now - lastAction > ACTION_MS) return false;
    // The place card that just opened says it already.
    if (/^(What's here: |Search: flying to )/.test(text)) return false;
    return snack(text);
  }

  function watchFeed(doc) {
    ['pointerdown', 'keydown'].forEach(function (t) {
      doc.addEventListener(t, function () { lastAction = Date.now(); }, true);
    });
    var feed = doc.getElementById('intel-feed');
    if (!feed || typeof global.MutationObserver !== 'function') return;
    new global.MutationObserver(function (list) {
      list.forEach(function (rec) {
        var n = rec.addedNodes && rec.addedNodes[0];
        if (!n) return;
        var stamp = n.querySelector && n.querySelector('.feed-time');
        var text = String(n.textContent || '');
        if (stamp) text = text.replace(stamp.textContent, '');
        onFeedLine(text.trim(), Date.now());
      });
    }).observe(feed, { childList: true });
  }

  // The time bar shows itself while the globe is not at the present moment.
  function syncTime() {
    var t = global.timeState;
    global.document.body.classList.toggle('eu-time', !!opts.time || !!(t && t.live === false));
  }

  // The pill is always on screen; its list drops down while the box has the focus.
  function wireSearch(doc) {
    var box = doc.getElementById('search-box');
    if (!box) return;
    box.addEventListener('focusin', function () { box.classList.add('visible'); });
    box.addEventListener('focusout', function (e) {
      if (!e.relatedTarget || !box.contains(e.relatedTarget)) {
        global.setTimeout(function () {
          if (!box.contains(doc.activeElement)) box.classList.remove('visible');
        }, 250);
      }
    });
  }

  function init(ctx) {
    try {
      var doc = global.document;
      if (!ctx || !ctx.mount || !doc || (!ui && !layout())) return false;
      if (ui.inited) return true;
      ui.inited = true;
      ctx.mount.appendChild(screenPanel());
      ctx.mount.appendChild(statusPanel(doc));
      watchCredit(doc);
      watchFeed(doc);
      wireSearch(doc);
      if (typeof global.setInterval === 'function') ui.timer = global.setInterval(syncTime, 500);
      return true;
    } catch (e) {
      return false;
    }
  }

  global.SDAEarthUI = {
    init: init,
    layout: layout,
    ready: ready,
    open: open,
    close: close,
    toggle: toggle,
    reveal: reveal,
    filter: filter,
    snack: snack,
    setOption: setOption,
    setEnabled: function (on) { if (ui) global.document.body.classList.toggle('earth-ui', on !== false); },
    current: function () { return ui ? ui.group : null; },
    active: function () { return !!ui; },
    options: function () { return mergeOpts(opts); },
    groupOf: groupOf,
    sentenceCase: sentenceCase,
    calmText: calmText,
    calmWords: calmWords,
    nameFields: nameFields,
    matches: matches,
    mergeOpts: mergeOpts,
    syncTime: syncTime,
    onFeedLine: onFeedLine,
    GROUPS: GROUPS
  };
})(typeof window !== 'undefined' ? window : this);
