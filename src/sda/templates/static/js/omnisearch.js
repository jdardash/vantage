// Universal search for the WorldView globe: one box for coordinates, places,
// satellites (name or NORAD id), aircraft (callsign, registration or ICAO
// hex), public cameras and named summits. Picking a result flies the globe
// there and opens what belongs to it (the satellite is selected, the camera
// viewer opens, the summit card opens).
//
// Where the answers come from:
//   GET /api/search            cameras, peaks, places, cached aircraft and the
//                              server's TLE catalog (routes/search.py)
//   SDASatSearch.rank          the satellites the globe is drawing right now,
//                              with their live positions (satsearch.js)
//   SDAMapTools.parseCoordinate decimal, DMS, UTM, MGRS, plus codes, map URLs
//   viewer.entities            aircraft on the globe (properties.type 'aircraft')
//   SDADataLayers.ranked       the data layer catalog (datalayers.js); picking a
//                              LAYER hit switches that layer on
//
// While typing, the server is asked without places (places=0): the place
// geocoder is Nominatim behind /api/geocode, whose usage policy rules out
// search-as-you-type. Enter runs the full search (places=1, and one live
// adsb.lol lookup for an aircraft id, live=1); Enter again, or Enter on an
// exact hit, flies to the highlighted row. Without the server (the static
// demo) the local sources still answer and Enter hands places to map tools.
//
// The page's "/" box (#search-box) is adopted: its input is swapped for a copy
// (same id, same styling) so the page's own per-keystroke geocoder listener
// goes away and this one answers in its place. The mount gets a compact panel
// with the same search for touch screens and anyone who prefers the sidebar.
//
// Page wiring: list it in EXTENSIONS after satsearch, maptools, cameras,
// peaks and summit, with a mount div. The page's "/" key keeps calling
// openSearch(), which now focuses this box.

(function (global) {
  'use strict';

  var STYLE_ID = 'sda-omnisearch-style';
  var DEFAULT_LIMIT = 12;
  var TYPE_DELAY_MS = 180;
  var SUGGEST_DELAY_MS = 250; // further pause before place names are looked up
  var CACHE_TTL_MS = 60000;
  var CACHE_MAX = 60;
  var KINDS = ['coordinate', 'satellite', 'aircraft', 'camera', 'peak', 'place', 'layer'];
  var LABELS = {
    coordinate: 'COORD', satellite: 'SAT', aircraft: 'AIRCRAFT', camera: 'CAMERA',
    peak: 'PEAK', place: 'PLACE', layer: 'LAYER'
  };
  var TIER = { EXACT: 0, PREFIX: 1, WORD: 2, SUBSTRING: 3, OTHER: 4 };
  var BY_ID = ['satellite', 'aircraft', 'coordinate'];
  // Prominence (m) from which a summit leads a place of the same name; search.py PEAK_LEAD_PROMINENCE_M.
  var PEAK_LEAD_PROMINENCE_M = 1500;
  var SAME_PLACE_KM = 50;
  var SUMMIT_WORDS = {};
  ['mount', 'mt', 'mont', 'monte', 'peak', 'pic', 'pico', 'piz', 'cerro', 'nevado', 'volcan', 'gunung', 'gora',
    'jebel', 'djebel', 'jabal'].forEach(function (w) { SUMMIT_WORDS[w] = true; });
  // What people type for the best-known objects, as SATELLITE_ALIASES in routes/search.py.
  var SAT_ALIASES = { 'iss': 25544, 'international space station': 25544, 'hubble': 20580, 'hst': 20580,
    'hubble space telescope': 20580, 'tiangong': 48274, 'css': 48274, 'chinese space station': 48274 };
  var ALPHA5 = /^[A-HJ-NP-Z]\d{4}$/;
  var HEX = /^[0-9a-f]{6}$/;
  var CALLSIGN = /^[A-Z]{2,3}\d[0-9A-Z]{0,4}$/;
  var REGISTRATION = /^(?:[A-Z0-9]{1,2}-[A-Z0-9]{2,5}|N\d[0-9A-Z]{0,4})$/;

  // ---------------------------------------------------------------------
  // Pure helpers (exported for the Node tests); the match rules mirror
  // routes/search.py so the server and the page rank alike.
  // ---------------------------------------------------------------------

  function isNum(x) { return typeof x === 'number' && isFinite(x); }

  // Lower case, accents dropped, every run of punctuation one space.
  function fold(text) {
    if (typeof text !== 'string') return '';
    var s = text;
    try { s = s.normalize('NFKD').replace(/[\u0300-\u036f]/g, ''); } catch (e) { /* old engine */ }
    return s.toLowerCase().replace(/[^0-9a-z\u00c0-\uffff]+/g, ' ').trim();
  }

  function nameTier(name, q) {
    if (!name || !q) return -1;
    if (name === q) return TIER.EXACT;
    if (name.indexOf(q) === 0) return TIER.PREFIX;
    if (name.indexOf(' ' + q) >= 0) return TIER.WORD;
    if (name.indexOf(q) >= 0) return TIER.SUBSTRING;
    return -1;
  }

  function canonicalId(text) {
    return String(text == null ? '' : text).replace(/[^A-Za-z0-9]/g, '').toUpperCase();
  }

  function queryShape(raw) {
    var text = String(raw == null ? '' : raw).trim();
    var upper = text.toUpperCase();
    return {
      digits: /^\d+$/.test(text),
      alpha5: ALPHA5.test(upper),
      hex: HEX.test(text.toLowerCase()) && /\d/.test(text),
      callsign: CALLSIGN.test(upper.replace(/ /g, '')),
      registration: REGISTRATION.test(upper)
    };
  }

  // "iss" and "hubble" are satellites before they are anything else here, and a query
  // that says mount, pico or cerro is asking for a summit: kind_order in routes/search.py.
  function kindOrder(raw) {
    var words = fold(String(raw == null ? '' : raw)).split(' ');
    if (SAT_ALIASES[words.join(' ')]) return ['coordinate', 'satellite', 'place', 'peak', 'camera', 'aircraft'];
    if (words.length > 1 && (SUMMIT_WORDS[words[0]] || SUMMIT_WORDS[words[words.length - 1]])) {
      return ['coordinate', 'peak', 'place', 'camera', 'satellite', 'aircraft'];
    }
    var s = queryShape(raw);
    if (s.digits || s.alpha5) return ['coordinate', 'satellite', 'aircraft', 'camera', 'peak', 'place'];
    if (s.callsign || s.registration || s.hex) {
      return ['coordinate', 'aircraft', 'satellite', 'camera', 'peak', 'place'];
    }
    return ['coordinate', 'place', 'peak', 'camera', 'satellite', 'aircraft'];
  }

  // Hex exact, then callsign or registration exact, prefix, substring: the
  // order of rankContactMatch in gods-eye-view src/data/contactMatch.js (MIT),
  // as routes/search.py has it.
  function aircraftTier(rec, raw) {
    var q = canonicalId(raw);
    if (!q) return -1;
    var hex = String(rec.icao24 || '').trim().toLowerCase();
    if (hex && hex === String(raw).trim().toLowerCase()) return TIER.EXACT;
    var call = canonicalId(rec.callsign);
    var reg = canonicalId(rec.registration);
    var tests = [
      [TIER.EXACT, function (v) { return v === q; }],
      [TIER.PREFIX, function (v) { return v.indexOf(q) === 0; }],
      [TIER.SUBSTRING, function (v) { return q.length >= 3 && v.indexOf(q) >= 0; }]
    ];
    for (var i = 0; i < tests.length; i++) {
      if ((call && tests[i][1](call)) || (reg && tests[i][1](reg))) return tests[i][0];
    }
    return -1;
  }

  // One list: best tier first, then kind order for this query; every kind
  // with hits keeps a share of the limit, the way the server merges.
  function mergeResults(rows, raw, limit) {
    var order = kindOrder(raw);
    var max = isNum(limit) && limit > 0 ? Math.floor(limit) : DEFAULT_LIMIT;
    var pool = rows.map(function (r, i) {
      var k = order.indexOf(r.kind);
      return { tier: isNum(r.tier) ? r.tier : TIER.OTHER, kind: k < 0 ? order.length : k, i: i, r: r };
    });
    function cmp(a, b) { return (a.tier - b.tier) || (a.kind - b.kind) || (a.i - b.i); }
    pool.sort(cmp);
    var live = {};
    pool.forEach(function (p) { live[p.r.kind] = true; });
    var share = Math.max(2, Math.floor(max / Math.max(1, Object.keys(live).length)));
    var picked = [];
    var rest = [];
    var taken = {};
    pool.forEach(function (p) {
      var n = taken[p.r.kind] || 0;
      if (n < share && picked.length < max) { picked.push(p); taken[p.r.kind] = n + 1; } else rest.push(p);
    });
    for (var j = 0; j < rest.length && picked.length < max; j++) picked.push(rest[j]);
    picked.sort(cmp);
    return picked.map(function (p) { return p.r; });
  }

  function searchUrl(api, q, opts) {
    var o = opts || {};
    return (api || '') + '/api/search?q=' + encodeURIComponent(q) +
      '&limit=' + (isNum(o.limit) ? o.limit : DEFAULT_LIMIT) +
      '&places=' + (o.full ? 1 : 0) + '&live=' + (o.full ? 1 : 0);
  }

  function enough(q) {
    var t = String(q || '').trim();
    return /^\d+$/.test(t) ? t.length >= 1 : fold(t).length >= 2;
  }

  function standoffKm(altKm) { return Math.max(1200, Math.min(altKm * 0.6, 25000)); }

  // -- how far away to stop --------------------------------------------

  var DEG_KM = 111.2;
  var SETTLEMENT = ['town', 'village', 'hamlet', 'suburb', 'neighbourhood', 'quarter', 'borough',
    'valley', 'isolated_dwelling', 'city_block', 'locality'];
  var SPOT = ['house', 'building', 'residential', 'apartments', 'street', 'road', 'attraction', 'hotel',
    'restaurant', 'museum', 'monument', 'stadium', 'station', 'school', 'university'];

  function clampTo(v, lo, hi) { return Math.max(lo, Math.min(hi, v)); }

  function distanceKm(a, b) {
    var r = Math.PI / 180;
    var h = Math.pow(Math.sin((b.lat - a.lat) * r / 2), 2) + Math.cos(a.lat * r) * Math.cos(b.lat * r) *
      Math.pow(Math.sin((b.lon - a.lon) * r / 2), 2);
    return 2 * 6371 * Math.asin(Math.min(1, Math.sqrt(h)));
  }

  // Diagonal of [west, south, east, north] degrees in km, or null.
  function bboxKm(box) {
    if (!Array.isArray(box) || box.length !== 4 || !box.every(isNum)) return null;
    var dLon = box[2] - box[0];
    if (dLon < 0) dLon += 360; // across the antimeridian
    var x = Math.min(dLon, 180) * DEG_KM * Math.cos((box[1] + box[3]) / 2 * Math.PI / 180);
    var y = (box[3] - box[1]) * DEG_KM;
    return Math.sqrt(x * x + y * y);
  }

  // A country's search box holds every island it owns (France's runs from the Caribbean to
  // Reunion), so these are seen as the land people mean: west, south, east, north.
  var MAINLAND = {
    'france': [-5.2, 41.3, 9.6, 51.1], 'united states': [-124.8, 24.4, -66.9, 49.4],
    'united states of america': [-124.8, 24.4, -66.9, 49.4], 'usa': [-124.8, 24.4, -66.9, 49.4],
    'netherlands': [3.3, 50.7, 7.3, 53.6], 'the netherlands': [3.3, 50.7, 7.3, 53.6],
    'norway': [4.5, 57.9, 31.2, 71.2], 'united kingdom': [-8.7, 49.8, 1.8, 60.9],
    'spain': [-9.4, 35.9, 4.4, 43.8], 'portugal': [-9.6, 36.9, -6.2, 42.2],
    'denmark': [8.0, 54.5, 12.8, 57.8], 'chile': [-75.8, -55.9, -66.9, -17.5],
    'ecuador': [-81.1, -5.1, -75.2, 1.5], 'australia': [112.9, -43.7, 153.7, -10.6],
    'new zealand': [166.4, -47.3, 178.6, -34.4], 'south africa': [16.4, -34.9, 32.9, -22.1],
    'russia': [27.3, 41.2, 180, 77.7], 'canada': [-141, 41.7, -52.6, 74],
    'costa rica': [-86, 8, -82.5, 11.3], 'colombia': [-79.1, -4.3, -66.8, 12.5],
    'venezuela': [-73.4, 0.6, -59.8, 12.3], 'brazil': [-74, -33.8, -34.7, 5.3],
    'japan': [129.5, 31, 145.9, 45.6], 'india': [68.1, 8, 97.4, 35.6],
    'yemen': [42.5, 12.5, 53.1, 19], 'mauritius': [57.3, -20.6, 57.9, -19.9],
    'fiji': [176.8, -19.3, 180, -16.1], 'argentina': [-73.6, -55.1, -53.6, -21.8],
    'italy': [6.6, 36.6, 18.6, 47.1], 'greece': [19.3, 34.8, 28.3, 41.8]
  };

  function mainland(row) {
    var extra = (row && row.extra) || {};
    if (String(extra.type || '').toLowerCase() !== 'country') return null;
    return MAINLAND[fold(row.name)] || null;
  }

  // How far up the whole box is in the frame, for a 60 degree view (Cesium's, across the
  // longer side of the window) of this width over height.
  function fitRange(box, aspect) {
    var dLon = box[2] - box[0];
    if (dLon < 0) dLon += 360;
    var lat = box[1] > 0 ? box[1] : box[3] < 0 ? box[3] : 0; // the widest parallel
    var wide = Math.min(dLon, 180) * DEG_KM * 1000 * Math.cos(lat * Math.PI / 180);
    var tall = (box[3] - box[1]) * DEG_KM * 1000;
    var half = Math.tan(Math.PI / 6);
    var tx = aspect >= 1 ? half : half * aspect;
    var ty = aspect >= 1 ? half / aspect : half;
    return clampTo(1.12 * Math.max(wide / 2 / tx, tall / 2 / ty), 2e5, 1.5e7);
  }

  // A row the server offers for a misspelled city says so, and whose list it came from.
  function guessText(row) {
    var extra = (row && row.extra) || {};
    if (!extra.guess || !row.detail) return '';
    return 'Did you mean ' + row.detail + '?' + (extra.credit ? ' ' + extra.credit : '');
  }

  // Where a search row is seen from: metres from the target and degrees of
  // pitch. A village is seen from a slope a few km away, a country from above.
  function placeView(row, aspect) {
    var extra = (row && row.extra) || {};
    var kind = row && row.kind;
    var type = String(extra.type || '').toLowerCase();
    var d = bboxKm(extra.bbox);
    if (kind === 'peak' || type === 'peak' || type === 'volcano') return { range: 9000, pitch: -20 };
    if (kind === 'coordinate') return { range: 6000, pitch: -35 };
    if (SETTLEMENT.indexOf(type) >= 0 && (type === 'valley' || d === null || d < 12)) {
      return { range: d === null ? 5000 : clampTo(d * 900, 2000, 9000), pitch: -30 };
    }
    if (type === 'city' || type === 'municipality' || SETTLEMENT.indexOf(type) >= 0) {
      return { range: d === null ? 15000 : clampTo(d * 800, 6000, 35000), pitch: -45 };
    }
    var land = mainland(row);
    if (land) {
      return { range: fitRange(land, aspect || 1.6), pitch: -90,
        at: [(land[0] + land[2]) / 2, (land[1] + land[3]) / 2] };
    }
    if (type === 'country' && d !== null && d < 7000) {
      return { range: fitRange(extra.bbox, aspect || 1.6), pitch: -90 };
    }
    if (type === 'country' || type === 'continent' || type === 'ocean') {
      return { range: d === null ? 2.5e6 : clampTo(d * 1100, 2e5, 1.2e7), pitch: -90 };
    }
    if (SPOT.indexOf(type) >= 0 && (d === null || d < 3)) {
      return { range: d === null ? 700 : clampTo(d * 1600, 500, 3000), pitch: -35 };
    }
    if (d === null) {
      if (type === 'state' || type === 'region' || type === 'province') return { range: 8e5, pitch: -75 };
      if (type === 'county') return { range: 1e5, pitch: -60 };
      return { range: 12000, pitch: -40 };
    }
    if (d < 60) return { range: clampTo(d * 1100, 700, 66000), pitch: -40 };
    if (d < 400) return { range: d * 1100, pitch: -60 };
    return { range: Math.min(d * 1100, 1.2e7), pitch: -90 };
  }

  // Three seconds next door, five to the other side of the planet.
  function flightSeconds(km) { return 3 + 2 * Math.min(1, Math.max(0, km) / 8000); }

  function aspectOf(viewer) {
    var c = viewer && viewer.scene && viewer.scene.canvas;
    return c && c.clientWidth > 0 && c.clientHeight > 0 ? c.clientWidth / c.clientHeight : 1.6;
  }

  var flightSeq = 0;

  // The newest pick, search or drag wins (flight.js): a trip looks its ticket up after
  // every wait, and one that is not the newest any more goes nowhere.
  function begin(viewer) {
    var FL = global.SDAFlight;
    var t = { seq: ++flightSeq, of: 0 };
    if (FL && typeof FL.begin === 'function') {
      FL.watch(global.Cesium, viewer);
      t.of = FL.begin();
    }
    return t;
  }

  function newest(t) {
    return t.seq === flightSeq && (!t.of || global.SDAFlight.holds(t.of));
  }

  function arrived(t) {
    if (t.of && global.SDAFlight) global.SDAFlight.done(t.of);
  }

  // A camera call made for a ticket, which is not somebody else taking the camera.
  function mine(t, fn) {
    return t.of && global.SDAFlight ? global.SDAFlight.run(fn) : fn();
  }

  // Height of the ground in metres at a point: what the globe has drawn, else
  // one terrain sample given 0.8 s, else the ellipsoid.
  function groundHeight(C, viewer, lon, lat) {
    var tp = viewer.terrainProvider;
    if (!tp || tp instanceof C.EllipsoidTerrainProvider) return null;
    var carto = C.Cartographic.fromDegrees(lon, lat);
    return new Promise(function (resolve) {
      var t = global.setTimeout(function () { resolve(0); }, 800);
      C.sampleTerrain(tp, 11, [carto]).then(function (out) {
        global.clearTimeout(t);
        resolve(out[0] && isNum(out[0].height) ? out[0].height : 0);
      }, function () { global.clearTimeout(t); resolve(0); });
    });
  }

  // Cesium's own flight: on a flat map, and where the two modules above are not on the page.
  function cesiumFlight(C, viewer, lon, lat, view, groundM, t) {
    var cam = viewer.camera;
    function start(h) {
      if (!newest(t)) return;
      try {
        mine(t, function () { if (typeof cam.cancelFlight === 'function') cam.cancelFlight(); });
        var p = cam.positionCartographic;
        var km = p ? distanceKm({ lat: p.latitude * 180 / Math.PI, lon: p.longitude * 180 / Math.PI },
          { lat: lat, lon: lon }) : 8000;
        mine(t, function () {
          cam.flyToBoundingSphere(new C.BoundingSphere(C.Cartesian3.fromDegrees(lon, lat, h || 0), 0), {
            offset: new C.HeadingPitchRange(0, C.Math.toRadians(view.pitch), view.range),
            duration: flightSeconds(km), complete: function () { arrived(t); }
          });
        });
      } catch (e) { /* the page is going away */ }
    }
    if (typeof cam.flyToBoundingSphere !== 'function') return false;
    var h = null;
    try { h = isNum(groundM) ? groundM : groundHeight(C, viewer, lon, lat); } catch (e) { h = null; }
    if (h && typeof h.then === 'function') h.then(start);
    else start(h);
    return true;
  }

  // Fly so the target sits in the middle of the screen. Returns false when the
  // page cannot fly there; the flight may start up to 0.8 s later.
  function flyToTarget(viewer, lon, lat, view, groundM, ticket) {
    var C = global.Cesium;
    if (!C || !viewer || !isNum(lon) || !isNum(lat)) return false;
    var t = ticket || begin(viewer);
    var GV = global.SDAGroundView;
    var FL = global.SDAFlight;
    if (view.at) { lon = view.at[0]; lat = view.at[1]; }
    // From the side nothing hides: a valley is not looked at through its own ridge.
    if (FL && GV && typeof GV.clearView === 'function') {
      var gave = false;
      var leave = function (v) {
        if (gave || !newest(t)) return;
        gave = true;
        var to = { lon: lon, lat: lat, ground: isNum(groundM) && groundM > 0 ? groundM : (v && v.ground) || 0,
          range: (v && v.range) || view.range, heading: (v && v.heading) || 0, pitch: (v && v.pitch) || view.pitch };
        if (FL.go(viewer, to, { complete: function () { arrived(t); } }) === null) cesiumFlight(C, viewer, lon, lat, view, groundM, t);
      };
      global.setTimeout(function () { leave(null); }, 1500);
      GV.clearView(C, viewer, lon, lat, view).then(leave, function () { leave(null); });
      return true;
    }
    return cesiumFlight(C, viewer, lon, lat, view, groundM, t);
  }

  // Cesium entity properties are PropertyBags in the page and plain values in
  // tests; read either.
  function propValue(p, when) {
    if (p && typeof p.getValue === 'function') {
      try { return p.getValue(when); } catch (e) { return undefined; }
    }
    return p;
  }

  // ---------------------------------------------------------------------
  // Local sources
  // ---------------------------------------------------------------------

  function satRows(sats, raw, limit) {
    var ss = global.SDASatSearch;
    if (!ss || typeof ss.rank !== 'function' || !sats || !sats.length) return null;
    var found = ss.rank(raw, sats, limit);
    var q = fold(raw);
    var digits = /^\d+$/.test(String(raw).trim());
    var list = found.results.slice();
    // The catalog calls Hubble "HST" and Tiangong "CSS (TIANHE)": a nickname finds
    // the object by its number, which no match on the name would.
    if (SAT_ALIASES[q]) {
      var want = String(SAT_ALIASES[q]);
      var has = list.some(function (s) { return String(s.noradId) === want; });
      for (var k = 0; !has && k < sats.length; k++) {
        if (String(sats[k].noradId) === want) { list.unshift(sats[k]); has = true; }
      }
    }
    return list.map(function (s) {
      var id = s.noradId != null ? String(s.noradId) : '';
      var tier = nameTier(fold(String(s.name || '')), q);
      if (SAT_ALIASES[q] && id === String(SAT_ALIASES[q])) tier = TIER.EXACT;
      else if (digits && id === String(raw).trim().replace(/^0+(?=\d)/, '')) tier = TIER.EXACT;
      else if (digits && tier < 0 && id.indexOf(String(raw).trim()) === 0) tier = TIER.PREFIX;
      // rank() matched a full alpha-5 id ("A0001") when the name did not match.
      else if (tier < 0 && queryShape(raw).alpha5) tier = TIER.EXACT;
      if (tier < 0) tier = TIER.OTHER;
      var placed = isNum(s.lastLat) && isNum(s.lastLon) && isNum(s.lastAlt);
      var parts = [];
      if (id) parts.push('NORAD ' + id);
      if (typeof s.regime === 'string' && s.regime) parts.push(s.regime);
      if (placed) parts.push(Math.round(s.lastAlt) + ' km');
      return {
        kind: 'satellite', id: id, name: String(s.name || ('NORAD ' + id)), detail: parts.join(' | '),
        tier: tier, lat: placed ? s.lastLat : null, lon: placed ? s.lastLon : null,
        alt_m: placed ? s.lastAlt * 1000 : null, extra: { norad_id: s.noradId, local: true }
      };
    });
  }

  function aircraftRows(viewer, raw, limit) {
    var C = global.Cesium;
    var list = viewer && viewer.entities && viewer.entities.values;
    if (!list || !list.length) return [];
    var when = viewer.clock ? viewer.clock.currentTime : undefined;
    var hits = [];
    for (var i = 0; i < list.length; i++) {
      var e = list[i];
      var props = e && e.properties;
      if (!props || propValue(props.type, when) !== 'aircraft') continue;
      var rec = {
        icao24: String(propValue(props.icao24, when) || '').toLowerCase(),
        callsign: String(e.name || propValue(props.callsign, when) || '').trim(),
        registration: String(propValue(props.registration, when) || '').trim()
      };
      var tier = aircraftTier(rec, raw);
      if (tier < 0) continue;
      var pos = null;
      try {
        var cart = e.position && typeof e.position.getValue === 'function' ? e.position.getValue(when) : null;
        var carto = cart && C ? C.Cartographic.fromCartesian(cart) : null;
        if (carto) pos = [carto.latitude * 180 / Math.PI, carto.longitude * 180 / Math.PI, carto.height];
      } catch (err) { pos = null; }
      if (!pos) continue;
      var parts = [];
      if (rec.registration) parts.push(rec.registration);
      if (rec.icao24) parts.push(rec.icao24.toUpperCase());
      var origin = propValue(props.origin_country, when);
      if (origin) parts.push(String(origin));
      hits.push({
        kind: 'aircraft', id: rec.icao24 || String(e.id), name: rec.callsign || rec.registration ||
          rec.icao24.toUpperCase(), detail: parts.join(' | '), tier: tier, lat: pos[0], lon: pos[1],
        alt_m: pos[2], extra: { icao24: rec.icao24, entity_id: e.id, local: true }
      });
    }
    hits.sort(function (a, b) { return (a.tier - b.tier) || (a.name < b.name ? -1 : a.name > b.name ? 1 : 0); });
    return hits.slice(0, limit);
  }

  // Data layers whose name or tags match (datalayers.js), as LAYER rows.
  function layerRows(raw, limit) {
    var dl = global.SDADataLayers;
    if (!dl || typeof dl.ranked !== 'function') return [];
    var max = isNum(limit) && limit > 0 ? limit : DEFAULT_LIMIT;
    return dl.ranked(raw).slice(0, max).map(function (h) {
      var e = dl.get(h.id) || {};
      var on = typeof dl.isOn === 'function' && dl.isOn(h.id);
      return {
        kind: 'layer', id: h.id, name: String(e.name || h.id),
        detail: (on ? 'On | ' : 'Data layer | ') + (e.group || '') + (e.date ? ' | ' + e.date : ''),
        tier: h.tier, lat: null, lon: null, alt_m: null, extra: { on: !!on }
      };
    });
  }

  function coordinateRow(raw) {
    var mt = global.SDAMapTools;
    if (!mt || typeof mt.parseCoordinate !== 'function') return null;
    var c = null;
    try { c = mt.parseCoordinate(String(raw)); } catch (e) { c = null; }
    if (!c || !isNum(c.lat) || !isNum(c.lon)) return null;
    var text = c.lat.toFixed(5) + ', ' + c.lon.toFixed(5);
    return {
      kind: 'coordinate', id: c.lat.toFixed(6) + ',' + c.lon.toFixed(6), name: c.label || text,
      detail: (c.kind ? String(c.kind).toUpperCase() + ' | ' : '') + text, tier: TIER.EXACT,
      lat: c.lat, lon: c.lon, alt_m: null, extra: { local: true }
    };
  }

  // ---------------------------------------------------------------------
  // DOM
  // ---------------------------------------------------------------------

  var STYLE_CSS = [
    '.os-input { width: 100%; box-sizing: border-box; background: rgba(138,180,248,0.04);',
    '  border: 1px solid rgba(138,180,248,0.15); border-radius: 2px; padding: 6px 8px;',
    '  color: var(--hud-color, #8ab4f8); font-size: 11px; font-family: inherit; outline: none; }',
    '.os-list { max-height: 260px; overflow-y: auto; margin-top: 4px; }',
    '.os-list .search-result { padding: 4px 6px; font-size: 10px; }',
    '.search-result.os-active { background: rgba(138,180,248,0.16); }',
    '.search-result.os-more .sr-name { font-weight: 400; font-style: italic; }',
    '.os-status { font-size: 9px; min-height: 11px; margin-top: 3px; color: var(--hud-dim, #a5abb3); }'
  ].join('\n');

  function injectStyle(doc) {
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

  // ---------------------------------------------------------------------
  // Module
  // ---------------------------------------------------------------------

  function createModule(ctx) {
    var C = global.Cesium;
    var doc = global.document;
    var viewer = ctx.viewer;
    var m = { serverGone: !!ctx.isStatic, cache: {}, cleanup: [], views: [] };

    // Places, summits and street names are OpenStreetMap's, and are not listed while Google's
    // 3D tiles are on (photorule.js).
    function noPlaces() {
      var rule = global.SDAPhotoRule;
      return !!(rule && rule.on());
    }

    function note(text) { try { ctx.addIntelItem(text); } catch (e) { /* page feed only */ } }

    function getServer(q, full) {
      if (m.serverGone || typeof global.fetch !== 'function') return Promise.resolve(null);
      return getJson(searchUrl(ctx.api, q, { full: full }), function () { return true; }, function () {
        m.serverGone = true;
      });
    }

    function getJson(url, keep, onMissing) {
      var hit = m.cache[url];
      var now = Date.now();
      if (hit && now - hit.at < CACHE_TTL_MS) return Promise.resolve(hit.data);
      return global.fetch(url).then(function (r) {
        if (r.status === 404) { if (onMissing) onMissing(); return null; }
        if (!r.ok) throw new Error('HTTP ' + r.status);
        return r.json();
      }).then(function (data) {
        if (!data) return null;
        if (!keep(data)) return data;
        var keys = Object.keys(m.cache);
        if (keys.length >= CACHE_MAX) delete m.cache[keys[0]];
        m.cache[url] = { at: now, data: data };
        return data;
      });
    }

    // Place names while typing. Photon answers these; Nominatim, which the
    // full search asks, forbids search-as-you-type.
    function suggest(q) {
      if (m.serverGone || noPlaces() || typeof global.fetch !== 'function') return Promise.resolve([]);
      return getJson((ctx.api || '') + '/api/suggest?q=' + encodeURIComponent(q) + '&limit=6', function (d) {
        return d.status === 'ok';
      }).then(function (d) { return d && Array.isArray(d.results) && !noPlaces() ? d.results : []; }, function () { return []; });
    }

    // Suggestions added to a result list, without one that repeats a row
    // already there (a peak in the local catalog, say).
    function withPlaces(res, places) {
      // The server guesses at a misspelled city without seeing the satellites, cameras and
      // summits listed here; one of those that starts with what was typed is the better answer.
      var matched = res.results.some(function (r) {
        return r.tier === TIER.EXACT || (r.kind !== 'place' && r.kind !== 'more' && r.tier <= TIER.WORD);
      });
      var fresh = places.filter(function (p) {
        if (matched && p.extra && p.extra.guess) return false;
        return !res.results.some(function (r) {
          return (r.kind === 'place' || r.kind === 'peak') && fold(r.name) === fold(p.name) &&
            isNum(r.lat) && isNum(r.lon) && distanceKm(r, p) < 5;
        });
      });
      // Photon's first answer is a place called exactly what was typed: a summit that only
      // shares the name ranks under it. "changi" is a district of Singapore before it is a
      // peak in Gilgit-Baltistan; a mountain people mean by the name keeps its place.
      var lead = places[0] && places[0].extra && places[0].extra.named ? places[0] : null;
      var rows = !lead ? res.results : res.results.map(function (r) {
        if (r.kind !== 'peak' || r.tier !== TIER.EXACT) return r;
        if (r.extra && r.extra.prom_m >= PEAK_LEAD_PROMINENCE_M) return r;
        if (isNum(r.lat) && isNum(r.lon) && isNum(lead.lat) && isNum(lead.lon) &&
            distanceKm(r, lead) < SAME_PLACE_KM) return r;
        var lower = {};
        Object.keys(r).forEach(function (k) { lower[k] = r[k]; });
        lower.tier = TIER.PREFIX;
        return lower;
      });
      return { query: res.query, full: res.full, server: res.server, failed: res.failed, suggested: true,
        results: mergeResults(rows.concat(fresh), res.query, DEFAULT_LIMIT) };
    }

    // Everything for one query: { query, full, results, server, failed }.
    function search(raw, opts) {
      var q = String(raw == null ? '' : raw).trim();
      var full = !!(opts && opts.full);
      var limit = (opts && isNum(opts.limit)) ? opts.limit : DEFAULT_LIMIT;
      if (!q) return Promise.resolve({ query: q, full: full, results: [], server: false, failed: false });
      var local = [];
      var coord = coordinateRow(q);
      if (coord) local.push(coord);
      var sats = enough(q) ? satRows(ctx.satEngine && ctx.satEngine.sats, q, limit) : null;
      if (sats) local = local.concat(sats);
      if (enough(q)) local = local.concat(aircraftRows(viewer, q, limit));
      if (enough(q)) local = local.concat(layerRows(q, limit));
      var failed = false;
      return getServer(q, full && !noPlaces()).catch(function () { failed = true; return null; }).then(function (data) {
        var rows = local.slice();
        var seen = {};
        rows.forEach(function (r) { seen[r.kind + ':' + r.id] = true; });
        var serverRows = data && Array.isArray(data.results) ? data.results : [];
        serverRows.forEach(function (r) {
          if (!r || KINDS.indexOf(r.kind) < 0) return;
          if (noPlaces() && (r.kind === 'place' || r.kind === 'peak')) return;
          // The globe's own satellites carry live positions; theirs win.
          if (r.kind === 'satellite' && sats) return;
          if (r.kind === 'coordinate' && coord) return;
          if (seen[r.kind + ':' + r.id]) return;
          seen[r.kind + ':' + r.id] = true;
          rows.push(r);
        });
        return {
          query: q, full: full, results: mergeResults(rows, q, limit), server: !!data,
          failed: failed
        };
      });
    }

    // -- flying and opening ---------------------------------------------

    function flyTo(lon, lat, heightM, pitchDeg) {
      if (!C || !isNum(lat) || !isNum(lon)) return false;
      try {
        if (typeof viewer.camera.cancelFlight === 'function') viewer.camera.cancelFlight();
        var opts = { destination: C.Cartesian3.fromDegrees(lon, lat, heightM), duration: 1.8 };
        if (isNum(pitchDeg) && C.Math && typeof C.Math.toRadians === 'function') {
          opts.orientation = { heading: 0, pitch: C.Math.toRadians(pitchDeg), roll: 0 };
        }
        viewer.camera.flyTo(opts);
        return true;
      } catch (e) { return false; }
    }

    function pick(r) {
      if (!r) return false;
      var flew = false;
      var extra = r.extra || {};
      var trip = r.kind === 'layer' ? null : begin(viewer);
      // The last place's card and pin are not about this one.
      if (r.kind !== 'layer' && global.SDAWhatsHere && typeof global.SDAWhatsHere.close === 'function') global.SDAWhatsHere.close();
      if (r.kind === 'satellite') {
        var id = extra.norad_id != null ? extra.norad_id : Number(r.id);
        var eng = ctx.satEngine || {};
        var live = eng.byNoradId && eng.byNoradId[id];
        try { ctx.selectSatellite(id); } catch (e) { /* keep going */ }
        var lat = live && isNum(live.lastLat) ? live.lastLat : r.lat;
        var lon = live && isNum(live.lastLon) ? live.lastLon : r.lon;
        var altKm = live && isNum(live.lastAlt) ? live.lastAlt : (isNum(r.alt_m) ? r.alt_m / 1000 : null);
        if (isNum(altKm)) flew = flyTo(lon, lat, (altKm + standoffKm(altKm)) * 1000);
        note('Search: ' + r.name + ' (NORAD ' + id + ')' +
          (flew ? ', ' + Math.round(altKm) + ' km' : ', position not yet available'));
        return true;
      }
      if (r.kind === 'aircraft') {
        var ent = null;
        try {
          ent = viewer.entities.getById(extra.entity_id || ('flight-' + (extra.icao24 || r.id)));
        } catch (e) { ent = null; }
        if (ent) { try { viewer.selectedEntity = ent; } catch (e) { /* keep going */ } }
        flew = flyTo(r.lon, r.lat, (isNum(r.alt_m) ? r.alt_m : 0) + 40000, -50);
        note('Search: aircraft ' + r.name + (flew ? '' : ', no position'));
        return true;
      }
      if (r.kind === 'layer') {
        var dl = global.SDADataLayers;
        var ok = !!(dl && typeof dl.setLayer === 'function' && dl.setLayer(r.id, true));
        note(ok ? 'Search: data layer ' + r.name + ' on' : 'Search: data layer ' + r.name + ' is not available');
        return ok;
      }
      if (r.kind === 'camera') {
        flew = flyTo(r.lon, r.lat, 3000);
        var cams = global.SDACameras;
        var rid = isNum(extra.rid) ? extra.rid : Number(r.id);
        if (cams && typeof cams.open === 'function' && isNum(rid)) cams.open(rid);
        note('Search: camera ' + r.name);
        return true;
      }
      if (r.kind === 'peak') {
        flew = flyToTarget(viewer, r.lon, r.lat, placeView(r, aspectOf(viewer)), isNum(extra.elev_m) ? extra.elev_m : 0, trip);
        if (!flew) arrived(trip);
        var summit = global.SDASummit;
        var card = global.SDAWhatsHere;
        var peak = { id: extra.peak_id != null ? extra.peak_id : r.id, name: r.name, lat: r.lat,
          lon: r.lon, elev_m: extra.elev_m, prom_m: extra.prom_m };
        if (card && typeof card.open === 'function') {
          // The place card, whose Conditions button opens the full summit report.
          card.open({ lat: r.lat, lon: r.lon }, { quiet: true, name: r.name, peak: peak, reachKm: 30,
            detail: 'Summit' + (isNum(extra.elev_m) ? ', ' + Math.round(extra.elev_m).toLocaleString('en-US') + ' m' : '') });
        } else if (summit && typeof summit.open === 'function') {
          try {
            summit.open(peak);
          } catch (e) { /* keep going */ }
        }
        note('Search: peak ' + r.name + (isNum(extra.elev_m) ? ' (' + Math.round(extra.elev_m) + ' m)' : ''));
        return true;
      }
      var view = placeView(r, aspectOf(viewer));
      flew = flyToTarget(viewer, r.lon, r.lat, view, undefined, trip);
      if (!flew) arrived(trip);
      var wh = global.SDAWhatsHere;
      if (wh && typeof wh.open === 'function') {
        wh.open({ lat: r.lat, lon: r.lon }, { quiet: true, name: r.kind === 'coordinate' ? '' : r.name,
          detail: r.kind === 'coordinate' ? '' : r.detail, reachKm: Math.max(30, (bboxKm(extra.bbox) || 0) / 2, view.range / 1000) });
      }
      note('Search: flying to ' + r.name);
      return flew;
    }

    // -- one input, one result list ---------------------------------------

    function makeView(input, list, status, opts) {
      var v = {
        input: input, list: list, status: status, rows: [], active: 0, moved: false,
        seq: 0, timer: null, last: null, onClose: opts && opts.onClose
      };

      function say(text) { if (v.status) v.status.textContent = text || ''; }

      function paintActive() {
        Array.prototype.forEach.call(list.children, function (row, i) {
          row.classList.toggle('os-active', i === v.active);
          if (i === v.active && v.moved && typeof row.scrollIntoView === 'function') {
            row.scrollIntoView({ block: 'nearest' });
          }
        });
      }

      function render(res) {
        v.last = res;
        v.rows = res.results.slice();
        var canWiden = !res.full && !noPlaces() && res.query.length >= 2 && (!m.serverGone || mapToolsGoTo());
        if (canWiden) {
          v.rows.push({ kind: 'more', id: 'more', name: 'Search places for "' + res.query + '"',
            detail: m.serverGone ? 'Map tools place search' : 'Places, and a live aircraft lookup',
            tier: TIER.OTHER });
        }
        var held = v.moved && v.keep ? v.keep : null;
        list.replaceChildren();
        v.rows.forEach(function (r, i) {
          var row = el('div', 'search-result' + (r.kind === 'more' ? ' os-more' : ''));
          row.setAttribute('role', 'option');
          row.appendChild(el('span', 'sr-name', r.name));
          if (r.kind !== 'more') row.appendChild(el('span', 'sr-type', LABELS[r.kind] || r.kind));
          if (r.detail) row.appendChild(el('span', 'sr-full', guessText(r) || r.detail));
          row.addEventListener('click', function () { choose(i); });
          list.appendChild(row);
        });
        // Suggestions arriving late must not move the row under the cursor keys.
        v.active = held ? Math.max(0, v.rows.findIndex(function (r) {
          return r.kind === held.kind && r.id === held.id; })) : 0;
        v.moved = !!held;
        v.keep = null;
        paintActive();
        var n = res.results.length;
        var held3d = noPlaces() ? '; places are off while Google\'s 3D tiles are on' : '';
        if (n) say(n + ' result' + (n === 1 ? '' : 's') + (res.failed ? '; the search service did not answer' : '') + held3d);
        else if (held3d) say('Nothing matched "' + res.query + '"' + held3d + '.');
        else if (res.failed) say('The search service did not answer.');
        else say(res.full ? 'Nothing matched "' + res.query + '".' : 'No match yet; Enter searches places too.');
      }

      function run(full) {
        if (v.timer) { global.clearTimeout(v.timer); v.timer = null; }
        var q = String(input.value || '').trim();
        var seq = ++v.seq;
        if (!q || (!full && !enough(q))) {
          v.rows = []; v.last = null; list.replaceChildren(); say('');
          return Promise.resolve(null);
        }
        if (full && m.serverGone && !noPlaces()) {
          var mt = mapToolsGoTo();
          if (mt) { mt(q); close(); return Promise.resolve(null); }
        }
        if (full) say('Searching places for "' + q + '"...');
        return search(q, { full: full }).then(function (res) {
          if (seq !== v.seq) return null;
          render(res);
          if (!full && v.pending) { v.pending = false; queueSuggest(q, seq); }
          return res;
        });
      }

      function queueSuggest(q, seq) {
        // Two characters are a whole name in Chinese or Japanese.
        if (q.length < (/[^\x00-\x7f]/.test(q) ? 2 : 3) || m.serverGone || /^\d+$/.test(q) || coordinateRow(q)) return;
        v.timer = global.setTimeout(function () {
          v.timer = null;
          suggest(q).then(function (places) {
            if (seq !== v.seq || !v.last || v.last.query !== q || v.last.full) return;
            if (!places.length) return;
            v.keep = v.rows[v.active];
            render(withPlaces(v.last, places));
          });
        }, SUGGEST_DELAY_MS);
      }

      // Enter on a word that has only been half looked up: look it up in
      // full, then go to the first thing found.
      function widenAndGo() {
        // A pick elsewhere, a drag, a key or Escape while this is out: the answer is listed
        // and nothing is flown to.
        var trip = begin(viewer);
        return run(true).then(function (res) {
          if (res && res.results.length && newest(trip)) choose(0);
        });
      }

      function choose(i) {
        var r = v.rows[i];
        if (!r) return false;
        if (r.kind === 'more') { run(true); return true; }
        v.stop();
        pick(r);
        close();
        return true;
      }

      function close() {
        if (v.onClose) v.onClose();
      }

      function onKey(e) {
        try { e.stopPropagation(); } catch (err) { /* keep going */ }
        if (e.isComposing) return;
        if (e.key === 'ArrowDown' || e.key === 'ArrowUp') {
          if (!v.rows.length) return;
          e.preventDefault();
          v.active = (v.active + (e.key === 'ArrowDown' ? 1 : -1) + v.rows.length) % v.rows.length;
          v.moved = true;
          paintActive();
        } else if (e.key === 'Enter') {
          e.preventDefault();
          var q = String(input.value || '').trim();
          var fresh = v.last && v.last.query === q;
          var top = v.rows[v.active];
          // A row the user chose, an exact id, or a list that already holds
          // places: fly. Otherwise look the places up, then fly: the local catalogs
          // have a Mount Paris in Antarctica long before anyone has answered "Paris".
          if (fresh && top && (v.moved || v.last.full || (top.kind !== 'more' &&
              ((top.tier === TIER.EXACT && BY_ID.indexOf(top.kind) >= 0) ||
                (v.last.suggested && top.tier < TIER.OTHER))))) {
            choose(v.active);
          } else {
            widenAndGo();
          }
        } else if (e.key === 'Escape') {
          e.preventDefault();
          if (String(input.value || '') !== '' && !(opts && opts.escapeCloses)) {
            input.value = '';
            run(false);
          } else {
            close();
          }
        }
      }

      input.addEventListener('keydown', onKey);
      input.addEventListener('input', function () {
        if (v.timer) global.clearTimeout(v.timer);
        v.timer = global.setTimeout(function () { v.timer = null; v.pending = true; run(false); }, TYPE_DELAY_MS);
      });
      v.run = run;
      v.choose = choose;
      v.stop = function () { if (v.timer) { global.clearTimeout(v.timer); v.timer = null; } v.seq++; };
      return v;
    }

    function mapToolsGoTo() {
      var mt = global.SDAMapTools;
      try {
        if (mt && typeof mt.goTo === 'function' && typeof mt.instance === 'function' && mt.instance()) {
          return function (q) { return mt.goTo(q); };
        }
      } catch (e) { /* not running */ }
      return null;
    }

    // -- the page's "/" box ------------------------------------------------

    m.adopted = null;
    var oldInput = doc.getElementById('search-input');
    var box = doc.getElementById('search-box');
    var results = doc.getElementById('search-results');
    if (oldInput && box && results && oldInput.parentNode && typeof oldInput.cloneNode === 'function') {
      var fresh = oldInput.cloneNode(false);
      fresh.setAttribute('placeholder', 'Search Vantage');
      fresh.setAttribute('title', 'Places, satellites, aircraft, cameras, peaks or coordinates (press /)');
      fresh.setAttribute('autocomplete', 'off');
      fresh.setAttribute('spellcheck', 'false');
      fresh.setAttribute('aria-label', 'Search the globe');
      oldInput.parentNode.replaceChild(fresh, oldInput);
      var boxStatus = el('div', 'os-status os-box-status');
      boxStatus.setAttribute('role', 'status');
      boxStatus.style.padding = '0 20px 6px';
      box.appendChild(boxStatus);
      var boxView = makeView(fresh, results, boxStatus, {
        escapeCloses: true,
        onClose: function () { box.classList.remove('visible'); try { fresh.blur(); } catch (e) { /* gone */ } }
      });
      m.adopted = { old: oldInput, fresh: fresh, view: boxView, status: boxStatus };
      m.views.push(boxView);
    }

    // -- sidebar panel -------------------------------------------------------

    m.root = el('div', 'panel');
    var head = el('h3', null, 'Search');
    var body = el('div', 'panel-body');
    var input = el('input', 'os-input');
    input.setAttribute('type', 'search');
    input.setAttribute('placeholder', 'Place, satellite, NORAD id, callsign, camera, peak');
    input.setAttribute('aria-label', 'Search places, satellites, aircraft, cameras and peaks');
    input.setAttribute('autocomplete', 'off');
    var list = el('div', 'os-list');
    list.setAttribute('role', 'listbox');
    var status = el('div', 'os-status');
    status.setAttribute('role', 'status');
    body.appendChild(input);
    body.appendChild(list);
    body.appendChild(status);
    m.root.appendChild(head);
    m.root.appendChild(body);
    var panelView = makeView(input, list, status, {
      onClose: function () { list.replaceChildren(); status.textContent = ''; }
    });
    m.views.push(panelView);

    function focus() {
      if (m.adopted && box) {
        box.classList.add('visible');
        m.adopted.fresh.value = '';
        results.replaceChildren();
        m.adopted.fresh.focus();
        return true;
      }
      m.root.classList.remove('collapsed');
      input.focus();
      return true;
    }

    function destroy() {
      m.views.forEach(function (v) { v.stop(); });
      if (m.adopted && m.adopted.fresh.parentNode) {
        // Hand the page its own input back, listeners and all.
        m.adopted.fresh.parentNode.replaceChild(m.adopted.old, m.adopted.fresh);
      }
      if (m.adopted && m.adopted.status.parentNode) {
        m.adopted.status.parentNode.removeChild(m.adopted.status);
      }
      m.adopted = null;
      if (m.root.parentNode) m.root.parentNode.removeChild(m.root);
    }

    return {
      root: m.root,
      search: search,
      pick: pick,
      focus: focus,
      query: function (text, full) {
        var v = m.adopted ? m.adopted.view : panelView;
        v.input.value = String(text == null ? '' : text);
        if (m.adopted && box) box.classList.add('visible');
        return v.run(!!full);
      },
      adopted: function () { return !!m.adopted; },
      serverGone: function () { return m.serverGone; },
      destroy: destroy
    };
  }

  var instance = null;

  function init(ctx) {
    try {
      if (!ctx || !ctx.mount || typeof ctx.mount.appendChild !== 'function' || !ctx.viewer ||
          !global.document) return false;
      if (instance) instance.destroy();
      injectStyle(global.document);
      instance = createModule(ctx);
      ctx.mount.appendChild(instance.root);
      return true;
    } catch (err) {
      instance = null;
      return false;
    }
  }

  global.SDAOmniSearch = {
    init: init,
    focus: function () { return instance ? instance.focus() : false; },
    search: function (q, opts) {
      return instance ? instance.search(q, opts) : Promise.resolve(null);
    },
    query: function (q, full) { return instance ? instance.query(q, full) : Promise.resolve(null); },
    pick: function (r) { return instance ? instance.pick(r) : false; },
    destroy: function () { if (instance) instance.destroy(); instance = null; },
    KINDS: KINDS.slice(),
    LABELS: LABELS,
    TIER: TIER,
    fold: fold,
    nameTier: nameTier,
    canonicalId: canonicalId,
    queryShape: queryShape,
    kindOrder: kindOrder,
    aircraftTier: aircraftTier,
    mergeResults: mergeResults,
    searchUrl: searchUrl,
    standoffKm: standoffKm,
    bboxKm: bboxKm,
    placeView: placeView,
    guessText: guessText,
    flightSeconds: flightSeconds,
    flyToTarget: flyToTarget
  };
})(typeof window !== 'undefined' ? window : this);
