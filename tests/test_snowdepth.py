"""California peak snow depth (sda.snowdepth, /api/snow/california).

SNODAS archives are built here in the real layout: a plain tar of gzipped
``.txt`` headers and gzipped big-endian int16 ``.dat`` grids, named like
``us_ssmv11036tS__T0001TTNATS<yyyymmdd>05HP001``. The grid is 4 columns by 3
rows of 1 degree from 124 W, 42 N, so each test peak sits in a known cell.
NSIDC is replaced by a fake that serves archives by day and records requests.
"""

from __future__ import annotations

import gzip
import io
import tarfile
from collections.abc import Iterator
from datetime import date, timedelta
from pathlib import Path

import httpx
import numpy as np
import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

from sda import snowdepth
from sda.routes.snowdepth import router

TODAY = date(2026, 12, 16)

# Three peaks in known cells and one outside the grid.
PEAKS = snowdepth.parse_peaks(
    "# gid\tname\tlat\tlon\telev_m\n"
    "1\tAlpha Peak\t41.5\t-123.5\t3000\n"   # row 0, col 0
    "2\tBeta Dome\t40.5\t-121.5\t\n"        # row 1, col 2
    "3\tGamma Hill\t39.5\t-120.5\t1200\n"   # row 2, col 3
    "4\tOffshore Rock\t38.0\t-130.0\t10\n"  # outside the grid
)


def _header(code: str) -> str:
    return "\n".join([
        f"Description: product {code}",
        "Data units: Meters / 1000.000000",
        "Data bytes per pixel: 2",
        "No data value: -9999.00000000000",
        "Number of columns: 4",
        "Number of rows: 3",
        "Minimum x-axis coordinate: -124.0",
        "Maximum y-axis coordinate: 42.0",
        "X-axis resolution: 1.0",
        "Y-axis resolution: 1.0",
    ]) + "\n"


def make_archive(depth: list[list[int]], swe: list[list[int]] | None = None,
                 day: date = TODAY, drop: str | None = None) -> bytes:
    swe = swe if swe is not None else [[v // 4 if v > 0 else v for v in r] for r in depth]
    buf = io.BytesIO()
    with tarfile.open(fileobj=buf, mode="w:") as tar:
        for code, grid in ((snowdepth.DEPTH_CODE, depth), (snowdepth.SWE_CODE, swe)):
            if code == drop:
                continue
            stem = f"us_ssmv1{code}tS__T0001TTNATS{day:%Y%m%d}05HP001"
            payloads = {
                ".txt.gz": gzip.compress(_header(code).encode("ascii")),
                ".dat.gz": gzip.compress(np.array(grid, dtype=">i2").tobytes()),
            }
            for suffix, payload in payloads.items():
                info = tarfile.TarInfo(stem + suffix)
                info.size = len(payload)
                tar.addfile(info, io.BytesIO(payload))
    return buf.getvalue()


def grid(alpha: int, beta: int, gamma: int) -> list[list[int]]:
    g = [[-9999, 0, 0, 0], [0, 0, 0, 0], [0, 0, 0, 0]]
    g[0][0], g[1][2], g[2][3] = alpha, beta, gamma
    return g


class FakeNsidc:
    def __init__(self, archives: dict[date, bytes], fail: bool = False) -> None:
        self.archives = archives
        self.fail = fail
        self.requests: list[date] = []

    async def __call__(self, day: date) -> bytes | None:
        self.requests.append(day)
        if self.fail:
            raise httpx.ConnectError("refused")
        return self.archives.get(day)


@pytest.fixture
def fake(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> Iterator[FakeNsidc]:
    monkeypatch.setenv(snowdepth.DIR_ENV, str(tmp_path / "snow"))
    nsidc = FakeNsidc({})
    monkeypatch.setattr(snowdepth, "_fetch", nsidc)
    monkeypatch.setattr(snowdepth, "load_peaks", lambda: PEAKS)
    snowdepth.reset()
    yield nsidc
    snowdepth.reset()


def run(today: date = TODAY) -> dict:
    import asyncio
    return asyncio.run(snowdepth.california_snow(today))


def by_name(answer: dict) -> dict[str, dict]:
    cols = answer["columns"]
    return {r[1]: dict(zip(cols, r, strict=True)) for r in answer["rows"]}


# ---------------------------------------------------------------------------
# Parsing and sampling
# ---------------------------------------------------------------------------


def test_url_follows_the_nsidc_layout() -> None:
    assert snowdepth.snodas_url(date(2026, 1, 5)) == (
        "https://noaadata.apps.nsidc.org/NOAA/G02158/masked/2026/01_Jan/SNODAS_20260105.tar"
    )


def test_header_parses_the_grid_geometry() -> None:
    h = snowdepth.parse_header(_header("1036"))
    assert (h.cols, h.rows, h.min_x, h.max_y, h.res_x, h.nodata) == (4, 3, -124.0, 42.0, 1.0,
                                                                      -9999)


def test_header_without_size_is_an_error() -> None:
    with pytest.raises(snowdepth.SnowError):
        snowdepth.parse_header("Description: nothing\n")


def test_each_peak_reads_its_own_cell_and_outside_is_nodata() -> None:
    samples = snowdepth.sample_archive(make_archive(grid(1500, 300, 0)), PEAKS)
    assert samples["depth"].tolist() == [1500, 300, 0, snowdepth.NODATA]
    assert samples["swe"].tolist() == [375, 75, 0, snowdepth.NODATA]


def test_archive_without_depth_product_is_an_error() -> None:
    with pytest.raises(snowdepth.SnowError, match="1036"):
        snowdepth.sample_archive(make_archive(grid(1, 1, 1), drop="1036"), PEAKS)


def test_garbage_is_an_error() -> None:
    with pytest.raises(snowdepth.SnowError):
        snowdepth.sample_archive(b"not a tar at all", PEAKS)


def test_season_starts_on_the_first_of_october() -> None:
    assert snowdepth.season_start(date(2026, 12, 16)) == date(2026, 10, 1)
    assert snowdepth.season_start(date(2027, 3, 1)) == date(2026, 10, 1)
    assert snowdepth.season_start(date(2026, 10, 1)) == date(2026, 10, 1)


# ---------------------------------------------------------------------------
# The answer
# ---------------------------------------------------------------------------


def test_latest_posted_day_wins_and_rows_sort_by_depth(fake: FakeNsidc) -> None:
    yesterday = TODAY - timedelta(days=1)
    fake.archives[yesterday] = make_archive(grid(400, 900, 0), day=yesterday)
    answer = run()
    assert answer["error"] is None
    assert answer["date"] == "2026-12-15" and answer["stale_days"] == 1
    assert fake.requests[:2] == [TODAY, yesterday]
    assert [r[1] for r in answer["rows"]] == ["Beta Dome", "Alpha Peak", "Gamma Hill",
                                              "Offshore Rock"]
    rows = by_name(answer)
    assert rows["Beta Dome"]["depth_mm"] == 900 and rows["Beta Dome"]["elev_m"] is None
    assert rows["Offshore Rock"]["depth_mm"] is None and rows["Offshore Rock"]["swe_mm"] is None
    assert answer["count"] == 4 and answer["columns"] == snowdepth.COLUMNS


def test_change_over_seven_days(fake: FakeNsidc) -> None:
    fake.archives[TODAY] = make_archive(grid(1000, 200, 50))
    fake.archives[TODAY - timedelta(days=7)] = make_archive(grid(600, 500, -9999))
    rows = by_name(run())
    assert rows["Alpha Peak"]["change_7d_mm"] == 400
    assert rows["Beta Dome"]["change_7d_mm"] == -300
    assert rows["Gamma Hill"]["change_7d_mm"] is None  # no data a week ago


def test_change_is_null_without_a_week_old_grid(fake: FakeNsidc) -> None:
    fake.archives[TODAY] = make_archive(grid(1000, 200, 50))
    rows = by_name(run())
    assert all(r["change_7d_mm"] is None for r in rows.values())


def test_season_max_uses_cached_days_since_october(fake: FakeNsidc) -> None:
    fake.archives[date(2026, 9, 30)] = make_archive(grid(5000, 5000, 5000))  # last season
    fake.archives[date(2026, 11, 20)] = make_archive(grid(1800, 100, 0))
    fake.archives[date(2026, 12, 1)] = make_archive(grid(900, 700, 0))
    fake.archives[TODAY] = make_archive(grid(1000, 200, 0))
    import asyncio
    for d in (date(2026, 9, 30), date(2026, 11, 20), date(2026, 12, 1)):
        asyncio.run(snowdepth.day_samples(d, PEAKS))
    answer = run()
    rows = by_name(answer)
    assert answer["season_start"] == "2026-10-01"
    assert answer["season_days"] == 3  # 20 Nov, 1 Dec, today; 30 Sep is last season
    assert (rows["Alpha Peak"]["season_max_mm"], rows["Alpha Peak"]["season_max_date"]) == (
        1800, "2026-11-20")
    assert (rows["Beta Dome"]["season_max_mm"], rows["Beta Dome"]["season_max_date"]) == (
        700, "2026-12-01")
    assert rows["Offshore Rock"]["season_max_mm"] is None


def test_answer_is_cached_in_memory_and_samples_on_disk(fake: FakeNsidc) -> None:
    fake.archives[TODAY] = make_archive(grid(1000, 200, 50))
    first = run()
    asked = len(fake.requests)
    assert run() is first and len(fake.requests) == asked
    snowdepth.reset()
    fake.archives.clear()  # NSIDC gone; the disk cache still answers today
    again = run()
    assert again["error"] is None and by_name(again)["Alpha Peak"]["depth_mm"] == 1000


def test_cache_ignores_samples_for_another_peak_list(fake: FakeNsidc) -> None:
    fake.archives[TODAY] = make_archive(grid(1000, 200, 50))
    run()
    other = snowdepth.parse_peaks("9\tElsewhere\t41.5\t-123.5\t100\n")
    assert snowdepth.read_cached(TODAY, other) is None
    assert snowdepth.cached_days(other) == []
    assert snowdepth.cached_days(PEAKS) == [TODAY]


def test_nothing_posted_is_a_sentence(fake: FakeNsidc) -> None:
    answer = run()
    assert answer["rows"] == [] and answer["count"] == 0
    assert "last 5 days" in answer["error"]
    assert len(fake.requests) == snowdepth.LOOKBACK_DAYS


def test_network_failure_is_a_sentence_and_not_cached(fake: FakeNsidc) -> None:
    fake.fail = True
    answer = run()
    assert answer["error"].startswith("SNODAS could not be loaded") and answer["rows"] == []
    fake.fail = False
    fake.archives[TODAY] = make_archive(grid(10, 20, 30))
    assert run()["error"] is None


def test_route_serves_the_answer(fake: FakeNsidc, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(snowdepth, "_today", lambda: TODAY)
    fake.archives[TODAY] = make_archive(grid(1000, 200, 50))
    app = FastAPI()
    app.include_router(router)
    with TestClient(app) as client:
        resp = client.get("/api/snow/california")
    assert resp.status_code == 200
    body = resp.json()
    assert body["date"] == "2026-12-16" and body["rows"][0][1] == "Alpha Peak"


# ---------------------------------------------------------------------------
# The bundled peak list
# ---------------------------------------------------------------------------


def test_bundled_peak_list_covers_california() -> None:
    snowdepth.load_peaks.cache_clear()
    peaks = snowdepth.load_peaks()
    assert len(peaks) > 5000
    assert len(set(peaks.gid.tolist())) == len(peaks)
    assert ((peaks.lat > 32.0) & (peaks.lat < 42.1)).all()
    assert ((peaks.lon > -124.6) & (peaks.lon < -114.0)).all()
    i = peaks.name.index("Lassen Peak")
    assert 3100 < peaks.elev_m[i] < 3200
    assert any(n == "Mount Whitney" and e > 4300
               for n, e in zip(peaks.name, peaks.elev_m.tolist(), strict=True))
