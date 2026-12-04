"""Tests for roof pitch, facing and shade from USGS 3DEP lidar (src/sda/lidar_roof.py).

Offline: the synthetic roofs and walls are built here, and the real roof is a
small fixture captured live on 2026-11-23 (tests/data/lidar_roof): a house in
Old Town Fort Collins, Colorado (OpenStreetMap way 340511878) with 20 m around
it, the 3DEP lidar surface model crop from Microsoft Planetary Computer
(USGS_LPC_CO_SoPlatteRiver_Lot2a_2013_LAS_2015, 2 m read at 1 m), the USGS
3DEP bare-earth DEM on the same grid, and the trimmed STAC search answer.
"""

from __future__ import annotations

import asyncio
import json
import math
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

import numpy as np
import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

from sda import lidar_roof as L
from sda.routes.lidar_roof import parse_ring, router

DATA = Path(__file__).resolve().parent / "data" / "lidar_roof"
N = 40  # synthetic grids are 40 x 40 one-metre cells


@pytest.fixture(autouse=True)
def _fresh() -> None:
    L.clear_cache()


def square_ring(half: float) -> np.ndarray:
    return np.array([[-half, -half], [half, -half], [half, half], [-half, half]], dtype=float)


def plane_roof(tilt: float, azimuth: float, half: float = 6.0, base: float = 105.0
               ) -> tuple[np.ndarray, np.ndarray]:
    """A one-plane roof on a flat 100 m ground: (dsm, dtm)."""
    x, y = L.grid_xy(N)
    t = math.tan(math.radians(tilt))
    z = base - t * (x * math.sin(math.radians(azimuth)) + y * math.cos(math.radians(azimuth)))
    on = (np.abs(x) <= half + 0.5) & (np.abs(y) <= half + 0.5)
    dtm = np.full((N, N), 100.0)
    return np.where(on, z, 100.0), dtm


# ---------------------------------------------------------------- plane fit


def test_plane_fit_recovers_known_pitch_and_azimuth():
    x, y = L.grid_xy(N)
    t = math.tan(math.radians(30.0))
    az = math.radians(135.0)
    z = 50.0 - t * (x * math.sin(az) + y * math.cos(az))
    tilt, azimuth, rmse = L.plane_fit(x.ravel(), y.ravel(), z.ravel())
    assert tilt == pytest.approx(30.0, abs=0.01)
    assert azimuth == pytest.approx(135.0, abs=0.01)
    assert rmse < 1e-6


def test_synthetic_roof_pitch_and_azimuth_through_the_whole_analysis():
    dsm, dtm = plane_roof(25.0, 200.0)
    out = L.analyse_grid(dsm, dtm, square_ring(6.0), 40.0, -105.0)
    assert out["available"] is True
    assert out["tilt_deg"] == pytest.approx(25.0, abs=0.5)
    assert out["azimuth_deg"] == pytest.approx(200.0, abs=1.0)
    assert out["compass"] == "S" and out["flat"] is False
    # The whole 13 x 13 m roof is one face; along the slope it is 1 / cos(25) larger.
    assert out["face_area_m2"] == pytest.approx(13 * 13 / math.cos(math.radians(25)), rel=0.25)
    assert out["building_height_m"] == pytest.approx(5.0, abs=1.5)
    # Open ground all round: nothing shades it.
    assert out["shading_loss_pct"] == 0.0
    # Downhill (south) the horizon is open; uphill it is the roof itself, at
    # about the pitch, where the sun would be behind the panels anyway.
    hz = out["horizon_deg"]
    assert len(hz) == 72 and hz[36] == 0.0
    assert hz[0] < 26.0 and max(hz) < 26.0


@pytest.mark.parametrize(("lat", "want"), [(40.0, 180.0), (-33.9, 0.0)])
def test_gable_roof_takes_the_face_towards_the_equator(lat: float, want: float):
    x, y = L.grid_xy(N)
    on = (np.abs(x) <= 7.5) & (np.abs(y) <= 6.5)
    ridge = 106.0 - math.tan(math.radians(35.0)) * np.abs(y)
    dsm = np.where(on, ridge, 100.0)
    out = L.analyse_grid(dsm, np.full((N, N), 100.0), square_ring(7.0), lat, 0.0)
    assert out["available"] is True
    assert out["tilt_deg"] == pytest.approx(35.0, abs=2.0)
    assert L.angle_gap(out["azimuth_deg"], want) < 3.0
    assert {f["compass"] for f in out["faces"]} == {"N", "S"}


def test_flat_roof_faces_the_equator_flat():
    dsm = np.full((N, N), 100.0)
    x, y = L.grid_xy(N)
    dsm[(np.abs(x) <= 6.5) & (np.abs(y) <= 6.5)] = 106.0
    out = L.analyse_grid(dsm, np.full((N, N), 100.0), square_ring(6.0), 40.0, -105.0)
    assert out["flat"] is True and out["tilt_deg"] < 1.0 and out["azimuth_deg"] == 180.0


# ---------------------------------------------------------------- horizon and shade


def test_horizon_from_a_synthetic_wall():
    # Flat ground with a wall 10 m tall, 20 m south of the point.
    dsm = np.zeros((N, N))
    row, col = 10, 20
    dsm[row + 20, :] = 10.0
    prof = L.horizon_profiles(dsm, np.array([row]), np.array([col]), np.array([0.0]))[0]
    by_az = dict(zip(np.arange(0.0, 360.0, L.AZ_STEP_DEG).tolist(), prof.tolist(), strict=True))
    assert by_az[180.0] == pytest.approx(math.degrees(math.atan(10.0 / 20.0)), abs=0.5)
    # Looking north, east and west nothing stands up.
    assert by_az[0.0] == 0.0 and by_az[90.0] == 0.0 and by_az[270.0] == 0.0
    # The wall is lower seen obliquely (further away along the ray).
    assert 0.0 < by_az[150.0] < by_az[180.0]


def test_wall_to_the_south_costs_winter_more_than_summer():
    dsm = np.zeros((N, N))
    dsm[30, :] = 12.0
    prof = L.horizon_profiles(dsm, np.array([10]), np.array([20]), np.array([0.3]))
    out = L.shading(40.0, -105.0, prof, 30.0, 180.0)
    dec, jun = out["monthly_shading_pct"][11], out["monthly_shading_pct"][5]
    assert dec > 60.0 and jun < 5.0
    assert 0.0 < out["shading_loss_pct"] < dec
    # Hour by hour: December noon is in shade, a June noon is not.
    assert out["hourly_shade"][11][12] == 1.0 and out["hourly_shade"][5][12] == 0.0
    assert out["horizon_at_sun_deg"][11][12] > out["sun_elevation_deg"][11][12]
    # Night hours carry no value.
    assert out["hourly_shade"][11][0] is None and out["sun_elevation_deg"][11][0] is None


def test_sun_position_against_nrel_spa_example():
    # Reda and Andreas (2004), NREL SPA worked example: Golden, Colorado,
    # 2003-10-17 12:30:30 local (UTC-7). Published topocentric azimuth
    # 194.34024 deg and zenith 50.11162 deg, which includes about 0.017 deg
    # of refraction (this module leaves refraction out).
    az, el = L.sun_az_el(39.742476, -105.1786, datetime(2003, 10, 17, 19, 30, 30, tzinfo=UTC))
    assert az == pytest.approx(194.34024, abs=0.05)
    assert el == pytest.approx(90.0 - 50.11162 - 0.017, abs=0.05)


def test_clear_sky_beam_is_zero_at_night_and_highest_overhead():
    assert L.clear_sky_dni(-1.0) == 0.0
    assert 0.0 < L.clear_sky_dni(10.0) < L.clear_sky_dni(60.0) < 1353.0


# ---------------------------------------------------------------- the real roof


def load_fixture() -> dict[str, Any]:
    roof = json.loads((DATA / "roof.json").read_text(encoding="utf-8"))
    n = roof["n"]
    return {
        "roof": roof,
        "stac": json.loads((DATA / "stac_search.json").read_text(encoding="utf-8")),
        "dsm": L.parse_npy((DATA / "surface.npy").read_bytes()),
        "dtm": L.parse_bsq((DATA / "ground.bsq").read_bytes(), n, n),
    }


def test_fixture_parses_and_picks_the_survey():
    fx = load_fixture()
    n = fx["roof"]["n"]
    assert fx["dsm"].shape == (n, n) and fx["dtm"].shape == (n, n)
    assert np.isfinite(fx["dsm"]).all() and np.isfinite(fx["dtm"]).all()
    item = L.pick_item(fx["stac"]["features"], fx["roof"]["bbox"])
    assert item == {"id": "USGS_LPC_CO_SoPlatteRiver_Lot2a_2013_LAS_2015-dsm-2m-5-7",
                    "year": 2013, "survey": "USGS_LPC_CO_SoPlatteRiver_Lot2a_2013_LAS_2015"}


def test_real_roof_from_the_fixture(monkeypatch: pytest.MonkeyPatch):
    fx = load_fixture()
    calls: list[str] = []

    async def find(lat: float, lon: float, bbox: Any) -> dict[str, Any] | None:
        calls.append("stac")
        assert in_box(lat, lon, bbox)
        return L.pick_item(fx["stac"]["features"], bbox)

    async def surface(item_id: str, bbox: Any, n: int) -> np.ndarray:
        calls.append("dsm")
        assert n == fx["roof"]["n"]
        return fx["dsm"]

    async def ground(bbox: Any, n: int) -> np.ndarray:
        calls.append("dtm")
        return fx["dtm"]

    monkeypatch.setattr(L, "find_surface_item", find)
    monkeypatch.setattr(L, "fetch_surface", surface)
    monkeypatch.setattr(L, "fetch_ground", ground)
    out = asyncio.run(L.analyse(fx["roof"]["ring"], fx["roof"]["surround_m"]))
    assert calls == ["stac", "dsm", "dtm"]
    assert out["available"] is True
    # A south face of a pitched house roof, about 27 degrees.
    assert 20.0 <= out["tilt_deg"] <= 34.0
    assert L.angle_gap(out["azimuth_deg"], 180.0) <= 20.0 and out["compass"] == "S"
    assert out["building_height_m"] == pytest.approx(3.6, abs=1.0)
    # Panels get the south face only: a fraction of the 124 one-metre roof cells.
    assert 10.0 <= out["face_area_m2"] <= 0.6 * out["roof_cells"]
    # Trees to the south shade it: more in winter than in summer.
    assert 3.0 <= out["shading_loss_pct"] <= 25.0
    assert out["monthly_shading_pct"][11] > out["monthly_shading_pct"][5]
    assert out["survey_year"] == 2013 and out["product"] == "DSM"
    assert "USGS 3D Elevation Program" in out["attribution"]
    assert "trees" in out["product_text"]
    # The second ask comes from the cache.
    asyncio.run(L.analyse(fx["roof"]["ring"], fx["roof"]["surround_m"]))
    assert calls == ["stac", "dsm", "dtm"]


def in_box(lat: float, lon: float, bbox: Any) -> bool:
    w, s, e, n = bbox
    return w < lon < e and s < lat < n


# ---------------------------------------------------------------- sentences


KANO = [[8.52, 12.0], [8.5202, 12.0], [8.5202, 12.0001], [8.52, 12.0001]]
DENVER = [[-105.0, 39.7], [-104.9999, 39.7], [-104.9999, 39.70008], [-105.0, 39.70008]]


def test_outside_the_us_is_a_sentence_and_asks_nothing(monkeypatch: pytest.MonkeyPatch):
    async def boom(*_a: Any) -> None:
        raise AssertionError("no lidar server is asked outside the US")

    monkeypatch.setattr(L, "find_surface_item", boom)
    out = asyncio.run(L.analyse(KANO))
    assert out == {"available": False, "reason": L.OUTSIDE_US}
    assert out["reason"] == ("Lidar roof shading uses USGS 3DEP, which covers the United "
                             "States only; the tilt and facing stay manual.")
    assert L.in_us(39.7, -105.0) and L.in_us(21.3, -157.8) and not L.in_us(51.5, -0.1)


def test_no_survey_and_servers_down_are_sentences(monkeypatch: pytest.MonkeyPatch):
    async def none(*_a: Any) -> None:
        return None

    monkeypatch.setattr(L, "find_surface_item", none)
    assert asyncio.run(L.analyse(DENVER))["reason"] == L.NO_SURVEY
    L.clear_cache()

    async def down(*_a: Any) -> None:
        raise L.LidarUnavailable(L.UNREACHABLE)

    monkeypatch.setattr(L, "find_surface_item", down)
    out = asyncio.run(L.analyse(DENVER))
    assert out == {"available": False, "reason": L.UNREACHABLE}
    assert out["reason"].endswith("the tilt and facing stay manual.")


def test_survey_older_than_the_building_is_a_sentence():
    ground = np.full((N, N), 100.0)
    out = L.analyse_grid(ground.copy(), ground, square_ring(6.0), 40.0, -105.0, survey_year=2013)
    assert out == {"available": False, "reason": (
        "The lidar survey (2013) shows no building above the ground here (built since, or "
        "the outline is off the roof); the tilt and facing stay manual.")}


def test_too_big_an_outline_is_a_sentence():
    big = [[-105.0, 39.7], [-104.997, 39.7], [-104.997, 39.702], [-105.0, 39.702]]
    assert asyncio.run(L.analyse(big))["reason"] == L.TOO_BIG


def test_parse_npy_and_bsq_mark_gaps():
    import io

    arr = np.array([[[1.0, 2.0], [3.0, 4.0]], [[255, 0], [255, 255]]], dtype="<f4")
    buf = io.BytesIO()
    np.save(buf, arr)
    got = L.parse_npy(buf.getvalue())
    assert got[0, 0] == 1.0 and math.isnan(got[0, 1])
    raw = np.array([5.0, -3.4e38, 7.0, 8.0], dtype="<f4").tobytes() + b"\x00"
    bsq = L.parse_bsq(raw, 2, 2)
    assert bsq[0, 0] == 5.0 and math.isnan(bsq[0, 1])
    with pytest.raises(ValueError):
        L.parse_bsq(raw[:8], 2, 2)


# ---------------------------------------------------------------- route


@pytest.fixture
def client() -> TestClient:
    app = FastAPI()
    app.include_router(router)
    return TestClient(app)


def test_route_outside_us_and_bad_rings(client: TestClient):
    ring = ";".join(f"{lon},{lat}" for lon, lat in KANO)
    r = client.get("/api/lidar/roof", params={"ring": ring})
    assert r.status_code == 200 and r.json() == {"available": False, "reason": L.OUTSIDE_US}
    for bad, word in (("1,2;3,4", "at least 3"), ("a,b;1,2;3,4", "numbers"),
                      ("1,2,3;4,5;6,7", "lon,lat"), ("1,95;2,3;4,5", "off the globe")):
        r = client.get("/api/lidar/roof", params={"ring": bad})
        assert r.status_code == 400 and word in r.json()["detail"]


def test_parse_ring_reads_corners():
    assert parse_ring("-105,39.7;-104.9,39.7;-104.9,39.8;") == [
        [-105.0, 39.7], [-104.9, 39.7], [-104.9, 39.8]]
