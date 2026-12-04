"""Forecast for one place and along a route (static/js/pointforecast.js).

* GET  /api/forecast/point?lat=&lon=&models=   hourly series per model for 16
  days plus the ECMWF ensemble's 10th, 50th and 90th percentiles
* GET  /api/forecast/sounding?lat=&lon=&time=&model=   ten pressure levels for
  one hour, for the Skew-T
* POST /api/forecast/route   {geometry, distance_m, duration_s, depart, steps}
  weather every 25 km at the time of passage (the directions panel's answer
  goes straight in)

``models`` is a comma list of up to four names from ``forecastgrid.MODELS``
(``best`` is Open-Meteo's best match). Failures answer 200 with ``error`` set
to a sentence, as the other globe proxies do; a bad parameter is a 400. The
logic, caches and fair-use counting live in sda/pointforecast.py.
"""

from __future__ import annotations

from typing import Annotated, Any

from fastapi import APIRouter, HTTPException, Query
from pydantic import BaseModel, Field

from sda import forecastgrid, pointforecast

router = APIRouter(tags=["Weather"])

Lon = Annotated[float, Field(ge=-180.0, le=180.0)]
Lat = Annotated[float, Field(ge=-90.0, le=90.0)]


def _models(text: str) -> list[str]:
    names = [m.strip() for m in text.split(",") if m.strip()]
    if not names or len(names) > pointforecast.MAX_MODELS:
        raise HTTPException(status_code=400, detail="Give one to four models")
    for name in names:
        if name not in forecastgrid.MODELS:
            raise HTTPException(
                status_code=400,
                detail="Unknown model; one of " + ", ".join(forecastgrid.MODELS),
            )
    return list(dict.fromkeys(names))


@router.get(
    "/api/forecast/point",
    summary="16-day hourly forecast at a place from several models, with the ensemble spread",
)
async def get_point(
    lat: float = Query(..., ge=-90.0, le=90.0),
    lon: float = Query(..., ge=-180.0, le=180.0),
    models: str = Query(",".join(pointforecast.DEFAULT_MODELS), max_length=200),
) -> dict[str, Any]:
    """Temperature, precipitation, wind, gusts, cloud and pressure per model, hourly.

    ``ensemble`` holds the ECMWF IFS ensemble's 10th, 50th and 90th percentile
    of temperature and precipitation per hour (``null`` with
    ``ensemble_error`` when it did not load). Cached an hour.
    """
    return await pointforecast.point_forecast(lat, lon, _models(models))


@router.get(
    "/api/forecast/sounding",
    summary="Forecast sounding (pressure levels) at a place for one hour, for a Skew-T",
)
async def get_sounding(
    lat: float = Query(..., ge=-90.0, le=90.0),
    lon: float = Query(..., ge=-180.0, le=180.0),
    time: str | None = Query(None, max_length=40, description="ISO time, default now"),
    model: str = Query("best", max_length=40),
) -> dict[str, Any]:
    """Temperature, dew point, wind and height at 1000 to 200 hPa for the hour nearest ``time``."""
    try:
        when = pointforecast.parse_when(time)
    except ValueError as err:
        raise HTTPException(status_code=400, detail="time must be an ISO date and time") from err
    if not pointforecast.within_forecast(when):
        raise HTTPException(status_code=400, detail="time must be within the 16-day forecast")
    (name,) = _models(model)
    return await pointforecast.sounding(lat, lon, when, name)


class RouteStep(BaseModel):
    distance_m: float = Field(0.0, ge=0.0)
    duration_s: float = Field(0.0, ge=0.0)


class RouteRequest(BaseModel):
    geometry: list[tuple[Lon, Lat]] = Field(..., min_length=2, max_length=50_000,
                                            description="The route line, [lon, lat] pairs")
    distance_m: float = Field(0.0, ge=0.0)
    duration_s: float = Field(..., ge=0.0, le=40 * 86400.0)
    depart: str | None = Field(None, max_length=40, description="ISO time, default now")
    steps: list[RouteStep] = Field(default_factory=list, max_length=5_000)


@router.post(
    "/api/forecast/route",
    summary="Weather along a route every 25 km at the time each place is passed",
)
async def post_route(req: RouteRequest) -> dict[str, Any]:
    """Temperature, rain, wind, gusts, visibility, cloud and the weather in words per sample.

    Each sample has ``level``: ``warn`` (thunder, freezing rain, heavy snow,
    gusts of 70 km/h or more, visibility under 1 km), ``watch`` or ``ok``.
    """
    try:
        depart = pointforecast.parse_when(req.depart) if req.depart else None
    except ValueError as err:
        raise HTTPException(status_code=400, detail="depart must be an ISO date and time") from err
    return await pointforecast.route_weather(
        [list(p) for p in req.geometry], req.distance_m, req.duration_s, depart,
        [(s.distance_m, s.duration_s) for s in req.steps],
    )
