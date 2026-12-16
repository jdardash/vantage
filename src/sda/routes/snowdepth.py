"""Snow depth on California peaks (static/js/casnow.js).

* GET /api/snow/california   every named California peak with its SNODAS snow
  depth, snow water equivalent, 7-day change and season maximum

Failures answer 200 with ``error`` set to a sentence and no rows, as the other
globe proxies do. The logic and the per-day cache live in sda/snowdepth.py.
"""

from __future__ import annotations

from typing import Any

from fastapi import APIRouter

from sda import snowdepth

router = APIRouter(tags=["Weather"])


@router.get(
    "/api/snow/california",
    summary="Snow depth on every named California peak from NOAA SNODAS (1 km, daily)",
)
async def get_california_snow() -> dict[str, Any]:
    """One row per peak in ``columns`` order: GeoNames id, name, lat, lon, elevation (m),
    snow depth (mm), snow water equivalent (mm), change over 7 days (mm), season
    maximum (mm) and its date. Any value is ``null`` when SNODAS has no data there.

    ``date`` is the SNODAS grid day, ``stale_days`` how old it is. The season maximum
    counts the ``season_days`` cached since 1 October (``python -m sda.snowdepth
    backfill`` fills the rest). Cached an hour.
    """
    return await snowdepth.california_snow()
