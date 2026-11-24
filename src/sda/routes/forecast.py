"""The globe's 16-day forecast overlay (static/js/forecast.js).

* GET /api/weather/forecast?south=&west=&north=&east=   temperature and rain at
  6-hour steps for 16 days on a grid of at most 12 by 8 cells over the view

A west edge east of the east edge is a view across the antimeridian. Any view,
however large, gets at most 96 points: the cells grow instead. When Open-Meteo
fails or refuses (429) the answer is still 200, with no points and ``error``
set to a sentence for the user, as the other globe proxies do. The grid logic,
cache and fair-use budget live in sda/forecastgrid.py.
"""

from __future__ import annotations

from typing import Any

from fastapi import APIRouter, HTTPException, Query

from sda import forecastgrid

router = APIRouter(tags=["Weather"])


@router.get(
    "/api/weather/forecast",
    summary="16-day temperature and rain forecast on a coarse grid over a view",
)
async def get_forecast(
    south: float = Query(..., ge=-90.0, le=90.0),
    west: float = Query(..., ge=-180.0, le=180.0),
    north: float = Query(..., ge=-90.0, le=90.0),
    east: float = Query(..., ge=-180.0, le=180.0),
) -> dict[str, Any]:
    """Open-Meteo 2 m temperature (C) and precipitation (mm per 6 h), 64 steps.

    ``times`` are the steps (00, 06, 12, 18 UTC); each point's ``t`` is the
    temperature at a step and ``p`` the rain in the six hours after it, ``null``
    where the model gave no value. Grids are cached for an hour.
    """
    if north <= south:
        raise HTTPException(status_code=400, detail="Empty bounding box")
    return await forecastgrid.forecast_for_view(south, west, north, east)
