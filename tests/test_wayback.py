"""Tests for Esri World Imagery Wayback releases and local changes (sda.wayback).

Fixtures were captured live on 2026-11-23: ``wayback_config.json`` is the
newest five releases of waybackconfig.json, and ``wayback_tilemap_kano.json``
holds every tilemap answer of one walk over the z16 tile at Kano, with the
releases that walk touches.
"""

from __future__ import annotations

import json
from datetime import date
from pathlib import Path
from typing import Any

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

from sda import wayback
from sda.routes.wayback import router
from sda.wayback import (
    CONFIG_URL,
    MAX_REQUESTS,
    Release,
    local_changes,
    parse_releases,
    tile_xy,
    walk_tilemaps,
)

DATA = Path(__file__).parent / "data"
KANO = json.loads((DATA / "wayback_tilemap_kano.json").read_text(encoding="utf-8"))
FIXTURE_CHANGE_NUMS: list[int] = KANO["change_nums"]


def _release_of(url: str) -> str:
    return url.split("/tilemap/")[1].split("/")[0]


class FakeTilemaps:
    """fetch(url) answering the Kano config and tilemaps from the fixture."""

    def __init__(self, fail_after: int | None = None) -> None:
        self.calls = 0
        self.urls: list[str] = []
        self.fail_after = fail_after

    def __call__(self, url: str) -> Any:
        if url == CONFIG_URL:
            return KANO["config"]
        self.calls += 1
        self.urls.append(url)
        if self.fail_after is not None and self.calls > self.fail_after:
            return None
        return KANO["answers"].get(_release_of(url))


class FakeEndless:
    """A tile that changed in every one of 100 releases, each with its own size."""

    def __init__(self) -> None:
        self.calls = 0
        self.config = {
            str(1000 + i): {"itemTitle": f"World Imagery (Wayback {2025 - i // 12}-"
                            f"{12 - i % 12:02d}-01)"}
            for i in range(100)
        }

    def __call__(self, url: str) -> Any:
        if url == CONFIG_URL:
            return self.config
        self.calls += 1
        rel = int(_release_of(url))
        return {"data": [1], "select": [rel], "size": [rel]}


fake_tilemaps = FakeTilemaps()


def test_releases_newest_first():
    rels = parse_releases(json.loads((DATA / "wayback_config.json").read_text(encoding="utf-8")))
    assert len(rels) == 5
    assert [r.date for r in rels] == sorted((r.date for r in rels), reverse=True)
    assert rels[0] == Release(
        num=3692, date=date(2026, 11, 18), title=rels[0].title, metadata_url=rels[0].metadata_url
    )
    assert rels[0].metadata_url.startswith("https://metadata.maptiles.arcgis.com/")
    assert rels[0].tile_url().endswith("/MapServer/tile/3692/{z}/{y}/{x}")


def test_parse_skips_unusable_items():
    rels = parse_releases({
        "12": {"itemTitle": "World Imagery (Wayback 2020-01-08)"},
        "x": {"itemTitle": "World Imagery (Wayback 2020-01-09)"},
        "13": {"itemTitle": "no date"},
        "14": "not an item",
        "15": {"itemTitle": "World Imagery (Wayback 2020-02-31)"},
    })
    assert [r.num for r in rels] == [12]
    assert parse_releases([]) == []  # type: ignore[arg-type]


def test_tile_xy_matches_fixture_tile():
    z, row, col = KANO["tile"]
    assert tile_xy(KANO["lat"], KANO["lon"], z) == (row, col)
    assert tile_xy(89.9, 179.9999, 2) == (0, 3)
    assert tile_xy(-89.9, -180.0, 2) == (3, 0)


def test_local_changes_walks_select_pointers():
    fake = FakeTilemaps()
    got = local_changes(12.0095, 8.5872, fetch=fake)
    assert [r.num for r in got] == FIXTURE_CHANGE_NUMS
    assert fake.calls == len(KANO["answers"])
    assert [r.date for r in got] == sorted((r.date for r in got), reverse=True)
    assert got[-1].date == date(2014, 2, 20)


def test_local_changes_stops_at_forty_requests():
    fake_endless = FakeEndless()
    got = local_changes(0, 0, fetch=fake_endless)
    assert fake_endless.calls == 40 == MAX_REQUESTS
    assert len(got) == 40


def _drive(releases: list[Release], answers: list[Any]) -> wayback.Walk:
    walker = walk_tilemaps(releases, 16, 1, 2)
    try:
        next(walker)
        for a in answers:
            walker.send(a)
    except StopIteration as stop:
        return stop.value
    raise AssertionError("walk did not finish")


RELS = [Release(n, date(2020, 1, 1 + 10 - n), f"r{n}") for n in range(10, 0, -1)]


def test_equal_size_repeats_keep_the_oldest():
    walk = _drive(RELS, [
        {"data": [1], "select": [9], "size": [500]},
        {"data": [1], "select": [7], "size": [500]},   # the same picture, published earlier
        {"data": [1], "select": [5], "size": [400]},
        {"data": [0]},
    ])
    assert [r.num for r in walk.changes] == [7, 5]
    assert walk.complete and not walk.failed and walk.requests == 4


def test_missing_select_means_the_requested_release():
    walk = _drive(RELS, [{"data": [1], "size": [10]}, {"data": [0]}])
    assert [r.num for r in walk.changes] == [10]


def test_walk_never_steps_back_to_newer_releases():
    # A select pointing newer than the requested release still moves the walk on.
    walk = _drive(RELS, [{"data": [1], "select": [10], "size": [1]},
                         {"data": [1], "select": [10], "size": [2]},
                         {"data": [0]}])
    assert walk.requests == 3


def test_failed_answer_marks_the_walk_failed():
    walk = _drive(RELS, [{"data": [1], "select": [8], "size": [1]}, None])
    assert walk.failed and not walk.complete and [r.num for r in walk.changes] == [8]


# ---------------------------------------------------------------- routes


class FakeAsync:
    def __init__(self, sync: Any) -> None:
        self.sync = sync

    async def __call__(self, url: str, host: str, gap_s: float = 0.0) -> Any:
        return self.sync(url)


@pytest.fixture
def client() -> TestClient:
    wayback.clear_cache()
    app = FastAPI()
    app.include_router(router)
    return TestClient(app)


def test_releases_route(client, monkeypatch):
    monkeypatch.setattr(wayback, "get_json", FakeAsync(FakeTilemaps()))
    r = client.get("/api/wayback/releases")
    assert r.status_code == 200
    body = r.json()
    assert body["count"] == len(KANO["config"]) and "error" not in body
    assert body["releases"][0]["date"] == "2026-11-18"
    assert "Esri" in body["attribution"]


def test_changes_route_and_week_cache(client, monkeypatch):
    fake = FakeTilemaps()
    monkeypatch.setattr(wayback, "get_json", FakeAsync(fake))
    params = {"lat": KANO["lat"], "lon": KANO["lon"]}
    body = client.get("/api/wayback/changes", params=params).json()
    assert [c["num"] for c in body["changes"]] == FIXTURE_CHANGE_NUMS
    assert body["complete"] is True and "error" not in body
    assert body["tile"] == {"z": 16, "row": KANO["tile"][1], "col": KANO["tile"][2]}
    calls = fake.calls
    again = client.get("/api/wayback/changes", params={"lat": 12.0096, "lon": 8.5873}).json()
    assert fake.calls == calls  # same tile, answered from the cache
    assert again["changes"] == body["changes"]


def test_esri_down_is_a_sentence(client, monkeypatch):
    monkeypatch.setattr(wayback, "get_json", FakeAsync(lambda url: None))
    r = client.get("/api/wayback/changes", params={"lat": 1, "lon": 2})
    assert r.status_code == 200
    assert r.json()["error"] == wayback.UNAVAILABLE and r.json()["changes"] == []
    rel = client.get("/api/wayback/releases").json()
    assert rel["error"] == wayback.UNAVAILABLE and rel["releases"] == []


def test_partial_walk_is_said_and_not_cached(client, monkeypatch):
    fake = FakeTilemaps(fail_after=3)
    monkeypatch.setattr(wayback, "get_json", FakeAsync(fake))
    params = {"lat": KANO["lat"], "lon": KANO["lon"]}
    body = client.get("/api/wayback/changes", params=params).json()
    assert body["error"] == wayback.PARTIAL and body["count"] >= 1
    fake.fail_after = None
    full = client.get("/api/wayback/changes", params=params).json()
    assert "error" not in full and [c["num"] for c in full["changes"]] == FIXTURE_CHANGE_NUMS


def test_capped_walk_warns(client, monkeypatch):
    monkeypatch.setattr(wayback, "get_json", FakeAsync(FakeEndless()))
    body = client.get("/api/wayback/changes", params={"lat": 0, "lon": 0}).json()
    assert body["requests"] == MAX_REQUESTS and body["warning"] == wayback.CAPPED


def test_bad_point_is_refused(client):
    assert client.get("/api/wayback/changes", params={"lat": 91, "lon": 0}).status_code == 422
    assert client.get("/api/wayback/changes",
                      params={"lat": 0, "lon": 0, "zoom": 25}).status_code == 422


# ---------------------------------------------------------------- imagery dates (P7)
#
# esri_imagery_citations.json: World_Imagery MapServer layer 4 (Citations) asked at
# the Kano cell centre (12.005, 8.585) on 2026-11-23; two polygons, the 0.34 m Vantor
# metro mosaic for zooms 12 to 19 and undated 15 m TerraColor for zooms 0 to 11.
# wayback_metadata_2017.json: the 2017-05-31 release's metadata sublayer 5 (zoom 18)
# at the same point: a 2013 Pleiades scene.

CITATIONS = json.loads((DATA / "esri_imagery_citations.json").read_text(encoding="utf-8"))
META_2017 = json.loads((DATA / "wayback_metadata_2017.json").read_text(encoding="utf-8"))
META_URL_2017 = (
    "https://metadata.maptiles.arcgis.com/arcgis/rest/services/"
    "World_Imagery_Metadata_2017_r10/MapServer"
)
CONFIG_2017 = {
    "10": {"itemTitle": "World Imagery (Wayback 2017-05-31)", "metadataLayerUrl": META_URL_2017},
    "20": {"itemTitle": "World Imagery (Wayback 2026-11-18)", "metadataLayerUrl": "ftp://x"},
}


class FakeMetadata:
    """fetch(url) answering the config, the Citations query and the 2017 release query."""

    def __init__(self) -> None:
        self.urls: list[str] = []
        self.down = False

    def __call__(self, url: str) -> Any:
        self.urls.append(url)
        if self.down:
            return None
        if url == CONFIG_URL:
            return CONFIG_2017
        if url.startswith(wayback.CITATIONS_URL):
            return CITATIONS
        if url.startswith(META_URL_2017 + "/5/query"):
            return META_2017
        return {"error": {"code": 400, "message": "Invalid layer"}}


def test_imagery_date_fixture():
    fake = FakeMetadata()
    rec = wayback.imagery_date(12.0095, 8.5872, zoom=18, fetch=fake)
    assert rec is not None
    assert rec.as_dict() == {"date": "2026-01-12", "resolution_m": 0.34, "source": "Vantor",
                             "name": "Vivid Mosaic Metro", "accuracy_m": 8.47}
    assert "geometry=8.58500%2C12.00500" in fake.urls[0]  # asked at the cell centre
    low = wayback.imagery_date(12.0095, 8.5872, zoom=8, fetch=fake)
    assert low is not None and low.date is None and low.resolution_m == 15.0
    assert low.source == "Earthstar Geographics"


def test_imagery_date_without_zoom_is_the_sharpest():
    rec = wayback.imagery_date(12.0095, 8.5872, fetch=FakeMetadata())
    assert rec is not None and rec.date == date(2026, 1, 12)


def test_imagery_date_of_a_wayback_release():
    rel = parse_releases(CONFIG_2017)
    assert [r.metadata_url for r in rel] == ["", META_URL_2017]
    fake = FakeMetadata()
    rec = wayback.imagery_date(12.0095, 8.5872, zoom=18, fetch=fake, release=rel[1])
    assert rec is not None
    assert (rec.date, rec.resolution_m, rec.source) == (date(2013, 2, 4), 0.5, "CNES/Airbus DS")
    assert rec.name == "Pleiades"  # NICE_NAME is empty, SRC_DESC names the product


@pytest.mark.parametrize(("zoom", "layer"), [(23, 0), (18, 5), (10, 13), (4, 13), (30, 0)])
def test_metadata_layer_per_zoom(zoom, layer):
    assert wayback.metadata_layer(zoom) == layer


def test_capture_date_falls_back_to_ms_and_refuses_nonsense():
    parse = wayback.parse_imagery_metadata
    got = parse({"features": [
        {"attributes": {"SRC_DATE": None, "SRC_DATE2": 1359936000000, "SRC_RES": "0.5"}},
        {"attributes": {"SRC_DATE": 20131399, "SRC_RES": -1, "NICE_DESC": "Null"}},
        {"attributes": "not a mapping"},
    ]})
    assert [g.date for g in got] == [date(2013, 2, 4), None]
    assert got[0].resolution_m == 0.5 and got[1].resolution_m is None and got[1].source == ""


def test_date_cell():
    assert wayback.date_cell(12.0095, 8.5872) == (1200, 858, 12.005, 8.585)
    assert wayback.date_cell(-0.001, -179.999)[2:] == (-0.005, -179.995)


def test_imagery_date_route_and_week_cache(client, monkeypatch):
    fake = FakeMetadata()
    monkeypatch.setattr(wayback, "get_json", FakeAsync(fake))
    body = client.get("/api/imagery/date", params={"lat": 12.0095, "lon": 8.5872,
                                                   "zoom": 17}).json()
    assert (body["date"], body["resolution_m"], body["source"]) == ("2026-01-12", 0.34, "Vantor")
    assert body["cell"] == {"lat": 12.005, "lon": 8.585, "deg": 0.01} and "error" not in body
    assert "Esri" in body["attribution"]
    n = len(fake.urls)
    again = client.get("/api/imagery/date", params={"lat": 12.001, "lon": 8.589,
                                                    "zoom": 9}).json()
    assert len(fake.urls) == n  # same cell, any zoom: answered from the cache
    assert again["date"] is None and again["resolution_m"] == 15.0


def test_imagery_date_route_for_a_release(client, monkeypatch):
    monkeypatch.setattr(wayback, "get_json", FakeAsync(FakeMetadata()))
    body = client.get("/api/imagery/date", params={"lat": 12.0095, "lon": 8.5872,
                                                   "zoom": 18, "release": 10}).json()
    assert body["release"] == 10 and body["release_date"] == "2017-05-31"
    assert body["date"] == "2013-02-04" and body["source"] == "CNES/Airbus DS"
    missing = client.get("/api/imagery/date", params={"lat": 1, "lon": 1, "release": 20}).json()
    assert missing["error"] == "Wayback release 20 has no metadata layer."


def test_imagery_date_down_is_a_sentence_and_not_cached(client, monkeypatch):
    fake = FakeMetadata()
    fake.down = True
    monkeypatch.setattr(wayback, "get_json", FakeAsync(fake))
    r = client.get("/api/imagery/date", params={"lat": 12.0095, "lon": 8.5872})
    assert r.status_code == 200 and r.json()["error"] == wayback.DATE_DOWN
    assert r.json()["date"] is None
    fake.down = False
    assert client.get("/api/imagery/date",
                      params={"lat": 12.0095, "lon": 8.5872}).json()["date"] == "2026-01-12"


def test_imagery_date_arcgis_error_is_a_sentence():
    fake = FakeMetadata()
    rel = Release(num=5, date=date(2020, 1, 1), title="x", metadata_url="https://example.org/M")
    with pytest.raises(LookupError, match="did not answer"):
        wayback.imagery_date(1.0, 1.0, zoom=18, fetch=fake, release=rel)


def test_imagery_date_bad_point_is_refused(client):
    assert client.get("/api/imagery/date", params={"lat": 91, "lon": 0}).status_code == 422
    assert client.get("/api/imagery/date",
                      params={"lat": 0, "lon": 0, "zoom": 24}).status_code == 422
