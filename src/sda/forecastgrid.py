"""Forecast layers on a grid over the globe's view: 16 days, hourly, any common variable.

Google Earth's free web app has a 15-day weather overlay and Windy and Ventusky
sell hourly steps, model choice and wind aloft; this is the same from a keyless
source. The Open-Meteo forecast API (``api.open-meteo.com/v1/forecast``, CC BY
4.0, free for non-commercial use) takes comma-separated latitude and longitude
lists, so a whole grid is one HTTP call.

Grid
----

At most 24 columns by 16 rows (384 points; a 384-point request answered in 0.8
to 1.2 s on 2026-11-23). The cell size is the smallest step on a fixed ladder
(0.25 to 45 degrees) for which the view, snapped outward to that step, fits in
24 by 16 cells. Snapping to a fixed lattice makes nearby views share one grid,
and that grid is the cache key, so panning about one region asks Open-Meteo
once an hour. 0.25 degrees is the floor because the 16-day models behind
Open-Meteo's best match (ECMWF IFS, GFS) run at about that resolution. A view
east of its west edge crosses the antimeridian and is gridded across it.

Variables and groups
--------------------

``VARIABLES`` is the whitelist (temperature, rain, gusts, sea-level pressure,
humidity, low, mid and high cloud, CAPE, freezing level, visibility, snow
depth, and wind speed at 850, 700, 500, 300 and 250 hPa with its direction).
Open-Meteo bills a request per place, and up to ten variables still count as
one call per place, so the variables are fetched in groups that share a
request: ``surface`` (five), ``sky`` (seven) and one group per pressure level
(speed and direction). Switching from temperature to gusts to pressure in one
view costs nothing more. Each group answer is cached an hour per grid and
model. ``model`` is ``best`` (Open-Meteo's best match) or a model in
``MODELS``; a named model's answer carries ``model_run``, the initialisation
time read from Open-Meteo's own model metadata
(``/data/<model>/static/meta.json``).

Steps
-----

``step_hours`` is 1, 3 or 6. A step's value is the hour's value; precipitation
is the sum over the ``step_hours`` hours after the step, Open-Meteo's hourly
value being the sum over the preceding hour. A missing hour gives ``None``,
never a made-up number. Trailing steps with no value anywhere (a regional
model's 48-hour horizon) are cut off.

Fair use (the arithmetic)
-------------------------

Open-Meteo's free tier allows 10,000 calls a day, 5,000 an hour and 600 a
minute per address. A place counts once for up to ten variables and two weeks,
so a 16-day request costs 16/14 = 1.14 calls per place: a full 384-point grid
costs 439. The global wind layer (sda/routes/weather.py) spends at most
2 x 2,232 = 4,464 a day, in passes of 576 a minute. This module keeps its own
spending, grids and point forecasts together, inside:

* ``DAILY_UNITS`` 4,600 for grids (ten full grids, more for smaller views) plus
  ``POINT_DAILY_UNITS`` 800 for point forecasts, soundings and route weather:
  4,464 + 4,600 + 800 = 9,864 of 10,000 a day;
* ``HOUR_UNITS`` 2,600 across both: 2,232 (a wind build) + 2,600 = 4,832 of
  5,000 an hour;
* ``MINUTE_UNITS`` 560 across both, so at most one full grid a minute. A grid
  refused for the minute says when to try (``retry_after_s``) and the globe
  asks again by itself.

Calls go through ``hostthrottle`` (one a second to the host). A 429, a timeout
or a bad answer comes back as a sentence in ``error``, never as an empty layer
without a reason; failures are not cached.
"""

from __future__ import annotations

import math
import time
from array import array
from collections.abc import Sequence
from dataclasses import dataclass
from datetime import UTC, datetime
from typing import Any

import httpx

from sda import hostthrottle

OPEN_METEO_URL = "https://api.open-meteo.com/v1/forecast"
OPEN_METEO_HOST = "api.open-meteo.com"
META_URL = "https://api.open-meteo.com/data/{name}/static/meta.json"
USER_AGENT = "vantage/0.2 (worldview forecast grid)"

MAX_COLS = 24
MAX_ROWS = 16
MAX_POINTS = MAX_COLS * MAX_ROWS
#: Cell sizes in degrees. Each divides 90 and 360, so snapped edges stay on the globe.
STEP_LADDER: tuple[float, ...] = (
    0.25, 0.5, 0.75, 1.0, 1.5, 2.0, 2.5, 3.0, 4.5, 5.0, 6.0, 7.5, 9.0, 10.0, 15.0, 18.0, 30.0, 45.0
)
FORECAST_DAYS = 16
STEP_HOURS = 6
STEP_CHOICES = (1, 3, 6)
CACHE_TTL_S = 3600.0
CACHE_MAX = 24
TIMEOUT_S = 30.0

#: Open-Meteo calls this module may spend (see the module docstring for the sums).
DAILY_UNITS = 4600
POINT_DAILY_UNITS = 800
HOUR_UNITS = 2600
MINUTE_UNITS = 560

SOURCE = "Open-Meteo forecast API, best-match models (ECMWF IFS, GFS, ICON and national models)"
ATTRIBUTION = "Weather data by Open-Meteo.com (CC BY 4.0)"

UNAVAILABLE = (
    "The Open-Meteo forecast did not load (no network, or the service is down); "
    "move the map to try again."
)
RATE_LIMITED = (
    "Open-Meteo's free allowance is used up for the moment (HTTP 429); "
    "the forecast comes back within the hour."
)
BUDGET_SPENT = (
    "Today's share of Open-Meteo's free allowance for the forecast grid is used; "
    "it resets at 00:00 UTC. Views already loaded today still work."
)
HOUR_SPENT = (
    "This hour's share of Open-Meteo's free allowance is used; views already loaded "
    "still work and new ones load again within the hour."
)
MINUTE_SPENT = (
    "Open-Meteo allows 600 calls a minute and this grid costs {units}; it loads by "
    "itself in {wait} s."
)
NO_COVERAGE = (
    "{label} has no data for this view: it covers {area}. Pick another model or move the map."
)


@dataclass(frozen=True)
class Variable:
    """One whitelisted grid variable: its Open-Meteo name, words, units and range."""

    name: str
    label: str
    units: str
    lo: float
    hi: float
    group: str
    digits: int = 1
    summed: bool = False
    direction: str | None = None


def _wind_level(hpa: int) -> Variable:
    return Variable(
        f"wind_speed_{hpa}hPa", f"Wind at {hpa} hPa", "km/h", 0.0, 700.0, f"aloft{hpa}",
        direction=f"wind_direction_{hpa}hPa",
    )


WIND_LEVELS = (850, 700, 500, 300, 250)

#: The whitelist. Ranges are generous physical limits; a value outside is dropped.
VARIABLES: dict[str, Variable] = {
    v.name: v
    for v in (
        Variable("temperature_2m", "Temperature, 2 m", "C", -95.0, 65.0, "surface"),
        Variable("precipitation", "Rain and snow (water)", "mm", 0.0, 400.0, "surface",
                 summed=True),
        Variable("wind_gusts_10m", "Wind gusts, 10 m", "km/h", 0.0, 500.0, "surface"),
        Variable("pressure_msl", "Pressure at sea level", "hPa", 850.0, 1090.0, "surface"),
        Variable("relative_humidity_2m", "Relative humidity, 2 m", "%", 0.0, 100.0, "surface",
                 digits=0),
        Variable("cloud_cover_low", "Low cloud", "%", 0.0, 100.0, "sky", digits=0),
        Variable("cloud_cover_mid", "Mid cloud", "%", 0.0, 100.0, "sky", digits=0),
        Variable("cloud_cover_high", "High cloud", "%", 0.0, 100.0, "sky", digits=0),
        Variable("cape", "CAPE (thunderstorm energy)", "J/kg", 0.0, 10000.0, "sky", digits=0),
        Variable("freezing_level_height", "Freezing level", "m", -1000.0, 9000.0, "sky",
                 digits=0),
        Variable("visibility", "Visibility", "m", 0.0, 200000.0, "sky", digits=0),
        Variable("snow_depth", "Snow depth", "m", 0.0, 60.0, "sky", digits=2),
        *(_wind_level(h) for h in WIND_LEVELS),
    )
}


def group_variables(group: str) -> list[str]:
    """The Open-Meteo hourly names fetched together for one group, in a fixed order."""
    out: list[str] = []
    for v in VARIABLES.values():
        if v.group == group:
            out.append(v.name)
            if v.direction:
                out.append(v.direction)
    return out


@dataclass(frozen=True)
class Model:
    """A forecast model Open-Meteo serves by name, with the metadata file holding its run."""

    name: str
    label: str
    area: str
    meta: str | None


MODELS: dict[str, Model] = {
    m.name: m
    for m in (
        Model("best", "Best match", "the whole globe", None),
        Model("ecmwf_ifs025", "ECMWF IFS 0.25", "the whole globe", "ecmwf_ifs025"),
        Model("gfs_seamless", "NOAA GFS", "the whole globe", "ncep_gfs025"),
        Model("icon_seamless", "DWD ICON", "the whole globe", "dwd_icon"),
        Model("icon_d2", "DWD ICON-D2 2 km", "Germany, the Alps and neighbours, 48 hours",
              "dwd_icon_d2"),
        Model("meteofrance_arome_france_hd", "Meteo-France AROME HD 1.5 km",
              "France and its neighbours, 48 hours", "meteofrance_arome_france_hd"),
        Model("ncep_hrrr_conus", "NOAA HRRR 3 km", "the contiguous US, 48 hours",
              "ncep_hrrr_conus"),
        Model("ukmo_uk_deterministic_2km", "Met Office UKV 2 km",
              "the UK and Ireland, 54 hours", "ukmo_uk_deterministic_2km"),
    )
}


def call_units(places: int, variables: int, days: float) -> int:
    """Open-Meteo calls one request costs: per place, more past ten variables or two weeks."""
    return math.ceil(places * max(1.0, variables / 10.0) * max(1.0, days / 14.0))


_T_RANGE = (-95.0, 65.0)  # degrees C; the 2 m extremes on record are -89.2 and 56.7
_P_RANGE = (0.0, 400.0)  # mm in one hour


@dataclass(frozen=True)
class Grid:
    """A lattice of cell centres: ``cols`` by ``rows`` cells of ``step`` degrees.

    ``west`` and ``south`` are the snapped outer edges; ``west`` is in
    [-180, 180) and the columns run east from it, wrapping at the antimeridian.
    """

    step: float
    west: float
    south: float
    cols: int
    rows: int

    @property
    def key(self) -> tuple[float, int, int, int, int]:
        return (
            self.step,
            round(self.west / self.step),
            round(self.south / self.step),
            self.cols,
            self.rows,
        )

    def points(self) -> list[tuple[float, float]]:
        """(lat, lon) of every cell centre, rows south to north, columns west to east."""
        out = []
        for r in range(self.rows):
            lat = self.south + (r + 0.5) * self.step
            for c in range(self.cols):
                out.append((round(lat, 4), round(wrap_lon(self.west + (c + 0.5) * self.step), 4)))
        return out

    def box(self) -> dict[str, float]:
        return {
            "south": self.south,
            "west": self.west,
            "north": round(self.south + self.rows * self.step, 4),
            "east": round(wrap_lon(self.west + self.cols * self.step), 4),
        }


def wrap_lon(lon: float) -> float:
    """Longitude in [-180, 180)."""
    return (lon + 180.0) % 360.0 - 180.0


def lon_span(west: float, east: float) -> float:
    """Degrees east from ``west`` to ``east``; an east edge west of the west edge wraps."""
    if east >= west:
        return east - west
    return east + 360.0 - west


def grid_for_view(south: float, west: float, north: float, east: float) -> Grid:
    """The coarsest-needed lattice covering the view in at most 24 by 16 cells."""
    south = max(-90.0, min(90.0, south))
    north = max(-90.0, min(90.0, north))
    if north < south:
        south, north = north, south
    whole = west <= -180.0 and east >= 180.0
    span = 360.0 if whole else lon_span(west, east)
    for step in STEP_LADDER:
        s = max(-90.0, math.floor(south / step) * step)
        n = min(90.0, math.ceil(north / step) * step)
        if n <= s:
            n = min(90.0, s + step)
            if n <= s:
                s = n - step
        rows = round((n - s) / step)
        if span >= 360.0 - 1e-9:
            w, cols = -180.0, round(360.0 / step)
        else:
            w = math.floor(west / step) * step
            e = math.ceil((west + span) / step) * step
            cols = max(1, round((e - w) / step))
            if cols * step > 360.0:
                w, cols = -180.0, round(360.0 / step)
        if cols <= MAX_COLS and rows <= MAX_ROWS:
            return Grid(step=step, west=wrap_lon(w), south=s, cols=cols, rows=rows)
    raise AssertionError("the 45 degree step always fits the globe")  # pragma: no cover


# ---------------------------------------------------------------- parsing


def _value(raw: object, within: tuple[float, float]) -> float | None:
    if isinstance(raw, bool) or not isinstance(raw, int | float):
        return None
    v = float(raw)
    if not math.isfinite(v) or not within[0] <= v <= within[1]:
        return None
    return v


def _hour_epoch(text: object) -> int | None:
    if isinstance(text, int) and not isinstance(text, bool):
        return text
    if not isinstance(text, str):
        return None
    try:
        stamp = datetime.fromisoformat(text)
    except ValueError:
        return None
    if stamp.tzinfo is None:
        stamp = stamp.replace(tzinfo=UTC)
    return int(stamp.timestamp())


def _iso(epoch: int) -> str:
    return datetime.fromtimestamp(epoch, tz=UTC).strftime("%Y-%m-%dT%H:%MZ")


def _series(block: object) -> tuple[list[int], list[float | None], list[float | None]] | None:
    """(hour epochs, temperatures, precipitation) from one location's answer."""
    if not isinstance(block, dict):
        return None
    hourly = block.get("hourly")
    if not isinstance(hourly, dict):
        return None
    times = hourly.get("time")
    temps = hourly.get("temperature_2m")
    rain = hourly.get("precipitation")
    if not isinstance(times, list) or not isinstance(temps, list) or not isinstance(rain, list):
        return None
    if not times or len(temps) != len(times) or len(rain) != len(times):
        return None
    epochs: list[int] = []
    for t in times:
        e = _hour_epoch(t)
        if e is None:
            return None
        epochs.append(e)
    return epochs, [_value(v, _T_RANGE) for v in temps], [_value(v, _P_RANGE) for v in rain]


def six_hour_steps(
    epochs: Sequence[int], temps: Sequence[float | None], rain: Sequence[float | None]
) -> tuple[list[int], list[float | None], list[float | None]]:
    """Hourly series cut at 00, 06, 12 and 18 UTC.

    The temperature is the value at the step; the precipitation is the sum of
    the six hourly values after it, or None when any of them is missing.
    """
    return hour_steps(epochs, temps, rain, STEP_HOURS)


def hour_steps(
    epochs: Sequence[int],
    temps: Sequence[float | None],
    rain: Sequence[float | None],
    hours: int,
) -> tuple[list[int], list[float | None], list[float | None]]:
    """Hourly series cut every ``hours`` hours from 00 UTC (see six_hour_steps)."""
    out_t, t_out = step_values(epochs, temps, hours, summed=False, digits=1)
    _, p_out = step_values(epochs, rain, hours, summed=True, digits=1)
    return out_t, t_out, p_out


def step_values(
    epochs: Sequence[int],
    values: Sequence[float | None],
    hours: int,
    *,
    summed: bool,
    digits: int,
) -> tuple[list[int], list[float | None]]:
    """(step epochs, values) every ``hours`` hours from 00 UTC.

    An instant variable takes the hour's value; a summed one (precipitation)
    the sum of the ``hours`` hourly values after the step, None when any of
    them is missing.
    """
    span = hours * 3600
    index = {e: i for i, e in enumerate(epochs)}
    times: list[int] = []
    out: list[float | None] = []
    for i, e in enumerate(epochs):
        if e % span != 0:
            continue
        times.append(e)
        if not summed:
            v = values[i]
            out.append(None if v is None else _round(v, digits))
            continue
        window = [index.get(e + h * 3600) for h in range(1, hours + 1)]
        if any(j is None or values[j] is None for j in window):
            out.append(None)
        else:
            out.append(_round(sum(values[j] or 0.0 for j in window if j is not None), digits))
    return times, out


def _round(v: float, digits: int) -> float:
    return round(v, digits) if digits else float(round(v))


def parse_forecast(data: object, points: Sequence[tuple[float, float]]) -> dict[str, Any] | None:
    """Open-Meteo's multi-location answer as ``{"times", "points"}`` at 6-hour steps.

    ``points`` are the (lat, lon) asked for, in the same order; each point keeps
    those coordinates (the cell centre to draw), not the model cell Open-Meteo
    snapped to. Returns None when the answer is not one block per point.
    """
    blocks = data if isinstance(data, list) else [data]
    if len(blocks) != len(points):
        return None
    times: list[int] | None = None
    rows: list[dict[str, Any]] = []
    for (lat, lon), block in zip(points, blocks, strict=True):
        parsed = _series(block)
        if parsed is None:
            return None
        steps, t, p = six_hour_steps(*parsed)
        if times is None:
            times = steps
        elif steps != times:
            return None
        elev = block.get("elevation") if isinstance(block, dict) else None
        row: dict[str, Any] = {"lat": lat, "lon": lon, "t": t, "p": p}
        if isinstance(elev, int | float) and math.isfinite(elev):
            row["elevation_m"] = round(float(elev))
        rows.append(row)
    if not times:
        return None
    return {"times": [_iso(e) for e in times], "points": rows}


# ---------------------------------------------------------------- group answers


@dataclass
class Pack:
    """One group's hourly answer for a grid: every variable, every point, every hour.

    Values are kept as float32 arrays (NaN for a missing hour), which keeps a
    384-point, 384-hour, seven-variable answer near 4 MB in the cache.
    """

    epochs: list[int]
    series: dict[str, list[array[float]]]
    elevations: list[float | None]
    fetched: str = ""


def _store(values: object, within: tuple[float, float]) -> array[float] | None:
    if not isinstance(values, list):
        return None
    out = array("f")
    for raw in values:
        v = _value(raw, within)
        out.append(math.nan if v is None else v)
    return out


def _range_of(name: str) -> tuple[float, float]:
    var = VARIABLES.get(name)
    if var is not None:
        return (var.lo, var.hi)
    return (0.0, 360.0)  # a wind direction


def parse_pack(
    data: object, points: Sequence[tuple[float, float]], names: Sequence[str]
) -> Pack | None:
    """Open-Meteo's multi-location answer for ``names``, or None when it is not one per point."""
    blocks = data if isinstance(data, list) else [data]
    if len(blocks) != len(points) or not names:
        return None
    epochs: list[int] | None = None
    series: dict[str, list[array[float]]] = {n: [] for n in names}
    elevations: list[float | None] = []
    for block in blocks:
        hourly = block.get("hourly") if isinstance(block, dict) else None
        if not isinstance(hourly, dict) or not isinstance(hourly.get("time"), list):
            return None
        stamps = [_hour_epoch(t) for t in hourly["time"]]
        if not stamps or any(e is None for e in stamps):
            return None
        these = [e for e in stamps if e is not None]
        if epochs is None:
            epochs = these
        elif these != epochs:
            return None
        for n in names:
            col = _store(hourly.get(n), _range_of(n))
            if col is None or len(col) != len(these):
                return None
            series[n].append(col)
        elev = block.get("elevation") if isinstance(block, dict) else None
        ok = isinstance(elev, int | float) and not isinstance(elev, bool) and math.isfinite(elev)
        elevations.append(round(float(elev)) if ok and isinstance(elev, int | float) else None)
    if not epochs:
        return None
    return Pack(epochs=epochs, series=series, elevations=elevations)


def _column(col: array[float]) -> list[float | None]:
    return [None if math.isnan(v) else float(v) for v in col]


def isobar_levels(values: Sequence[float | None], spacing: float = 4.0) -> list[float]:
    """Every multiple of ``spacing`` hPa between the lowest and highest pressure given."""
    seen = [v for v in values if v is not None and math.isfinite(v)]
    if not seen:
        return []
    first = math.ceil(min(seen) / spacing) * spacing
    last = math.floor(max(seen) / spacing) * spacing
    count = int(round((last - first) / spacing)) + 1
    return [round(first + k * spacing, 1) for k in range(max(0, count))]


def _trim_empty_tail(times: list[int], rows: list[dict[str, Any]], keys: Sequence[str]) -> int:
    """How many leading steps to keep: through the last step with a value anywhere."""
    keep = 0
    for i in range(len(times)):
        if any(row[k][i] is not None for row in rows for k in keys):
            keep = i + 1
    return max(1, keep)


def legacy_answer(pack: Pack, points: Sequence[tuple[float, float]], hours: int) -> dict[str, Any]:
    """The temperature-and-rain answer (``t``, ``p``) the overlay has always read."""
    times: list[int] = []
    rows: list[dict[str, Any]] = []
    for i, (lat, lon) in enumerate(points):
        temps = _column(pack.series["temperature_2m"][i])
        rain = _column(pack.series["precipitation"][i])
        times, t, p = hour_steps(pack.epochs, temps, rain, hours)
        row: dict[str, Any] = {"lat": lat, "lon": lon, "t": t, "p": p}
        if pack.elevations[i] is not None:
            row["elevation_m"] = pack.elevations[i]
        rows.append(row)
    keep = _trim_empty_tail(times, rows, ("t", "p"))
    for row in rows:
        row["t"], row["p"] = row["t"][:keep], row["p"][:keep]
    return {"times": [_iso(e) for e in times[:keep]], "points": rows}


def variable_answer(
    pack: Pack, points: Sequence[tuple[float, float]], var: Variable, hours: int
) -> dict[str, Any]:
    """One variable at ``hours``-hour steps: ``v`` per point, ``d`` (direction) for wind aloft."""
    times: list[int] = []
    rows: list[dict[str, Any]] = []
    for i, (lat, lon) in enumerate(points):
        times, vals = step_values(pack.epochs, _column(pack.series[var.name][i]), hours,
                                  summed=var.summed, digits=var.digits)
        row: dict[str, Any] = {"lat": lat, "lon": lon, "v": vals}
        if var.direction:
            _, dirs = step_values(pack.epochs, _column(pack.series[var.direction][i]), hours,
                                  summed=False, digits=0)
            row["d"] = dirs
        if pack.elevations[i] is not None:
            row["elevation_m"] = pack.elevations[i]
        rows.append(row)
    keep = _trim_empty_tail(times, rows, ("v",))
    for row in rows:
        row["v"] = row["v"][:keep]
        if "d" in row:
            row["d"] = row["d"][:keep]
    out: dict[str, Any] = {"times": [_iso(e) for e in times[:keep]], "points": rows}
    if var.name == "pressure_msl":
        out["isobar_levels"] = isobar_levels([v for row in rows for v in row["v"]])
    return out


# ---------------------------------------------------------------- fetching


def forecast_url(points: Sequence[tuple[float, float]], group: str = "surface",
                 model: str = "best") -> str:
    """One request for a group's variables at every point, hourly for 16 days, UTC."""
    lats = ",".join(f"{lat:g}" for lat, _ in points)
    lons = ",".join(f"{lon:g}" for _, lon in points)
    url = (
        f"{OPEN_METEO_URL}?latitude={lats}&longitude={lons}"
        f"&hourly={','.join(group_variables(group))}&forecast_days={FORECAST_DAYS}"
        "&timezone=GMT&timeformat=unixtime"
    )
    if model != "best":
        url += f"&models={model}"
    return url


async def fetch_open_meteo(url: str) -> tuple[int, object]:
    """(HTTP status, parsed JSON or None). Status 0 means no answer at all.

    A refusal (4xx) keeps its JSON body, which carries Open-Meteo's reason.
    """
    await hostthrottle.wait_turn(urlsplit_host(url))
    try:
        headers = {"User-Agent": USER_AGENT}
        async with httpx.AsyncClient(timeout=TIMEOUT_S, headers=headers) as client:
            resp = await client.get(url)
    except httpx.HTTPError:
        return 0, None
    try:
        body = resp.json()
    except ValueError:
        body = None
    if resp.status_code != 200:
        return resp.status_code, body if isinstance(body, dict) else None
    return 200, body


def urlsplit_host(url: str) -> str:
    """The host part of an http(s) URL (each Open-Meteo host keeps its own queue)."""
    rest = url.split("://", 1)[-1]
    return rest.split("/", 1)[0] or OPEN_METEO_HOST


# grid key, group, model -> (monotonic time, pack)
_cache: dict[tuple[Any, ...], tuple[float, Pack]] = {}
# model name -> (monotonic time, run info)
_runs: dict[str, tuple[float, dict[str, str]]] = {}
_budget: dict[str, int] = {"day": 0, "used": 0, "point": 0}
# (monotonic time, units) for every call this module made in the last hour
_spent: list[tuple[float, int]] = []


def clear_cache() -> None:
    """Forget every cached grid, model run and today's spending (tests)."""
    _cache.clear()
    _runs.clear()
    _spent.clear()
    _budget["day"] = 0
    _budget["used"] = 0
    _budget["point"] = 0


def _utc_day() -> int:
    return int(time.time() // 86400)


def spend(units: int, share: str = "grid") -> tuple[str, float] | None:
    """Count ``units`` Open-Meteo calls; None when allowed, else (sentence, seconds to wait).

    ``share`` is ``grid`` (DAILY_UNITS) or ``point`` (POINT_DAILY_UNITS); the
    minute and hour windows are shared by both.
    """
    day = _utc_day()
    if _budget["day"] != day:
        _budget["day"] = day
        _budget["used"] = 0
        _budget["point"] = 0
    now = time.monotonic()
    _spent[:] = [(t, u) for t, u in _spent if now - t < 3600.0]
    minute = [(t, u) for t, u in _spent if now - t < 60.0]
    if minute and sum(u for _, u in minute) + units > MINUTE_UNITS:
        wait = 60.0 - (now - minute[0][0])
        acc = sum(u for _, u in minute) + units
        for t, u in minute:
            acc -= u
            if acc <= MINUTE_UNITS:
                wait = 60.0 - (now - t)
                break
        wait = max(1.0, math.ceil(wait))
        return MINUTE_SPENT.format(units=units, wait=int(wait)), wait
    if sum(u for _, u in _spent) + units > HOUR_UNITS:
        return HOUR_SPENT, 0.0
    key, cap = ("point", POINT_DAILY_UNITS) if share == "point" else ("used", DAILY_UNITS)
    if _budget[key] + units > cap:
        return BUDGET_SPENT, 0.0
    _budget[key] += units
    _spent.append((now, units))
    return None


def budget_state() -> dict[str, int]:
    """Calls spent today by grids and by point forecasts, and the caps (for /doctor or tests)."""
    return {"grid_used": _budget["used"], "grid_cap": DAILY_UNITS,
            "point_used": _budget["point"], "point_cap": POINT_DAILY_UNITS}


async def model_run(model: str) -> dict[str, str]:
    """``model_run`` and ``model_run_available`` (UTC) for a named model, from its metadata.

    Open-Meteo publishes ``last_run_initialisation_time`` per model; the best
    match blends several models, each on its own clock, so it has none. A
    failed read gives an empty dict, never a guessed time.
    """
    info = MODELS.get(model)
    if info is None or info.meta is None:
        return {}
    now = time.monotonic()
    hit = _runs.get(model)
    if hit is not None and now - hit[0] < CACHE_TTL_S:
        return hit[1]
    status, data = await fetch_open_meteo(META_URL.format(name=info.meta))
    out = parse_meta(data) if status == 200 else {}
    if out:
        _runs[model] = (now, out)
    return out


def parse_meta(data: object) -> dict[str, str]:
    """Run times from an Open-Meteo ``meta.json``."""
    if not isinstance(data, dict):
        return {}
    out: dict[str, str] = {}
    for key, field in (("model_run", "last_run_initialisation_time"),
                       ("model_run_available", "last_run_availability_time")):
        raw = data.get(field)
        if isinstance(raw, int | float) and not isinstance(raw, bool) and raw > 0:
            out[key] = _iso(int(raw))
    return out


def _variable(name: str | None) -> Variable | None:
    return VARIABLES.get(name) if name else None


async def forecast_for_view(
    south: float,
    west: float,
    north: float,
    east: float,
    variable: str | None = None,
    step_hours: int = STEP_HOURS,
    model: str = "best",
) -> dict[str, Any]:
    """The route's answer: the grid, its series, and a sentence on failure.

    With no ``variable`` the answer is temperature (``t``) and rain (``p``) per
    point, as the overlay has always read it; with one, ``v`` per point (and
    ``d`` for wind aloft). ``variable`` and ``model`` must be whitelisted; the
    route checks before calling.
    """
    var = _variable(variable)
    group = var.group if var else "surface"
    names = group_variables(group)
    grid = grid_for_view(south, west, north, east)
    points = grid.points()
    info = MODELS.get(model, MODELS["best"])
    out: dict[str, Any] = {
        "times": [],
        "points": [],
        "step_deg": grid.step,
        "cols": grid.cols,
        "rows": grid.rows,
        "box": grid.box(),
        "step_hours": step_hours,
        "model": info.name,
        "model_label": info.label,
        "source": SOURCE if info.name == "best" else f"Open-Meteo forecast API, {info.label}",
        "attribution": ATTRIBUTION,
    }
    if var is not None:
        out.update({"variable": var.name, "label": var.label, "units": var.units})
    key = (grid.key, group, info.name)
    now = time.monotonic()
    hit = _cache.get(key)
    pack = hit[1] if hit is not None and now - hit[0] < CACHE_TTL_S else None
    if pack is None:
        units = call_units(len(points), len(names), FORECAST_DAYS)
        refused = spend(units)
        if refused is not None:
            out["error"] = refused[0]
            if refused[1] > 0:
                out["retry_after_s"] = refused[1]
            return out
        status, data = await fetch_open_meteo(forecast_url(points, group, info.name))
        pack = parse_pack(data, points, names) if status == 200 else None
        if pack is None:
            if status == 429:
                out["error"] = RATE_LIMITED
            elif status == 400 and info.name != "best":
                out["error"] = NO_COVERAGE.format(label=info.label, area=info.area)
            else:
                out["error"] = UNAVAILABLE
            return out
        for k in [k for k, (t, _) in _cache.items() if now - t >= CACHE_TTL_S]:
            del _cache[k]
        while len(_cache) >= CACHE_MAX:
            _cache.pop(next(iter(_cache)))
        pack.fetched = datetime.now(UTC).strftime("%Y-%m-%dT%H:%MZ")
        _cache[key] = (now, pack)
    if var is None:
        out.update(legacy_answer(pack, points, step_hours))
    else:
        out.update(variable_answer(pack, points, var, step_hours))
    if pack.fetched:
        out["fetched"] = pack.fetched
    out.update(await model_run(info.name))
    return out
