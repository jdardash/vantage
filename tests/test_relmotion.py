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
