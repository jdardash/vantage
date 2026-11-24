"""Live traffic flow tiles from TomTom, proxied so the key stays on the server.

TomTom's Traffic Raster Flow tiles (``relative0`` style: green at free-flow
speed, orange and red as traffic slows, dark red where a road is closed) need
``TOMTOM_API_KEY``, a free developer key that asks for no card and carries a
daily free allowance of tile requests. The key is read from the environment on
every request, sent only to TomTom, and
never logged or returned.

Without the key the tile route answers 404 "Set TOMTOM_API_KEY for live
traffic" and the globe falls back to its simulated traffic layer. Tiles are
cached two minutes; an upstream refusal is remembered for ten minutes so the
globe can say in a sentence why tiles stopped.
"""

from __future__ import annotations

import os
import time
from typing import Any

import httpx

TILE_URL = "https://api.tomtom.com/traffic/map/4/tile/flow/relative0/{z}/{x}/{y}.png"
KEY_ENV = "TOMTOM_API_KEY"
USER_AGENT = "vantage/0.2 (worldview live traffic)"

MAX_ZOOM = 22
CACHE_TTL_S = 120.0
CACHE_MAX = 800
ERROR_KEEP_S = 600.0

ATTRIBUTION = "Traffic: TomTom"
NO_KEY = "Set TOMTOM_API_KEY for live traffic"
NO_KEY_HELP = (
    "Live traffic needs a free TomTom key: set TOMTOM_API_KEY (developer.tomtom.com, no card). "
    "It adds measured road speeds worldwide, refreshed every two minutes."
)
KEY_REFUSED = "TomTom refused TOMTOM_API_KEY; check the key at developer.tomtom.com."
ALLOWANCE_USED = "TomTom's free daily traffic allowance is used up; live traffic returns tomorrow."
UNAVAILABLE = (
    "TomTom traffic tiles did not load (no network or TomTom is busy); try again shortly."
)
BAD_TILE = "No such map tile"

# (z, x, y) -> (monotonic time, png bytes)
_cache: dict[tuple[int, int, int], tuple[float, bytes]] = {}
_last_error: dict[str, Any] = {"at": None, "text": None}


class TrafficError(Exception):
    """A tile that cannot be served: an HTTP status and a sentence for the user."""

    def __init__(self, status: int, text: str) -> None:
        super().__init__(text)
        self.status = status
        self.text = text


def clear_cache() -> None:
    """Forget every cached tile and the last upstream error (tests)."""
    _cache.clear()
    _last_error.update({"at": None, "text": None})


def api_key() -> str | None:
    key = os.environ.get(KEY_ENV, "").strip()
    return key or None


def valid_tile(z: int, x: int, y: int) -> bool:
    if not 0 <= z <= MAX_ZOOM:
        return False
    n = 1 << z
    return 0 <= x < n and 0 <= y < n


def _remember(text: str) -> None:
    _last_error.update({"at": time.monotonic(), "text": text})


async def fetch_tile(z: int, x: int, y: int, key: str) -> tuple[int, bytes]:
    """(HTTP status, body) from TomTom; status 0 when TomTom could not be reached.

    Exceptions are swallowed rather than passed on because their text can carry
    the request URL, and with it the key.
    """
    url = TILE_URL.format(z=z, x=x, y=y)
    try:
        async with httpx.AsyncClient(timeout=15.0, headers={"User-Agent": USER_AGENT}) as client:
            resp = await client.get(url, params={"key": key})
    except httpx.HTTPError:
        return 0, b""
    return resp.status_code, resp.content


async def tile(z: int, x: int, y: int) -> bytes:
    """One flow tile as PNG bytes, from the cache when under two minutes old."""
    if not valid_tile(z, x, y):
        raise TrafficError(400, BAD_TILE)
    key = api_key()
    if key is None:
        raise TrafficError(404, NO_KEY)
    now = time.monotonic()
    hit = _cache.get((z, x, y))
    if hit is not None and now - hit[0] < CACHE_TTL_S:
        return hit[1]
    status, body = await fetch_tile(z, x, y, key)
    if status == 200 and body[:8] == b"\x89PNG\r\n\x1a\n":
        if len(_cache) >= CACHE_MAX:
            _cache.pop(next(iter(_cache)))
        _cache[(z, x, y)] = (now, body)
        return body
    if status in (401, 403):
        _remember(KEY_REFUSED)
        raise TrafficError(502, KEY_REFUSED)
    if status == 429:
        _remember(ALLOWANCE_USED)
        raise TrafficError(503, ALLOWANCE_USED)
    _remember(UNAVAILABLE)
    raise TrafficError(502, UNAVAILABLE)


def status() -> dict[str, Any]:
    """Whether live traffic can be shown, and why not when it cannot."""
    has_key = api_key() is not None
    error = None
    at = _last_error.get("at")
    if has_key and at is not None and time.monotonic() - float(at) < ERROR_KEEP_S:
        error = _last_error.get("text")
    return {
        "live_traffic": has_key,
        "message": None if has_key else NO_KEY_HELP,
        "error": error,
        "refresh_s": int(CACHE_TTL_S),
        "max_zoom": MAX_ZOOM,
        "attribution": ATTRIBUTION,
    }
