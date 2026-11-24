"""Tests for sda.vesselinfo: AIS static data merged with positions by MMSI, stale
destinations, ITU ship types, ETAs, and the AIS subscription that feeds them.

Fixtures in tests/data/ais are AISStream frames shaped after the published message
models (github.com/aisstream/ais-message-models, type-definition.yaml). Nothing here
opens a socket; the sea router is a fake.
"""

from __future__ import annotations

import json
import time
from datetime import UTC, datetime
from pathlib import Path

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

from sda import maritime, ports, sanctions, vesselinfo
from sda.routes import worldview
from sda.routes.vessels import router as vessels_router

DATA = Path(__file__).parent / "data" / "ais"
SANCTIONS = Path(__file__).parent / "data" / "sanctions"
NOW = datetime(2026, 11, 23, 10, 0, tzinfo=UTC).timestamp()


def sample_store() -> sanctions.SanctionsStore:
    store = sanctions.SanctionsStore(SANCTIONS / "never-written", allow_network=False)
    ofac = sanctions.parse_ofac((SANCTIONS / "sdn_sample.csv").read_text(encoding="utf-8"))
    store._install({"ofac": ofac}, {}, time.time())
    return store


def frame(name: str) -> dict:
    return json.loads((DATA / name).read_text(encoding="utf-8"))


@pytest.fixture(autouse=True)
def clean():
    vesselinfo.reset()
    worldview.stop_ais_stream()
    yield
    vesselinfo.reset()
    worldview.stop_ais_stream()
    ports.set_index(None)


ROTTERDAM = ports.Port(id="port-31140", name="Rotterdam", lat=51.9, lon=4.483333,
                       locode="NLRTM", country="Netherlands", size="large")


def test_type_names():
    assert vesselinfo.type_name(70) == "Cargo"
    assert vesselinfo.type_name(80) == "Tanker"
    assert vesselinfo.type_name(30) == "Fishing"
    assert vesselinfo.type_name(71) == "Cargo, hazardous category A"
    assert vesselinfo.type_name(52) == "Tug"
    assert vesselinfo.type_name(0) == "Not available"
    assert vesselinfo.type_name(None) == ""


def test_static_then_position_merges():
    assert worldview.ais_ingest(frame("ship_static_data.json")) is False
    assert "244123000" not in worldview._ais_vessels()  # static never writes a position
    assert worldview.ais_ingest(frame("position_report.json")) is True
    rec = vesselinfo.particulars("244123000")
    pos = worldview._ais_vessels()["244123000"]
    assert rec["imo"] == "9321483" and rec["callsign"] == "PBCD"
    assert rec["destination"] == "NLRTM" and rec["type_name"] == "Cargo, hazardous category A"
    assert rec["length_m"] == 366.0 and rec["beam_m"] == 51.0 and rec["draught_m"] == 14.5
    assert pos["sog_kn"] == 14.1
    assert vesselinfo.latest("244123000")["lat"] == pytest.approx(51.95)


def test_position_then_static_merges():
    assert worldview.ais_ingest(frame("position_report.json")) is True
    assert worldview.ais_ingest(frame("ship_static_data.json")) is False
    pos = worldview._ais_vessels()["244123000"]
    assert pos["sog_kn"] == 14.1  # the static frame did not overwrite the position row
    assert vesselinfo.particulars("244123000")["imo"] == "9321483"


def test_class_b_parts_merge_without_erasing():
    vesselinfo.merge_static("235000111", frame("static_data_report_a.json")["Message"], NOW)
    vesselinfo.merge_static("235000111", frame("static_data_report_b.json")["Message"], NOW)
    rec = vesselinfo.particulars("235000111")
    assert rec["name"] == "SEA SPRITE" and rec["callsign"] == "MXYZ1"
    assert rec["type_name"] == "Pleasure craft" and rec["length_m"] == 12.0
    assert rec["ais_class"] == "B" and rec["imo"] is None


def test_subscription_asks_for_static_types():
    sent = json.loads(worldview.ais_subscribe_frame("k"))
    assert sent["FilterMessageTypes"] == ["PositionReport", "ShipStaticData", "StaticDataReport"]


def test_stale_destination_flagged():
    vesselinfo.merge_static("244123000", frame("ship_static_data.json")["Message"], NOW)
    rec = vesselinfo.particulars("244123000")
    assert not vesselinfo.is_stale(rec["voyage_time"], NOW + 47 * 3600)
    assert vesselinfo.is_stale(rec["voyage_time"], NOW + 49 * 3600)
    fresh = vesselinfo.destination_block(rec, NOW + 3600)
    assert fresh["current"] == "NLRTM" and fresh["stale"] is False
    old = vesselinfo.destination_block(rec, NOW + 3 * 86400)
    assert old["current"] is None and old["stale"] is True
    assert old["text"] == "NLRTM" and "may no longer be current" in old["note"]


def test_eta_year_is_nearest():
    dec30 = datetime(2026, 12, 30, tzinfo=UTC).timestamp()
    assert vesselinfo.eta_iso({"Month": 1, "Day": 3, "Hour": 8, "Minute": 0}, dec30) == \
        "2027-01-03T08:00:00Z"
    assert vesselinfo.eta_iso({"Month": 0, "Day": 0, "Hour": 24, "Minute": 60}, dec30) is None
    reported = vesselinfo.particulars("x")
    assert reported is None


def test_eta_estimate_from_route():
    def fake_router(origin, dest):
        return 100.0, [[origin[0], origin[1]], [dest[0], dest[1]]]

    out = vesselinfo.eta_estimate(51.0, 2.0, 51.9, 4.48, 10.0, NOW, router=fake_router)
    assert out["hours"] == pytest.approx(10.0)
    assert out["eta_estimate"] == "2026-11-23T20:00:00Z"
    assert out["estimate"] is True
    assert out["sentence"] == "Estimate from a sea route and recent speed"
    assert len(out["route"]) == 2
    slow = vesselinfo.eta_estimate(51.0, 2.0, 51.9, 4.48, 0.2, NOW, router=fake_router)
    assert slow["eta_estimate"] is None and "Not under way" in slow["reason"]


def test_mean_speed_over_six_hours():
    for i in range(10):
        vesselinfo.record_position("1", NOW - 3600 + i * 400, 51.0, 2.0, 10.0 + i % 2)
    pts, src = vesselinfo.positions("1", NOW - 6 * 3600, NOW)
    assert src == "memory"
    assert vesselinfo.mean_speed(pts, NOW) == pytest.approx(10.5, abs=0.1)
    assert vesselinfo.mean_speed(pts[:2], NOW) is None


def test_history_is_downsampled_and_bounded(monkeypatch):
    monkeypatch.setattr(vesselinfo, "HISTORY_LIMIT", 2)
    for i in range(30):
        vesselinfo.record_position("7", NOW + i * 10, 1.0, 1.0, 5.0)
    pts, _ = vesselinfo.positions("7", NOW - 1, NOW + 1000)
    assert len(pts) == 2  # one stored point per 5 minutes, plus the latest fix
    for m in ("a", "b", "c"):
        vesselinfo.record_position(m, NOW, 1.0, 1.0, 5.0)
    assert len(vesselinfo.tracked_mmsis()) == 2


@pytest.fixture
def client(monkeypatch) -> TestClient:
    monkeypatch.setenv("AISSTREAM_API_KEY", "test-key-not-returned")
    monkeypatch.setattr(maritime, "touch_stream", lambda key: None)
    monkeypatch.setattr(maritime, "ais_status",
                        lambda: {"connected": True, "error": None, "cached_vessels": 1})
    store = sample_store()
    sanctions.set_store(store)
    ports.set_index(ports.PortIndex([ROTTERDAM]))
    app = FastAPI()
    app.include_router(vessels_router)
    yield TestClient(app)
    sanctions.set_store(None)


def test_vessel_endpoint_merges_and_estimates(client, monkeypatch):
    monkeypatch.setattr(vesselinfo, "searoute_router",
                        lambda o, d: (100.0, [[o[0], o[1]], [d[0], d[1]]]))
    t0 = time.time()
    for i in range(7, 0, -1):
        vesselinfo.record_position("244123000", t0 - i * 600, 51.9, 3.0, 10.0)
    worldview.ais_ingest(frame("ship_static_data.json"))
    worldview.ais_ingest(frame("position_report.json"))
    body = client.get("/api/vessels/244123000").json()
    assert body["found"] is True and "test-key" not in json.dumps(body)
    assert body["particulars"]["imo"] == "9321483"
    assert body["destination"]["current"] == "NLRTM"
    assert body["destination"]["port"]["name"] == "Rotterdam"
    assert body["eta"]["estimate"] is True and body["eta"]["eta_estimate"]
    assert body["eta"]["sentence"] == "Estimate from a sea route and recent speed"
    assert body["links"][0]["url"].endswith("P_IMO=9321483")
    assert "inferred from positions" in body["port_calls_note"]


def test_vessel_endpoint_unknown_and_bad(client):
    body = client.get("/api/vessels/123456789").json()
    assert body["found"] is False and "Nothing received" in body["message"]
    assert client.get("/api/vessels/abc").status_code == 422


def test_vessel_endpoint_without_key(client, monkeypatch):
    monkeypatch.delenv("AISSTREAM_API_KEY", raising=False)
    body = client.get("/api/vessels/123456789").json()
    assert body["key_configured"] is False and "AISSTREAM_API_KEY" in body["error"]


def test_sanction_by_imo_from_static(monkeypatch):
    store = sample_store()
    listed = next(r for rows in store.records.values() for r in rows if r.get("imo"))
    msg = frame("ship_static_data.json")["Message"]
    msg["ShipStaticData"]["ImoNumber"] = int(listed["imo"])
    vesselinfo.merge_static("999999999", msg, NOW)
    flags = maritime.sanction_flags({"mmsi": "999999999", "name": "X"}, store)
    assert flags["sanction"]["matched_on"] == "imo"
