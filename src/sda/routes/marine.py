"""Marine weather, tides, nautical charts and vessel density (static/js/marine.js).

* GET /api/marine/point?lat=&lon=           7 days of hourly waves, swell, sea
  temperature, current, sea level (tides included) and 10 m wind at a place,
  with the model's highs and lows of sea level
* GET /api/marine/along?points=lat,lon,unix;...   wind, waves and swell at up to
  8 places, each at its own time (the ship card's "Weather here" along a track)
* GET /api/marine/grid?south=&west=&north=&east=  waves, sea temperature and
  currents at 3-hour steps on a grid of at most 12 by 8 cells over the view
* GET /api/marine/charts?south=&west=&north=&east=  which chart and density
  layers have data in the view, their tile and WMS addresses and outlines
* GET /api/marine/density/sample?south=&west=&north=&east=  Vantage's own
  density sample from the ships this server has heard (not global density)
* GET /api/tides/stations?south=&west=&north=&east=  NOAA CO-OPS and CHS tide
  stations in the view
* GET /api/tides/{station}                  high and low tides for three days;
  a CO-OPS id (9414290) or chs- and a CHS code (chs-07735)

Upstream failures answer 200 with ``error`` set to a sentence, as the other
globe proxies do. Every forecast answer carries ``not_for_navigation``.
Fetching, caching and parsing live in sda/marine.py.
"""

from __future__ import annotations

from typing import Any

from fastapi import APIRouter, HTTPException, Query
from starlette.concurrency import run_in_threadpool

from sda import marine

router = APIRouter(tags=["Marine"])


def _box(south: float, north: float) -> None:
    if north <= south:
        raise HTTPException(status_code=400, detail="Empty bounding box")


@router.get("/api/marine/point",
            summary="7-day hourly waves, swell, SST, currents, sea level, wind")
async def marine_point(
    lat: float = Query(..., ge=-90.0, le=90.0),
    lon: float = Query(..., ge=-180.0, le=180.0),
) -> dict[str, Any]:
    """Open-Meteo marine and wind series at a place (not for navigation)."""
    return await marine.marine_point(lat, lon)


def parse_points(text: str) -> list[tuple[float, float, float]]:
    """``lat,lon,unix;lat,lon,unix`` into tuples; 400 on anything else."""
    out: list[tuple[float, float, float]] = []
    for part in [p for p in text.split(";") if p.strip()]:
        bits = part.split(",")
        try:
            lat, lon, t = (float(b) for b in bits)
        except ValueError:
            raise HTTPException(status_code=400, detail="points are lat,lon,unix;...") from None
        if not (-90.0 <= lat <= 90.0 and -180.0 <= lon <= 180.0 and t > 0):
            raise HTTPException(status_code=400, detail="a point is off the globe")
        out.append((lat, lon, t))
    if not out:
        raise HTTPException(status_code=400, detail="no points")
    if len(out) > marine.ALONG_MAX:
        raise HTTPException(status_code=400,
                            detail=f"at most {marine.ALONG_MAX} points")
    return out


@router.get("/api/marine/along",
            summary="Wind, waves and swell at places along a track, each at its time")
async def marine_along(points: str = Query(..., max_length=400)) -> dict[str, Any]:
    """Values at the forecast hour nearest each point's time (not for navigation)."""
    return await marine.marine_along(parse_points(points))


@router.get("/api/marine/grid",
            summary="Waves, sea temperature and currents on a grid over a view")
async def marine_grid(
    south: float = Query(..., ge=-90.0, le=90.0),
    west: float = Query(..., ge=-180.0, le=180.0),
    north: float = Query(..., ge=-90.0, le=90.0),
    east: float = Query(..., ge=-180.0, le=180.0),
) -> dict[str, Any]:
    """At most 96 cells, 3-hour steps for 7 days; land cells are left out."""
    _box(south, north)
    return await marine.marine_grid(south, west, north, east)


@router.get("/api/marine/charts", summary="Chart and density layer coverage for a view")
async def marine_charts(
    south: float = Query(..., ge=-90.0, le=90.0),
    west: float = Query(..., ge=-180.0, le=180.0),
    north: float = Query(..., ge=-90.0, le=90.0),
    east: float = Query(..., ge=-180.0, le=180.0),
) -> dict[str, Any]:
    """OpenSeaMap everywhere, NOAA ENC in US waters, EMODnet density in Europe."""
    _box(south, north)
    return marine.chart_coverage(south, west, north, east)


@router.get("/api/marine/density/sample",
            summary="Vantage's own vessel density sample (not global)")
async def marine_density_sample(
    south: float = Query(..., ge=-90.0, le=90.0),
    west: float = Query(..., ge=-180.0, le=180.0),
    north: float = Query(..., ge=-90.0, le=90.0),
    east: float = Query(..., ge=-180.0, le=180.0),
) -> dict[str, Any]:
    """Ship reports per cell over the last 12 hours, from this server's AIS feed."""
    _box(south, north)
    return await run_in_threadpool(marine.sample_density, south, west, north, east)


@router.get("/api/tides/stations", summary="US and Canadian tide stations in a view")
async def tide_stations(
    south: float = Query(..., ge=-90.0, le=90.0),
    west: float = Query(..., ge=-180.0, le=180.0),
    north: float = Query(..., ge=-90.0, le=90.0),
    east: float = Query(..., ge=-180.0, le=180.0),
) -> dict[str, Any]:
    """NOAA CO-OPS and Canadian Hydrographic Service stations, at most 500."""
    _box(south, north)
    return await marine.tide_stations(south, west, north, east)


@router.get("/api/tides/{station}", summary="High and low tides at a station for three days")
async def tide_table(station: str) -> dict[str, Any]:
    """A CO-OPS id (seven digits) or chs- and a CHS code; times in UTC."""
    if len(station) > 16:
        raise HTTPException(status_code=404, detail="Unknown tide station")
    try:
        return await marine.tide_table(station)
    except KeyError:
        raise HTTPException(status_code=404, detail="Unknown tide station") from None
