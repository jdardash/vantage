# ruff: noqa: E501  (embedded JavaScript)
"""When the picture stops (static/js/recover.js): the view is kept and the globe built again.

One load in about fifteen lost its WebGL context and was left under Cesium's grey "An error
occurred while rendering" panel for good.
"""

from __future__ import annotations

import json

import pytest

from tests.globe_vm import JS_DIR, NODE, run_scenarios, value

pytestmark = pytest.mark.skipif(NODE is None, reason="node is not installed")

PAGE = JS_DIR.parent.parent / "worldview.html"

PRELUDE = r"""
var mem = {}, reloads = 0, replaced = [], timers = [];
window.sessionStorage = { getItem: function (k) { return k in mem ? mem[k] : null; }, setItem: function (k, v) { mem[k] = v; } };
window.location = { pathname: '/worldview', search: '', hash: '', reload: function () { reloads++; } };
window.history = { replaceState: function (a, b, u) { replaced.push(u); } };
window.setTimeout = function (f) { timers.push(f); return timers.length; };
var ticks = []; window.setInterval = function (f) { ticks.push(f); return ticks.length; };
function tick() { ticks.forEach(function (f) { f(); }); }
function run() { timers.splice(0).forEach(function (f) { f(); }); }
function world() {
  var canvas = new El('canvas'), errs = [];
  return { useDefaultRenderLoop: true, gl: false, errs: errs, scene: { canvas: canvas,
    context: { _gl: { isContextLost: function () { return window.GONE === true; } } },
    renderError: { addEventListener: function (f) { errs.push(f); } } } };
}
function fire(v, t) { var ev = { stopped: false, preventDefault: function () { this.stopped = true; } };
  v.scene.canvas.listeners[t].forEach(function (f) { f(ev); }); return ev.stopped; }
function text() { return document.body.textContent; }
function button(i) { return all(document.body).filter(function (e) { return e.tagName === 'BUTTON'; })[i]; }
// The page loading again: the module with nothing in memory.
function BOOT() { (0, eval)(SOURCE); }
var SOURCE = __SOURCE__;
function start() { var v = world(); window.SDARecover.start(Cesium, v, { save: function () { return 'v=1&c=8.5,12,900'; } }); return v; }
"""

SCENARIOS = {
    "context_lost": r"""
  var v = start(); var kept = fire(v, 'webglcontextlost');
  var said = text(), loop = v.useDefaultRenderLoop, before = reloads;
  fire(v, 'webglcontextrestored'); run(); run();
  return { kept: kept, said: said, loop: loop, before: before, reloads: reloads, replaced: replaced };
""",
    "never_restored": "var v = start(); fire(v, 'webglcontextlost'); run(); return [reloads, replaced];",
    "lost_seen_by_the_render_first": r"""
  var v = start(); window.GONE = true; v.errs[0]({}, 'Fragment shader failed to compile.  Compile log: null');
  fire(v, 'webglcontextlost'); run(); return [reloads, replaced.length];
""",
    "render_error": r"""
  var v = start(), seen = [];
  for (var i = 0; i < 3; i++) { v.useDefaultRenderLoop = false; v.errs[0]({}, 'x'); run(); seen.push(v.useDefaultRenderLoop); }
  var calm = reloads; v.useDefaultRenderLoop = false; v.errs[0]({}, 'x'); run();
  return { seen: seen, calm: calm, after: reloads };
""",
    "listener_error": r"""
  var v = start(), seen = []; tick(); var idle = timers.length;
  for (var i = 0; i < 3; i++) { v.useDefaultRenderLoop = false; tick(); tick(); run(); seen.push(v.useDefaultRenderLoop); }
  var calm = reloads; v.useDefaultRenderLoop = false; tick(); run();
  return { idle: idle, seen: seen, calm: calm, after: reloads };
""",
    "round_and_round": r"""
  mem['sda.recover.v1'] = JSON.stringify({ times: [Date.now() - 1000, Date.now() - 2000, Date.now() - 3000] });
  var v = start(); fire(v, 'webglcontextlost'); run();
  var n = reloads; var b = all(document.body).filter(function (e) { return e.tagName === 'BUTTON'; })[0];
  b.listeners.click[0](); return { n: n, said: text(), after: reloads, replaced: replaced.length };
""",
    "old_losses_do_not_count": r"""
  mem['sda.recover.v1'] = JSON.stringify({ times: [1, 2, 3, 4, 5] });
  var v = start(); fire(v, 'webglcontextlost'); run(); return reloads;
""",
    "back_again": r"""
  mem['sda.recover.v1'] = JSON.stringify({ times: [5], group: 'layers', back: true });
  var opened = [], said = []; window.SDAEarthUI = { open: function (g) { opened.push(g); }, snack: function (t) { said.push(t); return true; } };
  var first = window.SDARecover.restore(), second = window.SDARecover.restore();
  return { first: first, second: second, opened: opened, said: said };
""",
    "a_minute_apart": r"""
  // Each reload is a new page on the same tab; the losses are 61 s apart.
  var clock = 1e12, auto = 0; Date.now = function () { return clock; };
  for (var i = 0; i < 12; i++) {
    clock += 61000; timers = []; document.body.replaceChildren();
    BOOT(); var v = start(), was = reloads; fire(v, 'webglcontextlost'); run(); run();
    if (reloads > was) auto++;
  }
  return [auto, /in this tab/.test(text())];
""",
    "no_storage": r"""
  window.sessionStorage = { getItem: function () { throw new Error('blocked'); }, setItem: function () { throw new Error('blocked'); } };
  var v = start(); fire(v, 'webglcontextlost'); run(); run();
  var n = reloads; button(0).fire('click'); return [n, reloads, replaced.length];
""",
    "storage_that_forgets": r"""
  window.sessionStorage = { getItem: function () { return null; }, setItem: function () {} };
  var v = start(); fire(v, 'webglcontextlost'); run(); run(); return reloads;
""",
    "a_recording_is_asked_about": r"""
  var v = start(), saved = 0;
  (window.SDARecover.unsaved || function () {})('capture', function () { return { what: 'the recording' }; }, null, function () { saved++; return Promise.resolve(); });
  fire(v, 'webglcontextlost'); run(); run();
  var asked = reloads, said = text(), labels = all(document.body).filter(function (e) { return e.tagName === 'BUTTON'; }).map(function (b) { return b.textContent; });
  if (labels.length) button(0).fire('click');
  await Promise.resolve(); await Promise.resolve(); await Promise.resolve(); await Promise.resolve();
  return { asked: asked, said: /loses the recording/.test(said), labels: labels, saved: saved, after: reloads };
""",
    "what_can_be_handed_over_comes_back": r"""
  var v = start(), got = [];
  var R = window.SDARecover;
  (R.unsaved || function () {})('route', function () { return { what: 'the route', state: { a: [1, 2] } }; }, function () {});
  (R.unsaved || function () {})('empty', function () { return null; }, function () {});
  (R.unsaved || function () {})('broken', function () { throw new Error('x'); }, function () {});
  fire(v, 'webglcontextlost'); run(); run();
  var auto = reloads;
  BOOT(); R = window.SDARecover;
  (R.unsaved || function () {})('route', function () { return null; }, function (s) { got.push(s); });
  R.restore();
  (R.unsaved || function () {})('empty', function () { return null; }, function (s) { got.push('never'); });
  var again = R.restore();
  return [auto, got, again];
""",
    "too_big_to_hand_over": r"""
  var v = start(), big = new Array(1600000).join('x');
  (window.SDARecover.unsaved || function () {})('route', function () { return { what: 'the route', state: big }; }, function () {});
  fire(v, 'webglcontextlost'); run(); run(); return [reloads, /loses the route/.test(text())];
""",
    "no_webgl": r"""
  return [window.SDARecover.failed(new Error('The browser supports WebGL, but initialization failed.')),
    /would not give it/.test(text()), window.SDARecover.failed(new Error('x is not a function'))];
""",
}


@pytest.fixture(scope="module")
def ran(tmp_path_factory: pytest.TempPathFactory) -> dict:
    return run_scenarios(tmp_path_factory.mktemp("rc"), ["recover.js"], SCENARIOS,
                         PRELUDE.replace("__SOURCE__", json.dumps((JS_DIR / "recover.js").read_text(encoding="utf-8"))))


def test_a_lost_context_keeps_the_view_and_starts_the_globe_again(ran: dict) -> None:
    r = value(ran, "context_lost")
    assert r["kept"] is True and r["loop"] is False
    assert "Putting your view back" in r["said"] and r["before"] == 0
    assert r["reloads"] == 1 and r["replaced"] == ["/worldview#v=1&c=8.5,12,900"]
    assert value(ran, "never_restored") == [1, ["/worldview#v=1&c=8.5,12,900"]]
    assert value(ran, "lost_seen_by_the_render_first") == [1, 1]


def test_a_render_error_is_tried_again_before_anything_else(ran: dict) -> None:
    r = value(ran, "render_error")
    assert r["seen"] == [True, True, True] and r["calm"] == 0 and r["after"] == 1


def test_a_loop_stopped_by_a_listener_is_started_again(ran: dict) -> None:
    r = value(ran, "listener_error")
    assert r["idle"] == 0 and r["seen"] == [True, True, True]
    assert r["calm"] == 0 and r["after"] == 1


def test_it_stops_going_round_and_asks(ran: dict) -> None:
    r = value(ran, "round_and_round")
    assert r["n"] == 0 and "keeps stopping" in r["said"] and r["after"] == 1 and r["replaced"] == 1
    assert value(ran, "old_losses_do_not_count") == 1


def test_the_open_drawer_comes_back_and_it_says_so_once(ran: dict) -> None:
    r = value(ran, "back_again")
    assert r["first"] is True and r["second"] is False
    assert r["opened"] == ["layers"] and len(r["said"]) == 1


def test_no_webgl_is_a_card_and_not_a_stack(ran: dict) -> None:
    assert value(ran, "no_webgl") == [True, True, False]


def test_the_page_uses_it_and_cesium_s_panel_is_off() -> None:
    page = PAGE.read_text(encoding="utf-8")
    assert "showRenderLoopErrors: false" in page
    assert "SDARecover.start(Cesium, viewer" in page and "SDARecover.restore()" in page


def test_losses_a_minute_apart_do_not_reload_for_ever(ran: dict) -> None:
    auto, said = value(ran, "a_minute_apart")
    assert auto <= 5 and said is True


def test_nothing_reloads_by_itself_where_nothing_can_be_counted(ran: dict) -> None:
    assert value(ran, "no_storage") == [0, 1, 1]
    assert value(ran, "storage_that_forgets") == 0


def test_unsaved_work_is_asked_about_first(ran: dict) -> None:
    r = value(ran, "a_recording_is_asked_about")
    assert r["asked"] == 0 and r["said"] is True
    assert r["labels"] == ["Save the recording first", "Reload and lose it"]
    assert r["saved"] == 1 and r["after"] == 1
    assert value(ran, "too_big_to_hand_over") == [0, True]


def test_what_is_plain_data_is_put_back_without_asking(ran: dict) -> None:
    assert value(ran, "what_can_be_handed_over_comes_back") == [1, [{"a": [1, 2]}], False]
