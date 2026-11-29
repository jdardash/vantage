# ruff: noqa: E501  (embedded JavaScript)
"""While Google's 3D tiles are drawn nothing of OpenStreetMap or Esri is (static/js/photorule.js).

The rule itself runs in Node against collections shaped like Cesium's (an accessor for
show on data sources and entities, a plain field on primitives). The inventory is read
from the modules: one that draws and is not in the rule's table fails here.
"""

from __future__ import annotations

import re

import pytest

from tests.globe_vm import JS_DIR, NODE, run_scenarios, value

pytestmark = pytest.mark.skipif(NODE is None, reason="node is not installed")

PRELUDE = r"""
function Shown(name) { this.name = name; this._show = true; }
Object.defineProperty(Shown.prototype, 'show', { configurable: true,
  get: function () { return this._show; }, set: function (v) { this._show = v; } });
function Coll() { this._l = []; this.dataSourceAdded = new Event(); this.collectionChanged = new Event(); }
Coll.prototype = { get: function (i) { return this._l[i]; },
  add: function (x) { this._l.push(x); this.dataSourceAdded.raiseEvent(this, x); this.collectionChanged.raiseEvent(this); return x; } };
Object.defineProperty(Coll.prototype, 'length', { get: function () { return this._l.length; } });
Object.defineProperty(Coll.prototype, 'values', { get: function () { return this._l; } });
function world() {
  var v = { dataSources: new Coll(), entities: new Coll(), dataSourceDisplay: { _primitives: { show: true }, _groundPrimitives: { show: true } },
    scene: { primitives: new Coll(), groundPrimitives: new Coll(), preUpdate: new Event(), preRender: new Event() } };
  v.scene.primitives.add(v.dataSourceDisplay._primitives);
  v.scene.groundPrimitives.add(v.dataSourceDisplay._groundPrimitives);
  return v;
}
// What Cesium reads to draw: the value behind the accessor, or the field.
function drawn(x) { return x instanceof Shown ? x._show : x.show; }
function typed(t) { var e = new Shown('e'); e.properties = { type: { getValue: function () { return t; } } }; return e; }
var R = window.SDAPhotoRule;
"""

S: dict[str, str] = {}
S["hide_and_put_back"] = r"""
var v = world();
var ds = v.dataSources.add(new Shown('places'));
var off = v.dataSources.add(new Shown('was off')); off.show = false;
var mine = v.dataSources.add(R.own(new Shown('drawings')));
var pin = v.entities.add(new Shown('pin'));
var sat = v.entities.add(typed('satellite'));
var traffic = v.entities.add(typed('simulated traffic'));
var lines = v.scene.primitives.add({ show: true });
var tiles = v.scene.primitives.add(R.own({ show: true }));
var ground = v.scene.groundPrimitives.add({ show: true });
R.start(Cesium, v);
var all = [ds, off, mine, pin, sat, traffic, lines, tiles, ground, v.dataSourceDisplay._primitives, v.dataSourceDisplay._groundPrimitives];
var before = all.map(drawn);
R.set(true);
var during = all.map(drawn);
var body = document.body.has('sda-photoreal');
R.set(false);
return [before, during, all.map(drawn), body, document.body.has('sda-photoreal'), R.held(),
  Object.prototype.hasOwnProperty.call(ds, 'show'), Object.keys(lines)];
"""
S["wishes_are_kept"] = r"""
var v = world();
var ds = v.dataSources.add(new Shown('places'));
var other = v.dataSources.add(new Shown('infra'));
var lines = v.scene.primitives.add({ show: true });
var hidden = v.scene.primitives.add({ show: false });
R.start(Cesium, v); R.set(true);
var reads = [ds.show, other.show];
other.show = false; lines.show = false; hidden.show = true; ds.show = true;
v.scene.preUpdate.raiseEvent(); v.scene.preRender.raiseEvent();
var during = [ds, other, lines, hidden].map(drawn);
R.set(false);
return [reads, during, [ds, other, lines, hidden].map(drawn)];
"""
S["what_comes_later"] = r"""
var v = world();
R.start(Cesium, v); R.set(true);
var ds = v.dataSources.add(new Shown('a search'));
var pin = v.entities.add(new Shown('pin'));
var at_once = [drawn(ds), drawn(pin)];
var route = v.scene.primitives.add({ show: true });
v.scene.preRender.raiseEvent();
var late = drawn(route);
R.set(false);
var after = [ds, pin, route].map(drawn);
var ds2 = v.dataSources.add(new Shown('later'));
v.scene.preRender.raiseEvent();
return [at_once, late, after, drawn(ds2), v.scene.preUpdate.fns.length];
"""
S["a_map_s_mark_in_one_s_own_list"] = r"""
var v = world();
var mine = v.dataSources.add(R.own(new Shown('drawings')));
var place = R.mark(new Shown('a place found by search'));
R.start(Cesium, v); R.set(true);
var late = R.mark(new Shown('another'));
var d = [drawn(mine), drawn(place), drawn(late)];
R.set(false);
return [d, drawn(place), drawn(late)];
"""
S["destroyed_meanwhile"] = r"""
var v = world();
var gone = v.scene.primitives.add({ show: true });
var stays = v.scene.primitives.add({ show: true });
R.start(Cesium, v); R.set(true);
Object.freeze(gone);
R.set(false);
return [stays.show];
"""
S["panels"] = r"""
function P() { this.a = {}; } P.prototype.setAttribute = function (k, x) { this.a[k] = x; };
var out = {};
['SDADirections', 'SDAMapsOverlays', 'SDAInfra', 'SDAPlaces', 'SDASatSearch', 'SDABuildings3D', 'constructor'].forEach(function (g) {
  var p = new P(); out[g] = [R.panel(g, p), p.a['data-map-source'] || null]; });
return out;
"""


@pytest.fixture(scope="module")
def ran(tmp_path_factory):
    return run_scenarios(tmp_path_factory.mktemp("photorule"), ["photorule.js"],
                         {k: PRELUDE + v for k, v in S.items()})


def test_everything_from_a_map_goes_and_comes_back(ran):
    before, during, after, body, body_after, held, own_show, keys = value(ran, "hide_and_put_back")
    assert before == [True, False] + [True] * 9
    assert during == [False, False, True, False, True, False, False, True, False, True, True]
    assert after == before
    assert body is True and body_after is False and held == 0
    assert own_show is False and keys == ["show"]  # nothing left behind on the things themselves


def test_what_a_module_asks_for_meanwhile_is_kept_and_not_drawn(ran):
    reads, during, after = value(ran, "wishes_are_kept")
    assert reads == [True, True]
    assert during == [False] * 4
    assert after == [True, False, False, True]


def test_what_is_added_meanwhile_is_not_drawn_either(ran):
    assert value(ran, "what_comes_later") == [[False, False], False, [True, True, True], True, 0]


def test_a_place_in_the_drawings_goes_and_the_drawings_stay(ran):
    assert value(ran, "a_map_s_mark_in_one_s_own_list") == [[True, False, False], True, True]


def test_one_that_is_gone_does_not_stop_the_rest(ran):
    assert value(ran, "destroyed_meanwhile") == [True]


def test_panels_that_list_map_content_are_marked(ran):
    got = value(ran, "panels")
    assert all(got[k] == [True, "panel"] for k in ("SDADirections", "SDAMapsOverlays", "SDAInfra", "SDAPlaces"))
    assert all(got[k] == [False, None] for k in ("SDASatSearch", "SDABuildings3D", "constructor"))


# --- the inventory -----------------------------------------------------------------------

#: Ways a module puts something in the scene, or asks for OpenStreetMap or Esri content.
DRAWS = re.compile(
    r"(?:primitives|groundPrimitives|dataSources|entities)\.add\(|imageryLayers\.add|addImageryProvider")
ASKS = re.compile(
    r"openstreetmap\.org|overpass|nominatim|photon|arcgisonline|arcgis\.com|"
    r"/api/(?:places|directions|infra|search|suggest|geocode|areasearch|cadastre|summit|backcountry|"
    r"buildings|trafficcounts|peaks|observing|offline)", re.I)

#: Talks to those services without putting an answer of theirs on screen, and why.
QUIET = {
    "iongate": "asks for the keys", "photorule": "the rule", "credits": "names who drew what",
    "agentpanel": "draws through the directions panel", "scenarios": "saves names of views",
    "recover": "reload", "tour": "flies the camera", "earthui": "the shell",
    "capture": "the picture itself", "presentation": "the picture itself",
    "styles": "shaders", "groundview": "the camera", "mappicker": "pictures drawn here",
    "flight": "the camera", "groundsnap": "moves what others drew", "panels": "the shell",
}


def sources() -> dict[str, str]:
    text = (JS_DIR / "photorule.js").read_text(encoding="utf-8")
    block = text[text.index("var SOURCES = {"):]
    return dict(re.findall(r"(\w+): '(\w+)'", block[:block.index("};")]))


def code(path) -> str:
    return re.sub(r"^\s*//.*$", "", path.read_text(encoding="utf-8"), flags=re.M)


def unlisted(modules: dict[str, str], table: dict[str, str]) -> list[str]:
    return sorted(name for name, text in modules.items()
                  if (DRAWS.search(text) or ASKS.search(text)) and name not in table and name not in QUIET)


def modules() -> dict[str, str]:
    return {p.stem: code(p) for p in JS_DIR.glob("*.js") if p.stem != "photorule"}


def test_every_module_that_draws_or_asks_is_in_the_table():
    assert unlisted(modules(), sources()) == []


def test_a_new_module_without_it_fails():
    new = dict(modules(), newmap="viewer.dataSources.add(ds); fetch('/api/places?x=1');")
    assert unlisted(new, sources()) == ["newmap"]


def test_a_module_that_draws_from_a_map_claims_nothing_as_its_own():
    """own() keeps something on screen beside Google: only for what comes from no map."""
    table = sources()
    claims = {name for name, text in modules().items() if "SDAPhotoRule.own(" in text}
    assert claims and all(table[name] in ("own", "mixed", "city") for name in claims), claims
    assert set(table.values()) <= {"map", "own", "mixed", "city"}


#: Put something on the body that is not a card of the map's, and what it is.
FLOATS = {"directions": "the link a GPX file is saved through", "importer": "the table of the person's own file"}


def floating(modules: dict[str, str], table: dict[str, str]) -> list[str]:
    return sorted(name for name, text in modules.items()
                  if table.get(name) == "map" and re.search(r"(?:doc|document)\.body\.appendChild\(", text)
                  and "SDAPhotoRule.card" not in text and "rule.card(" not in text and name not in FLOATS)


def test_a_card_or_strip_of_the_map_s_outside_the_panels_says_so():
    assert floating(modules(), sources()) == []
    new = dict(modules(), newmap="doc.body.appendChild(card);")
    assert floating(new, dict(sources(), newmap="map")) == ["newmap"]
