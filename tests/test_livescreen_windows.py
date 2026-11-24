"""The live screen's windowed run: the look-ahead tiled into windows, merged once.

The live screen runs find_conjunctions over half-hour windows (in worker processes
on the server) instead of one long window, to bound time and memory on the full
catalog. These tests pin that the tiling has no gap, that the merge keeps every
approach exactly once, and that the windowed screen reports what one long run does.
"""

from __future__ import annotations

from datetime import UTC, datetime, timedelta

import pytest

from sda.conjunction import find_conjunctions
from sda.demo_tles import DEMO_TLE_TEXT
from sda.livescreen import (
    COARSE_STEP_SECONDS,
    catalog_text,
    live_screen_workers,
    merge_window_events,
    pair_within_fn,
    screen_in_windows,
    time_windows,
)
from sda.tle_store import TLEStore

T0 = datetime(2026, 11, 20, 12, 0, 0, tzinfo=UTC)


def ev(p, s, tca, miss=5.0, risk="LOW", co=None):
    return {"primary_norad_id": p, "secondary_norad_id": s, "tca": tca.isoformat(),
            "miss_distance_km": miss, "risk": risk, "co_orbiting": co}


def test_time_windows_tile_without_gap():
    windows = time_windows(T0, 6.0, 0.5)
    assert len(windows) == 12
    assert windows[0][0] == T0
    for (a, ha), (b, _) in zip(windows, windows[1:], strict=False):
        assert a + timedelta(hours=ha) == b
    last, hl = windows[-1]
    assert last + timedelta(hours=hl) == T0 + timedelta(hours=6)
    # An uneven look-ahead is split evenly, never with a sliver or a gap at the end.
    uneven = time_windows(T0, 1.25, 0.5)
    assert len(uneven) == 3 and all(h == pytest.approx(1.25 / 3) for _, h in uneven)
    assert time_windows(T0, 0.2, 0.5) == [(T0, 0.2)]


def test_merge_keeps_one_report_of_an_edge_approach():
    edge = T0 + timedelta(minutes=30)
    merged = merge_window_events([
        [ev(1, 2, edge + timedelta(seconds=0.4), miss=3.2)],
        [ev(2, 1, edge + timedelta(seconds=0.5), miss=3.1)],
    ])
    assert len(merged) == 1 and merged[0]["miss_distance_km"] == 3.1


def test_merge_never_joins_distinct_approaches():
    # Same pair twice in one window (two dips), and the same pair a minute apart
    # in two windows: all three are separate approaches.
    merged = merge_window_events([
        [ev(1, 2, T0, miss=4.0), ev(1, 2, T0 + timedelta(seconds=1), miss=4.5)],
        [ev(1, 2, T0 + timedelta(minutes=1), miss=6.0)],
    ])
    assert len(merged) == 3


def test_merge_reports_a_docked_pair_once_and_sorts_by_risk():
    merged = merge_window_events([
        [ev(5, 6, T0, miss=0.0, risk="CRITICAL", co="docked"), ev(7, 8, T0, risk="LOW")],
        [ev(5, 6, T0 + timedelta(minutes=30), miss=0.0, risk="CRITICAL", co="docked"),
         ev(9, 10, T0 + timedelta(minutes=40), miss=0.7, risk="HIGH")],
    ])
    assert [(e["primary_norad_id"], e["risk"]) for e in merged] == [
        (5, "CRITICAL"), (9, "HIGH"), (7, "LOW")]
    assert merged[0]["tca"] == T0.isoformat()


def test_workers_env(monkeypatch):
    monkeypatch.setenv("SDA_LIVE_SCREEN_WORKERS", "0")
    assert live_screen_workers() == 0
    monkeypatch.setenv("SDA_LIVE_SCREEN_WORKERS", "64")
    assert live_screen_workers() == 8
    monkeypatch.setenv("SDA_LIVE_SCREEN_WORKERS", "x")
    assert 1 <= live_screen_workers() <= 4
    monkeypatch.delenv("SDA_LIVE_SCREEN_WORKERS")
    assert 1 <= live_screen_workers() <= 4


def test_catalog_text_round_trips_names_and_order():
    store = TLEStore()
    store.load_from_text(DEMO_TLE_TEXT)
    copy = TLEStore()
    assert copy.load_from_text(catalog_text(store.get_all())) == store.count()
    assert [(r.norad_id, r.name, r.line1, r.line2) for r in copy.get_all()] == [
        (r.norad_id, r.name, r.line1, r.line2) for r in store.get_all()]


def _window_events(store, start, hours, km):
    return [
        {"primary_norad_id": e.primary, "secondary_norad_id": e.secondary,
         "tca": e.tca.isoformat(), "miss_distance_km": e.miss_distance_km,
         "risk": e.risk.value, "co_orbiting": e.co_orbiting}
        for e in find_conjunctions(store, hours=hours, threshold_km=km, start=start,
                                   coarse_step_seconds=COARSE_STEP_SECONDS)
    ]


def test_windowed_screen_reports_what_one_long_run_does():
    """Recall: half-hour windows find every approach a single 2 h run finds, once."""
    store = TLEStore()
    store.load_from_text(DEMO_TLE_TEXT)
    start = datetime(2026, 3, 22, 0, 0, tzinfo=UTC)
    single = _window_events(store, start, 2.0, 50.0)
    windowed = screen_in_windows(store, _window_events, start, 2.0, 50.0, workers=0)
    assert single, "the demo catalog gave no approaches to compare"

    def key(e):
        a, b = sorted((e["primary_norad_id"], e["secondary_norad_id"]))
        return a, b

    assert sorted(map(key, single)) == sorted(map(key, windowed))
    by_pair = {}
    for e in windowed:
        by_pair.setdefault(key(e), []).append(e)
    for e in single:
        matches = by_pair[key(e)]
        tca = datetime.fromisoformat(e["tca"])
        if e["co_orbiting"] == "docked":
            # A docked pair is 0 km apart throughout; both report it at the start.
            assert [m["miss_distance_km"] for m in matches] == [e["miss_distance_km"]]
            continue
        best = min(matches, key=lambda m: abs(datetime.fromisoformat(m["tca"]) - tca))
        assert abs((datetime.fromisoformat(best["tca"]) - tca).total_seconds()) < 1.0
        assert best["miss_distance_km"] == pytest.approx(e["miss_distance_km"], abs=1e-3)


def test_merge_joins_a_stretch_across_the_edge_only_when_it_crosses_it():
    """A co-orbiting pair within the threshold through an edge is one approach."""
    edge = T0 + timedelta(minutes=30)
    windows = [
        [ev(3, 4, T0 + timedelta(minutes=2), miss=9.0),
         ev(3, 4, T0 + timedelta(minutes=20), miss=0.4, co="co-orbiting")],
        [ev(3, 4, T0 + timedelta(minutes=50), miss=0.3, co="co-orbiting")],
    ]
    asked = []

    def stays(a, b, t0, t1):
        asked.append((a, b, t0, t1))
        return True

    merged = merge_window_events(windows, [edge], stays)
    # The whole span from the earlier report through the edge to the later one.
    assert asked == [(3, 4, T0 + timedelta(minutes=20), T0 + timedelta(minutes=50))]
    assert sorted(e["miss_distance_km"] for e in merged) == [0.3, 9.0]
    # Above the threshold somewhere in that span: two stretches, both kept.
    apart = merge_window_events(windows, [edge], lambda a, b, t0, t1: False)
    assert sorted(e["miss_distance_km"] for e in apart) == [0.3, 0.4, 9.0]


def _checksum(stem):
    return str((sum(int(c) for c in stem if c.isdigit()) + stem.count("-")) % 10)


def _oscillating_iss_pair():
    """The ISS and a copy 0.0004 more eccentric: their separation swings between
    about 2.7 and 5.4 km once an orbit, so at 5 km they are in and out of the
    threshold, a separate approach every orbit (SGP4, from 2026-03-22 06:00 UTC:
    within 5 km over 478-2428 s and 3264-5215 s, above it in between)."""
    store = TLEStore()
    store.load_from_text(DEMO_TLE_TEXT)
    iss = store.get(25544)
    line1 = iss.line1[:2] + "99001" + iss.line1[7:68]
    line2 = iss.line2[:2] + "99001" + iss.line2[7:68]
    ecc = int(line2[26:33]) + 4000
    line2 = line2[:26] + f"{ecc:07d}" + line2[33:68]
    store.load_from_text(
        f"ISS COPY\n{line1 + _checksum(line1)}\n{line2 + _checksum(line2)}\n"
    )
    return store


def test_merge_keeps_a_separate_approach_after_the_edge():
    """Within at the edge is not enough: an excursion above the threshold between
    the two reports makes them two approaches, and both are kept."""
    store = _oscillating_iss_pair()
    t0 = datetime(2026, 3, 22, 6, 0, tzinfo=UTC)
    within = pair_within_fn(store, 5.0)

    def at(seconds):
        return t0 + timedelta(seconds=seconds)

    edge = at(3800)
    # The pair is within 5 km at the edge (the old merge test passed here) ...
    assert within(25544, 99001, edge, edge)
    # ... but not all the way from the first stretch's report to the second's.
    assert not within(25544, 99001, at(1500), at(4600))
    assert within(25544, 99001, at(3500), at(4600))

    separate = [
        [ev(25544, 99001, at(1500), miss=2.8, co="co-orbiting")],
        [ev(25544, 99001, at(4600), miss=2.9, co="co-orbiting")],
    ]
    kept = merge_window_events(separate, [edge], within)
    assert sorted(e["miss_distance_km"] for e in kept) == [2.8, 2.9]

    # One stretch through the edge (3264-5215 s) is still reported once.
    one = [
        [ev(25544, 99001, at(3500), miss=2.8, co="co-orbiting")],
        [ev(25544, 99001, at(4600), miss=2.9, co="co-orbiting")],
    ]
    joined = merge_window_events(one, [edge], within)
    assert [e["miss_distance_km"] for e in joined] == [2.8]


def test_pair_within_fn_fails_safe_on_a_missing_object():
    within = pair_within_fn(_oscillating_iss_pair(), 50.0)
    t0 = datetime(2026, 3, 22, 6, 0, tzinfo=UTC)
    assert within(25544, 99001, t0, t0 + timedelta(minutes=10))
    assert not within(25544, 424242, t0, t0 + timedelta(minutes=10))


def test_worker_processes_report_what_the_server_process_does():
    """The pool path (spawned workers, catalog sent as text) gives the same events."""
    from sda.routes.conjlive import screen_window

    store = TLEStore()
    store.load_from_text(DEMO_TLE_TEXT)
    start = datetime(2026, 3, 22, 0, 0, tzinfo=UTC)
    here = screen_in_windows(store, screen_window, start, 1.0, 50.0, workers=0)
    pooled = screen_in_windows(store, screen_window, start, 1.0, 50.0, workers=2)
    assert here, "the demo catalog gave no approaches in an hour"
    assert pooled == here


def test_a_failed_window_fails_the_screen():
    """Never a partial sky: the live screen then keeps its last good events."""
    store = TLEStore()
    store.load_from_text(DEMO_TLE_TEXT)

    def second_window_breaks(store, start, hours, km):
        if start > T0:
            raise RuntimeError("window broke")
        return []

    with pytest.raises(RuntimeError, match="window broke"):
        screen_in_windows(store, second_window_breaks, T0, 1.0, 10.0, workers=0)


def test_merge_span_reaches_back_one_window_not_to_the_first():
    """A pair inside the threshold all look-ahead long: each edge checks the span from
    the previous window's own report, so the cost is linear in the window count."""
    windows = time_windows(T0, 6.0, 0.5)
    edges = [start for start, _ in windows[1:]]
    reports = [[ev(3, 4, start + timedelta(minutes=15), miss=2.0 if k == 0 else 3.0,
                   co="co-orbiting")] for k, (start, _) in enumerate(windows)]
    spans = []

    def stays(a, b, t0, t1):
        spans.append((t0, t1))
        return True

    merged = merge_window_events(reports, edges, stays)
    # One approach, the smallest miss of the stretch (window 0's) kept.
    assert [e["miss_distance_km"] for e in merged] == [2.0]
    assert len(spans) == len(edges)
    for k, (t0, t1) in enumerate(spans):
        assert t0 == windows[k][0] + timedelta(minutes=15)
        assert t1 - t0 == timedelta(minutes=30)
