"""Tests for the watch panel (static/js/watch.js).

The JavaScript runs under Node's `vm` with the DOM stub and fake Cesium from
tests/globe_vm.py. localStorage, Notification, the service worker registration and
the /api/watch routes are fakes defined below, so nothing touches the network.
"""

from __future__ import annotations

from pathlib import Path

import pytest

from tests.globe_vm import JS_DIR, NODE, run_scenarios, value

ROOT = Path(__file__).resolve().parent.parent
PAGE = ROOT / "src" / "sda" / "templates" / "worldview.html"
MODULE = JS_DIR / "watch.js"

pytestmark = pytest.mark.skipif(NODE is None, reason="node is not installed")

PRELUDE = r"""
function FakeStorage() { this.d = {}; }
FakeStorage.prototype.getItem = function (k) {
  return Object.prototype.hasOwnProperty.call(this.d, k) ? this.d[k] : null; };
FakeStorage.prototype.setItem = function (k, v) { this.d[k] = String(v); };
FakeStorage.prototype.removeItem = function (k) { delete this.d[k]; };
var localStorage = new FakeStorage();

var NOTES = [];
function Notification(title, opts) {
  NOTES.push({ via: 'plain', title: title, body: opts && opts.body });
}
Notification.permission = 'default';
Notification.requestPermission = function () {
  Notification.permission = 'granted';
  return Promise.resolve('granted');
};
var SW_REG = null;
var navigator = { serviceWorker: { getRegistration: function () {
  return Promise.resolve(SW_REG); } } };

var CARDS = [];
var INTEL = [];
function makeCtx(extra) {
  var mount = document.createElement('div');
  mount.id = 'ext-watch';
  document.body.appendChild(mount);
  var ctx = { mount: mount, api: '', viewer: makeViewer(),
    showInfoCard: function (c) { CARDS.push(c); },
    addIntelItem: function (m) { INTEL.push(m); } };
  Object.keys(extra || {}).forEach(function (k) { ctx[k] = extra[k]; });
  return ctx;
}

var BOX = [[0.5, 51.3], [1.5, 51.3], [1.5, 51.7], [0.5, 51.7]];
var SERVER = {
  rules: [{ id: 'r1', kind: 'area', label: 'Estuary', polygon: BOX, filter: 'military',
    targets: 'both', inside_count: 1, created: '2026-11-23T10:00:00Z', webhook: false,
    inside: [{ key: 'ac:abc123', label: 'RCH123 (C17)', lat: 51.5, lon: 1.0,
      since: '2026-11-23T10:01:00Z' }] },
    { id: 'r2', kind: 'event', label: 'Tokyo quakes', lat: 35.0, lon: 139.0, radius_km: 100,
      sources: ['earthquake'], inside_count: 0, inside: [], webhook: true }],
  events: [{ seq: 1, transition: 'enter', rule_label: 'Estuary', text: 'old one',
    time: '2026-11-23T10:01:00Z', lat: 51.5, lon: 1.0 }],
  posts: [], deletes: 0, runs: 0, reject: null
};
function lastSeq() { return SERVER.events.reduce(function (m, e) {
  return Math.max(m, e.seq); }, 0); }
function reply(status, body) {
  return Promise.resolve({ ok: status < 400, status: status,
    json: function () { return Promise.resolve(JSON.parse(JSON.stringify(body))); } });
}
window.fetch = function (url, opts) {
  url = String(url);
  var method = (opts && opts.method) || 'GET';
  if (url.indexOf('/api/watch/rules') === 0 && method === 'POST') {
    var body = JSON.parse(opts.body);
    SERVER.posts.push(body);
    if (SERVER.reject) return reply(422, { detail: SERVER.reject });
    return reply(201, Object.assign({ id: 'r9', label: body.label || 'Area: aircraft and ships' },
      body));
  }
  if (url.indexOf('/api/watch/rules/') === 0 && method === 'DELETE') {
    SERVER.deletes++;
    return reply(200, { deleted: 'r1' });
  }
  if (url.indexOf('/api/watch/rules') === 0) {
    return reply(200, { rules: SERVER.rules, count: SERVER.rules.length, persistent: false,
      storage_note: 'Rules last until the server stops.', limits: 'Checked every 60 s.',
      credits: 'Aircraft: adsb.lol (ODbL 1.0)', last_run: '2026-11-23T10:02:00Z',
      sources: { vessels: { ok: false, note: 'AISSTREAM_API_KEY is needed' } },
      last_seq: lastSeq() });
  }
  if (url.indexOf('/api/watch/run') === 0) {
    SERVER.runs++;
    return reply(200, { rules: SERVER.rules, count: SERVER.rules.length, ran: true,
      last_seq: lastSeq() });
  }
  if (url.indexOf('/api/watch/events') === 0) {
    var since = Number(/since=(\d+)/.exec(url)[1]);
    return reply(200, { events: SERVER.events.filter(function (e) { return e.seq > since; }),
      last_seq: lastSeq() });
  }
  return Promise.reject(new Error('unexpected ' + url));
};
function settle() { return new Promise(function (r) { setTimeout(r, 0); })
  .then(function () { return new Promise(function (r) { setTimeout(r, 0); }); }); }
"""

SCENARIOS: dict[str, str] = {}


def scenario(name: str, body: str) -> None:
    assert name not in SCENARIOS
    SCENARIOS[name] = body


scenario("build", r"""
  var W = window.SDAWatch;
  var box = W.rectPolygon(-1, 50, 2, 52);
  return {
    box: box,
    flat: W.rectPolygon(0, 5, 1, 5),
    area_none: W.buildRule('area', {}).error,
    area: W.buildRule('area', { polygon: box, filter: 'ship_type', shipType: ' tanker ',
      webhook: true }).rule,
    area_no_type: W.buildRule('area', { polygon: box, filter: 'ship_type' }).error,
    ac_empty: W.buildRule('aircraft', { field: 'hex', value: '  ' }).error,
    ac: W.buildRule('aircraft', { field: 'callsign', value: 'BAW ' }).rule,
    near: W.buildRule('proximity', { distanceM: '300' }).rule,
    near_bad: W.buildRule('proximity', { distanceM: '5' }).error,
    wx_no_point: W.buildRule('weather', { metric: 'gust', threshold: '20' }).error,
    wx: W.buildRule('weather', { lat: 50.123456, lon: -4.5, metric: 'gust', threshold: '25',
      horizonH: '100' }).rule,
    cyclone: W.buildRule('weather', { lat: 25, lon: -80, metric: 'cyclone' }).rule,
    ev_none: W.buildRule('event', { lat: 1, lon: 2, radiusKm: '50', sources: [] }).error,
    ev: W.buildRule('event', { lat: 1, lon: 2, radiusKm: '50', sources: ['fire', 'bogus'],
      minMagnitude: '' }).rule
  };
""")


def test_build_rule_bodies_and_sentences(ran):
    r = value(ran, "build")
    assert r["box"] == [[-1, 50], [2, 50], [2, 52], [-1, 52]]
    assert r["flat"] is None
    assert r["area_none"] == "Draw the area or click USE VIEW first."
    assert r["area"] == {"kind": "area", "label": "", "webhook": True, "polygon": r["box"],
                         "filter": "ship_type", "targets": "both", "ship_type": "tanker"}
    assert r["area_no_type"] == "Name the ship type, such as tanker or cargo."
    assert r["ac_empty"] == "Enter what to watch for."
    assert r["ac"]["field"] == "callsign" and r["ac"]["value"] == "BAW"
    assert r["near"]["distance_m"] == 300 and "polygon" not in r["near"]
    assert r["near_bad"] == "Distance is 10 to 20000 m."
    assert r["wx_no_point"] == "Pick the point first: USE VIEW CENTRE or CLICK MAP."
    assert r["wx"]["lat"] == 50.1235 and r["wx"]["horizon_h"] == 72
    assert r["wx"]["threshold"] == 25
    assert "threshold" not in r["cyclone"]
    assert r["ev_none"] == "Pick at least one kind of event."
    assert r["ev"]["sources"] == ["fire"] and r["ev"]["min_magnitude"] == 4


scenario("describe", r"""
  var W = window.SDAWatch;
  return [W.describeRule(SERVER.rules[0]), W.describeRule(SERVER.rules[1]),
    W.describeRule({ kind: 'aircraft', field: 'registration', value: 'G-ABCD',
      inside_count: 0 }),
    W.describeRule({ kind: 'weather', metric: 'gust', threshold: 20, horizon_h: 24,
      inside_count: 1 }),
    W.ruleFocus(SERVER.rules[0]), W.ruleFocus(SERVER.rules[1])];
""")


def test_describe_rule_and_focus(ran):
    d = value(ran, "describe")
    assert d[0] == "4-point area, Military aircraft | 1 inside"
    assert d[1] == "Earthquakes within 100 km | 0 active | webhook"
    assert d[2] == "Registration G-ABCD | 0 seen"
    assert d[3] == "Wind gusts over (m/s) 20, next 24 h | 1 active"
    assert d[4] == {"box": [0.5, 51.3, 1.5, 51.7]}
    assert d[5] == {"lat": 35, "lon": 139, "height": 400000}


scenario("events", r"""
  var W = window.SDAWatch;
  var evs = [{ seq: 3 }, { seq: 1 }, { seq: 2 }, { seq: 'x' }, null];
  return { fresh: W.newEvents(evs, 1).map(function (e) { return e.seq; }),
    merged: W.mergeEvents([{ seq: 2, a: 1 }, { seq: 1 }], [{ seq: 2, a: 2 }, { seq: 4 }])
      .map(function (e) { return [e.seq, e.a || 0]; }),
    title: W.notifyTitle({ rule_label: 'Estuary', transition: 'leave' }),
    rows: W.eventRows({ text: 'RCH123 left Estuary', rule_label: 'Estuary',
      transition: 'leave', time: 't', lat: 51.5, lon: 1 }) };
""")


def test_event_helpers(ran):
    r = value(ran, "events")
    assert r["fresh"] == [2, 3]
    assert r["merged"] == [[1, 0], [2, 2], [4, 0]]
    assert r["title"] == "Watch: Estuary (LEFT)"
    assert ["WHERE", "51.5000, 1.0000"] in r["rows"]
    assert r["rows"][0] == ["ALERT", "RCH123 left Estuary"]


scenario("static", r"""
  var p = window.SDAWatch.init(makeCtx({ isStatic: true }));
  return document.getElementById('ext-watch').textContent;
""")


def test_static_demo_says_why(ran):
    text = value(ran, "static")
    assert "Watch rules need the live server" in text


scenario("flow", r"""
  var W = window.SDAWatch;
  var p = W.init(makeCtx());
  await p.ready; await settle();
  var first = { notes: NOTES.length, seq: p.state().lastSeq, events: p.state().events };
  // Alerts on, a new event arrives: one notification through the service worker.
  SW_REG = { showNotification: function (t, o) {
    NOTES.push({ via: 'sw', title: t, body: o.body }); return Promise.resolve(); } };
  await p.enable();
  SERVER.events.push({ seq: 2, transition: 'enter', rule_label: 'Estuary',
    text: 'RCH123 (C17) entered Estuary', time: '2026-11-23T10:05:00Z', lat: 51.5, lon: 1 });
  await p.poll(); await settle();
  var second = NOTES.slice();
  await p.poll(); await settle();
  var again = NOTES.length;
  p.destroy();
  // A reload remembers the sequence number and does not repeat the alert.
  var qctx = makeCtx();
  var q = W.init(qctx);
  await q.ready; await settle();
  var reloaded = { notes: NOTES.length, seq: q.state().lastSeq, on: q.state().on };
  var text = qctx.mount.textContent;
  q.destroy();
  return { first: first, second: second, again: again, reloaded: reloaded,
    intel: INTEL, text: text };
""")


def test_alerts_notify_once_and_never_on_reload(ran):
    r = value(ran, "flow")
    assert r["first"] == {"notes": 0, "seq": 1, "events": 1}
    assert r["second"] == [{"via": "sw", "title": "Watch: Estuary (ENTERED)",
                            "body": "RCH123 (C17) entered Estuary"}]
    assert r["again"] == 1
    assert r["reloaded"] == {"notes": 1, "seq": 2, "on": True}
    assert r["intel"] == ["WATCH: RCH123 (C17) entered Estuary"]
    assert "Not answering now: vessels: AISSTREAM_API_KEY is needed" in r["text"]
    assert "Rules last until the server stops." in r["text"]
    assert "Sources: Aircraft: adsb.lol (ODbL 1.0)" in r["text"]


scenario("drawn", r"""
  var ctx = makeCtx();
  var p = window.SDAWatch.init(ctx);
  await p.ready; await settle();
  var ents = ctx.viewer.entities.values.map(function (e) {
    return { name: e.name, type: e.properties.type, rows: e.properties.detail_rows,
      poly: !!e.polyline, ellipse: !!e.ellipse }; });
  p.setShow(false);
  var hidden = ctx.viewer.entities.values.length;
  p.destroy();
  return { ents: ents, hidden: hidden };
""")


def test_rules_drawn_and_say_what_they_are(ran):
    r = value(ran, "drawn")
    ents = r["ents"]
    assert {e["type"] for e in ents} == {"watch rule"}
    area = [e for e in ents if e["poly"]][0]
    assert area["name"] == "Watch: Estuary"
    assert ["RULE", "Estuary"] in area["rows"]
    assert ["INSIDE", "RCH123 (C17) since 2026-11-23T10:01:00Z"] in area["rows"]
    point = [e for e in ents if e["ellipse"]][0]
    assert point["name"] == "Watch: Tokyo quakes"
    assert ["WEBHOOK", "posts to SDA_WEBHOOK_URLS"] in point["rows"]
    assert r["hidden"] == 0


scenario("add", r"""
  var p = window.SDAWatch.init(makeCtx());
  await p.ready; await settle();
  p.setKind('area');
  await p.add();
  var noArea = p.formNote();
  p.setPolygon(BOX);
  await p.add(); await settle();
  var posted = SERVER.posts.slice();
  var runs = SERVER.runs;
  p.setKind('aircraft');
  p.form().value.value = 'a1b2c3';
  SERVER.reject = "This aircraft's owner asked for it not to be tracked";
  await p.add();
  var refused = p.formNote();
  SERVER.reject = null;
  p.destroy();
  return { noArea: noArea, posted: posted, runs: runs, refused: refused };
""")


def test_add_rule_posts_and_shows_refusals(ran):
    r = value(ran, "add")
    assert r["noArea"] == "Draw the area or click USE VIEW first."
    assert r["posted"][0]["kind"] == "area" and r["posted"][0]["polygon"] == [
        [0.5, 51.3], [1.5, 51.3], [1.5, 51.7], [0.5, 51.7]]
    assert r["posted"][0]["webhook"] is False
    assert r["runs"] == 1
    assert r["refused"] == "This aircraft's owner asked for it not to be tracked"


@pytest.fixture(scope="module")
def ran(tmp_path_factory):
    return run_scenarios(tmp_path_factory.mktemp("watch"), ["watch.js"], SCENARIOS, PRELUDE)


def test_page_registers_the_module():
    page = PAGE.read_text(encoding="utf-8")
    assert "{ global: 'SDAWatch', mount: 'ext-watch' }" in page
    assert '<div id="ext-watch"></div>' in page
    assert '<script src="static/js/watch.js"></script>' in page


def test_module_text_is_clean():
    text = MODULE.read_text(encoding="utf-8")
    assert "—" not in text and "innerHTML" not in text
