"""Snow depth on every named California peak from NOAA SNODAS (/api/snow/california).

SNODAS (NOAA NOHRSC Snow Data Assimilation System, archived by NSIDC as G02158) is
a daily 1 km grid of modelled snow over the lower 48. Each day is one tar of about
16 MB at ``URL_TEMPLATE``; inside, every product is a gzipped ``.dat`` (big-endian
int16, row-major, north row first) with a gzipped ``.txt`` header that gives the
grid size, the top-left corner and the cell size. Products used here:

* 1036 snow depth, millimetres (``Meters / 1000``);
* 1034 snow water equivalent, millimetres.

-9999 is "no data" (water, outside the mask). The value for a peak is the 1 km cell
that holds its summit: a model estimate for the cell, not a measurement on the
summit itself, so a narrow ridge often reads lower than its cornices.

The peak list is ``data/ca_peaks.tsv.gz`` (GeoNames summits in California, built by
``scripts/build_ca_peaks.py``). A day's grid is sampled at every peak once and only
those samples are kept, as ``<SDA_SNOW_DIR>/samples/<yyyymmdd>_<fingerprint>.npz``
(a few KB a day; the fingerprint changes when the peak list does). The 7-day change
compares with the day a week before the latest; the season maximum covers the
cached days since 1 October. ``python -m sda.snowdepth backfill`` fills the season.
"""

from __future__ import annotations

import argparse
import asyncio
import gzip
import hashlib
import io
import os
import re
import sys
import tarfile
import time
from collections.abc import Awaitable, Callable
from dataclasses import dataclass
from datetime import UTC, date, datetime, timedelta
from functools import lru_cache
from pathlib import Path
from typing import Any

import httpx
import numpy as np

DIR_ENV = "SDA_SNOW_DIR"
USER_AGENT = "vantage/0.2 (worldview snow depth)"
URL_TEMPLATE = (
    "https://noaadata.apps.nsidc.org/NOAA/G02158/masked/"
    "{y:04d}/{m:02d}_{mon}/SNODAS_{ymd}.tar"
)
PEAKS_PATH = Path(__file__).parent / "data" / "ca_peaks.tsv.gz"
DEPTH_CODE = "1036"
SWE_CODE = "1034"
NODATA = -9999
LOOKBACK_DAYS = 5  # SNODAS posts a day late; try this many days back for the latest grid
CHANGE_DAYS = 7
LATEST_TTL_S = 3600.0
SOURCE = "NOAA NOHRSC SNODAS via NSIDC G02158"
ATTRIBUTION = (
    "Snow: NOAA NOHRSC SNODAS (NSIDC G02158). Peaks: GeoNames (CC BY 4.0)."
)
NOTE = "1 km model grid cell containing the summit; not a point measurement."
COLUMNS = [
    "gid", "name", "lat", "lon", "elev_m", "depth_mm", "swe_mm",
    "change_7d_mm", "season_max_mm", "season_max_date",
]
_MONTHS = ["Jan", "Feb", "Mar", "Apr", "May", "Jun", "Jul", "Aug", "Sep", "Oct", "Nov", "Dec"]


class SnowError(RuntimeError):
    """A SNODAS archive that is missing a product or does not parse."""


# ---------------------------------------------------------------------------
# Peaks
# ---------------------------------------------------------------------------


@dataclass(frozen=True)
class Peaks:
    gid: np.ndarray  # int64
    name: tuple[str, ...]
    lat: np.ndarray  # float64
    lon: np.ndarray  # float64
    elev_m: np.ndarray  # int32, -1 when unknown

    @property
    def fingerprint(self) -> str:
        return hashlib.sha1(self.gid.astype("<i8").tobytes()).hexdigest()[:12]

    def __len__(self) -> int:
        return len(self.name)


def parse_peaks(text: str) -> Peaks:
    """Rows of ``gid<TAB>name<TAB>lat<TAB>lon<TAB>elev_m`` (elev may be empty)."""
    gids: list[int] = []
    names: list[str] = []
    lats: list[float] = []
    lons: list[float] = []
    elevs: list[int] = []
    for line in text.splitlines():
        if not line or line.startswith("#"):
            continue
        parts = line.split("\t")
        if len(parts) < 5:
            continue
        gids.append(int(parts[0]))
        names.append(parts[1])
        lats.append(float(parts[2]))
        lons.append(float(parts[3]))
        elevs.append(int(parts[4]) if parts[4] else -1)
    return Peaks(
        gid=np.array(gids, dtype=np.int64),
        name=tuple(names),
        lat=np.array(lats, dtype=np.float64),
        lon=np.array(lons, dtype=np.float64),
        elev_m=np.array(elevs, dtype=np.int32),
    )


@lru_cache(maxsize=1)
def load_peaks() -> Peaks:
    with gzip.open(PEAKS_PATH, "rt", encoding="utf-8") as fh:
        return parse_peaks(fh.read())


# ---------------------------------------------------------------------------
# SNODAS archives
# ---------------------------------------------------------------------------


def snodas_url(day: date) -> str:
    return URL_TEMPLATE.format(
        y=day.year, m=day.month, mon=_MONTHS[day.month - 1], ymd=day.strftime("%Y%m%d")
    )


@dataclass(frozen=True)
class GridHeader:
    cols: int
    rows: int
    min_x: float
    max_y: float
    res_x: float
    res_y: float
    nodata: int


def parse_header(text: str) -> GridHeader:
    fields: dict[str, str] = {}
    for line in text.splitlines():
        key, sep, value = line.partition(":")
        if sep:
            fields[key.strip().lower()] = value.strip()

    def num(key: str) -> float:
        try:
            return float(fields[key])
        except (KeyError, ValueError) as exc:
            raise SnowError(f"SNODAS header has no usable '{key}'") from exc

    if fields.get("data bytes per pixel", "2") != "2":
        raise SnowError("SNODAS grid is not 2 bytes per cell")
    return GridHeader(
        cols=int(num("number of columns")),
        rows=int(num("number of rows")),
        min_x=num("minimum x-axis coordinate"),
        max_y=num("maximum y-axis coordinate"),
        res_x=num("x-axis resolution"),
        res_y=num("y-axis resolution"),
        nodata=int(float(fields.get("no data value", str(NODATA)))),
    )


def _member(tar: tarfile.TarFile, code: str, suffix: str) -> bytes:
    tag = "ssmv1" + code
    for info in tar.getmembers():
        if tag in info.name and info.name.endswith(suffix):
            fh = tar.extractfile(info)
            if fh is not None:
                return gzip.decompress(fh.read())
    raise SnowError(f"SNODAS archive has no product {code} ({suffix})")


def sample_product(tar: tarfile.TarFile, code: str, lat: np.ndarray, lon: np.ndarray
                   ) -> np.ndarray:
    """int16 values of one product at each point; NODATA outside the grid."""
    header = parse_header(_member(tar, code, ".txt.gz").decode("ascii", "replace"))
    raw = _member(tar, code, ".dat.gz")
    if len(raw) != header.cols * header.rows * 2:
        raise SnowError(f"SNODAS product {code} is {len(raw)} bytes, header says "
                        f"{header.cols} x {header.rows}")
    grid = np.frombuffer(raw, dtype=">i2").reshape(header.rows, header.cols)
    col = np.floor((lon - header.min_x) / header.res_x).astype(np.int64)
    row = np.floor((header.max_y - lat) / header.res_y).astype(np.int64)
    inside = (col >= 0) & (col < header.cols) & (row >= 0) & (row < header.rows)
    out = np.full(lat.shape, NODATA, dtype=np.int16)
    out[inside] = grid[row[inside], col[inside]]
    out[out == header.nodata] = NODATA
    return out


def sample_archive(blob: bytes, peaks: Peaks) -> dict[str, np.ndarray]:
    try:
        with tarfile.open(fileobj=io.BytesIO(blob), mode="r:") as tar:
            return {
                "depth": sample_product(tar, DEPTH_CODE, peaks.lat, peaks.lon),
                "swe": sample_product(tar, SWE_CODE, peaks.lat, peaks.lon),
            }
    except (tarfile.TarError, OSError, EOFError) as exc:
        raise SnowError(f"SNODAS archive did not unpack: {exc}") from exc


async def fetch_archive(day: date) -> bytes | None:
    """The day's tar, or None when NSIDC has not posted it (404)."""
    async with httpx.AsyncClient(
        timeout=180.0, headers={"User-Agent": USER_AGENT}, follow_redirects=True
    ) as client:
        resp = await client.get(snodas_url(day))
        if resp.status_code == 404:
            return None
        resp.raise_for_status()
        return resp.content


# Tests replace this with a fake.
Fetcher = Callable[[date], Awaitable[bytes | None]]
_fetch: Fetcher = fetch_archive


# ---------------------------------------------------------------------------
# Per-day sample cache
# ---------------------------------------------------------------------------


def snow_dir() -> Path:
    """SDA_SNOW_DIR, else the user cache dir; never the repository."""
    configured = os.environ.get(DIR_ENV, "").strip()
    if configured:
        return Path(configured)
    local = os.environ.get("LOCALAPPDATA", "").strip()
    if local:
        return Path(local) / "sda" / "snow"
    xdg = os.environ.get("XDG_CACHE_HOME", "").strip()
    base = Path(xdg) if xdg else Path.home() / ".cache"
    return base / "sda" / "snow"


def _sample_path(day: date, peaks: Peaks) -> Path:
    return snow_dir() / "samples" / f"{day:%Y%m%d}_{peaks.fingerprint}.npz"


def read_cached(day: date, peaks: Peaks) -> dict[str, np.ndarray] | None:
    path = _sample_path(day, peaks)
    if not path.exists():
        return None
    try:
        with np.load(path) as data:
            depth, swe = data["depth"], data["swe"]
    except (OSError, KeyError, ValueError):
        return None
    if depth.shape != (len(peaks),) or swe.shape != (len(peaks),):
        return None
    return {"depth": depth, "swe": swe}


def _write_cached(day: date, peaks: Peaks, samples: dict[str, np.ndarray]) -> None:
    path = _sample_path(day, peaks)
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_name(path.stem + ".tmp.npz")
    np.savez_compressed(tmp, depth=samples["depth"], swe=samples["swe"])
    os.replace(tmp, path)


def cached_days(peaks: Peaks) -> list[date]:
    folder = snow_dir() / "samples"
    if not folder.is_dir():
        return []
    pattern = re.compile(r"^(\d{8})_" + re.escape(peaks.fingerprint) + r"\.npz$")
    days = []
    for entry in folder.iterdir():
        m = pattern.match(entry.name)
        if m:
            days.append(datetime.strptime(m.group(1), "%Y%m%d").date())
    return sorted(days)


async def day_samples(day: date, peaks: Peaks, fetch: bool = True
                      ) -> dict[str, np.ndarray] | None:
    """Samples for one day from the cache, else fetched and cached; None if not posted."""
    cached = read_cached(day, peaks)
    if cached is not None or not fetch:
        return cached
    blob = await _fetch(day)
    if blob is None:
        return None
    samples = await asyncio.to_thread(sample_archive, blob, peaks)
    _write_cached(day, peaks, samples)
    return samples


# ---------------------------------------------------------------------------
# The answer
# ---------------------------------------------------------------------------


def season_start(day: date) -> date:
    return date(day.year if day.month >= 10 else day.year - 1, 10, 1)


def _value(v: int) -> int | None:
    return None if v == NODATA or v < 0 else int(v)


def build_rows(peaks: Peaks, latest: dict[str, np.ndarray],
               week_ago: dict[str, np.ndarray] | None,
               season: list[tuple[date, np.ndarray]]) -> list[list[Any]]:
    depth = latest["depth"].astype(np.int32)
    swe = latest["swe"].astype(np.int32)
    valid = depth != NODATA
    if week_ago is not None:
        old = week_ago["depth"].astype(np.int32)
        change = np.where(valid & (old != NODATA), depth - old, NODATA)
    else:
        change = np.full(depth.shape, NODATA, dtype=np.int32)
    max_mm = np.full(depth.shape, NODATA, dtype=np.int32)
    max_day = np.full(depth.shape, -1, dtype=np.int32)
    for i, (_day, d) in enumerate(season):
        d32 = d.astype(np.int32)
        better = (d32 != NODATA) & (d32 > max_mm)
        max_mm[better] = d32[better]
        max_day[better] = i
    rows: list[list[Any]] = []
    for i in range(len(peaks)):
        elev = int(peaks.elev_m[i])
        rows.append([
            int(peaks.gid[i]),
            peaks.name[i],
            round(float(peaks.lat[i]), 5),
            round(float(peaks.lon[i]), 5),
            elev if elev >= 0 else None,
            _value(int(depth[i])),
            _value(int(swe[i])),
            None if change[i] == NODATA else int(change[i]),
            _value(int(max_mm[i])),
            season[int(max_day[i])][0].isoformat() if max_day[i] >= 0 else None,
        ])
    rows.sort(key=lambda r: (-(r[5] if r[5] is not None else -1), r[1]))
    return rows


def _empty(error: str) -> dict[str, Any]:
    return {
        "error": error, "date": None, "stale_days": None, "source": SOURCE,
        "attribution": ATTRIBUTION, "note": NOTE, "season_start": None, "season_days": 0,
        "columns": COLUMNS, "rows": [], "count": 0,
    }


@dataclass
class _Latest:
    day: date | None = None
    checked: float = 0.0
    answer: dict[str, Any] | None = None


_state = _Latest()
_lock = asyncio.Lock()


def reset() -> None:
    """Forget the in-memory answer (tests change SDA_SNOW_DIR and the fetcher)."""
    global _state, _lock
    _state = _Latest()
    _lock = asyncio.Lock()


def _today() -> date:
    return datetime.now(UTC).date()


async def california_snow(today: date | None = None) -> dict[str, Any]:
    """The /api/snow/california answer; cached in memory for an hour."""
    async with _lock:
        now = time.monotonic()
        if _state.answer is not None and now - _state.checked < LATEST_TTL_S:
            return _state.answer
        answer = await _build(today or _today())
        if answer["error"] is None:
            _state.answer, _state.checked, _state.day = answer, now, date.fromisoformat(
                answer["date"])
        return answer


async def _build(today: date) -> dict[str, Any]:
    try:
        peaks = load_peaks()
    except OSError:
        return _empty("The California peak list is missing from this install.")
    latest_day: date | None = None
    latest: dict[str, np.ndarray] | None = None
    try:
        for back in range(LOOKBACK_DAYS):
            day = today - timedelta(days=back)
            latest = await day_samples(day, peaks)
            if latest is not None:
                latest_day = day
                break
    except (httpx.HTTPError, SnowError) as exc:
        return _empty(f"SNODAS could not be loaded ({type(exc).__name__}). Try again later.")
    if latest is None or latest_day is None:
        return _empty(f"No SNODAS grid was posted in the last {LOOKBACK_DAYS} days.")
    try:
        week_ago = await day_samples(latest_day - timedelta(days=CHANGE_DAYS), peaks)
    except (httpx.HTTPError, SnowError):
        week_ago = None  # the change column is optional; the depths still stand
    start = season_start(latest_day)
    season: list[tuple[date, np.ndarray]] = []
    for day in cached_days(peaks):
        if start <= day <= latest_day:
            cached = read_cached(day, peaks)
            if cached is not None:
                season.append((day, cached["depth"]))
    rows = build_rows(peaks, latest, week_ago, season)
    return {
        "error": None,
        "date": latest_day.isoformat(),
        "stale_days": (today - latest_day).days,
        "source": SOURCE,
        "attribution": ATTRIBUTION,
        "note": NOTE,
        "season_start": start.isoformat(),
        "season_days": len(season),
        "columns": COLUMNS,
        "rows": rows,
        "count": len(rows),
    }


# ---------------------------------------------------------------------------
# CLI
# ---------------------------------------------------------------------------


async def backfill(start: date, end: date) -> tuple[int, int]:
    """Fetch and cache every missing day from start to end; (fetched, missing)."""
    peaks = load_peaks()
    fetched = missing = 0
    day = start
    while day <= end:
        if read_cached(day, peaks) is None:
            try:
                got = await day_samples(day, peaks)
            except (httpx.HTTPError, SnowError) as exc:
                print(f"[snow] {day} failed: {exc}", flush=True)
                got = None
            if got is None:
                missing += 1
            else:
                fetched += 1
                print(f"[snow] {day} cached", flush=True)
        day += timedelta(days=1)
    return fetched, missing


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(prog="python -m sda.snowdepth")
    sub = parser.add_subparsers(dest="cmd", required=True)
    bf = sub.add_parser("backfill", help="cache every day of the snow season so far")
    bf.add_argument("--since", help="first day, YYYY-MM-DD (default 1 October)")
    sub.add_parser("latest", help="print the top ten peaks by snow depth")
    args = parser.parse_args(argv)
    today = _today()
    if args.cmd == "backfill":
        since = date.fromisoformat(args.since) if args.since else season_start(today)
        fetched, missing = asyncio.run(backfill(since, today))
        print(f"[snow] {fetched} days fetched, {missing} not posted, cache {snow_dir()}")
        return 0
    answer = asyncio.run(california_snow(today))
    if answer["error"]:
        print(answer["error"], file=sys.stderr)
        return 1
    print(f"SNODAS {answer['date']}: {answer['count']} peaks")
    for row in answer["rows"][:10]:
        print(f"  {row[1]:<32} {row[4] or '':>5} m  {row[5] or 0:>5} mm")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
