"""Roof pitch, facing and shading from USGS 3DEP lidar, for the solar site check.

* GET /api/lidar/roof?ring=lon,lat;lon,lat;...

Always 200 for a well-formed ring: ``available`` true with the tilt, the
compass azimuth, the roof faces, an hour-by-hour shade table for one day per
month and the yearly ``shading_loss_pct`` the globe then hands to
``GET /api/solar``; or ``available`` false with a ``reason`` sentence (outside
the US, no survey here, the survey predates the building, servers down), in
which case the manual tilt and facing stay. A malformed ring is 400.
"""

from __future__ import annotations

import math
from typing import Any

from fastapi import APIRouter, HTTPException, Query

from sda import lidar_roof

router = APIRouter(tags=["Solar"])

MAX_CORNERS = 200


def parse_ring(text: str) -> list[list[float]]:
    """``lon,lat;lon,lat;...`` to [[lon, lat], ...]; ValueError with a sentence when bad."""
    ring = []
    for part in text.strip().strip(";").split(";"):
        bits = part.split(",")
        if len(bits) != 2:
            raise ValueError("Each corner is lon,lat; corners are separated by ';'.")
        try:
            lon, lat = float(bits[0]), float(bits[1])
        except ValueError as exc:
            raise ValueError("Corners must be numbers: lon,lat;lon,lat;...") from exc
        if not (math.isfinite(lon) and math.isfinite(lat)
                and -180.0 <= lon <= 180.0 and -90.0 <= lat <= 90.0):
            raise ValueError("A corner is off the globe.")
        ring.append([lon, lat])
    if len(ring) < 3:
        raise ValueError("A roof needs at least 3 corners.")
    if len(ring) > MAX_CORNERS:
        raise ValueError(f"A roof has at most {MAX_CORNERS} corners.")
    return ring


@router.get(
    "/api/lidar/roof",
    summary="Roof pitch, facing and shading from USGS 3DEP lidar (US, keyless)",
)
async def get_lidar_roof(
    ring: str = Query(..., max_length=6000, description="Roof corners: lon,lat;lon,lat;..."),
) -> dict[str, Any]:
    """Pitch and facing of the roof's sunniest face and the shade on it.

    The surface is the 3DEP lidar surface model (trees and buildings kept) from
    Microsoft Planetary Computer, the ground the USGS 3DEP bare-earth DEM. Shade
    is traced over 50 m around the roof for one day a month, hour by hour.
    Cached for 30 days per outline.
    """
    try:
        corners = parse_ring(ring)
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc) or "Bad ring.") from exc
    try:
        return await lidar_roof.analyse(corners)
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
