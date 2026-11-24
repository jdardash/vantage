"""Backcountry vector layers (sda.backcountry, /api/backcountry/*).

Fixtures are trimmed live answers captured 2026-11-23: PAD-US 4.1 around
Leadville, Colorado (tests/data/arcgis_padus_leadville.json), NIFC fire history
near Malibu (arcgis_fire_history_malibu.json), avalanche.org's map layer
(avalanche_map_layer.json) and Waymarked Trails near Zermatt
(waymarked_zermatt.json). ``fetch_json`` is replaced by a fake that records every
request, so nothing here opens a connection.
"""

from __future__ import annotations

import asyncio
import json
from pathlib import Path
from typing import Any

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

from sda import backcountry, datalayers
from sda.routes.backcountry import router

DATA = Path(__file__).resolve().parent / "data"


def fixture(name: str) -> Any:
    return json.loads((DATA / name).read_text(encoding="utf-8"))


class FakeGet:
    """Stands in for backcountry.fetch_json: answers from a list or a function, keeps requests."""

    def __init__(self, answer: Any) -> None:
        self.answer = answer
        self.calls: list[tuple[str, dict[str, Any]]] = []

    async def __call__(self, url: str, params: Any) -> Any:
        self.calls.append((url, dict(params)))
        a = self.answer(url, dict(params)) if callable(self.answer) else self.answer
        if isinstance(a, Exception):
            raise a
        return json.loads(json.dumps(a))


@pytest.fixture(autouse=True)
def _fresh_cache():
    backcountry.clear_cache()
    yield
    backcountry.clear_cache()


def first_page(doc: dict[str, Any]):
    """ArcGIS behaviour for a one-page answer: the features at offset 0, none after."""

    def answer(url: str, params: dict[str, Any]) -> dict[str, Any]:
        return doc if int(params.get("resultOffset", 0)) == 0 else {"features": []}

    return answer


def install(monkeypatch: pytest.MonkeyPatch, answer: Any) -> FakeGet:
    fake = FakeGet(answer)
    monkeypatch.setattr(backcountry, "fetch_json", fake)
    return fake


@pytest.fixture
def client() -> TestClient:
    app = FastAPI()
    app.include_router(router)
    return TestClient(app)


def _pages(total: int):
    """A layer of ``total`` numbered features that pages like ArcGIS Online."""

    def answer(url: str, params: dict[str, Any]) -> dict[str, Any]:
        start = int(params["resultOffset"])
        n = int(params["resultRecordCount"])
        rows = [
            {"type": "Feature", "properties": {"OBJECTID": i}, "geometry": None}
            for i in range(start, min(total, start + n))
        ]
        page: dict[str, Any] = {"type": "FeatureCollection", "features": rows}
        if start + n < total:
            page["properties"] = {"exceededTransferLimit": True}
        return page

    return answer


# ------------------------------------------------------------------ query_arcgis


def test_arcgis_paging():
    fake = FakeGet(_pages(5))
    got = asyncio.run(
        backcountry.query_arcgis(
            "https://x.example/FeatureServer/0/query",
            (39.0, -106.5, 39.5, -106.0),
            ["OBJECTID", "Unit_Nm"],
            page_size=3,
            getter=fake,
        )
    )
    assert [f["properties"]["OBJECTID"] for f in got["features"]] == [0, 1, 2, 3, 4]
    assert got["truncated"] is False
    assert [c[1]["resultOffset"] for c in fake.calls] == [0, 3]
    first = fake.calls[0][1]
    assert first["f"] == "geojson" and first["outSR"] == 4326 and first["inSR"] == 4326
    assert first["geometry"] == "-106.5,39.0,-106.0,39.5"
    assert first["geometryType"] == "esriGeometryEnvelope"
    assert first["outFields"] == "OBJECTID,Unit_Nm" and first["orderByFields"] == "OBJECTID"

    # More features than max_records: stops there and says so.
    fake = FakeGet(_pages(50))
    got = asyncio.run(
        backcountry.query_arcgis(
            "https://x.example/q",
            (39.0, -106.5, 39.5, -106.0),
            ["OBJECTID"],
            max_records=7,
            page_size=3,
            getter=fake,
        )
    )
    assert len(got["features"]) == 7 and got["truncated"] is True
    assert [c[1]["resultOffset"] for c in fake.calls] == [0, 3, 6]
    assert fake.calls[-1][1]["resultRecordCount"] == 1

    # An ArcGIS error document is a sentence, not an empty layer.
    fake = FakeGet({"error": {"code": 400, "message": "Invalid query"}})
    with pytest.raises(backcountry.UpstreamError, match="refused the query \\(Invalid query\\)"):
        asyncio.run(
            backcountry.query_arcgis(
                "https://x.example/q", (39, -106.5, 39.5, -106), ["A"], getter=fake
            )
        )


def test_bbox_too_large(monkeypatch, client):
    fake = install(monkeypatch, {"features": []})
    with pytest.raises(backcountry.BoxTooLarge, match="^Zoom in"):
        asyncio.run(
            backcountry.query_arcgis("https://x.example/q", (38.0, -107.0, 40.5, -106.0), ["A"])
        )
    with pytest.raises(backcountry.BoxTooLarge):
        backcountry.check_box(38.0, -107.0, 39.0, -104.9)
    with pytest.raises(ValueError, match="Empty"):
        backcountry.check_box(39.0, -106.0, 38.0, -105.0)
    backcountry.check_box(38.0, -108.0, 40.0, -106.0)  # exactly 2 by 2 is fine
    assert fake.calls == []

    r = client.get(
        "/api/backcountry/land", params={"south": 37, "west": -108, "north": 40, "east": -105}
    )
    assert r.status_code == 400
    assert r.json()["detail"].startswith(
        "Zoom in to see public land: the view is 3.0 by 3.0 degrees"
    )
    r = client.get(
        "/api/backcountry/fires/history",
        params={"south": 34, "west": -119, "north": 34.1, "east": -116},
    )
    assert r.status_code == 400 and r.json()["detail"].startswith("Zoom in to see fire history")
    assert fake.calls == []


# ------------------------------------------------------------------ public land


def test_padus_fixture_fields(monkeypatch, client):
    raw = fixture("arcgis_padus_leadville.json")
    feats = [backcountry.land_feature(f) for f in raw["features"]]
    assert all(f is not None for f in feats)
    by_name = {f["properties"]["name"]: f["properties"] for f in feats if f}
    nf = by_name["San Isabel National Forest"]
    rows = dict(nf["rows"])
    assert nf["manager"] == "US Forest Service"
    assert rows["MANAGER"] == "US Forest Service (Federal)"
    assert rows["DESIGNATION"] == "National Forest"
    assert rows["PUBLIC ACCESS"] == "Open access"
    assert rows["GAP STATUS"].startswith("3, multiple use")
    assert rows["SOURCE"].startswith("USGS Gap Analysis Project, PAD-US")
    assert "acres" in rows["AREA"] and "sq km" in rows["AREA"]
    assert nf["colour"] == backcountry.LAND_COLOURS["USFS"][0]
    blm = by_name["Royal Gorge Field Office"]
    assert blm["manager"] == "Bureau of Land Management" and blm["colour_key"] == "BLM"
    state = by_name["Arkansas Headwaters"]
    assert state["designation"] == "State Park" and state["colour_key"] == "STAT"
    for f in feats:
        assert f and f["geometry"]["type"] in ("Polygon", "MultiPolygon")
        assert f["properties"]["id"].startswith("padus-")

    fake = install(monkeypatch, first_page(raw))
    r = client.get(
        "/api/backcountry/land",
        params={"south": 39.14, "west": -106.36, "north": 39.20, "east": -106.30},
    )
    assert r.status_code == 200
    j = r.json()
    assert j["count"] == len(raw["features"]) and j["credit"] == backcountry.LAND_CREDIT
    assert j["box"] == [39.1, -106.4, 39.2, -106.3]  # rounded outward to 0.05 degrees
    assert j["fetched"].endswith("Z") and "error" not in j
    params = fake.calls[0][1]
    assert params["where"] == "Category IN ('Fee','Easement')"
    assert params["orderByFields"] == "GIS_Acres DESC,OBJECTID"
    assert "Mang_Name" in params["outFields"] and "Des_Tp" in params["outFields"]
    assert params["maxAllowableOffset"] > 0
    # The same view again is the cache: no second request.
    client.get(
        "/api/backcountry/land",
        params={"south": 39.12, "west": -106.38, "north": 39.18, "east": -106.32},
    )
    assert len(fake.calls) == 2  # page one, then the empty page two
    assert [c[1]["resultOffset"] for c in fake.calls] == [0, 12]


def test_land_legend_matches_catalog():
    entry = datalayers.get_layer("public_land_us")
    assert entry is not None
    assert entry["legend"] == [[c, label] for c, label in backcountry.LAND_COLOURS.values()]


def test_failure_keeps_last_good_or_says_why(monkeypatch, client):
    fake = install(monkeypatch, backcountry.UpstreamError("services.arcgis.com answered HTTP 503"))
    r = client.get(
        "/api/backcountry/land",
        params={"south": 39.1, "west": -106.4, "north": 39.2, "east": -106.3},
    )
    assert r.status_code == 200
    j = r.json()
    assert (
        j["features"] == [] and j["error"] == "Not loaded: services.arcgis.com answered HTTP 503."
    )

    fake.answer = fixture("avalanche_map_layer.json")
    assert client.get("/api/backcountry/avalanche").json()["count"] == 3
    # Expire the cache entry, then fail: the last good answer comes back with its age.
    key = ("avy",)
    t, stamp, value = backcountry._cache[key]
    backcountry._cache[key] = (t - 3600, stamp, value)
    fake.answer = backcountry.UpstreamError("api.avalanche.org did not answer (ConnectTimeout)")
    j = client.get("/api/backcountry/avalanche").json()
    assert j["count"] == 3 and j["stale"] is True
    assert j["error"].startswith(
        "Showing the answer from 60 min ago: api.avalanche.org did not answer"
    )

    # A malformed answer is a sentence, never a 500.
    backcountry.clear_cache()
    fake.answer = {"features": "nope"}
    j = client.get("/api/backcountry/avalanche").json()
    assert j["features"] == [] and "avalanche.org sent no zone list" in j["error"]


# ------------------------------------------------------------------ fires


def test_fire_year_filter(monkeypatch, client):
    raw = fixture("arcgis_fire_history_malibu.json")
    years = sorted({f["properties"]["FIRE_YEAR_INT"] for f in raw["features"]})
    assert years[0] < 2010 and years[-1] > 2014  # the fixture spans the filter

    feats = backcountry.fire_history_features(raw["features"], 2010, 2014, 2026)
    assert feats and all(2010 <= f["properties"]["year"] <= 2014 for f in feats)
    assert {f["properties"]["name"] for f in feats} >= {"Murphy fire (2014)", "Mureau fire (2010)"}
    rows = dict(feats[0]["properties"]["rows"])
    assert rows["YEAR"] and rows["SOURCE"].startswith("NIFC Interagency Fire Perimeter History")
    assert backcountry.fire_age_colour(2026, 2026) == "#ff2a1a"
    assert backcountry.fire_age_colour(2022, 2026) == "#ff7a1a"
    assert backcountry.fire_age_colour(2016, 2026) == "#ffc21a"
    assert backcountry.fire_age_colour(2010, 2026) == "#b5651d"
    assert backcountry.fire_age_colour(1950, 2026) == "#6d4c41"

    assert backcountry.year_range(None, None, 2026) == (1900, 2026)
    assert backcountry.year_range(2014, 2010, 2026) == (2010, 2014)
    assert backcountry.year_range(1500, 3000, 2026) == (1900, 2026)

    fake = install(monkeypatch, first_page(raw))
    r = client.get(
        "/api/backcountry/fires/history",
        params={
            "south": 34.0,
            "west": -118.8,
            "north": 34.2,
            "east": -118.5,
            "year_from": 2014,
            "year_to": 2010,
        },
    )
    j = r.json()
    assert r.status_code == 200 and j["years"] == [2010, 2014]
    assert fake.calls[0][1]["where"] == "FIRE_YEAR_INT >= 2010 AND FIRE_YEAR_INT <= 2014"
    assert fake.calls[0][1]["orderByFields"].startswith("FIRE_YEAR_INT DESC")
    # Rows the server sent outside the range are dropped all the same.
    assert all(2010 <= f["properties"]["year"] <= 2014 for f in j["features"])
    # Another range is another cache entry.
    client.get(
        "/api/backcountry/fires/history",
        params={"south": 34.0, "west": -118.8, "north": 34.2, "east": -118.5, "year_from": 2000},
    )
    assert len(fake.calls) == 4


def test_current_fires(monkeypatch, client):
    ring = [[-120.0, 38.0], [-119.9, 38.0], [-119.9, 38.1], [-120.0, 38.0]]
    fake = install(
        monkeypatch,
        {
            "type": "FeatureCollection",
            "features": [
                {
                    "type": "Feature",
                    "geometry": {"type": "Polygon", "coordinates": [ring]},
                    "properties": {
                        "OBJECTID": 7,
                        "poly_IncidentName": "PINE CREEK",
                        "poly_GISAcres": 1234.5,
                        "attr_PercentContained": 40,
                        "attr_FireDiscoveryDateTime": 1763164800000,
                        "attr_IncidentTypeCategory": "WF",
                        "attr_POOState": "US-CA",
                    },
                },
                {"type": "Feature", "geometry": None, "properties": {"OBJECTID": 8}},
            ],
        },
    )
    j = client.get("/api/backcountry/fires/current").json()
    assert j["count"] == 1
    p = j["features"][0]["properties"]
    rows = dict(p["rows"])
    assert p["name"] == "Pine Creek fire"
    assert rows["CONTAINED"] == "40%" and rows["TYPE"] == "Wildfire" and rows["STATE"] == "CA"
    assert rows["DISCOVERED"] == "2025-11-15"
    assert fake.calls[0][0] == backcountry.FIRE_CURRENT_URL


# ------------------------------------------------------------------ avalanche


def test_avalanche_danger_colours(monkeypatch, client):
    assert backcountry.danger_colour(1) == ("#50b848", "1 Low")
    assert backcountry.danger_colour(2) == ("#fff200", "2 Moderate")
    assert backcountry.danger_colour(3) == ("#f7941e", "3 Considerable")
    assert backcountry.danger_colour(4) == ("#ed1c24", "4 High")
    assert backcountry.danger_colour(5) == ("#231f20", "5 Extreme")
    for none in (-1, 0, 6, None, "x"):
        assert backcountry.danger_colour(none) == backcountry.NO_RATING

    entry = datalayers.get_layer("avalanche_us")
    assert entry is not None
    assert entry["legend"] == [list(v) for v in backcountry.DANGER.values()] + [
        list(backcountry.NO_RATING)
    ]

    install(monkeypatch, fixture("avalanche_map_layer.json"))
    j = client.get("/api/backcountry/avalanche").json()
    by_level = {f["properties"]["danger_level"]: f["properties"] for f in j["features"]}
    assert set(by_level) == {None, 1, 2}
    moderate = by_level[2]
    rows = dict(moderate["rows"])
    assert moderate["colour"] == "#fff200" and rows["DANGER"] == "2 Moderate"
    assert rows["FORECAST"].startswith("https://") and moderate["link"] == rows["FORECAST"]
    assert "TRAVEL ADVICE" in rows and rows["SOURCE"].startswith("avalanche.org")
    assert by_level[None]["colour"] == "#8c8c8c"
    assert dict(by_level[None]["rows"])["DANGER"].startswith("No rating")


# ------------------------------------------------------------------ trails and topo


def test_trail_names_at_a_point(monkeypatch, client):
    fake = install(monkeypatch, fixture("waymarked_zermatt.json"))
    j = client.get(
        "/api/backcountry/trails", params={"kind": "hiking", "lat": 46.02, "lon": 7.75}
    ).json()
    assert j["text"].startswith(
        "Tour Monte Rosa (TMR, national); Swiss Tour Monte Rosa (27, regional)"
    )
    assert j["credit"].startswith("Waymarked Trails")
    url, params = fake.calls[0]
    assert url == "https://hiking.waymarkedtrails.org/api/v1/list/by_area"
    west, south, east, north = (float(v) for v in params["bbox"].split(","))
    x, y = backcountry.mercator(46.02, 7.75)
    assert west < x < east and south < y < north  # Mercator metres, as the API wants
    assert 800 < east - west < 1000  # 300 m each way, stretched by 1/cos(46 deg)
    client.get("/api/backcountry/trails", params={"kind": "hiking", "lat": 46.0201, "lon": 7.7501})
    assert len(fake.calls) == 1  # same rounded point, cached
    assert (
        client.get(
            "/api/backcountry/trails", params={"kind": "boats", "lat": 1, "lon": 1}
        ).status_code
        == 422
    )
    assert (
        backcountry.trails_text([], "slopes")
        == "No waymarked piste or winter route within about 300 m"
    )

    fake.answer = backcountry.UpstreamError("hiking.waymarkedtrails.org answered HTTP 502")
    j = client.get(
        "/api/backcountry/trails", params={"kind": "hiking", "lat": 10, "lon": 10}
    ).json()
    assert j["text"].startswith("route names did not load (Not loaded: hiking.waymarkedtrails.org")


def test_topo_coverage_boxes():
    def inside(layer_id: str, lat: float, lon: float) -> bool:
        e = datalayers.get_layer(layer_id)
        assert e is not None
        w, s, east, n = e["bounds"]
        return s <= lat <= n and w <= lon <= east

    zermatt, chamonix, denver, anchorage, honolulu, london = (
        (46.02, 7.75),
        (45.92, 6.87),
        (39.74, -104.99),
        (61.22, -149.9),
        (21.3, -157.86),
        (51.5, -0.12),
    )
    assert inside("topo_swisstopo", *zermatt) and not inside("topo_swisstopo", *denver)
    assert inside("topo_ign_france", *chamonix) and not inside("topo_ign_france", *london)
    for place in (denver, anchorage, honolulu):
        assert inside("topo_usgs", *place)
    assert not inside("topo_usgs", *zermatt)
    for layer_id in ("topo_opentopomap", "trails_hiking", "public_land_us"):
        e = datalayers.get_layer(layer_id)
        assert e is not None and "bounds" not in e  # world or US-wide: always listed
