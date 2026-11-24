"""16-day forecast grid over the globe's view (sda.forecastgrid, GET /api/weather/forecast).

The fixture is a real Open-Meteo answer captured once on 2026-11-23 for three
points (47.5 N 7.5 E, 47.5 N 12.5 E, 52.5 N 7.5 E) with
``hourly=temperature_2m,precipitation&forecast_days=16&timezone=GMT``
(tests/data/open_meteo_forecast_grid.json, generation times removed). Open-Meteo
itself is replaced by a fake that records the URLs it was sent.
"""

from __future__ import annotations

import json
from pathlib import Path
from urllib.parse import parse_qs, urlsplit

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

from sda import forecastgrid
from sda.forecastgrid import grid_for_view, parse_forecast, six_hour_steps
from sda.routes.forecast import router

DATA = Path(__file__).resolve().parent / "data"
FIXTURE_POINTS = [(47.5, 7.5), (47.5, 12.5), (52.5, 7.5)]


def fixture() -> list:
    return json.loads((DATA / "open_meteo_forecast_grid.json").read_text(encoding="utf-8"))


class FakeOpenMeteo:
    """Stands in for forecastgrid.fetch_open_meteo; answers one block per point asked."""

    def __init__(self, status: int = 200) -> None:
        self.status = status
        self.urls: list[str] = []

    async def __call__(self, url: str) -> tuple[int, object]:
        self.urls.append(url)
        if self.status != 200:
            return self.status, None
        query = parse_qs(urlsplit(url).query)
        n = len(query["latitude"][0].split(","))
        block = fixture()[0]
        return 200, [block] * n


@pytest.fixture
def fake(monkeypatch: pytest.MonkeyPatch) -> FakeOpenMeteo:
    stub = FakeOpenMeteo()
    monkeypatch.setattr(forecastgrid, "fetch_open_meteo", stub)
    forecastgrid.clear_cache()
    return stub


@pytest.fixture
def client(fake: FakeOpenMeteo) -> TestClient:
    app = FastAPI()
    app.include_router(router)
    return TestClient(app)


ALPS = {"south": 45.0, "west": 5.0, "north": 48.5, "east": 11.0}


# ---------------------------------------------------------------- grid


def test_grid_points_cap():
    for view in [(-90, -180, 90, 180), (-60, -100, 70, 120), (10, 170, 60, -10), (0, 0, 80, 1)]:
        grid = grid_for_view(*view)
        pts = grid.points()
        assert grid.cols <= 12 and grid.rows <= 8
        assert len(pts) == grid.cols * grid.rows <= 96
        assert all(-90 < lat < 90 and -180 <= lon < 180 for lat, lon in pts)
    whole = grid_for_view(-90, -180, 90, 180)
    assert whole.step == 30.0 and (whole.cols, whole.rows) == (12, 6)


def test_grid_snaps_to_a_lattice_so_nearby_views_share_it():
    a = grid_for_view(**ALPS)
    b = grid_for_view(south=45.2, west=5.3, north=48.4, east=10.9)
    assert a.key == b.key and a.step == 0.5 and (a.cols, a.rows) == (12, 7)
    assert a.box() == {"south": 45.0, "west": 5.0, "north": 48.5, "east": 11.0}
    # A city-sized view still gets the 0.25 degree floor, not finer cells.
    city = grid_for_view(51.45, -0.2, 51.55, -0.05)
    assert city.step == 0.25 and city.cols * city.rows <= 2


def test_grid_across_the_antimeridian():
    grid = grid_for_view(south=-20, west=170, north=-10, east=-170)
    lons = sorted({lon for _, lon in grid.points()})
    assert grid.step == 2.0 and grid.cols == 10
    assert min(lons) < -170 and max(lons) > 170
    assert not any(-169 < lon < 169 for lon in lons)


# ---------------------------------------------------------------- parsing


def test_six_hour_steps():
    hours = [h * 3600 for h in range(24)]
    temps = [float(h) for h in range(24)]
    rain: list[float | None] = [1.0] * 24
    rain[9] = None
    times, t, p = six_hour_steps(hours, temps, rain)
    assert times == [0, 21600, 43200, 64800]
    assert t == [0.0, 6.0, 12.0, 18.0]
    # Rain after 00 sums hours 1..6; after 06 one hour is missing; after 18 the day ends.
    assert p == [6.0, None, 6.0, None]


def test_parse_fixture():
    out = parse_forecast(fixture(), FIXTURE_POINTS)
    assert out is not None
    times = out["times"]
    assert len(times) == 64 and times[0] == "2026-11-24T00:00Z"
    assert times[1] == "2026-11-24T06:00Z" and times[-1] == "2026-12-09T18:00Z"
    assert [(p["lat"], p["lon"]) for p in out["points"]] == FIXTURE_POINTS
    first = out["points"][0]
    assert len(first["t"]) == len(first["p"]) == 64
    assert first["t"][0] == 2.0 and first["elevation_m"] == 326
    assert first["p"][0] == 0.0
    # The last window reaches past the 16th day, so it has no rain total.
    assert first["p"][-1] is None
    assert all(v is None or -60 < v < 45 for p in out["points"] for v in p["t"])


def test_parse_refuses_a_mismatched_answer():
    assert parse_forecast(fixture(), FIXTURE_POINTS[:2]) is None
    assert parse_forecast({"error": True, "reason": "x"}, FIXTURE_POINTS[:1]) is None
    broken = fixture()
    broken[1]["hourly"]["temperature_2m"] = broken[1]["hourly"]["temperature_2m"][:10]
    assert parse_forecast(broken, FIXTURE_POINTS) is None


# ---------------------------------------------------------------- route


def test_route_answers_one_request_for_the_grid(client, fake):
    r = client.get("/api/weather/forecast", params=ALPS)
    assert r.status_code == 200
    body = r.json()
    assert "error" not in body
    assert (body["cols"], body["rows"], body["step_deg"]) == (12, 7, 0.5)
    assert len(body["points"]) == 84 and len(body["times"]) == 64
    assert body["attribution"] == "Weather data by Open-Meteo.com (CC BY 4.0)"
    (url,) = fake.urls
    q = parse_qs(urlsplit(url).query)
    assert q["hourly"] == ["temperature_2m,precipitation"]
    assert q["forecast_days"] == ["16"] and q["timezone"] == ["GMT"]
    assert len(q["latitude"][0].split(",")) == 84 == len(q["longitude"][0].split(","))


def test_answers_are_cached_per_grid(client, fake):
    client.get("/api/weather/forecast", params=ALPS)
    client.get("/api/weather/forecast", params={"south": 45.2, "west": 5.2, "north": 48.4,
                                                "east": 10.8})
    assert len(fake.urls) == 1


def test_rate_limited_is_a_sentence_and_not_cached(client, fake):
    fake.status = 429
    body = client.get("/api/weather/forecast", params=ALPS).json()
    assert body["points"] == [] and body["error"].startswith("Open-Meteo's free allowance")
    fake.status = 500
    body = client.get("/api/weather/forecast", params=ALPS).json()
    assert body["error"].startswith("The Open-Meteo forecast did not load")
    fake.status = 200
    body = client.get("/api/weather/forecast", params=ALPS).json()
    assert "error" not in body and len(body["points"]) == 84
    assert len(fake.urls) == 3


def test_daily_share_runs_out_with_a_sentence(client, fake, monkeypatch):
    monkeypatch.setattr(forecastgrid, "DAILY_FETCHES", 1)
    client.get("/api/weather/forecast", params=ALPS)
    body = client.get("/api/weather/forecast", params={"south": -40, "west": 140, "north": -30,
                                                       "east": 150}).json()
    assert body["points"] == [] and "resets at 00:00 UTC" in body["error"]
    assert len(fake.urls) == 1
    # A grid already fetched today still answers from the cache.
    assert len(client.get("/api/weather/forecast", params=ALPS).json()["points"]) == 84


def test_empty_box_is_refused(client, fake):
    r = client.get("/api/weather/forecast", params={"south": 10, "west": 0, "north": 5, "east": 5})
    assert r.status_code == 400 and fake.urls == []


def test_route_is_registered_on_the_app():
    from sda.api import app

    r = TestClient(app).get("/api/weather/forecast", params={"south": 10, "west": 0, "north": 5,
                                                             "east": 5})
    assert r.status_code == 400 and r.json()["detail"] == "Empty bounding box"
