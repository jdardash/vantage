"""Tests for the globe ship card module (static/js/vesselcard.js) and its hook in
maritime.js.

Plain browser JavaScript, run under Node's `vm` against a hand-written DOM stub and a
fake Cesium (no jsdom, no browser), the way tests/test_globe_maritime.py does it. The
fake `fetch` answers from a table, so nothing here touches the network. Skips cleanly
when Node is not installed.
"""

from __future__ import annotations

import json
import shutil
import subprocess
from pathlib import Path

import pytest

NODE = shutil.which("node")
JS = Path(__file__).resolve().parent.parent / "src" / "sda" / "templates" / "static" / "js"
MODULES = [JS / "vesselcard.js", JS / "maritime.js"]

pytestmark = pytest.mark.skipif(NODE is None, reason="node is not installed")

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
El.prototype.replaceChildren = function () {
  var self = this;
  this.children.slice().forEach(function (c) { self.removeChild(c); });
  this._text = '';
  for (var i = 0; i < arguments.length; i++) this.appendChild(arguments[i]);
};
El.prototype.setAttribute = function (k, v) { this.attrs[k] = String(v); };
El.prototype.getAttribute = function (k) { return k in this.attrs ? this.attrs[k] : null; };
El.prototype.addEventListener = function (t, fn)
  { (this.listeners[t] = this.listeners[t] || []).push(fn); };
Object.defineProperty(El.prototype, 'textContent', {
  get: function () { return this._text + this.children.map(function (c) { return c.textContent;
    }).join(''); },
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
      toggle: function (c) { if (this.contains(c)) { this.remove(c); return false; }
        this.add(c); return true; }
    };
  }
});
El.prototype.has = function (cls) { return this.classList.contains(cls); };
El.prototype.fire = function (type, ev) {
  ev = ev || {}; ev.type = type; ev.target = ev.target || this;
  (this.listeners[type] || []).forEach(function (fn) { fn.call(this, ev); }, this);
  return ev;
};
function all(el, out) { out = out || []; out.push(el); el.children.forEach(function (c) {
  all(c, out); }); return out; }
function byClass(el, cls) { return all(el).filter(function (x) { return x.has(cls); }); }
function byTag(el, tag) { return all(el).filter(function (x) { return x.tagName === tag; }); }

var document = {
  head: new El('head'), body: new El('body'),
  createElement: function (tag) { return new El(tag); },
  getElementById: function (id) {
    var hit = all(this.head).concat(all(this.body)).filter(function (x) { return x.id === id; });
    return hit[0] || null;
  }
};
var countEl = new El('span'); countEl.id = 'count-maritime'; document.body.appendChild(countEl);

function Coll() { this.items = []; this.show = true; }
Coll.prototype.add = function (o) { this.items.push(o); return o; };
Coll.prototype.removeAll = function () { this.items = []; };
function Col(css, a) { this.css = css; this.a = a === undefined ? 1 : a; }
Col.prototype.withAlpha = function (a) { return new Col(this.css, a); };
var Cesium = {
  PointPrimitiveCollection: function () { Coll.call(this); this.kind = 'points'; },
  LabelCollection: function () { Coll.call(this); this.kind = 'labels'; },
  PolylineCollection: function () { Coll.call(this); this.kind = 'lines'; },
  Material: { fromType: function (type, u) { return { type: type, uniforms: u }; } },
  Color: { fromCssColorString: function (c) { return new Col(c); }, BLACK: new Col('#000'),
    WHITE: new Col('#fff') },
  Cartesian3: {
    fromDegrees: function (lon, lat, h) { return { lon: lon, lat: lat, h: h || 0 }; },
    fromDegreesArray: function (flat) {
      var out = [];
      for (var i = 0; i < flat.length; i += 2) out.push({ lon: flat[i], lat: flat[i + 1] });
      return out;
    }
  },
  Cartesian2: function (x, y) { this.x = x; this.y = y; },
  LabelStyle: { FILL_AND_OUTLINE: 2 }, HorizontalOrigin: { CENTER: 0 },
  VerticalOrigin: { CENTER: 0, BOTTOM: 1 }
};
['PointPrimitiveCollection', 'LabelCollection', 'PolylineCollection'].forEach(function (k) {
  Cesium[k].prototype = Object.create(Coll.prototype);
});
var window = this;
this.Cesium = Cesium;

var REQUESTS = [];
var ROUTES = [];
function route(prefix, body, status) { ROUTES.unshift({ prefix: prefix, body: body,
  status: status || 200 }); }
function fetch(url) {
  REQUESTS.push(url);
  for (var i = 0; i < ROUTES.length; i++) {
    if (url.indexOf(ROUTES[i].prefix) === 0) {
      var r = ROUTES[i];
      return Promise.resolve({ ok: r.status < 400, status: r.status,
        json: function () { return Promise.resolve(JSON.parse(JSON.stringify(r.body))); } });
    }
  }
  return Promise.resolve({ ok: false, status: 404,
    json: function () { return Promise.resolve({ detail: 'Not Found' }); } });
}

function makeViewer() {
  var prims = [];
  var d = Math.PI / 180;
  return {
    scene: { primitives: { add: function (c) { prims.push(c); return c; } },
      globe: { ellipsoid: {} } },
    camera: {
      rect: { west: -10 * d, south: 30 * d, east: 5 * d, north: 40 * d },
      computeViewRectangle: function () { return this.rect; },
      moveEnd: { addEventListener: function () {} },
      flyTo: function (o) { this.flown = o; }
    },
    _prims: prims
  };
}

function makeCtx(opts) {
  opts = opts || {};
  var cards = [];
  var ctx = { viewer: makeViewer(), api: '', isStatic: !!opts.isStatic, mount: new El('div'),
    addIntelItem: function () {}, showInfoCard: function (c) { cards.push(c); } };
  return { ctx: ctx, cards: cards };
}

function tick() { return new Promise(function (r) { setTimeout(r, 0); }); }
async function settle() { for (var i = 0; i < 10; i++) await tick(); }
function texts(rows) { return rows.map(function (r) { return r.text; }); }

var SHIP = {
  mmsi: '244123000', name: 'EVER EXAMPLE', found: true, key_configured: true,
  position: { lat: 51.95, lon: 3.1, sog_kn: 14.1 },
  particulars: { imo: '9321483', callsign: 'PBCD', type_name: 'Cargo, hazardous category A',
    length_m: 366, beam_m: 51, draught_m: 14.5, ais_class: 'A', age_s: 120 },
  destination: { text: 'NLRTM', current: 'NLRTM', stale: false,
    reported_at: '2026-11-23T10:00:00Z', eta_reported: '2026-11-25T14:30:00Z',
    port: { id: 'port-31140', name: 'Rotterdam', locode: 'NLRTM' } },
  eta: { eta_reported: '2026-11-25T14:30:00Z', eta_estimate: '2026-11-23T20:00:00Z',
    distance_nm: 100, hours: 10, mean_speed_kn: 10, estimate: true,
    sentence: 'Estimate from a sea route and recent speed',
    route: [[3.1, 51.95], [4.0, 52.0], [4.48, 51.9]],
    port: { name: 'Rotterdam' } },
  port_calls: [{ port: 'Antwerpen', port_id: 'port-30170', locode: 'BEANR', lat: 51.23,
    lon: 4.4, arrived: '2026-11-20T08:00:00Z', departed: '2026-11-21T06:00:00Z',
    inferred: true, label: 'inferred from positions' }],
  links: [{ label: 'Owner and manager on Equasis (free registration)',
    url: 'https://www.equasis.org/EquasisWeb/restricted/ShipInfo?fs=Search&P_IMO=9321483' },
    { label: 'bad', url: 'javascript:alert(1)' }]
};
var STALE = JSON.parse(JSON.stringify(SHIP));
STALE.destination = { text: 'NLRTM', current: null, stale: true,
  reported_at: '2026-11-19T10:00:00Z',
  note: 'Last reported 4 d ago; it may no longer be current.' };
STALE.eta = { eta_estimate: null, route: [], estimate: true,
  reason: 'The destination is over 48 hours old, so no ETA is worked out from it.' };

var BOARD = {
  port: { id: 'port-31140', name: 'Rotterdam', locode: 'NLRTM', country: 'Netherlands',
    lat: 51.9, lon: 4.48, size: 'large', radius_km: 10,
    polygon: [[4.6, 51.9], [4.48, 52.0], [4.3, 51.9], [4.48, 51.8], [4.6, 51.9]] },
  in_port: [{ mmsi: '1', name: 'AT BERTH', type_name: 'Tanker' }],
  arrived_24h: [{ mmsi: '1', name: 'AT BERTH', arrived: '2026-11-23T08:00:00Z' }],
  departed_24h: [],
  expected: [{ mmsi: '244123000', name: 'EVER EXAMPLE', eta_estimate: '2026-11-23T20:00:00Z',
    eta_reported: '2026-11-25T14:30:00Z' }],
  rule: 'Port calls are inferred from positions.', note: 'Inferred note.',
  source: 'NGA World Port Index (Pub 150), public domain', key_configured: true
};
"""

DRIVER = r"""
var vm = require('vm');
var fs = require('fs');
var prelude = fs.readFileSync(process.argv[2], 'utf8');
var modules = JSON.parse(process.argv[3]);
var scenarios = JSON.parse(fs.readFileSync(process.argv[4], 'utf8'));

function load() {
  var box = { URL: URL, setTimeout: setTimeout, clearTimeout: clearTimeout,
              setInterval: setInterval, clearInterval: clearInterval, Promise: Promise,
              JSON: JSON, Math: Math, Date: Date, encodeURIComponent: encodeURIComponent };
  vm.createContext(box);
  modules.forEach(function (m) {
    vm.runInContext(fs.readFileSync(m, 'utf8'), box, { filename: m });
  });
  vm.runInContext(prelude, box, { filename: 'prelude' });
  return box;
}

(async function () {
  var results = {};
  for (var name of Object.keys(scenarios)) {
    try {
      var box = load();
      var fn = vm.runInContext('(async function () {\n' + scenarios[name] + '\n})', box,
                               { filename: name });
      var value = await fn();
      if (value === undefined) value = null;
      results[name] = { ok: true, value: JSON.parse(JSON.stringify(value)) };
      try { vm.runInContext('window.SDAMaritime && window.SDAMaritime.setEnabled(false)', box); }
      catch (e) {}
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
    work = tmp_path_factory.mktemp("vesselcard")
    (work / "driver.js").write_text(DRIVER, encoding="utf-8")
    (work / "prelude.js").write_text(PRELUDE, encoding="utf-8")
    (work / "scenarios.json").write_text(json.dumps(SCENARIOS), encoding="utf-8")
    proc = subprocess.run(
        [NODE, str(work / "driver.js"), str(work / "prelude.js"),
         json.dumps([m.as_posix() for m in MODULES]), str(work / "scenarios.json")],
        capture_output=True, text=True, timeout=60, check=False,
    )
    assert proc.returncode == 0, proc.stderr
    return Ran(json.loads(proc.stdout))


scenario("rows", r"""
  var V = window.SDAVesselCard;
  return {
    full: V.rows(SHIP), stale: texts(V.rows(STALE)),
    missing: texts(V.rows({ found: false, message: 'Nothing received for MMSI 1.' })),
    none: V.rows(null),
    sections: V.SECTIONS.map(function (s) { return s.name; }),
    times: [V.fmtTime('2026-11-23T20:00:00Z'), V.fmtHours(10), V.fmtHours(50)]
  };
""")


def test_card_rows(ran):
    r = ran["rows"]
    text = [row["text"] for row in r["full"]]
    assert "IMO 9321483 | call sign PBCD | class A" in text
    assert "Cargo, hazardous category A | 366 m long | 51 m beam | draught 14.5 m" in text
    assert "Destination: NLRTM (Rotterdam, NLRTM)" in text
    assert "ETA reported by the crew: 2026-11-25 14:30 UTC" in text
    est = next(row for row in r["full"] if row["text"].startswith("ESTIMATE: ETA"))
    assert est["cls"] == "est" and "2026-11-23 20:00 UTC" in est["text"]
    assert "Estimate from a sea route and recent speed" in text
    assert any("Antwerpen" in t and "(inferred)" in t for t in text)
    assert "Port calls (inferred from positions)" in text
    links = [row for row in r["full"] if row.get("href")]
    assert [row["text"] for row in links] == ["Owner and manager on Equasis (free registration)"]
    assert r["sections"] == ["particulars", "voyage", "eta", "portcalls", "sanctions", "links"]
    assert r["times"] == ["2026-11-23 20:00 UTC", "10 h", "2 d 2 h"]
    assert r["none"] == []
    assert r["missing"] == ["Nothing received for MMSI 1."]


def test_stale_destination_never_current(ran):
    stale = ran["rows"]["stale"]
    assert stale[3].startswith("Destination: none current.")
    assert not any(t.startswith("Destination: NLRTM") for t in stale)
    assert not any(t.startswith("ESTIMATE") for t in stale)


scenario("add_section", r"""
  var V = window.SDAVesselCard;
  V.addSection('weather', function (d) { return [{ text: 'Weather here for ' + d.mmsi }]; },
               'eta');
  V.addSection('broken', function () { throw new Error('boom'); });
  return { names: V.SECTIONS.map(function (s) { return s.name; }),
           rows: texts(V.rows(SHIP)) };
""")


def test_sections_can_be_added(ran):
    r = ran["add_section"]
    assert r["names"][:4] == ["particulars", "voyage", "eta", "weather"]
    assert "Weather here for 244123000" in r["rows"]


scenario("attach", r"""
  var k = makeCtx();
  window.SDAVesselCard.init(k.ctx);
  route('/api/vessels/244123000', SHIP);
  var target = new El('div');
  await window.SDAVesselCard.attach(target, '244123000');
  var prims = k.ctx.viewer._prims;
  var lines = prims[0].items, points = prims[1].items, labels = prims[2].items;
  lines[0].id.sdaPick();
  points[1].id.sdaPick();
  return {
    text: target.textContent, links: byTag(target, 'A').map(function (a) {
      return [a.getAttribute('href'), a.getAttribute('rel')]; }),
    lineMaterial: lines[0].material.type, routePoints: lines[0].positions.length,
    hollow: points.map(function (p) { return p.color.a; }),
    label: labels[0].text, cards: k.cards.map(function (c) { return c.type; }),
    requests: REQUESTS
  };
""")


def test_attach_renders_and_draws_estimates(ran):
    r = ran["attach"]
    assert "IMO 9321483" in r["text"] and "ESTIMATE: ETA" in r["text"]
    assert r["links"] == [["https://www.equasis.org/EquasisWeb/restricted/ShipInfo?fs=Search"
                           "&P_IMO=9321483", "noopener noreferrer"]]
    assert r["lineMaterial"] == "PolylineDash" and r["routePoints"] == 3
    assert r["hollow"] == [0, 0, 1]  # destination and port call hollow, the report solid
    assert r["label"].endswith("(estimate)")
    assert r["cards"] == ["ETA estimate", "Port call (inferred)"]
    assert r["requests"] == ["/api/vessels/244123000"]


scenario("attach_race", r"""
  var k = makeCtx();
  window.SDAVesselCard.init(k.ctx);
  route('/api/vessels/111111111', { mmsi: '111111111', name: 'FIRST', found: true,
    particulars: { imo: '1111111' } });
  route('/api/vessels/244123000', SHIP);
  var target = new El('div');
  var a = window.SDAVesselCard.attach(target, '111111111');
  target.replaceChildren();
  var b = window.SDAVesselCard.attach(target, '244123000');
  await a; await b;
  return target.textContent;
""")


def test_slow_answer_never_lands_on_another_card(ran):
    text = ran["attach_race"]
    assert "IMO 9321483" in text and "1111111" not in text


scenario("attach_error", r"""
  var k = makeCtx();
  window.SDAVesselCard.init(k.ctx);
  route('/api/vessels/1234567', { detail: 'An MMSI is 6 to 9 digits.' }, 422);
  var target = new El('div');
  await window.SDAVesselCard.attach(target, '1234567');
  return target.textContent;
""")


def test_failure_gives_a_sentence(ran):
    assert ran["attach_error"] == "Ship details unavailable: An MMSI is 6 to 9 digits."


scenario("board", r"""
  var k = makeCtx();
  window.SDAVesselCard.init(k.ctx);
  route('/api/ports/NLRTM/board', BOARD);
  route('/api/vessels/244123000', SHIP);
  await window.SDAVesselCard.openBoard('NLRTM');
  var mount = k.ctx.mount;
  var heads = byClass(mount, 'vc-head').map(function (h) { return h.textContent; });
  var items = byClass(mount, 'vc-item');
  var prims = k.ctx.viewer._prims;
  var portLine = prims[0].items[0];
  portLine.id.sdaPick();
  var expectedBtn = items[items.length - 1];
  expectedBtn.fire('click');
  await settle();
  route('/api/ports/XX/board', { detail: 'No port called "XX" in the World Port Index.' }, 404);
  var status = byClass(mount, 'vc-status')[0];
  await window.SDAVesselCard.openBoard('XX');
  return { heads: heads, items: items.map(function (b) { return b.textContent; }),
    material: portLine.material.type, card: k.cards[0],
    flown: !!k.ctx.viewer.camera.flown, afterClick: REQUESTS.slice(-2),
    error: status.textContent };
""")


def test_port_board(ran):
    r = ran["board"]
    assert r["heads"] == ["In port now: 1", "Arrived, last 24 h (inferred): 1",
                          "Departed, last 24 h (inferred): 0",
                          "Expected (destination names this port): 1"]
    assert r["items"][-1] == "EVER EXAMPLE | ESTIMATE 2026-11-23 20:00 UTC"
    assert "(inferred)" in r["items"][1]
    assert r["material"] == "PolylineDash" and r["flown"]
    assert r["card"]["type"] == "Port" and r["card"]["name"] == "Rotterdam"
    assert "/api/vessels/244123000" in r["afterClick"]
    assert r["error"] == 'No board: No port called "XX" in the World Port Index.'


scenario("static", r"""
  var k = makeCtx({ isStatic: true });
  window.SDAVesselCard.init(k.ctx);
  await window.SDAVesselCard.openBoard('NLRTM');
  return { status: byClass(k.ctx.mount, 'vc-status')[0].textContent, requests: REQUESTS };
""")


def test_static_build_says_why(ran):
    r = ran["static"]
    assert r["status"].startswith("Static demo") and r["requests"] == []


scenario("maritime_hook", r"""
  var vk = makeCtx();
  window.SDAVesselCard.init(vk.ctx);
  var mk = makeCtx();
  window.SDAMaritime.init(mk.ctx);
  route('/api/maritime/chokepoints', { key_configured: true, connected: true,
    chokepoints: [], rules: {} });
  route('/api/maritime/vessels', { key_configured: true, connected: true,
    vessels: [{ mmsi: '244123000', name: 'EVER EXAMPLE', lat: 51.95, lon: 3.1, sog_kn: 14,
      age_s: 5 }], dark: [], count: 1, dark_count: 0, sanctioned_count: 0 });
  route('/api/vessels/244123000', SHIP);
  window.SDAMaritime.setEnabled(true);
  await settle();
  var points = mk.ctx.viewer._prims[3].items;
  points[0].id.sdaPick();
  await settle();
  var card = byClass(mk.ctx.mount, 'mar-card')[0];
  return card.textContent;
""")


def test_maritime_card_gains_particulars(ran):
    text = ran["maritime_hook"]
    assert text.startswith("EVER EXAMPLE")
    assert "IMO 9321483" in text and "ESTIMATE: ETA" in text
