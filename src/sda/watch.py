"""Watch lists, areas and alerts over the live layers Vantage already has.

Rules come in six kinds:

aircraft   by hex, registration, callsign prefix, type or operator. Aircraft whose
           owners asked not to be tracked (PIA and FAA LADD, ``aviation.is_private``)
           are never matched by any rule, and a rule naming one is refused.
           An address adsb.lol has no flags for (seen only through OpenSky) counts
           as private for identity rules; area rules count it with no address.
vessel     by MMSI, IMO or name.
area       a polygon plus a filter: any, military, emergency squawk, sanctioned, or
           a ship type, over aircraft, vessels or both.
proximity  two vessels within N metres of each other, both under 1 kn, neither in a
           port area (the port areas of ``sda.ports``): a ship-to-ship transfer.
weather    at a saved point: wind gust, rain, temperature or AQI past a threshold
           now or within the next hours, or a tropical cyclone cone covering it.
event      a conflict event, an earthquake, a wildfire or an internet outage
           within R km of a saved point.

``evaluate(rules, snapshot, state) -> (events, state)`` is pure. It emits enter and
leave (start and end for weather and events) once each: ``state`` holds what is
inside which rule, so a poll that finds the same aircraft still inside says nothing.
Nothing leaves on a missing answer: an object that drops out of the feed leaves
only after a grace period, and only while its source is answering.

The server evaluates every 60 s (``run_forever``). Rules, state and the last 500
events are kept in ``SDA_WATCH_FILE`` (JSON) when it is set, so a restart neither
loses rules nor fires again for what was already inside; without it they last
until the server stops. Alerts are raised in the open page as browser
notifications (static/js/watch.js polls ``GET /api/watch/events``). A rule may
also go to the webhooks of ``sda.alerts`` (``SDA_WEBHOOK_URLS``), off by default:
only a rule created with ``webhook`` set posts, and only to URLs the owner set.
Nothing is emailed or sent to anyone else.

Snapshots read the caches the layers already fill. The only calls this module
causes are the ones a rule needs: adsb.lol's military and emergency feeds inside
the shared daily budget, the AISStream socket (the owner's key), Open-Meteo for
saved points (one request per 30 minutes for all of them), and the cached
cyclone, earthquake, GeoConfirmed, NIFC and IODA answers.
"""

from __future__ import annotations

import asyncio
import contextlib
import hashlib
import hmac
import json
import logging
import math
import os
import re
import secrets
import threading
import time
import uuid
from collections.abc import Awaitable, Callable, Iterable, Mapping, Sequence
from datetime import UTC, datetime
from pathlib import Path
from typing import Any, Literal

import httpx
from pydantic import BaseModel, Field, field_validator

log = logging.getLogger(__name__)

WATCH_FILE_ENV = "SDA_WATCH_FILE"

EVAL_EVERY_S = 60.0
EVENT_LOG_MAX = 500
PER_RULE_EVENT_CAP = 25
POLYGON_MAX_POINTS = 200
EARTH_RADIUS_KM = 6371.0088

AIRCRAFT_MAX_AGE_S = 300.0
AIRCRAFT_GRACE_S = 600.0
VESSEL_GRACE_S = 1800.0
FLIGHTS_MAX_AGE_S = 300.0

PROXIMITY_MAX_KN = 1.0
PROXIMITY_RANGE_M = (10.0, 20000.0)

WEATHER_TTL_S = 1800.0
WEATHER_POINTS_PER_CALL = 50
HORIZON_MAX_H = 72
CYCLONE_NEAR_KM = 200.0

EVENT_WINDOW_S = {"earthquake": 86400.0, "conflict": 3 * 86400.0}
EventSource = Literal["conflict", "earthquake", "fire", "outage"]
EVENT_SOURCES: tuple[EventSource, ...] = ("conflict", "earthquake", "fire", "outage")
LASTING_SOURCES = frozenset({"fire", "outage"})
SOURCE_TIMEOUT_S = 45.0

EMERGENCY_SQUAWKS = {"7500": "hijack", "7600": "radio failure", "7700": "emergency"}

PRIVATE_REFUSAL = "This aircraft's owner asked for it not to be tracked"
ANON_LABEL = "Aircraft, identity withheld until its privacy flag is confirmed"
_PROCESS_SALT = secrets.token_hex(16)  # only for snapshots built without a store
MEMORY_NOTE = ("Rules last until the server stops. Set SDA_WATCH_FILE to a JSON file "
               "path to keep them, and what is inside them, across restarts.")
FILE_NOTE = "Rules, state and the last 500 alerts are kept in SDA_WATCH_FILE."
LIMITS_NOTE = (
    "Checked on the server every 60 s. Aircraft rules see what the live layers have "
    "loaded (OpenSky with SDA_OPENSKY=1 and its layer on, adsb.lol's military and emergency "
    "feeds inside the shared daily budget). Ship rules need AISSTREAM_API_KEY. "
    "Aircraft whose owners opted out of tracking (PIA, LADD) are never watched."
)
CREDITS = (
    "Aircraft: adsb.lol (ODbL 1.0), OpenSky Network. Ships: AISStream. Ports: NGA World "
    "Port Index. Weather: Open-Meteo (CC BY 4.0), air quality from CAMS. Cyclones: NOAA "
    "NHC, GDACS. Earthquakes: USGS. Conflict: GeoConfirmed. Fires: NIFC. Outages: IODA."
)

Kind = Literal["aircraft", "vessel", "area", "proximity", "weather", "event"]
AIRCRAFT_FIELDS = ("hex", "registration", "callsign", "type", "operator")
VESSEL_FIELDS = ("mmsi", "imo", "name")
AREA_FILTERS = ("any", "military", "emergency", "sanctioned", "ship_type")
WEATHER_METRICS = ("gust", "rain", "temp_above", "temp_below", "aqi", "cyclone")
METRIC_TEXT = {
    "gust": ("Wind gusts", "m/s"),
    "rain": ("Rain", "mm in an hour"),
    "temp_above": ("Temperature", "C"),
    "temp_below": ("Temperature", "C"),
    "aqi": ("US AQI", ""),
}


class PrivateAircraftError(ValueError):
    """A rule names an aircraft whose owner opted out of tracking."""


# ---------------------------------------------------------------------------
# Rules
# ---------------------------------------------------------------------------


class Rule(BaseModel):
    """One watch rule. Which fields matter depends on ``kind``."""

    id: str = ""
    kind: Kind
    label: str = Field(default="", max_length=80)
    enabled: bool = True
    webhook: bool = Field(default=False, description="Also post to SDA_WEBHOOK_URLS")
    digest: bool = Field(default=False, description="area: an area of interest (sda.digest)")
    created: str = ""
    field: str = Field(default="", description="aircraft: hex, registration, callsign, "
                       "type, operator; vessel: mmsi, imo, name")
    value: str = Field(default="", max_length=60)
    polygon: list[tuple[float, float]] = Field(default_factory=list,
                                               description="[lon, lat] points")
    targets: Literal["aircraft", "vessels", "both"] = "both"
    filter: Literal["any", "military", "emergency", "sanctioned", "ship_type"] = "any"
    ship_type: str = Field(default="", max_length=40)
    distance_m: float = Field(default=500.0, ge=PROXIMITY_RANGE_M[0], le=PROXIMITY_RANGE_M[1])
    lat: float | None = Field(default=None, ge=-90.0, le=90.0)
    lon: float | None = Field(default=None, ge=-180.0, le=180.0)
    metric: Literal["gust", "rain", "temp_above", "temp_below", "aqi", "cyclone"] = "gust"
    threshold: float = Field(default=20.0, ge=-100.0, le=1000.0)
    horizon_h: int = Field(default=24, ge=0, le=HORIZON_MAX_H)
    radius_km: float = Field(default=50.0, gt=0.0, le=2000.0)
    sources: list[EventSource] = Field(
        default_factory=lambda: list(EVENT_SOURCES))
    min_magnitude: float = Field(default=4.0, ge=0.0, le=10.0)

    @field_validator("polygon")
    @classmethod
    def _polygon(cls, v: list[tuple[float, float]]) -> list[tuple[float, float]]:
        if len(v) > POLYGON_MAX_POINTS:
            raise ValueError(f"An area takes at most {POLYGON_MAX_POINTS} points.")
        for lon, lat in v:
            if not (-180.0 <= lon <= 180.0 and -90.0 <= lat <= 90.0):
                raise ValueError("Area points must be [lon, lat] in degrees.")
        return v


def _clean_value(field: str, value: str) -> str:
    text = " ".join(str(value or "").split())
    if field == "hex":
        return text.lower()
    if field in ("mmsi", "imo"):
        return re.sub(r"\D", "", text)
    return text.upper()


def make_rule(raw: Mapping[str, Any] | Rule, now: float | None = None) -> dict[str, Any]:
    """A checked rule as a plain dict, with an id and a label. ValueError says why not."""
    rule = raw if isinstance(raw, Rule) else Rule.model_validate(dict(raw))
    data = rule.model_dump()
    kind = data["kind"]
    if kind == "aircraft" and data["field"] not in AIRCRAFT_FIELDS:
        raise ValueError("Pick what to watch the aircraft by: hex, registration, "
                         "callsign prefix, type or operator.")
    if kind == "vessel" and data["field"] not in VESSEL_FIELDS:
        raise ValueError("Pick what to watch the ship by: MMSI, IMO or name.")
    if kind in ("aircraft", "vessel"):
        data["value"] = _clean_value(data["field"], data["value"])
        if not data["value"]:
            raise ValueError("Enter the identity to watch for.")
        if data["field"] == "hex" and not re.fullmatch(r"~?[0-9a-f]{6}", data["value"]):
            raise ValueError("A hex address is six characters, 0-9 and a-f.")
        if data["field"] == "mmsi" and len(data["value"]) != 9:
            raise ValueError("An MMSI is nine digits.")
        if data["field"] == "imo" and len(data["value"]) != 7:
            raise ValueError("An IMO number is seven digits.")
    if kind == "area" and len(data["polygon"]) < 3:
        raise ValueError("An area needs at least three points.")
    if kind == "area" and data["filter"] == "ship_type" and not data["ship_type"].strip():
        raise ValueError("Name the ship type to watch for, such as tanker or cargo.")
    if kind in ("weather", "event") and (data["lat"] is None or data["lon"] is None):
        raise ValueError("Pick the point to watch.")
    if kind == "event" and not data["sources"]:
        raise ValueError("Pick at least one kind of event.")
    if kind == "proximity" and data["polygon"] and len(data["polygon"]) < 3:
        raise ValueError("A proximity area needs at least three points, or none.")
    data["polygon"] = [[round(lon, 5), round(lat, 5)] for lon, lat in data["polygon"]]
    data["id"] = data["id"] or uuid.uuid4().hex[:10]
    data["label"] = data["label"].strip() or describe(data)
    moment = time.time() if now is None else now
    data["created"] = data["created"] or iso(moment)
    return data


def describe(rule: Mapping[str, Any]) -> str:
    """A short name for a rule, used when the owner gave none."""
    kind = rule.get("kind")
    if kind in ("aircraft", "vessel"):
        what = "Aircraft" if kind == "aircraft" else "Ship"
        return f"{what} {rule.get('field')} {rule.get('value')}"
    if kind == "area":
        flt = rule.get("filter") or "any"
        what = {"military": "military aircraft", "emergency": "emergency squawks",
                "sanctioned": "sanctioned ships",
                "ship_type": f"{str(rule.get('ship_type') or '').lower()} ships"}.get(
            str(flt), {"aircraft": "aircraft", "vessels": "ships"}.get(
                str(rule.get("targets")), "aircraft and ships"))
        return f"Area: {what}"
    if kind == "proximity":
        return f"Ships within {rule.get('distance_m'):.0f} m, both stopped"
    point = f"{_num(rule.get('lat')) or 0:.2f}, {_num(rule.get('lon')) or 0:.2f}"
    if kind == "weather":
        metric = str(rule.get("metric"))
        if metric == "cyclone":
            return f"Cyclone cone over {point}"
        name, unit = METRIC_TEXT.get(metric, (metric, ""))
        sign = "below" if metric == "temp_below" else "over"
        return f"{name} {sign} {rule.get('threshold'):g} {unit} at {point}".replace("  ", " ")
    return f"Events within {rule.get('radius_km'):g} km of {point}"


def _norm_reg(text: object) -> str:
    return re.sub(r"[^A-Z0-9]", "", str(text or "").upper())


def _is_private(rec: Mapping[str, Any]) -> bool:
    from sda import aviation

    return rec.get("private") is True or aviation.is_private(rec)


def privacy_confirmed(rec: Mapping[str, Any]) -> bool:
    """True only when adsb.lol's flags say this aircraft is not private.

    The rule B1 follows (``aircraftdb.privacy_of``): an address adsb.lol has no
    record of, for example one seen only through OpenSky, may be a LADD or PIA
    aircraft, so it counts as private for every identity rule. A record with no
    ``privacy`` field fails closed.
    """
    return rec.get("privacy") == "public" and not _is_private(rec)


def anon_id(hex_id: str, salt: str) -> str:
    """A stable stand-in for an address whose privacy is unconfirmed. Keyed, so the
    16.7 million possible addresses cannot be hashed back from it."""
    mac = hmac.new(salt.encode(), str(hex_id).lower().encode(), hashlib.sha256)
    return "anon-" + mac.hexdigest()[:12]


def aircraft_matches(rule: Mapping[str, Any], rec: Mapping[str, Any]) -> bool:
    """True when an aircraft record answers an identity rule. Never for a private one,
    and never for one whose privacy adsb.lol has not confirmed."""
    if not privacy_confirmed(rec):
        return False
    field, value = rule.get("field"), str(rule.get("value") or "")
    if not value:
        return False
    if field == "hex":
        return str(rec.get("hex") or "").lower() == value
    if field == "registration":
        return _norm_reg(rec.get("registration")) == _norm_reg(value)
    if field == "callsign":
        return str(rec.get("callsign") or "").strip().upper().startswith(value)
    if field == "type":
        return str(rec.get("type") or "").strip().upper() == value
    if field == "operator":
        return value in str(rec.get("operator") or "").upper()
    return False


def private_identity(rule: Mapping[str, Any], records: Iterable[Mapping[str, Any]]) -> bool:
    """True when an aircraft rule names an aircraft known to have opted out of tracking.

    Private records carry no callsign or registration (``aviation.parse_aircraft``
    blanks them), so the hex is what identifies one here.
    """
    if rule.get("kind") != "aircraft":
        return False
    field, value = rule.get("field"), str(rule.get("value") or "")
    for rec in records:
        if not _is_private(rec):
            continue
        hex_id = str(rec.get("hex") or "").lower()
        if field == "hex" and hex_id == value:
            return True
        if field == "registration" and _norm_reg(rec.get("r")) == _norm_reg(value):
            return True
        if field == "callsign" and str(rec.get("flight") or "").strip().upper() == value:
            return True
    return False


def check_not_private(rule: Mapping[str, Any], records: Iterable[Mapping[str, Any]]) -> None:
    if private_identity(rule, records):
        raise PrivateAircraftError(PRIVATE_REFUSAL)


def vessel_matches(rule: Mapping[str, Any], rec: Mapping[str, Any]) -> bool:
    field, value = rule.get("field"), str(rule.get("value") or "")
    if not value:
        return False
    if field == "mmsi":
        return str(rec.get("mmsi") or "") == value
    if field == "imo":
        return re.sub(r"\D", "", str(rec.get("imo") or "")) == value
    if field == "name":
        return " ".join(str(rec.get("name") or "").upper().split()) == value
    return False


# ---------------------------------------------------------------------------
# Geometry
# ---------------------------------------------------------------------------


def _num(value: object) -> float | None:
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        return None
    out = float(value)
    return out if math.isfinite(out) else None


def iso(epoch: float) -> str:
    return datetime.fromtimestamp(epoch, tz=UTC).strftime("%Y-%m-%dT%H:%M:%SZ")


def distance_km(lat1: float, lon1: float, lat2: float, lon2: float) -> float:
    p1, p2 = math.radians(lat1), math.radians(lat2)
    dp, dl = p2 - p1, math.radians(lon2 - lon1)
    a = math.sin(dp / 2) ** 2 + math.cos(p1) * math.cos(p2) * math.sin(dl / 2) ** 2
    return 2 * EARTH_RADIUS_KM * math.asin(min(1.0, math.sqrt(a)))


def point_in_polygon(lon: float, lat: float, ring: Sequence[Sequence[float]]) -> bool:
    """Even-odd test on a [lon, lat] ring; a ring crossing the antimeridian is unwrapped."""
    if len(ring) < 3:
        return False
    xs = [float(p[0]) for p in ring]
    ys = [float(p[1]) for p in ring]
    if max(xs) - min(xs) > 180.0:
        xs = [x + 360.0 if x < 0 else x for x in xs]
        if lon < 0:
            lon += 360.0
    inside = False
    j = len(xs) - 1
    for i in range(len(xs)):
        if (ys[i] > lat) != (ys[j] > lat):
            cross = xs[i] + (lat - ys[i]) * (xs[j] - xs[i]) / (ys[j] - ys[i])
            if lon < cross:
                inside = not inside
        j = i
    return inside


def _near_rings(lat: float, lon: float, rings: Sequence[Sequence[Sequence[float]]],
                radius_km: float) -> bool:
    """A point within ``radius_km`` of a polygon given as rings (inside, or near a vertex)."""
    for ring in rings:
        if point_in_polygon(lon, lat, ring):
            return True
        for p in ring:
            if distance_km(lat, lon, float(p[1]), float(p[0])) <= radius_km:
                return True
    return False


def point_key(lat: float, lon: float) -> str:
    return f"{lat:.3f},{lon:.3f}"


# ---------------------------------------------------------------------------
# Evaluation (pure)
# ---------------------------------------------------------------------------

# A match: key -> {"label", "lat", "lon", "text", "lasting"}
Matches = dict[str, dict[str, Any]]


def _source_ok(snapshot: Mapping[str, Any], name: str) -> bool:
    src = (snapshot.get("sources") or {}).get(name)
    return bool(isinstance(src, Mapping) and src.get("ok"))


def _aircraft_label(rec: Mapping[str, Any]) -> str:
    if rec.get("privacy") == "unknown":
        return ANON_LABEL
    parts = [str(rec.get(k) or "").strip().strip("@") for k in ("callsign", "registration")]
    name = " ".join(p for p in parts if p) or f"hex {rec.get('hex')}"
    kind = str(rec.get("type") or "").strip()
    return f"{name} ({kind})" if kind else name


def _vessel_label(rec: Mapping[str, Any]) -> str:
    name = str(rec.get("name") or "").strip() or "Unnamed ship"
    return f"{name} (MMSI {rec.get('mmsi')})"


def _area_wants(rule: Mapping[str, Any], what: str) -> bool:
    flt = rule.get("filter") or "any"
    if flt in ("military", "emergency"):
        return what == "aircraft"
    if flt in ("sanctioned", "ship_type"):
        return what == "vessels"
    targets = rule.get("targets") or "both"
    return targets in ("both", what)


def _aircraft_passes(flt: str, rec: Mapping[str, Any]) -> bool:
    if flt == "military":
        return bool(rec.get("military"))
    if flt == "emergency":
        return str(rec.get("squawk") or "") in EMERGENCY_SQUAWKS
    return flt == "any"


def _vessel_passes(rule: Mapping[str, Any], rec: Mapping[str, Any]) -> bool:
    flt = rule.get("filter") or "any"
    if flt == "sanctioned":
        return bool(rec.get("sanctioned"))
    if flt == "ship_type":
        want = str(rule.get("ship_type") or "").strip().lower()
        have = str(rec.get("type_name") or "").lower()
        return bool(want) and want in have
    return flt == "any"


def _identity_matches(rule: Mapping[str, Any], snapshot: Mapping[str, Any]) -> Matches:
    out: Matches = {}
    if rule["kind"] == "aircraft":
        for rec in snapshot.get("aircraft") or []:
            if aircraft_matches(rule, rec):
                out[f"ac:{rec.get('hex')}"] = {
                    "label": _aircraft_label(rec), "lat": rec.get("lat"), "lon": rec.get("lon"),
                    "text": "is being reported", "subject": "aircraft", "source": "aircraft"}
    else:
        for rec in snapshot.get("vessels") or []:
            if vessel_matches(rule, rec):
                out[f"ship:{rec.get('mmsi')}"] = {
                    "label": _vessel_label(rec), "lat": rec.get("lat"), "lon": rec.get("lon"),
                    "text": "is being reported", "subject": "vessel", "source": "vessels"}
    return out


def _area_matches(rule: Mapping[str, Any], snapshot: Mapping[str, Any]) -> Matches:
    ring = rule.get("polygon") or []
    flt = str(rule.get("filter") or "any")
    out: Matches = {}
    if _area_wants(rule, "aircraft"):
        for rec in snapshot.get("aircraft") or []:
            lat, lon = _num(rec.get("lat")), _num(rec.get("lon"))
            if lat is None or lon is None or _is_private(rec):
                continue
            if _aircraft_passes(flt, rec) and point_in_polygon(lon, lat, ring):
                extra = ""
                sq = str(rec.get("squawk") or "")
                if sq in EMERGENCY_SQUAWKS:
                    extra = f", squawking {sq} ({EMERGENCY_SQUAWKS[sq]})"
                out[f"ac:{rec.get('hex')}"] = {
                    "label": _aircraft_label(rec) + extra, "lat": lat, "lon": lon,
                    "text": "", "subject": "aircraft", "source": "aircraft"}
    if _area_wants(rule, "vessels"):
        for rec in snapshot.get("vessels") or []:
            lat, lon = _num(rec.get("lat")), _num(rec.get("lon"))
            if lat is None or lon is None:
                continue
            if _vessel_passes(rule, rec) and point_in_polygon(lon, lat, ring):
                extra = ", on a sanctions list" if rec.get("sanctioned") else ""
                out[f"ship:{rec.get('mmsi')}"] = {
                    "label": _vessel_label(rec) + extra, "lat": lat, "lon": lon,
                    "text": "", "subject": "vessel", "source": "vessels"}
    return out


def _proximity_matches(rule: Mapping[str, Any], snapshot: Mapping[str, Any]) -> Matches:
    limit_m = float(rule.get("distance_m") or 500.0)
    ring = rule.get("polygon") or []
    slow: list[tuple[float, float, Mapping[str, Any]]] = []
    for rec in snapshot.get("vessels") or []:
        lat, lon, sog = _num(rec.get("lat")), _num(rec.get("lon")), _num(rec.get("sog_kn"))
        if lat is None or lon is None or sog is None or sog >= PROXIMITY_MAX_KN:
            continue
        if rec.get("in_port"):
            continue
        if ring and not point_in_polygon(lon, lat, ring):
            continue
        slow.append((lat, lon, rec))
    # A grid of cells at least limit_m wide, so only neighbours are compared.
    cell = max(limit_m / 111_000.0, 0.001)
    grid: dict[tuple[int, int], list[int]] = {}
    for i, (lat, lon, _) in enumerate(slow):
        grid.setdefault((math.floor(lat / cell), math.floor(lon / cell)), []).append(i)
    out: Matches = {}
    for (cy, cx), members in grid.items():
        near: list[int] = []
        for dy in (-1, 0, 1):
            for dx in (-1, 0, 1):
                near.extend(grid.get((cy + dy, cx + dx), ()))
        for i in members:
            for j in near:
                if j <= i:
                    continue
                a, b = slow[i], slow[j]
                metres = distance_km(a[0], a[1], b[0], b[1]) * 1000.0
                if metres > limit_m:
                    continue
                ids = sorted([str(a[2].get("mmsi")), str(b[2].get("mmsi"))])
                out[f"pair:{ids[0]}|{ids[1]}"] = {
                    "label": f"{_vessel_label(a[2])} and {_vessel_label(b[2])}",
                    "lat": round((a[0] + b[0]) / 2, 5), "lon": round((a[1] + b[1]) / 2, 5),
                    "text": f"{metres:.0f} m apart, both under {PROXIMITY_MAX_KN:g} kn, "
                            "outside port areas", "subject": "pair", "source": "vessels"}
    return out


def _window_values(times: Sequence[Any], values: Sequence[Any], now: float,
                   horizon_h: int) -> list[tuple[float, float]]:
    start, end = now - 3600.0, now + horizon_h * 3600.0
    out = []
    for t, v in zip(times, values, strict=False):
        tt, vv = _num(t), _num(v)
        if tt is None or vv is None or tt < start or tt > end:
            continue
        out.append((tt, vv))
    return out


def weather_peak(rule: Mapping[str, Any], point: Mapping[str, Any] | None,
                 now: float) -> tuple[bool, float, float] | None:
    """(threshold passed, peak value, time of peak), or None when there is no data."""
    if not point:
        return None
    metric = str(rule.get("metric"))
    horizon = int(rule.get("horizon_h") or 0)
    if metric == "aqi":
        series = _window_values(point.get("aqi_times") or [], point.get("aqi") or [], now,
                                horizon)
    else:
        field = {"gust": "gust", "rain": "rain"}.get(metric, "temp")
        series = _window_values(point.get("times") or [], point.get(field) or [], now, horizon)
    if not series:
        return None
    threshold = float(rule.get("threshold") or 0.0)
    if metric == "temp_below":
        t, v = min(series, key=lambda tv: tv[1])
        return v <= threshold, v, t
    t, v = max(series, key=lambda tv: tv[1])
    return v >= threshold, v, t


def _hhmm(epoch: float) -> str:
    return datetime.fromtimestamp(epoch, tz=UTC).strftime("%a %H:%M UTC")


def _weather_matches(rule: Mapping[str, Any], snapshot: Mapping[str, Any],
                     now: float) -> Matches | None:
    lat, lon = float(rule["lat"]), float(rule["lon"])
    if rule.get("metric") == "cyclone":
        if not _source_ok(snapshot, "cyclones"):
            return None
        out: Matches = {}
        for storm in snapshot.get("cyclones") or []:
            cones = storm.get("cone") or []
            if cones:
                hit = any(point_in_polygon(lon, lat, ring) for ring in cones)
                how = "its forecast cone covers the point"
            else:
                pts = [(storm.get("lat"), storm.get("lon"))] + [
                    (p.get("lat"), p.get("lon")) for p in storm.get("forecast_points") or []]
                hit = any(_num(a) is not None and _num(b) is not None
                          and distance_km(lat, lon, float(a), float(b)) <= CYCLONE_NEAR_KM
                          for a, b in pts)
                how = (f"its track passes within {CYCLONE_NEAR_KM:.0f} km "
                       "(no cone published for this storm)")
            if hit:
                out[f"storm:{storm.get('id')}"] = {
                    "label": f"{storm.get('category') or 'Cyclone'} {storm.get('name')}",
                    "lat": lat, "lon": lon, "text": how, "subject": "weather",
                    "source": "cyclones"}
        return out
    point = (snapshot.get("weather") or {}).get(point_key(lat, lon))
    peak = weather_peak(rule, point, now)
    if peak is None:
        return None
    passed, value, when = peak
    if not passed:
        return {}
    name, unit = METRIC_TEXT.get(str(rule.get("metric")), ("Value", ""))
    word = {"temp_below": "falls to", "gust": "reach"}.get(str(rule.get("metric")), "reaches")
    when_text = "now" if when <= now else f"at {_hhmm(when)}"
    return {f"wx:{rule.get('metric')}": {
        "label": f"{name} {word} {value:g} {unit}".strip() + f" {when_text}",
        "lat": lat, "lon": lon,
        "text": f"threshold {float(rule.get('threshold') or 0):g} {unit}".strip(),
        "subject": "weather", "source": "weather"}}


def _event_matches(rule: Mapping[str, Any], snapshot: Mapping[str, Any],
                   now: float) -> Matches:
    lat, lon = float(rule["lat"]), float(rule["lon"])
    radius = float(rule.get("radius_km") or 50.0)
    wanted = set(rule.get("sources") or EVENT_SOURCES)
    country = (snapshot.get("point_country") or {}).get(point_key(lat, lon))
    out: Matches = {}
    for ev in snapshot.get("events") or []:
        src = ev.get("source")
        if src not in wanted:
            continue
        t = _num(ev.get("time"))
        window = EVENT_WINDOW_S.get(str(src))
        if window is not None and (t is None or t < now - window):
            continue
        if src == "earthquake" and (_num(ev.get("magnitude")) or 0.0) < float(
                rule.get("min_magnitude") or 0.0):
            continue
        if src == "outage":
            if not country or ev.get("iso2") != country:
                continue
            how = "an internet outage in the country of the point"
        else:
            elat, elon = _num(ev.get("lat")), _num(ev.get("lon"))
            rings = ev.get("rings") or []
            if rings:
                if not _near_rings(lat, lon, rings, radius):
                    continue
            elif elat is None or elon is None or distance_km(lat, lon, elat, elon) > radius:
                continue
            if elat is not None and elon is not None:
                how = f"{distance_km(lat, lon, elat, elon):.0f} km from the point"
            else:
                how = f"within {radius:g} km of the point"
        out[f"{src}:{ev.get('id')}"] = {
            "label": str(ev.get("title") or src), "lat": ev.get("lat", lat),
            "lon": ev.get("lon", lon), "text": how, "subject": "event",
            "lasting": src in LASTING_SOURCES, "source": src}
    return out


def _rule_matches(rule: Mapping[str, Any], snapshot: Mapping[str, Any],
                  now: float) -> tuple[Matches | None, str, float]:
    """(matches or None when the source is down, source name, grace seconds)."""
    kind = rule["kind"]
    if kind == "aircraft":
        ok = _source_ok(snapshot, "aircraft")
        return (_identity_matches(rule, snapshot) if ok else None), "aircraft", AIRCRAFT_GRACE_S
    if kind == "vessel":
        ok = _source_ok(snapshot, "vessels")
        return (_identity_matches(rule, snapshot) if ok else None), "vessels", VESSEL_GRACE_S
    if kind == "area":
        need = [s for s, w in (("aircraft", "aircraft"), ("vessels", "vessels"))
                if _area_wants(rule, w)]
        if not any(_source_ok(snapshot, s) for s in need):
            return None, "area", 0.0
        grace = VESSEL_GRACE_S if need == ["vessels"] else AIRCRAFT_GRACE_S
        return _area_matches(rule, snapshot), "area", grace
    if kind == "proximity":
        ok = _source_ok(snapshot, "vessels")
        return (_proximity_matches(rule, snapshot) if ok else None), "vessels", VESSEL_GRACE_S
    if kind == "weather":
        return _weather_matches(rule, snapshot, now), "weather", 0.0
    srcs = [s for s in rule.get("sources") or EVENT_SOURCES if _source_ok(snapshot, s)]
    if not srcs:
        return None, "events", 0.0
    return _event_matches(rule, snapshot, now), "events", 0.0


def _seen_keys(snapshot: Mapping[str, Any]) -> set[str]:
    """Every object the snapshot reports, inside a rule or not."""
    keys = {f"ac:{r.get('hex')}" for r in snapshot.get("aircraft") or []}
    keys.update(f"ship:{r.get('mmsi')}" for r in snapshot.get("vessels") or [])
    return keys


def _words(rule: Mapping[str, Any]) -> tuple[str, str]:
    if rule["kind"] in ("weather", "event"):
        return "start", "end"
    return "enter", "leave"


def _event(rule: Mapping[str, Any], key: str, transition: str, info: Mapping[str, Any],
           now: float, text: str) -> dict[str, Any]:
    return {
        "rule_id": rule["id"], "rule_label": rule.get("label") or describe(rule),
        "kind": rule["kind"], "transition": transition, "key": key,
        "label": info.get("label", ""), "lat": info.get("lat"), "lon": info.get("lon"),
        "text": text, "t": now, "webhook": bool(rule.get("webhook")),
    }


def _enter_text(rule: Mapping[str, Any], info: Mapping[str, Any]) -> str:
    label = str(info.get("label") or "")
    kind = rule["kind"]
    where = rule.get("label") or describe(rule)
    if kind == "aircraft" or kind == "vessel":
        return f"{label} is being reported ({where})"
    if kind == "area":
        return f"{label} entered {where}"
    if kind == "proximity":
        return f"{label}: {info.get('text')}"
    if kind == "weather":
        return f"{where}: {label} ({info.get('text')})"
    return f"{where}: {label}, {info.get('text')}"


def _leave_text(rule: Mapping[str, Any], held: Mapping[str, Any], why: str) -> str:
    label = str(held.get("label") or "")
    where = rule.get("label") or describe(rule)
    kind = rule["kind"]
    if kind in ("aircraft", "vessel"):
        return f"{label} is no longer reported ({where})"
    if kind == "area":
        return f"{label} left {where}" + (f" ({why})" if why else "")
    if kind == "proximity":
        return f"{label} are no longer together" + (f" ({why})" if why else "")
    if kind == "weather":
        return f"{where}: back under the threshold" if not why else f"{where}: {why}"
    return f"{where}: {label} is over"


def evaluate(rules: Sequence[Mapping[str, Any]], snapshot: Mapping[str, Any],
             state: Mapping[str, Any]) -> tuple[list[dict[str, Any]], dict[str, Any]]:
    """Events since the last state, and the new state. Pure: inputs are not changed.

    ``state`` is ``{"inside": {rule_id: {key: {"since", "seen", "label", "lat", "lon",
    "lasting"}}}}``. A key enters once and leaves once. Keys an instantaneous event
    put there (an earthquake, a conflict report) never leave with an event; they are
    dropped quietly when the feed no longer lists them.
    """
    now = float(snapshot.get("now") or time.time())
    raw_inside = state.get("inside")
    old_inside: Mapping[str, Any] = raw_inside if isinstance(raw_inside, Mapping) else {}
    new_inside: dict[str, dict[str, dict[str, Any]]] = {}
    events: list[dict[str, Any]] = []
    seen = _seen_keys(snapshot)
    for rule in rules:
        rid = str(rule.get("id"))
        held = {k: dict(v) for k, v in (old_inside.get(rid) or {}).items()}
        if not rule.get("enabled", True):
            new_inside[rid] = held
            continue
        matches, _, grace = _rule_matches(rule, snapshot, now)
        if matches is None:
            # Source down or no data: hold everything, say nothing.
            new_inside[rid] = held
            continue
        enter_word, leave_word = _words(rule)
        fired = 0
        current: dict[str, dict[str, Any]] = {}
        for key, info in matches.items():
            prev = held.get(key)
            if prev is None:
                if fired < PER_RULE_EVENT_CAP:
                    events.append(_event(rule, key, enter_word, info, now,
                                         _enter_text(rule, info)))
                fired += 1
                prev = {"since": now, "lasting": info.get("lasting", True),
                        "source": info.get("source", "")}
            current[key] = {**prev, "seen": now, "label": info.get("label", ""),
                            "lat": info.get("lat"), "lon": info.get("lon")}
        if fired > PER_RULE_EVENT_CAP:
            events.append(_event(rule, "more", enter_word, {"label": ""}, now,
                                 f"{rule.get('label') or describe(rule)}: "
                                 f"{fired - PER_RULE_EVENT_CAP} more not listed"))
        for key, prev in held.items():
            if key in current:
                continue
            src = str(prev.get("source") or "")
            if src and not _source_ok(snapshot, src):
                current[key] = prev  # its own feed is down: no news is not a leave
                continue
            reported = key in seen
            if grace > 0 and not reported and now - float(prev.get("seen") or 0) < grace:
                current[key] = prev  # out of the feed for now: wait before calling it gone
                continue
            if prev.get("lasting", True) is False:
                continue  # an instantaneous event aged out of its feed
            why = "" if reported or grace == 0 else "no longer reported"
            events.append(_event(rule, key, leave_word, prev, now, _leave_text(rule, prev, why)))
        new_inside[rid] = current
    return events, {"inside": new_inside}


# ---------------------------------------------------------------------------
# Store: rules, state and the event log, in memory and optionally on disk
# ---------------------------------------------------------------------------


def watch_file() -> Path | None:
    raw = (os.environ.get(WATCH_FILE_ENV) or "").strip()
    return Path(raw).expanduser() if raw else None


class WatchStore:
    """The rules, the evaluation state and the event log, guarded by one lock."""

    def __init__(self, path: Path | None) -> None:
        self.path = path
        self.lock = threading.Lock()
        self.rules: list[dict[str, Any]] = []
        self.state: dict[str, Any] = {"inside": {}}
        self.events: list[dict[str, Any]] = []
        self.seq = 0
        self.error = ""
        self.last_run: float | None = None
        self.sources: dict[str, Any] = {}
        self.anon_salt = secrets.token_hex(16)
        self._load()

    def _load(self) -> None:
        if self.path is None or not self.path.exists():
            return
        try:
            data = json.loads(self.path.read_text(encoding="utf-8"))
            if not isinstance(data, dict):
                raise ValueError("not an object")
            rules = [make_rule(r) for r in data.get("rules") or [] if isinstance(r, dict)]
        except (OSError, ValueError) as exc:
            stamp = datetime.now(UTC).strftime("%Y%m%dT%H%M%S")
            keep = self.path.with_name(f"{self.path.stem}.bad-{stamp}{self.path.suffix}")
            with contextlib.suppress(OSError):
                self.path.replace(keep)
            self.error = (f"The watch file could not be read ({exc.__class__.__name__}); "
                          f"it was kept as {keep.name} and a new one started.")
            return
        self.rules = rules
        salt = data.get("anon_salt")
        if isinstance(salt, str) and len(salt) >= 16:
            self.anon_salt = salt
        state = data.get("state")
        if isinstance(state, dict) and isinstance(state.get("inside"), dict):
            self.state = {"inside": state["inside"]}
        events = data.get("events")
        if isinstance(events, list):
            self.events = [e for e in events if isinstance(e, dict)][-EVENT_LOG_MAX:]
        self.seq = max([int(e.get("seq") or 0) for e in self.events] + [int(data.get("seq") or 0)])

    def _save(self) -> None:
        if self.path is None:
            return
        payload = {"version": 1, "rules": self.rules, "state": self.state,
                   "events": self.events, "seq": self.seq, "anon_salt": self.anon_salt}
        try:
            self.path.parent.mkdir(parents=True, exist_ok=True)
            tmp = self.path.with_suffix(self.path.suffix + ".tmp")
            tmp.write_text(json.dumps(payload, separators=(",", ":")), encoding="utf-8")
            tmp.replace(self.path)
            self.error = ""
        except OSError as exc:
            self.error = f"The watch file could not be written: {exc.strerror or exc}."

    @property
    def persistent(self) -> bool:
        return self.path is not None

    def list_rules(self) -> list[dict[str, Any]]:
        with self.lock:
            return [dict(r) for r in self.rules]

    def add_rule(self, rule: dict[str, Any]) -> dict[str, Any]:
        with self.lock:
            self.rules = [r for r in self.rules if r["id"] != rule["id"]] + [rule]
            self._save()
        return rule

    def delete_rule(self, rule_id: str) -> bool:
        with self.lock:
            before = len(self.rules)
            self.rules = [r for r in self.rules if r["id"] != rule_id]
            inside = dict(self.state.get("inside") or {})
            inside.pop(rule_id, None)
            self.state = {"inside": inside}
            gone = len(self.rules) < before
            if gone:
                self._save()
            return gone

    def inside_counts(self) -> dict[str, int]:
        with self.lock:
            return {rid: len(keys) for rid, keys in (self.state.get("inside") or {}).items()}

    def inside_of(self, rule_id: str) -> list[dict[str, Any]]:
        with self.lock:
            held = (self.state.get("inside") or {}).get(rule_id) or {}
            return [{"key": k, "label": v.get("label", ""), "lat": v.get("lat"),
                     "lon": v.get("lon"), "since": iso(float(v.get("since") or 0))}
                    for k, v in held.items()]

    def commit(self, events: list[dict[str, Any]], state: dict[str, Any],
               rule_ids: Iterable[str]) -> list[dict[str, Any]]:
        """Number and keep new events, and take the new state for rules still present."""
        with self.lock:
            live = {r["id"] for r in self.rules}
            inside = {k: v for k, v in (state.get("inside") or {}).items()
                      if k in live and k in set(rule_ids)}
            # Rules added while the evaluation ran keep their (empty) state.
            for rid, held in (self.state.get("inside") or {}).items():
                if rid in live and rid not in inside:
                    inside[rid] = held
            self.state = {"inside": inside}
            kept = []
            for ev in events:
                if ev.get("rule_id") not in live:
                    continue
                self.seq += 1
                kept.append({**ev, "seq": self.seq, "time": iso(float(ev["t"]))})
            self.events = (self.events + kept)[-EVENT_LOG_MAX:]
            self._save()
            return kept

    def events_since(self, since: int, limit: int) -> list[dict[str, Any]]:
        with self.lock:
            rows = [e for e in self.events if int(e.get("seq") or 0) > since]
        return rows[-limit:]


_STORE: WatchStore | None = None
_STORE_LOCK = threading.Lock()


def get_store() -> WatchStore:
    """The store for the current SDA_WATCH_FILE (a new one if the variable changed)."""
    global _STORE
    with _STORE_LOCK:
        path = watch_file()
        if _STORE is None or _STORE.path != path:
            _STORE = WatchStore(path)
        return _STORE


def reset() -> None:
    """Forget the store, the weather cache and the loop (tests)."""
    global _STORE
    with _STORE_LOCK:
        _STORE = None
    _WEATHER.clear()
    _RUN["last"] = 0.0
    task = _RUN.get("task")
    if isinstance(task, asyncio.Task):
        task.cancel()
    _RUN["task"] = None


# ---------------------------------------------------------------------------
# Webhooks (sda.alerts targets, off unless a rule asks)
# ---------------------------------------------------------------------------


def webhook_payload(event: Mapping[str, Any], kind: str) -> dict[str, Any]:
    line = f"Vantage watch: {event.get('text')}"
    if kind == "slack":
        return {"text": line}
    if kind == "discord":
        return {"content": line}
    body = {k: event.get(k) for k in ("seq", "time", "rule_id", "rule_label", "kind",
                                      "transition", "label", "lat", "lon", "text")}
    body["source"] = "vantage watch"
    return body


def deliver(events: Sequence[Mapping[str, Any]], client: httpx.Client | None = None
            ) -> list[dict[str, Any]]:
    """Post the events whose rule asked for webhooks to the configured targets only.

    Returns one record per POST. With no rule asking, or no URL configured in
    ``sda.alerts`` (SDA_WEBHOOK_URLS), nothing is posted.
    """
    from sda import alerts

    wanted = [e for e in events if e.get("webhook")]
    if not wanted:
        return []
    config = alerts.get_config()
    targets = [t for t in config.webhooks if t.enabled]
    if not config.enabled or not targets:
        return []
    out: list[dict[str, Any]] = []
    owned = client is None
    http = client or httpx.Client(timeout=10.0)
    try:
        for ev in wanted:
            for target in targets:
                record: dict[str, Any] = {"seq": ev.get("seq"), "target": alerts.mask_url(
                    target.url), "ok": False}
                try:
                    resp = http.post(target.url, json=webhook_payload(ev, target.kind))
                    status = int(getattr(resp, "status_code", 0) or 0)
                    record.update(status_code=status, ok=200 <= status < 300)
                except Exception as exc:  # a dead webhook must not stop the watch
                    record["error"] = exc.__class__.__name__
                out.append(record)
    finally:
        if owned:
            http.close()
    return out


# ---------------------------------------------------------------------------
# Snapshot (reads the layers' caches, fetches only what a rule needs)
# ---------------------------------------------------------------------------

_WEATHER: dict[str, tuple[float, dict[str, Any]]] = {}


def _needs(rules: Sequence[Mapping[str, Any]]) -> dict[str, Any]:
    need: dict[str, Any] = {"aircraft": False, "military": False, "emergency": False,
                            "vessels": False, "sanctions": False, "ports": False,
                            "weather_points": set(), "aqi_points": set(), "cyclones": False,
                            "events": set(), "event_points": set()}
    for r in rules:
        if not r.get("enabled", True):
            continue
        kind = r["kind"]
        if kind == "aircraft":
            need["aircraft"] = True
        elif kind == "vessel":
            need["vessels"] = True
        elif kind == "proximity":
            need["vessels"] = need["ports"] = True
        elif kind == "area":
            if _area_wants(r, "aircraft"):
                need["aircraft"] = True
                need["military"] |= r.get("filter") == "military"
                need["emergency"] |= r.get("filter") == "emergency"
            if _area_wants(r, "vessels"):
                need["vessels"] = True
                need["sanctions"] |= r.get("filter") == "sanctioned"
        elif kind == "weather":
            key = point_key(float(r["lat"]), float(r["lon"]))
            if r.get("metric") == "cyclone":
                need["cyclones"] = True
            elif r.get("metric") == "aqi":
                need["aqi_points"].add(key)
            else:
                need["weather_points"].add(key)
        elif kind == "event":
            need["events"].update(r.get("sources") or EVENT_SOURCES)
            need["event_points"].add(point_key(float(r["lat"]), float(r["lon"])))
    return need


async def _guard(name: str, sources: dict[str, Any], make: Callable[[], Awaitable[Any]]
                 ) -> Any:
    """Run one source with a deadline; a failure is a sentence in ``sources``."""
    try:
        return await asyncio.wait_for(asyncio.shield(asyncio.ensure_future(make())),
                                      SOURCE_TIMEOUT_S)
    except Exception as exc:
        sources[name] = {"ok": False, "note": f"{name} did not answer ({exc.__class__.__name__})."}
        return None


async def _aircraft(need: Mapping[str, Any], now: float, sources: dict[str, Any],
                    anon_salt: str = "") -> list[dict[str, Any]]:
    from sda import aviation
    from sda.routes import worldview

    if need["military"]:
        await _guard("military aircraft", sources, aviation.military)
    if need["emergency"]:
        await _guard("emergency aircraft", sources, aviation.emergencies)
    merged: dict[str, dict[str, Any]] = {}
    known: dict[str, bool] = {}  # hex -> private, for every address adsb.lol has flags for
    for rec in list(aviation.state().store.values()):
        known[str(rec.get("hex"))] = _is_private(rec)
        if rec.get("lat") is None or now - float(rec.get("seen_at") or 0) > AIRCRAFT_MAX_AGE_S:
            continue
        merged[str(rec["hex"])] = {**rec, "privacy": "private" if _is_private(rec) else "public"}
    salt = anon_salt or _PROCESS_SALT
    cache = worldview._FLIGHTS_CACHE
    flights_fresh = cache is not None and time.monotonic() - cache[0] < FLIGHTS_MAX_AGE_S
    if cache is not None and flights_fresh:
        for f in cache[1].get("flights") or []:
            hex_id = str(f.get("icao24") or "").lower()
            if not hex_id or hex_id in merged:
                continue
            if hex_id not in known:
                # OpenSky only: adsb.lol has not confirmed the flags, so it may be LADD
                # or PIA. Kept for anonymous area counts, with no address or callsign.
                token = anon_id(hex_id, salt)
                merged[token] = {
                    "hex": token, "callsign": "", "registration": "", "type": "",
                    "operator": "", "military": False, "private": False, "privacy": "unknown",
                    "lat": f.get("lat"), "lon": f.get("lon"), "alt_m": f.get("alt_m"),
                    "squawk": "", "on_ground": bool(f.get("on_ground")),
                }
                continue
            private = known[hex_id]
            merged[hex_id] = {
                "hex": hex_id, "callsign": "" if private else str(f.get("callsign") or "").strip(),
                "registration": "", "type": "", "operator": "", "military": False,
                "private": private, "privacy": "private" if private else "public",
                "lat": f.get("lat"), "lon": f.get("lon"),
                "alt_m": f.get("alt_m"), "squawk": "", "on_ground": bool(f.get("on_ground")),
            }
    ok = bool(merged) or flights_fresh
    sources["aircraft"] = {"ok": ok, "count": len(merged),
                           "note": "" if ok else "No aircraft loaded: turn on the flights, "
                           "military or emergency layer, or add an area rule for military "
                           "or emergency aircraft."}
    return list(merged.values())


async def _vessels(need: Mapping[str, Any], now: float, sources: dict[str, Any]
                   ) -> list[dict[str, Any]]:
    from sda import maritime, ports, sanctions, vesselinfo

    key = maritime.ais_key()
    if not key:
        sources["vessels"] = {"ok": False, "note": maritime.KEY_MISSING}
        return []
    maritime.touch_stream(key)
    maritime.TRACKER.ingest(maritime.ais_rows())
    live = maritime.TRACKER.live(now)
    store = None
    if need["sanctions"]:
        store = sanctions.get_store()
        with contextlib.suppress(Exception):
            store.ensure_loaded()
    index = ports.get_index() if need["ports"] else None
    out = []
    for t in live:
        info = vesselinfo.particulars(t["mmsi"]) or {}
        row = {"mmsi": t["mmsi"], "name": t.get("name") or info.get("name") or "",
               "lat": t["lat"], "lon": t["lon"], "sog_kn": t.get("sog_kn"),
               "imo": info.get("imo") or "", "type_name": info.get("type_name") or "",
               "sanctioned": False, "in_port": None}
        if store is not None:
            with contextlib.suppress(Exception):
                row["sanctioned"] = bool(maritime.sanction_flags(t, store).get("sanction"))
        sog = _num(row["sog_kn"])
        if index is not None and index.available and sog is not None and sog < PROXIMITY_MAX_KN:
            row["in_port"] = index.containing(row["lat"], row["lon"]) is not None
        out.append(row)
    status = maritime.ais_status()
    ok = bool(status.get("connected")) or bool(out)
    note = "" if ok else (status.get("error") or "The AIS stream is starting.")
    if index is not None and not index.available:
        note = (note + " " if note else "") + ports.NO_CATALOG
    sources["vessels"] = {"ok": ok, "count": len(out), "note": note}
    return out


def _forecast_url(points: Sequence[tuple[float, float]]) -> str:
    from sda import forecastgrid

    lats = ",".join(f"{lat:g}" for lat, _ in points)
    lons = ",".join(f"{lon:g}" for _, lon in points)
    return (f"{forecastgrid.OPEN_METEO_URL}?latitude={lats}&longitude={lons}"
            "&hourly=temperature_2m,precipitation,wind_gusts_10m&wind_speed_unit=ms"
            f"&past_hours=1&forecast_hours={HORIZON_MAX_H + 1}&timezone=GMT&timeformat=unixtime")


def parse_point_forecast(data: object, count: int) -> list[dict[str, Any] | None]:
    """Open-Meteo hourly blocks (a list for several points) to per-point series."""
    blocks = data if isinstance(data, list) else [data]
    out: list[dict[str, Any] | None] = []
    for i in range(count):
        block = blocks[i] if i < len(blocks) else None
        hourly = block.get("hourly") if isinstance(block, dict) else None
        if not isinstance(hourly, dict) or not isinstance(hourly.get("time"), list):
            out.append(None)
            continue
        out.append({"times": hourly.get("time") or [],
                    "temp": hourly.get("temperature_2m") or [],
                    "rain": hourly.get("precipitation") or [],
                    "gust": hourly.get("wind_gusts_10m") or [],
                    "aqi_times": hourly.get("time") if "us_aqi" in hourly else [],
                    "aqi": hourly.get("us_aqi") or []})
    return out


async def _weather(need: Mapping[str, Any], sources: dict[str, Any]) -> dict[str, Any]:
    from sda import airquality, forecastgrid

    now_m = time.monotonic()
    result: dict[str, Any] = {}
    errors: list[str] = []
    for kind, keys in (("wx", need["weather_points"]), ("aq", need["aqi_points"])):
        stale = sorted(k for k in keys
                       if not (f"{kind}:{k}" in _WEATHER
                               and now_m - _WEATHER[f"{kind}:{k}"][0] < WEATHER_TTL_S))
        for i in range(0, len(stale), WEATHER_POINTS_PER_CALL):
            chunk = stale[i:i + WEATHER_POINTS_PER_CALL]
            pts = [(float(k.split(",")[0]), float(k.split(",")[1])) for k in chunk]
            if kind == "wx":
                status, data = await forecastgrid.fetch_open_meteo(_forecast_url(pts))
                if status != 200 or data is None:
                    errors.append(forecastgrid.RATE_LIMITED if status == 429
                                  else forecastgrid.UNAVAILABLE)
                    continue
            else:
                data, err = await airquality.fetch_open_meteo({
                    "latitude": ",".join(f"{a:.4f}" for a, _ in pts),
                    "longitude": ",".join(f"{b:.4f}" for _, b in pts),
                    "hourly": "us_aqi", "past_hours": "1",
                    "forecast_hours": str(HORIZON_MAX_H + 1), "timezone": "GMT",
                    "timeformat": "unixtime"})
                if data is None:
                    errors.append(err or airquality.UNAVAILABLE)
                    continue
            for k, parsed in zip(chunk, parse_point_forecast(data, len(chunk)), strict=False):
                if parsed is not None:
                    _WEATHER[f"{kind}:{k}"] = (now_m, parsed)
        for k in keys:
            hit = _WEATHER.get(f"{kind}:{k}")
            if hit is None:
                continue
            slot = result.setdefault(k, {})
            if kind == "wx":
                slot.update({f: hit[1][f] for f in ("times", "temp", "rain", "gust")})
            else:
                slot.update({"aqi_times": hit[1]["aqi_times"], "aqi": hit[1]["aqi"]})
    sources["weather"] = {"ok": not errors, "note": " ".join(sorted(set(errors)))}
    return result


async def _cyclones(sources: dict[str, Any]) -> list[dict[str, Any]]:
    from sda.routes import weather

    answer = await _guard("cyclones", sources, weather.weather_cyclones)
    if answer is None:
        return []
    storms = [s.model_dump() for s in answer.storms]
    sources["cyclones"] = {"ok": True, "count": len(storms), "note": ""}
    return storms


def _quake_epoch(text: object) -> float | None:
    try:
        return datetime.strptime(str(text), "%Y-%m-%d %H:%M UTC").replace(
            tzinfo=UTC).timestamp()
    except ValueError:
        return None


def _rings_of(geometry: object) -> list[list[list[float]]]:
    if not isinstance(geometry, dict):
        return []
    coords = geometry.get("coordinates")
    if geometry.get("type") == "Polygon" and isinstance(coords, list):
        return [coords[0]] if coords else []
    if geometry.get("type") == "MultiPolygon" and isinstance(coords, list):
        return [poly[0] for poly in coords if isinstance(poly, list) and poly]
    return []


async def _events(need: Mapping[str, Any], sources: dict[str, Any]
                  ) -> tuple[list[dict[str, Any]], dict[str, str]]:
    from sda import backcountry, conflict, intel

    wanted = need["events"]
    out: list[dict[str, Any]] = []
    countries: dict[str, str] = {}
    if "earthquake" in wanted:
        got = await _guard("earthquake", sources, intel._quakes)
        if got is not None:
            rows, err = got
            for q in rows:
                out.append({"source": "earthquake", "id": q.get("id"), "lat": q.get("lat"),
                            "lon": q.get("lon"), "magnitude": q.get("magnitude"),
                            "time": _quake_epoch(q.get("time")),
                            "title": q.get("title") or f"M{q.get('magnitude')} earthquake"})
            sources["earthquake"] = {"ok": bool(rows) or not err, "note": err}
    if "conflict" in wanted:
        got = await _guard("conflict", sources, conflict.geoconfirmed_events)
        if got is not None:
            for e in got.get("events") or []:
                try:
                    t = datetime.strptime(str(e.get("date")), "%Y-%m-%d").replace(
                        tzinfo=UTC).timestamp() + 43200.0
                except ValueError:
                    continue
                title = e.get("title") or e.get("place") or "Verified event"
                out.append({"source": "conflict", "id": e.get("id"), "lat": e.get("lat"),
                            "lon": e.get("lon"), "time": t,
                            "title": f"{e.get('conflict_name') or 'Conflict'}: {title}"})
            err = str(got.get("error") or "")
            sources["conflict"] = {"ok": not err, "note": err}
    if "fire" in wanted:
        got = await _guard("fire", sources, backcountry.fires_current)
        if got is not None:
            for f in got.get("features") or []:
                props = f.get("properties") or {}
                rings = _rings_of(f.get("geometry"))
                if not rings:
                    continue
                ring = rings[0]
                lat = sum(float(p[1]) for p in ring) / len(ring)
                lon = sum(float(p[0]) for p in ring) / len(ring)
                out.append({"source": "fire", "id": props.get("id"), "lat": round(lat, 4),
                            "lon": round(lon, 4), "rings": rings,
                            "title": props.get("name") or "Wildfire"})
            err = str(got.get("error") or "")
            sources["fire"] = {"ok": not err, "note": err}
    if "outage" in wanted:
        got = await _guard("outage", sources, intel.outage_alerts)
        index = await _guard("outage", sources, intel.get_index)
        if got is not None:
            alerts_rows, err = got
            for code, agg in intel.aggregate_outages(alerts_rows).items():
                if agg.get("ongoing"):
                    out.append({"source": "outage", "id": code, "iso2": code,
                                "title": f"Internet outage in {agg.get('name') or code} "
                                         f"({', '.join(agg.get('datasources') or [])})"})
            sources["outage"] = {"ok": not err and index is not None,
                                 "note": err or ("" if index is not None
                                                 else "Country borders are not loaded yet.")}
            if index is not None:
                for k in need["event_points"]:
                    lat, lon = (float(x) for x in k.split(","))
                    c = index.locate(lat, lon)
                    if c is not None:
                        countries[k] = str(getattr(c, "iso2", "") or "")
    return out, countries


async def build_snapshot(rules: Sequence[Mapping[str, Any]], now: float | None = None,
                         anon_salt: str = "") -> dict[str, Any]:
    """What the rules need, from caches first. Every source reports ok or a sentence."""
    moment = time.time() if now is None else now
    need = _needs(rules)
    sources: dict[str, Any] = {}
    snap: dict[str, Any] = {"now": moment, "aircraft": [], "vessels": [], "weather": {},
                            "cyclones": [], "events": [], "point_country": {},
                            "sources": sources}
    if need["aircraft"]:
        snap["aircraft"] = await _aircraft(need, moment, sources, anon_salt)
    if need["vessels"]:
        try:
            snap["vessels"] = await _vessels(need, moment, sources)
        except Exception as exc:
            sources["vessels"] = {"ok": False,
                                  "note": f"Ships did not load ({exc.__class__.__name__})."}
    if need["weather_points"] or need["aqi_points"]:
        snap["weather"] = await _weather(need, sources)
    if need["cyclones"]:
        snap["cyclones"] = await _cyclones(sources)
    if need["events"]:
        snap["events"], snap["point_country"] = await _events(need, sources)
    return snap


# ---------------------------------------------------------------------------
# The loop
# ---------------------------------------------------------------------------

_RUN: dict[str, Any] = {"task": None, "last": 0.0, "lock": None}


def _run_lock() -> asyncio.Lock:
    held = _RUN.get("lock")
    loop = asyncio.get_running_loop()
    if not isinstance(held, tuple) or held[0] is not loop:
        held = (loop, asyncio.Lock())
        _RUN["lock"] = held
    lock: asyncio.Lock = held[1]
    return lock


async def run_once(store: WatchStore | None = None, now: float | None = None,
                   client: httpx.Client | None = None) -> list[dict[str, Any]]:
    """Evaluate every rule once, keep and return the new events, post asked-for webhooks."""
    active = store or get_store()
    async with _run_lock():
        rules = active.list_rules()
        _RUN["last"] = time.monotonic()
        if not rules:
            active.last_run = time.time() if now is None else now
            active.sources = {}
            return []
        snapshot = await build_snapshot(rules, now, active.anon_salt)
        events, state = evaluate(rules, snapshot, {"inside": dict(
            active.state.get("inside") or {})})
        kept = active.commit(events, state, [r["id"] for r in rules])
        active.last_run = float(snapshot["now"])
        active.sources = dict(snapshot["sources"])
    if any(e.get("webhook") for e in kept):
        deliveries = await asyncio.to_thread(deliver, kept, client)
        if deliveries:
            log.info("watch: %d webhook posts", len(deliveries))
    return kept


async def run_forever() -> None:
    """Every EVAL_EVERY_S while the app runs; idle (no calls at all) with no rules."""
    while True:
        await asyncio.sleep(EVAL_EVERY_S)
        try:
            if time.monotonic() - float(_RUN["last"]) >= EVAL_EVERY_S / 2:
                await run_once()
        except asyncio.CancelledError:
            raise
        except Exception:  # one bad pass must not end the watch
            log.exception("watch: evaluation failed")


def start_loop() -> asyncio.Task[None]:
    """The evaluation loop's task, started now if it is not running (call inside a loop)."""
    task = _RUN.get("task")
    if isinstance(task, asyncio.Task) and not task.done():
        return task
    made = asyncio.get_running_loop().create_task(run_forever())
    _RUN["task"] = made
    return made


def ensure_loop() -> None:
    """Start the loop from a request if the app's lifespan did not (a mounted router)."""
    with contextlib.suppress(RuntimeError):
        start_loop()


def seconds_since_run() -> float | None:
    """Seconds since the last evaluation began in this process, or None before the first."""
    last = float(_RUN.get("last") or 0.0)
    return None if last <= 0.0 else time.monotonic() - last


def stop_loop() -> None:
    task = _RUN.get("task")
    if isinstance(task, asyncio.Task):
        task.cancel()
    _RUN["task"] = None


__all__ = [
    "CREDITS", "LIMITS_NOTE", "PRIVATE_REFUSAL", "PrivateAircraftError", "Rule",
    "WatchStore", "aircraft_matches", "build_snapshot", "check_not_private", "deliver",
    "describe", "ensure_loop", "evaluate", "get_store", "make_rule", "point_in_polygon",
    "private_identity", "reset", "run_forever", "run_once", "start_loop", "stop_loop",
    "vessel_matches",
    "weather_peak",
]
