"""Neighbours: every catalog object that comes within a radius of one primary.

Two phases, both on the conjunction screen's reviewed parts (``sda.conjunction``;
nothing here re-derives a bound):

1. One-against-all chord gate. The catalog is propagated on the screen's own
   coarse grid (``_coarse_grid``: SGP4, WGS72, (jd, fr) pairs, one extra sample
   each side), unphysical states are dropped (``_drop_unphysical_states``) and
   each object's non-point-mass acceleration is estimated exactly as the screen
   does. For every object and interval the chord closest approach of the
   relative position to the primary (``_chord_closest_approach``) is compared
   with the pair's gate, radius plus ``coarse_gate_allowance_km`` (through
   ``_pair_gate_km``). An object is kept when any interval passes, and also
   whenever the primary or the object has an invalid sample on an interval
   (the gate cannot be evaluated there, so the screen's own validity-boundary
   test in phase 2 decides). The kept set is therefore a superset of the
   primary's pairs the full screen would keep.
2. Refinement by ``find_conjunctions`` on each pair [primary, kept object] with
   the radius as the threshold: the full sound screen plus 1 s refinement and
   sub-second polish. The screen is pairwise (gate, shell prefilter, validity
   anchors), so a pair gets the same events here as in one call over
   [primary, *kept]; calling per pair skips refining the kept objects against
   each other, which in a crowded shell was two thirds of the work (ISS, 50 km,
   6 h, 2026-11-23: 735 encounters refined in one call, about 250 involve the
   primary). One hit per neighbour, its smallest range.

When more than ``max_candidates`` objects pass phase 1 the closest
``max_candidates`` (by chord distance) are refined and the result says
``truncated``: the list is then incomplete and must say so on screen. Objects
the gate could not evaluate (margin -inf) rank after every finite margin, so
they never take a refinement slot from a real close approach; ``passed_gate``
and ``unscreenable`` count what passed so the note can say what was dropped.

The per-pair ``find_conjunctions`` calls pass ``record_history=False``: these
sub-screens never enter the shared history behind GET /conjunctions/history.
"""

from __future__ import annotations

import math
from dataclasses import dataclass
from datetime import UTC, datetime

import numpy as np

from sda.conjunction import (
    _MAX_COARSE_STEP_SECONDS,
    _chord_closest_approach,
    _coarse_grid,
    _drop_unphysical_states,
    _interval_displacement_km,
    _non_point_mass_accel_km_s2,
    _pair_gate_km,
    find_conjunctions,
)
from sda.models import TLERecord
from sda.propagator import build_satrec, propagate_at
from sda.relmotion import relative_ric
from sda.tle_store import TLEStore

# Object-samples propagated per block in phase 1 (positions and velocities of
# about 2.0e6 states is roughly 100 MB of float64 at its peak).
_BLOCK_STATES = 2_000_000

__all__ = ["ProximityHit", "ProximityResult", "neighbours"]


@dataclass(frozen=True)
class ProximityHit:
    norad_id: int
    name: str
    tca: datetime
    range_km: float
    ric_km: tuple[float, float, float]
    relative_velocity_km_s: float


@dataclass(frozen=True)
class ProximityResult:
    primary: int
    hits: list[ProximityHit]
    candidates: int
    truncated: bool
    passed_gate: int = 0
    unscreenable: int = 0


def _gate_block(
    tles: list[TLERecord], start: datetime, hours: float, radius_km: float, step_s: float
) -> np.ndarray:
    """Phase 1 for one block whose first entry is the primary.

    Returns, per other object, the smallest chord distance minus its gate over
    the window (<= 0 passes), or -inf where the gate cannot be evaluated on
    some interval (an invalid sample of either object).
    """
    positions_ext, valid_ext, _times, interval_s = _coarse_grid(tles, start, hours, step_s)
    valid_ext = _drop_unphysical_states(positions_ext, valid_ext, interval_s)
    accel = _non_point_mass_accel_km_s2(positions_ext, valid_ext, interval_s)
    positions = positions_ext[:, 1:-1]
    valid = valid_ext[:, 1:-1]
    displacement = _interval_displacement_km(positions, valid)

    rel = positions[1:] - positions[0][None, :, :]
    with np.errstate(invalid="ignore", over="ignore"):
        dist, _ = _chord_closest_approach(rel[:, :-1, :], rel[:, 1:, :])
    gates = _pair_gate_km(
        radius_km, interval_s,
        np.broadcast_to(displacement[0], displacement[1:].shape), displacement[1:],
        np.broadcast_to(accel[0], accel[1:].shape), accel[1:],
    )
    both_ok = (
        valid[1:, :-1] & valid[1:, 1:] & valid[0][None, :-1] & valid[0][None, 1:]
    )
    with np.errstate(invalid="ignore"):
        margin = np.where(both_ok & np.isfinite(dist), dist - gates, np.inf)
    best = margin.min(axis=1, initial=np.inf)
    unscreenable = np.any(~both_ok, axis=1)
    return np.where(unscreenable, -np.inf, best)


def neighbours(
    store: TLEStore,
    norad_id: int,
    *,
    start: datetime,
    hours: float = 6.0,
    radius_km: float = 50.0,
    step_s: float = 60.0,
    max_candidates: int = 500,
) -> ProximityResult:
    """Every object that comes within ``radius_km`` of ``norad_id`` in the window.

    Raises KeyError when the primary is not in the store and ValueError for a
    window, radius or step the screen cannot cover soundly.
    """
    primary = store.get(norad_id)
    if primary is None:
        raise KeyError(norad_id)
    if not (hours > 0.0 and math.isfinite(hours)):
        raise ValueError("hours must be positive")
    if not (radius_km > 0.0 and math.isfinite(radius_km)):
        raise ValueError("radius_km must be positive")
    if not 0.0 < step_s <= _MAX_COARSE_STEP_SECONDS:
        raise ValueError(f"step_s must be in (0, {_MAX_COARSE_STEP_SECONDS:g}] s")
    if start.tzinfo is None:
        start = start.replace(tzinfo=UTC)

    others = [t for t in store.get_all() if t.norad_id != norad_id]
    n_samples = math.ceil(hours * 3600.0 / step_s) + 4
    block = max(1, _BLOCK_STATES // n_samples - 1)
    margins: list[np.ndarray] = []
    for lo in range(0, len(others), block):
        chunk = others[lo : lo + block]
        margins.append(_gate_block([primary, *chunk], start, hours, radius_km, step_s))
    margin = np.concatenate(margins) if margins else np.zeros(0)

    passing = np.nonzero(margin <= 0.0)[0]
    passed_gate = int(passing.size)
    unscreenable = int(np.count_nonzero(np.isneginf(margin[passing])))
    truncated = passing.size > max_candidates
    if truncated:
        # -inf means "could not evaluate", not "closest": rank those last.
        rank = np.where(np.isneginf(margin[passing]), np.inf, margin[passing])
        order = np.argsort(rank, kind="stable")
        passing = passing[order[:max_candidates]]
    kept = [others[i].norad_id for i in passing.tolist()]
    if not kept:
        return ProximityResult(norad_id, [], 0, False, passed_gate, unscreenable)

    events = [
        event
        for other_id in kept
        for event in find_conjunctions(
            store, norad_ids=[norad_id, other_id], hours=hours, threshold_km=radius_km,
            start=start, compute_probability=False, record_history=False,
        )
    ]
    best: dict[int, tuple[float, datetime, float]] = {}
    for event in events:
        if norad_id not in (event.primary, event.secondary):
            continue
        other = event.secondary if event.primary == norad_id else event.primary
        seen = best.get(other)
        if seen is None or event.miss_distance_km < seen[0]:
            best[other] = (event.miss_distance_km, event.tca, event.relative_velocity_km_s)

    primary_sat = build_satrec(primary)
    hits: list[ProximityHit] = []
    for other, (range_km, tca, vrel) in best.items():
        tle = store.get(other)
        name = tle.name if tle is not None else str(other)
        ric: tuple[float, float, float] = (math.nan, math.nan, math.nan)
        if tle is not None:
            try:
                rho, _ = relative_ric(
                    propagate_at(primary_sat, tca), propagate_at(build_satrec(tle), tca)
                )
                ric = (float(rho[0]), float(rho[1]), float(rho[2]))
            except RuntimeError:
                pass
        hits.append(ProximityHit(other, name, tca, float(range_km), ric, float(vrel)))
    hits.sort(key=lambda h: (h.range_km, h.norad_id))
    return ProximityResult(
        norad_id, hits, len(kept), bool(truncated), passed_gate, unscreenable
    )
