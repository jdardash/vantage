"""Observing conditions for the night sky: clouds, seeing, transparency, Moon, darkness.

``GET /api/observing?lat=&lon=`` answers the next 72 hours in 3-hour steps:

* cloud cover in three layers (low, mid, high) and in total, from the Open-Meteo
  forecast API (CC BY 4.0, free for non-commercial use, one call per place);
* astronomical seeing (arcseconds) and transparency (extinction in magnitudes)
  from 7Timer! ASTRO (www.7timer.info, free for non-commercial use). Both are
  model estimates: 7Timer derives them from NOAA GFS output by the method of
  Ye (2011, PASP 123, 113), and they are labelled as estimates everywhere;
* the Sun's and the Moon's altitude and the Moon's illuminated fraction,
  computed here (the Sun from ``sda.passes``, the Moon from the main terms of
  Meeus, Astronomical Algorithms, chapter 47, about 0.05 degrees);
* the astronomical darkness windows (Sun below -18 degrees);
* a 0 to 100 score per step whose formula is returned with it (``SCORE_FORMULA``).

The light pollution half reads the World Atlas of Artificial Night Sky
Brightness (Falchi et al. 2016, doi:10.5880/GFZ.1.4.2016.001, CC BY-NC 4.0),
converted once by ``scripts/build_lightpollution.py`` into a byte grid and a
tile pyramid under ``SDA_LIGHT_DIR``. Neither is committed. The atlas gives the
artificial zenith brightness; the natural sky is Falchi et al.'s 174 ucd/m2
(22.0 mag/arcsec2), so ``SQM = 22.0 - 2.5 log10((A + 174) / 174)``. Bortle
classes come from that SQM through the approximate SQM column of the Bortle
scale (darkskiesawareness.org nomogram, as tabled on Wikipedia's Bortle scale
page); the card also names Falchi et al.'s own level (their Table 1, ratio of
artificial to natural brightness in twofold steps).

The dark-sky finder picks the darkest place within 100 km by road: the darkest
atlas cell in each of 24 sectors around the start, each snapped to the road
network by one OSRM table call on the FOSSGIS server that ``sda.directions``
uses, the darkest snapped point whose road distance is within the limit wins.

Fair use: 7Timer and Open-Meteo answers are cached per 0.1 degree place (3 h and
1 h) and each source has its own daily cap (``DAILY_7TIMER``, ``DAILY_OPEN_METEO``)
so this feature never eats the forecast layers' share of Open-Meteo's free
allowance. Every call waits its turn per host through ``sda.hostthrottle``. A
failure is a sentence in ``errors``, never an empty answer without a reason.
"""

from __future__ import annotations

import json
import math
import os
import struct
import time
import zlib
from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from functools import lru_cache
from pathlib import Path
from typing import Any

import httpx
import numpy as np

from sda import directions, hostthrottle
from sda.passes import Observer, look_angles, solar_position_eci_km, sun_elevation_deg
from sda.propagator import datetime_to_jd

SEVEN_TIMER_URL = "https://www.7timer.info/bin/astro.php"
SEVEN_TIMER_HOST = "www.7timer.info"
OPEN_METEO_URL = "https://api.open-meteo.com/v1/forecast"
OPEN_METEO_HOST = "api.open-meteo.com"
USER_AGENT = "vantage/0.2 (worldview observing conditions)"
TIMEOUT_S = 20.0

HOURS = 72
STEP_HOURS = 3
PLACE_DEG = 0.1  # cache cell for the fetched forecasts
TTL_7TIMER_S = 3 * 3600.0
TTL_OPEN_METEO_S = 3600.0
DAILY_7TIMER = 300
DAILY_OPEN_METEO = 150
CACHE_MAX = 256

ASTRO_DARK_DEG = -18.0
NAUTICAL_DEG = -12.0
NATURAL_UCD = 174.0  # Falchi et al. 2016: natural sky 22.0 mag/arcsec2 = 174 ucd/m2
NATURAL_SQM = 22.0
FINDER_KM = 100.0
FINDER_SECTORS = 12

SEVEN_TIMER_SOURCE = "7Timer! ASTRO (www.7timer.info), from NOAA GFS"
SEVEN_TIMER_ATTRIBUTION = (
    "Seeing and transparency: 7Timer! ASTRO (Ye 2011, PASP 123, 113), free for "
    "non-commercial use"
)
OPEN_METEO_SOURCE = "Open-Meteo forecast API, best-match models"
OPEN_METEO_ATTRIBUTION = "Cloud layers: Open-Meteo.com (CC BY 4.0)"
ASTRONOMY_SOURCE = (
    "Sun: Vallado low-precision series (sda.passes); Moon: Meeus, Astronomical "
    "Algorithms, chapter 47 main terms; both computed here"
)
ATLAS_ATTRIBUTION = (
    "Light pollution: Falchi et al. 2016, The New World Atlas of Artificial Night Sky "
    "Brightness, Science Advances 2:e1600377, data doi:10.5880/GFZ.1.4.2016.001 "
    "(CC BY-NC 4.0)"
)
BLACK_MARBLE_ATTRIBUTION = "Night lights: NASA Black Marble (VIIRS), via NASA GIBS"

SEEING_METHOD = (
    "Estimate: 7Timer! derives seeing from GFS wind shear and temperature profiles "
    "(Ye 2011); it is a model value for the 3-hour step, not a measurement"
)
TRANSPARENCY_METHOD = (
    "Estimate: 7Timer! derives transparency (extinction, magnitudes per airmass) from "
    "GFS humidity and cloud profiles (Ye 2011); lower is clearer"
)
CLOUD_METHOD = (
    "Open-Meteo model cloud cover at the step's hour: low (below about 3 km), mid "
    "(3 to 8 km) and high (above 8 km); 7Timer's total is used when Open-Meteo has none"
)
SCORE_FORMULA = (
    "score = 100 x D x (1 - C) x (0.6 + 0.2 x S + 0.2 x T) x (1 - 0.5 x M), where "
    "D = darkness (1 with the Sun below -18 deg, 0 above -12 deg, linear between), "
    "C = total cloud fraction, S = (8 - seeing index) / 7, T = (8 - transparency index) / 7 "
    "(0.5 when unknown), M = the Moon's illuminated fraction while it is up, else 0"
)

UNAVAILABLE_7TIMER = (
    "7Timer! did not answer, so seeing and transparency are missing; try again in a few "
    "minutes."
)
UNAVAILABLE_OPEN_METEO = (
    "The Open-Meteo cloud forecast did not load (no network, or the service is down); "
    "7Timer's total cloud is used instead."
)
RATE_LIMITED_OPEN_METEO = (
    "Open-Meteo's free allowance is used up for the moment (HTTP 429); 7Timer's total "
    "cloud is used instead."
)
BUDGET_7TIMER = (
    "Today's share of 7Timer! requests for observing conditions is used; it resets at "
    "00:00 UTC. Places already checked today still work."
)
BUDGET_OPEN_METEO = (
    "Today's share of Open-Meteo's free allowance for observing conditions is used; it "
    "resets at 00:00 UTC. 7Timer's total cloud is used instead."
)
ATLAS_MISSING = (
    "The light pollution atlas is not built on this machine. Build it once with "
    "python scripts/build_lightpollution.py (downloads 653 MB from GFZ Data Services, "
    "CC BY-NC 4.0); until then the layer shows NASA Black Marble night lights."
)
OUTSIDE_ATLAS = (
    "The light pollution atlas covers 60 S to 85 N; this place is outside it."
)

# 7Timer! ASTRO value tables (www.7timer.info/doc.php, "Definition of API Output Value").
CLOUD_PCT: dict[int, tuple[float, float]] = {
    1: (0, 6), 2: (6, 19), 3: (19, 31), 4: (31, 44), 5: (44, 56),
    6: (56, 69), 7: (69, 81), 8: (81, 94), 9: (94, 100),
}
SEEING_ARCSEC: dict[int, tuple[float, float | None]] = {
    1: (0.0, 0.5), 2: (0.5, 0.75), 3: (0.75, 1.0), 4: (1.0, 1.25),
    5: (1.25, 1.5), 6: (1.5, 2.0), 7: (2.0, 2.5), 8: (2.5, None),
}
TRANSPARENCY_MAG: dict[int, tuple[float, float | None]] = {
    1: (0.0, 0.3), 2: (0.3, 0.4), 3: (0.4, 0.5), 4: (0.5, 0.6),
    5: (0.6, 0.7), 6: (0.7, 0.85), 7: (0.85, 1.0), 8: (1.0, None),
}

# Bortle classes from total zenith brightness (SQM, mag/arcsec2): the approximate SQM
# column of the Bortle scale (darkskiesawareness.org nomogram via Wikipedia). Each row
# is (label, title, lowest SQM in the class, colour). Classes 8 and 9 share "< 18.0".
BORTLE: tuple[tuple[str, str, float, str], ...] = (
    ("1", "Excellent dark-sky site", 21.75, "#000000"),
    ("2", "Typical truly dark site", 21.6, "#4d4d4d"),
    ("3", "Rural sky", 21.3, "#1f3fa8"),
    ("4", "Brighter rural", 20.8, "#2e8b2e"),
    ("4.5", "Semi-suburban or transition sky", 20.3, "#9acd32"),
    ("5", "Suburban sky", 19.25, "#f2e21c"),
    ("6", "Bright suburban sky", 18.5, "#f28c1c"),
    ("7", "Suburban or urban transition", 18.0, "#e0281c"),
    ("8 to 9", "City or inner-city sky", -math.inf, "#ffffff"),
)
#: Tile alpha: no data, class 1, every brighter class.
TILE_ALPHA = (0, 110, 200)

# Falchi et al. 2016 Table 1: ratio of artificial to natural brightness, upper bound,
# and the level's colour in their maps.
FALCHI_LEVELS: tuple[tuple[float, str], ...] = (
    (0.01, "black"), (0.02, "dark gray"), (0.04, "gray"), (0.08, "dark blue"),
    (0.16, "blue"), (0.32, "light blue"), (0.64, "dark green"), (1.28, "green"),
    (2.56, "yellow"), (5.12, "orange"), (10.2, "red"), (20.5, "magenta"),
    (41.0, "pink"), (math.inf, "white"),
)

# Byte encoding of the atlas grid: code 0 is no data or no artificial light,
# otherwise brightness_mcd = 10 ** (code / CODE_SCALE - CODE_OFFSET).
CODE_SCALE = 40.0
CODE_OFFSET = 4.0
ATLAS_HEADER = "lightpollution.json"
ATLAS_DATA = "lightpollution.u8"
TILE_SIZE = 256
LIGHT_DIR_ENV = "SDA_LIGHT_DIR"

# Swapped by the tests for an httpx.MockTransport.
_transport: httpx.AsyncBaseTransport | None = None


# --------------------------------------------------------------------------
# Small helpers
# --------------------------------------------------------------------------


def _iso(t: datetime) -> str:
    return t.astimezone(UTC).strftime("%Y-%m-%dT%H:%MZ")


def _num(v: Any) -> float | None:
    if isinstance(v, bool) or not isinstance(v, (int, float)):
        return None
    f = float(v)
    if not math.isfinite(f) or f <= -9999:
        return None
    return f


def _index(v: Any, table: Mapping[int, Any]) -> int | None:
    f = _num(v)
    if f is None:
        return None
    i = int(round(f))
    return i if i in table else None


def round_place(lat: float, lon: float) -> tuple[float, float]:
    """The cache cell for fetched forecasts (0.1 degree)."""
    lon = ((lon + 180.0) % 360.0) - 180.0
    plat = round(round(lat / PLACE_DEG) * PLACE_DEG, 1)
    return plat, round(round(lon / PLACE_DEG) * PLACE_DEG, 1)


# --------------------------------------------------------------------------
# 7Timer! ASTRO and Open-Meteo parsing
# --------------------------------------------------------------------------


def parse_7timer(data: Any) -> dict[str, Any] | None:
    """7Timer! ASTRO JSON to steps keyed by UTC time, or None when it is not one.

    Each step: ``time`` (ISO), ``cloud_index`` and ``cloud_pct`` [low, high],
    ``seeing_index`` and ``seeing_arcsec`` [low, high or None], ``transparency_index``
    and ``transparency_mag`` [low, high or None], ``rh2m_index``, ``temp_c``,
    ``wind_dir``, ``wind_index``, ``prec_type``. Missing values are None.
    """
    if not isinstance(data, Mapping):
        return None
    init = data.get("init")
    series = data.get("dataseries")
    if not isinstance(init, str) or len(init) != 10 or not isinstance(series, list):
        return None
    try:
        t0 = datetime.strptime(init, "%Y%m%d%H").replace(tzinfo=UTC)
    except ValueError:
        return None
    steps: list[dict[str, Any]] = []
    for row in series:
        if not isinstance(row, Mapping):
            continue
        tp = _num(row.get("timepoint"))
        if tp is None:
            continue
        cloud = _index(row.get("cloudcover"), CLOUD_PCT)
        seeing = _index(row.get("seeing"), SEEING_ARCSEC)
        transp = _index(row.get("transparency"), TRANSPARENCY_MAG)
        raw_wind = row.get("wind10m")
        wind: Mapping[str, Any] = raw_wind if isinstance(raw_wind, Mapping) else {}
        steps.append({
            "time": _iso(t0 + timedelta(hours=tp)),
            "cloud_index": cloud,
            "cloud_pct": list(CLOUD_PCT[cloud]) if cloud else None,
            "seeing_index": seeing,
            "seeing_arcsec": list(SEEING_ARCSEC[seeing]) if seeing else None,
            "transparency_index": transp,
            "transparency_mag": list(TRANSPARENCY_MAG[transp]) if transp else None,
            "rh2m_index": _num(row.get("rh2m")),
            "temp_c": _num(row.get("temp2m")),
            "wind_dir": wind.get("direction") if isinstance(wind.get("direction"), str) else None,
            "wind_index": _num(wind.get("speed")),
            "prec_type": row.get("prec_type") if isinstance(row.get("prec_type"), str) else None,
        })
    if not steps:
        return None
    return {"init": _iso(t0), "steps": steps}


def parse_open_meteo(data: Any) -> dict[str, dict[str, float | None]] | None:
    """Open-Meteo hourly clouds to {ISO hour: {low, mid, high, total}} in percent."""
    if not isinstance(data, Mapping):
        return None
    hourly = data.get("hourly")
    if not isinstance(hourly, Mapping) or not isinstance(hourly.get("time"), list):
        return None
    out: dict[str, dict[str, float | None]] = {}
    names = {"low": "cloud_cover_low", "mid": "cloud_cover_mid", "high": "cloud_cover_high",
             "total": "cloud_cover"}
    cols: dict[str, list[Any]] = {}
    for k, name in names.items():
        col = hourly.get(name)
        cols[k] = col if isinstance(col, list) else []
    for i, stamp in enumerate(hourly["time"]):
        if not isinstance(stamp, str):
            continue
        try:
            t = datetime.fromisoformat(stamp).replace(tzinfo=UTC)
        except ValueError:
            continue
        row: dict[str, float | None] = {}
        for k, col in cols.items():
            v = _num(col[i]) if i < len(col) else None
            row[k] = None if v is None or v < 0 or v > 100 else v
        out[_iso(t)] = row
    return out or None


# --------------------------------------------------------------------------
# Sun and Moon
# --------------------------------------------------------------------------

# Meeus table 47.A (longitude in 1e-6 deg, distance in 1e-3 km) and 47.B (latitude),
# the terms above 4000 and 3000 units: arguments are multiples of D, M, M', F.
_LR = (
    (0, 0, 1, 0, 6288774, -20905355), (2, 0, -1, 0, 1274027, -3699111),
    (2, 0, 0, 0, 658314, -2955968), (0, 0, 2, 0, 213618, -569925),
    (0, 1, 0, 0, -185116, 48888), (0, 0, 0, 2, -114332, -3149),
    (2, 0, -2, 0, 58793, 246158), (2, -1, -1, 0, 57066, -152138),
    (2, 0, 1, 0, 53322, -170733), (2, -1, 0, 0, 45758, -204586),
    (0, 1, -1, 0, -40923, -129620), (1, 0, 0, 0, -34720, 108743),
    (0, 1, 1, 0, -30383, 104755), (2, 0, 0, -2, 15327, 10321),
    (0, 0, 1, 2, -12528, 0), (0, 0, 1, -2, 10980, 79661),
    (4, 0, -1, 0, 10675, -34782), (0, 0, 3, 0, 10034, -23210),
    (4, 0, -2, 0, 8548, -21636), (2, 1, -1, 0, -7888, 24208),
    (2, 1, 0, 0, -6766, 30824), (1, 0, -1, 0, -5163, -8379),
    (1, 1, 0, 0, 4987, -16675), (2, -1, 1, 0, 4036, -12831),
)
_B = (
    (0, 0, 0, 1, 5128122), (0, 0, 1, 1, 280602), (0, 0, 1, -1, 277693),
    (2, 0, 0, -1, 173237), (2, 0, -1, 1, 55413), (2, 0, -1, -1, 46271),
    (2, 0, 0, 1, 32573), (0, 0, 2, 1, 17198), (2, 0, 1, -1, 9266),
    (0, 0, 2, -1, 8822), (2, -1, 0, -1, 8216), (2, 0, -2, -1, 4324),
    (2, 0, 1, 1, 4200),
)


def moon_ecliptic(when: datetime) -> tuple[float, float, float]:
    """Geocentric ecliptic longitude and latitude (degrees, of date) and distance (km)."""
    jd, fr = datetime_to_jd(when)
    t = ((jd - 2451545.0) + fr) / 36525.0
    lp = 218.3164477 + 481267.88123421 * t
    d = math.radians((297.8501921 + 445267.1114034 * t) % 360.0)
    m = math.radians((357.5291092 + 35999.0502909 * t) % 360.0)
    mp = math.radians((134.9633964 + 477198.8675055 * t) % 360.0)
    f = math.radians((93.2720950 + 483202.0175233 * t) % 360.0)
    e = 1.0 - 0.002516 * t - 0.0000074 * t * t
    sl = 0.0
    sr = 0.0
    for cd, cm, cmp_, cf, cl, cr in _LR:
        arg = cd * d + cm * m + cmp_ * mp + cf * f
        k = e ** abs(cm)
        sl += cl * k * math.sin(arg)
        sr += cr * k * math.cos(arg)
    sb = 0.0
    for cd, cm, cmp_, cf, cb in _B:
        arg = cd * d + cm * m + cmp_ * mp + cf * f
        sb += cb * (e ** abs(cm)) * math.sin(arg)
    lon = (lp + sl / 1e6) % 360.0
    lat = sb / 1e6
    dist = 385000.56 + sr / 1000.0
    return lon, lat, dist


def moon_position_eci_km(when: datetime) -> np.ndarray:
    """The Moon's geocentric position, mean equator and equinox of date, km (ECI)."""
    lon, lat, dist = moon_ecliptic(when)
    jd, fr = datetime_to_jd(when)
    t = ((jd - 2451545.0) + fr) / 36525.0
    eps = math.radians(23.439291 - 0.0130042 * t)
    lam, beta = math.radians(lon), math.radians(lat)
    x = dist * math.cos(beta) * math.cos(lam)
    y = dist * (math.cos(eps) * math.cos(beta) * math.sin(lam) - math.sin(eps) * math.sin(beta))
    z = dist * (math.sin(eps) * math.cos(beta) * math.sin(lam) + math.cos(eps) * math.sin(beta))
    return np.array([x, y, z])


def moon_illumination(when: datetime) -> tuple[float, bool]:
    """(illuminated fraction 0..1, waxing) from the Sun-Earth-Moon geometry."""
    sun = solar_position_eci_km(when)
    moon = moon_position_eci_km(when)
    rs = float(np.linalg.norm(sun))
    rm = float(np.linalg.norm(moon))
    cos_psi = float(np.dot(sun, moon)) / (rs * rm)
    psi = math.acos(max(-1.0, min(1.0, cos_psi)))
    phase = math.atan2(rs * math.sin(psi), rm - rs * math.cos(psi))
    frac = (1.0 + math.cos(phase)) / 2.0
    # Waxing while the Moon is east of the Sun (its right ascension leads).
    cross_z = float(sun[0] * moon[1] - sun[1] * moon[0])
    return frac, cross_z > 0


def _observer(lat: float, lon: float) -> Observer:
    return Observer(latitude_deg=lat, longitude_deg=lon)


def sun_altitude(lat: float, lon: float, when: datetime) -> float:
    return sun_elevation_deg(_observer(lat, lon), when)


def moon_altitude(lat: float, lon: float, when: datetime) -> float:
    """Topocentric altitude of the Moon's centre (parallax included), degrees."""
    return look_angles(_observer(lat, lon), moon_position_eci_km(when), None, when).elevation_deg


def darkness(sun_alt: float) -> float:
    """1 below -18 degrees (astronomical night), 0 above -12, linear between."""
    if sun_alt <= ASTRO_DARK_DEG:
        return 1.0
    if sun_alt >= NAUTICAL_DEG:
        return 0.0
    return (NAUTICAL_DEG - sun_alt) / (NAUTICAL_DEG - ASTRO_DARK_DEG)


def dark_windows(
    lat: float, lon: float, start: datetime, hours: float = HOURS, step_min: float = 10.0
) -> list[tuple[datetime, datetime]]:
    """Spans in [start, start + hours] with the Sun below -18 degrees, to the minute.

    A scan at ``step_min`` then a bisection of each crossing. A polar night is one
    span covering the whole range; a summer night that never gets dark is none.
    """
    obs = _observer(lat, lon)
    end = start + timedelta(hours=hours)

    def dark(t: datetime) -> bool:
        return sun_elevation_deg(obs, t) < ASTRO_DARK_DEG

    def edge(a: datetime, b: datetime) -> datetime:
        da = dark(a)
        while (b - a) > timedelta(seconds=60):
            mid = a + (b - a) / 2
            if dark(mid) == da:
                a = mid
            else:
                b = mid
        return b

    out: list[tuple[datetime, datetime]] = []
    step = timedelta(minutes=step_min)
    t = start
    was = dark(t)
    opened: datetime | None = start if was else None
    while t < end:
        nxt = min(t + step, end)
        now_dark = dark(nxt)
        if now_dark != was:
            x = edge(t, nxt)
            if now_dark:
                opened = x
            elif opened is not None:
                out.append((opened, x))
                opened = None
            was = now_dark
        t = nxt
    if opened is not None:
        out.append((opened, end))
    return out


# --------------------------------------------------------------------------
# Score
# --------------------------------------------------------------------------


def score(
    sun_alt: float,
    cloud_pct: float | None,
    seeing_index: int | None,
    transparency_index: int | None,
    moon_up: bool,
    moon_fraction: float,
) -> tuple[int, dict[str, float]]:
    """The 0 to 100 observing score and its parts (see ``SCORE_FORMULA``).

    Unknown cloud counts as overcast, so a step with no cloud forecast never
    scores well on astronomy alone.
    """
    d = darkness(sun_alt)
    c = 1.0 if cloud_pct is None else max(0.0, min(1.0, cloud_pct / 100.0))
    s = 0.5 if seeing_index is None else (8 - seeing_index) / 7.0
    tr = 0.5 if transparency_index is None else (8 - transparency_index) / 7.0
    m = max(0.0, min(1.0, moon_fraction)) if moon_up else 0.0
    value = 100.0 * d * (1.0 - c) * (0.6 + 0.2 * s + 0.2 * tr) * (1.0 - 0.5 * m)
    parts = {"D": round(d, 3), "C": round(c, 3), "S": round(s, 3), "T": round(tr, 3),
             "M": round(m, 3)}
    return int(round(value)), parts


# --------------------------------------------------------------------------
# The 72-hour report
# --------------------------------------------------------------------------


def step_times(now: datetime, hours: int = HOURS) -> list[datetime]:
    """3-hourly UTC steps from the last 3-hour boundary at or before ``now``."""
    now = now.astimezone(UTC)
    t0 = now.replace(minute=0, second=0, microsecond=0, hour=now.hour - now.hour % STEP_HOURS)
    return [t0 + timedelta(hours=STEP_HOURS * i) for i in range(hours // STEP_HOURS + 1)]


def build_report(
    lat: float,
    lon: float,
    now: datetime,
    astro: dict[str, Any] | None,
    clouds: dict[str, dict[str, float | None]] | None,
) -> dict[str, Any]:
    """Join the two forecasts with the Sun and the Moon into steps, nights and a score."""
    seven = {s["time"]: s for s in (astro or {}).get("steps", [])}
    steps: list[dict[str, Any]] = []
    obs = _observer(lat, lon)
    for t in step_times(now):
        key = _iso(t)
        sv = seven.get(key)
        om = (clouds or {}).get(key)
        sun_alt = sun_elevation_deg(obs, t)
        moon_alt = look_angles(obs, moon_position_eci_km(t), None, t).elevation_deg
        frac, waxing = moon_illumination(t)
        total = om.get("total") if om else None
        cloud_source = "Open-Meteo"
        if total is None and sv and sv["cloud_pct"]:
            total = sum(sv["cloud_pct"]) / 2.0
            cloud_source = "7Timer!"
        elif total is None:
            cloud_source = "none"
        sc, parts = score(
            sun_alt, total, sv["seeing_index"] if sv else None,
            sv["transparency_index"] if sv else None, moon_alt > 0, frac,
        )
        steps.append({
            "time": key,
            "cloud": {"low": om.get("low") if om else None, "mid": om.get("mid") if om else None,
                      "high": om.get("high") if om else None, "total": total,
                      "source": cloud_source},
            "cloud_7timer_pct": sv["cloud_pct"] if sv else None,
            "seeing_index": sv["seeing_index"] if sv else None,
            "seeing_arcsec": sv["seeing_arcsec"] if sv else None,
            "transparency_index": sv["transparency_index"] if sv else None,
            "transparency_mag": sv["transparency_mag"] if sv else None,
            "sun_alt": round(sun_alt, 1),
            "moon_alt": round(moon_alt, 1),
            "moon_illum": round(frac, 3),
            "moon_waxing": waxing,
            "darkness": round(darkness(sun_alt), 3),
            "score": sc,
            "parts": parts,
        })
    start = step_times(now)[0]
    windows = dark_windows(lat, lon, start, HOURS)
    nights = []
    for a, b in windows:
        moon_free = 0.0
        t = a
        while t < b:
            nxt = min(t + timedelta(minutes=15), b)
            if look_angles(obs, moon_position_eci_km(t), None, t).elevation_deg <= 0:
                moon_free += (nxt - t).total_seconds() / 3600.0
            t = nxt
        inside = [s for s in steps if _iso(a) <= s["time"] <= _iso(b)]
        best = max(inside, key=lambda s: s["score"]) if inside else None
        nights.append({
            "start": _iso(a), "end": _iso(b),
            "hours": round((b - a).total_seconds() / 3600.0, 2),
            "moon_free_hours": round(moon_free, 2),
            "best": {"time": best["time"], "score": best["score"]} if best else None,
        })
    best_step = max(steps, key=lambda s: s["score"])
    frac_now, waxing_now = moon_illumination(now)
    return {
        "lat": round(lat, 4),
        "lon": round(lon, 4),
        "generated": _iso(now),
        "hours": HOURS,
        "step_hours": STEP_HOURS,
        "steps": steps,
        "dark_windows": [[_iso(a), _iso(b)] for a, b in windows],
        "nights": nights,
        "best": {"time": best_step["time"], "score": best_step["score"]},
        "moon_now": {"alt": round(moon_altitude(lat, lon, now), 1),
                     "illum": round(frac_now, 3), "waxing": waxing_now},
        "score_formula": SCORE_FORMULA,
        "method": {"seeing": SEEING_METHOD, "transparency": TRANSPARENCY_METHOD,
                   "cloud": CLOUD_METHOD, "astronomy": ASTRONOMY_SOURCE},
        "init_7timer": (astro or {}).get("init"),
        "sources": [SEVEN_TIMER_SOURCE, OPEN_METEO_SOURCE, ASTRONOMY_SOURCE],
        "attribution": f"{SEVEN_TIMER_ATTRIBUTION}. {OPEN_METEO_ATTRIBUTION}.",
    }


# --------------------------------------------------------------------------
# Fetching with caches and daily caps
# --------------------------------------------------------------------------


_cache: dict[tuple[str, float, float], tuple[float, Any]] = {}
_budget: dict[str, list[int]] = {}


def clear_cache() -> None:
    """Forget cached forecasts, today's counts and the atlas (tests)."""
    _cache.clear()
    _budget.clear()
    _atlas_cache.clear()


def _spend(name: str, cap: int) -> bool:
    day = int(time.time() // 86400)
    used = _budget.get(name)
    if used is None or used[0] != day:
        used = [day, 0]
        _budget[name] = used
    if used[1] >= cap:
        return False
    used[1] += 1
    return True


async def _get_json(url: str, host: str, params: Mapping[str, Any]) -> tuple[int, Any]:
    """(HTTP status, parsed JSON or None); status 0 when nothing answered."""
    await hostthrottle.wait_turn(host)
    try:
        async with httpx.AsyncClient(timeout=TIMEOUT_S, headers={"User-Agent": USER_AGENT},
                                     transport=_transport) as client:
            resp = await client.get(url, params=dict(params))
    except httpx.HTTPError:
        return 0, None
    if resp.status_code != 200:
        return resp.status_code, None
    try:
        return 200, json.loads(resp.text)
    except ValueError:
        return 200, None


async def fetch_7timer(lat: float, lon: float) -> tuple[dict[str, Any] | None, str | None]:
    """(parsed ASTRO forecast, error sentence) for the 0.1 degree place."""
    plat, plon = round_place(lat, lon)
    key = ("7timer", plat, plon)
    hit = _cache.get(key)
    if hit is not None and time.monotonic() - hit[0] < TTL_7TIMER_S:
        return hit[1], None
    if not _spend("7timer", DAILY_7TIMER):
        return None, BUDGET_7TIMER
    params = {"lon": f"{plon:.1f}", "lat": f"{plat:.1f}", "ac": 0, "unit": "metric",
              "output": "json", "tzshift": 0}
    _, data = await _get_json(SEVEN_TIMER_URL, SEVEN_TIMER_HOST, params)
    parsed = parse_7timer(data)
    if parsed is None:
        return None, UNAVAILABLE_7TIMER
    _store(key, parsed)
    return parsed, None


async def fetch_clouds(
    lat: float, lon: float
) -> tuple[dict[str, dict[str, float | None]] | None, str | None]:
    """(hourly cloud layers, error sentence) for the 0.1 degree place."""
    plat, plon = round_place(lat, lon)
    key = ("openmeteo", plat, plon)
    hit = _cache.get(key)
    if hit is not None and time.monotonic() - hit[0] < TTL_OPEN_METEO_S:
        return hit[1], None
    if not _spend("openmeteo", DAILY_OPEN_METEO):
        return None, BUDGET_OPEN_METEO
    params = {"latitude": f"{plat:.1f}", "longitude": f"{plon:.1f}",
              "hourly": "cloud_cover,cloud_cover_low,cloud_cover_mid,cloud_cover_high",
              "forecast_days": 4, "timezone": "GMT"}
    status, data = await _get_json(OPEN_METEO_URL, OPEN_METEO_HOST, params)
    parsed = parse_open_meteo(data)
    if parsed is None:
        return None, RATE_LIMITED_OPEN_METEO if status == 429 else UNAVAILABLE_OPEN_METEO
    _store(key, parsed)
    return parsed, None


def _store(key: tuple[str, float, float], value: Any) -> None:
    if len(_cache) >= CACHE_MAX:
        _cache.pop(next(iter(_cache)))
    _cache[key] = (time.monotonic(), value)


async def observing(lat: float, lon: float, now: datetime | None = None) -> dict[str, Any]:
    """The route's answer: 72 hours of conditions; each failed source is a sentence."""
    now = (now or datetime.now(UTC)).astimezone(UTC)
    astro, err_astro = await fetch_7timer(lat, lon)
    clouds, err_clouds = await fetch_clouds(lat, lon)
    out = build_report(lat, lon, now, astro, clouds)
    out["errors"] = {"seeing": err_astro, "clouds": err_clouds}
    sky = sky_at(lat, lon)
    out["sky"] = sky
    return out


# --------------------------------------------------------------------------
# Light pollution: brightness, SQM, Bortle, Falchi level
# --------------------------------------------------------------------------


def sqm_from_artificial(artificial_ucd: float) -> float:
    """Total zenith brightness in mag/arcsec2 for an artificial brightness in ucd/m2."""
    a = max(0.0, artificial_ucd)
    return NATURAL_SQM - 2.5 * math.log10((a + NATURAL_UCD) / NATURAL_UCD)


def bortle_index(sqm: float) -> int:
    """Index into ``BORTLE`` for a total SQM."""
    for i, row in enumerate(BORTLE):
        if sqm >= row[2]:
            return i
    return len(BORTLE) - 1


def bortle_from_sqm(sqm: float) -> str:
    return BORTLE[bortle_index(sqm)][0]


def falchi_level(artificial_ucd: float) -> dict[str, Any]:
    """Falchi et al.'s Table 1 level: ratio band to the natural sky and its colour."""
    ratio = max(0.0, artificial_ucd) / NATURAL_UCD
    lo = 0.0
    for hi, colour in FALCHI_LEVELS:
        if ratio < hi:
            return {"ratio": round(ratio, 4), "low": lo, "high": None if math.isinf(hi) else hi,
                    "colour": colour}
        lo = hi
    return {"ratio": round(ratio, 4), "low": lo, "high": None, "colour": "white"}


def code_to_ucd(code: int) -> float:
    """Artificial brightness (ucd/m2) for one atlas byte; 0 means none."""
    if code <= 0:
        return 0.0
    return float(1000.0 * 10.0 ** (code / CODE_SCALE - CODE_OFFSET))


def ucd_to_code(ucd: np.ndarray) -> np.ndarray:
    """Encode artificial brightness (ucd/m2) as atlas bytes; NaN and <= 0 become 0."""
    mcd = np.asarray(ucd, dtype=np.float64) / 1000.0
    with np.errstate(divide="ignore", invalid="ignore"):
        code = np.round((np.log10(mcd) + CODE_OFFSET) * CODE_SCALE)
    code = np.where(np.isfinite(code), code, 0)
    code = np.where(mcd > 0, np.clip(code, 1, 255), 0)
    return code.astype(np.uint8)


@lru_cache(maxsize=1)
def class_lut() -> np.ndarray:
    """Atlas byte to palette index: 0 no data, then 1 + the ``BORTLE`` row."""
    lut = np.zeros(256, dtype=np.uint8)
    for code in range(256):
        lut[code] = 1 + bortle_index(sqm_from_artificial(code_to_ucd(code)))
    return lut


def light_dir() -> Path:
    """Directory holding the atlas grid and tiles: SDA_LIGHT_DIR, else the user cache dir."""
    configured = os.environ.get(LIGHT_DIR_ENV, "").strip()
    if configured:
        return Path(configured)
    local = os.environ.get("LOCALAPPDATA", "").strip()
    if local:
        return Path(local) / "sda" / "light"
    xdg = os.environ.get("XDG_CACHE_HOME", "").strip()
    base = Path(xdg) if xdg else Path.home() / ".cache"
    return base / "sda" / "light"


@dataclass(frozen=True)
class Atlas:
    """The byte grid: row 0 is the band whose north edge is ``north``; columns run east."""

    codes: np.ndarray
    west: float
    north: float
    step: float
    max_level: int
    built: str
    tiles: Path

    @property
    def rows(self) -> int:
        return int(self.codes.shape[0])

    @property
    def cols(self) -> int:
        return int(self.codes.shape[1])

    @property
    def south(self) -> float:
        return self.north - self.rows * self.step

    def cell(self, lat: float, lon: float) -> tuple[int, int] | None:
        r = int(math.floor((self.north - lat) / self.step))
        if r < 0 or r >= self.rows:
            return None
        c = int(math.floor((((lon - self.west) % 360.0)) / self.step)) % self.cols
        return r, c

    def code_at(self, lat: float, lon: float) -> int | None:
        rc = self.cell(lat, lon)
        return None if rc is None else int(self.codes[rc])

    def centre(self, r: int, c: int) -> tuple[float, float]:
        lat = self.north - (r + 0.5) * self.step
        lon = self.west + (c + 0.5) * self.step
        return lat, ((lon + 180.0) % 360.0) - 180.0


_atlas_cache: dict[str, Atlas | None] = {}


def load_atlas(folder: Path | None = None) -> Atlas | None:
    """The atlas under ``folder`` (default ``light_dir()``), memory-mapped; None if unbuilt."""
    base = folder or light_dir()
    key = str(base)
    if key in _atlas_cache:
        return _atlas_cache[key]
    atlas: Atlas | None = None
    try:
        head = json.loads((base / ATLAS_HEADER).read_text(encoding="utf-8"))
        rows, cols = int(head["rows"]), int(head["cols"])
        data = base / ATLAS_DATA
        if data.stat().st_size == rows * cols:
            codes = np.memmap(data, dtype=np.uint8, mode="r", shape=(rows, cols))
            atlas = Atlas(codes=codes, west=float(head["west"]), north=float(head["north"]),
                          step=float(head["step_deg"]), max_level=int(head.get("max_level", 6)),
                          built=str(head.get("built", "")), tiles=base / "tiles")
    except (OSError, ValueError, KeyError, TypeError):
        atlas = None
    _atlas_cache[key] = atlas
    return atlas


def describe_brightness(artificial_ucd: float) -> dict[str, Any]:
    sqm = sqm_from_artificial(artificial_ucd)
    b = BORTLE[bortle_index(sqm)]
    return {
        "artificial_ucd": round(artificial_ucd, 2),
        "natural_ucd": NATURAL_UCD,
        "sqm": round(sqm, 2),
        "bortle": b[0],
        "bortle_title": b[1],
        "colour": b[3],
        "falchi": falchi_level(artificial_ucd),
    }


def sky_at(lat: float, lon: float, atlas: Atlas | None = None) -> dict[str, Any]:
    """The night sky brightness card for one place, or a sentence saying why not."""
    atlas = atlas or load_atlas()
    out: dict[str, Any] = {"lat": round(lat, 4), "lon": round(lon, 4),
                           "attribution": ATLAS_ATTRIBUTION}
    if atlas is None:
        out["error"] = ATLAS_MISSING
        out["attribution"] = BLACK_MARBLE_ATTRIBUTION
        return out
    code = atlas.code_at(lat, lon)
    if code is None:
        out["error"] = OUTSIDE_ATLAS
        return out
    out.update(describe_brightness(code_to_ucd(code)))
    out["cell_deg"] = atlas.step
    out["method"] = (
        "SQM = 22.0 - 2.5 log10((A + 174) / 174), A the atlas's artificial zenith brightness "
        "(ucd/m2, 2015 VIIRS data) and 174 ucd/m2 the natural sky; Bortle from the approximate "
        "SQM bands of the Bortle scale"
    )
    return out


def bortle_legend() -> list[dict[str, Any]]:
    """The legend rows, darkest first, with each class's SQM band."""
    rows = []
    upper: float | None = None
    for label, title, lo, colour in BORTLE:
        rows.append({"bortle": label, "title": title, "colour": colour,
                     "sqm_min": None if math.isinf(lo) else lo, "sqm_max": upper})
        upper = None if math.isinf(lo) else lo
    return rows


# --------------------------------------------------------------------------
# Tiles (geographic tiling: level z has 2^(z+1) by 2^z tiles of 256 px)
# --------------------------------------------------------------------------


def _png_chunk(kind: bytes, data: bytes) -> bytes:
    return (struct.pack(">I", len(data)) + kind + data
            + struct.pack(">I", zlib.crc32(kind + data) & 0xFFFFFFFF))


@lru_cache(maxsize=1)
def _palette() -> tuple[bytes, bytes]:
    plte = bytearray(b"\x00\x00\x00")
    trns = bytearray([TILE_ALPHA[0]])
    for i, row in enumerate(BORTLE):
        h = row[3].lstrip("#")
        plte += bytes(int(h[k:k + 2], 16) for k in (0, 2, 4))
        trns.append(TILE_ALPHA[1] if i == 0 else TILE_ALPHA[2])
    return bytes(plte), bytes(trns)


def png_indexed(index: np.ndarray) -> bytes:
    """An 8-bit palette PNG of palette indices (0 transparent, then the Bortle colours)."""
    h, w = index.shape
    raw = np.zeros((h, w + 1), dtype=np.uint8)
    raw[:, 1:] = index
    plte, trns = _palette()
    return (b"\x89PNG\r\n\x1a\n"
            + _png_chunk(b"IHDR", struct.pack(">IIBBBBB", w, h, 8, 3, 0, 0, 0))
            + _png_chunk(b"PLTE", plte) + _png_chunk(b"tRNS", trns)
            + _png_chunk(b"IDAT", zlib.compress(raw.tobytes(), 9))
            + _png_chunk(b"IEND", b""))


def tile_bounds(z: int, x: int, y: int) -> tuple[float, float, float, float]:
    """(west, south, east, north) of a geographic tile in degrees."""
    span = 180.0 / (2 ** z)
    west = -180.0 + x * span
    north = 90.0 - y * span
    return west, north - span, west + span, north


def render_tile(
    codes: np.ndarray, west: float, north: float, step: float, z: int, x: int, y: int
) -> np.ndarray:
    """Palette indices for one 256 px tile, nearest-sampled from a byte grid."""
    tw, ts, te, tn = tile_bounds(z, x, y)
    px = (te - tw) / TILE_SIZE
    lons = tw + (np.arange(TILE_SIZE) + 0.5) * px
    lats = tn - (np.arange(TILE_SIZE) + 0.5) * px
    rows = np.floor((north - lats) / step).astype(np.int64)
    cols = (np.floor(((lons - west) % 360.0) / step).astype(np.int64)) % codes.shape[1]
    ok = (rows >= 0) & (rows < codes.shape[0])
    sample = np.zeros((TILE_SIZE, TILE_SIZE), dtype=np.uint8)
    if ok.any():
        r = rows[ok]
        sample[ok, :] = np.asarray(codes[r][:, cols])
    idx = class_lut()[sample]
    # Rows outside the atlas are no data, not "no light".
    idx[~ok, :] = 0
    return idx


@lru_cache(maxsize=4)
def uniform_tile(index: int) -> bytes:
    """A whole tile of one palette index (missing tiles inside or outside the atlas)."""
    return png_indexed(np.full((TILE_SIZE, TILE_SIZE), index, dtype=np.uint8))


def tile_png(atlas: Atlas, z: int, x: int, y: int) -> bytes:
    """A built tile from disk; a tile the build skipped is uniform class 1 inside the
    atlas's latitudes and transparent outside them."""
    path = atlas.tiles / str(z) / str(x) / f"{y}.png"
    try:
        return path.read_bytes()
    except OSError:
        pass
    _, south, _, north = tile_bounds(z, x, y)
    inside = south >= atlas.south and north <= atlas.north
    return uniform_tile(1 if inside else 0)


# --------------------------------------------------------------------------
# Dark-sky finder
# --------------------------------------------------------------------------

EARTH_RADIUS_KM = 6371.0088  # mean radius; finder distances for display only


def _haversine_km(lat1: float, lon1: float, lat2: np.ndarray, lon2: np.ndarray) -> np.ndarray:
    p1 = math.radians(lat1)
    p2 = np.radians(lat2)
    dp = p2 - p1
    dl = np.radians(lon2 - lon1)
    a = np.sin(dp / 2) ** 2 + math.cos(p1) * np.cos(p2) * np.sin(dl / 2) ** 2
    out: np.ndarray = 2 * EARTH_RADIUS_KM * np.arcsin(np.sqrt(np.clip(a, 0.0, 1.0)))
    return out


def finder_candidates(
    atlas: Atlas, lat: float, lon: float, max_km: float = FINDER_KM
) -> list[dict[str, Any]]:
    """The darkest cell in each of 12 bearings by 2 distance bands within ``max_km``."""
    deg_lat = max_km / 111.0
    r0 = max(0, int(math.floor((atlas.north - (lat + deg_lat)) / atlas.step)))
    r1 = min(atlas.rows - 1, int(math.floor((atlas.north - (lat - deg_lat)) / atlas.step)))
    if r1 < r0:
        return []
    deg_lon = min(180.0, max_km / (111.0 * max(0.05, math.cos(math.radians(lat)))))
    n_cols = min(atlas.cols, int(math.ceil(2 * deg_lon / atlas.step)) + 1)
    c_start = int(math.floor((((lon - deg_lon) - atlas.west) % 360.0) / atlas.step))
    cols = (c_start + np.arange(n_cols)) % atlas.cols
    rows = np.arange(r0, r1 + 1)
    block = np.asarray(atlas.codes[rows][:, cols])
    clat = atlas.north - (rows + 0.5) * atlas.step
    clon = atlas.west + (cols + 0.5) * atlas.step
    glat, glon = np.meshgrid(clat, clon, indexing="ij")
    dist = _haversine_km(lat, lon, glat, glon)
    p1 = math.radians(lat)
    dl = np.radians(glon - lon)
    p2 = np.radians(glat)
    bearing = np.degrees(np.arctan2(
        np.sin(dl) * np.cos(p2),
        math.cos(p1) * np.sin(p2) - math.sin(p1) * np.cos(p2) * np.cos(dl),
    )) % 360.0
    sector = (bearing // (360.0 / FINDER_SECTORS)).astype(np.int64)
    band = (dist > max_km / 2).astype(np.int64)
    inside = dist <= max_km
    out: list[dict[str, Any]] = []
    for s in range(FINDER_SECTORS):
        for b in (0, 1):
            mask = inside & (sector == s) & (band == b)
            if not mask.any():
                continue
            # Darkest first, then nearest: a lexicographic key on (code, distance).
            key = np.where(mask, block.astype(np.float64) * 1e6 + dist, np.inf)
            i = np.unravel_index(int(np.argmin(key)), key.shape)
            out.append({"lat": round(float(glat[i]), 5),
                        "lon": round(float(((glon[i] + 180.0) % 360.0) - 180.0), 5),
                        "code": int(block[i]), "km": round(float(dist[i]), 1)})
    return out


def osrm_table_url(points: Sequence[tuple[float, float]]) -> str:
    """One OSRM table request from the first (lat, lon) to every other."""
    coords = ";".join(f"{p[1]:.5f},{p[0]:.5f}" for p in points)
    return (f"{directions.OSRM_BASE}/{directions.OSRM_PROFILES['drive']}/table/v1/driving/"
            f"{coords}?sources=0&annotations=duration,distance")


def pick_darkest(
    atlas: Atlas,
    candidates: Sequence[Mapping[str, Any]],
    table: Any,
    max_km: float = FINDER_KM,
) -> list[dict[str, Any]]:
    """Each reachable candidate, judged at the road point OSRM snapped it to, darkest first.

    ``table`` is OSRM's answer for [origin] + candidates. A candidate with no route
    or a road distance over ``max_km`` is dropped. Ties on brightness go to the
    shorter drive.
    """
    if not isinstance(table, Mapping) or table.get("code") != "Ok":
        return []
    durations = (table.get("durations") or [[]])[0]
    distances = (table.get("distances") or [[]])[0]
    dests = table.get("destinations") or []
    reach: list[dict[str, Any]] = []
    for i, cand in enumerate(candidates, start=1):
        if i >= len(durations) or i >= len(dests):
            break
        dur = _num(durations[i]) if durations[i] is not None else None
        dist = _num(distances[i]) if i < len(distances) and distances[i] is not None else None
        loc = dests[i].get("location") if isinstance(dests[i], Mapping) else None
        if dur is None or dist is None or not isinstance(loc, list) or len(loc) != 2:
            continue
        if dist > max_km * 1000.0:
            continue
        slat, slon = float(loc[1]), float(loc[0])
        code = atlas.code_at(slat, slon)
        if code is None:
            continue
        item = describe_brightness(code_to_ucd(code))
        item.update({"lat": round(slat, 5), "lon": round(slon, 5), "drive_s": round(dur),
                     "drive_m": round(dist), "code": code,
                     "cell": {"lat": cand["lat"], "lon": cand["lon"]},
                     "snap_m": round(_num(dests[i].get("distance")) or 0.0)})
        reach.append(item)
    reach.sort(key=lambda r: (r["code"], r["drive_s"]))
    return reach


FINDER_METHOD = (
    "The darkest atlas cell in each of 24 sectors (12 bearings, nearer and farther half) "
    "within the limit, each snapped to the nearest road by OSRM; the winner is the darkest "
    "snapped point whose road distance is within the limit, the shorter drive on a tie"
)
FINDER_NO_ROUTER = (
    "The routing server did not answer, so this is the darkest spot within {km:g} km in a "
    "straight line, with no road time; try again in a minute."
)
FINDER_NO_ROAD = "No road reaches a darker sky within {km:g} km of here."

_finder_cache: dict[tuple[float, float, float], tuple[float, dict[str, Any]]] = {}


async def dark_sky_finder(lat: float, lon: float, max_km: float = FINDER_KM) -> dict[str, Any]:
    """The darkest place reachable by road within ``max_km``, with its drive and route line."""
    atlas = load_atlas()
    out: dict[str, Any] = {"lat": round(lat, 4), "lon": round(lon, 4), "max_km": max_km,
                           "method": FINDER_METHOD,
                           "attribution": f"{ATLAS_ATTRIBUTION}. {directions.OSRM_ATTRIBUTION}"}
    if atlas is None:
        out["error"] = ATLAS_MISSING
        return out
    here = atlas.code_at(lat, lon)
    if here is None:
        out["error"] = OUTSIDE_ATLAS
        return out
    out["origin"] = describe_brightness(code_to_ucd(here))
    key = (round(lat, 2), round(lon, 2), max_km)
    hit = _finder_cache.get(key)
    if hit is not None and time.monotonic() - hit[0] < 3600.0:
        out.update(hit[1])
        return out
    cands = finder_candidates(atlas, lat, lon, max_km)
    if not cands:
        out["error"] = FINDER_NO_ROAD.format(km=max_km)
        return out
    status, table = await directions.fetch_json(
        osrm_table_url([(lat, lon)] + [(c["lat"], c["lon"]) for c in cands]),
        directions.OSRM_HOST)
    found: dict[str, Any] = {}
    if status != 200 or not isinstance(table, Mapping):
        best = min(cands, key=lambda c: (c["code"], c["km"]))
        pick = describe_brightness(code_to_ucd(best["code"]))
        pick.update({"lat": best["lat"], "lon": best["lon"], "km": best["km"],
                     "drive_s": None, "drive_m": None})
        found = {"pick": pick, "candidates": [], "route": [],
                 "error": FINDER_NO_ROUTER.format(km=max_km)}
        out.update(found)
        return out  # failures are not cached
    reach = pick_darkest(atlas, cands, table, max_km)
    if not reach:
        found = {"pick": None, "candidates": [], "route": [],
                 "error": FINDER_NO_ROAD.format(km=max_km)}
    else:
        pick = reach[0]
        if pick["code"] >= here:
            found = {"pick": None, "candidates": reach[:8], "route": [],
                     "note": "You are already under the darkest sky reachable by road within "
                             f"{max_km:g} km."}
        else:
            line: list[list[float]] = []
            try:
                ends = [[lon, lat], [pick["lon"], pick["lat"]]]
                route, _ = await directions.route("drive", ends)
                line = route.geometry
            except directions.DirectionsError:
                line = []
            found = {"pick": pick, "candidates": reach[:8], "route": line}
    if len(_finder_cache) >= 64:
        _finder_cache.pop(next(iter(_finder_cache)))
    _finder_cache[key] = (time.monotonic(), found)
    out.update(found)
    return out


def light_status() -> dict[str, Any]:
    """Whether the atlas is built, its tile levels and legend, and the fallback layer."""
    atlas = load_atlas()
    out: dict[str, Any] = {
        "built": atlas is not None,
        "legend": bortle_legend(),
        "attribution": ATLAS_ATTRIBUTION,
        "fallback": {
            "name": "NASA Black Marble night lights",
            "attribution": BLACK_MARBLE_ATTRIBUTION,
            "note": "Light emitted upward as seen from orbit, not sky brightness",
        },
    }
    if atlas is None:
        out["message"] = ATLAS_MISSING
    else:
        out.update({"max_level": atlas.max_level, "built_at": atlas.built,
                    "cell_deg": atlas.step, "south": atlas.south, "north": atlas.north})
    return out

