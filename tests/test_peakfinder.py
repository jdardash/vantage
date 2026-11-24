"""Tests for the peak finder route (sda.routes.peakfinder) and PeakCatalog.within.

A tiny catalog is built here from a Kirmse-format summit list (lat, lon,
elevation m, key saddle lat, key saddle lon, prominence m), so nothing needs
the 1.2 GB real one and nothing touches the network. The route is mounted on a
bare FastAPI app; one test checks its order inside sda.api.
"""

from __future__ import annotations

import math
from collections.abc import Iterator
from pathlib import Path

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

from sda import peaks
from sda.routes.peakfinder import (
    NOT_IMPORTED,
    REFRACTION_K,
    elevation_angle_deg,
    initial_bearing_deg,
)
from sda.routes.peakfinder import router as peakfinder_router

OBS_LAT, OBS_LON = 46.0, 7.5
KM_PER_DEG_LAT = 111.195

# Ranked by prominence these become rid 1..6.
SUMMITS = """\
46.5000,7.5000,4000.0,46.4,7.4,2500.0
46.0000,7.9000,3200.0,46.0,7.8,1200.0
46.0010,7.5000,2100.0,46.0,7.49,800.0
45.7000,7.5000,2900.0,45.6,7.5,450.0
46.0000,7.2000,1800.0,46.0,7.25,120.0
48.0000,7.5000,1500.0,47.9,7.5,100.0
"""

NORTH, EAST, OWN, SOUTH, WEST, FAR = range(1, 7)


@pytest.fixture(scope="module")
def built(tmp_path_factory) -> Iterator[Path]:
    work = tmp_path_factory.mktemp("peakfinder")
    src = work / "all-peaks-sorted-p100.txt"
    src.write_text(SUMMITS, encoding="utf-8")
    dest = work / "db" / peaks.DB_NAME
    peaks.build_catalog(src, dest)
    yield dest


@pytest.fixture()
def client(built, monkeypatch) -> Iterator[TestClient]:
    monkeypatch.setenv(peaks.PEAK_DIR_ENV, str(built.parent))
    peaks.reset_catalog()
    app = FastAPI()
    app.include_router(peakfinder_router)
    with TestClient(app) as c:
        yield c
    peaks.reset_catalog()


def _visible(client: TestClient, **kw) -> dict:
    q = {"lat": OBS_LAT, "lon": OBS_LON, "elev_m": 2102.0}
    q.update(kw)
    r = client.get("/api/peaks/visible", params=q)
    assert r.status_code == 200, r.text
    return r.json()


# --- geometry ---------------------------------------------------------------


def test_elevation_angle_with_curvature():
    # 4,000 m at 100 km seen from 1,000 m: 3,000 m higher, less the curve's
    # 683 m drop with refraction (785 m without), gives about 1.3 deg.
    ang = elevation_angle_deg(100_000.0, 1000.0, 4000.0)
    assert ang == pytest.approx(1.3265, abs=0.002)
    flat = math.degrees(math.atan2(3000.0, 100_000.0))
    assert ang < flat - 0.3
    no_refraction = elevation_angle_deg(100_000.0, 1000.0, 4000.0, k=0.0)
    assert no_refraction < ang
    assert REFRACTION_K == 0.13


def test_elevation_angle_near_and_level():
    # Close in, the curve is negligible and the angle is plain trigonometry.
    assert elevation_angle_deg(1000.0, 0.0, 1000.0) == pytest.approx(45.0, abs=0.01)
    # A target at the observer's height sinks below level with distance.
    assert elevation_angle_deg(50_000.0, 2000.0, 2000.0) < -0.1
    assert elevation_angle_deg(0.0, 0.0, 10.0) == 90.0


def test_initial_bearing():
    assert initial_bearing_deg(0, 0, 1, 0) == pytest.approx(0.0, abs=1e-9)
    assert initial_bearing_deg(0, 0, 0, 1) == pytest.approx(90.0, abs=1e-9)
    assert initial_bearing_deg(0, 0, -1, 0) == pytest.approx(180.0, abs=1e-9)
    assert initial_bearing_deg(0, 0, 0, -1) == pytest.approx(270.0, abs=1e-9)
    assert 0.0 <= initial_bearing_deg(10, 179.9, 10, -179.9) < 180.0


# --- catalog ----------------------------------------------------------------


def test_within_is_a_circle_ranked_by_prominence(built):
    cat = peaks.PeakCatalog(built)
    try:
        rows, total = cat.within(OBS_LAT, OBS_LON, 60.0)
        assert [r["id"] for r in rows] == [NORTH, EAST, OWN, SOUTH, WEST]
        assert total == 5
        # The box corner is inside the bbox but the far summit (222 km) is not.
        assert FAR not in [r["id"] for r in rows]
        north = rows[0]
        assert north["distance_km"] == pytest.approx(0.5 * KM_PER_DEG_LAT, rel=1e-3)
        rows, total = cat.within(OBS_LAT, OBS_LON, 60.0, min_prom_m=500.0, limit=2)
        assert [r["id"] for r in rows] == [NORTH, EAST]
        assert total == 3
    finally:
        cat.close()


# --- route ------------------------------------------------------------------


def test_candidates_by_prominence(client):
    data = _visible(client, radius_km=60)
    ids = [c["id"] for c in data["candidates"]]
    # Most prominent first; the observer's own summit (110 m away) is not a candidate.
    assert ids == [NORTH, EAST, SOUTH, WEST]
    assert data["count"] == 4 and data["total"] == 4 and data["capped"] is False
    assert data["refraction_k"] == REFRACTION_K
    assert data["observer"] == {"lat": OBS_LAT, "lon": OBS_LON, "elev_m": 2102.0}
    by_id = {c["id"]: c for c in data["candidates"]}
    assert by_id[NORTH]["bearing_deg"] == pytest.approx(0.0, abs=0.01)
    assert by_id[EAST]["bearing_deg"] == pytest.approx(90.0, abs=0.2)
    assert by_id[SOUTH]["bearing_deg"] == pytest.approx(180.0, abs=0.01)
    assert by_id[WEST]["bearing_deg"] == pytest.approx(270.0, abs=0.2)
    d = by_id[NORTH]["distance_km"]
    assert by_id[NORTH]["elev_angle_deg"] == pytest.approx(
        elevation_angle_deg(d * 1000.0, 2102.0, 4000.0), abs=1e-3)
    # The west summit is lower than the eye: it sits below level.
    assert by_id[WEST]["elev_angle_deg"] < 0 < by_id[NORTH]["elev_angle_deg"]

    data = _visible(client, radius_km=60, min_prom_m=400)
    assert [c["id"] for c in data["candidates"]] == [NORTH, EAST, SOUTH]

    data = _visible(client, radius_km=60, limit=2)
    assert [c["id"] for c in data["candidates"]] == [NORTH, EAST]
    assert data["capped"] is True

    data = _visible(client, radius_km=250)
    assert FAR in [c["id"] for c in data["candidates"]]


def test_visible_bad_input(client):
    assert client.get("/api/peaks/visible", params={"lat": 46, "lon": 7}).status_code == 422
    r = client.get("/api/peaks/visible",
                   params={"lat": 46, "lon": 7, "elev_m": 0, "radius_km": 900})
    assert r.status_code == 422


def test_visible_without_a_catalog(tmp_path, monkeypatch):
    monkeypatch.setenv(peaks.PEAK_DIR_ENV, str(tmp_path / "empty"))
    peaks.reset_catalog()
    app = FastAPI()
    app.include_router(peakfinder_router)
    try:
        with TestClient(app) as c:
            r = c.get("/api/peaks/visible", params={"lat": 46, "lon": 7, "elev_m": 500})
        assert r.status_code == 503
        assert r.json()["detail"] == NOT_IMPORTED
        assert "python -m sda.peaks import" in NOT_IMPORTED
    finally:
        peaks.reset_catalog()


def test_visible_is_registered_before_the_peak_detail_route(tmp_path, monkeypatch):
    # In the assembled app /api/peaks/visible must reach this route, not be
    # read as /api/peaks/{peak_id} with a peak id of "visible" (a 422).
    from sda.api import app

    monkeypatch.setenv(peaks.PEAK_DIR_ENV, str(tmp_path / "empty"))
    peaks.reset_catalog()
    try:
        c = TestClient(app)  # no lifespan: nothing starts in the background
        r = c.get("/api/peaks/visible", params={"lat": 46, "lon": 7, "elev_m": 500})
        assert r.status_code == 503
        assert r.json()["detail"] == NOT_IMPORTED
    finally:
        peaks.reset_catalog()
