"""Watch lists, areas and alerts (sda.watch, sda.routes.watch).

``evaluate`` is pure, so most tests hand it a snapshot dict and a state. The routes
run on a bare FastAPI app with the snapshot builder replaced, so nothing here
reaches a network or starts the 60 s loop.
"""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

# ports, sanctions and vesselinfo are imported here so their import time is not
# charged to the snapshot test.
from sda import (  # noqa: F401
    alerts,
    aviation,
    forecastgrid,
    maritime,
    ports,
    sanctions,
    vesselinfo,
    watch,
)
from sda.routes import worldview
from sda.routes.watch import router as watch_router

NOW = 1_795_000_000.0  # 2026-11-18 11:06:40 UTC, a fixed clock

# A box over the Thames estuary, [lon, lat].
BOX = [[0.5, 51.3], [1.5, 51.3], [1.5, 51.7], [0.5, 51.7]]


@pytest.fixture(autouse=True)
def _clean(monkeypatch: pytest.MonkeyPatch) -> Any:
    monkeypatch.delenv(watch.WATCH_FILE_ENV, raising=False)
    monkeypatch.delenv(alerts.WEBHOOK_ENV, raising=False)
    monkeypatch.setattr(watch, "ensure_loop", lambda: None)
    watch.reset()
    alerts.reset_state()
    aviation.reset_state()
    yield
    watch.reset()
    alerts.reset_state()
    aviation.reset_state()


def ac(hex_id: str, lat: float, lon: float, **extra: Any) -> dict[str, Any]:
    rec = {"hex": hex_id, "callsign": "TEST1", "registration": "G-TEST", "type": "A320",
           "operator": "", "military": False, "private": False, "privacy": "public",
           "lat": lat, "lon": lon, "squawk": "1000"}
    rec.update(extra)
    return rec


def ship(mmsi: str, lat: float, lon: float, sog: float | None, **extra: Any) -> dict[str, Any]:
    rec = {"mmsi": mmsi, "name": f"SHIP {mmsi[-3:]}", "lat": lat, "lon": lon, "sog_kn": sog,
           "imo": "", "type_name": "Tanker", "sanctioned": False, "in_port": False}
    rec.update(extra)
    return rec


def snap(now: float = NOW, **parts: Any) -> dict[str, Any]:
    sources = {name: {"ok": True} for name in (
        "aircraft", "vessels", "weather", "cyclones", "earthquake", "conflict", "fire",
        "outage")}
    sources.update(parts.pop("sources", {}))
    base: dict[str, Any] = {"now": now, "aircraft": [], "vessels": [], "weather": {},
                            "cyclones": [], "events": [], "point_country": {},
                            "sources": sources}
    base.update(parts)
    return base


def area_rule(**extra: Any) -> dict[str, Any]:
    raw: dict[str, Any] = {"kind": "area", "polygon": BOX, "label": "Estuary"}
    raw.update(extra)
    return watch.make_rule(raw, now=NOW)


# ---------------------------------------------------------------------------
# Enter and leave
# ---------------------------------------------------------------------------


def test_enter_fires_once():
    rules = [area_rule()]
    state: dict[str, Any] = {}
    fired = []
    for i in range(5):
        inside = snap(NOW + 60 * i, aircraft=[ac("abc123", 51.5, 1.0)])
        events, state = watch.evaluate(rules, inside, state)
        fired += events
    assert [e["transition"] for e in fired] == ["enter"]
    assert fired[0]["text"] == "TEST1 G-TEST (A320) entered Estuary"
    assert fired[0]["webhook"] is False


def test_leave_fires_after_enter():
    rules = [area_rule()]
    _, state = watch.evaluate(rules, snap(aircraft=[ac("abc123", 51.5, 1.0)]), {})
    outside = snap(NOW + 60, aircraft=[ac("abc123", 52.5, 1.0)])
    events, state = watch.evaluate(rules, outside, state)
    assert [(e["transition"], e["key"]) for e in events] == [("leave", "ac:abc123")]
    again, _ = watch.evaluate(rules, snap(NOW + 120, aircraft=[ac("abc123", 52.6, 1.0)]), state)
    assert again == []


def test_absent_aircraft_waits_for_grace_then_leaves():
    rules = [area_rule()]
    _, state = watch.evaluate(rules, snap(aircraft=[ac("abc123", 51.5, 1.0)]), {})
    quiet, state = watch.evaluate(rules, snap(NOW + 300), state)
    assert quiet == []
    gone, _ = watch.evaluate(rules, snap(NOW + watch.AIRCRAFT_GRACE_S + 1), state)
    assert [e["transition"] for e in gone] == ["leave"]
    assert "no longer reported" in gone[0]["text"]


def test_source_down_holds_state_and_says_nothing():
    rules = [area_rule()]
    _, state = watch.evaluate(rules, snap(aircraft=[ac("abc123", 51.5, 1.0)]), {})
    down = snap(NOW + 3600, sources={"aircraft": {"ok": False}, "vessels": {"ok": False}})
    events, state = watch.evaluate(rules, down, state)
    assert events == []
    assert "ac:abc123" in state["inside"][rules[0]["id"]]


def test_area_filters_and_antimeridian():
    across = [[179.0, -1.0], [-179.0, -1.0], [-179.0, 1.0], [179.0, 1.0]]
    mil = area_rule(polygon=across, filter="military")
    emer = area_rule(polygon=across, filter="emergency")
    tank = area_rule(polygon=across, filter="ship_type", ship_type="tanker")
    s = snap(aircraft=[ac("aaa111", 0.0, 179.5, military=True),
                       ac("bbb222", 0.0, -179.5, squawk="7700"),
                       ac("ccc333", 0.0, 170.0, military=True)],
             vessels=[ship("211000001", 0.2, -179.8, 12.0),
                      ship("211000002", 0.2, -179.8, 12.0, type_name="Cargo")])
    events, _ = watch.evaluate([mil, emer, tank], s, {})
    got = {(e["rule_id"], e["key"]) for e in events}
    assert got == {(mil["id"], "ac:aaa111"), (emer["id"], "ac:bbb222"),
                   (tank["id"], "ship:211000001")}
    assert any("squawking 7700 (emergency)" in e["text"] for e in events)


def test_identity_rules():
    by_cs = watch.make_rule({"kind": "aircraft", "field": "callsign", "value": "baw"}, now=NOW)
    by_imo = watch.make_rule({"kind": "vessel", "field": "imo", "value": "IMO 9321483"}, now=NOW)
    s = snap(aircraft=[ac("abc123", 10, 10, callsign="BAW117")],
             vessels=[ship("235000001", 1, 1, 10.0, imo="9321483")])
    events, _ = watch.evaluate([by_cs, by_imo], s, {})
    assert {e["key"] for e in events} == {"ac:abc123", "ship:235000001"}


# ---------------------------------------------------------------------------
# Private aircraft
# ---------------------------------------------------------------------------


def test_private_aircraft_never_matched():
    by_type = watch.make_rule({"kind": "aircraft", "field": "type", "value": "GLF6"}, now=NOW)
    by_hex = watch.make_rule({"kind": "aircraft", "field": "hex", "value": "a1b2c3"}, now=NOW)
    secret = ac("a1b2c3", 51.5, 1.0, type="GLF6", private=True, callsign="", registration="")
    raw_flags = ac("a1b2c4", 51.5, 1.0, type="GLF6", dbFlags=8)
    events, _ = watch.evaluate([by_type, by_hex, area_rule()],
                               snap(aircraft=[secret, raw_flags]), {})
    assert events == []


def client(monkeypatch: pytest.MonkeyPatch, snapshot: dict[str, Any] | None = None
           ) -> TestClient:
    async def fake_snapshot(rules: Any, now: float | None = None,
                            anon_salt: str = "") -> dict[str, Any]:
        return snapshot if snapshot is not None else snap()

    monkeypatch.setattr(watch, "build_snapshot", fake_snapshot)
    app = FastAPI()
    app.include_router(watch_router)
    return TestClient(app)


def test_private_identity_rule_rejected(monkeypatch):
    aviation.ingest({"now": NOW * 1000, "ac": [
        {"hex": "a1b2c3", "dbFlags": 8, "r": "N123AB", "flight": "LADD1 ", "lat": 40.0,
         "lon": -105.0, "seen_pos": 1}]}, now_s=NOW)
    c = client(monkeypatch)
    r = c.post("/api/watch/rules", json={"kind": "aircraft", "field": "hex", "value": "A1B2C3"})
    assert r.status_code == 422
    assert r.json()["detail"] == "This aircraft's owner asked for it not to be tracked"
    assert c.get("/api/watch/rules").json()["count"] == 0
    # The parsed record keeps no registration for a private aircraft, so the hex is
    # what identifies it; a raw adsb.lol record is refused by registration too.
    raw = {"hex": "a1b2c3", "dbFlags": 4, "r": "N123AB", "flight": "LADD1"}
    by_reg = watch.make_rule({"kind": "aircraft", "field": "registration", "value": "n-123ab"})
    assert watch.private_identity(by_reg, [raw]) is True
    # The same rule for a public aircraft is fine.
    ok = c.post("/api/watch/rules", json={"kind": "aircraft", "field": "hex", "value": "a1b2c4"})
    assert ok.status_code == 201


# ---------------------------------------------------------------------------
# Proximity
# ---------------------------------------------------------------------------


def test_proximity_needs_both_slow():
    rule = watch.make_rule({"kind": "proximity", "distance_m": 500}, now=NOW)
    # About 220 m apart.
    a = (25.0, 55.0)
    b = (25.002, 55.0)

    def run(sog_a: float | None, sog_b: float | None, **extra_b: Any) -> list[dict[str, Any]]:
        s = snap(vessels=[ship("470000001", *a, sog_a), ship("470000002", *b, sog_b, **extra_b)])
        return watch.evaluate([rule], s, {})[0]

    assert run(0.3, 3.0) == []
    assert run(0.3, None) == []
    assert run(0.3, 0.2, in_port=True) == []
    both = run(0.3, 0.2)
    assert [(e["key"], e["transition"]) for e in both] == [("pair:470000001|470000002", "enter")]
    assert "m apart, both under 1 kn, outside port areas" in both[0]["text"]
    far = snap(vessels=[ship("470000001", *a, 0.3), ship("470000002", 25.01, 55.0, 0.2)])
    assert watch.evaluate([rule], far, {})[0] == []


# ---------------------------------------------------------------------------
# Weather
# ---------------------------------------------------------------------------


def weather_point(gusts: list[float], temps: list[float] | None = None) -> dict[str, Any]:
    times = [NOW - 1800 + 3600 * i for i in range(len(gusts))]
    return {"times": times, "gust": gusts, "rain": [0.0] * len(gusts),
            "temp": temps or [10.0] * len(gusts)}


def test_weather_threshold():
    rule = watch.make_rule({"kind": "weather", "lat": 50.0, "lon": -4.0, "metric": "gust",
                            "threshold": 20, "horizon_h": 6}, now=NOW)
    key = watch.point_key(50.0, -4.0)
    calm = snap(weather={key: weather_point([8, 9, 10, 11, 12, 30, 31, 33])})
    # The gusts past 20 m/s are 4.5 and 5.5 h out, inside the 6 h horizon.
    events, state = watch.evaluate([rule], calm, {})
    assert [e["transition"] for e in events] == ["start"]
    assert "Wind gusts reach 31 m/s at Wed 16:36 UTC" in events[0]["text"]
    assert "threshold 20 m/s" in events[0]["text"]
    same, state = watch.evaluate([rule], calm, state)
    assert same == []
    eased = snap(NOW + 60, weather={key: weather_point([8, 9, 10, 11, 12, 13, 14, 15])})
    ended, _ = watch.evaluate([rule], eased, state)
    assert [e["transition"] for e in ended] == ["end"]
    # Beyond the horizon it does not count.
    short = dict(rule, horizon_h=2)
    assert watch.evaluate([short], calm, {})[0] == []
    # No data for the point: no event, state held.
    held, kept = watch.evaluate([rule], snap(), state)
    assert held == [] and kept["inside"][rule["id"]]


def test_weather_cold_and_now():
    rule = watch.make_rule({"kind": "weather", "lat": 60.0, "lon": 10.0,
                            "metric": "temp_below", "threshold": -10, "horizon_h": 0}, now=NOW)
    key = watch.point_key(60.0, 10.0)
    cold = snap(weather={key: weather_point([1, 1], temps=[-12.5, 0.0])})
    events, _ = watch.evaluate([rule], cold, {})
    assert len(events) == 1 and "falls to -12.5 C now" in events[0]["text"]


def test_cyclone_cone_covers_point():
    rule = watch.make_rule({"kind": "weather", "lat": 25.0, "lon": -80.0,
                            "metric": "cyclone"}, now=NOW)
    cone = [[[-82.0, 23.0], [-78.0, 23.0], [-78.0, 27.0], [-82.0, 27.0], [-82.0, 23.0]]]
    storm = {"id": "al052026", "name": "Erin", "category": "Hurricane (category 2)",
             "cone": cone, "lat": 20.0, "lon": -75.0, "forecast_points": []}
    events, _ = watch.evaluate([rule], snap(cyclones=[storm]), {})
    assert len(events) == 1 and "forecast cone covers the point" in events[0]["text"]
    far = dict(storm, cone=[], lat=40.0, lon=-40.0)
    assert watch.evaluate([rule], snap(cyclones=[far]), {})[0] == []


# ---------------------------------------------------------------------------
# Events
# ---------------------------------------------------------------------------


def test_event_radius_window_and_magnitude():
    rule = watch.make_rule({"kind": "event", "lat": 35.0, "lon": 139.0, "radius_km": 100,
                            "min_magnitude": 5.0}, now=NOW)
    events = [
        {"source": "earthquake", "id": "q1", "lat": 35.5, "lon": 139.2, "magnitude": 5.6,
         "time": NOW - 3600, "title": "M5.6 near Tokyo"},
        {"source": "earthquake", "id": "q2", "lat": 35.5, "lon": 139.2, "magnitude": 4.1,
         "time": NOW - 3600, "title": "small"},
        {"source": "earthquake", "id": "q3", "lat": 35.5, "lon": 139.2, "magnitude": 6.0,
         "time": NOW - 3 * 86400, "title": "old"},
        {"source": "earthquake", "id": "q4", "lat": 40.0, "lon": 139.2, "magnitude": 6.0,
         "time": NOW - 60, "title": "far"},
    ]
    got, state = watch.evaluate([rule], snap(events=events), {})
    assert [(e["key"], e["transition"]) for e in got] == [("earthquake:q1", "start")]
    # An earthquake leaving the feed ends nothing; a fire leaving it does.
    quiet, state = watch.evaluate([rule], snap(NOW + 60), state)
    assert quiet == [] and state["inside"][rule["id"]] == {}
    fire = {"source": "fire", "id": "f1", "lat": 35.1, "lon": 139.1, "title": "Big fire",
            "rings": [[[139.0, 35.0], [139.2, 35.0], [139.2, 35.2], [139.0, 35.0]]]}
    started, state = watch.evaluate([rule], snap(events=[fire]), state)
    assert [e["transition"] for e in started] == ["start"]
    ended, _ = watch.evaluate([rule], snap(NOW + 120), state)
    assert [e["transition"] for e in ended] == ["end"]


def test_outage_by_country():
    rule = watch.make_rule({"kind": "event", "lat": 33.3, "lon": 44.4,
                            "sources": ["outage"]}, now=NOW)
    out = {"source": "outage", "id": "IQ", "iso2": "IQ", "title": "Internet outage in Iraq"}
    s = snap(events=[out], point_country={watch.point_key(33.3, 44.4): "IQ"})
    events, _ = watch.evaluate([rule], s, {})
    assert [e["key"] for e in events] == ["outage:IQ"]
    elsewhere = snap(events=[out], point_country={watch.point_key(33.3, 44.4): "SY"})
    assert watch.evaluate([rule], elsewhere, {})[0] == []


# ---------------------------------------------------------------------------
# Rules, the store and the routes
# ---------------------------------------------------------------------------


@pytest.mark.parametrize(("raw", "sentence"), [
    ({"kind": "area", "polygon": [[0, 0], [1, 1]]}, "An area needs at least three points."),
    ({"kind": "aircraft", "field": "hex", "value": "xyz"}, "A hex address is six characters"),
    ({"kind": "vessel", "field": "mmsi", "value": "123"}, "An MMSI is nine digits."),
    ({"kind": "weather", "metric": "gust"}, "Pick the point to watch."),
    ({"kind": "aircraft", "field": "seat", "value": "1A"}, "Pick what to watch the aircraft"),
])
def test_make_rule_says_why(raw, sentence):
    with pytest.raises(ValueError, match=sentence):
        watch.make_rule(raw, now=NOW)


def test_state_survives_reload(tmp_path: Path):
    path = tmp_path / "watch.json"
    store = watch.WatchStore(path)
    rule = store.add_rule(area_rule())
    inside = snap(aircraft=[ac("abc123", 51.5, 1.0)])
    events, state = watch.evaluate(store.list_rules(), inside, store.state)
    kept = store.commit(events, state, [rule["id"]])
    assert [e["seq"] for e in kept] == [1]

    reloaded = watch.WatchStore(path)
    assert [r["id"] for r in reloaded.list_rules()] == [rule["id"]]
    assert reloaded.seq == 1 and reloaded.events_since(0, 10)[0]["transition"] == "enter"
    again, state = watch.evaluate(reloaded.list_rules(), dict(inside, now=NOW + 60),
                                  reloaded.state)
    assert again == []
    left, state = watch.evaluate(reloaded.list_rules(),
                                 snap(NOW + 120, aircraft=[ac("abc123", 53.0, 1.0)]), state)
    assert [e["seq"] for e in reloaded.commit(left, state, [rule["id"]])] == [2]
    assert json.loads(path.read_text(encoding="utf-8"))["seq"] == 2


def test_unreadable_file_is_kept_aside(tmp_path: Path):
    path = tmp_path / "watch.json"
    path.write_text("{broken", encoding="utf-8")
    store = watch.WatchStore(path)
    assert store.list_rules() == []
    assert "could not be read" in store.error
    assert list(tmp_path.glob("watch.bad-*.json"))


class FakeHttp:
    def __init__(self) -> None:
        self.posts: list[tuple[str, dict[str, Any]]] = []

    def post(self, url: str, json: dict[str, Any]) -> Any:  # noqa: A002
        self.posts.append((url, json))
        return type("R", (), {"status_code": 204})()


def test_no_webhook_by_default(monkeypatch):
    monkeypatch.setenv(alerts.WEBHOOK_ENV, "generic=https://hooks.example.test/watch")
    alerts.reset_state()
    http = FakeHttp()
    quiet = area_rule()
    events, _ = watch.evaluate([quiet], snap(aircraft=[ac("abc123", 51.5, 1.0)]), {})
    assert watch.deliver(events, client=http) == [] and http.posts == []

    loud = area_rule(webhook=True)
    events, _ = watch.evaluate([loud], snap(aircraft=[ac("abc123", 51.5, 1.0)]), {})
    sent = watch.deliver(events, client=http)
    assert [p[0] for p in http.posts] == ["https://hooks.example.test/watch"]
    assert http.posts[0][1]["source"] == "vantage watch"
    assert sent[0]["ok"] is True and sent[0]["target"] == "https://hooks.example.test/..."

    # A rule that asks, but no URL configured: nothing is posted.
    monkeypatch.delenv(alerts.WEBHOOK_ENV)
    alerts.reset_state()
    http2 = FakeHttp()
    assert watch.deliver(events, client=http2) == [] and http2.posts == []


def test_routes_add_list_run_events_delete(monkeypatch, tmp_path: Path):
    monkeypatch.setenv(watch.WATCH_FILE_ENV, str(tmp_path / "w.json"))
    c = client(monkeypatch, snap(aircraft=[ac("abc123", 51.5, 1.0)]))
    made = c.post("/api/watch/rules", json={"kind": "area", "polygon": BOX})
    assert made.status_code == 201
    rid = made.json()["id"]
    assert made.json()["label"] == "Area: aircraft and ships"
    bad = c.post("/api/watch/rules", json={"kind": "area", "polygon": [[0, 0]]})
    assert bad.status_code == 422
    assert bad.json()["detail"] == "An area needs at least three points."

    ran = c.post("/api/watch/run").json()
    assert ran["ran"] is True and ran["new_events"] == 1 and ran["count"] == 1
    assert ran["rules"][0]["inside_count"] == 1
    assert c.post("/api/watch/run").json()["ran"] is False  # ten-second floor

    ev = c.get("/api/watch/events", params={"since": 0}).json()
    assert ev["last_seq"] == 1 and ev["events"][0]["transition"] == "enter"
    assert c.get("/api/watch/events", params={"since": 1}).json()["events"] == []

    listing = c.get("/api/watch/rules").json()
    assert listing["persistent"] is True and listing["storage_note"] == watch.FILE_NOTE
    assert c.delete(f"/api/watch/rules/{rid}").json() == {"deleted": rid}
    assert c.delete(f"/api/watch/rules/{rid}").status_code == 404


def test_memory_mode_says_so(monkeypatch):
    c = client(monkeypatch)
    body = c.get("/api/watch/rules").json()
    assert body["persistent"] is False
    assert body["storage_note"].startswith("Rules last until the server stops.")
    assert "PIA, LADD" in body["limits"]


def test_run_once_posts_only_asked_rules(monkeypatch):
    monkeypatch.setenv(alerts.WEBHOOK_ENV, "https://hooks.example.test/x")
    alerts.reset_state()

    async def fake_snapshot(rules: Any, now: float | None = None,
                            anon_salt: str = "") -> dict[str, Any]:
        return snap(aircraft=[ac("abc123", 51.5, 1.0)])

    monkeypatch.setattr(watch, "build_snapshot", fake_snapshot)
    store = watch.WatchStore(None)
    store.add_rule(area_rule())
    http = FakeHttp()
    import asyncio

    kept = asyncio.run(watch.run_once(store, client=http))  # type: ignore[arg-type]
    assert len(kept) == 1 and http.posts == []


# ---------------------------------------------------------------------------
# Snapshot builder (layer caches; upstream calls replaced)
# ---------------------------------------------------------------------------


def test_opensky_only_ladd_never_identified(monkeypatch):
    """A LADD aircraft seen only through OpenSky: adsb.lol has not confirmed its flags,
    so no identity rule fires for it and an area rule counts it with no address or
    callsign. Once adsb.lol reports it as LADD it stays out of every rule."""
    import asyncio
    import time

    now = time.time()
    monkeypatch.setattr(worldview, "_FLIGHTS_CACHE", (time.monotonic(), {"flights": [
        {"icao24": "a1b2c3", "callsign": "LADD1", "lat": 51.4, "lon": 1.1}]}))
    rules = [watch.make_rule({"kind": "aircraft", "field": f, "value": v}, now=NOW)
             for f, v in (("hex", "a1b2c3"), ("callsign", "LADD1"),
                          ("registration", "N123AB"), ("operator", "LADD"))]
    rules.append(area_rule())
    store = watch.WatchStore(None)
    s = asyncio.run(watch.build_snapshot(rules, now, store.anon_salt))
    assert [r["privacy"] for r in s["aircraft"]] == ["unknown"]
    assert not any(watch.aircraft_matches(r, s["aircraft"][0]) for r in rules[:4])
    events, state = watch.evaluate(rules, s, {})
    assert [e["rule_id"] for e in events] == [rules[4]["id"]]
    ev = events[0]
    assert ev["key"].startswith("ac:anon-") and ev["label"] == watch.ANON_LABEL
    dumped = json.dumps([events, state]).lower()
    assert "a1b2c3" not in dumped and "ladd1" not in dumped
    # The same address keeps the same stand-in, so it enters once and not again.
    again, _ = watch.evaluate(rules, asyncio.run(
        watch.build_snapshot(rules, now, store.anon_salt)), state)
    assert again == []
    # adsb.lol then reports it with the LADD flag: still no identity, and out of areas.
    aviation.ingest({"ac": [{"hex": "a1b2c3", "dbFlags": 8, "flight": "LADD1",
                             "lat": 51.4, "lon": 1.1, "seen_pos": 1}]}, now_s=now)
    s2 = asyncio.run(watch.build_snapshot(rules, now, store.anon_salt))
    assert [r["privacy"] for r in s2["aircraft"]] == ["private"]
    assert not any(watch.aircraft_matches(r, s2["aircraft"][0]) for r in rules[:4])
    assert watch._area_matches(rules[4], s2) == {}


def test_snapshot_reads_layer_caches(monkeypatch):
    import asyncio
    import time

    monkeypatch.delenv("AISSTREAM_API_KEY", raising=False)
    now = time.time()
    aviation.ingest({"ac": [
        {"hex": "abc123", "flight": "RCH123", "t": "C17", "dbFlags": 1, "lat": 51.5,
         "lon": 1.0, "seen_pos": 1},
        {"hex": "a1b2c3", "dbFlags": 8, "lat": 51.5, "lon": 1.0, "seen_pos": 1}]}, now_s=now)
    monkeypatch.setattr(worldview, "_FLIGHTS_CACHE", (time.monotonic(), {"flights": [
        {"icao24": "a1b2c3", "callsign": "LADD1", "lat": 51.4, "lon": 1.1},
        {"icao24": "def456", "callsign": "EZY12", "lat": 51.4, "lon": 1.1}]}))
    calls: list[str] = []

    async def fake_fetch(url: str) -> tuple[int, object]:
        calls.append(url)
        return 200, {"hourly": {"time": [now], "temperature_2m": [5.0],
                                "precipitation": [0.0], "wind_gusts_10m": [27.0]}}

    monkeypatch.setattr(forecastgrid, "fetch_open_meteo", fake_fetch)
    rules = [area_rule(), watch.make_rule({"kind": "vessel", "field": "mmsi",
                                           "value": "235000001"}),
             watch.make_rule({"kind": "weather", "lat": 51.0, "lon": 1.0, "threshold": 20})]
    s = asyncio.run(watch.build_snapshot(rules, now))
    by_hex = {r["hex"]: r for r in s["aircraft"]}
    anon = watch.anon_id("def456", watch._PROCESS_SALT)
    assert set(by_hex) == {"abc123", "a1b2c3", anon}
    assert by_hex["a1b2c3"]["private"] is True  # known private from adsb.lol, so never watched
    assert by_hex[anon]["privacy"] == "unknown" and by_hex[anon]["callsign"] == ""
    assert s["sources"]["aircraft"]["ok"] is True
    assert s["sources"]["vessels"] == {"ok": False, "note": watch_key_missing()}
    assert s["weather"][watch.point_key(51.0, 1.0)]["gust"] == [27.0]
    assert "wind_gusts_10m" in calls[0] and "wind_speed_unit=ms" in calls[0]
    events, _ = watch.evaluate(rules, s, {})
    assert sorted(e["key"] for e in events) == ["ac:abc123", f"ac:{anon}", "wx:gust"]
    # A second build inside 30 minutes reuses the weather answer.
    asyncio.run(watch.build_snapshot(rules, now))
    assert len(calls) == 1


def watch_key_missing() -> str:
    return maritime.KEY_MISSING


def test_parse_point_forecast_shapes():
    one = {"hourly": {"time": [1, 2], "wind_gusts_10m": [3, 4]}}
    assert watch.parse_point_forecast(one, 1)[0]["gust"] == [3, 4]
    many = [one, {"error": True}]
    parsed = watch.parse_point_forecast(many, 3)
    assert parsed[0] is not None and parsed[1] is None and parsed[2] is None
    aq = watch.parse_point_forecast({"hourly": {"time": [1], "us_aqi": [160]}}, 1)[0]
    assert aq["aqi"] == [160] and aq["aqi_times"] == [1]
