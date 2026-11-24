"""Comets and asteroids for the sky view (sda.smallbodies).

* GET /api/smallbodies/comets?max_mag=12   comets brighter than max_mag now, with the
  MPC osculating elements the browser propagates and the magnitude from COBS (or
  predicted from MPC H and n where COBS has none)
* GET /api/smallbodies/lookup?name=Ceres   one comet or asteroid on request: JPL SBDB
  for what it is and its orbit, JPL Horizons for 24 h of hourly positions

Display only; nothing here feeds Pc or risk. Each answer names its sources and
says the positions are approximate where they come from osculating elements.
"""

from __future__ import annotations

from typing import Any

from fastapi import APIRouter, HTTPException, Query
from starlette.concurrency import run_in_threadpool

from sda import smallbodies as sb
from sda.hostthrottle import wait_turn

router = APIRouter(prefix="/api/smallbodies", tags=["Sky"])


@router.get("/comets", summary="Comets brighter than a magnitude, with elements")
async def comets(
    max_mag: float = Query(12.0, ge=-5.0, le=25.0,
                           description="Faintest current magnitude to return"),
) -> dict[str, Any]:
    """Comets from the MPC's daily elements, magnitudes from COBS or MPC H and n."""
    try:
        return await run_in_threadpool(sb.comets, max_mag)
    except sb.UpstreamError as exc:
        raise HTTPException(status_code=503, detail=str(exc)) from exc


@router.get("/lookup", summary="One comet or asteroid by name: 24 h Horizons ephemeris")
async def lookup(
    name: str = Query(..., min_length=1, max_length=60,
                      description="Name or designation, such as Ceres, Apophis, 433 or 12P"),
) -> dict[str, Any]:
    """SBDB resolves the name (several matches come back as a list to choose from);
    Horizons gives geocentric RA/Dec hourly for the next 24 hours. Cached an hour."""
    await wait_turn("ssd.jpl.nasa.gov", gap_s=1.0)
    try:
        return await run_in_threadpool(sb.lookup, name)
    except ValueError as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from exc
    except sb.NotFound as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc
    except sb.UpstreamError as exc:
        raise HTTPException(
            status_code=502,
            detail=f"JPL did not answer the lookup: {exc}" if not str(exc).startswith("JPL")
            else str(exc)) from exc
