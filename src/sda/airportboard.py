"""Airport board: arrivals, departures, runway in use and movements, from live data.

Flightradar24 sells an airport's arrivals and departures, its runway usage and
its movements per day (Silver and Gold) and an airport view (Business). Airline
schedules are not free, so this board is built from what the aircraft
themselves report, and every part of it is an estimate:

* Inbound: aircraft in the air whose VRS standing-data route (CC0, per
  callsign, ``aviation.lookup_route``) has a leg ending here, sorted by an
  estimated arrival: great-circle distance over ground speed, plus an approach
  allowance of 10 minutes while the aircraft is 40 nm or more out. An aircraft
  with no route on file that is low, close and pointing at the field is listed
  too, marked as inferred from its track.
* Outbound: aircraft on the ground within 5 km whose route has a leg starting
  here.
* Last 24 h: landings and departures, each a change between ground and air
  within 5 km of the field. They come from the B2 track archive when it exists
  (``SDA_TRACK_DIR/tracks.sqlite``) and from what this board itself saw while
  it was open.
* Runway in use: the runway end whose heading is within 20 deg of the landing
  tracks of the last 30 minutes (landings seen plus aircraft on short final).
* Movements per hour over the last 24 hours, METAR and TAF (sda.avwx).

Positions come from the OpenSky answer the Aircraft layer already holds (no
extra request) and from adsb.lol records this process has (sda.aviation). When
neither covers the airport, one adsb.lol ``/v2/point`` request is made through
the shared daily budget, at most once every five minutes per airport. Aircraft
flagged private (PIA or LADD) are never listed, only counted.

Frames: geodetic degrees, distances on a sphere of the mean Earth radius,
headings in degrees true. Times are unix seconds UTC.
"""

from __future__ import annotations

import asyncio
import math
import os
import re
import sqlite3
import time
from collections import deque
from collections.abc import Iterable, Mapping
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

from sda import aviation

HEADLINE = "Estimated from live positions; no airline schedules"
METHOD = (
    "Inbound: aircraft whose filed route (VRS standing data) ends here, arrival "
    "estimated as distance over ground speed plus 10 minutes for the approach while "
    "40 nm or more out. Outbound: aircraft on the ground within 5 km whose route starts "
    "here. Landings and departures: a change between ground and air within 5 km. "
    "Runway in use: the runway whose heading is within 20 deg of the last 30 minutes' "
    "landing tracks. None of this comes from an airline schedule."
)
WITHHELD_NOTE = "aircraft withheld at their owners' request (PIA or LADD)"
ROUTE_CREDIT = aviation.ROUTE_SOURCE
POSITION_CREDITS = {
    "opensky": "OpenSky Network (live states the Aircraft layer holds)",
    "adsblol": aviation.ADSBLOL_SOURCE,
    "archive": "Vantage track archive (this machine)",
}
RUNWAY_CREDIT = "Runways: OurAirports (public domain)"
AIRPORT_CREDIT = "Airport: OurAirports (public domain)"

KT_PER_MPS = 1.0 / 0.514444
M_PER_FT = 0.3048

BOARD_RADIUS_NM = 150.0  # inbound search radius
SAMPLE_RADIUS_NM = 150  # adsb.lol /v2/point radius (it allows up to 250)
GROUND_RADIUS_KM = 5.0  # "at the airport"
APPROACH_NM = 40.0
APPROACH_ALLOWANCE_S = 600.0
MIN_GS_KT = 50.0  # slower than this in the air: no arrival estimate
RUNWAY_TOLERANCE_DEG = 20.0
PARALLEL_DEG = 5.0
RUNWAY_WINDOW_S = 1800.0
MOVEMENT_WINDOW_S = 86400.0
TRANSITION_GAP_S = 1200.0  # two reports further apart than this are not one movement
DEDUPE_S = 600.0
POSITION_MAX_AGE_S = 300.0
SAMPLE_GAP_S = 300.0
DUE_DROP_S = 300.0  # an arrival estimate this far in the past is dropped
FINAL_KM = 15.0
FINAL_MAX_HEIGHT_M = 1000.0
FINAL_POINTING_DEG = 30.0
TRACK_INFER_KM = 60.0  # no route: inferred inbound only this close
TRACK_INFER_MAX_HEIGHT_M = 3000.0
ROUTE_LOOKUPS_PER_BOARD = 40
ROUTE_CONCURRENCY = 6
MAX_WATCHED = 50
MAX_MOVEMENTS = 5000
MAX_ROWS = 60
ARCHIVE_BOX_KM = 15.0
ARCHIVE_MAX_ROWS = 200_000

_CODE_RE = re.compile(r"^[A-Z0-9]{3,4}$")


def utc_iso(t: float | None) -> str | None:
    if t is None:
        return None
    try:
        return datetime.fromtimestamp(t, UTC).strftime("%Y-%m-%dT%H:%M:%SZ")
    except (OverflowError, OSError, ValueError):
        return None


def _num(value: object) -> float | None:
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        return None
    f = float(value)
    return f if math.isfinite(f) else None


def angle_diff(a: float, b: float) -> float:
    return abs((a - b + 180.0) % 360.0 - 180.0)


def normalize_code(code: object) -> str | None:
    if not isinstance(code, str):
        return None
    c = code.strip().upper()
    return c if _CODE_RE.match(c) else None


# ---------------------------------------------------------------------------
# Positions: one shape for every source
# ---------------------------------------------------------------------------


def position(
    hex_id: str, t: float, lat: float, lon: float, *, callsign: str = "", type_: str = "",
    alt_m: float | None = None, on_ground: bool = False, gs_kt: float | None = None,
    track: float | None = None, vrate_mps: float | None = None, private: bool = False,
    military: bool = False, source: str = "",
) -> dict[str, Any]:
    return {"hex": hex_id, "t": t, "lat": lat, "lon": lon, "callsign": callsign.strip(),
            "type": type_, "alt_m": alt_m, "on_ground": on_ground, "gs_kt": gs_kt,
            "track": track, "vrate_mps": vrate_mps, "private": private,
            "military": military, "source": source}


def from_opensky(payload: Mapping[str, Any], now: float) -> list[dict[str, Any]]:
    """Packed /api/flights rows (routes/worldview.py FLIGHT_FIELDS) as positions."""
    fields = payload.get("fields")
    rows = payload.get("rows")
    if not isinstance(fields, list) or not isinstance(rows, list):
        return []
    at = {name: i for i, name in enumerate(fields)}
    need = ("icao24", "lat", "lon")
    if any(k not in at for k in need):
        return []
    t = _num(payload.get("time")) or now

    def get(row: list[Any], key: str) -> Any:
        i = at.get(key)
        return row[i] if i is not None and i < len(row) else None

    out = []
    for row in rows:
        if not isinstance(row, list):
            continue
        lat, lon = _num(get(row, "lat")), _num(get(row, "lon"))
        hex_id = get(row, "icao24")
        if lat is None or lon is None or not isinstance(hex_id, str):
            continue
        vel = _num(get(row, "velocity"))
        out.append(position(
            hex_id.lower(), t, lat, lon, callsign=str(get(row, "callsign") or ""),
            type_=str(get(row, "type") or ""), alt_m=_num(get(row, "alt_m")),
            on_ground=bool(get(row, "on_ground")),
            gs_kt=vel * KT_PER_MPS if vel is not None else None,
            track=_num(get(row, "heading")), vrate_mps=_num(get(row, "vertical_rate")),
            military=bool(get(row, "military")), source="opensky"))
    return out


def from_adsblol(rec: Mapping[str, Any]) -> dict[str, Any] | None:
    """One sda.aviation store record as a position (None without a fix)."""
    lat, lon = _num(rec.get("lat")), _num(rec.get("lon"))
    if lat is None or lon is None or rec.get("position_source") == "last":
        return None
    air = rec.get("air") if isinstance(rec.get("air"), Mapping) else {}
    rate_fpm = _num(air.get("baro_rate")) if air else None
    if rate_fpm is None and air:
        rate_fpm = _num(air.get("geom_rate"))
    return position(
        str(rec.get("hex") or ""), float(rec.get("seen_at") or 0.0), lat, lon,
        callsign=str(rec.get("callsign") or ""), type_=str(rec.get("type") or ""),
        alt_m=_num(rec.get("alt_m")), on_ground=bool(rec.get("on_ground")),
        gs_kt=_num(rec.get("gs_kt")), track=_num(rec.get("track")),
        vrate_mps=rate_fpm * M_PER_FT / 60.0 if rate_fpm is not None else None,
        private=bool(rec.get("private")), military=bool(rec.get("military")),
        source="adsblol")


def merge_positions(*pools: Iterable[dict[str, Any]]) -> dict[str, dict[str, Any]]:
    """Newest position per address across every pool."""
    out: dict[str, dict[str, Any]] = {}
    for pool in pools:
        for p in pool:
            if not p.get("hex"):
                continue
            old = out.get(p["hex"])
            if old is None or p["t"] > old["t"]:
                if old is not None and old.get("private"):
                    p = {**p, "private": True}
                out[p["hex"]] = p
            elif p.get("private"):
                old["private"] = True
    return out


def near(positions: Iterable[dict[str, Any]], lat: float, lon: float,
         radius_km: float) -> list[dict[str, Any]]:
    out = []
    for p in positions:
        d = aviation.haversine_km(lat, lon, p["lat"], p["lon"])
        if d <= radius_km:
            out.append({**p, "distance_km": d})
    return out


# ---------------------------------------------------------------------------
# Inbound and outbound
# ---------------------------------------------------------------------------


def inbound_estimate(pos: Mapping[str, Any], lat: float, lon: float,
                     now: float) -> dict[str, Any] | None:
    """Distance and estimated arrival for an aircraft bound for (lat, lon).

    Arrival = now + distance / ground speed, plus APPROACH_ALLOWANCE_S while the
    aircraft is APPROACH_NM or more out (the descent and approach are still
    ahead of it; closer in, its ground speed already reflects them). None when
    the ground speed is unknown or under MIN_GS_KT.
    """
    gs = _num(pos.get("gs_kt"))
    if gs is None or gs < MIN_GS_KT:
        return None
    dist_nm = aviation.haversine_km(pos["lat"], pos["lon"], lat, lon) / aviation.NM_KM
    seconds = dist_nm / gs * 3600.0
    allowance = APPROACH_ALLOWANCE_S if dist_nm >= APPROACH_NM else 0.0
    eta = float(pos.get("t") or now) + seconds + allowance
    return {"distance_nm": round(dist_nm, 1), "eta_t": eta, "eta": utc_iso(eta),
            "minutes": max(0, round((eta - now) / 60.0)),
            "allowance_min": round(allowance / 60.0),
            "position_age_s": max(0, round(now - float(pos.get("t") or now))),
            "estimate": True}


def _route_airports(route: Mapping[str, Any] | None) -> list[dict[str, Any]]:
    if not isinstance(route, Mapping):
        return []
    return [dict(a) for a in (route.get("_airports") or [])
            if isinstance(a, Mapping) and isinstance(a.get("icao"), str)]


def _brief_airport(a: Mapping[str, Any]) -> dict[str, Any]:
    return {"icao": str(a.get("icao") or "").upper(), "iata": str(a.get("iata") or "")[:3],
            "name": str(a.get("name") or "")[:80],
            "location": str(a.get("location") or "")[:60]}


def route_leg_to(route: Mapping[str, Any] | None, pos: Mapping[str, Any],
                 icao: str) -> dict[str, Any] | None:
    """The origin of the leg this aircraft flies to *icao*, when its route has one."""
    if route is None:
        return None
    summary = aviation.route_summary(route, pos.get("lat"), pos.get("lon"), pos.get("track"))
    if summary is None or summary["destination"]["icao"] != icao:
        return None
    if summary.get("plausible") is False:
        return None
    origin: dict[str, Any] = summary["origin"]
    return origin


def route_leg_from(route: Mapping[str, Any] | None, icao: str) -> dict[str, Any] | None:
    """The next stop after *icao* on a route, for an aircraft on the ground there."""
    airports = _route_airports(route)
    for i, a in enumerate(airports[:-1]):
        if str(a["icao"]).upper() == icao:
            return _brief_airport(airports[i + 1])
    return None


def route_ends_at(route: Mapping[str, Any] | None, icao: str) -> dict[str, Any] | None:
    """The previous stop when *icao* is the last airport of the route."""
    airports = _route_airports(route)
    if len(airports) >= 2 and str(airports[-1]["icao"]).upper() == icao:
        return _brief_airport(airports[-2])
    return None


def pointing_at(pos: Mapping[str, Any], lat: float, lon: float,
                tolerance: float = FINAL_POINTING_DEG) -> bool:
    track = _num(pos.get("track"))
    if track is None:
        return False
    return angle_diff(aviation.bearing_deg(pos["lat"], pos["lon"], lat, lon), track) <= tolerance


def height_above(pos: Mapping[str, Any], elevation_m: float) -> float | None:
    alt = _num(pos.get("alt_m"))
    return None if alt is None else alt - elevation_m


def track_inbound(pos: Mapping[str, Any], lat: float, lon: float, elevation_m: float) -> bool:
    """No route on file, but low, close, pointing at the field and not climbing."""
    if pos.get("on_ground") or pos.get("distance_km", 1e9) > TRACK_INFER_KM:
        return False
    h = height_above(pos, elevation_m)
    if h is None or h > TRACK_INFER_MAX_HEIGHT_M:
        return False
    vr = _num(pos.get("vrate_mps"))
    if vr is not None and vr > 1.0:
        return False
    return pointing_at(pos, lat, lon)


def on_final(pos: Mapping[str, Any], lat: float, lon: float, elevation_m: float) -> bool:
    if pos.get("on_ground") or pos.get("distance_km", 1e9) > FINAL_KM:
        return False
    h = height_above(pos, elevation_m)
    if h is None or h > FINAL_MAX_HEIGHT_M:
        return False
    vr = _num(pos.get("vrate_mps"))
    if vr is not None and vr > 0.5:
        return False
    return pointing_at(pos, lat, lon)


# ---------------------------------------------------------------------------
# Landings and departures
# ---------------------------------------------------------------------------


def detect_movements(rows: Iterable[Mapping[str, Any]], lat: float, lon: float,
                     radius_km: float = GROUND_RADIUS_KM,
                     gap_s: float = TRANSITION_GAP_S) -> list[dict[str, Any]]:
    """Landings and departures in a set of position rows, oldest first.

    Rows are ``{hex, t, lat, lon, on_ground, track}`` (more keys are kept). A
    landing is an air row followed by a ground row within *radius_km* of the
    airport; a departure is a ground row there followed by an air row. Two rows
    more than *gap_s* apart are not read as one movement. The time is the first
    row in the new state, and the track is the air row's.
    """
    by_hex: dict[str, list[Mapping[str, Any]]] = {}
    for r in rows:
        if r.get("hex") and _num(r.get("t")) is not None:
            by_hex.setdefault(str(r["hex"]), []).append(r)
    out: list[dict[str, Any]] = []
    for hex_id, seq in by_hex.items():
        seq.sort(key=lambda r: float(r["t"]))
        for a, b in zip(seq, seq[1:], strict=False):
            if float(b["t"]) - float(a["t"]) > gap_s:
                continue
            ga, gb = bool(a.get("on_ground")), bool(b.get("on_ground"))
            if ga == gb:
                continue
            ground, air = (b, a) if gb else (a, b)
            if aviation.haversine_km(lat, lon, float(ground["lat"]), float(ground["lon"])) \
                    > radius_km:
                continue
            out.append({
                "hex": hex_id, "kind": "landing" if gb else "departure",
                "t": float(b["t"]), "track": _num(air.get("track")),
                "callsign": str(b.get("callsign") or a.get("callsign") or "").strip(),
                "type": str(b.get("type") or a.get("type") or ""),
                "private": bool(a.get("private") or b.get("private")),
                "source": str(b.get("source") or ""),
            })
    out.sort(key=lambda m: m["t"])
    return out


def dedupe_movements(moves: Iterable[dict[str, Any]]) -> list[dict[str, Any]]:
    """One movement per aircraft, kind and DEDUPE_S window (archive and live overlap)."""
    out: list[dict[str, Any]] = []
    last: dict[tuple[str, str], float] = {}
    for m in sorted(moves, key=lambda m: m["t"]):
        key = (m["hex"], m["kind"])
        if key in last and m["t"] - last[key] < DEDUPE_S:
            continue
        last[key] = m["t"]
        out.append(m)
    return out


def movements_per_hour(moves: Iterable[Mapping[str, Any]], now: float,
                       hours: int = 24) -> list[dict[str, Any]]:
    """Landings and departures per UTC hour, the last *hours* hours, oldest first."""
    top = math.floor(now / 3600.0) * 3600.0
    start = top - (hours - 1) * 3600.0
    landings = [0] * hours
    departures = [0] * hours
    for m in moves:
        i = int((float(m["t"]) - start) // 3600.0)
        if 0 <= i < hours:
            (landings if m["kind"] == "landing" else departures)[i] += 1
    return [{"hour": utc_iso(start + i * 3600.0), "landings": landings[i],
             "departures": departures[i]} for i in range(hours)]


# ---------------------------------------------------------------------------
# Runways
# ---------------------------------------------------------------------------


def runway_ends(runways: Iterable[Mapping[str, Any]]) -> list[dict[str, Any]]:
    """Each open runway end with its heading (true), from its threshold coordinates.

    A runway record is the one sda.airspace returns: ``le``, ``he`` and ``line``
    ([[le_lon, le_lat], [he_lon, he_lat]]).
    """
    out = []
    for r in runways:
        if r.get("closed"):
            continue
        line = r.get("line")
        if not isinstance(line, list) or len(line) != 2:
            continue
        (lo1, la1), (lo2, la2) = line[0], line[1]
        if (la1, lo1) == (la2, lo2):
            continue
        hdg = aviation.bearing_deg(la1, lo1, la2, lo2)
        le, he = str(r.get("le") or ""), str(r.get("he") or "")
        if le:
            out.append({"end": le, "heading": round(hdg, 1), "runway": f"{le}/{he}"})
        if he:
            out.append({"end": he, "heading": round((hdg + 180.0) % 360.0, 1),
                        "runway": f"{le}/{he}"})
    return out


def runway_in_use(tracks: Iterable[float], ends: list[dict[str, Any]],
                  tolerance: float = RUNWAY_TOLERANCE_DEG) -> dict[str, Any]:
    """The runway end the landing *tracks* point along, with its parallels.

    Each track votes for the end whose heading is nearest, when within
    *tolerance*. The end with most votes wins, and every end within
    PARALLEL_DEG of its heading (28L and 28R) is named with it.
    """
    tr = [t for t in (_num(x) for x in tracks) if t is not None]
    base: dict[str, Any] = {"ends": [], "heading_deg": None, "votes": 0, "tracks": len(tr),
                            "estimate": True}
    if not ends:
        return {**base, "sentence": "No runway data for this airport (OurAirports runways "
                                    "are imported with `python -m sda.airspace import`)."}
    if not tr:
        return {**base, "sentence": "No landings seen in the last 30 minutes, so the runway "
                                    "in use cannot be told yet."}
    votes: dict[str, int] = {}
    for t in tr:
        best = min(ends, key=lambda e: angle_diff(e["heading"], t))
        if angle_diff(best["heading"], t) <= tolerance:
            votes[best["end"]] = votes.get(best["end"], 0) + 1
    if not votes:
        return {**base, "sentence": f"{len(tr)} landing track(s) seen, none within "
                                    f"{tolerance:g} deg of a runway."}
    win = max(votes, key=lambda k: (votes[k], k))
    heading = next(e["heading"] for e in ends if e["end"] == win)
    group = sorted({e["end"] for e in ends if angle_diff(e["heading"], heading) <= PARALLEL_DEG})
    n = sum(votes.get(e, 0) for e in group)
    return {**base, "ends": group, "heading_deg": round(heading), "votes": n,
            "sentence": f"Landing {'/'.join(group)} (heading {heading:.0f} deg true): "
                        f"{n} of {len(tr)} landing track(s) in the last 30 minutes."}


# ---------------------------------------------------------------------------
# Archive (task B2, optional)
# ---------------------------------------------------------------------------


def archive_path() -> Path | None:
    d = (os.environ.get("SDA_TRACK_DIR") or "").strip()
    if not d:
        return None
    p = Path(d) / "tracks.sqlite"
    return p if p.exists() else None


def archive_rows(lat: float, lon: float, start: float, end: float,
                 path: Path | None = None) -> list[dict[str, Any]]:
    """Aircraft rows near the airport from the B2 archive, or [] without one.

    Reads ``pos(kind, id, t, lat_e5, lon_e5, alt_m, spd, hdg, ground)`` within
    ARCHIVE_BOX_KM, read-only. Any error (no table yet, a locked file) gives [].
    """
    path = path or archive_path()
    if path is None:
        return []
    dlat = ARCHIVE_BOX_KM / 111.2
    dlon = dlat / max(0.05, math.cos(math.radians(lat)))
    try:
        conn = sqlite3.connect(f"file:{path.as_posix()}?mode=ro", uri=True, timeout=2.0)
        try:
            rows = conn.execute(
                "SELECT id, t, lat_e5, lon_e5, alt_m, spd, hdg, ground FROM pos"
                " WHERE kind = 'ac' AND t BETWEEN ? AND ? AND lat_e5 BETWEEN ? AND ?"
                " AND lon_e5 BETWEEN ? AND ? LIMIT ?",
                (int(start), int(end), int((lat - dlat) * 1e5), int((lat + dlat) * 1e5),
                 int((lon - dlon) * 1e5), int((lon + dlon) * 1e5), ARCHIVE_MAX_ROWS),
            ).fetchall()
        finally:
            conn.close()
    except sqlite3.Error:
        return []
    return [{"hex": r[0], "t": float(r[1]), "lat": r[2] / 1e5, "lon": r[3] / 1e5,
             "alt_m": r[4], "gs_kt": r[5], "track": r[6], "on_ground": bool(r[7]),
             "source": "archive"} for r in rows]


# ---------------------------------------------------------------------------
# What the board saw while it was open
# ---------------------------------------------------------------------------


class _Watch:
    def __init__(self, since: float) -> None:
        self.since = since
        self.last: dict[str, dict[str, Any]] = {}
        self.moves: deque[dict[str, Any]] = deque(maxlen=MAX_MOVEMENTS)
        self.sampled_at: float | None = None  # monotonic
        self.used_at = since


_WATCHES: dict[str, _Watch] = {}


def reset() -> None:
    """Forget every watched airport. Used by the tests."""
    _WATCHES.clear()


def watch_for(icao: str, now: float) -> _Watch:
    w = _WATCHES.get(icao)
    if w is None:
        if len(_WATCHES) >= MAX_WATCHED:
            oldest = min(_WATCHES, key=lambda k: _WATCHES[k].used_at)
            del _WATCHES[oldest]
        w = _WATCHES[icao] = _Watch(now)
    w.used_at = now
    return w


def observe(w: _Watch, positions: Iterable[dict[str, Any]], lat: float, lon: float,
            now: float) -> list[dict[str, Any]]:
    """Feed the latest positions near the airport; return the new movements."""
    pairs: list[dict[str, Any]] = []
    for p in positions:
        old = w.last.get(p["hex"])
        if old is not None and p["t"] > old["t"]:
            pairs += [old, p]
        if old is None or p["t"] >= old["t"]:
            w.last[p["hex"]] = p
    cutoff = now - TRANSITION_GAP_S
    for h in [h for h, p in w.last.items() if p["t"] < cutoff]:
        del w.last[h]
    known = {(m["hex"], m["kind"], m["t"]) for m in w.moves}
    new = [m for m in detect_movements(pairs, lat, lon)
           if (m["hex"], m["kind"], m["t"]) not in known]
    w.moves.extend(new)
    while w.moves and w.moves[0]["t"] < now - MOVEMENT_WINDOW_S:
        w.moves.popleft()
    return new


# ---------------------------------------------------------------------------
# The airport itself
# ---------------------------------------------------------------------------


def _airport_from_infra(code: str) -> dict[str, Any] | None:
    try:
        from sda import infra
        cat = infra.get_catalog()
        hits = cat.search(code, ["airport"], 10)
        for hit in hits:
            item = cat.get(hit["id"])
            if not item:
                continue
            f = item.get("fields") or {}
            if code in (str(f.get("icao") or "").upper(), str(f.get("iata") or "").upper(),
                        str(f.get("ident") or "").upper()):
                elev = _num(f.get("elevation_ft"))
                return {"icao": str(f.get("icao") or f.get("ident") or code).upper(),
                        "ident": str(f.get("ident") or code).upper(),
                        "iata": str(f.get("iata") or ""), "name": item.get("name") or code,
                        "municipality": f.get("municipality") or "",
                        "country": item.get("country") or "", "lat": item["lat"],
                        "lon": item["lon"], "elevation_ft": elev,
                        "type": f.get("type") or "",
                        "liveatc": f.get("liveatc_url") or aviation.liveatc_url(code),
                        "links": [u for u in (f.get("ourairports_url"), f.get("home_link"),
                                              f.get("wikipedia_link")) if u],
                        "source": AIRPORT_CREDIT}
    except Exception:  # the catalog is optional; a broken file must not break the board
        return None
    return None


def _airport_from_metar(code: str, stations: Iterable[Mapping[str, Any]]) -> dict[str, Any] | None:
    for m in stations:
        if str(m.get("id") or "").upper() == code:
            elev_m = _num(m.get("elev_m"))
            return {"icao": code, "ident": code, "iata": "", "name": code,
                    "municipality": "", "country": "", "lat": m["lat"], "lon": m["lon"],
                    "elevation_ft": elev_m / M_PER_FT if elev_m is not None else None,
                    "type": "", "liveatc": aviation.liveatc_url(code), "links": [],
                    "source": "Position of the METAR station (aviationweather.gov)"}
    return None


def _airport_from_routes(code: str) -> dict[str, Any] | None:
    for _t, route in list(aviation.state().routes.values()):
        for a in _route_airports(route):
            if code in (str(a.get("icao") or "").upper(), str(a.get("iata") or "").upper()):
                lat, lon = _num(a.get("lat")), _num(a.get("lon"))
                if lat is None or lon is None:
                    continue
                return {"icao": str(a["icao"]).upper(), "ident": str(a["icao"]).upper(),
                        "iata": str(a.get("iata") or ""), "name": str(a.get("name") or code),
                        "municipality": str(a.get("location") or ""),
                        "country": str(a.get("countryiso2") or ""), "lat": lat, "lon": lon,
                        "elevation_ft": None, "type": "",
                        "liveatc": aviation.liveatc_url(str(a["icao"])), "links": [],
                        "source": ROUTE_CREDIT}
    return None


async def _metar_stations() -> list[dict[str, Any]]:
    from sda import avwx
    data = await avwx.METAR.get(lambda: avwx._load_metars(None))
    return data if isinstance(data, list) else []


async def find_airport(code: str) -> dict[str, Any] | None:
    """The airport for an ICAO (or IATA) code: OurAirports catalog, else the METAR
    station, else an airport named in a route this process has looked up."""
    hit = _airport_from_infra(code)
    if hit is None and len(code) == 4:
        hit = _airport_from_metar(code, await _metar_stations())
    if hit is None:
        hit = _airport_from_routes(code)
    return hit


def airport_runways(ap: Mapping[str, Any]) -> tuple[list[dict[str, Any]], str | None]:
    from sda import airspace
    store = airspace.get_store()
    summary = store.summary()
    if not summary.get("available"):
        return [], str(summary.get("error") or "No runway store.")
    lat, lon = float(ap["lat"]), float(ap["lon"])
    dlon = 0.12 / max(0.05, math.cos(math.radians(lat)))
    rows = store.runways(lat - 0.12, lon - dlon, lat + 0.12, lon + dlon, 200)
    names = {str(ap.get("icao") or "").upper(), str(ap.get("ident") or "").upper()}
    mine = [r for r in rows if str(r.get("airport") or "").upper() in names]
    return mine, None


# ---------------------------------------------------------------------------
# Weather
# ---------------------------------------------------------------------------


async def weather(ap: Mapping[str, Any]) -> dict[str, Any]:
    """The airport's METAR (or the nearest within 40 km) and its TAF, decoded."""
    from sda import avwx
    lat, lon, icao = float(ap["lat"]), float(ap["lon"]), str(ap["icao"])
    out: dict[str, Any] = {"metar": None, "taf": None, "attribution": avwx.AWC_CREDIT}
    try:
        got = await avwx.metars(lat - 0.4, lon - 0.5, lat + 0.4, lon + 0.5, limit=200)
        items = got.get("items") or []
        exact = [m for m in items if m.get("id") == icao]
        pick = exact[0] if exact else None
        if pick is None and items:
            near_m = min(items, key=lambda m: aviation.haversine_km(lat, lon, m["lat"], m["lon"]))
            d = aviation.haversine_km(lat, lon, near_m["lat"], near_m["lon"])
            if d <= 40.0:
                pick = {**near_m, "note": f"No METAR from {icao}; nearest station "
                                          f"{near_m['id']}, {d:.0f} km away."}
        out["metar"] = pick
        if pick is None:
            out["metar_note"] = got.get("error") or f"No METAR within 40 km of {icao}."
        elif got.get("error"):
            out["metar_note"] = got["error"]
    except Exception:
        out["metar_note"] = "The METAR could not be read."
    if len(icao) == 4:
        try:
            taf = await avwx.taf(icao)
            out["taf"] = {"rows": taf.get("rows") or [], "raw": (taf.get("taf") or {}).get("raw"),
                          "note": taf.get("note") or taf.get("error")}
        except Exception:
            out["taf"] = {"rows": [], "raw": None, "note": "The TAF could not be read."}
    return out


# ---------------------------------------------------------------------------
# Live positions near the airport
# ---------------------------------------------------------------------------


def _opensky_positions(now: float) -> tuple[list[dict[str, Any]], float | None]:
    """What the Aircraft layer last fetched, when under POSITION_MAX_AGE_S old."""
    try:
        from sda.routes import worldview
    except Exception:
        return [], None
    cache = getattr(worldview, "_FLIGHTS_CACHE", None)
    if not cache:
        return [], None
    age = time.monotonic() - cache[0]
    if age > POSITION_MAX_AGE_S:
        return [], None
    return from_opensky(cache[1], now), age


def _store_positions(now: float) -> list[dict[str, Any]]:
    out = []
    for rec in list(aviation.state().store.values()):
        p = from_adsblol(rec)
        if p is not None and now - p["t"] <= POSITION_MAX_AGE_S:
            out.append(p)
    return out


async def live_positions(icao: str, lat: float, lon: float, now: float,
                         w: _Watch) -> tuple[list[dict[str, Any]], dict[str, Any]]:
    """Positions within BOARD_RADIUS_NM and a note on where they came from."""
    radius_km = BOARD_RADIUS_NM * aviation.NM_KM
    osky, osky_age = _opensky_positions(now)
    osky_near = near(osky, lat, lon, radius_km)
    sample = "not needed"
    if not osky_near:
        mono = time.monotonic()
        if w.sampled_at is None or mono - w.sampled_at >= SAMPLE_GAP_S:
            w.sampled_at = mono
            data = await aviation.fetch_v2(
                f"/v2/point/{lat:.3f}/{lon:.3f}/{SAMPLE_RADIUS_NM}", "lookup")
            sample = "asked adsb.lol" if data is not None else \
                "adsb.lol not asked (daily budget spent) or it did not answer"
        else:
            sample = "adsb.lol asked under 5 minutes ago"
    store_near = near(_store_positions(now), lat, lon, radius_km)
    merged = merge_positions(osky_near, store_near)
    # Privacy flags come from adsb.lol: an OpenSky row for a private hex inherits it.
    store = aviation.state().store
    for h, p in merged.items():
        rec = store.get(h)
        if rec is not None and rec.get("private"):
            p["private"] = True
    sources = []
    if osky_near:
        sources.append(POSITION_CREDITS["opensky"])
    if store_near:
        sources.append(POSITION_CREDITS["adsblol"])
    meta = {"count": len(merged), "opensky_age_s": round(osky_age) if osky_age is not None
            else None, "adsblol_sample": sample, "sources": sources}
    if merged and not osky_near:
        meta["note"] = ("Positions come from adsb.lol, asked at most every 5 minutes for "
                        "this airport to stay inside the shared daily budget; turn on the "
                        "Aircraft layer for OpenSky positions every 10 seconds.")
    if not merged:
        meta["note"] = (f"No live positions within {BOARD_RADIUS_NM:.0f} nm of {icao} yet. "
                        "Turn on the Aircraft layer (OpenSky), or wait for the adsb.lol "
                        "request budget.")
    return list(merged.values()), meta


def route_candidates(positions: Iterable[dict[str, Any]], lat: float,
                     lon: float) -> list[dict[str, Any]]:
    """Aircraft whose route could put them on this board, so overflights cost no lookup.

    On the ground within GROUND_RADIUS_KM, or in the air within 40 km, or heading
    within 60 deg of the airport. Private aircraft are never looked up.
    """
    out = []
    for p in positions:
        if p.get("private"):
            continue
        d = p.get("distance_km")
        if d is None:
            d = aviation.haversine_km(lat, lon, p["lat"], p["lon"])
        if p.get("on_ground"):
            if d <= GROUND_RADIUS_KM:
                out.append(p)
        elif d <= 40.0 or pointing_at(p, lat, lon, 60.0):
            out.append(p)
    return out


async def routes_for(positions: list[dict[str, Any]],
                     limit: int = ROUTE_LOOKUPS_PER_BOARD) -> tuple[dict[str, Any], int]:
    """VRS routes per callsign: cached ones, plus up to *limit* new lookups, nearest
    aircraft first. Returns (routes by callsign, callsigns still waiting)."""
    st = aviation.state()
    mono = time.monotonic()
    found: dict[str, Any] = {}
    missing: list[str] = []
    for p in sorted(positions, key=lambda p: p.get("distance_km", 0.0)):
        cs = aviation.airline_callsign(p.get("callsign"))
        if cs is None or cs in found or cs in missing:
            continue
        hit = st.routes.get(cs)
        if hit is not None and mono - hit[0] < aviation.ROUTE_CACHE_S:
            found[cs] = hit[1]
        else:
            missing.append(cs)
    todo, waiting = missing[:limit], len(missing) - min(limit, len(missing))
    sem = asyncio.Semaphore(ROUTE_CONCURRENCY)

    async def one(cs: str) -> None:
        async with sem:
            found[cs] = await aviation.lookup_route(cs)

    if todo:
        await asyncio.gather(*(one(cs) for cs in todo))
    return found, waiting


# ---------------------------------------------------------------------------
# The board
# ---------------------------------------------------------------------------


def _ac(p: Mapping[str, Any]) -> dict[str, Any]:
    alt = _num(p.get("alt_m"))
    return {"hex": p["hex"], "callsign": p.get("callsign") or "", "type": p.get("type") or "",
            "lat": round(float(p["lat"]), 5), "lon": round(float(p["lon"]), 5),
            "alt_ft": None if p.get("on_ground") or alt is None else round(alt / M_PER_FT),
            "gs_kt": None if p.get("gs_kt") is None else round(float(p["gs_kt"])),
            "track": None if p.get("track") is None else round(float(p["track"])),
            "on_ground": bool(p.get("on_ground")), "military": bool(p.get("military")),
            "source": p.get("source") or ""}


def build_board(
    ap: Mapping[str, Any], positions: list[dict[str, Any]], routes: Mapping[str, Any],
    moves: list[dict[str, Any]], runways: list[dict[str, Any]], now: float,
) -> dict[str, Any]:
    """The board from data already in hand (pure: no clock, no network)."""
    icao = str(ap["icao"]).upper()
    lat, lon = float(ap["lat"]), float(ap["lon"])
    elev_m = (_num(ap.get("elevation_ft")) or 0.0) * M_PER_FT
    for p in positions:
        if "distance_km" not in p:
            p["distance_km"] = aviation.haversine_km(lat, lon, p["lat"], p["lon"])
    # Counted only where they would have been on the board: at the field, close in the
    # air, or in a landing or departure.
    withheld = {p["hex"] for p in positions if p.get("private") and (
        p["distance_km"] <= (GROUND_RADIUS_KM if p.get("on_ground") else TRACK_INFER_KM))}
    withheld |= {m["hex"] for m in moves if m.get("private")
                 and m["t"] >= now - MOVEMENT_WINDOW_S}
    public = [p for p in positions if not p.get("private")]

    inbound: list[dict[str, Any]] = []
    outbound: list[dict[str, Any]] = []
    arrived: list[dict[str, Any]] = []
    on_ground = 0
    for p in public:
        cs = aviation.airline_callsign(p.get("callsign"))
        route = routes.get(cs) if cs else None
        if p.get("on_ground"):
            if p["distance_km"] > GROUND_RADIUS_KM:
                continue
            on_ground += 1
            nxt = route_leg_from(route, icao)
            prev = route_ends_at(route, icao)
            gs = _num(p.get("gs_kt")) or 0.0
            if nxt is not None:
                outbound.append({**_ac(p), "destination": nxt, "estimate": True,
                                 "status": "taxiing" if gs >= 5 else "at the gate or holding"})
            elif prev is not None:
                arrived.append({**_ac(p), "origin": prev, "status": "on the ground"})
            continue
        origin = route_leg_to(route, p, icao)
        basis = "route"
        if origin is None:
            if route is not None or not track_inbound(p, lat, lon, elev_m):
                continue
            basis = "track"
        est = inbound_estimate(p, lat, lon, now)
        if est is None or est["eta_t"] < now - DUE_DROP_S:
            continue  # no estimate, or due long enough ago that it has most likely landed
        inbound.append({**_ac(p), **est, "origin": origin, "basis": basis})
    inbound.sort(key=lambda r: r["eta_t"])
    outbound.sort(key=lambda r: (r["callsign"] or r["hex"]))

    recent = [m for m in moves if m["t"] >= now - MOVEMENT_WINDOW_S and not m.get("private")]
    landings = [m for m in recent if m["kind"] == "landing"]
    departures = [m for m in recent if m["kind"] == "departure"]
    tracks = [m["track"] for m in landings if m["t"] >= now - RUNWAY_WINDOW_S
              and m.get("track") is not None]
    finals = [p for p in public if on_final(p, lat, lon, elev_m)]
    tracks += [p["track"] for p in finals]
    ends = runway_ends(runways)
    rwy = runway_in_use(tracks, ends)
    rwy["finals"] = len(finals)

    def move_row(m: Mapping[str, Any]) -> dict[str, Any]:
        return {"hex": m["hex"], "callsign": m.get("callsign") or "", "type": m.get("type") or "",
                "t": m["t"], "time": utc_iso(m["t"]), "track": m.get("track"),
                "source": m.get("source") or "", "estimate": True}

    hourly = movements_per_hour(recent, now)
    return {
        "airport": {k: ap.get(k) for k in ("icao", "iata", "name", "municipality", "country",
                                           "lat", "lon", "elevation_ft", "type", "liveatc",
                                           "links", "source")},
        "headline": HEADLINE,
        "estimate": True,
        "method": METHOD,
        "inbound": inbound[:MAX_ROWS],
        "inbound_total": len(inbound),
        "outbound": outbound[:MAX_ROWS],
        "outbound_total": len(outbound),
        "arrived_on_ground": arrived[:MAX_ROWS],
        "on_ground": on_ground,
        "last_24h": {
            "landings": [move_row(m) for m in reversed(landings)][:MAX_ROWS],
            "departures": [move_row(m) for m in reversed(departures)][:MAX_ROWS],
            "landing_count": len(landings),
            "departure_count": len(departures),
        },
        "runway_in_use": rwy,
        "runways": [{"runway": f"{r.get('le')}/{r.get('he')}", "length_ft": r.get("length_ft"),
                     "line": r.get("line"), "rows": r.get("rows")} for r in runways],
        "runway_ends": ends,
        "movements_per_hour": hourly,
        "movements_24h": len(recent),
        "withheld": len(withheld),
        "withheld_note": f"{len(withheld)} {WITHHELD_NOTE}" if withheld else "",
        "generated_at": utc_iso(now),
    }


async def board(code: str, now: float | None = None) -> dict[str, Any] | None:
    """The full board for one airport, or None when the code names no known airport."""
    icao = normalize_code(code)
    if icao is None:
        return None
    ap = await find_airport(icao)
    if ap is None:
        return None
    now = time.time() if now is None else now
    icao = str(ap["icao"]).upper()
    lat, lon = float(ap["lat"]), float(ap["lon"])
    w = watch_for(icao, now)
    positions, pos_meta = await live_positions(icao, lat, lon, now, w)
    observe(w, [p for p in positions if p["distance_km"] <= ARCHIVE_BOX_KM], lat, lon, now)
    arch = await asyncio.to_thread(archive_rows, lat, lon, now - MOVEMENT_WINDOW_S, now)
    arch_moves = detect_movements(arch, lat, lon)
    moves = dedupe_movements([*arch_moves, *w.moves])
    routes, waiting = await routes_for(route_candidates(positions, lat, lon))
    runways, rwy_error = airport_runways(ap)
    out = build_board(ap, positions, routes, moves, runways, now)
    out["weather"] = await weather(ap)
    out["positions"] = pos_meta
    out["routes"] = {"looked_up": len(routes), "waiting": waiting, "source": ROUTE_CREDIT,
                     "note": (f"Routes for {waiting} more callsign(s) load on the next "
                              "refresh." if waiting else "")}
    out["watched_since"] = utc_iso(w.since)
    out["coverage"] = (
        ("Landings and departures from the track archive and " if arch else
         "Landings and departures seen ") +
        f"while this board was open (since {utc_iso(w.since)}). Hours before that are "
        "empty, not quiet.")
    if rwy_error:
        out["runway_note"] = rwy_error
    credits = [AIRPORT_CREDIT if ap.get("source") == AIRPORT_CREDIT else str(ap.get("source")),
               RUNWAY_CREDIT, ROUTE_CREDIT, *pos_meta["sources"],
               out["weather"]["attribution"]]
    if arch:
        credits.append(POSITION_CREDITS["archive"])
    out["sources"] = list(dict.fromkeys(c for c in credits if c))
    return out


def status() -> dict[str, Any]:
    return {"watched": sorted(_WATCHES), "archive": str(archive_path() or "")}
