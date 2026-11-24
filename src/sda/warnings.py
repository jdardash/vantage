"""Official weather warnings beyond the United States, each item tagged with its source.

Three keyless sources join the NWS alerts already behind ``/api/weather-alerts``:

- **MeteoAlarm** (EUMETNET), CAP warnings from the national services of 38
  European countries and Israel (39 feeds), one JSON feed per country at
  ``feeds.meteoalarm.org/api/v1/warnings/feeds-<country>``. CC BY 4.0: the card
  names MeteoAlarm and the issuing service (CAP ``senderName``) and keeps the
  warning text as issued. A feed holds expired, cancelled, superseded and green
  (level 1, "no warning") messages too; only current yellow, orange and red ones
  are kept. Most areas come as a code only (EMMA_ID, or a NUTS or warn-cell
  alias); those are drawn from ``data/warning_areas.json.gz``, which
  ``scripts/build_warning_areas.py`` builds from MeteoAlarm's own geocode file.
- **Environment and Climate Change Canada**, the ``weather-alerts`` collection of
  the MSC GeoMet OGC API (``api.weather.gc.ca``), polygons included. ECCC Data
  Servers End-use Licence: attribution, and alerts are shown as issued.
- **Japan Meteorological Agency**, the warning map behind jma.go.jp/bosai/warning
  (``data/r8/map.json``, the feed JMA has published since its 2026 warning
  revision; the older ``data/warning/map.json`` stopped on 2026-05-28). Areas are
  the 143 class10 forecast areas, outlines bundled in the same file. Government of
  Japan Standard Terms of Use 2.0, source credited.

Australia's Bureau of Meteorology is left out on purpose: its keyless warning
feeds carry titles without areas, and its copyright notice limits reuse to
personal, non-commercial use, with data feeds a registered service.

MeteoAlarm's feeds are large (Germany about 8 MB, Switzerland about 12 MB, the
39 together about 38 MB) and its server drops parallel requests, so they are read
one country at a time in a background sweep, at most once every 20 minutes and
only while someone asks. Each country keeps its last good answer when a later
read fails, and the answer says how many countries are loaded. Nothing here
touches the network in tests: the fetch functions are replaced.
"""

from __future__ import annotations

import asyncio
import contextlib
import gzip
import json
import math
import time
from collections.abc import Awaitable, Callable, Iterable, Mapping
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

import httpx

from sda import hostthrottle

USER_AGENT = "vantage/0.3 (worldview weather warnings)"

# ------------------------------------------------------------------ severity

SEVERITY_ORDER = ("Extreme", "Severe", "Moderate", "Minor")
#: CAP severity -> colour; the same values the NWS rows already use.
SEVERITY_COLOURS = {
    "Extreme": "#ff2d55",
    "Severe": "#ff8800",
    "Moderate": "#ffd24e",
    "Minor": "#4ea3ff",
}
UNKNOWN_COLOUR = "#8899aa"

#: MeteoAlarm awareness level -> (colour word, CAP severity).
METEOALARM_LEVELS = {2: ("yellow", "Moderate"), 3: ("orange", "Severe"), 4: ("red", "Extreme")}
#: ECCC risk colour -> CAP severity; statements carry no colour and read as Minor.
ECCC_COLOURS = {"yellow": "Moderate", "orange": "Severe", "red": "Extreme"}
#: JMA level -> (English level name, CAP severity).
JMA_LEVELS = {
    20: ("advisory", "Moderate"),
    30: ("warning", "Severe"),
    40: ("urgent warning", "Extreme"),
    50: ("emergency warning", "Extreme"),
}


def severity_colour(severity: str) -> str:
    """The map colour for a CAP severity word."""
    return SEVERITY_COLOURS.get(severity, UNKNOWN_COLOUR)


def severity_rank(severity: str) -> int:
    return {"Extreme": 4, "Severe": 3, "Moderate": 2, "Minor": 1}.get(severity, 0)


# ------------------------------------------------------------------ sources

SOURCE_METEOALARM = "MeteoAlarm"
SOURCE_ECCC = "Environment and Climate Change Canada"
SOURCE_JMA = "Japan Meteorological Agency"

CREDITS = {
    SOURCE_METEOALARM: "MeteoAlarm (EUMETNET) with the issuing national weather service, "
                       "CC BY 4.0, meteoalarm.org",
    SOURCE_ECCC: "Contains information licenced under the Data Server End-use Licence of "
                 "Environment and Climate Change Canada",
    SOURCE_JMA: "Source: Japan Meteorological Agency website (jma.go.jp), Government of Japan "
                "Standard Terms of Use 2.0",
}

METEOALARM_HOST = "feeds.meteoalarm.org"
METEOALARM_URL = "https://feeds.meteoalarm.org/api/v1/warnings/feeds-{country}"
#: Feed slug -> ISO country code. The slowest feeds (Israel, Germany,
#: Switzerland) go last so the first sweep fills most of the map quickly.
METEOALARM_COUNTRIES: dict[str, str] = {
    "andorra": "AD", "austria": "AT", "belgium": "BE", "bosnia-herzegovina": "BA",
    "bulgaria": "BG", "croatia": "HR", "cyprus": "CY", "czechia": "CZ", "denmark": "DK",
    "estonia": "EE", "finland": "FI", "france": "FR", "greece": "GR", "hungary": "HU",
    "iceland": "IS", "ireland": "IE", "italy": "IT", "latvia": "LV", "lithuania": "LT",
    "luxembourg": "LU", "malta": "MT", "moldova": "MD", "montenegro": "ME",
    "netherlands": "NL", "norway": "NO", "poland": "PL", "portugal": "PT",
    "republic-of-north-macedonia": "MK", "romania": "RO", "serbia": "RS", "slovakia": "SK",
    "slovenia": "SI", "spain": "ES", "sweden": "SE", "ukraine": "UA",
    "united-kingdom": "GB", "israel": "IL", "germany": "DE", "switzerland": "CH",
}
METEOALARM_SWEEP_S = 20 * 60.0
METEOALARM_GAP_S = 1.0
METEOALARM_TIMEOUT_S = 90.0
#: The first ask waits this long for the sweep before answering with what it has.
FIRST_WAIT_S = 12.0

ECCC_URL = "https://api.weather.gc.ca/collections/weather-alerts/items?f=json&limit=1000"
ECCC_TTL_S = 300.0
JMA_URL = "https://www.jma.go.jp/bosai/warning/data/r8/map.json"
JMA_TTL_S = 300.0
JMA_STALE_S = 3 * 86400.0
#: A source that failed is not asked again for this long.
RETRY_S = 60.0

MAX_RING_VERTICES = 120
MAX_RINGS = 4
MAX_ITEMS = {SOURCE_METEOALARM: 2500, SOURCE_ECCC: 500, SOURCE_JMA: 300}

AREAS_PATH = Path(__file__).resolve().parent / "data" / "warning_areas.json.gz"


# ------------------------------------------------------------------ helpers


def _text(value: Any, limit: int = 600) -> str:
    if not isinstance(value, str):
        return ""
    out = " ".join(value.split())
    return out if len(out) <= limit else out[: limit - 3].rstrip() + "..."


def _parse_time(value: Any) -> datetime | None:
    if not isinstance(value, str) or not value:
        return None
    try:
        out = datetime.fromisoformat(value.replace("Z", "+00:00"))
    except ValueError:
        return None
    return out if out.tzinfo else out.replace(tzinfo=UTC)


def thin_ring(flat: list[float], limit: int = MAX_RING_VERTICES) -> list[float]:
    """Every n-th vertex of a flat lon/lat ring so it keeps at most ``limit`` vertices."""
    n = len(flat) // 2
    if n <= limit:
        return flat
    step = math.ceil(n / limit)
    out: list[float] = []
    for i in range(0, n, step):
        out.extend(flat[2 * i: 2 * i + 2])
    if out[-2:] != flat[-2:]:
        out.extend(flat[-2:])
    return out


def _rings_from_geojson(geometry: Any) -> list[list[float]]:
    if not isinstance(geometry, Mapping):
        return []
    kind, coords = geometry.get("type"), geometry.get("coordinates")
    polys = [coords] if kind == "Polygon" else list(coords or []) if kind == "MultiPolygon" else []
    rings: list[list[float]] = []
    for poly in polys:
        if not isinstance(poly, list) or not poly or not isinstance(poly[0], list):
            continue
        flat: list[float] = []
        for pt in poly[0]:
            with contextlib.suppress(TypeError, ValueError, IndexError):
                lon, lat = float(pt[0]), float(pt[1])
                if math.isfinite(lon) and math.isfinite(lat):
                    flat.extend([round(lon, 4), round(lat, 4)])
        if len(flat) >= 6:
            rings.append(thin_ring(flat))
    rings.sort(key=len, reverse=True)
    return rings[:MAX_RINGS]


def cap_polygon(text: Any) -> list[float]:
    """A CAP polygon ("lat,lon lat,lon ...") as a flat lon/lat ring; [] when unusable."""
    if not isinstance(text, str):
        return []
    flat: list[float] = []
    for pair in text.split():
        parts = pair.split(",")
        if len(parts) != 2:
            continue
        try:
            lat, lon = float(parts[0]), float(parts[1])
        except ValueError:
            continue
        if -90 <= lat <= 90 and -180 <= lon <= 180:
            flat.extend([round(lon, 4), round(lat, 4)])
    return thin_ring(flat) if len(flat) >= 6 else []


# ------------------------------------------------------------------ MeteoAlarm


def _param(info: Mapping[str, Any], name: str) -> str:
    for p in info.get("parameter") or []:
        if isinstance(p, Mapping) and p.get("valueName") == name:
            return str(p.get("value") or "")
    return ""


def _pick_info(infos: list[Any]) -> Mapping[str, Any] | None:
    good = [i for i in infos if isinstance(i, Mapping)]
    for i in good:
        if str(i.get("language") or "").lower().startswith("en"):
            return i
    return good[0] if good else None


#: MeteoAlarm awareness types (CAP profile 2.0) in plain words.
METEOALARM_TYPES = {
    "wind": "wind", "snow-ice": "snow or ice", "thunderstorm": "thunderstorm", "fog": "fog",
    "high-temperature": "high temperature", "low-temperature": "low temperature",
    "coastalevent": "coastal event", "forest-fire": "forest fire", "avalanches": "avalanche",
    "rain": "rain", "flooding": "flood", "rain-flood": "rain and flood",
    "marine-hazard": "marine hazard", "drought": "drought",
}


def _awareness_type(info: Mapping[str, Any]) -> str:
    raw = _param(info, "awareness_type")  # "10; Rain", "1; Wind", "5; high-temperature"
    word = (raw.split(";", 1)[1] if ";" in raw else raw).strip().lower()
    return METEOALARM_TYPES.get(word, word.replace("-", " "))


def parse_meteoalarm(feed: Any, now: datetime | None = None, country: str = "") -> list[dict]:
    """Current yellow, orange and red warnings in one MeteoAlarm country feed.

    One row per warning area: ``{id, area, event, headline, description, severity,
    level, urgency, certainty, onset, expires, sender, web, country, polygon,
    geocode, source}``. ``polygon`` lists flat lon/lat rings when the area came
    with CAP polygons, else None and ``geocode`` lists the area's codes (EMMA_ID
    first) for :func:`resolve_areas`. Dropped: anything expired, cancelled,
    all-clear, superseded by a later message in the same feed, or green.
    """
    now = now or datetime.now(UTC)
    warnings = feed.get("warnings") if isinstance(feed, Mapping) else None
    if not isinstance(warnings, list):
        return []
    alerts: list[Mapping[str, Any]] = [
        w["alert"] for w in warnings
        if isinstance(w, Mapping) and isinstance(w.get("alert"), Mapping)]
    superseded: set[str] = set()
    for a in alerts:
        for ref in str(a.get("references") or "").split():
            bits = ref.split(",")
            if len(bits) >= 2:
                superseded.add(bits[1])
    rows: list[dict] = []
    seen: set[tuple[str, ...]] = set()
    for a in alerts:
        ident = str(a.get("identifier") or "")
        if ident in superseded or a.get("msgType") == "Cancel":
            continue
        if str(a.get("status") or "Actual") != "Actual":
            continue
        info = _pick_info(a.get("info") or [])
        if info is None:
            continue
        if "AllClear" in (info.get("responseType") or []):
            continue
        expires = _parse_time(info.get("expires"))
        if expires is None or expires <= now:
            continue
        lvl_raw = _param(info, "awareness_level").split(";", 1)[0].strip()
        try:
            level = int(lvl_raw)
        except ValueError:
            level = {"Moderate": 2, "Severe": 3, "Extreme": 4}.get(str(info.get("severity")), 1)
        if level not in METEOALARM_LEVELS:
            continue
        colour, severity = METEOALARM_LEVELS[level]
        hazard = _awareness_type(info)
        national = _text(info.get("event"), 120)
        if national.lower() in ("", "no text"):
            national = ""
        event = f"{colour.capitalize()} {hazard.lower() or 'weather'} warning"
        onset = info.get("onset") or info.get("effective") or ""
        for idx, area in enumerate(info.get("area") or []):
            if not isinstance(area, Mapping):
                continue
            desc = _text(area.get("areaDesc"), 160)
            raw_polys = area.get("polygon")
            polys = raw_polys if isinstance(raw_polys, list) else []
            rings = [r for r in (cap_polygon(x) for x in polys) if r][:MAX_RINGS]
            codes: list[str] = []
            for gc in area.get("geocode") or []:
                if isinstance(gc, Mapping) and gc.get("value"):
                    code = str(gc["value"])
                    if gc.get("valueName") == "EMMA_ID":
                        codes.insert(0, code)
                    else:
                        codes.append(code)
            if not rings and not codes:
                continue
            key = (country, desc, codes[0] if codes else "", hazard, str(onset), str(expires),
                   str(level))
            if key in seen:
                continue
            seen.add(key)
            rows.append({
                "id": f"{ident}#{idx}",
                "area": desc,
                "event": event,
                "national_event": national,
                "headline": _text(info.get("headline"), 240),
                "description": _text(info.get("description")),
                "severity": severity,
                "level": f"{colour} (MeteoAlarm level {level} of 4)",
                "urgency": str(info.get("urgency") or ""),
                "certainty": str(info.get("certainty") or ""),
                "onset": str(onset),
                "expires": str(info.get("expires") or ""),
                "sender": _text(info.get("senderName"), 120),
                "web": _text(info.get("web"), 200),
                "country": country,
                "polygon": rings or None,
                "geocode": codes,
                "source": SOURCE_METEOALARM,
            })
    return rows


# ------------------------------------------------------------------ area outlines

_areas: dict[str, Any] | None = None


def load_areas(path: Path = AREAS_PATH) -> dict[str, Any]:
    """The bundled code -> outline file, read once; {} when it is missing."""
    global _areas
    if _areas is None:
        try:
            with gzip.open(path, "rt", encoding="utf-8") as fh:
                _areas = json.load(fh)
        except (OSError, ValueError):
            _areas = {"areas": {}, "aliases": {}}
    return _areas


def area_for(code: str, db: Mapping[str, Any] | None = None) -> Mapping[str, Any] | None:
    """The outline record for an EMMA_ID, a known alias of one, or a ``JMA-`` code."""
    db = db if db is not None else load_areas()
    areas = db.get("areas") or {}
    hit = areas.get(code)
    if hit is None:
        alias = (db.get("aliases") or {}).get(code)
        hit = areas.get(alias) if alias else None
    return hit


def resolve_areas(rows: Iterable[dict], db: Mapping[str, Any] | None = None
                  ) -> tuple[list[dict], int]:
    """Give every row ``rings``: its own polygon, else the bundled outline of its code.

    Returns (rows with rings, count of rows dropped because no outline is known).
    The per-row ``polygon`` and ``geocode`` inputs are removed from the output.
    """
    out: list[dict] = []
    unplaced = 0
    for row in rows:
        rings: list[list[float]] = []
        if row.get("polygon"):
            rings = [list(r) for r in row["polygon"]]
        else:
            for code in row.get("geocode") or []:
                hit = area_for(str(code), db)
                if hit:
                    rings = [list(r) for r in hit.get("rings") or []]
                    if not row.get("area"):
                        row["area"] = str(hit.get("name") or code)
                    break
        if not rings:
            unplaced += 1
            continue
        clean = {k: v for k, v in row.items() if k not in ("polygon", "geocode")}
        clean["rings"] = rings
        out.append(clean)
    return out, unplaced


# ------------------------------------------------------------------ ECCC


def parse_eccc(data: Any, now: datetime | None = None) -> list[dict]:
    """Current Canadian alerts from the GeoMet ``weather-alerts`` collection, polygons included."""
    now = now or datetime.now(UTC)
    feats = data.get("features") if isinstance(data, Mapping) else None
    if not isinstance(feats, list):
        return []
    rows: list[dict] = []
    for f in feats:
        if not isinstance(f, Mapping):
            continue
        p = f.get("properties") or {}
        if not isinstance(p, Mapping) or str(p.get("status_en") or "") == "ended":
            continue
        expires = _parse_time(p.get("expiration_datetime"))
        if expires is not None and expires <= now:
            continue
        rings = _rings_from_geojson(f.get("geometry"))
        if not rings:
            continue
        colour = str(p.get("risk_colour_en") or "").lower()
        severity = ECCC_COLOURS.get(colour, "Minor")
        name = _text(p.get("alert_name_en"), 120)
        area = _text(p.get("feature_name_en"), 160)
        prov = str(p.get("province") or "")
        rows.append({
            "id": f"eccc:{f.get('id') or p.get('feature_id') or len(rows)}",
            "area": f"{area}, {prov}" if prov else area,
            "event": name[:1].upper() + name[1:] if name else "Weather alert",
            "headline": _text(p.get("alert_short_name_en"), 240),
            "description": _text(p.get("alert_text_en"), 1200),
            "severity": severity,
            "level": (f"{colour} {p.get('alert_type') or 'alert'}" if colour
                      else str(p.get("alert_type") or "statement")),
            "urgency": "",
            "certainty": _text(p.get("confidence_en"), 60),
            "onset": str(p.get("validity_datetime") or p.get("publication_datetime") or ""),
            "expires": str(p.get("expiration_datetime") or ""),
            "sender": "Environment and Climate Change Canada",
            "web": "https://weather.gc.ca/warnings/index_e.html",
            "country": "CA",
            "rings": rings,
            "source": SOURCE_ECCC,
        })
    return rows


# ------------------------------------------------------------------ JMA

#: JMA warning code -> (hazard, level); read from the jma.go.jp/bosai/warning page
#: script on 2026-11-24. Codes 20-22 are fog, dry air and avalanche here (the
#: same numbers mean flood levels only in JMA's separate river-flood table).
JMA_CODES: dict[str, tuple[str, int]] = {
    "02": ("wind_snow", 30), "03": ("rain", 30), "05": ("wind", 30), "06": ("snow", 30),
    "07": ("wave", 30), "08": ("tide", 30), "09": ("landslide", 30), "10": ("rain", 20),
    "12": ("snow", 20), "13": ("wind_snow", 20), "14": ("thunder", 20), "15": ("wind", 20),
    "16": ("wave", 20), "17": ("snow_melting", 20), "19": ("tide", 20), "20": ("fog", 20),
    "21": ("dry", 20), "22": ("avalanche", 20), "23": ("cold", 20), "24": ("frost", 20),
    "25": ("ice_accretion", 20), "26": ("snow_accretion", 20), "29": ("landslide", 20),
    "32": ("wind_snow", 50), "33": ("rain", 50), "35": ("wind", 50), "36": ("snow", 50),
    "37": ("wave", 50), "38": ("tide", 50), "39": ("landslide", 50), "43": ("rain", 40),
    "48": ("tide", 40), "49": ("landslide", 40),
}
JMA_HAZARDS = {
    "rain": "Heavy rain", "snow": "Heavy snow", "wind": "Wind", "wind_snow": "Snowstorm",
    "wave": "High waves", "tide": "Storm surge", "landslide": "Landslide",
    "thunder": "Thunderstorm", "snow_melting": "Snowmelt", "fog": "Dense fog", "dry": "Dry air",
    "avalanche": "Avalanche", "cold": "Low temperature", "frost": "Frost",
    "ice_accretion": "Ice accretion", "snow_accretion": "Snow accretion", "flood": "Flood",
}
#: Status words that mean "not in force".
JMA_OFF = {"解除", "発表警報・注意報はなし"}


def parse_jma(data: Any) -> tuple[list[dict], str | None]:
    """Warnings in force per JMA class10 area, newest report per area.

    Returns (rows with ``geocode`` ["JMA-<code>"], newest report time or None).
    Each row is one area; ``event`` names its highest kind and ``kinds`` lists all.
    """
    if not isinstance(data, list):
        return [], None
    latest: dict[str, tuple[str, str, list[Any]]] = {}
    newest = None
    for rec in data:
        if not isinstance(rec, Mapping):
            continue
        when = str(rec.get("reportDatetime") or "")
        if newest is None or when > newest:
            newest = when
        office = _text(rec.get("publishingOffice"), 60)
        raw_warning = rec.get("warning")
        warning: Mapping[str, Any] = raw_warning if isinstance(raw_warning, Mapping) else {}
        for item in warning.get("class10Items") or []:
            if not isinstance(item, Mapping) or not item.get("areaCode"):
                continue
            code = str(item["areaCode"])
            prev = latest.get(code)
            if prev is None or when >= prev[0]:
                latest[code] = (when, office, list(item.get("kinds") or []))
    rows: list[dict] = []
    for code, (when, office, kinds) in sorted(latest.items()):
        active: list[tuple[int, str]] = []
        for k in kinds:
            if not isinstance(k, Mapping) or str(k.get("status") or "") in JMA_OFF:
                continue
            spec = JMA_CODES.get(str(k.get("code") or ""))
            if spec is None:
                continue
            hazard, level = spec
            active.append((level, f"{JMA_HAZARDS.get(hazard, hazard)} {JMA_LEVELS[level][0]}"))
        if not active:
            continue
        active.sort(key=lambda t: (-t[0], t[1]))
        top_level, top_label = active[0]
        rows.append({
            "id": f"jma:{code}",
            "area": "",
            "event": top_label[:1].upper() + top_label[1:],
            "headline": "; ".join(dict.fromkeys(label for _, label in active)),
            "description": "",
            "severity": JMA_LEVELS[top_level][1],
            "level": f"{JMA_LEVELS[top_level][0]} (JMA level {top_level // 10})",
            "urgency": "",
            "certainty": "",
            "onset": when,
            "expires": "",
            "sender": f"Japan Meteorological Agency, {office}" if office
                      else "Japan Meteorological Agency",
            "web": f"https://www.jma.go.jp/bosai/warning/#area_type=class10s&area_code={code}"
                   "&lang=en",
            "country": "JP",
            "geocode": ["JMA-" + code],
            "polygon": None,
            "source": SOURCE_JMA,
        })
    return rows, newest


# ------------------------------------------------------------------ fetching

FetchFn = Callable[[str, float], Awaitable[Any]]


async def fetch_json(url: str, timeout_s: float = 30.0) -> Any:
    """GET ``url`` as JSON; raises on any failure so the caller can keep its last good answer."""
    async with httpx.AsyncClient(timeout=timeout_s, follow_redirects=True,
                                 headers={"User-Agent": USER_AGENT,
                                          "Accept": "application/json"}) as client:
        resp = await client.get(url)
        resp.raise_for_status()
        return resp.json()


class _Slot:
    """Last good answer of one source (or one MeteoAlarm country) and its last error."""

    def __init__(self) -> None:
        self.rows: list[dict] = []
        self.at: float | None = None  # monotonic time of the last good answer
        self.error: str | None = None
        self.newest: str | None = None
        self.tried: float | None = None  # monotonic time of the last attempt

    def reset(self) -> None:
        self.__init__()  # type: ignore[misc]


_meteoalarm: dict[str, _Slot] = {}
_sweep_task: asyncio.Task[None] | None = None
_sweep_started: float | None = None
_eccc = _Slot()
_jma = _Slot()


def clear_state() -> None:
    """Forget every cached answer (tests)."""
    global _sweep_task, _sweep_started
    if _sweep_task is not None and not _sweep_task.done():
        _sweep_task.cancel()
    _sweep_task = None
    _sweep_started = None
    _meteoalarm.clear()
    _eccc.reset()
    _jma.reset()


async def sweep_meteoalarm(countries: Iterable[str] | None = None) -> None:
    """Read every MeteoAlarm country feed once, one at a time."""
    for slug in countries or METEOALARM_COUNTRIES:
        iso = METEOALARM_COUNTRIES.get(slug, slug.upper()[:2])
        slot = _meteoalarm.setdefault(slug, _Slot())
        await hostthrottle.wait_turn(METEOALARM_HOST, METEOALARM_GAP_S)
        try:
            data = await fetch_json(METEOALARM_URL.format(country=slug), METEOALARM_TIMEOUT_S)
        except Exception as exc:  # noqa: BLE001 - any failure keeps the last good answer
            slot.error = f"{type(exc).__name__}"
            continue
        slot.rows = parse_meteoalarm(data, country=iso)
        slot.at = time.monotonic()
        slot.error = None


async def _meteoalarm_rows(now: datetime) -> tuple[list[dict], dict[str, Any]]:
    global _sweep_task, _sweep_started
    mono = time.monotonic()
    first = not any(s.at is not None for s in _meteoalarm.values())
    running = _sweep_task is not None and not _sweep_task.done()
    if not running and (_sweep_started is None or mono - _sweep_started >= METEOALARM_SWEEP_S):
        _sweep_started = mono
        _sweep_task = asyncio.create_task(sweep_meteoalarm())
        running = True
    if first and running and _sweep_task is not None:
        with contextlib.suppress(asyncio.TimeoutError, asyncio.CancelledError):
            await asyncio.wait_for(asyncio.shield(_sweep_task), FIRST_WAIT_S)
    rows: list[dict] = []
    loaded = failed = 0
    for slot in _meteoalarm.values():
        if slot.at is not None:
            loaded += 1
            for r in slot.rows:
                exp = _parse_time(r.get("expires"))
                if exp is None or exp > now:
                    rows.append(r)
        elif slot.error:
            failed += 1
    total = len(METEOALARM_COUNTRIES)
    sweeping = _sweep_task is not None and not _sweep_task.done()
    note = None
    if loaded < total:
        note = (f"MeteoAlarm: {loaded} of {total} countries loaded"
                + (f", {failed} did not answer" if failed else "")
                + ("; the rest are loading, one country at a time" if sweeping else ""))
    return rows, {"countries_loaded": loaded, "countries": total, "failed": failed,
                  "note": note}


async def _cached(slot: _Slot, url: str, ttl_s: float, timeout_s: float,
                  parse: Callable[[Any], list[dict]]) -> None:
    mono = time.monotonic()
    if slot.at is not None and mono - slot.at < ttl_s:
        return
    if slot.error and slot.tried is not None and mono - slot.tried < RETRY_S:
        return
    slot.tried = mono
    try:
        data = await fetch_json(url, timeout_s)
    except Exception as exc:  # noqa: BLE001
        slot.error = f"{type(exc).__name__}"
        return
    slot.rows = parse(data)
    slot.at = mono
    slot.error = None


def _parse_jma_rows(data: Any) -> list[dict]:
    rows, newest = parse_jma(data)
    _jma.newest = newest
    return rows


def _age_text(slot: _Slot) -> str:
    if slot.at is None:
        return ""
    mins = int((time.monotonic() - slot.at) // 60)
    return f"showing the answer from {mins} min ago" if mins >= 1 else "showing the last answer"


def _status(name: str, slot: _Slot, count: int) -> dict[str, Any]:
    out: dict[str, Any] = {"name": name, "count": count, "credit": CREDITS[name]}
    if slot.error:
        out["error"] = (f"{name} did not answer ({slot.error}); " + _age_text(slot)
                        if slot.at is not None else f"{name} did not answer ({slot.error})")
    return out


def merge_alerts(groups: Iterable[tuple[str, list[dict]]]) -> list[dict]:
    """Join per-source rows, worst first; every row keeps (or gets) its ``source``."""
    rows: list[dict] = []
    for source, items in groups:
        cap = MAX_ITEMS.get(source, 1000)
        ordered = sorted(items, key=lambda r: -severity_rank(str(r.get("severity") or "")))
        for r in ordered[:cap]:
            row = dict(r)
            row.setdefault("source", source)
            if not row.get("source"):
                row["source"] = source
            row["color"] = severity_colour(str(row.get("severity") or ""))
            rows.append(row)
    rows.sort(key=lambda r: -severity_rank(str(r.get("severity") or "")))
    return rows


async def world_alerts(now: datetime | None = None) -> dict[str, Any]:
    """MeteoAlarm, ECCC and JMA warnings in the NWS row shape, plus per-source status."""
    now = now or datetime.now(UTC)
    ma_rows, ma_state = await _meteoalarm_rows(now)
    await asyncio.gather(
        _cached(_eccc, ECCC_URL, ECCC_TTL_S, 30.0, lambda d: parse_eccc(d, now)),
        _cached(_jma, JMA_URL, JMA_TTL_S, 30.0, _parse_jma_rows),
    )
    db = load_areas()
    ma_placed, ma_unplaced = resolve_areas(ma_rows, db)
    jma_placed, _ = resolve_areas(_jma.rows, db)
    eccc_rows = [r for r in _eccc.rows
                 if (_parse_time(r.get("expires")) or now) >= now]

    ma_status: dict[str, Any] = {"name": SOURCE_METEOALARM, "count": len(ma_placed),
                                 "credit": CREDITS[SOURCE_METEOALARM],
                                 "countries_loaded": ma_state["countries_loaded"],
                                 "countries": ma_state["countries"]}
    if not ma_state["countries_loaded"] and ma_state["failed"]:
        ma_status["error"] = "MeteoAlarm did not answer for any country"
    notes = [ma_state["note"]] if ma_state["note"] else []
    if ma_unplaced:
        notes.append(f"MeteoAlarm: {ma_unplaced} areas have no known outline and are not drawn")
    jma_status = _status(SOURCE_JMA, _jma, len(jma_placed))
    newest = _parse_time(_jma.newest)
    if newest is not None and (now - newest).total_seconds() > JMA_STALE_S:
        jma_status["error"] = (f"JMA's newest report is from {_jma.newest}; its feed may "
                               "have moved, so Japan's warnings may be out of date")
    return {
        "alerts": merge_alerts([(SOURCE_METEOALARM, ma_placed), (SOURCE_ECCC, eccc_rows),
                                (SOURCE_JMA, jma_placed)]),
        "sources": [ma_status, _status(SOURCE_ECCC, _eccc, len(eccc_rows)), jma_status],
        "notes": notes,
    }
