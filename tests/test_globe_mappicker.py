# ruff: noqa: E501  (embedded JavaScript)
"""The map picker at the bottom left (static/js/mappicker.js), run under Node."""

from __future__ import annotations

import json
import re
import subprocess
from pathlib import Path

import pytest

from tests import globe_ux_harness as h

pytestmark = pytest.mark.skipif(h.NODE is None, reason="node is not installed")
TEMPLATES = Path(__file__).parent.parent / "src" / "sda" / "templates"
PAGE = (TEMPLATES / "worldview.html").read_text(encoding="utf-8")

SCENARIOS = {"picker": r"""
  var set = []; var opened = []; var now = 'earth';
  window.SDAEarthUI = { open: function (id) { opened.push(id); } };
  var P = window.SDAMapPicker;
  var ok = P.init({ set: function (id) { set.push(id); now = id; P.paint(id); }, current: function () { return now; } });
  var root = byClass(document.body, 'mk-root')[0];
  var btn = byClass(root, 'mk-btn')[0];
  var tiles = byClass(root, 'mk-tile');
  function on() { return tiles.filter(function (t) { return t.getAttribute('aria-pressed') === 'true'; }).map(function (t) { return t.children[1].textContent; }); }
  var out = { ok: ok, twice: P.init({ set: function () {} }), names: tiles.map(function (t) { return t.children[1].textContent; }),
    first: on(), shut: btn.getAttribute('aria-expanded') };
  btn.fire('click');
  out.open = [P.isOpen(), btn.getAttribute('aria-expanded'), root.has('mk-open')];
  tiles[2].fire('click');
  out.set = set; out.after = on();
  byClass(root, 'mk-more')[0].fire('click');
  out.more = [opened, P.isOpen()];
  btn.fire('click'); byClass(root, 'mk-close')[0].fire('click');
  out.closed = P.isOpen();
  out.other = ['earth', 'hires', 'hybrid', 'streets', 'topo', 'dark', 'nonsense'].map(P.other);
  out.inks = P.MAPS.filter(function (m) { return !P.INKS[m.ink]; }).length;
  out.noCanvas = P.draw(null, 'dark');
  return out;
"""}


@pytest.fixture(scope="module")
def ran(tmp_path_factory) -> h.Ran:
    return h.run(tmp_path_factory.mktemp("mappicker"), ["mappicker.js"], SCENARIOS)


def test_the_picker_shows_every_map_and_switches_to_the_one_chosen(ran):
    r = ran["picker"]
    assert r["ok"] is True and r["twice"] is False
    assert r["names"] == ["Satellite", "Hybrid", "Streets", "Terrain", "3D cities", "Hi-res",
                          "Day / night", "Night lights", "Dark"]
    assert r["first"] == ["Satellite"] and r["shut"] == "false"
    assert r["open"] == [True, "true", True]
    assert r["set"] == ["streets"] and r["after"] == ["Streets"]
    assert r["more"] == [["layers"], False] and r["closed"] is False
    assert r["other"] == ["streets"] * 3 + ["earth"] * 4
    assert r["inks"] == 0 and r["noCanvas"] is False


def test_every_basemap_of_the_page_has_a_tile_and_the_page_starts_the_picker():
    block = PAGE[PAGE.index("var BASEMAPS = {") : PAGE.index("var DEFAULT_BASEMAP")]
    maps = set(re.findall(r"^  (\w+): \{", block, re.M))
    js = (TEMPLATES / "static" / "js" / "mappicker.js").read_text(encoding="utf-8")
    assert maps == set(re.findall(r"\{ id: '(\w+)'", js))
    assert "SDAMapPicker.init({ set: setBasemap" in PAGE and "SDAMapPicker.paint(name)" in PAGE
    assert "drawImage" not in js and "http" not in js  # nobody's tiles in the pictures


def test_the_chrome_is_not_amber():
    """Amber stays for data (a quake, a warning); it is nowhere in the page's own styles."""
    amber = re.compile(r"(?:color|background|border[a-z-]*|outline|box-shadow)\s*:\s*[^;'\"}\n]*?(?:#ffb000|rgba\(255, ?176, ?0)")
    hits = [p.name for p in (TEMPLATES / "static" / "js").glob("*.js")
            if any(amber.search(line) for line in p.read_text(encoding="utf-8").split("\n"))]
    assert hits == []
    for page in ("worldview.html", "bodies.html"):
        text = (TEMPLATES / page).read_text(encoding="utf-8").lower()
        assert "#ffb000" not in text and "255,176,0" not in text and "jetbrains" not in text, page
        assert "#7a5500" not in text, page
    assert "TRACKED ENTITY" not in PAGE


@pytest.mark.skipif(h.NODE is None, reason="node is not installed")
def test_the_detail_rows_are_in_plain_words():
    start = PAGE.index("var ROW_WORDS")
    block = PAGE[start:PAGE.index("function makeInfoRow", start)]
    words = ["ALTITUDE", "VELOCITY", "REL VEL", "NORAD ID", "TYPE", "Already", "constructor"]
    out = subprocess.run(
        [h.NODE, "-e", block + f"console.log(JSON.stringify({json.dumps(words)}.map(rowWords)))"],
        capture_output=True, text=True, check=True, timeout=30).stdout
    assert json.loads(out) == ["Altitude", "Speed", "Relative speed", "NORAD number", "Type",
                               "Already", "constructor"]
