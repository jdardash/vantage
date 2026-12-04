"""Where the Aircraft layer's positions come from: adsb.lol, and OpenSky only when asked for."""

from __future__ import annotations

import time

import pytest
from fastapi.testclient import TestClient

from sda import aviation
from sda.api import app
from sda.routes import worldview as wv

client = TestClient(app)

AC = {"hex": "3c6444", "flight": "DLH4AB ", "lat": 50.03, "lon": 8.55, "alt_baro": 35000,
      "gs": 450.0, "track": 90.0, "baro_rate": 600, "squawk": "1000", "t": "A320", "seen_pos": 1}


@pytest.fixture
def feed(monkeypatch):
    monkeypatch.delenv(wv.OPENSKY_ENV, raising=False)
    aviation.reset_state()
    wv.reset_flights_cache()
    asked: list[str] = []

    async def opensky(token):
        raise AssertionError("OpenSky was called without SDA_OPENSKY=1")

    async def adsblol(path, priority):
        asked.append(path)
        return {"ac": [dict(AC)], "now": time.time() * 1000}, ""

    monkeypatch.setattr(wv, "_fetch_opensky_states", opensky)
    monkeypatch.setattr(aviation, "_get_adsblol", adsblol)
    yield asked
    aviation.reset_state()
    wv.reset_flights_cache()


def test_aircraft_come_from_adsblol_and_opensky_is_never_called(feed):
    body = client.get("/api/flights?lat=50.1&lon=8.7").json()
    assert feed == ["/v2/point/50/8/250"]
    row = dict(zip(body["fields"], body["rows"][0], strict=True))
    assert body["count"] == 1 and "adsb.lol" in body["source"]
    assert (row["icao24"], row["callsign"], row["source"]) == ("3c6444", "DLH4AB", "adsb")
    assert row["velocity"] == pytest.approx(231.5, abs=0.1) and 10600 < row["alt_m"] < 10700


def test_opensky_is_used_only_when_the_owner_opts_in(feed, monkeypatch):
    async def states(token):
        return 200, {"time": 1, "states": []}

    monkeypatch.setattr(wv, "_fetch_opensky_states", states)
    monkeypatch.setenv(wv.OPENSKY_ENV, "1")
    assert client.get("/api/flights?lat=50.1&lon=8.7").json()["count"] == 0
    assert feed == []
    monkeypatch.setenv(wv.OPENSKY_ENV, "0")
    assert client.get("/api/flights?lat=50.1&lon=8.7").json()["count"] == 1


def test_one_area_is_asked_for_once_and_areas_are_spaced(feed):
    for lon in (8.7, 8.2, 8.7):
        client.get(f"/api/flights?lat=50.1&lon={lon}")
    client.get("/api/flights?lat=10&lon=20")  # another area, too soon
    assert feed == ["/v2/point/50/8/250"]
    aviation._STATE.last_near_at -= aviation.NEAR_GAP_S + 1
    client.get("/api/flights?lat=10&lon=20")
    assert feed[1:] == ["/v2/point/10/20/250"]


def test_a_used_up_allowance_says_so(feed, monkeypatch):
    async def none_left(path, priority):
        return None, "budget"

    monkeypatch.setattr(aviation, "_get_adsblol", none_left)
    body = client.get("/api/flights?lat=50.1&lon=8.7").json()
    assert body["rows"] == [] and "allowance" in body["note"]


def test_an_old_position_is_marked_estimated(feed):
    client.get("/api/flights?lat=50.1&lon=8.7")
    for rec in aviation._STATE.store.values():
        rec["seen_at"] -= 200
        if rec.get("pos_at"):
            rec["pos_at"] -= 200
    rows = aviation.flight_rows(time.time())
    assert [r[wv.FLIGHT_FIELDS.index("source")] for r in rows] == ["estimated"]


def test_a_failed_request_is_not_called_recent_while_it_waits(feed, monkeypatch):
    async def down(path, priority):
        feed.append(path)
        return None, "adsb.lol 503"

    answering = aviation._get_adsblol
    monkeypatch.setattr(aviation, "_get_adsblol", down)
    said = [client.get("/api/flights?lat=50.1&lon=8.7").json().get("note") for _ in range(2)]
    assert said == [aviation.NEAR_NOTES["failed"]] * 2 and len(feed) == 1
    # Once an answer comes, it is recent.
    monkeypatch.setattr(aviation, "_get_adsblol", answering)
    for key in aviation._STATE.near:
        aviation._STATE.near[key] -= aviation.NEAR_REPEAT_S + 1
    aviation._STATE.last_near_at -= aviation.NEAR_GAP_S + 1
    said = [client.get("/api/flights?lat=50.1&lon=8.7").json().get("note") for _ in range(2)]
    assert said == [None, None] and len(feed) == 2
