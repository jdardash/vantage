"""Ship particulars, destination and ETA from AIS static messages, plus a short
position history for the sea-route ETA estimate and inferred port calls.

AISStream sends two static message types over the same socket and key as the
position reports (``sda.routes.worldview`` subscribes to all three):

* ``ShipStaticData`` (AIS message 5, class A): IMO number, call sign, name, ship
  type, dimensions, maximum draught, destination and the ETA as the crew typed it.
* ``StaticDataReport`` (AIS message 24, class B): part A carries the name, part B
  the ship type, call sign and dimensions.

Static data and positions arrive in any order and are kept apart, keyed by MMSI,
so the card merges them whichever came first. A destination older than
``STALE_S`` (48 h) is reported as stale, never as the current one.

The position history is in memory: one point per ``HISTORY_STEP_S`` per vessel
for ``HISTORY_S``, only while the AIS layer is on. When the track archive
(``sda.trackstore``, on when SDA_TRACK_DIR is set) holds rows for the vessel,
``positions`` reads them instead; otherwise it uses the memory copy.

Nothing here touches the network. Pure functions take ``now`` so tests can pin
the clock.
"""

from __future__ import annotations

import math
import re
import threading
import time
from array import array
from collections.abc import Callable, Iterable
from datetime import UTC, datetime
from typing import Any

STALE_S = 48 * 3600.0
STATIC_LIMIT = 20000
HISTORY_LIMIT = 4000
HISTORY_S = 12 * 3600.0
HISTORY_STEP_S = 300.0
MEAN_SPEED_WINDOW_S = 6 * 3600.0
MEAN_SPEED_MIN_POINTS = 3
MEAN_SPEED_MIN_SPAN_S = 15 * 60.0
UNDER_WAY_KN = 0.5
SOG_NOT_AVAILABLE = 102.3

STATIC_TYPES = ("ShipStaticData", "StaticDataReport")

ESTIMATE_SENTENCE = "Estimate from a sea route and recent speed"
NO_ROUTER = ("Sea-route ETAs need the optional marine extra on the server: "
             "pip install -e \".[marine]\" (searoute, Apache-2.0).")

# ITU-R M.1371-5 table 53: ship and cargo type. The second digit of 20-29 and
# 40-49 and 60-99 is the hazardous cargo category.
_TYPE_EXACT = {
    30: "Fishing",
    31: "Towing",
    32: "Towing, long or wide tow",
    33: "Dredging or underwater operations",
    34: "Diving operations",
    35: "Military operations",
    36: "Sailing",
    37: "Pleasure craft",
    50: "Pilot vessel",
    51: "Search and rescue",
    52: "Tug",
    53: "Port tender",
    54: "Anti-pollution",
    55: "Law enforcement",
    56: "Local vessel",
    57: "Local vessel",
    58: "Medical transport",
    59: "Non-combatant ship (RR Resolution 18)",
}
_TYPE_GROUP = {
    2: "Wing in ground",
    4: "High-speed craft",
    6: "Passenger",
    7: "Cargo",
    8: "Tanker",
    9: "Other",
}
_HAZARD = {1: "hazardous category A", 2: "hazardous category B",
           3: "hazardous category C", 4: "hazardous category D"}


def type_name(code: object) -> str:
    """The ITU-R M.1371 name for an AIS ship type code; '' when there is none."""
    if isinstance(code, bool) or not isinstance(code, (int, float)):
        return ""
    c = int(code)
    if c == 0:
        return "Not available"
    if c in _TYPE_EXACT:
        return _TYPE_EXACT[c]
    group = _TYPE_GROUP.get(c // 10) if 20 <= c <= 99 else None
    if group is None:
        return "Reserved" if 1 <= c <= 99 else ""
    hazard = _HAZARD.get(c % 10)
    return f"{group}, {hazard}" if hazard else group


# ---------------------------------------------------------------------------
# Field cleaning
# ---------------------------------------------------------------------------


def clean_text(value: object, limit: int = 40) -> str:
    """AIS six-bit text: '@' padding and runs of spaces removed, upper case kept."""
    if not isinstance(value, str):
        return ""
    text = re.sub(r"\s+", " ", value.replace("@", " ")).strip()
    return text[:limit]


def _int(value: object) -> int | None:
    if isinstance(value, bool):
        return None
    if isinstance(value, (int, float)) and math.isfinite(value):
        return int(value)
    return None


def _float(value: object) -> float | None:
    if isinstance(value, bool) or value is None:
        return None
    try:
        out = float(value)  # type: ignore[arg-type]
    except (TypeError, ValueError):
        return None
    return out if math.isfinite(out) else None


def clean_imo(value: object) -> str | None:
    """Seven-digit IMO number as text, or None (0 and junk mean 'not given')."""
    n = _int(value)
    return str(n) if n is not None and 1_000_000 <= n <= 9_999_999 else None


def dimensions(dim: object) -> tuple[float | None, float | None]:
    """Length (A+B) and beam (C+D) in metres from the AIS reference-point offsets."""
    if not isinstance(dim, dict):
        return None, None
    a, b, c, d = (_int(dim.get(k)) or 0 for k in ("A", "B", "C", "D"))
    length = float(a + b) if a > 0 and b > 0 else None
    beam = float(c + d) if c > 0 and d > 0 else None
    return length, beam


def eta_iso(eta: object, now: float) -> str | None:
    """The crew's ETA (month, day, hour, minute; no year) as ISO UTC.

    The year is the one that puts the date nearest to *now*, so a December ETA
    read in early January is last year's and a January ETA read on 30 December
    is next year's. Month or day 0 means not available; hour 24 and minute 60
    mean the time of day is not given, which is read as 00:00.
    """
    if not isinstance(eta, dict):
        return None
    month, day = _int(eta.get("Month")), _int(eta.get("Day"))
    hour, minute = _int(eta.get("Hour")), _int(eta.get("Minute"))
    if not month or not day or not (1 <= month <= 12) or not (1 <= day <= 31):
        return None
    hour = hour if hour is not None and 0 <= hour <= 23 else 0
    minute = minute if minute is not None and 0 <= minute <= 59 else 0
    ref = datetime.fromtimestamp(now, UTC)
    best: datetime | None = None
    for year in (ref.year - 1, ref.year, ref.year + 1):
        try:
            cand = datetime(year, month, day, hour, minute, tzinfo=UTC)
        except ValueError:
            continue
        if best is None or abs((cand - ref).total_seconds()) < abs((best - ref).total_seconds()):
            best = cand
    return iso(best.timestamp()) if best else None


def iso(epoch: float | None) -> str | None:
    if epoch is None:
        return None
    return datetime.fromtimestamp(epoch, UTC).strftime("%Y-%m-%dT%H:%M:%SZ")


def is_stale(static_time: float | None, now: float) -> bool:
    """True when the static report is older than 48 hours (or there is none)."""
    return static_time is None or now - static_time > STALE_S


# ---------------------------------------------------------------------------
# Store
# ---------------------------------------------------------------------------

_LOCK = threading.Lock()
_STATIC: dict[str, dict[str, Any]] = {}
_HISTORY: dict[str, array] = {}           # mmsi -> flat (t, lat, lon, sog) doubles
_LATEST: dict[str, tuple[float, float, float, float]] = {}
_COUNTS = {"static_messages": 0, "positions": 0}


def reset() -> None:
    """Forget everything (tests)."""
    with _LOCK:
        _STATIC.clear()
        _HISTORY.clear()
        _LATEST.clear()
        _COUNTS["static_messages"] = 0
        _COUNTS["positions"] = 0


def _blank(mmsi: str) -> dict[str, Any]:
    return {"mmsi": mmsi, "name": "", "imo": None, "callsign": "", "type_code": None,
            "type_name": "", "length_m": None, "beam_m": None, "draught_m": None,
            "destination": "", "eta_reported": None, "static_time": None,
            "voyage_time": None, "ais_class": None}


def merge_static(mmsi: object, msg: object, now: float | None = None) -> dict[str, Any] | None:
    """Fold one AISStream static message into the per-MMSI particulars.

    *msg* is the frame's ``Message`` object (holding ``ShipStaticData`` or
    ``StaticDataReport``), or either of those inner objects. Returns a copy of
    the merged record, or None when nothing usable was in it. Empty fields in a
    class B report never erase what a class A report gave.
    """
    key = str(mmsi or "").strip()
    if not key or not isinstance(msg, dict):
        return None
    now = time.time() if now is None else now
    ssd = msg.get("ShipStaticData") if "ShipStaticData" in msg else None
    sdr = msg.get("StaticDataReport") if "StaticDataReport" in msg else None
    if ssd is None and sdr is None:
        if "ImoNumber" in msg or "Destination" in msg:
            ssd = msg
        elif "ReportA" in msg or "ReportB" in msg:
            sdr = msg
    if not isinstance(ssd, dict) and not isinstance(sdr, dict):
        return None

    update: dict[str, Any] = {}
    if isinstance(ssd, dict):
        length, beam = dimensions(ssd.get("Dimension"))
        draught = _float(ssd.get("MaximumStaticDraught"))
        type_code = _int(ssd.get("Type"))
        update = {
            "ais_class": "A",
            "name": clean_text(ssd.get("Name")),
            "imo": clean_imo(ssd.get("ImoNumber")),
            "callsign": clean_text(ssd.get("CallSign"), 10),
            "type_code": type_code,
            "length_m": length, "beam_m": beam,
            "draught_m": draught if draught and draught > 0 else None,
        }
        voyage = {"destination": clean_text(ssd.get("Destination")),
                  "eta_reported": eta_iso(ssd.get("Eta"), now), "voyage_time": now}
    elif isinstance(sdr, dict):
        voyage = {}
        a, b = sdr.get("ReportA"), sdr.get("ReportB")
        if isinstance(a, dict) and a.get("Valid", True) and not sdr.get("PartNumber"):
            update["name"] = clean_text(a.get("Name"))
        if isinstance(b, dict) and b.get("Valid", True) and sdr.get("PartNumber"):
            length, beam = dimensions(b.get("Dimension"))
            update.update(type_code=_int(b.get("ShipType")),
                          callsign=clean_text(b.get("CallSign"), 10),
                          length_m=length, beam_m=beam)
        update["ais_class"] = "B"

    with _LOCK:
        rec = _STATIC.pop(key, None) or _blank(key)
        for field, value in update.items():
            if value not in (None, "") or field == "ais_class":
                if field == "ais_class" and rec.get("ais_class") == "A":
                    continue
                rec[field] = value
        rec.update(voyage)
        if rec.get("type_code") is not None:
            rec["type_name"] = type_name(rec["type_code"])
        rec["static_time"] = now
        _STATIC[key] = rec  # re-insert: dict order follows the last report
        while len(_STATIC) > STATIC_LIMIT:
            _STATIC.pop(next(iter(_STATIC)), None)
        _COUNTS["static_messages"] += 1
        return dict(rec)


def particulars(mmsi: object) -> dict[str, Any] | None:
    with _LOCK:
        rec = _STATIC.get(str(mmsi))
        return dict(rec) if rec else None


def all_static() -> list[dict[str, Any]]:
    with _LOCK:
        return [dict(r) for r in _STATIC.values()]


def counts() -> dict[str, int]:
    with _LOCK:
        return {**_COUNTS, "with_particulars": len(_STATIC), "with_history": len(_HISTORY)}


def clean_sog(value: object) -> float | None:
    sog = _float(value)
    if sog is None or sog < 0 or sog >= SOG_NOT_AVAILABLE:
        return None
    return sog


def record_position(mmsi: object, t: float, lat: float, lon: float, sog: object) -> None:
    """Keep the latest fix, and one point per HISTORY_STEP_S for HISTORY_S."""
    key = str(mmsi or "").strip()
    if not key:
        return
    speed = clean_sog(sog)
    s = -1.0 if speed is None else speed
    with _LOCK:
        prev = _LATEST.pop(key, None)
        if prev is not None and t < prev[0]:
            _LATEST[key] = prev  # out of order: keep the newer fix, skip this one
            return
        _LATEST[key] = (t, lat, lon, s)
        while len(_LATEST) > STATIC_LIMIT:
            _LATEST.pop(next(iter(_LATEST)), None)
        hist = _HISTORY.pop(key, None)
        if hist is None:
            hist = array("d")
        if not hist or t - hist[-4] >= HISTORY_STEP_S:
            hist.extend((t, lat, lon, s))
        cut = 0
        while cut < len(hist) and hist[cut] < t - HISTORY_S:
            cut += 4
        if cut:
            del hist[:cut]
        _HISTORY[key] = hist
        while len(_HISTORY) > HISTORY_LIMIT:
            _HISTORY.pop(next(iter(_HISTORY)), None)
        _COUNTS["positions"] += 1


def latest(mmsi: object) -> dict[str, Any] | None:
    with _LOCK:
        row = _LATEST.get(str(mmsi))
    if row is None:
        return None
    t, lat, lon, s = row
    return {"t": t, "lat": lat, "lon": lon, "sog_kn": None if s < 0 else s}


def latest_all() -> dict[str, dict[str, Any]]:
    with _LOCK:
        rows = list(_LATEST.items())
    return {k: {"t": t, "lat": lat, "lon": lon, "sog_kn": None if s < 0 else s}
            for k, (t, lat, lon, s) in rows}


def tracked_mmsis() -> list[str]:
    with _LOCK:
        return list(_HISTORY)


def _local_history(mmsi: str, start: float, end: float) -> list[dict[str, Any]]:
    with _LOCK:
        hist = _HISTORY.get(mmsi)
        flat = list(hist) if hist is not None else []
        last = _LATEST.get(mmsi)
    out = []
    for i in range(0, len(flat), 4):
        t, lat, lon, s = flat[i:i + 4]
        if start <= t <= end:
            out.append({"t": t, "lat": lat, "lon": lon, "sog_kn": None if s < 0 else s})
    if last is not None and start <= last[0] <= end and (not out or last[0] > out[-1]["t"]):
        t, lat, lon, s = last
        out.append({"t": t, "lat": lat, "lon": lon, "sog_kn": None if s < 0 else s})
    return out


def _archive_history(mmsi: str, start: float, end: float) -> list[dict[str, Any]] | None:
    """Rows from the track archive (sda.trackstore); None when it is off or holds none.

    The archive is opt-in (SDA_TRACK_DIR). Without it, or on any archive fault,
    ``positions`` falls back to the 12 hours held in memory here.
    """
    from sda import trackstore

    if not trackstore.enabled():
        return None
    try:
        rows = trackstore.track("ship", mmsi, start, end)
    except Exception:  # noqa: BLE001 - an archive fault falls back to memory
        return None
    out = []
    for r in rows or []:
        if not isinstance(r, dict):
            continue
        t, lat, lon = _float(r.get("t")), _float(r.get("lat")), _float(r.get("lon"))
        if t is None or lat is None or lon is None:
            continue
        out.append({"t": t, "lat": lat, "lon": lon, "sog_kn": clean_sog(r.get("spd")),
                    "hdg": _float(r.get("hdg")), "ground": bool(r.get("ground"))})
    return out or None


def positions(mmsi: object, start: float, end: float) -> tuple[list[dict[str, Any]], str]:
    """Positions of one vessel in [start, end], oldest first, and where they came from."""
    key = str(mmsi)
    archived = _archive_history(key, start, end)
    if archived:
        return sorted(archived, key=lambda r: r["t"]), "archive"
    return _local_history(key, start, end), "memory"


def mean_speed(points: Iterable[dict[str, Any]], now: float,
               window_s: float = MEAN_SPEED_WINDOW_S) -> float | None:
    """Mean speed over ground in the last *window_s*, or None with too little data."""
    pts = [p for p in points if now - window_s <= p["t"] <= now and p.get("sog_kn") is not None]
    if len(pts) < MEAN_SPEED_MIN_POINTS:
        return None
    if pts[-1]["t"] - pts[0]["t"] < MEAN_SPEED_MIN_SPAN_S:
        return None
    return sum(float(p["sog_kn"]) for p in pts) / len(pts)


# ---------------------------------------------------------------------------
# ETA estimate
# ---------------------------------------------------------------------------

Router = Callable[[tuple[float, float], tuple[float, float]],
                  tuple[float, list[list[float]]]]
ROUTE_POINTS_MAX = 300


def searoute_router(origin: tuple[float, float], dest: tuple[float, float]
                    ) -> tuple[float, list[list[float]]]:
    """Distance in nautical miles and the (lon, lat) line of a sea route.

    searoute (Apache-2.0) routes over its bundled marine network; it calls no
    service. Raises ImportError when the [marine] extra is not installed.
    """
    import searoute  # type: ignore[import-untyped]

    feature = searoute.searoute([origin[0], origin[1]], [dest[0], dest[1]], units="naut")
    length = float(feature.properties["length"])
    coords = [[float(c[0]), float(c[1])] for c in feature.geometry["coordinates"]]
    return length, coords


def thin(coords: list[list[float]], limit: int = ROUTE_POINTS_MAX) -> list[list[float]]:
    if len(coords) <= limit:
        return coords
    step = math.ceil(len(coords) / limit)
    out = coords[::step]
    if out[-1] != coords[-1]:
        out.append(coords[-1])
    return out


def eta_estimate(lat: float, lon: float, dest_lat: float, dest_lon: float,
                 mean_kn: float | None, now: float,
                 router: Router | None = None) -> dict[str, Any]:
    """Sea-route distance to the destination divided by the recent mean speed.

    Always returns a dict: ``eta_estimate`` is None with a ``reason`` sentence
    when it cannot be worked out. The answer is an estimate and says so.
    """
    out: dict[str, Any] = {"eta_estimate": None, "distance_nm": None, "hours": None,
                           "mean_speed_kn": None if mean_kn is None else round(mean_kn, 1),
                           "route": [], "estimate": True, "sentence": ESTIMATE_SENTENCE,
                           "reason": None}
    route = router or searoute_router
    try:
        distance_nm, coords = route((lon, lat), (dest_lon, dest_lat))
    except ImportError:
        out["reason"] = NO_ROUTER
        return out
    except Exception as exc:  # noqa: BLE001 - a routing fault is a sentence, not a 500
        out["reason"] = f"No sea route was found ({type(exc).__name__})."
        return out
    out["distance_nm"] = round(distance_nm, 1)
    out["route"] = thin(coords)
    if mean_kn is None:
        out["reason"] = ("Not enough recent positions for a mean speed (needs 15 minutes "
                         "of reports in the last 6 hours).")
        return out
    if mean_kn < UNDER_WAY_KN:
        out["reason"] = "Not under way (mean speed under 0.5 kn in the last 6 hours)."
        return out
    hours = distance_nm / mean_kn
    out["hours"] = round(hours, 2)
    out["eta_estimate"] = iso(now + hours * 3600.0)
    return out


def age_text(seconds: float) -> str:
    """'3 h', '2 d' style age for sentences."""
    if seconds < 3600:
        return f"{max(1, int(seconds // 60))} min"
    if seconds < 48 * 3600:
        return f"{int(seconds // 3600)} h"
    return f"{int(seconds // 86400)} d"


def destination_block(rec: dict[str, Any] | None, now: float) -> dict[str, Any]:
    """The destination with its age; a stale one is flagged, never shown as current."""
    if not rec or rec.get("voyage_time") is None:
        return {"text": "", "current": None, "stale": None, "reported_at": None,
                "note": "No voyage report (AIS message 5) received for this vessel yet."}
    t = float(rec["voyage_time"])
    stale = is_stale(t, now)
    text = str(rec.get("destination") or "")
    note = None
    if stale:
        note = (f"Last reported {age_text(now - t)} ago; it may no longer be current.")
    elif not text:
        note = "The crew has not entered a destination."
    return {"text": text, "current": None if stale else (text or None), "stale": stale,
            "reported_at": iso(t), "eta_reported": rec.get("eta_reported"), "note": note}


def utc_now() -> float:
    return datetime.now(UTC).timestamp()


__all__ = [
    "ESTIMATE_SENTENCE", "STALE_S", "STATIC_TYPES", "all_static", "clean_text", "counts",
    "destination_block", "eta_estimate", "eta_iso", "is_stale", "latest", "latest_all",
    "mean_speed", "merge_static", "particulars", "positions", "record_position", "reset",
    "searoute_router", "tracked_mmsis", "type_name",
]
