"""Street-level imagery for the globe: Google Street View's job from free sources.

Two sources, both crowd-sourced and both blurring faces and number plates at
source (only their processed images are ever shown):

* Panoramax, the open federated street-level commons (api.panoramax.xyz, a
  keyless STAC search across every instance). Licence per image, mostly
  CC BY-SA 4.0 or the French Etalab Open Licence 2.0.
* Mapillary (graph.mapillary.com, CC BY-SA 4.0), only when the free
  ``MAPILLARY_TOKEN`` is set (a client token from mapillary.com/dashboard/developers,
  no card). The token goes in an Authorization header, never in a URL, and is
  never logged or returned.

Each image keeps its capture time, so older captures at the same spot stay
apart and can be stepped through (Google's Street View back in time): a search
can be limited to captures on or after ``after`` and on or before ``before``
(whole UTC days), which both sources apply upstream so older pictures are not
lost behind the 500 cap of a busy box, and ``captures_by_month`` picks the
nearest picture of each month within 15 m of a point for the "Also seen" row.
Boxes are rounded outward to 0.001 degrees and cached for an hour per source;
a failed answer is never cached and becomes a sentence for the user, never an
empty layer passed off as no coverage.
"""

from __future__ import annotations

import math
import os
import time
from collections.abc import Mapping
from dataclasses import dataclass
from datetime import UTC, date, datetime
from datetime import time as dtime
from typing import Any

import httpx

from sda import hostthrottle
from sda.buildings import rounded_box, split_box

PANORAMAX_URL = "https://api.panoramax.xyz/api/search"
PANORAMAX_HOST = "api.panoramax.xyz"
PANORAMAX_PAGE = "https://api.panoramax.xyz/?focus=pic&pic="
MAPILLARY_URL = "https://graph.mapillary.com/images"
MAPILLARY_HOST = "graph.mapillary.com"
MAPILLARY_PAGE = "https://www.mapillary.com/app/?pKey="
MAPILLARY_FIELDS = (
    "id,geometry,captured_at,compass_angle,is_pano,thumb_1024_url,thumb_2048_url,"
    "creator,sequence"
)
MAPILLARY_LICENSE = "CC-BY-SA-4.0"
USER_AGENT = "vantage/0.2 (worldview street-level imagery)"
TOKEN_ENV = "MAPILLARY_TOKEN"

MAX_SPAN_DEG = 0.02
CAPTURE_RADIUS_M = 15.0
CAPTURE_RADIUS_MAX_M = 100.0
MAX_IMAGES = 500
CACHE_TTL_S = 3600.0
CACHE_MAX = 256
TIMEOUT_S = 20.0

ATTRIBUTION = {
    "panoramax": "Street-level imagery: Panoramax contributors (licence per image)",
    "mapillary": "Street-level imagery: Mapillary contributors (CC BY-SA 4.0)",
}
TOKEN_NOTE = (
    "Add a free MAPILLARY_TOKEN (mapillary.com/dashboard/developers, no card) "
    "to add Mapillary's images to Panoramax's."
)
PANORAMAX_DOWN = (
    "Panoramax did not answer (the free server is busy or offline); move the map "
    "to try again."
)
PANORAMAX_BUSY = "Panoramax is asking this app to slow down; move the map again in a minute."
MAPILLARY_DOWN = "Mapillary did not answer; move the map to try again."
MAPILLARY_BUSY = "Mapillary is rate limiting this app; move the map again in a minute."
MAPILLARY_REFUSED = (
    "Mapillary refused the MAPILLARY_TOKEN; check it at mapillary.com/dashboard/developers."
)

# A test may set this to an httpx.MockTransport.
_transport: httpx.AsyncBaseTransport | None = None


@dataclass(frozen=True)
class StreetImage:
    """One street-level picture: where, when, which way, and who took it."""

    id: str
    source: str
    lon: float
    lat: float
    captured: datetime | None
    heading: float | None
    is360: bool
    thumb_url: str
    image_url: str
    page_url: str
    author: str
    license: str
    sequence: str = ""

    def to_dict(self) -> dict[str, Any]:
        return {
            "id": self.id,
            "source": self.source,
            "lon": self.lon,
            "lat": self.lat,
            "captured": iso_utc(self.captured),
            "heading": self.heading,
            "is360": self.is360,
            "thumb_url": self.thumb_url,
            "image_url": self.image_url,
            "page_url": self.page_url,
            "author": self.author,
            "license": self.license,
            "sequence": self.sequence,
        }


class SourceDown(Exception):
    """A source gave no usable answer; the message is the sentence for the user."""


# (source, rounded box) -> (monotonic time, images)
# Whole UTC days (after, before), either open; (None, None) is no limit.
DateWindow = tuple[date | None, date | None]
NO_WINDOW: DateWindow = (None, None)

# (source, rounded box, date window) -> (monotonic time, images)
_cache: dict[
    tuple[str, tuple[float, float, float, float], DateWindow], tuple[float, list[StreetImage]]
] = {}


def clear_cache() -> None:
    """Forget every cached box (tests)."""
    _cache.clear()


# ---------------------------------------------------------------- small parsers


def iso_utc(when: datetime | None) -> str | None:
    """``2024-08-06T05:58:53Z``, or None."""
    if when is None:
        return None
    return when.astimezone(UTC).strftime("%Y-%m-%dT%H:%M:%SZ")


def _datetime(raw: Any) -> datetime | None:
    if not isinstance(raw, str) or not raw:
        return None
    try:
        when = datetime.fromisoformat(raw.replace("Z", "+00:00"))
    except ValueError:
        return None
    if when.tzinfo is None:
        when = when.replace(tzinfo=UTC)
    return when.astimezone(UTC)


def _epoch_ms(raw: Any) -> datetime | None:
    if isinstance(raw, bool) or not isinstance(raw, (int, float)):
        return None
    try:
        return datetime.fromtimestamp(float(raw) / 1000.0, tz=UTC)
    except (OverflowError, OSError, ValueError):
        return None


def _heading(raw: Any) -> float | None:
    if isinstance(raw, bool) or not isinstance(raw, (int, float)):
        return None
    value = float(raw)
    if value != value or value in (float("inf"), float("-inf")):
        return None
    return round(value % 360.0, 1)


def _point(geometry: Any) -> tuple[float, float] | None:
    if not isinstance(geometry, Mapping) or geometry.get("type") != "Point":
        return None
    coords = geometry.get("coordinates")
    if not isinstance(coords, list) or len(coords) < 2:
        return None
    try:
        lon = float(coords[0])
        lat = float(coords[1])
    except (TypeError, ValueError):
        return None
    if not (-180.0 <= lon <= 180.0 and -90.0 <= lat <= 90.0):
        return None
    return round(lon, 7), round(lat, 7)


def _href(assets: Any, *keys: str) -> str:
    if not isinstance(assets, Mapping):
        return ""
    for key in keys:
        asset = assets.get(key)
        if isinstance(asset, Mapping):
            href = asset.get("href")
            if isinstance(href, str) and href.startswith("https://"):
                return href
    return ""


def _https(raw: Any) -> str:
    return raw if isinstance(raw, str) and raw.startswith("https://") else ""


# ---------------------------------------------------------------- Panoramax


def _panoramax_author(feature: Mapping[str, Any], props: Mapping[str, Any]) -> str:
    providers = feature.get("providers")
    if isinstance(providers, list):
        for role in ("producer", None):
            for p in providers:
                if not isinstance(p, Mapping) or not p.get("name"):
                    continue
                if role is None or role in (p.get("roles") or []):
                    return str(p["name"]).strip()[:80]
    producer = props.get("geovisio:producer")
    return str(producer).strip()[:80] if producer else "Panoramax contributor"


def _panoramax_license(feature: Mapping[str, Any], props: Mapping[str, Any]) -> str:
    lic = props.get("license")
    if isinstance(lic, str) and lic.strip():
        return lic.strip()[:40]
    for link in feature.get("links") or []:
        if isinstance(link, Mapping) and link.get("rel") == "license" and link.get("href"):
            return str(link["href"])[:120]
    return "see the source page"


def parse_panoramax(stac: Mapping[str, Any]) -> list[StreetImage]:
    """Pictures from a Panoramax STAC search answer (a GeoJSON FeatureCollection).

    360 pictures are those whose ``pers:interior_orientation.field_of_view`` is
    360 (equirectangular). Features without a point, an id or an image are skipped.
    """
    out: list[StreetImage] = []
    for feature in stac.get("features") or []:
        if not isinstance(feature, Mapping):
            continue
        fid = feature.get("id")
        point = _point(feature.get("geometry"))
        props = feature.get("properties")
        if not isinstance(fid, str) or not fid or point is None or not isinstance(props, Mapping):
            continue
        assets = feature.get("assets")
        image = _href(assets, "hd", "sd")
        thumb = _href(assets, "thumb", "sd", "hd")
        if not image:
            continue
        orientation = props.get("pers:interior_orientation")
        fov = orientation.get("field_of_view") if isinstance(orientation, Mapping) else None
        is360 = isinstance(fov, (int, float)) and not isinstance(fov, bool) and fov >= 360
        out.append(StreetImage(
            id=fid,
            source="panoramax",
            lon=point[0],
            lat=point[1],
            captured=_datetime(props.get("datetime")),
            heading=_heading(props.get("view:azimuth")),
            is360=is360,
            thumb_url=thumb or image,
            image_url=image,
            page_url=PANORAMAX_PAGE + fid,
            author=_panoramax_author(feature, props),
            license=_panoramax_license(feature, props),
            sequence=str(feature.get("collection") or "")[:64],
        ))
    return out


# ---------------------------------------------------------------- Mapillary


def parse_mapillary(data: Mapping[str, Any]) -> list[StreetImage]:
    """Pictures from a Mapillary Graph API ``/images`` answer (``{"data": [...]}``).

    ``captured_at`` is milliseconds since 1970 UTC; ``is_pano`` marks 360 images,
    whose 2048 px thumbnail is an equirectangular panorama.
    """
    out: list[StreetImage] = []
    for row in data.get("data") or []:
        if not isinstance(row, Mapping):
            continue
        mid = row.get("id")
        point = _point(row.get("geometry"))
        image = _https(row.get("thumb_2048_url")) or _https(row.get("thumb_1024_url"))
        if mid is None or not str(mid).strip() or point is None or not image:
            continue
        mid = str(mid).strip()
        creator = row.get("creator")
        author = ""
        if isinstance(creator, Mapping) and creator.get("username"):
            author = str(creator["username"]).strip()[:80]
        out.append(StreetImage(
            id=mid,
            source="mapillary",
            lon=point[0],
            lat=point[1],
            captured=_epoch_ms(row.get("captured_at")),
            heading=_heading(row.get("compass_angle")),
            is360=row.get("is_pano") is True,
            thumb_url=_https(row.get("thumb_1024_url")) or image,
            image_url=image,
            page_url=MAPILLARY_PAGE + mid,
            author=author or "Mapillary contributor",
            license=MAPILLARY_LICENSE,
            sequence=str(row.get("sequence") or "")[:64],
        ))
    return out


# ---------------------------------------------------------------- fetching


def _bbox(box: tuple[float, float, float, float]) -> str:
    south, west, north, east = box
    return f"{west:.3f},{south:.3f},{east:.3f},{north:.3f}"


async def _get_json(
    url: str, params: Mapping[str, Any], headers: Mapping[str, str], host: str,
    down: str, busy: str, refused: str | None = None,
) -> Mapping[str, Any]:
    await hostthrottle.wait_turn(host)
    try:
        async with httpx.AsyncClient(
            timeout=TIMEOUT_S, headers={"User-Agent": USER_AGENT}, transport=_transport,
        ) as client:
            resp = await client.get(url, params=dict(params), headers=dict(headers))
    except httpx.HTTPError as exc:
        raise SourceDown(down) from exc
    if resp.status_code == 429:
        raise SourceDown(busy)
    if refused is not None and resp.status_code in (400, 401, 403):
        raise SourceDown(refused)
    if resp.status_code != 200:
        raise SourceDown(down)
    try:
        data = resp.json()
    except ValueError as exc:
        raise SourceDown(down) from exc
    if not isinstance(data, Mapping):
        raise SourceDown(down)
    return data


def window_bounds(window: DateWindow) -> tuple[str | None, str | None]:
    """The window as ISO instants: after's first second, before's last second (UTC)."""
    after, before = window
    start = datetime.combine(after, dtime(0, 0, 0), tzinfo=UTC) if after else None
    end = datetime.combine(before, dtime(23, 59, 59), tzinfo=UTC) if before else None
    return iso_utc(start), iso_utc(end)


def in_window(img: StreetImage, window: DateWindow) -> bool:
    """True when the picture's capture day is inside the window (undated ones only with none)."""
    after, before = window
    if after is None and before is None:
        return True
    if img.captured is None:
        return False
    day = img.captured.astimezone(UTC).date()
    return (after is None or day >= after) and (before is None or day <= before)


async def fetch_panoramax(
    box: tuple[float, float, float, float], window: DateWindow = NO_WINDOW,
) -> Mapping[str, Any]:
    """Panoramax's STAC search for one box (south, west, north, east).

    A date window becomes the STAC ``datetime`` interval (``..`` for an open end).
    """
    params: dict[str, Any] = {"bbox": _bbox(box), "limit": MAX_IMAGES}
    start, end = window_bounds(window)
    if start or end:
        params["datetime"] = f"{start or '..'}/{end or '..'}"
    return await _get_json(
        PANORAMAX_URL, params, {}, PANORAMAX_HOST, PANORAMAX_DOWN, PANORAMAX_BUSY,
    )


async def fetch_mapillary(
    box: tuple[float, float, float, float], token: str, window: DateWindow = NO_WINDOW,
) -> Mapping[str, Any]:
    """Mapillary's ``/images`` for one box; the token travels in a header only.

    A date window becomes ``start_captured_at`` / ``end_captured_at``.
    """
    params: dict[str, Any] = {"bbox": _bbox(box), "fields": MAPILLARY_FIELDS, "limit": MAX_IMAGES}
    start, end = window_bounds(window)
    if start:
        params["start_captured_at"] = start
    if end:
        params["end_captured_at"] = end
    return await _get_json(
        MAPILLARY_URL,
        params,
        {"Authorization": f"OAuth {token}"},
        MAPILLARY_HOST, MAPILLARY_DOWN, MAPILLARY_BUSY, MAPILLARY_REFUSED,
    )


async def _source_box(
    source: str, box: tuple[float, float, float, float], token: str,
    window: DateWindow = NO_WINDOW,
) -> list[StreetImage]:
    key = (source, box, window)
    now = time.monotonic()
    hit = _cache.get(key)
    if hit is not None and now - hit[0] < CACHE_TTL_S:
        return hit[1]
    # A window is only passed when set, so a fetcher stub without one still works.
    extra: dict[str, Any] = {"window": window} if window != NO_WINDOW else {}
    if source == "panoramax":
        images = parse_panoramax(await fetch_panoramax(box, **extra))
    else:
        images = parse_mapillary(await fetch_mapillary(box, token, **extra))
    images = [i for i in images if in_window(i, window)]
    if len(_cache) >= CACHE_MAX:
        _cache.pop(next(iter(_cache)))
    _cache[key] = (now, images)
    return images


def merge(
    lists: list[list[StreetImage]], limit: int = MAX_IMAGES,
) -> tuple[list[StreetImage], bool]:
    """Take from each source in turn up to ``limit``, without repeats; (images, truncated)."""
    out: list[StreetImage] = []
    seen: set[tuple[str, str]] = set()
    unique: list[list[StreetImage]] = []
    for lst in lists:
        kept: list[StreetImage] = []
        for img in lst:
            if (img.source, img.id) not in seen:
                seen.add((img.source, img.id))
                kept.append(img)
        unique.append(kept)
    total = sum(len(lst) for lst in unique)
    at = 0
    while len(out) < limit and any(at < len(lst) for lst in unique):
        for lst in unique:
            if at < len(lst) and len(out) < limit:
                out.append(lst[at])
        at += 1
    return out, total > len(out)


async def _gather(
    south: float, west: float, north: float, east: float, window: DateWindow = NO_WINDOW,
) -> tuple[list[StreetImage], dict[str, Any]]:
    """Merged pictures in a box, and the answer's shared fields (sources, failures, notes)."""
    token = os.environ.get(TOKEN_ENV, "").strip()
    sources = ["panoramax"] + (["mapillary"] if token else [])
    per_source: list[list[StreetImage]] = []
    errors: list[str] = []
    failed: list[str] = []
    truncated = False
    for source in sources:
        got: list[StreetImage] = []
        seen: set[str] = set()
        try:
            for part in split_box(south, west, north, east):
                for img in await _source_box(source, rounded_box(*part), token, window):
                    if img.id not in seen:
                        seen.add(img.id)
                        got.append(img)
        except SourceDown as exc:
            failed.append(source)
            if str(exc) not in errors:
                errors.append(str(exc))
        truncated = truncated or len(got) >= MAX_IMAGES
        per_source.append(got)
    images, cut = merge(per_source)
    meta: dict[str, Any] = {
        "truncated": truncated or cut,
        "sources": sources,
        "failed": failed,
        "attribution": [ATTRIBUTION[s] for s in sources],
    }
    if not token:
        meta["note"] = TOKEN_NOTE
    if errors:
        meta["error"] = " ".join(errors)
    return images, meta


async def lookup(
    south: float, west: float, north: float, east: float,
    after: date | None = None, before: date | None = None,
) -> dict[str, Any]:
    """Images in a box already checked by the route (small, non-empty).

    ``after`` / ``before`` keep captures from that UTC day on / up to that day.
    """
    images, meta = await _gather(south, west, north, east, (after, before))
    out: dict[str, Any] = {
        "images": [i.to_dict() for i in images],
        "count": len(images),
        **meta,
        "blurred": "Faces and number plates are blurred by each source before publication.",
    }
    if after or before:
        out["after"] = after.isoformat() if after else None
        out["before"] = before.isoformat() if before else None
    return out


# ---------------------------------------------------------------- back in time


def distance_m(lon1: float, lat1: float, lon2: float, lat2: float) -> float:
    """Metres between two points (equirectangular, fine below a few km)."""
    dlon = (lon2 - lon1 + 180.0) % 360.0 - 180.0
    x = math.radians(dlon) * math.cos(math.radians((lat1 + lat2) / 2.0))
    y = math.radians(lat2 - lat1)
    return math.hypot(x, y) * 6371008.8


def capture_month(img: StreetImage) -> str:
    """``2021-09``, or "" for an undated picture."""
    return img.captured.astimezone(UTC).strftime("%Y-%m") if img.captured else ""


def captures_by_month(
    images: list[StreetImage], lon: float, lat: float, radius_m: float = CAPTURE_RADIUS_M,
) -> list[StreetImage]:
    """The nearest dated picture of each month within ``radius_m`` of a point, oldest first.

    This is what "Also seen 2019-06, 2021-09" lists for an open picture: one
    stop per month the spot was captured, the closest picture of that month.
    """
    best: dict[str, tuple[float, StreetImage]] = {}
    for img in images:
        month = capture_month(img)
        if not month:
            continue
        d = distance_m(lon, lat, img.lon, img.lat)
        if d > radius_m:
            continue
        held = best.get(month)
        if held is None or d < held[0]:
            best[month] = (d, img)
    return [best[m][1] for m in sorted(best)]


async def captures_near(
    lat: float, lon: float, radius_m: float = CAPTURE_RADIUS_M,
) -> dict[str, Any]:
    """Every month a spot was captured: the nearest picture of each within ``radius_m``.

    Asks both sources for a box just round the point (rounded out to the 0.001
    degree grid and cached like any other box), so the 500 cap of a wide view
    never hides an older capture here.
    """
    dlat = radius_m / 111_000.0
    dlon = radius_m / (111_000.0 * max(0.01, math.cos(math.radians(lat))))
    south, north = max(-90.0, lat - dlat), min(90.0, lat + dlat)
    west = (lon - dlon + 180.0) % 360.0 - 180.0
    east = (lon + dlon + 180.0) % 360.0 - 180.0
    images, meta = await _gather(south, west, north, east)
    months = captures_by_month(images, lon, lat, radius_m)
    meta.pop("truncated", None)
    return {
        "lat": lat,
        "lon": lon,
        "radius_m": radius_m,
        "captures": [{**i.to_dict(), "month": capture_month(i)} for i in months],
        "months": [capture_month(i) for i in months],
        "count": len(months),
        **meta,
    }

