"""Forecast for one place: models side by side, the ensemble spread, a sounding, a route.

Windy Premium sells an hourly comparison of models; Ventusky and Windy draw a
sounding; Windy's route planner shows weather along a drive. All three come
here from Open-Meteo (CC BY 4.0, keyless, free for non-commercial use):

* ``point_forecast``: one request for the 16-day hourly series of up to four
  models at the place (temperature, precipitation, 10 m wind and gusts, cloud,
  sea-level pressure), and one to the ensemble API for ECMWF IFS's 51 members
  of temperature and precipitation, cut to the 10th, 50th and 90th percentile
  per hour. Named models carry their run time from Open-Meteo's model
  metadata (``forecastgrid.model_run``).
* ``sounding``: temperature, dew point, wind and height at ten pressure levels
  (1000 to 200 hPa) for one hour, for the Skew-T. Levels below the ground (a
  1000 hPa surface under Denver) are flagged, not drawn.
* ``route_weather``: a route's line sampled every 25 km (wider for long routes,
  at most ``MAX_ROUTE_SAMPLES`` places), each sample timed at its passage from
  the route's own step durations when they add up, else at an even pace, and
  the hour of passage read from one multi-place request.

Fair use: every request is counted against ``forecastgrid``'s point share
(``POINT_DAILY_UNITS``) and its shared minute and hour windows. A point costs
3 calls (18 model series over 16 days), the ensemble 11 (102 member series),
a sounding 5 (50 level series for one hour), a route one per sample. Answers
are cached an hour. A failure is a sentence in ``error``; the ensemble failing
alone leaves the models in place with ``ensemble_error``.
"""

from __future__ import annotations

import asyncio
import math
import time
from collections.abc import Sequence
from datetime import UTC, datetime, timedelta
from typing import Any

from sda import forecastgrid

ENSEMBLE_URL = "https://ensemble-api.open-meteo.com/v1/ensemble"
ENSEMBLE_MODEL = "ecmwf_ifs025"
ENSEMBLE_DAYS = 15
ENSEMBLE_MEMBERS = 51  # the control run and 50 perturbed members
PERCENTILES = (10, 50, 90)

POINT_VARIABLES = (
    "temperature_2m", "precipitation", "wind_speed_10m", "wind_gusts_10m", "cloud_cover",
    "pressure_msl",
)
DEFAULT_MODELS = ("ecmwf_ifs025", "gfs_seamless", "icon_seamless")
MAX_MODELS = 4

LEVELS = (1000, 925, 850, 700, 600, 500, 400, 300, 250, 200)
LEVEL_FIELDS = ("temperature", "dew_point", "wind_speed", "wind_direction", "geopotential_height")

ROUTE_VARIABLES = (
    "temperature_2m", "precipitation", "wind_speed_10m", "wind_gusts_10m", "weather_code",
    "visibility", "cloud_cover",
)
ROUTE_EVERY_KM = 25.0
MAX_ROUTE_SAMPLES = 80
FORECAST_HORIZON_S = forecastgrid.FORECAST_DAYS * 86400

CACHE_TTL_S = 3600.0
CACHE_MAX = 64
EARTH_RADIUS_KM = 6371.0088

UNAVAILABLE = (
    "The Open-Meteo forecast for this place did not load (no network, or the service is "
    "down); try again in a minute."
)
ENSEMBLE_UNAVAILABLE = "The ECMWF ensemble did not load, so there is no spread band this time."
PAST_HORIZON = "That time is past the 16-day forecast."

#: WMO weather codes as Open-Meteo reports them.
WEATHER_WORDS = {
    0: "Clear", 1: "Mainly clear", 2: "Partly cloudy", 3: "Overcast", 45: "Fog",
    48: "Freezing fog", 51: "Light drizzle", 53: "Drizzle", 55: "Heavy drizzle",
    56: "Freezing drizzle", 57: "Heavy freezing drizzle", 61: "Light rain", 63: "Rain",
    65: "Heavy rain", 66: "Freezing rain", 67: "Heavy freezing rain", 71: "Light snow",
    73: "Snow", 75: "Heavy snow", 77: "Snow grains", 80: "Rain showers", 81: "Heavy showers",
    82: "Violent showers", 85: "Snow showers", 86: "Heavy snow showers", 95: "Thunderstorm",
    96: "Thunderstorm with hail", 99: "Thunderstorm with heavy hail",
}
_WARN_CODES = {48, 56, 57, 66, 67, 75, 82, 86, 95, 96, 99}
_WATCH_CODES = {45, 55, 63, 65, 71, 73, 77, 81, 85}

_cache: dict[tuple[Any, ...], tuple[float, dict[str, Any]]] = {}


def clear_cache() -> None:
    """Forget every cached answer (tests)."""
    _cache.clear()


def _cached(key: tuple[Any, ...]) -> dict[str, Any] | None:
    hit = _cache.get(key)
    if hit is not None and time.monotonic() - hit[0] < CACHE_TTL_S:
        return hit[1]
    return None


def _keep(key: tuple[Any, ...], value: dict[str, Any]) -> None:
    while len(_cache) >= CACHE_MAX:
        _cache.pop(next(iter(_cache)))
    _cache[key] = (time.monotonic(), value)


def _num(raw: object) -> float | None:
    if isinstance(raw, bool) or not isinstance(raw, int | float):
        return None
    v = float(raw)
    return v if math.isfinite(v) else None


def _iso(epoch: int) -> str:
    return datetime.fromtimestamp(epoch, tz=UTC).strftime("%Y-%m-%dT%H:%MZ")


def _epochs(hourly: dict[str, Any]) -> list[int] | None:
    times = hourly.get("time")
    if not isinstance(times, list) or not times:
        return None
    out = []
    for t in times:
        if isinstance(t, bool) or not isinstance(t, int):
            return None
        out.append(t)
    return out


def _series(hourly: dict[str, Any], key: str, n: int) -> list[float | None] | None:
    raw = hourly.get(key)
    if not isinstance(raw, list) or len(raw) != n:
        return None
    return [_num(v) for v in raw]


def parse_models(
    data: object, models: Sequence[str]
) -> dict[str, Any] | None:
    """Open-Meteo's multi-model answer as ``{"times", "series": {model: {variable: [...]}}}``.

    With one model Open-Meteo leaves the variable names bare; with several it
    suffixes each with ``_<model>``.
    """
    if not isinstance(data, dict) or not isinstance(data.get("hourly"), dict):
        return None
    hourly = data["hourly"]
    epochs = _epochs(hourly)
    if epochs is None:
        return None
    series: dict[str, dict[str, list[float | None]]] = {}
    for model in models:
        got: dict[str, list[float | None]] = {}
        for var in POINT_VARIABLES:
            key = var if len(models) == 1 else f"{var}_{model}"
            col = _series(hourly, key, len(epochs))
            if col is not None:
                got[var] = col
        if got:
            series[model] = got
    if not series:
        return None
    out: dict[str, Any] = {"times": [_iso(e) for e in epochs], "series": series}
    elev = _num(data.get("elevation"))
    if elev is not None:
        out["elevation_m"] = round(elev)
    return out


def percentile(values: Sequence[float], q: float) -> float:
    """The ``q``-th percentile of ``values`` (linear between the two nearest ranks)."""
    xs = sorted(values)
    if not xs:
        raise ValueError("no values")
    rank = (len(xs) - 1) * q / 100.0
    lo = math.floor(rank)
    hi = min(len(xs) - 1, lo + 1)
    return xs[lo] + (xs[hi] - xs[lo]) * (rank - lo)


def parse_ensemble(data: object) -> dict[str, Any] | None:
    """The ensemble answer cut to the 10th, 50th and 90th percentile per hour."""
    if not isinstance(data, dict) or not isinstance(data.get("hourly"), dict):
        return None
    hourly = data["hourly"]
    epochs = _epochs(hourly)
    if epochs is None:
        return None
    out: dict[str, Any] = {"model": ENSEMBLE_MODEL, "times": [_iso(e) for e in epochs]}
    members = 0
    for var in ("temperature_2m", "precipitation"):
        cols = [
            col
            for key in hourly
            if key == var or key.startswith(var + "_member")
            for col in [_series(hourly, key, len(epochs))]
            if col is not None
        ]
        if not cols:
            return None
        members = max(members, len(cols))
        bands: dict[str, list[float | None]] = {f"p{q}": [] for q in PERCENTILES}
        for i in range(len(epochs)):
            here: list[float] = []
            for c in cols:
                v = c[i]
                if v is not None:
                    here.append(v)
            # Half the members missing at an hour is not a spread worth drawing.
            ok = bool(here) and len(here) * 2 >= len(cols)
            for q in PERCENTILES:
                bands[f"p{q}"].append(round(percentile(here, q), 2) if ok else None)
        out[var] = bands
    out["members"] = members
    return out


def parse_sounding(data: object) -> dict[str, Any] | None:
    """One hour's pressure levels, lowest first, each flagged when it is under the ground."""
    if not isinstance(data, dict) or not isinstance(data.get("hourly"), dict):
        return None
    hourly = data["hourly"]
    epochs = _epochs(hourly)
    if epochs is None:
        return None
    elev = _num(data.get("elevation"))
    levels = []
    for hpa in LEVELS:
        row: dict[str, Any] = {"hpa": hpa}
        for field, key in zip(LEVEL_FIELDS, ("t", "td", "wind_kmh", "wind_dir", "z_m"),
                              strict=True):
            col = _series(hourly, f"{field}_{hpa}hPa", len(epochs))
            row[key] = col[0] if col else None
        if row["t"] is None:
            continue
        row["below_ground"] = bool(elev is not None and row["z_m"] is not None
                                   and row["z_m"] < elev)
        levels.append(row)
    if not levels:
        return None
    out: dict[str, Any] = {"time": _iso(epochs[0]), "levels": levels}
    if elev is not None:
        out["elevation_m"] = round(elev)
    return out


# ---------------------------------------------------------------- route sampling


def _haversine_km(a: Sequence[float], b: Sequence[float]) -> float:
    lon1, lat1, lon2, lat2 = (math.radians(v) for v in (a[0], a[1], b[0], b[1]))
    h = (math.sin((lat2 - lat1) / 2) ** 2
         + math.cos(lat1) * math.cos(lat2) * math.sin((lon2 - lon1) / 2) ** 2)
    return 2 * EARTH_RADIUS_KM * math.asin(min(1.0, math.sqrt(h)))


def route_samples(
    line: Sequence[Sequence[float]],
    distance_m: float,
    duration_s: float,
    depart: int,
    steps: Sequence[tuple[float, float]] = (),
    every_km: float = ROUTE_EVERY_KM,
    max_samples: int = MAX_ROUTE_SAMPLES,
) -> list[dict[str, Any]]:
    """Places along ``line`` ([lon, lat] pairs) every ``every_km``, each with its passage time.

    Distances are the router's (``distance_m``), spread over the drawn line in
    proportion. The time at a distance follows the route's steps
    (``(distance_m, duration_s)`` pairs) when they add up to the route within
    5%, so a slow town and a fast motorway are timed apart; otherwise the pace
    is even. Spacing widens past ``max_samples``. The end is always sampled.
    """
    pts = [(float(p[0]), float(p[1])) for p in line if len(p) >= 2]
    if len(pts) < 2:
        return []
    cum = [0.0]
    for a, b in zip(pts, pts[1:], strict=False):
        cum.append(cum[-1] + _haversine_km(a, b))
    geo_km = cum[-1]
    total_km = distance_m / 1000.0 if distance_m > 0 else geo_km
    if total_km <= 0 or geo_km <= 0:
        return []
    every = max(every_km, total_km / max(1, max_samples - 1))
    marks = [k * every for k in range(int(total_km // every) + 1)]
    if total_km - marks[-1] > 1e-6:
        marks.append(total_km)

    step_d = sum(d for d, _ in steps)
    step_t = sum(t for _, t in steps)
    use_steps = (
        bool(steps) and duration_s > 0 and abs(step_d / 1000.0 - total_km) <= 0.05 * total_km
        and abs(step_t - duration_s) <= 0.05 * duration_s
    )
    knots = [(0.0, 0.0)]
    if use_steps:
        for d, t in steps:
            knots.append((knots[-1][0] + d / 1000.0, knots[-1][1] + t))

    def time_at(km: float) -> float:
        if not use_steps:
            return duration_s * km / total_km
        for (d0, t0), (d1, t1) in zip(knots, knots[1:], strict=False):
            if km <= d1 or (d1, t1) == knots[-1]:
                f = 0.0 if d1 <= d0 else min(1.0, max(0.0, (km - d0) / (d1 - d0)))
                return t0 + (t1 - t0) * f
        return duration_s  # pragma: no cover

    out = []
    seg = 0
    for km in marks:
        g = km * geo_km / total_km
        while seg < len(cum) - 2 and cum[seg + 1] < g:
            seg += 1
        span = cum[seg + 1] - cum[seg]
        f = 0.0 if span <= 0 else min(1.0, max(0.0, (g - cum[seg]) / span))
        (lon0, lat0), (lon1, lat1) = pts[seg], pts[seg + 1]
        dlon = lon1 - lon0
        if dlon > 180:
            dlon -= 360
        elif dlon < -180:
            dlon += 360
        lon = (lon0 + dlon * f + 180.0) % 360.0 - 180.0
        epoch = int(round(depart + time_at(km)))
        out.append({"km": round(km, 1), "lat": round(lat0 + (lat1 - lat0) * f, 4),
                    "lon": round(lon, 4), "epoch": epoch, "time": _iso(epoch)})
    return out


def route_level(sample: dict[str, Any]) -> str:
    """``warn``, ``watch`` or ``ok`` for a sample's driving weather."""
    code = sample.get("weather_code")
    gust = sample.get("wind_gusts_10m")
    vis = sample.get("visibility")
    rain = sample.get("precipitation")
    temp = sample.get("temperature_2m")
    if (code in _WARN_CODES or (gust is not None and gust >= 70)
            or (vis is not None and vis < 1000)):
        return "warn"
    if (code in _WATCH_CODES or (gust is not None and gust >= 50)
            or (vis is not None and vis < 5000) or (rain is not None and rain >= 1.0)
            or (temp is not None and temp <= 1.0 and rain is not None and rain > 0)):
        return "watch"
    return "ok"


def _hour_floor(epoch: int) -> int:
    return epoch - epoch % 3600


def _hour_text(epoch: int) -> str:
    return datetime.fromtimestamp(epoch, tz=UTC).strftime("%Y-%m-%dT%H:%M")


def pick_route_hours(data: object, samples: list[dict[str, Any]]) -> list[dict[str, Any]] | None:
    """Each sample with the values of its hour of passage from the multi-place answer."""
    blocks = data if isinstance(data, list) else [data]
    if len(blocks) != len(samples):
        return None
    out = []
    for sample, block in zip(samples, blocks, strict=True):
        hourly = block.get("hourly") if isinstance(block, dict) else None
        if not isinstance(hourly, dict):
            return None
        epochs = _epochs(hourly)
        if epochs is None:
            return None
        want = _hour_floor(sample["epoch"] + 1800)
        row = dict(sample)
        if want in epochs:
            i = epochs.index(want)
            for var in ROUTE_VARIABLES:
                col = _series(hourly, var, len(epochs))
                row[var] = col[i] if col else None
            code = row.get("weather_code")
            if code is not None:
                row["weather_code"] = int(code)
            row["words"] = WEATHER_WORDS.get(row.get("weather_code") or -1, "")
        else:
            for var in ROUTE_VARIABLES:
                row[var] = None
            row["words"] = "past the 16-day forecast"
        row["level"] = route_level(row)
        out.append(row)
    return out


# ---------------------------------------------------------------- fetching


def _models_param(models: Sequence[str]) -> list[str]:
    return ["best_match" if m == "best" else m for m in models]


def point_url(lat: float, lon: float, models: Sequence[str]) -> str:
    return (
        f"{forecastgrid.OPEN_METEO_URL}?latitude={lat:g}&longitude={lon:g}"
        f"&hourly={','.join(POINT_VARIABLES)}&models={','.join(_models_param(models))}"
        f"&forecast_days={forecastgrid.FORECAST_DAYS}&timezone=GMT&timeformat=unixtime"
    )


def ensemble_url(lat: float, lon: float) -> str:
    return (
        f"{ENSEMBLE_URL}?latitude={lat:g}&longitude={lon:g}&hourly=temperature_2m,precipitation"
        f"&models={ENSEMBLE_MODEL}&forecast_days={ENSEMBLE_DAYS}&timezone=GMT&timeformat=unixtime"
    )


def sounding_url(lat: float, lon: float, hour: int, model: str) -> str:
    names = ",".join(f"{f}_{p}hPa" for p in LEVELS for f in LEVEL_FIELDS)
    url = (
        f"{forecastgrid.OPEN_METEO_URL}?latitude={lat:g}&longitude={lon:g}&hourly={names}"
        f"&start_hour={_hour_text(hour)}&end_hour={_hour_text(hour)}"
        "&timezone=GMT&timeformat=unixtime"
    )
    if model != "best":
        url += f"&models={model}"
    return url


def route_url(samples: Sequence[dict[str, Any]], start: int, end: int) -> str:
    lats = ",".join(f"{s['lat']:g}" for s in samples)
    lons = ",".join(f"{s['lon']:g}" for s in samples)
    return (
        f"{forecastgrid.OPEN_METEO_URL}?latitude={lats}&longitude={lons}"
        f"&hourly={','.join(ROUTE_VARIABLES)}&start_hour={_hour_text(start)}"
        f"&end_hour={_hour_text(end)}&timezone=GMT&timeformat=unixtime"
    )


def _refusal(units: int) -> dict[str, Any] | None:
    refused = forecastgrid.spend(units, "point")
    if refused is None:
        return None
    out: dict[str, Any] = {"error": refused[0]}
    if refused[1] > 0:
        out["retry_after_s"] = refused[1]
    return out


def _fail(status: int) -> str:
    return forecastgrid.RATE_LIMITED if status == 429 else UNAVAILABLE


async def _ensemble(lat: float, lon: float) -> dict[str, Any] | None:
    key = ("ens", lat, lon)
    hit = _cached(key)
    if hit is not None:
        return hit
    units = forecastgrid.call_units(1, 2 * ENSEMBLE_MEMBERS, ENSEMBLE_DAYS)
    if _refusal(units) is not None:
        return None
    status, data = await forecastgrid.fetch_open_meteo(ensemble_url(lat, lon))
    parsed = parse_ensemble(data) if status == 200 else None
    if parsed is not None:
        _keep(key, parsed)
    return parsed


async def point_forecast(lat: float, lon: float, models: Sequence[str]) -> dict[str, Any]:
    """Hourly series per model for 16 days plus the ensemble band, or a sentence."""
    lat, lon = round(lat, 2), round(lon, 2)
    out: dict[str, Any] = {
        "lat": lat, "lon": lon, "models": list(models),
        "model_labels": {m: forecastgrid.MODELS[m].label for m in models},
        "attribution": forecastgrid.ATTRIBUTION,
        "source": "Open-Meteo forecast and ensemble APIs",
    }
    key = ("point", lat, lon, tuple(models))
    parsed = _cached(key)
    if parsed is None:
        units = forecastgrid.call_units(1, len(POINT_VARIABLES) * len(models),
                                        forecastgrid.FORECAST_DAYS)
        refused = _refusal(units)
        if refused is not None:
            return {**out, **refused}
        status, data = await forecastgrid.fetch_open_meteo(point_url(lat, lon, models))
        parsed = parse_models(data, _models_param(models)) if status == 200 else None
        if parsed is None:
            out["error"] = _fail(status)
            return out
        parsed["series"] = {
            m: parsed["series"][p]
            for m, p in zip(models, _models_param(models), strict=True)
            if p in parsed["series"]
        }
        parsed["fetched"] = datetime.now(UTC).strftime("%Y-%m-%dT%H:%MZ")
        _keep(key, parsed)
    out.update(parsed)
    ensemble, runs = await asyncio.gather(
        _ensemble(lat, lon), asyncio.gather(*(forecastgrid.model_run(m) for m in models))
    )
    out["ensemble"] = ensemble
    if ensemble is None:
        out["ensemble_error"] = ENSEMBLE_UNAVAILABLE
    out["model_runs"] = {m: r["model_run"] for m, r in zip(models, runs, strict=True)
                         if r.get("model_run")}
    return out


async def sounding(lat: float, lon: float, when: datetime, model: str) -> dict[str, Any]:
    """Pressure levels at the place for the hour nearest ``when``, or a sentence."""
    lat, lon = round(lat, 2), round(lon, 2)
    hour = _hour_floor(int(when.timestamp()) + 1800)
    out: dict[str, Any] = {"lat": lat, "lon": lon, "model": model,
                           "model_label": forecastgrid.MODELS[model].label,
                           "attribution": forecastgrid.ATTRIBUTION}
    if hour - time.time() > FORECAST_HORIZON_S:
        out["error"] = PAST_HORIZON
        return out
    key = ("sounding", lat, lon, hour, model)
    parsed = _cached(key)
    if parsed is None:
        refused = _refusal(forecastgrid.call_units(1, len(LEVELS) * len(LEVEL_FIELDS), 1))
        if refused is not None:
            return {**out, **refused}
        status, data = await forecastgrid.fetch_open_meteo(sounding_url(lat, lon, hour, model))
        parsed = parse_sounding(data) if status == 200 else None
        if parsed is None:
            if status == 400 and model != "best":
                info = forecastgrid.MODELS[model]
                out["error"] = forecastgrid.NO_COVERAGE.format(label=info.label, area=info.area)
            else:
                out["error"] = _fail(status)
            return out
        _keep(key, parsed)
    out.update(parsed)
    return out


async def route_weather(
    line: Sequence[Sequence[float]],
    distance_m: float,
    duration_s: float,
    depart: datetime | None,
    steps: Sequence[tuple[float, float]] = (),
) -> dict[str, Any]:
    """Weather at each route sample at the hour it is passed, or a sentence."""
    start = int((depart or datetime.now(UTC)).timestamp())
    samples = route_samples(line, distance_m, duration_s, start, steps)
    out: dict[str, Any] = {"samples": [], "every_km": 0.0,
                           "attribution": forecastgrid.ATTRIBUTION,
                           "depart": _iso(start), "arrive": _iso(start + int(duration_s))}
    if not samples:
        out["error"] = "The route has no line to sample."
        return out
    out["every_km"] = round(samples[1]["km"] - samples[0]["km"], 1) if len(samples) > 1 else 0.0
    first = _hour_floor(samples[0]["epoch"])
    if first - time.time() > FORECAST_HORIZON_S:
        out["error"] = PAST_HORIZON
        return out
    last = min(_hour_floor(samples[-1]["epoch"] + 1800),
               _hour_floor(int(time.time()) + FORECAST_HORIZON_S - 3600))
    last = max(first, last)
    key = ("route", tuple((s["lat"], s["lon"], s["epoch"] // 3600) for s in samples))
    hit = _cached(key)
    if hit is not None:
        return {**out, **hit}
    days = (last - first) / 86400 + 1 / 24
    refused = _refusal(forecastgrid.call_units(len(samples), len(ROUTE_VARIABLES), days))
    if refused is not None:
        return {**out, **refused}
    status, data = await forecastgrid.fetch_open_meteo(route_url(samples, first, last))
    picked = pick_route_hours(data, samples) if status == 200 else None
    if picked is None:
        out["error"] = _fail(status)
        return out
    found = {"samples": picked}
    _keep(key, found)
    return {**out, **found}


def parse_when(text: str | None) -> datetime:
    """An ISO time (Z or offset; naive is UTC), or now."""
    if not text:
        return datetime.now(UTC)
    stamp = datetime.fromisoformat(text.replace("Z", "+00:00"))
    return stamp if stamp.tzinfo else stamp.replace(tzinfo=UTC)


def within_forecast(when: datetime) -> bool:
    """Not more than two days back nor past the 16-day horizon."""
    now = datetime.now(UTC)
    return now - timedelta(days=2) <= when <= now + timedelta(days=forecastgrid.FORECAST_DAYS)
