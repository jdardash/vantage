"""A 16-day temperature and rain forecast on a coarse grid over the globe's view.

Google Earth's free web app has a 15-day weather overlay; this is the same idea
from a keyless source. One request to the Open-Meteo forecast API
(``api.open-meteo.com/v1/forecast``, CC BY 4.0, free for non-commercial use)
takes comma-separated latitude and longitude lists, so the whole grid is one
HTTP call: ``hourly=temperature_2m,precipitation``, ``forecast_days=16``, UTC.

Grid
----

At most 12 columns by 8 rows (96 points). The cell size is the smallest step on
a fixed ladder (0.25 to 45 degrees) for which the view, snapped outward to that
step, fits in 12 by 8 cells. Snapping to a fixed lattice makes nearby views
share one grid, and that grid is the cache key, so panning about one region
asks Open-Meteo once an hour. 0.25 degrees is the floor because the 16-day
models behind Open-Meteo's best match (ECMWF IFS, GFS) run at about that
resolution: finer cells would only repeat the same numbers. A view east of its
west edge crosses the antimeridian and is gridded across it.

Steps
-----

Hourly values are cut into 6-hour steps at 00, 06, 12 and 18 UTC, 64 steps over
16 days. ``t`` is the 2 m temperature at the step (degrees C); ``p`` is the
precipitation in the six hours after it (mm), Open-Meteo's hourly value being
the sum over the preceding hour. A missing hour gives ``None`` for that step,
never a made-up number; the last step's window runs past the 16th day and is
always ``None``.

Fair use
--------

Open-Meteo counts a request once per place (more past two weeks of data), so a
grid costs about 96 to 192 of the free 10,000 daily calls, which the wind layer
(sda/routes/weather.py) also draws on. Grids are cached for an hour, calls go
through ``hostthrottle`` (one a second to the host), and at most
``DAILY_FETCHES`` uncached grids are asked for per UTC day. A 429, a timeout or
a bad answer comes back as a sentence in ``error``, never as an empty layer
without a reason; failures are not cached.
"""

from __future__ import annotations

import math
import time
from collections.abc import Sequence
from dataclasses import dataclass
from datetime import UTC, datetime
from typing import Any

import httpx

from sda import hostthrottle

OPEN_METEO_URL = "https://api.open-meteo.com/v1/forecast"
OPEN_METEO_HOST = "api.open-meteo.com"
USER_AGENT = "vantage/0.2 (worldview forecast grid)"

MAX_COLS = 12
MAX_ROWS = 8
MAX_POINTS = MAX_COLS * MAX_ROWS
#: Cell sizes in degrees. Each divides 90 and 360, so snapped edges stay on the globe.
STEP_LADDER: tuple[float, ...] = (
    0.25, 0.5, 0.75, 1.0, 1.5, 2.0, 2.5, 3.0, 4.5, 5.0, 6.0, 7.5, 9.0, 10.0, 15.0, 18.0, 30.0, 45.0
)
FORECAST_DAYS = 16
STEP_HOURS = 6
CACHE_TTL_S = 3600.0
CACHE_MAX = 64
DAILY_FETCHES = 30
TIMEOUT_S = 30.0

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
    """The coarsest-needed lattice covering the view in at most 12 by 8 cells."""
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
    index = {e: i for i, e in enumerate(epochs)}
    out_t: list[int] = []
    t_out: list[float | None] = []
    p_out: list[float | None] = []
    for i, e in enumerate(epochs):
        if e % (STEP_HOURS * 3600) != 0:
            continue
        out_t.append(e)
        temp = temps[i]
        t_out.append(None if temp is None else round(temp, 1))
        window = [index.get(e + h * 3600) for h in range(1, STEP_HOURS + 1)]
        if any(j is None or rain[j] is None for j in window):
            p_out.append(None)
        else:
            p_out.append(round(sum(rain[j] or 0.0 for j in window if j is not None), 1))
    return out_t, t_out, p_out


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


# ---------------------------------------------------------------- fetching


def forecast_url(points: Sequence[tuple[float, float]]) -> str:
    lats = ",".join(f"{lat:g}" for lat, _ in points)
    lons = ",".join(f"{lon:g}" for _, lon in points)
    return (
        f"{OPEN_METEO_URL}?latitude={lats}&longitude={lons}"
        f"&hourly=temperature_2m,precipitation&forecast_days={FORECAST_DAYS}&timezone=GMT"
    )


async def fetch_open_meteo(url: str) -> tuple[int, object]:
    """(HTTP status, parsed JSON or None). Status 0 means no answer at all."""
    await hostthrottle.wait_turn(OPEN_METEO_HOST)
    try:
        headers = {"User-Agent": USER_AGENT}
        async with httpx.AsyncClient(timeout=TIMEOUT_S, headers=headers) as client:
            resp = await client.get(url)
    except httpx.HTTPError:
        return 0, None
    if resp.status_code != 200:
        return resp.status_code, None
    try:
        return 200, resp.json()
    except ValueError:
        return 200, None


# grid key -> (monotonic time, parsed answer)
_cache: dict[tuple[float, int, int, int, int], tuple[float, dict[str, Any]]] = {}
_budget: dict[str, int] = {"day": 0, "used": 0}


def clear_cache() -> None:
    """Forget every cached grid and today's fetch count (tests)."""
    _cache.clear()
    _budget["day"] = 0
    _budget["used"] = 0


def _utc_day() -> int:
    return int(time.time() // 86400)


def _spend() -> bool:
    """Count one uncached fetch against today's share; False when it is spent."""
    day = _utc_day()
    if _budget["day"] != day:
        _budget["day"] = day
        _budget["used"] = 0
    if _budget["used"] >= DAILY_FETCHES:
        return False
    _budget["used"] += 1
    return True


async def forecast_for_view(
    south: float, west: float, north: float, east: float
) -> dict[str, Any]:
    """The route's answer: the grid, its 6-hourly series, and a sentence on failure."""
    grid = grid_for_view(south, west, north, east)
    points = grid.points()
    out: dict[str, Any] = {
        "times": [],
        "points": [],
        "step_deg": grid.step,
        "cols": grid.cols,
        "rows": grid.rows,
        "box": grid.box(),
        "step_hours": STEP_HOURS,
        "source": SOURCE,
        "attribution": ATTRIBUTION,
    }
    now = time.monotonic()
    hit = _cache.get(grid.key)
    if hit is not None and now - hit[0] < CACHE_TTL_S:
        out.update(hit[1])
        return out
    if not _spend():
        out["error"] = BUDGET_SPENT
        return out
    status, data = await fetch_open_meteo(forecast_url(points))
    parsed = parse_forecast(data, points) if data is not None else None
    if parsed is None:
        out["error"] = RATE_LIMITED if status == 429 else UNAVAILABLE
        return out
    parsed["fetched"] = datetime.now(UTC).strftime("%Y-%m-%dT%H:%MZ")
    if len(_cache) >= CACHE_MAX:
        _cache.pop(next(iter(_cache)))
    _cache[grid.key] = (now, parsed)
    out.update(parsed)
    return out
