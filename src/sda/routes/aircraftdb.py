"""Aircraft registry details behind the aircraft card (sda.aircraftdb).

* GET /api/aircraft/{hex}/details  serial, build year and age, maker and model,
  organisation owner and operator, country of the address block, and a
  planespotters.net photo with its credit (only with SDA_CONTACT_URL set).

Private aircraft (PIA or LADD in adsb.lol's flags) get the country only, and an
aircraft whose flag cannot be checked gets no identity fields or photo.
"""

from __future__ import annotations

from typing import Any

from fastapi import APIRouter, HTTPException, Path

from sda import aircraftdb

router = APIRouter(tags=["Aviation"])


@router.get(
    "/api/aircraft/{hex_id}/details",
    summary="Aircraft serial, age, country of registration and photo for the card",
)
async def aircraft_details(
    hex_id: str = Path(..., description="ICAO 24-bit address, six hex digits"),
) -> dict[str, Any]:
    h = aircraftdb.normalize_hex(hex_id)
    if h is None:
        raise HTTPException(status_code=422, detail="hex must be six hexadecimal digits")
    return await aircraftdb.details(h)
