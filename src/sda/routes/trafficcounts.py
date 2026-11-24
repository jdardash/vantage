"""Official traffic counts (AADT) where a state publishes them free.

* GET /api/traffic-counts?south=&west=&north=&east=   counts with their year in a box
* GET /api/traffic-counts/sources                     the registry: states, licences, credits

A box wider or taller than 1 degree answers 400 "Zoom in to see traffic counts".
Outside every published state the answer is 200 with no counts and ``error``
"No free official traffic counts here"; a state whose server fails adds a
sentence to ``notes`` and never hides the other states.
"""

from __future__ import annotations

from typing import Any

from fastapi import APIRouter, HTTPException, Query

from sda import trafficcounts

router = APIRouter(tags=["Maps overlays"])


@router.get(
    "/api/traffic-counts/sources",
    summary="Free official traffic count services: region, box, licence and credit",
)
async def traffic_count_sources() -> dict[str, Any]:
    """Every registry entry with the year basis (each count, or the published dataset)."""
    return {"sources": trafficcounts.registry(), "meaning": trafficcounts.MEANING}


@router.get(
    "/api/traffic-counts",
    summary="Annual average daily traffic counts with their year in a box (state DOTs)",
)
async def get_traffic_counts(
    south: float = Query(..., ge=-90.0, le=90.0),
    west: float = Query(..., ge=-180.0, le=180.0),
    north: float = Query(..., ge=-90.0, le=90.0),
    east: float = Query(..., ge=-180.0, le=180.0),
) -> dict[str, Any]:
    """Each count is ``{id, lat, lon, aadt, year, year_basis, road, place, agency,
    region, extra}``. Cached a day per state per box rounded outward to 0.01 degrees."""
    if north <= south or trafficcounts.lon_span(west, east) <= 0:
        raise HTTPException(status_code=400, detail="Empty bounding box")
    if (
        north - south > trafficcounts.MAX_SPAN_DEG
        or trafficcounts.lon_span(west, east) > trafficcounts.MAX_SPAN_DEG
    ):
        raise HTTPException(status_code=400, detail=trafficcounts.TOO_BIG)
    return await trafficcounts.lookup(south, west, north, east)
