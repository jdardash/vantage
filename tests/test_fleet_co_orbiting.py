"""Fleet screening flags a co-orbiting event with no Pc instead of passing it.

The reviewer's case (2026-11-23): a MODERATE event at 1.1 km and 30 m/s on 3-day-old
elements, old 2D Pc 1.19e-4. Now Pc is None, so the fleet's pc_threshold test cannot
fire; the event must still be flagged with the reason there is no Pc.
"""

from __future__ import annotations

from datetime import UTC, timedelta

import pytest

from sda import fleet
from sda.conjunction import classify_risk, co_orbit_flag
from sda.demo_tles import DEMO_TLE_TEXT
from sda.models import ConjunctionEvent, RiskLevel
from sda.probability import compute_pc_for_conjunction, sigma_from_tle_age
from sda.tle_store import TLEStore

MISS_KM = 1.1
REL_SPEED_KM_S = 0.030
AGE_HOURS = 72.0


def reviewer_case() -> tuple[ConjunctionEvent, float, TLEStore]:
    store = TLEStore()
    store.load_from_text(DEMO_TLE_TEXT)
    tle_a, tle_b = store.get(25544), store.get(48274)
    assert tle_a is not None and tle_b is not None
    epoch = max(tle_a.epoch, tle_b.epoch)
    tca = (epoch if epoch.tzinfo else epoch.replace(tzinfo=UTC)) + timedelta(hours=AGE_HOURS)
    sigma = sigma_from_tle_age(AGE_HOURS)
    old = compute_pc_for_conjunction(
        pos_primary_km=(7000.0, 0.0, 0.0), vel_primary_km_s=(0.0, 7.5, 0.0),
        pos_secondary_km=(7000.0, 0.0, MISS_KM),
        vel_secondary_km_s=(0.0, 7.5 + REL_SPEED_KM_S, 0.0),
        sigma_primary_km=sigma, sigma_secondary_km=sigma,
    )["probability"]
    co_orbiting, pc_note = co_orbit_flag(tle_a, tle_b, REL_SPEED_KM_S, sigma, sigma)
    event = ConjunctionEvent(
        primary=tle_a.norad_id, secondary=tle_b.norad_id,
        primary_name=tle_a.name, secondary_name=tle_b.name,
        tca=tca, miss_distance_km=MISS_KM, relative_velocity_km_s=REL_SPEED_KM_S,
        risk=classify_risk(MISS_KM, REL_SPEED_KM_S), collision_probability=None,
        co_orbiting=co_orbiting, pc_note=pc_note,
    )
    return event, old, store


def test_reviewer_case_is_flagged_with_the_reason_there_is_no_pc(monkeypatch):
    event, old_pc, store = reviewer_case()
    assert event.risk == RiskLevel.MODERATE and event.co_orbiting == "co-orbiting"
    assert old_pc == pytest.approx(1.19e-4, rel=0.01)
    monkeypatch.setattr(
        "sda.conjunction.find_conjunctions",
        lambda store, norad_ids=None, hours=24.0, threshold_km=10.0, **kw: [event],
    )
    # Thresholds where only the Pc rule could have caught it: miss limit under 1.1 km,
    # risk limit above MODERATE. The old Pc 1.19e-4 passed pc_threshold 1e-4.
    definition = fleet.FleetDefinition(
        name="ops", norad_ids=[25544],
        thresholds=fleet.FleetThresholds(miss_distance_km=1.0, risk_at_or_above=RiskLevel.HIGH),
    )
    result = fleet.screen_fleet(definition, store=store, hours=24.0)
    assert result.events_total == 1
    summary = result.events[0]
    assert summary.probability is None and summary.pc_scaled_to_fleet_hbr is None
    assert summary.flagged
    assert summary.reasons == [f"Pc not applicable (co-orbiting): {event.pc_note}"]


def test_default_thresholds_keep_the_miss_reason_and_add_the_pc_one():
    event, _, _ = reviewer_case()
    summary = fleet._summarize_event(event, fleet.FleetDefinition(name="ops"), {25544})
    assert summary.flagged
    assert summary.reasons[0].startswith("miss 1.100 km within 5 km")
    assert any(r.startswith("Pc not applicable (co-orbiting)") for r in summary.reasons)


def test_beyond_the_screen_threshold_and_negligible_stays_unflagged():
    event, _, _ = reviewer_case()
    far = event.model_copy(update={"miss_distance_km": 20.0, "risk": RiskLevel.NEGLIGIBLE})
    summary = fleet._summarize_event(far, fleet.FleetDefinition(name="ops"), {25544}, 10.0)
    assert not summary.flagged and summary.reasons == []
