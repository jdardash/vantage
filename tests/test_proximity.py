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
