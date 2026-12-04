// Track playback on the WorldView globe: any past minute the local archive holds,
// for aircraft and ships, plus a "Track (last 24 h)" line on every aircraft and
// ship card.
//
// Data: the server's track archive (sda/trackstore.py, sda/routes/tracks.py),
// opt-in with SDA_TRACK_DIR. It records what this app received while it ran:
// OpenSky states, adsb.lol records (ODbL) and AISStream positions, at most one
// fix a minute per object (one per 5 minutes for a ship under 0.5 kn), plus one
// GPS interference snapshot an hour. Private aircraft (PIA, LADD) are never kept.
//
//   GET /api/tracks/span                       what the archive holds
//   GET /api/tracks/snapshot?kind=&t=&box      every object's last fix at t
//   GET /api/tracks/{kind}/{id}?start=&end=    one object's track
//   GET /api/aviation/gps-interference?at=     the interference hour at t
//
// While playback is on, the live Aircraft and AIS layers are hidden and replaced
// by snapshots; between snapshots each object is carried along its last heading
// at its last speed for at most two minutes. Every point, line and hexagon says
// what it is when clicked (sdaPick, or an Entity with properties.type and
// detail_rows). No text is ever set as HTML. Frames: geodetic degrees, metres.
//
// Page wiring: EXTENSIONS entry { global: 'SDAPlayback', mount: 'ext-playback' };
// aviation.js and maritime.js call SDAPlayback.attachTrack(card, kind, id); when
// exporter.js is loaded that box also gets its Export track row (SDAExport.attach),
// and the panel gets EXPORT HOUR for the archived tracks around the played moment.

(function (global) {
  'use strict';

  var STYLE_ID = 'sda-playback-style';
  var SPEEDS = [1, 10, 60, 600];
  var TICK_MS = 250;
  var DR_MAX_S = 120;
  var TRACK_GAP_S = 1200;
  var KN_TO_M_S = 0.514444;
  var EARTH_R_M = 6371008.8;
  var GROUND = '#8a8f98';
  var SOURCE = 'Local track archive: OpenSky Network, adsb.lol (ODbL 1.0), AISStream';
  var ALT_STOPS = [
    [0, '#ff6a00'], [1500, '#ffd000'], [4500, '#5ee35e'], [9000, '#2ec4ff'], [12000, '#b366ff']
  ];
  var SPEED_STOPS = [[0.5, '#ffd166'], [8, '#5ee35e'], [15, '#2ec4ff'], [25, '#b366ff']];
  var GPS_COLORS = { low: '#5ee35e', medium: '#ffd000', high: '#ff4d4d' };

  // ---------------------------------------------------------------------
  // Pure helpers (exported for the Node tests)
  // ---------------------------------------------------------------------
  function isNum(x) { return typeof x === 'number' && isFinite(x); }

  function nextSpeed(s) {
    var at = SPEEDS.indexOf(s);
    return SPEEDS[(at + 1) % SPEEDS.length];
  }

  // Simulation seconds after realDt seconds at this speed.
  function advance(simT, realDt, speed) { return simT + realDt * speed; }

  // Simulation seconds between snapshot requests: rows are a minute apart, so
  // at 1x a request every 30 s is enough; faster, one per real second.
  function fetchGap(speed) { return Math.max(30, speed); }

  function hex2(n) { var s = Math.round(n).toString(16); return s.length < 2 ? '0' + s : s; }

  function ramp(stops, v) {
    if (v <= stops[0][0]) return stops[0][1];
    for (var i = 1; i < stops.length; i++) {
      if (v <= stops[i][0]) {
        var a = stops[i - 1], b = stops[i];
        var f = (v - a[0]) / (b[0] - a[0]);
        var ca = parseInt(a[1].slice(1), 16), cb = parseInt(b[1].slice(1), 16);
        var r = ((ca >> 16) & 255) + (((cb >> 16) & 255) - ((ca >> 16) & 255)) * f;
        var g = ((ca >> 8) & 255) + (((cb >> 8) & 255) - ((ca >> 8) & 255)) * f;
        var bl = (ca & 255) + ((cb & 255) - (ca & 255)) * f;
        return '#' + hex2(r) + hex2(g) + hex2(bl);
      }
    }
    return stops[stops.length - 1][1];
  }

  // Altitude ramp: orange near the ground, through yellow, green and blue, to
  // purple at 12 km and above; grey on the ground or with no altitude.
  function altColor(altM, ground) {
    if (ground || !isNum(altM)) return GROUND;
    return ramp(ALT_STOPS, Math.max(0, altM));
  }

  function speedColor(kn) {
    if (!isNum(kn) || kn < 0.5) return GROUND;
    return ramp(SPEED_STOPS, kn);
  }

  // Colour of one track fix, in bands (1 km of altitude, 2 kn of speed) so a
  // day's line is a few dozen runs of one colour rather than one per fix.
  function trackColor(by) {
    if (by === 'speed') {
      return function (p) { return speedColor(isNum(p.spd) && p.spd >= 0.5
        ? Math.max(0.5, Math.round(p.spd / 2) * 2) : p.spd); };
    }
    return function (p) { return altColor(isNum(p.alt_m) ? Math.round(p.alt_m / 1000) * 1000
      : p.alt_m, p.ground); };
  }

  // Consecutive fixes in runs of one colour; a gap over 20 minutes starts a new
  // run (no line is drawn across hours nobody recorded).
  function segments(points, colorFn) {
    var out = [];
    var cur = null;
    for (var i = 0; i < points.length; i++) {
      var p = points[i];
      if (!p || !isNum(p.lat) || !isNum(p.lon)) continue;
      var col = colorFn(p);
      var gap = cur && isNum(cur.lastT) && isNum(p.t) && p.t - cur.lastT > TRACK_GAP_S;
      if (!cur || gap || col !== cur.color) {
        var start = cur && !gap ? [cur.points[cur.points.length - 1]] : [];
        cur = { color: col, points: start, lastT: null };
        out.push(cur);
      }
      cur.points.push([p.lon, p.lat, isNum(p.alt_m) && !p.ground ? p.alt_m : 0]);
      cur.lastT = p.t;
    }
    return out.filter(function (s) { return s.points.length >= 2; })
      .map(function (s) { return { color: s.color, points: s.points }; });
  }

  // Where a fix has moved dt seconds later on its heading and speed (capped).
  function deadReckon(row, dt) {
    if (!isNum(row.spd) || !isNum(row.hdg) || row.ground || !(dt > 0)) {
      return [row.lat, row.lon];
    }
    var d = row.spd * KN_TO_M_S * Math.min(dt, DR_MAX_S) / EARTH_R_M;
    var lat1 = row.lat * Math.PI / 180, lon1 = row.lon * Math.PI / 180;
    var brg = row.hdg * Math.PI / 180;
    var lat2 = Math.asin(Math.sin(lat1) * Math.cos(d) + Math.cos(lat1) * Math.sin(d) *
      Math.cos(brg));
    var lon2 = lon1 + Math.atan2(Math.sin(brg) * Math.sin(d) * Math.cos(lat1),
      Math.cos(d) - Math.sin(lat1) * Math.sin(lat2));
    var lon = lon2 * 180 / Math.PI;
    lon = ((lon + 540) % 360) - 180;
    return [lat2 * 180 / Math.PI, lon];
  }

  function pad(n) { return (n < 10 ? '0' : '') + n; }

  function fmtUtc(t) {
    if (!isNum(t)) return '--';
    var d = new Date(t * 1000);
    return d.getUTCFullYear() + '-' + pad(d.getUTCMonth() + 1) + '-' + pad(d.getUTCDate()) +
      ' ' + pad(d.getUTCHours()) + ':' + pad(d.getUTCMinutes()) + ':' + pad(d.getUTCSeconds()) +
      ' UTC';
  }

  // The date picker's value ("YYYY-MM-DDTHH:MM"), read as UTC.
  function parseUtc(value) {
    var m = /^(\d{4})-(\d{2})-(\d{2})T(\d{2}):(\d{2})(?::(\d{2}))?$/.exec(String(value || ''));
    if (!m) return null;
    return Date.UTC(+m[1], +m[2] - 1, +m[3], +m[4], +m[5], +(m[6] || 0)) / 1000;
  }

  function toInput(t) {
    var s = fmtUtc(t);
    return s === '--' ? '' : s.slice(0, 16).replace(' ', 'T');
  }

  function unpack(payload) {
    var f = (payload && payload.fields) || [];
    return ((payload && payload.rows) || []).map(function (r) {
      var o = {};
      for (var i = 0; i < f.length; i++) o[f[i]] = r[i];
      return o;
    });
  }

  function viewBox(rect) {
    if (!rect || !isNum(rect.west) || !isNum(rect.south) || !isNum(rect.east) ||
        !isNum(rect.north)) return { south: -90, west: -180, north: 90, east: 180 };
    var d = 180 / Math.PI;
    var r3 = function (x) { return Math.round(x * 1000) / 1000; };
    // west > east is kept: the server reads it as a box across the antimeridian.
    return { south: r3(Math.max(-90, rect.south * d)), west: r3(rect.west * d),
      north: r3(Math.min(90, rect.north * d)), east: r3(rect.east * d) };
  }

  function fixRows(kind, o) {
    var rows = [['Fix time', fmtUtc(o.t)]];
    if (kind === 'ac') {
      rows.push(['Altitude', o.ground ? 'On the ground'
        : (isNum(o.alt_m) ? Math.round(o.alt_m / 0.3048).toLocaleString('en-US') + ' ft (' +
          Math.round(o.alt_m) + ' m)' : '--')]);
    } else if (o.ground) {
      rows.push(['Status', 'At anchor or moored']);
    }
    rows.push(['Speed', isNum(o.spd) ? o.spd + ' kn' : '--']);
    rows.push(['Heading', isNum(o.hdg) ? Math.round(o.hdg) + ' deg true' : '--']);
    rows.push(['Source', SOURCE]);
    return rows;
  }

  // ---------------------------------------------------------------------
  // DOM
  // ---------------------------------------------------------------------
  var STYLE_CSS = [
    '.pb-row { display: flex; gap: 3px; align-items: center; margin: 3px 0; flex-wrap: wrap; }',
    '.pb-row input, .pb-row select { font: 9px monospace; background: rgba(0,0,0,0.5);',
    '  color: var(--hud-color, #8ab4f8); border: 1px solid rgba(138,180,248,0.35); padding: 2px; }',
    '.pb-row input[type=range] { width: 100%; }',
    '.pb-clock { font: 11px monospace; color: var(--hud-color, #8ab4f8); margin: 3px 0; }',
    '.pb-dim { font-size: 9px; color: var(--hud-dim, #a5abb3); line-height: 1.4; }',
    '.pb-legend { display: flex; height: 6px; margin: 3px 0; }',
    '.pb-legend span { flex: 1; }',
    '.pb-track { margin: 4px 0; }'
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

  function checkbox(label, on) {
    var wrap = el('label', 'pb-dim');
    var box = el('input');
    box.setAttribute('type', 'checkbox');
    box.checked = !!on;
    wrap.appendChild(box);
    wrap.appendChild(global.document.createTextNode(' ' + label));
    return { wrap: wrap, box: box };
  }

  // ---------------------------------------------------------------------
  // The module
  // ---------------------------------------------------------------------
  function createModule(ctx) {
    var C = global.Cesium;
    var viewer = ctx.viewer;
    var api = ctx.api || '';
    var m = {
      on: false, playing: false, speed: 1, simT: null, span: null, enabled: false,
      timer: null, lastFetchT: null, inflight: 0, objs: Object.create(null), pts: null,
      gpsHour: null, gpsDs: null, trackDs: null, restore: null, seq: 0, lastTick: 0
    };

    function getJson(path) {
      return global.fetch(api + path).then(function (r) {
        if (!r.ok) throw new Error('HTTP ' + r.status);
        return r.json();
      });
    }

    // -- panel -------------------------------------------------------------
    m.root = el('div', 'panel collapsed');
    var head = el('h3', null, 'Playback (track archive)');
    var body = el('div', 'panel-body');
    m.statusEl = el('div', 'pb-dim', 'Reading the archive...');
    m.clockEl = el('div', 'pb-clock', '--');
    var row1 = el('div', 'pb-row');
    m.dateIn = el('input');
    m.dateIn.setAttribute('type', 'datetime-local');
    m.dateIn.setAttribute('title', 'Moment to play from, in UTC');
    var goBtn = button('GO', 'Start playback at this moment (UTC)');
    row1.appendChild(m.dateIn);
    row1.appendChild(el('span', 'pb-dim', 'UTC'));
    row1.appendChild(goBtn);
    var row2 = el('div', 'pb-row');
    m.slider = el('input');
    m.slider.setAttribute('type', 'range');
    m.slider.setAttribute('title', 'Scrub through the archived span');
    row2.appendChild(m.slider);
    var row3 = el('div', 'pb-row');
    m.playBtn = button('Play', 'Play or pause');
    m.speedBtn = button('1x', 'Playback speed: 1x, 10x, 60x, 600x');
    m.liveBtn = button('LIVE', 'Leave playback and show the live layers again');
    row3.appendChild(m.playBtn);
    row3.appendChild(m.speedBtn);
    row3.appendChild(m.liveBtn);
    var row4 = el('div', 'pb-row');
    m.acBox = checkbox('Aircraft', true);
    m.shipBox = checkbox('Ships', true);
    m.gpsBox = checkbox('GPS interference hour', false);
    row4.appendChild(m.acBox.wrap);
    row4.appendChild(m.shipBox.wrap);
    row4.appendChild(m.gpsBox.wrap);
    m.countEl = el('div', 'pb-dim', '');
    m.limitEl = el('div', 'pb-dim', '');
    var legend = el('div', 'pb-legend');
    legend.setAttribute('title', 'Altitude: ground, 0, 1,500, 4,500, 9,000, 12,000 m and up');
    [null, 0, 1500, 4500, 9000, 12000].forEach(function (a) {
      var sw = el('span');
      sw.style.background = a === null ? GROUND : altColor(a, false);
      legend.appendChild(sw);
    });
    m.legendNote = el('div', 'pb-dim', 'Colour by altitude: grey on the ground, orange low, ' +
      'purple above 12 km. Ships by speed: grey under 0.5 kn.');
    m.trackEl = el('div', 'pb-dim', '');
    m.sourceEl = el('div', 'pb-dim', SOURCE + '.');
    var row5 = el('div', 'pb-row');
    m.exportBtn = button('EXPORT HOUR', 'Save the archived tracks in view for the hour up to ' +
      'this moment (the ticked kinds) as KML, GeoJSON, CSV or GPX');
    m.exportBtn.disabled = true;
    m.exportEl = el('div', 'pb-dim', '');
    row5.appendChild(m.exportBtn);
    [m.statusEl, m.clockEl, row1, row2, row3, row4, m.countEl, legend, m.legendNote,
      m.trackEl, row5, m.exportEl, m.limitEl, m.sourceEl].forEach(function (n) {
      body.appendChild(n);
    });
    m.root.appendChild(head);
    m.root.appendChild(body);

    function setControls(on) {
      [m.dateIn, goBtn, m.slider, m.playBtn, m.speedBtn, m.liveBtn].forEach(function (n) {
        n.disabled = !on;
      });
      m.exportBtn.disabled = !on || !global.SDAExport;
    }

    m.exportBtn.addEventListener('click', function () {
      if (!global.SDAExport) return null;
      if (m.simT == null) {
        m.exportEl.textContent = 'Start playback first: the hour up to the played moment is saved.';
        return null;
      }
      var end = Math.floor(m.simT);
      var kinds = [];
      if (m.acBox.box.checked) kinds.push('ac');
      if (m.shipBox.box.checked) kinds.push('ship');
      if (!kinds.length) { m.exportEl.textContent = 'Tick Aircraft or Ships first.'; return null; }
      var said = [];
      // One file per kind, one after the other; the note keeps both answers.
      return kinds.reduce(function (p, k) {
        return p.then(function () {
          return global.SDAExport.exportArchive(k, end - 3600, end, null).then(function (r) {
            said.push((k === 'ac' ? 'Aircraft: ' : 'Ships: ') + ((r && r.text) || ''));
            m.exportEl.textContent = said.join(' ');
          });
        });
      }, Promise.resolve());
    });

    function loadSpan() {
      if (ctx.isStatic) {
        m.statusEl.textContent = 'Playback needs the live server and its track archive.';
        setControls(false);
        return Promise.resolve(null);
      }
      return getJson('/api/tracks/span').then(function (s) {
        m.enabled = !!(s && s.enabled);
        if (!m.enabled) {
          m.statusEl.textContent = (s && s.note) || 'The track archive is off.';
          setControls(false);
          return s;
        }
        var lo = null, hi = null;
        ['ac', 'ship'].forEach(function (k) {
          var sp = s.span && s.span[k];
          if (!sp) return;
          if (lo === null || sp[0] < lo) lo = sp[0];
          if (hi === null || sp[1] > hi) hi = sp[1];
        });
        m.span = lo === null ? null : [lo, hi];
        m.limitEl.textContent = s.note || '';
        if (!m.span) {
          m.statusEl.textContent = 'The archive is on but holds nothing yet. Turn on the ' +
            'Aircraft or AIS layer and it records while Vantage runs.';
          setControls(false);
          return s;
        }
        setControls(true);
        m.slider.setAttribute('min', String(m.span[0]));
        m.slider.setAttribute('max', String(m.span[1]));
        m.slider.setAttribute('step', '60');
        if (!m.on) {
          m.slider.value = String(m.span[1]);
          m.dateIn.value = toInput(Math.max(m.span[0], m.span[1] - 3600));
        }
        m.statusEl.textContent = 'Archive holds ' + fmtUtc(m.span[0]) + ' to ' +
          fmtUtc(m.span[1]) + ' (' + (s.bytes / 1048576).toFixed(1) + ' MB of ' +
          Math.round(s.max_bytes / 1048576) + ' MB; aircraft kept ' + s.ac_days + ' d, ships ' +
          s.ship_days + ' d).';
        return s;
      }).catch(function () {
        m.statusEl.textContent = 'The track archive did not answer.';
        setControls(false);
      });
    }

    // -- live layers ---------------------------------------------------------
    function hideLive() {
      var visible = typeof ctx.getVisibleLayers === 'function' ? ctx.getVisibleLayers() : [];
      m.restore = {
        flights: visible.indexOf('flights') >= 0,
        ships: !!(global.SDAMaritime && global.SDAMaritime.isEnabled &&
          global.SDAMaritime.isEnabled())
      };
      if (global.SDAAircraftCard) global.SDAAircraftCard.setVisible(false);
      if (m.restore.ships) global.SDAMaritime.setEnabled(false);
    }

    function restoreLive() {
      var r = m.restore || {};
      if (global.SDAAircraftCard) global.SDAAircraftCard.setVisible(!!r.flights);
      if (r.ships && global.SDAMaritime) global.SDAMaritime.setEnabled(true);
      m.restore = null;
    }

    // -- snapshot points -----------------------------------------------------
    function ensurePoints() {
      if (!m.pts) m.pts = viewer.scene.primitives.add(new C.PointPrimitiveCollection());
    }

    function colorOf(kind, o) {
      return kind === 'ac' ? altColor(o.alt_m, o.ground) : speedColor(o.spd);
    }

    function placeOf(kind, o) {
      var ll = deadReckon(o, m.simT - o.t);
      var h = kind === 'ac' && isNum(o.alt_m) && !o.ground ? o.alt_m : 0;
      return C.Cartesian3.fromDegrees(ll[1], ll[0], h);
    }

    function pickFor(kind, key, id) {
      var pick = {
        type: kind === 'ac' ? 'aircraft' : 'vessel',
        playback: true,
        sdaPick: function () { openFix(kind, key); }
      };
      pick[kind === 'ac' ? 'icao24' : 'mmsi'] = String(id);
      return pick;
    }

    function openFix(kind, key) {
      var rec = m.objs[key];
      if (!rec) return;
      var o = rec.o;
      ctx.showInfoCard({
        name: kind === 'ac' ? String(o.id).toUpperCase() : 'MMSI ' + o.id,
        type: kind === 'ac' ? 'aircraft (archived fix)' : 'vessel (archived fix)',
        rows: fixRows(kind, o)
      });
      drawTrack(kind, String(o.id), m.simT - 86400, m.simT, m.trackEl);
    }

    function applySnapshot(kind, payload) {
      var seen = Object.create(null);
      unpack(payload).forEach(function (o) {
        if (!isNum(o.lat) || !isNum(o.lon) || o.id == null) return;
        var key = kind + ':' + o.id;
        seen[key] = true;
        var rec = m.objs[key];
        if (rec) {
          rec.o = o;
        } else {
          rec = { kind: kind, o: o, point: m.pts.add({ position: placeOf(kind, o),
            id: pickFor(kind, key, o.id), pixelSize: kind === 'ac' ? 5 : 6 }) };
          m.objs[key] = rec;
        }
        rec.point.color = C.Color.fromCssColorString(colorOf(kind, o));
      });
      for (var k in m.objs) {
        if (m.objs[k].kind === kind && !seen[k]) {
          m.pts.remove(m.objs[k].point);
          delete m.objs[k];
        }
      }
    }

    function dropKind(kind) {
      for (var k in m.objs) {
        if (m.objs[k].kind === kind) { if (m.pts) m.pts.remove(m.objs[k].point); delete m.objs[k]; }
      }
    }

    function counts() {
      var n = { ac: 0, ship: 0 };
      for (var k in m.objs) n[m.objs[k].kind]++;
      m.countEl.textContent = n.ac + ' aircraft and ' + n.ship + ' ships at this moment' +
        ' (their last fix within two minutes).';
    }

    function viewRect() {
      var rect = null;
      try { rect = viewer.camera.computeViewRectangle(viewer.scene.globe.ellipsoid); }
      catch (e) { rect = null; }
      return viewBox(rect);
    }

    function fetchSnapshot() {
      var t = Math.floor(m.simT);
      m.lastFetchT = m.simT;
      var b = viewRect();
      var seq = m.seq;
      var kinds = [];
      if (m.acBox.box.checked) kinds.push('ac'); else dropKind('ac');
      if (m.shipBox.box.checked) kinds.push('ship'); else dropKind('ship');
      var jobs = kinds.map(function (kind) {
        m.inflight++;
        return getJson('/api/tracks/snapshot?kind=' + kind + '&t=' + t + '&south=' + b.south +
          '&west=' + b.west + '&north=' + b.north + '&east=' + b.east)
          .then(function (d) { if (seq === m.seq && m.on) applySnapshot(kind, d); })
          .catch(function () {
            if (seq === m.seq) m.countEl.textContent = 'A snapshot did not load.';
          })
          .then(function () { m.inflight--; });
      });
      if (m.gpsBox.box.checked) jobs.push(loadGps(t));
      else clearGps();
      return Promise.all(jobs).then(function () { if (m.on) counts(); });
    }

    function reposition() {
      for (var k in m.objs) {
        var rec = m.objs[k];
        rec.point.position = placeOf(rec.kind, rec.o);
      }
    }

    // -- GPS interference hour ----------------------------------------------
    function clearGps() {
      if (m.gpsDs) m.gpsDs.entities.removeAll();
      m.gpsHour = null;
    }

    function loadGps(t) {
      var hour = Math.floor(t / 3600);
      if (hour === m.gpsHour) return Promise.resolve();
      m.gpsHour = hour;
      if (!m.gpsDs) {
        m.gpsDs = new C.CustomDataSource('sda-playback-gps');
        viewer.dataSources.add(m.gpsDs);
      }
      return getJson('/api/aviation/gps-interference?at=' + t).then(function (d) {
        m.gpsDs.entities.removeAll();
        var hexes = (d && d.hexes) || [];
        hexes.forEach(function (h) {
          if (!h || !h.boundary || h.boundary.length < 3) return;
          var ring = h.boundary.map(function (c) { return C.Cartesian3.fromDegrees(c[0], c[1], 0); });
          var col = GPS_COLORS[h.level] || GPS_COLORS.low;
          m.gpsDs.entities.add({
            name: 'GPS interference (archived hour)',
            polygon: { hierarchy: ring, material: C.Color.fromCssColorString(col).withAlpha(0.3),
              outline: true, outlineColor: C.Color.fromCssColorString(col) },
            properties: {
              type: 'gps-interference',
              detail_rows: [['Hour', fmtUtc(d.hour_start) + ' + 1 h'],
                ['Degraded', (h.pct != null ? h.pct + '%' : '--') + ' (' + h.level + ')'],
                ['Aircraft', String(h.aircraft != null ? h.aircraft : '--')],
                ['Recorded', fmtUtc(d.recorded_at)],
                ['Method', 'Inferred from aircraft NIC and NACp, not measured'],
                ['Source', 'adsb.lol (ODbL 1.0), local archive']]
            }
          });
        });
        if (!hexes.length && d && d.error) m.trackEl.textContent = d.error;
      }).catch(function () { m.trackEl.textContent = 'The interference hour did not load.'; });
    }

    // -- the clock -------------------------------------------------------------
    function showClock() {
      m.clockEl.textContent = fmtUtc(m.simT) + (m.playing ? '  > ' + m.speed + 'x' : '  paused');
      m.slider.value = String(Math.floor(m.simT));
    }

    function tick() {
      var now = Date.now();
      var dt = m.lastTick ? (now - m.lastTick) / 1000 : TICK_MS / 1000;
      m.lastTick = now;
      if (!m.on) return;
      if (m.playing) {
        m.simT = advance(m.simT, dt, m.speed);
        if (m.span && m.simT >= m.span[1]) {
          m.simT = m.span[1];
          m.playing = false;
          m.playBtn.textContent = 'Play';
          m.countEl.textContent = 'End of the archive.';
        }
      }
      showClock();
      if (!m.inflight && (m.lastFetchT === null ||
          Math.abs(m.simT - m.lastFetchT) >= fetchGap(m.speed))) {
        fetchSnapshot();
      }
      reposition();
    }

    // Panning while paused asks again for the new view, not only when the clock moves.
    function watchCamera() {
      var cam = viewer.camera;
      if (m.camHooked || !cam || !cam.moveEnd ||
          typeof cam.moveEnd.addEventListener !== 'function') return;
      m.camHooked = true;
      cam.moveEnd.addEventListener(function () { if (m.on) m.lastFetchT = null; });
    }

    function start(t) {
      if (!m.enabled || !isNum(t)) return false;
      if (m.span) t = Math.max(m.span[0], Math.min(m.span[1], t));
      if (!m.on) {
        m.on = true;
        hideLive();
        ensurePoints();
        m.pts.show = true;
        m.timer = global.setInterval(tick, TICK_MS);
        watchCamera();
      }
      m.seq++;
      m.simT = t;
      m.dateIn.value = toInput(t);
      m.lastFetchT = null;
      m.lastTick = 0;
      showClock();
      fetchSnapshot();
      return true;
    }

    function stop() {
      if (!m.on) return;
      m.on = false;
      m.playing = false;
      m.seq++;
      if (m.timer) global.clearInterval(m.timer);
      m.timer = null;
      if (m.pts) m.pts.removeAll();
      m.objs = Object.create(null);
      clearGps();
      restoreLive();
      m.playBtn.textContent = 'Play';
      m.clockEl.textContent = 'Live.';
      m.countEl.textContent = '';
    }

    goBtn.addEventListener('click', function () {
      var t = parseUtc(m.dateIn.value);
      if (t === null) { m.countEl.textContent = 'Pick a date and time first.'; return; }
      start(t);
    });
    m.slider.addEventListener('change', function () { start(Number(m.slider.value)); });
    m.playBtn.addEventListener('click', function () {
      if (!m.on && !start(Number(m.slider.value))) return;
      m.playing = !m.playing;
      m.lastTick = 0;
      m.playBtn.textContent = m.playing ? 'Pause' : 'Play';
      showClock();
    });
    m.speedBtn.addEventListener('click', function () {
      m.speed = nextSpeed(m.speed);
      m.speedBtn.textContent = m.speed + 'x';
      if (m.on) showClock();
    });
    m.liveBtn.addEventListener('click', stop);
    [m.acBox.box, m.shipBox.box, m.gpsBox.box].forEach(function (b) {
      b.addEventListener('change', function () { if (m.on) { m.gpsHour = null; fetchSnapshot(); } });
    });

    // -- one object's track ----------------------------------------------------
    function ensureTrackDs() {
      if (!m.trackDs) {
        m.trackDs = new C.CustomDataSource('sda-playback-track');
        viewer.dataSources.add(m.trackDs);
      }
      return m.trackDs;
    }

    function drawTrack(kind, id, start, end, noteEl, mode) {
      var ds = ensureTrackDs();
      var by = mode || (kind === 'ac' ? 'altitude' : 'speed');
      if (noteEl) noteEl.textContent = 'Loading the track...';
      var path = '/api/tracks/' + kind + '/' + encodeURIComponent(id) + '?start=' +
        Math.floor(start) + '&end=' + Math.ceil(end);
      return getJson(path).then(function (d) {
        ds.entities.removeAll();
        var pts = (d && d.points) || [];
        var segs = segments(pts, trackColor(by));
        var name = kind === 'ac' ? String(id).toUpperCase() : 'MMSI ' + id;
        segs.forEach(function (s) {
          ds.entities.add({
            name: 'Track of ' + name,
            polyline: {
              positions: s.points.map(function (p) {
                return C.Cartesian3.fromDegrees(p[0], p[1], p[2]);
              }),
              width: 3, material: C.Color.fromCssColorString(s.color)
            },
            properties: {
              type: 'track',
              detail_rows: [['Object', name], ['Fixes', String(pts.length)],
                ['From', fmtUtc(pts.length ? pts[0].t : null)],
                ['To', fmtUtc(pts.length ? pts[pts.length - 1].t : null)],
                ['Colour', 'by ' + by], ['Source', (d && d.source) || SOURCE]]
            }
          });
        });
        if (noteEl) {
          noteEl.textContent = pts.length
            ? pts.length + ' fixes, ' + fmtUtc(pts[0].t) + ' to ' + fmtUtc(pts[pts.length - 1].t) +
              ', coloured by ' + by + '. ' + ((d && d.source) || '')
            : ((d && d.note) || 'No fixes in that time.');
        }
        if (viewer.scene && viewer.scene.requestRender) viewer.scene.requestRender();
        return { count: pts.length, segments: segs.length, note: d && d.note };
      }).catch(function () {
        if (noteEl) noteEl.textContent = 'The track did not load.';
        return null;
      });
    }

    function attachTrack(target, kind, id) {
      if (!target || typeof target.appendChild !== 'function' || !id) return null;
      if (kind !== 'ac' && kind !== 'ship') return null;
      if (ctx.isStatic) return null;
      var box = el('div', 'pb-track');
      var row = el('div', 'pb-row');
      var btn = button('TRACK (LAST 24 H)', 'Draw where this ' +
        (kind === 'ac' ? 'aircraft' : 'ship') + ' went in the last 24 hours');
      var sel = el('select');
      sel.setAttribute('title', 'Colour the line by');
      (kind === 'ac' ? ['altitude', 'speed'] : ['speed']).forEach(function (v) {
        var o = el('option', null, 'by ' + v);
        o.value = v;
        sel.appendChild(o);
      });
      var note = el('div', 'pb-dim', '');
      row.appendChild(btn);
      row.appendChild(sel);
      box.appendChild(row);
      box.appendChild(note);
      btn.addEventListener('click', function () {
        var now = Date.now() / 1000;
        drawTrack(kind, String(id), now - 86400, now, note, sel.value);
      });
      if (global.SDAExport) global.SDAExport.attach(box, kind, String(id));
      target.appendChild(box);
      return box;
    }

    m.loadSpan = loadSpan;
    m.start = start;
    m.stop = stop;
    m.tick = tick;
    m.drawTrack = drawTrack;
    m.attachTrack = attachTrack;
    m.fetchSnapshot = fetchSnapshot;
    return m;
  }

  var current = null;

  function init(ctx) {
    try {
      if (!ctx || !ctx.mount || typeof ctx.mount.appendChild !== 'function') return false;
      if (!ctx.viewer || !global.Cesium) return false;
      injectStyle();
      current = createModule(ctx);
      ctx.mount.appendChild(current.root);
      current.loadSpan();
      return true;
    } catch (err) {
      return false;
    }
  }

  global.SDAPlayback = {
    init: init,
    start: function (t) { return current ? current.start(t) : false; },
    stop: function () { if (current) current.stop(); },
    refresh: function () { return current ? current.loadSpan() : null; },
    attachTrack: function (target, kind, id) {
      return current ? current.attachTrack(target, kind, id) : null;
    },
    drawTrack: function (kind, id, start, end) {
      return current ? current.drawTrack(kind, id, start, end, null) : Promise.resolve(null);
    },
    state: function () {
      return current ? { on: current.on, playing: current.playing, speed: current.speed,
        simT: current.simT, objects: Object.keys(current.objs).length } : null;
    },
    SPEEDS: SPEEDS,
    nextSpeed: nextSpeed,
    advance: advance,
    fetchGap: fetchGap,
    altColor: altColor,
    speedColor: speedColor,
    trackColor: trackColor,
    segments: segments,
    deadReckon: deadReckon,
    fmtUtc: fmtUtc,
    parseUtc: parseUtc,
    unpack: unpack,
    viewBox: viewBox,
    fixRows: fixRows
  };
})(typeof window !== 'undefined' ? window : this);
