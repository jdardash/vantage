"""Live conjunction screen: the whole catalog screened after each refresh, pushed to pages.

One screen runs at a time. Its result replaces the last one only when it finishes; a
screen that fails keeps the last good events and their time and reports the error, so
a page is never told the sky is clear because a run broke halfway. Each finished run
is published to every subscriber as a diff (new, changed, cleared events) together
with the full event list, which the socket route filters per client.

Nothing here screens or classifies: the screen function is handed in (the route side
builds it on ``sda.conjunction.find_conjunctions``), so risk and Pc are exactly what
the pipeline reports.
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
from datetime import UTC, datetime
from typing import Any

# A child of the logger the app writes through (sda.api), so the run lines reach its log.
logger = logging.getLogger("uvicorn.error").getChild("livescreen")

LIVE_SCREEN_ENV = "SDA_LIVE_SCREEN"
LIVE_SCREEN_HOURS_ENV = "SDA_LIVE_SCREEN_HOURS"
LIVE_SCREEN_KM_ENV = "SDA_LIVE_SCREEN_KM"
# 24 h over the full cached catalog (32,951 objects) ran past 1,600 s and a 5 GB peak
# working set on the development machine (2026-11-23) without finishing, so the
# default look-ahead is 6 h; SDA_LIVE_SCREEN_HOURS raises it to 72.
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


def _rank(event: Mapping[str, Any]) -> tuple[bool, int, float, float]:
    pc = _pc_sig2(event.get("pc"))
    try:
        miss = float(event.get("miss_distance_km", math.inf))
    except (TypeError, ValueError):
        miss = math.inf
    return (
        bool(event.get("formation_excluded")),
        RISK_ORDER.get(str(event.get("risk")), len(RISK_ORDER)),
        -(pc or 0.0),
        miss,
    )


def filter_for(
    events: Sequence[dict], norad_ids: set[int] | None, limit: int = DEFAULT_LIMIT
) -> list[dict]:
    """The events one client sees, most urgent first, at most ``limit``.

    With ids, the events where either object is one of them; without, the whole
    screen. Ordered by risk (CRITICAL first), then Pc descending, then miss distance,
    with events the pipeline flagged as a known formation (docked or co-orbiting
    sets, ``formation_excluded``) after the rest. Risk itself is never altered.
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
    """Cancel kicked runs that have not finished (the app shutting down)."""
    for task in list(_pending):
        with contextlib.suppress(Exception):
            task.cancel()
