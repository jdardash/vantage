"""Weather warnings beyond the US (sda.warnings) and the merged GET /api/weather-alerts.

Fixtures are real answers captured on 2026-11-24 and trimmed to the fields read:

- tests/data/meteoalarm_feed.json: nine MeteoAlarm messages from the Austria,
  Belgium, Estonia, Italy and Ukraine feeds (an orange and two yellow warnings,
  a CAP polygon, a green "no warning", an all-clear, an expired one, and a
  Ukrainian warning superseded by the next message), polygons thinned;
- tests/data/eccc_alerts.json: three features of the ECCC GeoMet weather-alerts
  collection (an ended statement, a wind warning, a continuing statement);
- tests/data/jma_warning_map.json: two consecutive reports of the Yamagata office
  from jma.go.jp/bosai/warning/data/r8/map.json.

Every network call is replaced; the conftest refuses any that slips through.
"""

from __future__ import annotations

import asyncio
import json
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

from sda import hostthrottle
from sda import warnings as W
from sda.routes import worldview as wv

DATA = Path(__file__).resolve().parent / "data"
NOW = datetime(2026, 11, 24, 8, 0, tzinfo=UTC)


def load(name: str) -> Any:
    return json.loads((DATA / name).read_text(encoding="utf-8"))


class _FrozenDatetime(datetime):
    """The module's clock pinned to NOW: the fixtures' warnings expired on 2026-11-25."""

    @classmethod
    def now(cls, tz=None):
        return NOW if tz is None else NOW.astimezone(tz)


@pytest.fixture(autouse=True)
def _fresh(monkeypatch: pytest.MonkeyPatch):
    monkeypatch.setattr(W, "datetime", _FrozenDatetime)
    W.clear_state()
    wv.clear_proxy_caches()
    monkeypatch.setattr(W, "METEOALARM_GAP_S", 0.0)
    hostthrottle.reset()
    yield
    W.clear_state()


class FakeFetch:
    """Answers by URL fragment; a value that is an Exception is raised."""

    def __init__(self, answers: dict[str, Any]) -> None:
        self.answers = answers
        self.calls: list[str] = []

    async def __call__(self, url: str, timeout_s: float = 30.0) -> Any:
        self.calls.append(url)
        for frag, ans in self.answers.items():
            if frag in url:
                if isinstance(ans, Exception):
                    raise ans
                return ans
        raise ConnectionError("no fake answer for " + url)


# ------------------------------------------------------------------ MeteoAlarm


def test_parse_meteoalarm_fixture():
    rows = W.parse_meteoalarm(load("meteoalarm_feed.json"), now=NOW, country="XX")
    by_id = {r["id"].split("#")[0][-12:]: r for r in rows}
    # Kept: orange Liguria, yellow Eisenstadt, the Estonian polygon, the Ukrainian
    # successor. Dropped: green, all-clear, expired, and the superseded message.
    assert len(rows) == 4, [r["id"] for r in rows]
    assert not any(r["id"].startswith("2.49.0.0.804.0.GB.261123123428") for r in rows)
    assert any(r["id"].startswith("2.49.0.0.804.0.GB.261123123527") for r in rows)

    orange = next(r for r in rows if r["area"] == "Liguria")
    assert orange["severity"] == "Severe" and orange["level"].startswith("orange")
    assert orange["geocode"] == ["IT007"] and orange["polygon"] is None
    assert orange["source"] == "MeteoAlarm" and orange["sender"]
    assert orange["event"].startswith("Orange ") and orange["event"].endswith(" warning")

    yellow = next(r for r in rows if r["area"] == "Eisenstadt (Stadt)")
    # The feed lists German first; the English info is the one read.
    assert yellow["severity"] == "Moderate" and yellow["event"] == "Yellow snow or ice warning"
    assert yellow["description"] == "Fresh snow up to 10 cm is possible."

    poly = next(r for r in rows if r["area"] == "Western Gulf of Finland")
    ring = poly["polygon"][0]
    # CAP polygons are "lat,lon"; rings come out lon, lat.
    assert 20 < ring[0] < 30 and 58 < ring[1] < 61 and poly["geocode"] == []
    assert len(by_id) == 4


def test_resolve_areas_from_bundle():
    rows = W.parse_meteoalarm(load("meteoalarm_feed.json"), now=NOW)
    placed, unplaced = W.resolve_areas(rows)
    assert unplaced == 0 and len(placed) == 4
    liguria = next(r for r in placed if r["area"] == "Liguria")
    lons, lats = liguria["rings"][0][0::2], liguria["rings"][0][1::2]
    assert 7 < min(lons) < max(lons) < 10.5 and 43.5 < min(lats) < max(lats) < 45
    assert "polygon" not in liguria and "geocode" not in liguria
    # A NUTS2 alias (Belgium names Oost-Vlaanderen BE23) finds its EMMA_ID outline.
    alias, _ = W.resolve_areas([{"area": "Oost-Vlaanderen", "geocode": ["BE23"]}])
    assert alias and 3 < alias[0]["rings"][0][0] < 4.5
    gone, n = W.resolve_areas([{"area": "x", "geocode": ["ZZ999"]}])
    assert gone == [] and n == 1


def test_cap_polygon_and_thinning():
    assert W.cap_polygon("59.1,23.5 59.2,23.9 59.0,24.1 59.1,23.5") == [
        23.5, 59.1, 23.9, 59.2, 24.1, 59.0, 23.5, 59.1]
    assert W.cap_polygon("junk 1,2") == [] and W.cap_polygon(None) == []
    ring = [float(v) for i in range(500) for v in (i, i)]
    thin = W.thin_ring(ring, 100)
    assert len(thin) // 2 <= 101 and thin[:2] == [0.0, 0.0] and thin[-2:] == [499.0, 499.0]


# ------------------------------------------------------------------ severity


def test_severity_colours():
    # One palette for every source, the same as the NWS rows already used.
    assert W.SEVERITY_COLOURS == wv._NWS_SEVERITY_COLORS
    assert [W.METEOALARM_LEVELS[n][1] for n in (2, 3, 4)] == ["Moderate", "Severe", "Extreme"]
    assert [W.severity_colour(W.METEOALARM_LEVELS[n][1]) for n in (2, 3, 4)] == [
        "#ffd24e", "#ff8800", "#ff2d55"]
    assert W.ECCC_COLOURS == {"yellow": "Moderate", "orange": "Severe", "red": "Extreme"}
    assert [W.JMA_LEVELS[n][1] for n in (20, 30, 40, 50)] == [
        "Moderate", "Severe", "Extreme", "Extreme"]
    assert W.severity_colour("") == W.UNKNOWN_COLOUR
    # A JMA heavy rain warning (code 03) outranks a thunder advisory in the same area.
    rows, _ = W.parse_jma([{"reportDatetime": "2026-11-24T10:00:00+09:00",
                            "publishingOffice": "x", "warning": {"class10Items": [
                                {"areaCode": "130010", "kinds": [
                                    {"code": "14", "status": "継続"},
                                    {"code": "03", "status": "発表"}]}]}}])
    assert rows[0]["severity"] == "Severe" and rows[0]["event"] == "Heavy rain warning"
    assert rows[0]["headline"] == "Heavy rain warning; Thunderstorm advisory"


# ------------------------------------------------------------------ ECCC and JMA


def test_parse_eccc_fixture():
    rows = W.parse_eccc(load("eccc_alerts.json"), now=NOW)
    assert [r["event"] for r in rows] == ["Wind warning", "Special weather statement"]
    wind, statement = rows
    assert wind["severity"] == "Moderate" and wind["level"] == "yellow warning"
    assert statement["severity"] == "Minor"
    assert all(r["source"] == W.SOURCE_ECCC and r["country"] == "CA" for r in rows)
    lon, lat = wind["rings"][0][0], wind["rings"][0][1]
    assert -142 < lon < -52 and 41 < lat < 84
    # Past its expiry, a feature is dropped even if not marked ended.
    late = datetime(2026, 11, 25, tzinfo=UTC)
    assert W.parse_eccc(load("eccc_alerts.json"), now=late) == []


def test_parse_jma_latest_report_wins():
    rows, newest = W.parse_jma(load("jma_warning_map.json"))
    assert newest == "2026-11-24T16:16:00+09:00"
    # 060010 had a thunder advisory at 10:07 that the 16:16 report lifted.
    assert [r["id"] for r in rows] == ["jma:060030"]
    row = rows[0]
    assert row["event"] == "Landslide advisory" and row["severity"] == "Moderate"
    assert row["source"] == W.SOURCE_JMA and row["sender"].startswith("Japan Meteorological")
    placed, unplaced = W.resolve_areas(rows)
    assert unplaced == 0 and placed[0]["area"]
    lon, lat = placed[0]["rings"][0][0], placed[0]["rings"][0][1]
    assert 139 < lon < 141 and 37 < lat < 39.5


# ------------------------------------------------------------------ merging


def test_merge_keeps_sources():
    nws = [{"event": "Frost Advisory", "severity": "Minor",
            "source": "NOAA National Weather Service"}]
    ma = [{"event": "Orange wind warning", "severity": "Severe"}]
    jma = [{"event": "Heavy rain warning", "severity": "Severe", "source": ""}]
    rows = W.merge_alerts([("NOAA National Weather Service", nws), (W.SOURCE_METEOALARM, ma),
                           (W.SOURCE_JMA, jma)])
    assert [r["source"] for r in rows] == [W.SOURCE_METEOALARM, W.SOURCE_JMA,
                                           "NOAA National Weather Service"]
    assert [r["color"] for r in rows] == ["#ff8800", "#ff8800", "#4ea3ff"]
    assert ma[0] == {"event": "Orange wind warning", "severity": "Severe"}  # inputs untouched


NWS_ANSWER = {"features": [{
    "id": "urn:oid:2.49.0.1.840.0.x",
    "geometry": {"type": "Polygon", "coordinates": [[[-97.9, 35.2], [-97.1, 35.2],
                                                     [-97.1, 35.8], [-97.9, 35.2]]]},
    "properties": {"event": "Severe Thunderstorm Warning", "severity": "Severe",
                   "urgency": "Immediate", "areaDesc": "Grady, OK", "headline": "h",
                   "expires": "2026-11-24T20:00:00-06:00", "senderName": "NWS Norman OK"},
}]}


def _route_client(monkeypatch: pytest.MonkeyPatch, nws: Any, fake: FakeFetch) -> TestClient:
    async def fake_get_json(url: str, timeout_s: float = 10.0, purpose: str = "layer"):
        return nws

    monkeypatch.setattr(wv, "_get_json", fake_get_json)
    monkeypatch.setattr(W, "fetch_json", fake)
    monkeypatch.setattr(W, "METEOALARM_COUNTRIES", {"italy": "IT", "estonia": "EE"})
    app = FastAPI()
    app.include_router(wv.router)
    return TestClient(app)


def test_route_merges_four_sources_each_tagged(monkeypatch):
    fake = FakeFetch({"feeds-italy": load("meteoalarm_feed.json"),
                      "feeds-estonia": {"warnings": []},
                      "weather-alerts": load("eccc_alerts.json"),
                      "jma.go.jp": load("jma_warning_map.json")})
    with _route_client(monkeypatch, NWS_ANSWER, fake) as client:
        body = client.get("/api/weather-alerts").json()
    sources = {r["source"] for r in body["alerts"]}
    assert sources == {"NOAA National Weather Service", W.SOURCE_METEOALARM, W.SOURCE_ECCC,
                       W.SOURCE_JMA}
    assert body["count"] == len(body["alerts"]) and "error" not in body
    assert all(r["rings"] and r["color"].startswith("#") for r in body["alerts"])
    names = [s["name"] for s in body["sources"]]
    assert names == ["NOAA National Weather Service", W.SOURCE_METEOALARM, W.SOURCE_ECCC,
                     W.SOURCE_JMA]
    assert all(s["credit"] for s in body["sources"])
    assert body["sources"][1]["countries_loaded"] == 2 and body["notes"] == []
    sev = [W.severity_rank(r["severity"]) for r in body["alerts"]]
    assert sev == sorted(sev, reverse=True)


def test_route_one_source_down_is_a_sentence_not_a_blank(monkeypatch):
    fake = FakeFetch({"feeds-italy": load("meteoalarm_feed.json"),
                      "feeds-estonia": ConnectionError("down"),
                      "weather-alerts": ConnectionError("down"),
                      "jma.go.jp": load("jma_warning_map.json")})
    with _route_client(monkeypatch, None, fake) as client:
        body = client.get("/api/weather-alerts").json()
    assert body["alerts"] and "error" not in body
    notes = " ".join(body["notes"])
    assert "1 of 2 countries loaded, 1 did not answer" in notes
    assert "Environment and Climate Change Canada did not answer" in notes
    assert "api.weather.gov unavailable" in notes


def test_route_all_down_says_so(monkeypatch):
    fake = FakeFetch({})
    with _route_client(monkeypatch, None, fake) as client:
        body = client.get("/api/weather-alerts").json()
    assert body["alerts"] == [] and body["error"].startswith("No warning source answered")


# ------------------------------------------------------------------ the sweep


def test_sweep_keeps_last_good_country_on_failure(monkeypatch):
    fake = FakeFetch({"feeds-italy": load("meteoalarm_feed.json")})
    monkeypatch.setattr(W, "fetch_json", fake)
    monkeypatch.setattr(W, "METEOALARM_COUNTRIES", {"italy": "IT"})
    asyncio.run(W.sweep_meteoalarm())
    good = list(W._meteoalarm["italy"].rows)
    assert good and W._meteoalarm["italy"].error is None
    fake.answers["feeds-italy"] = TimeoutError("slow")
    asyncio.run(W.sweep_meteoalarm())
    assert W._meteoalarm["italy"].rows == good and W._meteoalarm["italy"].error == "TimeoutError"


def test_failed_source_is_not_asked_again_within_a_minute(monkeypatch):
    fake = FakeFetch({"weather-alerts": ConnectionError("down")})
    monkeypatch.setattr(W, "fetch_json", fake)

    async def twice() -> None:
        for _ in range(2):
            await W._cached(W._eccc, W.ECCC_URL, W.ECCC_TTL_S, 1.0, W.parse_eccc)

    asyncio.run(twice())
    assert len(fake.calls) == 1 and W._eccc.error == "ConnectionError"


def test_areas_bundle_covers_every_country_and_japan():
    db = W.load_areas()
    areas = db["areas"]
    countries = {a["country"] for a in areas.values()}
    assert len([k for k in areas if k.startswith("JMA-")]) == 143
    # The UK, Ukraine, Israel, Estonia and a few others send CAP polygons, not codes.
    assert {"DE", "FR", "IT", "ES", "AT", "RS", "JP"} <= countries
    assert db["aliases"]["BE23"] in areas
