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

Release dates are publication dates of the mosaic, not capture dates. Each
release also names its metadata layer (``metadata_url``), where capture dates,
resolution and provider live; the imagery-date readout reads those.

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
from datetime import date
from typing import Any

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


# ---------------------------------------------------------------- server side

_releases_cache: list[Any] = []  # [monotonic time, list[Release]] once loaded
_changes_cache: dict[tuple[int, int, int], tuple[float, dict[str, Any]]] = {}


def clear_cache() -> None:
    """Forget the release list and every tile's changes (tests)."""
    _releases_cache.clear()
    _changes_cache.clear()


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
