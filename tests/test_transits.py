"""Tests for sda.transits: Sun and Moon positions, transit search, centre line (task B15).

Offline. The Moon is checked against Meeus's worked example 47.a and, with the Sun, against
the 2027-08-02 total eclipse at Luxor. The search is checked three ways: a synthetic object
placed exactly in front of the body, offset observers either side of the computed path
width, and real SGP4 (the fixture ISS element set) at ground points built independently
from the line through the body's centre and the satellite.
"""

from __future__ import annotations

import math
from datetime import UTC, datetime, timedelta, timezone

import numpy as np
import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

from sda import transits as T
from sda.demo_tles import DEMO_TLE_TEXT
from sda.passes import (
    EARTH_ROTATION_RAD_S,
    Observer,
    earth_fixed_to_eci,
    eci_to_earth_fixed,
    gmst_rad,
)
from sda.propagator import build_satrec, datetime_to_jd
from sda.routes import transits as transit_routes
from sda.tle_store import TLEStore

LUXOR = Observer(name="Luxor", latitude_deg=25.69, longitude_deg=32.64, altitude_km=0.08)


def _iss():
    store = TLEStore()
    store.load_from_text(DEMO_TLE_TEXT)
    tle = store.get(25544)
    assert tle is not None
    return tle


def _observer_eci(observer: Observer, when: datetime) -> np.ndarray:
    return earth_fixed_to_eci(observer.earth_fixed_position_km(), gmst_rad(when))


def _topocentric(body: str, observer: Observer, when: datetime) -> np.ndarray:
    return T.body_position_eci_km(body, when) - _observer_eci(observer, when)


def _angle(a: np.ndarray, b: np.ndarray) -> float:
    return math.degrees(math.atan2(np.linalg.norm(np.cross(a, b)), float(a @ b)))


def _highest(body: str, observer: Observer, day: datetime) -> datetime:
    """The hour of ``day`` with the body highest in the observer's sky."""
    up = T._enu_basis(observer.latitude_deg, observer.longitude_deg)[2]
    best, best_el = day, -90.0
    for h in range(24):
        when = day + timedelta(hours=h)
        rel = eci_to_earth_fixed(_topocentric(body, observer, when), gmst_rad(when))
        el = math.degrees(math.asin(float(rel @ up) / float(np.linalg.norm(rel))))
        if el > best_el:
            best, best_el = when, el
    assert best_el > 30.0
    return best


# Topocentric Sun and Moon from the vendored astronomy-engine 2.1.19 (tests/data/astronomy-engine),
# not from this code: Equator(body, time, observer, ofdate=true, aberration=true) then
# Horizon(time, observer, ra, dec) with no refraction, azimuth and altitude in degrees.
# Observer, latitude, longitude, height m, UTC instant, body, azimuth, altitude.
ASTRONOMY_ENGINE_TOPOCENTRIC = [
    ("Luxor", 25.69, 32.64, 80, "2027-08-02T10:05:00Z", "sun", 195.5985, 81.7864),
    ("Luxor", 25.69, 32.64, 80, "2027-08-02T10:05:00Z", "moon", 195.5987, 81.7889),
    ("London", 51.48, 0.0, 20, "2026-03-22T12:00:00Z", "sun", 177.7905, 39.2424),
    ("London", 51.48, 0.0, 20, "2026-03-22T12:00:00Z", "moon", 114.5001, 44.3571),
    ("London", 51.48, 0.0, 20, "2026-03-22T23:00:00Z", "sun", 339.3022, -35.7255),
    ("London", 51.48, 0.0, 20, "2026-03-22T23:00:00Z", "moon", 303.5707, 3.3906),
    ("Sydney", -33.87, 151.21, 40, "2026-07-01T02:00:00Z", "sun", 359.7179, 33.0143),
    ("Sydney", -33.87, 151.21, 40, "2026-07-01T02:00:00Z", "moon", 193.7342, -30.6129),
    ("Sydney", -33.87, 151.21, 40, "2026-07-01T10:30:00Z", "sun", 270.9309, -43.3208),
    ("Sydney", -33.87, 151.21, 40, "2026-07-01T10:30:00Z", "moon", 100.6607, 28.4154),
    ("Denver", 39.74, -104.99, 1600, "2026-12-14T19:00:00Z", "sun", 181.3556, 27.004),
    ("Denver", 39.74, -104.99, 1600, "2026-12-14T19:00:00Z", "moon", 116.9703, 9.9022),
    ("Denver", 39.74, -104.99, 1600, "2026-12-15T03:00:00Z", "sun", 270.0914, -38.2605),
    ("Denver", 39.74, -104.99, 1600, "2026-12-15T03:00:00Z", "moon", 235.8711, 18.6061),
]


@pytest.mark.parametrize(
    "row", ASTRONOMY_ENGINE_TOPOCENTRIC, ids=lambda r: f"{r[0]}-{r[4]}-{r[5]}"
)
def test_topocentric_sun_and_moon_match_astronomy_engine(row):
    """An outside reference: the directions agree to the accuracy the answer claims."""
    name, lat, lon, h_m, iso, body, az_ref, el_ref = row
    observer = Observer(name=name, latitude_deg=lat, longitude_deg=lon, altitude_km=h_m / 1000)
    when = datetime.fromisoformat(iso)
    rel = eci_to_earth_fixed(_topocentric(body, observer, when), gmst_rad(when))
    ours = T._enu_basis(lat, lon) @ rel
    az, el = math.radians(az_ref), math.radians(el_ref)
    ref = np.array([math.cos(el) * math.sin(az), math.cos(el) * math.cos(az), math.sin(el)])
    claimed = 0.01 if body == "sun" else 0.003  # the ACCURACY sentence's figures
    assert _angle(ours, ref) < claimed, (_angle(ours, ref), body, name, iso)


def _straight_line(observer: Observer, body: str, t0: datetime, range_km: float, speed: float):
    """An object exactly in front of the body's centre at t0, moving straight across it."""
    jd0, fr0 = datetime_to_jd(t0)
    toward = _topocentric(body, observer, t0)
    toward = toward / np.linalg.norm(toward)
    across = np.cross(toward, [0.0, 0.0, 1.0])
    across /= np.linalg.norm(across)
    anchor = _observer_eci(observer, t0) + range_km * toward

    def positions(jd: np.ndarray, fr: np.ndarray) -> np.ndarray:
        s = ((jd - jd0) + (fr - fr0)) * 86400.0
        return anchor[None, :] + (speed * s)[:, None] * across[None, :]

    return positions, toward, across


def test_moon_matches_meeus_example_47a():
    # Meeus, Astronomical Algorithms 2nd ed., example 47.a: 1992 April 12, 0h TD.
    t = (2448724.5 - 2451545.0) / 36525.0
    lon, lat, dist = T.moon_ecliptic_of_date(t)
    assert lon == pytest.approx(133.162655, abs=2e-6)
    assert lat == pytest.approx(-3.229126, abs=2e-6)
    assert dist == pytest.approx(368409.7, abs=0.1)


def test_sun_and_moon_line_up_at_luxor_on_2027_08_02():
    # Total solar eclipse; astronomy-engine 2.1.19 puts Luxor's maximum at 10:05:07.6 UTC.
    when = datetime(2027, 8, 2, 10, 5, 8, tzinfo=UTC)
    sun = _topocentric("sun", LUXOR, when)
    moon = _topocentric("moon", LUXOR, when)
    assert _angle(sun, moon) < 0.01
    moon_r = math.degrees(math.asin(T.MOON_RADIUS_KM / np.linalg.norm(moon)))
    sun_r = math.degrees(math.asin(T.SUN_RADIUS_KM / np.linalg.norm(sun)))
    assert moon_r > sun_r  # total, not annular


def test_gmst_array_matches_passes():
    when = datetime(2026, 11, 23, 18, 30, 12, tzinfo=UTC)
    jd, fr = datetime_to_jd(when)
    got = T.gmst_rad_array(np.array([jd]), np.array([fr]))[0]
    assert got == pytest.approx(gmst_rad(when), abs=1e-12)


@pytest.mark.parametrize("body", ["sun", "moon"])
def test_transit_geometry_synthetic(body):
    t0 = _highest(body, LUXOR, datetime(2026, 6, 21, tzinfo=UTC)) + timedelta(seconds=17.25)
    positions, toward, across = _straight_line(LUXOR, body, t0, 420.0, 7.66)
    events = T.find_transits(positions, LUXOR, t0 - timedelta(seconds=300), 600 / 86400, body)
    transits = [e for e in events if e["kind"] == "transit"]
    assert len(transits) == 1
    ev = transits[0]
    assert abs((datetime.fromisoformat(ev["t"]) - t0).total_seconds()) < 0.01
    assert ev["sep_deg"] < 0.001
    # The disc is crossed at the relative rate, the object's speed less the site's own.
    site_v = np.cross([0.0, 0.0, EARTH_ROTATION_RAD_S], _observer_eci(LUXOR, t0))
    rel_v = 7.66 * across - site_v
    rel_perp = np.linalg.norm(rel_v - (rel_v @ toward) * toward)
    expected = 2.0 * 420.0 * math.tan(math.radians(ev["body_radius_deg"])) / rel_perp
    assert ev["duration_s"] == pytest.approx(expected, rel=0.03)
    assert ev["centreline_km"] < 0.05


def _shift(observer: Observer, east_km: float, north_km: float) -> Observer:
    lat = observer.latitude_deg + north_km / 111.2
    per_deg_lon = 111.2 * math.cos(math.radians(observer.latitude_deg))
    lon = observer.longitude_deg + east_km / per_deg_lon
    return Observer(latitude_deg=lat, longitude_deg=lon, altitude_km=observer.altitude_km)


def _east_north(observer: Observer, lat: float, lon: float) -> np.ndarray:
    return np.array([
        (lon - observer.longitude_deg) * 111.2 * math.cos(math.radians(observer.latitude_deg)),
        (lat - observer.latitude_deg) * 111.2,
    ])


def test_centreline_width():
    t0 = _highest("sun", LUXOR, datetime(2026, 6, 21, tzinfo=UTC))
    positions, _, _ = _straight_line(LUXOR, "sun", t0, 420.0, 7.66)
    start, span = t0 - timedelta(seconds=300), 600 / 86400
    ev = T.find_transits(positions, LUXOR, start, span, "sun")[0]
    width = ev["path_width_km"]
    # At least the disc's width at 420 km, a little more off the zenith.
    floor = 2.0 * 420.0 * math.tan(math.radians(ev["body_radius_deg"]))
    assert floor * 0.98 <= width <= floor * 1.5
    # Every centre line point lies within 50 km of the observer.
    pts = [_east_north(LUXOR, la, lo) for la, lo in ev["centreline"]]
    assert len(pts) > 5
    assert max(float(np.hypot(*p)) for p in pts) <= T.CENTRELINE_REACH_KM + 0.5
    # Step across the track: inside half the width still a transit, outside it a near miss.
    track = pts[-1] - pts[0]
    normal = np.array([-track[1], track[0]]) / np.hypot(*track)
    for frac, kind in ((0.4, "transit"), (0.6, "near_miss")):
        for sign in (1, -1):
            site = _shift(LUXOR, *(sign * frac * width * normal))
            got = T.find_transits(positions, site, start, span, "sun")
            assert [e["kind"] for e in got] == [kind], (frac, sign, got)
            assert got[0]["centreline_km"] == pytest.approx(frac * width, rel=0.05)


def _ground_point(tle, body: str, when: datetime) -> tuple[float, float] | None:
    """Where the line from the body's centre through the satellite meets the ellipsoid."""
    jd, fr = datetime_to_jd(when)
    err, r, _ = build_satrec(tle).sgp4(jd, fr)
    assert err == 0
    sat = np.array(r)
    line = sat - T.body_position_eci_km(body, when)
    gmst = gmst_rad(when)
    p = eci_to_earth_fixed(sat, gmst)
    d = eci_to_earth_fixed(line / np.linalg.norm(line), gmst)
    a = 6378.135
    b = a * (1.0 - 1.0 / 298.26)
    scale = np.array([1 / a, 1 / a, 1 / b])
    ps, ds = p * scale, d * scale
    qa, qb, qc = ds @ ds, 2 * ps @ ds, ps @ ps - 1
    disc = qb * qb - 4 * qa * qc
    if disc < 0:
        return None
    k = (-qb - math.sqrt(disc)) / (2 * qa)
    if k <= 0:
        return None
    lat, lon, _ = T.earth_fixed_to_geodetic(p + k * d)
    return lat, lon


@pytest.mark.parametrize("body", ["sun", "moon"])
def test_sgp4_transit_found_where_the_line_meets_the_ground(body):
    tle = _iss()
    checked = 0
    for quarter in range(4, 60, 3):
        when = tle.epoch + timedelta(hours=quarter / 4)
        point = _ground_point(tle, body, when)
        if point is None:
            continue
        got = T.transits(tle, point[0], point[1], 0.0, days=0.5 / 24, body=body,
                         start=when - timedelta(minutes=15))
        hits = [e for e in got["transits"] if e["kind"] == "transit"]
        assert len(hits) == 1, (when, got["transits"])
        assert abs((datetime.fromisoformat(hits[0]["t"]) - when).total_seconds()) < 0.01
        assert hits[0]["centreline_km"] < 0.1
        assert 0.3 < hits[0]["duration_s"] < 6.0
        assert 2.0 < hits[0]["path_width_km"] < 25.0
        checked += 1
        if checked == 3:
            break
    assert checked == 3


def test_answer_names_the_tle_epoch_and_accuracy():
    tle = _iss()
    got = T.transits(tle, 51.48, 0.0, 20.0, days=1, body="moon", start=tle.epoch)
    assert got["tle_epoch"].startswith("2026-03-22T03:54")
    assert "TLE" in got["accuracy"] and "fresh" in got["accuracy"]
    assert got["warning"] is None
    assert "UT1 is taken as UTC" in got["accuracy"]
    late = T.transits(tle, 51.48, 0.0, 20.0, days=1, body="sun",
                      start=tle.epoch + timedelta(days=200))
    assert late["tle_age_days"] == pytest.approx(200.0, abs=0.01)
    # the warning names the far end of the window, not its start
    assert "201.0 days before the end of this search (2026-10-09T03:54" in late["warning"]
    assert all(ev["stale"] for ev in late["transits"])
    before = T.transits(tle, 51.48, 0.0, 20.0, days=2, body="sun",
                        start=tle.epoch - timedelta(days=10))
    assert "10.0 days after the start of this search" in before["warning"]
    for ev in got["transits"]:
        assert ev["sep_deg"] < T.NEAR_MISS_DEG
        assert ev["sat_el_deg"] >= 0 and ev["body_el_deg"] >= 0
        assert "tle_age_days" in ev and ev["stale"] is False


def test_events_far_from_the_epoch_are_indicative_not_transits():
    """Over 14 days from the element set's epoch nothing is called a transit."""
    tle = _iss()
    # a transit at a ray-built ground point 15 days out is found, and labelled indicative
    when = tle.epoch + timedelta(days=15)
    for minutes in range(0, 24 * 60, 7):
        point = _ground_point(tle, "sun", when + timedelta(minutes=minutes))
        if point is not None:
            at = when + timedelta(minutes=minutes)
            break
    else:
        pytest.fail("no sunlit ground point in a day")
    got = T.transits(tle, point[0], point[1], 0.0, days=0.5 / 24, body="sun",
                     start=at - timedelta(minutes=15))
    hits = [e for e in got["transits"] if e["geometric_kind"] == "transit"]
    assert len(hits) == 1 and hits[0]["kind"] == "indicative"
    # the same construction within a day of the epoch keeps the plain label
    for minutes in range(60, 24 * 60, 7):
        close = tle.epoch + timedelta(minutes=minutes)
        fresh_point = _ground_point(tle, "sun", close)
        if fresh_point is not None:
            break
    else:
        pytest.fail("no sunlit ground point in the epoch's day")
    near = T.transits(tle, fresh_point[0], fresh_point[1], 0.0, days=0.5 / 24, body="sun",
                      start=close - timedelta(minutes=15))
    assert near["transits"], "a ray-built point near the epoch must give an event"
    assert [e["kind"] for e in near["transits"]].count("transit") == 1
    assert all(e["kind"] == e["geometric_kind"] for e in near["transits"])


def test_an_offset_start_is_the_same_instant_as_utc(monkeypatch):
    """start=...-05:00 and the same instant in Z give identical UTC event times."""
    tle = _iss()
    utc_start = datetime(2026, 3, 22, 8, 30, tzinfo=UTC)
    offset = utc_start.astimezone(timezone(timedelta(hours=-5)))
    assert offset.isoformat() == "2026-03-22T03:30:00-05:00"
    point = _ground_point(tle, "sun", utc_start + timedelta(minutes=10))
    lat, lon = point if point is not None else (40.0, -75.0)
    a = T.transits(tle, lat, lon, 0.0, days=1, body="sun", start=utc_start)
    b = T.transits(tle, lat, lon, 0.0, days=1, body="sun", start=offset)
    assert a["transits"], "the fixture should give at least one event"
    assert [e["t"] for e in a["transits"]] == [e["t"] for e in b["transits"]]
    assert all(e["t"].endswith("+00:00") for e in b["transits"])
    assert a["from"] == b["from"] == "2026-03-22T08:30:00+00:00"
    client = _client(monkeypatch)
    params = {"norad": 25544, "lat": lat, "lon": lon, "days": 1, "body": "sun"}
    z = client.get("/api/transits", params={**params, "start": "2026-03-22T08:30:00Z"})
    minus5 = client.get("/api/transits", params={**params, "start": "2026-03-22T03:30:00-05:00"})
    assert z.status_code == 200 and minus5.status_code == 200
    assert z.json()["transits"] and z.json()["transits"] == minus5.json()["transits"]
    assert [e["t"] for e in z.json()["transits"]] == [e["t"] for e in a["transits"]]


def test_refuses_an_unknown_body_and_a_naive_start():
    positions, _, _ = _straight_line(LUXOR, "sun", datetime(2026, 6, 21, 10, tzinfo=UTC), 420, 7)
    with pytest.raises(ValueError):
        T.find_transits(positions, LUXOR, datetime(2026, 6, 21, tzinfo=UTC), 1, "mars")
    with pytest.raises(ValueError):
        T.find_transits(positions, LUXOR, datetime(2026, 6, 21), 1, "sun")  # noqa: DTZ001


def _client(monkeypatch) -> TestClient:
    tle = _iss()
    monkeypatch.setattr(
        T, "_lookup_tle",
        lambda norad: tle if norad == 25544 else (_ for _ in ()).throw(LookupError("no")),
    )
    app = FastAPI()
    app.include_router(transit_routes.router)
    return TestClient(app)


def test_route_answers_and_explains_a_missing_object(monkeypatch):
    client = _client(monkeypatch)
    ok = client.get("/api/transits", params={
        "norad": 25544, "lat": 51.48, "lon": 0.0, "days": 1, "body": "moon",
        "start": "2026-03-22T03:54:40Z"})
    assert ok.status_code == 200
    assert ok.json()["norad_id"] == 25544 and "accuracy" in ok.json()
    missing = client.get("/api/transits", params={"norad": 99999, "lat": 0, "lon": 0})
    assert missing.status_code == 404
    assert "not in the loaded catalog" in missing.json()["detail"]
    bad = client.get("/api/transits", params={"lat": 0, "lon": 0, "body": "mars"})
    assert bad.status_code == 422
