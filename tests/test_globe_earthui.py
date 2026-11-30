# ruff: noqa: E501  (embedded JavaScript)
"""Tests for the globe's shell (static/js/earthui.js and static/css/earthui.css).

The page part checks that every panel and mount in #controls has a place behind the
rail. The module part runs under Node's `vm` with the DOM stub from tests/globe_vm.py.
"""

from __future__ import annotations

import re
import subprocess
from pathlib import Path

import pytest

from tests.globe_vm import JS_DIR, NODE, run_scenarios, value

MODULE = JS_DIR / "earthui.js"
CSS = JS_DIR.parent / "css" / "earthui.css"
PAGE = JS_DIR.parent.parent / "worldview.html"
needs_node = pytest.mark.skipif(NODE is None, reason="node is not installed")


def grouped() -> list[str]:
    text = MODULE.read_text(encoding="utf-8")
    block = text[text.index("var GROUPS = [") : text.index("function hasClass")]
    out: list[str] = []
    for items in re.findall(r"items: \[(.*?)\]", block, re.DOTALL):
        out += re.findall(r"'([^']+)'", items)
    return out


def controls() -> str:
    html = PAGE.read_text(encoding="utf-8")
    return html[html.index('<aside id="controls"') : html.index('<aside id="info-panel"')]


def test_every_panel_has_one_place_behind_the_rail() -> None:
    body = controls()
    names = grouped()
    assert len(names) == len(set(names))
    # ext-reflayers sits inside the basemap panel; ext-viewmode has nothing to show (its
    # switch floats and is moved into the 3D group). The last two have no panel at all.
    mounts = set(re.findall(r'id="(ext-[a-z0-9]+)"', body)) - {
        "ext-reflayers", "ext-viewmode", "ext-groundsnap", "ext-placelabels"}
    assert mounts - set(names) == set()
    there = set(re.findall(r'(?:data-eu|id)="([^"]+)"', body))
    assert set(names) - there == set()


def test_every_panel_in_the_page_has_a_name_the_shell_knows() -> None:
    for tag in re.findall(r'^  <div class="panel[^>]*>', controls(), re.MULTILINE):
        name = re.search(r'(?:data-eu|id)="([^"]+)"', tag)
        assert name and name.group(1) in grouped(), tag


def test_the_look_hangs_on_the_body_class() -> None:
    """Without the script the page must keep its older chrome, header and all."""
    css = re.sub(r"/\*.*?\*/", "", CSS.read_text(encoding="utf-8"), flags=re.DOTALL)
    hides = re.findall(r"([^{}]+)\{[^{}]*display:\s*none", css)
    for rule in hides:
        for part in re.split(r",(?![^(]*\))", rule):
            assert "body.e" in part or ".eu-" in part, part
    assert "@import" not in css and "http" not in css.replace("http://www.w3.org/2000/svg", "")
    assert 'class="mode-normal"' in PAGE.read_text(encoding="utf-8")


@needs_node
def test_the_close_approach_strip_shows_only_with_the_time_bar() -> None:
    css = re.sub(r"/\*.*?\*/", "", CSS.read_text(encoding="utf-8"), flags=re.DOTALL)
    assert "body.earth-ui:not(.eu-time) #timeline-strip { display: none; }" in css
    # The page's own rule, which the screening turns on by itself, must lose to it.
    page = (JS_DIR.parent.parent / "worldview.html").read_text(encoding="utf-8")
    assert "#timeline-strip.visible { display: flex; }" in page
    assert "!important" not in page[page.index("#timeline-strip.visible"):][:60]


def test_module_is_plain_script_and_text_only() -> None:
    text = MODULE.read_text(encoding="utf-8")
    assert "innerHTML" not in text and "=>" not in text
    assert all(ord(c) < 128 for c in text)
    check = subprocess.run([NODE, "--check", str(MODULE)], capture_output=True, check=False)
    assert check.returncode == 0


PRELUDE = r"""
var STORE = {};
this.localStorage = { getItem: function (k) { return k in STORE ? STORE[k] : null; },
  setItem: function (k, v) { STORE[k] = String(v); } };
El.prototype.querySelectorAll = function (sel) {
  var self = this;
  return all(this).filter(function (n) {
    return n !== self && (sel[0] === '.' ? n.has(sel.slice(1)) : n.tagName === sel.toUpperCase());
  });
};
El.prototype.querySelector = function (sel) { return this.querySelectorAll(sel)[0] || null; };
document.querySelector = function (sel) {
  return sel[0] === '.' ? document.body.querySelector(sel) : null;
};
var OBS = [];
this.MutationObserver = function (fn) { this.fn = fn; OBS.push(this); };
this.MutationObserver.prototype.observe = function (n) { this.node = n; };
this.MutationObserver.prototype.takeRecords = function () { return []; };
function named(tag, id, cls, eu) {
  var n = document.createElement(tag);
  n.id = id || ''; n.className = cls || '';
  if (eu) n.setAttribute('data-eu', eu);
  return n;
}
function panel(title, collapsed) {
  var p = named('div', '', collapsed ? 'panel collapsed' : 'panel');
  p.appendChild(document.createElement('h3')).textContent = title;
  p.appendChild(named('div', '', 'panel-body'));
  return p;
}
var controls = document.body.appendChild(named('aside', 'controls', 'hud'));
['basemap', 'links'].forEach(function (n) {
  var p = panel(n); p.setAttribute('data-eu', n); controls.appendChild(p);
});
['ext-weather', 'ext-satsearch', 'ext-earthui', 'ext-brandnew'].forEach(function (id) {
  controls.appendChild(named('div', id));
});
['imagery-date', 'cam-alt', 'basemap-credit', 'intel-feed', 'search-box', 'utc-clock']
  .forEach(function (id) { document.body.appendChild(named('div', id)); });
function where(id) {
  var n = document.getElementById(id);
  while (n && !n.has('eu-group')) n = n.parentNode;
  return n ? n.getAttribute('data-group') : null;
}
var UI = null;
function boot() {
  UI = window.SDAEarthUI;
  UI.layout();
  document.getElementById('ext-weather').appendChild(panel('Weather'));
  document.getElementById('ext-weather').appendChild(panel('Wind'));
  document.getElementById('ext-satsearch').appendChild(panel('Satellite Search', true));
  UI.init({ mount: document.getElementById('ext-earthui') });
  UI.ready();
}
function shown() {
  return all(controls).filter(function (n) { return n.has('eu-group') && n.has('eu-on'); })
    .map(function (n) { return n.getAttribute('data-group'); });
}
function titled(t) {
  return byClass(controls, 'panel').filter(function (p) {
    return p.children[0].textContent === t; })[0];
}
"""

SCENARIOS = {
    "layout": r"""
var before = document.body.has('earth-ui');
boot();
return { before: before, look: document.body.has('earth-ui'), open: document.body.has('eu-open'),
  places: [where('ext-weather'), where('ext-satsearch'), where('ext-earthui'),
    where('ext-brandnew')],
  rail: byClass(document.body, 'eu-rail-btn').map(function (b) { return b.title; }),
  pressed: byClass(document.body, 'eu-rail-btn').slice(1).map(function (b) {
    return b.getAttribute('aria-pressed'); }),
  strip: byClass(document.body, 'eu-strip')[0].children.map(function (n) {
    return n.id || n.className; }),
  collapsed: ['basemap', 'Weather', 'Wind', 'Satellite Search', 'Screen', 'Status'].map(
    function (t) { return titled(t).has('collapsed'); }),
  again: UI.layout() };
""",
    "credits_band": r"""
var band = {}, seen = [];
document.body.style.setProperty = function (k, v) { band[k] = v; };
window.ResizeObserver = function (fn) {
  this.observe = function (n) { seen.push(n.className); n.grown = fn; }; };
var box = named('div', 'cesium-credits'); document.body.appendChild(box);
boot();
var strip = byClass(document.body, 'eu-strip')[0];
strip.offsetHeight = 43;
if (strip.grown) strip.grown();
return { inside: box.parentNode === strip, seen: seen, band: band };
""",
    "one_group": r"""
boot();
var out = [UI.current(), shown()];
UI.toggle('layers'); out.push(UI.current(), shown(), document.body.has('eu-open'));
UI.toggle('space'); out.push(shown());
UI.toggle('space'); out.push(shown(), document.body.has('eu-open'));
out.push(UI.open('nope'));
return out;
""",
    "reveal": r"""
boot();
var ok = UI.reveal('ext-satsearch');
var first = UI.current();
UI.close();
// A module opening its own panel: the observer's record carries the old class list.
var obs = OBS.filter(function (o) { return o.node === controls; })[0];
var p = titled('Wind');
p.classList.remove('collapsed');
obs.fn([{ target: p, oldValue: 'panel collapsed' }]);
var second = UI.current();
UI.close();
obs.fn([{ target: p, oldValue: 'panel' }]);
return { ok: ok, first: first, second: second, third: UI.current(), miss: UI.reveal('nowhere') };
""",
    "filter": r"""
boot();
UI.open('space');
var n = UI.filter('wind');
var out = { n: n, on: document.body.has('eu-filtering'),
  miss: ['Weather', 'Wind', 'basemap'].map(function (t) { return titled(t).has('eu-miss'); }),
  none: all(controls).filter(function (x) { return x.has('eu-group') && !x.has('eu-none'); })
    .map(function (x) { return x.getAttribute('data-group'); }) };
out.nothing = [UI.filter('zzzz'), byClass(controls, 'eu-empty')[0].style.display];
UI.filter('');
out.off = [document.body.has('eu-filtering'), titled('Weather').has('eu-miss'), UI.current()];
return out;
""",
    "switches": r"""
boot();
var box = byTag(titled('Screen'), 'INPUT')[0];
box.checked = true; box.fire('change');
var out = { time: document.body.has('eu-time'), saved: JSON.parse(STORE['sda.earthui.v1']) };
UI.setOption('time', false);
out.back = [document.body.has('eu-time'), box.checked, UI.setOption('nope', true)];
window.timeState = { live: false }; UI.syncTime(); out.notLive = document.body.has('eu-time');
window.timeState.live = true; UI.syncTime(); out.live = document.body.has('eu-time');
return out;
""",
    "credit": r"""
var src = document.getElementById('basemap-credit');
if (!src) { src = new El('div'); src.id = 'basemap-credit'; document.body.appendChild(src); }
src.textContent = 'Imagery: Esri';
boot();
var c = byClass(document.body, 'eu-credit')[0] || document.getElementById('eu-credit');
window.SDACredits = { list: function () { return [{ kind: 'Terrain', text: 'Esri', full: 'Esri, USGS, NGA' }]; } };
var a = c.textContent;
c.fire('click'); var card = byClass(document.body, 'eu-sources')[0];
var b = card.textContent; c.fire('click');
return [a, b, byClass(document.body, 'eu-sources').length];
""",
    "snack": r"""
boot();
var sn = byClass(document.body, 'eu-snack')[0];
var now = Date.now();
var late = UI.onFeedLine('background news', now + 60000);
fireDoc('pointerdown', {});
var carded = [UI.onFeedLine("What's here: 39.787, -104.982", Date.now()), UI.onFeedLine('Search: flying to Paris', Date.now())];
var soon = UI.onFeedLine('Link copied', Date.now());
var out = { carded: carded, late: late, soon: soon, text: sn.textContent, on: sn.has('eu-on') };
UI.setOption('feed', true);
fireDoc('keydown', {});
out.feedOpen = UI.onFeedLine('twice', Date.now());
return out;
""",
    "pure": r"""
var U = window.SDAEarthUI;
return [U.groupOf('ext-weather'), U.groupOf('ext-unknown'),
  U.matches('Wind and waves', 'WAVES wi'), U.matches('Wind', 'rain'), U.matches('x', ''),
  U.mergeOpts({ feed: true, time: 'yes', z: 1 }),
  U.mergeOpts(null),
  ['SUN AND SHADOWS', 'Wind', '3D', 'Basemap [I]'].map(U.sentenceCase)];
""",
    "search_box": r"""
boot();
var b = document.getElementById('search-box');
b.fire('focusin');
var open = b.has('visible');
document.activeElement = null;
b.fire('focusout', {});
await new Promise(function (r) { setTimeout(r, 300); });
return [open, b.has('visible')];
""",
}


@pytest.fixture(scope="module")
def ran(tmp_path_factory: pytest.TempPathFactory) -> dict:
    if NODE is None:
        pytest.skip("node is not installed")
    return run_scenarios(tmp_path_factory.mktemp("earthui"), ["earthui.js"], SCENARIOS, PRELUDE)


def test_layout_moves_everything_behind_the_rail(ran: dict) -> None:
    r = value(ran, "layout")
    assert (r["before"], r["look"], r["open"]) == (False, True, False)
    assert r["places"] == ["layers", "space", "settings", "tools"]  # an unnamed one is in Tools
    assert r["rail"] == [
        "Whole Earth", "Map layers", "Places and directions", "Measure and analyse", "History",
        "3D and camera", "Space", "Live feeds", "Tools", "Settings",
    ]
    assert set(r["pressed"]) == {"false"}
    assert r["strip"] == ["eu-credit", "imagery-date", "cam-alt"]
    assert r["collapsed"] == [False, True, True, False, False, True]
    assert r["again"] is False


def test_one_group_at_a_time(ran: dict) -> None:
    r = value(ran, "one_group")
    assert r == [None, [], "layers", ["layers"], True, ["space"], [], False, False]


def test_a_panel_that_opens_itself_is_brought_into_view(ran: dict) -> None:
    r = value(ran, "reveal")
    assert r == {"ok": True, "first": "space", "second": "layers", "third": None, "miss": False}


def test_the_filter_searches_every_group(ran: dict) -> None:
    r = value(ran, "filter")
    assert r["n"] == 1 and r["on"] is True
    assert r["miss"] == [True, False, True] and r["none"] == ["layers"]
    assert r["nothing"] == [0, "block"]
    assert r["off"] == [False, False, "space"]


def test_screen_switches_are_kept_and_the_time_bar_shows_itself(ran: dict) -> None:
    r = value(ran, "switches")
    assert r["time"] is True
    assert r["saved"] == {"time": True, "feed": False, "crosshair": False, "dms": False}
    assert r["back"] == [False, False, False]
    assert (r["notLive"], r["live"]) == (True, False)


def test_the_answer_to_a_click_shows_while_the_feed_is_hidden(ran: dict) -> None:
    r = value(ran, "snack")
    assert r == {"late": False, "soon": True, "text": "Link copied", "on": True,
                 "feedOpen": False, "carded": [False, False]}


def test_the_credit_line_opens_the_full_list_of_sources(ran: dict) -> None:
    line, card, left = value(ran, "credit")
    assert line == "Imagery: Esri" and left == 0
    assert "Terrain" in card and "Esri, USGS, NGA" in card


def test_pure_helpers(ran: dict) -> None:
    assert value(ran, "pure") == [
        "layers", "tools", True, False, True,
        {"time": False, "feed": True, "crosshair": False, "dms": False},
        {"time": False, "feed": False, "crosshair": False, "dms": False},
        ["Sun and shadows", "Wind", "3D", "Basemap [I]"],
    ]


def test_search_list_drops_down_only_with_the_focus(ran: dict) -> None:
    assert value(ran, "search_box") == [True, False]


@needs_node
def test_eye_altitude_reads_like_a_map(tmp_path: Path) -> None:
    html = PAGE.read_text(encoding="utf-8")
    fn = re.search(r"^function eyeAltText\(.*?^}", html, re.MULTILINE | re.DOTALL)
    assert fn
    out = run_scenarios(tmp_path, [], {"t": fn.group(0) + """
        return [0.35, 4.26, 12.6, 950, 20000, 1234567].map(eyeAltText);
    """})
    assert value(out, "t") == [
        "Camera: 350 m", "Camera: 4.3 km", "Camera: 13 km", "Camera: 950 km",
        "Camera: 20,000 km", "Camera: 1,234,567 km",
    ]


@needs_node
def test_shouting_labels_are_calmed_and_every_field_has_a_name(tmp_path) -> None:
    js = r"""
  var U = window.SDAEarthUI;
  document.body.querySelectorAll = function () { return []; };
  var f = document.createElement('input'); f.type = 'range'; f.title = 'Trail length';
  var g = document.createElement('select'); g.setAttribute('placeholder', 'Metric');
  var box = document.createElement('div'); box.appendChild(f); box.appendChild(g);
  box.querySelectorAll = function () { return [f, g]; };
  var b = document.createElement('button'); b.textContent = 'START TRACKING [T]';
  var o = document.createElement('option'); o.textContent = 'ALL SENSORS';
  o.hasAttribute = function () { return false; };
  var words = { querySelectorAll: function () { return [b, o]; } };
  return { words: ['COPY LINK [L]', 'EXPORT CZML', 'NORAD ID', 'LAT / LON', 'Basemap [I]', 'ISS (ZARYA)', 'GO', '3D',
      'DAY / NIGHT', 'COSMOS-2251', 'Already calm'].map(U.calmText),
    calmed: U.calmWords(words), button: b.textContent, option: o.textContent,
    named: U.nameFields(box), labels: [f.getAttribute('aria-label'), g.getAttribute('aria-label')] };
"""
    ran = run_scenarios(tmp_path, ["earthui.js"], {"calm": js}, PRELUDE)
    r = value(ran, "calm")
    assert r["words"] == ["Copy link", "Export CZML", "NORAD ID", "Lat / lon", "Basemap", "ISS (zarya)", "GO", "3D",
                          "Day / night", "COSMOS-2251", "Already calm"]
    assert r["calmed"] == 1 and r["button"] == "Start tracking" and r["option"] == "ALL SENSORS"
    assert r["named"] == 2 and r["labels"] == ["Trail length", "Metric"]


def test_the_logos_are_in_the_strip_and_everything_else_ends_above_it(ran: dict) -> None:
    """The rectangles themselves are read in a browser; this is what they rest on."""
    r = value(ran, "credits_band")
    assert r == {"inside": True, "seen": ["eu-strip"], "band": {"--sda-band": "43px"}}


def test_the_card_keeps_its_buttons_on_screen() -> None:
    """Stacked under the rows, Close fell below the card's edge on a phone (look.py, 2026-11-29).

    The rows are what scrolls and the buttons share one line under them; measured at five
    window sizes with tools/card.py in the brief.
    """
    css = re.sub(r"/\*.*?\*/", "", CSS.read_text(encoding="utf-8"), flags=re.DOTALL)

    def rules(selector: str) -> list[str]:
        return re.findall(r"(?:^|[},])\s*" + re.escape(selector) + r"\s*\{([^{}]*)\}", css, re.MULTILINE)

    card = rules("body.earth-ui #info-panel")
    assert card and "display: flex" in card[0] and "flex-wrap: wrap" in card[0]
    rows = rules("body.earth-ui #info-panel > #entity-info")
    assert rows and all("max-height" in r for r in rows) and "overflow-y: auto" in rows[0]
    buttons = rules("body.earth-ui #info-panel > button")
    assert len(buttons) == 1 and "width: auto" in buttons[0] and "white-space: nowrap" in buttons[0]
    assert "padding: 5px 6px !important" in buttons[0]  # the card-wide button rule outranks it otherwise
    # Every size that caps the card's height caps the rows inside it too, 124 px less or more.
    caps = re.findall(r"#info-panel \{[^{}]*max-height: max\(224px, (?:calc\()?(\d+)vh(?: - (\d+)px)?", css)
    inner = re.findall(r"#entity-info \{[^{}]*max-height: max\(96px, calc\((\d+)vh - (\d+)px\)", css)
    assert len(caps) == len(inner) == 3
    for (vh, off), (vh2, off2) in zip(caps, inner, strict=True):
        assert vh == vh2 and int(off2) - int(off or 0) >= 124
    # The buttons are the card's own children, the rows sit in one box above them.
    html = PAGE.read_text(encoding="utf-8")
    aside = html[html.index('<aside id="info-panel"') :]
    aside = aside[: aside.index("</aside>")]
    assert re.findall(r'^  <(\w+)[^>]*?(?:id="([\w-]+)")?>', aside, re.MULTILINE)[1:] == [
        ("div", "entity-info"), ("button", "btn-pin"), ("button", "btn-dismiss")]
