# ruff: noqa: E501  (embedded JavaScript)
"""The credit line names what is drawn, and only that (static/js/credits.js).

The strip used to keep a line written per basemap: on STREETS it said "Esri, Maxar" while
the automatic buildings were up, and it named OpenStreetMap buildings before any had
loaded. Cesium's own box, with the ion and Google logos, was hidden by a style rule.
"""

from __future__ import annotations

import re

import pytest

from tests.globe_vm import JS_DIR, NODE, run_scenarios, value

PAGE = JS_DIR.parent.parent / "worldview.html"
CSS = JS_DIR.parent / "css" / "earthui.css"
pytestmark = pytest.mark.skipif(NODE is None, reason="node is not installed")

PRELUDE = r"""
var BODY = document.body;
var box = new El('div'); box.id = 'basemap-credit'; document.body.appendChild(box);
Cesium.Ion = { defaultAccessToken: undefined };
Object.defineProperty(globalThis, "Cs", { get: function () { return window.SDACredits; } });
Cesium.CesiumTerrainProvider = function () {};
window.setInterval = function () { return 1; }; window.clearInterval = function () {};
var ALL = { west: -Math.PI, east: Math.PI, south: -1.4844, north: 1.4844 };
var CAP = { west: -Math.PI, east: Math.PI, south: 1.4844, north: 1.5708 };
// Cesium's default for a layer that was not cut is the whole globe.
function layer(text, extra) {
  return Object.assign({ show: true, alpha: 1, rectangle: { west: -4, east: 4, south: -2, north: 2 },
    imageryProvider: { credit: { html: text }, rectangle: ALL } }, extra || {});
}
function tile(level, south, north) { return { level: level, rectangle: { west: 0, east: 0.1, south: south || 0.2, north: north || 0.3 } }; }
function globe(layers, tiles, tp) {
  return { imageryLayers: { length: layers.length, get: function (i) { return layers[i]; } },
    terrainProvider: tp === undefined ? { credit: { html: 'Sources: Vantor, USGS and the GIS User Community' } } : tp,
    scene: { globe: { show: true, _surface: { _tilesToRender: tiles } } } };
}
function earth() { return [layer('NASA Blue Marble, GIBS'), layer('NASA caps', { imageryProvider: { credit: { html: 'NASA caps' }, rectangle: CAP } }),
  layer('Esri, Maxar, Earthstar Geographics', { _minimumTerrainLevel: 7 })]; }
function say(v) { Cs.start(Cesium, v); return box.textContent; }
"""

SCENARIOS = {
    "earth": r"""
  return { far: say(globe(earth(), [tile(3), tile(4)], null)), near: say(globe(earth(), [tile(12), tile(14)], null)),
    mixed: say(globe(earth(), [tile(5), tile(9)], null)), pole: say(globe(earth(), [tile(8, 1.4, 1.55)], null)) };
""",
    "each": r"""
  return [['Esri, HERE, Garmin', 'x'], ['Esri', 'Esri transportation']].map(function (names) {
    return say(globe([layer(names[0]), layer('off', { show: false }), layer('clear', { alpha: 0 }),
      names[1] === 'x' ? layer(names[0]) : layer(names[1])], [tile(12)], null)); });
""",
    "buildings": r"""
  var v = globe([layer('Esri streets')], [tile(15)], null), out = [say(v)];
  Cs.set('buildings', 'Buildings', 'OpenStreetMap contributors (ODbL)'); out.push(box.textContent);
  Cs.set('buildings', 'Buildings', ''); out.push(box.textContent);
  return out;
""",
    "terrain": r"""
  var v = globe([layer('Esri')], [tile(9)]); say(v);
  var full = Cs.list()[1].full; v.scene.globe.show = false;
  return [box.textContent, full, say(v)];
""",
    "logos": r"""
  var v = globe([layer('Esri')], [tile(9)]), out = [];
  function on() { Cs.update(); return BODY.has('sda-logos'); }
  say(v); out.push(on());
  Cs.need('google', true); out.push(on()); Cs.need('google', false); out.push(on());
  Cesium.Ion.defaultAccessToken = 'set'; out.push(on());
  return out;
""",
    "barred": r"""
  var v = globe([layer('Esri')], [tile(9)]), out = []; say(v);
  function both() { return [!!Cs.barred('ai'), !!Cs.barred('export'), BODY.has('sda-google')]; }
  out.push(both());
  Cs.need('google', true); out.push(both()); Cs.need('google', false);
  v.terrainProvider = new Cesium.CesiumTerrainProvider(); out.push(both());
  return out;
""",
    "the_last_frame": r"""
  var v = globe([layer('Esri')], [tile(9)]), out = [];
  v.scene.postRender = new Event(); v.scene.requestRender = function () {};
  say(v);
  function both() { return [!!Cs.barred('ai'), !!Cs.barred('export'), BODY.has('sda-google')]; }
  Cs.need('google', true); Cs.need('google', false); out.push(both());
  v.scene.postRender.raiseEvent(); out.push(both());
  return out;
""",
    "no_private_api": r"""
  var v = globe([layer('<a href="x">Esri &amp; co</a>')], null, null);
  v.scene.globe._surface = undefined; return say(v);
""",
}


@pytest.fixture(scope="module")
def ran(tmp_path_factory: pytest.TempPathFactory) -> dict:
    return run_scenarios(tmp_path_factory.mktemp("cr"), ["credits.js"], SCENARIOS, PRELUDE)


def test_the_line_names_the_imagery_on_screen_and_no_other(ran: dict) -> None:
    r = value(ran, "earth")
    assert r["far"] == "Imagery: NASA Blue Marble, GIBS"
    assert r["near"] == "Imagery: Esri, Maxar, Earthstar Geographics"
    assert r["mixed"] == "Imagery: NASA Blue Marble, GIBS; Esri, Maxar, Earthstar Geographics"
    assert "NASA caps" in r["pole"] and "NASA Blue Marble" in r["pole"]


def test_every_basemap_is_named_from_its_own_layers(ran: dict) -> None:
    assert value(ran, "each") == ["Imagery: Esri, HERE, Garmin", "Imagery: Esri; Esri transportation"]
    page = PAGE.read_text(encoding="utf-8")
    block = page[page.index("function blueMarble()"):page.index("var DEFAULT_BASEMAP")]
    for call in re.findall(r"(?:gibsImagery|esriTiles)\(([^\n]*)\)", block):
        assert call.count("'") >= 4 or "credit" in call, call  # no imagery without a credit
    assert "new Cesium.Credit(credit)" in page


def test_buildings_are_credited_while_drawn_only(ran: dict) -> None:
    plain = "Imagery: Esri streets"
    assert value(ran, "buildings") == [
        plain, plain + ". Buildings: OpenStreetMap contributors (ODbL)", plain]


def test_terrain_is_credited_while_the_ground_is_drawn(ran: dict) -> None:
    line, full, hidden = value(ran, "terrain")
    assert line == "Imagery: Esri. Terrain: Esri" and "Vantor, USGS" in full and hidden == ""


def test_the_cesium_and_google_logos_show_when_their_data_does(ran: dict) -> None:
    assert value(ran, "logos") == [False, True, False, True]
    page = PAGE.read_text(encoding="utf-8")
    assert ".cesium-widget-credits { display: none" not in page
    assert "creditContainer: $('cesium-credits')" in page
    assert "body.sda-logos #cesium-credits { display: block; }" in page


def test_without_cesium_s_tile_list_every_shown_layer_is_named(ran: dict) -> None:
    assert value(ran, "no_private_api") == "Imagery: Esri & co"


def test_a_phone_shows_the_credit() -> None:
    css = CSS.read_text(encoding="utf-8")
    phone = css[css.index("@media (max-width: 700px)"):]
    assert not re.search(r"\.eu-credit\s*\{[^}]*display:\s*none", css)
    assert re.search(r"\.eu-strip \.eu-credit \{[^}]*flex: 1 1 100%", phone)
    assert "text-overflow: ellipsis" not in css[css.index(".eu-strip .eu-credit"):][:400]


def test_google_is_not_sent_or_saved_and_ion_terrain_is_not_sent(ran: dict) -> None:
    none, google, ion = value(ran, "barred")
    assert none == [False, False, False] and google == [True, True, True]
    assert ion == [True, False, False]
    page = PAGE.read_text(encoding="utf-8")
    assert "@media print { body.sda-google #cesiumContainer { display: none !important; } }" in page


def test_no_standing_names_beside_google_s_tiles() -> None:
    # OpenStreetMap names next to them would be a non-Google map with Google's content.
    src = (JS_DIR / "buildings3d.js").read_text(encoding="utf-8")
    block = src[src.index("function creditGoogle(on)"):][:800]
    assert "names.refresh()" in block
    labels = (JS_DIR / "placelabels.js").read_text(encoding="utf-8")
    assert "!scene.globe.show" in labels


def test_the_frame_google_was_in_stays_barred_until_the_next_is_drawn(ran):
    assert value(ran, "the_last_frame") == [[True, True, True], [False, False, False]]
