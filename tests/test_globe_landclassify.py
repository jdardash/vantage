"""Tests for the globe's land classifier panel (static/js/landclassify.js).

The JavaScript runs under Node's `vm` with the DOM stub and vector fake Cesium from
tests/globe_vm.py; nothing touches the network. /api/classify answers from the fake
fetch table, clicks go through a fake ScreenSpaceEventHandler, and the globe point
under a click is its position read as (longitude, latitude).
"""

from __future__ import annotations

import base64
from pathlib import Path

import pytest

from tests.globe_vm import NODE, run_scenarios, value

ROOT = Path(__file__).resolve().parent.parent
PAGE = ROOT / "src" / "sda" / "templates" / "worldview.html"

pytestmark = pytest.mark.skipif(NODE is None, reason="node is not installed")

RULE = "Classify needs at least 2 classes with at least 3 points each."
LABELS = base64.b64encode(bytes([0, 0, 1, 1, 0, 0, 1, 255])).decode("ascii")

PRELUDE = r"""
Cesium.HeightReference = { NONE: 0, CLAMP_TO_GROUND: 1 };
Cesium.Rectangle = { fromDegrees: function (w, s, e, n) { return { w: w, s: s, e: e, n: n }; } };
Cesium.ImageMaterialProperty = function (o) {
  this.image = o.image; this.transparent = o.transparent; };
Cesium.PolylineDashMaterialProperty = function (o) { this.dash = o; };
Cesium.Cartesian3.fromDegreesArray = function (flat) {
  var out = [];
  for (var i = 0; i + 1 < flat.length; i += 2) {
    out.push(Cesium.Cartesian3.fromDegrees(flat[i], flat[i + 1], 0));
  }
  return out;
};
Cesium.ScreenSpaceEventType = { LEFT_CLICK: 'lc', LEFT_DOUBLE_CLICK: 'ldc', RIGHT_CLICK: 'rc',
  MOUSE_MOVE: 'mm' };
var HANDLERS = [];
Cesium.ScreenSpaceEventHandler = function () { this.actions = {}; HANDLERS.push(this); };
Cesium.ScreenSpaceEventHandler.prototype.setInputAction = function (fn, t) {
  this.actions[t] = fn; };
Cesium.ScreenSpaceEventHandler.prototype.destroy = function () { this.destroyed = true; };
var PAINTED = [];
El.prototype.getContext = function () {
  var cv = this;
  return {
    createImageData: function (w, h) {
      return { width: w, height: h, data: new Uint8ClampedArray(w * h * 4) }; },
    putImageData: function (img) { cv.img = img; PAINTED.push(img); }
  };
};
var v = makeViewer();
// The screen centre picks the ground at 12.005 N 8.805 E (a click at x, y is lon x, lat y).
v.canvas.clientWidth = 2 * 8.805; v.canvas.clientHeight = 2 * 12.005;
v.camera.pickEllipsoid = function (pos) { return Cesium.Cartesian3.fromDegrees(pos.x, pos.y, 0); };
v.camera.computeViewRectangle = function () {
  var r = Math.PI / 180;
  return { south: 11.9 * r, west: 8.7 * r, north: 12.1 * r, east: 8.9 * r };
};
var mount = new El('div');
document.body.appendChild(mount);
var CARDS = [];
var ctx = { viewer: v, mount: mount, api: '', isStatic: false,
  showInfoCard: function (c) { CARDS.push(c); }, addIntelItem: function () {} };
var BODIES = [];
var plainFetch = window.fetch;
window.fetch = function (url, opts) {
  if (opts && opts.body) BODIES.push(JSON.parse(opts.body));
  return plainFetch(url, opts);
};
var ANSWER = { south: 12.0, west: 8.8, north: 12.01, east: 8.81, rows: 2, cols: 4,
  resolution_m: 10, year: 2024, nodata_label: 255, nodata_percent: 12.5,
  labels_b64: '__LABELS__',
  classes: [
    { index: 0, name: 'Water', color: '#1e6eff', points: 3, pixels: 4, percent: 57.1,
      area_km2: 0.0004 },
    { index: 1, name: 'Vegetation', color: '#2e9d3a', points: 3, pixels: 3, percent: 42.9,
      area_km2: 0.0003 }
  ],
  scene: { id: 'S2B_32PMU_20240213_0_L2A', date: '2024-02-13', cloud_cover: 0.0, coverage: 1.0 },
  engine: 'built-in random forest, 40 trees (NumPy)', notes: [],
  credit: 'Contains modified Copernicus Sentinel data 2024 (ESA), Sentinel-2 L2A via ' +
    'Element 84 Earth Search on AWS.' };
route('/api/classify', ANSWER);
route('/api/classify/options', { years: [2026, 2025, 2024], default_year: 2025,
  rule: '__RULE__' });
function h() { return HANDLERS[HANDLERS.length - 1]; }
function click(lon, lat) { h().actions.lc({ position: { x: lon, y: lat } }); }
function typed(t) { return v.entities.values.filter(function (e) {
  return e.properties && e.properties.type === t; }); }
function classifyCalls() {
  return REQUESTS.filter(function (u) { return u === '/api/classify'; }); }
function S() { return SDALandClassify; }
""".replace("__LABELS__", LABELS).replace("__RULE__", RULE)

SCENARIOS: dict[str, str] = {}


def scenario(name: str, body: str) -> None:
    assert name not in SCENARIOS
    SCENARIOS[name] = body


@pytest.fixture(scope="module")
def ran(tmp_path_factory) -> dict:
    return run_scenarios(tmp_path_factory.mktemp("landclassify"), ["landclassify.js"], SCENARIOS,
                         extra_prelude=PRELUDE)


scenario("helpers", r"""
var L = SDALandClassify;
var res = { south: 12.0, west: 8.8, north: 12.01, east: 8.81, rows: 2, cols: 4,
  labels: L.decodeLabels('__LABELS__') };
return {
  rule: [L.ruleSentence([5]), L.ruleSentence([3, 2]), L.ruleSentence([]), L.ruleSentence([3, 3]),
    L.ruleSentence([4, 3, 9])],
  big: L.classifyBox({ south: 10, west: 7, north: 14, east: 11 }, { lat: 12, lon: 9 }),
  small: L.classifyBox({ south: 12, west: 8.8, north: 12.02, east: 8.83 },
    { lat: 12.01, lon: 8.815 }),
  east180: L.classifyBox(null, { lat: -17, lon: 179.98 }),
  west180: L.classifyBox(null, { lat: -17, lon: -179.98 }),
  labels: Array.prototype.slice.call(res.labels),
  at: [L.classAt(res, 12.0075, 8.8012), L.classAt(res, 12.0075, 8.8062),
    L.classAt(res, 12.0025, 8.8099), L.classAt(res, 13, 9)]
};
""".replace("__LABELS__", LABELS))


def test_helpers(ran):
    out = value(ran, "helpers")
    assert out["rule"] == [RULE, RULE, RULE, None, None]
    big = out["big"]
    assert big["cropped"] is True
    assert big["north"] - big["south"] == pytest.approx(0.1)
    assert big["east"] - big["west"] == pytest.approx(0.1)
    assert (big["south"] + big["north"]) / 2 == pytest.approx(12)
    small = out["small"]
    assert small["cropped"] is False
    assert [small[k] for k in ("south", "west", "north", "east")] == [12, 8.8, 12.02, 8.83]
    assert out["east180"]["east"] == 180 and out["east180"]["west"] == pytest.approx(179.9)
    assert out["west180"]["west"] == -180 and out["west180"]["east"] == pytest.approx(-179.9)
    assert out["labels"] == [0, 0, 1, 1, 0, 0, 1, 255]
    # Row 0 is the north edge: the north-west cell is class 0, north-east class 1,
    # the south-east cell has no data, and outside the box there is no answer.
    assert out["at"] == [0, 1, -1, None]


scenario("drop_points_and_rule", r"""
S().init(ctx);
S().setEnabled(true);
await settle();
S().setDropping(0);
var activeWhileDropping = S().isActive();
click(8.802, 12.004); click(8.801, 12.006); click(8.803, 12.008);
S().setDropping(1);
click(8.808, 12.004); click(8.807, 12.006);
fireDoc('keydown', { key: 'Escape' });
var activeAfterEscape = S().isActive();
await S().classify();
await settle();
var pts = typed('classify training point');
var box = typed('classify area')[0];
return {
  activeWhileDropping: activeWhileDropping, activeAfterEscape: activeAfterEscape,
  points: pts.length, names: pts.map(function (e) { return e.name; }),
  rows: pts[0].properties.detail_rows, status: S().state().status,
  calls: classifyCalls().length,
  box: box ? { name: box.name, rows: box.properties.detail_rows } : null,
  year: S().state().year, classes: S().state().classes
};
""")


def test_dropping_points_and_the_rule(ran):
    out = value(ran, "drop_points_and_rule")
    assert out["activeWhileDropping"] is True and out["activeAfterEscape"] is False
    assert out["points"] == 5
    assert out["names"][:3] == ["Training point: Water"] * 3
    assert out["names"][3:] == ["Training point: Vegetation"] * 2
    assert ["CLASS", "Water"] in out["rows"]
    assert out["status"] == RULE
    assert out["calls"] == 0  # refused before asking the server
    assert out["box"]["name"] == "Classify area"
    assert any(r[0] == "MEANING" for r in out["box"]["rows"])
    assert out["year"] == 2025  # the options' default year
    assert out["classes"] == ["Water", "Vegetation", "Built-up", "Bare ground"]


scenario("classify_draws_map", r"""
S().init(ctx);
S().setEnabled(true);
await settle();
S().setDropping(0);
click(8.802, 12.004); click(8.801, 12.006); click(8.803, 12.008);
S().setDropping(2);
click(8.808, 12.004); click(8.807, 12.006); click(8.809, 12.002);
S().setDropping(-1);
await S().classify();
await settle();
var map = v.entities.values.filter(function (e) { return e.rectangle; })[0];
map.sdaPick({ x: 8.8062, y: 12.0075 });
map.sdaPick({ x: 8.8099, y: 12.0025 });
var legend = byClass(mount, 'lcl-legend')[0].textContent;
var sceneLine = byClass(mount, 'lcl-scene')[0].textContent;
var img = PAINTED[PAINTED.length - 1];
return {
  calls: classifyCalls().length, body: BODIES[BODIES.length - 1],
  map: { name: map.name, background: map.sdaBackground === true,
    rect: map.rectangle.coordinates, transparent: map.rectangle.material.transparent,
    w: map.rectangle.material.image.width, h: map.rectangle.material.image.height },
  px: [Array.prototype.slice.call(img.data, 0, 4), Array.prototype.slice.call(img.data, 8, 12),
    Array.prototype.slice.call(img.data, 28, 32)],
  cards: CARDS, legend: legend, sceneLine: sceneLine, status: S().state().status
};
""")


def test_classify_sends_used_classes_and_draws_a_clickable_map(ran):
    out = value(ran, "classify_draws_map")
    assert out["calls"] == 1
    body = out["body"]
    assert [c["name"] for c in body["classes"]] == ["Water", "Built-up"]  # empty classes left out
    assert [len(c["points"]) for c in body["classes"]] == [3, 3]
    assert body["classes"][0]["points"][0] == pytest.approx([12.004, 8.802])
    assert body["year"] == 2025
    assert body["north"] - body["south"] == pytest.approx(0.1)
    assert (body["west"] + body["east"]) / 2 == pytest.approx(8.805)
    m = out["map"]
    assert m["background"] is True and m["transparent"] is True
    assert m["rect"] == {"w": 8.8, "s": 12.0, "e": 8.81, "n": 12.01}
    assert (m["w"], m["h"]) == (4, 2)
    assert out["px"][0][:3] == [0x1E, 0x6E, 0xFF] and out["px"][0][3] > 0
    assert out["px"][1][:3] == [0x2E, 0x9D, 0x3A]
    assert out["px"][2][3] == 0  # no data is see-through
    veg, nodata = out["cards"]
    assert veg["name"] == "Vegetation" and veg["type"] == "land class (your classifier)"
    rows = dict(veg["rows"])
    assert rows["SCENE"] == "S2B_32PMU_20240213_0_L2A" and rows["DATE"] == "2024-02-13"
    assert "Copernicus Sentinel data" in rows["SOURCE"]
    assert "6 points in 2 classes" in rows["MODEL"]
    assert nodata["name"] == "No data"
    assert "Water" in out["legend"] and "57.1%" in out["legend"] and "No data" in out["legend"]
    assert "S2B_32PMU_20240213_0_L2A" in out["sceneLine"]
    assert out["status"].startswith("Classified")


scenario("failures", r"""
var said = [];
S().init(ctx);
S().setEnabled(true);
await settle();
S().setDropping(0);
click(8.802, 12.004); click(8.801, 12.006); click(8.803, 12.008);
S().setDropping(1);
click(8.808, 12.004); click(8.807, 12.006); click(8.809, 12.002);
S().setDropping(-1);
route('/api/classify', { detail: 'Zoom in: Classify works on a view at most 0.1 by 0.1 ' +
  'degrees (about 11 km).' }, 400);
await S().classify(); await settle(); said.push(S().state().status);
route('/api/classify', { error: 'Earth Search (Element 84) did not answer.' });
await S().classify(); await settle(); said.push(S().state().status);
route('/api/classify', { classes: [] });
await S().classify(); await settle(); said.push(S().state().status);
window.fetch = function () { return Promise.reject(new Error('offline')); };
await S().classify(); await settle(); said.push(S().state().status);
return { said: said, maps: v.entities.values.filter(function (e) { return e.rectangle; }).length };
""")


def test_failures_are_sentences(ran):
    out = value(ran, "failures")
    assert out["said"][0].startswith("Zoom in: Classify works")
    assert out["said"][1] == "Earth Search (Element 84) did not answer."
    assert out["said"][2] == "The server's answer had no class map; try again."
    assert out["said"][3].startswith("Classify did not reach the server (offline)")
    assert out["maps"] == 0


scenario("static", r"""
ctx.isStatic = true;
S().init(ctx);
S().setEnabled(true);
await S().classify();
await settle();
return { status: S().state().status, requests: REQUESTS.length };
""")


def test_static_build_says_so(ran):
    out = value(ran, "static")
    assert out["status"].startswith("Classify needs the Vantage server")
    assert out["requests"] == 0


def test_page_registers_the_module():
    page = PAGE.read_text(encoding="utf-8")
    assert '<script src="static/js/landclassify.js"></script>' in page
    assert "{ global: 'SDALandClassify', mount: 'ext-landclassify' }," in page
    assert '<div id="ext-landclassify"></div>' in page
    # While points are dropped, the page's own click handler leaves clicks alone.
    assert "if (window.SDALandClassify && SDALandClassify.isActive()) return;" in page


def test_module_never_uses_inner_html():
    src = (ROOT / "src" / "sda" / "templates" / "static" / "js" / "landclassify.js").read_text(
        encoding="utf-8"
    )
    assert "innerHTML" not in src
    assert chr(0x2014) not in src
