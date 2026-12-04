"""Tests for Explore nearby (static/js/places.js).

The JavaScript runs under Node's `vm` with the DOM stub and vector fake Cesium from
tests/globe_vm.py; nothing touches the network. /api/places, Open-Meteo (the
local time zone) and Wikidata answer from the fake fetch table.
"""

from __future__ import annotations

import json
import re
from dataclasses import asdict
from pathlib import Path

import pytest

from sda.places import (
    CATEGORIES,
    CATEGORY_NAMES,
    STREET_CATEGORIES,
    STREET_KINDS,
    parse_places,
)
from tests.globe_vm import JS_DIR, NODE, run_scenarios, value

ROOT = Path(__file__).resolve().parent.parent
PAGE = ROOT / "src" / "sda" / "templates" / "worldview.html"
MODULE = JS_DIR / "places.js"

pytestmark = pytest.mark.skipif(NODE is None, reason="node is not installed")

PRELUDE = r"""
Cesium.HeightReference = { NONE: 0, CLAMP_TO_GROUND: 1, RELATIVE_TO_GROUND: 2 };
Cesium.DistanceDisplayCondition = function (a, b) { this.near = a; this.far = b; };
var INTEL = [];
var v = makeViewer();
var mount = new El('div');
document.body.appendChild(mount);
var ctx = { viewer: v, mount: mount, api: '', isStatic: false,
  addIntelItem: function (t) { INTEL.push(t); },
  getVisibleLayers: function () { return []; } };
var KANO = { category: 'food', name: 'Restaurants and cafes', count: 3, truncated: false,
  hours_zone: 'UTC+01:00', attribution: 'Places: OpenStreetMap contributors (ODbL), via Overpass',
  places: [
    { id: 'node/2882629539', name: "Mr. Bigg's", category: 'food', kind: 'fast_food',
      lon: 8.5394529, lat: 12.0075651, hours: 'Mo-Sa 08:00-22:00; Su 09:00-22:00', phone: '',
      website: '', cuisine: '', wheelchair: '', address: '', wikidata: '', open_now: true },
    { id: 'node/5779265353', name: 'Halal Meat Restaurant', category: 'food', kind: 'restaurant',
      lon: 8.5354044, lat: 12.0002659, hours: '', phone: '+234 803 000 0000',
      website: 'www.example.ng', cuisine: 'barbecue, african, lebanese', wheelchair: 'limited',
      address: '4 Bello Road, Kano', wikidata: 'Q42', open_now: null },
    { id: 'way/77', name: 'Gidan Makama Museum', category: 'food', kind: 'cafe',
      lon: 8.519, lat: 11.997, hours: 'Mo-Fr 08:00-09:00', phone: '', website: '',
      cuisine: '', wheelchair: '', address: '', wikidata: '', open_now: false }
  ] };
var WIKI = { entities: { Q42: { id: 'Q42',
  descriptions: { en: { language: 'en', value: 'restaurant in Kano, Nigeria' } },
  claims: { P18: [ { mainsnak: { datavalue: { value: 'Kano Restaurant 2019.jpg' } } } ] } } } };
route('https://api.open-meteo.com/', { utc_offset_seconds: 3600, timezone: 'Africa/Lagos' });
route('/api/places', KANO);
route('https://www.wikidata.org/w/api.php', WIKI);
function placeReqs() {
  return REQUESTS.filter(function (u) { return u.indexOf('/api/places') === 0; });
}
function card() { return byClass(document.body, 'pl-card')[0] || null; }
function cardRowsText() {
  return byClass(card(), 'pl-card-row').map(function (r) {
    return [r.children[0].textContent, r.children[1].textContent]; });
}
function points() { var ds = v.dataSources.list[0]; return ds ? ds.entities.values : []; }
"""

SCENARIOS: dict[str, str] = {}


def scenario(name: str, body: str) -> None:
    assert name not in SCENARIOS
    SCENARIOS[name] = body


def street_answer(category: str) -> dict:
    """What GET /api/places answers for the Hamburg fixture, built by the server's parser."""
    data = json.loads((ROOT / "tests" / "data" / "overpass_street_hamburg.json")
                      .read_text(encoding="utf-8"))
    rows = [asdict(p) | {"open_now": None} for p in parse_places(data, category)]
    return {"category": category, "name": CATEGORY_NAMES[category], "places": rows,
            "count": len(rows), "truncated": False, "limit": 2000, "street": True,
            "hours_zone": "UTC+01:00",
            "attribution": "Places: OpenStreetMap contributors (ODbL), via Overpass"}


STREET_PRELUDE = "var STREET = " + json.dumps(
    {k: street_answer(k) for k in ("hydrants", "lamps", "signals")}) + ";\n" + r"""
var STREET_KIND_NAMES = """ + json.dumps(STREET_KINDS) + r""";
route('/api/places?category=hydrants', STREET.hydrants);
route('/api/places?category=lamps', STREET.lamps);
route('/api/places?category=signals', STREET.signals);
function streetPoints(key) {
  var ds = v.dataSources.list.filter(function (d) { return d.name === 'sda-street-' + key; })[0];
  return ds ? ds.entities.values : [];
}
"""


@pytest.fixture(scope="module")
def ran(tmp_path_factory) -> dict:
    return run_scenarios(tmp_path_factory.mktemp("places"), ["places.js"], SCENARIOS,
                         extra_prelude=PRELUDE + STREET_PRELUDE)


scenario("rows", r"""
  return SDAPlaces.cardRows({ hours: 'sunrise-sunset', phone: '+234 803 000 0000', website: '',
    cuisine: '', address: '', wheelchair: '' }, null);
""")


def test_card_rows(ran):
    assert value(ran, "rows") == [["Hours", "sunrise-sunset"], ["Phone", "+234 803 000 0000"]]


scenario("helpers", r"""
  var P = SDAPlaces;
  var place = { hours: 'Mo-Fr 08:00-18:00', website: 'https://example.org', cuisine: 'pizza',
    address: '1 High St', wheelchair: 'yes' };
  return {
    icons: P.CATEGORIES.map(function (c) { return [c.key, P.icon(c.key)]; }),
    unknown: P.icon('casinos'),
    open: P.cardRows(place, true), closed: P.cardRows(place, false)[0],
    empty: P.cardRows({}, true),
    visible: [P.visibleAt(19999, 'food'), P.visibleAt(20000, 'food'), P.visibleAt(NaN, 'food'),
      P.visibleAt(100, 'casinos')],
    box: P.boxAround(12.0076, 8.5395), fiji: P.boxAround(-17.78, 179.99),
    url: P.placesUrl('', 'food', P.boxAround(12.0076, 8.5395), 60),
    urlNoZone: P.placesUrl('', 'food', P.boxAround(12.0076, 8.5395), null),
    zone: P.zoneUrl(12.0076, 8.5395),
    wiki: P.wikidataUrl('Q42'),
    img: P.commonsImageUrl('Kano Restaurant 2019.jpg', 320),
    read: P.readWikidata(WIKI, 'Q42'),
    missing: P.readWikidata({ entities: { Q1: { missing: '' } } }, 'Q1'),
    kinds: ['fast_food', 'restaurant', 'guest_house', '', 'atm'].map(P.kindName),
    osm: [P.osmUrl('way/77'), P.osmUrl('nonsense')],
    links: ['www.example.ng', 'http://a.b/c', 'javascript:alert(1)', 'ftp://x', ''].map(P.safeLink)
  };
""")


def test_helpers(ran):
    r = value(ran, "helpers")
    icons = dict(r["icons"])
    assert icons["food"] == "EAT" and r["unknown"] == "POI"
    for label in icons.values():
        assert re.fullmatch(r"[A-Z]{2,5}", label), label  # short text, never an emoji
    assert r["open"] == [["Hours", "Open now (Mo-Fr 08:00-18:00)"],
                         ["Website", "https://example.org"], ["Cuisine", "pizza"],
                         ["Address", "1 High St"], ["Wheelchair", "Accessible"]]
    assert r["closed"] == ["Hours", "Closed now (Mo-Fr 08:00-18:00)"]
    assert r["empty"] == []
    assert r["visible"] == [True, False, False, False]
    box = r["box"]
    assert box["key"] == "12,8.55"
    assert box["north"] - box["south"] <= 0.1 and box["east"] - box["west"] <= 0.1
    assert box["south"] < 12.0076 < box["north"] and box["west"] < 8.5395 < box["east"]
    assert r["fiji"]["east"] < r["fiji"]["west"]  # crosses the antimeridian: the server splits it
    assert r["url"] == ("/api/places?category=food&south=11.955&west=8.505&north=12.045"
                        "&east=8.595&utc_offset_min=60")
    assert "utc_offset_min" not in r["urlNoZone"]
    assert r["zone"].startswith("https://api.open-meteo.com/v1/forecast?latitude=12.01")
    assert "timezone=auto" in r["zone"]
    assert r["wiki"].startswith("https://www.wikidata.org/w/api.php?action=wbgetentities&ids=Q42")
    assert "origin=*" in r["wiki"]
    assert r["img"] == ("https://commons.wikimedia.org/wiki/Special:FilePath/"
                        "Kano_Restaurant_2019.jpg?width=320")
    assert r["read"] == {"description": "restaurant in Kano, Nigeria",
                         "image": "Kano Restaurant 2019.jpg"}
    assert r["missing"] is None
    assert r["kinds"] == ["Fast food", "Restaurant", "Guest house", "Place", "ATM"]
    assert r["osm"] == ["https://www.openstreetmap.org/way/77", ""]
    assert r["links"] == ["https://www.example.ng", "http://a.b/c", "", "", ""]


scenario("categories", r"""
  return SDAPlaces.CATEGORIES.map(function (c) {
    return { key: c.key, row: c.row, belowM: c.belowM, color: c.color, label: c.label }; });
""")


def test_categories_match_the_server(ran):
    cats = value(ran, "categories")
    assert [c["key"] for c in cats] == list(CATEGORIES)
    for c in cats:
        if c["key"] in STREET_CATEGORIES:
            assert c["row"] == "Street infrastructure" and c["belowM"] == 5000
        else:
            assert c["row"] == "Explore nearby" and c["belowM"] == 20000
    assert all(re.fullmatch(r"#[0-9a-f]{6}", c["color"]) and c["label"] for c in cats)
    assert len({c["color"] for c in cats}) == len(cats)
    assert {c["key"]: c["label"] for c in cats} == CATEGORY_NAMES | {
        "health": "Hospitals, clinics, pharmacies"}


scenario("explore", r"""
  SDAPlaces.init(ctx);
  var buttons = byClass(mount, 'pl-cat');
  var before = SDAPlaces.state();
  // High above the town: nothing is fetched and the panel says to zoom in.
  setCamera(v, 8.53, 12.0, 60000);
  buttons[0].fire('click');
  await settle();
  var high = { state: SDAPlaces.state(), reqs: placeReqs().length };
  setCamera(v, 8.5395, 12.0076, 3000);
  v.camera.moveEnd.raiseEvent();
  await settle();
  var low = SDAPlaces.state();
  var pts = points();
  var first = pts[0];
  var list = byClass(mount, 'pl-item').map(function (b) { return b.textContent; });
  // The same box again: no second request.
  v.camera.moveEnd.raiseEvent();
  await settle();
  return {
    buttons: buttons.map(function (b) { return b.textContent; }),
    title: byTag(mount, 'H3')[0].textContent,
    credit: byClass(mount, 'pl-credit')[0].textContent,
    before: before, high: high, low: low,
    active: buttons.filter(function (b) { return b.has('active'); }).map(function (b) {
      return b.getAttribute('data-category'); }),
    reqs: placeReqs(),
    meteo: REQUESTS.filter(function (u) { return u.indexOf('open-meteo') >= 0; }).length,
    count: pts.length, firstId: first.id, firstName: first.name, firstType: first.properties.type,
    firstRows: first.properties.detail_rows, clamp: first.point.heightReference,
    labelFar: first.label.distanceDisplayCondition.far, pick: typeof first.sdaPick,
    list: list
  };
""")


def test_explore_draws_places_below_20_km(ran):
    r = value(ran, "explore")
    assert r["title"] == "Explore nearby"
    assert len(r["buttons"]) == len(CATEGORIES) and r["buttons"][0] == "EATFood"
    for name in ("OpenStreetMap", "Wikidata", "Wikimedia Commons", "Open-Meteo"):
        assert name in r["credit"]
    assert r["before"]["category"] is None
    assert r["high"]["reqs"] == 0 and r["high"]["state"]["shown"] is False
    assert r["high"]["state"]["status"].startswith("Restaurants and cafes appear below 20 km")
    assert r["low"]["places"] == 3 and r["low"]["shown"] is True
    assert r["low"]["status"].startswith("3 restaurants and cafes near the view")
    assert r["active"] == ["food"]
    (req,) = r["reqs"]
    assert req.startswith("/api/places?category=food&") and req.endswith("&utc_offset_min=60")
    assert r["meteo"] == 1
    assert r["count"] == 3 and r["firstId"] == "place-node/2882629539"
    assert r["firstName"] == "Mr. Bigg's" and r["firstType"] == "Place: Fast food"
    assert r["firstRows"][0] == ["Hours", "Open now (Mo-Sa 08:00-22:00; Su 09:00-22:00)"]
    assert ["Source", "OpenStreetMap contributors (ODbL)"] in r["firstRows"]
    assert r["clamp"] == 1 and r["labelFar"] == 2000 and r["pick"] == "function"
    # Nearest first: Mr. Bigg's sits under the camera.
    assert r["list"][0].startswith("EATMr. Bigg'sFast food, ")
    assert r["list"][0].endswith("Open")
    assert any(x.endswith("Closed") for x in r["list"])


scenario("card", r"""
  SDAPlaces.init(ctx);
  setCamera(v, 8.5395, 12.0076, 3000);
  await SDAPlaces.choose('food');
  await settle();
  var pts = points();
  var halal = pts.filter(function (e) { return e.id === 'place-node/5779265353'; })[0];
  halal.sdaPick();
  await settle();
  var c = card();
  var imgs = byTag(c, 'IMG');
  var links = byTag(c, 'A').map(function (a) { return [a.textContent, a.getAttribute('href')]; });
  var out = {
    name: byClass(c, 'pl-card-name')[0].textContent,
    kind: byClass(c, 'pl-card-kind')[0].textContent,
    state: byClass(c, 'pl-card-state').length,
    rows: cardRowsText(),
    desc: byClass(c, 'pl-card-desc')[0].textContent,
    img: imgs.length ? imgs[0].getAttribute('src') : null,
    links: links,
    foot: byClass(c, 'pl-card-foot').map(function (f) { return f.textContent; }),
    state2: SDAPlaces.state().card,
    wikiReqs: REQUESTS.filter(function (u) { return u.indexOf('wikidata') >= 0; }).length
  };
  // An open place says so above its rows; the close button removes the card.
  pts.filter(function (e) { return e.id === 'place-node/2882629539'; })[0].sdaPick();
  await settle();
  out.openState = byClass(card(), 'pl-card-state')[0].textContent;
  out.openFoot = byClass(card(), 'pl-card-foot').map(function (f) { return f.textContent; });
  out.openWiki = REQUESTS.filter(function (u) { return u.indexOf('wikidata') >= 0; }).length;
  byClass(card(), 'pl-card-close')[0].fire('click');
  out.closed = card() === null && SDAPlaces.state().card === null;
  return out;
""")


def test_place_card(ran):
    r = value(ran, "card")
    assert r["name"] == "Halal Meat Restaurant"
    assert r["kind"] == "Restaurant, restaurants and cafes"
    assert r["state"] == 0  # no hours: no open or closed claim
    assert r["rows"] == [["Phone", "+234 803 000 0000"], ["Website", "www.example.ng"],
                         ["Cuisine", "barbecue, african, lebanese"],
                         ["Address", "4 Bello Road, Kano"], ["Wheelchair", "Partly accessible"]]
    assert r["desc"] == "Restaurant in Kano, Nigeria"
    assert r["img"] == ("https://commons.wikimedia.org/wiki/Special:FilePath/"
                        "Kano_Restaurant_2019.jpg?width=480")
    links = dict((t, h) for t, h in r["links"])
    assert links["www.example.ng"] == "https://www.example.ng"
    assert links["On OpenStreetMap"] == "https://www.openstreetmap.org/node/5779265353"
    assert links["Wikidata"] == "https://www.wikidata.org/wiki/Q42"
    assert links["Photo author and licence"] == (
        "https://commons.wikimedia.org/wiki/File:Kano_Restaurant_2019.jpg")
    assert any("Wikidata (CC0)" in f and "Wikimedia Commons" in f for f in r["foot"])
    assert any("OpenStreetMap contributors (ODbL)" in f for f in r["foot"])
    assert r["state2"] == "node/5779265353" and r["wikiReqs"] == 1
    assert r["openState"] == "Open now"
    assert any("Hours read in local time, UTC+01:00." in f for f in r["openFoot"])
    assert r["openWiki"] == 1  # no Wikidata id: no lookup
    assert r["closed"] is True


scenario("unparsed_hours_card", r"""
  SDAPlaces.init(ctx);
  SDAPlaces.openCard({ id: 'node/1', name: 'Dawn Market', category: 'food', kind: 'cafe',
    lon: 8.5, lat: 12.0, hours: 'sunrise-sunset', open_now: null });
  return { state: byClass(card(), 'pl-card-state').length, rows: cardRowsText(),
    foot: byClass(card(), 'pl-card-foot')[0].textContent };
""")


def test_unparsed_hours_card_makes_no_claim(ran):
    r = value(ran, "unparsed_hours_card")
    assert r["state"] == 0 and r["rows"] == [["Hours", "sunrise-sunset"]]
    assert "Open now is not shown: these hours are not in a form this card reads." in r["foot"]


scenario("no_zone", r"""
  route('https://api.open-meteo.com/', {}, 503);
  SDAPlaces.init(ctx);
  setCamera(v, 8.5395, 12.0076, 3000);
  await SDAPlaces.choose('food');
  await settle();
  SDAPlaces.openCard({ id: 'node/2', name: 'Kiosk', category: 'food', kind: 'cafe', lon: 8.5,
    lat: 12.0, hours: 'Mo-Fr 08:00-18:00', open_now: null });
  return { req: placeReqs()[0], foot: byClass(card(), 'pl-card-foot')[0].textContent };
""")


def test_no_time_zone_means_no_offset_and_a_sentence(ran):
    r = value(ran, "no_zone")
    assert "utc_offset_min" not in r["req"]
    assert "the local time zone did not load" in r["foot"]


scenario("failures", r"""
  SDAPlaces.init(ctx);
  setCamera(v, 8.5395, 12.0076, 3000);
  route('/api/places', { category: 'food', places: [], count: 0,
    error: 'The free Overpass server asked us to slow down (429); places will load again.' });
  await SDAPlaces.choose('food');
  await settle();
  var busy = SDAPlaces.state();
  route('/api/places', { detail: 'Zoom in to explore' }, 400);
  await SDAPlaces.choose('health');
  await settle();
  var refused = SDAPlaces.state();
  var realFetch = window.fetch;
  window.fetch = function (u) {
    return String(u).indexOf('/api/places') === 0 ? Promise.reject(new Error('offline'))
      : realFetch(u);
  };
  await SDAPlaces.choose('parks');
  await settle();
  var offline = SDAPlaces.state();
  window.fetch = realFetch;
  route('/api/places', { category: 'parks', places: [], count: 0 });
  await SDAPlaces.choose('lodging');
  await settle();
  var none = SDAPlaces.state();
  await SDAPlaces.choose(null);
  return { busy: busy, refused: refused, offline: offline, none: none, off: SDAPlaces.state(),
    intel: INTEL };
""")


def test_failures_are_sentences(ran):
    r = value(ran, "failures")
    assert "429" in r["busy"]["status"] and r["busy"]["places"] == 0
    assert r["refused"]["status"] == "Zoom in to explore"
    assert r["offline"]["status"] == "Places did not load (no answer from this server)."
    assert r["none"]["status"] == "No hotels mapped in OpenStreetMap near the view."
    assert r["off"]["category"] is None and r["off"]["shown"] is False
    assert any("429" in t for t in r["intel"])


scenario("static", r"""
  ctx.isStatic = true;
  SDAPlaces.init(ctx);
  setCamera(v, 8.5395, 12.0076, 3000);
  await SDAPlaces.choose('food');
  return { status: SDAPlaces.state().status, reqs: placeReqs().length };
""")


def test_static_demo_says_it_needs_the_server(ran):
    r = value(ran, "static")
    assert r == {"status": "Explore nearby needs the live server.", "reqs": 0}


# ---------------------------------------------------------------- street infrastructure (G10)

scenario("street_helpers", r"""
  var P = SDAPlaces;
  return {
    hydrant: P.tagRows({ emergency: 'fire_hydrant', 'fire_hydrant:type': 'pillar', ref: '4572',
      'fire_hydrant:diameter': '150', colour: 'red;white', note: 'by the kerb' }),
    charger: P.tagRows({ amenity: 'charging_station', capacity: '4', 'socket:type2': '2',
      'socket:type2_combo': '2', 'socket:type2:output': '22 kW', 'socket:chademo': 'yes',
      fee: 'yes', operator: 'Ionity' }),
    both: P.tagRows({ ref: 'A', 'fire_hydrant:ref': 'B' }),
    none: P.tagRows(null),
    all: P.osmTagRows({ ref: '1', emergency: 'fire_hydrant' }),
    sources: [P.sourceName('osm'), P.sourceName('mapillary'), P.sourceName(undefined)],
    kinds: Object.keys(STREET_KIND_NAMES).map(function (k) { return [k, P.kindName(k)]; }),
    box: P.boxAround(53.551, 9.993, 0.015, 0.02),
    visible: [P.visibleAt(4999, 'hydrants'), P.visibleAt(5000, 'hydrants'),
      P.visibleAt(19000, 'food')]
  };
""")


def test_street_helpers(ran):
    r = value(ran, "street_helpers")
    assert r["hydrant"] == [["Reference", "4572"], ["Hydrant type", "pillar"],
                            ["Diameter (mm)", "150"], ["Colour", "red, white"]]
    assert r["charger"] == [["Charging points", "4"], ["Fee", "yes"], ["Operator", "Ionity"],
                            ["Sockets", "chademo (yes), type2 x2, type2 combo x2"]]
    assert r["both"] == [["Reference", "A"]]
    assert r["none"] == []
    assert r["all"] == [["emergency", "fire_hydrant"], ["ref", "1"]]
    assert r["sources"] == ["OSM tag", "Mapillary detection", "OSM tag"]
    # One kind vocabulary: the globe names every server kind the same way.
    assert dict(r["kinds"]) == STREET_KINDS
    box = r["box"]
    assert box["key"] == "53.56,10"
    assert box["north"] - box["south"] <= 0.04 and box["east"] - box["west"] <= 0.04
    assert box["south"] < 53.551 < box["north"] and box["west"] < 9.993 < box["east"]
    assert r["visible"] == [True, False, True]


scenario("street", r"""
  SDAPlaces.init(ctx);
  var buttons = {};
  byClass(mount, 'pl-cat').forEach(function (b) { buttons[b.getAttribute('data-category')] = b; });
  var rows = byClass(mount, 'pl-row-title').map(function (t) { return t.textContent; });
  // Too high: nothing asked for, and a sentence.
  setCamera(v, 9.993, 53.551, 9000);
  buttons.hydrants.fire('click');
  await settle();
  var high = { state: SDAPlaces.state(), reqs: placeReqs().length };
  setCamera(v, 9.993, 53.551, 1500);
  v.camera.moveEnd.raiseEvent();
  await settle();
  buttons.lamps.fire('click');
  buttons.signals.fire('click');
  await settle();
  // Explore nearby keeps working beside the street layers.
  await SDAPlaces.choose('food');
  await settle();
  var low = SDAPlaces.state();
  var hyd = streetPoints('hydrants');
  var first = hyd[0];
  var active = Object.keys(buttons).filter(function (k) { return buttons[k].has('active'); });
  var reqs = placeReqs();
  first.sdaPick();
  await settle();
  var c = card();
  var out = {
    rows: rows, high: high, low: low, active: active, reqs: reqs,
    counts: [hyd.length, streetPoints('lamps').length, streetPoints('signals').length],
    firstId: first.id, firstName: first.name, firstType: first.properties.type,
    firstRows: first.properties.detail_rows, size: first.point.pixelSize, label: !!first.label,
    clamp: first.point.heightReference,
    streetStatus: byClass(mount, 'pl-status')[0].textContent,
    cardName: byClass(c, 'pl-card-name')[0].textContent,
    cardKind: byClass(c, 'pl-card-kind')[0].textContent,
    cardRows: cardRowsText(),
    tagRows: byClass(c, 'pl-card-tag').length,
    sub: byClass(c, 'pl-card-sub')[0].textContent,
    links: byTag(c, 'A').map(function (a) { return [a.textContent, a.getAttribute('href')]; }),
    foot: byClass(c, 'pl-card-foot').map(function (f) { return f.textContent; }),
    intel: INTEL.slice()
  };
  // Off again: its points go, the others stay.
  buttons.lamps.fire('click');
  await settle();
  out.afterOff = SDAPlaces.state().street;
  out.lampSource = streetPoints('lamps').length;
  await SDAPlaces.setEnabled(false);
  out.allOff = SDAPlaces.state();
  out.sources = v.dataSources.list.map(function (d) { return d.name; });
  return out;
""")


def test_street_layers_draw_together_and_answer_with_tags(ran):
    r = value(ran, "street")
    assert r["rows"] == ["Explore nearby", "Street infrastructure"]
    assert r["high"]["reqs"] == 0
    assert r["high"]["state"]["street"] == {"hydrants": {"points": 0, "shown": False}}
    assert r["high"]["state"]["streetStatus"] == (
        "Street infrastructure appears below 5 km. Zoom in on a street.")
    assert r["counts"] == [3, 3, 3]
    assert sorted(r["active"]) == ["food", "hydrants", "lamps", "signals"]
    assert r["low"]["category"] == "food" and r["low"]["places"] == 3
    assert r["low"]["street"] == {k: {"points": 3, "shown": True}
                                  for k in ("hydrants", "lamps", "signals")}
    street_reqs = [q for q in r["reqs"] if "category=food" not in q]
    assert len(street_reqs) == 3
    assert street_reqs[0].startswith("/api/places?category=hydrants&south=53.545&west=9.985&"
                                     "north=53.575&east=10.015")
    assert r["streetStatus"] == ("3 fire hydrants. 3 street lights. 3 traffic lights. "
                                 "Click a point for its OSM tags.")
    assert r["firstId"] == "street-node/2331058341" and r["firstName"] == "Fire hydrant 4572"
    assert r["firstType"] == "Street: Fire hydrant"
    assert ["Hydrant type", "underground"] in r["firstRows"]
    assert ["Source", "OSM tag (OpenStreetMap contributors, ODbL)"] in r["firstRows"]
    assert ["OSM ID", "node/2331058341"] in r["firstRows"]
    assert r["size"] == 7 and r["label"] is False and r["clamp"] == 1
    assert r["cardName"] == "Fire hydrant 4572"
    assert r["cardKind"] == "Fire hydrant. Source: OSM tag"
    rows = r["cardRows"]
    assert rows[:4] == [["Reference", "4572"], ["Hydrant type", "underground"],
                        ["Position", "sidewalk"], ["Diameter (mm)", "150"]]
    assert ["fire_hydrant:diameter", "150"] in rows and ["emergency", "fire_hydrant"] in rows
    assert r["tagRows"] == 5 and r["sub"] == "OSM tags (5)"
    assert ["On OpenStreetMap", "https://www.openstreetmap.org/node/2331058341"] in r["links"]
    assert any("OpenStreetMap contributors (ODbL)" in f for f in r["foot"])
    assert "Street: Fire hydrant 4572" in r["intel"]
    assert set(r["afterOff"]) == {"hydrants", "signals"} and r["lampSource"] == 0
    assert r["allOff"]["street"] == {} and r["allOff"]["category"] is None
    assert r["allOff"]["streetStatus"] == "Turn on any number of these, then zoom in on a street."
    assert r["sources"] == ["sda-places"]


scenario("street_failures", r"""
  SDAPlaces.init(ctx);
  setCamera(v, 9.993, 53.551, 1500);
  route('/api/places?category=drains', { category: 'drains', places: [], count: 0,
    error: 'The free Overpass server asked us to slow down (429); places will load again.' });
  route('/api/places?category=covers', { category: 'covers', places: [], count: 0 });
  route('/api/places?category=defibrillators', { detail: 'Zoom in to see street infrastructure' },
    400);
  await SDAPlaces.toggle('drains', true);
  await settle();
  var busy = SDAPlaces.state().streetStatus;
  await SDAPlaces.toggle('covers');
  await settle();
  var none = SDAPlaces.state().streetStatus;
  await SDAPlaces.toggle('drains', false);
  await SDAPlaces.toggle('covers', false);
  await SDAPlaces.toggle('defibrillators');
  await settle();
  var refused = SDAPlaces.state().streetStatus;
  await SDAPlaces.toggle('defibrillators', false);
  ctx.isStatic = true;
  SDAPlaces.init(ctx);
  await SDAPlaces.toggle('hydrants');
  return { busy: busy, none: none, refused: refused, stat: SDAPlaces.state().streetStatus,
    unknown: SDAPlaces.toggle('casinos') instanceof Promise };
""")


def test_street_failures_are_sentences(ran):
    r = value(ran, "street_failures")
    assert "429" in r["busy"] and "Click a point" not in r["busy"]
    assert r["none"].endswith("No maintenance covers mapped in OpenStreetMap near the view.")
    assert r["refused"] == "Zoom in to see street infrastructure"
    assert r["stat"] == "Street infrastructure needs the live server."
    assert r["unknown"] is True


# ---------------------------------------------------------------- Mapillary detections (G10b)


def mapillary_answer(category: str, token: bool) -> dict:
    """GET /api/places for Hamburg with Mapillary merged as the server does it."""
    from sda import mapillary_features as mf
    answer = street_answer(category)
    features = json.loads((ROOT / "tests" / "data" / "mapillary_map_features_hamburg.json")
                          .read_text(encoding="utf-8"))
    dets = mf.parse_map_features(features, category) if token else []
    rows, merged = mf.merge(answer["places"], dets)
    answer.update(places=rows, count=len(rows),
                  mapillary={"used": token, "detections": len(dets), "merged": merged,
                             "shown": len(dets) - merged, "truncated": False})
    if not token:
        answer["mapillary_note"] = mf.TOKEN_NOTE
    return answer


MAPILLARY_PRELUDE = "var MLY = " + json.dumps({
    "hydrants": mapillary_answer("hydrants", True),
    "lamps": mapillary_answer("lamps", False),
    "signals": mapillary_answer("signals", False),
}) + ";\n"


scenario("mapillary", MAPILLARY_PRELUDE + r"""
  SDAPlaces.init(ctx);
  setCamera(v, 9.993, 53.551, 1500);
  route('/api/places?category=hydrants', MLY.hydrants);
  await SDAPlaces.toggle('hydrants', true);
  await settle();
  var withToken = SDAPlaces.state().streetStatus;
  var pts = streetPoints('hydrants');
  var byId = {};
  pts.forEach(function (e) { byId[e.id] = e; });
  var osm = byId['street-node/2331058341'];
  var det = byId['street-mapillary/511870373499117'];
  osm.sdaPick();
  await settle();
  var oc = card();
  var osmCard = { kind: byClass(oc, 'pl-card-kind')[0].textContent, rows: cardRowsText(),
    foot: byClass(oc, 'pl-card-foot')[0].textContent };
  det.sdaPick();
  await settle();
  var dc = card();
  var detCard = { name: byClass(dc, 'pl-card-name')[0].textContent,
    kind: byClass(dc, 'pl-card-kind')[0].textContent, rows: cardRowsText(),
    sub: byClass(dc, 'pl-card-sub').length,
    links: byTag(dc, 'A').map(function (a) { return [a.textContent, a.getAttribute('href')]; }),
    foot: byClass(dc, 'pl-card-foot')[0].textContent };
  await SDAPlaces.toggle('hydrants', false);
  // No token: two layers, one sentence.
  route('/api/places?category=lamps', MLY.lamps);
  route('/api/places?category=signals', MLY.signals);
  await SDAPlaces.toggle('lamps', true);
  await SDAPlaces.toggle('signals', true);
  await settle();
  return { withToken: withToken, ids: pts.map(function (e) { return e.id; }),
    rings: [osm.point.outlineColor === Cesium.Color.BLACK,
      det.point.outlineColor === Cesium.Color.WHITE, det.point.outlineWidth],
    osmRows: osm.properties.detail_rows, detRows: det.properties.detail_rows,
    detType: det.properties.type, osmCard: osmCard, detCard: detCard,
    noToken: SDAPlaces.state().streetStatus,
    seen: SDAPlaces.seenRows({ source: 'mapillary', first_seen: 'bad', last_seen: null }),
    credit: SDAPlaces.CREDIT };
""")


def test_mapillary_detections_on_the_globe(ran):
    r = value(ran, "mapillary")
    # Five points: three OSM hydrants (one also seen by Mapillary) and two detections only.
    assert r["ids"] == ["street-node/2331058341", "street-node/2331058345",
                        "street-node/2331061791", "street-mapillary/511870373499117",
                        "street-mapillary/853220146276630"]
    assert r["withToken"] == ("5 fire hydrants (2 from Mapillary detections, 1 also seen by "
                              "Mapillary). Click a point for its OSM tags.")
    assert r["rings"] == [True, True, 2]
    assert ["Also seen by Mapillary",
            "first seen 2017-06-20, last seen 2023-08-14, 2 detections"] in r["osmRows"]
    assert ["Source", "OSM tag (OpenStreetMap contributors, ODbL)"] in r["osmRows"]
    assert r["osmCard"]["kind"] == "Fire hydrant. Source: OSM tag, also seen by Mapillary"
    assert ["Also seen by Mapillary",
            "first seen 2017-06-20, last seen 2023-08-14, 2 detections"] in r["osmCard"]["rows"]
    assert "Mapillary contributors (CC BY-SA 4.0)" in r["osmCard"]["foot"]
    assert r["detType"] == "Street: Fire hydrant"
    assert r["detRows"] == [["First seen", "2022-04-11"], ["Last seen", "2024-09-30"],
                            ["Detected as", "object--fire-hydrant"],
                            ["Source",
                             "Mapillary detection (Mapillary contributors, CC BY-SA 4.0)"],
                            ["Mapillary ID", "511870373499117"]]
    d = r["detCard"]
    assert d["name"] == "Fire hydrant" and d["kind"] == "Fire hydrant. Source: Mapillary detection"
    assert d["rows"] == [["First seen", "2022-04-11"], ["Last seen", "2024-09-30"],
                         ["Detected as", "object--fire-hydrant"]]
    assert d["sub"] == 0  # no OSM tags section for a detection
    assert d["links"] == [["On Mapillary",
                           "https://www.mapillary.com/app/?lat=53.552&lng=9.992&z=20"]]
    assert d["foot"].startswith("Data: Mapillary contributors (CC BY-SA 4.0), detected by "
                                "computer vision")
    assert r["noToken"] == (
        "3 street lights. 3 traffic lights. Click a point for its OSM tags. Mapillary "
        "detections need a free MAPILLARY_TOKEN (mapillary.com/dashboard/developers, no card); "
        "showing OpenStreetMap points only.")
    assert r["seen"] == []
    assert "Mapillary contributors (CC BY-SA 4.0)" in r["credit"]


def test_page_registers_the_module():
    page = PAGE.read_text(encoding="utf-8")
    assert "{ global: 'SDAPlaces', mount: 'ext-places' }" in page
    assert '<div id="ext-places"></div>' in page
    assert '<script src="static/js/places.js"></script>' in page


def test_module_is_plain_es5_without_emojis():
    src = MODULE.read_text(encoding="utf-8")
    assert not re.search(r"(^|[^.\w])(let|const|class)\s", src)
    assert "=>" not in src and "`" not in src
    assert "innerHTML" not in src
    assert all(ord(ch) < 128 for ch in src)
