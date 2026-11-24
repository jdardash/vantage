"""Large answers are gzipped; streams and the camera proxies are not."""

from __future__ import annotations

from fastapi.testclient import TestClient

from sda import api


def test_large_json_is_gzipped():
    with TestClient(api.app) as c:
        r = c.get("/openapi.json", headers={"Accept-Encoding": "gzip"})
    assert r.status_code == 200
    assert r.headers.get("content-encoding") == "gzip"
    assert r.json()["paths"]  # httpx undoes the gzip


def test_no_gzip_without_accept_encoding():
    with TestClient(api.app) as c:
        r = c.get("/openapi.json", headers={"Accept-Encoding": "identity"})
    assert "content-encoding" not in r.headers


def test_streams_and_camera_proxies_are_left_alone():
    assert "/api/assistant/area-search".startswith(api.NO_GZIP_PREFIXES)
    assert "/api/cameras/abc/stream".startswith(api.NO_GZIP_PREFIXES)
    assert not "/api/backcountry/land".startswith(api.NO_GZIP_PREFIXES)


async def _call(path: str) -> list[dict]:
    sent: list[dict] = []
    body = b"x" * 5000

    async def inner(scope, receive, send):
        await send({"type": "http.response.start", "status": 200,
                    "headers": [(b"content-type", b"application/x-ndjson")]})
        await send({"type": "http.response.body", "body": body, "more_body": False})

    async def receive():
        return {"type": "http.request", "body": b"", "more_body": False}

    async def send(message):
        sent.append(message)

    mw = api.SelectiveGZipMiddleware(inner)
    scope = {"type": "http", "path": path, "method": "POST",
             "headers": [(b"accept-encoding", b"gzip")]}
    await mw(scope, receive, send)
    return sent


def test_area_search_stream_passes_through_uncompressed():
    import asyncio

    start = asyncio.run(_call("/api/assistant/area-search"))[0]
    assert b"content-encoding" not in dict(start["headers"])
    gz = asyncio.run(_call("/api/other"))[0]
    assert dict(gz["headers"]).get(b"content-encoding") == b"gzip"
