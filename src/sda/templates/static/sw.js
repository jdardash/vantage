// Service worker for the WorldView globe: the live app and the static demo.
//
// PWA setup adapted from satvis (https://github.com/Flowm/satvis, MIT license),
// which ships the same idea: precache the app shell and its bundled data, and
// leave every third-party request alone.
//
// Where it runs:
//   - Live: GET /sw.js (src/sda/routes/worldview.py) serves this file from the
//     origin root, so its scope is / and covers /worldview. The route stamps a
//     hash of the static tree onto CACHE_VERSION, so any changed asset makes a
//     new worker that drops the old cache, and sets GLOBE_PAGE to ./worldview.
//   - Demo: scripts/build_static_demo.py copies this file next to index.html,
//     unchanged, so the scope is the demo root and the globe is index.html.
//
// What it caches, and what it never touches:
//   - Only same-origin GET requests are handled. Cesium, satellite.js, Plotly
//     and the basemap tiles come from CDNs, NASA and Esri; those requests never
//     reach respondWith, so nothing cross-origin is stored. The one exception
//     is offline areas, below: saved tiles and the pinned libraries.
//   - /api/, /ws/, /mcp and /sw.js go to the network only and are never
//     stored: live data must be fresh, and /api/config and /api/assistant/*
//     can carry keys. Nothing outside the static tree and the pages is ever
//     written to the cache, and no response is written that was asked for
//     with credentials or a key in the query, or that says no-store or private.
//   - Pages (HTML) are network first, with the cached copy as the fallback
//     when the network is down or slower than NETWORK_TIMEOUT_MS.
//   - Scripts and styles follow the page that asks for them, so one page never
//     runs two versions. A page from this worker's cache gets every module
//     from that cache, or nothing. A page from the network gets them from the
//     network; the cached copy may stand in (slow or gone) only when the page
//     said, in X-SDA-Build, that it is the version cached here. A page the
//     worker does not know gets the network alone. The cache is filled when
//     the worker installs and is kept while a page drawn from it is open.
//   - Icons, the manifest and the 3D models are cache first: they are large
//     or never change, and the stamped CACHE_VERSION retires them anyway.
//   - /static/data/ is network only: no runtime copy is written. The demo
//     precaches the sky view's catalogs (sky.json, sky8.json, dso.json), and
//     those copies answer only when the network fails.
//
// Offline areas (static/js/offline.js) live in their own caches, named
// sda-offline-<id>, plus sda-offline-lib for the pinned CDN libraries. They are
// written only by that panel, on the owner's click, from sources whose terms
// allow storing tiles, and a version bump never deletes them (activate keeps
// every sda-offline-* cache). Only while an area is saved, or while the worker
// has not yet looked, does this worker step into cross-origin requests, and then
// only for the listed tile and library prefixes:
//   - a tile: when the page is offline, the saved copy first, then the network;
//     online, the network first and the saved copy if the network fails. Tiles
//     are never written here; the panel saves them.
//   - a pinned library file: the network first, written to sda-offline-lib so
//     the globe can start offline, the saved copy when the network fails.
// /api/, /ws/ and /mcp stay network only: the panel keeps the app's answers
// under a host no request reaches, never in place of a live /api/ response.
//
// A click on a pass alert (static/js/passnotify.js shows them through this
// worker's registration) focuses an open globe tab and posts the alert's data
// to it, or opens the globe at the URL the alert carries.

var CACHE_VERSION = 'worldview-v35';

// The globe page, relative to the scope. The live route rewrites this line to
// './worldview'; in the demo the globe is the scope root itself.
var GLOBE_PAGE = './';

// Never answered from or written to the cache. Matched against the path below
// the scope, so they hold in the demo (served from a sub-path) as well.
var NETWORK_ONLY = ['/api/', '/ws/', '/mcp', '/sw.js'];

// Spelled out although '/api/' covers them: these carry keys or a session.
var NEVER_CACHE = ['/api/assistant/', '/api/config', '/mcp'];

var NETWORK_TIMEOUT_MS = 6000;

// The header a page carries the static tree's stamp in (routes/worldview.py), and the cache
// that remembers which open pages came from which version's cache: a worker is stopped when
// idle, and a newer one may take its pages over.
var BUILD_HEADER = 'X-SDA-Build';
var PAGES = 'sda-pages';

// Offline areas: keep these lists in step with SOURCES and LIB_PREFIXES in
// static/js/offline.js.
var OFFLINE_PREFIX = 'sda-offline-';
var OFFLINE_LIB = 'sda-offline-lib';
var OFFLINE_TILE_PREFIXES = [
  'https://gibs.earthdata.nasa.gov/wmts/epsg3857/best/',
  'https://s3.amazonaws.com/elevation-tiles-prod/terrarium/',
  'https://basemap.nationalmap.gov/arcgis/rest/services/USGSTopo/MapServer/tile/',
  'https://data.geopf.fr/wmts?'
];
var OFFLINE_LIB_PREFIXES = [
  'https://cdn.jsdelivr.net/npm/cesium@1.119.0/',
  'https://cdn.jsdelivr.net/npm/satellite.js@5.0.0/',
  'https://cdn.plot.ly/plotly-2.27.0.min.js'
];
var CACHE_FIRST_EXT = /\.(svg|png|ico|glb|webmanifest)$/i;
var KEYISH_QUERY = /(^|[?&])[^=&]*(key|token|secret|password|passwd|auth|session|signature)[^=&]*=/i;

// Paths are relative to the worker's own scope, which is the demo root: the
// build copies this file next to index.html precisely so the scope covers the
// whole demo without needing a Service-Worker-Allowed header.
var SHELL = [
  './',
  GLOBE_PAGE,
  './index.html',
  './static/js/sgp4-worker.js',
  './static/js/iongate.js',
  './static/js/photorule.js',
  './static/js/styles.js',
  './static/js/tactical.js',
  './static/js/satsearch.js',
  './static/js/layers.js',
  './static/js/passpanel.js',
  './static/js/agentpanel.js',
  './static/js/isscam.js',
  './static/js/categories.js',
  './static/js/conjactions.js',
  './static/js/cameras.js',
  './static/js/skyview.js',
  './static/js/aurora.js',
  './static/js/nasaimagery.js',
  './static/js/imagehistory.js',
  './static/js/summit.js',
  './static/js/dossier.js',
  './static/js/spaceweather.js',
  './static/js/weather.js',
  './static/js/maptools.js',
  './static/js/peaks.js',
  './static/js/casnow.js',
  './static/js/maritime.js',
  './static/js/intel.js',
  './static/js/aviation.js',
  './static/js/infra.js',
  './static/js/orbitviz.js',
  './static/js/viewmode.js',
  './static/js/earthui.js',
  './static/js/panels.js',
  './static/js/groundview.js',
  './static/js/ground.js',
  './static/js/shaderwarm.js',
  './static/js/glyphs.js',
  './static/js/flight.js',
  './static/js/recover.js',
  './static/js/mappicker.js',
  './static/js/needskey.js',
  './static/js/credits.js',
  './static/js/polarcaps.js',
  './static/css/earthui.css',
  './static/js/camwall.js',
  './static/js/omnisearch.js',
  './static/js/whatshere.js',
  './static/js/models.js',
  './static/js/gpuname.js',
  './static/js/visuals.js',
  './static/js/clouds.js',
  './static/js/tour.js',
  './static/js/presentation.js',
  './static/js/conflict.js',
  './static/js/conjlive.js',
  './static/js/areasearch.js',
  './static/js/forecast.js',
  './static/js/terrainviz.js',
  './static/js/groundsnap.js',
  './static/js/placelabels.js',
  './static/js/peakfinder.js',
  './static/js/vesselcard.js',
  './static/js/passnotify.js',
  './static/js/capture.js',
  './static/js/reflayers.js',
  './static/js/directions.js',
  './static/js/buildings3d.js',
  './static/js/solar.js',
  './static/js/landclassify.js',
  './static/js/scenarios.js',
  './static/js/sitewatch.js',
  './static/js/places.js',
  './static/js/flightsim.js',
  './static/js/mapsoverlays.js',
  './static/js/knowledge.js',
  './static/js/cadastre.js',
  './static/js/streetlevel.js',
  './static/js/conjheat.js',
  './static/js/datalayers.js',
  './static/js/relmotion.js',
  './static/js/camview.js',
  './static/js/importer.js',
  './static/js/avwx.js',
  './static/js/offline.js',
  './static/js/loops.js',
  './static/js/aircraftcard.js',
  './static/js/airportboard.js',
  './static/js/backcountry.js',
  './static/js/digest.js',
  './static/js/exporter.js',
  './static/js/marine.js',
  './static/js/mylocation.js',
  './static/js/observing.js',
  './static/js/playback.js',
  './static/js/pointforecast.js',
  './static/js/skyevents.js',
  './static/js/sunshadow.js',
  './static/js/viewshed.js',
  './static/js/watch.js',
  './static/data/sky.json',
  './static/data/sky8.json',
  './static/data/dso.json',
  './static/manifest.webmanifest',
  './static/icon.svg',
  './static/icon-maskable.svg',
  './data/tles.json',
  './data/satellite-positions.json',
  './data/satellite-orbits.json',
  './data/config.json',
  './data/conjunction-globe-data.json',
  './data/sensors.json'
];

// The request path below the scope, always starting with '/'. Live, the scope
// is '/', so this is the plain path; in the demo it drops the sub-path.
function scopedPath(url) {
  var base = new URL(self.registration ? self.registration.scope : './', self.location.href);
  var path = url.pathname;
  if (path.indexOf(base.pathname) === 0) path = '/' + path.slice(base.pathname.length);
  return path;
}

function startsWithAny(path, prefixes) {
  for (var i = 0; i < prefixes.length; i++) {
    if (path.indexOf(prefixes[i]) === 0) return true;
  }
  return false;
}

function isNetworkOnly(path) {
  return startsWithAny(path, NETWORK_ONLY) || startsWithAny(path, NEVER_CACHE);
}

// Whether this response may be written to the cache at all.
function storable(request, response) {
  if (!response || response.status !== 200 || response.type !== 'basic') return false;
  if (request.headers && request.headers.get && request.headers.get('Authorization')) return false;
  var url = new URL(request.url);
  if (isNetworkOnly(scopedPath(url))) return false;
  if (KEYISH_QUERY.test(url.search)) return false;
  var cc = (response.headers && response.headers.get && response.headers.get('Cache-Control')) || '';
  if (/no-store|private/i.test(cc)) return false;
  return true;
}

function put(request, response) {
  if (!storable(request, response)) return;
  var copy = response.clone();
  caches.open(CACHE_VERSION).then(function (cache) { return cache.put(request, copy); })
    .catch(function () { /* quota or a private window: the page still works */ });
}

// The version cached here is the one the page says it is.
function sameBuild(response) {
  var build = (response && response.headers && response.headers.get && response.headers.get(BUILD_HEADER)) || '';
  return !!build && CACHE_VERSION.slice(-build.length - 1) === '-' + build;
}

function own(request) {
  return caches.open(CACHE_VERSION).then(function (cache) { return cache.match(request); })
    .catch(function () { return undefined; });
}

// Network first; the cached copy answers when the network fails, or when it is
// slower than NETWORK_TIMEOUT_MS and a cached copy exists. settled(response,
// cached) hears which one was given before it is.
function networkFirst(request, find, settled) {
  return find(request).then(function (cached) {
    function give(response, fromCache) {
      return Promise.resolve(settled ? settled(response, fromCache) : null).then(function () { return response; });
    }
    var network = fetch(request);
    if (!cached) {
      return network.then(function (r) { return give(r, false); }, function () { return Response.error(); });
    }
    var timer = new Promise(function (resolve) {
      setTimeout(function () { resolve(null); }, NETWORK_TIMEOUT_MS);
    });
    return Promise.race([network.catch(function () { return null; }), timer]).then(function (response) {
      return response ? give(response, false) : give(cached, true);
    });
  });
}

// ----- Which page came from where -----

// Pages from the network whose build is this worker's. Lost when the worker stops, which
// only costs them the cached copy on a slow network.
var freshPages = {};

function pageKey(id) { return new URL('./__page/' + encodeURIComponent(id), self.registration.scope).href; }

function rememberPage(id, response, fromCache) {
  if (!id) return null;
  if (!fromCache) {
    if (sameBuild(response)) freshPages[id] = true;
    return null;
  }
  return caches.open(PAGES).then(function (cache) {
    return cache.put(new Request(pageKey(id)), new Response(CACHE_VERSION));
  }).catch(function () { /* no room: its modules come from nowhere else, so it may stay blank */ });
}

// The version of the cache an open page was drawn from, or '' for any other page.
function pageVersion(id) {
  if (!id) return Promise.resolve('');
  return caches.open(PAGES).then(function (cache) { return cache.match(new Request(pageKey(id))); })
    .then(function (r) { return r ? r.text() : ''; }).catch(function () { return ''; });
}

// Forget closed pages; the versions still in use.
function versionsInUse(names) {
  if (names.indexOf(PAGES) === -1) return Promise.resolve([]);
  return Promise.all([self.clients.matchAll({ type: 'window', includeUncontrolled: true }), caches.open(PAGES)])
    .then(function (both) {
      var open = {};
      both[0].forEach(function (c) { open[pageKey(c.id)] = true; });
      return both[1].keys().then(function (reqs) {
        return Promise.all(reqs.map(function (req) {
          if (!open[req.url]) return both[1].delete(req).then(function () { return ''; });
          return both[1].match(req).then(function (r) { return r ? r.text() : ''; });
        }));
      });
    }).catch(function () { return []; });
}

function forPage(request, id) {
  return pageVersion(id).then(function (version) {
    if (version) {
      return caches.open(version).then(function (cache) { return cache.match(request); })
        .then(function (hit) { return hit || Response.error(); });
    }
    if (!id || !freshPages[id]) return fetch(request).catch(function () { return Response.error(); });
    return networkFirst(request, own, function (response, fromCache) {
      // Only what the install missed: a file changed since the page loaded must not get in.
      if (!fromCache) own(request).then(function (has) { if (!has) put(request, response); });
      return null;
    });
  });
}

function cacheFirst(request) {
  return own(request).then(function (cached) {
    if (cached) return cached;
    return fetch(request).then(function (response) {
      put(request, response);
      return response;
    });
  });
}

self.addEventListener('install', function (event) {
  event.waitUntil(
    caches.open(CACHE_VERSION).then(function (cache) {
      // addAll is all-or-nothing, and one missing optional file should not stop
      // the shell from being cached, so each entry is added on its own. The
      // live app has no index.html or data/*.json; those simply fail here.
      var seen = {};
      return Promise.all(SHELL.map(function (path) {
        if (seen[path]) return null;
        seen[path] = true;
        // no-cache asks "has it changed?": a file that has not comes back as a 304, so a
        // new version costs only the files that differ, and a first visit nothing twice.
        return cache.add(new Request(path, { cache: 'no-cache' })).catch(function () {
          return null;
        });
      }));
    }).then(function () {
      return self.skipWaiting();
    })
  );
});

self.addEventListener('activate', function (event) {
  event.waitUntil(
    caches.keys().then(function (names) {
      return Promise.all([names, versionsInUse(names)]);
    }).then(function (both) {
      return Promise.all(both[0].map(function (key) {
        // Saved offline areas outlive every version of the app shell, and an open page
        // keeps the cache it was drawn from.
        if (key === CACHE_VERSION || key === PAGES || both[1].indexOf(key) !== -1 || key.indexOf(OFFLINE_PREFIX) === 0) return null;
        return caches.delete(key);
      }));
    }).then(function () {
      return self.clients.claim();
    })
  );
});

self.addEventListener('fetch', function (event) {
  var request = event.request;
  if (request.method !== 'GET') return;

  var url;
  try {
    url = new URL(request.url);
  } catch (e) {
    return;
  }
  if (url.origin !== self.location.origin) {
    // CDN and tiles are untouched, except saved offline areas (see the top).
    if (!offlineMayAnswer()) return;
    if (startsWithAny(url.href, OFFLINE_TILE_PREFIXES)) {
      event.respondWith(offlineTile(request));
    } else if (startsWithAny(url.href, OFFLINE_LIB_PREFIXES)) {
      event.respondWith(offlineLibrary(request));
    }
    return;
  }

  var path = scopedPath(url);
  if (isNetworkOnly(path)) return; // the browser fetches it; nothing is stored

  var accept = (request.headers && request.headers.get && request.headers.get('Accept')) || '';
  if (request.mode === 'navigate' || accept.indexOf('text/html') !== -1) {
    event.respondWith(networkFirst(request, own, function (response, fromCache) {
      // A page of another version must not end up among this version's modules.
      if (!fromCache && sameBuild(response)) put(request, response);
      return request.mode === 'navigate' ? rememberPage(event.resultingClientId, response, fromCache) : null;
    }));
    return;
  }
  if (path.indexOf('/static/data/') === 0) {
    // Network only; the demo's precached copy is the offline fallback.
    event.respondWith(fetch(request).catch(function () {
      return caches.match(request).then(function (c) { return c || Response.error(); });
    }));
    return;
  }
  if (path.indexOf('/static/') === 0) {
    event.respondWith(CACHE_FIRST_EXT.test(path) ? cacheFirst(request) : forPage(request, event.clientId));
    return;
  }
  // Everything else (the demo's baked data/*.json, live JSON routes outside
  // /api/): the network, then a precached copy if one exists. Never written.
  event.respondWith(networkFirst(request, function (r) { return caches.match(r); }));
});

// ----- Offline areas -----

// How many saved areas exist; null until the worker has looked. A worker woken
// by a tile request has not looked yet, so it answers that request through the
// caches rather than miss a saved tile.
var offlineAreaCount = null;

function refreshOfflineIndex() {
  return caches.keys().then(function (keys) {
    var n = 0;
    for (var i = 0; i < keys.length; i++) {
      if (keys[i].indexOf(OFFLINE_PREFIX) === 0 && keys[i] !== OFFLINE_LIB) n++;
    }
    offlineAreaCount = n;
    return n;
  }).catch(function () { offlineAreaCount = 0; return 0; });
}
refreshOfflineIndex();

function offlineMayAnswer() {
  return offlineAreaCount === null || offlineAreaCount > 0 || !isOnline();
}

function isOnline() {
  return !(self.navigator && self.navigator.onLine === false);
}

// The same key static/js/offline.js stores a tile under: the query decoded and
// sorted, since Cesium percent-encodes a template's query when it builds a URL.
function canonicalTileUrl(href) {
  var u;
  try { u = new URL(href); } catch (e) { return String(href); }
  if (!u.search || u.search === '?') return u.origin + u.pathname;
  var parts = u.search.slice(1).split('&').filter(Boolean).map(function (p) {
    try { return decodeURIComponent(p.replace(/\+/g, ' ')); } catch (e) { return p; }
  }).sort();
  return u.origin + u.pathname + '?' + parts.join('&');
}

// The saved copy of a tile in any offline area, or undefined.
function matchOfflineTile(request) {
  var key = canonicalTileUrl(request.url);
  return caches.keys().then(function (keys) {
    var names = keys.filter(function (k) {
      return k.indexOf(OFFLINE_PREFIX) === 0 && k !== OFFLINE_LIB;
    });
    return names.reduce(function (found, name) {
      return found.then(function (hit) {
        if (hit) return hit;
        return caches.open(name).then(function (cache) {
          return cache.match(key, { ignoreVary: true });
        });
      });
    }, Promise.resolve(undefined));
  }).catch(function () { return undefined; });
}

function offlineTile(request) {
  if (!isOnline()) {
    return matchOfflineTile(request).then(function (hit) { return hit || fetch(request); });
  }
  return fetch(request).then(function (response) {
    var good = response && response.status >= 200 && response.status < 300;
    if (good || (response && response.type === 'opaque')) return response;
    return matchOfflineTile(request).then(function (hit) { return hit || response; });
  }, function (err) {
    return matchOfflineTile(request).then(function (hit) {
      if (hit) return hit;
      throw err;
    });
  });
}

// Pinned, versioned library files: network first, kept in sda-offline-lib while
// an area is saved, the kept copy when the network fails. Opaque answers are
// never written (they would count megabytes each against the quota).
function offlineLibrary(request) {
  function saved() {
    return caches.open(OFFLINE_LIB).then(function (cache) { return cache.match(request); })
      .catch(function () { return undefined; });
  }
  if (!isOnline()) {
    return saved().then(function (hit) { return hit || fetch(request); });
  }
  return fetch(request).then(function (response) {
    var cc = (response && response.headers && response.headers.get &&
      response.headers.get('Cache-Control')) || '';
    if (offlineAreaCount > 0 && response && response.status === 200 &&
        (response.type === 'cors' || response.type === 'basic') && !/no-store/i.test(cc)) {
      var copy = response.clone();
      caches.open(OFFLINE_LIB).then(function (cache) { return cache.put(request, copy); })
        .catch(function () { /* quota: the page still works online */ });
    }
    return response;
  }, function (err) {
    return saved().then(function (hit) {
      if (hit) return hit;
      throw err;
    });
  });
}

self.addEventListener('message', function (event) {
  var data = event && event.data;
  if (data && data.type === 'sda-offline-changed') {
    var done = refreshOfflineIndex();
    if (event.waitUntil) event.waitUntil(done);
  }
});

// ----- Notification clicks -----

function globeUrl() {
  return new URL(GLOBE_PAGE, self.registration.scope).href;
}

// The URL a notification asks for, kept to this origin. A satellite id with
// no URL opens the globe with that satellite selected (the share-link hash).
function notificationTarget(data) {
  if (data && typeof data.url === 'string' && data.url) {
    try {
      var asked = new URL(data.url, globeUrl());
      if (asked.origin === self.location.origin) return asked.href;
    } catch (e) { /* malformed: fall through to the globe */ }
  }
  var id = data ? parseInt(data.norad_id, 10) : NaN;
  if (isFinite(id) && id > 0) return globeUrl() + '#v=1&sel=' + id;
  return globeUrl();
}

function isGlobeClient(client) {
  var path;
  try { path = new URL(client.url).pathname; } catch (e) { return false; }
  var globe = new URL(globeUrl()).pathname;
  if (path === globe) return true;
  return globe.charAt(globe.length - 1) === '/' && path === globe + 'index.html';
}

function openFromNotification(data) {
  var target = notificationTarget(data);
  return self.clients.matchAll({ type: 'window', includeUncontrolled: true }).then(function (list) {
    for (var i = 0; i < list.length; i++) {
      if (isGlobeClient(list[i])) {
        var client = list[i];
        client.postMessage({ type: 'sda-notification-click', data: data || {}, url: target });
        return client.focus ? client.focus() : client;
      }
    }
    return self.clients.openWindow ? self.clients.openWindow(target) : null;
  });
}

self.addEventListener('notificationclick', function (event) {
  var note = event.notification || {};
  var data = note.data || {};
  if (typeof note.close === 'function') note.close();
  event.waitUntil(openFromNotification(data));
});
