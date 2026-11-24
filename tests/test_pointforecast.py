"""Point forecast, sounding and route weather (sda.pointforecast, /api/forecast/*).

Fixtures are real Open-Meteo answers captured on 2026-11-23 (generation times
removed, ``timeformat=unixtime``):

* open_meteo_point_models.json: Zurich (47.37 N 8.54 E), ECMWF IFS, GFS and
  ICON, 16 days hourly of the six meteogram variables;
* open_meteo_ensemble.json: the same place from the ensemble API, ECMWF IFS
  0.25 with its 51 members, cut to the first 72 hours;
* open_meteo_sounding.json: Denver (39.7 N 105.0 W, ground 1,596 m) for
  2026-11-24 18:00 UTC at ten pressure levels;
* open_meteo_route.json: three places between Zurich and Bern, 08:00 to 12:00
  UTC on 2026-11-24, the seven route variables.

Open-Meteo is replaced by a fake that records the URLs it was sent.
"""

from __future__ import annotations

import json
from datetime import UTC, datetime
from pathlib import Path
from urllib.parse import parse_qs, urlsplit

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

from sda import forecastgrid, pointforecast
from sda.routes.pointforecast import router

DATA = Path(__file__).resolve().parent / "data"
T0 = 1795478400  # 2026-11-24 00:00 UTC


def load(name: str):
    return json.loads((DATA / name).read_text(encoding="utf-8"))


class FakeOpenMeteo:
    def __init__(self) -> None:
        self.urls: list[str] = []
        self.status = 200
        self.ensemble_status = 200

    async def __call__(self, url: str) -> tuple[int, object]:
        self.urls.append(url)
        if "/static/meta.json" in url:
            return 200, load("open_meteo_meta_icon_d2.json")
        if "ensemble-api" in url:
            if self.ensemble_status != 200:
                return self.ensemble_status, None
            return 200, load("open_meteo_ensemble.json")
        if self.status != 200:
            return self.status, None
        q = parse_qs(urlsplit(url).query)
        if "start_hour" in q and "temperature_850hPa" in q["hourly"][0]:
            return 200, load("open_meteo_sounding.json")
        if "start_hour" in q:
            blocks = load("open_meteo_route.json")
            n = len(q["latitude"][0].split(","))
            return 200, [blocks[i % len(blocks)] for i in range(n)]
        body = load("open_meteo_point_models.json")
        asked = q["models"][0].split(",")
        if asked != list(pointforecast.DEFAULT_MODELS):
            # Other models get the captured models' series under their own names.
            hourly = body["hourly"]
            renamed = {"time": hourly["time"]}
            for name, src in zip(asked, pointforecast.DEFAULT_MODELS, strict=False):
                for var in pointforecast.POINT_VARIABLES:
                    key = var if len(asked) == 1 else f"{var}_{name}"
                    renamed[key] = hourly[f"{var}_{src}"]
            body["hourly"] = renamed
        return 200, body


@pytest.fixture
def fake(monkeypatch: pytest.MonkeyPatch) -> FakeOpenMeteo:
    stub = FakeOpenMeteo()
    monkeypatch.setattr(forecastgrid, "fetch_open_meteo", stub)
    monkeypatch.setattr(forecastgrid, "MINUTE_UNITS", 10**6)
    monkeypatch.setattr(forecastgrid, "HOUR_UNITS", 10**6)
    forecastgrid.clear_cache()
    pointforecast.clear_cache()
    return stub


@pytest.fixture
def client(fake: FakeOpenMeteo) -> TestClient:
    app = FastAPI()
    app.include_router(router)
    return TestClient(app)


# ---------------------------------------------------------------- point


def test_point_series_per_model(client, fake):
    body = client.get("/api/forecast/point", params={"lat": 47.37, "lon": 8.54}).json()
    assert "error" not in body
    assert body["models"] == ["ecmwf_ifs025", "gfs_seamless", "icon_seamless"]
    assert len(body["times"]) == 384 and body["times"][0] == "2026-11-24T00:00Z"
    assert body["series"]["ecmwf_ifs025"]["temperature_2m"][:3] == [2.3, 2.5, 2.7]
    assert body["series"]["gfs_seamless"]["temperature_2m"][:3] == [2.6, 2.8, 3.0]
    assert set(body["series"]["icon_seamless"]) == set(pointforecast.POINT_VARIABLES)
    assert body["elevation_m"] == 422
    point_url = fake.urls[0]
    q = parse_qs(urlsplit(point_url).query)
    assert q["models"] == ["ecmwf_ifs025,gfs_seamless,icon_seamless"]
    assert q["forecast_days"] == ["16"]
    # The second look at the same place is the cache.
    client.get("/api/forecast/point", params={"lat": 47.37, "lon": 8.54})
    assert len([u for u in fake.urls if "meta.json" not in u]) == 2


def test_model_names_passed_and_checked(client, fake):
    r = client.get("/api/forecast/point",
                   params={"lat": 47.37, "lon": 8.54, "models": "best,icon_d2"})
    assert r.status_code == 200
    q = parse_qs(urlsplit(fake.urls[0]).query)
    assert q["models"] == ["best_match,icon_d2"]
    assert r.json()["model_runs"] == {"icon_d2": "2026-11-24T03:00Z"}
    for bad in ["gfs025", "a,b,c,d,e", "", "icon_d2;drop"]:
        assert client.get("/api/forecast/point",
                          params={"lat": 1, "lon": 1, "models": bad}).status_code == 400


def test_ensemble_percentiles(client, fake):
    ens = client.get("/api/forecast/point", params={"lat": 47.37, "lon": 8.54}).json()["ensemble"]
    assert ens["members"] == 51 and ens["model"] == "ecmwf_ifs025"
    assert len(ens["times"]) == 72
    raw = load("open_meteo_ensemble.json")["hourly"]
    first = sorted(raw[k][0] for k in raw if k.startswith("temperature_2m"))
    assert len(first) == 51
    # 51 members: the 10th percentile is rank 5, the median rank 25, the 90th rank 45.
    t = ens["temperature_2m"]
    assert t["p10"][0] == round(first[5], 2)
    assert t["p50"][0] == round(first[25], 2)
    assert t["p90"][0] == round(first[45], 2)
    assert all(a <= b <= c for a, b, c in zip(t["p10"], t["p50"], t["p90"], strict=True))
    assert pointforecast.percentile([1.0, 2.0, 3.0, 4.0], 50) == 2.5
    assert pointforecast.percentile([5.0], 90) == 5.0


def test_ensemble_failure_keeps_the_models(client, fake):
    fake.ensemble_status = 502
    body = client.get("/api/forecast/point", params={"lat": 47.37, "lon": 8.54}).json()
    assert body["ensemble"] is None and "ensemble did not load" in body["ensemble_error"]
    assert len(body["series"]) == 3


def test_point_failure_is_a_sentence(client, fake):
    fake.status = 429
    body = client.get("/api/forecast/point", params={"lat": 47.37, "lon": 8.54}).json()
    assert body["error"].startswith("Open-Meteo's free allowance")


def test_point_share_runs_out(client, fake, monkeypatch):
    monkeypatch.setattr(forecastgrid, "POINT_DAILY_UNITS", 2)  # a point costs 3
    body = client.get("/api/forecast/point", params={"lat": 47.37, "lon": 8.54}).json()
    assert "resets at 00:00 UTC" in body["error"] and fake.urls == []


# ---------------------------------------------------------------- sounding


def test_sounding_levels_and_ground(client, fake, monkeypatch):
    monkeypatch.setattr(pointforecast, "within_forecast", lambda when: True)
    body = client.get("/api/forecast/sounding",
                      params={"lat": 39.7, "lon": -105.0, "time": "2026-11-24T18:10Z"}).json()
    assert body["time"] == "2026-11-24T18:00Z" and body["elevation_m"] == 1596
    levels = {lv["hpa"]: lv for lv in body["levels"]}
    assert list(levels) == list(pointforecast.LEVELS)
    # Denver's ground is at 1,596 m: 1000 and 850 hPa (1,553 m) lie under it, 700 does not.
    assert levels[1000]["below_ground"] and levels[850]["below_ground"]
    assert not levels[700]["below_ground"]
    assert levels[850]["t"] == 6.6 and levels[850]["z_m"] == 1553.0
    q = parse_qs(urlsplit(fake.urls[0]).query)
    assert q["start_hour"] == ["2026-11-24T18:00"] == q["end_hour"]
    assert len(q["hourly"][0].split(",")) == 50


def test_sounding_time_is_checked(client, fake):
    assert client.get("/api/forecast/sounding",
                      params={"lat": 1, "lon": 1, "time": "yesterday"}).status_code == 400
    assert client.get("/api/forecast/sounding",
                      params={"lat": 1, "lon": 1, "time": "2040-01-01T00:00Z"}).status_code == 400
    assert fake.urls == []


# ---------------------------------------------------------------- route


def test_route_sample_times():
    # 100 km due east along the equator in an hour, leaving at T0.
    end_lon = 100.0 / (6371.0088 * 3.141592653589793 / 180.0)
    line = [[0.0, 0.0], [end_lon / 2, 0.0], [end_lon, 0.0]]
    even = pointforecast.route_samples(line, 100_000, 3600, T0)
    assert [s["km"] for s in even] == [0.0, 25.0, 50.0, 75.0, 100.0]
    assert [s["epoch"] - T0 for s in even] == [0, 900, 1800, 2700, 3600]
    assert even[2]["lon"] == pytest.approx(end_lon / 2, abs=1e-3)
    assert even[0]["time"] == "2026-11-24T00:00Z"
    # Steps say the first half is quick (20 min) and the second slow (40 min).
    steps = [(50_000.0, 1200.0), (50_000.0, 2400.0)]
    timed = pointforecast.route_samples(line, 100_000, 3600, T0, steps)
    assert [s["epoch"] - T0 for s in timed] == [0, 600, 1200, 2400, 3600]
    # Steps that do not add up to the route (truncated lists) fall back to an even pace.
    partial = pointforecast.route_samples(line, 100_000, 3600, T0, steps[:1])
    assert [s["epoch"] - T0 for s in partial] == [0, 900, 1800, 2700, 3600]
    # A long route widens the spacing to stay within the sample cap, end included.
    long = pointforecast.route_samples([[0.0, 0.0], [40.0, 0.0]], 4_000_000, 36000, T0)
    assert len(long) <= pointforecast.MAX_ROUTE_SAMPLES and long[-1]["km"] == 4000.0
    assert pointforecast.route_samples([[0.0, 0.0]], 1000, 60, T0) == []


def test_route_weather_picks_the_hour_of_passage(client, fake):
    line = [[8.54, 47.37], [8.0, 47.2], [7.45, 46.95]]
    body = client.post("/api/forecast/route", json={
        "geometry": line, "distance_m": 100_000, "duration_s": 4 * 3600,
        "depart": "2026-11-24T08:00:00Z",
    }).json()
    assert "error" not in body and body["every_km"] == 25.0
    samples = body["samples"]
    assert [s["km"] for s in samples] == [0.0, 25.0, 50.0, 75.0, 100.0]
    assert [s["time"] for s in samples] == ["2026-11-24T08:00Z", "2026-11-24T09:00Z",
                                            "2026-11-24T10:00Z", "2026-11-24T11:00Z",
                                            "2026-11-24T12:00Z"]
    route = load("open_meteo_route.json")
    assert samples[0]["temperature_2m"] == route[0]["hourly"]["temperature_2m"][0]
    assert samples[1]["temperature_2m"] == route[1]["hourly"]["temperature_2m"][1]
    assert samples[0]["words"] == "Overcast" and samples[0]["level"] in {"ok", "watch", "warn"}
    q = parse_qs(urlsplit(fake.urls[0]).query)
    assert q["start_hour"] == ["2026-11-24T08:00"] and q["end_hour"] == ["2026-11-24T12:00"]
    assert len(q["latitude"][0].split(",")) == 5


def test_route_levels():
    assert pointforecast.route_level({"weather_code": 95}) == "warn"
    assert pointforecast.route_level({"wind_gusts_10m": 75.0}) == "warn"
    assert pointforecast.route_level({"visibility": 400.0}) == "warn"
    assert pointforecast.route_level({"precipitation": 2.0, "weather_code": 61}) == "watch"
    assert pointforecast.route_level({"temperature_2m": 0.0, "precipitation": 0.2}) == "watch"
    assert pointforecast.route_level({"weather_code": 3, "temperature_2m": 8.0}) == "ok"


def test_route_request_is_checked(client, fake):
    assert client.post("/api/forecast/route", json={"geometry": [[0, 0]],
                                                    "duration_s": 60}).status_code == 422
    assert client.post("/api/forecast/route", json={"geometry": [[0, 0], [1, 0]],
                                                    "duration_s": 60,
                                                    "depart": "soon"}).status_code == 400


def test_parse_when_defaults_to_utc():
    assert pointforecast.parse_when("2026-11-24T18:00").tzinfo is not None
    assert pointforecast.parse_when("2026-11-24T18:00Z") == datetime(2026, 11, 24, 18, tzinfo=UTC)


def test_routes_are_registered_on_the_app():
    from sda.api import app

    c = TestClient(app)
    r = c.get("/api/forecast/sounding", params={"lat": 1, "lon": 1, "time": "bad"})
    assert r.status_code == 400 and "ISO" in r.json()["detail"]
    assert c.get("/api/forecast/point", params={"lat": 1, "lon": 1,
                                                "models": "nope"}).status_code == 400
    assert c.post("/api/forecast/route", json={}).status_code == 422
