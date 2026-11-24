"""Tests for the marine layer: sda/marine.py and sda/routes/marine.py (task B8).

Fixtures in tests/data/marine are trimmed live answers saved on 2026-11-24:
Open-Meteo marine and wind off the Golden Gate, a three-place marine grid (two
sea cells and Denver), NOAA CO-OPS stations and the San Francisco high and low
tides, CHS stations and the Vancouver high and low tides. The fetcher is
swapped for a table, so nothing touches the network.
"""

from __future__ import annotations

import asyncio
import json
import time
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

import pytest
from fastapi.testclient import TestClient

from sda import marine, vesselinfo
from sda.api import app

DATA = Path(__file__).resolve().parent / "data" / "marine"


def load(name: str) -> Any:
    return json.loads((DATA / name).read_text(encoding="utf-8"))


def run(coro: Any) -> Any:
    return asyncio.run(coro)


class Table:
    """A fake fetcher: the first matching URL fragment answers; records every call."""

    def __init__(self, routes: list[tuple[str, int, Any]]) -> None:
        self.routes = routes
        self.calls: list[str] = []

    async def __call__(self, url: str, host: str) -> tuple[int, Any]:
        self.calls.append(url)
        for frag, status, body in self.routes:
            if frag in url:
                return status, json.loads(json.dumps(body))
        return 404, None


@pytest.fixture(autouse=True)
def _fresh() -> Any:
    marine.clear_cache()
    yield
    marine.set_fetcher(None)
    marine.clear_cache()


def use(routes: list[tuple[str, int, Any]]) -> Table:
    t = Table(routes)
    marine.set_fetcher(t)
    return t


# ---------------------------------------------------------------- parsing


def test_parse_marine_fixture() -> None:
    p = marine.parse_marine_point(load("open_meteo_marine_point_sf.json"),
                                  load("open_meteo_wind_point_sf.json"))
    assert p is not None
    assert len(p["times"]) == 48
    assert p["times"][0] == "2026-11-24T00:00Z"
    s = p["series"]
    assert s["wave_m"][0] == 1.28
    assert s["wave_dir"][0] == 269.0
    assert s["swell_m"][0] == 1.12
    assert s["sst_c"][0] == 17.3
    # 0.4 km/h from Open-Meteo is 0.22 kn
    assert s["current_kn"][0] == pytest.approx(0.4 / 1.852, abs=0.01)
    assert s["sea_level_m"][0] == -0.95
    assert s["wind_kn"][0] == 8.7
    assert p["sea"] is True and p["wind"] is True
    assert p["model_cell"] == {"lat": 37.7917, "lon": -122.625}
    # The model's sea level gives roughly two highs and two lows a day.
    kinds = [e["type"] for e in p["tide_extremes"]]
    assert 6 <= len(kinds) <= 9
    assert all(a != b for a, b in zip(kinds, kinds[1:], strict=False))


def test_parse_marine_without_wind_keeps_marine() -> None:
    p = marine.parse_marine_point(load("open_meteo_marine_point_sf.json"), {"bad": 1})
    assert p is not None
    assert p["wind"] is False
    assert p["series"]["wind_kn"] == [None] * 48
    assert p["series"]["wave_m"][0] == 1.28


def test_parse_marine_rejects_bad_lengths_and_values() -> None:
    block = load("open_meteo_marine_point_sf.json")
    block["hourly"]["wave_height"] = block["hourly"]["wave_height"][:5]
    assert marine.parse_marine_point(block) is None
    block = load("open_meteo_marine_point_sf.json")
    block["hourly"]["wave_height"][0] = 999
    block["hourly"]["sea_surface_temperature"][1] = "warm"
    p = marine.parse_marine_point(block)
    assert p is not None
    assert p["series"]["wave_m"][0] is None
    assert p["series"]["sst_c"][1] is None


def test_sea_level_extremes_refines_between_hours() -> None:
    hour = 3600
    epochs = [1_800_000_000 + i * hour for i in range(5)]
    # symmetric peak between hours 2 and 3
    levels: list[float | None] = [0.0, 0.8, 1.0, 1.0, 0.8]
    ext = marine.sea_level_extremes(epochs, levels)
    assert len(ext) == 1
    assert ext[0]["type"] == "H"
    assert ext[0]["t"] == marine._iso(epochs[2] + 1800)
    assert ext[0]["h_m"] >= 1.0


def test_parse_grid_drops_land() -> None:
    pts = [(37.8, -122.6), (50.0, -5.0), (39.7, -105.0)]
    g = marine.parse_marine_grid(load("open_meteo_marine_grid3.json"), pts)
    assert g is not None
    assert g["land"] == 1
    assert [p["lat"] for p in g["points"]] == [37.8, 50.0]
    assert len(g["times"]) == 8  # 24 hours at 3-hour steps
    assert g["times"][1] == "2026-11-24T03:00Z"
    first = g["points"][0]
    assert first["h"][0] == 1.28 and first["sst"][0] == 17.3
    assert set(first) == {"lat", "lon", "h", "hd", "sst", "cur", "cd"}
    assert marine.parse_marine_grid(load("open_meteo_marine_grid3.json"), pts[:2]) is None


def test_tide_hilo_fixture() -> None:
    events, err = marine.parse_coops_hilo(load("coops_hilo_9414290.json"))
    assert err is None
    assert events[0] == {"t": "2026-11-24T00:18Z", "h_m": -0.34, "type": "L"}
    assert events[1] == {"t": "2026-11-24T07:31Z", "h_m": 1.47, "type": "H"}
    assert {e["type"] for e in events} == {"H", "L"}
    assert len(events) >= 11  # three days of mixed semidiurnal tides


def test_chs_hilo_infers_high_and_low() -> None:
    events, err = marine.parse_chs_hilo(load("chs_hilo_vancouver.json"))
    assert err is None
    assert events[0] == {"t": "2026-11-24T06:50Z", "h_m": 0.34, "type": "L"}
    assert events[1]["type"] == "H" and events[1]["h_m"] == 4.68
    assert events[2]["type"] == "L" and events[2]["h_m"] == 3.52
    kinds = [e["type"] for e in events]
    assert all(a != b for a, b in zip(kinds, kinds[1:], strict=False))


def test_coops_error_is_a_sentence() -> None:
    events, err = marine.parse_coops_hilo(
        {"error": {"message": " The station is not a valid station or there is system error."}})
    assert events == []
    assert err is not None and err.startswith("NOAA CO-OPS has no predictions")


def test_station_parsers() -> None:
    noaa = marine.parse_coops_stations(load("coops_stations_trimmed.json"))
    sf = next(s for s in noaa if s["id"] == "9414290")
    assert sf["name"] == "SAN FRANCISCO (Golden Gate), CA"
    assert sf["kind"] == "harmonic" and sf["source"] == "NOAA CO-OPS"
    chs = marine.parse_chs_stations(load("chs_stations_trimmed.json"))
    van = next(s for s in chs if s["name"] == "Vancouver")
    assert van["id"] == "chs-07735" and van["uuid"] == "5cebf1de3d0f4a073c4bb943"


# ---------------------------------------------------------------- the sentence


def test_not_for_navigation_sentence() -> None:
    use([("marine-api", 200, load("open_meteo_marine_point_sf.json")),
         ("api.open-meteo.com", 200, load("open_meteo_wind_point_sf.json"))])
    client = TestClient(app)
    point = client.get("/api/marine/point?lat=37.8&lon=-122.6").json()
    assert point["not_for_navigation"] == marine.NOT_FOR_NAVIGATION
    assert point["not_for_navigation"].startswith("Not for navigation.")
    assert "not suitable for coastal navigation" in point["not_for_navigation"]
    assert point["error"] is None and point["sea"] is True
    charts = client.get("/api/marine/charts?south=36&west=-124&north=39&east=-121").json()
    assert charts["not_for_navigation"] == marine.NOT_FOR_NAVIGATION
    # The globe module carries the same sentence on its panel and every card.
    js = (Path(__file__).resolve().parent.parent / "src" / "sda" / "templates" / "static" / "js"
          / "marine.js").read_text(encoding="utf-8")
    assert "'Not for navigation. These are model forecasts; Open-Meteo says its ' +" in js


def test_failure_is_a_sentence_not_a_blank() -> None:
    use([("marine-api", 429, None)])
    a = run(marine.marine_point(37.8, -122.6))
    assert a["error"] == marine.RATE_LIMITED
    assert a["not_for_navigation"]
    marine.clear_cache()
    use([("marine-api", 0, None)])
    g = run(marine.marine_grid(36, -124, 39, -121))
    assert g["error"] == marine.UNAVAILABLE and g["points"] == []


def test_land_point_says_no_sea() -> None:
    land = load("open_meteo_marine_grid3.json")[2]
    use([("marine-api", 200, land), ("api.open-meteo.com", 500, None)])
    a = run(marine.marine_point(39.7, -105.0))
    assert a["sea"] is False and a["message"] == marine.NO_SEA


def test_point_is_cached() -> None:
    t = use([("marine-api", 200, load("open_meteo_marine_point_sf.json")),
             ("api.open-meteo.com", 200, load("open_meteo_wind_point_sf.json"))])
    run(marine.marine_point(37.8, -122.6))
    run(marine.marine_point(37.801, -122.601))
    assert len(t.calls) == 2  # one marine, one wind; the second ask was a cache hit


def test_budget_spent_says_so() -> None:
    use([("marine-api", 200, load("open_meteo_marine_point_sf.json"))])
    marine._budget.update({"day": int(time.time() // 86400),
                           "used": marine.DAILY_PLACES})
    a = run(marine.marine_point(37.8, -122.6))
    assert a["error"] == marine.BUDGET_SPENT


def test_along_picks_nearest_hour() -> None:
    point = load("open_meteo_marine_point_sf.json")
    wind = load("open_meteo_wind_point_sf.json")
    use([("marine-api", 200, [point, point]), ("api.open-meteo.com", 200, [wind, wind])])
    t0 = 1795478400  # 2026-11-24T00:00Z
    client = TestClient(app)
    a = client.get(f"/api/marine/along?points=37.8,-122.6,{t0 + 600};37.0,-123.0,{t0 + 6 * 3600}"
                   ).json()
    assert a["error"] is None
    first, second = a["points"]
    assert first["wave_m"] == point["hourly"]["wave_height"][0]
    assert second["wave_m"] == point["hourly"]["wave_height"][6]
    assert second["wind_kn"] == wind["hourly"]["wind_speed_10m"][6]
    assert "sea_level_m" not in first
    bad = client.get("/api/marine/along?points=91,0,1")
    assert bad.status_code == 400


def test_grid_route() -> None:
    grid3 = load("open_meteo_marine_grid3.json")

    async def fetch(url: str, host: str) -> tuple[int, Any]:
        n = url.split("latitude=")[1].split("&")[0].count(",") + 1
        return 200, [grid3[i % 2] for i in range(n)]

    marine.set_fetcher(fetch)
    a = TestClient(app).get("/api/marine/grid?south=36&west=-124&north=39&east=-121").json()
    assert a["error"] is None
    assert a["step_hours"] == 3 and len(a["times"]) == 8
    assert len(a["points"]) == a["cols"] * a["rows"]


# ---------------------------------------------------------------- tides


def test_tide_routes() -> None:
    use([("mdapi/prod/webapi/stations.json", 200, load("coops_stations_trimmed.json")),
         ("datagetter", 200, load("coops_hilo_9414290.json")),
         ("api-iwls.dfo-mpo.gc.ca/api/v1/stations?", 200, load("chs_stations_trimmed.json")),
         ("/data?time-series-code=wlp-hilo", 200, load("chs_hilo_vancouver.json"))])
    client = TestClient(app)
    st = client.get("/api/tides/stations?south=37&west=-123&north=38.5&east=-121.5").json()
    assert [s["id"] for s in st["stations"]] == ["9414131", "9414290"]
    assert all("uuid" not in s for s in st["stations"])
    sf = client.get("/api/tides/9414290").json()
    assert sf["name"] == "SAN FRANCISCO (Golden Gate), CA"
    assert sf["datum"].startswith("MLLW") and sf["events"][1]["type"] == "H"
    assert sf["note"] == marine.TIDE_NOTE
    van = client.get("/api/tides/chs-07735").json()
    assert van["name"] == "Vancouver" and van["events"][1]["h_m"] == 4.68
    assert client.get("/api/tides/not-a-station").status_code == 404


def test_tide_table_next_event() -> None:
    use([("mdapi", 200, load("coops_stations_trimmed.json")),
         ("datagetter", 200, load("coops_hilo_9414290.json"))])
    now = 1795478400 + 8 * 3600  # 08:00Z, after the 07:31 high
    a = run(marine.tide_table("9414290", now=now))
    assert a["next"] == {"t": "2026-11-24T11:52Z", "h_m": 0.86, "type": "L"}
    assert "begin_date=20261124" in marine.coops_url("9414290", datetime(2026, 11, 24, tzinfo=UTC))


def test_tides_down_says_so() -> None:
    use([("mdapi", 503, None), ("api-iwls", 0, None)])
    st = run(marine.tide_stations(37, -123, 38.5, -121.5))
    assert st["stations"] == []
    assert "NOAA CO-OPS did not answer" in st["error"]
    assert "Canadian Hydrographic Service did not answer" in st["error"]


# ---------------------------------------------------------------- charts and density


def test_density_outside_europe_says_so() -> None:
    client = TestClient(app)
    pacific = client.get("/api/marine/charts?south=36&west=-124&north=39&east=-121").json()
    d = pacific["density"]
    assert d["in"] is False
    assert d["sentence"] == marine.DENSITY_OUTSIDE
    assert "European waters only" in d["sentence"]
    assert "not global density" in d["sentence"]
    assert d["box"] == list(marine.EMODNET_BOX)  # the outline the globe draws
    assert pacific["enc"]["in"] is True and pacific["enc"]["sentence"] is None
    channel = client.get("/api/marine/charts?south=48&west=-6&north=52&east=2").json()
    assert channel["density"]["in"] is True and channel["density"]["sentence"] is None
    assert channel["density"]["layer"] == "vesseldensity_allavg"
    assert channel["enc"]["in"] is False
    assert channel["enc"]["sentence"] == marine.ENC_OUTSIDE


def test_coverage_across_the_antimeridian() -> None:
    # A view from 175E to 165W covers the western Aleutians and Alaska.
    c = marine.chart_coverage(50, 175, 55, -165)
    assert c["enc"]["in"] is True
    assert marine.chart_coverage(-50, 175, -40, -165)["enc"]["in"] is False


def test_own_sample_density_is_labelled() -> None:
    now = 1_800_000_000.0
    tracks = {
        "111": [{"t": now - 600, "lat": 37.81, "lon": -122.52},
                {"t": now - 300, "lat": 37.82, "lon": -122.51}],
        "222": [{"t": now - 300, "lat": 37.83, "lon": -122.55},
                {"t": now - 50_000, "lat": 37.83, "lon": -122.55}],  # older than 12 h
        "333": [{"t": now - 300, "lat": 10.0, "lon": 10.0}],  # outside the view
    }
    a = marine.sample_density(37, -123, 38.5, -121.5, now=now, tracks=tracks)
    assert a["label"] == "Vantage's own sample, not global density"
    assert "not global traffic density" in a["note"]
    assert a["ships"] == 2 and a["reports"] == 3
    assert sum(c["reports"] for c in a["cells"]) == 3
    assert a["message"] is None
    empty = marine.sample_density(37, -123, 38.5, -121.5, now=now, tracks={})
    assert empty["cells"] == [] and empty["message"] == marine.OWN_SAMPLE_EMPTY


def test_own_sample_reads_vesselinfo() -> None:
    vesselinfo.reset()
    try:
        now = vesselinfo.utc_now()
        vesselinfo.record_position("366999000", now - 60, 37.8, -122.5, 10.0)
        a = TestClient(app).get(
            "/api/marine/density/sample?south=37&west=-123&north=38.5&east=-121.5").json()
        assert a["ships"] == 1 and a["cells"][0]["ships"] == 1
    finally:
        vesselinfo.reset()
