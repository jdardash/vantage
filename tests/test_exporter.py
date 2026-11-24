"""Tests for track and layer export (task B13).

Offline: every upstream (USGS, FIRMS, GeoConfirmed, Wikipedia) is faked, the track
archive lives in a temporary folder, aircraft come from adsb.lol-shaped records.
"""

from __future__ import annotations

import csv
import io
import json
import time
import xml.etree.ElementTree as ET
from datetime import UTC, datetime

import pytest
from fastapi.testclient import TestClient

import sda.aviation as av
import sda.conflict as cf
import sda.routes.worldview as wv
from sda import exporter, trackstore, vesselinfo
from sda.api import app, store
from sda.models import TLERecord

client = TestClient(app)
KML = "{http://www.opengis.net/kml/2.2}"
GX = "{http://www.google.com/kml/ext/2.2}"
GPX = "{http://www.topografix.com/GPX/1/1}"
EUROPE = {"south": 40.0, "west": 0.0, "north": 60.0, "east": 20.0}


@pytest.fixture(autouse=True)
def clean(monkeypatch):
    monkeypatch.delenv(trackstore.DIR_ENV, raising=False)
    monkeypatch.delenv("AISSTREAM_API_KEY", raising=False)
    trackstore.reset()
    av.reset_state()
    vesselinfo.reset()
    monkeypatch.setattr(wv, "_FLIGHTS_CACHE", None)
    wv._ais_vessels().clear()
    yield
    trackstore.reset()
    av.reset_state()
    vesselinfo.reset()
    wv._ais_vessels().clear()


@pytest.fixture
def archive(tmp_path, monkeypatch):
    monkeypatch.setenv(trackstore.DIR_ENV, str(tmp_path))
    s = trackstore.store()
    assert s is not None
    return s


def fix(hex_id: str, t: float, lat: float, lon: float, alt: float = 10000.0) -> dict:
    return {"hex": hex_id, "t": t, "lat": lat, "lon": lon, "alt_m": alt, "spd": 450.0,
            "hdg": 90.0, "ground": False}


def adsb(hex_id: str, lat: float, lon: float, flags: int = 0, flight: str = "TEST1") -> dict:
    return {"hex": hex_id, "lat": lat, "lon": lon, "dbFlags": flags, "alt_baro": 30000,
            "gs": 420, "track": 80.0, "flight": flight, "r": "D-ABCD", "t": "A320"}


def get(path: str, **params) -> tuple[int, str, dict]:
    r = client.get(path, params=params)
    return r.status_code, r.text, dict(r.headers)


def notes_of(headers: dict) -> list[str]:
    return json.loads(headers["x-export-notes"])


# ---------------------------------------------------------------------------
# The five plan tests
# ---------------------------------------------------------------------------


def test_kml_gx_track_order(archive):
    now = time.time()
    t0 = int(now) - 3600
    # Written out of order; the file must play oldest first.
    archive.import_rows("ac", [fix("3c6444", t0 + 600, 50.2, 8.2, 10500.0),
                               fix("3c6444", t0, 50.0, 8.0, 10000.0),
                               fix("3c6444", t0 + 300, 50.1, 8.1, 10200.0)], src="adsb.lol")
    archive.flush()
    status, body, headers = get("/api/export/track/ac/3c6444", start=t0 - 60, end=now,
                                format="kml")
    assert status == 200
    assert headers["content-type"].startswith("application/vnd.google-earth.kml+xml")
    assert "attachment" in headers["content-disposition"]
    root = ET.fromstring(body)
    tracks = root.findall(f".//{GX}Track")
    assert len(tracks) == 1
    children = list(tracks[0])
    tags = [c.tag for c in children]
    assert tags[0] == f"{KML}altitudeMode" and children[0].text == "absolute"
    whens = [i for i, t in enumerate(tags) if t == f"{KML}when"]
    coords = [i for i, t in enumerate(tags) if t == f"{GX}coord"]
    assert len(whens) == len(coords) == 3
    assert max(whens) < min(coords)  # every when, then every coord, in matching order
    times = [children[i].text for i in whens]
    assert times == sorted(times)
    assert times[0] == datetime.fromtimestamp(t0, tz=UTC).strftime("%Y-%m-%dT%H:%M:%SZ")
    first = children[coords[0]].text.split()
    assert [float(x) for x in first] == [8.0, 50.0, 10000.0]
    assert headers["x-export-count"] == "1"


def test_csv_header(archive):
    now = time.time()
    t0 = int(now) - 1800
    archive.import_rows("ac", [fix("3c6444", t0, 50.0, 8.0), fix("3c6444", t0 + 120, 50.1, 8.1)],
                        src="adsb.lol")
    archive.flush()
    status, body, headers = get("/api/export/track/ac/3c6444", start=t0 - 60, end=now,
                                format="csv")
    assert status == 200 and headers["content-type"].startswith("text/csv")
    lines = body.splitlines()
    assert lines[0] == ",".join(exporter.CSV_COLUMNS)
    rows = list(csv.DictReader(io.StringIO("\n".join(ln for ln in lines
                                                       if not ln.startswith("#")))))
    assert len(rows) == 2
    assert rows[0]["unix_t"] == str(t0) and rows[0]["lat"] == "50.00000"
    assert rows[0]["layer"] == "aircraft track" and rows[0]["id"] == "3c6444"
    assert all(r["source"] and r["licence"] for r in rows)


def _fake_upstreams(monkeypatch):
    async def quakes():
        return {"earthquakes": [
            {"id": "us7000abcd", "magnitude": 4.6, "place": "10 km N of Somewhere",
             "time": "2026-11-24 08:15 UTC", "title": "M 4.6 - 10 km N of Somewhere",
             "lon": 10.0, "lat": 45.0, "depth_km": 12.0},
            {"id": "us7000far", "magnitude": 5.0, "place": "Pacific",
             "time": "2026-11-24 09:00 UTC",
             "title": "M 5.0 - Pacific", "lon": -150.0, "lat": 0.0, "depth_km": 30.0},
        ], "count": 2}

    async def fires(**kw):
        return {"fires": [{"lat": 41.0, "lon": 2.0, "brightness_k": 330.1, "frp_mw": 12.5,
                           "confidence": "n", "acq_date": "2026-11-24", "acq_time": "0130",
                           "daynight": "N", "satellite": "N"}], "count": 1,
                "key_configured": True, "source": "NASA FIRMS VIIRS_SNPP_NRT"}

    async def events():
        return {"events": [{"id": "abcdef12-0000", "date": "2026-11-20", "conflict": "World",
                            "conflict_name": "Elsewhere", "faction": "Unknown", "media": "video",
                            "lat": 48.0, "lon": 16.0, "place": "Test town", "title": "Strike",
                            "url": "https://geoconfirmed.org/world/abcdef12-0000",
                            "sources": ["https://example.org/post/1"]}],
                "error": ""}

    theatre = cf.Theatre("testland", "Testland", "Module:Testland detailed map", 52.0, 12.0, 600)

    async def control(slug):
        return {"theatre": slug, "error": "", "legend": [{"party": "Side A", "color": "red"}],
                "marks": [{"lat": 52.1, "lon": 12.1, "name": "Village", "kind": "control",
                           "p": [0]}],
                "revid": 123, "revised_at": "2026-11-01T00:00:00Z",
                "url": "https://en.wikipedia.org/w/index.php?title=Module:Testland&oldid=123"}

    monkeypatch.setattr(wv, "proxy_earthquakes", quakes)
    monkeypatch.setattr(wv, "proxy_fires", fires)
    monkeypatch.setattr(cf, "geoconfirmed_events", events)
    monkeypatch.setattr(cf, "control_map", control)
    monkeypatch.setattr(cf, "THEATRES", (theatre,))


def _fill_live(monkeypatch):
    now = time.time()
    av.ingest({"ac": [adsb("3c6444", 50.0, 8.0), adsb("3c6555", 51.0, 9.0, flags=8, flight="VIP1"),
                      adsb("3c6666", 52.0, 10.0, flags=4, flight="VIP2"),
                      adsb("a00001", 30.0, -90.0)]}, now_s=now)
    monkeypatch.setenv("AISSTREAM_API_KEY", "test-key")
    wv._ais_vessels()["244660000"] = {
        "mmsi": "244660000", "name": "TEST SHIP", "lat": 52.5, "lon": 4.0, "sog_kn": 11.2,
        "cog_deg": 270.0, "heading_deg": 268, "nav_status": 0, "time_utc": "", "received": now}
    fields = list(wv.FLIGHT_FIELDS)
    row = [None] * len(fields)
    row[fields.index("icao24")], row[fields.index("lat")], row[fields.index("lon")] = \
        "4ca123", 49.0, 5.0
    monkeypatch.setattr(wv, "_FLIGHTS_CACHE", (time.monotonic(),
                                               {"fields": fields, "rows": [row], "count": 1}))


def test_geojson_valid(monkeypatch):
    _fake_upstreams(monkeypatch)
    _fill_live(monkeypatch)
    status, body, headers = get("/api/export/view",
                                layers="aircraft,vessels,quakes,fires,conflict",
                                format="geojson", **EUROPE)
    assert status == 200 and headers["content-type"].startswith("application/geo+json")
    doc = json.loads(body)
    assert doc["type"] == "FeatureCollection"
    assert isinstance(doc["features"], list) and doc["features"]
    layers = {f["properties"]["layer"] for f in doc["features"]}
    assert layers == {"aircraft", "vessels", "quakes", "fires", "conflict events",
                      "control of settlements"}
    for f in doc["features"]:
        assert f["type"] == "Feature"
        g = f["geometry"]
        assert g["type"] in ("Point", "LineString")
        lon, lat = g["coordinates"][:2]
        assert -180 <= lon <= 180 and -90 <= lat <= 90
        assert EUROPE["south"] <= lat <= EUROPE["north"]  # nothing outside the view
    assert headers["x-export-count"] == str(len(doc["features"]))


def test_export_skips_private(monkeypatch, archive):
    _fill_live(monkeypatch)
    status, body, headers = get("/api/export/view", layers="aircraft", format="geojson",
                                **EUROPE)
    assert status == 200
    doc = json.loads(body)
    ids = {f["properties"]["id"] for f in doc["features"]}
    assert ids == {"3c6444"}
    assert "2 aircraft withheld at their owners' request" in doc["notes"]
    # The OpenSky-only aircraft: its source forbids passing it on, its privacy unconfirmed.
    assert ("1 aircraft withheld because adsb.lol has not confirmed it is not private"
            in doc["notes"])
    assert doc["withheld"] == {"private": 2, "unconfirmed": 1}
    assert "VIP1" not in body and "VIP2" not in body and "3c6555" not in body
    assert "2 aircraft withheld at their owners' request" in notes_of(headers)
    # The track of a private aircraft is never exported, even if rows were written.
    now = int(time.time())
    archive.import_rows("ac", [fix("3c6555", now - 600, 51.0, 9.0)], src="adsb.lol")
    archive.flush()
    for fmt in exporter.FORMATS:
        status, body, headers = get("/api/export/track/ac/3c6555", format=fmt)
        assert status == 200 and headers["x-export-count"] == "0"
        assert "1 aircraft withheld at their owners' request" in body
        assert "<gx:coord>" not in body and "<trkpt" not in body


def test_licence_fields_present(monkeypatch):
    _fake_upstreams(monkeypatch)
    _fill_live(monkeypatch)
    q = dict(layers="aircraft,vessels,quakes,fires,conflict", **EUROPE)
    doc = json.loads(get("/api/export/view", format="geojson", **q)[1])
    for f in doc["features"]:
        assert f["properties"]["source"].strip(), f
        assert f["properties"]["licence"].strip(), f
    excluded = {e["source"] for e in doc["excluded_sources"]}
    assert {"OpenSky Network", "DeepStateMap", "ACLED"} <= excluded
    assert any("DeepStateMap's licence forbids" in n for n in doc["notes"])

    rows = [r for r in csv.DictReader(io.StringIO(
        "\n".join(ln for ln in get("/api/export/view", format="csv", **q)[1].splitlines()
                  if not ln.startswith("#"))))]
    assert rows and all(r["source"] and r["licence"] for r in rows)

    root = ET.fromstring(get("/api/export/view", format="kml", **q)[1])
    placemarks = root.findall(f".//{KML}Placemark")
    assert len(placemarks) == len(doc["features"])
    for pm in placemarks:
        data = {d.get("name"): d.find(f"{KML}value").text for d in pm.iter(f"{KML}Data")}
        assert data.get("source") and data.get("licence")

    gpx = ET.fromstring(get("/api/export/view", format="gpx", **q)[1])
    wpts = gpx.findall(f"{GPX}wpt")
    assert len(wpts) == len(doc["features"])
    for w in wpts:
        assert w.find(f"{GPX}src").text
        assert w.find(f"{GPX}extensions/{{urn:vantage:export:1}}licence").text
    assert "DeepStateMap" in gpx.find(f"{GPX}metadata/{GPX}desc").text


# ---------------------------------------------------------------------------
# More
# ---------------------------------------------------------------------------


def test_opensky_fixes_left_out_of_a_track(archive):
    now = int(time.time())
    archive.record_aircraft(trackstore.from_opensky(
        [["3c6444", "DLH1", "Germany", now - 900, now - 900, 8.0, 50.0, 10000.0, False, 230.0,
          90.0, 0.0, None, 10100.0, "1000", False, 0]]))
    av.ingest({"ac": [adsb("3c6444", 50.2, 8.2)]}, now_s=now)  # archived as adsb.lol
    archive.import_rows("ac", [fix("3c6444", now - 300, 50.1, 8.1)], src="adsb.lol")
    archive.flush()
    rows = trackstore.track("ac", "3c6444", 0, now, sources=True)
    assert [r["src"] for r in rows] == ["opensky", "adsb.lol", "adsb.lol"]
    status, body, headers = get("/api/export/track/ac/3c6444", start=now - 3600, end=now,
                                format="geojson")
    doc = json.loads(body)
    assert doc["features"][0]["properties"]["fixes"] == 2
    assert doc["features"][0]["geometry"]["coordinates"][0][:2] == [8.1, 50.1]
    assert "1 OpenSky Network fixes left out." in doc["notes"]
    assert any(e["source"] == "OpenSky Network" for e in doc["excluded_sources"])


def test_only_opensky_aircraft_is_unconfirmed(archive):
    now = int(time.time())
    archive.record_aircraft(trackstore.from_opensky(
        [["4ca123", "RYR1", "Ireland", now - 600, now - 600, 5.0, 49.0, 9000.0, False, 220.0,
          10.0, 0.0, None, 9100.0, "1000", False, 0]]))
    archive.flush()
    _status, body, headers = get("/api/export/track/ac/4ca123", start=now - 3600, end=now,
                                 format="csv")
    assert headers["x-export-count"] == "0"
    assert "1 aircraft withheld because adsb.lol has not confirmed it is not private" in body


def test_archive_box_export(archive):
    now = int(time.time())
    av.ingest({"ac": [adsb("3c6444", 50.0, 8.0)]}, now_s=now)
    archive.import_rows("ac", [fix("3c6444", now - 600, 50.0, 8.0),
                               fix("3c6444", now - 300, 50.1, 8.3)], src="adsb.lol")
    archive.record_ships([{"mmsi": "244660000", "t": now - 500, "lat": 52.0, "lon": 4.0,
                           "sog_kn": 10.0, "hdg": 90.0}])
    archive.flush()
    status, body, _h = get("/api/export/tracks", kind="ac", start=now - 3600, end=now,
                           format="gpx", **EUROPE)
    assert status == 200
    gpx = ET.fromstring(body)
    pts = gpx.findall(f"{GPX}trk/{GPX}trkseg/{GPX}trkpt")
    # Two imported fixes and the live one the adsb.lol feed archived.
    assert len(pts) == 3 and pts[0].find(f"{GPX}ele").text == "10000.0"
    status, body, _h = get("/api/export/tracks", kind="ship", start=now - 3600, end=now,
                           format="geojson", **EUROPE)
    doc = json.loads(body)
    assert doc["features"][0]["properties"]["id"] == "244660000"
    assert "AISStream" in doc["features"][0]["properties"]["source"]
    assert get("/api/export/tracks", kind="ac", start=0, end=now)[0] == 422


def test_archive_off_says_so():
    status, body, headers = get("/api/export/track/ac/3c6444", format="kml")
    assert status == 200 and headers["x-export-count"] == "0"
    assert trackstore.OFF_NOTE in notes_of(headers)


def test_satellite_path_kml():
    iss = TLERecord(
        norad_id=25544, name="ISS (ZARYA)",
        line1="1 25544U 98067A   24045.51782528  .00012516  00000+0  22596-3 0  9997",
        line2="2 25544  51.6412 210.9280 0004885 231.2372 247.0342 15.49584387440014",
        epoch=datetime(2024, 2, 14, 12, 25, 40, tzinfo=UTC))
    old = store.get(25544)
    store.upsert(iss)
    try:
        start = datetime(2024, 2, 14, 12, 0, tzinfo=UTC).timestamp()
        status, body, headers = get("/api/export/track/sat/25544", start=start,
                                    end=start + 5400, format="kml")
    finally:
        if old is not None:
            store.upsert(old)
        else:
            store.remove(25544)
    assert status == 200
    root = ET.fromstring(body)
    coords = [c.text.split() for c in root.iter(f"{GX}coord")]
    assert len(coords) == 181  # 90 minutes every 30 s
    alts = [float(c[2]) for c in coords]
    assert min(alts) > 380_000 and max(alts) < 450_000
    lats = [float(c[1]) for c in coords]
    assert max(abs(x) for x in lats) < 52.0  # the inclination bounds the ground path


def test_bad_requests():
    assert get("/api/export/track/ac/3c6444", format="shp")[0] == 422
    assert get("/api/export/track/ac/zzz")[0] == 422
    assert get("/api/export/track/boat/1")[0] == 422
    assert get("/api/export/view", layers="cameras")[0] == 422
    assert get("/api/export/view", layers="aircraft", south=10, north=0)[0] == 422


def test_a_failed_layer_is_a_sentence(monkeypatch):
    async def broken():
        raise RuntimeError("down")

    monkeypatch.setattr(wv, "proxy_earthquakes", broken)
    status, body, headers = get("/api/export/view", layers="quakes", format="csv")
    assert status == 200
    assert "quakes: did not load (RuntimeError)." in notes_of(headers)


def test_antimeridian_box():
    assert exporter.in_box(10.0, 179.5, (0.0, 170.0, 20.0, -170.0))
    assert exporter.in_box(10.0, -179.5, (0.0, 170.0, 20.0, -170.0))
    assert not exporter.in_box(10.0, 0.0, (0.0, 170.0, 20.0, -170.0))
