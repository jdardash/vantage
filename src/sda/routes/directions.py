"""Directions on free routers for the globe.

* POST /api/directions   {mode, points: [[lon, lat], ...] (2 to 10), depart,
                          profile, fitness}

Drive, walk and cycle routes come from the FOSSGIS OSRM servers, hiking routes
from the public BRouter server (profile hiking-mountain or trekking, timed by
Naismith's rule with Tranter's correction for ``fitness``), transit plans from
Transitous; see sda.directions. A route that does not exist answers 404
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
    mode: Literal["drive", "walk", "cycle", "hike", "transit"] = "drive"
    points: list[tuple[Lon, Lat]] = Field(..., min_length=2, max_length=10,
                                          description="[lon, lat] pairs, start first")
    depart: datetime | None = Field(None, description="Transit departure time (default now)")
    profile: Literal["hiking-mountain", "trekking"] = Field(
        "hiking-mountain", description="BRouter profile for hike: mountain paths or trekking")
    fitness: Literal[15, 20, 25, 30, 40, 50] = Field(
        25, description="Hike: minutes to climb 300 m over 800 m (Tranter's fitness row)")


@router.post(
    "/api/directions",
    summary="Driving, walking, cycling, hiking and transit directions on free routers",
)
async def post_directions(req: DirectionsRequest) -> dict[str, Any]:
    """A route with its line, turn-by-turn steps, totals and, for transit, each leg.

    Hiking routes add ascent_m, descent_m and, in extra, the elevation profile,
    the hardest SAC grade and the walking-time rule. Road and hiking routes are
    cached for an hour, transit plans for five minutes.
    """
    try:
        found, cached = await directions.route(req.mode, req.points, req.depart,
                                               profile=req.profile, fitness=req.fitness)
    except directions.DirectionsError as err:
        raise HTTPException(status_code=err.status, detail=err.detail) from err
    out = found.to_dict()
    out["cached"] = cached
    return out
