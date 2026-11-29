"""Live traffic tiles (sda.livetraffic, GET /api/tiles/traffic/...).

TomTom is replaced by a fake fetch_tile; nothing leaves the machine. The key in
these tests is a made-up string, checked never to appear in an answer.
"""

from __future__ import annotations

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

from sda import livetraffic
from sda.routes.mapsoverlays import router

PNG = b"\x89PNG\r\n\x1a\n" + b"\x00" * 24
FAKE_KEY = "not-a-real-key-123"


class FakeTomTom:
    def __init__(self) -> None:
        self.status = 200
        self.body = PNG
        self.calls: list[tuple[int, int, int, str]] = []

    async def __call__(self, z: int, x: int, y: int, key: str) -> tuple[int, bytes]:
        self.calls.append((z, x, y, key))
        return self.status, self.body


@pytest.fixture
def tomtom(monkeypatch: pytest.MonkeyPatch) -> FakeTomTom:
    fake = FakeTomTom()
    monkeypatch.setattr(livetraffic, "fetch_tile", fake)
    livetraffic.reset()
    return fake


@pytest.fixture
def client(tomtom: FakeTomTom) -> TestClient:
    app = FastAPI()
    app.include_router(router)
    return TestClient(app)


def test_traffic_without_key_says_so(client, monkeypatch):
    monkeypatch.delenv("TOMTOM_API_KEY", raising=False)
    r = client.get("/api/tiles/traffic/3/4/2.png")
    assert r.status_code == 404 and r.json()["detail"] == "Set TOMTOM_API_KEY for live traffic"


def test_status_without_key_says_what_the_key_adds(client, monkeypatch, tomtom):
    monkeypatch.setenv("TOMTOM_API_KEY", "   ")
    s = client.get("/api/tiles/traffic/status").json()
    assert s["live_traffic"] is False and s["error"] is None
    assert "TOMTOM_API_KEY" in s["message"] and "no card" in s["message"]
    assert "measured road speeds" in s["message"] and s["attribution"] == "Traffic: TomTom"
    assert tomtom.calls == []


def test_tile_with_key_is_proxied_and_never_cached(client, monkeypatch, tomtom):
    monkeypatch.setenv("TOMTOM_API_KEY", FAKE_KEY)
    r = client.get("/api/tiles/traffic/12/2046/1362.png")
    assert r.status_code == 200 and r.content == PNG
    assert r.headers["content-type"] == "image/png"
    assert r.headers["cache-control"] == "no-store"  # TomTom terms 11.4
    client.get("/api/tiles/traffic/12/2046/1362.png")
    assert tomtom.calls == [(12, 2046, 1362, FAKE_KEY)] * 2
    assert not hasattr(livetraffic, "_cache")
    s = client.get("/api/tiles/traffic/status").json()
    assert s["live_traffic"] is True and s["message"] is None and FAKE_KEY not in str(s)


@pytest.mark.parametrize(("upstream", "code", "text"), [
    (403, 502, livetraffic.KEY_REFUSED),
    (401, 502, livetraffic.KEY_REFUSED),
    (429, 503, livetraffic.ALLOWANCE_USED),
    (500, 502, livetraffic.UNAVAILABLE),
    (0, 502, livetraffic.UNAVAILABLE),
])
def test_upstream_refusal_is_a_sentence(client, monkeypatch, tomtom, upstream, code, text):
    monkeypatch.setenv("TOMTOM_API_KEY", FAKE_KEY)
    tomtom.status = upstream
    tomtom.body = b"<error>" + FAKE_KEY.encode() + b"</error>"
    r = client.get("/api/tiles/traffic/5/10/12.png")
    assert r.status_code == code and r.json()["detail"] == text
    assert FAKE_KEY not in r.text
    s = client.get("/api/tiles/traffic/status").json()
    assert s["error"] == text
    # A refusal is never cached: the next good answer is served.
    tomtom.status, tomtom.body = 200, PNG
    assert client.get("/api/tiles/traffic/5/10/12.png").status_code == 200


def test_non_png_answer_is_not_served(client, monkeypatch, tomtom):
    monkeypatch.setenv("TOMTOM_API_KEY", FAKE_KEY)
    tomtom.body = b"{}"
    r = client.get("/api/tiles/traffic/5/10/12.png")
    assert r.status_code == 502 and r.json()["detail"] == livetraffic.UNAVAILABLE


@pytest.mark.parametrize("path", ["23/0/0", "3/8/0", "3/0/8", "-1/0/0", "2/-1/0"])
def test_bad_tile_numbers(client, monkeypatch, tomtom, path):
    monkeypatch.setenv("TOMTOM_API_KEY", FAKE_KEY)
    r = client.get(f"/api/tiles/traffic/{path}.png")
    assert r.status_code == 400 and r.json()["detail"] == "No such map tile"
    assert tomtom.calls == []


def test_fetch_tile_hides_the_key_on_network_failure(monkeypatch):
    import asyncio

    import httpx

    class Boom:
        def __init__(self, *a, **k) -> None:
            pass

        async def __aenter__(self):
            return self

        async def __aexit__(self, *a) -> None:
            return None

        async def get(self, *a, **k):
            raise httpx.ConnectError("https://api.tomtom.com/...?key=" + FAKE_KEY)

    monkeypatch.setattr(livetraffic.httpx, "AsyncClient", Boom)
    assert asyncio.run(livetraffic.fetch_tile(1, 0, 0, FAKE_KEY)) == (0, b"")
