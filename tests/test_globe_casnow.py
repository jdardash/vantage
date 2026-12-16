"""Tests for the California snow depth panel (static/js/casnow.js).

The JavaScript runs under Node's `vm` with the DOM stub and fake Cesium from
tests/globe_vm.py, plus a PointPrimitiveCollection and localStorage stub. The fake
/api/snow/california answers follow the route's contract: columns plus rows, any number
may be null, and a failure is HTTP 200 with error set to a sentence. Nothing touches the
network.
"""

from __future__ import annotations

import json
from pathlib import Path

import pytest

from tests.globe_vm import JS_DIR, NODE, run_scenarios, value

ROOT = Path(__file__).resolve().parent.parent
PAGE = ROOT / "src" / "sda" / "templates" / "worldview.html"
MODULE = JS_DIR / "casnow.js"

pytestmark = pytest.mark.skipif(NODE is None, reason="node is not installed")

COLUMNS = ["gid", "name", "lat", "lon", "elev_m", "depth_mm", "swe_mm", "change_7d_mm",
           "season_max_mm", "season_max_date"]
ROWS = [
    [5332921, "Mount Whitney", 36.57855, -118.29199, 4418, 1234, 310, -55, 1400, "2026-12-10"],
    [5358705, "Mount Shasta", 41.40919, -122.19487, 4322, 3100, 900, 400, 3100, "2026-12-15"],
    [5346797, "Half Dome", 37.74604, -119.53294, 2693, 250, 60, 0, 300, "2026-12-01"],
    [5400001, "Mount Diablo", 37.88159, -121.91409, 1173, 0, 0, None, None, None],
    [5400002, "Nameless Knob", 38.0, -119.0, None, None, None, None, None, None],
    [5400003, "Mount Tom", 37.37, -118.66, 4161, 1800, 450, None, 1800, "2026-12-14"],
]
BODY = {
    "date": "2026-12-15", "stale_days": 1, "error": None,
    "source": "NOAA NOHRSC SNODAS via NSIDC G02158",
    "attribution": "Snow: NOAA NOHRSC SNODAS (NSIDC G02158). Peaks: GeoNames (CC BY 4.0).",
    "note": "1 km model grid cell containing the summit; not a point measurement.",
    "season_start": "2026-10-01", "season_days": 12, "columns": COLUMNS, "rows": ROWS,
    "count": len(ROWS),
}
# 250 snowy peaks for paging.
MANY = dict(BODY, rows=[[9000000 + i, f"Peak {i:03d}", 37.0 + i / 1000, -119.0, 3000, 500 + i,
                         None, None, None, None] for i in range(250)], count=250)
STALE = dict(BODY, stale_days=5)
FAILED = {"date": None, "stale_days": None, "error": "SNODAS for 2026-12-15 could not be fetched.",
          "rows": [], "columns": COLUMNS, "count": 0, "attribution": None, "note": None}

PRELUDE = r"""
function PointPrimitiveCollection() { this.points = []; this.isPPC = true; }
PointPrimitiveCollection.prototype.add = function (o) { this.points.push(o); return o; };
Cesium.PointPrimitiveCollection = PointPrimitiveCollection;
var STORE = {};
this.localStorage = { getItem: function (k) { return k in STORE ? STORE[k] : null; },
  setItem: function (k, v) { STORE[k] = String(v); } };
var BODY = __BODY__;
var MANY = __MANY__;
var STALE = __STALE__;
var FAILED = __FAILED__;
var OPENED = [];
this.SDASummit = { open: function (p) { OPENED.push(p); return Promise.resolve(null); } };
var v = makeViewer();
var mount = new El('div');
document.body.appendChild(mount);
var ctx = { viewer: v, mount: mount, api: '', isStatic: false };
function panelRoot() { return mount.children[0]; }
function status() { return byClass(mount, 'csn-status')[0].textContent; }
function head() { return byClass(mount, 'csn-head')[0].textContent; }
function rows() {
  return byTag(byTag(mount, 'TBODY')[0], 'TR').map(function (tr) {
    return tr.children.map(function (td) { return td.textContent; });
  });
}
function names() { return rows().map(function (r) { return r[0]; }); }
function asked() {
  return REQUESTS.filter(function (u) { return u.indexOf('/api/snow/california') === 0; }).length;
}
function selects() { return byTag(mount, 'SELECT'); }
function boxes() {
  return byTag(mount, 'INPUT').filter(function (i) {
    return i.getAttribute('type') === 'checkbox';
  });
}
function layers() { return v.scene.primitives.list.filter(function (p) { return p.isPPC; }); }
async function opened() {
  SDACaSnow.init(ctx);
  route('/api/snow/california', BODY);
  panelRoot().sdaOnOpen();
  await settle();
}
"""

SCENARIOS: dict[str, str] = {}

SCENARIOS["pure"] = """
var recs = SDACaSnow.records(BODY);
return {
  n: recs.length, first: recs[0], nullElev: recs[4].elev_m,
  depthIn: SDACaSnow.fmtDepth(1234, 'in'), depthCm: SDACaSnow.fmtDepth(1234, 'cm'),
  small: SDACaSnow.fmtDepth(50, 'in'), none: SDACaSnow.fmtDepth(null, 'in'),
  up: SDACaSnow.fmtChange(400, 'cm'), down: SDACaSnow.fmtChange(-55, 'in'),
  zero: SDACaSnow.fmtChange(0, 'in'), nochange: SDACaSnow.fmtChange(null, 'cm'),
  ft: SDACaSnow.fmtElev(4418, 'in'), m: SDACaSnow.fmtElev(4418, 'cm'),
  noelev: SDACaSnow.fmtElev(null, 'cm'),
  bins: [null, 0, 10, 299, 300, 1000, 1999, 2500, 3000, 9000].map(SDACaSnow.binOf),
  labelsIn: SDACaSnow.binLabels('in'), labelsCm: SDACaSnow.binLabels('cm'),
  headline: SDACaSnow.headline(BODY), stale: SDACaSnow.headline(STALE),
  noCols: SDACaSnow.records(
    { rows: [[1, 'X', 36, -118, 1, 2, 3, 4, 5, '2026-12-01']] })[0].season_max_date,
  badRows: SDACaSnow.records({ columns: ['gid'], rows: 'nope' }).length
};
"""

SCENARIOS["rows"] = """
SDACaSnow.init(ctx);
route('/api/snow/california', BODY);
var before = { asked: asked(), table: byTag(mount, 'TABLE')[0].style.display };
panelRoot().sdaOnOpen();
await settle();
var first = { head: head(), rows: rows(), status: status(),
  credit: byClass(mount, 'csn-credit')[0].children.map(function (c) { return c.textContent; }),
  maxTitle: byTag(mount, 'TH')[4].getAttribute('title'),
  stale: byClass(mount, 'csn-head')[0].has('csn-stale') };
panelRoot().sdaOnOpen();
await settle();
var cached = asked();
byTag(mount, 'BUTTON').filter(function (b) {
  return b.textContent === 'Refresh';
})[0].fire('click');
await settle();
return { before: before, first: first, cached: cached, refreshed: asked(),
  collapsed: panelRoot().has('collapsed'), title: byTag(mount, 'H3')[0].textContent,
  state: SDACaSnow.state() };
"""

SCENARIOS["units"] = """
await opened();
var inch = rows()[0];
var unitBtn = function (u) { return byTag(mount, 'BUTTON').filter(function (b) {
  return b.textContent === u; })[0]; };
var pressedIn = unitBtn('in').getAttribute('aria-pressed');
unitBtn('cm').fire('click');
var cm = rows()[0];
var stored = STORE['sda.casnow.units'];
SDACaSnow.init(ctx);
var again = SDACaSnow.state().units;
return { inch: inch, cm: cm, pressedIn: pressedIn, stored: stored, again: again,
  pressedCm: unitBtn('cm').getAttribute('aria-pressed') };
"""

SCENARIOS["filters"] = """
await opened();
var out = { snowy: names() };
boxes()[0].checked = false; boxes()[0].fire('change');
out.all = names();
var q = byTag(mount, 'INPUT').filter(function (i) {
  return i.getAttribute('type') === 'text';
})[0];
q.value = 'MOUNT'; q.fire('input');
out.mount = names();
q.value = ''; q.fire('input');
selects()[0].value = '4000'; selects()[0].fire('change');
out.high = names();
selects()[0].value = '0'; selects()[0].fire('change');
selects()[1].value = 'elev'; selects()[1].fire('change');
out.byElev = names();
selects()[1].value = 'name'; selects()[1].fire('change');
out.byName = names();
selects()[1].value = 'change'; selects()[1].fire('change');
out.byChange = names();
out.changeCells = rows().map(function (r) { return r[3]; });
out.nullRow = rows().filter(function (r) { return r[0] === 'Nameless Knob'; })[0];
SDACaSnow.setFilter({ query: 'zzz' });
out.none = { n: rows().length, status: status() };
out.sorts = selects()[1].children.map(function (o) { return o.value; });
out.elevs = selects()[0].children.map(function (o) { return o.value; });
return out;
"""

SCENARIOS["more"] = """
SDACaSnow.init(ctx);
route('/api/snow/california', MANY);
await SDACaSnow.load();
var more = byTag(mount, 'BUTTON').filter(function (b) { return /^Show /.test(b.textContent); })[0];
var out = { first: rows().length, label: more.textContent, shown: more.style.display };
more.fire('click');
out.second = rows().length;
more.fire('click');
out.third = rows().length; out.hidden = more.style.display;
SDACaSnow.setFilter({ sort: 'name' });
out.reset = rows().length;
return out;
"""

SCENARIOS["click"] = """
await opened();
var tr = byTag(byTag(mount, 'TBODY')[0], 'TR')[0];
tr.fire('click');
var flown = v.camera.flown;
var dest = Cesium.Cartographic.fromCartesian(flown.destination);
window.SDASummit = undefined;
tr.fire('click');
return { opened: OPENED, duration: flown.duration,
  lat: dest.latitude * 180 / Math.PI, lon: dest.longitude * 180 / Math.PI, h: dest.height,
  noSummit: status() };
"""

SCENARIOS["errors"] = """
SDACaSnow.init(ctx);
route('/api/snow/california', FAILED);
await SDACaSnow.load();
var out = { failed: status(), rows: rows().length, error: SDACaSnow.state().error,
  loaded: SDACaSnow.state().loaded };
route('/api/snow/california', BODY);
panelRoot().sdaOnOpen();
await settle();
out.retried = rows().length;
SDACaSnow.init(ctx);
route('/api/snow/california', { detail: 'SNODAS cannot be fetched right now.' }, 503);
await SDACaSnow.load();
out.http = status();
SDACaSnow.init(ctx);
ROUTES.unshift({ prefix: '/api/snow/california', body: {}, status: 0 });
await SDACaSnow.load();
out.offline = status();
SDACaSnow.init(ctx);
route('/api/snow/california', { date: '2026-12-15' });
await SDACaSnow.load();
out.empty = { status: status(), loaded: SDACaSnow.state().loaded };
SDACaSnow.init(ctx);
route('/api/snow/california', STALE);
await SDACaSnow.load();
out.stale = { head: head(), cls: byClass(mount, 'csn-head')[0].has('csn-stale') };
return out;
"""

SCENARIOS["static"] = """
SDACaSnow.init({ viewer: v, mount: mount, api: '', isStatic: true });
route('/api/snow/california', BODY);
var p = panelRoot();
var r = await SDACaSnow.load();
await SDACaSnow.setLayer(true);
return { text: byClass(mount, 'panel-body')[0].textContent, asked: asked(), r: r,
  onOpen: typeof p.sdaOnOpen, tables: byTag(mount, 'TABLE').length,
  inputs: byTag(mount, 'INPUT').length, layers: layers().length,
  title: byTag(mount, 'H3')[0].textContent };
"""

SCENARIOS["layer"] = """
SDACaSnow.init(ctx);
route('/api/snow/california', BODY);
var box = boxes()[1];
var legendHidden = byClass(mount, 'csn-legend')[0].style.display;
box.checked = true; box.fire('change');
await settle();
var col = layers()[0];
var pts = col.points;
var shasta = pts.filter(function (p) { return p.id.name === 'Mount Shasta'; })[0];
var out = { asked: asked(), n: pts.length, ids: pts.map(function (p) { return p.id.type; }),
  colours: pts.map(function (p) { return p.color.css; }),
  legend: byClass(mount, 'csn-key').map(function (k) { return k.textContent; }),
  legendShown: byClass(mount, 'csn-legend')[0].style.display, legendHidden: legendHidden,
  rowsToo: rows().length };
shasta.id.sdaPick({ x: 1, y: 2 });
out.picked = OPENED.map(function (o) { return o.id; });
out.flownOnPick = !!v.camera.flown;
await SDACaSnow.load(true);
out.redrawn = layers().length;
box.checked = false; box.fire('change');
out.after = layers().length;
out.state = SDACaSnow.state().layer;
SDACaSnow.setLayer(true);
await settle();
out.back = layers().length;
SDACaSnow.destroy();
out.destroyed = layers().length;
out.mountEmpty = mount.children.length;
return out;
"""


@pytest.fixture(scope="module")
def ran(tmp_path_factory):
    prelude = (PRELUDE.replace("__BODY__", json.dumps(BODY))
               .replace("__MANY__", json.dumps(MANY))
               .replace("__STALE__", json.dumps(STALE))
               .replace("__FAILED__", json.dumps(FAILED)))
    return run_scenarios(tmp_path_factory.mktemp("casnow"), ["casnow.js"], SCENARIOS, prelude)


def test_pure_parts(ran):
    r = value(ran, "pure")
    assert r["n"] == 6
    assert r["first"]["gid"] == 5332921 and r["first"]["name"] == "Mount Whitney"
    assert r["first"]["season_max_date"] == "2026-12-10" and r["nullElev"] is None
    assert r["depthIn"] == "49 in" and r["depthCm"] == "123 cm"
    assert r["small"] == "2 in" and r["none"] == "--"
    assert r["up"] == "+40 cm" and r["down"] == "-2.2 in" and r["zero"] == "0 in"
    assert r["nochange"] == "--"
    assert r["ft"] == "14495 ft" and r["m"] == "4418 m" and r["noelev"] == "--"
    assert r["bins"] == [-1, -1, 0, 0, 1, 2, 2, 3, 4, 4]
    assert r["labelsCm"] == ["under 30 cm", "30 to 100 cm", "100 to 200 cm", "200 to 300 cm",
                             "300 cm and more"]
    assert r["labelsIn"] == ["under 12 in", "12 to 39 in", "39 to 79 in", "79 to 118 in",
                             "118 in and more"]
    assert r["headline"] == "Snow on 2026-12-15, 6 peaks"
    assert r["stale"] == "Snow on 2026-12-15, 6 peaks, warning: the grid is 5 days old"
    assert r["noCols"] == "2026-12-01" and r["badRows"] == 0


def test_rows_render_lazily_and_are_cached(ran):
    r = value(ran, "rows")
    assert r["before"] == {"asked": 0, "table": "none"}
    first = r["first"]
    assert first["head"] == "Snow on 2026-12-15, 6 peaks" and first["stale"] is False
    # Default: inches, only peaks with snow, deepest first.
    assert first["rows"] == [
        ["Mount Shasta", "14180 ft", "122 in", "+16 in", "122 in"],
        ["Mount Tom", "13652 ft", "71 in", "--", "71 in"],
        ["Mount Whitney", "14495 ft", "49 in", "-2.2 in", "55 in"],
        ["Half Dome", "8835 ft", "9.8 in", "0 in", "12 in"],
    ]
    assert first["status"].startswith("Showing 4 of 4 matching peaks")
    assert first["credit"] == [BODY["attribution"], BODY["note"]]
    assert first["maxTitle"] == "Deepest since 2026-10-01 over 12 cached days"
    assert r["cached"] == 1 and r["refreshed"] == 2
    assert r["collapsed"] is True and r["title"] == "California snow depth"
    assert r["state"]["loaded"] is True and r["state"]["rows"] == 6


def test_unit_toggle_is_kept(ran):
    r = value(ran, "units")
    assert r["inch"] == ["Mount Shasta", "14180 ft", "122 in", "+16 in", "122 in"]
    assert r["cm"] == ["Mount Shasta", "4322 m", "310 cm", "+40 cm", "310 cm"]
    assert r["pressedIn"] == "true" and r["pressedCm"] == "true"
    assert r["stored"] == "cm" and r["again"] == "cm"


def test_filters_and_sorts(ran):
    r = value(ran, "filters")
    assert r["snowy"] == ["Mount Shasta", "Mount Tom", "Mount Whitney", "Half Dome"]
    # Nulls sort last; ties break by name.
    assert r["all"] == ["Mount Shasta", "Mount Tom", "Mount Whitney", "Half Dome",
                        "Mount Diablo", "Nameless Knob"]
    assert r["mount"] == ["Mount Shasta", "Mount Tom", "Mount Whitney", "Mount Diablo"]
    assert r["high"] == ["Mount Shasta", "Mount Tom", "Mount Whitney"]
    assert r["byElev"] == ["Mount Whitney", "Mount Shasta", "Mount Tom", "Half Dome",
                           "Mount Diablo", "Nameless Knob"]
    assert r["byName"] == ["Half Dome", "Mount Diablo", "Mount Shasta", "Mount Tom",
                           "Mount Whitney", "Nameless Knob"]
    assert r["byChange"][:3] == ["Mount Shasta", "Half Dome", "Mount Whitney"]
    assert r["changeCells"] == ["+16 in", "0 in", "-2.2 in", "--", "--", "--"]
    assert r["nullRow"] == ["Nameless Knob", "--", "--", "--", "--"]
    assert r["none"] == {"n": 0, "status": "No peak matches these filters."}
    assert r["sorts"] == ["depth", "elev", "name", "change"]
    assert r["elevs"] == ["0", "2000", "3000", "4000"]


def test_show_more_pages_by_100(ran):
    r = value(ran, "more")
    assert r["first"] == 100 and r["shown"] == ""
    assert r["label"] == "Show 100 more (150 left)"
    assert r["second"] == 200 and r["third"] == 250 and r["hidden"] == "none"
    assert r["reset"] == 100


def test_row_click_flies_and_opens_the_summit(ran):
    r = value(ran, "click")
    assert r["opened"] == [{"id": "gn:5358705", "name": "Mount Shasta", "lat": 41.40919,
                            "lon": -122.19487, "elev_m": 4322, "prom_m": None}]
    assert r["duration"] == 1.6
    assert abs(r["lat"] - 41.40919) < 1e-6 and abs(r["lon"] + 122.19487) < 1e-6
    assert abs(r["h"] - 30000) < 1e-3
    assert r["noSummit"] == "Mountain conditions are not loaded on this page."


def test_failures_show_the_sentence(ran):
    r = value(ran, "errors")
    assert r["failed"] == "SNODAS for 2026-12-15 could not be fetched."
    assert r["rows"] == 0 and r["loaded"] is False
    assert r["error"] == "SNODAS for 2026-12-15 could not be fetched."
    assert r["retried"] == 4
    assert r["http"] == "Snow depth did not load: SNODAS cannot be fetched right now."
    assert r["offline"] == "Snow depth did not load: offline"
    assert r["empty"] == {"status": "Snow depth did not load: the answer had no rows",
                          "loaded": False}
    assert r["stale"]["head"].endswith("warning: the grid is 5 days old")
    assert r["stale"]["cls"] is True


def test_static_mode_does_nothing(ran):
    r = value(ran, "static")
    assert r["text"] == "California snow depth needs the live server."
    assert r["asked"] == 0 and r["r"] is None and r["onOpen"] == "undefined"
    assert r["tables"] == 0 and r["inputs"] == 0 and r["layers"] == 0
    assert r["title"] == "California snow depth"


def test_globe_layer(ran):
    r = value(ran, "layer")
    assert r["legendHidden"] == "none" and r["legendShown"] == ""
    assert r["asked"] == 1 and r["rowsToo"] == 4
    assert r["n"] == 4 and r["ids"] == ["casnow"] * 4
    # Whitney 1234 mm, Shasta 3100, Half Dome 250, Tom 1800.
    assert r["colours"] == ["#3d7bff", "#ff4dd2", "#cfe8ff", "#3d7bff"]
    assert r["legend"][0] == "under 12 in" and len(r["legend"]) == 5
    assert r["picked"] == ["gn:5358705"] and r["flownOnPick"] is False
    assert r["redrawn"] == 1
    assert r["after"] == 0 and r["state"] is False
    assert r["back"] == 1 and r["destroyed"] == 0 and r["mountEmpty"] == 0


def test_page_registers_the_module():
    page = PAGE.read_text(encoding="utf-8")
    assert "{ global: 'SDACaSnow', mount: 'ext-casnow' }" in page
    assert '<div id="ext-casnow"></div>' in page
    assert '<script src="static/js/casnow.js"></script>' in page
    assert "'./static/js/casnow.js'" in (JS_DIR.parent / "sw.js").read_text(encoding="utf-8")
    assert "'ext-casnow'" in (JS_DIR / "earthui.js").read_text(encoding="utf-8")


def test_module_text_is_ascii_and_never_sets_html():
    text = MODULE.read_text(encoding="utf-8")
    assert "innerHTML" not in text
    assert "insertAdjacentHTML" not in text and "outerHTML" not in text
    assert "SDADataLayers" not in text
    assert "collapsed')" not in text.replace("'panel collapsed')", "")
    assert all(ord(ch) < 127 for ch in text), "casnow.js must stay ASCII"
