"""OpenStreetMap buildings for the globe's 3D city view.

Footprints come from the public Overpass API (OpenStreetMap contributors, ODbL)
one small box at a time, and heights from the OSM tags: ``height`` in metres
when it parses, else ``building:levels`` times 3.2 m, else 8 m. The globe
extrudes them when no Google Photorealistic 3D Tiles are available, which is
the case whenever neither a Google key nor a free Cesium ion token is set.

Boxes are rounded outward to 0.001 degrees and each rounded box is cached for
24 hours, so a camera moving about one district asks Overpass once.

The public Overpass servers are busy for hours at a time. When none of them
answers, the footprints come from OpenFreeMap's vector tiles instead
(``sda.buildingtiles``): the same OpenStreetMap buildings with a height, without
names, kinds or level counts. That answer says so (``source``, the attribution
and ``height_from`` "tiles") and is kept for ten minutes, so Overpass is asked
again once it has rested. Only when both give nothing does the answer carry a
sentence instead of buildings, and then a box seen earlier is drawn from what
was last known rather than left empty.
"""

from __future__ import annotations

import math
import re
import time
from collections.abc import Mapping
from typing import Any

from sda import buildingtiles, overpass

USER_AGENT = "vantage/0.2 (worldview 3D buildings)"

MAX_SPAN_DEG = 0.02
GRID_DEG = 0.001
CACHE_TTL_S = 24 * 3600.0
FALLBACK_TTL_S = 600.0
CACHE_MAX = 256
MAX_BUILDINGS = 3000

METRES_PER_LEVEL = 3.2
DEFAULT_HEIGHT_M = 8.0
_FOOT_M = 0.3048

ATTRIBUTION = "Buildings: OpenStreetMap contributors (ODbL), via Overpass"
UNAVAILABLE = (
    "OpenStreetMap buildings did not load (the free Overpass servers are busy or "
    "offline); move the map to try again."
)
OVERPASS = "overpass"
TILES = "openfreemap"

_HEIGHT_RE = re.compile(r"^\s*(\d+(?:\.\d+)?)\s*(m|metres|meters|ft|feet)?\s*$", re.IGNORECASE)
_GENERIC = {"yes", "true", "1"}

Box = tuple[float, float, float, float]

# rounded box -> (monotonic time, rows, truncated, source)
_cache: dict[Box, tuple[float, list[dict[str, Any]], bool, str]] = {}


def clear_cache() -> None:
    """Forget every cached box (tests)."""
    _cache.clear()


# ---------------------------------------------------------------- heights


def _height_tag(raw: Any) -> float | None:
    match = _HEIGHT_RE.match(str(raw)) if raw is not None else None
    if not match:
        return None
    value = float(match.group(1))
    if (match.group(2) or "m").lower() in ("ft", "feet"):
        value *= _FOOT_M
    return value if 0 < value < 1000 else None


def _levels(raw: Any) -> float | None:
    try:
        value = float(str(raw).strip())
    except ValueError:
        return None
    return value if math.isfinite(value) and 0 < value < 300 else None


def _height(tags: Mapping[str, str]) -> tuple[float, str]:
    tagged = _height_tag(tags.get("height"))
    if tagged is not None:
        return tagged, "height"
    levels = _levels(tags.get("building:levels"))
    if levels is not None:
        return levels * METRES_PER_LEVEL, "levels"
    return DEFAULT_HEIGHT_M, "default"


def building_height_m(tags: Mapping[str, str]) -> float:
    """``height`` in metres when it parses, else levels times 3.2, else 8.0."""
    return _height(tags)[0]


# ---------------------------------------------------------------- parsing


def _point(node: Any) -> list[float] | None:
    if not isinstance(node, Mapping):
        return None
    try:
        lat = float(node["lat"])
        lon = float(node["lon"])
    except (KeyError, TypeError, ValueError):
        return None
    if not (-90.0 <= lat <= 90.0 and -180.0 <= lon <= 180.0):
        return None
    return [round(lon, 7), round(lat, 7)]


def _ring(geometry: Any, close: bool = True) -> list[list[float]] | None:
    """A closed [lon, lat] ring of at least three corners, or None.

    A way Overpass sent unclosed is closed here; with ``close`` False (the pieces
    of a multipolygon, which may be one segment of a longer ring) it is refused.
    """
    if not isinstance(geometry, list):
        return None
    ring = [p for p in (_point(n) for n in geometry) if p is not None]
    if len(ring) != len(geometry) or len(ring) < 3:
        return None
    if ring[0] != ring[-1]:
        if not close:
            return None
        ring.append(list(ring[0]))
    return ring if len(ring) >= 4 else None


def _area(ring: list[list[float]]) -> float:
    return abs(sum(a[0] * b[1] - b[0] * a[1] for a, b in zip(ring, ring[1:], strict=False))) / 2


def _outer_ring(members: Any) -> list[list[float]] | None:
    """The largest outer ring of a multipolygon that closes on its own."""
    if not isinstance(members, list):
        return None
    rings = [
        _ring(m.get("geometry"), close=False)
        for m in members
        if isinstance(m, Mapping) and m.get("type") == "way" and m.get("role") == "outer"
    ]
    closed = [r for r in rings if r is not None]
    return max(closed, key=_area) if closed else None


def _kind(tags: Mapping[str, str]) -> str:
    building = str(tags.get("building", "")).strip().lower()
    if building and building not in _GENERIC:
        return building[:40]
    if tags.get("amenity"):
        return str(tags["amenity"]).strip().lower()[:40]
    for key in ("shop", "office"):
        if tags.get(key):
            return key
    return "building"


def _name(tags: Mapping[str, str]) -> str:
    return str(tags.get("name") or tags.get("name:en") or "").strip()[:120]


def parse_buildings(overpass_json: Mapping[str, Any]) -> list[dict[str, Any]]:
    """Building ways and multipolygon relations as extrudable footprints.

    Each row is ``{"id": "way/123", "name", "kind", "height_m", "height_from",
    "levels", "ring": [[lon, lat], ...]}`` with the ring closed. ``height_from``
    says where the height came from: "height", "levels" or "default".
    """
    rows: list[dict[str, Any]] = []
    seen: set[str] = set()
    for element in overpass_json.get("elements") or []:
        if not isinstance(element, Mapping):
            continue
        tags = element.get("tags")
        if not isinstance(tags, Mapping) or not tags.get("building"):
            continue
        kind = element.get("type")
        if kind == "way":
            ring = _ring(element.get("geometry"))
        elif kind == "relation":
            ring = _outer_ring(element.get("members"))
        else:
            continue
        osm_id = f"{kind}/{element.get('id')}"
        if ring is None or osm_id in seen:
            continue
        seen.add(osm_id)
        height, source = _height(tags)
        levels = _levels(tags.get("building:levels"))
        rows.append({
            "id": osm_id,
            "name": _name(tags),
            "kind": _kind(tags),
            "height_m": round(height, 2),
            "height_from": source,
            "levels": round(levels) if levels is not None else None,
            "ring": ring,
        })
    return rows


# ---------------------------------------------------------------- boxes


def lon_span(west: float, east: float) -> float:
    """Degrees of longitude from west to east, across the antimeridian if east < west."""
    return east - west if east >= west else east + 360.0 - west


def split_box(
    south: float, west: float, north: float, east: float
) -> list[tuple[float, float, float, float]]:
    """One box, or two when it crosses the antimeridian (east < west)."""
    if east >= west:
        return [(south, west, north, east)]
    return [(south, west, north, 180.0), (south, -180.0, north, east)]


def rounded_box(
    south: float, west: float, north: float, east: float
) -> tuple[float, float, float, float]:
    """The box grown outward to the 0.001 degree grid: the cache key."""

    def down(x: float) -> float:
        return round(math.floor(x / GRID_DEG + 1e-6) * GRID_DEG, 3)

    def up(x: float) -> float:
        return round(math.ceil(x / GRID_DEG - 1e-6) * GRID_DEG, 3)

    return (max(-90.0, down(south)), max(-180.0, down(west)),
            min(90.0, up(north)), min(180.0, up(east)))


def overpass_query(box: tuple[float, float, float, float]) -> str:
    bbox = "{:.3f},{:.3f},{:.3f},{:.3f}".format(*box)
    return (
        "[out:json][timeout:25];"
        f'(way["building"]({bbox});'
        f'relation["building"]["type"="multipolygon"]({bbox}););'
        f"out geom {MAX_BUILDINGS};"
    )


# ---------------------------------------------------------------- fetching


async def fetch_overpass(query: str) -> dict[str, Any] | None:
    """Overpass's JSON answer, or None when no server gave one (see sda.overpass)."""
    data, _ = await overpass.fetch(query, USER_AGENT, 20.0)
    return data


async def fetch_tiles(box: Box) -> tuple[list[dict[str, Any]], bool] | None:
    """(rows, truncated) from OpenFreeMap's vector tiles, or None (see sda.buildingtiles)."""
    return await buildingtiles.fetch(box, MAX_BUILDINGS, USER_AGENT)


def _keep(box: Box, rows: list[dict[str, Any]], truncated: bool, source: str) -> None:
    _cache.pop(box, None)
    if len(_cache) >= CACHE_MAX:
        _cache.pop(next(iter(_cache)))
    _cache[box] = (time.monotonic(), rows, truncated, source)


async def _box_buildings(box: Box) -> tuple[list[dict[str, Any]], bool, str, bool]:
    """(rows, truncated, source, ok) for one rounded box, from the cache when fresh.

    Overpass first, the vector tiles when it gives nothing; the tiles first while
    every Overpass server is resting after a failure. When neither answers, a
    box seen before comes back as it was last known, with ok False.
    """
    hit = _cache.get(box)
    if hit is not None:
        life = CACHE_TTL_S if hit[3] == OVERPASS else FALLBACK_TTL_S
        if time.monotonic() - hit[0] < life:
            return hit[1], hit[2], hit[3], True
    query = overpass_query(box)
    rested = not overpass.all_resting()
    data = await fetch_overpass(query) if rested else None
    if data is None:
        tiled = await fetch_tiles(box)
        if tiled is not None:
            _keep(box, tiled[0], tiled[1], TILES)
            return tiled[0], tiled[1], TILES, True
        if not rested:
            data = await fetch_overpass(query)  # the tiles gave nothing either: ask anyway
    if data is None:
        if hit is not None:
            return hit[1], hit[2], hit[3], False
        return [], False, "", False
    rows = parse_buildings(data)
    truncated = len(data.get("elements") or []) >= MAX_BUILDINGS
    _keep(box, rows, truncated, OVERPASS)
    return rows, truncated, OVERPASS, True


async def lookup(south: float, west: float, north: float, east: float) -> dict[str, Any]:
    """Buildings in a box already checked by the route (small, non-empty)."""
    rows: list[dict[str, Any]] = []
    seen: set[str] = set()
    truncated = False
    failed = False
    sources: set[str] = set()
    for part in split_box(south, west, north, east):
        got, cut, source, ok = await _box_buildings(rounded_box(*part))
        failed = failed or not ok
        if source:
            sources.add(source)
        truncated = truncated or cut
        for row in got:
            if row["id"] not in seen:
                seen.add(row["id"])
                rows.append(row)
    out: dict[str, Any] = {
        "buildings": rows,
        "count": len(rows),
        "truncated": truncated,
        "attribution": "; ".join(
            text for name, text in ((OVERPASS, ATTRIBUTION), (TILES, buildingtiles.ATTRIBUTION))
            if name in sources
        ) or ATTRIBUTION,
        "source": "+".join(sorted(sources)) or OVERPASS,
    }
    if failed:
        out["error"] = UNAVAILABLE
    return out
