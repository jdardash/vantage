// Area search for the WorldView globe: Claude looks through an area's imagery.
//
// The owner draws a box (two clicks on the globe) or takes the middle of the view,
// types what to look for ("swimming pools", "aircraft on the apron"), and the panel
// posts to POST /api/assistant/area-search (sda.routes.areasearch) with stream=true.
// The server cuts the box into at most 25 Esri World Imagery tiles at zoom 17, asks
// Claude on the owner's own plan (claude -p, no API spend) to name every match per
// tile with a confidence and a pixel box, and streams one NDJSON event per step:
// plan, searching, one per tile, done. This file draws the tile grid with its
// progress, and a marker per match that says what it is when clicked.
//
// Owner only: the panel stays hidden unless GET /api/assistant/status says the
// assistant is the owner's Claude Code, and the static build never asks. Claude's
// words are only ever set with textContent, never as markup.

(function (global) {
  'use strict';

  var STYLE_ID = 'areasearch-style';
  var MAX_TILES = 25;
  var ZOOM = 17;
  var MAX_LAT = 85.05112878;
  var CIRCUMFERENCE_M = 40075016.686;
  var VIEW_TILES_PER_SIDE = 4;  // "Use view": 16 tiles, two Claude calls
  var REQUEST_TIMEOUT_MS = 20 * 60 * 1000;
  var CREDIT = 'Imagery: Esri World Imagery (Esri, Maxar, Earthstar Geographics). ' +
    'Matches judged by Claude on your own plan; check them by eye.';

  var STATUS_TEXT = {
    pending: 'waiting',
    searching: 'Claude is looking',
    searched: 'searched',
    unreadable: 'answer could not be read',
    no_imagery: 'no imagery',
    failed: 'call failed',
    not_searched: 'not searched'
  };
  var STATUS_COLOR = {
    pending: '#8a8f98',
    searching: '#ffb000',
    searched: '#4fc3f7',
    unreadable: '#ff8800',
    no_imagery: '#ff8800',
    failed: '#ff5252',
    not_searched: '#8a8f98'
  };

  var CSS = [
    '.areasearch-intro, .areasearch-status, .areasearch-boxinfo { font-size: 10px; margin-top: 6px; }',
    '.areasearch-query { width: 100%; box-sizing: border-box; margin-top: 6px;',
    '  background: rgba(255,176,0,0.05); border: 1px solid rgba(255,176,0,0.15);',
    '  color: var(--hud-color, #ffb000); padding: 4px 6px; font-size: 11px;',
    '  font-family: inherit; border-radius: 2px; outline: none; }',
    '.areasearch-buttons { display: grid; grid-template-columns: 1fr 1fr; gap: 4px; margin: 6px 0 4px; }',
    '.areasearch-buttons button.areasearch-active { border-color: #ffb000; color: #ffb000; }',
    '.areasearch-grid { display: grid; gap: 2px; margin-top: 6px; }',
    '.areasearch-cell { font-size: 8px; text-align: center; padding: 2px 0; border-radius: 2px;',
    '  border: 1px solid rgba(255,255,255,0.15); color: #ddd; }',
    '.areasearch-error { color: #ff8800; }',
    '.areasearch-list { margin-top: 6px; max-height: 260px; overflow-y: auto; scrollbar-width: thin; }',
    '.areasearch-hit { display: flex; gap: 6px; width: 100%; background: none; border: none;',
    '  border-top: 1px solid rgba(255,176,0,0.08); padding: 4px 0; color: inherit; font: inherit;',
    '  font-size: 10px; cursor: pointer; text-align: left; }',
    '.areasearch-hit:hover { text-decoration: underline; }',
    '.areasearch-pct { flex: 0 0 34px; text-align: right; }',
    '.areasearch-tile { flex: 0 0 24px; color: var(--hud-dim, #7a5500); }',
    '.areasearch-credit { font-size: 9px; margin-top: 6px; color: var(--hud-dim, #7a5500); }'
  ].join('\n');

  // ---------------------------------------------------------------------
  // Pure helpers (exported for tests/test_globe_areasearch.py)
  // ---------------------------------------------------------------------

  function clampLat(lat) { return Math.max(-MAX_LAT, Math.min(MAX_LAT, lat)); }
  function lonToX(lon, z) { return (lon + 180) / 360 * Math.pow(2, z); }
  function latToY(lat, z) {
    var r = clampLat(lat) * Math.PI / 180;
    return (1 - Math.log(Math.tan(r) + 1 / Math.cos(r)) / Math.PI) / 2 * Math.pow(2, z);
  }
  function xToLon(x, z) { return x / Math.pow(2, z) * 360 - 180; }
  function yToLat(y, z) {
    var n = Math.PI * (1 - 2 * y / Math.pow(2, z));
    return Math.atan((Math.exp(n) - Math.exp(-n)) / 2) * 180 / Math.PI;
  }
  function tileWidthM(lat, z) {
    return CIRCUMFERENCE_M * Math.cos(clampLat(lat) * Math.PI / 180) / Math.pow(2, z);
  }

  // The same tile count the server works out (sda.areasearch.plan_tiles).
  function tileCount(box, zoom) {
    var z = zoom || ZOOM;
    var east = box.east > box.west ? box.east : box.east + 360;
    var cols = Math.max(1, Math.ceil(lonToX(east, z)) - 1 - Math.floor(lonToX(box.west, z)) + 1);
    var rows = Math.max(1, Math.ceil(latToY(box.south, z)) - 1 - Math.floor(latToY(box.north, z)) + 1);
    return { tiles: cols * rows, cols: cols, rows: rows };
  }

  // A box from two clicked corners. Longitudes take the shorter way round, so a box
  // drawn across the antimeridian keeps west > east, as the server expects.
  function normalizeBox(a, b) {
    if (!a || !b) return null;
    var south = Math.min(a.lat, b.lat);
    var north = Math.max(a.lat, b.lat);
    var lo = Math.min(a.lon, b.lon);
    var hi = Math.max(a.lon, b.lon);
    if (hi - lo > 180) return { south: south, west: hi, north: north, east: lo };
    return { south: south, west: lo, north: north, east: hi };
  }

  // A box n tiles on a side centred on a point, a hair inside the tile edges so the
  // server counts exactly n by n.
  function boxAround(lat, lon, perSide, zoom) {
    var z = zoom || ZOOM;
    var n = perSide || VIEW_TILES_PER_SIDE;
    var cx = lonToX(lon, z);
    var cy = latToY(lat, z);
    var x0 = Math.round(cx - n / 2);
    var y0 = Math.round(cy - n / 2);
    var eps = 0.01;
    var west = xToLon(x0 + eps, z);
    var east = xToLon(x0 + n - eps, z);
    if (west < -180) west += 360;
    if (east > 180) east -= 360;
    return { south: yToLat(y0 + n - eps, z), west: west, north: yToLat(y0 + eps, z), east: east };
  }

  function describeBox(box, zoom) {
    if (!box) return 'No box yet: draw one or use the view.';
    var c = tileCount(box, zoom);
    var w = tileWidthM((box.south + box.north) / 2, zoom || ZOOM);
    var size = (c.cols * w / 1000).toFixed(1) + ' x ' + (c.rows * w / 1000).toFixed(1) + ' km';
    if (c.tiles > MAX_TILES) {
      return 'This box needs ' + c.tiles + ' tiles; the search covers at most ' + MAX_TILES +
        '. Zoom in or draw a smaller box.';
    }
    return c.tiles + ' tile' + (c.tiles === 1 ? '' : 's') + ' at zoom ' + (zoom || ZOOM) +
      ' (' + c.cols + ' x ' + c.rows + '), about ' + size + '.';
  }

  // NDJSON text into events; a torn or junk line is skipped, never thrown.
  function parseLines(text) {
    var out = [];
    String(text || '').split('\n').forEach(function (line) {
      var t = line.replace(/^\s+|\s+$/g, '');
      if (!t) return;
      try {
        var ev = JSON.parse(t);
        if (ev && typeof ev === 'object' && !Array.isArray(ev)) out.push(ev);
      } catch (e) { /* skipped */ }
    });
    return out;
  }

  function pct(confidence) { return Math.round(Math.max(0, Math.min(1, +confidence || 0)) * 100) + '%'; }

  function str(v, max) {
    var s = v == null ? '' : String(v);
    return s.length > max ? s.slice(0, max) : s;
  }

  function markerRows(m) {
    return [
      ['LOOKING FOR', str(m.query, 200)],
      ['CLAUDE SAW', str(m.what, 120)],
      ['CONFIDENCE', pct(m.confidence)],
      ['TILE', str(m.tile, 4) + ' (zoom ' + str(m.zoom, 3) + ')'],
      ['WHERE', (+m.lat).toFixed(5) + ', ' + (+m.lon).toFixed(5)],
      ['SOURCE', 'Esri World Imagery, judged by Claude (your plan)'],
      ['MEANING', 'An approximate box from a model looking at one tile; check it by eye']
    ];
  }

  function tileRows(t, query) {
    var rows = [['TILE', str(t.label, 4) + ' (zoom ' + str(t.z, 3) + ')'],
      ['LOOKING FOR', str(query, 200)],
      ['STATUS', STATUS_TEXT[t.status] || str(t.status, 20)]];
    if (t.note) rows.push(['NOTE', str(t.note, 300)]);
    rows.push(['SOURCE', 'Esri World Imagery tile searched by Claude (your plan)']);
    return rows;
  }

  function describeError(status, detail) {
    if (typeof detail === 'string' && detail) return detail;
    if (status === 403) return 'Area search runs only on the owner\'s own computer.';
    if (status === 429) return 'An area search is already running; wait for it to finish.';
    if (status === 404) return 'This server has no area search. It may be an older build.';
    if (status === 0) return 'The server could not be reached.';
    return 'The area search failed (HTTP ' + status + ').';
  }

  function formatElapsed(seconds) {
    var s = Math.max(0, Math.floor(seconds));
    var m = Math.floor(s / 60);
    var r = s % 60;
    return m + ':' + (r < 10 ? '0' : '') + r;
  }

  // ---------------------------------------------------------------------
  // DOM and globe
  // ---------------------------------------------------------------------

  function el(tag, className, content) {
    var node = global.document.createElement(tag);
    if (className) node.className = className;
    if (content != null) node.textContent = content;
    return node;
  }

  function injectStyle() {
    var doc = global.document;
    if (doc.getElementById && doc.getElementById(STYLE_ID)) return;
    var style = el('style', '', CSS);
    style.id = STYLE_ID;
    (doc.head || doc.body).appendChild(style);
  }

  function radToDeg(r) { return r * 180 / Math.PI; }

  function createModule(ctx) {
    var mount = ctx.mount;
    var api = String(ctx.api || '').replace(/\/+$/, '');
    var C = global.Cesium;
    var viewer = ctx.viewer;
    var m = { box: null, enabled: true, busy: false, markers: [], tiles: {}, cells: {},
      entities: [], tileEntities: {}, handler: null, corner: null, preview: null,
      timer: null, startedAt: 0, groundH: 0, query: '', calls: 0, call: 0, available: false };
    injectStyle();

    var panel = el('div', 'panel collapsed areasearch');
    var title = el('h3', '', 'AREA SEARCH (CLAUDE)');
    panel.appendChild(title);
    var body = el('div', 'panel-body');
    panel.appendChild(body);
    panel.hidden = true;  // shown only once the server says this is the owner
    mount.appendChild(panel);
    title.addEventListener('click', function (e) {
      if (e && e.stopImmediatePropagation) e.stopImmediatePropagation();
      panel.classList.toggle('collapsed');
    });

    body.appendChild(el('div', 'areasearch-intro',
      'Claude looks through the imagery tile by tile and marks what you ask for. It runs ' +
      'on your Claude plan, at most ' + MAX_TILES + ' tiles (about 1.5 km square).'));
    var query = el('input', 'areasearch-query');
    query.type = 'text';
    query.maxLength = 200;
    query.placeholder = 'What to look for, e.g. swimming pools';
    query.setAttribute('aria-label', 'What to look for');
    body.appendChild(query);
    var buttons = el('div', 'areasearch-buttons');
    var drawBtn = el('button', 'mode-btn', 'DRAW BOX');
    var viewBtn = el('button', 'mode-btn', 'USE VIEW');
    var goBtn = el('button', 'mode-btn', 'SEARCH');
    var clearBtn = el('button', 'mode-btn', 'CLEAR');
    [drawBtn, viewBtn, goBtn, clearBtn].forEach(function (b) { buttons.appendChild(b); });
    body.appendChild(buttons);
    var boxInfo = el('div', 'areasearch-boxinfo', describeBox(null));
    body.appendChild(boxInfo);
    var grid = el('div', 'areasearch-grid');
    body.appendChild(grid);
    var status = el('div', 'areasearch-status', '');
    status.setAttribute('role', 'status');
    body.appendChild(status);
    var list = el('div', 'areasearch-list');
    body.appendChild(list);
    body.appendChild(el('div', 'areasearch-credit', CREDIT));

    var source = null;
    if (C && C.CustomDataSource && viewer && viewer.dataSources) {
      source = new C.CustomDataSource('Area search');
      viewer.dataSources.add(source);
    }
    var entities = source ? source.entities : (viewer && viewer.entities);

    function say(text, bad) {
      status.className = 'areasearch-status' + (bad ? ' areasearch-error' : '');
      status.textContent = text;
    }

    function addEntity(spec) {
      if (!entities) return null;
      try { var e = entities.add(spec); m.entities.push(e); return e; } catch (err) { return null; }
    }

    function removeEntity(e) {
      if (!e || !entities) return;
      try { entities.remove(e); } catch (err) { /* gone with the viewer */ }
      var at = m.entities.indexOf(e);
      if (at >= 0) m.entities.splice(at, 1);
    }

    function requestRender() {
      try { if (viewer && viewer.scene && viewer.scene.requestRender) viewer.scene.requestRender(); }
      catch (err) { /* nothing to redraw */ }
    }

    // Outlines are plain polylines a few metres above the ground under the box's
    // middle, not clampToGround: ground polylines are built asynchronously, and one
    // changed or removed before it is ready can leave Cesium's ground batch stuck and
    // hide every outline after it. A depth-fail material keeps a line visible where
    // terrain rises above that height. The area is at most about 1.5 km across.
    function groundHeight(b) {
      if (!b || !viewer || !viewer.scene || !viewer.scene.globe || !C || !C.Cartographic ||
          typeof C.Cartographic.fromDegrees !== 'function') return 0;
      var east = b.east < b.west ? b.east + 360 : b.east;
      var mid = (b.west + east) / 2;
      var points = [[mid, (b.south + b.north) / 2], [b.west, b.south], [b.west, b.north],
        [east, b.south], [east, b.north]];
      // The highest sample, never below the ellipsoid: a terrain tile not yet refined can
      // answer tens of metres low, and a line under the surface is a line not drawn.
      var best = 0;
      points.forEach(function (pt) {
        try {
          var lon = pt[0] > 180 ? pt[0] - 360 : pt[0];
          var h = viewer.scene.globe.getHeight(C.Cartographic.fromDegrees(lon, pt[1]));
          if (typeof h === 'number' && isFinite(h) && h > best) best = h;
        } catch (e) { /* no terrain here yet */ }
      });
      return best;
    }

    function ringPositions(b) {
      var east = b.east < b.west ? b.east + 360 : b.east;
      var h = m.groundH + 3;
      return [
        C.Cartesian3.fromDegrees(b.west, b.north, h), C.Cartesian3.fromDegrees(east, b.north, h),
        C.Cartesian3.fromDegrees(east, b.south, h), C.Cartesian3.fromDegrees(b.west, b.south, h),
        C.Cartesian3.fromDegrees(b.west, b.north, h)
      ];
    }

    // Positions go in through a CallbackProperty so Cesium draws each outline in its
    // per-frame polyline collection at once, rather than batching static geometry on a
    // worker, which can take many seconds to appear on a slow GPU.
    function outline(positions, css, width, alpha) {
      if (Array.isArray(positions)) {
        var fixed = positions;
        positions = new C.CallbackProperty(function () { return fixed; }, false);
      }
      return { positions: positions, width: width, arcType: C.ArcType ? C.ArcType.NONE : undefined,
        material: colour(css).withAlpha(alpha), depthFailMaterial: colour(css).withAlpha(alpha * 0.6) };
    }

    function colour(css) { return C.Color.fromCssColorString(css); }

    function clearDrawn() {
      m.entities.slice().forEach(removeEntity);
      m.entities = [];
      m.tileEntities = {};
      grid.textContent = '';
      list.textContent = '';
      m.cells = {};
      m.tiles = {};
      m.markers = [];
    }

    // One entity for the box, made once and never removed while the panel lives: its
    // corners follow m.box through a CallbackProperty, so dragging the second corner
    // never removes a ground polyline before Cesium has finished building it (which
    // can leave the ground batch stuck and hide every outline drawn after it).
    function drawBoxOutline() {
      if (!C || !entities) return;
      var props = { type: 'area search box', detail_rows: [
        ['MEANING', 'The box Claude will search'], ['SIZE', describeBox(m.box)]] };
      if (!m.preview) {
        try {
          m.preview = entities.add({
            name: 'Area search box',
            polyline: outline(new C.CallbackProperty(function () {
              return m.box ? ringPositions(m.box) : [];
            }, false), '#ffb000', 2, 0.9),
            properties: props
          });
          m.preview.sdaBackground = true;
        } catch (err) { m.preview = null; return; }
      } else {
        try { m.preview.properties = props; } catch (err) { /* keeps the old rows */ }
      }
      m.preview.show = !!m.box && m.enabled;
      requestRender();
    }

    function hideBoxOutline() {
      if (m.preview) m.preview.show = false;
      requestRender();
    }

    function setBox(box) {
      m.box = box;
      m.groundH = groundHeight(box);
      boxInfo.textContent = describeBox(box);
      clearDrawn();
      drawBoxOutline();
    }

    // ---- drawing -------------------------------------------------------
    function pickLatLon(position) {
      if (!viewer || !viewer.camera || !C) return null;
      try {
        var hit = viewer.camera.pickEllipsoid(position, viewer.scene.globe.ellipsoid);
        if (!hit) return null;
        var c = C.Cartographic.fromCartesian(hit);
        return { lat: radToDeg(c.latitude), lon: radToDeg(c.longitude) };
      } catch (e) { return null; }
    }

    function stopDrawing() {
      if (m.handler) { try { m.handler.destroy(); } catch (e) { /* already gone */ } }
      m.handler = null;
      m.corner = null;
      drawBtn.classList.remove('areasearch-active');
    }

    function startDrawing() {
      if (m.handler) { stopDrawing(); say(''); return; }
      if (!C || !C.ScreenSpaceEventHandler || !viewer) { say('Drawing needs the 3D globe.', true); return; }
      m.handler = new C.ScreenSpaceEventHandler(viewer.scene.canvas);
      drawBtn.classList.add('areasearch-active');
      say('Click one corner of the box, then the opposite corner.');
      m.handler.setInputAction(function (ev) {
        var p = pickLatLon(ev.position);
        if (!p) return;
        if (!m.corner) { m.corner = p; say('Now click the opposite corner.'); return; }
        var box = normalizeBox(m.corner, p);
        stopDrawing();
        setBox(box);
        say('');
      }, C.ScreenSpaceEventType.LEFT_CLICK);
      m.handler.setInputAction(function (ev) {
        if (!m.corner) return;
        var p = pickLatLon(ev.endPosition);
        if (!p) return;
        m.box = normalizeBox(m.corner, p);
        m.groundH = groundHeight(m.box);
        boxInfo.textContent = describeBox(m.box);
        drawBoxOutline();
      }, C.ScreenSpaceEventType.MOUSE_MOVE);
    }

    function viewCenter() {
      if (!viewer || !viewer.camera || !C) return null;
      try {
        var canvas = viewer.scene.canvas;
        var p = pickLatLon(new C.Cartesian2(canvas.clientWidth / 2, canvas.clientHeight / 2));
        if (p) return p;
      } catch (e) { /* fall through */ }
      var c = viewer.camera.positionCartographic;
      return c ? { lat: radToDeg(c.latitude), lon: radToDeg(c.longitude) } : null;
    }

    function useView() {
      var c = viewCenter();
      if (!c) { say('The middle of the view is not on the ground.', true); return null; }
      stopDrawing();
      setBox(boxAround(c.lat, c.lon, VIEW_TILES_PER_SIDE, ZOOM));
      say('');
      return m.box;
    }

    // ---- progress ------------------------------------------------------
    function paintTile(label) {
      var t = m.tiles[label];
      if (!t) return;
      var cell = m.cells[label];
      var css = STATUS_COLOR[t.status] || '#8a8f98';
      if (cell) {
        cell.style.borderColor = css;
        cell.style.background = t.status === 'searching' ? 'rgba(255,176,0,0.25)' :
          t.status === 'searched' && t.hits ? 'rgba(79,195,247,0.35)' : 'transparent';
        cell.title = label + ': ' + (STATUS_TEXT[t.status] || t.status) +
          (t.hits ? ', ' + t.hits + ' match' + (t.hits === 1 ? '' : 'es') : '') +
          (t.note ? '. ' + t.note : '');
        cell.textContent = label + (t.hits ? ' ' + t.hits : '');
      }
      if (!C) return;
      var width = t.status === 'searching' ? 3 : 2;
      var props = { type: 'area search tile', detail_rows: tileRows(t, m.query) };
      var held = m.tileEntities[label];
      if (held && held.polyline) {
        // Updated in place rather than removed and drawn again.
        try {
          held.polyline.material = colour(css).withAlpha(0.85);
          held.polyline.depthFailMaterial = colour(css).withAlpha(0.5);
          held.polyline.width = width;
          held.properties = props;
        } catch (err) { /* the old look stays */ }
        requestRender();
        return;
      }
      var e = addEntity({
        name: 'Area search tile ' + label,
        polyline: outline(ringPositions(t), css, width, 0.85),
        properties: props
      });
      if (e) { e.sdaBackground = true; e.show = m.enabled; }
      m.tileEntities[label] = e;
      requestRender();
    }

    function onPlan(ev) {
      clearDrawn();
      hideBoxOutline();  // the tile grid takes its place
      if (m.box) m.groundH = groundHeight(m.box);
      var cols = 1;
      (ev.tiles || []).forEach(function (t) {
        var col = String(t.label).replace(/[0-9]+$/, '');
        var idx = 0;
        for (var i = 0; i < col.length; i++) idx = idx * 26 + (col.charCodeAt(i) - 64);
        cols = Math.max(cols, idx);
      });
      grid.style.gridTemplateColumns = 'repeat(' + cols + ', 1fr)';
      (ev.tiles || []).forEach(function (t) {
        var tile = { label: t.label, z: t.z, south: t.south, west: t.west, north: t.north,
          east: t.east, status: 'pending', note: '', hits: 0 };
        m.tiles[t.label] = tile;
        var cell = el('div', 'areasearch-cell', t.label);
        m.cells[t.label] = cell;
        grid.appendChild(cell);
        paintTile(t.label);
      });
      m.calls = ev.calls || 0;
    }

    function addMarker(mk) {
      if (!C) return;
      var c = +mk.confidence || 0;
      var css = c >= 0.7 ? '#7CFC9A' : c >= 0.4 ? '#ffd54f' : '#ff8a65';
      var e = addEntity({
        name: str(mk.what, 120),
        position: C.Cartesian3.fromDegrees(+mk.lon, +mk.lat, m.groundH + 3),
        show: m.enabled,
        point: { pixelSize: 9, color: colour(css), outlineColor: C.Color.BLACK, outlineWidth: 2,
          disableDepthTestDistance: Number.POSITIVE_INFINITY },
        label: { text: pct(c), font: 'bold 12px monospace',
          fillColor: colour(css), outlineColor: C.Color.BLACK, outlineWidth: 3,
          style: C.LabelStyle ? C.LabelStyle.FILL_AND_OUTLINE : undefined,
          pixelOffset: new C.Cartesian2(0, -14),
          disableDepthTestDistance: Number.POSITIVE_INFINITY },
        properties: { type: 'area search match', detail_rows: markerRows(mk) }
      });
      addEntity({
        name: str(mk.what, 120) + ' (box)',
        polyline: outline(ringPositions(mk), css, 2, 0.9),
        properties: { type: 'area search match', detail_rows: markerRows(mk) }
      });
    }

    function flyToMarker(mk) {
      if (!viewer || !viewer.camera || !C) return;
      try {
        viewer.camera.flyTo({ destination: C.Cartesian3.fromDegrees(+mk.lon, +mk.lat, 450),
          duration: 1.5 });
      } catch (e) { /* the view stays */ }
    }

    function listMarkers(markers) {
      list.textContent = '';
      markers.forEach(function (mk) {
        var row = el('button', 'areasearch-hit');
        row.appendChild(el('span', 'areasearch-tile', str(mk.tile, 4)));
        row.appendChild(el('span', '', str(mk.what, 120)));
        row.appendChild(el('span', 'areasearch-pct', pct(mk.confidence)));
        row.title = 'Fly to this match';
        row.addEventListener('click', function () { flyToMarker(mk); });
        list.appendChild(row);
      });
    }

    function progressText() {
      var seconds = (Date.now() - m.startedAt) / 1000;
      var part = m.calls ? ' (call ' + m.call + ' of ' + m.calls + ')' : '';
      return 'Claude is looking' + part + '... ' + formatElapsed(seconds);
    }

    function onEvent(ev) {
      if (!ev || typeof ev !== 'object') return;
      if (ev.type === 'plan') { onPlan(ev); say('Fetching imagery...'); return; }
      if (ev.type === 'searching') {
        m.call = ev.call || 0;
        (ev.tiles || []).forEach(function (label) {
          if (m.tiles[label]) { m.tiles[label].status = 'searching'; paintTile(label); }
        });
        say(progressText());
        return;
      }
      if (ev.type === 'tile') {
        var t = m.tiles[ev.tile];
        if (!t) return;
        t.status = ev.status;
        t.note = ev.note || '';
        t.hits = (ev.markers || []).length;
        paintTile(ev.tile);
        (ev.markers || []).forEach(function (mk) { m.markers.push(mk); addMarker(mk); });
        listMarkers(m.markers.slice().sort(function (a, b) { return b.confidence - a.confidence; }));
        return;
      }
      if (ev.type === 'done') {
        (ev.tiles || []).forEach(function (t) {
          var held = m.tiles[t.label];
          if (held && held.status !== t.status) { held.status = t.status; held.note = t.note || '';
            paintTile(t.label); }
        });
        listMarkers(ev.markers || []);
        m.done = ev;
        say(str(ev.message, 600), !!ev.stopped);
      }
    }

    function finish() {
      m.busy = false;
      if (m.timer) { clearInterval(m.timer); m.timer = null; }
      goBtn.disabled = false;
    }

    function readStream(res) {
      var reader = res.body && typeof res.body.getReader === 'function' ? res.body.getReader() : null;
      if (!reader || typeof global.TextDecoder !== 'function') {
        return res.text().then(function (text) { parseLines(text).forEach(onEvent); });
      }
      var decoder = new global.TextDecoder();
      var buffer = '';
      function pump() {
        return reader.read().then(function (chunk) {
          if (chunk.done) { parseLines(buffer).forEach(onEvent); return; }
          buffer += decoder.decode(chunk.value, { stream: true });
          var cut = buffer.lastIndexOf('\n');
          if (cut >= 0) {
            parseLines(buffer.slice(0, cut)).forEach(onEvent);
            buffer = buffer.slice(cut + 1);
          }
          return pump();
        });
      }
      return pump();
    }

    function search() {
      if (m.busy) return Promise.resolve(null);
      var q = query.value.replace(/^\s+|\s+$/g, '');
      if (!q) { say('Type what to look for first.', true); return Promise.resolve(null); }
      if (!m.box && !useView()) return Promise.resolve(null);
      var count = tileCount(m.box, ZOOM);
      if (count.tiles > MAX_TILES) { say(describeBox(m.box), true); return Promise.resolve(null); }
      stopDrawing();
      m.busy = true;
      m.query = q;
      m.done = null;
      m.startedAt = Date.now();
      goBtn.disabled = true;
      say('Starting the search...');
      m.timer = setInterval(function () { if (m.busy && m.call) say(progressText()); }, 1000);
      var controller = typeof global.AbortController === 'function' ? new global.AbortController() : null;
      var killer = controller ? setTimeout(function () { controller.abort(); }, REQUEST_TIMEOUT_MS) : null;
      var payload = { query: q, south: m.box.south, west: m.box.west, north: m.box.north,
        east: m.box.east, zoom: ZOOM, stream: true };
      var init = { method: 'POST', headers: { 'Content-Type': 'application/json',
        Accept: 'application/x-ndjson' }, body: JSON.stringify(payload) };
      if (controller) init.signal = controller.signal;
      return global.fetch(api + '/api/assistant/area-search', init).then(function (res) {
        if (!res.ok) {
          return res.json().then(function (b) { return b; }, function () { return {}; })
            .then(function (b) { say(describeError(res.status, b && b.detail), true); });
        }
        return readStream(res).then(function () {
          if (!m.done) say('The search ended before its last answer arrived.', true);
        });
      }).then(null, function () {
        say(describeError(0), true);
      }).then(function () {
        if (killer) clearTimeout(killer);
        finish();
        return m.done;
      });
    }

    drawBtn.addEventListener('click', startDrawing);
    viewBtn.addEventListener('click', useView);
    goBtn.addEventListener('click', search);
    clearBtn.addEventListener('click', function () {
      if (m.busy) return;
      stopDrawing();
      m.box = null;
      clearDrawn();
      hideBoxOutline();
      boxInfo.textContent = describeBox(null);
      say('');
    });
    query.addEventListener('keydown', function (e) { if (e && e.key === 'Enter') search(); });

    // Owner only: ask once whether the assistant is the owner's Claude Code.
    global.fetch(api + '/api/assistant/status', { method: 'GET',
      headers: { Accept: 'application/json' } }).then(function (res) {
      return res.ok ? res.json() : null;
    }).then(function (s) {
      if (!s || s.backend !== 'claude-code') return;
      panel.hidden = false;
      m.available = !!s.available;
      if (!s.available) { say(str(s.reason, 300), true); goBtn.disabled = true; }
    }, function () { /* stays hidden */ });

    m.api = {
      setEnabled: function (on) {
        m.enabled = !!on;
        if (source) source.show = m.enabled;
        m.entities.forEach(function (e) { if (e) e.show = m.enabled; });
        if (m.preview) m.preview.show = m.enabled && !!m.box && !m.tiles[Object.keys(m.tiles)[0]];
        return m.enabled;
      },
      setBox: function (box) { setBox(box); return describeBox(box); },
      setQuery: function (q) { query.value = String(q || ''); },
      useView: useView,
      search: search,
      markers: function () { return m.markers.slice(); },
      tiles: function () { return m.tiles; },
      status: function () { return status.textContent; },
      visible: function () { return !panel.hidden; },
      entities: function () { return m.entities.slice(); },
      destroy: function () {
        stopDrawing();
        clearDrawn();
        if (m.preview && entities) { try { entities.remove(m.preview); } catch (e) { /* gone */ } }
        if (source && viewer && viewer.dataSources) {
          try { viewer.dataSources.remove(source); } catch (e) { /* gone */ }
        }
        mount.textContent = '';
      }
    };
    return m;
  }

  var current = null;

  function init(ctx) {
    try {
      if (!ctx || !ctx.mount || !global.document) return false;
      if (ctx.isStatic) return false;  // the static build never asks for the assistant
      if (current && current.api) current.api.destroy();
      current = createModule(ctx);
      return true;
    } catch (e) {
      if (global.console && console.warn) console.warn('area search failed to start: ' + (e && e.message));
      return false;
    }
  }

  function call(name) {
    return function (a, b) {
      return current && current.api && current.api[name] ? current.api[name](a, b) : undefined;
    };
  }

  global.SDAAreaSearch = {
    init: init,
    setEnabled: call('setEnabled'),
    setBox: call('setBox'),
    setQuery: call('setQuery'),
    useView: call('useView'),
    search: call('search'),
    markers: call('markers'),
    tiles: call('tiles'),
    status: call('status'),
    visible: call('visible'),
    entities: call('entities'),
    MAX_TILES: MAX_TILES,
    ZOOM: ZOOM,
    tileCount: tileCount,
    normalizeBox: normalizeBox,
    boxAround: boxAround,
    describeBox: describeBox,
    parseLines: parseLines,
    markerRows: markerRows,
    tileRows: tileRows,
    describeError: describeError,
    formatElapsed: formatElapsed
  };
})(typeof window !== 'undefined' ? window : this);
