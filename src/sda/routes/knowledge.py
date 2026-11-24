"""Wikipedia, Wikimedia Commons photos and I'm Feeling Lucky behind the globe.

* GET /api/wiki/nearby?lat=&lon=&radius_m=    geotagged articles near a point
* GET /api/wiki/photos?lat=&lon=&radius_m=    Commons photos near a point
* GET /api/wiki/summary?title=                an article's extract, thumbnail and link
* GET /api/lucky                              a random geotagged article to fly to

The radius is at most 10,000 m (Wikipedia's own geosearch limit); more answers
422. An upstream failure is still a 200, with an empty list and ``error`` set
to a sentence for the user, as the other globe proxies do.
"""

from __future__ import annotations

from typing import Any

from fastapi import APIRouter, Query

from sda import knowledge

router = APIRouter(tags=["Knowledge"])


@router.get("/api/wiki/nearby", summary="Wikipedia articles geotagged near a point")
async def wiki_nearby(
    lat: float = Query(..., ge=-90.0, le=90.0),
    lon: float = Query(..., ge=-180.0, le=180.0),
    radius_m: int = Query(5000, ge=10, le=knowledge.MAX_RADIUS_M),
) -> dict[str, Any]:
    """Up to 100 English Wikipedia articles within ``radius_m``, nearest first."""
    return await knowledge.nearby(lat, lon, radius_m)


@router.get("/api/wiki/photos", summary="Wikimedia Commons photos taken near a point")
async def wiki_photos(
    lat: float = Query(..., ge=-90.0, le=90.0),
    lon: float = Query(..., ge=-180.0, le=180.0),
    radius_m: int = Query(5000, ge=10, le=knowledge.MAX_RADIUS_M),
) -> dict[str, Any]:
    """Up to 50 geotagged Commons files with a thumbnail, author and licence each."""
    return await knowledge.photos(lat, lon, radius_m)


@router.get("/api/wiki/summary", summary="A Wikipedia article's extract, thumbnail and link")
async def wiki_summary(title: str = Query(..., min_length=1, max_length=255)) -> dict[str, Any]:
    """The lead of the article as plain text, its thumbnail and its page URL."""
    return await knowledge.summary(title.strip())


@router.get("/api/lucky", summary="I'm Feeling Lucky: a random geotagged Wikipedia article")
async def lucky() -> dict[str, Any]:
    """A random article with coordinates and its summary; a preset place if Wikipedia fails."""
    return await knowledge.lucky()
