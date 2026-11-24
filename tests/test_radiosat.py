"""Radio satellites: SatNOGS DB transmitters, ECI range rate and Doppler (task B14).

Offline and deterministic. The transmitter fixture is eight real ISS rows from
SatNOGS DB (https://db.satnogs.org, CC BY-SA 4.0, fetched 2026-11-23), trimmed:
tests/data/satnogs_transmitters_25544.json. Every pass uses the bundled demo ISS
TLE (epoch 2026-03-22) over Munich, as tests/test_passes.py does.
"""

from __future__ import annotations

import json
import math
from datetime import UTC, datetime, timedelta, timezone
from pathlib import Path
from typing import Any

import httpx
import numpy as np
import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

from sda import radiosat
from sda.demo_tles import DEMO_TLE_TEXT
from sda.passes import (
    RANGE_RATE_STEP_S,
    Observer,
    RangeRateTrack,
    earth_fixed_to_eci,
    gmst_rad,
    look_angles,
    predict_passes,
    range_rate_eci_km_s,
    range_rate_track,
)
from sda.propagator import build_satrec, datetime_to_jd
from sda.radiosat import (
    SPEED_OF_LIGHT_KM_S,
    RadioSatStore,
    doppler_hz,
    parse_transmitter,
    parse_transmitters,
    received_hz,
)
from sda.routes.passes import router as passes_router
from sda.routes.radiosat import router as radiosat_router
from sda.tle_store import TLEStore

FIXTURE = Path(__file__).resolve().parent / "data" / "satnogs_transmitters_25544.json"
ISS = 25544
WINDOW_START = datetime(2026, 3, 22, 12, 0, tzinfo=UTC)
MUNICH = Observer(name="Munich", latitude_deg=48.15, longitude_deg=11.58, altitude_km=0.52)
IORS_HZ = 437_800_000


@pytest.fixture(scope="module")
def iss_tle():
    store = TLEStore()
    store.load_from_text(DEMO_TLE_TEXT)
    tle = store.get(ISS)
    assert tle is not None
    return tle


@pytest.fixture(scope="module")
def first_pass(iss_tle):
    passes = predict_passes(iss_tle, MUNICH, WINDOW_START, hours=12.0, include_samples=False)
    assert passes
    return passes[0]


def _rows() -> list[dict[str, Any]]:
    return json.loads(FIXTURE.read_text(encoding="utf-8"))


# ---------------------------------------------------------------------------
# Doppler arithmetic
# ---------------------------------------------------------------------------


def test_doppler_sign():
    """Approaching (range shrinking, rate < 0) is heard high; receding is heard low."""
    assert doppler_hz(IORS_HZ, -5.0) > 0.0
    assert doppler_hz(IORS_HZ, 5.0) < 0.0
    assert doppler_hz(IORS_HZ, 0.0) == 0.0
    assert received_hz(IORS_HZ, -5.0) > IORS_HZ > received_hz(IORS_HZ, 5.0)


def test_hand_computed_received_frequency():
    """f * (1 - rr / c) for a 145.8 MHz downlink closing at 3 km/s, worked by hand."""
    # 145,800,000 * 3 / 299,792.458 = 1,459.01 Hz high, so 145,801,459.01 Hz.
    assert received_hz(145_800_000, -3.0) == pytest.approx(145_801_459.01, abs=0.01)
    assert received_hz(145_800_000, 3.0) == pytest.approx(145_798_540.99, abs=0.01)
    assert doppler_hz(1.0, SPEED_OF_LIGHT_KM_S) == pytest.approx(-1.0)


def test_iss_437mhz_max_shift():
    """At a 7 km/s range rate a 437 MHz downlink moves by about 10 kHz."""
    shift = abs(doppler_hz(437_000_000, 7.0))
    assert shift == pytest.approx(10_204.0, abs=5.0)
    assert 9_500.0 < shift < 10_500.0


# ---------------------------------------------------------------------------
# Transmitter parsing
# ---------------------------------------------------------------------------


def test_parse_transmitters_fixture():
    grouped = parse_transmitters(_rows())
    assert list(grouped) == [ISS]
    items = grouped[ISS]
    # Eight rows, two of them dead (Off-Frequency SSTV, Mode U APRS Digi).
    assert len(items) == 6
    names = [item.description for item in items]
    assert "TEMP Off-Frequency SSTV" not in names
    assert "Mode U APRS Digi" not in names
    # Ordered by downlink frequency, lowest first.
    downlinks = [item.downlink.low_hz for item in items if item.downlink]
    assert downlinks == sorted(downlinks)
    assert downlinks[0] == 145_800_000

    aprs = next(item for item in items if item.description == "Mode V APRS")
    assert aprs.mode == "AFSK"
    assert aprs.baud == 1200.0
    assert aprs.uplink is not None and aprs.uplink.low_hz == 145_825_000
    assert aprs.downlink is not None and aprs.downlink.low_hz == 145_825_000
    assert aprs.downlink.high_hz is None

    iors = next(item for item in items if item.description == "IORS Telemetry")
    assert iors.uplink is None
    assert iors.downlink is not None and iors.downlink.low_hz == IORS_HZ
    # SatNOGS repeats low as high for a single frequency; that is not a passband.
    assert iors.downlink.high_hz is None
    assert iors.baud == 9600.0


def test_parse_skips_malformed_rows():
    good = _rows()[0]
    assert parse_transmitter(good) is not None
    assert parse_transmitter("junk") is None
    assert parse_transmitter({**good, "norad_cat_id": "25544"}) is None
    assert parse_transmitter({**good, "norad_cat_id": True}) is None
    assert parse_transmitter({**good, "alive": False}) is None
    no_freq = {**good, "uplink_low": None, "downlink_low": None}
    assert parse_transmitter(no_freq) is None
    # Without an alive flag, the status decides.
    legacy = {k: v for k, v in good.items() if k != "alive"}
    assert parse_transmitter({**legacy, "status": "active"}) is not None
    assert parse_transmitter({**legacy, "status": "inactive"}) is None
    hostile = parse_transmitter({**good, "description": "<b>x</b>\n" + "y" * 500, "baud": -3})
    assert hostile is not None
    assert len(hostile.description) <= radiosat.MAX_TEXT
    assert "\n" not in hostile.description
    assert hostile.baud is None
    band = parse_transmitter({**good, "downlink_low": 435_000_000, "downlink_high": 438_000_000})
    assert band is not None and band.downlink is not None
    assert band.downlink.high_hz == 438_000_000


# ---------------------------------------------------------------------------
# Range rate in ECI
# ---------------------------------------------------------------------------


def _range_km(satrec, observer: Observer, when: datetime) -> float:
    jd, fr = datetime_to_jd(when)
    error, position, _ = satrec.sgp4(jd, fr)
    assert error == 0
    site = earth_fixed_to_eci(observer.earth_fixed_position_km(), gmst_rad(when))
    return float(np.linalg.norm(np.asarray(position) - site))


def test_range_rate_matches_finite_difference(iss_tle, first_pass):
    """The ECI range rate equals the central difference of the ECI range, at rise, peak, set."""
    satrec = build_satrec(iss_tle)
    half = timedelta(milliseconds=500)
    for moment in (first_pass.rise_time, first_pass.culmination_time, first_pass.set_time):
        jd, fr = datetime_to_jd(moment)
        error, position, velocity = satrec.sgp4(jd, fr)
        assert error == 0
        rate = range_rate_eci_km_s(MUNICH, position, velocity, moment)
        numeric = (
            _range_km(satrec, MUNICH, moment + half) - _range_km(satrec, MUNICH, moment - half)
        ) / 1.0
        assert rate == pytest.approx(numeric, abs=2e-4)


def test_eci_rate_equals_the_earth_fixed_look_angle_rate(iss_tle, first_pass):
    satrec = build_satrec(iss_tle)
    moment = first_pass.rise_time + timedelta(seconds=37)
    jd, fr = datetime_to_jd(moment)
    _, position, velocity = satrec.sgp4(jd, fr)
    eci = range_rate_eci_km_s(MUNICH, position, velocity, moment)
    earth_fixed = look_angles(MUNICH, position, velocity, moment).range_rate_km_s
    assert eci == pytest.approx(earth_fixed, abs=1e-5)


def test_range_rate_track_over_a_pass(iss_tle, first_pass):
    """10 s samples from rise to set; closing at rise, opening at set, ISS Doppler near 10 kHz."""
    result = range_rate_track(iss_tle, MUNICH, first_pass.rise_time, first_pass.set_time)
    assert result.step_s == RANGE_RATE_STEP_S
    assert result.skipped == 0
    track = result.samples
    assert track[0].time == first_pass.rise_time
    assert track[-1].time == first_pass.set_time
    gaps = [(b.time - a.time).total_seconds() for a, b in zip(track, track[1:], strict=False)]
    assert all(gap <= RANGE_RATE_STEP_S + 1e-6 for gap in gaps)
    assert all(gap == pytest.approx(RANGE_RATE_STEP_S) for gap in gaps[:-1])
    assert len(track) >= first_pass.duration_s // RANGE_RATE_STEP_S

    assert track[0].range_rate_km_s < -1.0
    assert track[-1].range_rate_km_s > 1.0
    rates = [s.range_rate_km_s for s in track]
    # The rate climbs through zero once, near the closest approach.
    assert all(b >= a - 1e-6 for a, b in zip(rates, rates[1:], strict=False))
    assert max(abs(r) for r in rates) < 7.6
    assert track[0].elevation_deg == pytest.approx(first_pass.min_elevation_deg, abs=0.3)

    shifts = [doppler_hz(IORS_HZ, r) for r in rates]
    assert shifts[0] > 0.0 > shifts[-1]
    assert 5_000.0 < max(shifts) < 11_200.0


def test_range_rate_track_widens_the_step_for_a_long_window(iss_tle):
    result = range_rate_track(
        iss_tle, MUNICH, WINDOW_START, WINDOW_START + timedelta(hours=24), max_samples=100
    )
    track = result.samples
    assert len(track) <= 101
    assert track[-1].time == WINDOW_START + timedelta(hours=24)
    # The track reports the step it used, not the 10 s it was asked for.
    assert result.step_s == pytest.approx(86_400.0 / 99, abs=1e-3)
    gap = (track[1].time - track[0].time).total_seconds()
    assert gap == pytest.approx(result.step_s, abs=1e-3)
    default = range_rate_track(iss_tle, MUNICH, WINDOW_START, WINDOW_START + timedelta(hours=24))
    assert default.step_s == pytest.approx(86_400.0 / 719, abs=1e-3)
    assert default.step_s > RANGE_RATE_STEP_S
    empty = range_rate_track(iss_tle, MUNICH, WINDOW_START, WINDOW_START - timedelta(1))
    assert empty == RangeRateTrack(step_s=RANGE_RATE_STEP_S)
    assert empty.samples == [] and empty.skipped == 0
    with pytest.raises(ValueError):
        range_rate_track(iss_tle, MUNICH, WINDOW_START, WINDOW_START, step_s=0.0)


def test_range_rate_track_same_instant_in_any_zone(iss_tle, first_pass):
    """The same instants given at +05:00 and at UTC give identical rates and times."""
    plus5 = timezone(timedelta(hours=5))
    utc = range_rate_track(iss_tle, MUNICH, first_pass.rise_time, first_pass.set_time)
    zoned = range_rate_track(
        iss_tle, MUNICH, first_pass.rise_time.astimezone(plus5),
        first_pass.set_time.astimezone(plus5),
    )
    assert zoned == utc
    assert all(s.time.utcoffset() == timedelta(0) for s in zoned.samples)
    moment = first_pass.culmination_time
    jd, fr = datetime_to_jd(moment)
    _, position, velocity = build_satrec(iss_tle).sgp4(jd, fr)
    assert range_rate_eci_km_s(MUNICH, position, velocity, moment.astimezone(plus5)) == (
        range_rate_eci_km_s(MUNICH, position, velocity, moment)
    )


class _FailingSatrec:
    """Wraps a real Satrec; SGP4 reports an error at the chosen instants."""

    def __init__(self, satrec: Any, bad: set[datetime]) -> None:
        self._satrec = satrec
        self._bad = {datetime_to_jd(t) for t in bad}

    def sgp4(self, jd: float, fr: float) -> tuple[int, Any, Any]:
        if (jd, fr) in self._bad:
            return 1, (0.0, 0.0, 0.0), (0.0, 0.0, 0.0)
        return self._satrec.sgp4(jd, fr)


def test_range_rate_track_counts_skipped_instants(iss_tle, first_pass, monkeypatch):
    import sda.passes

    start = first_pass.rise_time
    bad = {start + timedelta(seconds=30), start + timedelta(seconds=40)}
    real = sda.passes.build_satrec
    monkeypatch.setattr(sda.passes, "build_satrec", lambda tle: _FailingSatrec(real(tle), bad))
    result = range_rate_track(iss_tle, MUNICH, start, first_pass.set_time)
    assert result.skipped == 2
    times = [s.time for s in result.samples]
    assert not bad & set(times)
    gaps = [(b - a).total_seconds() for a, b in zip(times, times[1:], strict=False)]
    assert gaps[2] == pytest.approx(3 * RANGE_RATE_STEP_S)
    # The sample after the skipped run carries the break; no other does.
    assert [s.gap_before for s in result.samples].count(True) == 1
    assert result.samples[3].gap_before is True
    assert result.samples[3].time == start + timedelta(seconds=50)


def test_a_skip_just_before_the_end_is_marked_on_the_last_sample(
    iss_tle, first_pass, monkeypatch
):
    """The last regular instant fails and the window ends 3 s later.

    The kept samples are then 13 s apart, under one and a half steps, so only
    the server's gap_before flag tells the curve to break there.
    """
    import sda.passes

    start = first_pass.rise_time
    end = start + timedelta(seconds=63)
    real = sda.passes.build_satrec
    bad = {start + timedelta(seconds=60)}
    monkeypatch.setattr(sda.passes, "build_satrec", lambda tle: _FailingSatrec(real(tle), bad))
    result = range_rate_track(iss_tle, MUNICH, start, end)
    assert result.skipped == 1
    last, before = result.samples[-1], result.samples[-2]
    assert last.time == end and before.time == start + timedelta(seconds=50)
    assert (last.time - before.time).total_seconds() < 1.5 * result.step_s
    assert last.gap_before is True
    assert not any(s.gap_before for s in result.samples[:-1])


# ---------------------------------------------------------------------------
# Routes
# ---------------------------------------------------------------------------


@pytest.fixture()
def passes_client(monkeypatch: pytest.MonkeyPatch) -> TestClient:
    import sda.api

    store = TLEStore()
    store.load_from_text(DEMO_TLE_TEXT)
    monkeypatch.setattr(sda.api, "store", store)
    app = FastAPI()
    app.include_router(passes_router)
    return TestClient(app)


def _pass_body(**extra: Any) -> dict[str, Any]:
    return {
        "observer": {"name": "Munich", "latitude_deg": 48.15, "longitude_deg": 11.58,
                     "altitude_km": 0.52},
        "norad_id": ISS,
        "start": WINDOW_START.isoformat(),
        "hours": 12.0,
        **extra,
    }


def test_passes_with_range_rate(passes_client: TestClient):
    plain = passes_client.post("/passes", json=_pass_body()).json()
    assert "range_rate_requested_step_s" not in plain
    for p in plain["passes"]:
        assert not {"range_rate_samples", "range_rate_step_s", "range_rate_skipped"} & set(p)

    body = passes_client.post("/passes", json=_pass_body(with_range_rate=True)).json()
    assert body["range_rate_requested_step_s"] == RANGE_RATE_STEP_S
    assert "range_rate_step_s" not in body
    assert body["count"] == plain["count"] >= 3
    for p in body["passes"]:
        assert p["range_rate_step_s"] == RANGE_RATE_STEP_S
        assert p["range_rate_skipped"] == 0
        samples = p["range_rate_samples"]
        assert samples[0]["time"] == p["rise_time"]
        assert samples[-1]["time"] == p["set_time"]
        assert samples[0]["range_rate_km_s"] < 0.0 < samples[-1]["range_rate_km_s"]
        assert set(samples[0]) == {
            "time", "azimuth_deg", "elevation_deg", "range_km", "range_rate_km_s",
            "gap_before",
        }


class _Fake:
    """Stands in for radiosat.fetch_json: records calls, answers or raises."""

    def __init__(self, rows: Any = None, fail: bool = False) -> None:
        self.rows = rows
        self.fail = fail
        self.calls: list[dict[str, Any]] = []

    async def __call__(self, url: str, params: dict[str, Any]) -> Any:
        self.calls.append(dict(params))
        if self.fail:
            raise httpx.ConnectError("refused")
        return self.rows


@pytest.fixture()
def radio(monkeypatch: pytest.MonkeyPatch, tmp_path: Path):
    store = RadioSatStore(cache_dir=tmp_path)
    radiosat.reset_store(store)
    app = FastAPI()
    app.include_router(radiosat_router)
    yield TestClient(app), store, monkeypatch
    radiosat.reset_store(None)


def test_route_transmitters_for_one_satellite(radio):
    client, _store, monkeypatch = radio
    fake = _Fake(rows=_rows())
    monkeypatch.setattr(radiosat, "fetch_json", fake)
    body = client.get(f"/api/radiosat/{ISS}").json()
    assert body["norad_id"] == ISS
    assert body["count"] == 6
    assert "SatNOGS DB" in body["source"] and body["license"] == "CC BY-SA 4.0"
    first = body["transmitters"][0]
    for key in ("description", "mode", "uplink", "downlink", "baud"):
        assert key in first
    assert fake.calls == [{"satellite__norad_cat_id": ISS, "format": "json"}]
    # Held for a day: a second request does not ask SatNOGS again.
    client.get(f"/api/radiosat/{ISS}")
    assert len(fake.calls) == 1


def test_route_says_why_when_satnogs_fails(radio):
    client, _store, monkeypatch = radio
    monkeypatch.setattr(radiosat, "fetch_json", _Fake(fail=True))
    body = client.get(f"/api/radiosat/{ISS}").json()
    assert body["count"] == 0
    assert body["error"].startswith("SatNOGS DB did not answer")
    assert client.get("/api/radiosat/0").status_code == 422


def test_route_names_a_satellite_with_no_transmitter(radio):
    client, _store, monkeypatch = radio
    monkeypatch.setattr(radiosat, "fetch_json", _Fake(rows=[]))
    body = client.get("/api/radiosat/12345").json()
    assert body["count"] == 0
    assert body["message"] == "SatNOGS DB lists no live transmitter for NORAD 12345."


def test_catalog_route_caches_to_disk_and_keeps_last_good(radio, tmp_path: Path):
    client, store, monkeypatch = radio
    other = {**_rows()[0], "norad_cat_id": 43017, "uuid": "x"}
    fake = _Fake(rows=_rows() + [other])
    monkeypatch.setattr(radiosat, "fetch_json", fake)
    body = client.get("/api/radiosat").json()
    assert body["norad_ids"] == [ISS, 43017]
    assert body["stale"] is False and "error" not in body
    assert fake.calls == [{"format": "json"}]
    assert (tmp_path / radiosat.CACHE_FILE).exists()

    # A fresh process reads the disk copy and answers one satellite without SatNOGS.
    reborn = RadioSatStore(cache_dir=tmp_path)
    radiosat.reset_store(reborn)
    monkeypatch.setattr(radiosat, "fetch_json", _Fake(fail=True))
    one = client.get(f"/api/radiosat/{ISS}").json()
    assert one["count"] == 6 and "error" not in one

    # A day later SatNOGS is down: the last good list, its age and a sentence.
    assert reborn.fetched_at is not None
    reborn.fetched_at -= radiosat.MAX_AGE_S + 60.0
    stale = client.get("/api/radiosat").json()
    assert stale["norad_ids"] == [ISS, 43017]
    assert stale["stale"] is True
    assert stale["age_s"] > radiosat.MAX_AGE_S
    assert "last good list" in stale["error"]


def test_catalog_route_with_nothing_held(radio):
    client, _store, monkeypatch = radio
    monkeypatch.setattr(radiosat, "fetch_json", _Fake(fail=True))
    body = client.get("/api/radiosat").json()
    assert body["count"] == 0 and body["norad_ids"] == []
    assert body["error"] == radiosat.FAILED


def test_constant_is_the_speed_of_light():
    assert SPEED_OF_LIGHT_KM_S == 299_792.458
    assert not math.isnan(doppler_hz(1e9, 1.0))
