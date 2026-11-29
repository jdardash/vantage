// Historical imagery, a timelapse and change detection on the WorldView globe.
//
// Two dated sources, both keyless and loaded by the browser straight from the
// tile servers:
//   - Esri World Imagery Wayback: every World Imagery release since 2014. The
//     server walks the release pointers for the view centre
//     (GET /api/wayback/changes, sda/wayback.py) so the date slider steps only
//     through the releases where the picture there actually changed, the way
//     Google Earth's historical imagery slider does.
//   - Sentinel-2 cloudless by EOX: one cloud-free 10 m mosaic of the world a
//     year, 2016 to 2025. Needs no server, so the static demo build has it too.
//
// The panel has the date slider (one frame drawn above the basemap), a play
// button stepping one frame a second, a swipe of the slider's date against a
// second date (Cesium's ImageryLayer.splitDirection with a draggable bar, the
// pattern of static/js/nasaimagery.js), and "Detect change (experimental)":
// the tiles under the view for both dates are read into canvases and every
// pixel whose brightness differs by more than the threshold is painted red, as
// one rectangle entity that says what it is when clicked.
//
// The status bar's #imagery-date readout says when the imagery under the view
// centre was captured, as Google Earth's does: "Imagery 2026-01-12, 0.34 m,
// Vantor", from GET /api/imagery/date (Esri's World Imagery metadata, or the
// shown Wayback release's own metadata), from zoom 10 down; a click opens the
// full record. A Sentinel-2 frame names its year without asking the server.
//
// Sources: the Wayback tilemap walk follows Esri's wayback-core change detector
// (Esri/wayback-core, Apache 2.0, ideas and endpoints; the Python side holds
// it); the EOX layer names are from tiles.maps.eox.at WMTSCapabilities.xml
// (read 2026-11-23). Text is only ever set with textContent.
//
// Page wiring: one EXTENSIONS entry { global: 'SDAImageHistory', mount:
// 'ext-imagehistory' }; the module builds its own panel in ctx.mount.

(function (global) {
  'use strict';

  var PANEL_TITLE = 'Imagery history';
  var STYLE_ID = 'ih-style';
  var WAYBACK_HOST = 'https://wayback.maptiles.arcgis.com/';
  var WAYBACK_TILE = 'https://wayback.maptiles.arcgis.com/arcgis/rest/services/World_Imagery/' +
    'WMTS/1.0.0/default028mm/MapServer/tile/{release}/{z}/{y}/{x}';
  var WAYBACK_CREDIT = 'Esri World Imagery Wayback (Esri, Maxar, Earthstar Geographics, ' +
    'and the GIS User Community)';
  var S2_ROOT = 'https://tiles.maps.eox.at/wmts/1.0.0/';
  var S2_FIRST = 2016;
  var S2_LAST = 2025;
  var WAYBACK_MAX_LEVEL = 19;
  var S2_MAX_LEVEL = 15;
  var FRAME_MS = 1000;          // the timelapse shows one frame a second
  var MASK_ALPHA = 160;
  var DEFAULT_THRESHOLD = 40;   // luminance difference out of 255
  var GRID = 3;                 // change detection reads a 3 x 3 block of tiles
  var TILE_PX = 256;
  var LOAD_TIMEOUT_MS = 20000;
  var REFRESH_MAX_HEIGHT_M = 200000; // the centre's changes follow the camera below this
  var SPLIT_MIN = 0.02;
  var SPLIT_MAX = 0.98;
  var SPLIT_STEP = 0.02;
  var EARTH_CIRCUMFERENCE_M = 40075016.686;
  var MAX_MERC_LAT = 85.05112878;
  // The imagery date readout in the status bar (#imagery-date): shown from zoom 10,
  // where Esri's metadata starts naming single captures.
  var READOUT_ID = 'imagery-date';
  var DATE_MIN_ZOOM = 10;
  var DATE_MAX_ZOOM = 23;
  var DATE_CELL = 0.01;
  var MY_LOCATION_GAP_DEG = 0.2; // about 22 km: no date lookup this close to My location
  var DATE_CACHE_MAX = 200;
  var ESRI_IMAGERY_RE = /services\.arcgisonline\.com\/arcgis\/rest\/services\/World_Imagery\//;

  var KINDS = [
    { id: 'wayback', label: 'Esri Wayback: each change at the view centre' },
    { id: 's2', label: 'Sentinel-2 cloudless: one picture a year' }
  ];

  // ---------------------------------------------------------------------
  // Pure helpers (exported for tests)
  // ---------------------------------------------------------------------

  function finite(v) { return typeof v === 'number' && isFinite(v); }

  function s2Url(year) {
    var layer = year === S2_FIRST ? 's2cloudless_3857' : 's2cloudless-' + year + '_3857';
    return S2_ROOT + layer + '/default/g/{z}/{y}/{x}.jpg';
  }

  function s2Credit(year) {
    return 'Sentinel-2 cloudless ' + year + ' (s2maps.eu) by EOX IT Services GmbH, contains ' +
      'modified Copernicus Sentinel data ' + year + ', ' +
      (year < 2018 ? 'CC BY 4.0' : 'CC BY-NC-SA 4.0');
  }

  function s2Frames() {
    var out = [];
    for (var y = S2_FIRST; y <= S2_LAST; y++) {
      out.push({ kind: 's2', label: String(y), url: s2Url(y), credit: s2Credit(y),
        maxLevel: S2_MAX_LEVEL });
    }
    return out;
  }

  function validDay(s) {
    return typeof s === 'string' && /^\d{4}-\d{2}-\d{2}$/.test(s);
  }

  // The server's change list (newest first) as frames oldest first. Only
  // Wayback tile templates are accepted, so a bad answer cannot point the
  // globe at another host.
  function framesFromChanges(changes) {
    var out = [];
    (Array.isArray(changes) ? changes : []).forEach(function (c) {
      if (!c || !validDay(c.date)) return;
      var num = Number(c.num);
      if (!finite(num) || num <= 0 || Math.floor(num) !== num) return;
      var url = WAYBACK_TILE.replace('{release}', String(num));
      out.push({ kind: 'wayback', label: c.date, url: url, num: num,
        credit: WAYBACK_CREDIT + ', release ' + c.date, maxLevel: WAYBACK_MAX_LEVEL });
    });
    out.sort(function (a, b) { return a.label < b.label ? -1 : a.label > b.label ? 1 : 0; });
    return out;
  }

  // RGBA mask: red at MASK_ALPHA where the luminance of a and b differs by more
  // than threshold, clear elsewhere (and wherever either side has no data).
  function changeMask(a, b, threshold) {
    var n = Math.min(a ? a.length : 0, b ? b.length : 0);
    n -= n % 4;
    var t = finite(threshold) ? threshold : DEFAULT_THRESHOLD;
    var out = new Uint8ClampedArray(n);
    for (var i = 0; i < n; i += 4) {
      if (a[i + 3] === 0 || b[i + 3] === 0) continue;
      var la = 0.299 * a[i] + 0.587 * a[i + 1] + 0.114 * a[i + 2];
      var lb = 0.299 * b[i] + 0.587 * b[i + 1] + 0.114 * b[i + 2];
      if (Math.abs(la - lb) > t) {
        out[i] = 255;
        out[i + 3] = MASK_ALPHA;
      }
    }
    return out;
  }

  function changedFraction(mask) {
    var n = mask ? Math.floor(mask.length / 4) : 0;
    if (!n) return 0;
    var hit = 0;
    for (var i = 3; i < mask.length; i += 4) if (mask[i]) hit++;
    return hit / n;
  }

  function tileOf(lon, lat, z) {
    var n = Math.pow(2, z);
    var la = Math.max(-MAX_MERC_LAT, Math.min(MAX_MERC_LAT, lat)) * Math.PI / 180;
    var x = Math.floor((lon + 180) / 360 * n);
    var y = Math.floor((1 - Math.log(Math.tan(la) + 1 / Math.cos(la)) / Math.PI) / 2 * n);
    return { x: Math.min(n - 1, Math.max(0, x)), y: Math.min(n - 1, Math.max(0, y)) };
  }

  function tileLat(y, z) {
    var k = Math.PI - 2 * Math.PI * y / Math.pow(2, z);
    return 180 / Math.PI * Math.atan(0.5 * (Math.exp(k) - Math.exp(-k)));
  }

  // The GRID x GRID block of tiles under a camera at (lon, lat, height), at the
  // zoom where the block spans about the visible ground, capped at maxLevel.
  function viewTiles(lon, lat, heightM, maxLevel) {
    var span = Math.max(1, 1.15 * (finite(heightM) && heightM > 0 ? heightM : 1e6));
    var across = GRID * EARTH_CIRCUMFERENCE_M * Math.max(0.05, Math.cos(lat * Math.PI / 180));
    var z = Math.round(Math.log(across / span) / Math.LN2);
    z = Math.max(3, Math.min(maxLevel || WAYBACK_MAX_LEVEL, z));
    var n = Math.pow(2, z);
    var c = tileOf(lon, lat, z);
    var x0 = Math.max(0, Math.min(n - GRID, c.x - 1));
    var y0 = Math.max(0, Math.min(n - GRID, c.y - 1));
    return {
      z: z, x0: x0, y0: y0, n: GRID,
      west: x0 / n * 360 - 180, east: (x0 + GRID) / n * 360 - 180,
      north: tileLat(y0, z), south: tileLat(y0 + GRID, z)
    };
  }

  function fillTile(template, z, x, y) {
    return template.replace('{z}', String(z)).replace('{y}', String(y)).replace('{x}', String(x));
  }

  function clampSplit(x) {
    var v = Number(x);
    if (!finite(v)) return 0.5;
    return Math.max(SPLIT_MIN, Math.min(SPLIT_MAX, v));
  }

  function pct(f) {
    var p = f * 100;
    return (p >= 10 ? p.toFixed(0) : p.toFixed(1)) + '%';
  }

  // -- imagery date readout (P7) -------------------------------------------

  // The web-map zoom whose pixels match the view: about 1.15 camera heights
  // across the canvas width, at the latitude's metres per pixel.
  function zoomForView(heightM, latDeg, widthPx) {
    var h = finite(heightM) && heightM > 0 ? heightM : 1e7;
    var w = finite(widthPx) && widthPx > 0 ? widthPx : 1400;
    var cosLat = Math.max(0.01, Math.cos((finite(latDeg) ? latDeg : 0) * Math.PI / 180));
    var mpp = 1.15 * h / w;
    var z = Math.floor(Math.log(EARTH_CIRCUMFERENCE_M / 256 * cosLat / mpp) / Math.LN2);
    return Math.max(0, Math.min(DATE_MAX_ZOOM, z));
  }

  function formatRes(r) {
    if (!finite(r) || r <= 0) return '';
    var v = r < 1 ? Math.round(r * 100) / 100 : r < 10 ? Math.round(r * 10) / 10 : Math.round(r);
    return v + ' m';
  }

  // "Imagery 2023-04-12, 0.3 m, Maxar"; a Wayback frame adds its release date,
  // a Sentinel-2 frame needs no server. '' when there is nothing to say.
  function formatImageryDate(body, frame) {
    if (frame && frame.kind === 's2') {
      return 'Imagery Sentinel-2 cloudless ' + frame.label + ', 10 m, EOX';
    }
    if (!body) return '';
    if (body.error) return 'Imagery date unknown';
    var parts = [];
    if (validDay(body.date)) parts.push(body.date);
    else if (body.resolution_m || body.source) parts.push('undated');
    var res = formatRes(body.resolution_m);
    if (res) parts.push(res);
    if (body.source) parts.push(String(body.source));
    // Esri keeps no record for some places and older releases: say so, never go blank.
    if (!parts.length && !body.message && !validDay(body.release_date)) return '';
    var text = parts.length ? 'Imagery ' + parts.join(', ') : 'Imagery date not recorded';
    if (validDay(body.release_date)) text += ' (Wayback ' + body.release_date + ')';
    return text;
  }

  function imageryDateRows(body, frame) {
    if (frame && frame.kind === 's2') {
      return [['YEAR', frame.label], ['RESOLUTION', '10 m'], ['SOURCE', frame.credit]];
    }
    var b = body || {};
    var rows = [
      ['CAPTURED', validDay(b.date) ? b.date : 'no date recorded'],
      ['RESOLUTION', formatRes(b.resolution_m) || 'unknown'],
      ['ACCURACY', b.accuracy_m ? formatRes(b.accuracy_m) : 'unknown'],
      ['PROVIDER', b.source || 'unknown'],
      ['PRODUCT', b.name || 'unknown']
    ];
    if (b.release) rows.push(['WAYBACK RELEASE', String(b.release_date || b.release)]);
    if (b.cell) rows.push(['CELL', b.cell.lat + ', ' + b.cell.lon + ' (0.01 degree)']);
    if (b.error) rows.push(['STATUS', String(b.error)]);
    rows.push(['SOURCE', b.attribution || 'Esri World Imagery metadata']);
    return rows;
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
    var C = global.Cesium;
    var viewer = ctx.viewer;
    var scene = viewer.scene;
    var api = ctx.api || '';
    var SD = C.SplitDirection || C.ImagerySplitDirection || null;
    var m = {
      on: false, kind: ctx.isStatic ? 's2' : 'wayback', frames: [], index: -1,
      layers: {}, compareOn: false, compareIndex: 0, compareLayer: null, split: 0.5,
      timer: null, playing: false, changes: [], changesFor: null, seq: 0,
      threshold: DEFAULT_THRESHOLD, mask: null, maskInfo: null, untrack: null,
      root: null, statusEl: null, dateEl: null, slider: null, playBtn: null, kindSelect: null,
      compareBox: null, compareSelect: null, detectBtn: null, creditEl: null, findBtn: null,
      thresholdInput: null, tag: null, divider: null, leftLabel: null, rightLabel: null,
      dragging: false, listeners: []
    };

    function note(msg) {
      try { if (typeof ctx.addIntelItem === 'function') ctx.addIntelItem(msg); } catch (e) {
        /* keep going */
      }
    }

    function say(msg) { if (m.statusEl) m.statusEl.textContent = msg; }

    function container() {
      var c = viewer.container || (viewer.canvas && viewer.canvas.parentNode) || null;
      return c && typeof c.appendChild === 'function' ? c : null;
    }

    function layers() { return viewer.imageryLayers; }

    function centre() {
      var cam = viewer.camera;
      try {
        var cv = scene.canvas || viewer.canvas;
        if (cam && typeof cam.pickEllipsoid === 'function' && cv && C.Cartographic) {
          var p = cam.pickEllipsoid(new C.Cartesian2(cv.clientWidth / 2, cv.clientHeight / 2));
          if (p) {
            var g = C.Cartographic.fromCartesian(p);
            return { lon: g.longitude * 180 / Math.PI, lat: g.latitude * 180 / Math.PI,
              height: cam.positionCartographic ? cam.positionCartographic.height : 1e6 };
          }
        }
      } catch (e) { /* fall back to the point under the camera */ }
      var pc = cam && cam.positionCartographic;
      if (!pc) return null;
      return { lon: pc.longitude * 180 / Math.PI, lat: pc.latitude * 180 / Math.PI,
        height: pc.height };
    }

    // -- imagery date readout ----------------------------------------------

    var rd = { el: null, seq: 0, cache: {}, keys: [], body: null, frame: null, timer: null,
      onClick: null, unhook: [] };

    // What is drawn at the view: the shown history frame, else Esri World Imagery
    // when a visible basemap layer is it, else nothing this readout can date.
    function imageryShown() {
      if (scene.globe && scene.globe.show === false) return null;  // Google 3D tiles
      var f = m.on ? current() : null;
      if (f) return f.kind === 's2' ? { kind: 's2', frame: f }
        : { kind: 'wayback', release: f.num, frame: f };
      var L = layers();
      var n = L && finite(L.length) ? L.length : 0;
      for (var i = 0; i < n; i++) {
        var layer = typeof L.get === 'function' ? L.get(i) : null;
        var p = layer && layer.show !== false ? layer.imageryProvider : null;
        if (p && ESRI_IMAGERY_RE.test(String(p.url || ''))) return { kind: 'esri' };
      }
      return null;
    }

    function setReadout(text, body, frame) {
      if (!rd.el) return;
      rd.body = body || null;
      rd.frame = frame || null;
      rd.el.textContent = text || '';
      rd.el.style.display = text ? '' : 'none';
    }

    function readoutUrl(c, z, release) {
      return api + '/api/imagery/date?lat=' + c.lat.toFixed(5) + '&lon=' + c.lon.toFixed(5) +
        '&zoom=' + z + (release ? '&release=' + release : '');
    }

    function updateReadout() {
      if (!rd.el) return Promise.resolve(null);
      var seq = ++rd.seq;
      var shown = imageryShown();
      var c = centre();
      var cv = scene.canvas || viewer.canvas;
      var z = c ? zoomForView(c.height, c.lat, cv && (cv.clientWidth || cv.width)) : 0;
      if (!shown || !c || z < DATE_MIN_ZOOM) { setReadout(''); return Promise.resolve(null); }
      if (shown.kind === 's2') {
        setReadout(formatImageryDate(null, shown.frame), null, shown.frame);
        return Promise.resolve(null);
      }
      if (ctx.isStatic) { setReadout(''); return Promise.resolve(null); }
      var key = [shown.release || 0, z, Math.floor(c.lat / DATE_CELL),
        Math.floor(c.lon / DATE_CELL)].join('/');
      if (Object.prototype.hasOwnProperty.call(rd.cache, key)) {
        setReadout(formatImageryDate(rd.cache[key]), rd.cache[key]);
        return Promise.resolve(rd.cache[key]);
      }
      // My location (static/js/mylocation.js) never reaches the server: with
      // this device's position on the globe, a view centred near it asks nothing.
      var my = global.SDAMyLocation && global.SDAMyLocation.current && global.SDAMyLocation.current();
      if (my && Math.abs(my.lat - c.lat) < MY_LOCATION_GAP_DEG &&
          Math.abs(my.lon - c.lon) * Math.cos(c.lat * Math.PI / 180) < MY_LOCATION_GAP_DEG) {
        setReadout('Imagery date not looked up near your location');
        return Promise.resolve(null);
      }
      return global.fetch(readoutUrl(c, z, shown.release)).then(function (r) {
        if (!r.ok) throw new Error('HTTP ' + r.status);
        return r.json();
      }).then(function (body) {
        if (seq !== rd.seq) return null;
        body = body || {};
        if (!body.error) {
          rd.cache[key] = body;
          rd.keys.push(key);
          if (rd.keys.length > DATE_CACHE_MAX) delete rd.cache[rd.keys.shift()];
        }
        setReadout(formatImageryDate(body), body);
        return body;
      }).catch(function () {
        if (seq !== rd.seq) return null;
        var body = { error: 'The imagery date service did not answer.' };
        setReadout(formatImageryDate(body), body);
        return body;
      });
    }

    function scheduleReadout() {
      if (!rd.el) return;
      if (rd.timer) global.clearTimeout(rd.timer);
      rd.timer = global.setTimeout(function () { rd.timer = null; updateReadout(); }, 60);
    }

    function startReadout() {
      var d = global.document;
      rd.el = d && typeof d.getElementById === 'function' ? d.getElementById(READOUT_ID) : null;
      if (!rd.el) return;
      rd.onClick = function () {
        if (!rd.el.textContent || typeof ctx.showInfoCard !== 'function') return;
        try {
          ctx.showInfoCard({ name: rd.frame ? 'Sentinel-2 cloudless ' + rd.frame.label
            : 'Imagery capture', type: 'imagery-date', rows: imageryDateRows(rd.body, rd.frame) });
        } catch (e) { /* the info card is optional */ }
      };
      if (typeof rd.el.addEventListener === 'function') rd.el.addEventListener('click', rd.onClick);
      var L = layers();
      ['layerAdded', 'layerRemoved', 'layerShownOrHidden'].forEach(function (name) {
        var ev = L && L[name];
        if (!ev || typeof ev.addEventListener !== 'function') return;
        var off = ev.addEventListener(scheduleReadout);
        rd.unhook.push(typeof off === 'function' ? off : function () {
          ev.removeEventListener(scheduleReadout);
        });
      });
    }

    function stopReadout() {
      rd.seq++;
      if (rd.timer) { global.clearTimeout(rd.timer); rd.timer = null; }
      rd.unhook.forEach(function (fn) { try { fn(); } catch (e) { /* gone */ } });
      rd.unhook = [];
      if (rd.el && rd.onClick && typeof rd.el.removeEventListener === 'function') {
        rd.el.removeEventListener('click', rd.onClick);
      }
      setReadout('');
      rd.el = null;
    }

    // -- frames and layers ------------------------------------------------

    function makeLayer(frame) {
      var provider = new C.UrlTemplateImageryProvider({
        url: frame.url,
        maximumLevel: frame.maxLevel,
        credit: new C.Credit(frame.credit)
      });
      return new C.ImageryLayer(provider);
    }

    // One layer per frame, made the first time it is shown and kept hidden
    // afterwards, so a second loop of the timelapse plays from loaded tiles.
    function layerFor(i) {
      var f = m.frames[i];
      if (!f) return null;
      var key = f.kind + ':' + f.label;
      var layer = m.layers[key];
      if (!layer) {
        layer = makeLayer(f);
        layer.show = false;
        layers().add(layer);
        m.layers[key] = layer;
      }
      return layer;
    }

    function dropLayers() {
      Object.keys(m.layers).forEach(function (k) {
        var l = m.layers[k];
        if (l && layers().contains(l)) layers().remove(l, true);
      });
      m.layers = {};
      if (m.compareLayer && layers().contains(m.compareLayer)) {
        layers().remove(m.compareLayer, true);
      }
      m.compareLayer = null;
    }

    function current() { return m.frames[m.index] || null; }

    function applySplit() {
      var cur = m.index >= 0 ? layerFor(m.index) : null;
      if (!SD) return;
      Object.keys(m.layers).forEach(function (k) {
        m.layers[k].splitDirection = SD.NONE;
      });
      if (cur) cur.splitDirection = m.compareOn ? SD.RIGHT : SD.NONE;
      if (m.compareLayer) m.compareLayer.splitDirection = SD.LEFT;
      if (m.compareOn) scene.splitPosition = m.split;
    }

    function showTag() {
      var f = current();
      if (m.tag) m.tag.textContent = f ? (f.kind === 's2' ? 'Sentinel-2 cloudless ' + f.label
        : 'Esri Wayback ' + f.label) : '';
      if (m.leftLabel) {
        var cf = m.frames[m.compareIndex];
        m.leftLabel.textContent = cf ? cf.label : '';
      }
      if (m.rightLabel) m.rightLabel.textContent = f ? f.label : '';
    }

    function showDate() {
      var f = current();
      if (m.dateEl) {
        m.dateEl.textContent = !f ? '' : f.kind === 's2'
          ? f.label + ' (Sentinel-2 cloudless, ' + (m.index + 1) + ' of ' + m.frames.length + ')'
          : f.label + ' (Wayback release, change ' + (m.index + 1) + ' of ' + m.frames.length + ')';
      }
      if (m.creditEl) m.creditEl.textContent = f ? f.credit : '';
      if (m.slider) {
        m.slider.setAttribute('max', String(Math.max(0, m.frames.length - 1)));
        m.slider.value = String(Math.max(0, m.index));
        m.slider.disabled = m.frames.length < 2;
      }
      showTag();
    }

    function showFrame(i) {
      if (!m.on || !m.frames.length) return false;
      i = Math.max(0, Math.min(m.frames.length - 1, Math.round(Number(i)) || 0));
      var old = m.index >= 0 ? layerFor(m.index) : null;
      m.index = i;
      var layer = layerFor(i);
      if (old && old !== layer) old.show = false;
      layer.show = true;
      if (m.compareOn && apart()) buildCompare();
      // The shown frame sits on top of every other imagery layer.
      if (typeof layers().raiseToTop === 'function') layers().raiseToTop(layer);
      if (m.compareLayer && typeof layers().raiseToTop === 'function') {
        layers().raiseToTop(m.compareLayer);
      }
      applySplit();
      showDate();
      scheduleReadout();
      if (typeof scene.requestRender === 'function') scene.requestRender();
      return true;
    }

    function fillCompareSelect() {
      if (!m.compareSelect) return;
      m.compareSelect.replaceChildren();
      m.frames.forEach(function (f, i) {
        var opt = el('option', null, f.label);
        opt.value = String(i);
        m.compareSelect.appendChild(opt);
      });
      m.compareSelect.value = String(m.compareIndex);
    }

    function setFrames(frames) {
      pause();
      var keepCompare = m.compareOn;
      setCompare(false);
      dropLayers();
      clearMask();
      m.frames = frames;
      m.index = -1;
      m.compareIndex = 0;
      fillCompareSelect();
      if (frames.length) showFrame(frames.length - 1);
      else showDate();
      if (keepCompare && frames.length > 1) setCompare(true);
      if (m.playBtn) m.playBtn.disabled = frames.length < 2;
      if (m.detectBtn) m.detectBtn.disabled = frames.length < 2;
    }

    // -- Wayback changes at the view centre --------------------------------

    function changesUrl(lat, lon) {
      return api + '/api/wayback/changes?lat=' + lat.toFixed(5) + '&lon=' + lon.toFixed(5);
    }

    function refreshChanges() {
      if (m.kind !== 'wayback') return Promise.resolve(null);
      if (ctx.isStatic) {
        say('Wayback history needs the live server; the static demo has Sentinel-2 years only.');
        return Promise.resolve(null);
      }
      var c = centre();
      if (!c) return Promise.resolve(null);
      var seq = ++m.seq;
      m.changesFor = c;
      say('Looking for imagery changes at ' + c.lat.toFixed(4) + ', ' + c.lon.toFixed(4) + '...');
      return global.fetch(changesUrl(c.lat, c.lon)).then(function (r) {
        if (!r.ok) throw new Error('HTTP ' + r.status);
        return r.json();
      }).then(function (body) {
        if (seq !== m.seq || m.kind !== 'wayback') return null;
        var frames = framesFromChanges(body && body.changes);
        m.changes = (body && body.changes) || [];
        if (m.on) setFrames(frames);
        var line;
        if (!frames.length) {
          line = (body && body.error) || 'No dated Wayback imagery was found here.';
        } else {
          line = frames.length + ' imagery change' + (frames.length === 1 ? '' : 's') +
            ' here since ' + frames[0].label + ' (Wayback release dates; capture can be earlier).';
          if (body.error) line += ' ' + body.error;
          else if (body.warning) line += ' ' + body.warning;
        }
        say(line);
        return frames;
      }).catch(function () {
        if (seq !== m.seq) return null;
        say('The imagery history service did not answer; try again in a minute.');
        return null;
      });
    }

    function onMoveEnd() {
      scheduleReadout();
      if (!m.on || m.kind !== 'wayback' || m.playing || ctx.isStatic) return;
      var c = centre();
      if (!c || c.height > REFRESH_MAX_HEIGHT_M) return;
      var was = m.changesFor;
      if (was) {
        var a = tileOf(was.lon, was.lat, 16);
        var b = tileOf(c.lon, c.lat, 16);
        if (a.x === b.x && a.y === b.y) return;
      }
      refreshChanges();
    }

    // -- kind, enable -----------------------------------------------------

    function setKind(kind) {
      if (kind !== 's2' && kind !== 'wayback') return false;
      if (m.kindSelect) m.kindSelect.value = kind;
      if (kind === m.kind && m.frames.length) return false;
      m.kind = kind;
      m.seq++;
      if (m.findBtn) m.findBtn.style.display = kind === 'wayback' ? '' : 'none';
      if (!m.on) return true;
      if (kind === 's2') {
        setFrames(s2Frames());
        say('Sentinel-2 cloudless, one cloud-free mosaic a year (10 m pixels).');
      } else {
        setFrames([]);
        refreshChanges();
      }
      return true;
    }

    function setEnabled(on) {
      on = !!on;
      if (m.enableBox) m.enableBox.checked = on;
      if (on === m.on) return;
      m.on = on;
      if (on) {
        if (m.tag && container() && m.tag.parentNode !== container()) container().appendChild(m.tag);
        var k = m.kind;
        m.frames = [];
        m.kind = null;
        setKind(k);
        note('Imagery history on: ' + (k === 's2' ? 'Sentinel-2 cloudless years'
          : 'Esri Wayback changes at the view centre'));
      } else {
        m.seq++;
        pause();
        setCompare(false);
        clearMask();
        dropLayers();
        m.frames = [];
        m.index = -1;
        if (m.tag && m.tag.parentNode) m.tag.parentNode.removeChild(m.tag);
        showDate();
        scheduleReadout();
        say('Off. Turn on to step back through dated imagery of the view.');
      }
    }

    // -- timelapse ----------------------------------------------------------

    function step() {
      if (!m.frames.length) return;
      showFrame((m.index + 1) % m.frames.length);
    }

    function play() {
      if (!m.on || m.frames.length < 2 || m.playing) return false;
      m.playing = true;
      if (m.index >= m.frames.length - 1) showFrame(0);
      m.timer = global.setInterval(step, FRAME_MS);
      if (m.playBtn) m.playBtn.textContent = 'Pause';
      return true;
    }

    function pause() {
      if (m.timer !== null) global.clearInterval(m.timer);
      m.timer = null;
      m.playing = false;
      if (m.playBtn) m.playBtn.textContent = 'Play';
    }

    // -- swipe --------------------------------------------------------------

    function buildCompare() {
      var f = m.frames[m.compareIndex];
      if (m.compareLayer && layers().contains(m.compareLayer)) {
        layers().remove(m.compareLayer, true);
      }
      m.compareLayer = f ? makeLayer(f) : null;
      if (m.compareLayer) layers().add(m.compareLayer);
      applySplit();
      showTag();
    }

    // Two sides with one date compare nothing: the left side moves to the date that is
    // furthest from the one on the right.
    function apart() {
      var now = current();
      var left = m.frames[m.compareIndex];
      if (!now || !left || (m.compareIndex !== m.index && left.label !== now.label)) return false;
      var to = -1;
      m.frames.forEach(function (f, i) {
        if (f.label === now.label) return;
        if (to < 0 || Math.abs(i - m.index) > Math.abs(to - m.index)) to = i;
      });
      if (to < 0) return false;
      m.compareIndex = to;
      if (m.compareSelect) m.compareSelect.value = String(to);
      return true;
    }

    function setCompare(on) {
      on = !!on;
      if (on && !SD) {
        say('This Cesium build has no imagery split.');
        on = false;
      }
      if (on && (!m.on || m.frames.length < 2)) on = false;
      if (m.compareBox) m.compareBox.checked = on;
      if (on === m.compareOn) return false;
      m.compareOn = on;
      if (on) {
        apart();
        buildCompare();
        showDivider();
        note('Imagery swipe: ' + m.frames[m.compareIndex].label + ' on the left, ' +
          current().label + ' on the right');
      } else {
        if (m.compareLayer && layers().contains(m.compareLayer)) {
          layers().remove(m.compareLayer, true);
        }
        m.compareLayer = null;
        hideDivider();
        applySplit();
      }
      return true;
    }

    function setCompareFrame(i) {
      var n = Math.round(Number(i));
      if (!finite(n) || n < 0 || n >= m.frames.length) return false;
      m.compareIndex = n;
      if (m.compareSelect) m.compareSelect.value = String(n);
      if (m.compareOn) { if (apart()) say('Both sides had that date, so the left side shows ' + m.frames[m.compareIndex].label + '.'); buildCompare(); }
      return true;
    }

    function setSplit(x) {
      m.split = clampSplit(x);
      if (m.divider) {
        m.divider.style.left = (m.split * 100).toFixed(2) + '%';
        m.divider.setAttribute('aria-valuenow', String(Math.round(m.split * 100)));
      }
      if (m.compareOn) scene.splitPosition = m.split;
    }

    function listen(target, type, fn) {
      target.addEventListener(type, fn);
      m.listeners.push([target, type, fn]);
    }

    function sideTag(side) {
      var t = el('span', 'ih-split-label');
      t.style.position = 'absolute';
      t.style.top = '60px'; // below the page header and its clock
      t.style[side] = '10px';
      t.style.whiteSpace = 'nowrap';
      t.style.background = 'rgba(0,0,0,0.7)';
      t.style.color = '#fff';
      t.style.padding = '3px 7px';
      t.style.fontSize = '13px';
      t.style.pointerEvents = 'none';
      return t;
    }

    function buildDivider() {
      var d = el('div', 'ih-split');
      d.style.position = 'absolute';
      d.style.top = '0';
      d.style.bottom = '0';
      d.style.width = '6px';
      d.style.marginLeft = '-3px';
      d.style.background = 'rgba(255,255,255,0.9)';
      d.style.boxShadow = '0 0 4px rgba(0,0,0,0.8)';
      d.style.cursor = 'ew-resize';
      d.style.zIndex = '20';
      d.style.touchAction = 'none';
      d.setAttribute('role', 'separator');
      d.setAttribute('aria-orientation', 'vertical');
      d.setAttribute('aria-label', 'Imagery swipe: earlier date left, slider date right');
      d.setAttribute('tabindex', '0');
      m.leftLabel = sideTag('right');
      m.rightLabel = sideTag('left');
      d.appendChild(m.leftLabel);
      d.appendChild(m.rightLabel);
      d.addEventListener('pointerdown', function (e) {
        m.dragging = true;
        if (e && e.pointerId !== undefined && typeof d.setPointerCapture === 'function') {
          try { d.setPointerCapture(e.pointerId); } catch (err) { /* keep going */ }
        }
        if (e && typeof e.preventDefault === 'function') e.preventDefault();
      });
      d.addEventListener('keydown', function (e) {
        var key = e && e.key;
        if (key !== 'ArrowLeft' && key !== 'ArrowRight') return;
        setSplit(m.split + (key === 'ArrowLeft' ? -SPLIT_STEP : SPLIT_STEP));
        if (typeof e.preventDefault === 'function') e.preventDefault();
      });
      var doc = global.document;
      var target = doc && typeof doc.addEventListener === 'function' ? doc : d;
      listen(target, 'pointermove', function (e) {
        if (!m.dragging || !e) return;
        var c = container();
        var rect = c && typeof c.getBoundingClientRect === 'function'
          ? c.getBoundingClientRect() : null;
        if (rect && rect.width > 0) setSplit((e.clientX - rect.left) / rect.width);
      });
      listen(target, 'pointerup', function () { m.dragging = false; });
      listen(target, 'pointercancel', function () { m.dragging = false; });
      m.divider = d;
    }

    function showDivider() {
      var c = container();
      if (!c) return;
      if (!m.divider) buildDivider();
      if (m.divider.parentNode !== c) c.appendChild(m.divider);
      setSplit(m.split);
      showTag();
    }

    function hideDivider() {
      m.dragging = false;
      if (m.divider && m.divider.parentNode) m.divider.parentNode.removeChild(m.divider);
    }

    // -- change detection ---------------------------------------------------

    function clearMask() {
      if (m.mask) {
        try { viewer.entities.remove(m.mask); } catch (e) { /* keep going */ }
      }
      m.mask = null;
      m.maskInfo = null;
    }

    function loadImage(url) {
      return new Promise(function (resolve, reject) {
        var Img = global.Image;
        if (typeof Img !== 'function') { reject(new Error('no Image')); return; }
        var img = new Img();
        var done = false;
        var timer = global.setTimeout(function () {
          if (!done) { done = true; reject(new Error('timeout')); }
        }, LOAD_TIMEOUT_MS);
        img.crossOrigin = 'anonymous';
        img.onload = function () {
          if (done) return;
          done = true;
          global.clearTimeout(timer);
          resolve(img);
        };
        img.onerror = function () {
          if (done) return;
          done = true;
          global.clearTimeout(timer);
          reject(new Error('tile'));
        };
        img.src = url;
      });
    }

    function pixelsOf(frame, block) {
      var urls = [];
      for (var dy = 0; dy < block.n; dy++) {
        for (var dx = 0; dx < block.n; dx++) {
          urls.push({ dx: dx, dy: dy,
            url: fillTile(frame.url, block.z, block.x0 + dx, block.y0 + dy) });
        }
      }
      return Promise.all(urls.map(function (u) { return loadImage(u.url); })).then(function (imgs) {
        var size = block.n * TILE_PX;
        var cv = el('canvas');
        cv.width = size;
        cv.height = size;
        var g = cv.getContext('2d');
        imgs.forEach(function (img, k) {
          g.drawImage(img, urls[k].dx * TILE_PX, urls[k].dy * TILE_PX, TILE_PX, TILE_PX);
        });
        return g.getImageData(0, 0, size, size).data; // throws on a tainted canvas
      });
    }

    function maskRows(a, b, frac, block) {
      return [
        ['FROM', a.label + (a.kind === 's2' ? ' (Sentinel-2 cloudless)' : ' (Wayback release)')],
        ['TO', b.label + (b.kind === 's2' ? ' (Sentinel-2 cloudless)' : ' (Wayback release)')],
        ['CHANGED', pct(frac) + ' of pixels'],
        ['THRESHOLD', 'brightness differs by more than ' + m.threshold + ' of 255'],
        ['TILES', GRID + ' x ' + GRID + ' at zoom ' + block.z],
        ['CAVEAT', 'Experimental: season, sun angle, haze and re-processing also count as change'],
        ['SOURCE', b.kind === 's2' ? 'Sentinel-2 cloudless by EOX (s2maps.eu)' : WAYBACK_CREDIT]
      ];
    }

    function detectChange() {
      if (!m.on || m.frames.length < 2) {
        say('Turn imagery history on and pick a place with at least two dates first.');
        return Promise.resolve(null);
      }
      var b = current();
      var ai = m.compareOn ? m.compareIndex : (m.index > 0 ? m.index - 1 : 0);
      if (ai === m.index) ai = m.index > 0 ? m.index - 1 : 1;
      var a = m.frames[ai];
      var c = centre();
      if (!a || !b || !c) return Promise.resolve(null);
      var block = viewTiles(c.lon, c.lat, c.height, Math.min(a.maxLevel, b.maxLevel));
      var seq = ++m.seq;
      say('Comparing ' + a.label + ' with ' + b.label + '...');
      return Promise.all([pixelsOf(a, block), pixelsOf(b, block)]).then(function (px) {
        if (seq !== m.seq) return null;
        var mask = changeMask(px[0], px[1], m.threshold);
        var frac = changedFraction(mask);
        var size = block.n * TILE_PX;
        var cv = el('canvas');
        cv.width = size;
        cv.height = size;
        var g = cv.getContext('2d');
        var img = g.createImageData(size, size);
        img.data.set(mask);
        g.putImageData(img, 0, 0);
        clearMask();
        var entity = viewer.entities.add({
          name: 'Imagery change ' + a.label + ' to ' + b.label,
          rectangle: {
            coordinates: C.Rectangle.fromDegrees(block.west, block.south, block.east, block.north),
            material: new C.ImageMaterialProperty({ image: cv, transparent: true })
          },
          properties: { type: 'Imagery change (experimental)',
            detail_rows: maskRows(a, b, frac, block) }
        });
        // A field over the whole view: the click handler looks beneath it first.
        entity.sdaBackground = true;
        m.mask = entity;
        m.maskInfo = { from: a.label, to: b.label, fraction: frac, z: block.z };
        say('Change ' + a.label + ' to ' + b.label + ': ' + pct(frac) + ' of the pixels in ' +
          'view differ (red). Experimental: season, sun angle and haze count as change too.');
        return m.maskInfo;
      }).catch(function () {
        if (seq !== m.seq) return null;
        say('Could not read the imagery tiles for change detection (the tile server ' +
          'refused or is offline).');
        return null;
      });
    }

    // -- panel ----------------------------------------------------------------

    function button(text, cls, fn) {
      var b = el('button', 'mode-btn ' + cls, text);
      b.type = 'button';
      b.addEventListener('click', fn);
      return b;
    }

    function ensureStyle() {
      var doc = global.document;
      if (!doc || !doc.head || doc.getElementById(STYLE_ID)) return;
      var st = el('style');
      st.id = STYLE_ID;
      st.textContent = [
        '.ih-select { width: 100%; box-sizing: border-box; background: rgba(0,0,0,0.6);',
        '  border: 1px solid rgba(138,180,248,0.3); color: var(--hud-color, #8ab4f8); font: inherit;',
        '  font-size: 9px; padding: 3px 4px; margin: 2px 0 4px; }',
        '.ih-compare-date { width: auto; margin: 0 0 0 4px; }',
        '.ih-controls { display: flex; flex-wrap: wrap; gap: 4px; margin: 4px 0; }',
        '.ih-controls .mode-btn, .ih-find { padding: 5px 8px; }',
        '.ih-find { width: 100%; margin-bottom: 4px; }',
        '.ih-slider { accent-color: var(--hud-color, #8ab4f8); }',
        '.ih-date { color: var(--hud-color, #8ab4f8); }',
        '.ih-status { margin-top: 4px; line-height: 1.4; }'
      ].join('\n');
      doc.head.appendChild(st);
    }

    function buildPanel() {
      if (!ctx.mount || typeof ctx.mount.appendChild !== 'function') return;
      ensureStyle();
      m.root = el('div', 'panel');
      var body = el('div', 'panel-body');

      var row = el('label', 'layer-toggle ih-row');
      m.enableBox = el('input', 'ih-enable');
      m.enableBox.type = 'checkbox';
      m.enableBox.addEventListener('change', function () { setEnabled(!!m.enableBox.checked); });
      row.appendChild(m.enableBox);
      row.appendChild(el('span', null, ' Past imagery of the view'));
      body.appendChild(row);

      m.kindSelect = el('select', 'ih-select ih-kind');
      KINDS.forEach(function (k) {
        var opt = el('option', null, k.label);
        opt.value = k.id;
        m.kindSelect.appendChild(opt);
      });
      m.kindSelect.value = m.kind;
      m.kindSelect.addEventListener('change', function () { setKind(m.kindSelect.value); });
      body.appendChild(m.kindSelect);

      m.findBtn = button('Find changes here', 'ih-find', function () { refreshChanges(); });
      m.findBtn.style.display = m.kind === 'wayback' ? '' : 'none';
      body.appendChild(m.findBtn);

      m.slider = el('input', 'ih-slider');
      m.slider.type = 'range';
      m.slider.setAttribute('min', '0');
      m.slider.setAttribute('max', '0');
      m.slider.setAttribute('step', '1');
      m.slider.setAttribute('aria-label', 'Imagery date');
      m.slider.style.width = '100%';
      m.slider.addEventListener('input', function () { pause(); showFrame(m.slider.value); });
      body.appendChild(m.slider);

      m.dateEl = el('div', 'ih-date');
      m.dateEl.style.fontSize = '11px';
      m.dateEl.style.margin = '2px 0';
      body.appendChild(m.dateEl);

      var ctl = el('div', 'ih-controls');
      m.playBtn = button('Play', 'ih-play', function () { if (m.playing) pause(); else play(); });
      ctl.appendChild(m.playBtn);
      m.detectBtn = button('Detect change (experimental)', 'ih-detect', function () {
        detectChange();
      });
      ctl.appendChild(m.detectBtn);
      var clr = button('Clear', 'ih-clear', function () { clearMask(); say(''); });
      ctl.appendChild(clr);
      body.appendChild(ctl);

      var cmp = el('label', 'layer-toggle ih-row');
      m.compareBox = el('input', 'ih-compare');
      m.compareBox.type = 'checkbox';
      m.compareBox.addEventListener('change', function () { setCompare(!!m.compareBox.checked); });
      cmp.appendChild(m.compareBox);
      cmp.appendChild(el('span', null, ' Swipe against '));
      m.compareSelect = el('select', 'ih-select ih-compare-date');
      m.compareSelect.addEventListener('change', function () {
        setCompareFrame(m.compareSelect.value);
      });
      cmp.appendChild(m.compareSelect);
      body.appendChild(cmp);

      var th = el('label', 'ih-row', 'Change threshold ');
      th.style.display = 'block';
      th.style.fontSize = '10px';
      m.thresholdInput = el('input', 'ih-threshold');
      m.thresholdInput.type = 'range';
      m.thresholdInput.setAttribute('min', '10');
      m.thresholdInput.setAttribute('max', '120');
      m.thresholdInput.setAttribute('step', '5');
      m.thresholdInput.value = String(DEFAULT_THRESHOLD);
      m.thresholdInput.addEventListener('input', function () {
        var v = Number(m.thresholdInput.value);
        if (finite(v)) m.threshold = v;
      });
      th.appendChild(m.thresholdInput);
      body.appendChild(th);

      m.statusEl = el('div', 'ih-status', 'Off. Turn on to step back through dated imagery of ' +
        'the view.');
      m.statusEl.style.fontSize = '10px';
      body.appendChild(m.statusEl);
      m.creditEl = el('div', 'ih-credit');
      m.creditEl.style.fontSize = '9px';
      m.creditEl.style.opacity = '0.75';
      body.appendChild(m.creditEl);

      m.root.appendChild(el('h3', null, PANEL_TITLE));
      m.root.appendChild(body);
      ctx.mount.appendChild(m.root);

      m.tag = el('div', 'ih-tag');
      m.tag.style.position = 'absolute';
      m.tag.style.left = '262px';  // right of the controls sidebar
      m.tag.style.bottom = '76px'; // above the time bar
      m.tag.style.background = 'rgba(0,0,0,0.7)';
      m.tag.style.color = '#fff';
      m.tag.style.padding = '3px 8px';
      m.tag.style.fontSize = '12px';
      m.tag.style.zIndex = '15';
      m.tag.style.pointerEvents = 'none';
      showDate();
    }

    function watchCamera() {
      var ev = viewer.camera && viewer.camera.moveEnd;
      if (!ev || typeof ev.addEventListener !== 'function') return;
      var remove = ev.addEventListener(onMoveEnd);
      m.untrack = typeof remove === 'function' ? remove : function () {
        if (typeof ev.removeEventListener === 'function') ev.removeEventListener(onMoveEnd);
      };
    }

    function destroy() {
      setEnabled(false);
      stopReadout();
      hideDivider();
      if (m.untrack) { m.untrack(); m.untrack = null; }
      m.listeners.forEach(function (l) {
        if (typeof l[0].removeEventListener === 'function') l[0].removeEventListener(l[1], l[2]);
      });
      m.listeners = [];
      if (m.root && m.root.parentNode) m.root.parentNode.removeChild(m.root);
    }

    buildPanel();
    watchCamera();
    startReadout();
    scheduleReadout();
    m.api = {
      setEnabled: setEnabled, setKind: setKind, showFrame: showFrame, play: play, pause: pause,
      setCompare: setCompare, setCompareFrame: setCompareFrame, setSplit: setSplit,
      detectChange: detectChange, clearMask: clearMask, refreshChanges: refreshChanges,
      updateReadout: updateReadout, destroy: destroy
    };
    return m;
  }

  var current = null;

  function init(ctx) {
    try {
      if (!ctx || !ctx.viewer || !ctx.viewer.scene || !ctx.viewer.imageryLayers ||
          !global.Cesium) {
        return false;
      }
      if (current) current.api.destroy();
      current = createModule(ctx);
      return true;
    } catch (err) {
      return false;
    }
  }

  function call(name) {
    return function (a) { return current ? current.api[name](a) : undefined; };
  }

  function timelapseFrames(kind, changes) {
    if (kind === 's2') return s2Frames();
    if (kind === 'wayback') {
      if (changes !== undefined) return framesFromChanges(changes);
      return current && current.kind === 'wayback' ? current.frames.slice()
        : framesFromChanges(current ? current.changes : []);
    }
    return [];
  }

  global.SDAImageHistory = {
    init: init,
    setEnabled: call('setEnabled'),
    setKind: call('setKind'),
    showFrame: call('showFrame'),
    play: call('play'),
    pause: call('pause'),
    setCompare: call('setCompare'),
    setCompareFrame: call('setCompareFrame'),
    setSplit: call('setSplit'),
    detectChange: function () {
      return current ? current.api.detectChange() : Promise.resolve(null);
    },
    clearMask: call('clearMask'),
    refreshChanges: function () {
      return current ? current.api.refreshChanges() : Promise.resolve(null);
    },
    isEnabled: function () { return !!(current && current.on); },
    isPlaying: function () { return !!(current && current.playing); },
    isCompareOn: function () { return !!(current && current.compareOn); },
    kind: function () { return current ? current.kind : null; },
    frameIndex: function () { return current ? current.index : -1; },
    frameLabel: function () {
      var f = current && current.frames[current.index];
      return f ? f.label : null;
    },
    maskInfo: function () { return current ? current.maskInfo : null; },
    updateReadout: function () {
      return current ? current.api.updateReadout() : Promise.resolve(null);
    },
    zoomForView: zoomForView,
    formatImageryDate: formatImageryDate,
    imageryDateRows: imageryDateRows,
    timelapseFrames: timelapseFrames,
    changeMask: changeMask,
    changedFraction: changedFraction,
    framesFromChanges: framesFromChanges,
    viewTiles: viewTiles,
    tileOf: tileOf,
    fillTile: fillTile,
    s2Url: s2Url,
    s2Credit: s2Credit,
    clampSplit: clampSplit,
    WAYBACK_TILE: WAYBACK_TILE,
    WAYBACK_HOST: WAYBACK_HOST,
    FRAME_MS: FRAME_MS,
    S2_FIRST: S2_FIRST,
    S2_LAST: S2_LAST
  };
})(typeof window !== 'undefined' ? window : this);
