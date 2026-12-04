"""Explore nearby: places of one category in a small box, from OpenStreetMap.

* GET /api/places?category=&south=&west=&north=&east=[&utc_offset_min=]

Each side of the box may span at most 0.1 degrees (about 11 km); a larger box
answers 400 "Zoom in to explore"; street infrastructure categories (hydrants,
lamps, signals, signs, drains, covers, chargers, toilets, defibrillators) take
at most 0.04 degrees and answer "Zoom in to see street infrastructure". A
box whose east edge is west of its west edge crosses the antimeridian and is
asked for in two halves. When Overpass
fails the answer is still 200, with no places and ``error`` set to a sentence
for the user, as the other globe proxies do.

Street categories Mapillary detects (hydrants, lamps, signals, signs, drains,
covers) also merge Mapillary's computer-vision map features when the free
``MAPILLARY_TOKEN`` is set (``sda.mapillary_features``): a detection within
10 m of an OSM point of the same kind folds into it as ``also_seen``, others
come back with ``source`` "mapillary" and first and last seen times. Without
the token, or when Mapillary fails, ``mapillary_note`` is a sentence and the
OSM points stand alone.
"""

from __future__ import annotations

from typing import Any

from fastapi import APIRouter, HTTPException, Query

from sda import mapillary_features, places

router = APIRouter(tags=["Places"])

_SLACK = 1e-9


@router.get(
    "/api/places",
    summary="Places of one category near the view (OpenStreetMap), with hours and contacts",
)
async def get_places(
    category: str = Query(..., max_length=40),
    south: float = Query(..., ge=-90.0, le=90.0),
    west: float = Query(..., ge=-180.0, le=180.0),
    north: float = Query(..., ge=-90.0, le=90.0),
    east: float = Query(..., ge=-180.0, le=180.0),
    utc_offset_min: int | None = Query(None, ge=-720, le=840),
) -> dict[str, Any]:
    """Restaurants, fuel, health, hotels and more around the view, and street
    infrastructure (hydrants, street lights, traffic lights, signs, drains,
    covers, EV chargers, toilets, defibrillators) with every OSM tag.
    With ``MAPILLARY_TOKEN`` set, street layers add Mapillary detections.

    Each place carries its OSM id, name, kind, position, opening hours,
    phone, website, cuisine, wheelchair access, address and Wikidata id.
    ``utc_offset_min`` is the view's local offset from UTC in minutes; with it
    each place says ``open_now`` (true, false, or null for hours the parser
    does not read). Answers are cached for an hour per category and box
    rounded outward to 0.01 degrees.
    """
    if category not in places.CATEGORIES:
        names = ", ".join(places.CATEGORIES)
        raise HTTPException(status_code=400, detail=f"Unknown category; choose one of {names}")
    span_lon = places.lon_span(west, east)
    if north <= south or span_lon <= 0:
        raise HTTPException(status_code=400, detail="Empty bounding box")
    limit = places.max_span_deg(category) + _SLACK
    if north - south > limit or span_lon > limit:
        raise HTTPException(status_code=400, detail=places.zoom_message(category))
    answer = await places.lookup(category, south, west, north, east, utc_offset_min)
    return await mapillary_features.add_detections(answer, category, south, west, north, east)
