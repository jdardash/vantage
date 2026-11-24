"""Tests for the area search globe panel (static/js/areasearch.js, Task A5).

Runs under Node's `vm` with the DOM stub and fake Cesium from tests/globe_vm.py. The
route's NDJSON stream is canned in the shape POST /api/assistant/area-search returns
(sda.routes.areasearch); the fake fetch has no body reader, so the panel takes its
text fallback. The tile counts are checked against the server's own plan_tiles.
"""

from __future__ import annotations

import json

import pytest

from sda.areasearch import plan_tiles
from tests.globe_vm import NODE, run_scenarios, value

needs_node = pytest.mark.skipif(NODE is None, reason="node is not installed")

KANO = {"south": 11.995, "west": 8.515, "north": 12.005, "east": 8.525}

EVENTS = [
    {"type": "plan", "query": "pools", "total": 2, "calls": 1, "zoom": 17, "tiles": [
        {"label": "A1", "x": 1, "y": 1, "z": 17, "south": 12.0, "west": 8.5,
         "north": 12.002, "east": 8.502},
        {"label": "B1", "x": 2, "y": 1, "z": 17, "south": 12.0, "west": 8.502,
         "north": 12.002, "east": 8.504}], "attribution": "Esri"},
    {"type": "searching", "call": 1, "calls": 1, "tiles": ["A1", "B1"]},
    {"type": "tile", "tile": "A1", "status": "searched", "note": "", "markers": [
        {"id": "A1-0", "query": "pools", "what": "blue pool", "confidence": 0.86,
         "tile": "A1", "zoom": 17, "lat": 12.001, "lon": 8.501, "south": 12.0008,
         "west": 8.5008, "north": 12.0012, "east": 8.5012, "box_px": [1, 2, 3, 4]}]},
    {"type": "tile", "tile": "B1", "status": "unreadable",
     "note": "Claude's answer for this tile could not be read.", "markers": []},
]
DONE = {"type": "done", "query": "pools", "zoom": 17, "total": 2, "searched": 1,
        "stopped": False, "markers": [EVENTS[2]["markers"][0]],
        "tiles": [{"label": "A1", "status": "searched", "note": ""},
                  {"label": "B1", "status": "unreadable", "note": "x"}],
        "message": 'Searched 1 of 2 tiles for "pools": 1 match.', "model": "haiku",
        "attribution": "Esri"}
STREAM = "\n".join(json.dumps(e) for e in [*EVENTS, DONE]) + "\nnot json\n"

EXTRA = r"""
var BODIES = [];
var _baseFetch = fetch;
fetch = function (url, opts) { BODIES.push(opts && opts.body ? JSON.parse(opts.body) : null);
  return _baseFetch(url, opts); };
this.fetch = fetch;
var HANDLERS = [];
Cesium.ScreenSpaceEventHandler = function () { this.actions = {}; HANDLERS.push(this); };
Cesium.ScreenSpaceEventHandler.prototype.setInputAction = function (fn, t) {
  this.actions[t] = fn; };
Cesium.ScreenSpaceEventHandler.prototype.destroy = function () { this.destroyed = true; };
Cesium.ScreenSpaceEventType = { LEFT_CLICK: 'click', MOUSE_MOVE: 'move' };
var OWNER = { available: true, backend: 'claude-code', reason: '' };
var OTHER = { available: false, backend: null,
  reason: "The assistant runs only on the owner's own computer." };
var STREAM = __STREAM__;
function setup(opts) {
  opts = opts || {};
  var viewer = makeViewer();
  var mount = new El('div');
  var ok = window.SDAAreaSearch.init({ viewer: viewer, mount: mount, api: '',
    isStatic: !!opts.isStatic, addIntelItem: function () {} });
  return { viewer: viewer, mount: mount, ok: ok };
}
function allEntities(k) {
  var out = k.viewer.entities.values.slice();
  k.viewer.dataSources.list.forEach(function (ds) { out = out.concat(ds.entities.values); });
  return out;
}
""".replace("__STREAM__", json.dumps(STREAM))

SCENARIOS: dict[str, str] = {}


def scenario(name: str, body: str) -> None:
    assert name not in SCENARIOS
    SCENARIOS[name] = body


scenario("static_never_asks", r"""
  route('/api/assistant/status', OWNER);
  var k = setup({ isStatic: true });
  await settle();
  return { ok: k.ok, asked: REQUESTS.filter(function (u) {
    return u.indexOf('/api/assistant') >= 0; }).length, children: k.mount.children.length };
""")

scenario("hidden_for_others", r"""
  route('/api/assistant/status', OTHER);
  var k = setup();
  await settle();
  return { visible: window.SDAAreaSearch.visible() };
""")

scenario("shown_for_owner", r"""
  route('/api/assistant/status', OWNER);
  var k = setup();
  await settle();
  return { visible: window.SDAAreaSearch.visible(),
           buttons: byTag(k.mount, 'BUTTON').map(function (b) { return b.textContent; }) };
""")

scenario("geometry", r"""
  var A = window.SDAAreaSearch;
  var kano = A.tileCount(__KANO__, 17);
  var around = A.tileCount(A.boxAround(12.0095, 8.5872, 4, 17), 17);
  var five = A.tileCount(A.boxAround(-33.86, 151.21, 5, 17), 17);
  var big = A.describeBox({ south: 11.0, west: 8.0, north: 12.0, east: 9.0 }, 17);
  var wrap = A.normalizeBox({ lat: -17.001, lon: 179.999 }, { lat: -16.999, lon: -179.999 });
  var wrapCount = A.tileCount(wrap, 17);
  return { kano: kano.tiles, around: around.tiles, five: five.tiles, big: big, wrap: wrap,
           wrapTiles: wrapCount.tiles };
""".replace("__KANO__", json.dumps(KANO)))

scenario("search_flow", r"""
  route('/api/assistant/status', OWNER);
  route('/api/assistant/area-search', STREAM);
  var k = setup();
  await settle();
  window.SDAAreaSearch.setQuery('pools');
  window.SDAAreaSearch.setBox({ south: 12.0, west: 8.5, north: 12.002, east: 8.504 });
  var done = await window.SDAAreaSearch.search();
  await settle();
  var ents = allEntities(k);
  var matches = ents.filter(function (e) { return e.properties &&
    e.properties.type === 'area search match'; });
  var tiles = window.SDAAreaSearch.tiles();
  var body = BODIES.filter(function (b) { return b && b.query; })[0];
  return {
    searched: done && done.searched,
    status: window.SDAAreaSearch.status(),
    markers: window.SDAAreaSearch.markers().length,
    matchNames: matches.map(function (e) { return e.name; }),
    matchRows: matches[0] && matches[0].properties.detail_rows,
    unnamed: ents.filter(function (e) { return !e.name || !e.properties ||
      !e.properties.type; }).length,
    tileStatus: [tiles.A1.status, tiles.B1.status],
    body: body,
    list: byClass(k.mount, 'areasearch-hit').map(function (b) { return b.textContent; })
  };
""")

scenario("error_is_a_sentence", r"""
  route('/api/assistant/status', OWNER);
  route('/api/assistant/area-search', { detail: 'This box needs 99 tiles. Zoom in.' }, 400);
  var k = setup();
  await settle();
  window.SDAAreaSearch.setQuery('pools');
  window.SDAAreaSearch.setBox({ south: 12.0, west: 8.5, north: 12.002, east: 8.504 });
  await window.SDAAreaSearch.search();
  return window.SDAAreaSearch.status();
""")

scenario("too_big_never_posts", r"""
  route('/api/assistant/status', OWNER);
  var k = setup();
  await settle();
  window.SDAAreaSearch.setQuery('pools');
  window.SDAAreaSearch.setBox({ south: 11.0, west: 8.0, north: 12.0, east: 9.0 });
  await window.SDAAreaSearch.search();
  return { status: window.SDAAreaSearch.status(), posted: REQUESTS.filter(function (u) {
    return u.indexOf('area-search') >= 0; }).length };
""")

scenario("draw_box_by_two_clicks", r"""
  route('/api/assistant/status', OWNER);
  var k = setup();
  await settle();
  k.viewer.scene.globe.ellipsoid = {};
  var picks = [Cartesian3.fromDegrees(8.50, 12.00, 0), Cartesian3.fromDegrees(8.51, 12.01, 0)];
  k.viewer.camera.pickEllipsoid = function () { return picks.shift(); };
  byTag(k.mount, 'BUTTON').filter(function (b) { return b.textContent === 'DRAW BOX'; })[0]
    .fire('click');
  var h = HANDLERS[0];
  h.actions.click({ position: new Cartesian2(1, 1) });
  h.actions.click({ position: new Cartesian2(2, 2) });
  var info = byClass(k.mount, 'areasearch-boxinfo')[0].textContent;
  return { destroyed: !!h.destroyed, info: info };
""")

scenario("parse_lines_skips_junk", r"""
  return window.SDAAreaSearch.parseLines('{"type":"plan"}\n\n{bad\n[1]\n{"type":"done"}');
""")


@pytest.fixture(scope="module")
def ran(tmp_path_factory) -> dict:
    """Every scenario, run once in its own fresh vm context."""
    return run_scenarios(tmp_path_factory.mktemp("areasearch"), ["areasearch.js"], SCENARIOS,
                         EXTRA)


@needs_node
def test_static_build_never_asks_for_the_assistant(ran: dict) -> None:
    got = value(ran, "static_never_asks")
    assert got == {"ok": False, "asked": 0, "children": 0}


@needs_node
def test_panel_hidden_for_others(ran: dict) -> None:
    assert value(ran, "hidden_for_others") == {"visible": False}


@needs_node
def test_panel_shown_for_owner(ran: dict) -> None:
    got = value(ran, "shown_for_owner")
    assert got["visible"] is True
    assert got["buttons"] == ["DRAW BOX", "USE VIEW", "SEARCH", "CLEAR"]


@needs_node
def test_tile_count_matches_the_server(ran: dict) -> None:
    got = value(ran, "geometry")
    assert got["kano"] == len(plan_tiles(**KANO))
    assert got["around"] == 16
    assert got["five"] == 25
    assert "Zoom in" in got["big"]
    wrap = got["wrap"]
    assert wrap["west"] == pytest.approx(179.999)
    assert wrap["east"] == pytest.approx(-179.999)
    assert got["wrapTiles"] == len(plan_tiles(wrap["south"], wrap["west"], wrap["north"],
                                              wrap["east"]))


@needs_node
def test_search_draws_progress_and_markers_that_say_what_they_are(ran: dict) -> None:
    got = value(ran, "search_flow")
    assert got["searched"] == 1
    assert got["status"] == 'Searched 1 of 2 tiles for "pools": 1 match.'
    assert got["markers"] == 1
    assert "blue pool" in got["matchNames"]
    rows = dict(got["matchRows"])
    assert rows["LOOKING FOR"] == "pools"
    assert rows["CONFIDENCE"] == "86%"
    assert rows["TILE"] == "A1 (zoom 17)"
    assert got["unnamed"] == 0
    assert got["tileStatus"] == ["searched", "unreadable"]
    assert got["body"]["stream"] is True and got["body"]["zoom"] == 17
    assert got["body"]["query"] == "pools"
    assert got["list"] == ["A1blue pool86%"]


@needs_node
def test_server_refusal_is_a_sentence(ran: dict) -> None:
    assert value(ran, "error_is_a_sentence") == "This box needs 99 tiles. Zoom in."


@needs_node
def test_too_big_box_never_posts(ran: dict) -> None:
    got = value(ran, "too_big_never_posts")
    assert got["posted"] == 0
    assert "Zoom in" in got["status"]


@needs_node
def test_draw_box_by_two_clicks(ran: dict) -> None:
    got = value(ran, "draw_box_by_two_clicks")
    assert got["destroyed"] is True
    assert got["info"].endswith("km.")
    assert "tiles at zoom 17" in got["info"]


@needs_node
def test_parse_lines_skips_junk(ran: dict) -> None:
    assert value(ran, "parse_lines_skips_junk") == [{"type": "plan"}, {"type": "done"}]
