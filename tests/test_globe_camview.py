"""Tests for the camera viewshed globe module (static/js/camview.js).

Runs under Node's `vm` with the DOM stub and fake Cesium from tests/globe_vm.py, plus a
fake terrain sampler. Nothing is fetched: the cone is worked out from the camera row,
the saved pose and the heights the globe's terrain provider answers.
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
// Terrain for the scenarios: ground at 0 m except a wall 30 m high between longitude
// 0.0013 and 0.0014 degrees, which on the 12.5 m sample spacing east of the camera at (0, 0)
// catches the sample at 150 m (0.001349) and no other.
var SAMPLED = [];
Cesium.sampleTerrainMostDetailed = function (provider, cartos) {
  SAMPLED.push(cartos.length);
  cartos.forEach(function (c) {
    var lonDeg = c.longitude * 180 / Math.PI;
    c.height = (lonDeg > 0.0013 && lonDeg < 0.0014) ? 30 : 0;
  });
  return Promise.resolve(cartos);
};
var CARDS = [];
var INTEL = [];
var v = makeViewer();
var ctx = { viewer: v, mount: new El('div'),
  showInfoCard: function (c) { CARDS.push(c); },
  addIntelItem: function (t) { INTEL.push(t); } };
function memory() {
  var d = {};
  return { getItem: function (k) { return k in d ? d[k] : null; },
           setItem: function (k, val) { d[k] = String(val); },
           removeItem: function (k) { delete d[k]; }, raw: d };
}
var CAM = { rid: 7, name: 'Main St', lat: 0, lon: 0 };
function prop(p) { return p && typeof p.getValue === 'function' ? p.getValue() : p; }
"""

SCENARIOS: dict[str, str] = {
    "bearings": r"""
        var full = SDACamView.bearings({ heading: null, hfov: 60 });
        return { full: full.length, first: full[0], last: full[full.length - 1],
          wrap: SDACamView.bearings({ heading: 350, hfov: 30 }, 2) };
    """,
    "flat": r"""
        var p = [];
        for (var i = 1; i <= 24; i++) p.push({ d: 12.5 * i, h: 0 });
        return SDACamView.visibleRange(p, 6);
    """,
    "ridge": r"""
        var p = [];
        for (var i = 1; i <= 24; i++) p.push({ d: 12.5 * i, h: 12.5 * i === 100 ? 20 : 0 });
        return SDACamView.visibleRange(p, 6);
    """,
    "empty_profile": r"""
        return SDACamView.visibleRange([], 6);
    """,
    "footprint": r"""
        var ring = SDACamView.footprint(0, 0, [90], [1000]);
        var a = ring[0], z = ring[ring.length - 1];
        return { closed: a[0] === z[0] && a[1] === z[1], east: ring[1], start: ring[0],
          n: ring.length };
    """,
    "footprint_full_circle": r"""
        var b = SDACamView.bearings({ heading: null });
        var r = b.map(function () { return 100; });
        var ring = SDACamView.footprint(10, 50, b, r);
        // A full circle is the rim alone: the camera is inside it, not on it.
        var hasCamera = ring.some(function (q) { return q[0] === 10 && q[1] === 50; });
        return { n: ring.length, hasCamera: hasCamera,
          closed: ring[0][0] === ring[ring.length - 1][0] };
    """,
    "defaults_and_clamps": r"""
        var s = SDACamView.poseStore(memory());
        s.set('a', { heading: 400, pitch: -120, hfov: 500, rangeM: 1, mountM: 6 });
        s.set('b', { heading: 'x', hfov: 2, rangeM: 99999 });
        return { def: SDACamView.defaultPose(), a: s.get('a'), b: s.get('b'),
          missing: s.get('nobody') };
    """,
    "cap": r"""
        var mem = memory();
        var s = SDACamView.poseStore(mem);
        for (var i = 0; i <= 500; i++) s.set('cam' + i, { heading: 10, hfov: 90 });
        var again = SDACamView.poseStore(mem);
        return { size: again.size(),
          oldest_gone: again.get('cam0').hfov === 60 && again.get('cam1').hfov === 90 &&
            again.get('cam500').hfov === 90 };
    """,
    "store_reset_moves_to_newest": r"""
        var mem = memory();
        var s = SDACamView.poseStore(mem);
        for (var i = 0; i < 500; i++) s.set('cam' + i, { hfov: 90 });
        s.set('cam0', { hfov: 80 });       // cam0 is now the most recently set
        s.set('cam500', { hfov: 90 });     // so cam1 is the one dropped
        return { cam0: s.get('cam0').hfov, cam1: s.get('cam1').hfov, size: s.size(),
          key: Object.keys(mem.raw) };
    """,
    "store_bad_json": r"""
        var mem = memory();
        mem.setItem('sda.camview.v1', '{not json');
        var s = SDACamView.poseStore(mem);
        return { size: s.size(), pose: s.get('x').hfov };
    """,
    "hue": r"""
        return [SDACamView.hue(0), SDACamView.hue(1), SDACamView.hue(2), SDACamView.hue(-3)];
    """,
    "entity": r"""
        SDACamView.init(ctx);
        await SDACamView.show(CAM);
        var e = SDACamView.cone(7).footprint;
        return { name: e.name, type: prop(e.properties.type) };
    """,
    "no_terrain": r"""
        SDACamView.init(ctx);
        SDACamView.setPose(7, { heading: 90, hfov: 40, rangeM: 300 });
        await SDACamView.show(CAM);
        var c = SDACamView.cone(7);
        var rows = {};
        prop(c.footprint.properties.detail_rows).forEach(function (r) { rows[r[0]] = r[1]; });
        return { sampled: SAMPLED.length, ground: rows['GROUND'], heading: rows['HEADING'],
          range: rows['RANGE'], frustum: c.frustum.length, maxRange: c.ranges[0],
          clipped: c.clipped };
    """,
    "terrain_clips": r"""
        v.terrainProvider = {};
        SDACamView.init(ctx);
        SDACamView.setPose(7, { heading: 90, hfov: 20, rangeM: 300 });
        await SDACamView.show(CAM);
        var c = SDACamView.cone(7);
        var mid = c.bearings.indexOf(90);
        var rows = {};
        prop(c.footprint.properties.detail_rows).forEach(function (r) { rows[r[0]] = r[1]; });
        return { clipped: c.clipped, east: c.ranges[mid], sampled: SAMPLED[0],
          rays: c.bearings.length, ground: rows['GROUND'] };
    """,
    "provisional_then_clipped": r"""
        v.terrainProvider = {};
        var release = null;
        var real = Cesium.sampleTerrainMostDetailed;
        Cesium.sampleTerrainMostDetailed = function (p, cartos) {
          return new Promise(function (r) { release = function () { r(real(p, cartos)); }; });
        };
        SDACamView.init(ctx);
        SDACamView.setPose(7, { heading: 90, hfov: 20, rangeM: 300 });
        var done = SDACamView.show(CAM);
        var early = SDACamView.cone(7);
        var first = { note: early.note, east: early.ranges[5], clipped: early.clipped };
        while (!release) await tick();     // asked once the fixed-level sample has failed
        release();
        await done;
        var c = SDACamView.cone(7);
        return { first: first, note: c.note.slice(0, 18), east: c.ranges[5],
          drawn: v.dataSources.get(0).entities.values.length };
    """,
    "terrain_fails": r"""
        v.terrainProvider = {};
        Cesium.sampleTerrainMostDetailed = function () { return Promise.reject(new Error('no')); };
        Cesium.sampleTerrain = function () { return Promise.reject(new Error('no')); };
        SDACamView.init(ctx);
        await SDACamView.show(CAM);
        var c = SDACamView.cone(7);
        return { note: c.note, clipped: c.clipped, range: c.ranges[0] };
    """,
    "level_first": r"""
        v.terrainProvider = {};
        var LEVELS = [];
        Cesium.sampleTerrain = function (p, level, cartos) {
          LEVELS.push(level);
          return Cesium.sampleTerrainMostDetailed(p, cartos);
        };
        SDACamView.init(ctx);
        SDACamView.setPose(7, { heading: 90, hfov: 20, rangeM: 300 });
        await SDACamView.show(CAM);
        return { levels: LEVELS, calls: SAMPLED.length, east: SDACamView.cone(7).ranges[5],
          table: [500, 1000, 1500, 2000, 3000].map(SDACamView.terrainLevel) };
    """,
    "level_missing_falls_back": r"""
        v.terrainProvider = {};
        Cesium.sampleTerrain = function (p, level, cartos) {
          cartos.forEach(function (c) { c.height = undefined; });
          return Promise.resolve(cartos);
        };
        SDACamView.init(ctx);
        SDACamView.setPose(7, { heading: 90, hfov: 20, rangeM: 300 });
        await SDACamView.show(CAM);
        return { calls: SAMPLED.length, east: SDACamView.cone(7).ranges[5] };
    """,
    "unknown_heading": r"""
        SDACamView.init(ctx);
        await SDACamView.show(CAM);
        var c = SDACamView.cone(7);
        var rows = {};
        prop(c.footprint.properties.detail_rows).forEach(function (r) { rows[r[0]] = r[1]; });
        return { heading: rows['HEADING'], frustum: c.frustum.length, rays: c.bearings.length };
    """,
    "frustum_answers_click": r"""
        SDACamView.init(ctx);
        SDACamView.setPose(7, { heading: 0 });
        await SDACamView.show(CAM);
        var f = SDACamView.cone(7).frustum;
        return { n: f.length, names: f.map(function (e) { return e.name; })
          .filter(function (n, i, a) { return a.indexOf(n) === i; }),
          type: prop(f[0].properties.type), rows: prop(f[0].properties.detail_rows).length > 2 };
    """,
    "hide_and_toggle": r"""
        SDACamView.init(ctx);
        await SDACamView.show(CAM);
        var ds = v.dataSources.get(0);
        var before = ds.entities.values.length;
        var shown = SDACamView.isShown(7);
        await SDACamView.toggle(CAM);
        return { before: before > 0, shown: shown, after: ds.entities.values.length,
          now: SDACamView.isShown(7) };
    """,
    "card_control": r"""
        SDACamView.init(ctx);
        var bar = new El('div'), frame = new El('div');
        var close = new El('button'); close.textContent = 'Close'; bar.appendChild(close);
        frame.appendChild(bar);
        SDACamView.attach({ rid: 9, name: 'I-5 NB at Main', lat: 0, lon: 0 }, bar, frame);
        var btn = buttonNamed(bar, 'View cone');
        var order = bar.children.map(function (c) { return c.textContent; });
        btn.fire('click');
        await settle();
        var inputs = byTag(frame, 'INPUT').map(function (i) { return i.type; });
        var hint = buttonNamed(frame, 'From name: 0');
        var shown = SDACamView.isShown(9);
        hint.fire('click');
        await settle();
        var heading = SDACamView.getPose(9).heading;
        return { order: order, inputs: inputs, shown: shown, heading: heading,
          pressed: btn.getAttribute('aria-pressed') };
    """,
    "card_sliders_save": r"""
        SDACamView.init(ctx);
        var bar = new El('div'), frame = new El('div');
        SDACamView.attach({ rid: 11, name: 'Plaza', lat: 0, lon: 0 }, bar, frame);
        buttonNamed(bar, 'View cone').fire('click');
        await settle();
        var ranges = byTag(frame, 'INPUT').filter(function (i) { return i.type === 'range'; });
        var unknown = byTag(frame, 'INPUT')
          .filter(function (i) { return i.type === 'checkbox'; })[0];
        unknown.checked = false; unknown.fire('change');
        ranges[0].value = '200'; ranges[0].fire('input');
        ranges[1].value = '45'; ranges[1].fire('input');
        ranges[2].value = '800'; ranges[2].fire('input');
        await new Promise(function (r) { setTimeout(r, 400); });
        await settle();
        var p = SDACamView.getPose(11);
        var c = SDACamView.cone(11);
        return { heading: p.heading, hfov: p.hfov, rangeM: p.rangeM,
          drawnRange: c.ranges[0], frustum: c.frustum.length };
    """,
    "no_name_hint": r"""
        SDACamView.init(ctx);
        var bar = new El('div'), frame = new El('div');
        SDACamView.attach({ rid: 12, name: 'NE 45th St & 5th Ave NE', lat: 0, lon: 0 },
          bar, frame);
        buttonNamed(bar, 'View cone').fire('click');
        await settle();
        return byTag(frame, 'BUTTON').map(function (b) { return b.textContent; });
    """,
    "name_as_text": r"""
        SDACamView.init(ctx);
        await SDACamView.show({ rid: 13, name: '<img src=x onerror=alert(1)>', lat: 0, lon: 0 });
        var panelText = ctx.mount.textContent;
        return { name: SDACamView.cone(13).footprint.name,
          listed: panelText.indexOf('<img src=x onerror=alert(1)>') >= 0 };
    """,
    "bad_camera": r"""
        SDACamView.init(ctx);
        var r = await SDACamView.show({ rid: 14, name: 'Nowhere', lat: null, lon: 5 });
        return { r: r, cone: SDACamView.cone(14) };
    """,
}


@pytest.fixture(scope="module")
def ran(tmp_path_factory):
    if NODE is None:
        pytest.skip("node is not installed")
    return run_scenarios(tmp_path_factory.mktemp("camview"), ["viewshed.js", "camview.js"],
                         SCENARIOS, EXTRA)


@needs_node
def test_bearings(ran):
    r = value(ran, "bearings")
    assert r["full"] == 180 and r["wrap"] == [335, 337, 339, 341, 343, 345, 347, 349, 351, 353,
                                              355, 357, 359, 1, 3, 5]   # heading 350, hfov 30
    assert r["first"] == 0 and r["last"] == 358


@needs_node
def test_visible_range(ran):
    assert value(ran, "flat") == 300              # flat ground at 0 m, eye 6 m, samples to 300
    assert value(ran, "ridge") == 100             # a 20 m ridge at 100 m hides what lies behind
    assert value(ran, "empty_profile") == 0


@needs_node
def test_footprint_closes_and_points_east(ran):
    r = value(ran, "footprint")                   # from (0, 0), bearing 90, range 1000 m
    assert r["closed"] is True and abs(r["east"][0] - 0.008993) < 1e-6 and abs(r["east"][1]) < 1e-9
    assert r["start"] == [0, 0] and r["n"] == 3   # camera, rim, camera


@needs_node
def test_full_circle_footprint_is_the_rim(ran):
    assert value(ran, "footprint_full_circle") == {"n": 181, "hasCamera": False, "closed": True}


@needs_node
def test_pose_defaults_and_clamps(ran):
    r = value(ran, "defaults_and_clamps")
    assert r["def"] == {"heading": None, "pitch": -15, "hfov": 60, "rangeM": 300, "mountM": 6}
    assert r["a"] == {"heading": 40, "pitch": -89, "hfov": 120, "rangeM": 20, "mountM": 6}
    assert r["b"] == {"heading": None, "pitch": -15, "hfov": 10, "rangeM": 3000, "mountM": 6}
    assert r["missing"] == r["def"]


@needs_node
def test_pose_store_cap(ran):
    assert value(ran, "cap") == {"size": 500, "oldest_gone": True}


@needs_node
def test_pose_store_drops_least_recently_set(ran):
    r = value(ran, "store_reset_moves_to_newest")
    assert r == {"cam0": 80, "cam1": 60, "size": 500, "key": ["sda.camview.v1"]}


@needs_node
def test_pose_store_survives_bad_json(ran):
    assert value(ran, "store_bad_json") == {"size": 0, "pose": 60}


@needs_node
def test_hue_is_golden_angle(ran):
    h = value(ran, "hue")
    assert h[0] == 0 and abs(h[1] - 137.50776405003785) < 1e-9
    assert abs(h[2] - (2 * 137.50776405003785) % 360) < 1e-9 and h[3] == 0


@needs_node
def test_view_cone_answers_a_click(ran):
    assert value(ran, "entity") == {"name": "View of Main St", "type": "Camera view"}


@needs_node
def test_no_terrain_says_so_and_uses_full_range(ran):
    r = value(ran, "no_terrain")
    assert r["sampled"] == 0 and r["clipped"] is False and r["maxRange"] == 300
    assert r["ground"] == "No terrain: the cone is not clipped"
    assert r["heading"] == "90 deg" and r["range"] == "300 m" and r["frustum"] == 8


@needs_node
def test_terrain_clips_the_cone(ran):
    r = value(ran, "terrain_clips")
    # 11 rays (80 to 100 by 2) of 24 samples each, plus the camera's own ground
    assert r["rays"] == 11 and r["sampled"] == 11 * 24 + 1
    assert r["clipped"] is True and r["east"] == 150   # the 30 m wall at 150 m hides the rest
    assert r["ground"].startswith("Clipped by terrain")


@needs_node
def test_unclipped_cone_shows_while_terrain_answers(ran):
    r = value(ran, "provisional_then_clipped")
    assert r["first"] == {"note": "Checking the terrain: the cone is not clipped yet", "east": 300,
                          "clipped": False}
    # replaced, not added to: one footprint and eight frustum lines
    assert r["note"] == "Clipped by terrain" and r["east"] == 150 and r["drawn"] == 9


@needs_node
def test_terrain_sampled_at_a_fixed_level_first(ran):
    r = value(ran, "level_first")
    assert r["levels"] == [15] and r["calls"] == 1 and r["east"] == 150
    assert r["table"] == [15, 15, 14, 14, 13]


@needs_node
def test_level_without_heights_falls_back_to_most_detailed(ran):
    assert value(ran, "level_missing_falls_back") == {"calls": 1, "east": 150}


@needs_node
def test_terrain_failure_says_so(ran):
    assert value(ran, "terrain_fails") == {
        "note": "Terrain did not answer: the cone is not clipped", "clipped": False, "range": 300}


@needs_node
def test_unknown_heading_draws_full_circle_without_frustum(ran):
    r = value(ran, "unknown_heading")
    assert r == {"heading": "unknown, all directions shown", "frustum": 0, "rays": 180}


@needs_node
def test_frustum_answers_a_click(ran):
    r = value(ran, "frustum_answers_click")
    assert r == {"n": 8, "names": ["View of Main St"], "type": "Camera view", "rows": True}


@needs_node
def test_toggle_removes_the_cone(ran):
    assert value(ran, "hide_and_toggle") == {"before": True, "shown": True, "after": 0,
                                             "now": False}


@needs_node
def test_card_control(ran):
    r = value(ran, "card_control")
    assert r["order"] == ["View cone", "Close"]          # the control sits before Close
    assert r["inputs"].count("range") == 3 and "checkbox" in r["inputs"]
    assert r["shown"] is True and r["heading"] == 0 and r["pressed"] == "true"


@needs_node
def test_card_sliders_save_and_redraw(ran):
    r = value(ran, "card_sliders_save")
    assert r == {"heading": 200, "hfov": 45, "rangeM": 800, "drawnRange": 800, "frustum": 8}


@needs_node
def test_street_names_are_not_read_as_a_facing(ran):
    assert not any(t.startswith("From name") for t in value(ran, "no_name_hint"))


@needs_node
def test_names_stay_text(ran):
    r = value(ran, "name_as_text")       # the DOM stub throws on any innerHTML use
    assert r == {"name": "View of <img src=x onerror=alert(1)>", "listed": True}


@needs_node
def test_camera_without_position_draws_nothing(ran):
    assert value(ran, "bad_camera") == {"r": False, "cone": None}
