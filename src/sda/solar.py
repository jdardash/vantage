"""Solar yield for any roof, from PVGIS (EU Joint Research Centre, keyless).

Google Earth's paid plans sell "building and solar designs". The same answer for
a roof comes free from PVGIS 5.3 ``PVcalc``: monthly and yearly energy from a
fixed, grid-connected crystalline-silicon array, using satellite radiation data
(SARAH3 over Europe, Africa and most of Asia, NSRDB over the Americas, ERA5
elsewhere) and PVGIS's own terrain horizon.

The roof becomes an array like this:

* the panel area is the roof area times a 0.7 packing factor (edges, vents,
  walkways), and the peak power is that area times 1 kW/m2 of standard test
  irradiance times the module efficiency (0.2 by default);
* the tilt is the roof pitch (30 degrees unless the caller knows better) and the
  azimuth is a compass bearing (0 north, 90 east, 180 south), which PVGIS wants
  as an "aspect" with 0 south, -90 east and 90 west;
* 14 % system loss (PVGIS's own default: cables, inverter, dirt).

PVGIS output scales exactly with peak power, so every request asks for 1 kWp
and the answer is scaled: one cached request serves every roof size at a spot.
Answers are cached for 30 days per 0.001 degree cell, tilt and azimuth.

Hooks left for roof shading from lidar (Task P5b): ``estimate`` takes the tilt
and azimuth as plain numbers (P5b derives them from the roof's own surface),
``horizon_deg`` (a horizon profile sent to PVGIS as ``userhorizon``, starting at
north and going clockwise) and ``shading_loss_pct`` (a loss applied after PVGIS,
for shade from nearby trees and buildings that a horizon cannot describe).
"""

from __future__ import annotations

import math
import time
from collections.abc import Mapping, Sequence
from typing import Any

import httpx

from sda import hostthrottle

PVGIS_URL = "https://re.jrc.ec.europa.eu/api/v5_3/PVcalc"
PVGIS_HOST = "re.jrc.ec.europa.eu"
USER_AGENT = "vantage/0.2 (worldview solar)"
SOURCE = "PVGIS"
ATTRIBUTION = "Solar estimate: PVGIS 5.3, (c) European Union, Joint Research Centre"

DEFAULT_EFFICIENCY = 0.2
PACKING_FACTOR = 0.7
STC_KW_PER_M2 = 1.0
DEFAULT_LOSS_PCT = 14.0
DEFAULT_TILT_DEG = 30.0

CACHE_TTL_S = 30 * 24 * 3600.0
CACHE_MAX = 512
CELL_DEG = 0.001

NO_DATA = "PVGIS has no data here"
BUSY = "PVGIS is busy (too many requests); try again in a minute."
UNAVAILABLE = (
    "PVGIS did not answer (no network, or the JRC server is down); try again later."
)


class SolarNoData(Exception):
    """PVGIS answered that it has no data for the spot (sea, outside its maps)."""

    def __init__(self, reason: str = "") -> None:
        self.reason = reason
        text = NO_DATA
        if reason:
            text += f" (PVGIS says: {reason.rstrip('.')})"
        super().__init__(text + ".")


class SolarUnavailable(Exception):
    """PVGIS could not be asked: busy, offline, or an answer that did not parse."""


# key -> (monotonic time, per-kWp result)
_cache: dict[tuple[Any, ...], tuple[float, dict[str, Any]]] = {}


def clear_cache() -> None:
    """Forget every cached answer (tests)."""
    _cache.clear()


# ---------------------------------------------------------------- geometry


def peak_power_kw(area_m2: float, efficiency: float = DEFAULT_EFFICIENCY) -> float:
    """Peak power of panels covering a roof: area x 1 kW/m2 x efficiency x 0.7 packing."""
    if not (math.isfinite(area_m2) and area_m2 > 0):
        return 0.0
    return round(area_m2 * STC_KW_PER_M2 * efficiency * PACKING_FACTOR, 3)


def panel_area_m2(area_m2: float) -> float:
    """The part of a roof that panels cover (the 0.7 packing factor)."""
    return round(max(0.0, area_m2) * PACKING_FACTOR, 1)


def azimuth_to_aspect(azimuth_deg: float) -> float:
    """Compass azimuth (0 N, 90 E, 180 S, 270 W) to PVGIS aspect (0 S, -90 E, 90 W)."""
    aspect = (float(azimuth_deg) - 180.0) % 360.0
    if aspect > 180.0:
        aspect -= 360.0
    return round(aspect, 1) + 0.0  # +0.0 turns -0.0 into 0.0


def equator_facing_azimuth(lat: float) -> float:
    """The compass bearing that faces the equator: south in the north, north in the south."""
    return 180.0 if lat >= 0 else 0.0


# ---------------------------------------------------------------- parsing


def parse_pvcalc(data: Mapping[str, Any]) -> dict[str, Any]:
    """PVcalc's JSON answer as yearly and monthly energy.

    Returns ``{"yearly_kwh", "monthly_kwh": [12 floats, January first],
    "source": "PVGIS"}`` plus what the card credits: ``irradiation_kwh_m2``
    (yearly sunlight on the tilted panels), ``losses_pct`` (all losses PVGIS
    counted, a negative percentage), ``radiation_db``, ``years`` and
    ``elevation_m``. Raises ValueError when the answer lacks the totals.
    """
    try:
        outputs = data["outputs"]
        totals = outputs["totals"]["fixed"]
        yearly = float(totals["E_y"])
        rows = outputs["monthly"]["fixed"]
    except (KeyError, TypeError, ValueError) as exc:
        raise ValueError("PVGIS answer has no yearly total") from exc
    by_month: dict[int, float] = {}
    for row in rows or []:
        try:
            by_month[int(row["month"])] = float(row["E_m"])
        except (KeyError, TypeError, ValueError):
            continue
    if sorted(by_month) != list(range(1, 13)) or not math.isfinite(yearly):
        raise ValueError("PVGIS answer has no twelve months")

    def sub(parent: Mapping[str, Any], key: str) -> Mapping[str, Any]:
        child = parent.get(key)
        return child if isinstance(child, Mapping) else {}

    inputs = sub(data, "inputs")
    meteo = sub(inputs, "meteo_data")
    location = sub(inputs, "location")

    def num(value: Any) -> float | None:
        try:
            out = float(value)
        except (TypeError, ValueError):
            return None
        return out if math.isfinite(out) else None

    y0, y1 = meteo.get("year_min"), meteo.get("year_max")
    return {
        "yearly_kwh": yearly,
        "monthly_kwh": [by_month[m] for m in range(1, 13)],
        "source": SOURCE,
        "irradiation_kwh_m2": num(totals.get("H(i)_y")),
        "losses_pct": num(totals.get("l_total")),
        "radiation_db": str(meteo.get("radiation_db") or "") or None,
        "years": f"{y0} to {y1}" if y0 and y1 else None,
        "elevation_m": num(location.get("elevation")),
    }


# ---------------------------------------------------------------- fetching


def pvcalc_params(
    lat: float,
    lon: float,
    tilt_deg: float,
    aspect_deg: float,
    loss_pct: float = DEFAULT_LOSS_PCT,
    horizon_deg: Sequence[float] | None = None,
) -> dict[str, str]:
    """Query parameters for one PVcalc request at 1 kWp."""
    params = {
        "lat": f"{lat:.4f}",
        "lon": f"{lon:.4f}",
        "peakpower": "1",
        "loss": f"{loss_pct:g}",
        "angle": f"{tilt_deg:g}",
        "aspect": f"{aspect_deg:g}",
        "outputformat": "json",
    }
    if horizon_deg:
        params["usehorizon"] = "1"
        params["userhorizon"] = ",".join(f"{max(0.0, min(90.0, h)):.1f}" for h in horizon_deg)
    return params


async def fetch_pvcalc(params: Mapping[str, str]) -> tuple[int, Any]:
    """PVGIS's status and parsed JSON body; status 0 when it could not be reached."""
    await hostthrottle.wait_turn(PVGIS_HOST)
    try:
        async with httpx.AsyncClient(timeout=30.0, headers={"User-Agent": USER_AGENT}) as client:
            resp = await client.get(PVGIS_URL, params=dict(params))
    except httpx.HTTPError:
        return 0, None
    try:
        body = resp.json()
    except ValueError:
        body = None
    return resp.status_code, body


def _no_data_reason(body: Any) -> str:
    if isinstance(body, Mapping):
        return str(body.get("message") or "").strip()[:200]
    return ""


async def specific_yield(
    lat: float,
    lon: float,
    tilt_deg: float,
    aspect_deg: float,
    loss_pct: float = DEFAULT_LOSS_PCT,
    horizon_deg: Sequence[float] | None = None,
) -> dict[str, Any]:
    """PVGIS's answer for 1 kWp at a spot, from the 30-day cache when it can.

    Raises SolarNoData where PVGIS has no data (it answers 400 with a reason:
    over the sea, outside its radiation maps) and SolarUnavailable when it is
    busy (429), down, or answers something that does not parse. Failures are
    never cached.
    """
    lat_c = round(round(lat / CELL_DEG) * CELL_DEG, 3)
    lon_c = round(round(lon / CELL_DEG) * CELL_DEG, 3)
    horizon = tuple(round(h, 1) for h in horizon_deg) if horizon_deg else ()
    key = (lat_c, lon_c, round(tilt_deg), round(aspect_deg), round(loss_pct, 1), horizon)
    now = time.monotonic()
    hit = _cache.get(key)
    if hit and now - hit[0] < CACHE_TTL_S:
        return hit[1]

    params = pvcalc_params(lat_c, lon_c, round(tilt_deg), round(aspect_deg), loss_pct, horizon)
    status, body = await fetch_pvcalc(params)
    if status == 400:
        raise SolarNoData(_no_data_reason(body))
    if status == 429:
        raise SolarUnavailable(BUSY)
    if status != 200 or not isinstance(body, Mapping):
        raise SolarUnavailable(UNAVAILABLE)
    try:
        result = parse_pvcalc(body)
    except ValueError as exc:
        raise SolarUnavailable(UNAVAILABLE) from exc

    if len(_cache) >= CACHE_MAX:
        oldest = min(_cache, key=lambda k: _cache[k][0])
        _cache.pop(oldest, None)
    _cache[key] = (now, result)
    return result


async def estimate(
    lat: float,
    lon: float,
    area_m2: float,
    tilt_deg: float = DEFAULT_TILT_DEG,
    azimuth_deg: float | None = None,
    shading_loss_pct: float = 0.0,
    efficiency: float = DEFAULT_EFFICIENCY,
    loss_pct: float = DEFAULT_LOSS_PCT,
    horizon_deg: Sequence[float] | None = None,
) -> dict[str, Any]:
    """Yearly and monthly energy for panels on a roof of ``area_m2`` square metres.

    ``azimuth_deg`` is the compass bearing the panels face; None faces the
    equator. ``shading_loss_pct`` (0 to 100) scales the output down after PVGIS.
    """
    azimuth = equator_facing_azimuth(lat) if azimuth_deg is None else float(azimuth_deg) % 360.0
    aspect = azimuth_to_aspect(azimuth)
    per_kwp = await specific_yield(lat, lon, tilt_deg, aspect, loss_pct, horizon_deg)
    kw = peak_power_kw(area_m2, efficiency)
    keep = 1.0 - max(0.0, min(100.0, shading_loss_pct)) / 100.0
    scale = kw * keep
    return {
        "lat": round(lat, 5),
        "lon": round(lon, 5),
        "area_m2": round(area_m2, 1),
        "panel_area_m2": panel_area_m2(area_m2),
        "peak_power_kw": kw,
        "efficiency": efficiency,
        "tilt_deg": round(tilt_deg, 1),
        "azimuth_deg": round(azimuth, 1),
        "aspect_deg": aspect,
        "system_loss_pct": loss_pct,
        "shading_loss_pct": round(max(0.0, min(100.0, shading_loss_pct)), 1),
        "horizon": "user" if horizon_deg else "PVGIS terrain",
        "yearly_kwh": round(per_kwp["yearly_kwh"] * scale, 1),
        "monthly_kwh": [round(v * scale, 1) for v in per_kwp["monthly_kwh"]],
        "specific_yield_kwh_per_kwp": round(per_kwp["yearly_kwh"] * keep, 1),
        "irradiation_kwh_m2": per_kwp.get("irradiation_kwh_m2"),
        "losses_pct": per_kwp.get("losses_pct"),
        "radiation_db": per_kwp.get("radiation_db"),
        "years": per_kwp.get("years"),
        "source": SOURCE,
        "attribution": ATTRIBUTION,
        "assumptions": (
            f"Panels cover {int(PACKING_FACTOR * 100)}% of the roof at "
            f"{int(efficiency * 100)}% efficiency, {loss_pct:g}% system loss, "
            "crystalline silicon, fixed mount."
        ),
    }
