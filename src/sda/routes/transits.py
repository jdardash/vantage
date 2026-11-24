"""``GET /api/transits``: solar and lunar transits of one catalog object over one observer.

The work is :func:`sda.transits.transits` (SGP4 on the loaded element set, WGS72, ECI).
Every answer carries the TLE epoch and the accuracy sentence, and each event its distance
from the element set's epoch, because a transit is only as good as its TLE.
"""

from __future__ import annotations

from datetime import UTC, datetime
from typing import Annotated, Any

from fastapi import APIRouter, HTTPException, Query

from sda import transits as transit_engine

router = APIRouter(tags=["sky"])


@router.get("/api/transits")
def get_transits(
    norad: Annotated[int, Query(ge=1, le=999999999, description="Catalog number (ISS 25544)")] = (
        25544
    ),
    lat: Annotated[float, Query(ge=-90.0, le=90.0)] = 0.0,
    lon: Annotated[float, Query(ge=-180.0, le=180.0)] = 0.0,
    alt_m: Annotated[float, Query(ge=-400.0, le=9000.0)] = 0.0,
    days: Annotated[float, Query(gt=0.0, le=transit_engine.MAX_DAYS)] = 14.0,
    body: Annotated[str, Query(pattern="^(sun|moon)$")] = "sun",
    start: datetime | None = None,
) -> dict[str, Any]:
    """When an object crosses the Sun's or the Moon's disc from here, and where the line runs."""
    when = start or datetime.now(UTC)
    if when.tzinfo is None:
        when = when.replace(tzinfo=UTC)
    # start=...-05:00 is the same instant as ...Z; a second guard, datetime_to_jd converts too
    when = when.astimezone(UTC)
    try:
        return transit_engine.transits(norad, lat, lon, alt_m, days=days, body=body, start=when)
    except LookupError as exc:
        raise HTTPException(
            status_code=404,
            detail=f"Satellite {norad} is not in the loaded catalog, so its transits cannot be "
            "worked out. Load its element set or pick another object.",
        ) from exc
