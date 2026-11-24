"""Tests for the relative-motion panel (static/js/relmotion.js), run under Node.

The module only draws what the server returns, so the fake fetch answers with
recorded-shape bodies of /api/relative-motion, /api/cw-tradespace and
/api/proximity. Offline.
"""

from __future__ import annotations

import pytest

from tests.globe_vm import NODE, run_scenarios, value

pytestmark = pytest.mark.skipif(NODE is None, reason="node is not installed")

PRELUDE = r"""
var DRAWN = { calls: 0, text: [] };
El.prototype.getContext = function () {
  var noop = function () { DRAWN.calls++; };
  return { clearRect: noop, strokeRect: noop, beginPath: noop, moveTo: noop, lineTo: noop,
    stroke: noop, fillRect: noop, fillText: function (t) { DRAWN.text.push(String(t)); },
    font: '', strokeStyle: '', fillStyle: '', lineWidth: 1 };
};
var MOTION = {
  primary: { norad_id: 25544, name: 'ISS (ZARYA)' },
  secondary: { norad_id: 67796, name: 'CREW DRAGON 12' },
  center: '2026-10-12T02:58:33+00:00', frame: 'RIC', units: 'km',
  points: [ { t: -60, r: -0.02, i: -26.8, c: -0.25 }, { t: 0, r: -0.02, i: -26.4, c: -0.25 },
            { t: 60, r: -0.02, i: -26.0, c: -0.25 } ],
  at_center: { r: -0.02, i: -26.4, c: -0.25, range_km: 26.4 },
  cw: { deviation_km: 0.03, valid: true,
        sentence: 'Clohessy-Wiltshire drifts 0.03 km from SGP4 over this span.' }
};
function tradeRows() {
  var rows = [];
  [0.5, 2].forEach(function (lead) {
    [0.01, 0.1].forEach(function (dv) {
      ['R', 'I', 'C'].forEach(function (axis) {
        [1, -1].forEach(function (sign) {
          rows.push({ lead_hours: lead, axis: axis, sign: sign, dv_m_s: dv,
            miss_km: 26.4 + (axis === 'I' ? sign * dv * lead * 10 : dv), valid: lead < 1 });
        });
      });
    });
  });
  return rows;
}
var TRADE = {
  miss_km_before: 26.4, rows: tradeRows(), guide: true,
  cw: { valid: false, sentence: 'Clohessy-Wiltshire drifts 3.10 km from SGP4 over the longest ' +
        'lead (2 h), so the CW figures are a guide only.' },
  encounter: { valid: true },
  note: 'Clohessy-Wiltshire, one impulsive burn on the primary. A guide for comparing ' +
        'options, not a maneuver plan.'
};
var PROX = {
  primary: { norad_id: 25544, name: 'ISS (ZARYA)' }, radius_km: 50, truncated: false,
  note: 'Every object that comes within 50 km of ISS (ZARYA) in 6 h.',
  hits: [
    { norad_id: 49044, name: 'ISS (NAUKA)', tca: '2026-10-12T03:27:40+00:00', range_km: 0,
      relative_velocity_km_s: 0, co_located: true, ric_km: { r: 0, i: 0, c: 0 } },
    { norad_id: 67796, name: 'CREW DRAGON 12', tca: '2026-10-12T02:58:33+00:00',
      range_km: 26.3991, relative_velocity_km_s: 0.0298, co_located: false,
      ric_km: { r: -0.02, i: -26.4, c: -0.25 } }
  ]
};
function makeCtx(opts) {
  opts = opts || {};
  var mount = new El('div');
  document.body.appendChild(mount);
  var card = new El('aside'); card.id = 'info-panel';
  var pin = new El('button'); pin.id = 'btn-pin'; pin.textContent = 'PIN';
  card.appendChild(pin);
  document.body.appendChild(card);
  var selected = [];
  var ctx = {
    mount: mount, api: '', isStatic: !!opts.isStatic,
    satEngine: { selectedId: opts.selectedId === undefined ? null : opts.selectedId },
    selectSatellite: function (id) { selected.push(id); },
    simNow: function () { return new Date('2026-10-12T03:27:00Z'); },
    getConjunction: function () { return opts.conjunction || null; }
  };
  return { ctx: ctx, mount: mount, card: card, selected: selected };
}
function texts(root) { return all(root).map(function (n) { return n._text; }).join(' | '); }
"""

SCENARIOS: dict[str, str] = {}


def scenario(name: str, body: str) -> None:
    assert name not in SCENARIOS
    SCENARIOS[name] = body


@pytest.fixture(scope="module")
def ran(tmp_path_factory) -> dict:
    return run_scenarios(tmp_path_factory.mktemp("relmotion"), ["relmotion.js"], SCENARIOS,
                         extra_prelude=PRELUDE)


scenario("helpers", r"""
  var R = window.SDARelMotion;
  var pts = [{ r: -2, i: 0, c: -0.5 }, { r: 1, i: 4, c: 0.5 }, { r: 0, i: 2, c: 0 }];
  var rows = [
    { lead_hours: 1, dv_m_s: 0.5, miss_km: 3, axis: 'I', sign: 1 },
    { lead_hours: 1, dv_m_s: 0.1, miss_km: 2.5, axis: 'I', sign: -1 },
    { lead_hours: 1, dv_m_s: 0.1, miss_km: 2.1, axis: 'R', sign: 1 },
    { lead_hours: 1, dv_m_s: 0.05, miss_km: 1.0, axis: 'I', sign: 1 },
    { lead_hours: 0.5, dv_m_s: 1, miss_km: 2.2, axis: 'C', sign: 1 },
    { lead_hours: 0.5, dv_m_s: 0.5, miss_km: 1.9, axis: 'I', sign: 1 },
    { lead_hours: 6, dv_m_s: 0.01, miss_km: 0.4, axis: 'I', sign: 1 }
  ];
  return { bounds: R.plotBounds(pts), empty: R.plotBounds([]), cheap: R.cheapest(rows, 2),
           none: R.cheapest(rows, 50), fmt: [R.fmtKm(0.01234), R.fmtKm(26.39), R.fmtKm(null),
           R.fmtLead(0.5), R.fmtLead(12)], label: R.burnLabel(rows[1]),
           targets: [R.targetFor(0.3), R.targetFor(26.4), R.targetFor(null)] };
""")


def test_helpers(ran):
    r = value(ran, "helpers")
    assert r["bounds"] == {"r": [-2.2, 2.2], "i": [-4.4, 4.4], "c": [-0.55, 0.55]}
    assert r["empty"] == {"r": [-0.01, 0.01], "i": [-0.01, 0.01], "c": [-0.01, 0.01]}
    # One row per lead that reaches the target, the smallest burn, the larger miss on a tie.
    assert [(c["lead_hours"], c["dv_m_s"], c["miss_km"]) for c in r["cheap"]] == [
        (0.5, 1, 2.2), (1, 0.1, 2.5)]
    assert r["none"] == []
    assert r["fmt"] == ["0.012", "26.4", "--", "30 min", "12 h"]
    assert r["label"] == "-I 0.1 m/s"
    assert r["targets"] == [2, 53, 2]


scenario("follows_open_conjunction", r"""
  route('/api/relative-motion', MOTION);
  route('/api/cw-tradespace', TRADE);
  var k = makeCtx({ conjunction: { primary: 25544, secondary: 67796, tca: '2026-10-12T02:58:33Z',
                                   primary_name: 'ISS (ZARYA)',
                                   secondary_name: 'CREW DRAGON 12' } });
  var ok = window.SDARelMotion.init(k.ctx);
  await settle();
  var cells = byTag(k.mount, 'TD');
  return { ok: ok, requests: REQUESTS, text: texts(k.mount), drawn: DRAWN.calls,
           guideCells: cells.filter(function (c) { return c.has('rm-guide'); }).length,
           cells: cells.length, labels: DRAWN.text };
""")


def test_follows_open_conjunction(ran):
    r = value(ran, "follows_open_conjunction")
    assert r["ok"] is True
    assert r["requests"] == ["/api/relative-motion", "/api/cw-tradespace"]
    t = r["text"]
    assert "ISS (ZARYA) and CREW DRAGON 12 (conjunction)" in t
    assert "Clohessy-Wiltshire drifts 0.03 km from SGP4 over this span." in t
    assert "so the CW figures are a guide only" in t
    assert "not a maneuver plan" in t
    assert "No burn in the table reaches 53 km." in t
    assert r["drawn"] > 0 and any(s.startswith("I in-track") for s in r["labels"])
    # 2 sizes x 2 leads; the 2 h column is past CW's validity and shown as a guide.
    assert r["cells"] == 4 and r["guideCells"] == 2


scenario("conjunction_event_reloads", r"""
  route('/api/relative-motion', MOTION);
  route('/api/cw-tradespace', TRADE);
  var k = makeCtx();
  window.SDARelMotion.init(k.ctx);
  await settle();
  var before = REQUESTS.length;
  fireDoc('sda:conjunction-open', { detail: { primary: 25544, secondary: 67796,
                                              tca: '2026-10-12T02:58:33Z' } });
  await settle();
  return { before: before, after: REQUESTS.slice() };
""")


def test_conjunction_event_reloads(ran):
    r = value(ran, "conjunction_event_reloads")
    assert r["before"] == 0
    assert r["after"] == ["/api/relative-motion", "/api/cw-tradespace"]


scenario("neighbours_button", r"""
  route('/api/proximity/', PROX);
  route('/api/relative-motion', MOTION);
  route('/api/cw-tradespace', TRADE);
  var k = makeCtx({ selectedId: 25544 });
  window.SDARelMotion.init(k.ctx);
  var btn = document.getElementById('btn-neighbours');
  var order = k.card.children.map(function (c) { return c.id; });
  btn.fire('click');
  await settle();
  var hits = byClass(k.mount, 'rm-hit');
  var hitText = hits.map(function (h) { return h.textContent; });
  hits[1].fire('click');
  await settle();
  return { order: order, requests: REQUESTS, hitText: hitText, selected: k.selected,
           title: byClass(k.mount, 'rm-pair')[0].textContent };
""")


def test_neighbours_button(ran):
    r = value(ran, "neighbours_button")
    assert r["order"] == ["btn-neighbours", "btn-pin"]
    assert r["requests"][0] == (
        "/api/proximity/25544?hours=6&radius_km=50&start=2026-10-12T03%3A27%3A00.000Z")
    assert "same elements (docked or catalogued together)" in r["hitText"][0]
    assert r["hitText"][1].startswith("CREW DRAGON 12 (67796) 26.4 km")
    assert r["selected"] == [67796]
    assert r["requests"][1:] == ["/api/relative-motion", "/api/cw-tradespace"]
    assert r["title"] == "ISS (ZARYA) and CREW DRAGON 12"


scenario("neighbours_follow_selection_event", r"""
  route('/api/proximity/', PROX);
  var k = makeCtx();
  window.SDARelMotion.init(k.ctx);
  fireDoc('sda:satellite-selected', { detail: { noradId: 49044, name: 'ISS (NAUKA)' } });
  document.getElementById('btn-neighbours').fire('click');
  await settle();
  return REQUESTS[0];
""")


def test_neighbours_follow_selection_event(ran):
    assert value(ran, "neighbours_follow_selection_event").startswith("/api/proximity/49044?")


scenario("nothing_selected", r"""
  var k = makeCtx();
  window.SDARelMotion.init(k.ctx);
  document.getElementById('btn-neighbours').fire('click');
  await settle();
  return { requests: REQUESTS.length, status: byClass(k.mount, 'rm-status')[0].textContent };
""")


def test_nothing_selected_says_so(ran):
    r = value(ran, "nothing_selected")
    assert r["requests"] == 0 and r["status"] == "Select a satellite first, then press NEIGHBOURS."


scenario("server_errors_are_sentences", r"""
  route('/api/relative-motion', { detail: 'SGP4 cannot place X (1) over the whole span.' }, 422);
  route('/api/cw-tradespace', TRADE);
  route('/api/proximity/', {}, 503);
  var k = makeCtx({ selectedId: 25544 });
  window.SDARelMotion.init(k.ctx);
  var loaded = await window.SDARelMotion.loadPair(25544, 1, '2026-10-12T00:00:00Z');
  await window.SDARelMotion.findNeighbours(25544);
  await settle();
  return { loaded: loaded, text: texts(k.mount) };
""")


def test_server_errors_are_sentences(ran):
    r = value(ran, "server_errors_are_sentences")
    assert r["loaded"] is False
    want = "Relative motion did not load: SGP4 cannot place X (1) over the whole span."
    assert want in r["text"]
    assert "The neighbours search failed: The server answered 503." in r["text"]


scenario("static_demo", r"""
  var k = makeCtx({ isStatic: true, selectedId: 25544,
                    conjunction: { primary: 1, secondary: 2, tca: '2026-01-01T00:00:00Z' } });
  window.SDARelMotion.init(k.ctx);
  document.getElementById('btn-neighbours').fire('click');
  await settle();
  return { requests: REQUESTS.length, text: texts(k.mount) };
""")


def test_static_demo_makes_no_requests(ran):
    r = value(ran, "static_demo")
    assert r["requests"] == 0
    assert "needs the live server" in r["text"]


scenario("reinit_keeps_one_button", r"""
  var k = makeCtx();
  window.SDARelMotion.init(k.ctx);
  window.SDARelMotion.init(k.ctx);
  window.SDARelMotion.setEnabled(false);
  return { buttons: byTag(k.card, 'BUTTON').filter(function (b) {
             return b.id === 'btn-neighbours'; }).length,
           panels: byClass(k.mount, 'panel').length,
           hidden: byClass(k.mount, 'panel')[0].style.display };
""")


def test_reinit_keeps_one_button_and_panel(ran):
    r = value(ran, "reinit_keeps_one_button")
    assert r == {"buttons": 1, "panels": 1, "hidden": "none"}


scenario("stale_elements_say_why", r"""
  var stale = { stale: true, sentence: 'The elements of ISS (ZARYA) (20.3 days) are more ' +
    'than 14 days from this time, so SGP4 may be kilometres off and every figure here is a ' +
    'guide only.' };
  route('/api/relative-motion', Object.assign({}, MOTION, { elements: stale, guide: true }));
  route('/api/cw-tradespace', Object.assign({}, TRADE, { elements: stale, guide: true }));
  var k = makeCtx({ conjunction: { primary: 25544, secondary: 67796,
                                   tca: '2026-10-12T02:58:33Z' } });
  window.SDARelMotion.init(k.ctx);
  await settle();
  var heads = byClass(k.mount, 'rm-cw');
  return { text: texts(k.mount), heads: heads.length,
           guides: heads.filter(function (h) { return h.has('rm-guide'); }).length };
""")


def test_stale_elements_say_why(ran):
    r = value(ran, "stale_elements_say_why")
    # Once under the motion plot and once over the burn table, both styled as a guide.
    assert r["text"].count("more than 14 days from this time") == 2
    assert r["heads"] == 2 and r["guides"] == 2
