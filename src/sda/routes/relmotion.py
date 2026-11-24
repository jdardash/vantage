"""Relative motion, Clohessy-Wiltshire tradespace and neighbours routes.

The physics lives in :mod:`sda.relmotion` (RIC frame, CW, checks against SGP4)
and :mod:`sda.proximity` (neighbours on the conjunction screen's gate). Every
answer that uses CW says how far CW drifts from SGP4 over its own span and is
marked a guide when that drift exceeds max(0.1 km, 10% of the miss).

The catalog is the app-level store, resolved lazily as in routes/passes.py.
"""

from __future__ import annotations

import math
import threading
import time
from datetime import UTC, datetime, timedelta
from typing import Annotated, Any

import numpy as np
from fastapi import APIRouter, HTTPException, Query
from pydantic import BaseModel, Field
from sgp4.api import Satrec

from sda.models import TLERecord
from sda.propagator import build_satrec
from sda.proximity import neighbours
from sda.relmotion import (
    _ric_arrays,
    burn_deviation_km,
    cw_deviation_km,
    cw_tradespace,
    cw_valid,
    guide_limit_km,
    linear_miss_km,
    max_tca_shift_s,
    mean_motion_rad_s,
    sgp4_states,
    straight_line_deviation_km,
)
from sda.tle_store import TLEStore

router = APIRouter(tags=["Relative motion"])

MAX_SPAN_MINUTES = 360.0
MAX_LEAD_HOURS = 48.0
MAX_DV_M_S = 10.0
MAX_PROXIMITY_HOURS = 24.0
MAX_PROXIMITY_RADIUS_KM = 200.0
# A straight-line encounter is not checked past this TCA shift; beyond it the
# tradespace is a guide outright (a crawl, not a crossing).
MAX_TCA_SHIFT_S = 3600.0
# Elements further than this from the evaluation time make every figure a
# guide: SGP4 error grows to kilometres within days (Vallado 2013, ch. 9).
STALE_ELEMENTS_DAYS = 14.0

TRADESPACE_NOTE = (
    "Clohessy-Wiltshire, one impulsive burn on the primary. A guide for comparing "
    "options, not a maneuver plan."
)
FRAME_NOTE = (
    "Secondary minus primary from SGP4 (WGS72), on the primary's RIC axes: R radial, "
    "I in-track, C cross-track."
)

PROXIMITY_TTL_S = 600.0
_proximity_cache: dict[tuple[int, str, float, float], tuple[float, dict[str, Any]]] = {}
_proximity_lock = threading.Lock()


def _store() -> TLEStore:
    """The app-level TLE catalog (late import, as in routes/analysis.py)."""
    from sda.api import store

    return store


def _require(norad_id: int) -> TLERecord:
    tle = _store().get(norad_id)
    if tle is None:
        raise HTTPException(status_code=404, detail=f"Satellite {norad_id} not found")
    return tle


def _pair(primary: int, secondary: int) -> tuple[TLERecord, TLERecord]:
    if primary == secondary:
        raise HTTPException(status_code=400, detail="Pick two different objects")
    return _require(primary), _require(secondary)


def _utc(when: datetime) -> datetime:
    return when if when.tzinfo is not None else when.replace(tzinfo=UTC)


def _num(value: float, places: int = 6) -> float | None:
    """JSON-safe rounding; an infinite or NaN value becomes null."""
    return round(float(value), places) if math.isfinite(value) else None


def _states_or_422(
    sat: Satrec, tle: TLERecord, start: datetime, offsets: np.ndarray
) -> tuple[np.ndarray, np.ndarray]:
    r, v, ok = sgp4_states(sat, start, offsets)
    if not np.all(ok):
        raise HTTPException(
            status_code=422,
            detail=(
                f"SGP4 cannot place {tle.name} ({tle.norad_id}) over the whole span: its "
                "elements break down there. Pick a time closer to their epoch."
            ),
        )
    return r, v


def _drift_sentence(deviation_km: float, valid: bool, where: str) -> str:
    if not math.isfinite(deviation_km):
        return (
            f"SGP4 could not follow the objects over {where}, so Clohessy-Wiltshire "
            "cannot be checked. Treat this as a guide only."
        )
    text = f"Clohessy-Wiltshire drifts {deviation_km:.2f} km from SGP4 over {where}"
    return text + ("." if valid else ", so the CW figures are a guide only.")


def _element_ages(tle_p: TLERecord, tle_s: TLERecord, when: datetime) -> dict[str, Any]:
    """Days from each object's TLE epoch to ``when`` and whether that makes a guide.

    Positive means the elements are older than ``when``; either sign counts
    against the limit, since SGP4 degrades both ways from the epoch.
    """
    ages = [(when - _utc(t.epoch)).total_seconds() / 86400.0 for t in (tle_p, tle_s)]
    stale = [t for t, age in zip((tle_p, tle_s), ages, strict=True)
             if abs(age) > STALE_ELEMENTS_DAYS]
    sentence = ""
    if stale:
        names = " and ".join(
            f"{t.name} ({abs(a):.1f} days)" for t, a in zip((tle_p, tle_s), ages, strict=True)
            if t in stale
        )
        sentence = (
            f"The elements of {names} are more than {STALE_ELEMENTS_DAYS:g} days from this "
            "time, so SGP4 may be kilometres off and every figure here is a guide only."
        )
    return {
        "primary_age_days": round(ages[0], 3),
        "secondary_age_days": round(ages[1], 3),
        "limit_days": STALE_ELEMENTS_DAYS,
        "stale": bool(stale),
        "sentence": sentence,
    }


# ---------------------------------------------------------------------------
# Relative motion
# ---------------------------------------------------------------------------


class RelativeMotionRequest(BaseModel):
    primary: int
    secondary: int
    center: datetime
    span_minutes: float = Field(30.0, gt=0.0, le=MAX_SPAN_MINUTES)
    step_s: float = Field(10.0, ge=5.0, le=120.0)


@router.post("/api/relative-motion")
def relative_motion(req: RelativeMotionRequest) -> dict[str, Any]:
    """The secondary's path around the primary in RIC over a span centred on ``center``.

    ``points[].t`` is seconds from ``center``. ``cw`` compares a CW prediction
    seeded at the span's start with SGP4 over the whole span.
    """
    tle_p, tle_s = _pair(req.primary, req.secondary)
    center = _utc(req.center)
    span_s = req.span_minutes * 60.0
    count = max(1, math.ceil(span_s / req.step_s - 1e-9))
    offsets = np.linspace(0.0, span_s, count + 1)
    start = center - timedelta(seconds=span_s / 2.0)
    sat_p, sat_s = build_satrec(tle_p), build_satrec(tle_s)

    rp, vp = _states_or_422(sat_p, tle_p, start, offsets)
    rs, vs = _states_or_422(sat_s, tle_s, start, offsets)
    rho, _ = _ric_arrays(rp, vp, rs, vs)
    zero = np.zeros(1)
    cp, cvp = _states_or_422(sat_p, tle_p, center, zero)
    cs, cvs = _states_or_422(sat_s, tle_s, center, zero)
    rho_c, rate_c = _ric_arrays(cp, cvp, cs, cvs)

    ranges = np.linalg.norm(rho, axis=1)
    nearest = int(np.argmin(ranges))
    miss_km = float(ranges[nearest])
    deviation = cw_deviation_km(sat_p, sat_s, start, span_s, req.step_s)
    valid = cw_valid(deviation, miss_km)
    t_rel = offsets - span_s / 2.0
    centre_range = float(np.linalg.norm(rho_c[0]))
    elements = _element_ages(tle_p, tle_s, center)
    return {
        "primary": {"norad_id": tle_p.norad_id, "name": tle_p.name},
        "secondary": {"norad_id": tle_s.norad_id, "name": tle_s.name},
        "center": center.isoformat(),
        "frame": "RIC",
        "units": "km",
        "frame_note": FRAME_NOTE,
        "points": [
            {"t": round(float(t), 3), "r": round(float(p[0]), 6), "i": round(float(p[1]), 6),
             "c": round(float(p[2]), 6)}
            for t, p in zip(t_rel, rho, strict=True)
        ],
        "at_center": {
            "r": round(float(rho_c[0][0]), 6), "i": round(float(rho_c[0][1]), 6),
            "c": round(float(rho_c[0][2]), 6),
            "range_km": round(centre_range, 6),
            "range_rate_km_s": round(float(rho_c[0] @ rate_c[0]) / max(centre_range, 1e-12), 6),
            "relative_speed_km_s": round(float(np.linalg.norm(cvs[0] - cvp[0])), 6),
        },
        "closest_in_span": {"t": round(float(t_rel[nearest]), 3), "range_km": round(miss_km, 6)},
        "cw": {
            "deviation_km": _num(deviation),
            "limit_km": round(guide_limit_km(miss_km), 6),
            "valid": valid,
            "span_s": span_s,
            "sentence": _drift_sentence(deviation, valid, "this span"),
        },
        "elements": elements,
        "guide": not valid or elements["stale"],
        "source": "SGP4 (WGS72) for both objects; CW per Clohessy and Wiltshire 1960, "
                  "Vallado 2013 eq. 6-66.",
    }


# ---------------------------------------------------------------------------
# Tradespace
# ---------------------------------------------------------------------------

LeadHours = Annotated[float, Field(gt=0.0, le=MAX_LEAD_HOURS)]
DeltaV = Annotated[float, Field(gt=0.0, le=MAX_DV_M_S)]


class TradespaceRequest(BaseModel):
    primary: int
    secondary: int
    tca: datetime
    lead_hours: list[LeadHours] = Field(
        default_factory=lambda: [0.5, 1.0, 2.0, 6.0, 12.0], min_length=1, max_length=8
    )
    dv_m_s: list[DeltaV] = Field(
        default_factory=lambda: [0.01, 0.05, 0.1, 0.5, 1.0], min_length=1, max_length=8
    )


@router.post("/api/cw-tradespace")
def tradespace(req: TradespaceRequest) -> dict[str, Any]:
    """Miss after one impulsive burn on the primary, per lead, size, axis and sign.

    The miss before and after is the closest approach of the straight-line
    encounter through ``tca`` (``sda.relmotion._burn_effect``). Two checks
    against SGP4 decide whether the table is more than a guide: CW's drift for
    the separation the largest burn produces over each lead
    (``burn_deviation_km``), and the straight-line encounter over the largest
    TCA shift any row implies (``straight_line_deviation_km``).
    """
    tle_p, tle_s = _pair(req.primary, req.secondary)
    tca = _utc(req.tca)
    sat_p, sat_s = build_satrec(tle_p), build_satrec(tle_s)
    zero = np.zeros(1)
    rp, vp = _states_or_422(sat_p, tle_p, tca, zero)
    rs, vs = _states_or_422(sat_s, tle_s, tca, zero)
    rho, _ = _ric_arrays(rp, vp, rs, vs)
    miss_ric = rho[0]
    # Inertial relative velocity on the primary's RIC axes at TCA.
    radial = rp[0] / np.linalg.norm(rp[0])
    normal = np.cross(rp[0], vp[0])
    normal = normal / np.linalg.norm(normal)
    basis = np.vstack([radial, np.cross(normal, radial), normal])
    vrel_ric = basis @ (vs[0] - vp[0])

    n = mean_motion_rad_s(sat_p)
    leads = sorted({float(h) for h in req.lead_hours})
    sizes = sorted({float(d) for d in req.dv_m_s})
    lead_s = [h * 3600.0 for h in leads]
    miss_before = linear_miss_km(miss_ric, vrel_ric)
    limit = guide_limit_km(miss_before)

    per_lead: list[dict[str, Any]] = []
    lead_ok: dict[float, bool] = {}
    worst = 0.0
    for hours, seconds in zip(leads, lead_s, strict=True):
        dev = burn_deviation_km(sat_p, tca - timedelta(seconds=seconds), seconds, max(sizes))
        ok = cw_valid(dev, miss_before)
        lead_ok[seconds] = ok
        worst = dev if not math.isfinite(dev) else max(worst, dev)
        per_lead.append({"lead_hours": hours, "deviation_km": _num(dev), "valid": ok})
    cw_ok = all(lead_ok.values())

    shift = max_tca_shift_s(miss_ric, n, lead_s, sizes, vrel_ric)
    line_dev = (
        straight_line_deviation_km(sat_p, sat_s, tca, shift)
        if shift <= MAX_TCA_SHIFT_S else math.inf
    )
    line_ok = cw_valid(line_dev, miss_before)

    rows = cw_tradespace(miss_ric, n, lead_s, sizes, rel_vel_ric_km_s=vrel_ric)
    elements = _element_ages(tle_p, tle_s, tca)
    longest = f"the longest lead ({leads[-1]:g} h)"
    return {
        "primary": {"norad_id": tle_p.norad_id, "name": tle_p.name},
        "secondary": {"norad_id": tle_s.norad_id, "name": tle_s.name},
        "tca": tca.isoformat(),
        "miss_km_before": round(miss_before, 6),
        "range_at_tca_km": round(float(np.linalg.norm(miss_ric)), 6),
        "miss_ric_km": {"r": round(float(miss_ric[0]), 6), "i": round(float(miss_ric[1]), 6),
                        "c": round(float(miss_ric[2]), 6)},
        "relative_speed_km_s": round(float(np.linalg.norm(vrel_ric)), 6),
        "rows": [
            {"lead_hours": round(r.lead_s / 3600.0, 6), "axis": r.axis, "sign": r.sign,
             "dv_m_s": r.dv_m_s, "miss_km": round(r.miss_km, 6),
             "valid": lead_ok[r.lead_s] and line_ok}
            for r in rows
        ],
        "cw": {
            "deviation_km": _num(worst),
            "limit_km": round(limit, 6),
            "valid": cw_ok,
            "per_lead": per_lead,
            "method": (
                f"SGP4 orbits {max(sizes):g} m/s away from the primary (along-track and "
                "cross-track) seeded into CW at each burn time"
            ),
            "sentence": _drift_sentence(worst, cw_ok, longest),
        },
        "encounter": {
            "model": "straight line through TCA",
            "tca_shift_s": _num(shift, 3),
            "deviation_km": _num(line_dev),
            "valid": line_ok,
        },
        "elements": elements,
        "guide": not (cw_ok and line_ok) or elements["stale"],
        "note": TRADESPACE_NOTE,
    }


# ---------------------------------------------------------------------------
# Neighbours
# ---------------------------------------------------------------------------


@router.get("/api/proximity/{norad_id}")
def proximity(
    norad_id: int,
    hours: Annotated[float, Query(gt=0.0, le=MAX_PROXIMITY_HOURS)] = 6.0,
    radius_km: Annotated[float, Query(gt=0.0, le=MAX_PROXIMITY_RADIUS_KM)] = 50.0,
    start: datetime | None = None,
) -> dict[str, Any]:
    """Every catalog object within ``radius_km`` of ``norad_id`` in the window.

    Screens the whole catalog (several seconds on 30,000 objects); answers are
    kept for ten minutes per object, minute, window and radius, and one search
    runs at a time: a request that arrives while another search runs gets a
    429 with a sentence rather than holding a worker until the first finishes.
    """
    tle = _require(norad_id)
    begin = _utc(start) if start is not None else datetime.now(UTC)
    begin = begin.replace(second=0, microsecond=0)
    key = (norad_id, begin.isoformat(), float(hours), float(radius_km))
    cached = _proximity_cache.get(key)
    if cached is not None and cached[0] > time.monotonic():
        return cached[1]

    if not _proximity_lock.acquire(blocking=False):
        raise HTTPException(
            status_code=429,
            detail="Another neighbours search is running. Try again in a minute.",
        )
    try:
        cached = _proximity_cache.get(key)
        if cached is not None and cached[0] > time.monotonic():
            return cached[1]
        result = neighbours(_store(), norad_id, start=begin, hours=hours, radius_km=radius_km)
    finally:
        _proximity_lock.release()

    hits = [
        {
            "norad_id": h.norad_id,
            "name": h.name,
            "tca": h.tca.isoformat(),
            "range_km": round(h.range_km, 4),
            "ric_km": {"r": _num(h.ric_km[0], 4), "i": _num(h.ric_km[1], 4),
                       "c": _num(h.ric_km[2], 4)},
            "relative_velocity_km_s": round(h.relative_velocity_km_s, 4),
            "co_located": h.range_km < 1e-3 and h.relative_velocity_km_s < 1e-6,
        }
        for h in result.hits
    ]
    note = (
        f"Every object that comes within {radius_km:g} km of {tle.name} in {hours:g} h "
        f"from {begin:%Y-%m-%d %H:%M} UTC, from SGP4 on the whole catalog through the "
        "conjunction screen's gate."
    )
    if result.truncated:
        note += (
            f" {result.passed_gate} objects passed the coarse gate, more than are refined "
            f"at once; only the {result.candidates} closest were checked, so this list "
            "is incomplete."
        )
        if result.unscreenable:
            note += (
                f" {result.unscreenable} of those could not be placed by SGP4 somewhere "
                "in the window; they rank after every object the gate could measure, so "
                "they are the first left out."
            )
    payload: dict[str, Any] = {
        "primary": {"norad_id": norad_id, "name": tle.name},
        "start": begin.isoformat(),
        "hours": hours,
        "radius_km": radius_km,
        "candidates": result.candidates,
        "truncated": result.truncated,
        "hits": hits,
        "note": note,
    }
    if len(_proximity_cache) > 32:
        _proximity_cache.clear()
    _proximity_cache[key] = (time.monotonic() + PROXIMITY_TTL_S, payload)
    return payload
