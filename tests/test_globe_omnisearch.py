# ruff: noqa: E501  (embedded JavaScript)
"""Tests for the universal search box (static/js/omnisearch.js), run under Node.

The real satsearch.js (rank) and maptools.js (parseCoordinate) are loaded, so
the module is tested against the code it reuses, not against stand-ins.
"""

from __future__ import annotations

import pytest

from tests import globe_ux_harness as h

pytestmark = pytest.mark.skipif(h.NODE is None, reason="node is not installed")

EXTRA = r"""
// The page's "/" box as worldview.html builds it, with the page's own listener.
function pageBox() {
  var box = new El('div'); box.id = 'search-box'; box.className = 'visible';
  var inp = new El('input'); inp.id = 'search-input';
  inp.setAttribute('placeholder', 'Search location... (ESC to close)');
  var calls = [];
  inp.addEventListener('input', function () { calls.push('page input'); });
  var res = new El('div'); res.id = 'search-results';
  box.appendChild(inp); box.appendChild(res); document.body.appendChild(box);
  return { box: box, old: inp, res: res, calls: calls };
}
var SATS = [
  { noradId: 25544, name: 'ISS (ZARYA)', lastLat: 10, lastLon: 20, lastAlt: 420, regime: 'LEO' },
  { noradId: 48274, name: 'CSS (TIANHE)', lastLat: -5, lastLon: 100, lastAlt: 390, regime: 'LEO' },
  { noradId: 20580, name: 'HST', lastLat: 1, lastLon: 2, lastAlt: 530, regime: 'LEO' }
];
function engine() {
  var by = {}; SATS.forEach(function (s) { by[s.noradId] = s; });
  return { sats: SATS, byNoradId: by, selectedId: null };
}
function row(kind, id, name, tier, extra) {
  return { kind: kind, id: String(id), name: name, detail: '', tier: tier, lat: 39.74,
    lon: -104.99,
    alt_m: null, extra: extra || {} };
}
// Server answers: places only when asked for them.
function serve(extraRows) {
  route('/api/search', function (url) {
    var rows = [row('camera', 42, 'Issaquah Hwy 900', 1, { rid: 42 }),
                row('satellite', 25544, 'ISS (ZARYA)', 1, { norad_id: 25544 }),
                row('camera', 7, 'Denver Union Station', 1, { rid: 7 })].concat(extraRows || []);
    if (String(url).indexOf('places=1') >= 0) rows.push(row('place', 'place-0', 'Denver', 0));
    var q = decodeURIComponent(String(url).split('q=')[1].split('&')[0]).toLowerCase();
    rows = rows.filter(function (r) { return r.name.toLowerCase().indexOf(q) >= 0; });
    return { query: q, results: rows, count: rows.length, sources: {} };
  });
}
function names(list) {
  return list.children.map(function (c) {
    var t = byClass(c, 'sr-type')[0];
    return byClass(c, 'sr-name')[0].textContent + (t ? ' [' + t.textContent + ']' : '');
  });
}
async function type(input, text) { input.value = text; input.fire('input'); await wait(230);
  await settle(); }
async function press(input, k) { var ev = input.fire('keydown', { key: k }); await settle();
  return ev; }
function boxInput() { return document.getElementById('search-input'); }
"""

SCENARIOS: dict[str, str] = {}


def scenario(name: str, body: str) -> None:
    assert name not in SCENARIOS
    SCENARIOS[name] = body


@pytest.fixture(scope="module")
def ran(tmp_path_factory) -> h.Ran:
    return h.run(tmp_path_factory.mktemp("omnisearch"),
                 ["satsearch.js", "maptools.js", "omnisearch.js"], SCENARIOS, extra_prelude=EXTRA)


scenario("helpers", r"""
  var O = window.SDAOmniSearch;
  var ac = { icao24: 'a1b2c3', callsign: 'UAL123', registration: 'N12345' };
  var many = [];
  for (var i = 0; i < 10; i++) many.push({ kind: 'place', id: 'p' + i, tier: 0 });
  many.push({ kind: 'satellite', id: 's', tier: 3 });
  return {
    fold: [O.fold('Zuerich-Flughafen'), O.fold('Z\u00fcrich  Hbf.'), O.fold(null)],
    tiers: [['iss zarya', 'iss zarya'], ['iss zarya', 'iss'], ['iss zarya', 'zar'],
            ['iss zarya', 'ary'], ['iss', 'hst']].map(function (p) { return O.nameTier(p[0],
              p[1]); }),
    shapes: ['25544', 'A0001', 'UAL123', 'N12345', 'a1b2c3', 'Denver'].map(function (q) {
      var s = O.queryShape(q);
      return Object.keys(s).filter(function (k) { return s[k]; }); }),
    orders: ['25544', 'UAL123', 'Denver'].map(function (q) { return O.kindOrder(q)[1]; }),
    meant: ['ISS', 'Hubble', 'Mount Rainier', 'Rainier'].map(function (q) { return O.kindOrder(q)[1]; }),
    aircraft: ['A1B2C3', 'ual123', 'ual1', 'L12', 'n12345', 'n1', 'zz'].map(function (q) {
      return O.aircraftTier(ac, q); }),
    merged: O.mergeResults(many, 'denver', 4).map(function (r) { return r.kind; }),
    url: O.searchUrl('', 'a b&c', { full: true }), typingUrl: O.searchUrl('/x', 'iss', {}),
    standoff: [O.standoffKm(420), O.standoffKm(35786), O.standoffKm(20200)]
  };
""")


def test_helpers_mirror_the_server(ran):
    r = ran["helpers"]
    assert r["fold"] == ["zuerich flughafen", "zurich hbf", ""]
    assert r["tiers"] == [0, 1, 2, 3, -1]
    assert r["shapes"] == [["digits"], ["alpha5"], ["callsign"], ["registration"], ["hex"], []]
    assert r["orders"] == ["satellite", "aircraft", "place"]
    assert r["meant"] == ["satellite", "satellite", "peak", "place"]
    assert r["aircraft"] == [0, 0, 1, 3, 0, 1, -1]
    # Ten exact places cannot push the one satellite out: each kind keeps a share.
    assert r["merged"] == ["place", "place", "place", "satellite"]
    assert r["url"] == "/api/search?q=a%20b%26c&limit=12&places=1&live=1"
    assert r["typingUrl"] == "/x/api/search?q=iss&limit=12&places=0&live=0"
    assert r["standoff"] == [1200, 21471.6, 12120]


scenario("adopts_page_box", r"""
  var p = pageBox();
  var k = makeCtx({ satEngine: engine() });
  var ok = window.SDAOmniSearch.init(k.ctx);
  var fresh = boxInput();
  var swapped = fresh !== p.old && fresh.parentNode === p.box;
  fresh.value = 'iss'; fresh.fire('input');
  await wait(230); await settle();
  var during = { pageCalls: p.calls.slice(), placeholder: fresh.getAttribute('placeholder'),
    panel: byClass(k.ctx.mount, 'os-input').length };
  window.SDAOmniSearch.destroy();
  return { ok: ok, swapped: swapped, during: during, restored: boxInput() === p.old,
    panelGone: byClass(document.body, 'os-input').length,
    statusGone: byClass(p.box, 'os-box-status').length };
""")


def test_adopts_the_page_box_and_gives_it_back(ran):
    r = ran["adopts_page_box"]
    assert r["ok"] is True and r["swapped"] is True
    assert r["during"]["pageCalls"] == []  # the page's per-keystroke geocoder is gone
    assert r["during"]["placeholder"].startswith("Search Vantage")
    assert r["during"]["panel"] == 1
    assert r["restored"] is True and r["panelGone"] == 0 and r["statusGone"] == 0


scenario("typing", r"""
  var p = pageBox();
  serve();
  var k = makeCtx({ satEngine: engine() });
  window.SDAOmniSearch.init(k.ctx);
  await type(boxInput(), 'iss');
  return { requests: requested('/api/search'), rows: names(p.res),
    active: byClass(p.res, 'os-active').length,
    status: byClass(p.box, 'os-box-status')[0].textContent,
    oneChar: (await (async function () { REQUESTS.length = 0; await type(boxInput(), 'i');
      return { requests: REQUESTS.length, rows: p.res.children.length }; })()) };
""")


def test_typing_asks_without_places_and_prefers_live_satellites(ran):
    r = ran["typing"]
    assert r["requests"] == ["/api/search?q=iss&limit=12&places=0&live=0"]
    # "iss" is what people call ISS (ZARYA): exact, ahead of a camera whose name starts
    # with it. The server's ISS is dropped: the globe's own record has the live position.
    assert r["rows"] == ["ISS (ZARYA) [SAT]", "Issaquah Hwy 900 [CAMERA]",
      'Search places for "iss"']
    assert r["active"] == 1
    assert r["status"] == "2 results"
    assert r["oneChar"] == {"requests": 0, "rows": 0}


scenario("enter_widens_then_flies", r"""
  var p = pageBox();
  serve();
  var k = makeCtx({ satEngine: engine() });
  window.SDAOmniSearch.init(k.ctx);
  var input = boxInput();
  await type(input, 'denver');
  var typed = names(p.res);
  var ev = await press(input, 'Enter');
  var widened = names(p.res);
  var d = k.ctx.viewer.camera.flown;
  return { typed: typed, widened: widened, prevented: !!ev.defaultPrevented,
    stopped: !!ev.stopped, requests: requested('/api/search'),
    flown: [d.sphere.center.lon, d.sphere.center.lat, d.offset.range,
      Math.round(d.offset.pitch * 180 / Math.PI), d.duration > 3 && d.duration <= 5],
    visible: p.box.has('visible'), feed: k.feed };
""")


def test_one_enter_widens_to_places_and_flies(ran):
    r = ran["enter_widens_then_flies"]
    assert r["typed"] == ["Denver Union Station [CAMERA]", 'Search places for "denver"']
    assert r["widened"] == ["Denver [PLACE]", "Denver Union Station [CAMERA]"]
    assert r["prevented"] is True and r["stopped"] is True
    assert r["requests"] == ["/api/search?q=denver&limit=12&places=0&live=0",
                             "/api/search?q=denver&limit=12&places=1&live=1"]
    assert r["flown"] == [-104.99, 39.74, 12000, -40, True]
    assert r["visible"] is False
    assert r["feed"] == ["Search: flying to Denver"]


scenario("suggestions", r"""
  var p = pageBox();
  serve();
  route('/api/suggest', function (url) {
    var q = decodeURIComponent(url.split('q=')[1].split('&')[0]);
    return { status: q === 'issaq' ? 'ok' : 'busy', results: q === 'issaq' ? [
      row('place', 'photon-1', 'Issaquah', 1,
        { type: 'town', bbox: [-122.1, 47.5, -122.0, 47.6] })] : [] };
  });
  var k = makeCtx({ satEngine: engine() });
  window.SDAOmniSearch.init(k.ctx);
  var input = boxInput();
  await type(input, 'iss');
  await type(input, 'issaq');
  var early = requested('/api/suggest').slice();
  await wait(270); await settle();
  var rows = names(p.res);
  await press(input, 'Enter');
  var f = k.ctx.viewer.camera.flown;
  REQUESTS.length = 0;
  await type(input, '25544'); await wait(270); await settle();
  var digits = requested('/api/suggest').length;
  await type(input, 'issaq');
  await press(input, 'ArrowDown');
  var before = byClass(p.res, 'os-active')[0].children[0].textContent;
  await wait(270); await settle();
  var after = byClass(p.res, 'os-active')[0].children[0].textContent;
  await type(input, 'hst zz'); await wait(270); await settle();
  return { early: early, rows: rows, range: f.offset.range, lon: f.sphere.center.lon,
    digits: digits, before: before, after: after, cached: requested('/api/suggest').length,
    gone: await window.SDAOmniSearch.search('hst').then(function (r) { return r.server; }) };
""")


def test_places_join_the_list_after_a_pause_in_typing(ran):
    r = ran["suggestions"]
    assert r["early"] == []  # nothing is asked between keystrokes
    assert r["rows"] == ["Issaquah [PLACE]", "Issaquah Hwy 900 [CAMERA]",
                         'Search places for "issaq"']
    assert r["range"] == pytest.approx(10733, abs=1) and r["lon"] == -104.99
    assert r["digits"] == 0  # a catalog number is never a place
    assert r["before"] == r["after"]  # rows arriving late leave the cursor row alone
    assert r["cached"] == 1  # 'issaq' answered from memory, the new word asked once
    assert r["gone"] is True


scenario("place_views", r"""
  var O = window.SDAOmniSearch;
  function view(type, box, kind) {
    var v = O.placeView({ kind: kind || 'place', extra: { type: type, bbox: box } });
    return [Math.round(v.range), v.pitch];
  }
  return { valley: view('valley', [-119.676, 37.7171, -119.547, 37.7457]),
    village: view('village', [7.70, 46.00, 7.72, 46.02]), noBox: view('village', null),
    city: view('city', [-105.11, 39.61, -104.6, 39.91]),
    country: view('country', [5.96, 45.8, 10.5, 47.8]),
    state: view('state', [-124.4, 32.5, -114.1, 42.0]), house: view('house', null),
    unknown: view('thing', null), park: view('national_park', [-119.9, 37.5, -119.2, 38.2]),
    fiji: view('country', [176.9, -19.2, -178.5, -16.1]), bad: O.bboxKm([1, 2, 3]),
    peak: view(null, null, 'peak'), seconds: [0, 4000, 8000, 20000].map(O.flightSeconds) };
""")


def test_place_views_fit_the_place(ran):
    r = ran["place_views"]
    assert r["valley"] == [9000, -30]
    assert r["village"] == [2000, -30] or 2000 < r["village"][0] < 4000
    assert r["noBox"] == [5000, -30]
    assert r["city"] == [35000, -45]
    assert r["country"][1] == -90 and 300e3 < r["country"][0] < 400e3
    assert r["state"][1] == -90 and r["house"] == [700, -35]
    assert r["unknown"] == [12000, -40]
    assert r["park"][1] == -60 and 90e3 < r["park"][0] < 120e3
    assert r["fiji"][0] < 800e3  # across the antimeridian, not round the world
    assert r["bad"] is None and r["peak"] == [9000, -20]
    assert r["seconds"] == [3, 4, 5, 5]


scenario("exact_id_flies_at_once", r"""
  var p = pageBox();
  serve();
  var k = makeCtx({ satEngine: engine() });
  window.SDAOmniSearch.init(k.ctx);
  var input = boxInput();
  await type(input, '25544');
  var rows = names(p.res);
  await press(input, 'Enter');
  var d = k.ctx.viewer.camera.flown.destination;
  return { rows: rows, selected: k.ctx.selected, flown: [d.lon, d.lat, d.h],
    cancelled: k.ctx.viewer.camera.cancelled, feed: k.feed,
      requests: requested('/api/search').length };
""")


def test_exact_norad_id_selects_and_flies_on_enter(ran):
    r = ran["exact_id_flies_at_once"]
    assert r["rows"][0] == "ISS (ZARYA) [SAT]"
    assert r["selected"] == [25544]
    assert r["flown"] == [20, 10, 1620000]  # 420 km plus the 1,200 km standoff
    assert r["cancelled"] == 1
    assert r["feed"] == ["Search: ISS (ZARYA) (NORAD 25544), 420 km"]
    assert r["requests"] == 1  # no widening round trip for an exact hit


scenario("arrows_open_camera", r"""
  var p = pageBox();
  serve();
  var opened = [];
  window.SDACameras = { open: function (rid) { opened.push(rid); } };
  var k = makeCtx({ satEngine: engine() });
  window.SDAOmniSearch.init(k.ctx);
  var input = boxInput();
  await type(input, 'iss');
  await press(input, 'ArrowDown');
  await press(input, 'ArrowDown');
  await press(input, 'ArrowUp');
  var active = byClass(p.res, 'os-active').map(function (c) { return byClass(c,
    'sr-name')[0].textContent; });
  await press(input, 'Enter');
  var d = k.ctx.viewer.camera.flown.destination;
  return { active: active, opened: opened, flown: [d.lon, d.lat, d.h], feed: k.feed };
""")


def test_arrow_keys_choose_and_a_camera_opens(ran):
    r = ran["arrows_open_camera"]
    assert r["active"] == ["Issaquah Hwy 900"]
    assert r["opened"] == [42]
    assert r["flown"] == [-104.99, 39.74, 3000]
    assert r["feed"] == ["Search: camera Issaquah Hwy 900"]


scenario("peak_and_aircraft", r"""
  var summit = [];
  window.SDASummit = { open: function (p) { summit.push(p); } };
  var plane = { id: 'flight-a1b2c3', name: 'UAL123 ',
    properties: { type: { getValue: function () { return 'aircraft'; } }, icao24: 'a1b2c3',
      origin_country: 'United States' },
    position: { getValue: function () { return { lon: -104.7, lat: 39.9, h: 10000 }; } } };
  var other = { id: 'sat-1', name: 'UAL123 lookalike', properties: { type: 'satellite' },
    position: { getValue: function () { return { lon: 0, lat: 0, h: 0 }; } } };
  var k = makeCtx({ isStatic: true, entities: [plane, other] });
  window.SDAOmniSearch.init(k.ctx);
  var res = await window.SDAOmniSearch.search('ual12');
  window.SDAOmniSearch.pick(res.results[0]);
  var d1 = k.ctx.viewer.camera.flown.destination;
  window.SDAOmniSearch.pick({ kind: 'peak', id: '9', name: 'Mount Elbert', tier: 0, lat: 39.1178,
    lon: -106.4454, extra: { peak_id: 9, elev_m: 4401, prom_m: 2772 } });
  var d2 = k.ctx.viewer.camera.flown;
  return { rows: res.results.map(function (r) { return [r.kind, r.name, r.tier, r.detail]; }),
    selected: k.ctx.viewer.selectedEntity && k.ctx.viewer.selectedEntity.id,
    plane: [d1.lon, d1.lat, d1.h], peak: [d2.sphere.center.h,
      d2.offset.range, Math.round(d2.offset.pitch * 180 / Math.PI)],
    summit: summit, feed: k.feed, requests: REQUESTS.length };
""")


def test_aircraft_on_the_globe_and_peaks(ran):
    r = ran["peak_and_aircraft"]
    assert r["rows"] == [["aircraft", "UAL123", 1, "A1B2C3 | United States"]]
    assert r["selected"] == "flight-a1b2c3"
    assert r["plane"] == [-104.7, 39.9, 50000]
    assert r["peak"] == [4401, 9000, -20]
    assert r["summit"] == [{"id": 9, "name": "Mount Elbert", "lat": 39.1178, "lon": -106.4454,
                            "elev_m": 4401, "prom_m": 2772}]
    assert r["feed"] == ["Search: aircraft UAL123", "Search: peak Mount Elbert (4401 m)"]
    assert r["requests"] == 0  # static demo: no server


scenario("paris_is_not_a_mountain", r"""
  var p = pageBox(), cards = [], summit = [], shut = 0;
  window.SDASummit = { open: function (q) { summit.push(q); } };
  window.SDAWhatsHere = { open: function (a, o) { cards.push([a.lat, o.name, o.detail, o.peak || null]); }, close: function () { shut++; } };
  var peak = { kind: 'peak', id: '9', name: 'Paris, Mount', tier: 0, lat: -68.97, lon: -70.86, extra: { elev_m: 2800 } };
  var city = { kind: 'place', id: 'p', name: 'Paris', tier: 0, lat: 48.85, lon: 2.35, detail: 'France', extra: {} };
  var asked = [];
  window.fetch = function (u) { asked.push(u.indexOf('places=1') > 0);
    return Promise.resolve({ ok: true, status: 200, json: function () { return Promise.resolve({ results:
      u.indexOf('places=1') > 0 ? [city, peak] : u.indexOf('/api/search') >= 0 ? [peak] : [] }); } }); };
  var k = makeCtx({});
  window.SDAOmniSearch.init(k.ctx);
  await type(boxInput(), 'paris');
  await press(boxInput(), 'Enter');
  window.SDAOmniSearch.pick(peak);
  shut = 0;
  window.SDAOmniSearch.pick({ kind: 'satellite', id: '25544', name: 'ISS', extra: {} });
  return { shut: shut, cards: cards, asked: asked, summit: summit.length };
""")


def test_enter_waits_for_places_and_a_peak_opens_the_place_card(ran):
    r = ran["paris_is_not_a_mountain"]
    assert r["shut"] == 1  # a card about Paris does not stay up over the ISS
    assert r["asked"][-1] is True and r["summit"] == 0
    assert r["cards"][0] == [48.85, "Paris", "France", None]
    assert r["cards"][1][1:3] == ["Paris, Mount", "Summit, 2,800 m"]
    assert r["cards"][1][3]["id"] == "9"


scenario("static_coordinates_and_places", r"""
  var p = pageBox();
  var went = [];
  window.SDAMapTools.instance = function () { return {}; };
  window.SDAMapTools.goTo = function (q) { went.push(q); return Promise.resolve(null); };
  var k = makeCtx({ isStatic: true, satEngine: engine() });
  window.SDAOmniSearch.init(k.ctx);
  var coord = await window.SDAOmniSearch.search('39.7392, -104.9903');
  var mgrs = await window.SDAOmniSearch.search('13S EE 0129 0050');
  var input = boxInput();
  await type(input, 'Denver');
  var rows = names(p.res);
  await press(input, 'Enter');
  return { coord: coord.results.map(function (r) { return [r.kind, r.lat, r.lon]; }),
    mgrs: mgrs.results.length && mgrs.results[0].kind, rows: rows, went: went,
    visible: p.box.has('visible'), requests: REQUESTS.length };
""")


def test_static_demo_uses_map_tools_for_coordinates_and_places(ran):
    r = ran["static_coordinates_and_places"]
    assert r["coord"] == [["coordinate", 39.7392, -104.9903]]
    assert r["mgrs"] == "coordinate"
    assert r["rows"] == ['Search places for "Denver"']
    assert r["went"] == ["Denver"]
    assert r["visible"] is False
    assert r["requests"] == 0


scenario("server_missing_or_failing", r"""
  var k = makeCtx({ satEngine: engine() });
  window.SDAOmniSearch.init(k.ctx);
  var a = await window.SDAOmniSearch.search('hst');
  var b = await window.SDAOmniSearch.search('css');
  var gone = requested('/api/search').length;
  window.SDAOmniSearch.destroy();
  REQUESTS.length = 0;
  route('/api/search', {}, 500);
  var p = pageBox();
  var k2 = makeCtx({ satEngine: engine() });
  window.SDAOmniSearch.init(k2.ctx);
  await type(boxInput(), 'hst');
  return { a: a.results.map(function (r) { return r.name; }), aServer: a.server,
    b: b.results.map(function (r) { return r.name; }), gone: gone,
    failRows: names(p.res), failStatus: byClass(p.box, 'os-box-status')[0].textContent };
""")


def test_without_the_server_local_sources_still_answer(ran):
    r = ran["server_missing_or_failing"]
    assert r["a"] == ["HST"] and r["aServer"] is False
    assert r["b"] == ["CSS (TIANHE)"]
    assert r["gone"] == 1  # a 404 means the static build: never asked again
    assert r["failRows"][0] == "HST [SAT]"
    assert r["failStatus"] == "1 result; the search service did not answer"


scenario("escape_and_panel", r"""
  var p = pageBox();
  serve();
  var k = makeCtx({ satEngine: engine() });
  window.SDAOmniSearch.init(k.ctx);
  await type(boxInput(), 'iss');
  var esc = await press(boxInput(), 'Escape');
  var boxClosed = !p.box.has('visible');
  var panelInput = byClass(k.ctx.mount, 'os-input')[0];
  await type(panelInput, 'hst');
  var panelRows = names(byClass(k.ctx.mount, 'os-list')[0]);
  await press(panelInput, 'Escape');
  var afterFirstEsc = [panelInput.value, byClass(k.ctx.mount, 'os-list')[0].children.length];
  var focused = window.SDAOmniSearch.focus();
  return { escPrevented: !!esc.defaultPrevented, boxClosed: boxClosed, panelRows: panelRows,
    afterFirstEsc: afterFirstEsc, focused: focused, reopened: p.box.has('visible'),
    active: document.activeElement === boxInput(), bad: window.SDAOmniSearch.init({
      mount: new El('div') }) };
""")


def test_escape_closes_box_and_clears_panel(ran):
    r = ran["escape_and_panel"]
    assert r["escPrevented"] is True and r["boxClosed"] is True
    assert r["panelRows"] == ["HST [SAT]", 'Search places for "hst"']
    assert r["afterFirstEsc"] == ["", 0]
    assert r["focused"] is True and r["reopened"] is True and r["active"] is True
    assert r["bad"] is False


scenario("panel_collapse", r"""
  var k = makeCtx({});
  window.SDAOmniSearch.init(k.ctx);
  var panel = byClass(k.ctx.mount, 'panel')[0];
  var head = byTag(panel, 'H3')[0];
  // The page binds its own collapse toggle after init; the panel must still toggle once.
  head.addEventListener('click', function () { panel.classList.toggle('collapsed'); });
  head.fire('click');
  return panel.has('collapsed');
""")


def test_panel_head_toggles_once_alongside_the_page_binding(ran):
    assert ran["panel_collapse"] is True


scenario("data_layers", r"""
  var on = [];
  window.SDADataLayers = {
    ranked: function (q) {
      return String(q).toLowerCase().indexOf('water') >= 0
        ? [{ id: 'surface_water', tier: 2 }, { id: 'floods_now', tier: 4 }] : [];
    },
    get: function (id) {
      return { surface_water: { name: 'Surface water occurrence', group: 'Water and flood',
        date: '1984 to 2021' }, floods_now: { name: 'Floods in the last two days',
        group: 'Water and flood', date: '' } }[id] || null;
    },
    isOn: function (id) { return id === 'floods_now'; },
    setLayer: function (id, v) { on.push([id, v]); return id === 'surface_water'; }
  };
  var k = makeCtx({ isStatic: true });
  window.SDAOmniSearch.init(k.ctx);
  var res = await window.SDAOmniSearch.search('water');
  var picked = window.SDAOmniSearch.pick(res.results[0]);
  var failed = window.SDAOmniSearch.pick(res.results[1]);
  var short = await window.SDAOmniSearch.search('w');
  return { rows: res.results.map(function (r) {
      return [r.kind, r.id, r.name, r.tier, r.detail]; }),
    picked: picked, failed: failed, on: on, feed: k.feed, short: short.results.length,
    kinds: window.SDAOmniSearch.KINDS };
""")


def test_data_layers_are_search_hits(ran):
    r = ran["data_layers"]
    assert r["rows"] == [
        ["layer", "surface_water", "Surface water occurrence", 2,
         "Data layer | Water and flood | 1984 to 2021"],
        ["layer", "floods_now", "Floods in the last two days", 4, "On | Water and flood"]]
    assert r["picked"] is True and r["failed"] is False
    assert r["on"] == [["surface_water", True], ["floods_now", True]]
    assert r["feed"] == ["Search: data layer Surface water occurrence on",
                         "Search: data layer Floods in the last two days is not available"]
    assert r["short"] == 0
    assert "layer" in r["kinds"]


scenario("google_on", r"""
  var p = pageBox(), asked = [], on = true;
  window.SDAPhotoRule = { on: function () { return on; } };
  var city = { kind: 'place', id: 'p', name: 'Paris', tier: 0, lat: 48.85, lon: 2.35, detail: 'France', extra: {} };
  var peak = { kind: 'peak', id: '9', name: 'Paris, Mount', tier: 0, lat: -68.97, lon: -70.86, extra: {} };
  window.fetch = function (u) { asked.push(String(u));
    return Promise.resolve({ ok: true, status: 200, json: function () { return Promise.resolve({ status: 'ok', results: [city, peak] }); } }); };
  var k = makeCtx({});
  k.ctx.satEngine = engine();
  window.SDAOmniSearch.init(k.ctx);
  await type(boxInput(), 'paris'); await wait(270); await settle();
  var rows = names(p.res), said = byClass(p.box, 'os-status')[0].textContent;
  await press(boxInput(), 'Enter');
  var flown = !!k.ctx.viewer.camera.flown, places = asked.filter(function (u) { return /suggest|places=1/.test(u); }).length;
  await type(boxInput(), 'hst'); var sat = names(p.res);
  await type(boxInput(), 'hubble'); var nick = names(p.res);
  await type(boxInput(), 'Tiangong'); var nick2 = names(p.res);
  on = false;
  await type(boxInput(), 'paris f'); await wait(270); await settle();
  return { rows: rows, said: said, flown: flown, places: places, sat: sat, nick: nick, nick2: nick2,
    back: names(p.res).join(' ') };
""")


def test_places_and_summits_are_not_listed_beside_google(ran):
    r = ran["google_on"]
    assert r["rows"] == [] and r["flown"] is False and r["places"] == 0
    assert "places are off while Google's 3D tiles are on" in r["said"]
    assert r["sat"] and "HST" in r["sat"][0]
    # The catalog's names are HST and CSS (TIANHE); what people type still finds them.
    assert r["nick"] and r["nick"][0] == "HST [SAT]"
    assert r["nick2"] and r["nick2"][0] == "CSS (TIANHE) [SAT]"
    assert "Paris" in r["back"]  # and they come back with the map


scenario("district_over_hill", r"""
  var p = pageBox();
  // Three names, each a summit in the local catalog and a district Photon answers first:
  // a hill, a mountain people mean, and a hill whose district Photon's row is not marked for.
  // Then a hill beside the district of its name, and a summit of unknown prominence.
  var cases = { changi: { prom: 222, named: true }, bandra: { prom: 2400, named: true },
    ginza: { prom: 134, named: false }, haneda: { prom: 300, named: true, near: true },
    narita: { prom: null, named: true } };
  function asked(url) { return decodeURIComponent(String(url).split('q=')[1].split('&')[0]); }
  route('/api/search', function (url) {
    var q = asked(url), c = cases[q];
    var extra = { peak_id: 7, elev_m: 5750 };
    if (c && c.prom !== null) extra.prom_m = c.prom;
    // 35 km from the district when near, a continent away when not.
    var rows = !c ? [] : [{ kind: 'peak', id: 'p-' + q, name: q, tier: 0, lat: c.near ? 1.6 : 35.9,
      lon: c.near ? 104.2 : 74.4, alt_m: null, detail: 'a summit', extra: extra }];
    return { query: q, results: rows, count: rows.length, sources: {} };
  });
  route('/api/suggest', function (url) {
    var q = asked(url), c = cases[q];
    var extra = { type: 'suburb', rank: 0 };
    if (c && c.named) extra.named = true;
    var rows = !c ? [] : [{ kind: 'place', id: 'photon-' + q, name: q, tier: 1, lat: 1.36, lon: 103.99,
      alt_m: null, detail: 'a district', extra: extra }];
    return { status: 'ok', results: rows };
  });
  var k = makeCtx({ satEngine: engine() });
  window.SDAOmniSearch.init(k.ctx);
  var input = boxInput();
  async function ask(text) {
    await type(input, text.slice(0, -1)); await type(input, text);
    var before = names(p.res);
    await wait(270); await settle();
    var after = names(p.res);
    await press(input, 'Enter');
    var d = k.ctx.viewer.camera.flown;
    k.ctx.viewer.camera.flown = null;
    return { before: before, after: after, flown: d ? [d.sphere.center.lon, d.sphere.center.lat] : null };
  }
  var district = await ask('changi');
  var mountain = await ask('bandra');
  var unmarked = await ask('ginza');
  var beside = await ask('haneda');
  var unknown = await ask('narita');
  return { district: district, mountain: mountain, unmarked: unmarked, beside: beside, unknown: unknown };
""")


def test_a_district_photon_answers_first_leads_a_hill_of_the_same_name(ran):
    r = ran["district_over_hill"]
    # While typing only the local catalog has answered: the hill. Then Photon's district of
    # the same name goes above it, and Enter flies to the district.
    assert r["district"]["before"][0] == "changi [PEAK]"
    assert r["district"]["after"][:2] == ["changi [PLACE]", "changi [PEAK]"]
    assert r["district"]["flown"] == [103.99, 1.36]
    # A mountain people mean by the name stays first, and so does a hill when Photon's
    # first answer was not marked as the place of that name.
    assert r["mountain"]["after"][:2] == ["bandra [PEAK]", "bandra [PLACE]"]
    assert r["mountain"]["flown"] == [74.4, 35.9]
    assert r["unmarked"]["after"][:2] == ["ginza [PEAK]", "ginza [PLACE]"]
    # The hill above the district of its name is the same place and stays first; a summit
    # nobody measured ranks as a hill, as it does in the full search.
    assert r["beside"]["after"][:2] == ["haneda [PEAK]", "haneda [PLACE]"]
    assert r["unknown"]["after"][:2] == ["narita [PLACE]", "narita [PEAK]"]


scenario("misspelled_city", r"""
  var O = window.SDAOmniSearch;
  var p = pageBox();
  var credit = 'City names: GeoNames (CC BY 4.0)';
  var guess = { kind: 'place', id: 'place-guess', name: 'Phoenix', tier: 0, lat: 33.45, lon: -112.07,
    alt_m: null, detail: 'Phoenix, Arizona, United States',
    extra: { type: 'city', guess: true, credit: credit, population: 1608139 } };
  var park = { kind: 'place', id: 'place-0', name: 'Pheonix Park', tier: 1, lat: 37.58, lon: 128.32,
    alt_m: null, detail: 'Pheonix Park, Pyeongchang, South Korea', extra: { type: 'resort' } };
  route('/api/search', function (url) {
    var rows = String(url).indexOf('places=1') >= 0 ? [guess, park] : [];
    return { query: 'pheonix', results: rows, count: rows.length, sources: {} };
  });
  // The suggest route guesses without seeing the satellites: it offers a city for "iss" too.
  var wrong = { kind: 'place', id: 'place-guess', name: 'Issy', tier: 0, lat: 48.82, lon: 2.27,
    alt_m: null, detail: 'Issy, France', extra: { type: 'city', guess: true } };
  route('/api/suggest', function (url) {
    return { status: 'ok', results: [String(url).indexOf('q=iss') >= 0 ? wrong : guess] };
  });
  var k = makeCtx({ satEngine: engine() });
  O.init(k.ctx);
  var input = boxInput();
  function said() {
    return p.res.children.map(function (c) {
      var f = byClass(c, 'sr-full')[0];
      return byClass(c, 'sr-name')[0].textContent + ' | ' + (f ? f.textContent : '');
    });
  }
  await type(input, 'iss'); await wait(270); await settle();
  var beside = names(p.res);
  // Enter before the suggestions come: the full search is asked, and leads with the guess.
  await type(input, 'pheonix');
  var typed = names(p.res);
  await press(input, 'Enter');
  var listed = said();
  var d = k.ctx.viewer.camera.flown;
  k.ctx.viewer.camera.flown = null;
  // Typed again and left alone: the suggestions bring the same row, and Enter takes it.
  await type(input, 'pheoni'); await type(input, 'pheonix');
  await wait(270); await settle();
  var paused = said();
  await press(input, 'Enter');
  var d2 = k.ctx.viewer.camera.flown;
  return { beside: beside, typed: typed, paused: paused, said: listed,
    flown: d ? [d.sphere.center.lon, d.sphere.center.lat] : null,
    again: d2 ? [d2.sphere.center.lon, d2.sphere.center.lat] : null, feed: k.feed,
    full: requested('/api/search').filter(function (u) { return u.indexOf('places=1') >= 0; }).length,
    text: [O.guessText(guess), O.guessText(park), O.guessText(null),
      O.guessText({ detail: 'Paris, France', extra: { guess: true } }),
      O.guessText({ detail: '', extra: { guess: true, credit: credit } })] };
""")


def test_a_misspelled_city_row_says_did_you_mean_and_enter_goes_there(ran):
    r = ran["misspelled_city"]
    credit = "City names: GeoNames (CC BY 4.0)"
    meant = "Did you mean Phoenix, Arizona, United States? " + credit
    # Nothing is guessed while typing: the server is asked for places only after the pause.
    assert not any("Phoenix" in name for name in r["typed"])
    # After the pause the suggestions bring it, above the offer to search places.
    assert r["paused"][0] == "Phoenix | " + meant and len(r["paused"]) == 2
    # A satellite that starts with what was typed is the answer; no city is offered above it.
    assert r["beside"][0] == "ISS (ZARYA) [SAT]" and not any("Issy" in n for n in r["beside"])
    # Enter asks the full search, which leads with the same row over what the geocoder found.
    assert r["said"][0] == "Phoenix | " + meant
    assert r["said"][1] == "Pheonix Park | Pheonix Park, Pyeongchang, South Korea"
    assert r["flown"] == [-112.07, 33.45] and r["again"] == [-112.07, 33.45]
    assert r["feed"] == ["Search: flying to Phoenix"] * 2
    assert r["full"] == 1                    # the second Enter took the suggested row as it was
    # The line is only for a row the server marked, and the credit only when one came with it.
    assert r["text"] == [meant, "", "", "Did you mean Paris, France?", ""]
