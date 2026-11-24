"""Aviation weather for the globe: METAR, TAF, SIGMET, AIRMET, G-AIRMET, TFRs, NAT tracks.

Sources, all US government and public domain:

* aviationweather.gov (NOAA Aviation Weather Center). METARs and TAFs come from
  its bulk cache files (``/data/cache/metars.cache.csv.gz``, every station in the
  world, rebuilt each minute; ``tafs.cache.xml.gz`` likewise), so the whole world
  costs one request per refresh whatever the view. SIGMETs and AIRMETs
  (``/api/data/airsigmet``), international SIGMETs with their FIR names
  (``isigmet``) and graphical AIRMETs (``gairmet``: turbulence, icing, IFR,
  mountain obscuration, freezing level, low-level wind shear) come from the
  Data API. The AWC asks for no more than one request a minute per product;
  every product here is cached for at least five minutes and never asked
  again inside a minute, even after a failure.
* tfr.faa.gov: the active TFR list (``/tfrapi/exportTfrList``), their shapes
  from the site's own WFS layer (``TFR:V_TFR_LOC``), and per NOTAM the XNOTAM
  detail file for floors, ceilings and times. Detail files are fetched one at a
  time through ``hostthrottle`` and kept for six hours.
* FAA NOTAM Search (nms.aim.faa.gov ``/datanat/nat.json``): the North Atlantic
  Organised Track System messages from Gander and Shanwick, parsed into tracks.
  Named entry and exit fixes have no coordinates in the message, so a track is
  drawn through its oceanic latitude and longitude points and the card names
  the fixes.

When a source fails the last good copy is served with its age and a sentence
saying what failed; with no copy yet, the sentence alone. Nothing here raises
to the route. Coordinates are geodetic degrees, heights feet as the sources
publish them, times UTC.
"""

from __future__ import annotations

import asyncio
import csv
import gzip
import json
import math
import re
import time
import xml.etree.ElementTree as ET
from collections.abc import Awaitable, Callable, Iterable, Mapping
from dataclasses import dataclass
from datetime import UTC, datetime
from typing import Any

import httpx

from sda import hostthrottle

USER_AGENT = "vantage/0.2 (worldview aviation weather)"

AWC_HOST = "aviationweather.gov"
AWC_CACHE = "https://aviationweather.gov/data/cache"
AWC_API = "https://aviationweather.gov/api/data"
METAR_CACHE_URL = f"{AWC_CACHE}/metars.cache.csv.gz"
TAF_CACHE_URL = f"{AWC_CACHE}/tafs.cache.xml.gz"
AIRSIGMET_URL = f"{AWC_API}/airsigmet?format=json"
ISIGMET_URL = f"{AWC_API}/isigmet?format=json"
GAIRMET_URL = f"{AWC_API}/gairmet?format=json"

TFR_HOST = "tfr.faa.gov"
TFR_LIST_URL = "https://tfr.faa.gov/tfrapi/exportTfrList"
TFR_SHAPES_URL = (
    "https://tfr.faa.gov/geoserver/TFR/ows?service=WFS&version=1.1.0&request=GetFeature"
    "&typeName=TFR:V_TFR_LOC&maxFeatures=1000&outputFormat=application/json"
    "&srsname=EPSG:4326"
)
TFR_DETAIL_URL = "https://tfr.faa.gov/download/detail_{year}_{seq}.xml"
TFR_PAGE_URL = "https://tfr.faa.gov/tfr3/?page=detail_{year}_{seq}"

NAT_HOST = "nms.aim.faa.gov"
NAT_URL = "https://nms.aim.faa.gov/datanat/nat.json"

AWC_CREDIT = "NOAA Aviation Weather Center, aviationweather.gov (public domain)"
TFR_CREDIT = "FAA tfr.faa.gov (public domain)"
NAT_CREDIT = "FAA NOTAM Search, North Atlantic tracks (public domain)"

METAR_TTL_S = 300.0
TAF_TTL_S = 600.0
HAZARD_TTL_S = 600.0
NAT_TTL_S = 1800.0
#: The AWC's fair-use line: one request a minute per product, failures included.
MIN_GAP_S = 60.0
TFR_DETAIL_TTL_S = 6 * 3600.0
TFR_DETAIL_FAIL_TTL_S = 3600.0
TFR_DETAIL_MAX_PER_FILL = 80
MAX_RAW = 4000
MAX_TFR_TEXT = 1500
DEFAULT_METAR_LIMIT = 2500

CATEGORIES = ("VFR", "MVFR", "IFR", "LIFR")
CATEGORY_RANK = {"VFR": 0, "MVFR": 1, "IFR": 2, "LIFR": 3}
UNKNOWN_CATEGORY = "UNKN"

Fetch = Callable[[str], Awaitable[bytes]]


class UpstreamError(Exception):
    """An upstream answered with an error status."""

    def __init__(self, host: str, status: int) -> None:
        super().__init__(f"{host} answered {status}")
        self.host = host
        self.status = status


async def http_get(url: str) -> bytes:
    """GET ``url`` politely: the host's turn first, then the body, gunzipped."""
    host = httpx.URL(url).host
    await hostthrottle.wait_turn(host)
    async with httpx.AsyncClient(timeout=30.0, follow_redirects=True,
                                 headers={"User-Agent": USER_AGENT}) as client:
        resp = await client.get(url)
    if resp.status_code >= 400:
        raise UpstreamError(host, resp.status_code)
    return resp.content


def _fetcher(fetch: Fetch | None) -> Fetch:
    # Looked up at call time so tests can replace the module's http_get.
    return fetch if fetch is not None else http_get


def _gunzip(data: bytes) -> bytes:
    return gzip.decompress(data) if data[:2] == b"\x1f\x8b" else data


# ---------------------------------------------------------------------------
# Small value helpers
# ---------------------------------------------------------------------------


def _num(value: object) -> float | None:
    """A finite float from an untyped value ("12", 12, "12.5"), else None."""
    if isinstance(value, bool) or value is None:
        return None
    if isinstance(value, (int, float)):
        out = float(value)
    else:
        text = str(value).strip()
        if not text:
            return None
        try:
            out = float(text)
        except ValueError:
            return None
    return out if math.isfinite(out) else None


def iso_utc(epoch: float | None) -> str | None:
    if epoch is None:
        return None
    return datetime.fromtimestamp(epoch, UTC).strftime("%Y-%m-%dT%H:%M:%SZ")


def _parse_time(text: object) -> float | None:
    """Epoch seconds from an ISO time ("2026-11-24T07:15:00.000Z") or epoch number."""
    n = _num(text)
    if n is not None and n > 1e8:
        return n
    if not isinstance(text, str) or not text.strip():
        return None
    t = text.strip().replace("Z", "+00:00")
    try:
        when = datetime.fromisoformat(t)
    except ValueError:
        return None
    if when.tzinfo is None:
        when = when.replace(tzinfo=UTC)
    return when.timestamp()


def fmt_utc(epoch: float | None) -> str:
    if epoch is None:
        return "unknown"
    return datetime.fromtimestamp(epoch, UTC).strftime("%d %b %H:%M UTC")


def fmt_age(seconds: float) -> str:
    s = max(0, int(seconds))
    if s < 90:
        return f"{s} s"
    if s < 5400:
        return f"{round(s / 60)} min"
    return f"{s / 3600:.1f} h"


def _ft(value: float | None) -> str:
    return "unknown" if value is None else f"{value:,.0f} ft"


def _clean(text: object, limit: int = MAX_RAW) -> str:
    if not isinstance(text, str):
        return ""
    return re.sub(r"[\x00-\x08\x0b-\x1f\x7f]", "", text).strip()[:limit]


def parse_visibility(value: object) -> tuple[float | None, bool]:
    """Statute miles and whether the value was "or more" ("10+", "6+", "P6SM")."""
    if value is None:
        return None, False
    if isinstance(value, (int, float)) and not isinstance(value, bool):
        return float(value), False
    text = str(value).strip().upper().replace("SM", "")
    plus = text.endswith("+") or text.startswith("P")
    text = text.rstrip("+").lstrip("PM").strip()
    if not text:
        return None, False
    total = 0.0
    try:
        for part in text.split():
            if "/" in part:
                a, b = part.split("/", 1)
                total += float(a) / float(b)
            else:
                total += float(part)
    except (ValueError, ZeroDivisionError):
        return None, False
    return total, plus


# ---------------------------------------------------------------------------
# Flight category
# ---------------------------------------------------------------------------

CEILING_COVERS = frozenset({"BKN", "OVC", "OVX"})


def ceiling_ft(metar: Mapping[str, Any]) -> float | None:
    """Lowest broken or overcast layer, or the vertical visibility, in feet AGL."""
    best: float | None = None
    for layer in metar.get("clouds") or []:
        if not isinstance(layer, Mapping):
            continue
        cover = str(layer.get("cover") or "").upper()
        base = _num(layer.get("base_ft", layer.get("base")))
        if cover in CEILING_COVERS and base is not None and (best is None or base < best):
            best = base
    vv = _num(metar.get("vert_vis_ft"))
    if vv is not None and (best is None or vv < best):
        best = vv
    return best


def _ceiling_band(ceiling: float | None) -> str:
    if ceiling is None:
        return "VFR"
    if ceiling < 500:
        return "LIFR"
    if ceiling < 1000:
        return "IFR"
    if ceiling <= 3000:
        return "MVFR"
    return "VFR"


def _vis_band(vis: float | None) -> str:
    if vis is None:
        return "VFR"
    if vis < 1:
        return "LIFR"
    if vis < 3:
        return "IFR"
    if vis <= 5:
        return "MVFR"
    return "VFR"


def flight_category(metar: Mapping[str, Any]) -> str:
    """'VFR', 'MVFR', 'IFR' or 'LIFR' from ceiling and visibility, FAA bands.

    LIFR: ceiling below 500 ft or visibility below 1 SM. IFR: ceiling 500 to
    below 1,000 ft or visibility 1 to below 3 SM. MVFR: ceiling 1,000 to 3,000
    ft or visibility 3 to 5 SM. VFR otherwise. The worse of the two decides.
    With neither a ceiling nor a visibility reported, 'UNKN': a report with no
    sky and no visibility group is not evidence of VFR.
    """
    vis, _plus = parse_visibility(metar.get("visib_sm", metar.get("visib")))
    ceiling = ceiling_ft(metar)
    clouds_reported = bool(metar.get("clouds")) or metar.get("sky_clear") is True
    if vis is None and ceiling is None and not clouds_reported:
        return UNKNOWN_CATEGORY
    a, b = _ceiling_band(ceiling), _vis_band(vis)
    return a if CATEGORY_RANK[a] >= CATEGORY_RANK[b] else b


# ---------------------------------------------------------------------------
# Present weather decoding
# ---------------------------------------------------------------------------

_WX_INTENSITY = {"-": "light", "+": "heavy", "VC": "in the vicinity"}
_WX_DESCRIPTOR = {
    "MI": "shallow", "BC": "patches of", "PR": "partial", "DR": "low drifting",
    "BL": "blowing", "SH": "showers of", "TS": "thunderstorm", "FZ": "freezing",
}
_WX_PHENOMENA = {
    "DZ": "drizzle", "RA": "rain", "SN": "snow", "SG": "snow grains", "IC": "ice crystals",
    "PL": "ice pellets", "GR": "hail", "GS": "small hail", "UP": "unknown precipitation",
    "BR": "mist", "FG": "fog", "FU": "smoke", "VA": "volcanic ash", "DU": "dust",
    "SA": "sand", "HZ": "haze", "PY": "spray", "PO": "dust whirls", "SQ": "squalls",
    "FC": "funnel cloud", "SS": "sandstorm", "DS": "duststorm",
}


def decode_wx(wx: object) -> str:
    """'-RA BR' -> 'light rain, mist'. Unknown groups are passed through as written."""
    if not isinstance(wx, str) or not wx.strip():
        return ""
    out = []
    for group in wx.split():
        g = group.upper()
        words = []
        for key in ("VC", "-", "+"):
            if g.startswith(key):
                words.append(_WX_INTENSITY[key])
                g = g[len(key):]
                break
        while len(g) >= 2 and g[:2] in _WX_DESCRIPTOR:
            words.append(_WX_DESCRIPTOR[g[:2]])
            g = g[2:]
        phen = []
        while len(g) >= 2 and g[:2] in _WX_PHENOMENA:
            phen.append(_WX_PHENOMENA[g[:2]])
            g = g[2:]
        if g:
            out.append(group)
            continue
        text = " ".join(words + [" and ".join(phen)]).strip()
        if text == "thunderstorm" or text.endswith("thunderstorm"):
            out.append(text)
        elif words and words[-1] == "thunderstorm":
            out.append(text.replace("thunderstorm ", "thunderstorm with ", 1))
        else:
            out.append(text)
    return ", ".join(x for x in out if x)


def _wind_text(wdir: object, wspd: object, wgst: object) -> str:
    speed = _num(wspd)
    gust = _num(wgst)
    if speed is None:
        return ""
    if speed == 0 and not gust:
        return "calm"
    d = _num(wdir)
    if isinstance(wdir, str) and wdir.strip().upper() == "VRB":
        head = "variable"
    elif d is None:
        head = "direction unknown"
    else:
        head = f"{int(d):03d} deg"
    text = f"{head} at {speed:.0f} kt"
    if gust:
        text += f", gusting {gust:.0f} kt"
    return text


def _clouds_text(clouds: Iterable[Mapping[str, Any]], vert_vis: float | None) -> str:
    parts = []
    for layer in clouds:
        cover = str(layer.get("cover") or "")
        base = _num(layer.get("base_ft"))
        kind = str(layer.get("type") or "")
        if cover in ("CLR", "SKC", "NCD", "NSC", "CAVOK"):
            parts.append("clear" if cover != "CAVOK" else "CAVOK")
            continue
        if base is None:
            parts.append(cover)
            continue
        parts.append(f"{cover} {base:,.0f} ft" + (f" {kind}" if kind else ""))
    if vert_vis is not None:
        parts.append(f"sky obscured, vertical visibility {vert_vis:,.0f} ft")
    return ", ".join(parts) if parts else "none reported"


def _vis_text(vis: float | None, plus: bool) -> str:
    if vis is None:
        return ""
    km = vis * 1.609344
    sm = f"{vis:g}" if vis >= 1 or vis == 0 else f"{vis:.2f}".rstrip("0")
    more = "+" if plus else ""
    return f"{sm}{more} SM ({km:.1f}{more} km)"


# ---------------------------------------------------------------------------
# Product cache: one upstream request per product per minute at most
# ---------------------------------------------------------------------------


@dataclass
class Product:
    """One upstream product: its last good copy, when it came, and the last error."""

    name: str
    label: str
    ttl_s: float
    min_gap_s: float = MIN_GAP_S
    data: Any = None
    fetched_at: float | None = None
    attempted_at: float | None = None
    error: str = ""

    def reset(self) -> None:
        self.data = None
        self.fetched_at = None
        self.attempted_at = None
        self.error = ""

    def fresh(self, now: float) -> bool:
        return (self.data is not None and self.fetched_at is not None
                and now - self.fetched_at < self.ttl_s)

    async def get(self, load: Callable[[], Awaitable[Any]], now: float | None = None) -> Any:
        """The cached copy when fresh or when asked inside a minute; else ask upstream."""
        now = time.time() if now is None else now
        if self.fresh(now):
            return self.data
        if self.attempted_at is not None and now - self.attempted_at < self.min_gap_s:
            return self.data
        self.attempted_at = now
        try:
            data = await load()
        except UpstreamError as exc:
            self._fail(f"answered {exc.status}", now)
            return self.data
        except httpx.TimeoutException:
            self._fail("timed out", now)
            return self.data
        except httpx.HTTPError as exc:
            self._fail(f"could not be reached ({type(exc).__name__})", now)
            return self.data
        except (ValueError, KeyError, TypeError, ET.ParseError, EOFError, OSError) as exc:
            self._fail(f"sent something unreadable ({type(exc).__name__})", now)
            return self.data
        self.data = data
        self.fetched_at = now
        self.error = ""
        return data

    def _fail(self, what: str, now: float) -> None:
        if self.data is not None and self.fetched_at is not None:
            self.error = (f"{self.label} {what}; showing the copy from "
                          f"{fmt_age(now - self.fetched_at)} ago.")
        else:
            self.error = (f"{self.label} {what} and there is no earlier copy yet; "
                          f"trying again in a minute.")

    def status(self, now: float | None = None) -> dict[str, Any]:
        now = time.time() if now is None else now
        age = None if self.fetched_at is None else round(now - self.fetched_at, 1)
        return {
            "product": self.name,
            "ok": self.data is not None and not self.error,
            "stale": bool(self.error) and self.data is not None,
            "age_s": age,
            "fetched_at": iso_utc(self.fetched_at),
            "error": self.error or None,
        }


METAR = Product("metar", "aviationweather.gov METARs", METAR_TTL_S)
TAF = Product("taf", "aviationweather.gov TAFs", TAF_TTL_S)
AIRSIGMET = Product("airsigmet", "aviationweather.gov SIGMETs and AIRMETs", HAZARD_TTL_S)
ISIGMET = Product("isigmet", "aviationweather.gov international SIGMETs", HAZARD_TTL_S)
GAIRMET = Product("gairmet", "aviationweather.gov G-AIRMETs", HAZARD_TTL_S)
TFR_LIST = Product("tfr_list", "tfr.faa.gov TFR list", HAZARD_TTL_S)
TFR_SHAPES = Product("tfr_shapes", "tfr.faa.gov TFR shapes", HAZARD_TTL_S)
NAT = Product("nat", "FAA NOTAM Search NAT tracks", NAT_TTL_S)
PRODUCTS = (METAR, TAF, AIRSIGMET, ISIGMET, GAIRMET, TFR_LIST, TFR_SHAPES, NAT)

_TFR_DETAILS: dict[str, tuple[float, dict[str, Any] | None]] = {}
_fill_task: asyncio.Task[int] | None = None


def reset() -> None:
    """Forget every cached product (tests)."""
    global _fill_task
    for p in PRODUCTS:
        p.reset()
    _TFR_DETAILS.clear()
    _fill_task = None


# ---------------------------------------------------------------------------
# METAR
# ---------------------------------------------------------------------------


def _vert_vis_ft(text: str) -> float | None:
    """The METAR cache's ``vert_vis_ft`` column holds hundreds of feet (VV002 -> 2),
    despite its name; the TAF cache holds feet. A value under 100 is hundreds."""
    v = _num(text)
    if v is None:
        return None
    return v * 100.0 if v < 100 else v


def parse_metar_cache(text: str) -> list[dict[str, Any]]:
    """Rows of the AWC ``metars.cache.csv`` into one flat record per station.

    The file opens with a few lines of notes, then a header in which
    ``sky_cover`` and ``cloud_base_ft_agl`` repeat once per layer, so columns
    are read by position.
    """
    lines = text.splitlines()
    try:
        at = next(i for i, ln in enumerate(lines) if ln.startswith("raw_text,"))
    except StopIteration as exc:
        raise ValueError("no METAR header") from exc
    reader = csv.reader(lines[at:])
    header = next(reader)
    col: dict[str, int] = {}
    sky: list[tuple[int, int]] = []
    for i, name in enumerate(header):
        if name == "sky_cover":
            sky.append((i, i + 1))
        col.setdefault(name, i)

    def get(row: list[str], name: str) -> str:
        i = col.get(name)
        return row[i].strip() if i is not None and i < len(row) else ""

    out: list[dict[str, Any]] = []
    for row in reader:
        if not row:
            continue
        sid = get(row, "station_id").upper()
        lat, lon = _num(get(row, "latitude")), _num(get(row, "longitude"))
        if not sid or lat is None or lon is None:
            continue
        clouds = []
        clear = False
        for ci, bi in sky:
            cover = row[ci].strip().upper() if ci < len(row) else ""
            if not cover:
                continue
            if cover in ("CLR", "SKC", "NCD", "NSC", "CAVOK"):
                clear = True
            base = _num(row[bi]) if bi < len(row) else None
            clouds.append({"cover": cover, "base_ft": base})
        vis_raw = get(row, "visibility_statute_mi")
        vis, plus = parse_visibility(vis_raw)
        wdir_raw = get(row, "wind_dir_degrees")
        rec: dict[str, Any] = {
            "id": sid,
            "raw": _clean(get(row, "raw_text"), 600),
            "obs_time": iso_utc(_parse_time(get(row, "observation_time"))),
            "lat": lat, "lon": lon,
            "elev_m": _num(get(row, "elevation_m")),
            "temp_c": _num(get(row, "temp_c")),
            "dewp_c": _num(get(row, "dewpoint_c")),
            "wdir": "VRB" if wdir_raw.upper() == "VRB" else _num(wdir_raw),
            "wspd_kt": _num(get(row, "wind_speed_kt")),
            "wgst_kt": _num(get(row, "wind_gust_kt")),
            "visib_sm": vis, "visib_plus": plus,
            "altim_inhg": _num(get(row, "altim_in_hg")),
            "wx": get(row, "wx_string"),
            "clouds": clouds,
            "sky_clear": clear,
            "vert_vis_ft": _vert_vis_ft(get(row, "vert_vis_ft")),
            "type": get(row, "metar_type") or "METAR",
            "awc_category": get(row, "flight_category") or None,
        }
        rec["category"] = flight_category(rec)
        out.append(rec)
    return out


def metar_rows(m: Mapping[str, Any]) -> list[list[str]]:
    """Decoded [label, value] rows for one station's card."""
    rows: list[list[str]] = []
    cat = m.get("category") or UNKNOWN_CATEGORY
    ceil = ceiling_ft(m)
    vis = _num(m.get("visib_sm"))
    why = []
    if ceil is not None:
        why.append(f"ceiling {ceil:,.0f} ft")
    if vis is not None:
        why.append(f"visibility {vis:g}{'+' if m.get('visib_plus') else ''} SM")
    rows.append(["Flight category", cat + (f" ({', '.join(why)})" if why else "")])
    if m.get("obs_time"):
        rows.append(["Observed", fmt_utc(_parse_time(m["obs_time"]))])
    wind = _wind_text(m.get("wdir"), m.get("wspd_kt"), m.get("wgst_kt"))
    if wind:
        rows.append(["Wind", wind])
    vt = _vis_text(_num(m.get("visib_sm")), bool(m.get("visib_plus")))
    if vt:
        rows.append(["Visibility", vt])
    wx = decode_wx(m.get("wx"))
    if wx:
        rows.append(["Weather", wx])
    rows.append(["Clouds", _clouds_text(m.get("clouds") or [], _num(m.get("vert_vis_ft")))])
    t, d = _num(m.get("temp_c")), _num(m.get("dewp_c"))
    if t is not None:
        rows.append(["Temperature / dew point",
                     f"{t:g} C / {d:g} C" if d is not None else f"{t:g} C"])
    alt = _num(m.get("altim_inhg"))
    if alt is not None:
        rows.append(["Altimeter", f"{alt:.2f} inHg ({alt * 33.8639:.1f} hPa)"])
    elev = _num(m.get("elev_m"))
    if elev is not None:
        rows.append(["Elevation", f"{elev:,.0f} m ({elev / 0.3048:,.0f} ft)"])
    if m.get("raw"):
        rows.append(["Raw", str(m["raw"])])
    return rows


async def _load_metars(fetch: Fetch | None) -> list[dict[str, Any]]:
    data = await _fetcher(fetch)(METAR_CACHE_URL)
    return parse_metar_cache(_gunzip(data).decode("utf-8", "replace"))


def in_box(lat: float, lon: float, south: float, west: float, north: float,
           east: float) -> bool:
    if not south <= lat <= north:
        return False
    if west <= east:
        return west <= lon <= east
    return lon >= west or lon <= east  # the box crosses the antimeridian


async def metars(south: float, west: float, north: float, east: float, *,
                 limit: int = DEFAULT_METAR_LIMIT, fetch: Fetch | None = None,
                 now: float | None = None) -> dict[str, Any]:
    """Stations in the box with their category and decoded rows.

    When more than ``limit`` stations are in view, the worst categories are kept
    first (LIFR, IFR, MVFR, then VFR) and the answer says how many were left out.
    """
    now = time.time() if now is None else now
    stations = await METAR.get(lambda: _load_metars(fetch), now) or []
    hits = [m for m in stations if in_box(m["lat"], m["lon"], south, west, north, east)]
    total = len(hits)
    if total > limit:
        hits.sort(key=lambda m: -CATEGORY_RANK.get(m.get("category") or "", -1))
        hits = hits[:limit]
    items = [dict(m, rows=metar_rows(m)) for m in hits]
    counts = {c: 0 for c in (*CATEGORIES, UNKNOWN_CATEGORY)}
    for m in items:
        counts[m.get("category") or UNKNOWN_CATEGORY] = counts.get(
            m.get("category") or UNKNOWN_CATEGORY, 0) + 1
    st = METAR.status(now)
    return {
        "items": items,
        "count": len(items),
        "in_view": total,
        "left_out": max(0, total - len(items)),
        "categories": counts,
        "status": st,
        "error": st["error"],
        "source": "aviationweather.gov METAR cache",
        "attribution": AWC_CREDIT,
    }


# ---------------------------------------------------------------------------
# TAF
# ---------------------------------------------------------------------------


def _txt(el: ET.Element, tag: str) -> str:
    child = el.find(tag)
    return (child.text or "").strip() if child is not None and child.text else ""


def parse_taf_cache(xml_text: str) -> dict[str, dict[str, Any]]:
    """The AWC ``tafs.cache.xml`` into one record per station (the latest TAF)."""
    root = ET.fromstring(xml_text)
    out: dict[str, dict[str, Any]] = {}
    for taf in root.iter("TAF"):
        sid = _txt(taf, "station_id").upper()
        if not sid:
            continue
        periods = []
        for f in taf.findall("forecast"):
            clouds = [{"cover": (s.get("sky_cover") or "").upper(),
                       "base_ft": _num(s.get("cloud_base_ft_agl")),
                       "type": s.get("cloud_type") or ""}
                      for s in f.findall("sky_condition")]
            vis, plus = parse_visibility(_txt(f, "visibility_statute_mi") or None)
            periods.append({
                "from": _parse_time(_txt(f, "fcst_time_from")),
                "to": _parse_time(_txt(f, "fcst_time_to")),
                "change": _txt(f, "change_indicator") or "",
                "probability": _num(_txt(f, "probability")),
                "wdir": "VRB" if _txt(f, "wind_dir_degrees").upper() == "VRB"
                else _num(_txt(f, "wind_dir_degrees")),
                "wspd_kt": _num(_txt(f, "wind_speed_kt")),
                "wgst_kt": _num(_txt(f, "wind_gust_kt")),
                "visib_sm": vis, "visib_plus": plus,
                "wx": _txt(f, "wx_string"),
                "clouds": clouds,
                "vert_vis_ft": _num(_txt(f, "vert_vis_ft")),
            })
        periods.sort(key=lambda p: (p["from"] or 0, 0 if not p["change"] or
                                    p["change"] == "FM" else 1))
        issued = _parse_time(_txt(taf, "issue_time"))
        rec = {
            "id": sid,
            "raw": _clean(_txt(taf, "raw_text"), 2000),
            "issue_time": iso_utc(issued),
            "valid_from": iso_utc(_parse_time(_txt(taf, "valid_time_from"))),
            "valid_to": iso_utc(_parse_time(_txt(taf, "valid_time_to"))),
            "lat": _num(_txt(taf, "latitude")),
            "lon": _num(_txt(taf, "longitude")),
            "periods": periods,
        }
        prev = out.get(sid)
        if prev is None or (issued or 0) >= (_parse_time(prev["issue_time"]) or 0):
            out[sid] = rec
    return out


def taf_rows(taf: Mapping[str, Any]) -> list[list[str]]:
    rows = [["TAF valid", f"{fmt_utc(_parse_time(taf.get('valid_from')))} to "
                          f"{fmt_utc(_parse_time(taf.get('valid_to')))}"]]
    for p in taf.get("periods") or []:
        label = (p.get("change") or "From")
        if p.get("probability"):
            label = f"PROB{int(p['probability'])} {label if label != 'From' else ''}".strip()
        start = datetime.fromtimestamp(p["from"], UTC).strftime("%d %H:%MZ") if p.get(
            "from") else "?"
        end = datetime.fromtimestamp(p["to"], UTC).strftime("%d %H:%MZ") if p.get(
            "to") else "?"
        parts = []
        wind = _wind_text(p.get("wdir"), p.get("wspd_kt"), p.get("wgst_kt"))
        if wind:
            parts.append(wind)
        vt = _vis_text(_num(p.get("visib_sm")), bool(p.get("visib_plus")))
        if vt:
            parts.append(vt)
        wx = decode_wx(p.get("wx"))
        if wx:
            parts.append(wx)
        if p.get("clouds") or p.get("vert_vis_ft") is not None:
            parts.append(_clouds_text(p.get("clouds") or [], _num(p.get("vert_vis_ft"))))
        cat = flight_category(p)
        if cat != UNKNOWN_CATEGORY:
            parts.append(cat)
        rows.append([f"{label} {start} to {end}", "; ".join(parts) or "no change given"])
    if taf.get("raw"):
        rows.append(["TAF raw", str(taf["raw"])])
    return rows


async def _load_tafs(fetch: Fetch | None) -> dict[str, dict[str, Any]]:
    data = await _fetcher(fetch)(TAF_CACHE_URL)
    return parse_taf_cache(_gunzip(data).decode("utf-8", "replace"))


async def taf(icao: str, *, fetch: Fetch | None = None,
              now: float | None = None) -> dict[str, Any]:
    now = time.time() if now is None else now
    tafs = await TAF.get(lambda: _load_tafs(fetch), now) or {}
    st = TAF.status(now)
    rec = tafs.get(icao.upper())
    out: dict[str, Any] = {"id": icao.upper(), "taf": None, "rows": [], "status": st,
                           "error": st["error"], "attribution": AWC_CREDIT}
    if rec is None:
        if not st["error"]:
            out["note"] = f"No TAF is issued for {icao.upper()} at the moment."
        return out
    out["taf"] = rec
    out["rows"] = taf_rows(rec)
    return out


# ---------------------------------------------------------------------------
# SIGMET, AIRMET, international SIGMET, G-AIRMET
# ---------------------------------------------------------------------------

HAZARD_LABELS = {
    "TS": "Thunderstorms", "CONVECTIVE": "Convective SIGMET", "TURB": "Turbulence",
    "TURB-HI": "Turbulence above FL180", "TURB-LO": "Turbulence below FL180",
    "ICE": "Icing", "IFR": "IFR conditions", "MT_OBSC": "Mountains obscured",
    "MTN OBSCN": "Mountains obscured", "FZLVL": "Freezing level",
    "M_FZLVL": "Multiple freezing levels", "LLWS": "Low-level wind shear",
    "SFC_WND": "Strong surface wind", "VA": "Volcanic ash", "TC": "Tropical cyclone",
    "MTW": "Mountain waves", "DS": "Duststorm", "SS": "Sandstorm", "RDOACT": "Radioactive cloud",
    "ASH": "Volcanic ash", "IFR/MTN OBSCN": "IFR and mountains obscured",
}
GAIRMET_PRODUCTS = {"SIERRA": "AIRMET Sierra (IFR, mountains)",
                    "TANGO": "AIRMET Tango (turbulence, wind)",
                    "ZULU": "AIRMET Zulu (icing, freezing level)"}


def hazard_label(code: object) -> str:
    c = str(code or "").upper()
    return HAZARD_LABELS.get(c, c.title() if c else "Hazard")


def _ring(coords: object) -> list[list[float]]:
    """[{lat, lon}, ...] (numbers or strings) into a [[lon, lat], ...] ring."""
    out: list[list[float]] = []
    if not isinstance(coords, list):
        return out
    for p in coords:
        if not isinstance(p, Mapping):
            continue
        lat, lon = _num(p.get("lat")), _num(p.get("lon"))
        if lat is None or lon is None or not (-90 <= lat <= 90 and -180 <= lon <= 180):
            continue
        out.append([round(lon, 4), round(lat, 4)])
    return out


def _rings_of(coords: object) -> list[list[list[float]]]:
    """One ring, or several when the product lists more than one area."""
    if isinstance(coords, list) and coords and isinstance(coords[0], list):
        return [r for r in (_ring(c) for c in coords) if len(r) >= 3]
    r = _ring(coords)
    return [r] if len(r) >= 3 else []


def _alt_rows(base: float | None, top: float | None) -> str:
    if base is None and top is None:
        return "not given"
    b = "surface" if base == 0 else _ft(base)
    return f"{b} to {_ft(top)}"


def _validity(frm: float | None, to: float | None) -> str:
    return f"{fmt_utc(frm)} to {fmt_utc(to)}"


def parse_airsigmet(doc: Any, now: float | None = None) -> list[dict[str, Any]]:
    """US SIGMETs, convective SIGMETs and AIRMETs from ``/api/data/airsigmet``."""
    out = []
    for i, x in enumerate(doc if isinstance(doc, list) else []):
        if not isinstance(x, Mapping):
            continue
        rings = _rings_of(x.get("coords"))
        if not rings:
            continue
        kind_raw = str(x.get("airSigmetType") or "SIGMET").upper()
        kind = "airmet" if "AIRMET" in kind_raw else "sigmet"
        lows = [v for v in (_num(x.get("altitudeLow1")), _num(x.get("altitudeLow2")))
                if v is not None]
        highs = [v for v in (_num(x.get("altitudeHi1")), _num(x.get("altitudeHi2")))
                 if v is not None]
        base = min(lows) if lows else None
        top = max(highs) if highs else None
        frm, to = _num(x.get("validTimeFrom")), _num(x.get("validTimeTo"))
        if now is not None and to is not None and to < now:
            continue
        hz = str(x.get("hazard") or "")
        series = str(x.get("seriesId") or "").strip()
        title = f"{kind_raw.title() if kind == 'airmet' else kind_raw} {series}".strip()
        rows = [
            ["Product", f"{kind_raw} (US, {x.get('icaoId') or 'KKCI'})"],
            ["Hazard", hazard_label(hz)],
            ["Altitudes", _alt_rows(base, top)],
            ["Valid", _validity(frm, to)],
        ]
        sev = _num(x.get("severity"))
        if sev is not None:
            rows.append(["Severity (AWC scale)", f"{sev:g}"])
        mv_d, mv_s = _num(x.get("movementDir")), _num(x.get("movementSpd"))
        if mv_d is not None and mv_s:
            rows.append(["Moving", f"toward {int((mv_d + 180) % 360):03d} deg at {mv_s:g} kt"])
        raw = _clean(x.get("rawAirSigmet"))
        if raw:
            rows.append(["Raw", raw])
        out.append({
            "kind": kind, "id": f"{kind}-{series or i}-{int(frm or 0)}",
            "name": f"{title}: {hazard_label(hz)}", "hazard": hz.upper(),
            "hazard_label": hazard_label(hz), "base_ft": base, "top_ft": top,
            "valid_from": iso_utc(frm), "valid_to": iso_utc(to), "rings": rings,
            "raw": raw, "rows": rows, "source": AWC_CREDIT,
        })
    return out


def parse_isigmet(doc: Any, now: float | None = None) -> list[dict[str, Any]]:
    """International SIGMETs with their FIR from ``/api/data/isigmet``."""
    out = []
    for i, x in enumerate(doc if isinstance(doc, list) else []):
        if not isinstance(x, Mapping):
            continue
        rings = _rings_of(x.get("coords"))
        if not rings:
            continue
        frm, to = _num(x.get("validTimeFrom")), _num(x.get("validTimeTo"))
        if now is not None and to is not None and to < now:
            continue
        hz = str(x.get("hazard") or "")
        qual = str(x.get("qualifier") or "").strip()
        fir = str(x.get("firName") or x.get("firId") or "").strip()
        base, top = _num(x.get("base")), _num(x.get("top"))
        rows = [
            ["Product", f"International SIGMET {x.get('seriesId') or ''}".strip()],
            ["FIR", fir or "not given"],
            ["Hazard", (f"{qual} " if qual else "") + hazard_label(hz)],
            ["Altitudes", _alt_rows(base, top)],
            ["Valid", _validity(frm, to)],
            ["Issued by", str(x.get("icaoId") or "")],
        ]
        mv = str(x.get("dir") or "").strip()
        spd = _num(x.get("spd"))
        if mv and mv != "-" and spd:
            rows.append(["Moving", f"{mv} at {spd:g} kt"])
        raw = _clean(x.get("rawSigmet"))
        if raw:
            rows.append(["Raw", raw])
        out.append({
            "kind": "isigmet",
            "id": f"isigmet-{x.get('firId') or ''}-{x.get('seriesId') or i}-{int(frm or 0)}",
            "name": f"SIGMET {fir}: {hazard_label(hz)}".strip(), "hazard": hz.upper(),
            "hazard_label": hazard_label(hz), "fir": fir, "base_ft": base, "top_ft": top,
            "valid_from": iso_utc(frm), "valid_to": iso_utc(to), "rings": rings,
            "raw": raw, "rows": rows, "source": AWC_CREDIT,
        })
    return out


def _hundreds(value: object) -> float | None:
    """G-AIRMET levels are hundreds of feet as text: "SFC" -> 0, "180" -> 18000."""
    if value is None:
        return None
    t = str(value).strip().upper()
    if t == "SFC":
        return 0.0
    n = _num(t)
    return None if n is None else n * 100.0


def parse_gairmet(doc: Any, now: float | None = None) -> list[dict[str, Any]]:
    """Graphical AIRMETs from ``/api/data/gairmet``: one forecast snapshot.

    The feed holds snapshots every three hours; the one in force at ``now`` (the
    latest valid time not after it) is kept, else the earliest.
    """
    items = [x for x in (doc if isinstance(doc, list) else []) if isinstance(x, Mapping)]
    times = sorted({t for t in (_parse_time(x.get("validTime")) for x in items)
                    if t is not None})
    pick = None
    if times:
        ref = time.time() if now is None else now
        past = [t for t in times if t <= ref]
        pick = past[-1] if past else times[0]
    out = []
    for i, x in enumerate(items):
        vt = _parse_time(x.get("validTime"))
        if pick is not None and vt != pick:
            continue
        hz = str(x.get("hazard") or "").upper()
        geom = str(x.get("geometryType") or x.get("geom") or "AREA").upper()
        pts = _ring(x.get("coords"))
        if len(pts) < 2:
            continue
        base_raw = str(x.get("base") or "").upper()
        if base_raw == "FZL":
            base = _hundreds(x.get("fzlbase"))
            base_note = (f"freezing level ({_ft(_hundreds(x.get('fzlbase')))} to "
                         f"{_ft(_hundreds(x.get('fzltop')))})")
        else:
            base = _hundreds(x.get("base"))
            base_note = ""
        top = _hundreds(x.get("top"))
        level = _hundreds(x.get("level"))
        product = str(x.get("product") or "").upper()
        rows = [
            ["Product", GAIRMET_PRODUCTS.get(product, f"G-AIRMET {product}".strip())],
            ["Hazard", hazard_label(hz) + (f", {x['severity']}" if x.get("severity") else "")],
        ]
        if hz == "FZLVL" and level is not None:
            rows.append(["Freezing level", _ft(level) if level else "surface"])
        elif base_note:
            rows.append(["Altitudes", f"{base_note} to {_ft(top)}"])
        else:
            rows.append(["Altitudes", _alt_rows(base, top)])
        if x.get("due_to"):
            rows.append(["Due to", str(x["due_to"])])
        rows.append(["Forecast for", f"{fmt_utc(vt)} (+{x.get('forecastHour', '?')} h)"])
        issued = _num(x.get("issueTime"))
        if issued:
            rows.append(["Issued", fmt_utc(issued)])
        rec: dict[str, Any] = {
            "kind": "gairmet", "id": f"gairmet-{x.get('tag') or i}-{hz}-{int(vt or 0)}-{i}",
            "name": f"G-AIRMET {product.title()}: {hazard_label(hz)}", "hazard": hz,
            "hazard_label": hazard_label(hz), "product": product, "base_ft": base,
            "top_ft": top, "level_ft": level, "valid_from": iso_utc(vt),
            "valid_to": iso_utc(_num(x.get("expireTime"))), "rows": rows,
            "source": AWC_CREDIT, "rings": [], "line": None,
        }
        if geom == "LINE" or len(pts) < 3:
            rec["line"] = pts
        else:
            rec["rings"] = [pts]
        out.append(rec)
    return out


# ---------------------------------------------------------------------------
# TFRs
# ---------------------------------------------------------------------------

_NOTAM_RE = re.compile(r"^(\d)/(\d{1,5})$")
TFR_TYPES = {
    "VIP": "VIP movement", "SECURITY": "Security", "HAZARDS": "Hazard",
    "SPACE OPERATIONS": "Space operations", "SPECIAL": "Special",
    "AIR SHOWS/SPORTS": "Air show or sports event", "STADIUM": "Stadium",
}


def tfr_detail_url(notam_id: str) -> str | None:
    m = _NOTAM_RE.match(notam_id.strip())
    return TFR_DETAIL_URL.format(year=m.group(1), seq=m.group(2)) if m else None


def tfr_page_url(notam_id: str) -> str | None:
    m = _NOTAM_RE.match(notam_id.strip())
    return TFR_PAGE_URL.format(year=m.group(1), seq=m.group(2)) if m else None


def parse_tfr_list(doc: Any) -> list[dict[str, Any]]:
    out = []
    for x in doc if isinstance(doc, list) else []:
        if not isinstance(x, Mapping):
            continue
        nid = str(x.get("notam_id") or "").strip()
        if not _NOTAM_RE.match(nid):
            continue
        out.append({
            "notam_id": nid,
            "type": str(x.get("type") or "").strip(),
            "facility": str(x.get("facility") or "").strip(),
            "state": str(x.get("state") or "").strip(),
            "description": _clean(x.get("description"), 300),
            "created": str(x.get("creation_date") or "").strip(),
        })
    return out


def parse_tfr_shapes(doc: Any) -> dict[str, list[list[list[float]]]]:
    """NOTAM id -> outer rings ([[lon, lat], ...]) from the WFS layer."""
    out: dict[str, list[list[list[float]]]] = {}
    feats = doc.get("features") if isinstance(doc, Mapping) else None
    for f in feats if isinstance(feats, list) else []:
        props = f.get("properties") or {}
        key = str(props.get("NOTAM_KEY") or "")
        nid = key.split("-", 1)[0].strip()
        if not _NOTAM_RE.match(nid):
            continue
        geom = f.get("geometry") or {}
        polys = []
        if geom.get("type") == "Polygon":
            polys = [geom.get("coordinates") or []]
        elif geom.get("type") == "MultiPolygon":
            polys = geom.get("coordinates") or []
        for poly in polys:
            if not poly:
                continue
            ring = [[round(float(p[0]), 5), round(float(p[1]), 5)] for p in poly[0]
                    if isinstance(p, list) and len(p) >= 2]
            if len(ring) >= 3:
                out.setdefault(nid, []).append(ring)
    return out


def _alt_ft(val: str, uom: str, code: str) -> tuple[float | None, str]:
    v = _num(val)
    if v is None:
        return None, ""
    u = uom.upper()
    if u == "FL":
        v *= 100.0
    elif u == "M":
        v /= 0.3048
    ref = {"HEI": "AGL", "ALT": "MSL", "STD": "pressure altitude"}.get(code.upper(), code)
    return v, ref


def parse_tfr_detail(xml_text: str) -> dict[str, Any]:
    """Floors, ceilings and times from one XNOTAM detail file (times are UTC)."""
    root = ET.fromstring(xml_text.lstrip("﻿"))
    not_el = root.find(".//Not")
    if not_el is None:
        raise ValueError("no NOTAM in the detail file")
    areas = []
    for a in not_el.iter("aseTFRArea"):
        lo, lo_ref = _alt_ft(_txt(a, "valDistVerLower"), _txt(a, "uomDistVerLower"),
                             _txt(a, "codeDistVerLower"))
        hi, hi_ref = _alt_ft(_txt(a, "valDistVerUpper"), _txt(a, "uomDistVerUpper"),
                             _txt(a, "codeDistVerUpper"))
        sched = a.find("ScheduleGroup")
        areas.append({
            "name": _txt(a, "txtName") or "Area",
            "lower_ft": lo, "lower_ref": lo_ref, "upper_ft": hi, "upper_ref": hi_ref,
            "from": iso_utc(_parse_time(_txt(sched, "dateEffective"))) if sched is not None
            else None,
            "to": iso_utc(_parse_time(_txt(sched, "dateExpire"))) if sched is not None
            else None,
        })
    uid = not_el.find("NotUid")
    tfr_not = not_el.find("TfrNot")
    text = ""
    for tag in ("txtDescrUSNS", "txtDescrTraditional"):
        el = not_el.find(f".//{tag}")
        if el is not None and el.text:
            text = el.text
            break
    return {
        "effective": iso_utc(_parse_time(_txt(not_el, "dateEffective"))),
        "expire": iso_utc(_parse_time(_txt(not_el, "dateExpire"))),
        "local_name": _clean(_txt(uid, "txtLocalName"), 120) if uid is not None else "",
        "reason": _txt(tfr_not, "codeType") if tfr_not is not None else "",
        "areas": areas,
        "text": _clean(text, MAX_TFR_TEXT),
    }


def tfr_item(entry: Mapping[str, Any], rings: list[list[list[float]]],
             detail: Mapping[str, Any] | None, detail_tried: bool) -> dict[str, Any]:
    nid = entry["notam_id"]
    kind = TFR_TYPES.get(entry.get("type", "").upper(), entry.get("type") or "TFR")
    rows = [
        ["NOTAM", f"FDC {nid}"],
        ["Type", kind],
        ["Where", entry.get("description") or ""],
        ["Facility", " ".join(x for x in (entry.get("facility"), entry.get("state")) if x)],
    ]
    base = top = None
    base_ref = top_ref = ""
    if detail and detail.get("areas"):
        base_ref = detail["areas"][0].get("lower_ref") or ""
        top_ref = detail["areas"][0].get("upper_ref") or ""
        lows = [a["lower_ft"] for a in detail["areas"] if a.get("lower_ft") is not None]
        highs = [a["upper_ft"] for a in detail["areas"] if a.get("upper_ft") is not None]
        base = min(lows) if lows else None
        top = max(highs) if highs else None
        for a in detail["areas"]:
            lo = "surface" if a.get("lower_ft") == 0 else (
                f"{_ft(a.get('lower_ft'))} {a.get('lower_ref') or ''}".strip())
            hi = f"{_ft(a.get('upper_ft'))} {a.get('upper_ref') or ''}".strip()
            when = ""
            if a.get("from") or a.get("to"):
                when = (f", {fmt_utc(_parse_time(a.get('from')))} to "
                        f"{fmt_utc(_parse_time(a.get('to')))}")
            rows.append([a.get("name") or "Area", f"{lo} to {hi}{when}"])
        rows.append(["In force", f"{fmt_utc(_parse_time(detail.get('effective')))} to "
                                 f"{fmt_utc(_parse_time(detail.get('expire')))}"])
        if detail.get("text"):
            rows.append(["NOTAM text", detail["text"]])
    elif detail_tried:
        rows.append(["Altitudes", "the NOTAM detail could not be read; see tfr.faa.gov"])
    else:
        rows.append(["Altitudes", "being read from the NOTAM; drawn flat until then"])
    page = tfr_page_url(nid)
    if page:
        rows.append(["Source", page])
    return {
        "kind": "tfr", "id": f"tfr-{nid}", "notam_id": nid,
        "name": f"TFR {nid}: {kind}", "hazard": "TFR", "hazard_label": "Flight restriction",
        "tfr_type": entry.get("type") or "", "base_ft": base, "top_ft": top,
        "base_ref": base_ref, "top_ref": top_ref,
        "valid_from": detail.get("effective") if detail else None,
        "valid_to": detail.get("expire") if detail else None,
        "rings": rings, "rows": rows, "source": TFR_CREDIT,
        "detail_known": bool(detail),
    }


async def fill_tfr_details(ids: Iterable[str], *, fetch: Fetch | None = None,
                           now: float | None = None,
                           max_n: int = TFR_DETAIL_MAX_PER_FILL) -> int:
    """Fetch missing or old detail files one at a time; return how many were read."""
    get = _fetcher(fetch)
    done = 0
    for nid in list(ids)[:max_n]:
        t = time.time() if now is None else now
        held = _TFR_DETAILS.get(nid)
        if held is not None:
            ttl = TFR_DETAIL_TTL_S if held[1] is not None else TFR_DETAIL_FAIL_TTL_S
            if t - held[0] < ttl:
                continue
        url = tfr_detail_url(nid)
        if url is None:
            continue
        try:
            data = await get(url)
            _TFR_DETAILS[nid] = (t, parse_tfr_detail(data.decode("utf-8-sig", "replace")))
            done += 1
        except (UpstreamError, httpx.HTTPError, ValueError, ET.ParseError):
            _TFR_DETAILS[nid] = (t, None)
    return done


def _schedule_fill(ids: list[str], fetch: Fetch | None) -> None:
    global _fill_task
    if not ids or (_fill_task is not None and not _fill_task.done()):
        return
    try:
        _fill_task = asyncio.get_running_loop().create_task(
            fill_tfr_details(ids, fetch=fetch))
    except RuntimeError:
        _fill_task = None


async def _load_json(url: str, fetch: Fetch | None) -> Any:
    data = await _fetcher(fetch)(url)
    return json.loads(_gunzip(data).decode("utf-8", "replace"))


async def tfrs(*, fetch: Fetch | None = None, now: float | None = None,
               fill_inline: bool = False) -> dict[str, Any]:
    now = time.time() if now is None else now
    lst = await TFR_LIST.get(lambda: _load_json(TFR_LIST_URL, fetch), now)
    shapes_doc = await TFR_SHAPES.get(lambda: _load_json(TFR_SHAPES_URL, fetch), now)
    entries = parse_tfr_list(lst) if lst is not None else []
    shapes = parse_tfr_shapes(shapes_doc) if shapes_doc is not None else {}
    missing = [e["notam_id"] for e in entries if e["notam_id"] in shapes and (
        e["notam_id"] not in _TFR_DETAILS or _TFR_DETAILS[e["notam_id"]][1] is None
        and now - _TFR_DETAILS[e["notam_id"]][0] >= TFR_DETAIL_FAIL_TTL_S)]
    if missing:
        if fill_inline:
            await fill_tfr_details(missing, fetch=fetch, now=now)
        else:
            _schedule_fill(missing, fetch)
    items, unshaped = [], []
    for e in entries:
        held = _TFR_DETAILS.get(e["notam_id"])
        rings = shapes.get(e["notam_id"], [])
        if not rings:
            unshaped.append({"notam_id": e["notam_id"], "type": e["type"],
                             "description": e["description"],
                             "url": tfr_page_url(e["notam_id"])})
            continue
        items.append(tfr_item(e, rings, held[1] if held else None, held is not None))
    return {"items": items, "unshaped": unshaped,
            "status": [TFR_LIST.status(now), TFR_SHAPES.status(now)]}


async def hazards(*, fetch: Fetch | None = None, now: float | None = None,
                  fill_inline: bool = False) -> dict[str, Any]:
    """SIGMET, AIRMET, international SIGMET, G-AIRMET and TFR, one list."""
    now = time.time() if now is None else now
    air = await AIRSIGMET.get(lambda: _load_json(AIRSIGMET_URL, fetch), now)
    intl = await ISIGMET.get(lambda: _load_json(ISIGMET_URL, fetch), now)
    gair = await GAIRMET.get(lambda: _load_json(GAIRMET_URL, fetch), now)
    tfr = await tfrs(fetch=fetch, now=now, fill_inline=fill_inline)
    items: list[dict[str, Any]] = []
    items += parse_airsigmet(air, now) if air is not None else []
    items += parse_isigmet(intl, now) if intl is not None else []
    items += parse_gairmet(gair, now) if gair is not None else []
    items += tfr["items"]
    statuses = [AIRSIGMET.status(now), ISIGMET.status(now), GAIRMET.status(now),
                *tfr["status"]]
    errors = [s["error"] for s in statuses if s["error"]]
    counts: dict[str, int] = {}
    for it in items:
        counts[it["kind"]] = counts.get(it["kind"], 0) + 1
    return {
        "items": items, "count": len(items), "counts": counts,
        "tfr_unshaped": tfr["unshaped"], "status": statuses,
        "error": " ".join(errors) or None,
        "attribution": f"{AWC_CREDIT}; {TFR_CREDIT}",
    }


# ---------------------------------------------------------------------------
# North Atlantic tracks
# ---------------------------------------------------------------------------

_NAT_COORD = re.compile(r"^(\d{2})(\d{2})?/(\d{2,3})(\d{2})?$")
_NAT_TRACK = re.compile(r"^([A-Z]) (\S+(?: \S+)+)$")
NAT_ISSUERS = {"CZQX": "Gander", "EGGX": "Shanwick"}


def nat_point(token: str) -> dict[str, Any]:
    """'54/50' -> 54N 50W; '5330/50' -> 53 30N 50W; a named fix keeps only its name."""
    m = _NAT_COORD.match(token)
    if not m:
        return {"name": token}
    lat = int(m.group(1)) + (int(m.group(2)) / 60.0 if m.group(2) else 0.0)
    lon = int(m.group(3)) + (int(m.group(4)) / 60.0 if m.group(4) else 0.0)
    return {"name": token, "lat": round(lat, 4), "lon": round(-lon, 4)}


def parse_nat(doc: Any, now: float | None = None) -> list[dict[str, Any]]:
    """Organised tracks from the FAA's NAT messages, one record per letter and window."""
    tracks: dict[tuple[str, str], dict[str, Any]] = {}
    for msg in doc if isinstance(doc, list) else []:
        if not isinstance(msg, Mapping):
            continue
        text = str(msg.get("condition_message") or "").replace("\r", "")
        lines = [ln.strip() for ln in text.split("\n")]
        frm = _parse_time(msg.get("start_datetime"))
        to = _parse_time(msg.get("end_datetime"))
        issuer = str(msg.get("icao_id") or "").upper()
        for i, line in enumerate(lines):
            m = _NAT_TRACK.match(line)
            if not m or i + 1 >= len(lines) or not lines[i + 1].startswith("EAST LVLS"):
                continue
            letter = m.group(1)
            tokens = m.group(2).rstrip("-").split()
            east = lines[i + 1][len("EAST LVLS"):].strip()
            west = ""
            nar = ""
            for follow in lines[i + 2:i + 6]:
                if follow.startswith("WEST LVLS"):
                    west = follow[len("WEST LVLS"):].strip()
                elif follow.startswith("NAR"):
                    nar = follow[3:].strip().rstrip("-")
            points = [nat_point(t) for t in tokens]
            eastbound = bool(east) and east.upper() != "NIL"
            rec = {
                "letter": letter, "points": points,
                "line": [[p["lon"], p["lat"]] for p in points if "lat" in p],
                "fixes": [p["name"] for p in points if "lat" not in p],
                "east_levels": east, "west_levels": west, "nar": nar,
                "direction": "eastbound" if eastbound else "westbound",
                "valid_from": iso_utc(frm), "valid_to": iso_utc(to),
                "issuer": NAT_ISSUERS.get(issuer, issuer),
                "current": (frm is None or now is None or frm <= now) and (
                    to is None or now is None or now <= to),
            }
            key = (letter, str(rec["valid_from"] or ""))
            tracks[key] = rec
    out = sorted(tracks.values(), key=lambda r: (r["valid_from"] or "", r["letter"]))
    for r in out:
        levels = r["east_levels"] if r["direction"] == "eastbound" else r["west_levels"]
        r["name"] = f"NAT track {r['letter']} ({r['direction']})"
        r["rows"] = [
            ["Track", f"{r['letter']}, {r['direction']}"],
            ["Valid", f"{fmt_utc(_parse_time(r['valid_from']))} to "
                      f"{fmt_utc(_parse_time(r['valid_to']))}"],
            ["Route", " ".join(p["name"] for p in r["points"])],
            ["Flight levels", levels or "not given"],
            ["Published by", r["issuer"]],
        ]
        if r["fixes"]:
            rows_note = ("named fixes " + ", ".join(r["fixes"]) +
                         " are listed, not drawn (no coordinates in the message)")
            r["rows"].append(["Drawn", f"oceanic points only; {rows_note}"])
        if r["nar"]:
            r["rows"].append(["North American routes", r["nar"]])
    return out


async def nat_tracks(*, fetch: Fetch | None = None,
                     now: float | None = None) -> dict[str, Any]:
    now = time.time() if now is None else now
    doc = await NAT.get(lambda: _load_json(NAT_URL, fetch), now)
    tracks = parse_nat(doc, now) if doc is not None else []
    current = [t for t in tracks if t["current"]]
    st = NAT.status(now)
    note = None
    if doc is not None and not tracks:
        note = "No North Atlantic tracks are published at the moment."
    elif tracks and not current:
        note = "No track set is in force right now; the latest published set is shown."
    return {"tracks": current or tracks, "count": len(current or tracks), "note": note,
            "status": st, "error": st["error"], "attribution": NAT_CREDIT}


def status(now: float | None = None) -> dict[str, Any]:
    now = time.time() if now is None else now
    return {"products": [p.status(now) for p in PRODUCTS],
            "tfr_details": len([1 for v in _TFR_DETAILS.values() if v[1] is not None]),
            "fair_use": "one request a minute per product at most, cached 5 to 30 minutes"}


__all__ = [
    "CATEGORIES", "Product", "UpstreamError", "decode_wx", "fill_tfr_details",
    "flight_category", "hazards", "metar_rows", "metars", "nat_tracks", "parse_airsigmet",
    "parse_gairmet", "parse_isigmet", "parse_metar_cache", "parse_nat", "parse_taf_cache",
    "parse_tfr_detail", "parse_tfr_list", "parse_tfr_shapes", "status", "taf", "tfrs",
]
