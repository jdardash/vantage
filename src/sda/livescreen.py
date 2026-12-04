"""Live conjunction screen: the whole catalog screened after each refresh, pushed to pages.

One screen runs at a time. Its result replaces the last one only when it finishes; a
screen that fails keeps the last good events and their time and reports the error, so
a page is never told the sky is clear because a run broke halfway. Each finished run
is published to every subscriber as a diff (new, changed, cleared events) together
with the full event list, which the socket route filters per client.

Nothing here screens or classifies: the screen function is handed in (the route side
builds it on ``sda.conjunction.find_conjunctions``), so risk and Pc are exactly what
the pipeline reports. What lives here is how a whole-catalog look-ahead is split to
fit a laptop: ``screen_in_windows`` tiles it into half-hour windows, runs them in
worker processes (``SDA_LIVE_SCREEN_WORKERS``), and ``merge_window_events`` reports
an approach that crosses a shared window edge once.
"""

from __future__ import annotations

import asyncio
import contextlib
import logging
import math
import os
import threading
import time
from collections.abc import Callable, Mapping, Sequence
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from typing import Any

# A child of the logger the app writes through (sda.api), so the run lines reach its log.
logger = logging.getLogger("uvicorn.error").getChild("livescreen")

LIVE_SCREEN_ENV = "SDA_LIVE_SCREEN"
LIVE_SCREEN_HOURS_ENV = "SDA_LIVE_SCREEN_HOURS"
LIVE_SCREEN_KM_ENV = "SDA_LIVE_SCREEN_KM"
# 24 h over the full cached catalog (32,951 objects) ran past 1,600 s and a 5 GB peak
# working set on the development machine (2026-11-23) without finishing, so the
# default look-ahead is 6 h; SDA_LIVE_SCREEN_HOURS raises it to 72. Screened as one
# window at a 60 s step, 6 h took 4,466 s and 1.84 GB; in half-hour windows at a
# 20 s step over four workers it took 265 s (526 CPU s, 0.6 GB a worker) on the
# same catalog and loaded machine (2026-11-24).
DEFAULT_HOURS = 6.0
MAX_HOURS = 72.0
DEFAULT_KM = 10.0
MAX_KM = 50.0
DEFAULT_LIMIT = 200

# Lower is more urgent; anything unrecognised sorts last.
RISK_ORDER = {"CRITICAL": 0, "HIGH": 1, "MODERATE": 2, "LOW": 3, "NEGLIGIBLE": 4}


# --- Configuration ---------------------------------------------------------

def _offline() -> bool:
    return os.environ.get("SDA_OFFLINE", "").strip().lower() in {"1", "true", "yes", "on"}


def live_screen_enabled() -> bool:
    """SDA_LIVE_SCREEN: on unless set to 0 (or false, no, off)."""
    raw = os.environ.get(LIVE_SCREEN_ENV, "1").strip().lower()
    return raw not in {"0", "false", "no", "off"}


def live_screen_automatic() -> bool:
    """True when screens start on their own after each catalog refresh.

    Never under SDA_OFFLINE: with no refresh there is nothing new to screen, and the
    static demo build bakes under it. A screen can still be asked for by hand.
    """
    return live_screen_enabled() and not _offline()


def _bounded(name: str, default: float, ceiling: float) -> float:
    raw = os.environ.get(name, "").strip()
    if not raw:
        return default
    try:
        value = float(raw)
    except ValueError:
        logger.warning("%s=%r is not a number, using %g", name, raw, default)
        return default
    if not math.isfinite(value) or value <= 0:
        logger.warning("%s=%r must be above zero, using %g", name, raw, default)
        return default
    return min(value, ceiling)


def live_screen_hours() -> float:
    """SDA_LIVE_SCREEN_HOURS: the screen's look-ahead, default 6, at most 72."""
    return _bounded(LIVE_SCREEN_HOURS_ENV, DEFAULT_HOURS, MAX_HOURS)


def live_screen_km() -> float:
    """SDA_LIVE_SCREEN_KM: the miss-distance threshold, default 10, at most 50."""
    return _bounded(LIVE_SCREEN_KM_ENV, DEFAULT_KM, MAX_KM)


# The screen's coarse step. find_conjunctions' gate is sound for any step up to 300 s,
# so this only moves cost: the neighbour query radius and the gate allowance shrink
# with the step, which cut the coarse screen and the refinement spans to about a
# third of their 60 s cost on the 32,951-object catalog (2026-11-23).
COARSE_STEP_SECONDS = 20.0
# The look-ahead is screened in windows this long, each a whole find_conjunctions
# run, so the memory of one window's coarse grid is the most any worker holds.
CHUNK_HOURS = 0.5
LIVE_SCREEN_WORKERS_ENV = "SDA_LIVE_SCREEN_WORKERS"
MAX_WORKERS = 8
# Two windows that both follow one approach across their shared edge report the
# same polished TCA; this much slack absorbs rounding between the two polishes.
SAME_APPROACH_SECONDS = 2.0
# Two reports that straddle a window edge with different TCAs are one approach only
# when SGP4 keeps the pair within the threshold at every sample this far apart from
# the earlier TCA through the later one: the pipeline's own definition of a stretch
# (find_conjunctions splits approaches on its 1 s refinement grid).
STRETCH_STEP_SECONDS = 1.0


def live_screen_workers() -> int:
    """SDA_LIVE_SCREEN_WORKERS: worker processes, 0 runs in the server process.

    Default half the CPUs, at least 1 and at most 4; at most 8 when set.
    """
    default = max(1, min(4, (os.cpu_count() or 2) // 2))
    raw = os.environ.get(LIVE_SCREEN_WORKERS_ENV, "").strip()
    if not raw:
        return default
    try:
        value = int(raw)
    except ValueError:
        logger.warning("%s=%r is not a whole number, using %d", LIVE_SCREEN_WORKERS_ENV,
                       raw, default)
        return default
    return max(0, min(value, MAX_WORKERS))


# --- Pure helpers ----------------------------------------------------------

def _tca_utc(value: Any) -> datetime:
    if isinstance(value, datetime):
        tca = value
    else:
        text = str(value).strip()
        if text.endswith("Z"):
            text = text[:-1] + "+00:00"
        tca = datetime.fromisoformat(text)
    if tca.tzinfo is None:
        tca = tca.replace(tzinfo=UTC)
    return tca.astimezone(UTC)


def event_key(event: Mapping[str, Any]) -> str:
    """Stable id of one approach: both NORAD ids (sorted) and the TCA minute in UTC."""
    a = int(event["primary_norad_id"])
    b = int(event["secondary_norad_id"])
    lo, hi = (a, b) if a <= b else (b, a)
    tca = _tca_utc(event["tca"])
    return f"{lo}-{hi}-{tca:%Y-%m-%dT%H:%M}Z"


def _pc_sig2(pc: Any) -> float | None:
    """Pc at two significant figures, None when absent or unreadable."""
    try:
        value = float(pc)
    except (TypeError, ValueError):
        return None
    if not math.isfinite(value):
        return None
    if value == 0.0:
        return 0.0
    return float(f"{value:.1e}")


def _miss_cm(miss: Any) -> float | None:
    try:
        value = float(miss)
    except (TypeError, ValueError):
        return None
    return round(value, 2) if math.isfinite(value) else None


def _fingerprint(event: Mapping[str, Any]) -> tuple[Any, ...]:
    return (event.get("risk"), _miss_cm(event.get("miss_distance_km")), _pc_sig2(event.get("pc")))


def _by_key(events: Sequence[Mapping[str, Any]]) -> dict[str, Mapping[str, Any]]:
    keyed: dict[str, Mapping[str, Any]] = {}
    for event in events:
        try:
            keyed[event_key(event)] = event
        except (KeyError, TypeError, ValueError):
            continue
    return keyed


def diff_events(prev: Sequence[dict], cur: Sequence[dict]) -> dict[str, list]:
    """What changed between two screens.

    ``new`` holds events whose key was not there before, ``changed`` events whose risk,
    miss distance (to 0.01 km) or Pc (to two significant figures) moved, ``cleared``
    the keys that are gone. Events are compared by ``event_key``.
    """
    before = _by_key(prev)
    after = _by_key(cur)
    new = [dict(e) for k, e in after.items() if k not in before]
    changed = [
        dict(e) for k, e in after.items()
        if k in before and _fingerprint(e) != _fingerprint(before[k])
    ]
    cleared = [k for k in before if k not in after]
    return {"new": new, "changed": changed, "cleared": cleared}


def _rank(event: Mapping[str, Any]) -> tuple[bool, int, bool, float, float]:
    pc = _pc_sig2(event.get("pc"))
    try:
        miss = float(event.get("miss_distance_km", math.inf))
    except (TypeError, ValueError):
        miss = math.inf
    # A docked or co-orbiting event has no Pc because a 2D Pc does not apply, not
    # because it is small: it goes ahead of the same-tier events that have one, so
    # a ``limit`` never cuts it off behind them.
    no_pc_co_orbit = bool(event.get("co_orbiting")) and pc is None
    return (
        bool(event.get("formation_excluded")),
        RISK_ORDER.get(str(event.get("risk")), len(RISK_ORDER)),
        not no_pc_co_orbit,
        -(pc or 0.0),
        miss,
    )


def filter_for(
    events: Sequence[dict], norad_ids: set[int] | None, limit: int = DEFAULT_LIMIT
) -> list[dict]:
    """The events one client sees, most urgent first, at most ``limit``.

    With ids, the events where either object is one of them; without, the whole
    screen. Ordered by risk (CRITICAL first), then co-orbiting events with no Pc,
    then Pc descending, then miss distance, with events the pipeline flagged as a
    known formation (docked or co-orbiting sets, ``formation_excluded``) after the
    rest. Risk itself is never altered.
    """
    if norad_ids:
        picked = [
            e for e in events
            if e.get("primary_norad_id") in norad_ids or e.get("secondary_norad_id") in norad_ids
        ]
    else:
        picked = list(events)
    picked.sort(key=_rank)
    return picked[: max(0, int(limit))]


def time_windows(
    start: datetime, hours: float, chunk_hours: float = CHUNK_HOURS
) -> list[tuple[datetime, float]]:
    """(start, hours) windows that tile ``hours`` from ``start`` with no gap."""
    if hours <= 0.0:
        return [(start, 0.0)]
    count = max(1, math.ceil(hours / chunk_hours - 1e-9))
    width = hours / count
    return [(start + timedelta(hours=k * width), width) for k in range(count)]


# Whether a pair (two NORAD ids) stays within the threshold from one instant to another.
PairWithin = Callable[[int, int, datetime, datetime], bool]


def merge_window_events(
    windows: Sequence[Sequence[dict]],
    edges: Sequence[datetime] = (),
    within: PairWithin | None = None,
) -> list[dict]:
    """One list from per-window events, each approach once.

    ``edges[k]`` is the instant windows k and k+1 share. Every window runs the whole
    pipeline, which reports each stretch the pair spends within the threshold once,
    and follows a stretch open at a window edge past the edge to its closest point.
    A stretch that crosses a shared edge is therefore reported by both windows: as
    the last event of the pair in the earlier window and the first in the later one.
    Those two are merged, keeping the smaller miss, when their TCAs are within
    ``SAME_APPROACH_SECONDS`` (one approach polished twice), when both are a docked
    pair (0 km throughout), or when ``within(a, b, t0, t1)`` says the pair stays within
    the threshold over the whole span from the earlier report through the shared edge
    to the later one (``t0`` the earlier of the first TCA and the edge, ``t1`` the
    later of the second TCA and the edge). The earlier report is the earlier window's
    own, not the merged minimum kept so far: a chain of merges is continuous link by
    link, and a pair inside the threshold for the whole look-ahead costs one window's
    span per edge (linear in the window count) instead of a span reaching back to its
    first window at every edge. Being within at the edge alone is not
    enough: a separate approach of the same pair minutes later, after an excursion
    above the threshold, is a second approach and stays one. Nothing else is merged,
    so every approach the windows report as separate stays separate.
    """
    by_pair: dict[tuple[int, int], dict[int, list[tuple[datetime, dict]]]] = {}
    for index, events in enumerate(windows):
        for event in events:
            a, b = int(event["primary_norad_id"]), int(event["secondary_norad_id"])
            pair = (a, b) if a <= b else (b, a)
            by_pair.setdefault(pair, {}).setdefault(index, []).append(
                (_tca_utc(event["tca"]), event)
            )
    merged: list[dict] = []
    for pair, per_window in by_pair.items():
        kept: list[tuple[datetime, dict]] = []
        last_index: int | None = None
        # The previous window's own last report (before any merge replaced it).
        last_own: tuple[datetime, dict] | None = None
        for index in sorted(per_window):
            entries = sorted(per_window[index], key=lambda entry: entry[0])
            own_last = entries[-1]
            if kept and last_own is not None and last_index == index - 1:
                prev_tca, prev = last_own
                tca, event = entries[0]
                same = (
                    abs((tca - prev_tca).total_seconds()) <= SAME_APPROACH_SECONDS
                    or event.get("co_orbiting") == "docked" == prev.get("co_orbiting")
                    or (within is not None and index - 1 < len(edges)
                        and within(pair[0], pair[1],
                                   min(prev_tca, tca, edges[index - 1]),
                                   max(prev_tca, tca, edges[index - 1])))
                )
                if same:
                    if float(event["miss_distance_km"]) < float(kept[-1][1]["miss_distance_km"]):
                        kept[-1] = (tca, event)
                    entries = entries[1:]
            kept.extend(entries)
            last_index = index
            last_own = own_last
        merged.extend(event for _, event in kept)
    merged.sort(key=lambda e: (RISK_ORDER.get(str(e.get("risk")), len(RISK_ORDER)),
                               float(e.get("miss_distance_km", math.inf))))
    return merged


def pair_within_fn(
    store: Any, km: float, step_seconds: float = STRETCH_STEP_SECONDS
) -> PairWithin:
    """``within`` for merge_window_events: whether the pair's SGP4 separation stays
    at or under ``km`` at every ``step_seconds`` sample from ``t0`` through ``t1``
    (both ends included).

    ``store`` is anything with ``get(norad_id)`` returning a TLERecord or None.

    False when either object is missing or SGP4 fails at any sample, so a doubtful
    span never merges two reports into one.
    """
    import numpy as np

    from sda.propagator import build_satrec, datetime_to_jd

    satrecs: dict[int, Any] = {}

    def positions(norad_id: int, jd: np.ndarray, fr: np.ndarray) -> np.ndarray | None:
        satrec = satrecs.get(norad_id)
        if satrec is None:
            record = store.get(norad_id)
            if record is None:
                return None
            satrec = satrecs[norad_id] = build_satrec(record)
        errors, pos, _vel = satrec.sgp4_array(jd, fr)
        if np.any(errors != 0) or not np.all(np.isfinite(pos)):
            return None
        return np.asarray(pos, dtype=float)

    def within(a: int, b: int, t0: datetime, t1: datetime) -> bool:
        if t1 < t0:
            t0, t1 = t1, t0
        span = (t1 - t0).total_seconds()
        offsets = np.arange(0.0, span, step_seconds)
        offsets = np.append(offsets, span)
        jd0, fr0 = datetime_to_jd(t0)
        jd = np.full(offsets.shape, jd0)
        fr = fr0 + offsets / 86400.0
        pa, pb = positions(a, jd, fr), positions(b, jd, fr)
        if pa is None or pb is None:
            return False
        return bool(np.all(np.linalg.norm(pa - pb, axis=1) <= km))

    return within


# A window screen: (catalog store, window start, window hours, threshold km) -> events.
WindowFn = Callable[[Any, datetime, float, float], list[dict]]

# The worker process's catalog, built once per worker from the text it was handed.
_worker_store: Any = None


def _init_worker(catalog_text: str) -> None:
    global _worker_store
    from sda.tle_store import TLEStore

    store = TLEStore()
    store.load_from_text(catalog_text)
    _worker_store = store


def _run_window(fn: WindowFn, start: datetime, hours: float, km: float) -> list[dict]:
    return fn(_worker_store, start, hours, km)


def catalog_text(records: Sequence[Any]) -> str:
    """Three-line TLE text of the records (name, line 1, line 2), in their order."""
    return "\n".join(f"{r.name}\n{r.line1}\n{r.line2}" for r in records) + "\n"


def screen_in_windows(
    store: Any,
    fn: WindowFn,
    start: datetime,
    hours: float,
    km: float,
    workers: int,
    chunk_hours: float = CHUNK_HOURS,
) -> list[dict]:
    """``fn`` over every window of the look-ahead, merged (``merge_window_events``).

    With ``workers`` above 0 the windows run in that many worker processes, each
    holding its own copy of the catalog, so the server process keeps its GIL and
    its memory while a screen runs, and the memory goes back when the pool closes.
    With 0 they run one after another here. A window that fails fails the screen.
    """
    windows = time_windows(start, hours, chunk_hours)
    edges = [w_start for w_start, _ in windows[1:]]
    # The elements as the screen starts: a refresh landing mid-screen must not change
    # what the edge test propagates against what the windows screened.
    records = store.get_all()
    within = pair_within_fn({r.norad_id: r for r in records}, km)
    if workers <= 0 or len(windows) == 1:
        results = [fn(store, w_start, w_hours, km) for w_start, w_hours in windows]
        return merge_window_events(results, edges, within)

    import multiprocessing
    from concurrent.futures import ProcessPoolExecutor

    text = catalog_text(records)
    context = multiprocessing.get_context("spawn")
    with ProcessPoolExecutor(
        max_workers=min(workers, len(windows)), mp_context=context,
        initializer=_init_worker, initargs=(text,),
    ) as pool:
        _active_pools.add(pool)
        try:
            futures = [pool.submit(_run_window, fn, w_start, w_hours, km)
                       for w_start, w_hours in windows]
            results = [future.result() for future in futures]
        except BaseException:
            # One window failed (or the app is stopping): drop the queued ones.
            pool.shutdown(wait=False, cancel_futures=True)
            raise
        finally:
            _active_pools.discard(pool)
    return merge_window_events(results, edges, within)


# Worker pools of screens in progress, so shutting the app down cancels their
# windows still queued instead of waiting for the whole look-ahead.
_active_pools: set[Any] = set()


# --- The screen ------------------------------------------------------------

@dataclass(frozen=True)
class LiveSnapshot:
    """The last good screen: when it finished, its events, the last error, and whether one runs."""

    generated: datetime | None
    events: tuple[dict, ...]
    error: str | None
    running: bool


def _windows_peak_working_set_mb() -> float | None:
    import ctypes
    from ctypes import wintypes

    class _Counters(ctypes.Structure):
        _fields_ = [
            ("cb", wintypes.DWORD), ("PageFaultCount", wintypes.DWORD),
            ("PeakWorkingSetSize", ctypes.c_size_t), ("WorkingSetSize", ctypes.c_size_t),
            ("QuotaPeakPagedPoolUsage", ctypes.c_size_t),
            ("QuotaPagedPoolUsage", ctypes.c_size_t),
            ("QuotaPeakNonPagedPoolUsage", ctypes.c_size_t),
            ("QuotaNonPagedPoolUsage", ctypes.c_size_t),
            ("PagefileUsage", ctypes.c_size_t), ("PeakPagefileUsage", ctypes.c_size_t),
        ]

    counters = _Counters()
    counters.cb = ctypes.sizeof(_Counters)
    windll = ctypes.windll  # type: ignore[attr-defined]
    kernel32 = windll.kernel32
    kernel32.GetCurrentProcess.restype = wintypes.HANDLE
    psapi = windll.psapi
    psapi.GetProcessMemoryInfo.argtypes = [
        wintypes.HANDLE, ctypes.POINTER(_Counters), wintypes.DWORD,
    ]
    if not psapi.GetProcessMemoryInfo(
        kernel32.GetCurrentProcess(), ctypes.byref(counters), counters.cb
    ):
        return None
    return float(counters.PeakWorkingSetSize) / 1e6


def _peak_working_set_mb() -> float | None:
    """The process's peak working set in MB: psutil when installed, else the Win32 call."""
    try:
        import psutil  # type: ignore[import-untyped]
    except ImportError:
        if os.name != "nt":
            return None
        try:
            return _windows_peak_working_set_mb()
        except Exception:
            return None
    try:
        info = psutil.Process().memory_info()
    except Exception:
        return None
    peak = getattr(info, "peak_wset", None) or getattr(info, "rss", None)
    return None if peak is None else peak / 1e6


class LiveScreen:
    """Runs ``screen_fn`` on request, one run at a time, and publishes each result."""

    def __init__(
        self,
        screen_fn: Callable[[], list[dict]],
        clock: Callable[[], datetime] = lambda: datetime.now(UTC),
    ) -> None:
        self._screen_fn = screen_fn
        self._clock = clock
        # A threading lock rather than an asyncio one: run_once may be awaited from
        # the server's loop or from another (a test, a script), and an asyncio.Lock
        # binds to the first loop that uses it.
        self._guard = threading.Lock()
        self._state_lock = threading.Lock()
        self._generated: datetime | None = None
        self._events: tuple[dict, ...] = ()
        self._error: str | None = None
        self._running = False
        self._last_seconds: float | None = None
        self._subscribers: list[tuple[asyncio.Queue[dict], asyncio.AbstractEventLoop]] = []

    @property
    def last_seconds(self) -> float | None:
        """How long the last finished run took."""
        return self._last_seconds

    def snapshot(self) -> LiveSnapshot:
        with self._state_lock:
            return LiveSnapshot(self._generated, self._events, self._error, self._running)

    def subscribe(self) -> asyncio.Queue[dict]:
        """A queue that receives one message per finished run. Call inside the consumer's loop."""
        loop = asyncio.get_running_loop()
        queue: asyncio.Queue[dict] = asyncio.Queue()
        with self._state_lock:
            self._subscribers.append((queue, loop))
        return queue

    def unsubscribe(self, queue: asyncio.Queue[dict]) -> None:
        with self._state_lock:
            self._subscribers = [(q, lp) for q, lp in self._subscribers if q is not queue]

    @property
    def subscriber_count(self) -> int:
        with self._state_lock:
            return len(self._subscribers)

    async def run_once(self) -> bool:
        """Run one screen. False, at once, when another run is still going."""
        if not self._guard.acquire(blocking=False):
            logger.info("Live screen: a run is still going, this one is skipped")
            return False
        try:
            with self._state_lock:
                self._running = True
            started = time.perf_counter()
            error: str | None = None
            events: list[dict] | None = None
            try:
                events = list(await asyncio.to_thread(self._screen_fn))
            except Exception as exc:
                error = str(exc) or type(exc).__name__
            seconds = time.perf_counter() - started
            self._last_seconds = seconds
            peak = _peak_working_set_mb()
            peak_note = "" if peak is None else f", peak working set {peak:.0f} MB"

            with self._state_lock:
                previous = self._events
                if events is not None:
                    self._events = tuple(events)
                    self._generated = self._clock()
                    self._error = None
                else:
                    self._error = error
                self._running = False
                current = self._events
                generated = self._generated
                subscribers = list(self._subscribers)

            if events is not None:
                logger.info(
                    "Live screen: %d events in %.1f s%s", len(current), seconds, peak_note
                )
                diff = diff_events(previous, current)
            else:
                logger.warning(
                    "Live screen failed after %.1f s (%s); kept the %d events from %s%s",
                    seconds, error, len(current),
                    generated.isoformat() if generated else "no earlier run", peak_note,
                )
                diff = {"new": [], "changed": [], "cleared": []}

            message = {
                "type": "update",
                "generated": generated.isoformat() if generated else None,
                "error": error,
                **diff,
                "events": list(current),
            }
            self._publish(subscribers, message)
            return True
        finally:
            with self._state_lock:
                self._running = False
            self._guard.release()

    def _publish(
        self,
        subscribers: list[tuple[asyncio.Queue[dict], asyncio.AbstractEventLoop]],
        message: dict,
    ) -> None:
        gone = []
        for queue, loop in subscribers:
            try:
                loop.call_soon_threadsafe(queue.put_nowait, message)
            except RuntimeError:
                # The subscriber's loop has closed; it will not read again.
                gone.append(queue)
        for queue in gone:
            self.unsubscribe(queue)


_live: LiveScreen | None = None


def get_live_screen() -> LiveScreen | None:
    return _live


def set_live_screen(live: LiveScreen | None) -> None:
    global _live
    _live = live


def kick(live: LiveScreen | None = None) -> asyncio.Task[bool] | None:
    """Start a run in the background on the running loop, if a live screen is set."""
    live = live if live is not None else _live
    if live is None:
        return None
    task = asyncio.get_running_loop().create_task(live.run_once())
    _pending.add(task)
    task.add_done_callback(_pending.discard)
    return task


# Strong references to kicked runs, so the loop does not drop a task mid-run.
_pending: set[asyncio.Task[bool]] = set()


def cancel_pending() -> None:
    """Cancel kicked runs that have not finished (the app shutting down).

    Windows already running in a worker finish; the queued ones are dropped.
    """
    for task in list(_pending):
        with contextlib.suppress(Exception):
            task.cancel()
    for pool in list(_active_pools):
        with contextlib.suppress(Exception):
            pool.shutdown(wait=False, cancel_futures=True)
