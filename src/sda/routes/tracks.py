"""Track archive routes: one object's past track, a snapshot of any past minute, the span.

* GET /api/tracks/span                        what the archive holds, its size and limits
* GET /api/tracks/snapshot?kind=&t=&south=... every object's last fix at or before t
* GET /api/tracks/{kind}/{id}?start=&end=     one aircraft's or ship's track

``kind`` is ``ac`` (ICAO hex) or ``ship`` (MMSI). Everything reads
``sda.trackstore``, which is off unless SDA_TRACK_DIR is set; every answer then
carries a sentence saying so. A ship track falls back to the 12 hours kept in
memory by ``sda.vesselinfo`` when the archive is off. Coordinates are geodetic
degrees, altitudes metres, speeds knots, times unix seconds (UTC).
"""

from __future__ import annotations

import gzip
import json
import time
from typing import Any

from fastapi import APIRouter, HTTPException, Path, Query, Request
from fastapi.responses import Response

from sda import trackstore

router = APIRouter(tags=["Tracks"])

SNAPSHOT_FIELDS = ("id", "t", "lat", "lon", "alt_m", "spd", "hdg", "ground")
DEFAULT_TRACK_S = 24 * 3600.0
MAX_TRACK_S = 31 * 86400.0


def _json(payload: dict[str, Any], request: Request | None) -> Response:
    """Compact JSON, gzipped when the client accepts it (a global snapshot is large)."""
    body = json.dumps(payload, separators=(",", ":")).encode("utf-8")
    accepts = request is not None and "gzip" in (request.headers.get("accept-encoding") or "")
    if not accepts or len(body) < 2048:
        return Response(content=body, media_type="application/json")
    return Response(content=gzip.compress(body, compresslevel=5), media_type="application/json",
                    headers={"Content-Encoding": "gzip", "Vary": "Accept-Encoding"})


def _kind(kind: str) -> str:
    k = kind.strip().lower()
    if k in ("aircraft", "flight"):
        k = "ac"
    if k in ("vessel", "ships"):
        k = "ship"
    if k not in trackstore.KINDS:
        raise HTTPException(status_code=422, detail="kind must be ac or ship")
    return k


@router.get("/api/tracks/span", summary="What the track archive holds: span, size and limits")
def tracks_span() -> dict[str, Any]:
    """First and last fix per kind, the file size, the cap and the retention.

    ``ac`` and ``ship`` repeat ``span`` at the top level, the shape the plan names.
    """
    body = dict(trackstore.summary())
    span = body.get("span") or {}
    body["ac"] = span.get("ac")
    body["ship"] = span.get("ship")
    return body


@router.get("/api/tracks/snapshot",
            summary="Every archived aircraft or ship at a past moment, in a box")
def tracks_snapshot(
    request: Request,
    kind: str = Query("ac", description="ac or ship"),
    t: float = Query(..., description="Moment, unix seconds UTC"),
    south: float = Query(-90.0, ge=-90.0, le=90.0),
    west: float = Query(-180.0, ge=-180.0, le=180.0),
    north: float = Query(90.0, ge=-90.0, le=90.0),
    east: float = Query(180.0, ge=-180.0, le=180.0),
) -> Response:
    """Each object's last fix at or before ``t``, at most 120 s old, as packed rows.

    A box with west greater than east crosses the antimeridian.
    """
    k = _kind(kind)
    if north < south:
        raise HTTPException(status_code=422, detail="north must not be below south")
    base: dict[str, Any] = {"kind": k, "t": t, "fields": list(SNAPSHOT_FIELDS),
                            "window_s": trackstore.SNAPSHOT_WINDOW_S}
    if not trackstore.enabled():
        return _json({**base, "rows": [], "count": 0, "archive": False,
                      "note": trackstore.OFF_NOTE}, request)
    objs = trackstore.snapshot(k, t, south, west, north, east)
    rows = [[o[f] for f in SNAPSHOT_FIELDS] for o in objs]
    note = "" if rows else (
        "Nothing archived in this box within two minutes before that moment.")
    return _json({**base, "rows": rows, "count": len(rows), "archive": True, "note": note,
                  "source": "Local track archive (OpenSky, adsb.lol, AISStream)"}, request)


@router.get("/api/tracks/{kind}/{obj_id}", summary="One aircraft's or ship's archived track")
def tracks_one(
    request: Request,
    kind: str = Path(..., description="ac or ship"),
    obj_id: str = Path(..., min_length=1, max_length=16, description="ICAO hex or MMSI"),
    start: float | None = Query(None, description="Unix seconds UTC; default end minus 24 h"),
    end: float | None = Query(None, description="Unix seconds UTC; default now"),
) -> Response:
    """Fixes ``{t, lat, lon, alt_m, spd, hdg, ground}`` oldest first, at most one a minute."""
    k = _kind(kind)
    oid = obj_id.strip().lower()
    stop = time.time() if end is None else end
    begin = stop - DEFAULT_TRACK_S if start is None else start
    if begin > stop:
        raise HTTPException(status_code=422, detail="start must be before end")
    if stop - begin > MAX_TRACK_S:
        raise HTTPException(status_code=422, detail="at most 31 days per request")
    out: dict[str, Any] = {"kind": k, "id": oid, "start": begin, "end": stop,
                           "archive": trackstore.enabled(), "source": "", "note": ""}
    if k == "ac":
        if trackstore.normalize_hex(oid) is None:
            raise HTTPException(status_code=422, detail="an aircraft id is a 6-digit ICAO hex")
        from sda import aviation

        known = aviation.state().store.get(oid)
        s = trackstore.store()
        if (known and known.get("private")) or (s is not None and s.is_private_hex(oid)):
            return _json({**out, "points": [], "count": 0, "private": True,
                          "note": trackstore.PRIVATE_NOTE}, request)
        if s is None:
            return _json({**out, "points": [], "count": 0, "note": trackstore.OFF_NOTE},
                         request)
        points = trackstore.track(k, oid, begin, stop)
        out["source"] = "Local track archive (OpenSky, adsb.lol)"
    else:
        if not oid.isdigit():
            raise HTTPException(status_code=422, detail="a ship id is its MMSI")
        from sda import vesselinfo

        rows, where = vesselinfo.positions(oid, begin, stop)
        points = [{"t": r["t"], "lat": r["lat"], "lon": r["lon"], "alt_m": None,
                   "spd": r.get("spd", r.get("sog_kn")), "hdg": r.get("hdg"),
                   "ground": bool(r.get("ground", False))} for r in rows]
        if where == "archive":
            out["source"] = "Local track archive (AISStream)"
        else:
            out["source"] = "AISStream positions held in memory (12 h, one every 5 min)"
            if not trackstore.enabled():
                out["note"] = trackstore.OFF_NOTE
    if not points and not out["note"]:
        out["note"] = "No fixes archived for this object in that time."
    return _json({**out, "points": points, "count": len(points)}, request)
