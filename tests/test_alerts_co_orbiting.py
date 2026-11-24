"""A co-orbiting event with no Pc still alerts under the Pc rule.

Safety review (2026-11-23): docked and co-orbiting pairs now carry Pc None (the
short-encounter 2D Pc does not apply), which used to drop the Pc-threshold alert
with no reason. The case below is the reviewer's: a MODERATE event at 1.1 km and
30 m/s on 3-day-old elements, whose old 2D Pc of 1.19e-4 alerted at the default
1e-4 threshold. It must still alert, and say why there is no Pc.
"""

from __future__ import annotations

from datetime import UTC, timedelta

import pytest

from sda import alerts
from sda.conjunction import classify_risk, co_orbit_flag
from sda.demo_tles import DEMO_TLE_TEXT
from sda.models import ConjunctionEvent, RiskLevel
from sda.probability import compute_pc_for_conjunction, sigma_from_tle_age
from sda.tle_store import TLEStore

MISS_KM = 1.1
REL_SPEED_KM_S = 0.030
AGE_HOURS = 72.0


def reviewer_case() -> tuple[ConjunctionEvent, float]:
    """(the event as the pipeline now reports it, the 2D Pc it used to carry)."""
    store = TLEStore()
    store.load_from_text(DEMO_TLE_TEXT)
    tle_a, tle_b = store.get(25544), store.get(48274)
    assert tle_a is not None and tle_b is not None
    epoch = max(tle_a.epoch, tle_b.epoch)
    tca = (epoch if epoch.tzinfo else epoch.replace(tzinfo=UTC)) + timedelta(hours=AGE_HOURS)
    sigma = sigma_from_tle_age(AGE_HOURS)

    # The old number: miss across the relative velocity, both sigmas 3 days old.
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
    return event, old


@pytest.fixture(autouse=True)
def clean_alert_state():
    alerts.reset_state()
    yield
    alerts.reset_state()


def test_the_reviewer_case_is_what_it_says():
    event, old_pc = reviewer_case()
    assert event.risk == RiskLevel.MODERATE
    assert event.co_orbiting == "co-orbiting"
    assert event.collision_probability is None and event.pc_note
    # The 2D Pc this event carried before the flag, which alerted at 1e-4.
    assert old_pc == pytest.approx(1.19e-4, rel=0.01)
    assert old_pc >= alerts.AlertRules().pc_threshold


def test_co_orbiting_event_with_no_pc_still_alerts_under_the_pc_rule():
    event, _ = reviewer_case()
    # The Pc rule alone (risk rule off) must not go quiet on it.
    rules = alerts.AlertRules(min_risk=None)
    reasons = alerts.evaluate_event(event, rules)
    assert reasons == [f"Pc not applicable (co-orbiting): {event.pc_note}"]

    sent = alerts.dispatch_alerts(
        [event], alerts.AlertConfig(rules=rules), now=event.tca - timedelta(hours=1))
    assert len(sent) == 1
    assert sent[0].probability is None
    assert sent[0].reasons[0].startswith("Pc not applicable (co-orbiting)")


def test_the_substitute_reason_follows_the_pc_rule_and_the_miss():
    event, _ = reviewer_case()
    # With the Pc rule switched off there is nothing to substitute for.
    assert alerts.evaluate_event(event, alerts.AlertRules(pc_threshold=None, min_risk=None)) == []
    # A co-orbiting pair beyond the default screening threshold, NEGLIGIBLE, stays quiet.
    far = event.model_copy(update={"miss_distance_km": 20.0, "risk": RiskLevel.NEGLIGIBLE})
    assert alerts.evaluate_event(far, alerts.AlertRules(min_risk=None)) == []
    # A LOW one inside it alerts.
    low = event.model_copy(update={"miss_distance_km": 7.0, "risk": RiskLevel.LOW})
    assert alerts.evaluate_event(low, alerts.AlertRules(min_risk=None))
    # An ordinary event with no Pc (not computed) is not given the co-orbiting reason.
    plain = event.model_copy(update={"co_orbiting": None, "pc_note": None})
    assert alerts.evaluate_event(plain, alerts.AlertRules(min_risk=None)) == []


def test_the_screen_threshold_reaches_the_co_orbiting_rule():
    event, _ = reviewer_case()
    rules = alerts.AlertRules(min_risk=None)
    low_at_20 = event.model_copy(update={"miss_distance_km": 20.0, "risk": RiskLevel.NEGLIGIBLE})
    # No threshold passed: the 10 km floor, so a 20 km co-orbiting pair is quiet ...
    assert alerts.evaluate_event(low_at_20, rules) == []
    # ... and inside a 25 km screen it alerts, through dispatch_alerts as well.
    assert alerts.evaluate_event(low_at_20, rules, screen_threshold_km=25.0)
    sent = alerts.dispatch_alerts([low_at_20], alerts.AlertConfig(rules=rules),
                                  now=event.tca, screen_threshold_km=25.0)
    assert len(sent) == 1 and sent[0].reasons[0].startswith("Pc not applicable")
    # A screen tighter than the floor narrows it (MODERATE and up still alert).
    at_7 = event.model_copy(update={"miss_distance_km": 7.0, "risk": RiskLevel.LOW})
    assert alerts.evaluate_event(at_7, rules, screen_threshold_km=5.0) == []
