// Every aircraft on the globe, and the extra rows on the aircraft card.
//
//   - The Aircraft layer: every row of /api/flights (adsb.lol, or OpenSky when the server opts in) drawn as
//     one PointPrimitiveCollection. Callsign labels are level-of-detail: only
//     below 2,500 km camera height, and only for the nearest few hundred
//     aircraft, rebuilt when the camera stops and on each poll.
//   - A filter bar: altitude band, type prefix, ADS-B emitter category, data
//     source (ADS-B, MLAT, TIS-B), military. matches(track, filter) is pure.
//   - Clicking an aircraft selects it (the page's info panel, camera tracking)
//     and opens the aviation card (aviation.js), which asks rows(card) here for
//     what Flightradar24 Silver and Gold sell: vertical speed, GPS altitude,
//     IAS, TAS, Mach, OAT, wind, selected altitude, QNH, autopilot modes, and
//     from /api/aircraft/{hex}/details the serial, build year and age, country
//     of registration and a planespotters.net photo with its credit.
//
// The card data model, for the modules that build on it (archive, airport
// board): the aviation card from /api/aviation/aircraft/{hex}, plus
//   card.air      adsb.lol air data in adsb.lol's own units (ft/min, ft, kt,
//                 Mach, deg C, deg, hPa) and nav_modes;
//   card.details  the /api/aircraft/{hex}/details answer (registry facts,
//                 country, photo or photo_note, privacy).
// Private aircraft (PIA, LADD) keep "Identity withheld": details carries the
// country only, and rows(card) shows no registry identity for them.
//
// Frames: geodetic degrees, metres. No text is ever set as HTML; photo and link
// URLs are only used when they are https on planespotters' own hosts.
//
// Page wiring: EXTENSIONS entry { global: 'SDAAircraftCard', mount:
// 'ext-aircraftcard' }; the page's loadFlights() hands each answer to
// setFlights(), the layer toggle calls setVisible(on), detection mode calls
// refreshStyle(). Picks come back through picked.id.sdaPick().

(function (global) {
  'use strict';

  var STYLE_ID = 'sda-aircraftcard-style';
  var FILTER_KEY = 'sda.aircraftFilter';
  var LABEL_MAX_HEIGHT_M = 2500000;
  var LABEL_CAPS = { off: 150, sparse: 300, full: 600 };
  var MAX_OPENED = 8;
  var FT_PER_M = 1 / 0.3048;
  var LEVEL_FPM = 64;
  var COLORS = { air: '#44aaff', ground: '#7f8c9a', mil: '#9be36b', opened: '#ffffff' };
  var PHOTO_HOSTS = ['plnspttrs.net', 'planespotters.net'];
  var LINK_HOSTS = ['planespotters.net'];

  var DEFAULT_FILTER = { alt: 'any', type: '', category: 'any', source: 'any', military: 'any' };

  var ALT_BANDS = [
    ['any', 'Any altitude'], ['ground', 'On the ground'], ['low', 'Below 10,000 ft'],
    ['mid', '10,000 to 30,000 ft'], ['high', 'Above 30,000 ft']
  ];
  var CATEGORIES = [
    ['any', 'Any category'], ['A1', 'A1 light'], ['A2', 'A2 small'], ['A3', 'A3 large'],
    ['A4', 'A4 high vortex (B757)'], ['A5', 'A5 heavy'], ['A6', 'A6 high performance'],
    ['A7', 'A7 rotorcraft'], ['B', 'B gliders, balloons, UAV'], ['C', 'C surface vehicles']
  ];
  var SOURCES = [
    ['any', 'Any source'], ['adsb', 'ADS-B'], ['mlat', 'MLAT'], ['estimated', 'Estimated'], ['tisb', 'TIS-B'],
    ['other', 'Other']
  ];
  var MILITARY = [['any', 'Civil and military'], ['only', 'Military only'], ['none', 'Civil only']];

  var NAV_MODE_NAMES = {
    autopilot: 'AP', vnav: 'VNAV', althold: 'ALT HOLD', approach: 'APPR', lnav: 'LNAV',
    tcas: 'TCAS'
  };

  // ---------------------------------------------------------------------
  // Pure helpers (exported for the Node tests)
  // ---------------------------------------------------------------------

  function isNum(x) { return typeof x === 'number' && isFinite(x); }

  function withCommas(n) {
    return String(Math.round(n || 0)).replace(/\B(?=(\d{3})+(?!\d))/g, ',');
  }

  // Vertical speed: "-1,408 ft/min" plus an arrow (down, up, or level).
  function fmtRate(fpm) {
    if (!isNum(fpm)) return '';
    var arrow = fpm > LEVEL_FPM ? ' \u2191 climbing' : fpm < -LEVEL_FPM ? ' \u2193 descending'
      : ' \u2192 level';
    return withCommas(fpm) + ' ft/min' + arrow;
  }

  function fmtFt(ft) {
    return isNum(ft) ? withCommas(ft) + ' ft (' + withCommas(ft / FT_PER_M) + ' m)' : '';
  }

  function fmtTemp(c) { return isNum(c) ? Math.round(c) + ' \u00b0C' : ''; }

  function fmtWind(wd, ws) {
    if (!isNum(wd) || !isNum(ws)) return '';
    return Math.round(wd) + ' deg / ' + Math.round(ws) + ' kt';
  }

  function fmtAge(years) {
    if (!isNum(years)) return '';
    if (years < 1) return 'under a year old';
    return years === 1 ? '1 year old' : years + ' years old';
  }

  function hostOk(url, hosts) {
    if (typeof url !== 'string' || url.length > 500) return false;
    var m = /^https:\/\/([^\/?#:]+)(?:[\/?#]|$)/i.exec(url);
    if (!m) return false;
    var host = m[1].toLowerCase();
    for (var i = 0; i < hosts.length; i++) {
      var h = hosts[i];
      if (host === h || host.slice(-(h.length + 1)) === '.' + h) return true;
    }
    return false;
  }

  // [label, value] rows the aviation card adds: air data, then registry details.
  function rows(card) {
    var out = [];
    if (!card) return out;
    var a = card.air || {};
    function add(k, v) { if (v !== '' && v !== null && v !== undefined) out.push([k, v]); }
    if (isNum(a.baro_rate)) add('Vertical speed', fmtRate(a.baro_rate));
    else if (isNum(a.geom_rate)) add('Vertical speed', fmtRate(a.geom_rate) + ' (GPS)');
    add('GPS altitude', fmtFt(a.alt_geom));
    if (isNum(a.ias)) add('IAS', Math.round(a.ias) + ' kt');
    if (isNum(a.tas)) add('TAS', Math.round(a.tas) + ' kt');
    if (isNum(a.mach)) add('Mach', a.mach.toFixed(3));
    if (isNum(a.oat)) add('OAT', fmtTemp(a.oat) + (isNum(a.tat) ? ' (TAT ' + fmtTemp(a.tat) + ')' : ''));
    add('Wind', fmtWind(a.wd, a.ws));
    if (isNum(a.nav_altitude_mcp)) add('Selected alt', withCommas(a.nav_altitude_mcp) + ' ft');
    if (isNum(a.nav_qnh)) add('QNH', a.nav_qnh.toFixed(1) + ' hPa');
    if (a.nav_modes && a.nav_modes.length !== undefined) {
      var modes = [];
      for (var i = 0; i < a.nav_modes.length; i++) {
        var n = NAV_MODE_NAMES[a.nav_modes[i]];
        if (n) modes.push(n);
      }
      add('Autopilot', modes.length ? modes.join(', ') : 'none engaged');
    }
    var d = card.details;
    if (!d) return out;
    if (d.error) { add('Registry', d.error); return out; }
    add('Country', d.country ? d.country + ' (address block)' : 'unallocated address block');
    if (d.privacy === 'private' || card.private) return out;
    add('Serial', d.serial || '');
    if (isNum(d.built_year)) {
      add('Built', d.built_year + (isNum(d.age_years) ? ', ' + fmtAge(d.age_years) : ''));
    }
    var model = [d.manufacturer, d.model].filter(function (x) { return x; }).join(' ');
    add('Model', model);
    add('Owner', d.owner || '');
    if (d.note) add('Registry', d.note);
    else if (d.registry_note) add('Registry', d.registry_note);
    else if (d.registry_loaded && !d.found) add('Registry', 'Not in the aircraft registries held here.');
    if (d.photo && hostOk(d.photo.thumb, PHOTO_HOSTS)) {
      add('Photo', (d.photo.photographer || 'unknown photographer') + ' / planespotters.net');
    } else {
      add('Photo', d.photo_note || 'No photo.');
    }
    return out;
  }

  // One /api/flights answer as track objects.
  function unpack(payload) {
    var out = [];
    if (!payload || !payload.fields || !payload.rows) return out;
    var f = payload.fields;
    for (var i = 0; i < payload.rows.length; i++) {
      var r = payload.rows[i];
      var t = {};
      for (var j = 0; j < f.length; j++) t[f[j]] = r[j];
      out.push(t);
    }
    return out;
  }

  function normFilter(filter) {
    var f = {};
    for (var k in DEFAULT_FILTER) {
      if (Object.prototype.hasOwnProperty.call(DEFAULT_FILTER, k)) {
        f[k] = filter && filter[k] !== undefined && filter[k] !== null ? filter[k]
          : DEFAULT_FILTER[k];
      }
    }
    f.type = String(f.type || '').trim().toUpperCase();
    return f;
  }

  // True when a track passes every part of the filter.
  function matches(track, filter) {
    if (!track) return false;
    var f = normFilter(filter);
    var ft = isNum(track.alt_m) ? track.alt_m * FT_PER_M : null;
    if (f.alt === 'ground' && !track.on_ground) return false;
    if (f.alt === 'low' || f.alt === 'mid' || f.alt === 'high') {
      if (track.on_ground || ft === null) return false;
      if (f.alt === 'low' && !(ft < 10000)) return false;
      if (f.alt === 'mid' && !(ft >= 10000 && ft < 30000)) return false;
      if (f.alt === 'high' && !(ft >= 30000)) return false;
    }
    if (f.type && String(track.type || '').toUpperCase().indexOf(f.type) !== 0) return false;
    if (f.category !== 'any') {
      var c = String(track.category || '');
      if (f.category.length === 1 ? c.charAt(0) !== f.category : c !== f.category) return false;
    }
    if (f.source !== 'any' && String(track.source || 'other') !== f.source) return false;
    if (f.military === 'only' && !track.military) return false;
    if (f.military === 'none' && track.military) return false;
    return true;
  }

  // ---------------------------------------------------------------------
  // DOM helpers
  // ---------------------------------------------------------------------

  var STYLE_CSS = [
    '.acf-grid { display: grid; grid-template-columns: 1fr 1fr; gap: 3px; margin-bottom: 4px; }',
    '.acf-grid select, .acf-grid input { font: 9px monospace; background: rgba(0,0,0,0.5);',
    '  color: var(--hud-color, #8ab4f8); border: 1px solid rgba(138,180,248,0.35);',
    '  padding: 2px; min-width: 0; }',
    '.acf-status { font-size: 9px; color: var(--hud-dim, #a5abb3); line-height: 1.4; }',
    '.acf-photo { margin: 4px 0; }',
    '.acf-photo img { width: 100%; max-width: 240px; display: block;',
    '  border: 1px solid rgba(138,180,248,0.3); }',
    '.acf-photo .acf-credit { font-size: 8px; color: var(--hud-dim, #a5abb3); }',
    '.acf-photo a { color: #8fd3ff; }'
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

  // The photo with its credit and a link back, or null.
  function photoNode(card) {
    var d = card && card.details;
    var p = d && d.photo;
    if (!p || d.privacy === 'private' || (card && card.private)) return null;
    if (!hostOk(p.thumb, PHOTO_HOSTS) || !hostOk(p.link, LINK_HOSTS)) return null;
    var box = el('div', 'acf-photo');
    var a = el('a');
    a.setAttribute('href', p.link);
    a.setAttribute('target', '_blank');
    a.setAttribute('rel', 'noopener noreferrer');
    var img = el('img');
    img.setAttribute('src', hostOk(p.url, PHOTO_HOSTS) ? p.url : p.thumb);
    img.setAttribute('alt', 'Aircraft photo by ' + (p.photographer || 'unknown photographer'));
    img.setAttribute('loading', 'lazy');
    img.setAttribute('referrerpolicy', 'no-referrer');
    a.appendChild(img);
    box.appendChild(a);
    box.appendChild(el('div', 'acf-credit', 'Photo \u00a9 ' +
      (p.photographer || 'unknown photographer') + ', planespotters.net'));
    return box;
  }

  function loadFilter() {
    try {
      var raw = global.localStorage && global.localStorage.getItem(FILTER_KEY);
      return normFilter(raw ? JSON.parse(raw) : null);
    } catch (e) { return normFilter(null); }
  }

  function saveFilter(f) {
    try { if (global.localStorage) global.localStorage.setItem(FILTER_KEY, JSON.stringify(f)); }
    catch (e) { /* private mode: keep it for this page only */ }
  }

  // ---------------------------------------------------------------------
  // The layer
  // ---------------------------------------------------------------------

  function createModule(ctx) {
    var C = global.Cesium;
    var viewer = ctx.viewer;
    var api = ctx.api || '';
    var m = {
      pts: null, labels: null, byHex: Object.create(null), visible: true,
      filter: loadFilter(), total: 0, shown: 0, typed: 0, categorised: 0, opened: [],
      stale: false
    };

    // -- filter bar ------------------------------------------------------
    m.root = el('div', 'panel');
    var head = el('h3', null, 'Aircraft filter');
    var body = el('div', 'panel-body');
    var grid = el('div', 'acf-grid');
    function select(key, options, title) {
      var s = el('select');
      s.setAttribute('title', title);
      s.setAttribute('aria-label', title);
      options.forEach(function (o) {
        var opt = el('option', null, o[1]);
        opt.setAttribute('value', o[0]);
        if (m.filter[key] === o[0]) opt.setAttribute('selected', 'selected');
        s.appendChild(opt);
      });
      s.value = m.filter[key];
      s.addEventListener('change', function () { setFilter(key, s.value); });
      grid.appendChild(s);
      return s;
    }
    select('alt', ALT_BANDS, 'Altitude band');
    var typeIn = el('input');
    typeIn.setAttribute('type', 'text');
    typeIn.setAttribute('placeholder', 'Type prefix, e.g. B738, A32');
    typeIn.setAttribute('title', 'ICAO type designator prefix (needs the aircraft registry)');
    typeIn.setAttribute('aria-label', 'Type prefix');
    typeIn.setAttribute('maxlength', '6');
    typeIn.value = m.filter.type;
    typeIn.addEventListener('input', function () { setFilter('type', typeIn.value); });
    grid.appendChild(typeIn);
    select('category', CATEGORIES, 'ADS-B emitter category');
    select('source', SOURCES, 'Position source');
    select('military', MILITARY, 'Military or civil');
    m.statusEl = el('div', 'acf-status', 'Turn on the Aircraft layer to see every aircraft.');
    m.statusEl.setAttribute('role', 'status');
    body.appendChild(grid);
    body.appendChild(m.statusEl);
    m.root.appendChild(head);
    m.root.appendChild(body);

    function setFilter(key, value) {
      m.filter[key] = value;
      m.filter = normFilter(m.filter);
      saveFilter(m.filter);
      restyle();
    }

    function status() {
      if (!m.total) {
        m.statusEl.textContent = m.visible ? 'No aircraft loaded yet.'
          : 'Turn on the Aircraft layer to see every aircraft.';
        return;
      }
      var parts = ['Showing ' + withCommas(m.shown) + ' of ' + withCommas(m.total) +
        ' aircraft (' + (m.source || 'adsb.lol') + (m.stale ? ', last good answer' : '') + ').'];
      if (m.note) parts.push(m.note);
      if (m.filter.type && !m.typed) {
        parts.push('No aircraft has a type yet: the aircraft registry is not imported ' +
          '(python -m sda.aircraftdb import).');
      }
      if (m.filter.category !== 'any') {
        parts.push('Category is known only for the ' + withCommas(m.categorised) +
          ' aircraft that broadcast it.');
      }
      if (m.filter.military !== 'none' && m.filter.military !== 'any') {
        parts.push('Military flags come from the Aviation intel layer (adsb.lol).');
      }
      m.statusEl.textContent = parts.join(' ');
    }

    // -- points ----------------------------------------------------------
    function ensure() {
      if (m.pts) return;
      m.pts = viewer.scene.primitives.add(new C.PointPrimitiveCollection());
      m.labels = viewer.scene.primitives.add(new C.LabelCollection());
      if (global.SDAPhotoRule) global.SDAPhotoRule.own(m.pts);
      if (global.SDAPhotoRule) global.SDAPhotoRule.own(m.labels);
      try { viewer.camera.moveEnd.addEventListener(function () { relabel(); }); }
      catch (e) { /* no camera events: labels follow the polls */ }
    }

    function detection() {
      var level = global.detectionLevel;
      return level === 'full' || level === 'sparse' ? level : 'off';
    }

    function colorFor(t) {
      if (t.military) return COLORS.mil;
      return t.on_ground ? COLORS.ground : COLORS.air;
    }

    function styleOne(rec) {
      var p = rec.point;
      var show = m.visible && matches(rec.t, m.filter);
      p.show = show;
      var det = detection() !== 'off';
      p.pixelSize = (rec.t.on_ground ? 2 : 3) + (det ? 2 : 0);
      p.color = C.Color.fromCssColorString(colorFor(rec.t));
      p.outlineColor = det ? C.Color.WHITE.withAlpha(0.3) : C.Color.TRANSPARENT;
      p.outlineWidth = det ? 2 : 0;
      return show;
    }

    function restyle() {
      var shown = 0;
      for (var hex in m.byHex) if (styleOne(m.byHex[hex])) shown++;
      m.shown = shown;
      relabel();
      status();
    }

    function pickId(hex) {
      return { type: 'aircraft', icao24: hex, sdaPick: function () { select_(hex); } };
    }

    function altOf(t) {
      return isNum(t.alt_m) ? t.alt_m : (t.on_ground ? 0 : 10000);
    }

    function setFlights(data) {
      if (!data || !data.rows) return;
      ensure();
      var tracks = unpack(data);
      var seen = Object.create(null);
      var typed = 0;
      var categorised = 0;
      for (var i = 0; i < tracks.length; i++) {
        var t = tracks[i];
        if (!isNum(t.lat) || !isNum(t.lon) || !t.icao24) continue;
        var hex = String(t.icao24);
        seen[hex] = true;
        if (t.type) typed++;
        if (t.category) categorised++;
        var pos = C.Cartesian3.fromDegrees(t.lon, t.lat, altOf(t));
        var rec = m.byHex[hex];
        if (rec) {
          rec.point.position = pos;
          rec.t = t;
          rec.pos = pos;
        } else {
          rec = { t: t, pos: pos, point: m.pts.add({ position: pos, id: pickId(hex) }) };
          m.byHex[hex] = rec;
        }
      }
      for (var h in m.byHex) {
        if (!seen[h]) {
          m.pts.remove(m.byHex[h].point);
          delete m.byHex[h];
        }
      }
      m.total = Object.keys(m.byHex).length;
      m.typed = typed;
      m.categorised = categorised;
      m.stale = !!data.stale;
      m.source = data.source || (data.authenticated ? 'OpenSky Network' : '');
      m.note = data.note || '';
      updateOpened();
      restyle();
    }

    // -- level-of-detail labels -----------------------------------------
    function relabel() {
      if (!m.labels) return;
      m.labels.removeAll();
      if (!m.visible) return;
      var level = detection();
      var cap = LABEL_CAPS[level];
      var camPos, height;
      try {
        camPos = viewer.camera.positionWC;
        height = C.Cartographic.fromCartesian(camPos).height;
      } catch (e) { return; }
      var maxH = level === 'full' ? LABEL_MAX_HEIGHT_M * 2 : LABEL_MAX_HEIGHT_M;
      if (!isNum(height) || height > maxH) return;
      var near = [];
      var limit = Math.pow(height * 3 + 300000, 2);
      for (var hex in m.byHex) {
        var rec = m.byHex[hex];
        if (!rec.point.show) continue;
        var d2 = C.Cartesian3.distanceSquared(camPos, rec.pos);
        if (d2 < limit) near.push([d2, rec]);
      }
      near.sort(function (a, b) { return a[0] - b[0]; });
      var color = C.Color.fromCssColorString(COLORS.air);
      for (var i = 0; i < near.length && i < cap; i++) {
        var r = near[i][1];
        m.labels.add({
          position: r.pos,
          text: (r.t.callsign || String(r.t.icao24).toUpperCase()) +
            (level === 'full' ? '\n' + r.t.icao24 : ''),
          font: '9px Roboto, Segoe UI, sans-serif',
          fillColor: color,
          outlineColor: C.Color.BLACK, outlineWidth: 1,
          style: C.LabelStyle.FILL_AND_OUTLINE,
          pixelOffset: new C.Cartesian2(8, -5),
          showBackground: level !== 'off',
          backgroundColor: C.Color.BLACK.withAlpha(0.5),
          id: pickId(String(r.t.icao24))
        });
      }
    }

    // -- selection: one entity per opened aircraft ------------------------
    // The page's info panel, camera tracking and aviation.js's dead reckoning
    // all work on entities in window.flightEntities, so an opened aircraft
    // gets one (at most MAX_OPENED), kept at its latest position each poll and
    // removed when it leaves the feed, which lets aviation.js carry it on.
    function fe() {
      if (!global.flightEntities) global.flightEntities = {};
      return global.flightEntities;
    }

    function entityProps(t) {
      return {
        type: 'aircraft', icao24: t.icao24, origin_country: t.country || '',
        velocity: isNum(t.velocity) ? t.velocity : null,
        heading: isNum(t.heading) ? t.heading : null,
        // models.js picks the 3D model from these; without them an opened
        // R44 fell through to the speed guess or the airliner default.
        aircraft_type: t.type ? String(t.type) : '',
        category: t.category != null ? t.category : null,
        alt_m: isNum(t.alt_m) ? t.alt_m : null
      };
    }

    function openEntity(rec) {
      var hex = String(rec.t.icao24);
      var id = 'flight-' + hex;
      var ents = fe();
      var ent = ents[id];
      if (!ent) {
        ent = viewer.entities.add({
          id: id,
          name: (rec.t.callsign || hex.toUpperCase()).trim(),
          position: rec.pos,
          point: { pixelSize: 8, color: C.Color.fromCssColorString(colorFor(rec.t)),
            outlineColor: C.Color.WHITE, outlineWidth: 2 },
          label: {
            text: (rec.t.callsign || hex.toUpperCase()).trim(),
            font: '10px Roboto, Segoe UI, sans-serif',
            fillColor: C.Color.WHITE, outlineColor: C.Color.BLACK, outlineWidth: 2,
            style: C.LabelStyle.FILL_AND_OUTLINE, pixelOffset: new C.Cartesian2(10, -8)
          },
          properties: entityProps(rec.t)
        });
        ent.sdaPick = function () { select_(hex); };
        ents[id] = ent;
        m.opened.push(hex);
        while (m.opened.length > MAX_OPENED) dropOpened(m.opened[0]);
      }
      return ent;
    }

    function dropOpened(hex) {
      var id = 'flight-' + hex;
      var ents = fe();
      if (ents[id]) {
        try { viewer.entities.remove(ents[id]); } catch (e) { /* already gone */ }
        delete ents[id];
      }
      var at = m.opened.indexOf(hex);
      if (at >= 0) m.opened.splice(at, 1);
    }

    function updateOpened() {
      var ents = fe();
      m.opened.slice().forEach(function (hex) {
        var rec = m.byHex[hex];
        var ent = ents['flight-' + hex];
        if (!rec || !ent) { dropOpened(hex); return; }
        ent.position = rec.pos;
        ent.properties = new C.PropertyBag(entityProps(rec.t));
        if (rec.t.callsign) ent.name = rec.t.callsign;
      });
    }

    function select_(hex) {
      var rec = m.byHex[hex];
      if (!rec) return;
      var ent = openEntity(rec);
      if (typeof global.selectEntity === 'function') {
        try { global.selectEntity(ent); } catch (e) { /* the card still opens */ }
      }
      if (global.SDAAviation && typeof global.SDAAviation.openCard === 'function') {
        global.SDAAviation.openCard(hex, { callsign: rec.t.callsign || '', lat: rec.t.lat,
          lon: rec.t.lon });
      }
    }

    function setVisible(on) {
      m.visible = !!on;
      if (m.pts) m.pts.show = m.visible;
      if (!m.visible) {
        m.opened.slice().forEach(dropOpened);
        if (m.pts) m.pts.removeAll();
        m.byHex = Object.create(null);
        m.total = m.shown = 0;
      }
      restyle();
    }

    function details(hex) {
      if (ctx.isStatic || !/^[0-9a-f]{6}$/.test(String(hex || ''))) {
        return Promise.resolve(null);
      }
      return global.fetch(api + '/api/aircraft/' + encodeURIComponent(hex) + '/details')
        .then(function (r) {
          if (!r.ok) throw new Error('HTTP ' + r.status);
          return r.json();
        });
    }

    m.setFlights = setFlights;
    m.setVisible = setVisible;
    m.restyle = restyle;
    m.select = select_;
    m.details = details;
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
      return true;
    } catch (err) {
      return false;
    }
  }

  global.SDAAircraftCard = {
    init: init,
    setFlights: function (data) { if (current) current.setFlights(data); },
    setVisible: function (on) { if (current) current.setVisible(on); },
    refreshStyle: function () { if (current) current.restyle(); },
    select: function (hex) { if (current) current.select(hex); },
    details: function (hex) { return current ? current.details(hex) : Promise.resolve(null); },
    count: function () { return current ? { total: current.total, shown: current.shown } : null; },
    rows: rows,
    matches: matches,
    unpack: unpack,
    photoNode: photoNode,
    fmtRate: fmtRate,
    fmtWind: fmtWind,
    hostOk: hostOk,
    DEFAULT_FILTER: DEFAULT_FILTER
  };
})(typeof window !== 'undefined' ? window : this);
