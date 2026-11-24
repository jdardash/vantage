"""Tests for the site watch globe panel (static/js/sitewatch.js).

Runs under Node's `vm` with the DOM stub and fake Cesium from tests/globe_vm.py. The
route's answers are canned in the shape POST /api/site-watch returns
(sda.routes.sitewatch), served by the fake fetch, which here also records each request
body. SDANasaImagery is a stub that records showDate calls.
"""

from __future__ import annotations

import json

import pytest

from tests.globe_vm import JS_DIR, NODE, run_scenarios, value

MODULE = JS_DIR / "sitewatch.js"
needs_node = pytest.mark.skipif(NODE is None, reason="node is not installed")

EXTRA = r"""
var BODIES = [];
var _baseFetch = fetch;
fetch = function (url, opts) { BODIES.push(opts && opts.body ? JSON.parse(opts.body) : null);
  return _baseFetch(url, opts); };
this.fetch = fetch;
Cesium.Cartographic.fromCartesian = function (p) {
  var r = Cartesian3.magnitude(p);
  return { latitude: Math.asin(p.z / r), longitude: Math.atan2(p.y, p.x), height: r - R_EARTH };
};
var SHOWN = [];
window.SDANasaImagery = { showDate: function (d, layer) { SHOWN.push([d, layer]);
  return /^\d{4}-\d{2}-\d{2}$/.test(d) ? d : null; } };
var FEED = [];
var SELECTED = [];
var DAY = 86400000;
function isoAt(ms) { return new Date(ms).toISOString().slice(0, 19) + 'Z'; }
var PAST = Date.now() - 3 * DAY;
var FUTURE = Date.now() + DAY;
function answer() {
  return {
    site: { lat: 30.0, lon: 31.2, hours: 48, start: isoAt(PAST - 3600000),
            end: isoAt(PAST + 47 * 3600000) },
    passes: [
      { norad_id: 40697, name: 'Sentinel-2A', instrument: 'MSI', swath_km: 290,
        time: isoAt(PAST + 3600000), ground_distance_km: 171.4, in_swath: false,
        daylight: false, local_solar_time: '22:10', tle_epoch: null, tle_age_days: 1.2 },
      { norad_id: 25994, name: 'Terra', instrument: 'MODIS', swath_km: 2330,
        time: isoAt(PAST), ground_distance_km: 37.2, in_swath: true, daylight: true,
        local_solar_time: '10:31', tle_epoch: null, tle_age_days: 0.8 }
    ],
    imagers: [], missing: ['Landsat 9'],
    message: '2 passes, 1 with the place inside the swath, in 48 h.',
    note: 'Swath edges from published instrument widths; ground distance on a sphere.'
  };
}
function setup(opts) {
  opts = opts || {};
  var viewer = makeViewer();
  var mount = new El('div');
  var ok = window.SDASiteWatch.init({
    viewer: viewer, mount: mount, api: '', isStatic: !!opts.isStatic,
    addIntelItem: function (t) { FEED.push(t); },
    selectSatellite: function (id) { SELECTED.push(id); },
    simNow: function () { return new Date(opts.sim || Date.now()); }
  });
  return { viewer: viewer, mount: mount, ok: ok };
}
function inputs(k) { return byTag(k.mount, 'INPUT'); }
function texts(k, cls) { return byClass(k.mount, cls).map(function (e) {
  return e.textContent; }); }
"""

SCENARIOS: dict[str, str] = {}


def scenario(name: str, body: str) -> None:
    assert name not in SCENARIOS
    SCENARIOS[name] = body


@pytest.fixture(scope="module")
def ran(tmp_path_factory) -> dict:
    """Every scenario, run once in its own fresh vm context."""
    return run_scenarios(tmp_path_factory.mktemp("sitewatch"), ["sitewatch.js"], SCENARIOS,
                         EXTRA)


scenario("two_rows", r"""
  route('/api/site-watch', answer());
  var k = setup();
  var f = inputs(k);
  f[0].value = '30'; f[1].value = '31.2';
  await window.SDASiteWatch.run();
  await settle();
  var rows = byClass(k.mount, 'sitewatch-pass');
  var imgButtons = byClass(k.mount, 'sitewatch-img');
  var label = imgButtons.length ? imgButtons[0].textContent : null;
  if (imgButtons.length) imgButtons[0].fire('click');
  var sats = byClass(k.mount, 'sitewatch-sat');
  sats[0].fire('click');
  var marker = window.SDASiteWatch.marker();
  return {
    ok: k.ok, count: rows.length, names: sats.map(function (s) { return s.textContent; }),
    tags: texts(k, 'sitewatch-tag'), details: texts(k, 'sitewatch-detail'),
    imgCount: imgButtons.length, label: label, shown: SHOWN, pastDay: isoAt(PAST).slice(0, 10),
    selected: SELECTED, head: texts(k, 'sitewatch-head'), missing: texts(k, 'sitewatch-missing'),
    note: texts(k, 'sitewatch-note'), credit: texts(k, 'sitewatch-credit'), feed: FEED,
    body: BODIES[0],
    marker: marker ? { name: marker.name, type: marker.properties.type,
      rows: marker.properties.detail_rows } : null,
    status: texts(k, 'sitewatch-status')
  };
""")


@needs_node
def test_two_rows_and_the_imagery_button(ran):
    r = value(ran, "two_rows")
    assert r["ok"] is True
    assert r["count"] == 2
    # sorted by time: Terra (in swath, daylight) first, Sentinel-2A (edge, dark) an hour later
    assert r["names"] == ["Terra MODIS", "Sentinel-2A MSI"]
    assert r["tags"] == ["in swath", "edge"]
    assert "10:31 local solar" in r["details"][0] and "37 km from the track" in r["details"][0]
    assert "daylight" in r["details"][0] and "dark" in r["details"][1]
    assert r["imgCount"] == 1
    assert r["label"] == "NASA imagery for " + r["pastDay"]
    assert r["shown"] == [[r["pastDay"], "modis_terra"]]
    assert "NASA imagery for " + r["pastDay"] in r["status"][0]
    assert r["selected"] == [25994]
    assert r["head"] == ["2 passes, 1 with the place inside the swath, in 48 h."]
    assert r["missing"] == ["Not in the loaded catalog: Landsat 9."]
    assert r["note"][0].startswith("Swath edges from published instrument widths")
    assert "NASA GIBS" in r["credit"][0] and "ESA" in r["credit"][0]
    assert r["feed"] == ["SITE WATCH 30.00, 31.20: 2 imaging passes, 1 in swath"]
    assert r["body"]["lat"] == 30 and r["body"]["lon"] == 31.2 and r["body"]["hours"] == 48
    m = r["marker"]
    assert m["name"] == "Site watch 30.000, 31.200" and m["type"] == "site watch"
    rows = dict((k, v) for k, v in m["rows"])
    assert rows["PASSES"] == "2" and rows["IN SWATH"] == "1"
    assert rows["FIRST IN SWATH"].startswith("Terra, ")


scenario("crosshair", r"""
  route('/api/site-watch', answer());
  var k = setup();
  setCamera(k.viewer, -122.42, 37.77, 2000000);
  await window.SDASiteWatch.watchCrosshair();
  await settle();
  var f = inputs(k);
  return { lat: f[0].value, lon: f[1].value, body: BODIES[0], requests: REQUESTS };
""")


@needs_node
def test_watch_the_point_under_the_crosshair(ran):
    r = value(ran, "crosshair")
    assert r["lat"] == "37.7700" and r["lon"] == "-122.4200"
    assert r["body"]["lat"] == pytest.approx(37.77) and r["body"]["lon"] == pytest.approx(-122.42)
    assert r["requests"] == ["/api/site-watch"]


scenario("failures", r"""
  var k = setup();
  var f = inputs(k);
  f[0].value = '95'; f[1].value = '0';
  await window.SDASiteWatch.run();
  var badLat = texts(k, 'sitewatch-status')[0];
  f[0].value = 'abc';
  await window.SDASiteWatch.run();
  var junk = texts(k, 'sitewatch-status')[0];
  var sentBefore = REQUESTS.length;
  f[0].value = '10'; f[1].value = '10';
  route('/api/site-watch', { detail: 'Start the window within 7 days of now.' }, 422);
  await window.SDASiteWatch.run();
  await settle();
  var refused = texts(k, 'sitewatch-status')[0];
  var goodFetch = window.fetch;
  window.fetch = function () { return Promise.reject(new Error('offline')); };
  await window.SDASiteWatch.run();
  await settle();
  var offline = texts(k, 'sitewatch-status')[0];
  window.fetch = goodFetch;
  route('/api/site-watch', { passes: 'nope', message: 5 });
  await window.SDASiteWatch.run();
  await settle();
  return { badLat: badLat, junk: junk, sentBefore: sentBefore, refused: refused,
           offline: offline, hostileRows: byClass(k.mount, 'sitewatch-pass').length,
           hostileHead: texts(k, 'sitewatch-head') };
""")


@needs_node
def test_failures_give_a_sentence(ran):
    r = value(ran, "failures")
    assert r["badLat"] == "Latitude must be between -90 and 90 degrees."
    assert r["junk"] == "Enter the latitude as a number of degrees."
    assert r["sentBefore"] == 0
    assert r["refused"] == "Start the window within 7 days of now."
    assert "live server" in r["offline"]
    assert r["hostileRows"] == 0 and r["hostileHead"] == ["0 passes."]


scenario("static_build", r"""
  var k = setup({ isStatic: true });
  return { status: texts(k, 'sitewatch-status'), inputs: inputs(k).length,
           requests: REQUESTS.length };
""")


@needs_node
def test_static_build_says_it_needs_the_server(ran):
    r = value(ran, "static_build")
    assert r["status"] == ["Site watch needs the live server; it is not available in the "
                           "static demo."]
    assert r["inputs"] == 0 and r["requests"] == 0


scenario("helpers", r"""
  var S = window.SDASiteWatch;
  var now = Date.UTC(2026, 10, 23, 12, 0);
  var site = { lat: 1, lon: 2 };
  var future = { passes: [{ norad_id: 37849, name: 'Suomi NPP', instrument: 'VIIRS',
    time: '2026-11-24T10:00:00Z', ground_distance_km: 100, in_swath: true, daylight: true,
    local_solar_time: '<b>' }] };
  var today = { passes: [{ norad_id: 49260, name: 'Landsat 9', instrument: 'OLI-2',
    time: '2026-11-22T10:00:00Z', ground_distance_km: 50, in_swath: true, daylight: true,
    local_solar_time: '10:30' }, { time: 'never' }, null] };
  return {
    validate: [S.validateSite({ lat: '45', lon: '190' }), S.validateSite({ lat: '1e3', lon: '0' }),
               S.validateSite({ lat: '', lon: '0' }), S.validateSite({ lat: '0', lon: '400' }),
               S.validateSite({ lat: '-12.345678', lon: '-180' })],
    simWindow: S.buildRequest(site, 'next24', now, now + 3600000),
    farSim: S.buildRequest(site, 'next48', now, now - 30 * 86400000),
    past: S.buildRequest(site, 'past48', now, now),
    junkWindow: S.buildRequest(site, 'bogus', now, NaN),
    future: S.passRows(future, now)[0],
    yesterday: S.passRows(today, now),
    layers: [S.layerFor(25994), S.layerFor(27424), S.layerFor(37849), S.layerFor(43013),
             S.layerFor(54234), S.layerFor(39084)],
    utc: [S.utcText(Date.UTC(2026, 10, 24, 9, 5)), S.utcText(NaN)],
    errors: [S.describeError(0, null), S.describeError(429, null), S.describeError(500, {}),
             S.describeError(422, { detail: [{ msg: 'x' }] })]
  };
""")


@needs_node
def test_pure_helpers(ran):
    r = value(ran, "helpers")
    v = r["validate"]
    assert v[0] == {"ok": True, "lat": 45, "lon": -170}
    assert v[1]["ok"] is False and v[2]["ok"] is False and v[3]["ok"] is False
    assert v[4] == {"ok": True, "lat": -12.3457, "lon": -180}
    assert r["simWindow"] == {"lat": 1, "lon": 2, "hours": 24,
                              "start": "2026-11-23T13:00:00.000Z"}
    assert r["farSim"]["start"] == "2026-11-23T12:00:00.000Z"  # a far clock falls back to now
    assert r["past"] == {"lat": 1, "lon": 2, "hours": 48, "start": "2026-11-21T12:00:00.000Z"}
    assert r["junkWindow"]["hours"] == 48
    fut = r["future"]
    assert fut["imageryDay"] is None and fut["imageryLater"] == "2026-11-24"
    assert fut["solar"] is None and fut["imageryLayer"] == "viirs_snpp"
    rows = r["yesterday"]
    assert len(rows) == 1 and rows[0]["imageryDay"] == "2026-11-22"
    assert rows[0]["imageryLayer"] == "modis_terra"
    assert r["layers"] == ["modis_terra", "modis_aqua", "viirs_snpp", "viirs_noaa20",
                           "modis_terra", "modis_terra"]
    assert r["utc"] == ["24 Nov 09:05 UTC", "--"]
    assert "live server" in r["errors"][0] and "Too many" in r["errors"][1]
    assert "HTTP 500" in r["errors"][2]
    assert r["errors"][3] == "The server refused that place or window."


def test_module_text_rules():
    text = MODULE.read_text(encoding="utf-8")
    assert "innerHTML" not in text and "insertAdjacentHTML" not in text
    assert all(ord(ch) < 127 for ch in text), "sitewatch.js must stay ASCII"
    assert "global.SDASiteWatch" in text
    assert chr(0x2014) not in text


def test_registered_on_the_page():
    page = (JS_DIR.parent.parent / "worldview.html").read_text(encoding="utf-8")
    assert "{ global: 'SDASiteWatch', mount: 'ext-sitewatch' }" in page
    assert 'id="ext-sitewatch"' in page
    assert 'src="static/js/sitewatch.js"' in page


def test_scenarios_are_json():
    json.dumps(SCENARIOS)
