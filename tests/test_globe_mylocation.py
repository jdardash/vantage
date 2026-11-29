"""Tests for the my-location globe module (static/js/mylocation.js).

Runs under Node's `vm` with the DOM stub and fake Cesium from tests/globe_vm.py, with a
fake navigator (geolocation and Web Serial). The module must never send the position
anywhere: the source is checked for every network and storage API, and the fake `fetch`
must see no request while positions arrive.
"""

from __future__ import annotations

import re
from functools import reduce
from pathlib import Path

import pytest

from tests.globe_vm import JS_DIR, NODE, run_scenarios, value

needs_node = pytest.mark.skipif(NODE is None, reason="node is not installed")


def nmea(body: str) -> str:
    """A sentence with its checksum (XOR of every character between $ and *)."""
    return f"${body}*{reduce(lambda a, c: a ^ ord(c), body, 0):02X}"


GGA = "$GPGGA,123519,4807.038,N,01131.000,E,1,08,0.9,545.4,M,46.9,M,,*47"
RMC = "$GPRMC,123519,A,4807.038,N,01131.000,E,022.4,084.4,230394,003.1,W*6A"
RMC_SW = nmea("GPRMC,081836,A,3751.65,S,14507.36,W,000.0,360.0,130998,011.3,E")
GN_GGA = nmea("GNGGA,001043.00,4404.14036,N,12118.85961,W,1,12,0.98,1113.0,M,-21.3,M,,")
LOG = "\n".join([
    nmea("GPGGA,120000,5130.000,N,00007.500,W,1,08,1.0,35.0,M,47.0,M,,"),
    nmea("GPRMC,120000,A,5130.000,N,00007.500,W,003.0,090.0,150626,,"),
    nmea("GPGSA,A,3,04,05,,09,12,,,24,,,,,2.5,1.3,2.1"),
    nmea("GPRMC,120001,A,5130.000,N,00007.400,W,003.0,090.0,150626,,"),
    nmea("GPGGA,120001,5130.000,N,00007.400,W,1,08,1.0,36.0,M,47.0,M,,"),
    nmea("GPRMC,120002,A,5130.000,N,00007.300,W,003.0,090.0,150626,,"),
    "garbage line",
])

EXTRA = r"""
var v = makeViewer();
var INTEL = [];
var ctx = { viewer: v, mount: new El('div'), addIntelItem: function (t) { INTEL.push(t); } };
var WATCH = { calls: 0, cleared: [], ok: null, err: null };
window.navigator = { geolocation: {
  watchPosition: function (ok, err, opts) { WATCH.calls++; WATCH.ok = ok; WATCH.err = err;
    WATCH.opts = opts; return 7; },
  clearWatch: function (id) { WATCH.cleared.push(id); } } };
function prop(p) { return p && typeof p.getValue === 'function' ? p.getValue() : p; }
function rowsOf(e) { var o = {}; prop(e.properties.detail_rows).forEach(function (r) {
  o[r[0]] = r[1]; }); return o; }
function mine() { return v.dataSources.list.filter(function (d) {
  return d.name === 'mylocation'; })[0]; }
function text(cls) { return byClass(ctx.mount, cls).map(function (e) { return e.textContent; }); }
var POS = { coords: { latitude: 51.5, longitude: -0.12, accuracy: 18, altitude: 30, speed: null,
  heading: null },
  timestamp: Date.parse('2026-11-23T10:00:00Z') };
"""

SCENARIOS: dict[str, str] = {
    "gga": f"return SDAMyLocation.parseNmea({GGA!r});",
    "rmc": f"return SDAMyLocation.parseNmea({RMC!r});",
    "rmc_sw": f"return SDAMyLocation.parseNmea({RMC_SW!r});",
    "gn": f"return SDAMyLocation.parseNmea({GN_GGA!r});",
    "rejects": r"""
        var P = SDAMyLocation.parseNmea;
        return [
          P('$GPGGA,123519,4807.038,N,01131.000,E,1,08,0.9,545.4,M,46.9,M,,*48'),
          P('$GPGGA,123519,4807.038,N,01131.000,E,0,08,0.9,545.4,M,46.9,M,,'),
          P('$GPRMC,123519,V,4807.038,N,01131.000,E,022.4,084.4,230394,003.1,W'),
          P('$GPGSA,A,3,04,05,,09,12,,,24,,,,,2.5,1.3,2.1*39'),
          P('$GPGGA,123519,4807.038,X,01131.000,E,1,08,0.9,545.4,M,46.9,M,,'),
          P('$GPGGA,123519,4867.038,N,01131.000,E,1,08,0.9,545.4,M,46.9,M,,'),
          P('hello'), P(null), P(undefined), P('')
        ];
    """,
    "browser_fix": r"""
        SDAMyLocation.init(ctx);
        var before = WATCH.calls;
        buttonNamed(ctx.mount, 'MY LOCATION').fire('click');
        var after = WATCH.calls;
        WATCH.ok(POS);
        var ents = mine().entities.values;
        var dot = ents.filter(function (e) { return e.point; })[0];
        var circle = ents.filter(function (e) { return e.ellipse; })[0];
        var untyped = ents.filter(function (e) {
          return prop(e.properties.type) !== 'My location'; });
        var rows = rowsOf(dot);
        return { before: before, after: after, highAcc: WATCH.opts.enableHighAccuracy,
          requests: REQUESTS.length, current: SDAMyLocation.current(), name: dot.name,
          type: prop(dot.properties.type), rows: rows, untyped: untyped.length,
          radius: circle.ellipse.semiMajorAxis.getValue(), flew: !!v.camera.flown,
          fix: text('ml-fix')[0], note: text('ml-note')[0] };
    """,
    "denied": r"""
        SDAMyLocation.init(ctx);
        SDAMyLocation.start();
        WATCH.err({ code: 1, message: 'User denied Geolocation' });
        return { status: text('ml-status')[0], cleared: WATCH.cleared,
          current: SDAMyLocation.current() };
    """,
    "refused_panel_shut": r"""
        window.SDAEarthUI = { said: [], snack: function (t) { this.said.push(t); return true; } };
        SDAMyLocation.init(ctx);
        SDAMyLocation.start();
        var before = window.SDAEarthUI.said.length;
        WATCH.err({ code: 1 });
        window.isSecureContext = false;
        SDAMyLocation.start();
        return { before: before, said: window.SDAEarthUI.said };
    """,
    "insecure": r"""
        window.isSecureContext = false;
        SDAMyLocation.init(ctx);
        SDAMyLocation.start();
        return { calls: WATCH.calls, status: text('ml-status')[0] };
    """,
    "follow_and_stop": r"""
        SDAMyLocation.init(ctx);
        SDAMyLocation.start();
        WATCH.ok(POS);
        v.camera.flown = null;
        SDAMyLocation.follow(true);
        var followFly = !!v.camera.flown;
        v.camera.flown = null;
        WATCH.ok({ coords: { latitude: 51.501, longitude: -0.12, accuracy: 10 },
          timestamp: POS.timestamp + 5000 });
        var moved = !!v.camera.flown;
        var trail = SDAMyLocation.trail().length;
        buttonNamed(ctx.mount, 'STOP').fire('click');
        return { followFly: followFly, moved: moved, trail: trail, cleared: WATCH.cleared,
          current: SDAMyLocation.current(), left: mine().entities.values.length,
          status: text('ml-status')[0], requests: REQUESTS.length };
    """,
    "serial": r"""
        var CHUNKS = [%(serial_chunks)s];
        var OPENED = null;
        var reader = { read: function () {
            return Promise.resolve(CHUNKS.length ? { done: false, value: CHUNKS.shift() } : {
              done: true }); },
          cancel: function () { return Promise.resolve(); }, releaseLock: function () {} };
        var port = { open: function (o) { OPENED = o; return Promise.resolve(); },
          close: function () { return Promise.resolve(); },
          readable: { pipeThrough: function () { return { getReader: function () {
            return reader; } }; } } };
        window.navigator.serial = { requestPort: function () { return Promise.resolve(port); } };
        window.TextDecoderStream = function () {};
        SDAMyLocation.init(ctx);
        var sel = byTag(ctx.mount, 'SELECT')[0];
        sel.value = '9600';
        buttonNamed(ctx.mount, 'CONNECT GPS (NMEA)').fire('click');
        await settle();
        var cur = SDAMyLocation.current();
        var dot = mine().entities.values.filter(function (e) { return e.point; })[0];
        return { opened: OPENED, current: cur, rows: rowsOf(dot), requests: REQUESTS.length };
    """,
    "no_serial": r"""
        SDAMyLocation.init(ctx);
        await SDAMyLocation.connectGps();
        return text('ml-status')[0];
    """,
    "log": r"""
        SDAMyLocation.init(ctx);
        var t = SDAMyLocation.loadNmeaLog(%(log)s, 'walk.nmea');
        var line = mine().entities.values.filter(function (e) { return e.polyline; })[0];
        return { n: t.points.length, first: t.points[0], last: t.points[t.points.length - 1],
          dist: Math.round(t.distanceM), type: prop(line.properties.type), rows: rowsOf(line),
          name: line.name, status: text('ml-status')[0],
          empty: SDAMyLocation.loadNmeaLog('nothing here', 'x.txt'),
            emptyStatus: text('ml-status')[0] };
    """,
}
SCENARIOS["serial"] = SCENARIOS["serial"] % {
    "serial_chunks": ", ".join(
        repr(c) for c in [GGA[:30], GGA[30:] + "\r\n" + RMC[:10], RMC[10:] + "\r\n"]),
}
SCENARIOS["log"] = SCENARIOS["log"] % {"log": repr(LOG)}


@pytest.fixture(scope="module")
def ran(tmp_path_factory):
    if NODE is None:
        pytest.skip("node is not installed")
    return run_scenarios(tmp_path_factory.mktemp("mylocation"), ["mylocation.js"],
                         SCENARIOS, EXTRA)


@needs_node
def test_parse_gga(ran):
    r = value(ran, "gga")
    assert r["kind"] == "GGA" and r["time"] == "12:35:19"
    assert r["lat"] == pytest.approx(48 + 7.038 / 60, abs=1e-9)
    assert r["lon"] == pytest.approx(11 + 31.0 / 60, abs=1e-9)
    assert r["alt_m"] == 545.4 and r["hdop"] == 0.9 and r["sats"] == 8 and r["quality"] == 1


@needs_node
def test_parse_rmc(ran):
    r = value(ran, "rmc")
    assert r["kind"] == "RMC" and r["time"] == "1994-03-23T12:35:19Z"
    assert r["lat"] == pytest.approx(48.1173) and r["alt_m"] is None
    assert r["speed_kn"] == 22.4 and r["course_deg"] == 84.4


@needs_node
def test_parse_rmc_south_west(ran):
    r = value(ran, "rmc_sw")
    assert r["lat"] == pytest.approx(-(37 + 51.65 / 60), abs=1e-9)
    assert r["lon"] == pytest.approx(-(145 + 7.36 / 60), abs=1e-9)
    assert r["time"] == "1998-09-13T08:18:36Z"


@needs_node
def test_parse_newer_talkers(ran):
    r = value(ran, "gn")
    assert r["talker"] == "GN" and r["lon"] == pytest.approx(-(121 + 18.85961 / 60))
    assert r["alt_m"] == 1113.0 and r["time"] == "00:10:43.00"


@needs_node
def test_parse_rejects(ran):
    assert value(ran, "rejects") == [None] * 10


def test_location_never_posted():
    src = (JS_DIR / "mylocation.js").read_text(encoding="utf-8")
    code = re.sub(r"//[^\n]*", "", src)
    for api in ("fetch(", "XMLHttpRequest", "sendBeacon", "WebSocket", "EventSource",
                "localStorage", "sessionStorage", "indexedDB", "document.cookie", "postMessage",
                "ctx.api", "/api/"):
        assert api not in code, f"mylocation.js must not use {api}"


@needs_node
def test_location_never_posted_at_runtime(ran):
    r = value(ran, "browser_fix")
    assert r["requests"] == 0
    assert value(ran, "follow_and_stop")["requests"] == 0
    assert value(ran, "serial")["requests"] == 0


@needs_node
def test_permission_asked_only_on_click_and_dot_drawn(ran):
    r = value(ran, "browser_fix")
    assert r["before"] == 0 and r["after"] == 1 and r["highAcc"] is True
    assert r["current"] == {"lat": 51.5, "lon": -0.12, "alt_m": 30, "accuracy_m": 18,
                            "source": "browser"}
    assert r["name"] == "My location" and r["type"] == "My location" and r["untyped"] == 0
    assert r["rows"]["POSITION"] == "51.500000 N, 0.120000 W"
    assert r["rows"]["ACCURACY"] == "+/- 18 m"
    assert r["rows"]["SOURCE"] == "This browser (Geolocation API)"
    assert r["rows"]["PRIVACY"] == "Shown in this page only; never sent to the server"
    assert r["radius"] == 18 and r["flew"] is True
    assert r["fix"] == "51.500000 N, 0.120000 W, +/- 18 m, 30 m up (browser)"
    assert "never sent to the server" in r["note"]


@needs_node
def test_denied_and_insecure_say_so(ran):
    r = value(ran, "denied")
    assert r["status"].startswith("Location permission was refused")
    assert r["cleared"] == [7] and r["current"] is None
    assert "site settings" in r["status"]
    i = value(ran, "insecure")
    assert i["calls"] == 0 and "secure pages" in i["status"]


@needs_node
def test_a_refusal_is_said_over_the_globe_with_the_panel_shut(ran):
    r = value(ran, "refused_panel_shut")
    assert r["before"] == 0 and len(r["said"]) == 2
    assert r["said"][0].startswith("Location permission was refused")
    assert "secure pages" in r["said"][1]


@needs_node
def test_follow_then_stop_clears_everything(ran):
    r = value(ran, "follow_and_stop")
    assert r["followFly"] is True and r["moved"] is True and r["trail"] == 2
    assert r["cleared"] == [7] and r["current"] is None and r["left"] == 0
    assert "cleared from this page" in r["status"]


@needs_node
def test_serial_gps_reads_nmea(ran):
    r = value(ran, "serial")
    assert r["opened"] == {"baudRate": 9600}
    assert r["current"]["source"] == "serial"
    assert r["current"]["lat"] == pytest.approx(48.1173) and r["current"]["alt_m"] == 545.4
    assert r["current"]["accuracy_m"] == pytest.approx(4.5)
    assert r["rows"]["SOURCE"] == "GPS over serial (NMEA)"
    assert r["rows"]["ACCURACY"] == "+/- 5 m (estimate from HDOP)"
    assert r["rows"]["SPEED"] == "41.5 km/h"


@needs_node
def test_no_web_serial_says_which_browsers(ran):
    assert value(ran, "no_serial") == (
        "CONNECT GPS needs Web Serial, which only Chrome and Edge have.")


@needs_node
def test_nmea_log_becomes_a_track(ran):
    r = value(ran, "log")
    assert r["n"] == 3
    assert r["first"] == {"lat": 51.5, "lon": -0.125, "alt_m": 35, "time": "2026-06-15T12:00:00Z"}
    assert r["last"]["time"] == "2026-06-15T12:00:02Z"
    assert 220 < r["dist"] < 240
    assert r["type"] == "GPS track" and r["name"] == "GPS track: walk.nmea"
    assert r["rows"]["FIXES"] == "3" and r["rows"]["FROM"] == "2026-06-15 12:00:00Z"
    assert "3 fixes" in r["status"]
    assert r["empty"] is None and "fewer than two dated fixes" in r["emptyStatus"]


def test_nmea_helper_checksums():
    assert nmea("GPGGA,123519,4807.038,N,01131.000,E,1,08,0.9,545.4,M,46.9,M,,") == GGA
    assert Path(JS_DIR / "mylocation.js").exists()
