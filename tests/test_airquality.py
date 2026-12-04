"""Air quality over the view (sda.airquality, GET /api/airquality).

The fixture is a real Open-Meteo answer for a 4 by 3 grid over Delhi, captured
once on 2026-11-24 with airquality.grid_points and request_params and trimmed to
the fields read (tests/data/openmeteo_aq_grid.json). The pollen fixture is a
real answer for Vienna, Madrid and Tokyo captured the same day with the pollen
fields asked too (tests/data/openmeteo_pollen.json). Open-Meteo itself is
replaced by a fake that records what it was asked.
"""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

from sda import airquality
from sda.airquality import aqi_band, grid_points, parse_air_quality
from sda.routes.mapsoverlays import router

DATA = Path(__file__).resolve().parent / "data"
FIXTURE_POINTS = 12


def load(name: str) -> Any:
    return json.loads((DATA / name).read_text(encoding="utf-8"))


class FakeOpenMeteo:
    def __init__(self, answer: Any, error: str | None = None) -> None:
        self.answer = answer
        self.error = error
        self.calls: list[dict[str, str]] = []

    async def __call__(self, params: dict[str, str]) -> tuple[Any, str | None]:
        self.calls.append(dict(params))
        if self.error:
            return None, self.error
        n = len(params["latitude"].split(","))
        return [self.answer[i % len(self.answer)] for i in range(n)], None


@pytest.fixture
def fake(monkeypatch: pytest.MonkeyPatch) -> FakeOpenMeteo:
    f = FakeOpenMeteo(load("openmeteo_aq_grid.json"))
    monkeypatch.setattr(airquality, "fetch_open_meteo", f)
    airquality.clear_cache()
    return f


@pytest.fixture
def client(fake: FakeOpenMeteo) -> TestClient:
    app = FastAPI()
    app.include_router(router)
    return TestClient(app)


def test_aqi_bands():
    assert [aqi_band(v) for v in (10, 75, 120, 180, 250, 400)] == [
        "Good", "Moderate", "Unhealthy for sensitive groups", "Unhealthy", "Very unhealthy",
        "Hazardous"]


def test_aqi_band_edges_and_gaps():
    assert [aqi_band(v) for v in (0, 50, 51, 100, 101, 150, 151, 200, 201, 300, 301)] == [
        "Good", "Good", "Moderate", "Moderate", "Unhealthy for sensitive groups",
        "Unhealthy for sensitive groups", "Unhealthy", "Unhealthy", "Very unhealthy",
        "Very unhealthy", "Hazardous"]
    assert aqi_band(None) == "No data" and aqi_band(-3) == "No data"
    assert aqi_band(float("nan")) == "No data"


def test_parse_air_quality_grid():
    rows = parse_air_quality(load("openmeteo_aq_grid.json"))
    assert len(rows) == FIXTURE_POINTS
    assert all(r["us_aqi"] is None or r["us_aqi"] >= 0 for r in rows)
    first = rows[0]
    assert set(first) == {"lat", "lon", "us_aqi", "pm2_5", "pm10", "ozone", "time", "band",
                          "pollen"}
    # The Delhi capture predates the pollen fields: every species is None there.
    assert first["pollen"] == dict.fromkeys(airquality.POLLEN_SPECIES)
    assert first["time"] == "2026-11-24T02:00Z"
    assert first["us_aqi"] == 157 and first["band"] == "Unhealthy"
    assert first["pm2_5"] == pytest.approx(59.6)


def test_parse_places_rows_on_the_points_asked():
    data = load("openmeteo_aq_grid.json")
    pts = grid_points(28.40, 76.90, 28.88, 77.50, cols=4, rows=3)
    rows = parse_air_quality(data, pts)
    assert [(r["lat"], r["lon"]) for r in rows] == [(round(a, 4), round(b, 4)) for a, b in pts]
    # A list of the wrong length falls back to the model cell centres.
    assert parse_air_quality(data, pts[:3])[0]["lon"] == 77.0


def test_parse_single_object_and_junk():
    one = {"latitude": 51.5, "longitude": -0.1, "utc_offset_seconds": 0,
           "current": {"time": "2026-11-24T02:00", "us_aqi": -1, "pm2_5": "x", "pm10": None,
                       "ozone": True}}
    rows = parse_air_quality(one)
    assert rows == [{"lat": 51.5, "lon": -0.1, "us_aqi": None, "pm2_5": None, "pm10": None,
                     "ozone": None, "time": "2026-11-24T02:00Z", "band": "No data",
                     "pollen": dict.fromkeys(airquality.POLLEN_SPECIES)}]
    assert parse_air_quality(None) == [] and parse_air_quality(["junk", {"current": {}}]) == []


def test_grid_points_shape_and_antimeridian():
    pts = grid_points(0.0, 0.0, 8.0, 12.0)
    assert len(pts) == 96 and pts[0] == (0.5, 0.5) and pts[-1] == (7.5, 11.5)
    across = grid_points(-1.0, 179.0, 1.0, -179.0, cols=4, rows=1)
    assert [lon for _, lon in across] == [179.25, 179.75, -179.75, -179.25]


def test_rounded_box_grows_outward():
    assert airquality.rounded_box(28.43, 76.97, 28.81, 77.42) == (28.4, 76.95, 28.85, 77.45)
    assert airquality.rounded_box(-90, -180, 90, 180) == (-90.0, -180.0, 90.0, 180.0)


def test_route_asks_once_for_96_points_and_caches(client, fake):
    params = {"south": 28.43, "west": 76.97, "north": 28.81, "east": 77.42}
    body = client.get("/api/airquality", params=params).json()
    assert body["count"] == 96 and len(body["points"]) == 96 and "error" not in body
    assert body["box"] == {"south": 28.4, "west": 76.95, "north": 28.85, "east": 77.45}
    assert body["cell_deg"] == [pytest.approx(0.05625), pytest.approx(0.04167, abs=1e-5)]
    assert body["time"] == "2026-11-24T02:00Z" and "Open-Meteo" in body["attribution"]
    assert "CAMS" in body["attribution"]
    assert len(fake.calls) == 1
    call = fake.calls[0]
    assert len(call["latitude"].split(",")) == 96 and call["current"] == (
        "us_aqi,pm2_5,pm10,ozone,alder_pollen,birch_pollen,grass_pollen,mugwort_pollen,"
        "olive_pollen,ragweed_pollen")
    assert body["pollen_species"] == list(airquality.POLLEN_SPECIES)
    assert "Europe only" in body["pollen_note"]
    client.get("/api/airquality", params={**params, "south": 28.42})  # same rounded box
    assert len(fake.calls) == 1


def test_route_failure_is_a_sentence_and_not_cached(client, fake):
    fake.error = airquality.RATE_LIMITED
    params = {"south": 10, "west": 10, "north": 11, "east": 11}
    body = client.get("/api/airquality", params=params).json()
    assert body["points"] == [] and body["error"] == airquality.RATE_LIMITED
    fake.error = None
    assert client.get("/api/airquality", params=params).json()["count"] == 96
    assert len(fake.calls) == 2


def test_route_rejects_empty_box(client):
    r = client.get("/api/airquality", params={"south": 5, "west": 0, "north": 5, "east": 1})
    assert r.status_code == 400 and r.json()["detail"] == "Empty bounding box"
    r = client.get("/api/airquality", params={"south": 0, "west": 0, "north": 95, "east": 1})
    assert r.status_code == 422


def test_route_across_antimeridian(client, fake):
    body = client.get("/api/airquality",
                      params={"south": -1, "west": 179, "north": 1, "east": -179}).json()
    lons = {p["lon"] for p in body["points"]}
    assert body["count"] == 96 and min(lons) < -179 and max(lons) > 179


def test_pollen_parse():
    rows = parse_air_quality(load("openmeteo_pollen.json"))
    vienna, madrid, tokyo = rows
    assert vienna["pollen"] == dict.fromkeys(airquality.POLLEN_SPECIES, 0.0)
    assert madrid["pollen"]["mugwort"] == pytest.approx(0.7) and madrid["pollen"]["olive"] == 0.0
    # CAMS pollen is European: Tokyo has an AQI but no pollen at all.
    assert tokyo["us_aqi"] == 69 and set(tokyo["pollen"].values()) == {None}
    bad = {"latitude": 1, "longitude": 2, "current": {"birch_pollen": -4, "grass_pollen": "x"}}
    assert parse_air_quality(bad)[0]["pollen"]["birch"] is None


def test_pollen_bands():
    bands = [airquality.pollen_band(v) for v in (0, 0.9, 1, 9.9, 10, 49, 50, 199, 200, 5000)]
    assert bands == ["None", "None", "Low", "Low", "Moderate", "Moderate", "High", "High",
                     "Very high", "Very high"]
    assert airquality.pollen_band(None) == "No data" and airquality.pollen_band(-1) == "No data"
