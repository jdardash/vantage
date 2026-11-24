"""Observing conditions and light pollution for the globe (static/js/observing.js).

* GET /api/observing?lat=&lon=            72 h of cloud layers, seeing, transparency,
  Moon altitude and illumination, astronomical darkness windows and a 0 to 100
  score with its formula
* GET /api/observing/sky?lat=&lon=        night sky brightness at a place: artificial
  brightness, SQM, Bortle class and Falchi et al.'s level
* GET /api/observing/darksky?lat=&lon=&max_km=   the darkest place within reach by road
* GET /api/observing/light/status         whether the atlas is built, and the legend
* GET /api/observing/light/{z}/{x}/{y}.png  Bortle tiles (geographic tiling)

Upstream failures answer 200 with a sentence in ``errors`` or ``error``, as the
other globe proxies do. The logic, caches and fair-use caps live in sda/observing.py.
"""

from __future__ import annotations

from typing import Any

from fastapi import APIRouter, HTTPException, Query
from fastapi.responses import Response

from sda import observing

router = APIRouter(tags=["Observing"])


@router.get("/api/observing", summary="72-hour observing conditions at a place")
async def get_observing(
    lat: float = Query(..., ge=-90.0, le=90.0),
    lon: float = Query(..., ge=-180.0, le=180.0),
) -> dict[str, Any]:
    """Cloud layers (Open-Meteo), seeing and transparency estimates (7Timer!), the Moon,
    darkness windows and a score per 3-hour step. Forecasts are cached per 0.1 degree."""
    return await observing.observing(lat, lon)


@router.get("/api/observing/sky", summary="Night sky brightness, SQM and Bortle class at a place")
def get_sky(
    lat: float = Query(..., ge=-90.0, le=90.0),
    lon: float = Query(..., ge=-180.0, le=180.0),
) -> dict[str, Any]:
    """From the World Atlas of Artificial Night Sky Brightness (Falchi et al. 2016)."""
    return observing.sky_at(lat, lon)


@router.get("/api/observing/darksky", summary="Darkest sky reachable by road nearby")
async def get_darksky(
    lat: float = Query(..., ge=-90.0, le=90.0),
    lon: float = Query(..., ge=-180.0, le=180.0),
    max_km: float = Query(observing.FINDER_KM, ge=10.0, le=200.0),
) -> dict[str, Any]:
    """The darkest atlas place within ``max_km`` of road, with drive time and route line."""
    return await observing.dark_sky_finder(lat, lon, max_km)


@router.get("/api/observing/light/status", summary="Light pollution layer status and legend")
def get_light_status() -> dict[str, Any]:
    return observing.light_status()


@router.get(
    "/api/observing/light/{z}/{x}/{y}.png",
    summary="Light pollution tile (Bortle class, geographic tiling)",
    response_class=Response,
)
def get_light_tile(z: int, x: int, y: int) -> Response:
    atlas = observing.load_atlas()
    if atlas is None:
        raise HTTPException(status_code=404, detail=observing.ATLAS_MISSING)
    if z < 0 or z > 12 or not (0 <= x < 2 ** (z + 1)) or not (0 <= y < 2 ** z):
        raise HTTPException(status_code=404, detail="No such tile")
    return Response(content=observing.tile_png(atlas, z, x, y), media_type="image/png",
                    headers={"Cache-Control": "public, max-age=86400"})
