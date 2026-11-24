"""Solar site check: yearly and monthly yield for a roof, from PVGIS.

* GET /api/solar?lat=&lon=&area_m2=&tilt_deg=&azimuth_deg=&shading_loss_pct=

The azimuth is a compass bearing (0 north, 90 east, 180 south, 270 west) and
defaults to facing the equator; the tilt defaults to 30 degrees. Where PVGIS
has no data (over the sea, outside its radiation maps) the answer is 404 with
a sentence starting "PVGIS has no data here"; when PVGIS is busy or offline it
is 503 with a sentence, never an empty card.
"""

from __future__ import annotations

from typing import Any

from fastapi import APIRouter, HTTPException, Query

from sda import solar

router = APIRouter(tags=["Solar"])

MAX_AREA_M2 = 100_000.0


@router.get(
    "/api/solar",
    summary="Yearly and monthly solar yield for a roof (PVGIS, keyless)",
)
async def get_solar(
    lat: float = Query(..., ge=-90.0, le=90.0),
    lon: float = Query(..., ge=-180.0, le=180.0),
    area_m2: float = Query(..., gt=0.0, le=MAX_AREA_M2, description="Roof area in m2"),
    tilt_deg: float = Query(solar.DEFAULT_TILT_DEG, ge=0.0, le=90.0),
    azimuth_deg: float | None = Query(
        None, ge=0.0, le=360.0, description="Compass bearing the panels face; default equator"
    ),
    shading_loss_pct: float = Query(0.0, ge=0.0, le=100.0),
) -> dict[str, Any]:
    """Energy a roof of ``area_m2`` would make in a year, month by month.

    Panels cover 70% of the roof at 20% efficiency (peak power = area x 0.2 x
    0.7 kW), with PVGIS's 14% system loss and its terrain horizon. Cached for
    30 days per 0.001 degree cell, tilt and azimuth.
    """
    try:
        return await solar.estimate(
            lat, lon, area_m2, tilt_deg=tilt_deg, azimuth_deg=azimuth_deg,
            shading_loss_pct=shading_loss_pct,
        )
    except solar.SolarNoData as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc
    except solar.SolarUnavailable as exc:
        raise HTTPException(status_code=503, detail=str(exc)) from exc
