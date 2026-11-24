"""Backcountry vector layers for the globe: public land, fire perimeters, avalanche zones.

The raster backcountry layers (trails, national topo maps, MVUM, Forest Service
roads, wilderness, PLSS) are tiles the browser loads itself from the
``SDADataLayers`` catalog. What a tile cannot do lives here:

* US public land from PAD-US 4.1 (USGS Gap Analysis Project), by view box, so
  every area can say who manages it and what it is designated;
* historical fire perimeters (NIFC interagency history, every year on record)
  with a year filter, and the current season's perimeters (NIFC WFIGS);
* avalanche.org forecast zones coloured by today's danger level, each with the
  link to its centre's forecast;
* the names of the Waymarked Trails routes at a clicked point.

ArcGIS layers are read with :func:`query_arcgis`, which asks for GeoJSON in
WGS 84 degrees one page at a time with ``resultOffset`` and refuses a box larger
than 2 by 2 degrees ("Zoom in"). Answers are cached: land and fire history for
24 hours per box rounded outward to 0.05 degrees, current fires 15 minutes,
avalanche zones 30 minutes, trail names 24 hours per rounded point. A failed
fetch is never cached; the last good answer is served with its age and a
sentence, or a sentence alone when there is none.
"""

from __future__ import annotations

import math
import time
from collections.abc import Awaitable, Callable, Mapping, Sequence
from datetime import UTC, datetime
from typing import Any

import httpx

from sda import hostthrottle

USER_AGENT = "vantage/0.2 (worldview backcountry layers)"

PADUS_URL = (
    "https://services.arcgis.com/v01gqwM5QqNysAAi/arcgis/rest/services/"
    "Manager_Name_PADUS/FeatureServer/0/query"
)
FIRE_HISTORY_URL = (
    "https://services3.arcgis.com/T4QMspbfLg3qTGWY/arcgis/rest/services/"
    "InterAgencyFirePerimeterHistory_All_Years_View/FeatureServer/0/query"
)
FIRE_CURRENT_URL = (
    "https://services3.arcgis.com/T4QMspbfLg3qTGWY/arcgis/rest/services/"
    "WFIGS_Interagency_Perimeters_Current/FeatureServer/0/query"
)
# The same product summit.py reads for the summit drawer.
AVY_URL = "https://api.avalanche.org/v2/public/products/map-layer"
WAYMARKED_URL = "https://{kind}.waymarkedtrails.org/api/v1/list/by_area"
WAYMARKED_KINDS = ("hiking", "cycling", "mtb", "slopes")

MAX_SPAN_DEG = 2.0
GRID_DEG = 0.05
PAGE_SIZE = 1000
MAX_RECORDS = 2000

LAND_TTL_S = 24 * 3600.0
FIRE_HISTORY_TTL_S = 24 * 3600.0
FIRE_CURRENT_TTL_S = 15 * 60.0
AVY_TTL_S = 30 * 60.0
TRAILS_TTL_S = 24 * 3600.0
CACHE_MAX = 128

LAND_CREDIT = "USGS Gap Analysis Project, PAD-US 4.1 (public domain)"
FIRE_HISTORY_CREDIT = "NIFC Interagency Fire Perimeter History, all years (public domain)"
FIRE_CURRENT_CREDIT = "NIFC WFIGS interagency fire perimeters, current year (public domain)"
AVY_CREDIT = "avalanche.org (American Avalanche Association) and the US avalanche centres"
TRAILS_CREDIT = "Waymarked Trails (Sarah Hoffmann), OpenStreetMap contributors (ODbL)"

HALF_MERC = 20037508.342789244
EARTH_R = 6378137.0


class BoxTooLarge(ValueError):
    """The view box is larger than :data:`MAX_SPAN_DEG` on a side."""


class UpstreamError(Exception):
    """A source failed; the message is a sentence for the user."""


# ------------------------------------------------------------------ fetching

JsonGetter = Callable[[str, Mapping[str, Any]], Awaitable[Any]]


async def fetch_json(url: str, params: Mapping[str, Any]) -> Any:
    """One GET as JSON. Raises :class:`UpstreamError` with a sentence on any failure.

    Tests replace this function; nothing else in the module opens a connection.
    """
    host = httpx.URL(url).host
    if host.endswith("waymarkedtrails.org"):
        await hostthrottle.wait_turn(host)
    try:
        async with httpx.AsyncClient(timeout=45.0, headers={"User-Agent": USER_AGENT}) as client:
            resp = await client.get(url, params=dict(params))
    except httpx.HTTPError as exc:
        raise UpstreamError(f"{host} did not answer ({type(exc).__name__})") from exc
    if resp.status_code != 200:
        raise UpstreamError(f"{host} answered HTTP {resp.status_code}")
    try:
        return resp.json()
    except ValueError as exc:
        raise UpstreamError(f"{host} sent something that is not JSON") from exc


def check_box(
    south: float, west: float, north: float, east: float, what: str = "this layer"
) -> None:
    """Raise ValueError for an empty box and :class:`BoxTooLarge` past 2 by 2 degrees."""
    vals = (south, west, north, east)
    if not all(isinstance(v, (int, float)) and math.isfinite(v) for v in vals):
        raise ValueError("Empty bounding box")
    if north <= south or east <= west:
        raise ValueError("Empty bounding box")
    if north - south > MAX_SPAN_DEG + 1e-9 or east - west > MAX_SPAN_DEG + 1e-9:
        raise BoxTooLarge(
            f"Zoom in to see {what}: the view is {north - south:.1f} by {east - west:.1f} degrees "
            f"and the source answers up to {MAX_SPAN_DEG:.0f} by {MAX_SPAN_DEG:.0f}."
        )


async def query_arcgis(
    url: str,
    bbox: tuple[float, float, float, float],
    fields: Sequence[str],
    max_records: int = MAX_RECORDS,
    *,
    where: str = "1=1",
    order_by: str = "OBJECTID",
    page_size: int = PAGE_SIZE,
    simplify_deg: float | None = None,
    getter: JsonGetter | None = None,
) -> dict[str, Any]:
    """Every feature of an ArcGIS layer inside ``bbox`` (south, west, north, east), as GeoJSON.

    Pages with ``resultOffset`` until a short page without ``exceededTransferLimit``,
    or ``max_records``. The answer is a FeatureCollection with ``truncated`` set when
    the layer had more than ``max_records`` features there.
    """
    south, west, north, east = bbox
    check_box(south, west, north, east)
    get = getter or fetch_json
    features: list[dict[str, Any]] = []
    offset = 0
    truncated = False
    prev_first: dict[str, Any] | None = None
    while True:
        want = min(page_size, max_records - len(features))
        params: dict[str, Any] = {
            "where": where,
            "geometry": f"{west},{south},{east},{north}",
            "geometryType": "esriGeometryEnvelope",
            "inSR": 4326,
            "spatialRel": "esriSpatialRelIntersects",
            "outFields": ",".join(fields),
            "returnGeometry": "true",
            "outSR": 4326,
            "geometryPrecision": 5,
            "orderByFields": order_by,
            "resultOffset": offset,
            "resultRecordCount": want,
            "f": "geojson",
        }
        if simplify_deg:
            params["maxAllowableOffset"] = simplify_deg
        page = await get(url, params)
        if not isinstance(page, dict):
            raise UpstreamError(f"{httpx.URL(url).host} sent no feature list")
        if page.get("error"):
            err = page["error"]
            msg = err.get("message") if isinstance(err, dict) else err
            raise UpstreamError(f"{httpx.URL(url).host} refused the query ({msg})")
        got = [f for f in page.get("features") or [] if isinstance(f, dict)]
        # A server that ignores resultOffset would send page one forever.
        if got and got[0] == prev_first:
            break
        prev_first = got[0] if got else None
        features.extend(got)
        more = (
            bool((page.get("properties") or {}).get("exceededTransferLimit")) or len(got) >= want
        )
        if not got or not more:
            break
        if len(features) >= max_records:
            truncated = True
            break
        offset += len(got)
    return {
        "type": "FeatureCollection",
        "features": features[:max_records],
        "truncated": truncated,
    }


# ------------------------------------------------------------------ cache

# key -> (monotonic time, epoch time, value)
_cache: dict[tuple[Any, ...], tuple[float, float, Any]] = {}


def clear_cache() -> None:
    """Forget every cached answer (tests)."""
    _cache.clear()


async def _cached(
    key: tuple[Any, ...], ttl_s: float, make: Callable[[], Awaitable[dict[str, Any]]]
) -> dict[str, Any]:
    """``make()``'s answer, cached for ``ttl_s``; on failure the last good one with its age."""
    now = time.monotonic()
    hit = _cache.get(key)
    if hit is not None and now - hit[0] < ttl_s:
        return dict(hit[2], fetched=_iso(hit[1]))
    try:
        value = await make()
    except (UpstreamError, BoxTooLarge):
        raise
    except Exception as exc:  # malformed answers become a sentence, never a 500
        err: Exception = UpstreamError(f"the source sent an answer this page cannot read ({exc})")
    else:
        if len(_cache) >= CACHE_MAX and key not in _cache:
            _cache.pop(next(iter(_cache)))
        stamp = time.time()
        _cache[key] = (now, stamp, value)
        return dict(value, fetched=_iso(stamp))
    raise err


def _iso(epoch: float) -> str:
    return datetime.fromtimestamp(epoch, tz=UTC).strftime("%Y-%m-%dT%H:%M:%SZ")


async def _with_fallback(
    key: tuple[Any, ...],
    ttl_s: float,
    make: Callable[[], Awaitable[dict[str, Any]]],
    empty: dict[str, Any],
) -> dict[str, Any]:
    try:
        return await _cached(key, ttl_s, make)
    except UpstreamError as exc:
        hit = _cache.get(key)
        if hit is not None:
            age_min = max(1, round((time.monotonic() - hit[0]) / 60))
            return dict(
                hit[2],
                fetched=_iso(hit[1]),
                stale=True,
                error=f"Showing the answer from {age_min} min ago: {exc}.",
            )
        return dict(empty, error=f"Not loaded: {exc}.")


def rounded_box(
    south: float, west: float, north: float, east: float
) -> tuple[float, float, float, float]:
    """The box grown outward to the 0.05 degree grid (the cache key), kept within 2 by 2."""

    def down(x: float) -> float:
        return round(math.floor(x / GRID_DEG + 1e-6) * GRID_DEG, 2)

    def up(x: float) -> float:
        return round(math.ceil(x / GRID_DEG - 1e-6) * GRID_DEG, 2)

    s, w, n, e = (
        max(-90.0, down(south)),
        max(-180.0, down(west)),
        min(90.0, up(north)),
        min(180.0, up(east)),
    )
    if n - s > MAX_SPAN_DEG:
        s, n = south, north
    if e - w > MAX_SPAN_DEG:
        w, e = west, east
    return s, w, n, e


def _simplify(box: tuple[float, float, float, float]) -> float:
    """Generalisation for a box: about 1/700 of its larger side (300 m at 2 degrees)."""
    span = max(box[2] - box[0], box[3] - box[1])
    return round(max(0.00005, span / 700.0), 6)


def _round_geometry(geom: Any, places: int = 5) -> Any:
    if not isinstance(geom, dict) or geom.get("type") not in ("Polygon", "MultiPolygon"):
        return None

    def ring(r: Any) -> list[list[float]]:
        return [[round(float(p[0]), places), round(float(p[1]), places)] for p in r if len(p) >= 2]

    if geom["type"] == "Polygon":
        rings = [ring(r) for r in geom.get("coordinates") or []]
        rings = [r for r in rings if len(r) >= 4]
        return {"type": "Polygon", "coordinates": rings} if rings else None
    polys = []
    for poly in geom.get("coordinates") or []:
        rings = [ring(r) for r in poly]
        rings = [r for r in rings if len(r) >= 4]
        if rings:
            polys.append(rings)
    return {"type": "MultiPolygon", "coordinates": polys} if polys else None


# ------------------------------------------------------------------ public land (PAD-US)

LAND_FIELDS = (
    "OBJECTID",
    "Category",
    "Mang_Name",
    "Mang_Type",
    "Des_Tp",
    "Loc_Ds",
    "Unit_Nm",
    "Pub_Access",
    "GAP_Sts",
    "Own_Type",
    "Own_Name",
    "GIS_Acres",
    "State_Nm",
)
# Fee lands and easements: who owns and runs the ground. Designation and
# proclamation boundaries overlap them and are left to the other layers.
LAND_WHERE = "Category IN ('Fee','Easement')"

MANAGER_NAMES = {
    "BLM": "Bureau of Land Management",
    "USFS": "US Forest Service",
    "NPS": "National Park Service",
    "FWS": "US Fish and Wildlife Service",
    "BOR": "Bureau of Reclamation",
    "DOD": "Department of Defense",
    "USACE": "US Army Corps of Engineers",
    "TVA": "Tennessee Valley Authority",
    "NRCS": "Natural Resources Conservation Service",
    "ARS": "Agricultural Research Service",
    "DOE": "Department of Energy",
    "NOAA": "NOAA",
    "OTHF": "Other federal agency",
    "SDC": "State department of conservation",
    "SDNR": "State department of natural resources",
    "SDOL": "State department of land",
    "SFW": "State fish and wildlife agency",
    "SLB": "State land board",
    "SPR": "State parks and recreation",
    "OTHS": "Other state agency",
    "CITY": "City",
    "CNTY": "County",
    "REG": "Regional agency",
    "SDA": "Special district",
    "JNT": "Jointly managed",
    "NGO": "Non-governmental organisation",
    "PVT": "Private",
    "TRIB": "American Indian lands",
    "UNK": "Unknown",
    "UNKL": "Unknown local government",
}
MANAGER_TYPES = {
    "FED": "Federal",
    "TRIB": "Tribal",
    "STAT": "State",
    "LOC": "Local government",
    "DIST": "Regional agency special district",
    "JNT": "Joint",
    "NGO": "Non-governmental organisation",
    "PVT": "Private",
    "UNK": "Unknown",
    "TERR": "Territorial",
}
DESIGNATIONS = {
    "NF": "National Forest",
    "NG": "National Grassland",
    "NP": "National Park",
    "NM": "National Monument or Landmark",
    "NWR": "National Wildlife Refuge",
    "NRA": "National Recreation Area",
    "NCA": "Conservation Area",
    "NLS": "National Lakeshore or Seashore",
    "NT": "National Scenic or Historic Trail",
    "WA": "Wilderness Area",
    "WSA": "Wilderness Study Area",
    "WSR": "Wild and Scenic River",
    "IRA": "Inventoried Roadless Area",
    "ACEC": "Area of Critical Environmental Concern",
    "RNA": "Research Natural Area",
    "HCA": "Historic or Cultural Area",
    "MIL": "Military land",
    "MPA": "Marine Protected Area",
    "PUB": "Public land",
    "FOTH": "Federal other",
    "SP": "State Park",
    "SW": "State Wilderness",
    "SCA": "State Conservation Area",
    "SHCA": "State Resource Management Area",
    "SREC": "State Recreation Area",
    "SRMA": "State Resource Management Area",
    "SOTH": "State other or unknown",
    "LP": "Local Park",
    "LREC": "Local Recreation Area",
    "LCA": "Local Conservation Area",
    "LHCA": "Local Historic or Cultural Area",
    "LOTH": "Local other or unknown",
    "PCON": "Private Conservation",
    "PAGR": "Private Agricultural",
    "PFOR": "Private Forest Stewardship",
    "PHCA": "Private Historic or Cultural",
    "PREC": "Private Recreation or Education",
    "POTH": "Private other or unknown",
    "PPRK": "Private Park",
    "PROC": "Approved or Proclamation Boundary",
    "REA": "Research or Educational Area",
    "TRIBL": "Native American Land",
    "AGRE": "Agricultural Easement",
    "CONE": "Conservation Easement",
    "RECE": "Recreation or Education Easement",
    "HCAE": "Historic or Cultural Easement",
    "FORE": "Forest Stewardship Easement",
    "OTHE": "Other Easement",
    "RANE": "Ranch Easement",
    "UNKE": "Easement, type unknown",
    "UNK": "Unknown",
    "ND": "Not designated",
}
ACCESS = {
    "OA": "Open access",
    "RA": "Restricted access (permit or season)",
    "XA": "Closed to the public",
    "UK": "Access unknown",
}
GAP_STATUS = {
    "1": "1, managed for biodiversity, natural disturbance allowed",
    "2": "2, managed for biodiversity, disturbance suppressed",
    "3": "3, multiple use, including extraction",
    "4": "4, no known mandate for protection",
}

# Fill colour by manager: one swatch per legend row in the catalog entry
# public_land_us (static/js/datalayers.js), which a test keeps in step.
LAND_COLOURS: dict[str, tuple[str, str]] = {
    "USFS": ("#3c9a46", "US Forest Service"),
    "BLM": ("#f0c43c", "Bureau of Land Management"),
    "NPS": ("#9b6fd0", "National Park Service"),
    "FWS": ("#2f8fcf", "US Fish and Wildlife Service"),
    "FED": ("#d0743c", "Other federal (military, reclamation, Corps of Engineers)"),
    "STAT": ("#46c1c4", "State land, parks and wildlife areas"),
    "LOC": ("#a0c96a", "City, county and regional land"),
    "TRIB": ("#b0856a", "American Indian lands"),
    "NGO": ("#d77fa1", "Private conservation and easements"),
    "UNK": ("#9e9e9e", "Joint or unknown manager"),
}


def land_colour_key(props: Mapping[str, Any]) -> str:
    name = str(props.get("Mang_Name") or "")
    mtype = str(props.get("Mang_Type") or "")
    if name in ("USFS", "BLM", "NPS", "FWS"):
        return name
    if mtype == "FED":
        return "FED"
    if mtype in ("STAT", "TERR"):
        return "STAT"
    if mtype in ("LOC", "DIST"):
        return "LOC"
    if mtype == "TRIB":
        return "TRIB"
    if mtype in ("NGO", "PVT") or str(props.get("Category") or "") == "Easement":
        return "NGO"
    return "UNK"


def _num(v: Any) -> float | None:
    try:
        f = float(v)
    except (TypeError, ValueError):
        return None
    return f if math.isfinite(f) else None


def _acres(v: Any) -> str:
    a = _num(v)
    if a is None or a <= 0:
        return ""
    return f"{a:,.0f} acres ({a * 0.0040468564224:,.1f} sq km)" if a >= 1 else f"{a:.2f} acres"


def land_feature(f: Mapping[str, Any]) -> dict[str, Any] | None:
    """One PAD-US feature as the globe draws it: name, manager, designation, colour, card rows."""
    props = f.get("properties") or {}
    geom = _round_geometry(f.get("geometry"), 4)
    if geom is None:
        return None
    mang = str(props.get("Mang_Name") or "")
    des = str(props.get("Des_Tp") or "")
    manager = MANAGER_NAMES.get(mang, mang or "Unknown")
    mtype = MANAGER_TYPES.get(str(props.get("Mang_Type") or ""), "")
    designation = DESIGNATIONS.get(des) or str(props.get("Loc_Ds") or des or "Unknown")
    loc_ds = str(props.get("Loc_Ds") or "")
    same = loc_ds.lower().startswith(designation.lower()) or designation.lower().startswith(
        loc_ds.lower()
    )
    if loc_ds and loc_ds != des and not same:
        designation = f"{designation} ({loc_ds})"
    owner = MANAGER_NAMES.get(str(props.get("Own_Name") or ""), str(props.get("Own_Name") or ""))
    key = land_colour_key(props)
    name = str(props.get("Unit_Nm") or "").strip() or designation
    rows = [
        ["MANAGER", f"{manager} ({mtype})" if mtype else manager],
        ["DESIGNATION", designation],
        ["CATEGORY", str(props.get("Category") or "")],
        ["OWNER", owner if owner != manager else ""],
        ["PUBLIC ACCESS", ACCESS.get(str(props.get("Pub_Access") or ""), "")],
        ["GAP STATUS", GAP_STATUS.get(str(props.get("GAP_Sts") or ""), "")],
        ["AREA", _acres(props.get("GIS_Acres"))],
        ["STATE", str(props.get("State_Nm") or "")],
        ["SOURCE", LAND_CREDIT],
    ]
    return {
        "type": "Feature",
        "geometry": geom,
        "properties": {
            "id": f"padus-{props.get('OBJECTID')}",
            "name": name,
            "manager": manager,
            "designation": designation,
            "colour": LAND_COLOURS[key][0],
            "colour_key": key,
            "rows": [r for r in rows if r[1]],
        },
    }


async def land(
    south: float, west: float, north: float, east: float, max_records: int = MAX_RECORDS
) -> dict[str, Any]:
    """PAD-US fee lands and easements in a view box, largest first."""
    check_box(south, west, north, east, "public land")
    box = rounded_box(south, west, north, east)

    async def make() -> dict[str, Any]:
        got = await query_arcgis(
            PADUS_URL,
            box,
            LAND_FIELDS,
            max_records,
            where=LAND_WHERE,
            order_by="GIS_Acres DESC,OBJECTID",
            simplify_deg=_simplify(box),
        )
        feats = [x for x in (land_feature(f) for f in got["features"]) if x is not None]
        return {
            "type": "FeatureCollection",
            "features": feats,
            "count": len(feats),
            "truncated": got["truncated"],
            "box": list(box),
            "credit": LAND_CREDIT,
        }

    empty = {
        "type": "FeatureCollection",
        "features": [],
        "count": 0,
        "truncated": False,
        "box": list(box),
        "credit": LAND_CREDIT,
    }
    return await _with_fallback(("land", box, max_records), LAND_TTL_S, make, empty)


# ------------------------------------------------------------------ fire perimeters

FIRE_HISTORY_FIELDS = (
    "OBJECTID",
    "INCIDENT",
    "FIRE_YEAR_INT",
    "GIS_ACRES",
    "AGENCY",
    "SOURCE",
    "MAP_METHOD",
    "DATE_CUR",
    "UNQE_FIRE_ID",
)
FIRST_FIRE_YEAR = 1900

# Colour by age, newest brightest. Rows of the catalog entry fire_history_us.
FIRE_AGE_COLOURS: tuple[tuple[int, str, str], ...] = (
    (1, "#ff2a1a", "this year or last"),
    (5, "#ff7a1a", "2 to 5 years ago"),
    (10, "#ffc21a", "6 to 10 years ago"),
    (20, "#b5651d", "11 to 20 years ago"),
    (10_000, "#6d4c41", "more than 20 years ago"),
)


def fire_age_colour(year: int, this_year: int) -> str:
    age = this_year - year
    for limit, colour, _label in FIRE_AGE_COLOURS:
        if age <= limit:
            return colour
    return FIRE_AGE_COLOURS[-1][1]


def year_range(year_from: int | None, year_to: int | None, this_year: int) -> tuple[int, int]:
    """A clean (from, to): defaults to every year, clamped to 1900 .. this year, ordered."""
    lo = FIRST_FIRE_YEAR if year_from is None else int(year_from)
    hi = this_year if year_to is None else int(year_to)
    lo = max(FIRST_FIRE_YEAR, min(this_year, lo))
    hi = max(FIRST_FIRE_YEAR, min(this_year, hi))
    return (lo, hi) if lo <= hi else (hi, lo)


def fire_where(lo: int, hi: int) -> str:
    return f"FIRE_YEAR_INT >= {int(lo)} AND FIRE_YEAR_INT <= {int(hi)}"


def fire_history_features(
    raw: Sequence[Mapping[str, Any]], lo: int, hi: int, this_year: int
) -> list[dict[str, Any]]:
    """History perimeters inside the year range, one per fire id, coloured by age."""
    out: list[dict[str, Any]] = []
    seen: set[str] = set()
    for f in raw:
        p = f.get("properties") or {}
        year = _num(p.get("FIRE_YEAR_INT"))
        if year is None or not lo <= int(year) <= hi:
            continue
        uid = str(p.get("UNQE_FIRE_ID") or "") or f"oid-{p.get('OBJECTID')}"
        if uid in seen:
            continue
        geom = _round_geometry(f.get("geometry"), 4)
        if geom is None:
            continue
        seen.add(uid)
        y = int(year)
        name = str(p.get("INCIDENT") or "").strip().title() or "Unnamed fire"
        rows = [
            ["YEAR", str(y)],
            ["AREA", _acres(p.get("GIS_ACRES"))],
            ["AGENCY", str(p.get("AGENCY") or "")],
            ["MAPPED BY", str(p.get("MAP_METHOD") or "")],
            ["FIRE ID", str(p.get("UNQE_FIRE_ID") or "")],
            ["SOURCE", f"{FIRE_HISTORY_CREDIT}; record from {p.get('SOURCE') or 'unknown'}"],
        ]
        out.append(
            {
                "type": "Feature",
                "geometry": geom,
                "properties": {
                    "id": f"firehist-{p.get('OBJECTID')}",
                    "name": f"{name} fire ({y})",
                    "year": y,
                    "colour": fire_age_colour(y, this_year),
                    "rows": [r for r in rows if r[1]],
                },
            }
        )
    return out


async def fire_history(
    south: float,
    west: float,
    north: float,
    east: float,
    year_from: int | None = None,
    year_to: int | None = None,
    max_records: int = MAX_RECORDS,
    this_year: int | None = None,
) -> dict[str, Any]:
    """Historical fire perimeters in a view box for a range of years."""
    check_box(south, west, north, east, "fire history")
    now_year = this_year or datetime.now(UTC).year
    lo, hi = year_range(year_from, year_to, now_year)
    box = rounded_box(south, west, north, east)

    async def make() -> dict[str, Any]:
        got = await query_arcgis(
            FIRE_HISTORY_URL,
            box,
            FIRE_HISTORY_FIELDS,
            max_records,
            where=fire_where(lo, hi),
            order_by="FIRE_YEAR_INT DESC,OBJECTID",
            simplify_deg=_simplify(box),
        )
        feats = fire_history_features(got["features"], lo, hi, now_year)
        return {
            "type": "FeatureCollection",
            "features": feats,
            "count": len(feats),
            "truncated": got["truncated"],
            "box": list(box),
            "years": [lo, hi],
            "credit": FIRE_HISTORY_CREDIT,
        }

    empty = {
        "type": "FeatureCollection",
        "features": [],
        "count": 0,
        "truncated": False,
        "box": list(box),
        "years": [lo, hi],
        "credit": FIRE_HISTORY_CREDIT,
    }
    return await _with_fallback(
        ("firehist", box, lo, hi, max_records), FIRE_HISTORY_TTL_S, make, empty
    )


FIRE_CURRENT_FIELDS = (
    "OBJECTID",
    "poly_IncidentName",
    "poly_GISAcres",
    "poly_DateCurrent",
    "attr_PercentContained",
    "attr_FireDiscoveryDateTime",
    "attr_IncidentTypeCategory",
    "attr_POOState",
    "attr_FireCauseGeneral",
    "attr_UniqueFireIdentifier",
)
TYPE_NAMES = {"WF": "Wildfire", "RX": "Prescribed fire", "CX": "Complex"}


def _epoch_ms_date(v: Any) -> str:
    ms = _num(v)
    if ms is None:
        return ""
    return datetime.fromtimestamp(ms / 1000.0, tz=UTC).strftime("%Y-%m-%d")


def current_fire_features(raw: Sequence[Mapping[str, Any]]) -> list[dict[str, Any]]:
    out = []
    for f in raw:
        p = f.get("properties") or {}
        geom = _round_geometry(f.get("geometry"))
        if geom is None:
            continue
        name = str(p.get("poly_IncidentName") or "").strip().title() or "Unnamed fire"
        cont = _num(p.get("attr_PercentContained"))
        state = str(p.get("attr_POOState") or "").replace("US-", "")
        rows = [
            ["TYPE", TYPE_NAMES.get(str(p.get("attr_IncidentTypeCategory") or ""), "")],
            ["AREA", _acres(p.get("poly_GISAcres"))],
            ["CONTAINED", f"{cont:.0f}%" if cont is not None else "not reported"],
            ["DISCOVERED", _epoch_ms_date(p.get("attr_FireDiscoveryDateTime"))],
            ["PERIMETER AS OF", _epoch_ms_date(p.get("poly_DateCurrent"))],
            ["CAUSE", str(p.get("attr_FireCauseGeneral") or "")],
            ["STATE", state],
            ["FIRE ID", str(p.get("attr_UniqueFireIdentifier") or "")],
            ["SOURCE", FIRE_CURRENT_CREDIT],
        ]
        out.append(
            {
                "type": "Feature",
                "geometry": geom,
                "properties": {
                    "id": f"firenow-{p.get('OBJECTID')}",
                    "name": f"{name} fire",
                    "colour": "#ff3b00",
                    "rows": [r for r in rows if r[1]],
                },
            }
        )
    return out


async def fires_current(getter: JsonGetter | None = None) -> dict[str, Any]:
    """This season's fire perimeters across the US (a few hundred at most), whole set."""
    get = getter or fetch_json

    async def make() -> dict[str, Any]:
        params = {
            "where": "1=1",
            "outFields": ",".join(FIRE_CURRENT_FIELDS),
            "returnGeometry": "true",
            "outSR": 4326,
            "geometryPrecision": 5,
            "maxAllowableOffset": 0.0005,
            "resultRecordCount": MAX_RECORDS,
            "orderByFields": "poly_GISAcres DESC",
            "f": "geojson",
        }
        page = await get(FIRE_CURRENT_URL, params)
        if not isinstance(page, dict) or page.get("error"):
            raise UpstreamError("NIFC refused the current perimeter query")
        feats = current_fire_features(
            [f for f in page.get("features") or [] if isinstance(f, dict)]
        )
        return {
            "type": "FeatureCollection",
            "features": feats,
            "count": len(feats),
            "truncated": False,
            "credit": FIRE_CURRENT_CREDIT,
        }

    empty = {
        "type": "FeatureCollection",
        "features": [],
        "count": 0,
        "truncated": False,
        "credit": FIRE_CURRENT_CREDIT,
    }
    return await _with_fallback(("firenow",), FIRE_CURRENT_TTL_S, make, empty)


# ------------------------------------------------------------------ avalanche zones

# The North American Public Avalanche Danger Scale colours. Rows of the catalog
# entry avalanche_us.
DANGER: dict[int, tuple[str, str]] = {
    1: ("#50b848", "1 Low"),
    2: ("#fff200", "2 Moderate"),
    3: ("#f7941e", "3 Considerable"),
    4: ("#ed1c24", "4 High"),
    5: ("#231f20", "5 Extreme"),
}
NO_RATING = ("#8c8c8c", "No rating (off season or not issued)")


def danger_colour(level: Any) -> tuple[str, str]:
    """(colour, label) for an avalanche.org danger level; anything else is "no rating"."""
    try:
        lv = int(level)
    except (TypeError, ValueError):
        return NO_RATING
    return DANGER.get(lv, NO_RATING)


def avalanche_features(raw: Sequence[Mapping[str, Any]]) -> list[dict[str, Any]]:
    out = []
    for i, f in enumerate(raw):
        p = f.get("properties") or {}
        geom = _round_geometry(f.get("geometry"), 4)
        if geom is None:
            continue
        colour, label = danger_colour(p.get("danger_level"))
        centre = str(p.get("center") or "").strip()
        zone = str(p.get("name") or "").strip() or centre or "Avalanche forecast zone"
        valid = ""
        if p.get("start_date") and p.get("end_date"):
            start = str(p["start_date"])[:16].replace("T", " ")
            end = str(p["end_date"])[:16].replace("T", " ")
            valid = f"{start} to {end} local"
        rows = [
            ["DANGER", label],
            ["CENTRE", centre],
            ["STATE", str(p.get("state") or "")],
            ["TRAVEL ADVICE", str(p.get("travel_advice") or "").strip()],
            ["VALID", valid],
            ["FORECAST", str(p.get("link") or p.get("center_link") or "")],
            ["SOURCE", AVY_CREDIT],
        ]
        lvl = p.get("danger_level")
        out.append(
            {
                "type": "Feature",
                "geometry": geom,
                "properties": {
                    "id": f"avy-{p.get('center_id') or 'x'}-{i}",
                    "name": zone if zone == centre or not centre else f"{zone} ({centre})",
                    "danger_level": lvl if isinstance(lvl, int) and lvl in DANGER else None,
                    "colour": colour,
                    "link": str(p.get("link") or p.get("center_link") or ""),
                    "rows": [r for r in rows if r[1]],
                },
            }
        )
    return out


async def avalanche(getter: JsonGetter | None = None) -> dict[str, Any]:
    """Every US avalanche forecast zone with today's danger rating."""
    get = getter or fetch_json

    async def make() -> dict[str, Any]:
        data = await get(AVY_URL, {})
        if not isinstance(data, dict) or not isinstance(data.get("features"), list):
            raise UpstreamError("avalanche.org sent no zone list")
        feats = avalanche_features([f for f in data["features"] if isinstance(f, dict)])
        return {
            "type": "FeatureCollection",
            "features": feats,
            "count": len(feats),
            "truncated": False,
            "credit": AVY_CREDIT,
        }

    empty = {
        "type": "FeatureCollection",
        "features": [],
        "count": 0,
        "truncated": False,
        "credit": AVY_CREDIT,
    }
    return await _with_fallback(("avy",), AVY_TTL_S, make, empty)


# ------------------------------------------------------------------ trail names

GROUP_NAMES = {"INT": "international", "NAT": "national", "REG": "regional", "LOC": "local"}


def mercator(lat: float, lon: float) -> tuple[float, float]:
    la = max(-85.05112878, min(85.05112878, lat))
    x = lon * HALF_MERC / 180.0
    y = math.log(math.tan(math.pi / 4 + math.radians(la) / 2)) * EARTH_R
    return x, y


def trails_text(results: Sequence[Mapping[str, Any]], kind: str) -> str:
    """ "Tour Monte Rosa (TMR, national); ..." or a sentence that none is mapped here."""
    names = []
    for r in results:
        name = str(r.get("name") or r.get("ref") or "").strip()
        if not name:
            continue
        extra = [str(r["ref"])] if r.get("ref") and str(r.get("ref")) != name else []
        grp = GROUP_NAMES.get(str(r.get("group") or ""), "")
        if grp:
            extra.append(grp)
        names.append(f"{name} ({', '.join(extra)})" if extra else name)
    if not names:
        word = {"slopes": "piste or winter route"}.get(kind, f"{kind} route")
        return f"No waymarked {word} within about 300 m"
    return "; ".join(names[:4]) + (f"; and {len(names) - 4} more" if len(names) > 4 else "")


async def trails_at(kind: str, lat: float, lon: float, radius_m: float = 300.0) -> dict[str, Any]:
    """The Waymarked Trails routes of one kind within ``radius_m`` of a point."""
    if kind not in WAYMARKED_KINDS:
        raise ValueError(f"kind must be one of {', '.join(WAYMARKED_KINDS)}")
    key = ("trails", kind, round(lat, 3), round(lon, 3))
    x, y = mercator(lat, lon)
    # Mercator metres stretch by 1/cos(lat) away from the equator.
    r = radius_m / max(0.05, math.cos(math.radians(lat)))

    async def make() -> dict[str, Any]:
        data = await fetch_json(
            WAYMARKED_URL.format(kind=kind),
            {"bbox": f"{x - r:.0f},{y - r:.0f},{x + r:.0f},{y + r:.0f}", "limit": 8},
        )
        if not isinstance(data, dict) or not isinstance(data.get("results"), list):
            raise UpstreamError("Waymarked Trails sent no route list")
        routes = [
            {
                "name": str(v.get("name") or ""),
                "ref": str(v.get("ref") or ""),
                "group": str(v.get("group") or ""),
                "id": v.get("id"),
            }
            for v in data["results"]
            if isinstance(v, dict)
        ]
        return {
            "kind": kind,
            "routes": routes,
            "text": trails_text(routes, kind),
            "credit": TRAILS_CREDIT,
        }

    out = await _with_fallback(
        key, TRAILS_TTL_S, make, {"kind": kind, "routes": [], "credit": TRAILS_CREDIT}
    )
    if "text" not in out:
        out["text"] = f"route names did not load ({out.get('error', 'no answer')})"
    return out
