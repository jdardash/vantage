"""Tests for the pass alerts module (static/js/passnotify.js).

The JavaScript runs under Node's `vm` with the DOM stub and fake Cesium from
tests/globe_vm.py. localStorage, Notification and the service worker registration
are fakes defined below, and POST /passes answers from a fetch stub, so nothing
touches the network or the real clock beyond reading it.
"""

from __future__ import annotations

from pathlib import Path

import pytest

from tests.globe_vm import JS_DIR, NODE, run_scenarios, value

ROOT = Path(__file__).resolve().parent.parent
PAGE = ROOT / "src" / "sda" / "templates" / "worldview.html"
MODULE = JS_DIR / "passnotify.js"

pytestmark = pytest.mark.skipif(NODE is None, reason="node is not installed")

DENIED = "Notifications are blocked for this site in the browser settings."

PRELUDE = r"""
function FakeStorage() { this.d = {}; }
FakeStorage.prototype.getItem = function (k) {
  return Object.prototype.hasOwnProperty.call(this.d, k) ? this.d[k] : null; };
FakeStorage.prototype.setItem = function (k, v) { this.d[k] = String(v); };
FakeStorage.prototype.removeItem = function (k) { delete this.d[k]; };
var localStorage = new FakeStorage();

var NOTES = [];
var PERM_ASKS = 0;
function Notification(title, opts) {
  NOTES.push({ via: 'plain', title: title, body: opts && opts.body, tag: opts && opts.tag });
}
Notification.permission = 'default';
Notification.answer = 'granted';
Notification.requestPermission = function () {
  PERM_ASKS++;
  Notification.permission = Notification.answer;
  return Promise.resolve(Notification.answer);
};
var SW_REG = null;
var navigator = { serviceWorker: { getRegistration: function () {
  return Promise.resolve(SW_REG); } } };
function swReg() {
  return { showNotification: function (title, opts) {
    NOTES.push({ via: 'sw', title: title, body: opts.body, tag: opts.tag });
    return Promise.resolve(); } };
}

var SELECTED = [];
var INTEL = [];
function makeCtx(extra) {
  var mount = document.createElement('div');
  mount.id = 'ext-passnotify';
  document.body.appendChild(mount);
  var ctx = { mount: mount, api: '', viewer: makeViewer(),
    selectSatellite: function (id) { SELECTED.push(id); },
    addIntelItem: function (m) { INTEL.push(m); } };
  Object.keys(extra || {}).forEach(function (k) { ctx[k] = extra[k]; });
  return ctx;
}

// A pass of `id` that rises `inMin` minutes from now, as /passes returns it.
function pass(id, name, inMin, maxEl) {
  var rise = Date.now() + inMin * 60000;
  return { norad_id: id, satellite_name: name, observer_name: 'observer',
    min_elevation_deg: 0,
    rise_time: new Date(rise).toISOString(), rise_azimuth_deg: 315, rise_compass: 'NW',
    culmination_time: new Date(rise + 300000).toISOString(), max_elevation_deg: maxEl,
    culmination_azimuth_deg: 45, culmination_compass: 'NE', culmination_range_km: 500,
    set_time: new Date(rise + 600000).toISOString(), set_azimuth_deg: 135,
    set_compass: 'SE', duration_s: 600, partial: false, sunlit: true, visible: true };
}

var POSTS = [];
function servePasses(handler) {
  window.fetch = function (url, opts) {
    var body = JSON.parse(opts.body);
    POSTS.push({ url: String(url), body: body });
    var r = handler(body);
    if (r === 'offline') return Promise.reject(new Error('offline'));
    return Promise.resolve({ ok: r.status < 400, status: r.status,
      json: function () { return Promise.resolve(JSON.parse(JSON.stringify(r.body))); } });
  };
}

function seed(watch, observer) {
  localStorage.setItem('sda.orbitviz.watchlist', JSON.stringify(watch));
  if (observer) localStorage.setItem('sda.orbitviz.observer', JSON.stringify(observer));
}
var OBS = { lat: 40.0, lon: -105.0, altM: 1600 };
"""

SCENARIOS: dict[str, str] = {}


def scenario(name: str, body: str) -> None:
    assert name not in SCENARIOS
    SCENARIOS[name] = body


scenario("due", r"""
  var P = window.SDAPassNotify;
  var rise = Date.parse('2026-11-23T12:10:00Z');
  var p = { norad_id: 25544, rise_time: '2026-11-23T12:10:00Z', max_elevation_deg: 54 };
  var low = { norad_id: 25544, rise_time: '2026-11-23T12:10:00Z', max_elevation_deg: 8 };
  var lead = 10 * 60000;
  function due(now, list, sent) { return P.dueAlerts(list || [p], now, lead, sent || {}, 10)
    .length === 1; }
  var sent = {}; sent[P.passKey(p)] = rise;
  return {
    at_12_00_00: due(Date.parse('2026-11-23T12:00:00Z')),
    at_11_59_59: due(Date.parse('2026-11-23T11:59:59Z')),
    at_12_10_00: due(Date.parse('2026-11-23T12:10:00Z')),
    already_sent: due(Date.parse('2026-11-23T12:05:00Z'), [p], sent),
    too_low: due(Date.parse('2026-11-23T12:05:00Z'), [low])
  };
""")


def test_due_alerts_edges(ran):
    # rise at 12:10:00; lead 10 min; sent holds nothing unless stated
    assert value(ran, "due") == {
        "at_12_00_00": True, "at_11_59_59": False, "at_12_10_00": False,
        "already_sent": False, "too_low": False,
    }


scenario("pass_key", r"""
  var P = window.SDAPassNotify;
  return [P.passKey({ norad_id: 25544, rise_time: '2026-11-23T12:10:00+00:00' }),
          P.passKey({ norad_id: 25544, rise_time: '2026-11-23T12:10:00Z' }),
          P.dueAlerts([{ norad_id: 1, rise_time: '2026-11-23T12:10:00Z',
            max_elevation_deg: 50 }], Date.parse('2026-11-23T12:05:00Z'), 600000,
            ['1-2026-11-23T12:10:00.000Z'], 10).length];
""")


def test_pass_key_is_stable_and_sent_may_be_a_list(ran):
    assert value(ran, "pass_key") == [
        "25544-2026-11-23T12:10:00.000Z", "25544-2026-11-23T12:10:00.000Z", 0,
    ]


scenario("watch", r"""
  var P = window.SDAPassNotify;
  var s = new FakeStorage();
  s.setItem('sda.orbitviz.watchlist', '{not json');
  var bad = P.readWatchlist(s);
  var ids = []; for (var i = 1; i <= 15; i++) ids.push({ id: 1000 + i, name: 'SAT ' + i });
  s.setItem('sda.orbitviz.watchlist', JSON.stringify(ids));
  return { bad_json: bad, capped: P.readWatchlist(s).length };
""")


def test_watchlist_reading(ran):
    assert value(ran, "watch") == {"bad_json": [], "capped": 10}


scenario("watch_formats", r"""
  var P = window.SDAPassNotify;
  var s = new FakeStorage();
  s.setItem('sda.orbitviz.watchlist',
    JSON.stringify([25544, '20580', { id: 48274, name: 'CSS' }, 25544, -3, 1.5, null, 'x']));
  var both = P.readWatchlist(s);
  var empty = P.readWatchlist(new FakeStorage());
  s.setItem('sda.orbitviz.observer', JSON.stringify({ lat: 51.5, lon: 359.9, altM: 35 }));
  var o1 = P.readObserver(s);
  s.setItem('sda.orbitviz.observer', JSON.stringify({ latitude_deg: -33.9,
    longitude_deg: 151.2, altitude_km: 0.05 }));
  var o2 = P.readObserver(s);
  s.setItem('sda.orbitviz.observer', JSON.stringify({ lat: 95, lon: 0 }));
  var o3 = P.readObserver(s);
  return { both: both, empty: empty, o1: o1, o2: o2, o3: o3 };
""")


def test_watchlist_and_observer_formats(ran):
    r = value(ran, "watch_formats")
    assert r["both"] == [25544, 20580, 48274]
    assert r["empty"] == []
    assert r["o1"]["latitude_deg"] == 51.5
    assert round(r["o1"]["longitude_deg"], 6) == -0.1
    assert round(r["o1"]["altitude_km"], 6) == 0.035
    assert r["o2"] == {"latitude_deg": -33.9, "longitude_deg": 151.2, "altitude_km": 0.05}
    assert r["o3"] is None


scenario("message", r"""
  var P = window.SDAPassNotify;
  var p = { norad_id: 25544, satellite_name: 'ISS', rise_time: '2026-11-23T21:37:00Z',
    rise_compass: 'NW', culmination_time: '2026-11-23T21:42:10Z', max_elevation_deg: 54.4,
    set_compass: 'SE' };
  return P.message(p, Date.parse('2026-11-23T21:27:00Z'), 'UTC');
""")


def test_message_text(ran):
    assert value(ran, "message") == "ISS rises in 10 min, NW to SE, max 54 deg at 21:42"


scenario("message_edges", r"""
  var P = window.SDAPassNotify;
  var p = { norad_id: 7, rise_time: '2026-11-23T21:37:00Z', rise_compass: '<b>',
    culmination_time: 'junk', set_compass: 'S' };
  return [P.message(p, Date.parse('2026-11-23T21:36:50Z'), 'UTC'),
          P.message({ norad_id: 7, satellite_name: 'X', rise_time: '2026-11-23T23:00:00Z',
            rise_compass: 'N', set_compass: 'S', max_elevation_deg: 80,
            culmination_time: '2026-11-23T23:04:00Z' },
            Date.parse('2026-11-23T21:30:00Z'), 'UTC')];
""")


def test_message_edges(ran):
    assert value(ran, "message_edges") == [
        "NORAD 7 rises now, ? to S, max ? deg at --:--",
        "X rises in 1 h 30 min, N to S, max 80 deg at 23:04",
    ]


scenario("denied", r"""
  servePasses(function () { return { status: 200, body: { passes: [] } }; });
  seed([{ id: 25544, name: 'ISS (ZARYA)' }], OBS);
  Notification.permission = 'default';
  Notification.answer = 'denied';
  window.SDAPassNotify.init(makeCtx());
  await settle();
  buttonNamed(document.body, 'ENABLE ALERTS').fire('click');
  await settle();
  return byClass(document.body, 'pn-status')[0].textContent;
""")


def test_denied_permission_says_why(ran):
    assert value(ran, "denied") == DENIED


scenario("denied_already", r"""
  servePasses(function () { return { status: 200, body: { passes: [] } }; });
  Notification.permission = 'denied';
  var api = window.SDAPassNotify.init(makeCtx());
  await settle();
  await api.enableClick();
  return { text: api.state().status, asks: PERM_ASKS, on: api.state().on };
""")


def test_denied_without_asking_again(ran):
    assert value(ran, "denied_already") == {"text": DENIED, "asks": 0, "on": False}


scenario("ask_only_on_click", r"""
  servePasses(function () { return { status: 200, body: { passes: [] } }; });
  seed([25544], OBS);
  // Saved as on from an earlier visit, but the permission has been reset.
  localStorage.setItem('sda.passnotify.settings', JSON.stringify({ on: true, lead: 5,
    minEl: 20 }));
  Notification.permission = 'default';
  var api = window.SDAPassNotify.init(makeCtx());
  await settle();
  var before = PERM_ASKS;
  var reask = api.state().status;
  var btn = byClass(document.body, 'pn-buttons')[0].children[0];
  btn.fire('click');            // ALERTS ON -> off
  await settle();
  buttonNamed(document.body, 'ENABLE ALERTS').fire('click');
  await settle();
  return { before: before, after: PERM_ASKS, reask: reask, on: api.state().on,
    lead: api.state().lead, minEl: api.state().minEl,
    saved: JSON.parse(localStorage.getItem('sda.passnotify.settings')) };
""")


def test_permission_asked_only_from_the_click(ran):
    r = value(ran, "ask_only_on_click")
    assert r["before"] == 0 and r["after"] == 1
    assert "needs permission again" in r["reask"]
    assert r["on"] is True and r["lead"] == 5 and r["minEl"] == 20
    assert r["saved"] == {"on": True, "lead": 5, "minEl": 20}


scenario("fires_once_via_sw", r"""
  var p = pass(25544, 'ISS (ZARYA)', 4, 54);
  var lowPass = pass(25544, 'ISS (ZARYA)', 6, 5);
  var later = pass(25544, 'ISS (ZARYA)', 95, 40);
  servePasses(function () { return { status: 200, body: { passes: [p, lowPass, later] } }; });
  seed([{ id: 25544, name: 'ISS (ZARYA)' }], OBS);
  Notification.permission = 'granted';
  SW_REG = swReg();
  var api = window.SDAPassNotify.init(makeCtx());
  await settle();
  var before = NOTES.length;
  await api.enableClick();
  await settle();
  api.check(); api.check();
  await settle();
  return { before: before, notes: NOTES, asks: PERM_ASKS, posts: POSTS.map(function (x) {
      return x.body; }),
    sent: JSON.parse(localStorage.getItem('sda.passnotify.sent')),
    key: window.SDAPassNotify.passKey(p), intel: INTEL.length };
""")


def test_alert_fires_once_through_the_service_worker(ran):
    r = value(ran, "fires_once_via_sw")
    assert r["before"] == 0
    assert r["asks"] == 0
    assert len(r["notes"]) == 1
    note = r["notes"][0]
    assert note["via"] == "sw" and note["tag"] == r["key"]
    assert note["title"] == "Pass alert: ISS (ZARYA)"
    assert note["body"].startswith("ISS (ZARYA) rises in 4 min, NW to SE, max 54 deg at ")
    assert list(r["sent"]) == [r["key"]]
    assert r["intel"] == 1
    body = r["posts"][0]
    assert body["norad_ids"] == [25544] and body["hours"] == 24
    assert body["min_elevation_deg"] == 0
    assert body["observer"] == {"latitude_deg": 40.0, "longitude_deg": -105.0,
                                "altitude_km": 1.6}


scenario("plain_fallback_and_reload", r"""
  var p = pass(25544, 'ISS (ZARYA)', 3, 70);
  servePasses(function () { return { status: 200, body: { passes: [p] } }; });
  seed([25544], OBS);
  localStorage.setItem('sda.passnotify.settings', JSON.stringify({ on: true }));
  Notification.permission = 'granted';
  SW_REG = null;
  var api = window.SDAPassNotify.init(makeCtx());
  await settle();
  var first = NOTES.slice();
  // A reload: a fresh module reads the sent keys back and stays quiet.
  window.SDAPassNotify.init(makeCtx());
  await settle();
  return { first: first, total: NOTES.length };
""")


def test_plain_notification_without_a_worker_and_no_repeat_after_reload(ran):
    r = value(ran, "plain_fallback_and_reload")
    assert [n["via"] for n in r["first"]] == ["plain"]
    assert r["total"] == 1


scenario("missing_id", r"""
  servePasses(function (b) {
    if (b.norad_ids.indexOf(99999) >= 0) {
      return { status: 404, body: { detail: 'Satellite 99999 not found' } };
    }
    return { status: 200, body: { passes: [pass(25544, 'ISS (ZARYA)', 50, 60)] } };
  });
  seed([{ id: 99999, name: 'GONE' }, { id: 25544, name: 'ISS (ZARYA)' }], OBS);
  var api = window.SDAPassNotify.init(makeCtx());
  await settle();
  return { asked: POSTS.map(function (x) { return x.body.norad_ids; }),
    missing: api.state().missing, passes: api.state().passes,
    text: byClass(document.body, 'pn-list')[0].textContent };
""")


def test_object_missing_from_catalog_is_dropped_not_fatal(ran):
    r = value(ran, "missing_id")
    assert r["asked"] == [[99999, 25544], [25544]]
    assert r["missing"] == [99999] and r["passes"] == 1
    assert "Not in the loaded catalog, so no passes." in r["text"]
    assert "ISS (ZARYA)" in r["text"]


scenario("failure_keeps_last_good", r"""
  var mode = 'ok';
  servePasses(function () {
    if (mode === 'down') return 'offline';
    if (mode === 'err') return { status: 503, body: { detail: 'busy' } };
    return { status: 200, body: { passes: [pass(25544, 'ISS (ZARYA)', 50, 60)] } };
  });
  seed([25544], OBS);
  var api = window.SDAPassNotify.init(makeCtx());
  await settle();
  mode = 'err';
  await api.refresh();
  var err = { passes: api.state().passes, error: api.state().error };
  mode = 'down';
  await api.refresh();
  return { err: err, down: { passes: api.state().passes, error: api.state().error },
    shown: byClass(document.body, 'pn-status')[0].textContent };
""")


def test_failed_fetch_keeps_the_last_list_and_says_so(ran):
    r = value(ran, "failure_keeps_last_good")
    assert r["err"]["passes"] == 1
    assert r["err"]["error"].startswith("Passes could not be fetched (HTTP 503). busy")
    assert "The list below is from" in r["err"]["error"]
    assert r["down"]["passes"] == 1
    assert r["down"]["error"].startswith("The server did not answer")
    assert r["shown"] == r["down"]["error"]


scenario("panel_text", r"""
  servePasses(function () { return { status: 200, body: { passes: [
    pass(25544, 'ISS (ZARYA)', 30, 54), pass(25544, 'ISS (ZARYA)', 125, 12),
    pass(25544, 'ISS (ZARYA)', 200, 4)] } }; });
  var empty = makeCtx();
  window.SDAPassNotify.init(empty);
  await settle();
  var noWatch = byClass(empty.mount, 'pn-list')[0].textContent;
  seed([{ id: 25544, name: 'ISS (ZARYA)' }]);
  var c2 = makeCtx();
  window.SDAPassNotify.init(c2);
  await settle();
  var noObs = byClass(c2.mount, 'pn-list')[0].textContent;
  seed([{ id: 25544, name: 'ISS (ZARYA)' }], OBS);
  var c3 = makeCtx();
  window.SDAPassNotify.init(c3);
  await settle();
  var rows = byClass(c3.mount, 'pn-pass').map(function (r) { return r.textContent; });
  byClass(c3.mount, 'pn-name')[0].fire('click');
  return { noWatch: noWatch, noObs: noObs, rows: rows, selected: SELECTED,
    note: byClass(c3.mount, 'pn-note').map(function (n) { return n.textContent; }).join(' | '),
    source: byClass(c3.mount, 'pn-source')[0].textContent, posts: POSTS.length,
    title: byTag(c3.mount, 'H3')[0].textContent };
""")


def test_panel_lists_watched_passes_and_says_what_is_missing(ran):
    r = value(ran, "panel_text")
    assert "watchlist is empty" in r["noWatch"]
    assert "No observer yet" in r["noObs"]
    assert r["posts"] == 1
    assert len(r["rows"]) == 2  # the 4 degree pass is under the 10 degree default
    assert "NW > SE" in r["rows"][0] and "max 54 deg" in r["rows"][0]
    assert "in 30 min, visible" in r["rows"][0]
    assert "in 2 h 5 min" in r["rows"][1]
    assert r["selected"] == [25544]
    assert "Only while this page is open" in r["note"]
    assert "Passes: SGP4 on this server" in r["source"]
    assert r["title"] == "Pass alerts"


scenario("static_demo", r"""
  servePasses(function () { return { status: 200, body: { passes: [] } }; });
  var c = makeCtx({ isStatic: true });
  window.SDAPassNotify.init(c);
  await settle();
  return { text: c.mount.textContent, posts: POSTS.length };
""")


def test_static_demo_says_why_and_asks_nothing(ran):
    r = value(ran, "static_demo")
    assert "not available in the static demo" in r["text"]
    assert r["posts"] == 0


scenario("clamps", r"""
  var P = window.SDAPassNotify;
  return { lead: [0, 1, '30', 61, 'x', null, 10.4].map(P.clampLead),
           el: [-5, 0, '45', 120, undefined].map(P.clampMinEl),
           denied: P.permissionText('denied'), granted: P.permissionText('granted') };
""")


def test_lead_and_elevation_limits(ran):
    r = value(ran, "clamps")
    assert r["lead"] == [1, 1, 30, 60, 10, 10, 10]
    assert r["el"] == [0, 0, 45, 89, 10]
    assert r["denied"] == DENIED and r["granted"] == ""


@pytest.fixture(scope="module")
def ran(tmp_path_factory):
    return run_scenarios(
        tmp_path_factory.mktemp("passnotify"), ["passnotify.js"], SCENARIOS, PRELUDE,
    )


def test_page_registers_the_module():
    page = PAGE.read_text(encoding="utf-8")
    assert "{ global: 'SDAPassNotify', mount: 'ext-passnotify' }" in page
    assert '<div id="ext-passnotify"></div>' in page
    assert '<script src="static/js/passnotify.js"></script>' in page


def test_module_is_ascii_without_em_dashes():
    text = MODULE.read_text(encoding="utf-8")
    assert all(ord(ch) < 127 for ch in text)
    assert "innerHTML" not in text
