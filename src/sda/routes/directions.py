"""Directions on free routers for the globe.

* POST /api/directions   {mode, points: [[lon, lat], ...] (2 to 10), depart}

Drive, walk and cycle routes come from the FOSSGIS OSRM servers, transit plans
from Transitous; see sda.directions. A route that does not exist answers 404
"No route between these points by <mode>"; a busy router (429) answers 503
"The free routing server is busy; try again in a minute".
"""

from __future__ import annotations

from datetime import datetime
from typing import Annotated, Any, Literal

from fastapi import APIRouter, HTTPException
from pydantic import BaseModel, Field

from sda import directions

router = APIRouter(tags=["Directions"])

Lon = Annotated[float, Field(ge=-180.0, le=180.0)]
Lat = Annotated[float, Field(ge=-90.0, le=90.0)]


class DirectionsRequest(BaseModel):
    mode: Literal["drive", "walk", "cycle", "transit"] = "drive"
    points: list[tuple[Lon, Lat]] = Field(..., min_length=2, max_length=10,
                                          description="[lon, lat] pairs, start first")
    depart: datetime | None = Field(None, description="Transit departure time (default now)")


@router.post(
    "/api/directions",
    summary="Driving, walking, cycling and transit directions on free routers",
)
async def post_directions(req: DirectionsRequest) -> dict[str, Any]:
    """A route with its line, turn-by-turn steps, totals and, for transit, each leg.

    Road routes are cached for an hour, transit plans for five minutes.
    """
    try:
        found, cached = await directions.route(req.mode, req.points, req.depart)
    except directions.DirectionsError as err:
        raise HTTPException(status_code=err.status, detail=err.detail) from err
    out = found.to_dict()
    out["cached"] = cached
    return out
