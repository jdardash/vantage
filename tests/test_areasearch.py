"""Area search with Claude (Task A5): tiles, boxes, parsing, sentences and the route.

Offline: Claude Code never runs (run_turn and probe are replaced) and no tile is
fetched from Esri (fetch_tile is replaced). TestClient's peer is "testclient",
which owner_check refuses, so owner cases override require_owner.
"""

from __future__ import annotations

import asyncio
import json
import math
from typing import Any

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

from sda import areasearch
from sda.areasearch import (
    MAX_TILES,
    AreaTooLarge,
    Tile,
    batches,
    marker,
    parse_answer,
    plan_tiles,
    search_events,
    summary_sentence,
)
from sda.claudecode import (
    OVERAGE_MESSAGE,
    PLAN_LIMIT_MESSAGE,
    ClaudeCodeUnavailable,
    PlanLimitError,
    Turn,
    TurnTimeout,
)
from sda.owner_gate import REFUSAL, require_owner
from sda.routes import areasearch as route
from sda.routes import assistant

# Kano, Nigeria: the owner's reference place.
KANO = {"south": 11.995, "west": 8.515, "north": 12.005, "east": 8.525}
JPEG = b"\xff\xd8\xff\xe0fake-jpeg"


# --- tile geometry -------------------------------------------------------------------

def test_tile_cap_refuses_a_big_box_with_zoom_in() -> None:
    with pytest.raises(AreaTooLarge) as info:
        plan_tiles(11.9, 8.4, 12.1, 8.6, 17)
    assert info.value.tiles > MAX_TILES
    assert "Zoom in" in str(info.value)
    assert f"at most {MAX_TILES}" in str(info.value)


def test_tile_cap_allows_exactly_25() -> None:
    z = 17
    t = Tile(x=70000, y=60000, z=z, col=0, row=0)
    north, west = t.pixel_to_latlon(1, 1)
    far = Tile(x=70004, y=60004, z=z, col=0, row=0)
    south, east = far.pixel_to_latlon(255, 255)
    tiles = plan_tiles(south, west, north, east, z)
    assert len(tiles) == MAX_TILES
    assert tiles[0].label == "A1" and tiles[-1].label == "E5"
    assert (tiles[0].x, tiles[0].y) == (70000, 60000)


def test_small_box_is_a_few_tiles_row_major() -> None:
    tiles = plan_tiles(**KANO)
    assert 1 <= len(tiles) <= MAX_TILES
    cols = {t.col for t in tiles}
    rows = {t.row for t in tiles}
    assert len(tiles) == len(cols) * len(rows)
    # row-major: rows never go backwards
    assert [t.row for t in tiles] == sorted(t.row for t in tiles)
    for t in tiles:
        b = t.bounds()
        assert b["south"] < b["north"] and b["west"] < b["east"]


def test_box_across_antimeridian_wraps() -> None:
    tiles = plan_tiles(-17.001, 179.999, -16.999, -179.999, 17)
    xs = sorted({t.x for t in tiles})
    assert xs[0] == 0 and xs[-1] == (1 << 17) - 1
    assert len({t.col for t in tiles}) == 2


def test_empty_or_inverted_box_is_refused() -> None:
    with pytest.raises(ValueError):
        plan_tiles(12.0, 8.5, 11.9, 8.6)
    with pytest.raises(ValueError):
        plan_tiles(11.9, 8.5, 12.0, 8.5)


def test_box_to_latlon_conversion() -> None:
    z = 17
    x = math.floor(areasearch.lon_to_x(8.5872, z))
    y = math.floor(areasearch.lat_to_y(12.0095, z))
    tile = Tile(x=x, y=y, z=z, col=0, row=0)
    b = tile.bounds()
    # corners of the tile are its bounds
    assert tile.pixel_to_latlon(0, 0) == pytest.approx((b["north"], b["west"]))
    assert tile.pixel_to_latlon(256, 256) == pytest.approx((b["south"], b["east"]))
    # the Kano point lies in its own tile
    assert b["south"] <= 12.0095 <= b["north"] and b["west"] <= 8.5872 <= b["east"]
    # a box in pixels maps inside the tile, centre between its corners
    m = areasearch.Match(what="pool", confidence=0.9, box=(64.0, 64.0, 192.0, 192.0))
    got = marker(tile, m, "pools", 0)
    assert b["south"] < got["south"] < got["lat"] < got["north"] < b["north"]
    assert b["west"] < got["west"] < got["lon"] < got["east"] < b["east"]
    width_deg = b["east"] - b["west"]
    assert got["east"] - got["west"] == pytest.approx(width_deg / 2, abs=2e-7)
    assert got["lon"] == pytest.approx((b["west"] + b["east"]) / 2, abs=1e-7)
    assert got["tile"] == "A1" and got["id"] == "A1-0" and got["zoom"] == 17


def test_batches_are_even_and_cover_everything() -> None:
    tiles = [Tile(x=i, y=0, z=17, col=i, row=0) for i in range(25)]
    plan = batches(tiles)
    assert [len(b) for b in plan] == [9, 8, 8]
    assert [t for b in plan for t in b] == tiles
    assert batches(tiles[:4]) == [tiles[:4]]


# --- parsing Claude's answer ---------------------------------------------------------

def _tiles(n: int = 3) -> list[Tile]:
    return [Tile(x=70000 + i, y=60000, z=17, col=i, row=0) for i in range(n)]


def test_parse_answer_keeps_good_matches_and_drops_bad_ones() -> None:
    answer = {"tiles": [
        {"tile": "A1", "matches": [
            {"what": "blue pool", "confidence": 0.9, "box": [10, 20, 60, 70]},
            {"what": "bad confidence", "confidence": 1.7, "box": [1, 1, 5, 5]},
            {"what": "bad box", "confidence": 0.5, "box": [1, 2, 3]},
            {"what": "zero area", "confidence": 0.5, "box": [5, 5, 5, 9]},
            "not an object",
        ]},
        {"tile": "b1", "matches": []},
        {"tile": "C1", "matches": "none"},
        {"tile": "Z9", "matches": []},
    ]}
    text = "Here you go:\n```json\n" + json.dumps(answer) + "\n```"
    got = parse_answer(text, _tiles(), "pools")
    assert got["A1"].status == "searched"
    assert len(got["A1"].matches) == 1
    assert got["A1"].matches[0].box == (10.0, 20.0, 60.0, 70.0)
    assert "4 malformed matches" in got["A1"].note
    assert got["B1"].status == "searched" and got["B1"].matches == []
    assert got["C1"].status == "unreadable"


def test_parse_answer_without_json_marks_every_tile_unreadable() -> None:
    got = parse_answer("I could not see anything useful.", _tiles(2), "cars")
    assert {r.status for r in got.values()} == {"unreadable"}


def test_parse_answer_missing_tile_is_unreadable_and_boxes_clamp() -> None:
    text = json.dumps({"tiles": [{"tile": "A1", "matches": [
        {"confidence": 0.4, "box": [-20, 300, 100, 120]}]}]})
    got = parse_answer(text, _tiles(2), "cars")
    assert got["A1"].matches[0].box == (0.0, 120.0, 100.0, 256.0)
    assert got["A1"].matches[0].what == "cars"  # no description: the query stands in
    assert got["B1"].status == "unreadable"


# --- sentences -----------------------------------------------------------------------

def test_partial_result_sentence() -> None:
    text = summary_sentence("pools", 9, 25, 3, PLAN_LIMIT_MESSAGE)
    assert text.startswith("Searched 9 of 25 tiles before the search stopped, 3 matches so far.")
    assert text.endswith(PLAN_LIMIT_MESSAGE)


def test_complete_sentence() -> None:
    assert summary_sentence("pools", 4, 4, 1) == 'Searched all 4 tiles for "pools": 1 match.'
    assert "2 tiles could not be searched" in summary_sentence("pools", 2, 4, 0, unread=2)


# --- the search loop -----------------------------------------------------------------

def _run(tiles: list[Tile], ask_results: list[Any], fetch_none: set[str] | None = None
         ) -> tuple[list[dict[str, Any]], list[list[dict[str, Any]]]]:
    asked: list[list[dict[str, Any]]] = []

    async def ask(content: list[dict[str, Any]]) -> Turn:
        asked.append(content)
        result = ask_results[len(asked) - 1]
        if isinstance(result, Exception):
            raise result
        return result

    async def fetch(tile: Tile) -> tuple[bytes, str] | None:
        return None if tile.label in (fetch_none or set()) else (JPEG, "image/jpeg")

    async def collect() -> list[dict[str, Any]]:
        return [e async for e in search_events("pools", tiles, ask=ask, fetch=fetch)]

    return asyncio.run(collect()), asked


def _answer(labels: list[str]) -> Turn:
    return Turn(text=json.dumps({"tiles": [
        {"tile": lab, "matches": [{"what": "pool", "confidence": 0.8, "box": [0, 0, 32, 32]}]}
        for lab in labels]}))


def test_stops_at_first_plan_limit_and_says_how_many() -> None:
    tiles = [Tile(x=70000 + i, y=60000, z=17, col=i, row=0) for i in range(20)]
    first = [t.label for t in batches(tiles)[0]]
    events, asked = _run(tiles, [_answer(first), PlanLimitError(PLAN_LIMIT_MESSAGE)])
    assert len(asked) == 2  # never a third call
    done = events[-1]
    assert done["type"] == "done" and done["stopped"] is True
    assert done["searched"] == 7
    assert done["message"].startswith("Searched 7 of 20 tiles before the search stopped")
    assert done["message"].endswith("Nothing was charged.")
    assert len(done["markers"]) == 7
    states = {t["label"]: t["status"] for t in done["tiles"]}
    assert list(states.values()).count("not_searched") == 13


def test_overage_keeps_its_own_sentence() -> None:
    events, _ = _run(_tiles(2), [PlanLimitError(OVERAGE_MESSAGE)])
    assert events[-1]["message"].endswith(OVERAGE_MESSAGE)
    assert events[-1]["searched"] == 0


def test_missing_cli_stops_the_search() -> None:
    events, _ = _run(_tiles(2), [ClaudeCodeUnavailable("x")])
    assert events[-1]["stopped"] is True


def test_timeout_marks_the_batch_failed_and_goes_on() -> None:
    tiles = [Tile(x=70000 + i, y=60000, z=17, col=i, row=0) for i in range(12)]
    second = [t.label for t in batches(tiles)[1]]
    events, asked = _run(tiles, [TurnTimeout("Claude took too long"), _answer(second)])
    assert len(asked) == 2
    done = events[-1]
    assert done["stopped"] is False and done["searched"] == len(second)
    assert "could not be searched" in done["message"]


def test_progress_events_and_content_shape() -> None:
    events, asked = _run(_tiles(3), [_answer(["A1", "C1"])], fetch_none={"B1"})
    kinds = [e["type"] for e in events]
    assert kinds[0] == "plan" and kinds[1] == "searching" and kinds[-1] == "done"
    tile_events = {e["tile"]: e["status"] for e in events if e["type"] == "tile"}
    assert tile_events == {"A1": "searched", "B1": "no_imagery", "C1": "searched"}
    content = asked[0]
    assert content[0]["type"] == "text" and "Find: pools" in content[0]["text"]
    images = [b for b in content if b["type"] == "image"]
    assert len(images) == 2 and images[0]["source"]["media_type"] == "image/jpeg"
    labels = [b["text"] for b in content[1:] if b["type"] == "text"]
    assert labels == ["Tile A1:", "Tile C1:"]


# --- the route -----------------------------------------------------------------------

@pytest.fixture
def app(monkeypatch: pytest.MonkeyPatch) -> FastAPI:
    monkeypatch.setattr(route, "probe", lambda: {"cli": True, "version": "2.1.0"})

    async def fake_fetch(tile: Tile, client: Any) -> tuple[bytes, str]:
        return JPEG, "image/jpeg"

    monkeypatch.setattr(areasearch, "fetch_tile", fake_fetch)

    class NoClient:
        async def __aenter__(self) -> NoClient:
            return self

        async def __aexit__(self, *exc: object) -> None:
            return None

    monkeypatch.setattr(areasearch, "make_client", NoClient)
    application = FastAPI()
    application.include_router(route.router)
    return application


@pytest.fixture
def owner(app: FastAPI) -> TestClient:
    app.dependency_overrides[require_owner] = lambda: None
    return TestClient(app)


def _fake_turn(monkeypatch: pytest.MonkeyPatch, answer: Turn | Exception
               ) -> list[dict[str, Any]]:
    calls: list[dict[str, Any]] = []

    def fake(content: list[dict[str, Any]], **kwargs: Any) -> Turn:
        calls.append({"content": content, **kwargs})
        if isinstance(answer, Exception):
            raise answer
        return answer

    monkeypatch.setattr(route, "run_turn", fake)
    return calls


def test_owner_gate_refuses_non_owners(app: FastAPI, monkeypatch: pytest.MonkeyPatch) -> None:
    calls = _fake_turn(monkeypatch, Turn(text="{}"))
    response = TestClient(app).post("/api/assistant/area-search",
                                    json={"query": "pools", **KANO})
    assert response.status_code == 403
    assert response.json()["detail"] == REFUSAL
    assert calls == []


def test_route_too_big_is_400_zoom_in(owner: TestClient, monkeypatch: pytest.MonkeyPatch) -> None:
    calls = _fake_turn(monkeypatch, Turn(text="{}"))
    response = owner.post("/api/assistant/area-search",
                          json={"query": "pools", "south": 11.0, "west": 8.0,
                                "north": 12.0, "east": 9.0})
    assert response.status_code == 400
    assert "Zoom in" in response.json()["detail"]
    assert calls == []


def test_route_returns_markers(owner: TestClient, monkeypatch: pytest.MonkeyPatch) -> None:
    labels = [t.label for t in plan_tiles(**KANO)]
    calls = _fake_turn(monkeypatch, _answer(labels))
    monkeypatch.setenv("SDA_AREA_SEARCH_MODEL", "haiku")
    body = owner.post("/api/assistant/area-search", json={"query": "pools", **KANO}).json()
    assert body["total"] == len(labels) and body["searched"] == len(labels)
    assert len(body["markers"]) == len(labels)
    assert body["model"] == "haiku" and calls[0]["model"] == "haiku"
    assert calls[0]["system"] == areasearch.SYSTEM_PROMPT
    assert calls[0]["mcp_secret"] == assistant.MCP_SECRET
    assert "Esri" in body["attribution"]
    assert not route._search_lock.locked() and not assistant._turn_lock.locked()


def test_route_streams_ndjson(owner: TestClient, monkeypatch: pytest.MonkeyPatch) -> None:
    labels = [t.label for t in plan_tiles(**KANO)]
    _fake_turn(monkeypatch, _answer(labels))
    response = owner.post("/api/assistant/area-search",
                          json={"query": "pools", "stream": True, **KANO})
    assert response.headers["content-type"].startswith("application/x-ndjson")
    events = [json.loads(line) for line in response.text.splitlines() if line]
    assert events[0]["type"] == "plan" and events[-1]["type"] == "done"
    assert sum(1 for e in events if e["type"] == "tile") == len(labels)
    assert not route._search_lock.locked()


def test_route_partial_on_plan_limit(owner: TestClient, monkeypatch: pytest.MonkeyPatch) -> None:
    _fake_turn(monkeypatch, PlanLimitError(PLAN_LIMIT_MESSAGE))
    body = owner.post("/api/assistant/area-search", json={"query": "pools", **KANO}).json()
    assert body["stopped"] is True
    assert body["message"].startswith(f"Searched 0 of {body['total']} tiles")


def test_one_search_at_a_time(owner: TestClient, monkeypatch: pytest.MonkeyPatch) -> None:
    calls = _fake_turn(monkeypatch, Turn(text="{}"))
    assert route._search_lock.acquire(blocking=False)
    try:
        response = owner.post("/api/assistant/area-search", json={"query": "pools", **KANO})
    finally:
        route._search_lock.release()
    assert response.status_code == 429
    assert calls == []


def test_missing_cli_is_503(owner: TestClient, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(route, "probe", lambda: {"cli": False, "version": ""})
    response = owner.post("/api/assistant/area-search", json={"query": "pools", **KANO})
    assert response.status_code == 503


def test_registered_in_the_app() -> None:
    from sda.api import app as real_app

    real = TestClient(real_app)  # no lifespan: nothing is fetched
    response = real.post("/api/assistant/area-search", json={"query": "pools", **KANO})
    assert response.status_code == 403
    assert response.json()["detail"] == REFUSAL
