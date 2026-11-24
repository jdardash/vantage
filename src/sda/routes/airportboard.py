"""Airport board (sda.airportboard): arrivals, departures, runway in use, movements.

* GET /api/airports/{icao}/board  inbound aircraft with estimated arrival times,
  outbound aircraft on the ground, landings and departures in the last 24 hours,
  the runway in use, movements per hour, METAR and TAF.

Everything on the board is estimated from live positions and filed routes; no
airline schedule is used, and the answer's ``headline`` says so.
"""

from __future__ import annotations

from typing import Any

from fastapi import APIRouter, HTTPException, Path

from sda import airportboard

router = APIRouter(tags=["Aviation"])


@router.get(
    "/api/airports/{icao}/board",
    summary="Airport board: estimated arrivals and departures, runway in use, movements",
)
async def airport_board(
    icao: str = Path(..., min_length=3, max_length=4,
                     description="ICAO code (KSFO), or an IATA code (SFO)"),
) -> dict[str, Any]:
    code = airportboard.normalize_code(icao)
    if code is None:
        raise HTTPException(status_code=422,
                            detail="The airport code must be 3 or 4 letters or digits.")
    out = await airportboard.board(code)
    if out is None:
        raise HTTPException(
            status_code=404,
            detail=(f"{code} is not an airport this server knows. Airports come from the "
                    "OurAirports catalog (python -m sda.infra import) or a METAR station."))
    return out
