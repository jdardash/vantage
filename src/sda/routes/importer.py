"""Import support: geocode the address column of an imported spreadsheet.

* POST /api/geocode/batch  {"addresses": [str, ...]}  (at most 500)

Answers one item per address, in order: ``{"address", "lat", "lon", "match"}``
or ``{"address", "error"}`` with a sentence. More than 500 addresses is a 422.
Nominatim is asked at most once a second (shared with every other caller in
this process) and each answer is cached for 30 days; see
:mod:`sda.geocode_batch`. The file import itself runs in the browser
(static/js/importer.js) and never reaches the server.
"""

from __future__ import annotations

from typing import Any

from fastapi import APIRouter
from pydantic import BaseModel, Field

from sda import geocode_batch

router = APIRouter(tags=["Import"])


class BatchGeocodeRequest(BaseModel):
    """Addresses to place, at most 500."""

    addresses: list[str] = Field(
        ..., min_length=1, max_length=geocode_batch.MAX_ADDRESSES,
        description="Addresses as typed in the spreadsheet",
    )


@router.post(
    "/api/geocode/batch",
    summary="Geocode up to 500 addresses through Nominatim (1 a second, cached 30 days)",
)
async def post_geocode_batch(req: BatchGeocodeRequest) -> list[dict[str, Any]]:
    """Latitude and longitude for each address, or a sentence saying why not.

    OpenStreetMap's Nominatim answers at one request a second; repeated and
    cached addresses cost nothing. After a 429 the rest of the batch gets
    "Nominatim is busy" rather than more requests.
    """
    return await geocode_batch.geocode_many(req.addresses)
