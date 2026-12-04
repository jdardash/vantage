"""Tests for sda.airspace: FIR lookup, the runway and navaid store, US class airspace.

Fixtures under tests/data/airspace are trimmed from the VATSpy data project
v2611.2 (Boundaries.geojson and VATSpy.dat, CC BY-SA 4.0), OurAirports
runways.csv and navaids.csv (public domain) and one FAA Class_Airspace query
around San Francisco, all captured 2026-11-24. Nothing touches the network.
"""

from __future__ import annotations

import asyncio
import json
from pathlib import Path

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

from sda import airspace
from sda.routes.avwx import router

DATA = Path(__file__).parent / "data" / "airspace"


@pytest.fixture
def store(tmp_path, monkeypatch) -> Path:
    monkeypatch.setenv("SDA_AIRSPACE_DIR", str(tmp_path))
    airspace.reset()
    airspace.build_from_files(tmp_path, DATA / "boundaries_sample.geojson",
                              DATA / "vatspy_sample.dat", DATA / "runways_sample.csv",
                              DATA / "navaids_sample.csv")
    yield tmp_path
    airspace.reset()


def test_vatspy_names():
    names = airspace.parse_vatspy_firs((DATA / "vatspy_sample.dat").read_text("utf-8"))
    assert names["KZKC"] == "Kansas City"
    assert names["KZKC-W"] == "Kansas City (West)"
    assert names["CZQX"] == "Gander"


def test_fir_of_point(store):
    fir = airspace.fir_of_point(38.5, -98.5)    # over Kansas
    assert fir is not None and fir["id"] == "KZKC"
    assert "ZKC" in fir["id"] and fir["name"] == "Kansas City"
    assert fir["sectors"] == ["KZKC-W"]          # the whole FIR before its sector
    assert "VATSpy" in fir["attribution"] and "not an official source" in fir["caveat"]
    assert airspace.fir_of_point(39.7, -104.9)["id"] == "KZDV"   # Denver
    assert airspace.fir_of_point(51.5, -0.1)["id"] == "EGTT"     # London
    assert airspace.fir_of_point(0.0, 0.0) is None


def test_fir_index_wraps_the_antimeridian():
    doc = {"features": [{"properties": {"id": "NZZO", "parent": "NZZO", "name": "Auckland"},
                         "geometry": {"type": "MultiPolygon", "coordinates": [[[
                             [170.0, -30.0], [-170.0, -30.0], [-170.0, -20.0],
                             [170.0, -20.0], [170.0, -30.0]]]]}}]}
    idx = airspace.FirIndex(doc)
    assert idx.fir_of_point(-25.0, 179.0)["id"] == "NZZO"
    assert idx.fir_of_point(-25.0, -175.0)["id"] == "NZZO"
    assert idx.fir_of_point(-25.0, 160.0) is None


def test_runways_and_navaids_in_box(store):
    st = airspace.get_store()
    rw = st.runways(37.3, -122.6, 38.0, -122.0)
    names = {r["name"] for r in rw}
    assert "KSFO runway 10L/28R" in names
    assert all(r["airport"] in {"KSFO", "KOAK"} for r in rw)
    assert rw[0]["length_ft"] >= rw[-1]["length_ft"]    # longest first
    first = rw[0]
    assert len(first["line"]) == 2 and dict(first["rows"])["Surface"] in {"asphalt", "concrete"}
    nv = st.navaids(37.3, -122.6, 38.0, -122.0)
    assert nv and all(n["frequency"] for n in nv)
    vor = [n for n in nv if n["type"].startswith("VOR")]
    if vor:
        assert vor[0]["frequency"].endswith("MHz")
    ndb = [n for n in nv if n["type"] == "NDB"]
    assert ndb and ndb[0]["frequency"].endswith("kHz")
    assert st.summary()["available"] is True


def test_frequency_text():
    assert airspace.frequency_text("VORTAC", 115800) == "115.80 MHz"
    assert airspace.frequency_text("NDB", 379) == "379 kHz"
    assert airspace.frequency_text("DME", None) == "not listed"


def test_class_airspace_parse_and_cache():
    doc = json.loads((DATA / "class_airspace_sample.json").read_text("utf-8"))
    items = airspace.parse_class_airspace(doc)
    b = [i for i in items if i["class"] == "B"]
    assert b and b[0]["top_ft"] == 10000 and b[0]["base_ft"] in (0.0, 1500.0)
    assert dict(b[0]["rows"])["Ceiling"] == "10,000 ft MSL"
    calls: list[str] = []

    async def fake(url: str) -> bytes:
        calls.append(url)
        return json.dumps(doc).encode()

    airspace.reset()
    ans = asyncio.run(airspace.class_airspace(37.0, -123.0, 38.5, -121.5, fetch=fake,
                                              now=1000.0))
    assert ans["count"] >= 2 and ans["error"] is None
    n = len(calls)
    asyncio.run(airspace.class_airspace(37.0, -123.0, 38.5, -121.5, fetch=fake, now=2000.0))
    assert len(calls) == n                        # tiles held for a day
    wide = asyncio.run(airspace.class_airspace(30, -125, 45, -100, fetch=fake, now=3000.0))
    assert wide["items"] == [] and "Zoom in" in wide["note"] and len(calls) == n
    airspace.reset()


def test_class_airspace_failure_is_a_sentence():
    async def down(url: str) -> bytes:
        raise ValueError("ArcGIS error")

    airspace.reset()
    ans = asyncio.run(airspace.class_airspace(37.0, -123.0, 38.0, -122.0, fetch=down))
    assert ans["items"] == [] and "did not answer" in ans["error"]


def test_routes(store):
    app = FastAPI()
    app.include_router(router)
    c = TestClient(app)
    r = c.get("/api/airspace/firs")
    assert r.status_code == 200 and len(r.json()["features"]) == 7
    r = c.get("/api/airspace/fir", params={"lat": 38.5, "lon": -98.5})
    assert r.json()["fir"]["id"] == "KZKC"
    q = {"south": 37.3, "west": -122.6, "north": 38.0, "east": -122.0}
    assert c.get("/api/airspace/runways", params=q).json()["count"] > 0
    assert c.get("/api/airspace/navaids", params=q).json()["count"] > 0


def test_missing_store_says_how_to_build(tmp_path, monkeypatch):
    monkeypatch.setenv("SDA_AIRSPACE_DIR", str(tmp_path / "none"))
    airspace.reset()
    app = FastAPI()
    app.include_router(router)
    c = TestClient(app)
    r = c.get("/api/airspace/firs")
    assert r.status_code == 404 and "python -m sda.airspace import" in r.json()["detail"]
    q = {"south": 37.3, "west": -122.6, "north": 38.0, "east": -122.0}
    body = c.get("/api/airspace/runways", params=q).json()
    assert body["items"] == [] and "python -m sda.airspace import" in body["error"]
    airspace.reset()


def test_default_dir_is_outside_the_repo(monkeypatch, tmp_path):
    monkeypatch.delenv("SDA_AIRSPACE_DIR", raising=False)
    monkeypatch.setenv("LOCALAPPDATA", str(tmp_path))
    assert airspace.airspace_dir() == tmp_path / "sda" / "airspace"
