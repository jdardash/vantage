"""Build the globe's star map (src/sda/templates/static/data/starmap/*.jpg).

The six cube faces hold the Milky Way from NASA's Deep Star Maps 2020 with the
bright stars (Hipparcos and Tycho, through static/data/sky.json and sky8.json)
drawn on top at face resolution, so they stay points instead of the blurred
dots a photographic map gives.

    curl -O https://svs.gsfc.nasa.gov/vis/a000000/a004800/a004851/milkyway_2020_4k.exr
    python scripts/build_starmap.py milkyway_2020_4k.exr [--compare <tycho faces dir>]

Needs numpy and Pillow (neither is a runtime dependency of the server). Faces
follow Cesium's SkyBox: J2000 equatorial axes, OpenGL cube layout, rows flipped
on upload. --compare prints the correlation of each face with Cesium's own
tycho2t3_80_<face>.jpg, which catches a mirrored or rotated face.
"""

from __future__ import annotations

import argparse
import json
import struct
import zlib
from pathlib import Path

import numpy as np
from PIL import Image, ImageFilter

ROOT = Path(__file__).resolve().parent.parent
DATA = ROOT / "src" / "sda" / "templates" / "static" / "data"
OUT = DATA / "starmap"
# How far above the smoothed sky (of 255) a pixel must stand to count as a star.
GRAIN = 34.0
FACES = ("px", "mx", "py", "my", "pz", "mz")


def read_exr(path: Path) -> np.ndarray:
    """A scanline EXR with ZIP compression and half-float B, G, R channels, as RGB."""
    raw = path.read_bytes()
    if struct.unpack_from("<I", raw)[0] != 20000630:
        raise SystemExit("not an OpenEXR file")
    attrs: dict[str, bytes] = {}
    i = 8
    while raw[i]:
        end = raw.index(0, i)
        name = raw[i:end].decode()
        end = raw.index(0, end + 1)
        size = struct.unpack_from("<I", raw, end + 1)[0]
        attrs[name] = raw[end + 5:end + 5 + size]
        i = end + 5 + size
    if attrs["compression"] != b"\x03":
        raise SystemExit("only ZIP scanline files are read here")
    x0, y0, x1, y1 = struct.unpack("<4i", attrs["dataWindow"])
    width, height = x1 - x0 + 1, y1 - y0 + 1
    blocks = (height + 15) // 16
    offsets = struct.unpack_from(f"<{blocks}Q", raw, i + 1)
    out = np.zeros((height, 3, width), dtype=np.float16)
    for off in offsets:
        y, size = struct.unpack_from("<iI", raw, off)
        rows = min(16, y1 + 1 - y)
        want = rows * 3 * width * 2
        body = raw[off + 8:off + 8 + size]
        if size < want:
            flat = np.frombuffer(zlib.decompress(body), dtype=np.uint8).astype(np.int64)
            flat[1:] -= 128
            flat = (np.cumsum(flat) & 255).astype(np.uint8)
            half = (want + 1) // 2
            both = np.empty(want, dtype=np.uint8)
            both[0::2] = flat[:half]
            both[1::2] = flat[half:]
            body = both.tobytes()
        data = np.frombuffer(body, dtype="<f2").reshape(rows, 3, width)
        out[y - y0:y - y0 + rows] = data[:, ::-1, :]  # stored B, G, R
    return np.moveaxis(out, 1, 2).astype(np.float32)


def face_dirs(face: str, size: int) -> np.ndarray:
    """Unit directions of every pixel of one face; row 0 is the top of the image."""
    s = 2 * (np.arange(size) + 0.5) / size - 1
    sc, tc = np.meshgrid(s, -s)
    one = np.ones_like(sc)
    d = {
        "px": (one, -tc, -sc), "mx": (-one, -tc, sc),
        "py": (sc, one, tc), "my": (sc, -one, -tc),
        "pz": (sc, -tc, one), "mz": (-sc, -tc, -one),
    }[face]
    v = np.stack(d, axis=-1)
    return v / np.linalg.norm(v, axis=-1, keepdims=True)


def sample(sky: np.ndarray, dirs: np.ndarray) -> np.ndarray:
    """Bilinear look-up: the map is centred on RA 0h with RA growing to the left."""
    h, w, _ = sky.shape
    ra = np.arctan2(dirs[..., 1], dirs[..., 0])
    dec = np.arcsin(np.clip(dirs[..., 2], -1, 1))
    x = (0.5 - ra / (2 * np.pi)) * w - 0.5
    y = (0.5 - dec / np.pi) * h - 0.5
    x0, y0 = np.floor(x).astype(int), np.floor(y).astype(int)
    fx, fy = (x - x0)[..., None], (y - y0)[..., None]
    ya, yb = np.clip(y0, 0, h - 1), np.clip(y0 + 1, 0, h - 1)
    xa, xb = x0 % w, (x0 + 1) % w
    top = sky[ya, xa] * (1 - fx) + sky[ya, xb] * fx
    low = sky[yb, xa] * (1 - fx) + sky[yb, xb] * fx
    return top * (1 - fy) + low * fy


def load_stars() -> np.ndarray:
    """Rows of ra, dec (degrees), magnitude, B-V."""
    bright = json.loads((DATA / "sky.json").read_text(encoding="utf-8"))["stars"]
    faint = json.loads((DATA / "sky8.json").read_text(encoding="utf-8"))
    rows = np.array(faint["stars"], dtype=float).reshape(-1, 4) / np.array(faint["scale"])
    return np.vstack([np.array(bright, dtype=float), rows])


def star_rgb(bv: np.ndarray) -> np.ndarray:
    """A soft blue-white to orange ramp over B-V."""
    stops = np.array([-0.3, 0.0, 0.4, 0.8, 1.2, 1.8])
    rgb = np.array([[0.72, 0.82, 1.0], [0.84, 0.9, 1.0], [1.0, 1.0, 1.0], [1.0, 0.94, 0.84],
                    [1.0, 0.86, 0.68], [1.0, 0.76, 0.54]])
    return np.stack([np.interp(bv, stops, rgb[:, k]) for k in range(3)], axis=-1)


def draw_stars(img: np.ndarray, face: str, stars: np.ndarray) -> None:
    size = img.shape[0]
    ra, dec = np.radians(stars[:, 0]), np.radians(stars[:, 1])
    x, y, z = np.cos(dec) * np.cos(ra), np.cos(dec) * np.sin(ra), np.sin(dec)
    ma, sc, tc = {
        "px": (x, -z, -y), "mx": (-x, z, -y), "py": (y, x, z),
        "my": (-y, x, -z), "pz": (z, x, -y), "mz": (-z, -x, -y),
    }[face]
    with np.errstate(divide="ignore", invalid="ignore"):
        u, v = sc / ma, tc / ma
    keep = (ma > 0) & (np.abs(u) < 1.01) & (np.abs(v) < 1.01)
    col = (u[keep] + 1) / 2 * size - 0.5
    row = (1 - (v[keep] + 1) / 2) * size - 0.5
    mag, rgb = stars[keep, 2], star_rgb(stars[keep, 3])
    peak = np.clip(1.8 * 10 ** (-0.17 * (mag - 1.0)), 0.08, 3.0)
    sigma = np.clip(1.05 - 0.07 * mag, 0.55, 1.25)
    for c, r, p, s, tint in zip(col, row, peak, sigma, rgb, strict=True):
        ci, ri = int(round(c)), int(round(r))
        for rr in range(max(0, ri - 4), min(size, ri + 5)):
            for cc in range(max(0, ci - 4), min(size, ci + 5)):
                g = p * np.exp(-((cc - c) ** 2 + (rr - r) ** 2) / (2 * s * s))
                if g > 0.004:
                    img[rr, cc] += g * tint


def degrain(face: Image.Image) -> Image.Image:
    """A face without its speckle: smooth sky, and only what stands well clear of it as stars.

    The photographic layer is noise at face resolution (each faint grain a pixel or two
    wide), which shimmers as sand when the globe turns. The sky itself is what is left
    after a median and a wide blur; a star is whatever is brighter than that by a margin.
    """
    img = np.asarray(face.convert("RGB"), dtype=np.float32)
    smooth = face.convert("RGB").filter(ImageFilter.MedianFilter(5))
    sky = np.asarray(smooth.filter(ImageFilter.GaussianBlur(4)), dtype=np.float32)
    lift = (img - sky).max(axis=2, keepdims=True)
    keep = np.clip((lift - GRAIN) / GRAIN, 0.0, 1.0)
    keep = keep * keep * (3 - 2 * keep)
    out = np.clip(sky - 5 + (img - sky) * keep * 1.25, 0, 255)
    return Image.fromarray(out.round().astype(np.uint8))


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    ap.add_argument("exr", type=Path)
    ap.add_argument("--size", type=int, default=1536)
    ap.add_argument("--compare", type=Path)
    ap.add_argument("--quality", type=int, default=82)
    args = ap.parse_args()
    sky = read_exr(args.exr)
    print("map", sky.shape, "99.9th percentile", np.percentile(sky, 99.9, axis=(0, 1)))
    # Linear light to display: the brightest star clouds end near a third of
    # white, the dark sky stays black.
    sky = np.clip(sky / np.percentile(sky, 99.5), 0, 1.3) ** (1 / 1.6) * 0.62
    sky = np.clip(sky - 0.035, 0, None)
    stars = load_stars()
    OUT.mkdir(parents=True, exist_ok=True)
    for face in FACES:
        img = sample(sky, face_dirs(face, args.size))
        if args.compare:
            ref = Image.open(args.compare / f"tycho_{face}.jpg").convert("L").resize((128, 128))
            mine = Image.fromarray((np.clip(img, 0, 1) * 255).astype(np.uint8)).convert("L")
            a = np.asarray(ref, dtype=float).ravel()
            for name, m in (("as is", mine), ("mirrored", mine.transpose(Image.FLIP_LEFT_RIGHT)),
                            ("turned", mine.transpose(Image.ROTATE_180)),
                            ("flipped", mine.transpose(Image.FLIP_TOP_BOTTOM))):
                b = np.asarray(m.resize((128, 128)), dtype=float).ravel()
                print(face, name, round(float(np.corrcoef(a, b)[0, 1]), 3))
        draw_stars(img, face, stars)
        out = OUT / f"{face}.jpg"
        degrain(Image.fromarray((np.clip(img, 0, 1) * 255).astype(np.uint8))).save(
            out, quality=args.quality, optimize=True, subsampling=2)
        print(out, out.stat().st_size)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
