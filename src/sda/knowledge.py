"""Wikipedia articles, Wikimedia Commons photos and I'm Feeling Lucky for the globe.

Every source is keyless:

* Wikipedia geosearch (``list=geosearch``) for articles near a point, at most
  10 km out, the limit the API itself sets;
* the Wikipedia REST page summary for an article's extract, thumbnail and link;
* Wikimedia Commons geosearch over files (namespace 6) with ``imageinfo`` for
  photos near a point, each with its own author and licence;
* ``generator=random`` with ``prop=coordinates`` for I'm Feeling Lucky.

Answers are cached (24 hours for places, photos and summaries), each host is
asked through :func:`sda.hostthrottle.wait_turn`, and a failure or a 429 comes
back as a sentence in ``error``, never as an empty layer or a 500.
"""

from __future__ import annotations

import html
import math
import random
import re
import time
from typing import Any
from urllib.parse import quote

import httpx

from sda import hostthrottle

WIKI_HOST = "en.wikipedia.org"
WIKI_API = "https://en.wikipedia.org/w/api.php"
WIKI_SUMMARY = "https://en.wikipedia.org/api/rest_v1/page/summary/"
WIKI_PAGE = "https://en.wikipedia.org/wiki/"
COMMONS_HOST = "commons.wikimedia.org"
COMMONS_API = "https://commons.wikimedia.org/w/api.php"
USER_AGENT = "vantage/0.2 (worldview wikipedia and photos)"

MAX_RADIUS_M = 10_000
ARTICLE_LIMIT = 100
PHOTO_LIMIT = 50
THUMB_WIDTH = 320
LUCKY_TRIES = 3
LUCKY_BATCH = 20
CACHE_TTL_S = 24 * 3600.0
CACHE_MAX = 512
GRID_DEG = 0.001

ATTRIBUTION_WIKI = "Wikipedia contributors, CC BY-SA 4.0"
ATTRIBUTION_COMMONS = "Wikimedia Commons; each photo under the licence named on its card"

BUSY = "Wikipedia asked the app to slow down (HTTP 429); try again in a minute."
DOWN = "Wikipedia did not answer (offline or busy); move the map to try again."
COMMONS_BUSY = "Wikimedia Commons asked the app to slow down (HTTP 429); try again in a minute."
COMMONS_DOWN = "Wikimedia Commons did not answer (offline or busy); move the map to try again."
LUCKY_NOTE = "Wikipedia did not answer, so this is one of the app's own places instead."

# The places of PRESETS in worldview.html (the camera presets), copied as data
# so I'm Feeling Lucky still lands somewhere when Wikipedia is down. ``wiki``
# is the article title that describes the place.
LUCKY_FALLBACK: list[dict[str, Any]] = [
    {"name": "Washington DC", "lat": 38.90, "lon": -77.04, "wiki": "Washington, D.C."},
    {"name": "London", "lat": 51.51, "lon": -0.12, "wiki": "London"},
    {"name": "Moscow", "lat": 55.75, "lon": 37.62, "wiki": "Moscow"},
    {"name": "Beijing", "lat": 39.91, "lon": 116.39, "wiki": "Beijing"},
    {"name": "Tokyo", "lat": 35.69, "lon": 139.69, "wiki": "Tokyo"},
    {"name": "Dubai", "lat": 25.20, "lon": 55.27, "wiki": "Dubai"},
    {"name": "Sydney", "lat": -33.87, "lon": 151.21, "wiki": "Sydney"},
    {"name": "Cape Canaveral", "lat": 28.39, "lon": -80.60, "wiki": "Cape Canaveral"},
    {"name": "Baikonur Cosmodrome", "lat": 45.62, "lon": 63.34, "wiki": "Baikonur Cosmodrome"},
    {"name": "Tehran", "lat": 35.69, "lon": 51.39, "wiki": "Tehran"},
    {"name": "Pyongyang", "lat": 39.02, "lon": 125.75, "wiki": "Pyongyang"},
    {"name": "The Pentagon", "lat": 38.8719, "lon": -77.0558, "wiki": "The Pentagon"},
    {"name": "Shanghai", "lat": 31.23, "lon": 121.47, "wiki": "Shanghai"},
    {"name": "New Delhi", "lat": 28.61, "lon": 77.21, "wiki": "New Delhi"},
    {"name": "Austin TX", "lat": 30.27, "lon": -97.74, "wiki": "Austin, Texas"},
    {"name": "NORAD Cheyenne Mtn", "lat": 38.74, "lon": -104.86,
     "wiki": "Cheyenne Mountain Complex"},
    {"name": "Vandenberg SFB", "lat": 34.74, "lon": -120.57,
     "wiki": "Vandenberg Space Force Base"},
    {"name": "Diego Garcia", "lat": -7.32, "lon": 72.41, "wiki": "Diego Garcia"},
    {"name": "Pine Gap", "lat": -23.80, "lon": 133.74, "wiki": "Pine Gap"},
]

_TAG_RE = re.compile(r"<[^>]*>")
_SPACE_RE = re.compile(r"\s+")

# key -> (monotonic time, value)
_cache: dict[tuple[Any, ...], tuple[float, Any]] = {}


def clear_cache() -> None:
    """Forget every cached answer (tests)."""
    _cache.clear()


def _cached(key: tuple[Any, ...]) -> Any:
    hit = _cache.get(key)
    if hit is not None and time.monotonic() - hit[0] < CACHE_TTL_S:
        return hit[1]
    return None


def _store(key: tuple[Any, ...], value: Any) -> None:
    if len(_cache) >= CACHE_MAX:
        _cache.pop(next(iter(_cache)))
    _cache[key] = (time.monotonic(), value)


# ---------------------------------------------------------------- parsing


def _num(v: Any) -> float | None:
    if isinstance(v, bool) or not isinstance(v, (int, float)):
        return None
    f = float(v)
    return f if math.isfinite(f) else None


def plain_text(value: Any, limit: int = 400) -> str:
    """HTML from Commons metadata as one line of plain text, at most ``limit`` characters."""
    if not isinstance(value, str):
        return ""
    text = _SPACE_RE.sub(" ", html.unescape(_TAG_RE.sub(" ", value))).strip()
    if len(text) > limit:
        text = text[: limit - 3].rstrip() + "..."
    return text


def page_url(title: str) -> str:
    """The English Wikipedia URL of an article title."""
    return WIKI_PAGE + quote(title.replace(" ", "_"), safe="(),'!:")


def distance_m(lat1: float, lon1: float, lat2: float, lon2: float) -> float:
    """Great-circle distance on a 6,371 km sphere, metres (display only)."""
    p1, p2 = math.radians(lat1), math.radians(lat2)
    dp, dl = p2 - p1, math.radians(lon2 - lon1)
    a = math.sin(dp / 2) ** 2 + math.cos(p1) * math.cos(p2) * math.sin(dl / 2) ** 2
    return 2 * 6_371_000.0 * math.asin(min(1.0, math.sqrt(a)))


def parse_geosearch(data: Any) -> list[dict[str, Any]]:
    """Articles from a ``list=geosearch`` answer, nearest first.

    ``kind`` is the article's Wikipedia coordinate type when the answer has one
    (``gsprop=type``): landmark, city, edu, event, adm2nd and so on.
    """
    rows: list[dict[str, Any]] = []
    if not isinstance(data, dict):
        return rows
    hits = (data.get("query") or {}).get("geosearch") or []
    for h in hits:
        if not isinstance(h, dict):
            continue
        lat, lon = _num(h.get("lat")), _num(h.get("lon"))
        title = h.get("title")
        if lat is None or lon is None or not isinstance(title, str) or not title:
            continue
        dist = _num(h.get("dist"))
        kind = h.get("type")
        rows.append({
            "title": title,
            "lat": lat,
            "lon": lon,
            "dist_m": round(dist, 1) if dist is not None else None,
            "pageid": h.get("pageid"),
            "kind": kind if isinstance(kind, str) and kind else None,
        })
    rows.sort(key=lambda r: r["dist_m"] if r["dist_m"] is not None else math.inf)
    return rows


def _dict(v: Any) -> dict[str, Any]:
    return v if isinstance(v, dict) else {}


def _meta(ext: dict[str, Any], key: str, limit: int = 400) -> str:
    v = ext.get(key)
    return plain_text(v.get("value") if isinstance(v, dict) else None, limit)


def _earth_coord(page: dict[str, Any]) -> tuple[float, float] | None:
    for c in page.get("coordinates") or []:
        if not isinstance(c, dict) or c.get("globe", "earth") != "earth":
            continue
        lat, lon = _num(c.get("lat")), _num(c.get("lon"))
        if lat is not None and lon is not None:
            return lat, lon
    return None


def parse_commons(
    data: Any, lat: float | None = None, lon: float | None = None,
) -> list[dict[str, Any]]:
    """Photos from a Commons ``generator=geosearch`` answer with ``imageinfo``.

    Each row has ``title`` (without "File:"), ``lat``, ``lon``, ``dist_m`` (from
    ``lat``/``lon`` when given), ``pageid``, ``thumb_url``, ``page_url``,
    ``image_url``, ``author``, ``license``, ``description`` and ``taken``.
    Files with no thumbnail or no position on Earth are left out.
    """
    rows: list[dict[str, Any]] = []
    if not isinstance(data, dict):
        return rows
    pages = (data.get("query") or {}).get("pages") or []
    if isinstance(pages, dict):  # formatversion=1 keys pages by id
        pages = list(pages.values())
    for p in pages:
        if not isinstance(p, dict):
            continue
        where = _earth_coord(p)
        infos = p.get("imageinfo") or []
        info = infos[0] if infos and isinstance(infos[0], dict) else None
        if where is None or info is None:
            continue
        thumb = info.get("thumburl")
        page = info.get("descriptionurl")
        if not isinstance(thumb, str) or not thumb.startswith("https://"):
            continue
        if not isinstance(page, str) or not page.startswith("https://"):
            page = "https://commons.wikimedia.org/wiki/" + quote(str(p.get("title", "")))
        ext = _dict(info.get("extmetadata"))
        title = str(p.get("title") or "")
        name = _meta(ext, "ObjectName", 160) or title.removeprefix("File:").rsplit(".", 1)[0]
        dist = (round(distance_m(lat, lon, where[0], where[1]), 1)
                if lat is not None and lon is not None else None)
        image = info.get("url")
        rows.append({
            "title": name,
            "file": title,
            "lat": where[0],
            "lon": where[1],
            "dist_m": dist,
            "pageid": p.get("pageid"),
            "thumb_url": thumb,
            "page_url": page,
            "image_url": (image if isinstance(image, str) and image.startswith("https://")
                          else None),
            "author": _meta(ext, "Artist", 120),
            "license": _meta(ext, "LicenseShortName", 60),
            "description": _meta(ext, "ImageDescription", 300),
            "taken": _meta(ext, "DateTimeOriginal", 60).split(" (")[0],
        })
    rows.sort(key=lambda r: r["dist_m"] if r["dist_m"] is not None else math.inf)
    return rows


def parse_random(data: Any) -> list[dict[str, Any]]:
    """Articles from a ``generator=random`` answer; ``lat``/``lon`` only when on Earth."""
    rows: list[dict[str, Any]] = []
    if not isinstance(data, dict):
        return rows
    pages = (data.get("query") or {}).get("pages") or []
    if isinstance(pages, dict):
        pages = list(pages.values())
    for p in pages:
        if not isinstance(p, dict) or not isinstance(p.get("title"), str):
            continue
        row: dict[str, Any] = {"title": p["title"], "pageid": p.get("pageid")}
        where = _earth_coord(p)
        if where is not None:
            row["lat"], row["lon"] = where
        rows.append(row)
    return rows


def parse_summary(data: Any) -> dict[str, Any] | None:
    """The fields a card needs from a REST page summary, or None for a bad answer."""
    if not isinstance(data, dict) or not isinstance(data.get("title"), str):
        return None
    thumb = _dict(data.get("thumbnail"))
    desktop = _dict(_dict(data.get("content_urls")).get("desktop"))
    coords = _dict(data.get("coordinates"))
    url = desktop.get("page")
    thumb_url = thumb.get("source")
    out: dict[str, Any] = {
        "title": data["title"],
        "kind": str(data.get("type") or "standard"),
        "description": plain_text(data.get("description"), 200),
        "extract": plain_text(data.get("extract"), 1200),
        "thumb_url": thumb_url if isinstance(thumb_url, str)
        and thumb_url.startswith("https://") else None,
        "page_url": url if isinstance(url, str) and url.startswith("https://")
        else page_url(data["title"]),
        "lat": _num(coords.get("lat")),
        "lon": _num(coords.get("lon")),
        "attribution": ATTRIBUTION_WIKI,
    }
    return out


def pick_lucky(candidates: list[dict[str, Any]], rng: random.Random) -> dict[str, Any] | None:
    """A random candidate that has coordinates, or None when none has."""
    placed = [c for c in candidates
              if _num(c.get("lat")) is not None and _num(c.get("lon")) is not None]
    if not placed:
        return None
    return placed[rng.randrange(len(placed))]


# ---------------------------------------------------------------- fetching


async def fetch_json(
    url: str, params: dict[str, Any] | None = None, host: str = WIKI_HOST,
) -> tuple[Any, int]:
    """(JSON answer or None, HTTP status, 0 when the call itself failed)."""
    await hostthrottle.wait_turn(host)
    try:
        async with httpx.AsyncClient(
            timeout=15.0, headers={"User-Agent": USER_AGENT}, follow_redirects=True,
        ) as client:
            resp = await client.get(url, params=params)
    except httpx.HTTPError:
        return None, 0
    if resp.status_code != 200:
        return None, resp.status_code
    try:
        return resp.json(), 200
    except ValueError:
        return None, 0


def _snap(v: float) -> float:
    return round(round(v / GRID_DEG) * GRID_DEG, 6)


async def nearby(lat: float, lon: float, radius_m: int) -> dict[str, Any]:
    """Wikipedia articles within ``radius_m`` (checked by the route) of a point."""
    lat, lon = _snap(lat), _snap(lon)
    key = ("nearby", lat, lon, radius_m)
    rows = _cached(key)
    out: dict[str, Any] = {"lat": lat, "lon": lon, "radius_m": radius_m,
                           "attribution": ATTRIBUTION_WIKI}
    if rows is None:
        data, status = await fetch_json(WIKI_API, {
            "action": "query", "list": "geosearch", "gscoord": f"{lat}|{lon}",
            "gsradius": radius_m, "gslimit": ARTICLE_LIMIT, "gsprop": "type",
            "format": "json",
            "formatversion": 2,
        })
        if data is None or "error" in data:
            out.update(articles=[], count=0, error=BUSY if status == 429 else DOWN)
            return out
        rows = parse_geosearch(data)
        _store(key, rows)
    out.update(articles=rows, count=len(rows))
    return out


async def photos(lat: float, lon: float, radius_m: int) -> dict[str, Any]:
    """Wikimedia Commons photos within ``radius_m`` of a point."""
    lat, lon = _snap(lat), _snap(lon)
    key = ("photos", lat, lon, radius_m)
    rows = _cached(key)
    out: dict[str, Any] = {"lat": lat, "lon": lon, "radius_m": radius_m,
                           "attribution": ATTRIBUTION_COMMONS}
    if rows is None:
        data, status = await fetch_json(COMMONS_API, {
            "action": "query", "generator": "geosearch", "ggsnamespace": 6,
            "ggscoord": f"{lat}|{lon}", "ggsradius": radius_m, "ggslimit": PHOTO_LIMIT,
            "prop": "coordinates|imageinfo", "colimit": "max", "iiprop": "url|extmetadata",
            "iiurlwidth": THUMB_WIDTH,
            "iiextmetadatafilter": "Artist|LicenseShortName|ImageDescription|DateTimeOriginal"
                                   "|ObjectName",
            "format": "json", "formatversion": 2,
        }, host=COMMONS_HOST)
        if data is None or "error" in data:
            out.update(photos=[], count=0, error=COMMONS_BUSY if status == 429 else COMMONS_DOWN)
            return out
        rows = parse_commons(data, lat, lon)
        _store(key, rows)
    out.update(photos=rows, count=len(rows))
    return out


async def summary(title: str) -> dict[str, Any]:
    """An article's extract, thumbnail and link; ``error`` holds a sentence on failure."""
    key = ("summary", title)
    hit = _cached(key)
    if hit is not None:
        return dict(hit)
    data, status = await fetch_json(WIKI_SUMMARY + quote(title.replace(" ", "_"), safe=""))
    parsed = parse_summary(data) if data is not None else None
    if parsed is None:
        if status == 404:
            msg = f"Wikipedia has no article named {title}."
        else:
            msg = BUSY if status == 429 else DOWN
        return {"title": title, "page_url": page_url(title), "error": msg,
                "attribution": ATTRIBUTION_WIKI}
    _store(key, parsed)
    return dict(parsed)


async def lucky(rng: random.Random | None = None) -> dict[str, Any]:
    """A random geotagged article with its summary, or a preset place when Wikipedia fails.

    Up to :data:`LUCKY_TRIES` batches of :data:`LUCKY_BATCH` random articles are
    asked for; about one article in four carries coordinates, so the first batch
    almost always holds one.
    """
    rng = rng or random.Random()
    for _ in range(LUCKY_TRIES):
        data, status = await fetch_json(WIKI_API, {
            "action": "query", "generator": "random", "grnnamespace": 0,
            "grnlimit": LUCKY_BATCH, "prop": "coordinates", "format": "json",
            "formatversion": 2,
        })
        if data is None:
            if status == 429:
                break
            continue
        pick = pick_lucky(parse_random(data), rng)
        if pick is None:
            continue
        card = await summary(pick["title"])
        out = {**card, "title": pick["title"], "lat": pick["lat"], "lon": pick["lon"],
               "pageid": pick.get("pageid"), "source": "wikipedia"}
        out.pop("error", None)
        out.setdefault("page_url", page_url(pick["title"]))
        out["attribution"] = ATTRIBUTION_WIKI
        return out
    place = LUCKY_FALLBACK[rng.randrange(len(LUCKY_FALLBACK))]
    return {
        "title": place["name"], "lat": place["lat"], "lon": place["lon"],
        "wiki": place["wiki"], "page_url": page_url(place["wiki"]),
        "source": "fallback", "note": LUCKY_NOTE, "attribution": ATTRIBUTION_WIKI,
    }
