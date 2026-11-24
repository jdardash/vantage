"""Tests for the backcountry layers on the globe (task B10).

static/js/backcountry.js draws the Data Layers panel's "vector" entries (public
land, fire perimeters, avalanche zones) from the server's GeoJSON, and
static/js/datalayers.js gained national-map coverage boxes, trail names from the
server and buffered ArcGIS line queries. Both run under Node's `vm` with the DOM
stub, the fake Cesium and the fake fetch from tests/globe_vm.py.
"""

from __future__ import annotations

import datetime as dt
from pathlib import Path

import pytest

from tests.globe_vm import NODE, run_scenarios, value

PAGE = Path(__file__).resolve().parent.parent / "src" / "sda" / "templates" / "worldview.html"

pytestmark = pytest.mark.skipif(NODE is None, reason="node is not installed")

PRELUDE = r"""
Cesium.UrlTemplateImageryProvider = function (opts) {
  this.opts = opts; this.errorEvent = new Cesium.Event();
};
Cesium.Credit = function (text) { this.text = text; };
Cesium.ImageryLayer = function (provider, opts) {
  this.provider = provider; this.opts = opts || {}; this.alpha = (opts && opts.alpha);
};
Cesium.Rectangle = { fromDegrees: function (w, s, e, n) { return { deg: [w, s, e, n] }; } };
Cesium.PolygonHierarchy = function (positions, holes) {
  this.positions = positions; this.holes = holes || [];
};
Cesium.ScreenSpaceEventType = { LEFT_CLICK: 0 };
Cesium.ScreenSpaceEventHandler = function () { this.actions = {}; };
Cesium.ScreenSpaceEventHandler.prototype.setInputAction = function (fn, t) {
  this.actions[t] = fn;
};
Cesium.ScreenSpaceEventHandler.prototype.destroy = function () {};

function Layers() { this.list = []; }
Layers.prototype.add = function (l) { this.list.push(l); return l; };
Layers.prototype.remove = function (l) { var at = this.list.indexOf(l);
  if (at >= 0) this.list.splice(at, 1); return at >= 0; };
Layers.prototype.contains = function (l) { return this.list.indexOf(l) >= 0; };
Layers.prototype.indexOf = function (l) { return this.list.indexOf(l); };
Object.defineProperty(Layers.prototype, 'length',
  { get: function () { return this.list.length; } });

var STORE = {};
this.localStorage = { getItem: function (k) { return STORE[k] === undefined ? null : STORE[k]; },
  setItem: function (k, v) { STORE[k] = String(v); } };

var RAD = Math.PI / 180;
var INTEL = [];
var CARDS = [];
var VIEW = null;   // degrees {w, s, e, n}, or null for a camera seeing no ground
function look(w, s, e, n) { VIEW = { w: w, s: s, e: e, n: n }; }
function world() {
  var v = makeViewer();
  v.imageryLayers = new Layers();
  v.camera.computeViewRectangle = function () {
    return VIEW ? { west: VIEW.w * RAD, south: VIEW.s * RAD, east: VIEW.e * RAD,
      north: VIEW.n * RAD } : undefined;
  };
  var mount = new El('div');
  document.body.appendChild(mount);
  var ctx = { viewer: v, mount: mount, addIntelItem: function (t) { INTEL.push(t); },
    showInfoCard: function (c) { CARDS.push(JSON.parse(JSON.stringify(c))); } };
  SDADataLayers.init(ctx);
  return { v: v, mount: mount, ctx: ctx };
}
function rowsShown(mount) {
  return byClass(mount, 'dl-item').map(function (r) { return r.getAttribute('data-layer'); });
}
function texts(mount, cls) {
  return byClass(mount, cls).map(function (n) { return n.textContent; });
}
function sq(w, s, d) { return [[w, s], [w + d, s], [w + d, s + d], [w, s + d], [w, s]]; }
function feature(id, name, colour, rings, rows) {
  return { type: 'Feature', geometry: { type: 'Polygon', coordinates: rings },
    properties: { id: id, name: name, colour: colour, rows: rows || [['MANAGER', 'x']] } };
}
var LAND = { type: 'FeatureCollection', count: 2, truncated: false, credit: 'PAD-US', features: [
  feature('padus-1', 'San Isabel National Forest', '#3c9a46',
    [sq(-106.4, 39.1, 0.1), sq(-106.37, 39.13, 0.02)],
    [['MANAGER', 'US Forest Service (Federal)'], ['DESIGNATION', 'National Forest']]),
  { type: 'Feature', geometry: { type: 'MultiPolygon', coordinates: [[sq(-106.25, 39.1, 0.02)],
    [sq(-106.2, 39.1, 0.02)]] }, properties: { id: 'padus-2', name: 'Royal Gorge Field Office',
    colour: '#f0c43c', rows: [['MANAGER', 'Bureau of Land Management (Federal)']] } }
] };
function entities(v) {
  return v.dataSources.list.length ? v.dataSources.list[0].entities.values : [];
}
"""

SCENARIOS = {
    "land": r"""
      route('/api/backcountry/land', LAND);
      look(-106.45, 39.05, -106.15, 39.25);
      var w = world();
      var ok = SDADataLayers.setLayer('public_land_us', true);
      await settle();
      var ents = entities(w.v);
      var first = ents[0];
      var status = texts(w.mount, 'bc-status');
      var alpha = first.polygon.material.alpha;
      SDADataLayers.setOpacity('public_land_us', 0.5);
      var inside = await SDADataLayers.describeAt(39.15, -106.35);
      var hole = await SDADataLayers.describeAt(39.14, -106.36);
      var outside = await SDADataLayers.describeAt(39.5, -106.0);
      var dsBefore = w.v.dataSources.list.length;
      var listeners = w.v.camera.moveEnd.fns.length;
      SDADataLayers.setLayer('public_land_us', false);
      return { ok: ok, req: REQUESTS.slice(), count: ents.length, name: first.name,
        type: first.properties.type, rows: first.properties.detail_rows,
        alpha: alpha, line: first.polyline.clampToGround,
        holes: first.polygon.hierarchy.holes.length,
        pts: first.polygon.hierarchy.positions.length,
        alphaAfter: ents[0].polygon.material.alpha, status: status,
        inside: inside.rows.filter(function (r) {
          return r[0] === 'Public land, US (PAD-US)'; })[0][1],
        hole: hole.rows[1][1], outside: outside.rows[1][1],
        dsBefore: dsBefore, dsAfter: w.v.dataSources.list.length,
        listenersBefore: listeners, listenersAfter: w.v.camera.moveEnd.fns.length,
        intel: INTEL.slice() };
    """,
    "zoom": r"""
      route('/api/backcountry/land', LAND);
      look(-108, 37, -103, 41);
      var w = world();
      SDADataLayers.setLayer('public_land_us', true);
      await settle();
      var wide = { req: REQUESTS.length, notes: texts(w.mount, 'dl-note'),
        read: (await SDADataLayers.describeAt(39, -106)).rows[1][1] };
      look(-106.45, 39.05, -106.15, 39.25);
      w.v.camera.moveEnd.raiseEvent();
      w.v.camera.moveEnd.raiseEvent();   // two moves, one request after the pause
      await new Promise(function (r) { setTimeout(r, 800); });
      await settle();
      var after = REQUESTS.length;
      // A small move inside the loaded box asks for nothing new.
      look(-106.40, 39.08, -106.20, 39.22);
      w.v.camera.moveEnd.raiseEvent();
      await new Promise(function (r) { setTimeout(r, 800); });
      await settle();
      return { wide: wide, after: after, again: REQUESTS.length, req: REQUESTS.slice(),
        count: entities(w.v).length };
    """,
    "years": r"""
      route('/api/backcountry/fires/history', { type: 'FeatureCollection', truncated: true,
        features: [feature('firehist-1', 'Woolsey fire (2018)', '#ff7a1a', [sq(-118.8, 34.0, 0.1)],
          [['YEAR', '2018']])] });
      look(-118.9, 33.95, -118.5, 34.25);
      var w = world();
      SDADataLayers.setLayer('fire_history_us', true);
      await settle();
      var first = REQUESTS.slice();
      var from = byClass(w.mount, 'bc-year-from')[0];
      var to = byClass(w.mount, 'bc-year-to')[0];
      var defaults = [from.value, to.value];
      from.value = '2014'; to.value = '2010'; to.fire('change');
      await settle();
      var status = texts(w.mount, 'bc-status');
      return { first: first, defaults: defaults, second: REQUESTS[REQUESTS.length - 1],
        status: status, type: entities(w.v)[0].properties.type,
        inputs: byClass(w.mount, 'bc-year-from').length };
    """,
    "failures": r"""
      var realFetch = window.fetch;
      window.fetch = function (u) {
        if (String(u).indexOf('/api/backcountry/fires/current') === 0) {
          REQUESTS.push(String(u)); return Promise.reject(new Error('offline'));
        }
        return realFetch(u);
      };
      route('/api/backcountry/avalanche', { type: 'FeatureCollection', features: [],
        error: 'Not loaded: api.avalanche.org answered HTTP 503.' });
      route('/api/backcountry/land',
        { detail: 'Zoom in to see public land: the view is 3.0 by 3.0 degrees' }, 400);
      look(-106.45, 39.05, -106.15, 39.25);
      var w = world();
      SDADataLayers.setLayer('fires_current_us', true);
      SDADataLayers.setLayer('avalanche_us', true);
      SDADataLayers.setLayer('public_land_us', true);
      await settle();
      var card = await SDADataLayers.describeAt(39.1, -106.3);
      return { notes: texts(w.mount, 'dl-note'), card: card.rows };
    """,
    "avalanche": r"""
      route('/api/backcountry/avalanche', { type: 'FeatureCollection', features: [
        feature('avy-CAIC-0', 'Sawatch (CAIC)', '#f7941e', [sq(-106.6, 38.8, 0.5)],
          [['DANGER', '3 Considerable'], ['FORECAST', 'https://avalanche.state.co.us/']])] });
      VIEW = null;   // whole-country layers load whatever the camera sees
      var w = world();
      var before = w.v.camera.moveEnd.fns.length;
      SDADataLayers.setLayer('avalanche_us', true);
      await settle();
      var e = entities(w.v)[0];
      return { req: REQUESTS.slice(), name: e.name, type: e.properties.type,
        colour: e.polygon.material.css, rows: e.properties.detail_rows,
        listeners: w.v.camera.moveEnd.fns.length - before,
        status: texts(w.mount, 'bc-status') };
    """,
    "coverage": r"""
      look(9.75, 46.7, 9.95, 46.9);   // Davos: inside swisstopo's box, east of IGN's
      var w = world();
      var swiss = rowsShown(w.mount);
      var hint = texts(w.mount, 'dl-none');
      look(-105.2, 39.6, -104.8, 39.9);  // Denver
      w.v.camera.moveEnd.raiseEvent();
      var us = rowsShown(w.mount);
      var input = byClass(w.mount, 'dl-search')[0];
      input.value = 'swisstopo'; input.fire('input');
      var searched = rowsShown(w.mount);
      input.value = ''; input.fire('input');
      // A layer that is on stays listed when the view leaves its box.
      SDADataLayers.setLayer('topo_usgs', true);
      var provider = w.v.imageryLayers.list[0].provider.opts;
      look(7.6, 45.95, 7.9, 46.1);
      w.v.camera.moveEnd.raiseEvent();
      var D = SDADataLayers;
      return { swiss: swiss, hint: hint, us: us, searched: searched, stillOn: rowsShown(w.mount),
        rect: provider.rectangle, url: provider.url,
        cover: [D.inCoverage('topo_usgs', { w: -105, s: 39, e: -104, n: 40 }),
          D.inCoverage('topo_usgs', { w: 7, s: 45, e: 8, n: 46 }),
          D.inCoverage('topo_usgs', { w: 170, s: 50, e: -170, n: 60 }),
          D.inCoverage('topo_swisstopo', { w: 170, s: 40, e: -170, n: 50 }),
          D.inCoverage('topo_swisstopo', null),
          D.inCoverage('hillshade', { w: 0, s: 0, e: 1, n: 1 })],
        sky: (function () { VIEW = null; return D.viewBox(); })() };
    """,
    "trail_names": r"""
      route('/api/backcountry/trails', { text: 'Tour Monte Rosa (TMR, national)' });
      route('https://apps.fs.usda.gov/', { features: [{ attributes: { name: 'HAYDEN CREEK',
        id: '130.A', mvum_symbol_name: 'Roads open to all Vehicles, Seasonal',
        passengervehicle_datesopen: '07/01-11/30' } }] });
      look(7.6, 45.95, 7.9, 46.1);
      var w = world();
      SDADataLayers.setLayer('trails_hiking', true);
      SDADataLayers.setLayer('mvum_roads', true);
      var card = await SDADataLayers.describeAt(46.02, 7.75);
      return { req: REQUESTS.slice(), rows: card.rows };
    """,
    "persist": r"""
      route('/api/backcountry/avalanche', { type: 'FeatureCollection', features: [] });
      var w = world();
      SDADataLayers.setLayer('avalanche_us', true, 0.4);
      await settle();
      var stored = JSON.parse(STORE['sda.datalayers.v1']);
      var w2 = world();
      await settle();
      return { stored: stored, back: SDADataLayers.active(), ds: w2.v.dataSources.list.length };
    """,
}

NO_DRIVER = {
    "no_driver": r"""
      var v = makeViewer();
      SDADataLayers.init({ viewer: v });
      return [SDADataLayers.setLayer('public_land_us', true), SDADataLayers.active().length];
    """,
}


@pytest.fixture(scope="module")
def ran(tmp_path_factory) -> dict:
    tmp = tmp_path_factory.mktemp("backcountry")
    got = run_scenarios(tmp / "a", ["datalayers.js", "backcountry.js"], SCENARIOS, PRELUDE)
    got.update(run_scenarios(tmp / "b", ["datalayers.js"], NO_DRIVER, PRELUDE))
    return got


def test_public_land_draws_clickable_areas(ran):
    got = value(ran, "land")
    assert got["ok"] is True
    url = got["req"][0]
    # The view grown by 10% on each side, within the 2 by 2 degree limit.
    assert url.startswith(
        "/api/backcountry/land?south=39.0300&west=-106.4800&north=39.2700&east=-106.1200"
    )
    assert got["count"] == 3  # one polygon, one multipolygon in two parts
    assert got["name"] == "San Isabel National Forest"
    assert got["type"] == "public land"
    assert got["rows"] == [
        ["MANAGER", "US Forest Service (Federal)"],
        ["DESIGNATION", "National Forest"],
    ]
    assert got["alpha"] == pytest.approx(0.7 * 0.6)
    assert got["alphaAfter"] == pytest.approx(0.5 * 0.6)
    assert got["line"] is True and got["holes"] == 1 and got["pts"] == 4
    assert got["status"] == ["2 areas in view."]
    assert got["inside"].startswith("San Isabel National Forest | ")
    assert got["hole"].startswith("No public land mapped here (private or unmapped)")
    assert got["outside"].startswith("not loaded here yet")
    assert got["dsBefore"] == 1 and got["dsAfter"] == 0
    assert got["listenersBefore"] == got["listenersAfter"] + 1  # its camera listener went too
    assert got["intel"][0].startswith("Data layer on: Public land, US (PAD-US) (USGS")


def test_wide_view_says_zoom_in_then_loads(ran):
    got = value(ran, "zoom")
    assert got["wide"]["req"] == 0
    assert got["wide"]["notes"] == [
        "Zoom in to see public land: the view is 4.0 by 5.0 degrees"
        " and this layer loads up to 2 by 2."
    ]
    assert got["wide"]["read"].startswith("Zoom in to see public land")
    assert got["after"] == 1  # two camera moves, one request
    assert got["again"] == 1  # still inside the loaded box
    assert got["count"] == 3


def test_fire_history_year_filter(ran):
    got = value(ran, "years")
    year = dt.datetime.now(dt.UTC).year
    assert got["first"][0].endswith(f"&year_from=1900&year_to={year}")
    assert got["defaults"] == ["1900", str(year)]
    assert got["second"].endswith("&year_from=2010&year_to=2014")
    assert got["status"][0].startswith("Years 2010 to 2014: 1 perimeters in view.")
    assert "zoom in for the rest" in got["status"][0]
    assert got["type"] == "fire history"
    assert got["inputs"] == 1


def test_failures_become_sentences(ran):
    got = value(ran, "failures")
    notes = got["notes"]
    assert "Wildfire perimeters now, US did not load: offline." in notes
    assert any(
        n.startswith("0 zones.") and "api.avalanche.org answered HTTP 503" in n for n in notes
    )
    assert any(
        n.startswith("Public land, US (PAD-US) did not load: Zoom in to see public land")
        for n in notes
    )
    rows = dict(got["card"])
    assert rows["Wildfire perimeters now, US"].startswith(
        "Wildfire perimeters now, US did not load"
    )


def test_avalanche_zones_carry_danger_and_link(ran):
    got = value(ran, "avalanche")
    assert got["req"] == ["/api/backcountry/avalanche"]
    assert got["name"] == "Sawatch (CAIC)" and got["type"] == "avalanche zone"
    assert got["colour"] == "#f7941e"
    assert ["FORECAST", "https://avalanche.state.co.us/"] in got["rows"]
    assert got["listeners"] == 0  # one national answer: no reload on camera moves
    assert got["status"] == ["1 zones."]


def test_topo_coverage_in_the_panel(ran):
    got = value(ran, "coverage")
    assert "topo_swisstopo" in got["swiss"]
    assert "topo_ign_france" not in got["swiss"] and "topo_usgs" not in got["swiss"]
    assert "topo_opentopomap" in got["swiss"] and "public_land_us" in got["swiss"]
    assert got["hint"] == [
        "National maps for France, United States appear when the view is over them"
        " (or search for them)."
    ]
    assert "topo_usgs" in got["us"] and "topo_swisstopo" not in got["us"]
    assert got["searched"] == ["topo_swisstopo"]
    assert "topo_usgs" in got["stillOn"]
    assert got["rect"] == {"deg": [-179.5, 18.5, -66.5, 71.5]}
    assert got["url"].startswith("https://basemap.nationalmap.gov/")
    # Across the antimeridian: the Aleutians are in the USGS box, nothing Swiss is.
    assert got["cover"] == [True, False, True, False, True, True]
    assert got["sky"] is None


def test_trail_names_and_buffered_line_queries(ran):
    got = value(ran, "trail_names")
    assert "/api/backcountry/trails?kind=hiking&lat=46.02000&lon=7.75000" in got["req"]
    mvum = [u for u in got["req"] if "EDW_MVUM_01/MapServer/1/query" in u][0]
    assert "&distance=60&units=esriSRUnit_Meter" in mvum
    rows = dict(got["rows"])
    assert rows["Hiking trails (Waymarked Trails)"].startswith(
        "Tour Monte Rosa (TMR, national) | "
    )
    assert rows["Motor vehicle use roads (MVUM), US"].startswith(
        "HAYDEN CREEK (road 130.A): Roads open to all Vehicles, Seasonal, open 07/01-11/30"
    )
    assert "Waymarked Trails" in rows["SOURCES"] and "Forest Service" in rows["SOURCES"]


def test_vector_layers_persist_like_tiles(ran):
    got = value(ran, "persist")
    assert got["stored"] == {"on": {"avalanche_us": 0.4}}
    assert [a["id"] for a in got["back"]] == ["avalanche_us"]
    assert got["ds"] == 1


def test_without_the_driver_vector_layers_refuse(ran):
    assert value(ran, "no_driver") == [False, 0]


def test_page_loads_the_driver_after_the_catalog():
    page = PAGE.read_text(encoding="utf-8")
    cat = page.index('<script src="static/js/datalayers.js"></script>')
    drv = page.index('<script src="static/js/backcountry.js"></script>')
    assert cat < drv
