"""Satellite transits of the Sun and the Moon seen from one observer (task B15).

A transit is the moment a satellite, seen from the ground, passes in front of the Sun's or
the Moon's disc. From one spot it lasts about half a second for the ISS, and it is only
seen inside a strip a few kilometres wide, so the answer is two things: when, and where
the strip's centre line runs, so someone a few km off the line can drive to it.

Method
------
Everything is ECI (TEME), km, seconds, timezone-aware UTC.

1. The satellite comes from SGP4 (WGS72) on ``(jd, fr)`` pairs from
   :func:`sda.propagator.datetime_to_jd`, vectorised with ``Satrec.sgp4_array``.
2. The observer is :class:`sda.passes.Observer` on the WGS72 ellipsoid, rotated into ECI
   by GMST (the same IAU-82 series as :func:`sda.passes.gmst_rad`, vectorised here).
3. The Sun is :func:`sda.passes.solar_position_eci_km` (Vallado algorithm 29, about
   0.01 deg). The Moon is :func:`moon_position_eci_km`: Meeus, *Astronomical Algorithms*
   2nd ed. (1998), chapter 47, the truncated ELP-2000/82 series (about 10 arcsec in
   longitude, 4 arcsec in latitude), turned to the equator of date with the mean
   obliquity (Meeus 22.2). Both bodies are geocentric and become topocentric by
   subtracting the observer, which is what moves the Moon by up to a degree.
4. Search: a 20 s scan keeps the stretches with both the satellite and the body above the
   horizon; those are rescanned at a step fine enough that the satellite moves at most
   0.3 deg between samples; each separation minimum under 1.5 deg is refined by a
   golden-section search to a millisecond.
5. A separation smaller than the body's apparent radius is a transit; one under
   :data:`NEAR_MISS_DEG` is a near miss. The centre line is where the line from the body's
   centre through the satellite meets the ground (the ellipsoid raised to the observer's
   height), sampled for two minutes around the event and kept within
   :data:`CENTRELINE_REACH_KM` of the observer.

Accuracy is the TLE's, not the geometry's; :data:`ACCURACY` says so on every answer.
"""

from __future__ import annotations

import math
from collections.abc import Callable
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from typing import Any

import numpy as np

from sda.constants import EARTH_RADIUS_KM
from sda.models import TLERecord
from sda.passes import (
    EARTH_FLATTENING_WGS72,
    Observer,
    compass_point,
    solar_position_eci_km,
)
from sda.propagator import build_satrec, datetime_to_jd

SUN_RADIUS_KM = 695700.0  # IAU 2015 nominal solar radius
MOON_RADIUS_KM = 1737.4  # mean lunar radius
NEAR_MISS_DEG = 1.0
CANDIDATE_DEG = 1.5
CENTRELINE_REACH_KM = 50.0
CENTRELINE_SPAN_S = 120.0
CENTRELINE_STEP_S = 0.2
COARSE_STEP_S = 20.0
MAX_FINE_STEP_S = 10.0
MIN_FINE_STEP_S = 0.1
FINE_MOVE_DEG = 0.3
BODY_NODE_S = 600.0
MAX_DAYS = 30.0
STALE_TLE_DAYS = 3.0
# Beyond this many days from the element set's epoch an event is labelled "indicative",
# never "transit": SGP4 along-track error by then is tens of km, many path widths.
INDICATIVE_TLE_DAYS = 14.0

# TT - UT for the Moon's series, seconds. 69.2 s held through 2024-2026 (IERS Bulletin A);
# a 1 s error moves the Moon about 0.5 arcsec, far inside the TLE's error.
DELTA_T_S = 69.2

BODIES = ("sun", "moon")

ACCURACY = (
    "Geometry: the Sun to about 0.01 deg (Vallado algorithm 29), the Moon to about 0.003 deg "
    "(Meeus chapter 47 with nutation), the observer on the WGS72 ellipsoid. The limit is the "
    "TLE: SGP4 from a fresh ISS element set is good to about 1 km and drifts a few km a day "
    "after its epoch, and a reboost moves it more. 1 km along track moves a transit about "
    "0.13 s and its centre line about 1 km. UT1 is taken as UTC (they differ by under 0.9 s),"
    " which can turn the Earth under the line by up to about 0.4 km. Events more than 14 days"
    " from the element set's epoch are marked indicative. Check again with a fresh element "
    "set within a day of the event."
)

# Meeus table 47.A: multiples of D, M, M', F; sum-l coefficient (1e-6 deg); sum-r (1e-3 km).
_LR_TERMS = np.array([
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
    (2, 0, 2, 0, 3994, -10445), (4, 0, 0, 0, 3861, -11650),
    (2, 0, -3, 0, 3665, 14403), (0, 1, -2, 0, -2689, -7003),
    (2, 0, -1, 2, -2602, 0), (2, -1, -2, 0, 2390, 10056),
    (1, 0, 1, 0, -2348, 6322), (2, -2, 0, 0, 2236, -9884),
    (0, 1, 2, 0, -2120, 5751), (0, 2, 0, 0, -2069, 0),
    (2, -2, -1, 0, 2048, -4950), (2, 0, 1, -2, -1773, 4130),
    (2, 0, 0, 2, -1595, 0), (4, -1, -1, 0, 1215, -3958),
    (0, 0, 2, 2, -1110, 0), (3, 0, -1, 0, -892, 3258),
    (2, 1, 1, 0, -810, 2616), (4, -1, -2, 0, 759, -1897),
    (0, 2, -1, 0, -713, -2117), (2, 2, -1, 0, -700, 2354),
    (2, 1, -2, 0, 691, 0), (2, -1, 0, -2, 596, 0),
    (4, 0, 1, 0, 549, -1423), (0, 0, 4, 0, 537, -1117),
    (4, -1, 0, 0, 520, -1571), (1, 0, -2, 0, -487, -1739),
    (2, 1, 0, -2, -399, 0), (0, 0, 2, -2, -381, -4421),
    (1, 1, 1, 0, 351, 0), (3, 0, -2, 0, -340, 0),
    (4, 0, -3, 0, 330, 0), (2, -1, 2, 0, 327, 0),
    (0, 2, 1, 0, -323, 1165), (1, 1, -1, 0, 299, 0),
    (2, 0, 3, 0, 294, 0), (2, 0, -1, -2, 0, 8752),
], dtype=float)

# Meeus table 47.B: multiples of D, M, M', F; sum-b coefficient (1e-6 deg).
_B_TERMS = np.array([
    (0, 0, 0, 1, 5128122), (0, 0, 1, 1, 280602), (0, 0, 1, -1, 277693),
    (2, 0, 0, -1, 173237), (2, 0, -1, 1, 55413), (2, 0, -1, -1, 46271),
    (2, 0, 0, 1, 32573), (0, 0, 2, 1, 17198), (2, 0, 1, -1, 9266),
    (0, 0, 2, -1, 8822), (2, -1, 0, -1, 8216), (2, 0, -2, -1, 4324),
    (2, 0, 1, 1, 4200), (2, 1, 0, -1, -3359), (2, -1, -1, 1, 2463),
    (2, -1, 0, 1, 2211), (2, -1, -1, -1, 2065), (0, 1, -1, -1, -1870),
    (4, 0, -1, -1, 1828), (0, 1, 0, 1, -1794), (0, 0, 0, 3, -1749),
    (0, 1, -1, 1, -1565), (1, 0, 0, 1, -1491), (0, 1, 1, 1, -1475),
    (0, 1, 1, -1, -1410), (0, 1, 0, -1, -1344), (1, 0, 0, -1, -1335),
    (0, 0, 3, 1, 1107), (4, 0, 0, -1, 1021), (4, 0, -1, 1, 833),
    (0, 0, 1, -3, 777), (4, 0, -2, 1, 671), (2, 0, 0, -3, 607),
    (2, 0, 2, -1, 596), (2, -1, 1, -1, 491), (2, 0, -2, 1, -451),
    (0, 0, 3, -1, 439), (2, 0, 2, 1, 422), (2, 0, -3, -1, 421),
    (2, 1, -1, 1, -366), (2, 1, 0, 1, -351), (4, 0, 0, 1, 331),
    (2, -1, 1, 1, 315), (2, -2, 0, -1, 302), (0, 0, 1, 3, -283),
    (2, 1, 1, -1, -229), (1, 1, 0, -1, 223), (1, 1, 0, 1, 223),
    (0, 1, -2, -1, -220), (2, 1, -1, -1, -220), (1, 0, 1, 1, -185),
    (2, -1, -2, -1, 181), (0, 1, 2, 1, -177), (4, 0, -2, -1, 176),
    (4, -1, -1, -1, 166), (1, 0, 1, -1, -164), (4, 0, 1, -1, 132),
    (1, 0, -1, -1, -119), (4, -1, 0, -1, 115), (2, -2, 0, 1, 107),
], dtype=float)


# ---------------------------------------------------------------------------
# The Moon
# ---------------------------------------------------------------------------


def moon_ecliptic_of_date(t_tt: float) -> tuple[float, float, float]:
    """Geocentric ecliptic longitude, latitude (deg, mean equinox of date) and distance (km).

    ``t_tt`` is Julian centuries of Terrestrial Time from J2000.0. Meeus chapter 47,
    without nutation (the frame is the mean ecliptic and equinox of date).
    """
    t = t_tt
    lp = 218.3164477 + 481267.88123421 * t - 0.0015786 * t**2 + t**3 / 538841 - t**4 / 65194000
    d = 297.8501921 + 445267.1114034 * t - 0.0018819 * t**2 + t**3 / 545868 - t**4 / 113065000
    m = 357.5291092 + 35999.0502909 * t - 0.0001536 * t**2 + t**3 / 24490000
    mp = 134.9633964 + 477198.8675055 * t + 0.0087414 * t**2 + t**3 / 69699 - t**4 / 14712000
    f = 93.2720950 + 483202.0175233 * t - 0.0036539 * t**2 - t**3 / 3526000 + t**4 / 863310000
    a1 = math.radians(119.75 + 131.849 * t)
    a2 = math.radians(53.09 + 479264.290 * t)
    a3 = math.radians(313.45 + 481266.484 * t)
    e = 1.0 - 0.002516 * t - 0.0000074 * t**2
    args = np.radians(np.array([d, m, mp, f]))
    lp_r, f_r, mp_r = math.radians(lp), math.radians(f), math.radians(mp)

    def ecc(m_mult: np.ndarray) -> np.ndarray:
        return np.asarray(e ** np.abs(m_mult))

    phase = _LR_TERMS[:, :4] @ args
    scale = ecc(_LR_TERMS[:, 1])
    sum_l = float(np.sum(_LR_TERMS[:, 4] * scale * np.sin(phase)))
    sum_r = float(np.sum(_LR_TERMS[:, 5] * scale * np.cos(phase)))
    phase_b = _B_TERMS[:, :4] @ args
    sum_b = float(np.sum(_B_TERMS[:, 4] * ecc(_B_TERMS[:, 1]) * np.sin(phase_b)))

    sum_l += 3958 * math.sin(a1) + 1962 * math.sin(lp_r - f_r) + 318 * math.sin(a2)
    sum_b += (
        -2235 * math.sin(lp_r) + 382 * math.sin(a3) + 175 * math.sin(a1 - f_r)
        + 175 * math.sin(a1 + f_r) + 127 * math.sin(lp_r - mp_r) - 115 * math.sin(lp_r + mp_r)
    )
    longitude = (lp + sum_l / 1e6) % 360.0
    latitude = sum_b / 1e6
    distance = 385000.56 + sum_r / 1000.0
    return longitude, latitude, distance


def mean_obliquity_deg(t_tt: float) -> float:
    """Mean obliquity of the ecliptic (Meeus 22.2), degrees."""
    return (
        23.439291111 - 0.0130041667 * t_tt - 1.639e-7 * t_tt**2 + 5.036e-7 * t_tt**3
    )


def nutation_deg(t_tt: float) -> tuple[float, float]:
    """Nutation in longitude and in obliquity, degrees (Meeus chapter 22, 0.5 arcsec form)."""
    om = math.radians(125.04452 - 1934.136261 * t_tt)
    sun = math.radians(280.4665 + 36000.7698 * t_tt)
    moon = math.radians(218.3165 + 481267.8813 * t_tt)
    dpsi = (-17.20 * math.sin(om) - 1.32 * math.sin(2 * sun) - 0.23 * math.sin(2 * moon)
            + 0.21 * math.sin(2 * om))
    deps = (9.20 * math.cos(om) + 0.57 * math.cos(2 * sun) + 0.10 * math.cos(2 * moon)
            - 0.09 * math.cos(2 * om))
    return dpsi / 3600.0, deps / 3600.0


def _t_tt(when: datetime) -> float:
    jd, fr = datetime_to_jd(when)
    return ((jd - 2451545.0) + fr + DELTA_T_S / 86400.0) / 36525.0


def moon_position_eci_km(when: datetime) -> np.ndarray:
    """Geocentric Moon in km in TEME, the SGP4 ECI frame.

    Meeus's longitude is on the mean equinox of date. Nutation (Meeus 22) takes it to the
    true equator and equinox of date, and turning right ascension back by the equation of
    the equinoxes lands on TEME (true equator, mean equinox), the frame GMST rotates. Without
    nutation the Moon sat up to about 10 arcsec off astronomy-engine; with it, about 6.
    """
    t = _t_tt(when)
    lon, lat, dist = moon_ecliptic_of_date(t)
    dpsi, deps = nutation_deg(t)
    eps0 = mean_obliquity_deg(t)
    eps = math.radians(eps0 + deps)
    lam, beta = math.radians(lon + dpsi), math.radians(lat)
    x = dist * math.cos(beta) * math.cos(lam)
    y = dist * (math.cos(eps) * math.cos(beta) * math.sin(lam) - math.sin(eps) * math.sin(beta))
    z = dist * (math.sin(eps) * math.cos(beta) * math.sin(lam) + math.cos(eps) * math.sin(beta))
    eqeq = math.radians(dpsi * math.cos(math.radians(eps0)))
    c, s = math.cos(eqeq), math.sin(eqeq)
    return np.array([c * x + s * y, -s * x + c * y, z])


def body_position_eci_km(body: str, when: datetime) -> np.ndarray:
    """Geocentric ECI position of ``'sun'`` or ``'moon'`` in km."""
    if body == "sun":
        return solar_position_eci_km(when)
    if body == "moon":
        return moon_position_eci_km(when)
    raise ValueError(f"body must be one of {BODIES}, not {body!r}")


def body_radius_km(body: str) -> float:
    return SUN_RADIUS_KM if body == "sun" else MOON_RADIUS_KM


# ---------------------------------------------------------------------------
# Vectorised frame helpers
# ---------------------------------------------------------------------------


def gmst_rad_array(jd: np.ndarray, fr: np.ndarray) -> np.ndarray:
    """GMST in radians for arrays of ``(jd, fr)``; the series of :func:`sda.passes.gmst_rad`."""
    t_ut1 = ((jd - 2451545.0) + fr) / 36525.0
    gmst_sec = (
        67310.54841
        + (876600.0 * 3600.0 + 8640184.812866) * t_ut1
        + 0.093104 * t_ut1**2
        - 6.2e-6 * t_ut1**3
    )
    return np.asarray(np.fmod(gmst_sec * (2.0 * math.pi / 86400.0), 2.0 * math.pi))


def _rotate_to_eci(vec_ef: np.ndarray, gmst: np.ndarray) -> np.ndarray:
    """Rotate one earth-fixed vector (3,) to ECI for each GMST, shape (n, 3)."""
    cos_g, sin_g = np.cos(gmst), np.sin(gmst)
    x, y, z = float(vec_ef[0]), float(vec_ef[1]), float(vec_ef[2])
    return np.stack([x * cos_g - y * sin_g, x * sin_g + y * cos_g, np.full_like(gmst, z)], axis=1)


def _rotate_to_earth_fixed(vec_eci: np.ndarray, gmst: np.ndarray) -> np.ndarray:
    """Rotate ECI vectors (n, 3) into the earth-fixed frame, one GMST each."""
    cos_g, sin_g = np.cos(gmst), np.sin(gmst)
    x, y, z = vec_eci[:, 0], vec_eci[:, 1], vec_eci[:, 2]
    return np.stack([x * cos_g + y * sin_g, -x * sin_g + y * cos_g, z], axis=1)


def _unit(v: np.ndarray) -> np.ndarray:
    return np.asarray(v / np.linalg.norm(v, axis=-1, keepdims=True))


def _angle_deg(a: np.ndarray, b: np.ndarray) -> np.ndarray:
    """Angle between row vectors, degrees, stable near zero."""
    cross = np.linalg.norm(np.cross(a, b), axis=-1)
    dot = np.sum(a * b, axis=-1)
    return np.asarray(np.degrees(np.arctan2(cross, dot)))


def _enu_basis(lat_deg: float, lon_deg: float) -> np.ndarray:
    """Rows east, north, up of a site, earth-fixed components."""
    lat, lon = math.radians(lat_deg), math.radians(lon_deg)
    return np.array([
        [-math.sin(lon), math.cos(lon), 0.0],
        [-math.sin(lat) * math.cos(lon), -math.sin(lat) * math.sin(lon), math.cos(lat)],
        [math.cos(lat) * math.cos(lon), math.cos(lat) * math.sin(lon), math.sin(lat)],
    ])


def earth_fixed_to_geodetic(pos_km: np.ndarray) -> tuple[float, float, float]:
    """Earth-fixed km to geodetic latitude, longitude (deg) and height (km), WGS72."""
    x, y, z = float(pos_km[0]), float(pos_km[1]), float(pos_km[2])
    a = EARTH_RADIUS_KM
    e2 = 2.0 * EARTH_FLATTENING_WGS72 - EARTH_FLATTENING_WGS72**2
    lon = math.atan2(y, x)
    p = math.hypot(x, y)
    lat = math.atan2(z, p * (1.0 - e2))
    height = 0.0
    for _ in range(8):
        n = a / math.sqrt(1.0 - e2 * math.sin(lat) ** 2)
        height = p / math.cos(lat) - n if abs(lat) < math.radians(89.0) else abs(z) / abs(
            math.sin(lat)) - n * (1.0 - e2)
        lat = math.atan2(z, p * (1.0 - e2 * n / (n + height)))
    return math.degrees(lat), math.degrees(lon), height


# ---------------------------------------------------------------------------
# Search
# ---------------------------------------------------------------------------

PositionFn = Callable[[np.ndarray, np.ndarray], np.ndarray]
"""Maps arrays ``(jd, fr)`` to ECI positions (n, 3) in km, NaN where propagation failed."""


def sgp4_positions(tle: TLERecord) -> PositionFn:
    """A :data:`PositionFn` from SGP4 (WGS72) for one TLE."""
    satrec = build_satrec(tle)

    def positions(jd: np.ndarray, fr: np.ndarray) -> np.ndarray:
        err, r, _ = satrec.sgp4_array(np.ascontiguousarray(jd), np.ascontiguousarray(fr))
        out = np.asarray(r, dtype=float)
        out[np.asarray(err) != 0] = np.nan
        return out

    return positions


@dataclass
class _Geometry:
    sat_rel: np.ndarray  # observer to satellite, ECI km (n, 3)
    body_rel: np.ndarray  # observer to body, ECI km (n, 3)
    sat_eci: np.ndarray
    body_eci: np.ndarray
    up: np.ndarray  # observer's local up, ECI unit (n, 3)
    gmst: np.ndarray


class _Scene:
    """One observer, one body, one moving object, on seconds from a fixed start."""

    def __init__(
        self, positions: PositionFn, observer: Observer, body: str, start: datetime, span_s: float
    ) -> None:
        self.positions = positions
        self.observer = observer
        self.body = body
        self.start = start
        self.jd0, self.fr0 = datetime_to_jd(start)
        self.obs_ef = observer.earth_fixed_position_km()
        self.up_ef = _enu_basis(observer.latitude_deg, observer.longitude_deg)[2]
        nodes = np.arange(-BODY_NODE_S, span_s + 2 * BODY_NODE_S, BODY_NODE_S)
        self.node_s = nodes
        self.node_pos = np.array(
            [body_position_eci_km(body, start + timedelta(seconds=float(s))) for s in nodes]
        )

    def body_eci(self, s: np.ndarray) -> np.ndarray:
        """Linear between 10-minute nodes: under 0.1 arcsec for either body."""
        return np.stack([np.interp(s, self.node_s, self.node_pos[:, k]) for k in range(3)], axis=1)

    def geometry(self, s: np.ndarray) -> _Geometry:
        s = np.atleast_1d(np.asarray(s, dtype=float))
        jd = np.full_like(s, self.jd0)
        fr = self.fr0 + s / 86400.0
        gmst = gmst_rad_array(jd, fr)
        obs = _rotate_to_eci(self.obs_ef, gmst)
        sat = self.positions(jd, fr)
        body = self.body_eci(s)
        return _Geometry(sat - obs, body - obs, sat, body, _rotate_to_eci(self.up_ef, gmst), gmst)

    def separation(self, s: np.ndarray) -> np.ndarray:
        g = self.geometry(s)
        return _angle_deg(g.sat_rel, g.body_rel)

    def time(self, s: float) -> datetime:
        return self.start + timedelta(seconds=float(s))


def _elevation_deg(rel: np.ndarray, up: np.ndarray) -> np.ndarray:
    return np.asarray(np.degrees(np.arcsin(np.clip(np.sum(_unit(rel) * up, axis=-1), -1, 1))))


def _windows(mask: np.ndarray) -> list[tuple[int, int]]:
    """Index ranges [i, j] of runs of True, widened by one sample each side."""
    out: list[tuple[int, int]] = []
    n = len(mask)
    i = 0
    while i < n:
        if mask[i]:
            j = i
            while j + 1 < n and mask[j + 1]:
                j += 1
            out.append((max(0, i - 1), min(n - 1, j + 1)))
            i = j + 1
        else:
            i += 1
    return out


def _golden_min(fn: Callable[[float], float], lo: float, hi: float, tol: float = 1e-3) -> float:
    inv = (math.sqrt(5.0) - 1.0) / 2.0
    a, b = lo, hi
    c, d = b - inv * (b - a), a + inv * (b - a)
    fc, fd = fn(c), fn(d)
    while b - a > tol:
        if fc < fd:
            b, d, fd = d, c, fc
            c = b - inv * (b - a)
            fc = fn(c)
        else:
            a, c, fc = c, d, fd
            d = a + inv * (b - a)
            fd = fn(d)
    return (a + b) / 2.0


def _crossing(fn: Callable[[float], float], inside: float, outside: float) -> float:
    """Bisect fn (negative inside the disc) between an inside and an outside time."""
    a, b = inside, outside
    for _ in range(40):
        mid = (a + b) / 2.0
        if fn(mid) < 0:
            a = mid
        else:
            b = mid
        if abs(b - a) < 1e-4:
            break
    return (a + b) / 2.0


def _candidate_minima(scene: _Scene, span_s: float) -> list[float]:
    """Seconds from start of each separation minimum under CANDIDATE_DEG with both bodies up."""
    coarse = np.arange(0.0, span_s + COARSE_STEP_S, COARSE_STEP_S)
    coarse = coarse[coarse <= span_s]
    g = scene.geometry(coarse)
    el_sat = _elevation_deg(g.sat_rel, g.up)
    el_body = _elevation_deg(g.body_rel, g.up)
    ok = np.isfinite(el_sat) & (el_sat > -2.0) & (el_body > -2.0)
    found: list[float] = []
    for i, j in _windows(ok):
        seg = coarse[i:j + 1]
        dirs = _unit(g.sat_rel[i:j + 1])
        if len(seg) > 1:
            steps = _angle_deg(dirs[:-1], dirs[1:])
            rate = float(np.nanmax(steps)) / COARSE_STEP_S if np.isfinite(steps).any() else 1.0
        else:
            rate = 1.0
        # A 20 s scan undersamples a low-orbit pass near the zenith (the ISS reaches about
        # 1.1 deg/s), so anything visibly moving is stepped as if it moved 1.2 deg/s.
        rate = max(rate, 1.2) if rate > 0.05 else max(rate, 1e-6)
        step = min(MAX_FINE_STEP_S, max(MIN_FINE_STEP_S, FINE_MOVE_DEG / rate))
        lo, hi = float(seg[0]), float(seg[-1])
        chunk = 3600.0
        t = lo
        while t < hi:
            stop = min(hi, t + chunk)
            fine = np.arange(t - step, stop + 2 * step, step)
            sep = scene.separation(fine)
            sep = np.where(np.isfinite(sep), sep, 180.0)
            mid = sep[1:-1]
            is_min = (mid <= sep[:-2]) & (mid <= sep[2:]) & (mid < CANDIDATE_DEG)
            for k in np.nonzero(is_min)[0]:
                centre = float(fine[k + 1])
                if t <= centre <= stop and 0.0 <= centre <= span_s:
                    found.append(_golden_min(
                        lambda x: float(scene.separation(np.array([x]))[0]),
                        centre - step, centre + step,
                    ))
            t = stop
    merged: list[float] = []
    for x in sorted(found):
        if not merged or x - merged[-1] > 1.0:
            merged.append(x)
        elif scene.separation(np.array([x]))[0] < scene.separation(np.array([merged[-1]]))[0]:
            merged[-1] = x
    return merged


def _centreline(scene: _Scene, s0: float) -> dict[str, Any]:
    """Ground track of the body-satellite line around s0, near the observer, and the width."""
    offs = np.arange(-CENTRELINE_SPAN_S / 2, CENTRELINE_SPAN_S / 2 + 1e-9, CENTRELINE_STEP_S)
    s = s0 + offs
    g = scene.geometry(s)
    direction = _unit(g.sat_eci - g.body_eci)  # from the body's centre through the satellite
    sat_ef = _rotate_to_earth_fixed(g.sat_eci, g.gmst)
    dir_ef = _rotate_to_earth_fixed(direction, g.gmst)
    h = scene.observer.altitude_km
    a = EARTH_RADIUS_KM + h
    b = EARTH_RADIUS_KM * (1.0 - EARTH_FLATTENING_WGS72) + h
    scale = np.array([1.0 / a, 1.0 / a, 1.0 / b])
    p = sat_ef * scale
    d = dir_ef * scale
    qa = np.sum(d * d, axis=1)
    qb = 2.0 * np.sum(p * d, axis=1)
    qc = np.sum(p * p, axis=1) - 1.0
    disc = qb * qb - 4.0 * qa * qc
    k = (-qb - np.sqrt(np.where(disc >= 0, disc, np.nan))) / (2.0 * qa)
    ground = sat_ef + dir_ef * k[:, None]
    valid = np.isfinite(k) & (k > 0)

    basis = _enu_basis(scene.observer.latitude_deg, scene.observer.longitude_deg)
    rel = ground - scene.obs_ef
    en = rel @ basis[:2].T  # east, north km
    horiz = np.hypot(en[:, 0], en[:, 1])
    near = valid & (horiz <= CENTRELINE_REACH_KM)
    points: list[list[float]] = []
    for idx in np.nonzero(near)[0]:
        lat, lon, _ = earth_fixed_to_geodetic(ground[idx])
        points.append([round(lat, 5), round(lon, 5)])
    result: dict[str, Any] = {
        "centreline": points, "centreline_km": None, "centreline_bearing_deg": None,
        "centreline_compass": None, "path_width_km": None,
    }
    idxs = np.nonzero(near)[0]
    if len(idxs) < 2:
        return result
    pts = en[idxs]
    best_d, best_pt, best_seg = math.inf, pts[0], 0
    for m in range(len(pts) - 1):
        p0, p1 = pts[m], pts[m + 1]
        seg = p1 - p0
        length2 = float(seg @ seg)
        u = 0.0 if length2 == 0 else max(0.0, min(1.0, float(-p0 @ seg) / length2))
        q = p0 + u * seg
        dist = float(np.hypot(q[0], q[1]))
        if dist < best_d:
            best_d, best_pt, best_seg = dist, q, m
    bearing = math.degrees(math.atan2(best_pt[0], best_pt[1])) % 360.0
    result["centreline_km"] = round(best_d, 3)
    result["centreline_bearing_deg"] = round(bearing, 1)
    result["centreline_compass"] = compass_point(bearing)

    # Width across the track: the cylinder of the body's apparent radius around the
    # body-satellite line, cut by the ground plane and swept along the track.
    track = pts[best_seg + 1] - pts[best_seg]
    track_unit = track / max(float(np.hypot(track[0], track[1])), 1e-12)
    normal = np.array([-track_unit[1], track_unit[0]])
    i0 = int(idxs[best_seg])
    to_body_ef = -dir_ef[i0]
    b_enu = basis @ to_body_ef
    length_km = float(np.linalg.norm(sat_ef[i0] - ground[i0]))
    radius = length_km * math.tan(math.asin(
        min(1.0, body_radius_km(scene.body) / float(np.linalg.norm(g.body_eci[i0] - g.sat_eci[i0])
                                                     + length_km))))
    helper = np.array([0.0, 0.0, 1.0]) if abs(b_enu[2]) < 0.9 else np.array([1.0, 0.0, 0.0])
    pv = np.cross(b_enu, helper)
    pv /= np.linalg.norm(pv)
    qv = np.cross(b_enu, pv)
    half = 0.0
    if b_enu[2] > 1e-6:
        for phi in np.linspace(0.0, 2.0 * math.pi, 361):
            c = radius * (math.cos(phi) * pv + math.sin(phi) * qv)
            x = c - (c[2] / b_enu[2]) * b_enu  # along the line of sight onto the ground plane
            half = max(half, float(x[0] * normal[0] + x[1] * normal[1]))
    result["path_width_km"] = round(2.0 * half, 3)
    return result


def find_transits(
    positions: PositionFn,
    observer: Observer,
    start: datetime,
    days: float,
    body: str = "sun",
) -> list[dict[str, Any]]:
    """Transits and near misses of ``body`` by the object ``positions`` describes."""
    if body not in BODIES:
        raise ValueError(f"body must be one of {BODIES}, not {body!r}")
    if start.tzinfo is None:
        raise ValueError("start must be timezone-aware")
    # datetime_to_jd converts aware times to UTC itself (02c4d52); this is a second guard,
    # so scene.time() also labels every event in UTC whatever offset the caller sent
    start = start.astimezone(UTC)
    span_s = max(60.0, min(days, MAX_DAYS) * 86400.0)
    scene = _Scene(positions, observer, body, start, span_s)
    radius_km = body_radius_km(body)
    events: list[dict[str, Any]] = []
    for s0 in _candidate_minima(scene, span_s):
        g = scene.geometry(np.array([s0]))
        sep = float(_angle_deg(g.sat_rel, g.body_rel)[0])
        el_sat = float(_elevation_deg(g.sat_rel, g.up)[0])
        el_body = float(_elevation_deg(g.body_rel, g.up)[0])
        if not (math.isfinite(sep) and sep < NEAR_MISS_DEG and el_sat >= 0.0 and el_body >= 0.0):
            continue
        body_dist = float(np.linalg.norm(g.body_rel[0]))
        radius_deg = math.degrees(math.asin(radius_km / body_dist))
        duration = 0.0
        kind = "near_miss"
        if sep < radius_deg:
            kind = "transit"

            def inside(x: float) -> float:
                gg = scene.geometry(np.array([x]))
                r = math.degrees(math.asin(radius_km / float(np.linalg.norm(gg.body_rel[0]))))
                return float(_angle_deg(gg.sat_rel, gg.body_rel)[0]) - r

            reach = 2.0
            while inside(s0 - reach) < 0 or inside(s0 + reach) < 0:
                reach *= 2.0
                if reach > 600:
                    break
            duration = _crossing(inside, s0, s0 + reach) - _crossing(inside, s0, s0 - reach)
        when = scene.time(s0)
        enu = _enu_basis(observer.latitude_deg, observer.longitude_deg)
        sat_ef = _rotate_to_earth_fixed(g.sat_rel, g.gmst)[0] @ enu.T
        body_ef = _rotate_to_earth_fixed(g.body_rel, g.gmst)[0] @ enu.T
        event: dict[str, Any] = {
            "t": when.isoformat(timespec="milliseconds"),
            "kind": kind,
            "body": body,
            "sep_deg": round(sep, 4),
            "body_radius_deg": round(radius_deg, 4),
            "duration_s": round(duration, 2),
            "range_km": round(float(np.linalg.norm(g.sat_rel[0])), 1),
            "sat_az_deg": round(math.degrees(math.atan2(sat_ef[0], sat_ef[1])) % 360.0, 2),
            "sat_el_deg": round(el_sat, 2),
            "body_az_deg": round(math.degrees(math.atan2(body_ef[0], body_ef[1])) % 360.0, 2),
            "body_el_deg": round(el_body, 2),
        }
        event.update(_centreline(scene, s0))
        events.append(event)
    return events


def _lookup_tle(norad: int) -> TLERecord:
    from sda.api import store

    tle = store.get(norad)
    if tle is None:
        raise LookupError(f"Satellite {norad} is not in the loaded catalog.")
    return tle


def transits(
    norad: int | TLERecord,
    lat: float,
    lon: float,
    alt_m: float = 0.0,
    days: float = 14.0,
    body: str = "sun",
    start: datetime | None = None,
) -> dict[str, Any]:
    """Solar or lunar transits of one catalog object over one observer.

    ``norad`` is a catalog number looked up in the app's TLE store, or a TLE. Returns
    ``{"transits": [{t, kind, sep_deg, duration_s, centreline_km, centreline, ...}], ...}``
    with the element set's epoch and the accuracy statement.
    """
    tle = norad if isinstance(norad, TLERecord) else _lookup_tle(int(norad))
    when = start or datetime.now(UTC)
    if when.tzinfo is None:
        when = when.replace(tzinfo=UTC)
    # a second guard behind datetime_to_jd's own UTC conversion (02c4d52): an offset such
    # as -05:00 is the same instant, and "from" is reported in UTC
    when = when.astimezone(UTC)
    days = max(1.0 / 24.0, min(float(days), MAX_DAYS))
    observer = Observer(name="observer", latitude_deg=lat, longitude_deg=lon,
                        altitude_km=max(-0.5, min(alt_m / 1000.0, 9.0)))
    epoch = tle.epoch if tle.epoch.tzinfo else tle.epoch.replace(tzinfo=UTC)
    epoch = epoch.astimezone(UTC)
    found = find_transits(sgp4_positions(tle), observer, when, days, body)
    for ev in found:
        age = (datetime.fromisoformat(ev["t"]) - epoch).total_seconds() / 86400.0
        ev["tle_age_days"] = round(age, 2)
        ev["stale"] = abs(age) > STALE_TLE_DAYS
        # the geometry's verdict stays readable; the label says how far to trust it
        ev["geometric_kind"] = ev["kind"]
        if abs(age) > INDICATIVE_TLE_DAYS:
            ev["kind"] = "indicative"
    lead = (when - epoch).total_seconds() / 86400.0
    warning = None
    if lead < -STALE_TLE_DAYS or lead + days > STALE_TLE_DAYS:
        far, edge = (lead, when) if abs(lead) >= abs(lead + days) else (
            lead + days, when + timedelta(days=days))
        warning = (
            f"The element set's epoch is {abs(far):.1f} days "
            f"{'before' if far >= 0 else 'after'} the "
            f"{'start' if edge == when else 'end'} of this search "
            f"({edge.isoformat(timespec='minutes')}); times and centre lines more than a few "
            "days from the epoch are a guide only, and events over "
            f"{INDICATIVE_TLE_DAYS:.0f} days from it are marked indicative. Load a fresh "
            "element set before travelling."
        )
    return {
        "norad_id": tle.norad_id,
        "name": tle.name,
        "body": body,
        "observer": {"lat": lat, "lon": lon, "alt_m": alt_m},
        "from": when.isoformat(timespec="seconds"),
        "days": round(days, 3),
        "tle_epoch": epoch.isoformat(timespec="seconds"),
        "tle_age_days": round(lead, 2),
        "warning": warning,
        "transits": found,
        "near_miss_deg": NEAR_MISS_DEG,
        "accuracy": ACCURACY,
        "source": "SGP4 (WGS72) on the loaded element set; Sun by Vallado algorithm 29, "
                  "Moon by Meeus chapter 47.",
    }
