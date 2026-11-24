"""Street-level imagery behind the globe's street view.

* GET /api/streetlevel?south=&west=&north=&east=   Panoramax and Mapillary pictures in a box

Each side of the box may span at most 0.02 degrees (about 2 km); a larger box
answers 400 "Zoom in to see street-level imagery". A box whose east edge is west
of its west edge crosses the antimeridian and is asked for in two halves. Mapillary
runs only with the free MAPILLARY_TOKEN; the answer's ``sources`` names the sources
that ran, and a source that failed leaves a sentence in ``error`` while the other
source's pictures are still returned.
"""

from __future__ import annotations

from typing import Any

from fastapi import APIRouter, HTTPException, Query

from sda import streetlevel
from sda.buildings import lon_span

router = APIRouter(tags=["Street level"])

_SLACK = 1e-9


@router.get(
    "/api/streetlevel",
    summary="Street-level pictures (Panoramax, Mapillary with a free token) in a small box",
)
async def get_streetlevel(
    south: float = Query(..., ge=-90.0, le=90.0),
    west: float = Query(..., ge=-180.0, le=180.0),
    north: float = Query(..., ge=-90.0, le=90.0),
    east: float = Query(..., ge=-180.0, le=180.0),
) -> dict[str, Any]:
    """At most 500 pictures, each with its capture time (UTC), heading, 360 flag,
    image and thumbnail URLs, the source page (where a picture can be reported),
    author and licence. Answers are cached for an hour per source and box.
    """
    span_lon = lon_span(west, east)
    if north <= south or span_lon <= 0:
        raise HTTPException(status_code=400, detail="Empty bounding box")
    limit = streetlevel.MAX_SPAN_DEG + _SLACK
    if north - south > limit or span_lon > limit:
        raise HTTPException(status_code=400, detail="Zoom in to see street-level imagery")
    return await streetlevel.lookup(south, west, north, east)
