"""Tests for the globe's airport board module (static/js/airportboard.js) and its hooks
in infra.js and aviation.js.

The JavaScript runs under Node's `vm` with the DOM stub and vector fake Cesium from
tests/globe_vm.py; the board answer comes from the fake fetch table, shaped like the
server's (sda/routes/airportboard.py). Nothing touches the network.
"""

from __future__ import annotations

from pathlib import Path

import pytest

from tests.globe_vm import NODE, run_scenarios, value

ROOT = Path(__file__).resolve().parent.parent
PAGE = ROOT / "src" / "sda" / "templates" / "worldview.html"
JS = ROOT / "src" / "sda" / "templates" / "static" / "js"

pytestmark = pytest.mark.skipif(NODE is None, reason="node is not installed")

PRELUDE = r"""
Cesium.Cartesian3.fromDegreesArray = function (flat) {
  var out = [];
  for (var i = 0; i + 1 < flat.length; i += 2) {
    out.push(Cesium.Cartesian3.fromDegrees(flat[i], flat[i + 1], 0));
  }
  return out;
};
Cesium.PolylineDashMaterialProperty = function (o) { this.dash = true; this.color = o.color;
  this.dashLength = o.dashLength; };
var v = makeViewer();
var mount = new El('div');
document.body.appendChild(mount);
var CARDS = [];
var INTEL = [];
var ctx = { viewer: v, mount: mount, api: '', isStatic: false,
  showInfoCard: function (c) { CARDS.push(c); },
  addIntelItem: function (t) { INTEL.push(t); } };
var OPENED = [];
this.SDAAviation = { openCard: function (hex, hints) { OPENED.push([hex, hints]); } };
var HOURS = [];
for (var i = 0; i < 24; i++) {
  HOURS.push({ hour: '2026-11-23T' + (i < 2 ? '0' : '') + ((i + 8) % 24) + ':00:00Z',
    landings: i === 23 ? 3 : 0, departures: i === 23 ? 1 : 0 });
}
HOURS[23].hour = '2026-11-24T07:00:00Z';
var BOARD = {
  airport: { icao: 'KSFO', iata: 'SFO', name: 'San Francisco International Airport',
    municipality: 'San Francisco', country: 'US', lat: 37.61981, lon: -122.37482,
    elevation_ft: 13, type: 'Large airport', source: 'Airport: OurAirports (public domain)' },
  headline: 'Estimated from live positions; no airline schedules', estimate: true,
  method: 'Inbound: aircraft whose filed route ends here.',
  inbound: [
    { hex: 'a1b2c3', callsign: 'UAL2', type: 'B738', lat: 37.8, lon: -121.9, alt_ft: 9800,
      gs_kt: 250, track: 250, distance_nm: 25.4, eta: '2026-11-24T07:26:00Z', minutes: 6,
      allowance_min: 0, estimate: true, basis: 'route',
      origin: { icao: 'KDEN', name: 'Denver Intl', location: 'Denver' } },
    { hex: 'b1b2c3', callsign: '', type: '', lat: 37.5, lon: -122.1, alt_ft: 2800,
      gs_kt: 160, track: 290, distance_nm: 13.5, eta: '2026-11-24T07:25:00Z', minutes: 5,
      allowance_min: 0, estimate: true, basis: 'track', origin: null }
  ],
  inbound_total: 2,
  outbound: [{ hex: 'c1b2c3', callsign: 'DAL690', type: 'A321', lat: 37.61, lon: -122.38,
    alt_ft: null, gs_kt: 0, destination: { icao: 'KATL', name: 'Atlanta', location: 'Atlanta' },
    status: 'at the gate or holding', estimate: true }],
  outbound_total: 1, on_ground: 12,
  last_24h: { landings: [{ hex: 'd1', callsign: 'SKW1', type: 'E75L',
    time: '2026-11-24T07:12:00Z', estimate: true }], departures: [],
    landing_count: 1, departure_count: 0 },
  runway_in_use: { ends: ['28L', '28R'], heading_deg: 298, votes: 2, tracks: 2,
    sentence: 'Landing 28L/28R (heading 298 deg true): 2 of 2 landing track(s) in the ' +
      'last 30 minutes.' },
  runways: [
    { runway: '10R/28L', line: [[-122.3933, 37.6261], [-122.3612, 37.6125]],
      rows: [['Runway', '10R / 28L']] },
    { runway: '1R/19L', line: [[-122.3818, 37.6063], [-122.3706, 37.6271]],
      rows: [['Runway', '1R / 19L']] } ],
  movements_per_hour: HOURS,
  withheld: 1, withheld_note: "1 aircraft withheld at their owners' request (PIA or LADD)",
  weather: { metar: { id: 'KSFO', category: 'VFR',
    raw: 'KSFO 240756Z 18003KT 10SM FEW009 BKN200 09/08 A3019' },
    taf: { raw: 'TAF KSFO 240547Z 2406/2512 VRB05KT P6SM FEW200', rows: [] } },
  positions: { count: 80, sources: ['adsb.lol (ODbL 1.0)'] },
  routes: { looked_up: 40, waiting: 3,
    note: 'Routes for 3 more callsign(s) load on the next refresh.' },
  coverage: 'Landings and departures seen while this board was open (since ' +
    '2026-11-24T07:00:00Z). Hours before that are empty, not quiet.',
  sources: ['Airport: OurAirports (public domain)', 'VRS standing data via adsb.lol (CC0)'],
  generated_at: '2026-11-24T07:20:00Z'
};
route('/api/airports/KSFO/board', BOARD);
route('/api/airports/ZZZZ/board', { detail: 'ZZZZ is not an airport this server knows.' }, 404);
function ds() {
  return v.dataSources.list.filter(function (d) { return d.name === 'sda-airportboard'; })[0];
}
function boardEl() { return document.getElementById('apb-board'); }
"""

TEARDOWN = "if (this.SDAAirportBoard) SDAAirportBoard.close();"

SCENARIOS: dict[str, str] = {}


def scenario(name: str, body: str) -> None:
    assert name not in SCENARIOS
    SCENARIOS[name] = body


@pytest.fixture(scope="module")
def ran(tmp_path_factory) -> dict:
    return run_scenarios(tmp_path_factory.mktemp("airportboard"), ["airportboard.js"], SCENARIOS,
                         extra_prelude=PRELUDE, teardown=TEARDOWN)


scenario("model", r"""
var A = SDAAirportBoard;
var mdl = A.boardModel(BOARD);
return { m: mdl, eta: [A.etaText({ eta: '2026-11-24T07:26:00Z', minutes: 6 }),
  A.etaText({ eta: '2026-11-24T07:26:00Z', minutes: 0 }), A.etaText({})],
  codes: [A.normCode(' ksfo '), A.normCode('SFO'), A.normCode('K-FO'), A.normCode(null)],
  bars: A.hourBars(mdl.hourly).slice(-2), none: A.boardModel(null),
  ring: A.circle(0, 0, 5000, 4).length,
  alt: [A.altText(9800, false), A.altText(-100, false), A.altText(null, false),
        A.altText(null, true)] };
""")


def test_board_model(ran):
    r = value(ran, "model")
    m = r["m"]
    assert m["headline"] == "Estimated from live positions; no airline schedules"
    assert m["title"].startswith("KSFO / SFO")
    assert m["inbound"][0]["cells"] == ["est. 07:26Z (in 6 min)", "UAL2", "KDEN Denver", "B738",
                                        "25 nm", "9,800 ft"]
    assert m["inbound"][1]["cells"][1] == "B1B2C3"
    assert m["inbound"][1]["cells"][2] == "no route (inferred from track)"
    assert m["outbound"][0]["cells"] == ["DAL690", "KATL Atlanta", "A321",
                                         "at the gate or holding"]
    assert m["runwayEnds"] == ["28L", "28R"]
    assert m["landings"] == [["07:12Z", "SKW1", "E75L"]]
    assert m["metarLine"].startswith("VFR  KSFO 240756Z")
    assert any("owners' request" in n for n in m["notes"])
    assert any("empty, not quiet" in n for n in m["notes"])
    assert r["eta"] == ["est. 07:26Z (in 6 min)", "est. due 07:26Z", "est. unknown"]
    assert r["codes"] == ["KSFO", "SFO", None, None]
    assert r["bars"][1]["frac"] == 1 and r["bars"][1]["n"] == 4
    assert r["bars"][0]["n"] == 0
    assert r["none"] is None
    assert r["ring"] == 5
    assert r["alt"] == ["9,800 ft", "under 100 ft", "not reported", "ground"]


scenario("open", r"""
SDAAirportBoard.init(ctx);
var input = byTag(mount, 'INPUT')[0];
input.value = 'ksfo';
byTag(mount, 'BUTTON')[0].fire('click');
await settle();
var b = boardEl();
var ents = ds().entities.values;
var types = ents.map(function (e) { return e.properties && e.properties.type; });
var inbound = ents.filter(function (e) {
  return e.properties.type === 'inbound aircraft (estimate)'; });
var dashed = ents.filter(function (e) { return e.polyline && e.polyline.material &&
  e.polyline.material.dash; }).length;
inbound[0].sdaPick();
var rows = byTag(b, 'TR').filter(function (tr) { return tr.has('apb-click'); });
rows[2].fire('click');
return { url: REQUESTS[0], shown: b.style.display, text: b.textContent, types: types,
  hollow: inbound[0].point.color.css, labels: inbound.map(function (e) { return e.label.text; }),
  dashed: dashed, card: CARDS[CARDS.length - 1], opened: OPENED,
  runway: ents.filter(function (e) { return e.properties.type === 'runway in use'; })
    .map(function (e) { return e.name; }),
  allPickable: ents.every(function (e) { return e.name && e.properties && e.properties.type &&
    e.properties.detail_rows && e.properties.detail_rows.length; }),
  intel: INTEL, state: SDAAirportBoard.state().code, flown: !!v.camera.flown };
""")


def test_open_draws_estimates_and_board(ran):
    r = value(ran, "open")
    assert r["url"] == "/api/airports/KSFO/board"
    assert r["shown"] == "block"
    text = r["text"]
    assert "ESTIMATE  Estimated from live positions; no airline schedules" in text
    assert "Arrivals, estimated (2)" in text and "Departures, estimated (1 of 12" in text
    assert "Landing 28L/28R" in text and "TAF KSFO" in text
    assert "Sources: Airport: OurAirports" in text
    # Inbound aircraft are hollow rings, joined to the airport by dashed lines.
    assert r["hollow"] == "transparent"
    assert r["labels"][0] == "UAL2 est. 07:26Z (in 6 min)"
    assert r["dashed"] >= 3  # ground zone + two inbound paths
    assert r["types"].count("airport board") == 1
    assert r["runway"] == ["KSFO runway 10R/28L (in use, estimated)"]
    assert r["allPickable"] is True
    assert r["card"]["type"] == "inbound aircraft (estimate)"
    assert ["Bound for", "KSFO (estimate)"] in r["card"]["rows"]
    # The card click and the departure row both open the aircraft card.
    assert [o[0] for o in r["opened"]] == ["a1b2c3", "c1b2c3"]
    assert r["state"] == "KSFO" and r["flown"] is True
    assert any("Airport board" in t for t in r["intel"])


scenario("missing", r"""
SDAAirportBoard.init(ctx);
await SDAAirportBoard.open('ZZZZ');
var bad = SDAAirportBoard.open('K-FO');
await settle();
var note = byClass(mount, 'apb-note')[0].textContent;
return { note: note, entities: ds().entities.values.length, shown: boardEl().style.display };
""")


def test_failure_is_a_sentence(ran):
    r = value(ran, "missing")
    assert "Type an airport code" in r["note"]
    assert r["entities"] == 0 and r["shown"] != "block"


scenario("missing_detail", r"""
SDAAirportBoard.init(ctx);
await SDAAirportBoard.open('ZZZZ');
await settle();
return byClass(mount, 'apb-note')[0].textContent;
""")


def test_unknown_airport_sentence(ran):
    assert "did not load: ZZZZ is not an airport" in value(ran, "missing_detail")


scenario("close", r"""
SDAAirportBoard.init(ctx);
await SDAAirportBoard.open('KSFO');
await settle();
var before = ds().entities.values.length;
SDAAirportBoard.close();
return { before: before, after: ds().entities.values.length, shown: boardEl().style.display,
  code: SDAAirportBoard.state().code };
""")


def test_close_clears_globe(ran):
    r = value(ran, "close")
    assert r["before"] > 0 and r["after"] == 0
    assert r["shown"] == "none" and r["code"] is None


scenario("hooks", r"""
SDAAirportBoard.init(ctx);
var card = new El('div');
var b = SDAAirportBoard.attach(card, 'KSFO');
var none = SDAAirportBoard.attach(card, '');
var row = new El('span');
var two = SDAAirportBoard.attachRoute(row, { origin: { icao: 'KDEN' },
  destination: { icao: 'KSFO' } });
two[1].fire('click');
await settle();
return { label: b.textContent, none: none, two: two.map(function (x) { return x.textContent; }),
  req: REQUESTS.slice() };
""")


def test_card_hooks(ran):
    r = value(ran, "hooks")
    assert r["label"] == "AIRPORT BOARD KSFO" and r["none"] is None
    assert r["two"] == ["BOARD KDEN", "BOARD KSFO"]
    assert r["req"] == ["/api/airports/KSFO/board"]


scenario("static", r"""
ctx.isStatic = true;
SDAAirportBoard.init(ctx);
await SDAAirportBoard.open('KSFO');
return { req: REQUESTS.length, text: mount.textContent,
  disabled: byTag(mount, 'INPUT')[0].disabled };
""")


def test_static_demo(ran):
    r = value(ran, "static")
    assert r["req"] == 0 and r["disabled"] is True
    assert "needs the live server" in r["text"]
    assert "no airline schedules" in r["text"]


def test_page_registers_module():
    html = PAGE.read_text(encoding="utf-8")
    assert '<div id="ext-airportboard"></div>' in html
    assert '<script src="static/js/airportboard.js"></script>' in html
    assert "{ global: 'SDAAirportBoard', mount: 'ext-airportboard' }" in html
    assert html.count("SDAAirportBoard") == 1


def test_hooks_are_one_line_each():
    infra = (JS / "infra.js").read_text(encoding="utf-8")
    aviation = (JS / "aviation.js").read_text(encoding="utf-8")
    assert infra.count("SDAAirportBoard") == 2  # the guard and the call, one line
    assert aviation.count("SDAAirportBoard") == 2
    for src in (infra, aviation):
        assert len([ln for ln in src.splitlines() if "SDAAirportBoard" in ln]) == 1
