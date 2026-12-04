// Street-level imagery on the WorldView globe: Google Street View's job from free,
// crowd-sourced pictures. Below 2 km camera height the module asks the server
// (GET /api/streetlevel, sda/streetlevel.py) for the pictures around the view and
// draws Street View style coverage: blue lines along each capture sequence and a
// dot per picture (deep blue for 360 panoramas, pale blue for flat photos).
// A click on a dot opens the picture; a click on a line opens the picture on it
// nearest the click. 360 pictures open in Photo Sphere Viewer (MIT, loaded from
// jsDelivr the first time one is opened), flat ones as a photo. The viewer shows
// the capture date, author, licence and source, a link to the picture's page at
// the source (where it can be reported), and arrows that walk to the next picture
// that way (nextAlong: the nearest within 60 degrees of the heading and 40 m).
//
// Sources: Panoramax (keyless) and Mapillary (with the free MAPILLARY_TOKEN on the
// server). Both blur faces and number plates before publication.
//
// Frames: geodetic degrees only. No text is ever set as HTML.
//
// Page wiring: the page loads this file and lists it in EXTENSIONS; the module
// builds its own panel (with the coverage switch) in its mount, and the page's
// click handler calls picked.id.sdaPick() for anything that carries one.
//
//   SDAStreetLevel.nearest(images, lon, lat)            -> image | null
//   SDAStreetLevel.nextAlong(images, current, heading)  -> image | null
//   SDAStreetLevel.alsoSeen(images, current)            -> [{month, image}], oldest first
//
// Back in time (Google's "see more dates"): the viewer's "Also seen" row lists the
// other months the spot was captured within 15 m (GET /api/streetlevel/captures asks
// both sources for every date there) and opens the nearest picture of the month
// clicked. The panel's "Captured from / to" dates limit the coverage to a period
// (GET /api/streetlevel after= and before=, applied by both sources upstream).

(function (global) {
  'use strict';

  var PANEL_TITLE = 'Street-level imagery';
  var STYLE_ID = 'sda-streetlevel-style';
  var DS_NAME = 'sda-streetlevel';

  var VISIBLE_BELOW_M = 2000;
  var BOX_DEG = 0.018;            // under the server's 0.02 degree limit per side
  // Around an open picture: small enough that a dense city's 500 cap still holds
  // every neighbour, so the arrows always have the next picture to go to.
  var NEAR_BOX_DEG = 0.003;
  var NEXT_MAX_M = 40;
  var NEXT_CONE_DEG = 60;
  var LINK_MAX_M = 40;            // pictures further apart are not joined into one line
  var CAPTURE_RADIUS_M = 15;      // "Also seen": other captures of the same spot
  var PAST_MAX = 600;
  var STORE_MAX = 3000;
  var MOVE_DEBOUNCE_MS = 300;
  var R_EARTH_M = 6371008.8;
  var D2R = Math.PI / 180;
  var R2D = 180 / Math.PI;

  var PSV_VERSION = '5.15.1';
  var PSV_JS = 'https://cdn.jsdelivr.net/npm/@photo-sphere-viewer/core@' + PSV_VERSION + '/+esm';
  var PSV_CSS = 'https://cdn.jsdelivr.net/npm/@photo-sphere-viewer/core@' + PSV_VERSION +
    '/index.min.css';
  var SPHERE_TIMEOUT_MS = 20000;

  var LINE_COLOR = '#1a73e8';
  var DOT_360 = '#1a73e8';
  var DOT_FLAT = '#8ab4f8';
  var DOT_CURRENT = '#fbbc04';

  var SOURCES = {
    panoramax: { name: 'Panoramax', credit: 'Panoramax contributors' },
    mapillary: { name: 'Mapillary', credit: 'Mapillary contributors' }
  };
  var LICENSES = {
    'CC-BY-SA-4.0': { text: 'CC BY-SA 4.0', url: 'https://creativecommons.org/licenses/by-sa/4.0/' },
    'CC-BY-4.0': { text: 'CC BY 4.0', url: 'https://creativecommons.org/licenses/by/4.0/' },
    'CC0-1.0': { text: 'CC0 1.0', url: 'https://creativecommons.org/publicdomain/zero/1.0/' },
    'etalab-2.0': { text: 'Etalab Open Licence 2.0',
      url: 'https://www.etalab.gouv.fr/licence-ouverte-open-licence/' }
  };

  var TEXT = {
    off: 'Switch on to see where street-level pictures exist (below 2 km).',
    zoom: 'Zoom in below 2 km to see street-level coverage.',
    loading: 'Looking for street-level pictures...',
    none: 'No street-level pictures here yet. Panoramax and Mapillary grow every day.',
    staticMode: 'Street-level imagery needs the live server, which asks Panoramax for it.',
    noneNear: 'No street-level picture within 2 km of the view centre.',
    noneThatWay: 'No picture within 40 m that way.',
    looking: 'Looking for the next picture...',
    sphereFail: 'The 360 viewer did not load, so the panorama is shown flat.',
    imageFail: 'This picture did not load from the source; open it on the source page.',
    blurred: 'Faces and number plates are blurred by the source.'
  };

  // ---------------------------------------------------------------------
  // Pure helpers (exported for the Node tests)
  // ---------------------------------------------------------------------

  // Nothing is measured on, or read off, Google's 3D tiles (photorule.js).
  function onGoogle() { return !!(global.SDAPhotoRule && global.SDAPhotoRule.on()); }

  function isNum(x) { return typeof x === 'number' && isFinite(x); }

  function usable(img) { return !!img && isNum(img.lon) && isNum(img.lat); }

  // Metres between two {lon, lat} points (equirectangular, fine below a few km).
  function distanceM(a, b) {
    var dLon = b.lon - a.lon;
    if (dLon > 180) dLon -= 360;
    if (dLon < -180) dLon += 360;
    var x = dLon * D2R * Math.cos((a.lat + b.lat) / 2 * D2R);
    var y = (b.lat - a.lat) * D2R;
    return Math.sqrt(x * x + y * y) * R_EARTH_M;
  }

  // Compass bearing from a to b, degrees clockwise from north, 0 to 360.
  function bearingDeg(a, b) {
    var p1 = a.lat * D2R, p2 = b.lat * D2R, dl = (b.lon - a.lon) * D2R;
    var y = Math.sin(dl) * Math.cos(p2);
    var x = Math.cos(p1) * Math.sin(p2) - Math.sin(p1) * Math.cos(p2) * Math.cos(dl);
    return (Math.atan2(y, x) * R2D + 360) % 360;
  }

  function angleBetween(a, b) {
    var d = Math.abs(((a - b) % 360 + 360) % 360);
    return d > 180 ? 360 - d : d;
  }

  function sameImage(a, b) {
    return !!a && !!b && a.id === b.id && a.source === b.source;
  }

  function nearest(images, lon, lat) {
    if (!images || !isNum(lon) || !isNum(lat)) return null;
    var here = { lon: lon, lat: lat };
    var best = null, bestD = Infinity;
    for (var i = 0; i < images.length; i++) {
      if (!usable(images[i])) continue;
      var d = distanceM(here, images[i]);
      if (d < bestD) { bestD = d; best = images[i]; }
    }
    return best;
  }

  // The nearest picture within NEXT_CONE_DEG of the heading and NEXT_MAX_M.
  function nextAlong(images, current, headingDeg) {
    if (!images || !usable(current) || !isNum(headingDeg)) return null;
    var best = null, bestD = Infinity;
    for (var i = 0; i < images.length; i++) {
      var img = images[i];
      if (!usable(img) || sameImage(img, current)) continue;
      var d = distanceM(current, img);
      if (d < 0.5 || d > NEXT_MAX_M) continue;
      if (angleBetween(bearingDeg(current, img), headingDeg) > NEXT_CONE_DEG) continue;
      if (d < bestD) { bestD = d; best = img; }
    }
    return best;
  }

  function visibleAt(heightM) {
    return isNum(heightM) && heightM >= 0 && heightM < VISIBLE_BELOW_M;
  }

  function round4(x) { return Math.round(x * 10000) / 10000; }

  function wrapLon(lon) {
    if (lon > 180) return lon - 360;
    if (lon < -180) return lon + 360;
    return lon;
  }

  // The box the server is asked for around a point: BOX_DEG (or sizeDeg) on each side.
  function boxAround(lon, lat, sizeDeg) {
    var h = (isNum(sizeDeg) && sizeDeg > 0 ? sizeDeg : BOX_DEG) / 2;
    return {
      south: round4(Math.max(-90, lat - h)), north: round4(Math.min(90, lat + h)),
      west: round4(wrapLon(lon - h)), east: round4(wrapLon(lon + h))
    };
  }

  function insideBox(box, lon, lat, margin) {
    if (!box) return false;
    var m = margin || 0;
    if (lat < box.south + m || lat > box.north - m) return false;
    if (box.west <= box.east) return lon >= box.west + m && lon <= box.east - m;
    return lon >= box.west + m || lon <= box.east - m;
  }

  function capturedMs(img) {
    var t = img && img.captured ? Date.parse(img.captured) : NaN;
    return isNum(t) ? t : NaN;
  }

  // Capture sequences as lines: each sequence in time order, split wherever two
  // pictures in a row are more than LINK_MAX_M apart. Lines of one picture are dropped.
  function sequences(images) {
    var groups = {};
    var order = [];
    (images || []).forEach(function (img) {
      if (!usable(img) || !img.sequence) return;
      var key = img.source + ':' + img.sequence;
      if (!groups[key]) { groups[key] = []; order.push(key); }
      groups[key].push(img);
    });
    var lines = [];
    order.forEach(function (key) {
      var list = groups[key].slice().sort(function (a, b) {
        var ta = capturedMs(a), tb = capturedMs(b);
        if (isNum(ta) && isNum(tb) && ta !== tb) return ta - tb;
        return a.id < b.id ? -1 : (a.id > b.id ? 1 : 0);
      });
      var run = [list[0]];
      for (var i = 1; i < list.length; i++) {
        if (distanceM(list[i - 1], list[i]) <= LINK_MAX_M) {
          run.push(list[i]);
        } else {
          if (run.length > 1) lines.push(run);
          run = [list[i]];
        }
      }
      if (run.length > 1) lines.push(run);
    });
    return lines;
  }

  function pad2(n) { return (n < 10 ? '0' : '') + n; }

  // "2021-09", or '' for an undated picture.
  function monthOf(img) {
    var t = capturedMs(img);
    if (!isNum(t)) return '';
    var d = new Date(t);
    return d.getUTCFullYear() + '-' + pad2(d.getUTCMonth() + 1);
  }

  // The nearest dated picture of each month within radiusM of a point, oldest first.
  function capturesByMonth(images, lon, lat, radiusM) {
    var r = isNum(radiusM) ? radiusM : CAPTURE_RADIUS_M;
    var here = { lon: lon, lat: lat };
    var best = {};
    (images || []).forEach(function (img) {
      var month = usable(img) ? monthOf(img) : '';
      if (!month) return;
      var d = distanceM(here, img);
      if (d > r) return;
      if (!best[month] || d < best[month].d) best[month] = { d: d, image: img };
    });
    return Object.keys(best).sort().map(function (month) {
      return { month: month, image: best[month].image };
    });
  }

  // The other months the spot of `current` was captured: [{month, image}], oldest first.
  function alsoSeen(images, current, radiusM) {
    if (!usable(current)) return [];
    var own = monthOf(current);
    return capturesByMonth(images, current.lon, current.lat, radiusM).filter(function (c) {
      return c.month !== own;
    });
  }

  function validDay(s) {
    return typeof s === 'string' && /^\d{4}-\d{2}-\d{2}$/.test(s);
  }

  // "2024-08-06 05:58 UTC", or "date unknown".
  function formatDate(iso) {
    var t = iso ? Date.parse(iso) : NaN;
    if (!isNum(t)) return 'date unknown';
    var d = new Date(t);
    return d.getUTCFullYear() + '-' + pad2(d.getUTCMonth() + 1) + '-' + pad2(d.getUTCDate()) +
      ' ' + pad2(d.getUTCHours()) + ':' + pad2(d.getUTCMinutes()) + ' UTC';
  }

  function licenseInfo(code) {
    var key = String(code || '');
    if (Object.prototype.hasOwnProperty.call(LICENSES, key)) return LICENSES[key];
    if (/^https:\/\//.test(key)) return { text: 'licence', url: key };
    return { text: key || 'see the source page', url: null };
  }

  function sourceName(source) {
    return Object.prototype.hasOwnProperty.call(SOURCES, source) ? SOURCES[source].name
      : String(source || 'source');
  }

  function headingText(h) {
    if (!isNum(h)) return 'unknown';
    var names = ['N', 'NE', 'E', 'SE', 'S', 'SW', 'W', 'NW'];
    return Math.round(h) + '\u00B0 ' + names[Math.round(h / 45) % 8];
  }

  function detailRows(img) {
    var lic = licenseInfo(img.license);
    return [
      ['SOURCE', sourceName(img.source)],
      ['CAPTURED', formatDate(img.captured)],
      ['KIND', img.is360 ? '360 panorama' : 'Photo'],
      ['HEADING', headingText(img.heading)],
      ['AUTHOR', img.author || 'unknown'],
      ['LICENCE', lic.text],
      ['PRIVACY', TEXT.blurred],
      ['PAGE', img.page_url || '']
    ];
  }

  function key(img) { return img.source + ':' + img.id; }

  // ---------------------------------------------------------------------
  // Styles
  // ---------------------------------------------------------------------

  var STYLE_CSS = [
    '.sl-check { display: flex; align-items: center; gap: 6px; font-size: 10px;',
    '  margin-bottom: 5px; cursor: pointer; }',
    '.sl-row { display: flex; gap: 3px; margin-bottom: 5px; }',
    '.sl-row .mode-btn { flex: 1; font-size: 8px; padding: 3px 2px; }',
    '.sl-status { font-size: 9px; min-height: 11px; }',
    '.sl-note { font-size: 9px; opacity: 0.7; margin-top: 4px; }',
    '.sl-legend { font-size: 9px; margin-top: 4px; display: flex; gap: 10px; flex-wrap: wrap; }',
    '.sl-dot { width: 8px; height: 8px; border-radius: 50%; display: inline-block;',
    '  margin-right: 4px; border: 1px solid #fff; vertical-align: middle; }',
    '.sl-line { width: 14px; height: 3px; display: inline-block; margin-right: 4px;',
    '  vertical-align: middle; }',
    '.sl-credit { font-size: 8px; opacity: 0.6; margin-top: 4px; }',
    '.sl-viewer { position: fixed; left: 270px; right: 330px; top: 68px; bottom: 80px;',
    '  z-index: 47; display: flex; flex-direction: column; background: rgba(0,0,0,0.94);',
    '  border: 1px solid var(--hud-color, #8ab4f8); border-radius: 4px; overflow: hidden;',
    '  font-size: 10px; letter-spacing: 1px; color: var(--hud-color, #8ab4f8); }',
    '@media (max-width: 900px) { .sl-viewer { left: 8px; right: 8px; } }',
    '.sl-viewer.sl-hidden { display: none; }',
    '.sl-head { display: flex; align-items: center; gap: 6px; height: 30px; flex: 0 0 auto;',
    '  box-sizing: border-box; padding: 0 8px; border-bottom: 1px solid rgba(138,180,248,0.15); }',
    '.sl-title { flex: 1; min-width: 0; overflow: hidden; text-overflow: ellipsis;',
    '  white-space: nowrap; font-weight: 700; }',
    '.sl-head a { color: var(--hud-color, #8ab4f8); font-size: 9px; white-space: nowrap; }',
    '.sl-btn { flex: 0 0 auto; background: rgba(0,0,0,0.5); border: 1px solid rgba(138,180,248,0.4);',
    '  color: var(--hud-color, #8ab4f8); padding: 2px 9px; font-size: 11px; font-family: inherit;',
    '  cursor: pointer; border-radius: 2px; }',
    '.sl-btn:disabled { opacity: 0.35; cursor: default; }',
    '.sl-stage { position: relative; flex: 1 1 auto; min-height: 0; background: #000; }',
    '.sl-sphere, .sl-photo { position: absolute; inset: 0; }',
    '.sl-photo { display: flex; align-items: center; justify-content: center; }',
    '.sl-photo img { max-width: 100%; max-height: 100%; object-fit: contain; }',
    '.sl-msg { position: absolute; left: 50%; bottom: 10px; transform: translateX(-50%);',
    '  background: rgba(0,0,0,0.75); padding: 4px 10px; border-radius: 3px; z-index: 5;',
    '  pointer-events: none; }',
    '.sl-arrows { position: absolute; right: 10px; bottom: 10px; z-index: 6; display: grid;',
    '  grid-template-columns: repeat(3, 30px); grid-template-rows: repeat(2, 26px); gap: 3px; }',
    '.sl-arrows .sl-btn { padding: 0; font-size: 14px; }',
    '.sl-foot { flex: 0 0 auto; display: flex; flex-wrap: wrap; align-items: center; gap: 4px 14px;',
    '  padding: 5px 8px; border-top: 1px solid rgba(138,180,248,0.15); }',
    '.sl-foot a { color: var(--hud-color, #8ab4f8); }',
    '.sl-meta { color: var(--hud-dim, #c08a1a); }',
    '.sl-also { flex: 0 0 auto; display: flex; flex-wrap: wrap; align-items: center; gap: 4px;',
    '  padding: 4px 8px; border-top: 1px solid rgba(138,180,248,0.15); }',
    '.sl-also .sl-btn { font-size: 10px; padding: 1px 7px; }',
    '.sl-dates { display: flex; gap: 4px; align-items: center; font-size: 9px;',
    '  margin-bottom: 5px; flex-wrap: wrap; }',
    '.sl-dates input { background: rgba(0,0,0,0.5); color: var(--hud-color, #8ab4f8);',
    '  border: 1px solid rgba(138,180,248,0.4); font-family: inherit; font-size: 9px;',
    '  padding: 1px 2px; color-scheme: dark; }'
  ].join('\n');

  // ---------------------------------------------------------------------
  // The module
  // ---------------------------------------------------------------------

  var current = null;
  var wanted = false;
  var sphereLoad = null;

  // Photo Sphere Viewer is an ES module; a module script puts its Viewer class on
  // window the first time a 360 picture is opened. Rejects on error or timeout.
  function loadSphere() {
    if (typeof global.SDAPhotoSphereViewer === 'function') {
      return Promise.resolve(global.SDAPhotoSphereViewer);
    }
    if (sphereLoad) return sphereLoad;
    var doc = global.document;
    sphereLoad = new Promise(function (resolve, reject) {
      var settled = false;
      var timer = null;
      function finish(err) {
        if (settled) return;
        settled = true;
        if (timer) clearTimeout(timer);
        if (typeof global.removeEventListener === 'function') {
          global.removeEventListener('sda-psv-ready', onReady);
        }
        if (!err && typeof global.SDAPhotoSphereViewer === 'function') {
          resolve(global.SDAPhotoSphereViewer);
        } else {
          sphereLoad = null;   // a later picture tries again
          reject(err || new Error('Photo Sphere Viewer did not load'));
        }
      }
      function onReady() { finish(null); }
      if (typeof global.addEventListener === 'function') {
        global.addEventListener('sda-psv-ready', onReady);
      }
      if (!doc.getElementById('sda-psv-css')) {
        var css = doc.createElement('link');
        css.id = 'sda-psv-css';
        css.rel = 'stylesheet';
        css.href = PSV_CSS;
        doc.head.appendChild(css);
      }
      var s = doc.createElement('script');
      s.type = 'module';
      s.textContent = "import { Viewer } from '" + PSV_JS + "';\n" +
        'window.SDAPhotoSphereViewer = Viewer;\n' +
        "window.dispatchEvent(new Event('sda-psv-ready'));\n";
      s.addEventListener('error', function () {
        finish(new Error('Photo Sphere Viewer did not load'));
      });
      timer = setTimeout(function () {
        finish(new Error('Photo Sphere Viewer timed out'));
      }, SPHERE_TIMEOUT_MS);
      doc.head.appendChild(s);
    });
    return sphereLoad;
  }

  function createModule(ctx) {
    var C = global.Cesium;
    var doc = global.document;
    var viewer = ctx.viewer;
    var scene = viewer.scene;
    var camera = viewer.camera;
    var base = typeof ctx.api === 'string' ? ctx.api : '';
    var m = { on: false, store: {}, order: [], box: null, gen: 0, ds: null, status: '',
      sources: [], open: null, timer: null, psv: null, lastNote: '', destroyed: false,
      nearBox: null, nearPending: null, after: '', before: '', past: {}, pastCount: 0 };
    var ui = {};
    var view = {};
    var unhook = [];

    function el(tag, cls, text) {
      var e = doc.createElement(tag);
      if (cls) e.className = cls;
      if (text != null) e.textContent = text;
      return e;
    }

    function intel(text) {
      if (typeof ctx.addIntelItem === 'function') {
        try { ctx.addIntelItem(text); } catch (err) { /* the feed is optional */ }
      }
    }

    function setStatus(text) {
      m.status = text || '';
      if (ui.status) ui.status.textContent = m.status;
    }

    function setNote(text) {
      m.lastNote = text || '';
      if (ui.note) {
        ui.note.textContent = m.lastNote;
        ui.note.style.display = m.lastNote ? '' : 'none';
      }
    }

    function injectStyle() {
      if (doc.getElementById(STYLE_ID)) return;
      var style = el('style');
      style.id = STYLE_ID;
      style.textContent = STYLE_CSS;
      doc.head.appendChild(style);
    }

    // -------- panel

    function legendItem(cls, color, text) {
      var span = el('span');
      var mark = el('span', cls, ' ');
      mark.style.background = color;
      span.appendChild(mark);
      span.appendChild(el('span', null, text));
      return span;
    }

    function buildPanel() {
      if (!ctx.mount || typeof ctx.mount.appendChild !== 'function') return;
      var root = el('div', 'panel collapsed');
      root.appendChild(el('h3', null, PANEL_TITLE));
      var body = el('div', 'panel-body');
      var label = el('label', 'sl-check');
      ui.toggle = el('input');
      ui.toggle.type = 'checkbox';
      ui.toggle.checked = wanted;
      ui.toggle.disabled = !!ctx.isStatic;
      ui.toggle.addEventListener('change', function () { setEnabled(!!ui.toggle.checked); });
      label.appendChild(ui.toggle);
      label.appendChild(el('span', null, 'Show coverage (Street View style)'));
      body.appendChild(label);
      var row = el('div', 'sl-row');
      ui.nearest = el('button', 'mode-btn', 'OPEN NEAREST');
      ui.nearest.title = 'Open the picture nearest the centre of the view';
      ui.nearest.addEventListener('click', function () { openNearest(); });
      ui.nearest.disabled = !!ctx.isStatic;
      row.appendChild(ui.nearest);
      body.appendChild(row);
      var dates = el('div', 'sl-dates');
      dates.appendChild(el('span', null, 'Captured from'));
      ui.after = el('input');
      ui.after.type = 'date';
      ui.after.title = 'Only pictures captured on or after this day (UTC)';
      dates.appendChild(ui.after);
      dates.appendChild(el('span', null, 'to'));
      ui.before = el('input');
      ui.before.type = 'date';
      ui.before.title = 'Only pictures captured on or before this day (UTC)';
      dates.appendChild(ui.before);
      ui.after.addEventListener('change', function () { setDates(ui.after.value, ui.before.value); });
      ui.before.addEventListener('change', function () { setDates(ui.after.value, ui.before.value); });
      body.appendChild(dates);
      ui.status = el('div', 'sl-status', ctx.isStatic ? TEXT.staticMode : TEXT.off);
      m.status = ui.status.textContent;
      body.appendChild(ui.status);
      var legend = el('div', 'sl-legend');
      legend.appendChild(legendItem('sl-line', LINE_COLOR, 'sequence'));
      legend.appendChild(legendItem('sl-dot', DOT_360, '360'));
      legend.appendChild(legendItem('sl-dot', DOT_FLAT, 'photo'));
      legend.appendChild(legendItem('sl-dot', DOT_CURRENT, 'open'));
      body.appendChild(legend);
      ui.note = el('div', 'sl-note', '');
      ui.note.style.display = 'none';
      body.appendChild(ui.note);
      ui.credit = el('div', 'sl-credit',
        'Pictures: Panoramax contributors (licence per picture); Mapillary contributors ' +
        '(CC BY-SA 4.0) with a token. 360 viewer: Photo Sphere Viewer (MIT). ' + TEXT.blurred);
      body.appendChild(ui.credit);
      root.appendChild(body);
      ctx.mount.appendChild(root);
      ui.root = root;
    }

    // -------- where the camera is

    function cameraHeight() {
      var c = camera.positionCartographic;
      if (!c || typeof c.height !== 'number') return NaN;
      var ground = 0;
      try {
        if (scene.globe && typeof scene.globe.getHeight === 'function') {
          var g = scene.globe.getHeight(c);
          if (typeof g === 'number' && isFinite(g)) ground = g;
        }
      } catch (err) { ground = 0; }
      return c.height - ground;
    }

    function cartoOf(cartesian) {
      if (!cartesian) return null;
      var g = C.Cartographic.fromCartesian(cartesian);
      return g ? { lon: g.longitude * R2D, lat: g.latitude * R2D } : null;
    }

    function groundAt(windowPos) {
      if (!windowPos || onGoogle()) return null;
      try {
        if (scene.pickPositionSupported && typeof scene.pickPosition === 'function') {
          var p = cartoOf(scene.pickPosition(windowPos));
          if (p) return p;
        }
      } catch (err) { /* fall back to the ellipsoid */ }
      try {
        if (typeof camera.pickEllipsoid === 'function') return cartoOf(camera.pickEllipsoid(windowPos));
      } catch (err) { /* nothing under the cursor */ }
      return null;
    }

    function viewTarget() {
      var cv = scene.canvas || viewer.canvas;
      if (cv && C.Cartesian2) {
        var hit = groundAt(new C.Cartesian2((cv.clientWidth || cv.width) / 2,
          (cv.clientHeight || cv.height) / 2));
        if (hit) return hit;
      }
      var c = camera.positionCartographic;
      return c ? { lon: c.longitude * R2D, lat: c.latitude * R2D } : null;
    }

    // -------- data

    function images() {
      return m.order.map(function (k) { return m.store[k]; });
    }

    function remember(list) {
      (list || []).forEach(function (img) {
        if (!usable(img) || !img.id) return;
        var k = key(img);
        if (!m.store[k]) m.order.push(k);
        m.store[k] = img;
      });
      while (m.order.length > STORE_MAX) delete m.store[m.order.shift()];
    }

    function query(box) {
      return '?south=' + box.south + '&west=' + box.west + '&north=' + box.north +
        '&east=' + box.east + (m.after ? '&after=' + m.after : '') +
        (m.before ? '&before=' + m.before : '');
    }

    // Limit the coverage to a period (either end may be ''): the pictures held so far
    // are dropped and the view asked for again with the dates.
    function setDates(after, before) {
      after = validDay(after) ? after : '';
      before = validDay(before) ? before : '';
      if (after && before && after > before) {
        setStatus('The "from" date is after the "to" date.');
        return Promise.resolve(null);
      }
      if (after === m.after && before === m.before) return Promise.resolve(null);
      m.after = after;
      m.before = before;
      if (ui.after && ui.after.value !== after) ui.after.value = after;
      if (ui.before && ui.before.value !== before) ui.before.value = before;
      m.store = {};
      m.order = [];
      m.box = null;
      m.nearBox = null;
      m.gen++;
      if (m.on) draw();
      intel('Street level: ' + (after || before
        ? 'pictures captured ' + (after ? 'from ' + after + ' ' : '') + (before ? 'to ' + before : '')
        : 'all capture dates'));
      return refresh();
    }

    // Every month the spot round an open picture was captured (all dates, whatever the
    // panel's period), kept apart from the coverage so the map still shows the period.
    function rememberPast(list) {
      if (m.pastCount > PAST_MAX) { m.past = {}; m.pastCount = 0; }
      (list || []).forEach(function (img) {
        if (!usable(img) || !img.id) return;
        if (!m.past[key(img)]) m.pastCount++;
        m.past[key(img)] = img;
      });
    }

    function pastImages() {
      return Object.keys(m.past).map(function (k) { return m.past[k]; });
    }

    function loadCaptures(img) {
      if (ctx.isStatic || !usable(img)) return Promise.resolve(null);
      var url = base + '/api/streetlevel/captures?lat=' + img.lat.toFixed(6) + '&lon=' +
        img.lon.toFixed(6);
      return global.fetch(url).then(function (resp) {
        return resp.ok ? resp.json() : null;
      }).then(function (body) {
        if (m.destroyed || !body) return null;
        rememberPast(body.captures);
        if (m.open) fillAlso(m.open);
        return body;
      }, function () { return null; });
    }

    // Ask the server for the pictures around a point. Resolves to the answer, or
    // null when it failed (the status line then says why).
    function loadAround(lon, lat) {
      if (ctx.isStatic) { setStatus(TEXT.staticMode); return Promise.resolve(null); }
      var box = boxAround(lon, lat);
      var gen = ++m.gen;
      setStatus(TEXT.loading);
      return global.fetch(base + '/api/streetlevel' + query(box)).then(function (resp) {
        return resp.json().then(function (body) { return { ok: resp.ok, status: resp.status,
          body: body || {} }; }, function () { return { ok: false, status: resp.status, body: {} }; });
      }).then(function (r) {
        if (gen !== m.gen || m.destroyed) return null;
        if (!r.ok) {
          var detail = r.body && typeof r.body.detail === 'string' ? r.body.detail : '';
          setStatus(detail || ('Street-level imagery did not load (HTTP ' + r.status + ').'));
          return null;
        }
        m.box = box;
        m.sources = Array.isArray(r.body.sources) ? r.body.sources : [];
        remember(r.body.images);
        draw();
        describe(r.body);
        return r.body;
      }, function () {
        if (gen !== m.gen || m.destroyed) return null;
        setStatus('Street-level imagery did not load (the server did not answer).');
        return null;
      });
    }

    // The pictures close round an open picture (a small box, so none are cut by the
    // 500 cap). Quiet on success; a failure is said in the viewer.
    function loadNear(img) {
      if (ctx.isStatic || !usable(img)) return Promise.resolve(null);
      if (insideBox(m.nearBox, img.lon, img.lat, NEAR_BOX_DEG / 4)) {
        return m.nearPending || Promise.resolve(null);
      }
      var box = boxAround(img.lon, img.lat, NEAR_BOX_DEG);
      m.nearBox = box;
      var job = global.fetch(base + '/api/streetlevel' + query(box)).then(function (resp) {
        return resp.json().then(function (body) { return { ok: resp.ok, body: body || {} }; });
      }).then(function (r) {
        if (m.destroyed) return null;
        if (!r.ok || r.body.error) {
          if (!r.ok) m.nearBox = null;
          if (m.open && r.body.error) say(r.body.error);
        }
        if (r.ok) { remember(r.body.images); if (m.on) draw(); if (m.open) fillAlso(m.open); }
        return r.body;
      }).then(null, function () {
        m.nearBox = null;
        return null;
      }).then(function (body) {
        if (m.nearPending === job) m.nearPending = null;
        return body;
      });
      m.nearPending = job;
      return job;
    }

    function describe(body) {
      var list = Array.isArray(body.images) ? body.images : [];
      var panos = list.filter(function (i) { return i && i.is360; }).length;
      var names = m.sources.map(sourceName).join(' and ');
      var text = list.length
        ? list.length + ' pictures here (' + panos + ' 360) from ' + names +
          (body.truncated ? ', the first 500 shown.' : '.')
        : TEXT.none;
      if (body.error) text = body.error + ' ' + (list.length ? text : '');
      setStatus(text.trim());
      setNote(typeof body.note === 'string' ? body.note : '');
    }

    // -------- drawing

    function ensureDs() {
      if (m.ds) return m.ds;
      m.ds = new C.CustomDataSource(DS_NAME);
      viewer.dataSources.add(m.ds);
      return m.ds;
    }

    function clearDrawing() {
      if (m.ds) m.ds.entities.removeAll();
    }

    function dotColor(img) {
      if (m.open && sameImage(m.open, img)) return DOT_CURRENT;
      return img.is360 ? DOT_360 : DOT_FLAT;
    }

    function addDot(ds, img) {
      var isOpen = m.open && sameImage(m.open, img);
      var point = {
        pixelSize: isOpen ? 13 : (img.is360 ? 9 : 7),
        color: C.Color.fromCssColorString(dotColor(img)),
        outlineColor: C.Color.WHITE,
        outlineWidth: 1.5,
        disableDepthTestDistance: Number.POSITIVE_INFINITY
      };
      if (C.HeightReference) point.heightReference = C.HeightReference.CLAMP_TO_GROUND;
      // Dots shrink with distance so from higher up the blue lines carry the coverage.
      if (C.NearFarScalar && !isOpen) point.scaleByDistance = new C.NearFarScalar(150, 1.0, 1500, 0.35);
      var e = ds.entities.add({
        id: 'sl-' + key(img),
        name: (img.is360 ? '360 panorama' : 'Street photo') + ', ' + formatDate(img.captured),
        position: C.Cartesian3.fromDegrees(img.lon, img.lat, 0),
        point: point,
        properties: { type: 'street-image', source: img.source, detail_rows: detailRows(img) }
      });
      e.sdaPick = function () { openImage(img); };
      return e;
    }

    function addLine(ds, run, n) {
      var flat = [];
      run.forEach(function (img) { flat.push(img.lon, img.lat); });
      var first = run[0], last = run[run.length - 1];
      var e = ds.entities.add({
        id: 'sl-line-' + n + '-' + key(first),
        name: 'Street-level coverage (' + sourceName(first.source) + ')',
        polyline: {
          positions: C.Cartesian3.fromDegreesArray(flat),
          width: 4,
          material: C.Color.fromCssColorString(LINE_COLOR).withAlpha(0.85),
          clampToGround: true
        },
        properties: { type: 'street-level-coverage', detail_rows: [
          ['SOURCE', sourceName(first.source)],
          ['PICTURES', String(run.length)],
          ['CAPTURED', formatDate(first.captured) + ' to ' + formatDate(last.captured)],
          ['AUTHOR', first.author || 'unknown'],
          ['OPEN', 'Click the line to open the picture nearest the click']
        ] }
      });
      e.sdaPick = function (windowPos) {
        var at = groundAt(windowPos);
        openImage(at ? nearest(run, at.lon, at.lat) : first);
      };
      return e;
    }

    function draw() {
      var ds = ensureDs();
      ds.entities.removeAll();
      if (!m.on) { ds.show = false; return; }
      ds.show = true;
      var list = images();
      sequences(list).forEach(function (run, n) { addLine(ds, run, n); });
      list.forEach(function (img) { addDot(ds, img); });
      if (typeof scene.requestRender === 'function') scene.requestRender();
    }

    // -------- coverage on and off, and camera moves

    function refresh() {
      if (!m.on || m.destroyed) return Promise.resolve(null);
      if (ctx.isStatic) { setStatus(TEXT.staticMode); return Promise.resolve(null); }
      if (!visibleAt(cameraHeight())) {
        m.gen++;
        if (m.ds) m.ds.show = false;
        setStatus(TEXT.zoom);
        return Promise.resolve(null);
      }
      if (m.ds) m.ds.show = true;
      var at = viewTarget();
      if (!at) return Promise.resolve(null);
      // Still well inside the last box: nothing new to ask for.
      if (insideBox(m.box, at.lon, at.lat, BOX_DEG / 4)) return Promise.resolve(null);
      return loadAround(at.lon, at.lat);
    }

    function onMoveEnd() {
      if (!m.on) return;
      if (m.timer) clearTimeout(m.timer);
      m.timer = setTimeout(function () { m.timer = null; refresh(); }, MOVE_DEBOUNCE_MS);
    }

    function setEnabledHere(on) {
      on = !!on;
      if (ui.toggle) ui.toggle.checked = on;
      if (on === m.on) return on ? refresh() : Promise.resolve(null);
      m.on = on;
      if (!on) {
        m.gen++;
        if (m.ds) { m.ds.entities.removeAll(); m.ds.show = false; }
        m.box = null;
        setStatus(ctx.isStatic ? TEXT.staticMode : TEXT.off);
        return Promise.resolve(null);
      }
      draw();
      return refresh();
    }

    function openNearest() {
      var at = viewTarget();
      if (!at) return Promise.resolve(null);
      function pick() {
        var img = nearest(images(), at.lon, at.lat);
        if (img && distanceM(at, img) <= 2000) { openImage(img); return img; }
        setStatus(TEXT.noneNear);
        return null;
      }
      if (insideBox(m.box, at.lon, at.lat, 0)) return Promise.resolve(pick());
      return loadAround(at.lon, at.lat).then(function () { return pick(); });
    }

    // -------- the picture viewer

    function buildViewer() {
      if (view.root) return;
      var root = el('div', 'sl-viewer sl-hidden');
      var head = el('div', 'sl-head');
      view.title = el('span', 'sl-title', 'Street level');
      head.appendChild(view.title);
      view.link = el('a', null, 'Report or open at source');
      view.link.target = '_blank';
      view.link.rel = 'noopener noreferrer';
      head.appendChild(view.link);
      var close = el('button', 'sl-btn', 'X');
      close.title = 'Close the street-level viewer (Esc)';
      close.addEventListener('click', function () { closeViewer(); });
      head.appendChild(close);
      root.appendChild(head);

      var stage = el('div', 'sl-stage');
      view.sphere = el('div', 'sl-sphere');
      view.photo = el('div', 'sl-photo');
      view.img = el('img');
      view.img.alt = 'Street-level picture';
      view.img.addEventListener('error', function () {
        if (view.img.getAttribute('src')) say(TEXT.imageFail);
      });
      view.photo.appendChild(view.img);
      stage.appendChild(view.sphere);
      stage.appendChild(view.photo);
      view.msg = el('div', 'sl-msg', '');
      view.msg.style.display = 'none';
      stage.appendChild(view.msg);
      var arrows = el('div', 'sl-arrows');
      view.arrows = {};
      [['', null], ['\u2191', 0], ['', null], ['\u2190', -90], ['\u2193', 180], ['\u2192', 90]]
        .forEach(function (a) {
          if (a[1] === null) { arrows.appendChild(el('span')); return; }
          var b = el('button', 'sl-btn', a[0]);
          var names = { '0': 'forward', '-90': 'left', '180': 'back', '90': 'right' };
          b.title = 'Next picture ' + names[String(a[1])] + ' (within 40 m)';
          b.setAttribute('data-turn', String(a[1]));
          b.addEventListener('click', function () { step(a[1]); });
          arrows.appendChild(b);
          view.arrows[String(a[1])] = b;
        });
      stage.appendChild(arrows);
      root.appendChild(stage);

      view.foot = el('div', 'sl-foot');
      view.date = el('span', null, '');
      view.author = el('span', 'sl-meta', '');
      view.license = el('a', null, '');
      view.license.target = '_blank';
      view.license.rel = 'noopener noreferrer license';
      view.kind = el('span', 'sl-meta', '');
      view.privacy = el('span', 'sl-meta', TEXT.blurred);
      [view.date, view.kind, view.author, view.license, view.privacy].forEach(function (n) {
        view.foot.appendChild(n);
      });
      view.also = el('div', 'sl-also');
      view.also.style.display = 'none';
      root.appendChild(view.also);
      root.appendChild(view.foot);
      if (global.SDAPhotoRule) global.SDAPhotoRule.card(root);
      doc.body.appendChild(root);
      view.root = root;
      view.onKey = function (ev) {
        if (!m.open) return;
        if (ev.key === 'Escape') closeViewer();
      };
      if (typeof doc.addEventListener === 'function') doc.addEventListener('keydown', view.onKey);
    }

    function say(text) {
      if (!view.msg) return;
      view.msg.textContent = text || '';
      view.msg.style.display = text ? '' : 'none';
    }

    function yawDeg() {
      if (!m.psv || typeof m.psv.getPosition !== 'function') return 0;
      try {
        var p = m.psv.getPosition();
        return p && isNum(p.yaw) ? p.yaw * R2D : 0;
      } catch (err) { return 0; }
    }

    // The compass direction the viewer looks: the picture's heading, plus how far
    // a 360 panorama has been turned from its centre.
    function lookHeading() {
      var img = m.open;
      if (!img) return 0;
      var h = isNum(img.heading) ? img.heading : 0;
      if (img.is360 && m.shown === 'sphere') h += yawDeg();
      return ((h % 360) + 360) % 360;
    }

    // Open the next picture that way. Returns it, or null; when the pictures round
    // the open one are still on their way, the step is retried once they land.
    function step(turn) {
      if (!m.open) return null;
      var from = m.open;
      var heading = (lookHeading() + turn + 360) % 360;
      var next = nextAlong(images(), from, heading);
      if (next) { openImage(next); return next; }
      if (!m.nearPending) { say(TEXT.noneThatWay); return null; }
      say(TEXT.looking);
      m.nearPending.then(function () {
        if (m.open !== from) return;
        var later = nextAlong(images(), from, heading);
        if (later) openImage(later); else say(TEXT.noneThatWay);
      });
      return null;
    }

    function showPhoto(url) {
      m.shown = 'photo';
      view.sphere.style.display = 'none';
      view.photo.style.display = '';
      view.img.setAttribute('src', url);
    }

    function showSphere(img) {
      var want = img;
      return loadSphere().then(function (Viewer) {
        if (m.open !== want || m.destroyed) return;
        view.photo.style.display = 'none';
        view.img.removeAttribute('src');
        view.sphere.style.display = '';
        m.shown = 'sphere';
        if (m.psv && typeof m.psv.setPanorama === 'function') {
          var p = m.psv.setPanorama(img.image_url, { showLoader: true, transition: 600 });
          if (p && typeof p.then === 'function') {
            p.then(null, function () {
              if (m.open === want) { showPhoto(img.image_url); say(TEXT.sphereFail); }
            });
          }
          return;
        }
        m.psv = new Viewer({
          container: view.sphere,
          panorama: img.image_url,
          navbar: ['zoom', 'move', 'fullscreen'],
          defaultZoomLvl: 0,
          loadingTxt: 'Loading panorama...',
          touchmoveTwoFingers: false,
          mousewheelCtrlKey: false
        });
      }).then(null, function () {
        if (m.open !== want || m.destroyed) return;
        showPhoto(img.image_url);
        say(TEXT.sphereFail);
      });
    }

    function fillFoot(img) {
      var lic = licenseInfo(img.license);
      view.title.textContent = sourceName(img.source) + ' street level, ' +
        formatDate(img.captured).replace(/ \d\d:\d\d UTC$/, '');
      view.date.textContent = 'Captured ' + formatDate(img.captured);
      view.kind.textContent = (img.is360 ? '360 panorama' : 'Photo') + ', facing ' +
        headingText(img.heading);
      view.author.textContent = 'By ' + (img.author || 'unknown') + ' on ' + sourceName(img.source);
      view.license.textContent = lic.text;
      if (lic.url) view.license.setAttribute('href', lic.url);
      else view.license.removeAttribute('href');
      if (img.page_url) view.link.setAttribute('href', img.page_url);
      else view.link.removeAttribute('href');
      view.link.textContent = 'Report or open on ' + sourceName(img.source);
    }

    // "Also seen 2019-06 2021-09": the other months this spot was captured, each a
    // button that opens the nearest picture of that month.
    function fillAlso(img) {
      if (!view.also) return [];
      var list = alsoSeen(images().concat(pastImages()), img, CAPTURE_RADIUS_M);
      view.also.textContent = '';
      view.also.style.display = list.length ? '' : 'none';
      if (!list.length) return list;
      view.also.appendChild(el('span', 'sl-meta', 'Also seen'));
      list.forEach(function (c) {
        var b = el('button', 'sl-btn sl-when', c.month);
        b.title = 'Open the ' + c.month + ' capture, ' + Math.round(distanceM(img, c.image)) +
          ' m away, by ' + (c.image.author || 'unknown') + ' on ' + sourceName(c.image.source);
        b.setAttribute('data-month', c.month);
        b.addEventListener('click', function () { openImage(c.image); });
        view.also.appendChild(b);
      });
      return list;
    }

    function openImage(img) {
      if (!usable(img)) return null;
      buildViewer();
      m.open = img;
      view.root.classList.remove('sl-hidden');
      say('');
      fillFoot(img);
      if (img.is360) showSphere(img);
      else showPhoto(img.image_url);
      if (m.on) draw();
      if (typeof ctx.showInfoCard === 'function') {
        try {
          ctx.showInfoCard({ name: (img.is360 ? '360 panorama' : 'Street photo') + ' by ' +
            (img.author || 'unknown'), type: 'street-image', rows: detailRows(img) });
        } catch (err) { /* the info card is optional */ }
      }
      fillAlso(img);
      loadNear(img);
      loadCaptures(img);
      return img;
    }

    function closeViewer() {
      if (view.root) view.root.classList.add('sl-hidden');
      if (view.img) view.img.removeAttribute('src');
      m.open = null;
      if (m.psv && typeof m.psv.destroy === 'function') {
        try { m.psv.destroy(); } catch (err) { /* already gone */ }
      }
      m.psv = null;
      m.shown = null;
      if (m.on) draw();
    }

    function destroy() {
      m.destroyed = true;
      closeViewer();
      if (m.timer) clearTimeout(m.timer);
      unhook.forEach(function (fn) { try { fn(); } catch (err) { /* gone */ } });
      if (view.onKey && typeof doc.removeEventListener === 'function') {
        doc.removeEventListener('keydown', view.onKey);
      }
      if (view.root && view.root.parentNode) view.root.parentNode.removeChild(view.root);
      if (m.ds) { try { viewer.dataSources.remove(m.ds, true); } catch (err) { /* gone */ } }
      if (ui.root && ui.root.parentNode) ui.root.parentNode.removeChild(ui.root);
    }

    injectStyle();
    buildPanel();
    if (camera.moveEnd && typeof camera.moveEnd.addEventListener === 'function') {
      var off = camera.moveEnd.addEventListener(onMoveEnd);
      unhook.push(typeof off === 'function' ? off : function () {
        camera.moveEnd.removeEventListener(onMoveEnd);
      });
    }

    return {
      m: m,
      view: view,
      setEnabled: setEnabledHere,
      refresh: refresh,
      openImage: openImage,
      openNearest: openNearest,
      setDates: setDates,
      step: step,
      close: closeViewer,
      images: images,
      destroy: destroy
    };
  }

  function init(ctx) {
    if (!ctx || !ctx.viewer || !ctx.viewer.scene || !global.Cesium) return false;
    if (current) { current.destroy(); current = null; }
    current = createModule(ctx);
    if (wanted) current.setEnabled(true);
    return true;
  }

  function setEnabled(on) {
    wanted = !!on;
    return current ? current.setEnabled(wanted) : Promise.resolve(null);
  }

  global.SDAStreetLevel = {
    init: init,
    setEnabled: setEnabled,
    isEnabled: function () { return wanted; },
    nearest: nearest,
    nextAlong: nextAlong,
    alsoSeen: alsoSeen,
    capturesByMonth: capturesByMonth,
    monthOf: monthOf,
    setDates: function (after, before) {
      return current ? current.setDates(after, before) : Promise.resolve(null);
    },
    visibleAt: visibleAt,
    boxAround: boxAround,
    sequences: sequences,
    distanceM: distanceM,
    bearingDeg: bearingDeg,
    formatDate: formatDate,
    licenseInfo: licenseInfo,
    loadSphere: loadSphere,
    open: function (img) { return current ? current.openImage(img) : null; },
    openNearest: function () { return current ? current.openNearest() : Promise.resolve(null); },
    step: function (turn) { return current ? current.step(turn) : null; },
    close: function () { if (current) current.close(); },
    refresh: function () { return current ? current.refresh() : Promise.resolve(null); },
    images: function () { return current ? current.images() : []; },
    state: function () {
      if (!current) return { on: wanted, images: 0, status: '', open: null };
      var m = current.m;
      return { on: m.on, images: m.order.length, status: m.status, note: m.lastNote,
        sources: m.sources.slice(), open: m.open ? key(m.open) : null, shown: m.shown || null,
        box: m.box };
    },
    TEXT: TEXT
  };
})(typeof window !== 'undefined' ? window : this);
