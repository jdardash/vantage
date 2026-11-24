"""Historical imagery for the globe's date slider (Esri World Imagery Wayback).

* GET /api/wayback/releases            every Wayback release, newest first
* GET /api/wayback/changes?lat=&lon=   the releases in which the imagery at a point changed
* GET /api/imagery/date?lat=&lon=      when the imagery at a point was captured (P7)

The browser loads the tiles itself (Esri's tile CDN is keyless and CORS open);
these routes only hold the release list and walk the tilemap pointers, which
would otherwise cost the browser up to 40 requests per point. When Esri does
not answer, the reply is still 200 with ``error`` set to a sentence.
"""

from __future__ import annotations

from typing import Any

from fastapi import APIRouter, Query

from sda import wayback

router = APIRouter(tags=["Imagery history"])


@router.get(
    "/api/wayback/releases",
    summary="Esri World Imagery Wayback releases since 2014, newest first",
)
async def get_wayback_releases() -> dict[str, Any]:
    """Each release's number, date, title and XYZ tile template; cached for a day."""
    return await wayback.releases_payload()


@router.get(
    "/api/wayback/changes",
    summary="Wayback releases in which the imagery at a point changed",
)
async def get_wayback_changes(
    lat: float = Query(..., ge=-90.0, le=90.0),
    lon: float = Query(..., ge=-180.0, le=180.0),
    zoom: int = Query(wayback.DEFAULT_ZOOM, ge=wayback.MIN_ZOOM, le=wayback.MAX_ZOOM),
) -> dict[str, Any]:
    """Releases where the tile at (lat, lon) changed, newest first; cached a week per tile.

    Found by walking Wayback's tilemap ``select`` pointers from the newest
    release back, at most 40 requests; equal-size repeats count once.
    """
    return await wayback.changes_payload(lat, lon, zoom)


@router.get(
    "/api/imagery/date",
    summary="Capture date, resolution and provider of the satellite imagery at a point",
)
async def get_imagery_date(
    lat: float = Query(..., ge=-90.0, le=90.0),
    lon: float = Query(..., ge=-180.0, le=180.0),
    zoom: int | None = Query(None, ge=0, le=wayback.META_MAX_ZOOM),
    release: int | None = Query(None, ge=1),
) -> dict[str, Any]:
    """``{"date", "resolution_m", "source", "name", ...}`` from Esri's keyless metadata.

    Today's World Imagery by default (the polygon drawn at ``zoom``, else the
    sharpest); with ``release`` the metadata of that Wayback release. Cached for
    7 days per 0.01 degree cell. When Esri does not answer the reply is 200 with
    ``error`` set to a sentence.
    """
    return await wayback.imagery_date_payload(lat, lon, zoom, release)
