"""Live conjunction screen (sda.livescreen) and its socket (sda.routes.conjlive)."""

from __future__ import annotations

import asyncio
import time
from datetime import UTC, datetime, timedelta

import pytest
from fastapi.testclient import TestClient

from sda.api import app
from sda.livescreen import (
    LiveScreen,
    diff_events,
    event_key,
    filter_for,
    live_screen_automatic,
    live_screen_hours,
    live_screen_km,
    set_live_screen,
)

T0 = datetime(2026, 11, 20, 12, 0, 30, tzinfo=UTC)


def ev(p, s, tca=T0, risk="LOW", miss=5.0, pc=None):
    return {"primary_norad_id": p, "secondary_norad_id": s, "tca": tca.isoformat(),
            "risk": risk, "miss_distance_km": miss, "pc": pc}


@pytest.fixture
def client():
    # No lifespan: the test installs the live screen it wants.
    set_live_screen(None)
    yield TestClient(app)
    set_live_screen(None)


def test_event_key_is_order_free_and_minute_rounded():
    assert event_key(ev(5, 3)) == "3-5-2026-11-20T12:00Z"
    assert event_key(ev(3, 5, T0 + timedelta(seconds=20))) == "3-5-2026-11-20T12:00Z"


def test_event_key_reads_z_and_offsets_as_utc():
    assert event_key(dict(ev(1, 2), tca="2026-11-20T12:00:59Z")) == "1-2-2026-11-20T12:00Z"
    assert event_key(dict(ev(1, 2), tca="2026-11-20T13:00:10+01:00")) == "1-2-2026-11-20T12:00Z"


def test_diff_events_new_changed_cleared():
    a, b, c = ev(1, 2), ev(3, 4), ev(5, 6)
    d = diff_events([a, b], [dict(b, risk="HIGH"), c])
    assert [event_key(e) for e in d["new"]] == [event_key(c)]
    assert [e["risk"] for e in d["changed"]] == ["HIGH"]
    assert d["cleared"] == [event_key(a)]


def test_diff_ignores_noise_below_reported_precision():
    a = ev(1, 2, miss=5.001, pc=1.23e-5)
    same = dict(a, miss_distance_km=5.004, pc=1.24e-5)
    moved = dict(a, miss_distance_km=5.02)
    assert diff_events([a], [same])["changed"] == []
    assert len(diff_events([a], [moved])["changed"]) == 1
    assert len(diff_events([a], [dict(a, pc=1.4e-5)])["changed"]) == 1


def test_filter_for_ids_and_top():
    events = [ev(1, 2, risk="LOW"), ev(3, 4, risk="CRITICAL"), ev(5, 1, risk="HIGH")]
    assert {e["secondary_norad_id"] for e in filter_for(events, {1})} == {2, 1}
    assert [e["risk"] for e in filter_for(events, None, limit=2)] == ["CRITICAL", "HIGH"]


def test_filter_for_orders_by_pc_within_a_risk():
    events = [ev(1, 2, risk="HIGH", pc=1e-6), ev(3, 4, risk="HIGH", pc=1e-3),
              ev(5, 6, risk="HIGH", pc=None)]
    assert [e["primary_norad_id"] for e in filter_for(events, None)] == [3, 1, 5]


def test_filter_for_puts_known_formations_last_without_touching_risk():
    docked = dict(ev(25544, 2, risk="CRITICAL", miss=0.0), formation_excluded=True)
    events = [docked, ev(3, 4, risk="LOW")]
    top = filter_for(events, None)
    assert [e["primary_norad_id"] for e in top] == [3, 25544]
    assert top[1]["risk"] == "CRITICAL"


def test_co_orbiting_event_with_no_pc_is_never_cut_off_behind_its_tier():
    """Pc None on a co-orbiting event means no 2D Pc applies, not a small one."""
    co = dict(ev(7, 8, risk="MODERATE", miss=1.1), co_orbiting="co-orbiting")
    events = [ev(1, 2, risk="MODERATE", miss=2.0, pc=3e-4),
              ev(3, 4, risk="MODERATE", miss=3.0, pc=2e-5), co,
              ev(5, 6, risk="HIGH", miss=0.9, pc=1e-3)]
    top = filter_for(events, None, limit=2)
    # HIGH first (risk is never reordered), then the co-orbiting MODERATE event.
    assert [e["primary_norad_id"] for e in top] == [5, 7]
    # An ordinary event with no Pc (not computed) still sorts as before.
    plain = ev(9, 10, risk="MODERATE", miss=1.0)
    assert [e["primary_norad_id"] for e in filter_for([plain, events[0]], None)] == [1, 9]


def test_run_once_refuses_overlap():
    calls = []

    def slow():
        calls.append(1)
        time.sleep(0.05)
        return [ev(1, 2)]

    live = LiveScreen(slow, clock=lambda: T0)

    async def both():
        return await asyncio.gather(live.run_once(), live.run_once())

    assert sorted(asyncio.run(both())) == [False, True]
    assert len(calls) == 1
    assert live.snapshot().running is False


def test_failed_screen_keeps_last_good():
    answers = [[ev(1, 2)], RuntimeError("catalog swapped")]

    def fn():
        a = answers.pop(0)
        if isinstance(a, Exception):
            raise a
        return a

    live = LiveScreen(fn, clock=lambda: T0)
    asyncio.run(live.run_once())
    asyncio.run(live.run_once())
    snap = live.snapshot()
    assert len(snap.events) == 1 and snap.error == "catalog swapped" and snap.generated == T0


def test_failed_screen_publishes_error_and_no_clears():
    answers = [[ev(1, 2)], RuntimeError("boom")]

    def fn():
        a = answers.pop(0)
        if isinstance(a, Exception):
            raise a
        return a

    live = LiveScreen(fn, clock=lambda: T0)

    async def go():
        queue = live.subscribe()
        await live.run_once()
        await live.run_once()
        await asyncio.sleep(0)
        return [queue.get_nowait(), queue.get_nowait()]

    first, second = asyncio.run(go())
    assert [event_key(e) for e in first["new"]] == ["1-2-2026-11-20T12:00Z"]
    assert second["error"] == "boom"
    assert second["new"] == second["changed"] == second["cleared"] == []
    assert len(second["events"]) == 1 and second["generated"] == T0.isoformat()


def test_success_after_failure_clears_the_error():
    answers = [RuntimeError("boom"), [ev(1, 2)]]

    def fn():
        a = answers.pop(0)
        if isinstance(a, Exception):
            raise a
        return a

    live = LiveScreen(fn, clock=lambda: T0)
    asyncio.run(live.run_once())
    assert live.snapshot().error == "boom" and live.snapshot().generated is None
    asyncio.run(live.run_once())
    assert live.snapshot().error is None and live.snapshot().generated == T0


def test_env_bounds(monkeypatch):
    monkeypatch.delenv("SDA_LIVE_SCREEN_HOURS", raising=False)
    monkeypatch.setenv("SDA_LIVE_SCREEN_KM", "500")
    assert live_screen_hours() == 6.0 and live_screen_km() == 50.0
    monkeypatch.setenv("SDA_LIVE_SCREEN_HOURS", "-3")
    monkeypatch.setenv("SDA_LIVE_SCREEN_KM", "abc")
    assert live_screen_hours() == 6.0 and live_screen_km() == 10.0
    monkeypatch.setenv("SDA_LIVE_SCREEN_HOURS", "100")
    assert live_screen_hours() == 72.0


def test_automatic_off_when_offline_or_disabled(monkeypatch):
    monkeypatch.delenv("SDA_LIVE_SCREEN", raising=False)
    monkeypatch.delenv("SDA_OFFLINE", raising=False)
    assert live_screen_automatic() is True
    monkeypatch.setenv("SDA_OFFLINE", "1")
    assert live_screen_automatic() is False
    monkeypatch.delenv("SDA_OFFLINE")
    monkeypatch.setenv("SDA_LIVE_SCREEN", "0")
    assert live_screen_automatic() is False


def test_ws_conjunctions_snapshot_then_update(client):
    live = LiveScreen(lambda: [ev(25544, 1, risk="HIGH")], clock=lambda: T0)
    set_live_screen(live)
    with client.websocket_connect("/ws/conjunctions") as ws:
        ws.send_json({"norad_ids": [25544]})
        first = ws.receive_json()
        assert first["type"] == "snapshot" and first["events"] == [] and first["generated"] is None
        asyncio.run(live.run_once())
        upd = ws.receive_json()
        assert upd["type"] == "update" and [e["secondary_norad_id"] for e in upd["new"]] == [1]
        assert upd["generated"] == T0.isoformat()
    set_live_screen(None)


def test_ws_filters_each_client_and_resubscribes(client):
    live = LiveScreen(lambda: [ev(25544, 1, risk="HIGH"), ev(7, 8, risk="LOW")],
                      clock=lambda: T0)
    set_live_screen(live)
    asyncio.run(live.run_once())
    with client.websocket_connect("/ws/conjunctions") as ws:
        ws.send_json({"norad_ids": [7]})
        first = ws.receive_json()
        assert [e["primary_norad_id"] for e in first["events"]] == [7]
        assert first["enabled"] is True and first["generated"] == T0.isoformat()
        assert first["total"] == 2 and first["catalog"]
        ws.send_json({"norad_ids": None})
        again = ws.receive_json()
        assert again["type"] == "snapshot"
        assert [e["risk"] for e in again["events"]] == ["HIGH", "LOW"]


def test_ws_says_off_when_no_live_screen(client):
    with client.websocket_connect("/ws/conjunctions") as ws:
        ws.send_json({"norad_ids": None})
        msg = ws.receive_json()
    assert msg["type"] == "snapshot" and msg["enabled"] is False and msg["events"] == []


def test_status_and_run_routes(client):
    assert client.post("/api/live-screen/run").status_code == 503
    assert client.get("/api/live-screen").json()["enabled"] is False
    live = LiveScreen(lambda: [ev(3, 4, risk="CRITICAL"), ev(1, 2)], clock=lambda: T0)
    set_live_screen(live)
    resp = client.post("/api/live-screen/run")
    assert resp.status_code == 202 and resp.json()["started"] is True
    for _ in range(100):
        if live.snapshot().generated is not None:
            break
        time.sleep(0.01)
    body = client.get("/api/live-screen", params={"norad_ids": "4"}).json()
    assert body["count"] == 2 and [e["risk"] for e in body["events"]] == ["CRITICAL"]
    assert body["generated"] == T0.isoformat() and body["error"] is None


def test_live_screen_fn_matches_globe_request(monkeypatch):
    """The pushed events are the dicts /api/conjunction-globe-data returns, unchanged."""
    # A short window keeps this under the integration budget; the demo catalog still
    # has close pairs inside 50 km in two hours.
    monkeypatch.setenv("SDA_LIVE_SCREEN_HOURS", "2")
    monkeypatch.setenv("SDA_LIVE_SCREEN_KM", "50")
    # In this process; tests/test_livescreen_windows.py runs the worker processes.
    monkeypatch.setenv("SDA_LIVE_SCREEN_WORKERS", "0")
    from sda.demo_tles import DEMO_TLE_TEXT
    from sda.routes.conjlive import live_screen_fn
    from sda.tle_store import TLEStore

    store = TLEStore()
    store.load_from_text(DEMO_TLE_TEXT)
    pushed = live_screen_fn(store)()
    assert pushed, "the demo catalog gave no conjunctions to compare"
    sample = pushed[0]
    for field in ("primary_norad_id", "secondary_norad_id", "tca", "risk", "risk_color",
                  "miss_distance_km", "relative_velocity_km_s", "primary_position",
                  "secondary_position", "bplane", "covariance", "pc"):
        assert field in sample
    assert sample["covariance"]["source"] == "tle-age-estimate"
    assert all("formation_excluded" in e for e in pushed)
    assert len({event_key(e) for e in pushed}) == len(pushed)
