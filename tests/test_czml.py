"""Tests for the CZML export (sda.czml and sda.routes.czml).

Offline. Route tests read the bundled demo catalog (sda.demo_tles), whose
elements date from 2026-03-22, and pin the export start to that day so SGP4
runs close to the element epoch. The three Chinese station modules in that
catalog share one element set, so they make a docked conjunction to export.
"""

from __future__ import annotations

import re
from datetime import UTC, datetime, timedelta
from pathlib import Path

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

from sda.czml import (
    CzmlTrack,
    build_czml,
    event_key,
    export_filename,
    hex_to_rgba,
    iso_utc,
    unwrap_longitudes,
)
from sda.demo_tles import DEMO_TLE_TEXT
from sda.routes import czml as czml_routes
from sda.tle_store import TLEStore

START = datetime(2026, 11, 20, tzinfo=UTC)
DEMO_START = "2026-03-22T00:00:00Z"
WORLDVIEW = Path(__file__).resolve().parents[1] / "src" / "sda" / "templates" / "worldview.html"


@pytest.fixture(scope="module")
def demo_store() -> TLEStore:
    store = TLEStore()
    store.load_from_text(DEMO_TLE_TEXT)
    return store


@pytest.fixture
def client(monkeypatch, demo_store) -> TestClient:
    monkeypatch.setattr(czml_routes, "_tle_store", lambda: demo_store)
    app = FastAPI()
    app.include_router(czml_routes.router)
    return TestClient(app)


def _get(client: TestClient, **params):
    params.setdefault("start", DEMO_START)
    return client.get("/api/czml", params=params)


# --- sda.czml -----------------------------------------------------------------------


def test_unwrap_across_antimeridian():
    assert unwrap_longitudes([179.0, -179.0, -177.0]) == [179.0, 181.0, 183.0]
    assert unwrap_longitudes([-179.0, 179.0]) == [-179.0, -181.0]


def test_unwrap_keeps_whole_turns_and_ordinary_steps():
    assert unwrap_longitudes([]) == []
    assert unwrap_longitudes([10.0, 20.0, 30.0]) == [10.0, 20.0, 30.0]
    # Two eastward crossings in one track keep climbing past 360.
    assert unwrap_longitudes([170.0, -170.0, 0.0, 170.0, -170.0]) == [
        170.0, 190.0, 360.0, 530.0, 550.0]


def test_document_packet_first():
    doc = build_czml([], START, START + timedelta(hours=1))[0]
    assert doc["id"] == "document" and doc["version"] == "1.0"
    assert doc["clock"]["interval"] == "2026-11-20T00:00:00Z/2026-11-20T01:00:00Z"
    assert doc["clock"]["currentTime"] == "2026-11-20T00:00:00Z"
    assert doc["clock"]["multiplier"] == 60


def test_track_packet_shape():
    t = CzmlTrack(25544, "ISS", [0.0, 60.0], [10.0, 12.0], [5.0, 6.0], [420000.0, 421000.0])
    pkt = build_czml([t], START, START + timedelta(minutes=1))[1]
    assert pkt["id"] == "sat-25544"
    assert pkt["name"] == "ISS"
    assert pkt["position"]["cartographicDegrees"] == [
        0.0, 10.0, 5.0, 420000.0, 60.0, 12.0, 6.0, 421000.0]
    assert pkt["position"]["interpolationAlgorithm"] == "LAGRANGE"
    assert pkt["position"]["interpolationDegree"] == 5
    assert pkt["position"]["epoch"] == "2026-11-20T00:00:00Z"
    assert pkt["availability"] == "2026-11-20T00:00:00Z/2026-11-20T00:01:00Z"
    assert pkt["point"]["pixelSize"] == 6
    assert pkt["path"]["leadTime"] == 0 and pkt["path"]["trailTime"] == 5400
    assert pkt["label"]["text"] == "ISS"


def test_track_packet_unwraps_and_escapes_name():
    t = CzmlTrack(1, "<b>X</b>", [0.0, 60.0], [179.5, -179.5], [0.0, 0.0], [5e5, 5e5])
    pkt = build_czml([t], START, START + timedelta(minutes=1))[1]
    assert pkt["position"]["cartographicDegrees"][5] == 180.5
    assert "<b>X</b>" not in pkt["description"] and "&lt;b&gt;X" in pkt["description"]


def test_empty_track_left_out():
    t = CzmlTrack(7, "GONE", [], [], [], [])
    assert len(build_czml([t], START, START + timedelta(hours=1))) == 1


def _event(**over):
    ev = {
        "primary_norad_id": 53239, "primary_name": "B",
        "secondary_norad_id": 48274, "secondary_name": "A",
        "tca": "2026-11-20T12:00:40+00:00", "risk": "HIGH", "risk_color": "#ff6600",
        "miss_distance_km": 0.81234, "pc": 1.5e-4,
        "primary_position": {"lat": 10.0, "lon": 20.0, "alt_km": 400.0},
    }
    ev.update(over)
    return ev


def test_event_packet_shape():
    pkt = build_czml([], START, START + timedelta(days=1), events=[_event()])[1]
    assert pkt["id"] == "conj-48274-53239-2026-11-20T12:00Z"
    assert pkt["name"] == "B and A"
    assert pkt["availability"] == "2026-11-20T11:55:40Z/2026-11-20T12:05:40Z"
    assert pkt["position"]["cartographicDegrees"] == [20.0, 10.0, 400000.0]
    assert pkt["point"]["color"]["rgba"] == [255, 102, 0, 255]
    assert pkt["point"]["pixelSize"] == 12
    assert pkt["description"] == "0.812 km, HIGH, Pc 1.50e-04"


def test_event_without_position_or_time_left_out():
    bad = [_event(primary_position=None), _event(tca="not a time"),
           _event(primary_position={"lat": float("nan"), "lon": 0, "alt_km": 1})]
    assert len(build_czml([], START, START, events=bad)) == 1


def test_event_key_is_order_free_and_minute_floored():
    assert event_key(_event()) == event_key(
        _event(primary_norad_id=48274, secondary_norad_id=53239, tca="2026-11-20T12:00:05Z"))


def test_small_helpers():
    assert iso_utc(datetime(2026, 1, 2, 3, 4, 5)) == "2026-01-02T03:04:05Z"
    assert iso_utc(datetime(2026, 1, 2, 3, 4, 5, 500000, tzinfo=UTC)) == "2026-01-02T03:04:05.5Z"
    assert hex_to_rgba("#ff0000") == [255, 0, 0, 255]
    assert hex_to_rgba("nonsense") == [170, 170, 170, 255]
    stamp = datetime(2026, 11, 20, 7, 5, 59, tzinfo=UTC)
    assert export_filename(stamp) == "vantage-20261120T0705Z.czml"


# --- GET /api/czml --------------------------------------------------------------------


def test_route_limits(client):
    many = ",".join(str(i) for i in range(1, 52))
    assert client.get("/api/czml", params={"norad_ids": many}).status_code == 400
    assert client.get("/api/czml", params={"norad_ids": "25544", "hours": 0}).status_code == 422
    assert client.get("/api/czml", params={"norad_ids": "25544", "hours": 72.5}).status_code == 422
    assert client.get("/api/czml", params={"norad_ids": "25544", "step_s": 5}).status_code == 422
    assert "99999" in client.get("/api/czml", params={"norad_ids": "99999"}).json()["detail"]
    assert client.get("/api/czml", params={"norad_ids": "99999"}).status_code == 404


def test_route_rejects_bad_ids_and_too_many_samples(client):
    r = client.get("/api/czml", params={"norad_ids": "25544,abc"})
    assert r.status_code == 400 and "abc" in r.json()["detail"]
    assert client.get("/api/czml", params={"norad_ids": " , "}).status_code == 400
    r = client.get("/api/czml", params={"norad_ids": "25544", "hours": 72, "step_s": 10})
    assert r.status_code == 400 and "20000" in r.json()["detail"]


def test_route_iss_track(client):   # ISS loaded in the test store
    r = _get(client, norad_ids="25544", hours=1, step_s=60)
    assert r.status_code == 200
    assert r.headers["content-disposition"] == 'attachment; filename="vantage-20260322T0000Z.czml"'
    body = r.json()
    assert body[0]["clock"]["interval"] == "2026-03-22T00:00:00Z/2026-03-22T01:00:00Z"
    coords = body[1]["position"]["cartographicDegrees"]
    assert len(coords) == 61 * 4
    assert coords[0::4][:3] == [0.0, 60.0, 120.0]
    assert all(350_000 < h < 450_000 for h in coords[3::4])
    assert all(-52 < lat < 52 for lat in coords[2::4])


def test_track_longitudes_continuous(client):
    coords = _get(client, norad_ids="25544", hours=6).json()[1]["position"]["cartographicDegrees"]
    lons = coords[1::4]
    assert max(abs(b - a) for a, b in zip(lons, lons[1:], strict=False)) < 30
    # The ISS laps the earth about four times in six hours, so the unwrapped
    # track must have crossed the antimeridian: the test is not vacuous.
    assert max(lons) - min(lons) > 360


def test_route_default_start_is_now(client, monkeypatch):
    before = datetime.now(UTC).replace(microsecond=0)
    body = client.get("/api/czml", params={"norad_ids": "25544", "hours": 0.5}).json()
    begin = datetime.fromisoformat(body[0]["clock"]["currentTime"].replace("Z", "+00:00"))
    assert before <= begin <= before + timedelta(seconds=5)


def test_route_exports_conjunction_among_listed_ids(client):
    body = _get(client, norad_ids="48274,53239", hours=1).json()
    assert [p["id"] for p in body[:3]] == ["document", "sat-48274", "sat-53239"]
    events = [p for p in body if p["id"].startswith("conj-")]
    assert events, "the docked station modules must export as a conjunction"
    ev = events[0]
    assert ev["id"].startswith("conj-48274-53239-2026-03-22T")
    assert ev["name"] == "CSS (TIANHE) and CSS (WENTIAN)"
    assert ev["point"]["color"]["rgba"] == [255, 0, 0, 255]  # CRITICAL
    # Docked modules share one element set: no 2D Pc applies, and none is shown as 0.
    assert ev["description"] == "0.000 km, CRITICAL, Pc n/a (docked)"
    assert re.search(r"\b1 conjunction within 10 km", body[0]["description"])


def test_route_conjunctions_off_and_single_object(client):
    body = _get(client, norad_ids="48274,53239", hours=1, conjunctions="false").json()
    assert not [p for p in body if p["id"].startswith("conj-")]
    body = _get(client, norad_ids="25544", hours=1).json()
    assert len(body) == 2


def test_route_never_screens_objects_outside_the_list(client):
    # ISS and Hubble only: the docked station modules are in the store but not asked for.
    body = _get(client, norad_ids="25544,20580", hours=1).json()
    assert all("48274" not in p["id"] and "53239" not in p["id"] for p in body)


# --- the page button ------------------------------------------------------------------


def test_worldview_has_czml_button_wired_to_the_route():
    page = WORLDVIEW.read_text(encoding="utf-8")
    assert 'id="btn-czml"' in page
    assert "/api/czml?" in page
    assert "$('btn-czml').addEventListener('click', exportCzml)" in page
