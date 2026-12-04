"""Tests for the batch geocoder behind spreadsheet import (src/sda/geocode_batch.py).

Offline: Nominatim is a fake fetch answering from a live search captured
2026-11-23 (tests/data/nominatim_search_white_house.json) or an empty list. The
throttle test swaps hostthrottle's clock and sleep for a fake clock, so the 1 s
gaps are measured without waiting for them.
"""

from __future__ import annotations

import asyncio
import json
import types
from pathlib import Path

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

from sda import geocode_batch, hostthrottle
from sda.routes.importer import router

DATA = Path(__file__).resolve().parent / "data"
WHITE_HOUSE = json.loads((DATA / "nominatim_search_white_house.json").read_text(encoding="utf-8"))


@pytest.fixture(autouse=True)
def fresh():
    geocode_batch.clear_cache()
    hostthrottle.reset()
    yield
    geocode_batch.clear_cache()
    hostthrottle.reset()


class FakeNominatim:
    """Answers each address from a table; keeps every address asked."""

    def __init__(self, answers: dict[str, tuple[int, object]] | None = None) -> None:
        self.answers = answers or {}
        self.asked: list[str] = []

    async def __call__(self, address: str) -> tuple[int, object]:
        self.asked.append(address)
        return self.answers.get(address, (200, []))


class FakeClock:
    """A monotonic clock that only moves when something sleeps on it."""

    def __init__(self) -> None:
        self.t = 1000.0

    def monotonic(self) -> float:
        return self.t

    async def sleep(self, s: float) -> None:
        self.t += max(0.0, s)


def test_parse_search_reads_first_hit():
    hit = geocode_batch.parse_search(WHITE_HOUSE)
    assert hit is not None
    assert hit["lat"] == pytest.approx(38.8976387)
    assert hit["lon"] == pytest.approx(-77.0365525)
    assert hit["match"].startswith("White House")
    assert geocode_batch.parse_search([]) is None
    assert geocode_batch.parse_search([{"lat": "x", "lon": "1"}]) is None
    assert geocode_batch.parse_search({"error": "nope"}) is None


def test_hits_misses_and_order():
    fake = FakeNominatim({"1600 Pennsylvania Avenue NW": (200, WHITE_HOUSE)})
    out = asyncio.run(geocode_batch.geocode_many(
        ["1600 Pennsylvania Avenue NW", "Nowhere Street 99999", "  "], fetch=fake))
    assert [o["address"] for o in out] == [
        "1600 Pennsylvania Avenue NW", "Nowhere Street 99999", "  "]
    assert out[0]["lat"] == pytest.approx(38.8976387)
    assert out[1] == {"address": "Nowhere Street 99999", "error": geocode_batch.NOT_FOUND}
    assert out[2]["error"] == geocode_batch.EMPTY
    assert fake.asked == ["1600 Pennsylvania Avenue NW", "Nowhere Street 99999"]


def test_repeats_and_cache_ask_once():
    fake = FakeNominatim({"1600 Pennsylvania Avenue NW": (200, WHITE_HOUSE)})
    asyncio.run(geocode_batch.geocode_many(
        ["1600 Pennsylvania Avenue NW", "1600  pennsylvania avenue nw"], fetch=fake))
    assert len(fake.asked) == 1
    again = asyncio.run(geocode_batch.geocode_many(["1600 Pennsylvania Avenue NW"], fetch=fake))
    assert len(fake.asked) == 1
    assert again[0]["lon"] == pytest.approx(-77.0365525)


def test_cache_expires_after_30_days():
    fake = FakeNominatim({"a st": (200, WHITE_HOUSE)})
    now = [0.0]
    asyncio.run(geocode_batch.geocode_many(["a st"], fetch=fake, clock=lambda: now[0]))
    now[0] = 29 * 86400.0
    asyncio.run(geocode_batch.geocode_many(["a st"], fetch=fake, clock=lambda: now[0]))
    assert len(fake.asked) == 1
    now[0] = 31 * 86400.0
    asyncio.run(geocode_batch.geocode_many(["a st"], fetch=fake, clock=lambda: now[0]))
    assert len(fake.asked) == 2


def test_429_stops_the_batch_with_a_sentence():
    fake = FakeNominatim({"b": (429, None)})
    out = asyncio.run(geocode_batch.geocode_many(["a", "b", "c", "d"], fetch=fake))
    assert fake.asked == ["a", "b"]
    assert [o.get("error") for o in out[1:]] == [geocode_batch.BUSY] * 3
    # A busy answer is never cached: the next batch asks again.
    assert geocode_batch.normalize("b") not in geocode_batch._cache
    again = FakeNominatim()
    asyncio.run(geocode_batch.geocode_many(["b"], fetch=again))
    assert again.asked == ["b"]


def test_offline_gives_up_after_three():
    fake = FakeNominatim({k: (0, None) for k in "abcde"})
    out = asyncio.run(geocode_batch.geocode_many(list("abcde"), fetch=fake))
    assert fake.asked == ["a", "b", "c"]
    assert all(o["error"] == geocode_batch.UNAVAILABLE for o in out)


def test_batch_geocode_throttles(monkeypatch):
    """Through the real fetch path, Nominatim requests leave 1 s apart on a fake clock."""
    clock = FakeClock()
    monkeypatch.setattr(hostthrottle, "time", types.SimpleNamespace(monotonic=clock.monotonic))
    monkeypatch.setattr(hostthrottle, "asyncio", types.SimpleNamespace(
        sleep=clock.sleep, Lock=asyncio.Lock, get_running_loop=asyncio.get_running_loop))
    stamps: list[float] = []
    agents: list[str] = []

    class FakeResp:
        status_code = 200

        def json(self):
            return WHITE_HOUSE

    class FakeClient:
        def __init__(self, *a, **k):
            agents.append((k.get("headers") or {}).get("User-Agent", ""))

        async def __aenter__(self):
            return self

        async def __aexit__(self, *exc):
            return False

        async def get(self, url, params=None):
            assert url == geocode_batch.NOMINATIM_URL
            stamps.append(clock.monotonic())
            return FakeResp()

    monkeypatch.setattr(geocode_batch.httpx, "AsyncClient", FakeClient)
    out = asyncio.run(geocode_batch.geocode_many(["a", "b", "c", "d"]))
    assert len(stamps) == 4
    gaps = [b - a for a, b in zip(stamps, stamps[1:], strict=False)]
    assert all(g >= 1.0 - 1e-9 for g in gaps), gaps
    assert all("lat" in o for o in out)
    assert set(agents) == {geocode_batch.USER_AGENT}


def test_user_agent_names_the_app_not_a_person():
    assert geocode_batch.USER_AGENT.startswith("vantage/")
    assert "@" not in geocode_batch.USER_AGENT


def _client(monkeypatch) -> TestClient:
    async def fake(address: str):
        return (200, WHITE_HOUSE) if "Pennsylvania" in address else (200, [])

    original = geocode_batch.geocode_many

    async def wrapped(addresses, fetch=None, clock=geocode_batch.time.time):
        return await original(addresses, fetch=fake, clock=clock)

    monkeypatch.setattr(geocode_batch, "geocode_many", wrapped)
    app = FastAPI()
    app.include_router(router)
    return TestClient(app)


def test_route_answers_in_order(monkeypatch):
    client = _client(monkeypatch)
    resp = client.post("/api/geocode/batch",
                       json={"addresses": ["1600 Pennsylvania Avenue NW", "zzz"]})
    assert resp.status_code == 200
    body = resp.json()
    assert body[0]["lat"] == pytest.approx(38.8976387)
    assert body[1] == {"address": "zzz", "error": geocode_batch.NOT_FOUND}


def test_batch_cap_500(monkeypatch):
    client = _client(monkeypatch)
    resp = client.post("/api/geocode/batch", json={"addresses": ["x"] * 501})
    assert resp.status_code == 422
    assert client.post("/api/geocode/batch", json={"addresses": []}).status_code == 422
    with pytest.raises(ValueError):
        asyncio.run(geocode_batch.geocode_many(["x"] * 501, fetch=FakeNominatim()))
