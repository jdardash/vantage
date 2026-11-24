"""Estimated front lines in the 13 Wikipedia theatres (sda.conflict.estimated_front).

Offline: synthetic towns and land boxes, the trimmed Natural Earth sample in
tests/data/intel for the theatre land, and the recorded Sudan module for the
control map. SDA_INTEL_DIR and SDA_CONFLICT_DIR point at tmp_path.
"""

from __future__ import annotations

import asyncio
import json
import shutil
from collections.abc import Iterator
from pathlib import Path
from typing import Any

import numpy as np
import pytest

from sda import conflict as cf
from sda import intel
from sda.conflict import Polygon, estimated_front

DATA = Path(__file__).parent / "data"

SQUARE = Polygon(outer=np.array([[29, 49], [32, 49], [32, 51], [29, 51], [29, 49]], float))


def mk(lon: float, lat: float, *parties: Any) -> dict[str, Any]:
    return {"lon": lon, "lat": lat, "name": "t", "kind": "town", "p": list(parties), "wiki": ""}


@pytest.fixture
def no_borders(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Iterator[Path]:
    """An empty intel dir and no loaded country index."""
    folder = tmp_path / "intel"
    monkeypatch.setenv("SDA_INTEL_DIR", str(folder))
    monkeypatch.setattr(intel._state, "index", None)
    cf._land_memo.update(key=None, countries=None)
    yield folder
    cf._land_memo.update(key=None, countries=None)


@pytest.fixture
def borders(no_borders: Path) -> Path:
    no_borders.mkdir(parents=True, exist_ok=True)
    shutil.copy(DATA / "intel" / "ne_countries.geojson", no_borders / intel.BORDERS_FILE)
    return no_borders


# --------------------------------------------------------------------------
# The plan's cases
# --------------------------------------------------------------------------


def test_two_sides_make_one_line_between_them() -> None:
    lines = estimated_front([mk(30.0, 50.0, "X"), mk(30.5, 50.0, "Y")], [SQUARE])
    assert len(lines) == 1
    assert all(abs(lon - 30.25) <= 0.1 for lon, _ in lines[0])


def test_one_side_makes_no_line() -> None:
    assert estimated_front([mk(30.0, 50.0, "X"), mk(30.5, 50.0, "X")], [SQUARE]) == []


def test_no_line_across_water() -> None:
    west = Polygon(outer=np.array([[29, 49], [30.2, 49], [30.2, 51], [29, 51], [29, 49]], float))
    east = Polygon(outer=np.array([[30.3, 49], [32, 49], [32, 51], [30.3, 51], [30.3, 49]],
                                  float))
    assert estimated_front([mk(30.0, 50.0, "X"), mk(30.5, 50.0, "Y")], [west, east]) == []


def test_no_line_when_towns_far_apart() -> None:
    assert estimated_front([mk(30.0, 50.0, "X"), mk(33.0, 50.0, "Y")], []) == []  # ~214 km


def test_contested_marks_are_not_anchors() -> None:
    assert estimated_front([mk(30.0, 50.0, "X", "Y"), mk(30.5, 50.0, "X")], [SQUARE]) == []


def test_grid_stays_under_the_cap() -> None:
    marks = [mk(0.0, 0.0, "X"), mk(30.0, 20.0, "Y")]
    assert estimated_front(marks, [], reach_km=40.0) == []  # completes, far apart
    _x0, _y0, cell, nx, ny = cf.front_grid(0.0, 0.0, 30.0, 20.0, reach_km=40.0)
    assert nx * ny <= 160_000
    assert cell > 0.05  # the 0.05 degree grid would have needed about 260,000 cells
    _x0, _y0, cell, nx, ny = cf.front_grid(30.0, 50.0, 30.5, 50.0)
    assert cell == 0.05 and nx * ny < 1000


# --------------------------------------------------------------------------
# Shape of the answer
# --------------------------------------------------------------------------


def test_lines_are_rounded_lon_lat_and_smoothed() -> None:
    lines = estimated_front([mk(30.0, 50.0, 0), mk(30.5, 50.0, 1)], [SQUARE])
    assert len(lines) == 1
    line = lines[0]
    assert all(len(p) == 2 and round(p[0], 4) == p[0] and round(p[1], 4) == p[1] for p in line)
    assert all(49.5 < lat < 50.5 for _, lat in line)
    raw_corners = 2 * len(line)  # two Chaikin passes roughly quadruple the corner count
    assert raw_corners > 20


def test_short_chains_are_dropped() -> None:
    marks = [mk(30.0, 50.0, "X"), mk(30.5, 50.0, "Y")]
    assert estimated_front(marks, [SQUARE], min_segments=10_000) == []


def test_bad_marks_are_skipped() -> None:
    marks = [mk(30.0, 50.0, "X"), mk(30.5, 50.0, "Y"),
             {"lon": "x", "lat": 50.0, "p": ["Z"]}, {"lon": 30.2, "lat": 50.0, "p": [True]},
             {"lon": 30.2, "lat": 99.0, "p": ["Z"]}, {"lon": 30.2, "lat": 50.0}]
    assert len(estimated_front(marks, [SQUARE])) == 1


def test_three_sides_meet_without_a_crash() -> None:
    marks = [mk(30.0, 50.0, "X"), mk(30.5, 50.0, "Y"), mk(30.25, 50.3, "Z")]
    lines = estimated_front(marks, [SQUARE])
    assert len(lines) >= 2
    for line in lines:
        assert all(29.0 <= lon <= 32.0 and 49.0 <= lat <= 51.0 for lon, lat in line)


def test_chaikin_keeps_ends_and_closed_loops() -> None:
    open_line = cf.chaikin([(0.0, 0.0), (1.0, 0.0), (1.0, 1.0)], 2)
    assert open_line[0] == (0.0, 0.0) and open_line[-1] == (1.0, 1.0)
    loop = cf.chaikin([(0.0, 0.0), (1.0, 0.0), (1.0, 1.0), (0.0, 0.0)], 2)
    assert loop[0] == loop[-1]
    assert cf.chaikin([(0.0, 0.0), (1.0, 1.0)], 2) == [(0.0, 0.0), (1.0, 1.0)]


# --------------------------------------------------------------------------
# Theatre land and the control map's front field
# --------------------------------------------------------------------------


def test_theatre_land_empty_without_borders(no_borders: Path) -> None:
    assert cf.theatre_land(cf.THEATRE_BY_SLUG["nigeria"]) == []


def test_theatre_land_from_the_intel_borders(borders: Path) -> None:
    land = cf.theatre_land(cf.THEATRE_BY_SLUG["nigeria"])
    assert land, "Nigeria's own outline meets its view box"
    kano = cf.any_contains(land, np.array([8.52]), np.array([12.0]))
    assert bool(kano[0])
    gulf = cf.any_contains(land, np.array([4.0]), np.array([2.0]))  # Gulf of Guinea
    assert not bool(gulf[0])
    # Fiji, the USA and Japan are far outside the box
    assert all(float(p.outer[:, 0].max()) < 60 for p in land)


def test_front_for_says_it_is_an_estimate(borders: Path) -> None:
    th = cf.THEATRE_BY_SLUG["nigeria"]
    front = cf.front_for(th, [mk(8.0, 11.0, 0), mk(8.4, 11.0, 1)])
    assert front["method"] == "estimated"
    assert front["basis"] == "nearest town held within 40 km, on land"
    assert front["cell_deg"] == 0.05 and front["land"] is True
    assert len(front["lines"]) == 1


def test_front_for_without_borders_says_so(no_borders: Path) -> None:
    front = cf.front_for(cf.THEATRE_BY_SLUG["nigeria"], [mk(8.0, 11.0, 0), mk(8.4, 11.0, 1)])
    assert front["land"] is False and "may cross water" in front["basis"]


class _Net:
    def __init__(self, payload: bytes) -> None:
        self.payload = payload

    async def get(self, url: str, timeout_s: float = 30.0,
                  headers: dict[str, str] | None = None) -> bytes:
        if url.startswith(cf.WIKI_API):
            return self.payload
        raise AssertionError(f"unexpected fetch {url}")


def test_control_map_carries_the_front(no_borders: Path, tmp_path: Path,
                                       monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("SDA_CONFLICT_DIR", str(tmp_path / "conflict"))
    cf.clear_caches()
    net = _Net((DATA / "conflict" / "wiki_sudan.json").read_bytes())

    async def no_wait(host: str, gap_s: float) -> None:
        return None

    monkeypatch.setattr(cf, "http_get", net.get)
    monkeypatch.setattr(cf, "paced", no_wait)
    try:
        out = asyncio.run(cf.control_map("sudan"))
        assert out["error"] == ""
        front = out["front"]
        assert front["method"] == "estimated" and isinstance(front["lines"], list)
        assert front["basis"].startswith("nearest town held within 40 km")
        for line in front["lines"]:
            assert all(len(p) == 2 for p in line)
        # an older cached copy without a front gets one on the next read
        path = cf.cache_dir() / "wiki" / "sudan.json"
        old = json.loads(path.read_text(encoding="utf-8"))
        old.pop("front", None)
        path.write_text(json.dumps(old), encoding="utf-8")
        cf.clear_caches()
        again = asyncio.run(cf.control_map("sudan"))
        assert again["front"]["method"] == "estimated"
        assert "front" not in json.loads(path.read_text(encoding="utf-8"))
    finally:
        cf.clear_caches()


def test_ukraine_keeps_its_deepstate_lines() -> None:
    assert "ukraine" not in cf.THEATRE_BY_SLUG
    assert len(cf.THEATRES) == 13
