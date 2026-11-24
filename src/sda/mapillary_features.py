"""Street infrastructure from imagery: Mapillary's computer-vision map features.

Mapillary (graph.mapillary.com, CC BY-SA 4.0) turns object detections in its
street-level photos into located map features: fire hydrants, street lights,
manholes, catch basins, traffic lights and traffic signs. With the free
``MAPILLARY_TOKEN`` (mapillary.com/dashboard/developers, no card) this module
asks ``GET /map_features`` for one street category and one small box, maps each
``object_value`` onto the street kind vocabulary of ``sda.places``
(``MAPILLARY_KINDS`` -> ``STREET_KINDS``; there is no second vocabulary) and
merges the detections into the OpenStreetMap answer of ``places.lookup``.

A detection of the same kind within ``DEDUPE_M`` metres of an OSM point is the
same object: the OSM point is kept and says "also seen by Mapillary" with the
first and last time a photo showed it; any other detection is drawn as its own
point with source "mapillary". Without a token the answer is OSM only plus one
sentence saying what the token adds; a Mapillary failure leaves the OSM answer
untouched plus a sentence, never a 500.

The token travels in an Authorization header through ``streetlevel._get_json``
(the G5 client, one polite queue per host via ``hostthrottle``); it is never put
in a URL, logged or returned. The Graph API asks for a bbox under 0.01 square
degrees: street boxes are at most 0.05 by 0.05 degrees after rounding, 0.0025.

Field names and formats follow the Mapillary API v4 documentation: ``first_seen_at``
and ``last_seen_at`` are ISO 8601 strings ("2021-12-23T03:24:54+0000") in the
Graph API and milliseconds since 1970 in the ``mly_map_feature_point`` vector
tiles; both are read.
"""

from __future__ import annotations

import math
import os
import re
import time
from collections.abc import Mapping
from dataclasses import asdict
from datetime import UTC, datetime
from typing import Any

from sda import places, streetlevel

MAP_FEATURES_URL = "https://graph.mapillary.com/map_features"
FIELDS = "id,object_value,object_type,geometry,first_seen_at,last_seen_at,aligned_direction"
MAX_FEATURES = 2000  # the Graph API's own maximum per request
DEDUPE_M = 10.0
EARTH_R_M = 6371008.8
CACHE_TTL_S = 3600.0
CACHE_MAX = 256
PAGE_URL = "https://www.mapillary.com/app/?lat={lat}&lng={lon}&z=20"

ATTRIBUTION = "Detections: Mapillary contributors (CC BY-SA 4.0)"
TOKEN_NOTE = (
    "Mapillary detections need a free MAPILLARY_TOKEN (mapillary.com/dashboard/developers, "
    "no card); showing OpenStreetMap points only."
)
DOWN = "Mapillary detections did not load; showing OpenStreetMap points only."
BUSY = "Mapillary is rate limiting this app; showing OpenStreetMap points only for now."
REFUSED = (
    "Mapillary refused the MAPILLARY_TOKEN; showing OpenStreetMap points only "
    "(check the token at mapillary.com/dashboard/developers)."
)

_SPEED_RE = re.compile(r"maximum-speed-limit-(\d{1,3})(?:-|$)")

# (category, rounded box) -> (monotonic time, rows, truncated)
_cache: dict[tuple[str, tuple[float, float, float, float]],
             tuple[float, list[dict[str, Any]], bool]] = {}


def clear_cache() -> None:
    """Forget every cached box (tests)."""
    _cache.clear()


def token() -> str:
    return os.environ.get(streetlevel.TOKEN_ENV, "").strip()


# ---------------------------------------------------------------- vocabulary


def category_kinds(category: str) -> set[str]:
    """The street kinds a category draws, read from its OSM tags (one vocabulary)."""
    return {places.OSM_STREET_KINDS[pair] for pair in places.CATEGORIES.get(category, [])
            if pair in places.OSM_STREET_KINDS}


def object_values(category: str) -> list[str]:
    """The Mapillary ``object_values`` filter for a category; wildcards end open prefixes."""
    kinds = category_kinds(category)
    return [prefix + "*" if prefix.endswith("-") else prefix
            for prefix, kind in places.MAPILLARY_KINDS if kind in kinds]


# ---------------------------------------------------------------- parsing


def seen_at(raw: Any) -> str | None:
    """A Mapillary seen time as ``2021-12-23T03:24:54Z``, from ISO text or epoch ms."""
    if isinstance(raw, str) and raw.strip():
        text = raw.strip()
        if text.isdigit():
            return streetlevel.iso_utc(streetlevel._epoch_ms(int(text)))
        try:
            when = datetime.fromisoformat(text.replace("Z", "+00:00"))
        except ValueError:
            return None
        return streetlevel.iso_utc(when if when.tzinfo else when.replace(tzinfo=UTC))
    return streetlevel.iso_utc(streetlevel._epoch_ms(raw))


def _name(kind: str, value: str) -> str:
    base = places.STREET_KINDS.get(kind, kind)
    if kind == "speed_sign":
        match = _SPEED_RE.search(value)
        if match:
            return f"Speed limit {int(match.group(1))}"
    return base


def parse_map_features(data: Mapping[str, Any], category: str) -> list[dict[str, Any]]:
    """Rows for one street category from a ``/map_features`` answer (``{"data": [...]}``).

    Each row has every field an OSM street row has (``source`` "mapillary", no
    tags) plus ``first_seen``, ``last_seen``, ``detected_as``, ``faces_deg`` and
    ``page_url``. Values outside the shared vocabulary, kinds the category does
    not draw, repeats and rows without an id or a point are skipped.
    """
    kinds = category_kinds(category)
    out: list[dict[str, Any]] = []
    seen: set[str] = set()
    for item in data.get("data") or []:
        if not isinstance(item, Mapping):
            continue
        fid = str(item.get("id") or "").strip()[:40]
        value = str(item.get("object_value") or "").strip()[:120]
        kind = places.mapillary_kind(value)
        point = streetlevel._point(item.get("geometry"))
        if not fid or point is None or kind not in kinds or fid in seen:
            continue
        seen.add(fid)
        row = asdict(places.Place(
            id=f"mapillary/{fid}", name=_name(kind, value), category=category, kind=kind,
            lon=point[0], lat=point[1], hours="", phone="", website="", cuisine="",
            wheelchair="", address="", wikidata="", source="mapillary",
        ))
        row.update({
            "first_seen": seen_at(item.get("first_seen_at")),
            "last_seen": seen_at(item.get("last_seen_at")),
            "detected_as": value,
            "faces_deg": streetlevel._heading(item.get("aligned_direction")),
            "page_url": PAGE_URL.format(lat=point[1], lon=point[0]),
            "open_now": None,
        })
        out.append(row)
    return out


# ---------------------------------------------------------------- dedupe


def distance_m(lon1: float, lat1: float, lon2: float, lat2: float) -> float:
    """Metres between two nearby points (equirectangular, plenty at tens of metres)."""
    x = math.radians(lon2 - lon1) * math.cos(math.radians((lat1 + lat2) / 2.0))
    y = math.radians(lat2 - lat1)
    return EARTH_R_M * math.hypot(x, y)


def _earlier(a: str | None, b: str | None) -> str | None:
    have = [x for x in (a, b) if x]
    return min(have) if have else None


def _later(a: str | None, b: str | None) -> str | None:
    have = [x for x in (a, b) if x]
    return max(have) if have else None


def merge(osm_rows: list[dict[str, Any]], detections: list[dict[str, Any]],
          radius_m: float = DEDUPE_M) -> tuple[list[dict[str, Any]], int]:
    """OSM rows plus the detections no OSM point already shows; (rows, merged count).

    A detection within ``radius_m`` of an OSM point of the same kind folds into
    the nearest such point's ``also_seen`` (earliest first seen, latest last
    seen, how many detections). Every row comes back with ``first_seen``,
    ``last_seen`` and ``also_seen`` keys so the browser reads one shape. Points
    are bucketed on a grid so a dense box stays linear.
    """
    cell = radius_m / 111_000.0 * 2.0  # degrees of latitude: two radii a cell
    grid: dict[tuple[str, int, int], list[int]] = {}
    rows: list[dict[str, Any]] = []
    for row in osm_rows:
        out = dict(row)
        out.setdefault("first_seen", None)
        out.setdefault("last_seen", None)
        out["also_seen"] = None
        rows.append(out)
        key = (str(out.get("kind")), math.floor(float(out["lat"]) / cell),
               math.floor(float(out["lon"]) / cell))
        grid.setdefault(key, []).append(len(rows) - 1)
    merged = 0
    extra: list[dict[str, Any]] = []
    for det in detections:
        lat, lon, kind = float(det["lat"]), float(det["lon"]), str(det["kind"])
        gy, gx = math.floor(lat / cell), math.floor(lon / cell)
        # A degree of longitude shrinks with latitude: look further east and west.
        span = max(1, math.ceil(1.0 / max(math.cos(math.radians(lat)), 0.01)))
        best: tuple[float, int] | None = None
        for dy in (-1, 0, 1):
            for dx in range(-span, span + 1):
                for i in grid.get((kind, gy + dy, gx + dx), []):
                    d = distance_m(lon, lat, float(rows[i]["lon"]), float(rows[i]["lat"]))
                    if d <= radius_m and (best is None or d < best[0]):
                        best = (d, i)
        if best is None:
            extra.append(dict(det, also_seen=None))
            continue
        merged += 1
        target = rows[best[1]]
        prior = target.get("also_seen") or {}
        target["also_seen"] = {
            "source": "mapillary",
            "id": prior.get("id") or det["id"],
            "detected_as": prior.get("detected_as") or det.get("detected_as", ""),
            "first_seen": _earlier(prior.get("first_seen"), det.get("first_seen")),
            "last_seen": _later(prior.get("last_seen"), det.get("last_seen")),
            "detections": int(prior.get("detections") or 0) + 1,
            "distance_m": round(min(best[0], float(prior.get("distance_m", best[0]))), 1),
        }
    return rows + extra, merged


# ---------------------------------------------------------------- fetching


async def fetch_map_features(box: tuple[float, float, float, float], values: list[str],
                             key: str) -> Mapping[str, Any]:
    """Mapillary's ``/map_features`` for one box (south, west, north, east); header token."""
    south, west, north, east = box
    return await streetlevel._get_json(
        MAP_FEATURES_URL,
        {"bbox": f"{west:.5f},{south:.5f},{east:.5f},{north:.5f}", "fields": FIELDS,
         "object_values": ",".join(values), "limit": MAX_FEATURES},
        {"Authorization": f"OAuth {key}"},
        streetlevel.MAPILLARY_HOST, DOWN, BUSY, REFUSED,
    )


async def _box_rows(category: str, box: tuple[float, float, float, float],
                    key: str) -> tuple[list[dict[str, Any]], bool]:
    now = time.monotonic()
    hit = _cache.get((category, box))
    if hit is not None and now - hit[0] < CACHE_TTL_S:
        return hit[1], hit[2]
    data = await fetch_map_features(box, object_values(category), key)
    rows = parse_map_features(data, category)
    truncated = len(data.get("data") or []) >= MAX_FEATURES
    if len(_cache) >= CACHE_MAX:
        _cache.pop(next(iter(_cache)))
    _cache[(category, box)] = (now, rows, truncated)
    return rows, truncated


async def add_detections(answer: dict[str, Any], category: str, south: float, west: float,
                         north: float, east: float) -> dict[str, Any]:
    """The street answer of ``places.lookup`` with Mapillary detections merged in.

    Adds ``mapillary`` (``{"used", "detections", "merged", "shown", "truncated"}``),
    ``mapillary_note`` (the no-token or failure sentence) and Mapillary's credit
    to ``attribution`` when detections came back. Categories Mapillary does not
    detect (EV chargers, toilets, defibrillators) pass through unchanged.
    """
    values = object_values(category)
    if not places.is_street(category) or not values:
        return answer
    key = token()
    detections: list[dict[str, Any]] = []
    truncated = False
    note = ""
    if not key:
        note = TOKEN_NOTE
    else:
        ids: set[str] = set()
        try:
            for part in places.split_box(south, west, north, east):
                got, cut = await _box_rows(category, places.rounded_box(*part), key)
                truncated = truncated or cut
                for row in got:
                    if row["id"] not in ids:
                        ids.add(row["id"])
                        detections.append(row)
        except streetlevel.SourceDown as exc:
            note = str(exc)
            detections = []
    rows, merged = merge(list(answer.get("places") or []), detections)
    out = dict(answer)
    out["places"] = rows
    out["count"] = len(rows)
    out["mapillary"] = {"used": bool(key) and not note, "detections": len(detections),
                        "merged": merged, "shown": len(detections) - merged,
                        "truncated": truncated}
    if note:
        out["mapillary_note"] = note
    if key and not note:
        out["attribution"] = f"{answer.get('attribution', places.ATTRIBUTION)}. {ATTRIBUTION}"
    return out
