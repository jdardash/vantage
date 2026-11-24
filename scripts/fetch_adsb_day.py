"""Fetch one aircraft's track for one past day from adsb.lol's free daily history dumps.

Where it comes from: adsb.lol publishes every day's full readsb trace history as
GitHub release assets, ``github.com/adsblol/globe_history_<year>``, tag
``v<YYYY.MM.DD>-planes-readsb-prod-0``, licensed ODbL 1.0. The day is a tar,
split into parts of 2 GB (``.tar.aa``, ``.tar.ab``). Nothing here touches the
adsb.lol API or its servers: no ``api.adsb.lol`` budget is used, and
``globe.adsb.lol`` and ``adsb.lol/data/traces`` are never read.

One aircraft, one day, per run, and only when asked. The tar is streamed and read
member by member until ``traces/<xx>/trace_full_<hex>.json`` is found; then the
download stops. In the worst case (the member near the end) the whole day, about
3.5 GB, is read once; nothing is written to disk but the track.

Privacy: an aircraft whose trace carries the PIA or LADD flag (dbFlags 4 or 8) is
refused and nothing is kept.

Usage::

    python scripts/fetch_adsb_day.py --date 2026-11-23 --hex 4ca7b4
    python scripts/fetch_adsb_day.py --date 2026-11-23 --hex 4ca7b4 --import
    python scripts/fetch_adsb_day.py --date 2026-11-23 --hex 4ca7b4 --out track.json

``--import`` writes the fixes into the track archive (SDA_TRACK_DIR must be set),
downsampled to one a minute like live rows; ``--out`` writes them as JSON.
"""

from __future__ import annotations

import argparse
import gzip
import json
import os
import re
import sys
import tarfile
from collections.abc import Iterable, Iterator
from datetime import UTC, date, datetime
from pathlib import Path
from typing import Any

SOURCE = "adsb.lol daily history on GitHub (github.com/adsblol/globe_history_<year>), ODbL 1.0"
REPO = "adsblol/globe_history_{year}"
RELEASE_API = "https://api.github.com/repos/{repo}/releases/tags/{tag}"
TAG = "v{d:%Y.%m.%d}-planes-readsb-prod-0"
USER_AGENT = "vantage/0.2 (one-day adsb.lol history fetch)"
FT_TO_M = 0.3048
_HEX_RE = re.compile(r"^[0-9a-f]{6}$")


class CountingReader:
    """A file-like ``read`` over an iterator of byte chunks, counting bytes taken."""

    def __init__(self, chunks: Iterable[bytes]) -> None:
        self._it: Iterator[bytes] = iter(chunks)
        self._buf = bytearray()
        self.bytes_read = 0

    def read(self, n: int = -1) -> bytes:
        while n < 0 or len(self._buf) < n:
            try:
                chunk = next(self._it)
            except StopIteration:
                break
            self.bytes_read += len(chunk)
            self._buf.extend(chunk)
        if n < 0:
            out = bytes(self._buf)
            self._buf.clear()
        else:
            out = bytes(self._buf[:n])
            del self._buf[:n]
        return out


def member_name(hex_id: str) -> str:
    return f"trace_full_{hex_id}.json"


def find_member(chunks: Iterable[bytes], hex_id: str) -> tuple[bytes | None, int]:
    """Read a tar stream until the aircraft's trace member; (its bytes or None, bytes read).

    Streaming mode (``r|``): members are visited in order and the stream is never
    rewound, so reading stops right after the wanted member.
    """
    reader = CountingReader(chunks)
    want = member_name(hex_id)
    with tarfile.open(fileobj=reader, mode="r|") as tf:  # type: ignore[call-overload]
        for member in tf:
            if member.isfile() and member.name.rsplit("/", 1)[-1] == want:
                f = tf.extractfile(member)
                return (f.read() if f is not None else None), reader.bytes_read
    return None, reader.bytes_read


def parse_trace(raw: bytes, hex_id: str) -> dict[str, Any]:
    """A readsb ``trace_full`` file (gzip or plain JSON) as fixes for the archive.

    Each trace point is ``[dt, lat, lon, alt_ft or "ground", gs_kt, track, flags,
    vrate, ...]`` with ``dt`` seconds after the file's ``timestamp``.
    """
    if raw[:2] == b"\x1f\x8b":
        raw = gzip.decompress(raw)
    doc = json.loads(raw)
    flags = doc.get("dbFlags") or 0
    private = isinstance(flags, int) and bool(flags & 12)
    base = float(doc.get("timestamp") or 0.0)
    fixes: list[dict[str, Any]] = []
    if not private:
        for p in doc.get("trace") or []:
            if not isinstance(p, list) or len(p) < 6:
                continue
            dt, lat, lon, alt = p[0], p[1], p[2], p[3]
            if not all(isinstance(v, (int, float)) for v in (dt, lat, lon)):
                continue
            ground = alt == "ground"
            alt_m = 0.0 if ground else (alt * FT_TO_M if isinstance(alt, (int, float)) else None)
            fixes.append({
                "hex": hex_id, "t": base + float(dt), "lat": float(lat), "lon": float(lon),
                "alt_m": alt_m, "spd": p[4] if isinstance(p[4], (int, float)) else None,
                "hdg": p[5] if isinstance(p[5], (int, float)) else None, "ground": ground,
            })
    return {"hex": hex_id, "private": private, "type": doc.get("t") or "",
            "fixes": fixes, "source": SOURCE}


def release_assets(day: date) -> list[str]:
    """Download URLs of the day's tar parts, in order."""
    import httpx

    repo = REPO.format(year=day.year)
    url = RELEASE_API.format(repo=repo, tag=TAG.format(d=day))
    headers = {"User-Agent": USER_AGENT, "Accept": "application/vnd.github+json"}
    token = os.environ.get("GITHUB_TOKEN", "").strip()
    if token:
        headers["Authorization"] = f"Bearer {token}"
    resp = httpx.get(url, headers=headers, timeout=30.0)
    if resp.status_code == 404:
        raise SystemExit(f"No adsb.lol history release for {day.isoformat()} ({url}). "
                         "Days appear about a day later.")
    resp.raise_for_status()
    assets = sorted(resp.json().get("assets") or [], key=lambda a: a.get("name", ""))
    urls = [a["browser_download_url"] for a in assets if ".tar" in a.get("name", "")]
    if not urls:
        raise SystemExit(f"The release for {day.isoformat()} has no tar parts.")
    return urls


def stream_parts(urls: list[str]) -> Iterator[bytes]:
    """The parts as one byte stream. Closing the generator closes the open download."""
    import httpx

    with httpx.Client(follow_redirects=True, timeout=60.0,
                      headers={"User-Agent": USER_AGENT}) as client:
        for url in urls:
            with client.stream("GET", url) as resp:
                resp.raise_for_status()
                yield from resp.iter_bytes(1 << 20)


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    ap.add_argument("--date", required=True, help="UTC day, YYYY-MM-DD (2023 or later)")
    ap.add_argument("--hex", required=True, help="ICAO 24-bit address, 6 hex digits")
    ap.add_argument("--import", dest="do_import", action="store_true",
                    help="write the fixes into the track archive (needs SDA_TRACK_DIR)")
    ap.add_argument("--out", type=Path, help="write the fixes to this JSON file")
    args = ap.parse_args(argv)

    hex_id = args.hex.strip().lower()
    if not _HEX_RE.match(hex_id):
        print("--hex must be a 6-digit ICAO address (non-ICAO ~ addresses are not kept).")
        return 2
    day = datetime.strptime(args.date, "%Y-%m-%d").replace(tzinfo=UTC).date()
    if day.year < 2023:
        print("adsb.lol's public history starts in 2023; earlier days are not free.")
        return 2
    if args.do_import and not os.environ.get("SDA_TRACK_DIR", "").strip():
        print("--import needs SDA_TRACK_DIR set to the archive folder.")
        return 2

    print(f"Source: {SOURCE}")
    urls = release_assets(day)
    print(f"Streaming {len(urls)} part(s) until trace_full_{hex_id}.json is found ...")
    parts = stream_parts(urls)
    try:
        raw, read = find_member(parts, hex_id)
    finally:
        parts.close()
    print(f"Read {read / 1e6:.1f} MB.")
    if raw is None:
        print(f"{hex_id} has no trace on {day.isoformat()}.")
        return 1
    doc = parse_trace(raw, hex_id)
    if doc["private"]:
        print("This aircraft's owner asked for it not to be tracked (PIA or LADD); "
              "nothing was kept.")
        return 3
    print(f"{len(doc['fixes'])} fixes.")
    if args.out:
        args.out.write_text(json.dumps(doc, separators=(",", ":")), encoding="utf-8")
        print(f"Wrote {args.out}")
    if args.do_import:
        sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "src"))
        from sda import trackstore

        s = trackstore.store()
        assert s is not None
        n = s.import_rows("ac", doc["fixes"])
        s.flush()
        print(f"Imported {n} fixes into the archive (one a minute).")
        if (datetime.now(UTC).date() - day).days > s.ac_days:
            print(f"Note: the day is older than SDA_TRACK_DAYS ({s.ac_days:g}); the next "
                  "prune will drop it.")
        trackstore.reset()
    return 0


if __name__ == "__main__":
    sys.exit(main())
