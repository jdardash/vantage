"""Build the sky view's bundled data: sky.json, sky8.json and dso.json.

The stars come from d3-celestial (Olaf Frohn, BSD-3-Clause), data/ at a pinned
commit: stars.6.json (Hipparcos stars to magnitude 6), starnames.json,
constellations.json and constellations.lines.json make sky.json; stars.8.json
(Hipparcos and Tycho stars to magnitude 8) makes sky8.json, the stars between
magnitude 5.5 and 8 that the sky view loads only when zoomed in. Coordinates are
J2000 right ascension and declination in degrees; d3-celestial stores right
ascension as a longitude in -180..180, which this script turns back into 0..360.

The deep-sky objects come from OpenNGC (Mattia Verga, CC BY-SA 4.0),
database_files/NGC.csv and addendum.csv at a pinned commit: all 110 Messier
objects, every NGC and IC object brighter than magnitude 10, and named objects
to magnitude 12. dso.json is an adapted OpenNGC extract and stays under
CC BY-SA 4.0 (its own "license" field says so).

    python scripts/build_sky_data.py --src D3_DATA_DIR [--ngc OPENNGC_DATABASE_FILES_DIR]

writes src/sda/templates/static/data/sky.json, sky8.json (when stars.8.json is in
--src) and dso.json (when --ngc is given). Output is deterministic (sorted,
rounded), so a rebuild from the same commits changes nothing.
"""

from __future__ import annotations

import argparse
import csv
import json
import math
import sys
from pathlib import Path

D3_CELESTIAL_REPO = "ofrohn/d3-celestial"
D3_CELESTIAL_COMMIT = "7e720a3de062059d4c5400a379146a601d9010e0"
MAX_STAR_MAG = 5.5
MAX_NAMED_MAG = 3.0
MAX_FAINT_MAG = 8.0
OPENNGC_REPO = "mattiaverga/OpenNGC"
OPENNGC_COMMIT = "be3cd6c5498806a2fbb2f7e0452ef802dbb02be0"
DSO_MAX_MAG = 10.0
DSO_NAMED_MAX_MAG = 12.0
# OpenNGC types left out unless the object is a Messier one: duplicates, objects
# that do not exist, single stars, novae, asterisks of uncertain kind, doubles.
DSO_SKIP_TYPES = {"Dup", "NonEx", "*", "Nova", "Other", "**"}
OUT = (
    Path(__file__).resolve().parent.parent
    / "src" / "sda" / "templates" / "static" / "data" / "sky.json"
)


def _ra(lon: float) -> float:
    return round(lon % 360.0, 3)


def _num(value: object) -> float | None:
    try:
        out = float(value)  # type: ignore[arg-type]
    except (TypeError, ValueError):
        return None
    return out if math.isfinite(out) else None


def build(src: Path) -> dict:
    stars_fc = json.loads((src / "stars.6.json").read_text(encoding="utf-8"))
    names = json.loads((src / "starnames.json").read_text(encoding="utf-8"))
    cons = json.loads((src / "constellations.json").read_text(encoding="utf-8"))
    lines_fc = json.loads((src / "constellations.lines.json").read_text(encoding="utf-8"))

    stars: list[list[float]] = []
    named: list[list[object]] = []
    for feat in stars_fc["features"]:
        mag = _num(feat["properties"].get("mag"))
        lon, lat = feat["geometry"]["coordinates"][:2]
        if mag is None or mag > MAX_STAR_MAG:
            continue
        bv = _num(feat["properties"].get("bv"))
        ra, dec = _ra(lon), round(float(lat), 3)
        stars.append([ra, dec, round(mag, 2), round(bv if bv is not None else 0.6, 2)])
        entry = names.get(str(feat["id"]))
        if entry and entry.get("name") and mag <= MAX_NAMED_MAG:
            named.append([ra, dec, round(mag, 2), str(entry["name"])])
    stars.sort(key=lambda s: (s[2], s[0], s[1]))
    named.sort(key=lambda s: (s[2], s[3]))

    lines: list[list[float]] = []
    for feat in lines_fc["features"]:
        for strip in feat["geometry"]["coordinates"]:
            flat: list[float] = []
            for lon, lat in strip:
                flat += [_ra(lon), round(float(lat), 3)]
            if len(flat) >= 4:
                lines.append(flat)

    labels: list[list[object]] = []
    for feat in cons["features"]:
        props = feat["properties"]
        lon, lat = feat["geometry"]["coordinates"][:2]
        rank = int(_num(props.get("rank")) or 3)
        labels.append([_ra(lon), round(float(lat), 3), str(props["name"]), rank])
    labels.sort(key=lambda c: (c[3], c[2]))

    return {
        "source": f"https://github.com/{D3_CELESTIAL_REPO}/tree/{D3_CELESTIAL_COMMIT}/data",
        "license": "BSD-3-Clause, Copyright (c) 2015, Olaf Frohn (d3-celestial)",
        "frame": "J2000 equatorial, degrees: [ra, dec, ...]",
        "stars_fields": ["ra", "dec", "mag", "bv"],
        "stars": stars,
        "named_fields": ["ra", "dec", "mag", "name"],
        "named": named,
        "lines": lines,
        "constellations_fields": ["ra", "dec", "name", "rank"],
        "constellations": labels,
    }


def build_faint(src: Path) -> dict:
    """sky8.json: stars fainter than sky.json's 5.5 down to magnitude 8, packed.

    Flat integer list [ra*100, dec*100, mag*10, bv*10, ...]: 0.01 deg is about one
    pixel at the sky view's narrowest field, and B-V only picks a colour bin.
    """
    stars_fc = json.loads((src / "stars.8.json").read_text(encoding="utf-8"))
    rows: list[tuple[int, int, int, int]] = []
    for feat in stars_fc["features"]:
        mag = _num(feat["properties"].get("mag"))
        if mag is None or mag <= MAX_STAR_MAG or mag > MAX_FAINT_MAG:
            continue
        lon, lat = feat["geometry"]["coordinates"][:2]
        bv = _num(feat["properties"].get("bv"))
        rows.append((round((lon % 360.0) * 100) % 36000, round(float(lat) * 100),
                     round(mag * 10), round((bv if bv is not None else 0.6) * 10)))
    rows.sort(key=lambda s: (s[2], s[0], s[1]))
    flat: list[int] = []
    for r in rows:
        flat.extend(r)
    return {
        "source": f"https://github.com/{D3_CELESTIAL_REPO}/tree/{D3_CELESTIAL_COMMIT}/data/stars.8.json",
        "license": "BSD-3-Clause, Copyright (c) 2015, Olaf Frohn (d3-celestial); "
                   "positions from the Hipparcos and Tycho catalogues (ESA)",
        "frame": "J2000 equatorial",
        "fields": ["ra", "dec", "mag", "bv"],
        "scale": [100, 100, 10, 10],
        "mag_range": [MAX_STAR_MAG, MAX_FAINT_MAG],
        "count": len(rows),
        "stars": flat,
    }


def _sexagesimal(text: str, hours: bool) -> float | None:
    text = (text or "").strip()
    if not text:
        return None
    sign = -1.0 if text.startswith("-") else 1.0
    parts = text.lstrip("+-").split(":")
    try:
        d, m, s = (float(x) for x in (parts + ["0", "0"])[:3])
    except ValueError:
        return None
    value = sign * (d + m / 60.0 + s / 3600.0)
    return value * 15.0 if hours else value


def _dso_id(name: str) -> str:
    """OpenNGC's padded names to the usual form: NGC0224 -> NGC 224, IC0434 -> IC 434."""
    for prefix in ("NGC", "IC"):
        if name.startswith(prefix) and name[len(prefix):len(prefix) + 4].isdigit():
            rest = name[len(prefix):]
            digits = rest[:4].lstrip("0") or "0"
            return f"{prefix} {digits}{rest[4:]}"
    return name


def _dso_mag(row: dict[str, str]) -> float | None:
    for key in ("V-Mag", "B-Mag"):
        value = _num(row.get(key) or None)
        if value is not None:
            return value
    return None


def build_dso(ngc_dir: Path) -> dict:
    """dso.json: Messier, bright NGC and IC, and named deep-sky objects from OpenNGC."""
    rows: list[dict[str, str]] = []
    for name in ("NGC.csv", "addendum.csv"):
        with (ngc_dir / name).open(encoding="utf-8", newline="") as fh:
            rows.extend(csv.DictReader(fh, delimiter=";"))
    out: list[list[object]] = []
    seen_m: set[int] = set()
    for row in rows:
        kind = row["Type"]
        messier = int(row["M"]) if (row.get("M") or "").strip().isdigit() else 0
        name = row["Name"]
        if name == "NGC5866":
            # OpenNGC files M102 as a duplicate observation of M101; most atlases
            # and planetarium apps take M102 to be NGC 5866, and so does this one.
            messier = 102
        if kind == "Dup":
            continue
        mag = _dso_mag(row)
        common = (row.get("Common names") or "").split(",")[0].strip()
        keep = bool(messier) or (
            kind not in DSO_SKIP_TYPES and mag is not None and (
                mag <= DSO_MAX_MAG or (common and mag <= DSO_NAMED_MAX_MAG)))
        if not keep and common and kind not in DSO_SKIP_TYPES and mag is None:
            keep = True
        if not keep:
            continue
        ra = _sexagesimal(row["RA"], hours=True)
        dec = _sexagesimal(row["Dec"], hours=False)
        if ra is None or dec is None:
            continue
        if messier:
            seen_m.add(messier)

        def r2(v: float | None) -> float | None:
            return None if v is None else round(v, 2)

        out.append([round(ra % 360.0, 4), round(dec, 4), kind, r2(mag),
                    r2(_num(row.get("MajAx") or None)), r2(_num(row.get("MinAx") or None)),
                    _num(row.get("PosAng") or None), _dso_id(name), messier, common,
                    row.get("Const") or ""])
    missing = sorted(set(range(1, 111)) - seen_m)
    if missing:
        raise SystemExit(f"OpenNGC extract is missing Messier objects {missing}")
    out.sort(key=lambda o: (0 if o[8] else 1, o[8] or 0, str(o[7])))
    return {
        "source": f"https://github.com/{OPENNGC_REPO}/tree/{OPENNGC_COMMIT}/database_files",
        "license": "CC BY-SA 4.0, OpenNGC by Mattia Verga; this extract is adapted "
                   "(selected rows and fields) and shared under the same licence",
        "frame": "J2000 equatorial, degrees",
        "fields": ["ra", "dec", "type", "mag", "maj_arcmin", "min_arcmin", "pa_deg",
                   "id", "messier", "name", "const"],
        "selection": f"all 110 Messier objects; NGC, IC and other objects to magnitude "
                     f"{DSO_MAX_MAG:g}; named objects to magnitude {DSO_NAMED_MAX_MAG:g}. "
                     "M102 is taken to be NGC 5866.",
        "objects": out,
    }


def _write(path: Path, data: dict) -> int:
    path.parent.mkdir(parents=True, exist_ok=True)
    text = json.dumps(data, separators=(",", ":"), ensure_ascii=True)
    path.write_text(text + "\n", encoding="utf-8")
    return len(text)


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    ap.add_argument("--src", type=Path, required=True,
                    help="Folder holding the four d3-celestial data files")
    ap.add_argument("--ngc", type=Path, default=None,
                    help="OpenNGC database_files folder (NGC.csv, addendum.csv) for dso.json")
    ap.add_argument("--out", type=Path, default=OUT,
                    help="sky.json path; sky8.json and dso.json go beside it")
    args = ap.parse_args(argv)
    data = build(args.src)
    size = _write(args.out, data)
    print(f"{len(data['stars'])} stars, {len(data['named'])} named, "
          f"{len(data['lines'])} line strips, {len(data['constellations'])} constellations "
          f"-> {args.out} ({size // 1024} KB)")
    if (args.src / "stars.8.json").exists():
        faint = build_faint(args.src)
        out8 = args.out.with_name("sky8.json")
        size = _write(out8, faint)
        print(f"{faint['count']} stars from mag {MAX_STAR_MAG} to {MAX_FAINT_MAG} "
              f"-> {out8} ({size // 1024} KB)")
    if args.ngc is not None:
        dso = build_dso(args.ngc)
        out_dso = args.out.with_name("dso.json")
        size = _write(out_dso, dso)
        print(f"{len(dso['objects'])} deep-sky objects -> {out_dso} ({size // 1024} KB)")
    return 0


if __name__ == "__main__":
    sys.exit(main())
