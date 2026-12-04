"""Lightning flashes from the GOES Geostationary Lightning Mappers (NOAA, keyless).

The GLM on GOES-19 (East, 75.2 W) and GOES-18 (West, 137.0 W) writes a Level 2
"LCFA" file every 20 seconds to NOAA's open data buckets on AWS
(``noaa-goes19`` and ``noaa-goes18``, ``GLM-L2-LCFA/<year>/<day>/<hour>/``). Each
file holds the flashes seen in those 20 seconds: centroid latitude and
longitude, radiant energy, footprint area and the time of the first event.

Coverage is the field of view of the two satellites: the Americas, the
Atlantic and the eastern and central Pacific, roughly 52 N to 52 S. Lightning
over Europe, Africa and Asia is not in this feed and the panel says so.

The files are netCDF-4 (HDF5) and are read with the optional ``h5py`` package
(``pip install -e ".[avwx]"``); without it the route answers with a sentence.
Only new files are fetched on each refresh; parsed files are kept in memory
for the window plus a margin. Flashes seen by both satellites where their
views overlap are counted once (same 0.05 degree cell and half second).

Data: NOAA GOES-R series GLM L2+ LCFA, NOAA Open Data Dissemination (public
domain). Coordinates are geodetic degrees.
"""

from __future__ import annotations

import asyncio
import io
import re
import time
import xml.etree.ElementTree as ET
from collections.abc import Awaitable, Callable, Mapping
from datetime import UTC, datetime, timedelta
from typing import Any

import httpx
import numpy as np

USER_AGENT = "vantage/0.2 (worldview lightning)"
BUCKETS = {"G19": "noaa-goes19", "G18": "noaa-goes18"}
SAT_NAMES = {"G19": "GOES-19 (East)", "G18": "GOES-18 (West)"}
PREFIX = "GLM-L2-LCFA"
LIST_URL = "https://{bucket}.s3.amazonaws.com/?list-type=2&prefix={prefix}"
FILE_URL = "https://{bucket}.s3.amazonaws.com/{key}"
CREDIT = "NOAA GOES-19 and GOES-18 GLM via NOAA Open Data on AWS (public domain)"
COVERAGE = ("GOES-19 and GOES-18 see the Americas, the Atlantic and the eastern and "
            "central Pacific (about 52 N to 52 S); lightning elsewhere is not in this feed.")
NEEDS_H5PY = ('Lightning needs the optional h5py package to read the GOES files: '
              'pip install -e ".[avwx]"')

DEFAULT_MINUTES = 10
MAX_MINUTES = 15
CACHE_S = 60.0
MAX_FLASHES = 10000
FETCH_CONCURRENCY = 8
#: Files are kept this long past the window so a refresh only fetches new ones.
KEEP_MARGIN_S = 300.0

_NAME_TIME = re.compile(r"_s(\d{4})(\d{3})(\d{2})(\d{2})(\d{2})(\d)_")
_S3_NS = "{http://s3.amazonaws.com/doc/2006-03-01/}"
_UNITS_BASE = re.compile(r"seconds since (\d{4}-\d{2}-\d{2})[ T](\d{2}:\d{2}:\d{2}(?:\.\d+)?)")

FIELDS = ("flash_lat", "flash_lon", "flash_energy", "flash_area",
          "flash_time_offset_of_first_event", "flash_quality_flag")

Fetch = Callable[[str], Awaitable[bytes]]
Datasets = Mapping[str, tuple[Any, Mapping[str, Any]]]


class GlmUnavailable(Exception):
    """h5py is not installed, so GLM files cannot be read."""


async def http_get(url: str) -> bytes:
    async with httpx.AsyncClient(timeout=30.0, headers={"User-Agent": USER_AGENT}) as client:
        resp = await client.get(url)
    if resp.status_code >= 400:
        raise httpx.HTTPStatusError(f"{resp.status_code}", request=resp.request,
                                    response=resp)
    return resp.content


def _fetcher(fetch: Fetch | None) -> Fetch:
    return fetch if fetch is not None else http_get


# ---------------------------------------------------------------------------
# File names and listings
# ---------------------------------------------------------------------------


def start_of(key: str) -> float | None:
    """Scan start (epoch seconds) from a GLM file name (``_sYYYYDDDHHMMSSt_``)."""
    m = _NAME_TIME.search(key)
    if not m:
        return None
    year, doy, hh, mm, ss, tenth = (int(g) for g in m.groups())
    base = datetime(year, 1, 1, tzinfo=UTC) + timedelta(days=doy - 1, hours=hh, minutes=mm,
                                                        seconds=ss + tenth / 10.0)
    return base.timestamp()


def hour_prefixes(now: float, minutes: float) -> list[str]:
    """The hourly prefixes covering [now - minutes, now]."""
    out = []
    first = int((now - minutes * 60.0 - 20.0) // 3600)
    for hour in range(first, int(now // 3600) + 1):
        d = datetime.fromtimestamp(hour * 3600, UTC)
        out.append(f"{PREFIX}/{d.year}/{d.timetuple().tm_yday:03d}/{d.hour:02d}/")
    return out


def parse_listing(xml_text: str) -> list[str]:
    root = ET.fromstring(xml_text)
    return [el.text for el in root.iter(f"{_S3_NS}Key") if el.text]


# ---------------------------------------------------------------------------
# Reading a GLM file
# ---------------------------------------------------------------------------


def _attr(value: Any) -> Any:
    if isinstance(value, bytes):
        return value.decode("utf-8", "replace")
    if isinstance(value, np.ndarray):
        return _attr(value.reshape(-1)[0]) if value.size else None
    if isinstance(value, np.generic):
        return value.item()
    return value


def unpack(raw: Any, attrs: Mapping[str, Any]) -> np.ndarray:
    """Packed netCDF values to floats: unsigned view, fill to NaN, scale and offset."""
    a = np.asarray(raw)
    fill = _attr(attrs.get("_FillValue"))
    unsigned = str(_attr(attrs.get("_Unsigned")) or "").lower() == "true"
    if unsigned and a.dtype.kind == "i":
        a = a.astype(a.dtype.str.replace("i", "u"), copy=False)
        if fill is not None:
            fill = int(fill) & ((1 << (8 * a.dtype.itemsize)) - 1)
    out = a.astype(np.float64)
    if fill is not None:
        out[a == fill] = np.nan
    scale = _attr(attrs.get("scale_factor"))
    offset = _attr(attrs.get("add_offset"))
    if scale is not None:
        out = out * float(scale)
    if offset is not None:
        out = out + float(offset)
    return out


def _units_epoch(units: Any) -> float | None:
    m = _UNITS_BASE.search(str(_attr(units) or ""))
    if not m:
        return None
    when = datetime.fromisoformat(f"{m.group(1)}T{m.group(2)}").replace(tzinfo=UTC)
    return when.timestamp()


def parse_glm(ds: Datasets, sat: str) -> list[dict[str, Any]]:
    """Flashes from a GLM file's datasets ({name: (values, attrs)}).

    Flashes with a non-zero quality flag or no position are dropped. Energy is
    returned in femtojoules, area in square kilometres, time as epoch seconds.
    """
    if "flash_lat" not in ds or "flash_lon" not in ds:
        return []
    lat = unpack(*ds["flash_lat"])
    lon = unpack(*ds["flash_lon"])
    n = lat.shape[0]
    energy = unpack(*ds["flash_energy"]) if "flash_energy" in ds else np.full(n, np.nan)
    area = unpack(*ds["flash_area"]) if "flash_area" in ds else np.full(n, np.nan)
    times = np.full(n, np.nan)
    if "flash_time_offset_of_first_event" in ds:
        raw, attrs = ds["flash_time_offset_of_first_event"]
        base = _units_epoch(attrs.get("units"))
        if base is not None:
            times = unpack(raw, attrs) + base
    good = np.isfinite(lat) & np.isfinite(lon) & np.isfinite(times)
    if "flash_quality_flag" in ds:
        q = unpack(*ds["flash_quality_flag"])
        good &= (q == 0)
    out = []
    for i in np.nonzero(good)[0]:
        e = energy[i]
        a = area[i]
        out.append({
            "lat": round(float(lat[i]), 4), "lon": round(float(lon[i]), 4),
            "t": round(float(times[i]), 3),
            "energy_fj": None if not np.isfinite(e) else round(float(e) * 1e15, 1),
            "area_km2": None if not np.isfinite(a) else round(float(a) / 1e6, 1),
            "sat": sat,
        })
    return out


def read_glm(data: bytes, sat: str) -> list[dict[str, Any]]:
    """Flashes from the bytes of one GLM L2 LCFA netCDF file (needs h5py)."""
    try:
        import h5py
    except ImportError as exc:
        raise GlmUnavailable(NEEDS_H5PY) from exc
    with h5py.File(io.BytesIO(data), "r") as f:
        ds = {name: (f[name][()], dict(f[name].attrs)) for name in FIELDS if name in f}
    return parse_glm(ds, sat)


def h5py_available() -> bool:
    try:
        import h5py  # noqa: F401
    except ImportError:
        return False
    return True


# ---------------------------------------------------------------------------
# Feed
# ---------------------------------------------------------------------------

_FILES: dict[str, tuple[float, list[dict[str, Any]]]] = {}
_last: dict[str, Any] = {"at": None, "answer": None, "minutes": None}


def reset() -> None:
    _FILES.clear()
    _last.update({"at": None, "answer": None, "minutes": None})


def dedupe(flashes: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """One flash per 0.05 degree cell and half second (the two GLMs overlap)."""
    seen: set[tuple[int, int, int]] = set()
    out = []
    for f in flashes:
        key = (round(f["lat"] * 20), round(f["lon"] * 20), round(f["t"] * 2))
        if key in seen:
            continue
        seen.add(key)
        out.append(f)
    return out


async def _list_keys(fetch: Fetch, sat: str, now: float, minutes: float) -> list[str]:
    keys: list[str] = []
    for prefix in hour_prefixes(now, minutes):
        url = LIST_URL.format(bucket=BUCKETS[sat], prefix=prefix)
        keys += parse_listing((await fetch(url)).decode("utf-8", "replace"))
    return keys


async def flashes(minutes: float = DEFAULT_MINUTES, *, fetch: Fetch | None = None,
                  now: float | None = None) -> dict[str, Any]:
    """Flashes from both GLMs in the last ``minutes``, oldest first, with ages."""
    now = time.time() if now is None else now
    minutes = max(1.0, min(float(minutes), MAX_MINUTES))
    if (_last["answer"] is not None and _last["minutes"] == minutes and _last["at"] is not None
            and now - _last["at"] < CACHE_S):
        return dict(_last["answer"], age_s=round(now - _last["at"], 1))
    base = {"fields": ["lat", "lon", "age_s", "energy_fj", "area_km2", "sat"],
            "minutes": minutes, "coverage": COVERAGE, "attribution": CREDIT,
            "satellites": [SAT_NAMES[s] for s in BUCKETS]}
    if not h5py_available():
        return dict(base, flashes=[], count=0, error=NEEDS_H5PY)
    get = _fetcher(fetch)
    since = now - minutes * 60.0
    errors: list[str] = []
    wanted: list[tuple[str, str]] = []
    for sat in BUCKETS:
        try:
            keys = await _list_keys(get, sat, now, minutes)
        except (httpx.HTTPError, ET.ParseError) as exc:
            errors.append(f"{SAT_NAMES[sat]} file list did not load ({type(exc).__name__})")
            continue
        for k in keys:
            t0 = start_of(k)
            if t0 is not None and t0 >= since - 20.0 and k not in _FILES:
                wanted.append((sat, k))
    sem = asyncio.Semaphore(FETCH_CONCURRENCY)
    failed = 0

    async def one(sat: str, key: str) -> None:
        nonlocal failed
        async with sem:
            try:
                data = await get(FILE_URL.format(bucket=BUCKETS[sat], key=key))
                _FILES[key] = (start_of(key) or now, read_glm(data, sat))
            except (httpx.HTTPError, OSError, ValueError, KeyError):
                failed += 1

    await asyncio.gather(*(one(s, k) for s, k in wanted))
    if failed:
        errors.append(f"{failed} of {len(wanted)} GLM files did not load")
    for k in [k for k, (t0, _) in _FILES.items() if t0 < since - KEEP_MARGIN_S]:
        del _FILES[k]
    pool = [f for _t0, fl in _FILES.values() for f in fl if since <= f["t"] <= now + 30.0]
    pool.sort(key=lambda f: f["t"])
    pool = dedupe(pool)
    total = len(pool)
    stride = 1
    if total > MAX_FLASHES:
        stride = -(-total // MAX_FLASHES)
        pool = pool[::stride]
    rows = [[f["lat"], f["lon"], round(max(0.0, now - f["t"]), 1), f["energy_fj"],
             f["area_km2"], f["sat"]] for f in pool]
    answer = dict(base, flashes=rows, count=len(rows), total=total, stride=stride,
                  files=len(_FILES), error="; ".join(errors) or None,
                  note=(f"1 in {stride} flashes drawn to keep the globe quick"
                        if stride > 1 else None))
    if not errors or rows:
        _last.update({"at": now, "answer": answer, "minutes": minutes})
    return dict(answer, age_s=0.0)
