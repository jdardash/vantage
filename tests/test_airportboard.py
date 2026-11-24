"""Tests for sda.airportboard and GET /api/airports/{icao}/board.

Everything here is built from hand-made positions, routes and runways (the
runway thresholds are KSFO's from OurAirports); upstream calls are replaced, so
nothing touches the network.
"""

from __future__ import annotations

import asyncio
import time
from pathlib import Path
from typing import Any

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

from sda import airportboard as ab
from sda import aviation
from sda.routes.airportboard import router

NOW = 1795504800.0  # 2026-11-24 07:20 UTC
KSFO = {"icao": "KSFO", "ident": "KSFO", "iata": "SFO", "name": "San Francisco International",
        "municipality": "San Francisco", "country": "US", "lat": 37.61981, "lon": -122.37482,
        "elevation_ft": 13.0, "type": "Large airport", "liveatc": None, "links": [],
        "source": ab.AIRPORT_CREDIT}
# Thresholds from OurAirports runways.csv (KSFO).
RUNWAYS = [
    {"le": "10L", "he": "28R", "closed": False, "length_ft": 11870,
     "line": [[-122.393, 37.6287], [-122.357, 37.6135]]},
    {"le": "10R", "he": "28L", "closed": False, "length_ft": 10602,
     "line": [[-122.3933, 37.6261], [-122.3612, 37.6125]]},
    {"le": "1R", "he": "19L", "closed": False, "length_ft": 8650,
     "line": [[-122.3818, 37.6063], [-122.3706, 37.6271]]},
    {"le": "1L", "he": "19R", "closed": False, "length_ft": 7650,
     "line": [[-122.3787, 37.6081], [-122.3687, 37.6266]]},
]
ROUTE_DEN_SFO = {"airport_codes": "KDEN-KSFO", "_airports": [
    {"icao": "KDEN", "iata": "DEN", "name": "Denver Intl", "location": "Denver",
     "lat": 39.86, "lon": -104.67},
    {"icao": "KSFO", "iata": "SFO", "name": "San Francisco Intl", "location": "San Francisco",
     "lat": 37.619, "lon": -122.375}]}
ROUTE_SFO_ATL = {"airport_codes": "KSFO-KATL", "_airports": [
    {"icao": "KSFO", "iata": "SFO", "name": "San Francisco Intl", "location": "San Francisco",
     "lat": 37.619, "lon": -122.375},
    {"icao": "KATL", "iata": "ATL", "name": "Atlanta Intl", "location": "Atlanta",
     "lat": 33.64, "lon": -84.43}]}


@pytest.fixture(autouse=True)
def _fresh():
    ab.reset()
    aviation.reset_state()
    yield
    ab.reset()
    aviation.reset_state()


def pos(hex_id: str, lat: float, lon: float, **kw: Any) -> dict[str, Any]:
    t = kw.pop("t", NOW)
    return ab.position(hex_id, t, lat, lon, **kw)


def offset(lat: float, lon: float, bearing: float, km: float) -> tuple[float, float]:
    """A point *km* from (lat, lon) along *bearing* (small-distance flat earth)."""
    import math
    dlat = km * math.cos(math.radians(bearing)) / 111.2
    dlon = km * math.sin(math.radians(bearing)) / (111.2 * math.cos(math.radians(lat)))
    return lat + dlat, lon + dlon


# --------------------------------------------------------------------------- inbound


def test_inbound_estimate():
    nm = aviation.NM_KM
    # 100 nm out at 400 kt: 15 minutes, plus the 10 minute approach allowance.
    lat, lon = offset(KSFO["lat"], KSFO["lon"], 90.0, 100 * nm)
    far = ab.inbound_estimate(pos("a", lat, lon, gs_kt=400.0), KSFO["lat"], KSFO["lon"], NOW)
    assert far is not None
    assert far["distance_nm"] == pytest.approx(100.0, abs=0.3)
    assert far["minutes"] == 25
    assert far["allowance_min"] == 10
    assert far["estimate"] is True
    assert far["eta"].endswith("Z")
    # 20 nm out at 200 kt: 6 minutes, no allowance inside 40 nm.
    lat, lon = offset(KSFO["lat"], KSFO["lon"], 120.0, 20 * nm)
    close = ab.inbound_estimate(pos("b", lat, lon, gs_kt=200.0), KSFO["lat"], KSFO["lon"], NOW)
    assert close is not None and close["minutes"] == 6 and close["allowance_min"] == 0
    # No ground speed, or too slow to be flying an approach: no estimate.
    # A position five minutes old: the estimate counts from when it was seen.
    old = ab.inbound_estimate(pos("e", lat, lon, gs_kt=200.0, t=NOW - 300), KSFO["lat"],
                              KSFO["lon"], NOW)
    assert old is not None and old["minutes"] == 1 and old["position_age_s"] == 300
    assert ab.inbound_estimate(pos("c", lat, lon), KSFO["lat"], KSFO["lon"], NOW) is None
    assert ab.inbound_estimate(pos("d", lat, lon, gs_kt=20.0), KSFO["lat"], KSFO["lon"],
                               NOW) is None


def test_inbound_sorted_by_estimate_and_routed():
    nm = aviation.NM_KM
    a_lat, a_lon = offset(KSFO["lat"], KSFO["lon"], 70.0, 120 * nm)
    b_lat, b_lon = offset(KSFO["lat"], KSFO["lon"], 70.0, 30 * nm)
    positions = [
        pos("aaaaaa", a_lat, a_lon, callsign="UAL1", gs_kt=450.0, track=250.0, alt_m=9000.0),
        pos("bbbbbb", b_lat, b_lon, callsign="UAL2", gs_kt=250.0, track=250.0, alt_m=3000.0),
        # Bound elsewhere: its route ends at KATL.
        pos("cccccc", b_lat, b_lon, callsign="DAL3", gs_kt=250.0, track=70.0, alt_m=3000.0),
    ]
    routes = {"UAL1": ROUTE_DEN_SFO, "UAL2": ROUTE_DEN_SFO, "DAL3": ROUTE_SFO_ATL}
    out = ab.build_board(KSFO, positions, routes, [], RUNWAYS, NOW)
    assert [r["callsign"] for r in out["inbound"]] == ["UAL2", "UAL1"]
    assert out["inbound"][0]["origin"]["icao"] == "KDEN"
    assert all(r["basis"] == "route" for r in out["inbound"])


def test_long_overdue_arrival_dropped():
    lat, lon = offset(KSFO["lat"], KSFO["lon"], 70.0, 10.0)
    # Seen 20 minutes ago 10 km out: it has landed or gone around since; not on the board.
    stale = pos("aaaaaa", lat, lon, callsign="UAL2", gs_kt=150.0, track=250.0, alt_m=600.0,
                t=NOW - 1200)
    out = ab.build_board(KSFO, [stale], {"UAL2": ROUTE_DEN_SFO}, [], RUNWAYS, NOW)
    assert out["inbound"] == []


def test_track_inferred_inbound():
    lat, lon = offset(KSFO["lat"], KSFO["lon"], 110.0, 25.0)
    # No callsign route, low, pointing at the field and descending.
    p = pos("dddddd", lat, lon, callsign="N123AB", gs_kt=160.0, track=290.0, alt_m=900.0,
            vrate_mps=-4.0)
    out = ab.build_board(KSFO, [p], {}, [], RUNWAYS, NOW)
    assert len(out["inbound"]) == 1
    assert out["inbound"][0]["basis"] == "track"
    assert out["inbound"][0]["origin"] is None
    # Climbing away: not inbound.
    p2 = pos("eeeeee", lat, lon, gs_kt=160.0, track=290.0, alt_m=900.0, vrate_mps=8.0)
    assert ab.build_board(KSFO, [p2], {}, [], RUNWAYS, NOW)["inbound"] == []


def test_outbound_from_route():
    lat, lon = offset(KSFO["lat"], KSFO["lon"], 200.0, 1.0)
    positions = [
        pos("aaaaaa", lat, lon, callsign="DAL690", on_ground=True, gs_kt=0.0),
        pos("bbbbbb", lat, lon, callsign="UAL505", on_ground=True, gs_kt=12.0),
        # Just arrived: its route ends here, so it is not a departure.
        pos("cccccc", lat, lon, callsign="UAL9", on_ground=True, gs_kt=0.0),
        # On the ground at another field 30 km away.
        pos("dddddd", *offset(KSFO["lat"], KSFO["lon"], 0.0, 30.0), callsign="DAL691",
            on_ground=True, gs_kt=0.0),
    ]
    routes = {"DAL690": ROUTE_SFO_ATL, "UAL505": ROUTE_SFO_ATL, "UAL9": ROUTE_DEN_SFO,
              "DAL691": ROUTE_SFO_ATL}
    out = ab.build_board(KSFO, positions, routes, [], RUNWAYS, NOW)
    assert [r["callsign"] for r in out["outbound"]] == ["DAL690", "UAL505"]
    assert out["outbound"][0]["destination"]["icao"] == "KATL"
    assert out["outbound"][1]["status"] == "taxiing"
    assert out["on_ground"] == 3
    assert [r["callsign"] for r in out["arrived_on_ground"]] == ["UAL9"]


# --------------------------------------------------------------------------- movements


def test_landing_detected():
    ap_lat, ap_lon = KSFO["lat"], KSFO["lon"]
    air = offset(ap_lat, ap_lon, 110.0, 4.0)
    ground = offset(ap_lat, ap_lon, 110.0, 1.0)
    rows = [
        {"hex": "aaaaaa", "t": NOW - 120, "lat": air[0], "lon": air[1], "on_ground": False,
         "track": 297.0, "callsign": "UAL1"},
        {"hex": "aaaaaa", "t": NOW - 60, "lat": ground[0], "lon": ground[1], "on_ground": True,
         "track": 297.0},
        # A departure: ground, then air.
        {"hex": "bbbbbb", "t": NOW - 300, "lat": ground[0], "lon": ground[1], "on_ground": True},
        {"hex": "bbbbbb", "t": NOW - 240, "lat": air[0], "lon": air[1], "on_ground": False,
         "track": 280.0},
        # On the ground 30 km away: another airport, not this one.
        {"hex": "cccccc", "t": NOW - 120, "lat": 37.9, "lon": -122.3, "on_ground": False},
        {"hex": "cccccc", "t": NOW - 60, "lat": 37.9, "lon": -122.3, "on_ground": True},
        # Reports 40 minutes apart: not read as one movement.
        {"hex": "dddddd", "t": NOW - 3000, "lat": air[0], "lon": air[1], "on_ground": False},
        {"hex": "dddddd", "t": NOW - 600, "lat": ground[0], "lon": ground[1],
         "on_ground": True},
    ]
    moves = ab.detect_movements(rows, ap_lat, ap_lon)
    assert [(m["hex"], m["kind"]) for m in moves] == [("bbbbbb", "departure"),
                                                      ("aaaaaa", "landing")]
    landing = moves[1]
    assert landing["t"] == NOW - 60
    assert landing["track"] == 297.0
    assert landing["callsign"] == "UAL1"


def test_observe_detects_landing_across_polls():
    w = ab.watch_for("KSFO", NOW - 120)
    air = offset(KSFO["lat"], KSFO["lon"], 110.0, 4.0)
    ground = offset(KSFO["lat"], KSFO["lon"], 110.0, 0.5)
    assert ab.observe(w, [pos("aaaaaa", *air, t=NOW - 60, track=297.0)],
                      KSFO["lat"], KSFO["lon"], NOW - 60) == []
    new = ab.observe(w, [pos("aaaaaa", *ground, t=NOW, on_ground=True)],
                     KSFO["lat"], KSFO["lon"], NOW)
    assert [m["kind"] for m in new] == ["landing"]
    # The same position again is not a second landing.
    assert ab.observe(w, [pos("aaaaaa", *ground, t=NOW, on_ground=True)],
                      KSFO["lat"], KSFO["lon"], NOW) == []
    assert len(w.moves) == 1


def test_movements_per_hour_and_dedupe():
    moves = [
        {"hex": "a", "kind": "landing", "t": NOW - 30},
        {"hex": "a", "kind": "landing", "t": NOW - 20},  # archive and live: one landing
        {"hex": "b", "kind": "departure", "t": NOW - 3600},
        {"hex": "c", "kind": "landing", "t": NOW - 90000},  # older than 24 h
    ]
    uniq = ab.dedupe_movements(moves)
    assert len(uniq) == 3
    hours = ab.movements_per_hour(uniq, NOW)
    assert len(hours) == 24
    assert hours[-1] == {"hour": "2026-11-24T07:00:00Z", "landings": 1, "departures": 0}
    assert hours[-2]["departures"] == 1
    assert sum(h["landings"] for h in hours) == 1


# --------------------------------------------------------------------------- runway


def test_runway_in_use():
    ends = ab.runway_ends(RUNWAYS)
    assert {e["end"] for e in ends} == {"10L", "28R", "10R", "28L", "1R", "19L", "1L", "19R"}
    west = next(e for e in ends if e["end"] == "28L")["heading"]
    assert 290.0 < west < 305.0
    rwy = ab.runway_in_use([296.0, 300.0, 292.0, 30.0], ends)
    assert rwy["ends"] == ["28L", "28R"]
    assert rwy["votes"] == 3 and rwy["tracks"] == 4
    assert "28L/28R" in rwy["sentence"] and rwy["estimate"] is True
    # More landings on 1L/1R win.
    assert ab.runway_in_use([28.0, 25.0, 300.0], ends)["ends"] == ["1L", "1R"]
    # Nothing seen, or nothing within 20 deg: a sentence, no runway.
    none = ab.runway_in_use([], ends)
    assert none["ends"] == [] and "cannot be told" in none["sentence"]
    off = ab.runway_in_use([160.0], ends)
    assert off["ends"] == [] and "20 deg" in off["sentence"]
    assert "airspace import" in ab.runway_in_use([296.0], [])["sentence"]


def test_runway_from_landings_and_finals():
    landing = {"hex": "a", "kind": "landing", "t": NOW - 600, "track": 297.0}
    old = {"hex": "b", "kind": "landing", "t": NOW - 7200, "track": 28.0}  # past 30 min
    final = pos("ffffff", *offset(KSFO["lat"], KSFO["lon"], 117.0, 8.0), gs_kt=140.0,
                track=297.0, alt_m=400.0, vrate_mps=-3.5)
    out = ab.build_board(KSFO, [final], {}, [landing, old], RUNWAYS, NOW)
    rwy = out["runway_in_use"]
    assert rwy["ends"] == ["28L", "28R"]
    assert rwy["tracks"] == 2 and rwy["finals"] == 1
    assert out["last_24h"]["landing_count"] == 2


# --------------------------------------------------------------------------- privacy, sources


def test_private_aircraft_withheld():
    lat, lon = offset(KSFO["lat"], KSFO["lon"], 200.0, 1.0)
    positions = [pos("aaaaaa", lat, lon, callsign="", on_ground=True, private=True),
                 # Private, but 100 km away in the air: never near the board, not counted.
                 pos("cccccc", *offset(KSFO["lat"], KSFO["lon"], 0.0, 100.0), private=True)]
    moves = [{"hex": "bbbbbb", "kind": "landing", "t": NOW - 60, "private": True}]
    out = ab.build_board(KSFO, positions, {}, moves, RUNWAYS, NOW)
    assert out["withheld"] == 2
    assert "owners' request" in out["withheld_note"]
    assert out["last_24h"]["landings"] == []
    assert out["on_ground"] == 0


def test_opensky_rows_parsed():
    payload = {"time": NOW, "fields": ["icao24", "callsign", "country", "lat", "lon", "alt_m",
                                       "on_ground", "velocity", "heading", "vertical_rate",
                                       "squawk", "source", "category", "type", "military"],
               "rows": [["a1b2c3", "UAL1", "United States", 37.7, -122.3, 1200.0, False, 100.0,
                         297.0, -5.0, "", "adsb", "A3", "B738", False],
                        ["bad"]]}
    rows = ab.from_opensky(payload, NOW)
    assert len(rows) == 1
    r = rows[0]
    assert r["hex"] == "a1b2c3" and r["callsign"] == "UAL1" and r["type"] == "B738"
    assert r["gs_kt"] == pytest.approx(194.4, abs=0.1)
    assert r["source"] == "opensky"


def test_board_sees_movements_written_through_trackstore(tmp_path: Path, monkeypatch):
    from sda import trackstore

    monkeypatch.delenv(trackstore.DIR_ENV, raising=False)
    trackstore.reset()
    assert ab.archive_rows(KSFO["lat"], KSFO["lon"], NOW - 3600, NOW) == []
    assert ab.archive_path() is None
    monkeypatch.setenv(trackstore.DIR_ENV, str(tmp_path))
    trackstore.reset()
    try:
        air = offset(KSFO["lat"], KSFO["lon"], 110.0, 4.0)
        gnd = offset(KSFO["lat"], KSFO["lon"], 110.0, 1.0)
        far = offset(KSFO["lat"], KSFO["lon"], 110.0, 60.0)
        trackstore.record_aircraft([
            {"hex": "aaaaaa", "t": NOW - 120, "lat": air[0], "lon": air[1], "alt_m": 300.0,
             "spd": 140.0, "hdg": 297.0, "ground": False},
            {"hex": "aaaaaa", "t": NOW - 60, "lat": gnd[0], "lon": gnd[1], "alt_m": 0.0,
             "spd": 60.0, "hdg": 297.0, "ground": True},
            {"hex": "bbbbbb", "t": NOW - 60, "lat": far[0], "lon": far[1], "alt_m": 9000.0,
             "spd": 400.0, "hdg": 90.0, "ground": False},
            {"hex": "a00001", "t": NOW - 120, "lat": air[0], "lon": air[1], "alt_m": 300.0,
             "spd": 140.0, "hdg": 297.0, "ground": False, "private": True},
        ])
        trackstore.record_ships([{"mmsi": "123456789", "t": NOW - 60, "lat": gnd[0],
                                  "lon": gnd[1], "sog_kn": 1.0}])
        assert ab.archive_path() == tmp_path / trackstore.DB_NAME
        rows = ab.archive_rows(KSFO["lat"], KSFO["lon"], NOW - 3600, NOW)
        assert [(r["hex"], r["on_ground"]) for r in rows] == [("aaaaaa", False),
                                                              ("aaaaaa", True)]
        assert rows[0]["gs_kt"] == 140.0 and rows[0]["track"] == 297.0
        moves = ab.detect_movements(rows, KSFO["lat"], KSFO["lon"])
        assert [(m["hex"], m["kind"]) for m in moves] == [("aaaaaa", "landing")]
        assert moves[0]["track"] == 297.0
    finally:
        trackstore.reset()


def test_adsblol_sampled_once_per_gap(monkeypatch):
    calls: list[str] = []

    async def fake_fetch(path: str, purpose: str = "lookup"):
        calls.append(path)
        return None

    monkeypatch.setattr(aviation, "fetch_v2", fake_fetch)
    monkeypatch.setattr(ab, "_opensky_positions", lambda now: ([], None))
    w = ab.watch_for("KSFO", NOW)
    _, meta = asyncio.run(ab.live_positions("KSFO", KSFO["lat"], KSFO["lon"], NOW, w))
    _, meta2 = asyncio.run(ab.live_positions("KSFO", KSFO["lat"], KSFO["lon"], NOW, w))
    assert len(calls) == 1 and calls[0].startswith("/v2/point/37.620/-122.375/")
    assert "under 5 minutes" in meta2["adsblol_sample"]
    assert "No live positions" in meta["note"]


# --------------------------------------------------------------------------- the route


def _fake_board(monkeypatch, positions: list[dict[str, Any]]) -> None:
    async def find(code: str):
        return dict(KSFO) if code in ("KSFO", "SFO") else None

    async def live(icao, lat, lon, now, w):
        return ([{**p, "distance_km": aviation.haversine_km(lat, lon, p["lat"], p["lon"])}
                 for p in positions], {"count": len(positions), "sources": ["test"]})

    async def routes(ps, limit=ab.ROUTE_LOOKUPS_PER_BOARD):
        return {"UAL2": ROUTE_DEN_SFO}, 0

    async def wx(ap):
        return {"metar": {"id": "KSFO", "raw": "KSFO 240756Z 18003KT 10SM", "category": "VFR"},
                "taf": None, "attribution": "AWC"}

    monkeypatch.setattr(ab, "find_airport", find)
    monkeypatch.setattr(ab, "live_positions", live)
    monkeypatch.setattr(ab, "routes_for", routes)
    monkeypatch.setattr(ab, "weather", wx)
    monkeypatch.setattr(ab, "airport_runways", lambda ap: (RUNWAYS, None))
    monkeypatch.setattr(ab, "archive_rows", lambda *a, **k: [])


def test_no_schedule_sentence(monkeypatch):
    b = offset(KSFO["lat"], KSFO["lon"], 70.0, 50.0)
    _fake_board(monkeypatch, [pos("bbbbbb", *b, callsign="UAL2", gs_kt=250.0, track=250.0,
                                  alt_m=3000.0, t=time.time())])
    app = FastAPI()
    app.include_router(router)
    r = TestClient(app).get("/api/airports/ksfo/board")
    assert r.status_code == 200
    body = r.json()
    assert body["headline"] == "Estimated from live positions; no airline schedules"
    assert body["estimate"] is True
    assert "schedule" in body["method"]
    assert body["inbound"][0]["callsign"] == "UAL2" and body["inbound"][0]["estimate"] is True
    assert body["weather"]["metar"]["id"] == "KSFO"
    assert "empty, not quiet" in body["coverage"]
    assert any("OurAirports" in s for s in body["sources"])
    # IATA works too; an unknown code is a 404 with a sentence, a bad one a 422.
    assert TestClient(app).get("/api/airports/SFO/board").status_code == 200
    miss = TestClient(app).get("/api/airports/ZZZZ/board")
    assert miss.status_code == 404 and "not an airport" in miss.json()["detail"]
    assert TestClient(app).get("/api/airports/K-FO/board").status_code == 422


def test_airport_from_metar_and_routes():
    hit = ab._airport_from_metar("KXYZ", [{"id": "KXYZ", "lat": 1.0, "lon": 2.0,
                                           "elev_m": 30.48}])
    assert hit is not None and hit["lat"] == 1.0 and round(hit["elevation_ft"]) == 100
    assert ab._airport_from_metar("KXYZ", []) is None
    aviation.state().routes["UAL2"] = (0.0, ROUTE_DEN_SFO)
    got = ab._airport_from_routes("DEN")
    assert got is not None and got["icao"] == "KDEN"


def test_route_candidates_skip_overflights():
    nm = aviation.NM_KM
    away = offset(KSFO["lat"], KSFO["lon"], 90.0, 100 * nm)
    ps = [
        pos("a", *away, callsign="UAL1", track=270.0),  # heading for the field
        pos("b", *away, callsign="UAL2", track=90.0),  # heading away: no lookup
        pos("c", *offset(KSFO["lat"], KSFO["lon"], 0.0, 1.0), callsign="UAL3", on_ground=True),
        pos("d", *offset(KSFO["lat"], KSFO["lon"], 0.0, 20.0), callsign="UAL4", on_ground=True),
        pos("e", *offset(KSFO["lat"], KSFO["lon"], 0.0, 20.0), callsign="UAL5", track=0.0),
        pos("f", *offset(KSFO["lat"], KSFO["lon"], 0.0, 1.0), callsign="", on_ground=True,
            private=True),
    ]
    got = [p["hex"] for p in ab.route_candidates(ps, KSFO["lat"], KSFO["lon"])]
    assert got == ["a", "c", "e"]
