"""Tests for sda.lightning: GOES GLM L2 LCFA flashes.

The netCDF tests write a synthetic two-flash file with h5py, packed the way the
real files are (int16 with _Unsigned, scale_factor and add_offset; times as
seconds since the start of the day), and skip when h5py is absent. The parsing
logic itself is also checked on plain arrays so it runs everywhere.
"""

from __future__ import annotations

import asyncio
import io

import numpy as np
import pytest

from sda import lightning

KEY = ("GLM-L2-LCFA/2026/328/07/OR_GLM-L2-LCFA_G19_s20263280719000_e20263280719200_"
       "c20263280719220.nc")
# 2026-11-24 07:19:00 UTC, the start of the file named above.
FILE_START = 1795504740.0
TIME_UNITS = b"seconds since 2026-11-24 00:00:00.000"
T_SCALE, T_OFFSET = 0.00038148, -5.0


def packed_time(seconds_of_day_offset: float) -> int:
    """The int16 a GLM file stores for an offset (unsigned view, then signed)."""
    u = round((seconds_of_day_offset - T_OFFSET) / T_SCALE)
    return u - 65536 if u > 32767 else u


def synthetic_datasets() -> dict:
    # Offsets are seconds since 00:00 of the day; the file's scale only reaches
    # 20 s, so a real file uses a base near its start. Here the base is midnight
    # plus 07:19:00 written into the units string instead.
    units = b"seconds since 2026-11-24 07:19:00.000"
    return {
        "flash_lat": (np.array([31.5, -22.75], dtype=np.float32),
                      {"units": b"degrees_north"}),
        "flash_lon": (np.array([-71.75, -58.25], dtype=np.float32),
                      {"units": b"degrees_east"}),
        "flash_energy": (np.array([114, -1], dtype=np.int16),
                         {"_FillValue": np.array([-1], dtype=np.int16),
                          "scale_factor": np.array([9.99996e-16], dtype=np.float32),
                          "add_offset": np.array([2.8515e-16], dtype=np.float32),
                          "_Unsigned": b"true"}),
        "flash_area": (np.array([3, 4], dtype=np.int16),
                       {"scale_factor": np.array([152601.86], dtype=np.float32),
                        "add_offset": np.array([0.0], dtype=np.float32),
                        "_Unsigned": b"true"}),
        "flash_time_offset_of_first_event": (
            np.array([packed_time(1.0), packed_time(12.5)], dtype=np.int16),
            {"scale_factor": np.array([T_SCALE], dtype=np.float32),
             "add_offset": np.array([T_OFFSET], dtype=np.float32), "_Unsigned": b"true",
             "units": units}),
        "flash_quality_flag": (np.array([0, 0], dtype=np.int16),
                               {"_FillValue": np.array([-1], dtype=np.int16),
                                "_Unsigned": b"true"}),
    }


def write_h5(ds: dict) -> bytes:
    h5py = pytest.importorskip("h5py")
    buf = io.BytesIO()
    with h5py.File(buf, "w") as f:
        for name, (values, attrs) in ds.items():
            d = f.create_dataset(name, data=values)
            for k, v in attrs.items():
                d.attrs[k] = v
    return buf.getvalue()


@pytest.fixture(autouse=True)
def _fresh():
    lightning.reset()
    yield
    lightning.reset()


def test_glm_flash_parse():
    data = write_h5(synthetic_datasets())
    flashes = lightning.read_glm(data, "G19")
    assert len(flashes) == 2
    a, b = flashes
    assert (a["lat"], a["lon"]) == (31.5, -71.75)
    assert a["t"] == pytest.approx(FILE_START + 1.0, abs=0.01)
    assert b["t"] == pytest.approx(FILE_START + 12.5, abs=0.01)
    assert a["energy_fj"] == pytest.approx(114 * 0.999996 + 0.28515, abs=0.1)
    assert b["energy_fj"] is None                     # fill value
    assert a["area_km2"] == pytest.approx(0.5, abs=0.05)
    assert a["sat"] == "G19"


def test_parse_drops_bad_quality_and_reads_unsigned():
    ds = synthetic_datasets()
    ds["flash_quality_flag"] = (np.array([0, 4], dtype=np.int16),
                                ds["flash_quality_flag"][1])
    # A time offset above 32767 in unsigned terms is stored negative in int16.
    ds["flash_time_offset_of_first_event"][0][0] = packed_time(19.0)
    out = lightning.parse_glm(ds, "G18")
    assert len(out) == 1 and out[0]["t"] == pytest.approx(FILE_START + 19.0, abs=0.01)


def test_start_of_and_prefixes():
    assert lightning.start_of(KEY) == FILE_START
    assert lightning.hour_prefixes(FILE_START, 10) == ["GLM-L2-LCFA/2026/328/07/"]
    assert lightning.hour_prefixes(1795503900.0 + 60, 10) == [
        "GLM-L2-LCFA/2026/328/06/", "GLM-L2-LCFA/2026/328/07/"]


def test_dedupe_overlap():
    f = [{"lat": 10.0, "lon": -80.0, "t": 100.0}, {"lat": 10.01, "lon": -80.01, "t": 100.1},
         {"lat": 11.0, "lon": -80.0, "t": 100.0}]
    assert len(lightning.dedupe(f)) == 2


def test_flashes_feed(monkeypatch):
    data = write_h5(synthetic_datasets())
    listing = ('<?xml version="1.0" encoding="UTF-8"?><ListBucketResult '
               'xmlns="http://s3.amazonaws.com/doc/2006-03-01/">'
               f'<Contents><Key>{KEY}</Key></Contents></ListBucketResult>').encode()
    calls: list[str] = []

    async def fake(url: str) -> bytes:
        calls.append(url)
        if "list-type=2" in url:
            return listing if "goes19" in url else listing.replace(b"G19", b"G18").replace(
                KEY.encode(), b"none")
        return data

    now = FILE_START + 60.0
    ans = asyncio.run(lightning.flashes(10, fetch=fake, now=now))
    assert ans["count"] == 2 and ans["error"] is None
    assert ans["fields"][:3] == ["lat", "lon", "age_s"]
    assert ans["flashes"][0][2] == pytest.approx(59.0, abs=0.1)
    assert "52 N to 52 S" in ans["coverage"]
    n = len(calls)
    again = asyncio.run(lightning.flashes(10, fetch=fake, now=now + 30))
    assert len(calls) == n and again["count"] == 2       # cached 60 s
    asyncio.run(lightning.flashes(10, fetch=fake, now=now + 90))
    assert not [c for c in calls[n:] if c.endswith(".nc")]  # parsed files are kept


def test_without_h5py_says_how(monkeypatch):
    monkeypatch.setattr(lightning, "h5py_available", lambda: False)
    ans = asyncio.run(lightning.flashes(10, fetch=None, now=FILE_START))
    assert ans["flashes"] == [] and "h5py" in ans["error"]
