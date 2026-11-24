// Export on the WorldView globe: any aircraft's, ship's or satellite's track, the
// archived tracks of the playback hour, or the layers in view now, as CSV, KML,
// GeoJSON or GPX. What Flightradar24 caps at 10 to 60 downloads a day and AirNav
// Radar, ARGOS ATLAS and Liveuamap sell, with no cap.
//
// Data: the server's export routes (sda/exporter.py, sda/routes/exporter.py):
//
//   GET /api/export/track/{ac|ship|sat}/{id}?start=&end=&format=
//   GET /api/export/tracks?kind=&start=&end=&south=&west=&north=&east=&format=
//   GET /api/export/view?layers=&south=&west=&north=&east=&format=
//
// Every feature in a file carries its source and licence. OpenSky Network,
// DeepStateMap and ACLED are left out because their terms forbid passing their
// data on, and private aircraft (PIA, LADD, or privacy unconfirmed) are withheld;
// the file says so and so does this panel, from the X-Export-Notes header. A file
// with nothing in it is not saved: the reason is shown instead.
//
// Page wiring: EXTENSIONS entry { global: 'SDAExport', mount: 'ext-exporter' }.
// playback.js calls SDAExport.attach(box, kind, id) under the Track (last 24 h)
// button that aviation.js and maritime.js put on the aircraft and ship cards, and
// SDAExport.exportArchive(...) from the playback panel. A selected satellite
// (sda:satellite-selected) gets an Export path row in this panel. No text is ever
// set as HTML. Frames: geodetic degrees.

(function (global) {
  'use strict';

  var STYLE_ID = 'sda-exporter-style';
  var FORMATS = ['kml', 'geojson', 'csv', 'gpx'];
  var FORMAT_NAMES = { kml: 'KML (Google Earth)', geojson: 'GeoJSON', csv: 'CSV', gpx: 'GPX' };
  var LAYERS = [
    ['aircraft', 'Aircraft (adsb.lol)'],
    ['vessels', 'Ships (AIS)'],
    ['quakes', 'Earthquakes (USGS)'],
    ['fires', 'Active fires (NASA FIRMS)'],
    ['conflict', 'Conflict: verified events and control of settlements'],
    ['history', 'Conflict history (UCDP)']
  ];
  // The page's layer keys that mean each export layer is on the globe now.
  var PAGE_LAYERS = {
    flights: 'aircraft', military: 'aircraft', aviation: 'aircraft', maritime: 'vessels',
    quakes: 'quakes', conflict: 'conflict'
  };
  var LEFT_OUT = 'No daily cap. Every feature carries its source and licence. Left out: ' +
    'OpenSky Network, DeepStateMap and ACLED (their terms forbid passing their data on) ' +
    'and private aircraft.';
  var STATIC_NOTE = 'Export needs the Vantage server; this static copy has none.';

  // ---------------------------------------------------------------------
  // Pure helpers (exported for the Node tests)
  // ---------------------------------------------------------------------
  function isNum(x) { return typeof x === 'number' && isFinite(x); }

  function format(f) { return FORMATS.indexOf(f) >= 0 ? f : 'kml'; }

  function boxQuery(b) {
    return 'south=' + b.south + '&west=' + b.west + '&north=' + b.north + '&east=' + b.east;
  }

  function trackUrl(kind, id, fmt, start, end) {
    var q = 'format=' + format(fmt);
    if (isNum(start)) q += '&start=' + Math.floor(start);
    if (isNum(end)) q += '&end=' + Math.ceil(end);
    return '/api/export/track/' + encodeURIComponent(kind) + '/' + encodeURIComponent(id) +
      '?' + q;
  }

  function archiveUrl(kind, start, end, box, fmt) {
    return '/api/export/tracks?kind=' + encodeURIComponent(kind) + '&start=' +
      Math.floor(start) + '&end=' + Math.ceil(end) + '&' + boxQuery(box) + '&format=' +
      format(fmt);
  }

  function viewUrl(layers, box, fmt) {
    return '/api/export/view?layers=' + encodeURIComponent(layers.join(',')) + '&' +
      boxQuery(box) + '&format=' + format(fmt);
  }

  // Export layers that the page shows now, in panel order.
  function layersFromVisible(visible) {
    var on = {};
    (visible || []).forEach(function (k) { if (PAGE_LAYERS[k]) on[PAGE_LAYERS[k]] = true; });
    return LAYERS.map(function (l) { return l[0]; }).filter(function (k) { return on[k]; });
  }

  function parseNotes(value) {
    if (!value) return [];
    try {
      var list = JSON.parse(value);
      return Array.isArray(list) ? list.map(String) : [];
    } catch (e) { return []; }
  }

  function fileName(disposition, fallback) {
    var m = /filename="?([^";]+)"?/.exec(String(disposition || ''));
    return m ? m[1] : fallback;
  }

  // The line shown after an export: what was saved, then every note.
  function summary(count, name, notes) {
    var head = count > 0
      ? count + (count === 1 ? ' feature' : ' features') + ' saved as ' + name + '.'
      : 'Nothing to save.';
    return [head].concat(notes || []).join(' ');
  }

  // With the whole globe on screen Cesium gives no useful view rectangle; a box around the
  // horizon seen from the camera (cartographic, radians and metres) stands in for it,
  // as in marine.js, so the far side of the Earth is not exported as "in view".
  function facingBox(cam) {
    var world = { south: -90, west: -180, north: 90, east: 180 };
    if (!cam || !isNum(cam.latitude) || !isNum(cam.longitude) || !isNum(cam.height) ||
        cam.height <= 0) return world;
    var d = 180 / Math.PI;
    var a = Math.acos(6371000 / (6371000 + cam.height)) * d;
    var lat = cam.latitude * d;
    var lon = cam.longitude * d;
    var wrap = function (x) { return ((x + 540) % 360) - 180; };
    var r3 = function (x) { return Math.round(x * 1000) / 1000; };
    var s = Math.max(-90, lat - a);
    var n = Math.min(90, lat + a);
    // Over a pole every longitude is in sight; west greater than east crosses 180.
    if (n >= 90 || s <= -90) return { south: r3(s), west: -180, north: r3(n), east: 180 };
    return { south: r3(s), west: r3(wrap(lon - a)), north: r3(n), east: r3(wrap(lon + a)) };
  }

  function viewBox(rect, cam) {
    if (!rect || !isNum(rect.west) || !isNum(rect.south) || !isNum(rect.east) ||
        !isNum(rect.north)) return facingBox(cam);
    // Cesium reports the whole world when the whole globe is on screen.
    if (rect.east - rect.west >= 2 * Math.PI - 1e-6 && rect.south <= -Math.PI / 2 + 1e-6 &&
        rect.north >= Math.PI / 2 - 1e-6) return facingBox(cam);
    var d = 180 / Math.PI;
    var r3 = function (x) { return Math.round(x * 1000) / 1000; };
    return { south: r3(Math.max(-90, rect.south * d)), west: r3(rect.west * d),
      north: r3(Math.min(90, rect.north * d)), east: r3(rect.east * d) };
  }

  // ---------------------------------------------------------------------
  // DOM
  // ---------------------------------------------------------------------
  var STYLE_CSS = [
    '.ex-row { display: flex; gap: 4px; align-items: center; flex-wrap: wrap; margin: 3px 0; }',
    '.ex-dim { font-size: 9px; color: var(--hud-dim, #7a5500); line-height: 1.4; }',
    '.ex-note { font-size: 9px; line-height: 1.4; margin: 2px 0; }',
    '.ex-row select { font-size: 9px; }'
  ].join('\n');

  function injectStyle() {
    var doc = global.document;
    if (doc.getElementById(STYLE_ID)) return;
    var style = doc.createElement('style');
    style.id = STYLE_ID;
    style.textContent = STYLE_CSS;
    doc.head.appendChild(style);
  }

  function el(tag, className, text) {
    var node = global.document.createElement(tag);
    if (className) node.className = className;
    if (text != null) node.textContent = text;
    return node;
  }

  function button(text, title) {
    var b = el('button', 'mode-btn', text);
    if (title) b.setAttribute('title', title);
    return b;
  }

  function formatSelect(initial) {
    var sel = el('select');
    sel.setAttribute('title', 'File format');
    FORMATS.forEach(function (f) {
      var o = el('option', null, FORMAT_NAMES[f]);
      o.value = f;
      sel.appendChild(o);
    });
    sel.value = format(initial);
    return sel;
  }

  // Default saver: an object URL behind a temporary link. Replaced in tests.
  function saveFile(data, name, type) {
    var doc = global.document;
    var blob = (typeof global.Blob === 'function' && !(data instanceof global.Blob))
      ? new global.Blob([data], { type: type || 'application/octet-stream' }) : data;
    var url = global.URL.createObjectURL(blob);
    var a = doc.createElement('a');
    a.href = url;
    a.download = name;
    a.style.display = 'none';
    doc.body.appendChild(a);
    a.click();
    doc.body.removeChild(a);
    global.setTimeout(function () { global.URL.revokeObjectURL(url); }, 4000);
  }

  var saver = saveFile;

  // ---------------------------------------------------------------------
  // The module
  // ---------------------------------------------------------------------
  function createModule(ctx) {
    var viewer = ctx.viewer;
    var api = ctx.api || '';
    var m = { satId: null, satName: '', fmt: 'kml' };

    function header(r, name) {
      return r && r.headers && typeof r.headers.get === 'function' ? r.headers.get(name) : null;
    }

    // Fetch an export, save it when it holds anything, and say what happened.
    function download(path, noteEl, fallbackName) {
      if (ctx.isStatic) {
        if (noteEl) noteEl.textContent = STATIC_NOTE;
        return Promise.resolve(null);
      }
      if (noteEl) noteEl.textContent = 'Preparing the file...';
      return global.fetch(api + path).then(function (r) {
        if (!r.ok) {
          return r.json().catch(function () { return {}; }).then(function (d) {
            var why = d && typeof d.detail === 'string' ? d.detail : 'HTTP ' + r.status;
            throw new Error(why);
          });
        }
        var count = Number(header(r, 'X-Export-Count') || 0);
        var notes = parseNotes(header(r, 'X-Export-Notes'));
        var name = fileName(header(r, 'Content-Disposition'), fallbackName);
        var type = header(r, 'Content-Type') || '';
        var body = typeof r.blob === 'function' ? r.blob() : r.text();
        return body.then(function (data) {
          if (count > 0) saver(data, name, type);
          var text = summary(count, name, notes);
          if (noteEl) noteEl.textContent = text;
          return { count: count, notes: notes, name: name, saved: count > 0, text: text };
        });
      }).catch(function (err) {
        var text = 'The export did not finish (' + ((err && err.message) || 'error') + ').';
        if (noteEl) noteEl.textContent = text;
        return { count: 0, notes: [], saved: false, text: text };
      });
    }

    function viewRect() {
      var rect = null;
      try { rect = viewer.camera.computeViewRectangle(viewer.scene.globe.ellipsoid); }
      catch (e) { rect = null; }
      var cam = null;
      try { cam = viewer.camera.positionCartographic; } catch (e) { cam = null; }
      return viewBox(rect, cam);
    }

    // -- panel -------------------------------------------------------------
    m.root = el('div', 'panel collapsed');
    var head = el('h3', null, 'Export (KML, GeoJSON, CSV, GPX)');
    var body = el('div', 'panel-body');
    body.appendChild(el('div', 'ex-dim', 'Save the layers in view, or a selected ' +
      "satellite's path, for Google Earth, QGIS or a spreadsheet. Aircraft and ship " +
      'tracks: the Export button on their cards.'));
    m.boxes = {};
    var visible = layersFromVisible(typeof ctx.getVisibleLayers === 'function'
      ? ctx.getVisibleLayers() : []);
    LAYERS.forEach(function (l) {
      var wrap = el('label', 'ex-dim');
      var box = el('input');
      box.setAttribute('type', 'checkbox');
      box.checked = visible.indexOf(l[0]) >= 0;
      wrap.appendChild(box);
      wrap.appendChild(global.document.createTextNode(' ' + l[1]));
      var line = el('div', 'ex-row');
      line.appendChild(wrap);
      body.appendChild(line);
      m.boxes[l[0]] = box;
    });
    var row = el('div', 'ex-row');
    m.fmtSel = formatSelect('kml');
    m.viewBtn = button('EXPORT VIEW', 'Save what the ticked layers hold inside the view now');
    row.appendChild(m.fmtSel);
    row.appendChild(m.viewBtn);
    body.appendChild(row);
    m.viewNote = el('div', 'ex-note', '');
    body.appendChild(m.viewNote);
    m.satRow = el('div', 'ex-row');
    m.satLabel = el('span', 'ex-dim', 'Select a satellite to export its path.');
    m.satBtn = button('EXPORT PATH (NEXT 3 H)', "Save the selected satellite's ground path " +
      'for the next three hours, computed with SGP4');
    m.satBtn.disabled = true;
    m.satRow.appendChild(m.satLabel);
    m.satRow.appendChild(m.satBtn);
    body.appendChild(m.satRow);
    m.satNote = el('div', 'ex-note', '');
    body.appendChild(m.satNote);
    body.appendChild(el('div', 'ex-dim', ctx.isStatic ? STATIC_NOTE : LEFT_OUT));
    m.root.appendChild(head);
    m.root.appendChild(body);

    function chosenLayers() {
      return LAYERS.map(function (l) { return l[0]; })
        .filter(function (k) { return m.boxes[k].checked; });
    }

    function exportView() {
      var layers = chosenLayers();
      if (!layers.length) {
        m.viewNote.textContent = 'Tick at least one layer.';
        return Promise.resolve(null);
      }
      return download(viewUrl(layers, viewRect(), m.fmtSel.value), m.viewNote,
        'vantage-view.' + format(m.fmtSel.value));
    }

    function selectSatellite(id, name) {
      m.satId = id;
      m.satName = name || ('NORAD ' + id);
      m.satLabel.textContent = 'Satellite: ' + m.satName;
      m.satBtn.disabled = false;
      m.satNote.textContent = '';
    }

    function exportSatellite() {
      if (m.satId == null) return Promise.resolve(null);
      return download(trackUrl('sat', String(m.satId), m.fmtSel.value), m.satNote,
        'vantage-sat.' + format(m.fmtSel.value));
    }

    m.viewBtn.addEventListener('click', exportView);
    m.satBtn.addEventListener('click', exportSatellite);
    if (global.document && typeof global.document.addEventListener === 'function') {
      global.document.addEventListener('sda:satellite-selected', function (e) {
        var d = e && e.detail;
        if (d && d.noradId != null) selectSatellite(d.noradId, d.name);
      });
    }

    // A row on a card: format, EXPORT TRACK and a note line.
    function attach(target, kind, id, opts) {
      if (!target || typeof target.appendChild !== 'function' || id == null || id === '') {
        return null;
      }
      if (kind !== 'ac' && kind !== 'ship' && kind !== 'sat') return null;
      var o = opts || {};
      var box = el('div', 'ex-card');
      var r = el('div', 'ex-row');
      var sel = formatSelect(m.fmtSel.value);
      var what = kind === 'ac' ? 'aircraft' : kind === 'ship' ? 'ship' : 'satellite';
      var btn = button(o.label || 'EXPORT TRACK', 'Save where this ' + what + ' went' +
        (kind === 'sat' ? '' : ' in the last 24 hours') + ' as a file');
      var note = el('div', 'ex-note', '');
      r.appendChild(btn);
      r.appendChild(sel);
      box.appendChild(r);
      box.appendChild(note);
      btn.addEventListener('click', function () {
        var start = typeof o.start === 'function' ? o.start() : o.start;
        var end = typeof o.end === 'function' ? o.end() : o.end;
        download(trackUrl(kind, String(id), sel.value, start, end), note,
          'vantage-' + kind + '-' + id + '.' + format(sel.value));
      });
      target.appendChild(box);
      return box;
    }

    function exportArchive(kind, start, end, noteEl, fmt) {
      return download(archiveUrl(kind, start, end, viewRect(), fmt || m.fmtSel.value), noteEl,
        'vantage-' + kind + '-archive.' + format(fmt || m.fmtSel.value));
    }

    m.attach = attach;
    m.exportView = exportView;
    m.exportSatellite = exportSatellite;
    m.exportArchive = exportArchive;
    m.selectSatellite = selectSatellite;
    m.download = download;
    return m;
  }

  var current = null;

  function init(ctx) {
    try {
      if (!ctx || !ctx.mount || typeof ctx.mount.appendChild !== 'function') return false;
      if (!ctx.viewer) return false;
      injectStyle();
      current = createModule(ctx);
      ctx.mount.appendChild(current.root);
      return true;
    } catch (err) {
      return false;
    }
  }

  global.SDAExport = {
    init: init,
    attach: function (target, kind, id, opts) {
      return current ? current.attach(target, kind, id, opts) : null;
    },
    exportView: function () { return current ? current.exportView() : Promise.resolve(null); },
    exportArchive: function (kind, start, end, noteEl, fmt) {
      return current ? current.exportArchive(kind, start, end, noteEl, fmt)
        : Promise.resolve(null);
    },
    exportSatellite: function () {
      return current ? current.exportSatellite() : Promise.resolve(null);
    },
    selectSatellite: function (id, name) { if (current) current.selectSatellite(id, name); },
    _setSaver: function (fn) { saver = typeof fn === 'function' ? fn : saveFile; },
    FORMATS: FORMATS,
    LAYERS: LAYERS,
    trackUrl: trackUrl,
    archiveUrl: archiveUrl,
    viewUrl: viewUrl,
    layersFromVisible: layersFromVisible,
    parseNotes: parseNotes,
    fileName: fileName,
    summary: summary,
    viewBox: viewBox
  };
})(typeof window !== 'undefined' ? window : this);
