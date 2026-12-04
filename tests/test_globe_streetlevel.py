"""Tests for the globe's street-level module (static/js/streetlevel.js).

The JavaScript runs under Node's `vm` with the DOM stub and vector fake Cesium from
tests/globe_vm.py; nothing touches the network. /api/streetlevel answers from the
fake fetch table, and Photo Sphere Viewer is a fake class on window (or absent, for
the fallback scenario).
"""

from __future__ import annotations

from pathlib import Path

import pytest

from tests.globe_vm import JS_DIR, NODE, run_scenarios, value

ROOT = Path(__file__).resolve().parent.parent
PAGE = ROOT / "src" / "sda" / "templates" / "worldview.html"
MODULE = JS_DIR / "streetlevel.js"

pytestmark = pytest.mark.skipif(NODE is None, reason="node is not installed")

PRELUDE = r"""
Cesium.HeightReference = { NONE: 0, CLAMP_TO_GROUND: 1, RELATIVE_TO_GROUND: 2 };
Cesium.Cartesian3.fromDegreesArray = function (flat) {
  var out = [];
  for (var i = 0; i + 1 < flat.length; i += 2) {
    out.push(Cesium.Cartesian3.fromDegrees(flat[i], flat[i + 1], 0));
  }
  return out;
};
var INTEL = [];
var CARDS = [];
var v = makeViewer();
var mount = new El('div');
document.body.appendChild(mount);
var ctx = { viewer: v, mount: mount, api: '', isStatic: false,
  addIntelItem: function (t) { INTEL.push(t); },
  showInfoCard: function (c) { CARDS.push(c); } };

// Metres to degrees at the test spot (lat 0).
var M = 1 / 111195;
function img(id, lonM, latM, extra) {
  var o = { id: id, source: 'panoramax', lon: 2.35 + lonM * M, lat: 0 + latM * M,
    captured: '2024-08-06T05:58:53Z', heading: 90, is360: false,
    thumb_url: 'https://pmx.example/' + id + '/thumb.jpg',
    image_url: 'https://pmx.example/' + id + '/hd.jpg',
    page_url: 'https://api.panoramax.xyz/?focus=pic&pic=' + id,
    author: 'Britzz', license: 'CC-BY-SA-4.0', sequence: 'seq1' };
  Object.keys(extra || {}).forEach(function (k) { o[k] = extra[k]; });
  return o;
}
var A = img('a', 0, 0), B = img('b', 20, 0), Cn = img('c', 0, 20), D = img('d', 80, 0);
var ANSWER = { images: [
    img('p1', 0, 0, { is360: true, heading: 90 }),
    img('p2', 10, 0, { captured: '2024-08-06T05:58:55Z' }),
    img('p3', 20, 0, { captured: '2024-08-06T05:58:57Z' }),
    img('m1', 0, 30, { source: 'mapillary', sequence: 'mseq', license: 'CC-BY-SA-4.0',
      page_url: 'https://www.mapillary.com/app/?pKey=m1', author: 'parisstreets' })
  ], count: 4, truncated: false, sources: ['panoramax'], failed: [],
  attribution: ['Street-level imagery: Panoramax contributors (licence per image)'],
  note: 'Add a free MAPILLARY_TOKEN (mapillary.com/dashboard/developers, no card) to add ' +
    "Mapillary's images to Panoramax's." };
route('/api/streetlevel', ANSWER);
function calls() {
  return REQUESTS.filter(function (u) { return u.indexOf('/api/streetlevel?') === 0; });
}
function ents() {
  var ds = v.dataSources.list.filter(function (d) { return d.name === 'sda-streetlevel'; })[0];
  return ds ? ds.entities.values : [];
}
function dsShown() {
  var ds = v.dataSources.list.filter(function (d) { return d.name === 'sda-streetlevel'; })[0];
  return ds ? ds.show : null;
}
function viewerEl() { return byClass(document.body, 'sl-viewer')[0]; }
// ASCII only: the harness reads Node's output in the console code page on Windows.
function text(node) { return node ? node.textContent.replace(/[^\x20-\x7e]/g, '?') : ''; }

// A stand-in for Photo Sphere Viewer's Viewer class.
var SPHERES = [];
function FakeSphere(opts) {
  this.opts = opts; this.panoramas = [opts.panorama]; this.yaw = 0; this.destroyed = false;
  SPHERES.push(this);
}
FakeSphere.prototype.setPanorama = function (url) { this.panoramas.push(url);
  return Promise.resolve(true); };
FakeSphere.prototype.getPosition = function () { return { yaw: this.yaw, pitch: 0 }; };
FakeSphere.prototype.destroy = function () { this.destroyed = true; };
"""

SCENARIOS: dict[str, str] = {}


def scenario(name: str, body: str) -> None:
    assert name not in SCENARIOS
    SCENARIOS[name] = body


scenario("next", r"""
var n = SDAStreetLevel.nextAlong([A, B, Cn, D], A, 90);
return n ? n.id : null;
""")

scenario("next_other_ways", r"""
var f = SDAStreetLevel.nextAlong;
var all = [A, B, Cn, D];
function id(x) { return x ? x.id : null; }
return { north: id(f(all, A, 0)), south: id(f(all, A, 180)), west: id(f(all, A, 270)),
  edge: id(f(all, A, 90 + 59)), far: id(f([A, D], A, 90)), self: id(f([A], A, 90)),
  bad: id(f(all, null, 90)), noHeading: id(f(all, A, NaN)) };
""")

scenario("nearest", r"""
var f = SDAStreetLevel.nearest;
function id(x) { return x ? x.id : null; }
return { a: id(f([A, B, Cn, D], 2.35 + 3 * M, 1 * M)), d: id(f([A, B, Cn, D], 2.35 + 70 * M, 0)),
  empty: id(f([], 2.35, 0)), bad: id(f([A], NaN, 0)),
  skips: id(f([{ id: 'x', lon: null, lat: 0 }, B], 2.35, 0)) };
""")

scenario("visible", r"""
var f = SDAStreetLevel.visibleAt;
return [f(465), f(1999), f(2000), f(20000000), f(NaN), f(undefined), f(-5)];
""")

scenario("box", r"""
var b = SDAStreetLevel.boxAround(2.35, 48.858);
var w = SDAStreetLevel.boxAround(179.995, -16.8);
return { lat: b.north - b.south, lon: b.east - b.west, wrapW: w.west, wrapE: w.east };
""")

scenario("sequences", r"""
var lines = SDAStreetLevel.sequences([
  img('s3', 20, 0, { captured: '2024-01-01T00:00:03Z' }),
  img('s1', 0, 0, { captured: '2024-01-01T00:00:01Z' }),
  img('s2', 10, 0, { captured: '2024-01-01T00:00:02Z' }),
  img('far', 500, 0, { captured: '2024-01-01T00:00:04Z' }),
  img('far2', 510, 0, { captured: '2024-01-01T00:00:05Z' }),
  img('lonely', 0, 900, { sequence: 'other' }),
  img('noseq', 5, 5, { sequence: '' })
]);
return lines.map(function (l) { return l.map(function (i) { return i.id; }); });
""")

scenario("format", r"""
return [SDAStreetLevel.formatDate('2023-12-13T09:12:36Z'), SDAStreetLevel.formatDate(null),
  SDAStreetLevel.licenseInfo('etalab-2.0').text, SDAStreetLevel.licenseInfo('CC-BY-SA-4.0').url,
  SDAStreetLevel.licenseInfo('').text];
""")

scenario("draws_below_2km", r"""
setCamera(v, 2.35, 0, 450);
SDAStreetLevel.init(ctx);
await SDAStreetLevel.setEnabled(true);
await settle();
var list = ents();
var dots = list.filter(function (e) { return e.point; });
var lines = list.filter(function (e) { return e.polyline; });
var url = calls()[0];
function q(k) { var m = new RegExp('[?&]' + k + '=([^&]+)').exec(url); return Number(m[1]); }
return {
  calls: calls().length, span: [q('north') - q('south'), q('east') - q('west')],
  dots: dots.length, lines: lines.length,
  everyDotSays: dots.every(function (e) { return !!e.name &&
    e.properties.type === 'street-image' && e.properties.detail_rows.length > 4 &&
    typeof e.sdaPick === 'function'; }),
  lineSays: lines.every(function (e) { return !!e.name &&
    e.properties.type === 'street-level-coverage' && typeof e.sdaPick === 'function' &&
    e.polyline.clampToGround === true; }),
  pano: dots.filter(function (e) { return e.point.pixelSize === 9; }).length,
  status: SDAStreetLevel.state().status, note: SDAStreetLevel.state().note,
  shown: dsShown()
};
""")

scenario("hidden_above_2km", r"""
setCamera(v, 2.35, 0, 450);
SDAStreetLevel.init(ctx);
await SDAStreetLevel.setEnabled(true);
await settle();
setCamera(v, 2.35, 0, 5000);
v.camera.moveEnd.raiseEvent();
await new Promise(function (r) { setTimeout(r, 400); });
await settle();
return { calls: calls().length, shown: dsShown(), status: SDAStreetLevel.state().status };
""")

scenario("high_start_asks_nothing", r"""
setCamera(v, 2.35, 0, 20000000);
SDAStreetLevel.init(ctx);
await SDAStreetLevel.setEnabled(true);
await settle();
return { calls: calls().length, status: SDAStreetLevel.state().status };
""")

scenario("small_move_no_refetch", r"""
setCamera(v, 2.35, 0, 450);
SDAStreetLevel.init(ctx);
await SDAStreetLevel.setEnabled(true);
await settle();
setCamera(v, 2.35 + 50 * M, 0, 450);
await SDAStreetLevel.refresh();
setCamera(v, 2.35 + 0.02, 0, 450);
await SDAStreetLevel.refresh();
await settle();
return calls().length;
""")

scenario("error_is_a_sentence", r"""
route('/api/streetlevel', { images: [], count: 0, truncated: false, sources: ['panoramax'],
  failed: ['panoramax'], attribution: [],
  error: 'Panoramax did not answer (the free server is busy or offline); ' +
    'move the map to try again.' });
setCamera(v, 2.35, 0, 450);
SDAStreetLevel.init(ctx);
await SDAStreetLevel.setEnabled(true);
await settle();
return SDAStreetLevel.state().status;
""")

scenario("http_error_is_a_sentence", r"""
route('/api/streetlevel', { detail: 'Zoom in to see street-level imagery' }, 400);
setCamera(v, 2.35, 0, 450);
SDAStreetLevel.init(ctx);
await SDAStreetLevel.setEnabled(true);
await settle();
var a = SDAStreetLevel.state().status;
route('/api/streetlevel', {}, 503);
setCamera(v, 2.40, 0, 450);
await SDAStreetLevel.refresh();
await settle();
return [a, SDAStreetLevel.state().status];
""")

scenario("empty_place", r"""
route('/api/streetlevel', { images: [], count: 0, truncated: false, sources: ['panoramax'],
  failed: [], attribution: [] });
setCamera(v, 2.35, 0, 450);
SDAStreetLevel.init(ctx);
await SDAStreetLevel.setEnabled(true);
await settle();
return SDAStreetLevel.state().status;
""")

scenario("open_photo", r"""
setCamera(v, 2.35, 0, 450);
SDAStreetLevel.init(ctx);
await SDAStreetLevel.setEnabled(true);
await settle();
var dot = ents().filter(function (e) { return e.id === 'sl-panoramax:p2'; })[0];
dot.sdaPick();
await settle();
var root = viewerEl();
var links = byTag(root, 'A');
var imgs = byTag(root, 'IMG');
return {
  open: SDAStreetLevel.state().open, shown: SDAStreetLevel.state().shown,
  hidden: root.has('sl-hidden'),
  src: imgs[0].getAttribute('src'),
  text: text(root),
  report: links.filter(function (a) { return a.getAttribute('href') ===
    'https://api.panoramax.xyz/?focus=pic&pic=p2'; }).length,
  licence: links.filter(function (a) { return a.getAttribute('href') ===
    'https://creativecommons.org/licenses/by-sa/4.0/'; }).length,
  card: CARDS.length ? CARDS[0].type : null,
  current: ents().filter(function (e) { return e.id === 'sl-panoramax:p2'; })[0].point.pixelSize,
  spheres: SPHERES.length
};
""")

scenario("open_360", r"""
window.SDAPhotoSphereViewer = FakeSphere;
setCamera(v, 2.35, 0, 450);
SDAStreetLevel.init(ctx);
await SDAStreetLevel.setEnabled(true);
await settle();
var dot = ents().filter(function (e) { return e.id === 'sl-panoramax:p1'; })[0];
dot.sdaPick();
await settle();
var first = { spheres: SPHERES.length, url: SPHERES[0] && SPHERES[0].opts.panorama,
  shown: SDAStreetLevel.state().shown,
  container: SPHERES[0] && SPHERES[0].opts.container.has('sl-sphere') };
// Looking forward along the picture's heading (90, east) steps to p2, 10 m east.
var forward = SDAStreetLevel.step(0);
await settle();
var afterForward = SDAStreetLevel.state().open;
// p2 is a flat photo: the sphere is not used for it.
return { first: first, forward: forward && forward.id, afterForward: afterForward,
  shownAfter: SDAStreetLevel.state().shown };
""")

scenario("turned_sphere_changes_direction", r"""
window.SDAPhotoSphereViewer = FakeSphere;
setCamera(v, 2.35, 0, 450);
SDAStreetLevel.init(ctx);
await SDAStreetLevel.setEnabled(true);
await settle();
SDAStreetLevel.open(ANSWER.images[0]);
await settle();
// Heading 90 plus a turn of -90 degrees: looking north, where m1 is 30 m away.
SPHERES[0].yaw = -Math.PI / 2;
var n = SDAStreetLevel.step(0);
return n ? n.id : null;
""")

scenario("nothing_that_way", r"""
setCamera(v, 2.35, 0, 450);
SDAStreetLevel.init(ctx);
await SDAStreetLevel.setEnabled(true);
await settle();
SDAStreetLevel.open(ANSWER.images[1]);
await settle();                          // the pictures round p2 have landed
var s = SDAStreetLevel.step(90);         // heading 90 + 90: south, nothing there
return { south: s, msg: text(byClass(viewerEl(), 'sl-msg')[0]) };
""")

scenario("arrows_are_buttons", r"""
setCamera(v, 2.35, 0, 450);
SDAStreetLevel.init(ctx);
await SDAStreetLevel.setEnabled(true);
await settle();
SDAStreetLevel.open(ANSWER.images[1]);
var fwd = byTag(viewerEl(), 'BUTTON').filter(function (b) {
  return b.getAttribute('data-turn') === '0'; })[0];
fwd.fire('click');
await settle();
return SDAStreetLevel.state().open;
""")

scenario("sphere_load_fails_falls_back", r"""
setCamera(v, 2.35, 0, 450);
SDAStreetLevel.init(ctx);
await SDAStreetLevel.setEnabled(true);
await settle();
SDAStreetLevel.open(ANSWER.images[0]);
await settle();
var scripts = byTag(document.head, 'SCRIPT');
var css = byTag(document.head, 'LINK');
var loader = scripts.filter(function (s) { return s.type === 'module'; })[0];
var importsCdn = loader ? loader.textContent.indexOf(
  'https://cdn.jsdelivr.net/npm/@photo-sphere-viewer/core@') >= 0 : false;
loader.fire('error');
await settle();
return { importsCdn: importsCdn, css: css.length, shown: SDAStreetLevel.state().shown,
  src: byTag(viewerEl(), 'IMG')[0].getAttribute('src'),
  msg: text(byClass(viewerEl(), 'sl-msg')[0]) };
""")

scenario("line_click_opens_nearest_on_line", r"""
setCamera(v, 2.35, 0, 450);
SDAStreetLevel.init(ctx);
await SDAStreetLevel.setEnabled(true);
await settle();
v.scene.pickPositionSupported = true;
v.scene.pickPosition = function () { return Cesium.Cartesian3.fromDegrees(2.35 + 19 * M, 0, 0); };
var line = ents().filter(function (e) { return e.polyline; })[0];
line.sdaPick({ x: 10, y: 10 });
await settle();
return SDAStreetLevel.state().open;
""")

scenario("close_and_escape", r"""
setCamera(v, 2.35, 0, 450);
SDAStreetLevel.init(ctx);
await SDAStreetLevel.setEnabled(true);
await settle();
SDAStreetLevel.open(ANSWER.images[1]);
fireDoc('keydown', { key: 'Escape' });
var afterEsc = { open: SDAStreetLevel.state().open, hidden: viewerEl().has('sl-hidden') };
SDAStreetLevel.open(ANSWER.images[2]);
buttonNamed(viewerEl(), 'X').fire('click');
return { esc: afterEsc, open: SDAStreetLevel.state().open, hidden: viewerEl().has('sl-hidden') };
""")

scenario("open_nearest_button", r"""
setCamera(v, 2.35 + 18 * M, 0, 450);
SDAStreetLevel.init(ctx);
var btn = buttonNamed(mount, 'OPEN NEAREST');
btn.fire('click');
await settle();
var near = calls()[1];
function q(k) { var m = new RegExp('[?&]' + k + '=([^&]+)').exec(near); return Number(m[1]); }
return { calls: calls().length, open: SDAStreetLevel.state().open,
  nearSpan: q('north') - q('south') };
""")

scenario("step_waits_for_pictures_nearby", r"""
window.SDAPhotoSphereViewer = FakeSphere;
route('/api/streetlevel', { images: [ANSWER.images[0]], count: 1, truncated: true,
  sources: ['panoramax'], failed: [], attribution: [] });
setCamera(v, 2.35, 0, 450);
SDAStreetLevel.init(ctx);
await SDAStreetLevel.setEnabled(true);
await settle();
// The camera box held only p1 (a dense city past the cap); the box round p1 holds p2.
route('/api/streetlevel', ANSWER);
SDAStreetLevel.open(ANSWER.images[0]);
var now = SDAStreetLevel.step(0);
var msg = text(byClass(viewerEl(), 'sl-msg')[0]);
await settle();
return { now: now, msg: msg, later: SDAStreetLevel.state().open };
""")

scenario("switch_off_clears", r"""
setCamera(v, 2.35, 0, 450);
SDAStreetLevel.init(ctx);
var box = byTag(mount, 'INPUT')[0];
box.checked = true; box.fire('change');
await settle();
var on = ents().length;
box.checked = false; box.fire('change');
await settle();
return { on: on, off: ents().length, shown: dsShown(), status: SDAStreetLevel.state().status };
""")

scenario("static_mode", r"""
ctx.isStatic = true;
setCamera(v, 2.35, 0, 450);
SDAStreetLevel.init(ctx);
await SDAStreetLevel.setEnabled(true);
await settle();
return { calls: calls().length, status: SDAStreetLevel.state().status,
  disabled: byTag(mount, 'INPUT')[0].disabled };
""")

scenario("panel_credits", r"""
SDAStreetLevel.init(ctx);
return text(mount);
""")


@pytest.fixture(scope="module")
def ran(tmp_path_factory):
    return run_scenarios(tmp_path_factory.mktemp("streetlevel"), ["streetlevel.js"], SCENARIOS,
                         PRELUDE)


def test_next_along(ran):
    # a at origin heading 90; b 20 m east; c 20 m north; d 80 m east
    assert value(ran, "next") == "b"


def test_next_along_other_headings(ran):
    got = value(ran, "next_other_ways")
    assert got["north"] == "c" and got["south"] is None and got["west"] is None
    assert got["edge"] == "b"            # 59 degrees off still counts
    assert got["far"] is None            # 80 m is past the 40 m reach
    assert got["self"] is None and got["bad"] is None and got["noHeading"] is None


def test_nearest(ran):
    got = value(ran, "nearest")
    assert got == {"a": "a", "d": "d", "empty": None, "bad": None, "skips": "b"}


def test_visible_below_2km(ran):
    assert value(ran, "visible") == [True, True, False, False, False, False, False]


def test_box_fits_the_server_limit(ran):
    got = value(ran, "box")
    assert 0.017 < got["lat"] <= 0.02 and 0.017 < got["lon"] <= 0.02
    assert got["wrapW"] > 179 and got["wrapE"] < -179    # crosses 180, server splits it


def test_sequences_become_lines(ran):
    assert value(ran, "sequences") == [["s1", "s2", "s3"], ["far", "far2"]]


def test_formatting(ran):
    assert value(ran, "format") == [
        "2023-12-13 09:12 UTC", "date unknown", "Etalab Open Licence 2.0",
        "https://creativecommons.org/licenses/by-sa/4.0/", "see the source page"]

def test_dots_and_lines_below_2km(ran):
    got = value(ran, "draws_below_2km")
    assert got["calls"] == 1 and all(0.017 < s <= 0.02 for s in got["span"])
    assert got["dots"] == 4 and got["lines"] == 1 and got["pano"] == 1
    assert got["everyDotSays"] and got["lineSays"] and got["shown"] is True
    assert "4 pictures" in got["status"] and "Panoramax" in got["status"]
    assert "MAPILLARY_TOKEN" in got["note"]


def test_hidden_above_2km(ran):
    got = value(ran, "hidden_above_2km")
    assert got["calls"] == 1 and got["shown"] is False and "below 2 km" in got["status"]
    got = value(ran, "high_start_asks_nothing")
    assert got["calls"] == 0 and "below 2 km" in got["status"]


def test_small_move_does_not_refetch(ran):
    assert value(ran, "small_move_no_refetch") == 2


def test_failures_are_sentences(ran):
    assert value(ran, "error_is_a_sentence").startswith("Panoramax did not answer")
    zoom, offline = value(ran, "http_error_is_a_sentence")
    assert zoom == "Zoom in to see street-level imagery"
    assert "did not load" in offline
    assert "No street-level pictures here yet" in value(ran, "empty_place")

def test_open_photo_shows_date_author_license_report(ran):
    got = value(ran, "open_photo")
    assert got["open"] == "panoramax:p2" and got["shown"] == "photo" and not got["hidden"]
    assert got["src"] == "https://pmx.example/p2/hd.jpg"
    assert "2024-08-06 05:58 UTC" in got["text"] and "Britzz" in got["text"]
    assert "CC BY-SA 4.0" in got["text"] and "blurred" in got["text"]
    assert got["report"] == 1 and got["licence"] == 1
    assert got["card"] == "street-image" and got["current"] == 13 and got["spheres"] == 0


def test_open_360_in_sphere_and_walk(ran):
    got = value(ran, "open_360")
    assert got["first"] == {"spheres": 1, "url": "https://pmx.example/p1/hd.jpg",
                            "shown": "sphere", "container": True}
    assert got["forward"] == "p2" and got["afterForward"] == "panoramax:p2"
    assert got["shownAfter"] == "photo"


def test_turning_the_sphere_turns_the_arrows(ran):
    assert value(ran, "turned_sphere_changes_direction") == "m1"


def test_nothing_that_way_says_so(ran):
    got = value(ran, "nothing_that_way")
    assert got["south"] is None and "No picture within 40 m" in got["msg"]


def test_arrow_buttons_step(ran):
    assert value(ran, "arrows_are_buttons") == "panoramax:p3"

def test_sphere_failure_falls_back_to_photo(ran):
    got = value(ran, "sphere_load_fails_falls_back")
    assert got["importsCdn"] and got["css"] == 1
    assert got["shown"] == "photo" and got["src"] == "https://pmx.example/p1/hd.jpg"
    assert "360 viewer did not load" in got["msg"]


def test_line_click_opens_nearest_picture(ran):
    assert value(ran, "line_click_opens_nearest_on_line") == "panoramax:p3"


def test_close_and_escape(ran):
    got = value(ran, "close_and_escape")
    assert got["esc"] == {"open": None, "hidden": True}
    assert got["open"] is None and got["hidden"] is True


def test_open_nearest_button(ran):
    got = value(ran, "open_nearest_button")
    # The view's box, then the small box round the opened picture.
    assert got["calls"] == 2 and got["open"] == "panoramax:p3"
    assert 0.0025 < got["nearSpan"] < 0.0035


def test_step_waits_for_pictures_nearby(ran):
    got = value(ran, "step_waits_for_pictures_nearby")
    assert got["now"] is None and "Looking for the next picture" in got["msg"]
    assert got["later"] == "panoramax:p2"


def test_switch_off_clears(ran):
    got = value(ran, "switch_off_clears")
    assert got["on"] == 5 and got["off"] == 0 and got["shown"] is False
    assert got["status"].startswith("Switch on")


def test_static_mode_says_why(ran):
    got = value(ran, "static_mode")
    assert got["calls"] == 0 and "live server" in got["status"] and got["disabled"] is True


def test_panel_credits_every_source(ran):
    got = value(ran, "panel_credits")
    for name in ("Panoramax", "Mapillary", "CC BY-SA 4.0", "Photo Sphere Viewer (MIT)", "blurred"):
        assert name in got


def test_page_registers_module():
    page = PAGE.read_text(encoding="utf-8")
    assert "{ global: 'SDAStreetLevel', mount: 'ext-streetlevel' }" in page
    assert '<div id="ext-streetlevel"></div>' in page
    assert '<script src="static/js/streetlevel.js"></script>' in page


def test_module_never_uses_innerhtml():
    assert "innerHTML" not in MODULE.read_text(encoding="utf-8")


# ---------------------------------------------------------------- back in time (P7)

PAST = r"""
var X1 = img('x1', 5, 0, { captured: '2019-06-02T10:00:00Z', sequence: 's19' });
var X2 = img('x2', 12, 0, { captured: '2019-06-20T10:00:00Z', sequence: 's19' });
var X3 = img('x3', 0, 14, { captured: '2021-09-09T10:00:00Z', sequence: 's21' });
var X4 = img('x4', 30, 0, { captured: '2020-01-01T10:00:00Z', sequence: 's20' });
var X5 = img('x5', 2, 0, { captured: null, sequence: 'sx' });
"""

scenario("also_seen_pure", PAST + r"""
var got = SDAStreetLevel.alsoSeen([A, X1, X2, X3, X4, X5], A);
return { got: got.map(function (c) { return [c.month, c.image.id]; }),
  wide: SDAStreetLevel.alsoSeen([A, X1, X2, X3, X4, X5], A, 40).map(function (c) {
    return c.month; }),
  month: SDAStreetLevel.monthOf(A), none: SDAStreetLevel.alsoSeen([X1], null).length };
""")


def test_also_seen_lists_other_months_within_15m(ran):
    got = value(ran, "also_seen_pure")
    # one stop per month, the nearest picture of it; 30 m away and undated left out
    assert got["got"] == [["2019-06", "x1"], ["2021-09", "x3"]]
    assert got["wide"] == ["2019-06", "2020-01", "2021-09"]
    assert got["month"] == "2024-08" and got["none"] == 0


scenario("also_seen_card", PAST + r"""
route('/api/streetlevel/captures', { captures: [X1, X3, A], months: ['2019-06', '2021-09',
  '2024-08'], count: 3, sources: ['panoramax'], failed: [], attribution: [] });
setCamera(v, 2.35, 0, 450);
SDAStreetLevel.init(ctx);
SDAStreetLevel.open(A);
await settle();
var asked = REQUESTS.filter(function (u) { return u.indexOf('/api/streetlevel/captures') === 0; });
var row = byClass(document.body, 'sl-also')[0];
var first = byClass(row, 'sl-when').map(function (b) { return b.textContent; });
var title = byClass(row, 'sl-when')[0].title;
byClass(row, 'sl-when')[0].fire('click');
await settle();
var after = byClass(row, 'sl-when').map(function (b) { return b.textContent; });
return { asked: asked[0], first: first, title: text({ textContent: title }),
  shown: row.style.display, open: SDAStreetLevel.state().open, after: after,
  head: text(byClass(document.body, 'sl-title')[0]) };
""")


def test_card_steps_between_capture_dates(ran):
    got = value(ran, "also_seen_card")
    assert got["asked"] == "/api/streetlevel/captures?lat=0.000000&lon=2.350000"
    assert got["first"] == ["2019-06", "2021-09"] and got["shown"] == ""
    assert got["title"].startswith("Open the 2019-06 capture, 5 m away, by Britzz on Panoramax")
    assert got["open"] == "panoramax:x1"
    assert got["head"].endswith("2019-06-02")
    assert got["after"] == ["2021-09", "2024-08"]   # from 2019 the other dates, now 2024 too


scenario("date_window", r"""
setCamera(v, 2.35, 0, 450);
SDAStreetLevel.init(ctx);
await SDAStreetLevel.setEnabled(true);
await settle();
var before = calls().length;
await SDAStreetLevel.setDates('2019-01-01', '2021-12-31');
await settle();
var url = calls()[calls().length - 1];
var reversed = SDAStreetLevel.setDates('2022-01-01', '2020-01-01');
var status = SDAStreetLevel.state().status;
var inputs = byTag(mount, 'INPUT').filter(function (i) { return i.type === 'date'; });
await SDAStreetLevel.setDates('', '');
await settle();
return { before: before, url: url, status: status, inputs: inputs.length,
  values: inputs.map(function (i) { return i.value; }), cleared: calls()[calls().length - 1],
  intel: INTEL.filter(function (t) { return t.indexOf('Street level:') === 0; }) };
""")


def test_capture_date_window_asks_the_server(ran):
    got = value(ran, "date_window")
    assert got["before"] == 1
    assert got["url"].endswith("&after=2019-01-01&before=2021-12-31")
    assert got["status"] == 'The "from" date is after the "to" date.'
    assert got["inputs"] == 2 and got["values"] == ["", ""]
    assert "after=" not in got["cleared"]
    assert got["intel"] == ["Street level: pictures captured from 2019-01-01 to 2021-12-31",
                            "Street level: all capture dates"]


scenario("card_is_marked", r"""
  var marked = [];
  window.SDAPhotoRule = { on: function () { return true; },
    card: function (el) { marked.push(el.className || el.id); return el; },
    own: function (x) { return x; }, mark: function (x) { return x; } };
SDAStreetLevel.init(ctx);
SDAStreetLevel.open(ANSWER.images[0]);
return marked;
""")


def test_the_viewer_is_marked_as_the_map_s(ran):
    assert len(value(ran, "card_is_marked")) == 1
