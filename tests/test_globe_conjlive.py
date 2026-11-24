"""Tests for the live conjunction module (static/js/conjlive.js).

Runs under Node's `vm` with the DOM stub from tests/globe_vm.py and a fake WebSocket
whose messages each scenario drives by hand.
"""

from __future__ import annotations

import pytest

from tests.globe_vm import NODE, run_scenarios, value

needs_node = pytest.mark.skipif(NODE is None, reason="node is not installed")

EXTRA = r"""
var SOCKETS = [];
function FakeSocket(url) { this.url = url; this.sent = []; this.closed = false;
  SOCKETS.push(this); }
FakeSocket.prototype.send = function (t) { this.sent.push(JSON.parse(t)); };
FakeSocket.prototype.close = function () { this.closed = true; };
FakeSocket.prototype.open = function () { this.onopen && this.onopen(); };
FakeSocket.prototype.say = function (o) {
  this.onmessage && this.onmessage({ data: JSON.stringify(o) });
};
FakeSocket.prototype.drop = function () { this.onclose && this.onclose(); };
this.WebSocket = FakeSocket;
this.location = { protocol: 'http:', host: 'localhost:8041' };

var TIMERS = [];
var realSetTimeout = setTimeout;
// Reconnect waits are recorded, never run; the zero-delay ticks settle() needs still run.
this.setTimeout = function (fn, ms) {
  if (ms >= 1000) { TIMERS.push(ms); return -1; }
  return realSetTimeout(fn, ms);
};

function E(p, s, risk, tca, extra) {
  var e = { primary_norad_id: p, secondary_norad_id: s, risk: risk || 'LOW',
    tca: tca || '2026-11-20T12:00:30+00:00', miss_distance_km: 4.25, pc: 0,
    primary_name: 'SAT ' + p, secondary_name: 'SAT ' + s };
  if (extra) Object.keys(extra).forEach(function (k) { e[k] = extra[k]; });
  return e;
}
var DRAWN = [], INTEL = [];
function makeCtx(o) {
  var c = { mount: new El('div'), api: '', isStatic: false,
    setConjunctions: function (evs) { DRAWN.push(evs.map(SDAConjLive.key)); },
    addIntelItem: function (t) { INTEL.push(t); } };
  if (o) Object.keys(o).forEach(function (k) { c[k] = o[k]; });
  return c;
}
function statusOf(ctx) {
  return all(ctx.mount).filter(function (x) {
    return x.className === 'cl-status'; })[0].textContent;
}
var SNAP = { type: 'snapshot', generated: '2026-11-20T11:58:00+00:00', running: false,
  error: null, enabled: true, automatic: true, hours: 24, threshold_km: 10,
  events: [E(1, 2), E(3, 4)] };
"""

SCENARIOS: dict[str, str] = {}


def scenario(name: str, body: str) -> None:
    assert name not in SCENARIOS
    SCENARIOS[name] = body


scenario("key", r"""
return SDAConjLive.key({ primary_norad_id: 5, secondary_norad_id: 3,
  tca: '2026-11-20T12:00:30+00:00' });
""")

scenario("key_variants", r"""
return [SDAConjLive.key({ primary_norad_id: 3, secondary_norad_id: 5,
          tca: '2026-11-20T12:00:59.123456+00:00' }),
        SDAConjLive.key({ primary_norad_id: 1, secondary_norad_id: 2,
          tca: '2026-11-20T13:00:10+01:00' })];
""")

scenario("merge", r"""
var events = [E(1, 2), E(3, 4)];
var out = SDAConjLive.merge(events, { 'new': [E(5, 6)], changed: [E(3, 4, 'HIGH')],
  cleared: ['1-2-2026-11-20T12:00Z'] });
var r34 = out.filter(function (e) { return e.primary_norad_id === 3; })[0];
return { keys: out.map(SDAConjLive.key), risk34: r34.risk, inputLeft: events.length };
""")

scenario("snapshot_then_update", r"""
var ctx = makeCtx();
SDAConjLive.init(ctx);
var s = SOCKETS[0];
s.open();
s.say(SNAP);
var afterSnap = statusOf(ctx);
s.say({ type: 'update', generated: '2026-11-20T14:05:00+00:00', error: null,
  'new': [E(7, 8, 'CRITICAL'), E(9, 10, 'MODERATE'),
          E(11, 12, 'CRITICAL', null, { formation_excluded: true })], changed: [],
  cleared: ['1-2-2026-11-20T12:00Z'] });
return { url: s.url, sent: s.sent, drawn: DRAWN, intel: INTEL, afterSnap: afterSnap,
  status: statusOf(ctx), events: SDAConjLive.events().length };
""")

scenario("total_beyond_shown", r"""
var ctx = makeCtx();
SDAConjLive.init(ctx);
var s = SOCKETS[0];
s.open();
s.say(Object.assign({}, SNAP, { total: 1430 }));
return statusOf(ctx);
""")

scenario("failed_update_keeps_events", r"""
var ctx = makeCtx();
SDAConjLive.init(ctx);
var s = SOCKETS[0];
s.open();
s.say(SNAP);
s.say({ type: 'update', generated: '2026-11-20T11:58:00+00:00', error: 'catalog swapped',
  'new': [], changed: [], cleared: [] });
return { drawn: DRAWN.length, events: SDAConjLive.events().length, status: statusOf(ctx),
  intel: INTEL };
""")

scenario("off_does_not_reconnect", r"""
var ctx = makeCtx();
SDAConjLive.init(ctx);
var s = SOCKETS[0];
s.open();
s.say({ type: 'snapshot', generated: null, running: false, error: null, events: [],
  enabled: false });
s.drop();
return { sockets: SOCKETS.length, timers: TIMERS, status: statusOf(ctx), drawn: DRAWN.length };
""")

scenario("backoff_doubles_to_a_minute", r"""
var ctx = makeCtx();
SDAConjLive.init(ctx);
var m = SDAConjLive._module();
for (var i = 0; i < 6; i++) { SOCKETS[SOCKETS.length - 1].drop(); m.connect(); }
var waits = TIMERS.slice();
SOCKETS[SOCKETS.length - 1].open();
SOCKETS[SOCKETS.length - 1].say(SNAP);
SOCKETS[SOCKETS.length - 1].drop();
return { waits: waits, afterGood: TIMERS[TIMERS.length - 1], status: statusOf(ctx) };
""")

scenario("static_build_opens_nothing", r"""
var ok = SDAConjLive.init(makeCtx({ isStatic: true }));
return { ok: ok, sockets: SOCKETS.length };
""")

scenario("follow_off_stops_drawing", r"""
var ctx = makeCtx();
SDAConjLive.init(ctx);
var s = SOCKETS[0];
s.open();
SDAConjLive.setEnabled(false);
s.say(SNAP);
var whileOff = DRAWN.length;
SDAConjLive.setEnabled(true);
return { whileOff: whileOff, afterOn: DRAWN.length };
""")

scenario("offline_idle_and_run_now", r"""
var ctx = makeCtx();
SDAConjLive.init(ctx);
var s = SOCKETS[0];
s.open();
s.say({ type: 'snapshot', generated: null, running: false, error: null, events: [],
  enabled: true, automatic: false, hours: 24, threshold_km: 10 });
var idle = statusOf(ctx);
route('/api/live-screen/run', { started: true }, 202);
SDAConjLive._module().runNow();
await settle();
return { idle: idle, running: statusOf(ctx), requests: REQUESTS };
""")


@pytest.fixture(scope="module")
def ran(tmp_path_factory):
    if NODE is None:
        pytest.skip("node is not installed")
    return run_scenarios(tmp_path_factory.mktemp("conjlive"), ["conjlive.js"], SCENARIOS, EXTRA)


@needs_node
def test_key_matches_python(ran):
    # Same string as sda.livescreen.event_key for the same event.
    assert value(ran, "key") == "3-5-2026-11-20T12:00Z"
    assert value(ran, "key_variants") == ["3-5-2026-11-20T12:00Z", "1-2-2026-11-20T12:00Z"]


@needs_node
def test_merge_applies_new_changed_cleared(ran):
    got = value(ran, "merge")
    assert {"keys": got["keys"], "risk34": got["risk34"]} == {
        "keys": ["3-4-2026-11-20T12:00Z", "5-6-2026-11-20T12:00Z"], "risk34": "HIGH"}
    assert got["inputLeft"] == 2


@needs_node
def test_snapshot_then_update_draws_and_announces(ran):
    got = value(ran, "snapshot_then_update")
    assert got["url"] == "ws://localhost:8041/ws/conjunctions"
    assert got["sent"] == [{"norad_ids": None}]
    assert got["drawn"][0] == ["1-2-2026-11-20T12:00Z", "3-4-2026-11-20T12:00Z"]
    assert sorted(got["drawn"][1]) == [
        "11-12-2026-11-20T12:00Z", "3-4-2026-11-20T12:00Z", "7-8-2026-11-20T12:00Z",
        "9-10-2026-11-20T12:00Z"]
    # The docked pair (11, 12) is drawn but not announced.
    assert got["intel"] == ["New CRITICAL conjunction: SAT 7 and SAT 8 at 12:00 UTC, 4.25 km"]
    assert got["afterSnap"] == "Live screen: 2 events, run 11:58 UTC."
    assert got["status"] == ("Live screen: 4 events (1 in docked or co-orbiting sets), "
                             "run 14:05 UTC.")


@needs_node
def test_status_counts_the_whole_screen(ran):
    assert value(ran, "total_beyond_shown") == (
        "Live screen: 1430 events (the 2 most urgent shown), run 11:58 UTC.")


@needs_node
def test_failed_update_keeps_last_good_on_globe(ran):
    got = value(ran, "failed_update_keeps_events")
    assert got["drawn"] == 1 and got["events"] == 2
    assert got["status"] == ("Live screen failed: catalog swapped. Still showing 2 events "
                             "from 11:58 UTC.")
    assert got["intel"] == ["Live conjunction screen failed: catalog swapped"]


@needs_node
def test_off_server_is_said_and_not_retried(ran):
    got = value(ran, "off_does_not_reconnect")
    assert got["sockets"] == 1 and got["timers"] == [] and got["drawn"] == 0
    assert got["status"] == "Live screen off on this server (SDA_LIVE_SCREEN=0)."


@needs_node
def test_reconnect_backoff(ran):
    got = value(ran, "backoff_doubles_to_a_minute")
    assert got["waits"] == [5000, 10000, 20000, 40000, 60000, 60000]
    assert got["afterGood"] == 5000
    assert got["status"] == ("Live screen: connection lost, retrying in 5 s "
                             "(showing the run of 11:58 UTC).")


@needs_node
def test_static_build_opens_no_socket(ran):
    assert value(ran, "static_build_opens_nothing") == {"ok": False, "sockets": 0}


@needs_node
def test_show_on_globe_toggle(ran):
    assert value(ran, "follow_off_stops_drawing") == {"whileOff": 0, "afterOn": 1}


@needs_node
def test_offline_idle_line_and_run_now(ran):
    got = value(ran, "offline_idle_and_run_now")
    assert got["idle"].startswith("Live screen idle: this server is offline")
    assert got["running"] == "Screening the catalog now..."
    assert got["requests"] == ["/api/live-screen/run"]
