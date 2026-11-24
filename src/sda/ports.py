"""Seaports for the ship card: destination matching, inferred port calls, and a
port board (in port now, arrived and departed in 24 h, expected).

Ports come from the NGA World Port Index (Pub 150, public domain) already held
in the infrastructure catalog that ``python -m sda.infra import --only port``
builds (``sda.infra.step_ports`` tries the NGA CSV, then its ArcGIS copy). The
index gives a position, a harbour size and a UN/LOCODE per port, not an
outline, so a port's area here is a circle round that position sized by the
harbour: ``PORT_RADIUS_KM``.

Port calls are inferred from positions, never reported: an arrival is a vessel
under 0.5 kn inside a port area for 20 minutes or more, and every call says
"inferred from positions". Nothing here touches the network.
"""

from __future__ import annotations

import json
import math
import re
import sqlite3
import threading
from collections.abc import Iterable
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from sda import vesselinfo

ARRIVAL_SOG_KN = 0.5
ARRIVAL_MIN_S = 20 * 60.0
SLOW_GAP_S = 3600.0
CALLS_MAX = 10
EXPECTED_MAX = 50
ESTIMATES_MAX = 25
BOARD_WINDOW_S = 24 * 3600.0
LIVE_S = 1800.0
CALL_LABEL = "inferred from positions"
PORT_RADIUS_KM = {"large": 10.0, "medium": 6.0, "small": 4.0, "very-small": 2.5}
DEFAULT_RADIUS_KM = 3.0
CALL_RULE = ("Port calls are inferred from positions: under 0.5 kn inside a port area for "
             "20 minutes or more. A port area is a circle round the World Port Index "
             "position: 10 km for a large harbour, 6 km medium, 4 km small, 2.5 km very small.")
NO_CATALOG = ("No port catalog on this server. Run: python -m sda.infra import --only port "
              "(NGA World Port Index, public domain).")
SOURCE = "NGA World Port Index (Pub 150), public domain"
_SIZE_RANK = {"large": 4, "medium": 3, "small": 2, "very-small": 1}
_NOT_A_PLACE = {"FOR", "ORDERS", "ORDER", "TBA", "TBN", "NONE", "SEA", "AT", "PORT",
                "FISHING", "GROUNDS", "ANCHORAGE", "ANCH", "OPL", "ROADS", "NA", "UNKNOWN"}


# Common destinations the World Port Index files under another code or name.
LOCODE_ALIASES = {"SGSIN": "SGKEP", "CNSHA": "CNSGH", "SINGAPORE": "SGKEP"}


def name_variants(port: Port) -> set[str]:
    """Normalized names a crew might type: the main name, each alternate, the
    part before ' - ' ('Keppel - (East Singapore)' gives 'KEPPEL')."""
    raw = [port.name, *re.split(r"[;,]", port.alt_name)]
    out = set()
    for r in raw:
        out.add(norm_name(r))
        out.add(norm_name(r.split(" - ")[0]))
    out.discard("")
    return out


def norm_name(text: str) -> str:
    """Upper-case letters and digits separated by single spaces."""
    return " ".join(re.findall(r"[A-Z0-9]+", text.upper()))


@dataclass(frozen=True)
class Port:
    id: str
    name: str
    lat: float
    lon: float
    locode: str = ""
    country: str = ""
    size: str = ""
    alt_name: str = ""

    @property
    def radius_km(self) -> float:
        return PORT_RADIUS_KM.get(self.size, DEFAULT_RADIUS_KM)

    def contains(self, lat: float, lon: float) -> bool:
        return distance_km(self.lat, self.lon, lat, lon) <= self.radius_km

    def polygon(self, sides: int = 24) -> list[list[float]]:
        """The port area as a closed (lon, lat) ring, for drawing."""
        ring = []
        for i in range(sides + 1):
            brg = math.radians(360.0 * i / sides)
            d = self.radius_km / 6371.0
            la1, lo1 = math.radians(self.lat), math.radians(self.lon)
            la2 = math.asin(math.sin(la1) * math.cos(d)
                            + math.cos(la1) * math.sin(d) * math.cos(brg))
            lo2 = lo1 + math.atan2(math.sin(brg) * math.sin(d) * math.cos(la1),
                                   math.cos(d) - math.sin(la1) * math.sin(la2))
            ring.append([round((math.degrees(lo2) + 540.0) % 360.0 - 180.0, 5),
                         round(math.degrees(la2), 5)])
        return ring

    def as_dict(self) -> dict[str, Any]:
        return {"id": self.id, "name": self.name, "locode": self.locode,
                "country": self.country, "lat": round(self.lat, 5), "lon": round(self.lon, 5),
                "size": self.size, "radius_km": self.radius_km}


def distance_km(lat1: float, lon1: float, lat2: float, lon2: float) -> float:
    p1, p2 = math.radians(lat1), math.radians(lat2)
    dp, dl = p2 - p1, math.radians(lon2 - lon1)
    a = math.sin(dp / 2) ** 2 + math.cos(p1) * math.cos(p2) * math.sin(dl / 2) ** 2
    return 2 * 6371.0 * math.asin(min(1.0, math.sqrt(a)))


class PortIndex:
    """Ports in memory with lookups by id, UN/LOCODE and name, and a 1-degree grid."""

    def __init__(self, ports: Iterable[Port], available: bool = True, origin: str = "") -> None:
        self.ports = list(ports)
        self.available = available
        self.origin = origin
        self.by_id = {p.id: p for p in self.ports}
        self.by_locode: dict[str, Port] = {}
        self.by_name: dict[str, list[Port]] = {}
        self._grid: dict[tuple[int, int], list[Port]] = {}
        ranked = sorted(self.ports, key=lambda p: -_SIZE_RANK.get(p.size, 0))
        for p in ranked:
            if p.locode and p.locode not in self.by_locode:
                self.by_locode[p.locode] = p
            for n in name_variants(p):
                self.by_name.setdefault(n, []).append(p)
            self._grid.setdefault((math.floor(p.lat), math.floor(p.lon)), []).append(p)

    def get(self, ident: str) -> Port | None:
        """A port by catalog id, UN/LOCODE or name."""
        text = ident.strip()
        if not text:
            return None
        if text in self.by_id:
            return self.by_id[text]
        compact = re.sub(r"[^A-Z0-9]", "", text.upper())
        if len(compact) == 5 and compact in self.by_locode:
            return self.by_locode[compact]
        if text.isdigit() and f"port-{text}" in self.by_id:
            return self.by_id[f"port-{text}"]
        hits = self.by_name.get(norm_name(text))
        return hits[0] if hits else None

    def containing(self, lat: float, lon: float) -> Port | None:
        """The nearest port whose area holds the point, or None."""
        best: tuple[float, Port] | None = None
        cy, cx = math.floor(lat), math.floor(lon)
        for dy in (-1, 0, 1):
            for dx in (-1, 0, 1):
                x = (cx + dx + 180) % 360 - 180
                for p in self._grid.get((cy + dy, x), ()):
                    d = distance_km(p.lat, p.lon, lat, lon)
                    if d <= p.radius_km and (best is None or d < best[0]):
                        best = (d, p)
        return best[1] if best else None

    def resolve(self, destination: str) -> Port | None:
        """The port a free-text AIS destination names, or None."""
        for cand in locode_candidates(destination):
            cand = LOCODE_ALIASES.get(cand, cand)
            if cand in self.by_locode:
                return self.by_locode[cand]
        alias = LOCODE_ALIASES.get(norm_name(_destination_part(destination)))
        if alias in self.by_locode:
            return self.by_locode[alias]
        tokens = _place_tokens(destination)
        for size in range(len(tokens), 0, -1):
            for i in range(len(tokens) - size + 1):
                part = tokens[i:i + size]
                if all(t in _NOT_A_PLACE for t in part):
                    continue
                hits = self.by_name.get(" ".join(part))
                if hits:
                    return hits[0]
        return None


def _destination_part(text: str) -> str:
    """'NLRTM>DEHAM' style routes give the leg after the last '>'."""
    return text.upper().rsplit(">", 1)[-1]


def locode_candidates(destination: str) -> list[str]:
    """Five-character UN/LOCODE readings of a destination: 'NLRTM', 'NL RTM', 'NL-RTM'."""
    tokens = re.findall(r"[A-Z0-9]+", _destination_part(destination))
    out = [t for t in tokens if len(t) == 5 and t[:2].isalpha()]
    for a, b in zip(tokens, tokens[1:], strict=False):
        if len(a) == 2 and a.isalpha() and len(b) == 3:
            out.append(a + b)
    return out


def _place_tokens(destination: str) -> list[str]:
    return re.findall(r"[A-Z0-9]+", _destination_part(destination))


def destination_matches(destination: str, port: Port) -> bool:
    """True when the destination text names this port by UN/LOCODE or by name."""
    if not destination.strip():
        return False
    cands = locode_candidates(destination)
    cands += [LOCODE_ALIASES.get(c, c) for c in cands]
    cands.append(LOCODE_ALIASES.get(norm_name(_destination_part(destination)), ""))
    if port.locode and port.locode in cands:
        return True
    words = " " + " ".join(_place_tokens(destination)) + " "
    for n in name_variants(port):
        if len(n) >= 3 and f" {n} " in words and not set(n.split()) <= _NOT_A_PLACE:
            return True
    return False


# ---------------------------------------------------------------------------
# Loading from the infrastructure catalog
# ---------------------------------------------------------------------------

_INDEX: dict[str, Any] = {"index": None, "key": None, "pinned": False}
_INDEX_LOCK = threading.Lock()


def _read_catalog(path: Path) -> list[Port]:
    uri = path.resolve().as_uri() + "?mode=ro"
    conn = sqlite3.connect(uri, uri=True)
    try:
        rows = conn.execute(
            "SELECT uid, name, lat, lon, country, sub, extra FROM items WHERE kind = 'port'"
        ).fetchall()
    finally:
        conn.close()
    out = []
    for uid, name, lat, lon, country, sub, extra in rows:
        try:
            fields = json.loads(extra) if extra else {}
        except ValueError:
            fields = {}
        out.append(Port(id=str(uid), name=str(name), lat=float(lat), lon=float(lon),
                        locode=str(fields.get("un_locode") or "").upper(),
                        country=str(country or ""), size=str(sub or ""),
                        alt_name=str(fields.get("alternate_name") or "")))
    return out


def get_index() -> PortIndex:
    """The process-wide index from the infra catalog; empty with a hint when absent."""
    from sda import infra

    path = infra.db_path()
    try:
        key: tuple[str, float] | None = (str(path), path.stat().st_mtime)
    except OSError:
        key = None
    with _INDEX_LOCK:
        cached = _INDEX.get("index")
        if isinstance(cached, PortIndex) and _INDEX.get("pinned"):
            return cached
        if isinstance(cached, PortIndex) and _INDEX.get("key") == key and key is not None:
            return cached
        if key is None:
            index = PortIndex([], available=False)
        else:
            try:
                index = PortIndex(_read_catalog(path), origin=str(path))
            except sqlite3.Error:
                index = PortIndex([], available=False)
            if not index.ports:
                index.available = False
        _INDEX["index"], _INDEX["key"] = index, key
        return index


def set_index(index: PortIndex | None) -> None:
    """Pin an index (tests) or go back to the catalog (None)."""
    with _INDEX_LOCK:
        _INDEX["index"] = index
        _INDEX["key"] = None
        _INDEX["pinned"] = index is not None


# ---------------------------------------------------------------------------
# Port calls, expected arrivals, the board
# ---------------------------------------------------------------------------


def calls_from_points(points: Iterable[dict[str, Any]], idx: PortIndex) -> list[dict[str, Any]]:
    """Port calls in a position sequence, oldest first.

    A visit is a run of points inside one port area. It becomes a call once the
    vessel has stayed under 0.5 kn for 20 minutes or more inside it; the arrival
    is the start of that slow spell and the departure is the first position
    seen outside afterwards (None while it is still there). A gap of more than
    an hour between reports restarts the slow spell.
    """
    calls: list[dict[str, Any]] = []
    cur: dict[str, Any] | None = None
    prev_t: float | None = None
    for p in sorted(points, key=lambda r: r["t"]):
        t = float(p["t"])
        port = idx.containing(float(p["lat"]), float(p["lon"]))
        if cur is not None and (port is None or port.id != cur["port"].id):
            if cur["arrived"] is not None:
                calls.append(_call(cur["port"], cur["arrived"], t))
            cur = None
        if port is not None:
            if cur is None:
                cur = {"port": port, "slow_from": None, "arrived": None}
            sog = p.get("sog_kn")
            slow = sog is not None and float(sog) < ARRIVAL_SOG_KN
            if prev_t is not None and t - prev_t > SLOW_GAP_S:
                cur["slow_from"] = None
            if slow:
                if cur["slow_from"] is None:
                    cur["slow_from"] = t
                if cur["arrived"] is None and t - cur["slow_from"] >= ARRIVAL_MIN_S:
                    cur["arrived"] = cur["slow_from"]
            else:
                cur["slow_from"] = None
        prev_t = t
    if cur is not None and cur["arrived"] is not None:
        calls.append(_call(cur["port"], cur["arrived"], None))
    return calls


def _call(port: Port, arrived: float, departed: float | None) -> dict[str, Any]:
    return {"port": port.name, "port_id": port.id, "locode": port.locode,
            "lat": round(port.lat, 5), "lon": round(port.lon, 5),
            "arrived": vesselinfo.iso(arrived), "departed": vesselinfo.iso(departed),
            "arrived_t": arrived, "departed_t": departed,
            "inferred": True, "label": CALL_LABEL}


def port_calls(mmsi: object, start: float, end: float,
               idx: PortIndex | None = None) -> list[dict[str, Any]]:
    """The last CALLS_MAX port calls in [start, end], newest first, each inferred."""
    idx = idx or get_index()
    points, _src = vesselinfo.positions(mmsi, start, end)
    calls = calls_from_points(points, idx)
    calls = [c for c in calls if c["arrived_t"] <= end
             and (c["departed_t"] is None or c["departed_t"] >= start)]
    calls.reverse()
    return calls[:CALLS_MAX]


def eta_for(mmsi: str, rec: dict[str, Any], port: Port, now: float,
            router: vesselinfo.Router | None = None) -> dict[str, Any]:
    """The ETA block for one vessel bound for *port*."""
    pos = vesselinfo.latest(mmsi)
    if pos is None:
        out: dict[str, Any] = {"eta_estimate": None, "estimate": True, "route": [],
               "sentence": vesselinfo.ESTIMATE_SENTENCE,
               "reason": "No position received for this vessel yet."}
    else:
        pts, _src = vesselinfo.positions(mmsi, now - vesselinfo.MEAN_SPEED_WINDOW_S, now)
        out = vesselinfo.eta_estimate(pos["lat"], pos["lon"], port.lat, port.lon,
                                      vesselinfo.mean_speed(pts, now), now, router=router)
    out["eta_reported"] = rec.get("eta_reported")
    out["port"] = port.as_dict()
    return out


def expected(port_id: str, now: float | None = None, idx: PortIndex | None = None,
             router: vesselinfo.Router | None = None) -> list[dict[str, Any]]:
    """Vessels whose current (not stale) destination names the port."""
    idx = idx or get_index()
    port = idx.get(port_id)
    if port is None:
        return []
    now = vesselinfo.utc_now() if now is None else now
    out: list[dict[str, Any]] = []
    for rec in vesselinfo.all_static():
        dest = str(rec.get("destination") or "")
        vt = rec.get("voyage_time")
        if not dest or vesselinfo.is_stale(vt, now) or not destination_matches(dest, port):
            continue
        out.append({"mmsi": rec["mmsi"], "name": rec.get("name") or "",
                    "type_name": rec.get("type_name") or "", "destination": dest,
                    "eta_reported": rec.get("eta_reported"), "eta_estimate": None,
                    "estimate_reason": None})
        if len(out) >= EXPECTED_MAX:
            break
    for row in out[:ESTIMATES_MAX]:
        rec = vesselinfo.particulars(row["mmsi"]) or {}
        eta = eta_for(row["mmsi"], rec, port, now, router=router)
        row["eta_estimate"] = eta.get("eta_estimate")
        row["estimate_reason"] = eta.get("reason")
        if port.contains(*_latlon(vesselinfo.latest(row["mmsi"]))):
            row["estimate_reason"] = "Already inside the port area."
            row["eta_estimate"] = None
    out.sort(key=lambda r: r["eta_estimate"] or r["eta_reported"] or "9999")
    return out


def _latlon(pos: dict[str, Any] | None) -> tuple[float, float]:
    if not pos:
        return (999.0, 999.0)
    return (float(pos["lat"]), float(pos["lon"]))


def board(port_id: str, now: float | None = None, idx: PortIndex | None = None,
          router: vesselinfo.Router | None = None) -> dict[str, Any] | None:
    """In port now, arrived and departed in the last 24 h, and expected; None if unknown."""
    idx = idx or get_index()
    port = idx.get(port_id)
    if port is None:
        return None
    now = vesselinfo.utc_now() if now is None else now
    names = {r["mmsi"]: r for r in vesselinfo.all_static()}

    def label(mmsi: str) -> dict[str, Any]:
        rec = names.get(mmsi) or {}
        return {"mmsi": mmsi, "name": rec.get("name") or "",
                "type_name": rec.get("type_name") or ""}

    in_port = []
    for mmsi, pos in vesselinfo.latest_all().items():
        if now - pos["t"] <= LIVE_S and port.contains(pos["lat"], pos["lon"]):
            in_port.append({**label(mmsi), "sog_kn": pos["sog_kn"],
                            "last_report": vesselinfo.iso(pos["t"])})
    arrived, departed = [], []
    start = now - BOARD_WINDOW_S
    for mmsi in vesselinfo.tracked_mmsis():
        pts, _src = vesselinfo.positions(mmsi, start - vesselinfo.HISTORY_S, now)
        if not any(port.contains(p["lat"], p["lon"]) for p in pts):
            continue
        for c in calls_from_points(pts, idx):
            # A call at a harbour inside this port's area (Schiedam inside Rotterdam)
            # counts for this board too, named by where it was.
            if c["port_id"] != port.id and not port.contains(c["lat"], c["lon"]):
                continue
            row = {**label(mmsi), "arrived": c["arrived"], "departed": c["departed"],
                   "at": c["port"], "inferred": True, "label": CALL_LABEL}
            if c["arrived_t"] >= start:
                arrived.append(row)
            if c["departed_t"] is not None and c["departed_t"] >= start:
                departed.append(row)
    arrived.sort(key=lambda r: r["arrived"] or "", reverse=True)
    departed.sort(key=lambda r: r["departed"] or "", reverse=True)
    in_port.sort(key=lambda r: r["name"] or r["mmsi"])
    return {
        "port": {**port.as_dict(), "polygon": port.polygon()},
        "in_port": in_port, "arrived_24h": arrived, "departed_24h": departed,
        "expected": expected(port.id, now=now, idx=idx, router=router),
        "rule": CALL_RULE,
        "note": ("Arrivals and departures are inferred from positions received while this "
                 "server held the AIS stream; expected vessels are those whose crew-entered "
                 "destination names this port."),
        "source": SOURCE,
    }
