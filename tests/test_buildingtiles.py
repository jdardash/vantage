"""Buildings from OpenFreeMap's vector tiles (sda.buildingtiles), offline.

Tiles are written here by a small encoder, field by field, so each test says
what is in the tile it reads. The corner of tile 14/4824/6158 was read off a
real tile of midtown Manhattan on 2026-11-30.
"""

from __future__ import annotations

import asyncio
import gzip
import json
import random
import struct

import httpx
import pytest

from sda import buildingtiles as bt
from sda import hostthrottle

# ---------------------------------------------------------------- a tile encoder


def varint(n: int) -> bytes:
    out = bytearray()
    while True:
        byte = n & 0x7F
        n >>= 7
        out.append(byte | (0x80 if n else 0))
        if not n:
            return bytes(out)


def field(number: int, wire: int, body: bytes | int) -> bytes:
    head = varint(number << 3 | wire)
    if wire == 0:
        assert isinstance(body, int)
        return head + varint(body)
    assert isinstance(body, bytes)
    return head + (varint(len(body)) if wire == 2 else b"") + body


def zig(n: int) -> int:
    return (n << 1) ^ (n >> 63)


def polygon(*rings: list[tuple[int, int]]) -> list[int]:
    """Drawing commands for rings given as corners in tile units (not closed)."""
    out: list[int] = []
    x = y = 0
    for ring in rings:
        out.append(1 << 3 | 1)
        out += [zig(ring[0][0] - x), zig(ring[0][1] - y)]
        x, y = ring[0]
        out.append((len(ring) - 1) << 3 | 2)
        for px, py in ring[1:]:
            out += [zig(px - x), zig(py - y)]
            x, y = px, py
        out.append(1 << 3 | 7)
    return out


def value(v: object) -> bytes:
    if isinstance(v, bool):
        return field(7, 0, int(v))
    if isinstance(v, str):
        return field(1, 2, v.encode())
    if isinstance(v, float):
        return field(3, 1, struct.pack("<d", v))
    if isinstance(v, tuple):  # ("float", 12.5), ("sint", -3), ("uint", 7)
        kind, n = v
        if kind == "float":
            return field(2, 5, struct.pack("<f", n))
        return field(6, 0, zig(n)) if kind == "sint" else field(5, 0, n)
    assert isinstance(v, int)
    return field(4, 0, v & (1 << 64) - 1)


def layer(name: str, features: list[tuple[int, dict, list[int]]], extent: int = 4096) -> bytes:
    keys: list[str] = []
    values: list[object] = []
    body = field(1, 2, name.encode())
    for kind, props, geometry in features:
        tags: list[int] = []
        for k, v in props.items():
            if k not in keys:
                keys.append(k)
            values.append(v)
            tags += [keys.index(k), len(values) - 1]
        feat = field(2, 2, b"".join(varint(t) for t in tags)) + field(3, 0, kind)
        feat += field(4, 2, b"".join(varint(g) for g in geometry))
        body += field(2, 2, feat)
    body += b"".join(field(3, 2, k.encode()) for k in keys)
    body += b"".join(field(4, 2, value(v)) for v in values)
    return field(3, 2, body + field(5, 0, extent) + field(15, 0, 2))


SQUARE = [(0, 0), (1024, 0), (1024, 1024), (0, 1024)]            # wound as an outline is
HOLE = [(256, 256), (256, 512), (512, 512), (512, 256)]          # the other way round
SECOND = [(2048, 2048), (3072, 2048), (3072, 3072), (2048, 3072)]
SQUARE_SMALL = [(0, 0), (10, 0), (10, 10), (0, 10)]


def tile(*features: tuple[int, dict, list[int]], extent: int = 4096) -> bytes:
    roads = layer("transportation", [(2, {"class": "path"}, polygon(SQUARE)[:-1])])
    return roads + layer("building", list(features), extent) + layer("place", [])


# ---------------------------------------------------------------- reading a tile


def test_a_footprint_comes_out_as_a_closed_ring_in_degrees():
    rows = bt.parse_tile(tile((3, {"render_height": 42}, polygon(SQUARE))), 14, 4824, 6158)
    assert len(rows) == 1
    row = rows[0]
    assert row["id"] == "tile/14/4824/6158/0.0"
    assert (row["name"], row["kind"], row["levels"]) == ("", "building", None)
    assert (row["height_m"], row["height_from"]) == (42.0, "tiles")
    ring = row["ring"]
    assert len(ring) == 5 and ring[0] == ring[-1] == [-74.0039062, 40.747257]
    # A quarter of the tile east, then the same south: longitude grows, latitude falls.
    assert ring[1] == [pytest.approx(-74.0039062 + 360 / 16384 / 4, abs=1e-6), 40.747257]
    assert ring[2][1] < ring[1][1] and ring[3][0] == ring[0][0]


def test_holes_are_left_out_and_each_outline_of_a_feature_is_a_row():
    rows = bt.parse_tile(tile((3, {"render_height": 9}, polygon(SQUARE, HOLE, SECOND))), 14, 1, 1)
    assert [r["id"] for r in rows] == ["tile/14/1/1/0.0", "tile/14/1/1/0.1"]
    assert [len(r["ring"]) for r in rows] == [5, 5]
    # A tile wound the other way throughout (an older writer) still gives its outlines.
    flipped = [list(reversed(r)) for r in (SQUARE, HOLE, SECOND)]
    assert len(bt.parse_tile(tile((3, {}, polygon(*flipped))), 14, 1, 1)) == 2


@pytest.mark.parametrize(("given", "height", "said"), [
    (12.5, 12.5, "tiles"), (("float", 7.5), 7.5, "tiles"), (("uint", 30), 30.0, "tiles"),
    (("sint", 18), 18.0, "tiles"), (("sint", -4), 5.0, "default"), (0, 5.0, "default"),
    (5000, 5.0, "default"), ("tall", 5.0, "default"), (True, 5.0, "default"),
    (float("nan"), 5.0, "default"), (None, 5.0, "default"),
])
def test_the_height_is_the_tiles_or_five_metres(given, height, said):
    props = {} if given is None else {"render_height": given}
    row = bt.parse_tile(tile((3, props, polygon(SQUARE))), 14, 1, 1)[0]
    assert (row["height_m"], row["height_from"]) == (height, said)


def test_only_polygons_of_the_building_layer_that_are_meant_to_stand():
    rows = bt.parse_tile(tile(
        (3, {"render_height": 10, "hide_3d": True}, polygon(SQUARE)),    # drawn by its parts
        (2, {"render_height": 10}, polygon(SQUARE)[:-1]),                  # a line
        (3, {"render_height": 11, "hide_3d": False}, polygon(SECOND)),
        (3, {"render_height": 12}, polygon([(0, 0), (9, 9)])),             # two corners
    ), 14, 1, 1)
    assert [(r["id"], r["height_m"]) for r in rows] == [("tile/14/1/1/2.0", 11.0)]
    assert bt.parse_tile(layer("transportation", [(3, {}, polygon(SQUARE))]), 14, 1, 1) == []
    assert bt.parse_tile(b"", 14, 1, 1) == []


def test_the_tiles_own_scale_is_used_and_packed_tiles_are_read():
    half = [(x // 2, y // 2) for x, y in SQUARE]
    a = bt.parse_tile(tile((3, {}, polygon(SQUARE))), 14, 9, 9)[0]["ring"]
    packed = gzip.compress(tile((3, {}, polygon(half)), extent=2048))
    b = bt.parse_tile(packed, 14, 9, 9)[0]["ring"]
    assert a == b


def test_a_footprint_drawn_far_outside_its_tile_is_not_one():
    far = [(10**12, 0), (10**12 + 9, 0), (10**12 + 9, 9), (10**12, 9)]
    rows = bt.parse_tile(tile((3, {}, polygon(far)), (3, {}, polygon(SECOND))), 14, 1, 1)
    assert [r["id"] for r in rows] == ["tile/14/1/1/1.0"]


def test_bytes_that_are_not_a_tile_are_refused_and_nothing_else_is_raised():
    good = tile((3, {"render_height": 20, "hide_3d": False}, polygon(SQUARE, HOLE, SECOND)))
    with pytest.raises(ValueError):
        bt.parse_tile(good[:-3], 14, 1, 1)
    with pytest.raises(ValueError):
        bt.parse_tile(b"\x1f\x8b not gzip at all", 14, 1, 1)
    with pytest.raises(ValueError):
        bt.parse_tile(gzip.compress(good)[:-9], 14, 1, 1)
    with pytest.raises(ValueError):
        overlong = field(1, 2, b"building") + b"\x12\xff\xff\xff\xff\x0f"   # a feature 4 GB long
        bt.parse_tile(field(3, 2, overlong), 14, 1, 1)
    rng = random.Random(20261130)
    for _ in range(400):
        bad = bytearray(good)
        for _ in range(rng.randint(1, 6)):
            bad[rng.randrange(len(bad))] = rng.randrange(256)
        try:
            for row in bt.parse_tile(bytes(bad), 14, 1, 1):
                assert all(-181 < lon < 181 and -91 < lat < 91 for lon, lat in row["ring"])
        except ValueError:
            pass


# ---------------------------------------------------------------- which tiles


def test_tile_numbers_and_corners_agree():
    assert bt.tile_of(-73.9857, 40.7484) == (4824, 6157)          # the Empire State Building
    assert bt.tile_of(-74.0039, 40.7472) == (4824, 6158)
    assert bt.lon_lat(14, 4824, 6158, 4096, 0, 0) == [-74.0039062, 40.747257]
    assert bt.lon_lat(14, 4824, 6158, 4096, 4096, 4096) == [-73.9819336, 40.7306085]
    assert bt.tile_of(0.0, 0.0) == (8192, 8192)
    assert bt.tile_of(-180.0, 89.9) == (0, 0) and bt.tile_of(180.0, -89.9) == (16383, 16383)


def test_a_box_names_every_tile_it_touches():
    assert bt.tiles_for((40.74, -73.99, 40.745, -73.985)) == [(4824, 6158)]
    assert bt.tiles_for((40.74, -74.01, 40.75, -73.99)) == [
        (4823, 6157), (4824, 6157), (4823, 6158), (4824, 6158)]
    # Far north a tile is a sliver of latitude: the count is what fetch() refuses on.
    assert len(bt.tiles_for((84.0, 10.0, 84.02, 10.02))) > 9
    # Within the strip of a shared edge the next tile is named too, and only on that side.
    top = bt.lon_lat(14, 4824, 6158, 4096, 3900, 120)
    low = bt.lon_lat(14, 4824, 6158, 4096, 4080, 400)
    assert bt.tiles_for((low[1], top[0], top[1], low[0])) == [(4824, 6158), (4825, 6158)]
    low = bt.lon_lat(14, 4824, 6158, 4096, 4000, 400)
    assert bt.tiles_for((low[1], top[0], top[1], low[0])) == [(4824, 6158)]
    assert bt.tiles_for((-85.2, -180.0, 85.2, -179.99), 2) == [(0, y) for y in range(4)]


# ---------------------------------------------------------------- fetching

ADDRESS = "https://tiles.openfreemap.org/planet/20261122_124456_pt/{z}/{x}/{y}.pbf"
BOX = (40.74, -74.01, 40.75, -73.99)


class Wire(httpx.AsyncByteStream):
    """A body that arrives in pieces, as one does from a socket."""

    def __init__(self, sent: bytes) -> None:
        self.sent = sent

    async def __aiter__(self):
        for start in range(0, len(self.sent), 65536):
            yield self.sent[start:start + 65536]


class Packed:
    """An answer sent with Content-Encoding: gzip, as OpenFreeMap sends its tiles."""

    def __init__(self, plain: bytes) -> None:
        self.sent = gzip.compress(plain)


@pytest.fixture
def web(monkeypatch):
    """What OpenFreeMap answers, by URL; every URL asked is kept."""
    answers: dict[str, object] = {bt.TILEJSON_URL: {"tiles": [ADDRESS]}}
    asked: list[str] = []

    real = httpx.AsyncClient

    def answer_for(request: httpx.Request) -> httpx.Response:
        address = str(request.url)
        asked.append(address)
        assert request.headers["Accept-Encoding"] == "gzip"
        answer = answers.get(address, 404)
        if isinstance(answer, Exception):
            raise answer
        if isinstance(answer, int):
            return httpx.Response(answer, stream=Wire(b""))
        if isinstance(answer, Packed):
            return httpx.Response(
                200, stream=Wire(answer.sent), headers={"Content-Encoding": "gzip"})
        if not isinstance(answer, bytes):
            answer = json.dumps(answer).encode()
        return httpx.Response(200, stream=Wire(answer))

    def client(**kw) -> httpx.AsyncClient:
        """httpx's own client over a transport that never opens a socket."""
        assert kw["headers"]["User-Agent"] == "vantage/0.2 (test)"
        return real(transport=httpx.MockTransport(answer_for), **kw)

    async def no_wait(host, gap=1.0):
        assert host == "tiles.openfreemap.org"

    monkeypatch.setattr(bt.httpx, "AsyncClient", client)
    monkeypatch.setattr(hostthrottle, "wait_turn", no_wait)
    bt.reset()
    yield answers, asked
    bt.reset()


def url(x: int, y: int, address: str = ADDRESS) -> str:
    return address.replace("{z}", "14").replace("{x}", str(x)).replace("{y}", str(y))


def fill(answers: dict, address: str = ADDRESS) -> None:
    for n, (x, y) in enumerate(bt.tiles_for(BOX)):
        answers[url(x, y, address)] = tile(
            (3, {"render_height": 10 + n}, polygon(SQUARE)),
            (3, {"render_height": 100 + n}, polygon(SECOND)))


def get(limit: int = 3000, box: tuple = BOX):
    return asyncio.run(bt.fetch(box, limit, "vantage/0.2 (test)"))


def test_every_tile_of_the_box_is_read_and_the_address_asked_for_once(web):
    answers, asked = web
    fill(answers)
    rows, cut = get()
    assert cut is False and len({r["id"] for r in rows}) == len(rows)
    assert asked == [bt.TILEJSON_URL] + [url(x, y) for x, y in bt.tiles_for(BOX)]
    get()
    assert asked.count(bt.TILEJSON_URL) == 1 and len(asked) == 9


def test_only_buildings_touching_the_box_come_back(web):
    answers, _ = web
    fill(answers)
    everything = {r["id"] for r in get()[0]}
    # The box reaches only a little way into each tile: footprints further in are not in it.
    assert everything and len(everything) < 8
    south, west, north, east = BOX
    for row in get()[0]:
        lons = [p[0] for p in row["ring"]]
        lats = [p[1] for p in row["ring"]]
        assert max(lons) >= west and min(lons) <= east
        assert max(lats) >= south and min(lats) <= north


def test_past_the_limit_the_tallest_are_kept(web):
    answers, _ = web
    wide = (40.7306, -74.0259, 40.7639, -73.9820)   # all of four tiles
    for n, (x, y) in enumerate(bt.tiles_for(wide)):
        answers[url(x, y)] = tile((3, {"render_height": 10 + n}, polygon(SQUARE)),
                                  (3, {"render_height": 100 + n}, polygon(SECOND)))
    rows, cut = get(limit=3, box=wide)
    assert cut is True and len(rows) == 3 and min(r["height_m"] for r in rows) >= 101
    # Of footprints equally tall, the ones nearest the middle of the box are kept.
    for x, y in bt.tiles_for(wide):
        answers[url(x, y)] = tile((3, {}, polygon(SQUARE)), (3, {}, polygon(SECOND)))
    mid = ((wide[0] + wide[2]) / 2, (wide[1] + wide[3]) / 2)

    def off(row: dict) -> float:
        return abs(row["ring"][0][1] - mid[0]) + abs(row["ring"][0][0] - mid[1])

    everything = sorted(off(r) for r in get(box=wide)[0])
    assert sorted(off(r) for r in get(limit=3, box=wide)[0]) == everything[:3]


def test_an_empty_tile_is_no_buildings_and_a_missing_one_is_no_answer(web):
    answers, _ = web
    fill(answers)
    first = url(*bt.tiles_for(BOX)[0])
    answers[first] = 204
    assert get() is not None
    answers[first] = b""
    assert get() is not None
    too_big = b"x" * (bt.MAX_TILE_BYTES + 1)
    for bad in (500, httpx.ConnectTimeout("slow"), b"\x1a\xff\xff\xff\x7f", too_big):
        answers[first] = bad
        assert get() is None


def test_a_planet_rebuilt_under_a_new_address_is_followed_once(web):
    answers, asked = web
    fill(answers)
    assert get() is not None
    newer = ADDRESS.replace("20261122_124456", "20261129_130000")
    for key in [k for k in answers if k != bt.TILEJSON_URL]:
        del answers[key]                      # the old week now answers 404
    fill(answers, newer)
    answers[bt.TILEJSON_URL] = {"tiles": [newer]}
    del asked[:]
    assert get() is not None
    assert asked.count(bt.TILEJSON_URL) == 1 and asked[-1].startswith(newer.split("{")[0])
    # Gone for good: one more look at the address, then no answer rather than a loop.
    for key in [k for k in answers if k != bt.TILEJSON_URL]:
        del answers[key]
    del asked[:]
    assert get() is None and asked.count(bt.TILEJSON_URL) == 1 and len(asked) == 3


@pytest.mark.parametrize("listed", [
    "http://tiles.openfreemap.org/planet/v/{z}/{x}/{y}.pbf",
    "https://tiles.example.org/planet/v/{z}/{x}/{y}.pbf",
    "https://tiles.openfreemap.org@evil.example/{z}/{x}/{y}.pbf",
    "https://tiles.openfreemap.org/planet/v/{z}/{x}/{y}.pbf?to=elsewhere",
    "https://tiles.openfreemap.org/planet/v/{z}/{x}.pbf",
    "https://tiles.openfreemap.org/planet/v/{z}/{z}/{x}/{y}.pbf",
    "https://tiles.openfree\tmap.org/planet/v/{z}/{x}/{y}.pbf",       # urlsplit drops the tab
    "https://tiles.openfreemap.org/planet/v/{z}/{x}/{y}.pbf\n",
    "https://tiles.openfreemap.org/planet/v 1/{z}/{x}/{y}.pbf",
    "https://tiles.openfreemap.org:8443/planet/v/{z}/{x}/{y}.pbf",
    "https://tiles.openfreemap.org/planet/v/{z}/{x}/{y}.pbf#part",
    None, 7, "x" * 400,
])
def test_an_address_off_openfreemaps_own_host_is_not_followed(web, listed):
    answers, asked = web
    answers[bt.TILEJSON_URL] = {"tiles": [listed]}
    assert get() is None and asked == [bt.TILEJSON_URL]


@pytest.mark.parametrize("answer", [
    503, [1, 2], {"tiles": []}, {"tiles": "x"}, httpx.ConnectError("down")])
def test_no_address_is_no_answer(web, answer):
    answers, asked = web
    answers[bt.TILEJSON_URL] = answer
    assert get() is None and asked == [bt.TILEJSON_URL]


def test_a_box_of_too_many_tiles_is_not_asked_for(web):
    _, asked = web
    assert get(box=(84.0, 10.0, 84.02, 10.02)) is None and asked == []


def test_an_address_httpx_will_not_ask_for_is_no_answer_not_an_error(web, monkeypatch):
    # Should the check on the address ever let one through, the request must not raise.
    monkeypatch.setattr(bt, "_usable_template", lambda raw: raw)
    answers, _ = web
    answers[bt.TILEJSON_URL] = {"tiles": ["https://tiles.openfree\tmap.org/v/{z}/{x}/{y}.pbf"]}
    assert get() is None


def test_a_tile_sent_packed_is_read_as_sent_and_never_unpacked_past_the_cap(web, monkeypatch):
    answers, _ = web
    fill(answers)
    plain = len(get()[0])
    first = url(*bt.tiles_for(BOX)[0])
    answers[first] = Packed(answers[first])
    assert len(get()[0]) == plain
    # 30 MB of nothing is 29 kB on the wire: httpx would inflate all of it before a count.
    bomb = Packed(bytes(30_000_000))
    assert len(bomb.sent) < 100_000
    seen: list[int] = []
    real_unpack = bt._unpack

    def watched(data: bytes, cap: int) -> bytes:
        seen.append(len(data))
        return real_unpack(data, cap)

    monkeypatch.setattr(bt, "_unpack", watched)
    answers[first] = bomb
    assert get() is None
    assert seen == [len(bomb.sent)]                 # the reader was handed the packed bytes
    with pytest.raises(ValueError):
        bt._unpack(bomb.sent, bt.MAX_TILE_BYTES)
    # A body past the cap on the wire is dropped while it arrives.
    monkeypatch.setattr(bt, "MAX_TILE_BYTES", 2000)
    del seen[:]
    answers[first] = bytes(random.Random(7).randrange(256) for _ in range(5000))
    assert get() is None and seen == []


def test_the_tiles_address_answer_is_capped_and_may_come_packed(web):
    answers, _ = web
    fill(answers)
    listed = b'{"tiles": ["' + ADDRESS.encode() + b'"]}'
    answers[bt.TILEJSON_URL] = Packed(listed)
    assert get() is not None
    bt.reset()
    padding = b" " * bt.MAX_JSON_BYTES
    answers[bt.TILEJSON_URL] = b'{"tiles": ["' + padding + ADDRESS.encode() + b'"]}'
    assert get() is None
    bt.reset()
    answers[bt.TILEJSON_URL] = b"[" * 100_000
    assert get() is None


def test_a_building_on_a_shared_edge_is_kept_from_the_tile_its_middle_is_in():
    # 40 units inside this tile's east edge to 20 past it: both tiles draw it whole.
    here = [(4056, 100), (4116, 100), (4116, 160), (4056, 160)]
    there = [(x - 4096, y) for x, y in here]
    west = bt.parse_tile(tile((3, {"render_height": 30}, polygon(here))), 14, 4824, 6158)
    east = bt.parse_tile(tile((3, {"render_height": 30}, polygon(there))), 14, 4825, 6158)
    assert len(west) == 1 and east == []
    # The same footprint, so the same corners whichever tile it was read from.
    both = [(x + 30, y) for x, y in here]             # now its middle is past the edge
    west = bt.parse_tile(tile((3, {}, polygon(both))), 14, 4824, 6158)
    east = bt.parse_tile(tile((3, {}, polygon([(x - 4096, y) for x, y in both]))), 14, 4825, 6158)
    assert west == [] and len(east) == 1
    ring = east[0]["ring"]
    assert ring[0] == bt.lon_lat(14, 4824, 6158, 4096, 4086, 100)
    # North and south edges alike, and a middle exactly on the edge belongs to one tile only.
    on_edge = [(4066, -30), (4126, -30), (4126, 30), (4066, 30)]
    mine = bt.parse_tile(tile((3, {}, polygon(on_edge))), 14, 4824, 6158)
    east = [(x - 4096, y) for x, y in on_edge]
    north = [(x, y + 4096) for x, y in on_edge]
    corner = [(x - 4096, y + 4096) for x, y in on_edge]
    kept = [len(mine)] + [len(bt.parse_tile(tile((3, {}, polygon(shape))), 14, 1, 1))
                          for shape in (east, north, corner)]
    assert sum(kept) == 1


def test_a_building_at_the_rim_of_the_box_comes_from_the_next_tile_over(web):
    # The box stops 16 units short of the tile's east edge; the footprint starts 10
    # units inside the box and has its middle past the edge, in a tile the box misses.
    here = [(4070, 100), (4130, 100), (4130, 160), (4070, 160)]
    top = bt.lon_lat(14, 4824, 6158, 4096, 3900, 120)
    low = bt.lon_lat(14, 4824, 6158, 4096, 4080, 400)
    answers, asked = web
    answers[url(4824, 6158)] = tile((3, {"render_height": 30}, polygon(here)))
    answers[url(4825, 6158)] = tile(
        (3, {"render_height": 30}, polygon([(x - 4096, y) for x, y in here])))
    rows, cut = get(box=(low[1], top[0], top[1], low[0]))
    assert cut is False and [r["id"] for r in rows] == ["tile/14/4825/6158/0.0"]
    assert asked[1:] == [url(4824, 6158), url(4825, 6158)]


def test_reading_stops_at_the_rows_there_is_room_for(web, monkeypatch):
    many = tile(*[
        (3, {"render_height": 10 + n}, polygon([(x + 12 * n, y) for x, y in SQUARE_SMALL]))
        for n in range(50)])
    assert len(bt.parse_tile(many, 14, 1, 1)) == 50
    assert len(bt.parse_tile(many, 14, 1, 1, None, 7)) == 7
    assert bt.parse_tile(many, 14, 1, 1, None, 0) == []
    # With a box, footprints outside it take no room.
    corner = bt.lon_lat(14, 1, 1, 4096, 12 * 40, 0)
    far = bt.lon_lat(14, 1, 1, 4096, 4096, 4096)
    inside = bt.parse_tile(many, 14, 1, 1, (far[1], corner[0], corner[1], far[0]), 5)
    assert len(inside) == 5 and inside[0]["id"] == "tile/14/1/1/40.0"
    answers, _ = web
    wide = (40.7306, -74.0259, 40.7639, -73.9820)
    for x, y in bt.tiles_for(wide):
        answers[url(x, y)] = many
    monkeypatch.setattr(bt, "MAX_ROWS", 60)
    rows, cut = get(box=wide)
    assert len(rows) == 60 and cut is True
