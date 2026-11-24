"""Tests for the observing conditions panel (static/js/observing.js).

Runs under Node's `vm` with the DOM stub and fake Cesium from tests/globe_vm.py, plus a
fake imagery stack. The /api/observing answer fed to the page is built by
sda.observing.build_report from the 7Timer! and Open-Meteo captures in
tests/data/observing/, so the two sides agree on the shape.
"""

from __future__ import annotations

import json
from datetime import UTC, datetime
from pathlib import Path

import pytest

from sda import observing
from tests.globe_vm import JS_DIR, NODE, run_scenarios, value

MODULE = JS_DIR / "observing.js"
DATA = Path(__file__).parent / "data" / "observing"
needs_node = pytest.mark.skipif(NODE is None, reason="node is not installed")


def _report() -> dict:
    astro = observing.parse_7timer(json.loads((DATA / "7timer_astro_boulder.json").read_text()))
    clouds = observing.parse_open_meteo(
        json.loads((DATA / "openmeteo_clouds_boulder.json").read_text()))
    rep = observing.build_report(40.0, -105.27, datetime(2026, 11, 24, 7, 30, tzinfo=UTC),
                                 astro, clouds)
    rep["errors"] = {"seeing": None, "clouds": None}
    rep["sky"] = {"lat": 40.0, "lon": -105.27, **observing.describe_brightness(1258.9),
                  "attribution": observing.ATLAS_ATTRIBUTION}
    return rep


SKY = {"lat": 39.8, "lon": -104.8, **observing.describe_brightness(1258.9),
       "method": "SQM = 22.0 - 2.5 log10((A + 174) / 174)",
       "attribution": observing.ATLAS_ATTRIBUTION}
DARK = {"lat": 40.0, "lon": -105.27, "max_km": 100.0, "method": observing.FINDER_METHOD,
        "attribution": observing.ATLAS_ATTRIBUTION,
        "origin": observing.describe_brightness(1258.9),
        "pick": {**observing.describe_brightness(2.0), "lat": 40.4, "lon": -105.9,
                 "drive_s": 4380, "drive_m": 84000},
        "candidates": [], "route": [[-105.27, 40.0], [-105.6, 40.2], [-105.9, 40.4]]}

EXTRA = r"""
function UrlTemplateImageryProvider(o) {
  this.url = o.url; this.maximumLevel = o.maximumLevel; this.credit = o.credit;
  this.tilingScheme = o.tilingScheme;
}
function ImageryLayer(p) { this.imageryProvider = p; this.alpha = 1; }
function Credit(t) { this.text = t; }
function GeographicTilingScheme() { this.geographic = true; }
Cesium.UrlTemplateImageryProvider = UrlTemplateImageryProvider;
Cesium.ImageryLayer = ImageryLayer;
Cesium.Credit = Credit;
Cesium.GeographicTilingScheme = GeographicTilingScheme;
Cesium.Cartesian3.fromDegreesArray = function (a) {
  var out = [];
  for (var i = 0; i < a.length; i += 2) out.push(Cesium.Cartesian3.fromDegrees(a[i], a[i + 1], 0));
  return out; };
function Layers() { this.list = []; }
Layers.prototype.add = function (l) { this.list.push(l); return l; };
Layers.prototype.remove = function (l) { var at = this.list.indexOf(l);
  if (at >= 0) this.list.splice(at, 1); return at >= 0; };
var v = makeViewer();
v.imageryLayers = new Layers();
setCamera(v, -105.27, 40.0, 50000);
v.camera.pickEllipsoid = function () { return Cesium.Cartesian3.fromDegrees(-104.8, 39.8, 0); };
v.scene.globe.ellipsoid = {};
v.scene.pick = function () { return undefined; };
var cards = [], intel = [];
var ctx = { viewer: v, mount: new El('div'), api: '',
  addIntelItem: function (m) { intel.push(m); },
  showInfoCard: function (c) { cards.push(c); } };
function statuses() {
  return byClass(ctx.mount, 'sdaobs-status').map(function (e) { return e.textContent; });
}
function rowsOf(e) {
  var o = {}; e.properties.detail_rows.forEach(function (r) { o[r[0]] = r[1]; }); return o;
}
"""

SCENARIOS: dict[str, str] = {}


def scenario(name: str, body: str) -> None:
    assert name not in SCENARIOS
    SCENARIOS[name] = EXTRA + body


scenario("legend", r"""
var ok = SDAObserving.init(ctx);
return { ok: ok, title: byTag(ctx.mount, 'H3')[0].textContent,
  legend: byClass(ctx.mount, 'sdaobs-lrow').map(function (r) {
    return [byClass(r, 'sdaobs-chip')[0].style.background,
      byClass(r, 'sdaobs-ltext')[0].textContent]; }),
  rows: SDAObserving.legendRows(),
  credit: byClass(ctx.mount, 'sdaobs-credit')[0].textContent,
  buttons: byTag(ctx.mount, 'BUTTON').map(function (b) { return b.textContent; }),
  ds: v.dataSources.list.map(function (d) { return d.name; }) };
""")

scenario("conditions", r"""
route('/api/observing', REPORT);
SDAObserving.init(ctx);
buttonNamed(ctx.mount, 'Conditions at view centre').fire('click');
await settle();
var ents = v.dataSources.list[0].entities.values;
var table = byTag(ctx.mount, 'TABLE')[0];
return { req: REQUESTS.slice(), status: statuses()[0],
  summary: byClass(ctx.mount, 'sdaobs-summary')[0].textContent,
  n: ents.length, name: ents[0].name, type: ents[0].properties.type, rows: rowsOf(ents[0]),
  tableRows: byTag(table, 'TR').map(function (tr) { return byTag(tr, 'TH')[0].textContent; }),
  cells: byTag(byTag(table, 'TR')[0], 'TD').length,
  notes: byClass(ctx.mount, 'sdaobs-note').map(function (e) { return e.textContent; }),
  state: SDAObserving.state() };
""")

scenario("pick_spot", r"""
route('/api/observing', REPORT);
SDAObserving.init(ctx);
buttonNamed(ctx.mount, 'Pick a spot').fire('click');
var armed = SDAObserving.state().picking;
await SDAObserving._click({ position: { x: 10, y: 10 } });
await settle();
return { armed: armed, after: SDAObserving.state().picking, req: REQUESTS.slice() };
""")

scenario("light_built", r"""
route('/api/observing/light/status', { built: true, max_level: 6, cell_deg: 0.01666 });
route('/api/observing/sky', SKY);
SDAObserving.init(ctx);
byTag(ctx.mount, 'INPUT')[0].checked = true; byTag(ctx.mount, 'INPUT')[0].fire('change');
await settle();
var layer = v.imageryLayers.list[0];
var onStatus = statuses()[1];
await SDAObserving._click({ position: { x: 5, y: 5 } });
await settle();
await new Promise(function (r) { setTimeout(r, 5); });
var card = cards[0];
SDAObserving.setLight(false);
return { url: layer.imageryProvider.url,
  geo: !!(layer.imageryProvider.tilingScheme || {}).geographic,
  max: layer.imageryProvider.maximumLevel, credit: layer.imageryProvider.credit.text,
  alpha: layer.alpha, status: onStatus, card: card, after: v.imageryLayers.list.length,
  offStatus: statuses()[1] };
""")

scenario("light_unbuilt", r"""
route('/api/observing/light/status', { built: false,
  message: 'The light pollution atlas is not built.' });
route('/api/observing/sky', { lat: 1, lon: 2, error: 'The light pollution atlas is not built.',
  attribution: 'Night lights: NASA Black Marble (VIIRS), via NASA GIBS' });
SDAObserving.init(ctx);
await SDAObserving.setLight(true);
var layer = v.imageryLayers.list[0];
var card = await SDAObserving.describeAt(2, 1);
return { url: layer.imageryProvider.url, credit: layer.imageryProvider.credit.text,
  status: statuses()[1], card: card };
""")

scenario("darksky", r"""
route('/api/observing/darksky', DARK);
SDAObserving.init(ctx);
buttonNamed(ctx.mount, 'Find the darkest sky within 100 km by road').fire('click');
await settle();
var ents = v.dataSources.list[0].entities.values;
return { req: REQUESTS.slice(), status: statuses()[2],
  ents: ents.map(function (e) { return [e.name, e.properties.type]; }),
  pick: rowsOf(ents[0]), route: rowsOf(ents[1]), line: ents[1].polyline.positions.length };
""")

scenario("darksky_already_dark", r"""
route('/api/observing/darksky', { pick: null,
  note: 'You are already under the darkest sky reachable by road within 100 km.' });
SDAObserving.init(ctx);
await SDAObserving.findDark();
return { status: statuses()[2], n: v.dataSources.list[0].entities.values.length };
""")

scenario("failures", r"""
ROUTES.unshift({ prefix: '/api/observing', body: {}, status: 0 });
SDAObserving.init(ctx);
await SDAObserving.checkAt(40, -105);
await SDAObserving.setLight(true);
await SDAObserving.findDark();
return statuses();
""")

scenario("static_build", r"""
ctx.isStatic = true;
SDAObserving.init(ctx);
await SDAObserving.checkAt(40, -105);
await SDAObserving.setLight(true);
await SDAObserving.findDark();
return { s: statuses(), req: REQUESTS.length };
""")

scenario("colours", r"""
var O = SDAObserving;
return { score: [null, 0, 19, 20, 45, 70, 95].map(O.scoreColour),
  cloud: [null, 0, 100].map(O.cloudColour), idx: [null, 1, 8, 9].map(O.indexColour),
  drive: [null, 600, 4380].map(O.fmtDrive) };
""")


@pytest.fixture(scope="module")
def ran(tmp_path_factory: pytest.TempPathFactory) -> dict:
    if NODE is None:
        pytest.skip("node is not installed")
    data = ("var REPORT = " + json.dumps(_report()) + ";\nvar SKY = " + json.dumps(SKY)
            + ";\nvar DARK = " + json.dumps(DARK) + ";\n")
    return run_scenarios(tmp_path_factory.mktemp("observing"), ["observing.js"], SCENARIOS,
                         extra_prelude=data)


@needs_node
def test_legend_bortle(ran):
    r = value(ran, "legend")
    assert r["ok"] is True and r["title"] == "Observing conditions"
    assert r["ds"] == ["observing"]
    # The legend names every Bortle class, darkest first, in the server's colours and bands.
    assert [row["bortle"] for row in r["rows"]] == [b[0] for b in observing.BORTLE]
    assert [c for c, _ in r["legend"]] == [b[3] for b in observing.BORTLE]
    texts = [t for _, t in r["legend"]]
    assert texts[0] == "Bortle 1: Excellent dark-sky site, SQM 21.75+"
    assert texts[3] == "Bortle 4: Brighter rural, SQM 20.80 to 21.30"
    assert texts[-1] == "Bortle 8 to 9: City or inner-city sky, SQM below 18.00"
    for row, py in zip(r["rows"], observing.bortle_legend(), strict=True):
        assert row["title"] == py["title"]
    assert "Falchi et al. 2016" in r["credit"] and "CC BY-NC 4.0" in r["credit"]
    assert "7Timer!" in r["credit"] and "Open-Meteo" in r["credit"] and "OSRM" in r["credit"]
    assert r["buttons"] == ["Conditions at view centre", "Pick a spot",
                            "Find the darkest sky within 100 km by road"]


@needs_node
def test_conditions_table_and_spot(ran):
    r = value(ran, "conditions")
    assert r["req"] == ["/api/observing?lat=39.8000&lon=-104.8000"]
    assert r["status"] == "Conditions at 40.000 N, 105.270 W."
    assert r["summary"].startswith("Best: ") and "without the Moon" in r["summary"]
    assert "SQM 19.71, Bortle 5" in r["summary"]
    assert r["tableRows"] == ["Hour", "Score", "Cloud high", "Cloud mid", "Cloud low", "Seeing*",
                              "Transp.*", "Moon"]
    assert r["cells"] == 25
    assert any("model estimates" in n for n in r["notes"])
    assert any(n == observing.SCORE_FORMULA for n in r["notes"])
    assert r["n"] == 1 and r["name"] == "Observing conditions" and r["type"] == "observing spot"
    rows = r["rows"]
    assert rows["SEEING (ESTIMATE)"] == "1 to 1.25 arcsec"
    assert rows["TRANSPARENCY (ESTIMATE)"] == "0.4 to 0.5 mag extinction"
    assert rows["SCORE FORMULA"] == observing.SCORE_FORMULA
    assert rows["BORTLE"] == "5 (Suburban sky)"
    assert "99% lit" in rows["MOON NOW"] or "100% lit" in rows["MOON NOW"]
    assert r["state"]["steps"] == 25


@needs_node
def test_pick_spot(ran):
    r = value(ran, "pick_spot")
    assert r["armed"] is True and r["after"] is False
    assert r["req"] == ["/api/observing?lat=39.8000&lon=-104.8000"]


@needs_node
def test_light_layer_built_and_click(ran):
    r = value(ran, "light_built")
    assert r["url"] == "/api/observing/light/{z}/{x}/{y}.png"
    assert r["geo"] is True and r["max"] == 6 and r["alpha"] == 0.75
    assert "Falchi et al. 2016" in r["credit"]
    assert r["status"].startswith("Bortle class from the 2015 atlas")
    card = r["card"]
    assert card["name"] == "Night sky brightness: Bortle 5" and card["type"] == "light pollution"
    rows = dict(map(tuple, card["rows"]))
    assert rows["SQM"].startswith("19.71 mag/arcsec2")
    assert rows["FALCHI LEVEL"].startswith("red")
    assert r["after"] == 0 and r["offStatus"] == "Off."


@needs_node
def test_light_layer_falls_back_to_black_marble(ran):
    r = value(ran, "light_unbuilt")
    assert "VIIRS_Black_Marble" in r["url"]
    assert "Black Marble" in r["credit"]
    assert r["status"] == "The light pollution atlas is not built."
    rows = dict(map(tuple, r["card"]["rows"]))
    assert "not sky brightness" in rows["SHOWING"]
    assert r["card"]["name"] == "Night lights"


@needs_node
def test_dark_sky_finder_draws_clickable_site_and_route(ran):
    r = value(ran, "darksky")
    assert r["req"] == ["/api/observing/darksky?lat=39.8000&lon=-104.8000"]
    assert r["ents"] == [["Darkest sky by road: Bortle 1", "dark-sky site"],
                         ["Drive to the dark-sky site", "route"]]
    assert r["pick"]["DRIVE"] == "1 h 13 min, 84 km by road"
    assert r["pick"]["BORTLE"] == "1 (Excellent dark-sky site)"
    assert r["route"]["DRIVE"] == "1 h 13 min, 84 km by road"
    assert r["line"] == 3
    assert r["status"].startswith("Darkest by road: SQM 21.99, Bortle 1, 1 h 13 min")
    d = value(ran, "darksky_already_dark")
    assert d["status"].startswith("You are already under the darkest sky") and d["n"] == 0


@needs_node
def test_failures_are_sentences(ran):
    s = value(ran, "failures")
    assert s[0] == "Observing conditions did not load (offline)."
    assert s[1] == "The light pollution layer did not load (offline)."
    assert s[2] == "The dark-sky finder did not answer (offline)."


@needs_node
def test_static_build(ran):
    r = value(ran, "static_build")
    note = "Observing conditions need the app's server; the static demo has none."
    assert r["s"] == [note, note, note] and r["req"] == 0


@needs_node
def test_colours(ran):
    r = value(ran, "colours")
    assert r["score"] == ["#333333", "#5a1d1d", "#5a1d1d", "#8a5a1d", "#8a8a1d", "#2f8a2f",
                          "#1dc34a"]
    assert r["cloud"] == ["#333333", "#0b2a5a", "#d8d8d8"]
    assert r["idx"] == ["#333333", "#003d99", "#eeeeee", "#333333"]
    assert r["drive"] == ["no road time", "10 min", "1 h 13 min"]


def test_module_text_rules():
    text = MODULE.read_text(encoding="utf-8")
    assert "innerHTML" not in text
    assert "\u2014" not in text
    assert "/api/observing/light/{z}/{x}/{y}.png" in text
    html = (JS_DIR.parent.parent / "worldview.html").read_text(encoding="utf-8")
    assert "{ global: 'SDAObserving', mount: 'ext-observing' }" in html
    assert '<div id="ext-observing"></div>' in html
    assert '<script src="static/js/observing.js"></script>' in html
