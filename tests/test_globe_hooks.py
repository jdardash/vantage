"""Hooks the globe page gives its static/js modules, run for real in Node.

A module can hide a set of satellites by setting ``hidden`` on the engine's
records; the page promises that every propagation path keeps a hidden dot
hidden, and that an object with no position is never drawn. The page also
announces a selection, the end of one, and the opening and closing of the
conjunction detail panel as DOM events.

The code under test is lifted out of worldview.html and executed against stubs:
functions by name, the detail panel as its whole section, and the satellite
record as the literal the catalog builder writes, so a field the page starts at
zero starts at zero here too.

They skip cleanly when Node is not installed.
"""

import json
import re
import shutil
import subprocess
from pathlib import Path

import pytest

PAGE = Path(__file__).resolve().parent.parent / "src" / "sda" / "templates" / "worldview.html"

pytestmark = pytest.mark.skipif(shutil.which("node") is None, reason="node is not installed")

LIFTED = (
    "applyWorkerPositions",
    "updateSatPosition",
    "refreshSatVisibility",
    "applyServerTrack",
    "releaseServerTracked",
    "satEngineFrame",
    "postCatalogToWorker",
    "initSatWorker",
    "satWorkerGone",
)

PANEL_SECTION = ("// ===== CONJUNCTION DETAIL PANEL =====", "// ===== TIMELINE STRIP =====")
RECORD_OPENS = "var s = {\n      noradId: rec.norad_id"

HARNESS = r"""
'use strict';
const fs = require('fs');
const vm = require('vm');

const input = JSON.parse(fs.readFileSync(0, 'utf8'));
const rejections = [];
process.on('unhandledRejection', function (e) { rejections.push(String(e && e.name)); });

function makeWorld() {
  const box = {
    Float32Array: Float32Array,
    Cesium: {
      Math: { toDegrees: function (r) { return r * 180 / Math.PI; } },
      Cartesian3: {
        fromRadians: function (lon, lat, h) { return { lon: lon, lat: lat, h: h }; },
        fromDegrees: function (lon, lat, h) { return { lon: lon, lat: lat, h: h }; },
      },
    },
    satellite: {
      propagate: function (satrec) {
        return satrec.fails ? null : { position: { x: 7000, y: 0, z: 0 } };
      },
      eciToGeodetic: function () { return { longitude: 0.5, latitude: 0.25, height: 600 }; },
      degreesLat: function (r) { return r * 180 / Math.PI; },
      degreesLong: function (r) { return r * 180 / Math.PI; },
    },
    satrecFor: function (s) { return s.satrec || null; },
    satEngine: {
      sats: [], byNoradId: {}, workerPending: true, workerBuffer: null, lastLabelRebuild: 99,
      workerReady: true,
    },
    layerState: { satellites: true },
    serverTrack: { tracked: {}, lastCount: 0, lastMessage: 0, state: 'live' },
    setServerTrackState: function () {},
    performance: { now: function () { return 0; } },
  };
  vm.createContext(box);
  vm.runInContext(input.source, box);
  return box;
}

// One record, built from the page's own literal and given the point the page adds.
function sat(extra) {
  const s = vm.runInNewContext('(' + input.record + ')', {
    rec: { norad_id: 1, name: 'OBJECT', regime: 'LEO', line1: '', line2: '' },
    color: {},
    satrec: null,
  });
  s.point = { show: false, position: null };
  return Object.assign(s, extra || {});
}
function shows(sats) { return sats.map(function (s) { return s.point.show; }); }
function floats(values) { return new Float32Array(values).buffer; }

const out = {};

// Worker path: one plain dot, one hidden, one with no SGP4 solution.
(function () {
  const box = makeWorld();
  const sats = [sat(), sat({ hidden: true }), sat()];
  box.satEngine.sats = sats;
  box.applyWorkerPositions({
    buffer: floats([0.1, 0.2, 500, 7.6, 0.3, 0.4, 600, 7.5, NaN, 0, 0, 0]), count: 3,
  });
  out.worker = {
    shows: shows(sats),
    hiddenStillTracked: sats[1].lastAlt === 600 && sats[1].point.position !== null,
  };
  // The filter changes its mind; nothing has ticked yet.
  sats[0].hidden = true;
  sats[1].hidden = false;
  box.refreshSatVisibility();
  out.refresh = { shows: shows(sats), lastLabelRebuild: box.satEngine.lastLabelRebuild };
})();

// A catalog that has only just loaded: a module sets its flags before anything
// has been propagated, which is what sda:catalog-loaded invites it to do.
(function () {
  const box = makeWorld();
  const sats = [sat(), sat({ hidden: true }), sat()];
  box.satEngine.sats = sats;
  box.refreshSatVisibility();
  out.fresh = { shows: shows(sats) };
})();

// An object that had a position and then lost its solution, on both paths.
(function () {
  const box = makeWorld();
  const viaWorker = sat();
  box.satEngine.sats = [viaWorker];
  box.applyWorkerPositions({ buffer: floats([0.1, 0.2, 500, 7.6]), count: 1 });
  const workerFirst = viaWorker.point.show;
  box.applyWorkerPositions({ buffer: floats([NaN, 0, 0, 0]), count: 1 });

  const viaFallback = sat({ satrec: {} });
  box.updateSatPosition(viaFallback, new Date(0), 0);
  const fallbackFirst = viaFallback.point.show;
  viaFallback.satrec = { fails: true };
  box.updateSatPosition(viaFallback, new Date(0), 0);

  box.satEngine.sats = [viaWorker, viaFallback];
  box.refreshSatVisibility();
  out.lost = { before: [workerFirst, fallbackFirst], after: shows([viaWorker, viaFallback]) };
})();

// Main-thread fallback path.
(function () {
  const box = makeWorld();
  const plain = sat({ satrec: {} });
  const hidden = sat({ satrec: {}, hidden: true });
  const broken = sat({ satrec: { fails: true } });
  [plain, hidden, broken].forEach(function (s) { box.updateSatPosition(s, new Date(0), 0); });
  out.fallback = { shows: shows([plain, hidden, broken]), hiddenAlt: hidden.lastAlt };
  plain.hidden = true;
  hidden.hidden = false;
  box.satEngine.sats = [plain, hidden, broken];
  box.refreshSatVisibility();
  out.fallback.refreshed = shows([plain, hidden, broken]);
})();

// Server track feed: it owns the dots it is subscribed to, and nothing local
// ever propagates them, so the feed alone gives them a position.
(function () {
  const box = makeWorld();
  const a = sat({ noradId: 1 });
  const b = sat({ noradId: 2, hidden: true });
  box.satEngine.sats = [a, b];
  box.satEngine.byNoradId = { 1: a, 2: b };
  const payload = {
    subscribed: [1, 2],
    satellites: [
      { norad_id: 1, lat: 10, lon: 20, alt_km: 500 },
      { norad_id: 2, lat: -10, lon: 40, alt_km: 700 },
    ],
  };
  box.applyServerTrack(payload);
  const first = shows([a, b]);
  a.hidden = true;
  b.hidden = false;
  box.refreshSatVisibility();
  const afterRefresh = shows([a, b]);
  box.applyServerTrack(payload);
  const second = shows([a, b]);
  a.hidden = false;
  box.layerState.satellites = false;
  box.applyServerTrack(payload);
  out.server = {
    first: first,
    afterRefresh: afterRefresh,
    second: second,
    layerOff: shows([a, b]),
    owned: a.serverTracked && b.serverTracked,
    hiddenStillTracked: a.lastAlt === 500 && a.point.position !== null,
  };
})();

// Start-up: the worker has been sent the catalog and has not answered yet.
(function () {
  function world(worker) {
    const box = makeWorld();
    const w = { box: box, now: 1000, built: 0, posted: [], sats: [sat(), sat(), sat()] };
    box.performance = { now: function () { return w.now; } };
    box.SAT_WORKER_WAIT_MS = input.wait;
    box.simNow = function () { return new Date(0); };
    box.satellite.gstime = function () { return 0; };
    box.rebuildSatLabels = function () {};
    box.updateRosterReadouts = function () {};
    box.satrecFor = function (s) { w.built++; return s.satrec || (s.satrec = {}); };
    Object.assign(box.satEngine, {
      active: true, sats: w.sats, batchDivisor: 1, cursor: 0, lastLabelRebuild: 0,
      worker: worker ? { postMessage: function (m) { w.posted.push(m.type); } } : null,
      workerReady: false, workerFailed: false, workerPending: false, workerLastPost: 0,
      workerHz: 20, catalogPostedAt: null,
    });
    if (worker) box.postCatalogToWorker();
    w.frame = function (at) { w.now = at; box.satEngineFrame(); };
    w.state = function () {
      return { built: w.built, shows: shows(w.sats), posted: w.posted.slice() };
    };
    return w;
  }
  out.startup = {};

  let w = world(true);
  w.frame(1016);
  out.startup.waiting = w.state();
  w.frame(1000 + input.wait - 1);
  out.startup.late = w.state();
  w.box.satEngine.workerReady = true;
  w.frame(1000 + input.wait + 500);
  out.startup.answered = w.state();

  w = world(true);
  w.frame(1000 + input.wait + 1);
  out.startup.gave_up = w.state();

  w = world(true);
  w.box.satEngine.workerFailed = true;
  w.frame(1016);
  out.startup.failed = w.state();

  w = world(false);
  w.frame(1016);
  out.startup.no_worker = w.state();

  // The group is switched while the worker still owes positions for the old catalog.
  w = world(true);
  w.box.satEngine.workerReady = true;
  w.frame(1016);
  w.box.postCatalogToWorker();
  const old = floats([0.1, 0.2, 400, 7.6, 0.3, 0.4, 800, 7.4, 0.5, 0.6, 900, 7.3]);
  w.box.applyWorkerPositions({ buffer: old, count: 3 });
  w.frame(1100);
  out.startup.stale = Object.assign(w.state(), {
    alts: w.sats.map(function (s) { return s.lastAlt; }),
    pending: w.box.satEngine.workerPending,
    kept: w.box.satEngine.workerBuffer === old,
  });
  w.box.satEngine.workerReady = true;
  w.box.applyWorkerPositions({ buffer: floats([0.1, 0.2, 550, 7.6]), count: 1 });
  out.startup.fresh = { shows: shows(w.sats), alt: w.sats[0].lastAlt };

  // The worker script loaded but its SGP4 library did not: it says so in every reply.
  (function () {
    const box = makeWorld();
    const said = [];
    let made = null;
    box.WORKER_URL = '/static/js/sgp4-worker.js';
    box.Worker = function () { made = this; this.postMessage = function () {}; };
    box.setPropSource = function (t) { said.push(t); };
    box.addIntelItem = function (t) { said.push(t); };
    Object.assign(box.satEngine, { worker: null, workerFailed: false, workerReady: false });
    box.initSatWorker();
    made.onmessage({ data: { type: 'error', message: 'unknown norad id 5' } });
    const afterOne = box.satEngine.workerFailed;
    made.onmessage({ data: { type: 'error', fatal: true, message: 'no library' } });
    made.onmessage({ data: { type: 'error', fatal: true, message: 'no library' } });
    out.startup.no_library = { afterOne: afterOne, failed: box.satEngine.workerFailed,
      said: said };
  })();
})();

// The conjunction detail panel, the whole section of the page.
function makePanel() {
  const els = {};
  const seen = [];
  const plots = [];
  const scripts = [];
  function el() {
    const classes = new Set();
    return {
      children: [], style: {}, textContent: '', className: '',
      classList: {
        add: function (c) { classes.add(c); },
        remove: function (c) { classes.delete(c); },
        contains: function (c) { return classes.has(c); },
      },
      replaceChildren: function () { this.children = []; },
      appendChild: function (c) { this.children.push(c); },
    };
  }
  const box = {
    RISK_COLORS: { HIGH: '#ff8800' },
    IS_STATIC: true,
    API: '',
    openConjunction: null,
    $: function (id) { return els[id] || (els[id] = el()); },
    CustomEvent: function (type, init) {
      this.type = type;
      this.detail = init ? init.detail : undefined;
    },
  };
  box.window = box;
  box.document = {
    createElement: el,
    // A script the page asks for after it has loaded lands here; the test plays the network.
    head: {
      appendChild: function (tag) {
        tag.remove = function () { tag.removed = true; };
        scripts.push(tag);
      },
    },
    // What a listener finds when it asks the page which event is open.
    dispatchEvent: function (e) {
      const open = vm.runInContext('openConjunction', box);
      seen.push({
        type: e.type,
        detail: e.detail ? e.detail.primary : null,
        open: open ? open.primary : null,
      });
    },
  };
  vm.createContext(box);
  vm.runInContext(input.panel, box);
  return { box: box, els: els, seen: seen, plots: plots, scripts: scripts };
}

function conjunction(primary, more) {
  return Object.assign({
    risk: 'HIGH', miss_distance_km: 0.8, relative_velocity_km_s: 12.1, pc: 1e-4,
    primary: primary, secondary: 99999,
    pc_history: [{ hours_before_tca: 24, pc: 1e-6 }, { hours_before_tca: 1, pc: 1e-4 }],
  }, more || {});
}

function says(panel, id) {
  const kids = panel.els[id] ? panel.els[id].children : [];
  return kids.length ? kids[0].textContent : '';
}

function openOne(panel, primary, more) {
  let threw = null;
  panel.plots.length = 0;
  try {
    panel.box.openConjunctionDetail(conjunction(primary, more));
  } catch (e) { threw = e.name; }
  const open = vm.runInContext('openConjunction', panel.box);
  return {
    threw: threw,
    visible: panel.els['conj-detail'].classList.contains('visible'),
    open: open ? open.primary : null,
    seen: panel.seen.splice(0),
    plots: panel.plots.slice(),
    says: { bplane: says(panel, 'cd-bplane'), trend: says(panel, 'cd-pc-trend') },
  };
}

(function () {
  const panel = makePanel();
  const working = {
    newPlot: function (id) { panel.plots.push(id); },
    purge: function () {},
  };
  out.panel = {};

  panel.box.Plotly = working;
  out.panel.with_charts = openOne(panel, 11111);

  // The operator clicks another event; the chart library never arrived (it
  // comes from a CDN) or has gone.
  delete panel.box.Plotly;
  out.panel.library_missing = openOne(panel, 22222);

  panel.box.Plotly = {
    newPlot: function () { throw new Error('no canvas'); },
    purge: function () {},
  };
  out.panel.draw_throws = openOne(panel, 33333);

  panel.box.Plotly = working;
  out.panel.charts_back = openOne(panel, 44444);

  panel.box.closeConjunctionDetail();
  const open = vm.runInContext('openConjunction', panel.box);
  out.close = {
    seen: panel.seen.splice(0),
    open: open,
    visible: panel.els['conj-detail'].classList.contains('visible'),
  };
})();

// The chart library is not on the page until the first chart asks for it.
function turn() { return new Promise(function (resolve) { setImmediate(resolve); }); }
function chartsSay(panel) {
  return { bplane: says(panel, 'cd-bplane'), trend: says(panel, 'cd-pc-trend') };
}
// Records which event a chart was drawn for: the b-plane's fifth trace carries the miss.
function recording(panel) {
  return {
    newPlot: function (id, traces) {
      panel.plots.push(id === 'cd-bplane' ? id + ' ' + traces[4].text[0] : id);
    },
    purge: function () {},
  };
}

const later = (async function () {
  out.lazy = {};

  // It arrives while a second event is open, one whose trend box holds a message.
  let panel = makePanel();
  const first = openOne(panel, 51, { miss_distance_km: 0.051 });
  out.lazy.first = {
    plots: first.plots,
    says: first.says,
    asked: panel.scripts.map(function (tag) {
      return { src: tag.src, integrity: tag.integrity, crossOrigin: tag.crossOrigin };
    }),
  };
  openOne(panel, 52, { miss_distance_km: 0.052, co_orbiting: 'docked' });
  out.lazy.asked_once = panel.scripts.length;
  panel.box.Plotly = recording(panel);
  panel.scripts[0].onload();
  await turn();
  out.lazy.arrived = { plots: panel.plots.slice(), says: chartsSay(panel) };
  // From here a chart is drawn at once, and nothing more is asked for.
  const next = openOne(panel, 53, { miss_distance_km: 0.053 });
  out.lazy.afterwards = { plots: next.plots, says: next.says, asked: panel.scripts.length };

  // It cannot be fetched; the next event asks again and gets it.
  panel = makePanel();
  openOne(panel, 61);
  panel.scripts[0].onerror();
  await turn();
  out.lazy.failed = { plots: panel.plots.slice(), says: chartsSay(panel) };
  out.lazy.failed_tag_removed = panel.scripts[0].removed === true;
  openOne(panel, 62, { miss_distance_km: 0.062 });
  out.lazy.asked_again = panel.scripts.length;
  panel.box.Plotly = recording(panel);
  panel.scripts[1].onload();
  await turn();
  out.lazy.recovered = { plots: panel.plots.slice(), says: chartsSay(panel) };

  // One box gave up on a fetch that failed, the other asked again in the same event
  // (the trend is drawn after its history arrives) and got it: both charts are drawn.
  panel = makePanel();
  openOne(panel, 81, { miss_distance_km: 0.081 });
  panel.scripts[0].onerror();
  await turn();
  panel.box.drawChart('cd-pc-trend', [{ x: [1], y: [1] }], {});
  out.lazy.split_before = chartsSay(panel);
  panel.box.Plotly = recording(panel);
  panel.scripts[1].onload();
  await turn();
  out.lazy.split = { plots: panel.plots.slice(), says: chartsSay(panel) };
  // A box told something else since is not drawn over by a chart it was owed.
  panel = makePanel();
  openOne(panel, 82);
  panel.scripts[0].onerror();
  await turn();
  panel.box.drawChart('cd-pc-trend', [{ x: [1], y: [1] }], {});
  panel.box.showChartMessage('cd-bplane', 'SOMETHING NEWER');
  panel.box.Plotly = recording(panel);
  panel.scripts[1].onload();
  await turn();
  out.lazy.owed_but_stale = { plots: panel.plots.slice(), says: chartsSay(panel) };

  // The file arrives and is not the chart library.
  panel = makePanel();
  openOne(panel, 71);
  panel.scripts[0].onload();
  await turn();
  out.lazy.empty = { plots: panel.plots.slice(), says: chartsSay(panel) };
})();

// A chart drawn from an async function fails as a rejection, a turn later.
later.then(turn).then(function () {
  out.rejections = rejections;
  process.stdout.write(JSON.stringify(out));
});
"""


def _braced(page: str, start: int) -> str:
    """The text from *start* to the brace that closes the first one opened after it."""
    depth = 0
    for at in range(page.index("{", start), len(page)):
        if page[at] == "{":
            depth += 1
        elif page[at] == "}":
            depth -= 1
            if depth == 0:
                return page[start : at + 1]
    raise AssertionError(f"nothing closes the brace opened after {page[start : start + 40]!r}")


def _function_source(page: str, name: str) -> str:
    """The text of one top-level ``function name(...) { ... }`` from the page."""
    return _braced(page, page.index(f"\nfunction {name}(") + 1)


def _record_literal(page: str) -> str:
    """The object the catalog builder makes for every satellite, as the page writes it."""
    return _braced(page, page.index("{", page.index(RECORD_OPENS)))


@pytest.fixture(scope="module")
def page() -> str:
    return PAGE.read_text(encoding="utf-8")


@pytest.fixture(scope="module")
def run(page) -> dict:
    opens, closes = PANEL_SECTION
    payload = {
        "wait": int(re.search(r"\nvar SAT_WORKER_WAIT_MS = (\d+);", page).group(1)),
        "source": "\n".join(_function_source(page, name) for name in LIFTED),
        "record": _record_literal(page),
        "panel": page[page.index(opens) : page.index(closes)],
    }
    done = subprocess.run(
        ["node", "-e", HARNESS],
        input=json.dumps(payload),
        capture_output=True,
        text=True,
        encoding="utf-8",
        timeout=60,
        check=False,
    )
    assert done.returncode == 0, done.stderr[-2000:]
    return json.loads(done.stdout)


def test_worker_positions_keep_a_hidden_dot_hidden(run):
    assert run["worker"]["shows"] == [True, False, False]
    # Hidden is a display choice: search and selection still need its position.
    assert run["worker"]["hiddenStillTracked"] is True


def test_refresh_applies_new_flags_without_waiting_for_a_tick(run):
    # The third object never had a solution, so it stays off whatever its flag says.
    assert run["refresh"]["shows"] == [False, True, False]
    assert run["refresh"]["lastLabelRebuild"] == 0, "labels must be rebuilt for the new set"


def test_refresh_before_the_first_tick_draws_nothing(run):
    """A new record sits at 0N 0E until it is propagated. Showing it there puts the
    whole catalog in one dot off the coast of Ghana."""
    assert run["fresh"]["shows"] == [False, False, False]


def test_refresh_keeps_an_object_that_lost_its_solution_off(run):
    assert run["lost"]["before"] == [True, True], "both had a position to begin with"
    assert run["lost"]["after"] == [False, False]


def test_main_thread_fallback_honours_the_flag_too(run):
    assert run["fallback"]["shows"] == [True, False, False]
    assert run["fallback"]["hiddenAlt"] == 600
    assert run["fallback"]["refreshed"] == [False, True, False]


def test_server_track_feed_honours_the_flag(run):
    server = run["server"]
    assert server["owned"] is True
    assert server["first"] == [True, False]
    assert server["second"] == [False, True], "the flag is read on every message"
    assert server["hiddenStillTracked"] is True
    assert server["layerOff"] == [False, False]


def test_the_dots_wait_for_the_worker_to_read_the_catalog(run):
    """The main thread used to propagate the whole catalog itself in the 0.7 s the worker
    takes to read it: three blocked frames at start-up and a second copy of every record."""
    start = run["startup"]
    nothing = {"built": 0, "shows": [False] * 3, "posted": ["catalog"]}
    assert start["waiting"] == nothing
    assert start["late"] == nothing, "inside the limit it still waits"
    assert start["answered"] == {"built": 0, "shows": [False] * 3,
                                 "posted": ["catalog", "positions"]}


def test_a_worker_that_does_not_answer_is_not_waited_for_past_the_limit(run):
    start = run["startup"]
    here = {"built": 3, "shows": [True] * 3}
    assert start["gave_up"] == {**here, "posted": ["catalog"]}
    assert start["failed"] == {**here, "posted": ["catalog"]}
    assert start["no_worker"] == {**here, "posted": []}


def test_positions_worked_out_for_the_previous_catalog_are_not_drawn(run):
    """A request still out when the group is switched is answered for the old list, where
    slot i is another object. Nothing overwrites it while the dots wait for the worker."""
    stale = run["startup"]["stale"]
    assert stale["shows"] == [False] * 3 and stale["alts"] == [0] * 3
    assert stale["built"] == 0 and stale["pending"] is False
    assert stale["kept"] is True, "the buffer goes back with the next request"
    assert run["startup"]["fresh"] == {"shows": [True, False, False], "alt": 550}


def test_a_worker_without_its_library_is_given_up_on_at_once(run):
    """It answered every catalog with an error and was waited for the whole limit."""
    gone = run["startup"]["no_library"]
    assert gone["afterOne"] is False, "one request's error is not the worker's end"
    assert gone["failed"] is True
    assert gone["said"] == [
        "MAIN THREAD",
        "SGP4 worker unavailable; propagating on the main thread",
    ]


def test_refresh_shows_a_dot_only_the_server_feed_has_placed(run):
    assert run["server"]["afterRefresh"] == [False, True]


def test_opening_the_detail_panel_sets_the_event_before_announcing_it(run):
    opened = run["panel"]["with_charts"]
    assert opened["threw"] is None
    assert opened["visible"] is True
    # A listener asks getConjunction() from inside the event, so it must already answer.
    assert opened["seen"] == [{"type": "sda:conjunction-open", "detail": 11111, "open": 11111}]
    assert opened["plots"] == ["cd-bplane", "cd-pc-trend"]
    assert opened["says"] == {"bplane": "", "trend": ""}


@pytest.mark.parametrize(("case", "asked"), [("library_missing", 22222), ("draw_throws", 33333)])
def test_a_chart_that_cannot_draw_does_not_leave_the_previous_event_open(run, case, asked):
    """The panel on screen and the event the modules act on must be the same one.
    Before this held, a blocked chart library left the avoidance actions aimed at
    the pair opened earlier."""
    opened = run["panel"][case]
    assert opened["threw"] is None
    assert opened["visible"] is True
    assert opened["open"] == asked
    assert opened["seen"] == [{"type": "sda:conjunction-open", "detail": asked, "open": asked}]
    assert opened["plots"] == []
    assert opened["says"]["bplane"], "the empty chart box has to say why it is empty"
    assert opened["says"]["trend"]


def test_charts_return_once_the_library_does(run):
    opened = run["panel"]["charts_back"]
    assert opened["open"] == 44444
    assert opened["plots"] == ["cd-bplane", "cd-pc-trend"]
    # The message a failed draw left behind must not sit beside the chart.
    assert opened["says"] == {"bplane": "", "trend": ""}


def test_no_chart_failure_is_left_as_an_unhandled_rejection(run):
    assert run["rejections"] == []


LOADING = {"bplane": "LOADING CHART...", "trend": "LOADING CHART..."}
UNAVAILABLE = ("CHART UNAVAILABLE. The chart library did not load; "
               "the figures above are unaffected.")


def test_the_chart_library_is_asked_for_at_the_first_chart_not_by_the_page(run, page):
    """3.6 MB of script only the conjunction detail panel uses."""
    assert "<script src=\"https://cdn.plot.ly" not in page
    first = run["lazy"]["first"]
    assert first["plots"] == [] and first["says"] == LOADING
    assert len(first["asked"]) == 1
    tag = first["asked"][0]
    assert tag["src"] == "https://cdn.plot.ly/plotly-2.27.0.min.js"
    assert re.fullmatch(r"sha384-[A-Za-z0-9+/]{64}", tag["integrity"])
    assert tag["crossOrigin"] == "anonymous", "a hash is only checked on a CORS answer"


def test_a_chart_that_waited_for_the_library_is_drawn_for_the_event_now_open(run):
    lazy = run["lazy"]
    assert lazy["asked_once"] == 1, "a second event must not ask for the library again"
    # The first event's charts are not drawn over the second's, and the second's trend
    # box keeps what it was told (a docked pair has no trend) instead of an old chart.
    assert lazy["arrived"]["plots"] == ["cd-bplane Miss: 0.052 km"]
    assert lazy["arrived"]["says"]["bplane"] == ""
    assert lazy["arrived"]["says"]["trend"].startswith("NO Pc TREND")
    assert lazy["afterwards"] == {
        "plots": ["cd-bplane Miss: 0.053 km", "cd-pc-trend"],
        "says": {"bplane": "", "trend": ""},
        "asked": 1,
    }


def test_a_library_that_could_not_be_fetched_is_asked_for_again(run):
    lazy = run["lazy"]
    assert lazy["failed"] == {"plots": [], "says": {"bplane": UNAVAILABLE, "trend": UNAVAILABLE}}
    assert lazy["failed_tag_removed"] is True, "a dead tag per failed try piles up in the head"
    assert lazy["asked_again"] == 2
    assert lazy["recovered"] == {
        "plots": ["cd-bplane Miss: 0.062 km", "cd-pc-trend"],
        "says": {"bplane": "", "trend": ""},
    }
    assert lazy["empty"] == {"plots": [], "says": {"bplane": UNAVAILABLE, "trend": UNAVAILABLE}}


def test_a_box_that_gave_up_gets_its_chart_when_a_later_fetch_succeeds(run):
    lazy = run["lazy"]
    assert lazy["split_before"] == {"bplane": UNAVAILABLE, "trend": "LOADING CHART..."}
    assert sorted(lazy["split"]["plots"]) == ["cd-bplane Miss: 0.081 km", "cd-pc-trend"]
    assert lazy["split"]["says"] == {"bplane": "", "trend": ""}
    assert lazy["owed_but_stale"] == {
        "plots": ["cd-pc-trend"],
        "says": {"bplane": "SOMETHING NEWER", "trend": ""},
    }


def test_closing_the_detail_panel_clears_and_announces(run):
    assert run["close"] == {
        "seen": [{"type": "sda:conjunction-close", "detail": None, "open": None}],
        "open": None,
        "visible": False,
    }


def test_a_selection_is_announced(page):
    select = _function_source(page, "selectSatellite")
    assert "new CustomEvent('sda:satellite-selected'" in select
    assert "detail: { noradId: noradId, name: s.name }" in select


def test_dropping_a_selection_is_announced_once_it_is_dropped(page):
    """A filter that showed a hidden satellite only because it was selected has to
    hear when that stops, and must find the selection already cleared when it does."""
    clear = _function_source(page, "clearSatSelection")
    announce = "new CustomEvent('sda:satellite-deselected'"
    assert clear.count(announce) == 1
    assert "detail: { noradId: prevId }" in clear
    assert clear.index("satEngine.selectedId = null;") < clear.index(announce)
    # No selection, no event: selectSatellite() calls this on every pick.
    assert clear.index("if (prevId != null) {") < clear.index(announce)
    select = _function_source(page, "selectSatellite")
    assert select.index("clearSatSelection();") < select.index("'sda:satellite-selected'")


def test_a_replaced_catalog_is_announced(page):
    status = _function_source(page, "updateCatalogStatus")
    assert "new CustomEvent('sda:catalog-loaded'" in status
    assert "detail: { count: satEngine.sats.length }" in status


def test_modules_get_the_hooks_and_the_mounts(page):
    init = _function_source(page, "initExtensions")
    for hook in ("simNow: simNow", "refreshSatVisibility: refreshSatVisibility",
                 "getConjunction:", "getConjunctions:"):
        assert hook in init, hook
    for mount in ("ext-categories", "ext-isscam", "ext-conjactions", "ext-cameras",
                  "ext-skyview", "ext-aurora", "ext-nasaimagery", "ext-summit", "ext-dossier",
                  "ext-spaceweather", "ext-weather", "ext-maptools", "ext-peaks",
                  "ext-maritime", "ext-intel", "ext-aviation", "ext-infra", "ext-orbitviz",
                  "ext-viewmode", "ext-camwall", "ext-omnisearch", "ext-whatshere",
                  "ext-models", "ext-visuals", "ext-clouds", "ext-tour", "ext-presentation",
                  "ext-conflict"):
        assert page.count(f'<div id="{mount}"></div>') == 1, mount


def test_panel_mounts_sit_in_the_sidebar(page):
    """A module panel mounted outside the controls sidebar is hidden or stranded:
    on 2026-11-19 four mounts were found inside the conjunction drawer, which is
    shown only with an open event. ext-conjactions belongs in that drawer."""
    import re

    start = page.index('<aside id="controls"')
    end = page.index("</aside>", start)
    outside = [m.group(1) for m in re.finditer(r'<div id="(ext-[a-z0-9]+)"></div>', page)
               if not start < m.start() < end and m.group(1) != "ext-conjactions"]
    assert outside == []



def test_layer_toggles_pass_the_toggle_state_they_were_given(page):
    """toggleLayer(layer, enabled) is the only name in scope for the new state. A branch
    that passed some other name (``on``) threw a ReferenceError and left that layer dead."""
    body = _function_source(page, "toggleLayer")
    calls = re.findall(r"\.setEnabled\(([^)]*)\)", body)
    assert calls, "no module toggles found in toggleLayer"
    assert all(arg.strip() == "enabled" for arg in calls), calls


def test_a_background_field_never_hides_what_lies_under_it(page):
    """The aurora oval is a shell at 110 km over everything north of 20 degrees. A click
    that lands on it first looks beneath (drillPick) for anything that is not a field,
    and only a click on bare oval opens the oval's card, with the click position."""
    start = page.index("handler.setInputAction(function(click) {")
    body = page[start : page.index("Cesium.ScreenSpaceEventType.LEFT_CLICK", start)]
    assert body.index("sdaBackground") < body.index("picked.id.type === 'satellite'")
    assert "scene.drillPick(click.position" in body and "!p.id.sdaBackground" in body
    assert "picked.id.sdaPick(click.position)" in body
    assert "showInfoCard: showInfoCard" in page


def _object_literal(src: str, start: int) -> str:
    """The balanced ``{...}`` that opens at or after ``start``."""
    i = src.index("{", start)
    depth = 0
    for j in range(i, len(src)):
        if src[j] == "{":
            depth += 1
        elif src[j] == "}":
            depth -= 1
            if depth == 0:
                return src[i : j + 1]
    raise AssertionError("unbalanced literal")


def test_everything_the_page_draws_has_a_name(page):
    """A click on an entity reports its name, so an unnamed one reads "Unknown
    entity". The browser audit of 2026-11-19 found two: the 150 orbit lines and the
    spokes of each sensor's field of regard."""
    unnamed = []
    for m in re.finditer(r"entities\.add\(\{", page):
        lit = _object_literal(page, m.start())
        if "name:" not in lit:
            unnamed.append(page.count("\n", 0, m.start()) + 1)
    assert unnamed == [], f"entities without a name at worldview.html lines {unnamed}"


def test_an_orbit_line_selects_its_satellite(page):
    start = page.index("handler.setInputAction(function(click) {")
    body = page[start : page.index("Cesium.ScreenSpaceEventType.LEFT_CLICK", start)]
    orbit = body.index("orbitNoradOf(picked.id)")
    assert orbit < body.index("selectEntity(picked.id)")
    assert "selectSatellite(orbitNoradOf(picked.id))" in body
    assert page.count("properties: { type: 'orbit', norad_id:") == 5


def test_a_sensor_field_of_regard_lets_clicks_through(page):
    """The fields of regard cover thousands of kilometres; aircraft and ships inside
    one must still answer a click, and the field itself says what it is."""
    draw = page[page.index("function drawSensorLayer()") :]
    draw = draw[: draw.index("\n}\n")]
    assert draw.count(".sdaBackground = true") == 2  # the field and its spokes
    assert draw.count("detail_rows: sensorRows(sensor)") == 2
    assert "concat(sensorRows(sensor))" in draw
    rows = page[page.index("function sensorRows(sensor)") :]
    for label in ("'KIND'", "'POSITION'", "'RANGE'", "'SOURCE'"):
        assert label in rows[: rows.index("\n}\n")]
