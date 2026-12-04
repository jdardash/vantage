"""Air quality over the globe's view, from Open-Meteo's keyless air-quality API.

The view box is cut into a 12 by 8 grid and every cell centre is asked for in
one request (Open-Meteo takes comma-separated coordinates), so one camera stop
costs one call. Values are the current hour of the CAMS model (Copernicus
Atmosphere Monitoring Service): the US AQI, PM2.5, PM10 and ozone. CAMS runs at
about 0.1 degree over Europe and 0.4 degree elsewhere, so neighbouring cells of a
city view can share one model value.

Pollen rides in the same request: CAMS's European pollen forecast for alder,
birch, grass, mugwort, olive and ragweed, in grains per cubic metre. It covers
Europe only (Open-Meteo answers null elsewhere, shown as "no data"), and each
species is in the air only in its season, so zero is the usual winter value.
The bands in ``pollen_band`` are one general scale for every species; how much
pollen sets off symptoms differs by species and by person.

Boxes are grown outward to a 0.05 degree grid and each rounded box is cached for
30 minutes. A failed answer is never cached and comes back as a sentence.
"""

from __future__ import annotations

import math
import time
from collections.abc import Mapping, Sequence
from typing import Any

import httpx

from sda import hostthrottle

AQ_URL = "https://air-quality-api.open-meteo.com/v1/air-quality"
AQ_HOST = "air-quality-api.open-meteo.com"
USER_AGENT = "vantage/0.2 (worldview air quality)"

GRID_COLS = 12
GRID_ROWS = 8
ROUND_DEG = 0.05
CACHE_TTL_S = 30 * 60.0
CACHE_MAX = 128

ATTRIBUTION = (
    "Air quality: Open-Meteo (CC BY 4.0) from CAMS, the Copernicus Atmosphere Monitoring Service"
)
UNAVAILABLE = (
    "Air quality did not load (the free Open-Meteo server is busy or offline); "
    "move the map to try again."
)
RATE_LIMITED = (
    "Open-Meteo's free air-quality allowance is used up for now; try again in an hour."
)

# Upper edge of each US EPA band, inclusive.
BANDS: tuple[tuple[float, str], ...] = (
    (50, "Good"),
    (100, "Moderate"),
    (150, "Unhealthy for sensitive groups"),
    (200, "Unhealthy"),
    (300, "Very unhealthy"),
)
HAZARDOUS = "Hazardous"
NO_DATA = "No data"

_FIELDS = ("us_aqi", "pm2_5", "pm10", "ozone")

#: Pollen species in Open-Meteo's field order (CAMS European pollen forecast).
POLLEN_SPECIES = ("alder", "birch", "grass", "mugwort", "olive", "ragweed")
_POLLEN_FIELDS = tuple(f"{s}_pollen" for s in POLLEN_SPECIES)
#: Lower edge of each pollen band, grains per cubic metre; below 1 is "None".
POLLEN_BANDS: tuple[tuple[float, str], ...] = (
    (1, "Low"),
    (10, "Moderate"),
    (50, "High"),
    (200, "Very high"),
)
POLLEN_NONE = "None"
POLLEN_COVERAGE = (
    "Pollen: CAMS European forecast (Europe only), via Open-Meteo; outside Europe it is no data"
)

# rounded box -> (monotonic time, answer)
_cache: dict[tuple[float, float, float, float], tuple[float, dict[str, Any]]] = {}


def clear_cache() -> None:
    """Forget every cached box (tests)."""
    _cache.clear()


def aqi_band(us_aqi: float | None) -> str:
    """The US EPA band name for an AQI value; "No data" for a missing one."""
    if us_aqi is None or not math.isfinite(us_aqi) or us_aqi < 0:
        return NO_DATA
    for top, name in BANDS:
        if us_aqi <= top:
            return name
    return HAZARDOUS


def pollen_band(grains: float | None) -> str:
    """The band name for a pollen count (grains per cubic metre); "No data" when missing."""
    if grains is None or not math.isfinite(grains) or grains < 0:
        return NO_DATA
    name = POLLEN_NONE
    for low, band in POLLEN_BANDS:
        if grains >= low:
            name = band
    return name


# ---------------------------------------------------------------- grid


def lon_span(west: float, east: float) -> float:
    """Degrees of longitude from west to east, across the antimeridian if east < west."""
    return east - west if east >= west else east + 360.0 - west


def _wrap(lon: float) -> float:
    out = (lon + 180.0) % 360.0 - 180.0
    return 180.0 if out == -180.0 and lon > 0 else out


def rounded_box(
    south: float, west: float, north: float, east: float
) -> tuple[float, float, float, float]:
    """The box grown outward to the 0.05 degree grid: the cache key."""

    def down(x: float) -> float:
        return round(math.floor(x / ROUND_DEG + 1e-6) * ROUND_DEG, 2)

    def up(x: float) -> float:
        return round(math.ceil(x / ROUND_DEG - 1e-6) * ROUND_DEG, 2)

    return (max(-90.0, down(south)), max(-180.0, down(west)),
            min(90.0, up(north)), min(180.0, up(east)))


def grid_points(
    south: float, west: float, north: float, east: float,
    cols: int = GRID_COLS, rows: int = GRID_ROWS,
) -> list[tuple[float, float]]:
    """Cell centres (lat, lon), south row first, west to east, across 180 when east < west."""
    span = lon_span(west, east)
    dlat = (north - south) / rows
    dlon = span / cols
    out: list[tuple[float, float]] = []
    for r in range(rows):
        lat = round(south + dlat * (r + 0.5), 4)
        for c in range(cols):
            out.append((lat, round(_wrap(west + dlon * (c + 0.5)), 4)))
    return out


# ---------------------------------------------------------------- parsing


def _number(raw: Any) -> float | None:
    if isinstance(raw, bool) or raw is None:
        return None
    try:
        value = float(raw)
    except (TypeError, ValueError):
        return None
    return value if math.isfinite(value) and value >= 0 else None


def _time(item: Mapping[str, Any], current: Mapping[str, Any]) -> str | None:
    raw = current.get("time")
    if not isinstance(raw, str) or not raw:
        return None
    if item.get("utc_offset_seconds") == 0 and not raw.endswith("Z") and "+" not in raw:
        return raw + "Z"
    return raw


def parse_air_quality(
    data: Any, points: Sequence[tuple[float, float]] | None = None
) -> list[dict[str, Any]]:
    """One row per location.

    Each row is ``{"lat", "lon", "us_aqi", "pm2_5", "pm10", "ozone", "time", "band",
    "pollen"}``; ``pollen`` maps each species in ``POLLEN_SPECIES`` to grains per
    cubic metre, None where CAMS has no value (everywhere outside Europe).

    ``data`` is Open-Meteo's answer: a list for several coordinates, one object
    for a single one. With ``points`` (the coordinates asked for, in order) each
    row is placed on the grid point asked for rather than the model cell centre
    Open-Meteo snaps to. Pollutants are micrograms per cubic metre; a missing
    or negative value is None.
    """
    items = data if isinstance(data, list) else [data] if isinstance(data, Mapping) else []
    use_points = points is not None and len(points) == len(items)
    rows: list[dict[str, Any]] = []
    for i, item in enumerate(items):
        if not isinstance(item, Mapping):
            continue
        current = item.get("current")
        current = current if isinstance(current, Mapping) else {}
        if use_points and points is not None:
            lat, lon = points[i]
        else:
            try:
                lat, lon = float(item["latitude"]), float(item["longitude"])
            except (KeyError, TypeError, ValueError):
                continue
            if not (math.isfinite(lat) and math.isfinite(lon)):
                continue
        values = {k: _number(current.get(k)) for k in _FIELDS}
        pollen = {s: _number(current.get(f)) for s, f in zip(POLLEN_SPECIES, _POLLEN_FIELDS,
                                                               strict=True)}
        aqi = values["us_aqi"]
        rows.append({
            "lat": round(lat, 4),
            "lon": round(lon, 4),
            "us_aqi": round(aqi) if aqi is not None else None,
            "pm2_5": values["pm2_5"],
            "pm10": values["pm10"],
            "ozone": values["ozone"],
            "time": _time(item, current),
            "band": aqi_band(aqi),
            "pollen": pollen,
        })
    return rows


# ---------------------------------------------------------------- fetching


def request_params(points: Sequence[tuple[float, float]]) -> dict[str, str]:
    return {
        "latitude": ",".join(f"{lat:.4f}" for lat, _ in points),
        "longitude": ",".join(f"{lon:.4f}" for _, lon in points),
        "current": ",".join(_FIELDS + _POLLEN_FIELDS),
        "timezone": "GMT",
    }


async def fetch_open_meteo(params: Mapping[str, str]) -> tuple[Any, str | None]:
    """(answer, None) on success, else (None, a sentence for the user)."""
    await hostthrottle.wait_turn(AQ_HOST)
    try:
        async with httpx.AsyncClient(timeout=20.0, headers={"User-Agent": USER_AGENT}) as client:
            resp = await client.get(AQ_URL, params=dict(params))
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
    if isinstance(data, Mapping) and data.get("error"):
        return None, UNAVAILABLE
    return data, None


async def lookup(south: float, west: float, north: float, east: float) -> dict[str, Any]:
    """Air quality on the grid over a box already checked by the route."""
    box = rounded_box(south, west, north, east)
    now = time.monotonic()
    hit = _cache.get(box)
    if hit is not None and now - hit[0] < CACHE_TTL_S:
        return hit[1]
    points = grid_points(*box)
    s, w, n, e = box
    out: dict[str, Any] = {
        "box": {"south": s, "west": w, "north": n, "east": e},
        "cols": GRID_COLS,
        "rows": GRID_ROWS,
        "cell_deg": [round((n - s) / GRID_ROWS, 5), round(lon_span(w, e) / GRID_COLS, 5)],
        "attribution": ATTRIBUTION,
        "pollen_species": list(POLLEN_SPECIES),
        "pollen_note": POLLEN_COVERAGE,
    }
    data, error = await fetch_open_meteo(request_params(points))
    if error is not None:
        out.update({"points": [], "count": 0, "error": error})
        return out
    rows = parse_air_quality(data, points)
    times = sorted({r["time"] for r in rows if r["time"]})
    out.update({"points": rows, "count": len(rows), "time": times[-1] if times else None})
    if len(_cache) >= CACHE_MAX:
        _cache.pop(next(iter(_cache)))
    _cache[box] = (now, out)
    return out
