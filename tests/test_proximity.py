"""Neighbours search (sda.proximity) and its route.

Recall is checked against the independent dense reference of
tests/test_screening_recall.py (SGP4 every 5 s, every approach refined on a 1 s
grid): the neighbours of the busiest object there must be exactly the objects
the reference finds within 10 km of it. Offline and deterministic.
"""

from __future__ import annotations

from collections import Counter
from datetime import UTC, datetime, timedelta

import numpy as np
import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

from sda import proximity
from sda.proximity import ProximityResult, neighbours
from sda.routes import relmotion as routes
from tests.test_screening_recall import HOURS as REF_HOURS
from tests.test_screening_recall import START as REF_START
from tests.test_screening_recall import THRESHOLD_KM, _dense_reference, _store


@pytest.fixture(scope="module")
def store():
    return _store()


@pytest.fixture(scope="module")
def reference(store) -> list[dict]:
    return _dense_reference(store)


def _most_common_id(ref: list[dict]) -> int:
    counts = Counter(nid for r in ref for nid in r["pair"])
    return min(counts, key=lambda nid: (-counts[nid], nid))


def test_neighbours_match_the_dense_reference(store, reference):
    primary = _most_common_id(reference)
    want = {nid for r in reference if primary in r["pair"] for nid in r["pair"]} - {primary}
    assert want, "the reference case must give the primary some neighbours"
    got = neighbours(store, primary, start=REF_START, hours=REF_HOURS, radius_km=THRESHOLD_KM)
    assert isinstance(got, ProximityResult) and not got.truncated
    assert {h.norad_id for h in got.hits} == want
    for hit in got.hits:
        best = min(r["miss"] for r in reference if {primary, hit.norad_id} == r["pair"])
        assert hit.range_km == pytest.approx(best, abs=1e-3)
        assert np.linalg.norm(hit.ric_km) == pytest.approx(hit.range_km, abs=2e-3)


def test_every_object_of_the_reference_is_found_as_a_neighbour(store, reference):
    # Every pair the reference finds, seen from each side, and every object
    # with no reference approach has no neighbours. The gate does filter: far
    # fewer objects than the catalog reach the refinement.
    candidates = []
    for tle in store.get_all():
        nid = tle.norad_id
        want = {m for r in reference if nid in r["pair"] for m in r["pair"]} - {nid}
        got = neighbours(store, nid, start=REF_START, hours=REF_HOURS, radius_km=THRESHOLD_KM)
        assert {h.norad_id for h in got.hits} == want, nid
        candidates.append(got.candidates)
    assert max(candidates) < store.count() // 2


def test_object_the_gate_cannot_screen_is_kept_for_refinement(store, monkeypatch):
    # An invalid sample on any interval keeps the object for the full screen.
    real = proximity._coarse_grid

    def broken(tles, start, hours, step):
        pos, valid, times, dt = real(tles, start, hours, step)
        valid = valid.copy()
        valid[-1, 5] = False
        return pos, valid, times, dt

    monkeypatch.setattr(proximity, "_coarse_grid", broken)
    tles = store.get_all()
    margins = proximity._gate_block(tles[:4], REF_START, REF_HOURS, 1.0, 60.0)
    assert margins[-1] == -np.inf
    assert np.all(np.isfinite(margins[:-1]))


def test_truncation_is_reported(store, reference, monkeypatch):
    primary = _most_common_id(reference)
    monkeypatch.setattr(proximity, "_gate_block",
                        lambda tles, *a, **k: np.full(len(tles) - 1, -1.0))
    got = neighbours(store, primary, start=REF_START, hours=0.1, radius_km=1.0,
                     max_candidates=3)
    assert got.truncated and got.candidates == 3


def test_bad_arguments(store):
    with pytest.raises(KeyError):
        neighbours(store, 1, start=REF_START)
    first = store.get_all()[0].norad_id
    for kwargs in ({"hours": 0.0}, {"radius_km": -1.0}, {"step_s": 301.0}, {"step_s": 0.0}):
        with pytest.raises(ValueError):
            neighbours(store, first, start=REF_START, **kwargs)


@pytest.fixture
def client(store, monkeypatch) -> TestClient:
    monkeypatch.setattr(routes, "_store", lambda: store)
    routes._proximity_cache.clear()
    app = FastAPI()
    app.include_router(routes.router)
    return TestClient(app)


def test_proximity_route(client, reference):
    primary = _most_common_id(reference)
    r = client.get(f"/api/proximity/{primary}",
                   params={"hours": REF_HOURS, "radius_km": THRESHOLD_KM,
                           "start": REF_START.isoformat()})
    assert r.status_code == 200
    body = r.json()
    assert body["primary"]["norad_id"] == primary and body["truncated"] is False
    want = {nid for x in reference if primary in x["pair"] for nid in x["pair"]} - {primary}
    assert {h["norad_id"] for h in body["hits"]} == want
    hit = body["hits"][0]
    assert set(hit) >= {"norad_id", "name", "tca", "range_km", "ric_km",
                        "relative_velocity_km_s", "co_located"}
    assert "incomplete" not in body["note"]
    # Cached: the same minute answers without screening again.
    again = client.get(f"/api/proximity/{primary}",
                       params={"hours": REF_HOURS, "radius_km": THRESHOLD_KM,
                               "start": (REF_START + timedelta(seconds=20)).isoformat()})
    assert again.json() == body


def test_proximity_route_limits(client):
    first = 70000
    assert client.get(f"/api/proximity/{first}", params={"hours": 25}).status_code == 422
    assert client.get(f"/api/proximity/{first}", params={"radius_km": 201}).status_code == 422
    assert client.get("/api/proximity/1").status_code == 404


def test_start_defaults_to_now(client, monkeypatch):
    seen = {}

    def fake(store, norad_id, *, start, hours, radius_km):
        seen["start"] = start
        return ProximityResult(norad_id, [], 0, False)

    monkeypatch.setattr(routes, "neighbours", fake)
    body = client.get("/api/proximity/70000").json()
    assert body["hits"] == [] and abs(seen["start"] - datetime.now(UTC)) < timedelta(minutes=2)


# --- safety review 2026-11-23 ----------------------------------------------------


def _sentinel_event():
    from sda.models import ConjunctionEvent, RiskLevel

    return ConjunctionEvent(
        primary=1, secondary=2, primary_name="SENTINEL A", secondary_name="SENTINEL B",
        tca=REF_START, miss_distance_km=0.1, relative_velocity_km_s=12.0,
        risk=RiskLevel.CRITICAL,
    )


def test_neighbours_leave_the_conjunction_history_alone(store, reference):
    # One neighbours search runs many per-pair sub-screens; none of their
    # events may enter the shared history behind GET /conjunctions/history.
    from sda import conjunction

    saved = list(conjunction._conjunction_history)
    conjunction._conjunction_history.clear()
    try:
        sentinel = _sentinel_event()
        conjunction._conjunction_history.append(sentinel)
        before = list(conjunction._conjunction_history)
        primary = _most_common_id(reference)
        got = neighbours(store, primary, start=REF_START, hours=REF_HOURS,
                         radius_km=THRESHOLD_KM)
        assert got.hits, "the search must refine something for this test to bite"
        after = list(conjunction._conjunction_history)
        assert len(after) == len(before) == 1
        assert after[0] is sentinel
        assert conjunction.get_conjunction_history()[0].risk.value == "CRITICAL"
    finally:
        conjunction._conjunction_history.clear()
        conjunction._conjunction_history.extend(saved)


def test_find_conjunctions_still_records_by_default(store, reference):
    from sda import conjunction

    primary = _most_common_id(reference)
    other = next(nid for r in reference if primary in r["pair"] for nid in r["pair"]
                 if nid != primary)
    saved = list(conjunction._conjunction_history)
    conjunction._conjunction_history.clear()
    try:
        quiet = conjunction.find_conjunctions(
            store, norad_ids=[primary, other], hours=REF_HOURS, threshold_km=THRESHOLD_KM,
            start=REF_START, compute_probability=False, record_history=False)
        assert quiet and len(conjunction._conjunction_history) == 0
        loud = conjunction.find_conjunctions(
            store, norad_ids=[primary, other], hours=REF_HOURS, threshold_km=THRESHOLD_KM,
            start=REF_START, compute_probability=False)
        assert len(conjunction._conjunction_history) == len(loud) == len(quiet)
    finally:
        conjunction._conjunction_history.clear()
        conjunction._conjunction_history.extend(saved)


def _fake_gate(margins_by_index):
    def gate(tles, *a, **k):
        return np.array([margins_by_index(i) for i in range(len(tles) - 1)], dtype=float)
    return gate


def test_truncation_ranks_unscreenable_objects_after_real_close_approaches(
    store, reference, monkeypatch
):
    # Objects 0..4 the gate could not evaluate (-inf); 5..9 pass with finite
    # margins. With three slots the three smallest finite margins are refined.
    primary = _most_common_id(reference)
    others = [t.norad_id for t in store.get_all() if t.norad_id != primary]
    margins = {i: -np.inf for i in range(5)}
    margins.update({5: -0.5, 6: -3.0, 7: -1.0, 8: -2.0, 9: -0.1})
    monkeypatch.setattr(proximity, "_gate_block",
                        _fake_gate(lambda i: margins.get(i, 1.0)))
    refined: list[int] = []

    def record(store, *, norad_ids, **kwargs):
        assert kwargs["record_history"] is False
        refined.append(norad_ids[1])
        return []

    monkeypatch.setattr(proximity, "find_conjunctions", record)
    got = neighbours(store, primary, start=REF_START, hours=0.1, radius_km=1.0,
                     max_candidates=3)
    assert got.truncated and got.candidates == 3
    assert got.passed_gate == 10 and got.unscreenable == 5
    assert refined == [others[6], others[8], others[7]]


def test_unscreenable_objects_are_still_refined_when_there_is_room(
    store, reference, monkeypatch
):
    primary = _most_common_id(reference)
    others = [t.norad_id for t in store.get_all() if t.norad_id != primary]
    margins = {0: -np.inf, 1: -1.0}
    monkeypatch.setattr(proximity, "_gate_block",
                        _fake_gate(lambda i: margins.get(i, 1.0)))
    refined: list[int] = []
    monkeypatch.setattr(proximity, "find_conjunctions",
                        lambda store, *, norad_ids, **k: refined.append(norad_ids[1]) or [])
    got = neighbours(store, primary, start=REF_START, hours=0.1, radius_km=1.0,
                     max_candidates=3)
    assert not got.truncated and sorted(refined) == sorted([others[0], others[1]])


def test_truncated_note_counts_what_was_left_out(client, monkeypatch):
    monkeypatch.setattr(
        routes, "neighbours",
        lambda store, norad_id, **k: ProximityResult(norad_id, [], 500, True, 812, 40),
    )
    body = client.get("/api/proximity/70000").json()
    assert body["truncated"] is True
    assert "812 objects passed the coarse gate" in body["note"]
    assert "only the 500 closest were checked" in body["note"]
    assert "40 of those could not be placed by SGP4" in body["note"]
    assert "first left out" in body["note"]


def test_a_second_search_while_one_runs_is_429_with_a_sentence(client):
    assert routes._proximity_lock.acquire(blocking=False)
    try:
        r = client.get("/api/proximity/70000", params={"hours": 0.1, "radius_km": 1.0})
    finally:
        routes._proximity_lock.release()
    assert r.status_code == 429
    assert r.json()["detail"] == "Another neighbours search is running. Try again in a minute."
    # The lock is free again: the next request runs.
    assert routes._proximity_lock.acquire(blocking=False)
    routes._proximity_lock.release()
