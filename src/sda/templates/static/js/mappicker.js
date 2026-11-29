// The map picker: a small square at the bottom left that shows the map you would
// switch to, and a card with a picture of every basemap. The pictures are drawn here
// on a canvas (a coast, a river, a town), so none of them is anybody's map tile.
(function (global) {
  'use strict';

  var MAPS = [
    { id: 'earth', name: 'Satellite', hint: 'NASA from far away, Esri imagery close up', ink: 'satellite' },
    { id: 'hybrid', name: 'Hybrid', hint: 'Imagery with roads, borders and names', ink: 'hybrid' },
    { id: 'streets', name: 'Streets', hint: 'Street map', ink: 'streets' },
    { id: 'topo', name: 'Terrain', hint: 'Contours and shaded relief', ink: 'topo' },
    { id: 'photoreal', name: '3D cities', hint: 'Buildings in 3D', ink: 'city' },
    { id: 'hires', name: 'Hi-res', hint: 'Esri imagery at every height, no NASA globe', ink: 'imagery' },
    { id: 'daynight', name: 'Day / night', hint: 'Sunlight now, city lights past the terminator', ink: 'daynight' },
    { id: 'night', name: 'Night lights', hint: 'NASA Black Marble', ink: 'night' },
    { id: 'dark', name: 'Dark', hint: 'A quiet grey map', ink: 'dark' }
  ];

  var INKS = {
    satellite: { sea: '#123a5e', land: '#4c6b3c', land2: '#8a8455', road: null, river: '#1b4a70' },
    imagery: { sea: '#1a4b63', land: '#5c7a48', land2: '#77704a', road: 'rgba(226,220,200,0.55)', river: '#22566f' },
    hybrid: { sea: '#123a5e', land: '#4c6b3c', land2: '#7d7a50', road: '#ffd977', river: '#1b4a70', names: '#fff' },
    streets: { sea: '#a8d4ea', land: '#f1efe8', land2: '#cfe6c3', road: '#ffffff', edge: '#c9c5b8', river: '#a8d4ea', names: '#4a4f57' },
    topo: { sea: '#b9dcf0', land: '#e9e4d2', land2: '#cddcb6', road: '#d08c4a', river: '#8cc0e0', contour: 'rgba(150,110,60,0.55)' },
    city: { sea: '#1c5673', land: '#7b8a68', land2: '#93926f', road: 'rgba(235,232,222,0.8)', river: '#23617e', blocks: true },
    daynight: { sea: '#123a5e', land: '#4c6b3c', land2: '#8a8455', road: null, river: '#1b4a70', dusk: true, lights: true },
    night: { sea: '#04070f', land: '#0b1224', land2: '#0d162c', road: null, river: '#060b17', lights: true },
    dark: { sea: '#1b1c1f', land: '#2d2e32', land2: '#33353a', road: '#4b4e55', river: '#1b1c1f', names: '#a5abb3' }
  };

  function mapById(id) {
    for (var i = 0; i < MAPS.length; i++) if (MAPS[i].id === id) return MAPS[i];
    return null;
  }

  // What the square offers: the street map from a picture, the picture from anything else.
  function other(current) {
    var pictures = ['earth', 'hires', 'hybrid', 'daynight', 'night', 'photoreal'];
    return pictures.indexOf(current) >= 0 ? 'streets' : 'earth';
  }

  function land(g, n) {
    g.beginPath();
    g.moveTo(0.34 * n, 0);
    g.bezierCurveTo(0.2 * n, 0.22 * n, 0.5 * n, 0.3 * n, 0.36 * n, 0.5 * n);
    g.bezierCurveTo(0.24 * n, 0.66 * n, 0.5 * n, 0.78 * n, 0.4 * n, n);
    g.lineTo(n, n); g.lineTo(n, 0);
    g.closePath();
  }

  function draw(canvas, inkName) {
    var ink = INKS[inkName];
    var g = canvas && canvas.getContext && canvas.getContext('2d');
    if (!g || !ink) return false;
    var n = canvas.width;
    g.fillStyle = ink.sea;
    g.fillRect(0, 0, n, n);
    g.save();
    land(g, n);
    g.fillStyle = ink.land;
    g.fill();
    g.clip();
    g.fillStyle = ink.land2;
    [[0.78, 0.22, 0.26], [0.6, 0.8, 0.2], [0.95, 0.75, 0.2]].forEach(function (c) {
      g.beginPath(); g.arc(c[0] * n, c[1] * n, c[2] * n, 0, 6.2832); g.fill();
    });
    if (ink.contour) {
      g.strokeStyle = ink.contour;
      g.lineWidth = n / 90;
      [0.07, 0.13, 0.19, 0.25, 0.31].forEach(function (r) {
        g.beginPath(); g.arc(0.78 * n, 0.24 * n, r * n, 0, 6.2832); g.stroke();
      });
    }
    g.strokeStyle = ink.river;
    g.lineWidth = n * 0.05;
    g.beginPath(); g.moveTo(0.36 * n, 0.5 * n);
    g.bezierCurveTo(0.55 * n, 0.56 * n, 0.7 * n, 0.4 * n, n, 0.52 * n); g.stroke();
    if (ink.road) {
      [[0.5, 0, 0.62, 1], [0.86, 0, 0.78, 1], [0.34, 0.34, 1, 0.2], [0.4, 0.82, 1, 0.74]].forEach(function (r) {
        [ink.edge, ink.road].forEach(function (c, i) {
          if (!c) return;
          g.strokeStyle = c;
          g.lineWidth = n * (i ? 0.028 : 0.046);
          g.beginPath(); g.moveTo(r[0] * n, r[1] * n); g.lineTo(r[2] * n, r[3] * n); g.stroke();
        });
      });
    }
    if (ink.blocks) {
      [[0.5, 0.36, 0.3], [0.64, 0.46, 0.44], [0.78, 0.4, 0.24], [0.58, 0.66, 0.2], [0.8, 0.7, 0.34]].forEach(function (b) {
        g.fillStyle = '#d9d5c8';
        g.fillRect(b[0] * n, (b[1] + 0.2 - b[2]) * n, 0.1 * n, b[2] * n);
        g.fillStyle = '#9d988a';
        g.fillRect((b[0] + 0.1) * n, (b[1] + 0.2 - b[2]) * n, 0.035 * n, b[2] * n);
      });
    }
    g.restore();
    if (ink.dusk) {
      var shade = g.createLinearGradient(0.35 * n, 0, 0.75 * n, 0.3 * n);
      shade.addColorStop(0, 'rgba(3,6,15,0)');
      shade.addColorStop(1, 'rgba(3,6,15,0.92)');
      g.fillStyle = shade;
      g.fillRect(0, 0, n, n);
    }
    if (ink.lights) {
      g.fillStyle = '#ffe2a6';
      [[0.6, 0.3], [0.66, 0.34], [0.63, 0.38], [0.86, 0.2], [0.78, 0.62], [0.82, 0.66], [0.75, 0.7], [0.9, 0.46], [0.58, 0.84], [0.94, 0.86]].forEach(function (d, i) {
        if (ink.dusk && d[0] < 0.62) return;
        g.beginPath(); g.arc(d[0] * n, d[1] * n, n * (i % 3 ? 0.014 : 0.026), 0, 6.2832); g.fill();
      });
    }
    if (ink.names) {
      g.fillStyle = ink.names;
      [[0.5, 0.2, 0.26], [0.56, 0.62, 0.34]].forEach(function (t) { g.fillRect(t[0] * n, t[1] * n, t[2] * n, n * 0.034); });
    }
    return true;
  }

  var ui = null;

  function el(doc, tag, cls, text) {
    var e = doc.createElement(tag);
    if (cls) e.className = cls;
    if (text) e.textContent = text;
    return e;
  }

  function picture(doc, ink, size) {
    var c = el(doc, 'canvas', 'mk-pic');
    c.width = size; c.height = size;
    c.setAttribute('aria-hidden', 'true');
    draw(c, ink);
    return c;
  }

  // ctx: { set(id, quiet, event), current() }
  function init(ctx) {
    var doc = global.document;
    if (ui || !doc || !ctx || typeof ctx.set !== 'function') return false;
    var root = el(doc, 'div', 'mk-root eu-mk');
    var card = el(doc, 'div', 'mk-card');
    card.setAttribute('role', 'group');
    card.setAttribute('aria-label', 'Choose a map');
    var top = el(doc, 'div', 'mk-top');
    top.appendChild(el(doc, 'span', 'mk-title', 'Map'));
    var shut = el(doc, 'button', 'mk-close', '\u00d7');
    shut.type = 'button';
    shut.setAttribute('aria-label', 'Close the map list');
    top.appendChild(shut);
    card.appendChild(top);
    var grid = el(doc, 'div', 'mk-grid');
    var tiles = {};
    MAPS.forEach(function (m) {
      var b = el(doc, 'button', 'mk-tile');
      b.type = 'button';
      b.title = m.hint;
      b.appendChild(picture(doc, m.ink, 128));
      b.appendChild(el(doc, 'span', null, m.name));
      b.addEventListener('click', function (e) { ctx.set(m.id, false, e); });
      grid.appendChild(b);
      tiles[m.id] = b;
    });
    card.appendChild(grid);
    var more = el(doc, 'button', 'mk-more', 'More layers');
    more.type = 'button';
    more.addEventListener('click', function () {
      open(false);
      var shell = global.SDAEarthUI;
      if (shell && typeof shell.open === 'function') shell.open('layers');
    });
    card.appendChild(more);
    var btn = el(doc, 'button', 'mk-btn');
    btn.type = 'button';
    btn.setAttribute('aria-label', 'Choose a map');
    btn.setAttribute('aria-expanded', 'false');
    var face = el(doc, 'span', 'mk-face');
    var word = el(doc, 'span', 'mk-word', '');
    btn.appendChild(face);
    btn.appendChild(word);
    root.appendChild(card);
    root.appendChild(btn);
    doc.body.appendChild(root);
    ui = { root: root, card: card, btn: btn, face: face, word: word, tiles: tiles, open: false, doc: doc };
    btn.addEventListener('click', function () { open(!ui.open); });
    shut.addEventListener('click', function () { open(false); btn.focus && btn.focus(); });
    root.addEventListener('keydown', function (e) {
      if (e.key !== 'Escape' || !ui.open) return;
      e.stopPropagation();
      open(false);
      if (btn.focus) btn.focus();
    });
    paint(typeof ctx.current === 'function' ? ctx.current() : 'earth');
    return true;
  }

  function open(on) {
    if (!ui) return false;
    ui.open = !!on;
    ui.root.classList.toggle('mk-open', ui.open);
    ui.btn.setAttribute('aria-expanded', ui.open ? 'true' : 'false');
    return ui.open;
  }

  function paint(current) {
    if (!ui) return false;
    Object.keys(ui.tiles).forEach(function (id) {
      ui.tiles[id].classList.toggle('mk-on', id === current);
      ui.tiles[id].setAttribute('aria-pressed', id === current ? 'true' : 'false');
    });
    var next = mapById(other(current));
    while (ui.face.children.length) ui.face.removeChild(ui.face.children[0]);
    ui.face.appendChild(picture(ui.doc, next.ink, 144));
    var now = mapById(current);
    ui.word.textContent = 'Map';
    ui.btn.title = 'Map: ' + (now ? now.name : 'custom') + '. Click to change it.';
    return true;
  }

  global.SDAMapPicker = { init: init, paint: paint, open: open, other: other, draw: draw, MAPS: MAPS, INKS: INKS,
    isOpen: function () { return !!(ui && ui.open); } };
})(typeof window !== 'undefined' ? window : this);
