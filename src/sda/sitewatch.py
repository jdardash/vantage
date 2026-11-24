"""Site watch: which imaging satellites see a place, and when.

For each Earth-observation satellite in :data:`IMAGERS` the module propagates the
orbit over a window (SGP4, WGS72, ECI), rotates the position into the earth-fixed
frame with :func:`sda.passes.eci_to_earth_fixed` and measures the great-circle
distance from the sub-satellite point to the site. Each local minimum of that
distance under ``swath/2 + 50 km`` is a pass: the time is refined by golden-section
search over one sample step either side, the pass is ``in_swath`` when the distance
is at most half the published swath width, and ``daylight`` when the Sun is above
the site's horizon.

Approximations, stated in :data:`NOTE` and in every response:

- The Earth is a sphere of radius 6371 km for the ground distance.
- The site's geodetic latitude is used as a geocentric one. The two differ by at
  most 0.19 deg (at 45 deg latitude), about 21 km on the ground, small against
  swaths of 185 to 3060 km.
- The swath is a strip of the published width centred on the ground track. Off-nadir
  pointing (Landsat and Sentinel-2 are nadir-only; MODIS and VIIRS are whiskbroom
  scanners) is not modelled.

The imager list and swath widths are the instrument teams' published figures, cross
checked against the imaging-sensor pack in gods-eye-view (MIT,
``src/data/local_data/imaging_sensors/imaging_sensors.json``); no code was copied.
Every NORAD id was checked on 2026-11-23 against the names in the locally cached
CelesTrak and Spacebook catalogs.
"""

from __future__ import annotations

import math
from collections.abc import Sequence
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta

import numpy as np
from sgp4.api import Satrec

from sda.passes import eci_to_earth_fixed, gmst_rad, solar_position_eci_km
from sda.propagator import build_satrec, datetime_to_jd, propagate_at
from sda.tle_store import TLEStore

GROUND_RADIUS_KM = 6371.0
EDGE_MARGIN_KM = 50.0
GOLDEN_TOLERANCE_S = 0.5
DEFAULT_HOURS = 48.0
DEFAULT_STEP_S = 30.0

NOTE = "Swath edges from published instrument widths; ground distance on a sphere."
NOTE_DETAIL = (
    " The site's latitude is taken as geocentric (under 0.2 deg of error, about 21 km),"
    " the swath is centred on the ground track with no off-nadir pointing, and pass"
    " times come from the catalog's TLEs, which drift along track as they age."
)

_INV_PHI = (math.sqrt(5.0) - 1.0) / 2.0


@dataclass(frozen=True)
class Imager:
    """One Earth-observation satellite and the swath of its main imager."""

    norad_id: int
    name: str
    instrument: str
    swath_km: float


@dataclass(frozen=True)
class SitePass:
    """The closest approach of one imager's ground track to the site."""

    norad_id: int
    name: str
    instrument: str
    time: datetime
    ground_distance_km: float
    in_swath: bool
    daylight: bool


IMAGERS: tuple[Imager, ...] = (
    Imager(39084, "Landsat 8", "OLI", 185.0),
    Imager(49260, "Landsat 9", "OLI-2", 185.0),
    Imager(40697, "Sentinel-2A", "MSI", 290.0),
    Imager(42063, "Sentinel-2B", "MSI", 290.0),
    Imager(60989, "Sentinel-2C", "MSI", 290.0),
    Imager(25994, "Terra", "MODIS", 2330.0),
    Imager(27424, "Aqua", "MODIS", 2330.0),
    Imager(37849, "Suomi NPP", "VIIRS", 3060.0),
    Imager(43013, "NOAA-20", "VIIRS", 3060.0),
    Imager(54234, "NOAA-21", "VIIRS", 3060.0),
)


# ---------------------------------------------------------------------------
# Geometry helpers
# ---------------------------------------------------------------------------


def site_unit_vector(lat_deg: float, lon_deg: float) -> np.ndarray:
    """Earth-fixed unit vector of a site, its latitude taken as geocentric."""
    lat = math.radians(lat_deg)
    lon = math.radians(lon_deg)
    return np.array([math.cos(lat) * math.cos(lon), math.cos(lat) * math.sin(lon),
                     math.sin(lat)])


def ground_distance_km(a_unit: np.ndarray, b_unit: np.ndarray) -> float:
    """Great-circle distance between two unit vectors on the 6371 km sphere."""
    # atan2 of the cross and dot products keeps full precision near zero.
    cross = float(np.linalg.norm(np.cross(a_unit, b_unit)))
    dot = float(np.dot(a_unit, b_unit))
    return GROUND_RADIUS_KM * math.atan2(cross, dot)


def local_solar_time(when: datetime, lon_deg: float) -> str:
    """Local mean solar time at a longitude as HH:MM (UTC plus lon/15 hours).

    A naive ``when`` is taken as UTC; an aware one is converted to UTC first.
    """
    if when.tzinfo is not None:
        when = when.astimezone(UTC)
    minutes = when.hour * 60.0 + when.minute + when.second / 60.0 + lon_deg * 4.0
    total = int(round(minutes)) % 1440
    return f"{total // 60:02d}:{total % 60:02d}"


def _earth_fixed_units(positions_eci: np.ndarray, gmst: np.ndarray) -> np.ndarray:
    """Rotate many ECI positions into earth-fixed unit vectors.

    The same rotation as :func:`sda.passes.eci_to_earth_fixed`, applied to a whole
    array at once; ``test_reported_time_is_the_closest_approach`` checks the two agree.
    """
    cos_g = np.cos(gmst)
    sin_g = np.sin(gmst)
    x = positions_eci[:, 0]
    y = positions_eci[:, 1]
    ef = np.column_stack([x * cos_g + y * sin_g, -x * sin_g + y * cos_g, positions_eci[:, 2]])
    units: np.ndarray = ef / np.linalg.norm(ef, axis=1, keepdims=True)
    return units


def _distance_at(satrec: Satrec, site: np.ndarray, when: datetime) -> float:
    """Ground distance from the sub-satellite point to the site at one instant."""
    state = propagate_at(satrec, when)
    ef = eci_to_earth_fixed(state.position_km, gmst_rad(when))
    return ground_distance_km(ef / np.linalg.norm(ef), site)


def _golden_minimum(
    satrec: Satrec, site: np.ndarray, lo: datetime, hi: datetime,
) -> tuple[datetime, float]:
    """Golden-section search for the closest approach between lo and hi."""
    span = (hi - lo).total_seconds()
    a, b = 0.0, span
    c = b - _INV_PHI * (b - a)
    d = a + _INV_PHI * (b - a)
    fc = _distance_at(satrec, site, lo + timedelta(seconds=c))
    fd = _distance_at(satrec, site, lo + timedelta(seconds=d))
    while b - a > GOLDEN_TOLERANCE_S:
        if fc < fd:
            b, d, fd = d, c, fc
            c = b - _INV_PHI * (b - a)
            fc = _distance_at(satrec, site, lo + timedelta(seconds=c))
        else:
            a, c, fc = c, d, fd
            d = a + _INV_PHI * (b - a)
            fd = _distance_at(satrec, site, lo + timedelta(seconds=d))
    best = (a + b) / 2.0
    when = lo + timedelta(seconds=best)
    return when, _distance_at(satrec, site, when)


def _sun_up(site: np.ndarray, when: datetime) -> bool:
    """True when the Sun's centre is above the site's (spherical) horizon."""
    sun_ef = eci_to_earth_fixed(solar_position_eci_km(when), gmst_rad(when))
    return float(np.dot(sun_ef, site)) > 0.0


# ---------------------------------------------------------------------------
# Site passes
# ---------------------------------------------------------------------------


def site_passes(
    store: TLEStore,
    lat_deg: float,
    lon_deg: float,
    start: datetime,
    hours: float = DEFAULT_HOURS,
    step_s: float = DEFAULT_STEP_S,
    imagers: Sequence[Imager] = IMAGERS,
) -> list[SitePass]:
    """Every pass of the given imagers over a site in ``[start, start + hours]``.

    A pass is a local minimum of the ground distance under ``swath/2 + 50 km``,
    sampled every ``step_s`` seconds and refined by golden section. Imagers missing
    from the catalog are skipped. Sorted by time.
    """
    if hours <= 0 or step_s <= 0:
        return []
    site = site_unit_vector(lat_deg, lon_deg)
    count = int(hours * 3600.0 // step_s) + 1
    offsets_s = np.arange(count, dtype=float) * step_s
    times = [start + timedelta(seconds=float(s)) for s in offsets_s]
    jd0, fr0 = datetime_to_jd(start)
    # Keep the (jd, fr) split: the whole day stays in jd, the offset goes in fr.
    jd = np.full(count, jd0)
    fr = fr0 + offsets_s / 86400.0
    gmst = np.array([gmst_rad(t) for t in times])

    found: list[SitePass] = []
    for imager in imagers:
        tle = store.get(imager.norad_id)
        if tle is None:
            continue
        satrec = build_satrec(tle)
        errors, positions, _ = satrec.sgp4_array(jd, fr)
        good = np.asarray(errors) == 0
        if not good.any():
            continue
        units = _earth_fixed_units(np.asarray(positions, dtype=float), gmst)
        dots = np.clip(units @ site, -1.0, 1.0)
        dist = GROUND_RADIUS_KM * np.arccos(dots)
        dist[~good] = np.inf
        limit = imager.swath_km / 2.0 + EDGE_MARGIN_KM
        # Interior local minima only: a minimum on the window's edge is a pass
        # that is still approaching or already leaving, so it is left out.
        interior = dist[1:-1]
        is_min = (interior <= dist[:-2]) & (interior < dist[2:]) & (interior < limit)
        for k in np.nonzero(is_min)[0] + 1:
            try:
                when, distance = _golden_minimum(satrec, site, times[k - 1], times[k + 1])
            except RuntimeError:
                continue  # SGP4 failed inside the bracket (a decaying orbit)
            if distance > limit:
                continue
            found.append(SitePass(
                norad_id=imager.norad_id,
                name=imager.name,
                instrument=imager.instrument,
                time=when,
                ground_distance_km=distance,
                in_swath=distance <= imager.swath_km / 2.0,
                daylight=_sun_up(site, when),
            ))
    found.sort(key=lambda p: (p.time, p.norad_id))
    return found
