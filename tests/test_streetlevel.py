"""Street-level imagery (sda.streetlevel, GET /api/streetlevel).

tests/data/panoramax_search.json is three real pictures captured once from the
keyless Panoramax search for a 0.006 degree box in central Paris (one of them a
360 panorama), trimmed to the fields the parser reads. No Mapillary token was at
hand when the fixtures were made, so tests/data/mapillary_images.json is written
to the Graph API v4 ``/images`` shape (``captured_at`` in milliseconds, ``creator``
as ``{username, id}``) with made-up ids and URLs.

The sources are replaced by fakes for the route tests, and the real fetchers are
run against an httpx.MockTransport so their headers and failure sentences are
checked without the network.
"""

from __future__ import annotations

import asyncio
import json
from dataclasses import replace
from datetime import UTC, date, datetime
from pathlib import Path
from typing import Any

import httpx
import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

from sda import hostthrottle, streetlevel
from sda.routes.streetlevel import router
from sda.streetlevel import StreetImage, merge, parse_mapillary, parse_panoramax

DATA = Path(__file__).resolve().parent / "data"
SMALL_BOX = {"south": 48.856, "west": 2.347, "north": 48.860, "east": 2.353}
TOKEN = "MLY|1234567890|secret-test-token"


def load(name: str) -> dict:
    return json.loads((DATA / name).read_text(encoding="utf-8"))


class FakeSource:
    """Stands in for one fetcher and records the boxes it was asked for."""

    def __init__(self, answer: Any) -> None:
        self.answer = answer
        self.boxes: list[tuple[float, float, float, float]] = []
        self.tokens: list[str] = []
        self.windows: list[Any] = []

    async def __call__(self, box, token: str | None = None, window: Any = None):
        self.boxes.append(box)
        self.windows.append(window)
        if token is not None:
            self.tokens.append(token)
        if isinstance(self.answer, Exception):
            raise self.answer
        return self.answer


@pytest.fixture(autouse=True)
def _fresh(monkeypatch: pytest.MonkeyPatch):
    streetlevel.clear_cache()
    hostthrottle.reset()

    async def no_wait(host: str, gap_s: float = 1.0) -> None:
        return None

    monkeypatch.setattr(hostthrottle, "wait_turn", no_wait)
    yield
    streetlevel.clear_cache()


@pytest.fixture
def fake_panoramax(monkeypatch: pytest.MonkeyPatch) -> FakeSource:
    fake = FakeSource(load("panoramax_search.json"))
    monkeypatch.setattr(streetlevel, "fetch_panoramax", fake)
    return fake


@pytest.fixture
def fake_mapillary(monkeypatch: pytest.MonkeyPatch) -> FakeSource:
    fake = FakeSource(load("mapillary_images.json"))
    monkeypatch.setattr(streetlevel, "fetch_mapillary", fake)
    return fake


@pytest.fixture
def client() -> TestClient:
    app = FastAPI()
    app.include_router(router)
    return TestClient(app)


# ---------------------------------------------------------------- parsing


def test_parse_panoramax_fixture():
    imgs = parse_panoramax(load("panoramax_search.json"))
    assert len(imgs) == 3 and any(i.is360 for i in imgs) and all(i.license for i in imgs)


def test_panoramax_fields():
    imgs = {i.id[:8]: i for i in parse_panoramax(load("panoramax_search.json"))}
    pano = imgs["b4b3d772"]
    assert pano.is360 and pano.source == "panoramax"
    assert pano.heading == 288.0 and pano.license == "etalab-2.0"
    assert pano.author == "gaelle.gabriel@paris.fr"
    assert pano.captured == datetime(2023, 12, 13, 9, 12, 36, tzinfo=UTC)
    assert pano.image_url.endswith(".jpg") and "main-pictures" in pano.image_url
    assert pano.thumb_url.endswith("thumb.jpg")
    assert pano.page_url == "https://api.panoramax.xyz/?focus=pic&pic=" + pano.id
    assert pano.sequence
    flat = imgs["ab684be6"]
    assert not flat.is360 and flat.license == "CC-BY-SA-4.0" and flat.author == "Britzz"
    assert not imgs["3cd11252"].is360          # a 95 degree camera is not a panorama


def test_parse_mapillary_fixture():
    imgs = parse_mapillary(load("mapillary_images.json"))
    assert all(i.source == "mapillary"
               and i.page_url.startswith("https://www.mapillary.com/app/?pKey=") for i in imgs)


def test_mapillary_fields():
    imgs = parse_mapillary(load("mapillary_images.json"))
    assert len(imgs) == 3
    pano = imgs[0]
    assert pano.is360 and pano.heading == 87.4 and pano.author == "parisstreets"
    assert pano.license == "CC-BY-SA-4.0"
    assert pano.captured == datetime(2021, 6, 15, 10, 40, 12, tzinfo=UTC)
    assert "2048" in pano.image_url and "1024" in pano.thumb_url
    assert pano.sequence == imgs[1].sequence != imgs[2].sequence
    assert pano.page_url == "https://www.mapillary.com/app/?pKey=498763468214164"


def test_parsers_skip_unusable_rows():
    assert parse_panoramax({"features": [
        None, {"id": "x"}, {"id": "y", "geometry": {"type": "Point", "coordinates": [500, 0]},
                            "properties": {}, "assets": {"hd": {"href": "https://a/b.jpg"}}},
        {"id": "z", "geometry": {"type": "Point", "coordinates": [1, 2]}, "properties": {},
         "assets": {"hd": {"href": "javascript:alert(1)"}}},
    ]}) == []
    assert parse_mapillary({"data": [
        {"id": "1", "geometry": {"type": "Point", "coordinates": [1, 2]}},
        {"geometry": {"type": "Point", "coordinates": [1, 2]}, "thumb_2048_url": "https://a"},
    ]}) == []
    assert parse_panoramax({}) == [] and parse_mapillary({}) == []


def test_capture_dates_kept_in_answer(client, fake_panoramax):
    rows = client.get("/api/streetlevel", params=SMALL_BOX).json()["images"]
    by_id = {r["id"][:8]: r for r in rows}
    assert by_id["b4b3d772"]["captured"] == "2023-12-13T09:12:36Z"
    assert by_id["ab684be6"]["captured"] == "2024-08-06T05:58:53Z"


def test_missing_date_is_none():
    feature = load("panoramax_search.json")["features"][0]
    feature["properties"].pop("datetime")
    img = parse_panoramax({"features": [feature]})[0]
    assert img.captured is None and img.to_dict()["captured"] is None


# ---------------------------------------------------------------- route


def test_without_token_only_panoramax_runs(client, monkeypatch, fake_panoramax):
    monkeypatch.delenv("MAPILLARY_TOKEN", raising=False)
    assert client.get("/api/streetlevel", params=SMALL_BOX).json()["sources"] == ["panoramax"]


def test_without_token_says_what_it_adds(client, monkeypatch, fake_panoramax, fake_mapillary):
    monkeypatch.delenv("MAPILLARY_TOKEN", raising=False)
    body = client.get("/api/streetlevel", params=SMALL_BOX).json()
    assert body["count"] == 3 and "MAPILLARY_TOKEN" in body["note"]
    assert fake_mapillary.boxes == []
    assert any("Panoramax" in a for a in body["attribution"])


def test_with_token_both_sources_merge(client, monkeypatch, fake_panoramax, fake_mapillary):
    monkeypatch.setenv("MAPILLARY_TOKEN", TOKEN)
    resp = client.get("/api/streetlevel", params=SMALL_BOX)
    body = resp.json()
    assert body["sources"] == ["panoramax", "mapillary"] and body["count"] == 6
    assert {r["source"] for r in body["images"]} == {"panoramax", "mapillary"}
    assert "note" not in body and "error" not in body
    assert fake_mapillary.tokens == [TOKEN]
    assert TOKEN not in resp.text and "secret" not in resp.text
    assert any("Mapillary" in a for a in body["attribution"])


def test_bbox_too_large(client, fake_panoramax):
    resp = client.get("/api/streetlevel",
                      params={"south": 48.80, "west": 2.30, "north": 48.86, "east": 2.32})
    assert resp.status_code == 400 and "Zoom in" in resp.json()["detail"]
    assert fake_panoramax.boxes == []


def test_bbox_empty(client, fake_panoramax):
    resp = client.get("/api/streetlevel",
                      params={"south": 48.86, "west": 2.30, "north": 48.85, "east": 2.31})
    assert resp.status_code == 400


def test_bbox_across_antimeridian(client, fake_panoramax):
    resp = client.get("/api/streetlevel",
                      params={"south": -16.80, "west": 179.99, "north": -16.79, "east": -179.995})
    assert resp.status_code == 200
    assert len(fake_panoramax.boxes) == 2
    assert fake_panoramax.boxes[0][3] == 180.0 and fake_panoramax.boxes[1][1] == -180.0


def test_source_failure_is_a_sentence(client, monkeypatch):
    monkeypatch.setattr(streetlevel, "fetch_panoramax",
                        FakeSource(streetlevel.SourceDown(streetlevel.PANORAMAX_DOWN)))
    monkeypatch.delenv("MAPILLARY_TOKEN", raising=False)
    resp = client.get("/api/streetlevel", params=SMALL_BOX)
    body = resp.json()
    assert resp.status_code == 200 and body["images"] == []
    assert body["error"] == streetlevel.PANORAMAX_DOWN and body["failed"] == ["panoramax"]


def test_one_source_failing_keeps_the_other(client, monkeypatch, fake_panoramax):
    monkeypatch.setenv("MAPILLARY_TOKEN", TOKEN)
    monkeypatch.setattr(streetlevel, "fetch_mapillary",
                        FakeSource(streetlevel.SourceDown(streetlevel.MAPILLARY_REFUSED)))
    body = client.get("/api/streetlevel", params=SMALL_BOX).json()
    assert body["count"] == 3 and body["failed"] == ["mapillary"]
    assert "MAPILLARY_TOKEN" in body["error"]


def test_failure_is_not_cached(client, monkeypatch):
    down = FakeSource(streetlevel.SourceDown(streetlevel.PANORAMAX_DOWN))
    monkeypatch.setattr(streetlevel, "fetch_panoramax", down)
    client.get("/api/streetlevel", params=SMALL_BOX)
    down.answer = load("panoramax_search.json")
    assert client.get("/api/streetlevel", params=SMALL_BOX).json()["count"] == 3
    assert len(down.boxes) == 2


def test_answers_are_cached(client, fake_panoramax):
    client.get("/api/streetlevel", params=SMALL_BOX)
    client.get("/api/streetlevel", params=SMALL_BOX)
    assert len(fake_panoramax.boxes) == 1


def _img(source: str, n: int) -> StreetImage:
    return StreetImage(id=f"{source}{n}", source=source, lon=0.0, lat=0.0, captured=None,
                       heading=None, is360=False, thumb_url="https://t", image_url="https://i",
                       page_url="https://p", author="a", license="CC-BY-SA-4.0")


def test_merge_takes_turns_and_caps():
    pmx = [_img("panoramax", n) for n in range(400)]
    mly = [_img("mapillary", n) for n in range(400)]
    out, cut = merge([pmx, mly + [mly[0]]])
    assert len(out) == 500 and cut
    assert sum(1 for i in out if i.source == "mapillary") == 250
    out, cut = merge([pmx[:3], mly[:2]])
    assert [i.id for i in out] == ["panoramax0", "mapillary0", "panoramax1", "mapillary1",
                                   "panoramax2"] and not cut


# ---------------------------------------------------------------- real fetchers, mocked transport


def _run_with(monkeypatch, handler, coro_fn):
    monkeypatch.setattr(streetlevel, "_transport", httpx.MockTransport(handler))
    return asyncio.run(coro_fn())


def test_mapillary_token_goes_in_a_header(monkeypatch):
    seen: list[httpx.Request] = []

    def handler(request: httpx.Request) -> httpx.Response:
        seen.append(request)
        return httpx.Response(200, json=load("mapillary_images.json"))

    data = _run_with(monkeypatch, handler,
                     lambda: streetlevel.fetch_mapillary((48.85, 2.34, 48.86, 2.35), TOKEN))
    assert len(data["data"]) == 3
    req = seen[0]
    assert req.headers["Authorization"] == "OAuth " + TOKEN
    assert TOKEN not in str(req.url) and "secret" not in str(req.url)
    assert req.url.params["bbox"] == "2.340,48.850,2.350,48.860"
    assert "captured_at" in req.url.params["fields"]
    assert req.headers["User-Agent"].startswith("vantage/0.2 (worldview")


def test_panoramax_request_shape(monkeypatch):
    seen: list[httpx.Request] = []

    def handler(request: httpx.Request) -> httpx.Response:
        seen.append(request)
        return httpx.Response(200, json=load("panoramax_search.json"))

    _run_with(monkeypatch, handler,
              lambda: streetlevel.fetch_panoramax((48.856, 2.347, 48.86, 2.353)))
    assert seen[0].url.host == "api.panoramax.xyz"
    assert seen[0].url.params["bbox"] == "2.347,48.856,2.353,48.860"
    assert seen[0].url.params["limit"] == "500"


@pytest.mark.parametrize(("status", "sentence"), [
    (429, streetlevel.PANORAMAX_BUSY),
    (503, streetlevel.PANORAMAX_DOWN),
])
def test_rate_limited_panoramax_says_so(monkeypatch, status, sentence):
    def handler(request: httpx.Request) -> httpx.Response:
        return httpx.Response(status, text="busy")

    with pytest.raises(streetlevel.SourceDown) as err:
        _run_with(monkeypatch, handler,
                  lambda: streetlevel.fetch_panoramax((48.856, 2.347, 48.86, 2.353)))
    assert str(err.value) == sentence


@pytest.mark.parametrize(("status", "sentence"), [
    (401, streetlevel.MAPILLARY_REFUSED),
    (429, streetlevel.MAPILLARY_BUSY),
    (500, streetlevel.MAPILLARY_DOWN),
])
def test_mapillary_failures_say_so(monkeypatch, status, sentence):
    def handler(request: httpx.Request) -> httpx.Response:
        return httpx.Response(status, json={"error": {"message": "nope"}})

    with pytest.raises(streetlevel.SourceDown) as err:
        _run_with(monkeypatch, handler,
                  lambda: streetlevel.fetch_mapillary((48.85, 2.34, 48.86, 2.35), TOKEN))
    assert str(err.value) == sentence and TOKEN not in str(err.value)


def test_timeout_and_bad_json_say_so(monkeypatch):
    def timeout(request: httpx.Request) -> httpx.Response:
        raise httpx.ReadTimeout("slow", request=request)

    with pytest.raises(streetlevel.SourceDown, match="did not answer"):
        _run_with(monkeypatch, timeout,
                  lambda: streetlevel.fetch_panoramax((48.856, 2.347, 48.86, 2.353)))

    def garbage(request: httpx.Request) -> httpx.Response:
        return httpx.Response(200, text="<html>maintenance</html>")

    with pytest.raises(streetlevel.SourceDown, match="did not answer"):
        _run_with(monkeypatch, garbage,
                  lambda: streetlevel.fetch_panoramax((48.856, 2.347, 48.86, 2.353)))


def test_route_registered_in_app():
    from sda.api import app

    r = TestClient(app).get("/api/streetlevel",
                            params={"south": 48.0, "west": 2.0, "north": 48.5, "east": 2.5})
    assert r.status_code == 400 and r.json()["detail"] == "Zoom in to see street-level imagery"


# ---------------------------------------------------------------- back in time (P7)
#
# tests/data/panoramax_captures.json: eight real Panoramax pictures captured
# 2026-11-23 round one spot in central Paris (2.3482279, 48.8584329), one per
# capture month: six within 15 m (2023-04 to 2025-12) and two 29 m and 33 m away.

SPOT = (2.3482279, 48.8584329)
INSIDE_MONTHS = ["2023-04", "2024-10", "2025-05", "2025-07", "2025-08", "2025-12"]


def test_capture_dates_within_15m():
    imgs = parse_panoramax(load("panoramax_captures.json"))
    assert len(imgs) == 8
    got = streetlevel.captures_by_month(imgs, *SPOT)
    assert [streetlevel.capture_month(i) for i in got] == INSIDE_MONTHS
    assert all(streetlevel.distance_m(*SPOT, i.lon, i.lat) <= 15.0 for i in got)
    # a second 2023-04 picture further off loses to the nearer one; undated ones never count
    first = next(i for i in imgs if streetlevel.capture_month(i) == "2023-04")
    far = replace(first, id="far", lon=SPOT[0] + 0.00012)          # about 9 m east
    undated = replace(first, id="undated", captured=None, lon=SPOT[0])
    again = streetlevel.captures_by_month([far, *imgs, undated], *SPOT)
    assert [i.id for i in again if streetlevel.capture_month(i) == "2023-04"] == [first.id]
    assert "undated" not in [i.id for i in again]
    # a wider radius takes in the two further months
    assert len(streetlevel.captures_by_month(imgs, *SPOT, radius_m=40.0)) == 8


def test_before_after_filter(client, monkeypatch):
    fake = FakeSource(load("panoramax_captures.json"))
    monkeypatch.setattr(streetlevel, "fetch_panoramax", fake)
    monkeypatch.delenv("MAPILLARY_TOKEN", raising=False)
    params = {**SMALL_BOX, "after": "2024-01-01", "before": "2025-06-30"}
    body = client.get("/api/streetlevel", params=params).json()
    months = sorted(i["captured"][:7] for i in body["images"])
    assert months == ["2024-07", "2024-10", "2025-05"]
    assert body["after"] == "2024-01-01" and body["before"] == "2025-06-30"
    assert fake.windows == [(date(2024, 1, 1), date(2025, 6, 30))]   # asked upstream too
    only_old = client.get("/api/streetlevel", params={**SMALL_BOX, "before": "2023-12-31"}).json()
    assert [i["captured"][:7] for i in only_old["images"]] == ["2023-04"]
    assert "after" in only_old and only_old["after"] is None
    plain = client.get("/api/streetlevel", params=SMALL_BOX).json()
    assert plain["count"] == 8 and "after" not in plain
    assert fake.windows[-1] is None          # no window, no extra argument
    assert len(fake.windows) == 3            # each window is its own cache entry


def test_before_after_refused_when_reversed_or_malformed(client, fake_panoramax):
    bad = client.get("/api/streetlevel",
                     params={**SMALL_BOX, "after": "2025-01-01", "before": "2024-01-01"})
    assert bad.status_code == 400 and bad.json()["detail"] == "'after' is later than 'before'"
    assert client.get("/api/streetlevel",
                      params={**SMALL_BOX, "after": "June 2020"}).status_code == 422


def test_date_window_goes_upstream(monkeypatch):
    seen: list[httpx.Request] = []

    def handler(request: httpx.Request) -> httpx.Response:
        seen.append(request)
        name = ("panoramax_captures.json" if request.url.host == "api.panoramax.xyz"
                else "mapillary_images.json")
        return httpx.Response(200, json=load(name))

    box = (48.858, 2.347, 48.859, 2.349)

    async def both():
        await streetlevel.fetch_panoramax(box, window=(date(2019, 1, 1), date(2021, 12, 31)))
        await streetlevel.fetch_panoramax(box, window=(None, date(2021, 12, 31)))
        await streetlevel.fetch_mapillary(box, TOKEN, window=(date(2019, 1, 1), None))

    _run_with(monkeypatch, handler, both)
    assert seen[0].url.params["datetime"] == "2019-01-01T00:00:00Z/2021-12-31T23:59:59Z"
    assert seen[1].url.params["datetime"] == "../2021-12-31T23:59:59Z"
    assert seen[2].url.params["start_captured_at"] == "2019-01-01T00:00:00Z"
    assert "end_captured_at" not in seen[2].url.params


def test_captures_route(client, monkeypatch):
    fake = FakeSource(load("panoramax_captures.json"))
    monkeypatch.setattr(streetlevel, "fetch_panoramax", fake)
    monkeypatch.delenv("MAPILLARY_TOKEN", raising=False)
    body = client.get("/api/streetlevel/captures",
                      params={"lat": SPOT[1], "lon": SPOT[0]}).json()
    assert body["months"] == INSIDE_MONTHS and body["count"] == 6
    assert body["captures"][0]["month"] == "2023-04" and body["captures"][0]["page_url"]
    assert body["radius_m"] == 15.0 and body["sources"] == ["panoramax"]
    s, w, n, e = fake.boxes[0]
    assert n - s <= 0.0021 and e - w <= 0.0021              # a box just round the spot
    assert client.get("/api/streetlevel/captures",
                      params={"lat": 1, "lon": 1, "radius": 500}).status_code == 422


def test_captures_route_source_down_is_a_sentence(client, monkeypatch):
    monkeypatch.setattr(streetlevel, "fetch_panoramax",
                        FakeSource(streetlevel.SourceDown(streetlevel.PANORAMAX_BUSY)))
    monkeypatch.delenv("MAPILLARY_TOKEN", raising=False)
    body = client.get("/api/streetlevel/captures", params={"lat": 48.85, "lon": 2.35}).json()
    assert body["error"] == streetlevel.PANORAMAX_BUSY and body["captures"] == []
