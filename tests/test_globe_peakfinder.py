"""Tests for the peaks-in-view globe module (static/js/peakfinder.js).

Runs under Node's `vm` with the DOM stub and fake Cesium from tests/globe_vm.py, a
fake terrain sampler and a fake /api/peaks/visible. The terrain is flat at sea level
except a ridge 2,000 m high from 5.6 to 6.7 km east of the observer at (0, 0), so a
summit 20 km east stands behind it and a summit 20 km north is in the open.
"""

from __future__ import annotations

import pytest

from tests.globe_vm import NODE, run_scenarios, value

needs_node = pytest.mark.skipif(NODE is None, reason="node is not installed")

EXTRA = r"""
Cesium.Cartographic.fromDegrees = function (lon, lat, h) {
  return { longitude: lon * Math.PI / 180, latitude: lat * Math.PI / 180, height: h || 0 };
};
function EllipsoidTerrainProvider() {}
Cesium.EllipsoidTerrainProvider = EllipsoidTerrainProvider;
var SAMPLED = [];
var TERRAIN_FAILS = false;
function ground(lonDeg, latDeg) {
  return (lonDeg > 0.05 && lonDeg < 0.06 && Math.abs(latDeg) < 0.05) ? 2000 : 0;
}
Cesium.sampleTerrain = function (provider, level, cartos) {
  SAMPLED.push({ level: level, n: cartos.length });
  if (TERRAIN_FAILS) return Promise.reject(new Error('tiles refused'));
  cartos.forEach(function (c) {
    c.height = ground(c.longitude * 180 / Math.PI, c.latitude * 180 / Math.PI);
  });
  return Promise.resolve(cartos);
};
var CARDS = [];
var INTEL = [];
var v = makeViewer();
var ctx = { viewer: v, mount: new El('div'), api: '',
  showInfoCard: function (c) { CARDS.push(c); },
  addIntelItem: function (t) { INTEL.push(t); } };
var KM20 = 20000 / 6371008.8 * 180 / Math.PI;
var CANDIDATES = {
  observer: { lat: 0, lon: 0, elev_m: 2 }, radius_km: 100, min_prom_m: 100, refraction_k: 0.13,
  count: 2, total: 2, capped: false, skipped_no_height: 0, attribution: 'test', note: 'test',
  candidates: [
    { id: 1, name: 'Behind Ridge', lat: 0, lon: KM20, elev_m: 1000, prom_m: 900, country: 'XX',
      region: '', distance_km: 20, bearing_deg: 90, elev_angle_deg: 2.85 },
    { id: 2, name: 'Open North', lat: KM20, lon: 0, elev_m: 1000, prom_m: 500, country: 'XX',
      region: 'North', distance_km: 20, bearing_deg: 0, elev_angle_deg: 2.85 }
  ]
};
route('/api/peaks/visible', CANDIDATES);
function prop(p) { return p && typeof p.getValue === 'function' ? p.getValue() : p; }
function entities() { return v.dataSources.list[0].entities.values; }
function stripLabels() {
  var s = SDAPeakFinder._module().labels;
  return byClass(s, 'pkf-lbl').map(function (b) { return b.textContent; });
}
"""

SCENARIOS: dict[str, str] = {
    "pure_line_of_sight": r"""
        var L = SDAPeakFinder;
        var fr = L.rayFractions(L.SAMPLES_PER_RAY);
        var flat = fr.map(function (f) { return { d: 20000 * f, h: 0 }; });
        var ridge = fr.map(function (f) {
          var d = 20000 * f; return { d: d, h: d > 5600 && d < 6700 ? 2000 : 0 };
        });
        var open = L.lineOfSight(2, 20000, 1000, flat);
        var hid = L.lineOfSight(2, 20000, 1000, ridge);
        return { open: open.visible, openClear: open.clearanceDeg, hidden: hid.visible,
          blockD: hid.blockD, n: fr.length, first: fr[0], last: fr[fr.length - 1],
          rising: fr.every(function (x, i) { return i === 0 || x > fr[i - 1]; }) };
    """,
    "clear_margin": r"""
        var L = SDAPeakFinder;
        var eye = 2;
        var target = L.angleTo(30000, 1500, eye);
        // One sample 10 km out whose angle is 0.05 deg under the target's: not enough.
        function hAt(d, ang) {
          return eye + Math.tan(ang * Math.PI / 180) * d + d * d / (2 * 6371008.8 / 0.87);
        }
        var close = L.lineOfSight(eye, 30000, 1500, [{ d: 10000, h: hAt(10000, target - 0.05) }]);
        var enough = L.lineOfSight(eye, 30000, 1500, [{ d: 10000, h: hAt(10000, target - 0.15) }]);
        // A sample on the summit's own flank is not a ridge in front of it.
        var flank = L.lineOfSight(eye, 30000, 1500, [{ d: 10000, h: 0 }, { d: 29800, h: 1490 }]);
        var none = L.lineOfSight(eye, 30000, 1500, []);
        return { close: close.visible, enough: enough.visible, flank: flank.visible,
          none: none.visible, clear: L.CLEAR_DEG };
    """,
    "angle_curvature": r"""
        return { a: SDAPeakFinder.angleTo(100000, 4000, 1000), k: SDAPeakFinder.REFRACTION_K };
    """,
    "strip_x": r"""
        var X = SDAPeakFinder.stripX;
        return { centre: X(90, 90, 120, 1200), leftEdge: X(30, 90, 120, 1200),
          rightEdge: X(150, 90, 120, 1200), outside: X(200, 90, 120, 1200),
          wrap: X(350, 10, 60, 600), wrapBack: X(20, 350, 60, 600),
          full: X(180, 0, 360, 720), fullNorth: X(0, 0, 360, 720), fullWest: X(270, 0, 360, 720) };
    """,
    "layout": r"""
        var rows = SDAPeakFinder.layoutLabels(
          [{ x: 100, w: 60 }, { x: 110, w: 60 }, { x: 120, w: 60 }, { x: 130, w: 60 },
           { x: 300, w: 60 }], 3, 4);
        return rows;
    """,
    "fit_photo": r"""
        var L = SDAPeakFinder;
        // A level camera facing 95 deg with a 40 deg field of view on a 1600 px photo.
        var W = 1600, C0 = 95, F = 800 / Math.tan(20 * Math.PI / 180), H0 = 480;
        function shot(b, e) {
          var d = (b - C0) * Math.PI / 180;
          return { bearing: b, angle: e, x: W / 2 + F * Math.tan(d),
            y: H0 - F * Math.tan(e * Math.PI / 180) / Math.cos(d) };
        }
        var a = shot(80, 2), b = shot(108, 1), m = shot(90, 3);
        var fit = L.fitPhoto(a, b, W);
        var back = L.photoXY(fit, 90, 3);
        var mirrored = L.fitPhoto({ bearing: 80, angle: 2, x: 1000, y: 400 },
                                  { bearing: 100, angle: 1, x: 200, y: 440 }, W);
        return { fit: fit, back: back, want: m, reversed: L.fitPhoto(b, a, W),
          mirrored: mirrored, same: L.fitPhoto(a, a, W),
          wrap: L.fitPhoto({ bearing: 350, angle: 0, x: 200, y: 0 },
                           { bearing: 10, angle: 0, x: 600, y: 0 }, 800) };
    """,
    "hidden_peak_not_labelled": r"""
        v.terrainProvider = {};
        SDAPeakFinder.init(ctx);
        var ok = await SDAPeakFinder.fromPoint({ lat: 0, lon: 0 });
        var st = SDAPeakFinder.state();
        var names = entities().map(function (e) { return e.name; });
        return { ok: ok, names: names, strip: stripLabels(),
          shown: st.result.peaks.map(function (p) { return p.name; }),
          hidden: st.result.hidden, eye: st.observer.eyeM,
          status: SDAPeakFinder._module().statusEl.textContent,
          url: REQUESTS.filter(function (u) { return u.indexOf('/api/peaks/visible') === 0; })[0],
          levels: SAMPLED.map(function (s) { return s.level; }),
          stripOn: SDAPeakFinder._module().strip.has('on') };
    """,
    "clicks_say_what_they_are": r"""
        v.terrainProvider = {};
        SDAPeakFinder.init(ctx);
        await SDAPeakFinder.fromPoint({ lat: 0, lon: 0 });
        var peak = entities().filter(function (e) { return e.name === 'Open North'; })[0];
        var vp = entities().filter(function (e) { return /^Viewpoint/.test(e.name); })[0];
        var rows = {};
        prop(peak.properties.detail_rows).forEach(function (r) { rows[r[0]] = r[1]; });
        var vrows = {};
        prop(vp.properties.detail_rows).forEach(function (r) { vrows[r[0]] = r[1]; });
        var lbl = byClass(SDAPeakFinder._module().labels, 'pkf-lbl')[0];
        lbl.fire('click');
        var item = byClass(SDAPeakFinder._module().list, 'pkf-item')[0];
        item.fire('click');
        return { type: prop(peak.properties.type), rows: rows, vtype: prop(vp.properties.type),
          vrows: vrows, cards: CARDS.map(function (c) { return [c.name, c.type]; }),
          label: !!peak.label, centre: SDAPeakFinder.state().centre };
    """,
    "no_catalog": r"""
        v.terrainProvider = {};
        route('/api/peaks/visible', { detail: 'x' }, 503);
        SDAPeakFinder.init(ctx);
        var ok = await SDAPeakFinder.fromPoint({ lat: 0, lon: 0 });
        return { ok: ok, status: SDAPeakFinder._module().statusEl.textContent,
          expected: SDAPeakFinder.NOT_IMPORTED, n: entities().length };
    """,
    "no_terrain": r"""
        SDAPeakFinder.init(ctx);
        var ok = await SDAPeakFinder.fromPoint({ lat: 0, lon: 0 });
        return { ok: ok, status: SDAPeakFinder._module().statusEl.textContent,
          expected: SDAPeakFinder.NO_TERRAIN, n: entities().length,
          asked: REQUESTS.length, sampled: SAMPLED.length };
    """,
    "terrain_turned_on": r"""
        var asked = 0;
        window.SDAMapTools = { setTerrain: function (on) { asked++; v.terrainProvider = {};
          return Promise.resolve(true); } };
        SDAPeakFinder.init(ctx);
        var ok = await SDAPeakFinder.fromPoint({ lat: 0, lon: 0 });
        return { ok: ok, asked: asked, shown: SDAPeakFinder.state().result.peaks.length };
    """,
    "terrain_fails": r"""
        v.terrainProvider = {};
        TERRAIN_FAILS = true;
        SDAPeakFinder.init(ctx);
        var ok = await SDAPeakFinder.fromPoint({ lat: 0, lon: 0, elev_m: 500 });
        return { ok: ok, status: SDAPeakFinder._module().statusEl.textContent,
          expected: SDAPeakFinder.TERRAIN_FAILED, n: entities().length };
    """,
    "static_build": r"""
        ctx.isStatic = true;
        v.terrainProvider = {};
        SDAPeakFinder.init(ctx);
        var ok = await SDAPeakFinder.fromPoint({ lat: 0, lon: 0 });
        return { ok: ok, status: SDAPeakFinder._module().statusEl.textContent,
          expected: SDAPeakFinder.STATIC_LINE, asked: REQUESTS.length };
    """,
    "follow_view": r"""
        v.terrainProvider = {};
        SDAPeakFinder.init(ctx);
        await SDAPeakFinder.fromPoint({ lat: 0, lon: 0 });
        v.camera.heading = 45 * Math.PI / 180;
        v.camera.frustum = { fov: 60 * Math.PI / 180, aspectRatio: 1.6 };
        SDAPeakFinder.setFollowView(true);
        var a = SDAPeakFinder.state();
        var first = { centre: a.centre, fov: a.fov };
        v.camera.heading = 300 * Math.PI / 180;
        SDAPeakFinder._module().lastFollow = 0;
        v.scene.postRender.raiseEvent();
        var b = SDAPeakFinder.state();
        SDAPeakFinder.turn(30);
        return { first: first, second: { centre: b.centre, fov: b.fov },
          turned: SDAPeakFinder.state().centre };
    """,
    "cards_are_marked": r"""
  var marked = [];
  window.SDAPhotoRule = { on: function () { return true; },
    card: function (el) { marked.push(el.className || el.id); return el; },
    own: function (x) { return x; }, mark: function (x) { return x; } };
        SDAPeakFinder.init(ctx);
        return marked;
    """,
    "photo_labels": r"""
        v.terrainProvider = {};
        SDAPeakFinder.init(ctx);
        await SDAPeakFinder.fromPoint({ lat: 0, lon: 0 });
        var mod = SDAPeakFinder._module();
        mod.photoImg.naturalWidth = 1000; mod.photoImg.naturalHeight = 600;
        var open = mod.result.peaks[0];
        // Two made-up summits either side of it pin the photo: 60 deg across 1000 px.
        mod.photo.pending = { id: 91, name: 'A', bearing_deg: 330, angleDeg: 0 };
        mod.onPhotoClick({ offsetX: 30, offsetY: 90 });       // 100 px natural (scale 0.3)
        mod.photo.pending = { id: 92, name: 'B', bearing_deg: 15, angleDeg: 0 };
        mod.onPhotoClick({ offsetX: 255, offsetY: 90 });      // 850 px natural
        var labels = byClass(mod.photoLayer, 'pkf-lbl').map(function (b) {
          return b.textContent; });
        return { fit: mod.photo.fit, labels: labels, note: mod.photoNote.textContent,
          open: open.name };
    """,
}


@pytest.fixture(scope="module")
def ran(tmp_path_factory):
    if NODE is None:
        pytest.skip("node is not installed")
    return run_scenarios(tmp_path_factory.mktemp("peakfinder"), ["peakfinder.js"], SCENARIOS,
                         EXTRA)


@needs_node
def test_hidden_peak_not_labelled(ran):
    pure = value(ran, "pure_line_of_sight")
    assert pure["open"] is True and pure["openClear"] > 2.5
    assert pure["hidden"] is False
    assert 5600 < pure["blockD"] < 6700
    assert pure["n"] == 64 and pure["rising"] and 0 < pure["first"] < pure["last"] < 1

    r = value(ran, "hidden_peak_not_labelled")
    assert r["ok"] is True
    assert r["shown"] == ["Open North"] and r["hidden"] == 1
    assert "Open North" in r["names"] and "Behind Ridge" not in r["names"]
    assert r["strip"] == ["Open North"]
    assert r["stripOn"] is True
    assert r["eye"] == 2
    assert r["status"].startswith(
        "1 of 2 summits within 100 km are in view from here; 1 are hidden")
    assert "lat=0.00000" in r["url"] and "elev_m=2.0" in r["url"] and "radius_km=100" in r["url"]
    # One sample for the ground under the observer, then every ray at the range's level.
    assert r["levels"] == [13, 10]


@needs_node
def test_clearance_margin_and_flank(ran):
    r = value(ran, "clear_margin")
    assert r["clear"] == 0.1
    assert r["close"] is False and r["enough"] is True
    assert r["flank"] is True
    assert r["none"] is False


@needs_node
def test_angle_matches_the_server(ran):
    r = value(ran, "angle_curvature")
    assert r["a"] == pytest.approx(1.3274, abs=0.002)
    assert r["k"] == 0.13


@needs_node
def test_bearing_to_strip_x(ran):
    r = value(ran, "strip_x")
    assert r["centre"] == 600
    assert r["leftEdge"] == 0 and r["rightEdge"] == 1200
    assert r["outside"] is None
    assert r["wrap"] == pytest.approx(100)
    assert r["wrapBack"] == pytest.approx(600)
    assert r["full"] == 0 and r["fullNorth"] == 360 and r["fullWest"] == 180


@needs_node
def test_labels_do_not_overlap(ran):
    assert value(ran, "layout") == [0, 1, 2, -1, 0]


@needs_node
def test_photo_fit_from_two_peaks(ran):
    r = value(ran, "fit_photo")
    fit = r["fit"]
    assert fit["centre"] == pytest.approx(95, abs=1e-6)
    assert fit["fov"] == pytest.approx(40, abs=1e-6)
    assert fit["horizonY"] == pytest.approx(480, abs=1e-6)
    # A third summit lands where the camera put it.
    assert r["back"]["x"] == pytest.approx(r["want"]["x"], abs=1e-6)
    assert r["back"]["y"] == pytest.approx(r["want"]["y"], abs=1e-6)
    assert r["reversed"]["centre"] == pytest.approx(95, abs=1e-6)
    assert r["mirrored"] is None and r["same"] is None
    assert r["wrap"]["centre"] == pytest.approx(0, abs=1e-6)


@needs_node
def test_photo_click_labels_every_peak_in_frame(ran):
    r = value(ran, "photo_labels")
    assert 45 < r["fit"]["fov"] < 75
    assert r["labels"] == [r["open"]]
    assert "field of view" in r["note"]


@needs_node
def test_everything_clickable_says_what_it_is(ran):
    r = value(ran, "clicks_say_what_they_are")
    assert r["type"] == "Peak in view" and r["label"] is True
    assert r["rows"]["DISTANCE"] == "20 km"
    assert r["rows"]["BEARING"].startswith("0.0 deg N")
    assert "64 terrain samples" in r["rows"]["CHECK"]
    assert r["vtype"] == "Viewpoint"
    assert r["vrows"]["IN VIEW"] == "1" and r["vrows"]["HIDDEN"] == "1 behind terrain"
    assert r["cards"] == [["Open North", "Peak in view"], ["Open North", "Peak in view"]]
    assert r["centre"] == 0


@needs_node
def test_missing_catalog_says_one_sentence(ran):
    r = value(ran, "no_catalog")
    assert r["ok"] is False and r["status"] == r["expected"] and r["n"] == 0
    assert r["status"].count(". ") == 0 and r["status"].endswith(".")


@needs_node
def test_no_terrain_names_nothing(ran):
    r = value(ran, "no_terrain")
    assert r["ok"] is False and r["status"] == r["expected"]
    assert r["n"] == 0 and r["asked"] == 0 and r["sampled"] == 0


@needs_node
def test_terrain_is_turned_on_when_off(ran):
    r = value(ran, "terrain_turned_on")
    assert r == {"ok": True, "asked": 1, "shown": 1}


@needs_node
def test_terrain_failure_names_nothing(ran):
    r = value(ran, "terrain_fails")
    assert r["ok"] is False and r["status"] == r["expected"] and r["n"] == 0


@needs_node
def test_static_build_says_so(ran):
    r = value(ran, "static_build")
    assert r["ok"] is False and r["status"] == r["expected"] and r["asked"] == 0


@needs_node
def test_strip_follows_the_camera(ran):
    r = value(ran, "follow_view")
    assert r["first"]["centre"] == pytest.approx(45)
    assert r["first"]["fov"] == pytest.approx(60)
    assert r["second"]["centre"] == pytest.approx(300)
    assert r["turned"] == pytest.approx(330)


def test_the_strip_and_the_photo_are_marked_as_the_map_s(ran):
    assert len(value(ran, "cards_are_marked")) == 2
