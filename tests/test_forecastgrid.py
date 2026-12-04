"""16-day forecast grid over the globe's view (sda.forecastgrid, GET /api/weather/forecast).

The fixture is a real Open-Meteo answer captured once on 2026-11-23 for three
points (47.5 N 7.5 E, 47.5 N 12.5 E, 52.5 N 7.5 E) with
``hourly=temperature_2m,precipitation&forecast_days=16&timezone=GMT``
(tests/data/open_meteo_forecast_grid.json, generation times removed). The
grouped fixtures are real answers captured the same day with
``timeformat=unixtime``: the surface group at three points near 30.5 N 108.5 W
(open_meteo_grid_surface.json), the sky group at three Alpine points
(open_meteo_grid_sky.json), 500 hPa wind at two points
(open_meteo_grid_aloft.json) and ICON-D2's metadata
(open_meteo_meta_icon_d2.json). Open-Meteo itself is replaced by a fake that
records the URLs it was sent.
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


def grouped(name: str) -> list:
    return json.loads((DATA / f"open_meteo_grid_{name}.json").read_text(encoding="utf-8"))


class FakeOpenMeteo:
    """Stands in for forecastgrid.fetch_open_meteo; answers one block per point asked.

    The block is the captured fixture for the group named in ``hourly``; a
    pressure level other than 500 hPa gets the 500 hPa block renamed.
    """

    def __init__(self, status: int = 200) -> None:
        self.status = status
        self.body: object = None
        self.urls: list[str] = []

    async def __call__(self, url: str) -> tuple[int, object]:
        if "/static/meta.json" in url:
            self.urls.append(url)
            meta = json.loads((DATA / "open_meteo_meta_icon_d2.json").read_text("utf-8"))
            return 200, meta
        self.urls.append(url)
        if self.status != 200:
            return self.status, self.body
        query = parse_qs(urlsplit(url).query)
        n = len(query["latitude"][0].split(","))
        hourly = query["hourly"][0]
        if hourly.startswith("cloud_cover_low"):
            block = grouped("sky")[0]
        elif hourly.startswith("wind_speed_"):
            level = hourly.split(",")[0].removeprefix("wind_speed_")
            block = grouped("aloft")[0]
            block["hourly"] = {k.replace("500hPa", level): v for k, v in block["hourly"].items()}
        else:
            block = grouped("surface")[0]
        return 200, [block] * n


@pytest.fixture
def fake(monkeypatch: pytest.MonkeyPatch) -> FakeOpenMeteo:
    stub = FakeOpenMeteo()
    monkeypatch.setattr(forecastgrid, "fetch_open_meteo", stub)
    # The minute and hour windows have their own test; elsewhere they stay out of the way.
    monkeypatch.setattr(forecastgrid, "MINUTE_UNITS", 10**6)
    monkeypatch.setattr(forecastgrid, "HOUR_UNITS", 10**6)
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
        assert grid.cols <= 24 and grid.rows <= 16
        assert len(pts) == grid.cols * grid.rows <= 384
        assert all(-90 < lat < 90 and -180 <= lon < 180 for lat, lon in pts)
    whole = grid_for_view(-90, -180, 90, 180)
    assert whole.step == 15.0 and (whole.cols, whole.rows) == (24, 12)


def test_grid_snaps_to_a_lattice_so_nearby_views_share_it():
    a = grid_for_view(**ALPS)
    b = grid_for_view(south=45.1, west=5.1, north=48.4, east=10.9)
    assert a.key == b.key and a.step == 0.25 and (a.cols, a.rows) == (24, 14)
    assert a.box() == {"south": 45.0, "west": 5.0, "north": 48.5, "east": 11.0}
    # A city-sized view still gets the 0.25 degree floor, not finer cells.
    city = grid_for_view(51.45, -0.2, 51.55, -0.05)
    assert city.step == 0.25 and city.cols * city.rows <= 2


def test_grid_across_the_antimeridian():
    grid = grid_for_view(south=-20, west=170, north=-10, east=-170)
    lons = sorted({lon for _, lon in grid.points()})
    assert grid.step == 1.0 and grid.cols == 20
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
    assert (body["cols"], body["rows"], body["step_deg"]) == (24, 14, 0.25)
    assert len(body["points"]) == 336 and len(body["times"]) == 64
    assert body["times"][0] == "2026-11-24T00:00Z" and body["step_hours"] == 6
    first = body["points"][0]
    assert len(first["t"]) == len(first["p"]) == 64 and first["p"][-1] is None
    assert body["attribution"] == "Weather data by Open-Meteo.com (CC BY 4.0)"
    assert body["model"] == "best" and "model_run" not in body
    (url,) = fake.urls
    q = parse_qs(urlsplit(url).query)
    # The whole surface group comes in one request: Open-Meteo bills places, not variables.
    assert q["hourly"] == [
        "temperature_2m,precipitation,wind_gusts_10m,pressure_msl,relative_humidity_2m"
    ]
    assert q["forecast_days"] == ["16"] and q["timezone"] == ["GMT"]
    assert q["timeformat"] == ["unixtime"] and "models" not in q
    assert len(q["latitude"][0].split(",")) == 336 == len(q["longitude"][0].split(","))


def test_answers_are_cached_per_grid(client, fake):
    client.get("/api/weather/forecast", params=ALPS)
    client.get("/api/weather/forecast", params={"south": 45.1, "west": 5.1, "north": 48.4,
                                                "east": 10.9})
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
    assert "error" not in body and len(body["points"]) == 336
    assert len(fake.urls) == 3


def test_daily_share_runs_out_with_a_sentence(client, fake, monkeypatch):
    monkeypatch.setattr(forecastgrid, "DAILY_UNITS", 400)  # the Alps grid costs 384
    client.get("/api/weather/forecast", params=ALPS)
    body = client.get("/api/weather/forecast", params={"south": -40, "west": 140, "north": -30,
                                                       "east": 150}).json()
    assert body["points"] == [] and "resets at 00:00 UTC" in body["error"]
    assert len(fake.urls) == 1
    # A grid already fetched today still answers from the cache.
    assert len(client.get("/api/weather/forecast", params=ALPS).json()["points"]) == 336


def test_empty_box_is_refused(client, fake):
    r = client.get("/api/weather/forecast", params={"south": 10, "west": 0, "north": 5, "east": 5})
    assert r.status_code == 400 and fake.urls == []


def test_route_is_registered_on_the_app():
    from sda.api import app

    r = TestClient(app).get("/api/weather/forecast", params={"south": 10, "west": 0, "north": 5,
                                                             "east": 5})
    assert r.status_code == 400 and r.json()["detail"] == "Empty bounding box"


# ---------------------------------------------------------------- B6: variables, steps, models


PLAN_VARIABLES = [
    "temperature_2m", "wind_gusts_10m", "pressure_msl", "cloud_cover_low", "cloud_cover_mid",
    "cloud_cover_high", "cape", "freezing_level_height", "visibility", "snow_depth",
    "relative_humidity_2m", "wind_speed_850hPa", "wind_speed_700hPa", "wind_speed_500hPa",
    "wind_speed_300hPa", "wind_speed_250hPa",
]


def test_variable_whitelist(client, fake):
    assert set(PLAN_VARIABLES) <= set(forecastgrid.VARIABLES)
    for bad in ["soil_temperature_0cm", "temperature_2m,cape", "wind_speed_925hPa", ""]:
        r = client.get("/api/weather/forecast", params={**ALPS, "variable": bad})
        assert r.status_code == 400, bad
    assert client.get("/api/weather/forecast", params={**ALPS, "step_hours": 2}).status_code == 400
    bad = client.get("/api/weather/forecast", params={**ALPS, "model": "gfs025"})
    assert bad.status_code == 400
    assert fake.urls == []
    # Every group stays within ten variables, which Open-Meteo bills as one call per place.
    groups = {v.group for v in forecastgrid.VARIABLES.values()}
    assert all(len(forecastgrid.group_variables(g)) <= 10 for g in groups)


def test_hourly_steps(client, fake):
    counts = {}
    for hours in (1, 3, 6):
        body = client.get("/api/weather/forecast",
                          params={**ALPS, "variable": "wind_gusts_10m",
                                  "step_hours": hours}).json()
        assert "error" not in body and body["step_hours"] == hours
        counts[hours] = len(body["times"])
        assert all(len(p["v"]) == counts[hours] for p in body["points"])
    assert counts == {1: 384, 3: 128, 6: 64}
    # One fetch served all three step sizes, and the gusts are the fixture's hourly values.
    assert len(fake.urls) == 1
    raw = grouped("surface")[0]["hourly"]["wind_gusts_10m"]
    body = client.get("/api/weather/forecast",
                      params={**ALPS, "variable": "wind_gusts_10m", "step_hours": 3}).json()
    assert body["points"][0]["v"][:3] == [raw[0], raw[3], raw[6]]
    assert body["times"][:2] == ["2026-11-24T00:00Z", "2026-11-24T03:00Z"]
    assert body["units"] == "km/h" and body["label"] == "Wind gusts, 10 m"


def test_rain_sums_over_the_step():
    hours = [h * 3600 for h in range(12)]
    rain: list[float | None] = [0.5] * 12
    times, vals = forecastgrid.step_values(hours, rain, 3, summed=True, digits=1)
    assert times == [0, 10800, 21600, 32400]
    assert vals == [1.5, 1.5, 1.5, None]  # the last window runs past the data


def test_variables_share_one_request_per_group(client, fake):
    for name in ["temperature_2m", "wind_gusts_10m", "pressure_msl", "relative_humidity_2m"]:
        client.get("/api/weather/forecast", params={**ALPS, "variable": name})
    client.get("/api/weather/forecast", params=ALPS)  # the temperature-and-rain overlay too
    assert len(fake.urls) == 1
    for name in ["cloud_cover_low", "cape", "snow_depth"]:
        body = client.get("/api/weather/forecast", params={**ALPS, "variable": name}).json()
        assert "error" not in body and body["points"][0]["v"][0] is not None
    assert len(fake.urls) == 2


def test_wind_aloft_carries_direction(client, fake):
    body = client.get("/api/weather/forecast",
                      params={**ALPS, "variable": "wind_speed_300hPa"}).json()
    q = parse_qs(urlsplit(fake.urls[-1]).query)
    assert q["hourly"] == ["wind_speed_300hPa,wind_direction_300hPa"]
    first = body["points"][0]
    assert first["v"][0] == 77.3 and first["d"][0] == 290.0
    assert len(first["d"]) == len(first["v"]) == 64


def test_model_names_passed(client, fake):
    body = client.get("/api/weather/forecast",
                      params={**ALPS, "variable": "temperature_2m", "model": "icon_d2"}).json()
    grid_urls = [u for u in fake.urls if "meta.json" not in u]
    meta_urls = [u for u in fake.urls if "meta.json" in u]
    assert parse_qs(urlsplit(grid_urls[0]).query)["models"] == ["icon_d2"]
    assert meta_urls == ["https://api.open-meteo.com/data/dwd_icon_d2/static/meta.json"]
    # last_run_initialisation_time 1795489200 is 2026-11-24 03:00 UTC.
    assert body["model_run"] == "2026-11-24T03:00Z"
    assert body["model"] == "icon_d2" and "ICON-D2" in body["model_label"]
    # A model's answer is cached apart from the best match's.
    client.get("/api/weather/forecast", params={**ALPS, "variable": "temperature_2m"})
    assert len([u for u in fake.urls if "meta.json" not in u]) == 2
    for name in ["ecmwf_ifs025", "gfs_seamless", "icon_seamless", "meteofrance_arome_france_hd",
                 "ncep_hrrr_conus", "ukmo_uk_deterministic_2km"]:
        assert name in forecastgrid.MODELS


def test_regional_model_outside_its_area_is_a_sentence(client, fake):
    fake.status = 400
    fake.body = {"reason": "No data is available for this location", "error": True}
    body = client.get("/api/weather/forecast",
                      params={"south": 30, "west": -110, "north": 35, "east": -100,
                              "model": "icon_d2"}).json()
    assert body["points"] == [] and "covers Germany" in body["error"]


def test_trailing_empty_steps_are_cut():
    pts = [(47.0, 8.0)]
    hours = [1795478400 + h * 3600 for h in range(12)]
    block = {"hourly": {"time": hours, **{n: [1.0] * 4 + [None] * 8
                                          for n in forecastgrid.group_variables("surface")}}}
    pack = forecastgrid.parse_pack([block], pts, forecastgrid.group_variables("surface"))
    assert pack is not None
    out = forecastgrid.variable_answer(pack, pts, forecastgrid.VARIABLES["wind_gusts_10m"], 1)
    assert len(out["times"]) == 4 and out["points"][0]["v"] == [1.0] * 4


def test_isobar_levels():
    assert forecastgrid.isobar_levels([1001.2, None, 1013.0, 1019.9]) == [1004, 1008, 1012, 1016]
    assert forecastgrid.isobar_levels([1012.0]) == [1012]
    assert forecastgrid.isobar_levels([1013.0, 1014.5]) == []
    assert forecastgrid.isobar_levels([None]) == []


def test_pressure_answer_has_isobars_every_4_hpa(client, fake):
    body = client.get("/api/weather/forecast",
                      params={**ALPS, "variable": "pressure_msl"}).json()
    levels = body["isobar_levels"]
    assert levels and all(lv % 4 == 0 for lv in levels)
    assert [b - a for a, b in zip(levels, levels[1:], strict=False)] == [4] * (len(levels) - 1)
    values = [v for p in body["points"] for v in p["v"] if v is not None]
    assert min(values) <= levels[0] and levels[-1] <= max(values)


def test_budget_arithmetic_stays_inside_open_meteo_free_limits():
    # A full 24 by 16 grid for 16 days costs 384 x 16/14 = 439 calls.
    assert forecastgrid.call_units(384, 5, 16) == 439
    assert forecastgrid.call_units(1, 50, 1) == 5
    wind = 2 * 2232  # the global wind layer's most a day (routes/weather.py)
    assert wind + forecastgrid.DAILY_UNITS + forecastgrid.POINT_DAILY_UNITS <= 10_000
    assert 2232 + forecastgrid.HOUR_UNITS <= 5_000
    assert forecastgrid.MINUTE_UNITS < 600 and forecastgrid.call_units(384, 10, 16) <= 560


def test_minute_window_answers_when_to_try_again(client, fake, monkeypatch):
    monkeypatch.setattr(forecastgrid, "MINUTE_UNITS", 560)
    client.get("/api/weather/forecast", params=ALPS)  # 384 calls
    body = client.get("/api/weather/forecast",
                      params={**ALPS, "variable": "cape"}).json()  # another 384
    assert body["points"] == [] and "600 calls a minute" in body["error"]
    assert 1 <= body["retry_after_s"] <= 60 and len(fake.urls) == 1
    assert forecastgrid.budget_state()["grid_used"] == 384
