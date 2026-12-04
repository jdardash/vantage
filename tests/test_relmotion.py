"""Relative motion in RIC and the Clohessy-Wiltshire tradespace (sda.relmotion, routes).

Closed-form CW values come from Vallado 2013 eq. 6-66; every check that matters
for safety is made against SGP4. Offline: the ISS elements are the bundled demo
set (epoch 2026-03-22), and NEAR_ISS is the same set with the mean anomaly
0.01 degrees ahead (about 1.2 km along-track), checksums recomputed.
"""

from __future__ import annotations

import math
from datetime import UTC, datetime, timedelta

import numpy as np
import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient
from sgp4.api import WGS72, Satrec

from sda.demo_tles import DEMO_TLE_TEXT
from sda.models import StateVector
from sda.propagator import build_satrec, propagate_at
from sda.relmotion import (
    TradeRow,
    burn_deviation_km,
    cw_deviation_km,
    cw_state,
    cw_tradespace,
    cw_valid,
    guide_limit_km,
    linear_miss_km,
    relative_ric,
    ric_basis,
    straight_line_deviation_km,
)
from sda.routes import relmotion as routes
from sda.tle_store import TLEStore

N = 0.0011  # rad/s
T0 = datetime(2026, 3, 22, 12, 0, tzinfo=UTC)
NEAR_ISS = 90001


def _checksum(line: str) -> int:
    return sum(int(c) if c.isdigit() else 1 if c == "-" else 0 for c in line[:68]) % 10


def _iss_lines() -> tuple[str, str]:
    lines = DEMO_TLE_TEXT.splitlines()
    at = next(i for i, line in enumerate(lines) if line.startswith("1 25544"))
    return lines[at], lines[at + 1]


def _near_iss_text(norad: int = NEAR_ISS, d_mean_anomaly_deg: float = 0.01) -> str:
    l1, l2 = _iss_lines()
    l1 = l1[:2] + f"{norad:05d}" + l1[7:68]
    mean_anomaly = float(l2[43:51]) + d_mean_anomaly_deg
    l2 = l2[:2] + f"{norad:05d}" + l2[7:43] + f"{mean_anomaly:8.4f}" + l2[51:68]
    return f"NEAR ISS\n{l1}{_checksum(l1)}\n{l2}{_checksum(l2)}\n"


@pytest.fixture(scope="module")
def store() -> TLEStore:
    s = TLEStore()
    s.load_from_text(DEMO_TLE_TEXT)
    s.load_from_text(_near_iss_text())
    return s


@pytest.fixture(scope="module")
def iss_satrec(store: TLEStore) -> Satrec:
    return build_satrec(store.get(25544))


@pytest.fixture(scope="module")
def near_iss_satrec(store: TLEStore) -> Satrec:
    return build_satrec(store.get(NEAR_ISS))


@pytest.fixture
def client(store: TLEStore, monkeypatch: pytest.MonkeyPatch) -> TestClient:
    monkeypatch.setattr(routes, "_store", lambda: store)
    app = FastAPI()
    app.include_router(routes.router)
    return TestClient(app)


def _sv(pos, vel) -> StateVector:
    return StateVector(position_km=pos, velocity_km_s=vel, epoch=T0)


# --- frame and closed form -------------------------------------------------------


def test_ric_basis_circular_equatorial():
    b = ric_basis(np.array([7000.0, 0, 0]), np.array([0, 7.546, 0]))
    assert np.allclose(b, np.eye(3))


def test_relative_ric_radial_and_along():
    p = _sv((7000.0, 0.0, 0.0), (0.0, 7.546, 0.0))
    up = _sv((7001.0, 0.0, 0.0), (0.0, 7.546, 0.0))
    ahead = _sv((7000.0, 1.0, 0.0), (0.0, 7.546, 0.0))
    assert np.allclose(relative_ric(p, up)[0], [1, 0, 0], atol=1e-9)
    assert np.allclose(relative_ric(p, ahead)[0], [0, 1, 0], atol=1e-6)


def test_relative_rate_is_zero_for_station_keeping_on_the_same_circle():
    # A point 1 degree ahead on the same circular orbit co-rotates with the frame.
    r, v = 7000.0, math.sqrt(398600.8 / 7000.0)
    a = math.radians(1.0)
    p = _sv((r, 0.0, 0.0), (0.0, v, 0.0))
    s = _sv((r * math.cos(a), r * math.sin(a), 0.0), (-v * math.sin(a), v * math.cos(a), 0.0))
    _, rate = relative_ric(p, s)
    assert np.allclose(rate, 0.0, atol=1e-9)


def test_cw_half_orbit_along_track_burn():
    dr, _ = cw_state(np.zeros(3), np.array([0, 1e-4, 0]), N, math.pi / N)
    assert np.allclose(dr, [0.363636, -0.856798, 0], atol=1e-5)


def test_cw_full_orbit_radial_burn_closes_and_cross_track_is_harmonic():
    period = 2 * math.pi / N
    dr, dv = cw_state(np.zeros(3), np.array([1e-4, 0, 0]), N, period)
    assert np.allclose(dr, 0.0, atol=1e-9) and np.allclose(dv, [1e-4, 0, 0], atol=1e-12)
    dr, _ = cw_state(np.array([0, 0, 1.0]), np.zeros(3), N, period / 2)
    assert np.allclose(dr, [0, 0, -1.0], atol=1e-12)


def test_tradespace_from_zero_miss():
    rows = cw_tradespace(np.zeros(3), N, [math.pi / N], [0.1])
    row = next(r for r in rows if r.axis == "I" and r.sign == 1)
    assert row.miss_km == pytest.approx(0.930771, abs=1e-5)


def test_tradespace_has_six_rows_per_lead_and_size():
    rows = cw_tradespace(np.array([0.2, 0.0, 0.1]), N, [600.0, 3600.0], [0.01, 0.1, 1.0])
    assert len(rows) == 2 * 3 * 6
    assert all(isinstance(r, TradeRow) for r in rows)
    assert {(r.axis, r.sign) for r in rows} == {
        (a, s) for a in ("R", "I", "C") for s in (1, -1)
    }


def test_straight_line_projection_never_credits_more_than_the_fixed_time_miss():
    # A fast crossing along I: an along-track burn mostly shifts the TCA, so the
    # projected miss must stay at or under the miss at the old TCA.
    miss = np.array([0.0, 0.0, 0.5])
    vrel = np.array([0.0, 10.0, 0.0])
    fixed = cw_tradespace(miss, N, [1800.0, 7200.0], [0.1, 1.0])
    line = cw_tradespace(miss, N, [1800.0, 7200.0], [0.1, 1.0], rel_vel_ric_km_s=vrel)
    for a, b in zip(fixed, line, strict=True):
        assert b.miss_km <= a.miss_km + 1e-12
    big_along = [r for r in fixed if r.axis == "I" and r.dv_m_s == 1.0 and r.lead_s == 7200.0]
    assert all(r.miss_km > 10.0 for r in big_along)  # what the fixed-time miss would claim
    assert linear_miss_km(np.array([1.0, 3.0, 0.5]), vrel) == pytest.approx(math.hypot(1.0, 0.5))


def test_guide_limit():
    assert guide_limit_km(0.0) == 0.1 and guide_limit_km(5.0) == pytest.approx(0.5)
    assert cw_valid(0.09, 0.2) and not cw_valid(0.11, 0.2) and not cw_valid(math.inf, 9.0)


# --- against SGP4 ----------------------------------------------------------------


def test_cw_deviation_small_for_short_span(iss_satrec, near_iss_satrec):
    assert cw_deviation_km(iss_satrec, near_iss_satrec, T0, span_s=600) < 0.05


def test_cw_matches_sgp4_relative_motion_point_by_point(iss_satrec, near_iss_satrec):
    p0, s0 = propagate_at(iss_satrec, T0), propagate_at(near_iss_satrec, T0)
    rho0, rate0 = relative_ric(p0, s0)
    t = 900.0
    later = T0 + timedelta(seconds=t)
    truth, _ = relative_ric(propagate_at(iss_satrec, later), propagate_at(near_iss_satrec, later))
    predicted, _ = cw_state(rho0, rate0, iss_satrec.no_kozai / 60.0, t)
    assert 1.0 < np.linalg.norm(rho0) < 1.5
    assert np.linalg.norm(predicted - truth) < 0.05


def test_cw_deviation_grows_with_span(iss_satrec, near_iss_satrec):
    short = cw_deviation_km(iss_satrec, near_iss_satrec, T0, span_s=600)
    long = cw_deviation_km(iss_satrec, near_iss_satrec, T0, span_s=48 * 3600, step_s=60)
    assert long > 10 * short


def test_burn_deviation_small_for_a_small_short_burn_large_for_a_long_one(iss_satrec):
    assert burn_deviation_km(iss_satrec, T0, 1800.0, 0.01) < 0.01
    assert burn_deviation_km(iss_satrec, T0, 48 * 3600.0, 1.0) > 1.0


def test_burn_probe_follows_cw_for_a_short_along_track_burn(iss_satrec):
    # The along-track probe is re-phased onto the primary at the burn time and
    # then drifts behind it the way CW says a 0.1 m/s prograde burn does: about
    # 6 pi dv / n behind after one orbit (Vallado 2013 eq. 6-66, y with vy0).
    from sda.relmotion import burn_probes, sgp4_states

    base, (along, _cross) = burn_probes(iss_satrec, T0, 0.1)
    rp, _, ok = sgp4_states(base, T0, np.array([0.0]))
    rs, _, _ = sgp4_states(along, T0, np.array([0.0]))
    assert ok[0] and np.linalg.norm(rs - rp) < 0.5
    n = iss_satrec.no_kozai / 60.0
    later = np.array([2 * math.pi / n])
    rp1, vp1, _ = sgp4_states(base, T0, later)
    rs1, _, _ = sgp4_states(along, T0, later)
    rho = ric_basis(rp1[0], vp1[0]) @ (rs1[0] - rp1[0])
    assert rho[1] == pytest.approx(-6 * math.pi * 1e-4 / n, rel=0.05)


def test_straight_line_deviation_zero_span_and_curved_long_span(iss_satrec, near_iss_satrec):
    assert straight_line_deviation_km(iss_satrec, near_iss_satrec, T0, 0.0) == 0.0
    assert straight_line_deviation_km(iss_satrec, near_iss_satrec, T0, 1800.0) > 0.1


# --- routes -----------------------------------------------------------------------


def test_relative_motion_route(client):
    r = client.post("/api/relative-motion", json={
        "primary": 25544, "secondary": NEAR_ISS, "center": T0.isoformat(),
        "span_minutes": 10, "step_s": 30,
    })
    assert r.status_code == 200
    body = r.json()
    assert body["frame"] == "RIC" and body["units"] == "km"
    assert len(body["points"]) == 21
    assert set(body["points"][0]) == {"t", "r", "i", "c"}
    centre = body["at_center"]
    assert 1.0 < centre["range_km"] < 1.5 and abs(centre["i"]) > 1.0
    assert body["cw"]["valid"] is True and body["cw"]["deviation_km"] < 0.05
    assert "drifts" in body["cw"]["sentence"]


def test_tradespace_route_short_lead_is_valid(client):
    body = client.post("/api/cw-tradespace", json={
        "primary": 25544, "secondary": NEAR_ISS, "tca": T0.isoformat(),
        "lead_hours": [0.5], "dv_m_s": [0.01],
    }).json()
    assert len(body["rows"]) == 6
    assert body["cw"]["valid"] is True
    assert body["note"].startswith("Clohessy-Wiltshire, one impulsive burn on the primary.")


def test_tradespace_flags_long_span(client):
    body = client.post("/api/cw-tradespace", json={"primary": 25544, "secondary": NEAR_ISS,
                       "tca": T0.isoformat(), "lead_hours": [48]}).json()
    assert body["cw"]["valid"] is False
    assert body["guide"] is True
    assert body["cw"]["per_lead"][0]["valid"] is False


def test_same_object_twice_is_refused(client):
    r = client.post("/api/relative-motion", json={"primary": 25544, "secondary": 25544,
                                                  "center": T0.isoformat()})
    assert r.status_code == 400 and r.json()["detail"] == "Pick two different objects"
    r = client.post("/api/cw-tradespace", json={"primary": 25544, "secondary": 25544,
                                                "tca": T0.isoformat()})
    assert r.status_code == 400


def test_unknown_object_is_404(client):
    r = client.post("/api/relative-motion", json={"primary": 25544, "secondary": 1,
                                                  "center": T0.isoformat()})
    assert r.status_code == 404


@pytest.mark.parametrize("body", [
    {"span_minutes": 361}, {"step_s": 4}, {"step_s": 121}, {"span_minutes": 0},
])
def test_relative_motion_limits(client, body):
    payload = {"primary": 25544, "secondary": NEAR_ISS, "center": T0.isoformat(), **body}
    assert client.post("/api/relative-motion", json=payload).status_code == 422


@pytest.mark.parametrize("body", [
    {"lead_hours": [49]}, {"lead_hours": [0]}, {"dv_m_s": [11]}, {"dv_m_s": [-1]},
    {"lead_hours": []},
])
def test_tradespace_limits(client, body):
    payload = {"primary": 25544, "secondary": NEAR_ISS, "tca": T0.isoformat(), **body}
    assert client.post("/api/cw-tradespace", json=payload).status_code == 422


def test_sgp4_failure_is_a_sentence(client):
    # Far past the elements' life SGP4 cannot place the objects: a 422 with words.
    far = (T0 + timedelta(days=36500)).isoformat()
    r = client.post("/api/relative-motion", json={"primary": 25544, "secondary": NEAR_ISS,
                                                  "center": far})
    assert r.status_code == 422 and "SGP4" in r.json()["detail"]


def test_satrec_built_with_wgs72(near_iss_satrec):
    l1, l2 = _near_iss_text().splitlines()[1:3]
    ref = Satrec.twoline2rv(l1, l2, WGS72)
    assert ref.no_kozai == near_iss_satrec.no_kozai


# --- safety review 2026-11-23: element age ------------------------------------------


def test_fresh_elements_are_not_a_guide(client):
    body = client.post("/api/relative-motion", json={
        "primary": 25544, "secondary": NEAR_ISS, "center": T0.isoformat(),
        "span_minutes": 10, "step_s": 30,
    }).json()
    e = body["elements"]
    # The demo ISS epoch is 2026-03-22 03:54:40 UTC, 8.09 h before T0.
    assert e["primary_age_days"] == pytest.approx(0.337, abs=1e-3)
    assert e["secondary_age_days"] == pytest.approx(0.337, abs=1e-3)
    assert e["limit_days"] == 14.0 and e["stale"] is False and e["sentence"] == ""
    assert body["guide"] is False


def test_old_elements_make_both_answers_a_guide_and_say_why(client):
    later = T0 + timedelta(days=20)
    motion = client.post("/api/relative-motion", json={
        "primary": 25544, "secondary": NEAR_ISS, "center": later.isoformat(),
        "span_minutes": 10, "step_s": 30,
    }).json()
    e = motion["elements"]
    assert e["stale"] is True and e["primary_age_days"] == pytest.approx(20.337, abs=1e-3)
    assert motion["guide"] is True
    assert "more than 14 days from this time" in e["sentence"]
    assert "ISS (ZARYA) (20.3 days) and NEAR ISS (20.3 days)" in e["sentence"]
    trade = client.post("/api/cw-tradespace", json={
        "primary": 25544, "secondary": NEAR_ISS, "tca": later.isoformat(),
        "lead_hours": [0.5], "dv_m_s": [0.01],
    }).json()
    assert trade["elements"]["stale"] is True and trade["guide"] is True
    assert trade["elements"]["sentence"]


def test_elements_after_the_evaluation_time_count_too(store):
    tle = store.get(25544)
    ages = routes._element_ages(tle, tle, tle.epoch - timedelta(days=15))
    assert ages["primary_age_days"] == pytest.approx(-15.0)
    assert ages["stale"] is True and "15.0 days" in ages["sentence"]
    edge = routes._element_ages(tle, tle, tle.epoch + timedelta(days=14))
    assert edge["stale"] is False


# --- safety review 2026-11-23: straight line plus burn against integrated truth ----
#
# XING crosses the ISS at 90 degrees at 2026-03-22 12:00 UTC with a 0.51 km miss
# at 10.83 km/s. Its elements were fitted once with sda.rv2tle.state_to_tle (the
# ISS state with the velocity turned 90 degrees about radial, offset 0.5 km
# perpendicular to the relative velocity) and are pinned here so the geometry
# cannot move. Truth for each burn: the primary's SGP4 path plus the burn's
# displacement from a two-body plus J2 (WGS72) RK4 integration of the burned and
# unburned states from the burn time, closest approach on a 0.5 s grid with
# chord refinement.

XING = 90002
XING_TEXT = (
    "XING\n"
    "1 90002U 26001A   26081.50000000  .00000000  00000-0  00000-0 0  9992\n"
    "2 90002  97.8282  92.7933 0011872 317.1469  93.9797 15.48259875    11\n"
)
_MU, _RE, _J2 = 398600.8, 6378.135, 0.001082616


def _accel(r: np.ndarray) -> np.ndarray:
    rn = np.linalg.norm(r, axis=-1, keepdims=True)
    z = r[..., 2:3]
    f = 5.0 * z**2 / rn**2
    k = 1.5 * _J2 * _MU * _RE**2 / rn**5
    j2 = k * np.concatenate([r[..., :1] * (f - 1), r[..., 1:2] * (f - 1), z * (f - 3)], axis=-1)
    return -_MU * r / rn**3 + j2


def _rk4(r: np.ndarray, v: np.ndarray, dt: float, n: int) -> tuple[np.ndarray, np.ndarray]:
    for _ in range(n):
        a1 = _accel(r)
        a2 = _accel(r + 0.5 * dt * v)
        a3 = _accel(r + 0.5 * dt * v + 0.25 * dt * dt * a1)
        a4 = _accel(r + dt * v + 0.5 * dt * dt * a2)
        r, v = (r + dt * v + dt * dt / 6.0 * (a1 + a2 + a3),
                v + dt / 6.0 * (a1 + 2 * a2 + 2 * a3 + a4))
    return r, v


def test_tradespace_rows_match_integrated_truth_for_a_fast_crossing(monkeypatch):
    from sda.relmotion import sgp4_states

    s = TLEStore()
    s.load_from_text(DEMO_TLE_TEXT)
    s.load_from_text(XING_TEXT)
    monkeypatch.setattr(routes, "_store", lambda: s)
    app = FastAPI()
    app.include_router(routes.router)
    body = TestClient(app).post("/api/cw-tradespace", json={
        "primary": 25544, "secondary": XING, "tca": T0.isoformat(), "lead_hours": [1.0],
    }).json()
    assert body["miss_km_before"] == pytest.approx(0.512, abs=0.005)
    assert body["relative_speed_km_s"] == pytest.approx(10.83, abs=0.01)
    assert body["guide"] is False and body["elements"]["stale"] is False
    rows = body["rows"]
    limit = body["cw"]["limit_km"]
    assert len(rows) == 30 and all(r["valid"] for r in rows)

    sp, ss = build_satrec(s.get(25544)), build_satrec(s.get(XING))
    lead = 3600.0
    window = 60.0  # every row's TCA shift is under 2 s at this speed
    r0, v0, _ = sgp4_states(sp, T0 - timedelta(seconds=lead), np.zeros(1))
    basis = ric_basis(r0[0], v0[0])
    axis = {"R": 0, "I": 1, "C": 2}
    dv = np.array([np.zeros(3)] + [basis[axis[r["axis"]]] * r["sign"] * r["dv_m_s"] / 1000.0
                                   for r in rows])
    pos = np.tile(r0[0], (len(dv), 1))
    vel = np.tile(v0[0], (len(dv), 1)) + dv
    pos, vel = _rk4(pos, vel, 2.0, int((lead - window) / 2.0))
    ts = np.arange(-window, window + 1e-9, 0.5)
    rp, _, _ = sgp4_states(sp, T0 - timedelta(seconds=window), ts + window)
    rs, _, _ = sgp4_states(ss, T0 - timedelta(seconds=window), ts + window)
    shifts = np.empty((len(ts), len(dv) - 1, 3))
    for k in range(len(ts)):
        shifts[k] = pos[1:] - pos[0]
        pos, vel = _rk4(pos, vel, 0.5, 1)
    rel = rs[:, None, :] - (rp[:, None, :] + shifts)
    d = rel[1:] - rel[:-1]
    f = np.clip(-np.sum(rel[:-1] * d, axis=2) / np.maximum(np.sum(d * d, axis=2), 1e-30), 0, 1)
    truth = np.min(np.linalg.norm(rel[:-1] + f[..., None] * d, axis=2), axis=0)
    errors = np.array([r["miss_km"] for r in rows]) - truth
    assert np.all(np.abs(errors) <= limit), (errors.max(), errors.min(), limit)
