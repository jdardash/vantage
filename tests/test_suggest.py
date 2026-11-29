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
