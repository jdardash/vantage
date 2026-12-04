"""Tests for the globe's data layer catalog (static/js/datalayers.js).

Population, land cover, forest, water, flood, heat, terrain and US census
layers from free sources. The JavaScript runs under Node's `vm` with the DOM
stub and fake Cesium from tests/globe_vm.py, a stub imagery layer collection
with Cesium's add / remove semantics, a stub localStorage and a fake fetch, so
nothing touches the network.
"""

from __future__ import annotations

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
  this.dayAlpha = 0.5; this.nightAlpha = 0.5; this.destroyed = false;
};
var HANDLERS = [];
Cesium.ScreenSpaceEventType = { LEFT_CLICK: 0 };
Cesium.ScreenSpaceEventHandler = function (canvas) {
  this.actions = {}; this.destroyed = false; HANDLERS.push(this);
};
Cesium.ScreenSpaceEventHandler.prototype.setInputAction = function (fn, type) {
  this.actions[type] = fn;
};
Cesium.ScreenSpaceEventHandler.prototype.destroy = function () { this.destroyed = true; };

function Layers() { this.list = []; }
Layers.prototype.add = function (layer, index) {
  if (index === undefined) this.list.push(layer); else this.list.splice(index, 0, layer);
  return layer;
};
Layers.prototype.remove = function (layer, destroy) {
  var at = this.list.indexOf(layer);
  if (at < 0) return false;
  this.list.splice(at, 1);
  if (destroy !== false) layer.destroyed = true;
  return true;
};
Layers.prototype.contains = function (layer) { return this.list.indexOf(layer) >= 0; };
Layers.prototype.get = function (i) { return this.list[i]; };
Layers.prototype.indexOf = function (layer) { return this.list.indexOf(layer); };
Object.defineProperty(Layers.prototype, 'length',
  { get: function () { return this.list.length; } });

var STORE = {};
this.localStorage = {
  getItem: function (k) {
    return Object.prototype.hasOwnProperty.call(STORE, k) ? STORE[k] : null;
  },
  setItem: function (k, v) { STORE[k] = String(v); }
};

function named(tag) {
  var l = new Cesium.ImageryLayer({ opts: { url: tag } }); l.tag = tag; return l;
}
function tagOf(layer) { return layer.tag || layer._sdaData || '?'; }
function stack(v) { return v.imageryLayers.list.map(tagOf); }

var INTEL = [];
var CARDS = [];
function world() {
  var v = makeViewer();
  v.imageryLayers = new Layers();
  v.imageryLayers.add(named('basemap'), 0);
  v.imageryLayers.add(named('places'));
  var mount = new El('div');
  document.body.appendChild(mount);
  var ctx = { viewer: v, mount: mount, addIntelItem: function (t) { INTEL.push(t); },
    showInfoCard: function (c) { CARDS.push(JSON.parse(JSON.stringify(c))); } };
  return { v: v, mount: mount, ctx: ctx };
}
function rowsShown(mount) {
  return byClass(mount, 'dl-item').map(function (r) { return r.getAttribute('data-layer'); });
}
function checkbox(mount, id) {
  var item = byClass(mount, 'dl-item').filter(function (r) {
    return r.getAttribute('data-layer') === id; })[0];
  return byTag(item, 'INPUT')[0];
}
"""

SCENARIOS = {
    "catalog": r"""
      var D = SDADataLayers;
      return { catalog: D.CATALOG, groups: D.GROUPS, key: D.STORE_KEY,
        opacity: D.DEFAULT_OPACITY };
    """,
    "search": r"""
      var D = SDADataLayers;
      var qs = ['water', 'people', 'Population', 'heat', 'forest', 'census tract', 'zip',
        'flood', 'canopy', 'hillshade', 'land surface temperature', '', '   ',
        'zzzz nothing', null];
      var out = {};
      qs.forEach(function (q) { out[String(q)] = D.search(q); });
      out._ranked = D.ranked('water').slice(0, 2);
      out._accent = D.search('Flöod').join() === D.search('flood').join();
      return out;
    """,
    "stack": r"""
      var w = world();
      SDADataLayers.init(w.ctx);
      // A dated overlay already on the globe (radar, NASA imagery).
      w.v.imageryLayers.add(named('overlay'));
      var ok = SDADataLayers.setLayer('population_density', true);
      SDADataLayers.setLayer('surface_water', true, 0.4);
      var layer = w.v.imageryLayers.list[w.v.imageryLayers.length - 1];
      var top = { alpha: layer.alpha, day: layer.dayAlpha, night: layer.nightAlpha,
        url: layer.provider.opts.url, max: layer.provider.opts.maximumLevel,
        credit: layer.provider.opts.credit.text };
      var before = stack(w.v);
      var pop = w.v.imageryLayers.list[3];
      SDADataLayers.setLayer('population_density', false);
      return { ok: ok, before: before, after: stack(w.v), top: top, destroyed: pop.destroyed,
        active: SDADataLayers.active(), intel: INTEL.slice(),
        renders: w.v.scene.renders || 0,
        unknown: [SDADataLayers.setLayer('nope', true), SDADataLayers.setLayer('__proto__', true),
          SDADataLayers.setLayer(null, true), SDADataLayers.setOpacity('nope', 0.2)],
        count: byClass(w.mount, 'dl-count')[0].textContent };
    """,
    "min_level": r"""
      var w = world();
      SDADataLayers.init(w.ctx);
      SDADataLayers.setLayer('flood_zones_us', true);
      SDADataLayers.setLayer('land_cover_us', true);
      var l = w.v.imageryLayers.list;
      return { flood: [l[2].opts.minimumTerrainLevel, l[2].provider.opts.url],
        nlcd: l[3].provider.opts.url,
        about: byClass(w.mount, 'dl-about').map(function (a) { return a.textContent; }) };
    """,
    "persist": r"""
      var w = world();
      SDADataLayers.init(w.ctx);
      SDADataLayers.setLayer('forest_loss', true);
      SDADataLayers.setLayer('night_lights', true, 0.9);
      SDADataLayers.setOpacity('forest_loss', 0.25);
      var stored = JSON.parse(STORE['sda.datalayers.v1']);
      // Reload: a new viewer and panel, the module started again from storage.
      var w2 = world();
      SDADataLayers.init(w2.ctx);
      var back = SDADataLayers.active();
      var alphas = w2.v.imageryLayers.list.slice(2).map(function (l) { return l.alpha; });
      SDADataLayers.clear();
      var cleared = JSON.parse(STORE['sda.datalayers.v1']);
      STORE['sda.datalayers.v1'] = '{not json';
      SDADataLayers.init(world().ctx);
      var bad = SDADataLayers.active().length;
      STORE['sda.datalayers.v1'] = JSON.stringify({ on: { nope: 1, constructor: 1,
        hillshade: 'x', elevation: 7 } });
      SDADataLayers.init(world().ctx);
      return { stored: stored, back: back, alphas: alphas, cleared: cleared, bad: bad,
        hostile: SDADataLayers.active() };
    """,
    "panel": r"""
      var w = world();
      SDADataLayers.init(w.ctx);
      var all = rowsShown(w.mount).length;
      var groups = byClass(w.mount, 'dl-group-head').map(function (g) { return g.textContent; });
      var input = byClass(w.mount, 'dl-search')[0];
      input.value = 'water'; input.fire('input');
      var water = rowsShown(w.mount);
      input.value = 'qqqq'; input.fire('input');
      var none = byClass(w.mount, 'dl-none')[0].textContent;
      input.value = ''; input.fire('input');
      var box = checkbox(w.mount, 'canopy_height');
      box.checked = true; box.fire('change');
      var detail = byClass(w.mount, 'dl-detail')[0];
      var legend = byClass(detail, 'dl-key').length;
      var credit = byClass(detail, 'dl-credit')[0].textContent;
      var range = byTag(detail, 'INPUT')[0];
      range.value = '30'; range.fire('input');
      var alpha = w.v.imageryLayers.list[2].alpha;
      var count = byClass(w.mount, 'dl-count')[0].textContent;
      byClass(w.mount, 'dl-clear')[0].fire('click');
      return { all: all, groups: groups, water: water, none: none, legend: legend,
        credit: credit, alpha: alpha, count: count, afterClear: stack(w.v),
        title: byTag(w.mount, 'H3')[0].textContent,
        badges: byClass(w.mount, 'dl-badge').length,
        style: !!document.getElementById('sda-datalayers-style') };
    """,
    "tiles": r"""
      var D = SDADataLayers;
      var pop = D.get('population_density');
      var nlcd = D.get('land_cover_us');
      var t = D.tileAt(40.6782, -73.9442, 7);
      return {
        gibs: D.tileUrl(pop, 3, 2, 5),
        wms: D.tileUrl(nlcd, 1, 0, 0),
        tile: t,
        edge: [D.tileAt(90, 180, 2), D.tileAt(-90, -180, 2)]
      };
    """,
    "legend": r"""
      var D = SDADataLayers;
      var pop = D.get('population_density');
      var water = D.get('surface_water');
      return {
        clear: D.legendFor(pop, [0, 0, 0, 0]),
        clearWater: D.legendFor(water, [10, 10, 10, 5]),
        near: D.legendFor(pop, [240, 60, 30, 255]),
        far: D.legendFor(D.get('land_cover'), [255, 0, 255, 255]),
        short: D.legendFor(pop, [1, 2])
      };
    """,
    "domain": r"""
      var D = SDADataLayers;
      return [
        D.domainDate('<Domain>2000-03-01/2026-10-01/P1M</Domain>'),
        D.domainDate('<x><Domain>2001-01-01/2023-01-01/P1Y</Domain></x>'),
        D.domainDate('<Domain>2012-05-08/2026-11-21/P1D</Domain>'),
        D.domainDate('<Domain>2020-01-01T00:00:00Z,2021-01-01/2022-06-01/P1M</Domain>'),
        D.domainDate('no domain'), D.domainDate(null),
        D.domainDate('<Domain>garbage</Domain>')
      ];
    """,
    "timed_date": r"""
      route('https://gibs.earthdata.nasa.gov/wmts/epsg3857/best/1.0.0/MODIS_Terra_L3_Land_Surface',
        '<Domain>2000-03-01/2026-10-01/P1M</Domain>');
      var w = world();
      SDADataLayers.init(w.ctx);
      SDADataLayers.setLayer('land_surface_temperature', true);
      await settle();
      var asked = REQUESTS.slice();
      SDADataLayers.setLayer('floods_now', true);   // no route: keeps its catalog date
      await settle();
      return { asked: asked, active: SDADataLayers.active().map(function (a) { return a.date; }),
        dates: byClass(w.mount, 'dl-date').filter(function (d) { return d.textContent; }).length };
    """,
    "tile_errors": r"""
      var w = world();
      SDADataLayers.init(w.ctx);
      SDADataLayers.setLayer('forest_loss', true);
      var p = w.v.imageryLayers.list[2].provider;
      var errs = [];
      for (var i = 0; i < 7; i++) {
        var e = { error: { statusCode: 429 }, retry: true }; p.errorEvent.raiseEvent(e);
        errs.push(e.retry);
      }
      SDADataLayers.setLayer('hillshade', true);
      var q = w.v.imageryLayers.list[3].provider;
      for (var j = 0; j < 6; j++) q.errorEvent.raiseEvent({ error: {} });
      return { retry: errs, intel: INTEL.slice(),
        notes: byClass(w.mount, 'dl-note').map(function (n) { return n.textContent; }) };
    """,
    "click_card": r"""
      route('https://tigerweb.geo.census.gov/', { features: [
        { attributes: { NAME: 'Census Tract 449.02', GEOID: '36047044902' } }] });
      var w = world();
      SDADataLayers.init(w.ctx);
      var none = await SDADataLayers.describeAt(40.68, -73.94);
      SDADataLayers._setPixelReader(function (url, px, py) {
        if (url.indexOf('global-surface-water') >= 0) return Promise.resolve([0, 0, 0, 0]);
        return Promise.reject(new Error('HTTP 503'));
      });
      SDADataLayers.setLayer('population_density', true);
      SDADataLayers.setLayer('surface_water', true);
      SDADataLayers.setLayer('census_tracts', true);
      SDADataLayers.setLayer('hillshade', true);
      var card = await SDADataLayers.describeAt(40.6782, -73.9442);
      var tiger = REQUESTS.filter(function (u) { return u.indexOf('tigerweb') >= 0; })[0];
      route('https://tigerweb.geo.census.gov/', { error: { message: 'Invalid query' } });
      var refused = await SDADataLayers.describeAt(-33.9, 151.2);
      var quickCards = CARDS.length;
      // A slow source: the names and dates show first, then the values.
      SDADataLayers._setPixelReader(function () {
        return new Promise(function (r) { setTimeout(function () { r([0, 0, 0, 0]); }, 600); });
      });
      CARDS.length = 0;
      var slow = SDADataLayers.describeAt(10, 10);
      await new Promise(function (r) { setTimeout(r, 450); });
      var early = CARDS.slice();
      await slow;
      return { none: none, first: CARDS.length ? card : null, card: card, tiger: tiger,
        refused: refused.rows.filter(function (r) { return r[0] === 'Census tracts, US'; })[0],
        quickCards: quickCards, early: early, slowCards: CARDS.length };
    """,
    "click_routing": r"""
      var w = world();
      SDADataLayers.init(w.ctx);
      var before = HANDLERS.length;
      SDADataLayers.setLayer('elevation', true);
      var h = HANDLERS[HANDLERS.length - 1];
      var made = HANDLERS.length - before;
      var cart = Cesium.Cartesian3.fromDegrees(10, 20, 0);
      w.v.scene.globe.pick = function () { return cart; };
      w.v.camera.getPickRay = function () { return {}; };
      w.v.scene.pick = function () { return { id: 'sat-1' }; };
      var picked = h.actions[0]({ position: { x: 1, y: 2 } });
      w.v.scene.pick = function () { return null; };
      window.SDAMapTools = { isActive: function () { return true; } };
      var measuring = h.actions[0]({ position: { x: 1, y: 2 } });
      window.SDAMapTools = { isActive: function () { return false; } };
      SDADataLayers._setPixelReader(function () { return Promise.resolve([0, 0, 0, 0]); });
      var card = await h.actions[0]({ position: { x: 1, y: 2 } });
      SDADataLayers.setLayer('elevation', false);
      return { made: made, picked: picked, measuring: measuring,
        location: card.rows[0], destroyed: h.destroyed };
    """,
    "find": r"""
      var w = world();
      SDADataLayers.init(w.ctx);
      SDADataLayers.setLayer('surface_water', true);
      return { find: SDADataLayers.find('water').slice(0, 2), isOn: [
        SDADataLayers.isOn('surface_water'), SDADataLayers.isOn('hillshade'),
        SDADataLayers.isOn('nope')], get: SDADataLayers.get('nope') };
    """,
    "disable": r"""
      var w = world();
      SDADataLayers.init(w.ctx);
      SDADataLayers.setLayer('hillshade', true);
      SDADataLayers.setEnabled(false);
      return stack(w.v);
    """,
}


@pytest.fixture(scope="module")
def ran(tmp_path_factory) -> dict:
    tmp = tmp_path_factory.mktemp("datalayers")
    return run_scenarios(tmp, ["datalayers.js"], SCENARIOS, PRELUDE)


def test_catalog_entries_complete(ran):
    got = value(ran, "catalog")
    cat = got["catalog"]
    assert len(cat) >= 25
    ids = [e["id"] for e in cat]
    assert len(set(ids)) == len(ids)
    for e in cat:
        assert e["id"].replace("_", "").isalnum() and e["id"] == e["id"].lower(), e["id"]
        assert e["name"] and e["group"] in got["groups"], e["id"]
        assert e["kind"] in ("xyz", "wms", "gibs", "vector"), e["id"]
        if e["kind"] == "vector":  # drawn by static/js/backcountry.js from the server
            assert e["api"].startswith("/api/") and e.get("read") == "vector", e["id"]
        else:
            assert e["url"].startswith("https://"), e["id"]
            assert isinstance(e["maxLevel"], int) and 1 <= e["maxLevel"] <= 19, e["id"]
        assert e["kind"] != "wms" or e["layer"], e["id"]
        assert e["kind"] != "gibs" or e["layer"] in e["url"], e["id"]
        if "bounds" in e:
            w, s, east, n = e["bounds"]
            assert -180 <= w < east <= 180 and -90 <= s < n <= 90, e["id"]
        assert e["credit"] and e["about"] and e["date"], e["id"]
        assert len(e["tags"]) >= 3, e["id"]
        assert e["legendType"] in ("scale", "classes"), e["id"]
        assert e["legend"], e["id"]
        for colour, label in e["legend"]:
            assert len(colour) == 7 and colour[0] == "#", e["id"]
            int(colour[1:], 16)
            assert label, e["id"]
        assert e.get("read") in ("pixel", "query", "api", "vector", None), e["id"]
        if e.get("read") == "api":
            assert e["api"].startswith("/api/"), e["id"]
        if e.get("read") == "query":
            assert e["query"]["url"].startswith("https://") and e["query"]["fields"], e["id"]
            assert e["query"]["format"] and e["query"]["none"], e["id"]
        assert e["region"] in ("World", "United States", "Switzerland", "France"), e["id"]
    assert set(got["groups"]) == {e["group"] for e in cat}
    assert got["key"] == "sda.datalayers.v1"
    assert got["opacity"] == 0.7


def test_catalog_covers_google_earth_pro_data_layers(ran):
    ids = {e["id"] for e in value(ran, "catalog")["catalog"]}
    for want in ("population_density", "land_cover", "forest_loss", "surface_water",
                 "flood_hazard_history", "land_surface_temperature", "canopy_height",
                 "census_tracts", "hillshade"):
        assert want in ids


def test_search(ran):
    got = value(ran, "search")
    assert got["water"][0] == "surface_water"
    water = {"surface_water", "surface_water_seasonality", "surface_water_change"}
    assert water <= set(got["water"])
    assert got["people"][0] == "population_density"
    assert got["Population"][0] == "population_density"
    assert "land_surface_temperature" in got["heat"] and "urban_heat_island" in got["heat"]
    assert "forest_loss" in got["forest"] and "canopy_height" in got["forest"]
    assert got["census tract"][0] == "census_tracts"
    assert got["zip"] == ["zip_codes_us"]
    assert "flood_hazard_history" in got["flood"] and "flood_zones_us" in got["flood"]
    assert got["canopy"][0] == "canopy_height"
    assert got["hillshade"][0] == "hillshade"
    assert got["land surface temperature"][0] == "land_surface_temperature"
    assert got["_accent"] is True  # accents folded
    assert got[""] == [] and got["   "] == [] and got["zzzz nothing"] == [] and got["null"] == []
    assert got["_ranked"][0] == {"id": "surface_water", "tier": 2}


def test_layers_stack_above_basemap(ran):
    got = value(ran, "stack")
    assert got["ok"] is True
    # On top of the basemap, the label overlay and any overlay already drawn.
    assert got["before"] == ["basemap", "places", "overlay", "population_density", "surface_water"]
    assert got["after"] == ["basemap", "places", "overlay", "surface_water"]
    assert got["destroyed"] is True
    assert got["top"]["alpha"] == 0.4
    assert got["top"]["day"] == 1.0 and got["top"]["night"] == 1.0
    assert got["top"]["url"].startswith("https://storage.googleapis.com/global-surface-water/")
    assert got["top"]["max"] >= 10
    assert "JRC" in got["top"]["credit"]
    assert [a["id"] for a in got["active"]] == ["surface_water"]
    assert got["intel"][0].startswith("Data layer on: Population density (NASA SEDAC")
    assert got["renders"] >= 3
    assert got["unknown"] == [False, False, False, False]
    assert got["count"] == "1 on"


def test_us_layers_wait_for_zoom_and_wms_template(ran):
    got = value(ran, "min_level")
    assert got["flood"][0] == 13
    assert "hazards.fema.gov" in got["flood"][1]
    assert "{westProjected},{southProjected},{eastProjected},{northProjected}" in got["nlcd"]
    assert "SRS=EPSG:3857" in got["nlcd"] and "TRANSPARENT=true" in got["nlcd"]
    assert any("Draws once the view is about" in a for a in got["about"])


def test_choice_persists(ran):
    got = value(ran, "persist")
    assert got["stored"] == {"on": {"forest_loss": 0.25, "night_lights": 0.9}}
    assert [a["id"] for a in got["back"]] == ["forest_loss", "night_lights"]
    assert got["alphas"] == [0.25, 0.9]
    assert got["cleared"] == {"on": {}}
    assert got["bad"] == 0
    # Unknown ids are ignored; a bad opacity falls back to the default; values clamp.
    hostile = [(a["id"], a["opacity"]) for a in got["hostile"]]
    assert hostile == [("hillshade", 0.7), ("elevation", 1)]


def test_panel_lists_filters_and_explains(ran):
    got = value(ran, "panel")
    assert got["title"] == "Data Layers"
    assert got["all"] == len(value(ran, "catalog")["catalog"])
    assert got["groups"] == ["People", "Land and forest", "Water and flood", "Heat", "Terrain",
                             "Trails and topo maps", "Backcountry", "US boundaries"]
    assert "surface_water" in got["water"] and "population_density" not in got["water"]
    assert got["none"] == 'No layer matches "qqqq".'
    assert got["legend"] >= 3
    assert got["credit"].startswith("Source: NASA") and got["credit"].endswith(".")
    assert got["alpha"] == 0.3
    assert got["count"] == "1 on"
    assert got["afterClear"] == ["basemap", "places"]
    assert got["badges"] >= 5
    assert got["style"] is True


def test_tile_urls(ran):
    got = value(ran, "tiles")
    assert got["gibs"].endswith("/GoogleMapsCompatible_Level7/3/5/2.png")
    assert got["wms"].startswith("https://www.mrlc.gov/geoserver/mrlc_display/wms?SERVICE=WMS")
    assert "BBOX=-20037508.342789244,0,0,20037508.342789244" in got["wms"]
    # Brooklyn at level 7: tile 37, 48.
    assert [got["tile"][k] for k in ("z", "x", "y")] == [7, 37, 48]
    assert 0 <= got["tile"]["px"] <= 255 and 0 <= got["tile"]["py"] <= 255
    for t in got["edge"]:
        assert 0 <= t["x"] <= 3 and 0 <= t["y"] <= 3


def test_legend_reading(ran):
    got = value(ran, "legend")
    assert got["clear"]["none"] is True and got["clear"]["text"]
    assert got["clearWater"]["none"] is True
    assert got["near"] == {"none": False, "text": "about 500 per sq km"}
    assert got["far"] is None
    assert got["short"] is None


def test_gibs_dates(ran):
    assert value(ran, "domain") == [
        "2026-10 (monthly mean)", "2023", "2026-11-21", "2022-06 (monthly mean)", None, None, None]


def test_timed_layer_shows_its_latest_date(ran):
    got = value(ran, "timed_date")
    assert got["asked"] == [
        "https://gibs.earthdata.nasa.gov/wmts/epsg3857/best/1.0.0/MODIS_Terra_L3_Land_Surface_Temp_"
        "Monthly_Day/default/GoogleMapsCompatible_Level6/all/all.xml"]
    assert got["active"][0] == "2026-10 (monthly mean)"
    assert got["active"][1]  # the catalog's own date when GIBS does not answer
    assert got["dates"] >= 25


def test_failing_tiles_become_a_sentence(ran):
    got = value(ran, "tile_errors")
    assert got["retry"] == [False] * 7
    intel = [t for t in got["intel"] if not t.startswith("Data layer on:")]
    assert len(intel) == 2  # one sentence per layer, not one per tile
    assert intel[0].startswith("Forest loss")
    assert "too many requests (429)" in intel[0]
    assert "storage.googleapis.com" in intel[0]
    assert "did not answer" in intel[1]
    assert len(got["notes"]) == 2


def test_click_lists_active_layers_and_dates(ran):
    got = value(ran, "click_card")
    assert got["none"] is None  # no layer on, no card
    first = got["card"]
    assert first["name"] == "Data layers here" and first["type"] == "data layers"
    assert first["rows"][0] == ["LOCATION", "40.6782 N, 73.9442 W"]
    names = [r[0] for r in first["rows"][1:-1]]
    assert len(names) == 4 and names[0] == "Population density" and names[3] == "Hillshade"
    assert all(r[1] for r in first["rows"][1:-1])  # every layer shows its date
    rows = dict(got["card"]["rows"])
    assert rows["Population density"].startswith("could not read the tile (HTTP 503) | ")
    assert rows[names[1]].split(" | ")[0] != ""
    assert rows[names[2]].startswith("Census Tract 449.02")
    assert "36047044902" in rows[names[2]]
    assert rows["Hillshade"] and " | " not in rows["Hillshade"]  # nothing to read: the date alone
    assert "NASA SEDAC" in rows["SOURCES"] and "Census Bureau" in rows["SOURCES"]
    assert "geometry=-73.944200,40.678200" in got["tiger"] and "inSR=4326" in got["tiger"]
    assert got["refused"][1].startswith("the source did not answer (Invalid query)")
    assert got["quickCards"] == 2  # fast reads: one card per click, already filled in
    early = got["early"]
    assert len(early) == 1 and early[0]["rows"][1][1] == "2020"  # names and dates only
    assert got["slowCards"] == 2


def test_clicks_leave_picked_objects_and_tools_alone(ran):
    got = value(ran, "click_routing")
    assert got["made"] == 1
    assert got["picked"] is None
    assert got["measuring"] is None
    assert got["location"] == ["LOCATION", "20.0000 N, 10.0000 E"]
    assert got["destroyed"] is True


def test_find_for_the_assistant(ran):
    got = value(ran, "find")
    assert got["find"][0]["id"] == "surface_water" and got["find"][0]["on"] is True
    assert set(got["find"][0]) == {"id", "name", "group", "date", "region", "on"}
    assert got["isOn"] == [True, False, False]
    assert got["get"] is None


def test_disable_clears_layers(ran):
    assert value(ran, "disable") == ["basemap", "places"]


def test_page_wires_the_module():
    page = PAGE.read_text(encoding="utf-8")
    assert "{ global: 'SDADataLayers', mount: 'ext-datalayers' }" in page
    assert '<div id="ext-datalayers"></div>' in page
    assert '<script src="static/js/datalayers.js"></script>' in page
