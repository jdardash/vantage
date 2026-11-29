"""Place suggestions under the globe's search box while typing.

* GET /api/suggest?q=&limit=

Rows have the shape of /api/search's, so the search box lists both together.
Everything about the upstream (Photon, cache, spacing) is in :mod:`sda.photon`.
"""

from __future__ import annotations

from typing import Any

from fastapi import APIRouter, Query

from sda import photon
from sda.routes.search import TIER_OTHER, fold, name_tier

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
        tier = name_tier(fold(row["name"]), fold(q))
        extra = {"type": row["type"], "rank": i}
        if row["bbox"]:
            extra["bbox"] = row["bbox"]
        results.append({
            "kind": "place", "id": f"photon-{row['lat']:.5f},{row['lon']:.5f}",
            "name": row["name"], "detail": row["detail"],
            "tier": TIER_OTHER if tier < 0 else tier,
            "lat": row["lat"], "lon": row["lon"], "alt_m": None, "extra": extra,
        })
    return {"query": q, "results": results, "count": len(results), "status": status}
