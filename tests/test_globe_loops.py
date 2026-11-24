"""Tests for the radar and satellite loops and the radar nowcast (static/js/loops.js).

The JavaScript runs under Node's `vm` with the DOM stub and fake Cesium from
tests/globe_vm.py. RainViewer's index and Open-Meteo are answered by the fake fetch
table, and the nowcast reads synthetic radar tiles through SDALoops._setPixelLoader,
so nothing touches the network.
"""

from __future__ import annotations

from pathlib import Path

import pytest

from tests.globe_vm import JS_DIR, NODE, run_scenarios, value

ROOT = Path(__file__).resolve().parent.parent
PAGE = ROOT / "src" / "sda" / "templates" / "worldview.html"
MODULE = JS_DIR / "loops.js"
IEM = "https://mesonet.agron.iastate.edu/cache/tile.py/1.0.0/"
GIBS = "https://gibs.earthdata.nasa.gov/wmts/epsg3857/best/"

pytestmark = pytest.mark.skipif(NODE is None, reason="node is not installed")

PRELUDE = r"""
function Layers() { this.list = []; }
Layers.prototype.add = function (l) { this.list.push(l); return l; };
Layers.prototype.remove = function (l) { var at = this.list.indexOf(l);
  if (at >= 0) this.list.splice(at, 1); return at >= 0; };
Layers.prototype.contains = function (l) { return this.list.indexOf(l) >= 0; };
Cesium.ImageryLayer = function (p, o) { this.imageryProvider = p; o = o || {};
  this.alpha = o.alpha === undefined ? 1 : o.alpha;
  this.show = o.show === undefined ? true : o.show; };
Cesium.UrlTemplateImageryProvider = function (o) { this.opts = o; this.url = o.url;
  this.errorEvent = new Event(); this.credit = o.credit; this.maximumLevel = o.maximumLevel;
  this.tilingScheme = o.tilingScheme; this.rectangle = o.rectangle; };
Cesium.UrlTemplateImageryProvider.prototype.requestImage = function () {
  return Promise.resolve({}); };
Cesium.WebMercatorTilingScheme = function () { this.kind = 'mercator'; };
Cesium.Credit = function (t) { this.text = t; };
Cesium.Rectangle = { fromDegrees: function (w, s, e, n) { return { w: w, s: s, e: e, n: n }; } };
Cesium.ImageMaterialProperty = function (o) { this.image = o.image;
  this.transparent = o.transparent; };
Cesium.PolylineDashMaterialProperty = function (o) { this.dash = true; this.color = o.color;
  this.dashLength = o.dashLength; };
Cesium.VerticalOrigin = { BOTTOM: 1 };

var CARDS = [];
var v = makeViewer();
v.imageryLayers = new Layers();
setCamera(v, -95, 38, 800000);
var PICK_AT = Cesium.Cartesian3.fromDegrees(-95, 38);
v.camera.pickEllipsoid = function () { return PICK_AT; };
v.scene.canvas.clientWidth = 1400; v.scene.canvas.clientHeight = 900;
var mount = new El('div');
document.body.appendChild(mount);
var ctx = { viewer: v, mount: mount, api: '', isStatic: false,
  showInfoCard: function (c) { CARDS.push(c); }, addIntelItem: function () {} };
var NOW = Date.UTC(2026, 10, 24, 8, 3);

// Seeded blobs of radar colour on a transparent tile.
function blobs(w, h, seed) {
  var rgba = new Uint8ClampedArray(w * h * 4), s = seed;
  function r() { s = (s * 1103515245 + 12345) % 2147483648; return s / 2147483648; }
  for (var k = 0; k < 70; k++) {
    var cx = r() * w, cy = r() * h, rad = 3 + r() * 8, col = Math.floor(r() * 200);
    for (var y = 0; y < h; y++) for (var x = 0; x < w; x++) {
      if ((x - cx) * (x - cx) + (y - cy) * (y - cy) < rad * rad) {
        var p = (y * w + x) * 4;
        rgba[p] = col; rgba[p + 1] = 100 + (x * 7 + y * 3) % 60; rgba[p + 2] = 255 - col;
        rgba[p + 3] = 255;
      }
    }
  }
  return rgba;
}
// out(x, y) = src(x - dx, y - dy): the field moved by (dx, dy).
function shift(src, w, h, dx, dy) {
  var out = new Uint8ClampedArray(w * h * 4);
  for (var y = 0; y < h; y++) for (var x = 0; x < w; x++) {
    var sx = x - dx, sy = y - dy;
    if (sx < 0 || sy < 0 || sx >= w || sy >= h) continue;
    for (var c = 0; c < 4; c++) out[(y * w + x) * 4 + c] = src[(sy * w + sx) * 4 + c];
  }
  return out;
}
function fakeCanvas(w, h) {
  return { width: w, height: h, fake: true, getContext: function () { return {
    createImageData: function (a, b) { return { data: new Uint8ClampedArray(a * b * 4) }; },
    putImageData: function () {}, drawImage: function () {} }; } };
}
var INDEX = { version: '2.0', generated: 1795510221, host: 'https://tilecache.rainviewer.com',
  radar: { past: [], nowcast: [] } };
for (var i = 0; i < 13; i++) {
  INDEX.radar.past.push({ time: 1795503000 + i * 600, path: '/v2/radar/f' + i });
}
function useTiles(a, b) {
  SDALoops._setCanvasFactory(fakeCanvas);
  SDALoops._setPixelLoader(function (url) {
    LOADED.push(url);
    return Promise.resolve({ width: 128, height: 128,
      data: url.indexOf('/f12/') >= 0 ? b : a });
  });
}
var LOADED = [];
"""

SCENARIOS: dict[str, str] = {}

SCENARIOS["iem_times"] = """
var end = Date.UTC(2026, 10, 22, 0, 3);
var f = SDALoops.frames('iem', end, 1);
return { n: f.length, first: f[0], last: f[f.length - 1], step: SDALoops.stepFor('iem', 1),
  url: SDALoops.frameUrl('iem', f[f.length - 1]),
  old: SDALoops.frameUrl('iem', '2005-01-01T12:00:00Z'),
  edge: [SDALoops.frameUrl('iem', '2010-11-13T23:55:00Z'),
         SDALoops.frameUrl('iem', '2010-11-14T00:00:00Z')],
  first1995: SDALoops.frames('iem', Date.UTC(1995, 0, 1, 0, 20), 1),
  asked15: SDALoops.frames('iem', end, 1, 15) };
"""

SCENARIOS["gibs_times"] = """
var end = Date.UTC(2026, 10, 22, 12, 7);
var f = SDALoops.frames('goes_east', end, 1);
return { n: f.length, first: f[0], last: f[f.length - 1],
  url: SDALoops.frameUrl('goes_east', f[f.length - 1]),
  him: SDALoops.frameUrl('himawari', f[0]),
  color: SDALoops.frameUrl('geocolor', f[0]),
  viaClouds: SDAClouds.timeUrl(SDAClouds.SOURCES.geo.layers[0], f[0]),
  floorDays: (NOW - SDALoops.earliestMs('goes_east', NOW)) / 86400000,
  iemFloor: new Date(SDALoops.earliestMs('iem', NOW)).toISOString(),
  west: SDALoops.coverage('goes_west'), us: SDALoops.coverage('iem') };
"""

SCENARIOS["cap"] = """
var end = Date.UTC(2026, 10, 22, 12, 7);
var most = 0;
SDALoops.ORDER.forEach(function (s) { SDALoops.HOURS.forEach(function (h) {
  most = Math.max(most, SDALoops.frames(s, end, h).length); }); });
function info(s, h) { var f = SDALoops.frames(s, end, h);
  return [f.length, SDALoops.stepFor(s, h), f[f.length - 1]]; }
return { most: most, iem24: info('iem', 24), iem6: info('iem', 6), gibs24: info('goes_east', 24),
  gibs72: info('goes_east', 72), rv24: info('rainviewer', 24),
  huge: SDALoops.frames('iem', end, 1000).length };
"""

SCENARIOS["shift"] = """
var w = 128, h = 128;
var a = blobs(w, h, 7);
function run(dx, dy) {
  var b = shift(a, w, h, dx, dy);
  var mo = SDALoops.blockMotion(SDALoops.intensityField(a, w, h),
    SDALoops.intensityField(b, w, h), w, h, { blocks: 8, radius: 6, sample: 1 });
  var vecs = {};
  for (var k = 0; k < 64; k++) if (mo.ok[k]) {
    var key = mo.u[k] + ',' + mo.v[k]; vecs[key] = (vecs[key] || 0) + 1; }
  var ext = SDALoops.extrapolate(b, w, h, mo, [1, 2])[0];
  var want = shift(b, w, h, dx, dy), bad = 0, wet = 0;
  for (var y = 10; y < h - 10; y++) for (var x = 10; x < w - 10; x++) {
    var p = (y * w + x) * 4 + 3;
    if (want[p]) wet++;
    if ((ext[p] > 0) !== (want[p] > 0)) bad++;
  }
  return { valid: mo.valid, vecs: vecs, median: [mo.medianU, mo.medianV], bad: bad, wet: wet };
}
var empty = new Float32Array(w * h);
var none = SDALoops.blockMotion(empty, empty, w, h, { blocks: 8, radius: 4 });
return { east: run(3, 0), diag: run(-2, 3), none: [none.valid, none.medianU, none.medianV] };
"""

SCENARIOS["hatch"] = """
var w = 16, h = 16, src = new Uint8ClampedArray(w * h * 4);
for (var i = 0; i < w * h; i++) { src[i * 4] = 200; src[i * 4 + 3] = 255; }
var t = SDALoops.tileOf(-95, 38, 5);
var out = SDALoops.hatchedImage(src, w, h, t, h);
var kept = 0, tinted = 0, clear = 0;
for (var p = 0; p < w * h; p++) {
  var a = out[p * 4 + 3];
  if (out[p * 4] === 200) kept++; else if (a > 0) tinted++; else clear++;
}
return { kept: kept, tinted: tinted, clear: clear, box: SDALoops.tileBox(t), tile: t,
  inside: SDALoops.pixelIn(t, -95, 38, 512), outside: SDALoops.pixelIn(t, -80, 38, 512),
  zooms: [SDALoops.zoomFor(2e7), SDALoops.zoomFor(1.5e6), SDALoops.zoomFor(8e5),
          SDALoops.zoomFor(5e4)] };
"""

SCENARIOS["nowcast"] = """
SDALoops.init(ctx);
var a = blobs(128, 128, 11), b = shift(a, 128, 128, 4, 0);
useTiles(a, b);
route('https://api.rainviewer.com/', INDEX);
route('https://api.open-meteo.com/', { minutely_15: { time: [1795511700, 1795512600,
  1795513500, 1795514400, 1795515300], precipitation: [0, 0.1, 0.2, 0.1, null] } });
var res = await SDALoops.runNowcast();
var st = SDALoops.state();
var ents = v.entities.values.slice();
var label = ents.filter(function (e) { return e.label; })[0];
var rect = ents.filter(function (e) { return e.rectangle; })[0];
var line = ents.filter(function (e) { return e.polyline; })[0];
var first = label.label.text;
var m0 = rect.rectangle.material, img0 = m0.image.getValue();
SDALoops.showLead(2);
var swapped = m0.image.getValue() !== img0;
var imgOk = !!(img0 && img0.fake && m0.image.getValue().fake);
var third = label.label.text;
var card = await ents[0].sdaPick({ x: 700, y: 450 });
var rows = {}; card.rows.forEach(function (r) { rows[r[0]] = r[1]; });
var status = byClass(mount, 'sdaloops-nowcast-status')[0].textContent;
var run = buttonNamed(mount, 'CLEAR NOWCAST');
run.fire('click');
return { ok: !!res, nowcast: st.nowcast, names: ents.map(function (e) { return e.name; }),
  picks: ents.every(function (e) { return typeof e.sdaPick === 'function'; }),
  first: first, third: third, image: imgOk, sameMaterial: rect.rectangle.material === m0,
  dashed: !!line.polyline.material.dash,
  ground: line.polyline.clampToGround, loaded: LOADED,
  card: { name: card.name, type: card.type, rows: rows }, shown: CARDS.length,
  status: status, after: v.entities.values.length,
  runLabel: byClass(mount, 'sdaloops-nowcast-run')[0].textContent,
  outside: SDALoops.nowcastCard({ lead: 10, validMs: 0, aMs: 0, bMs: 0, z: 5, here: null,
    meteo: null }).rows[2],
  swapped: swapped,
  meteoAsked: REQUESTS.filter(function (u) { return u.indexOf('open-meteo') >= 0; })[0] };
"""

SCENARIOS["nowcast_failures"] = """
SDALoops.init(ctx);
var st = function () { return byClass(mount, 'sdaloops-nowcast-status')[0].textContent; };
useTiles(new Uint8ClampedArray(128 * 128 * 4), new Uint8ClampedArray(128 * 128 * 4));
route('https://api.rainviewer.com/', INDEX);
await SDALoops.runNowcast();
var dry = st();
var dryEntities = v.entities.values.length;
var one = JSON.parse(JSON.stringify(INDEX)); one.radar.past = one.radar.past.slice(0, 1);
route('https://api.rainviewer.com/', one);
await SDALoops.runNowcast();
var single = st();
route('https://api.rainviewer.com/', {});
await SDALoops.runNowcast();
var empty = st();
window.fetch = function () { return Promise.reject(new Error('offline')); };
await SDALoops.runNowcast();
var offline = st();
return { dry: dry, single: single, empty: empty, offline: offline, dryEntities: dryEntities,
  label: byClass(mount, 'sdaloops-nowcast-run')[0].textContent };
"""

SCENARIOS["loop"] = """
SDALoops.init(ctx);
await SDALoops.setEnabled(true);
var s1 = SDALoops.state();
var lay = v.imageryLayers.list;
var cur = lay.filter(function (l) { return l.alpha > 0; })[0];
var prov = cur.imageryProvider;
SDALoops.play(true);
SDALoops._tick();
var s2 = SDALoops.state();
SDALoops.play(false);
var cov = v.entities.values.filter(function (e) { return e.sdaBackground; })[0];
cov.sdaPick();
var card = CARDS[CARDS.length - 1];
prov.errorEvent.raiseEvent({});
var errLine = SDALoops.state().status;
// the archive: 1 Jun 2005 12:00 UTC from the date picker
var date = byClass(mount, 'sdaloops-date')[0], time = byClass(mount, 'sdaloops-time')[0];
date.value = '2005-06-01'; time.value = '12:00';
buttonNamed(mount, 'GO').fire('click');
await settle();
var s3 = SDALoops.state();
var oldUrl = v.imageryLayers.list.filter(function (l) { return l.alpha > 0; })[0]
  .imageryProvider.url;
await SDALoops.setSource('goes_east');
await SDALoops.setEnd(NOW - 100 * 86400000);
var s4 = SDALoops.state();
await SDALoops.setEnd(null);
var s5 = SDALoops.state();
var irProvider = v.imageryLayers.list.filter(function (l) { return l.alpha > 0; })[0]
  .imageryProvider;
route('https://api.rainviewer.com/', INDEX);
await SDALoops.setSource('rainviewer');
var s6 = SDALoops.state();
var dateOff = date.disabled;
await SDALoops.setEnabled(false);
var s7 = SDALoops.state();
return { s1: s1, s2: s2, url: prov.url, rect: prov.rectangle, credit: prov.credit.text,
  card: card, errLine: errLine, s3: s3, oldUrl: oldUrl, s4: s4, s5: s5,
  cloudsOnly: irProvider instanceof SDAClouds.CloudProvider, s6: s6, dateOff: dateOff,
  s7: s7, layersLeft: v.imageryLayers.list.length, entsLeft: v.entities.values.length,
  credit2: byClass(mount, 'sdaloops-credit')[0].textContent,
  title: byTag(mount, 'H3')[0].textContent, collapsed: mount.children[0].has('collapsed') };
"""

SCENARIOS["weather_hand_off"] = """
route('https://api.rainviewer.com/', INDEX);
SDALoops.init(ctx);
var wmount = new El('div'); document.body.appendChild(wmount);
SDAWeather.init({ viewer: v, mount: wmount, api: '', isStatic: false,
  addIntelItem: function () {}, showInfoCard: function () {} });
var sel = byClass(wmount, 'weather-radar-source')[0];
var options = sel.children.map(function (o) { return o.textContent; });
sel.value = 'iem'; sel.fire('change');
SDAWeather.setLayer('radar', true);
await settle();
var on = SDALoops.state();
var line = byClass(wmount, 'weather-radar-status')[0].textContent;
var rvLayers = SDAWeather.state().radar.layers;
SDAWeather.setRadarSource('rainviewer');
await settle();
var back = SDALoops.state();
var weatherFrames = SDAWeather.state().radar.frames;
return { options: options, on: [on.enabled, on.source, on.frames.length], line: line,
  rvLayers: rvLayers, back: back.enabled, weatherFrames: weatherFrames,
  credit: byClass(wmount, 'weather-credit')[0].textContent };
"""


# SDALoops loads after the prelude, so each scenario pins the module's clock first.
START = "SDALoops._setClock(function () { return NOW; });\n"


@pytest.fixture(scope="module")
def ran(tmp_path_factory):
    return run_scenarios(
        tmp_path_factory.mktemp("loops"),
        ["clouds.js", "weather.js", "loops.js"],
        {name: START + body for name, body in SCENARIOS.items()},
        extra_prelude=PRELUDE,
    )


def test_frame_times_iem(ran):
    r = value(ran, "iem_times")
    assert r["n"] == 12 and r["step"] == 5
    assert r["first"] == "2026-11-21T23:05:00Z" and r["last"] == "2026-11-22T00:00:00Z"
    assert r["url"] == IEM + "ridge::USCOMP-N0Q-202611220000/{z}/{x}/{y}.png"
    assert "ridge::USCOMP-N0R-200501011200/" in r["old"]
    assert "N0R-201011132355" in r["edge"][0] and "N0Q-201011140000" in r["edge"][1]
    assert r["first1995"] == [f"1995-01-01T00:{m:02d}:00Z" for m in (0, 5, 10, 15, 20)]
    assert r["asked15"] == ["2026-11-21T23:15:00Z", "2026-11-21T23:30:00Z",
                            "2026-11-21T23:45:00Z", "2026-11-22T00:00:00Z"]


def test_frame_times_gibs(ran):
    r = value(ran, "gibs_times")
    assert r["n"] == 6
    assert r["first"] == "2026-11-22T11:10:00Z" and r["last"] == "2026-11-22T12:00:00Z"
    assert r["url"] == (GIBS + "GOES-East_ABI_Band13_Clean_Infrared/default/"
                        "2026-11-22T12:00:00Z/GoogleMapsCompatible_Level6/{z}/{y}/{x}.png")
    assert r["him"].startswith(GIBS + "Himawari_AHI_Band13_Clean_Infrared/default/"
                               "2026-11-22T11:10")
    assert "/GOES-East_ABI_GeoColor/default/2026-11-22T11:10:00Z/GoogleMapsCompatible_Level7/" \
        in r["color"]
    assert r["viaClouds"] == r["url"].replace("12:00:00Z", "11:10:00Z")
    assert r["floorDays"] == 90
    assert r["iemFloor"] == "1995-01-01T00:00:00.000Z"
    assert r["us"] == [-127, 21, -65, 51]
    assert r["west"][0] > r["west"][2]          # GOES-West's disk crosses the antimeridian


def test_frame_cap_72(ran):
    r = value(ran, "cap")
    assert r["most"] == 72 and r["huge"] <= 72
    assert r["iem24"] == [72, 20, "2026-11-22T12:00:00Z"]
    assert r["iem6"] == [72, 5, "2026-11-22T12:05:00Z"]
    assert r["gibs24"] == [72, 20, "2026-11-22T12:00:00Z"]
    assert r["gibs72"] == [72, 60, "2026-11-22T12:00:00Z"]
    assert r["rv24"] == [12, 10, "2026-11-22T12:00:00Z"]   # RainViewer keeps two hours


def test_block_motion_on_shifted_image(ran):
    r = value(ran, "shift")
    east = r["east"]
    assert east["valid"] >= 30
    assert east["vecs"] == {"3,0": east["valid"]}            # every rain block moved 3 px east
    assert east["median"] == [3, 0]
    assert east["wet"] > 1000 and east["bad"] <= east["wet"] * 0.02
    diag = r["diag"]
    assert diag["median"] == [-2, 3] and diag["vecs"] == {"-2,3": diag["valid"]}
    assert r["none"] == [0, 0, 0]                              # no rain, no motion


def test_nowcast_is_hatched_and_the_whole_box_answers_a_click(ran):
    r = value(ran, "hatch")
    assert r["kept"] + r["tinted"] == 256 and r["clear"] == 0     # no fragment left unpickable
    assert 0.5 < r["kept"] / 256 < 0.75                           # stripes, not a solid field
    assert r["tile"] == {"z": 5, "x": 7, "y": 12}
    box = r["box"]
    assert box["west"] == pytest.approx(-101.25) and box["east"] == pytest.approx(-90.0)
    assert box["south"] < 38 < box["north"]
    assert r["inside"] is not None and r["outside"] is None
    assert r["zooms"] == [3, 4, 5, 6]


def test_nowcast_label(ran):
    r = value(ran, "nowcast")
    assert r["ok"] is True
    assert r["names"] == ["Nowcast (estimate)", "Nowcast (estimate) area", "Nowcast (estimate)"]
    assert r["picks"] is True
    assert r["first"] == "Nowcast (estimate) +10 min"
    assert r["third"] == "Nowcast (estimate) +30 min"
    assert r["image"] is True and r["sameMaterial"] is True and r["swapped"] is True
    assert r["dashed"] is True and r["ground"] is True
    nc = r["nowcast"]
    assert nc["z"] == 5 and nc["valid"] >= 20 and nc["entities"] == 3
    assert nc["motion"]["toward"] == "E" and nc["motion"]["kmh"] > 0
    assert len(r["loaded"]) == 2 and all("/512/5/" in u and u.endswith("/2/1_1.png")
                                         for u in r["loaded"])
    assert "/f11/" in r["loaded"][0] and "/f12/" in r["loaded"][1]
    card = r["card"]
    assert card["name"] == "Nowcast (estimate)" and "estimate" in card["type"]
    rows = card["rows"]
    assert rows["ESTIMATE"].startswith("Radar echoes moved along their last 10 minutes")
    assert "Not an observation" in rows["ESTIMATE"]
    assert rows["HERE, NOWCAST"].startswith("+10 ")
    assert rows["HERE, NOWCAST"].endswith("(estimate)")
    assert rows["HERE, OPEN-METEO"].startswith("09:15 0.0 mm, 09:30 0.1 mm")
    assert "? mm" in rows["HERE, OPEN-METEO"] and "model" in rows["HERE, OPEN-METEO"]
    assert rows["LEAD"].startswith("+30 min, for ")
    assert "RainViewer" in rows["SOURCE"] and "Open-Meteo" in rows["SOURCE"]
    assert "pysteps" in rows["METHOD"]
    assert "minutely_15=precipitation" in r["meteoAsked"]
    assert r["status"].startswith("Nowcast (estimate): radar moved ")
    assert "hatched" in r["status"]
    assert r["outside"] == ["HERE, NOWCAST",
                            "Click inside the dashed box for the nowcast at a point."]
    assert r["after"] == 0 and r["runLabel"] == "NOWCAST 60 MIN"


def test_nowcast_failures_are_sentences(ran):
    r = value(ran, "nowcast_failures")
    assert r["dry"].startswith("No rain on RainViewer's radar in this tile (zoom 5)")
    assert r["dryEntities"] == 0
    assert r["single"] == ("RainViewer lists fewer than two radar frames, "
                           "so nothing can be moved.")
    assert r["empty"] == "RainViewer listed no radar frames."
    assert r["offline"] == ("The nowcast did not run: the RainViewer frames did not load "
                            "(offline).")
    assert r["label"] == "NOWCAST 60 MIN"


def test_loop_plays_reaches_the_archive_and_answers_a_click(ran):
    r = value(ran, "loop")
    s1 = r["s1"]
    assert s1["enabled"] is True and s1["source"] == "iem" and len(s1["frames"]) == 72
    assert s1["step"] == 20 and s1["frames"][-1] == "2026-11-24T07:40:00Z"   # 10 min lag
    assert s1["layers"] == 2 and s1["shown"] == 2 and s1["coverage"] is True
    assert r["url"] == IEM + "ridge::USCOMP-N0Q-202611240740/{z}/{x}/{y}.png"
    assert r["rect"] == {"w": -127, "s": 21, "e": -65, "n": 51}
    assert r["credit"] == "NEXRAD via Iowa Environmental Mesonet"
    assert r["s2"]["playing"] is True and r["s2"]["index"] == 0      # wrapped to the oldest
    assert r["card"]["name"] == "US radar (NEXRAD via IEM) loop"
    card_rows = dict(r["card"]["rows"])
    assert card_rows["FRAME"] == "23 Nov 2026 08:00 UTC (1 of 72)"
    assert "1995" in card_rows["ARCHIVE"] and card_rows["SOURCE"].startswith("NEXRAD")
    assert "1 tile did not load (IEM has no composite" in r["errLine"]
    s3 = r["s3"]
    assert s3["frames"][-1] == "2005-06-01T12:00:00Z" and len(s3["frames"]) == 72
    assert "Archive, real time" in s3["status"]
    assert "ridge::USCOMP-N0R-200506011200/" in r["oldUrl"]
    assert r["s4"]["frames"] == []
    assert r["s4"]["status"].startswith("GOES-East infrared reaches back to 26 Aug 2026")
    assert r["s4"]["status"].endswith("pick a later date.")
    assert r["s5"]["frames"][-1] == "2026-11-24T07:00:00Z" and r["cloudsOnly"] is True
    assert len(r["s6"]["frames"]) == 12 and r["s6"]["frames"][-1] == "2026-11-24T08:50:00Z"
    assert r["s6"]["status"].startswith("Global radar (RainViewer): 12 frames every 10 min")
    assert r["dateOff"] is True
    assert r["s7"]["enabled"] is False and r["layersLeft"] == 0 and r["entsLeft"] == 0
    assert r["s7"]["status"] == "Off. Real time, not the sim clock."
    for name in ("Iowa Environmental Mesonet", "NASA GIBS", "Weather data by RainViewer",
                 "Open-Meteo"):
        assert name in r["credit2"]
    assert r["title"] == "Radar and satellite loops" and r["collapsed"] is True


def test_weather_radar_source_hands_off_to_the_loop(ran):
    r = value(ran, "weather_hand_off")
    assert r["options"] == ["RainViewer: global, last 2 h",
                            "NEXRAD (IEM): US, 24 h loop and archive"]
    assert r["on"] == [True, "iem", 72]
    assert r["line"].startswith("Radar: NEXRAD via Iowa Environmental Mesonet")
    assert r["rvLayers"] == 0
    assert r["back"] is False and r["weatherFrames"] == 13
    assert "Iowa Environmental Mesonet" in r["credit"] and "RainViewer" in r["credit"]


def test_page_registers_the_module():
    page = PAGE.read_text(encoding="utf-8")
    assert "{ global: 'SDALoops', mount: 'ext-loops' }" in page
    assert '<div id="ext-loops"></div>' in page
    assert '<script src="static/js/loops.js"></script>' in page


def test_module_text_is_ascii_and_never_sets_html():
    text = MODULE.read_text(encoding="utf-8")
    assert "innerHTML" not in text
    assert "insertAdjacentHTML" not in text and "outerHTML" not in text
    assert all(ord(ch) < 127 for ch in text), "loops.js must stay ASCII"
