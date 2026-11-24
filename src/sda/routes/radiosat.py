"""Radio satellites: live transmitters from SatNOGS DB (CC BY-SA 4.0).

* GET /api/radiosat           every NORAD id with a live transmitter (the "Radio" filter)
* GET /api/radiosat/{norad}   the live transmitters of one satellite (the pass card)

The Doppler curve on the pass card multiplies these frequencies by the range
rate that ``POST /passes`` returns with ``with_range_rate``. When SatNOGS does
not answer, the reply is still 200: the last good list with its age, or an
empty list with ``error`` set to a sentence.
"""

from __future__ import annotations

from typing import Any

from fastapi import APIRouter, Path

from sda import radiosat

router = APIRouter(tags=["Radio satellites"])


@router.get(
    "/api/radiosat",
    summary="NORAD ids of every satellite with a live transmitter (SatNOGS DB)",
)
async def get_radio_satellites() -> dict[str, Any]:
    """Every satellite SatNOGS DB lists with at least one alive transmitter; cached a day."""
    return await radiosat.catalog_payload()


@router.get(
    "/api/radiosat/{norad}",
    summary="Live transmitters of one satellite: mode, uplink, downlink, baud (SatNOGS DB)",
)
async def get_radio_transmitters(
    norad: int = Path(..., ge=1, le=999_999_999),
) -> dict[str, Any]:
    """``description``, ``mode``, ``uplink``, ``downlink`` (Hz), ``baud`` per live transmitter."""
    return await radiosat.satellite_payload(norad)
