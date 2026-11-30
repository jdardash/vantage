"""Offline areas (B19): static/js/offline.js and its part of static/sw.js.

offline.js runs under Node's `vm` (tests/globe_vm.py) against fake caches,
localStorage and fetch; the worker runs as GET /sw.js serves it, against the
fakes of tests/test_pwa_live.py with a cache lookup added. Nothing touches the
network.
"""

from __future__ import annotations

import math
import re
from pathlib import Path

import pytest

import sda.routes.worldview as wv
from tests.globe_vm import NODE, run_scenarios, value
from tests.test_pwa_live import PRELUDE as SW_PRELUDE

ROOT = Path(__file__).resolve().parent.parent
TEMPLATES = ROOT / "src" / "sda" / "templates"
STATIC = TEMPLATES / "static"
MODULE = "offline.js"

needs_node = pytest.mark.skipif(NODE is None, reason="node is not installed")

PAGE_PRELUDE = r"""
var STORE = {};
function FakeCache(name) { this.name = name; this.items = {}; }
FakeCache.prototype.put = function (req, res) {
  this.items[typeof req === 'string' ? req : req.url] = res; return Promise.resolve();
};
FakeCache.prototype.match = function (req) {
  return Promise.resolve(this.items[typeof req === 'string' ? req : req.url]);
};
var caches = {
  open: function (n) {
    STORE[n] = STORE[n] || new FakeCache(n); return Promise.resolve(STORE[n]);
  },
  keys: function () { return Promise.resolve(Object.keys(STORE)); },
  delete: function (n) { var had = !!STORE[n]; delete STORE[n]; return Promise.resolve(had); }
};
this.caches = caches;
var LS = {};
this.localStorage = {
  getItem: function (k) { return k in LS ? LS[k] : null; },
  setItem: function (k, v) { LS[k] = String(v); },
  removeItem: function (k) { delete LS[k]; }
};
var FREE = 1e10;
this.navigator = { onLine: true, storage: {
  estimate: function () { return Promise.resolve({ quota: FREE, usage: 0 }); },
  persist: function () { return Promise.resolve(true); } } };
function Response(body, opts) {
  opts = opts || {};
  this.body = body; this.status = opts.status || 200;
  this.ok = this.status >= 200 && this.status < 300;
  var h = opts.headers || {};
  this.headers = { get: function (k) { return h[k] || null; } };
}
Response.prototype.json = function () {
  return Promise.resolve(JSON.parse(typeof this.body === 'string' ? this.body : 'null'));
};
Response.prototype.arrayBuffer = function () {
  var n = typeof this.body === 'string' ? this.body.length : 0;
  return Promise.resolve(new ArrayBuffer(n));
};
// A tile fetch that answers after a turn, counting how many are in flight.
var IN_FLIGHT = 0, MAX_IN_FLIGHT = 0, TILE_FETCHES = [];
var API_ROUTES = {};
window.fetch = function (url, opts) {
  url = String(url);
  if (url.indexOf('http') !== 0) {
    REQUESTS.push(url);
    for (var k in API_ROUTES) if (url.indexOf(k) === 0) {
      var r = API_ROUTES[k];
      return Promise.resolve(new Response(JSON.stringify(r.body), { status: r.status || 200 }));
    }
    return Promise.resolve(new Response('{"detail":"not here"}', { status: 404 }));
  }
  TILE_FETCHES.push({ url: url, mode: opts && opts.mode });
  IN_FLIGHT++; MAX_IN_FLIGHT = Math.max(MAX_IN_FLIGHT, IN_FLIGHT);
  return new Promise(function (resolve) {
    setTimeout(function () {
      IN_FLIGHT--;
      resolve(new Response('tile-bytes',
        { status: 200, headers: { 'Content-Type': 'image/png' } }));
    }, 1);
  });
};
function makeCtx(isStatic) {
  return { viewer: makeViewer(), mount: document.body.appendChild(new El('div')), api: '',
    isStatic: !!isStatic, showInfoCard: function () {} };
}
"""

SMALL_BOX = "{ west: 6.80, south: 45.80, east: 6.95, north: 45.95 }"


def _page(tmp_path: Path, scenarios: dict[str, str]) -> dict:
    return run_scenarios(tmp_path / "page", [MODULE], scenarios, extra_prelude=PAGE_PRELUDE)


def _worker(tmp_path: Path, scenarios: dict[str, str]) -> dict:
    tmp_path.mkdir(parents=True, exist_ok=True)
    worker = tmp_path / "sw-live.js"
    worker.write_text(wv.live_service_worker(), encoding="utf-8")
    patch = r"""
    var _open = caches.open;
    caches.open = function (name) {
      return _open(name).then(function (c) {
        c.match = function (req) {
          var u = typeof req === 'string' ? req : req.url;
          return Promise.resolve(STORE[name][u]);
        };
        return c;
      });
    };
    self.navigator = { onLine: true };
    async function offlineChanged() {
      var w = null;
      LISTENERS.message({ data: { type: 'sda-offline-changed' },
        waitUntil: function (p) { w = p; } });
      await w;
    }
    """
    return run_scenarios(tmp_path / "vm", [str(worker)], scenarios,
                         extra_prelude=SW_PRELUDE + patch)


def _py_tiles(west: float, south: float, east: float, north: float, z: int) -> int:
    """Slippy-map tile count for a box that does not cross the antimeridian."""
    n = 2 ** z

    def x(lon: float) -> int:
        return min(n - 1, max(0, math.floor((lon + 180) / 360 * n)))

    def y(lat: float) -> int:
        lat = max(-85.05112878, min(85.05112878, lat))
        r = math.radians(lat)
        merc = math.log(math.tan(r) + 1 / math.cos(r))
        return min(n - 1, max(0, math.floor((1 - merc / math.pi) / 2 * n)))

    return (x(east - 1e-9) - x(west) + 1) * (y(south) - y(north) + 1)


# --- the plan's four tests ---


@needs_node
def test_tile_count_for_box(tmp_path):
    scen = {
        "counts": r"""
        var O = SDAOffline;
        var world = { west: -180, south: -90, east: 180, north: 90 };
        var box = """ + SMALL_BOX + r""";
        var cross = { west: 179.5, south: -1, east: -179.5, north: 1 };
        var p = O.plan(box, { min: 0, max: 12 }, ['gibs_bluemarble', 'aws_terrain']);
        return {
          world0: O.countTiles(world, 0), world1: O.countTiles(world, 1),
          world3: O.countTiles(world, 3),
          box: [10, 11, 12, 14].map(function (z) { return O.countTiles(box, z); }),
          crossRanges: O.tileRanges(cross, 8).length, cross8: O.countTiles(cross, 8),
          per: p.per_source, tiles: p.tiles, bytes: p.bytes_estimate, refused: p.refused,
          urls: O.tileUrls(p).length,
          avg: O.SOURCES
            .filter(function (s) { return s.id === 'gibs_bluemarble' || s.id === 'aws_terrain'; })
            .map(function (s) { return [s.id, s.avgBytes, s.maxLevel]; })
        };
        """,
    }
    got = value(_page(tmp_path, scen), "counts")
    assert got["world0"] == 1 and got["world1"] == 4 and got["world3"] == 64
    assert got["box"] == [_py_tiles(6.80, 45.80, 6.95, 45.95, z) for z in (10, 11, 12, 14)]
    # Across the antimeridian: two ranges, one tile column each side at level 8.
    assert got["crossRanges"] == 2 and got["cross8"] == 2 * _py_tiles(179.5, -1, 180, 1, 8)

    avg = {i: (b, mx) for i, b, mx in got["avg"]}
    per = {r["id"]: r for r in got["per"]}
    blue = sum(_py_tiles(6.80, 45.80, 6.95, 45.95, z) for z in range(0, 9))
    terrain = sum(_py_tiles(6.80, 45.80, 6.95, 45.95, z) for z in range(0, 13))
    assert per["gibs_bluemarble"]["tiles"] == blue and per["gibs_bluemarble"]["levels"] == [0, 8]
    assert "stops at level 8" in per["gibs_bluemarble"]["note"]
    assert per["aws_terrain"]["tiles"] == terrain
    assert got["tiles"] == blue + terrain == got["urls"]
    assert got["bytes"] == blue * avg["gibs_bluemarble"][0] + terrain * avg["aws_terrain"][0]
    assert got["refused"] is False


@needs_node
def test_refuses_over_limit(tmp_path):
    scen = {
        "big": r"""
        var O = SDAOffline;
        var alps = { west: 5, south: 44, east: 11, north: 48 };
        var p = O.plan(alps, { min: 0, max: 14 }, ['aws_terrain']);
        var err = null;
        try { await O.download(p); } catch (e) { err = e.message; }
        var ok = O.plan(alps, { min: 0, max: 8 }, ['aws_terrain']);
        return { refused: p.refused, reason: p.reason, tiles: p.tiles, urls: O.tileUrls(p).length,
          err: err, fetched: TILE_FETCHES.length, caches: Object.keys(STORE),
          max: O.MAX_TILES, okRefused: ok.refused };
        """,
        "panel": r"""
        var ctx = makeCtx(false);
        SDAOffline.init(ctx);
        SDAOffline.setBox({ west: 5, south: 44, east: 11, north: 48 });
        var inputs = byTag(ctx.mount, 'INPUT')
          .filter(function (i) { return i.type === 'number'; });
        inputs[1].value = '14'; inputs[1].fire('input');
        var go = buttonNamed(ctx.mount, 'DOWNLOAD');
        var big = { text: SDAOffline.estimate(), disabled: go.disabled };
        inputs[1].value = '9'; inputs[1].fire('input');
        return { big: big, small: SDAOffline.estimate(), disabled: go.disabled };
        """,
        "space": r"""
        FREE = 1e6;
        var p = SDAOffline.plan(""" + SMALL_BOX + r""", { min: 0, max: 13 }, ['aws_terrain']);
        var err = null;
        try { await SDAOffline.download(p); } catch (e) { err = e.message; }
        return { err: err, fetched: TILE_FETCHES.length, est: p.bytes_estimate };
        """,
    }
    res = _page(tmp_path, scen)
    got = value(res, "big")
    assert got["max"] == 20000
    assert got["refused"] is True and got["tiles"] > 20000
    assert "20,000" in got["reason"] and "Too big" in got["reason"]
    assert got["urls"] == 0 and got["fetched"] == 0 and got["caches"] == []
    assert got["err"] and "Too big" in got["err"]
    assert got["okRefused"] is False

    panel = value(res, "panel")
    assert "Too big" in panel["big"]["text"] and panel["big"]["disabled"] is True
    assert re.search(r"[\d,]+ tiles, about [\d.]+ (KB|MB|GB) \(an estimate", panel["small"])
    assert panel["disabled"] is False

    space = value(res, "space")
    assert space["fetched"] == 0 and "the browser offers" in space["err"]


@needs_node
def test_disallowed_sources_never_planned(tmp_path):
    scen = {
        "plan": r"""
        var O = SDAOffline;
        var asked = ['osm', 'opentopomap', 'esri', 'swisstopo', 'ion',
          'https://tile.openstreetmap.org/{z}/{x}/{y}.png',
          'https://services.arcgisonline.com/arcgis/rest/services/World_Imagery/MapServer/tile/{z}/{y}/{x}',
          'gibs_bluemarble'];
        var p = O.plan(""" + SMALL_BOX + r""", { min: 0, max: 10 }, asked);
        var urls = O.tileUrls(p);
        var hosts = {};
        urls.forEach(function (u) { hosts[new URL(u).host] = true; });
        return { sources: p.sources, excluded: p.excluded, hosts: Object.keys(hosts),
          allowed: O.SOURCES.map(function (s) { return s.url; }),
          excludedHosts: [].concat.apply([], O.EXCLUDED.map(function (x) { return x.hosts; })) };
        """,
        "panel": r"""
        var ctx = makeCtx(false);
        SDAOffline.init(ctx);
        return ctx.mount.textContent;
        """,
    }
    res = _page(tmp_path, scen)
    got = value(res, "plan")
    assert got["sources"] == ["gibs_bluemarble"]
    assert got["hosts"] == ["gibs.earthdata.nasa.gov"]
    why = {x["id"]: x["why"] for x in got["excluded"]}
    assert len(got["excluded"]) == 7
    assert "forbids bulk" in why["osm"] and "forbids bulk" in why["https://tile.openstreetmap.org/{z}/{x}/{y}.png"]
    assert "GIBS instead" in why["esri"]
    for url in got["allowed"]:
        assert not any(h in url for h in got["excludedHosts"]), url
        for host in ("openstreetmap", "opentopomap", "arcgisonline"):
            assert host not in url

    # The panel says on screen why each excluded source is not offered.
    text = value(res, "panel")
    assert "Not offered for offline use" in text
    for phrase in ("OpenStreetMap", "forbids bulk", "OpenTopoMap", "Esri", "swisstopo",
                   "Cesium World Terrain"):
        assert phrase in text

    # The worker steps in only for the allowed tile prefixes: one per allowed source host.
    worker = (STATIC / "sw.js").read_text(encoding="utf-8")
    prefixes = re.search(r"var OFFLINE_TILE_PREFIXES = \[(.*?)\];", worker, re.S).group(1)
    for banned in ("openstreetmap", "opentopomap", "arcgisonline", "geo.admin.ch", "cesium.com",
                   "google"):
        assert banned not in prefixes
    for url in got["allowed"]:
        assert any(url.startswith(p) for p in re.findall(r"'([^']+)'", prefixes)), url


@needs_node
def test_offline_serves_cache_first(tmp_path):
    scen = r"""
    var tile = 'https://gibs.earthdata.nasa.gov/wmts/epsg3857/best/BlueMarble_ShadedRelief_Bathymetry/default/GoogleMapsCompatible_Level8/3/2/4.jpeg';
    STORE['sda-offline-a1'] = {}; STORE['sda-offline-a1'][tile] = new Response('saved');
    NET[tile] = new Response('net', { type: 'cors' });
    await offlineChanged();
    self.navigator.onLine = false;
    var off = await dispatch(tile);
    var fetchedOffline = FETCHED.indexOf(tile) !== -1;
    self.navigator.onLine = true;
    var on = await dispatch(tile);
    OFFLINE = true;  // says online, but the network fails
    var flaky = await dispatch(tile);
    OFFLINE = false;
    var miss = 'https://gibs.earthdata.nasa.gov/wmts/epsg3857/best/x/1/0/0.jpeg';
    self.navigator.onLine = false;
    NET[miss] = new Response('net miss', { type: 'cors' });
    var unsaved = await dispatch(miss);
    return { off: off, fetchedOffline: fetchedOffline, on: on.body, flaky: flaky.body,
             unsaved: unsaved.body, puts: PUTS };
    """
    got = value(_worker(tmp_path, {"cf": scen}), "cf")
    assert got["off"]["handled"] is True and got["off"]["body"] == "saved"
    assert got["fetchedOffline"] is False
    assert got["on"] == "net" and got["flaky"] == "saved"
    assert got["unsaved"] == "net miss"
    assert got["puts"] == []  # tiles are written by the panel, never by the worker


# --- the worker keeps every earlier rule ---


@needs_node
def test_version_bump_keeps_saved_areas(tmp_path):
    scen = r"""
    STORE['worldview-v32-abc'] = {}; STORE['sda-offline-a1'] = {}; STORE['sda-offline-lib'] = {};
    var w = null;
    LISTENERS.activate({ waitUntil: function (p) { w = p; } });
    await w;
    return Object.keys(STORE).sort();
    """
    got = value(_worker(tmp_path, {"act": scen}), "act")
    assert got == ["sda-offline-a1", "sda-offline-lib"]


@needs_node
def test_saved_area_never_answers_api_or_other_hosts(tmp_path):
    scen = r"""
    var osm = 'https://tile.openstreetmap.org/3/4/2.png';
    var esri = 'https://services.arcgisonline.com/arcgis/rest/services/World_Imagery/MapServer/tile/3/2/4';
    STORE['sda-offline-a1'] = {};
    STORE['sda-offline-a1'][osm] = new Response('stolen');
    STORE['sda-offline-a1'][esri] = new Response('stolen');
    STORE['sda-offline-a1'][ORIGIN + '/api/tles'] = new Response('stale');
    await offlineChanged();
    self.navigator.onLine = false;
    var out = [];
    for (var u of [osm, esri, '/api/tles', '/api/config', '/ws/track', '/mcp']) {
      out.push((await dispatch(u)).handled);
    }
    return out;
    """
    got = value(_worker(tmp_path, {"x": scen}), "x")
    assert got == [False] * 6


@needs_node
def test_no_saved_area_leaves_tiles_alone_online(tmp_path):
    scen = r"""
    await offlineChanged();
    var tile = 'https://s3.amazonaws.com/elevation-tiles-prod/terrarium/3/4/2.png';
    var lib = 'https://cdn.jsdelivr.net/npm/cesium@1.119.0/Build/Cesium/Cesium.js';
    return [(await dispatch(tile)).handled, (await dispatch(lib)).handled];
    """
    assert value(_worker(tmp_path, {"x": scen}), "x") == [False, False]


@needs_node
def test_worker_matches_tiles_by_the_page_key(tmp_path):
    """Cesium percent-encodes FORMAT=image/png; the saved key is the decoded, sorted query."""
    ign = ("https://data.geopf.fr/wmts?SERVICE=WMTS&REQUEST=GetTile&VERSION=1.0.0&LAYER="
           "GEOGRAPHICALGRIDSYSTEMS.PLANIGNV2&STYLE=normal&TILEMATRIXSET=PM&TILEMATRIX=12"
           "&TILEROW=1450&TILECOL=2120&FORMAT=image/png")
    asked = ign.replace("image/png", "image%2Fpng")
    key_js = f"return SDAOffline.canonicalTileUrl('{ign}');"
    page = value(_page(tmp_path / "p", {"k": key_js}), "k")
    scen = f"""
    STORE['sda-offline-a1'] = {{}}; STORE['sda-offline-a1']['{page}'] = new Response('ign saved');
    await offlineChanged();
    self.navigator.onLine = false;
    return [canonicalTileUrl('{asked}'), (await dispatch('{asked}')).body];
    """
    got = value(_worker(tmp_path / "w", {"m": scen}), "m")
    assert got == [page, "ign saved"]


@needs_node
def test_library_files_kept_only_while_an_area_is_saved(tmp_path):
    scen = r"""
    var lib = 'https://cdn.jsdelivr.net/npm/cesium@1.119.0/Build/Cesium/Workers/chunk-ABC.js';
    var opaque = 'https://cdn.jsdelivr.net/npm/cesium@1.119.0/Build/Cesium/Cesium.js';
    NET[lib] = new Response('chunk', { type: 'cors' });
    NET[opaque] = new Response('opaque', { type: 'opaque', status: 0 });
    STORE['sda-offline-a1'] = {};
    await offlineChanged();
    await dispatch(lib); await dispatch(opaque);
    var kept = Object.keys(STORE['sda-offline-lib'] || {});
    OFFLINE = true;
    var back = await dispatch(lib);
    return { kept: kept, back: back.body };
    """
    got = value(_worker(tmp_path, {"lib": scen}), "lib")
    assert got["kept"] == ["https://cdn.jsdelivr.net/npm/cesium@1.119.0/Build/Cesium/Workers/chunk-ABC.js"]
    assert got["back"] == "chunk"


def test_page_and_worker_lists_agree():
    page = (STATIC / "js" / MODULE).read_text(encoding="utf-8")
    worker = (STATIC / "sw.js").read_text(encoding="utf-8")
    libs_page = re.search(r"var LIB_PREFIXES = \[(.*?)\];", page, re.S).group(1)
    libs_worker = re.search(r"var OFFLINE_LIB_PREFIXES = \[(.*?)\];", worker, re.S).group(1)
    assert re.findall(r"'([^']+)'", libs_page) == re.findall(r"'([^']+)'", libs_worker)
    assert "'sda-offline-'" in page and "'sda-offline-'" in worker
    assert "'sda-offline-lib'" in page and "'sda-offline-lib'" in worker
    assert "./static/js/offline.js" in worker
    # The rival-8 rules stand: the API, sockets and MCP are network only.
    assert "var NETWORK_ONLY = ['/api/', '/ws/', '/mcp', '/sw.js'];" in worker


def test_a_library_the_page_asks_for_late_is_saved_by_name():
    """The saver learns the other library files from what the page has loaded so far, and
    the chart library is not loaded until the first chart is drawn."""
    module = (STATIC / "js" / MODULE).read_text(encoding="utf-8")
    globe = (STATIC.parent / "worldview.html").read_text(encoding="utf-8")
    listed = re.search(r"var LIB_FILES = \[(.*?)\];", module, re.S).group(1)
    late = re.findall(r"\bsrc:\s*'(https://[^']+)',\s*integrity:", globe)
    assert late == ["https://cdn.plot.ly/plotly-2.27.0.min.js"]
    assert set(late) <= set(re.findall(r"'([^']+)'", listed))


# --- download, list, remove ---


@needs_node
def test_download_saves_four_at_a_time_then_lists_and_removes(tmp_path):
    scen = r"""
    API_ROUTES['/api/peaks?'] = { body: { peaks: [{ id: 1, name: 'Mont Blanc', lat: 45.83,
      lon: 6.86, elev_m: 4806, prom_m: 4696 }], count: 1 } };
    API_ROUTES['/api/summit/conditions?'] = { body: { name: 'Mont Blanc', days: [
      { date: '2026-11-25', verdict: 'GO', top_reason: 'calm' }] } };
    API_ROUTES['/passes'] = { body: { passes: [{ satellite_name: 'ISS',
      rise_time: '2026-11-25T18:00:00Z', max_elevation_deg: 60, visible: true }] } };
    API_ROUTES['/api/tles'] = { body: { satellites: [{ norad_id: 25544 }],
      source: 'celestrak', settling: true } };
    var p = SDAOffline.plan(""" + SMALL_BOX + r""", { min: 0, max: 11 },
      ['gibs_bluemarble', 'aws_terrain']);
    var seen = [];
    var rec = await SDAOffline.download(p, { name: 'Chamonix', id: 't1',
      onProgress: function (s) { seen.push(s.done); } });
    var cache = STORE['sda-offline-t1'];
    var keys = Object.keys(cache.items);
    var listed = SDAOffline.list();
    var cat = await SDAOffline.savedCatalog();
    var fc = await SDAOffline.savedData('t1', 'forecast');
    var passesCall = REQUESTS.filter(function (u) { return u === '/passes'; }).length;
    var forecastUrl = REQUESTS.filter(function (u) {
      return u.indexOf('/api/summit/conditions?') === 0; })[0];
    await SDAOffline.remove('t1');
    var modes = TILE_FETCHES.map(function (f) { return f.mode; })
      .filter(function (m, i, a) { return a.indexOf(m) === i; });
    function isData(k) { return k.indexOf('offline-area.sda.invalid') >= 0; }
    return { rec: rec, tiles: p.tiles, max: MAX_IN_FLIGHT, modes: modes,
             last: seen[seen.length - 1], progressCalls: seen.length,
             tileKeys: keys.filter(function (k) { return !isData(k); }).length,
             dataKeys: keys.filter(isData).sort(),
             listed: listed.map(function (r) { return r.id; }), cat: cat, fc: fc.name,
             passesCall: passesCall, forecastUrl: forecastUrl,
             after: { list: SDAOffline.list().length, caches: Object.keys(STORE) } };
    """
    got = value(_page(tmp_path, {"dl": scen}), "dl")
    assert got["max"] == 4
    assert got["modes"] == ["cors"]
    assert got["last"] == got["tiles"] == got["progressCalls"] == got["tileKeys"]
    rec = got["rec"]
    assert rec["id"] == "t1" and rec["name"] == "Chamonix"
    assert rec["tiles_saved"] == got["tiles"] and rec["tiles_failed"] == 0
    assert rec["bytes"] == got["tiles"] * len("tile-bytes")
    assert rec["data"] == {"peaks": 1, "forecast": "Mont Blanc", "passes": 3, "catalog": 1}
    assert rec["notes"] == []
    assert got["dataKeys"] == [
        f"https://offline-area.sda.invalid/t1/{k}.json"
        for k in ("catalog", "forecast", "passes", "peaks")
    ]
    assert got["passesCall"] == 3  # one call per object, so one unknown id does not sink the rest
    assert "name=Mont%20Blanc" in got["forecastUrl"] and "days=16" in got["forecastUrl"]
    assert got["listed"] == ["t1"]
    assert got["cat"]["source"].startswith("offline copy saved ")
    # Saved in the server's first minute, so the reply said a download was still out. The
    # globe that opens this copy has no server to wait for and must not be told to.
    assert got["cat"]["settling"] is False
    assert got["fc"] == "Mont Blanc"
    assert got["after"] == {"list": 0, "caches": []}


@needs_node
def test_cancel_discards_the_partial_area(tmp_path):
    scen = r"""
    var p = SDAOffline.plan(""" + SMALL_BOX + r""", { min: 0, max: 12 }, ['aws_terrain']);
    var err = null;
    var job = SDAOffline.download(p, { id: 'c1', onProgress: function (s) {
      if (s.done === 5) SDAOffline.cancel(); } });
    try { await job; } catch (e) { err = e.message; }
    return { err: err, fetched: TILE_FETCHES.length, tiles: p.tiles, caches: Object.keys(STORE),
             list: SDAOffline.list().length };
    """
    got = value(_page(tmp_path, {"c": scen}), "c")
    assert "Cancelled" in got["err"]
    assert got["fetched"] < got["tiles"]
    assert got["caches"] == [] and got["list"] == 0


@needs_node
def test_failures_give_a_sentence_and_the_area_still_saves(tmp_path):
    scen = r"""
    API_ROUTES['/api/peaks?'] = { status: 503, body: { detail: 'No peak catalog imported' } };
    var p = SDAOffline.plan(""" + SMALL_BOX + r""", { min: 0, max: 6 }, ['gibs_bluemarble']);
    var rec = await SDAOffline.download(p, { id: 'f1' });
    window.fetch = function () { return Promise.reject(new TypeError('offline')); };
    var err = null;
    try { await SDAOffline.download(SDAOffline.plan(""" + SMALL_BOX + r""", { min: 0, max: 3 },
      ['gibs_bluemarble']), { id: 'f2' }); } catch (e) { err = e.message; }
    return { notes: rec.notes, err: err, caches: Object.keys(STORE).sort() };
    """
    got = value(_page(tmp_path, {"f": scen}), "f")
    joined = " ".join(got["notes"])
    assert "Peaks not saved: No peak catalog imported" in joined
    assert "Satellite catalog not saved" in joined
    assert "No tile could be fetched" in got["err"]
    assert got["caches"] == ["sda-offline-f1", "sda-offline-lib"]


@needs_node
def test_static_demo_saves_tiles_only(tmp_path):
    scen = r"""
    var p = SDAOffline.plan(""" + SMALL_BOX + r""", { min: 0, max: 4 }, ['gibs_bluemarble']);
    var rec = await SDAOffline.download(p, { id: 's1', isStatic: true });
    return { notes: rec.notes, api: REQUESTS.length };
    """
    got = value(_page(tmp_path, {"s": scen}), "s")
    assert got["api"] == 0 and "only map tiles" in got["notes"][0]


# --- open terrain, the panel, the page hook ---


@needs_node
def test_terrarium_heights_decode_and_sample(tmp_path):
    scen = r"""
    // A 2x2 tile: heights 0, 100, 200, 300 m (Terrarium: R*256 + G + B/256 - 32768).
    function px(h) {
      var v = h + 32768; return [Math.floor(v / 256), Math.floor(v) % 256, 0, 255];
    }
    var rgba = [].concat(px(0), px(100), px(200), px(300));
    var full = Array.from(SDAOffline.terrariumHeights(rgba, 2, { x: 0, y: 0, w: 1 }, 3));
    var quarter = Array.from(SDAOffline.terrariumHeights(rgba, 2, { x: 0.5, y: 0.5, w: 0.5 }, 2));
    return { full: full, quarter: quarter };
    """
    got = value(_page(tmp_path, {"t": scen}), "t")
    assert got["full"] == [0, 50, 100, 100, 150, 200, 200, 250, 300]
    assert got["quarter"] == [150, 200, 250, 300]


@needs_node
def test_saved_area_is_drawn_and_says_what_it_is(tmp_path):
    scen = r"""
    Cesium.CallbackProperty = CallbackProperty;
    var p = SDAOffline.plan(""" + SMALL_BOX + r""", { min: 0, max: 4 }, ['gibs_bluemarble']);
    var ctx = makeCtx(true);
    SDAOffline.init(ctx);
    await SDAOffline.download(p, { id: 'd1', name: 'Trip', isStatic: true });
    await settle();
    var src = ctx.viewer.dataSources.list[0];
    var e = src.entities.values[0];
    return { name: e.name, type: e.properties.type, rows: e.properties.detail_rows,
             text: ctx.mount.textContent };
    """
    got = value(_page(tmp_path, {"d": scen}), "d")
    assert got["name"] == "Offline area: Trip" and got["type"] == "offline area"
    rows = dict(got["rows"])
    assert rows["MEANING"].startswith("An area saved for offline use")
    assert "NASA Blue Marble" in rows["SOURCES"]
    assert "Trip:" in got["text"] and "FLY TO" in got["text"] and "DELETE" in got["text"]


def test_page_wires_the_module_and_the_saved_catalog():
    html = (TEMPLATES / "worldview.html").read_text(encoding="utf-8")
    assert "{ global: 'SDAOffline', mount: 'ext-offline' }" in html
    assert '<div id="ext-offline"></div>' in html
    assert '<script src="static/js/offline.js"></script>' in html
    body = html.split("async function fetchCatalog(group)")[1].split("\n}\n")[0]
    # The saved copy is read only when the network itself fails.
    assert "catch (e)" in body and "SDAOffline.savedCatalog()" in body
    assert body.index("catch (e)") < body.index("SDAOffline.savedCatalog()")
    init = html.split("async function initSatEngine()")[1].split("\n}\n")[0]
    assert "fetchCatalog(satEngine.group)" in init


def test_module_writes_no_markup_and_no_dashes():
    src = (STATIC / "js" / MODULE).read_text(encoding="utf-8")
    assert "innerHTML" not in src
    assert "—" not in src and "–" not in src
    assert src.isascii()
