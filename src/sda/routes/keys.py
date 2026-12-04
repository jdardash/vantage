"""Which optional keys this server has, as yes or no and never the value.

* GET /api/keys   one row per key: its name, what it adds, where it comes from, set or not

The page's Keys panel reads this, so a feature that waits for a key says so and links
to where the key is made instead of looking broken (static/js/needskey.js).
"""

from __future__ import annotations

import os
from typing import Any

from fastapi import APIRouter

from sda import mapkeys

router = APIRouter(tags=["WorldView"])

# (variables that must all be set, what they add, page that gives them, cost)
KEYS: tuple[tuple[tuple[str, ...], str, str, str], ...] = (
    (("CESIUM_ION_TOKEN",),
     "Photorealistic 3D cities (Google, through Cesium ion) and Cesium World Terrain",
     "https://ion.cesium.com/tokens", "free"),
    (("TOMTOM_API_KEY",), "Live road traffic", "https://developer.tomtom.com", "free"),
    (("AISSTREAM_API_KEY",), "Live ships", "https://aisstream.io", "free"),
    (("FIRMS_MAP_KEY",), "NASA fire detections",
     "https://firms.modaps.eosdis.nasa.gov/api/map_key/", "free"),
    (("MAPILLARY_TOKEN",), "Mapillary street pictures, beside Panoramax",
     "https://www.mapillary.com/dashboard/developers", "free"),
    (("LINZ_API_KEY",), "Land parcels in New Zealand", "https://data.linz.govt.nz", "free"),
    (("ACLED_EMAIL", "ACLED_PASSWORD"), "ACLED events on the conflict layer",
     "https://acleddata.com", "free"),
    (("SDA_SPACETRACK_USER", "SDA_SPACETRACK_PASS"), "Space-Track orbits and conjunctions",
     "https://www.space-track.org", "free"),
    (("ANTHROPIC_API_KEY",), "The assistant through Claude",
     "https://console.anthropic.com", "paid"),
    (("GOOGLE_MAPS_API_KEY",), "Photorealistic 3D cities straight from Google",
     "https://console.cloud.google.com", "paid"),
)


def _is_set(name: str) -> bool:
    if name in mapkeys.NAMES:
        return mapkeys.has(name)
    return bool((os.environ.get(name) or "").strip())


@router.get("/api/keys", summary="Which optional keys are set (yes or no, never the value)")
def list_keys() -> dict[str, Any]:
    """Each optional key with what it adds and the page that gives it."""
    return {"keys": [
        {"env": list(names), "adds": adds, "page": page, "cost": cost,
         "set": all(_is_set(n) for n in names)}
        for names, adds, page, cost in KEYS
    ], "where": "scripts/launch.ps1 -SetKeys asks for each key once, then starts the server"}
