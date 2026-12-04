"""Tests for the globe's map styles (static/js/reflayers.js).

Roads, borders and place names over the imagery, in Google Earth's three styles.
The JavaScript runs under Node's `vm` with the DOM stub and fake Cesium from
tests/globe_vm.py and a stub imagery layer collection that keeps Cesium's
add(layer, index) / remove(layer, destroy) semantics, so the tests see the
layer stack the page would hand to Cesium. Nothing touches the network.
"""

from __future__ import annotations

from pathlib import Path

import pytest

from tests.globe_vm import NODE, run_scenarios, value

PAGE = Path(__file__).resolve().parent.parent / "src" / "sda" / "templates" / "worldview.html"

pytestmark = pytest.mark.skipif(NODE is None, reason="node is not installed")

PRELUDE = r"""
Cesium.UrlTemplateImageryProvider = function (opts) { this.opts = opts; };
Cesium.Credit = function (text) { this.text = text; };
Cesium.ImageryLayer = function (provider) {
  this.provider = provider; this.dayAlpha = 1.0; this.nightAlpha = 1.0; this.destroyed = false;
};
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

// A named stand-in layer: the basemap, or a data overlay added on top of it.
function named(tag) {
  var l = new Cesium.ImageryLayer({ opts: { url: tag } }); l.tag = tag; return l;
}
function tagOf(layer) {
  if (layer.tag) return layer.tag;
  var url = layer.provider.opts.url;
  if (url.indexOf('World_Boundaries_and_Places') >= 0) return 'places';
  if (url.indexOf('World_Transportation') >= 0) return 'roads';
  return url;
}
function stack(v) { return v.imageryLayers.list.map(tagOf); }

var INTEL = [];
function world(basemapName) {
  var v = makeViewer();
  v.imageryLayers = new Layers();
  var base = named('basemap');
  v.imageryLayers.add(base, 0);
  SDARefLayers.basemapChanged(basemapName || 'hires', [base]);
  var mount = new El('div');
  document.body.appendChild(mount);
  var ctx = { viewer: v, mount: mount, addIntelItem: function (t) { INTEL.push(t); } };
  return { v: v, base: base, mount: mount, ctx: ctx };
}
function styleButtons(mount) {
  return byTag(mount, 'BUTTON').filter(function (b) { return b.getAttribute('data-mapstyle'); });
}
"""

SCENARIOS = {
    "presets": r"""
      var out = {};
      ['clean', 'exploration', 'everything'].forEach(function (n) {
        var p = SDARefLayers.preset(n); out[n] = [p.places, p.roads];
      });
      return out;
    """,
    "hostile_preset": r"""
      return ['constructor', '__proto__', 'toString', '', 'nope'].map(function (n) {
        var p = SDARefLayers.preset(n); return [p.places, p.roads];
      });
    """,
    "urls": r"""return SDARefLayers.URLS;""",
    "order": r"""
      var w = world('hires');
      SDARefLayers.init(w.ctx);
      // A data overlay (radar, dated NASA imagery) added after the page started.
      w.v.imageryLayers.add(named('overlay'));
      SDARefLayers.setStyle('everything');
      return stack(w.v);
    """,
    "order_after_basemap_swap": r"""
      var w = world('hires');
      SDARefLayers.init(w.ctx);
      SDARefLayers.setStyle('everything');
      w.v.imageryLayers.add(named('overlay'));
      // setBasemap(): remove the old basemap layers, insert the new ones from index 0.
      w.v.imageryLayers.remove(w.base, true);
      var a = named('basemap'), b = named('basemap-close-up');
      w.v.imageryLayers.add(a, 0); w.v.imageryLayers.add(b, 1);
      SDARefLayers.basemapChanged('earth', [a, b]);
      return stack(w.v);
    """,
    "above_night_lights": r"""
      var w = world('hires');
      var lights = named('night-lights'); lights.dayAlpha = 0.0;
      w.v.imageryLayers.add(lights, 1);
      w.v.imageryLayers.add(named('overlay'));
      SDARefLayers.init(w.ctx);
      SDARefLayers.setStyle('everything');
      return stack(w.v);
    """,
    "default_and_clean": r"""
      var w = world('hires');
      SDARefLayers.init(w.ctx);
      var first = { style: SDARefLayers.style(), stack: stack(w.v) };
      var placesLayer = w.v.imageryLayers.get(1);
      SDARefLayers.setStyle('clean');
      return { first: first, clean: stack(w.v), destroyed: placesLayer.destroyed,
        credit: w.mount.textContent.indexOf('Esri') >= 0 };
    """,
    "own_labels_basemap": r"""
      var w = world('hires');
      SDARefLayers.init(w.ctx);
      SDARefLayers.setStyle('everything');
      var hybridBase = named('basemap');
      w.v.imageryLayers.remove(w.base, true);
      w.v.imageryLayers.add(hybridBase, 0);
      SDARefLayers.basemapChanged('hybrid', [hybridBase]);
      var onHybrid = { stack: stack(w.v), note: w.mount.textContent };
      SDARefLayers.basemapChanged('hires', [hybridBase]);
      return { hybrid: onHybrid, back: stack(w.v) };
    """,
    "buttons": r"""
      var w = world('hires');
      SDARefLayers.init(w.ctx);
      var btns = styleButtons(w.mount);
      var labels = btns.map(function (b) { return b.textContent; });
      btns[2].fire('click');
      var active = btns.filter(function (b) { return b.has('active'); })
        .map(function (b) { return b.textContent; });
      return { labels: labels, active: active, stack: stack(w.v),
        credit: w.mount.textContent.indexOf('OpenStreetMap contributors') >= 0,
        intel: INTEL.slice() };
    """,
    "stored": r"""
      var w = world('hires');
      SDARefLayers.init(w.ctx);
      styleButtons(w.mount)[2].fire('click');
      // Reload: a new viewer and panel, the module started again from storage.
      var w2 = world('hires');
      SDARefLayers.init(w2.ctx);
      if (stack(w2.v).join() !== 'basemap,roads,places') return 'not drawn: ' + stack(w2.v);
      return SDARefLayers.style();
    """,
    "hidden_names": r"""
      var w = world('hires');
      SDARefLayers.init(w.ctx);
      window.SDAPlaceLabels = { CREDIT: 'Names: OpenFreeMap' };
      var layer = function () { return w.v.imageryLayers.list.filter(function (l) {
        return l._sdaRef === 'places'; })[0]; };
      SDARefLayers.hidePlaces(true);
      var a = [layer().show, SDARefLayers.drawn().places, SDARefLayers.labelsWanted(),
        w.mount.textContent.indexOf('OpenFreeMap') >= 0];
      SDARefLayers.setStyle('everything');   // a style change keeps them hidden
      var b = layer().show;
      SDARefLayers.hidePlaces(false);
      var c = [layer().show, w.mount.textContent.indexOf('OpenFreeMap') >= 0];
      SDARefLayers.setStyle('clean');
      return { a: a, b: b, c: c, clean: SDARefLayers.labelsWanted() };
    """,
    "bad_store": r"""
      STORE['sda.reflayers.v1'] = '{not json';
      var w = world('hires');
      SDARefLayers.init(w.ctx);
      var a = SDARefLayers.style();
      STORE['sda.reflayers.v1'] = JSON.stringify({ style: 'constructor' });
      SDARefLayers.init(world('hires').ctx);
      return [a, SDARefLayers.style()];
    """,
    "credits": r"""
      var w = world('hires');
      SDARefLayers.init(w.ctx);
      SDARefLayers.setStyle('everything');
      return w.v.imageryLayers.list.slice(1).map(function (l) {
        return [l.provider.opts.credit.text, l.provider.opts.maximumLevel, l.nightAlpha];
      });
    """,
}


@pytest.fixture(scope="module")
def ran(tmp_path_factory) -> dict:
    tmp = tmp_path_factory.mktemp("reflayers")
    return run_scenarios(tmp, ["reflayers.js"], SCENARIOS, PRELUDE)


def test_presets(ran):
    assert value(ran, "presets") == {
        "clean": [False, False],
        "exploration": [True, False],
        "everything": [True, True],
    }


def test_unknown_style_is_clean(ran):
    assert value(ran, "hostile_preset") == [[False, False]] * 5


def test_urls_are_esri_reference_services(ran):
    assert value(ran, "urls") == {
        "places": "https://services.arcgisonline.com/ArcGIS/rest/services/Reference/"
        "World_Boundaries_and_Places/MapServer/tile/{z}/{y}/{x}",
        "roads": "https://services.arcgisonline.com/ArcGIS/rest/services/Reference/"
        "World_Transportation/MapServer/tile/{z}/{y}/{x}",
    }


def test_layers_sit_above_basemap_below_overlays(ran):
    # Roads under place names (Esri's own hybrid order), so a road never crosses out a name.
    assert value(ran, "order") == ["basemap", "roads", "places", "overlay"]


def test_basemap_swap_keeps_the_order(ran):
    assert value(ran, "order_after_basemap_swap") == [
        "basemap", "basemap-close-up", "roads", "places", "overlay"]


def test_labels_sit_above_night_lights(ran):
    assert value(ran, "above_night_lights") == [
        "basemap", "night-lights", "roads", "places", "overlay"]


def test_default_is_exploration_and_clean_drops_layers(ran):
    got = value(ran, "default_and_clean")
    assert got["first"] == {"style": "exploration", "stack": ["basemap", "places"]}
    assert got["clean"] == ["basemap"]
    assert got["destroyed"] is True
    assert got["credit"] is False


def test_basemap_with_own_labels_gets_none(ran):
    got = value(ran, "own_labels_basemap")
    assert got["hybrid"]["stack"] == ["basemap"]
    assert "draws its own names and roads" in got["hybrid"]["note"]
    assert got["back"] == ["basemap", "roads", "places"]


def test_menu_buttons_and_credit(ran):
    got = value(ran, "buttons")
    assert got["labels"] == ["CLEAN", "EXPLORATION", "EVERYTHING"]
    assert got["active"] == ["EVERYTHING"]
    assert got["stack"] == ["basemap", "roads", "places"]
    assert got["credit"] is True
    assert got["intel"] == ["Map style: EVERYTHING"]


def test_flat_names_step_aside_for_standing_ones(ran):
    r = value(ran, "hidden_names")
    assert r["a"] == [False, True, True, True] and r["b"] is False
    assert r["c"] == [True, False] and r["clean"] is False


def test_choice_survives_reload(ran):
    assert value(ran, "stored") == "everything"


def test_bad_store_falls_back_to_default(ran):
    assert value(ran, "bad_store") == ["exploration", "exploration"]


def test_layers_carry_esri_credit(ran):
    got = value(ran, "credits")
    assert [c[0].startswith("Esri, HERE, Garmin") for c in got] == [True, True]
    assert all(c[1] == 19 and c[2] == 1.0 for c in got)


def test_page_wires_the_module():
    page = PAGE.read_text(encoding="utf-8")
    assert "{ global: 'SDARefLayers', mount: 'ext-reflayers' }" in page
    assert '<div id="ext-reflayers"></div>' in page
    assert '<script src="static/js/reflayers.js"></script>' in page
    assert "SDARefLayers.basemapChanged(name, basemapLayers)" in page
