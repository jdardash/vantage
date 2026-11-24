"""Classify land from the user's own examples (static/js/landclassify.js).

* GET  /api/classify/options                      years, limits, the rule, sources
* GET  /api/classify/scene?south=&west=&north=&east=&year=
                                                   the Sentinel-2 scene a classify would use
* POST /api/classify                               the 10 m class map for a view

The view is at most 0.1 by 0.1 degrees and never crosses the antimeridian; a
bad box, a year out of range, or fewer than 2 classes with 3 points each is a
400 whose ``detail`` is the sentence to show. When Earth Search or the band
files on AWS fail, the answer is still 200 with ``error`` set to a sentence, as
the other globe proxies do. The work lives in sda/landclassify.py.
"""

from __future__ import annotations

from typing import Any

from fastapi import APIRouter, HTTPException, Query
from pydantic import BaseModel, Field

from sda import landclassify

router = APIRouter(tags=["Classify"])


class ClassSpec(BaseModel):
    name: str = Field("", max_length=60)
    color: str = Field("", max_length=32)
    points: list[list[float]] = Field(default_factory=list, max_length=500)


class ClassifyRequest(BaseModel):
    south: float = Field(..., ge=-90.0, le=90.0)
    west: float = Field(..., ge=-180.0, le=180.0)
    north: float = Field(..., ge=-90.0, le=90.0)
    east: float = Field(..., ge=-180.0, le=180.0)
    year: int
    classes: list[ClassSpec] = Field(default_factory=list, max_length=landclassify.MAX_CLASSES)
    source: str = "sentinel-2"


@router.get("/api/classify/options", summary="Land classifier years, limits, rule and sources")
async def classify_options() -> dict[str, Any]:
    """What the panel needs before the first classify: years with Sentinel-2 L2A,
    the largest view, the at-least-2-classes-with-3-points rule, and which
    feature sources exist (AlphaEarth is listed as off)."""
    return landclassify.options()


@router.get(
    "/api/classify/scene",
    summary="The least cloudy Sentinel-2 scene covering a view in a year",
)
async def classify_scene(
    south: float = Query(..., ge=-90.0, le=90.0),
    west: float = Query(..., ge=-180.0, le=180.0),
    north: float = Query(..., ge=-90.0, le=90.0),
    east: float = Query(..., ge=-180.0, le=180.0),
    year: int = Query(...),
) -> dict[str, Any]:
    """Scene id, date, cloud cover and how much of the view it covers, or
    ``error`` with a sentence. Searches are cached for a day."""
    try:
        return await landclassify.scene_for_view(south, west, north, east, year)
    except landclassify.ClassifyError as exc:
        raise HTTPException(status_code=exc.status, detail=exc.sentence) from None


@router.post(
    "/api/classify", summary="Random-forest land classes for a view from the user's points"
)
async def classify(req: ClassifyRequest) -> dict[str, Any]:
    """Each class's points (``[lat, lon]``) train a random forest on six
    Sentinel-2 bands and three indices; every 10 m cell of the view gets a
    class. ``labels_b64`` is ``rows`` by ``cols`` bytes, row 0 at the north
    edge, each the class index or ``nodata_label``."""
    try:
        return await landclassify.classify_view(
            req.south,
            req.west,
            req.north,
            req.east,
            req.year,
            [c.model_dump() for c in req.classes],
            req.source,
        )
    except landclassify.ClassifyError as exc:
        raise HTTPException(status_code=exc.status, detail=exc.sentence) from None
