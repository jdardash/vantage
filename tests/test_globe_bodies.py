"""Tests for the Moon and Mars globe module (static/js/bodies.js).

The JavaScript runs under Node's `vm` with the DOM stub and vector fake Cesium from
tests/globe_vm.py, plus a fake Viewer, imagery provider and ellipsoid below; nothing
touches the network.

Landing coordinates, planetocentric with east longitude positive (the frame of the NASA
Trek mosaics), as checked in step 1 of plan task G12 on 2026-11-23:

- Apollo 11 to 17: the plan's values, which match the LRO-derived positions listed in
  Wikipedia's "List of landings on extraterrestrial bodies".
- Viking 1: NASA NSSDCA 1975-075C gives 22.27 N, 312.05 E planetocentric, and HiRISE
  PSP_001521_2025 (the image the lander was found in) is centred at 22.273 N, 312.054 E.
  Wikipedia's 22.697 N, 48.222 W sits 25 km outside that image, so NASA's value is used.
- Viking 2: NSSDCA 1975-083C, 47.6673 N, 134.2809 E; HiRISE PSP_001501_2280 (the lander
  image) is centred at 47.673 N, 134.300 E.
- Pathfinder: 19.13 N, 33.22 W; HiRISE PSP_001890_1995 (the lander image) is centred at
  19.086 N, 326.763 E. NSSDCA's older 19.33 N, 33.55 W predates the current Mars frame.
- Spirit: NSSDCA 2003-027A, 14.572 S, 175.478 E (14.5718 S, 175.4785 E).
- Opportunity: NSSDCA 2003-032A, 1.946 S, 354.473 E IAU 2000 (1.9462 S, 5.5266 W).
- Curiosity: 4.5895 S, 137.4417 E (NASA JPL, Bradbury Landing).
- Perseverance: 18.4447 N, 77.4508 E (NASA JPL, Octavia E. Butler Landing).
- InSight: 4.502384 N, 135.623447 E (Golombek et al. 2020, Earth and Space Science,
  located on HiRISE); NASA's 4.5 N, 135.9 E was the pre-landing ellipse centre.
- Zhurong: 25.066 N, 109.925 E (CNSA); HiRISE ESP_069665_2055, the lander and rover
  image, is centred at 25.102 N, 109.914 E.
"""

from __future__ import annotations

import pytest

from tests.globe_vm import NODE, run_scenarios, value

pytestmark = pytest.mark.skipif(NODE is None, reason="node is not installed")

MARS_SITES = {
    "Viking 1": [22.27, -47.95],
    "Viking 2": [47.6673, 134.2809],
    "Mars Pathfinder": [19.13, -33.22],
    "Spirit": [-14.5718, 175.4785],
    "Opportunity": [-1.9462, -5.5266],
    "Curiosity": [-4.5895, 137.4417],
    "InSight": [4.5024, 135.6234],
    "Perseverance": [18.4447, 77.4508],
    "Zhurong": [25.066, 109.925],
}

APOLLO = {
    "Apollo 11": [0.67408, 23.47297],
    "Apollo 12": [-3.01239, -23.42157],
    "Apollo 14": [-3.6453, -17.47136],
    "Apollo 15": [26.13222, 3.63386],
    "Apollo 16": [-8.97301, 15.50019],
    "Apollo 17": [20.1908, 30.77168],
}

PRELUDE = r"""
var FROM_DEGREES_ELL = [];
var _fromDeg = Cesium.Cartesian3.fromDegrees;
Cesium.Cartesian3.fromDegrees = function (lon, lat, h, ell) {
  FROM_DEGREES_ELL.push(ell ? ell.radii : null);
  return _fromDeg(lon, lat, h);
};
function Ellipsoid(x, y, z) { this.radii = [x, y, z]; this.maximumRadius = Math.max(x, y, z); }
Ellipsoid.prototype.cartesianToCartographic = function (p) {
  return Cesium.Cartographic.fromCartesian(p);
};
Ellipsoid.WGS84 = new Ellipsoid(6378137, 6378137, 6356752.3142);
Ellipsoid.default = Ellipsoid.WGS84;
Cesium.Ellipsoid = Ellipsoid;
Cesium.GeographicTilingScheme = function (o) { this.ellipsoid = o && o.ellipsoid; };
var PROVIDERS = [];
Cesium.UrlTemplateImageryProvider = function (o) { this.opts = o; this.url = o.url;
  this.errorEvent = new Event(); PROVIDERS.push(this); };
Cesium.ImageryLayer = function (p) { this.imageryProvider = p; };
Cesium.Globe = function (ell) { this.ellipsoid = ell; this.tileLoadProgressEvent = new Event(); };
Cesium.SkyAtmosphere = function (ell) { this.ellipsoid = ell; this.show = true; };
Cesium.LabelStyle = { FILL: 0, OUTLINE: 1, FILL_AND_OUTLINE: 2 };
Cesium.VerticalOrigin = { BOTTOM: 1, CENTER: 0, TOP: -1 };
Cesium.NearFarScalar = function (a, b, c, d) { this.v = [a, b, c, d]; };
Cesium.ScreenSpaceEventType = { LEFT_CLICK: 'click', MOUSE_MOVE: 'move' };
var HANDLERS = [];
Cesium.ScreenSpaceEventHandler = function (canvas) { this.actions = {}; HANDLERS.push(this); };
Cesium.ScreenSpaceEventHandler.prototype.setInputAction = function (fn, t) {
  this.actions[t] = fn; };
var VIEWERS = [];
var PICK = null;          // what scene.pick answers
var SURFACE = null;       // what camera.pickEllipsoid answers
Cesium.Viewer = function (container, opts) {
  var v = makeViewer();
  v.container = container; v.opts = opts;
  v.scene.globe = opts.globe;
  v.scene.pick = function () { return PICK; };
  v.camera.pickEllipsoid = function () { return SURFACE; };
  v.scene.skyAtmosphere = opts.skyAtmosphere;
  VIEWERS.push(v);
  return v;
};
function mk(id, tag) { var e = new El(tag || 'div'); e.id = id; document.body.appendChild(e);
  return e; }
['site-list', 'card', 'card-rows', 'card-name', 'card-type', 'status', 'readout', 'body-title']
  .forEach(function (id) { mk(id); });
['sw-earth', 'sw-moon', 'sw-mars'].forEach(function (id) { mk(id, 'a'); });
mk('card-close', 'button');
var LOCATION_SEARCH = '';
this.location = { search: '' };
"""


def _scenarios() -> dict[str, str]:
    return {
        "radii": """
            return { moon: SDABodies.config('moon').radii, mars: SDABodies.config('mars').radii };
        """,
        "apollo11": """
            var s = SDABodies.config('moon').sites.filter(function (x) {
              return x.name === 'Apollo 11'; })[0];
            return [s.lat, s.lon];
        """,
        "unknown": "return [SDABodies.config('venus'), SDABodies.config(''), "
                   "SDABodies.config(null)];",
        "case": "return SDABodies.config(' Mars ').radii;",
        "imagery": """
            return { moon: SDABodies.config('moon').imagery,
                     mars: SDABodies.config('mars').imagery,
                     levels: [SDABodies.config('moon').maxLevel,
                              SDABodies.config('mars').maxLevel] };
        """,
        "copy": """
            var a = SDABodies.config('moon'); a.radii[0] = 1; a.sites.length = 0;
            var b = SDABodies.config('moon');
            return [b.radii[0], b.sites.length > 0];
        """,
        "sites": """
            var out = {};
            ['moon', 'mars'].forEach(function (n) {
              out[n] = SDABodies.config(n).sites.map(function (s) {
                return { name: s.name, lat: s.lat, lon: s.lon, type: s.type,
                         note: s.note, rows: SDABodies.siteRows(s) };
              });
            });
            return out;
        """,
        "entities": """
            var v = makeViewer();
            var before = FROM_DEGREES_ELL.length;
            var ds = SDABodies.addSites(v, 'mars');
            var e = ds.entities.values;
            var types = e.map(function (x) { return x.properties.type; });
            var s = e.filter(function (x) { return x.name === 'Viking 1'; })[0];
            return { added: v.dataSources.list.length,
                     count: e.length,
                     sites: SDABodies.config('mars').sites.length,
                     lastFeature: types.lastIndexOf('Named feature'),
                     firstSite: types.indexOf('Landing site'),
                     first: { name: s.name, type: s.properties.type,
                              rows: s.properties.detail_rows,
                              label: s.label.text },
                     ell: FROM_DEGREES_ELL.slice(before, before + 3) };
        """,
        "card": """
            var v = makeViewer();
            var ds = SDABodies.addSites(v, 'moon');
            var e = ds.entities.values.filter(function (x) { return x.name === 'Apollo 11'; })[0];
            // a real Cesium Entity wraps properties in a bag of getValue() properties
            var bagged = { name: 'Apollo 17', properties: {
              type: { getValue: function () { return 'Landing site'; } },
              detail_rows: { getValue: function () { return [['LANDED', '1972-12-11']]; } } } };
            return [SDABodies.card(e), SDABodies.card(bagged), SDABodies.card(null),
                    SDABodies.card({ name: 'x' })];
        """,
        "latlon": """
            return [SDABodies.fmtLatLon(0.67408, 23.47297),
                    SDABodies.fmtLatLon(-4.5895, -137.4417),
                    SDABodies.fmtLatLon(-3.01239, -23.42157, 2)];
        """,
        "tile_status": """
            return [SDABodies.tileStatus('moon', 0), SDABodies.tileStatus('moon', 2),
                    SDABodies.tileStatus('mars', 3), SDABodies.tileStatus('mars', 40)];
        """,
        "start_moon": """
            var app = SDABodies.start('moon');
            var v = VIEWERS[0];
            return { ellDefault: Cesium.Ellipsoid.default.radii,
                     viewerEll: v.opts.ellipsoid.radii,
                     globeEll: v.opts.globe.ellipsoid.radii,
                     url: v.opts.baseLayer.imageryProvider.url,
                     maxLevel: v.opts.baseLayer.imageryProvider.opts.maximumLevel,
                     tiling: v.opts.baseLayer.imageryProvider.opts.tilingScheme.ellipsoid.radii,
                     sky: v.opts.skyAtmosphere === false,
                     moonShown: v.scene.moon.show,
                     lighting: v.scene.globe.enableLighting,
                     title: document.getElementById('body-title').textContent,
                     active: [document.getElementById('sw-moon').className,
                              document.getElementById('sw-mars').className],
                     list: byTag(document.getElementById('site-list'), 'BUTTON').length,
                     sites: SDABodies.config('moon').sites.length,
                     camera: !!v.camera.view };
        """,
        "start_mars_sky": """
            SDABodies.start('mars');
            var v = VIEWERS[0];
            return { sky: !!v.opts.skyAtmosphere,
                     skyEll: v.opts.skyAtmosphere && v.opts.skyAtmosphere.ellipsoid.radii };
        """,
        "start_unknown": """
            return [SDABodies.start('venus'), VIEWERS.length,
                    document.getElementById('status').textContent];
        """,
        "click_site": """
            var app = SDABodies.start('mars');
            var e = app.dataSource.entities.values.filter(function (x) {
              return x.name === 'Curiosity'; })[0];
            PICK = { id: e };
            HANDLERS[0].actions.click({ position: { x: 1, y: 2 } });
            return { hidden: document.getElementById('card').className,
                     name: document.getElementById('card-name').textContent,
                     type: document.getElementById('card-type').textContent,
                     rows: document.getElementById('card-rows').textContent };
        """,
        "click_surface": """
            var app = SDABodies.start('moon');
            PICK = null;
            SURFACE = Cesium.Cartesian3.fromDegrees(23.4, 0.7, 0);
            HANDLERS[0].actions.click({ position: { x: 1, y: 2 } });
            return { name: document.getElementById('card-name').textContent,
                     type: document.getElementById('card-type').textContent,
                     rows: document.getElementById('card-rows').textContent };
        """,
        "click_space": """
            var app = SDABodies.start('moon');
            app.showCard({ name: 'Apollo 11', type: 'Landing site', rows: [] });
            PICK = null; SURFACE = undefined;
            HANDLERS[0].actions.click({ position: { x: 1, y: 2 } });
            return document.getElementById('card').className;
        """,
        "list_click": """
            var app = SDABodies.start('moon');
            var b = byTag(document.getElementById('site-list'), 'BUTTON').filter(function (x) {
              return x.textContent.indexOf('Apollo 15') === 0; })[0];
            b.fire('click');
            return { name: document.getElementById('card-name').textContent,
                     flown: !!VIEWERS[0].camera.flown };
        """,
        "tile_failures": """
            var app = SDABodies.start('mars');
            var p = PROVIDERS[0];
            for (var i = 0; i < 5; i++) p.errorEvent.raiseEvent({ timesRetried: 0 });
            return document.getElementById('status').textContent;
        """,
        "readout": """
            var app = SDABodies.start('mars');
            SURFACE = Cesium.Cartesian3.fromDegrees(137.44, -4.59, 0);
            HANDLERS[0].actions.move({ endPosition: { x: 3, y: 4 } });
            var a = document.getElementById('readout').textContent;
            SURFACE = undefined;
            HANDLERS[0].actions.move({ endPosition: { x: 3, y: 4 } });
            return [a, document.getElementById('readout').textContent];
        """,
        "deep_link": """
            window.location = { search: '?b=mars&site=perseverance' };
            SDABodies.start('mars');
            return { name: document.getElementById('card-name').textContent,
                     flown: !!VIEWERS[0].camera.flown };
        """,
        "no_innerhtml": "SDABodies.start('moon'); SDABodies.start('mars'); return true;",
    }


@pytest.fixture(scope="module")
def ran(tmp_path_factory):
    return run_scenarios(
        tmp_path_factory.mktemp("bodies"), ["bodies.js"], _scenarios(), extra_prelude=PRELUDE
    )


def test_body_configs(ran):
    assert value(ran, "radii") == {
        "moon": [1737400, 1737400, 1737400],
        "mars": [3396190, 3396190, 3376200],
    }
    assert value(ran, "apollo11") == [0.67408, 23.47297]


def test_unknown_body_has_no_config(ran):
    assert value(ran, "unknown") == [None, None, None]
    assert value(ran, "case") == [3396190, 3396190, 3376200]


def test_imagery_is_nasa_trek_at_its_published_depth(ran):
    got = value(ran, "imagery")
    assert got["moon"].startswith("https://trek.nasa.gov/tiles/Moon/EQ/LRO_WAC_Mosaic_Global")
    assert got["mars"].startswith("https://trek.nasa.gov/tiles/Mars/EQ/Mars_Viking_MDIM21")
    assert got["moon"].endswith("/{z}/{y}/{x}.jpg") and got["mars"].endswith("/{z}/{y}/{x}.jpg")
    assert got["levels"] == [8, 7]


def test_config_hands_out_a_copy(ran):
    assert value(ran, "copy") == [1737400, True]


def test_apollo_sites_match_the_plan(ran):
    moon = {s["name"]: s for s in value(ran, "sites")["moon"]}
    for name, (lat, lon) in APOLLO.items():
        assert [moon[name]["lat"], moon[name]["lon"]] == [lat, lon], name
        assert moon[name]["type"] == "Landing site"


def test_mars_sites_match_the_checked_coordinates(ran):
    mars = {s["name"]: s for s in value(ran, "sites")["mars"]}
    for name, (lat, lon) in MARS_SITES.items():
        assert [mars[name]["lat"], mars[name]["lon"]] == [lat, lon], name
        assert mars[name]["type"] == "Landing site"


def test_every_site_says_what_it_is(ran):
    for body, sites in value(ran, "sites").items():
        names = [s["name"] for s in sites]
        assert len(names) == len(set(names)), body
        for s in sites:
            assert s["type"] in ("Landing site", "Named feature"), s["name"]
            assert -90 <= s["lat"] <= 90 and -180 <= s["lon"] <= 180, s["name"]
            assert s["note"], s["name"]
            labels = [r[0] for r in s["rows"]]
            assert "LAT / LON" in labels and "SOURCE" in labels, s["name"]
            assert all(r[1] not in (None, "") for r in s["rows"]), s["name"]


def test_sites_are_named_entities_on_the_body_ellipsoid(ran):
    got = value(ran, "entities")
    assert got["added"] == 1 and got["count"] == got["sites"]
    assert got["first"]["type"] == "Landing site"
    assert got["first"]["label"] == got["first"]["name"]
    assert got["first"]["rows"][0] == ["LAT / LON", "22.27 N, 47.95 W"]
    # landing sites are added after the features, so their points draw on top
    assert got["lastFeature"] < got["firstSite"]
    # every position is placed on Mars, never on the Earth's ellipsoid
    assert got["ell"] == [[3396190, 3396190, 3376200]] * 3


def test_card_reads_plain_and_bagged_properties(ran):
    plain, bagged, none, bare = value(ran, "card")
    assert plain["name"] == "Apollo 11" and plain["type"] == "Landing site"
    assert plain["rows"][0] == ["LAT / LON", "0.67408 N, 23.47297 E"]
    assert bagged == {"name": "Apollo 17", "type": "Landing site",
                      "rows": [["LANDED", "1972-12-11"]]}
    assert none is None and bare is None


def test_lat_lon_format(ran):
    assert value(ran, "latlon") == [
        "0.67408 N, 23.47297 E", "4.5895 S, 137.4417 W", "3.01 S, 23.42 W"]


def test_tile_failure_is_a_sentence(ran):
    ok, few, some, many = value(ran, "tile_status")
    assert ok == "" and few == ""
    assert "NASA Mars Trek" in some and "3" in some and "landing sites" in some
    assert "40" in many


def test_start_builds_the_moon(ran):
    got = value(ran, "start_moon")
    moon = [1737400, 1737400, 1737400]
    assert got["ellDefault"] == moon and got["viewerEll"] == moon and got["globeEll"] == moon
    assert got["tiling"] == moon
    assert got["url"].startswith("https://trek.nasa.gov/tiles/Moon/")
    assert got["maxLevel"] == 8
    assert got["sky"] is True  # no air on the Moon
    assert got["moonShown"] is False and got["lighting"] is False
    assert got["title"] == "THE MOON"
    assert "active" in got["active"][0] and "active" not in got["active"][1]
    assert got["list"] == got["sites"]
    assert got["camera"] is True


def test_start_gives_mars_a_thin_sky(ran):
    got = value(ran, "start_mars_sky")
    assert got["sky"] is True and got["skyEll"] == [3396190, 3396190, 3376200]


def test_start_refuses_an_unknown_body_with_a_sentence(ran):
    app, viewers, status = value(ran, "start_unknown")
    assert app is None and viewers == 0
    assert "venus" in status and "Moon" in status and "Mars" in status


def test_clicking_a_site_opens_its_card(ran):
    got = value(ran, "click_site")
    assert "hidden" not in got["hidden"]
    assert got["name"] == "Curiosity" and got["type"] == "Landing site"
    assert "4.5895 S, 137.4417 E" in got["rows"] and "Gale" in got["rows"]


def test_clicking_bare_ground_says_where_and_what_is_near(ran):
    got = value(ran, "click_surface")
    assert got["type"] == "Surface point"
    assert "Moon" in got["name"]
    assert "Apollo 11" in got["rows"] and "km" in got["rows"]
    assert "NASA Moon Trek" in got["rows"]


def test_clicking_empty_space_closes_the_card(ran):
    assert "hidden" in value(ran, "click_space")


def test_site_list_flies_and_opens_the_card(ran):
    got = value(ran, "list_click")
    assert got == {"name": "Apollo 15", "flown": True}


def test_failed_tiles_become_a_sentence_on_screen(ran):
    status = value(ran, "tile_failures")
    assert "NASA Mars Trek" in status and "5" in status


def test_cursor_readout(ran):
    on, off = value(ran, "readout")
    assert on.startswith("4.590 S, 137.440 E")
    assert off == ""


def test_deep_link_opens_a_site(ran):
    assert value(ran, "deep_link") == {"name": "Perseverance", "flown": True}


def test_never_uses_innerhtml(ran):
    assert value(ran, "no_innerhtml") is True
