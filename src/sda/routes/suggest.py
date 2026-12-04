"""Place suggestions under the globe's search box while typing.

* GET /api/suggest?q=&limit=

Rows have the shape of /api/search's, so the search box lists both together.
Everything about the upstream (Photon, cache, spacing) is in :mod:`sda.photon`.
A misspelled big city gets the same "did you mean" row here as in the full search
(:func:`sda.routes.search.lead_with_guess`), on top of what Photon answered. When
Photon did not answer there is none: without its rows nothing says whether the text
is an airport or a district spelled right. Enter then runs the full search, which
asks Nominatim and adds the guess by its rows.
"""

from __future__ import annotations

from typing import Any

from fastapi import APIRouter, Query

from sda import photon
from sda.routes.search import (
    PLACE_OVER_HILL_TYPES,
    airport_code,
    fold,
    lead_with_guess,
    place_tier,
)

router = APIRouter(tags=["Search"])


@router.get("/api/suggest", summary="Place suggestions while typing, from Photon (OpenStreetMap)")
async def suggest(
    q: str = Query(..., min_length=2, max_length=120, description="What has been typed so far"),
    limit: int = Query(6, ge=1, le=photon.MAX_RESULTS),
) -> dict[str, Any]:
    """Places whose names match, each with its bounding box when OpenStreetMap has one.

    ``status`` is "ok", "busy" (newer requests are already waiting) or "error".
    """
    rows, status = await photon.suggest(q, limit)
    results = []
    for i, row in enumerate(rows):
        kind = row["type"]
        tier = place_tier(row["name"], q, osm_key=row.get("key") or "", osm_type=kind, rank=i)
        code = airport_code(row["name"], q, kind)
        extra = {"type": kind, "rank": i}
        # Photon's first answer is a city, district, station or airport called exactly what
        # was typed. The page ranks a hill of the same name from its own catalog under it
        # (Photon rates nothing, so its order and the kind of place are the only signs of
        # which Changi people mean).
        if i == 0 and kind in PLACE_OVER_HILL_TYPES and fold(row["name"]) == fold(q):
            extra["named"] = True
        if row["bbox"]:
            extra["bbox"] = row["bbox"]
        results.append({
            "kind": "place", "id": f"photon-{row['lat']:.5f},{row['lon']:.5f}",
            "name": f"{row['name']} ({code})" if code else row["name"], "detail": row["detail"],
            "tier": tier,
            "lat": row["lat"], "lon": row["lon"], "alt_m": None, "extra": extra,
        })
    # Three or four letters that are an airport's code mean the airport, ahead of a
    # village that happens to be spelled the same way.
    results.sort(key=lambda r: 0 if r["name"].endswith(f"({q.strip().upper()})") else 1)
    groups = {"place": results}
    if status == "ok" and lead_with_guess(q, groups):
        results = groups["place"][:limit]
    return {"query": q, "results": results, "count": len(results), "status": status}
