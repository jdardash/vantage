"""More hands for the assistant (Task A4): sda.assistant_tools behind POST /mcp.

Nothing here reaches the network or Claude Code: run_turn and probe are replaced, and
every source the server tools read (Nominatim, Overpass, the routers, Wikipedia) is
monkeypatched. The data layer catalog is the real one (datalayers.js, no network).
"""

from __future__ import annotations

import json
from typing import Any

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

from sda import assistant_tools, datalayers, directions, knowledge, mcp_server, places
from sda.claudecode import Turn
from sda.demo_tles import DEMO_TLE_TEXT
from sda.owner_gate import require_owner
from sda.routes import agent as agent_routes
from sda.routes import assistant
from sda.routes import search as search_routes
from sda.tle_store import TLEStore

DHAKA = (23.8103, 90.4125)


@pytest.fixture
def owner(monkeypatch: pytest.MonkeyPatch) -> TestClient:
    store = TLEStore()
    store.load_from_text(DEMO_TLE_TEXT)
    monkeypatch.setattr(assistant, "_live_store", lambda: store)
    monkeypatch.setattr(assistant, "probe", lambda: {"cli": True, "version": "2.1.0"})
    assistant.clear_sessions()
    assistant_tools.clear_routes()
    app = FastAPI()
    app.include_router(assistant.router)
    app.include_router(agent_routes.router)
    app.dependency_overrides[require_owner] = lambda: None
    app.dependency_overrides[assistant.owner_refusal] = lambda: None
    yield TestClient(app)
    assistant.clear_sessions()
    assistant_tools.clear_routes()
    mcp_server.set_context(None)


def _auth() -> dict[str, str]:
    return {"Authorization": "Bearer " + assistant.MCP_SECRET}


def _call(client: TestClient, name: str, arguments: dict[str, Any]) -> dict[str, Any]:
    body = {"jsonrpc": "2.0", "id": 9, "method": "tools/call",
            "params": {"name": name, "arguments": arguments}}
    response = client.post("/mcp", json=body, headers=_auth())
    assert response.status_code == 200
    result: dict[str, Any] = response.json()["result"]
    return result


def _data(result: dict[str, Any]) -> Any:
    assert result["isError"] is False, result
    return json.loads(result["content"][0]["text"])


def _chat(client: TestClient, monkeypatch: pytest.MonkeyPatch,
          uses: list[dict[str, Any]], errors: set[str] | None = None) -> dict[str, Any]:
    results = [{"tool_use_id": u["id"], "is_error": u["id"] in (errors or set()),
                "content": "{}"} for u in uses]
    turn = Turn(text="Done.", tool_uses=uses, tool_results=results, model="claude-haiku")
    monkeypatch.setattr(assistant, "run_turn", lambda content, **kwargs: turn)
    response = client.post("/api/assistant/chat", json={"message": "go"})
    assert response.status_code == 200
    body: dict[str, Any] = response.json()
    return body


def _use(ident: str, name: str, arguments: dict[str, Any]) -> dict[str, Any]:
    return {"id": ident, "name": "mcp__vantage__" + name, "input": arguments}


def _population_id() -> str:
    ids = datalayers.search("population")
    assert ids, "the P1 catalog has a population layer"
    return ids[0]


# --- the plan's three tests -------------------------------------------------------------

def test_tools_list_includes_assistant_tools(owner: TestClient) -> None:
    response = owner.post("/mcp", json={"jsonrpc": "2.0", "id": 1, "method": "tools/list"},
                          headers=_auth())
    tools = {t["name"]: t for t in response.json()["result"]["tools"]}
    for name in ("set_layer", "set_basemap", "set_time", "look", "search_place", "nearby",
                 "directions", "wiki_nearby", "find_layers"):
        assert name in tools, name
        assert tools[name]["inputSchema"]["type"] == "object"
        assert tools[name]["description"]
    assert "fly_to" in tools                      # the agent's own tools are still there
    assert "earth" in tools["set_basemap"]["inputSchema"]["properties"]["name"]["enum"]
    assert "food" in tools["nearby"]["inputSchema"]["properties"]["category"]["enum"]
    # The stdio MCP server and /agent/tools are unchanged: the extra tools are owner-only.
    stdio = mcp_server.handle_message({"jsonrpc": "2.0", "id": 2, "method": "tools/list"})
    assert stdio is not None
    assert not {t["name"] for t in stdio["result"]["tools"]} & assistant_tools.TOOL_NAMES
    published = {t["name"] for t in owner.get("/agent/tools").json()["tools"]}
    assert not published & assistant_tools.TOOL_NAMES


def test_set_layer_becomes_action(owner: TestClient, monkeypatch: pytest.MonkeyPatch) -> None:
    layer_id = _population_id()
    body = _chat(owner, monkeypatch, [
        _use("a", "set_layer", {"id": layer_id, "on": True}),
        _use("b", "set_layer", {"id": "quakes"}),
        _use("c", "fly_to", {"latitude_deg": DHAKA[0], "longitude_deg": DHAKA[1]}),
    ])
    assert body["actions"][0] == {"type": "set_layer", "id": layer_id, "on": True,
                                  "kind": "data", "name": datalayers.get_layer(layer_id)["name"]}
    assert body["actions"][1] == {"type": "set_layer", "id": "quakes", "on": True,
                                  "kind": "page", "name": "quakes"}
    assert body["actions"][2]["type"] == "fly_to"
    assert [t["tool"] for t in body["trace"]] == ["set_layer", "set_layer", "fly_to"]
    assert all(t["ok"] for t in body["trace"])


def test_unknown_layer_is_an_error_not_an_action(
    owner: TestClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    result = _call(owner, "set_layer", {"id": "no-such-layer"})
    assert result["isError"] is True
    text = result["content"][0]["text"]
    assert text.startswith("Tool error: there is no layer 'no-such-layer'")
    assert "find_layers" in text
    # Even if the child reported success, the route checks again and sends nothing.
    body = _chat(owner, monkeypatch, [_use("a", "set_layer", {"id": "no-such-layer"})])
    assert body["actions"] == []
    assert body["trace"] == [{"tool": "set_layer", "input": {"id": "no-such-layer"},
                              "ok": False}]


# --- client tools -----------------------------------------------------------------------

def test_client_tool_call_queues_its_action(owner: TestClient) -> None:
    data = _data(_call(owner, "set_layer", {"id": _population_id(), "on": False}))
    assert data["executed"] is False
    assert data["client_action"]["on"] is False and data["client_action"]["kind"] == "data"


def test_page_layers_and_basemaps_are_read_from_the_page() -> None:
    layers = assistant_tools.page_layers()
    for key in ("satellites", "orbits", "flights", "quakes", "conjunctions", "declutter"):
        assert key in layers
    maps = assistant_tools.basemaps()
    assert list(maps)[:2] == ["earth", "daynight"]
    assert {"hires", "streets", "topo", "dark"} <= set(maps) and "photoreal" not in maps
    assert maps["hires"] == "Hi-res"


@pytest.mark.parametrize(("given", "name"), [
    ("hires", "hires"), ("HI-RES", "hires"), ("Day / Night", "daynight"), ("topo", "topo")])
def test_basemap_names_and_button_words(given: str, name: str) -> None:
    action = assistant_tools.client_action("set_basemap", {"name": given})
    assert action["type"] == "set_basemap" and action["name"] == name


def test_unknown_basemap_names_the_choices() -> None:
    with pytest.raises(assistant_tools.AssistantToolError, match="choose one of earth"):
        assistant_tools.client_action("set_basemap", {"name": "watercolour"})


@pytest.mark.parametrize("name", ["photoreal", "3D cities", "Photo real", "google", "Cesium"])
def test_a_model_cannot_choose_google_s_cities(name: str) -> None:
    with pytest.raises(assistant_tools.AssistantToolError, match="by a person"):
        assistant_tools.client_action("set_basemap", {"name": name})


@pytest.mark.parametrize("layer", [
    "google_3d_tiles", "photoreal", "ion_terrain", "cesium-osm-buildings", "odd"])
def test_a_model_cannot_switch_on_an_ion_or_google_layer(
    monkeypatch: pytest.MonkeyPatch, layer: str
) -> None:
    """Even one that a later catalogue lists, under any name."""
    entry = {"id": layer, "name": "A layer", "url": "https://tile.googleapis.com/v1/3dtiles"}
    monkeypatch.setattr(assistant_tools.datalayers, "get_layer", lambda _id: entry)
    with pytest.raises(assistant_tools.AssistantToolError, match="by a person"):
        assistant_tools.client_action("set_layer", {"id": layer})


def test_every_layer_there_is_today_may_still_be_switched() -> None:
    for layer in assistant_tools.datalayers.catalog():
        assert assistant_tools.client_action("set_layer", {"id": layer["id"]})["kind"] == "data"
    for key in assistant_tools.page_layers():
        assert assistant_tools.client_action("set_layer", {"id": key})


def test_the_tool_over_mcp_does_not_offer_it_either(owner: TestClient) -> None:
    result = _call(owner, "set_basemap", {"name": "photoreal"})
    assert result["isError"] is True and "by a person" in result["content"][0]["text"]


def test_set_time_reads_iso_and_live() -> None:
    act = assistant_tools.client_action
    assert act("set_time", {"iso": "2026-11-23T18:00:00Z"}) == {
        "type": "set_time", "live": False, "iso": "2026-11-23T18:00:00Z"}
    assert act("set_time", {"iso": "2026-11-23T20:30:00+02:00"})["iso"] == "2026-11-23T18:30:00Z"
    assert act("set_time", {"iso": "2026-11-23"})["iso"] == "2026-11-23T00:00:00Z"
    assert act("set_time", {"iso": "live"}) == {"type": "set_time", "live": True}
    for bad in ("yesterday", "2026-13-40T00:00:00Z", "1900-01-01T00:00:00Z"):
        with pytest.raises(assistant_tools.AssistantToolError):
            act("set_time", {"iso": bad})


def test_look_is_an_action_with_nothing_in_it(
    owner: TestClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    body = _chat(owner, monkeypatch, [_use("a", "look", {})])
    assert body["actions"] == [{"type": "look"}]


def test_bad_arguments_are_sentences() -> None:
    with pytest.raises(assistant_tools.AssistantToolError, match="on must be true or false"):
        assistant_tools.client_action("set_layer", {"id": "quakes", "on": "yes"})
    with pytest.raises(assistant_tools.AssistantToolError, match="id must be text"):
        assistant_tools.client_action("set_layer", {})


def test_system_prompt_describes_the_new_tools() -> None:
    assert assistant_tools.SYSTEM_NOTE in assistant.ASSISTANT_SYSTEM_PROMPT
    assert assistant.ASSISTANT_SYSTEM_PROMPT.startswith(assistant.SYSTEM_PROMPT)


# --- server tools -----------------------------------------------------------------------

def test_find_layers_reads_the_catalog(owner: TestClient) -> None:
    data = _data(_call(owner, "find_layers", {"query": "population"}))
    assert data["count"] >= 1
    assert data["layers"][0]["id"] == _population_id()
    assert data["layers"][0]["credit"]
    empty = _data(_call(owner, "find_layers", {"query": "zzqx nothing"}))
    assert empty["layers"] == [] and "No data layer matches" in empty["note"]


def _fake_places(monkeypatch: pytest.MonkeyPatch, rows: list[dict[str, Any]],
                 status: str = "ok") -> list[str]:
    asked: list[str] = []

    async def fake(raw: str, limit: int) -> tuple[list[dict[str, Any]], str]:
        asked.append(raw)
        return rows, status

    monkeypatch.setattr(search_routes, "search_places", fake)
    return asked


def _place_row(name: str, lat: float, lon: float) -> dict[str, Any]:
    return {"kind": "place", "id": "place-0", "name": name.split(",")[0], "detail": name,
            "tier": 0, "lat": lat, "lon": lon, "alt_m": None, "extra": {"type": "city"}}


def test_search_place_uses_the_omnibox_search(
    owner: TestClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    asked = _fake_places(monkeypatch, [_place_row("Dhaka, Bangladesh", *DHAKA)])
    data = _data(_call(owner, "search_place", {"query": "Dhaka"}))
    assert asked == ["Dhaka"]
    assert data["results"] == [{"name": "Dhaka", "detail": "Dhaka, Bangladesh",
                                "lat": DHAKA[0], "lon": DHAKA[1], "type": "city"}]
    assert "Nominatim" in data["source"]


def test_search_place_takes_coordinates_without_asking(
    owner: TestClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    asked = _fake_places(monkeypatch, [])
    data = _data(_call(owner, "search_place", {"query": "23.81, 90.41"}))
    assert asked == []
    assert data["results"][0]["lat"] == pytest.approx(23.81)


def test_search_place_failure_is_a_sentence(
    owner: TestClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    _fake_places(monkeypatch, [], status="error")
    result = _call(owner, "search_place", {"query": "Dhaka"})
    assert result["isError"] is True
    assert result["content"][0]["text"] == "Tool error: " + assistant_tools.PLACE_SEARCH_DOWN


def test_nearby_asks_a_box_the_places_route_would_allow(
    owner: TestClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    boxes: list[tuple[Any, ...]] = []

    async def fake(category: str, south: float, west: float, north: float, east: float,
                   utc_offset_min: int | None = None) -> dict[str, Any]:
        boxes.append((category, south, west, north, east))
        rows = [
            {"name": "Far Cafe", "kind": "cafe", "lat": DHAKA[0] + 0.01, "lon": DHAKA[1],
             "hours": "Mo-Su 08:00-20:00", "address": "", "phone": "", "website": "",
             "cuisine": "coffee"},
            {"name": "Near Restaurant", "kind": "restaurant", "lat": DHAKA[0] + 0.001,
             "lon": DHAKA[1], "hours": "", "address": "Road 1", "phone": "", "website": "",
             "cuisine": ""},
        ]
        return {"name": "Restaurants and cafes", "places": rows,
                "attribution": places.ATTRIBUTION}

    monkeypatch.setattr(places, "lookup", fake)
    data = _data(_call(owner, "nearby", {"category": "food", "lat": DHAKA[0], "lon": DHAKA[1]}))
    assert [p["name"] for p in data["places"]] == ["Near Restaurant", "Far Cafe"]
    assert data["places"][0]["distance_m"] == pytest.approx(111, abs=2)
    assert data["places"][1]["hours"] == "Mo-Su 08:00-20:00"
    assert data["source"] == places.ATTRIBUTION
    category, south, west, north, east = boxes[0]
    assert category == "food"
    assert north - south <= places.max_span_deg("food")
    assert east - west <= places.max_span_deg("food")
    assert south < DHAKA[0] < north and west < DHAKA[1] < east


def test_nearby_box_crosses_the_antimeridian() -> None:
    south, west, north, east = assistant_tools._box(-17.0, 179.99, "food")
    assert west > east                          # places.lookup splits it in two
    assert places.lon_span(west, east) <= places.max_span_deg("food")


def test_nearby_unknown_category_and_failed_source(
    owner: TestClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    bad = _call(owner, "nearby", {"category": "casinos", "lat": 0.0, "lon": 0.0})
    assert bad["isError"] is True and "choose one of" in bad["content"][0]["text"]

    async def down(*args: Any, **kwargs: Any) -> dict[str, Any]:
        return {"places": [], "error": places.UNAVAILABLE}

    monkeypatch.setattr(places, "lookup", down)
    failed = _call(owner, "nearby", {"category": "food", "lat": 1.0, "lon": 1.0})
    assert failed["isError"] is True
    assert failed["content"][0]["text"] == "Tool error: " + places.UNAVAILABLE


def _fake_route(monkeypatch: pytest.MonkeyPatch) -> list[Any]:
    asked: list[Any] = []

    async def fake(mode: str, points: Any, depart: Any = None) -> tuple[directions.Route, bool]:
        asked.append((mode, points))
        steps = [directions.Step("Head north on Road 1", 120.0, 30.0, points[0][0], points[0][1]),
                 directions.Step("Arrive", 0.0, 0.0, points[1][0], points[1][1])]
        return directions.Route(mode=mode, distance_m=12_345.0, duration_s=1_830.0,
                                geometry=[list(points[0]), list(points[1])], steps=steps,
                                legs=[], source=directions.OSRM_SOURCE,
                                attribution=directions.OSRM_ATTRIBUTION), False

    monkeypatch.setattr(directions, "route", fake)
    return asked


def test_directions_geocodes_routes_and_draws(
    owner: TestClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    rows = {"Dhaka": _place_row("Dhaka, Bangladesh", *DHAKA),
            "Gazipur": _place_row("Gazipur, Bangladesh", 23.9999, 90.4203)}

    async def fake_places(raw: str, limit: int) -> tuple[list[dict[str, Any]], str]:
        return [rows[raw]], "ok"

    monkeypatch.setattr(search_routes, "search_places", fake_places)
    asked = _fake_route(monkeypatch)
    args = {"mode": "drive", "from": "Dhaka", "to": "Gazipur"}
    data = _data(_call(owner, "directions", args))
    assert asked == [("drive", [(DHAKA[1], DHAKA[0]), (90.4203, 23.9999)])]
    assert data["distance"] == directions.format_distance(12_345.0)
    assert data["duration"] == "30 min"
    assert data["steps"][0] == {"instruction": "Head north on Road 1", "distance_m": 120}
    assert data["from"]["name"] == "Dhaka" and data["drawn_on_globe"] is True
    assert "geometry" not in data                    # the line stays out of the model's context

    body = _chat(owner, monkeypatch, [_use("a", "directions", args)])
    assert body["actions"] == [{
        "type": "show_route", "mode": "drive",
        "from": {"name": "Dhaka", "lat": DHAKA[0], "lon": DHAKA[1]},
        "to": {"name": "Gazipur", "lat": 23.9999, "lon": 90.4203}}]


def test_a_route_this_process_never_found_is_not_drawn(
    owner: TestClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    body = _chat(owner, monkeypatch, [
        _use("a", "directions", {"mode": "walk", "from": "Paris", "to": "Rome"})])
    assert body["actions"] == []


def test_directions_failures_are_sentences(
    owner: TestClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    _fake_places(monkeypatch, [])
    none = _call(owner, "directions", {"mode": "walk", "from": "Nowhere", "to": "1, 1"})
    assert none["isError"] is True
    assert "no place called 'Nowhere' was found for from" in none["content"][0]["text"]

    async def busy(*args: Any, **kwargs: Any) -> Any:
        raise directions.DirectionsError(503, directions.BUSY)

    monkeypatch.setattr(directions, "route", busy)
    failed = _call(owner, "directions", {"mode": "cycle", "from": "1, 1", "to": "1.1, 1.1"})
    assert failed["content"][0]["text"] == "Tool error: " + directions.BUSY
    bad_mode = _call(owner, "directions", {"mode": "fly", "from": "1, 1", "to": "2, 2"})
    assert "mode must be one of drive" in bad_mode["content"][0]["text"]


def test_wiki_nearby_lists_articles_with_links(
    owner: TestClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    async def fake(lat: float, lon: float, radius_m: int) -> dict[str, Any]:
        assert radius_m == assistant_tools.WIKI_RADIUS_M
        return {"articles": [{"title": "Ahsan Manzil", "lat": 23.7086, "lon": 90.4060,
                              "dist_m": 410.5, "kind": "landmark", "pageid": 1}],
                "count": 1, "attribution": knowledge.ATTRIBUTION_WIKI}

    monkeypatch.setattr(knowledge, "nearby", fake)
    data = _data(_call(owner, "wiki_nearby", {"lat": 23.71, "lon": 90.41}))
    assert data["articles"][0]["url"] == "https://en.wikipedia.org/wiki/Ahsan_Manzil"
    assert data["source"] == knowledge.ATTRIBUTION_WIKI

    async def down(lat: float, lon: float, radius_m: int) -> dict[str, Any]:
        return {"articles": [], "count": 0, "error": knowledge.DOWN}

    monkeypatch.setattr(knowledge, "nearby", down)
    failed = _call(owner, "wiki_nearby", {"lat": 23.71, "lon": 90.41})
    assert failed["content"][0]["text"] == "Tool error: " + knowledge.DOWN


def test_an_unexpected_failure_names_only_its_type(
    owner: TestClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    async def broken(*args: Any, **kwargs: Any) -> Any:
        raise KeyError("secret detail")

    monkeypatch.setattr(knowledge, "nearby", broken)
    result = _call(owner, "wiki_nearby", {"lat": 0.0, "lon": 0.0})
    assert result["content"][0]["text"] == "Tool error: wiki_nearby failed (KeyError)."


def test_coordinates_are_checked() -> None:
    with pytest.raises(assistant_tools.AssistantToolError, match="lat must be between"):
        assistant_tools.call_tool("wiki_nearby", {"lat": 95.0, "lon": 0.0})
    with pytest.raises(assistant_tools.AssistantToolError, match="lon must be a number"):
        assistant_tools.call_tool("wiki_nearby", {"lat": 1.0, "lon": "east"})
