"""Export routes: any track, every archived track in a box, or the layers in view.

* GET /api/export/track/{kind}/{id}?start=&end=&format=   one aircraft, ship or satellite
* GET /api/export/tracks?kind=&start=&end=&south=...&format=   every archived track in a box
* GET /api/export/view?layers=&south=...&format=          what the named layers hold now

``kind`` is ``ac`` (ICAO hex), ``ship`` (MMSI) or ``sat`` (NORAD id); ``format`` is
csv, kml, geojson or gpx. There is no daily cap. Every answer is a file download
whose features carry ``source`` and ``licence``; the sentences on what was left out
(private aircraft, sources whose terms forbid passing their data on) are in the
file and repeated in the ``X-Export-Notes`` header (JSON list, ASCII) with the
feature count in ``X-Export-Count``, so the page can show them. Times are unix
seconds UTC, coordinates geodetic degrees.
"""

from __future__ import annotations

import json

from fastapi import APIRouter, HTTPException, Path, Query
from fastapi.responses import Response

from sda import exporter, trackstore

router = APIRouter(tags=["Export"])

MAX_TRACK_S = 31 * 86400.0
MAX_BOX_S = 24 * 3600.0


def _format(fmt: str) -> str:
    f = fmt.strip().lower()
    if f == "json":
        f = "geojson"
    if f not in exporter.FORMATS:
        raise HTTPException(status_code=422, detail="format must be csv, kml, geojson or gpx")
    return f


def _box(south: float, west: float, north: float, east: float) -> tuple[float, ...]:
    if north < south:
        raise HTTPException(status_code=422, detail="north must not be below south")
    return (south, west, north, east)


def _file(exp: exporter.Export, fmt: str, stem: str) -> Response:
    body = exporter.render(exp, fmt)
    notes = exporter.all_notes(exp)
    return Response(
        content=body.encode("utf-8"), media_type=exporter.MEDIA_TYPES[fmt],
        headers={
            "Content-Disposition": f'attachment; filename="{exporter.filename(stem, fmt)}"',
            "X-Export-Count": str(exp.count),
            "X-Export-Notes": json.dumps(notes, ensure_ascii=True),
            "Access-Control-Expose-Headers": "X-Export-Count, X-Export-Notes, "
                                             "Content-Disposition",
            "Cache-Control": "no-store",
        })


@router.get("/api/export/track/{kind}/{obj_id}",
            summary="One aircraft's, ship's or satellite's track as CSV, KML, GeoJSON or GPX")
def export_track(
    kind: str = Path(..., description="ac, ship or sat"),
    obj_id: str = Path(..., min_length=1, max_length=16,
                       description="ICAO hex, MMSI or NORAD id"),
    start: float | None = Query(None, description="Unix seconds UTC; default end minus 24 h "
                                                  "(a satellite: now)"),
    end: float | None = Query(None, description="Unix seconds UTC; default now (a satellite: "
                                                "start plus 3 h)"),
    fmt: str = Query("kml", alias="format", description="csv, kml, geojson or gpx"),
) -> Response:
    """Aircraft and ships from the local track archive; a satellite's path from SGP4.

    KML is a ``gx:Track`` with one ``when`` per position, so Google Earth plays it.
    A private aircraft (PIA, LADD), or one whose privacy adsb.lol has not
    confirmed, gives a file with no track and the line saying it was withheld.
    """
    f = _format(fmt)
    k = kind.strip().lower()
    k = {"aircraft": "ac", "flight": "ac", "vessel": "ship", "satellite": "sat"}.get(k, k)
    if k not in exporter.TRACK_KINDS:
        raise HTTPException(status_code=422, detail="kind must be ac, ship or sat")
    oid = obj_id.strip().lower()
    if k == "ac" and trackstore.normalize_hex(oid) is None:
        raise HTTPException(status_code=422, detail="an aircraft id is a 6-digit ICAO hex")
    if k in ("ship", "sat") and not oid.isdigit():
        raise HTTPException(status_code=422, detail="a ship id is its MMSI, a satellite's "
                                                    "its NORAD number")
    begin, stop = exporter.default_window(k, start, end)
    if begin > stop:
        raise HTTPException(status_code=422, detail="start must be before end")
    limit = exporter.SAT_MAX_S if k == "sat" else MAX_TRACK_S
    if stop - begin > limit:
        raise HTTPException(status_code=422, detail="at most 2 days for a satellite, 31 days "
                                                    "otherwise")
    exp = exporter.track_export(k, oid, begin, stop)
    return _file(exp, f, f"{k}-{oid}")


@router.get("/api/export/tracks",
            summary="Every archived aircraft or ship track inside a box, over a time span")
def export_tracks(
    kind: str = Query("ac", description="ac or ship"),
    start: float = Query(..., description="Unix seconds UTC"),
    end: float = Query(..., description="Unix seconds UTC; at most 24 h after start"),
    south: float = Query(-90.0, ge=-90.0, le=90.0),
    west: float = Query(-180.0, ge=-180.0, le=180.0),
    north: float = Query(90.0, ge=-90.0, le=90.0),
    east: float = Query(180.0, ge=-180.0, le=180.0),
    fmt: str = Query("kml", alias="format", description="csv, kml, geojson or gpx"),
) -> Response:
    """The playback window as a file: one track per object. A box with west greater
    than east crosses the antimeridian. OpenSky fixes and private aircraft are left out."""
    f = _format(fmt)
    k = {"aircraft": "ac", "vessel": "ship", "ships": "ship"}.get(kind.strip().lower(),
                                                                  kind.strip().lower())
    if k not in trackstore.KINDS:
        raise HTTPException(status_code=422, detail="kind must be ac or ship")
    if start > end:
        raise HTTPException(status_code=422, detail="start must be before end")
    if end - start > MAX_BOX_S:
        raise HTTPException(status_code=422, detail="at most 24 hours per box export")
    exp = exporter.archive_export(k, start, end, _box(south, west, north, east))
    return _file(exp, f, f"{k}-archive")


@router.get("/api/export/view", summary="The layers in view now as CSV, KML, GeoJSON or GPX")
async def export_view(
    layers: str = Query("aircraft,vessels,quakes,fires,conflict",
                        description="Comma list of aircraft, vessels, quakes, fires, "
                                    "conflict, history"),
    south: float = Query(-90.0, ge=-90.0, le=90.0),
    west: float = Query(-180.0, ge=-180.0, le=180.0),
    north: float = Query(90.0, ge=-90.0, le=90.0),
    east: float = Query(180.0, ge=-180.0, le=180.0),
    fmt: str = Query("geojson", alias="format", description="csv, kml, geojson or gpx"),
) -> Response:
    """Each feature carries ``source`` and ``licence``. OpenSky, DeepStateMap and ACLED
    are left out because their terms forbid passing their data on; the file says so."""
    f = _format(fmt)
    names = [n.strip().lower() for n in layers.split(",") if n.strip()]
    names = ["aircraft" if n in ("flights", "military") else
             "vessels" if n in ("ais", "maritime", "ships") else n for n in names]
    unknown = [n for n in names if n not in exporter.LAYERS]
    if unknown or not names:
        raise HTTPException(status_code=422,
                            detail="layers is a comma list of " + ", ".join(exporter.LAYERS))
    chosen = list(dict.fromkeys(names))
    exp = await exporter.view_export(chosen, _box(south, west, north, east))
    return _file(exp, f, "view-" + "-".join(chosen))
