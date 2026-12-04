"""Site watch route: POST /api/site-watch.

Which Earth-observation satellites (Landsat, Sentinel-2, MODIS, VIIRS) pass over a
place in the next hours, how close their ground track comes, whether the place is
inside the swath and whether it is daylight there. The orbital work is in
:mod:`sda.sitewatch`; this module validates the request and shapes the answer.
"""

from __future__ import annotations

from datetime import UTC, datetime, timedelta
from typing import Any

from fastapi import APIRouter, HTTPException
from pydantic import BaseModel, Field

from sda.sitewatch import (
    DEFAULT_HOURS,
    IMAGERS,
    NOTE,
    NOTE_DETAIL,
    SitePass,
    local_solar_time,
    site_passes,
)
from sda.tle_store import TLEStore

router = APIRouter(tags=["Passes"])

MAX_HOURS = 72.0
MAX_START_OFFSET_DAYS = 7.0


def _store() -> TLEStore:
    """The app-level TLE catalog (late import, as in routes/passes.py)."""
    from sda.api import store

    return store


def _now() -> datetime:
    """The current time (a seam the tests pin)."""
    return datetime.now(UTC)


class SiteWatchRequest(BaseModel):
    """A place and a window. ``start`` defaults to now and may be up to 7 days away."""

    lat: float = Field(ge=-90.0, le=90.0, description="Latitude, degrees north")
    lon: float = Field(ge=-180.0, le=180.0, description="Longitude, degrees east")
    hours: float = Field(default=DEFAULT_HOURS, gt=0.0, le=MAX_HOURS,
                         description="Window length in hours, at most 72")
    start: datetime | None = Field(default=None,
                                   description="Window start (UTC); default now")


def _iso(when: datetime) -> str:
    return when.astimezone(UTC).strftime("%Y-%m-%dT%H:%M:%SZ")


@router.post(
    "/api/site-watch",
    summary="Imaging satellites that see a place",
    description=(
        "Passes of Landsat 8 and 9, Sentinel-2A/B/C, Terra and Aqua (MODIS) and Suomi NPP, "
        "NOAA-20 and NOAA-21 (VIIRS) over a site: closest ground-track distance, in swath "
        "or at the edge, daylight, and local solar time. Sorted by time."
    ),
)
def site_watch(req: SiteWatchRequest) -> dict[str, Any]:
    now = _now()
    start = req.start or now
    if start.tzinfo is None:
        start = start.replace(tzinfo=UTC)
    if abs((start - now).total_seconds()) > MAX_START_OFFSET_DAYS * 86400.0:
        raise HTTPException(
            status_code=422,
            detail="Start the window within 7 days of now; TLEs are too far from their "
                   "epoch to place a swath beyond that.",
        )
    store = _store()
    passes = site_passes(store, req.lat, req.lon, start, hours=req.hours)

    imagers: list[dict[str, Any]] = []
    epochs: dict[int, datetime] = {}
    for imager in IMAGERS:
        tle = store.get(imager.norad_id)
        if tle is not None:
            epochs[imager.norad_id] = tle.epoch
        imagers.append({
            "norad_id": imager.norad_id, "name": imager.name,
            "instrument": imager.instrument, "swath_km": imager.swath_km,
            "in_catalog": tle is not None,
            "tle_epoch": _iso(tle.epoch) if tle is not None else None,
        })
    swaths = {i.norad_id: i.swath_km for i in IMAGERS}

    def row(p: SitePass) -> dict[str, Any]:
        epoch = epochs.get(p.norad_id)
        return {
            "norad_id": p.norad_id, "name": p.name, "instrument": p.instrument,
            "swath_km": swaths.get(p.norad_id),
            "time": _iso(p.time),
            "ground_distance_km": round(p.ground_distance_km, 1),
            "in_swath": p.in_swath, "daylight": p.daylight,
            "local_solar_time": local_solar_time(p.time, req.lon),
            "tle_epoch": _iso(epoch) if epoch else None,
            "tle_age_days": round(abs((p.time - epoch).total_seconds()) / 86400.0, 1)
            if epoch else None,
        }

    missing = [i["name"] for i in imagers if not i["in_catalog"]]
    rows = [row(p) for p in passes]
    if len(missing) == len(IMAGERS):
        message = ("None of the imaging satellites are in the loaded catalog, so no passes "
                   "can be found. Load the 'resource' or 'active' group to add them.")
    elif not rows:
        message = "No imaging satellite comes within its swath edge of this place in the window."
    else:
        inside = sum(1 for r in rows if r["in_swath"])
        message = (f"{len(rows)} passes, {inside} with the place inside the swath, "
                   f"in {req.hours:g} h.")
    return {
        "site": {
            "lat": req.lat, "lon": req.lon, "hours": req.hours,
            "start": _iso(start), "end": _iso(start + timedelta(hours=req.hours)),
        },
        "passes": rows,
        "imagers": imagers,
        "missing": missing,
        "message": message,
        "note": NOTE + NOTE_DETAIL,
    }
