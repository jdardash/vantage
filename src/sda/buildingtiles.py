"""Building footprints from OpenFreeMap's vector tiles, for when Overpass does not answer.

The public Overpass servers answer 429 or 504 for hours at a time, and the city
view then stood empty. OpenFreeMap serves the whole planet as Mapbox vector tiles
(OpenMapTiles schema) from a CDN with no key and no request limit, and its
``building`` layer at zoom 14 carries every footprint with a ``render_height``.
A box of the city view is two tiles a side there near the equator and three
north to south from about 37 degrees; ``fetch`` refuses past sixteen.

What the tiles do not carry: names, the kind of building, the count of levels
and the OpenStreetMap id; holes (courtyards) are not read. Each tile also
draws the footprints of a strip around itself (64 units of 4,096 on
2026-11-30), so a building on a shared edge is in both tiles. It is kept from
the one tile its middle is in, where it is whole unless it runs further than
that strip into both; such a building arrives as two pieces that overlap. So
this is the second source, not the first: ``sda.buildings`` asks it when
Overpass gave nothing and keeps its answer for minutes, not a day.

Only tile numbers are sent (which two-kilometre square the map is over), with
the caller's ``vantage/`` User-Agent; the page's own place names already come
from the same host. The address of the tiles is read from OpenFreeMap's TileJSON
and must stay on its host. A tile is foreign bytes: it is taken as sent and
never more than ``MAX_TILE_BYTES`` of it is held, packed or unpacked; every
length is checked before it is followed; and one tile that does not read
means no answer for the whole box (``fetch`` gives None), never an exception
and never half a city.

The reader is this project's own (the vector tile format is short), written
after the one in ``static/js/placelabels.js``.
"""

from __future__ import annotations

import asyncio
import gzip
import io
import json
import math
import re
import struct
import time
import zlib
from collections.abc import Iterator
from typing import Any
from urllib.parse import urlsplit

import httpx

from sda import hostthrottle

TILEJSON_URL = "https://tiles.openfreemap.org/planet"
HOST = "tiles.openfreemap.org"
ZOOM = 14
LAYER = "building"
GAP_S = 0.05
TIMEOUT_S = 8.0
CONNECT_S = 4.0
TEMPLATE_TTL_S = 3600.0
MAX_TILE_BYTES = 6_000_000
MAX_JSON_BYTES = 200_000
MAX_TILES = 16
MAX_ROWS = 60_000  # held for one box before the caller's limit; the densest tile seen had 6,690
MAX_LAT = 85.0511
STRIP = 64 / 4096  # how far past its own edge a tile draws, as a part of a tile
DEFAULT_HEIGHT_M = 5.0  # what OpenMapTiles itself draws an untagged building at

ATTRIBUTION = (
    "Buildings: OpenFreeMap (c) OpenMapTiles, data from OpenStreetMap contributors (ODbL)"
)

_POLYGON = 3
_ADDRESS = re.compile(r"https://tiles\.openfreemap\.org/[A-Za-z0-9_\-./{}]+")
_template: tuple[float, str] | None = None


def reset() -> None:
    """Forget the tiles' address (tests)."""
    global _template
    _template = None


# ---------------------------------------------------------------- protobuf


class _Reader:
    """Varints and fields of one protobuf message inside ``data[pos:end]``."""

    __slots__ = ("data", "end", "pos")

    def __init__(self, data: bytes, pos: int, end: int) -> None:
        if not 0 <= pos <= end <= len(data):
            raise ValueError("message outside the tile")
        self.data = data
        self.pos = pos
        self.end = end

    def varint(self) -> int:
        out = 0
        shift = 0
        while True:
            if self.pos >= self.end:
                raise ValueError("number cut short")
            byte = self.data[self.pos]
            self.pos += 1
            out |= (byte & 0x7F) << shift
            if byte < 0x80:
                return out
            shift += 7
            if shift > 63:
                raise ValueError("number too long")

    def fields(self) -> Iterator[tuple[int, int, int, int]]:
        """(field, wire type, value or start, end) for each field in turn.

        A varint field gives its value and 0; a length-delimited, 64-bit or
        32-bit field gives the span of its bytes.
        """
        while self.pos < self.end:
            tag = self.varint()
            field, wire = tag >> 3, tag & 7
            if wire == 0:
                yield field, wire, self.varint(), 0
                continue
            if wire == 2:
                size = self.varint()
            elif wire == 1:
                size = 8
            elif wire == 5:
                size = 4
            else:
                raise ValueError("wire type not in a vector tile")
            start = self.pos
            if size > self.end - start:
                raise ValueError("field longer than its message")
            self.pos = start + size
            yield field, wire, start, start + size


def _zigzag(n: int) -> int:
    return (n >> 1) ^ -(n & 1)


def _packed(data: bytes, start: int, end: int) -> list[int]:
    reader = _Reader(data, start, end)
    out: list[int] = []
    while reader.pos < reader.end:
        out.append(reader.varint())
    return out


def _value(data: bytes, start: int, end: int) -> Any:
    """One value of a layer's table: text, a number, or True and False."""
    out: Any = None
    for field, wire, a, b in _Reader(data, start, end).fields():
        if field == 1 and wire == 2:
            out = data[a:b].decode("utf-8", "replace")
        elif field == 2 and wire == 5:
            out = struct.unpack("<f", data[a:b])[0]
        elif field == 3 and wire == 1:
            out = struct.unpack("<d", data[a:b])[0]
        elif field == 4 and wire == 0:
            out = a - (1 << 64) if a >= 1 << 63 else a
        elif field == 5 and wire == 0:
            out = a
        elif field == 6 and wire == 0:
            out = _zigzag(a)
        elif field == 7 and wire == 0:
            out = bool(a)
    return out


# ---------------------------------------------------------------- geometry


def _rings(geometry: list[int]) -> list[list[tuple[int, int]]]:
    """The closed rings of a polygon feature, in tile units, in the order sent."""
    rings: list[list[tuple[int, int]]] = []
    ring: list[tuple[int, int]] = []
    x = y = 0
    i = 0
    n = len(geometry)
    while i < n:
        head = geometry[i]
        i += 1
        command, count = head & 7, head >> 3
        if command == 7:  # close the ring
            if len(ring) >= 3:
                ring.append(ring[0])
                rings.append(ring)
            ring = []
            continue
        if command not in (1, 2) or count > (n - i) // 2:
            raise ValueError("drawing command not in a vector tile")
        for _ in range(count):
            x += _zigzag(geometry[i])
            y += _zigzag(geometry[i + 1])
            i += 2
            if command == 1:
                ring = [(x, y)]
            else:
                ring.append((x, y))
    return rings


def _signed_area(ring: list[tuple[int, int]]) -> float:
    return sum(a[0] * b[1] - b[0] * a[1] for a, b in zip(ring, ring[1:], strict=False)) / 2


def _outer_rings(rings: list[list[tuple[int, int]]]) -> list[list[tuple[int, int]]]:
    """Rings that are outlines, not holes: those wound the way the first one is."""
    outer: list[list[tuple[int, int]]] = []
    sign = 0.0
    for ring in rings:
        area = _signed_area(ring)
        if area == 0:
            continue
        if sign == 0:
            sign = area
        if (area > 0) == (sign > 0):
            outer.append(ring)
    return outer


def lon_lat(z: int, tx: int, ty: int, extent: int, px: float, py: float) -> list[float]:
    """A point of tile (z, tx, ty), in tile units from its north-west corner, as [lon, lat]."""
    n = 1 << z
    lon = (tx + px / extent) / n * 360.0 - 180.0
    lat = math.degrees(math.atan(math.sinh(math.pi * (1.0 - 2.0 * (ty + py / extent) / n))))
    return [round(lon, 7), round(lat, 7)]


def _height(props: dict[str, Any]) -> tuple[float, str]:
    raw = props.get("render_height")
    if isinstance(raw, int | float) and not isinstance(raw, bool):
        value = float(raw)
        if math.isfinite(value) and 0 < value < 1000:
            return value, "tiles"
    return DEFAULT_HEIGHT_M, "default"


def _touches(ring: list[list[float]], box: tuple[float, float, float, float]) -> bool:
    south, west, north, east = box
    lons = [p[0] for p in ring]
    lats = [p[1] for p in ring]
    return max(lons) >= west and min(lons) <= east and max(lats) >= south and min(lats) <= north


# ---------------------------------------------------------------- one tile


def _unpack(data: bytes, cap: int) -> bytes:
    """``data`` out of its gzip wrapping if it has one; ValueError past ``cap`` bytes."""
    if data[:2] == b"\x1f\x8b":
        try:
            with gzip.GzipFile(fileobj=io.BytesIO(data)) as packed:
                data = packed.read(cap + 1)
        except (OSError, EOFError, zlib.error) as err:
            raise ValueError("answer does not unpack") from err
    if len(data) > cap:
        raise ValueError("answer too large")
    return data


Box = tuple[float, float, float, float]


def parse_tile(
    data: bytes, z: int, tx: int, ty: int, box: Box | None = None, room: int = MAX_ROWS
) -> list[dict[str, Any]]:
    """The ``building`` layer of one tile as rows in the shape ``sda.buildings`` gives.

    Only footprints whose middle is in this tile (see the module's notes), and
    with ``box`` only those touching it; reading stops at ``room`` rows.

    ``height_from`` is "tiles" where the tile gave a height (OpenMapTiles sets
    it from the height tag, else from the levels, else 5 m, and does not say
    which), "default" where it gave none. Outlines the tiles mark ``hide_3d``
    (a building drawn by its parts) are left out, as their own style does.
    Raises ValueError for bytes that are not a vector tile.
    """
    data = _unpack(data, MAX_TILE_BYTES)
    rows: list[dict[str, Any]] = []
    for field, wire, a, b in _Reader(data, 0, len(data)).fields():
        if field == 3 and wire == 2 and len(rows) < room:
            rows.extend(_layer_rows(data, a, b, z, tx, ty, box, room - len(rows)))
    return rows


def _layer_rows(
    data: bytes, start: int, end: int, z: int, tx: int, ty: int, box: Box | None, room: int
) -> list[dict[str, Any]]:
    name = ""
    extent = 4096
    features: list[tuple[int, int]] = []
    keys: list[tuple[int, int]] = []
    values: list[tuple[int, int]] = []
    for field, wire, a, b in _Reader(data, start, end).fields():
        if field == 1 and wire == 2:
            name = data[a:b].decode("utf-8", "replace")
        elif field == 2 and wire == 2:
            features.append((a, b))
        elif field == 3 and wire == 2:
            keys.append((a, b))
        elif field == 4 and wire == 2:
            values.append((a, b))
        elif field == 5 and wire == 0:
            extent = a
    if name != LAYER or not 0 < extent <= 65536:
        return []
    key_names = [data[a:b].decode("utf-8", "replace") for a, b in keys]
    table = [_value(data, a, b) for a, b in values]
    rows: list[dict[str, Any]] = []
    for index, (a, b) in enumerate(features):
        if len(rows) >= room:
            break
        kind = 0
        tags: list[int] = []
        geometry: list[int] = []
        for field, wire, c, d in _Reader(data, a, b).fields():
            if field == 2 and wire == 2:
                tags = _packed(data, c, d)
            elif field == 3 and wire == 0:
                kind = c
            elif field == 4 and wire == 2:
                geometry = _packed(data, c, d)
        if kind != _POLYGON:
            continue
        props: dict[str, Any] = {}
        for k, v in zip(tags[0::2], tags[1::2], strict=False):
            if k < len(key_names) and v < len(table):
                props[key_names[k]] = table[v]
        if props.get("hide_3d") is True:
            continue
        height, source = _height(props)
        reach = 8 * extent  # a tile's own drawing stays near it: further out is not a footprint
        for part, ring in enumerate(_outer_rings(_rings(geometry))):
            if any(abs(px) > reach or abs(py) > reach for px, py in ring):
                continue
            mid_x = (min(px for px, _ in ring) + max(px for px, _ in ring)) / 2
            mid_y = (min(py for _, py in ring) + max(py for _, py in ring)) / 2
            if not (0 <= mid_x < extent and 0 <= mid_y < extent):
                continue  # its middle is in the next tile, which has it whole
            placed = [lon_lat(z, tx, ty, extent, px, py) for px, py in ring]
            if box is not None and not _touches(placed, box):
                continue
            rows.append({
                "id": f"tile/{z}/{tx}/{ty}/{index}.{part}",
                "name": "",
                "kind": "building",
                "height_m": round(height, 2),
                "height_from": source,
                "levels": None,
                "ring": placed,
            })
            if len(rows) >= room:
                break
    return rows


# ---------------------------------------------------------------- which tiles


def _tile_xy(lon: float, lat: float, z: int) -> tuple[float, float]:
    """Where a point is, in tiles and parts of a tile, from the top left of the map."""
    n = 1 << z
    lat = max(-MAX_LAT, min(MAX_LAT, lat))
    x = (lon + 180.0) / 360.0 * n
    y = (1.0 - math.asinh(math.tan(math.radians(lat))) / math.pi) / 2.0 * n
    return x, y


def tile_of(lon: float, lat: float, z: int = ZOOM) -> tuple[int, int]:
    """The tile a point is in."""
    n = 1 << z
    x, y = _tile_xy(lon, lat, z)
    return max(0, min(n - 1, int(math.floor(x)))), max(0, min(n - 1, int(math.floor(y))))


def tiles_for(box: tuple[float, float, float, float], z: int = ZOOM) -> list[tuple[int, int]]:
    """Every tile that may own a building touching a (south, west, north, east) box.

    West to east, north to south. That is each tile the box touches, and the next
    one over wherever the box comes within the strip (``STRIP`` of a tile) of a
    shared edge: a building there can touch the box with its middle next door, and
    only the tile its middle is in keeps it.
    """
    south, west, north, east = box
    n = 1 << z
    fx0, fy0 = _tile_xy(west, north, z)
    fx1, fy1 = _tile_xy(east, south, z)
    x0 = max(0, min(n - 1, int(math.floor(fx0 - STRIP))))
    y0 = max(0, min(n - 1, int(math.floor(fy0 - STRIP))))
    x1 = max(0, min(n - 1, int(math.floor(fx1 + STRIP))))
    y1 = max(0, min(n - 1, int(math.floor(fy1 + STRIP))))
    return [(x, y) for y in range(y0, y1 + 1) for x in range(x0, x1 + 1)]


# ---------------------------------------------------------------- fetching


def _usable_template(raw: Any) -> str | None:
    """A tiles address from the TileJSON, only if it is https on OpenFreeMap's own host."""
    if not isinstance(raw, str) or len(raw) > 300 or not _ADDRESS.fullmatch(raw):
        return None  # also any space, tab or other character an address has no use for
    parts = urlsplit(raw)
    if parts.scheme != "https" or parts.netloc != HOST or parts.query or parts.fragment:
        return None
    if any(raw.count(mark) != 1 for mark in ("{z}", "{x}", "{y}")):
        return None
    return raw


async def _get(client: httpx.AsyncClient, url: str, cap: int) -> tuple[int, bytes]:
    """(status, the body as it was sent), with never more than ``cap`` bytes held.

    The body is not unpacked here: httpx would inflate a gzip answer in full
    before anyone could count it, and 58 kB on the wire can be 60 MB. Status 0
    stands for no answer, an address httpx will not ask for, or a body past the cap.
    """
    try:
        async with client.stream("GET", url) as resp:
            if resp.status_code != 200:
                return resp.status_code, b""
            body = bytearray()
            async for chunk in resp.aiter_raw():
                body += chunk
                if len(body) > cap:
                    return 0, b""
            return 200, bytes(body)
    except (httpx.HTTPError, httpx.InvalidURL):
        return 0, b""


async def _tiles_address(client: httpx.AsyncClient) -> str | None:
    global _template
    now = time.monotonic()
    if _template is not None and now - _template[0] < TEMPLATE_TTL_S:
        return _template[1]
    await hostthrottle.wait_turn(HOST, GAP_S)
    status, body = await _get(client, TILEJSON_URL, MAX_JSON_BYTES)
    if status != 200:
        return None
    try:
        described = json.loads(_unpack(body, MAX_JSON_BYTES))
    except (ValueError, RecursionError):
        return None
    listed = described.get("tiles") if isinstance(described, dict) else None
    found = _usable_template(listed[0]) if isinstance(listed, list) and listed else None
    if found is not None:
        _template = (now, found)
    return found


async def _tile(client: httpx.AsyncClient, address: str, z: int, x: int, y: int) -> bytes | int:
    """The tile's bytes (empty where OpenFreeMap has nothing), or the status that refused it."""
    await hostthrottle.wait_turn(HOST, GAP_S)
    url = address.replace("{z}", str(z)).replace("{x}", str(x)).replace("{y}", str(y))
    status, body = await _get(client, url, MAX_TILE_BYTES)
    if status == 204:
        return b""
    return body if status == 200 else status


async def fetch(
    box: tuple[float, float, float, float], limit: int, user_agent: str
) -> tuple[list[dict[str, Any]], bool] | None:
    """(buildings touching the box, cut to ``limit``?) or None when the tiles did not come.

    Past ``limit`` the tallest are kept, and among equals the nearest the middle of
    the box: the skyline first, then the streets the camera is over.
    """
    global _template
    wanted = tiles_for(box)
    if not wanted or len(wanted) > MAX_TILES:
        return None
    async with httpx.AsyncClient(
        timeout=httpx.Timeout(TIMEOUT_S, connect=CONNECT_S),
        headers={"User-Agent": user_agent, "Accept-Encoding": "gzip"},
    ) as client:
        for attempt in (0, 1):
            address = await _tiles_address(client)
            if address is None:
                return None
            rows: list[dict[str, Any]] = []
            moved = False
            for x, y in wanted:
                got = await _tile(client, address, ZOOM, x, y)
                if isinstance(got, int):
                    # The planet is rebuilt weekly under a new address; the old one goes 404.
                    moved = got == 404
                    break
                try:
                    # A dense tile takes a tenth of a second to read: off the event loop.
                    if got and len(rows) < MAX_ROWS:
                        rows.extend(await asyncio.to_thread(
                            parse_tile, got, ZOOM, x, y, box, MAX_ROWS - len(rows)))
                except (ValueError, struct.error, IndexError, OverflowError, MemoryError):
                    return None
            else:
                if len(rows) <= limit:
                    return rows, len(rows) >= MAX_ROWS
                mid_lat, mid_lon = (box[0] + box[2]) / 2, (box[1] + box[3]) / 2
                rows.sort(key=lambda row: (
                    -row["height_m"],
                    abs(row["ring"][0][1] - mid_lat) + abs(row["ring"][0][0] - mid_lon)))
                return rows[:limit], True
            if not (moved and attempt == 0):
                return None
            _template = None
    return None
