"""Tests for sda.trackstore: the opt-in aircraft and ship track archive (Task B2).

Offline: every store is a temporary SQLite file, the clock is passed in, and the
day-dump reader runs over an in-memory tar.
"""

from __future__ import annotations

import gzip
import importlib.util
import io
import json
import tarfile
import time
from pathlib import Path

import pytest

import sda.aviation as av
from sda import trackstore, vesselinfo
from sda.routes import worldview

T0 = 1_795_392_000  # 2026-11-23T00:00:00Z
DAY = 86400
ROOT = Path(__file__).resolve().parent.parent


def ac(hex_id: str, t: float, lat: float = 50.0, lon: float = 8.0, **over) -> dict:
    rec = {"hex": hex_id, "t": t, "lat": lat, "lon": lon, "alt_m": 10000.0, "spd": 450.0,
           "hdg": 90.0, "ground": False}
    rec.update(over)
    return rec


def ship(mmsi: str, t: float, sog: float = 12.0, lat: float = 51.9, lon: float = 4.0) -> dict:
    return {"mmsi": mmsi, "t": t, "lat": lat, "lon": lon, "sog_kn": sog, "hdg": 511,
            "cog": 270.0}


@pytest.fixture(autouse=True)
def clean(monkeypatch):
    monkeypatch.delenv(trackstore.DIR_ENV, raising=False)
    trackstore.reset()
    av.reset_state()
    vesselinfo.reset()
    yield
    trackstore.reset()
    av.reset_state()
    vesselinfo.reset()


@pytest.fixture
def store(tmp_path):
    s = trackstore.TrackStore(tmp_path / "tracks.sqlite", ac_days=30, ship_days=7)
    yield s
    s.close()


def test_downsample_one_per_minute(store):
    kept = store.record_aircraft([ac("4ca7b4", T0 + i * 10) for i in range(18)])
    assert kept == 3
    rows = store.track("ac", "4ca7b4", T0, T0 + 1000)
    assert [r["t"] for r in rows] == [T0, T0 + 60, T0 + 120]
    # Out of order and repeats inside the minute are dropped too.
    assert store.record_aircraft([ac("4ca7b4", T0 + 30), ac("4ca7b4", T0 + 150)]) == 0


def test_slow_ship_kept_every_five_minutes(store):
    store.record_ships([ship("244123000", T0 + i * 10, sog=14.0) for i in range(60)])
    store.record_ships([ship("244999000", T0 + i * 10, sog=0.2) for i in range(60)])
    fast = store.track("ship", "244123000", T0, T0 + 600)
    slow = store.track("ship", "244999000", T0, T0 + 600)
    assert [r["t"] - T0 for r in fast] == [0, 60, 120, 180, 240, 300, 360, 420, 480, 540]
    assert [r["t"] - T0 for r in slow] == [0, 300]
    assert fast[0]["hdg"] == 270.0  # heading 511 is "not available": course used
    assert fast[0]["spd"] == 14.0


def test_retention_drops_old_rows(store):
    now = T0 + 40 * DAY
    store.record_aircraft([ac("4ca7b4", now - 31 * DAY), ac("4ca7b5", now - DAY)])
    store.record_ships([ship("244123000", now - 8 * DAY), ship("244123001", now - DAY)])
    store.flush()
    store.record_gps(now - 31 * DAY, [{"level": "high"}])
    store._last_gps = None
    store.record_gps(now - DAY, [{"level": "low"}])
    deleted = store.prune(now)
    assert deleted["ac"] == 1 and deleted["ship"] == 1 and deleted["gps"] == 1
    assert store.track("ac", "4ca7b4", 0, now) == []
    assert len(store.track("ac", "4ca7b5", 0, now)) == 1
    assert store.track("ship", "244123000", 0, now) == []
    assert len(store.track("ship", "244123001", 0, now)) == 1
    assert store.gps_at(now - 31 * DAY) is None
    assert store.gps_at(now - DAY)["hexes"] == [{"level": "low"}]


def test_size_cap_drops_oldest_first(tmp_path):
    s = trackstore.TrackStore(tmp_path / "cap.sqlite", max_bytes=400 * 1024)
    try:
        for block in range(4):
            s.record_aircraft([ac(f"{0x400000 + i:06x}", T0 + minute * 60, lat=10 + i * 0.01)
                               for minute in range(block * 30, block * 30 + 30)
                               for i in range(100)])
            s.flush()
        assert s.used_bytes() <= 400 * 1024
        span = s.span()
        assert span["ac"][1] == T0 + 119 * 60  # the newest minute survives
        assert span["ac"][0] > T0  # the oldest went first
    finally:
        s.close()


def test_private_aircraft_never_archived(store):
    # dbFlags 8 (LADD) and 4 (PIA) on the record itself.
    store.record_aircraft([ac("a00001", T0, dbFlags=8), ac("a00002", T0, dbFlags=4),
                           ac("a00003", T0, private=True), ac("~a00004", T0),
                           ac("a00005", T0)])
    # An address adsb.lol has flagged private, seen again through OpenSky (no flags there).
    av.ingest({"ac": [{"hex": "a00006", "lat": 50.0, "lon": 8.0, "dbFlags": 8,
                       "alt_baro": 30000}], "now": T0 * 1000}, now_s=T0)
    state = ["a00006", "N1     ", "United States", T0, T0, 8.0, 50.0, 9000.0, False, 200.0,
             90.0, 0.0, None, 9100.0, "1200", False, 0, 3]
    store.record_aircraft(trackstore.from_opensky([state]))
    store.flush()
    held = {r[0] for r in store._db.execute("SELECT id FROM pos WHERE kind='ac'")}
    assert held == {"a00005"}
    # Learning later that an address is private deletes what was kept for it.
    assert store.note_private("a00005")
    assert store.track("ac", "a00005", 0, T0 + 10) == []
    store.flush()
    assert store._db.execute("SELECT COUNT(*) FROM pos WHERE kind='ac'").fetchone()[0] == 0
    assert store.record_aircraft([ac("a00005", T0 + 600)]) == 0
    # The imported PIA and LADD list blocks and purges the same way.
    store.record_aircraft([ac("a00007", T0)])
    assert store.import_private(["A00007", "a00008", "nothex"]) == 2
    assert store.track("ac", "a00007", 0, T0 + 10) == []
    assert store.private_count("tar1090-db") == 2


def test_private_from_adsblol_feed_with_archive_on(tmp_path, monkeypatch):
    monkeypatch.setenv(trackstore.DIR_ENV, str(tmp_path))
    av.ingest({"ac": [
        {"hex": "b00001", "lat": 50.0, "lon": 8.0, "dbFlags": 8, "alt_baro": 30000,
         "flight": "SECRET1"},
        {"hex": "b00002", "lat": 51.0, "lon": 9.0, "dbFlags": 0, "alt_baro": 31000, "gs": 420,
         "track": 80.0, "flight": "DLH1   "},
    ], "now": T0 * 1000}, now_s=T0)
    s = trackstore.store()
    assert s is not None
    s.flush()
    assert trackstore.track("ac", "b00001", 0, T0 + 1) == []
    rows = trackstore.track("ac", "b00002", 0, T0 + 1)
    assert len(rows) == 1 and rows[0]["spd"] == 420.0 and rows[0]["alt_m"] == 9449
    # No callsign or name column exists at all; src is the feed's name (B13).
    cols = [c[1] for c in s._db.execute("PRAGMA table_info(pos)")]
    assert cols == ["kind", "id", "t", "lat_e5", "lon_e5", "alt_m", "spd", "hdg", "ground",
                    "src"]
    assert trackstore.track("ac", "b00002", 0, T0 + 1, sources=True)[0]["src"] == "adsb.lol"


def test_snapshot_window(store):
    t = T0 + 3600
    store.record_aircraft([
        ac("c00001", t - 60), ac("c00002", t - 180), ac("c00003", t - 100),
        ac("c00004", t + 30),
    ])
    store.record_aircraft([ac("c00003", t + 30)])  # a fix after t is not used
    snap = {o["id"]: o for o in store.snapshot("ac", t)}
    assert set(snap) == {"c00001", "c00003"}
    assert snap["c00003"]["t"] == t - 100


def test_snapshot_uses_the_last_fix_for_the_box(store):
    t = T0 + 3600
    store.record_aircraft([ac("d00001", t - 100, lat=10.0, lon=10.0)])
    store.record_aircraft([ac("d00001", t - 30, lat=20.0, lon=10.0)])
    assert store.snapshot("ac", t, south=5, west=5, north=15, east=15) == []
    assert len(store.snapshot("ac", t, south=15, west=5, north=25, east=15)) == 1


def test_bbox_across_antimeridian(store):
    t = T0 + 3600
    store.record_ships([ship("1", t - 10, lon=179.5), ship("2", t - 10, lon=-179.5),
                        ship("3", t - 10, lon=0.0), ship("4", t - 10, lon=-150.0)])
    got = {o["id"] for o in store.snapshot("ship", t, south=-90, west=170, north=90, east=-170)}
    assert got == {"1", "2"}
    assert trackstore.lon_ranges(170, -170) == [(170, 180.0), (-180.0, -170)]


def test_restart_keeps_the_minute(tmp_path):
    path = tmp_path / "r.sqlite"
    now = int(time.time())
    s = trackstore.TrackStore(path)
    s.record_aircraft([ac("e00001", now - 100)])
    s.close()
    s2 = trackstore.TrackStore(path)
    try:
        # Seeded from the last hour of rows, so 30 s later is still inside the minute.
        assert s2.record_aircraft([ac("e00001", now - 70)]) == 0
        assert s2.record_aircraft([ac("e00001", now - 30)]) == 1
    finally:
        s2.close()


def test_gps_snapshot_once_per_hour(store):
    hexes = [{"q": 1, "r": 2, "pct": 12.0, "level": "high"}]
    assert store.record_gps(T0 + 100, hexes)
    assert not store.record_gps(T0 + 200, hexes)  # under 15 min later
    assert store.record_gps(T0 + 100 + 901, [{"q": 1, "r": 2, "pct": 4.0, "level": "medium"}])
    got = store.gps_at(T0 + 3599)
    assert got["hour_start"] == T0 and got["hexes"][0]["level"] == "medium"
    assert store.gps_at(T0 + 3600) is None
    assert not store.record_gps(T0, [])


def test_from_opensky_units():
    state = ["3c6444", "DLH4AB ", "Germany", T0, T0 + 1, 8.5, 50.1, 10000.0, False, 250.0,
             271.4, 0.0, None, 10100.0, "1000", False, 0, 4]
    ground = list(state)
    ground[8] = True
    recs = trackstore.from_opensky([state, ground, ["x"]])
    assert len(recs) == 2
    assert recs[0]["spd"] == pytest.approx(250.0 / 0.514444)
    assert recs[0]["t"] == T0 and recs[0]["alt_m"] == 10000.0
    assert recs[1]["alt_m"] == 0.0 and recs[1]["ground"] is True


def test_parse_private_list():
    lines = ["a00001;N1;C172;0001;;;;\n", "a00002;;;0010;\n", "a00003;;;10;\n",
             "a00004;;;00;\n", "bad\n", "zzzzzz;;;0001;\n", "a00005;;;1001;\n"]
    assert list(trackstore.parse_private_list(lines)) == ["a00001", "a00002", "a00005"]


def test_archive_off_without_env(tmp_path):
    assert not trackstore.enabled()
    assert trackstore.store() is None
    assert trackstore.track("ac", "4ca7b4", 0, T0) == []
    assert trackstore.record_aircraft([ac("4ca7b4", T0)]) == 0
    assert trackstore.summary() == {"enabled": False, "note": trackstore.OFF_NOTE}
    assert not list(tmp_path.iterdir())


def test_env_limits_and_summary(tmp_path, monkeypatch):
    monkeypatch.setenv(trackstore.DIR_ENV, str(tmp_path))
    monkeypatch.setenv(trackstore.DAYS_ENV, "14")
    monkeypatch.setenv(trackstore.SHIP_DAYS_ENV, "3")
    monkeypatch.setenv(trackstore.MAX_MB_ENV, "512")
    trackstore.record_aircraft([ac("4ca7b4", T0)])
    out = trackstore.summary(fresh=True)
    assert out["enabled"] and out["ac_days"] == 14 and out["ship_days"] == 3
    assert out["max_bytes"] == 512 * 1024 * 1024
    assert out["span"]["ac"] == [T0, T0] and out["span"]["ship"] is None
    assert out["span_utc"]["ac"][0] == "2026-11-23T00:00:00Z"
    assert out["bytes"] > 0 and out["private_list_imported"] is False
    assert (tmp_path / trackstore.DB_NAME).exists()


def test_vesselinfo_reads_the_archive_then_memory(tmp_path, monkeypatch):
    now = T0 + 3600
    vesselinfo.record_position("244123000", now - 600, 51.0, 3.0, 11.0)
    pts, src = vesselinfo.positions("244123000", now - 3600, now)
    assert src == "memory" and len(pts) == 1
    monkeypatch.setenv(trackstore.DIR_ENV, str(tmp_path))
    trackstore.record_ships([ship("244123000", now - 900 + i * 60, sog=11.0) for i in range(10)])
    pts, src = vesselinfo.positions("244123000", now - 3600, now)
    assert src == "archive" and len(pts) == 10
    assert pts[0]["sog_kn"] == 11.0 and pts[0]["hdg"] == 270.0
    # A vessel the archive does not hold still falls back to memory.
    vesselinfo.record_position("244555000", now - 60, 52.0, 4.0, 5.0)
    assert vesselinfo.positions("244555000", now - 3600, now)[1] == "memory"


def test_ais_ingest_archives_positions(tmp_path, monkeypatch):
    monkeypatch.setenv(trackstore.DIR_ENV, str(tmp_path))
    worldview.stop_ais_stream()
    frame = json.loads((ROOT / "tests" / "data" / "ais" / "position_report.json")
                       .read_text("utf-8"))
    assert worldview.ais_ingest(frame) is True
    rows = trackstore.track("ship", "244123000", 0, 4e9)
    assert len(rows) == 1 and rows[0]["spd"] == 14.1
    worldview.stop_ais_stream()


# ---------------------------------------------------------------------------
# scripts/fetch_adsb_day.py
# ---------------------------------------------------------------------------


def _fetch_module():
    spec = importlib.util.spec_from_file_location("fetch_adsb_day",
                                                  ROOT / "scripts" / "fetch_adsb_day.py")
    assert spec is not None and spec.loader is not None
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


def _tar(members: list[tuple[str, bytes]]) -> bytes:
    buf = io.BytesIO()
    with tarfile.open(fileobj=buf, mode="w") as tf:
        for name, data in members:
            info = tarfile.TarInfo(name)
            info.size = len(data)
            tf.addfile(info, io.BytesIO(data))
    return buf.getvalue()


def _trace(flags: int = 0) -> bytes:
    doc = {"icao": "4ca7b4", "r": "EI-EFY", "t": "B738", "dbFlags": flags, "timestamp": T0,
           "trace": [[0.0, 53.4, -6.2, "ground", 10.0, 280.0, 0, 0, None, "adsb_icao"],
                     [600.5, 53.5, -6.5, 12000, 300.0, 281.0, 0, 1500, None, "adsb_icao"],
                     ["bad"]]}
    return gzip.compress(json.dumps(doc).encode())


def test_fetch_day_stops_after_member():
    mod = _fetch_module()
    blob = _tar([("./traces/a1/trace_full_3ca1a1.json", b"{}"),
                 ("./traces/b4/trace_full_4ca7b4.json", _trace()),
                 ("./traces/ff/padding.bin", b"\0" * 2_000_000),
                 ("./traces/c0/trace_full_4ca7c0.json", b"{}")])
    chunks = (blob[i:i + 4096] for i in range(0, len(blob), 4096))
    raw, read = mod.find_member(chunks, "4ca7b4")
    assert raw is not None and read < len(blob) / 10
    doc = mod.parse_trace(raw, "4ca7b4")
    assert not doc["private"] and len(doc["fixes"]) == 2
    first, second = doc["fixes"]
    assert first["ground"] and first["alt_m"] == 0.0 and first["t"] == T0
    assert second["alt_m"] == pytest.approx(12000 * 0.3048) and second["t"] == T0 + 600.5
    missing, read_all = mod.find_member([blob], "000000")
    assert missing is None and read_all == len(blob)


def test_fetch_day_refuses_private_and_imports_downsampled(store):
    mod = _fetch_module()
    assert mod.parse_trace(_trace(flags=8), "4ca7b4") == {
        "hex": "4ca7b4", "private": True, "type": "B738", "fixes": [], "source": mod.SOURCE}
    fixes = [ac("4ca7b4", T0 + i * 5) for i in range(30)]
    store.record_aircraft([ac("4ca7b4", T0 + DAY)])  # live data newer than the day
    assert store.import_rows("ac", fixes) == 3
    assert len(store.track("ac", "4ca7b4", T0, T0 + DAY)) == 4
