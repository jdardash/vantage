"""Docked and co-orbiting pairs: flagged as such, never a 0 km miss with Pc 0.

A docked vehicle published with its station's element set is 0 km from it at every
instant with zero relative velocity, where the short-encounter 2D Pc has no meaning
(it used to come back as exactly 0). A slowly drifting co-orbiting pair breaks the
same assumption (CARA's extended-encounter cutoff). The pipeline now names both,
leaves Pc out (None) with a sentence saying why, and never changes the risk.
"""

from __future__ import annotations

import math
from datetime import UTC, datetime

import pytest

from sda.conjunction import DOCKED_FORMATION_LABEL, classify_risk, find_conjunctions
from sda.demo_tles import DEMO_TLE_TEXT
from sda.probability import EXTENDED_DURATION_FRACTION, extended_encounter_fraction
from sda.routes.worldview import _globe_event
from sda.tle_store import TLEStore

START = datetime(2026, 3, 22, 6, 0, tzinfo=UTC)


def _checksum(stem: str) -> str:
    return str((sum(int(c) for c in stem if c.isdigit()) + stem.count("-")) % 10)


def _renumber(line: str, norad_id: int) -> str:
    stem = line[:2] + f"{norad_id:05d}" + line[7:68]
    return stem + _checksum(stem)


def _shift_mean_anomaly(line2: str, degrees: float) -> str:
    anomaly = (float(line2[43:51]) + degrees) % 360.0
    stem = line2[:43] + f"{anomaly:8.4f}" + line2[51:68]
    return stem + _checksum(stem)


def _store_with(*extra: tuple[str, str, str]) -> TLEStore:
    store = TLEStore()
    store.load_from_text(DEMO_TLE_TEXT)
    for name, line1, line2 in extra:
        store.load_from_text(f"{name}\n{line1}\n{line2}\n")
    return store


def _iss_copy(norad_id: int, anomaly_shift: float = 0.0) -> tuple[str, str, str]:
    iss = _store_with().get(25544)
    assert iss is not None
    line2 = _renumber(iss.line2, norad_id)
    if anomaly_shift:
        line2 = _shift_mean_anomaly(line2, anomaly_shift)
    return f"OBJECT {norad_id}", _renumber(iss.line1, norad_id), line2


def test_extended_encounter_fraction():
    assert extended_encounter_fraction(0.0, 0.1, 5400.0) == math.inf
    assert extended_encounter_fraction(1.0, 0.1, 5400.0) == pytest.approx(0.6 / 5400.0)
    # A bad period falls back to the nominal LEO one rather than dividing by zero.
    assert extended_encounter_fraction(1.0, 0.1, 0.0) == pytest.approx(0.6 / 5400.0)


def test_docked_station_modules_are_flagged_with_no_pc():
    events = find_conjunctions(_store_with(), norad_ids=[48274, 53239], hours=0.5, start=START)
    assert len(events) == 1
    event = events[0]
    assert event.miss_distance_km == 0.0
    assert event.co_orbiting == "docked"
    assert event.collision_probability is None
    assert event.pc_note and "identical element sets" in event.pc_note
    assert event.formation_excluded and event.formation_label == "CSS (Tiangong) complex"
    # The risk is exactly what classify_risk says; the flag never changes it.
    assert event.risk == classify_risk(event.miss_distance_km, event.relative_velocity_km_s)


def test_docked_pair_no_rule_names_is_still_a_formation():
    store = _store_with(_iss_copy(99001))
    events = find_conjunctions(store, norad_ids=[25544, 99001], hours=0.5, start=START)
    assert len(events) == 1
    assert events[0].co_orbiting == "docked"
    assert events[0].formation_excluded and events[0].formation_label == DOCKED_FORMATION_LABEL
    assert events[0].collision_probability is None


def test_slow_co_orbiting_pair_has_no_pc_and_is_not_hidden():
    # 0.01 degrees of mean anomaly behind the ISS: about 1.2 km apart, drifting at
    # about a metre a second, far past the short-encounter limit.
    store = _store_with(_iss_copy(99002, anomaly_shift=-0.01))
    events = find_conjunctions(store, norad_ids=[25544, 99002], hours=0.5, start=START)
    assert len(events) == 1
    event = events[0]
    assert 0.5 < event.miss_distance_km < 2.0
    assert event.relative_velocity_km_s < 0.01
    assert event.co_orbiting == "co-orbiting"
    assert event.collision_probability is None
    assert event.pc_note and "m/s" in event.pc_note
    assert f"{EXTENDED_DURATION_FRACTION * 100:.0f}%" in event.pc_note
    # Not a known formation: it stays among the threats, at its classified risk.
    assert not event.formation_excluded
    assert event.risk == classify_risk(event.miss_distance_km, event.relative_velocity_km_s)


def _retrograde_iss(norad_id: int) -> tuple[str, str, str]:
    """The ISS orbit plane flown the other way: head-on passes twice an orbit."""
    name, line1, line2 = _iss_copy(norad_id)
    inclination = 180.0 - float(line2[8:16])
    raan = (float(line2[17:25]) + 180.0) % 360.0
    stem = line2[:8] + f"{inclination:8.4f}" + " " + f"{raan:8.4f}" + line2[25:68]
    return name, line1, stem + _checksum(stem)


def test_fast_crossings_keep_their_pc():
    store = _store_with(_retrograde_iss(99003))
    events = find_conjunctions(store, norad_ids=[25544, 99003], hours=2.0,
                               threshold_km=50.0, start=START)
    fast = [e for e in events if e.relative_velocity_km_s > 1.0]
    assert fast, "the head-on copy gave no fast crossing in two hours"
    for event in fast:
        assert event.co_orbiting is None and event.pc_note is None
        assert event.collision_probability is not None


def test_globe_event_says_docked_and_leaves_pc_empty():
    store = _store_with()
    event = find_conjunctions(store, norad_ids=[48274, 53239], hours=0.5, start=START)[0]
    globe = _globe_event(event, store)
    assert globe is not None
    assert globe["pc"] is None
    assert globe["co_orbiting"] == "docked"
    assert "identical element sets" in globe["pc_note"]


def _pc_history(monkeypatch, store, primary, secondary, tca):
    from fastapi.testclient import TestClient

    from sda.api import app

    monkeypatch.setattr("sda.api.store", store)
    resp = TestClient(app).post(
        "/api/conjunction-pc-history",
        params={"primary_norad_id": primary, "secondary_norad_id": secondary,
                "tca": tca.isoformat(), "n_points": 4},
    )
    assert resp.status_code == 200
    return resp.json()


def test_pc_history_is_null_with_a_note_for_a_docked_pair(monkeypatch):
    body = _pc_history(monkeypatch, _store_with(), 48274, 53239, START)
    assert body["co_orbiting"] == "docked"
    assert "identical element sets" in body["pc_note"]
    assert body["history"], "no samples came back"
    for sample in body["history"]:
        # Never a 0 that reads as safe: null, with the reason alongside.
        assert sample["pc"] is None
        assert sample["co_orbiting"] == "docked" and sample["pc_note"]


def test_pc_history_is_null_for_a_co_orbiting_pair(monkeypatch):
    store = _store_with(_iss_copy(99002, anomaly_shift=-0.01))
    body = _pc_history(monkeypatch, store, 25544, 99002, START)
    assert body["co_orbiting"] == "co-orbiting" and "m/s" in body["pc_note"]
    assert all(s["pc"] is None for s in body["history"])


def test_pc_history_keeps_numbers_for_a_fast_crossing(monkeypatch):
    store = _store_with(_retrograde_iss(99003))
    event = next(e for e in find_conjunctions(store, norad_ids=[25544, 99003], hours=2.0,
                                              threshold_km=50.0, start=START)
                 if e.relative_velocity_km_s > 1.0)
    body = _pc_history(monkeypatch, store, event.primary, event.secondary, event.tca)
    assert body["co_orbiting"] is None and body["pc_note"] is None
    at_tca = min(body["history"], key=lambda s: s["hours_before_tca"])
    assert at_tca["hours_before_tca"] == 0.0
    assert isinstance(at_tca["pc"], float)


def test_swapping_primary_and_secondary_leaves_the_flag_unchanged():
    """The period is the shorter of the two (CARA min(Period1, Period2)), so the
    flag and its sentence never depend on which object the catalog lists first."""
    from sda.conjunction import _orbital_period_s, co_orbit_flag

    store = _store_with()
    iss, css = store.get(25544), store.get(48274)
    assert iss is not None and css is not None
    assert _orbital_period_s(css) < _orbital_period_s(iss)
    sigma_iss, sigma_css = 0.3, 0.4
    combined = math.hypot(sigma_iss, sigma_css)
    # A speed whose fraction is over the cutoff on the shorter period only.
    speed = 6.0 * combined / EXTENDED_DURATION_FRACTION / (
        0.5 * (_orbital_period_s(iss) + _orbital_period_s(css)))
    assert extended_encounter_fraction(speed, combined, _orbital_period_s(iss)) \
        < EXTENDED_DURATION_FRACTION < \
        extended_encounter_fraction(speed, combined, _orbital_period_s(css))
    forward = co_orbit_flag(iss, css, speed, sigma_iss, sigma_css)
    backward = co_orbit_flag(css, iss, speed, sigma_css, sigma_iss)
    assert forward == backward
    assert forward[0] == "co-orbiting" and forward[1]

    # The pipeline too: the slow co-orbiting pair screened with either first.
    copy = _iss_copy(99002, anomaly_shift=-0.01)
    flags = []
    for order in (("ISS", copy), (copy, "ISS")):
        lone = TLEStore()
        for item in order:
            if item == "ISS":
                lone.load_from_text(f"{iss.name}\n{iss.line1}\n{iss.line2}\n")
            else:
                lone.load_from_text(f"{item[0]}\n{item[1]}\n{item[2]}\n")
        event = find_conjunctions(lone, hours=0.5, start=START)[0]
        flags.append((event.co_orbiting, event.pc_note))
    assert flags[0] == flags[1] and flags[0][0] == "co-orbiting"
