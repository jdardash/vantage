# ruff: noqa: E501  (embedded JavaScript)
"""Label letters drawn on canvases kept in memory (static/js/glyphs.js) under Node."""

from __future__ import annotations

import json
import shutil
import subprocess

import pytest

from tests.globe_vm import JS_DIR

RUN = r"""
var fs = require('fs'); var vm = require('vm');
global.window = global;
var asked = [];
function Canvas() {}
Canvas.prototype.getContext = function (type, options) { asked.push([type, options === undefined ? null : options, arguments.length]); return { type: type }; };
function Labels() {}
Labels.prototype.update = function (frameState) {
  if (frameState === 'throw') throw new Error('bad label');
  var c = new Canvas();
  c.getContext('2d');                                  // Cesium 1.119: measuring a letter
  c.getContext('2d', { alpha: false });                // somebody who said what they wanted
  c.getContext('webgl');
  if (frameState === 'nested') new Labels().update('inner');
  return 'updated ' + frameState;
};
new vm.Script(fs.readFileSync(process.argv[2], 'utf8')).runInThisContext();
var G = global.SDAGlyphs; var out = {};
out.nothingToPatch = [G.install(), G.stats().on];
global.Cesium = { LabelCollection: Labels }; global.HTMLCanvasElement = Canvas;
var ownGet = Canvas.prototype.getContext, ownUpdate = Labels.prototype.update;
out.installed = [G.install(), G.install(), G.stats()];
new Canvas().getContext('2d');                         // outside a label collection: as it was asked
out.outside = asked.pop();
out.returned = new Labels().update('frame');
out.inside = asked.splice(0);
new Labels().update('nested');
out.nested = asked.splice(0).map(function (a) { return a[1] && a[1].willReadFrequently ? 1 : 0; });
try { new Labels().update('throw'); } catch (e) { out.threw = e.message; }
new Canvas().getContext('2d');
out.afterThrow = asked.pop();
out.kept = G.stats().kept;
G.uninstall();
out.restored = [Canvas.prototype.getContext === ownGet, Labels.prototype.update === ownUpdate, G.stats().on];
// Somebody wrapped it after us: taking ours out must not take theirs out.
G.install();
var theirs = Canvas.prototype.getContext = function () { return 'theirs'; };
G.uninstall();
out.leftTheirs = Canvas.prototype.getContext === theirs;
console.log(JSON.stringify(out));
"""


@pytest.fixture(scope="module")
def ran(tmp_path_factory) -> dict:
    node = shutil.which("node")
    if not node:
        pytest.skip("node is not installed")
    path = tmp_path_factory.mktemp("glyphs") / "run.js"
    path.write_text(RUN, encoding="utf-8")
    res = subprocess.run([node, str(path), str(JS_DIR / "glyphs.js")], capture_output=True,
                         text=True, encoding="utf-8", timeout=60)
    assert res.returncode == 0, res.stderr
    return json.loads(res.stdout)


def test_installs_only_where_there_is_something_to_patch(ran):
    assert ran["nothingToPatch"] == [False, False]
    assert ran["installed"] == [True, True, {"on": True, "kept": 0}]


def test_only_a_plain_2d_canvas_inside_a_label_update_is_kept_in_memory(ran):
    assert ran["outside"] == ["2d", None, 1]
    assert ran["returned"] == "updated frame"
    assert ran["inside"] == [["2d", {"willReadFrequently": True}, 2],
                             ["2d", {"alpha": False}, 2], ["webgl", None, 1]]
    assert ran["nested"] == [1, 0, 0, 1, 0, 0]


def test_a_label_that_throws_does_not_leave_it_switched_on(ran):
    assert ran["threw"] == "bad label"
    assert ran["afterThrow"] == ["2d", None, 1]
    assert ran["kept"] == 3


def test_uninstall_puts_back_only_its_own(ran):
    assert ran["restored"] == [True, True, False]
    assert ran["leftTheirs"] is True


def test_registered_on_the_page():
    page = (JS_DIR.parent.parent / "worldview.html").read_text(encoding="utf-8")
    assert '<script src="static/js/glyphs.js"></script>' in page
    assert "SDAGlyphs.install()" in page and "glyphs=cesium" in page
    assert "./static/js/glyphs.js" in (JS_DIR.parent / "sw.js").read_text(encoding="utf-8")
