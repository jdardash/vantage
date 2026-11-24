"""Explore nearby places (sda.places, GET /api/places).

The Kano fixture is three real food places captured once from Overpass for a
0.02 degree box at 12.00 to 12.02 N, 8.52 to 8.54 E
(tests/data/overpass_food_kano.json). Overpass itself is replaced by a fake that
records the queries it was sent, and the clock by a fixed time.
"""

from __future__ import annotations

import json
from datetime import UTC, datetime, timedelta, timezone
from pathlib import Path

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

from sda import places
from sda.places import (
    CATEGORIES,
    CATEGORY_NAMES,
    Place,
    open_now,
    overpass_query,
    parse_places,
    week_intervals,
)
from sda.routes.places import router

DATA = Path(__file__).resolve().parent / "data"
MON_10 = datetime(2026, 11, 16, 10, 0, tzinfo=UTC)  # a Monday


def load(name: str) -> dict:
    return json.loads((DATA / name).read_text(encoding="utf-8"))


class FakeOverpass:
    """Stands in for sda.places.fetch_overpass and keeps every query."""

    def __init__(self, answer: dict | None, error: str = "") -> None:
        self.answer = answer
        self.error = error
        self.queries: list[str] = []

    async def __call__(self, query: str) -> tuple[dict | None, str]:
        self.queries.append(query)
        if self.answer is None:
            return None, self.error or places.UNAVAILABLE
        return self.answer, ""


@pytest.fixture
def fake_overpass(monkeypatch: pytest.MonkeyPatch) -> FakeOverpass:
    fake = FakeOverpass(load("overpass_food_kano.json"))
    monkeypatch.setattr(places, "fetch_overpass", fake)
    # 09:30 UTC on a Sunday: 10:30 on Sunday in Kano (UTC+1).
    monkeypatch.setattr(places, "_now", lambda: datetime(2026, 11, 22, 9, 30, tzinfo=UTC))
    places.clear_cache()
    return fake


@pytest.fixture
def client(fake_overpass: FakeOverpass) -> TestClient:
    app = FastAPI()
    app.include_router(router)
    return TestClient(app)


# ---------------------------------------------------------------- queries


def test_query_names_every_tag():
    q = overpass_query("health", 12.0, 8.5, 12.02, 8.52)
    for v in ("hospital", "clinic", "pharmacy", "doctors"):
        assert f'"amenity"="{v}"' in q


def test_every_category_has_a_name_and_tags():
    assert set(CATEGORIES) == set(CATEGORY_NAMES)
    assert {"food", "fuel", "health", "lodging", "groceries", "money", "transit", "sights",
            "parks"} <= CATEGORIES.keys()
    for tags in CATEGORIES.values():
        assert tags and all(isinstance(k, str) and isinstance(v, str) for k, v in tags)
    q = overpass_query("transit", 12.0, 8.5, 12.02, 8.52)
    assert '"highway"="bus_stop"' in q and '"railway"="tram_stop"' in q
    assert "(12.0000,8.5000,12.0200,8.5200)" in q and "out center" in q


# ---------------------------------------------------------------- parsing


def test_parse_places_fixture():
    found = parse_places(load("overpass_food_kano.json"), "food")
    assert found and all(p.category == "food" and p.name for p in found)
    assert [p.id for p in found] == ["node/2882629539", "node/5779265353", "node/5781914253"]
    bigg = found[0]
    assert bigg.name == "Mr. Bigg's" and bigg.kind == "fast_food"
    assert bigg.hours == "Mo-Sa 08:00-22:00; Su 09:00-22:00"
    assert 8.52 < bigg.lon < 8.54 and 12.0 < bigg.lat < 12.02
    assert found[1].cuisine == "barbecue, african, lebanese"


def test_parse_places_ways_relations_and_tags():
    data = {"elements": [
        {"type": "way", "id": 7, "center": {"lat": 12.01, "lon": 8.53},
         "tags": {"amenity": "pharmacy", "contact:phone": "+234 1", "wheelchair": "yes",
                  "addr:housenumber": "4", "addr:street": "Bello Road", "addr:city": "Kano",
                  "wikidata": "Q42", "contact:website": "https://example.org"}},
        {"type": "relation", "id": 8, "center": {"lat": 12.02, "lon": 8.54},
         "tags": {"amenity": "hospital", "name": "Murtala Hospital", "wikidata": "nonsense"}},
        {"type": "way", "id": 9, "tags": {"amenity": "clinic", "name": "No centre"}},
        {"type": "node", "id": 10, "lat": 12.0, "lon": 8.5, "tags": {"amenity": "bench"}},
        {"type": "node", "id": 11, "lat": 95.0, "lon": 8.5, "tags": {"amenity": "clinic"}},
        {"type": "way", "id": 7, "center": {"lat": 12.01, "lon": 8.53},
         "tags": {"amenity": "pharmacy"}},
    ]}
    found = parse_places(data, "health")
    assert [p.id for p in found] == ["way/7", "relation/8"]
    pharmacy, hospital = found
    assert pharmacy == Place(
        id="way/7", name="Pharmacy", category="health", kind="pharmacy", lon=8.53, lat=12.01,
        hours="", phone="+234 1", website="https://example.org", cuisine="", wheelchair="yes",
        address="4 Bello Road, Kano", wikidata="Q42")
    assert hospital.name == "Murtala Hospital" and hospital.wikidata == ""


# ---------------------------------------------------------------- hours


def test_open_now_rules():
    mon_10 = datetime(2026, 11, 16, 10, 0, tzinfo=UTC)
    assert open_now("24/7", mon_10) is True
    assert open_now("Mo-Fr 08:00-18:00; Sa 09:00-13:00", mon_10) is True
    assert open_now("Mo-Fr 08:00-09:00", mon_10) is False


def test_unparsed_hours_never_claim_open():
    assert open_now("sunrise-sunset", datetime(2026, 11, 16, 10, tzinfo=UTC)) is None
    for text in ("", "Jan-Mar Mo-Fr 08:00-18:00", "Mo-Fr 08:00+", "week 1-53 Mo 10:00-12:00",
                 "Mo-Fr 25:00-26:00", "by appointment"):
        assert open_now(text, MON_10) is None, text


def test_open_now_common_forms():
    sat_10 = MON_10 + timedelta(days=5)
    sun_10 = MON_10 + timedelta(days=6)
    assert open_now("Mo-Fr 08:00-18:00; Sa 09:00-13:00", sat_10) is True
    assert open_now("Mo-Fr 08:00-18:00; Sa 09:00-13:00", sun_10) is False
    # Split days, a later rule overriding an earlier one, "off", holidays ignored.
    assert open_now("Mo-Fr 08:00-12:00,14:00-18:00", MON_10) is True
    assert open_now("Mo-Fr 08:00-12:00,14:00-18:00", MON_10.replace(hour=13)) is False
    assert open_now("Mo-Su 08:00-20:00; Mo off", MON_10) is False
    assert open_now("Mo-Fr 08:00-18:00; PH off", MON_10) is True
    # The comma and spacing forms mappers write.
    assert open_now("Mo-Fr 07:00-20:00, Sa-Su 08:00-20:00", sun_10) is True
    assert open_now("Sa, Su 09:00 - 19:00", sun_10) is True
    # A span past midnight runs into the next morning.
    bar = "Fr-Sa 18:00-02:00"
    assert open_now(bar, sat_10.replace(hour=1)) is True
    assert open_now(bar, sun_10.replace(hour=1)) is True
    assert open_now(bar, MON_10.replace(hour=1)) is False
    assert week_intervals("24/7") == [[(0, 1440)]] * 7


def test_open_now_reads_the_local_clock():
    # 21:30 UTC on Monday is 22:30 in Kano: the fast food place has closed.
    utc = datetime(2026, 11, 16, 21, 30, tzinfo=UTC)
    hours = "Mo-Sa 08:00-22:00; Su 09:00-22:00"
    assert open_now(hours, utc) is True
    assert open_now(hours, utc.astimezone(timezone(timedelta(hours=1)))) is False


# ---------------------------------------------------------------- route

KANO_BOX = {"category": "food", "south": 12.0, "west": 8.52, "north": 12.02, "east": 8.54}


def test_bbox_too_large(client):
    assert client.get("/api/places", params={"category": "food", "south": 0, "west": 0,
                                             "north": 1, "east": 1}).status_code == 400
    r = client.get("/api/places", params={**KANO_BOX, "east": 8.65})
    assert r.status_code == 400 and r.json()["detail"] == "Zoom in to explore"


def test_unknown_category_and_empty_box(client, fake_overpass):
    r = client.get("/api/places", params={**KANO_BOX, "category": "casinos"})
    assert r.status_code == 400 and "food" in r.json()["detail"]
    r = client.get("/api/places", params={**KANO_BOX, "north": 11.99})
    assert r.status_code == 400
    assert fake_overpass.queries == []


def test_bbox_across_antimeridian(client, fake_overpass):
    fiji = {"category": "food", "south": -17.80, "west": 179.97, "north": -17.75,
            "east": -179.98}
    assert client.get("/api/places", params=fiji).status_code == 200
    assert len(fake_overpass.queries) == 2
    assert "(-17.8000,179.9700,-17.7500,180.0000)" in fake_overpass.queries[0]
    assert "(-17.8000,-180.0000,-17.7500,-179.9800)" in fake_overpass.queries[1]


def test_places_answer_with_open_now(client, fake_overpass):
    r = client.get("/api/places", params={**KANO_BOX, "utc_offset_min": 60})
    assert r.status_code == 200
    body = r.json()
    assert body["count"] == 3 == len(body["places"])
    assert body["name"] == "Restaurants and cafes" and body["hours_zone"] == "UTC+01:00"
    assert "OpenStreetMap contributors" in body["attribution"]
    assert "error" not in body and "note" not in body
    by_id = {p["id"]: p for p in body["places"]}
    # Sunday 10:30 in Kano: open from 09:00. The others have no hours: no claim either way.
    assert by_id["node/2882629539"]["open_now"] is True
    assert by_id["node/5779265353"]["open_now"] is None
    (query,) = fake_overpass.queries
    assert '"amenity"="restaurant"' in query and "(12.0000,8.5200,12.0200,8.5400)" in query


def test_no_time_zone_means_no_open_claim(client):
    body = client.get("/api/places", params=KANO_BOX).json()
    assert all(p["open_now"] is None for p in body["places"])
    assert body["hours_zone"] is None and body["note"] == places.NO_ZONE_NOTE


def test_answers_are_cached_per_category_and_rounded_box(client, fake_overpass):
    client.get("/api/places", params=KANO_BOX)
    client.get("/api/places", params={**KANO_BOX, "south": 12.003, "east": 8.537})
    assert len(fake_overpass.queries) == 1
    client.get("/api/places", params={**KANO_BOX, "category": "health"})
    assert len(fake_overpass.queries) == 2


def test_overpass_failure_is_a_sentence(client, fake_overpass):
    fake_overpass.answer = None
    fake_overpass.error = places.RATE_LIMITED
    r = client.get("/api/places", params=KANO_BOX)
    assert r.status_code == 200
    body = r.json()
    assert body["places"] == [] and body["count"] == 0
    assert body["error"] == places.RATE_LIMITED and "429" in body["error"]
    # A failure is not cached: the next request asks again.
    fake_overpass.answer = load("overpass_food_kano.json")
    assert client.get("/api/places", params=KANO_BOX).json()["count"] == 3
    assert len(fake_overpass.queries) == 2


def test_route_is_registered_on_the_app():
    from sda.api import app

    r = TestClient(app).get("/api/places", params={"category": "food", "south": 0, "west": 0,
                                                   "north": 1, "east": 1})
    assert r.status_code == 400 and r.json()["detail"] == "Zoom in to explore"
