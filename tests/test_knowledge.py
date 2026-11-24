"""Tests for Wikipedia, Commons photos and I'm Feeling Lucky (sda.knowledge).

The fixtures are real answers captured once around Kano old city (12.0 N,
8.5167 E) on 2026-11-23: a geosearch of 29 articles, a Commons geosearch
trimmed to 12 files, one random batch of 20 articles and the summary of
"Kano (city)". Every call to Wikipedia goes through a fake fetch_json here.
"""

from __future__ import annotations

import json
import random
from pathlib import Path
from typing import Any

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

from sda import hostthrottle, knowledge
from sda.knowledge import (
    LUCKY_FALLBACK,
    parse_commons,
    parse_geosearch,
    parse_random,
    parse_summary,
    pick_lucky,
)
from sda.routes.knowledge import router

DATA = Path(__file__).resolve().parent / "data"
ROOT = Path(__file__).resolve().parent.parent
PAGE = ROOT / "src" / "sda" / "templates" / "worldview.html"


def load(name: str) -> Any:
    return json.loads((DATA / name).read_text(encoding="utf-8"))


class FakeWiki:
    """Stands in for knowledge.fetch_json: answers by URL and keeps every call."""

    def __init__(self) -> None:
        self.answers: dict[str, tuple[Any, int]] = {}
        self.calls: list[tuple[str, dict[str, Any] | None, str]] = []

    def answer(self, prefix: str, data: Any, status: int = 200) -> None:
        self.answers[prefix] = (data, status)

    async def __call__(self, url: str, params: dict[str, Any] | None = None,
                       host: str = knowledge.WIKI_HOST) -> tuple[Any, int]:
        self.calls.append((url, params, host))
        key = url
        if params and "list" in params:
            key += "#" + params["list"]
        elif params and "generator" in params:
            key += "#" + params["generator"]
        for prefix, got in self.answers.items():
            if key.startswith(prefix):
                return got
        return None, 0


@pytest.fixture
def fake_wiki(monkeypatch: pytest.MonkeyPatch) -> FakeWiki:
    fake = FakeWiki()
    monkeypatch.setattr(knowledge, "fetch_json", fake)
    knowledge.clear_cache()
    hostthrottle.reset()
    return fake


@pytest.fixture
def fake_wiki_down(fake_wiki: FakeWiki) -> FakeWiki:
    return fake_wiki  # no answers: every call fails as if offline


@pytest.fixture
def client(fake_wiki: FakeWiki) -> TestClient:
    app = FastAPI()
    app.include_router(router)
    return TestClient(app)


# ---------------------------------------------------------------- parsers


def test_parse_geosearch():
    rows = parse_geosearch(load("wiki_geosearch_kano.json"))
    assert rows and {"title", "lat", "lon", "dist_m", "pageid"} <= rows[0].keys()
    assert len(rows) == 29
    assert rows[0]["dist_m"] <= rows[-1]["dist_m"]
    assert "Kano (city)" in {r["title"] for r in rows}
    kinds = {r["title"]: r["kind"] for r in rows}
    assert kinds["Kano (city)"] == "city"
    assert kinds["1956 Kano Airport BOAC Argonaut crash"] == "event"


def test_parse_geosearch_skips_bad_rows():
    data = {"query": {"geosearch": [
        {"title": "No place", "lat": None, "lon": 1},
        {"title": "", "lat": 1, "lon": 1},
        "junk",
        {"title": "Ok", "lat": 1.5, "lon": 2.5, "dist": 12, "pageid": 7},
    ]}}
    assert parse_geosearch(data) == [
        {"title": "Ok", "lat": 1.5, "lon": 2.5, "dist_m": 12.0, "pageid": 7, "kind": None}]
    assert parse_geosearch(None) == [] and parse_geosearch({"error": {}}) == []


def test_parse_commons():
    rows = parse_commons(load("wiki_commons_kano.json"), 12.0, 8.5167)
    assert rows and {"title", "lat", "lon", "dist_m", "pageid", "thumb_url",
                     "page_url"} <= rows[0].keys()
    for r in rows:
        assert r["thumb_url"].startswith("https://")
        assert r["page_url"].startswith("https://commons.wikimedia.org/wiki/File:")
        assert "<" not in r["author"] and "<" not in r["description"]
        assert r["dist_m"] <= 10_100
    assert any(r["license"] for r in rows)
    assert [r["dist_m"] for r in rows] == sorted(r["dist_m"] for r in rows)


def test_parse_commons_skips_other_globes_and_missing_thumbs():
    data = {"query": {"pages": [
        {"title": "File:Moon.jpg", "coordinates": [{"lat": 1, "lon": 1, "globe": "moon"}],
         "imageinfo": [{"thumburl": "https://x/t.jpg", "descriptionurl": "https://x/p"}]},
        {"title": "File:NoThumb.jpg", "coordinates": [{"lat": 1, "lon": 1}],
         "imageinfo": [{"descriptionurl": "https://x/p"}]},
        {"title": "File:Good.jpg", "coordinates": [{"lat": 1, "lon": 1, "globe": "earth"}],
         "imageinfo": [{"thumburl": "https://x/t.jpg", "descriptionurl": "https://x/p",
                        "extmetadata": {"Artist": {"value": "<a href='u'>Ann &amp; Bo</a>"}}}]},
    ]}}
    rows = parse_commons(data)
    assert [r["file"] for r in rows] == ["File:Good.jpg"]
    assert rows[0]["title"] == "Good" and rows[0]["author"] == "Ann & Bo"
    assert rows[0]["dist_m"] is None


def test_parse_random_keeps_only_earth_coordinates():
    rows = parse_random(load("wiki_random.json"))
    assert len(rows) == 20
    placed = [r for r in rows if "lat" in r]
    assert 0 < len(placed) < 20
    moon = {"query": {"pages": [{"title": "Crater", "coordinates": [
        {"lat": 1, "lon": 2, "globe": "moon"}]}]}}
    assert parse_random(moon) == [{"title": "Crater", "pageid": None}]


def test_parse_summary():
    card = parse_summary(load("wiki_summary.json"))
    assert card is not None
    assert card["title"] == "Kano (city)"
    assert card["extract"].startswith("Kano is a city in northern Nigeria")
    assert card["thumb_url"].startswith("https://")
    assert card["page_url"] == "https://en.wikipedia.org/wiki/Kano_(city)"
    assert card["lat"] == 12 and card["attribution"] == knowledge.ATTRIBUTION_WIKI
    assert parse_summary({"type": "x"}) is None


def test_pick_lucky_skips_uncoordinated():
    assert pick_lucky([{"title": "A"}, {"title": "B", "lat": 1.0, "lon": 2.0}],
                      random.Random(1))["title"] == "B"
    assert pick_lucky([{"title": "A"}], random.Random(1)) is None
    assert pick_lucky([], random.Random(1)) is None


def test_lucky_fallback_copies_the_presets():
    page = PAGE.read_text(encoding="utf-8")
    presets = page[page.index("var PRESETS = {"):page.index("};", page.index("var PRESETS = {"))]
    for p in LUCKY_FALLBACK:
        assert f"name: '{p['name']}'" in presets
    assert len(LUCKY_FALLBACK) == presets.count("name: '") - 1  # all but the global view


def test_page_url_keeps_brackets_and_commas():
    assert knowledge.page_url("Washington, D.C.") == "https://en.wikipedia.org/wiki/Washington,_D.C."
    assert knowledge.page_url("Kano (city)") == "https://en.wikipedia.org/wiki/Kano_(city)"


# ---------------------------------------------------------------- routes


def test_nearby_route(client: TestClient, fake_wiki: FakeWiki):
    fake_wiki.answer(knowledge.WIKI_API + "#geosearch", load("wiki_geosearch_kano.json"))
    body = client.get("/api/wiki/nearby", params={"lat": 12.0, "lon": 8.5167,
                                                   "radius_m": 10000}).json()
    assert body["count"] == 29 and "error" not in body
    assert body["attribution"] == knowledge.ATTRIBUTION_WIKI
    url, params, host = fake_wiki.calls[0]
    assert host == "en.wikipedia.org" and params is not None
    assert params["gsradius"] == 10000 and params["gscoord"] == "12.0|8.517"
    assert params["gsprop"] == "type"
    client.get("/api/wiki/nearby", params={"lat": 12.0001, "lon": 8.5168, "radius_m": 10000})
    assert len(fake_wiki.calls) == 1  # the same 0.001-degree cell comes from the cache


def test_radius_capped(client):
    assert client.get("/api/wiki/nearby", params={"lat": 0, "lon": 0, "radius_m": 20000}
                      ).status_code == 422
    assert client.get("/api/wiki/photos", params={"lat": 0, "lon": 0, "radius_m": 10001}
                      ).status_code == 422
    assert client.get("/api/wiki/nearby", params={"lat": 91, "lon": 0}).status_code == 422


def test_nearby_down_is_a_sentence(client: TestClient, fake_wiki_down: FakeWiki):
    body = client.get("/api/wiki/nearby", params={"lat": 1, "lon": 1}).json()
    assert body["articles"] == [] and body["error"] == knowledge.DOWN
    client.get("/api/wiki/nearby", params={"lat": 1, "lon": 1})
    assert len(fake_wiki_down.calls) == 2  # a failure is never cached


def test_rate_limited_says_so(client: TestClient, fake_wiki: FakeWiki):
    fake_wiki.answer(knowledge.WIKI_API + "#geosearch", None, 429)
    fake_wiki.answer(knowledge.COMMONS_API, None, 429)
    near = client.get("/api/wiki/nearby", params={"lat": 1, "lon": 1}).json()
    pics = client.get("/api/wiki/photos", params={"lat": 1, "lon": 1}).json()
    assert "slow down" in near["error"] and "429" in near["error"]
    assert "Commons" in pics["error"] and pics["photos"] == []


def test_photos_route(client: TestClient, fake_wiki: FakeWiki):
    fake_wiki.answer(knowledge.COMMONS_API, load("wiki_commons_kano.json"))
    body = client.get("/api/wiki/photos", params={"lat": 12.0, "lon": 8.5167,
                                                   "radius_m": 3000}).json()
    assert body["count"] == len(body["photos"]) > 0
    assert body["attribution"] == knowledge.ATTRIBUTION_COMMONS
    _, params, host = fake_wiki.calls[0]
    assert host == "commons.wikimedia.org" and params is not None
    assert params["ggsnamespace"] == 6 and params["ggsradius"] == 3000


def test_summary_route(client: TestClient, fake_wiki: FakeWiki):
    fake_wiki.answer(knowledge.WIKI_SUMMARY, load("wiki_summary.json"))
    body = client.get("/api/wiki/summary", params={"title": "Kano (city)"}).json()
    assert body["extract"].startswith("Kano is") and "error" not in body
    assert fake_wiki.calls[0][0] == knowledge.WIKI_SUMMARY + "Kano_%28city%29"


def test_summary_missing_page(client: TestClient, fake_wiki: FakeWiki):
    fake_wiki.answer(knowledge.WIKI_SUMMARY, None, 404)
    body = client.get("/api/wiki/summary", params={"title": "Nowhere at all"}).json()
    assert body["error"] == "Wikipedia has no article named Nowhere at all."
    assert client.get("/api/wiki/summary", params={"title": ""}).status_code == 422


def test_lucky_falls_back(client, fake_wiki_down):
    body = client.get("/api/lucky").json()
    assert body["title"] in {p["name"] for p in LUCKY_FALLBACK}
    assert body["source"] == "fallback" and body["note"] == knowledge.LUCKY_NOTE
    assert body["page_url"].startswith("https://en.wikipedia.org/wiki/")
    assert len(fake_wiki_down.calls) == knowledge.LUCKY_TRIES


def test_lucky_from_wikipedia(client: TestClient, fake_wiki: FakeWiki):
    fake_wiki.answer(knowledge.WIKI_API + "#random", load("wiki_random.json"))
    fake_wiki.answer(knowledge.WIKI_SUMMARY, load("wiki_summary.json"))
    body = client.get("/api/lucky").json()
    placed = {r["title"] for r in parse_random(load("wiki_random.json")) if "lat" in r}
    assert body["source"] == "wikipedia" and body["title"] in placed
    assert isinstance(body["lat"], float) and isinstance(body["lon"], float)
    assert body["extract"]  # the summary rides along for the card


def test_lucky_stops_on_429(client: TestClient, fake_wiki: FakeWiki):
    fake_wiki.answer(knowledge.WIKI_API + "#random", None, 429)
    assert client.get("/api/lucky").json()["source"] == "fallback"
    assert len(fake_wiki.calls) == 1  # no hammering a server that asked us to slow down


def test_lucky_retries_a_batch_with_no_places(fake_wiki: FakeWiki):
    import asyncio

    empty = {"query": {"pages": [{"title": "Somebody", "pageid": 1}]}}
    fake_wiki.answer(knowledge.WIKI_API + "#random", empty)
    out = asyncio.run(knowledge.lucky(random.Random(3)))
    assert out["source"] == "fallback" and len(fake_wiki.calls) == knowledge.LUCKY_TRIES


def test_router_registered():
    api = (ROOT / "src" / "sda" / "api.py").read_text(encoding="utf-8")
    block = api[api.index("# --- feature routers registered by the integrator ---"):]
    assert "from sda.routes.knowledge import router as knowledge_router" in api
    assert "app.include_router(knowledge_router)" in block
