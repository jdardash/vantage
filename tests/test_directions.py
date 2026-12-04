"""Directions on free routers (sda.directions, POST /api/directions).

Fixtures were captured once from the live servers on 2026-11-23 and trimmed
(tests/data): a car route across Kano from FOSSGIS OSRM (step intersections and
waypoint hints dropped), OSRM's NoRoute answer for Honolulu to Los Angeles by
bicycle, a Transitous plan across Berlin (first two itineraries, debug output
and alternatives dropped), Transitous's empty plan for Kano, which no
timetable covers, and a BRouter hiking-mountain route in the Bernese Alps
(brouter_hike_bernese.json, untrimmed). The routers themselves are replaced by a fake that records
the URLs it was sent.
"""

from __future__ import annotations

import json
from datetime import UTC, datetime
from pathlib import Path

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

from sda import directions
from sda.directions import (
    MODES,
    Route,
    climb,
    decode_polyline,
    format_distance,
    format_hours,
    naismith_s,
    osrm_instruction,
    parse_brouter,
    parse_osrm,
    parse_transit,
    tranter_s,
)
from sda.routes.directions import router

DATA = Path(__file__).resolve().parent / "data"
KANO_FROM = [8.52, 12.0]
KANO_TO = [8.545, 11.98]


def load(name: str) -> dict:
    return json.loads((DATA / name).read_text(encoding="utf-8"))


class FakeRouter:
    """Stands in for sda.directions.fetch_json and keeps every URL."""

    def __init__(self, status: int, body: object) -> None:
        self.status = status
        self.body = body
        self.urls: list[str] = []

    async def __call__(self, url: str, host: str) -> tuple[int, object]:
        self.urls.append(url)
        return self.status, self.body


def fake(monkeypatch: pytest.MonkeyPatch, status: int, body: object) -> FakeRouter:
    router_ = FakeRouter(status, body)
    monkeypatch.setattr(directions, "fetch_json", router_)
    directions.clear_cache()
    return router_


@pytest.fixture
def client() -> TestClient:
    app = FastAPI()
    app.include_router(router)
    return TestClient(app)


@pytest.fixture
def fake_osrm_car(monkeypatch: pytest.MonkeyPatch) -> FakeRouter:
    return fake(monkeypatch, 200, load("osrm_car_kano.json"))


@pytest.fixture
def fake_osrm_noroute(monkeypatch: pytest.MonkeyPatch) -> FakeRouter:
    # OSRM answers NoRoute with HTTP 400 and a JSON body.
    return fake(monkeypatch, 400, load("osrm_noroute.json"))


@pytest.fixture
def fake_osrm_429(monkeypatch: pytest.MonkeyPatch) -> FakeRouter:
    return fake(monkeypatch, 429, None)


# ---------------------------------------------------------------- parsing


def test_parse_osrm_car():
    r = parse_osrm(load("osrm_car_kano.json"), "drive")
    assert r is not None
    assert r.distance_m > 0 and r.geometry[0] == pytest.approx(KANO_FROM, abs=1e-3)
    assert r.steps[-1].instruction == "Arrive at your destination"
    assert r.mode == "drive" and r.distance_m == pytest.approx(5437)
    assert r.duration_s == pytest.approx(355.2)
    assert len(r.geometry) == 154 and r.geometry[-1] == pytest.approx(KANO_TO, abs=1e-3)
    assert [s.instruction for s in r.steps[:5]] == [
        "Head south",
        "At the end of the road, turn left onto YOLA ROAD",
        "Turn right",
        "Turn right onto Kofar Mata Road (F128)",
        "Turn left onto Emir Palace Road",
    ]
    first = r.steps[0]
    assert (first.lon, first.lat) == pytest.approx((8.520119, 11.999969), abs=1e-6)
    assert first.distance_m == pytest.approx(146.8)
    assert len(r.legs) == 1 and r.legs[0].mode == "drive" and r.legs[0].depart is None
    assert "OpenStreetMap" in r.attribution and "OSRM" in r.source


def test_parse_osrm_intermediate_stop():
    data = load("osrm_car_kano.json")
    leg = data["routes"][0]["legs"][0]
    data["routes"][0]["legs"] = [leg, json.loads(json.dumps(leg))]
    r = parse_osrm(data, "drive")
    assert r is not None
    arrivals = [s.instruction for s in r.steps if s.instruction.startswith("Arrive")]
    assert arrivals == ["Arrive at stop 1", "Arrive at your destination"]
    assert len(r.legs) == 2


def test_parse_osrm_no_route():
    assert parse_osrm(load("osrm_noroute.json"), "cycle") is None
    assert parse_osrm({"code": "Ok", "routes": []}, "walk") is None
    assert parse_osrm({}, "walk") is None


def test_instruction_text():
    step = {"maneuver": {"type": "turn", "modifier": "left"}, "name": "Murtala Mohammed Way"}
    assert osrm_instruction(step) == "Turn left onto Murtala Mohammed Way"


@pytest.mark.parametrize(("step", "text"), [
    ({"maneuver": {"type": "new name"}, "name": "", "distance": 398}, "Continue for 400 m"),
    ({"maneuver": {"type": "continue", "modifier": "straight"}, "name": "Zaria Road"},
     "Continue straight onto Zaria Road"),
    ({"maneuver": {"type": "depart", "bearing_after": 92}, "name": "Bello Road"},
     "Head east on Bello Road"),
    ({"maneuver": {"type": "roundabout", "exit": 2}, "name": "Airport Road"},
     "At the roundabout, take the 2nd exit onto Airport Road"),
    ({"maneuver": {"type": "fork", "modifier": "slight right"}, "name": ""},
     "Keep slightly right at the fork"),
    ({"maneuver": {"type": "off ramp", "modifier": "right"}, "name": "", "ref": "A2"},
     "Take the exit on the right onto A2"),
    ({"maneuver": {"type": "turn", "modifier": "uturn"}, "name": ""}, "Make a U-turn"),
    ({"maneuver": {"type": "end of road", "modifier": "right"}, "name": "A", "ref": "A"},
     "At the end of the road, turn right onto A"),
    ({"maneuver": {"type": "arrive", "modifier": "left"}}, "Arrive at your destination"),
    ({}, "Continue"),
])
def test_instruction_forms(step, text):
    assert osrm_instruction(step) == text


def test_format_distance():
    assert [format_distance(m) for m in (4, 398, 850, 1000, 12_449, 245_400)] == [
        "10 m", "400 m", "850 m", "1.0 km", "12.4 km", "245 km"]


def test_decode_polyline():
    # Google's documented example, at precision 5.
    pts = decode_polyline("_p~iF~ps|U_ulLnnqC_mqNvxq`@", 5)
    flat = [x for p in pts for x in p]
    assert flat == pytest.approx([-120.2, 38.5, -120.95, 40.7, -126.453, 43.252])


def test_parse_transit_legs():
    plan = parse_transit(load("transitous_plan.json"))
    assert plan is not None
    assert [leg.mode for leg in plan.legs][0] == "WALK"
    assert [leg.mode for leg in plan.legs] == ["WALK", "SUBURBAN", "WALK"]
    ride = plan.legs[1]
    assert ride.name == "S3" and ride.headsign == "S Charlottenburg Bhf (Berlin)"
    assert ride.depart == datetime(2026, 11, 24, 8, 7, tzinfo=UTC)
    assert ride.arrive == datetime(2026, 11, 24, 8, 18, tzinfo=UTC)
    assert ride.color == "#0066ad" and ride.stops == 5
    assert ride.geometry[0] == pytest.approx([13.4024, 52.5227], abs=1e-3)
    assert plan.mode == "transit" and plan.duration_s == 1200
    assert plan.geometry[0] == pytest.approx([13.405, 52.52], abs=1e-3)
    assert plan.geometry[-1] == pytest.approx([13.3326, 52.5075], abs=1e-3)
    assert 5000 < plan.distance_m < 9000
    assert [s.instruction for s in plan.steps] == [
        "Walk 500 m to S Hackescher Markt (Berlin)",
        "Take the S3 towards S Charlottenburg Bhf (Berlin)",
        "Get off at S+U Zoologischer Garten Bhf (Berlin) after 5 stops",
        "Walk 100 m to your destination",
        "Arrive at your destination",
    ]
    assert "Transitous" in plan.attribution


def test_parse_transit_none():
    assert parse_transit(load("transitous_none.json")) is None
    assert parse_transit({}) is None


def test_route_dict_is_json_ready():
    r = parse_transit(load("transitous_plan.json"))
    assert isinstance(r, Route)
    d = r.to_dict()
    json.dumps(d)
    assert d["legs"][1]["depart"] == "2026-11-24T08:07:00Z"
    assert set(d["steps"][0]) == {"instruction", "distance_m", "duration_s", "lon", "lat"}


# ---------------------------------------------------------------- the route


def test_route_drive(client, fake_osrm_car):
    r = client.post("/api/directions", json={"mode": "drive", "points": [KANO_FROM, KANO_TO]})
    assert r.status_code == 200
    body = r.json()
    assert body["mode"] == "drive" and body["steps"][-1]["instruction"].startswith("Arrive")
    assert body["cached"] is False
    url = fake_osrm_car.urls[0]
    assert url.startswith("https://routing.openstreetmap.de/routed-car/route/v1/driving/")
    assert "8.520000,12.000000;8.545000,11.980000" in url
    assert "steps=true" in url and "geometries=geojson" in url
    again = client.post("/api/directions", json={"mode": "drive", "points": [KANO_FROM, KANO_TO]})
    assert again.json()["cached"] is True and len(fake_osrm_car.urls) == 1


def test_route_profiles(client, fake_osrm_car):
    for mode, profile in (("walk", "routed-foot"), ("cycle", "routed-bike")):
        client.post("/api/directions", json={"mode": mode, "points": [KANO_FROM, KANO_TO]})
        assert f"/{profile}/" in fake_osrm_car.urls[-1]


def test_no_route_is_a_sentence(client, fake_osrm_noroute):
    r = client.post("/api/directions", json={"mode": "cycle", "points": [[0, 0], [10, 10]]})
    assert r.status_code == 404 and r.json()["detail"] == "No route between these points by cycle"


def test_rate_limited_route_says_so(client, fake_osrm_429):
    r = client.post("/api/directions",
                    json={"mode": "drive", "points": [[8.5, 12.0], [8.6, 12.1]]})
    assert r.status_code == 503 and "busy" in r.json()["detail"]


def test_router_down_says_so(client, monkeypatch):
    fake(monkeypatch, 0, None)
    r = client.post("/api/directions", json={"mode": "walk", "points": [KANO_FROM, KANO_TO]})
    assert r.status_code == 503 and r.json()["detail"].startswith("The free routing server")
    fake(monkeypatch, 502, "<html>bad gateway</html>")
    r = client.post("/api/directions", json={"mode": "walk", "points": [KANO_FROM, KANO_TO]})
    assert r.status_code == 503


def test_failures_are_not_cached(client, monkeypatch):
    busy = fake(monkeypatch, 429, None)
    client.post("/api/directions", json={"mode": "drive", "points": [KANO_FROM, KANO_TO]})
    busy.status, busy.body = 200, load("osrm_car_kano.json")
    r = client.post("/api/directions", json={"mode": "drive", "points": [KANO_FROM, KANO_TO]})
    assert r.status_code == 200 and len(busy.urls) == 2


def test_bad_requests(client, fake_osrm_car):
    one = client.post("/api/directions", json={"mode": "drive", "points": [KANO_FROM]})
    eleven = client.post("/api/directions",
                         json={"mode": "drive", "points": [KANO_FROM] * 11})
    off_earth = client.post("/api/directions",
                            json={"mode": "drive", "points": [[200, 0], KANO_TO]})
    boat = client.post("/api/directions", json={"mode": "boat", "points": [KANO_FROM, KANO_TO]})
    assert {one.status_code, eleven.status_code, off_earth.status_code, boat.status_code} == {422}
    assert fake_osrm_car.urls == []


def test_transit_route(client, monkeypatch):
    tr = fake(monkeypatch, 200, load("transitous_plan.json"))
    r = client.post("/api/directions", json={
        "mode": "transit", "points": [[13.405, 52.52], [13.3326, 52.5075]],
        "depart": "2026-11-24T08:00:00Z"})
    assert r.status_code == 200
    body = r.json()
    assert [leg["mode"] for leg in body["legs"]] == ["WALK", "SUBURBAN", "WALK"]
    assert body["note"] is None
    url = tr.urls[0]
    assert url.startswith("https://api.transitous.org/api/v5/plan?")
    assert "fromPlace=52.520000%2C13.405000" in url and "toPlace=52.507500%2C13.332600" in url
    assert "time=2026-11-24T08%3A00%3A00Z" in url


def test_transit_uses_ends_and_says_so(client, monkeypatch):
    tr = fake(monkeypatch, 200, load("transitous_plan.json"))
    r = client.post("/api/directions", json={
        "mode": "transit", "points": [[13.405, 52.52], [13.39, 52.51], [13.3326, 52.5075]]})
    assert r.status_code == 200 and "stops in between" in r.json()["note"]
    assert "toPlace=52.507500%2C13.332600" in tr.urls[0]


def test_transit_no_service_is_a_sentence(client, monkeypatch):
    fake(monkeypatch, 200, load("transitous_none.json"))
    r = client.post("/api/directions", json={"mode": "transit", "points": [KANO_FROM, KANO_TO]})
    assert r.status_code == 404
    assert r.json()["detail"].startswith("No route between these points by transit")


def test_throttled_fetch_names_the_app(monkeypatch):
    """fetch_json waits its turn per host and sends the app's User-Agent."""
    import asyncio

    import httpx

    seen: dict[str, object] = {}

    async def wait_turn(host: str, gap_s: float = 1.0) -> None:
        seen["host"] = host

    def handler(request: httpx.Request) -> httpx.Response:
        seen["ua"] = request.headers.get("user-agent")
        return httpx.Response(400, json={"code": "NoRoute"})

    monkeypatch.setattr(directions.hostthrottle, "wait_turn", wait_turn)
    monkeypatch.setattr(directions, "_transport", httpx.MockTransport(handler))
    status, body = asyncio.run(directions.fetch_json("https://routing.openstreetmap.de/x",
                                                     directions.OSRM_HOST))
    assert status == 400 and body == {"code": "NoRoute"}
    assert seen == {"host": "routing.openstreetmap.de",
                    "ua": "vantage/0.2 (worldview directions)"}


# ---------------------------------------------------------------- hiking (BRouter)

BERNESE_FROM = [8.0, 46.5]
BERNESE_TO = [8.05, 46.55]


def test_hike_mode_listed():
    assert "hike" in MODES
    assert directions.HIKE_PROFILES == ("hiking-mountain", "trekking")


def test_naismith_time():
    """10 km with 600 m of ascent is 3 h by Naismith, and Tranter at fitness 25 agrees."""
    assert naismith_s(10_000, 600) == pytest.approx(3 * 3600)
    assert format_hours(naismith_s(10_000, 600)) == "3 h 0 min"
    assert tranter_s(3 * 3600, 25) == pytest.approx(3 * 3600)
    assert format_hours(naismith_s(2500, 0)) == "30 min"


def test_tranter_table():
    assert tranter_s(2 * 3600, 15) == pytest.approx(3600)  # very fit: 2 h becomes 1 h
    assert tranter_s(2 * 3600, 50) == pytest.approx(3.25 * 3600)  # unfit: 3 h 15 min
    assert tranter_s(3.5 * 3600, 25) == pytest.approx(3.625 * 3600)  # between columns
    assert tranter_s(15 * 3600, 25) is None  # past the row: too much for one day
    with pytest.raises(ValueError):
        tranter_s(3600, 33)


def test_climb_ignores_small_wiggles():
    assert climb([100, 103, 100, 103, 100]) == (0.0, 0.0)
    assert climb([100, 110, 107, 130, 120]) == (30.0, 10.0)
    assert climb([]) == (0.0, 0.0)


def test_parse_brouter_fixture():
    r = parse_brouter(load("brouter_hike_bernese.json"), "hiking-mountain")
    assert r is not None and r.mode == "hike"
    assert r.distance_m == 6250.0
    assert r.ascent_m == pytest.approx(941.2) and r.descent_m == pytest.approx(312.0)
    assert len(r.geometry) == 37 and r.geometry[0] == [8.044615, 46.508177]
    elev = r.extra["elevation"]
    assert len(elev) == 37 and elev[0] == [0.0, 2695.5, 0] and elev[-1][1:] == [3325.2, 36]
    assert elev[-1][0] == pytest.approx(6250, rel=0.02)
    assert r.extra["hardest"] == "alpine hiking (SAC T4)"
    assert r.extra["ways_m"] == {"path": 6250.0}
    timing = r.extra["walking_time"]
    assert "Naismith" in timing["rule"] and "Tranter" in timing["rule"]
    assert timing["naismith_s"] == pytest.approx(naismith_s(6250, 941.2), abs=5)
    assert r.duration_s == timing["tranter_s"]
    assert r.steps[0].instruction.startswith(
        "Start on the path for 6.2 km, alpine hiking (SAC T4)")
    assert r.steps[-1].instruction == "Arrive at your destination"
    assert "BRouter" in r.attribution and "OpenStreetMap" in r.attribution
    d = r.to_dict()
    json.dumps(d)
    assert d["ascent_m"] == r.ascent_m


def test_parse_brouter_rejects_junk():
    assert parse_brouter(None) is None
    assert parse_brouter({"features": []}) is None
    assert parse_brouter({"features": [{"geometry": {"coordinates": [[8, 46, 1]]}}]}) is None


def test_hike_route_asks_brouter(client, monkeypatch):
    br = fake(monkeypatch, 200, load("brouter_hike_bernese.json"))
    r = client.post("/api/directions", json={"mode": "hike",
                                             "points": [BERNESE_FROM, BERNESE_TO]})
    assert r.status_code == 200
    body = r.json()
    assert body["mode"] == "hike" and body["ascent_m"] > 900 and body["cached"] is False
    url = br.urls[0]
    assert url.startswith("https://brouter.de/brouter?lonlats=8.000000,46.500000|8.050000,46.550000")
    assert "profile=hiking-mountain" in url and "format=geojson" in url
    trek = client.post("/api/directions", json={"mode": "hike", "profile": "trekking",
                                                "points": [BERNESE_FROM, BERNESE_TO]})
    assert trek.status_code == 200 and "profile=trekking" in br.urls[-1]


def test_hike_fitness_retimes_the_cached_route(client, monkeypatch):
    br = fake(monkeypatch, 200, load("brouter_hike_bernese.json"))
    pts = [BERNESE_FROM, BERNESE_TO]
    avg = client.post("/api/directions", json={"mode": "hike", "points": pts}).json()
    fit = client.post("/api/directions",
                      json={"mode": "hike", "points": pts, "fitness": 15}).json()
    assert len(br.urls) == 1 and fit["cached"] is True
    assert fit["duration_s"] < avg["duration_s"]
    assert fit["extra"]["walking_time"]["fitness_min"] == 15
    bad = client.post("/api/directions", json={"mode": "hike", "points": pts, "fitness": 33})
    odd = client.post("/api/directions", json={"mode": "hike", "points": pts, "profile": "car"})
    assert bad.status_code == odd.status_code == 422


@pytest.mark.parametrize("status, text, code, words", [
    (400, "datafile W30_N30.rd5 not found", 404, "no trail data"),
    (400, "target island detected for section 0", 404, "no mapped path or trail"),
    (400, "operation killed by thread-priority-watchdog after 60 seconds", 400, "too long"),
    (403, "Please, retry later!", 503, "busy"),
    (0, None, 503, "did not answer"),
])
def test_hike_failures_are_sentences(client, monkeypatch, status, text, code, words):
    fake(monkeypatch, status, text)
    r = client.post("/api/directions",
                    json={"mode": "hike", "points": [[-30, 30], [-30.05, 30.05]]})
    assert r.status_code == code and words in r.json()["detail"]


def test_brouter_waits_two_seconds(monkeypatch):
    import asyncio

    import httpx

    seen: dict[str, object] = {}

    async def wait_turn(host: str, gap_s: float = 1.0) -> None:
        seen[host] = gap_s

    monkeypatch.setattr(directions.hostthrottle, "wait_turn", wait_turn)
    monkeypatch.setattr(directions, "_transport", httpx.MockTransport(
        lambda request: httpx.Response(400, text="datafile E5_N45.rd5 not found")))
    status, body = asyncio.run(directions.fetch_json(directions.brouter_url(
        "trekking", [BERNESE_FROM, BERNESE_TO]), directions.BROUTER_HOST))
    assert status == 400 and body == "datafile E5_N45.rd5 not found"
    assert seen == {"brouter.de": 2.0}
