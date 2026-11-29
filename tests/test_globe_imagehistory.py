# ruff: noqa: E501  (embedded JavaScript)
"""Tests for the globe's imagery history module (static/js/imagehistory.js), run under Node."""

from __future__ import annotations

import pytest

from tests.globe_vm import NODE, run_scenarios, value

pytestmark = pytest.mark.skipif(NODE is None, reason="node is not installed")

# Imagery layers, a split, rectangles, and an Image and canvas whose pixels are
# a flat grey chosen by the tile URL: Wayback release 10 and Sentinel-2 2016 are
# dark (60), everything else light (180).
PRELUDE = r"""
function UrlTemplateImageryProvider(o) { this.url = o.url; this.maximumLevel = o.maximumLevel;
  this.credit = o.credit; }
function Credit(t) { this.html = t; }
function ImageryLayer(p) { this.imageryProvider = p; this.show = true; this.alpha = 1;
  this.splitDirection = 0; }
function Layers() { this.list = [{ base: true }]; }
Layers.prototype.add = function (l, i) { if (i === undefined) this.list.push(l);
  else this.list.splice(i, 0, l); return l; };
Layers.prototype.remove = function (l) { var at = this.list.indexOf(l);
  if (at >= 0) this.list.splice(at, 1); return at >= 0; };
Layers.prototype.contains = function (l) { return this.list.indexOf(l) >= 0; };
Layers.prototype.indexOf = function (l) { return this.list.indexOf(l); };
Layers.prototype.raiseToTop = function (l) { this.remove(l); this.list.push(l); };
Layers.prototype.get = function (i) { return this.list[i]; };
Object.defineProperty(Layers.prototype, 'length', {
  get: function () { return this.list.length; } });
Cesium.UrlTemplateImageryProvider = UrlTemplateImageryProvider;
Cesium.Credit = Credit;
Cesium.ImageryLayer = ImageryLayer;
Cesium.SplitDirection = { LEFT: -1, NONE: 0, RIGHT: 1 };
Cesium.Rectangle = { fromDegrees: function (w, s, e, n) { return { w: w, s: s, e: e, n: n }; } };
Cesium.ImageMaterialProperty = function (o) { this.image = o.image;
  this.transparent = o.transparent; };

var IMAGE_FAIL = false;
function Image() { this.onload = null; this.onerror = null; }
Object.defineProperty(Image.prototype, 'src', {
  set: function (u) {
    var self = this; self._src = u;
    setTimeout(function () { if (IMAGE_FAIL) self.onerror(); else self.onload(); }, 0);
  },
  get: function () { return this._src; }
});
this.Image = Image;
function grey(url) { return /\/tile\/10\/|s2cloudless_3857/.test(url) ? 60 : 180; }
El.prototype.getContext = function () {
  var cv = this;
  cv.drawn = cv.drawn || [];
  return {
    drawImage: function (img) { cv.drawn.push(img._src); },
    getImageData: function (x, y, w, h) {
      var d = new Uint8ClampedArray(w * h * 4); var g = grey(cv.drawn[0] || '');
      for (var i = 0; i < d.length; i += 4) { d[i] = d[i + 1] = d[i + 2] = g; d[i + 3] = 255; }
      return { data: d };
    },
    createImageData: function (w, h) { return { data: new Uint8ClampedArray(w * h * 4) }; },
    putImageData: function (img) { cv.put = img; }
  };
};

var INTEL = [];
function makeCtx(opts) {
  opts = opts || {};
  var v = makeViewer();
  v.imageryLayers = new Layers();
  v.container = new El('div');
  setCamera(v, 8.5872, 12.0095, 2000);
  var mount = new El('div'); document.body.appendChild(mount);
  return { viewer: v, mount: mount, api: '', isStatic: !!opts.isStatic,
    addIntelItem: function (m) { INTEL.push(m); }, showInfoCard: function () {} };
}
var CHANGES = { changes: [
  { num: 63116, date: '2026-09-24', title: 'a' },
  { num: 48925, date: '2024-01-10', title: 'b' },
  { num: 10, date: '2014-02-20', title: 'c' }
], count: 3, complete: true, attribution: 'Esri' };
"""

SCENARIOS: dict[str, str] = {}


def scenario(name: str, body: str) -> None:
    assert name not in SCENARIOS
    SCENARIOS[name] = body


@pytest.fixture(scope="module")
def ran(tmp_path_factory):
    return run_scenarios(tmp_path_factory.mktemp("imagehistory"), ["imagehistory.js"],
                         SCENARIOS, extra_prelude=PRELUDE)


scenario("mask", r"""
  var a = new Uint8ClampedArray([100, 100, 100, 255, 100, 100, 100, 255]);
  var b = new Uint8ClampedArray([180, 180, 180, 255, 105, 105, 105, 255]);
  var m = window.SDAImageHistory.changeMask(a, b, 40);
  return [Array.from(m.slice(0, 4)), Array.from(m.slice(4, 8))];
""")


def test_change_mask(ran):
    # pixel 1 differs by 80, pixel 2 by 5, threshold 40
    assert value(ran, "mask") == [[255, 0, 0, 160], [0, 0, 0, 0]]


scenario("mask_edges", r"""
  var H = window.SDAImageHistory;
  var nodata = H.changeMask(new Uint8ClampedArray([0, 0, 0, 0]),
                            new Uint8ClampedArray([255, 255, 255, 255]), 40);
  var colour = H.changeMask(new Uint8ClampedArray([255, 0, 0, 255]),
                            new Uint8ClampedArray([0, 0, 255, 255]), 40);
  var m = H.changeMask(new Uint8ClampedArray([0,0,0,255, 0,0,0,255, 0,0,0,255, 0,0,0,255]),
                       new Uint8ClampedArray([255,255,255,255, 0,0,0,255, 0,0,0,255, 0,0,0,255]),
                       40);
  return { nodata: Array.from(nodata), colour: Array.from(colour),
           frac: H.changedFraction(m), short: H.changeMask(new Uint8ClampedArray(3),
           new Uint8ClampedArray(8), 1).length };
""")


def test_change_mask_edges(ran):
    r = value(ran, "mask_edges")
    assert r["nodata"] == [0, 0, 0, 0]          # no data on one side is never change
    assert r["colour"] == [255, 0, 0, 160]      # red to blue: luminance 76 against 29
    assert r["frac"] == 0.25
    assert r["short"] == 0


scenario("s2", r"""
  return window.SDAImageHistory.timelapseFrames('s2').map(function (f) { return f.label; });
""")


def test_s2_frames(ran):
    # The plan listed 2016 to 2024; EOX published 2025 too (WMTSCapabilities, 2026-11-23).
    assert value(ran, "s2") == ["2016", "2017", "2018", "2019", "2020", "2021", "2022", "2023",
                                "2024", "2025"]


scenario("s2_urls", r"""
  var f = window.SDAImageHistory.timelapseFrames('s2');
  return { first: f[0].url, second: f[1].url, credit16: f[0].credit, credit24: f[8].credit };
""")


def test_s2_urls_and_credit(ran):
    r = value(ran, "s2_urls")
    assert r["first"] == ("https://tiles.maps.eox.at/wmts/1.0.0/s2cloudless_3857/default/g/"
                          "{z}/{y}/{x}.jpg")
    assert "s2cloudless-2017_3857" in r["second"]
    assert "EOX" in r["credit16"] and "CC BY 4.0" in r["credit16"]
    assert "CC BY-NC-SA 4.0" in r["credit24"] and "Copernicus Sentinel data 2024" in r["credit24"]


scenario("wayback_frames", r"""
  var H = window.SDAImageHistory;
  var f = H.timelapseFrames('wayback', CHANGES.changes.concat([
    { num: 'x', date: '2020-01-01' }, { num: 5, date: 'soon' }, null]));
  return { labels: f.map(function (x) { return x.label; }), url: f[0].url };
""")


def test_wayback_frames_oldest_first_and_checked(ran):
    r = value(ran, "wayback_frames")
    assert r["labels"] == ["2014-02-20", "2024-01-10", "2026-09-24"]
    assert r["url"].startswith("https://wayback.maptiles.arcgis.com/")
    assert "/tile/10/{z}/{y}/{x}" in r["url"]


scenario("view_tiles", r"""
  var H = window.SDAImageHistory;
  var near = H.viewTiles(8.5872, 12.0095, 2000, 19);
  var far = H.viewTiles(8.5872, 12.0095, 2e7, 19);
  var capped = H.viewTiles(8.5872, 12.0095, 50, 15);
  var c = H.tileOf(8.5872, 12.0095, near.z);
  return { z: near.z, n: near.n, holds: near.x0 <= c.x && c.x < near.x0 + 3 &&
           near.y0 <= c.y && c.y < near.y0 + 3,
           box: near.west < 8.5872 && 8.5872 < near.east && near.south < 12.0095 &&
           12.0095 < near.north, far: far.z, capped: capped.z };
""")


def test_view_tiles(ran):
    r = value(ran, "view_tiles")
    assert 14 <= r["z"] <= 17 and r["n"] == 3
    assert r["holds"] and r["box"]
    assert r["far"] == 3 and r["capped"] == 15


scenario("enable_wayback", r"""
  route('/api/wayback/changes', CHANGES);
  var k = makeCtx();
  var H = window.SDAImageHistory;
  var ok = H.init(k);
  H.setEnabled(true);
  await settle();
  var top = k.viewer.imageryLayers.list[k.viewer.imageryLayers.list.length - 1];
  var status = byClass(k.mount, 'ih-status')[0].textContent;
  return { ok: ok, req: REQUESTS[0], label: H.frameLabel(), index: H.frameIndex(),
           url: top.imageryProvider.url, show: top.show, credit: top.imageryProvider.credit.html,
           status: status, date: byClass(k.mount, 'ih-date')[0].textContent,
           panelCredit: byClass(k.mount, 'ih-credit')[0].textContent,
           tag: byClass(k.viewer.container, 'ih-tag')[0].textContent };
""")


def test_enable_finds_changes_at_view_centre(ran):
    r = value(ran, "enable_wayback")
    assert r["ok"] is True
    assert r["req"] == "/api/wayback/changes?lat=12.00950&lon=8.58720"
    assert r["label"] == "2026-09-24" and r["index"] == 2       # newest shown first
    assert "/tile/63116/" in r["url"] and r["show"] is True
    assert "Esri World Imagery Wayback" in r["credit"]
    assert r["status"].startswith("3 imagery changes here since 2014-02-20")
    assert r["date"] == "2026-09-24 (Wayback release, change 3 of 3)"
    assert "Esri" in r["panelCredit"]
    assert r["tag"] == "Esri Wayback 2026-09-24"


scenario("slider_and_play", r"""
  route('/api/wayback/changes', CHANGES);
  var k = makeCtx();
  var H = window.SDAImageHistory;
  H.init(k); H.setEnabled(true); await settle();
  var slider = byClass(k.mount, 'ih-slider')[0];
  slider.value = '0'; slider.fire('input');
  var afterSlide = H.frameLabel();
  var shown = k.viewer.imageryLayers.list.filter(function (l) { return l.show && !l.base; });
  var tick = null, every = null;
  window.setInterval = function (fn, ms) { tick = fn; every = ms; return 7; };
  window.clearInterval = function () {};
  buttonNamed(k.mount, 'Play').fire('click');
  var labels = [H.frameLabel()];
  tick(); labels.push(H.frameLabel());
  tick(); labels.push(H.frameLabel());
  tick(); labels.push(H.frameLabel());
  var playing = H.isPlaying();
  buttonNamed(k.mount, 'Pause').fire('click');
  return { afterSlide: afterSlide, shown: shown.length, every: every, labels: labels,
           playing: playing, stopped: !H.isPlaying() };
""")


def test_slider_and_one_frame_a_second(ran):
    r = value(ran, "slider_and_play")
    assert r["afterSlide"] == "2014-02-20" and r["shown"] == 1
    assert r["every"] == 1000
    assert r["labels"] == ["2014-02-20", "2024-01-10", "2026-09-24", "2014-02-20"]
    assert r["playing"] is True and r["stopped"] is True


scenario("swipe", r"""
  route('/api/wayback/changes', CHANGES);
  var k = makeCtx();
  var H = window.SDAImageHistory;
  H.init(k); H.setEnabled(true); await settle();
  byClass(k.mount, 'ih-compare')[0].checked = true;
  byClass(k.mount, 'ih-compare')[0].fire('change');
  var list = k.viewer.imageryLayers.list;
  var left = list.filter(function (l) { return l.splitDirection === -1; });
  var right = list.filter(function (l) { return l.splitDirection === 1; });
  var bar = byClass(k.viewer.container, 'ih-split')[0];
  var tags = byClass(bar, 'ih-split-label').map(function (t) { return t.textContent; });
  H.setSplit(0.3);
  var pos = k.viewer.scene.splitPosition;
  H.setCompare(false);
  return { left: left.map(function (l) { return l.imageryProvider.url; }),
           right: right.map(function (l) { return l.imageryProvider.url; }), tags: tags,
           pos: pos, gone: byClass(k.viewer.container, 'ih-split').length,
           leftAfter: k.viewer.imageryLayers.list.filter(function (l) {
             return l.splitDirection === -1; }).length, intel: INTEL };
""")


def test_swipe_two_dates(ran):
    r = value(ran, "swipe")
    assert len(r["left"]) == 1 and "/tile/10/" in r["left"][0]       # oldest on the left
    assert len(r["right"]) == 1 and "/tile/63116/" in r["right"][0]  # slider date on the right
    assert r["tags"] == ["2014-02-20", "2026-09-24"]
    assert r["pos"] == 0.3
    assert r["gone"] == 0 and r["leftAfter"] == 0
    assert any("2014-02-20 on the left, 2026-09-24 on the right" in m for m in r["intel"])


scenario("swipe_apart", r"""
  route('/api/wayback/changes', CHANGES);
  var k = makeCtx();
  var H = window.SDAImageHistory;
  H.init(k); H.setEnabled(true); await settle();
  function tags() { return byClass(byClass(k.viewer.container, 'ih-split')[0], 'ih-split-label').map(function (t) { return t.textContent; }); }
  H.showFrame(0);
  H.setCompareFrame(0);
  H.setCompare(true);
  var start = tags();
  H.setCompareFrame(0);
  var chosen = tags();
  H.showFrame(1); H.setCompareFrame(2); H.showFrame(2);
  return { start: start, chosen: chosen, slid: tags() };
""")


def test_the_swipe_never_shows_one_date_on_both_sides(ran):
    r = value(ran, "swipe_apart")
    assert r["start"] == ["2026-09-24", "2014-02-20"]
    assert r["chosen"] == ["2026-09-24", "2014-02-20"]
    assert r["slid"] == ["2014-02-20", "2026-09-24"]


scenario("detect", r"""
  route('/api/wayback/changes', CHANGES);
  var k = makeCtx();
  var H = window.SDAImageHistory;
  H.init(k); H.setEnabled(true); await settle();
  H.setCompareFrame(0);
  H.setCompare(true);
  var info = await H.detectChange();
  var e = k.viewer.entities.values[0];
  var rows = e.properties.detail_rows;
  var mask = e.rectangle.material.image.put.data;
  return { info: info, count: k.viewer.entities.values.length, name: e.name,
           type: e.properties.type, rows: rows, background: e.sdaBackground === true,
           first: Array.from(mask.slice(0, 4)),
           status: byClass(k.mount, 'ih-status')[0].textContent };
""")


def test_detect_change_draws_a_named_mask(ran):
    r = value(ran, "detect")
    assert r["count"] == 1 and r["background"] is True
    assert r["name"] == "Imagery change 2014-02-20 to 2026-09-24"
    assert r["type"] == "Imagery change (experimental)"
    rows = dict(r["rows"])
    assert rows["CHANGED"] == "100% of pixels" and "40 of 255" in rows["THRESHOLD"]
    assert "Experimental" in rows["CAVEAT"] and "Esri" in rows["SOURCE"]
    assert r["first"] == [255, 0, 0, 160]
    assert r["info"]["fraction"] == 1
    assert r["status"].startswith("Change 2014-02-20 to 2026-09-24: 100% of the pixels")


scenario("detect_fails", r"""
  route('/api/wayback/changes', CHANGES);
  IMAGE_FAIL = true;
  var k = makeCtx();
  var H = window.SDAImageHistory;
  H.init(k); H.setEnabled(true); await settle();
  var info = await H.detectChange();
  return { info: info, count: k.viewer.entities.values.length,
           status: byClass(k.mount, 'ih-status')[0].textContent };
""")


def test_detect_change_failure_is_a_sentence(ran):
    r = value(ran, "detect_fails")
    assert r["info"] is None and r["count"] == 0
    assert r["status"].startswith("Could not read the imagery tiles for change detection")


scenario("server_down", r"""
  route('/api/wayback/changes', {}, 503);
  var k = makeCtx();
  var H = window.SDAImageHistory;
  H.init(k); H.setEnabled(true); await settle();
  var said = byClass(k.mount, 'ih-status')[0].textContent;
  route('/api/wayback/changes',
        { changes: [], error: 'Esri World Imagery Wayback did not answer.' });
  await H.refreshChanges();
  return { said: said, said2: byClass(k.mount, 'ih-status')[0].textContent,
           frames: H.frameIndex() };
""")


def test_unreachable_history_is_a_sentence(ran):
    r = value(ran, "server_down")
    assert r["said"] == "The imagery history service did not answer; try again in a minute."
    assert r["said2"] == "Esri World Imagery Wayback did not answer."
    assert r["frames"] == -1


scenario("static_build", r"""
  var k = makeCtx({ isStatic: true });
  var H = window.SDAImageHistory;
  H.init(k); H.setEnabled(true); await settle();
  H.setKind('wayback'); await settle();
  return { requests: REQUESTS.length, kind: H.kind(),
           status: byClass(k.mount, 'ih-status')[0].textContent };
""")


def test_static_build_uses_sentinel2_and_says_why(ran):
    r = value(ran, "static_build")
    assert r["requests"] == 0
    assert r["kind"] == "wayback"
    assert "needs the live server" in r["status"]


scenario("switch_and_off", r"""
  var k = makeCtx({ isStatic: true });
  var H = window.SDAImageHistory;
  H.init(k); H.setEnabled(true);
  var label = H.frameLabel();
  var layersOn = k.viewer.imageryLayers.list.length;
  H.setEnabled(false);
  return { label: label, layersOn: layersOn, layersOff: k.viewer.imageryLayers.list.length,
           tag: byClass(k.viewer.container, 'ih-tag').length };
""")


def test_sentinel2_starts_newest_and_off_cleans_up(ran):
    r = value(ran, "switch_and_off")
    assert r["label"] == "2025" and r["layersOn"] == 2
    assert r["layersOff"] == 1 and r["tag"] == 0


# ---------------------------------------------------------------- imagery date readout (P7)

READOUT_PRELUDE = r"""
  var span = new El('span'); span.id = 'imagery-date'; document.body.appendChild(span);
  var CARDS = [];
  function esriCtx() {
    var k = makeCtx();
    k.viewer.imageryLayers.list.push(new ImageryLayer(new UrlTemplateImageryProvider({
      url: 'https://services.arcgisonline.com/arcgis/rest/services/World_Imagery/MapServer/' +
        'tile/{z}/{y}/{x}', maximumLevel: 19 })));
    k.showInfoCard = function (c) { CARDS.push(c); };
    return k;
  }
  var KANO_DATE = { date: '2026-01-12', resolution_m: 0.34, source: 'Vantor',
    name: 'Vivid Mosaic Metro', accuracy_m: 8.47, release: null, release_date: null,
    cell: { lat: 12.005, lon: 8.585, deg: 0.01 }, attribution: 'Esri' };
"""

scenario("readout", READOUT_PRELUDE + r"""
  route('/api/imagery/date', KANO_DATE);
  var k = esriCtx();
  var H = window.SDAImageHistory;
  H.init(k);
  await settle(); await new Promise(function (r) { setTimeout(r, 80); }); await settle();
  var text = span.textContent, shown = span.style.display;
  var url = REQUESTS.filter(function (u) { return u.indexOf('/api/imagery/date') === 0; });
  span.fire('click');
  // the same cell again is answered from the module's cache
  await H.updateReadout();
  var url2 = REQUESTS.filter(function (u) { return u.indexOf('/api/imagery/date') === 0; });
  // high above the ground (zoom under 10) the readout hides
  setCamera(k.viewer, 8.5872, 12.0095, 3000000);
  await H.updateReadout();
  var high = span.style.display;
  H.init(esriCtx());  // a fresh module, the old one cleaned up
  return { text: text, shown: shown, url: url, calls: url2.length, high: high,
           card: CARDS[0] && CARDS[0].name, type: CARDS[0] && CARDS[0].type,
           rows: CARDS[0] && CARDS[0].rows };
""")


def test_imagery_date_readout(ran):
    r = value(ran, "readout")
    assert r["text"] == "Imagery 2026-01-12, 0.34 m, Vantor" and r["shown"] == ""
    assert r["url"] == ["/api/imagery/date?lat=12.00950&lon=8.58720&zoom=16"]
    assert r["calls"] == 1
    assert r["high"] == "none"
    assert r["card"] == "Imagery capture" and r["type"] == "imagery-date"
    assert ["CAPTURED", "2026-01-12"] in r["rows"] and ["PROVIDER", "Vantor"] in r["rows"]
    assert ["ACCURACY", "8.5 m"] in r["rows"]


scenario("readout_wayback_frame", READOUT_PRELUDE + r"""
  route('/api/wayback/changes', CHANGES);
  route('/api/imagery/date', { date: '2013-02-04', resolution_m: 0.5, source: 'CNES/Airbus DS',
    release: 48925, release_date: '2024-01-10' });
  var k = esriCtx();
  var H = window.SDAImageHistory;
  H.init(k); H.setEnabled(true); await settle();
  H.showFrame(1);
  await H.updateReadout();
  var dated = REQUESTS.filter(function (u) { return u.indexOf('/api/imagery/date') === 0; });
  var wb = span.textContent;
  H.setKind('s2'); await settle(); H.showFrame(4); await H.updateReadout();
  var s2 = span.textContent;
  return { wb: wb, last: dated[dated.length - 1], s2: s2 };
""")


def test_readout_follows_the_shown_frame(ran):
    r = value(ran, "readout_wayback_frame")
    assert r["wb"] == "Imagery 2013-02-04, 0.5 m, CNES/Airbus DS (Wayback 2024-01-10)"
    assert r["last"].endswith("&release=48925")
    assert r["s2"] == "Imagery Sentinel-2 cloudless 2020, 10 m, EOX"


scenario("readout_quiet_cases", READOUT_PRELUDE + r"""
  var H = window.SDAImageHistory;
  // no Esri imagery under the view (only the base layer): nothing to date
  var plain = makeCtx(); H.init(plain); await H.updateReadout();
  var none = [span.style.display, REQUESTS.length];
  // the server is down: a short sentence, never stale text
  route('/api/imagery/date', {}, 503);
  var k = esriCtx(); H.init(k); await H.updateReadout();
  var down = span.textContent;
  // Google 3D tiles hide the globe surface: the readout hides too
  k.viewer.scene.globe.show = false; await H.updateReadout();
  return { none: none, down: down, hidden: span.style.display,
           fmt: [H.formatImageryDate({ resolution_m: 15, source: 'Earthstar Geographics' }),
                 H.formatImageryDate({ error: 'x' }), H.formatImageryDate({}),
                 H.formatImageryDate({ message: 'none', release_date: '2014-02-20' }),
                 H.zoomForView(465, 12, 1600), H.zoomForView(2e7, 0, 1400)] };
""")


def test_readout_quiet_cases(ran):
    r = value(ran, "readout_quiet_cases")
    assert r["none"] == ["none", 0]
    assert r["down"] == "Imagery date unknown"
    assert r["hidden"] == "none"
    assert r["fmt"] == ["Imagery undated, 15 m, Earthstar Geographics", "Imagery date unknown",
                        "", "Imagery date not recorded (Wayback 2014-02-20)", 18, 3]


scenario("readout_near_my_location", READOUT_PRELUDE + r"""
  route('/api/imagery/date', KANO_DATE);
  window.SDAMyLocation = { current: function () { return { lat: 12.03, lon: 8.55,
    source: 'browser' }; } };
  var k = esriCtx();
  var H = window.SDAImageHistory;
  H.init(k);
  await settle(); await new Promise(function (r) { setTimeout(r, 80); }); await settle();
  var near = REQUESTS.filter(function (u) { return u.indexOf('/api/imagery/date') === 0; }).length;
  var text = span.textContent;
  // far from the shown position the readout asks as usual
  window.SDAMyLocation = { current: function () { return { lat: 40.0, lon: -3.7,
    source: 'browser' }; } };
  await H.updateReadout();
  var far = REQUESTS.filter(function (u) { return u.indexOf('/api/imagery/date') === 0; }).length;
  delete window.SDAMyLocation;
  return { near: near, text: text, far: far };
""")


def test_imagery_date_not_asked_near_my_location(ran):
    r = value(ran, "readout_near_my_location")
    assert r["near"] == 0
    assert r["text"] == "Imagery date not looked up near your location"
    assert r["far"] == 1
