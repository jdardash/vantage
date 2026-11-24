"""Google Maps style overlays: live traffic and air quality.

* GET /api/tiles/traffic/{z}/{x}/{y}.png   TomTom flow tile (needs TOMTOM_API_KEY)
* GET /api/tiles/traffic/status            whether live traffic is available, and why not
* GET /api/airquality?south=&west=&north=&east=   US AQI, PM2.5, PM10, ozone on a 12 x 8 grid

Transit lines need no route: the globe loads OpenRailwayMap's keyless tiles
straight from its servers, which allow cross-origin use.

The traffic tile answers 404 "Set TOMTOM_API_KEY for live traffic" without the
key, 502 or 503 with a sentence when TomTom refuses, and is cached two minutes.
Air quality failures answer 200 with no points and ``error`` set to a sentence,
as the other globe proxies do.
"""

from __future__ import annotations

from typing import Any

from fastapi import APIRouter, HTTPException, Query
from fastapi.responses import Response

from sda import airquality, livetraffic

router = APIRouter(tags=["Maps overlays"])


@router.get(
    "/api/tiles/traffic/status",
    summary="Whether live TomTom traffic is available, and what the free key adds",
)
async def traffic_status() -> dict[str, Any]:
    """``live_traffic`` is true when ``TOMTOM_API_KEY`` is set; ``message`` says
    what the key adds when it is not, and ``error`` names a refusal from TomTom
    in the last ten minutes. The key itself is never returned."""
    return livetraffic.status()


@router.get(
    "/api/tiles/traffic/{z}/{x}/{y}.png",
    summary="Live traffic flow tile from TomTom (free key, cached two minutes)",
    responses={200: {"content": {"image/png": {}}}},
)
async def traffic_tile(z: int, x: int, y: int) -> Response:
    """A transparent PNG of road speeds relative to free flow (TomTom relative0)."""
    try:
        png = await livetraffic.tile(z, x, y)
    except livetraffic.TrafficError as exc:
        raise HTTPException(status_code=exc.status, detail=exc.text) from None
    return Response(
        content=png,
        media_type="image/png",
        headers={"Cache-Control": f"public, max-age={int(livetraffic.CACHE_TTL_S)}"},
    )


@router.get(
    "/api/airquality",
    summary="Current air quality on a 12 x 8 grid over a box (Open-Meteo, CAMS)",
)
async def get_air_quality(
    south: float = Query(..., ge=-90.0, le=90.0),
    west: float = Query(..., ge=-180.0, le=180.0),
    north: float = Query(..., ge=-90.0, le=90.0),
    east: float = Query(..., ge=-180.0, le=180.0),
) -> dict[str, Any]:
    """US AQI with its EPA band, PM2.5, PM10 and ozone (micrograms per cubic
    metre) for the current hour at each cell centre. A box whose east edge is
    west of its west edge crosses the antimeridian. Cached 30 minutes per box
    rounded outward to 0.05 degrees."""
    if north <= south or airquality.lon_span(west, east) <= 0:
        raise HTTPException(status_code=400, detail="Empty bounding box")
    return await airquality.lookup(south, west, north, east)
