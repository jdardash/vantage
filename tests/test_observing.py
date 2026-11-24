"""Tests for observing conditions and light pollution (sda/observing.py, routes/observing.py).

Offline: the 7Timer! and Open-Meteo answers are live captures from 2026-11-24 for
Boulder, Colorado (tests/data/observing/), served through an httpx.MockTransport;
OSRM is replaced by a fake ``directions.fetch_json``. The light pollution atlas is
a small synthetic grid written to a temporary SDA_LIGHT_DIR.
"""

from __future__ import annotations

import json
import math
import struct
import zlib
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Any

import httpx
import numpy as np
import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

from sda import directions, hostthrottle, observing
from sda.routes.observing import router

DATA = Path(__file__).parent / "data" / "observing"
NOW = datetime(2026, 11, 24, 7, 30, tzinfo=UTC)
BOULDER = (40.0, -105.27)


def load(name: str) -> Any:
    return json.loads((DATA / name).read_text(encoding="utf-8"))


@pytest.fixture(autouse=True)
def _clean(monkeypatch: pytest.MonkeyPatch, tmp_path: Path):
    observing.clear_cache()
    observing._finder_cache.clear()
    monkeypatch.setenv("SDA_LIGHT_DIR", str(tmp_path / "light-unbuilt"))

    async def no_wait(host: str, gap_s: float = 1.0) -> None:
        return None

    monkeypatch.setattr(hostthrottle, "wait_turn", no_wait)
    yield
    observing._transport = None
    observing.clear_cache()


def serve(handler) -> list[str]:
    seen: list[str] = []

    def wrapped(request: httpx.Request) -> httpx.Response:
        seen.append(str(request.url))
        return handler(request)

    observing._transport = httpx.MockTransport(wrapped)
    return seen


def fixtures_handler(request: httpx.Request) -> httpx.Response:
    if request.url.host == observing.SEVEN_TIMER_HOST:
        return httpx.Response(200, text=json.dumps(load("7timer_astro_boulder.json")))
    if request.url.host == observing.OPEN_METEO_HOST:
        return httpx.Response(200, json=load("openmeteo_clouds_boulder.json"))
    return httpx.Response(404)


def client() -> TestClient:
    app = FastAPI()
    app.include_router(router)
    return TestClient(app)


def make_atlas(folder: Path, bright: dict[tuple[int, int], int] | None = None) -> observing.Atlas:
    """A 0.5 degree grid from 85 N to 60 S; every cell no light unless named in ``bright``."""
    folder.mkdir(parents=True, exist_ok=True)
    rows, cols, step = 290, 720, 0.5
    codes = np.zeros((rows, cols), dtype=np.uint8)
    for (r, c), code in (bright or {}).items():
        codes[r, c] = code
    (folder / observing.ATLAS_DATA).write_bytes(codes.tobytes())
    (folder / observing.ATLAS_HEADER).write_text(json.dumps({
        "rows": rows, "cols": cols, "west": -180.0, "north": 85.0, "step_deg": step,
        "max_level": 3, "built": "2026-11-24T00:00Z"}), encoding="utf-8")
    observing._atlas_cache.clear()
    atlas = observing.load_atlas(folder)
    assert atlas is not None
    return atlas


def cell(lat: float, lon: float) -> tuple[int, int]:
    return int((85.0 - lat) // 0.5), int((lon + 180.0) // 0.5)


# ---------------------------------------------------------------- parsing


def test_parse_7timer_fixture():
    got = observing.parse_7timer(load("7timer_astro_boulder.json"))
    assert got is not None
    assert got["init"] == "2026-11-24T00:00Z"
    steps = got["steps"]
    assert len(steps) == 24
    first = steps[0]
    assert first["time"] == "2026-11-24T03:00Z"
    assert first["cloud_index"] == 3 and first["cloud_pct"] == [19, 31]
    assert first["seeing_index"] == 3 and first["seeing_arcsec"] == [0.75, 1.0]
    assert first["transparency_index"] == 4 and first["transparency_mag"] == [0.5, 0.6]
    assert first["temp_c"] == -5 and first["wind_dir"] == "E"
    assert steps[-1]["time"] == "2026-11-27T00:00Z"
    # The worst bins have no upper bound.
    assert observing.SEEING_ARCSEC[8] == (2.5, None)
    assert observing.TRANSPARENCY_MAG[8] == (1.0, None)


def test_parse_7timer_rejects_garbage_and_missing_values():
    assert observing.parse_7timer(None) is None
    assert observing.parse_7timer({"init": "nope", "dataseries": []}) is None
    got = observing.parse_7timer({"init": "2026112400", "dataseries": [
        {"timepoint": 3, "cloudcover": -9999, "seeing": 12, "transparency": "x"}]})
    assert got is not None
    s = got["steps"][0]
    assert s["cloud_index"] is None and s["seeing_index"] is None
    assert s["transparency_index"] is None and s["cloud_pct"] is None


def test_parse_open_meteo_fixture():
    got = observing.parse_open_meteo(load("openmeteo_clouds_boulder.json"))
    assert got is not None
    assert len(got) == 96
    first = got["2026-11-24T00:00Z"]
    assert set(first) == {"low", "mid", "high", "total"}
    assert all(v is None or 0 <= v <= 100 for row in got.values() for v in row.values())
    assert observing.parse_open_meteo({"hourly": {}}) is None


# ---------------------------------------------------------------- Sun and Moon


def test_moon_matches_meeus_example_47a():
    # Meeus, Astronomical Algorithms, example 47.a: 1992 April 12, 0h TD.
    lon, lat, dist = observing.moon_ecliptic(datetime(1992, 4, 12, tzinfo=UTC))
    assert abs(lon - 133.162655) < 0.02
    assert abs(lat - -3.229126) < 0.02
    assert abs(dist - 368409.7) < 100.0


def test_moon_illumination_full_and_new():
    full, _ = observing.moon_illumination(datetime(2026, 11, 24, 15, tzinfo=UTC))
    new, _ = observing.moon_illumination(datetime(2026, 11, 9, 7, tzinfo=UTC))
    assert full > 0.98
    assert new < 0.02
    _, waxing = observing.moon_illumination(datetime(2026, 11, 16, tzinfo=UTC))
    assert waxing is True


def test_dark_window():
    lat, lon = BOULDER
    start = datetime(2026, 11, 24, 0, tzinfo=UTC)
    wins = observing.dark_windows(lat, lon, start, 48)
    assert len(wins) == 2
    for a, b in wins:
        # Each edge is where the Sun crosses -18 degrees, to the minute.
        for edge in (a, b):
            if start < edge < start + timedelta(hours=48):
                assert abs(observing.sun_altitude(lat, lon, edge) - -18.0) < 0.3
        assert timedelta(hours=10) < b - a < timedelta(hours=12)
    # A June night at 60 N never gets astronomically dark; the pole in December always is.
    assert observing.dark_windows(60.0, 10.0, datetime(2026, 6, 21, tzinfo=UTC), 24) == []
    polar = observing.dark_windows(89.0, 0.0, datetime(2026, 12, 21, tzinfo=UTC), 24)
    assert polar == [(datetime(2026, 12, 21, tzinfo=UTC), datetime(2026, 12, 22, tzinfo=UTC))]


def test_darkness_ramp():
    assert observing.darkness(-30.0) == 1.0
    assert observing.darkness(-18.0) == 1.0
    assert observing.darkness(-15.0) == pytest.approx(0.5)
    assert observing.darkness(-12.0) == 0.0
    assert observing.darkness(10.0) == 0.0


# ---------------------------------------------------------------- score


def test_score_formula():
    # Perfect: dark, clear, best seeing and transparency, no Moon.
    assert observing.score(-30.0, 0.0, 1, 1, False, 0.0)[0] == 100
    # Average seeing and transparency (index 4): 0.6 + 0.2 * 4/7 * 2 = 0.8286.
    val, parts = observing.score(-30.0, 0.0, 4, 4, False, 0.0)
    assert val == 83
    assert parts == {"D": 1.0, "C": 0.0, "S": 0.571, "T": 0.571, "M": 0.0}
    # 50 % cloud and a full Moon up halve twice: 100 * 0.5 * 1 * 0.5 = 25.
    assert observing.score(-30.0, 50.0, 1, 1, True, 1.0)[0] == 25
    # The same Moon below the horizon costs nothing.
    assert observing.score(-30.0, 50.0, 1, 1, False, 1.0)[0] == 50
    # Daylight is zero whatever the sky; unknown cloud counts as overcast.
    assert observing.score(20.0, 0.0, 1, 1, False, 0.0)[0] == 0
    assert observing.score(-30.0, None, 1, 1, False, 0.0)[0] == 0
    # Unknown seeing and transparency count as middling (0.5 each).
    assert observing.score(-30.0, 0.0, None, None, False, 0.0)[0] == 80
    for name in ("D", "C", "S", "T", "M"):
        assert name in observing.SCORE_FORMULA


def test_report_joins_sources():
    astro = observing.parse_7timer(load("7timer_astro_boulder.json"))
    clouds = observing.parse_open_meteo(load("openmeteo_clouds_boulder.json"))
    rep = observing.build_report(*BOULDER, NOW, astro, clouds)
    steps = rep["steps"]
    assert len(steps) == 25 and steps[0]["time"] == "2026-11-24T06:00Z"
    assert steps[-1]["time"] == "2026-11-27T06:00Z"
    s = steps[0]
    assert s["cloud"]["source"] == "Open-Meteo"
    assert s["cloud"]["total"] == clouds["2026-11-24T06:00Z"]["total"]
    assert s["seeing_index"] == 4  # 7Timer timepoint 6
    assert s["moon_illum"] > 0.98  # full Moon on 2026-11-24
    assert rep["dark_windows"][0][0] == "2026-11-24T06:00Z"  # already dark at the first step
    assert rep["nights"] and rep["best"]["score"] == max(x["score"] for x in steps)
    assert rep["score_formula"] == observing.SCORE_FORMULA
    assert "Estimate" in rep["method"]["seeing"] and "Estimate" in rep["method"]["transparency"]
    # Without Open-Meteo the 7Timer total stands in.
    rep2 = observing.build_report(*BOULDER, NOW, astro, None)
    assert rep2["steps"][0]["cloud"]["source"] == "7Timer!"
    assert rep2["steps"][0]["cloud"]["total"] == pytest.approx(37.5)  # index 4: 31 to 44


# ---------------------------------------------------------------- light pollution


def test_bortle_thresholds():
    b = observing.bortle_from_sqm
    assert b(22.0) == "1" and b(21.75) == "1"
    assert b(21.7) == "2" and b(21.6) == "2"
    assert b(21.59) == "3" and b(21.3) == "3"
    assert b(21.0) == "4" and b(20.5) == "4.5"
    assert b(20.0) == "5" and b(19.0) == "6" and b(18.2) == "7"
    assert b(17.99) == "8 to 9" and b(15.0) == "8 to 9"
    # Artificial brightness to SQM, with Falchi et al.'s natural 174 ucd/m2 = 22.0.
    assert observing.sqm_from_artificial(0.0) == pytest.approx(22.0)
    assert observing.sqm_from_artificial(174.0) == pytest.approx(22.0 - 2.5 * math.log10(2))
    assert observing.bortle_from_sqm(observing.sqm_from_artificial(174.0)) == "4"
    assert observing.bortle_from_sqm(observing.sqm_from_artificial(15000.0)) == "8 to 9"
    # Falchi et al. Table 1 bands, upper bound exclusive.
    assert observing.falchi_level(1.0)["colour"] == "black"
    assert observing.falchi_level(174.0)["colour"] == "green"
    assert observing.falchi_level(174.0 * 41.0)["colour"] == "white"
    assert observing.falchi_level(174.0 * 0.05)["colour"] == "dark blue"
    legend = observing.bortle_legend()
    assert [r["bortle"] for r in legend] == ["1", "2", "3", "4", "4.5", "5", "6", "7", "8 to 9"]
    assert legend[0]["sqm_max"] is None and legend[-1]["sqm_min"] is None


def test_code_round_trip():
    ucd = np.array([0.0, -5.0, np.nan, 0.5, 174.0, 15000.0])
    codes = observing.ucd_to_code(ucd)
    assert codes[0] == 0 and codes[1] == 0 and codes[2] == 0
    for v, c in zip(ucd[3:], codes[3:], strict=True):
        assert abs(math.log10(observing.code_to_ucd(int(c)) / v)) <= 0.0125 + 1e-9
    lut = observing.class_lut()
    assert lut[0] == 1  # no light at all is a pristine sky
    assert lut[255] == len(observing.BORTLE)


def test_render_tile_and_png(tmp_path: Path):
    atlas = make_atlas(tmp_path / "a", {cell(40.0, -105.0): 200})
    idx = observing.render_tile(atlas.codes, atlas.west, atlas.north, atlas.step, 0, 0, 0)
    assert idx.shape == (256, 256)
    # Rows north of 85 N are no data; the rest of the western half is class 1.
    assert idx[0, 0] == 0 and idx[200, 10] == 1
    png = observing.png_indexed(idx)
    assert png[:8] == b"\x89PNG\r\n\x1a\n"
    w, h, depth, colour = struct.unpack(">IIBB", png[16:26])
    assert (w, h, depth, colour) == (256, 256, 8, 3)
    # The deepest tile over the bright cell shows a bright class there.
    z, x, y = 3, 3, 2
    west, south, east, north = observing.tile_bounds(z, x, y)
    assert west <= -105.0 < east and south <= 40.0 < north
    idx = observing.render_tile(atlas.codes, atlas.west, atlas.north, atlas.step, z, x, y)
    assert idx.max() == observing.class_lut()[200]
    # A tile the build skipped is uniform class 1 inside the atlas, empty outside it.
    inside = observing.tile_png(atlas, 3, 3, 3)
    assert inside == observing.uniform_tile(1)
    assert observing.tile_png(atlas, 3, 0, 0) == observing.uniform_tile(0)
    raw = zlib.decompress(inside[inside.index(b"IDAT") + 4:-16])
    assert set(raw[1:257]) == {1}


def test_sky_at(tmp_path: Path):
    assert "not built" in observing.sky_at(10.0, 10.0)["error"]
    atlas = make_atlas(tmp_path / "a", {cell(40.0, -105.0): 200})
    s = observing.sky_at(39.8, -104.8, atlas)
    assert s["bortle"] == "8 to 9" and s["sqm"] < 18.0
    assert s["falchi"]["colour"] in ("magenta", "pink", "white")
    assert "Falchi" in s["attribution"] and "CC BY-NC 4.0" in s["attribution"]
    dark = observing.sky_at(0.0, 0.0, atlas)
    assert dark["sqm"] == 22.0 and dark["bortle"] == "1"
    assert observing.sky_at(-70.0, 0.0, atlas)["error"] == observing.OUTSIDE_ATLAS


def test_finder_picks_darkest_reachable(tmp_path: Path):
    lat, lon = 40.0, -105.0
    bright = {}
    r, c = cell(lat, lon)
    for dr in range(-1, 2):
        for dc in range(-1, 2):
            bright[(r + dr, c + dc)] = 180  # a lit region about 50 km round the start
    bright[cell(40.2, -105.2)] = 220  # the city itself, brightest
    atlas = make_atlas(tmp_path / "a", bright)
    cands = observing.finder_candidates(atlas, 40.2, -105.2, 100.0)
    assert 1 <= len(cands) <= 24
    assert all(c["km"] <= 100.0 for c in cands)
    # One candidate reachable, one too far by road, the rest with no route.
    dark_a, dark_b = cands[0], cands[1]
    table = {"code": "Ok",
             "durations": [[0, 3600.0, 1800.0] + [None] * (len(cands) - 2)],
             "distances": [[0, 60000.0, 150000.0] + [None] * (len(cands) - 2)],
             "destinations": [{"location": [-105.2, 40.2]},
                              {"location": [dark_a["lon"], dark_a["lat"]], "distance": 120.0},
                              {"location": [dark_b["lon"], dark_b["lat"]], "distance": 50.0}]
             + [{"location": [c["lon"], c["lat"]]} for c in cands[2:]]}
    reach = observing.pick_darkest(atlas, cands, table, 100.0)
    assert len(reach) == 1  # the 150 km drive is over the limit
    assert reach[0]["drive_s"] == 3600 and reach[0]["drive_m"] == 60000
    assert reach[0]["snap_m"] == 120
    assert observing.pick_darkest(atlas, cands, {"code": "NoTable"}) == []
    url = observing.osrm_table_url([(40.2, -105.2), (40.5, -105.5)])
    assert url.endswith("/routed-car/table/v1/driving/-105.20000,40.20000;-105.50000,40.50000"
                        "?sources=0&annotations=duration,distance")


# ---------------------------------------------------------------- routes


def test_observing_route_uses_both_sources_and_caches(monkeypatch: pytest.MonkeyPatch):
    seen = serve(fixtures_handler)
    monkeypatch.setattr(observing, "datetime", _FrozenDatetime)
    c = client()
    r = c.get("/api/observing", params={"lat": 40.0, "lon": -105.27})
    assert r.status_code == 200
    body = r.json()
    assert body["errors"] == {"seeing": None, "clouds": None}
    assert len(body["steps"]) == 25
    assert body["steps"][0]["seeing_index"] == 4
    assert body["steps"][0]["cloud"]["source"] == "Open-Meteo"
    assert "not built" in body["sky"]["error"]
    assert len(seen) == 2
    assert "lat=40.0" in seen[0] and "lon=-105.3" in seen[0]
    assert "cloud_cover_low" in seen[1]
    # A nearby place in the same 0.1 degree cell is served from the cache.
    c.get("/api/observing", params={"lat": 40.01, "lon": -105.26})
    assert len(seen) == 2


def test_observing_failures_are_sentences(monkeypatch: pytest.MonkeyPatch):
    serve(lambda request: httpx.Response(429))
    monkeypatch.setattr(observing, "datetime", _FrozenDatetime)
    body = client().get("/api/observing", params={"lat": 10.0, "lon": 20.0}).json()
    assert body["errors"]["seeing"] == observing.UNAVAILABLE_7TIMER
    assert body["errors"]["clouds"] == observing.RATE_LIMITED_OPEN_METEO
    # The astronomy still answers.
    assert len(body["steps"]) == 25 and body["steps"][0]["cloud"]["source"] == "none"
    assert all(s["score"] == 0 for s in body["steps"])


def test_daily_caps(monkeypatch: pytest.MonkeyPatch):
    seen = serve(fixtures_handler)
    monkeypatch.setattr(observing, "DAILY_7TIMER", 1)
    monkeypatch.setattr(observing, "DAILY_OPEN_METEO", 1)
    monkeypatch.setattr(observing, "datetime", _FrozenDatetime)
    c = client()
    c.get("/api/observing", params={"lat": 40.0, "lon": -105.27})
    body = c.get("/api/observing", params={"lat": 45.0, "lon": 5.0}).json()
    assert body["errors"] == {"seeing": observing.BUDGET_7TIMER,
                              "clouds": observing.BUDGET_OPEN_METEO}
    assert len(seen) == 2


def test_light_routes_unbuilt_and_built(monkeypatch: pytest.MonkeyPatch, tmp_path: Path):
    c = client()
    st = c.get("/api/observing/light/status").json()
    assert st["built"] is False and "build_lightpollution.py" in st["message"]
    assert len(st["legend"]) == 9 and "Black Marble" in st["fallback"]["attribution"]
    r = c.get("/api/observing/light/0/0/0.png")
    assert r.status_code == 404 and "not built" in r.json()["detail"]
    folder = tmp_path / "built"
    make_atlas(folder, {cell(40.0, -105.0): 200})
    monkeypatch.setenv("SDA_LIGHT_DIR", str(folder))
    st = c.get("/api/observing/light/status").json()
    assert st["built"] is True and st["max_level"] == 3
    r = c.get("/api/observing/light/3/3/3.png")
    assert r.status_code == 200 and r.headers["content-type"] == "image/png"
    assert c.get("/api/observing/light/3/99/0.png").status_code == 404
    sky = c.get("/api/observing/sky", params={"lat": 39.8, "lon": -104.8}).json()
    assert sky["bortle"] == "8 to 9"


def test_darksky_route(monkeypatch: pytest.MonkeyPatch, tmp_path: Path):
    folder = tmp_path / "built"
    bright = {}
    r0, c0 = cell(40.0, -105.0)
    for dr in range(-1, 2):
        for dc in range(-1, 2):
            bright[(r0 + dr, c0 + dc)] = 200
    make_atlas(folder, bright)
    monkeypatch.setenv("SDA_LIGHT_DIR", str(folder))
    calls: list[str] = []

    async def fake_fetch(url: str, host: str) -> tuple[int, object]:
        calls.append(url)
        pts = url.split("/driving/")[1].split("?")[0].split(";")
        locs = [[float(p.split(",")[0]), float(p.split(",")[1])] for p in pts]
        n = len(locs)
        return 200, {"code": "Ok", "durations": [[0.0] + [600.0 * i for i in range(1, n)]],
                     "distances": [[0.0] + [9000.0 * i for i in range(1, n)]],
                     "destinations": [{"location": loc, "distance": 10.0} for loc in locs]}

    async def fake_route(mode, points, depart=None):
        raise directions.DirectionsError(503, directions.DOWN)

    monkeypatch.setattr(directions, "fetch_json", fake_fetch)
    monkeypatch.setattr(directions, "route", fake_route)
    body = client().get("/api/observing/darksky", params={"lat": 40.2, "lon": -105.2}).json()
    assert body["origin"]["bortle"] == "8 to 9"
    assert body["pick"]["bortle"] == "1" and body["pick"]["drive_s"] > 0
    assert body["pick"]["drive_m"] <= 100000
    assert body["route"] == []  # the route line failed; the pick stands
    assert len(calls) == 1 and "/table/v1/driving/" in calls[0]
    # A router that does not answer still names the darkest spot in a straight line.
    observing._finder_cache.clear()

    async def down(url: str, host: str) -> tuple[int, object]:
        return 0, None

    monkeypatch.setattr(directions, "fetch_json", down)
    body = client().get("/api/observing/darksky", params={"lat": 40.2, "lon": -105.2}).json()
    assert body["pick"]["drive_s"] is None and "straight line" in body["error"]


def test_darksky_without_atlas():
    body = client().get("/api/observing/darksky", params={"lat": 40.2, "lon": -105.2}).json()
    assert body["error"] == observing.ATLAS_MISSING


class _FrozenDatetime(datetime):
    @classmethod
    def now(cls, tz=None):  # type: ignore[override]
        return NOW if tz is None else NOW.astimezone(tz)
