"""Explore nearby: places of one category around the view, from OpenStreetMap.

Places come from the public Overpass API (OpenStreetMap contributors, ODbL),
one category and one small box at a time. Each place keeps what a place card
needs: name, kind, opening hours, phone, website, cuisine, wheelchair access,
an address and a Wikidata id (the browser looks up the description and a
Wikimedia Commons photo from that id itself).

``open_now`` reads the common forms of the OSM ``opening_hours`` tag ("24/7",
"Mo-Fr 08:00-18:00; Sa 09:00-13:00", "Su off", spans past midnight). Anything
richer (sunrise, months, week numbers, holidays only) gives None, so the card
shows the hours as written and never claims "Open now" it cannot know. The
parser is a Python port of gods-view-sweden ``openingHours.js`` (MIT).

Categories are a plain table, ``CATEGORIES``: a new one is one entry of
(OSM key, value) pairs plus a name in ``CATEGORY_NAMES``. Boxes are rounded
outward to 0.01 degrees and each (category, rounded box) is cached for an
hour, so a camera moving about one town asks Overpass once per category. A
failed answer is never cached and comes back as a sentence.
"""

from __future__ import annotations

import math
import re
import time
from collections.abc import Mapping
from dataclasses import asdict, dataclass
from datetime import UTC, datetime, timedelta, timezone
from typing import Any

import httpx

from sda import hostthrottle

OVERPASS_URL = "https://overpass-api.de/api/interpreter"
OVERPASS_HOST = "overpass-api.de"
USER_AGENT = "vantage/0.2 (worldview places)"

MAX_SPAN_DEG = 0.1
GRID_DEG = 0.01
CACHE_TTL_S = 3600.0
CACHE_MAX = 256
MAX_PLACES = 500

# category -> the OSM (key, value) tags it covers, in the order a place's kind is read.
CATEGORIES: dict[str, list[tuple[str, str]]] = {
    "food": [("amenity", "restaurant"), ("amenity", "cafe"), ("amenity", "fast_food"),
             ("amenity", "bar"), ("amenity", "pub")],
    "fuel": [("amenity", "fuel"), ("amenity", "charging_station")],
    "health": [("amenity", "hospital"), ("amenity", "clinic"), ("amenity", "pharmacy"),
               ("amenity", "doctors")],
    "lodging": [("tourism", "hotel"), ("tourism", "hostel"), ("tourism", "motel"),
                ("tourism", "guest_house")],
    "groceries": [("shop", "supermarket"), ("shop", "convenience")],
    "money": [("amenity", "atm"), ("amenity", "bank")],
    "transit": [("highway", "bus_stop"), ("railway", "station"), ("railway", "tram_stop")],
    "sights": [("tourism", "attraction"), ("tourism", "museum"), ("tourism", "viewpoint")],
    "parks": [("leisure", "park")],
}

CATEGORY_NAMES: dict[str, str] = {
    "food": "Restaurants and cafes",
    "fuel": "Fuel and charging",
    "health": "Health",
    "lodging": "Hotels",
    "groceries": "Groceries",
    "money": "ATMs and banks",
    "transit": "Transit stops",
    "sights": "Things to do",
    "parks": "Parks",
}

ATTRIBUTION = "Places: OpenStreetMap contributors (ODbL), via Overpass"
UNAVAILABLE = (
    "Places did not load (the free Overpass server is busy or offline); "
    "move the map to try again."
)
RATE_LIMITED = (
    "The free Overpass server asked us to slow down (429); "
    "places will load again in a minute."
)
NO_ZONE_NOTE = "Open now is not shown: the local time zone did not load."

_QID_RE = re.compile(r"^Q[1-9]\d{0,11}$")

# (category, rounded box) -> (monotonic time, places, truncated)
_cache: dict[tuple[str, tuple[float, float, float, float]], tuple[float, list[Place], bool]] = {}


def clear_cache() -> None:
    """Forget every cached box (tests)."""
    _cache.clear()


# ---------------------------------------------------------------- places


@dataclass(frozen=True)
class Place:
    id: str
    name: str
    category: str
    kind: str
    lon: float
    lat: float
    hours: str
    phone: str
    website: str
    cuisine: str
    wheelchair: str
    address: str
    wikidata: str


def _text(tags: Mapping[str, Any], *keys: str, limit: int = 200) -> str:
    for key in keys:
        value = tags.get(key)
        if value is not None and str(value).strip():
            return str(value).strip()[:limit]
    return ""


def _kind(tags: Mapping[str, Any], category: str) -> str:
    for key, value in CATEGORIES.get(category, []):
        if str(tags.get(key, "")).strip() == value:
            return value
    return ""


def _address(tags: Mapping[str, Any]) -> str:
    number_street = (_text(tags, "addr:housenumber"), _text(tags, "addr:street"))
    street = " ".join(p for p in number_street if p)
    place = _text(tags, "addr:city", "addr:suburb", "addr:place")
    parts = [p for p in (street, place, _text(tags, "addr:postcode")) if p]
    return ", ".join(parts)[:200]


def _position(element: Mapping[str, Any]) -> tuple[float, float] | None:
    where = element if element.get("type") == "node" else element.get("center")
    if not isinstance(where, Mapping):
        return None
    try:
        lat = float(where["lat"])
        lon = float(where["lon"])
    except (KeyError, TypeError, ValueError):
        return None
    if not (math.isfinite(lat) and math.isfinite(lon)):
        return None
    if not (-90.0 <= lat <= 90.0 and -180.0 <= lon <= 180.0):
        return None
    return round(lon, 7), round(lat, 7)


def parse_places(overpass_json: Mapping[str, Any], category: str) -> list[Place]:
    """Places of one category from an Overpass answer.

    Nodes are placed where they are; ways and relations at the ``center``
    Overpass gives with ``out center``. Elements whose tags do not match the
    category, or that have no usable position, are skipped. A place with no
    name is called by its kind ("Pharmacy").
    """
    out: list[Place] = []
    seen: set[str] = set()
    for element in overpass_json.get("elements") or []:
        if not isinstance(element, Mapping):
            continue
        tags = element.get("tags")
        if not isinstance(tags, Mapping):
            continue
        kind = _kind(tags, category)
        position = _position(element)
        osm_id = f"{element.get('type')}/{element.get('id')}"
        if not kind or position is None or osm_id in seen:
            continue
        seen.add(osm_id)
        wikidata = _text(tags, "wikidata", limit=20)
        out.append(Place(
            id=osm_id,
            name=_text(tags, "name", "name:en", "brand", limit=120)
            or kind.replace("_", " ").capitalize(),
            category=category,
            kind=kind,
            lon=position[0],
            lat=position[1],
            hours=_text(tags, "opening_hours", limit=300),
            phone=_text(tags, "phone", "contact:phone", limit=80),
            website=_text(tags, "website", "contact:website", "url", limit=300),
            cuisine=_text(tags, "cuisine", limit=120).replace(";", ", "),
            wheelchair=_text(tags, "wheelchair", limit=20),
            address=_address(tags),
            wikidata=wikidata if _QID_RE.match(wikidata) else "",
        ))
    return out


# ---------------------------------------------------------------- opening hours

_DAYS = ("Mo", "Tu", "We", "Th", "Fr", "Sa", "Su")
_DAY = r"(?:Mo|Tu|We|Th|Fr|Sa|Su|PH|SH)"
_DAY_LIST = re.compile(rf"^({_DAY}(?:-{_DAY})?(?:,\s*{_DAY}(?:-{_DAY})?)*)\s+(.+)$")
_SPAN = re.compile(r"^(\d{1,2}):(\d{2})\s*-\s*(\d{1,2}):(\d{2})$")
# A comma after a time (or "off"), before a day: mappers often separate rules that way.
_RULE_COMMA = re.compile(rf"(\d|off|closed)\s*,\s*(?={_DAY}(?![A-Za-z]))", re.IGNORECASE)
_OFF = re.compile(r"^(off|closed)$", re.IGNORECASE)


def _day_indexes(day_list: str) -> list[int]:
    """Weekday indexes (Monday 0) a list like "Mo-Fr,Su" names; holidays are skipped."""
    days: list[int] = []
    for part in day_list.split(","):
        bits = part.strip().split("-")
        first, last = bits[0], bits[-1]
        if first not in _DAYS or last not in _DAYS:
            continue
        i = _DAYS.index(first)
        while True:
            days.append(i)
            if i == _DAYS.index(last):
                break
            i = (i + 1) % 7
    return days


def week_intervals(hours: str) -> list[list[tuple[int, int]]] | None:
    """A week of open spans in minutes after midnight (index 0 Monday), or None.

    Later rules replace earlier ones for the days they name; a span past
    midnight runs on into the next morning. None for anything this does not
    read, so callers never guess.
    """
    if not isinstance(hours, str) or not hours.strip():
        return None
    if hours.strip() == "24/7":
        return [[(0, 1440)] for _ in range(7)]
    week: list[list[tuple[int, int]]] = [[] for _ in range(7)]
    spill: list[list[tuple[int, tuple[int, int]]]] = [[] for _ in range(7)]
    for raw in _RULE_COMMA.sub(r"\1;", hours).split(";"):
        rule = raw.strip()
        if not rule:
            continue
        match = _DAY_LIST.match(rule)
        days = _day_indexes(match.group(1)) if match else list(range(7))
        times = (match.group(2) if match else rule).strip()
        if match and not days:
            continue  # public or school holidays only: not on the calendar this reads
        spans: list[tuple[int, int]] = []
        if not _OFF.match(times):
            for part in times.split(","):
                span = _SPAN.match(part.strip())
                if not span:
                    return None
                h1, m1, h2, m2 = (int(g) for g in span.groups())
                start, end = h1 * 60 + m1, h2 * 60 + m2
                if start > 1440 or end > 1440 or m1 > 59 or m2 > 59:
                    return None
                spans.append((start, end))
        for day in days:
            week[day] = []
            nxt = (day + 1) % 7
            spill[nxt] = [s for s in spill[nxt] if s[0] != day]
            for start, end in spans:
                if end > start:
                    week[day].append((start, end))
                else:
                    week[day].append((start, 1440))
                    if end > 0:
                        spill[nxt].append((day, (0, end)))
    for day in range(7):
        week[day].extend(s[1] for s in spill[day])
        week[day].sort()
    return week


def open_now(hours: str, when: datetime) -> bool | None:
    """Whether ``hours`` say open at ``when``'s own wall clock, or None when unreadable.

    Pass ``when`` in the place's local time zone; an aware UTC time reads the
    hours as UTC.
    """
    week = week_intervals(hours)
    if week is None:
        return None
    minute = when.hour * 60 + when.minute
    return any(start <= minute < end for start, end in week[when.weekday()])


def zone_label(offset_min: int) -> str:
    sign = "+" if offset_min >= 0 else "-"
    hours, minutes = divmod(abs(offset_min), 60)
    return f"UTC{sign}{hours:02d}:{minutes:02d}"


# ---------------------------------------------------------------- boxes


def lon_span(west: float, east: float) -> float:
    """Degrees of longitude from west to east, across the antimeridian if east < west."""
    return east - west if east >= west else east + 360.0 - west


def split_box(
    south: float, west: float, north: float, east: float
) -> list[tuple[float, float, float, float]]:
    """One box, or two when it crosses the antimeridian (east < west)."""
    if east >= west:
        return [(south, west, north, east)]
    return [(south, west, north, 180.0), (south, -180.0, north, east)]


def rounded_box(
    south: float, west: float, north: float, east: float
) -> tuple[float, float, float, float]:
    """The box grown outward to the 0.01 degree grid: the cache key."""

    def down(x: float) -> float:
        return round(math.floor(x / GRID_DEG + 1e-6) * GRID_DEG, 2)

    def up(x: float) -> float:
        return round(math.ceil(x / GRID_DEG - 1e-6) * GRID_DEG, 2)

    return (max(-90.0, down(south)), max(-180.0, down(west)),
            min(90.0, up(north)), min(180.0, up(east)))


def overpass_query(category: str, south: float, west: float, north: float, east: float) -> str:
    """The Overpass QL for every tag of ``category`` in one box, centres for ways."""
    bbox = f"{south:.4f},{west:.4f},{north:.4f},{east:.4f}"
    parts = "".join(f'nwr["{key}"="{value}"]({bbox});' for key, value in CATEGORIES[category])
    return f"[out:json][timeout:50];({parts});out center {MAX_PLACES};"


# ---------------------------------------------------------------- fetching


async def fetch_overpass(query: str) -> tuple[dict[str, Any] | None, str]:
    """(Overpass's JSON answer, "") or (None, a sentence for the user)."""
    await hostthrottle.wait_turn(OVERPASS_HOST)
    try:
        async with httpx.AsyncClient(timeout=60.0, headers={"User-Agent": USER_AGENT}) as client:
            resp = await client.post(OVERPASS_URL, data={"data": query})
    except httpx.HTTPError:
        return None, UNAVAILABLE
    if resp.status_code == 429:
        return None, RATE_LIMITED
    if resp.status_code != 200:
        return None, UNAVAILABLE
    try:
        data = resp.json()
    except ValueError:
        return None, UNAVAILABLE
    if not isinstance(data, dict):
        return None, UNAVAILABLE
    # A query that ran out of time answers 200 with a partial list and a remark.
    if "error" in str(data.get("remark") or "").lower():
        return None, UNAVAILABLE
    return data, ""


async def _box_places(
    category: str, box: tuple[float, float, float, float]
) -> tuple[list[Place], bool, str]:
    """(places, truncated, error sentence or "") for one rounded box, cached when fresh."""
    now = time.monotonic()
    key = (category, box)
    hit = _cache.get(key)
    if hit is not None and now - hit[0] < CACHE_TTL_S:
        return hit[1], hit[2], ""
    data, error = await fetch_overpass(overpass_query(category, *box))
    if data is None:
        return [], False, error or UNAVAILABLE
    found = parse_places(data, category)
    truncated = len(data.get("elements") or []) >= MAX_PLACES
    if len(_cache) >= CACHE_MAX:
        _cache.pop(next(iter(_cache)))
    _cache[key] = (now, found, truncated)
    return found, truncated, ""


def _now() -> datetime:
    return datetime.now(UTC)


async def lookup(
    category: str,
    south: float,
    west: float,
    north: float,
    east: float,
    utc_offset_min: int | None = None,
) -> dict[str, Any]:
    """Places of one category in a box already checked by the route.

    With ``utc_offset_min`` (the view's local offset from UTC) each place says
    whether it is open now by its hours; without it ``open_now`` is always None
    and ``note`` says why.
    """
    rows: list[dict[str, Any]] = []
    seen: set[str] = set()
    truncated = False
    error = ""
    local = (_now().astimezone(timezone(timedelta(minutes=utc_offset_min)))
             if utc_offset_min is not None else None)
    for part in split_box(south, west, north, east):
        got, cut, failed = await _box_places(category, rounded_box(*part))
        error = error or failed
        truncated = truncated or cut
        for place in got:
            if place.id in seen:
                continue
            seen.add(place.id)
            row = asdict(place)
            row["open_now"] = open_now(place.hours, local) if local is not None else None
            rows.append(row)
    out: dict[str, Any] = {
        "category": category,
        "name": CATEGORY_NAMES.get(category, category),
        "places": rows,
        "count": len(rows),
        "truncated": truncated,
        "hours_zone": zone_label(utc_offset_min) if utc_offset_min is not None else None,
        "attribution": ATTRIBUTION,
    }
    if utc_offset_min is None:
        out["note"] = NO_ZONE_NOTE
    if error:
        out["error"] = error
    return out
