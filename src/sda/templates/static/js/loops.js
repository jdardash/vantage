// Radar and satellite loops on the Vantage globe, with an archive and a radar
// nowcast (B7). It answers Windy Premium's 24-hour radar and satellite loop
// with its year of history, Zoom Earth Pro's 60-minute radar nowcast and
// Flightradar24 Gold's North American radar, from free sources only:
//
//   iem         US NEXRAD base reflectivity composite from the Iowa
//               Environmental Mesonet tile cache, keyless, every 5 minutes.
//               ridge::USCOMP-N0Q-YYYYMMDDHHMM serves any step since
//               14 Nov 2010; before that the coarser N0R composite goes back
//               to 1 Jan 1995 (both read 2026-11-24: N0Q answers 503 before
//               2010-11-14 and N0R 503 before 1995). IEM asks for light use, so
//               the loop preloads two frames ahead, never the whole loop, and
//               asks only for tiles over the lower 48.
//   goes_east,  NASA GIBS geostationary infrared (band 13) and GeoColor with
//   goes_west,  the frame time in the tile path; GIBS answers the newest frame
//   himawari,   at or before it. GetCapabilities (read 2026-11-24) lists the
//   geocolor    last 100 intervals of each layer, and tiles answer for about
//               the last 90 days (GOES-East from 2026-08-25), so the date picker
//               reaches 90 days back. GIBS has no Meteosat layer.
//   rainviewer  RainViewer's keyless Weather Maps API: global radar, the last
//               two hours in 10-minute frames, zoom 0..7, personal and
//               educational use, "Weather data by RainViewer" credited. Its own
//               nowcast frames are gone (the index lists none since 2026-01-01).
//
// Frames: SDALoops.frames(source, endMs, hours, stepMin) gives at most 72 ISO
// times ending at endMs, at the source's step (IEM 5 min, GIBS and RainViewer
// 10 min) or the smallest wider step that keeps the loop to 72 frames. Each
// frame is a Cesium ImageryLayer made when first needed, shown at alpha 0 one
// or two frames ahead so its tiles load before it is stepped in, as weather.js
// steps its radar.
//
// Nowcast: the two latest RainViewer frames over the view are read as 512 px
// tiles; block matching (8 by 8 blocks over the tile, the least mean absolute
// difference over shifts of up to 16 px) gives one motion vector per block,
// and the newer frame is carried along that field 10 to 60 minutes ahead by
// semi-Lagrangian backward advection. This is the method of the pysteps
// extrapolation baseline (BSD-3, https://github.com/pySTEPS/pysteps), written
// here; no pysteps code is copied. It is an estimate: drawn hatched inside a
// dashed box labelled "Nowcast (estimate)", and its card says so and puts
// Open-Meteo's 15-minute precipitation for the clicked point beside it.
//
// Everything drawn answers a click: the loop through a near-transparent
// coverage rectangle marked sdaBackground (so anything else under the cursor
// wins), the nowcast through its own entities. Text is only ever set with
// textContent. Frames: geodetic degrees and Web Mercator tiles only.

(function (global) {
  'use strict';

  var PANEL_TITLE = 'Radar and satellite loops';
  var STYLE_ID = 'sda-loops-style';
  var MAX_FRAMES = 72;
  var NICE_STEPS = [5, 10, 15, 20, 30, 60, 120, 180, 360, 720, 1440];
  var HOURS = [1, 3, 6, 12, 24, 48, 72];
  var DEFAULT_HOURS = 24;
  var DAY_MS = 86400000;

  var IEM_TILES = 'https://mesonet.agron.iastate.edu/cache/tile.py/1.0.0/';
  var IEM_FROM = Date.UTC(1995, 0, 1);
  var IEM_N0Q_FROM = Date.UTC(2010, 10, 14);
  var GIBS = 'https://gibs.earthdata.nasa.gov/wmts/epsg3857/best/';
  var GIBS_DAYS = 90;
  var RAINVIEWER_INDEX_URL = 'https://api.rainviewer.com/public/weather-maps.json';
  var RV_HOST_RE = /^https:\/\/([a-z0-9-]+\.)*rainviewer\.com$/;
  var RV_PATH_RE = /^\/v2\/radar\/[A-Za-z0-9_-]{1,64}$/;
  var RV_BUDGET = 60;               // of RainViewer's 100 a minute; weather.js keeps 90 of its own
  var OPEN_METEO = 'https://api.open-meteo.com/v1/forecast';

  var FRAME_MS = 450;
  var HOLD_MS = 1500;
  var RECHECK_MS = 250;
  var MAX_WAIT_MS = 3000;
  var PRELOAD = 2;
  var LIVE_REFRESH_MS = 5 * 60000;
  var DEFAULT_OPACITY = 75;

  var NOWCAST_LABEL = 'Nowcast (estimate)';
  var NOWCAST_LEADS = [10, 20, 30, 40, 50, 60];
  var NOWCAST_BLOCKS = 8;
  var NOWCAST_RADIUS = 16;
  var NOWCAST_SAMPLE = 2;
  var NOWCAST_MIN_Z = 3;
  var NOWCAST_MAX_Z = 6;            // a 16 px search at zoom 6 reaches about 110 km/h
  var TILE_PX = 512;
  var HATCH = 8;
  var HATCH_ON = 5;
  var NOWCAST_COLOUR = '#7fd4ff';
  var TINT = [127, 212, 255, 10];   // the box's faint fill
  var METEO_WAIT_MS = 4000;
  var EARTH_M = 40075016.686;

  var SOURCES = {
    iem: {
      label: 'US radar, NEXRAD (IEM, 5 min, archive to 1995)',
      short: 'US radar (NEXRAD via IEM)', kind: 'radar', stepMin: 5, lagMin: 10,
      from: IEM_FROM, maximumLevel: 8, box: [-127, 21, -65, 51],
      credit: 'NEXRAD via Iowa Environmental Mesonet',
      archive: 'Any 5-minute step back to 1 Jan 1995 (the coarser N0R composite before 14 Nov 2010)',
      shows: 'Radar reflectivity: green light rain through yellow and red to heavy rain and hail'
    },
    goes_east: {
      label: 'GOES-East infrared (NASA GIBS, 10 min, 90 days)',
      short: 'GOES-East infrared', kind: 'satellite', stepMin: 10, lagMin: 60, days: GIBS_DAYS,
      layer: 'GOES-East_ABI_Band13_Clean_Infrared', tms: 'GoogleMapsCompatible_Level6',
      maximumLevel: 6, cloudsOnly: true, centre: -75.2,
      credit: 'NOAA GOES-East via NASA GIBS',
      archive: 'About the last 90 days, 10-minute steps',
      shows: 'Clouds from infrared: the brighter, the colder and higher the cloud top'
    },
    goes_west: {
      label: 'GOES-West infrared (NASA GIBS, 10 min, 90 days)',
      short: 'GOES-West infrared', kind: 'satellite', stepMin: 10, lagMin: 60, days: GIBS_DAYS,
      layer: 'GOES-West_ABI_Band13_Clean_Infrared', tms: 'GoogleMapsCompatible_Level6',
      maximumLevel: 6, cloudsOnly: true, centre: -137.2,
      credit: 'NOAA GOES-West via NASA GIBS',
      archive: 'About the last 90 days, 10-minute steps',
      shows: 'Clouds from infrared: the brighter, the colder and higher the cloud top'
    },
    himawari: {
      label: 'Himawari infrared (NASA GIBS, 10 min, 90 days)',
      short: 'Himawari infrared', kind: 'satellite', stepMin: 10, lagMin: 60, days: GIBS_DAYS,
      layer: 'Himawari_AHI_Band13_Clean_Infrared', tms: 'GoogleMapsCompatible_Level6',
      maximumLevel: 6, cloudsOnly: true, centre: 140.7,
      credit: 'JMA Himawari via NASA GIBS',
      archive: 'About the last 90 days, 10-minute steps',
      shows: 'Clouds from infrared: the brighter, the colder and higher the cloud top'
    },
    geocolor: {
      label: 'GOES-East GeoColor (NASA GIBS, 10 min, 90 days)',
      short: 'GOES-East GeoColor', kind: 'satellite', stepMin: 10, lagMin: 60, days: GIBS_DAYS,
      layer: 'GOES-East_ABI_GeoColor', tms: 'GoogleMapsCompatible_Level7',
      maximumLevel: 7, cloudsOnly: false, centre: -75.2,
      credit: 'NOAA GOES-East GeoColor via NASA GIBS',
      archive: 'About the last 90 days, 10-minute steps',
      shows: 'True colour by day, infrared with city lights at night'
    },
    rainviewer: {
      label: 'Global radar (RainViewer, last 2 h)',
      short: 'Global radar (RainViewer)', kind: 'radar', stepMin: 10, lagMin: 0, maxHours: 2,
      live: true, maximumLevel: 7, tilePx: TILE_PX, box: [-180, -80, 180, 80],
      credit: 'Weather data by RainViewer',
      archive: 'The last 2 hours only (no archive in the free API)',
      shows: 'Radar echoes in RainViewer\'s Universal Blue scale: light blue light rain to ' +
        'yellow and red heavy rain'
    }
  };
  var ORDER = ['iem', 'goes_east', 'goes_west', 'himawari', 'geocolor', 'rainviewer'];

  var clockFn = function () { return Date.now(); };
  var timing = { frameMs: FRAME_MS, holdMs: HOLD_MS };

  // ---------------------------------------------------------------------
  // Pure helpers (exported for the tests)
  // ---------------------------------------------------------------------

  function finite(v) { return typeof v === 'number' && isFinite(v); }
  function clamp(x, lo, hi) { return x < lo ? lo : (x > hi ? hi : x); }
  function pad2(n) { return (n < 10 ? '0' : '') + n; }
  function normLon(lon) { return ((((lon + 180) % 360) + 360) % 360) - 180; }

  function isoOf(ms) { return new Date(ms).toISOString().slice(0, 19) + 'Z'; }

  function msOf(iso) {
    var t = Date.parse(String(iso));
    return finite(t) ? t : null;
  }

  var MONTHS = ['Jan', 'Feb', 'Mar', 'Apr', 'May', 'Jun', 'Jul', 'Aug', 'Sep', 'Oct', 'Nov',
    'Dec'];

  // '2026-11-22T00:00:00Z' -> '22 Nov 2026 00:00 UTC'
  function frameLabel(iso) {
    var t = msOf(iso);
    if (t === null) return '';
    var d = new Date(t);
    return d.getUTCDate() + ' ' + MONTHS[d.getUTCMonth()] + ' ' + d.getUTCFullYear() + ' ' +
      pad2(d.getUTCHours()) + ':' + pad2(d.getUTCMinutes()) + ' UTC';
  }

  function clockLabel(ms) {
    var d = new Date(ms);
    return pad2(d.getUTCHours()) + ':' + pad2(d.getUTCMinutes()) + ' UTC';
  }

  // The loop's step in minutes: the source's own step (or the one asked for,
  // if wider), widened to the next even step until the span fits in 72 frames.
  function stepFor(source, hours, stepMin) {
    var src = SOURCES[source];
    if (!src) return null;
    var base = src.stepMin;
    var want = Math.max(base, finite(stepMin) ? stepMin : base);
    var span = (finite(hours) && hours > 0 ? hours : DEFAULT_HOURS) * 60;
    if (src.maxHours) span = Math.min(span, src.maxHours * 60);
    for (var i = 0; i < NICE_STEPS.length; i++) {
      var s = NICE_STEPS[i];
      if (s < want || s % base) continue;
      if (span / s <= MAX_FRAMES) return s;
    }
    return Math.ceil(span / MAX_FRAMES / base) * base;
  }

  // At most 72 ISO times on the step grid, oldest first, the last at or just
  // before endMs. RainViewer keeps two hours, and nothing before a source's
  // first frame is asked for.
  function frames(source, endMs, hours, stepMin) {
    var src = SOURCES[source];
    if (!src || !finite(endMs)) return [];
    hours = finite(hours) && hours > 0 ? Math.min(hours, HOURS[HOURS.length - 1])
      : DEFAULT_HOURS;
    if (src.maxHours) hours = Math.min(hours, src.maxHours);
    var step = stepFor(source, hours, stepMin);
    var stepMs = step * 60000;
    var end = Math.floor(endMs / stepMs) * stepMs;
    var n = clamp(Math.floor(hours * 60 / step), 1, MAX_FRAMES);
    var out = [];
    for (var i = n - 1; i >= 0; i--) {
      var t = end - i * stepMs;
      if (src.from && t < src.from) continue;
      out.push(isoOf(t));
    }
    return out;
  }

  // 'YYYYMMDDHHMM' for IEM's ridge composite names.
  function iemStamp(ms) {
    var d = new Date(ms);
    return d.getUTCFullYear() + pad2(d.getUTCMonth() + 1) + pad2(d.getUTCDate()) +
      pad2(d.getUTCHours()) + pad2(d.getUTCMinutes());
  }

  function gibsTimeUrl(spec, iso) {
    var clouds = global.SDAClouds;
    if (clouds && typeof clouds.timeUrl === 'function') return clouds.timeUrl(spec, iso);
    return GIBS + spec.layer + '/default/' + iso + '/' + spec.tms + '/{z}/{y}/{x}.png';
  }

  function rainviewerTileUrl(host, path) {
    return host + path + '/' + TILE_PX + '/{z}/{x}/{y}/2/1_1.png';
  }

  // The tile URL template of one frame; RainViewer frames need the index
  // ({ host, paths: { iso: path } }) since its paths are not times.
  function frameUrl(source, iso, index) {
    var t = msOf(iso);
    if (t === null) return null;
    if (source === 'iem') {
      var product = t >= IEM_N0Q_FROM ? 'N0Q' : 'N0R';
      return IEM_TILES + 'ridge::USCOMP-' + product + '-' + iemStamp(t) + '/{z}/{x}/{y}.png';
    }
    if (source === 'rainviewer') {
      var path = index && index.paths && index.paths[iso];
      return path ? rainviewerTileUrl(index.host, path) : null;
    }
    var src = SOURCES[source];
    return src && src.layer ? gibsTimeUrl(src, iso) : null;
  }

  // RainViewer's index as { host, frames: [{ time, iso, path }], paths }.
  function parseRainviewer(data) {
    if (!data || typeof data !== 'object') return null;
    var host = typeof data.host === 'string' ? data.host.replace(/\/+$/, '') : '';
    if (!RV_HOST_RE.test(host)) return null;
    var past = data.radar && Array.isArray(data.radar.past) ? data.radar.past : [];
    var list = [];
    var paths = {};
    past.forEach(function (f) {
      if (!f || !finite(f.time) || typeof f.path !== 'string' || !RV_PATH_RE.test(f.path)) return;
      var iso = isoOf(f.time * 1000);
      if (paths[iso]) return;
      paths[iso] = f.path;
      list.push({ time: f.time, iso: iso, path: f.path });
    });
    list.sort(function (a, b) { return a.time - b.time; });
    return list.length ? { host: host, frames: list, paths: paths } : null;
  }

  // The earliest frame a source can serve at `nowMs`.
  function earliestMs(source, nowMs) {
    var src = SOURCES[source];
    if (!src) return null;
    if (src.from) return src.from;
    if (src.days) return nowMs - src.days * DAY_MS;
    if (src.maxHours) return nowMs - src.maxHours * 3600000;
    return null;
  }

  // The area a source covers, as [west, south, east, north] degrees; a west
  // larger than east crosses the antimeridian.
  function coverage(source) {
    var src = SOURCES[source];
    if (!src) return null;
    if (src.box) return src.box.slice();
    return [normLon(src.centre - 75), -75, normLon(src.centre + 75), 75];
  }

  // ---- nowcast ---------------------------------------------------------

  // Radar RGBA to one intensity per pixel: transparent is dry, darker colours
  // (heavier rain in both radar scales) weigh a little more.
  function intensityField(rgba, w, h) {
    var out = new Float32Array(w * h);
    for (var i = 0, p = 0; i < w * h; i++, p += 4) {
      var a = rgba[p + 3];
      if (!a) continue;
      var lum = (0.299 * rgba[p] + 0.587 * rgba[p + 1] + 0.114 * rgba[p + 2]) / 255;
      out[i] = (a / 255) * (1.25 - 0.5 * lum);
    }
    return out;
  }

  function median(list) {
    if (!list.length) return 0;
    var s = list.slice().sort(function (a, b) { return a - b; });
    var mid = s.length >> 1;
    return s.length % 2 ? s[mid] : (s[mid - 1] + s[mid]) / 2;
  }

  // Block matching: for each of blocks x blocks blocks of `cur`, the shift
  // (dx, dy) that best explains it as `prev` moved, i.e. cur(x) ~ prev(x - d),
  // by the least mean absolute difference over shifts up to `radius` px.
  // Blocks with too little rain or no texture take the median of the others.
  // Vectors are px per frame interval, x east and y south.
  function blockMotion(prev, cur, w, h, opts) {
    opts = opts || {};
    var B = opts.blocks || NOWCAST_BLOCKS;
    var R = opts.radius === undefined ? NOWCAST_RADIUS : opts.radius;
    var S = opts.sample || 1;
    var minWet = opts.minWet === undefined ? 0.03 : opts.minWet;
    var bw = Math.floor(w / B), bh = Math.floor(h / B);
    var n = B * B;
    var u = [], v = [], ok = [];
    var goodU = [], goodV = [];
    for (var by = 0; by < B; by++) {
      for (var bx = 0; bx < B; bx++) {
        var x0 = bx * bw, y0 = by * bh;
        var cnt = 0, wet = 0, sum = 0, sum2 = 0;
        var x, y;
        for (y = y0; y < y0 + bh; y += S) {
          for (x = x0; x < x0 + bw; x += S) {
            var c = cur[y * w + x];
            cnt++;
            if (c > 0) wet++;
            sum += c;
            sum2 += c * c;
          }
        }
        var mean = sum / cnt;
        var varc = sum2 / cnt - mean * mean;
        if (wet < minWet * cnt || varc < 1e-4) {
          u.push(0); v.push(0); ok.push(0);
          continue;
        }
        var best = Infinity, bdx = 0, bdy = 0;
        for (var dy = -R; dy <= R; dy++) {
          for (var dx = -R; dx <= R; dx++) {
            var sad = 0, m = 0;
            for (y = y0; y < y0 + bh; y += S) {
              var sy = y - dy;
              if (sy < 0 || sy >= h) continue;
              var row = y * w, srow = sy * w;
              for (x = x0; x < x0 + bw; x += S) {
                var sx = x - dx;
                if (sx < 0 || sx >= w) continue;
                var d = cur[row + x] - prev[srow + sx];
                sad += d < 0 ? -d : d;
                m++;
              }
            }
            if (m < cnt * 0.5) continue;
            sad /= m;
            if (sad < best - 1e-9 ||
                (Math.abs(sad - best) <= 1e-9 && dx * dx + dy * dy < bdx * bdx + bdy * bdy)) {
              best = sad; bdx = dx; bdy = dy;
            }
          }
        }
        u.push(bdx); v.push(bdy); ok.push(1);
        goodU.push(bdx); goodV.push(bdy);
      }
    }
    var mu = median(goodU), mv = median(goodV);
    for (var k = 0; k < n; k++) {
      if (!ok[k]) { u[k] = mu; v[k] = mv; }
    }
    return { blocks: B, bw: bw, bh: bh, w: w, h: h, u: u, v: v, ok: ok,
      valid: goodU.length, medianU: mu, medianV: mv };
  }

  // The motion at pixel (x, y), bilinear between block centres.
  function motionAt(mo, x, y, out) {
    out = out || [0, 0];
    var B = mo.blocks;
    var gx = clamp((x + 0.5) / mo.bw - 0.5, 0, B - 1);
    var gy = clamp((y + 0.5) / mo.bh - 0.5, 0, B - 1);
    var i0 = Math.floor(gx), j0 = Math.floor(gy);
    var i1 = Math.min(i0 + 1, B - 1), j1 = Math.min(j0 + 1, B - 1);
    var fx = gx - i0, fy = gy - j0;
    var a = j0 * B + i0, b = j0 * B + i1, c = j1 * B + i0, d = j1 * B + i1;
    out[0] = (mo.u[a] * (1 - fx) + mo.u[b] * fx) * (1 - fy) + (mo.u[c] * (1 - fx) + mo.u[d] * fx) * fy;
    out[1] = (mo.v[a] * (1 - fx) + mo.v[b] * fx) * (1 - fy) + (mo.v[c] * (1 - fx) + mo.v[d] * fx) * fy;
    return out;
  }

  // Semi-Lagrangian backward advection of `rgba` along the motion field, one
  // image per entry of `steps` (frame intervals ahead, ascending, fractions
  // allowed). Each pixel follows its trajectory back in sub-steps of at most
  // one interval; a trajectory that leaves the tile has nothing to bring in.
  function extrapolate(rgba, w, h, mo, steps) {
    var n = w * h;
    var dx = new Float32Array(n), dy = new Float32Array(n);
    var at = [0, 0];
    var done = 0;
    var outs = [];
    steps.forEach(function (k) {
      var inc = k - done;
      while (inc > 1e-9) {
        var s = Math.min(1, inc);
        for (var y = 0; y < h; y++) {
          for (var x = 0; x < w; x++) {
            var i = y * w + x;
            motionAt(mo, x - dx[i], y - dy[i], at);
            dx[i] += s * at[0];
            dy[i] += s * at[1];
          }
        }
        inc -= s;
      }
      done = k;
      var out = new Uint8ClampedArray(n * 4);
      for (var yy = 0; yy < h; yy++) {
        for (var xx = 0; xx < w; xx++) {
          var j = yy * w + xx;
          var sx = Math.round(xx - dx[j]), sy = Math.round(yy - dy[j]);
          if (sx < 0 || sy < 0 || sx >= w || sy >= h) continue;
          var p = (sy * w + sx) * 4, q = j * 4;
          out[q] = rgba[p]; out[q + 1] = rgba[p + 1]; out[q + 2] = rgba[p + 2];
          out[q + 3] = rgba[p + 3];
        }
      }
      outs.push(out);
    });
    return outs;
  }

  // Web Mercator tile maths at zoom z.
  function tileOf(lon, lat, z) {
    var n = Math.pow(2, z);
    lat = clamp(lat, -85, 85);
    var r = lat * Math.PI / 180;
    var x = Math.floor((normLon(lon) + 180) / 360 * n);
    var y = Math.floor((1 - Math.log(Math.tan(r) + 1 / Math.cos(r)) / Math.PI) / 2 * n);
    return { z: z, x: clamp(x, 0, n - 1), y: clamp(y, 0, n - 1) };
  }

  function tileLat(y, n) {
    return Math.atan(Math.sinh(Math.PI * (1 - 2 * y / n))) * 180 / Math.PI;
  }

  function tileBox(t) {
    var n = Math.pow(2, t.z);
    return { west: t.x / n * 360 - 180, east: (t.x + 1) / n * 360 - 180,
      north: tileLat(t.y, n), south: tileLat(t.y + 1, n) };
  }

  // A point's pixel in a tile of `px` pixels, or null outside it.
  function pixelIn(t, lon, lat, px) {
    var n = Math.pow(2, t.z);
    var r = clamp(lat, -85, 85) * Math.PI / 180;
    var fx = ((normLon(lon) + 180) / 360 * n - t.x) * px;
    var fy = ((1 - Math.log(Math.tan(r) + 1 / Math.cos(r)) / Math.PI) / 2 * n - t.y) * px;
    if (fx < 0 || fy < 0 || fx >= px || fy >= px) return null;
    return { x: Math.floor(fx), y: Math.floor(fy) };
  }

  // The nowcast tile's zoom for a camera height in metres: about one and a
  // half views wide, zoom 3 to 6.
  function zoomFor(heightM) {
    var h = finite(heightM) && heightM > 1 ? heightM : 2e7;
    return clamp(Math.floor(Math.log(EARTH_M / (h * 1.5)) / Math.LN2), NOWCAST_MIN_Z,
      NOWCAST_MAX_Z);
  }

  // A Mercator tile image to geographic rows (a Cesium rectangle material is
  // linear in latitude), hatched: only diagonal stripes keep their colour, so
  // the estimate never reads as observed radar. Every other pixel gets a faint
  // tint, since Cesium never picks a fully transparent fragment and the whole
  // box has to answer a click.
  function hatchedImage(rgba, w, h, t, outH) {
    outH = outH || h;
    var n = Math.pow(2, t.z);
    var box = tileBox(t);
    var out = new Uint8ClampedArray(w * outH * 4);
    for (var j = 0; j < outH; j++) {
      var lat = box.north - (j + 0.5) / outH * (box.north - box.south);
      var r = lat * Math.PI / 180;
      var my = (1 - Math.log(Math.tan(r) + 1 / Math.cos(r)) / Math.PI) / 2 * n - t.y;
      var sy = clamp(Math.floor(my * h), 0, h - 1);
      for (var i = 0; i < w; i++) {
        var p = (sy * w + i) * 4, q = (j * w + i) * 4;
        if ((i + j) % HATCH >= HATCH_ON || !rgba[p + 3]) {
          out[q] = TINT[0]; out[q + 1] = TINT[1]; out[q + 2] = TINT[2]; out[q + 3] = TINT[3];
          continue;
        }
        out[q] = rgba[p]; out[q + 1] = rgba[p + 1]; out[q + 2] = rgba[p + 2];
        out[q + 3] = Math.round(rgba[p + 3] * 0.9);
      }
    }
    return out;
  }

  var COMPASS = ['N', 'NNE', 'NE', 'ENE', 'E', 'ESE', 'SE', 'SSE', 'S', 'SSW', 'SW', 'WSW', 'W',
    'WNW', 'NW', 'NNW'];

  // The median motion as { kmh, toDeg, toward } at a tile and latitude.
  function motionSpeed(mo, t, lat, dtS) {
    var mpp = EARTH_M * Math.cos(clamp(lat, -85, 85) * Math.PI / 180) /
      (TILE_PX * Math.pow(2, t.z));
    var east = mo.medianU, north = -mo.medianV;
    var kmh = Math.sqrt(east * east + north * north) * mpp / dtS * 3.6;
    var deg = (Math.atan2(east, north) * 180 / Math.PI + 360) % 360;
    return { kmh: Math.round(kmh), toDeg: Math.round(deg) % 360,
      toward: COMPASS[Math.round(deg / 22.5) % 16] };
  }

  function nowcastLabel(leadMin) { return NOWCAST_LABEL + ' +' + leadMin + ' min'; }

  // The card for a click on the nowcast. info: { lead, validMs, aMs, bMs, z,
  // motion, here: ['rain' | 'dry'] or null, meteo: { times, mm } or a sentence }.
  function nowcastCard(info) {
    var rows = [
      ['ESTIMATE', 'Radar echoes moved along their last ' + Math.round(info.dtMin || 10) +
        ' minutes of motion. Not an observation and not a weather model.'],
      ['LEAD', '+' + info.lead + ' min, for ' + clockLabel(info.validMs)]
    ];
    if (info.here) {
      rows.push(['HERE, NOWCAST', NOWCAST_LEADS.map(function (l, i) {
        return '+' + l + ' ' + info.here[i];
      }).join(', ') + ' (estimate)']);
    } else {
      rows.push(['HERE, NOWCAST', 'Click inside the dashed box for the nowcast at a point.']);
    }
    if (info.meteo && typeof info.meteo === 'object') {
      rows.push(['HERE, OPEN-METEO', info.meteo.times.map(function (t, i) {
        var mm = info.meteo.mm[i];
        return clockLabel(t).replace(' UTC', '') + ' ' + (finite(mm) ? mm.toFixed(1) : '?') + ' mm';
      }).join(', ') + ' UTC (model, mm per 15 min)']);
    } else if (typeof info.meteo === 'string') {
      rows.push(['HERE, OPEN-METEO', info.meteo]);
    }
    if (info.motion) {
      rows.push(['MOTION', info.motion.kmh + ' km/h toward ' + info.motion.toward + ' (' +
        info.motion.toDeg + ' deg), median of ' + info.valid + ' rain blocks']);
    }
    rows.push(['BASED ON', 'RainViewer frames ' + clockLabel(info.aMs) + ' and ' +
      clockLabel(info.bMs) + ', tile zoom ' + info.z]);
    rows.push(['METHOD', 'Block matching on 8 x 8 blocks of the 512 px tile, then ' +
      'semi-Lagrangian extrapolation (the pysteps baseline). Rain moving in from outside ' +
      'the box is missing, and growth or decay is not modelled.']);
    rows.push(['SOURCE', 'Weather data by RainViewer; point rain by Open-Meteo.com (CC BY 4.0)']);
    return { name: NOWCAST_LABEL, type: 'radar nowcast (estimate)', rows: rows };
  }

  function meteoUrl(lat, lon) {
    return OPEN_METEO + '?latitude=' + lat.toFixed(3) + '&longitude=' + lon.toFixed(3) +
      '&minutely_15=precipitation&forecast_minutely_15=5&timezone=GMT&timeformat=unixtime';
  }

  // Open-Meteo's answer as { times (ms), mm }, or null.
  function parseMeteo(data) {
    var m15 = data && data.minutely_15;
    if (!m15 || !Array.isArray(m15.time) || !Array.isArray(m15.precipitation)) return null;
    var times = [], mm = [];
    m15.time.slice(0, 5).forEach(function (t, i) {
      if (!finite(t)) return;
      times.push(t * 1000);
      var v = m15.precipitation[i];
      mm.push(finite(v) ? v : null);
    });
    return times.length ? { times: times, mm: mm } : null;
  }

  function makeBudget(limit, windowMs) {
    var stamps = [];
    return {
      take: function (now) {
        while (stamps.length && now - stamps[0] >= windowMs) stamps.shift();
        if (stamps.length >= limit) return false;
        stamps.push(now);
        return true;
      },
      refund: function () { stamps.pop(); }
    };
  }

  // ---------------------------------------------------------------------
  // Browser pixel access (replaceable in the tests)
  // ---------------------------------------------------------------------

  var canvasFactory = function (w, h) {
    var c = global.document.createElement('canvas');
    c.width = w;
    c.height = h;
    return c;
  };

  var pixelLoader = function (url) {
    return new Promise(function (resolve, reject) {
      var Img = global.Image;
      if (typeof Img !== 'function') { reject(new Error('no image support')); return; }
      var img = new Img();
      img.crossOrigin = 'anonymous';
      img.onload = function () {
        try {
          var c = canvasFactory(img.width, img.height);
          var g = c.getContext('2d', { willReadFrequently: true });
          g.drawImage(img, 0, 0);
          resolve({ width: img.width, height: img.height,
            data: g.getImageData(0, 0, img.width, img.height).data });
        } catch (e) {
          reject(e);
        }
      };
      img.onerror = function () { reject(new Error('the radar tile did not load')); };
      img.src = url;
    });
  };

  function toCanvas(rgba, w, h) {
    var c = canvasFactory(w, h);
    var g = c.getContext('2d');
    var id = g.createImageData(w, h);
    id.data.set(rgba);
    g.putImageData(id, 0, 0);
    return c;
  }

  function sentence(msg) {
    var e = new Error(msg);
    e.sentence = msg;
    return e;
  }

  // ---------------------------------------------------------------------
  // DOM
  // ---------------------------------------------------------------------

  var CSS = [
    '.sdaloops-row { display: flex; align-items: center; gap: 6px; margin: 4px 0; font-size: 10px; flex-wrap: wrap; }',
    '.sdaloops-row select, .sdaloops-row input[type=date], .sdaloops-row input[type=time] { background: rgba(0,0,0,0.6); color: inherit; border: 1px solid rgba(138,180,248,0.3); font: inherit; font-size: 10px; max-width: 100%; }',
    '.sdaloops-row input[type=range] { flex: 1; }',
    '.sdaloops-status, .sdaloops-nowcast-status { font-size: 9px; letter-spacing: 0.5px; margin: 3px 0; min-height: 1.2em; }',
    '.sdaloops-credit { font-size: 8px; margin-top: 6px; opacity: 0.7; }',
    '.sdaloops-nowcast-note { font-size: 9px; opacity: 0.8; margin: 3px 0; }',
    '.sdaloops-nowcast { border-top: 1px dashed rgba(127,212,255,0.4); margin-top: 6px; padding-top: 4px; }'
  ].join('\n');

  function el(tag, cls, text) {
    var n = global.document.createElement(tag);
    if (cls) n.className = cls;
    if (text !== undefined) n.textContent = text;
    return n;
  }

  function dateValue(ms) {
    var d = new Date(ms);
    return d.getUTCFullYear() + '-' + pad2(d.getUTCMonth() + 1) + '-' + pad2(d.getUTCDate());
  }

  function timeValue(ms) {
    var d = new Date(ms);
    return pad2(d.getUTCHours()) + ':' + pad2(d.getUTCMinutes());
  }

  // ---------------------------------------------------------------------
  // The module
  // ---------------------------------------------------------------------

  function createModule(ctx) {
    var C = global.Cesium;
    var viewer = ctx.viewer;
    var m = {
      enabled: false, source: 'iem', hours: DEFAULT_HOURS, endMs: null,
      frames: [], layers: {}, index: 0, playing: false, timer: null, liveTimer: null,
      opacity: DEFAULT_OPACITY, errors: 0, seq: 0, shownAt: 0, step: null, rv: null,
      coverage: null, ui: {}, line: '',
      rvBudget: makeBudget(RV_BUDGET, 60000),
      nc: { seq: 0, result: null, lead: 0, entities: [], canvases: [], playing: false,
        timer: null, busy: false }
    };

    function now() { return clockFn(); }
    function later(fn, ms) { return global.setTimeout(fn, ms); }
    function cancel(id) { if (id) global.clearTimeout(id); }

    function note(msg) {
      try { if (typeof ctx.addIntelItem === 'function') ctx.addIntelItem(msg); } catch (e) {
        /* keep going */
      }
    }

    function setStatus(msg) {
      m.line = msg;
      if (m.ui.status) m.ui.status.textContent = msg;
    }

    function setNowcastStatus(msg) {
      if (m.ui.ncStatus) m.ui.ncStatus.textContent = msg;
    }

    // -- loop layers ------------------------------------------------------

    function provider(frame) {
      var src = SOURCES[m.source];
      var opts = {
        url: frame.url,
        tilingScheme: new C.WebMercatorTilingScheme(),
        maximumLevel: src.maximumLevel,
        credit: new C.Credit(src.credit)
      };
      if (src.tilePx) { opts.tileWidth = src.tilePx; opts.tileHeight = src.tilePx; }
      if (src.box && m.source === 'iem') {
        opts.rectangle = C.Rectangle.fromDegrees(src.box[0], src.box[1], src.box[2], src.box[3]);
      }
      var inner = new C.UrlTemplateImageryProvider(opts);
      if (inner.errorEvent && typeof inner.errorEvent.addEventListener === 'function') {
        inner.errorEvent.addEventListener(function () {
          m.errors += 1;
          statusLine();
        });
      }
      if (m.source === 'rainviewer' && typeof inner.requestImage === 'function') {
        var raw = inner.requestImage;
        inner.requestImage = function (x, y, level, request) {
          if (!m.rvBudget.take(now())) return undefined;
          var out = raw.call(inner, x, y, level, request);
          if (out === undefined) m.rvBudget.refund();
          return out;
        };
      }
      var clouds = global.SDAClouds;
      if (src.cloudsOnly && clouds && typeof clouds.CloudProvider === 'function') {
        return new clouds.CloudProvider(inner, {});
      }
      return inner;
    }

    function layerFor(frame) {
      var layer = m.layers[frame.iso];
      if (layer) return layer;
      layer = new C.ImageryLayer(provider(frame), { alpha: 0, show: false });
      viewer.imageryLayers.add(layer);
      m.layers[frame.iso] = layer;
      return layer;
    }

    function dropLayer(iso) {
      var layer = m.layers[iso];
      delete m.layers[iso];
      try {
        if (layer && viewer.imageryLayers.contains(layer)) viewer.imageryLayers.remove(layer, true);
      } catch (e) { /* already gone */ }
    }

    function showFrame(i) {
      var n = m.frames.length;
      if (!n || !m.enabled) return;
      i = finite(i) ? ((Math.round(i) % n) + n) % n : n - 1;
      m.index = i;
      var ahead = {};
      for (var k = 1; k <= (m.playing ? PRELOAD : 1) && k < n; k++) {
        ahead[m.frames[(i + k) % n].iso] = true;
      }
      m.frames.forEach(function (f, j) {
        var layer = m.layers[f.iso];
        if (j === i) {
          layer = layerFor(f);
          layer.show = true;
          layer.alpha = m.opacity / 100;
        } else if (ahead[f.iso]) {
          layer = layerFor(f);
          layer.show = true;
          layer.alpha = 0;
        } else if (layer) {
          layer.show = false;
          layer.alpha = 0;
        }
      });
      var cur = m.frames[i];
      if (m.ui.frame) m.ui.frame.textContent = frameLabel(cur.iso);
      if (m.ui.slider) {
        m.ui.slider.max = String(n - 1);
        m.ui.slider.value = String(i);
      }
      if (m.ui.sliderVal) m.ui.sliderVal.textContent = (i + 1) + '/' + n;
    }

    function tick() {
      m.timer = null;
      if (!m.playing || !m.enabled || !m.frames.length) return;
      var globe = viewer.scene && viewer.scene.globe;
      var loaded = !globe || globe.tilesLoaded !== false;
      if (!loaded && now() - m.shownAt < MAX_WAIT_MS) {
        m.timer = later(tick, RECHECK_MS);
        return;
      }
      showFrame(m.index + 1);
      m.shownAt = now();
      m.timer = later(tick, m.index === m.frames.length - 1 ? timing.holdMs : timing.frameMs);
    }

    function play(on) {
      on = !!on && m.enabled && m.frames.length > 1;
      cancel(m.timer);
      m.timer = null;
      m.playing = on;
      if (m.ui.play) m.ui.play.textContent = on ? 'PAUSE' : 'PLAY';
      showFrame(m.index);
      if (on) {
        m.shownAt = now();
        m.timer = later(tick, timing.frameMs);
      }
    }

    function setOpacity(v) {
      var n = Number(v);
      m.opacity = finite(n) ? clamp(Math.round(n), 0, 100) : DEFAULT_OPACITY;
      if (m.ui.opacity) m.ui.opacity.value = String(m.opacity);
      if (m.ui.opacityVal) m.ui.opacityVal.textContent = m.opacity + '%';
      var cur = m.frames[m.index];
      var layer = cur && m.layers[cur.iso];
      if (layer && layer.show) layer.alpha = m.opacity / 100;
    }

    function statusLine() {
      var src = SOURCES[m.source];
      if (!m.enabled) { setStatus('Off. Real time, not the sim clock.'); return; }
      if (!m.frames.length) return;
      var first = m.frames[0], last = m.frames[m.frames.length - 1];
      var line = src.short + ': ' + m.frames.length + ' frames every ' + m.step + ' min, ' +
        frameLabel(first.iso) + ' to ' + frameLabel(last.iso) + '. ' +
        (m.endMs === null ? 'Live, ' : 'Archive, ') + 'real time, not the sim clock.';
      if (m.errors > 0) {
        line += ' ' + m.errors + (m.errors === 1 ? ' tile' : ' tiles') + ' did not load (' +
          (m.source === 'iem' ? 'IEM has no composite for some of these times'
            : m.source === 'rainviewer' ? 'RainViewer refused or throttled them'
              : 'NASA GIBS has no frame for some of these times') + ').';
      }
      setStatus(line);
    }

    function clearLoop() {
      cancel(m.timer);
      m.timer = null;
      m.playing = false;
      Object.keys(m.layers).forEach(dropLayer);
      m.frames = [];
      m.index = 0;
      if (m.ui.play) m.ui.play.textContent = 'PLAY';
      if (m.ui.frame) m.ui.frame.textContent = '--';
      if (m.ui.sliderVal) m.ui.sliderVal.textContent = '';
    }

    function applyFrames(list) {
      var keep = {};
      list.forEach(function (f) { keep[f.iso] = true; });
      Object.keys(m.layers).forEach(function (iso) { if (!keep[iso]) dropLayer(iso); });
      var wasLast = !m.frames.length || m.index === m.frames.length - 1;
      m.frames = list;
      if (!m.playing || wasLast || m.index >= list.length) m.index = list.length - 1;
      showFrame(m.index);
      statusLine();
      drawCoverage();
    }

    function fetchRainviewer() {
      return global.fetch(RAINVIEWER_INDEX_URL).then(function (resp) {
        if (!resp.ok) throw sentence('RainViewer did not answer (HTTP ' + resp.status + ').');
        return resp.json();
      }).then(function (data) {
        var parsed = parseRainviewer(data);
        if (!parsed) throw sentence('RainViewer listed no radar frames.');
        m.rv = parsed;
        return parsed;
      });
    }

    // Build the frame list for the current source, span and end, and show it.
    function load() {
      var seq = ++m.seq;
      if (!m.enabled) return Promise.resolve(null);
      var src = SOURCES[m.source];
      var t = now();
      var live = m.endMs === null || src.live;
      var end = live ? t - src.lagMin * 60000 : m.endMs;
      var floor = earliestMs(m.source, t);
      m.step = stepFor(m.source, src.maxHours ? Math.min(m.hours, src.maxHours) : m.hours);
      m.errors = 0;
      if (!live && end > t) end = t - src.lagMin * 60000;
      if (floor !== null && end < floor) {
        clearLoop();
        drawCoverage();
        setStatus(src.short + ' reaches back to ' + frameLabel(isoOf(floor)) +
          '; pick a later date.');
        return Promise.resolve(0);
      }
      var times = frames(m.source, end, m.hours).filter(function (iso) {
        return floor === null || msOf(iso) >= floor;
      });
      if (m.source !== 'rainviewer') {
        applyFrames(times.map(function (iso) {
          return { iso: iso, url: frameUrl(m.source, iso) };
        }));
        return Promise.resolve(m.frames.length);
      }
      if (!m.frames.length) setStatus('Loading the RainViewer radar frames...');
      return fetchRainviewer().then(function (idx) {
        if (seq !== m.seq || !m.enabled) return null;
        var list = idx.frames.slice(-Math.floor(src.maxHours * 60 / src.stepMin)).map(function (f) {
          return { iso: f.iso, url: frameUrl('rainviewer', f.iso, idx) };
        });
        applyFrames(list);
        return list.length;
      }).catch(function (e) {
        if (seq !== m.seq || !m.enabled) return null;
        setStatus(e && e.sentence ? e.sentence + ' Trying again in five minutes.'
          : 'RainViewer did not answer (offline); trying again in five minutes.');
        return null;
      });
    }

    // -- click contract: the loop's coverage ---------------------------

    function loopCard() {
      var src = SOURCES[m.source];
      var cur = m.frames[m.index];
      return {
        name: src.short + ' loop',
        type: src.kind === 'radar' ? 'radar loop' : 'satellite loop',
        rows: [
          ['FRAME', cur ? frameLabel(cur.iso) + ' (' + (m.index + 1) + ' of ' +
            m.frames.length + ')' : 'none loaded'],
          ['STEP', m.step ? m.step + ' min' : ''],
          ['SHOWS', src.shows],
          ['CLOCK', m.endMs === null ? 'Live, real time (not the sim clock)'
            : 'Archive, real time (not the sim clock)'],
          ['ARCHIVE', src.archive],
          ['SOURCE', src.credit]
        ]
      };
    }

    function dropCoverage() {
      if (m.coverage) {
        try { viewer.entities.remove(m.coverage); } catch (e) { /* gone */ }
      }
      m.coverage = null;
    }

    function drawCoverage() {
      dropCoverage();
      if (!m.enabled || !m.frames.length || !viewer.entities) return;
      var box = coverage(m.source);
      try {
        m.coverage = viewer.entities.add({
          name: SOURCES[m.source].short + ' loop',
          rectangle: {
            coordinates: C.Rectangle.fromDegrees(box[0], box[1], box[2], box[3]),
            material: C.Color.WHITE.withAlpha(0.01)
          }
        });
        m.coverage.sdaBackground = true;
        m.coverage.sdaPick = function () {
          if (typeof ctx.showInfoCard === 'function') ctx.showInfoCard(loopCard());
        };
      } catch (e) {
        m.coverage = null;
      }
    }

    // -- switches ------------------------------------------------------

    function setEnabled(on) {
      on = !!on;
      if (m.ui.box) m.ui.box.checked = on;
      if (on === m.enabled) return on ? load() : Promise.resolve(null);
      m.enabled = on;
      if (m.liveTimer) { global.clearInterval(m.liveTimer); m.liveTimer = null; }
      if (!on) {
        m.seq++;
        clearLoop();
        dropCoverage();
        statusLine();
        return Promise.resolve(null);
      }
      m.liveTimer = global.setInterval(function () {
        if (m.enabled && (m.endMs === null || SOURCES[m.source].live)) load();
      }, LIVE_REFRESH_MS);
      return load();
    }

    function syncInputs() {
      var src = SOURCES[m.source];
      var ui = m.ui;
      if (ui.source) ui.source.value = m.source;
      if (ui.hours) ui.hours.value = String(m.hours);
      var t = now();
      var floor = earliestMs(m.source, t);
      var shown = m.endMs === null ? t : m.endMs;
      if (ui.date) {
        ui.date.min = floor !== null ? dateValue(floor) : '';
        ui.date.max = dateValue(t);
        ui.date.value = dateValue(shown);
        ui.date.disabled = !!src.live;
      }
      if (ui.time) {
        ui.time.value = timeValue(shown);
        ui.time.disabled = !!src.live;
      }
      if (ui.when) {
        ui.when.textContent = src.live ? 'Live only: the last 2 hours, no archive in ' +
          'RainViewer\'s free API.' : 'Archive: ' + src.archive + '.';
      }
    }

    function setSource(name) {
      if (!SOURCES[name]) return Promise.resolve(null);
      var changed = name !== m.source;
      m.source = name;
      if (changed) {
        clearLoop();
        if (SOURCES[name].live) m.endMs = null;
      }
      syncInputs();
      return m.enabled ? load() : Promise.resolve(null);
    }

    function setHours(h) {
      h = Number(h);
      if (HOURS.indexOf(h) < 0) return Promise.resolve(null);
      m.hours = h;
      syncInputs();
      return m.enabled ? load() : Promise.resolve(null);
    }

    // End of the loop in ms, or null for live.
    function setEnd(ms) {
      m.endMs = finite(ms) ? ms : null;
      syncInputs();
      return m.enabled ? load() : Promise.resolve(null);
    }

    function endFromInputs() {
      var d = m.ui.date && m.ui.date.value;
      var tm = (m.ui.time && m.ui.time.value) || '00:00';
      var t = Date.parse(String(d) + 'T' + String(tm) + ':00Z');
      if (!finite(t)) {
        setStatus('Pick a date and a UTC time for the end of the loop.');
        return Promise.resolve(null);
      }
      if (!m.enabled) setEnabled(true);
      return setEnd(t);
    }

    // weather.js hands its radar here when its source is set to NEXRAD.
    function showUsRadar(on) {
      if (!on) {
        if (m.source === 'iem') setEnabled(false);
        return true;
      }
      m.hours = DEFAULT_HOURS;
      m.endMs = null;
      if (m.ui.root) m.ui.root.classList.remove('collapsed');
      setSource('iem');
      setEnabled(true);
      return true;
    }

    // -- nowcast -------------------------------------------------------

    function viewPoint() {
      var cam = viewer.camera;
      var height = cam && cam.positionCartographic ? cam.positionCartographic.height : null;
      try {
        var canvas = viewer.scene && viewer.scene.canvas;
        if (canvas && typeof cam.pickEllipsoid === 'function' && C.Cartesian2) {
          var hit = cam.pickEllipsoid(new C.Cartesian2(canvas.clientWidth / 2,
            canvas.clientHeight / 2));
          if (hit) {
            var cg = C.Cartographic.fromCartesian(hit);
            return { lon: cg.longitude * 180 / Math.PI, lat: cg.latitude * 180 / Math.PI,
              height: height };
          }
        }
      } catch (e) { /* fall back to the camera's own point */ }
      if (!cam || !cam.positionCartographic) return null;
      return { lon: cam.positionCartographic.longitude * 180 / Math.PI,
        lat: cam.positionCartographic.latitude * 180 / Math.PI, height: height };
    }

    function clearNowcast() {
      var nc = m.nc;
      nc.seq++;
      cancel(nc.timer);
      nc.timer = null;
      nc.playing = false;
      nc.entities.forEach(function (e) {
        try { viewer.entities.remove(e); } catch (err) { /* gone */ }
      });
      nc.entities = [];
      nc.canvases = [];
      nc.result = null;
      nc.busy = false;
      if (m.ui.ncRun) m.ui.ncRun.textContent = 'NOWCAST 60 MIN';
      if (m.ui.ncPlay) m.ui.ncPlay.textContent = 'PLAY';
      if (m.ui.ncLeadVal) m.ui.ncLeadVal.textContent = '';
      setNowcastStatus('');
    }

    function nowcastAt(lon, lat) {
      var r = m.nc.result;
      if (!r) return null;
      var px = pixelIn(r.tile, lon, lat, r.w);
      if (!px) return null;
      return r.outs.map(function (img) {
        for (var dy = -1; dy <= 1; dy++) {
          for (var dx = -1; dx <= 1; dx++) {
            var x = clamp(px.x + dx, 0, r.w - 1), y = clamp(px.y + dy, 0, r.h - 1);
            if (img[(y * r.w + x) * 4 + 3]) return 'rain';
          }
        }
        return 'dry';
      });
    }

    function fetchMeteo(lat, lon) {
      var ask = global.fetch(meteoUrl(lat, lon)).then(function (resp) {
        if (resp.status === 429) return 'Open-Meteo\'s free allowance is used up for now.';
        if (!resp.ok) return 'Open-Meteo did not answer (HTTP ' + resp.status + ').';
        return resp.json().then(function (data) {
          return parseMeteo(data) || 'Open-Meteo has no 15-minute precipitation here.';
        });
      }).catch(function () { return 'Open-Meteo did not answer (offline).'; });
      var wait = new Promise(function (resolve) {
        global.setTimeout(function () { resolve('Open-Meteo did not answer in time.'); },
          METEO_WAIT_MS);
      });
      return Promise.race([ask, wait]);
    }

    function pickNowcast(clickPos) {
      var r = m.nc.result;
      if (!r) return Promise.resolve(null);
      var point = null;
      try {
        var hit = clickPos && viewer.camera.pickEllipsoid
          ? viewer.camera.pickEllipsoid(clickPos) : null;
        if (hit) {
          var cg = C.Cartographic.fromCartesian(hit);
          point = { lon: cg.longitude * 180 / Math.PI, lat: cg.latitude * 180 / Math.PI };
        }
      } catch (e) { point = null; }
      var lead = NOWCAST_LEADS[m.nc.lead];
      var info = { lead: lead, validMs: r.bMs + lead * 60000, aMs: r.aMs, bMs: r.bMs,
        dtMin: r.dtS / 60, z: r.tile.z, motion: r.motion, valid: r.mo.valid,
        here: point ? nowcastAt(point.lon, point.lat) : null, meteo: null };
      var meteo = point ? fetchMeteo(point.lat, point.lon) : Promise.resolve(null);
      return meteo.then(function (answer) {
        info.meteo = answer;
        var card = nowcastCard(info);
        if (typeof ctx.showInfoCard === 'function') ctx.showInfoCard(card);
        return card;
      });
    }

    function drawLead(i) {
      var nc = m.nc;
      var r = nc.result;
      if (!r) return;
      i = clamp(finite(i) ? Math.round(i) : 0, 0, NOWCAST_LEADS.length - 1);
      nc.lead = i;
      var lead = NOWCAST_LEADS[i];
      if (!nc.canvases[i]) {
        nc.canvases[i] = toCanvas(hatchedImage(r.outs[i], r.w, r.h, r.tile, r.h), r.w, r.h);
      }
      if (nc.label && nc.label.label) nc.label.label.text = nowcastLabel(lead);
      if (m.ui.ncLead) m.ui.ncLead.value = String(i);
      if (m.ui.ncLeadVal) {
        m.ui.ncLeadVal.textContent = '+' + lead + ' min';
      }
      if (viewer.scene && typeof viewer.scene.requestRender === 'function') {
        viewer.scene.requestRender();
      }
    }

    function drawNowcast() {
      var nc = m.nc;
      var r = nc.result;
      var box = tileBox(r.tile);
      var colour = C.Color.fromCssColorString(NOWCAST_COLOUR);
      var pick = function (pos) { return pickNowcast(pos); };
      // One material for every lead: its image is read each frame, so stepping
      // the lead swaps a texture and never rebuilds the ground geometry.
      var rect = viewer.entities.add({
        name: NOWCAST_LABEL,
        rectangle: {
          coordinates: C.Rectangle.fromDegrees(box.west, box.south, box.east, box.north),
          material: new C.ImageMaterialProperty({
            image: new C.CallbackProperty(function () { return nc.canvases[nc.lead]; }, false),
            transparent: true
          })
        }
      });
      var ring = [[box.west, box.north], [box.east, box.north], [box.east, box.south],
        [box.west, box.south], [box.west, box.north]].map(function (p) {
        return C.Cartesian3.fromDegrees(p[0], p[1]);
      });
      var outline = viewer.entities.add({
        name: NOWCAST_LABEL + ' area',
        polyline: {
          positions: ring, width: 2, clampToGround: true,
          material: new C.PolylineDashMaterialProperty({ color: colour, dashLength: 14 })
        }
      });
      var label = viewer.entities.add({
        name: NOWCAST_LABEL,
        position: C.Cartesian3.fromDegrees((box.west + box.east) / 2, box.north),
        label: {
          text: nowcastLabel(NOWCAST_LEADS[0]), font: '12px monospace', fillColor: colour,
          showBackground: true, backgroundColor: C.Color.BLACK.withAlpha(0.65),
          verticalOrigin: C.VerticalOrigin ? C.VerticalOrigin.BOTTOM : undefined,
          disableDepthTestDistance: Number.POSITIVE_INFINITY
        }
      });
      [rect, outline, label].forEach(function (e) { e.sdaPick = pick; });
      nc.label = label;
      nc.entities = [rect, outline, label];
      drawLead(0);
    }

    function runNowcast() {
      clearNowcast();
      var nc = m.nc;
      var seq = nc.seq;
      var where = viewPoint();
      if (!where) {
        setNowcastStatus('The view has no point on the Earth to nowcast.');
        return Promise.resolve(null);
      }
      nc.busy = true;
      if (m.ui.ncRun) m.ui.ncRun.textContent = 'CLEAR NOWCAST';
      setNowcastStatus('Reading the two latest RainViewer frames over the view...');
      var tile = tileOf(where.lon, where.lat, zoomFor(where.height));
      var idx, a, b;
      return fetchRainviewer().then(function (got) {
        idx = got;
        if (idx.frames.length < 2) {
          throw sentence('RainViewer lists fewer than two radar frames, so nothing can be moved.');
        }
        a = idx.frames[idx.frames.length - 2];
        b = idx.frames[idx.frames.length - 1];
        if (!(b.time - a.time > 0 && b.time - a.time <= 1800)) {
          throw sentence('The two latest RainViewer frames are too far apart to extrapolate.');
        }
        var url = function (f) {
          return rainviewerTileUrl(idx.host, f.path).replace('{z}', tile.z)
            .replace('{x}', tile.x).replace('{y}', tile.y);
        };
        return Promise.all([pixelLoader(url(a)), pixelLoader(url(b))]);
      }).then(function (imgs) {
        if (seq !== nc.seq) return null;
        var w = imgs[1].width, h = imgs[1].height;
        if (!w || !h || imgs[0].width !== w || imgs[0].height !== h) {
          throw sentence('The RainViewer tiles came back in different sizes.');
        }
        var prev = intensityField(imgs[0].data, w, h);
        var cur = intensityField(imgs[1].data, w, h);
        var mo = blockMotion(prev, cur, w, h, { blocks: NOWCAST_BLOCKS, radius: NOWCAST_RADIUS,
          sample: NOWCAST_SAMPLE });
        if (!mo.valid) {
          throw sentence('No rain on RainViewer\'s radar in this tile (zoom ' + tile.z +
            '), so there is nothing to move.');
        }
        var dtS = b.time - a.time;
        var steps = NOWCAST_LEADS.map(function (l) { return l * 60 / dtS; });
        var outs = extrapolate(imgs[1].data, w, h, mo, steps);
        var box = tileBox(tile);
        nc.result = { tile: tile, w: w, h: h, mo: mo, outs: outs, dtS: dtS,
          aMs: a.time * 1000, bMs: b.time * 1000,
          motion: motionSpeed(mo, tile, (box.north + box.south) / 2, dtS) };
        nc.busy = false;
        drawNowcast();
        var line = NOWCAST_LABEL + ': radar moved ' + nc.result.motion.kmh + ' km/h toward ' +
          nc.result.motion.toward + ', carried 10 to 60 min past ' + clockLabel(b.time * 1000) +
          ' (block matching on ' + mo.valid + ' rain blocks). Drawn hatched; click it to ' +
          'compare with Open-Meteo.';
        setNowcastStatus(line);
        note(NOWCAST_LABEL + ' drawn from RainViewer ' + clockLabel(b.time * 1000));
        return nc.result;
      }).catch(function (e) {
        if (seq !== nc.seq) return null;
        nc.busy = false;
        if (m.ui.ncRun) m.ui.ncRun.textContent = 'NOWCAST 60 MIN';
        setNowcastStatus(e && e.sentence ? e.sentence
          : 'The nowcast did not run: the RainViewer frames did not load (' +
            ((e && e.message) || 'offline') + ').');
        return null;
      });
    }

    function nowcastTick() {
      var nc = m.nc;
      nc.timer = null;
      if (!nc.playing || !nc.result) return;
      drawLead((nc.lead + 1) % NOWCAST_LEADS.length);
      nc.timer = later(nowcastTick, nc.lead === NOWCAST_LEADS.length - 1
        ? timing.holdMs : timing.frameMs * 2);
    }

    function playNowcast(on) {
      var nc = m.nc;
      cancel(nc.timer);
      nc.timer = null;
      nc.playing = !!on && !!nc.result;
      if (m.ui.ncPlay) m.ui.ncPlay.textContent = nc.playing ? 'PAUSE' : 'PLAY';
      if (nc.playing) nc.timer = later(nowcastTick, timing.frameMs * 2);
    }

    // -- panel ---------------------------------------------------------

    function button(text, cls, fn) {
      var b = el('button', 'preset-btn ' + cls, text);
      b.type = 'button';
      b.addEventListener('click', fn);
      return b;
    }

    function slider(min, max, value, fn) {
      var input = el('input');
      input.type = 'range';
      input.min = String(min);
      input.max = String(max);
      input.step = '1';
      input.value = String(value);
      input.addEventListener('input', function () { fn(input.value); });
      return input;
    }

    function buildPanel() {
      var ui = m.ui;
      var root = el('div', 'panel collapsed sdaloops');
      root.appendChild(el('h3', null, PANEL_TITLE));
      var body = el('div', 'panel-body');
      root.appendChild(body);
      ui.root = root;

      var r1 = el('div', 'sdaloops-row');
      var lab = el('label', 'layer-toggle');
      ui.box = el('input', 'sdaloops-enable');
      ui.box.type = 'checkbox';
      ui.box.addEventListener('change', function () { setEnabled(!!ui.box.checked); });
      lab.appendChild(ui.box);
      lab.appendChild(el('span', null, 'Show the loop'));
      r1.appendChild(lab);
      body.appendChild(r1);

      var r2 = el('div', 'sdaloops-row');
      ui.source = el('select', 'sdaloops-source');
      ORDER.forEach(function (k) {
        var o = el('option', null, SOURCES[k].label);
        o.value = k;
        ui.source.appendChild(o);
      });
      ui.source.addEventListener('change', function () { setSource(ui.source.value); });
      r2.appendChild(ui.source);
      body.appendChild(r2);

      var r3 = el('div', 'sdaloops-row');
      r3.appendChild(el('span', null, 'SPAN'));
      ui.hours = el('select', 'sdaloops-hours');
      HOURS.forEach(function (h) {
        var o = el('option', null, h + ' h');
        o.value = String(h);
        ui.hours.appendChild(o);
      });
      ui.hours.addEventListener('change', function () { setHours(ui.hours.value); });
      r3.appendChild(ui.hours);
      r3.appendChild(el('span', null, 'ENDING'));
      ui.date = el('input', 'sdaloops-date');
      ui.date.type = 'date';
      r3.appendChild(ui.date);
      ui.time = el('input', 'sdaloops-time');
      ui.time.type = 'time';
      r3.appendChild(ui.time);
      r3.appendChild(el('span', null, 'UTC'));
      body.appendChild(r3);

      var r4 = el('div', 'sdaloops-row');
      ui.go = button('GO', 'sdaloops-go', function () { endFromInputs(); });
      ui.now = button('NOW', 'sdaloops-now', function () {
        if (!m.enabled) setEnabled(true);
        setEnd(null);
      });
      r4.appendChild(ui.go);
      r4.appendChild(ui.now);
      ui.when = el('span', 'sdaloops-when', '');
      ui.when.style.fontSize = '9px';
      r4.appendChild(ui.when);
      body.appendChild(r4);

      var r5 = el('div', 'sdaloops-row');
      ui.play = button('PLAY', 'sdaloops-play', function () { play(!m.playing); });
      r5.appendChild(ui.play);
      ui.frame = el('span', 'sdaloops-frame', '--');
      r5.appendChild(ui.frame);
      body.appendChild(r5);

      var r6 = el('div', 'sdaloops-row slider-row');
      r6.appendChild(el('label', null, 'FRAME'));
      ui.slider = slider(0, 0, 0, function (v) { play(false); showFrame(Number(v)); });
      r6.appendChild(ui.slider);
      ui.sliderVal = el('span', 'val', '');
      r6.appendChild(ui.sliderVal);
      body.appendChild(r6);

      var r7 = el('div', 'sdaloops-row slider-row');
      r7.appendChild(el('label', null, 'OPACITY'));
      ui.opacity = slider(0, 100, m.opacity, setOpacity);
      r7.appendChild(ui.opacity);
      ui.opacityVal = el('span', 'val', m.opacity + '%');
      r7.appendChild(ui.opacityVal);
      body.appendChild(r7);

      ui.status = el('div', 'sdaloops-status', '');
      body.appendChild(ui.status);

      var nc = el('div', 'sdaloops-nowcast');
      var r8 = el('div', 'sdaloops-row');
      ui.ncRun = button('NOWCAST 60 MIN', 'sdaloops-nowcast-run', function () {
        if (m.nc.result || m.nc.busy) clearNowcast(); else runNowcast();
      });
      r8.appendChild(ui.ncRun);
      ui.ncPlay = button('PLAY', 'sdaloops-nowcast-play', function () {
        playNowcast(!m.nc.playing);
      });
      r8.appendChild(ui.ncPlay);
      nc.appendChild(r8);
      var r9 = el('div', 'sdaloops-row slider-row');
      r9.appendChild(el('label', null, 'LEAD'));
      ui.ncLead = slider(0, NOWCAST_LEADS.length - 1, 0, function (v) {
        playNowcast(false);
        drawLead(Number(v));
      });
      r9.appendChild(ui.ncLead);
      ui.ncLeadVal = el('span', 'val', '');
      r9.appendChild(ui.ncLeadVal);
      nc.appendChild(r9);
      nc.appendChild(el('div', 'sdaloops-nowcast-note', 'An estimate: the latest radar moved ' +
        'along its last 10 minutes of motion over the view, drawn hatched in a dashed box.'));
      ui.ncStatus = el('div', 'sdaloops-nowcast-status', '');
      nc.appendChild(ui.ncStatus);
      body.appendChild(nc);

      body.appendChild(el('div', 'sdaloops-credit', 'US radar: NEXRAD via Iowa Environmental ' +
        'Mesonet. Satellite: NOAA GOES and JMA Himawari via NASA GIBS. Global radar and ' +
        'nowcast: Weather data by RainViewer. Point rain: Open-Meteo.com (CC BY 4.0).'));
      return root;
    }

    var doc = global.document;
    if (doc && !doc.getElementById(STYLE_ID)) {
      var st = doc.createElement('style');
      st.id = STYLE_ID;
      st.textContent = CSS;
      (doc.head || doc.body).appendChild(st);
    }
    m.root = buildPanel();
    syncInputs();
    statusLine();

    m.api = {
      setEnabled: setEnabled, setSource: setSource, setHours: setHours, setEnd: setEnd,
      play: play, showFrame: showFrame, setOpacity: setOpacity, load: load,
      showUsRadar: showUsRadar, runNowcast: runNowcast, clearNowcast: clearNowcast,
      showLead: drawLead, playNowcast: playNowcast, pickNowcast: pickNowcast,
      loopCard: loopCard, tick: tick, endFromInputs: endFromInputs,
      state: function () {
        var shown = Object.keys(m.layers).filter(function (k) { return m.layers[k].show; });
        return {
          enabled: m.enabled, source: m.source, hours: m.hours, endMs: m.endMs, step: m.step,
          frames: m.frames.map(function (f) { return f.iso; }), index: m.index,
          playing: m.playing, layers: Object.keys(m.layers).length, shown: shown.length,
          opacity: m.opacity, errors: m.errors, status: m.line,
          coverage: !!m.coverage,
          nowcast: m.nc.result ? { lead: NOWCAST_LEADS[m.nc.lead], z: m.nc.result.tile.z,
            valid: m.nc.result.mo.valid, motion: m.nc.result.motion,
            entities: m.nc.entities.length } : null
        };
      }
    };
    return m;
  }

  var current = null;

  function init(ctx) {
    try {
      if (!ctx || !ctx.mount || typeof ctx.mount.appendChild !== 'function') return false;
      if (!ctx.viewer || !global.Cesium) return false;
      if (current) current.api.setEnabled(false);
      current = createModule(ctx);
      ctx.mount.appendChild(current.root);
      return true;
    } catch (err) {
      return false;
    }
  }

  function call(name) {
    return function () {
      if (!current) return null;
      return current.api[name].apply(null, arguments);
    };
  }

  global.SDALoops = {
    init: init,
    setEnabled: call('setEnabled'),
    isEnabled: function () { return !!(current && current.enabled); },
    setSource: call('setSource'),
    setHours: call('setHours'),
    setEnd: call('setEnd'),
    play: call('play'),
    showFrame: call('showFrame'),
    setOpacity: call('setOpacity'),
    refresh: call('load'),
    showUsRadar: function (on) { return current ? current.api.showUsRadar(on) : false; },
    runNowcast: call('runNowcast'),
    clearNowcast: call('clearNowcast'),
    showLead: call('showLead'),
    playNowcast: call('playNowcast'),
    pickNowcast: call('pickNowcast'),
    loopCard: call('loopCard'),
    state: call('state'),
    _tick: call('tick'),
    _endFromInputs: call('endFromInputs'),
    _setClock: function (fn) {
      clockFn = typeof fn === 'function' ? fn : function () { return Date.now(); };
    },
    _setTiming: function (t) {
      if (t && t.frameMs >= 0) timing.frameMs = t.frameMs;
      if (t && t.holdMs >= 0) timing.holdMs = t.holdMs;
    },
    _setPixelLoader: function (fn) { if (typeof fn === 'function') pixelLoader = fn; },
    _setCanvasFactory: function (fn) { if (typeof fn === 'function') canvasFactory = fn; },
    SOURCES: SOURCES,
    ORDER: ORDER.slice(),
    HOURS: HOURS.slice(),
    MAX_FRAMES: MAX_FRAMES,
    NOWCAST_LABEL: NOWCAST_LABEL,
    NOWCAST_LEADS: NOWCAST_LEADS.slice(),
    RAINVIEWER_INDEX_URL: RAINVIEWER_INDEX_URL,
    IEM_N0Q_FROM: IEM_N0Q_FROM,
    frames: frames,
    stepFor: stepFor,
    frameUrl: frameUrl,
    frameLabel: frameLabel,
    earliestMs: earliestMs,
    coverage: coverage,
    parseRainviewer: parseRainviewer,
    intensityField: intensityField,
    blockMotion: blockMotion,
    motionAt: motionAt,
    extrapolate: extrapolate,
    tileOf: tileOf,
    tileBox: tileBox,
    pixelIn: pixelIn,
    zoomFor: zoomFor,
    hatchedImage: hatchedImage,
    motionSpeed: motionSpeed,
    nowcastLabel: nowcastLabel,
    nowcastCard: nowcastCard,
    meteoUrl: meteoUrl,
    parseMeteo: parseMeteo
  };
})(typeof window !== 'undefined' ? window : this);
