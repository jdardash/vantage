# ruff: noqa: E501  (embedded JavaScript)
"""Tests for the movie maker and high-resolution capture module (static/js/capture.js).

Runs under Node's `vm` with the DOM stub and fake Cesium from tests/globe_vm.py, plus a
fake 2D canvas that records what is drawn, a byte-holding Blob, a fake MediaRecorder that
emits a minimal WebM, and a scene whose requestRender "draws" on the next tick: the canvas
takes the size viewer.resolutionScale asks for (as Cesium's resize does) and postRender
fires, so the capture sees what it would see in a browser.
"""

from __future__ import annotations

from pathlib import Path

import pytest

from tests.globe_vm import JS_DIR, NODE, run_scenarios, value

MODULE = JS_DIR / "capture.js"
PAGE = Path(__file__).resolve().parent.parent / "src" / "sda" / "templates" / "worldview.html"
needs_node = pytest.mark.skipif(NODE is None, reason="node is not installed")

EXTRA = r"""
var NOW = Date.UTC(2026, 10, 23, 10, 15, 0);
var OPS = [];
var NO2D = false;
var realCreate = document.createElement;
function concatParts(parts) {
  var arrs = [];
  (parts || []).forEach(function (p) {
    if (p instanceof Blob) arrs.push(p._bytes);
    else if (p instanceof Uint8Array) arrs.push(p);
    else if (typeof p === 'string') arrs.push(new Uint8Array(p.split('').map(function (c) {
      return c.charCodeAt(0) & 255; })));
  });
  var n = 0; arrs.forEach(function (a) { n += a.length; });
  var out = new Uint8Array(n); var at = 0;
  arrs.forEach(function (a) { out.set(a, at); at += a.length; });
  return out;
}
function Blob(parts, opts) { this._bytes = concatParts(parts); this.size = this._bytes.length;
  this.type = (opts && opts.type) || ''; }
Blob.prototype.slice = function (a, b) {
  var x = new Blob([]); x._bytes = this._bytes.slice(a, b); x.size = x._bytes.length;
  x.type = this.type; return x; };
Blob.prototype.arrayBuffer = function () {
  var c = this._bytes.slice(); return Promise.resolve(c.buffer); };
this.Blob = Blob;
var DOWNLOADS = [];
this.URL = { createObjectURL: function (b) { return 'blob:test/' + b.size; },
  revokeObjectURL: function () {} };
El.prototype.click = function () {
  if (this.tagName === 'A') DOWNLOADS.push({ href: this.href, name: this.download,
    inBody: document.body.contains(this) });
};
var STREAMS = [];
document.createElement = function (tag) {
  var e = realCreate.call(document, tag);
  if (String(tag).toLowerCase() === 'canvas') {
    e.getContext = function () {
      if (NO2D) return null;
      return { font: '', fillStyle: '', textBaseline: '',
        measureText: function (t) { return { width: String(t).length * 7 }; },
        fillText: function (t, x, y) { OPS.push(['text', String(t), x, y, this.font]); },
        fillRect: function (x, y, w, h) { OPS.push(['rect', x, y, w, h, this.fillStyle]); },
        drawImage: function (img) { OPS.push(['image', img.width, img.height,
          arguments.length]); } };
    };
    e.toBlob = function (cb, type) { var b = new Blob(['PNGDATA']); b.type = type;
      setTimeout(function () { cb(b); }, 0); };
    e.captureStream = function (fps) { var s = { fps: fps, canvas: e }; STREAMS.push(s);
      return s; };
  }
  return e;
};
var STORE = {};
this.localStorage = {
  getItem: function (k) { return k in STORE ? STORE[k] : null; },
  setItem: function (k, v) { STORE[k] = String(v); }
};

// A minimal MediaRecorder WebM: EBML header, unknown-size Segment, Info with
// TimecodeScale and MuxingApp, then a Cluster.
function webmHead() {
  return new Uint8Array([
    0x1a, 0x45, 0xdf, 0xa3, 0x84, 0x42, 0x82, 0x81, 0x77,
    0x18, 0x53, 0x80, 0x67, 0x01, 0xff, 0xff, 0xff, 0xff, 0xff, 0xff, 0xff,
    0x15, 0x49, 0xa9, 0x66, 0x8c,
      0x2a, 0xd7, 0xb1, 0x83, 0x0f, 0x42, 0x40,
      0x4d, 0x80, 0x82, 0x43, 0x68,
    0x1f, 0x43, 0xb6, 0x75, 0x01, 0xff, 0xff, 0xff, 0xff, 0xff, 0xff, 0xff,
    0xe7, 0x81, 0x00, 0xa3, 0x83, 0x81, 0x00, 0x00
  ]);
}
var RECORDERS = [];
var SUPPORTED = { 'video/webm;codecs=vp9': true, 'video/webm;codecs=vp8': true,
  'video/webm': true };
function MediaRecorder(stream, opts) {
  this.stream = stream; this.opts = opts; this.state = 'inactive'; RECORDERS.push(this);
}
MediaRecorder.isTypeSupported = function (t) { return !!SUPPORTED[t]; };
var DEAD = 0;   // recorders made "before the encoder is ready" never emit data
MediaRecorder.prototype.start = function (slice) { this.state = 'recording'; this.slice = slice;
  if (DEAD > 0) { DEAD--; this.dead = true; return; }
  this.ondataavailable({ data: new Blob([webmHead()]) }); };
MediaRecorder.prototype.stop = function () {
  var self = this; this.state = 'inactive';
  setTimeout(function () { self.ondataavailable({ data: new Blob(self.dead ? []
    : [new Uint8Array([1, 2, 3])]) });
    self.onstop(); }, 0);
};
this.MediaRecorder = MediaRecorder;

function wait(ms) { return new Promise(function (r) { setTimeout(r, ms); }); }

// The real page has the credits; a page without them saves nothing (below).
window.SDACredits = { barred: function () { return ''; } };
// A viewer whose renders resize the canvas like Cesium and raise postRender.
function page() {
  var mount = document.createElement('div');
  mount.id = 'ext-capture';
  var credit = document.createElement('div');
  credit.id = 'basemap-credit';
  credit.textContent = 'Imagery: Esri, Maxar, Earthstar Geographics';
  document.body.appendChild(credit);
  document.body.appendChild(mount);
  var v = makeViewer();
  v.resolutionScale = 1.25;
  var BASE = [1280, 720];
  v.canvas.width = 1600; v.canvas.height = 900;
  v.canvas.clientWidth = 1280; v.canvas.clientHeight = 720;
  v.scene.globe.maximumScreenSpaceError = 2;
  v.scene.globe.tilesLoaded = true;
  v.scene.requestRenderMode = true;
  var tileset = { maximumScreenSpaceError: 16, tilesLoaded: true, show: true };
  v.scene.primitives.add(tileset);
  v.seen = [];
  v.scene.requestRender = function () {
    var sc = this;
    setTimeout(function () {
      v.canvas.width = Math.round(BASE[0] * v.resolutionScale);
      v.canvas.height = Math.round(BASE[1] * v.resolutionScale);
      v.seen.push({ scale: v.resolutionScale, globeSse: sc.globe.maximumScreenSpaceError,
        setSse: tileset.maximumScreenSpaceError, width: v.canvas.width });
      sc.postRender.raiseEvent(sc);
    }, 0);
  };
  return { mount: mount, viewer: v, tileset: tileset };
}
function start() {
  var p = page();
  SDACapture._setClock(function () { return NOW; });
  p.ok = SDACapture.init({ viewer: p.viewer, mount: p.mount,
    simNow: function () { return new Date(NOW); } });
  return p;
}
"""

SCENARIOS = {
    "names": r"""
return {
  north: SDACapture.fileName('2026-11-23T10:15:00Z', 12.00214, 8.51672),
  south: SDACapture.fileName('2026-11-23T10:15:00.500Z', -33.8688, -151.2093, 'webm'),
  wrap: SDACapture.fileName('2026-01-02T03:04:05Z', 0, 190),
  zero: SDACapture.fileName(new Date(NOW), -0.00001, 0),
  bad: SDACapture.fileName('nonsense', NaN, undefined),
  scales: [SDACapture.clampScale(0), SDACapture.clampScale(3), SDACapture.clampScale('4'),
    SDACapture.clampScale(9)],
  secs: [SDACapture.clampSeconds(500), SDACapture.clampSeconds(0), SDACapture.clampSeconds(7.4),
    SDACapture.clampSeconds('x')],
  fit: SDACapture.fitScale(1600, 900, 4, 4096, 4096),
  fitOk: SDACapture.fitScale(1600, 900, 4, 16384, 16384),
  cover: SDACapture.coverRect(1600, 1000, 1920, 1080),
  size: [SDACapture.movieSize('screen', 1601, 901), SDACapture.movieSize('fhd', 10, 10)],
  clock: [SDACapture.formatClock(0), SDACapture.formatClock(75400), SDACapture.formatClock(NaN)],
  wrapped: SDACapture.wrapLines(function (t) { return t.length; }, 'aaa bbb ccc ddd eee', 7, 2)
};
""",
    "image": r"""
var p = start();
var out = { ok: p.ok };
var blob = await SDACapture.saveImage(4);
out.seen = p.viewer.seen;
out.after = { scale: p.viewer.resolutionScale,
  globeSse: p.viewer.scene.globe.maximumScreenSpaceError,
  setSse: p.tileset.maximumScreenSpaceError };
out.saved = SDACapture.state().lastSaved;
out.downloads = DOWNLOADS;
out.blobType = blob.type;
out.credit = OPS.filter(function (o) { return o[0] === 'text'; }).map(function (o) {
  return [o[1], o[3], o[4]]; });
out.status = byClass(p.mount, 'sdacapture-status')[0].textContent;
out.busy = SDACapture.state().busy;
return out;
""",
    "image_fail": r"""
var p = start();
NO2D = true;
var err = null;
try { await SDACapture.saveImage(2); } catch (e) { err = e.message; }
NO2D = false;
return { err: err, scale: p.viewer.resolutionScale,
  globeSse: p.viewer.scene.globe.maximumScreenSpaceError, busy: SDACapture.state().busy,
  status: byClass(p.mount, 'sdacapture-status')[0].textContent,
  again: (await SDACapture.saveImage(1, { download: false })).size > 0 };
""",
    "image_capped": r"""
Cesium.ContextLimits = { maximumViewportWidth: 4096, maximumViewportHeight: 4096,
  maximumRenderbufferSize: 4096 };
var p = start();
await SDACapture.saveImage(4, { download: false });
return { saved: SDACapture.state().lastSaved, scale: p.viewer.resolutionScale,
  status: byClass(p.mount, 'sdacapture-status')[0].textContent, downloads: DOWNLOADS.length };
""",
    "image_governor": r"""
var p = start();
// visuals.js lowers the scale when the big frames are slow; the capture holds it.
var base = p.viewer.scene.requestRender;
var cut = 0;
p.viewer.scene.requestRender = function () {
  if (p.viewer.resolutionScale === 5 && cut < 2) { cut++; p.viewer.resolutionScale = 0.85; }
  base.call(this);
};
await SDACapture.saveImage(4, { download: false });
return { saved: SDACapture.state().lastSaved, cut: cut, scale: p.viewer.resolutionScale };
""",
    "image_short": r"""
var p = start();
SDACapture._setTiming({ frameMs: 20 });
var t = NOW;
SDACapture._setClock(function () { t += 5; return t; });
// A canvas that never grows (a hidden tab, a busy GPU): the file says what it is.
p.viewer.scene.requestRender = function () {
  var sc = this; setTimeout(function () { sc.postRender.raiseEvent(sc); }, 0); };
await SDACapture.saveImage(2, { download: false });
return { saved: SDACapture.state().lastSaved, scale: p.viewer.resolutionScale,
  status: byClass(p.mount, 'sdacapture-status')[0].textContent };
""",
    "credit_from_share_card": r"""
var p = start();
window.SDAPresent = { shareParts: function () {
  return { attribution: 'Imagery: Imagery: Esri, Maxar. Clouds: NASA GIBS. Data: USGS' }; } };
await SDACapture.saveImage(1, { download: false });
return OPS.filter(function (o) { return o[0] === 'text'; }).map(function (o) { return o[1]; });
""",
    "barred": r"""
var p = start();
var out = [];
window.SDACredits = { barred: function (use) { return use === 'export' ? 'Google does not allow it.' : ''; } };
await SDACapture.saveImage(1, { download: false }).catch(function (e) { out.push(e.message); });
await SDACapture.record(5, { download: false }).catch(function (e) { out.push(e.message); });
window.SDACredits = { barred: function () { return ''; } };
var pr = SDACapture.record(5, { download: false });
pr.catch(function () {});
window.SDACredits = { barred: function (use) { return use === 'export' ? 'Google does not allow it.' : ''; } };
for (var i = 0; i < 4; i++) p.viewer.scene.postRender.raiseEvent(p.viewer.scene);
out.push(byClass(p.mount, 'sdacapture-status')[0].textContent, OPS.filter(function (o) { return o[0] === 'image'; }).length);
return out;
""",
    "barred_at_the_grab": r"""
var p = start(), said = '';
p.viewer.scene.globe.tilesLoaded = false;
var saving = SDACapture.saveImage(2, { download: false }).catch(function (e) { said = e.message; });
p.viewer.scene.postRender.raiseEvent(p.viewer.scene);
window.SDACredits = { barred: function (use) { return use === 'export' ? 'Google does not allow it.' : ''; } };
p.viewer.scene.globe.tilesLoaded = true;
p.viewer.scene.postRender.raiseEvent(p.viewer.scene);
await saving;
return [said, OPS.filter(function (o) { return o[0] === 'image'; }).length, p.viewer.resolutionScale];
""",
    "recording_at_a_loss": r"""
var WORK = {};
window.SDARecover = { unsaved: function (key, read, put, save) { WORK[key] = { read: read, put: put, save: save }; } };
var p = start();
var idle = WORK.capture.read();
var pr = SDACapture.record(5, { download: false });
var busy = WORK.capture.read();
await WORK.capture.save();
var blob = await pr;
return [idle, busy, blob.size > 0, WORK.capture.read()];
""",
    "no_credits_no_picture": r"""
var p = start(), out = [];
window.SDACredits = undefined;
await SDACapture.saveImage(1, { download: false }).catch(function (e) { out.push(e.message); });
await SDACapture.record(5, { download: false }).catch(function (e) { out.push(e.message); });
window.SDACredits = {};
await SDACapture.saveImage(1, { download: false }).catch(function (e) { out.push(e.message); });
return [out.length, out.every(function (t) { return /credits did not load/.test(t); }), OPS.length];
""",
    "image_waits_for_tiles": r"""
var p = start();
p.viewer.scene.globe.tilesLoaded = false;
setTimeout(function () { p.viewer.scene.globe.tilesLoaded = true; }, 30);
await SDACapture.saveImage(2, { download: false });
var fine = p.viewer.seen.filter(function (s) { return s.scale === 2.5; });
return { frames: fine.length, fineSse: fine[0].globeSse, scale: p.viewer.resolutionScale };
""",
    "record_cap": r"""
var p = start();
var delays = [];
var realSet = window.setTimeout;
window.setTimeout = function (fn, ms) { delays.push(ms); return realSet(fn, 0 * ms + 1e9); };
var pr = SDACapture.record(500);
window.setTimeout = realSet;
var st = SDACapture.state();
var badge = document.getElementById('sda-rec-badge');
var out = { planned: st.plannedMs, cap: SDACapture.MAX_SECONDS, delays: delays,
  recording: st.recording, mime: st.mime, badgeOn: badge.has('on'),
  renderMode: p.viewer.scene.requestRenderMode, fps: STREAMS[0].fps,
  opts: RECORDERS[0].opts, slice: RECORDERS[0].slice,
  btn: buttonNamed(p.mount, 'STOP') ? 'STOP' : 'none' };
var tNow = NOW;
SDACapture._setClock(function () { return tNow; });
p.viewer.scene.postRender.raiseEvent();
tNow = NOW + 7000;
var ev = fireDoc('keydown', { key: 'Escape' });
out.prevented = !!ev.prevented;
var blob = await pr;
var saved = SDACapture.state().lastSaved;
var head = new Uint8Array(await blob.arrayBuffer());
out.after = { recording: SDACapture.state().recording, badgeOn: badge.has('on'),
  renderMode: p.viewer.scene.requestRenderMode, reason: saved.reason, name: saved.name,
  codec: saved.codec, seekable: saved.seekable, size: [saved.width, saved.height],
  duration: SDACapture.webmDurationMs(head), type: blob.type,
  download: DOWNLOADS.map(function (d) { return d.name; }),
  status: byClass(p.mount, 'sdacapture-status')[0].textContent,
  btn: buttonNamed(p.mount, 'RECORD') ? 'RECORD' : 'none' };
out.frames = OPS.filter(function (o) { return o[0] === 'image'; }).length;
return out;
""",
    "record_timer": r"""
var p = start();
var t = NOW;
SDACapture._setClock(function () { return t; });
var pr = SDACapture.record(0.004, 60, { download: false });
t = NOW + 4000;
var blob = await pr;
return { reason: SDACapture.state().lastSaved.reason, ms: SDACapture.state().lastSaved.ms,
  size: blob.size > 0, downloads: DOWNLOADS.length };
""",
    "record_warmup": r"""
var p = start();
SDACapture._setTiming({ restartMs: 1 });
DEAD = 2;
var pr = SDACapture.record(3, 30, { download: false });
var out = { badge: document.getElementById('sda-rec-badge').textContent };
await wait(30);
out.recorders = RECORDERS.length;
out.stopped = RECORDERS.slice(0, 2).map(function (x) { return [x.dead, x.state]; });
SDACapture.stop();
var blob = await pr;
out.size = blob.size;
out.saved = SDACapture.state().lastSaved.reason;
// An encoder that never starts gives a sentence, not a hang.
SDACapture._setTiming({ startMs: 0 });
DEAD = 99;
try { await SDACapture.record(3, 30, { download: false }); } catch (e) { out.never = e.message; }
out.status = byClass(p.mount, 'sdacapture-status')[0].textContent;
out.after = SDACapture.state().recording;
return out;
""",
    "codec": r"""
var pick = SDACapture.pickMimeType;
var out = {
  all: pick(function () { return true; }),
  noVp9: pick(function (t) { return t.indexOf('vp9') < 0; }),
  plain: pick(function (t) { return t === 'video/webm'; }),
  none: pick(function () { return false; }),
  throws: pick(function () { throw new Error('x'); }),
  missing: pick(null),
  order: SDACapture.MIME_ORDER
};
var p = start();
delete SUPPORTED['video/webm;codecs=vp9'];
var pr = SDACapture.record(5, 30, { download: false });
out.used = [SDACapture.state().mime, RECORDERS[0].opts.mimeType];
SDACapture.stop();
await pr;
out.codec = SDACapture.state().lastSaved.codec;
SUPPORTED = {};
try { await SDACapture.record(5); } catch (e) { out.noWebm = e.message; }
window.MediaRecorder = undefined;
try { await SDACapture.record(5); } catch (e) { out.noRecorder = e.message; }
return out;
""",
    "webm": r"""
var head = webmHead();
var patched = SDACapture.webmWithDuration(head, 7500);
var again = SDACapture.webmWithDuration(patched, 9000);
var seek = new Uint8Array([0x1a, 0x45, 0xdf, 0xa3, 0x80, 0x18, 0x53, 0x80, 0x67, 0xff,
  0x11, 0x4d, 0x9b, 0x74, 0x80, 0x15, 0x49, 0xa9, 0x66, 0x80]);
var tail = Array.prototype.slice.call(patched, patched.length - 20);
var origTail = Array.prototype.slice.call(head, head.length - 20);
return { before: SDACapture.webmDurationMs(head), after: SDACapture.webmDurationMs(patched),
  grew: patched.length - head.length, again: SDACapture.webmDurationMs(again),
  sameLen: again.length === patched.length,
  tailKept: JSON.stringify(tail) === JSON.stringify(origTail),
  seekHead: SDACapture.webmWithDuration(seek, 1000), junk: SDACapture.webmWithDuration(
    new Uint8Array([1, 2, 3]), 1000), zero: SDACapture.webmWithDuration(head, 0) };
""",
    "tour": r"""
var p = start();
SDACapture._setTiming({ tourPollMs: 1 });
var tour = { running: false, cycle: 0, starts: 0, stops: 0,
  start: function () { this.running = true; this.starts++; return true; },
  stop: function () { this.running = false; this.stops++; return true; },
  isRunning: function () { return this.running; },
  state: function () { return { running: this.running, cycle: this.cycle }; } };
window.SDATour = tour;
var cap = document.createElement('div');
cap.id = 'sda-tour-caption';
cap.className = 'on';
[['sdatour-kicker', 'LIVE TOUR'], ['sdatour-title', 'International Space Station'],
 ['sdatour-line', '408 km up'], ['sdatour-source', 'CelesTrak']].forEach(function (r) {
  var d = document.createElement('div'); d.className = r[0]; d.textContent = r[1];
  cap.appendChild(d); });
document.body.appendChild(cap);
var pr = SDACapture.recordTour({ download: false });
var out = { starts: tour.starts, planned: SDACapture.state().plannedMs };
p.viewer.scene.postRender.raiseEvent();
out.caption = OPS.filter(function (o) { return o[0] === 'text' &&
  o[1] === 'International Space Station'; }).length;
await wait(5);
out.still = SDACapture.state().recording;
tour.cycle = 1;
await pr;
out.reason = SDACapture.state().lastSaved.reason;
out.tourStops = tour.stops;
// A tour stopped by input ends the recording too.
tour.cycle = 0; tour.running = false;
var pr2 = SDACapture.recordTour({ download: false });
await wait(5);
tour.running = false;
await pr2;
out.reason2 = SDACapture.state().lastSaved.reason;
window.SDATour = undefined;
try { await SDACapture.recordTour(); } catch (e) { out.noTour = e.message; }
return out;
""",
    "panel": r"""
var p = start();
var root = p.mount.children[0];
var sels = byTag(root, 'SELECT');
var out = { ok: p.ok, title: byTag(root, 'H3')[0].textContent, collapsed: root.has('collapsed'),
  buttons: byTag(root, 'BUTTON').map(function (b) { return b.textContent; }),
  scales: byTag(sels[0], 'OPTION').map(function (o) { return o.textContent; }),
  scale: sels[0].value, status: byClass(root, 'sdacapture-status')[0].textContent };
sels[0].value = '4'; sels[0].fire('change');
var secs = byTag(root, 'INPUT')[0];
secs.value = '999'; secs.fire('change');
out.secsClamped = secs.value;
out.saved = JSON.parse(STORE['sda.capture.v1']);
out.noMount = SDACapture.init({ viewer: p.viewer });
return out;
""",
}


@pytest.fixture(scope="module")
def ran(tmp_path_factory):
    return run_scenarios(tmp_path_factory.mktemp("capture"), ["capture.js"], SCENARIOS,
                         extra_prelude=EXTRA)


pytestmark = needs_node


def test_file_name(ran):
    r = value(ran, "names")
    assert r["north"] == "vantage-20261123T101500Z-12.0021N-8.5167E.png"
    assert r["south"] == "vantage-20261123T101500Z-33.8688S-151.2093W.webm"
    assert r["wrap"] == "vantage-20260102T030405Z-0.0000N-170.0000W.png"
    assert r["zero"] == "vantage-20261123T101500Z-0.0000N-0.0000E.png"
    assert r["bad"] == "vantage-unknown-time-x-x.png"
    assert r["scales"] == [1, 2, 4, 4]
    assert r["secs"] == [120, 15, 7, 15]
    assert r["fit"] == {"scale": 2.56, "capped": True}
    assert r["fitOk"] == {"scale": 4, "capped": False}
    assert r["cover"] == {"sx": 0, "sy": 50, "sw": 1600, "sh": 900}
    assert r["size"] == [{"w": 1600, "h": 900}, {"w": 1920, "h": 1080}]
    assert r["clock"] == ["0:00", "1:15", "0:00"]
    assert r["wrapped"] == ["aaa bbb", "ccc ..."]


def test_scale_restored_after_capture(ran):
    r = value(ran, "image")
    assert r["ok"] is True
    # One render at 4x the page's own 1.25, with tiles asked four times finer.
    hi = [s for s in r["seen"] if s["scale"] == 5]
    assert hi and hi[0]["width"] == 6400
    assert hi[0]["globeSse"] == 0.5 and hi[0]["setSse"] == 4
    # Every setting back where it was, and the globe asked to draw again.
    assert r["after"] == {"scale": 1.25, "globeSse": 2, "setSse": 16}
    assert r["seen"][-1]["scale"] == 1.25
    assert r["busy"] is False
    assert r["saved"]["width"] == 6400 and r["saved"]["height"] == 3600
    assert r["saved"]["name"] == "vantage-20261123T101500Z-0.0000N-0.0000E.png"
    assert r["downloads"] == [{"href": "blob:test/7", "name": r["saved"]["name"], "inBody": True}]
    assert r["blobType"] == "image/png"
    # Credits along the bottom edge, in type scaled with the image.
    texts = [t for t in r["credit"] if "Esri, Maxar" in t[0]]
    assert texts and texts[0][1] > 3400 and texts[0][2] == "48px monospace"
    assert texts[0][0].startswith("VANTAGE 2026-11-23 10:15 UTC Imagery: Esri")
    assert r["status"] == f"Saved {r['saved']['name']} (6400 x 3600)."


def test_scale_restored_when_capture_fails(ran):
    r = value(ran, "image_fail")
    assert r["err"] == "2D canvas is not available"
    assert r["scale"] == 1.25 and r["globeSse"] == 2 and r["busy"] is False
    assert r["status"] == "Image failed: 2D canvas is not available"
    assert r["again"] is True


def test_scale_lowered_to_what_the_gpu_draws(ran):
    r = value(ran, "image_capped")
    assert r["saved"]["scale"] == 2.56 and r["saved"]["width"] == 4096
    assert r["scale"] == 1.25 and r["downloads"] == 0
    assert r["status"].endswith(
        "4x is over this graphics card's 4096 px limit, so it was saved at 2.56x.")


def test_scale_held_against_the_frame_rate_governor(ran):
    r = value(ran, "image_governor")
    assert r["cut"] >= 1
    assert r["saved"]["width"] == 6400 and r["saved"]["scale"] == 4
    assert r["scale"] == 1.25


def test_image_that_never_grew_says_so(ran):
    r = value(ran, "image_short")
    assert r["saved"]["width"] == 1600 and r["saved"]["scale"] == 1
    assert r["scale"] == 1.25
    assert r["status"].endswith("; the globe did not draw at 2x in 0 s, so this is 1x.")


def test_credits_come_from_the_share_card(ran):
    texts = value(ran, "credit_from_share_card")
    assert texts == ["VANTAGE 2026-11-23 10:15 UTC Imagery: Esri, Maxar. Clouds: NASA GIBS. "
                     "Data: USGS"]


def test_image_waits_for_finer_tiles(ran):
    r = value(ran, "image_waits_for_tiles")
    assert r["frames"] >= 2
    assert r["fineSse"] == 1
    assert r["scale"] == 1.25


def test_record_caps_at_120s(ran):
    r = value(ran, "record_cap")
    assert r["cap"] == 120 and r["planned"] == 120000
    assert 120000 in r["delays"]
    assert r["recording"] is True and r["badgeOn"] is True and r["btn"] == "STOP"
    assert r["mime"] == "video/webm;codecs=vp9" and r["fps"] == 30 and r["slice"] == 1000
    assert r["opts"]["mimeType"] == "video/webm;codecs=vp9"
    assert r["opts"]["videoBitsPerSecond"] == 8640000
    assert r["renderMode"] is False  # every frame while recording
    assert r["prevented"] is True
    a = r["after"]
    assert a["recording"] is False and a["badgeOn"] is False and a["btn"] == "RECORD"
    assert a["renderMode"] is True and a["reason"] == "esc"
    assert a["name"] == "vantage-20261123T101500Z-0.0000N-0.0000E.webm"
    assert a["download"] == [a["name"]] and a["type"] == "video/webm"
    assert a["codec"] == "WebM VP9" and a["seekable"] is True and a["size"] == [1600, 900]
    assert a["duration"] == 7000
    assert a["status"].endswith("stopped with Esc.")
    assert r["frames"] >= 2


def test_record_stops_on_its_timer(ran):
    r = value(ran, "record_timer")
    assert r["reason"] == "time" and r["ms"] == 4000
    assert r["size"] is True and r["downloads"] == 0


def test_record_replaces_a_recorder_that_never_starts(ran):
    r = value(ran, "record_warmup")
    assert r["badge"].startswith("REC starting")
    assert r["recorders"] == 3
    assert r["stopped"] == [[True, "inactive"], [True, "inactive"]]
    assert r["size"] > 0 and r["saved"] == "api"
    assert r["never"] == "the browser's video encoder did not start; try again"
    assert r["status"] == "Recording failed: the browser's video encoder did not start; try again"
    assert r["after"] is False


def test_codec_fallback(ran):
    r = value(ran, "codec")
    assert r["all"] == "video/webm;codecs=vp9"
    assert r["noVp9"] == "video/webm;codecs=vp8"
    assert r["plain"] == "video/webm"
    assert r["none"] == "" and r["throws"] == "" and r["missing"] == ""
    assert r["used"] == ["video/webm;codecs=vp8", "video/webm;codecs=vp8"]
    assert r["codec"] == "WebM VP8"
    assert r["noWebm"] == "This browser records no WebM video."
    assert r["noRecorder"].startswith("This browser cannot record video")


def test_webm_duration_written(ran):
    r = value(ran, "webm")
    assert r["before"] is None and r["after"] == 7500 and r["grew"] == 11
    assert r["again"] == 9000 and r["sameLen"] is True and r["tailKept"] is True
    assert r["seekHead"] is None and r["junk"] is None and r["zero"] is None


def test_record_tour(ran):
    r = value(ran, "tour")
    assert r["starts"] == 1 and r["planned"] == 120000
    assert r["caption"] >= 1  # the DOM caption is burnt into the frames
    assert r["still"] is True
    assert r["reason"] == "tour looped" and r["tourStops"] == 1
    assert r["reason2"] == "tour ended"
    assert r["noTour"] == "The tour is not loaded on this page."


def test_panel(ran):
    r = value(ran, "panel")
    assert r["ok"] is True and r["title"] == "Movie and print" and r["collapsed"] is True
    assert r["buttons"] == ["SAVE IMAGE", "RECORD", "RECORD TOUR"]
    assert r["scales"] == ["1x screen", "2x screen", "4x screen"] and r["scale"] == "2"
    assert r["status"].startswith("Images up to 4x the screen. Movies in WebM VP9")
    assert r["secsClamped"] == "120"
    assert r["saved"] == {"scale": 4, "seconds": 120, "fps": 30, "size": "screen"}
    assert r["noMount"] is False


def test_page_wires_the_module():
    page = PAGE.read_text(encoding="utf-8")
    assert page.count('<div id="ext-capture"></div>') == 1
    assert "{ global: 'SDACapture', mount: 'ext-capture' }" in page
    assert '<script src="static/js/capture.js"></script>' in page
    text = MODULE.read_text(encoding="utf-8")
    assert not [ch for ch in text if ord(ch) > 126]


def test_google_imagery_is_not_saved_or_filmed(ran):
    """Refused at the start, and a recording stops when the tiles come on under it."""
    said = "Google does not allow it."
    assert value(ran, "barred") == [said, said, "Finishing the movie...", 1]


def test_google_coming_on_while_the_finer_tiles_load_is_caught_at_the_grab(ran):
    assert value(ran, "barred_at_the_grab") == ["Google does not allow it.", 0, 1.25]  # and the scale is put back


def test_without_the_credits_nothing_is_saved_or_filmed(ran):
    assert value(ran, "no_credits_no_picture") == [3, True, 0]


def test_a_recording_is_told_to_recover_and_can_be_saved_first(ran):
    assert value(ran, "recording_at_a_loss") == [None, {"what": "the recording"}, True, None]
