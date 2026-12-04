"""Tests for sda.ports: destination matching, inferred port calls, expected arrivals
and the port board. Ports are a hand-made index; no catalog, no network."""

from __future__ import annotations

import sqlite3
import time
from datetime import UTC, datetime
from pathlib import Path

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

from sda import infra, maritime, ports, vesselinfo
from sda.routes.vessels import router as vessels_router

NOW = datetime(2026, 11, 23, 12, 0, tzinfo=UTC).timestamp()

ROTTERDAM = ports.Port(id="port-31140", name="Rotterdam", lat=51.9, lon=4.483333,
                       locode="NLRTM", country="Netherlands", size="large")
ANTWERP = ports.Port(id="port-30170", name="Antwerpen", lat=51.233, lon=4.4, locode="BEANR",
                     country="Belgium", size="large", alt_name="Antwerp")
PORT_SAID = ports.Port(id="port-46000", name="Port Said", lat=31.25, lon=32.3,
                       locode="EGPSD", country="Egypt", size="medium")
IDX = ports.PortIndex([ROTTERDAM, ANTWERP, PORT_SAID])


@pytest.fixture(autouse=True)
def clean():
    vesselinfo.reset()
    yield
    vesselinfo.reset()
    ports.set_index(None)


def test_destination_matches_locode():
    for text in ("NLRTM", "ROTTERDAM", "NL RTM", "rotterdam, nl", "DEHAM>NLRTM", "NL-RTM"):
        assert ports.destination_matches(text, ROTTERDAM), text
        assert IDX.resolve(text) is ROTTERDAM, text
    assert not ports.destination_matches("NLRTM>DEHAM", ROTTERDAM)
    assert not ports.destination_matches("FOR ORDERS", ROTTERDAM)
    assert not ports.destination_matches("", ROTTERDAM)
    assert IDX.resolve("ANTWERP") is ANTWERP and IDX.resolve("PORT SAID") is PORT_SAID
    assert IDX.resolve("FOR ORDERS") is None


def test_lookup_by_id_locode_and_name():
    assert IDX.get("port-31140") is ROTTERDAM
    assert IDX.get("nlrtm") is ROTTERDAM
    assert IDX.get("31140") is ROTTERDAM
    assert IDX.get("Antwerp") is ANTWERP
    assert IDX.get("nowhere") is None


def berth(t0: float, minutes: int, sog: float = 0.1) -> list[dict]:
    return [{"t": t0 + m * 60.0, "lat": 51.9, "lon": 4.45, "sog_kn": sog}
            for m in range(0, minutes + 1, 5)]


def test_port_call_needs_20_minutes():
    outside = [{"t": NOW - 7200, "lat": 52.2, "lon": 3.5, "sog_kn": 12.0}]
    short = outside + berth(NOW - 3600, 15) + [{"t": NOW, "lat": 52.2, "lon": 3.5,
                                                 "sog_kn": 12.0}]
    assert ports.calls_from_points(short, IDX) == []
    long = outside + berth(NOW - 3600, 25) + [{"t": NOW, "lat": 52.2, "lon": 3.5,
                                                "sog_kn": 12.0}]
    calls = ports.calls_from_points(long, IDX)
    assert len(calls) == 1
    call = calls[0]
    assert call["port"] == "Rotterdam" and call["inferred"] is True
    assert call["label"] == "inferred from positions"
    assert call["arrived"] == vesselinfo.iso(NOW - 3600)
    assert call["departed"] == vesselinfo.iso(NOW)


def test_fast_inside_port_is_not_a_call():
    assert ports.calls_from_points(berth(NOW - 3600, 60, sog=6.0), IDX) == []


def test_still_in_port_has_no_departure():
    calls = ports.calls_from_points(berth(NOW - 3600, 40), IDX)
    assert len(calls) == 1 and calls[0]["departed"] is None


def test_port_calls_reads_history():
    for p in berth(NOW - 3 * 3600, 60):
        vesselinfo.record_position("244123000", p["t"], p["lat"], p["lon"], p["sog_kn"])
    vesselinfo.record_position("244123000", NOW - 3600, 52.3, 3.4, 13.0)
    calls = ports.port_calls("244123000", NOW - 86400, NOW, idx=IDX)
    assert [c["port"] for c in calls] == ["Rotterdam"]
    assert calls[0]["departed"] == vesselinfo.iso(NOW - 3600)


def fake_router(origin, dest):
    return 100.0, [[origin[0], origin[1]], [dest[0], dest[1]]]


def static(mmsi: str, dest: str, t: float, name: str = "") -> None:
    vesselinfo.merge_static(mmsi, {"ShipStaticData": {
        "Name": name or "SHIP " + mmsi, "Destination": dest, "ImoNumber": 0, "Type": 70,
        "Eta": {"Month": 11, "Day": 24, "Hour": 6, "Minute": 0}}}, t)


def test_expected_lists_matching_fresh_destinations():
    static("1", "NLRTM", NOW - 3600)
    static("2", "ROTTERDAM", NOW - 3600)
    static("3", "NLRTM", NOW - 3 * 86400)   # stale: never shown as current
    static("4", "BEANR", NOW - 3600)
    for i in range(4):
        vesselinfo.record_position("1", NOW - 3000 + i * 600, 52.0, 3.0, 10.0)
    rows = ports.expected("NLRTM", now=NOW, idx=IDX, router=fake_router)
    assert sorted(r["mmsi"] for r in rows) == ["1", "2"]
    one = next(r for r in rows if r["mmsi"] == "1")
    assert one["eta_reported"] == "2026-11-24T06:00:00Z"
    assert one["eta_estimate"] == vesselinfo.iso(NOW + 10 * 3600)
    two = next(r for r in rows if r["mmsi"] == "2")
    assert two["eta_estimate"] is None and "No position" in two["estimate_reason"]


def test_board_sections():
    static("10", "NLRTM", NOW - 600, name="AT BERTH")
    for p in berth(NOW - 1800, 30):
        vesselinfo.record_position("10", p["t"], p["lat"], p["lon"], p["sog_kn"])
    for p in berth(NOW - 6 * 3600, 60):
        vesselinfo.record_position("11", p["t"], p["lat"], p["lon"], p["sog_kn"])
    vesselinfo.record_position("11", NOW - 4 * 3600, 52.4, 3.2, 12.0)
    out = ports.board("Rotterdam", now=NOW, idx=IDX, router=fake_router)
    assert out is not None
    assert [r["mmsi"] for r in out["in_port"]] == ["10"]
    assert {r["mmsi"] for r in out["arrived_24h"]} == {"10", "11"}
    assert [r["mmsi"] for r in out["departed_24h"]] == ["11"]
    assert out["expected"][0]["estimate_reason"] == "Already inside the port area."
    assert "inferred from positions" in out["rule"].lower() or "inferred" in out["note"]
    assert len(out["port"]["polygon"]) == 25
    assert ports.board("nowhere", now=NOW, idx=IDX) is None


def test_index_from_infra_catalog(tmp_path: Path, monkeypatch):
    db = tmp_path / "infra.sqlite"
    conn = sqlite3.connect(db)
    conn.execute("CREATE TABLE items (rid INTEGER PRIMARY KEY, uid TEXT, kind TEXT, sub TEXT,"
                 " name TEXT, country TEXT, lat REAL, lon REAL, score REAL, brief TEXT,"
                 " codes TEXT, extra TEXT)")
    conn.execute("INSERT INTO items (uid, kind, sub, name, country, lat, lon, score, brief,"
                 " codes, extra) VALUES ('port-31140', 'port', 'large', 'Rotterdam', 'NL',"
                 " 51.9, 4.48, 4000, '', 'NLRTM 31140', '{\"un_locode\": \"NLRTM\"}')")
    conn.commit()
    conn.close()
    monkeypatch.setattr(infra, "db_path", lambda: db)
    idx = ports.get_index()
    assert idx.available and idx.get("NLRTM").name == "Rotterdam"
    monkeypatch.setattr(infra, "db_path", lambda: tmp_path / "missing.sqlite")
    assert ports.get_index().available is False


@pytest.fixture
def client(monkeypatch) -> TestClient:
    monkeypatch.setenv("AISSTREAM_API_KEY", "k")
    monkeypatch.setattr(maritime, "touch_stream", lambda key: None)
    monkeypatch.setattr(maritime, "ais_status",
                        lambda: {"connected": True, "error": None, "cached_vessels": 0})
    app = FastAPI()
    app.include_router(vessels_router)
    return TestClient(app)


def test_board_route(client):
    ports.set_index(IDX)
    static("20", "NLRTM", time.time() - 60)
    body = client.get("/api/ports/NLRTM/board").json()
    assert body["port"]["name"] == "Rotterdam" and body["expected_count"] == 1
    assert client.get("/api/ports/nowhere/board").status_code == 404


def test_board_route_without_catalog(client):
    ports.set_index(ports.PortIndex([], available=False))
    r = client.get("/api/ports/NLRTM/board")
    assert r.status_code == 503 and "sda.infra import" in r.json()["detail"]


def test_board_counts_calls_at_harbours_inside_the_port():
    schiedam = ports.Port(id="port-31130", name="Schiedam", lat=51.905, lon=4.40,
                          locode="NLSCI", size="small")
    idx = ports.PortIndex([ROTTERDAM, schiedam])
    for p in berth(NOW - 3600, 40):
        vesselinfo.record_position("30", p["t"], 51.905, 4.401, p["sog_kn"])
    out = ports.board("NLRTM", now=NOW, idx=idx)
    assert [(r["mmsi"], r["at"]) for r in out["arrived_24h"]] == [("30", "Schiedam")]
    assert [r["mmsi"] for r in out["in_port"]] == ["30"]


def test_locode_aliases_and_alternate_names():
    keppel = ports.Port(id="port-50000", name="Keppel - (East Singapore)", lat=1.26,
                        lon=103.84, locode="SGKEP", size="large", alt_name="Keppel Harbor")
    said = ports.Port(id="port-45140", name="Bur Sa'id", lat=31.25, lon=32.3,
                      locode="EGPSD", size="large", alt_name="Port Said; Bur Said")
    idx = ports.PortIndex([keppel, said])
    assert idx.resolve("SGSIN") is keppel and idx.resolve("SINGAPORE") is keppel
    assert idx.resolve("KEPPEL") is keppel and idx.resolve("PORT SAID") is said
    assert ports.destination_matches("SG SIN", keppel)
