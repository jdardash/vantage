# ruff: noqa: E501  (embedded JavaScript)
"""Tests for the directions panel (static/js/directions.js).

Runs under Node's `vm` with the DOM stub and fake Cesium from tests/globe_vm.py. The
fake /api/directions answers are the server's own output for the captured fixtures
(sda.directions.parse_osrm and parse_transit on tests/data), so the panel is checked
against the shape the route really returns.
"""

from __future__ import annotations

import json
from pathlib import Path

import pytest

from sda.directions import parse_brouter, parse_osrm, parse_transit
from tests.globe_vm import JS_DIR, NODE, run_scenarios, value

MODULE = JS_DIR / "directions.js"
DATA = Path(__file__).resolve().parent / "data"
needs_node = pytest.mark.skipif(NODE is None, reason="node is not installed")


def _route(name: str, parse) -> str:
    raw = json.loads((DATA / name).read_text(encoding="utf-8"))
    out = (parse(raw, "drive") if parse is parse_osrm else parse(raw)).to_dict()
    out["cached"] = False
    return json.dumps(out)


EXTRA = r"""
Cesium.Cartesian3.fromDegreesArray = function (a) {
  var out = []; for (var i = 0; i + 1 < a.length; i += 2)
    out.push(Cesium.Cartesian3.fromDegrees(a[i], a[i + 1], 0)); return out; };
Cesium.HeightReference = { CLAMP_TO_GROUND: 1 };
function Dash(o) { this.dash = true; this.color = o.color; }
Cesium.PolylineDashMaterialProperty = Dash;
var POSTS = [];
var baseFetch = fetch;
this.fetch = function (url, opts) {
  if (opts && opts.body) POSTS.push({ url: String(url), method: opts.method,
    body: JSON.parse(opts.body) });
  return baseFetch(url);
};
var DRIVE = __DRIVE__;
var TRANSIT = __TRANSIT__;
var NOTES = [];
var v = makeViewer();
v.camera.pickEllipsoid = function () { return Cesium.Cartesian3.fromDegrees(8.52, 12.0, 0); };
var ctx = { viewer: v, mount: new El('div'), api: '',
  addIntelItem: function (t) { NOTES.push(t); } };
function status() { return byClass(ctx.mount, 'sdadir-status')[0].textContent; }
function inputs() { return byClass(ctx.mount, 'sdadir-input').filter(function (e) {
  return e.getAttribute('type') === 'text'; }); }
function ents() { var ds = v.dataSources.list[0]; return ds ? ds.entities.values : []; }
"""

SCENARIOS: dict[str, str] = {}


def scenario(name: str, body: str) -> None:
    assert name not in SCENARIOS
    SCENARIOS[name] = body


scenario("fmt", r"""
var D = SDADirections;
return [D.formatDuration(3900), D.formatDuration(720), D.formatDistance(850),
        D.formatDistance(12400)];
""")

scenario("pure", r"""
var D = SDADirections;
return {
  short: [D.formatDuration(10), D.formatDuration(3599), D.formatDuration(90000)],
  dist: [D.formatDistance(4), D.formatDistance(996), D.formatDistance(245400)],
  typed: D.parsePoint('12.0, 8.52'), name: D.parsePoint('Kano'), bad: D.parsePoint('95, 10'),
  shortName: D.shortName('Kano, Kano Municipal, Kano State, Nigeria'),
  transit: [D.transitWord('SUBURBAN'), D.transitWord('BUS'), D.transitWord('CABLE_TRAM')],
  total: D.totalLine({ mode: 'walk', duration_s: 1200, distance_m: 1496.9 }),
  bounds: D.bounds([[1, 2], [3, -1], [2, 5]])
};
""")

scenario("panel", r"""
SDADirections.init(ctx);
var st = SDADirections._state();
return {
  title: byTag(ctx.mount, 'H3')[0].textContent,
  modes: ['Drive', 'Walk', 'Cycle', 'Hike', 'Transit'].map(function (t) {
    return buttonNamed(ctx.mount, t).className; }),
  inputs: inputs().map(function (i) { return i.getAttribute('placeholder'); }),
  departShown: st.departRow.style.display,
  status: status(),
  go: !!buttonNamed(ctx.mount, 'GET DIRECTIONS')
};
""")

scenario("route_over_a_reload", r"""
var WORK = {};
window.SDARecover = { unsaved: function (key, read, put, save) { WORK[key] = { read: read, put: put, save: save }; } };
route('/api/directions', DRIVE);
SDADirections.init(ctx);
inputs()[0].value = '12.0, 8.52'; inputs()[1].value = '11.98, 8.545';
var none = null, st;
await SDADirections.go(); await settle();
var kept = JSON.parse(JSON.stringify(WORK.directions.read()));
// The page again, with nothing in it, and no answer to be had.
route('/api/directions', {}, 500);
var fresh = { viewer: makeViewer(), mount: new El('div'), api: '', addIntelItem: function () {} };
var posts = POSTS.length;
SDADirections.init(fresh);
var empty = WORK.directions.read();
WORK.directions.put(kept.state);
ctx = fresh;
var ds = fresh.viewer.dataSources.list[0];
return { what: kept.what, empty: empty, typed: inputs().map(function (i) { return i.value; }), posts: POSTS.length - posts,
  line: ds.entities.values.filter(function (e) { return e.polyline; }).length,
  total: byClass(fresh.mount, 'sdadir-total')[0].textContent, flew: !!fresh.viewer.camera.flown };
""")

scenario("drive", r"""
route('/api/directions', DRIVE);
SDADirections.init(ctx);
inputs()[0].value = '12.0, 8.52';
inputs()[1].value = '11.98, 8.545';
var r = await SDADirections.go();
await settle();
var steps = byClass(ctx.mount, 'sdadir-step');
var line = ents().filter(function (e) { return e.polyline; })[0];
var stops = ents().filter(function (e) { return e.point; });
steps[3].fire('click');
var marker = ents().filter(function (e) { return e.id === 'sdadir-step'; })[0];
return {
  ok: !!r, post: POSTS[0], status: status(),
  total: byClass(ctx.mount, 'sdadir-total')[0].textContent,
  credit: byClass(ctx.mount, 'sdadir-credit')[0].textContent,
  steps: steps.length, first: steps[0].textContent, last: steps[steps.length - 1].textContent,
  clamp: line.polyline.clampToGround, lineType: line.properties.type,
  lineRows: line.properties.detail_rows, lineName: line.name,
  stops: stops.map(function (e) { return [e.properties.type, e.label.text,
    e.point.heightReference]; }),
  on: steps[3].className, markerType: marker.properties.type, markerName: marker.name,
  flyTo: v.camera.flown.destination ? Cesium.Cartographic.fromCartesian(
    v.camera.flown.destination).height : null,
  notes: NOTES
};
""")

scenario("no_route_sentence", r"""
route('/api/directions', { detail: 'No route between these points by cycle' }, 404);
SDADirections.init(ctx);
SDADirections.setMode('cycle');
inputs()[0].value = '21.3, -157.86';
inputs()[1].value = '34.05, -118.24';
await SDADirections.go();
await settle();
return { status: status(), bad: byClass(ctx.mount, 'sdadir-status')[0].className,
  mode: POSTS[0].body.mode, drawn: ents().length,
  steps: byClass(ctx.mount, 'sdadir-step').length };
""")

scenario("busy_and_offline", r"""
route('/api/directions',
  { detail: 'The free routing server is busy; try again in a minute' }, 503);
SDADirections.init(ctx);
inputs()[0].value = '12.0, 8.52';
inputs()[1].value = '11.98, 8.545';
await SDADirections.go();
var busy = status();
window.fetch = function () { return Promise.reject(new Error('offline')); };
await SDADirections.go();
return [busy, status()];
""")

scenario("transit", r"""
route('/api/directions', TRANSIT);
SDADirections.init(ctx);
SDADirections.setMode('transit');
var st = SDADirections._state();
st.departEl.value = '2026-11-24T09:00';
inputs()[0].value = '52.52, 13.405';
inputs()[1].value = '52.5075, 13.3326';
await SDADirections.go();
await settle();
var legs = byClass(ctx.mount, 'sdadir-leg').map(function (e) { return e.textContent; });
var lines = ents().filter(function (e) { return e.polyline; });
return {
  departShown: st.departRow.style.display, body: POSTS[0].body,
  legs: legs, sub: byClass(ctx.mount, 'sdadir-sub').map(function (e) { return e.textContent; }),
  lines: lines.map(function (e) { return [e.properties.type, e.name,
    !!e.polyline.material.dash, e.polyline.clampToGround]; }),
  rows: lines[1].properties.detail_rows.map(function (r) { return r[0]; }),
  credit: byClass(ctx.mount, 'sdadir-credit')[0].textContent
};
""")

scenario("geocode", r"""
route('/api/geocode', { results: [{ name: 'Kano, Kano Municipal, Kano State, Nigeria',
  lat: 12.0, lon: 8.52 }] });
route('/api/directions', DRIVE);
SDADirections.init(ctx);
inputs()[0].value = 'Kano';
buttonNamed(ctx.mount, 'Centre').fire('click');
var centre = inputs()[0].value;
inputs()[0].value = 'Kano';
var centreRow = byClass(ctx.mount, 'sdadir-small').filter(function (b) {
  return b.textContent === 'Centre'; })[1];
centreRow.fire('click');
await SDADirections.go();
var first = { from: inputs()[0].value, to: inputs()[1].value, post: POSTS[0].body.points,
  geocoded: REQUESTS.filter(function (u) { return u.indexOf('/api/geocode') === 0; }) };
route('/api/geocode', { results: [] });
inputs()[0].value = 'Atlantis';
await SDADirections.go();
return { centre: centre, first: first, missing: status(), posts: POSTS.length };
""")

scenario("stops_and_static", r"""
SDADirections.init(ctx);
var add = buttonNamed(ctx.mount, '+ Stop');
for (var i = 0; i < 12; i++) add.fire('click');
var many = inputs().length;
var disabled = add.disabled;
buttonNamed(ctx.mount, 'x').fire('click');
var fewer = inputs().length;
inputs()[0].value = 'a';
SDADirections.setTo({ lon: 8.545, lat: 11.98, name: 'Kano Airport' });
var to = inputs()[inputs().length - 1].value;
var ctx2 = { viewer: v, mount: new El('div'), api: '', isStatic: true };
SDADirections.init(ctx2);
byClass(ctx2.mount, 'sdadir-input').forEach(function (x) { x.value = '1, 1'; });
await SDADirections.go();
return { many: many, disabled: disabled, fewer: fewer, to: to,
  staticStatus: byClass(ctx2.mount, 'sdadir-status')[0].textContent, requests: REQUESTS.length,
  oldPanelGone: ctx.mount.children.length };
""")


scenario("no_weather_module", r"""
route('/api/directions', DRIVE);
SDADirections.init(ctx);
var btn = buttonNamed(ctx.mount, 'WEATHER ALONG THIS ROUTE');
inputs()[0].value = '12.0, 8.52';
inputs()[1].value = '11.98, 8.545';
await SDADirections.go();
await settle();
var noModule = btn.style.display;
var asked = await SDADirections.weatherAlongRoute();
var CALLS = [];
window.SDAPointForecast = { routeWeather: function (r, o) {
  CALLS.push([r.distance_m, typeof o.mount.appendChild, o.depart]); return Promise.resolve(1); },
  clearRoute: function () { CALLS.push('clear'); } };
await SDADirections.go();
await settle();
var withModule = btn.style.display;
btn.fire('click');
delete window.SDAPointForecast;
return { noModule: noModule, asked: asked, withModule: withModule, calls: CALLS };
""")


# The hike runs with Map tools loaded: the panel takes profileStats and trackToGPX from it.
HIKE_SCENARIOS: dict[str, str] = {}

HIKE_SCENARIOS["hike"] = r"""
route('/api/directions', HIKE);
SDADirections.init(ctx);
var st = SDADirections._state();
var hiddenBefore = st.hikeRow.style.display;
SDADirections.setMode('hike');
inputs()[0].value = '46.5, 8.0';
inputs()[1].value = '46.55, 8.05';
st.fitnessEl.value = '15';
st.profileEl.value = 'trekking';
var r = await SDADirections.go();
await settle();
var line = ents().filter(function (e) { return e.polyline; })[0];
st.chartEl.fire('click', { offsetX: 150 });
var clicked = st.chartInfoEl.textContent;
var mark = SDADirections.markAlong(3000);
var dot = ents().filter(function (e) { return e.id === 'sdadir-elev'; })[0];
var gpx = SDADirections.gpx();
return {
  ok: !!r, body: POSTS[0].body, hiddenBefore: hiddenBefore, hikeRow: st.hikeRow.style.display,
  total: byClass(ctx.mount, 'sdadir-total')[0].textContent,
  elev: st.elevEl.textContent, rule: st.ruleEl.textContent, shown: st.hikeEl.style.display,
  chart: st.chartEl.style.display, gpxRow: st.gpxRow.style.display,
  rows: line.properties.detail_rows, clicked: clicked, mark: [mark.d, mark.h],
  dotType: dot.properties.type, dotRows: dot.properties.detail_rows, dotName: dot.name,
  gpxHead: gpx.slice(0, 120), trkpts: (gpx.match(/<trkpt /g) || []).length,
  eles: (gpx.match(/<ele>/g) || []).length, gpxName: /<name>([^<]*)<\/name>/.exec(gpx)[1],
  credit: byClass(ctx.mount, 'sdadir-credit')[0].textContent,
  steps: byClass(ctx.mount, 'sdadir-step').map(function (x) { return x.textContent; })
};
"""

HIKE_SCENARIOS["gpx_writer"] = r"""
var T = SDAMapTools;
var g = T.trackToGPX('A & B', [[8, 46, 100.04], [8.1, 46.1], [200, 0]], { desc: 'x < y' });
return { g: g, one: T.trackToGPX('x', [[8, 46]]), back: T.gpxToDrawings(g).drawings.length };
"""

HIKE_SCENARIOS["hike_back_to_drive"] = r"""
route('/api/directions', HIKE);
SDADirections.init(ctx);
SDADirections.setMode('hike');
inputs()[0].value = '46.5, 8.0';
inputs()[1].value = '46.55, 8.05';
await SDADirections.go();
await settle();
route('/api/directions', DRIVE);
SDADirections.setMode('drive');
await SDADirections.go();
await settle();
var st = SDADirections._state();
return { shown: st.hikeEl.style.display, row: st.hikeRow.style.display,
  body: POSTS[1].body, gpxRow: st.gpxRow.style.display };
"""


@pytest.fixture(scope="module")
def ran_hike(tmp_path_factory):
    extra = (EXTRA.replace("__DRIVE__", _route("osrm_car_kano.json", parse_osrm))
             .replace("__TRANSIT__", _route("transitous_plan.json", parse_transit))
             + "var HIKE = " + _route("brouter_hike_bernese.json", parse_brouter) + ";\n")
    return run_scenarios(tmp_path_factory.mktemp("directions_hike"),
                         ["maptools.js", "directions.js"], HIKE_SCENARIOS, extra)


@needs_node
def test_hike_panel_climb_rule_chart_and_gpx(ran_hike):
    r = value(ran_hike, "hike")
    assert r["ok"] and r["hiddenBefore"] == "none" and r["hikeRow"] == "flex"
    assert r["body"]["mode"] == "hike" and r["body"]["profile"] == "trekking"
    assert r["body"]["fitness"] == 15
    assert r["total"].endswith("6.3 km on trails")
    assert r["elev"].startswith(
        "Ascent 941 m, descent 312 m; hardest grade alpine hiking (SAC T4)")
    assert "Walking time" in r["elev"] and "Naismith alone" in r["elev"]
    assert "Lowest 2,696 m, highest 3,623 m; steepest 34 deg" in r["elev"]
    assert "Naismith's rule" in r["rule"] and "Tranter's correction" in r["rule"]
    assert r["shown"] == "block" and r["chart"] == "block" and r["gpxRow"] == "flex"
    rows = dict(r["rows"])
    assert rows["ASCENT"] == "941 m" and rows["HARDEST"] == "alpine hiking (SAC T4)"
    assert "Naismith" in rows["TIME RULE"] and "BRouter" in rows["SOURCE"]
    assert "along:" in r["clicked"]
    assert abs(r["mark"][0] - 3000) < 400
    assert r["dotType"] == "Hike profile point" and r["dotName"].startswith("Hike point")
    assert dict(r["dotRows"])["HEIGHT"].endswith(" m")
    assert r["gpxHead"].startswith('<?xml version="1.0" encoding="UTF-8"?>\n<gpx version="1.1"')
    assert r["trkpts"] == 37 and r["eles"] == 37
    assert r["gpxName"] == "Route on trails, 6.3 km"
    assert "BRouter" in r["credit"]
    assert r["steps"][0].startswith("1Start on the path")


@needs_node
def test_gpx_writer_in_map_tools(ran_hike):
    r = value(ran_hike, "gpx_writer")
    assert "<name>A &amp; B</name>" in r["g"] and "<desc>x &lt; y</desc>" in r["g"]
    assert r["g"].count("<trkpt ") == 2 and "<ele>100</ele>" in r["g"]
    assert r["one"] is None and r["back"] == 1


@needs_node
def test_hike_parts_hide_for_other_modes(ran_hike):
    r = value(ran_hike, "hike_back_to_drive")
    assert r["shown"] == "none" and r["row"] == "none" and r["gpxRow"] == "flex"
    assert "profile" not in r["body"] and "fitness" not in r["body"]


@pytest.fixture(scope="module")
def ran(tmp_path_factory):
    extra = (EXTRA.replace("__DRIVE__", _route("osrm_car_kano.json", parse_osrm))
             .replace("__TRANSIT__", _route("transitous_plan.json", parse_transit)))
    return run_scenarios(tmp_path_factory.mktemp("directions"), ["directions.js"],
                         SCENARIOS, extra)


@needs_node
def test_formatting(ran):
    assert value(ran, "fmt") == ["1 h 05 min", "12 min", "850 m", "12.4 km"]


@needs_node
def test_pure_helpers(ran):
    r = value(ran, "pure")
    assert r["short"] == ["1 min", "1 h 00 min", "25 h 00 min"]
    assert r["dist"] == ["10 m", "1.0 km", "245 km"]
    assert r["typed"] == {"lon": 8.52, "lat": 12.0}
    assert r["name"] is None and r["bad"] is None
    assert r["shortName"] == "Kano, Kano Municipal"
    assert r["transit"] == ["Suburban rail", "Bus", "Cable tram"]
    assert r["total"] == "20 min, 1.5 km on foot"
    assert r["bounds"] == {"w": 1, "s": -1, "e": 3, "n": 5}


@needs_node
def test_panel(ran):
    r = value(ran, "panel")
    assert r["title"] == "Directions" and r["go"]
    assert r["modes"] == ["mode-btn active", "mode-btn", "mode-btn", "mode-btn", "mode-btn"]
    assert r["inputs"] == ["From: place or lat, lon", "To: place or lat, lon"]
    assert r["departShown"] == "none"
    assert r["status"].startswith("Type a place")


@needs_node
def test_drive_route_drawn_with_steps(ran):
    r = value(ran, "drive")
    assert r["ok"] and r["status"] == ""
    assert r["post"]["url"] == "/api/directions" and r["post"]["method"] == "POST"
    assert r["post"]["body"] == {"mode": "drive", "points": [[8.52, 12.0], [8.545, 11.98]]}
    assert r["total"] == "6 min, 5.4 km by car"
    assert "OpenStreetMap" in r["credit"] and "OSRM" in r["credit"]
    assert r["steps"] == 11
    assert r["first"] == "1Head south150 m"
    assert r["last"].startswith("11Arrive at your destination")
    assert r["clamp"] is True and r["lineType"] == "Route"
    assert r["lineName"].startswith("Route by car")
    assert ["DISTANCE", "5.4 km"] in r["lineRows"]
    assert r["stops"] == [["Route stop", "A", 1], ["Route stop", "B", 1]]
    assert r["on"] == "sdadir-step on"
    assert r["markerType"] == "Route step"
    assert r["markerName"] == "Step 4: Turn right onto Kofar Mata Road (F128)"
    assert r["flyTo"] == pytest.approx(700, abs=1)
    assert r["notes"] == ["Directions by car: 6 min, 5.4 km by car"]


@needs_node
def test_no_route_sentence_shown(ran):
    r = value(ran, "no_route_sentence")
    assert r["status"] == "No route between these points by cycle"
    assert r["bad"] == "sdadir-status bad" and r["mode"] == "cycle"
    assert r["drawn"] == 0 and r["steps"] == 0


@needs_node
def test_busy_and_offline_sentences(ran):
    busy, offline = value(ran, "busy_and_offline")
    assert busy == "The free routing server is busy; try again in a minute"
    assert offline == "The server did not answer; is it running?"


@needs_node
def test_transit_legs(ran):
    r = value(ran, "transit")
    assert r["departShown"] == "flex"
    assert r["body"]["mode"] == "transit" and r["body"]["depart"].endswith("Z")
    assert len(r["legs"]) == 3
    assert r["legs"][0].startswith("WalkWalk 500 m to S Hackescher Markt (Berlin)")
    assert r["legs"][1].startswith(
        "S3Suburban rail towards S Charlottenburg Bhf (Berlin), from S Hackescher Markt (Berlin),"
        " 5 stops (")
    assert "0 changes" in " ".join(r["sub"])
    assert [x[0] for x in r["lines"]] == ["Transit leg"] * 3
    assert [x[2] for x in r["lines"]] == [True, False, True]
    assert all(x[3] for x in r["lines"])
    assert r["lines"][1][1] == "Suburban rail S3 towards S Charlottenburg Bhf (Berlin)"
    assert r["rows"][:3] == ["MODE", "LINE", "TOWARDS"] and "OPERATOR" in r["rows"]
    assert "Transitous" in r["credit"]


@needs_node
def test_geocode_and_map_centre(ran):
    r = value(ran, "geocode")
    assert r["centre"] == "Map centre 12.00000, 8.52000"
    first = r["first"]
    assert first["from"] == "Kano, Kano Municipal"
    assert first["to"] == "Map centre 12.00000, 8.52000"
    assert first["geocoded"] == ["/api/geocode?q=Kano"]
    assert first["post"][0] == [8.52, 12.0]
    assert r["missing"] == 'Could not find "Atlantis".' and r["posts"] == 1


@needs_node
def test_stops_limit_and_static(ran):
    r = value(ran, "stops_and_static")
    assert r["many"] == 10 and r["disabled"] is True and r["fewer"] == 9
    assert r["to"] == "Kano Airport"
    assert r["staticStatus"] == (
        "Directions need the server: the free routers are reached through it.")
    assert r["requests"] == 0 and r["oldPanelGone"] == 0


def test_module_text_rules():
    text = MODULE.read_text(encoding="utf-8")
    assert text.isascii() and "innerHTML" not in text


@needs_node
def test_weather_along_the_route_button_needs_the_point_forecast(ran):
    r = value(ran, "no_weather_module")
    assert r["noModule"] == "none" and r["asked"] is None
    assert r["withModule"] == ""
    assert r["calls"][0] == "clear" and len(r["calls"]) == 2
    assert r["calls"][1][0] > 5000 and r["calls"][1][1:] == ["function", None]


@needs_node
def test_the_route_is_framed_clear_of_the_drawer(tmp_path):
    js = r"""
  var D = window.SDADirections;
  var b = { w: -105.3, e: -104.7, s: 39.6, n: 39.9 };
  function px(r, lon, lat, W, H) { return [(lon - r.w) / (r.e - r.w) * W, (r.n - lat) / (r.n - r.s) * H]; }
  var d = D.frameRect(b, 1440, 900, { left: 440, right: 70 });
  var p = D.frameRect(b, 390, 844, { top: 60, bottom: 520 });
  return { desk: [px(d, b.w, b.n, 1440, 900), px(d, b.e, b.s, 1440, 900)],
    phone: [px(p, b.w, b.n, 390, 844), px(p, b.e, b.s, 390, 844)] };
"""
    r = value(run_scenarios(tmp_path, ["directions.js"], {"frame": js}), "frame")
    (x0, y0), (x1, y1) = r["desk"]
    assert 440 < x0 < x1 < 1370 and 0 < y0 < y1 < 900
    assert x1 - x0 > 600  # it fills the open part, not a corner of it
    (x0, y0), (x1, y1) = r["phone"]
    assert 0 < x0 < x1 < 390 and 60 < y0 < y1 < 844 - 520


@needs_node
def test_a_route_comes_back_after_a_graphics_loss_without_asking_the_router(ran):
    r = value(ran, "route_over_a_reload")
    assert r["what"] == "the route" and r["empty"] is None
    assert r["typed"] == ["12.00000, 8.52000", "11.98000, 8.54500"] and r["posts"] == 0
    assert r["line"] >= 1 and r["total"] and r["flew"] is False
