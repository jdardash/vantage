"""Official traffic counts (AADT) where a state publishes them free.

Annual average daily traffic is the number of vehicles that pass a point on an
average day of one year. US state departments of transportation publish their
counts as keyless ArcGIS REST layers; this module holds a registry of the ones
confirmed live on 2026-11-24, queries the ones that overlap a box, and turns
each answer into count points that always carry the year of the count.

The year comes from one of three places, named in each registry entry:

* ``year_field``: the layer has a column with each count's year (TxDOT, WSDOT,
  FDOT, WVDOT);
* ``year_columns``: the layer has one column per year (``AADT_2024``,
  ``AADT2023``); the latest year with a positive count wins (NCDOT, UDOT);
* ``year_item``: the whole layer is one year, named in the publisher's ArcGIS
  item summary ("representing 2024 Traffic Volumes"); read once a day, with
  ``fixed_year`` as the fallback when arcgis.com does not answer (Caltrans).

Outside every entry's box the answer says so in a sentence. A failed state
gives a sentence of its own and never hides the others. Signal level of service
is out on purpose: no state publishes it free and live.
"""

from __future__ import annotations

import math
import re
import time
from collections.abc import Mapping, Sequence
from dataclasses import dataclass, field
from typing import Any
from urllib.parse import urlsplit

import httpx

from sda import hostthrottle

USER_AGENT = "vantage/0.2 (worldview traffic counts)"
MAX_SPAN_DEG = 1.0
MAX_RECORDS = 400
CACHE_TTL_S = 24 * 3600.0
CACHE_MAX = 300
ROUND_DEG = 0.01
ITEM_URL = "https://www.arcgis.com/sharing/rest/content/items/{item}"
ITEM_PAGE = "https://www.arcgis.com/home/item.html?id={item}"

TOO_BIG = "Zoom in to see traffic counts"
NO_COVERAGE = "No free official traffic counts here"
COVERAGE_NOTE = (
    "Free official counts are published for: {names}. Elsewhere only the live TomTom "
    "congestion layer and OpenStreetMap GPS traces show movement."
)
UNAVAILABLE = (
    "{agency} traffic counts did not load (no network or the server is busy); try again shortly."
)
REFUSED = "{agency} refused the traffic count request (HTTP {status})."
TRUNCATED = "{agency}: showing the first {n} counts; zoom in to see them all."
MEANING = (
    "Annual average daily traffic: vehicles past this point on an average day of the "
    "count year, both directions unless the row says otherwise"
)


@dataclass(frozen=True)
class CountService:
    """One state's published AADT layer."""

    key: str
    region: str
    agency: str
    url: str
    bbox: tuple[float, float, float, float]  # west, south, east, north
    geometry: str  # "point" or "line"
    count_fields: tuple[str, ...] = ()
    year_field: str | None = None
    year_columns: str | None = None  # regex with one group for the year
    year_item: str | None = None
    fixed_year: int | None = None
    road_fields: tuple[str, ...] = ()
    place_fields: tuple[str, ...] = ()
    id_field: str = "OBJECTID"
    licence: str = ""
    credit: str = ""
    page: str = ""
    extra: tuple[tuple[str, str], ...] = field(default=())

    def out_fields(self) -> str:
        if self.year_columns:
            return "*"
        names = [self.id_field, *self.count_fields, *self.road_fields, *self.place_fields]
        if self.year_field:
            names.append(self.year_field)
        names.extend(f for _, f in self.extra)
        return ",".join(dict.fromkeys(names))


# Confirmed live (keyless, HTTP 200 with features) on 2026-11-24. Licence lines quote
# the publisher's ArcGIS item terms; all are public government data offered for
# information without warranty.
SERVICES: tuple[CountService, ...] = (
    CountService(
        key="us-ca",
        region="California",
        agency="Caltrans",
        url=(
            "https://caltrans-gis.dot.ca.gov/arcgis/rest/services/"
            "CHhighway/Traffic_AADT/FeatureServer/0"
        ),
        bbox=(-124.5, 32.5, -114.1, 42.05),
        geometry="point",
        count_fields=("AHEAD_AADT", "BACK_AADT"),
        year_item="d8833219913c44358f2a9a71bda57f76",
        fixed_year=2024,
        road_fields=("RTE", "RTE_SFX"),
        place_fields=("DESCRIPTION",),
        licence=(
            "Public data from the State of California (Caltrans), for information,"
            " without warranty"
        ),
        credit="Traffic counts: Caltrans Traffic Census Program",
        page=ITEM_PAGE.format(item="d8833219913c44358f2a9a71bda57f76"),
        extra=(
            ("AHEAD AADT", "AHEAD_AADT"),
            ("BACK AADT", "BACK_AADT"),
            ("PEAK HOUR", "AHEAD_PEAK_HOUR"),
        ),
    ),
    CountService(
        key="us-tx",
        region="Texas",
        agency="TxDOT",
        url=(
            "https://services.arcgis.com/KTcxiTD9dsQw4r7Z/arcgis/rest/services/"
            "TxDOT_AADT_Annuals_(Public_View)/FeatureServer/0"
        ),
        bbox=(-106.65, 25.8, -93.5, 36.5),
        geometry="point",
        count_fields=("AADT_RPT_QTY",),
        year_field="AADT_RPT_YEAR",
        road_fields=("ON_ROAD",),
        place_fields=("CNTY_NM",),
        id_field="OBJECTID_1",
        licence=(
            "Public data from the Texas Department of Transportation, for"
            " information, without warranty"
        ),
        credit="Traffic counts: TxDOT Transportation Planning and Programming Division",
        page=ITEM_PAGE.format(item="d5f56ecd2b274b4d8dc3c2d6fe067d37"),
        extra=(("STATION", "TRFC_STATN_ID"), ("COUNT CYCLE", "COUNT_CYCLE")),
    ),
    CountService(
        key="us-wa",
        region="Washington",
        agency="WSDOT",
        url="https://data.wsdot.wa.gov/arcgis/rest/services/Shared/TrafficData/MapServer/0",
        bbox=(-124.85, 45.5, -116.9, 49.05),
        geometry="point",
        count_fields=("AADT",),
        year_field="ReportingYear",
        road_fields=("StateRouteNumber",),
        place_fields=("Location",),
        licence=(
            "Public data from the Washington State Department of Transportation,"
            " for planning use, without warranty"
        ),
        credit="Traffic counts: WSDOT",
        page=ITEM_PAGE.format(item="754cdad74f5d4497b182eec711bd514a"),
        extra=(("DIRECTION", "DirectionOfTravel"), ("SINGLE-UNIT TRUCKS %", "SingleUnitTruckPct")),
    ),
    CountService(
        key="us-nc",
        region="North Carolina",
        agency="NCDOT",
        url=(
            "https://services.arcgis.com/NuWFvHYDMVmmxMeM/arcgis/rest/services/"
            "NCDOT__2024_AADT_Stations_published_September_2025/FeatureServer/0"
        ),
        bbox=(-84.35, 33.8, -75.4, 36.6),
        geometry="point",
        year_columns=r"^AADT_(\d{4})$",
        road_fields=("Route",),
        place_fields=("Location", "County"),
        id_field="FID",
        licence=(
            "Public data from the NCDOT Traffic Survey Group (official 2024"
            " release, September 2025)"
        ),
        credit="Traffic counts: NCDOT Traffic Survey Group",
        page=ITEM_PAGE.format(item="9a4c0ef17ee2456c8fb745fe85de6baf"),
        extra=(("STATION", "LocationID"),),
    ),
    CountService(
        key="us-fl",
        region="Florida",
        agency="FDOT",
        url=(
            "https://services1.arcgis.com/O1JpcwDW8sjYuddV/arcgis/rest/services/"
            "Annual_Average_Daily_Traffic_TDA/FeatureServer/0"
        ),
        bbox=(-87.65, 24.4, -79.95, 31.05),
        geometry="line",
        count_fields=("AADT",),
        year_field="YEAR_",
        road_fields=("ROADWAY",),
        place_fields=("DESC_FRM", "DESC_TO"),
        id_field="FID",
        licence=(
            "Public data from the Florida Department of Transportation, as is,"
            " without warranty"
        ),
        credit="Traffic counts: FDOT Transportation Data and Analytics Office",
        page=ITEM_PAGE.format(item="ceb698fb86d446c08f0b8e54acab6293"),
        extra=(("COUNTY", "COUNTY"), ("TRUCK FACTOR %", "TFCTR")),
    ),
    CountService(
        key="us-ut",
        region="Utah",
        agency="UDOT",
        url=(
            "https://services.arcgis.com/pA2nEVnB6tquxgOW/arcgis/rest/services/"
            "AADT2024_Rounded/FeatureServer/13"
        ),
        bbox=(-114.1, 36.95, -109.0, 42.05),
        geometry="line",
        year_columns=r"^AADT(\d{4})$",
        road_fields=("RouteID",),
        place_fields=("DESC_",),
        licence=(
            "Public data from the Utah Department of Transportation, for"
            " information, to be field verified"
        ),
        credit="Traffic counts: UDOT",
        page=ITEM_PAGE.format(item="52da935542464cdaa29fc872a489b580"),
        extra=(("STATION", "Station"),),
    ),
    CountService(
        key="us-wv",
        region="West Virginia",
        agency="WVDOT",
        url=(
            "https://services2.arcgis.com/xLpB90lOmCXYDAWo/arcgis/rest/services/"
            "AADT_Traffic_Count/FeatureServer/1"
        ),
        bbox=(-82.7, 37.2, -77.7, 40.65),
        geometry="point",
        count_fields=("AADT",),
        year_field="Year_Latest",
        road_fields=("Route_Number", "Road_Name"),
        place_fields=("City", "County"),
        licence="Public data from the WVDOT Traffic Analysis Section, updated annually",
        credit="Traffic counts: WVDOT Traffic Analysis Section",
        page=ITEM_PAGE.format(item="b668c2e033f340bca6d096d16ae4a191"),
        extra=(("STATION", "Station_ID"), ("TRUCKS (AS PUBLISHED)", "Trucks")),
    ),
)

# (service key, rounded box) -> (monotonic time, result)
_cache: dict[tuple[str, tuple[float, float, float, float]], tuple[float, dict[str, Any]]] = {}
# item id -> (monotonic time, year or None)
_item_years: dict[str, tuple[float, int | None]] = {}


def clear_cache() -> None:
    """Forget cached counts and item years (tests)."""
    _cache.clear()
    _item_years.clear()


def registry() -> list[dict[str, Any]]:
    """The registry as plain rows for ``/api/traffic-counts/sources``."""
    return [
        {
            "key": s.key,
            "region": s.region,
            "agency": s.agency,
            "url": s.url,
            "bbox": list(s.bbox),
            "geometry": s.geometry,
            "licence": s.licence,
            "credit": s.credit,
            "page": s.page,
            "year_from": (
                "each count" if s.year_field or s.year_columns else "the published dataset"
            ),
        }
        for s in SERVICES
    ]


# ---------------------------------------------------------------- boxes


def lon_span(west: float, east: float) -> float:
    return east - west if east >= west else east + 360.0 - west


def _parts(west: float, east: float) -> list[tuple[float, float]]:
    return [(west, east)] if east >= west else [(west, 180.0), (-180.0, east)]


def intersects(
    service: CountService, south: float, west: float, north: float, east: float
) -> bool:
    w, s, e, n = service.bbox
    if north < s or south > n:
        return False
    return any(a <= e and b >= w for a, b in _parts(west, east))


def services_for(south: float, west: float, north: float, east: float) -> list[CountService]:
    return [s for s in SERVICES if intersects(s, south, west, north, east)]


def rounded_box(
    south: float, west: float, north: float, east: float
) -> tuple[float, float, float, float]:
    def down(x: float) -> float:
        return round(math.floor(x / ROUND_DEG + 1e-6) * ROUND_DEG, 2)

    def up(x: float) -> float:
        return round(math.ceil(x / ROUND_DEG - 1e-6) * ROUND_DEG, 2)

    return (
        max(-90.0, down(south)),
        max(-180.0, down(west)),
        min(90.0, up(north)),
        min(180.0, up(east)),
    )


def query_params(
    service: CountService, south: float, west: float, north: float, east: float
) -> dict[str, str]:
    """ArcGIS REST query for one box (degrees in and out, EPSG 4326)."""
    params = {
        "where": "1=1",
        "geometry": f"{west:.5f},{south:.5f},{east:.5f},{north:.5f}",
        "geometryType": "esriGeometryEnvelope",
        "inSR": "4326",
        "spatialRel": "esriSpatialRelIntersects",
        "outFields": service.out_fields(),
        "returnGeometry": "true",
        "outSR": "4326",
        "geometryPrecision": "5",
        "resultRecordCount": str(MAX_RECORDS),
        "f": "json",
    }
    if service.geometry == "line":
        params["maxAllowableOffset"] = "0.0002"
    return params


# ---------------------------------------------------------------- parsing


def _count(raw: Any) -> int | None:
    if isinstance(raw, bool) or raw is None:
        return None
    try:
        value = float(str(raw).replace(",", "").strip())
    except (TypeError, ValueError):
        return None
    if not math.isfinite(value) or value <= 0:
        return None
    return int(round(value))


def _year(raw: Any) -> int | None:
    if isinstance(raw, bool) or raw is None:
        return None
    m = re.search(r"(19|20)\d{2}", str(raw))
    if not m:
        return None
    year = int(m.group(0))
    return year if 1950 <= year <= 2100 else None


def year_from_text(text: Any) -> int | None:
    """The first plausible year in a publisher's summary ("representing 2024 Traffic Volumes")."""
    return _year(text) if isinstance(text, str) else None


def latest_year_column(attrs: Mapping[str, Any], pattern: str) -> tuple[int, int] | None:
    """(year, count) from the latest per-year column holding a positive count."""
    rx = re.compile(pattern)
    best: tuple[int, int] | None = None
    for name, raw in attrs.items():
        m = rx.match(str(name))
        if not m:
            continue
        year = _year(m.group(1))
        count = _count(raw)
        if year is None or count is None:
            continue
        if best is None or year > best[0]:
            best = (year, count)
    return best


def _point(geometry: Any) -> tuple[float, float] | None:
    """(lat, lon) of a point, or the middle vertex of a line's longest path."""
    if not isinstance(geometry, Mapping):
        return None
    if "x" in geometry and "y" in geometry:
        try:
            lon, lat = float(geometry["x"]), float(geometry["y"])
        except (TypeError, ValueError):
            return None
    else:
        paths = geometry.get("paths")
        if not isinstance(paths, list) or not paths:
            return None
        path = max((p for p in paths if isinstance(p, list) and p), key=len, default=None)
        if not path:
            return None
        mid = path[len(path) // 2]
        try:
            lon, lat = float(mid[0]), float(mid[1])
        except (TypeError, ValueError, IndexError):
            return None
    if not (math.isfinite(lat) and math.isfinite(lon) and -90 <= lat <= 90 and -180 <= lon <= 180):
        return None
    return round(lat, 5), round(lon, 5)


def _text(attrs: Mapping[str, Any], names: Sequence[str], sep: str) -> str:
    parts: list[str] = []
    for n in names:
        v = attrs.get(n)
        if v is None:
            continue
        s = str(v).strip()
        if s and s not in parts:
            parts.append(s)
    return sep.join(parts)


def parse_counts(
    service: CountService, data: Any, dataset_year: int | None = None
) -> list[dict[str, Any]]:
    """Count points from one ArcGIS query answer.

    Each row: ``{"id", "lat", "lon", "aadt", "year", "year_basis", "road", "place",
    "agency", "region", "extra": [[label, value], ...]}``. A feature with no
    positive count or no position is skipped. ``year`` is None only when the
    layer has no year anywhere; ``year_basis`` says whether the year belongs to
    the count itself or to the whole published dataset.
    """
    feats = data.get("features") if isinstance(data, Mapping) else None
    if not isinstance(feats, list):
        return []
    rows: list[dict[str, Any]] = []
    for f in feats:
        if not isinstance(f, Mapping):
            continue
        attrs = f.get("attributes")
        if not isinstance(attrs, Mapping):
            continue
        pos = _point(f.get("geometry"))
        if pos is None:
            continue
        aadt: int | None = None
        year: int | None = None
        basis = "count"
        if service.year_columns:
            hit = latest_year_column(attrs, service.year_columns)
            if hit:
                year, aadt = hit
        else:
            for name in service.count_fields:
                aadt = _count(attrs.get(name))
                if aadt is not None:
                    break
            if service.year_field:
                year = _year(attrs.get(service.year_field))
            if year is None:
                year = dataset_year if dataset_year is not None else service.fixed_year
                basis = "dataset"
        if aadt is None:
            continue
        extra = []
        for label, name in service.extra:
            v = attrs.get(name)
            if v is not None and str(v).strip() != "":
                extra.append([label, str(v).strip()])
        rows.append(
            {
                "id": f"{service.key}/{attrs.get(service.id_field, len(rows))}",
                "lat": pos[0],
                "lon": pos[1],
                "aadt": aadt,
                "year": year,
                "year_basis": basis if year is not None else "unknown",
                "road": _text(attrs, service.road_fields, " "),
                "place": _text(attrs, service.place_fields, ", "),
                "agency": service.agency,
                "region": service.region,
                "extra": extra,
            }
        )
    return rows


# ---------------------------------------------------------------- fetching


async def fetch_json(url: str, params: Mapping[str, str]) -> tuple[Any, str | None]:
    """(answer, None) on success, else (None, "http" | "status:<code>" | "bad")."""
    await hostthrottle.wait_turn(urlsplit(url).netloc)
    try:
        async with httpx.AsyncClient(timeout=25.0, headers={"User-Agent": USER_AGENT}) as client:
            resp = await client.get(url, params=dict(params))
    except httpx.HTTPError:
        return None, "http"
    if resp.status_code != 200:
        return None, f"status:{resp.status_code}"
    try:
        data = resp.json()
    except ValueError:
        return None, "bad"
    if isinstance(data, Mapping) and isinstance(data.get("error"), Mapping):
        code = data["error"].get("code")
        return None, f"status:{code}" if code else "bad"
    return data, None


async def dataset_year(service: CountService) -> int | None:
    """The year of a one-year layer from its ArcGIS item summary, read once a day."""
    if not service.year_item:
        return service.fixed_year
    now = time.monotonic()
    hit = _item_years.get(service.year_item)
    if hit is not None and now - hit[0] < CACHE_TTL_S:
        return hit[1] if hit[1] is not None else service.fixed_year
    data, err = await fetch_json(ITEM_URL.format(item=service.year_item), {"f": "json"})
    year = None
    if err is None and isinstance(data, Mapping):
        year = year_from_text(data.get("snippet")) or year_from_text(data.get("title"))
    _item_years[service.year_item] = (now, year)
    return year if year is not None else service.fixed_year


def _failure(service: CountService, err: str) -> str:
    if err.startswith("status:"):
        return REFUSED.format(agency=service.agency, status=err.split(":", 1)[1])
    return UNAVAILABLE.format(agency=service.agency)


async def counts_for(
    service: CountService, box: tuple[float, float, float, float]
) -> dict[str, Any]:
    """One state's counts in a rounded box: ``{"counts", "note"}``; cached a day."""
    now = time.monotonic()
    key = (service.key, box)
    hit = _cache.get(key)
    if hit is not None and now - hit[0] < CACHE_TTL_S:
        return hit[1]
    s, w, n, e = box
    data, err = await fetch_json(service.url + "/query", query_params(service, s, w, n, e))
    if err is not None:
        return {"counts": [], "note": _failure(service, err)}
    year = await dataset_year(service) if service.year_item else service.fixed_year
    rows = parse_counts(service, data, year)
    note = ""
    if isinstance(data, Mapping) and data.get("exceededTransferLimit"):
        note = TRUNCATED.format(agency=service.agency, n=MAX_RECORDS)
    out = {"counts": rows, "note": note}
    if len(_cache) >= CACHE_MAX:
        _cache.pop(next(iter(_cache)))
    _cache[key] = (now, out)
    return out


async def lookup(south: float, west: float, north: float, east: float) -> dict[str, Any]:
    """Counts from every registry entry that overlaps a box already checked by the route."""
    box = rounded_box(south, west, north, east)
    hits = services_for(*box)
    out: dict[str, Any] = {
        "box": {"south": box[0], "west": box[1], "north": box[2], "east": box[3]},
        "meaning": MEANING,
        "counts": [],
        "notes": [],
        "sources": [],
        "count": 0,
    }
    if not hits:
        out["error"] = NO_COVERAGE
        out["notes"].append(COVERAGE_NOTE.format(names=", ".join(s.region for s in SERVICES)))
        return out
    for svc in hits:
        part = await counts_for(svc, box)
        out["counts"].extend(part["counts"])
        if part["note"]:
            out["notes"].append(part["note"])
        out["sources"].append(
            {
                "key": svc.key,
                "region": svc.region,
                "agency": svc.agency,
                "credit": svc.credit,
                "licence": svc.licence,
                "page": svc.page,
                "count": len(part["counts"]),
            }
        )
    out["count"] = len(out["counts"])
    return out
