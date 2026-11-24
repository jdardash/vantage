"""Tests for the conjunction heatmap globe module (static/js/conjheat.js).

Runs under Node's `vm` with the DOM stub and fake Cesium from tests/globe_vm.py, plus a
fake Rectangle and ImageMaterialProperty. Nothing is fetched: the module reads the events
the page already holds through ctx.getConjunctions().
"""

from __future__ import annotations

import pytest

from tests.globe_vm import JS_DIR, NODE, run_scenarios, value

MODULE = JS_DIR / "conjheat.js"
needs_node = pytest.mark.skipif(NODE is None, reason="node is not installed")

EXTRA = r"""
Cesium.Rectangle = { fromDegrees: function (w, s, e, n) { return [w, s, e, n]; } };
function ImageMaterialProperty(o) { this.image = o.image; this.transparent = o.transparent; }
Cesium.ImageMaterialProperty = ImageMaterialProperty;
document.createElement = function (tag) {
  var e = new El(tag);
  if (e.tagName === 'CANVAS') {
    e.getContext = function () {
      var cv = this;
      return { createImageData: function (w, h) {
                 return { width: w, height: h, data: new Uint8ClampedArray(w * h * 4) }; },
               putImageData: function (img) { cv.image = img; } };
    };
  }
  return e;
};
var EVENTS = [];
var CARDS = [];
var INTEL = [];
var v = makeViewer();
v.scene.globe.ellipsoid = 'wgs';
var PICK_AT = null;
v.camera.pickEllipsoid = function () { return PICK_AT; };
var ctx = { viewer: v, mount: new El('div'),
  getConjunctions: function () { return EVENTS.slice(); },
  showInfoCard: function (c) { CARDS.push(c); },
  addIntelItem: function (t) { INTEL.push(t); } };
function ev(lon, lat, pc, risk, extra) {
  var e = { primary_lon: lon, primary_lat: lat, pc: pc, risk: risk,
    primary_norad_id: 1, secondary_norad_id: 2, primary_name: 'ALPHA', secondary_name: 'BETA',
    miss_distance_km: 0.42, tca: '2026-11-20T12:00:30+00:00' };
  Object.keys(extra || {}).forEach(function (k) { e[k] = extra[k]; });
  return e;
}
var TIMERS = [];
setInterval = function (fn, ms) { TIMERS.push({ fn: fn, ms: ms }); return TIMERS.length; };
clearInterval = function () {};
"""

SCENARIOS: dict[str, str] = {
    "weights": r"""
        return [1e-3, 1e-6, 1e-9, 0].map(function (p) { return SDAConjHeat.weightOf({ pc: p }); })
          .concat([SDAConjHeat.weightOf({ pc: null, risk: 'HIGH' }), SDAConjHeat.weightOf({})]);
    """,
    "weights_risk": r"""
        return ['CRITICAL', 'HIGH', 'MODERATE', 'LOW', 'NEGLIGIBLE', 'odd', undefined]
          .map(function (r) { return SDAConjHeat.weightOf({ risk: r }); });
    """,
    "points": r"""
        return SDAConjHeat.points([
          { primary_lon: 10, primary_lat: 20, risk: 'HIGH' },
          { primary_lon: null, primary_lat: 5, pc: 1e-3 },
          { risk: 'CRITICAL' },
          null
        ]);
    """,
    "pixels": r"""
        return [[-180, 90], [0, 0], [180, -90]].map(function (p) {
          return SDAConjHeat.toPixel(p[0], p[1], 1024, 512); });
    """,
    "summary": r"""
        var s = SDAConjHeat.summaryAt([
          { primary_lon: -179.9, primary_lat: 0, pc: 1e-4 },
          { primary_lon: 170, primary_lat: 0, pc: 1e-2 }
        ], 179.9, 0, 500);
        return { count: s.count, worst_pc: s.worst.pc };
    """,
    "summary_ties": r"""
        var s = SDAConjHeat.summaryAt([
          ev(0, 0, 1e-5, 'LOW', { tca: 'a' }), ev(0.1, 0, 1e-5, 'HIGH', { tca: 'b' }),
          ev(0.2, 0, null, 'CRITICAL', { tca: 'c' }), ev(50, 0, 1, 'CRITICAL', { tca: 'far' })
        ], 0, 0, 500);
        var none = SDAConjHeat.summaryAt([ev(50, 0, 1, 'HIGH')], 0, 0, 500);
        return { count: s.count, worst: s.worst.tca, empty: none.count, emptyWorst: none.worst };
    """,
    "raster_wraps": r"""
        var pts = SDAConjHeat.points([ev(179.5, 0, 1e-4, 'HIGH')]);
        var rgba = SDAConjHeat.rasterize(pts, 1024, 512);
        function alpha(lon, lat) {
          var xy = SDAConjHeat.toPixel(lon, lat, 1024, 512);
          var x = Math.min(1023, Math.floor(xy[0])), y = Math.min(511, Math.floor(xy[1]));
          return rgba[(y * 1024 + x) * 4 + 3];
        }
        return { here: alpha(179.5, 0) > 200, across: alpha(-178, 0) > 0, far: alpha(0, 0),
          empty: SDAConjHeat.rasterize([], 1024, 512) };
    """,
    "raster_round_near_pole": r"""
        // Near 70 N the splat must reach further east-west in degrees than north-south,
        // so it covers about the same ground distance both ways.
        var rgba = SDAConjHeat.rasterize(SDAConjHeat.points([ev(0, 70, 1e-4, 'HIGH')]), 1024, 512);
        function lit(lon, lat) {
          var xy = SDAConjHeat.toPixel(lon, lat, 1024, 512);
          return rgba[(Math.floor(xy[1]) * 1024 + Math.floor(xy[0])) * 4 + 3] > 0;
        }
        return { east20: lit(20, 70), north5: lit(0, 75), north20: lit(0, 89.9) };
    """,
    "entity": r"""
        EVENTS = [ev(10, 20, 1e-4, 'HIGH')];
        SDAConjHeat.init(ctx);
        SDAConjHeat.setEnabled(true);
        var e = SDAConjHeat.entity();
        return { name: e.name, background: e.sdaBackground === true, pick: typeof e.sdaPick };
    """,
    "entity_drawn": r"""
        EVENTS = [ev(10, 20, 1e-4, 'HIGH')];
        SDAConjHeat.init(ctx);
        SDAConjHeat.setEnabled(true);
        var e = SDAConjHeat.entity();
        var m = e.rectangle.material;
        return { coords: e.rectangle.coordinates, transparent: m.transparent,
          size: [m.image.width, m.image.height], type: e.properties.type, show: e.show,
          timer: TIMERS[0].ms, inViewer: v.entities.contains(e) };
    """,
    "click_card": r"""
        EVENTS = [ev(10, 20, 3e-4, 'HIGH'), ev(11, 20, null, 'CRITICAL'),
                  ev(-100, 0, 1e-2, 'HIGH')];
        SDAConjHeat.init(ctx);
        SDAConjHeat.setEnabled(true);
        PICK_AT = Cesium.Cartesian3.fromDegrees(10.5, 20, 0);
        SDAConjHeat.entity().sdaPick({ x: 1, y: 2 });
        var c = CARDS[0];
        var rows = {};
        c.rows.forEach(function (r) { rows[r[0]] = r[1]; });
        return { name: c.name, type: c.type, within: rows['Within 500 km'],
          pc: rows['Highest Pc'], worst: rows['Worst'], hasSource: !!rows['Source'] };
    """,
    "click_off_globe": r"""
        EVENTS = [ev(10, 20, 3e-4, 'HIGH')];
        SDAConjHeat.init(ctx);
        SDAConjHeat.setEnabled(true);
        PICK_AT = null;
        SDAConjHeat.entity().sdaPick({ x: 1, y: 2 });
        return { name: CARDS[0].name, rows: CARDS[0].rows.length };
    """,
    "redraw_on_change": r"""
        EVENTS = [];
        SDAConjHeat.init(ctx);
        SDAConjHeat.setEnabled(true);
        var before = { entity: SDAConjHeat.entity(), state: SDAConjHeat.state() };
        var status = byTag(ctx.mount, 'DIV').filter(function (d) {
          return d.className === 'sdaconjheat-status'; })[0];
        var emptyText = status.textContent;
        EVENTS = [ev(10, 20, 1e-4, 'HIGH'), { risk: 'LOW', tca: 'x' }];
        TIMERS[0].fn();
        var mat1 = SDAConjHeat.entity().rectangle.material;
        TIMERS[0].fn();
        var same = SDAConjHeat.entity().rectangle.material === mat1;
        var after = SDAConjHeat.state();
        var onText = status.textContent;
        SDAConjHeat.setEnabled(false);
        return { before: before.entity, emptyText: emptyText, placed: after.placed,
          skipped: after.skipped, drawn: after.drawn, same: same, text: onText,
          offEntity: SDAConjHeat.entity(), offDrawn: v.entities.values.length };
    """,
    "signature_uses_live_key": r"""
        window.SDAConjLive = { key: function (e) { return 'K' + e.tca; } };
        var a = SDAConjHeat.signature([ev(0, 0, 1, 'LOW', { tca: '1' }),
                                       ev(0, 0, 1, 'LOW', { tca: '2' })]);
        delete window.SDAConjLive;
        var b = SDAConjHeat.signature([ev(0, 0, 1, 'LOW', { tca: '1' })]);
        return [a, b, SDAConjHeat.signature([])];
    """,
    "no_innerhtml": r"""
        EVENTS = [ev(10, 20, 1e-4, 'HIGH', { primary_name: '<img src=x onerror=alert(1)>' })];
        SDAConjHeat.init(ctx);
        SDAConjHeat.setEnabled(true);
        PICK_AT = Cesium.Cartesian3.fromDegrees(10, 20, 0);
        SDAConjHeat.entity().sdaPick({});
        return CARDS[0].rows.filter(function (r) { return r[0] === 'Worst'; })[0][1];
    """,
}


@pytest.fixture(scope="module")
def ran(tmp_path_factory):
    if NODE is None:
        pytest.skip("node is not installed")
    return run_scenarios(tmp_path_factory.mktemp("conjheat"), ["conjheat.js"], SCENARIOS, EXTRA)


@needs_node
def test_weight_from_pc_then_risk(ran):
    # pc 1e-3, 1e-6, 1e-9, 0, then no pc with risk HIGH, then nothing
    assert value(ran, "weights") == [1.0, 0.4, 0.3, 0.3, 0.8, 0.2]


@needs_node
def test_weight_by_risk_class(ran):
    assert value(ran, "weights_risk") == [1.0, 0.8, 0.55, 0.35, 0.2, 0.2, 0.2]


@needs_node
def test_points_skip_events_without_position(ran):
    assert value(ran, "points") == [{"lon": 10, "lat": 20, "w": 0.8}]


@needs_node
def test_pixel_mapping(ran):
    # (-180,90), (0,0), (180,-90) on 1024x512
    assert value(ran, "pixels") == [[0, 0], [512, 256], [1024, 512]]


@needs_node
def test_summary_crosses_the_antimeridian(ran):
    # events at (-179.9, 0) pc 1e-4 and (170, 0) pc 1e-2; asked at (179.9, 0) within 500 km
    assert value(ran, "summary") == {"count": 1, "worst_pc": 1e-4}


@needs_node
def test_summary_worst_ties_broken_by_risk(ran):
    assert value(ran, "summary_ties") == {
        "count": 3, "worst": "b", "empty": 0, "emptyWorst": None,
    }


@needs_node
def test_raster_wraps_across_the_antimeridian(ran):
    assert value(ran, "raster_wraps") == {
        "here": True, "across": True, "far": 0, "empty": None,
    }


@needs_node
def test_splat_widens_toward_the_pole(ran):
    assert value(ran, "raster_round_near_pole") == {
        "east20": True, "north5": True, "north20": False,
    }


@needs_node
def test_layer_answers_a_click(ran):
    assert value(ran, "entity") == {
        "name": "Conjunction heat", "background": True, "pick": "function",
    }


@needs_node
def test_layer_is_one_transparent_globe_rectangle(ran):
    assert value(ran, "entity_drawn") == {
        "coords": [-180, -90, 180, 90], "transparent": True, "size": [1024, 512],
        "type": "Conjunction heatmap", "show": True, "timer": 5000, "inViewer": True,
    }


@needs_node
def test_click_card_names_the_worst_nearby(ran):
    assert value(ran, "click_card") == {
        "name": "Conjunction heat", "type": "Conjunction heatmap", "within": "2",
        "pc": "3.0e-4", "worst": "ALPHA and BETA, 0.42 km, HIGH", "hasSource": True,
    }


@needs_node
def test_click_off_the_globe_still_says_what_it_is(ran):
    r = value(ran, "click_off_globe")
    assert r["name"] == "Conjunction heat" and r["rows"] >= 2


@needs_node
def test_redraws_only_on_a_new_signature(ran):
    r = value(ran, "redraw_on_change")
    assert r["before"] is None
    assert r["emptyText"].startswith("No conjunctions screened yet.")
    assert (r["placed"], r["skipped"], r["drawn"], r["same"]) == (1, 1, True, True)
    assert "1 without a position skipped" in r["text"]
    assert r["offEntity"] is None and r["offDrawn"] == 0


@needs_node
def test_signature_uses_the_live_key_when_present(ran):
    assert value(ran, "signature_uses_live_key") == ["2|K1|K2", "1|1|1", "0"]


@needs_node
def test_names_are_text_only(ran):
    # The DOM stub throws on innerHTML; the card carries the name as plain text.
    assert value(ran, "no_innerhtml").startswith("<img src=x onerror=alert(1)> and BETA")
