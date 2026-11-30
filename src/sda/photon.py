"""Place suggestions while typing, from Photon (komoot's OpenStreetMap search).

OpenStreetMap's Nominatim forbids search-as-you-type, so the suggestions under
the globe's search box come from https://photon.komoot.io, which is built for
it and asks only for fair use. Fair use here means: answers are cached for a
day, requests leave at least ``GAP_S`` apart for the whole process through
:mod:`sda.hostthrottle`, and at most ``MAX_WAITING`` wait for their turn; a
keystroke beyond that gets an empty answer, since a newer one follows it.

Positions are geodetic degrees for display.
"""

from __future__ import annotations

import math
import time
from typing import Any

import httpx

from sda import hostthrottle

PHOTON_URL = "https://photon.komoot.io/api/"
PHOTON_HOST = "photon.komoot.io"
USER_AGENT = "vantage/0.2 (worldview place suggestions)"
TIMEOUT_S = 6.0
GAP_S = 0.5
MAX_WAITING = 2
CACHE_TTL_S = 24 * 3600.0
CACHE_MAX = 512
MAX_RESULTS = 10

_cache: dict[tuple[str, int], tuple[float, list[dict[str, Any]]]] = {}
_waiting = 0


def reset() -> None:
    """Forget every cached answer (tests)."""
    global _waiting
    _cache.clear()
    _waiting = 0


def bbox_of(extent: object) -> list[float] | None:
    """Photon's ``[west, north, east, south]`` as ``[west, south, east, north]``."""
    if not isinstance(extent, (list, tuple)) or len(extent) != 4:
        return None
    try:
        west, north, east, south = (float(v) for v in extent)
    except (TypeError, ValueError):
        return None
    if not all(math.isfinite(v) for v in (west, south, east, north)) or south > north:
        return None
    return [west, south, east, north]


def parse(data: object, limit: int = MAX_RESULTS) -> list[dict[str, Any]]:
    """Photon's GeoJSON as rows of name, detail, type, key, lat, lon and bbox."""
    features = data.get("features") if isinstance(data, dict) else None
    out: list[dict[str, Any]] = []
    for feature in features if isinstance(features, list) else []:
        try:
            props = feature["properties"]
            lon, lat = (float(v) for v in feature["geometry"]["coordinates"][:2])
            name = str(props.get("name") or "").strip()
            kind = str(props.get("osm_value") or props.get("type") or "place")
        except (KeyError, TypeError, ValueError, AttributeError):
            continue
        if not (math.isfinite(lat) and math.isfinite(lon)):
            continue
        street = " ".join(
            str(props[k]) for k in ("street", "housenumber") if props.get(k)
        )
        name = name or street
        if not name:
            continue
        # A city and its region often carry one name; say each once.
        parts: list[str] = []
        for key in ("city", "county", "state", "country"):
            text = str(props.get(key) or "").strip()
            if text and text != name and text not in parts:
                parts.append(text)
        row = {
            "name": name, "detail": ", ".join(parts), "type": kind,
            "key": str(props.get("osm_key") or ""), "lat": lat, "lon": lon,
            "bbox": bbox_of(props.get("extent")),
        }
        if any(r["name"] == name and r["detail"] == row["detail"] for r in out):
            continue  # the same place as a node and as its outline
        out.append(row)
        if len(out) >= limit:
            break
    return out


async def suggest(query: str, limit: int = 6) -> tuple[list[dict[str, Any]], str]:
    """Places matching *query*, and "ok", "busy" or "error"."""
    global _waiting
    limit = max(1, min(limit, MAX_RESULTS))
    key = (" ".join(query.lower().split()), limit)
    hit = _cache.get(key)
    if hit is not None and time.monotonic() - hit[0] < CACHE_TTL_S:
        return hit[1], "ok"
    if _waiting >= MAX_WAITING:
        return [], "busy"
    _waiting += 1
    try:
        await hostthrottle.wait_turn(PHOTON_HOST, GAP_S)
        async with httpx.AsyncClient(
            timeout=TIMEOUT_S, headers={"User-Agent": USER_AGENT}
        ) as client:
            resp = await client.get(
                PHOTON_URL, params={"q": key[0], "limit": limit + 4, "lang": "en"}
            )
        if resp.status_code != 200:
            return [], "error"
        rows = parse(resp.json(), limit)
    except (httpx.HTTPError, ValueError):
        return [], "error"
    finally:
        _waiting -= 1
    if len(_cache) >= CACHE_MAX:
        _cache.pop(next(iter(_cache)))
    _cache[key] = (time.monotonic(), rows)
    return rows, "ok"
