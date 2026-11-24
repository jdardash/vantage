"""Build the light pollution atlas behind the globe's Bortle layer and dark-sky finder.

The source is the World Atlas of Artificial Night Sky Brightness (Falchi et al. 2016,
Science Advances 2:e1600377), data set doi:10.5880/GFZ.1.4.2016.001 on GFZ Data
Services, licence CC BY-NC 4.0 (since 2019-11-13). Its zip (653 MB) holds
World_Atlas_2015.tif: 43200 by 17406 float32 cells of 30 arcseconds, artificial
zenith brightness in mcd/m2, from 85.05 N to 60 S, uncompressed in 128 px tiles.

    python scripts/build_lightpollution.py                 # download, then build
    python scripts/build_lightpollution.py --zip PATH      # build from a zip you have

writes, under SDA_LIGHT_DIR (default %LOCALAPPDATA%/sda/light):

* lightpollution.u8    the grid averaged over FACTOR x FACTOR cells (default 2, one
                       arcminute), one byte a cell (sda.observing.ucd_to_code), about
                       190 MB; read memory-mapped for clicks and the dark-sky finder
* tiles/{z}/{x}/{y}.png  Bortle-class tiles in geographic tiling, levels 0 to 6;
                       tiles that would be all class 1 or all empty are not written
                       (the server fills them in)
* lightpollution.json  the header, written last, so a half-built atlas never loads

Nothing here is committed; the licence allows non-commercial use with credit to
both references, which the globe shows on screen. The TIFF is read straight out
of the zip as a stream (pure NumPy, no GDAL), so the 3 GB file never lands on disk.
"""

from __future__ import annotations

import argparse
import json
import math
import struct
import sys
import time
import zipfile
from datetime import UTC, datetime
from pathlib import Path

import numpy as np

sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "src"))

from sda import observing  # noqa: E402

ZIP_URL = (
    "https://datapub.gfz-potsdam.de/download/10.5880.GFZ.1.4.2016.001/World_Atlas_2015.zip"
)
TIF_NAME = "World_Atlas_2015.tif"
USER_AGENT = "vantage/0.2 (worldview light pollution build)"
NODATA_BELOW = -1e30

TAG_WIDTH, TAG_HEIGHT, TAG_BITS, TAG_COMPRESSION = 256, 257, 258, 259
TAG_TILE_W, TAG_TILE_H, TAG_TILE_OFFSETS, TAG_SAMPLE_FORMAT = 322, 323, 324, 339
TAG_PIXEL_SCALE, TAG_TIEPOINT = 33550, 33922
TYPE_SIZE = {1: 1, 2: 1, 3: 2, 4: 4, 5: 8, 11: 4, 12: 8, 16: 8}
TYPE_FMT = {1: "B", 2: "c", 3: "H", 4: "I", 11: "f", 12: "d", 16: "Q"}


def download(dest: Path) -> Path:
    import httpx

    dest.parent.mkdir(parents=True, exist_ok=True)
    part = dest.with_suffix(".part")
    print(f"Downloading {ZIP_URL}")
    with httpx.stream("GET", ZIP_URL, headers={"User-Agent": USER_AGENT}, timeout=120.0,
                      follow_redirects=True) as resp:
        resp.raise_for_status()
        done = 0
        next_report = 0
        with part.open("wb") as fh:
            for chunk in resp.iter_bytes(1 << 20):
                fh.write(chunk)
                done += len(chunk)
                if done >= next_report:
                    print(f"  {done / 1e6:.0f} MB")
                    next_report += 50_000_000
    part.replace(dest)
    return dest


def read_ifd(head: bytes) -> dict[int, tuple[int, ...] | bytes]:
    """The first IFD's tags (little-endian classic TIFF), values resolved from ``head``."""
    if head[:4] != b"II*\x00":
        raise SystemExit("Not a little-endian classic TIFF")
    off = struct.unpack_from("<I", head, 4)[0]
    count = struct.unpack_from("<H", head, off)[0]
    tags: dict[int, tuple[int, ...] | bytes] = {}
    for i in range(count):
        tag, typ, n, val = struct.unpack_from("<HHII", head, off + 2 + 12 * i)
        size = TYPE_SIZE.get(typ, 1) * n
        start = off + 2 + 12 * i + 8 if size <= 4 else val
        raw = head[start:start + size]
        if len(raw) < size:
            raise SystemExit("The TIFF header is larger than expected")
        if typ == 2:
            tags[tag] = raw
        else:
            tags[tag] = struct.unpack("<" + TYPE_FMT[typ] * n, raw)
    return tags


def first(tags: dict[int, tuple[int, ...] | bytes], tag: int) -> int:
    v = tags[tag]
    assert isinstance(v, tuple)
    return int(v[0])


def build_grid(zip_path: Path, out: Path, factor: int) -> dict[str, float | int]:
    """Stream the TIFF out of the zip into the averaged byte grid; returns its geometry."""
    with zipfile.ZipFile(zip_path) as zf, zf.open(TIF_NAME) as fh:
        head = fh.read(1 << 20)
        tags = read_ifd(head)
        width, height = first(tags, TAG_WIDTH), first(tags, TAG_HEIGHT)
        tw, th = first(tags, TAG_TILE_W), first(tags, TAG_TILE_H)
        if first(tags, TAG_COMPRESSION) != 1 or first(tags, TAG_BITS) != 32 or \
                first(tags, TAG_SAMPLE_FORMAT) != 3:
            raise SystemExit("Expected uncompressed float32 tiles")
        offsets = tags[TAG_TILE_OFFSETS]
        assert isinstance(offsets, tuple)
        across = math.ceil(width / tw)
        down = math.ceil(height / th)
        tile_bytes = tw * th * 4
        if any(offsets[i + 1] - offsets[i] != tile_bytes for i in range(len(offsets) - 1)):
            raise SystemExit("Tiles are not stored in order; this reader needs them in order")
        scale = tags[TAG_PIXEL_SCALE]
        tie = tags[TAG_TIEPOINT]
        assert isinstance(scale, tuple) and isinstance(tie, tuple)
        pixel = float(scale[0])
        west, north = float(tie[3]), float(tie[4])
        # Skip from the header to the first tile.
        pos = len(head)
        skip = offsets[0] - pos
        if skip < 0:
            head_tail = head[offsets[0]:]
        else:
            fh.read(skip)
            head_tail = b""
        rows_out = height // factor
        cols_out = width // factor
        buf = np.zeros((0, width), dtype=np.float64)
        written = 0
        t0 = time.monotonic()
        with out.open("wb") as dst:
            for tr in range(down):
                need = across * tile_bytes
                data = head_tail + fh.read(need - len(head_tail))
                head_tail = b""
                if len(data) != need:
                    raise SystemExit("The TIFF ended early")
                arr = np.frombuffer(data, dtype="<f4").reshape(across, th, tw)
                strip = arr.transpose(1, 0, 2).reshape(th, across * tw)[:, :width]
                valid = min(th, height - tr * th)
                strip = strip[:valid].astype(np.float64)
                strip[~np.isfinite(strip) | (strip < NODATA_BELOW)] = 0.0
                strip[strip < 0] = 0.0
                buf = np.vstack([buf, strip])
                usable = (buf.shape[0] // factor) * factor
                if usable:
                    block = buf[:usable, :cols_out * factor]
                    shaped = block.reshape(usable // factor, factor, cols_out, factor)
                    mean = shaped.mean(axis=(1, 3))
                    dst.write(observing.ucd_to_code(mean * 1000.0).tobytes())
                    written += usable // factor
                    buf = buf[usable:]
                if tr % 10 == 0:
                    print(f"  tile row {tr + 1}/{down}, {written} grid rows, "
                          f"{time.monotonic() - t0:.0f} s")
        if written != rows_out:
            raise SystemExit(f"Wrote {written} rows, expected {rows_out}")
    return {"rows": rows_out, "cols": cols_out, "west": west, "north": north,
            "step_deg": pixel * factor, "source_cell_deg": pixel}


def halve(codes: np.ndarray) -> np.ndarray:
    """A mip level: the mean of each 2 x 2 block in linear brightness, re-encoded."""
    rows = codes.shape[0] // 2
    cols = codes.shape[1] // 2
    lut = np.array([observing.code_to_ucd(c) for c in range(256)], dtype=np.float64)
    out = np.zeros((rows, cols), dtype=np.uint8)
    strip = 256
    for r0 in range(0, rows, strip):
        r1 = min(rows, r0 + strip)
        block = lut[np.asarray(codes[2 * r0:2 * r1, :2 * cols])]
        mean = block.reshape(r1 - r0, 2, cols, 2).mean(axis=(1, 3))
        out[r0:r1] = observing.ucd_to_code(mean)
    return out


def build_tiles(folder: Path, geo: dict[str, float | int], max_level: int) -> int:
    rows, cols = int(geo["rows"]), int(geo["cols"])
    codes = np.memmap(folder / observing.ATLAS_DATA, dtype=np.uint8, mode="r", shape=(rows, cols))
    west, north, step = float(geo["west"]), float(geo["north"]), float(geo["step_deg"])
    south = north - rows * step
    mips: list[np.ndarray] = [codes]
    written = 0
    for z in range(max_level + 1):
        pixel = 180.0 / (observing.TILE_SIZE * 2 ** z)
        m = max(0, int(math.floor(math.log2(pixel / step))))
        while len(mips) <= m:
            print(f"  mip {len(mips)}")
            mips.append(halve(mips[-1]))
        grid = mips[m]
        gstep = step * 2 ** m
        for x in range(2 ** (z + 1)):
            for y in range(2 ** z):
                _, ts, _, tn = observing.tile_bounds(z, x, y)
                if tn <= south or ts >= north:
                    continue  # wholly outside the atlas: the server answers transparent
                idx = observing.render_tile(grid, west, north, gstep, z, x, y)
                inside = ts >= south and tn <= north
                if inside and bool((idx == 1).all()):
                    continue  # the server fills a missing inside tile with class 1
                path = folder / "tiles" / str(z) / str(x) / f"{y}.png"
                path.parent.mkdir(parents=True, exist_ok=True)
                path.write_bytes(observing.png_indexed(idx))
                written += 1
        print(f"  level {z} done, {written} tiles so far")
    return written


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    ap.add_argument("--zip", type=Path, help="World_Atlas_2015.zip already on disk")
    ap.add_argument("--out", type=Path, default=None, help="default SDA_LIGHT_DIR")
    ap.add_argument("--factor", type=int, default=2, help="cells averaged per side (2 = 1')")
    ap.add_argument("--max-level", type=int, default=6, help="deepest tile level")
    args = ap.parse_args(argv)
    folder = args.out or observing.light_dir()
    folder.mkdir(parents=True, exist_ok=True)
    zip_path = args.zip or folder / "World_Atlas_2015.zip"
    if not zip_path.exists():
        download(zip_path)
    header = folder / observing.ATLAS_HEADER
    if header.exists():
        header.unlink()  # a rebuild is invisible until it finishes
    print(f"Building the grid in {folder}")
    geo = build_grid(zip_path, folder / observing.ATLAS_DATA, args.factor)
    print("Building tiles")
    count = build_tiles(folder, geo, args.max_level)
    head = dict(geo)
    head.update({
        "max_level": args.max_level,
        "factor": args.factor,
        "tiles": count,
        "code": "brightness_mcd = 10 ** (code / 40 - 4); 0 = none",
        "built": datetime.now(UTC).strftime("%Y-%m-%dT%H:%MZ"),
        "source": "Falchi et al. 2016, doi:10.5880/GFZ.1.4.2016.001 (CC BY-NC 4.0)",
    })
    header.write_text(json.dumps(head, indent=1), encoding="utf-8")
    print(f"Done: {geo['rows']} x {geo['cols']} grid, {count} tiles, header {header}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
