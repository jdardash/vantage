"""One way to ask Overpass, with other public servers behind the main one.

The main server answers 429, 502 or 504 for hours at a time when it is loaded,
and the city view and the places panel then showed nothing. A query now goes to
the servers in ``SERVERS`` in order until one answers. A server that failed is
passed over for ``REST_S``, so a dead one costs its timeout once rather than on
every map move, and each keeps its own one-second spacing.

Only the query (a box and tags) is sent, with the caller's ``vantage/`` User-Agent.
The box is the part of the map on screen, so who receives it is the owner's choice:
only the two servers below are asked unless SDA_OVERPASS_MIRRORS names more
(https URLs, comma separated), which are tried after them.
"""

from __future__ import annotations

import os
import time
from typing import Any
from urllib.parse import urlsplit

import httpx

from sda import hostthrottle

# Public instances from the OpenStreetMap wiki's list, all without a key.
SERVERS = (
    "https://overpass-api.de/api/interpreter",
    "https://overpass.private.coffee/api/interpreter",
)
CONNECT_S = 5.0
REST_S = 300.0

_resting: dict[str, float] = {}


def reset() -> None:
    """Forget which servers failed (tests)."""
    _resting.clear()


def servers() -> list[str]:
    """``SERVERS``, then the owner's own choices from SDA_OVERPASS_MIRRORS."""
    out = list(SERVERS)
    for raw in os.environ.get("SDA_OVERPASS_MIRRORS", "").split(","):
        url = raw.strip()
        parts = urlsplit(url)
        if parts.scheme == "https" and parts.netloc and url not in out:
            out.append(url)
    return out


def all_resting() -> bool:
    """True while every server has failed within ``REST_S``.

    A caller with a second source asks that one first then, instead of spending a
    timeout on a server that was down a minute ago.
    """
    now = time.monotonic()
    return all(now < _resting.get(u, 0.0) for u in servers())


def order() -> list[str]:
    """The servers to try: rested ones first, then the rest so a query is never refused."""
    now = time.monotonic()
    fresh = [u for u in servers() if now >= _resting.get(u, 0.0)]
    return fresh or list(SERVERS[:1])


async def fetch(
    query: str, user_agent: str, timeout_s: float = 20.0
) -> tuple[dict[str, Any] | None, str]:
    """(the JSON answer, "") or (None, "busy" | "unavailable") once every server failed."""
    problem = "unavailable"
    for url in order():
        data, why = await _ask(url, query, user_agent, timeout_s)
        if data is not None:
            _resting.pop(url, None)
            return data, ""
        _resting[url] = time.monotonic() + REST_S
        if why == "busy":
            problem = "busy"
    return None, problem


async def _ask(
    url: str, query: str, user_agent: str, timeout_s: float
) -> tuple[dict[str, Any] | None, str]:
    await hostthrottle.wait_turn(urlsplit(url).netloc)
    try:
        async with httpx.AsyncClient(
            timeout=httpx.Timeout(timeout_s, connect=CONNECT_S),
            headers={"User-Agent": user_agent},
        ) as client:
            resp = await client.post(url, data={"data": query})
    except httpx.HTTPError:
        return None, "unavailable"
    if resp.status_code == 429:
        return None, "busy"
    if resp.status_code != 200:
        return None, "unavailable"
    try:
        data = resp.json()
    except ValueError:
        return None, "unavailable"
    if not isinstance(data, dict):
        return None, "unavailable"
    # A query that ran out of time answers 200 with a partial list and a remark.
    if "error" in str(data.get("remark") or "").lower():
        return None, "unavailable"
    return data, ""
