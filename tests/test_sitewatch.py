"""Tests for site watch: which imaging satellites see a place (sda.sitewatch).

Offline and deterministic: the bundled demo catalog's ISS (epoch 2026-03-22) is the
test satellite, given a made-up 200 km swath. T0 is 2026-03-23 12:00 UTC, chosen so the
ISS ground track passes 63 km from (0, 0) at 2026-03-24 00:03 inside the 24 h window
(on most days it comes no closer than a few hundred km). The route's clock is pinned
to T0 so the 7 day start rule does not depend on the day the tests run.
"""

from __future__ import annotations

import math
from datetime import UTC, datetime, timedelta

import numpy as np
import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

from sda.demo_tles import DEMO_TLE_TEXT
from sda.passes import eci_to_earth_fixed, gmst_rad
from sda.routes.sitewatch import router
from sda.sitewatch import (
    GROUND_RADIUS_KM,
    IMAGERS,
    NOTE,
    Imager,
    SitePass,
    ground_distance_km,
    local_solar_time,
    site_passes,
    site_unit_vector,
)
from sda.tle_store import TLEStore

T0 = datetime(2026, 3, 23, 12, 0, tzinfo=UTC)
ISS_ONLY = (Imager(25544, "ISS", "test", 200.0),)
TERRA_ID = 25994


@pytest.fixture(scope="module")
def iss_store() -> TLEStore:
    store = TLEStore()
    store.load_from_text(DEMO_TLE_TEXT)
    return store


@pytest.fixture()
def client(monkeypatch: pytest.MonkeyPatch, iss_store: TLEStore) -> TestClient:
    import sda.api
    import sda.routes.sitewatch

    monkeypatch.setattr(sda.api, "store", iss_store)
    monkeypatch.setattr(sda.routes.sitewatch, "_now", lambda: T0)
    app = FastAPI()
    app.include_router(router)
    return TestClient(app)


# --- the plan's tests ------------------------------------------------------------------


def test_iss_sees_the_equator(iss_store):
    passes = site_passes(iss_store, 0.0, 0.0, T0, hours=24, imagers=ISS_ONLY)
    assert passes and passes == sorted(passes, key=lambda p: p.time)
    assert all(p.ground_distance_km <= 150.0 for p in passes)
    assert all(T0 <= p.time <= T0 + timedelta(hours=24) for p in passes)


def test_iss_never_sees_the_arctic(iss_store):
    assert not any(p.in_swath for p in site_passes(iss_store, 80.0, 0.0, T0, hours=24,
                                                      imagers=ISS_ONLY))


def test_route_bounds(client):
    assert client.post("/api/site-watch", json={"lat": 91, "lon": 0}).status_code == 422
    too_long = {"lat": 0, "lon": 0, "hours": 73}
    assert client.post("/api/site-watch", json=too_long).status_code == 422


# --- geometry --------------------------------------------------------------------------


def test_site_unit_vector_and_ground_distance():
    u = site_unit_vector(0.0, 90.0)
    assert np.allclose(u, [0.0, 1.0, 0.0], atol=1e-12)
    north = site_unit_vector(90.0, 0.0)
    assert np.allclose(north, [0.0, 0.0, 1.0], atol=1e-12)
    # a quarter of a great circle
    assert ground_distance_km(u, north) == pytest.approx(GROUND_RADIUS_KM * math.pi / 2)
    assert ground_distance_km(u, u) == pytest.approx(0.0, abs=1e-6)


def test_reported_time_is_the_closest_approach(iss_store):
    """The refined time beats the 30 s samples on either side, and the distance there
    matches an independent propagation through propagate_at and eci_to_earth_fixed."""
    from sda.propagator import build_satrec, propagate_at

    p = site_passes(iss_store, 0.0, 0.0, T0, hours=24, imagers=ISS_ONLY)[0]
    tle = iss_store.get(25544)
    assert tle is not None
    satrec = build_satrec(tle)
    site = site_unit_vector(0.0, 0.0)

    def dist(when: datetime) -> float:
        r = np.array(propagate_at(satrec, when).position_km)
        ef = eci_to_earth_fixed(r, gmst_rad(when))
        return ground_distance_km(ef / np.linalg.norm(ef), site)

    assert dist(p.time) == pytest.approx(p.ground_distance_km, abs=0.05)
    for off in (-30, -5, 5, 30):
        assert dist(p.time + timedelta(seconds=off)) >= p.ground_distance_km - 0.05


def test_in_swath_and_edge_rows(iss_store):
    """in_swath is distance <= swath/2; rows out to swath/2 + 50 km are kept as edges."""
    wide = site_passes(iss_store, 20.0, 30.0, T0, hours=24,
                       imagers=(Imager(25544, "ISS", "test", 3000.0),))
    assert wide
    for p in wide:
        assert p.ground_distance_km <= 1550.0
        assert p.in_swath == (p.ground_distance_km <= 1500.0)
    assert any(p.in_swath for p in wide)


def test_daylight_follows_the_sun(iss_store):
    """At the equator on 22 March the Sun is up roughly 06:00 to 18:00 local solar time."""
    passes = site_passes(iss_store, 0.0, 0.0, T0, hours=24,
                         imagers=(Imager(25544, "ISS", "test", 3000.0),))
    assert passes
    for p in passes:
        hour = p.time.hour + p.time.minute / 60.0
        if 7.0 <= hour <= 17.0:
            assert p.daylight, p
        if hour <= 5.0 or hour >= 19.0:
            assert not p.daylight, p


def test_missing_satellites_are_skipped(iss_store):
    nobody = (Imager(99999, "Nobody", "none", 100.0),)
    assert site_passes(iss_store, 0.0, 0.0, T0, hours=6, imagers=nobody) == []


def test_window_edges_are_not_reported_as_passes(iss_store):
    passes = site_passes(iss_store, 0.0, 0.0, T0, hours=2,
                         imagers=(Imager(25544, "ISS", "test", 20000.0),))
    assert all(T0 < p.time < T0 + timedelta(hours=2) for p in passes)


def test_local_solar_time():
    noon = datetime(2026, 3, 22, 12, 0, tzinfo=UTC)
    assert local_solar_time(noon, 0.0) == "12:00"
    assert local_solar_time(noon, 90.0) == "18:00"
    assert local_solar_time(noon, -180.0) == "00:00"
    assert local_solar_time(noon, 172.5) == "23:30"


def test_local_solar_time_converts_an_aware_non_utc_instant():
    """17:00 at UTC+5 is 12:00 UTC, so Greenwich solar time is noon, not 17:00."""
    from datetime import timezone

    same_instant = datetime(2026, 3, 22, 17, 0, tzinfo=timezone(timedelta(hours=5)))
    assert local_solar_time(same_instant, 0.0) == "12:00"
    assert local_solar_time(datetime(2026, 3, 22, 12, 0), 0.0) == "12:00"


def test_imager_list_matches_the_plan():
    by_id = {i.norad_id: i for i in IMAGERS}
    assert set(by_id) == {39084, 49260, 40697, 42063, 60989, 25994, 27424, 37849, 43013,
                          54234}
    assert by_id[39084].swath_km == 185.0 and by_id[40697].swath_km == 290.0
    assert by_id[25994].instrument == "MODIS" and by_id[25994].swath_km == 2330.0
    assert by_id[54234].instrument == "VIIRS" and by_id[54234].swath_km == 3060.0


def test_sitepass_is_frozen():
    p = SitePass(1, "x", "y", T0, 1.0, True, True)
    with pytest.raises(AttributeError):
        p.name = "z"  # type: ignore[misc]


# --- route -----------------------------------------------------------------------------


def test_route_answers_with_terra_passes(client):
    r = client.post("/api/site-watch",
                    json={"lat": 30.0, "lon": 31.2, "hours": 24, "start": T0.isoformat()})
    assert r.status_code == 200
    body = r.json()
    assert body["note"].startswith(NOTE)
    assert "0.2 deg" in body["note"]
    assert body["site"]["lat"] == 30.0 and body["site"]["lon"] == 31.2
    assert body["site"]["hours"] == 24.0
    times = [p["time"] for p in body["passes"]]
    assert times == sorted(times)
    terra = [p for p in body["passes"] if p["norad_id"] == TERRA_ID]
    assert terra, "the demo catalog carries Terra"
    row = terra[0]
    assert row["instrument"] == "MODIS" and row["swath_km"] == 2330.0
    assert row["time"].endswith("Z")
    assert set(row) >= {"name", "ground_distance_km", "in_swath", "daylight",
                        "local_solar_time", "tle_epoch", "tle_age_days"}
    # Terra crosses the equator about 10:30 descending: daylight passes sit mid-morning
    day = [p for p in terra if p["daylight"] and p["in_swath"]]
    assert day and all("09:00" <= p["local_solar_time"] <= "12:30" for p in day)
    held = {i["norad_id"]: i["in_catalog"] for i in body["imagers"]}
    assert held[TERRA_ID] is True and held[39084] is False
    assert "Landsat 8" in body["missing"]


def test_route_default_hours_and_bad_start(client):
    assert client.post("/api/site-watch", json={"lat": 0, "lon": 0, "hours": 0}).status_code == 422
    assert client.post("/api/site-watch", json={"lat": 0, "lon": 181}).status_code == 422
    far = (T0 - timedelta(days=30)).isoformat()
    r = client.post("/api/site-watch", json={"lat": 0, "lon": 0, "start": far})
    assert r.status_code == 422
    assert "7 days" in r.json()["detail"]


def test_route_with_an_empty_catalog(monkeypatch):
    import sda.api

    monkeypatch.setattr(sda.api, "store", TLEStore())
    app = FastAPI()
    app.include_router(router)
    r = TestClient(app).post("/api/site-watch", json={"lat": 10, "lon": 10, "hours": 6})
    assert r.status_code == 200
    body = r.json()
    assert body["passes"] == []
    assert len(body["missing"]) == len(IMAGERS)
    assert "none of the imaging satellites" in body["message"].lower()
