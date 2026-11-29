"""Fetch the two strips of NASA Blue Marble beyond 85.05 degrees (static/data/polar).

Web Mercator, the projection of every tiled basemap here, ends there. The strips come once
from GIBS in geographic projection (public domain); the rows next to the pole, where the
source is black or a handful of pixels wide, are copied from the nearest good row.
Needs Pillow, which the application itself does not.
"""

from __future__ import annotations

import io
from pathlib import Path

import httpx
from PIL import Image

OUT = Path(__file__).resolve().parent.parent / "src/sda/templates/static/data/polar"
EDGE = 85.0511287798066
WMS = "https://gibs.earthdata.nasa.gov/wms/epsg4326/best/wms.cgi"
POLE_ROWS = 6


def strip(name: str, south: float, north: float) -> None:
    params = {
        "SERVICE": "WMS", "REQUEST": "GetMap", "VERSION": "1.1.1", "SRS": "EPSG:4326",
        "LAYERS": "BlueMarble_ShadedRelief_Bathymetry", "STYLES": "", "FORMAT": "image/jpeg",
        "BBOX": f"-180,{south},180,{north}", "WIDTH": "2048", "HEIGHT": "512",
    }
    got = httpx.get(WMS, params=params, timeout=120.0)
    got.raise_for_status()
    img = Image.open(io.BytesIO(got.content)).convert("RGB")
    w, h = img.size
    inward = range(h) if name == "north" else range(h - 1, -1, -1)
    good = next(y for y in inward if sum(sum(img.getpixel((x, y))) for x in range(0, w, 32)) > 0)
    good += POLE_ROWS if name == "north" else -POLE_ROWS
    # One colour at the pole itself, so the rows there do not fan out.
    flat = img.crop((0, good, w, good + 1)).resize((1, 1), Image.Resampling.BOX)
    top = 0 if name == "north" else good + 1
    rows = good if name == "north" else h - 1 - good
    img.paste(flat.resize((w, rows)), (0, top))
    img.save(OUT / f"{name}.jpg", quality=88, optimize=True)


if __name__ == "__main__":
    OUT.mkdir(parents=True, exist_ok=True)
    strip("north", EDGE, 90.0)
    strip("south", -90.0, -EDGE)
