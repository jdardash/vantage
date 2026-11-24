"""Areas of interest and a local digest of what happened in them.

An area of interest is a watch area rule (``sda.watch``, kind ``area``) saved with
``digest: true``. For each one the digest lists, since a given moment:

* conflict events (GeoConfirmed, verified against photo or video), earthquakes
  (USGS), fires (NASA FIRMS hotspots when the free key is set, NIFC perimeters,
  NASA EONET wildfires), internet outages (IODA, by country) and official weather
  warnings (NWS in the US, MeteoAlarm in Europe, ECCC in Canada, JMA in Japan, all
  through ``/api/weather-alerts``);
* aircraft and ships that entered the area, as the watch loop recorded them:
  military, emergency squawk, sanctioned, and the rest by kind;
* the change in this application's instability score (``sda.intel``, a heuristic)
  for each country the area touches, against the last reading at or before
  ``since``.

``build_digest(area, since, sources)`` is pure. ``gather_common`` reads the
caches the layers already fill (the feeds the watch loop and the intel country
card use), so a digest causes no request beyond theirs.

Nothing is sent anywhere. There is no mail, no post and no webhook in this
module: the digest is a page (``GET /api/digest``), the panel (static/js/digest.js)
and a Markdown file on this machine (``python -m sda.digest write`` writes
``digest-YYYY-MM-DD.md`` to ``SDA_DIGEST_DIR``). The readings behind the change
column are kept in ``digest-state.json`` in the same folder.

Person tracking stays out: aircraft whose owners opted out of tracking (PIA, LADD)
never reach the watch log, and an entry for one is dropped here as well. Conflict
events carry their title, place and link, never the actors or units.
"""

from __future__ import annotations

import argparse
import asyncio
import contextlib
import html
import json
import logging
import math
import os
import sys
import threading
import time
from collections.abc import Awaitable, Callable, Mapping, Sequence
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

from sda import watch

log = logging.getLogger(__name__)

DIGEST_DIR_ENV = "SDA_DIGEST_DIR"
STATE_NAME = "digest-state.json"

DEFAULT_WINDOW_S = 86400.0
MAX_WINDOW_S = 90 * 86400.0
ITEMS_PER_SOURCE = 50
SOURCE_TIMEOUT_S = 45.0
COUNTRY_GRID = 6

EVENT_SOURCES: tuple[str, ...] = ("conflict", "earthquake", "fire", "outage", "weather")
ENTRY_KINDS: tuple[str, ...] = ("military", "emergency", "sanctioned", "aircraft", "vessels")

SOURCE_TEXT = {
    "conflict": "Conflict events",
    "earthquake": "Earthquakes",
    "fire": "Fires",
    "outage": "Internet outages",
    "weather": "Weather warnings",
    "military": "Military aircraft in",
    "emergency": "Emergency squawks in",
    "sanctioned": "Sanctioned ships in",
    "aircraft": "Other aircraft in",
    "vessels": "Other ships in",
    "instability": "Instability score",
    "entries": "Aircraft and ships",
}

ITEM_TEXT = {
    "conflict": "conflict event", "earthquake": "earthquake", "fire": "fire",
    "outage": "internet outage", "weather": "weather warning", "military": "military aircraft",
    "emergency": "emergency squawk", "sanctioned": "sanctioned ship", "aircraft": "aircraft",
    "vessels": "ship",
}

LOCAL_NOTE = ("Written on this machine. Nothing is emailed or posted; the digest is this "
              "page, the panel and a file in SDA_DIGEST_DIR.")
NO_AREAS = ("No areas of interest yet. Tick IN DIGEST on a watch area in the digest panel, "
            "or add the current view there.")
CREDITS = (
    "Conflict: GeoConfirmed (geoconfirmed.org). Earthquakes: USGS. Fires: NASA FIRMS, NIFC, "
    "NASA EONET. Outages: IODA (Georgia Tech). Weather warnings: NOAA National Weather "
    "Service, MeteoAlarm (EUMETNET), Environment and Climate Change Canada and the Japan "
    "Meteorological Agency. Instability: this application's heuristic from GDELT, "
    "IODA, USGS, FIRMS, NWS and WHO, not a published index. Aircraft: adsb.lol (ODbL 1.0), "
    "OpenSky Network. Ships: AISStream."
)

# History thinning: (age below, one reading per bucket of this many seconds).
_THIN = ((86400.0, 600.0), (7 * 86400.0, 3600.0), (MAX_WINDOW_S, 86400.0))


# ---------------------------------------------------------------------------
# Small helpers
# ---------------------------------------------------------------------------


def _num(value: object) -> float | None:
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        return None
    out = float(value)
    return out if math.isfinite(out) else None


def _when(epoch: float | None) -> str:
    if epoch is None:
        return ""
    return datetime.fromtimestamp(epoch, tz=UTC).strftime("%Y-%m-%d %H:%M UTC")


def parse_since(text: str | None, now: float) -> float:
    """Epoch seconds from an ISO 8601 time or epoch seconds; empty means a day ago.

    ValueError says why when the text is not a time, or is in the future. A time
    more than 90 days back is held to 90 days.
    """
    raw = (text or "").strip()
    if not raw:
        return now - DEFAULT_WINDOW_S
    value: float | None = None
    with contextlib.suppress(ValueError):
        value = float(raw)
        if value > 1e11:  # milliseconds, as a browser's Date.now() gives
            value /= 1000.0
    if value is None:
        try:
            stamp = datetime.fromisoformat(raw.replace("Z", "+00:00").replace(" ", "T"))
        except ValueError as exc:
            raise ValueError("since must be an ISO 8601 time such as 2026-11-24T08:00:00Z, "
                             "or epoch seconds.") from exc
        if stamp.tzinfo is None:
            stamp = stamp.replace(tzinfo=UTC)
        value = stamp.timestamp()
    if not math.isfinite(value):
        raise ValueError("since must be a finite time.")
    if value > now + 60.0:
        raise ValueError("since is in the future.")
    return max(value, now - MAX_WINDOW_S)


def is_area_of_interest(rule: Mapping[str, Any]) -> bool:
    return rule.get("kind") == "area" and bool(rule.get("digest"))


def areas_of_interest(rules: Sequence[Mapping[str, Any]]) -> list[dict[str, Any]]:
    return [dict(r) for r in rules if is_area_of_interest(r)]


def _ring(polygon: object) -> list[tuple[float, float]]:
    out: list[tuple[float, float]] = []
    if not isinstance(polygon, (list, tuple)):
        return out
    for p in polygon:
        if isinstance(p, (list, tuple)) and len(p) >= 2:
            lon, lat = _num(p[0]), _num(p[1])
            if lon is not None and lat is not None:
                out.append((lon, lat))
    return out


def _bbox(ring: Sequence[tuple[float, float]]) -> tuple[float, float, float, float]:
    xs = [p[0] for p in ring]
    ys = [p[1] for p in ring]
    return min(xs), min(ys), max(xs), max(ys)


def _rings_overlap(area: Sequence[tuple[float, float]],
                   other: Sequence[tuple[float, float]]) -> bool:
    """True when either ring has a vertex inside the other (bounding boxes first).

    Two shapes that cross only along their edges, with no vertex inside the other,
    are missed; warning polygons and areas drawn by hand rarely do that.
    """
    if len(area) < 3 or len(other) < 3:
        return False
    a, b = _bbox(area), _bbox(other)
    if a[2] - a[0] <= 180.0 and b[2] - b[0] <= 180.0 and (
            a[0] > b[2] or b[0] > a[2] or a[1] > b[3] or b[1] > a[3]):
        return False
    if any(watch.point_in_polygon(lon, lat, area) for lon, lat in other):
        return True
    return any(watch.point_in_polygon(lon, lat, other) for lon, lat in area)


def sample_points(polygon: object, grid: int = COUNTRY_GRID) -> list[tuple[float, float]]:
    """(lat, lon) points that stand for an area: its corners, centre and an inner grid."""
    ring = _ring(polygon)
    if len(ring) < 3:
        return []
    pts = [(lat, lon) for lon, lat in ring]
    west, south, east, north = _bbox(ring)
    pts.append(((south + north) / 2, (west + east) / 2))
    for i in range(grid):
        for j in range(grid):
            lon = west + (east - west) * (i + 0.5) / grid
            lat = south + (north - south) * (j + 0.5) / grid
            if watch.point_in_polygon(lon, lat, ring):
                pts.append((lat, lon))
    return pts


# ---------------------------------------------------------------------------
# The digest (pure)
# ---------------------------------------------------------------------------


def classify_entry(entry: Mapping[str, Any], rule: Mapping[str, Any]) -> str | None:
    """Which count a watch enter event goes to, or None (a private aircraft, a summary)."""
    if entry.get("private"):
        return None
    key = str(entry.get("key") or "")
    label = str(entry.get("label") or "")
    flt = str(rule.get("filter") or "any")
    if key.startswith("ac:"):
        if "squawking" in label or flt == "emergency":
            return "emergency"
        if entry.get("military") or flt == "military":
            return "military"
        return "aircraft"
    if key.startswith("ship:"):
        if "on a sanctions list" in label or flt == "sanctioned":
            return "sanctioned"
        return "vessels"
    return None


def _event_in_area(ev: Mapping[str, Any], ring: Sequence[tuple[float, float]],
                   countries: Mapping[str, str]) -> bool:
    if ev.get("source") == "outage":
        return str(ev.get("iso3") or "") in countries
    rings = [_ring(r) for r in ev.get("rings") or []]
    rings = [r for r in rings if len(r) >= 3]
    if rings:
        return any(_rings_overlap(ring, r) for r in rings)
    lat, lon = _num(ev.get("lat")), _num(ev.get("lon"))
    return lat is not None and lon is not None and watch.point_in_polygon(lon, lat, ring)


def baseline(history: Sequence[Mapping[str, Any]], since: float) -> dict[str, Any] | None:
    """The last reading taken at or before ``since``, or None."""
    best: Mapping[str, Any] | None = None
    for reading in history:
        t = _num(reading.get("t"))
        if t is None or t > since:
            continue
        if best is None or t > float(best["t"]):
            best = reading
    return dict(best) if best is not None else None


def _source_ok(status: Mapping[str, Any], name: str) -> bool:
    entry = status.get(name)
    return bool(isinstance(entry, Mapping) and entry.get("ok"))


def _score_text(name: str, now_v: float, level: str, before: float | None,
                base_when: str) -> str:
    head = f"{name} instability {now_v:.1f}" + (f" ({level})" if level else "")
    if before is None:
        return head + ", no earlier reading to compare with"
    delta = round(now_v - before, 1)
    if abs(delta) < 0.1:
        return head + f", unchanged since {base_when}"
    word = "up" if delta > 0 else "down"
    return head + f", {word} {abs(delta):.1f} from {before:.1f} since {base_when}"


def build_digest(area: Mapping[str, Any], since: float,
                 sources: Mapping[str, Any]) -> dict[str, Any]:
    """What happened in one area of interest since ``since``: counts, items, changes.

    ``sources`` holds ``now``; ``events`` (dicts with ``source``, ``id``, ``title``,
    ``lat``/``lon`` or ``rings`` or, for outages, ``iso3``, a ``time`` for
    instantaneous ones and ``lasting`` for those that last); ``entries`` (the watch
    log's enter events for this area, each optionally marked ``military`` or
    ``private``); ``countries`` ({iso3: name} the area touches); ``scores``
    ({iso3: {score, level}}); ``history`` (earlier readings); ``status``
    ({source: {ok, note}}). Nothing here reads a clock or the network.
    """
    now = float(sources.get("now") or 0.0)
    ring = _ring(area.get("polygon"))
    countries: Mapping[str, str] = sources.get("countries") or {}
    status: Mapping[str, Any] = sources.get("status") or {}
    base = baseline(sources.get("history") or [], since)
    base_lasting: Mapping[str, Any] = (base or {}).get("lasting") or {}
    base_when = _when(_num((base or {}).get("t")))

    counts: dict[str, int] = {k: 0 for k in EVENT_SOURCES + ENTRY_KINDS}
    by_source: dict[str, list[dict[str, Any]]] = {}
    lasting_now: dict[str, str] = {}
    for ev in sources.get("events") or []:
        src = str(ev.get("source") or "")
        if src not in EVENT_SOURCES or not _event_in_area(ev, ring, countries):
            continue
        key = f"{src}:{ev.get('id')}"
        t = _num(ev.get("time"))
        lasting = bool(ev.get("lasting"))
        if lasting:
            lasting_now[key] = str(ev.get("title") or "")
            new: bool | None = (key not in base_lasting) if base is not None else None
        else:
            if t is None or t < since or t > now + 60.0:
                continue
            new = True
        counts[src] += 1
        by_source.setdefault(src, []).append({
            "kind": "event", "source": src, "key": key, "title": str(ev.get("title") or src),
            "lat": _num(ev.get("lat")), "lon": _num(ev.get("lon")), "t": t,
            "time": _when(t)[:10] if ev.get("day") else _when(t), "lasting": lasting, "new": new,
            "url": str(ev.get("url") or ""), "detail": str(ev.get("detail") or ""),
        })

    summarised = 0
    for entry in sources.get("entries") or []:
        if entry.get("rule_id") not in (None, area.get("id")):
            continue
        if entry.get("transition") not in (None, "enter"):
            continue
        t = _num(entry.get("t"))
        if t is None or t < since or t > now + 60.0:
            continue
        if str(entry.get("key") or "") == "more":
            summarised += 1
            continue
        kind = classify_entry(entry, area)
        if kind is None:
            continue
        counts[kind] += 1
        by_source.setdefault(kind, []).append({
            "kind": "entry", "source": kind, "key": str(entry.get("key") or ""),
            "title": str(entry.get("label") or ""), "lat": _num(entry.get("lat")),
            "lon": _num(entry.get("lon")), "t": t, "time": _when(t), "lasting": False,
            "new": True, "url": "", "detail": "entered the area",
        })

    items: list[dict[str, Any]] = []
    notes: list[str] = []
    for src, rows in by_source.items():
        rows.sort(key=lambda r: (r["t"] is not None, r["t"] or 0.0), reverse=True)
        items.extend(rows[:ITEMS_PER_SOURCE])
        if len(rows) > ITEMS_PER_SOURCE:
            notes.append(f"{SOURCE_TEXT.get(src, src)}: {len(rows) - ITEMS_PER_SOURCE} more "
                         f"not listed (all {len(rows)} are counted).")
    items.sort(key=lambda r: (r["t"] is not None, r["t"] or 0.0), reverse=True)
    if summarised:
        notes.append("The watch loop held back some entries when many arrived at once; "
                     "see the watch panel's alerts.")

    changes: list[dict[str, Any]] = []
    scores: Mapping[str, Any] = sources.get("scores") or {}
    reading_scores: dict[str, float] = {}
    for iso3, name in sorted(countries.items(), key=lambda kv: kv[1]):
        sc = scores.get(iso3) or {}
        now_v = _num(sc.get("score"))
        if now_v is None:
            continue
        reading_scores[iso3] = now_v
        before = _num(((base or {}).get("scores") or {}).get(iso3))
        delta = None if before is None else round(now_v - before, 1)
        level = str(sc.get("level") or "")
        changes.append({"what": "instability", "iso3": iso3, "country": name,
                        "from": before, "to": now_v, "delta": delta, "level": level,
                        "text": _score_text(name, now_v, level, before, base_when)})
    if base is not None:
        for key, title in lasting_now.items():
            if key not in base_lasting:
                changes.append({"what": "started", "key": key, "source": key.split(":")[0],
                                "text": f"Started: {title}"})
        for key, title in base_lasting.items():
            src = key.split(":")[0]
            if key in lasting_now or not _source_ok(status, src):
                continue  # still there, or its feed is down: no news is not an end
            changes.append({"what": "ended", "key": key, "source": src,
                            "text": f"Ended: {title}"})
    else:
        notes.append("No earlier reading for this area yet, so nothing can be called new or "
                     "ended; the next digest compares against this one.")

    for name, entry in sorted(status.items()):
        if isinstance(entry, Mapping) and not entry.get("ok"):
            text = str(entry.get("note") or "did not answer")
            notes.append(f"{SOURCE_TEXT.get(name, name)}: {text}")

    counts["total"] = sum(counts[k] for k in EVENT_SOURCES + ENTRY_KINDS)
    return {
        "area": {"id": area.get("id"), "label": area.get("label") or watch.describe(area),
                 "filter": area.get("filter"), "polygon": area.get("polygon") or []},
        "since": watch.iso(since), "until": watch.iso(now),
        "baseline": watch.iso(float(base["t"])) if base is not None else None,
        "counts": counts,
        "items": items,
        "changes": changes,
        "countries": [{"iso3": k, "name": v} for k, v in sorted(countries.items())],
        "status": dict(status),
        "notes": notes,
        "reading": {"t": now, "scores": reading_scores, "lasting": lasting_now},
    }


def thin_history(history: Sequence[Mapping[str, Any]], now: float) -> list[dict[str, Any]]:
    """Readings kept: one per 10 min for a day, per hour for a week, per day to 90 days."""
    keep: dict[tuple[int, int], dict[str, Any]] = {}
    for reading in history:
        t = _num(reading.get("t"))
        if t is None:
            continue
        age = now - t
        for cls, (limit, bucket) in enumerate(_THIN):
            if age < limit:
                slot = (cls, math.floor(t / bucket))
                held = keep.get(slot)
                if held is None or t > float(held["t"]):
                    keep[slot] = dict(reading)
                break
    return sorted(keep.values(), key=lambda r: float(r["t"]))


# ---------------------------------------------------------------------------
# Local files: readings and the written digest
# ---------------------------------------------------------------------------


def digest_dir() -> Path:
    """SDA_DIGEST_DIR, else the user cache dir (``%LOCALAPPDATA%/sda/digest`` on Windows)."""
    configured = os.environ.get(DIGEST_DIR_ENV, "").strip()
    if configured:
        return Path(configured).expanduser()
    local = os.environ.get("LOCALAPPDATA", "").strip()
    if local:
        return Path(local) / "sda" / "digest"
    xdg = os.environ.get("XDG_CACHE_HOME", "").strip()
    base = Path(xdg) if xdg else Path.home() / ".cache"
    return base / "sda" / "digest"


_STATE_LOCK = threading.Lock()


def _read_state(path: Path) -> dict[str, Any]:
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {"areas": {}}
    if not isinstance(data, dict) or not isinstance(data.get("areas"), dict):
        return {"areas": {}}
    return data


def load_history(area_id: str, folder: Path | None = None) -> list[dict[str, Any]]:
    path = (folder or digest_dir()) / STATE_NAME
    with _STATE_LOCK:
        rows = _read_state(path)["areas"].get(area_id)
    return [r for r in rows if isinstance(r, dict)] if isinstance(rows, list) else []


def record_readings(readings: Mapping[str, Mapping[str, Any]], now: float,
                    keep_ids: Sequence[str] | None = None, folder: Path | None = None) -> str:
    """Add one reading per area and thin each history. Returns an error sentence or ''."""
    path = (folder or digest_dir()) / STATE_NAME
    with _STATE_LOCK:
        data = _read_state(path)
        areas: dict[str, Any] = data["areas"]
        if keep_ids is not None:
            areas = {k: v for k, v in areas.items() if k in set(keep_ids)}
        for area_id, reading in readings.items():
            rows = [r for r in areas.get(area_id) or [] if isinstance(r, dict)]
            areas[area_id] = thin_history(rows + [dict(reading)], now)
        try:
            path.parent.mkdir(parents=True, exist_ok=True)
            tmp = path.with_suffix(".tmp")
            tmp.write_text(json.dumps({"version": 1, "areas": areas}, separators=(",", ":")),
                           encoding="utf-8")
            tmp.replace(path)
        except OSError as exc:
            return f"The digest readings could not be saved: {exc.strerror or exc}."
    return ""


def write_digest_file(text: str, now: float, folder: Path | None = None) -> Path:
    """Write ``digest-YYYY-MM-DD.md`` (UTC date) here; a later one that day replaces it."""
    target = folder or digest_dir()
    target.mkdir(parents=True, exist_ok=True)
    day = datetime.fromtimestamp(now, tz=UTC).strftime("%Y-%m-%d")
    path = target / f"digest-{day}.md"
    tmp = path.with_suffix(".md.tmp")
    tmp.write_text(text, encoding="utf-8")
    tmp.replace(path)
    return path


# ---------------------------------------------------------------------------
# Rendering: Markdown for the file, HTML for the page
# ---------------------------------------------------------------------------


def _count_line(counts: Mapping[str, int]) -> str:
    parts = [f"{SOURCE_TEXT[k].replace(' in', '').lower()} {counts.get(k, 0)}"
             for k in EVENT_SOURCES + ENTRY_KINDS if counts.get(k)]
    return ", ".join(parts) if parts else "nothing recorded"


def _item_line(item: Mapping[str, Any]) -> str:
    when = item.get("time") or ("ongoing" if item.get("lasting") else "")
    tag = " (new)" if item.get("new") and item.get("lasting") else ""
    src = ITEM_TEXT.get(str(item.get("source")), str(item.get("source")))
    return f"{when}, {src}: {item.get('title')}{tag}".lstrip(", ")


def render_markdown(report: Mapping[str, Any]) -> str:
    until = str(report.get("until") or "")
    lines = [f"# Vantage digest, {until[:10]}", "",
             f"From {report.get('since')} to {until}. {LOCAL_NOTE}", ""]
    if not report.get("areas"):
        lines += [NO_AREAS, ""]
    for d in report.get("areas") or []:
        lines += [f"## {d['area']['label']}", "", f"Counts: {_count_line(d['counts'])}.", ""]
        if d["changes"]:
            lines += ["### Changes", ""] + [f"- {c['text']}" for c in d["changes"]] + [""]
        lines += ["### What happened", ""]
        lines += [f"- {_item_line(i)}" + (f" <{i['url']}>" if i.get("url") else "")
                  for i in d["items"]] or ["- Nothing in this window."]
        lines.append("")
        if d["notes"]:
            lines += ["### Notes", ""] + [f"- {n}" for n in d["notes"]] + [""]
    lines += [f"Sources: {CREDITS}", ""]
    return "\n".join(lines)


_PAGE_CSS = """
body{background:#05080a;color:#ffb000;font:13px/1.5 Consolas,Menlo,monospace;margin:0;padding:24px}
h1{font-size:18px;letter-spacing:2px;margin:0 0 4px}h2{font-size:15px;margin:28px 0 6px;
border-top:1px solid #3a2a00;padding-top:12px}h3{font-size:12px;letter-spacing:1px;color:#b07a00;
margin:14px 0 4px}.sub{color:#9a7000;font-size:12px}.tiles{display:flex;flex-wrap:wrap;gap:6px}
.tile{border:1px solid #3a2a00;padding:6px 10px;min-width:110px}
.tile b{display:block;font-size:20px}.tile.zero{opacity:.45}ul{margin:4px 0;padding-left:18px}
li{margin:2px 0}a{color:#ffd27a}
.new{color:#4dd27a}.notes li{color:#9a7000}footer{margin-top:28px;color:#7a5500;font-size:11px}
"""


def render_html(report: Mapping[str, Any]) -> str:
    esc = html.escape
    out = ["<!doctype html><html lang='en'><head><meta charset='utf-8'>",
           "<meta name='viewport' content='width=device-width,initial-scale=1'>",
           "<title>Vantage digest</title>", f"<style>{_PAGE_CSS}</style></head><body>",
           "<h1>VANTAGE DIGEST</h1>",
           f"<div class='sub'>From {esc(str(report.get('since')))} to "
           f"{esc(str(report.get('until')))}. {esc(LOCAL_NOTE)}</div>"]
    if not report.get("areas"):
        out.append(f"<p>{esc(NO_AREAS)}</p>")
    for d in report.get("areas") or []:
        out.append(f"<h2>{esc(str(d['area']['label']))}</h2>")
        if d["countries"]:
            names = ", ".join(c["name"] for c in d["countries"])
            out.append(f"<div class='sub'>Touches {esc(names)}</div>")
        out.append("<div class='tiles'>")
        for k in EVENT_SOURCES + ENTRY_KINDS:
            n = int(d["counts"].get(k, 0))
            label = SOURCE_TEXT[k].replace(" in", "")
            out.append(f"<div class='tile{' zero' if not n else ''}'><b>{n}</b>"
                       f"{esc(label)}</div>")
        out.append("</div>")
        if d["changes"]:
            out.append("<h3>CHANGES</h3><ul>")
            out += [f"<li>{esc(c['text'])}</li>" for c in d["changes"]]
            out.append("</ul>")
        out.append("<h3>WHAT HAPPENED</h3><ul>")
        if not d["items"]:
            out.append("<li>Nothing in this window.</li>")
        for i in d["items"]:
            text = esc(_item_line(i))
            if i.get("url", "").startswith("https://"):
                text = f"<a href='{esc(i['url'])}' rel='noopener noreferrer'>{text}</a>"
            mark = " <span class='new'>NEW</span>" if i.get("new") and i.get("lasting") else ""
            out.append(f"<li>{text}{mark}</li>")
        out.append("</ul>")
        if d["notes"]:
            out.append("<h3>NOTES</h3><ul class='notes'>")
            out += [f"<li>{esc(n)}</li>" for n in d["notes"]]
            out.append("</ul>")
    out.append(f"<footer>{esc(CREDITS)}</footer></body></html>")
    return "".join(out)


# ---------------------------------------------------------------------------
# Gathering (reads the layers' caches)
# ---------------------------------------------------------------------------


async def _guard(name: str, status: dict[str, Any],
                 make: Callable[[], Awaitable[Any]]) -> Any:
    try:
        # shielded: a slow feed is left to finish for the layer that shares its cache
        return await asyncio.wait_for(asyncio.shield(asyncio.ensure_future(make())),
                                      SOURCE_TIMEOUT_S)
    except Exception as exc:
        status[name] = {"ok": False, "note": f"did not answer ({exc.__class__.__name__})."}
        return None


def _epoch(text: object, fmt: str) -> float | None:
    try:
        return datetime.strptime(str(text), fmt).replace(tzinfo=UTC).timestamp()
    except ValueError:
        return None


def _flat_rings(rings: object) -> list[list[list[float]]]:
    """NWS rings come flat ([lon, lat, lon, lat, ...]); make them [[lon, lat], ...]."""
    out: list[list[list[float]]] = []
    for flat in rings if isinstance(rings, list) else []:
        vals = [_num(v) for v in flat] if isinstance(flat, list) else []
        nums = [v for v in vals if v is not None]
        pts = [[nums[i], nums[i + 1]] for i in range(0, len(nums) - 1, 2)]
        if len(pts) >= 3:
            out.append(pts)
    return out


async def _quakes(events: list[dict[str, Any]], status: dict[str, Any]) -> None:
    from sda import intel

    got = await _guard("earthquake", status, intel._quakes)
    if got is None:
        return
    rows, err = got
    for q in rows:
        events.append({"source": "earthquake", "id": q.get("id"), "lat": q.get("lat"),
                       "lon": q.get("lon"), "time": _epoch(q.get("time"), "%Y-%m-%d %H:%M UTC"),
                       "title": q.get("title") or f"M{q.get('magnitude')} earthquake",
                       "url": q.get("url") or ""})
    status["earthquake"] = {"ok": bool(rows) or not err, "note": err}


async def _conflict(events: list[dict[str, Any]], status: dict[str, Any]) -> None:
    from sda import conflict

    got = await _guard("conflict", status, conflict.geoconfirmed_events)
    if got is None:
        return
    for e in got.get("events") or []:
        t = _epoch(e.get("date"), "%Y-%m-%d")
        if t is None:
            continue
        title = e.get("title") or e.get("place") or "Verified event"
        place = e.get("place") or ""
        # GeoConfirmed dates events by day: placed at noon, shown as the date only.
        events.append({"source": "conflict", "id": e.get("id"), "lat": e.get("lat"),
                       "lon": e.get("lon"), "time": t + 43200.0, "day": True,
                       "title": f"{e.get('conflict_name') or 'Conflict'}: {title}"
                                + (f" ({place})" if place and place != title else ""),
                       "url": e.get("url") or ""})
    err = str(got.get("error") or "")
    status["conflict"] = {"ok": not err, "note": err or (
        "GeoConfirmed copy is stale; refreshing." if got.get("stale") else "")}


async def _fires(events: list[dict[str, Any]], status: dict[str, Any],
                 snap: Mapping[str, Any] | None) -> None:
    from sda import backcountry, intel

    notes: list[str] = []
    ok = False
    for p in (snap or {}).get("points") or []:
        if p.get("kind") != "fire":
            continue
        t = _epoch(p.get("time"), "%Y-%m-%dT%H:%M:%SZ")
        events.append({"source": "fire", "id": f"firms:{p.get('lat')},{p.get('lon')},{t}",
                       "lat": p.get("lat"), "lon": p.get("lon"), "time": t,
                       "title": f"Hotspot ({p.get('label') or 'FIRMS'})"})
    firms = ((snap or {}).get("sources") or {}).get("fires") or {}
    if firms.get("ok"):
        ok = True
    elif firms.get("note"):
        notes.append(str(firms["note"]))
    got = await _guard("fire", status, backcountry.fires_current)
    if got is not None:
        for f in got.get("features") or []:
            props = f.get("properties") or {}
            rings = watch._rings_of(f.get("geometry"))
            if rings:
                events.append({"source": "fire", "id": f"nifc:{props.get('id')}",
                               "rings": rings, "lasting": True,
                               "title": f"{props.get('name') or 'Wildfire'} perimeter (NIFC)"})
        ok = ok or not got.get("error")
    eonet = await _guard("fire", status, intel._eonet_events)
    if eonet is not None:
        rows, err = eonet
        for e in rows:
            cats = [getattr(c, "title", "") for c in getattr(e, "categories", None) or []]
            point = getattr(e, "point", None)
            if "Wildfires" not in cats or not point:
                continue
            events.append({"source": "fire", "id": f"eonet:{getattr(e, 'id', '')}",
                           "lat": float(point[1]), "lon": float(point[0]), "lasting": True,
                           "title": f"{getattr(e, 'title', 'Wildfire')} (EONET)"})
        ok = ok or not err
    status["fire"] = {"ok": ok, "note": "" if ok else " ".join(notes) or "no fire feed answered"}


async def _weather(events: list[dict[str, Any]], status: dict[str, Any]) -> None:
    from sda.routes import worldview

    got = await _guard("weather", status, worldview.proxy_weather_alerts)
    if got is None:
        return
    for a in got.get("alerts") or []:
        rings = _flat_rings(a.get("rings"))
        if not rings:
            continue
        sev = str(a.get("severity") or "")
        events.append({"source": "weather", "id": a.get("id"), "rings": rings, "lasting": True,
                       "title": str(a.get("headline") or a.get("event") or "Weather warning")
                                + (f" [{sev}]" if sev else "")})
    err = str(got.get("error") or "")
    status["weather"] = {"ok": not err, "note": err}


def _outages(events: list[dict[str, Any]], status: dict[str, Any],
             snap: Mapping[str, Any] | None) -> None:
    if snap is None:
        status["outage"] = {"ok": False, "note": "country borders are not loaded yet."}
        return
    for iso3, agg in (snap.get("outages") or {}).items():
        if agg.get("ongoing") is False:
            continue
        srcs = ", ".join(agg.get("datasources") or [])
        events.append({"source": "outage", "id": iso3, "iso3": iso3, "lasting": True,
                       "title": f"Internet outage in {agg.get('name') or iso3}"
                                + (f" ({srcs})" if srcs else ""),
                       "url": agg.get("url") or ""})
    ioda = (snap.get("sources") or {}).get("ioda") or {}
    status["outage"] = {"ok": bool(ioda.get("ok")), "note": str(ioda.get("note") or "")}


async def gather_common(now: float) -> dict[str, Any]:
    """Every feed once, for all areas: events, instability scores and source health."""
    from sda import intel

    status: dict[str, Any] = {}
    events: list[dict[str, Any]] = []
    snap = await _guard("instability", status, intel.snapshot)
    index = await _guard("instability", status, intel.get_index)
    await asyncio.gather(_quakes(events, status), _conflict(events, status),
                         _fires(events, status, snap), _weather(events, status))
    _outages(events, status, snap)
    if snap is not None:
        status["instability"] = {"ok": True, "note": ""}
    elif "instability" not in status:
        status["instability"] = {"ok": False, "note": "country borders are not loaded yet."}
    return {"now": now, "events": events, "scores": (snap or {}).get("scores") or {},
            "index": index, "status": status}


def area_countries(index: Any, polygon: object) -> dict[str, str]:
    """{iso3: name} of the countries an area's sample points fall in."""
    out: dict[str, str] = {}
    if index is None:
        return out
    for lat, lon in sample_points(polygon):
        with contextlib.suppress(Exception):
            c = index.locate(lat, lon, memo=True)
            if c is not None and c.iso3:
                out[c.iso3] = c.name
    return out


def area_entries(area_id: str, since: float) -> list[dict[str, Any]]:
    """The watch log's enter events for one area, marked military or private by hex."""
    from sda import aviation

    store = watch.get_store()
    rows = [e for e in store.events_since(0, watch.EVENT_LOG_MAX)
            if e.get("rule_id") == area_id and e.get("transition") == "enter"
            and float(e.get("t") or 0) >= since]
    known = aviation.state().store
    out = []
    for e in rows:
        row = dict(e)
        key = str(row.get("key") or "")
        if key.startswith("ac:"):
            rec = known.get(key[3:]) or {}
            row["military"] = bool(rec.get("military"))
            row["private"] = bool(rec) and (rec.get("private") is True
                                            or aviation.is_private(rec))
        out.append(row)
    return out


async def digest_report(since: float, now: float | None = None, area_id: str | None = None,
                        record: bool = True) -> dict[str, Any]:
    """The digest of every area of interest (or one), with readings recorded locally."""
    moment = time.time() if now is None else now
    store = watch.get_store()
    all_areas = areas_of_interest(store.list_rules())
    areas = [a for a in all_areas if area_id is None or a["id"] == area_id]
    report: dict[str, Any] = {
        "since": watch.iso(since), "until": watch.iso(moment), "areas": [],
        "count": len(areas), "local_note": LOCAL_NOTE, "credits": CREDITS,
        "dir": str(digest_dir()), "notes": [] if all_areas else [NO_AREAS],
        "watch_persistent": store.persistent,
    }
    if not store.persistent:
        report["notes"].append("Aircraft and ship entries come from the watch log, which lasts "
                               "until the server stops unless SDA_WATCH_FILE is set.")
    if not areas:
        return report
    common = await gather_common(moment)
    readings: dict[str, dict[str, Any]] = {}
    for area in areas:
        countries = await asyncio.to_thread(area_countries, common["index"], area["polygon"])
        sources = {**common, "countries": countries,
                   "entries": area_entries(area["id"], since),
                   "history": load_history(area["id"])}
        sources["status"] = {**common["status"], "entries": {"ok": True, "note": ""}}
        d = build_digest(area, since, sources)
        readings[area["id"]] = d.pop("reading")
        report["areas"].append(d)
    if record:
        err = record_readings(readings, moment, keep_ids=[a["id"] for a in all_areas])
        if err:
            report["notes"].append(err)
    return report


# ---------------------------------------------------------------------------
# Command line: python -m sda.digest write
# ---------------------------------------------------------------------------


def main(argv: Sequence[str] | None = None) -> int:
    parser = argparse.ArgumentParser(prog="python -m sda.digest",
                                     description="Write the area-of-interest digest locally.")
    sub = parser.add_subparsers(dest="command", required=True)
    w = sub.add_parser("write", help="write digest-YYYY-MM-DD.md to SDA_DIGEST_DIR")
    w.add_argument("--since", default="", help="ISO 8601 time or epoch seconds")
    w.add_argument("--hours", type=float, default=None, help="look back this many hours")
    args = parser.parse_args(argv)
    now = time.time()
    try:
        since = (now - args.hours * 3600.0 if args.hours is not None
                 else parse_since(args.since, now))
        since = max(since, now - MAX_WINDOW_S)
    except ValueError as exc:
        print(f"digest: {exc}", file=sys.stderr)
        return 2
    report = asyncio.run(digest_report(since, now))
    try:
        path = write_digest_file(render_markdown(report), now)
    except OSError as exc:
        print(f"digest: could not write to {digest_dir()}: {exc.strerror or exc}",
              file=sys.stderr)
        return 1
    print(f"Wrote {path} ({report['count']} area(s) of interest). Nothing was sent.")
    return 0


__all__ = [
    "CREDITS", "LOCAL_NOTE", "NO_AREAS", "area_countries", "areas_of_interest", "baseline",
    "build_digest", "classify_entry", "digest_dir", "digest_report", "gather_common",
    "is_area_of_interest", "load_history", "main", "parse_since", "record_readings",
    "render_html", "render_markdown", "sample_points", "thin_history", "write_digest_file",
]


if __name__ == "__main__":
    raise SystemExit(main())
