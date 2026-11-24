"""Aviation weather and airspace routes behind the globe's avwx.js module.

Weather (sda.avwx, sda.lightning):

* GET /api/avwx/metar?south=&west=&north=&east=   METARs in the box, cached 5 minutes
* GET /api/avwx/taf/{icao}                        the station's TAF, decoded
* GET /api/avwx/hazards                           SIGMET, AIRMET, G-AIRMET and TFR, 10 minutes
* GET /api/avwx/nat                               North Atlantic tracks, 30 minutes
* GET /api/avwx/lightning?minutes=10              GOES GLM flashes, cached 60 s
* GET /api/avwx/status                            every product's age and last error

Airspace (sda.airspace):

* GET /api/airspace/firs                          FIR outlines (static file from the import)
* GET /api/airspace/fir?lat=&lon=                 the FIR at a point (for the aircraft card)
* GET /api/airspace/runways?south=&west=&north=&east=
* GET /api/airspace/navaids?south=&west=&north=&east=
* GET /api/airspace/classes?south=&west=&north=&east=   US class B, C, D, E surface (FAA)

Every answer is 200 with an ``error`` sentence when a source is down, so the
globe draws what it has; only a store that was never imported answers 404.
"""

from __future__ import annotations

from typing import Any

from fastapi import APIRouter, HTTPException, Path, Query
from fastapi.responses import FileResponse

from sda import airspace, avwx, lightning

router = APIRouter(tags=["Aviation weather"])


def _box(south: float, west: float, north: float, east: float) -> tuple[float, float, float,
                                                                         float]:
    if north < south:
        raise HTTPException(status_code=422, detail="north must not be south of south")
    return south, west, north, east


@router.get("/api/avwx/metar",
            summary="METARs in a box with flight category and decoded rows (aviationweather.gov)")
async def avwx_metar(
    south: float = Query(-90.0, ge=-90.0, le=90.0),
    west: float = Query(-180.0, ge=-180.0, le=180.0),
    north: float = Query(90.0, ge=-90.0, le=90.0),
    east: float = Query(180.0, ge=-180.0, le=180.0),
    limit: int = Query(avwx.DEFAULT_METAR_LIMIT, ge=1, le=6000),
) -> dict[str, Any]:
    """Every reporting station in the box from the AWC's worldwide METAR cache.

    The cache is one file for the world, fetched at most every five minutes,
    so panning never adds upstream requests. Categories are computed here from
    ceiling and visibility in the FAA bands.
    """
    s, w, n, e = _box(south, west, north, east)
    return await avwx.metars(s, w, n, e, limit=limit)


@router.get("/api/avwx/taf/{icao}", summary="The station's TAF, decoded period by period")
async def avwx_taf(icao: str = Path(..., min_length=3, max_length=4,
                                    pattern=r"^[A-Za-z0-9]{3,4}$")) -> dict[str, Any]:
    return await avwx.taf(icao)


@router.get("/api/avwx/hazards",
            summary="SIGMET, AIRMET, international SIGMET, G-AIRMET and TFR polygons")
async def avwx_hazards() -> dict[str, Any]:
    """Areas with floor, ceiling and valid times; TFR floors and ceilings fill in
    from the NOTAM detail files in the background."""
    return await avwx.hazards()


@router.get("/api/avwx/nat", summary="North Atlantic organised tracks (FAA NOTAM Search)")
async def avwx_nat() -> dict[str, Any]:
    return await avwx.nat_tracks()


@router.get("/api/avwx/lightning",
            summary="Lightning flashes from the GOES-19 and GOES-18 GLM (NOAA open data)")
async def avwx_lightning(
    minutes: float = Query(lightning.DEFAULT_MINUTES, ge=1.0, le=lightning.MAX_MINUTES),
) -> dict[str, Any]:
    """Flashes as rows of [lat, lon, age_s, energy_fj, area_km2, satellite]."""
    return await lightning.flashes(minutes)


@router.get("/api/avwx/status", summary="Age and last error of every aviation weather product")
def avwx_status() -> dict[str, Any]:
    out = avwx.status()
    out["lightning_reader"] = "h5py" if lightning.h5py_available() else None
    out["airspace_store"] = airspace.get_store().summary()
    out["firs"] = airspace.firs_path().exists()
    return out


@router.get("/api/airspace/firs", summary="FIR outlines with names (VATSpy, CC BY-SA 4.0)")
def airspace_firs() -> FileResponse:
    path = airspace.firs_path()
    if not path.exists():
        raise HTTPException(status_code=404,
                            detail=f"No FIR outlines yet. {airspace.IMPORT_HINT}")
    return FileResponse(path, media_type="application/json",
                        headers={"Cache-Control": "public, max-age=86400"})


@router.get("/api/airspace/fir", summary="The FIR a point is in")
def airspace_fir(
    lat: float = Query(..., ge=-90.0, le=90.0),
    lon: float = Query(..., ge=-180.0, le=180.0),
) -> dict[str, Any]:
    if not airspace.firs_path().exists():
        return {"fir": None, "error": f"No FIR outlines yet. {airspace.IMPORT_HINT}"}
    return {"fir": airspace.fir_of_point(lat, lon), "error": None,
            "attribution": airspace.FIR_CREDIT}


def _store_answer(kind: str, items: list[dict[str, Any]]) -> dict[str, Any]:
    summary = airspace.get_store().summary()
    return {"items": items, "count": len(items), "attribution": airspace.OURAIRPORTS_CREDIT,
            "error": None if summary.get("available") else summary.get("error"),
            "kind": kind}


@router.get("/api/airspace/runways", summary="Runways in a box (OurAirports)")
def airspace_runways(
    south: float = Query(..., ge=-90.0, le=90.0),
    west: float = Query(..., ge=-180.0, le=180.0),
    north: float = Query(..., ge=-90.0, le=90.0),
    east: float = Query(..., ge=-180.0, le=180.0),
    limit: int = Query(airspace.MAX_RUNWAYS, ge=1, le=airspace.MAX_RUNWAYS),
) -> dict[str, Any]:
    s, w, n, e = _box(south, west, north, east)
    return _store_answer("runways", airspace.get_store().runways(s, w, n, e, limit))


@router.get("/api/airspace/navaids", summary="Navaids in a box with frequencies (OurAirports)")
def airspace_navaids(
    south: float = Query(..., ge=-90.0, le=90.0),
    west: float = Query(..., ge=-180.0, le=180.0),
    north: float = Query(..., ge=-90.0, le=90.0),
    east: float = Query(..., ge=-180.0, le=180.0),
    limit: int = Query(airspace.MAX_NAVAIDS, ge=1, le=airspace.MAX_NAVAIDS),
) -> dict[str, Any]:
    s, w, n, e = _box(south, west, north, east)
    return _store_answer("navaids", airspace.get_store().navaids(s, w, n, e, limit))


@router.get("/api/airspace/classes",
            summary="US class B, C, D and E surface airspace in a box (FAA, live)")
async def airspace_classes(
    south: float = Query(..., ge=-90.0, le=90.0),
    west: float = Query(..., ge=-180.0, le=180.0),
    north: float = Query(..., ge=-90.0, le=90.0),
    east: float = Query(..., ge=-180.0, le=180.0),
) -> dict[str, Any]:
    s, w, n, e = _box(south, west, north, east)
    return await airspace.class_airspace(s, w, n, e)
