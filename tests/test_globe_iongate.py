# ruff: noqa: E501  (embedded JavaScript)
"""The per-tab switch for Cesium ion and Google content (static/js/iongate.js), run in Node.

Made-up secrets and keys only; fetch is a table and nothing reaches the network.
"""

from __future__ import annotations

import json

import pytest

from tests.globe_vm import JS_DIR, NODE, run_scenarios, value

pytestmark = pytest.mark.skipif(NODE is None, reason="node is not installed")

PAGE = JS_DIR.parent.parent / "worldview.html"
SECRET = "made_up-secret-made_up-secret-0123456789abc"

PRELUDE = r"""
var ASKED = [];
var ANSWER = { cesium_ion_token: 'made-up-ion', google_maps_api_key: null };
var OK = true, HOLD = null;
window.fetch = function (url, o) {
  o = o || {};
  ASKED.push([String(url), o.headers, o.cache, o.credentials, o.redirect]);
  var r = { ok: OK, json: function () { return Promise.resolve(ANSWER); } };
  return HOLD ? new Promise(function (done) { HOLD.push(function () { done(r); }); }) : Promise.resolve(r);
};
var BOX = {};
var sessionStorage = { getItem: function (k) { return k in BOX ? BOX[k] : null; },
  setItem: function (k, v) { BOX[k] = String(v); }, removeItem: function (k) { delete BOX[k]; } };
var history = { seen: [], replaceState: function (a, b, u) { this.seen.push(u); } };
var navigator = { webdriver: false };
var location = { hash: '', pathname: '/worldview', search: '?q=1' };
Cesium.Ion = { defaultAccessToken: undefined };
var CLICK = { isTrusted: true };
// iongate.js reads the address once, at load: each scenario loads its own.
function load(hash) { location.hash = hash; vmRun(); return window.SDAIonGate; }
"""

S: dict[str, str] = {}

S["takes_the_secret_out_of_the_address"] = f"""
var g = load('#launch={SECRET}&v=1&c=1,2,3');
return [history.seen, g.available(), BOX['sda.launch'] === '{SECRET}', Object.keys(g).indexOf('secret')];
"""
S["nothing_is_asked_for_by_itself"] = f"""
var g = load('#launch={SECRET}&v=1&bm=photoreal');
await settle();
return [ASKED.length, g.allows('google'), g.allows('terrain'), g.config()];
"""
S["a_person_turns_it_on"] = f"""
var g = load('#launch={SECRET}');
var told = 0; g.onChange(function () {{ told++; }});
var r = await g.turnOn('google', CLICK);
return [r, ASKED, g.allows('google'), g.allows('terrain'), g.config(), told];
"""
S["only_a_person"] = f"""
var g = load('#launch={SECRET}');
var out = [];
for (var e of [undefined, null, {{}}, {{ isTrusted: false }}, {{ isTrusted: 1 }}]) out.push((await g.turnOn('google', e)).ok);
return [out, ASKED.length, (await g.turnOn('everything', CLICK)).ok];
"""
S["not_under_automation"] = f"""
BOX['sda.launch'] = '{SECRET}';
navigator.webdriver = true;
var g = load('#launch={SECRET}');
var r = await g.turnOn('google', CLICK);
return [r.ok, r.reason, ASKED.length, g.available(), Object.keys(BOX).length, history.seen];
"""
S["automation_later_stops_it"] = f"""
var g = load('#launch={SECRET}');
await g.turnOn('google', CLICK);
var was = g.allows('google');
navigator.webdriver = true;
return [was, g.allows('google'), g.config()];
"""
S["a_reload_is_off_again"] = f"""
var g = load('#launch={SECRET}');
await g.turnOn('google', CLICK);
var g2 = load('');
return [g.allows('google'), g2.available(), g2.allows('google'), g2.config(), JSON.stringify(BOX).indexOf('made-up-ion')];
"""
S["no_secret"] = """
var out = [];
for (var h of ['', '#launch=', '#launch=short', '#launch=<b>' + 'x'.repeat(40)]) {
  var g = load(h);
  var r = await g.turnOn('google', CLICK);
  out.push([r.ok, g.available()]);
}
return [out, ASKED.length];
"""
S["server_says_no"] = f"""
var g = load('#launch={SECRET}');
ANSWER = {{ cesium_ion_token: null, google_maps_api_key: null }};
var a = await g.turnOn('google', CLICK);
OK = false;
var b = await g.turnOn('terrain', CLICK);
ANSWER = {{ cesium_ion_token: null, google_maps_api_key: 'made-up' }}; OK = true;
var c = await g.turnOn('terrain', CLICK);
window.fetch = function () {{ return Promise.reject(new Error('down')); }};
var d = await g.turnOn('google', CLICK);
return [a.ok, b.ok, c.ok, d.ok, g.config()];
"""
S["off"] = f"""
var g = load('#launch={SECRET}');
await g.turnOn('google', CLICK); await g.turnOn('terrain', CLICK);
Cesium.Ion.defaultAccessToken = 'made-up-ion';
g.turnOff('google');
var one = [g.allows('google'), g.allows('terrain'), Cesium.Ion.defaultAccessToken];
g.turnOff('terrain');
return [one, g.config(), Cesium.Ion.defaultAccessToken === undefined];
"""
S["off_while_asking"] = f"""
var g = load('#launch={SECRET}');
HOLD = [];
var p = g.turnOn('google', CLICK);
g.turnOff('google');
HOLD.forEach(function (f) {{ f(); }});
var r = await p;
return [r.ok, g.allows('google')];
"""


@pytest.fixture(scope="module")
def ran(tmp_path_factory):
    src = (JS_DIR / "iongate.js").read_text(encoding="utf-8")
    load = "\nfunction vmRun() { (0, eval)(" + json.dumps(src) + "); }\n"
    return run_scenarios(tmp_path_factory.mktemp("iongate"), [], S, PRELUDE + load)


def test_the_secret_leaves_the_address_and_the_rest_stays(ran):
    assert value(ran, "takes_the_secret_out_of_the_address") == [
        ["/worldview?q=1#v=1&c=1,2,3"], True, True, -1]


def test_loading_a_page_asks_for_nothing(ran):
    assert value(ran, "nothing_is_asked_for_by_itself") == [0, False, False, None]


def test_a_click_by_a_person_turns_on_one_thing(ran):
    r, asked, google, terrain, config, told = value(ran, "a_person_turns_it_on")
    assert r["ok"] is True and google is True and terrain is False and told == 1
    assert asked == [["/api/config", {"X-Vantage-Launch": SECRET}, "no-store", "omit", "error"]]
    assert config["cesium_ion_token"] == "made-up-ion"


def test_anything_else_does_not(ran):
    assert value(ran, "only_a_person") == [[False] * 5, 0, False]


def test_never_under_automation(ran):
    ok, reason, asked, available, kept, seen = value(ran, "not_under_automation")
    assert (ok, asked, available, kept) == (False, 0, False, 0) and "automation" in reason
    assert seen == ["/worldview?q=1"]
    assert value(ran, "automation_later_stops_it") == [True, False, None]


def test_a_reload_starts_off(ran):
    assert value(ran, "a_reload_is_off_again") == [True, True, False, None, -1]


def test_a_tab_the_launcher_did_not_open_has_nothing_to_turn_on(ran):
    assert value(ran, "no_secret") == [[[False, False]] * 4, 0]


def test_a_server_without_the_key_turns_nothing_on(ran):
    assert value(ran, "server_says_no") == [False, False, False, False, None]


def test_turning_it_off_drops_the_keys(ran):
    assert value(ran, "off") == [[False, True, "made-up-ion"], None, True]
    assert value(ran, "off_while_asking") == [False, False]


def test_the_page_asks_for_no_key_until_then(tmp_path):
    """The page's own start, lifted: the old one fetched /api/config and set ion terrain."""
    page = PAGE.read_text(encoding="utf-8")
    start = page.index("// ===== C", page.index("function closeRiskMatrix()"))
    block = page[start:page.index("// ===== PWA", start)]
    got = run_scenarios(tmp_path, ["iongate.js"], {"start": f"""
var CONFIGS = [];
window.SDABuildings3D = {{ setConfig: function (c) {{ CONFIGS.push(c); }} }};
var API = '', viewer = {{ terrainProvider: 'esri' }};
function addIntelItem() {{}}
Cesium.CesiumTerrainProvider = {{ fromIonAssetId: function () {{ return Promise.resolve('ion'); }} }};
{block}
if (typeof checkConfig === 'function') await checkConfig(); else startIonGate();
await settle();
var before = [ASKED.length, CONFIGS.length, viewer.terrainProvider, Cesium.Ion.defaultAccessToken || null];
await SDAIonGate.turnOn('google', CLICK);
var on = CONFIGS[0] && CONFIGS[0].cesium_ion_token;
SDAIonGate.turnOff('google');
return [before, on, CONFIGS[CONFIGS.length - 1]];
"""}, PRELUDE + f"location.hash = '#launch={SECRET}';")
    assert value(got, "start") == [[0, 0, "esri", None], "made-up-ion", None]
