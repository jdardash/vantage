"""Tests for the globe's marine module (static/js/marine.js) and its "Weather here"
section on the ship card (static/js/vesselcard.js, through SDAVesselCard.addSection).

The JavaScript runs under Node's `vm` with the DOM stub and fake Cesium from
tests/globe_vm.py; the API answers come from the fake fetch table, shaped like
the server's (sda/routes/marine.py). Nothing touches the network.
"""

from __future__ import annotations

from pathlib import Path

import pytest

from tests.globe_vm import NODE, run_scenarios, value

ROOT = Path(__file__).resolve().parent.parent
PAGE = ROOT / "src" / "sda" / "templates" / "worldview.html"

pytestmark = pytest.mark.skipif(NODE is None, reason="node is not installed")

PRELUDE = r"""
Cesium.HeightReference = { NONE: 0, CLAMP_TO_GROUND: 1 };
Cesium.Cartesian3.fromDegreesArray = function (flat) {
  var out = [];
  for (var i = 0; i + 1 < flat.length; i += 2) {
    out.push(Cesium.Cartesian3.fromDegrees(flat[i], flat[i + 1], 0));
  }
  return out;
};
Cesium.Rectangle = { fromDegrees: function (w, s, e, n) { return { w: w, s: s, e: e, n: n }; } };
Cesium.PolylineArrowMaterialProperty = function (c) { this.arrow = true; this.color = c; };
Cesium.PolylineDashMaterialProperty = function (o) { this.dash = true; this.color = o.color; };
Cesium.Credit = function (t) { this.text = t; };
Cesium.UrlTemplateImageryProvider = function (o) { this.opts = o; this.kind = 'url'; };
Cesium.WebMapServiceImageryProvider = function (o) { this.opts = o; this.kind = 'wms'; };
Cesium.ImageryLayer = function (p, o) { this.provider = p; this.opts = o; this.show = true;
  this.alpha = 1; };
function Layers() { this.list = []; }
Layers.prototype.add = function (l) { this.list.push(l); return l; };
Layers.prototype.remove = function (l) { var at = this.list.indexOf(l);
  if (at >= 0) this.list.splice(at, 1); return at >= 0; };
var v = makeViewer();
v.imageryLayers = new Layers();
var D = Math.PI / 180;
var VIEW_RECT = { west: -124 * D, south: 36 * D, east: -121 * D, north: 39 * D };
v.camera.computeViewRectangle = function () { return VIEW_RECT; };
var mount = new El('div');
document.body.appendChild(mount);
var CARDS = [];
var ctx = { viewer: v, mount: mount, api: '', isStatic: false,
  showInfoCard: function (c) { CARDS.push(c); }, addIntelItem: function () {},
  simNow: function () { return new Date(Date.UTC(2026, 10, 24, 1, 0)); } };
var NAV = 'Not for navigation. These are model forecasts; Open-Meteo says its marine data ' +
  'is not suitable for coastal navigation and that accuracy near coasts is limited. Use ' +
  'official charts, tide tables and notices to mariners.';
var T = ['2026-11-24T00:00Z', '2026-11-24T03:00Z', '2026-11-24T06:00Z'];
var GRID = { times: T, step_deg: 1, cols: 3, rows: 3, step_hours: 3, land: 1, error: null,
  not_for_navigation: NAV, points: [
    { lat: 37.5, lon: -123.5, h: [1.2, 2.6, 7.0], hd: [270, 280, 290], sst: [14, 14.2, 14.4],
      cur: [0.4, 0.5, 0.0], cd: [180, 190, 200] },
    { lat: 36.5, lon: -122.5, h: [null, 0.3, 0.4], hd: [null, 260, 260], sst: [15, 15, 15],
      cur: [1.5, null, 0.2], cd: [90, null, 95] } ] };
var POINT = { lat: 37.5, lon: -123.5, times: T, error: null, not_for_navigation: NAV,
  series: { wave_m: [1.2, 2.6, 7.0], wave_dir: [270, 280, 290], wave_s: [11, 12, 13],
    swell_m: [1.0, 2.0, 5.0], swell_dir: [285, 285, 290], swell_s: [9, 10, 11],
    sst_c: [14, 14.2, 14.4], current_kn: [0.4, 0.5, 0.1], current_dir: [180, 190, 200],
    sea_level_m: [0.4, 0.9, 0.2], wind_kn: [11, 22, 30], wind_dir: [90, 200, 220],
    gust_kn: [12, 28, 41] },
  tide_extremes: [{ t: '2026-11-24T03:12Z', h_m: 0.93, type: 'H' },
    { t: '2026-11-24T09:40Z', h_m: -0.21, type: 'L' }],
  tide_note: 'Model sea level from Open-Meteo, not a station tide table.',
  model_cell: { lat: 37.49, lon: -123.5 }, credit: ['Marine forecast: Open-Meteo.com'] };
var STATIONS = { count: 2, truncated: false, error: null, note: 'n', stations: [
  { id: '9414290', name: 'SAN FRANCISCO (Golden Gate), CA', lat: 37.8063, lon: -122.4659,
    source: 'NOAA CO-OPS', kind: 'harmonic' },
  { id: 'chs-07735', name: 'Vancouver', lat: 49.2867, lon: -123.1105, source: 'CHS',
    kind: 'harmonic' } ] };
var TIDE = { station: '9414290', name: 'SAN FRANCISCO (Golden Gate), CA', source: 'NOAA CO-OPS',
  datum: 'MLLW (mean lower low water)', kind: 'harmonic', error: null, note: 'Predicted.',
  credit: 'Tide predictions: NOAA CO-OPS (public domain)',
  next: { t: '2026-11-24T07:31Z', h_m: 1.47, type: 'H' },
  events: [{ t: '2026-11-24T00:18Z', h_m: -0.34, type: 'L' },
    { t: '2026-11-24T07:31Z', h_m: 1.47, type: 'H' }] };
var PACIFIC = { not_for_navigation: NAV,
  seamarks: { in: true, tiles: 'https://tiles.openseamap.org/seamark/{z}/{x}/{y}.png' },
  enc: { in: true, wms: 'https://gis.charttools.noaa.gov/x/WMSServer', layers: '0,1,2',
    boxes: [[-130, 23, -64, 50]], sentence: null },
  density: { in: false, wms: 'https://ows.emodnet-humanactivities.eu/wms',
    layer: 'vesseldensity_allavg', time: '2023-01-01T00:00:00Z', year: 2023,
    unit: 'hours per square kilometre per month, all ship types', box: [-35, 24, 46, 82],
    sentence: 'EMODnet vessel density covers European waters only, and this view is outside ' +
      'them, so its outline is drawn instead.' } };
var SAMPLE = { cells: [{ south: 37, west: -123, north: 38, east: -122, reports: 30, ships: 4,
  ship_hours: 2.5 }], ships: 4, reports: 30, window_hours: 12,
  label: "Vantage's own sample, not global density", note: 'Own sample note.', message: null };
route('/api/marine/grid', GRID);
route('/api/marine/point', POINT);
route('/api/tides/stations', STATIONS);
route('/api/tides/9414290', TIDE);
route('/api/marine/charts', PACIFIC);
route('/api/marine/density/sample', SAMPLE);
function ds(key) {
  return v.dataSources.list.filter(function (d) { return d.name === 'sda-marine-' + key; })[0];
}
function ents(key) { return ds(key).entities.values; }
"""

SCENARIOS: dict[str, str] = {}


def scenario(name: str, body: str) -> None:
    assert name not in SCENARIOS
    SCENARIOS[name] = body


@pytest.fixture(scope="module")
def ran(tmp_path_factory) -> dict:
    return run_scenarios(tmp_path_factory.mktemp("marine"), ["vesselcard.js", "marine.js"],
                         SCENARIOS, extra_prelude=PRELUDE)


scenario("helpers", r"""
var M = SDAMarine;
return {
  compass: [M.compass(0), M.compass(359), M.compass(22.5), M.compass(270), M.compass(292),
    M.compass(null)],
  waves: [M.waveColour(0), M.waveColour(14), M.waveColour(99), M.waveColour(null),
    M.waveColour(2.5)],
  sst: [M.sstColour(-5), M.sstColour(40)],
  summary: M.wxSummary({ wind_kn: 21.6, wind_dir: 200, gust_kn: 28, wave_m: 3.92, wave_dir: 270,
    wave_s: 12.2, swell_m: 3.34, swell_dir: 271, swell_s: 8.95 }),
  land: M.wxSummary({ sea: false, wind_kn: 5, wind_dir: 0 }),
  q: M.alongQuery([{ lat: 37.8, lon: -122.6, t: 1795478400000 }])
};
""")


def test_helpers(ran):
    r = value(ran, "helpers")
    assert r["compass"] == ["N", "N", "NNE", "W", "WNW", ""]
    assert r["waves"][0] == "#2c7bb6" and r["waves"][1] == "#d7191c"
    assert r["waves"][2] == "#d7191c" and r["waves"][3] is None
    assert r["waves"][4] == "#90eb9d"
    assert r["sst"] == ["#313695", "#a50026"]
    assert r["summary"] == ("wind 22 kn from SSW, gusts 28; waves 3.9 m from W, 12 s; "
                            "swell 3.3 m from W, 9 s")
    assert "no wave model here" in r["land"]
    assert r["q"] == "37.800,-122.600,1795478400"


scenario("panel", r"""
SDAMarine.init(ctx);
var boxes = byTag(mount, 'INPUT').filter(function (b) { return b.type === 'checkbox'; });
return { n: boxes.length, text: mount.textContent, title: byTag(mount, 'H3')[0].textContent };
""")


def test_panel_lists_every_layer_with_credits(ran):
    r = value(ran, "panel")
    assert r["n"] == 8
    assert r["title"] == "Marine: waves, tides, charts"
    for needle in ("Wave height", "Tide stations", "OpenSeaMap", "NOAA", "EMODnet",
                   "own sample", "Not for navigation.", "Open-Meteo.com (CC BY 4.0)",
                   "CC BY-SA 2.0", "public domain", "Cogea"):
        assert needle in r["text"], needle


scenario("waves", r"""
SDAMarine.init(ctx);
await SDAMarine.setLayer('waves', true);
await settle();
var cells = ents('cells');
var first = cells[0];
var colours0 = cells.map(function (e) { return e.rectangle.material.css; });
SDAMarine.setStep(2);
var colours2 = ents('cells').map(function (e) { return e.rectangle.material.css; });
var st = SDAMarine.state();
return { n: cells.length, type: first.properties.type, bg: !!first.sdaBackground,
  rows: first.properties.detail_rows, colours0: colours0, colours2: colours2,
  rect: first.rectangle.coordinates, note: st.status.waves.text, step: st.step,
  pick: typeof first.sdaPick, asked: REQUESTS.filter(function (u) {
    return u.indexOf('/api/marine/grid') === 0; })[0] };
""")


def test_wave_cells_drawn_and_restepped(ran):
    r = value(ran, "waves")
    # The sim clock reads 01:00, so the nearest step is 00:00, where the second point has
    # no wave height: one cell, never a cell coloured from a missing value.
    assert r["n"] == 1
    assert r["type"] == "wave forecast" and r["bg"] is True and r["pick"] == "function"
    assert ["Not for navigation", r["rows"][-1][1]] == r["rows"][-1]
    assert r["rows"][-1][1].startswith("Not for navigation.")
    assert r["rect"] == {"w": -124, "s": 37, "e": -123, "n": 38}
    assert r["colours0"] == ["#00c9bd"]  # 1.2 m
    assert r["colours2"] == ["#f7bf49", "#099dc6"]  # 7.0 m and 0.4 m at 06:00
    assert r["step"] == 2
    assert "2 sea cells of 1" in r["note"] and "1 land cells left out" in r["note"]
    assert r["asked"].startswith("/api/marine/grid?south=36.000&west=-124.000&north=39.000")


scenario("currents_and_pick", r"""
SDAMarine.init(ctx);
await SDAMarine.setLayer('currents', true);
await settle();
var arrows = ents('currents');
await arrows[0].sdaPick();
await settle();
var card = CARDS[CARDS.length - 1];
return { n: arrows.length, arrow: !!arrows[0].polyline.material.arrow,
  type: arrows[0].properties.type, cells: ents('cells').length, card: card,
  cards: CARDS.length };
""")


def test_current_arrows_and_point_card(ran):
    r = value(ran, "currents_and_pick")
    assert r["n"] == 2 and r["arrow"] is True and r["type"] == "ocean current"
    assert r["cells"] == 0  # currents alone colour no cells
    rows = dict((k, v) for k, v in r["card"]["rows"])
    assert r["card"]["type"] == "marine forecast"
    assert rows["Valid"] == "Tue 24 Nov 00:00 UTC"
    assert rows["Wind"] == "11 kn from E"
    assert rows["Waves"] == "1.2 m from W, 11 s"
    assert rows["Current"] == "0.4 kn towards S"
    assert rows["High water (model)"] == "Tue 24 Nov 03:12 UTC, 0.93 m"
    assert rows["Highest waves, 7 days"] == "7.0 m on Tue 24 Nov 06:00 UTC"
    assert rows["Not for navigation"].startswith("Not for navigation.")
    assert r["cards"] == 2  # a loading card first, then the full one


scenario("tides", r"""
SDAMarine.init(ctx);
await SDAMarine.setLayer('tides', true);
await settle();
var st = ents('tides');
await st[0].sdaPick();
await settle();
var card = CARDS[CARDS.length - 1];
VIEW_RECT = { west: -150 * D, south: 10 * D, east: -100 * D, north: 50 * D };
await SDAMarine.refresh('tides');
return { n: st.length, type: st[0].properties.type, card: card,
  wide: SDAMarine.state().status.tides.text, after: ents('tides').length };
""")


def test_tide_stations_and_table(ran):
    r = value(ran, "tides")
    assert r["n"] == 2 and r["type"] == "tide station"
    assert r["card"]["name"] == "SAN FRANCISCO (Golden Gate), CA tides"
    rows = r["card"]["rows"]
    assert ["Next", "High Tue 24 Nov 07:31 UTC, 1.47 m"] in rows
    assert ["Low", "Tue 24 Nov 00:18 UTC, -0.34 m"] in rows
    assert ["Datum", "MLLW (mean lower low water)"] in rows
    assert r["wide"].startswith("Zoom in to a coast")
    assert r["after"] == 0


scenario("charts", r"""
SDAMarine.init(ctx);
await SDAMarine.setLayer('density', true);
await SDAMarine.setLayer('seamarks', true);
await SDAMarine.setLayer('enc', true);
await settle();
var st = SDAMarine.state();
var layers = v.imageryLayers.list.map(function (l) {
  return { kind: l.provider.kind, show: l.show, url: l.provider.opts.url,
    layers: l.provider.opts.layers, time: (l.provider.opts.parameters || {}).time };
});
var outline = ents('outlines');
var r1 = { layers: layers, densityNote: st.status.density.text, encNote: st.status.enc.text,
  outlines: outline.length, outlineType: outline[0] && outline[0].properties.type,
  outlineDash: !!(outline[0] && outline[0].polyline.material.dash) };
await SDAMarine.setLayer('density', false);
r1.afterOff = v.imageryLayers.list.length;
r1.outlinesOff = ents('outlines').length;
return r1;
""")


def test_density_outside_europe_draws_outline(ran):
    r = value(ran, "charts")
    kinds = {(x["kind"], x["url"]): x for x in r["layers"]}
    dens = kinds[("wms", "https://ows.emodnet-humanactivities.eu/wms")]
    assert dens["show"] is False and dens["layers"] == "vesseldensity_allavg"
    assert dens["time"] == "2023-01-01T00:00:00Z"
    assert kinds[("url", "https://tiles.openseamap.org/seamark/{z}/{x}/{y}.png")]["show"] is True
    assert kinds[("wms", "https://gis.charttools.noaa.gov/x/WMSServer")]["show"] is True
    assert r["densityNote"].startswith("EMODnet vessel density covers European waters only")
    assert r["encNote"] == "NOAA ENC chart display, US waters."
    assert r["outlines"] == 1 and r["outlineType"] == "coverage outline" and r["outlineDash"]
    assert r["afterOff"] == 2 and r["outlinesOff"] == 0


scenario("sample", r"""
SDAMarine.init(ctx);
await SDAMarine.setLayer('sample', true);
await settle();
var c = ents('sample')[0];
return { n: ents('sample').length, name: c.name, type: c.properties.type,
  rows: c.properties.detail_rows, note: SDAMarine.state().status.sample.text };
""")


def test_own_sample_is_labelled(ran):
    r = value(ran, "sample")
    assert r["n"] == 1 and r["type"] == "own density sample"
    assert ["What this is", "Vantage's own sample, not global density"] in r["rows"]
    assert "Vantage's own sample, not global density" in r["note"]


scenario("static", r"""
ctx.isStatic = true;
SDAMarine.init(ctx);
await SDAMarine.setLayer('waves', true);
return { asked: REQUESTS.length, note: SDAMarine.state().status.waves.text,
  section: SDAMarine.weatherSection({ position: { lat: 1, lon: 1 } }) };
""")


def test_static_build_asks_nothing(ran):
    r = value(ran, "static")
    assert r["asked"] == 0 and "static demo" in r["note"] and r["section"] == []


scenario("track_points", r"""
var M = SDAMarine;
var now = Date.UTC(2026, 10, 24, 0, 0);
var routeShip = { position: { lat: 37.8, lon: -122.6, sog_kn: 12, cog_deg: 240 },
  eta: { eta_estimate: '2026-11-26T00:00Z', hours: 48,
    route: [[-122.6, 37.8], [-122.6, 33.8], [-118.2, 33.7]] } };
var a = M.trackPoints(routeShip, now);
var b = M.trackPoints({ position: { lat: 0, lon: 0, sog_kn: 10, cog_deg: 90 } }, now);
var c = M.trackPoints({ position: { lat: 10, lon: 10, sog_kn: 0.2 } }, now);
var d = M.trackPoints({ position: null }, now);
return { a: a, b: b, c: c, d: d };
""")


def test_track_points(ran):
    r = value(ran, "track_points")
    a = r["a"]
    assert a["how"] == "route"
    assert [p["label"] for p in a["points"]] == [
        "Now at the ship", "+6 h on the estimated route", "+12 h on the estimated route",
        "+24 h on the estimated route", "At the destination (estimated arrival)"]
    # 6 h of 48 h is an eighth of the way: on the first, southbound leg
    assert a["points"][1]["lon"] == pytest.approx(-122.6, abs=1e-6)
    assert 36.5 < a["points"][1]["lat"] < 37.8
    assert a["points"][-1]["lat"] == 33.7 and a["points"][-1]["lon"] == -118.2
    b = r["b"]
    assert b["how"] == "course" and len(b["points"]) == 5
    # 10 kn east for 6 h from 0,0 is 60 nm, one degree of longitude
    assert b["points"][2]["lon"] == pytest.approx(1.0, abs=0.01)
    assert b["points"][2]["lat"] == pytest.approx(0.0, abs=1e-6)
    assert r["c"]["how"] == "here" and r["c"]["points"][1]["label"] == "Here in 6 h"
    assert r["d"] == {"how": "none", "points": []}


scenario("vessel_card", r"""
SDAMarine.init(ctx);
var names = SDAVesselCard.SECTIONS.map(function (s) { return s.name; });
var now = Date.now();
var ALONG = { error: null, not_for_navigation: NAV, points: [
  { lat: 37.8, lon: -122.6, t: 'x', sea: true, wind_kn: 11, wind_dir: 81, gust_kn: 11.1,
    wave_m: 1.3, wave_dir: 263, wave_s: 10.95, swell_m: 1.0, swell_dir: 287, swell_s: 8.85 },
  { lat: 36.2, lon: -122.7, t: 'y', sea: true, wind_kn: 19.9, wind_dir: 209, gust_kn: 22.2,
    wave_m: 3.92, wave_dir: 270, wave_s: 12.2, swell_m: 3.34, swell_dir: 271, swell_s: 8.95 } ] };
route('/api/marine/along', ALONG);
var d = { mmsi: '366999000', name: 'TEST SHIP', found: true,
  position: { lat: 37.8, lon: -122.6, sog_kn: 12, cog_deg: 180 },
  eta: { eta_estimate: new Date(now + 10 * 3600000).toISOString(), hours: 10,
    route: [[-122.6, 37.8], [-122.6, 36.0]] } };
var card = new El('div');
document.body.appendChild(card);
SDAVesselCard.render(card, SDAVesselCard.rows(d));
var before = card.textContent;
await settle();
await new Promise(function (r) { setTimeout(r, 120); });
var lines = all(card).filter(function (n) { return n.tagName === 'DIV' && n._text; })
  .map(function (n) { return n._text; });
var asked = REQUESTS.filter(function (u) { return u.indexOf('/api/marine/along') === 0; });
return { names: names, before: before, lines: lines, asked: asked };
""")


def test_vessel_card_weather_here(ran):
    r = value(ran, "vessel_card")
    names = r["names"]
    assert names.index("weather") == names.index("eta") + 1
    assert "Weather here (model forecast, not for navigation)" in r["before"]
    assert "Loading wind, waves and swell..." in r["before"]
    assert len(r["asked"]) == 1
    # now, +6 h on the 10 h route, and the destination
    assert r["asked"][0].count("%3B") == 2
    lines = r["lines"]
    assert "Now at the ship: wind 11 kn from E; waves 1.3 m from W, 11 s; swell 1.0 m from WNW, "\
        "9 s" in lines
    est = [x for x in lines if x.startswith("ESTIMATE +6 h on the estimated route (36.20N")]
    assert est and "wind 20 kn from SSW" in est[0]
    assert any(x.startswith("Not for navigation.") for x in lines)
    assert not any("Loading wind" in x for x in lines)


def test_page_wires_the_module():
    html = PAGE.read_text(encoding="utf-8")
    assert "{ global: 'SDAMarine', mount: 'ext-marine' }" in html
    assert '<div id="ext-marine"></div>' in html
    # after vesselcard.js, so the ship card section registers at load
    assert html.index('static/js/marine.js') > html.index('static/js/vesselcard.js')


scenario("charts_whole_globe", r"""
VIEW_RECT = undefined;  // the whole globe is on screen: Cesium gives no rectangle
v.camera.positionCartographic = { longitude: -160 * D, latitude: 0, height: 2.0e7 };
SDAMarine.init(ctx);
await SDAMarine.setLayer('density', true);
await settle();
var pacific = REQUESTS.filter(function (u) { return u.indexOf('/api/marine/charts') === 0; });
v.camera.positionCartographic = { longitude: 10 * D, latitude: 80 * D, height: 2.0e7 };
await SDAMarine.setLayer('density', false);
await SDAMarine.setLayer('density', true);
await settle();
var all = REQUESTS.filter(function (u) { return u.indexOf('/api/marine/charts') === 0; });
return { pacific: pacific[0], polar: all[all.length - 1] };
""")


def _box(url):
    from urllib.parse import parse_qs, urlparse

    q = parse_qs(urlparse(url).query)
    return {k: float(q[k][0]) for k in ("south", "west", "north", "east")}


def test_whole_globe_view_asks_only_for_the_facing_side(ran):
    """Over the Pacific, Europe's density chart is on the far side and not in view."""
    r = value(ran, "charts_whole_globe")
    b = _box(r["pacific"])
    import math

    horizon = math.degrees(math.acos(6371 / (6371 + 20000)))  # about 76.02
    assert b["south"] == pytest.approx(-horizon, abs=0.01)
    assert b["north"] == pytest.approx(horizon, abs=0.01)
    # -160 - 76 wraps to 124 E, -160 + 76 is 84 W: west > east crosses 180, and 10 E is out.
    assert b["west"] == pytest.approx(200 - horizon, abs=0.01)
    assert b["east"] == pytest.approx(-160 + horizon, abs=0.01)
    p = _box(r["polar"])
    assert (p["west"], p["east"], p["north"]) == (-180.0, 180.0, 90.0)
