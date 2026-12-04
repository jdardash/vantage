"""CZML export of tracked satellites and their conjunctions.

* GET /api/czml?norad_ids=25544,48274&hours=6&step_s=60&conjunctions=true[&start=ISO]

Each object is propagated with SGP4 (WGS72) on one shared step grid from
``start`` (default now, whole seconds) and converted to display geographic
coordinates with the app's one display conversion. Conjunctions are screened
among the listed objects only, with the standard pipeline. The answer is the
CZML packet list as a JSON attachment named ``vantage-<YYYYMMDDTHHMMZ>.czml``.

Limits: 1 to 50 ids (400 otherwise), ``hours`` in (0, 72], ``step_s`` in
[10, 600], at most 20,000 samples per track (400 above). Unknown ids answer 404
naming them.
"""

from __future__ import annotations

import math
from datetime import UTC, datetime, timedelta
from typing import Annotated, Any

import numpy as np
from fastapi import APIRouter, HTTPException, Query
from fastapi.responses import JSONResponse

from sda.czml import CzmlTrack, build_czml, export_filename
from sda.models import ConjunctionEvent
from sda.propagator import build_satrec, datetime_to_jd, propagate_at, propagate_catalog_numpy
from sda.routes.worldview import _RISK_COLORS, _teme_to_geographic
from sda.tle_store import TLEStore

router = APIRouter(tags=["WorldView"])

MAX_IDS = 50
MAX_HOURS = 72.0
MAX_SAMPLES = 20_000


def _tle_store() -> TLEStore:
    """The app-level TLE catalog (late import, as in routes/orbitviz.py)."""
    from sda.api import store

    return store


def _count(n: int, noun: str) -> str:
    return f"{n} {noun}" if n == 1 else f"{n} {noun}s"


def parse_ids(raw: str) -> list[int]:
    """Comma-separated NORAD ids, de-duplicated in order; 400 with a sentence otherwise."""
    ids: list[int] = []
    for part in raw.split(","):
        text = part.strip()
        if not text:
            continue
        if not text.isdigit():
            raise HTTPException(400, f"'{text[:20]}' is not a NORAD catalog number.")
        ids.append(int(text))
    ids = list(dict.fromkeys(ids))
    if not ids:
        raise HTTPException(400, "Give at least one NORAD id to export.")
    if len(ids) > MAX_IDS:
        raise HTTPException(
            400, f"{len(ids)} objects asked for; one export holds at most {MAX_IDS}."
        )
    return ids


def _sample_tracks(tles: list, start: datetime, hours: float, step_s: float) -> list[CzmlTrack]:
    positions, _vel, valid, times = propagate_catalog_numpy(tles, start, hours, step_s)
    jd_pairs = [datetime_to_jd(t) for t in times]
    offsets = [(t - start).total_seconds() for t in times]
    tracks: list[CzmlTrack] = []
    for i, tle in enumerate(tles):
        off: list[float] = []
        lons: list[float] = []
        lats: list[float] = []
        alts: list[float] = []
        for k in np.flatnonzero(valid[i]):
            x, y, z = positions[i, k]
            jd, fr = jd_pairs[k]
            lat, lon, alt_km = _teme_to_geographic(float(x), float(y), float(z), jd, fr)
            off.append(offsets[k])
            lons.append(lon)
            lats.append(lat)
            alts.append(alt_km * 1000.0)
        tracks.append(CzmlTrack(tle.norad_id, tle.name, off, lons, lats, alts))
    return tracks


def _event_dict(event: ConjunctionEvent, store: TLEStore) -> dict[str, Any] | None:
    """The fields of a globe conjunction event the CZML marker needs."""
    tle = store.get(event.primary)
    if tle is None:
        return None
    tca = event.tca if event.tca.tzinfo else event.tca.replace(tzinfo=UTC)
    try:
        sv = propagate_at(build_satrec(tle), tca)
    except RuntimeError:
        return None
    jd, fr = datetime_to_jd(tca)
    lat, lon, alt_km = _teme_to_geographic(*sv.position_km, jd, fr)
    risk = event.risk.value
    pc = event.collision_probability.probability if event.collision_probability else None
    return {
        "primary_norad_id": event.primary,
        "primary_name": event.primary_name,
        "secondary_norad_id": event.secondary,
        "secondary_name": event.secondary_name,
        "tca": tca.isoformat(),
        "risk": risk,
        "risk_color": _RISK_COLORS.get(risk, "#aaaaaa"),
        "miss_distance_km": event.miss_distance_km,
        "pc": pc,
        "co_orbiting": event.co_orbiting,
        "primary_position": {"lat": lat, "lon": lon, "alt_km": alt_km},
    }


@router.get(
    "/api/czml",
    summary="CZML export of satellite tracks and their conjunctions for any Cesium viewer",
)
def export_czml(
    norad_ids: str = Query(..., description="Comma-separated NORAD ids, 1 to 50"),
    hours: float = Query(6.0, gt=0.0, le=MAX_HOURS),
    step_s: float = Query(60.0, ge=10.0, le=600.0),
    conjunctions: bool = Query(True),
    start: Annotated[datetime | None, Query(description="ISO 8601, default now")] = None,
) -> JSONResponse:
    """Sampled tracks and conjunction markers as a downloadable CZML file.

    Positions are display geographic (degrees, metres), not CZML INERTIAL:
    that frame is ICRF, and SGP4's TEME differs from it by tens of km in LEO.
    """
    ids = parse_ids(norad_ids)
    samples = math.floor(hours * 3600.0 / step_s + 1e-9) + 1
    if samples > MAX_SAMPLES:
        raise HTTPException(
            400,
            f"{hours:g} h at {step_s:g} s steps is {samples} samples per track; "
            f"the limit is {MAX_SAMPLES}. Use a longer step or a shorter window.",
        )

    store = _tle_store()
    tles = [store.get(nid) for nid in ids]
    missing = [nid for nid, tle in zip(ids, tles, strict=True) if tle is None]
    if missing:
        listed = ", ".join(str(n) for n in missing)
        raise HTTPException(404, f"Not in the loaded catalog: {listed}.")
    found = [t for t in tles if t is not None]

    if start is None:
        start = datetime.now(UTC).replace(microsecond=0)
    elif start.tzinfo is None:
        start = start.replace(tzinfo=UTC)
    else:
        start = start.astimezone(UTC)

    tracks = _sample_tracks(found, start, hours, step_s)
    empty = [t.norad_id for t in tracks if not t.offsets_s]
    if len(empty) == len(tracks):
        listed = ", ".join(str(n) for n in empty)
        raise HTTPException(
            422, f"SGP4 could not place {listed} anywhere in this window (decayed elements?)."
        )
    end = start + timedelta(hours=hours)

    events: list[dict[str, Any]] = []
    if conjunctions and len(found) >= 2:
        from sda.conjunction import find_conjunctions

        for event in find_conjunctions(store, norad_ids=ids, hours=hours, start=start):
            row = _event_dict(event, store)
            if row is not None:
                events.append(row)

    name = "Vantage export: " + ", ".join(t.name or str(t.norad_id) for t in found[:3])
    if len(found) > 3:
        name += f" and {len(found) - 3} more"
    packets = build_czml(tracks, start, end, events, name=name)
    notes = [
        f"{_count(len(tracks) - len(empty), 'track')} sampled every {step_s:g} s over {hours:g} h "
        "with SGP4 (WGS72), in display geographic coordinates.",
        f"{_count(len(events), 'conjunction')} within 10 km among these objects."
        if conjunctions and len(found) >= 2 else "No conjunction screen in this export.",
    ]
    if empty:
        notes.append("Left out, SGP4 could not place them in this window: "
                     + ", ".join(str(n) for n in empty) + ".")
    packets[0]["description"] = " ".join(notes)
    filename = export_filename(start)
    return JSONResponse(
        packets,
        headers={"Content-Disposition": f'attachment; filename="{filename}"'},
    )
