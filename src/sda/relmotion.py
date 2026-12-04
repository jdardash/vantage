"""Relative motion in the RIC frame and a Clohessy-Wiltshire maneuver tradespace.

Frames and units. Every state comes from SGP4 under WGS72 in the inertial frame
SGP4 produces (TEME, km and km/s). The RIC frame is the primary's local frame:
R radial (r / |r|), C cross-track (orbit normal, (r x v) / |r x v|) and I
in-track (C x R), so for a circular orbit I points along the velocity. The
relative position is secondary minus primary, resolved on those axes.

Clohessy-Wiltshire. The linearised equations of motion of a body near a
reference on a circular orbit of mean motion n (Clohessy and Wiltshire, "Terminal
Guidance System for Satellite Rendezvous", J. Aerospace Sci. 27(9), 1960;
Vallado, "Fundamentals of Astrodynamics and Applications", 4th ed. 2013,
section 6.8, eq. 6-66), with x radial, y along-track and z cross-track:

    x(t) = (4 - 3c) x0 + s/n vx0 + 2/n (1 - c) vy0
    y(t) = 6 (s - nt) x0 + y0 - 2/n (1 - c) vx0 + (4s - 3nt)/n vy0
    z(t) = c z0 + s/n vz0

with c = cos(nt), s = sin(nt), rates taken in the rotating frame. They hold
while the separation is small against the orbit radius, the reference orbit is
near circular and the span is short enough that J2 and drag do not separate the
two paths. None of that is assumed here: every answer is checked against SGP4
over its own span (``cw_deviation_km``, ``burn_deviation_km``) and called a guide
when CW drifts further than ``guide_limit_km`` of the miss.

The tradespace models one impulsive burn on the primary. It is a guide for
comparing options, never a maneuver plan: no covariance, no Pc, no screening of
the post-burn orbit against the rest of the catalog.
"""

from __future__ import annotations

import math
from collections.abc import Sequence
from dataclasses import dataclass
from datetime import datetime, timedelta

import numpy as np
from sgp4.api import WGS72, Satrec

from sda.constants import EARTH_MU_KM3_S2
from sda.models import StateVector
from sda.propagator import datetime_to_jd

AXES = ("R", "I", "C")

# Julian date of the SGP4 element epoch origin (1949 December 31 00:00 UT).
_SGP4_EPOCH_ORIGIN_JD = 2433281.5

# A CW answer is a guide once it drifts from SGP4 by more than this, or by more
# than GUIDE_FRACTION of the miss, whichever is larger.
GUIDE_FLOOR_KM = 0.1
GUIDE_FRACTION = 0.1


def guide_limit_km(miss_km: float) -> float:
    """Largest CW-to-SGP4 drift at which a result is still more than a guide."""
    return max(GUIDE_FLOOR_KM, GUIDE_FRACTION * abs(float(miss_km)))


def cw_valid(deviation_km: float, miss_km: float) -> bool:
    """True when CW stays within ``guide_limit_km(miss_km)`` of SGP4."""
    return bool(math.isfinite(deviation_km) and deviation_km <= guide_limit_km(miss_km))


# --------------------------------------------------------------------------- #
# RIC frame
# --------------------------------------------------------------------------- #


def ric_basis(r_km: np.ndarray, v_km_s: np.ndarray) -> np.ndarray:
    """3x3 rotation whose rows are R, I, C for the state (r, v).

    R = r / |r|, C = (r x v) / |r x v|, I = C x R (Vallado 2013, section 3.3,
    the RSW frame). ``basis @ vector`` resolves an inertial vector on RIC.
    """
    r = np.asarray(r_km, dtype=np.float64)
    v = np.asarray(v_km_s, dtype=np.float64)
    radial = r / np.linalg.norm(r)
    h = np.cross(r, v)
    cross = h / np.linalg.norm(h)
    in_track = np.cross(cross, radial)
    return np.vstack([radial, in_track, cross])


def _ric_arrays(
    rp: np.ndarray, vp: np.ndarray, rs: np.ndarray, vs: np.ndarray
) -> tuple[np.ndarray, np.ndarray]:
    """Vectorised ``relative_ric`` over (k, 3) arrays."""
    radial = rp / np.linalg.norm(rp, axis=1)[:, None]
    h = np.cross(rp, vp)
    cross = h / np.linalg.norm(h, axis=1)[:, None]
    in_track = np.cross(cross, radial)
    basis = np.stack([radial, in_track, cross], axis=1)  # (k, 3, 3), rows R, I, C
    drho = rs - rp
    dv = vs - vp
    omega = h / np.sum(rp * rp, axis=1)[:, None]
    rate = dv - np.cross(omega, drho)
    rho_ric = np.einsum("kij,kj->ki", basis, drho)
    rate_ric = np.einsum("kij,kj->ki", basis, rate)
    return rho_ric, rate_ric


def relative_ric(primary: StateVector, secondary: StateVector) -> tuple[np.ndarray, np.ndarray]:
    """Secondary minus primary in the primary's RIC frame, km and km/s.

    The rate is taken in the rotating frame: drho - omega x rho with
    omega = (r x v) / |r|^2, the primary's instantaneous orbital rate, so a
    secondary holding station on the primary's orbit shows a zero rate.
    """
    rp = np.asarray(primary.position_km, dtype=np.float64)[None, :]
    vp = np.asarray(primary.velocity_km_s, dtype=np.float64)[None, :]
    rs = np.asarray(secondary.position_km, dtype=np.float64)[None, :]
    vs = np.asarray(secondary.velocity_km_s, dtype=np.float64)[None, :]
    rho, rate = _ric_arrays(rp, vp, rs, vs)
    return rho[0], rate[0]


def inertial_velocity_ric(primary: StateVector, secondary: StateVector) -> np.ndarray:
    """Inertial relative velocity (secondary minus primary) resolved on the primary's RIC axes."""
    basis = ric_basis(np.asarray(primary.position_km), np.asarray(primary.velocity_km_s))
    dv = np.asarray(secondary.velocity_km_s, dtype=np.float64) - np.asarray(
        primary.velocity_km_s, dtype=np.float64
    )
    return np.asarray(basis @ dv)


# --------------------------------------------------------------------------- #
# Clohessy-Wiltshire
# --------------------------------------------------------------------------- #


def _cw_blocks(n: float, t: np.ndarray) -> tuple[np.ndarray, np.ndarray, np.ndarray, np.ndarray]:
    """CW state transition blocks Phi_rr, Phi_rv, Phi_vr, Phi_vv, each (k, 3, 3).

    Vallado 2013, eq. 6-66; x radial, y along-track, z cross-track.
    """
    t = np.atleast_1d(np.asarray(t, dtype=np.float64))
    nt = n * t
    c, s = np.cos(nt), np.sin(nt)
    k = t.size
    rr = np.zeros((k, 3, 3))
    rv = np.zeros((k, 3, 3))
    vr = np.zeros((k, 3, 3))
    vv = np.zeros((k, 3, 3))
    rr[:, 0, 0] = 4.0 - 3.0 * c
    rr[:, 1, 0] = 6.0 * (s - nt)
    rr[:, 1, 1] = 1.0
    rr[:, 2, 2] = c
    rv[:, 0, 0] = s / n
    rv[:, 0, 1] = 2.0 * (1.0 - c) / n
    rv[:, 1, 0] = -2.0 * (1.0 - c) / n
    rv[:, 1, 1] = (4.0 * s - 3.0 * nt) / n
    rv[:, 2, 2] = s / n
    vr[:, 0, 0] = 3.0 * n * s
    vr[:, 1, 0] = -6.0 * n * (1.0 - c)
    vr[:, 2, 2] = -n * s
    vv[:, 0, 0] = c
    vv[:, 0, 1] = 2.0 * s
    vv[:, 1, 0] = -2.0 * s
    vv[:, 1, 1] = 4.0 * c - 3.0
    vv[:, 2, 2] = c
    return rr, rv, vr, vv


def cw_state(
    dr0: np.ndarray, dv0: np.ndarray, n_rad_s: float, t_s: float
) -> tuple[np.ndarray, np.ndarray]:
    """Clohessy-Wiltshire relative state after ``t_s`` seconds (km, km/s).

    ``dr0`` and ``dv0`` are (x radial, y along-track, z cross-track), the rate in
    the rotating frame; ``n_rad_s`` is the reference mean motion.
    """
    rr, rv, vr, vv = _cw_blocks(n_rad_s, np.array([t_s]))
    dr0 = np.asarray(dr0, dtype=np.float64)
    dv0 = np.asarray(dv0, dtype=np.float64)
    return rr[0] @ dr0 + rv[0] @ dv0, vr[0] @ dr0 + vv[0] @ dv0


def mean_motion_rad_s(satrec: Satrec) -> float:
    """SGP4 mean motion (Kozai, rad/min in the record) in rad/s."""
    return float(satrec.no_kozai) / 60.0


# --------------------------------------------------------------------------- #
# Tradespace
# --------------------------------------------------------------------------- #


@dataclass(frozen=True)
class TradeRow:
    lead_s: float
    axis: str
    sign: int
    dv_m_s: float
    miss_km: float


def _burn_effect(
    miss_ric_km: np.ndarray,
    n_rad_s: float,
    lead_s: float,
    burn_km_s: np.ndarray,
    rel_vel_ric_km_s: np.ndarray | None,
) -> tuple[float, float]:
    """(miss km, TCA shift s) after one impulsive burn on the primary ``lead_s`` before TCA.

    The burn moves the primary by Phi_rv(lead) dv in its own rotating frame at
    TCA, so the relative position (secondary minus primary) becomes
    miss - Phi_rv dv. With no relative velocity that is the miss at the old TCA.
    With one (the inertial relative velocity on RIC axes), the encounter is
    taken as a straight line near TCA (the short-encounter model of 2D Pc,
    Chan 2008, Alfano 2005): the burn also changes the primary's inertial
    velocity by Phi_vv dv + omega x (Phi_rv dv), omega = n C, and the miss is the
    closest approach of that line. That is never larger than the miss at the
    old TCA, so an along-track burn against a fast crossing is not credited
    with the TCA shift it mostly buys. The route checks the straight-line model
    against SGP4 over the shift (``straight_line_deviation_km``).
    """
    _, rv, _, vv = _cw_blocks(n_rad_s, np.array([lead_s]))
    moved = rv[0] @ burn_km_s
    m = np.asarray(miss_ric_km, dtype=np.float64) - moved
    if rel_vel_ric_km_s is None:
        return float(np.linalg.norm(m)), 0.0
    kick = vv[0] @ burn_km_s + np.cross(np.array([0.0, 0.0, n_rad_s]), moved)
    w = np.asarray(rel_vel_ric_km_s, dtype=np.float64) - kick
    ww = float(w @ w)
    if ww <= 0.0:
        return float(np.linalg.norm(m)), 0.0
    tau = -float(m @ w) / ww
    return float(np.linalg.norm(m + tau * w)), tau


def _burns(dv_m_s: Sequence[float]) -> list[tuple[str, int, float, np.ndarray]]:
    out: list[tuple[str, int, float, np.ndarray]] = []
    for size in dv_m_s:
        for index, axis in enumerate(AXES):
            for sign in (1, -1):
                vec = np.zeros(3)
                vec[index] = sign * float(size) / 1000.0
                out.append((axis, sign, float(size), vec))
    return out


def cw_tradespace(
    miss_ric_km: np.ndarray,
    n_rad_s: float,
    lead_s: Sequence[float],
    dv_m_s: Sequence[float],
    rel_vel_ric_km_s: np.ndarray | None = None,
) -> list[TradeRow]:
    """Miss distance after one impulsive burn on the primary, per lead, size, axis and sign.

    ``miss_ric_km`` is secondary minus primary at TCA on the primary's RIC axes.
    A burn of ``dv`` m/s along +/-R, +/-I or +/-C at TCA minus ``lead`` moves the
    primary by Phi_rv(lead) dv (Clohessy-Wiltshire 1960, Vallado 2013 eq. 6-66),
    so the miss vector becomes ``miss_ric - Phi_rv(lead) dv``. Six rows (three
    axes, two signs) per lead and size. ``rel_vel_ric_km_s`` (optional) turns on
    the straight-line encounter projection of ``_burn_effect``.
    """
    rows: list[TradeRow] = []
    for lead in lead_s:
        for axis, sign, size, vec in _burns(dv_m_s):
            miss, _ = _burn_effect(miss_ric_km, n_rad_s, float(lead), vec, rel_vel_ric_km_s)
            rows.append(TradeRow(float(lead), axis, sign, size, miss))
    return rows


def max_tca_shift_s(
    miss_ric_km: np.ndarray,
    n_rad_s: float,
    lead_s: Sequence[float],
    dv_m_s: Sequence[float],
    rel_vel_ric_km_s: np.ndarray,
) -> float:
    """Largest TCA shift (s) any tradespace row's straight-line closest approach implies."""
    worst = 0.0
    for lead in lead_s:
        for _axis, _sign, _size, vec in _burns(dv_m_s):
            _, tau = _burn_effect(miss_ric_km, n_rad_s, float(lead), vec, rel_vel_ric_km_s)
            worst = max(worst, abs(tau))
    return worst


def linear_miss_km(miss_ric_km: np.ndarray, rel_vel_ric_km_s: np.ndarray | None) -> float:
    """Closest approach of the straight line through the relative state (no burn)."""
    m = np.asarray(miss_ric_km, dtype=np.float64)
    if rel_vel_ric_km_s is None:
        return float(np.linalg.norm(m))
    w = np.asarray(rel_vel_ric_km_s, dtype=np.float64)
    ww = float(w @ w)
    if ww <= 0.0:
        return float(np.linalg.norm(m))
    return float(np.linalg.norm(m - (float(m @ w) / ww) * w))


# --------------------------------------------------------------------------- #
# Checks against SGP4
# --------------------------------------------------------------------------- #


def _offsets(span_s: float, step_s: float) -> np.ndarray:
    """Sample offsets 0 .. span_s at step_s, always ending exactly at span_s."""
    span_s = max(0.0, float(span_s))
    if span_s == 0.0:
        return np.zeros(1)
    count = max(1, math.ceil(span_s / float(step_s) - 1e-9))
    return np.linspace(0.0, span_s, count + 1)


def sgp4_states(
    satrec: Satrec, start: datetime, offsets_s: np.ndarray
) -> tuple[np.ndarray, np.ndarray, np.ndarray]:
    """SGP4 positions, velocities (k, 3) and success mask at ``start + offsets_s``.

    The Julian date stays split: jd is ``start``'s whole part, the offsets go
    into fr (SGP4 forms its time since epoch from both parts separately).
    """
    jd0, fr0 = datetime_to_jd(start)
    offsets = np.asarray(offsets_s, dtype=np.float64)
    jd = np.full(offsets.shape, jd0)
    fr = fr0 + offsets / 86400.0
    errors, r, v = satrec.sgp4_array(jd, fr)
    ok = (errors == 0) & np.all(np.isfinite(r), axis=1) & np.all(np.isfinite(v), axis=1)
    return np.asarray(r), np.asarray(v), ok


def cw_deviation_km(
    primary: Satrec,
    secondary: Satrec,
    start: datetime,
    span_s: float,
    step_s: float = 10.0,
) -> float:
    """Largest gap between CW and SGP4 relative positions over ``span_s`` (km).

    CW is seeded with SGP4's relative state (RIC, rotating-frame rate) at
    ``start`` and propagated with the primary's mean motion; SGP4's relative
    positions on the same grid are the truth. Infinite when SGP4 fails on any
    sample (the comparison cannot be made, so the answer cannot be trusted).
    """
    offsets = _offsets(span_s, step_s)
    rp, vp, okp = sgp4_states(primary, start, offsets)
    rs, vs, oks = sgp4_states(secondary, start, offsets)
    if not (np.all(okp) and np.all(oks)):
        return math.inf
    rho, rate = _ric_arrays(rp, vp, rs, vs)
    rr, rv, _, _ = _cw_blocks(mean_motion_rad_s(primary), offsets)
    predicted = np.einsum("kij,j->ki", rr, rho[0]) + np.einsum("kij,j->ki", rv, rate[0])
    return float(np.max(np.linalg.norm(predicted - rho, axis=1)))


def _tsince_min(satrec: Satrec, at: datetime) -> float:
    jd, fr = datetime_to_jd(at)
    return float((jd - satrec.jdsatepoch) * 1440.0 + (fr - satrec.jdsatepochF) * 1440.0)


def _reinit(
    src: Satrec, *, no_kozai: float | None = None, inclo: float | None = None,
    mo: float | None = None,
) -> Satrec:
    """A new WGS72 record from ``src``'s mean elements, some replaced."""
    sat = Satrec()
    epoch = (src.jdsatepoch - _SGP4_EPOCH_ORIGIN_JD) + src.jdsatepochF
    sat.sgp4init(
        WGS72, src.operationmode, src.satnum, epoch, src.bstar, src.ndot, src.nddot,
        src.ecco, src.argpo,
        src.inclo if inclo is None else inclo,
        src.mo if mo is None else mo,
        src.no_kozai if no_kozai is None else no_kozai,
        src.nodeo,
    )
    return sat


def burn_probes(primary: Satrec, burn_at: datetime, dv_m_s: float) -> tuple[Satrec, list[Satrec]]:
    """The primary re-initialised, and two SGP4 orbits a burn of ``dv_m_s`` would give.

    Along-track: a burn dv changes the semi-major axis by 2 a dv / v, so the mean
    motion by -3 n dv / v (Vallado 2013, section 6.3); the mean anomaly is
    re-phased so the probe sits beside the primary at ``burn_at`` (radially offset by
    the burn's mean, 2 dv / n, with no initial drift between them). Cross-track: the
    inclination changes by dv / v. Each probe then separates from the primary
    the way the largest burn would, under SGP4 (J2, drag, eccentricity), which
    is what ``burn_deviation_km`` compares CW against.
    """
    base = _reinit(primary)
    n_rad_min = float(primary.no_kozai)
    a_km = (EARTH_MU_KM3_S2 / (n_rad_min / 60.0) ** 2) ** (1.0 / 3.0)
    speed = math.sqrt(EARTH_MU_KM3_S2 / a_km)
    ratio = (float(dv_m_s) / 1000.0) / speed
    dn = -3.0 * n_rad_min * ratio
    mo = (primary.mo - dn * _tsince_min(primary, burn_at)) % (2.0 * math.pi)
    along = _reinit(primary, no_kozai=n_rad_min + dn, mo=mo)
    inc = primary.inclo + ratio if primary.inclo + ratio <= math.pi else primary.inclo - ratio
    cross = _reinit(primary, inclo=inc)
    return base, [along, cross]


def burn_deviation_km(
    primary: Satrec, burn_at: datetime, span_s: float, dv_m_s: float, step_s: float | None = None
) -> float:
    """Largest CW-to-SGP4 gap over ``span_s`` for the separation a ``dv_m_s`` burn produces.

    This is the check for the tradespace, where CW models the burned primary
    against the unburned one: each probe of ``burn_probes`` is seeded into CW
    at ``burn_at`` from SGP4 and compared with SGP4 to the end of the span.
    """
    if step_s is None:
        step_s = max(10.0, float(span_s) / 2000.0)
    base, probes = burn_probes(primary, burn_at, dv_m_s)
    return max(cw_deviation_km(base, probe, burn_at, span_s, step_s) for probe in probes)


def straight_line_deviation_km(
    primary: Satrec, secondary: Satrec, tca: datetime, half_span_s: float, samples: int = 81
) -> float:
    """Largest gap between SGP4's relative path and the straight line through TCA (km).

    Over tca +/- ``half_span_s`` the inertial relative position is compared with
    rel(tca) + vrel(tca) tau. Measures whether the straight-line encounter
    projection in ``_burn_effect`` holds over the TCA shifts the rows imply.
    Infinite when SGP4 fails on any sample.
    """
    half = max(0.0, float(half_span_s))
    offsets = np.linspace(-half, half, max(3, samples)) if half > 0.0 else np.zeros(1)
    start = tca + timedelta(seconds=float(offsets[0]))
    shifted = offsets - offsets[0]
    rp, vp, okp = sgp4_states(primary, start, shifted)
    rs, vs, oks = sgp4_states(secondary, start, shifted)
    r0p, v0p, ok0p = sgp4_states(primary, tca, np.zeros(1))
    r0s, v0s, ok0s = sgp4_states(secondary, tca, np.zeros(1))
    if not (np.all(okp) and np.all(oks) and ok0p[0] and ok0s[0]):
        return math.inf
    rel = rs - rp
    line = (r0s[0] - r0p[0])[None, :] + (v0s[0] - v0p[0])[None, :] * offsets[:, None]
    return float(np.max(np.linalg.norm(rel - line, axis=1)))
