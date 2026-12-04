"""Tests for the sun and shadows globe module (static/js/sunshadow.js).

Runs under Node's `vm` with the DOM stub and fake Cesium from tests/globe_vm.py. The
frame clock is injected (ctx.now) and frames are fired through scene.postRender, so the
frame-rate guard is checked without a GPU. maptools.js is loaded for its sun position.
"""

from __future__ import annotations

import pytest

from tests.globe_vm import NODE, run_scenarios, value

needs_node = pytest.mark.skipif(NODE is None, reason="node is not installed")

EXTRA = r"""
var T = 0;
var INTEL = [];
var v = makeViewer();
v.shadows = false;
v.terrainShadows = 'receive-only';
v.shadowMap = { softShadows: false, size: 1024, darkness: 0.3 };
var SIM = new Date('2026-03-20T12:00:00Z');
var ctx = { viewer: v, mount: new El('div'), now: function () { return T; },
  simNow: function () { return SIM; }, addIntelItem: function (t) { INTEL.push(t); } };
function frames(fps, ms) {
  var dt = 1000 / fps, end = T + ms;
  while (T < end) { T += dt; v.scene.postRender.raiseEvent(v.scene); }
}
function text(cls) { return byClass(ctx.mount, cls).map(function (e) { return e.textContent; }); }
"""

SCENARIOS: dict[str, str] = {
    "auto_off": r"""
        SDASunShadow.init(ctx);
        SDASunShadow.setOn(true);
        var onNow = v.shadows === true && v.terrainShadows === Cesium.ShadowMode.ENABLED;
        frames(60, 3000);       // grace while the shaders build
        frames(20, 2500);       // two slow seconds: not yet
        var still = SDASunShadow.isOn();
        frames(20, 1500);       // the third slow second
        return { onNow: onNow, still: still, on: SDASunShadow.isOn(), shadows: v.shadows,
          terrain: v.terrainShadows, status: text('ss-status')[1],
            hooks: v.scene.postRender.fns.length,
          button: buttonNamed(ctx.mount, 'SHADOWS OFF') ? 'off' : 'missing',
            intel: INTEL.slice(-1)[0],
          softened: v.shadowMap.softShadows };
    """,
    "stays_on_fast": r"""
        SDASunShadow.init(ctx);
        SDASunShadow.setOn(true);
        frames(60, 9000);
        return { on: SDASunShadow.isOn(), fps: text('ss-status')[0] };
    """,
    "hidden_tab_gap": r"""
        SDASunShadow.init(ctx);
        SDASunShadow.setOn(true);
        frames(60, 3000);
        frames(20, 2100);
        T += 8000;               // tab hidden: no frames for 8 s
        frames(20, 2100);
        return SDASunShadow.isOn();
    """,
    "monitor_pure": r"""
        var mon = SDASunShadow.fpsMonitor({ floor: 30, graceMs: 0, windowMs: 1000, strikes: 3 });
        var t = 0, out = null, trippedAt = null;
        for (var i = 0; i < 100; i++) { t += 40; out = mon.frame(t);
          if (out.trip && trippedAt === null) trippedAt = t; }
        return { fps: Math.round(out.fps), trippedAt: trippedAt };
    """,
    "buildings_and_daylight": r"""
        var day = { on: true, calls: [] };
        window.SDAVisuals = { isDaylight: function () { return day.on; },
          setOption: function (k, val) { day.calls.push([k, val]); day.on = val; } };
        var b = new Cesium.CustomDataSource('sda-buildings3d');
        var house = b.entities.add({ name: 'House', polygon: { extrudedHeight: 9, shadows: 0 } });
        v.dataSources.add(b);
        SDASunShadow.init(ctx);
        SDASunShadow.setOn(true);
        var during = house.polygon.shadows;
        var status = text('ss-status')[1];
        SDASunShadow.setOn(false);
        return { during: during, after: house.polygon.shadows, calls: day.calls, status: status,
          restored: [v.shadows, v.terrainShadows] };
    """,
    "sun_hour": r"""
        var SET = [];
        window.timeState = { live: true };
        window.setClockDate = function (d) { SET.push(d.toISOString()); };
        window.updateTimeDisplay = function () {};
        SDASunShadow.init(ctx);
        SDASunShadow.setSunHour(15.5);
        var east = SDASunShadow.solarHourToDate(new Date('2026-03-20T12:00:00Z'), 90, 12);
        var late = SDASunShadow.solarHourToDate(new Date('2026-03-20T23:00:00Z'), 90, 1);
        return { set: SET, live: window.timeState.live, east: east.toISOString(),
          late: late.toISOString(),
          hourOf: SDASunShadow.solarHourOf(new Date('2026-03-20T06:30:00Z'), -45),
          slider: text('ss-val')[0] };
    """,
    "sun_angles": r"""
        var sub = SDAMapTools.subsolarPoint(new Date('2026-06-21T12:00:00Z'));
        var top = SDASunShadow.sunAngles(sub.lat, sub.lon, sub);
        var north = SDASunShadow.sunAngles(sub.lat + 40, sub.lon, sub);
        var west = SDASunShadow.sunAngles(sub.lat, sub.lon - 30, sub);
        var night = SDASunShadow.sunAngles(-sub.lat, sub.lon + 180, sub);
        SDASunShadow.init(ctx);
        return { top: Math.round(top.elevation), north: [Math.round(north.elevation),
          Math.round(north.azimuth)],
          west: [Math.round(west.elevation), Math.round(west.azimuth)], night: night.elevation < 0,
          card: text('ss-sun')[0] };
    """,
    "animate_day": r"""
        var SPEEDS = [];
        window.setClockSpeed = function (s) { SPEEDS.push(s); };
        window.timeState = { live: true };
        SDASunShadow.init(ctx);
        buttonNamed(ctx.mount, 'ANIMATE DAY').fire('click');
        var live = window.timeState.live;
        buttonNamed(ctx.mount, 'ANIMATE DAY').fire('click');
        return { speeds: SPEEDS, live: live };
    """,
}


@pytest.fixture(scope="module")
def ran(tmp_path_factory):
    if NODE is None:
        pytest.skip("node is not installed")
    return run_scenarios(tmp_path_factory.mktemp("sunshadow"), ["maptools.js", "sunshadow.js"],
                         SCENARIOS, EXTRA)


@needs_node
def test_shadow_auto_off_below_30fps(ran):
    r = value(ran, "auto_off")
    assert r["onNow"] is True and r["softened"] is True
    assert r["still"] is True
    assert r["on"] is False and r["shadows"] is False and r["terrain"] == "receive-only"
    assert r["status"] == "Shadows turned off: the globe held at 20 fps, below 30."
    assert r["hooks"] == 0 and r["button"] == "off"
    assert r["intel"] == r["status"]


@needs_node
def test_shadows_stay_on_when_fast(ran):
    r = value(ran, "stays_on_fast")
    assert r["on"] is True and r["fps"] == "60 fps with shadows"


@needs_node
def test_hidden_tab_gap_does_not_count(ran):
    assert value(ran, "hidden_tab_gap") is True


@needs_node
def test_fps_monitor(ran):
    r = value(ran, "monitor_pure")
    assert r["fps"] == 25 and r["trippedAt"] == 3040


@needs_node
def test_buildings_cast_and_daylight_steps_aside(ran):
    r = value(ran, "buildings_and_daylight")
    assert r["during"] == 1 and r["after"] == 0
    assert r["calls"] == [["daylight", False], ["daylight", True]]
    assert "Always daylight is off" in r["status"]
    assert r["restored"] == [False, "receive-only"]


@needs_node
def test_sun_at_slider_sets_the_page_clock(ran):
    r = value(ran, "sun_hour")
    # The fake camera sits over (0, 0), so local solar time is UTC.
    assert r["set"] == ["2026-03-20T15:30:00.000Z"] and r["live"] is False
    assert r["east"] == "2026-03-20T06:00:00.000Z"
    assert r["late"] == "2026-03-20T19:00:00.000Z"
    assert r["hourOf"] == pytest.approx(3.5)
    assert r["slider"].startswith("12:00 solar (12:00 UTC)")


@needs_node
def test_sun_angles(ran):
    r = value(ran, "sun_angles")
    assert r["top"] == 90
    assert r["north"] == [50, 180]
    # Same latitude, 30 deg west of the subsolar point: the sun stands high in the east.
    assert r["west"][0] == 63 and 75 <= r["west"][1] <= 90
    assert r["night"] is True
    assert r["card"].startswith("Sun ") and "deg up" in r["card"]


@needs_node
def test_animate_day(ran):
    r = value(ran, "animate_day")
    assert r["speeds"] == [3600, 1] and r["live"] is False
