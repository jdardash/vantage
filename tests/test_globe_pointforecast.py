"""Tests for the point forecast panel (static/js/pointforecast.js).

The JavaScript runs under Node's `vm` with the DOM stub and fake Cesium from
tests/globe_vm.py. The fake /api/forecast answers are the server's own output on
the captured Open-Meteo fixtures in tests/data (sda.pointforecast over the same
FakeOpenMeteo the Python tests use), so the panel is checked against the shape
the routes really return. The directions panel is loaded beside it for the
"weather along this route" button. Nothing touches the network.
"""

from __future__ import annotations

import asyncio
import json
from pathlib import Path

import pytest

from sda import avwx, forecastgrid, pointforecast
from tests.globe_vm import JS_DIR, NODE, run_scenarios, value
from tests.test_pointforecast import FakeOpenMeteo, load

ROOT = Path(__file__).resolve().parent.parent
PAGE = ROOT / "src" / "sda" / "templates" / "worldview.html"
MODULE = JS_DIR / "pointforecast.js"
DATA = Path(__file__).resolve().parent / "data"
DEPART = 1795507200  # 2026-11-24 08:00 UTC, the route fixture's first hour

pytestmark = pytest.mark.skipif(NODE is None, reason="node is not installed")


def _bodies() -> dict[str, str]:
    """The point, sounding and route answers the server gives for the fixtures."""
    mp = pytest.MonkeyPatch()
    try:
        mp.setattr(forecastgrid, "fetch_open_meteo", FakeOpenMeteo())
        mp.setattr(forecastgrid, "MINUTE_UNITS", 10**6)
        mp.setattr(forecastgrid, "HOUR_UNITS", 10**6)
        forecastgrid.clear_cache()
        pointforecast.clear_cache()
        point = asyncio.run(
            pointforecast.point_forecast(47.37, 8.54, list(pointforecast.DEFAULT_MODELS)))
    finally:
        mp.undo()
        forecastgrid.clear_cache()
        pointforecast.clear_cache()
    sounding = pointforecast.parse_sounding(load("open_meteo_sounding.json"))
    assert sounding is not None
    sounding.update(lat=39.74, lon=-104.99, model="ecmwf_ifs025", model_label="ECMWF IFS")
    line = [[8.5, 47.0], [8.5, 47.2], [8.5, 47.45]]
    samples = pointforecast.route_samples(line, 50000, 3000, DEPART)
    picked = pointforecast.pick_route_hours(load("open_meteo_route.json"), samples)
    assert picked is not None and len(picked) == 3
    route = {"samples": picked, "every_km": 25.0, "attribution": forecastgrid.ATTRIBUTION}
    # B5's /api/avwx/metar answer: {items: [...]} from the captured AWC cache.
    stations = avwx.parse_metar_cache(
        (DATA / "avwx" / "metars_cache_sample.csv").read_text(encoding="utf-8"))
    return {"__AVWX__": json.dumps({"items": stations, "count": len(stations)}),
            "__POINT__": json.dumps(point), "__SOUNDING__": json.dumps(sounding),
            "__ROUTE__": json.dumps(route)}


PRELUDE = r"""
Cesium.HeightReference = { CLAMP_TO_GROUND: 1 };
Cesium.LabelStyle = { FILL_AND_OUTLINE: 2 };
Cesium.Color.WHITE = Cesium.Color.WHITE || Cesium.Color.fromCssColorString('#fff');
var POINT = __POINT__;
var SOUNDING = __SOUNDING__;
var ROUTE = __ROUTE__;
var AVWX = __AVWX__;
var POSTS = [];
var baseFetch = fetch;
this.fetch = function (url, opts) {
  if (opts && opts.body) POSTS.push({ url: String(url), method: opts.method,
    body: JSON.parse(opts.body) });
  return baseFetch(url);
};
var DRAWN = [];
var realCreate = document.createElement;
document.createElement = function (tag) {
  var e = realCreate.call(document, tag);
  if (String(tag).toLowerCase() === 'canvas') {
    e.getContext = function () {
      var g = {};
      ['clearRect', 'beginPath', 'moveTo', 'lineTo', 'stroke', 'fill', 'fillRect', 'fillText',
       'save', 'restore', 'rect', 'clip'].forEach(function (k) {
        g[k] = function () { DRAWN.push(k); };
      });
      return g;
    };
  }
  return e;
};
var CARDS = [];
var v = makeViewer();
v.camera.pickEllipsoid = function () { return Cesium.Cartesian3.fromDegrees(8.54, 47.37, 0); };
v.scene.canvas = { clientWidth: 800, clientHeight: 600 };
var mount = new El('div');
document.body.appendChild(mount);
var ctx = { viewer: v, mount: mount, api: '', isStatic: false,
  showInfoCard: function (c) { CARDS.push(c); } };
function ents(name) {
  var ds = v.dataSources.list.filter(function (d) { return d.name === name; })[0];
  return ds ? ds.entities.values : [];
}
function status() { return byClass(mount, 'pfc-status')[0].textContent; }
function asked(prefix) {
  return REQUESTS.filter(function (u) { return u.indexOf(prefix) === 0; });
}
function wait(ms) { return new Promise(function (r) { setTimeout(r, ms); }); }
"""

SCENARIOS: dict[str, str] = {}

SCENARIOS["skewt_axes"] = """
var a = SDAPointForecast.skewtAxes(300, 260);
var bottom = 260 - a.pad.b, top = a.pad.t;
return {
  yBottom: a.y(1050) - bottom, yTop: a.y(200) - top,
  lowerIsHigher: a.y(500) < a.y(850) && a.y(850) < a.y(1000),
  decadeA: a.y(1000) - a.y(500), decadeB: a.y(500) - a.y(250),
  lean: (a.x(0, 200) - a.x(0, 1050)) - (a.y(1050) - a.y(200)),
  warmerRight: a.x(10, 700) - a.x(0, 700),
  sameT: a.x(-20, 1050) < a.x(-20, 500),
  isobars: a.isobars, isotherms: a.isotherms,
  dry: Math.round(SDAPointForecast.dryAdiabat(300, 1000) * 100) / 100,
  dryUp: SDAPointForecast.dryAdiabat(300, 500) < SDAPointForecast.dryAdiabat(300, 1000)
};
"""

SCENARIOS["meteogram"] = """
var t = SDAPointForecast.meteogramSeries(POINT, 'temperature_2m');
var w = SDAPointForecast.meteogramSeries(POINT, 'wind_speed_10m');
var ordered = true, filled = 0;
t.band.p10.forEach(function (lo, i) {
  var mid = t.band.p50[i], hi = t.band.p90[i];
  if (lo === null) return;
  filled++;
  if (!(lo <= mid && mid <= hi)) ordered = false;
});
return { lines: t.lines.map(function (l) { return [l.model, l.colour, l.values.length]; }),
  label: t.label, units: t.units, bandLen: t.band.p10.length, filled: filled,
  ordered: ordered, times: POINT.times.length, windBand: w.band,
  windLines: w.lines.length, empty: SDAPointForecast.meteogramSeries(null, 'x').lines.length };
"""

SCENARIOS["metar_shapes"] = """
var P = SDAPointForecast;
var awc = { icaoId: 'LSZH', name: 'Zurich Arpt', lat: 47.458, lon: 8.548,
  rawOb: 'LSZH 240820Z 24008KT 9999 FEW030 04/01 Q1021', temp: 4, dewp: 1, wdir: 240,
  wspd: 8, obsTime: 1795508400 };
var snake = { station_id: 'LSZB', latitude: 46.913, longitude: 7.499,
  raw_text: 'LSZB 240820Z VRB02KT CAVOK 01/M01 Q1022', temp_c: '1.0',
  observation_time: '2026-11-24T08:20:00Z' };
var feature = { type: 'Feature', geometry: { type: 'Point', coordinates: [8.0, 47.3] },
  properties: { id: 'LSZX', rawOb: 'LSZX 240820Z 00000KT 9999 OVC010 03/02 Q1020' } };
return {
  awc: P.normaliseMetar(awc), snake: P.normaliseMetar(snake),
  feature: P.normaliseMetar(feature), junk: P.normaliseMetar({ lat: 1 }),
  near: P.nearestMetar([snake, awc, feature], 47.37, 8.54).station,
  within: P.nearestMetar({ metars: [awc] }, 47.37, 8.54).distance_km,
  far: P.nearestMetar({ features: [feature] }, 47.37, 9.5),
  wrapped: P.nearestMetar({ features: [feature] }, 47.3, 8.1).station,
  b5: P.nearestMetar(AVWX, 48.80, -97.60),
  b5none: P.nearestMetar(AVWX, 0, 0)
};
"""

SCENARIOS["open_with_metar_hook"] = """
var HOOK = [];
window.SDAAvWx = { nearestMetar: function (lat, lon, km) {
  HOOK.push([lat, lon, km]);
  return Promise.resolve({ icaoId: 'LSZH', lat: 47.458, lon: 8.548, temp: 4, wdir: 240, wspd: 8,
    rawOb: 'LSZH 240000Z 24008KT 9999 FEW030 04/01 Q1021', obsTime: '2026-11-24T00:00:00Z' });
} };
route('/api/forecast/point', POINT);
route('/api/forecast/sounding', SOUNDING);
SDAPointForecast.init(ctx);
await SDAPointForecast.open({ lat: 47.3712, lon: 8.5417, time: '2026-11-24T00:00Z' });
await settle();
var st = SDAPointForecast.state();
var place = ents('sda-pointforecast')[0];
var metar = byClass(mount, 'pfc-metar')[0];
var skew = byClass(mount, 'pfc-skewt')[0];
var keys = byClass(mount, 'pfc-keys')[0].children.map(function (c) { return c.textContent; });
delete window.SDAAvWx;
return { point: asked('/api/forecast/point'), sounding: asked('/api/forecast/sounding'),
  avwx: asked('/api/avwx'), hook: HOOK, st: st, status: status(),
  placeType: place.properties.type, placeRows: place.properties.detail_rows,
  metarShown: metar.style.display, metarText: metar.textContent,
  skewShown: skew.style.display, skewHead: byClass(mount, 'pfc-head').map(function (h) {
    return h.textContent; }),
  keys: keys, lines: DRAWN.filter(function (k) { return k === 'lineTo'; }).length,
  collapsed: mount.children[0].has('collapsed') };
"""

SCENARIOS["metar_route_fallback"] = """
route('/api/forecast/point', POINT);
route('/api/forecast/sounding', SOUNDING);
// The shape sda.avwx.metars answers (routes/avwx.py): {items: [...], count, ...}.
route('/api/avwx/metar', { count: 2, source: 'aviationweather.gov METAR cache', items: [
  { id: 'LSZB', lat: 46.913, lon: 7.499, raw: 'LSZB 240000Z VRB02KT CAVOK 01/M01 Q1022',
    obs_time: '2026-11-24T00:00:00Z', temp_c: 1, dewp_c: -1, wdir: 'VRB', wspd_kt: 2 },
  { id: 'LSZH', lat: 47.458, lon: 8.548, raw: 'LSZH 240000Z 24008KT 9999 FEW030 04/01 Q1021',
    obs_time: '2026-11-24T00:00:00Z', temp_c: 4, dewp_c: 1, wdir: 240, wspd_kt: 8 }] });
SDAPointForecast.init(ctx);
await SDAPointForecast.open({ lat: 47.37, lon: 8.54 });
await settle();
var withRoute = { url: asked('/api/avwx/metar')[0], metar: SDAPointForecast.state().metar };
route('/api/avwx/metar', { detail: 'Not Found' }, 404);
await SDAPointForecast.open({ lat: 47.37, lon: 8.54 });
await settle();
var metar = byClass(mount, 'pfc-metar')[0];
return { withRoute: withRoute, without: SDAPointForecast.state().metar,
  shown: metar.style.display, status: status() };
"""

SCENARIOS["hour_and_models"] = """
route('/api/forecast/point', POINT);
route('/api/forecast/sounding', SOUNDING);
SDAPointForecast.init(ctx);
await SDAPointForecast.open({ lat: 47.37, lon: 8.54 });
await settle();
var before = asked('/api/forecast/sounding').length;
SDAPointForecast.setHour(30);
SDAPointForecast.setHour(31);
var right = asked('/api/forecast/sounding').length;
await wait(500);
await settle();
var after = asked('/api/forecast/sounding');
var hourText = byClass(mount, 'pfc-head')[0].textContent;
buttonNamed(mount, 'BEST').fire('click');
await settle();
var four = SDAPointForecast.state().models;
buttonNamed(mount, 'HRRR').fire('click');
var refused = status();
buttonNamed(mount, 'GFS').fire('click');
await settle();
var points = asked('/api/forecast/point');
var pressed = ['ECMWF', 'GFS', 'ICON', 'BEST', 'HRRR'].map(function (t) {
  return buttonNamed(mount, t).getAttribute('aria-pressed'); });
SDAPointForecast.setVariable('precipitation');
var head = byClass(mount, 'pfc-keys')[0].children.map(function (c) { return c.textContent; });
return { before: before, right: right, after: after, hour: SDAPointForecast.state().hour,
  hourText: hourText, four: four, refused: refused, points: points, pressed: pressed,
  variable: SDAPointForecast.state().variable, head: head,
  selectValue: byClass(mount, 'pfc-select')[0].value };
"""

SCENARIOS["map_centre_and_errors"] = """
route('/api/forecast/point', { detail: 'models must be at most 4 of ...' }, 400);
SDAPointForecast.init(ctx);
buttonNamed(mount, 'FORECAST AT MAP CENTRE').fire('click');
await settle();
var refused = status();
var url = asked('/api/forecast/point')[0];
route('/api/forecast/point', { lat: 47.37, lon: 8.54, error:
  "Open-Meteo's free allowance is used up for the moment (HTTP 429); " +
  'try again within the hour.' });
await SDAPointForecast.open({ lat: 47.37, lon: 8.54 });
var limited = status();
var realFetch = window.fetch;
window.fetch = function () { return Promise.reject(new Error('offline')); };
await SDAPointForecast.open({ lat: 47.37, lon: 8.54 });
window.fetch = realFetch;
var offline = status();
route('/api/forecast/point', POINT);
route('/api/forecast/sounding', { lat: 47.37, lon: 8.54, error:
  'Met Office UKV 2 km has no data for this view: it covers the UK and Ireland.' });
await SDAPointForecast.open({ lat: 47.37, lon: 8.54 });
await settle();
return { refused: refused, url: url, limited: limited, offline: offline,
  skewHead: byClass(mount, 'pfc-head')[1].textContent,
  skewShown: byClass(mount, 'pfc-skewt')[0].style.display,
  bad: SDAPointForecast.instance().open({ lat: 'x' }) instanceof Promise };
"""

SCENARIOS["static_build"] = """
ctx.isStatic = true;
SDAPointForecast.init(ctx);
await SDAPointForecast.open({ lat: 47.37, lon: 8.54 });
var box = new El('div');
await SDAPointForecast.routeWeather({ geometry: [[8.5, 47], [8.5, 47.4]] }, { mount: box });
return { status: status(), requests: REQUESTS.length, route: box.textContent };
"""

SCENARIOS["route_from_directions"] = """
var DIR = { mode: 'drive', distance_m: 50000, duration_s: 3000,
  geometry: [[8.5, 47.0], [8.5, 47.2], [8.5, 47.45]],
  steps: [{ instruction: 'Head north', distance_m: 30000, duration_s: 1500, lon: 8.5, lat: 47.0 },
          { instruction: 'Arrive', distance_m: 20000, duration_s: 1500, lon: 8.5, lat: 47.45 }],
  legs: [], attribution: 'OSRM' };
route('/api/directions', DIR);
route('/api/forecast/route', ROUTE);
Cesium.Cartesian3.fromDegreesArray = function (a) {
  var out = []; for (var i = 0; i + 1 < a.length; i += 2)
    out.push(Cesium.Cartesian3.fromDegrees(a[i], a[i + 1], 0)); return out; };
Cesium.PolylineDashMaterialProperty = function (o) { this.color = o.color; };
SDAPointForecast.init(ctx);
var dmount = new El('div');
document.body.appendChild(dmount);
SDADirections.init({ viewer: v, mount: dmount, api: '', addIntelItem: function () {} });
var btn = buttonNamed(dmount, 'WEATHER ALONG THIS ROUTE');
var hiddenFirst = btn.style.display;
var inputs = byClass(dmount, 'sdadir-input').filter(function (e) {
  return e.getAttribute('type') === 'text'; });
inputs[0].value = '47.0, 8.5';
inputs[1].value = '47.45, 8.5';
await SDADirections.go();
await settle();
var shown = btn.style.display;
btn.fire('click');
await settle();
var post = POSTS.filter(function (p) { return p.url === '/api/forecast/route'; })[0];
var list = byClass(dmount, 'pfc-route')[0];
var rows = byClass(dmount, 'pfc-route-row').map(function (r) { return r.textContent; });
var marks = ents('sda-route-weather');
byClass(dmount, 'pfc-route-row')[1].fire('click');
var card = CARDS[CARDS.length - 1];
var drawn = marks.length;
await SDADirections.go();
await settle();
var cleared = { marks: ents('sda-route-weather').length,
  list: byClass(dmount, 'pfc-route').length, shown: btn.style.display };
return { hiddenFirst: hiddenFirst, shown: shown, post: post, summary: list.children[0].textContent,
  rows: rows, drawn: drawn, types: marks.map(function (e) { return e.properties.type; }),
  firstRows: marks[0].properties.detail_rows, colours: marks.map(function (e) {
    return e.point.color.css; }), card: card, cleared: cleared,
  state: SDAPointForecast.state().route };
"""

SCENARIOS["route_error"] = """
route('/api/forecast/route', { detail: 'depart must be an ISO date and time' }, 400);
SDAPointForecast.init(ctx);
var box = new El('div');
var short = await SDAPointForecast.routeWeather({ geometry: [[8.5, 47]] }, { mount: box });
await SDAPointForecast.routeWeather({ geometry: [[8.5, 47], [8.5, 47.4]], distance_m: 1 },
  { mount: box, depart: 'soon' });
var text = box.textContent;
route('/api/forecast/route', { samples: [], error: 'The route has no line to sample.' });
await SDAPointForecast.routeWeather({ geometry: [[8.5, 47], [8.5, 47.4]] }, { mount: box });
return { short: short, text: text, sentence: box.textContent,
  depart: POSTS[0].body.depart, summary: SDAPointForecast.routeSummary([]) };
"""

SCENARIOS["panel"] = """
var ok = SDAPointForecast.init(ctx);
var root = mount.children[0];
var buttons = byTag(mount, 'BUTTON').map(function (b) { return b.textContent; });
var pressed = byTag(mount, 'BUTTON').map(function (b) { return b.getAttribute('aria-pressed'); });
var options = byTag(mount, 'OPTION').map(function (o) { return o.getAttribute('value'); });
var credit = mount.textContent.indexOf('Open-Meteo.com (CC BY 4.0)') >= 0;
var noView = SDAPointForecast.init({ viewer: null, mount: mount });
var still = mount.children.length;
SDAPointForecast.init(ctx);
SDAPointForecast.destroy();
return { ok: ok, noView: noView, still: still, collapsed: root.has('collapsed'),
  title: root.children[0].textContent, buttons: buttons, pressed: pressed, options: options,
  credit: credit, removed: mount.children.length };
"""


@pytest.fixture(scope="module")
def ran(tmp_path_factory):
    prelude = PRELUDE
    for key, body in _bodies().items():
        prelude = prelude.replace(key, body)
    return run_scenarios(tmp_path_factory.mktemp("pointforecast"),
                         ["directions.js", "pointforecast.js"], SCENARIOS,
                         extra_prelude=prelude)


def test_skewt_axes(ran):
    r = value(ran, "skewt_axes")
    assert r["yBottom"] == pytest.approx(0) and r["yTop"] == pytest.approx(0)
    assert r["lowerIsHigher"] is True
    # Log pressure: 1000 to 500 hPa is as tall as 500 to 250.
    assert r["decadeA"] == pytest.approx(r["decadeB"])
    # Isotherms lean 45 degrees: as far right as they rise.
    assert r["lean"] == pytest.approx(0)
    assert r["warmerRight"] > 0 and r["sameT"] is True
    assert r["isobars"] == [1000, 850, 700, 500, 400, 300, 250, 200]
    assert r["isotherms"][0] == -100 and r["isotherms"][-1] == 40
    assert r["dry"] == pytest.approx(26.85) and r["dryUp"] is True


def test_meteogram_lines_per_model_with_the_ensemble_band(ran):
    r = value(ran, "meteogram")
    assert [line[0] for line in r["lines"]] == ["ecmwf_ifs025", "gfs_seamless", "icon_seamless"]
    assert len({line[1] for line in r["lines"]}) == 3
    assert all(line[2] == r["times"] for line in r["lines"])
    assert r["label"] == "Temperature" and r["units"].endswith("C")
    assert r["bandLen"] == r["times"] and r["filled"] == 72 and r["ordered"] is True
    assert r["windBand"] is None and r["windLines"] == 3 and r["empty"] == 0


def test_metar_in_any_shape_and_the_nearest_within_30_km(ran):
    r = value(ran, "metar_shapes")
    assert r["awc"]["station"] == "LSZH" and r["awc"]["temp_c"] == 4
    assert r["awc"]["wind_dir"] == 240 and r["awc"]["wind_kt"] == 8
    assert r["awc"]["obs_ms"] == 1795508400000
    assert r["snake"]["station"] == "LSZB" and r["snake"]["temp_c"] == 1
    assert r["snake"]["obs_ms"] == 1795508400000
    assert r["feature"]["station"] == "LSZX" and r["feature"]["lon"] == 8.0
    assert r["junk"] is None
    assert r["near"] == "LSZH" and 9 < r["within"] < 11
    assert r["far"] is None and r["wrapped"] == "LSZX"
    b5 = r["b5"]
    assert b5["station"] == "K2C8" and b5["raw"].startswith("METAR K2C8 240715Z")
    assert (b5["temp_c"], b5["wind_dir"], b5["wind_kt"]) == (-14, 200, 5)
    assert b5["obs_ms"] == 1795504500000 and b5["distance_km"] < 3
    assert r["b5none"] is None


def test_open_draws_models_sounding_and_metar_from_the_hook(ran):
    r = value(ran, "open_with_metar_hook")
    assert r["point"] == [
        "/api/forecast/point?lat=47.37&lon=8.54&models=ecmwf_ifs025%2Cgfs_seamless%2Cicon_seamless"]
    assert r["sounding"] == [
        "/api/forecast/sounding?lat=47.37&lon=8.54&time=2026-11-24T00%3A00Z&model=ecmwf_ifs025"]
    assert r["avwx"] == [] and r["hook"] == [[47.37, 8.54, 30]]
    assert r["st"]["hour"] == 0 and r["st"]["hours"] == 384 and r["st"]["sounding"] is True
    assert r["st"]["metar"]["station"] == "LSZH"
    assert "47.37 N, 8.54 E" in r["status"] and "run 2026-11-24 03:00 UTC" in r["status"]
    assert r["placeType"] == "Point forecast"
    assert ["SOURCE", "Open-Meteo.com (CC BY 4.0)"] in r["placeRows"]
    assert r["metarShown"] == "block"
    assert "LSZH" in r["metarText"] and "24008KT" in r["metarText"]
    assert "Observed 4 " in r["metarText"] and "for Tue 24 00:00 UTC" in r["metarText"]
    assert r["skewShown"] == "block"
    assert r["skewHead"][1].startswith("Skew-T log-P")
    assert "levels under the ground left out" in r["skewHead"][1]
    assert r["keys"][-1].startswith("ECMWF ensemble 10 to 90%")
    assert r["lines"] > 50 and r["collapsed"] is False


def test_metar_route_fallback_and_silence_without_one(ran):
    r = value(ran, "metar_route_fallback")
    url = r["withRoute"]["url"]
    assert url.startswith("/api/avwx/metar?south=47.100&west=8.") and "&north=47.640" in url
    assert r["withRoute"]["metar"]["station"] == "LSZH"
    metar = r["withRoute"]["metar"]
    assert (metar["temp_c"], metar["dewp_c"]) == (4, 1)
    assert (metar["wind_dir"], metar["wind_kt"]) == (240, 8)
    assert metar["obs_ms"] == 1795478400000 and metar["raw"].startswith("LSZH 240000Z")
    assert r["without"] is None and r["shown"] == "none"
    assert "METAR" not in r["status"]


def test_hour_slider_debounces_the_sounding_and_models_toggle(ran):
    r = value(ran, "hour_and_models")
    assert r["before"] == 1 and r["right"] == 1
    assert len(r["after"]) == 2 and "time=2026-11-25T07%3A00Z" in r["after"][1]
    assert r["hourText"] == "Wed 25 07:00 UTC"
    assert r["four"] == ["ecmwf_ifs025", "gfs_seamless", "icon_seamless", "best"]
    assert r["refused"] == "Up to four models at once."
    assert r["points"][-1].endswith("models=ecmwf_ifs025%2Cicon_seamless%2Cbest")
    assert r["pressed"] == ["true", "false", "true", "true", "false"]
    assert r["variable"] == "precipitation" and r["selectValue"] == "precipitation"
    assert r["head"][-1].startswith("ECMWF ensemble")


def test_failures_are_sentences(ran):
    r = value(ran, "map_centre_and_errors")
    assert r["url"].startswith("/api/forecast/point?lat=47.37&lon=8.54&")
    assert r["refused"] == "The point forecast did not load (models must be at most 4 of ...)."
    assert r["limited"].startswith("Open-Meteo's free allowance is used up")
    assert r["offline"] == "The point forecast did not load (offline)."
    assert r["skewHead"].startswith("Skew-T: Met Office UKV 2 km has no data")
    assert r["skewShown"] == "none" and r["bad"] is True


def test_static_build_asks_nothing(ran):
    r = value(ran, "static_build")
    assert r["status"] == "The point forecast needs the live server."
    assert r["requests"] == 0 and r["route"] == "The point forecast needs the live server."


def test_route_weather_from_the_directions_panel(ran):
    r = value(ran, "route_from_directions")
    assert r["hiddenFirst"] == "none" and r["shown"] == ""
    body = r["post"]["body"]
    assert r["post"]["method"] == "POST"
    assert body["geometry"] == [[8.5, 47.0], [8.5, 47.2], [8.5, 47.45]]
    assert body["distance_m"] == 50000 and body["duration_s"] == 3000
    assert body["steps"] == [{"distance_m": 30000, "duration_s": 1500},
                             {"distance_m": 20000, "duration_s": 1500}]
    assert "depart" not in body
    assert r["summary"].startswith("Weather along the route: 3 places")
    assert len(r["rows"]) == 3 and r["rows"][0].startswith("km 0, 08:00 UTC:")
    assert r["rows"][1].startswith("km 25, 08:25 UTC: 2 ") and "fog" in r["rows"][1]
    assert r["drawn"] == 3 and r["types"] == ["Route weather"] * 3
    rows = dict(r["firstRows"])
    assert rows["AT"] == "km 0, Tue 24 08:00 UTC" and rows["WEATHER"] == "Overcast"
    assert rows["DRIVING"] == "no concern"
    # The fixture's morning: overcast, then fog at 1.7 km and at 580 m visibility.
    assert r["colours"] == ["#38d39f", "#ffb000", "#ff4d4d"]
    assert "1 with a warning, 1 to watch" in r["summary"]
    assert r["card"]["type"] == "Route weather" and r["card"]["name"] == "Weather at km 25"
    assert ["AT", "km 25, Tue 24 08:25 UTC"] in r["card"]["rows"]
    assert r["cleared"] == {"marks": 0, "list": 0, "shown": ""}
    assert r["state"] == 0


def test_route_failures_are_sentences(ran):
    r = value(ran, "route_error")
    assert r["short"] is None
    assert r["text"] == ("The weather along the route did not load "
                         "(depart must be an ISO date and time).")
    assert r["sentence"] == "The route has no line to sample."
    assert r["depart"] == "soon" and r["summary"] == "No weather along this route."


def test_panel(ran):
    r = value(ran, "panel")
    assert r["ok"] is True and r["noView"] is False and r["still"] == 1
    assert r["collapsed"] is True and r["title"] == "Point forecast"
    assert r["buttons"] == ["FORECAST AT MAP CENTRE", "ECMWF", "GFS", "ICON", "BEST", "ICON-D2",
                            "AROME", "HRRR", "UKV"]
    assert r["pressed"][1:] == ["true", "true", "true", "false", "false", "false", "false",
                                "false"]
    assert r["options"] == ["temperature_2m", "precipitation", "wind_speed_10m",
                            "wind_gusts_10m", "cloud_cover", "pressure_msl"]
    assert r["credit"] is True and r["removed"] == 0


def test_page_registers_the_module():
    page = PAGE.read_text(encoding="utf-8")
    assert "{ global: 'SDAPointForecast', mount: 'ext-pointforecast' }" in page
    assert '<div id="ext-pointforecast"></div>' in page
    assert '<script src="static/js/pointforecast.js"></script>' in page
    assert page.index("static/js/directions.js") >= 0


def test_module_text_is_ascii_and_never_sets_html():
    for path in (MODULE, JS_DIR / "directions.js"):
        text = path.read_text(encoding="utf-8")
        assert "innerHTML" not in text, path.name
        assert "insertAdjacentHTML" not in text and "outerHTML" not in text, path.name
        assert all(ord(ch) < 127 for ch in text), path.name + " must stay ASCII"
