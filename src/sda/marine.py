"""Marine weather, tides, nautical charts and vessel traffic density (task B8).

Everything here is keyless and free. Each source is fetched, cached and parsed
on the server; a failure always comes back as a sentence, never as an empty
layer without a reason.

Sources
-------

* Open-Meteo Marine (``marine-api.open-meteo.com/v1/marine``, CC BY 4.0): waves,
  swell, sea surface temperature, ocean currents and sea level. The sea level
  includes tides. Open-Meteo's own page says the data "is not suitable for
  coastal navigation and does not replace your nautical almanac", and that
  accuracy in coastal areas is limited; every answer carries
  ``NOT_FOR_NAVIGATION`` and the card shows it.
* Open-Meteo forecast (``api.open-meteo.com/v1/forecast``, CC BY 4.0): 10 m wind
  and gusts in knots for the ship card's "Weather here".
* NOAA CO-OPS (public domain): tide stations from the metadata API and high
  and low tide predictions from the data API, US waters.
* Canadian Hydrographic Service IWLS API (Open Government Licence, Canada):
  stations and high and low tide predictions, Canadian waters.
* Everywhere else the point forecast's sea level gives model highs and lows,
  labelled as a model and not a tide table.

Chart and density layers are drawn by the browser straight from their tile
and map servers (OpenSeaMap sea marks, NOAA ENC charts as WMS, EMODnet vessel
density as WMS); this module decides where each one has coverage
(``chart_coverage``) so the globe can draw an outline with a sentence instead
of an empty layer. Vantage's own density sample is built from the ships this
server has heard over AISStream (``sda.vesselinfo``) and says so: it is not
global density.

Directions: waves, swell and wind are the direction they come from (Open-Meteo
convention); currents are the direction they flow towards. Positions are
geodetic degrees. Times are UTC.
"""

from __future__ import annotations

import math
import time
from collections.abc import Callable, Sequence
from datetime import UTC, datetime, timedelta
from typing import Any

import httpx

from sda import forecastgrid, hostthrottle, vesselinfo

USER_AGENT = "vantage/0.2 (worldview marine layer)"
TIMEOUT_S = 30.0

# ---------------------------------------------------------------- sources

MARINE_URL = "https://marine-api.open-meteo.com/v1/marine"
MARINE_HOST = "marine-api.open-meteo.com"
WIND_URL = "https://api.open-meteo.com/v1/forecast"
WIND_HOST = "api.open-meteo.com"
COOPS_STATIONS_URL = (
    "https://api.tidesandcurrents.noaa.gov/mdapi/prod/webapi/stations.json?type=tidepredictions"
)
COOPS_DATA_URL = "https://api.tidesandcurrents.noaa.gov/api/prod/datagetter"
COOPS_HOST = "api.tidesandcurrents.noaa.gov"
CHS_STATIONS_URL = "https://api-iwls.dfo-mpo.gc.ca/api/v1/stations?time-series-code=wlp-hilo"
CHS_DATA_URL = "https://api-iwls.dfo-mpo.gc.ca/api/v1/stations/{uuid}/data"
CHS_HOST = "api-iwls.dfo-mpo.gc.ca"

OPENSEAMAP_TILES = "https://tiles.openseamap.org/seamark/{z}/{x}/{y}.png"
ENC_WMS = (
    "https://gis.charttools.noaa.gov/arcgis/rest/services/MCS/NOAAChartDisplay/MapServer/"
    "exts/MaritimeChartService/WMSServer"
)
ENC_LAYERS = ",".join(str(i) for i in range(13))
EMODNET_WMS = "https://ows.emodnet-humanactivities.eu/wms"
#: Annual average over all ship types. 2023 rather than the newest year: EMODnet's
#: own abstract says its AIS provider lost satellite data from June 2024, so the
#: 2024 average is thinner than the years before it.
EMODNET_LAYER = "vesseldensity_allavg"
EMODNET_TIME = "2023-01-01T00:00:00Z"
EMODNET_YEAR = 2023
EMODNET_LEGEND = (
    "https://ows.emodnet-humanactivities.eu/geoserver/emodnet/ows?service=WMS&version=1.3.0"
    "&request=GetLegendGraphic&format=image%2Fpng&width=58&height=213&layer=vesseldensity_allavg"
)

MARINE_CREDIT = "Marine forecast: Open-Meteo.com (CC BY 4.0); Meteo-France MFWAM, ECMWF WAM, " \
    "NOAA GFS Wave, DWD EWAM and GWAM, Copernicus Marine SMOC currents and tides"
WIND_CREDIT = "Wind: Open-Meteo.com forecast (CC BY 4.0)"
COOPS_CREDIT = "Tide predictions: NOAA CO-OPS (public domain)"
CHS_CREDIT = "Tide predictions: Canadian Hydrographic Service, Fisheries and Oceans Canada " \
    "(Open Government Licence - Canada)"
SEAMARK_CREDIT = "Sea marks: OpenSeaMap contributors (CC BY-SA 2.0); data OpenStreetMap " \
    "contributors (ODbL)"
ENC_CREDIT = "Charts: NOAA Office of Coast Survey ENC display service (public domain)"
EMODNET_CREDIT = "Vessel density: EMODnet Human Activities, data originator Cogea Srl, " \
    "AIS from CLS, ORBCOMM and vesseltracker.com (CC BY 4.0)"

NOT_FOR_NAVIGATION = (
    "Not for navigation. These are model forecasts; Open-Meteo says its marine data is not "
    "suitable for coastal navigation and that accuracy near coasts is limited. Use official "
    "charts, tide tables and notices to mariners."
)
TIDE_NOTE = (
    "Predicted from harmonic constants, not measured; wind and pressure can move the real "
    "water level by tens of centimetres."
)
MODEL_TIDE_NOTE = (
    "Model sea level from Open-Meteo (Copernicus SMOC, tides included, relative to mean sea "
    "level), not a station tide table. Accuracy is limited near coasts."
)
OWN_SAMPLE_NOTE = (
    "Vantage's own sample: the ships this server has heard over AISStream in the last "
    "12 hours, one report per ship per 5 minutes. Terrestrial receivers only, so open "
    "ocean and many coasts are missing. This is not global traffic density."
)
OWN_SAMPLE_EMPTY = (
    "Vantage has heard no ships here in the last 12 hours. Its sample only grows while the "
    "AIS layer is on (it needs AISSTREAM_API_KEY), and only near AISStream's receivers."
)
DENSITY_OUTSIDE = (
    "EMODnet vessel density covers European waters only, and this view is outside them, so "
    "its outline is drawn instead. Vantage's own sample covers the rest, from the ships this "
    "server has heard; it is not global density."
)
ENC_OUTSIDE = (
    "NOAA electronic charts cover US waters only, and this view is outside them, so their "
    "outline is drawn instead. OpenSeaMap sea marks still show wherever they are mapped."
)

UNAVAILABLE = "The Open-Meteo marine forecast did not load (no network, or the service is " \
    "down); try again in a minute."
RATE_LIMITED = "Open-Meteo's free allowance is used up for the moment (HTTP 429); the marine " \
    "forecast comes back within the hour."
BUDGET_SPENT = "Today's share of Open-Meteo's free allowance for the marine layer is used; it " \
    "resets at 00:00 UTC. Places already loaded today still work."
NO_SEA = "No sea here: the marine models have no waves, swell or sea temperature at this point " \
    "(it is on land or in water too small for them)."
TIDES_UNAVAILABLE = "{source} did not answer (no network, or the service is down); try again " \
    "in a minute."

# ---------------------------------------------------------------- coverage

#: (west, south, east, north) in degrees, coarse on purpose: these only decide
#: whether a layer is worth asking for and where to draw its outline.
ENC_BOXES: tuple[tuple[float, float, float, float], ...] = (
    (-130.0, 23.0, -64.0, 50.0),   # contiguous US and the Great Lakes
    (-180.0, 50.0, -129.0, 72.0),  # Alaska
    (170.0, 50.0, 180.0, 56.0),    # western Aleutians
    (-162.0, 17.0, -152.0, 24.0),  # Hawaii
    (-68.5, 17.0, -64.0, 19.5),    # Puerto Rico and the US Virgin Islands
    (143.0, 12.0, 147.0, 21.0),    # Guam and the Northern Marianas
    (-172.0, -15.0, -168.0, -10.5),  # American Samoa
)
#: EU waters and neighbours: the Azores and Canaries to the Black Sea, the
#: Mediterranean to the Barents Sea.
EMODNET_BOX: tuple[float, float, float, float] = (-35.0, 24.0, 46.0, 82.0)

# ---------------------------------------------------------------- limits

KN_PER_KMH = 1.0 / 1.852
FORECAST_DAYS = 7
GRID_STEP_HOURS = 3
CACHE_TTL_S = 3600.0
CACHE_MAX = 256
STATIONS_TTL_S = 86400.0
TIDE_TTL_S = 6 * 3600.0
TIDE_HOURS = 72
STATIONS_MAX = 500
ALONG_MAX = 8
#: Open-Meteo counts one call per place asked for. The marine layer may ask for
#: this many places a day, out of the 10,000 free calls the whole app shares.
DAILY_PLACES = 3000
SAMPLE_WINDOW_S = 12 * 3600.0
SAMPLE_MAX_CELLS = 24

_RANGES: dict[str, tuple[float, float]] = {
    "wave_m": (0.0, 40.0),
    "wave_dir": (0.0, 360.0),
    "wave_s": (0.0, 40.0),
    "swell_m": (0.0, 40.0),
    "swell_dir": (0.0, 360.0),
    "swell_s": (0.0, 40.0),
    "sst_c": (-3.0, 40.0),
    "current_kn": (0.0, 15.0),
    "current_dir": (0.0, 360.0),
    "sea_level_m": (-20.0, 20.0),
    "wind_kn": (0.0, 250.0),
    "wind_dir": (0.0, 360.0),
    "gust_kn": (0.0, 300.0),
}

#: Open-Meteo variable -> (our key, multiplier)
POINT_VARS: dict[str, tuple[str, float]] = {
    "wave_height": ("wave_m", 1.0),
    "wave_direction": ("wave_dir", 1.0),
    "wave_period": ("wave_s", 1.0),
    "swell_wave_height": ("swell_m", 1.0),
    "swell_wave_direction": ("swell_dir", 1.0),
    "swell_wave_period": ("swell_s", 1.0),
    "sea_surface_temperature": ("sst_c", 1.0),
    "ocean_current_velocity": ("current_kn", KN_PER_KMH),
    "ocean_current_direction": ("current_dir", 1.0),
    "sea_level_height_msl": ("sea_level_m", 1.0),
}
GRID_VARS: dict[str, tuple[str, float]] = {
    "wave_height": ("wave_m", 1.0),
    "wave_direction": ("wave_dir", 1.0),
    "sea_surface_temperature": ("sst_c", 1.0),
    "ocean_current_velocity": ("current_kn", KN_PER_KMH),
    "ocean_current_direction": ("current_dir", 1.0),
}
WIND_VARS: dict[str, tuple[str, float]] = {
    "wind_speed_10m": ("wind_kn", 1.0),
    "wind_direction_10m": ("wind_dir", 1.0),
    "wind_gusts_10m": ("gust_kn", 1.0),
}


# ---------------------------------------------------------------- small helpers


def _iso(epoch: float) -> str:
    return datetime.fromtimestamp(epoch, tz=UTC).strftime("%Y-%m-%dT%H:%MZ")


def _value(raw: object, key: str, scale: float = 1.0) -> float | None:
    if isinstance(raw, bool) or not isinstance(raw, int | float):
        return None
    v = float(raw) * scale
    lo, hi = _RANGES.get(key, (-math.inf, math.inf))
    if not math.isfinite(v) or not lo <= v <= hi:
        return None
    return round(v, 2)


def _epoch(text: object) -> int | None:
    if not isinstance(text, str):
        return None
    try:
        stamp = datetime.fromisoformat(text.replace("Z", "+00:00").replace(" ", "T"))
    except ValueError:
        return None
    if stamp.tzinfo is None:
        stamp = stamp.replace(tzinfo=UTC)
    return int(stamp.timestamp())


def _num(raw: object) -> float | None:
    if isinstance(raw, bool):
        return None
    if isinstance(raw, int | float):
        v = float(raw)
    elif isinstance(raw, str):
        try:
            v = float(raw)
        except ValueError:
            return None
    else:
        return None
    return v if math.isfinite(v) else None


def parse_hourly(
    block: object, mapping: dict[str, tuple[str, float]]
) -> tuple[list[int], dict[str, list[float | None]]] | None:
    """(hour epochs, {our key: values}) from one Open-Meteo location block.

    A variable the answer leaves out is all None; a list of the wrong length,
    or a bad time, makes the whole block unusable (None).
    """
    if not isinstance(block, dict):
        return None
    hourly = block.get("hourly")
    if not isinstance(hourly, dict):
        return None
    times = hourly.get("time")
    if not isinstance(times, list) or not times:
        return None
    epochs: list[int] = []
    for t in times:
        e = _epoch(t)
        if e is None:
            return None
        epochs.append(e)
    out: dict[str, list[float | None]] = {}
    for var, (key, scale) in mapping.items():
        raw = hourly.get(var)
        if raw is None:
            out[key] = [None] * len(epochs)
            continue
        if not isinstance(raw, list) or len(raw) != len(epochs):
            return None
        out[key] = [_value(v, key, scale) for v in raw]
    return epochs, out


def _has_sea(series: dict[str, list[float | None]]) -> bool:
    return any(
        v is not None for k in ("wave_m", "swell_m", "sst_c") for v in series.get(k, [])
    )


def sea_level_extremes(
    epochs: Sequence[int], levels: Sequence[float | None]
) -> list[dict[str, Any]]:
    """Model highs and lows from an hourly sea-level series.

    A high is an hour above the one before and not below the one after (a low
    the mirror image). A parabola through the three hours places the turn
    between them, which keeps hourly sampling from rounding every tide to the
    hour.
    """
    out: list[dict[str, Any]] = []
    for i in range(1, len(levels) - 1):
        a, b, c = levels[i - 1], levels[i], levels[i + 1]
        if a is None or b is None or c is None:
            continue
        if b > a and b >= c:
            kind = "H"
        elif b < a and b <= c:
            kind = "L"
        else:
            continue
        denom = a - 2.0 * b + c
        off = 0.0 if denom == 0 else max(-0.5, min(0.5, 0.5 * (a - c) / denom))
        height = b - 0.25 * (a - c) * off
        step = epochs[i + 1] - epochs[i]
        out.append({"t": _iso(epochs[i] + off * step), "h_m": round(height, 2), "type": kind})
    return out


# ---------------------------------------------------------------- Open-Meteo


def marine_url(points: Sequence[tuple[float, float]], variables: Sequence[str]) -> str:
    lats = ",".join(f"{lat:g}" for lat, _ in points)
    lons = ",".join(f"{lon:g}" for _, lon in points)
    return (
        f"{MARINE_URL}?latitude={lats}&longitude={lons}&hourly={','.join(variables)}"
        f"&forecast_days={FORECAST_DAYS}&timezone=GMT&cell_selection=sea"
    )


def wind_url(points: Sequence[tuple[float, float]]) -> str:
    lats = ",".join(f"{lat:g}" for lat, _ in points)
    lons = ",".join(f"{lon:g}" for _, lon in points)
    return (
        f"{WIND_URL}?latitude={lats}&longitude={lons}&hourly={','.join(WIND_VARS)}"
        f"&wind_speed_unit=kn&forecast_days={FORECAST_DAYS}&timezone=GMT"
    )


async def fetch_json(url: str, host: str) -> tuple[int, object]:
    """(HTTP status, parsed JSON or None). Status 0 means no answer at all."""
    await hostthrottle.wait_turn(host)
    try:
        async with httpx.AsyncClient(
            timeout=TIMEOUT_S, headers={"User-Agent": USER_AGENT}, follow_redirects=True
        ) as client:
            resp = await client.get(url)
    except httpx.HTTPError:
        return 0, None
    try:
        body = resp.json()
    except ValueError:
        body = None
    return resp.status_code, body


#: The fetcher every function here uses; tests swap it for a table.
Fetcher = Callable[[str, str], Any]
_fetch: list[Fetcher] = [fetch_json]


def set_fetcher(fn: Fetcher | None) -> None:
    """Swap the HTTP fetcher (tests); None restores the real one."""
    _fetch[0] = fn or fetch_json


async def _get(url: str, host: str) -> tuple[int, object]:
    result = _fetch[0](url, host)
    if hasattr(result, "__await__"):
        result = await result
    status, body = result
    return int(status), body


_cache: dict[Any, tuple[float, Any]] = {}
_budget: dict[str, int] = {"day": 0, "used": 0}


def clear_cache() -> None:
    """Forget every cached answer and today's allowance (tests)."""
    _cache.clear()
    _budget["day"] = 0
    _budget["used"] = 0


def _cached(key: Any, ttl: float) -> Any:
    hit = _cache.get(key)
    if hit is not None and time.monotonic() - hit[0] < ttl:
        return hit[1]
    return None


def _store(key: Any, value: Any) -> None:
    if len(_cache) >= CACHE_MAX:
        _cache.pop(next(iter(_cache)))
    _cache[key] = (time.monotonic(), value)


def _spend(places: int) -> bool:
    """Count ``places`` Open-Meteo calls against today's share; False when spent."""
    day = int(time.time() // 86400)
    if _budget["day"] != day:
        _budget["day"] = day
        _budget["used"] = 0
    if _budget["used"] + places > DAILY_PLACES:
        return False
    _budget["used"] += places
    return True


def _om_error(status: int) -> str:
    return RATE_LIMITED if status == 429 else UNAVAILABLE


def _blocks(data: object, n: int) -> list[object] | None:
    blocks = data if isinstance(data, list) else [data]
    return blocks if len(blocks) == n else None


def parse_marine_point(marine: object, wind: object = None) -> dict[str, Any] | None:
    """One place's hourly marine series, with wind merged in by hour when given.

    Returns ``{"times", "series", "sea", "model_cell", "tide_extremes"}`` or
    None when the marine answer is unusable. Wind that does not parse leaves
    the wind keys None; it never sinks the marine answer.
    """
    parsed = parse_hourly(marine, POINT_VARS)
    if parsed is None:
        return None
    epochs, series = parsed
    for key, _ in WIND_VARS.values():
        series[key] = [None] * len(epochs)
    wind_ok = False
    w = parse_hourly(wind, WIND_VARS) if wind is not None else None
    if w is not None:
        index = {e: i for i, e in enumerate(w[0])}
        for key, values in w[1].items():
            series[key] = [
                values[index[e]] if e in index else None for e in epochs
            ]
        wind_ok = True
    cell = None
    if isinstance(marine, dict):
        mlat, mlon = _num(marine.get("latitude")), _num(marine.get("longitude"))
        if mlat is not None and mlon is not None:
            cell = {"lat": round(mlat, 4), "lon": round(mlon, 4)}
    return {
        "times": [_iso(e) for e in epochs],
        "series": series,
        "sea": _has_sea(series),
        "wind": wind_ok,
        "model_cell": cell,
        "tide_extremes": sea_level_extremes(epochs, series["sea_level_m"]),
    }


def _base(extra: dict[str, Any] | None = None) -> dict[str, Any]:
    out: dict[str, Any] = {
        "not_for_navigation": NOT_FOR_NAVIGATION,
        "credit": [MARINE_CREDIT, WIND_CREDIT],
        "error": None,
    }
    if extra:
        out.update(extra)
    return out


async def marine_point(lat: float, lon: float) -> dict[str, Any]:
    """Seven days of hourly waves, swell, SST, current, sea level and wind at a place."""
    lat_r, lon_r = round(lat, 2), round(forecastgrid.wrap_lon(lon), 2)
    out = _base({"lat": lat_r, "lon": lon_r, "times": [], "series": {},
                 "tide_extremes": [], "tide_note": MODEL_TIDE_NOTE})
    key = ("point", lat_r, lon_r)
    hit = _cached(key, CACHE_TTL_S)
    if hit is not None:
        out.update(hit)
        return out
    if not _spend(2):
        out["error"] = BUDGET_SPENT
        return out
    pts = [(lat_r, lon_r)]
    status, marine = await _get(marine_url(pts, list(POINT_VARS)), MARINE_HOST)
    if status != 200 or marine is None:
        out["error"] = _om_error(status)
        return out
    _ws, wind = await _get(wind_url(pts), WIND_HOST)
    parsed = parse_marine_point(marine, wind if _ws == 200 else None)
    if parsed is None:
        out["error"] = UNAVAILABLE
        return out
    if not parsed["sea"]:
        parsed["message"] = NO_SEA
    parsed["fetched"] = _iso(time.time())
    _store(key, parsed)
    out.update(parsed)
    return out


def nearest_index(epochs: Sequence[int], when: float, slack_s: float = 5400.0) -> int | None:
    """Index of the hour nearest ``when``, or None when it is off the series."""
    if not epochs:
        return None
    best = min(range(len(epochs)), key=lambda i: abs(epochs[i] - when))
    return best if abs(epochs[best] - when) <= slack_s else None


def pick_along(
    marine: object, wind: object, points: Sequence[tuple[float, float, float]]
) -> list[dict[str, Any]] | None:
    """For each (lat, lon, epoch) the values at the hour nearest its time."""
    mblocks = _blocks(marine, len(points))
    if mblocks is None:
        return None
    wblocks = _blocks(wind, len(points)) if wind is not None else None
    rows: list[dict[str, Any]] = []
    for i, (lat, lon, when) in enumerate(points):
        parsed = parse_marine_point(mblocks[i], wblocks[i] if wblocks else None)
        if parsed is None:
            return None
        epochs = [_epoch(t) or 0 for t in parsed["times"]]
        at = nearest_index(epochs, when)
        row: dict[str, Any] = {"lat": lat, "lon": lon, "t": _iso(when), "sea": parsed["sea"]}
        for key, values in parsed["series"].items():
            if key == "sea_level_m":
                continue
            row[key] = values[at] if at is not None else None
        if at is None:
            row["note"] = "Beyond the 7-day forecast."
        rows.append(row)
    return rows


async def marine_along(points: Sequence[tuple[float, float, float]]) -> dict[str, Any]:
    """Wind, waves and swell at several places, each at its own time (a ship's track)."""
    pts = [(round(lat, 2), round(forecastgrid.wrap_lon(lon), 2), float(t))
           for lat, lon, t in points[:ALONG_MAX]]
    out = _base({"points": []})
    if not pts:
        return out
    key = ("along", tuple((a, b, int(t // 3600)) for a, b, t in pts))
    hit = _cached(key, CACHE_TTL_S)
    if hit is not None:
        out["points"] = hit
        return out
    if not _spend(2 * len(pts)):
        out["error"] = BUDGET_SPENT
        return out
    places = [(a, b) for a, b, _ in pts]
    status, marine = await _get(
        marine_url(places, ["wave_height", "wave_direction", "wave_period", "swell_wave_height",
                            "swell_wave_direction", "swell_wave_period",
                            "sea_surface_temperature", "ocean_current_velocity",
                            "ocean_current_direction"]),
        MARINE_HOST)
    if status != 200 or marine is None:
        out["error"] = _om_error(status)
        return out
    ws, wind = await _get(wind_url(places), WIND_HOST)
    rows = pick_along(marine, wind if ws == 200 else None, pts)
    if rows is None:
        out["error"] = UNAVAILABLE
        return out
    _store(key, rows)
    out["points"] = rows
    return out


# ---------------------------------------------------------------- grid


def parse_marine_grid(
    data: object, points: Sequence[tuple[float, float]]
) -> dict[str, Any] | None:
    """A multi-location marine answer cut to 3-hour steps.

    Points with no sea at all (land cells) are dropped and counted in
    ``land``. Each kept point has ``h`` (wave height m), ``hd`` (wave from,
    deg), ``sst`` (C), ``cur`` (current kn) and ``cd`` (current towards, deg).
    """
    blocks = _blocks(data, len(points))
    if blocks is None:
        return None
    times: list[int] | None = None
    rows: list[dict[str, Any]] = []
    land = 0
    short = {"wave_m": "h", "wave_dir": "hd", "sst_c": "sst", "current_kn": "cur",
             "current_dir": "cd"}
    for (lat, lon), block in zip(points, blocks, strict=True):
        parsed = parse_hourly(block, GRID_VARS)
        if parsed is None:
            return None
        epochs, series = parsed
        keep = [i for i, e in enumerate(epochs) if e % (GRID_STEP_HOURS * 3600) == 0]
        steps = [epochs[i] for i in keep]
        if times is None:
            times = steps
        elif steps != times:
            return None
        if not _has_sea(series):
            land += 1
            continue
        row: dict[str, Any] = {"lat": lat, "lon": lon}
        for key, name in short.items():
            row[name] = [series[key][i] for i in keep]
        rows.append(row)
    if not times:
        return None
    return {"times": [_iso(e) for e in times], "points": rows, "land": land}


async def marine_grid(south: float, west: float, north: float, east: float) -> dict[str, Any]:
    """Waves, SST and currents at 3-hour steps for 7 days on the forecast grid over a view."""
    grid = forecastgrid.grid_for_view(south, west, north, east)
    points = grid.points()
    out = _base({"times": [], "points": [], "land": 0, "step_deg": grid.step,
                 "cols": grid.cols, "rows": grid.rows, "box": grid.box(),
                 "step_hours": GRID_STEP_HOURS})
    out["credit"] = [MARINE_CREDIT]
    key = ("grid", grid.key)
    hit = _cached(key, CACHE_TTL_S)
    if hit is not None:
        out.update(hit)
        return out
    if not _spend(len(points)):
        out["error"] = BUDGET_SPENT
        return out
    status, data = await _get(marine_url(points, list(GRID_VARS)), MARINE_HOST)
    parsed = parse_marine_grid(data, points) if status == 200 and data is not None else None
    if parsed is None:
        out["error"] = _om_error(status) if status != 200 else UNAVAILABLE
        return out
    if not parsed["points"]:
        parsed["message"] = "No sea in this view: every grid cell is on land."
    parsed["fetched"] = _iso(time.time())
    _store(key, parsed)
    out.update(parsed)
    return out


# ---------------------------------------------------------------- tides


def parse_coops_stations(data: object) -> list[dict[str, Any]]:
    """CO-OPS tide-prediction stations: id, name, state, position and kind."""
    raw = data.get("stations") if isinstance(data, dict) else None
    out: list[dict[str, Any]] = []
    for s in raw if isinstance(raw, list) else []:
        if not isinstance(s, dict):
            continue
        sid = str(s.get("id") or "").strip()
        lat, lon = _num(s.get("lat")), _num(s.get("lng"))
        if not sid.isdigit() or lat is None or lon is None:
            continue
        name = str(s.get("name") or sid).strip()
        state = str(s.get("state") or "").strip()
        out.append({
            "id": sid,
            "name": name + (", " + state if state else ""),
            "lat": round(lat, 4),
            "lon": round(lon, 4),
            "source": "NOAA CO-OPS",
            "kind": "harmonic" if s.get("type") == "R" else "subordinate",
        })
    return out


def parse_chs_stations(data: object) -> list[dict[str, Any]]:
    """CHS stations that publish high and low tide predictions."""
    out: list[dict[str, Any]] = []
    for s in data if isinstance(data, list) else []:
        if not isinstance(s, dict):
            continue
        series = s.get("timeSeries")
        codes = {t.get("code") for t in series if isinstance(t, dict)} \
            if isinstance(series, list) else set()
        if "wlp-hilo" not in codes:
            continue
        code = str(s.get("code") or "").strip()
        uuid = str(s.get("id") or "").strip()
        lat, lon = _num(s.get("latitude")), _num(s.get("longitude"))
        if not code.isdigit() or not uuid.isalnum() or lat is None or lon is None:
            continue
        out.append({
            "id": "chs-" + code,
            "uuid": uuid,
            "name": str(s.get("officialName") or code).strip(),
            "lat": round(lat, 4),
            "lon": round(lon, 4),
            "source": "CHS",
            "kind": "harmonic",
        })
    return out


def parse_coops_hilo(data: object) -> tuple[list[dict[str, Any]], str | None]:
    """(events, error sentence) from a CO-OPS ``interval=hilo`` answer."""
    if isinstance(data, dict) and isinstance(data.get("error"), dict):
        msg = str(data["error"].get("message") or "").strip()
        reason = msg or "no reason given"
        return [], f"NOAA CO-OPS has no predictions for this station: {reason}."
    preds = data.get("predictions") if isinstance(data, dict) else None
    events: list[dict[str, Any]] = []
    for p in preds if isinstance(preds, list) else []:
        if not isinstance(p, dict):
            continue
        e = _epoch(p.get("t"))
        h = _num(p.get("v"))
        kind = str(p.get("type") or "").upper()[:1]
        if e is None or h is None or kind not in ("H", "L"):
            continue
        events.append({"t": _iso(e), "h_m": round(h, 2), "type": kind})
    if not events:
        return [], "NOAA CO-OPS returned no high or low tides for this station."
    return events, None


def parse_chs_hilo(data: object) -> tuple[list[dict[str, Any]], str | None]:
    """(events, error sentence) from CHS ``wlp-hilo`` data.

    CHS lists the turning points without saying which is high: each is
    compared with its neighbours (with one neighbour at either end).
    """
    pts: list[tuple[int, float]] = []
    for p in data if isinstance(data, list) else []:
        if not isinstance(p, dict):
            continue
        e, h = _epoch(p.get("eventDate")), _num(p.get("value"))
        if e is not None and h is not None:
            pts.append((e, h))
    pts.sort()
    events: list[dict[str, Any]] = []
    for i, (e, h) in enumerate(pts):
        nbrs = [pts[j][1] for j in (i - 1, i + 1) if 0 <= j < len(pts)]
        if not nbrs:
            continue
        kind = "H" if all(h > n for n in nbrs) else "L" if all(h < n for n in nbrs) else ""
        if kind:
            events.append({"t": _iso(e), "h_m": round(h, 2), "type": kind})
    if not events:
        return [], "The Canadian Hydrographic Service returned no high or low tides for this " \
            "station."
    return events, None


async def _stations(source: str) -> tuple[list[dict[str, Any]], str | None]:
    key = ("stations", source)
    hit = _cached(key, STATIONS_TTL_S)
    if hit is not None:
        return hit, None
    if source == "noaa":
        status, data = await _get(COOPS_STATIONS_URL, COOPS_HOST)
        rows = parse_coops_stations(data) if status == 200 else []
        name = "NOAA CO-OPS"
    else:
        status, data = await _get(CHS_STATIONS_URL, CHS_HOST)
        rows = parse_chs_stations(data) if status == 200 else []
        name = "The Canadian Hydrographic Service"
    if not rows:
        return [], TIDES_UNAVAILABLE.format(source=name)
    _store(key, rows)
    return rows, None


def in_box(lat: float, lon: float, south: float, west: float, north: float, east: float) -> bool:
    if not south <= lat <= north:
        return False
    if west <= east:
        return west <= lon <= east
    return lon >= west or lon <= east


async def tide_stations(south: float, west: float, north: float, east: float) -> dict[str, Any]:
    """US (CO-OPS) and Canadian (CHS) tide stations in a view."""
    found: list[dict[str, Any]] = []
    errors: list[str] = []
    for source in ("noaa", "chs"):
        rows, err = await _stations(source)
        if err:
            errors.append(err)
        found.extend(r for r in rows if in_box(r["lat"], r["lon"], south, west, north, east))
    found.sort(key=lambda r: (r["source"], r["name"]))
    truncated = len(found) > STATIONS_MAX
    stations = [{k: v for k, v in r.items() if k != "uuid"} for r in found[:STATIONS_MAX]]
    return {
        "stations": stations,
        "count": len(stations),
        "truncated": truncated,
        "error": " ".join(errors) or None,
        "note": "Station tide tables exist for US and Canadian waters. Elsewhere, click the sea "
                "for the model's highs and lows.",
        "credit": [COOPS_CREDIT, CHS_CREDIT],
    }


def coops_url(station: str, start: datetime) -> str:
    return (
        f"{COOPS_DATA_URL}?product=predictions&station={station}"
        f"&begin_date={start:%Y%m%d}&range={TIDE_HOURS}&datum=MLLW&interval=hilo"
        "&units=metric&time_zone=gmt&format=json&application=vantage"
    )


def chs_url(uuid: str, start: datetime) -> str:
    end = start + timedelta(hours=TIDE_HOURS)
    return (
        CHS_DATA_URL.format(uuid=uuid)
        + f"?time-series-code=wlp-hilo&from={start:%Y-%m-%dT%H:%M:%SZ}"
        + f"&to={end:%Y-%m-%dT%H:%M:%SZ}"
    )


def next_event(events: Sequence[dict[str, Any]], now: float) -> dict[str, Any] | None:
    for ev in events:
        e = _epoch(ev.get("t"))
        if e is not None and e >= now:
            return dict(ev)
    return None


async def tide_table(station: str, now: float | None = None) -> dict[str, Any]:
    """High and low tides for three days from 00:00 UTC today at one station.

    ``station`` is a CO-OPS id (seven digits) or ``chs-`` and a CHS code.
    Raises KeyError for an id that is neither.
    """
    now = time.time() if now is None else now
    start = datetime.fromtimestamp(now, tz=UTC).replace(hour=0, minute=0, second=0,
                                                        microsecond=0)
    sid = station.strip().lower()
    out: dict[str, Any] = {"station": sid, "events": [], "next": None, "note": TIDE_NOTE,
                           "error": None}
    if sid.isdigit() and len(sid) == 7:
        rows, err = await _stations("noaa")
        meta = next((r for r in rows if r["id"] == sid), None)
        out.update({"source": "NOAA CO-OPS", "datum": "MLLW (mean lower low water)",
                    "credit": COOPS_CREDIT})
        url, host, parse = coops_url(sid, start), COOPS_HOST, parse_coops_hilo
    elif sid.startswith("chs-") and sid[4:].isdigit():
        rows, err = await _stations("chs")
        meta = next((r for r in rows if r["id"] == sid), None)
        out.update({"source": "CHS", "datum": "chart datum", "credit": CHS_CREDIT})
        if meta is None:
            out["error"] = err or "No Canadian tide station with that code."
            return out
        url, host, parse = chs_url(meta["uuid"], start), CHS_HOST, parse_chs_hilo
    else:
        raise KeyError(station)
    if meta is not None:
        out.update({"name": meta["name"], "lat": meta["lat"], "lon": meta["lon"],
                    "kind": meta["kind"]})
    key = ("tide", sid, start.date().isoformat())
    hit = _cached(key, TIDE_TTL_S)
    if hit is None:
        status, data = await _get(url, host)
        if status == 0 or status >= 500:
            out["error"] = TIDES_UNAVAILABLE.format(source=out["source"])
            return out
        events, perr = parse(data)
        if perr:
            out["error"] = perr
            return out
        hit = events
        _store(key, events)
    out["events"] = hit
    out["next"] = next_event(hit, now)
    return out


# ---------------------------------------------------------------- charts and density


def _overlaps(view: tuple[float, float, float, float],
              box: tuple[float, float, float, float]) -> bool:
    """Whether a view (west, south, east, north; west > east crosses 180) meets a box."""
    w, s, e, n = view
    bw, bs, be, bn = box
    if n < bs or s > bn:
        return False
    spans = [(w, e)] if w <= e else [(w, 180.0), (-180.0, e)]
    return any(a <= be and b >= bw for a, b in spans)


def chart_coverage(south: float, west: float, north: float, east: float) -> dict[str, Any]:
    """Which chart and density layers have data in a view, with outlines and sentences."""
    view = (west, south, east, north)
    enc_in = any(_overlaps(view, b) for b in ENC_BOXES)
    density_in = _overlaps(view, EMODNET_BOX)
    return {
        "seamarks": {"in": True, "tiles": OPENSEAMAP_TILES, "credit": SEAMARK_CREDIT,
                     "sentence": None},
        "enc": {"in": enc_in, "wms": ENC_WMS, "layers": ENC_LAYERS,
                "boxes": [list(b) for b in ENC_BOXES], "credit": ENC_CREDIT,
                "sentence": None if enc_in else ENC_OUTSIDE},
        "density": {"in": density_in, "wms": EMODNET_WMS, "layer": EMODNET_LAYER,
                    "time": EMODNET_TIME, "year": EMODNET_YEAR, "legend": EMODNET_LEGEND,
                    "unit": "hours per square kilometre per month, all ship types",
                    "box": list(EMODNET_BOX), "credit": EMODNET_CREDIT,
                    "sentence": None if density_in else DENSITY_OUTSIDE},
        "not_for_navigation": NOT_FOR_NAVIGATION,
    }


def _sample_step(span_lat: float, span_lon: float) -> float:
    for step in forecastgrid.STEP_LADDER:
        if span_lat / step <= SAMPLE_MAX_CELLS and span_lon / step <= SAMPLE_MAX_CELLS:
            return step
    return forecastgrid.STEP_LADDER[-1]


def sample_density(
    south: float, west: float, north: float, east: float,
    now: float | None = None,
    tracks: dict[str, list[dict[str, Any]]] | None = None,
) -> dict[str, Any]:
    """Vantage's own density sample: ship reports per cell in the last 12 hours.

    ``tracks`` (mmsi -> positions) is for tests; by default the positions come
    from ``sda.vesselinfo``, the ships this server has heard over AISStream.
    """
    now = vesselinfo.utc_now() if now is None else now
    if tracks is None:
        tracks = {m: vesselinfo.positions(m, now - SAMPLE_WINDOW_S, now)[0]
                  for m in vesselinfo.tracked_mmsis()}
    span_lon = forecastgrid.lon_span(west, east)
    step = _sample_step(north - south, span_lon)
    counts: dict[tuple[int, int], int] = {}
    ships: dict[tuple[int, int], set[str]] = {}
    seen: set[str] = set()
    reports = 0
    for mmsi, pts in tracks.items():
        for p in pts:
            t, lat, lon = p.get("t"), p.get("lat"), p.get("lon")
            if not isinstance(t, int | float) or t < now - SAMPLE_WINDOW_S:
                continue
            if not isinstance(lat, int | float) or not isinstance(lon, int | float):
                continue
            if not in_box(lat, lon, south, west, north, east):
                continue
            cell = (math.floor(lat / step), math.floor(lon / step))
            counts[cell] = counts.get(cell, 0) + 1
            ships.setdefault(cell, set()).add(mmsi)
            seen.add(mmsi)
            reports += 1
    cells = []
    for (r, c), n in sorted(counts.items(), key=lambda kv: -kv[1]):
        cells.append({
            "south": round(r * step, 4), "west": round(c * step, 4),
            "north": round((r + 1) * step, 4), "east": round((c + 1) * step, 4),
            "reports": n, "ships": len(ships[(r, c)]),
            "ship_hours": round(n * vesselinfo.HISTORY_STEP_S / 3600.0, 1),
        })
    return {
        "cells": cells,
        "step_deg": step,
        "ships": len(seen),
        "reports": reports,
        "window_hours": SAMPLE_WINDOW_S / 3600.0,
        "label": "Vantage's own sample, not global density",
        "note": OWN_SAMPLE_NOTE,
        "message": None if cells else OWN_SAMPLE_EMPTY,
    }


__all__ = [
    "DENSITY_OUTSIDE", "ENC_OUTSIDE", "NOT_FOR_NAVIGATION", "OWN_SAMPLE_NOTE",
    "chart_coverage", "clear_cache", "marine_along", "marine_grid", "marine_point",
    "parse_chs_hilo", "parse_chs_stations", "parse_coops_hilo", "parse_coops_stations",
    "parse_hourly", "parse_marine_grid", "parse_marine_point", "pick_along",
    "sample_density", "sea_level_extremes", "set_fetcher", "tide_stations", "tide_table",
]
