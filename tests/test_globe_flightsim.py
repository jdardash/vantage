"""Tests for the flight simulator (static/js/flightsim.js, Google parity task G11).

Runs under Node's `vm` with the DOM stub and fake Cesium from tests/globe_vm.py. The pure
`SDAFlightSim.step` is checked numerically (turn rate g tan(roll) / v, climb v sin(pitch),
heading wrap, limits, speed easing, motion on a sphere of R = 6371008.8 m). The cockpit is
driven by hand through `SDAFlightSim._frame(dtS)`, so no wall clock is involved: start
from the camera, keys, HUD units, Esc, the crash sentence with its place name, and the
terrain switch-on.
"""

from __future__ import annotations

import math
from pathlib import Path

import pytest

from tests.globe_vm import JS_DIR, NODE, run_scenarios, value

needs_node = pytest.mark.skipif(NODE is None, reason="node is not installed")

G = 9.80665
R = 6371008.8

EXTRA = r"""
Cesium.Cartographic = Cesium.Cartographic || {};
Cesium.Cartographic.fromDegrees = function (lon, lat, h) {
  return { longitude: lon * Math.PI / 180, latitude: lat * Math.PI / 180, height: h || 0 };
};
Cesium.Cartesian3.lerp = function (a, b, t, r) { r = res(r);
  r.x = a.x + (b.x - a.x) * t; r.y = a.y + (b.y - a.y) * t; r.z = a.z + (b.z - a.z) * t;
  return r; };
Cesium.EllipsoidTerrainProvider = function () {};
var GROUND = 480;
function flySetup(opts) {
  opts = opts || {};
  var viewer = makeViewer();
  viewer.scene.globe.getHeight = function () { return GROUND; };
  viewer.scene.screenSpaceCameraController = { enableInputs: true };
  viewer.terrainProvider = opts.flat ? new Cesium.EllipsoidTerrainProvider() : { real: true };
  setCamera(viewer, 8.52, 12.0, opts.camH || 945);
  viewer.camera.heading = 90 * Math.PI / 180;
  var mount = new El('div'); document.body.appendChild(mount);
  var intel = [];
  var ok = SDAFlightSim.init({ viewer: viewer, mount: mount, api: '', isStatic: !!opts.isStatic,
    addIntelItem: function (t) { intel.push(t); }, showInfoCard: function () {} });
  return { viewer: viewer, mount: mount, ok: ok, intel: intel };
}
function key(type, code, keyName) {
  var ev = { code: code, key: keyName || code, target: document.body,
    preventDefault: function () { ev.prevented = true; },
    stopPropagation: function () { ev.stopped = true; },
    stopImmediatePropagation: function () { ev.stopped = true; } };
  fireWin(type, ev);
  return ev;
}
function hudText() {
  var h = document.getElementById('sdafs-hud'); return h ? h.textContent : null;
}
var STILL = { pitch: 0, roll: 0, throttle: 0 };
function fly(s, input, n, ac) {
  for (var i = 0; i < n; i++) s = SDAFlightSim.step(s, input, 1 / 60, ac || 'light');
  return s;
}
"""

LEVEL = """
var s = { lon: 0, lat: 30, altM: 1000, headingDeg: 90, pitchDeg: 0, rollDeg: 0, speedMs: 70 };
s = fly(s, STILL, 600);
return { heading: s.headingDeg, alt: s.altM };
"""

SCENARIOS = {
    "level": LEVEL,
    "turn": """
var s = { lon: 0, lat: 0, altM: 1000, headingDeg: 10, pitchDeg: 0, rollDeg: 30, speedMs: 70 };
var n = SDAFlightSim.step(s, { pitch: 0, roll: 0, throttle: 0 }, 1, SDAFlightSim.AIRCRAFT.light);
return n.headingDeg - 10;
""",
    "climb": """
var s = { lon: 0, lat: 0, altM: 1000, headingDeg: 0, pitchDeg: 5, rollDeg: 0, speedMs: 70 };
var n = SDAFlightSim.step(s, { pitch: 0, roll: 0, throttle: 0 }, 1, 'light');
return n.altM - 1000;
""",
    "wrap": """
var rollDeg = Math.atan(2 * Math.PI / 180 * 70 / 9.80665) * 180 / Math.PI;
var s = { lon: 0, lat: 0, altM: 1000, headingDeg: 359, pitchDeg: 0, rollDeg: rollDeg,
  speedMs: 70 };
return SDAFlightSim.step(s, { pitch: 0, roll: 0, throttle: 0 }, 1, 'light').headingDeg;
""",
    "aircraft": """
var A = SDAFlightSim.AIRCRAFT;
return { light: [A.light.cruiseMs, A.light.minMs, A.light.maxMs],
  jet: [A.jet.cruiseMs, A.jet.minMs, A.jet.maxMs] };
""",
    "limits": """
var s = { lon: 0, lat: 0, altM: 3000, headingDeg: 0, pitchDeg: 0, rollDeg: 0, speedMs: 70 };
s = fly(s, { pitch: 1, roll: 1, throttle: 0 }, 600);
var up = { pitch: s.pitchDeg, roll: s.rollDeg };
s = fly(s, { pitch: -1, roll: -1, throttle: 0 }, 1200);
return { up: up, down: { pitch: s.pitchDeg, roll: s.rollDeg },
  heading: s.headingDeg };
""",
    "ease": """
var s = { lon: 0, lat: 0, altM: 3000, headingDeg: 0, pitchDeg: 0, rollDeg: 0, speedMs: 50,
  targetMs: 70 };
var n = SDAFlightSim.step(s, { pitch: 0, roll: 0, throttle: 0 }, 1 / 60, 'light');
var full = { lon: 0, lat: 0, altM: 3000, headingDeg: 0, pitchDeg: 0, rollDeg: 0, speedMs: 90,
  targetMs: 90 };
full = fly(full, { pitch: 0, roll: 0, throttle: 1 }, 600);
var low = { lon: 0, lat: 0, altM: 3000, headingDeg: 0, pitchDeg: 0, rollDeg: 0, speedMs: 70 };
low = fly(low, { pitch: 0, roll: 0, throttle: -1 }, 3000);
return { first: n.speedMs, max: full.speedMs, maxTarget: full.targetMs, min: low.speedMs };
""",
    "sphere": """
var s = { lon: 179.9999, lat: 0, altM: 1000, headingDeg: 0, pitchDeg: 0, rollDeg: 0, speedMs: 70 };
var north = SDAFlightSim.step(s, { pitch: 0, roll: 0, throttle: 0 }, 1, 'light');
var east = SDAFlightSim.step({ lon: 179.9999, lat: 0, altM: 1000, headingDeg: 90, pitchDeg: 0,
  rollDeg: 0, speedMs: 250 }, { pitch: 0, roll: 0, throttle: 0 }, 1, 'jet');
return { dlat: north.lat, lon: north.lon, eastLon: east.lon, R: SDAFlightSim.EARTH_RADIUS_M,
  g: SDAFlightSim.G };
""",
    "start": """
var t = flySetup();
var ok = SDAFlightSim.start({ aircraft: 'light' });
var st = SDAFlightSim.state();
var cam = t.viewer.camera.view;
return { ok: t.ok && ok, flying: SDAFlightSim.isFlying(), lon: st.lon, lat: st.lat,
  alt: st.altM, heading: st.headingDeg, speed: st.speedMs,
  inputs: t.viewer.scene.screenSpaceCameraController.enableInputs,
  hud: !!document.getElementById('sdafs-hud'), flyingClass: document.body.has('sdafs-flying'),
  cam: !!(cam && cam.destination) };
""",
    "clamp_start": """
var t = flySetup({ camH: 20000000 });
SDAFlightSim.start({ aircraft: 'jet' });
var high = SDAFlightSim.state().altM;
SDAFlightSim.end();
var t2 = flySetup({ camH: 500 });
SDAFlightSim.start({ aircraft: 'light' });
return { high: high, low: SDAFlightSim.state().altM };
""",
    "keys": """
var t = flySetup();
SDAFlightSim.start({ aircraft: 'light' });
var d = key('keydown', 'KeyD', 'd');
for (var i = 0; i < 60; i++) SDAFlightSim._frame(1 / 60);
key('keyup', 'KeyD', 'd');
var afterRoll = SDAFlightSim.state();
for (i = 0; i < 60; i++) SDAFlightSim._frame(1 / 60);
var turned = SDAFlightSim.state().headingDeg;
var s = key('keydown', 'KeyS', 's');
for (i = 0; i < 60; i++) SDAFlightSim._frame(1 / 60);
key('keyup', 'KeyS', 's');
var pitched = SDAFlightSim.state().pitchDeg;
key('keydown', 'ShiftLeft', 'Shift');
for (i = 0; i < 120; i++) SDAFlightSim._frame(1 / 60);
key('keyup', 'ShiftLeft', 'Shift');
var fast = SDAFlightSim.state().speedMs;
var other = key('keydown', 'KeyQ', 'q');
return { roll: afterRoll.rollDeg, turned: turned, pitched: pitched, fast: fast,
  prevented: !!d.prevented, swallowedS: !!s.stopped, swallowedOther: !!other.stopped,
  otherPrevented: !!other.prevented };
""",
    "hud": """
var t = flySetup();
SDAFlightSim.start({ aircraft: 'light', altM: 1524, headingDeg: 90 });
SDAFlightSim._frame(0.2);
var text = hudText();
return { text: text, knots: SDAFlightSim.HUD.knots(70), feet: SDAFlightSim.HUD.feet(1524),
  fpm: SDAFlightSim.HUD.fpm(5.08), hdg: SDAFlightSim.HUD.heading(359.7),
  hdg2: SDAFlightSim.HUD.heading(4.2) };
""",
    "esc": """
var t = flySetup();
SDAFlightSim.start({ aircraft: 'light' });
for (var i = 0; i < 30; i++) SDAFlightSim._frame(1 / 60);
var ev = key('keydown', 'Escape', 'Escape');
var status = t.mount.textContent;
var later = key('keydown', 'KeyS', 's');
return { flying: SDAFlightSim.isFlying(),
  inputs: t.viewer.scene.screenSpaceCameraController.enableInputs,
  hud: !!document.getElementById('sdafs-hud'), flyingClass: document.body.has('sdafs-flying'),
  prevented: !!ev.prevented, status: status, pageKeysBack: !later.stopped };
""",
    "crash": """
route('/api/geocode/reverse', { display_name: 'Kano, Kano State, Nigeria, West Africa' });
var t = flySetup();
SDAFlightSim.start({ aircraft: 'light', altM: GROUND + 200 });
for (var i = 0; i < 180; i++) SDAFlightSim._frame(1 / 60);
GROUND = 5000;
SDAFlightSim._frame(1 / 60);
var first = SDAFlightSim.lastMessage();
await settle();
var site = t.viewer.entities.values.filter(function (e) { return e.properties &&
  e.properties.type === 'Crash site'; })[0];
return { flying: SDAFlightSim.isFlying(), first: first, final: SDAFlightSim.lastMessage(),
  requests: REQUESTS, site: site ? { name: site.name, rows: site.properties.detail_rows } : null,
  inputs: t.viewer.scene.screenSpaceCameraController.enableInputs,
  card: (document.getElementById('sdafs-crash') || {}).textContent };
""",
    "crash_offline": """
route('/api/geocode/reverse', {}, 503);
var t = flySetup();
SDAFlightSim.start({ aircraft: 'light', altM: GROUND + 200 });
for (var i = 0; i < 180; i++) SDAFlightSim._frame(1 / 60);
GROUND = 8000;
SDAFlightSim._frame(1 / 60);
await settle();
return SDAFlightSim.lastMessage();
""",
    "spawn_lift": """
var t = flySetup();
SDAFlightSim.start({ aircraft: 'light', altM: GROUND + 200 });
GROUND = 1500;
SDAFlightSim._frame(1 / 60);
return { flying: SDAFlightSim.isFlying(), alt: SDAFlightSim.state().altM };
""",
    "terrain": """
var calls = [];
window.SDAMapTools = {
  setTerrain: function (on) { calls.push(on); return Promise.resolve(true); } };
var t = flySetup({ flat: true });
SDAFlightSim.start({ aircraft: 'light' });
await settle();
return { calls: calls, text: t.mount.textContent };
""",
    "far_side": """
var t = flySetup();
SDAFlightSim.start({ aircraft: 'light', altM: GROUND + 300 });
for (var i = 0; i < 120; i++) SDAFlightSim._frame(1 / 60);
GROUND = -6371000;
for (i = 0; i < 30; i++) SDAFlightSim._frame(1 / 60);
return { flying: SDAFlightSim.isFlying(), hud: hudText() };
""",
    "pick": """
var t = flySetup();
SDAFlightSim.start({ aircraft: 'jet' });
return SDAFlightSim.pickInfo();
""",
    "shortcut": """
var t = flySetup();
var ev = { code: 'KeyA', key: 'a', ctrlKey: true, altKey: true, target: document.body,
  preventDefault: function () { ev.prevented = true; }, stopPropagation: function () {} };
fireWin('keydown', ev);
return { flying: SDAFlightSim.isFlying(), prevented: !!ev.prevented };
""",
}


@pytest.fixture(scope="module")
def ran(tmp_path_factory):
    return run_scenarios(tmp_path_factory.mktemp("flightsim"), ["flightsim.js"], SCENARIOS,
                         extra_prelude=EXTRA)


@needs_node
def test_level_flight_holds_heading(ran):
    assert value(ran, "level") == {"heading": 90.0, "alt": 1000.0}


@needs_node
def test_turn_rate_at_30_deg_bank(ran):
    assert value(ran, "turn") == pytest.approx(4.634, abs=0.01)    # deg/s at 70 m/s


@needs_node
def test_climb_rate_at_5_deg(ran):
    assert value(ran, "climb") == pytest.approx(6.101, abs=0.01)   # m/s at 70 m/s


@needs_node
def test_heading_wraps(ran):
    assert value(ran, "wrap") == pytest.approx(1.0, abs=0.1)        # 359 plus 2 deg of turn


@needs_node
def test_aircraft_table(ran):
    assert value(ran, "aircraft") == {"light": [70, 30, 90], "jet": [250, 70, 600]}


@needs_node
def test_roll_and_pitch_limits(ran):
    r = value(ran, "limits")
    assert r["up"] == {"pitch": 30, "roll": 60}
    assert r["down"] == {"pitch": -30, "roll": -60}
    assert 0 <= r["heading"] < 360


@needs_node
def test_speed_eases_two_percent_a_step_within_the_envelope(ran):
    r = value(ran, "ease")
    assert r["first"] == pytest.approx(50.4, abs=1e-9)
    assert r["max"] <= 90 and r["maxTarget"] == 90
    assert r["min"] == pytest.approx(30, abs=0.01)


@needs_node
def test_position_moves_on_the_sphere_and_across_the_antimeridian(ran):
    r = value(ran, "sphere")
    assert r["R"] == R and r["g"] == G
    assert r["dlat"] == pytest.approx(math.degrees(70 / R), rel=1e-9)
    assert r["lon"] == pytest.approx(179.9999, abs=1e-9)
    assert -180 <= r["eastLon"] < -179.99


@needs_node
def test_start_from_the_camera_spot(ran):
    r = value(ran, "start")
    assert r["ok"] and r["flying"]
    assert r["lon"] == pytest.approx(8.52) and r["lat"] == pytest.approx(12.0)
    assert r["alt"] == pytest.approx(945) and r["heading"] == pytest.approx(90)
    assert r["speed"] == 70
    assert r["inputs"] is False and r["hud"] and r["flyingClass"] and r["cam"]


@needs_node
def test_start_altitude_is_kept_flyable(ran):
    r = value(ran, "clamp_start")
    assert r["high"] == pytest.approx(480 + 9000)    # globe view starts at the jet's ceiling
    assert r["low"] == pytest.approx(480 + 150)      # never inside the hill


@needs_node
def test_keys_fly_the_aircraft_and_page_shortcuts_stay_quiet(ran):
    r = value(ran, "keys")
    assert r["roll"] > 30
    assert r["turned"] > 95
    assert r["pitched"] > 5                           # S lifts the nose, as in Google Earth
    assert r["fast"] > 75
    assert r["prevented"] and r["swallowedS"] and r["swallowedOther"]
    assert not r["otherPrevented"]


@needs_node
def test_hud_speaks_knots_feet_heading_and_vertical_speed(ran):
    r = value(ran, "hud")
    assert "136 KT" in r["text"]
    assert "5,000 FT" in r["text"]
    assert "HDG 090" in r["text"]
    assert "VS" in r["text"] and "FPM" in r["text"]
    assert r["knots"] == "136" and r["feet"] == "5,000" and r["fpm"] == "+1,000"
    assert r["hdg"] == "360" and r["hdg2"] == "004"


@needs_node
def test_escape_ends_the_flight_and_gives_the_page_back(ran):
    r = value(ran, "esc")
    assert not r["flying"] and r["inputs"] is True
    assert not r["hud"] and not r["flyingClass"]
    assert r["prevented"] and r["pageKeysBack"]
    assert "Flight ended" in r["status"]


@needs_node
def test_crash_says_where(ran):
    r = value(ran, "crash")
    assert not r["flying"] and r["inputs"] is True
    assert r["first"].startswith("Crashed at 12.0")
    assert r["final"] == "Crashed at Kano, Kano State, Nigeria"
    assert any("/api/geocode/reverse?lat=12.0" in u for u in r["requests"])
    assert r["site"]["name"] == "Crash site"
    assert ["Place", "Kano, Kano State, Nigeria"] in r["site"]["rows"]
    assert "Crashed at Kano" in r["card"]


@needs_node
def test_crash_without_a_place_name_keeps_the_coordinates(ran):
    assert value(ran, "crash_offline").startswith("Crashed at 12.0")


@needs_node
def test_terrain_arriving_under_a_new_flight_lifts_it(ran):
    r = value(ran, "spawn_lift")
    assert r["flying"] and r["alt"] >= 1500 + 150 - 1


@needs_node
def test_flat_globe_turns_the_free_terrain_on_and_says_so(ran):
    r = value(ran, "terrain")
    assert r["calls"] == [True]
    assert "Terrain on" in r["text"]


@needs_node
def test_a_pick_ray_from_the_far_side_of_the_planet_is_not_ground(ran):
    r = value(ran, "far_side")
    assert r["flying"]
    assert "AGL 984 FT" in r["hud"]                   # 300 m over the last good ground


@needs_node
def test_aircraft_says_what_it_is(ran):
    r = value(ran, "pick")
    assert r["type"] == "Your aircraft"
    assert r["name"].startswith("Jet")
    labels = [row[0] for row in r["rows"]]
    assert "Model" in labels and "Speed" in labels


@needs_node
def test_ctrl_alt_a_starts_a_flight_like_google_earth(ran):
    r = value(ran, "shortcut")
    assert r["flying"] and r["prevented"]


def test_registered_in_worldview():
    html = (Path(JS_DIR).parent.parent / "worldview.html").read_text(encoding="utf-8")
    assert "{ global: 'SDAFlightSim', mount: 'ext-flightsim' }" in html
    assert '<div id="ext-flightsim"></div>' in html
    assert '<script src="static/js/flightsim.js"></script>' in html
