"""Tests for the globe's 16-day forecast overlay (static/js/forecast.js).

The JavaScript runs under Node's `vm` with the DOM stub and fake Cesium from
tests/globe_vm.py; GET /api/weather/forecast is answered by the fake fetch table,
so nothing touches the network. The ground primitive is a fake that records its
instances and lets a scenario say when it is ready and read the colours written.
"""

from __future__ import annotations

from pathlib import Path

import pytest

from tests.globe_vm import JS_DIR, NODE, run_scenarios, value

ROOT = Path(__file__).resolve().parent.parent
PAGE = ROOT / "src" / "sda" / "templates" / "worldview.html"
MODULE = JS_DIR / "forecast.js"

DEG = chr(0xB0)

pytestmark = pytest.mark.skipif(NODE is None, reason="node is not installed")

PRELUDE = r"""
Cesium.Color.fromBytes = function (r, g, b, a) { var c = new Col('rgb(' + r + ',' + g + ',' + b +
  ')', a / 255); c.rgb = [r, g, b]; return c; };
Cesium.Rectangle = { fromDegrees: function (w, s, e, n) { return { w: w, s: s, e: e, n: n }; } };
Cesium.RectangleGeometry = function (o) { this.rectangle = o.rectangle; };
Cesium.GeometryInstance = function (o) { this.geometry = o.geometry; this.id = o.id;
  this.attributes = o.attributes; };
Cesium.PerInstanceColorAppearance = function (o) { this.opts = o; };
Cesium.PerInstanceColorAppearance.VERTEX_FORMAT = 'pos';
Cesium.ColorGeometryInstanceAttribute = {
  fromColor: function (c) { return { value: c }; },
  toValue: function (c) { return c; }
};
var PRIMS = [];
function FakeGround(o) { this.opts = o; this.ready = false; this.attrs = {}; PRIMS.push(this);
  var self = this;
  o.geometryInstances.forEach(function (inst, i) {
    self.attrs[i] = { color: inst.attributes.color.value };
  });
}
FakeGround.prototype.getGeometryInstanceAttributes = function (id) {
  var list = this.opts.geometryInstances;
  for (var i = 0; i < list.length; i++) if (list[i].id === id) return this.attrs[i];
  return undefined;
};
Cesium.GroundPrimitive = FakeGround;
function Labels() { this.list = []; }
Labels.prototype.add = function (o) { this.list.push(o); return o; };
Labels.prototype.get = function (i) { return this.list[i]; };
Object.defineProperty(Labels.prototype, 'length', {
  get: function () { return this.list.length; } });
Cesium.LabelCollection = Labels;
var CARDS = [];
var v = makeViewer();
v.scene.groundPrimitives = { list: [], add: function (p) { this.list.push(p); return p; },
  remove: function (p) { var at = this.list.indexOf(p); if (at >= 0) this.list.splice(at, 1);
    return at >= 0; } };
v.camera.computeViewRectangle = function () {
  var r = Math.PI / 180;
  return { west: 5 * r, south: 45 * r, east: 11 * r, north: 48.5 * r };
};
var mount = new El('div');
document.body.appendChild(mount);
var ctx = { viewer: v, mount: mount, api: '', isStatic: false,
  showInfoCard: function (c) { CARDS.push(c); }, addIntelItem: function () {} };

// 64 steps from 2026-11-24 00:00 UTC; two cells of 0.5 degrees.
function stepTimes() {
  var out = [], t0 = Date.UTC(2026, 10, 24);
  for (var i = 0; i < 64; i++) out.push(new Date(t0 + i * 6 * 3600000).toISOString()
    .slice(0, 16) + 'Z');
  return out;
}
function series(f) { var out = []; for (var i = 0; i < 64; i++) out.push(f(i)); return out; }
var BODY = {
  times: stepTimes(), step_deg: 0.5, cols: 2, rows: 1, fetched: '2026-11-24T03:10Z',
  attribution: 'Weather data by Open-Meteo.com (CC BY 4.0)',
  points: [
    { lat: 45.25, lon: 5.25, elevation_m: 1200,
      t: series(function (i) { return i === 2 ? -40 : 5 + i % 4; }),
      p: series(function (i) { return i === 63 ? null : (i === 2 ? 12.5 : 0); }) },
    { lat: 45.25, lon: 5.75, t: series(function (i) { return i === 2 ? 50 : null; }),
      p: series(function () { return 0; }) }
  ]
};
function frame() { v.scene.postRender.raiseEvent(); }
"""

SCENARIOS: dict[str, str] = {}

SCENARIOS["colours"] = """
return {
  cold: SDAForecast.tempColour(-30), colder: SDAForecast.tempColour(-60),
  hot: SDAForecast.tempColour(45), hotter: SDAForecast.tempColour(70),
  zero: SDAForecast.tempColour(0), none: SDAForecast.tempColour(null),
  dry: SDAForecast.rainAlpha(0), trace: SDAForecast.rainAlpha(0.05),
  light: SDAForecast.rainAlpha(0.1), full: SDAForecast.rainAlpha(20),
  flood: SDAForecast.rainAlpha(200), mid: SDAForecast.rainAlpha(5)
};
"""

SCENARIOS["steps"] = """
var times = stepTimes();
return {
  near: SDAForecast.stepNear(times, Date.UTC(2026, 10, 25, 13)),
  before: SDAForecast.stepNear(times, Date.UTC(2020, 0, 1)),
  after: SDAForecast.stepNear(times, Date.UTC(2030, 0, 1)),
  label: SDAForecast.stepLabel(times[6]),
  labels: [SDAForecast.cellLabel(BODY.points[0], 0, 'temp'),
           SDAForecast.cellLabel(BODY.points[0], 2, 'rain'),
           SDAForecast.cellLabel(BODY.points[0], 0, 'rain'),
           SDAForecast.cellLabel(BODY.points[1], 0, 'temp')]
};
"""

SCENARIOS["limit_box"] = """
function r3(b) { var o = {}; Object.keys(b).forEach(function (k) {
  o[k] = Math.round(b[k] * 100) / 100; }); return o; }
return {
  tilted: r3(SDAForecast.limitBox({ south: 10, west: -60, north: 80, east: 100 }, 45, 6, 2.4e6)),
  small: SDAForecast.limitBox({ south: 45, west: 5, north: 48.5, east: 11 }, 46.7, 8, 2.2e6),
  pacific: r3(SDAForecast.limitBox({ south: -60, west: 100, north: 60, east: -100 }, 0, 175,
                                   1e6)),
  space: SDAForecast.limitBox({ south: -90, west: -180, north: 90, east: 180 }, 0, 0, 2e7)
};
"""

SCENARIOS["load_and_draw"] = """
route('/api/weather/forecast', BODY);
SDAForecast.init(ctx);
await SDAForecast.setEnabled(true);
await settle();
var url = REQUESTS.filter(function (u) { return u.indexOf('/api/weather/forecast') === 0; });
var prim = PRIMS[PRIMS.length - 1];
var inst = prim.opts.geometryInstances;
var before = prim.attrs[0].color.rgb;
var labelsBefore = v.scene.primitives.list[0].list.map(function (l) { return l.text; });
SDAForecast.setStep(2);
var notReady = prim.attrs[0].color.rgb;
prim.ready = true;
frame();
var after = [prim.attrs[0].color.rgb, prim.attrs[1].color.rgb];
SDAForecast.setMode('rain');
var rain = [prim.attrs[0].color.rgb, prim.attrs[0].color.alpha, prim.attrs[1].color.alpha];
var labelsRain = v.scene.primitives.list[0].list.map(function (l) { return l.text; });
var st = SDAForecast.state();
return {
  urls: url, cells: inst.length, rect: inst[0].geometry.rectangle,
  idType: inst[0].id.type, background: inst[0].id.sdaBackground,
  pickable: typeof inst[0].id.sdaPick, ground: v.scene.groundPrimitives.list.length,
  before: before, notReady: notReady, after: after, rain: rain,
  labelsBefore: labelsBefore, labelsRain: labelsRain, state: st,
  time: byClass(mount, 'fcst-time')[0].textContent,
  slider: byTag(mount, 'INPUT')[0].getAttribute('max')
};
"""

SCENARIOS["click_card_and_chart"] = """
route('/api/weather/forecast', BODY);
var drawn = [];
var realCreate = document.createElement;
document.createElement = function (tag) {
  var e = realCreate.call(document, tag);
  if (String(tag).toLowerCase() === 'canvas') {
    e.getContext = function () {
      var g = { calls: 0 };
      ['clearRect', 'beginPath', 'moveTo', 'lineTo', 'stroke', 'fillRect', 'fillText']
        .forEach(function (k) { g[k] = function () { g.calls++; drawn.push(k); }; });
      return g;
    };
  }
  return e;
};
SDAForecast.init(ctx);
await SDAForecast.setEnabled(true);
await settle();
SDAForecast.setStep(2);
var prim = PRIMS[PRIMS.length - 1];
prim.opts.geometryInstances[0].id.sdaPick({ x: 1, y: 2 });
var card = CARDS[CARDS.length - 1];
var chart = byClass(mount, 'fcst-chart')[0];
return { name: card.name, type: card.type, rows: card.rows,
  chartShown: chart.style.display, head: byClass(mount, 'fcst-chart-head')[0].textContent,
  bars: drawn.filter(function (k) { return k === 'fillRect'; }).length,
  lines: drawn.filter(function (k) { return k === 'lineTo'; }).length,
  selected: SDAForecast.state().selected };
"""

SCENARIOS["errors_are_sentences"] = """
SDAForecast.init(ctx);
route('/api/weather/forecast', { times: [], points: [],
  error: "Open-Meteo's free allowance is used up for the moment (HTTP 429); " +
    "the forecast comes back within the hour." });
await SDAForecast.setEnabled(true);
await settle();
var limited = SDAForecast.state().status;
var realFetch = window.fetch;
window.fetch = function () { return Promise.reject(new Error('offline')); };
await SDAForecast.instance().load();
window.fetch = realFetch;
var offline = SDAForecast.state().status;
route('/api/weather/forecast', { detail: 'Empty bounding box' }, 400);
await SDAForecast.instance().load();
var refused = SDAForecast.state().status;
return { limited: limited, offline: offline, refused: refused, cells: PRIMS.length };
"""

SCENARIOS["static_build"] = """
ctx.isStatic = true;
SDAForecast.init(ctx);
await SDAForecast.setEnabled(true);
await settle();
return { status: SDAForecast.state().status, requests: REQUESTS.length,
  text: byClass(mount, 'fcst-status')[0].textContent };
"""

SCENARIOS["off_removes_and_play"] = """
route('/api/weather/forecast', BODY);
SDAForecast.init(ctx);
await SDAForecast.setEnabled(true);
await settle();
var on = v.scene.groundPrimitives.list.length;
var start = SDAForecast.state().step;
var playing = SDAForecast.play(true);
var label = buttonNamed(mount, 'Pause') ? 'Pause' : 'none';
await new Promise(function (r) { setTimeout(r, 500); });
var stepped = SDAForecast.state().step;
await SDAForecast.setEnabled(false);
var st = SDAForecast.state();
return { on: on, playing: playing, label: label, stepped: stepped, start: start,
  off: v.scene.groundPrimitives.list.length, labels: v.scene.primitives.list.length,
  stillPlaying: st.playing, status: st.status };
"""

SCENARIOS["panel"] = """
var ok = SDAForecast.init(ctx);
var root = mount.children[0];
var buttons = byTag(mount, 'BUTTON').map(function (b) { return b.textContent; });
var credit = mount.textContent.indexOf('Open-Meteo.com (CC BY 4.0)') >= 0;
var ticks = byClass(mount, 'fcst-ticks')[0].children.map(function (c) { return c.textContent; });
SDAForecast.setMode('rain');
var rainTicks = byClass(mount, 'fcst-ticks')[0].children.map(function (c) {
  return c.textContent; });
SDAForecast.destroy();
return { ok: ok, collapsed: root.has('collapsed'), title: root.children[0].textContent,
  buttons: buttons, credit: credit, ticks: ticks, rainTicks: rainTicks,
  removed: mount.children.length };
"""

SCENARIOS["variable_legends"] = """
return SDAForecast.VARIABLES.map(function (s) {
  var lg = SDAForecast.legendFor(s.id, 3);
  return { id: s.id, units: s.units, label: lg.label, gradient: lg.gradient, ticks: lg.ticks,
    lo: SDAForecast.variableColour(s.id, s.min === undefined ? 0 : s.min),
    hi: SDAForecast.variableColour(s.id, s.max === undefined ? 20 : s.max) };
});
"""

SCENARIOS["isobar_lines"] = """
// 3 by 3 cells of 1 degree; pressure rises west to east 1004, 1008, 1012.
var data = { cols: 3, rows: 3, step_deg: 1, box: { south: 0, west: 10, north: 3, east: 13 },
  variable: 'pressure_msl', points: [] };
for (var r = 0; r < 3; r++) for (var c = 0; c < 3; c++) {
  data.points.push({ lat: r + 0.5, lon: 10 + c + 0.5, v: [1004 + 4 * c] });
}
var lines = SDAForecast.isobarLines(data, 0, [1006, 1010, 1020]);
var joined = SDAForecast.joinSegments([[[0, 0], [1, 0]], [[2, 0], [1, 0]], [[5, 5], [6, 6]]]);
var uv = SDAForecast.windUV(36, 270);
return { lines: lines, joined: joined, uv: [Math.round(uv[0] * 100) / 100,
  Math.round(uv[1] * 100) / 100], none: SDAForecast.windUV(null, 90) };
"""

SCENARIOS["variable_urls_and_isobars"] = """
function PolyColl() { this.list = []; }
PolyColl.prototype.add = function (o) { this.list.push(o); return o; };
Object.defineProperty(PolyColl.prototype, 'length', {
  get: function () { return this.list.length; } });
Cesium.PolylineCollection = PolyColl;
var PBODY = JSON.parse(JSON.stringify(BODY));
PBODY.variable = 'pressure_msl'; PBODY.cols = 2; PBODY.rows = 2; PBODY.step_hours = 3;
PBODY.model = 'gfs_seamless'; PBODY.model_label = 'NOAA GFS';
PBODY.model_run = '2026-11-24T00:00Z';
PBODY.box = { south: 45, west: 5, north: 46, east: 6 };
PBODY.isobar_levels = [1012];
PBODY.points = [
  { lat: 45.25, lon: 5.25, v: series(function () { return 1010; }) },
  { lat: 45.25, lon: 5.75, v: series(function () { return 1014; }) },
  { lat: 45.75, lon: 5.25, v: series(function () { return 1010; }) },
  { lat: 45.75, lon: 5.75, v: series(function () { return 1014; }) }];
route('/api/weather/forecast', PBODY);
SDAForecast.init(ctx);
SDAForecast.setVariable('pressure_msl');
SDAForecast.setStepHours(3);
SDAForecast.setModel('gfs_seamless');
await SDAForecast.setEnabled(true);
await settle();
var urls = REQUESTS.filter(function (u) { return u.indexOf('/api/weather/forecast') === 0; });
var coll = v.scene.primitives.list.filter(function (x) { return x instanceof PolyColl; })[0];
var st = SDAForecast.state();
var pick = coll.list[0].id;
pick.sdaPick({ x: 1, y: 1 });
var card = CARDS[CARDS.length - 1];
var legend = byClass(mount, 'fcst-legend-label')[0].textContent;
var status = st.status;
SDAForecast.setVariable('temp');
await settle();
var back = SDAForecast.state();
return { url: urls[urls.length - 2] || urls[0], all: urls, isobars: st.isobars,
  level: pick.level, cardType: card.type, legend: legend, status: status,
  afterIsobars: back.isobars, lastUrl: urls.length ? REQUESTS[REQUESTS.length - 1] : null,
  polyLeft: v.scene.primitives.list.filter(function (x) {
    return x instanceof PolyColl; }).length };
"""

SCENARIOS["flow_hand_off"] = """
var GOT = [];
var layers = { wind: false };
window.SDAWeather = { useForecastWind: function (f) { GOT.push(f); },
  setLayer: function (k, on) { layers[k] = on; },
  isLayerOn: function (k) { return !!layers[k]; } };
var WBODY = JSON.parse(JSON.stringify(BODY));
WBODY.variable = 'wind_speed_500hPa'; WBODY.box = { south: 45, west: 5, north: 45.5, east: 6 };
WBODY.points = [
  { lat: 45.25, lon: 5.25, v: series(function () { return 36; }),
    d: series(function () { return 270; }) },
  { lat: 45.25, lon: 5.75, v: series(function () { return 72; }),
    d: series(function () { return 180; }) }];
route('/api/weather/forecast', WBODY);
SDAForecast.init(ctx);
SDAForecast.setVariable('wind_speed_500hPa');
await SDAForecast.setEnabled(true);
await settle();
var before = GOT.length;
var shown = buttonNamed(mount, 'PARTICLES').style.display;
SDAForecast.setFlow(true);
var field = GOT[GOT.length - 1];
SDAForecast.setFlow(false);
var cleared = GOT[GOT.length - 1];
delete window.SDAWeather;
return { before: before, shown: shown, cols: field.cols, rows: field.rows, west: field.west,
  u: field.u.map(function (x) { return Math.round(x * 10) / 10; }),
  v: field.v.map(function (x) { return Math.round(x * 10) / 10; }),
  label: field.label, windOn: layers.wind, cleared: cleared };
"""

SCENARIOS["minute_retry"] = """
route('/api/weather/forecast', { times: [], points: [], retry_after_s: 0.3,
  error: 'Open-Meteo allows 600 calls a minute and this grid costs 439; ' +
    'it loads by itself in 1 s.' });
SDAForecast.init(ctx);
await SDAForecast.setEnabled(true);
await settle();
var first = SDAForecast.state().status;
route('/api/weather/forecast', BODY);
await new Promise(function (r) { setTimeout(r, 450); });
await settle();
return { first: first, calls: REQUESTS.filter(function (u) {
  return u.indexOf('/api/weather/forecast') === 0; }).length, cells: SDAForecast.state().cells };
"""


def _utf8(obj):
    """Undo a cp1252 reading of Node's UTF-8 output (the harness decodes with the locale)."""
    if isinstance(obj, str):
        return obj.replace("\u00c2\u00b0", DEG)
    if isinstance(obj, list):
        return [_utf8(x) for x in obj]
    if isinstance(obj, dict):
        return {k: _utf8(x) for k, x in obj.items()}
    return obj


@pytest.fixture(scope="module")
def ran(tmp_path_factory):
    return _utf8(run_scenarios(tmp_path_factory.mktemp("forecast"), ["forecast.js"], SCENARIOS,
                               extra_prelude=PRELUDE))


def test_colour_scale_ends(ran):
    r = value(ran, "colours")
    assert r["cold"] == [73, 88, 221] == r["colder"]      # blue end, clamped below -30 C
    assert r["hot"] == [155, 15, 0] == r["hotter"]        # red end, clamped above 45 C
    assert r["zero"] == [104, 253, 108]                   # 0 C sits at the green stop
    assert r["none"] is None
    assert r["dry"] == 0 and r["trace"] == 0              # under 0.1 mm is clear
    assert r["light"] == pytest.approx(0.2 + 0.65 * (0.1 / 20) ** 0.5, abs=1e-3)
    assert r["full"] == 0.85 == r["flood"]
    assert r["light"] < r["mid"] < r["full"]


def test_step_near_now_and_labels(ran):
    r = value(ran, "steps")
    assert r["near"] == 6                                 # 25 Nov 13:00 is nearest 12:00
    assert r["before"] == 0 and r["after"] == 63
    assert r["label"] == "Wed 25 Nov 12:00 UTC"
    assert r["labels"] == ["5" + DEG, "13", "", ""]


def test_view_box_is_cut_to_what_the_camera_height_shows(ran):
    r = value(ran, "limit_box")
    # 2,400 km up: 25.9 degrees of latitude either side, 36.7 of longitude at 45 N.
    assert r["tilted"] == {"south": 19.05, "north": 70.95, "west": -30.69, "east": 42.69}
    assert r["small"] == {"south": 45, "west": 5, "north": 48.5, "east": 11}
    assert r["pacific"]["west"] == 164.19 and r["pacific"]["east"] == -174.19
    # From 20,000 km the cap is 75 degrees, about the limb of the visible hemisphere.
    assert r["space"] == {"south": -75, "west": -75, "north": 75, "east": 75}


def test_loads_the_view_and_recolours_on_step(ran):
    r = value(ran, "load_and_draw")
    assert r["urls"] == ["/api/weather/forecast?south=45&west=5&north=48.5&east=11"]
    assert r["cells"] == 2 and r["ground"] == 1
    assert r["rect"] == {"w": 5.0, "s": 45.0, "e": 5.5, "n": 45.5}
    assert r["idType"] == "forecast-cell" and r["background"] is True
    assert r["pickable"] == "function"
    # The step written only once the primitive is ready, on the next frame.
    assert r["notReady"] == r["before"]
    assert r["after"] == [[73, 88, 221], [155, 15, 0]]
    assert r["rain"][0] == [30, 110, 255] and r["rain"][1] > 0.6 and r["rain"][2] == 0
    assert r["labelsRain"] == ["13", ""]
    assert r["state"]["steps"] == 64 and r["state"]["step"] == 2 and r["state"]["mode"] == "rain"
    assert r["time"] == "Day 1 of 16, Tue 24 Nov 12:00 UTC"
    assert r["slider"] == "63"


def test_click_gives_card_and_chart(ran):
    r = value(ran, "click_card_and_chart")
    assert r["type"] == "Weather forecast"
    assert r["name"] == "-40 " + DEG + "C, 12.5 mm rain at 45.25 N, 5.25 E"
    rows = dict(r["rows"])
    assert rows["TEMPERATURE"] == "-40.0 " + DEG + "C"
    assert rows["RAIN, NEXT 6 H"] == "12.5 mm"
    assert rows["16-DAY RANGE"] == "-40.0 to 8.0 " + DEG + "C"
    assert rows["16-DAY RAIN"] == "12.5 mm"
    assert rows["MODEL ELEVATION"] == "1200 m"
    assert rows["SOURCE"] == "Weather data by Open-Meteo.com (CC BY 4.0)"
    assert rows["TIME"].startswith("Tue 24 Nov 12:00 UTC (day 1 of 16)")
    assert r["chartShown"] == "block" and r["head"].startswith("Point 45.25 N, 5.25 E")
    assert r["bars"] >= 1 and r["lines"] >= 60 and r["selected"] == 0


def test_failures_are_sentences(ran):
    r = value(ran, "errors_are_sentences")
    assert r["limited"].startswith("Open-Meteo's free allowance is used up")
    assert r["offline"] == "The forecast did not load (offline); move the map to try again."
    assert r["refused"] == ("The forecast did not load (Empty bounding box); "
                            "move the map to try again.")
    assert r["cells"] == 0


def test_static_build_asks_nothing(ran):
    r = value(ran, "static_build")
    assert r["status"] == "The forecast needs the live server." == r["text"]
    assert r["requests"] == 0


def test_play_steps_and_off_removes_everything(ran):
    r = value(ran, "off_removes_and_play")
    assert r["on"] == 1 and r["playing"] is True and r["label"] == "Pause"
    assert r["stepped"] == (r["start"] + 1) % 64             # one step per 450 ms
    assert r["off"] == 0 and r["labels"] == 0
    assert r["stillPlaying"] is False and r["status"] == ""


def test_panel(ran):
    r = value(ran, "panel")
    assert r["ok"] is True and r["collapsed"] is True and r["title"] == "16-day forecast"
    assert r["buttons"] == ["SHOW FORECAST", "TEMPERATURE", "RAIN", "Play", "PARTICLES",
                            "MODELS, ENSEMBLE, SKEW-T"]
    assert r["credit"] is True
    assert r["ticks"] == ["-30", "-15", "0", "15", "30", "45 " + DEG + "C"]
    assert r["rainTicks"][-1] == "20+ mm / 6 h"
    assert r["removed"] == 0


def test_variable_legends(ran):
    legends = value(ran, "variable_legends")
    ids = [lg["id"] for lg in legends]
    assert ids[:2] == ["temp", "rain"] and len(ids) == 17
    for lg in legends:
        assert lg["gradient"].startswith("linear-gradient(to right"), lg["id"]
        assert len(lg["ticks"]) >= 3, lg["id"]
        assert lg["label"], lg["id"]
    by = {lg["id"]: lg for lg in legends}
    assert by["rain"]["ticks"][-1] == "20+ mm / 3 h"
    assert by["temp"]["ticks"][-1] == "45 " + DEG + "C"
    for lg in legends[2:]:
        nums = [float(x.split(" ")[0]) for x in lg["ticks"]]
        assert nums == sorted(nums), lg["id"]
        assert lg["ticks"][-1].endswith(" " + lg["units"]), lg["id"]
        assert lg["hi"] is not None, lg["id"]
    assert by["pressure_msl"]["ticks"][-1] == "1050 hPa"
    assert by["wind_speed_250hPa"]["ticks"][-1].endswith(" km/h")
    assert by["visibility"]["ticks"][-1] == "20 km"


def test_isobar_lines_join_and_wind_components(ran):
    r = value(ran, "isobar_lines")
    levels = [ln["level"] for ln in r["lines"]]
    assert levels == [1006, 1010]
    for ln in r["lines"]:
        lons = {round(c[0], 6) for c in ln["coords"]}
        assert len(lons) == 1
        assert ln["coords"][0][1] == pytest.approx(0.5)
        assert ln["coords"][-1][1] == pytest.approx(2.5)
    assert {round(ln["coords"][0][0], 6) for ln in r["lines"]} == {11.0, 12.0}
    assert r["joined"] == [[[0, 0], [1, 0], [2, 0]], [[5, 5], [6, 6]]]
    assert r["uv"] == [10.0, 0.0]
    assert r["none"] is None


def test_variable_step_and_model_reach_the_url_and_isobars_draw(ran):
    r = value(ran, "variable_urls_and_isobars")
    assert any("variable=pressure_msl" in u and "step_hours=3" in u and "model=gfs_seamless" in u
               for u in r["all"])
    assert r["isobars"] == 1 and r["level"] == 1012 and r["cardType"] == "Isobar"
    assert r["legend"].startswith("Pressure at sea level")
    assert "NOAA GFS" in r["status"] and "3-hour steps" in r["status"]
    assert r["afterIsobars"] == 0 and r["polyLeft"] == 0
    assert "variable=" not in r["lastUrl"]


def test_forecast_wind_feeds_the_particles(ran):
    r = value(ran, "flow_hand_off")
    assert r["before"] == 0 and r["shown"] == ""
    assert (r["cols"], r["rows"], r["west"]) == (2, 1, 5)
    assert r["u"] == [10.0, -0.0] or r["u"] == [10.0, 0.0]
    assert r["v"] == [0.0, 20.0] or r["v"] == [-0.0, 20.0]
    assert r["label"].startswith("Wind at 500 hPa")
    assert r["windOn"] is True and r["cleared"] is None


def test_minute_limit_retries_by_itself(ran):
    r = value(ran, "minute_retry")
    assert r["first"].startswith("Open-Meteo allows 600 calls a minute")
    assert r["calls"] == 2 and r["cells"] == 2


def test_page_registers_the_module():
    page = PAGE.read_text(encoding="utf-8")
    assert "{ global: 'SDAForecast', mount: 'ext-forecast' }" in page
    assert '<div id="ext-forecast"></div>' in page
    assert '<script src="static/js/forecast.js"></script>' in page


def test_module_text_is_ascii_and_never_sets_html():
    text = MODULE.read_text(encoding="utf-8")
    assert "innerHTML" not in text
    assert "insertAdjacentHTML" not in text and "outerHTML" not in text
    assert all(ord(ch) < 127 for ch in text), "forecast.js must stay ASCII"
