"""Land classification from the user's own examples (sda.landclassify, /api/classify).

Fixtures:
- tests/data/earthsearch_s2_l2a_kano.json: a real Earth Search v1 item search
  (collection sentinel-2-l2a, bbox 8.55..8.6 E, 11.98..12.03 N, 2024, sorted by
  cloud cover, limit 3) captured 2026-11-23, trimmed to the six band assets
  and the thumbnail.
- tests/data/s2_l2a_b02_cog_head.bin: the first 1,458 bytes (the whole first
  IFD) of that search's first scene's B02.tif on sentinel-cogs.

Earth Search and the band files are replaced by fakes; nothing leaves the machine.
"""

from __future__ import annotations

import asyncio
import json
import struct
import zlib
from pathlib import Path
from typing import Any

import numpy as np
import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

from sda import landclassify as lc
from sda.routes.landclassify import router

DATA = Path(__file__).resolve().parent / "data"


def stac_fixture() -> dict[str, Any]:
    return json.loads((DATA / "earthsearch_s2_l2a_kano.json").read_text(encoding="utf-8"))


@pytest.fixture(autouse=True)
def _fresh() -> None:
    lc.clear_cache()


# ----------------------------------------------------------------------- STAC


def test_parse_stac_fixture() -> None:
    scenes = lc.parse_stac_items(stac_fixture())
    assert [s.id for s in scenes] == [
        "S2B_32PMU_20240213_0_L2A",
        "S2B_32PMU_20240104_0_L2A",
        "S2A_32PMU_20241114_0_L2A",
    ]
    s = scenes[0]
    assert s.epsg == 32632 and s.date == "2024-02-13" and s.cloud_cover == pytest.approx(0.000443)
    assert list(s.bands) == list(lc.BAND_ORDER)
    assert s.bands["B02"].href.endswith("/B02.tif")
    assert s.bands["B12"].href.endswith("/B12.tif")
    assert s.bands["B02"].transform[:3] == (10.0, 0.0, 399960.0)
    assert s.bands["B11"].transform[0] == 20.0 and s.bands["B11"].shape == (5490, 5490)
    assert s.bands["B04"].scale == 0.0001 and s.bands["B04"].offset == -0.1
    assert s.rings and len(s.rings[0]) == 5


def test_parse_skips_items_without_all_bands() -> None:
    fc = stac_fixture()
    del fc["features"][1]["assets"]["swir22"]
    assert [s.id for s in lc.parse_stac_items(fc)] == [
        "S2B_32PMU_20240213_0_L2A",
        "S2A_32PMU_20241114_0_L2A",
    ]


def test_choose_scene_full_cover_then_least_cloud() -> None:
    scenes = lc.parse_stac_items(stac_fixture())
    inside = (12.0, 8.8, 12.1, 8.9)
    best, cover = lc.choose_scene(scenes, inside)  # type: ignore[misc]
    assert best.id == "S2B_32PMU_20240213_0_L2A" and cover == 1.0
    # The footprint's west edge runs through 8.55..8.6 E at 12 N: partly covered.
    part = lc.choose_scene(scenes, (11.98, 8.55, 12.03, 8.6))
    assert part is not None and 0 < part[1] < 0.5
    assert lc.choose_scene(scenes, (30.0, 30.0, 30.05, 30.05)) is None


def test_stac_body_asks_least_cloudy_of_the_year() -> None:
    body = lc.stac_body((12.0, 8.8, 12.1, 8.9), 2023)
    assert body["collections"] == ["sentinel-2-l2a"]
    assert body["bbox"] == [8.8, 12.0, 8.9, 12.1]
    assert body["datetime"].startswith("2023-01-01") and "2023-12-31" in body["datetime"]
    assert body["sortby"][0] == {"field": "properties.eo:cloud_cover", "direction": "asc"}


# ----------------------------------------------------------------------- features


def test_feature_stacking_order() -> None:
    bands = {
        b: np.full((2, 3), 0.01 * (i + 1), dtype=np.float32) for i, b in enumerate(lc.BAND_ORDER)
    }
    feats = lc.stack_features(bands)
    assert feats.shape == (2, 3, 9)
    assert lc.FEATURE_ORDER == ("B02", "B03", "B04", "B08", "B11", "B12", "NDVI", "NDWI", "NDBI")
    assert feats[0, 0, :6] == pytest.approx([0.01, 0.02, 0.03, 0.04, 0.05, 0.06])
    blue, green, red, nir, swir1 = 0.01, 0.02, 0.03, 0.04, 0.05
    assert feats[1, 2, 6] == pytest.approx((nir - red) / (nir + red))
    assert feats[1, 2, 7] == pytest.approx((green - nir) / (green + nir))
    assert feats[1, 2, 8] == pytest.approx((swir1 - nir) / (swir1 + nir))
    assert blue == feats[0, 0, 0]


def test_twenty_metre_bands_land_on_four_ten_metre_cells() -> None:
    """Nearest-neighbour sampling: a 20 m pixel fills the 2 by 2 10 m cells inside it."""
    asset = lc.BandAsset("x", (20.0, 0.0, 0.0, 0.0, -20.0, 40.0), (2, 2), 1e-4, 0.0, 0)
    window = np.array([[1, 2], [3, 4]], dtype=np.uint16)

    async def fake_window(url: str, r0: int, r1: int, c0: int, c1: int) -> np.ndarray:
        return window[r0:r1, c0:c1]

    east, north = np.meshgrid(np.arange(4) * 10 + 5.0, 40 - (np.arange(4) * 10 + 5.0))
    with pytest.MonkeyPatch.context() as mp:
        mp.setattr(lc, "read_window", fake_window)
        got = asyncio.run(lc.sample_band(asset, east, north))
    assert got.tolist() == [[1, 1, 2, 2], [1, 1, 2, 2], [3, 3, 4, 4], [3, 3, 4, 4]]


def test_utm_forward_known_values() -> None:
    e, n = lc.utm_forward(0.0, 9.0, 32, False)
    assert float(e) == pytest.approx(500000.0) and float(n) == pytest.approx(0.0, abs=1e-6)
    # On the central meridian the northing is k0 times the meridian arc,
    # 4,984,944.378 m from the equator to 45 degrees on this ellipsoid.
    e, n = lc.utm_forward(45.0, 9.0, 32, False)
    assert float(n) == pytest.approx(0.9996 * 4984944.378, abs=0.01)
    _, n_south = lc.utm_forward(-45.0, 9.0, 32, True)
    assert float(n_south) == pytest.approx(10_000_000 - 0.9996 * 4984944.378, abs=0.01)
    assert lc.utm_zone_of(32632) == (32, False) and lc.utm_zone_of(32733) == (33, True)


# ----------------------------------------------------------------------- rule


def test_rule_sentence() -> None:
    assert lc.RULE == "Classify needs at least 2 classes with at least 3 points each."
    assert lc.rule_sentence([5]) == lc.RULE
    assert lc.rule_sentence([3, 2]) == lc.RULE
    assert lc.rule_sentence([]) == lc.RULE
    assert lc.rule_sentence([3, 3]) is None
    assert lc.rule_sentence([4, 3, 9]) is None


def test_points_outside_the_box_do_not_count() -> None:
    box = (12.0, 8.8, 12.01, 8.81)
    inside = [[12.005, 8.805]] * 3
    with pytest.raises(lc.ClassifyError) as err:
        lc.collect_training(
            [{"name": "A", "points": inside}, {"name": "B", "points": [[13, 9]] * 3}], box
        )
    assert err.value.status == 400 and err.value.sentence == lc.RULE
    ts = lc.collect_training(
        [{"name": "A", "points": inside}, {"name": "B", "points": inside + [[13, 9]]}], box
    )
    assert ts.outside == 1 and [len(p) for p in ts.points] == [3, 3]


# ----------------------------------------------------------------------- forest


def two_clusters() -> tuple[np.ndarray, np.ndarray, np.ndarray]:
    rng = np.random.default_rng(7)
    water = rng.normal([0.05, 0.04, 0.03, 0.02, 0.01, 0.01], 0.005, (12, 6))
    field = rng.normal([0.04, 0.08, 0.05, 0.35, 0.20, 0.10], 0.005, (12, 6))
    x = np.vstack([water, field]).astype(np.float32)
    y = np.repeat([0, 1], 12)
    probe = np.vstack(
        [rng.normal(water.mean(0), 0.005, (50, 6)), rng.normal(field.mean(0), 0.005, (50, 6))]
    ).astype(np.float32)
    return x, y, probe


def test_synthetic_forest_separates_two_pixel_clusters() -> None:
    x, y, probe = two_clusters()
    forest = lc.SmallForest(n_trees=10).fit(x, y)
    assert forest.predict(probe).tolist() == [0] * 50 + [1] * 50
    proba = forest.predict_proba(probe)
    assert proba.shape == (100, 2) and np.allclose(proba.sum(1), 1.0)


def test_fit_forest_falls_back_and_says_so() -> None:
    x, y, probe = two_clusters()
    model, engine = lc.fit_forest(x, y, prefer_sklearn=False)
    assert engine.startswith("built-in random forest")
    assert list(model.predict(probe[:3])) == [0, 0, 0]
    assert "scikit-learn is not installed" in lc.SKLEARN_MISSING


def test_sklearn_forest_when_installed() -> None:
    pytest.importorskip("sklearn")
    x, y, probe = two_clusters()
    model, engine = lc.fit_forest(x, y, prefer_sklearn=True)
    assert engine.startswith("scikit-learn")
    assert list(model.predict(probe)) == [0] * 50 + [1] * 50


# ----------------------------------------------------------------------- COG reader


def test_cog_header_fixture() -> None:
    layout = lc.parse_cog_header((DATA / "s2_l2a_b02_cog_head.bin").read_bytes())
    assert (layout.width, layout.height) == (10980, 10980)
    assert (layout.tile_width, layout.tile_height) == (1024, 1024)
    assert layout.tiles_across == 11 and len(layout.offsets) == 121
    assert layout.compression == 8 and layout.predictor == 2 and layout.bits == 16
    assert layout.pixel_scale[:2] == (10.0, 10.0)
    assert layout.tiepoint[3:5] == (399960.0, 1400040.0)  # the STAC proj:transform origin


def test_cog_header_cut_short_asks_for_more() -> None:
    head = (DATA / "s2_l2a_b02_cog_head.bin").read_bytes()
    with pytest.raises(lc.NeedMoreBytes) as more:
        lc.parse_cog_header(head[:600])
    assert more.value.needed > 600


def make_tiff(img: np.ndarray, tile: int) -> bytes:
    """A little-endian tiled uint16 TIFF, deflate with the horizontal predictor."""
    h, w = img.shape
    across, down = -(-w // tile), -(-h // tile)
    blobs = []
    for tr in range(down):
        for tc in range(across):
            t = np.zeros((tile, tile), dtype=np.uint16)
            part = img[tr * tile : (tr + 1) * tile, tc * tile : (tc + 1) * tile]
            t[: part.shape[0], : part.shape[1]] = part
            diff = t.copy()
            diff[:, 1:] = t[:, 1:] - t[:, :-1]
            blobs.append(zlib.compress(diff.astype("<u2").tobytes()))
    n = across * down
    entries = 10
    ifd = 8
    arrays = ifd + 2 + entries * 12 + 4
    offs_at, counts_at = arrays, arrays + 4 * n
    data_at = counts_at + 4 * n
    offsets, pos = [], data_at
    for b in blobs:
        offsets.append(pos)
        pos += len(b)

    def entry(tag: int, typ: int, count: int, value: int) -> bytes:
        return struct.pack("<HHII", tag, typ, count, value)

    out = b"II" + struct.pack("<HI", 42, ifd) + struct.pack("<H", entries)
    out += entry(256, 3, 1, w) + entry(257, 3, 1, h) + entry(258, 3, 1, 16)
    out += entry(259, 3, 1, 8) + entry(277, 3, 1, 1) + entry(317, 3, 1, 2)
    out += entry(322, 3, 1, tile) + entry(323, 3, 1, tile)
    out += entry(324, 4, n, offs_at) + entry(325, 4, n, counts_at) + struct.pack("<I", 0)
    out += struct.pack(f"<{n}I", *offsets) + struct.pack(f"<{n}I", *[len(b) for b in blobs])
    return out + b"".join(blobs)


def test_read_window_from_a_tiled_deflate_tiff(monkeypatch: pytest.MonkeyPatch) -> None:
    img = (np.arange(10 * 9, dtype=np.uint16).reshape(10, 9) * 731) % 60000
    blob = make_tiff(img, 4)
    reads: list[tuple[int, int]] = []

    async def fake_range(url: str, start: int, length: int) -> bytes:
        reads.append((start, length))
        return blob[start : start + length]

    monkeypatch.setattr(lc, "get_range", fake_range)
    got = asyncio.run(lc.read_window("mem://x.tif", 3, 9, 2, 7))
    assert got.tolist() == img[3:9, 2:7].tolist()
    # One header read, then the touched tiles in as few runs as they allow.
    assert reads[0] == (0, 65536) and len(reads) == 2


def test_coalesce_merges_adjacent_tiles() -> None:
    assert lc.coalesce([(100, 10), (110, 5), (5_000_000, 3)]) == [(100, 15), (5_000_000, 3)]
    assert lc.coalesce([(0, 0)]) == []


# ----------------------------------------------------------------------- routes


class FakeStac:
    def __init__(self, status: int = 200) -> None:
        self.status = status
        self.bodies: list[dict[str, Any]] = []

    async def __call__(self, body: dict[str, Any]) -> tuple[int, Any]:
        self.bodies.append(body)
        return (self.status, stac_fixture()) if self.status == 200 else (self.status, None)


@pytest.fixture
def client() -> TestClient:
    app = FastAPI()
    app.include_router(router)
    return TestClient(app)


BOX = {"south": 12.0, "west": 8.8, "north": 12.01, "east": 8.81}
WEST_HALF = [[12.004, 8.802], [12.006, 8.801], [12.008, 8.803]]
EAST_HALF = [[12.004, 8.808], [12.006, 8.807], [12.002, 8.809]]


def fake_bands(split_east: float) -> Any:
    """Water west of ``split_east`` (UTM metres), vegetation east of it, every band."""
    values = {
        "B02": (500, 400),
        "B03": (450, 800),
        "B04": (300, 500),
        "B08": (200, 3500),
        "B11": (100, 2000),
        "B12": (80, 1000),
    }

    async def fake_sample(asset: lc.BandAsset, east: np.ndarray, north: np.ndarray) -> np.ndarray:
        band = asset.href.rsplit("/", 1)[-1].split(".")[0]
        water, veg = values[band]
        return np.where(east < split_east, water, veg).astype(np.uint16) + 1000

    return fake_sample


def test_classify_route_splits_the_view(
    monkeypatch: pytest.MonkeyPatch, client: TestClient
) -> None:
    stac = FakeStac()
    monkeypatch.setattr(lc, "post_stac", stac)
    monkeypatch.setattr(lc, "FOREST_TREES", 10)
    split, _ = lc.utm_forward(12.005, 8.805, 32, False)
    monkeypatch.setattr(lc, "sample_band", fake_bands(float(split)))
    body = dict(
        BOX,
        year=2024,
        classes=[
            {"name": "Water", "color": "#1e6eff", "points": WEST_HALF},
            {"name": "Fields", "color": "#3c9a3c", "points": EAST_HALF + [[13.0, 9.0]]},
        ],
    )
    r = client.post("/api/classify", json=body)
    assert r.status_code == 200
    out = r.json()
    assert "error" not in out
    assert out["scene"]["id"] == "S2B_32PMU_20240213_0_L2A" and out["scene"]["coverage"] == 1.0
    labels = np.frombuffer(
        __import__("base64").b64decode(out["labels_b64"]), dtype=np.uint8
    ).reshape(out["rows"], out["cols"])
    assert labels[:, :5].tolist() == [[0] * 5] * out["rows"]
    assert labels[:, -5:].tolist() == [[1] * 5] * out["rows"]
    names = [c["name"] for c in out["classes"]]
    assert names == ["Water", "Fields"]
    assert out["classes"][0]["percent"] + out["classes"][1]["percent"] == pytest.approx(
        100, abs=0.2
    )
    assert out["features"] == list(lc.FEATURE_ORDER)
    assert any("outside the classified box" in n for n in out["notes"])
    assert "Copernicus Sentinel data 2024" in out["credit"]
    assert len(stac.bodies) == 1


def test_route_says_the_rule(client: TestClient, monkeypatch: pytest.MonkeyPatch) -> None:
    stac = FakeStac()
    monkeypatch.setattr(lc, "post_stac", stac)
    body = dict(BOX, year=2024, classes=[{"name": "Water", "points": WEST_HALF}])
    r = client.post("/api/classify", json=body)
    assert r.status_code == 400 and r.json()["detail"] == lc.RULE
    assert stac.bodies == []  # refused before any network


def test_route_refuses_large_and_antimeridian_views(client: TestClient) -> None:
    cls = [{"name": "A", "points": WEST_HALF}, {"name": "B", "points": EAST_HALF}]
    big = dict(south=12.0, west=8.8, north=12.2, east=8.9, year=2024, classes=cls)
    r = client.post("/api/classify", json=big)
    assert r.status_code == 400 and r.json()["detail"] == lc.TOO_LARGE
    across = dict(south=-17.0, west=179.97, north=-16.95, east=-179.98, year=2024, classes=cls)
    r = client.post("/api/classify", json=across)
    assert r.status_code == 400 and r.json()["detail"] == lc.ACROSS_180
    r = client.post("/api/classify", json=dict(BOX, year=2010, classes=cls))
    assert r.status_code == 400 and r.json()["detail"].startswith("Pick a year from 2017")


@pytest.mark.parametrize(("status", "sentence"), [(0, lc.STAC_DOWN), (429, lc.STAC_LIMITED)])
def test_stac_failure_is_a_sentence(
    client: TestClient, monkeypatch: pytest.MonkeyPatch, status: int, sentence: str
) -> None:
    monkeypatch.setattr(lc, "post_stac", FakeStac(status))
    r = client.get("/api/classify/scene", params=dict(BOX, year=2024))
    assert r.status_code == 200 and r.json() == {"error": sentence}


def test_no_scene_is_a_sentence(client: TestClient, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(lc, "post_stac", FakeStac())
    r = client.get(
        "/api/classify/scene",
        params={"south": 30, "west": 30, "north": 30.05, "east": 30.05, "year": 2024},
    )
    assert r.json()["error"].startswith("No Sentinel-2 scene with under 40% cloud")


def test_scene_route_and_cache(client: TestClient, monkeypatch: pytest.MonkeyPatch) -> None:
    stac = FakeStac()
    monkeypatch.setattr(lc, "post_stac", stac)
    for _ in range(2):
        r = client.get("/api/classify/scene", params=dict(BOX, year=2024))
        assert r.json()["scene"]["date"] == "2024-02-13"
    assert len(stac.bodies) == 1


def test_band_files_failing_is_a_sentence(
    client: TestClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    import httpx

    monkeypatch.setattr(lc, "post_stac", FakeStac())

    async def broken(*_a: Any) -> np.ndarray:
        raise httpx.ConnectError("offline")

    monkeypatch.setattr(lc, "sample_band", broken)
    cls = [{"name": "A", "points": WEST_HALF}, {"name": "B", "points": EAST_HALF}]
    r = client.post("/api/classify", json=dict(BOX, year=2024, classes=cls))
    assert r.status_code == 200
    assert r.json()["error"].startswith("The Sentinel-2 bands for scene S2B_32PMU_20240213_0_L2A")


def test_alphaearth_is_off_and_says_why(client: TestClient) -> None:
    opts = client.get("/api/classify/options").json()
    ae = [s for s in opts["sources"] if s["id"] == "alphaearth"][0]
    assert ae["available"] is False and "Earth Engine registration" in ae["note"]
    assert opts["rule"] == lc.RULE and opts["max_span_deg"] == 0.1
    cls = [{"name": "A", "points": WEST_HALF}, {"name": "B", "points": EAST_HALF}]
    r = client.post("/api/classify", json=dict(BOX, year=2024, classes=cls, source="alphaearth"))
    assert r.status_code == 501 and r.json()["detail"] == lc.ALPHAEARTH_NOTE
