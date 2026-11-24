"""Roof pitch, facing and shading from free USGS 3DEP lidar (United States only).

Google's Solar API reads a roof's pitch, facing and shade from its own surface
model. In the US the same can be read for free from the 3D Elevation Program
(3DEP) airborne lidar, which is public domain:

* the surface: the "USGS 3DEP Lidar Digital Surface Model" collection on
  Microsoft Planetary Computer (keyless). It is made from the 3DEP point clouds
  with every non-noise return kept, so roofs, trees, walls and chimneys are all
  in it. Its native cell is 2 m; it is asked for at 1 m with bilinear
  resampling, which smooths it but adds no detail.
* the ground: the USGS 3DEP bare-earth DEM ImageServer
  (``elevation.nationalmap.gov``, keyless, 1 m where lidar exists). Bare earth
  has buildings and trees removed, so it can never give a roof pitch; it is used
  only to tell roof cells from ground cells in a loosely drawn outline and to
  report the building's height. The USGS ImageServer offers no surface model.

From the surface under the roof outline the slope of every cell is binned by
facing into roof faces; the face that looks most nearly towards the equator
(with at least 15 % of the roof) is fitted with a least-squares plane, which
gives the tilt and the compass azimuth handed to PVGIS through
``sda.solar.estimate``.

Shade: from up to 60 points on that face, a horizon profile (72 directions,
5 degrees apart, out to the edge of the sampled box) is traced across the
surface. For one representative day per month (Klein's mean days), hour by
hour, the sun's position (``sda.passes``) is compared with each point's horizon
in the sun's direction: below it, that point's direct sunlight is lost. The
loss is weighted by clear-sky direct light on the tilted panel (Meinel) against
direct plus diffuse (diffuse is taken as 0.1 of direct and never blocked), the
simple horizon adjustment of pvlib's example
``plot_simple_irradiance_adjustment_for_horizon_shading``.

Only the near-field loss (inside the sampled box) is computed here and it is
sent to PVGIS as ``shading_loss_pct``. The horizon itself is not sent as
``userhorizon``: that would replace PVGIS's own terrain horizon for distant hills
and count the near shade twice.
"""

from __future__ import annotations

import functools
import io
import math
import time
from collections.abc import Mapping, Sequence
from datetime import UTC, datetime, timedelta
from typing import Any

import httpx
import numpy as np

from sda import hostthrottle
from sda.passes import Observer, eci_to_earth_fixed, gmst_rad, solar_position_eci_km

R_EARTH_M = 6371008.8
M_PER_DEG = R_EARTH_M * math.pi / 180.0

PC_HOST = "planetarycomputer.microsoft.com"
PC_STAC_SEARCH = "https://planetarycomputer.microsoft.com/api/stac/v1/search"
PC_CROP = (
    "https://planetarycomputer.microsoft.com/api/data/v1/item/bbox/"
    "{w:.7f},{s:.7f},{e:.7f},{n:.7f}/{nx}x{ny}.npy"
)
DSM_COLLECTION = "3dep-lidar-dsm"
USGS_HOST = "elevation.nationalmap.gov"
USGS_DEM = (
    "https://elevation.nationalmap.gov/arcgis/rest/services/3DEPElevation/ImageServer/exportImage"
)
USER_AGENT = "vantage/0.2 (worldview solar lidar)"

CELL_M = 1.0
SURROUND_M = 50.0
MAX_ROOF_SPAN_M = 150.0
MIN_ROOF_CELLS = 6
MIN_ROOF_HEIGHT_M = 1.5
MIN_RAISED_SHARE = 0.3
FLAT_DEG = 8.0
MAX_FACE_DEG = 60.0
MIN_FACE_SHARE = 0.15
STANDOFF_M = 0.3
MIN_RAY_M = 2.0
AZ_STEP_DEG = 5.0
MAX_POINTS = 60
DIFFUSE_SHARE = 0.1
YEAR = 2025
REP_DAYS = ((1, 17), (2, 16), (3, 16), (4, 15), (5, 15), (6, 11),
            (7, 17), (8, 16), (9, 15), (10, 15), (11, 14), (12, 10))
DAYS_IN_MONTH = (31, 28, 31, 30, 31, 30, 31, 31, 30, 31, 30, 31)

CACHE_TTL_S = 30 * 24 * 3600.0
CACHE_MAX = 128

KEEP = "the tilt and facing stay manual."
OUTSIDE_US = (
    "Lidar roof shading uses USGS 3DEP, which covers the United States only; " + KEEP
)
NO_SURVEY = (
    "USGS 3DEP has no lidar surface model here yet (only bare-earth elevation, which "
    "leaves out buildings and trees); " + KEEP
)
UNREACHABLE = (
    "The lidar servers (Microsoft Planetary Computer, USGS) did not answer; " + KEEP
)
BUSY = "The lidar servers are busy (too many requests); " + KEEP
TOO_BIG = (
    f"That outline spans more than {MAX_ROOF_SPAN_M:g} m, too big for one roof; " + KEEP
)
NO_BUILDING = (
    "The lidar survey ({year}) shows no building above the ground here (built since, "
    "or the outline is off the roof); " + KEEP
)
TOO_FEW = "The lidar has only {n} one-metre cells on this roof; " + KEEP
NO_SURFACE = "The lidar surface has a gap over this roof; " + KEEP

DSM_TEXT = (
    "USGS 3DEP lidar surface model (all returns: roofs, trees and walls kept), "
    "2 m cells read at 1 m"
)
ATTRIBUTION = (
    "Lidar: USGS 3D Elevation Program (public domain), surface model via Microsoft "
    "Planetary Computer; ground: USGS 3DEP bare-earth DEM"
)
METHOD = (
    "Clear-sky sun hour by hour on one day a month; direct light is lost where a "
    "panel point's horizon is above the sun, diffuse light is taken as unblocked."
)

# Coarse boxes: the 50 states, Puerto Rico and the US Virgin Islands, Guam.
US_BOXES = (
    (24.3, -125.0, 49.5, -66.8),
    (51.0, -180.0, 71.6, -129.9),
    (51.0, 172.0, 53.1, 180.0),
    (18.8, -160.3, 22.3, -154.7),
    (17.6, -67.4, 18.6, -64.5),
    (13.2, 144.6, 13.7, 145.0),
)


class LidarUnavailable(Exception):
    """A lidar server could not be asked; the message is the sentence to show."""


_cache: dict[tuple[Any, ...], tuple[float, dict[str, Any]]] = {}


def clear_cache() -> None:
    """Forget every cached analysis (tests)."""
    _cache.clear()


def in_us(lat: float, lon: float) -> bool:
    """True inside the coarse boxes 3DEP can cover (the server still checks for a survey)."""
    return any(s <= lat <= n and w <= lon <= e for s, w, n, e in US_BOXES)


def unavailable(reason: str) -> dict[str, Any]:
    return {"available": False, "reason": reason}


# ---------------------------------------------------------------- geometry


def angle_gap(a: float, b: float) -> float:
    d = abs((a - b) % 360.0)
    return 360.0 - d if d > 180.0 else d


def compass(deg: float) -> str:
    names = ("N", "NE", "E", "SE", "S", "SW", "W", "NW")
    return names[int(round((deg % 360.0) / 45.0)) % 8]


def ring_centroid(ring: Sequence[Sequence[float]]) -> tuple[float, float]:
    """Mean (lat, lon) of the corners of a [[lon, lat], ...] ring."""
    lon0 = float(ring[0][0])
    lons = [lon0 + ((float(p[0]) - lon0 + 540.0) % 360.0 - 180.0) for p in ring]
    lats = [float(p[1]) for p in ring]
    lon = sum(lons) / len(lons)
    return sum(lats) / len(lats), (lon + 540.0) % 360.0 - 180.0


def to_local(ring: Sequence[Sequence[float]], lat0: float, lon0: float) -> np.ndarray:
    """Ring corners as metres east (x) and north (y) of (lat0, lon0)."""
    k = math.cos(math.radians(lat0))
    out = [
        (((float(p[0]) - lon0 + 540.0) % 360.0 - 180.0) * M_PER_DEG * k,
         (float(p[1]) - lat0) * M_PER_DEG)
        for p in ring
    ]
    return np.array(out, dtype=float)


def grid_xy(n: int, cell_m: float = CELL_M) -> tuple[np.ndarray, np.ndarray]:
    """Cell-centre x (east) and y (north) of an n x n grid centred on the origin.

    Row 0 is the northern edge, as an image is laid out.
    """
    half = n * cell_m / 2.0
    c = -half + (np.arange(n) + 0.5) * cell_m
    x = np.broadcast_to(c[None, :], (n, n))
    y = np.broadcast_to(-c[:, None], (n, n))
    return x, y


def inside(xy: np.ndarray, x: np.ndarray, y: np.ndarray) -> np.ndarray:
    """Ray-casting point-in-polygon for every (x, y)."""
    out = np.zeros(x.shape, dtype=bool)
    n = len(xy)
    for i in range(n):
        x1, y1 = xy[i]
        x2, y2 = xy[(i + 1) % n]
        if y1 == y2:
            continue
        crosses = (y1 > y) != (y2 > y)
        xc = x1 + (y - y1) * (x2 - x1) / (y2 - y1)
        out ^= crosses & (x < xc)
    return out


def plane_fit(x: np.ndarray, y: np.ndarray, z: np.ndarray) -> tuple[float, float, float]:
    """Least-squares plane z = a x + b y + c through roof cells.

    Returns (tilt_deg, azimuth_deg, rmse_m): the tilt from horizontal and the
    compass bearing the plane faces (its downhill direction, 0 north, 90 east).
    """
    a_mat = np.column_stack([x, y, np.ones_like(x)])
    coef, *_ = np.linalg.lstsq(a_mat, z, rcond=None)
    a, b = float(coef[0]), float(coef[1])
    resid = z - a_mat @ coef
    rmse = float(np.sqrt(np.mean(resid ** 2))) if len(z) else 0.0
    tilt = math.degrees(math.atan(math.hypot(a, b)))
    azimuth = math.degrees(math.atan2(-a, -b)) % 360.0
    return tilt, azimuth, rmse


def roof_faces(
    dsm: np.ndarray, roof: np.ndarray, x: np.ndarray, y: np.ndarray, cell_m: float = CELL_M
) -> list[dict[str, Any]]:
    """Group roof cells into faces by facing and fit a plane to each.

    Cells whose four neighbours are all roof are used when there are enough of
    them (edge cells see the drop to the ground), and cells steeper than 60
    degrees (walls, eaves) are left out. Roofs are laid out square to the
    building, so the facings are folded into four 90-degree sectors turned to
    the roof's own dominant direction (the weighted circular mean of four times
    the facing); a cell under 8 degrees is "flat". A face holds at least 10 % of
    the cells; its plane is fitted twice, dropping cells more than two RMS away.
    """
    d_row, d_col = np.gradient(dsm, cell_m)
    dzdx, dzdy = d_col, -d_row
    padded = np.pad(roof, 1, constant_values=False)
    interior = (roof & padded[:-2, 1:-1] & padded[2:, 1:-1]
                & padded[1:-1, :-2] & padded[1:-1, 2:])
    use = interior if int(interior.sum()) >= MIN_ROOF_CELLS else roof
    slope = np.degrees(np.arctan(np.hypot(dzdx, dzdy)))
    use = use & np.isfinite(slope) & (slope <= MAX_FACE_DEG)
    total = int(use.sum())
    if total == 0:
        return []
    aspect = np.degrees(np.arctan2(-dzdx, -dzdy)) % 360.0
    tilted = use & (slope >= FLAT_DEG)
    weight = np.sin(np.radians(slope[tilted]))
    four = np.radians(4.0 * aspect[tilted])
    turn = math.degrees(math.atan2(float(np.sum(weight * np.sin(four))),
                                   float(np.sum(weight * np.cos(four))))) / 4.0
    sector = np.where(slope < FLAT_DEG, -1,
                      np.round(((aspect - turn) % 360.0) / 90.0).astype(int) % 4)
    faces = []
    for key in sorted(set(sector[use].tolist())):
        cells = use & (sector == key)
        if int(cells.sum()) < max(3, 0.1 * total):
            continue
        tilt, azimuth, rmse = plane_fit(x[cells], y[cells], dsm[cells])
        tilt_r, az_r = math.radians(tilt), math.radians(azimuth)
        # Residuals of the first plane, to drop chimneys, vents and overhanging trees.
        a = -math.tan(tilt_r) * math.sin(az_r)
        b = -math.tan(tilt_r) * math.cos(az_r)
        z_fit = a * x + b * y
        offset = float(np.median(dsm[cells] - z_fit[cells]))
        keep = cells & (np.abs(dsm - z_fit - offset) <= max(2.0 * rmse, 0.1))
        if int(keep.sum()) >= max(3, 0.6 * int(cells.sum())):
            cells = keep
            tilt, azimuth, rmse = plane_fit(x[cells], y[cells], dsm[cells])
        count = int(cells.sum())
        faces.append({"cells": count, "share": round(count / total, 3), "flat": key == -1,
                      "tilt_deg": tilt, "azimuth_deg": azimuth, "rmse_m": rmse,
                      "mask": cells})
    return faces


def choose_face(faces: Sequence[dict[str, Any]], lat: float) -> dict[str, Any] | None:
    """The face for panels: the sloped face nearest the equator, else flat, else the largest."""
    if not faces:
        return None
    equator = 180.0 if lat >= 0 else 0.0
    big = [f for f in faces if f["share"] >= MIN_FACE_SHARE] or list(faces)
    sloped = [f for f in big if not f["flat"] and angle_gap(f["azimuth_deg"], equator) <= 90.0]
    if sloped:
        return max(sloped, key=lambda f: f["cells"] * (0.5 + 0.5 * math.cos(
            math.radians(angle_gap(f["azimuth_deg"], equator)))))
    flats = [f for f in big if f["flat"]]
    if flats:
        return max(flats, key=lambda f: f["cells"])
    return max(big, key=lambda f: f["cells"])


# ---------------------------------------------------------------- horizon


def horizon_profiles(
    dsm: np.ndarray,
    rows: np.ndarray,
    cols: np.ndarray,
    z0: np.ndarray,
    cell_m: float = CELL_M,
    az_step_deg: float = AZ_STEP_DEG,
) -> np.ndarray:
    """Horizon elevation (degrees, 0 or more) seen from each point, per azimuth.

    Azimuths run from north clockwise in ``az_step_deg`` steps. Rays step one
    cell at a time from ``MIN_RAY_M`` out to the edge of the grid; cells with no
    surface block nothing.
    """
    n_rows, n_cols = dsm.shape
    az = np.radians(np.arange(0.0, 360.0, az_step_deg))
    max_d = math.hypot(n_rows, n_cols) * cell_m
    dist = np.arange(MIN_RAY_M, max_d + cell_m, cell_m)
    d_east = np.sin(az)[:, None] * dist[None, :] / cell_m
    d_north = np.cos(az)[:, None] * dist[None, :] / cell_m
    surface = np.where(np.isfinite(dsm), dsm, -np.inf)
    out = np.zeros((len(rows), len(az)))
    for i, (r0, c0, h0) in enumerate(zip(rows, cols, z0, strict=True)):
        rr = np.rint(r0 - d_north).astype(int)
        cc = np.rint(c0 + d_east).astype(int)
        ok = (rr >= 0) & (rr < n_rows) & (cc >= 0) & (cc < n_cols)
        z = np.full(rr.shape, -np.inf)
        z[ok] = surface[rr[ok], cc[ok]]
        with np.errstate(invalid="ignore"):
            ang = np.degrees(np.arctan2(z - h0, dist[None, :]))
        ang = np.where(np.isfinite(ang), ang, -90.0)
        out[i] = np.maximum(ang.max(axis=1), 0.0)
    return out


def horizon_at(profiles: np.ndarray, azimuth_deg: float, az_step_deg: float = AZ_STEP_DEG
               ) -> np.ndarray:
    """Each point's horizon in one direction, interpolated between profile azimuths."""
    n = profiles.shape[1]
    pos = (azimuth_deg % 360.0) / az_step_deg
    i0 = int(math.floor(pos)) % n
    w = pos - math.floor(pos)
    return profiles[:, i0] * (1.0 - w) + profiles[:, (i0 + 1) % n] * w


# ---------------------------------------------------------------- the sun


def _sun_from(site_km: np.ndarray, lat: float, lon: float, when: datetime) -> tuple[float, float]:
    sun = eci_to_earth_fixed(solar_position_eci_km(when), gmst_rad(when)) - site_km
    la, lo = math.radians(lat), math.radians(lon)
    east = -math.sin(lo) * sun[0] + math.cos(lo) * sun[1]
    north = (-math.sin(la) * math.cos(lo) * sun[0] - math.sin(la) * math.sin(lo) * sun[1]
             + math.cos(la) * sun[2])
    up = (math.cos(la) * math.cos(lo) * sun[0] + math.cos(la) * math.sin(lo) * sun[1]
          + math.sin(la) * sun[2])
    elevation = math.degrees(math.atan2(up, math.hypot(east, north)))
    return math.degrees(math.atan2(east, north)) % 360.0, elevation


def sun_az_el(lat: float, lon: float, when: datetime) -> tuple[float, float]:
    """Sun azimuth (0 N, 90 E) and elevation in degrees, no refraction.

    The project's own sun (``sda.passes.solar_position_eci_km``, the
    Astronomical Almanac low-precision series, about 0.01 degree) turned to the
    site's horizon the way ``sda.passes.look_angles`` does it. Against NREL
    SPA's worked example (Golden, Colorado, 2003-10-17 19:30:30 UTC) it agrees
    to 0.01 degree.
    """
    site = Observer(latitude_deg=lat, longitude_deg=lon, altitude_km=0.0)
    return _sun_from(site.earth_fixed_position_km(), lat, lon, when)


@functools.lru_cache(maxsize=256)
def sun_table(lat: float, lon: float) -> tuple[tuple[tuple[float, float], ...], ...]:
    """(azimuth, elevation) at solar hours 0.5 to 23.5 of each month's representative day."""
    site = Observer(latitude_deg=lat, longitude_deg=lon, altitude_km=0.0).earth_fixed_position_km()
    out = []
    for month, day in REP_DAYS:
        noon = datetime(YEAR, month, day, 12, tzinfo=UTC) - timedelta(hours=lon / 15.0)
        out.append(tuple(_sun_from(site, lat, lon, noon + timedelta(hours=k - 11.5))
                         for k in range(24)))
    return tuple(out)


def clear_sky_dni(elevation_deg: float) -> float:
    """Clear-sky direct normal irradiance, W/m2 (Meinel with Kasten-Young air mass)."""
    if elevation_deg <= 0.0:
        return 0.0
    air_mass = 1.0 / (math.sin(math.radians(elevation_deg))
                      + 0.50572 * (elevation_deg + 6.07995) ** -1.6364)
    return float(1353.0 * 0.7 ** (air_mass ** 0.678))


def cos_incidence(sun_az: float, sun_el: float, tilt: float, azimuth: float) -> float:
    e, t = math.radians(sun_el), math.radians(tilt)
    return (math.sin(e) * math.cos(t)
            + math.cos(e) * math.sin(t) * math.cos(math.radians(sun_az - azimuth)))


def shading(
    lat: float, lon: float, profiles: np.ndarray, tilt_deg: float, azimuth_deg: float
) -> dict[str, Any]:
    """Hour by hour shade on one day per month, and the energy it costs.

    ``hourly_shade[m][h]`` is the fraction of panel points in shade at local
    solar hour h + 0.5 of month m, or None when no direct sun reaches the panel
    (night, or the sun behind it). ``horizon_at_sun_deg`` is the median horizon
    in the sun's direction and ``sun_elevation_deg`` the sun's height, so each
    daylight hour reads as "sun at X, roof horizon at Y".
    """
    shade_rows: list[list[float | None]] = []
    sun_rows: list[list[float | None]] = []
    hz_rows: list[list[float | None]] = []
    monthly: list[float] = []
    lost_year = total_year = 0.0
    cos_t = math.cos(math.radians(tilt_deg))
    suns = sun_table(round(lat, 3), round(lon, 3))
    for days, day_suns in zip(DAYS_IN_MONTH, suns, strict=True):
        shade_row: list[float | None] = []
        sun_row: list[float | None] = []
        hz_row: list[float | None] = []
        lost = total = 0.0
        for az, el in day_suns:
            if el <= 0.0:
                shade_row.append(None)
                sun_row.append(None)
                hz_row.append(None)
                continue
            hz = horizon_at(profiles, az)
            sun_row.append(round(el, 1))
            hz_row.append(round(float(np.median(hz)), 1))
            dni = clear_sky_dni(el)
            beam = dni * max(0.0, cos_incidence(az, el, tilt_deg, azimuth_deg))
            total += beam + DIFFUSE_SHARE * dni * (1.0 + cos_t) / 2.0
            if beam <= 0.0:
                shade_row.append(None)
                continue
            frac = float(np.mean(el < hz))
            lost += beam * frac
            shade_row.append(round(frac, 3))
        shade_rows.append(shade_row)
        sun_rows.append(sun_row)
        hz_rows.append(hz_row)
        monthly.append(round(100.0 * lost / total, 1) if total > 0 else 0.0)
        lost_year += lost * days
        total_year += total * days
    return {
        "shading_loss_pct": round(100.0 * lost_year / total_year, 1) if total_year else 0.0,
        "monthly_shading_pct": monthly,
        "days": [f"{YEAR}-{m:02d}-{d:02d}" for m, d in REP_DAYS],
        "hourly_shade": shade_rows,
        "sun_elevation_deg": sun_rows,
        "horizon_at_sun_deg": hz_rows,
    }


# ---------------------------------------------------------------- analysis


def analyse_grid(
    dsm: np.ndarray,
    dtm: np.ndarray | None,
    ring_xy: np.ndarray,
    lat: float,
    lon: float,
    cell_m: float = CELL_M,
    survey_year: int | None = None,
) -> dict[str, Any]:
    """Pitch, facing and shade of the roof inside ``ring_xy`` on a surface grid.

    ``dsm`` (and ``dtm`` when known) are n x n grids centred on the ring's
    centroid at ``cell_m``, row 0 north; ``ring_xy`` is in metres east and north
    of that centre.
    """
    n = dsm.shape[0]
    x, y = grid_xy(n, cell_m)
    ring_cells = inside(ring_xy, x, y)
    roof = ring_cells & np.isfinite(dsm)
    if int(ring_cells.sum()) >= MIN_ROOF_CELLS and int(roof.sum()) < 0.5 * int(ring_cells.sum()):
        return unavailable(NO_SURFACE)
    building_h = None
    if dtm is not None and dtm.shape == dsm.shape:
        hag = dsm - dtm
        raised = roof & np.isfinite(hag) & (hag >= MIN_ROOF_HEIGHT_M)
        if int(roof.sum()) >= MIN_ROOF_CELLS and int(raised.sum()) < max(
                MIN_ROOF_CELLS, MIN_RAISED_SHARE * int(roof.sum())):
            return unavailable(NO_BUILDING.format(year=survey_year or "on file"))
        if int(raised.sum()) >= MIN_ROOF_CELLS:
            roof = raised
            building_h = round(float(np.median(hag[raised])), 1)
    count = int(roof.sum())
    if count < MIN_ROOF_CELLS:
        return unavailable(TOO_FEW.format(n=count))
    faces = roof_faces(dsm, roof, x, y, cell_m)
    face = choose_face(faces, lat)
    if face is None:
        return unavailable(TOO_FEW.format(n=count))
    tilt, azimuth = face["tilt_deg"], face["azimuth_deg"]
    if face["flat"] or tilt < 1.0:
        azimuth = 180.0 if lat >= 0 else 0.0
    rows, cols = np.nonzero(face["mask"])
    if len(rows) > MAX_POINTS:
        pick = np.linspace(0, len(rows) - 1, MAX_POINTS).round().astype(int)
        rows, cols = rows[pick], cols[pick]
    z0 = dsm[rows, cols] + STANDOFF_M
    profiles = horizon_profiles(dsm, rows, cols, z0, cell_m)
    shade = shading(lat, lon, profiles, tilt, azimuth)
    return {
        "available": True,
        "tilt_deg": round(tilt, 1),
        "azimuth_deg": round(azimuth, 1),
        "compass": compass(azimuth),
        "flat": bool(face["flat"]),
        "fit_rmse_m": round(face["rmse_m"], 2),
        "roof_cells": count,
        "face_cells": int(face["cells"]),
        # The face's share of the roof, measured along its slope: the area panels can use.
        "face_area_m2": round(face["share"] * count * cell_m * cell_m
                              / max(0.1, math.cos(math.radians(tilt))), 1),
        "faces": [{"tilt_deg": round(f["tilt_deg"], 1), "azimuth_deg": round(f["azimuth_deg"]),
                   "compass": "flat" if f["flat"] else compass(f["azimuth_deg"]),
                   "share": f["share"]} for f in faces],
        "building_height_m": building_h,
        "horizon_deg": [round(float(v), 1) for v in np.median(profiles, axis=0)],
        "horizon_step_deg": AZ_STEP_DEG,
        "surround_m": round(n * cell_m / 2.0, 1),
        **shade,
        "method": METHOD,
    }


def parse_npy(content: bytes) -> np.ndarray:
    """The Planetary Computer crop: a (2, ny, nx) float array, data then mask (0 = none)."""
    arr = np.load(io.BytesIO(content), allow_pickle=False)
    if arr.ndim != 3 or arr.shape[0] < 1:
        raise ValueError("unexpected surface crop shape")
    data = arr[0].astype(float)
    if arr.shape[0] > 1:
        data = np.where(arr[-1] > 0, data, np.nan)
    return np.where(np.isfinite(data) & (data > -1000.0), data, np.nan)


def parse_bsq(content: bytes, nx: int, ny: int) -> np.ndarray:
    """The ImageServer's raw float32 band (a bit mask may follow; it is ignored)."""
    need = nx * ny * 4
    if len(content) < need:
        raise ValueError("short elevation answer")
    data = np.frombuffer(content[:need], dtype="<f4").reshape(ny, nx).astype(float)
    return np.where(np.isfinite(data) & (data > -1000.0), data, np.nan)


def pick_item(
    features: Sequence[Mapping[str, Any]], bbox: Sequence[float]
) -> dict[str, Any] | None:
    """The newest surface-model tile, preferring one that holds the whole box."""
    w, s, e, n = bbox
    best: tuple[tuple[int, str], dict[str, Any]] | None = None
    for f in features:
        fid = f.get("id")
        props = f.get("properties") or {}
        if not isinstance(fid, str):
            continue
        when = str(props.get("start_datetime") or props.get("datetime") or "")
        fb = f.get("bbox") or []
        holds = len(fb) >= 4 and fb[0] <= w and fb[1] <= s and fb[2] >= e and fb[3] >= n
        key = (1 if holds else 0, when)
        if best is None or key > best[0]:
            year = int(when[:4]) if when[:4].isdigit() else None
            best = (key, {"id": fid, "year": year, "survey": fid.split("-dsm")[0]})
    return best[1] if best else None


async def _get(host: str, method: str, url: str, **kw: Any) -> httpx.Response:
    await hostthrottle.wait_turn(host)
    try:
        async with httpx.AsyncClient(timeout=30.0, headers={"User-Agent": USER_AGENT}) as client:
            resp = await client.request(method, url, **kw)
    except httpx.HTTPError as exc:
        raise LidarUnavailable(UNREACHABLE) from exc
    if resp.status_code == 429:
        raise LidarUnavailable(BUSY)
    return resp


async def find_surface_item(
    lat: float, lon: float, bbox: Sequence[float]
) -> dict[str, Any] | None:
    """The 3DEP surface-model tile under a spot, or None where there is no survey."""
    body = {"collections": [DSM_COLLECTION],
            "intersects": {"type": "Point", "coordinates": [lon, lat]}, "limit": 20}
    resp = await _get(PC_HOST, "POST", PC_STAC_SEARCH, json=body)
    if resp.status_code != 200:
        raise LidarUnavailable(UNREACHABLE)
    try:
        features = resp.json().get("features") or []
    except ValueError as exc:
        raise LidarUnavailable(UNREACHABLE) from exc
    return pick_item(features, bbox)


async def fetch_surface(item_id: str, bbox: Sequence[float], n: int) -> np.ndarray:
    w, s, e, nn = bbox
    url = PC_CROP.format(w=w, s=s, e=e, n=nn, nx=n, ny=n)
    params = {"collection": DSM_COLLECTION, "item": item_id, "assets": "data",
              "resampling": "bilinear", "reproject": "bilinear"}
    resp = await _get(PC_HOST, "GET", url, params=params)
    if resp.status_code != 200:
        raise LidarUnavailable(UNREACHABLE)
    try:
        return parse_npy(resp.content)
    except ValueError as exc:
        raise LidarUnavailable(UNREACHABLE) from exc


async def fetch_ground(bbox: Sequence[float], n: int) -> np.ndarray | None:
    """USGS 3DEP bare earth on the same grid, or None (it only refines the answer)."""
    w, s, e, nn = bbox
    params = {"bbox": f"{w:.7f},{s:.7f},{e:.7f},{nn:.7f}", "bboxSR": "4326", "imageSR": "4326",
              "size": f"{n},{n}", "format": "bsq", "pixelType": "F32",
              "interpolation": "RSP_BilinearInterpolation", "f": "image"}
    try:
        resp = await _get(USGS_HOST, "GET", USGS_DEM, params=params)
        if resp.status_code != 200:
            return None
        return parse_bsq(resp.content, n, n)
    except (LidarUnavailable, ValueError):
        return None


def crop_box(lat: float, lon: float, half_m: float) -> tuple[float, float, float, float]:
    dlat = half_m / M_PER_DEG
    dlon = half_m / (M_PER_DEG * max(0.01, math.cos(math.radians(lat))))
    return lon - dlon, lat - dlat, lon + dlon, lat + dlat


async def analyse(
    ring: Sequence[Sequence[float]], surround_m: float = SURROUND_M
) -> dict[str, Any]:
    """Lidar pitch, facing and shade for a roof ring [[lon, lat], ...].

    Always a dict: ``available`` False comes with a ``reason`` sentence.
    """
    pts = [(float(p[0]), float(p[1])) for p in ring]
    if len(pts) > 1 and pts[0] == pts[-1]:
        pts.pop()
    if len(pts) < 3:
        raise ValueError("A roof needs at least 3 corners.")
    lat, lon = ring_centroid(pts)
    if not in_us(lat, lon):
        return unavailable(OUTSIDE_US)
    xy = to_local(pts, lat, lon)
    span = float(np.max(np.abs(xy))) * 2.0
    if span > MAX_ROOF_SPAN_M:
        return unavailable(TOO_BIG)
    key = (tuple((round(a, 6), round(b, 6)) for a, b in pts), surround_m)
    now = time.monotonic()
    hit = _cache.get(key)
    if hit and now - hit[0] < CACHE_TTL_S:
        return hit[1]

    n = int(math.ceil((span / 2.0 + surround_m) / CELL_M)) * 2
    bbox = crop_box(lat, lon, n * CELL_M / 2.0)
    try:
        item = await find_surface_item(lat, lon, bbox)
        if item is None:
            result = unavailable(NO_SURVEY)
        else:
            dsm = await fetch_surface(item["id"], bbox, n)
            dtm = await fetch_ground(bbox, n)
            result = analyse_grid(dsm, dtm, xy, lat, lon, CELL_M, item.get("year"))
            if result.get("available"):
                result.update({
                    "lat": round(lat, 6), "lon": round(lon, 6),
                    "survey": item["survey"], "survey_year": item.get("year"),
                    "product": "DSM", "product_text": DSM_TEXT,
                    "ground": "USGS 3DEP bare-earth DEM" if dtm is not None else None,
                    "attribution": ATTRIBUTION,
                })
    except LidarUnavailable as exc:
        return unavailable(str(exc))
    if len(_cache) >= CACHE_MAX:
        _cache.pop(min(_cache, key=lambda k: _cache[k][0]), None)
    _cache[key] = (now, result)
    return result
