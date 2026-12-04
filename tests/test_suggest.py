"""Place suggestions: sda.photon and GET /api/suggest, offline."""

from __future__ import annotations

import asyncio

import httpx
import pytest
from fastapi.testclient import TestClient

from sda import hostthrottle, photon
from sda.api import app
from sda.routes import search
from sda.routes import worldview as wv

VALLEY = {
    "type": "Feature",
    "geometry": {"type": "Point", "coordinates": [-119.5936, 37.7387]},
    "properties": {
        "name": "Yosemite Valley", "county": "Mariposa County", "state": "California",
        "country": "United States", "osm_value": "valley",
        "extent": [-119.676, 37.7457, -119.547, 37.7171],
    },
}
HOUSE = {
    "geometry": {"coordinates": [13.4, 52.5]},
    "properties": {"street": "Hauptstrasse", "housenumber": "5", "city": "Berlin",
                   "state": "Berlin", "osm_value": "house"},
}


class FakeClient:
    """Stands in for httpx.AsyncClient; answers from ``FakeClient.answer``."""

    answer: object = {"features": [VALLEY, VALLEY, HOUSE]}
    status = 200
    calls: list[dict] = []

    def __init__(self, **kw) -> None:
        self.headers = kw.get("headers") or {}

    async def __aenter__(self):
        return self

    async def __aexit__(self, *exc) -> None:
        return None

    async def get(self, url, params=None):
        FakeClient.calls.append({"url": url, "params": params, "headers": self.headers})
        if isinstance(FakeClient.answer, Exception):
            raise FakeClient.answer
        return httpx.Response(FakeClient.status, json=FakeClient.answer)


@pytest.fixture
def upstream(monkeypatch):
    async def no_wait(host, gap):
        return None

    photon.reset()
    monkeypatch.setattr(photon.httpx, "AsyncClient", FakeClient)
    monkeypatch.setattr(hostthrottle, "wait_turn", no_wait)
    monkeypatch.setattr(FakeClient, "calls", [])
    monkeypatch.setattr(FakeClient, "status", 200)
    monkeypatch.setattr(FakeClient, "answer", {"features": [VALLEY, VALLEY, HOUSE]})
    yield FakeClient
    photon.reset()


def test_parse_reads_names_boxes_and_drops_repeats():
    rows = photon.parse({"features": [VALLEY, VALLEY, HOUSE, {"properties": {}}, 3]})
    assert [r["name"] for r in rows] == ["Yosemite Valley", "Hauptstrasse 5"]
    assert rows[0]["bbox"] == [-119.676, 37.7171, -119.547, 37.7457]
    assert rows[0]["detail"] == "Mariposa County, California, United States"
    assert rows[1]["detail"] == "Berlin" and rows[1]["bbox"] is None
    assert photon.parse({"features": [VALLEY, HOUSE]}, 1)[0]["type"] == "valley"
    assert photon.parse(None) == [] and photon.parse({"features": "x"}) == []


@pytest.mark.parametrize("bad", [None, [1, 2, 3], ["a", 1, 2, 3], [0, 1, 2, 5],
                                 [float("nan"), 1, 2, 0]])
def test_bbox_of_refuses_nonsense(bad):
    assert photon.bbox_of(bad) is None


def test_route_shapes_rows_like_the_search(upstream):
    body = TestClient(app).get("/api/suggest?q=yosemite valley").json()
    top = body["results"][0]
    assert body["status"] == "ok" and body["count"] == 2
    assert top["kind"] == "place" and top["tier"] == search.TIER_EXACT
    assert top["extra"] == {"type": "valley", "rank": 0,
                            "bbox": [-119.676, 37.7171, -119.547, 37.7457]}
    assert body["results"][1]["tier"] == search.TIER_OTHER
    assert "bbox" not in body["results"][1]["extra"]
    call = upstream.calls[0]
    assert call["params"]["q"] == "yosemite valley"
    assert call["headers"]["User-Agent"].startswith("vantage/")


def _feature(name, key, value, **props):
    return {"geometry": {"coordinates": [1.0, 2.0 + len(props)]},
            "properties": {"name": name, "osm_key": key, "osm_value": value, **props}}


def _suggested(upstream, q, features):
    upstream.answer = {"features": features}
    rows = TestClient(app).get("/api/suggest", params={"q": q}).json()["results"]
    return [(r["name"], r["tier"]) for r in rows]


def test_a_business_named_like_the_query_is_not_the_exact_answer(upstream):
    # A cleaning firm in Denmark is called ISS; so is a space station, in another catalog.
    assert _suggested(upstream, "ISS", [
        _feature("ISS", "craft", "cleaning", city="Gladsaxe"),
        _feature("Issiglio", "place", "village", country="Italy"),
    ]) == [("ISS", search.TIER_PREFIX), ("Issiglio", search.TIER_PREFIX)]
    assert search.place_tier("Everest", "everest", osm_key="place") == search.TIER_EXACT


def test_an_airport_is_found_by_its_code_and_leads(upstream):
    rows = [
        _feature("Lax", "place", "village", country="Switzerland"),
        _feature("Los Angeles International Airport", "aeroway", "aerodrome", state="California"),
        _feature("Lax", "place", "hamlet", state="Georgia", country="United States"),
    ]
    for typed in ("LAX", "lax"):
        photon.reset()
        assert _suggested(upstream, typed, rows) == [
            ("Los Angeles International Airport (LAX)", search.TIER_EXACT),
            ("Lax", search.TIER_PREFIX), ("Lax", search.TIER_PREFIX)]
    # Found by its name, it keeps its name and its place in the list.
    photon.reset()
    assert _suggested(upstream, "los", rows[1:2] + rows[:1]) == [
        ("Los Angeles International Airport", search.TIER_PREFIX), ("Lax", search.TIER_OTHER)]
    assert search.airport_code("Lax Airport", "lax", "aerodrome") == ""
    assert search.airport_code("Heathrow", "London", "aerodrome") == ""


def test_the_first_answer_under_another_name_leads(upstream):
    # Three hamlets are spelled München; the geocoder still puts the city first.
    assert _suggested(upstream, "münchen", [
        _feature("Munich", "place", "city", country="Germany"),
        _feature("München", "place", "hamlet", state="Brandenburg"),
        _feature("Garching", "place", "town", country="Germany"),
    ]) == [("Munich", search.TIER_EXACT), ("München", search.TIER_PREFIX),
           ("Garching", search.TIER_OTHER)]
    assert _suggested(upstream, "東京", [
        _feature("Tokyo", "place", "city", country="Japan"),
    ]) == [("Tokyo", search.TIER_EXACT)]
    # A shop is not what another language calls a city.
    assert _suggested(upstream, "zzyzx", [
        _feature("Corner Store", "shop", "convenience"),
    ]) == [("Corner Store", search.TIER_OTHER)]


def test_a_village_named_like_the_query_ranks_below_what_is_exact(upstream):
    # Everest is a village in Kansas and Hubble a hamlet in Kentucky. Exact by name, they
    # still give way to the mountain and the telescope; a city of that name does not.
    assert _suggested(upstream, "everest", [
        _feature("Everest", "place", "village", state="Kansas"),
        _feature("Everest Creek", "waterway", "stream"),
    ]) == [("Everest", search.TIER_PREFIX), ("Everest Creek", search.TIER_PREFIX)]
    assert _suggested(upstream, "rainier", [
        _feature("Rainier", "place", "town", state="Washington"),
    ]) == [("Rainier", search.TIER_PREFIX)]
    assert _suggested(upstream, "fuji", [
        _feature("Fuji", "place", "city", country="Japan"),
    ]) == [("Fuji", search.TIER_EXACT)]


def test_the_full_search_knows_codes_and_other_names_too(monkeypatch):
    async def nominatim(q):
        return {"results": [
            {"name": "Los Angeles International Airport, Los Angeles, California", "lat": 33.94,
             "lon": -118.41, "type": "aerodrome", "importance": 0.6},
            {"name": "Lax, Goms, Valais, Switzerland", "lat": 46.39, "lon": 8.12,
             "type": "village", "importance": 0.4},
        ]}

    monkeypatch.setattr(wv, "proxy_geocode", nominatim)
    monkeypatch.setattr(search, "PLACE_GAP_S", 0.0)
    search.clear_place_cache()
    rows, status = asyncio.run(search.search_places("LAX", 5))
    search.clear_place_cache()
    assert status == "ok"
    assert [(r["name"], r["tier"]) for r in rows] == [
        ("Los Angeles International Airport (LAX)", search.TIER_EXACT),
        ("Lax", search.TIER_PREFIX)]  # the village is exact by name and minor by importance


def test_answers_are_cached_and_failures_are_not(upstream):
    client = TestClient(app)
    client.get("/api/suggest?q=Yosemite")
    client.get("/api/suggest?q=yosemite ")
    assert len(upstream.calls) == 1
    upstream.status = 503
    assert client.get("/api/suggest?q=other").json()["status"] == "error"
    upstream.answer, upstream.status = httpx.ConnectError("down"), 200
    assert client.get("/api/suggest?q=other").json() == {
        "query": "other", "results": [], "count": 0, "status": "error"}
    assert len(upstream.calls) == 3
    assert client.get("/api/suggest?q=a").status_code == 422


def test_no_more_than_two_wait_for_their_turn(upstream, monkeypatch):
    async def run():
        gate = asyncio.Event()

        async def hold(host, gap):
            await gate.wait()

        monkeypatch.setattr(hostthrottle, "wait_turn", hold)
        held = [asyncio.create_task(photon.suggest(f"place {i}")) for i in range(2)]
        await asyncio.sleep(0)
        third = await photon.suggest("place 3")
        gate.set()
        return third, [(await t)[1] for t in held]

    third, done = asyncio.run(run())
    assert third == ([], "busy") and done == ["ok", "ok"]
    assert photon._waiting == 0


def test_the_full_search_falls_back_to_photon(upstream, monkeypatch):
    async def down(q):
        return {"results": [], "error": "Nominatim request failed"}

    monkeypatch.setattr(wv, "proxy_geocode", down)
    monkeypatch.setattr(search, "PLACE_GAP_S", 0.0)
    search.clear_place_cache()
    rows, status = asyncio.run(search.search_places("Yosemite Valley", 5))
    search.clear_place_cache()
    assert status == "ok" and rows[0]["name"] == "Yosemite Valley"
    assert rows[0]["extra"]["bbox"][0] == -119.676


def test_nominatim_boxes_and_types():
    assert wv._nominatim_bbox(["37.7", "37.8", "-119.7", "-119.5"]) == [-119.7, 37.7, -119.5, 37.8]
    assert wv._nominatim_bbox(["x", "1", "2", "3"]) is None and wv._nominatim_bbox(None) is None
    assert wv._nominatim_bbox(["nan", "1", "2", "3"]) is None
    assert wv._nominatim_type({"type": "administrative", "addresstype": "town"}) == "town"
    assert wv._nominatim_type({"type": "peak", "addresstype": "natural"}) == "peak"
    assert wv._nominatim_type({}) == "place"


def test_the_first_answer_of_the_typed_name_is_marked_for_the_page(upstream):
    def marked(q, *features):
        photon.reset()
        upstream.answer = {"features": list(features)}
        rows = TestClient(app).get("/api/suggest", params={"q": q}).json()["results"]
        return [bool(r["extra"].get("named")) for r in rows]

    changi = _feature("Changi", "place", "suburb", country="Singapore")
    assert marked("changi", changi, _feature("Changi", "place", "village")) == [True, False]
    assert marked("CHANGI ", changi) == [True]
    assert marked("chang", changi) == [False]
    assert marked("changi", _feature("Changi", "shop", "bakery"), changi) == [False, False]
    village = _feature("Changi Village", "place", "suburb")
    assert marked("changi", village, changi) == [False, False]
    assert marked("waterloo", _feature("Waterloo", "railway", "station")) == [True]
    # Photon's first "Vesuvius" is a hamlet in Virginia; the volcano in the page's own
    # catalog must not rank under that.
    hamlet = _feature("Vesuvius", "place", "hamlet", country="United States")
    park = _feature("Vesuvius National Park", "leisure", "nature_reserve")
    assert marked("vesuvius", hamlet, park) == [False, False]
    assert marked("everest", _feature("Everest", "place", "town")) == [False]
    assert marked("yosemite valley", _feature("Yosemite Valley", "natural", "valley")) == [False]


def test_a_misspelled_city_is_suggested_on_top_of_photons_rows(upstream):
    park = _feature("Pheonix Park", "leisure", "resort", country="South Korea")
    upstream.answer = {"features": [park]}
    body = TestClient(app).get("/api/suggest", params={"q": "pheonix"}).json()
    top = body["results"][0]
    assert (top["id"], top["name"], top["detail"]) == (
        "place-guess", "Phoenix", "Phoenix, Arizona, United States")
    assert top["extra"]["guess"] is True and "GeoNames" in top["extra"]["credit"]
    assert [r["name"] for r in body["results"][1:]] == ["Pheonix Park"]
    assert body["status"] == "ok" and body["count"] == 2
    # No more rows than were asked for.
    body = TestClient(app).get("/api/suggest", params={"q": "pheonix", "limit": 1}).json()
    assert [r["id"] for r in body["results"]] == ["place-guess"] and body["count"] == 1
    # Photon down: no guess, and the failure is reported as it is. Without Photon's rows
    # nothing says whether the text is an airport or a district spelled right.
    photon.reset()
    FakeClient.status = 500
    body = TestClient(app).get("/api/suggest", params={"q": "barcelna"}).json()
    assert body == {"query": "barcelna", "results": [], "count": 0, "status": "error"}


def test_no_city_is_suggested_for_an_airport_or_a_district_spelled_right(upstream, monkeypatch):
    monkeypatch.setattr(search.citynames, "closest", search.citynames.nearest)

    def names(q, *features):
        photon.reset()
        upstream.answer = {"features": list(features)}
        rows = TestClient(app).get("/api/suggest", params={"q": q}).json()["results"]
        return [r["name"] for r in rows]

    assert names("haneda") == ["Handa"]
    airport = _feature("Haneda Airport", "aeroway", "aerodrome", country="Japan")
    district = _feature("Haneda", "place", "suburb", country="Japan")
    assert names("haneda", airport, district) == ["Haneda Airport", "Haneda"]
    assert names("changi", _feature("Singapore Changi Airport", "aeroway", "aerodrome"),
                 _feature("Changi", "place", "suburb")) == ["Singapore Changi Airport", "Changi"]
    # Measured 2026-11-30: Photon rates nothing. It answers "ginza" with Tokyo's quarter
    # first, and "san fransisco" with a hamlet in Ecuador, then quarters of that name.
    assert names("ginza") == ["Giza"]
    assert names("ginza", _feature("Ginza", "place", "quarter", city="Tokyo")) == ["Ginza"]
    assert names("san fransisco", _feature("San Fransisco", "place", "hamlet"),
                 _feature("San Fransisco", "place", "quarter"),
                 _feature("San Fransisco del Vergel", "place", "village"))[0] == "San Francisco"


def test_no_guess_is_suggested_when_photon_has_the_city_or_the_name(upstream):
    def guesses(q, features):
        photon.reset()
        upstream.answer = {"features": features}
        rows = TestClient(app).get("/api/suggest", params={"q": q}).json()["results"]
        return [r["name"] for r in rows if r["extra"].get("guess")]

    tokyo = {"geometry": {"coordinates": [139.76, 35.68]},
             "properties": {"name": "Tokyo", "osm_key": "place", "osm_value": "city"}}
    assert guesses("tokio", [tokyo]) == []
    assert guesses("tokio", []) == ["Tokyo"]
    # Everest is a village in Kansas before it is Everett misspelled.
    assert guesses("everest", [_feature("Everest", "place", "village", state="Kansas")]) == []
    assert guesses("phoenix", []) == [] and guesses("pho", []) == []


def test_a_clinic_of_the_misspelled_name_does_not_hide_the_city(upstream):
    # What Photon answered for "philadelpia" on 2026-11-30: a clinic first, the city third.
    def at(name, key, value, lon, lat):
        return {"geometry": {"coordinates": [lon, lat]},
                "properties": {"name": name, "osm_key": key, "osm_value": value}}

    upstream.answer = {"features": [
        at("Philadelpia", "amenity", "clinic", 5.75, 52.7),
        at("Philadelpia Penthacosth Church", "amenity", "place_of_worship", -0.2, 5.6),
        at("Philadelphia", "place", "city", -75.16, 39.95),
    ]}
    rows = TestClient(app).get("/api/suggest", params={"q": "philadelpia"}).json()["results"]
    assert [(r["name"], bool(r["extra"].get("guess"))) for r in rows] == [
        ("Philadelphia", True), ("Philadelpia", False),
        ("Philadelpia Penthacosth Church", False)]
