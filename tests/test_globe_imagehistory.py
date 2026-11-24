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
