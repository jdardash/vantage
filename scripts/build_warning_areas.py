"""Build src/sda/data/warning_areas.json.gz, the outlines behind code-only weather warnings.

Most MeteoAlarm warnings name their area only by a code (EMMA_ID, or a NUTS2,
NUTS3 or DWD warn-cell alias), and JMA names its warning areas by a six-digit
class10 code. This script turns both code lists into simplified outlines:

- MeteoAlarm geocodes: MeteoAlarm_Geocodes_<date>.json and the aliases CSV from
  https://gitlab.com/meteoalarm-pm-group/documents (MeteoAlarm, CC BY 4.0), 2,019
  EMMA_ID areas over 38 countries;
- JMA class10 areas: https://www.jma.go.jp/bosai/common/const/geojson/class10s.json
  (Japan Meteorological Agency, Government of Japan Standard Terms of Use 2.0).

    python scripts/build_warning_areas.py                 # downloads both sources
    python scripts/build_warning_areas.py --geocodes F --aliases F --jma F

Outlines are simplified with Douglas-Peucker at 0.02 degrees (about 2 km), at most
six parts per area and 160 vertices per ring, rounded to 0.001 degree. The output
is deterministic (sorted keys), so a rebuild from the same inputs changes nothing.
"""

from __future__ import annotations

import argparse
import csv
import gzip
import io
import json
import sys
import urllib.request
from pathlib import Path
from typing import Any

GEOCODE_DATE = "2026_11_13"
GITLAB_RAW = "https://gitlab.com/meteoalarm-pm-group/documents/-/raw/master/"
GEOCODES_URL = GITLAB_RAW + f"MeteoAlarm_Geocodes_{GEOCODE_DATE}.json"
ALIASES_URL = GITLAB_RAW + f"MeteoAlarm_Geocodes-Aliases_{GEOCODE_DATE}.csv"
JMA_URL = "https://www.jma.go.jp/bosai/common/const/geojson/class10s.json"
USER_AGENT = "vantage/0.3 (build_warning_areas.py)"

TOLERANCE_DEG = 0.02
MAX_PARTS = 6
MAX_RING = 160
MIN_PART_AREA = 0.0004  # square degrees; islets smaller than this are dropped
OUT = Path(__file__).resolve().parent.parent / "src" / "sda" / "data" / "warning_areas.json.gz"

# Alias kinds a MeteoAlarm feed may name instead of EMMA_ID.
ALIAS_TYPES = {"NUTS2", "NUTS3", "WARNCELLID", "WARNCELL", "CISORP", "FIPS"}


def _download(url: str) -> bytes:
    req = urllib.request.Request(url, headers={"User-Agent": USER_AGENT})
    with urllib.request.urlopen(req, timeout=180) as resp:  # noqa: S310 - fixed https URLs
        return resp.read()


def _perp(p: tuple[float, float], a: tuple[float, float], b: tuple[float, float]) -> float:
    (x, y), (x1, y1), (x2, y2) = p, a, b
    dx, dy = x2 - x1, y2 - y1
    if dx == 0 and dy == 0:
        return ((x - x1) ** 2 + (y - y1) ** 2) ** 0.5
    return abs(dy * x - dx * y + x2 * y1 - y2 * x1) / (dx * dx + dy * dy) ** 0.5


def simplify(points: list[tuple[float, float]], tol: float) -> list[tuple[float, float]]:
    """Douglas-Peucker, iterative, keeping the first and last point."""
    n = len(points)
    if n < 4:
        return list(points)
    keep = [False] * n
    keep[0] = keep[-1] = True
    stack = [(0, n - 1)]
    while stack:
        lo, hi = stack.pop()
        best, idx = 0.0, -1
        for i in range(lo + 1, hi):
            d = _perp(points[i], points[lo], points[hi])
            if d > best:
                best, idx = d, i
        if idx >= 0 and best > tol:
            keep[idx] = True
            stack.append((lo, idx))
            stack.append((idx, hi))
    return [p for p, k in zip(points, keep, strict=True) if k]


def _area(points: list[tuple[float, float]]) -> float:
    s = 0.0
    for (x1, y1), (x2, y2) in zip(points, points[1:] + points[:1], strict=True):
        s += x1 * y2 - x2 * y1
    return abs(s) / 2.0


def outline(geometry: dict[str, Any]) -> list[list[float]]:
    """Simplified outer rings as flat [lon, lat, lon, lat, ...] lists, largest first."""
    kind = geometry.get("type")
    coords = geometry.get("coordinates") or []
    polygons = [coords] if kind == "Polygon" else list(coords) if kind == "MultiPolygon" else []
    parts: list[tuple[float, list[tuple[float, float]]]] = []
    for poly in polygons:
        if not poly or len(poly[0]) < 4:
            continue
        ring = [(float(p[0]), float(p[1])) for p in poly[0]]
        parts.append((_area(ring), ring))
    parts.sort(key=lambda t: -t[0])
    out: list[list[float]] = []
    for i, (area, ring) in enumerate(parts[:MAX_PARTS]):
        if i > 0 and area < MIN_PART_AREA:
            break
        tol = TOLERANCE_DEG
        simple = simplify(ring, tol)
        while len(simple) > MAX_RING:
            tol *= 1.6
            simple = simplify(ring, tol)
        if len(simple) < 4:
            # A tiny area: keep its bounding box so it still has a place on the map.
            xs = [p[0] for p in ring]
            ys = [p[1] for p in ring]
            simple = [(min(xs), min(ys)), (max(xs), min(ys)), (max(xs), max(ys)),
                      (min(xs), max(ys)), (min(xs), min(ys))]
        flat: list[float] = []
        for x, y in simple:
            flat.extend([round(x, 3), round(y, 3)])
        out.append(flat)
    return out


def build(geocodes: dict[str, Any], aliases_csv: str, jma: dict[str, Any]) -> dict[str, Any]:
    areas: dict[str, dict[str, Any]] = {}
    for f in geocodes.get("features", []):
        props = f.get("properties") or {}
        code = str(props.get("code") or "")
        rings = outline(f.get("geometry") or {})
        if code and rings:
            areas[code] = {"name": str(props.get("name") or ""),
                           "country": str(props.get("country") or ""), "rings": rings}
    aliases: dict[str, str] = {}
    for row in csv.DictReader(io.StringIO(aliases_csv)):
        if row.get("ALIAS_TYPE") in ALIAS_TYPES and row.get("CODE") in areas:
            aliases[str(row["ALIAS_CODE"])] = str(row["CODE"])
    # JMA lists some areas (Soya, Sado, the Ogasawara islands...) as several
    # features under one code: their parts are merged before simplifying.
    merged: dict[str, tuple[dict[str, Any], list[Any]]] = {}
    for f in jma.get("features", []):
        props = f.get("properties") or {}
        code = str(props.get("code") or "")
        geom = f.get("geometry") or {}
        kind = geom.get("type")
        polys = ([geom.get("coordinates")] if kind == "Polygon"
                 else list(geom.get("coordinates") or []) if kind == "MultiPolygon" else [])
        if code:
            merged.setdefault(code, (props, []))[1].extend(p for p in polys if p)
    for code, (props, polys) in merged.items():
        rings = outline({"type": "MultiPolygon", "coordinates": polys})
        if rings:
            areas["JMA-" + code] = {"name": str(props.get("enName") or props.get("name") or ""),
                                    "name_ja": str(props.get("name") or ""), "country": "JP",
                                    "rings": rings}
    return {
        "meta": {
            "meteoalarm_geocodes": GEOCODES_URL,
            "meteoalarm_aliases": ALIASES_URL,
            "jma_class10": JMA_URL,
            "tolerance_deg": TOLERANCE_DEG,
            "credit": "Outlines: MeteoAlarm geocodes (CC BY 4.0); Japan Meteorological Agency "
                      "class10 areas (Government of Japan Standard Terms of Use 2.0)",
        },
        "aliases": dict(sorted(aliases.items())),
        "areas": dict(sorted(areas.items())),
    }


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    ap.add_argument("--geocodes", type=Path, help="MeteoAlarm_Geocodes_*.json (else downloaded)")
    ap.add_argument("--aliases", type=Path,
                    help="MeteoAlarm_Geocodes-Aliases_*.csv (else downloaded)")
    ap.add_argument("--jma", type=Path, help="JMA class10s.json (else downloaded)")
    ap.add_argument("--out", type=Path, default=OUT)
    args = ap.parse_args(argv)
    geo = args.geocodes.read_bytes() if args.geocodes else _download(GEOCODES_URL)
    ali = args.aliases.read_bytes() if args.aliases else _download(ALIASES_URL)
    jma = args.jma.read_bytes() if args.jma else _download(JMA_URL)
    data = build(json.loads(geo), ali.decode("utf-8-sig"), json.loads(jma))
    raw = json.dumps(data, separators=(",", ":"), ensure_ascii=False,
                     sort_keys=True).encode("utf-8")
    args.out.parent.mkdir(parents=True, exist_ok=True)
    with args.out.open("wb") as fh, \
            gzip.GzipFile(filename="", mode="wb", fileobj=fh, mtime=0) as gz:
        gz.write(raw)
    n_jma = sum(1 for k in data["areas"] if k.startswith("JMA-"))
    print(f"{len(data['areas']) - n_jma} MeteoAlarm areas, {len(data['aliases'])} aliases, "
          f"{n_jma} JMA areas; {len(raw) / 1e6:.2f} MB raw, "
          f"{args.out.stat().st_size / 1e6:.2f} MB gzipped -> {args.out}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
