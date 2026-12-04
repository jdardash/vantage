"""Tests for the sky view module (static/js/skyview.js) and its star data.

The module runs under Node's `vm` against a DOM stub, a fake Cesium that does
real vector maths on a spherical Earth, and a fake astronomy-engine that returns
a rotation matrix recorded from the real library (astronomy-engine 2.1.19,
Rotation_EQJ_HOR for 30.27 N 97.74 W at 2026-11-20T04:00Z). Comparing the
module's frame handling against that recorded output checks the one thing that
is easy to get wrong: astronomy-engine's horizontal frame is x north, y west,
z up, and its rotation matrices are applied column-wise. Skips without Node.
"""

from __future__ import annotations

import json
import shutil
import subprocess
from pathlib import Path

import pytest

NODE = shutil.which("node")
STATIC = Path(__file__).resolve().parent.parent / "src" / "sda" / "templates" / "static"
MODULE = STATIC / "js" / "skyview.js"
SKY_JSON = STATIC / "data" / "sky.json"

# Recorded from astronomy-engine 2.1.19 (see the module docstring).
ROT = [
    [-0.467992222914, 0.360073042424, 0.807050607714],
    [-0.181480734763, -0.932923660586, 0.310995476541],
    [0.864897694645, -0.000920672896, 0.501947338034],
]
SIRIUS = {"ra": 101.287, "dec": -16.716, "az": 109.36, "el": -0.204}
VEGA = {"ra": 279.2347, "dec": 38.7837, "az": 309.252, "el": 10.142}

# --- B16 fixtures: fainter stars, deep sky, comets and lookups ---------------------
SKY8_JSON = STATIC / "data" / "sky8.json"
DSO_JSON = STATIC / "data" / "dso.json"
SMALLBODIES = Path(__file__).resolve().parent / "data" / "smallbodies"
SKY8_FIXTURE = {"fields": ["ra", "dec", "mag", "bv"], "scale": [100, 100, 10, 10],
                "stars": [1000, 1000, 60, 5, 2000, -500, 75, 12, 3000, 2000, 79, -1]}
DSO_FIXTURE = {
    "fields": ["ra", "dec", "type", "mag", "maj_arcmin", "min_arcmin", "pa_deg", "id",
               "messier", "name", "const"],
    "objects": [
        [10.6848, 41.2691, "G", 3.44, 177.83, 69.66, 35.0, "NGC 224", 31, "Andromeda Galaxy",
         "And"],
        [314.6982, 44.3214, "HII", 4.0, 120.0, 100.0, None, "NGC 7000", 0,
         "North America Nebula", "Cyg"],
        [269.6393, 66.6332, "PN", 8.1, 0.33, 0.33, None, "NGC 6543", 0, "Cat's Eye Nebula",
         "Dra"],
    ],
}


def _comet_elements() -> dict:
    from sda.smallbodies import parse_cometels

    text = (SMALLBODIES / "CometEls.txt").read_text(encoding="utf-8")
    keep = ("q", "e", "i", "node", "peri", "tp_jd", "epoch_jd", "h", "n")
    return {e.designation: {k: getattr(e, k) for k in keep} for e in parse_cometels(text)}


ELEMENTS = _comet_elements()
COMETS_FIXTURE = {
    "elements_epoch": "2026-11-23", "label": "osculating elements, approximate",
    "comets": [
        {"designation": "161P", "name": "161P/Hartley-IRAS", "mag": 12.1, "mag_source": "COBS",
         "perihelion": "2026-11-27", "elements": ELEMENTS["161P"]},
        {"designation": "C/2024 J3", "name": "C/2024 J3 (ATLAS)", "mag": 14.1,
         "mag_source": "MPC H, n", "perihelion": "2026-11-25",
         "elements": ELEMENTS["C/2024 J3"]},
    ],
}
LOOKUP_FIXTURES = {
    "ceres": {"status": 200, "body": {
        "status": "ok", "name": "1 Ceres (A801 AA)", "designation": "1", "kind": "asteroid",
        "orbit_class": "Main-belt Asteroid", "neo": False, "pha": False, "h": 3.34,
        "diameter_km": 939.4, "elements": None,
        "ephemeris": [
            {"t": "2026-11-20T03:00:00Z", "ra_deg": 30.0, "dec_deg": 35.0, "mag": 7.8,
             "delta_au": 1.95},
            {"t": "2026-11-20T05:00:00Z", "ra_deg": 30.2, "dec_deg": 35.1, "mag": 7.8,
             "delta_au": 1.95}]}},
    "halley": {"status": 200, "body": {"status": "ambiguous", "matches": [
        {"name": "2688 Halley (1982 HG1)", "designation": "2688"},
        {"name": "1P/Halley", "designation": "1P"}]}},
    "*": {"status": 404, "body": {"detail": "JPL's Small-Body Database has nothing called 'zz'."}},
}
# JPL Horizons 2026-11-24 00:00 TT: geocentric astrometric RA/Dec, and the Earth (AU)
HORIZONS_REF = {"jd": 2461368.5,
                "earth": [4.736286614273326e-01, 7.949254578135247e-01, 3.445778052505701e-01],
                "2P": [342.81301, 8.93464], "161P": [289.99082, 18.68795],
                "C/2024 J3": [283.52204, 41.13572]}

PRELUDE = r"""
function El(tag) {
  this.tagName = String(tag).toUpperCase();
  this.children = []; this.attrs = {}; this.listeners = {}; this.style = {};
  this.className = ''; this.id = ''; this.parentNode = null; this._text = '';
}
El.prototype.appendChild = function (c) {
  if (c.parentNode) c.parentNode.removeChild(c);
  c.parentNode = this; this.children.push(c); return c;
};
El.prototype.removeChild = function (c) {
  var at = this.children.indexOf(c);
  if (at < 0) throw new Error('removeChild: not a child');
  this.children.splice(at, 1); c.parentNode = null; return c;
};
El.prototype.setAttribute = function (k, v) { this.attrs[k] = String(v); };
El.prototype.getAttribute = function (k) { return k in this.attrs ? this.attrs[k] : null; };
El.prototype.addEventListener = function (t, fn)
  { (this.listeners[t] = this.listeners[t] || []).push(fn); };
El.prototype.removeEventListener = function (t, fn) {
  this.listeners[t] = (this.listeners[t] || []).filter(function (f) { return f !== fn; });
};
Object.defineProperty(El.prototype, 'textContent', {
  get: function () {
    return this._text + this.children.map(function (c) { return c.textContent; }).join('');
  },
  set: function (v) { this.children = []; this._text = String(v); }
});
Object.defineProperty(El.prototype, 'innerHTML', {
  get: function () { throw new Error('innerHTML read'); },
  set: function () { throw new Error('innerHTML used'); }
});
Object.defineProperty(El.prototype, 'classList', {
  get: function () {
    var el = this;
    function list() { return el.className.split(/\s+/).filter(Boolean); }
    function set(names) { el.className = names.join(' '); }
    return {
      contains: function (c) { return list().indexOf(c) >= 0; },
      add: function (c) { if (list().indexOf(c) < 0) set(list().concat(c)); },
      remove: function (c) { set(list().filter(function (x) { return x !== c; })); },
      toggle: function (c, force) {
        var on = force === undefined ? !this.contains(c) : !!force;
        if (on) this.add(c); else this.remove(c);
        return on;
      }
    };
  }
});
El.prototype.has = function (cls) { return this.classList.contains(cls); };
El.prototype.fire = function (type, ev) {
  ev = ev || {}; ev.type = type;
  ev.stopImmediatePropagation = function () { ev.immediate = true; };
  var fns = (this.listeners[type] || []).slice();
  for (var i = 0; i < fns.length; i++) { fns[i].call(this, ev); if (ev.immediate) break; }
  return ev;
};
function all(el, out) {
  out = out || []; out.push(el);
  el.children.forEach(function (c) { all(c, out); });
  return out;
}
function byClass(el, cls) { return all(el).filter(function (x) { return x.has(cls); }); }
function byTag(el, tag) { return all(el).filter(function (x) { return x.tagName === tag; }); }
function buttonNamed(root, text) {
  return byTag(root, 'BUTTON').filter(function (b) { return b.textContent === text; })[0];
}

var document = new El('document');
document.head = new El('head');
document.body = new El('body');
document.createElement = function (tag) { return new El(tag); };
document.getElementById = function (id) {
  var hit = all(this.head).concat(all(this.body)).filter(function (x) { return x.id === id; });
  return hit[0] || null;
};
var window = this;
var winListeners = {};
function addEventListener(t, fn) { (winListeners[t] = winListeners[t] || []).push(fn); }
function removeEventListener(t, fn) {
  winListeners[t] = (winListeners[t] || []).filter(function (f) { return f !== fn; });
}

// ---- fake Cesium: real vector maths on a spherical Earth -------------------
var RE = 6371000;
function V(x, y, z) { this.x = x; this.y = y; this.z = z; }
var Cartesian3 = V;
V.ZERO = new V(0, 0, 0);
V.fromDegrees = function (lon, lat, h) {
  var r = RE + (h || 0), la = lat * Math.PI / 180, lo = lon * Math.PI / 180;
  return new V(r * Math.cos(la) * Math.cos(lo), r * Math.cos(la) * Math.sin(lo),
               r * Math.sin(la));
};
V.clone = function (a) { return new V(a.x, a.y, a.z); };
V.subtract = function (a, b, out) { out.x = a.x - b.x; out.y = a.y - b.y; out.z = a.z - b.z;
  return out; };
V.magnitude = function (a) { return Math.sqrt(a.x * a.x + a.y * a.y + a.z * a.z); };
function M3(a, b, c, d, e, f, g, h, i) { this.r = [[a, b, c], [d, e, f], [g, h, i]]; }
M3.multiply = function (A, B) {
  var o = new M3(0, 0, 0, 0, 0, 0, 0, 0, 0);
  for (var i = 0; i < 3; i++) for (var j = 0; j < 3; j++) {
    o.r[i][j] = A.r[i][0] * B.r[0][j] + A.r[i][1] * B.r[1][j] + A.r[i][2] * B.r[2][j];
  }
  return o;
};
M3.multiplyByVector = function (A, v, out) {
  out = out || new V(0, 0, 0);
  var x = A.r[0][0] * v.x + A.r[0][1] * v.y + A.r[0][2] * v.z;
  var y = A.r[1][0] * v.x + A.r[1][1] * v.y + A.r[1][2] * v.z;
  var z = A.r[2][0] * v.x + A.r[2][1] * v.y + A.r[2][2] * v.z;
  out.x = x; out.y = y; out.z = z; return out;
};
M3.transpose = function (A) {
  var r = A.r;
  return new M3(r[0][0], r[1][0], r[2][0], r[0][1], r[1][1], r[2][1], r[0][2], r[1][2], r[2][2]);
};
var M4 = { IDENTITY: { identity: true },
  fromRotationTranslation: function (R, t) { return { rot: R, t: t }; },
  getMatrix3: function (m4) { return m4.rot; } };
function Coll() { this.items = []; this.show = true; this.modelMatrix = null; }
Coll.prototype.add = function (o) { o.show = o.show === undefined ? true : o.show;
  this.items.push(o); return o; };
Coll.prototype.removeAll = function () { this.items = []; };
function Col(css, a) { this.css = css; this.a = a === undefined ? 1 : a; }
Col.prototype.withAlpha = function (a) { return new Col(this.css, a); };
function Handler() { this.actions = {}; Handler.last = this; }
Handler.prototype.setInputAction = function (fn, type) { this.actions[type] = fn; };
Handler.prototype.destroy = function () { this.destroyed = true; };
var Cesium = {
  Cartesian3: V, Cartesian2: function (x, y) { this.x = x; this.y = y; },
  Cartographic: {
    fromDegrees: function (lon, lat) { return { longitude: lon * Math.PI / 180,
      latitude: lat * Math.PI / 180, height: 0 }; },
    fromCartesian: function (p) {
      var r = V.magnitude(p);
      return { latitude: Math.asin(p.z / r), longitude: Math.atan2(p.y, p.x), height: r - RE };
    }
  },
  Matrix3: M3, Matrix4: M4,
  Transforms: { eastNorthUpToFixedFrame: function (p) {
    var c = Cesium.Cartographic.fromCartesian(p), la = c.latitude, lo = c.longitude;
    var e = [-Math.sin(lo), Math.cos(lo), 0];
    var n = [-Math.sin(la) * Math.cos(lo), -Math.sin(la) * Math.sin(lo), Math.cos(la)];
    var u = [Math.cos(la) * Math.cos(lo), Math.cos(la) * Math.sin(lo), Math.sin(la)];
    return { rot: new M3(e[0], n[0], u[0], e[1], n[1], u[1], e[2], n[2], u[2]), t: p };
  } },
  PointPrimitiveCollection: Coll, LabelCollection: Coll, PolylineCollection: Coll,
  Material: { fromType: function (t, u) { return { type: t, uniforms: u }; } },
  Color: { fromCssColorString: function (c) { return new Col(c); }, BLACK: new Col('#000') },
  LabelStyle: { FILL_AND_OUTLINE: 2 },
  HorizontalOrigin: { LEFT: 1, CENTER: 0 }, VerticalOrigin: { CENTER: 0, BOTTOM: 1 },
  JulianDate: { toDate: function (d) { return d; } },
  ScreenSpaceEventHandler: Handler, ScreenSpaceEventType: { LEFT_CLICK: 'LEFT_CLICK' }
};

function makeViewer() {
  var pre = [];
  var canvas = new El('canvas'); canvas.clientWidth = 1600; canvas.clientHeight = 900;
  return {
    canvas: canvas,
    clock: { currentTime: new Date('2026-11-20T04:00:00Z') },
    trackedEntity: 'tracked',
    scene: {
      primitives: { list: [], add: function (c) { this.list.push(c); return c; } },
      preRender: { addEventListener: function (fn) { pre.push(fn);
        return function () { pre.splice(pre.indexOf(fn), 1); }; } },
      screenSpaceCameraController: { enableInputs: true, enableCollisionDetection: true },
      skyAtmosphere: { show: true }, sun: { show: false }, moon: { show: false },
      globe: { ellipsoid: {}, getHeight: function () { return -36990; },
               enableLighting: false, dynamicAtmosphereLighting: false,
               dynamicAtmosphereLightingFromSun: false }
    },
    camera: {
      positionWC: V.fromDegrees(0, 0, 2e7), directionWC: new V(-1, 0, 0), upWC: new V(0, 0, 1),
      frustum: { fov: 1.0 },
      positionCartographic: { latitude: 0.5, longitude: -1.7, height: 2e7 },
      lookAtTransform: function () {},
      flyTo: function (o) {
        this.flights = (this.flights || 0) + 1; if (o.complete) o.complete();
      },
      pickEllipsoid: function () { return V.fromDegrees(-97.74, 30.27, 0); }
    },
    _pre: pre
  };
}

var ROT = __ROT__;
var Astronomy = {
  Body: { Sun: 'Sun', Moon: 'Moon', Mercury: 'Mercury', Venus: 'Venus', Mars: 'Mars',
          Jupiter: 'Jupiter', Saturn: 'Saturn', Uranus: 'Uranus', Neptune: 'Neptune' },
  Observer: function (lat, lon, h) { this.latitude = lat; this.longitude = lon; this.height = h; },
  Rotation_EQJ_HOR: function () { return { rot: ROT }; },
  Equator: function (body) {
    if (body === 'Sun') return { ra: 15.6, dec: -19.8 };
    if (body === 'Jupiter') return { ra: 148.3293 / 15, dec: 13.6286 };
    return { ra: 3, dec: 10 };
  },
  Illumination: function () { return { mag: -2.135, phase_fraction: 0.7591 }; },
  MoonPhase: function () { return 121.13; },
  // the Earth's heliocentric J2000 position (AU) near 2026-11-20, for comets
  HelioVector: function () { return { x: 0.535, y: 0.776, z: 0.336 }; }
};
// Only the identify scenario installs these two, so every other scenario also
// proves a card survives an astronomy-engine call that is missing.
var AstronomyExtras = {
  Constellation: function (ra, dec) { return { name: dec > 30 ? 'Lyra' : 'Pisces' }; },
  SearchRiseSet: function (body, obs, dir) {
    return dir > 0 ? { date: new Date('2026-11-20T06:30:00Z') } : null;
  }
};

var SKY = { stars: [[101.287, -16.716, -1.46, 0.0], [279.2347, 38.7837, 0.03, 0.0],
                    [10, 10, 5.4, 1.5]],
            named: [[101.287, -16.716, -1.46, 'Sirius'], [279.2347, 38.7837, 0.03, 'Vega']],
            lines: [[10, 10, 20, 20, 30, 25]],
            constellations: [[279, 37, 'Lyra', 1], [90, 0, 'Faint', 3]] };
var SKY8 = __SKY8__;
var DSO = __DSO__;
var COMETS = __COMETS__;
var LOOKUPS = __LOOKUPS__;
var DSO_REAL = __DSO_REAL__;
var ELEMENTS = __ELEMENTS__;
var REF = __REF__;
var REQUESTS = [];
function fetch(url) {
  REQUESTS.push(url);
  var status = 200, body = SKY;
  if (/sky8\.json$/.test(url)) body = SKY8;
  else if (/dso\.json$/.test(url)) body = DSO;
  else if (/smallbodies\/comets/.test(url)) body = COMETS;
  else if (/smallbodies\/lookup/.test(url)) {
    var name = decodeURIComponent(url.split('name=')[1] || '').toLowerCase();
    var hit = LOOKUPS[name] || LOOKUPS['*'];
    status = hit.status; body = hit.body;
  }
  return Promise.resolve({ ok: status === 200, status: status,
    json: function () { return Promise.resolve(JSON.parse(JSON.stringify(body))); } });
}
function tick() { return new Promise(function (r) { setTimeout(r, 0); }); }
async function settle() { for (var i = 0; i < 6; i++) await tick(); }
function makeCtx(satEngine) {
  var feed = [];
  return { feed: feed, ctx: { viewer: makeViewer(), api: '', mount: new El('div'),
    satEngine: satEngine || { byNoradId: {}, selectedId: null },
    addIntelItem: function (t) { feed.push(t); } } };
}
"""

DRIVER = r"""
var vm = require('vm');
var fs = require('fs');
var prelude = fs.readFileSync(process.argv[2], 'utf8');
var modulePath = process.argv[3];
var scenarios = JSON.parse(fs.readFileSync(process.argv[4], 'utf8'));

(async function () {
  var results = {};
  for (var name of Object.keys(scenarios)) {
    try {
      var box = { setTimeout: setTimeout, clearTimeout: clearTimeout, Promise: Promise,
                  JSON: JSON, Math: Math, Date: Date };
      vm.createContext(box);
      vm.runInContext(prelude, box, { filename: 'prelude' });
      vm.runInContext(fs.readFileSync(modulePath, 'utf8'), box, { filename: 'skyview.js' });
      var fn = vm.runInContext('(async function () {\n' + scenarios[name] + '\n})', box,
                               { filename: name });
      var value = await fn();
      if (value === undefined) value = null;
      results[name] = { ok: true, value: JSON.parse(JSON.stringify(value)) };
    } catch (e) {
      results[name] = { ok: false, error: String((e && e.stack) || e) };
    }
  }
  process.stdout.write(JSON.stringify(results));
  process.exit(0);
})();
"""

SCENARIOS: dict[str, str] = {}


def scenario(name: str, body: str) -> None:
    assert name not in SCENARIOS
    SCENARIOS[name] = body


class Ran:
    def __init__(self, raw: dict):
        self._raw = raw

    def __getitem__(self, name: str):
        result = self._raw[name]
        assert result["ok"], result["error"]
        return result["value"]


@pytest.fixture(scope="module")
def ran(tmp_path_factory) -> Ran:
    if NODE is None:
        pytest.skip("node is not installed")
    work = tmp_path_factory.mktemp("skyview")
    (work / "driver.js").write_text(DRIVER, encoding="utf-8")
    prelude = (PRELUDE.replace("__ROT__", json.dumps(ROT))
               .replace("__SKY8__", json.dumps(SKY8_FIXTURE))
               .replace("__DSO__", json.dumps(DSO_FIXTURE))
               .replace("__COMETS__", json.dumps(COMETS_FIXTURE))
               .replace("__LOOKUPS__", json.dumps(LOOKUP_FIXTURES))
               .replace("__DSO_REAL__", DSO_JSON.read_text(encoding="utf-8"))
               .replace("__ELEMENTS__", json.dumps(ELEMENTS))
               .replace("__REF__", json.dumps(HORIZONS_REF)))
    (work / "prelude.js").write_text(prelude, encoding="utf-8")
    (work / "scenarios.json").write_text(json.dumps(SCENARIOS), encoding="utf-8")
    proc = subprocess.run(
        [NODE, str(work / "driver.js"), str(work / "prelude.js"), MODULE.as_posix(),
         str(work / "scenarios.json")],
        capture_output=True, text=True, timeout=60, check=False,
    )
    assert proc.returncode == 0, proc.stderr
    return Ran(json.loads(proc.stdout))


# --- frames and geometry ---------------------------------------------------------

scenario("frames", r"""
  var S = window.SDASkyView;
  function enuOf(ra, dec) {
    var rows = S.eqjToEnuRows(ROT), v = S.eqjVector(ra, dec);
    return rows.map(function (r) { return r[0] * v[0] + r[1] * v[1] + r[2] * v[2]; });
  }
  var viaRotate = S.horToEnu(S.rotate(ROT, S.eqjVector(101.287, -16.716)));
  return {
    sirius: S.azElOf(enuOf(101.287, -16.716)),
    vega: S.azElOf(enuOf(279.2347, 38.7837)),
    jupiter: S.azElOf(enuOf(148.3293, 13.6286)),
    agree: viaRotate.map(function (x, i) { return Math.abs(x - enuOf(101.287, -16.716)[i]); }),
  };
""")


def test_frame_matches_astronomy_engine(ran):
    r = ran["frames"]
    for got, want in ((r["sirius"], SIRIUS), (r["vega"], VEGA)):
        assert abs(got["az"] - want["az"]) < 0.05
        assert abs(got["el"] - want["el"]) < 0.05
    # Jupiter's recorded horizon position (aberration and parallax included): 57.23, -22.99
    assert abs(r["jupiter"]["az"] - 57.23) < 0.1 and abs(r["jupiter"]["el"] + 22.99) < 0.1
    assert max(r["agree"]) < 1e-12


scenario("basis", r"""
  var S = window.SDASkyView;
  function cross(a, b) { return [a[1] * b[2] - a[2] * b[1], a[2] * b[0] - a[0] * b[2],
                                 a[0] * b[1] - a[1] * b[0]]; }
  function dot(a, b) { return a[0] * b[0] + a[1] * b[1] + a[2] * b[2]; }
  var worst = 0;
  [[0, 0], [90, 30], [200, 60], [315, 89.9], [10, 90], [123, -15]].forEach(function (a) {
    var d = S.enuDirection(a[0], a[1]), b = S.levelBasis(a[0], a[1]);
    var c = cross(d, b.up);
    worst = Math.max(worst, Math.abs(dot(d, b.up)), Math.abs(dot(d, b.right)),
      Math.abs(dot(b.up, b.right)), Math.abs(c[0] - b.right[0]), Math.abs(c[1] - b.right[1]),
      Math.abs(c[2] - b.right[2]), Math.abs(dot(b.up, b.up) - 1));
  });
  var round = S.azElOf(S.enuDirection(250, 40));
  return {
    worst: worst, round: round,
    fov: [S.fovFromFovy(1, 16 / 9), S.fovFromFovy(1, 0.5)],
    compass: [0, 11, 12, 45, 90, 180, 269, 359.9].map(S.compassPoint)
  };
""")


def test_camera_basis_is_orthonormal_up_to_the_zenith(ran):
    r = ran["basis"]
    assert r["worst"] < 1e-12
    assert abs(r["round"]["az"] - 250) < 1e-9 and abs(r["round"]["el"] - 40) < 1e-9
    assert r["fov"][0] > 1 and r["fov"][1] == 1
    assert r["compass"] == ["N", "N", "NNE", "NE", "E", "S", "W", "N"]


scenario("sky_rules", r"""
  var S = window.SDASkyView;
  return {
    limits: [-30, -15, -8, -3, 10].map(function (a) { return S.limitingMag(a, false); }),
    noDay: S.limitingMag(40, true),
    states: [-30, -15, -8, -3, 10].map(S.skyState),
    phases: [0, 45, 90, 135, 180, 225, 270, 315, 359].map(S.moonPhaseName),
    sizes: [-1.46, 0, 3, 5.5].map(S.starSize),
    colors: [-0.2, 0.1, 0.5, 0.8, 1.2, 1.8].map(S.starColor),
    near: S.nearestTarget([{ name: 'Far', enu: [1, 0, 0], priority: 0 },
                           { name: 'Close', enu: [0, 1, 0.02], priority: 1 }], [0, 1, 0], 4),
    none: S.nearestTarget([{ name: 'Far', enu: [1, 0, 0] }], [0, 1, 0], 4),
    // A star 0.1 deg off and a satellite 1 deg off, reach 3.3 deg: the star.
    onStar: S.nearestTarget([off('Sat', 1, -1), off('Star', 0.1, 1)], [0, 1, 0], 3.3).name,
    // A satellite 0.3 deg off and a star 0.4 deg the other way: a near tie the
    // satellite takes.
    tie: S.nearestTarget([off('Sat', 0.3, -1), off('Star', -0.4, 1)], [0, 1, 0], 3.3).name
  };
  // A target `deg` degrees from straight ahead ([0, 1, 0]).
  function off(name, deg, priority) {
    var r = deg * Math.PI / 180;
    return { name: name, enu: [Math.sin(r), Math.cos(r), 0], priority: priority };
  }
""")


def test_sky_rules(ran):
    r = ran["sky_rules"]
    assert r["limits"] == [5.5, 4.5, 3.0, 1.5, -1.5] and r["noDay"] == 5.5
    assert r["states"] == ["Night", "Astronomical twilight", "Nautical twilight",
                           "Civil twilight", "Day"]
    assert r["phases"] == ["New moon", "Waxing crescent", "First quarter", "Waxing gibbous",
                           "Full moon", "Waning gibbous", "Last quarter", "Waning crescent",
                           "New moon"]
    sizes = r["sizes"]
    assert sizes == sorted(sizes, reverse=True) and sizes[-1] >= 1.4
    assert len(set(r["colors"])) == 6
    assert r["near"]["name"] == "Close" and r["none"] is None
    # A click dead on a star names the star even with a satellite a degree away;
    # the satellite only wins a near tie.
    assert r["onStar"] == "Star" and r["tie"] == "Sat"


# --- the module on a fake globe ------------------------------------------------------

scenario("panel", r"""
  var k = makeCtx();
  var ok = window.SDASkyView.init(k.ctx);
  var labels = byTag(k.ctx.mount, 'BUTTON').map(function (b) { return b.textContent; });
  buttonNamed(k.ctx.mount, 'UNDER SAT').fire('click');
  var noSat = byClass(k.ctx.mount, 'sky-status')[0].textContent;
  var bad = await window.SDASkyView.enter({ lat: NaN, lon: 0 });
  return { ok: ok, labels: labels, noSat: noSat, bad: bad,
    status: byClass(k.ctx.mount, 'sky-status')[0].textContent,
    hud: byClass(document.body, 'sky-hud')[0].style.display || '',
    requests: REQUESTS.length, active: window.SDASkyView.isActive() };
""")


def test_panel_mounts_and_refuses_bad_input(ran):
    r = ran["panel"]
    assert r["ok"] is True
    assert r["labels"] == ["LOOK UP HERE", "PICK A SPOT", "MY LOCATION", "UNDER SAT", "FIND"]
    assert r["noSat"] == "Select a satellite on the globe first."
    assert r["bad"] is False and r["status"] == "No position to stand on."
    assert r["hud"] == "" and r["requests"] == 0 and r["active"] is False


scenario("enter_exit", r"""
  var iss = { name: 'ISS (ZARYA)', point: { show: true,
    position: Cesium.Cartesian3.fromDegrees(-97.5, 30.5, 420000) } };
  var low = { name: 'LOW', point: { show: true,
    position: Cesium.Cartesian3.fromDegrees(-60, 10, 500000) } };
  var pageLabels = { show: true };
  var k = makeCtx({ byNoradId: { 25544: iss, 1: low }, selectedId: null, labels: pageLabels });
  var v = k.ctx.viewer;
  window.SDASkyView.init(k.ctx);
  window.Astronomy = Astronomy;
  buttonNamed(k.ctx.mount, 'LOOK UP HERE').fire('click');
  await settle();
  var active = window.SDASkyView.isActive();
  var ssc = v.scene.screenSpaceCameraController;
  var during = { inputs: ssc.enableInputs, collision: ssc.enableCollisionDetection,
    moon: v.scene.moon.show, sun: v.scene.sun.show, tracked: v.trackedEntity || null };
  var g = v.scene.globe;
  var lit = [g.enableLighting, g.dynamicAtmosphereLighting, g.dynamicAtmosphereLightingFromSun,
             pageLabels.show];
  v._pre.forEach(function (fn) { fn(); });
  var nightGlow = v.scene.skyAtmosphere.show;
  var prims = v.scene.primitives.list;
  var stars = prims[0], labels = prims[3], satLabels = prims[6];
  var shownSats = satLabels.items.filter(function (l) { return l.show; })
    .map(function (l) { return l.text; });
  var bodyLabels = labels.items.map(function (l) { return l.text; });
  var hud = byClass(document.body, 'sky-hud')[0];
  var read = byClass(hud, 'sky-read')[0].textContent;
  var sunRead = byClass(hud, 'sky-dim')[0].textContent;
  var starsShown = stars.items.map(function (p) { return p.show; });
  var cameraDir = v.camera.direction;
  // a drag to the right turns the view left (towards smaller azimuth)
  v.canvas.fire('pointerdown', { clientX: 800, clientY: 450 });
  (winListeners.pointermove || []).forEach(function (fn) { fn({ clientX: 900, clientY: 450 }); });
  (winListeners.pointerup || []).forEach(function (fn) { fn({}); });
  v._pre.forEach(function (fn) { fn(); });
  var afterDrag = byClass(hud, 'sky-read')[0].textContent;
  var esc = document.fire('keydown', { key: 'Escape', target: document.body });
  return {
    active: active, during: during, shownSats: shownSats, bodyLabels: bodyLabels,
    read: read, afterDrag: afterDrag, sunRead: sunRead, starsShown: starsShown,
    hudShown: hud.style.display, exited: !window.SDASkyView.isActive(),
    restored: { inputs: ssc.enableInputs, collision: ssc.enableCollisionDetection,
      moon: v.scene.moon.show, sun: v.scene.sun.show, hud: hud.style.display },
    lit: lit, nightGlow: nightGlow,
    unlit: [g.enableLighting, g.dynamicAtmosphereLighting, g.dynamicAtmosphereLightingFromSun,
            pageLabels.show, v.scene.skyAtmosphere.show],
    model: !!stars.modelMatrix, eyeHeight: Cesium.Cartographic.fromCartesian(
      v.camera.position).height, flights: v.camera.flights, feed: k.feed, requests: REQUESTS,
    stoppedEsc: !!esc.immediate,
    cameraDir: [cameraDir.x, cameraDir.y, cameraDir.z]
  };
""")


scenario("identify", r"""
  var S = window.SDASkyView;
  var iss = { name: 'ISS (ZARYA)', point: { show: true,
    position: Cesium.Cartesian3.fromDegrees(-97.5, 30.5, 420000) } };
  var picked = [];
  var k = makeCtx({ byNoradId: { 25544: iss }, selectedId: null });
  k.ctx.selectSatellite = function (id) { picked.push(id); };
  var v = k.ctx.viewer;
  S.init(k.ctx);
  Object.keys(AstronomyExtras).forEach(function (n) { Astronomy[n] = AstronomyExtras[n]; });
  window.Astronomy = Astronomy;
  buttonNamed(k.ctx.mount, 'LOOK UP HERE').fire('click');
  await settle();
  var hud = byClass(document.body, 'sky-hud')[0];
  var card = byClass(document.body, 'sky-card')[0];
  function frame() { v._pre.forEach(function (fn) { fn(); }); }
  function aim() {
    frame();
    var t = byClass(hud, 'sky-read')[0].textContent;
    var mm = /AZ ([0-9.]+).*EL (-?[0-9.]+)\s+FOV ([0-9.]+)/.exec(t);
    return { az: +mm[1], el: +mm[2], fovy: +mm[3] };
  }
  function enuOf(ra, dec) {
    var rows = S.eqjToEnuRows(ROT), e = S.eqjVector(ra, dec);
    return rows.map(function (r) { return r[0] * e[0] + r[1] * e[1] + r[2] * e[2]; });
  }
  // turn so a direction sits in view: drag right turns left, drag down looks up
  function turnTo(az, el) {
    var a = aim(), kpx = a.fovy / 900;
    var daz = ((az - a.az + 540) % 360) - 180;
    v.canvas.fire('pointerdown', { clientX: 800, clientY: 450 });
    (winListeners.pointermove || []).forEach(function (fn) {
      fn({ clientX: 800 - daz / kpx, clientY: 450 + (el - a.el) / kpx }); });
    (winListeners.pointerup || []).forEach(function (fn) { fn({}); });
  }
  // the pixel a direction lands on, by inverting the pinhole in screenDirection
  function pixelOf(d) {
    var a = aim();
    var f = S.enuDirection(a.az, a.el), b = S.levelBasis(a.az, a.el);
    function dot(x, y) { return x[0] * y[0] + x[1] * y[1] + x[2] * y[2]; }
    var kk = Math.tan(a.fovy * Math.PI / 360) / 450, z = dot(d, f);
    return { x: 800 + dot(d, b.right) / z / kk, y: 450 - dot(d, b.up) / z / kk };
  }
  // a real click: press and release on the same pixel
  function click(px) {
    v.canvas.fire('pointerdown', { clientX: px.x, clientY: px.y });
    (winListeners.pointerup || []).forEach(function (fn) {
      fn({ clientX: px.x, clientY: px.y }); });
    return card.style.display === 'block' ? card.textContent : null;
  }
  function rows() {
    return byClass(card, 'sky-card-row').map(function (r) {
      return [r.children[0].textContent, r.children[1].textContent]; });
  }

  var vega = enuOf(279.2347, 38.7837);
  var vAe = S.azElOf(vega);
  turnTo(vAe.az, vAe.el);
  var vegaText = click(pixelOf(vega));
  var vegaTitle = byClass(card, 'sky-card-title')[0].textContent;
  var vegaKind = byClass(card, 'sky-card-kind')[0].textContent;
  var vegaRows = rows();
  var round = S.screenDirection(aim().az, aim().el, aim().fovy, pixelOf(vega).x - 800,
                                pixelOf(vega).y - 450, 900);

  var moon = enuOf(45, 10);
  var mAe = S.azElOf(moon);
  turnTo(mAe.az, Math.max(-20, mAe.el));
  click(pixelOf(moon));
  var moonTitle = byClass(card, 'sky-card-title')[0].textContent;
  var moonKind = byClass(card, 'sky-card-kind')[0].textContent;
  var moonFact = byClass(card, 'sky-card-fact')[0].textContent;
  var moonRows = rows();

  // the ISS passes almost straight overhead: look up and sweep the view for it
  var hits = [];
  turnTo(0, 89);
  for (var y2 = 0; y2 <= 900 && !hits.length; y2 += 15) {
    for (var x2 = 0; x2 <= 1600; x2 += 15) {
      var got2 = S.identifyAt(x2, y2);
      if (got2 && got2.kind === 'Satellite overhead') { hits.push(got2); break; }
    }
  }
  var act = byClass(card, 'sky-card-act')[0];
  if (act) act.fire('click');

  var empty = S.identifyAt(-5000, -5000);
  var emptyShown = card.style.display;
  click(pixelOf(vega));
  var escOnce = document.fire('keydown', { key: 'Escape', target: document.body });
  var afterEsc = { card: card.style.display, active: S.isActive() };
  document.fire('keydown', { key: 'Escape', target: document.body });
  return {
    vegaText: vegaText, vegaTitle: vegaTitle, vegaKind: vegaKind, vegaRows: vegaRows,
    roundTrip: round.map(function (x, i) { return Math.abs(x - vega[i]); }),
    moonTitle: moonTitle, moonKind: moonKind, moonFact: moonFact, moonRows: moonRows,
    sat: hits[0] || null, picked: picked, empty: empty, emptyShown: emptyShown,
    afterEsc: afterEsc, stopped: !!escOnce.immediate, exited: !S.isActive(),
    cardAfterExit: card.style.display,
    when: [S.whenText(new Date('2026-11-20T06:30:00Z'), new Date('2026-11-20T04:00:00Z')),
           S.whenText(new Date('2026-11-20T03:00:00Z'), new Date('2026-11-20T04:00:00Z')),
           S.whenText(null, new Date())],
    raDec: S.raDecOf(S.eqjVector(279.2347, 38.7837))
  };
""")


def test_clicking_the_sky_says_what_is_there(ran):
    r = ran["identify"]
    # a star: name, kind, magnitude and constellation
    assert r["vegaTitle"] == "Vega" and r["vegaKind"] == "Star"
    rows = dict(r["vegaRows"])
    assert rows["Brightness"] == "magnitude +0.03" and rows["In"] == "Lyra"
    assert rows["Position"].startswith("alt 10.1 deg, az 309")
    assert rows["RA / Dec"] == "18.62 h / +38.8 deg"
    assert all(d < 1e-9 for d in r["roundTrip"])
    # a solar system body: what it is, how lit, how far, when it rises and sets
    assert r["moonTitle"] == "Moon" and r["moonKind"] == "Moon of Earth"
    assert "27.3 days" in r["moonFact"]
    moon = dict(r["moonRows"])
    assert moon["Phase"] == "Waxing gibbous" and moon["Lit"] == "76%"
    assert moon["Brightness"] == "magnitude -2.1"
    assert moon["Rises"] == "06:30 UTC, in 2 h 30 min" and moon["Sets"] == "not in the next 2 days"
    assert "Distance" not in moon  # the fake Equator gives no distance, so the row is left out
    # a satellite overhead opens its own card
    assert r["sat"] is not None and r["sat"]["title"] == "ISS (ZARYA)"
    assert r["sat"]["norad"] == 25544 and r["picked"] == [25544]
    # empty sky closes the card; Esc closes the card before it leaves the sky
    assert r["empty"] is None and r["emptyShown"] == "none"
    assert r["afterEsc"] == {"card": "none", "active": True} and r["stopped"]
    assert r["exited"] and r["cardAfterExit"] == "none"
    assert r["when"] == ["06:30 UTC, in 2 h 30 min", "03:00 UTC", "--"]
    assert abs(r["raDec"]["ra"] - 18.6156) < 1e-3 and abs(r["raDec"]["dec"] - 38.7837) < 1e-9


def test_enter_draws_the_sky_and_exit_restores_the_globe(ran):
    r = ran["enter_exit"]
    assert r["active"] is True
    assert r["during"] == {"inputs": False, "collision": False, "moon": True, "sun": True,
                           "tracked": None}
    # the deep-sky catalogue comes with the stars, the comet list once standing; never sky8.json
    assert r["requests"] == ["static/data/dso.json", "static/data/sky.json",
                             "api/smallbodies/comets?max_mag=14"]
    # the ISS 420 km up and about 30 km away is labelled; the one over the Atlantic is not
    assert len(r["shownSats"]) == 1 and r["shownSats"][0].startswith("ISS (ZARYA)  42")
    assert "Sirius" in r["bodyLabels"] and "LYRA" in r["bodyLabels"]
    assert "FAINT" not in r["bodyLabels"]
    assert "Moon 76% waxing gibbous" in r["bodyLabels"]
    assert "Jupiter -2.1" in r["bodyLabels"]
    # opens facing south (northern observer) 30 deg up, the default field of view
    assert r["read"].startswith("AZ 180.0 S  EL 30.0  FOV 75")
    assert float(r["afterDrag"].split()[1]) < 180
    assert "Night" in r["sunRead"]  # the fake Sun sits far below the horizon
    assert r["starsShown"] == [True, True, True]  # night: everything to 5.5 shows
    assert r["model"] is True
    # garbage ground height (-36990 m) is ignored: the eye stays 2 m up
    assert abs(r["eyeHeight"] - 2) < 0.01
    assert r["flights"] == 2  # the dive in and the flight back out
    assert r["exited"] is True and r["stoppedEsc"] is True
    assert r["restored"] == {"inputs": True, "collision": True, "moon": False, "sun": False,
                             "hud": "none"}
    assert any("Sky view: 30.270 N 97.740 W, Night" in line for line in r["feed"])
    # sun-driven sky lighting and no page labels while up (the sky view labels its own)
    assert r["lit"] == [True, True, True, False]
    assert r["nightGlow"] is False  # Sun far below -18 deg: no atmosphere glow at all
    # and the page's own settings come back on exit
    assert r["unlit"] == [False, False, False, True, True]


scenario("aimed_entry", r"""
  // an event (skyevents.js) opens the sky facing its body: az and el are honoured,
  // el is held to -20..90, and a missing aim falls back to the pole-ward default
  var k = makeCtx();
  window.SDASkyView.init(k.ctx);
  window.Astronomy = Astronomy;
  function read() {
    k.ctx.viewer._pre.forEach(function (fn) { fn(); });
    return byClass(byClass(document.body, 'sky-hud')[0], 'sky-read')[0].textContent;
  }
  await window.SDASkyView.enter({ lat: 25.69, lon: 32.64, az: 141.3, el: 81.8 });
  var aimed = read();
  window.SDASkyView.exit();
  await settle();
  await window.SDASkyView.enter({ lat: 25.69, lon: 32.64, az: 10, el: 120 });
  var high = read();
  window.SDASkyView.exit();
  await settle();
  await window.SDASkyView.enter({ lat: -33.9, lon: 18.4, az: NaN });
  var south = read();
  window.SDASkyView.exit();
  await settle();
  return { aimed: aimed, high: high, south: south };
""")


def test_enter_faces_the_aim_it_is_given(ran):
    r = ran["aimed_entry"]
    assert r["aimed"].startswith("AZ 141.3 SE  EL 81.8"), r["aimed"]
    assert r["high"].startswith("AZ 10.0 N  EL 90.0"), r["high"]
    # no usable aim: a southern observer faces north, 30 deg up
    assert r["south"].startswith("AZ 0.0 N  EL 30.0"), r["south"]


scenario("daylight", r"""
  var k = makeCtx();
  window.SDASkyView.init(k.ctx);
  Astronomy.Equator = function (body) {
    // put the Sun near the zenith over Austin at the recorded time
    if (body === 'Sun') return { ra: 0, dec: 0 };
    return { ra: 3, dec: 10 };
  };
  var rows = window.SDASkyView.eqjToEnuRows(ROT);
  // find the J2000 direction of the zenith: the third ENU row
  var z = rows[2];
  var ra = Math.atan2(z[1], z[0]) * 180 / Math.PI, dec = Math.asin(z[2]) * 180 / Math.PI;
  Astronomy.Equator = function (body) {
    if (body === 'Sun') return { ra: ((ra + 360) % 360) / 15, dec: dec };
    return { ra: 3, dec: 10 };
  };
  window.Astronomy = Astronomy;
  await window.SDASkyView.enter({ lat: 30.27, lon: -97.74 });
  var v = k.ctx.viewer;
  v._pre.forEach(function (fn) { fn(); });
  var stars = v.scene.primitives.list[0];
  var dayShown = stars.items.map(function (p) { return p.show; });
  var atmosphere = v.scene.skyAtmosphere.show;
  buttonNamed(document.body, 'DAYLIGHT').fire('click');
  var nightShown = stars.items.map(function (p) { return p.show; });
  return { dayShown: dayShown, nightShown: nightShown, atmosphereDay: atmosphere,
    atmosphereOff: v.scene.skyAtmosphere.show,
    sunRead: byClass(document.body, 'sky-dim')[0].textContent };
""")


def test_daylight_hides_faint_stars_until_removed(ran):
    r = ran["daylight"]
    assert r["dayShown"] == [False, False, False]  # no star beats a day sky (limit -1.5)
    assert r["atmosphereDay"] is True
    assert r["nightShown"] == [True, True, True] and r["atmosphereOff"] is False
    assert "Day" in r["sunRead"] or "mag 5.5" in r["sunRead"]


# --- the bundled data -----------------------------------------------------------------


def test_sky_data_is_complete_and_licensed():
    data = json.loads(SKY_JSON.read_text(encoding="utf-8"))
    assert "BSD-3-Clause" in data["license"] and "d3-celestial" in data["source"]
    assert len(data["stars"]) > 2500 and len(data["named"]) > 100
    assert len(data["constellations"]) >= 88 and len(data["lines"]) > 100
    for ra, dec, mag, _bv in data["stars"]:
        assert 0 <= ra < 360 and -90 <= dec <= 90 and mag <= 5.5
    names = {n[3] for n in data["named"]}
    assert {"Sirius", "Vega", "Polaris", "Betelgeuse"} <= names
    sirius = next(n for n in data["named"] if n[3] == "Sirius")
    assert abs(sirius[0] - SIRIUS["ra"]) < 0.01 and abs(sirius[1] - SIRIUS["dec"]) < 0.01


def test_module_pins_and_policy():
    text = MODULE.read_text(encoding="utf-8")
    assert "astronomy-engine@2.1.19/astronomy.browser.min.js" in text
    assert "sha384-LTVHvxfbG3XHla4Lu0C0s9U18B2sBOuzJIeOoVHm2t05SOOORvMbBMEVjXrGau9g" in text
    assert "innerHTML" not in text
    assert all(ord(ch) < 127 for ch in text), "skyview.js must stay ASCII"


# --- the Sun and the Moon on the globe's space view ----------------------------------

scenario("space_bodies", r"""
  var S = window.SDASkyView;
  var e = 23.4393 * Math.PI / 180, AU = 149597870700, MOON = 384400000;
  var sunI = [AU, 0, 0];
  var quarter = [0, MOON * Math.cos(e), MOON * Math.sin(e)];  // 90 deg east of the Sun
  var cam = [7000000, 0, 0];
  function dirTo(deg) { var r = deg * Math.PI / 180; return [Math.cos(r), Math.sin(r), 0]; }
  var moonAhead = [{ key: 'Moon', pos: [MOON, 0, 0] }];
  var both = [{ key: 'Sun', pos: [-AU, 0, 0] }, { key: 'Moon', pos: [MOON, 0, 0] }];
  var moonCard = S.describeSpaceBody('Moon', sunI, quarter, [0, 0, MOON]);
  var sunCard = S.describeSpaceBody('Sun', sunI, quarter, [0, -AU, 0]);
  return {
    lon: [[1, 0, 0], [0, 1, 0], [0, 0, 1]].map(function (v) {
      return Math.round(S.eclipticLongitude(v) * 1000) / 1000; }),
    phase: Math.round(S.moonPhaseDeg(sunI, quarter) * 1000) / 1000,
    full: Math.round(S.moonPhaseDeg(sunI, [-MOON, 0, 0])),
    lit: [0, 90, 180].map(function (d) { return Math.round(S.litFraction(d) * 100); }),
    sub: S.subPoint([0, 0, 5]), subEq: S.subPoint([0, -3, 0]),
    onMoon: S.bodyUnderRay(dirTo(0), cam, moonAhead),
    nearMoon: S.bodyUnderRay(dirTo(1.0), cam, moonAhead),
    pastMoon: S.bodyUnderRay(dirTo(2.0), cam, moonAhead),
    onSun: S.bodyUnderRay(dirTo(178.0), cam, both),
    emptySky: S.bodyUnderRay(dirTo(90), cam, both),
    moonCard: moonCard, sunCard: sunCard,
    noViewer: S.spaceBodyAt(null, { x: 1, y: 1 })
  };
""")


def test_clicking_the_sun_or_moon_in_space_says_what_it_is(ran):
    """Cesium draws both on the globe view but cannot pick them; the page tests a
    click that misses the Earth against their directions (2026-11-20)."""
    r = ran["space_bodies"]
    assert r["lon"] == [0, 90, 90]
    assert r["phase"] == 90 and r["full"] == 180
    assert r["lit"] == [0, 50, 100]
    assert round(r["sub"]["lat"]) == 90 and round(r["subEq"]["lon"]) == -90
    assert r["onMoon"]["key"] == "Moon" and r["onMoon"]["angle"] < 1e-6
    assert round(r["onMoon"]["rangeKm"]) == 377400
    assert r["nearMoon"]["key"] == "Moon"  # inside the 1.2 degree reach
    assert r["pastMoon"] is None
    assert r["onSun"]["key"] == "Sun" and r["emptySky"] is None
    moon = dict(r["moonCard"]["rows"])
    assert r["moonCard"]["name"] == "The Moon" and r["moonCard"]["type"] == "Moon of Earth"
    assert moon["PHASE"] == "First quarter, 50% lit"
    assert moon["DISTANCE"] == "384,400 km from the centre of the Earth"
    assert moon["OVERHEAD AT"] == "90.0 N, 0.0 E"
    sun = dict(r["sunCard"]["rows"])
    assert r["sunCard"]["name"] == "The Sun" and r["sunCard"]["type"] == "Star"
    assert sun["DISTANCE"] == "1.000 AU, light takes 8.3 min"
    assert sun["OVERHEAD AT"] == "0.0 N, 90.0 W"
    assert "1.39 million km" in sun["WHAT"]
    assert r["noViewer"] is None


def test_the_page_asks_about_the_sun_and_moon_only_for_empty_clicks():
    page = (Path(__file__).resolve().parent.parent / "src" / "sda" / "templates"
            / "worldview.html").read_text(encoding="utf-8")
    start = page.index("handler.setInputAction(function(click) {")
    body = page[start : page.index("Cesium.ScreenSpaceEventType.LEFT_CLICK", start)]
    tail = body[body.rindex("} else {"):]
    assert "!Cesium.defined(picked)" in tail
    assert "SDASkyView.spaceBodyAt(viewer, click.position)" in tail
    assert "showInfoCard(body)" in tail and "deselectEntity()" in tail


# --- the sky view follows the phone (task 10) -----------------------------------------

scenario("look", r"""
  var S = window.SDASkyView;
  function r(o) { return [o.az === null ? null : Math.round(o.az), Math.round(o.el)]; }
  return [
    r(S.lookFromOrientation(0, 90, 0)),
    r(S.lookFromOrientation(90, 90, 0)),
    r(S.lookFromOrientation(0, 135, 0)),
    r(S.lookFromOrientation(0, 180, 0)),
    r(S.lookFromOrientation(0, 90, 90))
  ];
""")


def test_look_from_orientation(ran):
    assert ran["look"] == [
        [0, 0],     # alpha 0, beta 90, gamma 0: upright, facing north
        [270, 0],   # alpha 90, beta 90: turned left, facing west
        [0, 45],    # beta 135: tipped back 45 degrees
        [None, 90], # beta 180: held overhead, screen down, looking at the zenith (az undefined)
        [270, 0],   # alpha 0, beta 90, gamma 90
    ]


scenario("orientation_helpers", r"""
  var S = window.SDASkyView;
  function r(o) { return o ? [Math.round(o.az * 10) / 10, Math.round(o.el * 10) / 10] : null; }
  return {
    // iOS: alpha = 360 - webkitCompassHeading; elsewhere alpha as given
    ios: S.orientationAlpha({ alpha: 12, webkitCompassHeading: 90 }),
    iosNorth: S.orientationAlpha({ alpha: 12, webkitCompassHeading: 0 }),
    plain: S.orientationAlpha({ alpha: 33 }),
    none: S.orientationAlpha({ alpha: null }),
    north: [S.orientationIsNorth({ absolute: true }), S.orientationIsNorth({ absolute: false }),
            S.orientationIsNorth({ type: 'deviceorientationabsolute' }),
            S.orientationIsNorth({ webkitCompassHeading: 10 })],
    // 0.2 of the way, the short way round through north
    wrap: r(S.smoothLook({ az: 350, el: 10 }, { az: 10, el: 20 }, 0.2)),
    back: r(S.smoothLook({ az: 10, el: 0 }, { az: 350, el: 0 }, 0.2)),
    zenith: r(S.smoothLook({ az: 123, el: 80 }, { az: null, el: 90 }, 0.2)),
    first: r(S.smoothLook(null, { az: 45, el: 5 }, 0.2))
  };
""")


def test_orientation_helpers(ran):
    r = ran["orientation_helpers"]
    assert r["ios"] == 270 and r["iosNorth"] == 0 and r["plain"] == 33 and r["none"] is None
    assert r["north"] == [True, False, True, True]
    assert r["wrap"] == [354.0, 12.0] and r["back"] == [6.0, 0.0]
    assert r["zenith"] == [123.0, 82.0] and r["first"] == [45.0, 5.0]


scenario("follow", r"""
  window.DeviceOrientationEvent = function () {};
  window.ontouchstart = null;
  var S = window.SDASkyView;
  var k = makeCtx();
  var v = k.ctx.viewer;
  S.init(k.ctx);
  window.Astronomy = Astronomy;
  buttonNamed(k.ctx.mount, 'LOOK UP HERE').fire('click');
  await settle();
  var hud = byClass(document.body, 'sky-hud')[0];
  var msg = byClass(document.body, 'sky-msg')[0];
  function aim() {
    v._pre.forEach(function (fn) { fn(); });
    var mm = /AZ ([0-9.]+).*EL (-?[0-9.]+)/.exec(byClass(hud, 'sky-read')[0].textContent);
    return [+mm[1], +mm[2]];
  }
  function orient(ev) {
    (winListeners[ev.type || 'deviceorientation'] || []).forEach(function (fn) { fn(ev); });
  }
  var btn = buttonNamed(hud, 'FOLLOW PHONE');
  var before = aim();
  btn.fire('click');
  await settle();
  var onMsg = msg.textContent;
  var following = [S.isFollowing(), btn.has('on'),
                   (winListeners.deviceorientation || []).length];
  orient({ alpha: 90, beta: 90, gamma: 0, absolute: true });   // west: the first reading jumps
  var first = aim();
  var msgAfterFirst = msg.style.display;
  orient({ alpha: 0, beta: 90, gamma: 0, absolute: true });    // north: 0.2 of the way
  var second = aim();
  orient({ alpha: 0, beta: 135, gamma: 0, absolute: true });   // tipped back 45 deg
  var third = aim();
  // a drag does not fight the phone
  v.canvas.fire('pointerdown', { clientX: 800, clientY: 450 });
  (winListeners.pointermove || []).forEach(function (fn) { fn({ clientX: 950, clientY: 300 }); });
  (winListeners.pointerup || []).forEach(function (fn) { fn({}); });
  var afterDrag = aim();
  orient({ alpha: 0, beta: 135, gamma: 0, absolute: false });
  var relative = msg.textContent;
  btn.fire('click');
  var off = [S.isFollowing(), btn.has('on'), (winListeners.deviceorientation || []).length];

  // iOS refuses: the view stays where it is and the page says why
  var DOE = window.DeviceOrientationEvent;
  DOE.requestPermission = function () { return Promise.resolve('denied'); };
  var held = aim();
  btn.fire('click');
  await settle();
  var refused = { msg: msg.textContent, shown: msg.style.display, following: S.isFollowing(),
    aim: aim(), held: held, status: byClass(k.ctx.mount, 'sky-status')[0].textContent };
  DOE.requestPermission = function () { return Promise.reject(new Error('x')); };
  btn.fire('click');
  await settle();
  var rejected = [msg.textContent, S.isFollowing()];

  // iOS grants: the heading comes from webkitCompassHeading
  DOE.requestPermission = function () { return Promise.resolve('granted'); };
  btn.fire('click');
  await settle();
  orient({ alpha: 200, beta: 90, gamma: 0, webkitCompassHeading: 90 });  // east
  var ios = aim();
  var iosMsg = msg.style.display;
  btn.fire('click');

  // no reading ever arrives: after the wait the toggle gives up and says so
  delete window.DeviceOrientationEvent.requestPermission;
  btn.fire('click');
  await settle();
  var realNow = Date.now;
  var t0 = realNow();
  Date.now = function () { return t0 + 5000; };
  try { aim(); } finally { Date.now = realNow; }
  var silent = [msg.textContent, S.isFollowing(), (winListeners.deviceorientation || []).length];

  // leaving the sky stops following and drops the listener
  btn.fire('click');
  await settle();
  var onBeforeExit = S.isFollowing();
  S.exit();
  var afterExit = [S.isFollowing(), (winListeners.deviceorientation || []).length,
                   msg.style.display];
  return { before: before, onMsg: onMsg, following: following, first: first,
    msgAfterFirst: msgAfterFirst, second: second, third: third, afterDrag: afterDrag,
    relative: relative, off: off, refused: refused, rejected: rejected, ios: ios,
    iosMsg: iosMsg, silent: silent, onBeforeExit: onBeforeExit, afterExit: afterExit,
    texts: [S.FOLLOW_REFUSED, S.FOLLOW_SILENT, S.FOLLOW_RELATIVE] };
""")


def test_follow_phone_aims_the_sky(ran):
    r = ran["follow"]
    refused_text, silent_text, relative_text = r["texts"]
    assert r["before"] == [180.0, 30.0]
    assert r["onMsg"].startswith("Following the phone")
    assert r["following"] == [True, True, 1]
    assert r["first"] == [270.0, 0.0] and r["msgAfterFirst"] == "none"
    # 0.2 of the way from west to north, the short way round
    assert r["second"] == [288.0, 0.0]
    assert r["third"] == [302.4, 9.0]
    assert r["afterDrag"] == r["third"]
    assert r["relative"] == relative_text
    assert r["off"] == [False, False, 0]
    assert refused_text == "Motion access was refused; the view stays where you put it."
    ref = r["refused"]
    assert ref["msg"] == refused_text and ref["shown"] == "block" and ref["following"] is False
    assert ref["aim"] == ref["held"] and ref["status"] == refused_text
    assert r["rejected"] == [refused_text, False]
    assert r["ios"] == [90.0, 0.0] and r["iosMsg"] == "none"
    assert r["silent"] == [silent_text, False, 0]
    assert r["onBeforeExit"] is True
    assert r["afterExit"] == [False, 0, "none"]


scenario("follow_hidden", r"""
  var k = makeCtx();
  window.SDASkyView.init(k.ctx);
  var plain = byTag(byClass(document.body, 'sky-hud')[0], 'BUTTON').map(function (b) {
    return b.textContent; });
  return { plain: plain, can: window.SDASkyView.canFollow(),
    // the API without a touch screen (a desktop browser) still hides it
    desktop: (function () { window.DeviceOrientationEvent = function () {};
      return window.SDASkyView.canFollow(); })(),
    phone: (function () { window.navigator = { maxTouchPoints: 5 };
      return window.SDASkyView.canFollow(); })() };
""")


scenario("follow_absolute", r"""
  window.DeviceOrientationEvent = function () {};
  window.ontouchstart = null;
  window.ondeviceorientationabsolute = null;
  var k = makeCtx();
  window.SDASkyView.init(k.ctx);
  window.Astronomy = Astronomy;
  buttonNamed(k.ctx.mount, 'LOOK UP HERE').fire('click');
  await settle();
  buttonNamed(byClass(document.body, 'sky-hud')[0], 'FOLLOW PHONE').fire('click');
  await settle();
  return { absolute: (winListeners.deviceorientationabsolute || []).length,
           relative: (winListeners.deviceorientation || []).length };
""")


def test_follow_toggle_only_where_it_can_work(ran):
    r = ran["follow_hidden"]
    assert "FOLLOW PHONE" not in r["plain"] and r["can"] is False
    assert r["desktop"] is False and r["phone"] is True
    # Chrome on Android: the north-referenced event, not the relative one
    assert ran["follow_absolute"] == {"absolute": 1, "relative": 0}


def test_phone_layout_clears_the_sky_hud():
    """On a 412 px phone the globe's zoom column sat on top of the sky HUD and the
    cursor readout and 2D/3D switch showed through it (browser check, 2026-11-23)."""
    text = MODULE.read_text(encoding="utf-8")
    hidden = "body.sky-active .mt-readout, body.sky-active .mt-nav, body.sky-active .vm-float"
    assert hidden in text
    phone = text[text.index("@media (max-width: 700px)"):]
    assert ".sky-hud { flex-wrap: wrap;" in phone


# --- B16: more stars, deep sky, comets and asteroids --------------------------------

scenario("tiers", r"""
  var S = window.SDASkyView;
  return {
    tier: [S.starTier(75), S.starTier(30), S.starTier(29.9), S.starTier(4)],
    limits: [S.limitingMag(-30, false), S.limitingMag(-30, false, 75),
             S.limitingMag(-30, false, 20), S.limitingMag(-14, false, 20),
             S.limitingMag(-8, false, 20), S.limitingMag(10, false, 20),
             S.limitingMag(10, true, 20)],
    unpacked: S.unpackFaint(SKY8)
  };
""")


def test_star_tiers_by_fov(ran):
    r = ran["tiers"]
    assert r["tier"] == [6, 6, 8, 8]  # sky8.json is wanted only under a 30 deg field
    # night 5.5; zoomed in it counts as binoculars, 2.5 deeper, capped at sky8's 8.0;
    # a day sky stays a day sky
    assert r["limits"] == [5.5, 5.5, 8, 7, 5.5, -1.5, 8]
    assert r["unpacked"][0] == [10, 10, 6, 0.5] and r["unpacked"][1] == [20, -5, 7.5, 1.2]


scenario("zoom_tiers", r"""
  var S = window.SDASkyView;
  var k = makeCtx();
  var v = k.ctx.viewer;
  S.init(k.ctx);
  window.Astronomy = Astronomy;
  buttonNamed(k.ctx.mount, 'LOOK UP HERE').fire('click');
  await settle();
  function frame() { v._pre.forEach(function (fn) { fn(); }); }
  frame();
  var prims = v.scene.primitives.list;
  var faint = prims[7], dsoLines = prims[8], dsoPoints = prims[9], dsoLabels = prims[10];
  function shownDso() {
    return dsoLabels.items.filter(function (l) { return l.show; })
      .map(function (l) { return l.text; });
  }
  var wide = { requests: REQUESTS.slice(), faint: faint.items.length, faintShow: faint.show,
    dso: shownDso(), lines: dsoLines.items.length, rings: dsoPoints.items.length };
  for (var i = 0; i < 10; i++) v.canvas.fire('wheel', { deltaY: -1 });
  frame();
  await settle();
  frame();
  var hud = byClass(document.body, 'sky-hud')[0];
  var zoomed = { requests: REQUESTS.slice(), faint: faint.items.length, faintShow: faint.show,
    faintShown: faint.items.map(function (p) { return p.show; }), dso: shownDso(),
    read: byClass(hud, 'sky-read')[0].textContent,
    sunRead: byClass(hud, 'sky-dim')[0].textContent };
  for (var j = 0; j < 10; j++) v.canvas.fire('wheel', { deltaY: 1 });
  frame();
  await settle();
  var back = { requests: REQUESTS.length, faintShow: faint.show, dso: shownDso() };
  return { wide: wide, zoomed: zoomed, back: back };
""")


def test_zooming_in_loads_fainter_stars_and_all_deep_sky(ran):
    r = ran["zoom_tiers"]
    wide, zoomed, back = r["wide"], r["zoomed"], r["back"]
    assert not any("sky8" in u for u in wide["requests"])
    assert wide["faint"] == 0 and wide["faintShow"] is False
    assert wide["dso"] == ["M31"]  # wide: Messier objects only
    assert wide["lines"] == 3 and wide["rings"] == 3  # every object with a size has an outline
    assert "FOV 2" in zoomed["read"]
    assert sum(1 for u in zoomed["requests"] if u.endswith("sky8.json")) == 1
    assert zoomed["faint"] == 3 and zoomed["faintShow"] is True
    assert zoomed["faintShown"] == [True, True, True]  # 6.0, 7.5 and 7.9 under an 8.0 limit
    assert "stars to mag 8.0" in zoomed["sunRead"]
    assert zoomed["dso"] == ["M31", "NGC 7000", "NGC 6543"]
    assert back["faintShow"] is False and back["dso"] == ["M31"]
    assert back["requests"] == len(zoomed["requests"])  # sky8.json is fetched once


scenario("messier", r"""
  var S = window.SDASkyView;
  var list = S.parseDso(DSO_REAL);
  var ms = {};
  list.forEach(function (o) { if (o.messier) ms[o.messier] = (ms[o.messier] || 0) + 1; });
  var m31 = list.filter(function (o) { return o.messier === 31; })[0];
  function sep(a, b) {
    var c = Math.max(-1, Math.min(1, a[0] * b[0] + a[1] * b[1] + a[2] * b[2]));
    return Math.acos(c) * 180 / Math.PI;
  }
  var c = S.eqjVector(10, 20);
  var north = S.dsoEllipse(10, 20, 60, 30, 0, 4);
  var east = S.dsoEllipse(10, 20, 60, 30, 90, 4);
  return {
    count: list.length, messier: Object.keys(ms).length,
    once: Object.keys(ms).every(function (k) { return ms[k] === 1; }),
    m31: S.dsoTitle(m31), m31type: S.dsoType(m31.type).label,
    m102: S.dsoTitle(list.filter(function (o) { return o.messier === 102; })[0]),
    ngc: S.dsoTitle({ id: 'NGC 6543', messier: 0, name: '' }),
    semi: [sep(c, north[0]), sep(c, north[1])],
    northDec: S.raDecOf(north[0]).dec, eastRa: S.raDecOf(east[0]).ra * 15,
    closed: sep(north[0], north[4])
  };
""")


def test_messier_count_110(ran):
    r = ran["messier"]
    assert r["messier"] == 110 and r["once"]  # every Messier number exactly once
    assert 500 < r["count"] < 1000
    assert r["m31"] == "M31 Andromeda Galaxy" and r["m31type"] == "Galaxy"
    assert r["m102"] == "M102"  # NGC 5866, which has no common name
    assert r["ngc"] == "NGC 6543"
    # 60 x 30 arcmin outline: semi-axes 0.5 and 0.25 deg, major axis north at PA 0, east at 90
    assert abs(r["semi"][0] - 0.5) < 1e-6 and abs(r["semi"][1] - 0.25) < 1e-6
    assert r["northDec"] > 20.49 and r["eastRa"] > 10.5 and r["closed"] < 1e-5


def test_deep_sky_and_fainter_star_data_is_complete_and_licensed():
    dso = json.loads(DSO_JSON.read_text(encoding="utf-8"))
    assert "CC BY-SA 4.0" in dso["license"] and "OpenNGC" in dso["source"]
    messier = sorted(o[8] for o in dso["objects"] if o[8])
    assert messier == list(range(1, 111))
    faint = json.loads(SKY8_JSON.read_text(encoding="utf-8"))
    assert "BSD-3-Clause" in faint["license"] and "stars.8.json" in faint["source"]
    assert faint["count"] * 4 == len(faint["stars"]) and faint["count"] > 35000
    mags = faint["stars"][2::4]
    assert min(mags) >= 55 and max(mags) <= 80  # only what sky.json lacks (5.5 < mag), to 8
    assert SKY8_JSON.stat().st_size < 700_000  # loaded only on zoom; about 620 KB
    # sky.json keeps its schema for every other reader
    sky = json.loads(SKY_JSON.read_text(encoding="utf-8"))
    assert set(sky) == {"source", "license", "frame", "stars_fields", "stars", "named_fields",
                        "named", "lines", "constellations_fields", "constellations"}


scenario("kepler", r"""
  var S = window.SDASkyView;
  var out = {};
  ['2P', '161P', 'C/2024 J3'].forEach(function (key) {
    var p = S.smallBodyPlace(ELEMENTS[key], REF.jd, REF.earth);
    var a = S.eqjVector(p.ra, p.dec), b = S.eqjVector(REF[key][0], REF[key][1]);
    var c = Math.min(1, a[0] * b[0] + a[1] * b[1] + a[2] * b[2]);
    out[key] = Math.acos(c) * 180 / Math.PI * 3600;
  });
  var q = 1.3, ecc = 1.0;
  return { sep: out, peri: S.perifocal(q, ecc, 0), jd: S.jdTT(new Date('2000-01-01T12:00:00Z')),
    ephem: S.ephemAt([{ t: '2026-01-01T00:00:00Z', ra_deg: 359.5, dec_deg: 1, mag: 7 },
                      { t: '2026-01-01T01:00:00Z', ra_deg: 0.5, dec_deg: 2, mag: 8 }],
                     Date.parse('2026-01-01T00:30:00Z')),
    outside: S.ephemAt([{ t: '2026-01-01T00:00:00Z', ra_deg: 1, dec_deg: 1 },
                        { t: '2026-01-01T01:00:00Z', ra_deg: 2, dec_deg: 2 }],
                       Date.parse('2026-01-02T00:00:00Z')) };
""")


def test_comet_positions_match_horizons_in_the_browser(ran):
    """The browser's two-body place, against JPL Horizons a day after the MPC epoch."""
    r = ran["kepler"]
    assert all(arcsec < 5 for arcsec in r["sep"].values()), r["sep"]
    assert r["peri"] == [1.3, 0]
    assert abs(r["jd"] - (2451545.0 + 69.184 / 86400)) < 1e-9
    assert abs(r["ephem"]["ra"] - 0.0) < 1e-9 and r["ephem"]["dec"] == 1.5
    assert r["ephem"]["mag"] == 7.5 and r["outside"] is None


scenario("small_bodies", r"""
  var S = window.SDASkyView;
  var k = makeCtx();
  var v = k.ctx.viewer;
  var status = function () { return byClass(k.ctx.mount, 'sky-status')[0].textContent; };
  S.init(k.ctx);
  Object.keys(AstronomyExtras).forEach(function (n) { Astronomy[n] = AstronomyExtras[n]; });
  window.Astronomy = Astronomy;
  var input = byTag(k.ctx.mount, 'INPUT')[0];
  // before standing anywhere a lookup still answers, and says how to see it
  input.value = 'Ceres';
  buttonNamed(k.ctx.mount, 'FIND').fire('click');
  await settle();
  var before = status();
  buttonNamed(k.ctx.mount, 'LOOK UP HERE').fire('click');
  await settle();
  var hud = byClass(document.body, 'sky-hud')[0];
  var card = byClass(document.body, 'sky-card')[0];
  function frame() { v._pre.forEach(function (fn) { fn(); }); }
  frame();
  var prims = v.scene.primitives.list;
  var small = prims[11], smallLabels = prims[12], tails = prims[13];
  var labels = smallLabels.items.filter(function (l) { return l.show; })
    .map(function (l) { return l.text; });
  var tailCount = tails.items.length;
  function aim() {
    frame();
    var t = byClass(hud, 'sky-read')[0].textContent;
    var mm = /AZ ([0-9.]+).*EL (-?[0-9.]+)\s+FOV ([0-9.]+)/.exec(t);
    return { az: +mm[1], el: +mm[2], fovy: +mm[3] };
  }
  function enuOf(ra, dec) {
    var rows = S.eqjToEnuRows(ROT), e = S.eqjVector(ra, dec);
    return rows.map(function (r) { return r[0] * e[0] + r[1] * e[1] + r[2] * e[2]; });
  }
  function turnTo(az, el) {
    var a = aim(), kpx = a.fovy / 900;
    var daz = ((az - a.az + 540) % 360) - 180;
    v.canvas.fire('pointerdown', { clientX: 800, clientY: 450 });
    (winListeners.pointermove || []).forEach(function (fn) {
      fn({ clientX: 800 - daz / kpx, clientY: 450 + (el - a.el) / kpx }); });
    (winListeners.pointerup || []).forEach(function (fn) { fn({}); });
  }
  function pixelOf(d) {
    var a = aim();
    var f = S.enuDirection(a.az, a.el), b = S.levelBasis(a.az, a.el);
    function dot(x, y) { return x[0] * y[0] + x[1] * y[1] + x[2] * y[2]; }
    var kk = Math.tan(a.fovy * Math.PI / 360) / 450, z = dot(d, f);
    return { x: 800 + dot(d, b.right) / z / kk, y: 450 - dot(d, b.up) / z / kk };
  }
  function cardAt(d) {
    var ae = S.azElOf(d);
    turnTo(ae.az, ae.el);
    var px = pixelOf(d);
    v.canvas.fire('pointerdown', { clientX: px.x, clientY: px.y });
    (winListeners.pointerup || []).forEach(function (fn) {
      fn({ clientX: px.x, clientY: px.y }); });
    return {
      title: byClass(card, 'sky-card-title')[0].textContent,
      kind: byClass(card, 'sky-card-kind')[0].textContent,
      fact: (byClass(card, 'sky-card-fact')[0] || { textContent: '' }).textContent,
      rows: byClass(card, 'sky-card-row').map(function (r) {
        return [r.children[0].textContent, r.children[1].textContent]; })
    };
  }
  var m31 = cardAt(enuOf(10.6848, 41.2691));
  var date = new Date('2026-11-20T04:00:00Z');
  var j3 = S.smallBodyPlace(COMETS.comets[1].elements, S.jdTT(date), [0.535, 0.776, 0.336]);
  var comet = cardAt(enuOf(j3.ra, j3.dec));
  // a lookup while standing centres the body (Horizons rows, interpolated)
  input.value = 'Ceres';
  buttonNamed(k.ctx.mount, 'FIND').fire('click');
  await settle();
  var centred = status();
  var after = aim();
  var ceres = cardAt(enuOf(30.1, 35.05));
  // several matches: one button each; no match: the server's sentence
  input.value = 'Halley';
  buttonNamed(k.ctx.mount, 'FIND').fire('click');
  await settle();
  var matches = byClass(k.ctx.mount, 'sky-matches')[0];
  var choices = byTag(matches, 'BUTTON').map(function (b) { return b.textContent; });
  var ambiguous = status();
  input.value = 'zz';
  input.fire('keydown', { key: 'Enter' });
  await settle();
  var missing = status();
  return { before: before, labels: labels, tailCount: tailCount, m31: m31, comet: comet,
    centred: centred, after: after, ceres: ceres, choices: choices, ambiguous: ambiguous,
    missing: missing, smallCount: small.items.length };
""")


def test_comets_asteroids_and_deep_sky_say_what_they_are(ran):
    r = ran["small_bodies"]
    assert r["before"].startswith("1 Ceres (A801 AA): RA 2.0")
    assert "Enter the sky view" in r["before"]
    # comets drawn with magnitude and a tail; the looked-up asteroid alongside
    assert "161P 12.1" in r["labels"] and "C/2024 J3 14.1" in r["labels"]
    assert "1 Ceres 7.8" in r["labels"] and r["tailCount"] == 2
    m31 = dict(r["m31"]["rows"])
    assert r["m31"]["title"] == "M31 Andromeda Galaxy" and r["m31"]["kind"] == "Galaxy"
    assert m31["Size"] == "177.8 x 69.7 arcmin" and m31["Catalogue"] == "NGC 224, M31"
    assert m31["Brightness"] == "magnitude 3.4" and m31["Source"] == "OpenNGC (CC BY-SA 4.0)"
    comet = dict(r["comet"]["rows"])
    assert r["comet"]["title"] == "C/2024 J3 (ATLAS)" and r["comet"]["kind"] == "Comet"
    assert "osculating elements (epoch 2026-11-23): approximate" in r["comet"]["fact"]
    assert comet["Brightness"].startswith("magnitude 14.1 (predicted from MPC H and n")
    assert comet["Perihelion"] == "2026-11-25, 3.87 AU from the Sun"
    assert comet["Source"].startswith("IAU Minor Planet Center")
    assert float(comet["From Earth"].split()[0]) > 3.5
    assert "Centred in the view" in r["centred"] and r["after"]["fovy"] <= 20
    ceres = dict(r["ceres"]["rows"])
    assert r["ceres"]["title"] == "1 Ceres (A801 AA)"
    assert r["ceres"]["kind"] == "Asteroid, Main-belt Asteroid"
    assert "JPL Horizons" in r["ceres"]["fact"] and ceres["Diameter"] == "939.4 km"
    assert ceres["Brightness"] == "magnitude 7.8"
    assert ceres["Source"] == "NASA/JPL SBDB and Horizons"
    assert r["choices"] == ["2688 Halley (1982 HG1)", "1P/Halley"]
    assert r["ambiguous"] == "Several bodies are called that. Pick one:"
    assert r["missing"] == "JPL's Small-Body Database has nothing called 'zz'."
