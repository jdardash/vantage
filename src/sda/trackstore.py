"""Local track archive for aircraft and ships, and hourly GPS interference snapshots.

What Flightradar24, FlightAware, MarineTraffic and VesselFinder sell as "history
and playback", built from what this process already receives:

* every OpenSky state the flights route fetches while the Aircraft layer polls,
  and every adsb.lol record the aviation feeds parse (military, emergencies,
  view samples);
* every AISStream position over the shared socket while the AIS layer is on;
* one GPS interference snapshot per hour while the interference layer is on.

The archive is opt-in: nothing is written unless ``SDA_TRACK_DIR`` is set. It is
one SQLite file in WAL mode, ``SDA_TRACK_DIR/tracks.sqlite``, held to a size by
three bounds, all reported on ``/health`` and ``/doctor``:

* retention by age: ``SDA_TRACK_DAYS`` for aircraft and GPS hours (default 30),
  ``SDA_TRACK_SHIP_DAYS`` for ships (default 7);
* downsampling: at most one row per object per 60 s, or per 300 s for a ship
  making under 0.5 kn;
* a size cap, ``SDA_TRACK_MAX_MB`` (default 4096): past it the oldest rows go
  first, whatever their kind.

Measured 2026-11-23 on this schema: about 69 bytes a row on disk. A whole day
of the global OpenSky feed (about 10,000 aircraft with positions, one row a
minute) is about 14 million rows, roughly 1 GB, and only accrues while the page
polls; so the age limits are the ceiling for a few hours a day of use and the
size cap is the ceiling for a server left running.

Person tracking stays out. An aircraft flagged PIA or LADD (``aviation.is_private``,
dbFlags 4 or 8) is never written; neither is a non-ICAO address (``~`` hexes,
TIS-B). When this process learns that an address is private, from adsb.lol or
from the PIA and LADD list imported by ``python -m sda.trackstore
import-private``, every row already held for it is deleted. No callsign,
registration or name is ever stored: rows are an address, a time and a fix.

Each fix keeps the feed it came from (``src``: ``opensky``, ``adsb.lol`` or
``aisstream``; empty for rows written before the column existed), so an export
can leave out a source whose terms forbid passing its data on (``sda.exporter``).

Units: ``t`` unix seconds (UTC), ``lat``/``lon`` geodetic degrees (stored as
1e-5 degree integers), ``alt_m`` metres, ``spd`` knots over ground, ``hdg``
degrees true. ``ground`` is 1 for an aircraft on the ground and for a ship at
anchor or moored.
"""

from __future__ import annotations

import argparse
import atexit
import contextlib
import gzip
import io
import json
import math
import os
import sqlite3
import sys
import threading
import time
from collections.abc import Iterable, Iterator, Mapping
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

DIR_ENV = "SDA_TRACK_DIR"
DAYS_ENV = "SDA_TRACK_DAYS"
SHIP_DAYS_ENV = "SDA_TRACK_SHIP_DAYS"
MAX_MB_ENV = "SDA_TRACK_MAX_MB"
DB_NAME = "tracks.sqlite"

KINDS = ("ac", "ship")
DEFAULT_AC_DAYS = 30.0
DEFAULT_SHIP_DAYS = 7.0
DEFAULT_MAX_MB = 4096.0

AC_STEP_S = 60
SHIP_STEP_S = 60
SHIP_SLOW_STEP_S = 300
SHIP_SLOW_KN = 0.5
#: A snapshot shows an object only when its last fix is at most this old.
SNAPSHOT_WINDOW_S = 120
SNAPSHOT_LIMIT = 30000
TRACK_LIMIT = 20000

#: Buffered rows are written once this many wait or the oldest is this old.
FLUSH_ROWS = 5000
FLUSH_S = 20.0
#: Past this many buffered rows a record call writes them itself (backpressure).
MAX_BUFFER = 200000
PRUNE_EVERY_S = 3600.0
#: Past the cap, delete down to this share of it, so the next row does not
#: trigger another delete straight away.
CAP_TARGET = 0.9
#: A downsample memory entry older than this is forgotten (the database is
#: asked again if the object comes back).
LAST_FORGET_S = 3600.0
#: Feed names kept per fix in ``pos.src``.
SRC_OPENSKY = "opensky"
SRC_ADSBLOL = "adsb.lol"
SRC_AIS = "aisstream"
#: One GPS snapshot row per hour, refreshed at most this often inside the hour.
GPS_REFRESH_S = 900.0

M_S_TO_KT = 1.0 / 0.514444
SOG_NOT_AVAILABLE = 102.3
#: AIS navigational status 1 at anchor, 5 moored.
SHIP_STOPPED_STATUS = (1, 5)

PRIVATE_LIST_URL = "https://github.com/wiedehopf/tar1090-db/raw/csv/aircraft.csv.gz"
PRIVATE_LIST_SOURCE = "tar1090-db aircraft flags (PIA and LADD), github.com/wiedehopf/tar1090-db"

LIMIT_NOTE = (
    "The archive covers the hours this app was running with the layer on, plus any "
    "day fetched from the adsb.lol daily dumps. Global satellite-AIS history, and "
    "anything before 2023, is not free."
)
OFF_NOTE = (
    "The track archive is off. Set SDA_TRACK_DIR to a folder and Vantage records "
    "aircraft and ship tracks while it runs."
)
PRIVATE_NOTE = "This aircraft's owner asked for it not to be tracked, so no track is kept."

SCHEMA = (
    # WITHOUT ROWID with the key leading on (kind, id, t): one B-tree holds the
    # rows, so a track read is a range scan. The plan's R*Tree on (t, lat, lon)
    # doubled the file (143 against 69 bytes a row, measured 2026-11-23) and a
    # snapshot only ever scans 120 s of rows, which the (kind, t) index serves.
    "CREATE TABLE IF NOT EXISTS pos ("
    " kind TEXT NOT NULL, id TEXT NOT NULL, t INTEGER NOT NULL,"
    " lat_e5 INTEGER NOT NULL, lon_e5 INTEGER NOT NULL, alt_m INTEGER,"
    " spd REAL, hdg REAL, ground INTEGER NOT NULL DEFAULT 0,"
    " PRIMARY KEY (kind, id, t)) WITHOUT ROWID",
    "CREATE INDEX IF NOT EXISTS pos_kind_t ON pos(kind, t)",
    "CREATE TABLE IF NOT EXISTS gps (hour INTEGER PRIMARY KEY, t INTEGER NOT NULL,"
    " body TEXT NOT NULL)",
    "CREATE TABLE IF NOT EXISTS private (hex TEXT PRIMARY KEY, src TEXT NOT NULL)"
    " WITHOUT ROWID",
    "CREATE TABLE IF NOT EXISTS meta (k TEXT PRIMARY KEY, v TEXT NOT NULL)",
)


# ---------------------------------------------------------------------------
# Small helpers
# ---------------------------------------------------------------------------


def _num(value: object) -> float | None:
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        return None
    f = float(value)
    return f if math.isfinite(f) else None


def _env_float(name: str, default: float, low: float) -> float:
    raw = os.environ.get(name, "").strip()
    if not raw:
        return default
    try:
        val = float(raw)
    except ValueError:
        return default
    return val if math.isfinite(val) and val >= low else default


def normalize_hex(value: object) -> str | None:
    """A lower-case 24-bit ICAO address, or None (non-ICAO ``~`` hexes included)."""
    if not isinstance(value, str):
        return None
    text = value.strip().lower()
    if len(text) != 6 or any(c not in "0123456789abcdef" for c in text):
        return None
    return text


def _iso(t: float | None) -> str | None:
    if t is None:
        return None
    return datetime.fromtimestamp(t, tz=UTC).strftime("%Y-%m-%dT%H:%M:%SZ")


def lon_ranges(west: float, east: float) -> list[tuple[float, float]]:
    """Longitude ranges for a box; a box with west > east crosses the antimeridian."""
    if west <= east:
        return [(west, east)]
    return [(west, 180.0), (-180.0, east)]


def ship_step(sog_kn: float | None) -> int:
    """Seconds between kept rows for a ship at this speed."""
    if sog_kn is not None and sog_kn < SHIP_SLOW_KN:
        return SHIP_SLOW_STEP_S
    return SHIP_STEP_S


# ---------------------------------------------------------------------------
# Record normalisation
# ---------------------------------------------------------------------------


def from_opensky(states: Iterable[Any], fallback_t: float | None = None) -> list[dict[str, Any]]:
    """OpenSky state vectors as aircraft records for ``record_aircraft``.

    Fields used: 0 icao24, 3 time_position, 4 last_contact, 5 lon, 6 lat,
    7 baro altitude (m), 8 on_ground, 9 velocity (m/s), 10 true track, 13 geometric
    altitude (m). The fix time is time_position, else last_contact.
    """
    out: list[dict[str, Any]] = []
    for s in states or []:
        if not isinstance(s, (list, tuple)) or len(s) < 11:
            continue
        t = _num(s[3]) or _num(s[4]) or fallback_t
        lat, lon = _num(s[6]), _num(s[5])
        if t is None or lat is None or lon is None:
            continue
        on_ground = bool(s[8])
        alt = 0.0 if on_ground else (_num(s[7]) if _num(s[7]) is not None else
                                     (_num(s[13]) if len(s) > 13 else None))
        vel = _num(s[9])
        out.append({
            "hex": s[0], "t": t, "lat": lat, "lon": lon, "alt_m": alt,
            "spd": vel * M_S_TO_KT if vel is not None else None,
            "hdg": _num(s[10]), "ground": on_ground, "src": SRC_OPENSKY,
        })
    return out


Row = tuple[str, int, float, float, Any, Any, Any, int]


def _aircraft_row(rec: Mapping[str, Any]) -> Row | None:
    hex_id = normalize_hex(rec.get("hex", rec.get("icao24")))
    if hex_id is None:
        return None
    t = _num(rec.get("t", rec.get("seen_at")))
    lat, lon = _num(rec.get("lat")), _num(rec.get("lon"))
    if t is None or lat is None or lon is None or abs(lat) > 90 or abs(lon) > 180:
        return None
    alt = _num(rec.get("alt_m"))
    spd = _num(rec.get("spd", rec.get("gs_kt")))
    hdg = _num(rec.get("hdg", rec.get("track")))
    ground = bool(rec.get("ground", rec.get("on_ground")))
    return (hex_id, int(t), lat, lon,
            None if alt is None else int(round(alt)),
            None if spd is None else float(round(spd)),
            None if hdg is None else float(round(hdg) % 360),
            1 if ground else 0)


def _ship_row(rec: Mapping[str, Any]) -> Row | None:
    mmsi = str(rec.get("mmsi") or "").strip()
    if not mmsi.isdigit() or len(mmsi) > 9:
        return None
    t = _num(rec.get("t"))
    lat, lon = _num(rec.get("lat")), _num(rec.get("lon"))
    if t is None or lat is None or lon is None or abs(lat) > 90 or abs(lon) > 180:
        return None
    sog = _num(rec.get("sog_kn", rec.get("spd")))
    if sog is not None and (sog < 0 or sog >= SOG_NOT_AVAILABLE):
        sog = None
    hdg = _num(rec.get("hdg"))
    if hdg is None or hdg >= 360:  # 511 is "not available"
        hdg = _num(rec.get("cog"))
        if hdg is not None and hdg >= 360:
            hdg = None
    status = rec.get("nav_status")
    stopped = isinstance(status, int) and status in SHIP_STOPPED_STATUS
    return (mmsi, int(t), lat, lon, None,
            None if sog is None else round(sog, 1),
            None if hdg is None else float(round(hdg)),
            1 if stopped else 0)


# ---------------------------------------------------------------------------
# The store
# ---------------------------------------------------------------------------


class TrackStore:
    """One archive file.

    Two locks. ``_buf`` guards the write buffer, the downsample memory and the
    private set; the record calls take only this one, so the AIS reader on the
    event loop never waits on the disk. ``_dbl`` guards the connection. A flush
    holds ``_dbl`` from the moment it takes the buffer until the rows are
    written, so a privacy purge always runs after any write of the same address.
    With ``background`` a daemon thread flushes every few seconds.
    """

    def __init__(self, path: Path, ac_days: float = DEFAULT_AC_DAYS,
                 ship_days: float = DEFAULT_SHIP_DAYS,
                 max_bytes: float = DEFAULT_MAX_MB * 1024 * 1024,
                 background: bool = False) -> None:
        self.path = Path(path)
        self.ac_days = ac_days
        self.ship_days = ship_days
        self.max_bytes = max_bytes
        self.path.parent.mkdir(parents=True, exist_ok=True)
        self._buf = threading.Lock()
        self._dbl = threading.RLock()
        self._db = sqlite3.connect(str(self.path), check_same_thread=False,
                                   isolation_level=None, timeout=10.0)
        # auto_vacuum must be chosen before the first table exists; it lets a
        # prune hand freed pages back to the disk.
        self._db.execute("PRAGMA auto_vacuum=INCREMENTAL")
        self._db.execute("PRAGMA journal_mode=WAL")
        self._db.execute("PRAGMA synchronous=NORMAL")
        for stmt in SCHEMA:
            self._db.execute(stmt)
        # Added after the first release: an older file gains the column, its rows
        # keep NULL (feed not recorded).
        if "src" not in {r[1] for r in self._db.execute("PRAGMA table_info(pos)")}:
            self._db.execute("ALTER TABLE pos ADD COLUMN src TEXT")
        self._buffer: list[tuple[Any, ...]] = []
        self._buffer_since: float | None = None
        self._private: set[str] = {r[0] for r in self._db.execute("SELECT hex FROM private")}
        self._pending_private: list[tuple[str, str]] = []
        # Seed the downsample memory from the last hour, so a restart does not
        # write a second row inside the same minute.
        self._last: dict[tuple[str, str], int] = {}
        since = int(time.time() - LAST_FORGET_S)
        for kind in KINDS:
            for obj, t in self._db.execute(
                    "SELECT id, MAX(t) FROM pos WHERE kind=? AND t>=? GROUP BY id",
                    (kind, since)):
                self._last[(kind, obj)] = int(t)
        self._last_prune = 0.0
        self._last_gps: tuple[int, float] | None = None
        self.error = ""
        self.written = 0
        self.skipped_private = 0
        self._stop = threading.Event()
        self._thread: threading.Thread | None = None
        if background:
            self._thread = threading.Thread(target=self._writer, name="sda-trackstore",
                                            daemon=True)
            self._thread.start()

    def _writer(self) -> None:
        while not self._stop.wait(FLUSH_S / 4):
            with self._buf:
                due = bool(self._buffer or self._pending_private) and (
                    len(self._buffer) >= FLUSH_ROWS
                    or (self._buffer_since is not None
                        and time.monotonic() - self._buffer_since >= FLUSH_S))
            if due or time.time() - self._last_prune >= PRUNE_EVERY_S:
                self.flush(prune_due=True)

    # -- writing ------------------------------------------------------------

    def _accept(self, kind: str, row: tuple[Any, ...], step: int,
                src: str | None = None) -> bool:
        """Downsample, then buffer. Caller holds ``_buf``."""
        obj, t = row[0], row[1]
        last = self._last.get((kind, obj))
        if last is not None and t - last < step:
            return False
        self._last[(kind, obj)] = t
        self._buffer.append((kind, obj, t, int(round(row[2] * 1e5)), int(round(row[3] * 1e5)),
                             row[4], row[5], row[6], row[7], src))
        if self._buffer_since is None:
            self._buffer_since = time.monotonic()
        return True

    def record_aircraft(self, states: Iterable[Mapping[str, Any]],
                        src: str = SRC_ADSBLOL) -> int:
        """Buffer aircraft fixes; returns how many were kept after downsampling.

        ``src`` names the feed for records that carry no ``src`` of their own;
        ``from_opensky`` tags its records, and the adsb.lol feeds are the other caller.

        Skips PIA and LADD aircraft (``aviation.is_private`` on the record, a
        ``private`` flag, an address adsb.lol has flagged, or one on the imported
        list) and every non-ICAO address.
        """
        from sda import aviation

        known = aviation.state().store
        kept = 0
        with self._buf:
            for rec in states:
                if not isinstance(rec, Mapping):
                    continue
                row = _aircraft_row(rec)
                if row is None:
                    continue
                hex_id = row[0]
                flagged = known.get(hex_id)
                if (rec.get("private") or aviation.is_private(rec) or hex_id in self._private
                        or (flagged is not None and flagged.get("private"))):
                    self.skipped_private += 1
                    continue
                if self._accept("ac", row, AC_STEP_S, str(rec.get("src") or src)):
                    kept += 1
            backlog = len(self._buffer) >= MAX_BUFFER
        if backlog:
            self.flush()
        return kept

    def record_ships(self, reports: Iterable[Mapping[str, Any]], src: str = SRC_AIS) -> int:
        """Buffer AIS positions; returns how many were kept after downsampling."""
        kept = 0
        with self._buf:
            for rec in reports:
                if not isinstance(rec, Mapping):
                    continue
                row = _ship_row(rec)
                if row is None:
                    continue
                if self._accept("ship", row, ship_step(row[5]), src):
                    kept += 1
            backlog = len(self._buffer) >= MAX_BUFFER
        if backlog:
            self.flush()
        return kept

    def import_rows(self, kind: str, records: Iterable[Mapping[str, Any]],
                    src: str | None = None) -> int:
        """Buffer past fixes (a day fetched from the dumps), downsampled among themselves.

        Unlike the live record calls this does not compare with the newest stored
        row, so a past day can be added behind live data. Same privacy rules.
        """
        from sda import aviation

        to_row = _aircraft_row if kind == "ac" else _ship_row
        rows = sorted((r for r in (to_row(x) for x in records if isinstance(x, Mapping)
                                   and not (kind == "ac" and (x.get("private")
                                                              or aviation.is_private(x))))
                       if r is not None), key=lambda r: (r[0], r[1]))
        kept = 0
        prev: dict[str, int] = {}
        with self._buf:
            for row in rows:
                obj, t = row[0], row[1]
                if kind == "ac" and obj in self._private:
                    continue
                step = AC_STEP_S if kind == "ac" else ship_step(row[5])
                if obj in prev and t - prev[obj] < step:
                    continue
                prev[obj] = t
                self._buffer.append((kind, obj, t, int(round(row[2] * 1e5)),
                                     int(round(row[3] * 1e5)), row[4], row[5], row[6], row[7],
                                     src))
                kept += 1
            if kept and self._buffer_since is None:
                self._buffer_since = time.monotonic()
        return kept

    def flush(self, prune_due: bool = False) -> int:
        """Write the buffered rows. Never raises: a disk fault is kept in ``error``.

        Privacy purges queued by ``note_private`` run first, in the same
        transaction, and no row of a private address is written.
        """
        with self._dbl:
            with self._buf:
                rows, self._buffer, self._buffer_since = self._buffer, [], None
                purge, self._pending_private = self._pending_private, []
                private = frozenset(self._private)
            rows = [r for r in rows if not (r[0] == "ac" and r[1] in private)]
            written = 0
            if rows or purge:
                try:
                    self._db.execute("BEGIN")
                    if purge:
                        self._db.executemany("INSERT OR IGNORE INTO private VALUES (?, ?)",
                                             purge)
                        self._db.executemany("DELETE FROM pos WHERE kind='ac' AND id=?",
                                             [(h,) for h, _src in purge])
                    self._db.executemany(
                        "INSERT OR IGNORE INTO pos (kind, id, t, lat_e5, lon_e5, alt_m, spd,"
                        " hdg, ground, src) VALUES (?,?,?,?,?,?,?,?,?,?)", rows)
                    self._db.execute("COMMIT")
                    self.written += len(rows)
                    written = len(rows)
                    self.error = ""
                except sqlite3.Error as exc:
                    with contextlib.suppress(sqlite3.Error):
                        self._db.execute("ROLLBACK")
                    self.error = f"write failed: {exc}"
            now = time.time()
            if (prune_due and now - self._last_prune >= PRUNE_EVERY_S) or (
                    written and self.used_bytes() > self.max_bytes):
                self.prune(now)
            return written

    # -- privacy ------------------------------------------------------------

    def note_private(self, hex_id: object, src: str = "adsb.lol") -> bool:
        """Mark an address private: drop its buffered rows now, delete its stored rows
        on the next flush (a few seconds). Reads hide it from this call on.

        Only the buffer lock is taken, so the aviation feeds on the event loop
        never wait on the disk.
        """
        h = normalize_hex(hex_id)
        if h is None:
            return False
        with self._buf:
            if h in self._private:
                return False
            self._private.add(h)
            self._pending_private.append((h, src))
            self._buffer = [r for r in self._buffer if not (r[0] == "ac" and r[1] == h)]
            self._last.pop(("ac", h), None)
            if self._buffer_since is None:
                self._buffer_since = time.monotonic() - FLUSH_S
        return True

    def is_private_hex(self, hex_id: object) -> bool:
        h = normalize_hex(hex_id)
        return h is not None and h in self._private

    def private_count(self, src: str | None = None) -> int:
        if src is None:
            return len(self._private)
        with self._dbl:
            row = self._db.execute("SELECT COUNT(*) FROM private WHERE src=?", (src,)).fetchone()
        return int(row[0]) if row else 0

    def import_private(self, hexes: Iterable[str], src: str = "tar1090-db") -> int:
        """Add a list of private addresses and purge their rows. Returns how many were new."""
        wanted = {h for h in (normalize_hex(x) for x in hexes) if h}
        with self._buf:
            new = sorted(wanted - self._private)
            if not new:
                return 0
            self._private.update(new)
            fresh = set(new)
            self._buffer = [r for r in self._buffer if not (r[0] == "ac" and r[1] in fresh)]
            for h in new:
                self._last.pop(("ac", h), None)
        with self._dbl:
            self._db.execute("BEGIN")
            try:
                self._db.executemany("INSERT OR IGNORE INTO private VALUES (?, ?)",
                                     [(h, src) for h in new])
                self._db.executemany("DELETE FROM pos WHERE kind='ac' AND id=?",
                                     [(h,) for h in new])
                self._db.execute(
                    "INSERT OR REPLACE INTO meta VALUES ('private_imported', ?)",
                    (str(int(time.time())),))
                self._db.execute("COMMIT")
            except sqlite3.Error:
                self._db.execute("ROLLBACK")
                raise
        return len(new)

    # -- reading ------------------------------------------------------------

    def track(self, kind: str, obj: str, start: float, end: float,
              limit: int = TRACK_LIMIT, sources: bool = False) -> list[dict[str, Any]]:
        """One object's rows in [start, end], oldest first; with ``sources`` each
        row also carries ``src``, the feed it came from (None when not recorded)."""
        if kind not in KINDS:
            return []
        if kind == "ac" and self.is_private_hex(obj):
            return []
        with self._dbl:
            self.flush()
            rows = self._db.execute(
                "SELECT t, lat_e5, lon_e5, alt_m, spd, hdg, ground, src FROM pos "
                "WHERE kind=? AND id=? AND t>=? AND t<=? ORDER BY t LIMIT ?",
                (kind, str(obj).strip().lower(), int(math.floor(start)), int(math.ceil(end)),
                 int(limit))).fetchall()
        out = [{"t": r[0], "lat": r[1] / 1e5, "lon": r[2] / 1e5, "alt_m": r[3], "spd": r[4],
                "hdg": r[5], "ground": bool(r[6])} for r in rows]
        if sources:
            for d, r in zip(out, rows, strict=True):
                d["src"] = r[7]
        return out

    def snapshot(self, kind: str, t: float, south: float = -90.0, west: float = -180.0,
                 north: float = 90.0, east: float = 180.0,
                 limit: int = SNAPSHOT_LIMIT) -> list[dict[str, Any]]:
        """Each object's last row at or before ``t`` and at most SNAPSHOT_WINDOW_S old.

        The box filters the last fix, not any fix in the window, so an object that
        has just left the box is not drawn where it used to be.
        """
        if kind not in KINDS:
            return []
        ranges = lon_ranges(west, east)
        lon_sql = " OR ".join("(lon_e5 BETWEEN ? AND ?)" for _ in ranges)
        params: list[Any] = [kind, int(math.floor(t)) - SNAPSHOT_WINDOW_S, int(math.floor(t)),
                             int(math.floor(south * 1e5)), int(math.ceil(north * 1e5))]
        for lo, hi in ranges:
            params.extend([int(math.floor(lo * 1e5)), int(math.ceil(hi * 1e5))])
        params.append(int(limit))
        with self._dbl:
            self.flush()
            # SQLite takes the bare columns from the row holding MAX(t).
            rows = self._db.execute(
                "SELECT id, t, lat_e5, lon_e5, alt_m, spd, hdg, ground FROM ("
                " SELECT id, MAX(t) AS t, lat_e5, lon_e5, alt_m, spd, hdg, ground FROM pos"
                " WHERE kind=? AND t>=? AND t<=? GROUP BY id)"
                f" WHERE lat_e5 BETWEEN ? AND ? AND ({lon_sql}) LIMIT ?", params).fetchall()
        private = self._private if kind == "ac" else frozenset()
        return [{"id": r[0], "t": r[1], "lat": r[2] / 1e5, "lon": r[3] / 1e5, "alt_m": r[4],
                 "spd": r[5], "hdg": r[6], "ground": bool(r[7])}
                for r in rows if r[0] not in private]

    def rows_in_box(self, kind: str, start: float, end: float, south: float, west: float,
                    north: float, east: float, limit: int = SNAPSHOT_LIMIT,
                    sources: bool = False) -> list[dict[str, Any]]:
        """Every row of every object inside a box over [start, end], by object then time.

        For readers that need movement through a place (the airport board's
        landings and departures) rather than one object or one moment.
        """
        if kind not in KINDS:
            return []
        ranges = lon_ranges(west, east)
        lon_sql = " OR ".join("(lon_e5 BETWEEN ? AND ?)" for _ in ranges)
        params: list[Any] = [kind, int(math.floor(start)), int(math.ceil(end)),
                             int(math.floor(south * 1e5)), int(math.ceil(north * 1e5))]
        for lo, hi in ranges:
            params.extend([int(math.floor(lo * 1e5)), int(math.ceil(hi * 1e5))])
        params.append(int(limit))
        with self._dbl:
            self.flush()
            rows = self._db.execute(
                "SELECT id, t, lat_e5, lon_e5, alt_m, spd, hdg, ground, src FROM pos"
                " WHERE kind=? AND t>=? AND t<=? AND lat_e5 BETWEEN ? AND ?"
                f" AND ({lon_sql}) ORDER BY id, t LIMIT ?", params).fetchall()
        private = self._private if kind == "ac" else frozenset()
        out: list[dict[str, Any]] = []
        for r in rows:
            if r[0] in private:
                continue
            d = {"id": r[0], "t": r[1], "lat": r[2] / 1e5, "lon": r[3] / 1e5, "alt_m": r[4],
                 "spd": r[5], "hdg": r[6], "ground": bool(r[7])}
            if sources:
                d["src"] = r[8]
            out.append(d)
        return out

    def span(self) -> dict[str, Any]:
        """First and last fix time per kind, and the file size."""
        out: dict[str, Any] = {}
        with self._dbl:
            self.flush()
            for kind in KINDS:
                # One aggregate per query: SQLite's min/max shortcut takes only one.
                lo = self._db.execute("SELECT MIN(t) FROM pos WHERE kind=?", (kind,)).fetchone()
                hi = self._db.execute("SELECT MAX(t) FROM pos WHERE kind=?", (kind,)).fetchone()
                out[kind] = [lo[0], hi[0]] if lo and lo[0] is not None else None
            g = self._db.execute("SELECT MIN(hour), MAX(hour) FROM gps").fetchone()
        out["gps"] = [g[0] * 3600, g[1] * 3600 + 3599] if g and g[0] is not None else None
        out["bytes"] = self.file_bytes()
        return out

    # -- bounds -------------------------------------------------------------

    def used_bytes(self) -> int:
        with self._dbl:
            pc = self._db.execute("PRAGMA page_count").fetchone()[0]
            fl = self._db.execute("PRAGMA freelist_count").fetchone()[0]
            ps = self._db.execute("PRAGMA page_size").fetchone()[0]
        return int((pc - fl) * ps)

    def file_bytes(self) -> int:
        total = 0
        for suffix in ("", "-wal"):
            with contextlib.suppress(OSError):
                total += os.path.getsize(str(self.path) + suffix)
        return total

    def prune(self, now: float | None = None) -> dict[str, int]:
        """Delete rows past their age limit, then the oldest rows past the size cap."""
        now = time.time() if now is None else now
        deleted = {"ac": 0, "ship": 0, "gps": 0, "cap": 0}
        with self._dbl:
            self._last_prune = now
            try:
                ac_cut = int(now - self.ac_days * 86400)
                ship_cut = int(now - self.ship_days * 86400)
                deleted["ac"] = self._db.execute(
                    "DELETE FROM pos WHERE kind='ac' AND t<?", (ac_cut,)).rowcount
                deleted["ship"] = self._db.execute(
                    "DELETE FROM pos WHERE kind='ship' AND t<?", (ship_cut,)).rowcount
                deleted["gps"] = self._db.execute(
                    "DELETE FROM gps WHERE hour<?", (ac_cut // 3600,)).rowcount
                deleted["cap"] = self._enforce_cap()
                self._db.execute("PRAGMA incremental_vacuum")
                self._db.execute("PRAGMA wal_checkpoint(TRUNCATE)")
            except sqlite3.Error as exc:
                self.error = f"prune failed: {exc}"
        forget = now - LAST_FORGET_S
        with self._buf:
            self._last = {k: v for k, v in self._last.items() if v >= forget}
        return deleted

    def _enforce_cap(self) -> int:
        """Delete the oldest rows, whatever their kind, until under the cap. Holds ``_dbl``."""
        removed = 0
        for _ in range(20):
            used = self.used_bytes()
            if used <= self.max_bytes:
                break
            los = [r[0] for r in (self._db.execute(
                "SELECT MIN(t) FROM pos WHERE kind=?", (k,)).fetchone() for k in KINDS)
                if r[0] is not None]
            his = [r[0] for r in (self._db.execute(
                "SELECT MAX(t) FROM pos WHERE kind=?", (k,)).fetchone() for k in KINDS)
                if r[0] is not None]
            if not los or max(his) <= min(los):
                break
            lo, hi = min(los), max(his)
            share = 1.0 - (self.max_bytes * CAP_TARGET) / used
            cut = int(lo + max(60, (hi - lo) * min(1.0, max(0.02, share))))
            n = 0
            for kind in KINDS:
                n += self._db.execute(
                    "DELETE FROM pos WHERE kind=? AND t<?", (kind, cut)).rowcount
            removed += n
            if n == 0:
                break
        return removed

    # -- GPS interference ---------------------------------------------------

    def record_gps(self, now: float, hexes: list[dict[str, Any]]) -> bool:
        """Keep the interference hexes for this hour (refreshed at most every 15 min)."""
        if not hexes:
            return False
        hour = int(now // 3600)
        with self._dbl:
            if (self._last_gps is not None and self._last_gps[0] == hour
                    and now - self._last_gps[1] < GPS_REFRESH_S):
                return False
            try:
                self._db.execute("INSERT OR REPLACE INTO gps VALUES (?, ?, ?)",
                                 (hour, int(now), json.dumps(hexes, separators=(",", ":"))))
            except sqlite3.Error as exc:
                self.error = f"gps write failed: {exc}"
                return False
            self._last_gps = (hour, now)
        return True

    def gps_at(self, at: float) -> dict[str, Any] | None:
        """The snapshot kept for the hour holding ``at``, or None."""
        with self._dbl:
            row = self._db.execute("SELECT hour, t, body FROM gps WHERE hour=?",
                                   (int(at // 3600),)).fetchone()
        if row is None:
            return None
        return {"hour_start": row[0] * 3600, "t": row[1], "hexes": json.loads(row[2])}

    def close(self) -> None:
        self._stop.set()
        if self._thread is not None and self._thread is not threading.current_thread():
            self._thread.join(timeout=5.0)
        with self._dbl:
            self.flush()
            with contextlib.suppress(sqlite3.Error):
                self._db.close()


# ---------------------------------------------------------------------------
# The process-wide store, configured from the environment
# ---------------------------------------------------------------------------

_STORE: TrackStore | None = None
#: (monotonic time, store, answer) of the last summary, so /health stays cheap.
_SUMMARY: tuple[float, TrackStore, dict[str, Any]] | None = None
_STORE_KEY: tuple[str, float, float, float] | None = None
_STORE_LOCK = threading.Lock()


def _config() -> tuple[str, float, float, float] | None:
    raw = os.environ.get(DIR_ENV, "").strip()
    if not raw:
        return None
    return (raw, _env_float(DAYS_ENV, DEFAULT_AC_DAYS, 0.01),
            _env_float(SHIP_DAYS_ENV, DEFAULT_SHIP_DAYS, 0.01),
            _env_float(MAX_MB_ENV, DEFAULT_MAX_MB, 1.0))


def enabled() -> bool:
    return bool(os.environ.get(DIR_ENV, "").strip())


def store() -> TrackStore | None:
    """The archive for the current SDA_TRACK_DIR, opened on first use; None when off."""
    global _STORE, _STORE_KEY
    cfg = _config()
    if cfg is None:
        return None
    with _STORE_LOCK:
        if _STORE is None or cfg != _STORE_KEY:
            if _STORE is not None:
                _STORE.close()
            _STORE = TrackStore(Path(cfg[0]) / DB_NAME, cfg[1], cfg[2], cfg[3] * 1024 * 1024,
                                background=True)
            _STORE_KEY = cfg
        return _STORE


def reset() -> None:
    """Close the process-wide store. Used by the tests."""
    global _STORE, _STORE_KEY, _SUMMARY
    _SUMMARY = None
    with _STORE_LOCK:
        if _STORE is not None:
            _STORE.close()
        _STORE = None
        _STORE_KEY = None


atexit.register(reset)


def record_aircraft(states: Iterable[Mapping[str, Any]]) -> int:
    s = store()
    return s.record_aircraft(states) if s is not None else 0


def record_ships(reports: Iterable[Mapping[str, Any]]) -> int:
    s = store()
    return s.record_ships(reports) if s is not None else 0


def note_private(hex_id: object, src: str = "adsb.lol") -> bool:
    s = store()
    return s.note_private(hex_id, src) if s is not None else False


def track(kind: str, obj: str, start: float, end: float,
          sources: bool = False) -> list[dict[str, Any]]:
    """Rows ``{t, lat, lon, alt_m, spd, hdg, ground}`` oldest first; [] when the archive is off.

    With ``sources`` each row also carries ``src``, the feed it came from.
    """
    s = store()
    return s.track(kind, obj, start, end, sources=sources) if s is not None else []


def snapshot(kind: str, t: float, south: float = -90.0, west: float = -180.0,
             north: float = 90.0, east: float = 180.0) -> list[dict[str, Any]]:
    s = store()
    return s.snapshot(kind, t, south, west, north, east) if s is not None else []


def rows_in_box(kind: str, start: float, end: float, south: float, west: float,
                north: float, east: float, limit: int = SNAPSHOT_LIMIT,
                sources: bool = False) -> list[dict[str, Any]]:
    """Rows ``{id, t, lat, lon, alt_m, spd, hdg, ground}`` in a box and a time span.

    Ordered by object then time; [] when the archive is off. A box with west > east
    crosses the antimeridian. PIA and LADD aircraft never appear.
    """
    s = store()
    return s.rows_in_box(kind, start, end, south, west, north, east, limit, sources) \
        if s is not None else []


def prune(now: float | None = None) -> dict[str, int]:
    s = store()
    return s.prune(now) if s is not None else {}


def record_gps(now: float, hexes: list[dict[str, Any]]) -> bool:
    s = store()
    return s.record_gps(now, hexes) if s is not None else False


def gps_at(at: float) -> dict[str, Any] | None:
    s = store()
    return s.gps_at(at) if s is not None else None


SUMMARY_TTL_S = 30.0


def summary(fresh: bool = False) -> dict[str, Any]:
    """Archive state for /health and /doctor: on or off, size, cap, span, retention."""
    global _SUMMARY
    s = store()
    if s is None:
        return {"enabled": False, "note": OFF_NOTE}
    now = time.monotonic()
    if (not fresh and _SUMMARY is not None and _SUMMARY[1] is s
            and now - _SUMMARY[0] < SUMMARY_TTL_S):
        return _SUMMARY[2]
    span = s.span()
    out = {
        "enabled": True,
        "bytes": span["bytes"],
        "max_bytes": int(s.max_bytes),
        "ac_days": s.ac_days,
        "ship_days": s.ship_days,
        "span": {k: span[k] for k in ("ac", "ship", "gps")},
        "span_utc": {k: [_iso(v[0]), _iso(v[1])] if v else None
                     for k, v in ((k, span[k]) for k in ("ac", "ship", "gps"))},
        "private_addresses": s.private_count(),
        "private_list_imported": s.private_count("tar1090-db") > 0,
        "error": s.error,
        "note": LIMIT_NOTE,
    }
    _SUMMARY = (now, s, out)
    return out


# ---------------------------------------------------------------------------
# PIA and LADD list import
# ---------------------------------------------------------------------------


def parse_private_list(lines: Iterable[str]) -> Iterator[str]:
    """Addresses flagged PIA or LADD in tar1090-db's ``aircraft.csv``.

    Each line is ``icao;reg;type;flags;...``; flags is a string of 0 and 1 in the
    dbFlags order military, interesting, PIA, LADD (shorter strings omit the tail).
    """
    for line in lines:
        parts = line.rstrip("\r\n").split(";")
        if len(parts) < 4:
            continue
        flags = parts[3]
        if (len(flags) > 2 and flags[2] == "1") or (len(flags) > 3 and flags[3] == "1"):
            h = normalize_hex(parts[0])
            if h:
                yield h


def import_private(url: str = PRIVATE_LIST_URL) -> int:
    """Download the PIA and LADD list into the archive's private table."""
    import httpx

    s = store()
    if s is None:
        raise RuntimeError(OFF_NOTE)
    with httpx.Client(timeout=120.0, follow_redirects=True,
                      headers={"User-Agent": "vantage/0.2 (track archive privacy list)"}) as c:
        resp = c.get(url)
        resp.raise_for_status()
        body = resp.content
    text = io.TextIOWrapper(gzip.GzipFile(fileobj=io.BytesIO(body)), encoding="utf-8",
                            errors="replace")
    return s.import_private(parse_private_list(text))


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(prog="python -m sda.trackstore",
                                     description="Local aircraft and ship track archive.")
    sub = parser.add_subparsers(dest="cmd", required=True)
    sub.add_parser("status", help="size, span and retention")
    sub.add_parser("prune", help="apply the age limits and the size cap now")
    sub.add_parser("import-private", help="add the PIA and LADD list (" + PRIVATE_LIST_SOURCE
                   + ") so those aircraft are never archived")
    args = parser.parse_args(argv)
    if not enabled():
        print(OFF_NOTE)
        return 1
    if args.cmd == "status":
        print(json.dumps(summary(fresh=True), indent=2))
    elif args.cmd == "prune":
        print(json.dumps(prune(), indent=2))
    elif args.cmd == "import-private":
        n = import_private()
        print(f"{n} PIA and LADD addresses added from {PRIVATE_LIST_SOURCE}.")
    reset()
    return 0


if __name__ == "__main__":
    sys.exit(main())
