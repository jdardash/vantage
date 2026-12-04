# ruff: noqa: E501  (embedded JavaScript)
"""Standing place names (static/js/placelabels.js) under Node, with tiles encoded here."""

from __future__ import annotations

import json
import shutil
import struct
import subprocess

import pytest

from tests.globe_vm import JS_DIR


def varint(n: int) -> bytes:
    out = b""
    while True:
        n, low = n >> 7, n & 127
        out += bytes([low | (128 if n else 0)])
        if not n:
            return out


def field(num: int, payload: bytes | int) -> bytes:
    if isinstance(payload, int):
        return varint(num << 3) + varint(payload)
    return varint(num << 3 | 2) + varint(len(payload)) + payload


def zigzag(n: int) -> int:
    return n << 1 if n >= 0 else (-n << 1) - 1


def tile_layer(name: str, rows: list[tuple[dict, int, int]], kind: int = 1) -> bytes:
    """One Mapbox Vector Tile layer of points: (properties, x, y) per feature."""
    keys: list[str] = []
    values: list = []
    feats = b""
    for props, x, y in rows:
        tags = b""
        for k, v in props.items():
            if k not in keys:
                keys.append(k)
            values.append(v)
            tags += varint(keys.index(k)) + varint(len(values) - 1)
        geom = varint(9) + varint(zigzag(x)) + varint(zigzag(y))
        feats += field(2, field(1, 7) + field(2, tags) + field(3, kind) + field(4, geom))
    body = field(15, 2) + field(1, name.encode()) + feats
    body += b"".join(field(3, k.encode()) for k in keys)
    for v in values:
        if isinstance(v, str):
            val = field(1, v.encode())
        elif isinstance(v, float):
            val = varint(3 << 3 | 1) + struct.pack("<d", v)  # skipped: not a string or int
        else:
            val = field(5, v)
        body += field(4, val)
    return field(3, body + field(5, 4096))


TILE = (
    tile_layer("transportation", [({"class": "city", "name": "A road"}, 5, 5)])
    + tile_layer("place", [
        ({"class": "town", "name": "Zermatt", "rank": 5}, 2048, 2048),
        ({"class": "city", "name": "München", "name:en": "Munich", "rank": 2}, 10, 4095),
        ({"class": "village", "name": "Next tile"}, 4100, 8),
        ({"class": "country", "name": "Too big"}, 100, 100),
        ({"class": "village"}, 100, 100),
    ])
    + tile_layer("mountain_peak", [({"class": "peak", "name": "Horn", "ele": 4478.0}, 1, 1)])
    + tile_layer("water_name", [({"class": "lake", "name": "A line"}, 1, 1)], kind=2)
)

CITY = (
    tile_layer("poi", [({"class": "museum", "name": "Big museum", "rank": 2}, 100, 100),
                       ({"class": "museum", "name": "Crowded out", "rank": 90}, 110, 100),
                       ({"class": "bench", "name": "Not a landmark", "rank": 1}, 120, 100)])
    + tile_layer("park", [({"class": "public_park", "name": "The park", "rank": 1}, 900, 900)])
    + tile_layer("transportation_name", [({"class": "primary", "name": "Broadway"}, 500, 500)], 2)
    + tile_layer("transportation_name", [({"class": "path", "name": "A path"}, 500, 600)], 2)
    + tile_layer("aerodrome_label", [({"class": "international", "name": "Airport"}, 9, 9)])
)

#: A city's worth of names in one tile, 600 of them 12 pixels apart: most cannot be drawn.
CROWD = tile_layer("place", [({"class": "village", "name": f"N{i:03d}", "rank": 10}, 60 + (i % 30) * 136, 60 + (i // 30) * 200)
                             for i in range(600)])

RUN = r"""
var fs = require('fs'); var vm = require('vm');
var window = this; global.window = global;
var src = fs.readFileSync(process.argv[2], 'utf8');
var bytes = new Uint8Array(Buffer.from(process.argv[3], 'base64'));
function V(x, y, z) { this.x = x; this.y = y; this.z = z; }
function Ev() { this.f = []; }
Ev.prototype.addEventListener = function (fn) { var f = this.f; f.push(fn);
  return function () { f.splice(f.indexOf(fn), 1); }; };
function Labels() { this.items = []; }
Labels.prototype = { add: function (o) { this.items.push(o); return o; },
  get: function (i) { return this.items[i]; }, removeAll: function () { this.items = []; },
  remove: function (o) { var i = this.items.indexOf(o); if (i >= 0) this.items.splice(i, 1); return i >= 0; },
  get length() { return this.items.length; } };
var GROUND_HIT = null;
var D = Math.PI / 180;
global.Cesium = {
  SceneMode: { SCENE3D: 3 }, LabelCollection: Labels, LabelStyle: {}, HorizontalOrigin: {},
  VerticalOrigin: {}, Color: { fromCssColorString: function (c) { return c; } },
  Cartesian2: function (x, y) { this.x = x; this.y = y; },
  Ray: function (o, d) { this.origin = o; this.direction = d; },
  Cartographic: { fromDegrees: function (a, b) { return { longitude: a * D, latitude: b * D }; },
    fromCartesian: function (p) { return { longitude: p.x * D, latitude: p.y * D }; } },
  Cartesian3: Object.assign(V, { fromDegrees: function (a, b, h) { return new V(a, b, h); },
    subtract: function (a, b, r) { r.x = a.x - b.x; r.y = a.y - b.y; r.z = a.z - b.z; return r; },
    magnitude: function (a) { return Math.hypot(a.x, a.y, a.z); },
    normalize: function (a, r) { return r; },
    distance: function (a, b) { return Math.hypot(a.x - b.x, a.y - b.y, a.z - b.z); } }),
  SceneTransforms: { worldToWindowCoordinates: function (s, p) {
    return { x: 700 + (p.x - 7.75) * 2000, y: 400 + (p.y - 46) * 2000 }; } }
};
var asked = []; var down = false; var rasterHidden = []; var credit = [];
global.fetch = function (url) {
  asked.push(url);
  if (down) return Promise.reject(new Error('offline'));
  if (/planet$/.test(url)) return Promise.resolve({ ok: true, json: function () {
    return Promise.resolve({ tiles: ['https://tiles.test/{z}/{x}/{y}.pbf'] }); } });
  if (!TILES[url]) return Promise.resolve({ ok: false, status: 404 });
  return Promise.resolve({ ok: true, arrayBuffer: function () {
    return Promise.resolve(bytes.buffer); } });
};
var TILES = {};
global.SDARefLayers = { labelsWanted: function () { return wanted; },
  hidePlaces: function (on) { rasterHidden.push(on); } };
global.SDACredits = { set: function (k, kind, t) { credit.push(t); } };
var wanted = true;
new vm.Script(src).runInThisContext();
var P = global.SDAPlaceLabels; var out = {};
out.decoded = P.decode(bytes, 12, 2136, 1456);
try { P.decode(bytes.subarray(0, 60), 12, 1, 1); out.cut = 'no error'; }
catch (e) { out.cut = e.message; }
out.zooms = [P.zoomFor(100), P.zoomFor(5000), P.zoomFor(90000), P.zoomFor(1e9), P.zoomFor(60000, -88), P.zoomFor(60000, -25)];
out.around = P.tilesAround(179.9, 0, 6).map(function (t) { return t.x; }).slice(0, 3);
out.poles = P.tilesAround(0, 89, 6).length;
out.wants = [P.wantsLabels(5000, -30, 'on'), P.wantsLabels(8e4, -80, 'on'), P.wantsLabels(5000, -80, 'on'),
  P.wantsLabels(2e5, -30, 'on'), P.wantsLabels(5000, -30, 'clean')];
out.priority = ['museum', 'railway'].map(function (c) { return P.STYLES[P.styleOf('poi', c, 1, 14)][0]; });
out.turned = [P.wantsLabels(2e5, -89, 'on', 180), P.wantsLabels(2e5, -89, 'on', 350),
  P.wantsLabels(9e5, -89, 'on', 180), P.wantsLabels(2e5, -89, 'clean', 180)];
out.city = P.decode(new Uint8Array(Buffer.from(process.argv[4], 'base64')), 14, 4823, 6160);
out.far = P.decode(new Uint8Array(Buffer.from(process.argv[4], 'base64')), 11, 4823, 6160).length;
out.kept = P.declutter([{ order: 2, box: [0, 0, 10, 10] }, { order: 1, box: [5, 5, 15, 15] },
  { order: 3, box: [20, 0, 30, 10] }, { order: 4, box: [40, 0, 50, 10] }], 2)
  .map(function (r) { return r.order; });
var t = P.tilesAround(7.75, 46, 11)[4];
TILES['https://tiles.test/11/' + t.x + '/' + t.y + '.pbf'] = true;
var labels = [];
var viewer = { camera: { moveEnd: new Ev(), pitch: -0.5, positionWC: new V(7.75, 46, 6000),
    positionCartographic: { longitude: 7.75 * D, latitude: 46 * D, height: 5700 },
    getPickRay: function () { return {}; } },
  scene: { mode: 3, canvas: { clientWidth: 1440, clientHeight: 900 },
    primitives: { add: function (c) { labels.push(c); return c; }, remove: function () {} },
    globe: { show: true, tileLoadProgressEvent: new Ev(), getHeight: function () { return 700; },
      pick: function (ray) { return ray.origin ? GROUND_HIT : new V(7.75, 46, 700); } } } };
(async function () {
  out.init = P.init({ viewer: viewer });
  var going = P.refresh();
  out.rasterWhileLoading = rasterHidden.slice(-1)[0];
  out.shown = await going;
  out.texts = labels[0].items.map(function (l) { return l.text; });
  out.order = out.texts[0];
  out.snap = labels[0].items.every(function (l) { return l.sdaSnap; });
  out.hiddenRaster = rasterHidden.slice(-1)[0]; out.credit = credit.slice(-1)[0];
  var n = asked.length;
  await P.refresh();
  out.again = asked.length - n;
  GROUND_HIT = new V(7.75, 46, 5900);        // a ridge right in front of the camera
  out.behind = await P.refresh();
  GROUND_HIT = null;
  viewer.camera.pitch = -1.5; viewer.camera.positionCartographic.height = 8e4;
  out.above = await P.refresh();
  out.shownRaster = rasterHidden.slice(-1)[0]; out.noCredit = credit.slice(-1)[0];
  viewer.camera.pitch = -0.5; wanted = false;
  out.clean = await P.refresh();
  wanted = true; down = true; P.init({ viewer: viewer });
  out.offline = await P.refresh(); out.offlineRaster = rasterHidden.slice(-1)[0];
  out.listeners = viewer.camera.moveEnd.f.length;
  out.bad = P.init(null);
  // A crowded tile, and Cesium's own height (about 10 ms a question on real terrain).
  down = false; bytes = new Uint8Array(fs.readFileSync(process.argv[5]));   // too long for a command line
  viewer.camera.pitch = -0.5; viewer.camera.positionCartographic.height = 5700;
  var heights = 0; var rays = 0;
  viewer.scene.globe.getHeight = function () { heights++; return 700; };
  viewer.scene.globe.pick = function (ray) { rays++; return ray.origin ? null : new V(7.75, 46, 700); };
  P.init({ viewer: viewer });
  out.crowd = [await P.refresh(), heights];
  // The same with the tiles' grids to read (static/js/ground.js).
  var grid = [0, 0, 0];
  global.SDAGround = { usable: function () { return true; }, height: function () { grid[0]++; return 700; },
    blocked: function () { grid[1]++; return false; }, pick: function () { grid[2]++; return new V(7.75, 46, 700); } };
  heights = 0; rays = 0;
  P.init({ viewer: viewer });
  out.grid = [await P.refresh(), heights, rays, grid[0], grid[1] > 0, grid[2]];
  // A slow machine: every look at the clock is 5 ms later, so the work is cut into pieces.
  var ticks = 0; var waits = 0; var realTimeout = global.setTimeout; var overtake = null;
  Object.defineProperty(global, 'performance', { configurable: true, writable: true,
    value: { now: function () { ticks += 5; return ticks; } } });
  global.setTimeout = function (fn, ms) {
    if (ms === 0) { waits++; if (overtake) { var go = overtake; overtake = null; go(); } }
    return realTimeout(fn, ms);
  };
  P.init({ viewer: viewer });
  out.sliced = [await P.refresh(), waits > 10];
  // The camera moves on while the names are being chosen: the old choice is dropped.
  P.init({ viewer: viewer });
  var second = null; var drawn = 0;
  var realRemove = Labels.prototype.removeAll;
  Labels.prototype.removeAll = function () { drawn++; realRemove.call(this); };
  overtake = function () { second = P.refresh(); };
  var first = await P.refresh();
  out.overtaken = [first, await second, drawn];
  global.setTimeout = realTimeout;
  Labels.prototype.removeAll = realRemove;
  // With frames to count, the letters are drawn ahead: three a frame, hidden, one label at a time.
  viewer.scene.postRender = new Ev();
  labels.length = 0;
  P.init({ viewer: viewer });
  var frame = function () { viewer.scene.postRender.f.slice().forEach(function (fn) { fn(); }); };
  var primed = []; var most = 0; var hidden = true; var fonts = {};
  frame();
  var early = await P.refresh();                 // the names are drawn in the middle of it
  var realOnes = labels[0].items.length;
  for (var k = 0; k < 400 && viewer.scene.postRender.f.length; k++) {
    frame();
    var mine = labels[0].items.filter(function (l) { return l.show === false; });
    most = Math.max(most, mine.length);
    mine.forEach(function (l) { primed.push(l.text); fonts[l.font] = 1; hidden = hidden && l.sdaSnap === true; });
  }
  out.primed = { collections: labels.length, early: early, realKept: labels[0].items.length === realOnes && realOnes === early,
    letters: primed.join('').length + 3, longest: Math.max.apply(null, primed.map(function (s) { return s.length; })),
    most: most, snap: hidden, fonts: Object.keys(fonts).sort(), frames: k, listeners: viewer.scene.postRender.f.length,
    has: ['A', 'z', '9', '\u00fc', '-'].every(function (c) { return (primed.join('') + 'ABC').indexOf(c) >= 0; }) };
  P.init({ viewer: viewer }); P.init(null);
  out.primedOff = viewer.scene.postRender.f.length;   // a second init stops the first one's
  console.log(JSON.stringify(out));
  process.exit(0);
})();
"""


@pytest.fixture(scope="module")
def ran(tmp_path_factory) -> dict:
    import base64

    node = shutil.which("node")
    if not node:
        pytest.skip("node is not installed")
    path = tmp_path_factory.mktemp("placelabels") / "run.js"
    path.write_text(RUN, encoding="utf-8")
    crowd = path.with_name("crowd.pbf")
    crowd.write_bytes(CROWD)
    res = subprocess.run(
        [node, str(path), str(JS_DIR / "placelabels.js"), base64.b64encode(TILE).decode(),
         base64.b64encode(CITY).decode(), str(crowd)],
        capture_output=True, text=True, encoding="utf-8", timeout=60)
    assert res.returncode == 0, res.stderr
    return json.loads(res.stdout)


def test_the_letters_are_drawn_ahead_a_few_a_frame(ran):
    p = ran["primed"]
    # The names go in the collection the letters were drawn in (it keeps them), and the
    # instance left offline earlier in the run does not come back on its retry to add its own.
    assert p["collections"] == 1
    assert p["early"] > 0 and p["realKept"] is True
    assert p["letters"] == 2 * 81 and p["longest"] == 3 and p["most"] == 1 and p["snap"] is True
    assert p["has"] is True
    assert p["fonts"] == ["500 24px 'Segoe UI', Roboto, Arial, sans-serif",
                          "600 32px 'Segoe UI', Roboto, Arial, sans-serif"]
    assert p["frames"] <= 2 * 27 + 2 and p["listeners"] == 0
    assert ran["primedOff"] == 1


def test_tiles_give_named_points_only(ran):
    rows = ran["decoded"]
    assert [r["name"] for r in rows] == ["Zermatt", "Munich", "Horn"]
    z = rows[0]
    assert z["cls"] == "town" and z["rank"] == 5 and rows[2]["rank"] == 20
    assert z["lon"] == pytest.approx((2136.5 / 4096) * 360 - 180)
    assert 45 < z["lat"] < 47
    assert ran["cut"] in ("truncated tile", "bad tile")


def test_zoom_tiles_and_when(ran):
    assert ran["zooms"] == [14, 11, 7, 6, 9, 7]
    assert ran["around"] == [62, 63, 0]  # across the antimeridian
    assert 3 <= ran["poles"] <= 9
    assert ran["wants"] == [True, False, True, False, False]


def test_a_turned_view_never_shows_the_flat_names_upside_down(ran):
    assert ran["turned"] == [True, False, False, False]
    assert ran["rasterWhileLoading"] is True  # gone before the first tile arrives


def test_a_city_has_streets_parks_and_landmarks(ran):
    assert [(r["name"], r["cls"]) for r in ran["city"]] == [
        ("Big museum", "poi"), ("The park", "park"), ("Broadway", "primary"),
        ("Airport", "airport")]
    assert ran["priority"][0] < ran["priority"][1]  # a museum before a subway station
    assert ran["far"] == 2  # only the park and the airport from further away


def test_the_more_important_name_wins_the_space(ran):
    assert ran["kept"] == [1, 3]


def test_names_stand_up_and_the_flat_ones_step_aside(ran):
    assert ran["init"] is True and ran["shown"] == 3 == len(ran["texts"])
    assert ran["order"] == "Munich" and ran["snap"] is True
    assert ran["hiddenRaster"] is True and "OpenStreetMap" in ran["credit"]
    assert ran["again"] == 0  # tiles are kept
    assert ran["behind"] == 0
    assert ran["above"] == 0 and ran["shownRaster"] is False and ran["noCredit"] == ""
    assert ran["clean"] == 0


def test_without_the_tiles_the_flat_names_stay(ran):
    assert ran["offline"] == 0 and ran["offlineRaster"] is False
    assert ran["listeners"] == 1 and ran["bad"] is False


def test_a_crowded_view_asks_for_few_heights(ran):
    shown, heights = ran["crowd"]
    assert 20 < shown <= 80
    # One height a name froze the page for 29 s over Mount Rainier; 600 names here.
    assert 0 < heights <= 80 * 4 + 2


def test_with_the_grids_cesium_is_not_asked_at_all(ran):
    shown, heights, rays, asked, sight, target = ran["grid"]
    assert heights == 0 and rays == 0
    # Nothing is rationed now, so the screen fills: 80 names against the slow way's fewer.
    assert shown == 80 > ran["crowd"][0] and asked > 80 * 4
    assert sight and target == 1


def test_choosing_stops_for_frames_and_for_a_newer_view(ran):
    assert ran["sliced"] == [80, True]
    first, second, drawn = ran["overtaken"]
    assert first == 0 and second == 80
    assert drawn == 1  # the overtaken pass drew nothing


def test_registered_on_the_page():
    page = (JS_DIR.parent.parent / "worldview.html").read_text(encoding="utf-8")
    assert "{ global: 'SDAPlaceLabels', mount: 'ext-placelabels' }" in page
    assert '<div id="ext-placelabels"></div>' in page
    assert '<script src="static/js/placelabels.js"></script>' in page
    assert "./static/js/placelabels.js" in (JS_DIR.parent / "sw.js").read_text(encoding="utf-8")
    text = (JS_DIR / "placelabels.js").read_text(encoding="utf-8")
    assert all(ord(ch) < 127 for ch in text) and "innerHTML" not in text
