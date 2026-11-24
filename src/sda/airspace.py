"""Airspace for the globe: FIR outlines, runways, navaids and US class airspace.

What it holds and where it comes from:

* FIR and ARTCC outlines: the VATSpy data project (``Boundaries.geojson`` and the
  ``[FIRs]`` names in ``VATSpy.dat``, CC BY-SA 4.0). These are the boundaries
  VATSIM's controllers draw, kept close to the real ones but not an official
  source, and every card says so. ``fir_of_point`` answers "which FIR is this
  point in" for the aircraft card.
* Runways and navaids: OurAirports ``runways.csv`` and ``navaids.csv`` (public
  domain), in SQLite with an R*Tree so a view's runways come back in
  milliseconds.
* US class B, C, D and E surface airspace: the FAA's ``Class_Airspace`` layer
  on ArcGIS Online (public domain), queried live for the view (at most six
  degrees across), simplified to about 300 m, cached a day per tile, and asked
  through ``hostthrottle``.

``python -m sda.airspace import`` downloads the first two into
``SDA_AIRSPACE_DIR`` (default ``%LOCALAPPDATA%/sda/airspace``, else
``~/.cache/sda/airspace``), never into the repository. ``status`` reports what
the store holds. Coordinates are geodetic degrees, heights feet.
"""

from __future__ import annotations

import argparse
import csv
import io
import json
import math
import os
import sqlite3
import sys
import threading
import time
import urllib.request
from collections import OrderedDict
from collections.abc import Awaitable, Callable, Iterable, Iterator, Mapping
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

import httpx

from sda import hostthrottle

AIRSPACE_DIR_ENV = "SDA_AIRSPACE_DIR"
DB_NAME = "airspace.sqlite"
FIRS_NAME = "firs.geojson"
USER_AGENT = "vantage/0.2 (worldview airspace)"

VATSPY_RELEASE = "v2611.2"
VATSPY_BASE = ("https://github.com/vatsimnetwork/vatspy-data-project/releases/download/"
               + VATSPY_RELEASE)
BOUNDARIES_URL = f"{VATSPY_BASE}/Boundaries.geojson"
VATSPY_DAT_URL = f"{VATSPY_BASE}/VATSpy.dat"
OURAIRPORTS_BASE = "https://davidmegginson.github.io/ourairports-data"
RUNWAYS_URL = f"{OURAIRPORTS_BASE}/runways.csv"
NAVAIDS_URL = f"{OURAIRPORTS_BASE}/navaids.csv"
CLASS_AIRSPACE_URL = ("https://services6.arcgis.com/ssFJjBXIUyZDrSYZ/arcgis/rest/services/"
                      "Class_Airspace/FeatureServer/0/query")
CLASS_AIRSPACE_HOST = "services6.arcgis.com"

FIR_CREDIT = f"FIR boundaries: VATSpy data project {VATSPY_RELEASE} (VATSIM, CC BY-SA 4.0)"
FIR_CAVEAT = ("Drawn by VATSIM's volunteers for their network; close to the published "
              "boundaries but not an official source.")
OURAIRPORTS_CREDIT = "Runways and navaids: OurAirports (public domain)"
CLASS_CREDIT = "Class airspace: FAA Aeronautical Information Services (public domain)"
IMPORT_HINT = "Run `python -m sda.airspace import` to build it."

MAX_CLASS_SPAN_DEG = 6.0
CLASS_TILE_DEG = 2.0
CLASS_CACHE_S = 24 * 3600.0
CLASS_CACHE_TILES = 200
CLASS_SIMPLIFY_DEG = 0.003
MAX_RUNWAYS = 3000
MAX_NAVAIDS = 2000

Fetch = Callable[[str], Awaitable[bytes]]


# ---------------------------------------------------------------------------
# Paths
# ---------------------------------------------------------------------------


def airspace_dir() -> Path:
    """SDA_AIRSPACE_DIR, else the user cache dir; never the repository."""
    configured = os.environ.get(AIRSPACE_DIR_ENV, "").strip()
    if configured:
        return Path(configured)
    local = os.environ.get("LOCALAPPDATA", "").strip()
    if local:
        return Path(local) / "sda" / "airspace"
    xdg = os.environ.get("XDG_CACHE_HOME", "").strip()
    base = Path(xdg) if xdg else Path.home() / ".cache"
    return base / "sda" / "airspace"


def db_path() -> Path:
    return airspace_dir() / DB_NAME


def firs_path() -> Path:
    return airspace_dir() / FIRS_NAME


def _num(value: object) -> float | None:
    if value is None or isinstance(value, bool):
        return None
    try:
        out = float(str(value).strip())
    except ValueError:
        return None
    return out if math.isfinite(out) else None


# ---------------------------------------------------------------------------
# FIRs
# ---------------------------------------------------------------------------


def parse_vatspy_firs(text: str) -> dict[str, str]:
    """Boundary id -> FIR name from the ``[FIRs]`` section of VATSpy.dat.

    Lines are ``ICAO|NAME|CALLSIGN PREFIX|FIR BOUNDARY``; the boundary column
    names the polygon (empty means the ICAO code). The first name seen wins, so
    "Kansas City" rather than a callsign variant.
    """
    names: dict[str, str] = {}
    section = ""
    for raw in text.splitlines():
        line = raw.strip()
        if not line or line.startswith(";"):
            continue
        if line.startswith("[") and line.endswith("]"):
            section = line[1:-1]
            continue
        if section != "FIRs":
            continue
        parts = line.split("|")
        if len(parts) < 2:
            continue
        icao, name = parts[0].strip(), parts[1].strip()
        boundary = parts[3].strip() if len(parts) > 3 and parts[3].strip() else icao
        if boundary and name and boundary not in names:
            names[boundary] = name
    return names


def _round_coords(coords: Any) -> Any:
    if isinstance(coords, list) and coords and isinstance(coords[0], (int, float)):
        return [round(float(coords[0]), 3), round(float(coords[1]), 3)]
    return [_round_coords(c) for c in coords] if isinstance(coords, list) else coords


def build_firs(boundaries: Mapping[str, Any], names: Mapping[str, str]) -> dict[str, Any]:
    """VATSpy boundaries with names, label points and bounding boxes."""
    feats = []
    for f in boundaries.get("features") or []:
        props = f.get("properties") or {}
        fid = str(props.get("id") or "").strip()
        geom = f.get("geometry") or {}
        if not fid or geom.get("type") not in ("Polygon", "MultiPolygon"):
            continue
        polys = [geom["coordinates"]] if geom["type"] == "Polygon" else geom["coordinates"]
        polys = _round_coords(polys)
        lons = [p[0] for poly in polys for ring in poly[:1] for p in ring]
        lats = [p[1] for poly in polys for ring in poly[:1] for p in ring]
        if not lons:
            continue
        parent = fid.split("-", 1)[0]
        name = names.get(fid) or names.get(parent) or fid
        feats.append({
            "type": "Feature",
            "properties": {
                "id": fid, "parent": parent, "name": name,
                "sector": fid != parent,
                "oceanic": str(props.get("oceanic") or "0") == "1",
                "label_lat": _num(props.get("label_lat")),
                "label_lon": _num(props.get("label_lon")),
                "region": props.get("region") or "",
                "bbox": [min(lons), min(lats), max(lons), max(lats)],
            },
            "geometry": {"type": "MultiPolygon", "coordinates": polys},
        })
    return {"type": "FeatureCollection", "features": feats,
            "attribution": FIR_CREDIT, "caveat": FIR_CAVEAT}


def _point_in_ring(lon: float, lat: float, ring: list[list[float]]) -> bool:
    inside = False
    n = len(ring)
    j = n - 1
    for i in range(n):
        xi, yi = ring[i][0], ring[i][1]
        xj, yj = ring[j][0], ring[j][1]
        if (yi > lat) != (yj > lat):
            x = (xj - xi) * (lat - yi) / (yj - yi) + xi
            if lon < x:
                inside = not inside
        j = i
    return inside


class FirIndex:
    """Point-in-polygon over the FIR outlines, bounding boxes first."""

    def __init__(self, doc: Mapping[str, Any]) -> None:
        self.entries: list[tuple[dict[str, Any], list[list[list[list[float]]]], bool]] = []
        for f in doc.get("features") or []:
            props = dict(f.get("properties") or {})
            polys = (f.get("geometry") or {}).get("coordinates") or []
            lons = [p[0] for poly in polys for ring in poly[:1] for p in ring]
            wrap = bool(lons) and max(lons) - min(lons) > 180.0
            if wrap:
                polys = [[[[p[0] % 360.0, p[1]] for p in ring] for ring in poly]
                         for poly in polys]
                lons = [p[0] for poly in polys for ring in poly[:1] for p in ring]
            lats = [p[1] for poly in polys for ring in poly[:1] for p in ring]
            if not lons:
                continue
            props["_box"] = (min(lons), min(lats), max(lons), max(lats))
            self.entries.append((props, polys, wrap))

    def containing(self, lat: float, lon: float) -> list[dict[str, Any]]:
        hits = []
        for props, polys, wrap in self.entries:
            x = lon % 360.0 if wrap else lon
            w, s, e, n = props["_box"]
            if not (s <= lat <= n and w <= x <= e):
                continue
            for poly in polys:
                if poly and _point_in_ring(x, lat, poly[0]) and not any(
                        _point_in_ring(x, lat, hole) for hole in poly[1:]):
                    hits.append({k: v for k, v in props.items() if not k.startswith("_")})
                    break
        return hits

    def fir_of_point(self, lat: float, lon: float) -> dict[str, Any] | None:
        """The FIR at a point: a whole FIR before one of its sectors."""
        hits = self.containing(lat, lon)
        if not hits:
            return None
        hits.sort(key=lambda h: (bool(h.get("sector")), bool(h.get("oceanic"))))
        best = hits[0]
        sectors = [h["id"] for h in hits if h.get("sector") and h["parent"] == best["parent"]]
        return {"id": best["id"], "name": best["name"], "oceanic": best.get("oceanic", False),
                "sectors": sectors, "attribution": FIR_CREDIT, "caveat": FIR_CAVEAT}


# ---------------------------------------------------------------------------
# Runways and navaids
# ---------------------------------------------------------------------------

_SURFACES = {
    "ASP": "asphalt", "ASPH": "asphalt", "CON": "concrete", "CONC": "concrete",
    "GRS": "grass", "GRASS": "grass", "TURF": "turf", "GRVL": "gravel", "GRV": "gravel",
    "DIRT": "dirt", "WATER": "water", "SAND": "sand", "SNOW": "snow", "ICE": "ice",
}


def surface_name(code: str) -> str:
    c = (code or "").strip().upper()
    for key in (c, c.split("-")[0], c.split()[0] if c else ""):
        if key in _SURFACES:
            return _SURFACES[key]
    return c.lower() or "unknown"


def parse_runways(rows: Iterable[Mapping[str, str]]) -> Iterator[tuple[Any, ...]]:
    """OurAirports runway rows with both ends located, as table tuples."""
    for r in rows:
        le_lat, le_lon = _num(r.get("le_latitude_deg")), _num(r.get("le_longitude_deg"))
        he_lat, he_lon = _num(r.get("he_latitude_deg")), _num(r.get("he_longitude_deg"))
        if None in (le_lat, le_lon, he_lat, he_lon):
            continue
        yield (
            (r.get("airport_ident") or "").strip()[:12],
            (r.get("le_ident") or "").strip()[:8], (r.get("he_ident") or "").strip()[:8],
            _num(r.get("length_ft")), _num(r.get("width_ft")),
            (r.get("surface") or "").strip()[:40],
            1 if (r.get("lighted") or "").strip() == "1" else 0,
            1 if (r.get("closed") or "").strip() == "1" else 0,
            le_lat, le_lon, he_lat, he_lon, _num(r.get("le_heading_degT")),
        )


def parse_navaids(rows: Iterable[Mapping[str, str]]) -> Iterator[tuple[Any, ...]]:
    for r in rows:
        lat, lon = _num(r.get("latitude_deg")), _num(r.get("longitude_deg"))
        ident = (r.get("ident") or "").strip()
        if lat is None or lon is None or not ident:
            continue
        yield (
            ident[:8], (r.get("name") or "").strip()[:80], (r.get("type") or "").strip()[:12],
            _num(r.get("frequency_khz")), (r.get("dme_channel") or "").strip()[:8],
            lat, lon, _num(r.get("elevation_ft")), (r.get("iso_country") or "").strip()[:2],
            _num(r.get("magnetic_variation_deg")), (r.get("usageType") or "").strip()[:8],
            (r.get("power") or "").strip()[:12], (r.get("associated_airport") or "").strip()[:12],
        )


def frequency_text(kind: str, khz: float | None) -> str:
    """NDBs in kHz, everything else (VOR, VORTAC, DME, TACAN, ILS) in MHz."""
    if khz is None:
        return "not listed"
    if kind.upper().startswith("NDB"):
        return f"{khz:g} kHz"
    return f"{khz / 1000.0:.2f} MHz"


_SCHEMA = """
CREATE TABLE meta (key TEXT PRIMARY KEY, value TEXT NOT NULL);
CREATE TABLE runways (
    id INTEGER PRIMARY KEY, airport TEXT, le TEXT, he TEXT, length_ft REAL, width_ft REAL,
    surface TEXT, lighted INTEGER, closed INTEGER, le_lat REAL, le_lon REAL, he_lat REAL,
    he_lon REAL, le_heading REAL
);
CREATE VIRTUAL TABLE runway_index USING rtree(id, min_lon, max_lon, min_lat, max_lat);
CREATE TABLE navaids (
    id INTEGER PRIMARY KEY, ident TEXT, name TEXT, type TEXT, freq_khz REAL, dme_channel TEXT,
    lat REAL, lon REAL, elevation_ft REAL, country TEXT, magvar REAL, usage TEXT, power TEXT,
    airport TEXT
);
CREATE VIRTUAL TABLE navaid_index USING rtree(id, min_lon, max_lon, min_lat, max_lat);
"""


def build_store(runways: Iterable[tuple[Any, ...]], navaids: Iterable[tuple[Any, ...]],
                dest: Path) -> dict[str, int]:
    """Write the SQLite store to a temporary file, then swap it in."""
    dest.parent.mkdir(parents=True, exist_ok=True)
    tmp = dest.with_suffix(".tmp")
    if tmp.exists():
        tmp.unlink()
    conn = sqlite3.connect(tmp)
    counts = {"runways": 0, "navaids": 0}
    try:
        conn.executescript(_SCHEMA)
        cur = conn.cursor()
        for r in runways:
            cur.execute("INSERT INTO runways(airport, le, he, length_ft, width_ft, surface,"
                        " lighted, closed, le_lat, le_lon, he_lat, he_lon, le_heading)"
                        " VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?)", r)
            rid = cur.lastrowid
            cur.execute("INSERT INTO runway_index VALUES (?,?,?,?,?)",
                        (rid, min(r[9], r[11]), max(r[9], r[11]), min(r[8], r[10]),
                         max(r[8], r[10])))
            counts["runways"] += 1
        for n in navaids:
            cur.execute("INSERT INTO navaids(ident, name, type, freq_khz, dme_channel, lat, lon,"
                        " elevation_ft, country, magvar, usage, power, airport)"
                        " VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?)", n)
            cur.execute("INSERT INTO navaid_index VALUES (?,?,?,?,?)",
                        (cur.lastrowid, n[6], n[6], n[5], n[5]))
            counts["navaids"] += 1
        stamp = datetime.now(UTC).strftime("%Y-%m-%dT%H:%M:%SZ")
        cur.executemany("INSERT INTO meta VALUES (?, ?)",
                        [("imported_at", stamp), ("runways", str(counts["runways"])),
                         ("navaids", str(counts["navaids"]))])
        conn.commit()
    finally:
        conn.close()
    reset()
    os.replace(tmp, dest)
    return counts


def _lon_spans(west: float, east: float) -> list[tuple[float, float]]:
    return [(west, east)] if west <= east else [(west, 180.0), (-180.0, east)]


def runway_record(row: tuple[Any, ...]) -> dict[str, Any]:
    (_id, airport, le, he, length, width, surface, lighted, closed, le_lat, le_lon, he_lat,
     he_lon, le_heading) = row
    name = f"{airport} runway {le}/{he}".strip("/ ")
    rows = [["Airport", airport], ["Runway", f"{le} / {he}"]]
    if length:
        rows.append(["Length", f"{length:,.0f} ft ({length * 0.3048:,.0f} m)"])
    if width:
        rows.append(["Width", f"{width:,.0f} ft ({width * 0.3048:,.0f} m)"])
    rows.append(["Surface", surface_name(surface)])
    rows.append(["Lighted", "yes" if lighted else "no"])
    if le_heading is not None:
        rows.append(["Heading", f"{le_heading:.0f} deg true from {le}"])
    if closed:
        rows.append(["Status", "closed"])
    rows.append(["Source", "OurAirports (public domain)"])
    return {"id": f"rwy-{_id}", "name": name, "airport": airport, "le": le, "he": he,
            "length_ft": length, "closed": bool(closed),
            "line": [[le_lon, le_lat], [he_lon, he_lat]], "rows": rows}


def navaid_record(row: tuple[Any, ...]) -> dict[str, Any]:
    (_id, ident, name, kind, freq, dme, lat, lon, elev, country, magvar, usage, power,
     airport) = row
    rows = [["Ident", ident], ["Type", kind], ["Frequency", frequency_text(kind, freq)]]
    if dme:
        rows.append(["DME channel", dme])
    if elev is not None:
        rows.append(["Elevation", f"{elev:,.0f} ft"])
    if magvar is not None:
        rows.append(["Magnetic variation", f"{abs(magvar):.1f} deg {'E' if magvar >= 0 else 'W'}"])
    if usage:
        rows.append(["Use", {"HI": "high altitude", "LO": "low altitude", "BOTH": "high and low",
                             "TERMINAL": "terminal", "RNAV": "RNAV"}.get(usage, usage)])
    if power:
        rows.append(["Power", power.lower()])
    if airport:
        rows.append(["Airport", airport])
    rows.append(["Country", country])
    rows.append(["Source", "OurAirports (public domain)"])
    return {"id": f"nav-{_id}", "ident": ident, "name": f"{ident} {name} {kind}".strip(),
            "type": kind, "frequency": frequency_text(kind, freq), "lat": lat, "lon": lon,
            "rows": rows}


class AirspaceStore:
    """Read side of the SQLite store; one connection, opened on first use."""

    def __init__(self, path: Path) -> None:
        self.path = path
        self._conn: sqlite3.Connection | None = None
        self._lock = threading.Lock()

    def _connection(self) -> sqlite3.Connection | None:
        if self._conn is None:
            if not self.path.exists():
                return None
            self._conn = sqlite3.connect(f"file:{self.path.as_posix()}?mode=ro", uri=True,
                                         check_same_thread=False)
        return self._conn

    def close(self) -> None:
        with self._lock:
            if self._conn is not None:
                self._conn.close()
                self._conn = None

    def summary(self) -> dict[str, Any]:
        with self._lock:
            conn = self._connection()
            if conn is None:
                return {"available": False, "path": str(self.path),
                        "error": f"No airspace store at {self.path}. {IMPORT_HINT}"}
            meta = dict(conn.execute("SELECT key, value FROM meta").fetchall())
        return {"available": True, "path": str(self.path), **meta}

    def _query(self, table: str, index: str, south: float, west: float, north: float,
               east: float, limit: int, order: str) -> list[tuple[Any, ...]]:
        out: list[tuple[Any, ...]] = []
        with self._lock:
            conn = self._connection()
            if conn is None:
                return out
            for w, e in _lon_spans(west, east):
                out += conn.execute(
                    f"SELECT t.* FROM {table} t JOIN {index} i ON i.id = t.id"  # noqa: S608
                    " WHERE i.max_lon >= ? AND i.min_lon <= ? AND i.max_lat >= ?"
                    f" AND i.min_lat <= ? ORDER BY {order} LIMIT ?",
                    (w, e, south, north, limit)).fetchall()
        return out[:limit]

    def runways(self, south: float, west: float, north: float, east: float,
                limit: int = MAX_RUNWAYS) -> list[dict[str, Any]]:
        rows = self._query("runways", "runway_index", south, west, north, east, limit,
                           "t.length_ft IS NULL, t.length_ft DESC")
        return [runway_record(r) for r in rows]

    def navaids(self, south: float, west: float, north: float, east: float,
                limit: int = MAX_NAVAIDS) -> list[dict[str, Any]]:
        rows = self._query("navaids", "navaid_index", south, west, north, east, limit,
                           "t.type")
        return [navaid_record(r) for r in rows]


_store: AirspaceStore | None = None
_firs: tuple[Path, float, dict[str, Any], FirIndex] | None = None


def get_store() -> AirspaceStore:
    global _store
    path = db_path()
    if _store is None or _store.path != path:
        if _store is not None:
            _store.close()
        _store = AirspaceStore(path)
    return _store


def load_firs() -> tuple[dict[str, Any], FirIndex] | None:
    """The FIR GeoJSON and its index, reloaded when the file changes."""
    global _firs
    path = firs_path()
    if not path.exists():
        return None
    mtime = path.stat().st_mtime
    if _firs is None or _firs[0] != path or _firs[1] != mtime:
        doc = json.loads(path.read_text(encoding="utf-8"))
        _firs = (path, mtime, doc, FirIndex(doc))
    return _firs[2], _firs[3]


def fir_of_point(lat: float, lon: float) -> dict[str, Any] | None:
    held = load_firs()
    return held[1].fir_of_point(lat, lon) if held else None


def reset() -> None:
    """Forget the open store and the loaded FIRs (tests change SDA_AIRSPACE_DIR)."""
    global _store, _firs
    if _store is not None:
        _store.close()
    _store = None
    _firs = None
    _CLASS_CACHE.clear()


# ---------------------------------------------------------------------------
# US class airspace (live, FAA ArcGIS)
# ---------------------------------------------------------------------------

_CLASS_CACHE: OrderedDict[tuple[int, int], tuple[float, list[dict[str, Any]]]] = OrderedDict()
CLASS_WHERE = "CLASS IN ('B','C','D') OR LOCAL_TYPE = 'CLASS_E2'"
CLASS_FIELDS = ("NAME,IDENT,ICAO_ID,CLASS,LOCAL_TYPE,SECTOR,UPPER_VAL,UPPER_UOM,UPPER_CODE,"
                "LOWER_VAL,LOWER_UOM,LOWER_CODE,WKHR_CODE,CITY,STATE")


async def _http_get(url: str) -> bytes:
    await hostthrottle.wait_turn(CLASS_AIRSPACE_HOST)
    async with httpx.AsyncClient(timeout=30.0, headers={"User-Agent": USER_AGENT}) as client:
        resp = await client.get(url)
    if resp.status_code >= 400:
        raise httpx.HTTPStatusError(f"{resp.status_code}", request=resp.request,
                                    response=resp)
    return resp.content


def class_query_url(west: float, south: float, east: float, north: float) -> str:
    params = {
        "where": CLASS_WHERE, "geometry": f"{west},{south},{east},{north}",
        "geometryType": "esriGeometryEnvelope", "inSR": "4326",
        "spatialRel": "esriSpatialRelIntersects", "outFields": CLASS_FIELDS, "outSR": "4326",
        "maxAllowableOffset": str(CLASS_SIMPLIFY_DEG), "geometryPrecision": "4",
        "f": "geojson",
    }
    return str(httpx.URL(CLASS_AIRSPACE_URL, params=params))


def _alt(val: Any, uom: Any, code: Any) -> tuple[float | None, str]:
    v = _num(val)
    c = str(code or "").upper()
    if c == "SFC":
        return 0.0, "surface"
    if v is None:
        return None, ""
    if str(uom or "").upper() == "FL":
        v *= 100.0
    return v, c or "MSL"


def parse_class_airspace(doc: Mapping[str, Any]) -> list[dict[str, Any]]:
    out: list[dict[str, Any]] = []
    for f in doc.get("features") or []:
        p = f.get("properties") or {}
        geom = f.get("geometry") or {}
        polys = []
        if geom.get("type") == "Polygon":
            polys = [geom.get("coordinates") or []]
        elif geom.get("type") == "MultiPolygon":
            polys = geom.get("coordinates") or []
        rings = [[[float(x[0]), float(x[1])] for x in poly[0]] for poly in polys
                 if poly and len(poly[0]) >= 3]
        if not rings:
            continue
        cls = str(p.get("CLASS") or "").upper()
        if not cls and str(p.get("LOCAL_TYPE") or "").upper().startswith("CLASS_E"):
            cls = "E"
        lo, lo_ref = _alt(p.get("LOWER_VAL"), p.get("LOWER_UOM"), p.get("LOWER_CODE"))
        hi, hi_ref = _alt(p.get("UPPER_VAL"), p.get("UPPER_UOM"), p.get("UPPER_CODE"))
        name = str(p.get("NAME") or "Airspace").title()
        sector = str(p.get("SECTOR") or "").strip()
        lo_text = "surface" if lo == 0 else (f"{lo:,.0f} ft {lo_ref}" if lo is not None
                                             else "not given")
        hi_text = f"{hi:,.0f} ft {hi_ref}" if hi is not None else "not given"
        rows = [["Class", cls or "unknown"], ["Airport", str(p.get("ICAO_ID") or p.get(
            "IDENT") or "")], ["Floor", lo_text], ["Ceiling", hi_text]]
        if sector:
            rows.append(["Sector", sector.title()])
        if p.get("WKHR_CODE"):
            rows.append(["Hours", "continuous" if p["WKHR_CODE"] == "H24" else
                         str(p["WKHR_CODE"])])
        rows.append(["Source", "FAA Class_Airspace (public domain)"])
        out.append({
            "id": f"class-{p.get('IDENT') or ''}-{cls}-{sector}-{len(out)}",
            "name": name + (f" ({sector.title()})" if sector else ""), "class": cls,
            "base_ft": lo, "base_ref": lo_ref, "top_ft": hi, "top_ref": hi_ref,
            "rings": rings, "rows": rows,
        })
    return out


async def class_airspace(south: float, west: float, north: float, east: float, *,
                         fetch: Fetch | None = None, now: float | None = None) -> dict[str, Any]:
    """US class B, C, D and E surface areas in the view (FAA, live, cached a day per tile)."""
    now = time.time() if now is None else now
    span_lon = east - west if east >= west else east + 360.0 - west
    if north - south > MAX_CLASS_SPAN_DEG or span_lon > MAX_CLASS_SPAN_DEG:
        return {"items": [], "count": 0, "attribution": CLASS_CREDIT,
                "note": "Zoom in (the view must be under six degrees across) to see "
                        "class airspace.", "error": None}
    get = fetch or _http_get
    tiles = []
    for w, e in _lon_spans(west, east):
        for ty in range(math.floor(south / CLASS_TILE_DEG), math.floor(north / CLASS_TILE_DEG)
                        + 1):
            for tx in range(math.floor(w / CLASS_TILE_DEG), math.floor(e / CLASS_TILE_DEG) + 1):
                tiles.append((tx, ty))
    items: dict[str, dict[str, Any]] = {}
    errors = []
    for tx, ty in tiles:
        held = _CLASS_CACHE.get((tx, ty))
        if held is None or now - held[0] >= CLASS_CACHE_S:
            url = class_query_url(tx * CLASS_TILE_DEG, ty * CLASS_TILE_DEG,
                                  (tx + 1) * CLASS_TILE_DEG, (ty + 1) * CLASS_TILE_DEG)
            try:
                doc = json.loads((await get(url)).decode("utf-8", "replace"))
                if not isinstance(doc, Mapping) or "error" in doc:
                    raise ValueError("ArcGIS error")
                held = (now, parse_class_airspace(doc))
                _CLASS_CACHE[(tx, ty)] = held
                while len(_CLASS_CACHE) > CLASS_CACHE_TILES:
                    _CLASS_CACHE.popitem(last=False)
            except (httpx.HTTPError, ValueError) as exc:
                errors.append(type(exc).__name__)
                if held is None:
                    continue
        for it in held[1]:
            key = f"{it['name']}|{it['class']}|{it['base_ft']}|{it['rings'][0][0]}"
            items.setdefault(key, it)
    error = None
    if errors:
        error = (f"The FAA airspace service did not answer for {len(errors)} of "
                 f"{len(tiles)} tiles; those parts are missing or older.")
    return {"items": list(items.values()), "count": len(items), "attribution": CLASS_CREDIT,
            "note": "US airspace only." if items else
            "No class B, C, D or E surface airspace here (US only).", "error": error}


# ---------------------------------------------------------------------------
# Import
# ---------------------------------------------------------------------------


def _download(url: str, dest: Path, fresh: bool) -> Path:
    if dest.exists() and not fresh and time.time() - dest.stat().st_mtime < 86400:
        return dest
    dest.parent.mkdir(parents=True, exist_ok=True)
    req = urllib.request.Request(url, headers={"User-Agent": USER_AGENT})  # noqa: S310
    with urllib.request.urlopen(req, timeout=120) as resp:  # noqa: S310 - fixed https URLs
        data = resp.read()
    tmp = dest.with_suffix(dest.suffix + ".part")
    tmp.write_bytes(data)
    os.replace(tmp, dest)
    return dest


def run_import(target: Path, fresh: bool = False) -> dict[str, Any]:
    work = target / "downloads"
    print(f"[firs] VATSpy {VATSPY_RELEASE} ...", flush=True)
    bnd = _download(BOUNDARIES_URL, work / "Boundaries.geojson", fresh)
    dat = _download(VATSPY_DAT_URL, work / "VATSpy.dat", fresh)
    names = parse_vatspy_firs(dat.read_text(encoding="utf-8", errors="replace"))
    firs = build_firs(json.loads(bnd.read_text(encoding="utf-8")), names)
    target.mkdir(parents=True, exist_ok=True)
    tmp = target / (FIRS_NAME + ".tmp")
    tmp.write_text(json.dumps(firs, separators=(",", ":")), encoding="utf-8")
    os.replace(tmp, target / FIRS_NAME)
    print(f"[firs] {len(firs['features'])} outlines", flush=True)
    print("[ourairports] runways and navaids ...", flush=True)
    rw = _download(RUNWAYS_URL, work / "runways.csv", fresh)
    nv = _download(NAVAIDS_URL, work / "navaids.csv", fresh)
    with rw.open(encoding="utf-8", newline="") as fr, nv.open(encoding="utf-8",
                                                               newline="") as fn:
        counts = build_store(parse_runways(csv.DictReader(fr)),
                             parse_navaids(csv.DictReader(fn)), target / DB_NAME)
    print(f"[ourairports] {counts['runways']} runways, {counts['navaids']} navaids", flush=True)
    return {"firs": len(firs["features"]), **counts}


def build_from_files(target: Path, boundaries: Path, vatspy: Path, runways: Path,
                     navaids: Path) -> dict[str, Any]:
    """The import from local files (tests and offline rebuilds)."""
    names = parse_vatspy_firs(vatspy.read_text(encoding="utf-8", errors="replace"))
    firs = build_firs(json.loads(boundaries.read_text(encoding="utf-8")), names)
    target.mkdir(parents=True, exist_ok=True)
    (target / FIRS_NAME).write_text(json.dumps(firs), encoding="utf-8")
    rw_text = runways.read_text(encoding="utf-8")
    nv_text = navaids.read_text(encoding="utf-8")
    counts = build_store(parse_runways(csv.DictReader(io.StringIO(rw_text))),
                         parse_navaids(csv.DictReader(io.StringIO(nv_text))),
                         target / DB_NAME)
    return {"firs": len(firs["features"]), **counts}


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(prog="python -m sda.airspace",
                                     description="FIR outlines, runways and navaids store")
    sub = parser.add_subparsers(dest="cmd", required=True)
    imp = sub.add_parser("import", help="download VATSpy and OurAirports and build the store")
    imp.add_argument("--fresh", action="store_true", help="ignore downloads under a day old")
    imp.add_argument("--dir", help=f"target directory (default: {airspace_dir()})")
    sub.add_parser("status", help="show what the store holds")
    args = parser.parse_args(argv)
    if args.cmd == "import":
        target = Path(args.dir) if args.dir else airspace_dir()
        started = time.monotonic()
        try:
            counts = run_import(target, fresh=args.fresh)
        except OSError as exc:
            print(f"Import failed: {type(exc).__name__}: {exc}")
            return 1
        print(f"Done in {time.monotonic() - started:.0f} s -> {target}: {counts}")
        return 0
    summary = get_store().summary()
    if not summary.get("available"):
        print(summary["error"])
        return 1
    print(f"Store: {summary['path']} (imported {summary.get('imported_at')})")
    print(f"  runways {summary.get('runways')}, navaids {summary.get('navaids')}")
    print(f"  FIR outlines: {'present' if firs_path().exists() else 'missing'} ({firs_path()})")
    return 0


if __name__ == "__main__":
    sys.exit(main())
