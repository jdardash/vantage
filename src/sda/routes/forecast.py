"""The globe's forecast overlay (static/js/forecast.js).

* GET /api/weather/forecast?south=&west=&north=&east=[&variable=&step_hours=&model=]

With no ``variable``: temperature and rain (``t``, ``p``) for 16 days on a grid
of at most 24 by 16 cells over the view. With a ``variable`` from the
whitelist (``forecastgrid.VARIABLES``): that variable as ``v`` per point, plus
``d`` (direction) for wind aloft and ``isobar_levels`` for sea-level pressure.
``step_hours`` is 1, 3 or 6 and ``model`` is ``best`` or a name in
``forecastgrid.MODELS``; anything else is refused with 400 before Open-Meteo is
asked.

A west edge east of the east edge is a view across the antimeridian. Any view,
however large, gets at most 384 points: the cells grow instead. When Open-Meteo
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
    summary="16-day forecast of any common variable on a grid over a view, hourly steps",
)
async def get_forecast(
    south: float = Query(..., ge=-90.0, le=90.0),
    west: float = Query(..., ge=-180.0, le=180.0),
    north: float = Query(..., ge=-90.0, le=90.0),
    east: float = Query(..., ge=-180.0, le=180.0),
    variable: str | None = Query(None, max_length=40),
    step_hours: int = Query(forecastgrid.STEP_HOURS),
    model: str = Query("best", max_length=40),
) -> dict[str, Any]:
    """Open-Meteo forecast on the view's grid.

    ``times`` are the steps (from 00 UTC, every ``step_hours``); each point's
    values are ``null`` where the model gave none. Precipitation is the sum
    over the step. Named models carry ``model_run`` (UTC). Grids are cached
    for an hour.
    """
    if north <= south:
        raise HTTPException(status_code=400, detail="Empty bounding box")
    if variable is not None and variable not in forecastgrid.VARIABLES:
        raise HTTPException(
            status_code=400,
            detail="Unknown variable; one of " + ", ".join(forecastgrid.VARIABLES),
        )
    if step_hours not in forecastgrid.STEP_CHOICES:
        raise HTTPException(status_code=400, detail="step_hours must be 1, 3 or 6")
    if model not in forecastgrid.MODELS:
        raise HTTPException(
            status_code=400, detail="Unknown model; one of " + ", ".join(forecastgrid.MODELS)
        )
    return await forecastgrid.forecast_for_view(
        south, west, north, east, variable=variable, step_hours=step_hours, model=model
    )
