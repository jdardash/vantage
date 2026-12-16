"""Build src/sda/data/ca_peaks.tsv.gz: every named summit in California from GeoNames.

Usage:
    python scripts/build_ca_peaks.py path/to/US.zip

US.zip is https://download.geonames.org/export/dump/US.zip (CC BY 4.0). The US
records come from USGS GNIS, which files most summits as MT (mountain); ranges
(MTS) are left out because their point is the middle of a range, not a summit.
Elevation is GeoNames' own when it has one, else its DEM value at the point.

Output rows: geonameid, name, lat, lon, elev_m (empty when unknown), sorted by
id, gzip with a fixed mtime so a rebuild from the same input is byte-identical.
"""

from __future__ import annotations

import gzip
import io
import sys
import zipfile
from pathlib import Path

SUMMIT_CODES = {"MT", "PK", "PKS", "HLL", "HLLS", "VLC"}
OUT = Path(__file__).resolve().parent.parent / "src" / "sda" / "data" / "ca_peaks.tsv.gz"
HEADER = (
    "# California summits from GeoNames (https://www.geonames.org, CC BY 4.0), "
    "feature codes " + ",".join(sorted(SUMMIT_CODES)) + ".\n"
    "# gid\tname\tlat\tlon\telev_m\n"
)


def _elev(elevation: str, dem: str) -> str:
    for value in (elevation, dem):
        value = value.strip()
        if value and value != "-9999":
            return str(round(float(value)))
    return ""


def build(zip_path: Path) -> list[str]:
    rows: dict[int, str] = {}
    with zipfile.ZipFile(zip_path) as zf, zf.open("US.txt") as fh:
        for line in io.TextIOWrapper(fh, encoding="utf-8"):
            p = line.rstrip("\n").split("\t")
            if len(p) < 17 or p[10] != "CA" or p[6] != "T" or p[7] not in SUMMIT_CODES:
                continue
            name = p[1].replace("\t", " ").strip()
            if not name:
                continue
            gid = int(p[0])
            lat, lon = float(p[4]), float(p[5])
            rows[gid] = f"{gid}\t{name}\t{lat:.5f}\t{lon:.5f}\t{_elev(p[15], p[16])}"
    return [rows[k] for k in sorted(rows)]


def main(argv: list[str]) -> int:
    if len(argv) != 2:
        print(__doc__, file=sys.stderr)
        return 2
    rows = build(Path(argv[1]))
    text = HEADER + "\n".join(rows) + "\n"
    with OUT.open("wb") as raw, gzip.GzipFile(fileobj=raw, mode="wb", mtime=0) as gz:
        gz.write(text.encode("utf-8"))
    print(f"{len(rows)} summits -> {OUT} ({OUT.stat().st_size // 1024} KB)")
    return 0


if __name__ == "__main__":
    raise SystemExit(main(sys.argv))
