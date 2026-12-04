# ruff: noqa: E501  (embedded JavaScript)
"""A globe opened in a server's first minute ends up with the whole catalog.

The app serves from the moment it starts, on the cache or with no cache on the 38
bundled element sets, while the first live catalog is still being fetched. A page
opened then used to keep what it was given until its next refresh half an hour
later. The server now says the fetch is still out (``settling``), a route that
builds nothing says when it has ended, and the page asks for the catalog again.

The server half runs the real routes and the real lifespan; the page half lifts
the three functions out of worldview.html and runs them under Node, skipping
cleanly when Node is not installed.
"""

from __future__ import annotations

import asyncio
import json
import re
import shutil
import subprocess
import time
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

import sda.api as api
import sda.routes.worldview as wv
from sda.api import app

PAGE = Path(__file__).resolve().parent.parent / "src" / "sda" / "templates" / "worldview.html"

client = TestClient(app)


# --- the server ---


@pytest.fixture(autouse=True)
def _settling_starts_false(monkeypatch):
    monkeypatch.setattr(api, "_catalog_settling", False)


@pytest.mark.parametrize("settling", [True, False])
def test_the_catalog_says_whether_the_first_fetch_is_still_out(monkeypatch, settling):
    monkeypatch.setattr(api, "_catalog_settling", settling)
    assert client.get("/api/tles").json()["settling"] is settling
    # No download of the group is held, so this is the process catalog again.
    grouped = client.get("/api/tles?group=stations").json()
    assert grouped["source"] == "fallback-catalog"
    assert grouped["settling"] is settling
    assert client.get("/api/tles/status").json() == {
        "count": api.store.count(),
        "settling": settling,
    }


def test_a_group_served_from_its_last_download_says_so_too(monkeypatch):
    async def rows(group):
        return [{"norad_id": 25544}]

    monkeypatch.setattr(wv, "_fetch_group_catalog", rows)
    monkeypatch.setattr(api, "_catalog_settling", True)
    data = client.get("/api/tles?group=stations").json()
    assert data["source"] == "celestrak"
    assert data["settling"] is True


def test_asking_whether_it_has_ended_builds_no_catalog_rows(monkeypatch):
    def never(store):
        raise AssertionError("the status route built the catalog rows")

    monkeypatch.setattr(wv, "_catalog_from_store", never)
    assert client.get("/api/tles/status").status_code == 200


def _quiet_background(monkeypatch) -> None:
    async def nothing():
        return None

    monkeypatch.setattr(api, "_background_refresh_loop", nothing)
    monkeypatch.setattr(api, "_kick_live_screen", lambda: None)
    monkeypatch.delenv("SDA_OFFLINE", raising=False)


def test_settling_from_startup_until_the_fetch_is_dropped_at_shutdown(monkeypatch):
    async def never_answers():
        await asyncio.Event().wait()

    _quiet_background(monkeypatch)
    monkeypatch.setattr(api, "_seed_catalog", never_answers)
    with TestClient(app) as live:
        assert live.get("/api/tles/status").json()["settling"] is True
        assert live.get("/api/tles").json()["settling"] is True
    assert api.catalog_settling() is False


def test_settling_ends_with_the_catalog_fetch_not_with_what_follows_it(monkeypatch):
    """The solar flux is fetched after the catalog and can take ten seconds more."""

    async def brought_nothing():
        return 0

    async def flux_never_answers():
        await asyncio.Event().wait()

    _quiet_background(monkeypatch)
    monkeypatch.setattr(api, "_seed_catalog", brought_nothing)
    monkeypatch.setattr(api, "_fetch_live_f107", flux_never_answers)
    with TestClient(app) as live:
        deadline = time.monotonic() + 5.0
        while live.get("/api/tles/status").json()["settling"] and time.monotonic() < deadline:
            time.sleep(0.01)
        assert live.get("/api/tles/status").json()["settling"] is False


def test_a_fetch_that_raises_is_over_too(monkeypatch):
    async def breaks():
        raise RuntimeError("no catalog today")

    monkeypatch.setattr(api, "_seed_catalog", breaks)
    monkeypatch.setattr(api, "_catalog_settling", True)
    with pytest.raises(RuntimeError):
        asyncio.run(api._initial_live_fetch())
    assert api.catalog_settling() is False


def test_an_offline_start_fetches_nothing_and_is_never_settling(monkeypatch):
    started: list[str] = []

    async def fetch():
        started.append("fetch")

    monkeypatch.setattr(api, "_initial_live_fetch", fetch)
    monkeypatch.setenv("SDA_OFFLINE", "1")
    monkeypatch.setattr(api, "_catalog_settling", True)  # left over from another start
    with TestClient(app) as live:
        assert live.get("/api/tles").json()["settling"] is False
    assert started == []


def test_a_start_whose_fetch_was_replaced_does_not_leave_the_flag_up(monkeypatch):
    """Other tests swap the whole start-up fetch for a stub, which never clears it."""

    async def stub():
        return None

    _quiet_background(monkeypatch)
    monkeypatch.setattr(api, "_initial_live_fetch", stub)
    with TestClient(app):
        pass
    assert api.catalog_settling() is False


# --- the page ---

LIFTED = ("watchCatalogSettling", "sameCatalog", "refreshTLEs", "switchCatalogGroup")
# The builder and the frame, for what a rebuilt catalog does while the layer is off.
BUILDER = ("buildSatCatalog", "postCatalogToWorker", "satEngineFrame", "satOffGapMs")

HARNESS = r"""
'use strict';
const fs = require('fs');
const vm = require('vm');
const input = JSON.parse(fs.readFileSync(0, 'utf8'));

function row(id, epoch) {
  return { norad_id: id, line1: '1 ' + id + ' ' + (epoch || 'a'), line2: '2 ' + id };
}
function held(rows) {
  return rows.map(function (r) { return { noradId: r.norad_id, line1: r.line1, line2: r.line2 }; });
}

// A page holding *rows*, talking to a server whose answers the scenario sets.
function world(rows) {
  const w = { now: 0, ticks: [], cleared: 0, asked: [], built: [], notes: [], catalog: rows,
    status: function () { return { ok: true, body: { settling: true } }; } };
  const box = {
    API: '',
    performance: { now: function () { return w.now; } },
    setInterval: function (fn, ms) { w.ticks.push(fn); w.every = ms; return { n: w.ticks.length }; },
    clearInterval: function (t) { if (t) w.cleared++; },
    $: function () { return null; },
    tleEndpoint: function (group) { return group ? '/api/tles?group=' + group : '/api/tles'; },
    addIntelItem: function (text) { w.notes.push(text); },
    updateCatalogStatus: function () {},
    buildSatCatalog: function (list) { w.built.push(list.length); box.satEngine.sats = held(list); },
    satEngine: { active: true, group: '', source: 'catalog', sats: held(rows), settleTimer: null },
    fetch: function (url) {
      w.asked.push(url);
      if (url === '/api/tles/status') {
        const a = w.status();
        if (a === 'throws') return Promise.reject(new Error('offline'));
        if (a.then) return a;
        return Promise.resolve({ ok: a.ok, json: function () { return Promise.resolve(a.body); } });
      }
      function answer(rows) {
        return { ok: true, json: function () {
          return Promise.resolve({ satellites: rows, source: 'catalog' }); } };
      }
      // With w.holding set, each catalog answer waits to be released, in any order.
      if (w.holding) {
        return new Promise(function (ok, no) {
          w.holding.push(function (rows) {
            if (rows === 'throws') no(new Error('offline')); else ok(answer(rows));
          });
        });
      }
      return Promise.resolve(answer(w.catalog));
    },
  };
  vm.createContext(box);
  vm.runInContext(input.constants + '\n' + input.source, box);
  w.box = box;
  w.tick = function (ms) { w.now += (ms === undefined ? w.every : ms); return w.ticks[0](); };
  w.count = function (url) { return w.asked.filter(function (u) { return u === url; }).length; };
  w.state = function () {
    return { timers: w.ticks.length, watching: box.satEngine.settleTimer !== null, cleared: w.cleared,
      status: w.count('/api/tles/status'), catalog: w.count('/api/tles'), built: w.built.slice(),
      held: box.satEngine.sats.length, notes: w.notes.slice(), every: w.every,
      group: box.satEngine.group, asked: w.asked.slice() };
  };
  return w;
}
function settled(flag) { return { ok: true, body: { settling: flag } }; }

(async function () {
  const out = {};
  const bundled = [row(1), row(2)];
  const whole = [row(1, 'b'), row(2, 'b'), row(3), row(4), row(5)];

  // The download is still out for two answers, then it has ended and brought 5 objects.
  let w = world(bundled);
  w.box.watchCatalogSettling();
  w.box.watchCatalogSettling();
  out.started = w.state();
  await w.tick();
  await w.tick();
  out.still_out = w.state();
  w.catalog = whole;
  w.status = function () { return settled(false); };
  await w.tick();
  out.ended = w.state();

  // It ended and brought nothing: the list is the one already on the globe.
  w = world(bundled);
  w.box.watchCatalogSettling();
  w.status = function () { return settled(false); };
  await w.tick();
  out.nothing_new = w.state();

  // The server cannot be reached, or answers with an error, for as long as the page waits.
  for (const [name, answer] of [['unreachable', 'throws'], ['erroring', { ok: false, body: {} }]]) {
    w = world(bundled);
    w.box.watchCatalogSettling();
    w.status = function () { return answer; };
    w.catalog = whole;
    await w.tick();
    const early = w.state();
    await w.tick(input.giveUp - 2 * w.every);
    const before = w.state();
    await w.tick();
    out[name] = { early: early, before: before, after: w.state() };
  }

  // Two answers are on their way at once, and both say it has ended.
  w = world(bundled);
  w.box.watchCatalogSettling();
  w.catalog = whole;
  const release = [];
  w.status = function () {
    return new Promise(function (ok) {
      release.push(function () {
        ok({ ok: true, json: function () { return Promise.resolve({ settling: false }); } });
      });
    });
  };
  const first = w.tick();
  const second = w.tick();
  release.forEach(function (go) { go(); });
  await first;
  await second;
  out.overlap = w.state();

  // What counts as the same catalog.
  w = world(bundled);
  const same = w.box.sameCatalog;
  out.same = {
    identical: same([row(1), row(2)]),
    newer_elements: same([row(1), row(2, 'b')]),
    line2_only: same([row(1), Object.assign(row(2), { line2: '2 2 moved' })]),
    reordered: same([row(2), row(1)]),
    one_more: same([row(1), row(2), row(3)]),
    one_fewer: same([row(1)]),
  };

  // The half-hourly refresh keeps what it has when the server has nothing else.
  w = world(bundled);
  const kept = await w.box.refreshTLEs();
  w.catalog = whole;
  const changed = await w.box.refreshTLEs();
  w.box.satEngine.active = false;
  const idle = await w.box.refreshTLEs();
  out.refresh = { kept: kept, changed: changed, idle: idle, state: w.state() };

  // A group is chosen while a refresh of the whole catalog is out, and is answered first.
  w = world(bundled);
  w.holding = [];
  const slow = w.box.refreshTLEs();
  let pick = w.box.switchCatalogGroup('stations');
  w.holding[1]([row(7)]);
  await pick;
  w.holding[0](whole);
  out.overtaken = { refreshed: await slow, state: w.state() };

  // The same, with the refresh being the one the watch makes when the download has ended.
  w = world(bundled);
  w.box.watchCatalogSettling();
  w.status = function () { return settled(false); };
  w.holding = [];
  const last = w.tick();
  await new Promise(function (go) { setImmediate(go); });
  const waiting = w.holding.length;
  pick = w.box.switchCatalogGroup('stations');
  w.holding[1]([row(7)]);
  await pick;
  w.holding[0](whole);
  await last;
  out.overtaken_watch = { waiting: waiting, state: w.state() };

  // Two groups chosen one after the other; the first is answered last, or fails last.
  for (const [name, late] of [['two_choices', [row(7)]], ['first_choice_fails', 'throws']]) {
    w = world(bundled);
    w.holding = [];
    const one = w.box.switchCatalogGroup('stations');
    const two = w.box.switchCatalogGroup('gps-ops');
    w.holding[1]([row(8), row(9)]);
    await two;
    w.holding[0](late);
    await one;
    out[name] = w.state();
  }

  // One group, another, then the first again; the very first request ends last.
  for (const [name, late] of [['back_again', [row(6)]], ['back_again_first_fails', 'throws']]) {
    w = world(bundled);
    w.holding = [];
    const one = w.box.switchCatalogGroup('stations');
    const two = w.box.switchCatalogGroup('gps-ops');
    const three = w.box.switchCatalogGroup('stations');
    w.holding[1]([row(8), row(9)]);
    await two;
    w.holding[2]([row(7)]);
    await three;
    w.holding[0](late);
    await one;
    out[name] = w.state();
  }

  // The satellites layer is off, as it is when the page opens, and the catalog is replaced.
  out.layer_off = (function () {
    const posted = [];
    let now = 1000;
    const box = {
      performance: { now: function () { return now; } },
      Cesium: {
        Color: { fromCssColorString: function () { return {}; }, fromAlpha: function () { return {}; } },
        Cartesian3: { fromDegrees: function () { return {}; } },
        NearFarScalar: function () {},
      },
      satellite: { twoline2satrec: function () { return {}; }, gstime: function () { return 0; },
        propagate: function () { return null; } },
      detectionMode: false, SAT_PT_SIZE: 4, SAT_PT_SIZE_DETECT: 6,
      window: {}, layerState: { satellites: false }, roster: [], camState: { mode: 'free' },
      clearSatSelection: function () {}, renderRoster: function () {},
      applyPendingShareSelection: function () {}, sendServerTrackSubscription: function () {},
      rebuildSatLabels: function () {}, updateRosterReadouts: function () {},
      simNow: function () { return new Date(0); },
      satrecFor: function (s) { return s.satrec; },
      updateSatPosition: function () { posted.push('main thread'); },
      satEngine: {
        active: true, sats: [], byNoradId: {}, cursor: 0, batchDivisor: 1, lastLabelRebuild: 0,
        points: { removeAll: function () {}, add: function (o) { return o; } },
        labels: { removeAll: function () {} },
        worker: { postMessage: function (m) { posted.push(m.type); } },
        workerReady: false, workerFailed: false, workerPending: false, workerBuffer: null,
        workerLastPost: 0, workerHz: 20, catalogPostedAt: null,
      },
    };
    vm.createContext(box);
    vm.runInContext(input.frameConstants + '\n' + input.builder, box);
    const e = box.satEngine;
    function frame(at) { now = at; box.satEngineFrame(); }
    function answered() { e.workerReady = true; e.workerPending = false; }
    const seen = {};

    box.buildSatCatalog(bundled);
    answered();
    frame(1300);                      // the first positions of the page
    e.workerPending = false;
    frame(1400);                      // layer off: nothing more for the idle gap
    seen.first_load = posted.slice();

    now = 5000;
    box.buildSatCatalog(whole);       // 3.7 s into a 20 s gap
    frame(5100);                      // the worker is still reading it
    seen.reading = posted.slice();
    answered();
    frame(5300);
    seen.ready = posted.slice();
    e.workerPending = false;
    frame(5400);
    frame(5300 + input.idleGap - 1);
    seen.gap_resumes = posted.slice();
    frame(5300 + input.idleGap);
    seen.next = posted.slice();
    return seen;
  })();

  process.stdout.write(JSON.stringify(out));
})();
"""


def _braced(page: str, start: int) -> str:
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
    found = re.search(rf"\n((?:async )?function {name}\()", page)
    assert found, f"the page has no function {name}"
    return _braced(page, found.start(1))


@pytest.fixture(scope="module")
def page() -> str:
    return PAGE.read_text(encoding="utf-8")


@pytest.fixture(scope="module")
def run(page) -> dict:
    if shutil.which("node") is None:
        pytest.skip("node is not installed")
    constants = re.findall(r"\nvar (CATALOG_SETTLE_\w+ = [^;\n]+;)", page)
    assert len(constants) == 2, constants
    give_up = re.search(r"CATALOG_SETTLE_GIVE_UP_MS = ([^;]+);", page).group(1)
    assert re.fullmatch(r"[\d *]+", give_up), give_up
    frame_constants = re.findall(r"\nvar ((?:SAT_OFF_\w+|SAT_WORKER_WAIT_MS) = \d+;)", page)
    assert len(frame_constants) == 3, frame_constants
    payload = {
        "constants": "\n".join("var " + line for line in constants),
        "source": "\n".join(_function_source(page, name) for name in LIFTED),
        "frameConstants": "\n".join("var " + line for line in frame_constants),
        "builder": "\n".join(_function_source(page, name) for name in BUILDER),
        "idleGap": int(re.search(r"\nvar SAT_OFF_IDLE_MS = (\d+);", page).group(1)),
        "giveUp": eval(give_up),  # noqa: S307 - digits, spaces and * only, checked above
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


def test_the_page_says_it_is_waiting_and_watches_once(run):
    started = run["started"]
    assert started["timers"] == 1  # asked to watch twice
    assert started["watching"] is True
    assert started["every"] == 5000
    assert started["notes"] == ["The server is still downloading its catalog: 2 objects so far"]


def test_while_the_download_is_out_only_the_light_route_is_asked(run):
    still = run["still_out"]
    assert (still["status"], still["catalog"]) == (2, 0)
    assert still["watching"] is True
    assert still["built"] == []


def test_when_it_ends_the_catalog_is_asked_for_once_and_the_watch_stops(run):
    ended = run["ended"]
    assert (ended["status"], ended["catalog"]) == (3, 1)
    assert ended["built"] == [5]
    assert ended["held"] == 5
    assert ended["watching"] is False
    assert ended["cleared"] == 1
    assert ended["notes"][-1] == "TLE catalog refreshed: 5 objects"


def test_a_download_that_brought_nothing_rebuilds_nothing_and_says_so(run):
    nothing = run["nothing_new"]
    assert nothing["catalog"] == 1
    assert nothing["built"] == []
    assert nothing["watching"] is False
    assert nothing["notes"][-1] == "The server's download brought nothing new: 2 objects"


@pytest.mark.parametrize("server", ["unreachable", "erroring"])
def test_a_server_that_never_says_is_asked_for_the_catalog_at_the_limit(run, server):
    case = run[server]
    assert case["early"]["watching"] is True
    assert case["early"]["catalog"] == 0
    # One tick short of the limit it is still only being asked whether it has ended.
    assert case["before"]["watching"] is True
    assert case["before"]["catalog"] == 0
    assert case["after"]["watching"] is False
    assert case["after"]["catalog"] == 1
    assert case["after"]["built"] == [5]


def test_two_answers_at_once_fetch_the_catalog_once(run):
    overlap = run["overlap"]
    assert overlap["status"] == 2
    assert overlap["catalog"] == 1
    assert overlap["built"] == [5]
    assert overlap["cleared"] == 1


def test_the_same_catalog_is_the_same_objects_order_and_element_sets(run):
    assert run["same"] == {
        "identical": True,
        "newer_elements": False,
        "line2_only": False,
        "reordered": False,
        "one_more": False,
        "one_fewer": False,
    }


def test_the_regular_refresh_keeps_a_catalog_the_server_has_not_changed(run):
    refresh = run["refresh"]
    assert (refresh["kept"], refresh["changed"], refresh["idle"]) == (False, True, False)
    assert refresh["state"]["built"] == [5]  # once, for the changed list
    assert refresh["state"]["catalog"] == 2  # the idle engine asked for nothing


def test_a_refresh_answered_after_a_group_was_chosen_does_not_put_the_old_list_back(run):
    """refreshTLEs read the group when its answer came, not when it asked. A group chosen in
    between and answered first was then replaced by the whole catalog under its own name."""
    overtaken = run["overtaken"]
    assert overtaken["refreshed"] is False
    assert overtaken["state"]["asked"] == ["/api/tles", "/api/tles?group=stations"]
    assert overtaken["state"]["built"] == [1]
    assert (overtaken["state"]["group"], overtaken["state"]["held"]) == ("stations", 1)


def test_the_watch_says_nothing_about_a_download_when_a_group_was_chosen_meanwhile(run):
    watch = run["overtaken_watch"]
    assert watch["waiting"] == 1  # the watch's own request was out when the group was chosen
    assert watch["state"]["built"] == [1]
    assert watch["state"]["watching"] is False
    assert watch["state"]["notes"] == [
        "The server is still downloading its catalog: 2 objects so far",
        "Catalog: 1 objects from catalog",
    ]


@pytest.mark.parametrize("case", ["two_choices", "first_choice_fails"])
def test_the_later_of_two_group_choices_is_the_one_shown(run, case):
    state = run[case]
    assert state["asked"] == ["/api/tles?group=stations", "/api/tles?group=gps-ops"]
    assert state["built"] == [2]
    assert (state["group"], state["held"]) == ("gps-ops", 2)
    assert state["notes"] == ["Catalog: 2 objects from catalog"]


@pytest.mark.parametrize("case", ["back_again", "back_again_first_fails"])
def test_a_group_chosen_again_is_answered_by_its_latest_request_only(run, case):
    """Compared by name, the first request for a group chosen twice passed for the latest:
    its late failure wrote "fetch failed" over the list on the globe, and its late answer
    built that list a second time, which drops the selection."""
    state = run[case]
    assert len(state["asked"]) == 3
    assert state["built"] == [1]  # not the two of the choice in between, and only once
    assert (state["group"], state["held"]) == ("stations", 1)
    assert state["notes"] == ["Catalog: 1 objects from catalog"]


def test_a_replaced_catalog_gets_its_first_positions_at_once_with_the_layer_off(run):
    """With the layer off positions are asked for every 20 s. A list that has just replaced
    another has none, and used to wait out whatever was left of that gap (11 and 14 s when
    measured), with nothing for search, the sky view or what's here to read meanwhile."""
    seen = run["layer_off"]
    assert seen["first_load"] == ["catalog", "positions"]
    assert seen["reading"] == ["catalog", "positions", "catalog"]
    assert seen["ready"] == ["catalog", "positions", "catalog", "positions"]
    # And then the slow pace again: nothing until a whole gap after those.
    assert seen["gap_resumes"] == seen["ready"]
    assert seen["next"] == seen["ready"] + ["positions"]


def test_the_page_watches_when_its_first_catalog_says_settling(page):
    start = _function_source(page, "initSatEngine")
    assert "if (data.settling) watchCatalogSettling();" in start
    # After the catalog is on the globe, so the count in the note is the one shown.
    assert start.index("buildSatCatalog(data.satellites)") < start.index("watchCatalogSettling()")
