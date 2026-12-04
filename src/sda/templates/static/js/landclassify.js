// Classify land from your own examples, the free counterpart of Google's
// Classify. Name classes, drop at least 3 points in each of at least 2
// classes on the globe, and CLASSIFY: the server (POST /api/classify,
// sda/routes/landclassify.py) finds the least cloudy Sentinel-2 L2A scene of
// the chosen year over the view, trains a random forest on the pixels under
// your points (bands B02 B03 B04 B08 B11 B12 plus NDVI, NDWI and NDBI) and
// labels every 10 m cell of a box of at most 0.1 by 0.1 degrees at the centre
// of the view.
//
// Drawn: each training point is an Entity (name, properties.type and
// detail_rows) in its class colour; the dashed outline shows the box a
// classify covers; the class map is one ground rectangle with the map painted
// on a canvas. The map is drawn under everything (sdaBackground), and a click
// on it opens a card (ctx.showInfoCard) naming the class at that spot with
// the scene, date, cloud cover and model.
//
// While a class's DROP button is on, globe clicks place points for it and the
// page's own click handler stands aside (isActive()); Escape or the button
// again stops dropping.
//
//   SDALandClassify.ruleSentence(counts) -> sentence or null
//   SDALandClassify.classifyBox(view, centre) -> {south, west, north, east, cropped}
//   SDALandClassify.classAt(result, lat, lon) -> class index, -1 for no data, null outside
//   SDALandClassify.decodeLabels(b64) -> Uint8Array
//   SDALandClassify.init(ctx) / setEnabled(on) / isActive() / state()
//
// The static demo build has no /api routes; there the panel says so. Text is
// only ever set with textContent. Geodetic degrees only.
(function (global) {
  'use strict';

  var PANEL_TITLE = 'Classify land';
  var STYLE_ID = 'sda-landclassify-style';
  var MAX_SPAN = 0.1;
  var MIN_CLASSES = 2;
  var MIN_POINTS = 3;
  var MAX_CLASSES = 12;
  var NODATA = 255;
  var RULE = 'Classify needs at least 2 classes with at least 3 points each.';
  var PALETTE = ['#1e6eff', '#2e9d3a', '#d6402e', '#d9b23a', '#8e5bd0', '#17a8a8',
    '#f07f1d', '#8a8a8a', '#e377c2', '#8c564b', '#bcbd22', '#ffffff'];
  var DEFAULT_CLASSES = ['Water', 'Vegetation', 'Built-up', 'Bare ground'];
  var MAP_ALPHA = 0.72;
  var POINT_PX = 10;
  var R2D = 180 / Math.PI;
  var DEG = '°';
  var CREDIT = 'Imagery: contains modified Copernicus Sentinel data (ESA), Sentinel-2 L2A ' +
    'via Element 84 Earth Search on AWS. Classes: a random forest trained on your points.';
  var STATIC_TEXT = 'Classify needs the Vantage server; the static demo cannot read Sentinel-2.';
  var WORKING = 'Finding the clearest Sentinel-2 scene of {year} and reading six bands ' +
    '(tens of megabytes, up to a minute the first time)...';

  var wanted = { on: false };
  var current = null;

  // ------------------------------------------------------------------ pure helpers

  function isNum(v) { return typeof v === 'number' && isFinite(v); }

  // RULE when the per-class point counts break it, else null.
  function ruleSentence(counts) {
    if (!counts || counts.length < MIN_CLASSES) return RULE;
    for (var i = 0; i < counts.length; i++) if (!(counts[i] >= MIN_POINTS)) return RULE;
    return null;
  }

  // The box a classify covers: the view, cut to MAX_SPAN degrees around the
  // centre, kept on one side of the antimeridian.
  function classifyBox(view, centre) {
    var half = MAX_SPAN / 2;
    var lat = centre && isNum(centre.lat) ? centre.lat : (view ? (view.south + view.north) / 2 : 0);
    var lon = centre && isNum(centre.lon) ? centre.lon : (view ? (view.west + view.east) / 2 : 0);
    var b = { south: lat - half, north: lat + half, west: lon - half, east: lon + half, cropped: true };
    if (view && isNum(view.south) && view.west <= view.east) {
      var fits = view.north - view.south <= MAX_SPAN && view.east - view.west <= MAX_SPAN;
      b.south = Math.max(b.south, view.south);
      b.north = Math.min(b.north, view.north);
      b.west = Math.max(b.west, view.west);
      b.east = Math.min(b.east, view.east);
      b.cropped = !fits;
    }
    b.south = Math.max(-89.9, b.south);
    b.north = Math.min(89.9, b.north);
    if (b.west < -180) { b.east = Math.min(-180 + MAX_SPAN, b.east - b.west - 180); b.west = -180; }
    if (b.east > 180) { b.west = Math.max(180 - MAX_SPAN, 180 - (b.east - b.west)); b.east = 180; }
    ['south', 'west', 'north', 'east'].forEach(function (k) { b[k] = Math.round(b[k] * 1e5) / 1e5; });
    if (b.north - b.south > MAX_SPAN) b.north = b.south + MAX_SPAN;
    if (b.east - b.west > MAX_SPAN) b.east = b.west + MAX_SPAN;
    return b;
  }

  function inBox(b, lat, lon) {
    return lat >= b.south && lat <= b.north && lon >= b.west && lon <= b.east;
  }

  var B64 = 'ABCDEFGHIJKLMNOPQRSTUVWXYZabcdefghijklmnopqrstuvwxyz0123456789+/';

  function decodeLabels(b64) {
    var s = String(b64 || '').replace(/[^A-Za-z0-9+/]/g, '');
    var out = new Uint8Array(Math.floor(s.length * 3 / 4));
    var lut = {};
    for (var k = 0; k < 64; k++) lut[B64.charAt(k)] = k;
    var o = 0;
    for (var i = 0; i < s.length; i += 4) {
      var a = lut[s.charAt(i)], b = lut[s.charAt(i + 1)];
      var c = i + 2 < s.length ? lut[s.charAt(i + 2)] : 0;
      var d = i + 3 < s.length ? lut[s.charAt(i + 3)] : 0;
      var n = (a << 18) | (b << 12) | (c << 6) | d;
      if (o < out.length) out[o++] = (n >> 16) & 255;
      if (i + 2 < s.length && o < out.length) out[o++] = (n >> 8) & 255;
      if (i + 3 < s.length && o < out.length) out[o++] = n & 255;
    }
    return out;
  }

  // Class index at a spot of a classify result: -1 for no data, null outside.
  function classAt(res, lat, lon) {
    if (!res || !res.labels || !inBox(res, lat, lon)) return null;
    var r = Math.min(res.rows - 1, Math.floor((res.north - lat) / (res.north - res.south) * res.rows));
    var c = Math.min(res.cols - 1, Math.floor((lon - res.west) / (res.east - res.west) * res.cols));
    var v = res.labels[r * res.cols + c];
    return v === NODATA || v === undefined ? -1 : v;
  }

  function hexRgb(hex) {
    var m = /^#?([0-9a-f]{6})$/i.exec(String(hex || ''));
    if (!m) return [255, 255, 255];
    var n = parseInt(m[1], 16);
    return [(n >> 16) & 255, (n >> 8) & 255, n & 255];
  }

  function fmtLatLon(lat, lon) {
    return Math.abs(lat).toFixed(5) + DEG + (lat >= 0 ? 'N' : 'S') + ' ' +
      Math.abs(lon).toFixed(5) + DEG + (lon >= 0 ? 'E' : 'W');
  }

  function boxKm(b) {
    var h = (b.north - b.south) * 111.32;
    var w = (b.east - b.west) * 111.32 * Math.cos((b.south + b.north) / 2 * Math.PI / 180);
    return w.toFixed(1) + ' by ' + h.toFixed(1) + ' km';
  }

  // ------------------------------------------------------------------ module

  function el(tag, cls, text) {
    var e = global.document.createElement(tag);
    if (cls) e.className = cls;
    if (text !== undefined && text !== null) e.textContent = String(text);
    return e;
  }

  var STYLE_CSS = [
    '.lcl-note { font-size: 9px; color: var(--hud-dim, #a5abb3); margin-bottom: 5px; line-height: 1.4; }',
    '.lcl-row { display: flex; gap: 3px; margin-bottom: 4px; align-items: center; }',
    '.lcl-row .mode-btn { flex: 1; font-size: 8px; padding: 3px 2px; }',
    '.lcl-class { display: flex; gap: 3px; margin-bottom: 3px; align-items: center; }',
    '.lcl-swatch { width: 12px; height: 12px; border: 1px solid rgba(255,255,255,0.6); flex: 0 0 12px; }',
    '.lcl-name { flex: 1; min-width: 0; font-size: 9px; background: rgba(0,0,0,0.4); ' +
      'color: var(--hud-text, #8ab4f8); border: 1px solid rgba(138,180,248,0.3); padding: 2px 3px; }',
    '.lcl-count { font-size: 9px; color: var(--hud-text, #8ab4f8); width: 22px; text-align: right; }',
    '.lcl-class .mode-btn { flex: 0 0 auto; font-size: 8px; padding: 2px 4px; }',
    '.lcl-select { flex: 1; font-size: 9px; background: rgba(0,0,0,0.4); color: var(--hud-text, #8ab4f8); ' +
      'border: 1px solid rgba(138,180,248,0.3); }',
    '.lcl-status { font-size: 9px; color: var(--hud-text, #8ab4f8); min-height: 11px; line-height: 1.4; margin-top: 3px; }',
    '.lcl-legend { margin-top: 4px; }',
    '.lcl-leg { display: flex; gap: 4px; align-items: center; font-size: 9px; color: var(--hud-text, #8ab4f8); }',
    '.lcl-leg span.v { margin-left: auto; color: var(--hud-dim, #a5abb3); }',
    '.lcl-scene { font-size: 8px; color: var(--hud-dim, #a5abb3); margin-top: 4px; line-height: 1.35; }',
    '.lcl-credit { font-size: 8px; color: var(--hud-dim, #a5abb3); opacity: 0.8; margin-top: 5px; line-height: 1.3; }'
  ].join('\n');

  function injectStyle() {
    var doc = global.document;
    if (!doc || !doc.head || (doc.getElementById && doc.getElementById(STYLE_ID))) return;
    var s = doc.createElement('style');
    s.id = STYLE_ID;
    s.textContent = STYLE_CSS;
    doc.head.appendChild(s);
  }

  function createModule(ctx) {
    var viewer = ctx.viewer;
    var scene = viewer.scene;
    var camera = viewer.camera;
    var C = global.Cesium;
    var m = {
      on: false, classes: [], points: [], dropping: -1, year: null, years: [],
      result: null, mapEntity: null, boxEntity: null, busy: false, seq: 0, status: '',
      destroyed: false, mapShown: true
    };
    var ui = {};
    var cleanup = [];

    function setStatus(text) {
      m.status = text || '';
      if (ui.status) ui.status.textContent = m.status;
    }

    function button(label, title, fn) {
      var b = el('button', 'mode-btn', label);
      if (title) b.setAttribute('title', title);
      b.addEventListener('click', function (e) { if (e && e.stopPropagation) e.stopPropagation(); fn(); });
      return b;
    }

    function setPressed(b, on) {
      if (!b) return;
      b.setAttribute('aria-pressed', on ? 'true' : 'false');
      if (b.classList) b.classList.toggle('active', !!on);
    }

    // -------- picking

    function pickLatLon(pos) {
      if (!pos) return null;
      var hit = null;
      if (scene.globe && scene.globe.show !== false && typeof scene.globe.pick === 'function' &&
          typeof camera.getPickRay === 'function') {
        try { hit = scene.globe.pick(camera.getPickRay(pos), scene); } catch (err) { hit = null; }
      }
      if (!hit && typeof camera.pickEllipsoid === 'function') {
        try { hit = camera.pickEllipsoid(pos, scene.globe ? scene.globe.ellipsoid : undefined); } catch (err) { hit = null; }
      }
      if (!hit) return null;
      var g = C.Cartographic.fromCartesian(hit);
      return g ? { lat: g.latitude * R2D, lon: g.longitude * R2D } : null;
    }

    function viewState() {
      var view = null;
      try {
        var r = camera.computeViewRectangle ? camera.computeViewRectangle(scene.globe ? scene.globe.ellipsoid : undefined) : null;
        if (r && isNum(r.west)) view = { south: r.south * R2D, west: r.west * R2D, north: r.north * R2D, east: r.east * R2D };
      } catch (e) { view = null; }
      var centre = null;
      var canvas = scene.canvas;
      if (canvas && C.Cartesian2) {
        centre = pickLatLon(new C.Cartesian2((canvas.clientWidth || canvas.width) / 2,
          (canvas.clientHeight || canvas.height) / 2));
      }
      if (!centre && camera.positionCartographic) {
        centre = { lat: camera.positionCartographic.latitude * R2D, lon: camera.positionCartographic.longitude * R2D };
      }
      return classifyBox(view, centre);
    }

    // -------- classes and points

    function counts() {
      return m.classes.map(function (c, i) {
        return m.points.filter(function (p) { return p.cls === i; }).length;
      });
    }

    function pointRows(p) {
      var c = m.classes[p.cls];
      return [['CLASS', c.name], ['POSITION', fmtLatLon(p.lat, p.lon)],
        ['TRAINS ON', 'the 3 by 3 Sentinel-2 pixels (30 by 30 m) around this point'],
        ['REMOVE', 'UNDO in the Classify land panel, or CLEAR for all']];
    }

    function drawPoint(p) {
      var c = m.classes[p.cls];
      var col = C.Color.fromCssColorString(c.color);
      p.entity = viewer.entities.add({
        name: 'Training point: ' + c.name,
        position: C.Cartesian3.fromDegrees(p.lon, p.lat, 0),
        point: {
          pixelSize: POINT_PX, color: col, outlineColor: C.Color.WHITE, outlineWidth: 2,
          heightReference: C.HeightReference ? C.HeightReference.CLAMP_TO_GROUND : undefined,
          disableDepthTestDistance: Number.POSITIVE_INFINITY
        },
        properties: { type: 'classify training point', detail_rows: pointRows(p) }
      });
    }

    function redrawPoints() {
      m.points.forEach(function (p) {
        if (p.entity) viewer.entities.remove(p.entity);
        drawPoint(p);
      });
    }

    function addPoint(lat, lon) {
      if (m.dropping < 0 || !m.classes[m.dropping]) return null;
      var p = { cls: m.dropping, lat: lat, lon: lon, entity: null };
      m.points.push(p);
      drawPoint(p);
      renderClasses();
      var box = viewState();
      drawBox(box);
      var n = counts()[p.cls];
      setStatus(m.classes[p.cls].name + ': ' + n + ' point' + (n === 1 ? '' : 's') +
        (inBox(box, lat, lon) ? '.' : '; this one is outside the classify box (dashed) and will not count.'));
      return p;
    }

    function undo() {
      var p = m.points.pop();
      if (p && p.entity) viewer.entities.remove(p.entity);
      renderClasses();
      setStatus(p ? 'Removed the last point.' : 'No points to remove.');
    }

    function clearPoints() {
      m.points.forEach(function (p) { if (p.entity) viewer.entities.remove(p.entity); });
      m.points = [];
      renderClasses();
      setStatus('Points cleared.');
    }

    function addClass(name) {
      if (m.classes.length >= MAX_CLASSES) { setStatus('At most ' + MAX_CLASSES + ' classes.'); return null; }
      var used = m.classes.map(function (c) { return c.color; });
      var color = PALETTE.filter(function (c) { return used.indexOf(c) < 0; })[0] || PALETTE[0];
      var c = { name: name || ('Class ' + (m.classes.length + 1)), color: color };
      m.classes.push(c);
      renderClasses();
      return c;
    }

    function removeClass(i) {
      m.points = m.points.filter(function (p) {
        if (p.cls === i) { if (p.entity) viewer.entities.remove(p.entity); return false; }
        return true;
      });
      m.points.forEach(function (p) { if (p.cls > i) p.cls--; });
      m.classes.splice(i, 1);
      if (m.dropping === i) setDropping(-1);
      else if (m.dropping > i) m.dropping--;
      redrawPoints();
      renderClasses();
    }

    function setDropping(i) {
      m.dropping = (i === m.dropping) ? -1 : i;
      if (m.dropping >= 0 && !m.on) setEnabled(true);
      renderClasses();
      if (m.dropping >= 0) {
        drawBox(viewState());
        setStatus('Click the globe to drop ' + m.classes[m.dropping].name + ' points; Escape or DROP again to stop.');
      } else {
        setStatus('');
      }
    }

    function renderClasses() {
      if (!ui.classes) return;
      ui.classes.replaceChildren();
      var n = counts();
      m.classes.forEach(function (c, i) {
        var row = el('div', 'lcl-class');
        var sw = el('span', 'lcl-swatch');
        sw.style.background = c.color;
        sw.setAttribute('title', 'Colour of ' + c.name);
        var name = el('input', 'lcl-name');
        name.setAttribute('type', 'text');
        name.setAttribute('maxlength', '40');
        name.setAttribute('title', 'Class name');
        name.value = c.name;
        name.addEventListener('change', function (e) {
          var t = e && e.target ? e.target : name;
          c.name = String(t.value || '').trim().slice(0, 40) || ('Class ' + (i + 1));
          redrawPoints();
        });
        var cnt = el('span', 'lcl-count', String(n[i]));
        cnt.setAttribute('title', 'Points dropped for ' + c.name);
        var drop = button('DROP', 'Click the globe to add ' + c.name + ' points', function () { setDropping(i); });
        setPressed(drop, m.dropping === i);
        var del = button('X', 'Remove the class ' + c.name + ' and its points', function () { removeClass(i); });
        row.appendChild(sw);
        row.appendChild(name);
        row.appendChild(cnt);
        row.appendChild(drop);
        row.appendChild(del);
        ui.classes.appendChild(row);
      });
    }

    // -------- the box outline and the map

    function drawBox(b) {
      if (m.boxEntity) { viewer.entities.remove(m.boxEntity); m.boxEntity = null; }
      if (!m.on || !b) return;
      var ring = [b.west, b.south, b.east, b.south, b.east, b.north, b.west, b.north, b.west, b.south];
      var mat = C.PolylineDashMaterialProperty
        ? new C.PolylineDashMaterialProperty({ color: C.Color.fromCssColorString('#ffb000') })
        : C.Color.fromCssColorString('#ffb000');
      m.boxEntity = viewer.entities.add({
        name: 'Classify area',
        polyline: { positions: C.Cartesian3.fromDegreesArray ? C.Cartesian3.fromDegreesArray(ring) : ring,
          width: 2, material: mat, clampToGround: true },
        properties: { type: 'classify area', detail_rows: [
          ['COVERS', boxKm(b) + (b.cropped ? ' at the centre of the view (0.1' + DEG + ' at most)' : ', the whole view')],
          ['SOUTH WEST', fmtLatLon(b.south, b.west)], ['NORTH EAST', fmtLatLon(b.north, b.east)],
          ['MEANING', 'CLASSIFY labels every 10 m cell inside this box; points outside it do not count']] }
      });
      m.box = b;
    }

    function paint(res) {
      var doc = global.document;
      var canvas = doc.createElement('canvas');
      canvas.width = res.cols;
      canvas.height = res.rows;
      var g = canvas.getContext ? canvas.getContext('2d') : null;
      if (!g) return null;
      var img = g.createImageData(res.cols, res.rows);
      var rgb = res.classes.map(function (c) { return hexRgb(c.color); });
      var a = Math.round(MAP_ALPHA * 255);
      var px = img.data;
      for (var i = 0, n = res.rows * res.cols; i < n; i++) {
        var v = res.labels[i];
        var o = i * 4;
        if (v === NODATA || !rgb[v]) { px[o + 3] = 0; continue; }
        px[o] = rgb[v][0]; px[o + 1] = rgb[v][1]; px[o + 2] = rgb[v][2]; px[o + 3] = a;
      }
      g.putImageData(img, 0, 0);
      return canvas;
    }

    function removeMap() {
      if (m.mapEntity) { viewer.entities.remove(m.mapEntity); m.mapEntity = null; }
    }

    function cardAt(lat, lon) {
      var res = m.result;
      var k = classAt(res, lat, lon);
      if (k === null) return null;
      var cls = k >= 0 ? res.classes[k] : null;
      var sc = res.scene || {};
      return {
        name: cls ? cls.name : 'No data',
        type: 'land class (your classifier)',
        rows: [
          ['CLASS', cls ? cls.name : 'no Sentinel-2 data in this scene here'],
          ['POSITION', fmtLatLon(lat, lon)],
          ['SHARE OF BOX', cls ? cls.percent + '% (' + cls.area_km2 + ' km2)' : ''],
          ['SCENE', sc.id], ['DATE', sc.date],
          ['CLOUD', isNum(sc.cloud_cover) ? sc.cloud_cover + '% of the scene' : ''],
          ['MODEL', res.engine + ', trained on ' + res.trainedOn],
          ['RESOLUTION', '10 m cells; 20 m bands (B11, B12) by nearest neighbour'],
          ['SOURCE', res.credit]
        ]
      };
    }

    function drawMap(res) {
      removeMap();
      if (!m.mapShown) return;
      var canvas = paint(res);
      if (!canvas) { setStatus('This browser cannot paint the class map (no canvas).'); return; }
      var ent = viewer.entities.add({
        name: 'Land classes ' + (res.scene ? res.scene.date : ''),
        rectangle: {
          coordinates: C.Rectangle.fromDegrees(res.west, res.south, res.east, res.north),
          material: C.ImageMaterialProperty
            ? new C.ImageMaterialProperty({ image: canvas, transparent: true }) : canvas
        },
        properties: { type: 'land class map' }
      });
      ent.sdaBackground = true; // training points and aircraft over it still answer a click
      ent.sdaPick = function (pos) {
        var p = pickLatLon(pos);
        var card = p ? cardAt(p.lat, p.lon) : null;
        if (card && ctx.showInfoCard) ctx.showInfoCard(card);
      };
      m.mapEntity = ent;
    }

    function renderLegend(res) {
      if (!ui.legend) return;
      ui.legend.replaceChildren();
      ui.scene.textContent = '';
      if (!res) return;
      res.classes.forEach(function (c) {
        var row = el('div', 'lcl-leg');
        var sw = el('span', 'lcl-swatch');
        sw.style.background = c.color;
        row.appendChild(sw);
        row.appendChild(el('span', null, c.name));
        row.appendChild(el('span', 'v', c.percent + '%  ' + c.area_km2 + ' km2'));
        ui.legend.appendChild(row);
      });
      if (res.nodata_percent > 0) {
        var nd = el('div', 'lcl-leg');
        nd.appendChild(el('span', 'lcl-swatch'));
        nd.appendChild(el('span', null, 'No data'));
        nd.appendChild(el('span', 'v', res.nodata_percent + '%'));
        ui.legend.appendChild(nd);
      }
      var sc = res.scene || {};
      ui.scene.textContent = 'Scene ' + sc.id + ', ' + sc.date + ', ' + sc.cloud_cover +
        '% cloud. ' + res.engine + ', ' + res.trainedOn + '. ' + res.credit;
    }

    // -------- classify

    function classify() {
      if (ctx.isStatic) { setStatus(STATIC_TEXT); return Promise.resolve(null); }
      if (m.busy) return Promise.resolve(null);
      var used = [];
      var n = counts();
      m.classes.forEach(function (c, i) { if (n[i] > 0) used.push(i); });
      var box = viewState();
      if (!m.on) setEnabled(true);
      drawBox(box);
      var inside = used.map(function (i) {
        return m.points.filter(function (p) { return p.cls === i && inBox(box, p.lat, p.lon); }).length;
      });
      var rule = ruleSentence(inside);
      if (rule) {
        var all = ruleSentence(used.map(function (i) { return n[i]; }));
        setStatus(all ? rule : rule + ' Points outside the dashed classify box do not count.');
        return Promise.resolve(null);
      }
      var body = {
        south: box.south, west: box.west, north: box.north, east: box.east, year: m.year,
        classes: used.map(function (i) {
          return { name: m.classes[i].name, color: m.classes[i].color,
            points: m.points.filter(function (p) { return p.cls === i; }).map(function (p) { return [p.lat, p.lon]; }) };
        })
      };
      var seq = ++m.seq;
      m.busy = true;
      setPressed(ui.go, true);
      setStatus(WORKING.replace('{year}', String(m.year)));
      return global.fetch((ctx.api || '') + '/api/classify', {
        method: 'POST', headers: { 'Content-Type': 'application/json' }, body: JSON.stringify(body)
      }).then(function (r) {
        return r.json().then(function (j) { return { ok: r.ok, status: r.status, j: j }; },
          function () { return { ok: r.ok, status: r.status, j: null }; });
      }).then(function (a) {
        if (seq !== m.seq || m.destroyed) return null;
        m.busy = false;
        setPressed(ui.go, false);
        var j = a.j || {};
        if (!a.ok) { setStatus(typeof j.detail === 'string' ? j.detail : 'Classify failed (HTTP ' + a.status + ').'); return null; }
        if (j.error) { setStatus(j.error); return null; }
        if (!j.labels_b64 || !j.classes || !j.classes.length || !(j.rows > 0) || !(j.cols > 0)) {
          setStatus('The server\'s answer had no class map; try again.');
          return null;
        }
        j.labels = decodeLabels(j.labels_b64);
        delete j.labels_b64;
        var npts = body.classes.reduce(function (s, c) { return s + c.points.length; }, 0);
        j.trainedOn = npts + ' points in ' + body.classes.length + ' classes';
        m.result = j;
        drawMap(j);
        renderLegend(j);
        setStatus('Classified ' + boxKm(j) + ' at 10 m.' + (j.notes && j.notes.length ? ' ' + j.notes.join(' ') : '') +
          ' Click the map for the class at a spot.');
        if (scene.requestRender) scene.requestRender();
        return j;
      }, function (err) {
        if (seq !== m.seq) return null;
        m.busy = false;
        setPressed(ui.go, false);
        setStatus('Classify did not reach the server (' + ((err && err.message) || 'no answer') + '); try again.');
        return null;
      });
    }

    function loadOptions() {
      if (ctx.isStatic || m.years.length) return Promise.resolve(null);
      return global.fetch((ctx.api || '') + '/api/classify/options').then(function (r) {
        return r.ok ? r.json() : null;
      }).then(function (j) {
        if (!j || !j.years) return null;
        m.years = j.years;
        if (m.year === null) m.year = j.default_year;
        fillYears();
        return j;
      }, function () { return null; });
    }

    function fillYears() {
      if (!ui.year) return;
      ui.year.replaceChildren();
      var years = m.years.length ? m.years : [m.year];
      years.forEach(function (y) {
        var o = el('option', null, String(y));
        o.value = String(y);
        if (y === m.year) o.selected = true;
        ui.year.appendChild(o);
      });
      ui.year.value = String(m.year);
    }

    function setEnabled(on) {
      m.on = wanted.on = !!on;
      setPressed(ui.onBtn, m.on);
      if (!m.on) {
        if (m.dropping >= 0) { m.dropping = -1; renderClasses(); }
        removeMap();
        drawBox(null);
        m.points.forEach(function (p) { if (p.entity) { viewer.entities.remove(p.entity); p.entity = null; } });
        return Promise.resolve(null);
      }
      m.points.forEach(function (p) { if (!p.entity) drawPoint(p); });
      if (m.result) drawMap(m.result);
      if (ctx.isStatic) setStatus(STATIC_TEXT);
      return loadOptions();
    }

    function toggleMap() {
      m.mapShown = !m.mapShown;
      setPressed(ui.mapBtn, m.mapShown);
      if (m.mapShown && m.result && m.on) drawMap(m.result); else removeMap();
    }

    // -------- panel

    function buildPanel() {
      injectStyle();
      var root = el('div', 'panel collapsed');
      var head = el('h3', null, PANEL_TITLE);
      var body = el('div', 'panel-body');
      body.appendChild(el('div', 'lcl-note', 'Teach the map what you see. Name classes, press DROP and ' +
        'click the globe to give each at least 3 example points (2 classes at least), then CLASSIFY: ' +
        'a random forest labels every 10 m cell of the dashed box (0.1' + DEG + ' at most, the centre ' +
        'of the view) from that year\'s clearest Sentinel-2 scene.'));

      var row = el('div', 'lcl-row');
      ui.onBtn = button('SHOW', 'Show the points, the box and the class map', function () { setEnabled(!m.on); });
      ui.year = el('select', 'lcl-select');
      ui.year.setAttribute('title', 'Year of the Sentinel-2 scene');
      ui.year.addEventListener('change', function (e) {
        var t = e && e.target ? e.target : ui.year;
        var y = Number(t.value);
        if (isNum(y)) m.year = y;
      });
      row.appendChild(ui.onBtn);
      row.appendChild(ui.year);
      body.appendChild(row);

      ui.classes = el('div', 'lcl-classes');
      body.appendChild(ui.classes);

      var r2 = el('div', 'lcl-row');
      r2.appendChild(button('+ CLASS', 'Add a class', function () { addClass(); }));
      r2.appendChild(button('UNDO', 'Remove the last point', undo));
      r2.appendChild(button('CLEAR', 'Remove every point', clearPoints));
      body.appendChild(r2);

      var r3 = el('div', 'lcl-row');
      ui.go = button('CLASSIFY', 'Train on your points and label the box', classify);
      ui.mapBtn = button('MAP', 'Show or hide the class map', toggleMap);
      setPressed(ui.mapBtn, true);
      r3.appendChild(ui.go);
      r3.appendChild(ui.mapBtn);
      body.appendChild(r3);

      ui.status = el('div', 'lcl-status', ctx.isStatic ? STATIC_TEXT : '');
      ui.status.setAttribute('role', 'status');
      body.appendChild(ui.status);
      ui.legend = el('div', 'lcl-legend');
      body.appendChild(ui.legend);
      ui.scene = el('div', 'lcl-scene', '');
      body.appendChild(ui.scene);
      body.appendChild(el('div', 'lcl-credit', CREDIT + ' Google AlphaEarth embeddings would need the ' +
        'owner\'s own Earth Engine registration and are off.'));
      root.appendChild(head);
      root.appendChild(body);
      ctx.mount.appendChild(root);
      ui.root = root;
      DEFAULT_CLASSES.forEach(function (n) { addClass(n); });
      if (m.year === null) m.year = new Date().getUTCFullYear() - 1;
      fillYears();
    }

    function destroy() {
      m.destroyed = true;
      removeMap();
      drawBox(null);
      m.points.forEach(function (p) { if (p.entity) viewer.entities.remove(p.entity); });
      cleanup.forEach(function (fn) { try { fn(); } catch (e) { /* gone */ } });
      if (ui.root && ui.root.parentNode) ui.root.parentNode.removeChild(ui.root);
    }

    buildPanel();

    var T = C.ScreenSpaceEventType;
    var handler = C.ScreenSpaceEventHandler && T ? new C.ScreenSpaceEventHandler(scene.canvas) : null;
    if (handler) {
      cleanup.push(function () { try { handler.destroy(); } catch (err) { /* gone */ } });
      handler.setInputAction(function (ev) {
        if (m.dropping < 0) return;
        var p = pickLatLon(ev && ev.position);
        if (!p) { setStatus('That click missed the globe.'); return; }
        addPoint(p.lat, p.lon);
      }, T.LEFT_CLICK);
    }
    var onKey = function (e) { if (e && e.key === 'Escape' && m.dropping >= 0) setDropping(-1); };
    if (global.document && global.document.addEventListener) {
      global.document.addEventListener('keydown', onKey);
      cleanup.push(function () { global.document.removeEventListener('keydown', onKey); });
    }
    if (camera.moveEnd && typeof camera.moveEnd.addEventListener === 'function') {
      cleanup.push(camera.moveEnd.addEventListener(function () {
        if (m.on && m.dropping >= 0) drawBox(viewState());
      }));
    }

    return {
      m: m, ui: ui, setEnabled: setEnabled, classify: classify, addClass: addClass,
      removeClass: removeClass, setDropping: setDropping, addPoint: addPoint, undo: undo,
      clearPoints: clearPoints, cardAt: cardAt, toggleMap: toggleMap, destroy: destroy
    };
  }

  function init(ctx) {
    if (!ctx || !ctx.viewer || !ctx.viewer.scene || !ctx.mount || !global.Cesium) return false;
    if (current) { current.destroy(); current = null; }
    current = createModule(ctx);
    if (wanted.on) current.setEnabled(true);
    return true;
  }

  global.SDALandClassify = {
    init: init,
    setEnabled: function (on) {
      wanted.on = !!on;
      return current ? current.setEnabled(wanted.on) : Promise.resolve(null);
    },
    isActive: function () { return !!(current && current.m.dropping >= 0); },
    classify: function () { return current ? current.classify() : Promise.resolve(null); },
    setDropping: function (i) { if (current) current.setDropping(i); },
    addPoint: function (lat, lon) { return current ? current.addPoint(lat, lon) : null; },
    addClass: function (name) { return current ? current.addClass(name) : null; },
    cardAt: function (lat, lon) { return current ? current.cardAt(lat, lon) : null; },
    state: function () {
      if (!current) return { on: false, classes: [], points: 0, dropping: -1, status: '' };
      var m = current.m;
      return { on: m.on, classes: m.classes.map(function (c) { return c.name; }),
        points: m.points.length, dropping: m.dropping, status: m.status, year: m.year,
        classified: !!m.result };
    },
    ruleSentence: ruleSentence,
    classifyBox: classifyBox,
    classAt: classAt,
    decodeLabels: decodeLabels
  };
})(typeof window !== 'undefined' ? window : this);
