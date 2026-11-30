"""Tests for the universal search route (src/sda/routes/search.py).

Offline: the camera and peak catalogs are built from the small samples in
tests/data/search, the TLE store holds the bundled demo catalog, aircraft come
from a recorded snapshot, and the geocoder and adsb.lol calls are replaced by
fakes that count how often they are asked.
"""

from __future__ import annotations

import json
import types
from collections.abc import Iterator
from datetime import UTC, datetime
from pathlib import Path

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

from sda import cameras, peaks
from sda.demo_tles import DEMO_TLE_TEXT
from sda.routes import search
from sda.routes import worldview as worldview_routes
from sda.tle_store import TLEStore

DATA = Path(__file__).resolve().parent / "data" / "search"
EPOCH_NEAR = datetime(2026, 3, 22, 12, 0, tzinfo=UTC)


def _aircraft() -> list[dict]:
    return json.loads((DATA / "aircraft.json").read_text(encoding="utf-8"))


@pytest.fixture(scope="module")
def tle_store() -> TLEStore:
    store = TLEStore()
    assert store.load_from_text(DEMO_TLE_TEXT, source="demo") > 0
    return store


@pytest.fixture(scope="module")
def catalogs(tmp_path_factory) -> Path:
    root = tmp_path_factory.mktemp("search-catalogs")
    features = json.loads((DATA / "cameras.geojson").read_text(encoding="utf-8"))["features"]
    cameras.build_database(features, root / "cams" / cameras.DB_NAME, {"origin": "test"})
    peaks.build_catalog(
        DATA / "summits.txt", root / "peaks" / peaks.DB_NAME,
        names=DATA / "geonames.txt", admin1=DATA / "admin1.txt",
    )
    return root


class FakeGeocoder:
    def __init__(self) -> None:
        self.calls: list[str] = []
        self.answer = json.loads((DATA / "geocode_denver.json").read_text(encoding="utf-8"))

    async def __call__(self, q: str) -> dict:
        self.calls.append(q)
        return self.answer


@pytest.fixture()
def geocoder(monkeypatch) -> FakeGeocoder:
    fake = FakeGeocoder()
    monkeypatch.setattr(worldview_routes, "proxy_geocode", fake)
    monkeypatch.setattr(search, "PLACE_GAP_S", 0.0)
    search.clear_place_cache()
    return fake


@pytest.fixture()
def client(catalogs, tle_store, geocoder, monkeypatch) -> Iterator[TestClient]:
    monkeypatch.setenv(cameras.CAMERA_DIR_ENV, str(catalogs / "cams"))
    monkeypatch.setenv(peaks.PEAK_DIR_ENV, str(catalogs / "peaks"))
    cameras.reset_catalog()
    peaks.reset_catalog()
    monkeypatch.setattr(search, "_store", lambda: tle_store)
    monkeypatch.setattr(search, "_aviation", lambda: None)
    search.clear_aircraft_sources()
    search.register_aircraft_source(_aircraft)
    app = FastAPI()
    app.include_router(search.router)
    with TestClient(app) as c:
        yield c
    search.clear_aircraft_sources()
    cameras.reset_catalog()
    peaks.reset_catalog()


def _get(client: TestClient, **params) -> dict:
    resp = client.get("/api/search", params=params)
    assert resp.status_code == 200, resp.text
    return resp.json()


# --- pure helpers --------------------------------------------------------------


def test_fold_and_tiers():
    assert search.fold("  C\u00e9rvino-Matterhorn!! ") == "cervino matterhorn"
    assert search.name_tier("iss zarya", "iss zarya") == search.TIER_EXACT
    assert search.name_tier("iss zarya", "iss") == search.TIER_PREFIX
    assert search.name_tier("iss zarya", "zar") == search.TIER_WORD
    assert search.name_tier("iss zarya", "arya") == search.TIER_SUBSTRING
    assert search.name_tier("iss zarya", "hubble") == -1
    assert search.canonical_id("g-eupt") == "GEUPT"


def test_query_shapes_and_lookup_paths():
    assert search.query_shape("25544")["digits"]
    assert search.query_shape("A0001")["alpha5"]
    assert search.query_shape("UAL123")["callsign"]
    assert search.query_shape("G-EUPT")["registration"]
    assert search.query_shape("N12345")["registration"]
    assert search.query_shape("a1b2c3")["hex"]
    assert not search.query_shape("Denver")["callsign"]
    assert not search.query_shape("facade")["hex"]  # six hex letters but no digit: a word
    assert search.live_lookup_path("UAL123") == "/v2/callsign/UAL123"
    assert search.live_lookup_path("g-eupt") == "/v2/reg/G-EUPT"
    assert search.live_lookup_path("A1B2C3") == "/v2/hex/a1b2c3"
    assert search.live_lookup_path("Denver") is None
    assert search.kind_order("25544")[1] == "satellite"
    assert search.kind_order("BAW12A")[1] == "aircraft"
    assert search.kind_order("Denver")[1] == "place"
    # What a space app means by "iss", and what "mount" asks for.
    assert search.kind_order("ISS")[1] == "satellite"
    assert search.kind_order("hubble")[1] == "satellite"
    assert search.kind_order("Mount Rainier")[1] == "peak"
    assert search.kind_order("Pico de Orizaba")[1] == "peak"
    assert search.kind_order("Rainier")[1] == "place" and search.kind_order("Mount")[1] == "place"


def test_parse_coordinate():
    assert search.parse_coordinate("39.74, -104.99") == (39.74, -104.99)
    assert search.parse_coordinate("-33.9 151.2") == (-33.9, 151.2)
    assert search.parse_coordinate("95, 10") is None
    assert search.parse_coordinate("Denver") is None
    assert search.parse_coordinate("25544") is None


# --- satellites ------------------------------------------------------------------


def test_satellite_by_norad_id_with_position(tle_store):
    rows = search.search_satellites(tle_store, "25544", 5, when=EPOCH_NEAR)
    assert rows[0]["name"] == "ISS (ZARYA)"
    assert rows[0]["tier"] == search.TIER_EXACT
    assert rows[0]["extra"]["norad_id"] == 25544
    assert 380_000 < rows[0]["alt_m"] < 450_000  # LEO, about 420 km
    assert -52 <= rows[0]["lat"] <= 52  # inclination 51.6 deg
    assert -180 <= rows[0]["lon"] <= 180


def test_satellite_by_name_and_id_prefix(tle_store):
    by_name = search.search_satellites(tle_store, "iss", 5, when=EPOCH_NEAR)
    # "iss" is an alias of 25544, so ZARYA is exact rather than one prefix hit of many
    assert by_name[0]["name"] == "ISS (ZARYA)" and by_name[0]["tier"] == search.TIER_EXACT
    prefix = search.search_satellites(tle_store, "2554", 50, when=EPOCH_NEAR)
    assert any(r["id"] == "25544" and r["tier"] == search.TIER_PREFIX for r in prefix)
    assert search.search_satellites(tle_store, "zzzz-no-such", 5) == []


# --- aircraft --------------------------------------------------------------------


def test_aircraft_match_tiers_and_dedupe(monkeypatch):
    monkeypatch.setattr(search, "_aviation", lambda: None)
    search.clear_aircraft_sources()
    assert search._aircraft_records() == ([], False)
    search.register_aircraft_source(_aircraft)
    try:
        merged, ok = search._aircraft_records()
    finally:
        search.clear_aircraft_sources()
    assert ok
    assert [r["lat"] for r in merged if r["icao24"] == "a1b2c3"] == [40.0]  # newest fix wins
    rows = search.match_aircraft(merged, "ual123", 10)
    assert [r["id"] for r in rows] == ["a1b2c3"]  # UAL1234 has no position and is skipped
    assert rows[0]["tier"] == search.TIER_EXACT
    by_reg = search.match_aircraft(_aircraft(), "geupt", 10)
    assert by_reg[0]["name"] == "BAW12A" and by_reg[0]["tier"] == search.TIER_EXACT
    assert "G-EUPT" in by_reg[0]["detail"]
    by_hex = search.match_aircraft(_aircraft(), "a99999", 10)
    assert by_hex[0]["name"] == "A99999"  # private aircraft: no callsign or registration
    assert search.match_aircraft(_aircraft(), "UAL", 10)[0]["tier"] == search.TIER_PREFIX


def test_aircraft_endpoint_newest_fix(client):
    body = _get(client, q="UAL123", places="false")
    first = body["results"][0]
    assert first["kind"] == "aircraft" and first["lat"] == 40.0
    assert first["extra"]["registration"] == "N12345"
    assert body["sources"]["aircraft"] == "ok"


def test_live_lookup_goes_through_aviation_budget(client, monkeypatch):
    store: list[dict] = []
    asked: list[tuple[str, str]] = []

    async def fetch_v2(path: str, purpose: str = "lookup"):
        asked.append((path, purpose))
        store.append({"icao24": "a0a0a0", "callsign": "DAL45", "registration": "N801DZ",
                      "type": "A321", "lat": 33.6, "lon": -84.4, "alt_m": 3000.0,
                      "military": False, "seen_at": 1})
        return {"ac": []}

    fake = types.SimpleNamespace(aircraft_snapshot=lambda: list(store), fetch_v2=fetch_v2)
    monkeypatch.setattr(search, "_aviation", lambda: fake)

    typed = _get(client, q="DAL45", places="false")
    assert asked == [] and not [r for r in typed["results"] if r["kind"] == "aircraft"]

    entered = _get(client, q="DAL45", places="false", live="true")
    assert asked == [("/v2/callsign/DAL45", "lookup")]
    assert entered["results"][0]["name"] == "DAL45"

    # An exact hit already in the cache never spends a request.
    _get(client, q="UAL123", places="false", live="true")
    assert len(asked) == 1


# --- cameras, peaks, places ------------------------------------------------------


def test_cameras_and_peaks(client):
    cams = _get(client, q="Denver", kinds="camera")
    names = [r["name"] for r in cams["results"]]
    assert names[0] == "Denver Union Station"  # name prefix beats a city match
    assert "I-25 at Colfax" in names
    assert cams["results"][0]["extra"]["rid"] > 0
    assert all(s == "skipped" for k, s in cams["sources"].items() if k != "camera")

    whitney = _get(client, q="whitney", kinds="peak")["results"][0]
    # "Mount" is a generic summit word, so "whitney" is an exact match
    assert whitney["name"] == "Mount Whitney" and whitney["tier"] == search.TIER_EXACT
    assert "4,4" in whitney["detail"] and whitney["extra"]["peak_id"] > 0
    tahoma = _get(client, q="tahoma", kinds="peak")["results"]
    assert tahoma and tahoma[0]["name"] == "Mount Rainier"


def test_places_only_when_asked_and_cached(client, geocoder):
    typing = _get(client, q="Denver", places="false")
    assert geocoder.calls == [] and typing["sources"]["place"] == "skipped"
    entered = _get(client, q="Denver")
    assert geocoder.calls == ["Denver"]
    kinds = [r["kind"] for r in entered["results"]]
    assert kinds[0] == "place" and entered["results"][0]["name"] == "Denver"
    assert "camera" in kinds
    _get(client, q="denver ")
    assert geocoder.calls == ["Denver"]  # same folded query: served from the cache


def test_coordinate_query_skips_the_geocoder(client, geocoder):
    body = _get(client, q="39.74, -104.99")
    assert body["results"][0]["kind"] == "coordinate"
    assert body["results"][0]["lat"] == 39.74 and body["results"][0]["lon"] == -104.99
    assert geocoder.calls == []


def test_every_kind_keeps_a_share(client):
    body = _get(client, q="Denver", limit=4)
    kinds = {r["kind"] for r in body["results"]}
    assert {"place", "camera"} <= kinds
    assert body["count"] == len(body["results"]) <= 4


def test_digit_query_puts_satellites_first(client):
    body = _get(client, q="25544", places="false")
    assert body["results"][0]["kind"] == "satellite"
    assert body["results"][0]["name"] == "ISS (ZARYA)"


def test_missing_catalogs_report_unavailable(tmp_path, tle_store, geocoder, monkeypatch):
    monkeypatch.setenv(cameras.CAMERA_DIR_ENV, str(tmp_path / "none-c"))
    monkeypatch.setenv(peaks.PEAK_DIR_ENV, str(tmp_path / "none-p"))
    cameras.reset_catalog()
    peaks.reset_catalog()
    monkeypatch.setattr(search, "_store", lambda: tle_store)
    monkeypatch.setattr(search, "_aviation", lambda: None)
    search.clear_aircraft_sources()
    app = FastAPI()
    app.include_router(search.router)
    try:
        with TestClient(app) as c:
            body = _get(c, q="whitney", places="false")
    finally:
        cameras.reset_catalog()
        peaks.reset_catalog()
    assert body["sources"]["camera"] == "unavailable"
    assert body["sources"]["peak"] == "unavailable"
    assert body["sources"]["aircraft"] == "unavailable"
    assert body["results"] == []


def test_validation(client):
    assert client.get("/api/search", params={"q": ""}).status_code == 422
    assert client.get("/api/search", params={"q": "x", "limit": 0}).status_code == 422
    assert client.get("/api/search", params={"q": "x" * 121}).status_code == 422


# --- ranking: aliases, summit words, minor places ---------------------------


def test_summit_words_count_as_exact():
    assert search.summit_tier("mount everest", "everest") == search.TIER_EXACT
    assert search.summit_tier("monte rosa", "rosa") == search.TIER_EXACT
    assert search.summit_tier("everest north summit", "everest") == search.TIER_PREFIX
    assert search.summit_tier("mount everest", "mount everest") == search.TIER_EXACT
    assert search.summit_tier("mount", "everest") == -1


def test_a_minor_summit_is_not_the_exact_answer_to_a_bare_name(monkeypatch):
    rows = [
        {"id": 1, "name": "Mount Everest", "prom_m": 8737.8, "elev_m": 8848.0},
        {"id": 2, "name": "Mount Everest", "prom_m": 117.4, "elev_m": 2028.0},
        {"id": 3, "name": "Everest", "prom_m": 20.0, "elev_m": 300.0},
        {"id": 4, "name": "Sagarmatha", "prom_m": None, "elev_m": None},
    ]
    fake = types.SimpleNamespace(available=True, search=lambda raw, limit: rows)
    monkeypatch.setattr(search.peak_catalog, "get_catalog", lambda: fake)
    found, status = search.search_peaks("everest", 10)
    assert status == "ok"
    # The one people mean, a hill in South Africa of the same name, a summit whose whole
    # name it is, and one matched under another of its names.
    assert [r["tier"] for r in found] == [
        search.TIER_EXACT, search.TIER_PREFIX, search.TIER_EXACT, search.TIER_WORD]


def test_iss_alias_puts_zarya_first(tle_store):
    rows = search.search_satellites(tle_store, "iss", 10, when=EPOCH_NEAR)
    assert rows and rows[0]["id"] == "25544" and rows[0]["tier"] == search.TIER_EXACT
    same_tier = [int(r["id"]) for r in rows if r["tier"] == search.TIER_PREFIX]
    assert same_tier == sorted(same_tier)  # oldest object of a family first


def test_minor_exact_places_drop_a_tier_and_importance_orders(monkeypatch):
    import asyncio

    answer = {"results": [
        {"name": "Everest, Brown County, Kansas, United States", "type": "administrative",
         "lat": 39.68, "lon": -95.42, "importance": 0.438},
        {"name": "Mount Everest, Khumjung, Nepal", "type": "peak",
         "lat": 27.988, "lon": 86.925, "importance": 0.614},
        {"name": "Everest, Cass County, North Dakota, United States", "type": "hamlet",
         "lat": 46.99, "lon": -97.06, "importance": 0.133},
        {"name": "Paris, Ile-de-France, France", "type": "administrative",
         "lat": 48.85, "lon": 2.35},
    ]}

    async def fake(q):
        return answer

    monkeypatch.setattr(worldview_routes, "proxy_geocode", fake)
    monkeypatch.setattr(search, "PLACE_GAP_S", 0.0)
    search.clear_place_cache()
    rows, status = asyncio.run(search.search_places("everest", 8))
    assert status == "ok"
    got = [(r["name"], r["tier"]) for r in rows]
    assert got[:3] == [
        ("Mount Everest", search.TIER_EXACT),
        ("Everest", search.TIER_PREFIX),  # Kansas, importance 0.438
        ("Everest", search.TIER_PREFIX),  # North Dakota, 0.133
    ]
    assert rows[1]["detail"].endswith("Kansas, United States")
    search.clear_place_cache()


def test_a_hill_ranks_under_the_place_of_its_name_people_mean(client, geocoder, monkeypatch):
    def hills(*rows):
        fake = types.SimpleNamespace(available=True, search=lambda raw, limit: list(rows))
        monkeypatch.setattr(search.peak_catalog, "get_catalog", lambda: fake)

    hill = {"id": 7, "name": "Changi", "prom_m": 222.0, "elev_m": 5750.0, "lat": 35.9, "lon": 74.4}
    # Measured 2026-11-30: Nominatim rates Singapore's Changi 0.45 and it stood second.
    geocoder.answer = {"results": [
        {"name": "Changi, East Region, Singapore", "type": "suburb",
         "lat": 1.36, "lon": 103.99, "importance": 0.4517},
    ]}
    hills(hill)
    body = _get(client, q="changi")
    assert [(r["kind"], r["name"], r["tier"]) for r in body["results"][:2]] == [
        ("place", "Changi", search.TIER_PREFIX), ("peak", "Changi", search.TIER_PREFIX)]
    # Without places (while typing) the hill is still the exact answer.
    assert _get(client, q="changi", places="false")["results"][0]["kind"] == "peak"

    def tiers(place, peak):
        groups = {"place": [place], "peak": [peak]}
        search.places_before_hills("changi", groups)
        return peak["tier"]

    def summit(**over):
        return {"kind": "peak", "name": "Changi", "tier": search.TIER_EXACT, "lat": 35.9,
                "lon": 74.4, "extra": {"prom_m": 222.0}, **over}

    district = _place("Changi", "suburb", importance=0.45, lat=1.36, lon=103.99)
    assert tiers(district, summit()) == search.TIER_PREFIX
    # A mountain people mean, the same mountain, a place unrated, rated low or named otherwise.
    assert tiers(district, summit(extra={"prom_m": 1500.0})) == search.TIER_EXACT
    assert tiers(district, summit(lat=1.4, lon=104.1)) == search.TIER_EXACT
    assert tiers(_place("Changi", "suburb"), summit()) == search.TIER_EXACT
    assert tiers(_place("Changi", "hamlet", importance=0.24), summit()) == search.TIER_EXACT
    village = _place("Changi Village", "suburb", importance=0.45)
    assert tiers(village, summit()) == search.TIER_EXACT
    assert tiers(district, summit(tier=search.TIER_WORD)) == search.TIER_WORD


# --- a misspelled city -----------------------------------------------------------

PHEONIX_AS_NOMINATIM_ANSWERS = {"results": [
    {"name": "Pheonix Park, Bongpyeong-myeon, Pyeongchang, South Korea", "type": "winter_sports",
     "lat": 37.58, "lon": 128.32, "importance": 0.25},
    {"name": "I.P. Pheonix, Chisinau, Moldova", "type": "allotments",
     "lat": 47.0, "lon": 28.8, "importance": 0.1},
]}


def _guesses(body: dict) -> list[dict]:
    return [r for r in body["results"] if r["extra"].get("guess")]


def test_a_misspelled_city_leads_with_the_city_meant(client, geocoder):
    geocoder.answer = PHEONIX_AS_NOMINATIM_ANSWERS
    body = _get(client, q="pheonix")
    top = body["results"][0]
    assert (top["kind"], top["id"], top["name"]) == ("place", "place-guess", "Phoenix")
    assert top["detail"] == "Phoenix, Arizona, United States" and top["tier"] == search.TIER_EXACT
    assert top["extra"]["guess"] is True and top["extra"]["type"] == "city"
    assert "GeoNames" in top["extra"]["credit"] and top["extra"]["population"] > 1_000_000
    assert abs(top["lat"] - 33.45) < 0.1 and abs(top["lon"] + 112.07) < 0.1
    # What the geocoder did find is still there, under it.
    assert [r["name"] for r in body["results"][1:3]] == ["Pheonix Park", "I.P. Pheonix"]
    assert len(_guesses(body)) == 1 and body["sources"]["place"] == "ok"


def test_no_guess_while_typing_or_for_other_kinds_only(client, geocoder):
    geocoder.answer = PHEONIX_AS_NOMINATIM_ANSWERS
    assert _guesses(_get(client, q="pheonix", places="false")) == []
    assert _guesses(_get(client, q="pheonix", kinds="satellite,camera,peak")) == []
    assert geocoder.calls == []


def test_no_guess_when_the_geocoder_found_the_city_or_an_exact_answer(client, geocoder):
    # Nominatim knows Tokio: its first answer is the city, and stands alone.
    geocoder.answer = {"results": [
        {"name": "Tokyo, Japan", "type": "province", "lat": 35.68, "lon": 139.76,
         "importance": 0.82}]}
    body = _get(client, q="tokio")
    assert body["results"][0]["name"] == "Tokyo" and _guesses(body) == []
    # The geocoder leads with something in the city: that is where the search goes.
    search.clear_place_cache()
    harbor = {"name": "Sky Harbor, Maricopa County, Arizona, United States", "type": "aerodrome",
              "lat": 33.43, "lon": -112.01, "importance": 0.4}
    park = {"name": "Pheonix Park, Pyeongchang, South Korea", "type": "winter_sports",
            "lat": 37.58, "lon": 128.32, "importance": 0.25}
    geocoder.answer = {"results": [harbor, park]}
    body = _get(client, q="pheonix")
    assert body["results"][0]["name"] == "Sky Harbor" and _guesses(body) == []
    # Further down it is not the answer: the city leads, the airport stays in the list.
    search.clear_place_cache()
    geocoder.answer = {"results": [{**park, "importance": 0.45}, harbor]}
    body = _get(client, q="pheonix")
    assert [r["name"] for r in body["results"][:3]] == ["Phoenix", "Pheonix Park", "Sky Harbor"]
    # A place of note spelled exactly as typed is what was meant.
    search.clear_place_cache()
    geocoder.answer = {"results": [
        {"name": "Pheonix, Somewhere", "type": "city", "lat": 1.0, "lon": 2.0,
         "importance": 0.7}]}
    body = _get(client, q="pheonix")
    assert body["results"][0]["name"] == "Pheonix" and _guesses(body) == []


def test_the_guess_still_comes_when_the_geocoders_do_not_answer(client, geocoder, monkeypatch):
    async def nothing(q, limit=6):
        return [], "error"

    geocoder.answer = {"results": [], "error": "Nominatim unavailable"}
    monkeypatch.setattr(search.photon, "suggest", nothing)
    body = _get(client, q="barcelna")
    assert body["sources"]["place"] == "error"
    assert [r["name"] for r in _guesses(body)] == ["Barcelona"]
    assert body["results"][0]["detail"] == "Barcelona, Catalonia, Spain"
    # An airport's name is in the list of what is spelled as meant: no "Handa" for it.
    assert _guesses(_get(client, q="haneda")) == [] and _guesses(_get(client, q="changi")) == []


def test_no_guess_above_a_satellite_or_a_camera_that_starts_with_it():
    # SHENZHOU is two letters from Shenzhen; the spacecraft of that name come first.
    sat = {"kind": "satellite", "name": "SHENZHOU-21 (SZ-21)", "tier": search.TIER_PREFIX}
    worded = {"kind": "camera", "name": "Lake Barcelna Rd", "tier": search.TIER_WORD}
    inside = {"kind": "camera", "name": "Xbarcelnax", "tier": search.TIER_SUBSTRING}
    assert citynames_closest("shenzhou").name == "Shenzhen"
    assert search.spelling_guess("shenzhou", {"place": [], "satellite": [sat]}) is None
    assert search.spelling_guess("shenzhou", {"place": []}) is not None
    assert search.spelling_guess("barcelna", {"place": [], "camera": [worded]}) is None
    assert search.spelling_guess("barcelna", {"place": [], "camera": [inside]}) is not None


def _place(name, kind, tier=search.TIER_PREFIX, importance=None, lat=1.0, lon=2.0):
    return {"kind": "place", "name": name, "tier": tier, "lat": lat, "lon": lon,
            "extra": {"type": kind, "importance": importance}}


def test_a_street_or_a_hamlet_of_the_misspelled_name_does_not_stop_the_guess():
    def guessed(*rows):
        return search.spelling_guess("Barcelna", {"place": list(rows)}) is not None

    # Measured 2026-11-30: "Cincinatti" is three streets in South America (importance 0.05),
    # "San Fransisco" a hamlet in Ecuador (0.13), "Philadelpia" a clinic in the Netherlands.
    assert guessed(_place("Barcelna", "residential", importance=0.05))
    assert guessed(_place("Barcelna", "hamlet", importance=0.13))
    assert guessed(_place("Barcelna", "clinic", tier=search.TIER_EXACT))
    assert guessed(_place("Barcelna Street", "residential"))
    assert guessed(_place("Barcelna Street", "town"))
    assert guessed(_place("Barcelna del Vergel", "village"))
    assert guessed(_place("Barcelna Park", "winter_sports", importance=0.39))
    assert guessed(_place("Barcelna", "quarter", importance=0.13))
    # Photon's first answer counts as exact whatever it is; a bakery is not the answer.
    assert guessed(_place("Angela's Panes", "bakery", tier=search.TIER_EXACT))
    # A town of that name, a place Nominatim rates, or a city under another name, is.
    assert not guessed(_place("Barcelna, Somewhere", "village"))
    assert not guessed(_place("Barcelna", "hamlet", importance=0.31))
    assert not guessed(_place("Barcelona de Arriba", "city", tier=search.TIER_EXACT))
    assert not guessed(_place("Barcelna", "locality"), _place("Barcelna", "Town"))


def test_an_airport_or_a_district_named_with_the_typed_word_is_not_a_misspelled_city(monkeypatch):
    # As if the list of what is spelled as meant did not hold the two names: the geocoder's
    # rows have to stop the guess by themselves. Photon's rows carry no importance.
    monkeypatch.setattr(search.citynames, "closest", search.citynames.nearest)

    def guess(typed, *rows):
        found = search.spelling_guess(typed, {"place": list(rows)})
        return found and found["name"]

    assert (guess("haneda"), guess("changi")) == ("Handa", "Changyi")
    assert guess("haneda", _place("Haneda Airport", "aerodrome", lat=35.55, lon=139.78)) is None
    assert guess("haneda", _place("Tokyo Haneda International Airport", "aerodrome")) is None
    assert guess("haneda", _place("Haneda", "suburb", tier=search.TIER_EXACT)) is None
    # A district: Nominatim's rating decides, and without one (Photon) the name does.
    assert guess("haneda", _place("Haneda", "quarter", importance=0.375)) is None
    assert guess("haneda", _place("Haneda", "quarter", importance=0.13)) == "Handa"
    assert guess("haneda", _place("Haneda", "quarter")) is None
    assert guess("haneda", _place("Haneda", "Neighbourhood")) is None
    # Only as the geocoder's first answer: Photon leads with a hamlet for "san fransisco"
    # and has quarters of that name further down. The rows arrive sorted by tier.
    hamlet = _place("Haneda", "hamlet")
    assert guess("haneda", hamlet, _place("Haneda", "quarter")) == "Handa"
    first = _place("Haneda", "quarter")
    first["extra"]["rank"], hamlet["extra"]["rank"] = 0, 1
    assert guess("haneda", hamlet, first) is None
    # An airport that is not named with the word says nothing about it.
    assert guess("haneda", _place("Chofu Airport", "aerodrome")) == "Handa"
    assert guess("haneda", _place("Haneda", "hamlet")) == "Handa"
    assert guess("haneda", _place("Haneda East", "suburb")) == "Handa"
    assert guess("changi", _place("Singapore Changi Airport", "aerodrome",
                                  tier=search.TIER_EXACT)) is None
    assert guess("changi", _place("Changi", "suburb")) is None
    # The word inside another word, or on a street or a shop, is not that.
    assert guess("haneda", _place("Kohaneda", "suburb")) == "Handa"
    assert guess("haneda", _place("Haneda Street", "residential")) == "Handa"
    assert guess("haneda", _place("Haneda Sushi", "restaurant", tier=search.TIER_EXACT)) == "Handa"


def test_the_guess_takes_the_place_of_the_geocoders_row_for_the_same_city():
    clinic = _place("Philadelpia", "clinic", tier=search.TIER_EXACT, lat=52.7, lon=5.75)
    city = _place("Philadelphia", "city", tier=search.TIER_OTHER, lat=39.95, lon=-75.16)
    other = _place("Philadelphia", "locality", tier=search.TIER_OTHER, lat=-26.0, lon=28.0)
    groups = {"place": [clinic, city, other], "camera": []}
    assert search.lead_with_guess("philadelpia", groups) is True
    names = [(r["name"], bool(r["extra"].get("guess"))) for r in groups["place"]]
    assert names == [("Philadelphia", True), ("Philadelpia", False), ("Philadelphia", False)]
    assert groups["place"][2] is other
    # "New York" from the geocoder is the guess's "New York City".
    york = _place("New York", "city", tier=search.TIER_OTHER, lat=40.71, lon=-74.0)
    groups = {"place": [_place("New Yrok Deli", "deli"), york]}
    assert search.lead_with_guess("new yrok", groups) is True
    assert [r["name"] for r in groups["place"]] == ["New York City", "New Yrok Deli"]
    # Nothing to guess: the list is left as it was.
    groups = {"place": [clinic]}
    assert search.lead_with_guess("zzqxj", groups) is False and groups["place"] == [clinic]


def citynames_closest(typed):
    from sda import citynames

    return citynames.closest(typed)


def test_spelling_guess_reads_every_kind_for_an_exact_answer():
    place = {"kind": "place", "tier": search.TIER_PREFIX, "lat": 39.7, "lon": -95.4}
    peak = {"kind": "peak", "tier": search.TIER_EXACT, "lat": 27.98, "lon": 86.92}
    assert search.spelling_guess("barcelna", {"place": [place]})["name"] == "Barcelona"
    assert search.spelling_guess("barcelna", {"place": [place], "peak": [peak]}) is None
    assert search.spelling_guess("barcelona", {"place": [place]}) is None
    assert search.spelling_guess("zzqxj", {"place": []}) is None
    near = {"kind": "place", "tier": search.TIER_OTHER, "lat": 41.5, "lon": 2.0}
    assert search.spelling_guess("barcelna", {"place": [near]}) is None
    no_position = {"kind": "place", "tier": search.TIER_OTHER, "lat": None, "lon": None}
    assert search.spelling_guess("barcelna", {"place": [no_position]}) is not None
