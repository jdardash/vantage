"""Tests for the solar site check (sda.solar and GET /api/solar).

The Kano fixture is a real PVGIS 5.3 PVcalc answer for 1 kWp at 12.0 N 8.52 E,
tilt 30, aspect 0, loss 14, captured once with its ``meta`` block removed. The
sea fixture is PVGIS's real 400 answer for a point in the Pacific. PVGIS itself
is never asked: ``sda.solar.fetch_pvcalc`` is replaced by a fake.
"""

from __future__ import annotations

import asyncio
import json
from pathlib import Path
from typing import Any

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

from sda import solar
from sda.routes.solar import router
from sda.solar import azimuth_to_aspect, parse_pvcalc, peak_power_kw

DATA = Path(__file__).resolve().parent / "data"
KANO = {"lat": 12.0, "lon": 8.52, "area_m2": 50.0}


def fixture(name: str) -> Any:
    return json.loads((DATA / name).read_text(encoding="utf-8"))


class FakePVGIS:
    """Stands in for sda.solar.fetch_pvcalc and keeps every request's parameters."""

    def __init__(self, status: int, body: Any) -> None:
        self.status = status
        self.body = body
        self.calls: list[dict[str, str]] = []

    async def __call__(self, params: dict[str, str]) -> tuple[int, Any]:
        self.calls.append(dict(params))
        return self.status, self.body


@pytest.fixture
def fake(monkeypatch: pytest.MonkeyPatch) -> FakePVGIS:
    pv = FakePVGIS(200, fixture("pvgis_pvcalc_kano.json"))
    monkeypatch.setattr(solar, "fetch_pvcalc", pv)
    solar.clear_cache()
    return pv


@pytest.fixture
def client(fake: FakePVGIS) -> TestClient:
    app = FastAPI()
    app.include_router(router)
    return TestClient(app)


def test_parse_pvcalc_fixture():
    out = parse_pvcalc(fixture("pvgis_pvcalc_kano.json"))
    assert out["source"] == "PVGIS"
    assert out["yearly_kwh"] == pytest.approx(1713.06)
    assert len(out["monthly_kwh"]) == 12
    assert out["monthly_kwh"][0] == pytest.approx(175.33, abs=0.01)
    # The months add up to the year within PVGIS's rounding.
    assert sum(out["monthly_kwh"]) == pytest.approx(out["yearly_kwh"], rel=1e-3)
    assert out["radiation_db"] == "PVGIS-SARAH3" and out["years"] == "2005 to 2023"
    assert out["irradiation_kwh_m2"] > 2000


def test_parse_pvcalc_refuses_partial_answers():
    with pytest.raises(ValueError):
        parse_pvcalc({"outputs": {}})
    data = fixture("pvgis_pvcalc_kano.json")
    data["outputs"]["monthly"]["fixed"] = data["outputs"]["monthly"]["fixed"][:11]
    with pytest.raises(ValueError):
        parse_pvcalc(data)


def test_aspect_conversion():
    assert azimuth_to_aspect(180) == 0
    assert azimuth_to_aspect(90) == -90
    assert azimuth_to_aspect(270) == 90
    assert azimuth_to_aspect(0) == 180
    assert azimuth_to_aspect(200) == 20 and azimuth_to_aspect(135) == -45


def test_peak_power():
    assert peak_power_kw(50) == 7.0
    assert peak_power_kw(50, efficiency=0.1) == 3.5
    assert peak_power_kw(0) == 0.0 and peak_power_kw(-4) == 0.0


def test_solar_answer_scales_one_kwp(client, fake):
    r = client.get("/api/solar", params=KANO)
    assert r.status_code == 200
    body = r.json()
    assert body["peak_power_kw"] == 7.0 and body["panel_area_m2"] == 35.0
    assert body["yearly_kwh"] == pytest.approx(1713.06 * 7, abs=0.1)
    assert len(body["monthly_kwh"]) == 12
    assert body["source"] == "PVGIS" and "Joint Research Centre" in body["attribution"]
    # Northern roof with no azimuth faces south, which PVGIS calls aspect 0.
    assert body["azimuth_deg"] == 180 and body["aspect_deg"] == 0 and body["tilt_deg"] == 30
    call = fake.calls[0]
    assert call["peakpower"] == "1" and call["aspect"] == "0" and call["angle"] == "30"
    assert call["loss"] == "14" and "userhorizon" not in call


def test_southern_roof_faces_north(client, fake):
    r = client.get("/api/solar", params={"lat": -33.9, "lon": 18.4, "area_m2": 20})
    assert r.json()["azimuth_deg"] == 0 and fake.calls[0]["aspect"] == "180"


def test_tilt_and_azimuth_reach_pvgis(client, fake):
    client.get("/api/solar", params={**KANO, "tilt_deg": 15, "azimuth_deg": 90})
    assert fake.calls[0]["angle"] == "15" and fake.calls[0]["aspect"] == "-90"


def test_cached_per_cell_for_every_roof_size(client, fake):
    client.get("/api/solar", params=KANO)
    client.get("/api/solar", params={**KANO, "area_m2": 120, "lat": 12.0002})
    assert len(fake.calls) == 1


def test_shading_loss_scales_output(client, fake):
    full = client.get("/api/solar", params=KANO).json()
    shaded = client.get("/api/solar", params={**KANO, "shading_loss_pct": 25}).json()
    assert shaded["yearly_kwh"] == pytest.approx(full["yearly_kwh"] * 0.75, abs=0.2)
    assert shaded["shading_loss_pct"] == 25 and len(fake.calls) == 1


def test_horizon_profile_goes_to_pvgis(fake):
    out = asyncio.run(solar.estimate(12.0, 8.52, 50, horizon_deg=[0, 10, 20, 95]))
    assert fake.calls[0]["usehorizon"] == "1"
    assert fake.calls[0]["userhorizon"] == "0.0,10.0,20.0,90.0"
    assert out["horizon"] == "user"


def test_no_data_sentence(client, fake):
    fake.status, fake.body = 400, fixture("pvgis_pvcalc_sea.json")
    r = client.get("/api/solar", params={"lat": 0.0, "lon": -140.0, "area_m2": 50})
    assert r.status_code == 404
    detail = r.json()["detail"]
    assert detail.startswith("PVGIS has no data here")
    assert "Location over the sea" in detail and detail.endswith(".")


@pytest.mark.parametrize(
    ("status", "body", "start"),
    [(429, None, "PVGIS is busy"), (0, None, "PVGIS did not answer"),
     (502, None, "PVGIS did not answer"), (200, {"outputs": {}}, "PVGIS did not answer")],
)
def test_upstream_failure_is_a_sentence(client, fake, status, body, start):
    fake.status, fake.body = status, body
    r = client.get("/api/solar", params=KANO)
    assert r.status_code == 503 and r.json()["detail"].startswith(start)
    # A failure is not cached: the next request asks again.
    fake.status, fake.body = 200, fixture("pvgis_pvcalc_kano.json")
    assert client.get("/api/solar", params=KANO).status_code == 200
    assert len(fake.calls) == 2


def test_bad_inputs_are_refused(client, fake):
    assert client.get("/api/solar", params={**KANO, "area_m2": 0}).status_code == 422
    assert client.get("/api/solar", params={**KANO, "tilt_deg": 91}).status_code == 422
    assert client.get("/api/solar", params={**KANO, "lat": 91}).status_code == 422
    assert fake.calls == []


def test_route_is_registered_on_the_app(fake):
    from sda.api import app

    r = TestClient(app).get("/api/solar", params=KANO)
    assert r.status_code == 200 and r.json()["source"] == "PVGIS"
