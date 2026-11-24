"""Tests for sda.avwx and its routes: METAR, TAF, SIGMET, AIRMET, G-AIRMET, TFR, NAT.

Fixtures under tests/data/avwx are trimmed live captures from 2026-11-24
(aviationweather.gov cache files and Data API, tfr.faa.gov list, WFS layer and
one XNOTAM detail file, the FAA NOTAM Search NAT messages). Upstream calls are
replaced by a fake fetch keyed on URL; nothing touches the network.
"""

from __future__ import annotations

import asyncio
import gzip
import json
from collections.abc import Callable
from pathlib import Path

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

from sda import avwx
from sda.routes.avwx import router

DATA = Path(__file__).parent / "data" / "avwx"
# 2026-11-24 07:20 UTC, minutes after the captures.
NOW = 1795504800.0


def text(name: str) -> str:
    return (DATA / name).read_text(encoding="utf-8")


def load(name: str):
    return json.loads(text(name))


@pytest.fixture(autouse=True)
def _fresh():
    avwx.reset()
    yield
    avwx.reset()


class FakeUpstream:
    """URL -> bytes, or an int status to raise as UpstreamError; records the calls."""

    def __init__(self, table: dict[str, bytes | int] | None = None) -> None:
        self.calls: list[str] = []
        self.table: dict[str, bytes | int] = table if table is not None else {}

    def set(self, key: str, value: bytes | int) -> None:
        self.table[key] = value

    async def __call__(self, url: str) -> bytes:
        self.calls.append(url)
        for key, value in self.table.items():
            if key in url:
                if isinstance(value, int):
                    raise avwx.UpstreamError("aviationweather.gov", value)
                return value
        raise avwx.UpstreamError("test", 404)


def full_upstream() -> FakeUpstream:
    return FakeUpstream({
        "metars.cache.csv.gz": gzip.compress(text("metars_cache_sample.csv").encode()),
        "tafs.cache.xml.gz": gzip.compress(text("tafs_cache_sample.xml").encode()),
        "/airsigmet": text("airsigmet_sample.json").encode(),
        "/isigmet": text("isigmet_sample.json").encode(),
        "/gairmet": text("gairmet_sample.json").encode(),
        "exportTfrList": text("tfr_list_sample.json").encode(),
        "V_TFR_LOC": text("tfr_wfs_sample.json").encode(),
        "detail_6_9661.xml": (DATA / "tfr_detail_6_9661.xml").read_bytes(),
        "datanat/nat.json": text("nat_faa_sample.json").encode(),
    })


def run(coro):
    return asyncio.run(coro)


# ---------------------------------------------------------------------------
# Flight category
# ---------------------------------------------------------------------------


@pytest.mark.parametrize(("clouds", "vis", "want"), [
    ([{"cover": "OVC", "base_ft": 3500}], 10.0, "VFR"),
    ([{"cover": "BKN", "base_ft": 3000}], 10.0, "MVFR"),   # 3,000 ft is MVFR
    ([{"cover": "OVC", "base_ft": 1000}], 10.0, "MVFR"),
    ([{"cover": "BKN", "base_ft": 999}], 10.0, "IFR"),
    ([{"cover": "OVC", "base_ft": 500}], 10.0, "IFR"),
    ([{"cover": "OVC", "base_ft": 499}], 10.0, "LIFR"),
    ([{"cover": "SCT", "base_ft": 200}], 10.0, "VFR"),     # scattered is no ceiling
    ([{"cover": "CLR", "base_ft": None}], 5.0, "MVFR"),    # 5 SM is MVFR
    ([{"cover": "CLR", "base_ft": None}], 5.5, "VFR"),
    ([{"cover": "CLR", "base_ft": None}], 3.0, "MVFR"),
    ([{"cover": "CLR", "base_ft": None}], 2.75, "IFR"),
    ([{"cover": "CLR", "base_ft": None}], 1.0, "IFR"),
    ([{"cover": "CLR", "base_ft": None}], 0.75, "LIFR"),
    ([{"cover": "OVC", "base_ft": 2000}], 0.5, "LIFR"),    # the worse of the two
    ([{"cover": "OVC", "base_ft": 800}], 4.0, "IFR"),
])
def test_flight_category_bands(clouds, vis, want):
    assert avwx.flight_category({"clouds": clouds, "visib_sm": vis}) == want


def test_flight_category_vertical_visibility_and_unknown():
    assert avwx.flight_category({"clouds": [], "vert_vis_ft": 200, "visib_sm": 3.0}) == "LIFR"
    assert avwx.flight_category({"clouds": [], "visib_sm": None}) == "UNKN"
    assert avwx.flight_category({"clouds": [], "visib": "10+"}) == "VFR"
    assert avwx.parse_visibility("1 1/2") == (1.5, False)
    assert avwx.parse_visibility("10+") == (10.0, True)
    assert avwx.parse_visibility("P6SM") == (6.0, True)


def test_metar_cache_matches_awc_categories():
    stations = avwx.parse_metar_cache(text("metars_cache_sample.csv"))
    assert len(stations) >= 10
    for m in stations:
        if m["awc_category"] and m["awc_category"] != "null":
            assert m["category"] == m["awc_category"], m["raw"]
        else:
            assert m["category"] == "UNKN"
    kmce = next(m for m in stations if m["id"] == "KMCE")
    # VV002 is 200 ft; the cache column holds hundreds of feet.
    assert kmce["vert_vis_ft"] == 200.0
    assert kmce["category"] == "LIFR"


def test_metar_rows_decode():
    stations = avwx.parse_metar_cache(text("metars_cache_sample.csv"))
    k3r7 = next(m for m in stations if m["id"] == "K3R7")
    rows = dict(avwx.metar_rows(k3r7))
    assert rows["Flight category"].startswith("MVFR (ceiling 1,900 ft")
    assert rows["Wind"] == "040 deg at 9 kt, gusting 14 kt"
    assert rows["Clouds"] == "OVC 1,900 ft"
    assert rows["Altimeter"].startswith("30.18 inHg")
    assert rows["Raw"].startswith("METAR K3R7")


def test_decode_wx():
    assert avwx.decode_wx("-RA BR") == "light rain, mist"
    assert avwx.decode_wx("+TSRA") == "heavy thunderstorm with rain"
    assert avwx.decode_wx("FZFG") == "freezing fog"
    assert avwx.decode_wx("VCSH") == "in the vicinity showers of"
    assert avwx.decode_wx("XYZ") == "XYZ"


def test_metars_in_box_and_limit():
    up = full_upstream()
    ans = run(avwx.metars(36, -124, 39, -120, fetch=up, now=NOW))
    ids = {m["id"] for m in ans["items"]}
    assert {"KSFO", "KOAK", "KMCE"} <= ids and "EGLL" not in ids
    assert ans["error"] is None and ans["attribution"].startswith("NOAA")
    # Worst first when the view holds more than the limit.
    ans = run(avwx.metars(-90, -180, 90, 180, limit=3, fetch=up, now=NOW + 1))
    assert [m["category"] for m in ans["items"]].count("LIFR") >= 2
    assert ans["left_out"] == ans["in_view"] - 3
    # One upstream request for both views.
    assert len([c for c in up.calls if "metars" in c]) == 1


def test_parse_taf():
    tafs = avwx.parse_taf_cache(text("tafs_cache_sample.xml"))
    assert "KSFO" in tafs
    rows = avwx.taf_rows(tafs["KSFO"])
    assert rows[0][0] == "TAF valid"
    assert any(r[0].startswith("FM ") for r in rows)
    assert rows[-1][0] == "TAF raw" and rows[-1][1].startswith("TAF")


# ---------------------------------------------------------------------------
# SIGMET, AIRMET, G-AIRMET
# ---------------------------------------------------------------------------


def test_parse_isigmet_fixture():
    items = avwx.parse_isigmet(load("isigmet_sample.json"))
    by = {i["hazard"]: i for i in items}
    turb = by["TURB"]
    assert len(turb["rings"]) == 2          # an "AREAS" SIGMET keeps both areas
    assert turb["base_ft"] == 22000 and turb["top_ft"] == 36000
    assert turb["fir"] == "YBBB BRISBANE"
    assert turb["rings"][0][0] == [125.375, -22.576]   # [lon, lat]
    va = by["VA"]
    assert "ERUPTION MT SANGAY" in dict(va["rows"])["Hazard"]
    assert va["valid_from"] == "2026-11-24T02:58:00Z"   # VALID 240258/240858
    ts = by["TS"]
    assert ts["base_ft"] is None and ts["top_ft"] == 52000
    # Expired ones are dropped when a time is given.
    assert avwx.parse_isigmet(load("isigmet_sample.json"), now=NOW + 86400) == []


def test_parse_airsigmet_fixture():
    items = avwx.parse_airsigmet(load("airsigmet_sample.json"))
    turb = next(i for i in items if i["hazard"] == "TURB")
    assert turb["kind"] == "sigmet"
    assert (turb["base_ft"], turb["top_ft"]) == (23000, 37000)
    assert dict(turb["rows"])["Raw"].startswith("WSUS05")


def test_gairmet_turbulence_polygon():
    items = avwx.parse_gairmet(load("gairmet_sample.json"), now=NOW)
    lo = next(i for i in items if i["hazard"] == "TURB-LO")
    assert lo["product"] == "TANGO"
    assert lo["base_ft"] == 0 and lo["top_ft"] == 18000
    assert len(lo["rings"]) == 1 and len(lo["rings"][0]) == 25
    assert lo["rings"][0][0] == [-120.71, 48.95]
    assert lo["line"] is None
    fz = next(i for i in items if i["hazard"] == "FZLVL")
    assert fz["line"] and not fz["rings"] and fz["level_ft"] is not None
    ice = next(i for i in items if i["hazard"] == "ICE")
    assert dict(ice["rows"])["Product"].startswith("AIRMET Zulu")


def test_gairmet_picks_current_snapshot():
    base = load("gairmet_sample.json")[0]
    early = dict(base, validTime="2026-11-24T03:00:00.000Z", forecastHour=0)
    late = dict(base, validTime="2026-11-24T09:00:00.000Z", forecastHour=6)
    items = avwx.parse_gairmet([early, late], now=NOW)   # 07:20 -> the 03:00 snapshot
    assert len(items) == 1 and items[0]["valid_from"] == "2026-11-24T03:00:00Z"


# ---------------------------------------------------------------------------
# TFRs
# ---------------------------------------------------------------------------


def test_tfr_fixture():
    up = full_upstream()
    ans = run(avwx.tfrs(fetch=up, now=NOW, fill_inline=True))
    by = {i["notam_id"]: i for i in ans["items"]}
    assert set(by) == {"6/9661", "6/9639", "6/5945", "5/6914"}
    cin = by["6/9661"]
    assert cin["rings"] and len(cin["rings"][0]) >= 3
    assert cin["base_ft"] == 0 and cin["top_ft"] == 4999
    assert cin["top_ref"] == "AGL"
    rows = dict(cin["rows"])
    assert rows["Type"] == "VIP movement"
    assert rows["Area A"].startswith("surface to 4,999 ft AGL")
    assert rows["In force"] == "24 Nov 21:45 UTC to 29 Nov 22:00 UTC"
    assert rows["Source"].startswith("https://tfr.faa.gov/")
    # Detail files that 404 are remembered, and the card says so.
    other = dict(by["6/9639"]["rows"])
    assert "could not be read" in other["Altitudes"]
    # The listed TFR with no shape is reported, not dropped.
    assert [u["notam_id"] for u in ans["unshaped"]] == ["0/0367"]
    detail_calls = [c for c in up.calls if "detail_" in c]
    run(avwx.tfrs(fetch=up, now=NOW + 30, fill_inline=True))
    assert [c for c in up.calls if "detail_" in c] == detail_calls


def test_tfr_detail_times_are_utc():
    d = avwx.parse_tfr_detail((DATA / "tfr_detail_6_9661.xml").read_text("utf-8-sig"))
    assert d["effective"] == "2026-11-24T21:45:00Z"
    assert [a["name"] for a in d["areas"]] == ["Area A", "Area B", "Area C"]
    # The NOTAM text states the same instant in UTC.
    assert "2611242145 UTC" in d["text"]


# ---------------------------------------------------------------------------
# NAT tracks
# ---------------------------------------------------------------------------


def test_nat_parse():
    tracks = avwx.parse_nat(load("nat_faa_sample.json"), now=NOW)
    t = next(x for x in tracks if x["letter"] == "T" and x["current"])
    assert t["direction"] == "eastbound"
    assert t["line"][0] == [-50.0, 54.0]
    assert t["fixes"] == ["NEEKO", "RESNO", "NETKI"]
    u = next(x for x in tracks if x["letter"] == "U" and x["current"])
    assert u["line"][0] == [-50.0, 53.5]      # 5330/50 is 53 30N 50W
    assert avwx.nat_point("5430/40") == {"name": "5430/40", "lat": 54.5, "lon": -40.0}


def test_nat_tracks_empty_says_so():
    up = FakeUpstream({"datanat/nat.json": b"[]"})
    ans = run(avwx.nat_tracks(fetch=up, now=NOW))
    assert ans["tracks"] == [] and "No North Atlantic tracks" in ans["note"]


# ---------------------------------------------------------------------------
# Failure handling and fair use
# ---------------------------------------------------------------------------


def test_awc_failure_keeps_last_good():
    up = full_upstream()
    first = run(avwx.hazards(fetch=up, now=NOW, fill_inline=True))
    n_sigmets = first["counts"]["isigmet"]
    assert first["error"] is None
    up.set("/isigmet", 503)
    later = NOW + avwx.HAZARD_TTL_S + 5
    ans = run(avwx.hazards(fetch=up, now=later, fill_inline=True))
    assert ans["counts"]["isigmet"] == n_sigmets            # the last good copy
    st = next(s for s in ans["status"] if s["product"] == "isigmet")
    assert st["stale"] is True and st["age_s"] == pytest.approx(avwx.HAZARD_TTL_S + 5)
    assert "answered 503" in ans["error"] and "copy from 10 min ago" in ans["error"]


def test_failure_with_no_copy_is_a_sentence():
    up = FakeUpstream({"metars": 502})
    ans = run(avwx.metars(30, -125, 40, -115, fetch=up, now=NOW))
    assert ans["items"] == []
    assert "answered 502" in ans["error"] and "no earlier copy" in ans["error"]


def test_one_request_a_minute_per_product_even_after_failure():
    up = FakeUpstream({"metars": 500})
    run(avwx.metars(30, -125, 40, -115, fetch=up, now=NOW))
    run(avwx.metars(30, -125, 40, -115, fetch=up, now=NOW + 30))
    assert len(up.calls) == 1
    up.set("metars", gzip.compress(text("metars_cache_sample.csv").encode()))
    ans = run(avwx.metars(30, -125, 40, -115, fetch=up, now=NOW + 61))
    assert len(up.calls) == 2 and ans["items"] and ans["error"] is None


# ---------------------------------------------------------------------------
# Routes
# ---------------------------------------------------------------------------


@pytest.fixture
def client(monkeypatch) -> Callable[[], TestClient]:
    up = full_upstream()
    monkeypatch.setattr(avwx, "http_get", up)
    app = FastAPI()
    app.include_router(router)
    return TestClient(app)


def test_routes(client):
    r = client.get("/api/avwx/metar", params={"south": 36, "west": -124, "north": 39,
                                              "east": -120})
    assert r.status_code == 200
    body = r.json()
    assert any(m["id"] == "KSFO" and m["rows"] for m in body["items"])
    r = client.get("/api/avwx/taf/ksfo")
    assert r.status_code == 200 and r.json()["taf"]["id"] == "KSFO"
    r = client.get("/api/avwx/taf/ZZZZ")
    assert r.status_code == 200 and "No TAF" in r.json()["note"]
    r = client.get("/api/avwx/hazards")
    assert r.status_code == 200 and r.json()["count"] > 5
    r = client.get("/api/avwx/nat")
    assert r.status_code == 200
    assert client.get("/api/avwx/status").status_code == 200
    assert client.get("/api/avwx/metar", params={"south": 10, "north": 5}).status_code == 422
    assert client.get("/api/avwx/taf/K$FO").status_code == 422


def test_router_registered_in_app(monkeypatch, tmp_path):
    from sda import airspace
    from sda.api import app

    monkeypatch.setenv("SDA_AIRSPACE_DIR", str(tmp_path))
    airspace.reset()
    r = TestClient(app).get("/api/airspace/fir", params={"lat": 38.5, "lon": -98.5})
    assert r.status_code == 200
    assert r.json()["fir"] is None and "python -m sda.airspace import" in r.json()["error"]
    airspace.reset()
