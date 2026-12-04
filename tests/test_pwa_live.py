"""The live app installs as a PWA: GET /sw.js, its manifest, and the worker's rules.

Route tests use TestClient without entering the lifespan, so no catalog fetch
starts. The worker itself runs under Node's `vm` (tests/globe_vm.py) against
fake caches, clients and fetch defined below, so nothing touches the network.
"""

from __future__ import annotations

import re
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

import sda.routes.worldview as wv
from sda.api import app
from tests.globe_vm import NODE, run_scenarios, value

ROOT = Path(__file__).resolve().parent.parent
TEMPLATES = ROOT / "src" / "sda" / "templates"
STATIC = TEMPLATES / "static"

needs_node = pytest.mark.skipif(NODE is None, reason="node is not installed")


@pytest.fixture()
def client() -> TestClient:
    return TestClient(app)


# --- the plan's three tests ---


def test_sw_served_from_root(client):
    r = client.get("/sw.js")
    assert r.status_code == 200 and "javascript" in r.headers["content-type"]
    assert r.headers["cache-control"] == "no-cache"


def test_sw_never_caches_api():
    src = (STATIC / "sw.js").read_text(encoding="utf-8")
    assert "'/api/'" in src and "'/ws/'" in src


def test_live_page_registers_the_worker():
    html = (TEMPLATES / "worldview.html").read_text(encoding="utf-8")
    body = html.split("function registerServiceWorker()")[1].split("\n}\n")[0]
    assert "IS_STATIC" not in body.split("serviceWorker.register")[0]


# --- the route, the stamp and the manifest ---


def test_live_worker_is_stamped_and_lands_on_the_globe(client):
    src = client.get("/sw.js").text
    stamp = wv.static_tree_stamp()
    assert re.search(r"^var CACHE_VERSION = 'worldview-v\d+-" + stamp + "';$", src, re.M)
    assert "var GLOBE_PAGE = './worldview';" in src
    # The file on disk, which the demo build copies, keeps the demo's globe page.
    disk = (STATIC / "sw.js").read_text(encoding="utf-8")
    assert "var GLOBE_PAGE = './';" in disk


def test_stamp_changes_when_a_static_file_changes(tmp_path, monkeypatch):
    (tmp_path / "static").mkdir()
    (tmp_path / "worldview.html").write_text("<html></html>", encoding="utf-8")
    asset = tmp_path / "static" / "a.js"
    asset.write_text("one", encoding="utf-8")
    monkeypatch.setattr(wv, "STATIC_DIR", tmp_path / "static")
    monkeypatch.setattr(wv, "_WORLDVIEW_TEMPLATE", tmp_path / "worldview.html")
    before = wv.static_tree_stamp()
    asset.write_text("two plus", encoding="utf-8")
    assert wv.static_tree_stamp() != before


def test_live_manifest_starts_at_the_globe(client):
    r = client.get("/manifest.webmanifest")
    assert r.status_code == 200
    assert r.headers["content-type"].startswith("application/manifest+json")
    m = r.json()
    assert m["start_url"] == "/worldview" and m["scope"] == "/"
    assert m["icons"] and all(i["src"].startswith("/static/") for i in m["icons"])
    for icon in m["icons"]:
        assert client.get(icon["src"]).status_code == 200
    # The demo's own manifest is untouched.
    assert client.get("/static/manifest.webmanifest").json()["start_url"] == "../"


def test_page_links_the_live_manifest_and_theme_colour():
    html = (TEMPLATES / "worldview.html").read_text(encoding="utf-8")
    assert '<meta name="theme-color"' in html
    body = html.split("function linkManifest()")[1].split("\n}\n")[0]
    assert "'/manifest.webmanifest'" in body


def test_page_takes_notification_clicks_only_from_this_origin():
    html = (TEMPLATES / "worldview.html").read_text(encoding="utf-8")
    body = html.split("function onServiceWorkerMessage(event)")[1].split("\n}\n")[0]
    assert "'sda-notification-click'" in body
    assert "selectSatellite(id)" in body
    assert "u.origin !== location.origin" in body
    reg = html.split("function registerServiceWorker()")[1].split("\n}\n")[0]
    assert "addEventListener('message', onServiceWorkerMessage)" in reg


# --- the worker's behaviour, under Node vm ---

PRELUDE = r"""
var LISTENERS = {};
var ORIGIN = 'http://127.0.0.1:8088';
function Headers(o) { this.o = {}; for (var k in (o || {})) this.o[k.toLowerCase()] = o[k]; }
Headers.prototype.get = function (k) {
  var v = this.o[String(k).toLowerCase()]; return v === undefined ? null : v; };
function Request(url, opts) {
  opts = opts || {};
  this.url = new URL(url, self.registration.scope).href;
  this.method = opts.method || 'GET';
  this.mode = opts.mode || 'cors';
  this.headers = new Headers(opts.headers);
}
function Response(body, opts) {
  opts = opts || {};
  this.body = body; this.status = opts.status || 200; this.type = opts.type || 'basic';
  this.headers = new Headers(opts.headers);
}
Response.prototype.clone = function () {
  return new Response(this.body,
    { status: this.status, type: this.type, headers: this.headers.o });
};
Response.prototype.text = function () { return Promise.resolve(this.body); };
Response.error = function () { return new Response(null, { status: 0, type: 'error' }); };

var STORE = {};
var PUTS = [];
var caches = {
  open: function (name) {
    var c = STORE[name] = STORE[name] || {};
    return Promise.resolve({
      put: function (req, res) { c[req.url] = res; PUTS.push(req.url); return Promise.resolve(); },
      match: function (req) {
        return Promise.resolve(c[typeof req === 'string' ? req : req.url]); },
      keys: function () {
        return Promise.resolve(Object.keys(c).map(function (u) { return { url: u }; })); },
      delete: function (req) { delete c[req.url]; return Promise.resolve(true); },
      add: function (req) {
        return fetch(req).then(function (r) {
          if (r.status !== 200) throw new Error('missing');
          c[req.url] = r;
        });
      }
    });
  },
  match: function (req) {
    var u = typeof req === 'string' ? req : req.url;
    for (var n in STORE) if (STORE[n][u]) return Promise.resolve(STORE[n][u]);
    return Promise.resolve(undefined);
  },
  keys: function () { return Promise.resolve(Object.keys(STORE)); },
  delete: function (n) { delete STORE[n]; return Promise.resolve(true); }
};

var NET = {};
var FETCHED = [];
var OFFLINE = false;
var SLOW = false;
function fetch(req) {
  var u = typeof req === 'string' ? req : req.url;
  FETCHED.push(u);
  if (SLOW) return new Promise(function () {});
  if (OFFLINE) return Promise.reject(new TypeError('offline'));
  var r = NET[u];
  return Promise.resolve(r ? r.clone() : new Response('nf', { status: 404 }));
}

function Client(url) { this.url = url; this.posted = []; this.focused = 0; }
Client.prototype.postMessage = function (m) { this.posted.push(m); };
Client.prototype.focus = function () { this.focused++; return Promise.resolve(this); };

var self = {
  addEventListener: function (t, fn) { LISTENERS[t] = fn; },
  location: new URL(ORIGIN + '/sw.js'),
  registration: { scope: ORIGIN + '/' },
  clients: {
    list: [], opened: [],
    claim: function () { return Promise.resolve(); },
    matchAll: function () { return Promise.resolve(this.list); },
    openWindow: function (u) { this.opened.push(u); return Promise.resolve(null); }
  },
  skipWaiting: function () { return Promise.resolve(); }
};

function tick() { return new Promise(function (r) { setTimeout(r, 0); }); }

// Dispatch a fetch event; returns {handled, response} once settled.
async function dispatch(path, opts) {
  var ev = { request: new Request(path.indexOf('http') === 0 ? path : ORIGIN + path, opts),
    clientId: opts && opts.client || '', resultingClientId: opts && opts.becomes || '',
    p: null, respondWith: function (p) { this.p = Promise.resolve(p); } };
  LISTENERS.fetch(ev);
  var res = ev.p ? await ev.p : null;
  await tick(); await tick();
  return { handled: !!ev.p, body: res ? res.body : null, status: res ? res.status : null };
}

async function click(data) {
  var waited = null;
  var closed = 0;
  LISTENERS.notificationclick({
    notification: { data: data, close: function () { closed++; } },
    waitUntil: function (p) { waited = p; }
  });
  await waited;
  return closed;
}
"""


def _scenarios(tmp_path: Path, scenarios: dict[str, str]) -> dict:
    """Run against the worker exactly as GET /sw.js serves it on the live app."""
    worker = tmp_path / "sw-live.js"
    worker.write_text(wv.live_service_worker(), encoding="utf-8")
    return run_scenarios(tmp_path / "vm", [str(worker)], scenarios, extra_prelude=PRELUDE)


@needs_node
def test_worker_leaves_keys_and_live_data_to_the_network(tmp_path):
    paths = ["/api/config", "/api/assistant/chat", "/api/tles", "/mcp", "/ws/track",
             "/sw.js", "/api/assistant/stream?x=1"]
    scen = "var out = {};\n"
    for p in paths:
        scen += f"NET[ORIGIN + '{p}'] = new Response('live');\n"
        scen += f"out['{p}'] = (await dispatch('{p}')).handled;\n"
    scen += "return { out: out, puts: PUTS };"
    got = value(_scenarios(tmp_path, {"api": scen}), "api")
    assert got["out"] == {p: False for p in paths}
    assert got["puts"] == []


@needs_node
def test_worker_pages_and_scripts_are_network_first(tmp_path):
    scen = r"""
    var page = ORIGIN + '/worldview';
    var js = ORIGIN + '/static/js/presentation.js';
    STORE['worldview-old'] = {}; STORE['worldview-old'][page] = new Response('old page');
    STORE['worldview-old'][js] = new Response('old js');
    NET[page] = new Response('new page', { headers: { 'Content-Type': 'text/html',
      'X-SDA-Build': CACHE_VERSION.split('-').pop() } });
    NET[js] = new Response('new js');
    var a = await dispatch('/worldview', { mode: 'navigate', becomes: 'p1' });
    var b = await dispatch('/static/js/presentation.js', { client: 'p1' });
    OFFLINE = true;
    var c = await dispatch('/worldview', { mode: 'navigate', becomes: 'p2' });
    var d = await dispatch('/static/js/presentation.js', { client: 'p2' });
    return [a.body, b.body, c.body, d.body];
    """
    got = value(_scenarios(tmp_path, {"nf": scen}), "nf")
    assert got == ["new page", "new js", "new page", "new js"]


#: A cache of this version, a server that has moved on, and a clock that fires at once.
MIXED = r"""
var PAGE = ORIGIN + '/worldview', JS = ORIGIN + '/static/js/presentation.js';
var build = CACHE_VERSION.split('-').pop();
var mine = STORE[CACHE_VERSION] = {};
mine[PAGE] = new Response('page A'); mine[JS] = new Response('js A');
function serve(v, b) {
  NET[PAGE] = new Response('page ' + v, { headers: b ? { 'X-SDA-Build': b } : {} });
  NET[JS] = new Response('js ' + v);
}
function open(id) { return dispatch('/worldview', { mode: 'navigate', becomes: id }); }
function load(id) { return dispatch('/static/js/presentation.js', { client: id }); }
// Six seconds pass at once.
function slowly(fn) {
  var real = setTimeout;
  setTimeout = function (f, ms) { return real(f, ms > 100 ? 1 : ms); };
  SLOW = true;
  var late = new Promise(function (r) {
    real(function () { r({ body: 'still waiting' }); }, 60); });
  return Promise.race([fn(), late]).then(function (r) {
    SLOW = false; setTimeout = real; return r; });
}
"""


@needs_node
def test_one_page_never_runs_two_versions(tmp_path):
    scen = {
        # The page is newer than the cache: a slow or lost module is not an older one.
        "newer_page": """
    serve('B', 'bbbbbbbbbbbb');
    var out = [(await open('p')).body, (await slowly(function () { return load('p'); })).body];
    OFFLINE = true; out.push((await load('p')).body); OFFLINE = false;
    out.push((await load('p')).body, mine[PAGE].body, mine[JS].body);
    return out;""",
        # A page that does not say what it is, and one this worker never saw load.
        "unknown_page": """
    serve('B', '');
    await open('p');
    var out = [(await slowly(function () { return load('p'); })).body,
      (await slowly(function () { return load(''); })).body];
    OFFLINE = true; out.push((await load('never')).body);
    return out;""",
        # The page came from the cache: so does every module, with the server back or not.
        "older_page": """
    serve('B', 'bbbbbbbbbbbb');
    var out = [(await slowly(function () { return open('p'); })).body, (await load('p')).body];
    delete mine[JS]; out.push((await load('p')).body);
    return out;""",
        # The same version on both sides: the cached copy may stand in.
        "same_version": """
    serve('A', build);
    var out = [(await open('p')).body, (await slowly(function () { return load('p'); })).body];
    OFFLINE = true; out.push((await load('p')).body);
    return out;""",
        # A newer worker takes over while a page drawn from this cache is open.
        "taken_over": """
    OFFLINE = true; await open('p'); OFFLINE = false;
    serve('B', 'bbbbbbbbbbbb');
    var before = CACHE_VERSION; CACHE_VERSION = 'worldview-v35-bbbbbbbbbbbb';
    STORE[CACHE_VERSION] = {}; STORE[CACHE_VERSION][JS] = new Response('js B');
    async function activate(open) {
      self.clients.list = open; var w;
      LISTENERS.activate({ waitUntil: function (p) { w = p; } }); await w; await tick();
    }
    var c = new Client(PAGE); c.id = 'p';
    await activate([c]);
    var out = [(await load('p')).body, !!STORE[before]];
    await activate([]);
    out.push(!!STORE[before], !!STORE[CACHE_VERSION]);
    return out;""",
        # An icon of another version's cache is not this one's.
        "other_cache": """
    var icon = ORIGIN + '/static/icon.svg';
    STORE = { 'worldview-v1-old': {} }; STORE['worldview-v1-old'][icon] = new Response('old');
    NET[icon] = new Response('new');
    return [(await dispatch('/static/icon.svg', { client: 'p' })).body];""",
    }
    got = _scenarios(tmp_path, {k: MIXED + v for k, v in scen.items()})
    assert value(got, "newer_page") == ["page B", "still waiting", None, "js B", "page A", "js A"]
    assert value(got, "unknown_page") == ["still waiting", "still waiting", None]
    assert value(got, "older_page") == ["page A", "js A", None]
    assert value(got, "same_version") == ["page A", "js A", "js A"]
    assert value(got, "taken_over") == ["js A", True, False, True]
    assert value(got, "other_cache") == ["new"]


def test_the_page_says_which_version_its_modules_are(client):
    build = client.get("/worldview").headers["x-sda-build"]
    assert build == wv.static_tree_stamp()
    assert f"-{build}';" in client.get("/sw.js").text


@needs_node
def test_worker_icons_are_cache_first_and_data_is_never_written(tmp_path):
    scen = r"""
    var icon = ORIGIN + '/static/icon.svg';
    STORE[CACHE_VERSION] = {}; STORE[CACHE_VERSION][icon] = new Response('cached icon');
    NET[icon] = new Response('net icon');
    NET[ORIGIN + '/static/data/sky.json'] = new Response('sky');
    NET[ORIGIN + '/health'] = new Response('ok');
    var a = await dispatch('/static/icon.svg');
    var b = await dispatch('/static/data/sky.json');
    var c = await dispatch('/health');
    return { a: a.body, fetchedIcon: FETCHED.indexOf(icon) !== -1, b: b.body, c: c.body,
             puts: PUTS };
    """
    got = value(_scenarios(tmp_path, {"cf": scen}), "cf")
    assert got["a"] == "cached icon" and got["fetchedIcon"] is False
    assert got["b"] == "sky" and got["c"] == "ok"
    assert got["puts"] == []


@needs_node
def test_worker_never_writes_responses_that_may_carry_a_key(tmp_path):
    scen = r"""
    NET[ORIGIN + '/static/js/a.js?api_key=abc'] = new Response('k');
    NET[ORIGIN + '/static/js/b.js'] = new Response('b',
      { headers: { 'Cache-Control': 'no-store' } });
    NET[ORIGIN + '/static/js/c.js'] = new Response('c');
    NET[ORIGIN + '/static/js/d.js'] = new Response('d',
      { headers: { 'Cache-Control': 'private' } });
    NET[ORIGIN + '/worldview'] = new Response('page', { headers: {
      'X-SDA-Build': CACHE_VERSION.split('-').pop() } });
    await dispatch('/worldview', { mode: 'navigate', becomes: 'p' });
    PUTS.length = 0;
    await dispatch('/static/js/a.js?api_key=abc', { client: 'p' });
    await dispatch('/static/js/b.js', { client: 'p' });
    await dispatch('/static/js/c.js', { client: 'p', headers: { Authorization: 'Bearer x' } });
    await dispatch('/static/js/d.js', { client: 'p' });
    NET[ORIGIN + '/static/js/e.js'] = new Response('e');
    await dispatch('/static/js/e.js', { client: 'p' });
    return PUTS;
    """
    got = value(_scenarios(tmp_path, {"keys": scen}), "keys")
    assert got == ["http://127.0.0.1:8088/static/js/e.js"]


@needs_node
def test_worker_ignores_other_origins_and_posts(tmp_path):
    scen = r"""
    var a = await dispatch('https://cdn.jsdelivr.net/npm/cesium/Cesium.js');
    var b = await dispatch('/static/js/x.js', { method: 'POST' });
    return [a.handled, b.handled];
    """
    assert value(_scenarios(tmp_path, {"x": scen}), "x") == [False, False]


@needs_node
def test_activate_drops_old_caches(tmp_path):
    scen = r"""
    STORE['worldview-demo-v32'] = {}; STORE['worldview-v33-old'] = {};
    var w = null;
    LISTENERS.activate({ waitUntil: function (p) { w = p; } });
    await w;
    var keys = Object.keys(STORE);
    return { n: keys.length, current: keys.length === 1 ? keys[0] : null, version: CACHE_VERSION };
    """
    got = value(_scenarios(tmp_path, {"act": scen}), "act")
    assert got["n"] == 0 or got["current"] == got["version"]


@needs_node
def test_notification_click_focuses_the_open_globe_and_passes_the_data(tmp_path):
    scen = r"""
    var dash = new Client(ORIGIN + '/');
    var globe = new Client(ORIGIN + '/worldview#v=1&l=sats');
    self.clients.list = [dash, globe];
    var closed = await click({ norad_id: 25544 });
    return { closed: closed, posted: globe.posted, focused: globe.focused,
             dashPosted: dash.posted.length, opened: self.clients.opened };
    """
    got = value(_scenarios(tmp_path, {"open": scen}), "open")
    assert got["closed"] == 1
    assert got["focused"] == 1 and got["dashPosted"] == 0 and got["opened"] == []
    assert got["posted"] == [{
        "type": "sda-notification-click",
        "data": {"norad_id": 25544},
        "url": "http://127.0.0.1:8088/worldview#v=1&sel=25544",
    }]


@needs_node
def test_notification_click_opens_the_globe_on_the_satellite(tmp_path):
    scen = r"""
    self.clients.list = [new Client(ORIGIN + '/')];
    await click({ norad_id: 25544 });
    await click({ url: '/worldview#v=1&sel=48274', norad_id: 48274 });
    await click({ url: 'https://evil.example/phish', norad_id: 7 });
    await click(null);
    return self.clients.opened;
    """
    got = value(_scenarios(tmp_path, {"none": scen}), "none")
    assert got == [
        "http://127.0.0.1:8088/worldview#v=1&sel=25544",
        "http://127.0.0.1:8088/worldview#v=1&sel=48274",
        "http://127.0.0.1:8088/worldview#v=1&sel=7",
        "http://127.0.0.1:8088/worldview",
    ]


@needs_node
def test_demo_worker_clicks_land_on_the_demo_root(tmp_path):
    """The file on disk (what the demo build copies) treats the scope root as the globe."""
    scen = r"""
    self.registration.scope = 'http://127.0.0.1:8088/vantage/';
    var globe = new Client('http://127.0.0.1:8088/vantage/index.html');
    self.clients.list = [globe];
    await click({ norad_id: 25544 });
    self.clients.list = [];
    await click({ norad_id: 25544 });
    return { posted: globe.posted.length, opened: self.clients.opened };
    """
    res = run_scenarios(tmp_path / "vm", [str(STATIC / "sw.js")], {"demo": scen},
                        extra_prelude=PRELUDE)
    got = value(res, "demo")
    assert got["posted"] == 1
    assert got["opened"] == ["http://127.0.0.1:8088/vantage/#v=1&sel=25544"]


def test_every_script_the_globe_loads_is_in_the_offline_shell():
    """A module added to worldview.html but not to SHELL would be missing offline."""
    html = (TEMPLATES / "worldview.html").read_text(encoding="utf-8")
    shell = (STATIC / "sw.js").read_text(encoding="utf-8")
    loaded = set(re.findall(r"static/js/([A-Za-z0-9_-]+\.js)", html))
    assert loaded, "no module scripts found in worldview.html"
    missing = sorted(js for js in loaded if f"'./static/js/{js}'" not in shell)
    assert missing == [], missing
