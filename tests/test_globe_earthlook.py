"""The default look of the globe: a clean planet on first open, with a real sky.

The share-link `l=` key still decides the layers when it is present; that is
applyShareState's own code and is covered by test_globe_hooks.py.
"""

from __future__ import annotations

import json
import re
import subprocess
from pathlib import Path

import pytest

from tests.globe_vm import JS_DIR, NODE

REPO = Path(__file__).resolve().parent.parent
PAGE = REPO / "src" / "sda" / "templates" / "worldview.html"
STARMAP = JS_DIR.parent / "data" / "starmap"
OFF_AT_START = ("satellites", "orbitviz", "conjunctions")


@pytest.fixture(scope="module")
def html() -> str:
    return PAGE.read_text(encoding="utf-8")


@pytest.mark.parametrize("layer", OFF_AT_START)
def test_the_planet_opens_without_the_space_layers(html: str, layer: str) -> None:
    state = html[html.index("var layerState = {") :]
    state = state[: state.index("};")]
    assert re.search(rf"\b{layer}: true", state) is None
    box = re.search(rf'<input type="checkbox" id="layer-{layer}"[^>]*>', html)
    if box:
        assert "checked" not in box.group(0)


@pytest.mark.parametrize("face", ["px", "mx", "py", "my", "pz", "mz"])
def test_star_map_faces_are_jpegs_of_a_sane_size(face: str) -> None:
    data = (STARMAP / f"{face}.jpg").read_bytes()
    assert data[:3] == b"\xff\xd8\xff"
    # Speckle does not compress: with the photographic grain these were 314 to 379 kB each.
    assert 20_000 < len(data) < 160_000


def test_star_map_is_credited() -> None:
    text = (REPO / "THIRD_PARTY.md").read_text(encoding="utf-8")
    assert "svs.gsfc.nasa.gov/4851" in text and "Gaia DR2" in text


def test_the_server_will_serve_a_jpeg() -> None:
    from sda.routes.worldview import STATIC_CONTENT_TYPES

    assert STATIC_CONTENT_TYPES[".jpg"] == "image/jpeg"


def page_function(html: str, name: str) -> str:
    """One top-level function of the page, up to its closing brace in column one."""
    found = re.search(rf"^function {name}\(.*?^}}", html, re.MULTILINE | re.DOTALL)
    assert found, f"{name} is not in the page"
    return found.group(0)


def node(code: str) -> dict:
    out = subprocess.run(
        [NODE, "-"], input=code, capture_output=True, text=True, timeout=60, check=False
    )
    assert out.returncode == 0, out.stderr
    return json.loads(out.stdout)


@pytest.mark.skipif(NODE is None, reason="node is not installed")
def test_hidden_satellites_are_refreshed_slowly_and_faster_when_something_uses_them(
    html: str,
) -> None:
    consts = "\n".join(re.findall(r"^var SAT_OFF_\w+ = \d+;$", html, re.MULTILINE))
    out = node(
        "var window = {}; var satEngine = {selectedId: null}; var roster = [];"
        "var camState = {mode: 'free'};" + consts + page_function(html, "satOffGapMs") + """
        var idle = satOffGapMs();
        satEngine.selectedId = 25544; var picked = satOffGapMs(); satEngine.selectedId = null;
        roster.push({}); var listed = satOffGapMs(); roster.pop();
        camState.mode = 'orbit'; var orbiting = satOffGapMs(); camState.mode = 'free';
        console.log(JSON.stringify(
          {idle: idle, picked: picked, listed: listed, orbiting: orbiting}));
        """
    )
    assert out == {"idle": 20000, "picked": 1000, "listed": 1000, "orbiting": 1000}


def test_the_planet_shows_before_the_catalog_loads(html: str) -> None:
    start = html.index("async function init()")
    body = html[start:html.index("\n}", start)]
    # Only a share link, which names objects, waits for the catalog.
    assert "if (fromLink) await startSatLayer();" in body
    order = [body.index(s) for s in (
        "startIonGate()", "SDAPresent.whenSettled(3500)", "settled.then(startSatLayer)",
        "applyShareState()", "initExtensions()", "settled.then(hideLoading)")]
    assert order == sorted(order)


def test_a_view_mode_changes_only_its_own_class(html: str) -> None:
    # Setting className dropped earth-ui, so a share link with a mode opened in the old look.
    assert "document.body.className =" not in html
    assert "bodyClass.add('mode-' + mode)" in html


SKY = r"""
const made = [], first = { show: true };
const scene = { skyBox: first };
globalThis.Cesium = { Resource: { fetchImage: function () {
  return input.fails ? Promise.reject(new Error('x'))
    : Promise.resolve({ width: 8, height: 8 }); } },
  SkyBox: function (o) { this.sources = o.sources; } };
globalThis.document = { createElement: function () {
  const g = { drawImage: function () { made.push(this.filter); } };
  if (input.filters) g.filter = 'none';
  return { getContext: function () { return g; }, canvas: true }; } };
applyStarMap(scene);
const before = first.show;
await new Promise(function (r) { setTimeout(r, 5); });
return { before: before, after: scene.skyBox === first ? first.show : 'ours', made: made,
  canvas: scene.skyBox.sources ? scene.skyBox.sources.positiveX.canvas === true : null };
"""


@pytest.mark.skipif(not NODE, reason="node is not installed")
@pytest.mark.parametrize(("given", "wanted"), [
    ({"filters": True}, {"before": False, "after": "ours", "canvas": True,
                         "made": ["saturate(0.35) brightness(0.8)"] * 6}),
    ({"filters": False}, {"before": False, "after": "ours", "canvas": False, "made": []}),
    ({"fails": True}, {"before": False, "after": True, "canvas": None, "made": []}),
])
def test_no_brown_sky_before_or_after_the_star_map(html: str, given, wanted) -> None:
    found = re.search(r"^function quietSky\(.*?^}", html, re.MULTILINE | re.DOTALL)
    code = page_function(html, "applyStarMap") + (found.group(0) if found else "")
    script = (f"const input = {json.dumps(given)};\n{code}\n(async function () {{{SKY}}})()"
              ".then(function (r) { console.log(JSON.stringify(r)); });")
    out = subprocess.run([NODE, "-e", script], capture_output=True, text=True, check=True,
                         timeout=30)
    assert json.loads(out.stdout) == wanted
