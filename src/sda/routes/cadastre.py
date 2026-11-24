"""Open land parcels and zoning on the globe (sda.cadastre).

* GET /api/cadastre/sources                       the registry: coverage, licence, credit
* GET /api/cadastre/at?lat=&lon=                  the parcel and zoning under a point
* GET /api/cadastre/view?south=&west=&north=&east=&kind=parcel|zoning
                                                  shapes in a small box, to draw lines

Outside every service's coverage the answer says "No open parcel data here".
A view box wider than 0.012 degrees answers 400 "Zoom in to see parcel lines";
one across the antimeridian is asked for in two halves. An upstream failure or
429 is still a 200, with a sentence in ``notes``, as the other globe proxies do.
"""

from __future__ import annotations

from typing import Any, Literal

from fastapi import APIRouter, HTTPException, Query

from sda import cadastre

router = APIRouter(tags=["Parcels and zoning"])


@router.get("/api/cadastre/sources", summary="Free parcel and zoning services and their terms")
async def cadastre_sources() -> dict[str, Any]:
    """Every registry entry with its bounding boxes, licence, credit and terms page.

    ``available`` is false for a keyed service whose free key is not set; the key
    itself is never sent. ``dropped`` names services tried and left out, and why.
    """
    return {
        "sources": [cadastre.source_row(s) for s in cadastre.REGISTRY],
        "dropped": [{"name": n, "reason": r} for n, r in cadastre.DROPPED],
        "no_data": cadastre.NO_DATA,
    }


@router.get("/api/cadastre/at", summary="The land parcel and zoning under a point")
async def cadastre_at(
    lat: float = Query(..., ge=-90.0, le=90.0),
    lon: float = Query(..., ge=-180.0, le=180.0),
) -> dict[str, Any]:
    """Attributes as published (owner names and mailing addresses left out)."""
    return await cadastre.parcel_at(lat, lon)


@router.get("/api/cadastre/view", summary="Parcel or zoning shapes in a small box")
async def cadastre_view(
    south: float = Query(..., ge=-90.0, le=90.0),
    west: float = Query(..., ge=-180.0, le=180.0),
    north: float = Query(..., ge=-90.0, le=90.0),
    east: float = Query(..., ge=-180.0, le=180.0),
    kind: Literal["parcel", "zoning"] = Query("parcel"),
) -> dict[str, Any]:
    """Outlines with their attributes, at most 300 per service, cached for a day."""
    try:
        return await cadastre.features_in(south, west, north, east, kind=kind)
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
