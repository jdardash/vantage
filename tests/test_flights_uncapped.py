"""/api/flights sends every OpenSky state as packed rows (Task B1).

The old proxy kept the first 2,000 states. Offline: the OpenSky fetch is faked.
"""

from __future__ import annotations

import gzip
import json

import pytest
from fastapi.testclient import TestClient

import sda.aviation as av
import sda.routes.worldview as wv
from sda import aircraftdb
from sda.api import app

client = TestClient(app)


def state(i: int, **over) -> list:
    """One OpenSky state vector (extended: 18 fields, category last)."""
    hex_id = f"{0x3c0000 + i:06x}"
    row = [hex_id, f"TST{i:<5}", "Germany", 0, 0, -10.0 + (i % 200) * 0.1,
           40.0 + (i // 200) * 0.1, 10000.0 + i, False, 230.0, 90.0, -5.25, None,
           10100.0, "1000", False, 0, 4]
    for k, v in over.items():
        row[int(k[1:])] = v
    return row


@pytest.fixture
def fake_states(monkeypatch):
    monkeypatch.delenv("OPENSKY_CLIENT_ID", raising=False)
    monkeypatch.delenv("OPENSKY_CLIENT_SECRET", raising=False)
    monkeypatch.setenv("SDA_AIRCRAFTDB_DIR", "Z:/nonexistent/aircraftdb")
    monkeypatch.setenv("SDA_OPENSKY", "1")
    wv.reset_flights_cache()
    av.reset_state()
    aircraftdb._TYPE_MEMO.clear()
    holder: dict = {"states": []}

    async def fetch(token):
        return 200, {"time": 1795500000, "states": holder["states"]}

    monkeypatch.setattr(wv, "_fetch_opensky_states", fetch)
    yield holder
    wv.reset_flights_cache()
    av.reset_state()
    aircraftdb._TYPE_MEMO.clear()


def test_flights_not_capped(fake_states):
    fake_states["states"] = [state(i) for i in range(5000)]
    body = client.get("/api/flights").json()
    assert body["count"] == 5000
    assert len(body["rows"]) == 5000
    assert body["fields"] == list(wv.FLIGHT_FIELDS)
    assert len({r[0] for r in body["rows"]}) == 5000


def test_rows_carry_category_source_and_vertical_rate(fake_states):
    fake_states["states"] = [
        state(1),
        state(2, s8=True, s7=None, s16=2, s17=8),
        state(3, s5=None),  # no position: skipped
        state(4, s17=0, s16=3),
    ]
    body = client.get("/api/flights").json()
    rows = [dict(zip(body["fields"], r, strict=True)) for r in body["rows"]]
    assert [r["icao24"] for r in rows] == ["3c0001", "3c0002", "3c0004"]
    first, ground, other = rows
    assert first["category"] == "A3" and first["source"] == "adsb"
    assert first["vertical_rate"] == round(-5.25, 1)
    assert first["callsign"] == "TST1" and first["type"] == "" and first["military"] is False
    assert ground["on_ground"] is True and ground["alt_m"] == 0.0
    assert ground["category"] == "A7" and ground["source"] == "mlat"
    assert other["category"] is None and other["source"] == "other"


def test_private_and_military_come_from_adsblol(fake_states):
    av.state().store["3c0001"] = {"hex": "3c0001", "private": True, "military": False}
    av.state().store["3c0002"] = {"hex": "3c0002", "private": False, "military": True}
    fake_states["states"] = [state(1), state(2)]
    rows = client.get("/api/flights").json()["rows"]
    by = {r[0]: dict(zip(wv.FLIGHT_FIELDS, r, strict=True)) for r in rows}
    assert by["3c0001"]["callsign"] == ""  # LADD or PIA: callsign withheld
    assert by["3c0002"]["military"] is True


def test_payload_is_gzipped_when_asked(fake_states):
    fake_states["states"] = [state(i) for i in range(3000)]
    resp = client.get("/api/flights", headers={"Accept-Encoding": "gzip"})
    assert resp.headers.get("content-encoding") == "gzip"
    assert resp.json()["count"] == 3000
    raw = client.get("/api/flights", headers={"Accept-Encoding": "identity"})
    assert raw.headers.get("content-encoding") is None
    assert raw.json() == resp.json()
    plain = json.dumps(resp.json(), separators=(",", ":")).encode()
    assert len(gzip.compress(plain)) < len(plain) / 3


def test_types_from_the_registry(fake_states, tmp_path, monkeypatch):
    monkeypatch.setenv("SDA_AIRCRAFTDB_DIR", str(tmp_path))
    rec = {"hex": "3c0001", "registration": "D-ABCD", "serial": "1", "built": "2010",
           "manufacturer": "Airbus", "model": "A320", "typecode": "A320", "owner": "",
           "operator": ""}
    aircraftdb.build_db(aircraftdb.db_path(), [rec], [])
    fake_states["states"] = [state(1), state(2)]
    rows = client.get("/api/flights").json()["rows"]
    types = {r[0]: r[wv.FLIGHT_FIELDS.index("type")] for r in rows}
    assert types == {"3c0001": "A320", "3c0002": ""}
