"""Addresses from a spreadsheet to points on the globe, through Nominatim.

Google Earth Pro geocodes the address column of an imported spreadsheet. The
same comes free from OpenStreetMap's Nominatim, under its usage policy
(https://operations.osmfoundation.org/policies/nominatim/): at most one request
a second, a User-Agent naming the application, results cached, and no large
bulk jobs. So a batch here is capped at 500 addresses, every request waits its
turn in :func:`sda.hostthrottle.wait_turn` (shared with every other caller of
the same host in this process), each answer is kept for 30 days, and the batch
stops asking at the first 429, giving every address it did not reach a
sentence instead.

The answer is one item per address, in the order given:
``{"address", "lat", "lon", "match"}`` for a hit (``match`` is Nominatim's
display name) or ``{"address", "error"}`` with a sentence for a miss.
"""

from __future__ import annotations

import time
from collections.abc import Awaitable, Callable, Sequence
from typing import Any

import httpx

from sda import hostthrottle

NOMINATIM_URL = "https://nominatim.openstreetmap.org/search"
NOMINATIM_HOST = "nominatim.openstreetmap.org"
USER_AGENT = "vantage/0.2 (worldview batch geocoder)"
ATTRIBUTION = "Geocoding: Nominatim, data (c) OpenStreetMap contributors, ODbL"

MAX_ADDRESSES = 500
MAX_ADDRESS_CHARS = 300
CACHE_TTL_S = 30 * 24 * 3600.0
MISS_TTL_S = 24 * 3600.0
CACHE_MAX = 20_000

EMPTY = "Empty address."
TOO_LONG = f"Address longer than {MAX_ADDRESS_CHARS} characters."
NOT_FOUND = "Nominatim found no place for this address."
BUSY = "Nominatim is busy (too many requests); try again in a minute."
UNAVAILABLE = "Nominatim did not answer (no network, or the server is down); try again later."

# The kind of a fetch: one address in, (HTTP status or 0 when unreachable, JSON body).
Fetch = Callable[[str], Awaitable[tuple[int, Any]]]

# normalized address -> (wall time stored, result without the "address" key)
_cache: dict[str, tuple[float, dict[str, Any]]] = {}


def clear_cache() -> None:
    """Forget every cached answer (tests)."""
    _cache.clear()


def normalize(address: str) -> str:
    """The cache key for an address: trimmed, inner spaces collapsed, lower case."""
    return " ".join(str(address).split()).lower()


def parse_search(body: Any) -> dict[str, Any] | None:
    """Nominatim's first hit as ``{"lat", "lon", "match"}``, or None when there is none."""
    if not isinstance(body, list) or not body:
        return None
    row = body[0]
    if not isinstance(row, dict):
        return None
    try:
        lat = float(row["lat"])
        lon = float(row["lon"])
    except (KeyError, TypeError, ValueError):
        return None
    if not (-90.0 <= lat <= 90.0 and -180.0 <= lon <= 180.0):
        return None
    match = str(row.get("display_name") or "")
    return {"lat": round(lat, 7), "lon": round(lon, 7), "match": match}


async def fetch_search(address: str) -> tuple[int, Any]:
    """One Nominatim search, after this host's turn; status 0 when it could not be reached."""
    await hostthrottle.wait_turn(NOMINATIM_HOST)
    params = {"format": "jsonv2", "limit": "1", "accept-language": "en", "q": address}
    try:
        async with httpx.AsyncClient(timeout=15.0, headers={"User-Agent": USER_AGENT}) as client:
            resp = await client.get(NOMINATIM_URL, params=params)
    except httpx.HTTPError:
        return 0, None
    try:
        body = resp.json()
    except ValueError:
        body = None
    return resp.status_code, body


def _cached(key: str, now: float) -> dict[str, Any] | None:
    hit = _cache.get(key)
    if not hit:
        return None
    stored, result = hit
    ttl = MISS_TTL_S if "error" in result else CACHE_TTL_S
    if now - stored >= ttl:
        _cache.pop(key, None)
        return None
    return result


def _store(key: str, now: float, result: dict[str, Any]) -> None:
    if len(_cache) >= CACHE_MAX:
        oldest = min(_cache, key=lambda k: _cache[k][0])
        _cache.pop(oldest, None)
    _cache[key] = (now, result)


async def geocode_many(
    addresses: Sequence[str],
    fetch: Fetch | None = None,
    clock: Callable[[], float] = time.time,
) -> list[dict[str, Any]]:
    """Geocode up to :data:`MAX_ADDRESSES` addresses, one Nominatim request a second.

    Repeated addresses (after :func:`normalize`) are asked once. Answers come
    from the 30-day cache where they can; a "no match" is kept for a day; a 429,
    a timeout or an unreadable answer is never cached. After a 429, or three
    unanswered requests in a row, nothing more is asked and every address left
    gets the matching sentence. Raises ValueError for more than 500 addresses.
    """
    if len(addresses) > MAX_ADDRESSES:
        raise ValueError(f"At most {MAX_ADDRESSES} addresses per batch.")
    ask = fetch or fetch_search
    found: dict[str, dict[str, Any]] = {}
    stop_reason = ""
    unanswered = 0
    out: list[dict[str, Any]] = []
    for raw in addresses:
        address = str(raw)
        key = normalize(address)
        if not key:
            out.append({"address": address, "error": EMPTY})
            continue
        if len(key) > MAX_ADDRESS_CHARS:
            out.append({"address": address, "error": TOO_LONG})
            continue
        result = found.get(key) or _cached(key, clock())
        if result is None:
            if stop_reason:
                result = {"error": stop_reason}
            else:
                status, body = await ask(" ".join(address.split()))
                if status == 200:
                    unanswered = 0
                    hit = parse_search(body)
                    result = hit if hit else {"error": NOT_FOUND}
                    _store(key, clock(), result)
                elif status == 429:
                    stop_reason = BUSY
                    result = {"error": BUSY}
                else:
                    unanswered += 1
                    result = {"error": UNAVAILABLE}
                    if unanswered >= 3:
                        stop_reason = UNAVAILABLE
            found[key] = result
        out.append({"address": address, **result})
    return out
