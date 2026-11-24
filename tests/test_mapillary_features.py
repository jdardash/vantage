"""Street infrastructure from imagery (sda.mapillary_features, task G10b).

tests/data/mapillary_map_features_hamburg.json is a ``GET /map_features`` answer
in the shape the Mapillary API v4 documentation gives (``{"data": [...]}``,
``first_seen_at`` as "2021-12-23T03:24:54+0000"), written by hand around the
real OSM points of tests/data/overpass_street_hamburg.json because no
MAPILLARY_TOKEN was on this machine when it was made. It holds detections a
few metres from OSM hydrants, lamps and signals, others far from any, values
outside the street vocabulary (bench, utility pole, no entry), a repeat and two
malformed rows. Overpass and Mapillary are fakes or an httpx.MockTransport.
"""

from __future__ import annotations

import asyncio
import json
from dataclasses import asdict
from pathlib import Path

import httpx
import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

from sda import hostthrottle, mapillary_features, places, streetlevel
from sda.mapillary_features import (
    TOKEN_NOTE,
    add_detections,
    category_kinds,
    merge,
    object_values,
    parse_map_features,
    seen_at,
)
from sda.routes.places import router

DATA = Path(__file__).resolve().parent / "data"
TOKEN = "MLY|test-token-0000"
HAMBURG_BOX = {"south": 53.549, "west": 9.99, "north": 53.553, "east": 9.996}


def load(name: str) -> dict:
    return json.loads((DATA / name).read_text(encoding="utf-8"))


FEATURES = load("mapillary_map_features_hamburg.json")
OSM = load("overpass_street_hamburg.json")


def osm_rows(category: str) -> list[dict]:
    return [asdict(p) | {"open_now": None} for p in places.parse_places(OSM, category)]


@pytest.fixture(autouse=True)
def _quiet(monkeypatch: pytest.MonkeyPatch) -> None:
    async def no_wait(host: str, gap_s: float = 1.0) -> None:
        return None

    monkeypatch.setattr(hostthrottle, "wait_turn", no_wait)
    monkeypatch.delenv("MAPILLARY_TOKEN", raising=False)
    mapillary_features.clear_cache()
    places.clear_cache()

    async def overpass(query: str) -> tuple[dict, str]:
        return OSM, ""

    monkeypatch.setattr(places, "fetch_overpass", overpass)


class FakeMapillary:
    """Stands in for mapillary_features.fetch_map_features and keeps every call."""

    def __init__(self, answer: dict | None = None, error: str = "") -> None:
        self.answer = answer if answer is not None else FEATURES
        self.error = error
        self.calls: list[tuple[tuple[float, float, float, float], list[str], str]] = []

    async def __call__(self, box, values, key):
        self.calls.append((box, values, key))
        if self.error:
            raise streetlevel.SourceDown(self.error)
        return self.answer


@pytest.fixture
def client() -> TestClient:
    app = FastAPI()
    app.include_router(router)
    return TestClient(app)


# ---------------------------------------------------------------- parsing


def test_parse_map_features_fixture():
    hydrants = parse_map_features(FEATURES, "hydrants")
    assert [r["id"] for r in hydrants] == [
        "mapillary/2948122735469911", "mapillary/1180424469390572",
        "mapillary/511870373499117", "mapillary/853220146276630"]  # repeat and no-point skipped
    first = hydrants[0]
    assert first["kind"] == "fire_hydrant" and first["category"] == "hydrants"
    assert first["source"] == "mapillary" and first["name"] == "Fire hydrant"
    assert first["first_seen"] == "2019-05-02T10:11:12Z"
    assert first["last_seen"] == "2023-08-14T07:42:05Z"
    assert first["detected_as"] == "object--fire-hydrant" and first["tags"] == {}
    assert (first["lon"], first["lat"]) == (9.9928792, 53.5527013)
    assert first["page_url"].startswith("https://www.mapillary.com/app/?lat=53.5527013")
    # Every field an OSM street row has, so the browser reads one shape.
    assert set(osm_rows("hydrants")[0]) <= set(first)

    signs = parse_map_features(FEATURES, "signs")
    assert [(r["kind"], r["name"]) for r in signs] == [
        ("stop_sign", "Stop sign"), ("speed_sign", "Speed limit 50"),
        ("give_way_sign", "Give way sign")]  # no entry is not drawn
    assert signs[0]["faces_deg"] == 182.0
    covers = parse_map_features(FEATURES, "covers")
    assert [r["kind"] for r in covers] == ["manhole", "storm_drain"]
    assert [r["kind"] for r in parse_map_features(FEATURES, "drains")] == ["storm_drain"]
    assert len(parse_map_features(FEATURES, "lamps")) == 2
    (signal,) = parse_map_features(FEATURES, "signals")
    assert signal["kind"] == "traffic_signals" and signal["faces_deg"] == 271.5
    assert parse_map_features(FEATURES, "chargers") == []
    assert parse_map_features({"data": "nonsense"}, "hydrants") == []
    assert parse_map_features({}, "hydrants") == []


def test_seen_times_read_iso_and_epoch_ms():
    assert seen_at("2021-12-23T03:24:54+0000") == "2021-12-23T03:24:54Z"
    assert seen_at("2021-12-23T04:24:54+01:00") == "2021-12-23T03:24:54Z"
    assert seen_at("2021-12-23T03:24:54") == "2021-12-23T03:24:54Z"
    assert seen_at(1640229894000) == "2021-12-23T03:24:54Z"  # vector tile form
    assert seen_at("1640229894000") == "2021-12-23T03:24:54Z"
    assert seen_at("yesterday") is None and seen_at(None) is None and seen_at(True) is None


# ---------------------------------------------------------------- one vocabulary


def test_shared_vocabulary_covers_every_mapped_value():
    mapped = {row["object_value"]: places.mapillary_kind(row["object_value"])
              for row in FEATURES["data"]}
    drawn = {v: k for v, k in mapped.items() if k}
    assert set(drawn) == {
        "object--fire-hydrant", "object--street-light", "object--traffic-light--general-upright",
        "regulatory--stop--g1", "regulatory--maximum-speed-limit-50--g1", "regulatory--yield--g1",
        "object--manhole", "object--catch-basin"}
    # Nothing maps outside STREET_KINDS, and every mapped kind is drawn by some category.
    street_drawn = set().union(*(category_kinds(c) for c in places.STREET_CATEGORIES))
    for _, kind in places.MAPILLARY_KINDS:
        assert kind in places.STREET_KINDS and kind in street_drawn
    # The brief's six: hydrants, street lights, manholes, traffic lights, stop and speed signs.
    for value in ("object--fire-hydrant", "object--street-light", "object--manhole",
                  "object--traffic-light--pedestrians", "regulatory--stop--g10",
                  "regulatory--maximum-speed-limit-30--g3"):
        assert places.mapillary_kind(value) in places.STREET_KINDS, value


def test_object_values_filter_per_category():
    assert object_values("hydrants") == ["object--fire-hydrant"]
    assert object_values("signs") == ["regulatory--stop--*", "regulatory--yield--*",
                                      "regulatory--maximum-speed-limit-*"]
    assert object_values("signals") == ["object--traffic-light--*"]
    assert object_values("covers") == ["object--catch-basin", "object--manhole"]
    for category in ("chargers", "toilets", "defibrillators", "food"):
        assert object_values(category) == []


# ---------------------------------------------------------------- dedupe


def test_point_seen_by_both_sources_is_shown_once():
    rows, merged = merge(osm_rows("hydrants"), parse_map_features(FEATURES, "hydrants"))
    assert merged == 2
    assert [r["id"] for r in rows] == [
        "node/2331058341", "node/2331058345", "node/2331061791",
        "mapillary/511870373499117", "mapillary/853220146276630"]  # 40 m and 15 m away
    kept = rows[0]
    assert kept["source"] == "osm" and kept["tags"]["ref"] == "4572"
    also = kept["also_seen"]
    assert also["source"] == "mapillary" and also["detections"] == 2
    assert also["first_seen"] == "2017-06-20T15:01:44Z"  # the earlier of the two detections
    assert also["last_seen"] == "2023-08-14T07:42:05Z"  # the later
    assert 0 < also["distance_m"] <= 10.0
    assert rows[1]["also_seen"] is None and rows[3]["also_seen"] is None
    assert all("first_seen" in r and "last_seen" in r for r in rows)


def test_dedupe_needs_the_same_kind_and_the_radius():
    lamp = osm_rows("lamps")[0]
    det = dict(parse_map_features(FEATURES, "hydrants")[0], lat=lamp["lat"], lon=lamp["lon"])
    rows, merged = merge([lamp], [det])
    assert merged == 0 and len(rows) == 2  # a hydrant on a lamp's spot is two things
    near = dict(det, kind="street_lamp", lat=lamp["lat"] + 8.5 / 111_195.0)
    far = dict(det, id="mapillary/x", kind="street_lamp", lat=lamp["lat"] + 11.0 / 111_195.0)
    rows, merged = merge([lamp], [near, far])
    assert merged == 1 and [r["id"] for r in rows] == [lamp["id"], "mapillary/x"]
    # East and west reach the same 10 m at high latitude, where a degree of longitude is short.
    arctic = dict(lamp, lat=78.2, lon=15.6)
    east = dict(near, lat=78.2, lon=15.6 + 9.0 / (111_195.0 * 0.2045))
    assert merge([arctic], [east])[1] == 1


# ---------------------------------------------------------------- the route


def test_no_token_is_osm_and_one_sentence(client, monkeypatch):
    fake = FakeMapillary()
    monkeypatch.setattr(mapillary_features, "fetch_map_features", fake)
    body = client.get("/api/places", params={**HAMBURG_BOX, "category": "hydrants"}).json()
    assert body["count"] == 3 and {r["source"] for r in body["places"]} == {"osm"}
    assert body["mapillary_note"] == TOKEN_NOTE
    assert TOKEN_NOTE.count(".") == 2 and "MAPILLARY_TOKEN" in TOKEN_NOTE  # one sentence
    assert body["mapillary"]["used"] is False and fake.calls == []
    assert "Mapillary" not in body["attribution"]
    # Categories Mapillary does not detect say nothing about it.
    body = client.get("/api/places", params={**HAMBURG_BOX, "category": "toilets"}).json()
    assert "mapillary_note" not in body and "mapillary" not in body


def test_token_merges_detections(client, monkeypatch):
    monkeypatch.setenv("MAPILLARY_TOKEN", TOKEN)
    fake = FakeMapillary()
    monkeypatch.setattr(mapillary_features, "fetch_map_features", fake)
    r = client.get("/api/places", params={**HAMBURG_BOX, "category": "hydrants"})
    assert r.status_code == 200 and TOKEN not in r.text
    body = r.json()
    assert body["count"] == 5 and "mapillary_note" not in body
    assert body["mapillary"] == {"used": True, "detections": 4, "merged": 2, "shown": 2,
                                 "truncated": False}
    assert body["attribution"].endswith("Detections: Mapillary contributors (CC BY-SA 4.0)")
    ((box, values, key),) = fake.calls
    assert values == ["object--fire-hydrant"] and key == TOKEN
    assert box == (53.54, 9.99, 53.56, 10.0)  # the rounded box, the cache key
    # Cached per category and box.
    client.get("/api/places", params={**HAMBURG_BOX, "category": "hydrants"})
    assert len(fake.calls) == 1


def test_mapillary_failure_degrades_to_osm(client, monkeypatch):
    monkeypatch.setenv("MAPILLARY_TOKEN", TOKEN)
    fake = FakeMapillary(error=mapillary_features.BUSY)
    monkeypatch.setattr(mapillary_features, "fetch_map_features", fake)
    r = client.get("/api/places", params={**HAMBURG_BOX, "category": "lamps"})
    assert r.status_code == 200
    body = r.json()
    assert body["count"] == 3 and body["mapillary_note"] == mapillary_features.BUSY
    assert body["mapillary"]["used"] is False
    # A failure is not cached: the next move asks again.
    client.get("/api/places", params={**HAMBURG_BOX, "category": "lamps"})
    assert len(fake.calls) == 2


@pytest.mark.parametrize(("status", "sentence"), [
    (500, mapillary_features.DOWN), (429, mapillary_features.BUSY),
    (401, mapillary_features.REFUSED), (None, mapillary_features.DOWN),
])
def test_real_fetcher_header_token_and_sentences(client, monkeypatch, status, sentence):
    monkeypatch.setenv("MAPILLARY_TOKEN", TOKEN)
    seen: list[httpx.Request] = []

    def handler(request: httpx.Request) -> httpx.Response:
        seen.append(request)
        if status is None:
            raise httpx.ConnectError("offline", request=request)
        return httpx.Response(status, json={"error": {"message": "no"}})

    monkeypatch.setattr(streetlevel, "_transport", httpx.MockTransport(handler))
    body = client.get("/api/places", params={**HAMBURG_BOX, "category": "signs"}).json()
    assert body["mapillary_note"] == sentence and body["count"] == 0
    (req,) = seen
    assert req.url.host == "graph.mapillary.com" and req.url.path == "/map_features"
    assert req.headers["Authorization"] == f"OAuth {TOKEN}" and TOKEN not in str(req.url)
    assert req.url.params["bbox"] == "9.99000,53.54000,10.00000,53.56000"
    assert req.url.params["object_values"] == (
        "regulatory--stop--*,regulatory--yield--*,regulatory--maximum-speed-limit-*")
    assert "first_seen_at" in req.url.params["fields"]


def test_real_fetcher_parses_an_answer(client, monkeypatch):
    monkeypatch.setenv("MAPILLARY_TOKEN", TOKEN)
    monkeypatch.setattr(streetlevel, "_transport",
                        httpx.MockTransport(lambda req: httpx.Response(200, json=FEATURES)))
    body = client.get("/api/places", params={**HAMBURG_BOX, "category": "signals"}).json()
    assert body["count"] == 3 and body["mapillary"]["merged"] == 1
    (osm,) = [r for r in body["places"] if r["id"] == "node/427756242"]
    assert osm["also_seen"]["first_seen"] == "2016-09-15T22:30:01Z"


def test_add_detections_leaves_explore_alone():
    answer = {"category": "food", "places": [], "count": 0}
    got = asyncio.run(add_detections(answer, "food", 53.5, 9.9, 53.51, 9.91))
    assert got is answer
