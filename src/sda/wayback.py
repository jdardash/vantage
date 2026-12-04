"""Historical imagery: Esri World Imagery Wayback releases and local changes.

Esri publishes every World Imagery release since 2014-02-20 as a keyless tile
service ("Wayback"). The release list is one JSON file; each release's tiles are
``.../tile/{release}/{z}/{y}/{x}``. A release only re-publishes a tile when the
imagery there changed, and the ``tilemap`` endpoint answers, for one tile and
one release, which release last changed it (``select``) and how big that tile
is (``size``). Walking those pointers from the newest release back gives the
releases in which the imagery at a point actually changed, which is what the
globe's date slider steps through: a handful of real changes, not 199 copies
of the same picture.

The walk follows Esri's own wayback-core change detector (Apache 2.0, see
THIRD_PARTY.md): request the newest release, record the ``select`` release,
continue from the release just older than it, stop when ``data[0]`` is 0 or the
oldest release is reached. As in wayback-core's size-only mode, consecutive
changes whose tiles have the same byte size are taken as one picture published
twice and only the oldest (when it first appeared) is kept. A walk makes at most
40 requests.

Release dates are publication dates of the mosaic, not capture dates. The
capture date, resolution and provider of the picture at a point come from Esri's
keyless metadata: for today's World Imagery, the Citations layer (4) of the
World_Imagery MapServer, one polygon per zoom range; for a Wayback release, the
release's own metadata service (``metadata_url``), one sublayer per zoom from 23
(layer 0) to 10 (layer 13), as Esri's wayback-core ``getMetadata`` reads it.
Fields: SRC_DATE (YYYYMMDD) or SRC_DATE2 (ms), SRC_RES (metres), NICE_DESC
(provider), NICE_NAME or SRC_DESC (the product). Answers are cached for a week
per 0.01 degree cell, asked at the cell's centre.

Requests to Esri's CDN go through ``hostthrottle`` with a 0.1 s gap (it is a
commercial CDN, not a volunteer server, and a walk is up to 40 small JSON
answers). The release list is cached for a day and each tile's changes for a
week; a failure is never cached and comes back as a sentence.
"""

from __future__ import annotations

import math
import re
import time
from collections.abc import Callable, Generator, Mapping
from dataclasses import dataclass
from datetime import UTC, date, datetime
from typing import Any
from urllib.parse import urlencode

import httpx

from sda import hostthrottle

CONFIG_URL = (
    "https://s3-us-west-2.amazonaws.com/config.maptiles.arcgis.com/waybackconfig.json"
)
CONFIG_HOST = "s3-us-west-2.amazonaws.com"
WAYBACK_HOST = "wayback.maptiles.arcgis.com"
TILEMAP_URL = (
    "https://wayback.maptiles.arcgis.com/arcgis/rest/services/World_Imagery/MapServer"
    "/tilemap/{release}/{z}/{row}/{col}"
)
TILE_URL = (
    "https://wayback.maptiles.arcgis.com/arcgis/rest/services/World_Imagery/WMTS/1.0.0"
    "/default028mm/MapServer/tile/{release}/{{z}}/{{y}}/{{x}}"
)
USER_AGENT = "vantage/0.2 (worldview imagery history)"

MAX_REQUESTS = 40
DEFAULT_ZOOM = 16
MIN_ZOOM = 10
MAX_ZOOM = 19
GAP_S = 0.1
RELEASES_TTL_S = 24 * 3600.0
CHANGES_TTL_S = 7 * 24 * 3600.0
CACHE_MAX = 512
_MAX_LAT = 85.05112878

ATTRIBUTION = (
    "Esri World Imagery Wayback (Esri, Maxar, Earthstar Geographics, and the GIS User "
    "Community)"
)
UNAVAILABLE = (
    "Esri World Imagery Wayback did not answer (busy, rate-limited or offline); "
    "try again in a minute."
)
PARTIAL = (
    "Esri World Imagery Wayback stopped answering part way back; these are the "
    "changes found so far."
)
CAPPED = (
    f"Stopped after {MAX_REQUESTS} requests; older imagery changes may exist here."
)

_DATE_RE = re.compile(r"(\d{4})-(\d{2})-(\d{2})")


@dataclass(frozen=True)
class Release:
    """One World Imagery Wayback release (a dated snapshot of the whole mosaic)."""

    num: int
    date: date
    title: str
    metadata_url: str = ""

    def tile_url(self) -> str:
        """The release's XYZ tile template, ``{z}/{y}/{x}`` left for the client."""
        return TILE_URL.format(release=self.num)

    def as_dict(self) -> dict[str, Any]:
        return {
            "num": self.num,
            "date": self.date.isoformat(),
            "title": self.title,
            "tile_url": self.tile_url(),
        }


# ---------------------------------------------------------------- parsing


def _int(raw: Any) -> int | None:
    if isinstance(raw, bool):
        return None
    try:
        value = int(raw)
    except (TypeError, ValueError):
        return None
    return value if value > 0 else None


def _date(title: Any) -> date | None:
    match = _DATE_RE.search(str(title or ""))
    if not match:
        return None
    try:
        return date(int(match.group(1)), int(match.group(2)), int(match.group(3)))
    except ValueError:
        return None


def parse_releases(config: Mapping[str, Any]) -> list[Release]:
    """Every release in ``waybackconfig.json``, newest first.

    The config maps release numbers to items whose ``itemTitle`` carries the
    date ("World Imagery (Wayback 2023-08-31)"). Release numbers are not in date
    order, so the list is sorted by date (then number, both descending). Items
    without a usable number or date are skipped.
    """
    out: list[Release] = []
    if not isinstance(config, Mapping):
        return out
    for key, item in config.items():
        num = _int(key)
        if num is None or not isinstance(item, Mapping):
            continue
        when = _date(item.get("itemTitle"))
        if when is None:
            continue
        meta = item.get("metadataLayerUrl")
        out.append(Release(
            num=num,
            date=when,
            title=str(item.get("itemTitle") or "")[:120],
            metadata_url=meta if isinstance(meta, str) and meta.startswith("https://") else "",
        ))
    out.sort(key=lambda r: (r.date, r.num), reverse=True)
    return out


# ---------------------------------------------------------------- tiles


def tile_xy(lat: float, lon: float, zoom: int) -> tuple[int, int]:
    """(row, col) of the web-mercator tile holding the point at ``zoom``."""
    n = 2 ** zoom
    lat = max(-_MAX_LAT, min(_MAX_LAT, lat))
    lon = ((lon + 180.0) % 360.0) - 180.0
    col = int((lon + 180.0) / 360.0 * n)
    row = int((1.0 - math.asinh(math.tan(math.radians(lat))) / math.pi) / 2.0 * n)
    return min(n - 1, max(0, row)), min(n - 1, max(0, col))


def tilemap_url(release: int, zoom: int, row: int, col: int) -> str:
    return TILEMAP_URL.format(release=release, z=zoom, row=row, col=col)


# ---------------------------------------------------------------- the walk


@dataclass(frozen=True)
class Walk:
    """What a tilemap walk found: changes newest first, and how it ended."""

    changes: tuple[Release, ...]
    requests: int
    complete: bool
    failed: bool


def _first(answer: Mapping[str, Any], key: str) -> Any:
    seq = answer.get(key)
    return seq[0] if isinstance(seq, list) and seq else None


def _drop_repeats(found: list[tuple[int, int]]) -> list[int]:
    """Release numbers with runs of equal tile size folded to their oldest member."""
    kept: list[tuple[int, int]] = []
    for num, size in found:
        if kept and size > 0 and kept[-1][1] == size:
            kept[-1] = (num, size)  # the same picture, published earlier
        else:
            kept.append((num, size))
    return [num for num, _ in kept]


def walk_tilemaps(
    releases: list[Release], zoom: int, row: int, col: int
) -> Generator[str, Any, Walk]:
    """Yield tilemap URLs newest to oldest; send back each parsed answer (or None).

    Returns the ``Walk`` once ``data[0]`` is 0, the oldest release is reached,
    an answer is missing (``failed``), or ``MAX_REQUESTS`` were made.
    """
    index = {r.num: i for i, r in enumerate(releases)}
    found: list[tuple[int, int]] = []
    requests = 0
    complete = not releases
    failed = False
    at = 0
    while releases and requests < MAX_REQUESTS:
        answer = yield tilemap_url(releases[at].num, zoom, row, col)
        requests += 1
        if not isinstance(answer, Mapping):
            failed = True
            break
        if not _first(answer, "data"):
            complete = True
            break
        sel = _int(_first(answer, "select")) or releases[at].num
        found.append((sel, _int(_first(answer, "size")) or 0))
        # Continue from the release just older than the one that last changed
        # the tile; never step back towards newer releases.
        nxt = max(index.get(sel, at), at) + 1
        if nxt >= len(releases):
            complete = True
            break
        at = nxt
    changes = tuple(releases[index[n]] for n in _drop_repeats(found) if n in index)
    return Walk(changes=changes, requests=requests, complete=complete, failed=failed)


def fetch_json(url: str) -> Any:
    """Blocking GET of a JSON document, or None on any failure (scripts, not routes)."""
    try:
        with httpx.Client(timeout=20.0, headers={"User-Agent": USER_AGENT}) as client:
            resp = client.get(url)
    except httpx.HTTPError:
        return None
    if resp.status_code != 200:
        return None
    try:
        return resp.json()
    except ValueError:
        return None


def local_changes(
    lat: float,
    lon: float,
    zoom: int = DEFAULT_ZOOM,
    fetch: Callable[[str], Any] = fetch_json,
) -> list[Release]:
    """The releases in which the imagery tile at (lat, lon) changed, newest first.

    ``fetch(url)`` returns parsed JSON or None; it is asked for ``CONFIG_URL``
    once and then for at most ``MAX_REQUESTS`` tilemap answers.
    """
    config = fetch(CONFIG_URL)
    releases = parse_releases(config if isinstance(config, Mapping) else {})
    row, col = tile_xy(lat, lon, zoom)
    walker = walk_tilemaps(releases, zoom, row, col)
    try:
        url = next(walker)
        while True:
            url = walker.send(fetch(url))
    except StopIteration as stop:
        result: Walk = stop.value
    return list(result.changes)


# ---------------------------------------------------------------- imagery dates

CITATIONS_URL = (
    "https://services.arcgisonline.com/arcgis/rest/services/World_Imagery/MapServer/4/query"
)
CITATIONS_HOST = "services.arcgisonline.com"
METADATA_HOST = "metadata.maptiles.arcgis.com"
METADATA_FIELDS = (
    "SRC_DATE,SRC_DATE2,SRC_RES,SRC_ACC,SRC_DESC,NICE_NAME,NICE_DESC,MinMapLevel,"
    "MaxMapLevel,DrawOrder"
)
META_MAX_ZOOM = 23
META_MIN_ZOOM = 10
DATE_DEFAULT_ZOOM = 18
CELL_DEG = 0.01
DATE_TTL_S = 7 * 24 * 3600.0
DATE_CACHE_MAX = 2048
DATE_DOWN = (
    "Esri's imagery metadata did not answer (busy or offline), so the capture date "
    "is unknown for now."
)
DATE_NONE = "Esri lists no capture record for the imagery here."
DATE_ATTRIBUTION = (
    "Esri World Imagery metadata (Esri, Vantor, Earthstar Geographics, and the GIS User "
    "Community)"
)
DATE_NOTE = (
    "Capture date of the imagery at the view centre (0.01 degree cell), from Esri's "
    "World Imagery metadata."
)


@dataclass(frozen=True)
class ImageryDate:
    """When and how the imagery at a point was captured (one metadata polygon)."""

    date: date | None
    resolution_m: float | None
    source: str
    name: str
    accuracy_m: float | None = None
    min_zoom: int | None = None
    max_zoom: int | None = None
    draw_order: int = 0

    def as_dict(self) -> dict[str, Any]:
        return {
            "date": self.date.isoformat() if self.date else None,
            "resolution_m": self.resolution_m,
            "source": self.source,
            "name": self.name,
            "accuracy_m": self.accuracy_m,
        }


def _num(raw: Any) -> float | None:
    if isinstance(raw, bool) or not isinstance(raw, (int, float, str)):
        return None
    try:
        value = float(raw)
    except ValueError:
        return None
    return value if math.isfinite(value) and value > 0 else None


def _level(raw: Any) -> int | None:
    value = _num(raw)
    if value is None and raw in (0, "0"):
        return 0
    return int(value) if value is not None and value <= 99 else None


def _capture_date(attrs: Mapping[str, Any]) -> date | None:
    """SRC_DATE as YYYYMMDD, else SRC_DATE2 in ms since 1970; None when neither is sane."""
    raw = attrs.get("SRC_DATE")
    text = str(raw).strip() if isinstance(raw, (int, str)) and not isinstance(raw, bool) else ""
    if len(text) == 8 and text.isdigit():
        try:
            when = date(int(text[:4]), int(text[4:6]), int(text[6:]))
        except ValueError:
            when = None
        if when is not None and 1900 <= when.year <= 2100:
            return when
    ms = attrs.get("SRC_DATE2")
    if isinstance(ms, (int, float)) and not isinstance(ms, bool) and math.isfinite(ms):
        try:
            day = datetime.fromtimestamp(ms / 1000.0, tz=UTC).date()
        except (OverflowError, OSError, ValueError):
            return None
        if 1900 <= day.year <= 2100:
            return day
    return None


def _text(raw: Any) -> str:
    text = raw.strip() if isinstance(raw, str) else ""
    return "" if text.lower() == "null" else text[:80]


def parse_imagery_metadata(answer: Mapping[str, Any]) -> list[ImageryDate]:
    """Every metadata polygon in an ArcGIS ``query`` answer (``{"features": [...]}``)."""
    out: list[ImageryDate] = []
    if not isinstance(answer, Mapping):
        return out
    for feature in answer.get("features") or []:
        attrs = feature.get("attributes") if isinstance(feature, Mapping) else None
        if not isinstance(attrs, Mapping):
            continue
        res = _num(attrs.get("SRC_RES"))
        acc = _num(attrs.get("SRC_ACC"))
        out.append(ImageryDate(
            date=_capture_date(attrs),
            resolution_m=round(res, 3) if res is not None else None,
            source=_text(attrs.get("NICE_DESC")),
            name=_text(attrs.get("NICE_NAME")) or _text(attrs.get("SRC_DESC")),
            accuracy_m=round(acc, 2) if acc is not None else None,
            min_zoom=_level(attrs.get("MinMapLevel")),
            max_zoom=_level(attrs.get("MaxMapLevel")),
            draw_order=_level(attrs.get("DrawOrder")) or 0,
        ))
    return out


def pick_for_zoom(records: list[ImageryDate], zoom: int | None) -> ImageryDate | None:
    """The polygon drawn at ``zoom``: in its zoom range, highest draw order, sharpest.

    With no zoom, or none whose range holds it, every polygon competes, so the
    answer is the sharpest imagery Esri has at the point.
    """
    if not records:
        return None
    fits = [
        r for r in records
        if zoom is not None
        and (r.min_zoom is None or r.min_zoom <= zoom)
        and (r.max_zoom is None or zoom <= r.max_zoom)
    ]
    pool = fits or records
    return max(pool, key=lambda r: (
        r.draw_order,
        -(r.resolution_m if r.resolution_m is not None else math.inf),
        r.date is not None,
    ))


def metadata_layer(zoom: int) -> int:
    """The Wayback metadata sublayer for a zoom: 23 is layer 0, 10 and below layer 13."""
    z = max(META_MIN_ZOOM, min(META_MAX_ZOOM, int(zoom)))
    return META_MAX_ZOOM - z


def date_cell(lat: float, lon: float) -> tuple[int, int, float, float]:
    """(row, col, centre lat, centre lon) of the 0.01 degree cell holding the point."""
    lon = ((lon + 180.0) % 360.0) - 180.0
    i = math.floor(lat / CELL_DEG + 1e-9)
    j = math.floor(lon / CELL_DEG + 1e-9)
    clat = max(-89.995, min(89.995, round((i + 0.5) * CELL_DEG, 5)))
    clon = max(-179.995, min(179.995, round((j + 0.5) * CELL_DEG, 5)))
    return i, j, clat, clon


def imagery_query_url(lat: float, lon: float, release: Release | None, zoom: int) -> str:
    """The metadata ``query`` URL for a point: today's Citations layer, or a release's."""
    if release is None or not release.metadata_url:
        base = CITATIONS_URL
    else:
        base = f"{release.metadata_url.rstrip('/')}/{metadata_layer(zoom)}/query"
    params = {
        "f": "json",
        "where": "1=1",
        "outFields": METADATA_FIELDS,
        "geometry": f"{lon:.5f},{lat:.5f}",
        "geometryType": "esriGeometryPoint",
        "inSR": "4326",
        "spatialRel": "esriSpatialRelIntersects",
        "returnGeometry": "false",
    }
    return base + "?" + urlencode(params)


def _metadata_answer(answer: Any) -> list[ImageryDate] | None:
    """Parsed polygons, or None when the answer is a failure (missing or an ArcGIS error)."""
    if not isinstance(answer, Mapping) or "error" in answer:
        return None
    if not isinstance(answer.get("features"), list):
        return None
    return parse_imagery_metadata(answer)


def imagery_date(
    lat: float,
    lon: float,
    zoom: int | None = None,
    fetch: Callable[[str], Any] = fetch_json,
    release: Release | None = None,
) -> ImageryDate | None:
    """The capture record of the imagery at the point's cell (blocking; scripts and tests).

    Raises ``LookupError`` with a sentence when the metadata service gives no usable answer.
    """
    _, _, clat, clon = date_cell(lat, lon)
    z = zoom if zoom is not None else DATE_DEFAULT_ZOOM
    records = _metadata_answer(fetch(imagery_query_url(clat, clon, release, z)))
    if records is None:
        raise LookupError(DATE_DOWN)
    return pick_for_zoom(records, zoom if release is None else None)


# ---------------------------------------------------------------- server side

_releases_cache: list[Any] = []  # [monotonic time, list[Release]] once loaded
_changes_cache: dict[tuple[int, int, int], tuple[float, dict[str, Any]]] = {}
# (release or 0, metadata layer or -1, cell row, cell col) -> (time, polygons)
_dates_cache: dict[tuple[int, int, int, int], tuple[float, list[ImageryDate]]] = {}


def clear_cache() -> None:
    """Forget the release list and every tile's changes (tests)."""
    _releases_cache.clear()
    _changes_cache.clear()
    _dates_cache.clear()


async def get_json(url: str, host: str, gap_s: float = GAP_S) -> Any:
    """GET a JSON document through the host's queue; None on any failure."""
    await hostthrottle.wait_turn(host, gap_s)
    try:
        async with httpx.AsyncClient(timeout=20.0, headers={"User-Agent": USER_AGENT}) as client:
            resp = await client.get(url)
    except httpx.HTTPError:
        return None
    if resp.status_code != 200:
        return None
    try:
        return resp.json()
    except ValueError:
        return None


async def releases() -> tuple[list[Release], str | None]:
    """(releases newest first, error sentence or None); cached for a day.

    When a refresh fails, the last good list is kept and no error is given.
    """
    now = time.monotonic()
    if _releases_cache and now - _releases_cache[0] < RELEASES_TTL_S:
        return list(_releases_cache[1]), None
    config = await get_json(CONFIG_URL, CONFIG_HOST)
    rels = parse_releases(config) if isinstance(config, Mapping) else []
    if not rels:
        if _releases_cache:
            return list(_releases_cache[1]), None
        return [], UNAVAILABLE
    _releases_cache[:] = [now, rels]
    return list(rels), None


async def releases_payload() -> dict[str, Any]:
    rels, error = await releases()
    out: dict[str, Any] = {
        "releases": [r.as_dict() for r in rels],
        "count": len(rels),
        "attribution": ATTRIBUTION,
    }
    if error:
        out["error"] = error
    return out


async def changes_payload(lat: float, lon: float, zoom: int = DEFAULT_ZOOM) -> dict[str, Any]:
    """The local-change releases at a point; cached a week per tile."""
    row, col = tile_xy(lat, lon, zoom)
    key = (zoom, row, col)
    base: dict[str, Any] = {
        "lat": lat,
        "lon": lon,
        "tile": {"z": zoom, "row": row, "col": col},
        "attribution": ATTRIBUTION,
        "note": "Dates are Wayback release dates; the capture date can be earlier.",
    }
    now = time.monotonic()
    hit = _changes_cache.get(key)
    if hit is not None and now - hit[0] < CHANGES_TTL_S:
        return {**hit[1], **base}

    rels, error = await releases()
    if error:
        return {**base, "changes": [], "count": 0, "requests": 0, "complete": False,
                "error": error}
    walker = walk_tilemaps(rels, zoom, row, col)
    try:
        url = next(walker)
        while True:
            url = walker.send(await get_json(url, WAYBACK_HOST))
    except StopIteration as stop:
        result: Walk = stop.value

    body: dict[str, Any] = {
        "changes": [r.as_dict() for r in result.changes],
        "count": len(result.changes),
        "requests": result.requests,
        "complete": result.complete,
    }
    if result.failed:
        body["error"] = PARTIAL if result.changes else UNAVAILABLE
        return {**base, **body}
    if not result.complete:
        body["warning"] = CAPPED
    if len(_changes_cache) >= CACHE_MAX:
        _changes_cache.pop(next(iter(_changes_cache)))
    _changes_cache[key] = (now, body)
    return {**base, **body}


async def imagery_date_payload(
    lat: float, lon: float, zoom: int | None = None, release: int | None = None,
) -> dict[str, Any]:
    """The capture date, resolution and provider of the imagery at a point.

    ``release`` names a Wayback release (its own metadata is asked); without it,
    today's World Imagery. Cached a week per 0.01 degree cell (and per zoom
    layer for a release); a failure is a sentence in ``error`` and never cached.
    """
    row, col, clat, clon = date_cell(lat, lon)
    base: dict[str, Any] = {
        "lat": lat,
        "lon": lon,
        "cell": {"lat": clat, "lon": clon, "deg": CELL_DEG},
        "zoom": zoom,
        "release": None,
        "release_date": None,
        "date": None,
        "resolution_m": None,
        "source": "",
        "name": "",
        "accuracy_m": None,
        "attribution": ATTRIBUTION if release is not None else DATE_ATTRIBUTION,
        "note": DATE_NOTE,
    }
    rel: Release | None = None
    if release is not None:
        rels, error = await releases()
        if error:
            return {**base, "error": error}
        rel = next((r for r in rels if r.num == release), None)
        if rel is None or not rel.metadata_url:
            return {**base, "error": f"Wayback release {release} has no metadata layer."}
        base["release"] = rel.num
        base["release_date"] = rel.date.isoformat()
    z = zoom if zoom is not None else DATE_DEFAULT_ZOOM
    key = (rel.num if rel else 0, metadata_layer(z) if rel else -1, row, col)
    now = time.monotonic()
    hit = _dates_cache.get(key)
    if hit is not None and now - hit[0] < DATE_TTL_S:
        records = hit[1]
    else:
        host = METADATA_HOST if rel else CITATIONS_HOST
        got = _metadata_answer(await get_json(imagery_query_url(clat, clon, rel, z), host))
        if got is None:
            return {**base, "error": DATE_DOWN}
        records = got
        if len(_dates_cache) >= DATE_CACHE_MAX:
            _dates_cache.pop(next(iter(_dates_cache)))
        _dates_cache[key] = (now, records)
    best = pick_for_zoom(records, zoom if rel is None else None)
    if best is None:
        return {**base, "message": DATE_NONE}
    return {**base, **best.as_dict()}
