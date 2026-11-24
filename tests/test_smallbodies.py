"""Comets and asteroids for the sky view (sda.smallbodies, routes/smallbodies.py).

Offline: upstream answers come from a MockTransport serving payloads recorded on
2026-11-24 (tests/data/smallbodies): a trimmed MPC CometEls.txt, a trimmed COBS
comet list, JPL SBDB answers for Ceres, "Halley" (two matches) and a name with
no match, and a JPL Horizons 24 h table for Ceres. The reference positions are
JPL Horizons astrometric RA/Dec and Earth vectors for 2026-11-24 and
2027-01-23 00:00 TT, recorded the same day.
"""

from __future__ import annotations

import json
import math
from datetime import UTC, datetime
from pathlib import Path

import httpx
import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

from sda import hostthrottle
from sda import smallbodies as sb
from sda.routes.smallbodies import router

DATA = Path(__file__).resolve().parent / "data" / "smallbodies"
NOW = datetime(2026, 11, 24, 0, 0, tzinfo=UTC)

# JPL Horizons, recorded 2026-11-24: (JD TT, RA deg, Dec deg, delta AU), geocentric
# astrometric (ICRF), and the Earth's heliocentric ICRF position (AU) at each time.
HORIZONS = {
    "2P": [(2461368.5, 342.81301, 8.93464, 0.93042967009739),
           (2461428.5, 334.91576, -0.92603, 0.71290082542241)],
    "C/2024 J3": [(2461368.5, 283.52204, 41.13572, 4.01922072826267),
                  (2461428.5, 303.64332, 47.83103, 4.16895624476563)],
    "161P": [(2461368.5, 289.99082, 18.68795, 1.35188589209768),
             (2461428.5, 285.28712, 31.89827, 1.81824609768632)],
}
EARTH = {
    2461368.5: (4.736286614273326e-01, 7.949254578135247e-01, 3.445778052505701e-01),
    2461428.5: (-5.267386773108143e-01, 7.627823432559455e-01, 3.306524244793594e-01),
}


def _elements() -> dict[str, sb.Elements]:
    text = (DATA / "CometEls.txt").read_text(encoding="utf-8")
    return {e.designation: e for e in sb.parse_cometels(text)}


class Upstream:
    """Serves the recorded payloads and counts requests per host."""

    def __init__(self, fail: bool = False) -> None:
        self.fail = fail
        self.seen: list[httpx.Request] = []

    def __call__(self, request: httpx.Request) -> httpx.Response:
        self.seen.append(request)
        if self.fail:
            return httpx.Response(503, text="down")
        url = str(request.url)
        if url.startswith(sb.COMETELS_URL):
            return httpx.Response(200, text=(DATA / "CometEls.txt").read_text(encoding="utf-8"))
        if url.startswith(sb.COBS_URL):
            return httpx.Response(200, text=(DATA / "cobs_comet_list.json").read_text("utf-8"))
        if url.startswith(sb.SBDB_URL):
            name = request.url.params.get("sstr", "").lower()
            fixture = {"ceres": "sbdb_ceres.json", "halley": "sbdb_halley.json"}.get(
                name, "sbdb_none.json")
            status = 300 if fixture == "sbdb_halley.json" else 200
            return httpx.Response(status, text=(DATA / fixture).read_text(encoding="utf-8"))
        if url.startswith(sb.HORIZONS_URL):
            return httpx.Response(200, text=(DATA / "horizons_ceres.json").read_text("utf-8"))
        return httpx.Response(404)


@pytest.fixture()
def upstream(tmp_path, monkeypatch):
    monkeypatch.setenv(sb.DIR_ENV, str(tmp_path))
    monkeypatch.delenv(sb.COBS_ENV, raising=False)
    up = Upstream()
    sb.set_transport(httpx.MockTransport(up))
    hostthrottle.reset()
    yield up
    sb.set_transport(None)
    hostthrottle.reset()


def _client() -> TestClient:
    app = FastAPI()
    app.include_router(router)
    return TestClient(app)


# --- parsers -----------------------------------------------------------------------


def test_parse_cometels_fixture():
    els = _elements()
    assert set(els) == {"2P", "161P", "12P", "1P", "C/2024 J3", "C/2026 A2", "C/1999 J2"}
    encke = els["2P"]
    assert encke.name == "2P/Encke" and encke.q == pytest.approx(0.338589)
    assert encke.e == pytest.approx(0.847328) and encke.i == pytest.approx(11.3479)
    assert encke.node == pytest.approx(334.0198) and encke.peri == pytest.approx(187.2881)
    assert encke.tp_jd == pytest.approx(sb.jd_from_calendar(2027, 2, 10.2276))
    assert encke.epoch_jd == pytest.approx(2461367.5)  # 2026-11-23.0 TT
    assert (encke.h, encke.n) == (11.5, 6.0)
    assert els["C/1999 J2"].e > 1.0  # the hyperbolic one parses too


def test_comet_key():
    assert sb.comet_key("161P/Hartley-IRAS") == "161P"
    assert sb.comet_key("C/2026 A2 (Bok)") == "C/2026 A2"
    assert sb.comet_key("128P-B/Shoemaker-Holt") == "128P-B"
    cobs = sb.parse_cobs(json.loads((DATA / "cobs_comet_list.json").read_text("utf-8")))
    assert cobs["161P"]["mag"] == 12.1 and cobs["C/2026 A2"]["mag"] == 12.4
    assert "C/2099 Z9" not in cobs  # no magnitude, no entry


def test_horizons_fixture():
    result = json.loads((DATA / "horizons_ceres.json").read_text("utf-8"))["result"]
    rows = sb.parse_horizons(result)
    assert len(rows) == 25  # 24 h hourly, both ends
    first = rows[0]
    assert first["t"] == "2026-11-24T00:00:00Z"
    assert first["ra_deg"] == pytest.approx(116.18183)
    assert first["dec_deg"] == pytest.approx(25.40135)
    assert first["mag"] == pytest.approx(7.796)
    assert first["delta_au"] == pytest.approx(1.91155, abs=1e-5)
    assert first["r_au"] is not None and 2.5 < first["r_au"] < 2.8
    assert 120 < first["elong_deg"] < 135
    assert rows[-1]["t"] == "2026-11-25T00:00:00Z"
    assert sb.parse_horizons("no table here") == []


# --- two-body motion against JPL ----------------------------------------------------


def test_earth_model_matches_de441():
    for jd, ref in EARTH.items():
        got = sb.earth_heliocentric(jd)
        assert max(abs(a - b) for a, b in zip(got, ref, strict=True)) < 6e-5  # about 9,000 km


@pytest.mark.parametrize("key", sorted(HORIZONS))
def test_two_body_matches_horizons(key):
    """MPC epoch 2026-11-23 elements, one day and sixty days on: within 5 arcsec of
    Horizons with its Earth, within 8 arcsec with the Standish Earth."""
    el = _elements()[key]
    for jd, ra, dec, delta in HORIZONS[key]:
        exact = sb.geocentric(el, jd, EARTH[jd])
        assert sb.separation_deg(exact["ra_deg"], exact["dec_deg"], ra, dec) * 3600 < 5
        assert exact["delta_au"] == pytest.approx(delta, abs=1e-4)
        model = sb.geocentric(el, jd)
        assert sb.separation_deg(model["ra_deg"], model["dec_deg"], ra, dec) * 3600 < 8


def test_asteroid_from_sbdb_elements_matches_horizons():
    data = json.loads((DATA / "sbdb_ceres.json").read_text("utf-8"))
    e = sb._sbdb_elements(data["orbit"])
    assert e is not None
    el = sb.Elements("1", "Ceres", e["q"], e["e"], e["i"], e["node"], e["peri"], e["tp_jd"],
                     e["epoch_jd"], None, None)
    pos = sb.geocentric(el, sb.jd_tt_from_datetime(NOW))
    # elements five months from their epoch, against Horizons' first row
    assert sb.separation_deg(pos["ra_deg"], pos["dec_deg"], 116.18183, 25.40135) * 3600 < 15


def _classic_radius(q: float, e: float, dt: float) -> float:
    """r(t) from the classic Kepler equations, for comparison."""
    mu = sb.GAUSS_K ** 2
    if e < 1:
        a = q / (1 - e)
        m = math.sqrt(mu / a ** 3) * dt
        ecc = m
        for _ in range(100):
            ecc -= (ecc - e * math.sin(ecc) - m) / (1 - e * math.cos(ecc))
        return a * (1 - e * math.cos(ecc))
    a = q / (e - 1)
    m = math.sqrt(mu / a ** 3) * dt
    h = math.asinh(m / e)
    for _ in range(100):
        h -= (e * math.sinh(h) - h - m) / (e * math.cosh(h) - 1)
    return a * (e * math.cosh(h) - 1)


@pytest.mark.parametrize("q,e", [(0.34, 0.85), (1.27, 0.836), (0.94, 0.995), (7.06, 1.0007),
                                 (1.5, 1.3), (2.0, 1.0)])
def test_universal_kepler_agrees_with_classic(q, e):
    for dt in (-400.0, -30.0, 0.0, 12.5, 365.0, 3000.0):
        xp, yp = sb._perifocal(q, e, dt)
        r = math.hypot(xp, yp)
        if e == 1.0:
            # Barker (Meeus 34): s = tan(nu/2) solves s^3 + 3 s = W, r = q (1 + s^2)
            w = 3 * sb.GAUSS_K * dt / math.sqrt(2 * q ** 3)
            y = (w / 2 + math.sqrt(w * w / 4 + 1)) ** (1 / 3)
            s = y - 1 / y
            assert r == pytest.approx(q * (1 + s * s), rel=1e-9)
        else:
            assert r == pytest.approx(_classic_radius(q, e, dt), rel=1e-9)
    assert sb._perifocal(q, e, 0.0) == pytest.approx((q, 0.0))


def test_predicted_magnitude():
    # m = H + 5 log delta + 2.5 n log r
    assert sb.predicted_mag(10.0, 4.0, 1.0, 1.0) == pytest.approx(10.0)
    assert sb.predicted_mag(10.0, 4.0, 10.0, 1.0) == pytest.approx(20.0)
    assert sb.predicted_mag(None, 4.0, 1.0, 1.0) is None


# --- the comet list ---------------------------------------------------------------


def test_comet_filter_by_mag(upstream):
    bright = sb.comets(12.5, now=NOW)
    names = [c["designation"] for c in bright["comets"]]
    assert names == ["161P", "C/2026 A2"]  # COBS 12.1 and 12.4
    assert all(c["mag_source"] == "COBS" and c["mag"] <= 12.5 for c in bright["comets"])
    wider = sb.comets(14.5, now=NOW)
    assert [c["designation"] for c in wider["comets"]] == [
        "161P", "C/2026 A2", "2P", "C/2024 J3"]
    first = wider["comets"][0]
    assert set(first["elements"]) >= {"q", "e", "i", "node", "peri", "tp_jd", "epoch_jd"}
    assert first["perihelion"] == "2026-11-27"
    assert bright["label"] == "osculating elements, approximate"
    assert bright["elements_epoch"] == "2026-11-23" and "MPC epoch 2026-11-23" in bright["method"]
    assert "Minor Planet Center" in bright["attribution"] and "COBS" in bright["attribution"]
    assert not bright["elements_stale"] and bright["note"] == ""
    # cached: the second and third reads asked nobody
    assert len(upstream.seen) == 2


def test_comets_without_cobs_predict_from_mpc(upstream, monkeypatch):
    monkeypatch.setenv(sb.COBS_ENV, "0")
    out = sb.comets(25.0, now=NOW)
    assert out["comets"] and all(c["mag_source"] == "MPC H, n" for c in out["comets"])
    assert "SDA_COBS=0" in out["note"]
    assert not any(sb.COBS_URL in str(r.url) for r in upstream.seen)


def test_comets_keep_last_good_on_failure(upstream, monkeypatch):
    sb.comets(14.5, now=NOW)
    upstream.fail = True
    monkeypatch.setattr(sb, "COMETELS_MAX_AGE_S", -1)
    monkeypatch.setattr(sb, "COBS_MAX_AGE_S", -1)
    sb.reset()  # a fresh process: memory empty, the disk copy is all there is
    out = sb.comets(14.5, now=NOW)
    assert out["elements_stale"] is True and "could not be refreshed" in out["note"]
    assert len(out["comets"]) == 4  # the saved COBS copy still gives the magnitudes


def test_comets_route_says_why_when_nothing_is_saved(upstream):
    upstream.fail = True
    r = _client().get("/api/smallbodies/comets", params={"max_mag": 12})
    assert r.status_code == 503
    assert "Minor Planet Center" in r.json()["detail"] and "no earlier copy" in r.json()["detail"]
    assert _client().get("/api/smallbodies/comets", params={"max_mag": 99}).status_code == 422


# --- lookups ------------------------------------------------------------------------


def test_lookup_route(upstream):
    client = _client()
    r = client.get("/api/smallbodies/lookup", params={"name": "Ceres"})
    assert r.status_code == 200, r.text
    body = r.json()
    assert body["status"] == "ok" and body["kind"] == "asteroid"
    assert body["name"] == "1 Ceres (A801 AA)" and body["orbit_class"] == "Main-belt Asteroid"
    assert body["h"] == 3.34 and body["diameter_km"] == 939.4
    assert len(body["ephemeris"]) == 25 and body["elements"]["q"] == pytest.approx(2.54516, 1e-5)
    assert "Horizons" in body["attribution"]
    hz = [q for q in upstream.seen if str(q.url).startswith(sb.HORIZONS_URL)]
    assert len(hz) == 1 and hz[0].url.params["COMMAND"] == "'DES=20000001;'"
    assert hz[0].url.params["CENTER"] == "'500@399'"
    before = len(upstream.seen)
    hostthrottle.reset()
    assert client.get("/api/smallbodies/lookup", params={"name": " ceres "}).status_code == 200
    assert len(upstream.seen) == before  # an hour's cache, keyed on the cleaned name


def test_lookup_ambiguous_missing_and_malformed(upstream):
    client = _client()
    r = client.get("/api/smallbodies/lookup", params={"name": "Halley"})
    assert r.status_code == 200
    assert r.json()["status"] == "ambiguous"
    assert [m["designation"] for m in r.json()["matches"]] == ["2688", "1P"]
    hostthrottle.reset()
    r = client.get("/api/smallbodies/lookup", params={"name": "zzqqxx"})
    assert r.status_code == 404 and "nothing called" in r.json()["detail"]
    hostthrottle.reset()
    r = client.get("/api/smallbodies/lookup", params={"name": "<script>"})
    assert r.status_code == 422 and "Ceres" in r.json()["detail"]
    hostthrottle.reset()
    upstream.fail = True
    r = client.get("/api/smallbodies/lookup", params={"name": "Vesta"})
    assert r.status_code == 502 and "JPL did not answer" in r.json()["detail"]
