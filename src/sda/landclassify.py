"""Classify land from the user's own examples, the free counterpart of Google's Classify.

The user names classes ("Water", "Fields", "Town") and drops points on the
globe for each; a random forest learns what those pixels look like and labels
every 10 m pixel of the view.

Data
----

Sentinel-2 L2A surface reflectance from Element 84's Earth Search on AWS
(keyless STAC API, ``https://earth-search.aws.element84.com/v1``, collection
``sentinel-2-l2a``). The scene used is the least cloudy one of the chosen year
that covers the whole view; when no single scene covers it, the one covering
the most, with the rest left blank and a sentence saying how much. Bands
B02, B03, B04 and B08 are 10 m, B11 and B12 are 20 m; every band is sampled
by nearest neighbour onto one 10 m grid over the view, so a 20 m pixel lands
on the four 10 m cells it covers. Copernicus Sentinel data are free and open
(Copernicus licence), credited on screen.

Reading the files
-----------------

The bands are cloud-optimised GeoTIFFs (tiled 1024 by 1024, deflate,
horizontal predictor, uint16). Nothing in the project's environment reads
GeoTIFF (no GDAL, rasterio or tifffile), so this module carries a small reader
of its own: one range request for the header, then one range request per run
of adjacent tiles the view touches. It reads exactly that profile (strip-free,
tiled, uncompressed or deflate, predictor 1 or 2, 8 or 16 bit) and says so for
anything else. The tile-index arithmetic follows the TIFF 6.0 specification and
the COG layout notes of geospatial-jeff/aiocogeo (MIT) and cgohlke/tifffile
(BSD-3-Clause); no code is copied.

Map projection
--------------

Each scene sits in its UTM zone (EPSG 326zz north, 327zz south), on the
ellipsoid a = 6378137 m, 1/f = 298.257223563. Latitude and longitude go to
easting and northing with Krueger's series to third order in n (Karney 2011),
millimetre-accurate inside a zone. This is display geometry for imagery and
never touches orbit state, which stays in ECI on WGS72.

Classifier
----------

``scikit-learn``'s RandomForestClassifier (100 trees) when the optional extra is
installed (``pip install -e ".[classify]"``); otherwise a small random forest
written here in NumPy (40 trees, bootstrap samples, Gini splits on a random
subset of features), with a sentence naming which ran. Features per pixel are
the six bands as reflectance, then NDVI, NDWI and NDBI. Each dropped point
gives the 3 by 3 pixels around it as training samples. The rule, as Google's
Classify has it: at least 2 classes with at least 3 points each.

AlphaEarth
----------

Google's AlphaEarth satellite embeddings (``GOOGLE/SATELLITE_EMBEDDING/V1/
ANNUAL``) would make better features, but they are read through Earth Engine,
which needs the owner's own free non-commercial registration. That path is
off by default and not built; ``ALPHAEARTH_NOTE`` says so wherever it is asked.
"""

from __future__ import annotations

import asyncio
import base64
import math
import struct
import time
import zlib
from collections import OrderedDict
from collections.abc import Mapping, Sequence
from dataclasses import dataclass, field
from datetime import UTC, datetime
from typing import Any
from urllib.parse import urlsplit

import httpx
import numpy as np

from sda import hostthrottle

STAC_URL = "https://earth-search.aws.element84.com/v1/search"
STAC_HOST = "earth-search.aws.element84.com"
COLLECTION = "sentinel-2-l2a"
USER_AGENT = "vantage/0.2 (worldview land classify)"
TIMEOUT_S = 60.0
#: Gap between range requests to one file host. S3 serves parallel range reads
#: by design; a fifth of a second keeps one classify from bursting.
COG_GAP_S = 0.2
STAC_LIMIT = 40
MAX_CLOUD = 40.0
FIRST_YEAR = 2017

MAX_SPAN_DEG = 0.1
STEP_M = 10.0
M_PER_DEG = 111_320.0
MIN_CLASSES = 2
MIN_POINTS = 3
NEIGHBOURHOOD = 1  # 3 by 3 pixels around each point
NODATA_LABEL = 255
FOREST_TREES = 40  # the built-in forest; scikit-learn's gets 100
MAX_CLASSES = 12

#: (band, Earth Search v1 asset key, ground sample distance in metres), in feature order.
BANDS: tuple[tuple[str, str, int], ...] = (
    ("B02", "blue", 10),
    ("B03", "green", 10),
    ("B04", "red", 10),
    ("B08", "nir", 10),
    ("B11", "swir16", 20),
    ("B12", "swir22", 20),
)
BAND_ORDER: tuple[str, ...] = tuple(b[0] for b in BANDS)
INDEX_ORDER: tuple[str, ...] = ("NDVI", "NDWI", "NDBI")
FEATURE_ORDER: tuple[str, ...] = BAND_ORDER + INDEX_ORDER

RULE = "Classify needs at least 2 classes with at least 3 points each."
TOO_LARGE = "Zoom in: Classify works on a view at most 0.1 by 0.1 degrees (about 11 km)."
ACROSS_180 = "Classify works on a view on one side of the antimeridian; move the map a little."
NO_SCENE = (
    "No Sentinel-2 scene with under {cloud:.0f}% cloud covers this view in {year}; "
    "try another year."
)
STAC_DOWN = (
    "Earth Search (Element 84) did not answer, so no Sentinel-2 scene could be found "
    "(no network, or the service is down); try again in a minute."
)
STAC_LIMITED = (
    "Earth Search (Element 84) is refusing requests for the moment (HTTP 429); "
    "try again in a minute."
)
COG_DOWN = (
    "The Sentinel-2 bands for scene {scene} did not load from AWS (no network, or the "
    "file moved); try again, or pick another year."
)
COG_UNSUPPORTED = (
    "The Sentinel-2 band file for scene {scene} uses a GeoTIFF layout this reader does "
    "not handle ({why})."
)
NO_SAMPLES = (
    "The points for '{name}' all fall on pixels with no data in this scene; move them "
    "onto imagery."
)
ALPHAEARTH_NOTE = (
    "Google's AlphaEarth embeddings need the owner's own free non-commercial Earth Engine "
    "registration; that option is off and not built in this version, so Classify uses "
    "Sentinel-2 bands."
)
SKLEARN_MISSING = (
    "scikit-learn is not installed, so the built-in random forest ran "
    '(pip install -e ".[classify]" adds scikit-learn).'
)
CREDIT = (
    "Contains modified Copernicus Sentinel data {year} (ESA), Sentinel-2 L2A via "
    "Element 84 Earth Search on AWS."
)

STAC_CACHE_S = 24 * 3600.0
STACK_CACHE_MAX = 3
HEADER_CACHE_MAX = 64


class ClassifyError(Exception):
    """Bad input: carries the HTTP status and the sentence for the user."""

    def __init__(self, status: int, sentence: str) -> None:
        super().__init__(sentence)
        self.status = status
        self.sentence = sentence


# --------------------------------------------------------------------------- STAC


@dataclass(frozen=True)
class BandAsset:
    href: str
    transform: tuple[float, float, float, float, float, float]  # a, b, c, d, e, f
    shape: tuple[int, int]  # rows, cols
    scale: float
    offset: float
    nodata: int


@dataclass(frozen=True)
class Scene:
    id: str
    datetime: str
    cloud_cover: float
    epsg: int
    platform: str
    rings: tuple[tuple[tuple[float, float], ...], ...]  # outer rings, (lon, lat)
    bands: Mapping[str, BandAsset]
    thumbnail: str | None = None

    @property
    def date(self) -> str:
        return self.datetime[:10]


def _band_asset(asset: Mapping[str, Any]) -> BandAsset | None:
    href = asset.get("href")
    tr = asset.get("proj:transform")
    shape = asset.get("proj:shape")
    if not isinstance(href, str) or not isinstance(tr, list) or len(tr) < 6:
        return None
    if not isinstance(shape, list) or len(shape) != 2:
        return None
    raster = asset.get("raster:bands")
    info: Mapping[str, Any] = raster[0] if isinstance(raster, list) and raster else {}
    try:
        return BandAsset(
            href=href,
            transform=(
                float(tr[0]),
                float(tr[1]),
                float(tr[2]),
                float(tr[3]),
                float(tr[4]),
                float(tr[5]),
            ),
            shape=(int(shape[0]), int(shape[1])),
            scale=float(info.get("scale", 0.0001)),
            offset=float(info.get("offset", 0.0)),
            nodata=int(info.get("nodata", 0)),
        )
    except (TypeError, ValueError):
        return None


def _find_asset(assets: Mapping[str, Any], band: str, key: str) -> Mapping[str, Any] | None:
    """The asset for one band: the v1 common-name key, the band id, or an eo:bands name."""
    for k in (key, band):
        a = assets.get(k)
        if isinstance(a, Mapping):
            return a
    for a in assets.values():
        if not isinstance(a, Mapping) or str(a.get("href", "")).endswith(".jp2"):
            continue
        for b in a.get("eo:bands") or []:
            if isinstance(b, Mapping) and band in (b.get("name"), b.get("common_name")):
                return a
    return None


def _rings(geometry: Any) -> tuple[tuple[tuple[float, float], ...], ...]:
    if not isinstance(geometry, Mapping):
        return ()
    kind = geometry.get("type")
    coords = geometry.get("coordinates") or []
    polys = [coords] if kind == "Polygon" else coords if kind == "MultiPolygon" else []
    out = []
    for poly in polys:
        if poly and poly[0]:
            out.append(tuple((float(p[0]), float(p[1])) for p in poly[0]))
    return tuple(out)


def parse_stac_items(collection: Mapping[str, Any]) -> list[Scene]:
    """Scenes with all six bands from an Earth Search item search answer."""
    scenes = []
    for f in collection.get("features") or []:
        if not isinstance(f, Mapping):
            continue
        props = f.get("properties") or {}
        assets = f.get("assets") or {}
        bands: dict[str, BandAsset] = {}
        for band, key, _gsd in BANDS:
            raw = _find_asset(assets, band, key)
            asset = _band_asset(raw) if raw is not None else None
            if asset is not None:
                bands[band] = asset
        if len(bands) != len(BANDS):
            continue
        epsg = props.get("proj:epsg")
        if not isinstance(epsg, int):
            continue
        thumb = assets.get("thumbnail")
        scenes.append(
            Scene(
                id=str(f.get("id", "")),
                datetime=str(props.get("datetime", "")),
                cloud_cover=float(props.get("eo:cloud_cover", 100.0)),
                epsg=epsg,
                platform=str(props.get("platform", "sentinel-2")),
                rings=_rings(f.get("geometry")),
                bands=bands,
                thumbnail=thumb.get("href") if isinstance(thumb, Mapping) else None,
            )
        )
    return scenes


def _inside(lon: np.ndarray, lat: np.ndarray, ring: Sequence[tuple[float, float]]) -> np.ndarray:
    """Even-odd point-in-polygon for arrays of points."""
    inside = np.zeros(lon.shape, dtype=bool)
    n = len(ring)
    for i in range(n - 1 if ring[0] == ring[-1] else n):
        x1, y1 = ring[i]
        x2, y2 = ring[(i + 1) % n]
        if y1 == y2:
            continue
        crosses = (lat >= min(y1, y2)) & (lat < max(y1, y2))
        x_at = x1 + (lat - y1) * (x2 - x1) / (y2 - y1)
        inside ^= crosses & (lon < x_at)
    return inside


def coverage(scene: Scene, box: tuple[float, float, float, float], samples: int = 21) -> float:
    """Share (0..1) of a south/west/north/east box inside the scene's footprint."""
    s, w, n, e = box
    lat, lon = np.meshgrid(np.linspace(s, n, samples), np.linspace(w, e, samples), indexing="ij")
    hit = np.zeros(lat.shape, dtype=bool)
    for ring in scene.rings:
        hit |= _inside(lon, lat, ring)
    return float(hit.mean())


def choose_scene(
    scenes: Sequence[Scene], box: tuple[float, float, float, float]
) -> tuple[Scene, float] | None:
    """The least cloudy scene covering the whole box, else the one covering the most."""
    scored = [(coverage(sc, box), sc) for sc in scenes]
    full = [(c, sc) for c, sc in scored if c >= 0.999]
    if full:
        c, best = min(full, key=lambda t: (t[1].cloud_cover, t[1].datetime))
        return best, 1.0
    part = [(c, sc) for c, sc in scored if c > 0]
    if not part:
        return None
    c, best = max(part, key=lambda t: (round(t[0], 2), -t[1].cloud_cover))
    return best, c


def stac_body(box: tuple[float, float, float, float], year: int) -> dict[str, Any]:
    s, w, n, e = box
    return {
        "collections": [COLLECTION],
        "bbox": [w, s, e, n],
        "datetime": f"{year}-01-01T00:00:00Z/{year}-12-31T23:59:59Z",
        "query": {"eo:cloud_cover": {"lt": MAX_CLOUD}},
        "sortby": [{"field": "properties.eo:cloud_cover", "direction": "asc"}],
        "limit": STAC_LIMIT,
    }


async def post_stac(body: Mapping[str, Any]) -> tuple[int, Any]:
    """(HTTP status, parsed JSON or None) for an item search. Status 0 means no answer."""
    await hostthrottle.wait_turn(STAC_HOST)
    try:
        headers = {"User-Agent": USER_AGENT}
        async with httpx.AsyncClient(timeout=TIMEOUT_S, headers=headers) as client:
            resp = await client.post(STAC_URL, json=dict(body))
    except httpx.HTTPError:
        return 0, None
    if resp.status_code != 200:
        return resp.status_code, None
    try:
        return 200, resp.json()
    except ValueError:
        return 200, None


# --------------------------------------------------------------------------- projection

_A = 6378137.0
_F = 1 / 298.257223563
_N = _F / (2 - _F)
_K0 = 0.9996
_RECT_A = _A / (1 + _N) * (1 + _N**2 / 4 + _N**4 / 64)
_ALPHA = (
    _N / 2 - 2 * _N**2 / 3 + 5 * _N**3 / 16,
    13 * _N**2 / 48 - 3 * _N**3 / 5,
    61 * _N**3 / 240,
)
_E = 2 * math.sqrt(_N) / (1 + _N)


def utm_zone_of(epsg: int) -> tuple[int, bool]:
    """(zone, southern) for EPSG 326zz or 327zz."""
    if 32601 <= epsg <= 32660:
        return epsg - 32600, False
    if 32701 <= epsg <= 32760:
        return epsg - 32700, True
    raise ValueError(f"EPSG {epsg} is not a UTM zone")


def utm_forward(
    lat: np.ndarray | float, lon: np.ndarray | float, zone: int, south: bool
) -> tuple[np.ndarray, np.ndarray]:
    """Easting and northing in metres for latitude and longitude in degrees."""
    phi = np.radians(np.asarray(lat, dtype=np.float64))
    lam = np.radians(np.asarray(lon, dtype=np.float64) - (zone * 6 - 183))
    sin_phi = np.sin(phi)
    t = np.sinh(np.arctanh(sin_phi) - _E * np.arctanh(_E * sin_phi))
    xi = np.arctan2(t, np.cos(lam))
    eta = np.arctanh(np.sin(lam) / np.sqrt(1 + t * t))
    east = eta.copy()
    north = xi.copy()
    for j, a in enumerate(_ALPHA, start=1):
        east += a * np.cos(2 * j * xi) * np.sinh(2 * j * eta)
        north += a * np.sin(2 * j * xi) * np.cosh(2 * j * eta)
    e = 500_000.0 + _K0 * _RECT_A * east
    n = _K0 * _RECT_A * north + (10_000_000.0 if south else 0.0)
    return e, n


# --------------------------------------------------------------------------- grid


@dataclass(frozen=True)
class ViewGrid:
    """A regular latitude/longitude grid of about 10 m cells; row 0 is the north edge."""

    south: float
    west: float
    north: float
    east: float
    rows: int
    cols: int

    @property
    def dlat(self) -> float:
        return (self.north - self.south) / self.rows

    @property
    def dlon(self) -> float:
        return (self.east - self.west) / self.cols

    def centres(self) -> tuple[np.ndarray, np.ndarray]:
        lat = self.north - (np.arange(self.rows) + 0.5) * self.dlat
        lon = self.west + (np.arange(self.cols) + 0.5) * self.dlon
        return np.meshgrid(lat, lon, indexing="ij")

    def cell_of(self, lat: float, lon: float) -> tuple[int, int] | None:
        r = int(math.floor((self.north - lat) / self.dlat))
        c = int(math.floor((lon - self.west) / self.dlon))
        if 0 <= r < self.rows and 0 <= c < self.cols:
            return r, c
        return None

    def cell_area_km2(self) -> float:
        mid = math.radians((self.south + self.north) / 2)
        return (self.dlat * M_PER_DEG) * (self.dlon * M_PER_DEG * math.cos(mid)) / 1e6


def view_grid(south: float, west: float, north: float, east: float) -> ViewGrid:
    mid = math.radians((south + north) / 2)
    rows = max(1, math.ceil((north - south) * M_PER_DEG / STEP_M))
    cols = max(1, math.ceil((east - west) * M_PER_DEG * math.cos(mid) / STEP_M))
    return ViewGrid(south, west, north, east, rows, cols)


def check_box(south: float, west: float, north: float, east: float) -> None:
    if not (-90 <= south < north <= 90) or not (-180 <= west <= 180 and -180 <= east <= 180):
        raise ClassifyError(400, "That is not a box on the globe.")
    if west >= east:
        raise ClassifyError(400, ACROSS_180)
    if north - south > MAX_SPAN_DEG + 1e-9 or east - west > MAX_SPAN_DEG + 1e-9:
        raise ClassifyError(400, TOO_LARGE)


def check_year(year: int, now: datetime | None = None) -> None:
    last = (now or datetime.now(UTC)).year
    if not FIRST_YEAR <= year <= last:
        raise ClassifyError(400, f"Pick a year from {FIRST_YEAR} to {last}.")


# --------------------------------------------------------------------------- training


@dataclass
class TrainingSet:
    names: list[str]
    colors: list[str]
    points: list[list[tuple[float, float]]]  # per class, (lat, lon) inside the box
    outside: int = 0


def collect_training(
    classes: Sequence[Mapping[str, Any]], box: tuple[float, float, float, float]
) -> TrainingSet:
    """Classes and their points inside the box, refused with RULE when too few."""
    s, w, n, e = box
    names: list[str] = []
    colors: list[str] = []
    pts: list[list[tuple[float, float]]] = []
    outside = 0
    for i, c in enumerate(classes[:MAX_CLASSES]):
        name = str(c.get("name") or f"Class {i + 1}").strip()[:40] or f"Class {i + 1}"
        inside: list[tuple[float, float]] = []
        for p in c.get("points") or []:
            try:
                lat, lon = float(p[0]), float(p[1])
            except (TypeError, ValueError, IndexError):
                continue
            if s <= lat <= n and w <= lon <= e:
                inside.append((lat, lon))
            else:
                outside += 1
        names.append(name)
        colors.append(str(c.get("color") or ""))
        pts.append(inside)
    check_rule([len(p) for p in pts])
    return TrainingSet(names, colors, pts, outside)


def check_rule(counts: Sequence[int]) -> None:
    """Raise ClassifyError(400, RULE) unless 2 or more classes have 3 or more points."""
    if len(counts) < MIN_CLASSES or any(c < MIN_POINTS for c in counts):
        raise ClassifyError(400, RULE)


def rule_sentence(counts: Sequence[int]) -> str | None:
    """RULE when the counts break it, else None."""
    try:
        check_rule(counts)
    except ClassifyError as exc:
        return exc.sentence
    return None


# --------------------------------------------------------------------------- features


def stack_features(bands: Mapping[str, np.ndarray]) -> np.ndarray:
    """Reflectance bands to the (..., 9) feature array in FEATURE_ORDER.

    ``bands`` maps each id in BAND_ORDER to reflectance (unitless) of one shape;
    the result's last axis is B02, B03, B04, B08, B11, B12, NDVI, NDWI, NDBI.
    """
    layers = [np.asarray(bands[b], dtype=np.float32) for b in BAND_ORDER]
    blue, green, red, nir, swir1, _swir2 = layers

    def ratio(a: np.ndarray, b: np.ndarray) -> np.ndarray:
        den = a + b
        out: np.ndarray = np.zeros_like(den)
        np.divide(a - b, den, out=out, where=np.abs(den) > 1e-6)
        return out

    layers += [ratio(nir, red), ratio(green, nir), ratio(swir1, nir)]
    stacked: np.ndarray = np.stack(layers, axis=-1)
    return stacked


@dataclass
class Stack:
    grid: ViewGrid
    features: np.ndarray  # (rows, cols, 9) float32
    valid: np.ndarray  # (rows, cols) bool


# --------------------------------------------------------------------------- COG reader


class NeedMoreBytes(Exception):
    def __init__(self, needed: int) -> None:
        super().__init__(needed)
        self.needed = needed


class UnsupportedTiff(Exception):
    pass


_TYPE_SIZE = {1: 1, 2: 1, 3: 2, 4: 4, 5: 8, 7: 1, 12: 8, 16: 8, 17: 8}
_TYPE_FMT = {1: "B", 2: "B", 3: "H", 4: "I", 7: "B", 12: "d", 16: "Q", 17: "q"}


@dataclass(frozen=True)
class CogLayout:
    width: int
    height: int
    tile_width: int
    tile_height: int
    bits: int
    compression: int
    predictor: int
    little_endian: bool
    offsets: tuple[int, ...]
    byte_counts: tuple[int, ...]
    pixel_scale: tuple[float, ...] = ()
    tiepoint: tuple[float, ...] = ()

    @property
    def tiles_across(self) -> int:
        return -(-self.width // self.tile_width)

    @property
    def tiles_down(self) -> int:
        return -(-self.height // self.tile_height)


def parse_cog_header(buf: bytes) -> CogLayout:
    """The first image (full resolution) of a tiled TIFF or BigTIFF.

    Raises NeedMoreBytes when the header runs past ``buf``.
    """
    if len(buf) < 16:
        raise NeedMoreBytes(16)
    order = buf[:2]
    if order not in (b"II", b"MM"):
        raise UnsupportedTiff("not a TIFF file")
    e = "<" if order == b"II" else ">"
    magic = struct.unpack(e + "H", buf[2:4])[0]
    big = magic == 43
    if magic not in (42, 43):
        raise UnsupportedTiff("not a TIFF file")
    ifd = struct.unpack(e + "Q", buf[8:16])[0] if big else struct.unpack(e + "I", buf[4:8])[0]

    def need(end: int) -> None:
        if end > len(buf):
            raise NeedMoreBytes(end)

    cnt_size, entry_size = (8, 20) if big else (2, 12)
    need(ifd + cnt_size)
    count = struct.unpack(e + ("Q" if big else "H"), buf[ifd : ifd + cnt_size])[0]
    need(ifd + cnt_size + count * entry_size)
    tags: dict[int, tuple[Any, ...]] = {}
    for i in range(count):
        at = ifd + cnt_size + i * entry_size
        if big:
            tag, typ, n = struct.unpack(e + "HHQ", buf[at : at + 12])
            inline, slot = buf[at + 12 : at + 20], 8
        else:
            tag, typ, n = struct.unpack(e + "HHI", buf[at : at + 8])
            inline, slot = buf[at + 8 : at + 12], 4
        size = _TYPE_SIZE.get(typ)
        fmt = _TYPE_FMT.get(typ)
        if size is None or fmt is None:
            continue
        total = size * n
        if total <= slot:
            data = inline[:total]
        else:
            off = struct.unpack(e + ("Q" if big else "I"), inline)[0]
            need(off + total)
            data = buf[off : off + total]
        tags[tag] = struct.unpack(e + fmt * n, data) if typ != 2 else (data,)

    def one(tag: int, default: int | None = None) -> int:
        v = tags.get(tag)
        if v is None:
            if default is None:
                raise UnsupportedTiff(f"tag {tag} missing")
            return default
        return int(v[0])

    if 322 not in tags or 324 not in tags:
        raise UnsupportedTiff("strips, not tiles")
    if one(277, 1) != 1:
        raise UnsupportedTiff("more than one sample per pixel")
    bits = one(258, 8)
    if bits not in (8, 16):
        raise UnsupportedTiff(f"{bits}-bit samples")
    compression = one(259, 1)
    if compression not in (1, 8, 32946):
        raise UnsupportedTiff(f"compression {compression}")
    predictor = one(317, 1)
    if predictor not in (1, 2):
        raise UnsupportedTiff(f"predictor {predictor}")
    return CogLayout(
        width=one(256),
        height=one(257),
        tile_width=one(322),
        tile_height=one(323),
        bits=bits,
        compression=compression,
        predictor=predictor,
        little_endian=e == "<",
        offsets=tuple(int(x) for x in tags[324]),
        byte_counts=tuple(int(x) for x in tags[325]),
        pixel_scale=tuple(float(x) for x in tags.get(33550, ())),
        tiepoint=tuple(float(x) for x in tags.get(33922, ())),
    )


def decode_tile(layout: CogLayout, raw: bytes) -> np.ndarray:
    """One tile's bytes to a (tile_height, tile_width) array."""
    dtype = np.dtype(
        ("<" if layout.little_endian else ">") + ("u2" if layout.bits == 16 else "u1")
    )
    th, tw = layout.tile_height, layout.tile_width
    if not raw:
        return np.zeros((th, tw), dtype=dtype.newbyteorder("="))
    data = zlib.decompress(raw) if layout.compression in (8, 32946) else raw
    arr = (
        np.frombuffer(data, dtype=dtype, count=th * tw)
        .reshape(th, tw)
        .astype(dtype.newbyteorder("="))
    )
    if layout.predictor == 2:
        arr = np.cumsum(arr, axis=1, dtype=arr.dtype)
    return arr


def tiles_for_window(
    layout: CogLayout, r0: int, r1: int, c0: int, c1: int
) -> list[tuple[int, int]]:
    """(tile row, tile col) of every tile touching pixel rows r0..r1-1, cols c0..c1-1."""
    tr0, tr1 = r0 // layout.tile_height, (r1 - 1) // layout.tile_height
    tc0, tc1 = c0 // layout.tile_width, (c1 - 1) // layout.tile_width
    return [(tr, tc) for tr in range(tr0, tr1 + 1) for tc in range(tc0, tc1 + 1)]


def coalesce(spans: Sequence[tuple[int, int]], max_gap: int = 262_144) -> list[tuple[int, int]]:
    """Merge (start, length) byte spans that are adjacent or close into fewer reads."""
    runs: list[list[int]] = []
    for start, length in sorted(s for s in spans if s[1] > 0):
        end = start + length
        if runs and start - runs[-1][1] <= max_gap:
            runs[-1][1] = max(runs[-1][1], end)
        else:
            runs.append([start, end])
    return [(a, b - a) for a, b in runs]


async def get_range(url: str, start: int, length: int) -> bytes:
    """``length`` bytes of ``url`` from ``start``; raises httpx.HTTPError on failure."""
    await hostthrottle.wait_turn(urlsplit(url).netloc, gap_s=COG_GAP_S)
    headers = {"User-Agent": USER_AGENT, "Range": f"bytes={start}-{start + length - 1}"}
    async with httpx.AsyncClient(timeout=TIMEOUT_S, headers=headers) as client:
        resp = await client.get(url)
    if resp.status_code not in (200, 206):
        raise httpx.HTTPStatusError(
            f"HTTP {resp.status_code}", request=resp.request, response=resp
        )
    body = resp.content
    return body[start : start + length] if resp.status_code == 200 else body


_headers: OrderedDict[str, CogLayout] = OrderedDict()


async def cog_layout(url: str) -> CogLayout:
    hit = _headers.get(url)
    if hit is not None:
        _headers.move_to_end(url)
        return hit
    size = 65_536
    while True:
        buf = await get_range(url, 0, size)
        try:
            layout = parse_cog_header(buf)
            break
        except NeedMoreBytes as more:
            if len(buf) < size or more.needed > 4_000_000:
                raise UnsupportedTiff("header too large or cut short") from None
            size = max(size * 4, more.needed + 1024)
    _headers[url] = layout
    while len(_headers) > HEADER_CACHE_MAX:
        _headers.popitem(last=False)
    return layout


async def read_window(url: str, r0: int, r1: int, c0: int, c1: int) -> np.ndarray:
    """Pixel rows r0..r1-1 and cols c0..c1-1 of the file's full-resolution image."""
    layout = await cog_layout(url)
    r0, c0 = max(0, r0), max(0, c0)
    r1, c1 = min(layout.height, r1), min(layout.width, c1)
    out = np.zeros((max(0, r1 - r0), max(0, c1 - c0)), dtype=np.uint16)
    if out.size == 0:
        return out
    tiles = tiles_for_window(layout, r0, r1, c0, c1)
    index = {t: t[0] * layout.tiles_across + t[1] for t in tiles}
    spans = [(layout.offsets[i], layout.byte_counts[i]) for i in index.values()]
    blobs: list[tuple[int, bytes]] = []
    for start, length in coalesce(spans):
        blobs.append((start, await get_range(url, start, length)))

    def raw_of(i: int) -> bytes:
        off, n = layout.offsets[i], layout.byte_counts[i]
        if n == 0:
            return b""
        for start, blob in blobs:
            if start <= off and off + n <= start + len(blob):
                return blob[off - start : off - start + n]
        raise UnsupportedTiff("a tile was not in the bytes read")

    def assemble() -> None:
        th, tw = layout.tile_height, layout.tile_width
        for (tr, tc), i in index.items():
            tile = decode_tile(layout, raw_of(i))
            y0, x0 = tr * th, tc * tw
            ys, ye = max(r0, y0), min(r1, y0 + th)
            xs, xe = max(c0, x0), min(c1, x0 + tw)
            if ys < ye and xs < xe:
                out[ys - r0 : ye - r0, xs - c0 : xe - c0] = tile[
                    ys - y0 : ye - y0, xs - x0 : xe - x0
                ]

    await asyncio.to_thread(assemble)
    return out


async def sample_band(asset: BandAsset, east: np.ndarray, north: np.ndarray) -> np.ndarray:
    """The band's raw values at each easting/northing (nearest pixel); nodata outside."""
    a, _b, c, _d, e, f = asset.transform
    col = np.floor((east - c) / a).astype(np.int64)
    row = np.floor((north - f) / e).astype(np.int64)
    rows, cols = asset.shape
    inside = (row >= 0) & (row < rows) & (col >= 0) & (col < cols)
    out = np.full(east.shape, asset.nodata, dtype=np.uint16)
    if not inside.any():
        return out
    r0, r1 = int(row[inside].min()), int(row[inside].max()) + 1
    c0, c1 = int(col[inside].min()), int(col[inside].max()) + 1
    window = await read_window(asset.href, r0, r1, c0, c1)
    out[inside] = window[row[inside] - r0, col[inside] - c0]
    return out


_stacks: OrderedDict[tuple[str, float, float, float, float], Stack] = OrderedDict()


async def load_stack(scene: Scene, grid: ViewGrid) -> Stack:
    """Every band sampled onto the grid, as features; cached for the last few views."""
    key = (
        scene.id,
        round(grid.south, 5),
        round(grid.west, 5),
        round(grid.north, 5),
        round(grid.east, 5),
    )
    hit = _stacks.get(key)
    if hit is not None:
        _stacks.move_to_end(key)
        return hit
    zone, south = utm_zone_of(scene.epsg)
    lat, lon = grid.centres()
    east, north = utm_forward(lat, lon, zone, south)
    refl: dict[str, np.ndarray] = {}
    valid = np.ones(lat.shape, dtype=bool)
    for band in BAND_ORDER:
        asset = scene.bands[band]
        raw = await sample_band(asset, east, north)
        valid &= raw != asset.nodata
        refl[band] = raw.astype(np.float32) * asset.scale + asset.offset
    features = await asyncio.to_thread(stack_features, refl)
    stack = Stack(grid=grid, features=features, valid=valid)
    _stacks[key] = stack
    while len(_stacks) > STACK_CACHE_MAX:
        _stacks.popitem(last=False)
    return stack


# --------------------------------------------------------------------------- forest


@dataclass
class _Tree:
    feature: np.ndarray
    threshold: np.ndarray
    left: np.ndarray
    right: np.ndarray
    value: np.ndarray  # (nodes, classes) class shares at each node
    depth: int


@dataclass
class SmallForest:
    """A random forest in NumPy: bootstrap samples, Gini splits on sqrt(features) per node."""

    n_trees: int = 40
    max_depth: int = 12
    seed: int = 0
    trees: list[_Tree] = field(default_factory=list)
    n_classes: int = 0

    def fit(self, x: np.ndarray, y: np.ndarray) -> SmallForest:
        rng = np.random.default_rng(self.seed)
        x = np.asarray(x, dtype=np.float32)
        y = np.asarray(y, dtype=np.int64)
        self.n_classes = int(y.max()) + 1
        k = max(1, int(round(math.sqrt(x.shape[1]))))
        self.trees = []
        for _ in range(self.n_trees):
            pick = rng.integers(0, len(y), len(y))
            self.trees.append(self._grow(x[pick], y[pick], k, rng))
        return self

    def _grow(self, x: np.ndarray, y: np.ndarray, k: int, rng: np.random.Generator) -> _Tree:
        feat: list[int] = []
        thr: list[float] = []
        left: list[int] = []
        right: list[int] = []
        value: list[np.ndarray] = []
        deepest = 0
        stack: list[tuple[np.ndarray, int, int]] = []

        def new_node(idx: np.ndarray) -> int:
            feat.append(-1)
            thr.append(0.0)
            left.append(-1)
            right.append(-1)
            counts = np.bincount(y[idx], minlength=self.n_classes).astype(np.float64)
            value.append(counts / max(1.0, counts.sum()))
            return len(feat) - 1

        root = new_node(np.arange(len(y)))
        stack.append((np.arange(len(y)), root, 0))
        while stack:
            idx, node, depth = stack.pop()
            deepest = max(deepest, depth)
            labels = y[idx]
            if depth >= self.max_depth or len(idx) < 2 or np.all(labels == labels[0]):
                continue
            best = self._best_split(x[idx], labels, rng.permutation(x.shape[1])[:k])
            if best is None:
                best = self._best_split(x[idx], labels, np.arange(x.shape[1]))
            if best is None:
                continue
            f, t = best
            go_left = x[idx, f] <= t
            li, ri = idx[go_left], idx[~go_left]
            feat[node], thr[node] = f, t
            left[node] = new_node(li)
            right[node] = new_node(ri)
            stack.append((li, left[node], depth + 1))
            stack.append((ri, right[node], depth + 1))
        return _Tree(
            feature=np.array(feat, dtype=np.int64),
            threshold=np.array(thr, dtype=np.float32),
            left=np.array(left, dtype=np.int64),
            right=np.array(right, dtype=np.int64),
            value=np.array(value, dtype=np.float32),
            depth=deepest,
        )

    def _best_split(
        self, x: np.ndarray, y: np.ndarray, features: np.ndarray
    ) -> tuple[int, float] | None:
        n = len(y)
        onehot = np.eye(self.n_classes, dtype=np.float64)[y]
        best: tuple[float, int, float] | None = None
        total = onehot.sum(0)
        parent = 1.0 - float(((total / n) ** 2).sum())
        nl = np.arange(1, n, dtype=np.float64)
        nr = n - nl
        for f in features:
            order = np.argsort(x[:, f], kind="stable")
            xs = x[order, f]
            cum = np.cumsum(onehot[order], axis=0)[:-1]
            right_counts = total - cum
            gl = 1.0 - ((cum / nl[:, None]) ** 2).sum(1)
            gr = 1.0 - ((right_counts / nr[:, None]) ** 2).sum(1)
            score = (nl * gl + nr * gr) / n
            ok = xs[1:] > xs[:-1]
            if not ok.any():
                continue
            score = np.where(ok, score, np.inf)
            i = int(np.argmin(score))
            if score[i] < parent - 1e-12 and (best is None or score[i] < best[0]):
                best = (float(score[i]), int(f), float((xs[i] + xs[i + 1]) / 2))
        return None if best is None else (best[1], best[2])

    def predict_proba(self, x: np.ndarray) -> np.ndarray:
        # One contiguous array per feature, and each tree walked node by node
        # with the indices that reach it, so every pixel is compared once per level.
        cols = np.ascontiguousarray(np.asarray(x, dtype=np.float32).T)
        n = cols.shape[1]
        out = np.zeros((n, self.n_classes), dtype=np.float32)
        leaf = np.zeros(n, dtype=np.int32)
        for tree in self.trees:
            todo: list[tuple[int, np.ndarray]] = [(0, np.arange(n, dtype=np.int32))]
            while todo:
                node, idx = todo.pop()
                if not len(idx):
                    continue
                f = int(tree.feature[node])
                if f < 0:
                    leaf[idx] = node
                    continue
                go_left = cols[f][idx] <= tree.threshold[node]
                todo.append((int(tree.left[node]), idx[go_left]))
                todo.append((int(tree.right[node]), idx[~go_left]))
            out += tree.value[leaf]
        return out / max(1, len(self.trees))

    def predict(self, x: np.ndarray) -> np.ndarray:
        return np.argmax(self.predict_proba(x), axis=1)


def sklearn_available() -> bool:
    try:
        import sklearn.ensemble  # noqa: F401
    except ImportError:
        return False
    return True


def fit_forest(x: np.ndarray, y: np.ndarray, prefer_sklearn: bool = True) -> tuple[Any, str]:
    """A fitted forest with ``predict``, and a phrase naming which forest it is."""
    if prefer_sklearn and sklearn_available():
        from sklearn.ensemble import RandomForestClassifier

        model = RandomForestClassifier(n_estimators=100, random_state=0, n_jobs=2)
        model.fit(x, y)
        return model, "scikit-learn random forest, 100 trees"
    forest = SmallForest(n_trees=FOREST_TREES).fit(x, y)
    return forest, f"built-in random forest, {forest.n_trees} trees (NumPy)"


def training_samples(stack: Stack, training: TrainingSet) -> tuple[np.ndarray, np.ndarray]:
    """Features of the 3 by 3 pixels around every point, with their class index."""
    xs: list[np.ndarray] = []
    ys: list[int] = []
    g = stack.grid
    for ci, pts in enumerate(training.points):
        got = 0
        for lat, lon in pts:
            cell = g.cell_of(lat, lon)
            if cell is None:
                continue
            r, c = cell
            for dr in range(-NEIGHBOURHOOD, NEIGHBOURHOOD + 1):
                for dc in range(-NEIGHBOURHOOD, NEIGHBOURHOOD + 1):
                    rr, cc = r + dr, c + dc
                    if 0 <= rr < g.rows and 0 <= cc < g.cols and stack.valid[rr, cc]:
                        xs.append(stack.features[rr, cc])
                        ys.append(ci)
                        got += 1
        if got == 0:
            raise ClassifyError(422, NO_SAMPLES.format(name=training.names[ci]))
    return np.array(xs, dtype=np.float32), np.array(ys, dtype=np.int64)


def classify_stack(
    stack: Stack, training: TrainingSet, prefer_sklearn: bool = True
) -> tuple[np.ndarray, str]:
    """(rows, cols) uint8 class index per pixel, NODATA_LABEL where the scene has none."""
    x, y = training_samples(stack, training)
    model, engine = fit_forest(x, y, prefer_sklearn)
    flat = stack.features.reshape(-1, stack.features.shape[-1])
    valid = stack.valid.reshape(-1)
    labels = np.full(flat.shape[0], NODATA_LABEL, dtype=np.uint8)
    if valid.any():
        labels[valid] = np.asarray(model.predict(flat[valid]), dtype=np.uint8)
    return labels.reshape(stack.valid.shape), engine


# --------------------------------------------------------------------------- service

_scene_cache: dict[tuple[int, float, float, float, float], tuple[float, list[Scene]]] = {}


def clear_cache() -> None:
    """Forget cached scenes, headers and stacks (tests)."""
    _scene_cache.clear()
    _headers.clear()
    _stacks.clear()


async def find_scene(
    box: tuple[float, float, float, float], year: int
) -> tuple[Scene, float] | str:
    """(scene, coverage) or a sentence saying why there is none."""
    key = (year,) + tuple(round(v, 3) for v in box)
    hit = _scene_cache.get(key)  # type: ignore[arg-type]
    if hit is not None and time.monotonic() - hit[0] < STAC_CACHE_S:
        scenes = hit[1]
    else:
        status, body = await post_stac(stac_body(box, year))
        if status == 429:
            return STAC_LIMITED
        if status != 200 or not isinstance(body, Mapping):
            return STAC_DOWN
        scenes = parse_stac_items(body)
        _scene_cache[key] = (time.monotonic(), scenes)  # type: ignore[index]
    chosen = choose_scene(scenes, box)
    if chosen is None:
        return NO_SCENE.format(cloud=MAX_CLOUD, year=year)
    return chosen


def scene_card(scene: Scene, cover: float) -> dict[str, Any]:
    return {
        "id": scene.id,
        "date": scene.date,
        "datetime": scene.datetime,
        "cloud_cover": round(scene.cloud_cover, 2),
        "platform": scene.platform,
        "epsg": scene.epsg,
        "coverage": round(cover, 3),
        "thumbnail": scene.thumbnail,
    }


def summarise(labels: np.ndarray, grid: ViewGrid, training: TrainingSet) -> list[dict[str, Any]]:
    counts = np.bincount(labels.reshape(-1), minlength=256)
    valid = int(counts[: len(training.names)].sum())
    area = grid.cell_area_km2()
    out = []
    for i, name in enumerate(training.names):
        n = int(counts[i])
        out.append(
            {
                "index": i,
                "name": name,
                "color": training.colors[i],
                "points": len(training.points[i]),
                "pixels": n,
                "percent": round(100.0 * n / valid, 1) if valid else 0.0,
                "area_km2": round(n * area, 3),
            }
        )
    return out


async def classify_view(
    south: float,
    west: float,
    north: float,
    east: float,
    year: int,
    classes: Sequence[Mapping[str, Any]],
    source: str = "sentinel-2",
) -> dict[str, Any]:
    """The class map for a view. Raises ClassifyError for bad input; upstream
    failures come back as ``{"error": sentence}``."""
    if source == "alphaearth":
        raise ClassifyError(501, ALPHAEARTH_NOTE)
    if source != "sentinel-2":
        raise ClassifyError(400, f"Unknown source '{source}'; use sentinel-2.")
    check_box(south, west, north, east)
    check_year(year)
    box = (south, west, north, east)
    training = collect_training(classes, box)
    found = await find_scene(box, year)
    if isinstance(found, str):
        return {"error": found}
    scene, cover = found
    grid = view_grid(*box)
    try:
        stack = await load_stack(scene, grid)
    except httpx.HTTPError:
        return {"error": COG_DOWN.format(scene=scene.id), "scene": scene_card(scene, cover)}
    except UnsupportedTiff as exc:
        return {
            "error": COG_UNSUPPORTED.format(scene=scene.id, why=exc),
            "scene": scene_card(scene, cover),
        }
    prefer = sklearn_available()
    labels, engine = await asyncio.to_thread(classify_stack, stack, training, prefer)
    notes = []
    if not prefer:
        notes.append(SKLEARN_MISSING)
    if training.outside:
        notes.append(
            f"{training.outside} point{'s' if training.outside != 1 else ''} outside the "
            "classified box were left out."
        )
    if cover < 0.999:
        notes.append(
            f"The clearest scene covers {cover * 100:.0f}% of the box; the rest is left blank."
        )
    nodata = float((labels == NODATA_LABEL).mean())
    return {
        "south": grid.south,
        "west": grid.west,
        "north": grid.north,
        "east": grid.east,
        "rows": grid.rows,
        "cols": grid.cols,
        "resolution_m": STEP_M,
        "year": year,
        "classes": summarise(labels, grid, training),
        "nodata_label": NODATA_LABEL,
        "nodata_percent": round(nodata * 100, 1),
        "labels_b64": base64.b64encode(labels.tobytes()).decode("ascii"),
        "scene": scene_card(scene, cover),
        "engine": engine,
        "features": list(FEATURE_ORDER),
        "samples_per_point": (2 * NEIGHBOURHOOD + 1) ** 2,
        "notes": notes,
        "credit": CREDIT.format(year=scene.date[:4]),
    }


async def scene_for_view(
    south: float, west: float, north: float, east: float, year: int
) -> dict[str, Any]:
    """The scene a classify of this view would use, or ``{"error": sentence}``."""
    check_box(south, west, north, east)
    check_year(year)
    found = await find_scene((south, west, north, east), year)
    if isinstance(found, str):
        return {"error": found}
    scene, cover = found
    return {"scene": scene_card(scene, cover), "credit": CREDIT.format(year=scene.date[:4])}


def options(now: datetime | None = None) -> dict[str, Any]:
    last = (now or datetime.now(UTC)).year
    return {
        "years": list(range(last, FIRST_YEAR - 1, -1)),
        "default_year": last - 1,
        "max_span_deg": MAX_SPAN_DEG,
        "resolution_m": STEP_M,
        "min_classes": MIN_CLASSES,
        "min_points": MIN_POINTS,
        "rule": RULE,
        "features": list(FEATURE_ORDER),
        "engine": (
            "scikit-learn random forest"
            if sklearn_available()
            else "built-in random forest (NumPy)"
        ),
        "sources": [
            {
                "id": "sentinel-2",
                "name": "Sentinel-2 L2A bands (Element 84 Earth Search)",
                "available": True,
            },
            {
                "id": "alphaearth",
                "name": "Google AlphaEarth embeddings (Earth Engine)",
                "available": False,
                "note": ALPHAEARTH_NOTE,
            },
        ],
    }
