// Offline areas for the WorldView globe: save a box of the map, open terrain and
// the app's own answers, and keep using them with no network.
//
// What gets saved, and only from sources whose terms allow storing tiles:
//   - NASA GIBS (Blue Marble, Black Marble): NASA open data, credit GIBS.
//   - AWS Terrain Tiles (Mapzen Terrarium on the AWS Open Data registry): open
//     data meant to be downloaded; drawn as 3D terrain by OPEN TERRAIN below.
//   - USGS The National Map, US Topo: public domain, and the service itself
//     allows tile export (exportTilesAllowed, up to 100,000 tiles).
//   - IGN Plan IGN v2 (Geoplateforme): Etalab Open Licence 2.0.
//   - The app's own answers for the box: peaks in it, the summit forecast for
//     its most prominent peak, the next week of passes over its middle, and the
//     satellite catalog, kept in the area's cache under a key no page request
//     can reach, read back here and by the catalog loader when offline.
//
// Never saved, and the panel says why: OpenStreetMap's tile servers (their
// policy forbids bulk and offline download), OpenTopoMap and other volunteer
// servers, Esri (its terms bar exporting volumes of basemap tiles and the keyless
// service has tile export off, so offline imagery is GIBS), swisstopo (its terms
// send offline use to the download service), and Cesium ion and Google 3D tiles.
//
// Storage: one Cache Storage cache per area, named sda-offline-<id>, plus
// sda-offline-lib for the pinned CDN libraries the globe needs to start. The
// service worker (static/sw.js) never deletes these on a version bump, answers a
// tile from them before the network when the page is offline, and still never
// caches /api/, /ws/ or /mcp. A plan above MAX_TILES is refused, and every plan
// shows its tile count and size estimate before anything is fetched.
//
// API:
//   SDAOffline.plan(box, zooms, sources) -> {tiles, bytes_estimate, per_source,
//     excluded, refused, reason}; box {west, south, east, north} in degrees,
//     zooms {min, max} or [min, max], sources a list of ids (default the allowed set)
//   SDAOffline.download(plan, opts) -> Promise of the saved area record; four
//     fetches at a time, opts.onProgress({done, total, bytes}); SDAOffline.cancel()
//   SDAOffline.list() -> saved area records; SDAOffline.remove(id) -> Promise
//   SDAOffline.savedData(id, what) / savedCatalog() -> Promise of saved JSON
//   SDAOffline.setOpenTerrain(on): 3D terrain from AWS Terrain Tiles
//
// Page wiring: { global: 'SDAOffline', mount: 'ext-offline' } in EXTENSIONS.
(function (global) {
  'use strict';

  var MAX_TILES = 20000;
  var CONCURRENCY = 4;
  var CACHE_PREFIX = 'sda-offline-';
  var LIB_CACHE = 'sda-offline-lib';
  var STORE_KEY = 'sda.offline.v1.areas';
  // Saved API answers live under this host, which no page request ever reaches,
  // so the service worker can never hand one out in place of a live /api/ call.
  var DATA_ORIGIN = 'https://offline-area.sda.invalid/';
  var MAX_LAT = 85.05112878;
  var MAX_ZOOM = 18;
  var STYLE_ID = 'sda-offline-style';
  var PASS_HOURS = 168;
  var DEFAULT_PASS_IDS = [25544, 48274, 20580];
  var TERRAIN_SAMPLES = 65;
  var TERRAIN_MAX_LEVEL = 15;

  // Pinned CDN files the globe loads, at start or at the first chart. sw.js keeps the same prefixes.
  var LIB_PREFIXES = [
    'https://cdn.jsdelivr.net/npm/cesium@1.119.0/',
    'https://cdn.jsdelivr.net/npm/satellite.js@5.0.0/',
    'https://cdn.plot.ly/plotly-2.27.0.min.js'
  ];
  var LIB_FILES = [
    'https://cdn.jsdelivr.net/npm/cesium@1.119.0/Build/Cesium/Cesium.js',
    'https://cdn.jsdelivr.net/npm/cesium@1.119.0/Build/Cesium/Widgets/widgets.css',
    'https://cdn.jsdelivr.net/npm/satellite.js@5.0.0/dist/satellite.min.js',
    // The page asks for this one only at the first chart, so it is named
    // here: a saved area has its charts whether or not one was opened first.
    'https://cdn.plot.ly/plotly-2.27.0.min.js'
  ];

  // Sources whose terms allow storing tiles for offline use. Each url is the exact
  // template the globe itself requests, so a saved tile answers the same request.
  var SOURCES = [
    { id: 'gibs_bluemarble', name: 'NASA Blue Marble (GIBS)', kind: 'imagery',
      url: 'https://gibs.earthdata.nasa.gov/wmts/epsg3857/best/BlueMarble_ShadedRelief_Bathymetry/default/GoogleMapsCompatible_Level8/{z}/{y}/{x}.jpeg',
      maxLevel: 8, avgBytes: 20000, region: 'World',
      credit: 'NASA Blue Marble via GIBS (ESDIS)',
      terms: 'NASA open data; GIBS asks only for credit.' },
    { id: 'gibs_blackmarble', name: 'NASA Black Marble, night lights (GIBS)', kind: 'imagery',
      url: 'https://gibs.earthdata.nasa.gov/wmts/epsg3857/best/VIIRS_Black_Marble/default/2016-01-01/GoogleMapsCompatible_Level8/{z}/{y}/{x}.png',
      maxLevel: 8, avgBytes: 25000, region: 'World',
      credit: 'NASA Black Marble via GIBS (ESDIS)',
      terms: 'NASA open data; GIBS asks only for credit.' },
    { id: 'aws_terrain', name: 'Open terrain for 3D (AWS Terrain Tiles)', kind: 'terrain',
      url: 'https://s3.amazonaws.com/elevation-tiles-prod/terrarium/{z}/{x}/{y}.png',
      maxLevel: TERRAIN_MAX_LEVEL, avgBytes: 90000, region: 'World',
      credit: 'Terrain Tiles on AWS (Mapzen): SRTM, GMTED, ETOPO1, EU-DEM and others',
      terms: 'AWS Open Data registry: free to download, credit the sources.' },
    { id: 'usgs_topo', name: 'USGS Topo (The National Map)', kind: 'imagery',
      url: 'https://basemap.nationalmap.gov/arcgis/rest/services/USGSTopo/MapServer/tile/{z}/{y}/{x}',
      maxLevel: 16, avgBytes: 30000, region: 'United States',
      bounds: [-179.5, 18.5, -66.5, 71.5],
      credit: 'USGS The National Map, US Topo (public domain)',
      terms: 'Public domain; the service allows tile export, up to 100,000 tiles.' },
    { id: 'ign_plan', name: 'IGN Plan v2, France (Geoplateforme)', kind: 'imagery',
      url: 'https://data.geopf.fr/wmts?SERVICE=WMTS&REQUEST=GetTile&VERSION=1.0.0&LAYER=GEOGRAPHICALGRIDSYSTEMS.PLANIGNV2&STYLE=normal&TILEMATRIXSET=PM&TILEMATRIX={z}&TILEROW={y}&TILECOL={x}&FORMAT=image/png',
      maxLevel: 18, avgBytes: 30000, region: 'France',
      bounds: [-5.3, 41.3, 9.7, 51.15],
      credit: 'IGN France, Geoplateforme, Plan IGN v2 (Etalab Open Licence 2.0)',
      terms: 'Etalab Open Licence 2.0: reuse and copying allowed with credit.' }
  ];

  // Shown in the panel so the owner knows why a layer on the globe is not offered.
  var EXCLUDED = [
    { id: 'osm', name: 'OpenStreetMap tiles (tile.openstreetmap.org, GPS traces)',
      hosts: ['tile.openstreetmap.org', 'gps-tile.openstreetmap.org'],
      why: 'The OSM tile usage policy forbids bulk and offline download of its tiles.' },
    { id: 'opentopomap', name: 'OpenTopoMap, Waymarked Trails and other volunteer servers',
      hosts: ['opentopomap.org', 'waymarkedtrails.org'],
      why: 'Volunteer servers that ask for light use only, so no bulk download.' },
    { id: 'esri', name: 'Esri World Imagery, Streets, Reference layers and World Elevation 3D',
      hosts: ['arcgisonline.com', 'arcgis.com'],
      why: 'Esri\'s terms bar exporting volumes of basemap tiles outside its own apps, and ' +
        'the keyless service has tile export off. Offline imagery is NASA GIBS instead.' },
    { id: 'swisstopo', name: 'swisstopo national map',
      hosts: ['geo.admin.ch'],
      why: 'swisstopo\'s terms send offline use to its download service and ask bots not ' +
        'to mine the map services.' },
    { id: 'ion', name: 'Cesium World Terrain and Google 3D tiles',
      hosts: ['cesium.com', 'googleapis.com'],
      why: 'Their terms do not allow storing the content for offline use. Open terrain from ' +
        'AWS is saved instead.' }
  ];

  var CSS = [
    '.offline-intro, .offline-status, .offline-est, .offline-net { font-size: 10px; margin-top: 6px; }',
    '.offline-row { display: flex; gap: 4px; align-items: center; margin-top: 6px; font-size: 10px; }',
    '.offline-row input[type=number], .offline-row input[type=text] { width: 100%; box-sizing: border-box;',
    '  background: rgba(138,180,248,0.05); border: 1px solid rgba(138,180,248,0.15);',
    '  color: var(--hud-color, #8ab4f8); padding: 3px 5px; font-size: 11px; font-family: inherit; }',
    '.offline-src { display: block; font-size: 10px; margin-top: 3px; }',
    '.offline-src.offline-off { opacity: 0.45; }',
    '.offline-buttons { display: grid; grid-template-columns: 1fr 1fr; gap: 4px; margin: 6px 0 4px; }',
    '.offline-bar { height: 6px; background: rgba(138,180,248,0.12); margin-top: 6px; border-radius: 2px; }',
    '.offline-fill { height: 100%; width: 0; background: #8ab4f8; border-radius: 2px; }',
    '.offline-error { color: #ff8800; }',
    '.offline-ok { color: #4fc3f7; }',
    '.offline-list { margin-top: 6px; max-height: 300px; overflow-y: auto; scrollbar-width: thin; }',
    '.offline-area { border-top: 1px solid rgba(138,180,248,0.15); padding: 4px 0; font-size: 10px; }',
    '.offline-area-buttons { display: grid; grid-template-columns: 1fr 1fr 1fr; gap: 3px; margin-top: 3px; }',
    '.offline-data { margin-top: 4px; color: #ddd; }',
    '.offline-data div { margin-top: 2px; }',
    '.offline-excluded { margin-top: 6px; font-size: 9px; color: #aaa; }',
    '.offline-excluded div { margin-top: 3px; }',
    '.offline-credit { margin-top: 6px; font-size: 9px; color: #888; }'
  ].join('\n');

  // ------------------------------------------------------------ tile math

  function clamp(v, lo, hi) { return Math.max(lo, Math.min(hi, v)); }

  function num(v) { return typeof v === 'number' && isFinite(v); }

  // A box in degrees, or null. A west edge east of the east edge crosses the
  // antimeridian and is kept that way; plan() splits it.
  function normalizeBox(box) {
    if (!box) return null;
    var w = Number(box.west), s = Number(box.south), e = Number(box.east), n = Number(box.north);
    if (!num(w) || !num(s) || !num(e) || !num(n)) return null;
    if (w < -180 || w > 180 || e < -180 || e > 180) return null;
    s = clamp(s, -90, 90); n = clamp(n, -90, 90);
    if (!(n > s) || w === e) return null;
    return { west: w, south: s, east: e, north: n };
  }

  function normalizeZooms(zooms) {
    var lo = 0, hi = 0;
    if (Array.isArray(zooms)) { lo = Number(zooms[0]); hi = Number(zooms[1]); }
    else if (zooms && typeof zooms === 'object') { lo = Number(zooms.min); hi = Number(zooms.max); }
    else { hi = Number(zooms); lo = 0; }
    if (!num(lo)) lo = 0;
    if (!num(hi)) return null;
    lo = clamp(Math.floor(lo), 0, MAX_ZOOM);
    hi = clamp(Math.floor(hi), 0, MAX_ZOOM);
    if (hi < lo) return null;
    return { min: lo, max: hi };
  }

  function lonToX(lon, z) {
    var n = Math.pow(2, z);
    return clamp(Math.floor((lon + 180) / 360 * n), 0, n - 1);
  }

  function latToY(lat, z) {
    var n = Math.pow(2, z);
    var r = clamp(lat, -MAX_LAT, MAX_LAT) * Math.PI / 180;
    var y = (1 - Math.log(Math.tan(r) + 1 / Math.cos(r)) / Math.PI) / 2 * n;
    return clamp(Math.floor(y), 0, n - 1);
  }

  // The tile ranges a box covers at one level: one range, or two across the antimeridian.
  function tileRanges(box, z) {
    var parts = box.west <= box.east ? [[box.west, box.east]] : [[box.west, 180], [-180, box.east]];
    var y0 = latToY(box.north, z), y1 = latToY(box.south, z);
    var out = [];
    parts.forEach(function (p) {
      // An east edge exactly on a tile boundary does not reach into the next tile.
      var x0 = lonToX(p[0], z);
      var x1 = lonToX(p[1] >= 180 ? 180 : p[1] - 1e-9, z);
      if (x1 >= x0) out.push({ z: z, x0: x0, x1: x1, y0: y0, y1: y1 });
    });
    return out;
  }

  function countTiles(box, z) {
    return tileRanges(box, z).reduce(function (sum, r) {
      return sum + (r.x1 - r.x0 + 1) * (r.y1 - r.y0 + 1);
    }, 0);
  }

  // The part of a box inside a source's coverage, or null.
  function clipBox(box, bounds) {
    if (!bounds) return box;
    if (box.west > box.east) {
      // Crosses the antimeridian: no regional source here straddles it, so keep
      // whichever side meets the bounds.
      return clipBox({ west: box.west, south: box.south, east: 180, north: box.north }, bounds) ||
        clipBox({ west: -180, south: box.south, east: box.east, north: box.north }, bounds);
    }
    var w = Math.max(box.west, bounds[0]), s = Math.max(box.south, bounds[1]);
    var e = Math.min(box.east, bounds[2]), n = Math.min(box.north, bounds[3]);
    return e > w && n > s ? { west: w, south: s, east: e, north: n } : null;
  }

  function sourceById(id) {
    for (var i = 0; i < SOURCES.length; i++) if (SOURCES[i].id === id) return SOURCES[i];
    return null;
  }

  function excludedFor(id) {
    var key = String(id).toLowerCase();
    for (var i = 0; i < EXCLUDED.length; i++) {
      var x = EXCLUDED[i];
      if (x.id === key) return x;
      for (var h = 0; h < x.hosts.length; h++) if (key.indexOf(x.hosts[h]) !== -1) return x;
    }
    return null;
  }

  function fmtInt(n) { return String(Math.round(n)).replace(/\B(?=(\d{3})+(?!\d))/g, ','); }

  function fmtBytes(b) {
    if (!num(b) || b <= 0) return '0 MB';
    if (b < 1e6) return Math.max(1, Math.round(b / 1e3)) + ' KB';
    if (b < 1e9) return (b / 1e6 >= 100 ? Math.round(b / 1e6) : (b / 1e6).toFixed(1)) + ' MB';
    return (b / 1e9).toFixed(2) + ' GB';
  }

  // How many tiles and roughly how many bytes a box costs. A source not on the
  // allowed list is never planned: it is listed in excluded with the reason.
  function plan(box, zooms, sources) {
    var b = normalizeBox(box);
    var z = normalizeZooms(zooms);
    var ids = Array.isArray(sources) && sources.length ? sources : SOURCES.map(function (s) { return s.id; });
    var out = { box: b, zooms: z, sources: [], per_source: [], excluded: [], tiles: 0,
      bytes_estimate: 0, max_tiles: MAX_TILES, refused: false, reason: '' };
    var seen = {};
    ids.forEach(function (id) {
      if (seen[id]) return;
      seen[id] = true;
      var src = sourceById(id);
      if (!src) {
        var x = excludedFor(id);
        out.excluded.push({ id: String(id), name: x ? x.name : String(id),
          why: x ? x.why : 'Not on the list of sources whose terms allow offline storage.' });
        return;
      }
      if (!b || !z) return;
      var part = clipBox(b, src.bounds);
      var row = { id: src.id, name: src.name, tiles: 0, bytes_estimate: 0, levels: null, note: '' };
      if (!part) {
        row.note = 'outside its coverage (' + src.region + ')';
      } else {
        var hi = Math.min(z.max, src.maxLevel);
        var lo = Math.min(z.min, hi);
        for (var lvl = lo; lvl <= hi; lvl++) row.tiles += countTiles(part, lvl);
        row.levels = [lo, hi];
        row.bytes_estimate = row.tiles * src.avgBytes;
        if (z.max > src.maxLevel) row.note = 'stops at level ' + src.maxLevel + ', its deepest';
        out.sources.push(src.id);
      }
      out.per_source.push(row);
      out.tiles += row.tiles;
      out.bytes_estimate += row.bytes_estimate;
    });
    if (!b) { out.refused = true; out.reason = 'Pick an area first: USE VIEW takes the box on screen.'; }
    else if (!z) { out.refused = true; out.reason = 'The zoom levels are not valid: the deepest must be 0 to ' + MAX_ZOOM + '.'; }
    else if (!out.tiles) { out.refused = true; out.reason = 'Nothing to save: no chosen source covers this area.'; }
    else if (out.tiles > MAX_TILES) {
      out.refused = true;
      out.reason = 'Too big: ' + fmtInt(out.tiles) + ' tiles, and the cap is ' + fmtInt(MAX_TILES) +
        '. Lower the deepest zoom or take a smaller area.';
    }
    return out;
  }

  function tileUrl(src, z, x, y) {
    return src.url.replace('{z}', z).replace('{x}', x).replace('{y}', y);
  }

  // Every tile URL a plan fetches. Empty for a refused plan.
  function tileUrls(p) {
    var urls = [];
    if (!p || p.refused || !p.box || !p.zooms) return urls;
    p.per_source.forEach(function (row) {
      var src = sourceById(row.id);
      if (!src || !row.levels) return;
      var part = clipBox(p.box, src.bounds);
      if (!part) return;
      for (var lvl = row.levels[0]; lvl <= row.levels[1]; lvl++) {
        tileRanges(part, lvl).forEach(function (r) {
          for (var x = r.x0; x <= r.x1; x++) {
            for (var y = r.y0; y <= r.y1; y++) urls.push(tileUrl(src, lvl, x, y));
          }
        });
      }
    });
    return urls;
  }

  // The key a tile is stored under. Cesium rebuilds a template's query string
  // (it percent-encodes FORMAT=image/png, for one), so both this file and sw.js
  // store and look up tiles by the decoded, sorted query. Keep the two in step.
  function canonicalTileUrl(href) {
    var u;
    try { u = new URL(href); } catch (e) { return String(href); }
    if (!u.search || u.search === '?') return u.origin + u.pathname;
    var parts = u.search.slice(1).split('&').filter(Boolean).map(function (p) {
      try { return decodeURIComponent(p.replace(/\+/g, ' ')); } catch (e) { return p; }
    }).sort();
    return u.origin + u.pathname + '?' + parts.join('&');
  }

  // A level that shows a box a few tiles across: the default deepest zoom.
  function suggestedZoom(box) {
    var b = normalizeBox(box);
    if (!b) return 10;
    var width = b.west <= b.east ? b.east - b.west : b.east + 360 - b.west;
    var level = Math.round(Math.log(360 / Math.max(width, 1e-6)) / Math.LN2) + 2;
    return clamp(level, 2, 16);
  }

  // ------------------------------------------------------------ saved areas

  function readRecords() {
    try {
      var raw = global.localStorage && global.localStorage.getItem(STORE_KEY);
      var list = raw ? JSON.parse(raw) : [];
      return Array.isArray(list) ? list : [];
    } catch (e) { return []; }
  }

  function writeRecords(list) {
    try { if (global.localStorage) global.localStorage.setItem(STORE_KEY, JSON.stringify(list)); }
    catch (e) { /* private window: the caches still hold the tiles */ }
  }

  function cacheStorage() { return global.caches || null; }

  function tellWorker() {
    try {
      var sw = global.navigator && global.navigator.serviceWorker;
      if (sw && sw.controller) sw.controller.postMessage({ type: 'sda-offline-changed' });
    } catch (e) { /* no worker: nothing to tell */ }
  }

  function dataKey(id, what) { return DATA_ORIGIN + encodeURIComponent(id) + '/' + what + '.json'; }

  function list() { return readRecords().slice(); }

  function remove(id) {
    var store = cacheStorage();
    var rest = readRecords().filter(function (r) { return r.id !== id; });
    writeRecords(rest);
    var done = store ? store.delete(CACHE_PREFIX + id) : Promise.resolve(false);
    return Promise.resolve(done).then(function () {
      // The library copy exists only for offline areas; the last one takes it along.
      if (!rest.length && store) return store.delete(LIB_CACHE);
      return null;
    }).catch(function () { return null; }).then(function () {
      tellWorker();
      if (current) current.refresh();
      return true;
    });
  }

  function savedData(id, what) {
    var store = cacheStorage();
    if (!store) return Promise.resolve(null);
    return store.open(CACHE_PREFIX + id).then(function (cache) {
      return cache.match(dataKey(id, what));
    }).then(function (res) {
      return res ? res.json() : null;
    }).catch(function () { return null; });
  }

  // The newest saved satellite catalog, for the globe to start with when the
  // network is gone. Its source says it is a saved copy and when it was saved.
  function savedCatalog() {
    var records = readRecords().filter(function (r) { return r.data && r.data.catalog; });
    records.sort(function (a, b) { return String(b.created).localeCompare(String(a.created)); });
    if (!records.length) return Promise.resolve(null);
    var r = records[0];
    return savedData(r.id, 'catalog').then(function (data) {
      if (!data || !Array.isArray(data.satellites)) return null;
      data.source = 'offline copy saved ' + String(r.created).slice(0, 10);
      // The reply is kept as the server gave it, and one saved in a server's first minute
      // says its download is still out. Nothing is on its way to a saved copy.
      data.settling = false;
      return data;
    });
  }

  // ------------------------------------------------------------ download

  var running = null;

  function cancel() {
    if (!running) return false;
    running.cancelled = true;
    running.controllers.forEach(function (c) { try { c.abort(); } catch (e) { /* gone */ } });
    return true;
  }

  function freeSpace() {
    var st = global.navigator && global.navigator.storage;
    if (!st || typeof st.estimate !== 'function') return Promise.resolve(null);
    return st.estimate().then(function (e) {
      return num(e.quota) && num(e.usage) ? Math.max(0, e.quota - e.usage) : null;
    }).catch(function () { return null; });
  }

  function askPersist() {
    var st = global.navigator && global.navigator.storage;
    if (!st || typeof st.persist !== 'function') return Promise.resolve(false);
    return st.persist().then(function (v) { return !!v; }).catch(function () { return false; });
  }

  function fetchTile(url, controllers) {
    var ctl = typeof AbortController === 'function' ? new AbortController() : null;
    if (ctl) controllers.push(ctl);
    var opts = { mode: 'cors', credentials: 'omit' };
    if (ctl) opts.signal = ctl.signal;
    function done() { if (ctl) { var at = controllers.indexOf(ctl); if (at >= 0) controllers.splice(at, 1); } }
    return global.fetch(url, opts).then(function (res) {
      done();
      return res;
    }, function (err) { done(); throw err; });
  }

  // Store one fetched tile under its canonical key. Resolves with its size.
  function storeTile(cache, url, res) {
    return res.arrayBuffer().then(function (buf) {
      var headers = {};
      var type = res.headers && res.headers.get ? res.headers.get('Content-Type') : null;
      if (type) headers['Content-Type'] = type;
      return cache.put(canonicalTileUrl(url), new Response(buf, { status: 200, headers: headers }))
        .then(function () { return buf.byteLength || 0; });
    });
  }

  function apiJson(api, path, opts) {
    return global.fetch(api + path, opts).then(function (res) {
      if (!res.ok) {
        return res.json().then(function (j) { throw new Error((j && j.detail) || ('HTTP ' + res.status)); },
          function () { throw new Error('HTTP ' + res.status); });
      }
      return res.json();
    });
  }

  function putJson(cache, id, what, value) {
    return cache.put(dataKey(id, what), new Response(JSON.stringify(value),
      { status: 200, headers: { 'Content-Type': 'application/json' } }));
  }

  function centreOf(b) {
    var east = b.west <= b.east ? b.east : b.east + 360;
    var lon = (b.west + east) / 2;
    if (lon > 180) lon -= 360;
    return { lat: (b.south + b.north) / 2, lon: lon };
  }

  // The app's own answers for the box. Each one that fails leaves a sentence in
  // notes; none of them stops the area from being saved.
  function saveAnswers(cache, id, p, opts) {
    var api = String(opts.api || '').replace(/\/+$/, '');
    var b = p.box;
    var data = { peaks: 0, forecast: '', passes: 0, catalog: 0 };
    var notes = [];
    var c = centreOf(b);
    var bbox = [b.west, b.south, b.east, b.north].map(function (v) { return v.toFixed(5); }).join(',');
    var top = null;
    return apiJson(api, '/api/peaks?bbox=' + bbox + '&limit=200').then(function (j) {
      var peaks = (j && j.peaks) || [];
      data.peaks = peaks.length;
      top = peaks[0] || null;
      return putJson(cache, id, 'peaks', j);
    }).catch(function (e) {
      notes.push('Peaks not saved: ' + e.message);
    }).then(function () {
      var q = top
        ? 'lat=' + top.lat + '&lon=' + top.lon + (num(top.elev_m) ? '&elev_m=' + top.elev_m : '') +
          (num(top.prom_m) ? '&prom_m=' + top.prom_m : '') + '&name=' + encodeURIComponent(top.name || '')
        : 'lat=' + c.lat.toFixed(5) + '&lon=' + c.lon.toFixed(5) + '&name=' + encodeURIComponent('Area centre');
      return apiJson(api, '/api/summit/conditions?' + q + '&days=16').then(function (j) {
        data.forecast = (j && j.name) || 'area centre';
        return putJson(cache, id, 'forecast', j);
      });
    }).catch(function (e) {
      notes.push('Forecast not saved: ' + e.message);
    }).then(function () {
      var ids = (opts.passIds && opts.passIds.length ? opts.passIds : DEFAULT_PASS_IDS).slice(0, 10);
      var found = [];
      var names = [];
      // One call per object, so one missing from the catalog does not sink the rest.
      return ids.reduce(function (chain, nid) {
        return chain.then(function () {
          return apiJson(api, '/passes', { method: 'POST', headers: { 'Content-Type': 'application/json' },
            body: JSON.stringify({ observer: { name: 'offline area', latitude_deg: c.lat, longitude_deg: c.lon },
              norad_id: nid, hours: PASS_HOURS }) })
            .then(function (j) { found = found.concat((j && j.passes) || []); })
            .catch(function (e) { names.push(nid + ' (' + e.message + ')'); });
        });
      }, Promise.resolve()).then(function () {
        found.sort(function (a, b2) { return String(a.rise_time).localeCompare(String(b2.rise_time)); });
        data.passes = found.length;
        if (names.length) notes.push('No passes for ' + names.join(', ') + '.');
        return putJson(cache, id, 'passes', { observer: c, hours: PASS_HOURS, passes: found,
          saved: new Date().toISOString() });
      });
    }).catch(function (e) {
      notes.push('Passes not saved: ' + e.message);
    }).then(function () {
      return apiJson(api, '/api/tles').then(function (j) {
        data.catalog = ((j && j.satellites) || []).length;
        return putJson(cache, id, 'catalog', j);
      });
    }).catch(function (e) {
      notes.push('Satellite catalog not saved: ' + e.message);
    }).then(function () { return { data: data, notes: notes }; });
  }

  // The pinned CDN files this page has loaded, so the globe can start offline.
  function saveLibraries() {
    var store = cacheStorage();
    if (!store) return Promise.resolve(0);
    var urls = LIB_FILES.slice();
    try {
      var perf = global.performance;
      var entries = perf && perf.getEntriesByType ? perf.getEntriesByType('resource') : [];
      entries.forEach(function (e) {
        var name = String(e.name || '');
        if (LIB_PREFIXES.some(function (p) { return name.indexOf(p) === 0; }) && urls.indexOf(name) < 0) {
          urls.push(name);
        }
      });
    } catch (e) { /* no resource timing: the main files only */ }
    return store.open(LIB_CACHE).then(function (cache) {
      var saved = 0;
      return Promise.all(urls.map(function (u) {
        return cache.match(u).then(function (hit) {
          if (hit) { saved++; return null; }
          return global.fetch(u, { mode: 'cors', credentials: 'omit' }).then(function (res) {
            if (!res.ok) return null;
            saved++;
            return cache.put(u, res);
          });
        }).catch(function () { return null; });
      })).then(function () { return saved; });
    }).catch(function () { return 0; });
  }

  function newId() {
    return 'a' + Date.now().toString(36) + Math.floor(Math.random() * 1296).toString(36);
  }

  // Fetch every tile of a plan, four at a time, into sda-offline-<id>, then the
  // app's answers and the libraries. Cancel discards the partial area.
  function download(p, opts) {
    opts = opts || {};
    var store = cacheStorage();
    if (!p || p.refused) return Promise.reject(new Error((p && p.reason) || 'No plan to download.'));
    if (!store) return Promise.reject(new Error('This browser has no Cache Storage here (it needs https or localhost), so nothing can be saved.'));
    if (running) return Promise.reject(new Error('A download is already running.'));
    var urls = tileUrls(p);
    if (!urls.length) return Promise.reject(new Error('Nothing to save.'));
    if (urls.length > MAX_TILES) return Promise.reject(new Error('Too big: the cap is ' + fmtInt(MAX_TILES) + ' tiles.'));
    var id = opts.id || newId();
    var job = { id: id, cancelled: false, controllers: [], done: 0, saved: 0, missing: 0, failed: 0, bytes: 0 };
    running = job;
    var progress = typeof opts.onProgress === 'function' ? opts.onProgress : function () {};
    var cache = null;
    var persisted = false;

    function finish() { if (running === job) running = null; }

    return freeSpace().then(function (free) {
      if (free !== null && p.bytes_estimate > free * 0.9) {
        throw new Error('This needs about ' + fmtBytes(p.bytes_estimate) + ' and the browser offers ' +
          fmtBytes(free) + ' here. Take a smaller area or fewer zoom levels.');
      }
      return askPersist();
    }).then(function (ok) {
      persisted = ok;
      return store.open(CACHE_PREFIX + id);
    }).then(function (c) {
      cache = c;
      var next = 0;
      function worker() {
        if (job.cancelled || next >= urls.length) return Promise.resolve();
        var url = urls[next++];
        function attempt(left) {
          return fetchTile(url, job.controllers).then(function (res) {
            if (res.status === 404) { job.missing++; return null; }
            if (!res.ok) throw new Error('HTTP ' + res.status);
            return storeTile(cache, url, res).then(function (n) { job.saved++; job.bytes += n; });
          }).catch(function (e) {
            if (job.cancelled) return null;
            if (left > 0) return attempt(left - 1);
            job.failed++;
            return null;
          });
        }
        return attempt(1).then(function () {
          job.done++;
          progress({ done: job.done, total: urls.length, bytes: job.bytes, failed: job.failed });
          return worker();
        });
      }
      var pool = [];
      for (var i = 0; i < CONCURRENCY; i++) pool.push(worker());
      return Promise.all(pool);
    }).then(function () {
      if (job.cancelled) {
        return store.delete(CACHE_PREFIX + id).then(function () {
          throw new Error('Cancelled. The partial area was discarded.');
        });
      }
      if (!job.saved) {
        return store.delete(CACHE_PREFIX + id).then(function () {
          throw new Error('No tile could be fetched (' + job.failed + ' failed). Check the network and try again.');
        });
      }
      if (opts.isStatic) return { data: { peaks: 0, forecast: '', passes: 0, catalog: 0 },
        notes: ['The static demo has no server, so only map tiles were saved.'] };
      return saveAnswers(cache, id, p, opts);
    }).then(function (answers) {
      return saveLibraries().then(function (libs) {
        var c = centreOf(p.box);
        var record = {
          id: id,
          name: String(opts.name || '').trim() || ('Area ' + c.lat.toFixed(2) + ', ' + c.lon.toFixed(2)),
          box: p.box, zooms: p.zooms, sources: p.sources.slice(),
          tiles_planned: urls.length, tiles_saved: job.saved, tiles_missing: job.missing,
          tiles_failed: job.failed, bytes: job.bytes, libraries: libs, persisted: persisted,
          created: new Date().toISOString(), data: answers.data, notes: answers.notes
        };
        var all = readRecords().filter(function (r) { return r.id !== id; });
        all.push(record);
        writeRecords(all);
        tellWorker();
        finish();
        if (current) current.refresh();
        return record;
      });
    }).catch(function (e) {
      finish();
      throw e;
    });
  }

  // ------------------------------------------------------------ open terrain

  // Bilinear heights for a sub-square of a decoded Terrarium tile. rgba is the
  // tile's pixels (size x size), sub {x, y, w} the square in tile fractions, and
  // the result has samples x samples heights, north row first, in metres.
  function terrariumHeights(rgba, size, sub, samples) {
    var out = new Float32Array(samples * samples);
    function h(px, py) {
      var i = (py * size + px) * 4;
      return rgba[i] * 256 + rgba[i + 1] + rgba[i + 2] / 256 - 32768;
    }
    var last = size - 1;
    for (var r = 0; r < samples; r++) {
      var fy = (sub.y + sub.w * r / (samples - 1)) * last;
      var y0 = Math.floor(fy), y1 = Math.min(last, y0 + 1), ty = fy - y0;
      for (var c = 0; c < samples; c++) {
        var fx = (sub.x + sub.w * c / (samples - 1)) * last;
        var x0 = Math.floor(fx), x1 = Math.min(last, x0 + 1), tx = fx - x0;
        var top = h(x0, y0) * (1 - tx) + h(x1, y0) * tx;
        var bot = h(x0, y1) * (1 - tx) + h(x1, y1) * tx;
        out[r * samples + c] = top * (1 - ty) + bot * ty;
      }
    }
    return out;
  }

  var tileMemo = { keys: [], map: {} };

  function decodeTile(z, x, y) {
    var key = z + '/' + x + '/' + y;
    if (tileMemo.map[key]) return tileMemo.map[key];
    var src = sourceById('aws_terrain');
    var url = tileUrl(src, z, x, y);
    var promise = global.fetch(url, { mode: 'cors', credentials: 'omit' }).then(function (res) {
      if (!res.ok) throw new Error('HTTP ' + res.status);
      return res.blob();
    }).then(function (blob) {
      return global.createImageBitmap(blob);
    }).then(function (bmp) {
      var canvas = typeof OffscreenCanvas === 'function' ? new OffscreenCanvas(bmp.width, bmp.height)
        : global.document.createElement('canvas');
      canvas.width = bmp.width; canvas.height = bmp.height;
      var g = canvas.getContext('2d');
      g.drawImage(bmp, 0, 0);
      return { size: bmp.width, rgba: g.getImageData(0, 0, bmp.width, bmp.height).data };
    });
    promise.catch(function () { delete tileMemo.map[key]; });
    tileMemo.map[key] = promise;
    tileMemo.keys.push(key);
    while (tileMemo.keys.length > 48) delete tileMemo.map[tileMemo.keys.shift()];
    return promise;
  }

  // Heights for one terrain tile. Deeper than level 15, or where a tile is not
  // there (offline, outside every saved area), the nearest ancestor is sampled
  // instead; with none at all the tile is flat at sea level.
  function terrainHeights(x, y, level) {
    function attempt(z) {
      var d = level - z;
      var n = Math.pow(2, d);
      var ax = Math.floor(x / n), ay = Math.floor(y / n);
      var sub = { x: (x - ax * n) / n, y: (y - ay * n) / n, w: 1 / n };
      return decodeTile(z, ax, ay).then(function (img) {
        return terrariumHeights(img.rgba, img.size, sub, TERRAIN_SAMPLES);
      }, function () {
        if (z > 0 && d < 8) return attempt(z - 1);
        return new Float32Array(TERRAIN_SAMPLES * TERRAIN_SAMPLES);
      });
    }
    return attempt(Math.min(level, TERRAIN_MAX_LEVEL));
  }

  function openTerrainProvider(C) {
    return new C.CustomHeightmapTerrainProvider({
      width: TERRAIN_SAMPLES,
      height: TERRAIN_SAMPLES,
      tilingScheme: new C.WebMercatorTilingScheme(),
      callback: function (x, y, level) { return terrainHeights(x, y, level); },
      credit: new C.Credit(sourceById('aws_terrain').credit)
    });
  }

  // ------------------------------------------------------------ panel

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

  function describeBox(b) {
    if (!b) return 'No area yet: frame it on the globe, then USE VIEW.';
    var width = b.west <= b.east ? b.east - b.west : b.east + 360 - b.west;
    var midLat = (b.south + b.north) / 2;
    var km = function (deg, lat) { return deg * 111.32 * Math.cos(lat * Math.PI / 180); };
    return 'Area ' + Math.round(km(width, midLat)) + ' x ' + Math.round((b.north - b.south) * 111.32) +
      ' km, ' + b.south.toFixed(3) + ' to ' + b.north.toFixed(3) + ' N, ' + b.west.toFixed(3) +
      ' to ' + b.east.toFixed(3) + ' E';
  }

  function areaRows(r) {
    var rows = [
      ['MEANING', 'An area saved for offline use on this device'],
      ['SAVED', String(r.created || '').replace('T', ' ').slice(0, 16) + ' UTC'],
      ['TILES', fmtInt(r.tiles_saved || 0) + ' of ' + fmtInt(r.tiles_planned || 0) +
        (r.tiles_failed ? ', ' + r.tiles_failed + ' failed' : '')],
      ['SIZE', fmtBytes(r.bytes || 0)],
      ['ZOOM', r.zooms ? r.zooms.min + ' to ' + r.zooms.max : '?'],
      ['SOURCES', (r.sources || []).map(function (id) {
        var s = sourceById(id); return s ? s.name : id; }).join('; ')]
    ];
    if (r.data) {
      rows.push(['SAVED DATA', r.data.peaks + ' peaks, ' + r.data.passes + ' passes, ' +
        (r.data.forecast ? 'forecast for ' + r.data.forecast : 'no forecast') + ', ' +
        r.data.catalog + ' satellites']);
    }
    return rows;
  }

  function createModule(ctx) {
    var C = global.Cesium;
    var viewer = ctx.viewer;
    var api = String(ctx.api || '').replace(/\/+$/, '');
    var m = { box: null, entities: {}, terrainOn: false, oldTerrain: null, open: {} };
    injectStyle();

    var panel = el('div', 'panel collapsed offline');
    var title = el('h3', '', 'OFFLINE AREAS');
    panel.appendChild(title);
    var body = el('div', 'panel-body');
    panel.appendChild(body);
    ctx.mount.appendChild(panel);

    var net = el('div', 'offline-net', '');
    net.setAttribute('role', 'status');
    body.appendChild(net);
    body.appendChild(el('div', 'offline-intro',
      'Save the map, open 3D terrain, peaks, the summit forecast, a week of passes and the ' +
      'satellite catalog for an area, and use them with no network. Only sources whose terms ' +
      'allow it are offered; the size is estimated before anything is fetched.'));

    var buttons = el('div', 'offline-buttons');
    var viewBtn = el('button', 'mode-btn', 'USE VIEW');
    var terrainBtn = el('button', 'mode-btn', 'OPEN TERRAIN');
    terrainBtn.title = '3D terrain from AWS Terrain Tiles, which can be saved; the poles past 85 degrees are not drawn while it is on';
    buttons.appendChild(viewBtn);
    buttons.appendChild(terrainBtn);
    body.appendChild(buttons);
    var boxInfo = el('div', 'offline-status', describeBox(null));
    body.appendChild(boxInfo);

    var zoomRow = el('div', 'offline-row');
    zoomRow.appendChild(el('span', '', 'Zoom levels'));
    var zMin = el('input');
    zMin.type = 'number'; zMin.min = '0'; zMin.max = String(MAX_ZOOM); zMin.value = '0';
    zMin.setAttribute('aria-label', 'Shallowest zoom level');
    var zMax = el('input');
    zMax.type = 'number'; zMax.min = '0'; zMax.max = String(MAX_ZOOM); zMax.value = '12';
    zMax.setAttribute('aria-label', 'Deepest zoom level');
    zoomRow.appendChild(zMin);
    zoomRow.appendChild(el('span', '', 'to'));
    zoomRow.appendChild(zMax);
    body.appendChild(zoomRow);

    var srcBoxes = {};
    var srcLabels = {};
    SOURCES.forEach(function (s) {
      var label = el('label', 'offline-src');
      var cb = el('input');
      cb.type = 'checkbox';
      cb.checked = s.id === 'gibs_bluemarble' || s.id === 'aws_terrain' || s.id === 'usgs_topo' || s.id === 'ign_plan';
      label.appendChild(cb);
      label.appendChild(global.document.createTextNode(' ' + s.name + ' (' + s.region + ', to level ' + s.maxLevel + ')'));
      label.title = s.terms;
      srcBoxes[s.id] = cb;
      srcLabels[s.id] = label;
      body.appendChild(label);
      cb.addEventListener('change', update);
    });

    var nameRow = el('div', 'offline-row');
    var nameIn = el('input');
    nameIn.type = 'text'; nameIn.maxLength = 60; nameIn.placeholder = 'Name, e.g. Chamonix trip';
    nameIn.setAttribute('aria-label', 'Name for the saved area');
    nameRow.appendChild(nameIn);
    body.appendChild(nameRow);
    var passRow = el('div', 'offline-row');
    passRow.appendChild(el('span', '', 'Passes for'));
    var passIn = el('input');
    passIn.type = 'text'; passIn.value = DEFAULT_PASS_IDS.join(', ');
    passIn.title = 'NORAD ids whose passes over the middle of the area are saved, a week ahead';
    passIn.setAttribute('aria-label', 'NORAD ids for saved passes');
    passRow.appendChild(passIn);
    if (!ctx.isStatic) body.appendChild(passRow);

    var est = el('div', 'offline-est', '');
    est.setAttribute('role', 'status');
    body.appendChild(est);
    var actions = el('div', 'offline-buttons');
    var goBtn = el('button', 'mode-btn', 'DOWNLOAD');
    var stopBtn = el('button', 'mode-btn', 'CANCEL');
    stopBtn.disabled = true;
    actions.appendChild(goBtn);
    actions.appendChild(stopBtn);
    body.appendChild(actions);
    var bar = el('div', 'offline-bar');
    var fill = el('div', 'offline-fill');
    bar.appendChild(fill);
    body.appendChild(bar);
    var status = el('div', 'offline-status', '');
    status.setAttribute('role', 'status');
    body.appendChild(status);
    var listEl = el('div', 'offline-list');
    body.appendChild(listEl);

    var excl = el('div', 'offline-excluded');
    excl.appendChild(el('div', '', 'Not offered for offline use:'));
    EXCLUDED.forEach(function (x) { excl.appendChild(el('div', '', x.name + ': ' + x.why)); });
    body.appendChild(excl);
    body.appendChild(el('div', 'offline-credit', 'Sources: ' + SOURCES.map(function (s) {
      return s.credit; }).join('; ') + '. Imagery provided by services from NASA\'s Global ' +
      'Imagery Browse Services (GIBS), part of NASA\'s ESDIS.'));

    var source = null;
    if (C && C.CustomDataSource && viewer && viewer.dataSources) {
      source = new C.CustomDataSource('Offline areas');
      viewer.dataSources.add(source);
    }
    var entities = source ? source.entities : (viewer && viewer.entities);

    function say(text, kind) {
      status.className = 'offline-status' + (kind === 'bad' ? ' offline-error' : kind === 'ok' ? ' offline-ok' : '');
      status.textContent = text;
    }

    function chosen() {
      return SOURCES.filter(function (s) { return srcBoxes[s.id].checked; }).map(function (s) { return s.id; });
    }

    function currentPlan() {
      return plan(m.box, { min: Number(zMin.value), max: Number(zMax.value) }, chosen());
    }

    function update() {
      var p = currentPlan();
      SOURCES.forEach(function (s) {
        var inside = !m.box || !!clipBox(normalizeBox(m.box) || m.box, s.bounds);
        srcLabels[s.id].className = 'offline-src' + (inside ? '' : ' offline-off');
      });
      if (!m.box) { est.className = 'offline-est'; est.textContent = p.reason; goBtn.disabled = true; return p; }
      var parts = p.per_source.filter(function (r) { return r.tiles || r.note; }).map(function (r) {
        return r.name + ': ' + (r.tiles ? fmtInt(r.tiles) + ' tiles' : '0') + (r.note ? ' (' + r.note + ')' : '');
      });
      est.className = 'offline-est' + (p.refused ? ' offline-error' : '');
      est.textContent = (p.refused ? p.reason : fmtInt(p.tiles) + ' tiles, about ' +
        fmtBytes(p.bytes_estimate) + ' (an estimate; the real size shows once saved).') +
        (parts.length ? ' ' + parts.join('. ') + '.' : '');
      goBtn.disabled = p.refused || !!running;
      return p;
    }

    function useView() {
      var rect = null;
      try { rect = viewer.camera.computeViewRectangle(); } catch (e) { rect = null; }
      if (!rect) { say('The view shows space, not the ground: zoom in on the area first.', 'bad'); return null; }
      var d = 180 / Math.PI;
      m.box = normalizeBox({ west: rect.west * d, south: rect.south * d, east: rect.east * d, north: rect.north * d });
      boxInfo.textContent = describeBox(m.box);
      if (m.box) zMax.value = String(suggestedZoom(m.box));
      say('');
      update();
      return m.box;
    }

    function setBox(b) {
      m.box = normalizeBox(b);
      boxInfo.textContent = describeBox(m.box);
      update();
      return m.box;
    }

    function passIds() {
      return String(passIn.value || '').split(/[^0-9]+/).map(function (s) { return parseInt(s, 10); })
        .filter(function (n) { return n > 0; });
    }

    function start() {
      var p = update();
      if (p.refused) { say(p.reason, 'bad'); return Promise.resolve(null); }
      goBtn.disabled = true;
      stopBtn.disabled = false;
      fill.style.width = '0%';
      say('Saving ' + fmtInt(p.tiles) + ' tiles, four at a time...');
      return download(p, { name: nameIn.value, api: api, isStatic: !!ctx.isStatic, passIds: passIds(),
        onProgress: function (s) {
          fill.style.width = (100 * s.done / s.total).toFixed(1) + '%';
          say(fmtInt(s.done) + ' of ' + fmtInt(s.total) + ' tiles, ' + fmtBytes(s.bytes) +
            (s.failed ? ', ' + s.failed + ' failed' : ''));
        } }).then(function (r) {
        stopBtn.disabled = true;
        update();
        say('Saved "' + r.name + '": ' + fmtInt(r.tiles_saved) + ' tiles, ' + fmtBytes(r.bytes) +
          (r.tiles_failed ? ', ' + r.tiles_failed + ' could not be fetched' : '') + '.' +
          (r.notes.length ? ' ' + r.notes.join(' ') : '') +
          (r.persisted ? '' : ' The browser may clear it when space runs low.'), r.notes.length ? '' : 'ok');
        return r;
      }, function (e) {
        stopBtn.disabled = true;
        fill.style.width = '0%';
        update();
        say(e.message, 'bad');
        return null;
      });
    }

    function drawArea(r) {
      if (!C || !entities || !r.box || m.entities[r.id]) return;
      var b = r.box;
      var east = b.west <= b.east ? b.east : b.east + 360;
      var ring = [[b.west, b.north], [east, b.north], [east, b.south], [b.west, b.south], [b.west, b.north]]
        .map(function (pt) { return C.Cartesian3.fromDegrees(pt[0] > 180 ? pt[0] - 360 : pt[0], pt[1], 60); });
      var colour = C.Color.fromCssColorString('#4fc3f7');
      try {
        m.entities[r.id] = entities.add({
          name: 'Offline area: ' + r.name,
          polyline: {
            positions: new C.CallbackProperty(function () { return ring; }, false),
            width: 2,
            arcType: C.ArcType ? C.ArcType.RHUMB : undefined,
            material: C.PolylineDashMaterialProperty
              ? new C.PolylineDashMaterialProperty({ color: colour.withAlpha(0.9), dashLength: 12 })
              : colour.withAlpha(0.9),
            depthFailMaterial: colour.withAlpha(0.4)
          },
          properties: { type: 'offline area', detail_rows: areaRows(r) }
        });
      } catch (e) { m.entities[r.id] = null; }
    }

    function flyTo(r) {
      if (!C || !viewer || !r.box || !C.Rectangle) return;
      try {
        viewer.camera.flyTo({ destination: C.Rectangle.fromDegrees(r.box.west, r.box.south, r.box.east, r.box.north) });
      } catch (e) { /* camera busy */ }
    }

    function dataBlock(r, holder) {
      holder.textContent = 'Reading the saved copy...';
      Promise.all([savedData(r.id, 'forecast'), savedData(r.id, 'passes'), savedData(r.id, 'peaks')])
        .then(function (got) {
          holder.textContent = '';
          var saved = 'Saved ' + String(r.created).slice(0, 16).replace('T', ' ') + ' UTC; it may be out of date.';
          holder.appendChild(el('div', '', saved));
          var f = got[0];
          if (f && Array.isArray(f.days)) {
            holder.appendChild(el('div', '', 'Forecast for ' + f.name + ':'));
            f.days.slice(0, 16).forEach(function (d) {
              holder.appendChild(el('div', '', '  ' + d.date + '  ' + (d.verdict || 'trend') +
                (d.top_reason ? '  ' + d.top_reason : '')));
            });
          } else holder.appendChild(el('div', '', 'No forecast saved.'));
          var ps = got[1];
          if (ps && Array.isArray(ps.passes) && ps.passes.length) {
            holder.appendChild(el('div', '', 'Passes over the middle of the area (UTC):'));
            ps.passes.slice(0, 20).forEach(function (q) {
              holder.appendChild(el('div', '', '  ' + String(q.rise_time).slice(0, 16).replace('T', ' ') + '  ' +
                q.satellite_name + '  max ' + Math.round(q.max_elevation_deg) + ' deg' +
                (q.visible ? ', visible' : '')));
            });
          } else holder.appendChild(el('div', '', 'No passes saved.'));
          var pk = got[2];
          if (pk && Array.isArray(pk.peaks) && pk.peaks.length) {
            holder.appendChild(el('div', '', pk.peaks.length + ' peaks saved; the highest:'));
            pk.peaks.slice().sort(function (a, b2) { return (b2.elev_m || 0) - (a.elev_m || 0); })
              .slice(0, 8).forEach(function (q) {
                holder.appendChild(el('div', '', '  ' + (q.name || 'unnamed summit') + '  ' +
                  (num(q.elev_m) ? Math.round(q.elev_m) + ' m' : '')));
              });
          } else holder.appendChild(el('div', '', 'No peaks saved.'));
          (r.notes || []).forEach(function (n) { holder.appendChild(el('div', 'offline-error', n)); });
        });
    }

    function renderList() {
      listEl.textContent = '';
      var records = readRecords();
      if (!records.length) { listEl.appendChild(el('div', 'offline-area', 'No saved areas yet.')); }
      records.forEach(function (r) {
        var row = el('div', 'offline-area');
        row.appendChild(el('div', '', r.name + ': ' + fmtInt(r.tiles_saved || 0) + ' tiles, ' +
          fmtBytes(r.bytes || 0) + ', saved ' + String(r.created || '').slice(0, 10)));
        var bt = el('div', 'offline-area-buttons');
        var fly = el('button', 'mode-btn', 'FLY TO');
        var data = el('button', 'mode-btn', 'DATA');
        var del = el('button', 'mode-btn', 'DELETE');
        bt.appendChild(fly); bt.appendChild(data); bt.appendChild(del);
        row.appendChild(bt);
        var holder = el('div', 'offline-data');
        row.appendChild(holder);
        fly.addEventListener('click', function () { flyTo(r); });
        data.addEventListener('click', function () {
          m.open[r.id] = !m.open[r.id];
          if (m.open[r.id]) dataBlock(r, holder); else holder.textContent = '';
        });
        del.addEventListener('click', function () {
          if (m.entities[r.id] && entities) { try { entities.remove(m.entities[r.id]); } catch (e) { /* gone */ } }
          delete m.entities[r.id];
          remove(r.id).then(function () { say('Deleted "' + r.name + '".'); });
        });
        listEl.appendChild(row);
        drawArea(r);
      });
    }

    // Records whose cache the browser has cleared are dropped with a sentence.
    function reconcile() {
      var store = cacheStorage();
      if (!store || typeof store.keys !== 'function') return Promise.resolve();
      return store.keys().then(function (keys) {
        var records = readRecords();
        var kept = records.filter(function (r) { return keys.indexOf(CACHE_PREFIX + r.id) >= 0; });
        if (kept.length !== records.length) {
          writeRecords(kept);
          say((records.length - kept.length) + ' saved area(s) were cleared by the browser to free space.', 'bad');
        }
      }).catch(function () { /* no caches: nothing to reconcile */ });
    }

    function showNet() {
      var online = !(global.navigator && global.navigator.onLine === false);
      net.className = 'offline-net' + (online ? '' : ' offline-error');
      net.textContent = online ? 'Network: online.' :
        'OFFLINE: the globe draws from saved areas; live layers wait for the network.';
    }

    function setOpenTerrain(on) {
      if (!C || !viewer || !C.CustomHeightmapTerrainProvider || !C.WebMercatorTilingScheme) {
        say('Open terrain needs Cesium 1.86 or newer.', 'bad');
        return false;
      }
      on = !!on;
      if (on === m.terrainOn) return m.terrainOn;
      try {
        if (on) {
          m.oldTerrain = viewer.terrainProvider;
          viewer.terrainProvider = openTerrainProvider(C);
          say('Open terrain on: AWS Terrain Tiles, from saved areas when offline.', 'ok');
        } else {
          viewer.terrainProvider = m.oldTerrain || new C.EllipsoidTerrainProvider();
          m.oldTerrain = null;
          say('Open terrain off.');
        }
        m.terrainOn = on;
      } catch (e) {
        say('Open terrain could not start: ' + e.message, 'bad');
      }
      terrainBtn.classList.toggle('active', m.terrainOn);
      return m.terrainOn;
    }

    viewBtn.addEventListener('click', useView);
    goBtn.addEventListener('click', start);
    stopBtn.addEventListener('click', function () { if (cancel()) say('Cancelling...'); });
    terrainBtn.addEventListener('click', function () { setOpenTerrain(!m.terrainOn); });
    zMin.addEventListener('input', update);
    zMax.addEventListener('input', update);
    if (global.addEventListener) {
      global.addEventListener('online', showNet);
      global.addEventListener('offline', showNet);
    }
    showNet();
    update();
    renderList();
    reconcile().then(renderList);

    return {
      refresh: renderList,
      useView: useView,
      setBox: setBox,
      start: start,
      setOpenTerrain: setOpenTerrain,
      estimate: function () { return est.textContent; },
      status: function () { return status.textContent; },
      panel: panel
    };
  }

  var current = null;

  function init(ctx) {
    try {
      if (!ctx || !ctx.mount || !global.document) return false;
      current = createModule(ctx);
      return true;
    } catch (e) {
      if (global.console && console.warn) console.warn('offline areas failed to start: ' + (e && e.message));
      return false;
    }
  }

  function call(name) {
    return function (a) { return current && current[name] ? current[name](a) : undefined; };
  }

  global.SDAOffline = {
    init: init,
    plan: plan,
    download: download,
    cancel: cancel,
    list: list,
    remove: remove,
    savedData: savedData,
    savedCatalog: savedCatalog,
    setOpenTerrain: call('setOpenTerrain'),
    useView: call('useView'),
    setBox: call('setBox'),
    start: call('start'),
    estimate: call('estimate'),
    status: call('status'),
    tileUrls: tileUrls,
    tileRanges: tileRanges,
    countTiles: countTiles,
    canonicalTileUrl: canonicalTileUrl,
    terrariumHeights: terrariumHeights,
    suggestedZoom: suggestedZoom,
    describeBox: describeBox,
    areaRows: areaRows,
    SOURCES: SOURCES,
    EXCLUDED: EXCLUDED,
    MAX_TILES: MAX_TILES,
    CONCURRENCY: CONCURRENCY,
    CACHE_PREFIX: CACHE_PREFIX,
    LIB_CACHE: LIB_CACHE,
    LIB_PREFIXES: LIB_PREFIXES
  };
})(typeof window !== 'undefined' ? window : this);
