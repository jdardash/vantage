"""Backcountry vector layers behind the globe's Data Layers panel (sda/backcountry.py).

* GET /api/backcountry/land?south=&west=&north=&east=         PAD-US public land in a view box
* GET /api/backcountry/fires/history?south=..&year_from=&year_to=   fire perimeters by year
* GET /api/backcountry/fires/current                          this season's fire perimeters
* GET /api/backcountry/avalanche                              avalanche.org zones by danger
* GET /api/backcountry/trails?kind=&lat=&lon=                 Waymarked Trails routes at a point

Boxes may span at most 2 by 2 degrees; a larger one answers 400 with a "Zoom in"
sentence. When a source fails the answer is still 200: the last good answer with
``stale`` and ``error`` set, or no features and ``error`` set to a sentence.
"""

from __future__ import annotations

from typing import Any

from fastapi import APIRouter, HTTPException, Query

from sda import backcountry

router = APIRouter(tags=["Backcountry"])


def _box_error(exc: ValueError) -> HTTPException:
    return HTTPException(status_code=400, detail=str(exc))


@router.get("/api/backcountry/land", summary="US public land (PAD-US) in a view box")
async def get_land(
    south: float = Query(..., ge=-90.0, le=90.0),
    west: float = Query(..., ge=-180.0, le=180.0),
    north: float = Query(..., ge=-90.0, le=90.0),
    east: float = Query(..., ge=-180.0, le=180.0),
) -> dict[str, Any]:
    """Fee lands and easements with manager, designation, access and colour. Cached 24 h."""
    try:
        return await backcountry.land(south, west, north, east)
    except ValueError as exc:
        raise _box_error(exc) from exc


@router.get(
    "/api/backcountry/fires/history", summary="Historical US fire perimeters in a view box"
)
async def get_fire_history(
    south: float = Query(..., ge=-90.0, le=90.0),
    west: float = Query(..., ge=-180.0, le=180.0),
    north: float = Query(..., ge=-90.0, le=90.0),
    east: float = Query(..., ge=-180.0, le=180.0),
    year_from: int | None = Query(None, ge=1800, le=2200),
    year_to: int | None = Query(None, ge=1800, le=2200),
) -> dict[str, Any]:
    """NIFC interagency perimeters for the years asked (default every year). Cached 24 h."""
    try:
        return await backcountry.fire_history(south, west, north, east, year_from, year_to)
    except ValueError as exc:
        raise _box_error(exc) from exc


@router.get("/api/backcountry/fires/current", summary="This season's US fire perimeters")
async def get_fires_current() -> dict[str, Any]:
    """NIFC WFIGS current perimeters with containment and discovery date. Cached 15 min."""
    return await backcountry.fires_current()


@router.get("/api/backcountry/avalanche", summary="US avalanche forecast zones by danger level")
async def get_avalanche() -> dict[str, Any]:
    """avalanche.org zones coloured on the North American danger scale. Cached 30 min."""
    return await backcountry.avalanche()


@router.get("/api/backcountry/trails", summary="Waymarked trail names at a point")
async def get_trails(
    kind: str = Query("hiking", pattern="^(hiking|cycling|mtb|slopes)$"),
    lat: float = Query(..., ge=-85.0, le=85.0),
    lon: float = Query(..., ge=-180.0, le=180.0),
) -> dict[str, Any]:
    """Routes of one kind within about 300 m, as a sentence and a list. Cached 24 h."""
    return await backcountry.trails_at(kind, lat, lon)
