"""Radio satellites: transmitter frequencies from SatNOGS DB and Doppler shift.

The transmitter list comes from SatNOGS DB (Libre Space Foundation), whose data
is published under CC BY-SA 4.0; every payload carries :data:`CREDIT` and the
globe prints it next to the frequencies.

* ``https://db.satnogs.org/api/transmitters/?satellite__norad_cat_id=N`` for one
  satellite (about 40 KB for the ISS), held in memory for a day;
* ``https://db.satnogs.org/api/transmitters/`` for every transmitter (about
  4 MB, 5,000 rows), cached on disk for a day under ``SDA_RADIOSAT_DIR``
  (default ``%LOCALAPPDATA%/sda/radiosat``) and only the live ones kept.

Only transmitters SatNOGS marks alive are served. When SatNOGS does not answer,
the last good list is served with its age; with nothing held, the reply carries
``error`` set to a sentence instead of an empty silence.

Doppler
-------
A transmitter at ``f`` seen at range rate ``rr`` (km/s, positive when the
satellite moves away) is received at ``f * (1 - rr / c)``, so
``doppler_hz = -f * rr / c``: an approaching satellite (``rr < 0``) is heard
high, a receding one low. The range rate itself comes from the SGP4 state in
:func:`sda.passes.range_rate_eci_km_s`; nothing here propagates an orbit.
"""

from __future__ import annotations

import asyncio
import json
import logging
import os
import time
from collections.abc import Iterable
from pathlib import Path
from typing import Any

import httpx
from pydantic import BaseModel

from sda import hostthrottle

logger = logging.getLogger(__name__)

SPEED_OF_LIGHT_KM_S = 299792.458

SATNOGS_HOST = "db.satnogs.org"
TRANSMITTERS_URL = "https://db.satnogs.org/api/transmitters/"
USER_AGENT = "vantage/0.2 (worldview radio satellites)"
CREDIT = "Transmitters: SatNOGS DB (Libre Space Foundation), CC BY-SA 4.0"
CREDIT_URL = "https://db.satnogs.org/"

RADIOSAT_DIR_ENV = "SDA_RADIOSAT_DIR"
CACHE_FILE = "transmitters.json"
MAX_AGE_S = 24 * 3600.0
RETRY_AFTER_S = 15 * 60.0
FETCH_TIMEOUT_S = 30.0
GAP_S = 1.0
MAX_TEXT = 120


# ---------------------------------------------------------------------------
# Doppler
# ---------------------------------------------------------------------------


def doppler_hz(f_hz: float, range_rate_km_s: float) -> float:
    """Doppler shift in Hz: ``-f * rr / c``. Positive while the satellite approaches."""
    return -f_hz * range_rate_km_s / SPEED_OF_LIGHT_KM_S


def received_hz(f_hz: float, range_rate_km_s: float) -> float:
    """The frequency heard on the ground: ``f * (1 - rr / c)``."""
    return f_hz + doppler_hz(f_hz, range_rate_km_s)


# ---------------------------------------------------------------------------
# Transmitters
# ---------------------------------------------------------------------------


class Band(BaseModel):
    """One frequency or, for a transponder, a passband (Hz)."""

    low_hz: int
    high_hz: int | None = None


class Transmitter(BaseModel):
    """One live transmitter of one satellite, as SatNOGS DB lists it."""

    uuid: str
    norad_id: int
    description: str
    type: str
    mode: str
    uplink: Band | None = None
    downlink: Band | None = None
    baud: float | None = None
    invert: bool = False
    service: str = ""
    updated: str = ""


def _text(value: Any, limit: int = MAX_TEXT) -> str:
    if not isinstance(value, str):
        return ""
    return " ".join(value.split())[:limit]


def _hz(value: Any) -> int | None:
    """A positive frequency in Hz, or None (SatNOGS writes null for none)."""
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        return None
    if not value > 0 or value != value or value > 1e12:
        return None
    return int(round(value))


def _band(low: Any, high: Any) -> Band | None:
    low_hz = _hz(low)
    if low_hz is None:
        return None
    high_hz = _hz(high)
    return Band(low_hz=low_hz, high_hz=high_hz if high_hz and high_hz != low_hz else None)


def _baud(value: Any) -> float | None:
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        return None
    return float(value) if value > 0 else None


def _alive(row: dict[str, Any]) -> bool:
    alive = row.get("alive")
    if isinstance(alive, bool):
        return alive
    return row.get("status") == "active"


def parse_transmitter(row: Any) -> Transmitter | None:
    """One SatNOGS DB row to a :class:`Transmitter`; None when dead or malformed."""
    if not isinstance(row, dict) or not _alive(row):
        return None
    norad = row.get("norad_cat_id")
    if isinstance(norad, bool) or not isinstance(norad, int) or norad <= 0:
        return None
    uplink = _band(row.get("uplink_low"), row.get("uplink_high"))
    downlink = _band(row.get("downlink_low"), row.get("downlink_high"))
    if uplink is None and downlink is None:
        return None
    return Transmitter(
        uuid=_text(row.get("uuid"), 40),
        norad_id=norad,
        description=_text(row.get("description")) or "Transmitter",
        type=_text(row.get("type"), 30),
        mode=_text(row.get("mode"), 30),
        uplink=uplink,
        downlink=downlink,
        baud=_baud(row.get("baud")),
        invert=row.get("invert") is True,
        service=_text(row.get("service"), 40),
        updated=_text(row.get("updated"), 40),
    )


def _order(item: Transmitter) -> tuple[int, int]:
    """Transmitters with a downlink first (that is what a listener tunes), by frequency."""
    if item.downlink is not None:
        return (0, item.downlink.low_hz)
    return (1, item.uplink.low_hz if item.uplink else 0)


def parse_transmitters(rows: Iterable[Any]) -> dict[int, list[Transmitter]]:
    """Live transmitters grouped by NORAD id, each list ordered by downlink frequency."""
    grouped: dict[int, list[Transmitter]] = {}
    for row in rows:
        item = parse_transmitter(row)
        if item is not None:
            grouped.setdefault(item.norad_id, []).append(item)
    for items in grouped.values():
        items.sort(key=_order)
    return grouped


# ---------------------------------------------------------------------------
# Fetch and cache
# ---------------------------------------------------------------------------


def radiosat_dir() -> Path:
    """Where the bulk list is cached (``SDA_RADIOSAT_DIR``, else the user cache dir)."""
    configured = os.environ.get(RADIOSAT_DIR_ENV, "").strip()
    if configured:
        return Path(configured)
    local = os.environ.get("LOCALAPPDATA", "").strip()
    if local:
        return Path(local) / "sda" / "radiosat"
    return Path.home() / ".cache" / "sda" / "radiosat"


async def fetch_json(url: str, params: dict[str, Any]) -> Any:
    """GET one SatNOGS DB URL through the shared host queue; raises on any failure."""
    await hostthrottle.wait_turn(SATNOGS_HOST, GAP_S)
    async with httpx.AsyncClient(
        timeout=FETCH_TIMEOUT_S, headers={"User-Agent": USER_AGENT}
    ) as client:
        response = await client.get(url, params=params)
        response.raise_for_status()
        return response.json()


FAILED = "SatNOGS DB did not answer, so the transmitter list could not be read."
LAST_GOOD = " Showing the last good list."


class RadioSatStore:
    """Live transmitters by NORAD id: the daily bulk list plus per-satellite answers."""

    def __init__(self, cache_dir: Path | None = None) -> None:
        self._cache_dir = cache_dir
        self.by_norad: dict[int, list[Transmitter]] = {}
        self.fetched_at: float | None = None
        self.error: str | None = None
        self._last_try = -RETRY_AFTER_S
        self._single: dict[int, tuple[float, list[Transmitter]]] = {}
        self._loaded_disk = False
        self._lock: asyncio.Lock | None = None
        self._lock_loop: asyncio.AbstractEventLoop | None = None

    # -- disk ---------------------------------------------------------------

    def cache_path(self) -> Path:
        return (self._cache_dir or radiosat_dir()) / CACHE_FILE

    def load_disk(self) -> bool:
        """Read the cached bulk list once; True when it held anything."""
        self._loaded_disk = True
        path = self.cache_path()
        try:
            data = json.loads(path.read_text(encoding="utf-8"))
            fetched_at = float(data["fetched_at"])
            rows = data["transmitters"]
        except (OSError, ValueError, KeyError, TypeError):
            return False
        grouped: dict[int, list[Transmitter]] = {}
        for row in rows if isinstance(rows, list) else []:
            try:
                item = Transmitter.model_validate(row)
            except ValueError:
                continue
            grouped.setdefault(item.norad_id, []).append(item)
        if not grouped:
            return False
        self.by_norad = grouped
        self.fetched_at = fetched_at
        return True

    def _save_disk(self) -> None:
        path = self.cache_path()
        rows = [item.model_dump() for items in self.by_norad.values() for item in items]
        try:
            path.parent.mkdir(parents=True, exist_ok=True)
            tmp = path.with_suffix(".tmp")
            tmp.write_text(
                json.dumps({"fetched_at": self.fetched_at, "transmitters": rows}),
                encoding="utf-8",
            )
            tmp.replace(path)
        except OSError as exc:
            logger.warning("radiosat: could not write %s: %s", path, exc)

    # -- freshness ------------------------------------------------------------

    def age_s(self, now: float | None = None) -> float | None:
        if self.fetched_at is None:
            return None
        return max(0.0, (time.time() if now is None else now) - self.fetched_at)

    def is_fresh(self, now: float | None = None) -> bool:
        age = self.age_s(now)
        return age is not None and age < MAX_AGE_S

    def _lock_for_loop(self) -> asyncio.Lock:
        loop = asyncio.get_running_loop()
        if self._lock is None or self._lock_loop is not loop:
            self._lock = asyncio.Lock()
            self._lock_loop = loop
        return self._lock

    async def ensure_bulk(self) -> None:
        """Hold a bulk list under a day old if SatNOGS allows; never raises."""
        if not self._loaded_disk:
            self.load_disk()
        if self.is_fresh():
            return
        async with self._lock_for_loop():
            if self.is_fresh() or time.monotonic() - self._last_try < RETRY_AFTER_S:
                return
            self._last_try = time.monotonic()
            try:
                rows = await fetch_json(TRANSMITTERS_URL, {"format": "json"})
                if not isinstance(rows, list):
                    raise ValueError("not a list")
                grouped = parse_transmitters(rows)
                if not grouped:
                    raise ValueError("no live transmitter")
            except (httpx.HTTPError, ValueError) as exc:
                logger.info("radiosat: bulk fetch failed: %s", exc)
                self.error = FAILED
                return
            self.by_norad = grouped
            self.fetched_at = time.time()
            self.error = None
            self._save_disk()

    async def transmitters_for(
        self, norad_id: int
    ) -> tuple[list[Transmitter], float | None, str | None]:
        """Live transmitters of one satellite, the age of the answer, a failure sentence."""
        if not self._loaded_disk:
            self.load_disk()
        if self.is_fresh():
            return list(self.by_norad.get(norad_id, [])), self.age_s(), None
        held = self._single.get(norad_id)
        now = time.time()
        if held is not None and now - held[0] < MAX_AGE_S:
            return list(held[1]), now - held[0], None
        try:
            rows = await fetch_json(
                TRANSMITTERS_URL, {"satellite__norad_cat_id": norad_id, "format": "json"}
            )
            if not isinstance(rows, list):
                raise ValueError("not a list")
        except (httpx.HTTPError, ValueError) as exc:
            logger.info("radiosat: fetch for %s failed: %s", norad_id, exc)
            if held is not None:
                return list(held[1]), now - held[0], FAILED + LAST_GOOD
            if norad_id in self.by_norad:
                return list(self.by_norad[norad_id]), self.age_s(), FAILED + LAST_GOOD
            return [], None, FAILED
        items = parse_transmitters(rows).get(norad_id, [])
        self._single[norad_id] = (now, items)
        return list(items), 0.0, None


_STORE: RadioSatStore | None = None


def get_store() -> RadioSatStore:
    """The process-wide store (created on first use, so the env var is read late)."""
    global _STORE
    if _STORE is None:
        _STORE = RadioSatStore()
    return _STORE


def reset_store(store: RadioSatStore | None = None) -> None:
    """Replace the process-wide store (tests)."""
    global _STORE
    _STORE = store


# ---------------------------------------------------------------------------
# Payloads
# ---------------------------------------------------------------------------


def _credit() -> dict[str, str]:
    return {"source": CREDIT, "source_url": CREDIT_URL, "license": "CC BY-SA 4.0"}


def _rounded(value: float | None) -> float | None:
    return None if value is None else round(value, 1)


async def satellite_payload(norad_id: int, store: RadioSatStore | None = None) -> dict[str, Any]:
    """``GET /api/radiosat/{norad}``: the live transmitters of one satellite."""
    held = store or get_store()
    items, age, error = await held.transmitters_for(norad_id)
    payload: dict[str, Any] = {
        "norad_id": norad_id,
        "count": len(items),
        "transmitters": [item.model_dump() for item in items],
        "age_s": _rounded(age),
        **_credit(),
    }
    if error:
        payload["error"] = error
    elif not items:
        payload["message"] = f"SatNOGS DB lists no live transmitter for NORAD {norad_id}."
    return payload


async def catalog_payload(store: RadioSatStore | None = None) -> dict[str, Any]:
    """``GET /api/radiosat``: every NORAD id with at least one live transmitter."""
    held = store or get_store()
    await held.ensure_bulk()
    ids = sorted(held.by_norad)
    payload: dict[str, Any] = {
        "count": len(ids),
        "norad_ids": ids,
        "age_s": _rounded(held.age_s()),
        "stale": bool(ids) and not held.is_fresh(),
        **_credit(),
    }
    if held.error:
        payload["error"] = held.error + (LAST_GOOD if ids else "")
    return payload
