# ruff: noqa: E501  (embedded JavaScript)
"""The ground and the picture beyond 85.05 degrees (static/js/polarcaps.js).

Esri's elevation and the tiled basemaps are Web Mercator and stop there, so the globe had
a round hole at each pole (seen 2026-11-29).
"""

from __future__ import annotations

import pytest

from tests.globe_vm import JS_DIR, NODE, run_scenarios, value

PAGE = JS_DIR.parent.parent / "worldview.html"
needs_node = pytest.mark.skipif(NODE is None, reason="node is not installed")

PRELUDE = r"""
var PI = Math.PI, MAX = 85.0511287798066 * PI / 180;
Cesium.Rectangle = function (w, s, e, n) { this.west = w; this.south = s; this.east = e; this.north = n; };
Cesium.WebMercatorProjection = { MaximumLatitude: MAX };
function grid(south, north) {
  return function (x, y, level) {
    var n = Math.pow(2, level), w = 2 * PI / n, h = (north - south) / n;
    return new Cesium.Rectangle(-PI + x * w, north - (y + 1) * h, -PI + (x + 1) * w, north - y * h);
  };
}
function Scheme(s, n) {
  this.ellipsoid = 'E'; this.projection = 'P'; this.tileXYToRectangle = grid(s, n);
  this.tileXYToNativeRectangle = this.tileXYToRectangle;
  this.positionToTileXY = function (p, level) {
    var k = Math.pow(2, level);
    return { x: Math.floor((p.longitude + PI) / (2 * PI) * k), y: Math.floor((n - p.latitude) / (n - s) * k) };
  };
}
Scheme.prototype.getNumberOfXTilesAtLevel = function (l) { return Math.pow(2, l); };
Scheme.prototype.getNumberOfYTilesAtLevel = function (l) { return Math.pow(2, l); };
Cesium.WebMercatorTilingScheme = Scheme;
Cesium.GeographicTilingScheme = function (o) {
  Scheme.call(this, o.rectangle.south, o.rectangle.north);
};
Cesium.GeographicTilingScheme.prototype = Object.create(Scheme.prototype);
var MADE = [];
Cesium.HeightmapTerrainData = function (o) { this.o = o; };
Cesium.HeightmapTerrainData.prototype = {
  createMesh: function (o) { MADE.push(o); return Promise.resolve(this); },
  isChildAvailable: function () { return true; }, wasCreatedByUpsampling: function () { return false; },
  interpolateHeight: function () { return 0; }, upsample: function () { return undefined; }
};
var ASKED = [];
function base() {
  return { tilingScheme: new Scheme(-MAX, MAX), errorEvent: {}, credit: 'Esri',
    requestTileGeometry: function (x, y, level) {
      ASKED.push([x, y, level]);
      return Promise.resolve({ createMesh: function (o) { MADE.push(o); return Promise.resolve(); },
        interpolateHeight: function () { return y ? 2700 : 5; }, isChildAvailable: function () { return true; },
        wasCreatedByUpsampling: function () { return false; }, upsample: function () {} });
    },
    getLevelMaximumGeometricError: function (l) { return 100 / Math.pow(2, l); },
    getTileDataAvailable: function (x, y, l) { return [x, y, l].join(); },
    loadTileDataAvailability: function () {} ,
    availability: { computeMaximumLevelAtPosition: function () { return 13; } } };
}
"""

SCENARIOS = {
    "rows": r"""
  var p = window.SDAPolarCaps.wrap(Cesium, base()), t = p.tilingScheme;
  function deg(r) { return [r.south, r.north].map(function (v) { return Math.round(v * 1800 / PI) / 10; }); }
  return { top: deg(t.tileXYToRectangle(0, 0, 0)), mid: deg(t.tileXYToRectangle(0, 1, 0)),
    low: deg(t.tileXYToRectangle(0, 2, 0)), rows: [0, 1, 5].map(function (l) { return t.getNumberOfYTilesAtLevel(l); }),
    whole: deg(t.rectangle),
    joined: t.tileXYToRectangle(3, 7, 3).south === t.tileXYToRectangle(3, 8, 3).north &&
      Math.abs(t.tileXYToRectangle(3, 15, 3).south - t.tileXYToRectangle(3, 16, 3).north) < 1e-12,
    at: [89, 0.1, -89].map(function (lat) {
      return t.positionToTileXY({ longitude: 0.1, latitude: lat * PI / 180 }, 3).y; }) };
""",
    "tiles": r"""
  var p = window.SDAPolarCaps.wrap(Cesium, base());
  var mid = await p.requestTileGeometry(2, 4 + 1, 2);
  await mid.createMesh({ tilingScheme: p.tilingScheme, x: 2, y: 5, level: 2 });
  var mine = MADE.pop(), asked = ASKED.slice();
  var cap = await p.requestTileGeometry(0, 8, 2);          // first row of the south cap
  await cap.createMesh({ tilingScheme: p.tilingScheme, x: 0, y: 8, level: 2 });
  var capMesh = MADE.pop();
  var pole = await p.requestTileGeometry(0, 11, 2);
  await pole.createMesh({ tilingScheme: p.tilingScheme, x: 0, y: 11, level: 2 });
  return { asked: asked, y: mine.y, merc: mine.tilingScheme === p.sdaBase.tilingScheme, capY: capMesh.y,
    geo: capMesh.tilingScheme instanceof Cesium.GeographicTilingScheme,
    avail: [p.getTileDataAvailable(0, 0, 3), p.getTileDataAvailable(5, 9, 3), p.getTileDataAvailable(0, 0, 12)],
    level: [p.availability.computeMaximumLevelAtPosition({ latitude: 1.55 }),
      p.availability.computeMaximumLevelAtPosition({ latitude: 0.5 })] };
""",
    "heights": r"""
  var h = window.SDAPolarCaps.capHeight;
  var made = [];
  Cesium.HeightmapTerrainData = function (o) { made.push(o); };
  var p = window.SDAPolarCaps.wrap(Cesium, base());
  await p.requestTileGeometry(0, 2, 0);
  var b = made[0].buffer;
  return { edge: h([1, 3], 10, -PI, 0), between: h([1, 3], 10, -PI / 2, 0), pole: h([1, 3], 10, 0, 1),
    first: b[0], last: b[b.length - 1], n: b.length };
""",
    "left_alone": r"""
  var other = { tilingScheme: { } };
  return [window.SDAPolarCaps.wrap(Cesium, other) === other, window.SDAPolarCaps.wrap(Cesium, null) === null];
""",
}


@pytest.fixture(scope="module")
def ran(tmp_path_factory: pytest.TempPathFactory) -> dict:
    if NODE is None:
        pytest.skip("node is not installed")
    return run_scenarios(tmp_path_factory.mktemp("polar"), ["polarcaps.js"], SCENARIOS, PRELUDE)


@needs_node
def test_the_rows_reach_both_poles_and_meet(ran: dict) -> None:
    r = value(ran, "rows")
    assert r["top"] == [85.1, 90] and r["mid"] == [-85.1, 85.1] and r["low"] == [-90, -85.1]
    assert r["whole"] == [-90, 90] and r["rows"] == [3, 6, 96] and r["joined"] is True
    assert [y // 8 for y in r["at"]] == [0, 1, 2]


@needs_node
def test_base_tiles_keep_their_own_numbers_and_the_caps_are_built(ran: dict) -> None:
    r = value(ran, "tiles")
    assert r["asked"] == [[2, 1, 2]] and r["y"] == 1 and r["merc"] is True
    assert r["capY"] == 0 and r["geo"] is True
    assert r["avail"] == [True, "5,1,3", False] and r["level"] == [8, 13]


@needs_node
def test_the_ground_runs_from_the_edge_to_the_height_of_the_pole(ran: dict) -> None:
    r = value(ran, "heights")
    assert r["edge"] == 1 and r["between"] == 2 and r["pole"] == 10
    assert r["first"] == 2700 and r["last"] == 2835 and r["n"] == 33 * 33


@needs_node
def test_a_provider_that_already_has_its_poles_is_left_alone(ran: dict) -> None:
    assert value(ran, "left_alone") == [True, True]


def test_the_page_uses_it_for_terrain_and_for_every_basemap() -> None:
    page = PAGE.read_text(encoding="utf-8")
    assert "SDAPolarCaps.images(Cesium, entry.poles)" in page
    maps = page[page.index("var BASEMAPS = {") : page.index("var DEFAULT_BASEMAP")]
    assert maps.count("imagery: true,") == 5 and maps.count("poles: ['#") == 3
    tools = (JS_DIR / "maptools.js").read_text(encoding="utf-8")
    assert "SDAPolarCaps.wrap(C, provider)" in tools
    for name in ("north", "south"):
        data = (JS_DIR.parent / "data" / "polar" / f"{name}.jpg").read_bytes()
        assert data[:3] == b"\xff\xd8\xff" and len(data) < 200_000
