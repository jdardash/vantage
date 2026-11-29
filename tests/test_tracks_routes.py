"""Tests for the track archive routes, the archived GPS hours, /health and /doctor (Task B2).

Offline: OpenSky is faked, the archive lives in a temporary folder.
"""

from __future__ import annotations

import time

import pytest
from fastapi.testclient import TestClient

import sda.aviation as av
import sda.routes.worldview as wv
from sda import aircraftdb, doctor, trackstore, vesselinfo
from sda.api import app

client = TestClient(app)
T0 = 1_795_392_000


def ac(hex_id: str, t: float, lat: float = 50.0, lon: float = 8.0) -> dict:
    return {"hex": hex_id, "t": t, "lat": lat, "lon": lon, "alt_m": 11000.0, "spd": 460.0,
            "hdg": 45.0, "ground": False}


@pytest.fixture(autouse=True)
def clean(monkeypatch):
    monkeypatch.delenv(trackstore.DIR_ENV, raising=False)
    trackstore.reset()
    av.reset_state()
    vesselinfo.reset()
    yield
    trackstore.reset()
    av.reset_state()
    vesselinfo.reset()


@pytest.fixture
def archive(tmp_path, monkeypatch):
    monkeypatch.setenv(trackstore.DIR_ENV, str(tmp_path))
    return tmp_path


def test_span_off_says_how_to_turn_it_on():
    body = client.get("/api/tracks/span").json()
    assert body == {"enabled": False, "note": trackstore.OFF_NOTE, "ac": None, "ship": None}
    one = client.get("/api/tracks/ac/4ca7b4").json()
    assert one["points"] == [] and one["note"] == trackstore.OFF_NOTE and not one["archive"]
    snap = client.get(f"/api/tracks/snapshot?kind=ac&t={T0}").json()
    assert snap["rows"] == [] and snap["note"] == trackstore.OFF_NOTE


def test_track_route_returns_points(archive):
    trackstore.record_aircraft([ac("4ca7b4", T0 + i * 60) for i in range(5)])
    body = client.get(f"/api/tracks/ac/4CA7B4?start={T0}&end={T0 + 3600}").json()
    assert body["count"] == 5 and body["archive"] is True
    assert body["points"][0] == {"t": T0, "lat": 50.0, "lon": 8.0, "alt_m": 11000,
                                 "spd": 460.0, "hdg": 45.0, "ground": False}
    assert "archive" in body["source"]
    empty = client.get(f"/api/tracks/ac/4ca7b5?start={T0}&end={T0 + 60}").json()
    assert empty["points"] == [] and empty["note"]
    assert client.get("/api/tracks/plane/4ca7b4").status_code == 422
    assert client.get("/api/tracks/ac/zzzzzz").status_code == 422
    assert client.get(f"/api/tracks/ac/4ca7b4?start={T0}&end={T0 + 40 * 86400}"
                      ).status_code == 422


def test_private_aircraft_track_is_refused(archive):
    av.ingest({"ac": [{"hex": "a00001", "lat": 50.0, "lon": 8.0, "dbFlags": 8,
                       "alt_baro": 30000}], "now": T0 * 1000}, now_s=T0)
    body = client.get(f"/api/tracks/ac/a00001?start={T0 - 60}&end={T0 + 60}").json()
    assert body["private"] is True and body["points"] == []
    assert body["note"] == trackstore.PRIVATE_NOTE


def test_ship_track_falls_back_to_memory_when_off():
    now = time.time()
    vesselinfo.record_position("244123000", now - 600, 51.0, 3.0, 11.0)
    body = client.get("/api/tracks/ship/244123000").json()
    assert body["count"] == 1 and body["points"][0]["spd"] == 11.0
    assert "memory" in body["source"] and body["note"] == trackstore.OFF_NOTE


def test_snapshot_route_packs_rows_and_crosses_antimeridian(archive):
    t = T0 + 3600
    trackstore.record_aircraft([ac("c00001", t - 30, lon=179.0), ac("c00002", t - 30, lon=-179.0),
                                ac("c00003", t - 30, lon=0.0), ac("c00004", t - 200, lon=179.5)])
    body = client.get(f"/api/tracks/snapshot?kind=ac&t={t}&south=-90&west=170&north=90"
                      "&east=-170").json()
    assert body["fields"] == list(trackstore_fields())
    assert sorted(r[0] for r in body["rows"]) == ["c00001", "c00002"]
    assert body["archive"] is True and body["window_s"] == 120
    assert client.get(f"/api/tracks/snapshot?kind=bus&t={t}").status_code == 422
    gz = client.get(f"/api/tracks/snapshot?kind=ac&t={t}", headers={"Accept-Encoding": "gzip"})
    assert gz.status_code == 200 and gz.json()["count"] == 3


def trackstore_fields():
    from sda.routes import tracks

    return tracks.SNAPSHOT_FIELDS


def test_span_route_reports_size_and_limits(archive):
    trackstore.record_aircraft([ac("4ca7b4", T0), ac("4ca7b4", T0 + 600)])
    body = client.get("/api/tracks/span").json()
    assert body["enabled"] and body["span"]["ac"] == [T0, T0 + 600]
    assert body["ac"] == [T0, T0 + 600] and body["ship"] is None
    assert body["bytes"] > 0 and body["max_bytes"] == 4096 * 1024 * 1024
    assert body["ac_days"] == 30 and body["ship_days"] == 7
    assert "not free" in body["note"]


def test_gps_interference_at_serves_archived_hour(archive, monkeypatch):
    off = client.get(f"/api/aviation/gps-interference?at={T0}").json()
    assert off["hexes"] == [] and "No interference snapshot" in off["error"]
    hexes = [{"q": 3, "r": -1, "pct": 14.2, "level": "high", "aircraft": 9}]
    assert trackstore.record_gps(T0 + 1800, hexes)
    body = client.get(f"/api/aviation/gps-interference?at={T0 + 60}").json()
    assert body["archived"] is True and body["hexes"] == hexes
    assert body["hour_start"] == T0 and body["recorded_at"] == T0 + 1800
    assert "not measured" in body["method"]


def test_gps_interference_at_with_archive_off():
    body = client.get(f"/api/aviation/gps-interference?at={T0}").json()
    assert body["hexes"] == [] and body["error"] == trackstore.OFF_NOTE


def test_live_gps_layer_keeps_an_hourly_snapshot(archive, monkeypatch):
    now = time.time()
    st = av.state()
    for i in range(6):
        st.observations.append((now - 60, 50.0 + i * 0.01, 8.0, f"a1000{i}", i < 3))
    body = client.get("/api/aviation/gps-interference").json()
    assert body["hexes"]
    kept = trackstore.gps_at(now)
    assert kept is not None and kept["hexes"] == body["hexes"]


def test_health_and_doctor_report_the_archive(archive):
    trackstore.record_aircraft([ac("4ca7b4", T0)])
    health = client.get("/health").json()
    arch = health["track_archive"]
    assert arch["enabled"] and arch["bytes"] > 0 and arch["max_bytes"] > 0
    assert arch["span_utc"]["ac"] == ["2026-11-23T00:00:00Z", "2026-11-23T00:00:00Z"]
    check = doctor.check_track_archive()
    assert check.status == doctor.STATUS_WARN and "import-private" in check.detail
    assert "of 4096.0 MB cap" in check.detail and "keeps aircraft 30 d" in check.detail
    store = trackstore.store()
    assert store is not None
    store.import_private(["a00009"])
    assert doctor.check_track_archive().status == doctor.STATUS_OK
    assert any(c.name == "track archive" for c in doctor.run_checks().checks)


def test_doctor_and_health_with_archive_off():
    assert doctor.check_track_archive().status == doctor.STATUS_SKIP
    assert client.get("/health").json()["track_archive"]["enabled"] is False


def test_flights_route_records_into_the_archive(archive, monkeypatch):
    monkeypatch.setenv("SDA_OPENSKY", "1")
    monkeypatch.delenv("OPENSKY_CLIENT_ID", raising=False)
    monkeypatch.delenv("OPENSKY_CLIENT_SECRET", raising=False)
    monkeypatch.setenv("SDA_AIRCRAFTDB_DIR", "Z:/nonexistent/aircraftdb")
    aircraftdb._TYPE_MEMO.clear()
    wv.reset_flights_cache()
    states = [
        ["3c6444", "DLH4AB ", "Germany", T0, T0, 8.5, 50.1, 10000.0, False, 250.0, 271.0,
         0.0, None, 10100.0, "1000", False, 0, 4],
        ["a00002", "N2     ", "United States", T0, T0, -80.0, 30.0, 3000.0, False, 90.0, 10.0,
         0.0, None, 3100.0, "1200", False, 0, 2],
    ]
    av.ingest({"ac": [{"hex": "a00002", "lat": 30.0, "lon": -80.0, "dbFlags": 4,
                       "alt_baro": 10000}], "now": T0 * 1000}, now_s=T0)

    async def fetch(token):
        return 200, {"time": T0, "states": states}

    monkeypatch.setattr(wv, "_fetch_opensky_states", fetch)
    try:
        assert client.get("/api/flights").json()["count"] == 2
        deadline = time.monotonic() + 5
        while (wv._ARCHIVE_JOB is None or not wv._ARCHIVE_JOB.done()) and \
                time.monotonic() < deadline:
            time.sleep(0.01)
        rows = trackstore.track("ac", "3c6444", T0 - 1, T0 + 1)
        assert len(rows) == 1 and rows[0]["spd"] == round(250.0 / 0.514444)
        assert trackstore.track("ac", "a00002", 0, T0 + 1) == []
    finally:
        wv.reset_flights_cache()
        aircraftdb._TYPE_MEMO.clear()
