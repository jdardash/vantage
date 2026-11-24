"""Peak finder: the summits that could be in view from one point.

One endpoint, a read:

* GET /api/peaks/visible   candidates around an observer, with the distance,
                           the initial great-circle bearing and the apparent
                           elevation angle of each

The candidates come from the worldwide catalog (sda.peaks, its R*Tree), most
prominent first. The elevation angle includes the Earth's curve and standard
atmospheric refraction (coefficient k = 0.13): the line of sight is treated as
straight over an Earth of effective radius R / (1 - k), so a summit 4,000 m
high 100 km away, seen from 1,000 m, stands about 1.3 deg above level.

Whether each candidate is actually in view is decided in the browser
(static/js/peakfinder.js), which walks the globe's own terrain along the ray to
every candidate and keeps only the summits whose ray clears it. This route
never claims a peak is visible: it says which ones are worth testing.

Without an imported catalog the route answers 503 with the import command,
as every other peak route does. Coordinates are geodetic degrees; heights
are metres above sea level.
"""

from __future__ import annotations

import math

from fastapi import APIRouter, HTTPException, Query
from pydantic import BaseModel, Field

from sda.peaks import ATTRIBUTION, get_catalog

router = APIRouter(tags=["Peaks"])

REFRACTION_K = 0.13
EARTH_MEAN_RADIUS_M = 6371008.8
# A summit closer than this is where the observer stands, not one in view.
MIN_DISTANCE_KM = 0.2
NOT_IMPORTED = (
    "The peak catalog is not imported on this server, so no peak can be named;"
    " run python -m sda.peaks import there first."
)


def effective_radius_m(k: float = REFRACTION_K) -> float:
    """Earth radius over which a refracted line of sight is a straight line."""
    return EARTH_MEAN_RADIUS_M / (1.0 - k)


def elevation_angle_deg(
    distance_m: float, observer_m: float, target_m: float, k: float = REFRACTION_K
) -> float:
    """Apparent angle of a target above the observer's level, in degrees.

    Exact on a sphere of effective radius R / (1 - k): with the central angle
    phi = d / R_eff, the target sits (R_eff + h_t) cos(phi) - (R_eff + h_o)
    above and (R_eff + h_t) sin(phi) out from the observer.
    """
    if distance_m <= 0:
        return 90.0 if target_m > observer_m else -90.0 if target_m < observer_m else 0.0
    r_eff = effective_radius_m(k)
    phi = distance_m / r_eff
    up = (r_eff + target_m) * math.cos(phi) - (r_eff + observer_m)
    out = (r_eff + target_m) * math.sin(phi)
    return math.degrees(math.atan2(up, out))


def initial_bearing_deg(lat1: float, lon1: float, lat2: float, lon2: float) -> float:
    """Great-circle bearing from point 1 towards point 2, clockwise from north."""
    p1, p2 = math.radians(lat1), math.radians(lat2)
    dl = math.radians(lon2 - lon1)
    y = math.sin(dl) * math.cos(p2)
    x = math.cos(p1) * math.sin(p2) - math.sin(p1) * math.cos(p2) * math.cos(dl)
    b = math.degrees(math.atan2(y, x)) % 360.0
    return 0.0 if b >= 360.0 else b


class Observer(BaseModel):
    lat: float
    lon: float
    elev_m: float = Field(description="Eye height above sea level, m")


class Candidate(BaseModel):
    id: int = Field(description="Catalog rank: 1 is the most prominent summit")
    name: str = Field(description="Empty when no gazetteer names this summit")
    lat: float
    lon: float
    elev_m: float
    prom_m: float | None
    country: str
    region: str
    distance_km: float
    bearing_deg: float = Field(description="Initial great-circle bearing from the observer")
    elev_angle_deg: float = Field(
        description="Apparent angle above level with curvature and refraction (k = 0.13)"
    )


class VisibleResponse(BaseModel):
    observer: Observer
    radius_km: float
    min_prom_m: float
    refraction_k: float
    candidates: list[Candidate]
    count: int
    total: int = Field(description="Summits in the circle under the same filter")
    capped: bool = Field(description="True when the circle holds more than were returned")
    skipped_no_height: int = Field(description="Candidates dropped for an unknown height")
    attribution: str
    note: str = Field(description="What the list is and is not")


@router.get("/api/peaks/visible", response_model=VisibleResponse,
            summary="Summits that could be in view from a point, with bearing and elevation angle")
def peaks_visible(
    lat: float = Query(..., ge=-90.0, le=90.0),
    lon: float = Query(..., ge=-180.0, le=180.0),
    elev_m: float = Query(..., ge=-500.0, le=12000.0,
                          description="Observer eye height above sea level, m"),
    radius_km: float = Query(100.0, gt=0.0, le=250.0),
    min_prom_m: float = Query(100.0, ge=0.0, le=9000.0, description="Minimum prominence, m"),
    limit: int = Query(300, ge=1, le=1000),
) -> VisibleResponse:
    cat = get_catalog()
    if not cat.available:
        raise HTTPException(status_code=503, detail=NOT_IMPORTED)
    # One more than asked, since the observer's own summit is dropped below.
    rows, total = cat.within(lat, lon, radius_km, min_prom_m, limit + 1)
    out: list[Candidate] = []
    skipped = 0
    for r in rows:
        d_km = float(r["distance_km"])
        if d_km < MIN_DISTANCE_KM:
            total -= 1
            continue
        if r["elev_m"] is None:
            skipped += 1
            continue
        if len(out) >= limit:
            continue
        out.append(Candidate(
            id=r["id"], name=r["name"], lat=r["lat"], lon=r["lon"], elev_m=r["elev_m"],
            prom_m=r["prom_m"], country=r["country"], region=r["region"],
            distance_km=round(d_km, 3),
            bearing_deg=round(initial_bearing_deg(lat, lon, r["lat"], r["lon"]), 3),
            elev_angle_deg=round(elevation_angle_deg(d_km * 1000.0, elev_m, r["elev_m"]), 4),
        ))
    total = max(total, len(out))
    return VisibleResponse(
        observer=Observer(lat=lat, lon=lon, elev_m=elev_m),
        radius_km=radius_km,
        min_prom_m=min_prom_m,
        refraction_k=REFRACTION_K,
        candidates=out,
        count=len(out),
        total=total,
        capped=total > len(out) + skipped,
        skipped_no_height=skipped,
        attribution=ATTRIBUTION,
        note=("Candidates only: each summit's line of sight still has to be checked"
              " against terrain before it is named as in view."),
    )
