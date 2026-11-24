// Solar site check: Google Earth's paid "building and solar designs", free.
//
// Draw a roof on the globe (or click a 3D building from static/js/buildings3d.js
// to take its outline) and the server asks PVGIS (EU Joint Research Centre,
// keyless) through GET /api/solar for the energy panels on it would make: a
// yearly total, a bar per month, the panel area and the source credit.
//
// Tilt defaults to 30 degrees. The panels face the side of the roof's longest
// edge that looks towards the equator (south in the north, north in the south),
// unless a facing is typed in. The roof on the globe answers a click with its
// own card (type "Solar roof").
//
// Public surface (window.SDASolar):
//   init(ctx) / setEnabled(on) / isActive()        (isActive: a roof is being drawn)
//   startDraw() / finish() / cancel() / clear() / checkRoof(roof) / state()
//   ringAreaM2(ring) / longSideAzimuth(ring) / centroid(ring) / compassName(deg)
//   monthBars(monthly) / solarUrl(base, q) / ringFromEntity(entity, time)
// Rings are [[lon, lat], ...] in degrees.
(function (global) {
  'use strict';

  var R_EARTH = 6371008.8;
  var D2R = Math.PI / 180;
  var R2D = 180 / Math.PI;
  var DEFAULT_TILT = 30;
  var PANEL_TITLE = 'Solar Site Check';
  var ROOF_COLOR = '#ffb000';
  var MONTHS = ['J', 'F', 'M', 'A', 'M', 'J', 'J', 'A', 'S', 'O', 'N', 'D'];
  var MONTH_NAMES = ['January', 'February', 'March', 'April', 'May', 'June', 'July',
    'August', 'September', 'October', 'November', 'December'];
  var CREDIT = 'Solar estimate: PVGIS 5.3, (c) European Union, Joint Research Centre';
  var HINT = 'Press DRAW ROOF, then click the roof corners on the globe; double-click, Enter ' +
    'or FINISH ends the roof. Or click a 3D building (PHOTOREAL 3D, OpenStreetMap buildings) ' +
    'to take its outline. Esc cancels.';
  var OFFLINE = 'The solar estimate needs the live server (PVGIS is asked from there).';
  var FAILED = 'The solar request failed; try again.';

  // ---------------------------------------------------------------- pure helpers

  function closeRing(ring) {
    var out = (ring || []).filter(function (p) {
      return p && isFinite(p[0]) && isFinite(p[1]);
    }).map(function (p) { return [Number(p[0]), Number(p[1])]; });
    if (out.length > 1) {
      var a = out[0], b = out[out.length - 1];
      if (a[0] === b[0] && a[1] === b[1]) out.pop();
    }
    return out;
  }

  function wrapLon(d) {
    if (d > 180) return d - 360;
    if (d < -180) return d + 360;
    return d;
  }

  function centroid(ring) {
    var pts = closeRing(ring);
    if (!pts.length) return null;
    var lon0 = pts[0][0];
    var sx = 0, sy = 0;
    pts.forEach(function (p) { sx += lon0 + wrapLon(p[0] - lon0); sy += p[1]; });
    return { lat: sy / pts.length, lon: wrapLon(sx / pts.length) };
  }

  // Corners in metres east and north of the centroid (fine for one roof).
  function localXY(ring) {
    var pts = closeRing(ring);
    var c = centroid(pts);
    if (!c) return [];
    var k = Math.cos(c.lat * D2R);
    return pts.map(function (p) {
      return [wrapLon(p[0] - c.lon) * D2R * R_EARTH * k, (p[1] - c.lat) * D2R * R_EARTH];
    });
  }

  function ringAreaM2(ring) {
    var xy = localXY(ring);
    if (xy.length < 3) return 0;
    var s = 0;
    for (var i = 0; i < xy.length; i++) {
      var a = xy[i], b = xy[(i + 1) % xy.length];
      s += a[0] * b[1] - b[0] * a[1];
    }
    return Math.abs(s) / 2;
  }

  function angleGap(a, b) {
    var d = Math.abs(((a - b) % 360 + 360) % 360);
    return d > 180 ? 360 - d : d;
  }

  // The compass bearing panels face: perpendicular to the longest edge, on the
  // side nearer the equator. {azimuth, edge_bearing, edge_m} or null.
  function longSideAzimuth(ring) {
    var xy = localXY(ring);
    var c = centroid(ring);
    if (xy.length < 2 || !c) return null;
    var best = null;
    for (var i = 0; i < xy.length; i++) {
      var a = xy[i], b = xy[(i + 1) % xy.length];
      var dx = b[0] - a[0], dy = b[1] - a[1];
      var len = Math.sqrt(dx * dx + dy * dy);
      if (!best || len > best.len + 1e-9) best = { len: len, dx: dx, dy: dy };
    }
    if (!best || best.len <= 0) return null;
    var bearing = ((Math.atan2(best.dx, best.dy) * R2D) % 360 + 360) % 360;
    var toward = c.lat >= 0 ? 180 : 0;
    var left = (bearing + 270) % 360, right = (bearing + 90) % 360;
    var face = angleGap(left, toward) < angleGap(right, toward) - 1e-9 ? left : right;
    return { azimuth: Math.round(face) % 360, edge_bearing: Math.round(bearing) % 180,
      edge_m: Math.round(best.len * 10) / 10 };
  }

  function compassName(deg) {
    var names = ['N', 'NE', 'E', 'SE', 'S', 'SW', 'W', 'NW'];
    var d = ((Number(deg) % 360) + 360) % 360;
    return names[Math.round(d / 45) % 8];
  }

  function monthBars(monthly) {
    var vals = (monthly || []).slice(0, 12).map(function (v) {
      var n = Number(v); return isFinite(n) && n > 0 ? n : 0;
    });
    var top = Math.max.apply(null, [0].concat(vals));
    return vals.map(function (v, i) {
      return { label: MONTHS[i], month: MONTH_NAMES[i], kwh: v,
        frac: top > 0 ? Math.round(v / top * 1000) / 1000 : 0 };
    });
  }

  function fmtInt(v) {
    var n = Math.round(Number(v) || 0);
    return String(n).replace(/\B(?=(\d{3})+(?!\d))/g, ',');
  }

  function fmtKwh(v) { return fmtInt(v) + ' kWh'; }

  function fmtKw(v) { return (Math.round(Number(v) * 10) / 10) + ' kW'; }

  function solarUrl(base, q) {
    var parts = ['lat=' + (Math.round(q.lat * 1e5) / 1e5), 'lon=' + (Math.round(q.lon * 1e5) / 1e5),
      'area_m2=' + (Math.round(q.area_m2 * 10) / 10), 'tilt_deg=' + q.tilt_deg];
    if (q.azimuth_deg != null && isFinite(q.azimuth_deg)) parts.push('azimuth_deg=' + q.azimuth_deg);
    if (q.shading_loss_pct) parts.push('shading_loss_pct=' + q.shading_loss_pct);
    return (base || '') + '/api/solar?' + parts.join('&');
  }

  function propValue(p, time) {
    if (p == null) return p;
    return typeof p.getValue === 'function' ? p.getValue(time) : p;
  }

  // A 3D building entity's footprint, height and name (buildings3d.js draws
  // them with ids 'bld-way/123'); null for anything else.
  function ringFromEntity(entity, time) {
    var C = global.Cesium;
    if (!entity || typeof entity.id !== 'string' || entity.id.indexOf('bld-') !== 0 ||
        !entity.polygon || !C || !C.Cartographic) return null;
    var h = propValue(entity.polygon.hierarchy, time);
    var positions = h && (h.positions || h);
    if (!positions || !positions.length) return null;
    var ring = [];
    for (var i = 0; i < positions.length; i++) {
      var g = C.Cartographic.fromCartesian(positions[i]);
      if (g) ring.push([g.longitude * R2D, g.latitude * R2D]);
    }
    ring = closeRing(ring);
    if (ring.length < 3) return null;
    var height = Number(propValue(entity.polygon.extrudedHeight, time));
    return { ring: ring, height_m: isFinite(height) ? height : null,
      name: String(propValue(entity.name, time) || 'Building') };
  }

  // ---------------------------------------------------------------- module

  var current = null;

  function createModule(ctx) {
    var C = global.Cesium;
    var doc = global.document;
    var viewer = ctx.viewer;
    var scene = viewer.scene;
    var camera = viewer.camera;
    var base = typeof ctx.api === 'string' ? ctx.api : '';
    var m = { drawing: false, points: [], corners: [], cursor: null, roof: null, result: null,
      error: null, status: '', gen: 0, destroyed: false, savedDbl: null };
    var ui = {};
    var cleanup = [];
    var ds = new C.CustomDataSource('sda-solar');
    viewer.dataSources.add(ds);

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

    function render() {
      if (scene && typeof scene.requestRender === 'function') scene.requestRender();
    }

    function now() { return viewer.clock && viewer.clock.currentTime; }

    // -------- panel

    function numberInput(label, value, min, max, placeholder) {
      var line = el('label', 'solar-field');
      line.style.display = 'flex';
      line.style.justifyContent = 'space-between';
      line.style.alignItems = 'center';
      line.style.fontSize = '10px';
      line.style.margin = '3px 0';
      line.appendChild(el('span', null, label));
      var input = el('input');
      input.type = 'number';
      input.min = String(min);
      input.max = String(max);
      input.step = '1';
      if (value != null) input.value = String(value);
      if (placeholder) input.placeholder = placeholder;
      input.style.width = '64px';
      line.appendChild(input);
      return { row: line, input: input };
    }

    function buildPanel() {
      if (!ctx.mount || typeof ctx.mount.appendChild !== 'function') return;
      var root = el('div', 'panel');
      root.appendChild(el('h3', null, PANEL_TITLE));
      var body = el('div', 'panel-body');
      var buttons = el('div', 'mode-buttons');
      buttons.style.gridTemplateColumns = '1fr 1fr';
      ui.draw = el('button', 'mode-btn', 'DRAW ROOF');
      ui.draw.title = 'Click the roof corners on the globe, or click a 3D building';
      ui.draw.addEventListener('click', function () {
        if (m.drawing) finish(); else startDraw();
      });
      ui.clear = el('button', 'mode-btn', 'CLEAR');
      ui.clear.addEventListener('click', function () { clear(); });
      buttons.appendChild(ui.draw);
      buttons.appendChild(ui.clear);
      body.appendChild(buttons);
      var tilt = numberInput('Tilt (degrees)', DEFAULT_TILT, 0, 90);
      var face = numberInput('Facing (compass degrees)', null, 0, 360, 'auto');
      ui.tilt = tilt.input;
      ui.face = face.input;
      ui.tilt.addEventListener('change', function () { if (m.roof) estimate(); });
      ui.face.addEventListener('change', function () { if (m.roof) estimate(); });
      body.appendChild(tilt.row);
      body.appendChild(face.row);
      ui.status = el('div', 'solar-status', HINT);
      ui.status.style.fontSize = '10px';
      ui.status.style.marginTop = '4px';
      m.status = HINT;
      body.appendChild(ui.status);
      ui.card = el('div', 'solar-card');
      ui.card.style.display = 'none';
      body.appendChild(ui.card);
      root.appendChild(body);
      ctx.mount.appendChild(root);
      ui.root = root;
    }

    function readTilt() {
      if (!ui.tilt || ui.tilt.value === '' || ui.tilt.value == null) return DEFAULT_TILT;
      var v = Number(ui.tilt.value);
      return isFinite(v) ? Math.max(0, Math.min(90, Math.round(v))) : DEFAULT_TILT;
    }

    function readFacing() {
      if (!ui.face || ui.face.value === '' || ui.face.value == null) return null;
      var v = Number(ui.face.value);
      return isFinite(v) ? ((Math.round(v) % 360) + 360) % 360 : null;
    }

    function setDrawButton() {
      if (!ui.draw) return;
      ui.draw.textContent = m.drawing ? 'FINISH' : 'DRAW ROOF';
      if (ui.draw.classList) ui.draw.classList.toggle('active', m.drawing);
    }

    // -------- picking

    function pickLatLon(pos) {
      if (!pos) return null;
      var hit = null;
      try {
        if (scene.pickPositionSupported && typeof scene.pickPosition === 'function' &&
            typeof scene.pick === 'function' && C.defined(scene.pick(pos))) {
          hit = scene.pickPosition(pos);
        }
      } catch (err) { hit = null; }
      if (!hit && scene.globe && scene.globe.show !== false &&
          typeof scene.globe.pick === 'function' && typeof camera.getPickRay === 'function') {
        try { hit = scene.globe.pick(camera.getPickRay(pos), scene); } catch (err) { hit = null; }
      }
      if (!hit && typeof camera.pickEllipsoid === 'function') {
        try { hit = camera.pickEllipsoid(pos); } catch (err) { hit = null; }
      }
      if (!hit) return null;
      var g = C.Cartographic.fromCartesian(hit);
      return g ? [g.longitude * R2D, g.latitude * R2D] : null;
    }

    function buildingAt(pos) {
      if (!pos || typeof scene.pick !== 'function') return null;
      var picked = null;
      try { picked = scene.pick(pos); } catch (err) { picked = null; }
      return picked && picked.id ? ringFromEntity(picked.id, now()) : null;
    }

    // -------- drawing

    // The viewer's own double-click tracks an entity; while a roof is being
    // drawn a double-click finishes it instead.
    function suppressDoubleClick(on) {
      var h = viewer.screenSpaceEventHandler;
      var T = C.ScreenSpaceEventType;
      if (!h || !T || typeof h.getInputAction !== 'function') return;
      try {
        if (on && !m.savedDbl) {
          m.savedDbl = { fn: h.getInputAction(T.LEFT_DOUBLE_CLICK) || null };
          if (m.savedDbl.fn) h.removeInputAction(T.LEFT_DOUBLE_CLICK);
        } else if (!on && m.savedDbl) {
          if (m.savedDbl.fn) h.setInputAction(m.savedDbl.fn, T.LEFT_DOUBLE_CLICK);
          m.savedDbl = null;
        }
      } catch (err) { m.savedDbl = null; }
    }

    function flat(points) {
      var out = [];
      points.forEach(function (p) { out.push(p[0], p[1]); });
      return out;
    }

    function sketchPositions() {
      var pts = m.points.slice();
      if (m.cursor) pts.push(m.cursor);
      if (pts.length > 2) pts.push(pts[0]);
      return pts.length > 1 ? C.Cartesian3.fromDegreesArray(flat(pts)) : [];
    }

    function drawSketch() {
      if (m.sketch) return;
      m.sketch = ds.entities.add({
        id: 'solar-sketch',
        name: 'Roof being drawn',
        polyline: {
          positions: new C.CallbackProperty(sketchPositions, false),
          width: 2,
          clampToGround: true,
          material: C.Color.fromCssColorString(ROOF_COLOR)
        },
        properties: { type: 'Solar roof (drawing)',
          detail_rows: [['Next step', 'Click the next corner; double-click to finish']] }
      });
    }

    function dropSketch() {
      if (m.sketch) { ds.entities.remove(m.sketch); m.sketch = null; }
      m.corners.forEach(function (e) { ds.entities.remove(e); });
      m.corners = [];
    }

    function addCorner(p) {
      m.points.push(p);
      var HR = C.HeightReference || {};
      m.corners.push(ds.entities.add({
        name: 'Roof corner ' + m.points.length,
        position: C.Cartesian3.fromDegrees(p[0], p[1], 0),
        point: { pixelSize: 7, color: C.Color.fromCssColorString(ROOF_COLOR),
          heightReference: HR.CLAMP_TO_GROUND },
        properties: { type: 'Solar roof corner',
          detail_rows: [['Latitude', p[1].toFixed(6)], ['Longitude', p[0].toFixed(6)]] }
      }));
      setStatus(m.points.length < 3
        ? 'Corner ' + m.points.length + ' placed; a roof needs at least 3.'
        : m.points.length + ' corners, ' + fmtInt(ringAreaM2(m.points)) +
          ' m2; double-click, Enter or FINISH ends the roof.');
      render();
    }

    function startDraw() {
      if (m.destroyed) return false;
      cancel(true);
      m.drawing = true;
      m.points = [];
      m.cursor = null;
      suppressDoubleClick(true);
      drawSketch();
      setDrawButton();
      setStatus(HINT);
      return true;
    }

    function cancel(quiet) {
      var was = m.drawing;
      m.drawing = false;
      m.points = [];
      m.cursor = null;
      dropSketch();
      suppressDoubleClick(false);
      setDrawButton();
      if (was && !quiet) setStatus('Roof drawing cancelled.');
      render();
    }

    function finish() {
      if (!m.drawing) return Promise.resolve(null);
      if (m.points.length < 3) {
        setStatus('A roof needs at least 3 corners; ' + m.points.length + ' so far.');
        return Promise.resolve(null);
      }
      var ring = m.points.slice();
      cancel(true);
      return setRoof({ ring: ring, height_m: null, name: 'Drawn roof', from: 'drawn' });
    }

    function snap(b) {
      cancel(true);
      return setRoof({ ring: b.ring, height_m: b.height_m, name: b.name,
        from: 'OpenStreetMap building' });
    }

    // -------- the roof and its card

    function facingText(s, auto) {
      return s.tilt_deg + ' deg / ' + Math.round(s.azimuth_deg) + ' deg ' +
        compassName(s.azimuth_deg) + (auto ? ' (long side)' : '');
    }

    function roofRows() {
      var r = m.roof, s = m.result;
      var rows = [['Roof area', fmtInt(r.area_m2) + ' m2'], ['Outline', r.from]];
      if (s) {
        rows.push(['Yearly yield', fmtKwh(s.yearly_kwh)]);
        rows.push(['Peak power', fmtKw(s.peak_power_kw)]);
        rows.push(['Panel area', fmtInt(s.panel_area_m2) + ' m2']);
        rows.push(['Tilt / facing', facingText(s, r.autoFacing)]);
        rows.push(['Source', CREDIT]);
      } else if (m.error) {
        rows.push(['Estimate', m.error]);
      }
      return rows;
    }

    function roofName(r) {
      return r.name === 'Drawn roof' ? 'Solar roof' : 'Solar roof: ' + r.name;
    }

    function drawRoof() {
      if (m.roofEntity) { ds.entities.remove(m.roofEntity); m.roofEntity = null; }
      if (m.roofLine) { ds.entities.remove(m.roofLine); m.roofLine = null; }
      var r = m.roof;
      if (!r) { render(); return; }
      var HR = C.HeightReference || {};
      var polygon = {
        hierarchy: new C.PolygonHierarchy(C.Cartesian3.fromDegreesArray(flat(r.ring))),
        material: C.Color.fromCssColorString(ROOF_COLOR).withAlpha(0.45)
      };
      if (r.height_m != null) {
        // Sits just above the 3D building's roof, which is extruded from the ground.
        polygon.height = r.height_m + 0.3;
        polygon.heightReference = HR.RELATIVE_TO_GROUND;
        polygon.outline = true;
        polygon.outlineColor = C.Color.fromCssColorString(ROOF_COLOR);
      } else {
        polygon.heightReference = HR.CLAMP_TO_GROUND;
      }
      m.roofEntity = ds.entities.add({
        id: 'solar-roof',
        name: roofName(r),
        polygon: polygon,
        properties: { type: 'Solar roof', detail_rows: roofRows() }
      });
      if (r.height_m == null) {
        m.roofLine = ds.entities.add({
          id: 'solar-roof-outline',
          name: roofName(r),
          polyline: { positions: C.Cartesian3.fromDegreesArray(flat(r.ring.concat([r.ring[0]]))),
            width: 3, clampToGround: true, material: C.Color.fromCssColorString(ROOF_COLOR) },
          properties: { type: 'Solar roof', detail_rows: roofRows() }
        });
      }
      render();
    }

    function refreshRows() {
      if (!m.roof) return;
      var rows = roofRows();
      [m.roofEntity, m.roofLine].forEach(function (e) {
        if (!e) return;
        var bag = e.properties;
        if (bag && bag.detail_rows && typeof bag.detail_rows.setValue === 'function') {
          bag.detail_rows.setValue(rows);
        } else if (bag && typeof bag.addProperty === 'function') {
          try { bag.removeProperty('detail_rows'); } catch (err) { /* not there yet */ }
          bag.addProperty('detail_rows', rows);
        } else {
          e.properties = { type: 'Solar roof', detail_rows: rows };
        }
      });
    }

    function row(label, val) {
      var r = el('div', 'solar-row');
      r.style.display = 'flex';
      r.style.justifyContent = 'space-between';
      r.style.fontSize = '10px';
      r.style.gap = '8px';
      r.appendChild(el('span', 'solar-k', label));
      var v = el('span', 'solar-v', val);
      v.style.textAlign = 'right';
      r.appendChild(v);
      return r;
    }

    function small(cls, text) {
      var d = el('div', cls, text);
      d.style.fontSize = '9px';
      d.style.opacity = '0.7';
      return d;
    }

    function chart(monthly) {
      var box = el('div', 'solar-chart');
      box.style.display = 'flex';
      box.style.alignItems = 'flex-end';
      box.style.gap = '2px';
      box.style.height = '64px';
      box.style.margin = '6px 0 2px';
      monthBars(monthly).forEach(function (b) {
        var col = el('div', 'solar-col');
        col.style.flex = '1';
        col.style.display = 'flex';
        col.style.flexDirection = 'column';
        col.style.alignItems = 'center';
        col.style.justifyContent = 'flex-end';
        col.style.height = '100%';
        col.title = b.month + ': ' + fmtKwh(b.kwh);
        var bar = el('div', 'solar-bar');
        bar.style.width = '100%';
        bar.style.height = Math.max(1, Math.round(b.frac * 50)) + 'px';
        bar.style.background = ROOF_COLOR;
        bar.style.opacity = '0.85';
        col.appendChild(bar);
        var lab = el('div', 'solar-month', b.label);
        lab.style.fontSize = '8px';
        lab.style.opacity = '0.7';
        col.appendChild(lab);
        box.appendChild(col);
      });
      return box;
    }

    function showCard() {
      if (!ui.card) return;
      ui.card.replaceChildren();
      var r = m.roof, s = m.result;
      if (!r) { ui.card.style.display = 'none'; return; }
      ui.card.style.display = '';
      ui.card.style.marginTop = '6px';
      ui.card.style.paddingTop = '6px';
      ui.card.style.borderTop = '1px solid rgba(255,176,0,0.35)';
      ui.card.appendChild(el('div', 'solar-name', r.name));
      if (s) {
        var big = el('div', 'solar-yearly', fmtKwh(s.yearly_kwh) + ' a year');
        big.style.fontSize = '16px';
        big.style.fontWeight = 'bold';
        big.style.color = ROOF_COLOR;
        big.style.margin = '2px 0';
        ui.card.appendChild(big);
        ui.card.appendChild(chart(s.monthly_kwh));
        ui.card.appendChild(row('Panel area', fmtInt(s.panel_area_m2) + ' m2 of ' +
          fmtInt(s.area_m2) + ' m2 roof'));
        ui.card.appendChild(row('Peak power', fmtKw(s.peak_power_kw)));
        ui.card.appendChild(row('Tilt / facing', facingText(s, r.autoFacing)));
        ui.card.appendChild(row('Per kW peak', fmtKwh(s.specific_yield_kwh_per_kwp) + ' a year'));
        if (s.radiation_db) {
          ui.card.appendChild(row('Sunlight data', s.radiation_db +
            (s.years ? ', ' + s.years : '')));
        }
        var note = small('solar-note', s.assumptions || '');
        note.style.marginTop = '4px';
        ui.card.appendChild(note);
        ui.card.appendChild(small('solar-credit', s.attribution || CREDIT));
      } else {
        ui.card.appendChild(row('Roof area', fmtInt(r.area_m2) + ' m2'));
        if (m.error) ui.card.appendChild(small('solar-error', m.error));
      }
      if (r.from === 'OpenStreetMap building') {
        ui.card.appendChild(small('solar-credit', 'Roof outline: OpenStreetMap contributors (ODbL)'));
      }
    }

    function setRoof(roof) {
      var ring = closeRing(roof.ring);
      var c = centroid(ring);
      var area = ringAreaM2(ring);
      if (!c || ring.length < 3 || !(area > 0.5)) {
        setStatus('That outline has no area; draw the roof again.');
        return Promise.resolve(null);
      }
      var facing = longSideAzimuth(ring);
      m.roof = { ring: ring, lat: c.lat, lon: c.lon, area_m2: area, height_m: roof.height_m,
        name: roof.name, from: roof.from, longSide: facing ? facing.azimuth : null,
        autoFacing: true };
      m.result = null;
      m.error = null;
      drawRoof();
      showCard();
      return estimate();
    }

    function fail(text) {
      m.result = null;
      m.error = text;
      setStatus(text);
      intel('Solar check: ' + text);
      refreshRows();
      showCard();
      return null;
    }

    function estimate() {
      var r = m.roof;
      if (!r) return Promise.resolve(null);
      var typed = readFacing();
      r.autoFacing = typed == null;
      var q = { lat: r.lat, lon: r.lon, area_m2: r.area_m2, tilt_deg: readTilt(),
        azimuth_deg: typed != null ? typed : r.longSide };
      var gen = ++m.gen;
      if (ctx.isStatic) return Promise.resolve(fail(OFFLINE));
      var fetchFn = global.fetch;
      if (typeof fetchFn !== 'function') return Promise.resolve(fail(FAILED));
      setStatus('Asking PVGIS about ' + fmtInt(r.area_m2) + ' m2 of roof...');
      return fetchFn(solarUrl(base, q)).then(function (resp) {
        return resp.json().catch(function () { return null; }).then(function (body) {
          if (!resp.ok) {
            return { error: body && typeof body.detail === 'string' ? body.detail : FAILED };
          }
          return body;
        });
      }, function () { return { error: FAILED }; }).then(function (body) {
        if (gen !== m.gen || m.destroyed || m.roof !== r) return null;
        if (!body || body.error || !isFinite(Number(body.yearly_kwh))) {
          return fail((body && body.error) || FAILED);
        }
        m.result = body;
        m.error = null;
        setStatus('PVGIS estimate for ' + fmtInt(r.area_m2) + ' m2 at ' +
          r.lat.toFixed(4) + ', ' + r.lon.toFixed(4) + '.');
        intel('Solar roof: ' + fmtKwh(body.yearly_kwh) + ' a year from ' + fmtKw(body.peak_power_kw) +
          ' of panels');
        refreshRows();
        showCard();
        render();
        return body;
      });
    }

    function clear() {
      cancel(true);
      m.gen++;
      m.roof = null;
      m.result = null;
      m.error = null;
      drawRoof();
      showCard();
      setStatus(HINT);
    }

    // -------- events

    var T = C.ScreenSpaceEventType;
    var handler = C.ScreenSpaceEventHandler && T
      ? new C.ScreenSpaceEventHandler(scene.canvas) : null;
    if (handler) {
      cleanup.push(function () { try { handler.destroy(); } catch (err) { /* gone */ } });
      handler.setInputAction(function (ev) {
        if (!m.drawing) return;
        var pos = ev && ev.position;
        if (!m.points.length) {
          var b = buildingAt(pos);
          if (b) { snap(b); return; }
        }
        var p = pickLatLon(pos);
        if (!p) { setStatus('That click missed the globe.'); return; }
        var last = m.points[m.points.length - 1];
        if (last && Math.abs(last[0] - p[0]) < 1e-7 && Math.abs(last[1] - p[1]) < 1e-7) return;
        addCorner(p);
      }, T.LEFT_CLICK);
      handler.setInputAction(function () { if (m.drawing) finish(); }, T.LEFT_DOUBLE_CLICK);
      // Right-click stays with the map's own menus (maptools, whatshere).
      handler.setInputAction(function (mv) {
        if (!m.drawing || !m.points.length) return;
        var p = pickLatLon(mv && mv.endPosition);
        if (p) { m.cursor = p; render(); }
      }, T.MOUSE_MOVE);
    }

    function onKey(ev) {
      if (!m.drawing || !ev) return;
      if (ev.key === 'Escape' || ev.key === 'Esc') cancel();
      else if (ev.key === 'Enter') finish();
      else return;
      if (typeof ev.preventDefault === 'function') ev.preventDefault();
    }
    if (doc && typeof doc.addEventListener === 'function') {
      doc.addEventListener('keydown', onKey);
      cleanup.push(function () { doc.removeEventListener('keydown', onKey); });
    }

    buildPanel();

    function destroy() {
      m.destroyed = true;
      cancel(true);
      cleanup.forEach(function (fn) { try { fn(); } catch (err) { /* gone */ } });
      try { viewer.dataSources.remove(ds); } catch (err) { /* gone */ }
      if (ui.root && ui.root.parentNode) ui.root.parentNode.removeChild(ui.root);
    }

    return {
      m: m, ds: ds, startDraw: startDraw, finish: finish, cancel: cancel, clear: clear,
      setRoof: setRoof, estimate: estimate, destroy: destroy, ui: ui
    };
  }

  function init(ctx) {
    if (!ctx || !ctx.viewer || !ctx.viewer.scene || !global.Cesium) return false;
    if (current) { current.destroy(); current = null; }
    current = createModule(ctx);
    return true;
  }

  global.SDASolar = {
    init: init,
    setEnabled: function (on) {
      if (!current) return false;
      if (on) return current.startDraw();
      current.cancel();
      return false;
    },
    isActive: function () { return !!(current && current.m.drawing); },
    startDraw: function () { return current ? current.startDraw() : false; },
    finish: function () { return current ? current.finish() : Promise.resolve(null); },
    cancel: function () { if (current) current.cancel(); },
    clear: function () { if (current) current.clear(); },
    // A roof given as a ring rather than drawn: {ring, name?, height_m?, from?}.
    // Task P5b's lidar roofs come in here.
    checkRoof: function (roof) {
      if (!current || !roof) return Promise.resolve(null);
      return current.setRoof({ ring: roof.ring,
        height_m: roof.height_m == null ? null : Number(roof.height_m),
        name: roof.name || 'Drawn roof', from: roof.from || 'drawn' });
    },
    state: function () {
      if (!current) return { drawing: false, corners: 0, roof: null, result: null, status: '' };
      var m = current.m;
      return { drawing: m.drawing, corners: m.points.length,
        roof: m.roof ? { lat: m.roof.lat, lon: m.roof.lon, area_m2: m.roof.area_m2,
          name: m.roof.name, from: m.roof.from, longSide: m.roof.longSide } : null,
        result: m.result, error: m.error, status: m.status };
    },
    ringAreaM2: ringAreaM2,
    longSideAzimuth: longSideAzimuth,
    centroid: centroid,
    compassName: compassName,
    monthBars: monthBars,
    solarUrl: solarUrl,
    ringFromEntity: ringFromEntity,
    fmtKwh: fmtKwh,
    DEFAULT_TILT: DEFAULT_TILT,
    CREDIT: CREDIT
  };
})(typeof window !== 'undefined' ? window : this);
