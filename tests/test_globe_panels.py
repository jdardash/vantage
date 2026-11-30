"""Opening and closing the drawer's panels (static/js/panels.js).

A module that adds its own click handler to its heading cancels the page's: on 2026-11-28
nine panels could not be opened at all. One listener owns them, and nothing else toggles.
"""

from __future__ import annotations

import re

import pytest

from tests.globe_vm import JS_DIR, NODE, run_scenarios, value

PAGE = JS_DIR.parent.parent / "worldview.html"
needs_node = pytest.mark.skipif(NODE is None, reason="node is not installed")


def test_only_one_file_opens_and_closes_panels() -> None:
    owners = [p.name for p in sorted(JS_DIR.glob("*.js"))
              if re.search(r"classList\.toggle\(\s*['\"]collapsed['\"]",
                           p.read_text(encoding="utf-8"))]
    assert owners == ["panels.js"]
    page = PAGE.read_text(encoding="utf-8")
    assert "wirePanelCollapse" not in page
    assert page.count("SDAPanels.wire($('controls'))") == 1
    assert "./static/js/panels.js" in (JS_DIR.parent / "sw.js").read_text(encoding="utf-8")


def test_every_module_panel_has_a_body_to_show_and_hide() -> None:
    for path in sorted(JS_DIR.glob("*.js")):
        text = path.read_text(encoding="utf-8")
        if re.search(r"el\((?:doc, )?'div', '(panel|panel collapsed[^']*)'\)", text):
            assert "panel-body" in text, path.name


PRELUDE = r"""
El.prototype.querySelectorAll = function (sel) {
  var self = this;
  return all(this).filter(function (n) {
    return n !== self && (sel[0] === '.' ? n.has(sel.slice(1)) : n.tagName === sel.toUpperCase());
  });
};
El.prototype.querySelector = function (sel) { return this.querySelectorAll(sel)[0] || null; };
function panel(cls) {
  var p = new El('div'); p.className = cls || 'panel collapsed';
  p.appendChild(new El('h3')); var b = p.appendChild(new El('div')); b.className = 'panel-body';
  b.appendChild(new El('h3'));
  return p;
}
var root = new El('aside');
"""

SCENARIOS = {
    "click": r"""
  var p = root.appendChild(panel()); window.SDAPanels.wire(root);
  var again = window.SDAPanels.wire(root);
  var opened = 0; p.sdaOnOpen = function () { opened++; };
  var out = [];
  function at(target) { root.fire('click', { target: target }); out.push(!p.has('collapsed')); }
  at(p.children[0]); at(p.children[1]); at(p.children[1].children[0]); at(p.children[0]);
  return { out: out, opened: opened, again: again,
    listeners: [root.listeners.click.length, root.listeners.keydown.length] };
""",
    "keyboard": r"""
  var p = root.appendChild(panel()); window.SDAPanels.wire(root);
  var h = p.children[0], out = [[h.attrs.tabindex, h.attrs.role, h.attrs['aria-expanded']]];
  function key(k, more) {
    var ev = root.fire('keydown', Object.assign({ target: h, key: k }, more || {}));
    out.push([!p.has('collapsed'), h.attrs['aria-expanded'], !!ev.prevented]);
  }
  key('Enter'); key(' '); key('x'); key('Enter', { ctrlKey: true });
  return out;
""",
    "control_in_heading": r"""
  var p = root.appendChild(panel()); window.SDAPanels.wire(root);
  var box = p.children[0].appendChild(new El('input'));
  root.fire('click', { target: box });
  return p.has('collapsed');
""",
    # A panel added after the drawer was wired is dressed, and only it is walked: the lists
    # in the drawer rewrite their rows every second.
    "added_later": r"""
  var seen; window.MutationObserver = function (fn) { seen = fn; this.observe = function () {}; };
  var p = root.appendChild(panel()); window.SDAPanels.wire(root);
  var walks = 0; var own = El.prototype.querySelectorAll;
  root.querySelectorAll = function (s) { walks++; return own.call(this, s); };
  var q = root.appendChild(panel('panel'));
  seen([{ type: 'childList', addedNodes: [q, { nodeType: 3 }] }]);
  var late = new El('h3'); var r = root.appendChild(new El('div'));
  r.className = 'panel'; r.appendChild(late);
  seen([{ type: 'childList', addedNodes: [late] }]);
  var row = p.children[1].appendChild(new El('div'));
  seen([{ type: 'childList', addedNodes: [row] }]);
  p.className = 'panel'; seen([{ type: 'attributes', target: p }]);
  var h = q.children[0];
  return { added: [h.attrs.tabindex, h.attrs.role, h.attrs['aria-expanded']],
    inner: q.children[1].children[0].attrs.role || null,
    late: [late.attrs.role, late.attrs['aria-expanded']],
    drawerWalks: walks, reopened: p.children[0].attrs['aria-expanded'] };
""",
}


@pytest.fixture(scope="module")
def ran(tmp_path_factory: pytest.TempPathFactory) -> dict:
    if NODE is None:
        pytest.skip("node is not installed")
    return run_scenarios(tmp_path_factory.mktemp("panels"), ["panels.js"], SCENARIOS, PRELUDE)


@needs_node
def test_one_click_opens_and_one_closes(ran: dict) -> None:
    r = value(ran, "click")
    assert r["out"] == [True, True, True, False]
    assert r["opened"] == 1 and r["again"] is False and r["listeners"] == [1, 1]


@needs_node
def test_enter_and_space_work_and_say_so(ran: dict) -> None:
    assert value(ran, "keyboard") == [["0", "button", "false"], [True, "true", True],
                               [False, "false", True], [False, "false", False],
                               [False, "false", False]]


@needs_node
def test_a_checkbox_in_a_heading_is_its_own_control(ran: dict) -> None:
    assert value(ran, "control_in_heading") is True


@needs_node
def test_what_is_added_later_is_dressed_without_walking_the_drawer(ran: dict) -> None:
    r = value(ran, "added_later")
    assert r["added"] == ["0", "button", "true"]
    assert r["inner"] is None                       # a heading inside a body is not a panel's own
    assert r["late"] == ["button", "true"]
    assert r["drawerWalks"] == 0
    assert r["reopened"] == "true"
