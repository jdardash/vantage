"""Search an area's imagery with Claude on the owner's own plan (Task A5).

The owner draws a box and names something to look for ("swimming pools",
"aircraft on the apron"). The box is cut into Esri World Imagery tiles of the
Web Mercator grid (zoom 17 by default, at most MAX_TILES of them, about 1.5 by
1.5 km at the equator), the tiles are fetched server-side, and Claude, through
the Claude Code CLI on the owner's subscription (:mod:`sda.claudecode`), names
every match per tile with a confidence from 0 to 1 and an approximate pixel
box. The boxes become markers with latitude and longitude.

Batching. A turn of the CLI took 32 to 128 s on the owner's machine even for
haiku, most of it fixed cost, so the tiles go in batches of up to
TILES_PER_CALL per call: separate 256-pixel images in one message, each after a
text block naming its grid label. Separate images rather than one mosaic because
(a) the boxes come back in each tile's own pixels, so mapping them to the
ground needs no guess about how the model scaled a large image, (b) nothing
needs an imaging library to stitch or label a mosaic, and (c) nine images of
about 90 tokens each are a small prompt. 25 tiles are three calls.

Structured output. Claude answers one JSON object; :func:`parse_answer` is the
only reader. A malformed match is dropped and counted, a malformed tile entry
marks that tile unreadable, and an answer with no JSON marks the batch's tiles
unreadable. Nothing in an answer can raise past the parser.

Stopping. The first PlanLimitError (or ClaudeCodeUnavailable) ends the search;
the final sentence says how many tiles were searched and repeats the plan
sentence from :mod:`sda.claudecode` word for word. A batch that times out or
fails is marked failed and the search moves on.

Security: the CLI runs exactly as :func:`sda.claudecode.run_turn` runs it (no
built-in tools, strict MCP config, never ``--bare``, paid keys stripped), only
behind :func:`sda.owner_gate.require_owner`; the model's words reach the page as
plain text (textContent), never as markup.
"""

from __future__ import annotations

import base64
import json
import math
import re
from collections import OrderedDict
from collections.abc import AsyncIterator, Awaitable, Callable, Mapping, Sequence
from dataclasses import dataclass, field
from typing import Any

import httpx

from sda import hostthrottle
from sda.claudecode import ClaudeCodeUnavailable, PlanLimitError, Turn, TurnFailed

DEFAULT_ZOOM = 17
MIN_ZOOM = 15
MAX_ZOOM = 19
MAX_TILES = 25
TILES_PER_CALL = 9
TILE_PX = 256
MAX_QUERY_CHARS = 200
MAX_MATCHES_PER_TILE = 20
MAX_WHAT_CHARS = 120

ESRI_HOST = "services.arcgisonline.com"
TILE_URL = (
    "https://services.arcgisonline.com/arcgis/rest/services/World_Imagery/MapServer/tile/"
    "{z}/{y}/{x}"
)
#: Esri's CDN serves browsers dozens of tiles a second; a quarter second apart is polite.
ESRI_GAP_S = 0.25
USER_AGENT = "vantage/0.2 (worldview area search)"
ATTRIBUTION = "Imagery: Esri World Imagery (Esri, Maxar, Earthstar Geographics). Judged by Claude."
TILE_CACHE_MAX = 256

#: Web Mercator stops here; beyond it there are no tiles.
MAX_LAT = 85.05112878
#: Equatorial circumference of the Web Mercator sphere, metres.
_CIRCUMFERENCE_M = 40075016.686

SYSTEM_PROMPT = (
    "You find things in aerial and satellite imagery for the owner of a map app. "
    "You are shown map tiles, each 256 by 256 pixels with north up, each after a text "
    "line giving its grid label. Look only at the images. Do not call any tool. "
    "Answer with one JSON object and nothing else: no prose, no code fence."
)

STATUS_SEARCHED = "searched"
STATUS_UNREADABLE = "unreadable"
STATUS_NO_IMAGERY = "no_imagery"
STATUS_FAILED = "failed"
STATUS_NOT_SEARCHED = "not_searched"


class AreaTooLarge(ValueError):
    """The box needs more than MAX_TILES tiles. The message is the sentence to show."""

    def __init__(self, message: str, tiles: int) -> None:
        super().__init__(message)
        self.tiles = tiles


# --- tile geometry ------------------------------------------------------------------

def _clamp_lat(lat: float) -> float:
    return max(-MAX_LAT, min(MAX_LAT, lat))


def lon_to_x(lon: float, zoom: int) -> float:
    """Fractional tile column of a longitude (not wrapped)."""
    return (lon + 180.0) / 360.0 * (1 << zoom)


def lat_to_y(lat: float, zoom: int) -> float:
    """Fractional tile row of a latitude (row 0 at the north edge)."""
    rad = math.radians(_clamp_lat(lat))
    return (1.0 - math.asinh(math.tan(rad)) / math.pi) / 2.0 * (1 << zoom)


def x_to_lon(x: float, zoom: int) -> float:
    return x / (1 << zoom) * 360.0 - 180.0


def y_to_lat(y: float, zoom: int) -> float:
    return math.degrees(math.atan(math.sinh(math.pi * (1.0 - 2.0 * y / (1 << zoom)))))


def tile_width_m(lat: float, zoom: int) -> float:
    """Ground width of one tile at a latitude, metres."""
    return _CIRCUMFERENCE_M * math.cos(math.radians(_clamp_lat(lat))) / (1 << zoom)


def _column_label(index: int) -> str:
    """A, B, ..., Z, AA, AB, ... (the grid never needs more than 25)."""
    label = ""
    index += 1
    while index:
        index, rem = divmod(index - 1, 26)
        label = chr(ord("A") + rem) + label
    return label


@dataclass(frozen=True)
class Tile:
    """One Web Mercator tile of the search grid, labelled column letter + row number."""

    x: int
    y: int
    z: int
    col: int
    row: int

    @property
    def label(self) -> str:
        return f"{_column_label(self.col)}{self.row + 1}"

    @property
    def url(self) -> str:
        return TILE_URL.format(z=self.z, y=self.y, x=self.x)

    def bounds(self) -> dict[str, float]:
        return {
            "south": y_to_lat(self.y + 1, self.z),
            "west": x_to_lon(self.x, self.z),
            "north": y_to_lat(self.y, self.z),
            "east": x_to_lon(self.x + 1, self.z),
        }

    def pixel_to_latlon(self, px: float, py: float) -> tuple[float, float]:
        """(lat, lon) of a pixel position inside this tile (0 to 256, y down)."""
        lon = x_to_lon(self.x + px / TILE_PX, self.z)
        lat = y_to_lat(self.y + py / TILE_PX, self.z)
        return lat, lon

    def as_dict(self) -> dict[str, Any]:
        return {"label": self.label, "x": self.x, "y": self.y, "z": self.z, **self.bounds()}


def plan_tiles(
    south: float, west: float, north: float, east: float, zoom: int = DEFAULT_ZOOM
) -> list[Tile]:
    """The tiles covering a box, row-major from the north-west corner.

    A box whose west edge is east of its east edge crosses the antimeridian and
    wraps. Raises ValueError for an empty box and AreaTooLarge past MAX_TILES.
    """
    if not MIN_ZOOM <= zoom <= MAX_ZOOM:
        raise ValueError(f"Zoom must be from {MIN_ZOOM} to {MAX_ZOOM}.")
    if not south < north:
        raise ValueError("The box's south edge must be south of its north edge.")
    if west == east:
        raise ValueError("The box has no width.")
    span_east = east if east > west else east + 360.0
    n = 1 << zoom
    x0 = math.floor(lon_to_x(west, zoom))
    x1 = math.ceil(lon_to_x(span_east, zoom)) - 1
    y0 = math.floor(lat_to_y(north, zoom))
    y1 = math.ceil(lat_to_y(south, zoom)) - 1
    y0, y1 = max(0, y0), min(n - 1, y1)
    cols = max(1, x1 - x0 + 1)
    rows = max(1, y1 - y0 + 1)
    count = cols * rows
    if count > MAX_TILES:
        mid = (south + north) / 2.0
        side_km = math.sqrt(MAX_TILES) * tile_width_m(mid, zoom) / 1000.0
        raise AreaTooLarge(
            f"This box needs {count} tiles at zoom {zoom}; the search covers at most "
            f"{MAX_TILES} (about {side_km:.1f} by {side_km:.1f} km here). Zoom in or draw "
            "a smaller box.",
            count,
        )
    return [
        Tile(x=(x0 + c) % n, y=y0 + r, z=zoom, col=c, row=r)
        for r in range(rows)
        for c in range(cols)
    ]


def batches(tiles: Sequence[Tile], per_call: int = TILES_PER_CALL) -> list[list[Tile]]:
    """Row-major tiles cut into the fewest calls, as evenly as possible."""
    if not tiles:
        return []
    calls = math.ceil(len(tiles) / per_call)
    size, extra = divmod(len(tiles), calls)
    out: list[list[Tile]] = []
    start = 0
    for i in range(calls):
        end = start + size + (1 if i < extra else 0)
        out.append(list(tiles[start:end]))
        start = end
    return out


# --- the question --------------------------------------------------------------------

def clean_query(query: str) -> str:
    return " ".join(str(query).split())[:MAX_QUERY_CHARS]


def build_content(
    query: str, tiles: Sequence[tuple[Tile, bytes, str]]
) -> list[dict[str, Any]]:
    """Messages API user blocks: the instructions, then a label and an image per tile."""
    lat = tiles[0][0].pixel_to_latlon(TILE_PX / 2, TILE_PX / 2)[0] if tiles else 0.0
    width = tile_width_m(lat, tiles[0][0].z) if tiles else 0.0
    labels = ", ".join(tile.label for tile, _, _ in tiles)
    text = (
        f"Find: {clean_query(query)}\n\n"
        f"Below are {len(tiles)} map tiles ({labels}) from a grid labelled by column "
        "letter (west to east) and row number (north to south); tiles whose labels are "
        f"neighbours show neighbouring ground. Each tile is 256 by 256 pixels, about "
        f"{width:.0f} m across.\n"
        "For every tile, list each thing in it that matches, with a confidence from 0 to "
        "1 and an approximate pixel box [x_min, y_min, x_max, y_max] in that tile's own "
        "pixels (0 to 256, x to the right, y down). List every tile, with an empty "
        "matches list when nothing matches. Answer only with JSON in this shape:\n"
        '{"tiles": [{"tile": "A1", "matches": [{"what": "short description", '
        '"confidence": 0.8, "box": [10, 20, 60, 70]}]}]}'
    )
    content: list[dict[str, Any]] = [{"type": "text", "text": text}]
    for tile, data, media_type in tiles:
        content.append({"type": "text", "text": f"Tile {tile.label}:"})
        content.append({
            "type": "image",
            "source": {
                "type": "base64",
                "media_type": media_type,
                "data": base64.b64encode(data).decode("ascii"),
            },
        })
    return content


# --- the answer ----------------------------------------------------------------------

_FENCE_RE = re.compile(r"```(?:json)?\s*(\{.*?\})\s*```", re.DOTALL)


def extract_json(text: str) -> Any:
    """The JSON object in Claude's answer, or None. Never raises."""
    if not isinstance(text, str):
        return None
    candidates = [text.strip()]
    fence = _FENCE_RE.search(text)
    if fence:
        candidates.append(fence.group(1))
    first, last = text.find("{"), text.rfind("}")
    if 0 <= first < last:
        candidates.append(text[first:last + 1])
    for candidate in candidates:
        try:
            return json.loads(candidate)
        except ValueError:
            continue
    return None


def _number(value: Any) -> float | None:
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        return None
    number = float(value)
    return number if math.isfinite(number) else None


@dataclass
class Match:
    what: str
    confidence: float
    box: tuple[float, float, float, float]


def parse_match(raw: Any, query: str) -> Match | None:
    """One validated match, or None when anything about it is malformed."""
    if not isinstance(raw, Mapping):
        return None
    confidence = _number(raw.get("confidence"))
    if confidence is None or not 0.0 <= confidence <= 1.0:
        return None
    box = raw.get("box")
    if not isinstance(box, (list, tuple)) or len(box) != 4:
        return None
    nums = [_number(v) for v in box]
    if any(v is None for v in nums):
        return None
    xa, ya, xb, yb = (max(0.0, min(float(TILE_PX), v or 0.0)) for v in nums)
    x0, x1 = sorted((xa, xb))
    y0, y1 = sorted((ya, yb))
    if x1 - x0 <= 0 or y1 - y0 <= 0:
        return None
    what = raw.get("what")
    text = " ".join(what.split())[:MAX_WHAT_CHARS] if isinstance(what, str) else ""
    return Match(what=text or clean_query(query), confidence=round(confidence, 3),
                 box=(x0, y0, x1, y1))


@dataclass
class TileResult:
    tile: Tile
    status: str
    matches: list[Match] = field(default_factory=list)
    note: str = ""


def parse_answer(text: str, tiles: Sequence[Tile], query: str) -> dict[str, TileResult]:
    """Per tile label, what Claude's answer says. Malformed parts are dropped, never raised."""
    by_label = {tile.label: tile for tile in tiles}
    results: dict[str, TileResult] = {}
    data = extract_json(text)
    entries = data.get("tiles") if isinstance(data, dict) else None
    if not isinstance(entries, list):
        for tile in tiles:
            results[tile.label] = TileResult(
                tile, STATUS_UNREADABLE, note="Claude's answer for this tile could not be read.")
        return results

    for entry in entries:
        if not isinstance(entry, Mapping):
            continue
        label = entry.get("tile")
        label = label.strip().upper() if isinstance(label, str) else ""
        if label not in by_label or label in results:
            continue
        raw_matches = entry.get("matches")
        tile = by_label[label]
        if not isinstance(raw_matches, list):
            results[label] = TileResult(
                tile, STATUS_UNREADABLE, note="Claude's answer for this tile could not be read.")
            continue
        good: list[Match] = []
        dropped = 0
        for raw in raw_matches:
            match = parse_match(raw, query)
            if match is None:
                dropped += 1
            elif len(good) < MAX_MATCHES_PER_TILE:
                good.append(match)
        note = ""
        if dropped:
            note = (f"{dropped} malformed match{'es' if dropped != 1 else ''} from Claude "
                    "left out.")
        results[label] = TileResult(tile, STATUS_SEARCHED, good, note)

    for tile in tiles:
        if tile.label not in results:
            results[tile.label] = TileResult(
                tile, STATUS_UNREADABLE, note="Claude's answer left this tile out.")
    return results


def marker(tile: Tile, match: Match, query: str, index: int) -> dict[str, Any]:
    """A match as a marker: its box on the ground and the box's centre."""
    x0, y0, x1, y1 = match.box
    north, west = tile.pixel_to_latlon(x0, y0)
    south, east = tile.pixel_to_latlon(x1, y1)
    lat, lon = tile.pixel_to_latlon((x0 + x1) / 2.0, (y0 + y1) / 2.0)
    return {
        "id": f"{tile.label}-{index}",
        "query": clean_query(query),
        "what": match.what,
        "confidence": match.confidence,
        "tile": tile.label,
        "zoom": tile.z,
        "lat": round(lat, 7),
        "lon": round(lon, 7),
        "south": round(south, 7),
        "west": round(west, 7),
        "north": round(north, 7),
        "east": round(east, 7),
        "box_px": [round(v, 1) for v in match.box],
    }


# --- sentences -----------------------------------------------------------------------

def _matches_phrase(count: int) -> str:
    return "no matches" if count == 0 else f"{count} match{'es' if count != 1 else ''}"


def summary_sentence(
    query: str, searched: int, total: int, markers: int, stop_reason: str | None = None,
    unread: int = 0,
) -> str:
    """What the search did, in one or two sentences.

    A stopped search (plan limit, Claude Code missing) is a partial result and
    says so: "Searched 9 of 25 tiles before the search stopped, ... <reason>".
    """
    found = _matches_phrase(markers)
    if stop_reason:
        return (f"Searched {searched} of {total} tiles before the search stopped, "
                f"{found} so far. {stop_reason}")
    lead = (f"Searched all {total} tiles" if searched == total
            else f"Searched {searched} of {total} tiles")
    text = f"{lead} for \"{clean_query(query)}\": {found}."
    if unread:
        text += (f" {unread} tile{'s' if unread != 1 else ''} could not be searched; "
                 "see each tile's note.")
    return text


# --- fetching tiles ------------------------------------------------------------------

_tile_cache: OrderedDict[tuple[int, int, int], tuple[bytes, str]] = OrderedDict()


def clear_cache() -> None:
    _tile_cache.clear()


async def fetch_tile(tile: Tile, client: httpx.AsyncClient) -> tuple[bytes, str] | None:
    """(image bytes, media type) for one tile, or None. Cached; never raises."""
    key = (tile.z, tile.x, tile.y)
    hit = _tile_cache.get(key)
    if hit is not None:
        _tile_cache.move_to_end(key)
        return hit
    await hostthrottle.wait_turn(ESRI_HOST, ESRI_GAP_S)
    try:
        resp = await client.get(tile.url)
    except httpx.HTTPError:
        return None
    media = resp.headers.get("content-type", "").split(";")[0].strip().lower()
    if resp.status_code != 200 or media not in ("image/jpeg", "image/png") or not resp.content:
        return None
    found = (resp.content, media)
    _tile_cache[key] = found
    while len(_tile_cache) > TILE_CACHE_MAX:
        _tile_cache.popitem(last=False)
    return found


def make_client() -> httpx.AsyncClient:
    return httpx.AsyncClient(timeout=20.0, headers={"User-Agent": USER_AGENT})


# --- the search ----------------------------------------------------------------------

Ask = Callable[[list[dict[str, Any]]], Awaitable[Turn]]
Fetch = Callable[[Tile], Awaitable[tuple[bytes, str] | None]]


def _tile_event(result: TileResult, query: str) -> dict[str, Any]:
    markers = [marker(result.tile, m, query, i) for i, m in enumerate(result.matches)]
    return {"type": "tile", "tile": result.tile.label, "status": result.status,
            "note": result.note, "markers": markers}


async def search_events(
    query: str, tiles: Sequence[Tile], *, ask: Ask, fetch: Fetch, model: str = "",
) -> AsyncIterator[dict[str, Any]]:
    """The search as events: plan, then per call searching and one tile event each, then done.

    ``ask`` sends one batch's content to Claude and returns the Turn; ``fetch``
    returns one tile's image. Both are injected so tests run offline.
    """
    plan = batches(tiles)
    yield {"type": "plan", "query": clean_query(query), "total": len(tiles),
           "calls": len(plan), "zoom": tiles[0].z if tiles else DEFAULT_ZOOM,
           "tiles": [t.as_dict() for t in tiles], "attribution": ATTRIBUTION}

    statuses: dict[str, dict[str, Any]] = {}
    all_markers: list[dict[str, Any]] = []
    stop_reason: str | None = None

    for number, batch in enumerate(plan, start=1):
        if stop_reason is not None:
            break
        yield {"type": "searching", "call": number, "calls": len(plan),
               "tiles": [t.label for t in batch]}
        fetched: list[tuple[Tile, bytes, str]] = []
        for tile in batch:
            image = await fetch(tile)
            if image is None:
                event: dict[str, Any] = {
                    "type": "tile", "tile": tile.label, "status": STATUS_NO_IMAGERY,
                    "note": "Esri World Imagery did not return this tile.", "markers": [],
                }
                statuses[tile.label] = event
                yield event
            else:
                fetched.append((tile, image[0], image[1]))
        if not fetched:
            continue
        try:
            turn = await ask(build_content(query, fetched))
        except (PlanLimitError, ClaudeCodeUnavailable) as exc:
            stop_reason = str(exc)
            break
        except TurnFailed as exc:
            for tile, _, _ in fetched:
                event = {"type": "tile", "tile": tile.label, "status": STATUS_FAILED,
                         "note": str(exc), "markers": []}
                statuses[tile.label] = event
                yield event
            continue
        results = parse_answer(turn.text, [t for t, _, _ in fetched], query)
        for tile, _, _ in fetched:
            event = _tile_event(results[tile.label], query)
            statuses[tile.label] = event
            all_markers.extend(event["markers"])
            yield event

    for tile in tiles:
        if tile.label not in statuses:
            statuses[tile.label] = {"type": "tile", "tile": tile.label,
                                    "status": STATUS_NOT_SEARCHED,
                                    "note": "Not searched: the search stopped first.",
                                    "markers": []}
    searched = sum(1 for s in statuses.values() if s["status"] == STATUS_SEARCHED)
    unread = sum(1 for s in statuses.values()
                 if s["status"] in (STATUS_UNREADABLE, STATUS_FAILED, STATUS_NO_IMAGERY))
    all_markers.sort(key=lambda m: -m["confidence"])
    yield {
        "type": "done",
        "query": clean_query(query),
        "zoom": tiles[0].z if tiles else DEFAULT_ZOOM,
        "total": len(tiles),
        "searched": searched,
        "stopped": stop_reason is not None,
        "markers": all_markers,
        "tiles": [
            {**t.as_dict(), "status": statuses[t.label]["status"],
             "note": statuses[t.label]["note"]}
            for t in tiles
        ],
        "message": summary_sentence(query, searched, len(tiles), len(all_markers),
                                    stop_reason, unread),
        "model": model,
        "attribution": ATTRIBUTION,
    }
