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
//     reach respondWith, so nothing cross-origin is stored.
//   - /api/, /ws/, /mcp and /sw.js go to the network only and are never
//     stored: live data must be fresh, and /api/config and /api/assistant/*
//     can carry keys. Nothing outside the static tree and the pages is ever
//     written to the cache, and no response is written that was asked for
//     with credentials or a key in the query, or that says no-store or private.
//   - Pages (HTML) are network first, with the cached copy as the fallback
//     when the network is down or slower than NETWORK_TIMEOUT_MS.
//   - Scripts and styles are network first too. Cache first served the old
//     modules for one load after every change while the page itself came
//     fresh, and a page calling a function its cached module lacks breaks.
//   - Icons, the manifest and the 3D models are cache first: they are large
//     or never change, and the stamped CACHE_VERSION retires them anyway.
//   - /static/data/ is network only: no runtime copy is written. The demo
//     precaches the sky view's catalogs (sky.json, sky8.json, dso.json), and
//     those copies answer only when the network fails.
//
// A click on a pass alert (static/js/passnotify.js shows them through this
// worker's registration) focuses an open globe tab and posts the alert's data
// to it, or opens the globe at the URL the alert carries.

var CACHE_VERSION = 'worldview-v33';

// The globe page, relative to the scope. The live route rewrites this line to
// './worldview'; in the demo the globe is the scope root itself.
var GLOBE_PAGE = './';

// Never answered from or written to the cache. Matched against the path below
// the scope, so they hold in the demo (served from a sub-path) as well.
var NETWORK_ONLY = ['/api/', '/ws/', '/mcp', '/sw.js'];

// Spelled out although '/api/' covers them: these carry keys or a session.
var NEVER_CACHE = ['/api/assistant/', '/api/config', '/mcp'];

var NETWORK_TIMEOUT_MS = 6000;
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
  './static/js/maritime.js',
  './static/js/intel.js',
  './static/js/aviation.js',
  './static/js/infra.js',
  './static/js/orbitviz.js',
  './static/js/viewmode.js',
  './static/js/camwall.js',
  './static/js/omnisearch.js',
  './static/js/whatshere.js',
  './static/js/models.js',
  './static/js/visuals.js',
  './static/js/clouds.js',
  './static/js/tour.js',
  './static/js/presentation.js',
  './static/js/conflict.js',
  './static/js/conjlive.js',
  './static/js/areasearch.js',
  './static/js/forecast.js',
  './static/js/terrainviz.js',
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
  './static/js/loops.js',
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

// Network first; the cached copy answers when the network fails, or when it is
// slower than NETWORK_TIMEOUT_MS and a cached copy exists.
function networkFirst(request, write) {
  return caches.match(request).then(function (cached) {
    var network = fetch(request).then(function (response) {
      if (write) put(request, response);
      return response;
    });
    if (!cached) {
      return network.catch(function () { return Response.error(); });
    }
    var timer = new Promise(function (resolve) {
      setTimeout(function () { resolve(cached); }, NETWORK_TIMEOUT_MS);
    });
    return Promise.race([network.catch(function () { return cached; }), timer]);
  });
}

function cacheFirst(request) {
  return caches.match(request).then(function (cached) {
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
        return cache.add(new Request(path, { cache: 'reload' })).catch(function () {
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
    caches.keys().then(function (keys) {
      return Promise.all(keys.map(function (key) {
        return key === CACHE_VERSION ? null : caches.delete(key);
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
  if (url.origin !== self.location.origin) return; // CDN and tiles: untouched

  var path = scopedPath(url);
  if (isNetworkOnly(path)) return; // the browser fetches it; nothing is stored

  var accept = (request.headers && request.headers.get && request.headers.get('Accept')) || '';
  if (request.mode === 'navigate' || accept.indexOf('text/html') !== -1) {
    event.respondWith(networkFirst(request, true));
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
    event.respondWith(CACHE_FIRST_EXT.test(path) ? cacheFirst(request) : networkFirst(request, true));
    return;
  }
  // Everything else (the demo's baked data/*.json, live JSON routes outside
  // /api/): the network, then a precached copy if one exists. Never written.
  event.respondWith(networkFirst(request, false));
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
