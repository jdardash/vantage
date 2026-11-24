"""Directions for the globe on free routers: drive, walk, cycle and transit.

Road routes come from the FOSSGIS OSRM servers at routing.openstreetmap.de
(one server per profile: car, foot, bike; OpenStreetMap data, ODbL). Transit
plans come from Transitous (api.transitous.org), the community MOTIS service
that merges the timetables operators publish as GTFS. Both are keyless,
volunteer-run and ask for fair use, so every call waits its turn per host
through ``sda.hostthrottle`` and answers are cached.

OSRM gives maneuvers, not sentences; ``osrm_instruction`` phrases them in the
vocabulary of OSRM's own text-instructions package (adapted from
bilawalsidhu/gods-eye-view src/data/routeSteps.js, MIT). A router that finds
no way between the points, is busy or does not answer becomes a
``DirectionsError`` carrying the HTTP status and a sentence for the user.
"""

from __future__ import annotations

import math
import time
from collections.abc import Mapping, Sequence
from dataclasses import asdict, dataclass, field, replace
from datetime import UTC, datetime
from typing import Any
from urllib.parse import urlencode

import httpx

from sda import hostthrottle

OSRM_BASE = "https://routing.openstreetmap.de"
OSRM_HOST = "routing.openstreetmap.de"
OSRM_PROFILES = {"drive": "routed-car", "walk": "routed-foot", "cycle": "routed-bike"}
TRANSITOUS_URL = "https://api.transitous.org/api/v5/plan"
TRANSITOUS_HOST = "api.transitous.org"
USER_AGENT = "vantage/0.2 (worldview directions)"
MODES = ("drive", "walk", "cycle", "transit")

OSRM_SOURCE = "FOSSGIS OSRM (routing.openstreetmap.de)"
OSRM_ATTRIBUTION = (
    "Routes: OSRM on the FOSSGIS servers, map data OpenStreetMap contributors (ODbL)"
)
TRANSIT_SOURCE = "Transitous (api.transitous.org)"
TRANSIT_ATTRIBUTION = (
    "Transit: Transitous (MOTIS) with each operator's published timetables; "
    "walking on OpenStreetMap contributors (ODbL)"
)

BUSY = "The free routing server is busy; try again in a minute"
DOWN = "The free routing server did not answer; try again in a minute"
TOO_BIG = "That route is too long for the free routing server; try points closer together"
TRANSIT_ENDS_ONLY = (
    "Transit plans go from the first point to the last; the stops in between were left out."
)

CACHE_TTL_S = {"drive": 3600.0, "walk": 3600.0, "cycle": 3600.0, "transit": 300.0}
CACHE_MAX = 256
TIMEOUT_S = 20.0
MAX_STEPS = 400
EARTH_RADIUS_M = 6_371_008.8  # mean radius; leg lengths for display only

# Swapped by the tests for an httpx.MockTransport.
_transport: httpx.AsyncBaseTransport | None = None


class DirectionsError(Exception):
    """A router failure the user reads: ``status`` for HTTP, ``detail`` the sentence."""

    def __init__(self, status: int, detail: str) -> None:
        super().__init__(detail)
        self.status = status
        self.detail = detail


@dataclass(frozen=True)
class Step:
    instruction: str
    distance_m: float
    duration_s: float
    lon: float
    lat: float


@dataclass(frozen=True)
class Leg:
    mode: str
    name: str
    depart: datetime | None
    arrive: datetime | None
    geometry: list[list[float]]
    from_name: str = ""
    to_name: str = ""
    headsign: str = ""
    agency: str = ""
    color: str = ""
    stops: int = 0
    distance_m: float = 0.0
    duration_s: float = 0.0


@dataclass(frozen=True)
class Route:
    mode: str
    distance_m: float
    duration_s: float
    geometry: list[list[float]]
    steps: list[Step]
    legs: list[Leg]
    source: str
    attribution: str
    note: str | None = None
    extra: dict[str, Any] = field(default_factory=dict)

    def to_dict(self) -> dict[str, Any]:
        """JSON-ready: datetimes as ISO 8601 UTC with a Z."""
        out = asdict(self)
        for leg in out["legs"]:
            for key in ("depart", "arrive"):
                if isinstance(leg[key], datetime):
                    leg[key] = _iso(leg[key])
        return out


def _iso(t: datetime) -> str:
    return t.astimezone(UTC).strftime("%Y-%m-%dT%H:%M:%SZ")


# ---------------------------------------------------------------- wording


def format_distance(metres: float) -> str:
    """"850 m" (to 10 m), "12.4 km", "245 km" from 100 km up."""
    m = max(0.0, float(metres))
    if m < 995:
        return f"{max(10, int(math.floor(m / 10 + 0.5)) * 10)} m"
    km = m / 1000
    if km < 99.95:
        return f"{km:.1f} km"
    return f"{int(math.floor(km + 0.5)):,} km"


_DIRECTION_WORDS = {
    "left": "left", "right": "right", "slight left": "slightly left",
    "slight right": "slightly right", "sharp left": "sharply left",
    "sharp right": "sharply right", "straight": "straight", "uturn": "around",
}
_COMPASS = ("north", "northeast", "east", "southeast", "south", "southwest", "west", "northwest")


def _mapping(value: Any) -> Mapping[str, Any]:
    return value if isinstance(value, Mapping) else {}


def _text(value: Any) -> str:
    return value.strip() if isinstance(value, str) else ""


def _road(step: Mapping[str, Any]) -> str:
    """"Name (Ref)", "Name", "Ref" or ""."""
    name, ref = _text(step.get("name")), _text(step.get("ref"))
    if name and ref and ref not in name:
        return f"{name} ({ref})"
    return name or ref


def _ordinal(n: Any) -> str | None:
    if isinstance(n, bool) or not isinstance(n, int) or n < 1:
        return None
    suffix = "th" if 11 <= n % 100 <= 13 else {1: "st", 2: "nd", 3: "rd"}.get(n % 10, "th")
    return f"{n}{suffix}"


def _compass(bearing: Any) -> str:
    try:
        b = float(bearing)
    except (TypeError, ValueError):
        return ""
    if not math.isfinite(b):
        return ""
    return _COMPASS[int(math.floor((b % 360) / 45 + 0.5)) % 8]


def _directed(prefix: str, modifier: str, onto: str) -> str:
    word = _DIRECTION_WORDS.get(modifier, modifier)
    if word in ("left", "right"):
        return f"{prefix} on the {word}{onto}"
    if word and word != "straight":
        return f"{prefix} {word}{onto}"
    return f"{prefix}{onto}"


def osrm_instruction(step: Mapping[str, Any]) -> str:
    """One English sentence for an OSRM route step."""
    man = _mapping(step.get("maneuver"))
    kind = _text(man.get("type")).lower()
    modifier = _text(man.get("modifier")).lower()
    word = _DIRECTION_WORDS.get(modifier, modifier)
    road = _road(step)
    onto = f" onto {road}" if road else ""
    if kind == "depart":
        heading = _compass(man.get("bearing_after"))
        head = f"Head {heading}" if heading else "Head out"
        return f"{head} on {road}" if road else head
    if kind == "arrive":
        return "Arrive at your destination"
    if kind == "turn":
        if modifier == "uturn":
            return f"Make a U-turn{onto}"
        if modifier == "straight":
            return f"Continue straight{onto}"
        return f"Turn {word}{onto}" if word else f"Turn{onto}"
    if kind in ("new name", "continue", "notification", "") or kind not in _KNOWN:
        if modifier == "uturn":
            return f"Make a U-turn{onto}"
        if road:
            if kind == "continue" and word and word != "straight":
                return f"Continue {word}{onto}"
            if kind == "continue":
                return f"Continue straight{onto}"
            return f"Continue{onto}"
        dist = step.get("distance")
        if isinstance(dist, (int, float)) and not isinstance(dist, bool) and dist > 0:
            return f"Continue for {format_distance(dist)}"
        return "Continue"
    if kind == "end of road":
        return (f"At the end of the road, turn {word}{onto}" if word
                else f"At the end of the road, continue{onto}")
    if kind == "fork":
        return f"Keep {word} at the fork{onto}" if word else f"Continue at the fork{onto}"
    if kind == "merge":
        return f"Merge {word}{onto}" if word else f"Merge{onto}"
    if kind == "on ramp":
        return _directed("Take the ramp", modifier, onto)
    if kind == "off ramp":
        return _directed("Take the exit", modifier, onto)
    if kind in ("roundabout", "rotary"):
        exit_ = _ordinal(man.get("exit"))
        return (f"At the roundabout, take the {exit_} exit{onto}" if exit_
                else f"Enter the roundabout{onto}")
    if kind == "roundabout turn":
        return (f"At the roundabout, turn {word}{onto}" if word
                else f"At the roundabout, continue{onto}")
    if kind in ("exit roundabout", "exit rotary"):
        return f"Exit the roundabout{onto}"
    # use lane
    lane = "left" if "left" in modifier else "right" if "right" in modifier else ""
    return f"Use the {lane} lane{onto}" if lane else f"Continue{onto}"


_KNOWN = {
    "depart", "arrive", "turn", "new name", "continue", "notification", "end of road",
    "fork", "merge", "on ramp", "off ramp", "roundabout", "rotary", "roundabout turn",
    "exit roundabout", "exit rotary", "use lane",
}


# ---------------------------------------------------------------- geometry


def _lonlat(p: Any) -> list[float] | None:
    if not isinstance(p, Sequence) or isinstance(p, str) or len(p) < 2:
        return None
    try:
        lon, lat = float(p[0]), float(p[1])
    except (TypeError, ValueError):
        return None
    if not (math.isfinite(lon) and math.isfinite(lat)):
        return None
    if not (-180.0 <= lon <= 180.0 and -90.0 <= lat <= 90.0):
        return None
    return [round(lon, 6), round(lat, 6)]


def _line(coords: Any) -> list[list[float]]:
    if not isinstance(coords, list):
        return []
    return [p for p in (_lonlat(c) for c in coords) if p is not None]


def decode_polyline(encoded: str, precision: int = 5) -> list[list[float]]:
    """Google's encoded polyline as [[lon, lat], ...] (MOTIS uses precision 6 or 7)."""
    factor = 10.0 ** precision
    out: list[list[float]] = []
    index = lat = lon = 0
    n = len(encoded)
    while index < n:
        deltas = []
        for _ in range(2):
            shift = result = 0
            while True:
                if index >= n:
                    return out
                b = ord(encoded[index]) - 63
                index += 1
                result |= (b & 0x1F) << shift
                shift += 5
                if b < 0x20:
                    break
            deltas.append(~(result >> 1) if result & 1 else result >> 1)
        lat += deltas[0]
        lon += deltas[1]
        out.append([round(lon / factor, 7), round(lat / factor, 7)])
    return out


def line_length_m(line: Sequence[Sequence[float]]) -> float:
    """Great-circle length of a [lon, lat] line on a sphere of the mean radius."""
    total = 0.0
    for a, b in zip(line, line[1:], strict=False):
        lon1, lat1, lon2, lat2 = map(math.radians, (a[0], a[1], b[0], b[1]))
        h = (math.sin((lat2 - lat1) / 2) ** 2
             + math.cos(lat1) * math.cos(lat2) * math.sin((lon2 - lon1) / 2) ** 2)
        total += 2 * EARTH_RADIUS_M * math.asin(min(1.0, math.sqrt(h)))
    return total


def _join(lines: Sequence[list[list[float]]]) -> list[list[float]]:
    out: list[list[float]] = []
    for line in lines:
        for p in line:
            if not out or out[-1] != p:
                out.append(p)
    return out


def _num(value: Any, default: float = 0.0) -> float:
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        return default
    v = float(value)
    return v if math.isfinite(v) else default


# ---------------------------------------------------------------- OSRM


def parse_osrm(data: Any, mode: str) -> Route | None:
    """The first OSRM route, or None when ``code`` is not Ok or there is no route."""
    if not isinstance(data, Mapping) or data.get("code") != "Ok":
        return None
    routes = data.get("routes")
    if not isinstance(routes, list) or not routes or not isinstance(routes[0], Mapping):
        return None
    route = routes[0]
    geometry = _line(_mapping(route.get("geometry")).get("coordinates"))
    if len(geometry) < 2:
        return None
    raw_legs = [leg for leg in route.get("legs") or [] if isinstance(leg, Mapping)]
    steps: list[Step] = []
    legs: list[Leg] = []
    for i, leg in enumerate(raw_legs):
        last = i == len(raw_legs) - 1
        leg_lines: list[list[list[float]]] = []
        for raw in leg.get("steps") or []:
            if not isinstance(raw, Mapping):
                continue
            leg_lines.append(_line(_mapping(raw.get("geometry")).get("coordinates")))
            man = _mapping(raw.get("maneuver"))
            at = _lonlat(man.get("location"))
            if at is None:
                continue
            text = osrm_instruction(raw)
            if not last and man.get("type") == "arrive":
                text = text.replace("your destination", f"stop {i + 1}", 1)
            if len(steps) < MAX_STEPS:
                steps.append(Step(text, round(_num(raw.get("distance")), 1),
                                  round(_num(raw.get("duration")), 1), at[0], at[1]))
        legs.append(Leg(
            mode=mode, name=_text(leg.get("summary")), depart=None, arrive=None,
            geometry=_join(leg_lines), distance_m=round(_num(leg.get("distance")), 1),
            duration_s=round(_num(leg.get("duration")), 1),
        ))
    return Route(
        mode=mode, distance_m=round(_num(route.get("distance")), 1),
        duration_s=round(_num(route.get("duration")), 1), geometry=geometry, steps=steps,
        legs=legs, source=OSRM_SOURCE, attribution=OSRM_ATTRIBUTION,
    )


# ---------------------------------------------------------------- Transitous


def _time(value: Any) -> datetime | None:
    if not isinstance(value, str) or not value:
        return None
    try:
        t = datetime.fromisoformat(value.replace("Z", "+00:00"))
    except ValueError:
        return None
    return t.astimezone(UTC) if t.tzinfo else t.replace(tzinfo=UTC)


def _place(p: Any) -> tuple[str, list[float] | None]:
    if not isinstance(p, Mapping):
        return "", None
    name = _text(p.get("name"))
    return name, _lonlat([p.get("lon"), p.get("lat")])


def _leg_geometry(leg: Mapping[str, Any]) -> list[list[float]]:
    geo = leg.get("legGeometry")
    if not isinstance(geo, Mapping) or not isinstance(geo.get("points"), str):
        return []
    try:
        precision = int(geo.get("precision", 6))
    except (TypeError, ValueError):
        precision = 6
    return _line(decode_polyline(geo["points"], precision))


def _color(raw: Any) -> str:
    text = _text(raw).lstrip("#")
    if len(text) == 6 and all(c in "0123456789abcdefABCDEF" for c in text):
        return "#" + text.lower()
    return ""


def parse_transit(data: Any) -> Route | None:
    """The first Transitous itinerary, or None when the plan has none."""
    if not isinstance(data, Mapping):
        return None
    its = data.get("itineraries")
    if not isinstance(its, list) or not its or not isinstance(its[0], Mapping):
        return None
    it = its[0]
    legs: list[Leg] = []
    steps: list[Step] = []
    lines: list[list[list[float]]] = []
    end_at: list[float] | None = None
    for raw in it.get("legs") or []:
        if not isinstance(raw, Mapping):
            continue
        mode = _text(raw.get("mode")).upper() or "TRANSIT"
        line = _leg_geometry(raw)
        from_name, from_at = _place(raw.get("from"))
        to_name, to_at = _place(raw.get("to"))
        start = from_at or (line[0] if line else None)
        end_at = to_at or (line[-1] if line else end_at)
        dist = _num(raw.get("distance"), line_length_m(line))
        dur = _num(raw.get("duration"))
        to_label = "your destination" if to_name in ("", "END") else to_name
        from_label = "" if from_name in ("", "START") else from_name
        transit = mode not in ("WALK", "BIKE", "CAR", "RENTAL", "FLEX", "ODM")
        name = (_text(raw.get("displayName")) or _text(raw.get("routeShortName"))
                or _text(raw.get("routeLongName")) or mode.title()) if transit else mode.title()
        stops = 0
        if transit:
            inter = raw.get("intermediateStops")
            stops = (len(inter) if isinstance(inter, list) else 0) + 1
        leg = Leg(
            mode=mode, name=name, depart=_time(raw.get("startTime")),
            arrive=_time(raw.get("endTime")), geometry=line, from_name=from_label,
            to_name="" if to_label == "your destination" else to_label,
            headsign=_text(raw.get("headsign")), agency=_text(raw.get("agencyName")),
            color=_color(raw.get("routeColor")), stops=stops, distance_m=round(dist, 1),
            duration_s=round(dur, 1),
        )
        legs.append(leg)
        lines.append(line)
        if start is None:
            continue
        if transit:
            towards = f" towards {leg.headsign}" if leg.headsign else ""
            steps.append(Step(f"Take the {name}{towards}", round(dist, 1), round(dur, 1),
                              start[0], start[1]))
            if end_at is not None:
                count = f" after {stops} stop{'s' if stops != 1 else ''}" if stops else ""
                steps.append(Step(f"Get off at {to_label}{count}", 0.0, 0.0, end_at[0], end_at[1]))
        else:
            verb = {"WALK": "Walk", "BIKE": "Cycle"}.get(mode, "Go")
            steps.append(Step(f"{verb} {format_distance(dist)} to {to_label}", round(dist, 1),
                              round(dur, 1), start[0], start[1]))
    if not legs:
        return None
    if end_at is not None:
        steps.append(Step("Arrive at your destination", 0.0, 0.0, end_at[0], end_at[1]))
    geometry = _join(lines)
    if len(geometry) < 2:
        return None
    return Route(
        mode="transit", distance_m=round(sum(leg.distance_m for leg in legs), 1),
        duration_s=_num(it.get("duration"), sum(leg.duration_s for leg in legs)),
        geometry=geometry, steps=steps, legs=legs, source=TRANSIT_SOURCE,
        attribution=TRANSIT_ATTRIBUTION,
        extra={"transfers": int(_num(it.get("transfers"))),
               "alternatives": max(0, len(its) - 1)},
    )


# ---------------------------------------------------------------- fetching

# key -> (monotonic time, route)
_cache: dict[tuple[Any, ...], tuple[float, Route]] = {}


def clear_cache() -> None:
    """Forget every cached route (tests)."""
    _cache.clear()


async def fetch_json(url: str, host: str) -> tuple[int, Any]:
    """(HTTP status, parsed JSON or None); status 0 when the server did not answer."""
    await hostthrottle.wait_turn(host)
    try:
        async with httpx.AsyncClient(timeout=TIMEOUT_S, headers={"User-Agent": USER_AGENT},
                                     transport=_transport) as client:
            resp = await client.get(url)
    except httpx.HTTPError:
        return 0, None
    try:
        return resp.status_code, resp.json()
    except ValueError:
        return resp.status_code, None


def osrm_url(mode: str, points: Sequence[Sequence[float]]) -> str:
    coords = ";".join(f"{float(p[0]):.6f},{float(p[1]):.6f}" for p in points)
    return (f"{OSRM_BASE}/{OSRM_PROFILES[mode]}/route/v1/driving/{coords}"
            "?overview=full&geometries=geojson&steps=true")


def transit_url(start: Sequence[float], end: Sequence[float], depart: datetime) -> str:
    query = urlencode({
        "fromPlace": f"{float(start[1]):.6f},{float(start[0]):.6f}",
        "toPlace": f"{float(end[1]):.6f},{float(end[0]):.6f}",
        "time": _iso(depart),
    })
    return f"{TRANSITOUS_URL}?{query}"


def no_route(mode: str) -> DirectionsError:
    text = f"No route between these points by {mode}"
    if mode == "transit":
        text += " (Transitous has no timetable here, or no service at that time)"
    return DirectionsError(404, text)


def _check_status(status: int, body: Any) -> None:
    if status == 429:
        raise DirectionsError(503, BUSY)
    if status == 0 or status >= 500 or not isinstance(body, Mapping):
        raise DirectionsError(503, DOWN)


async def route(
    mode: str, points: Sequence[Sequence[float]], depart: datetime | None = None
) -> tuple[Route, bool]:
    """(route, came from cache) for 2 to 10 [lon, lat] points, or a DirectionsError."""
    if mode not in MODES:
        raise DirectionsError(400, f"Unknown travel mode {mode!r}")
    if not 2 <= len(points) <= 10:
        raise DirectionsError(400, "Directions take 2 to 10 points")
    pts = [(round(float(p[0]), 6), round(float(p[1]), 6)) for p in points]
    when = (depart or datetime.now(UTC)).astimezone(UTC).replace(second=0, microsecond=0)
    key: tuple[Any, ...] = (mode, tuple(pts), _iso(when) if mode == "transit" else None)
    hit = _cache.get(key)
    if hit is not None and time.monotonic() - hit[0] < CACHE_TTL_S[mode]:
        return hit[1], True

    if mode == "transit":
        status, body = await fetch_json(transit_url(pts[0], pts[-1], when), TRANSITOUS_HOST)
        if status == 429:
            raise DirectionsError(503, BUSY)
        if 400 <= status < 500:
            raise no_route(mode)
        _check_status(status, body)
        found = parse_transit(body)
        if found is None:
            raise no_route(mode)
        if len(pts) > 2:
            found = replace(found, note=TRANSIT_ENDS_ONLY)
    else:
        status, body = await fetch_json(osrm_url(mode, pts), OSRM_HOST)
        _check_status(status, body)
        code = body.get("code")
        if code in ("NoRoute", "NoSegment", "InvalidOptions"):
            raise no_route(mode)
        if code == "TooBig":
            raise DirectionsError(400, TOO_BIG)
        if code != "Ok":
            raise DirectionsError(503, DOWN)
        found = parse_osrm(body, mode)
        if found is None:
            raise no_route(mode)

    if len(_cache) >= CACHE_MAX:
        _cache.pop(next(iter(_cache)))
    _cache[key] = (time.monotonic(), found)
    return found, False
