"""Directions for the globe on free routers: drive, walk, cycle, hike and transit.

Road routes come from the FOSSGIS OSRM servers at routing.openstreetmap.de
(one server per profile: car, foot, bike; OpenStreetMap data, ODbL). Hiking
routes come from the public BRouter server at brouter.de (MIT, OpenStreetMap
paths and trails with heights) on its hiking-mountain or trekking profile; the
walking time is ours, from Naismith's rule with Tranter's correction. Transit
plans come from Transitous (api.transitous.org), the community MOTIS service
that merges the timetables operators publish as GTFS. Both are keyless,
volunteer-run and ask for fair use, so every call waits its turn per host
through ``sda.hostthrottle`` (BRouter two seconds apart) and answers are cached.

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
BROUTER_URL = "https://brouter.de/brouter"
BROUTER_HOST = "brouter.de"
HIKE_PROFILES = ("hiking-mountain", "trekking")
USER_AGENT = "vantage/0.2 (worldview directions)"
MODES = ("drive", "walk", "cycle", "hike", "transit")
# Seconds between calls per host; the rest wait the hostthrottle default.
HOST_GAP_S = {BROUTER_HOST: 2.0}

OSRM_SOURCE = "FOSSGIS OSRM (routing.openstreetmap.de)"
OSRM_ATTRIBUTION = (
    "Routes: OSRM on the FOSSGIS servers, map data OpenStreetMap contributors (ODbL)"
)
BROUTER_SOURCE = "BRouter (brouter.de)"
BROUTER_ATTRIBUTION = (
    "Hiking routes: BRouter (brouter.de, MIT) on OpenStreetMap paths and trails "
    "(OpenStreetMap contributors, ODbL), heights from BRouter's SRTM-based data files"
)
TRANSIT_SOURCE = "Transitous (api.transitous.org)"
TRANSIT_ATTRIBUTION = (
    "Transit: Transitous (MOTIS) with each operator's published timetables; "
    "walking on OpenStreetMap contributors (ODbL)"
)

BUSY = "The free routing server is busy; try again in a minute"
DOWN = "The free routing server did not answer; try again in a minute"
TOO_BIG = "That route is too long for the free routing server; try points closer together"
NO_TRAIL_DATA = (
    "No hiking route here: BRouter has no trail data for this area (open sea or outside its map)"
)
NO_TRAIL = (
    "No hiking route between these points: BRouter found no mapped path or trail joining "
    "them; move a point onto or near a trail"
)
TRANSIT_ENDS_ONLY = (
    "Transit plans go from the first point to the last; the stops in between were left out."
)

CACHE_TTL_S = {"drive": 3600.0, "walk": 3600.0, "cycle": 3600.0, "hike": 3600.0,
               "transit": 300.0}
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
    ascent_m: float | None = None
    descent_m: float | None = None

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


# ---------------------------------------------------------------- walking time

# Naismith (1892): one hour for every 5 km forward plus one for every 600 m up.
NAISMITH_M_PER_H = 5000.0
NAISMITH_CLIMB_M_PER_H = 600.0
# Tranter's corrections: Naismith's hours (columns) to expected hours for a walker
# whose fitness is the minutes taken to climb 300 m over 800 m (rows). Past the
# end of a row the table says the walk is too much to be attempted in a day.
TRANTER_NAISMITH_H = (2, 3, 4, 5, 6, 7, 8, 9, 10, 12, 14, 16, 18, 20, 22, 24)
TRANTER_TABLE: dict[int, tuple[float, ...]] = {
    15: (1, 1.5, 2, 2.75, 3.5, 4.5, 5.5, 6.75, 7.75, 10, 12.5, 14.5, 17, 19.5, 22, 24),
    20: (1.25, 2.25, 3.25, 4.5, 5.5, 6.5, 7.75, 8.75, 10, 12.5, 15, 17.5, 20, 23, 25),
    25: (1.5, 3, 4.25, 5.5, 7, 8.5, 10, 11.5, 13.25, 15, 17.5),
    30: (2, 3.5, 5, 6.75, 8.5, 10.5, 12.5, 14.5),
    40: (2.75, 4.25, 5.75, 7.5, 9.5, 11.5),
    50: (3.25, 4.75, 6.5, 8.5),
}
FITNESS_LEVELS = tuple(sorted(TRANTER_TABLE))
DEFAULT_FITNESS = 25
CLIMB_THRESHOLD_M = 5.0
WALKING_RULE = (
    "Naismith's rule (1 h per 5 km plus 1 h per 600 m of ascent) with Tranter's "
    "correction for fitness {fitness} min (the minutes to climb 300 m over 800 m)"
)
BEYOND_TRANTER = (
    "Beyond Tranter's table at fitness {fitness} min (too much for one day); "
    "the time shown is Naismith's"
)


def naismith_s(distance_m: float, ascent_m: float) -> float:
    """Naismith's walking time in seconds: 5 km/h plus an hour per 600 m of ascent."""
    hours = (max(0.0, distance_m) / NAISMITH_M_PER_H
             + max(0.0, ascent_m) / NAISMITH_CLIMB_M_PER_H)
    return hours * 3600.0


def tranter_s(naismith_seconds: float, fitness: int = DEFAULT_FITNESS) -> float | None:
    """Tranter's corrected time in seconds, interpolated in his table, or None past its end."""
    row = TRANTER_TABLE.get(fitness)
    if row is None:
        raise ValueError(f"fitness must be one of {FITNESS_LEVELS}")
    hours = max(0.0, naismith_seconds) / 3600.0
    xs = (0.0, *TRANTER_NAISMITH_H[:len(row)])
    ys = (0.0, *row)
    if hours > xs[-1]:
        return None
    for i in range(1, len(xs)):
        if hours <= xs[i]:
            frac = (hours - xs[i - 1]) / (xs[i] - xs[i - 1])
            return (ys[i - 1] + frac * (ys[i] - ys[i - 1])) * 3600.0
    return ys[-1] * 3600.0


def format_hours(seconds: float) -> str:
    """"3 h 0 min", "45 min"."""
    minutes = int(math.floor(max(0.0, seconds) / 60 + 0.5))
    if minutes < 60:
        return f"{minutes} min"
    return f"{minutes // 60} h {minutes % 60} min"


def climb(heights: Sequence[float], threshold_m: float = CLIMB_THRESHOLD_M) -> tuple[float, float]:
    """(ascent, descent) in metres, ignoring wiggles smaller than ``threshold_m``."""
    if not heights:
        return 0.0, 0.0
    ref = heights[0]
    up = down = 0.0
    for h in heights[1:]:
        if h - ref >= threshold_m:
            up += h - ref
            ref = h
        elif ref - h >= threshold_m:
            down += ref - h
            ref = h
    return up, down


def walking_time(route_: Route, fitness: int = DEFAULT_FITNESS) -> Route:
    """The hiking route timed by Naismith and Tranter for ``fitness``; the panel names the rule."""
    base = naismith_s(route_.distance_m, route_.ascent_m or 0.0)
    corrected = tranter_s(base, fitness)
    timing = {
        "rule": WALKING_RULE.format(fitness=fitness),
        "fitness_min": fitness,
        "naismith_s": round(base, 1),
        "tranter_s": None if corrected is None else round(corrected, 1),
        "note": BEYOND_TRANTER.format(fitness=fitness) if corrected is None else None,
    }
    extra = {**route_.extra, "walking_time": timing}
    return replace(route_, duration_s=round(base if corrected is None else corrected, 1),
                   extra=extra)


# ---------------------------------------------------------------- BRouter

# OpenStreetMap sac_scale values, easiest first, with the SAC grade.
SAC_GRADES = {
    "hiking": "T1", "mountain_hiking": "T2", "demanding_mountain_hiking": "T3",
    "alpine_hiking": "T4", "demanding_alpine_hiking": "T5", "difficult_alpine_hiking": "T6",
}
_WAY_WORDS = {
    "path": "path", "footway": "footpath", "track": "track", "steps": "steps",
    "bridleway": "bridleway", "cycleway": "cycle path", "pedestrian": "pedestrian street",
    "via_ferrata": "via ferrata",
}
_ROADS = {
    "residential", "unclassified", "service", "tertiary", "secondary", "primary", "trunk",
    "living_street", "road", "tertiary_link", "secondary_link", "primary_link",
}


def _numstr(value: Any) -> float | None:
    """BRouter writes its numbers as strings."""
    if isinstance(value, bool):
        return None
    try:
        v = float(value)
    except (TypeError, ValueError):
        return None
    return v if math.isfinite(v) else None


def _tags(text: Any) -> dict[str, str]:
    out: dict[str, str] = {}
    for part in _text(text).split():
        key, sep, val = part.partition("=")
        if sep:
            out[key] = val
    return out


def _way_word(tags: Mapping[str, str]) -> str:
    highway = tags.get("highway", "")
    if highway in _ROADS:
        return "road"
    return _WAY_WORDS.get(highway, highway.replace("_", " ") or "way")


def _grade(sac: str) -> str:
    grade = SAC_GRADES.get(sac)
    return f"{sac.replace('_', ' ')} (SAC {grade})" if grade else ""


def _nearest_index(line: Sequence[Sequence[float]], at: Sequence[float], start: int) -> int:
    best, best_d = start, math.inf
    for i in range(start, len(line)):
        d = (line[i][0] - at[0]) ** 2 + (line[i][1] - at[1]) ** 2
        if d < best_d:
            best, best_d = i, d
            if d == 0:
                break
    return best


def _segments(props: Mapping[str, Any]) -> list[tuple[list[float], float, dict[str, str]]]:
    """BRouter's messages as (end [lon, lat], metres, way tags), same-way runs merged."""
    rows = props.get("messages")
    if not isinstance(rows, list) or len(rows) < 2 or not isinstance(rows[0], list):
        return []
    head = [str(h) for h in rows[0]]
    try:
        i_lon, i_lat = head.index("Longitude"), head.index("Latitude")
        i_dist, i_tags = head.index("Distance"), head.index("WayTags")
    except ValueError:
        return []
    out: list[tuple[list[float], float, dict[str, str]]] = []
    for row in rows[1:]:
        if not isinstance(row, list) or len(row) <= max(i_lon, i_lat, i_dist, i_tags):
            continue
        lon, lat, dist = _numstr(row[i_lon]), _numstr(row[i_lat]), _numstr(row[i_dist])
        at = _lonlat([lon / 1e6, lat / 1e6]) if lon is not None and lat is not None else None
        if at is None or dist is None:
            continue
        tags = _tags(row[i_tags])
        if out and (_way_word(out[-1][2]), out[-1][2].get("sac_scale")) == (
                _way_word(tags), tags.get("sac_scale")):
            out[-1] = (at, out[-1][1] + dist, out[-1][2])
        else:
            out.append((at, dist, tags))
    return out


def parse_brouter(data: Any, profile: str = HIKE_PROFILES[0]) -> Route | None:
    """BRouter's GeoJSON as a hiking Route with ascent, descent and an elevation profile.

    The walking time is Naismith's rule with Tranter's correction at the default
    fitness (``walking_time`` re-times it for another). ``extra`` carries the
    elevation profile as [metres along, height, index into geometry] per point
    with a height, the hardest SAC grade and metres per kind of way.
    """
    if not isinstance(data, Mapping):
        return None
    feats = data.get("features")
    if not isinstance(feats, list) or not feats or not isinstance(feats[0], Mapping):
        return None
    feat = feats[0]
    props = _mapping(feat.get("properties"))
    coords = _mapping(feat.get("geometry")).get("coordinates")
    if not isinstance(coords, list):
        return None
    geometry: list[list[float]] = []
    heights: list[float | None] = []
    for c in coords:
        p = _lonlat(c)
        if p is None or (geometry and geometry[-1] == p):
            continue
        geometry.append(p)
        h = _numstr(c[2]) if isinstance(c, Sequence) and len(c) > 2 else None
        heights.append(h)
    if len(geometry) < 2:
        return None
    known = [h for h in heights if h is not None]
    profile_pts: list[list[float]] = []
    along = 0.0
    for i in range(len(geometry)):
        if i:
            along += line_length_m(geometry[i - 1:i + 1])
        h = heights[i]
        if h is not None:
            profile_pts.append([round(along, 1), round(h, 1), i])
    length = _numstr(props.get("track-length"))
    distance = length if length is not None and length > 0 else along
    ascent, descent = climb(known) if len(known) >= 2 else (0.0, 0.0)

    steps: list[Step] = []
    ways: dict[str, float] = {}
    sac_m: dict[str, float] = {}
    hardest = ""
    start = geometry[0]
    idx = 0
    segs = _segments(props)
    for at, dist, tags in segs:
        word, sac = _way_word(tags), tags.get("sac_scale", "")
        ways[word] = round(ways.get(word, 0.0) + dist, 1)
        grade = _grade(sac)
        if grade:
            sac_m[SAC_GRADES[sac]] = round(sac_m.get(SAC_GRADES[sac], 0.0) + dist, 1)
            if not hardest or SAC_GRADES[sac] > SAC_GRADES[hardest]:
                hardest = sac
        end = _nearest_index(geometry, at, idx)
        seg_h = [h for h in heights[idx:end + 1] if h is not None]
        up = climb(seg_h)[0] if len(seg_h) >= 2 else 0.0
        verb = "Start on" if not steps else "Continue on"
        text = f"{verb} the {word} for {format_distance(dist)}"
        if grade:
            text += f", {grade}"
        if up >= 10:
            text += f", climbing {int(round(up))} m"
        if len(steps) < MAX_STEPS:
            steps.append(Step(text, round(dist, 1), round(naismith_s(dist, up), 1),
                              start[0], start[1]))
        start, idx = at, end
    if not steps:
        steps.append(Step(f"Follow the route for {format_distance(distance)}",
                          round(distance, 1), 0.0, geometry[0][0], geometry[0][1]))
    steps.append(Step("Arrive at your destination", 0.0, 0.0, geometry[-1][0], geometry[-1][1]))

    extra: dict[str, Any] = {
        "brouter_profile": profile,
        "elevation": profile_pts,
        "hardest": _grade(hardest) or None,
        "sac_m": sac_m,
        "ways_m": ways,
        "brouter_time_s": _numstr(props.get("total-time")),
        "brouter_filtered_ascent_m": _numstr(props.get("filtered ascend")),
    }
    found = Route(
        mode="hike", distance_m=round(distance, 1), duration_s=0.0, geometry=geometry,
        steps=steps,
        legs=[Leg(mode="hike", name=profile, depart=None, arrive=None, geometry=geometry,
                  distance_m=round(distance, 1))],
        source=BROUTER_SOURCE, attribution=BROUTER_ATTRIBUTION, extra=extra,
        ascent_m=round(ascent, 1), descent_m=round(descent, 1),
    )
    return walking_time(found)


def brouter_url(profile: str, points: Sequence[Sequence[float]]) -> str:
    lonlats = "|".join(f"{float(p[0]):.6f},{float(p[1]):.6f}" for p in points)
    return (f"{BROUTER_URL}?lonlats={lonlats}&profile={profile}"
            "&alternativeidx=0&format=geojson")


def _brouter_error(status: int, body: Any) -> DirectionsError:
    """BRouter answers failures in plain text: 400 for no route, 403 when it wants a pause."""
    text = body.lower() if isinstance(body, str) else ""
    if status in (403, 429) or "retry later" in text:
        return DirectionsError(503, BUSY)
    if status == 0 or status >= 500:
        return DirectionsError(503, DOWN)
    if "watchdog" in text or "timeout" in text or "too long" in text:
        return DirectionsError(400, TOO_BIG)
    if "datafile" in text and "not found" in text:
        return DirectionsError(404, NO_TRAIL_DATA)
    return DirectionsError(404, NO_TRAIL)


# ---------------------------------------------------------------- fetching

# key -> (monotonic time, route)
_cache: dict[tuple[Any, ...], tuple[float, Route]] = {}


def clear_cache() -> None:
    """Forget every cached route (tests)."""
    _cache.clear()


async def fetch_json(url: str, host: str) -> tuple[int, Any]:
    """(HTTP status, parsed JSON, else the body text); status 0 when the server did not answer."""
    await hostthrottle.wait_turn(host, HOST_GAP_S.get(host, 1.0))
    try:
        async with httpx.AsyncClient(timeout=TIMEOUT_S, headers={"User-Agent": USER_AGENT},
                                     transport=_transport) as client:
            resp = await client.get(url)
    except httpx.HTTPError:
        return 0, None
    try:
        return resp.status_code, resp.json()
    except ValueError:
        return resp.status_code, resp.text[:300]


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
    mode: str, points: Sequence[Sequence[float]], depart: datetime | None = None,
    *, profile: str | None = None, fitness: int = DEFAULT_FITNESS,
) -> tuple[Route, bool]:
    """(route, came from cache) for 2 to 10 [lon, lat] points, or a DirectionsError.

    ``profile`` picks the BRouter profile for ``hike`` (default hiking-mountain) and
    ``fitness`` the row of Tranter's table its walking time comes from.
    """
    if mode not in MODES:
        raise DirectionsError(400, f"Unknown travel mode {mode!r}")
    hike_profile = profile or HIKE_PROFILES[0]
    if mode == "hike" and hike_profile not in HIKE_PROFILES:
        raise DirectionsError(400, f"Unknown hiking profile {hike_profile!r}")
    if mode == "hike" and fitness not in TRANTER_TABLE:
        raise DirectionsError(400, f"Fitness must be one of {', '.join(map(str, FITNESS_LEVELS))}")
    if not 2 <= len(points) <= 10:
        raise DirectionsError(400, "Directions take 2 to 10 points")
    pts = [(round(float(p[0]), 6), round(float(p[1]), 6)) for p in points]
    when = (depart or datetime.now(UTC)).astimezone(UTC).replace(second=0, microsecond=0)
    variant = _iso(when) if mode == "transit" else hike_profile if mode == "hike" else None
    key: tuple[Any, ...] = (mode, tuple(pts), variant)
    hit = _cache.get(key)
    if hit is not None and time.monotonic() - hit[0] < CACHE_TTL_S[mode]:
        return _timed(hit[1], mode, fitness), True

    if mode == "hike":
        status, body = await fetch_json(brouter_url(hike_profile, pts), BROUTER_HOST)
        if status != 200:
            raise _brouter_error(status, body)
        found = parse_brouter(body, hike_profile)
        if found is None:
            raise DirectionsError(404, NO_TRAIL)
    elif mode == "transit":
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
    return _timed(found, mode, fitness), False


def _timed(found: Route, mode: str, fitness: int) -> Route:
    """Hiking routes are cached at the default fitness and re-timed for the one asked."""
    if mode != "hike" or fitness == DEFAULT_FITNESS:
        return found
    return walking_time(found, fitness)
