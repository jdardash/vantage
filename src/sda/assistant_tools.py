"""More hands for the owner's assistant: globe actions and place tools (Task A4).

These tools exist only on the owner-only ``POST /mcp`` surface in
:mod:`sda.routes.assistant`, which wraps ``tools/list`` and ``tools/call`` with
:func:`handle`. ``sda.agent`` and the stdio MCP server are not changed (ruling R11).

Client tools return an action for the globe; the server moves nothing. Their
arguments are checked here when the child calls them and checked again by
:func:`action_for` when the chat route turns the child's tool uses into actions,
so only a clean action reaches the browser whatever the child reported:

* ``set_layer(id, on)``   a data layer from the P1 catalog (:mod:`sda.datalayers`)
                          or one of the page's own layers (``layerState`` in
                          worldview.html, read from the template so new layers count)
* ``set_basemap(name)``   one of the page's basemap buttons
* ``set_time(iso)``       the simulation clock, or ``live``
* ``look()``              the panel sends a picture of the globe as the next turn

Server tools read free sources through the code the globe already uses:

* ``search_place(query)``          Nominatim through the omnibox's place search
* ``nearby(category, lat, lon)``   OpenStreetMap places through Overpass (G7)
* ``directions(mode, from, to)``   FOSSGIS OSRM or Transitous (G6); a found route
                                   also becomes a ``show_route`` action that draws it
* ``wiki_nearby(lat, lon)``        geotagged Wikipedia articles (G8)
* ``find_layers(query)``           the data layer catalog (P1), metadata only

Every failure is a sentence for the model, never a traceback.
"""

from __future__ import annotations

import asyncio
import json
import math
import re
import threading
from collections import OrderedDict
from collections.abc import Awaitable, Callable
from datetime import UTC, datetime
from functools import lru_cache
from pathlib import Path
from typing import Any

import anyio.from_thread

from sda import datalayers, directions, knowledge, places

WORLDVIEW_PATH = Path(__file__).resolve().parent / "templates" / "worldview.html"

#: Used only when the template cannot be read; the template is the source of truth.
_FALLBACK_PAGE_LAYERS = ("satellites", "orbits", "flights", "quakes", "conjunctions")
_FALLBACK_BASEMAPS = {"earth": "EARTH", "hires": "HI-RES", "streets": "STREETS"}

CLIENT_TOOLS = ("set_layer", "set_basemap", "set_time", "look")
SERVER_TOOLS = ("search_place", "nearby", "directions", "wiki_nearby", "find_layers")
TOOL_NAMES = frozenset(CLIENT_TOOLS + SERVER_TOOLS)

#: The earliest and latest simulation times the clock accepts (Sputnik to 2100).
EARLIEST = datetime(1957, 10, 4, tzinfo=UTC)
LATEST = datetime(2100, 12, 31, 23, 59, 59, tzinfo=UTC)

MAX_QUERY_CHARS = 200
PLACE_LIMIT = 5
NEARBY_LIMIT = 20
WIKI_LIMIT = 15
WIKI_RADIUS_M = 5000
LAYER_LIMIT = 10
STEP_LIMIT = 25
_ROUTES_KEPT = 32

NOMINATIM_CREDIT = "OpenStreetMap contributors (ODbL), via Nominatim"
PLACE_SEARCH_DOWN = "The place search (Nominatim) did not answer; try again in a minute."

#: For the assistant's system prompt: how the new tools fit together.
SYSTEM_NOTE = (
    "Globe tools: search_place finds a place's coordinates; fly_to then shows it. "
    "find_layers finds data layers (population, land cover, flood, heat and more) and "
    "set_layer switches one on by its id; set_basemap changes the map underneath; set_time "
    "moves the simulation clock. nearby lists places of a category around a point, "
    "wiki_nearby lists Wikipedia articles near one, and directions finds a route and draws "
    "it on the globe. Call look() after changing the view when you need to see the "
    "result: a picture arrives as the next message, so end your turn after calling it. "
    "Name the source of any data you report."
)

_ISO_FORMS = re.compile(r"^\d{4}-\d{2}-\d{2}([T ][0-9:.]+)?(Z|[+-]\d{2}:?\d{2})?$")
#: The basemap that can draw Google's tiles: a person picks it, on the page, by hand.
CITY_BASEMAP = "photoreal"
_PERSONS_ONLY = re.compile(
    r"photo\W*real|\b3d cities\b|google|cesium|(?:\b|_)ion(?:\b|_)", re.I)
_PERSONS_HOSTS = re.compile(
    r"(?:tile|maps|mts?\d*|khms?\d*)\.(?:googleapis|google)\.com|\bcesium\.com", re.I)
PERSONS_ONLY = (
    "Google and Cesium ion content (3D cities, their terrain and buildings) is turned on "
    "by a person on the page, not by the assistant")

_NON_ALNUM = re.compile(r"[^0-9a-z]+")


class AssistantToolError(ValueError):
    """A bad argument or a failed source. The message is a sentence for the model."""


# --- the page's own vocabulary, read from worldview.html --------------------------------

@lru_cache(maxsize=1)
def _template() -> str:
    try:
        return WORLDVIEW_PATH.read_text(encoding="utf-8")
    except OSError:
        return ""


@lru_cache(maxsize=1)
def page_layers() -> tuple[str, ...]:
    """The keys of the page's ``layerState`` (each has a ``layer-<key>`` checkbox)."""
    match = re.search(r"var layerState = \{(.*?)\};", _template(), re.S)
    if match is None:
        return _FALLBACK_PAGE_LAYERS
    keys = re.findall(r"([a-z_]+)\s*:\s*(?:true|false)", match.group(1))
    return tuple(dict.fromkeys(keys)) or _FALLBACK_PAGE_LAYERS


@lru_cache(maxsize=1)
def basemaps() -> dict[str, str]:
    """Basemap name -> the words on its button, in button order."""
    found = re.findall(r'data-basemap="([a-z0-9_]+)"[^>]*>([^<]+)<', _template())
    out = {name: " ".join(label.split()) for name, label in found if name != CITY_BASEMAP}
    return out or dict(_FALLBACK_BASEMAPS)


def not_for_the_assistant(*words: object) -> bool:
    """Google's and Cesium ion's content is a person's to turn on, never a model's."""
    for word in words:
        if isinstance(word, dict):
            if _PERSONS_HOSTS.search(json.dumps(word)) or not_for_the_assistant(
                    word.get("id", ""), word.get("name", "")):
                return True
        elif _PERSONS_ONLY.search(str(word)):
            return True
    return False


def _fold(text: str) -> str:
    return _NON_ALNUM.sub("", text.lower())


# --- tool catalogue ---------------------------------------------------------------------

def _schema(properties: dict[str, Any], required: list[str] | None = None) -> dict[str, Any]:
    schema: dict[str, Any] = {
        "type": "object", "properties": properties, "additionalProperties": False}
    if required:
        schema["required"] = required
    return schema


_LAT = {"type": "number", "minimum": -90.0, "maximum": 90.0,
        "description": "Latitude in degrees, south negative."}
_LON = {"type": "number", "minimum": -180.0, "maximum": 180.0,
        "description": "Longitude in degrees, west negative."}

_CLIENT_NOTE = (" This tool returns an action for the user's globe to carry out; the "
                "server does not execute it.")


def tool_specs() -> list[dict[str, Any]]:
    """The assistant-only tools in MCP's shape (name, description, inputSchema)."""
    layer_keys = ", ".join(page_layers())
    maps = ", ".join(basemaps())
    categories = sorted(places.CATEGORIES)
    return [
        {
            "name": "set_layer",
            "description": (
                "Switch a layer on the user's globe on or off. id is a data layer id from "
                "find_layers, or one of the page's own layers: " + layer_keys + "."
                + _CLIENT_NOTE
            ),
            "inputSchema": _schema({
                "id": {"type": "string", "maxLength": 80,
                       "description": "Data layer id (from find_layers) or page layer key."},
                "on": {"type": "boolean", "description": "true to show it (default), false "
                       "to hide it."},
            }, ["id"]),
        },
        {
            "name": "set_basemap",
            "description": "Change the map under everything else. One of: " + maps + "."
            + _CLIENT_NOTE,
            "inputSchema": _schema({
                "name": {"type": "string", "enum": list(basemaps()),
                         "description": "The basemap's name."},
            }, ["name"]),
        },
        {
            "name": "set_time",
            "description": (
                "Move the globe's simulation clock to a UTC time (ISO 8601, e.g. "
                "2026-11-23T18:00:00Z), or back to the present with \"live\". Satellites, "
                "daylight and time-based layers follow the clock." + _CLIENT_NOTE
            ),
            "inputSchema": _schema({
                "iso": {"type": "string", "maxLength": 40,
                        "description": "UTC time in ISO 8601, or \"live\"."},
            }, ["iso"]),
        },
        {
            "name": "look",
            "description": (
                "See the globe as the user does: after this turn's other actions the user's "
                "page sends a picture of the view as the next message. End your turn after "
                "calling it." + _CLIENT_NOTE
            ),
            "inputSchema": _schema({}),
        },
        {
            "name": "search_place",
            "description": (
                "Find a place, address or landmark by name (OpenStreetMap Nominatim). "
                "Returns up to five matches with latitude and longitude, best first."
            ),
            "inputSchema": _schema({
                "query": {"type": "string", "minLength": 2, "maxLength": MAX_QUERY_CHARS,
                          "description": "Place name or address, e.g. \"Dhaka\"."},
            }, ["query"]),
        },
        {
            "name": "nearby",
            "description": (
                "Places of one category within about 2 km of a point (OpenStreetMap via "
                "Overpass), nearest first, with opening hours and contacts where mapped. "
                "Street infrastructure categories cover about 500 m."
            ),
            "inputSchema": _schema({
                "category": {"type": "string", "enum": categories},
                "lat": _LAT,
                "lon": _LON,
            }, ["category", "lat", "lon"]),
        },
        {
            "name": "directions",
            "description": (
                "A route between two places by drive, walk, cycle, hike or transit (FOSSGIS "
                "OSRM, BRouter on mapped trails, Transitous), with distance, time and "
                "turn-by-turn steps. from and to are "
                "place names or \"lat, lon\". The route is drawn on the user's globe."
            ),
            "inputSchema": _schema({
                "mode": {"type": "string", "enum": list(directions.MODES)},
                "from": {"type": "string", "minLength": 2, "maxLength": MAX_QUERY_CHARS,
                         "description": "Start: a place name or \"lat, lon\"."},
                "to": {"type": "string", "minLength": 2, "maxLength": MAX_QUERY_CHARS,
                       "description": "End: a place name or \"lat, lon\"."},
            }, ["mode", "from", "to"]),
        },
        {
            "name": "wiki_nearby",
            "description": (
                "English Wikipedia articles geotagged within 5 km of a point, nearest "
                "first, with links."
            ),
            "inputSchema": _schema({"lat": _LAT, "lon": _LON}, ["lat", "lon"]),
        },
        {
            "name": "find_layers",
            "description": (
                "Search the globe's catalog of free data layers (population, land cover, "
                "forest, water, flood, heat, terrain, census and more) by words. Returns "
                "ids for set_layer, what each layer shows, its date and its source."
            ),
            "inputSchema": _schema({
                "query": {"type": "string", "minLength": 1, "maxLength": MAX_QUERY_CHARS,
                          "description": "Words such as \"population\" or \"flood\"."},
            }, ["query"]),
        },
    ]


# --- argument helpers -------------------------------------------------------------------

def _text_arg(args: dict[str, Any], key: str, *, min_len: int = 1) -> str:
    value = args.get(key)
    if not isinstance(value, str) or len(value.strip()) < min_len:
        raise AssistantToolError(f"{key} must be text of at least {min_len} character(s)")
    text = " ".join(value.split())
    if len(text) > MAX_QUERY_CHARS:
        raise AssistantToolError(f"{key} is longer than {MAX_QUERY_CHARS} characters")
    return text


def _number_arg(args: dict[str, Any], key: str, low: float, high: float) -> float:
    value = args.get(key)
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        raise AssistantToolError(f"{key} must be a number")
    number = float(value)
    if not math.isfinite(number) or not low <= number <= high:
        raise AssistantToolError(f"{key} must be between {low:g} and {high:g}")
    return number


def _bool_arg(args: dict[str, Any], key: str, default: bool) -> bool:
    value = args.get(key, default)
    if value is None:
        return default
    if not isinstance(value, bool):
        raise AssistantToolError(f"{key} must be true or false")
    return value


def parse_time(text: str) -> datetime | None:
    """A UTC datetime from ISO 8601 text, None for ``live``/``now``; else an error."""
    raw = text.strip()
    if raw.lower() in ("live", "now"):
        return None
    if not _ISO_FORMS.match(raw):
        raise AssistantToolError(
            "iso must be an ISO 8601 UTC time such as 2026-11-23T18:00:00Z, or \"live\"")
    try:
        when = datetime.fromisoformat(raw.replace("Z", "+00:00").replace("z", "+00:00"))
    except ValueError as exc:
        raise AssistantToolError(f"{raw!r} is not a real date and time") from exc
    when = when.replace(tzinfo=UTC) if when.tzinfo is None else when.astimezone(UTC)
    if not EARLIEST <= when <= LATEST:
        raise AssistantToolError("the globe's clock runs from 1957-10-04 to 2100-12-31")
    return when


# --- client tools -----------------------------------------------------------------------

def client_action(name: str, args: dict[str, Any]) -> dict[str, Any]:
    """The browser action for one client tool call, or AssistantToolError."""
    if name == "set_layer":
        layer_id = _text_arg(args, "id")
        on = _bool_arg(args, "on", True)
        entry = datalayers.get_layer(layer_id)
        if not_for_the_assistant(layer_id, entry or ""):
            raise AssistantToolError(PERSONS_ONLY)
        if entry is not None:
            return {"type": "set_layer", "id": layer_id, "on": on, "kind": "data",
                    "name": str(entry.get("name") or layer_id)}
        if layer_id in page_layers():
            return {"type": "set_layer", "id": layer_id, "on": on, "kind": "page",
                    "name": layer_id}
        raise AssistantToolError(
            f"there is no layer {layer_id!r}; call find_layers for a data layer id, or "
            "use one of the page layers: " + ", ".join(page_layers()))
    if name == "set_basemap":
        wanted = _text_arg(args, "name")
        if not_for_the_assistant(wanted):
            raise AssistantToolError(PERSONS_ONLY)
        maps = basemaps()
        folded = _fold(wanted)
        for key, label in maps.items():
            if folded in (_fold(key), _fold(label)):
                return {"type": "set_basemap", "name": key, "label": label}
        raise AssistantToolError(
            f"there is no basemap {wanted!r}; choose one of " + ", ".join(maps))
    if name == "set_time":
        when = parse_time(_text_arg(args, "iso"))
        if when is None:
            return {"type": "set_time", "live": True}
        return {"type": "set_time", "live": False,
                "iso": when.replace(microsecond=0).strftime("%Y-%m-%dT%H:%M:%SZ")}
    if name == "look":
        return {"type": "look"}
    raise AssistantToolError(f"{name!r} is not a client tool")


# --- server tools -----------------------------------------------------------------------

async def _search_place(query: str, limit: int = PLACE_LIMIT) -> list[dict[str, Any]]:
    """Nominatim matches through the omnibox's cached, paced place search."""
    from sda.routes.search import parse_coordinate, search_places

    point = parse_coordinate(query)
    if point is not None:
        return [{"name": query, "detail": "coordinates", "lat": point[0], "lon": point[1],
                 "type": "coordinate"}]
    rows, status = await search_places(query, limit)
    if status != "ok":
        raise AssistantToolError(PLACE_SEARCH_DOWN)
    out = []
    for row in rows[:limit]:
        if row.get("lat") is None or row.get("lon") is None:
            continue
        out.append({"name": row["name"], "detail": row["detail"], "lat": row["lat"],
                    "lon": row["lon"], "type": row["extra"].get("type") or "place"})
    return out


async def search_place(args: dict[str, Any]) -> dict[str, Any]:
    query = _text_arg(args, "query", min_len=2)
    results = await _search_place(query)
    out: dict[str, Any] = {"query": query, "results": results, "count": len(results),
                           "source": NOMINATIM_CREDIT}
    if not results:
        out["note"] = f"No place called {query!r} was found."
    return out


def _box(lat: float, lon: float, category: str) -> tuple[float, float, float, float]:
    """A square box around the point, a quarter of the category's widest box a side."""
    half = places.max_span_deg(category) / 4.0
    lon_half = min(half / max(math.cos(math.radians(lat)), 0.2),
                   places.max_span_deg(category) / 2.0 - 1e-6)
    south, north = max(-90.0, lat - half), min(90.0, lat + half)
    west, east = lon - lon_half, lon + lon_half
    west = west + 360.0 if west < -180.0 else west
    east = east - 360.0 if east > 180.0 else east
    return south, west, north, east


async def nearby(args: dict[str, Any]) -> dict[str, Any]:
    category = _text_arg(args, "category")
    if category not in places.CATEGORIES:
        names = ", ".join(sorted(places.CATEGORIES))
        raise AssistantToolError(f"unknown category {category!r}; choose one of {names}")
    lat = _number_arg(args, "lat", -90.0, 90.0)
    lon = _number_arg(args, "lon", -180.0, 180.0)
    found = await places.lookup(category, *_box(lat, lon, category))
    rows = []
    for place in found.get("places") or []:
        distance = knowledge.distance_m(lat, lon, place["lat"], place["lon"])
        row = {"name": place.get("name") or place.get("kind") or category,
               "kind": place.get("kind"), "lat": place["lat"], "lon": place["lon"],
               "distance_m": round(distance)}
        for key in ("hours", "address", "phone", "website", "cuisine"):
            if place.get(key):
                row[key] = place[key]
        rows.append(row)
    rows.sort(key=lambda r: r["distance_m"])
    if not rows and found.get("error"):
        raise AssistantToolError(str(found["error"]))
    return {"category": category, "name": found.get("name", category),
            "count": len(rows), "shown": min(len(rows), NEARBY_LIMIT),
            "places": rows[:NEARBY_LIMIT], "source": found.get("attribution", "")}


#: (mode, from, to) as the model sent them -> the action that draws the found route.
_routes: OrderedDict[tuple[str, str, str], dict[str, Any]] = OrderedDict()
_routes_lock = threading.Lock()


def _route_key(args: dict[str, Any]) -> tuple[str, str, str]:
    return (str(args.get("mode") or ""), " ".join(str(args.get("from") or "").split()),
            " ".join(str(args.get("to") or "").split()))


def _remember_route(key: tuple[str, str, str], action: dict[str, Any]) -> None:
    with _routes_lock:
        _routes[key] = action
        _routes.move_to_end(key)
        while len(_routes) > _ROUTES_KEPT:
            _routes.popitem(last=False)


def clear_routes() -> None:
    with _routes_lock:
        _routes.clear()


def _duration_words(seconds: float) -> str:
    minutes = round(seconds / 60.0)
    if minutes < 60:
        return f"{minutes} min"
    return f"{minutes // 60} h {minutes % 60} min"


async def _endpoint(args: dict[str, Any], key: str) -> dict[str, Any]:
    query = _text_arg(args, key, min_len=2)
    hits = await _search_place(query, 1)
    if not hits:
        raise AssistantToolError(f"no place called {query!r} was found for {key}")
    hit = hits[0]
    return {"name": hit["name"], "detail": hit["detail"], "lat": hit["lat"], "lon": hit["lon"]}


async def find_directions(args: dict[str, Any]) -> dict[str, Any]:
    mode = _text_arg(args, "mode")
    if mode not in directions.MODES:
        raise AssistantToolError("mode must be one of " + ", ".join(directions.MODES))
    start = await _endpoint(args, "from")
    end = await _endpoint(args, "to")
    try:
        found, _cached = await directions.route(
            mode, [(start["lon"], start["lat"]), (end["lon"], end["lat"])])
    except directions.DirectionsError as err:
        raise AssistantToolError(err.detail) from err
    out: dict[str, Any] = {
        "mode": mode, "from": start, "to": end,
        "distance_m": round(found.distance_m),
        "distance": directions.format_distance(found.distance_m),
        "duration_s": round(found.duration_s),
        "duration": _duration_words(found.duration_s),
        "steps": [{"instruction": s.instruction, "distance_m": round(s.distance_m)}
                  for s in found.steps[:STEP_LIMIT]],
        "step_count": len(found.steps),
        "source": found.source, "attribution": found.attribution,
        "drawn_on_globe": True,
    }
    if mode == "transit":
        out["legs"] = [{key: value for key, value in leg.items() if key != "geometry"}
                       for leg in found.to_dict()["legs"]]
    if mode == "hike":
        out["ascent_m"] = round(found.ascent_m or 0.0)
        out["descent_m"] = round(found.descent_m or 0.0)
        out["walking_time_rule"] = found.extra.get("walking_time", {}).get("rule")
        out["hardest_grade"] = found.extra.get("hardest")
    if found.note:
        out["note"] = found.note
    _remember_route(_route_key(args), {
        "type": "show_route", "mode": mode,
        "from": {"name": start["name"], "lat": start["lat"], "lon": start["lon"]},
        "to": {"name": end["name"], "lat": end["lat"], "lon": end["lon"]},
    })
    return out


async def wiki_nearby(args: dict[str, Any]) -> dict[str, Any]:
    lat = _number_arg(args, "lat", -90.0, 90.0)
    lon = _number_arg(args, "lon", -180.0, 180.0)
    found = await knowledge.nearby(lat, lon, WIKI_RADIUS_M)
    articles = found.get("articles") or []
    if not articles and found.get("error"):
        raise AssistantToolError(str(found["error"]))
    rows = [{"title": a["title"], "lat": a["lat"], "lon": a["lon"], "distance_m": a["dist_m"],
             "kind": a.get("kind"), "url": knowledge.page_url(a["title"])}
            for a in articles[:WIKI_LIMIT]]
    return {"count": len(articles), "shown": len(rows), "articles": rows,
            "radius_m": WIKI_RADIUS_M, "source": found.get("attribution", "")}


async def find_layers(args: dict[str, Any]) -> dict[str, Any]:
    query = _text_arg(args, "query")
    layers = datalayers.find_layers(query, LAYER_LIMIT)
    out: dict[str, Any] = {"query": query, "count": len(layers), "layers": layers}
    if layers:
        out["next"] = "Switch one on with set_layer(id, on=true)."
    else:
        out["note"] = f"No data layer matches {query!r}; try a broader word."
    return out


_SERVER: dict[str, Callable[[dict[str, Any]], Awaitable[dict[str, Any]]]] = {
    "search_place": search_place,
    "nearby": nearby,
    "directions": find_directions,
    "wiki_nearby": wiki_nearby,
    "find_layers": find_layers,
}


def _run(fn: Callable[[dict[str, Any]], Awaitable[dict[str, Any]]],
         args: dict[str, Any]) -> dict[str, Any]:
    """Run an async tool from sync code: on the app's loop from a worker thread, else alone."""
    async def call() -> dict[str, Any]:
        return await fn(args)

    no_loop = getattr(anyio, "NoEventLoopError", RuntimeError)
    try:
        return anyio.from_thread.run(call)
    except no_loop:
        return asyncio.run(call())


def call_tool(name: str, args: dict[str, Any]) -> dict[str, Any]:
    """Run one assistant tool. Client tools give their queued action, server tools data."""
    if name in CLIENT_TOOLS:
        action = client_action(name, args)
        return {"client_action": action, "executed": False,
                "detail": "Queued for the user's globe; the server did not change anything."}
    fn = _SERVER.get(name)
    if fn is None:
        raise AssistantToolError(f"unknown assistant tool {name!r}")
    return _run(fn, args)


# --- MCP wrapping -----------------------------------------------------------------------

def _rpc_result(request_id: Any, text: str, is_error: bool) -> dict[str, Any]:
    return {"jsonrpc": "2.0", "id": request_id,
            "result": {"content": [{"type": "text", "text": text}], "isError": is_error}}


def handle(message: Any, base: Callable[[Any], dict[str, Any] | None]) -> dict[str, Any] | None:
    """``base`` (mcp_server.handle_message) with the assistant tools added.

    ``tools/list`` gains :func:`tool_specs`; a ``tools/call`` naming one of them runs
    here; every other message is ``base``'s answer unchanged.
    """
    method = message.get("method") if isinstance(message, dict) else None
    if method == "tools/call":
        raw_params = message.get("params")
        params: dict[str, Any] = raw_params if isinstance(raw_params, dict) else {}
        name = params.get("name")
        if isinstance(name, str) and name in TOOL_NAMES:
            raw = params.get("arguments")
            arguments = raw if isinstance(raw, dict) else {}
            try:
                result = call_tool(name, arguments)
            except AssistantToolError as exc:
                return _rpc_result(message.get("id"), f"Tool error: {exc}", True)
            except Exception as exc:  # a source failed in a way nobody wrote a sentence for
                return _rpc_result(
                    message.get("id"), f"Tool error: {name} failed ({type(exc).__name__}).", True)
            return _rpc_result(
                message.get("id"), json.dumps(result, indent=2, sort_keys=True), False)
    answer = base(message)
    if method == "tools/list" and isinstance(answer, dict):
        listed = answer.get("result")
        if isinstance(listed, dict) and isinstance(listed.get("tools"), list):
            taken = {t.get("name") for t in listed["tools"] if isinstance(t, dict)}
            listed["tools"].extend(t for t in tool_specs() if t["name"] not in taken)
    return answer


def action_for(name: str, args: dict[str, Any], ok: bool) -> tuple[dict[str, Any] | None, bool]:
    """(action for the browser or None, whether the call counts as ok) for one tool use.

    Client tools are validated again from the child's arguments. A directions call that
    succeeded gives the route this process actually found, never one the child described.
    """
    if name in CLIENT_TOOLS:
        try:
            return client_action(name, args), True
        except AssistantToolError:
            return None, False
    if name == "directions" and ok:
        with _routes_lock:
            found = _routes.get(_route_key(args))
        return (dict(found) if found is not None else None), ok
    return None, ok
