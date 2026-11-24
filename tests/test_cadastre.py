"""Tests for open parcels and zoning (sda.cadastre, routes/cadastre.py).

The fixtures under tests/data/cadastre are real answers captured on 2026-11-23,
trimmed to one or two features: an ArcGIS GeoJSON query (NSW lots, Tasmania,
Colorado, NYC zoning), GeoServer WFS (Victoria, ParcelMap BC), OGC API Features
(PDOK) and IGN API Carto (French cadastre and PLU zones). Every call to a
service goes through a fake fetch_json here; nothing touches the network.
"""

from __future__ import annotations

import json
import re
from pathlib import Path
from typing import Any

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

from sda import cadastre, hostthrottle
from sda.cadastre import (
    KINDS,
    NO_DATA,
    PROTOCOLS,
    REGISTRY,
    WITHHELD_NOTE,
    Service,
    attributes,
    box_request,
    contains,
    display_value,
    parse_features,
    point_request,
    service,
    services_at,
    services_in,
)
from sda.routes.cadastre import router

DATA = Path(__file__).resolve().parent / "data" / "cadastre"

# Where each fixture was captured (lat, lon).
AT = {
    "au-nsw-lots": (-33.8678, 151.2095),
    "au-vic-parcels": (-37.8136, 144.9631),
    "au-tas-parcels": (-42.8821, 147.3272),
    "ca-bc-parcels": (49.28365, -123.1195),
    "fr-cadastre": (48.8566, 2.3522),
    "fr-gpu-zoning": (45.7640, 4.8357),
    "nl-brk-parcels": (52.3731, 4.8922),
    "us-co-parcels": (39.7370, -104.9888),
    "us-nyc-zoning": (40.7580, -73.9855),
}
EMPTY: dict[str, Any] = {"type": "FeatureCollection", "features": []}


def load(sid: str) -> Any:
    return json.loads((DATA / f"{sid}.json").read_text(encoding="utf-8"))


def parsed(sid: str) -> list[dict[str, Any]]:
    svc = service(sid)
    assert svc is not None
    return parse_features(svc, load(sid))


class FakeFetch:
    """Stands in for cadastre.fetch_json: answers by service id, keeps every call."""

    def __init__(self) -> None:
        self.answers: dict[str, tuple[Any, int]] = {}
        self.calls: list[tuple[str, str, dict[str, Any]]] = []

    def answer(self, sid: str, data: Any, status: int = 200) -> None:
        self.answers[sid] = (data, status)

    async def __call__(self, svc: Service, url: str,
                       params: dict[str, Any]) -> tuple[Any, int]:
        self.calls.append((svc.id, url, params))
        return self.answers.get(svc.id, (EMPTY, 200))


@pytest.fixture
def fake(monkeypatch: pytest.MonkeyPatch) -> FakeFetch:
    f = FakeFetch()
    monkeypatch.setattr(cadastre, "fetch_json", f)
    monkeypatch.delenv("LINZ_API_KEY", raising=False)
    cadastre.clear_cache()
    hostthrottle.reset()
    return f


@pytest.fixture
def client(fake: FakeFetch) -> TestClient:
    app = FastAPI()
    app.include_router(router)
    return TestClient(app)


# ---------------------------------------------------------------- registry


def test_registry_entries_complete():
    ids = [s.id for s in REGISTRY]
    assert len(ids) == len(set(ids))
    assert len(REGISTRY) >= 30
    for s in REGISTRY:
        assert s.name and s.region and s.licence and s.credit, s.id
        assert s.kind in KINDS and s.protocol in PROTOCOLS, s.id
        assert s.url.startswith("https://") and s.terms_url.startswith("https://"), s.id
        assert s.titles, s.id
        assert s.host, s.id
        if s.protocol == "wfs":
            assert s.layer, s.id
        assert s.bboxes, s.id
        for w, so, e, n in s.bboxes:
            assert -180 <= w < e <= 180 and -90 <= so < n <= 90, s.id
        for text in (s.name, s.region, s.licence, s.credit):
            assert "\u2014" not in text and text.isascii(), s.id
    keyed = [s for s in REGISTRY if s.key_env]
    assert [s.id for s in keyed] == ["nz-linz-parcels"]
    assert keyed[0].key_env == "LINZ_API_KEY" and "{key}" in keyed[0].url
    kinds = {s.kind for s in REGISTRY}
    assert kinds == {"parcel", "zoning"}


def test_bbox_lookup():
    def ids(lat: float, lon: float, kind: str | None = None) -> set[str]:
        return {s.id for s in services_at(lat, lon, kind)}

    assert ids(-33.8688, 151.2093) == {"au-nsw-lots", "au-nsw-zoning"}
    assert ids(-33.8688, 151.2093, "zoning") == {"au-nsw-zoning"}
    assert ids(48.8566, 2.3522) == {"fr-cadastre", "fr-gpu-zoning"}
    assert "fr-cadastre" in ids(-21.115, 55.536)  # Reunion
    assert ids(52.3731, 4.8922) == {"nl-brk-parcels"}
    assert ids(-36.8485, 174.7633) == {"nz-linz-parcels"}
    assert {"us-nyc-pluto", "us-nyc-zoning", "us-ny-parcels"} <= ids(40.7580, -73.9855)
    assert ids(12.0, 8.5167) == set()  # Kano
    assert ids(0.0, -30.0) == set()  # mid-Atlantic
    # A box on the NSW and Victoria border overlaps both states' services.
    border = {s.id for s in services_in(-36.10, 146.90, -36.00, 147.00)}
    assert {"au-nsw-lots", "au-vic-parcels"} <= border


def test_requests_per_protocol():
    nsw = service("au-nsw-lots")
    assert nsw is not None
    url, p = point_request(nsw, -33.8678, 151.2095)
    assert url.endswith("/MapServer/9/query")
    assert p["geometry"] == "151.2095000,-33.8678000" and p["inSR"] == 4326
    assert p["outSR"] == 4326 and p["f"] == "geojson" and p["outFields"] == "*"
    url, p = box_request(nsw, -33.87, 151.20, -33.86, 151.21)
    assert p["geometryType"] == "esriGeometryEnvelope" and p["resultRecordCount"] == 300
    assert float(p["maxAllowableOffset"]) == pytest.approx(0.00001)

    vic = service("au-vic-parcels")
    assert vic is not None
    url, p = point_request(vic, -37.8136, 144.9631)
    assert p["version"] == "1.0.0" and p["typeName"] == "open-data-platform:v_parcel_mp"
    assert p["bbox"].endswith(",EPSG:4326") and p["srsName"] == "EPSG:4326"
    w, s, e, n = (float(x) for x in p["bbox"].split(",")[:4])
    assert w < 144.9631 < e and s < -37.8136 < n

    linz = service("nz-linz-parcels")
    assert linz is not None
    url, _ = box_request(linz, -36.85, 174.76, -36.84, 174.77, key="abc")
    assert url == "https://data.linz.govt.nz/services;key=abc/wfs"

    fr = service("fr-cadastre")
    assert fr is not None
    _, p = point_request(fr, 48.8566, 2.3522)
    assert json.loads(p["geom"]) == {"type": "Point", "coordinates": [2.3522, 48.8566]}
    _, p = box_request(fr, 48.85, 2.35, 48.86, 2.36)
    assert json.loads(p["geom"])["type"] == "Polygon"

    nl = service("nl-brk-parcels")
    assert nl is not None
    _, p = box_request(nl, 52.37, 4.89, 52.38, 4.90)
    assert p["f"] == "json" and p["bbox"] == "4.8900000,52.3700000,4.9000000,52.3800000"


# ---------------------------------------------------------------- parsing


def test_parse_arcgis_fixture():
    rows = parsed("au-nsw-lots")
    assert len(rows) == 1
    f = rows[0]
    assert re.fullmatch(r"Lot \S+ DP\d+", f["title"])
    assert f["kind"] == "parcel" and f["source"] == "NSW Cadastre lots"
    assert f["credit"].startswith("Spatial Services NSW") and f["licence"] == "CC BY 4.0"
    names = [k for k, _ in f["attributes"]]
    assert "objectid" not in names and "shape_Area" not in names and "planlabel" in names
    dates = dict(f["attributes"])
    assert re.fullmatch(r"\d{4}-\d{2}-\d{2}", dates["createdate"])
    ring = f["polygons"][0][0]
    assert ring[0] == ring[-1] and len(ring) >= 4
    assert contains(f["polygons"], *AT["au-nsw-lots"])


@pytest.mark.parametrize("sid,title", [
    ("au-vic-parcels", "PC366537"),
    ("au-tas-parcels", "49-51 MURRAY ST HOBART TAS 7000"),
    ("fr-cadastre", "Paris section AE parcelle 0003"),
    ("fr-gpu-zoning", "UCe1b (U)"),
    ("nl-brk-parcels", "Amsterdam F 6685"),
    ("us-nyc-zoning", "C6-7T"),
])
def test_parse_each_protocol(sid: str, title: str):
    rows = parsed(sid)
    lat, lon = AT[sid]
    inside = [f for f in rows if contains(f["polygons"], lat, lon)]
    assert [f["title"] for f in inside] == [title]
    assert inside[0]["attributes"]
    svc = service(sid)
    assert svc is not None
    assert inside[0]["kind"] == svc.kind


def test_box_answer_filtered_to_the_point():
    rows = parsed("ca-bc-parcels")
    assert len(rows) == 2
    lat, lon = AT["ca-bc-parcels"]
    inside = [f for f in rows if contains(f["polygons"], lat, lon)]
    assert len(inside) == 1 and inside[0]["title"].startswith("PID ")
    # An owner *type* says nothing about a person and stays.
    assert dict(inside[0]["attributes"]).get("OWNER_TYPE") == "Private"


def test_owner_fields_withheld():
    raw = load("us-co-parcels")["features"][0]["properties"]
    # The owner's name and mailing street (city and state names are shared with
    # the parcel's own address, so they prove nothing either way).
    owner_values = {str(raw[k]) for k in ("owner", "ownerAdd") if raw.get(k)}
    assert "CITY & COUNTY OF DENVER" in owner_values
    f = parsed("us-co-parcels")[0]
    assert f["withheld"] >= 2
    for k, _ in f["attributes"]:
        assert not re.search(r"owner|^own", k, re.IGNORECASE), k
    shown = {v for _, v in f["attributes"]} | {f["title"]}
    assert not (owner_values & shown)
    nj = service("us-nj-parcels")
    assert nj is not None
    rows, withheld = attributes(nj, {"PROP_LOC": "1 MAIN ST", "OWNER_NAME": "A PERSON",
                                     "ST_ADDRESS": "PO BOX 1", "ZIP5": "08625"})
    assert rows == [["PROP_LOC", "1 MAIN ST"]] and withheld == 3


def test_display_values():
    assert display_value("createdate", 750902400000) == "1993-10-18"
    assert display_value("plan_date", -315619200000) == "1960-01-01"
    assert display_value("plannumber", 57459) == "57459"
    assert display_value("area", 548.34612) == "548.3461"
    assert display_value("flag", True) == "yes"
    assert display_value("x", "  ") is None and display_value("x", None) is None
    assert display_value("x", float("nan")) is None
    long = display_value("legal", "A" * 400)
    assert long is not None and len(long) == 300 and long.endswith("...")


def test_contains_respects_holes():
    outer = [[0.0, 0.0], [10.0, 0.0], [10.0, 10.0], [0.0, 10.0], [0.0, 0.0]]
    hole = [[4.0, 4.0], [6.0, 4.0], [6.0, 6.0], [4.0, 6.0], [4.0, 4.0]]
    assert contains([[outer, hole]], 2.0, 2.0)
    assert not contains([[outer, hole]], 5.0, 5.0)
    assert not contains([[outer]], 11.0, 5.0)


# ---------------------------------------------------------------- routes


def test_out_of_coverage_sentence(client: TestClient, fake: FakeFetch):
    r = client.get("/api/cadastre/at", params={"lat": 12.0, "lon": 8.5167})
    assert r.status_code == 200
    d = r.json()
    assert d["message"] == NO_DATA == "No open parcel data here"
    assert d["covered"] is False and d["parcels"] == [] and d["zoning"] == []
    assert fake.calls == []
    v = client.get("/api/cadastre/view",
                   params={"south": 11.995, "west": 8.51, "north": 12.0, "east": 8.515})
    assert v.status_code == 200 and v.json()["message"] == NO_DATA


def test_click_returns_attributes_as_published(client: TestClient, fake: FakeFetch):
    fake.answer("au-nsw-lots", load("au-nsw-lots"))
    lat, lon = AT["au-nsw-lots"]
    d = client.get("/api/cadastre/at", params={"lat": lat, "lon": lon}).json()
    assert d["covered"] is True and d["message"] is None
    assert len(d["parcels"]) == 1 and d["zoning"] == []
    p = d["parcels"][0]
    assert p["title"].startswith("Lot ") and dict(p["attributes"])["planlabel"].startswith("DP")
    assert {s["id"] for s in d["sources"]} == {"au-nsw-lots", "au-nsw-zoning"}
    assert all(s["licence"] and s["credit"] for s in d["sources"])
    assert sorted(c[0] for c in fake.calls) == ["au-nsw-lots", "au-nsw-zoning"]
    # Answers are cached: the same click asks nobody again.
    client.get("/api/cadastre/at", params={"lat": lat, "lon": lon})
    assert len(fake.calls) == 2


def test_withheld_note_on_the_card(client: TestClient, fake: FakeFetch):
    fake.answer("us-co-parcels", load("us-co-parcels"))
    lat, lon = AT["us-co-parcels"]
    d = client.get("/api/cadastre/at", params={"lat": lat, "lon": lon}).json()
    assert d["parcels"][0]["withheld"] > 0
    assert WITHHELD_NOTE in d["notes"]


def test_no_parcel_at_this_spot(client: TestClient, fake: FakeFetch):
    d = client.get("/api/cadastre/at", params={"lat": 52.3731, "lon": 4.8922}).json()
    assert d["covered"] is True and d["parcels"] == []
    assert d["message"].startswith("No parcel at this spot in Kadaster")


def test_rate_limited_is_a_sentence(client: TestClient, fake: FakeFetch):
    fake.answer("nl-brk-parcels", None, 429)
    d = client.get("/api/cadastre/at", params={"lat": 52.3731, "lon": 4.8922}).json()
    assert d["message"] == ("Kadaster BRK Kadastrale Kaart (PDOK) asked the app to slow "
                            "down (HTTP 429); try again in a minute.")
    fake.answer("nl-brk-parcels", None, 0)
    cadastre.clear_cache()
    d = client.get("/api/cadastre/at", params={"lat": 52.3732, "lon": 4.8922}).json()
    assert "did not answer" in d["message"]


def test_linz_needs_its_free_key(client: TestClient, fake: FakeFetch,
                                 monkeypatch: pytest.MonkeyPatch):
    d = client.get("/api/cadastre/at", params={"lat": -36.8485, "lon": 174.7633}).json()
    assert fake.calls == []
    assert "LINZ_API_KEY" in d["message"] and "no card" in d["message"]
    src = client.get("/api/cadastre/sources").json()
    linz = [s for s in src["sources"] if s["id"] == "nz-linz-parcels"][0]
    assert linz["available"] is False and linz["needs_key"] == "LINZ_API_KEY"

    monkeypatch.setenv("LINZ_API_KEY", "secret-key-123")
    r = client.get("/api/cadastre/at", params={"lat": -36.8485, "lon": 174.7633})
    assert fake.calls and fake.calls[0][1] == "https://data.linz.govt.nz/services;key=secret-key-123/wfs"
    assert "secret-key-123" not in r.text
    src = client.get("/api/cadastre/sources")
    assert "secret-key-123" not in src.text
    fake.answer("nz-linz-parcels", None, 401)
    cadastre.clear_cache()
    d = client.get("/api/cadastre/at", params={"lat": -36.8486, "lon": 174.7633}).json()
    assert d["message"] == "LINZ NZ Primary Parcels refused the key in LINZ_API_KEY; check it."


def test_sources_route(client: TestClient):
    d = client.get("/api/cadastre/sources").json()
    assert len(d["sources"]) == len(REGISTRY)
    assert d["no_data"] == NO_DATA
    assert {x["name"] for x in d["dropped"]} >= {"Tennessee statewide parcels (tnmap.tn.gov)"}
    for s in d["sources"]:
        assert s["bboxes"] and s["licence"] and s["credit"] and s["terms_url"]


def test_view_draws_lines(client: TestClient, fake: FakeFetch):
    fake.answer("au-nsw-lots", load("au-nsw-lots"))
    d = client.get("/api/cadastre/view", params={
        "south": -33.870, "west": 151.205, "north": -33.865, "east": 151.212}).json()
    assert d["kind"] == "parcel" and len(d["features"]) == 1
    assert [c[0] for c in fake.calls] == ["au-nsw-lots"]
    z = client.get("/api/cadastre/view", params={
        "south": -33.870, "west": 151.205, "north": -33.865, "east": 151.212,
        "kind": "zoning"}).json()
    assert z["kind"] == "zoning" and [c[0] for c in fake.calls][-1] == "au-nsw-zoning"


def test_bbox_too_large(client: TestClient, fake: FakeFetch):
    r = client.get("/api/cadastre/view",
                   params={"south": -33.9, "west": 151.1, "north": -33.8, "east": 151.2})
    assert r.status_code == 400 and r.json()["detail"] == "Zoom in to see parcel lines"
    r = client.get("/api/cadastre/view",
                   params={"south": -33.8, "west": 151.2, "north": -33.9, "east": 151.21})
    assert r.status_code == 400
    assert fake.calls == []


def test_click_only_service_says_so(client: TestClient, fake: FakeFetch):
    d = client.get("/api/cadastre/view", params={
        "south": 30.437, "west": -84.283, "north": 30.440, "east": -84.280}).json()
    assert "Florida statewide cadastral answers clicks only; its lines are not drawn." \
        in d["notes"]
    assert fake.calls == []


def test_bbox_across_antimeridian(fake: FakeFetch, monkeypatch: pytest.MonkeyPatch):
    import asyncio

    both = Service(id="t-fiji", name="Test", region="Fiji", kind="parcel", protocol="ogcapi",
                   url="https://example.org/items", bboxes=((177.0, -19.0, 180.0, -16.0),
                                                            (-180.0, -19.0, -178.0, -16.0)),
                   licence="CC BY 4.0", credit="Test", terms_url="https://example.org/",
                   titles=("{name}",))
    monkeypatch.setattr(cadastre, "REGISTRY", (both,))
    d = asyncio.run(cadastre.features_in(-17.01, 179.995, -17.0, -179.995))
    assert d["covered"] is True
    boxes = [c[2]["bbox"] for c in fake.calls]
    assert boxes == ["179.9950000,-17.0100000,180.0000000,-17.0000000",
                     "-180.0000000,-17.0100000,-179.9950000,-17.0000000"]
    assert [s["id"] for s in d["sources"]] == ["t-fiji"]


def test_page_wiring():
    root = Path(__file__).resolve().parent.parent
    page = (root / "src" / "sda" / "templates" / "worldview.html").read_text(encoding="utf-8")
    assert '<script src="static/js/cadastre.js"></script>' in page
    assert "{ global: 'SDACadastre', mount: 'ext-cadastre' }," in page
    assert '<div id="ext-cadastre"></div>' in page
