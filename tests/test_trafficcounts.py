"""Official traffic counts (sda.trafficcounts, GET /api/traffic-counts).

The fixtures under tests/data/trafficcounts/ are real ArcGIS answers captured once on
2026-11-24 with trafficcounts.query_params over a small box in each state (downtown
Los Angeles, Austin, Seattle, Raleigh, Orlando, Salt Lake City, Charleston WV),
trimmed to four features each, plus the Caltrans item summary that names its year.
The network is replaced by a fake that records what it was asked.
"""

from __future__ import annotations

import json
import re
from pathlib import Path
from typing import Any

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

from sda import trafficcounts as tc
from sda.routes.trafficcounts import router

DATA = Path(__file__).resolve().parent / "data" / "trafficcounts"
SVC = {s.key: s for s in tc.SERVICES}


def load(name: str) -> Any:
    return json.loads((DATA / name).read_text(encoding="utf-8"))


class FakeArcGIS:
    """Answers each layer query with its state's fixture and the item lookup with the summary."""

    def __init__(self, fail: dict[str, str] | None = None) -> None:
        self.fail = fail or {}
        self.calls: list[tuple[str, dict[str, str]]] = []

    async def __call__(self, url: str, params: dict[str, str]) -> tuple[Any, str | None]:
        self.calls.append((url, dict(params)))
        if "/sharing/rest/content/items/" in url:
            if "item" in self.fail:
                return None, self.fail["item"]
            return load("caltrans_item.json"), None
        svc = next(s for s in tc.SERVICES if url == s.url + "/query")
        if svc.key in self.fail:
            return None, self.fail[svc.key]
        return load(svc.key.replace("us-", "") + ".json"), None


@pytest.fixture
def fake(monkeypatch: pytest.MonkeyPatch) -> FakeArcGIS:
    f = FakeArcGIS()
    monkeypatch.setattr(tc, "fetch_json", f)
    tc.clear_cache()
    return f


@pytest.fixture
def client(fake: FakeArcGIS) -> TestClient:
    app = FastAPI()
    app.include_router(router)
    return TestClient(app)


# ---------------------------------------------------------------- registry


def test_registry_entries_complete():
    assert len(tc.SERVICES) >= 5
    keys = [s.key for s in tc.SERVICES]
    assert len(set(keys)) == len(keys)
    for s in tc.SERVICES:
        assert re.fullmatch(r"us-[a-z]{2}", s.key)
        assert s.region and s.agency and s.licence and s.credit
        assert s.url.startswith("https://") and re.search(
            r"/(FeatureServer|MapServer)/\d+$", s.url
        )
        assert s.page.startswith("https://www.arcgis.com/home/item.html?id=")
        assert s.geometry in ("point", "line")
        w, so, e, n = s.bbox
        assert -180 <= w < e <= 180 and -90 <= so < n <= 90
        # Every entry can say what year a count is from.
        assert s.year_field or s.year_columns or s.year_item or s.fixed_year
        assert s.year_columns or s.count_fields
        if s.year_item:
            assert s.fixed_year, "a dataset-year entry needs a fallback year"
        assert s.credit.startswith("Traffic counts: ") and s.agency in s.credit
        assert (DATA / (s.key.replace("us-", "") + ".json")).exists()


def test_registry_route(client: TestClient):
    r = client.get("/api/traffic-counts/sources")
    assert r.status_code == 200
    rows = r.json()["sources"]
    assert [x["key"] for x in rows] == [s.key for s in tc.SERVICES]
    assert all(x["licence"] and x["credit"] and x["page"] for x in rows)
    ca = next(x for x in rows if x["key"] == "us-ca")
    assert ca["year_from"] == "the published dataset"
    assert next(x for x in rows if x["key"] == "us-tx")["year_from"] == "each count"


# ---------------------------------------------------------------- parsing


@pytest.mark.parametrize("key", [s.key for s in tc.SERVICES])
def test_parse_fixture_gives_counts_with_year(key: str):
    svc = SVC[key]
    rows = tc.parse_counts(svc, load(key.replace("us-", "") + ".json"), 2024)
    assert rows, key
    w, s, e, n = svc.bbox
    for r in rows:
        assert set(r) == {
            "id",
            "lat",
            "lon",
            "aadt",
            "year",
            "year_basis",
            "road",
            "place",
            "agency",
            "region",
            "extra",
        }
        assert isinstance(r["aadt"], int) and r["aadt"] > 0
        assert isinstance(r["year"], int) and 2000 <= r["year"] <= 2030
        assert r["year_basis"] in ("count", "dataset")
        assert s <= r["lat"] <= n and w <= r["lon"] <= e
        assert r["id"].startswith(key + "/") and r["agency"] == svc.agency


def test_parse_caltrans_uses_dataset_year_and_ahead_count():
    rows = tc.parse_counts(SVC["us-ca"], load("ca.json"), 2024)
    first = rows[0]
    assert first["year"] == 2024 and first["year_basis"] == "dataset"
    extra = dict(map(tuple, first["extra"]))
    assert first["aadt"] == int(extra["AHEAD AADT"])
    assert "BACK AADT" in extra and first["road"] and first["place"]


def test_parse_per_count_year_field():
    rows = tc.parse_counts(SVC["us-tx"], load("tx.json"))
    raw = load("tx.json")["features"][0]["attributes"]
    assert rows[0]["year"] == int(raw["AADT_RPT_YEAR"]) and rows[0]["year_basis"] == "count"
    assert rows[0]["aadt"] == int(raw["AADT_RPT_QTY"])


def test_latest_year_column_wins():
    attrs = {
        "AADT_2022": 900,
        "AADT_2024": None,
        "AADT_2023": "1,200",
        "AADT_2021": 0,
        "Route": "I-40",
    }
    assert tc.latest_year_column(attrs, r"^AADT_(\d{4})$") == (2023, 1200)
    assert tc.latest_year_column({"AADT_2024": None}, r"^AADT_(\d{4})$") is None


def test_parse_line_layer_takes_middle_vertex():
    data = {
        "features": [
            {
                "attributes": {"FID": 7, "AADT": 15000, "YEAR_": "2025", "ROADWAY": "75008042"},
                "geometry": {"paths": [[[-81.40, 28.50], [-81.39, 28.51], [-81.38, 28.52]]]},
            }
        ]
    }
    rows = tc.parse_counts(SVC["us-fl"], data)
    assert rows == [
        {
            "id": "us-fl/7",
            "lat": 28.51,
            "lon": -81.39,
            "aadt": 15000,
            "year": 2025,
            "year_basis": "count",
            "road": "75008042",
            "place": "",
            "agency": "FDOT",
            "region": "Florida",
            "extra": [],
        }
    ]


def test_parse_skips_bad_features():
    data = {
        "features": [
            {
                "attributes": {"AADT": 0, "ReportingYear": 2025},
                "geometry": {"x": -122.3, "y": 47.6},
            },
            {
                "attributes": {"AADT": "n/a", "ReportingYear": 2025},
                "geometry": {"x": -122.3, "y": 47.6},
            },
            {"attributes": {"AADT": 500, "ReportingYear": 2025}, "geometry": None},
            {
                "attributes": {"AADT": 500, "ReportingYear": 2025},
                "geometry": {"x": "nan", "y": 47.6},
            },
            "junk",
            {
                "attributes": {"AADT": 500, "ReportingYear": None},
                "geometry": {"x": -122.3, "y": 47.6},
            },
        ]
    }
    rows = tc.parse_counts(SVC["us-wa"], data)
    assert len(rows) == 1
    # No year on the count and none for the dataset: said, never invented.
    assert rows[0]["year"] is None and rows[0]["year_basis"] == "unknown"
    assert tc.parse_counts(SVC["us-wa"], {"error": {"code": 400}}) == []


def test_year_from_publisher_summary():
    assert tc.year_from_text(load("caltrans_item.json")["snippet"]) == 2024
    assert tc.year_from_text("no year here") is None and tc.year_from_text(None) is None


# ---------------------------------------------------------------- route


def test_counts_in_los_angeles(client: TestClient, fake: FakeArcGIS):
    r = client.get(
        "/api/traffic-counts",
        params={"south": 34.03, "west": -118.30, "north": 34.07, "east": -118.22},
    )
    assert r.status_code == 200
    body = r.json()
    assert body["count"] == len(body["counts"]) > 0
    assert all(c["year"] == 2024 and c["agency"] == "Caltrans" for c in body["counts"])
    assert body["sources"][0]["credit"] == SVC["us-ca"].credit
    assert body["meaning"].startswith("Annual average daily traffic")
    urls = [u for u, _ in fake.calls]
    assert urls[0] == SVC["us-ca"].url + "/query" and "/sharing/rest/content/items/" in urls[1]
    q = fake.calls[0][1]
    assert (
        q["inSR"] == q["outSR"] == "4326"
        and q["geometry"] == "-118.30000,34.03000,-118.22000,34.07000"
    )
    # Cached: the same box asks nothing new.
    client.get(
        "/api/traffic-counts",
        params={"south": 34.03, "west": -118.30, "north": 34.07, "east": -118.22},
    )
    assert len(fake.calls) == 2


def test_dataset_year_falls_back_when_item_fails(monkeypatch: pytest.MonkeyPatch):
    f = FakeArcGIS(fail={"item": "http"})
    monkeypatch.setattr(tc, "fetch_json", f)
    tc.clear_cache()
    client = TestClient(_app())
    body = client.get(
        "/api/traffic-counts",
        params={"south": 34.03, "west": -118.30, "north": 34.07, "east": -118.22},
    ).json()
    assert body["counts"] and all(c["year"] == SVC["us-ca"].fixed_year for c in body["counts"])


def _app() -> FastAPI:
    app = FastAPI()
    app.include_router(router)
    return app


def test_too_big_box(client: TestClient, fake: FakeArcGIS):
    r = client.get(
        "/api/traffic-counts",
        params={"south": 34.0, "west": -119.0, "north": 34.5, "east": -117.5},
    )
    assert r.status_code == 400 and r.json()["detail"] == "Zoom in to see traffic counts"
    assert fake.calls == []


def test_out_of_coverage_is_a_sentence(client: TestClient, fake: FakeArcGIS):
    r = client.get(
        "/api/traffic-counts", params={"south": 11.9, "west": 8.4, "north": 12.1, "east": 8.6}
    )
    assert r.status_code == 200
    body = r.json()
    assert body["error"] == "No free official traffic counts here" and body["counts"] == []
    assert "California" in body["notes"][0] and "TomTom" in body["notes"][0]
    assert fake.calls == []


def test_failed_state_says_so_and_keeps_others(monkeypatch: pytest.MonkeyPatch):
    f = FakeArcGIS(fail={"us-ut": "status:503"})
    monkeypatch.setattr(tc, "fetch_json", f)
    tc.clear_cache()
    client = TestClient(_app())
    # A box on the Utah side of the Utah-Arizona-Nevada corner touches nothing else.
    body = client.get(
        "/api/traffic-counts",
        params={"south": 40.74, "west": -111.91, "north": 40.78, "east": -111.87},
    ).json()
    assert body["counts"] == [] and body["notes"] == [
        "UDOT refused the traffic count request (HTTP 503)."
    ]
    f2 = FakeArcGIS(fail={"us-wv": "http"})
    monkeypatch.setattr(tc, "fetch_json", f2)
    body = client.get(
        "/api/traffic-counts",
        params={"south": 38.33, "west": -81.66, "north": 38.37, "east": -81.60},
    ).json()
    assert "WVDOT traffic counts did not load" in body["notes"][0]


def test_box_on_a_border_asks_both_states():
    hits = tc.services_for(36.4, -82.0, 36.7, -81.5)  # North Carolina only
    assert [s.key for s in hits] == ["us-nc"]
    both = tc.services_for(41.9, -114.5, 42.1, -113.9)  # California's box meets Utah's
    assert {s.key for s in both} == {"us-ca", "us-ut"}
    assert tc.services_for(10, 170, 11, -170) == []  # across the antimeridian, no coverage


def test_empty_box(client: TestClient):
    r = client.get(
        "/api/traffic-counts",
        params={"south": 34.07, "west": -118.30, "north": 34.03, "east": -118.22},
    )
    assert r.status_code == 400
