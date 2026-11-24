"""Keyless road cameras read straight from public agencies, and the HLS CORS probe.

The bulk of the camera catalog is the Argus export (sda.cameras). This module
adds cameras that export lacks or holds badly, each read from the agency that
runs them, and decides which HLS streams the browser can play straight from
their operator.

Sources (``EXTRA_SOURCES``), all keyless and published by a public agency. The
list and the parsing follow osiris (https://github.com/simplifaisoul/osiris, MIT,
commit 231881e430f3338bb9f137482b070f9f8c612ce3, files under
``src/app/api/cctv/``: ``scotland.ts``, ``mississippi.ts``, ``stream/route.ts``,
``idaho.ts``, ``ibi511.ts``, and ``tools/generate-mississippi-catalogue.mjs``):

* ``traffic-scotland``: Transport Scotland's trunk road cameras from
  ``/tsis/cameras``. Traffic Scotland's copyright page forbids linking to the
  camera images and using them on private networks, so these are link-only
  (feed kind ``page``, never fetched or played), as cameras.LINK_ONLY_SOURCES
  does for other operators with such terms.
* ``mdot-mississippi``: Mississippi DOT camera sites from the MDOTtraffic map's
  ``LoadCameraData`` page method, one pin per site, live HLS. MDOT moves streams
  between its Wowza servers, so the catalog keeps the site and the server is
  found when a camera is opened (``locate_mdot_stream``, behind
  ``GET /api/cameras/{rid}/stream``). It supersedes the opencctv_msdot rows in
  the Argus export, whose stream servers are written in and go stale.
* ``idaho-511``: ITD and ACHD cameras from 511.idaho.gov (IBI 511 DataTables
  endpoint, paged 100 rows at a time), stills with real place names.

Every extra row is built as an Argus-style feature and passed through
``cameras.normalize_feature``, so the same filters apply: plain public http(s)
URLs only, no login in a URL, no scanned-device or home dynamic-DNS host, and
EXCLUDED_SOURCES dropped.

The HLS probe: Argus marks about 12,700 HLS streams as not embeddable
(``directEligible`` false), so they count as unplayable. Most agencies do send
``Access-Control-Allow-Origin`` on their playlists and segments, which is all
hls.js needs. ``probe_hls_hosts`` asks one playlist per host, and its first
child (variant playlist or segment), with an Origin header, and passes the host
when both answer with ``*`` or our origin. ``CORS_HLS_HOSTS`` is the result of
that probe on 2026-11-23, applied at every import so the count does not depend
on the network; ``python -m sda.cameras import --probe-hls`` runs it afresh.

Coordinates are geodetic degrees as the agencies publish them. Nothing here
touches an inertial frame.
"""

from __future__ import annotations

import ipaddress
import json
import re
import time
from collections.abc import Callable, Iterable, Iterator
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass, field
from typing import Any
from urllib.parse import quote, urljoin, urlparse

from sda.cameras import CameraRow, _http_url, normalize_feature

USER_AGENT = "sda-camera-import/1.0 (keyless public camera catalog)"
PROBE_ORIGIN = "http://127.0.0.1:8010"

#: Hosts whose HLS playlists, and the first child of each, answered with
#: Access-Control-Allow-Origin (``*`` or the asking origin) when probed on
#: 2026-11-23 from a sample camera on each host. Rows on these hosts are marked
#: playable at import. ``--probe-hls`` re-measures instead.
CORS_HLS_HOSTS: frozenset[str] = frozenset({
    "211.34.248.240", "216.155.78.8", "34.104.32.249.nip.io", "558312d54930d.streamlock.net",
    "565c3c746b763.streamlock.net", "5790d294af2dc.streamlock.net",
    "584b389d712f9.streamlock.net", "5a1178b42cc03.streamlock.net",
    "5b5d5bdb0d55e.streamlock.net", "5b8d2cbe62ad6.streamlock.net", "61.40.94.13",
    "6218ad7d8018a.streamlock.net", "637bef0325205.streamlock.net", "ape.hls.camzonecdn.com",
    "atcs.tasikmalayakota.go.id", "b7.hdrelay.com", "b9.hdrelay.com",
    "cambsasyplaya.gesell.com.ar", "camera1.iticfoundation.org", "camerai1.iticfoundation.org",
    "cams1.csn-tt.com", "camsecure.co", "camsecure.uk", "carcctv.daegu.go.kr", "cctv1.dot.wi.gov",
    "cctv2.dot.wi.gov", "cctvjss.jogjakota.go.id", "digilive.rcs-rds.ro",
    "elephants.hls.camzonecdn.com", "gimpo.cctvstream.net", "gjtic.go.kr",
    "its-stream2.busan.go.kr", "its-stream3.busan.go.kr", "its-stream4.busan.go.kr",
    "its-stream5.busan.go.kr", "its-stream6.busan.go.kr", "its-stream9.busan.go.kr",
    "its.ansan.go.kr", "its.chungju.go.kr", "itsvideo.arlingtonva.us", "kamera.task.gda.pl",
    "kukaj.profi-net.sk", "live3.brownrice.com", "live4.brownrice.com", "ls.tkchopin.pl",
    "mcleansfs1.us-east-1.skyvdn.com", "mcleansfs2.us-east-1.skyvdn.com",
    "mcleansfs3.us-east-1.skyvdn.com", "mcleansfs4.us-east-1.skyvdn.com",
    "mcleansfs5.us-east-1.skyvdn.com", "media-sfs5.vdotcameras.com", "mms.iptv.unideb.hu",
    "polarplunge.hls.camzonecdn.com", "publicstreamer1.cotrip.org", "publicstreamer2.cotrip.org",
    "publicstreamer3.cotrip.org", "publicstreamer4.cotrip.org", "s18.us-east-1.skyvdn.com",
    "s19.us-east-1.skyvdn.com", "s2.ozarkstrafficoneview.com", "s20.us-east-1.skyvdn.com",
    "s51.nysdot.skyvdn.com", "s52.nysdot.skyvdn.com", "s53.nysdot.skyvdn.com",
    "s57.us-east-1.skyvdn.com", "s58.nysdot.skyvdn.com", "s7.nysdot.skyvdn.com",
    "s9.nysdot.skyvdn.com", "sejongn2.kr", "sfs01-traveler.modot.mo.gov",
    "sfs03-traveler.modot.mo.gov", "skysfs3.trafficwise.org", "skysfs4.trafficwise.org",
    "stream.bantulkab.go.id", "stream.iwcpinc.com", "stream.myt.mu",
    "streamingshvn1.mdottraffic.com", "strmr10.sha.maryland.gov", "strmr3.sha.maryland.gov",
    "strmr5.sha.maryland.gov", "utis.changwon.go.kr", "video.deldot.gov", "video.dot.state.mn.us",
    "video2.iowadot.gov", "video3.iowadot.gov", "video4.iowadot.gov", "vtc1.roadsummary.com",
    "webcctv.its.ulsan.kr", "wink.njta.com", "wlbt-wowza.streamguys1.com", "wowza.pohang.go.kr",
    "wowza2.pohang.go.kr", "wzmedia.dot.ca.gov",
})


# ---------------------------------------------------------------------------
# Sources
# ---------------------------------------------------------------------------


def normalize_extra_url(url: Any) -> str:
    """The URL when it is a public http(s) URL the catalog would keep, else ''."""
    return _http_url(url)


def _feature(
    cam_id: str, lat: float, lon: float, *, name: str, source: str, feed_type: str,
    feed_url: str, city: str = "", country: str = "", player_url: str = "",
    update_ms: int = 60000, cam_type: str = "traffic", stream_url: str = "",
) -> dict[str, Any]:
    return {
        "type": "Feature",
        "geometry": {"type": "Point", "coordinates": [lon, lat]},
        "properties": {
            "id": cam_id, "name": name, "type": cam_type, "city": city, "country": country,
            "source": source, "feedType": feed_type, "feedUrl": feed_url,
            "streamUrl": stream_url, "playerUrl": player_url, "updateRate": update_ms,
            "directEligible": True,
        },
    }


def _rows(features: Iterable[dict[str, Any]]) -> Iterator[CameraRow]:
    for feat in features:
        row = normalize_feature(feat)
        if row is not None:
            yield row


def _num(value: Any) -> float | None:
    try:
        out = float(value)
    except (TypeError, ValueError):
        return None
    return out if out == out and abs(out) != float("inf") else None


def _clean(value: Any) -> str:
    return re.sub(r"\s+", " ", value).strip() if isinstance(value, str) else ""


def _inside(lat: float, lon: float, box: tuple[float, float, float, float]) -> bool:
    return box[0] <= lat <= box[1] and box[2] <= lon <= box[3]


# -- Traffic Scotland ---------------------------------------------------------

SCOTLAND_URL = "https://www.traffic.gov.scot/tsis/cameras"
SCOTLAND_PAGE = "https://www.traffic.gov.scot/traffic-cameras"
_SCOTLAND_BOX = (54.6, 60.9, -8.7, -0.7)


def parse_scotland(payload: Any) -> Iterator[CameraRow]:
    """Rows of /tsis/cameras as link-only cameras (Traffic Scotland's terms)."""
    results = payload.get("results") if isinstance(payload, dict) else None
    if not isinstance(results, list):
        return iter(())

    def gen() -> Iterator[dict[str, Any]]:
        for site in results:
            if not isinstance(site, dict):
                continue
            sid = str(site.get("sid") or "")
            lat, lon = _num(site.get("lat")), _num(site.get("lng"))
            if not re.fullmatch(r"\d{1,5}", sid) or lat is None or lon is None:
                continue
            if not _inside(lat, lon, _SCOTLAND_BOX):
                continue
            region = _clean(site.get("region"))
            # One link per camera (a shared URL would fold them into one row at
            # dedupe); the fragment names the camera on Traffic Scotland's list.
            page = f"{SCOTLAND_PAGE}#camera-{sid}"
            yield _feature(
                f"traffic-scotland:{sid}", lat, lon,
                name=_clean(site.get("title")) or f"Traffic Scotland camera {sid}",
                source="traffic-scotland", feed_type="iframe", feed_url=page,
                player_url=page, city=f"{region}, Scotland" if region else "Scotland",
                country="GB",
            )

    return _rows(gen())


# -- Mississippi DOT ------------------------------------------------------------

MDOT_BASE = "https://www.mdottraffic.com"
MDOT_URL = MDOT_BASE + "/default.aspx/LoadCameraData"
MDOT_SITE = MDOT_BASE + "/mapbubbles/camerasite.aspx?site={site}"
MDOT_SITE_RE = re.compile(r"https://www\.mdottraffic\.com/mapbubbles/camerasite\.aspx\?site=(\d{1,5})")
_MDOT_BOX = (30.0, 35.1, -91.7, -88.0)
#: MDOT's Wowza frame addresses, the only thing a site page says about its streams.
_MDOT_FRAME = re.compile(
    r"https://(streaming[a-z0-9]*\.mdottraffic\.com)/thumbnail\?application=([A-Za-z0-9_-]+)"
    r"&(?:amp;)?streamname=([A-Za-z0-9_-]+)\.stream"
)


def parse_mdot(payload: Any) -> Iterator[CameraRow]:
    """LoadCameraData markers as one HLS camera per site, located when opened."""
    markers = payload.get("d") if isinstance(payload, dict) else None
    if not isinstance(markers, list):
        return iter(())

    def gen() -> Iterator[dict[str, Any]]:
        for m in markers:
            if not isinstance(m, dict):
                continue
            hit = re.fullmatch(r"camsite_(\d{1,5})", str(m.get("markerid") or ""))
            lat, lon = _num(m.get("lat")), _num(m.get("lon"))
            if not hit or lat is None or lon is None or not _inside(lat, lon, _MDOT_BOX):
                continue
            site = hit.group(1)
            url = MDOT_SITE.format(site=site)
            yield _feature(
                f"mdot-mississippi:{site}", lat, lon,
                name=_clean(m.get("tooltip")) or f"Mississippi camera site {site}",
                source="mdot-mississippi", feed_type="m3u8", feed_url=url, stream_url=url,
                player_url=url, city="Mississippi", country="US",
            )

    return _rows(gen())


def locate_mdot(html: str) -> tuple[str, str] | None:
    """A site page -> (playlist URL, still URL) of its first camera, or None."""
    m = _MDOT_FRAME.search(html or "")
    if not m:
        return None
    host, app, name = m.groups()
    return (
        f"https://{host}/{app}/{name}.stream/playlist.m3u8",
        f"https://{host}/thumbnail?application={app}&streamname={name}.stream"
        "&size=1280x720&fitmode=letterbox&format=jpg",
    )


_MDOT_FOUND_TTL_S = 30 * 60.0
_MDOT_FAILED_TTL_S = 60.0
_MDOT_CACHE_MAX = 2000
_mdot_cache: dict[str, tuple[float, tuple[str, str] | None]] = {}


async def locate_mdot_stream(site_url: str, client: Any = None) -> tuple[str, str] | None:
    """Where a site's stream is now. *site_url* comes from the catalog, never a request.

    Found answers are kept 30 minutes, failures one minute, so a camera many
    viewers open costs MDOT one page read per half hour.
    """
    if not MDOT_SITE_RE.fullmatch(site_url or ""):
        return None
    now = time.monotonic()
    hit = _mdot_cache.get(site_url)
    if hit is not None and now < hit[0]:
        return hit[1]
    import httpx

    owned = client is None
    http = client or httpx.AsyncClient(timeout=10.0, headers={"User-Agent": USER_AGENT})
    found: tuple[str, str] | None = None
    try:
        resp = await http.get(site_url, headers={"Accept": "text/html"})
        if resp.status_code == 200:
            found = locate_mdot(resp.text)
    except Exception:
        found = None
    finally:
        if owned:
            await http.aclose()
    if len(_mdot_cache) >= _MDOT_CACHE_MAX:
        _mdot_cache.clear()
    _mdot_cache[site_url] = (now + (_MDOT_FOUND_TTL_S if found else _MDOT_FAILED_TTL_S), found)
    return found


# -- Idaho 511 ----------------------------------------------------------------

IDAHO_BASE = "https://511.idaho.gov"
IDAHO_URL = IDAHO_BASE + "/List/GetData/Cameras"
_IDAHO_BOX = (41.98, 49.01, -117.25, -111.0)
#: Neighbours' border cameras Idaho republishes; they are not Idaho's.
_IDAHO_SKIP_AGENCIES = frozenset({"UDOT", "ODOT", "WSDOT", "MTD", "WYDOT", "DriveBC", "NDot"})
_CODE_PREFIX = re.compile(r"^[A-Z]{2,8}-?\d*\s*:\s*")


def _ibi_label(rec: dict[str, Any]) -> str:
    loc = _CODE_PREFIX.sub("", _clean(rec.get("location")))
    if loc and loc != "N/A" and " " in loc:
        return loc
    road = _clean(rec.get("roadway"))
    if not road or road == "N/A":
        return loc if loc and loc != "N/A" else ""
    direction = _clean(rec.get("direction"))
    return f"{road} {direction}" if direction and direction != "N/A" else road


def parse_idaho(payload: Any) -> Iterator[CameraRow]:
    """IBI 511 DataTables rows as still cameras with place names."""
    data = payload.get("data") if isinstance(payload, dict) else None
    if not isinstance(data, list):
        return iter(())

    def gen() -> Iterator[dict[str, Any]]:
        for rec in data:
            if not isinstance(rec, dict) or not isinstance(rec.get("id"), int):
                continue
            if rec.get("source") in _IDAHO_SKIP_AGENCIES:
                continue
            images = rec.get("images")
            img = images[0] if isinstance(images, list) and images else None
            if not isinstance(img, dict) or img.get("blocked") or img.get("disabled"):
                continue
            path = img.get("imageUrl")
            if not isinstance(path, str) or not re.fullmatch(r"/map/Cctv/\d{1,9}", path):
                continue
            geo = ((rec.get("latLng") or {}).get("geography") or {}).get("wellKnownText")
            m = re.fullmatch(
                r"\s*POINT\s*\(\s*(-?\d+(?:\.\d+)?)\s+(-?\d+(?:\.\d+)?)\s*\)\s*",
                geo if isinstance(geo, str) else "", re.IGNORECASE,
            )
            if not m:
                continue
            lon, lat = float(m.group(1)), float(m.group(2))
            if not _inside(lat, lon, _IDAHO_BOX):
                continue
            city = _clean(rec.get("city"))
            yield _feature(
                f"idaho-511:{rec['id']}", lat, lon,
                name=_ibi_label(rec) or f"ITD camera {rec['id']}",
                source="idaho-511", feed_type="image", feed_url=IDAHO_BASE + path,
                player_url=IDAHO_BASE + "/cctv", city=city if city and city != "N/A" else "Idaho",
                country="US",
            )

    return _rows(gen())


# -- loading --------------------------------------------------------------------


def _get_json(client: Any, url: str) -> Any:
    resp = client.get(url, headers={"Accept": "application/json"})
    resp.raise_for_status()
    return resp.json()


def _load_mdot(client: Any, url: str) -> Any:
    resp = client.post(
        url, content="{}",
        headers={"Content-Type": "application/json; charset=utf-8", "Accept": "application/json"},
    )
    resp.raise_for_status()
    return resp.json()


def ibi511_query(start: int, length: int = 100) -> str:
    """The URL-encoded DataTables ``query`` parameter for one page."""
    query = {
        "columns": [{"data": None, "name": ""}, {"name": "sortOrder", "s": True},
                    {"name": "roadway", "s": True}, {"data": 3, "name": ""}],
        "order": [{"column": 1, "dir": "asc"}],
        "start": start, "length": length, "search": {"value": ""},
    }
    return quote(json.dumps(query, separators=(",", ":")))


def _load_ibi511(client: Any, url: str) -> Any:
    """Every page of an IBI 511 camera list, merged into one ``data`` list."""
    rows: list[Any] = []
    total = 0
    start = 0
    for _ in range(60):  # safety bound, about 6,000 cameras
        resp = client.get(
            f"{url}?query={ibi511_query(start)}&lang=en",
            headers={"X-Requested-With": "XMLHttpRequest", "Accept": "application/json"},
        )
        resp.raise_for_status()
        page = resp.json()
        data = page.get("data") if isinstance(page, dict) else None
        if not isinstance(data, list) or not data:
            break
        rows.extend(data)
        total = int(page.get("recordsTotal") or 0)
        start += 100
        if start >= total:
            break
    if total and len(rows) < total * 0.95:
        raise RuntimeError(f"short read: {len(rows)} of {total} rows")
    return {"data": rows, "recordsTotal": total}


@dataclass(frozen=True)
class ExtraSource:
    """One keyless agency camera list."""

    name: str
    url: str
    publisher: str
    parse: Callable[[Any], Iterator[CameraRow]]
    load: Callable[[Any, str], Any] = field(default=_get_json)
    licence: str = ""
    #: Argus sources this one replaces; their rows are left out of the import.
    supersedes: tuple[str, ...] = ()


EXTRA_SOURCES: tuple[ExtraSource, ...] = (
    ExtraSource(
        "traffic-scotland", SCOTLAND_URL, "Transport Scotland (Traffic Scotland)",
        parse_scotland,
        licence="Camera images Crown copyright, Scottish Government; linking to the images is "
                "not permitted, so the cameras are listed as links to traffic.gov.scot",
    ),
    ExtraSource(
        "mdot-mississippi", MDOT_URL, "Mississippi Department of Transportation (MDOTtraffic)",
        parse_mdot, load=_load_mdot,
        licence="Public agency feed, keyless, no licence stated; streams stay MDOT's",
        supersedes=("opencctv_msdot",),
    ),
    ExtraSource(
        "idaho-511", IDAHO_URL, "Idaho Transportation Department (511.idaho.gov)",
        parse_idaho, load=_load_ibi511,
        licence="Public agency feed, keyless, no licence stated; images stay ITD's and ACHD's",
    ),
)

SOURCE_NAMES: tuple[str, ...] = tuple(s.name for s in EXTRA_SOURCES)


def select_sources(spec: str) -> tuple[ExtraSource, ...]:
    """``all`` or a comma list of source names. Unknown names raise ValueError."""
    wanted = [p.strip() for p in (spec or "").split(",") if p.strip()]
    if not wanted:
        return ()
    if wanted == ["all"]:
        return EXTRA_SOURCES
    by_name = {s.name: s for s in EXTRA_SOURCES}
    unknown = [w for w in wanted if w not in by_name]
    if unknown:
        raise ValueError(
            f"unknown camera source(s): {', '.join(unknown)}; known: {', '.join(SOURCE_NAMES)}"
        )
    return tuple(by_name[w] for w in dict.fromkeys(wanted))


def fetch_extra(source: ExtraSource, client: Any) -> list[CameraRow]:
    """Read one source live and return its rows (deduplicated by id)."""
    payload = source.load(client, source.url)
    seen: set[str] = set()
    out: list[CameraRow] = []
    for row in source.parse(payload):
        if row.id not in seen and row.source == source.name:
            seen.add(row.id)
            out.append(row)
    return out


# ---------------------------------------------------------------------------
# Server-located feeds
# ---------------------------------------------------------------------------


def served_feed_path(row: dict[str, Any]) -> str:
    """The app path that plays a camera the server must locate, else ''."""
    if row.get("source") == "mdot-mississippi" and MDOT_SITE_RE.fullmatch(
        str(row.get("feed_url") or "")
    ):
        return f"/api/cameras/{int(row['rid'])}/stream"
    return ""


# ---------------------------------------------------------------------------
# HLS CORS probe
# ---------------------------------------------------------------------------

MAX_PROBE_HOPS = 3


def _allows(resp: Any, origin: str) -> bool:
    value = (resp.headers.get("access-control-allow-origin") or "").strip()
    return value == "*" or value == origin


def _get_checked(client: Any, url: str, origin: str, stream: bool = False) -> Any:
    """GET *url* following at most MAX_PROBE_HOPS redirects, each hop re-checked.

    Every hop must be a public http(s) URL the catalog would keep
    (normalize_extra_url); anything else ends the probe as a failure.
    """
    for _ in range(MAX_PROBE_HOPS + 1):
        if not normalize_extra_url(url) or not _public_literal(hls_host(url)):
            return None
        req = client.build_request("GET", url, headers={"Origin": origin})
        resp = client.send(req, stream=stream, follow_redirects=False)
        if resp.status_code in (301, 302, 303, 307, 308) and resp.headers.get("location"):
            resp.close()
            url = urljoin(url, resp.headers["location"])
            continue
        return resp
    return None


def _first_child(playlist: str, base: str) -> str:
    for line in playlist.splitlines():
        line = line.strip()
        if line and not line.startswith("#"):
            return urljoin(base, line)
    return ""


def probe_hls_url(client: Any, url: str, origin: str = PROBE_ORIGIN) -> bool:
    """True when the playlist and its first child both allow *origin* by CORS."""
    try:
        resp = _get_checked(client, url, origin)
        if resp is None or resp.status_code != 200 or not _allows(resp, origin):
            return False
        text = resp.text[:200000]
        if not text.lstrip("﻿").startswith("#EXTM3U"):
            return False
        child = _first_child(text, str(resp.url))
        if not child:
            return False
        sub = _get_checked(client, child, origin, stream=True)
        if sub is None:
            return False
        try:
            return sub.status_code < 400 and _allows(sub, origin)
        finally:
            sub.close()
    except Exception:
        return False


def probe_hls_hosts(
    samples: dict[str, list[str]], client: Any = None, workers: int = 16,
    origin: str = PROBE_ORIGIN,
) -> set[str]:
    """Hosts whose streams the browser can play.

    *samples* maps each host to a few of its playlist URLs; a host passes when
    any one of them passes probe_hls_url (one stream down does not fail the host).
    """
    import httpx

    owned = client is None
    http = client or httpx.Client(timeout=8.0, headers={"User-Agent": USER_AGENT})

    def one(urls: list[str]) -> bool:
        return any(probe_hls_url(http, u, origin) for u in urls[:3])

    try:
        items = list(samples.items())
        with ThreadPoolExecutor(max(1, workers)) as pool:
            results = list(pool.map(lambda kv: one(kv[1]), items))
    finally:
        if owned:
            http.close()
    return {host for (host, _), ok in zip(items, results, strict=True) if ok}


def hls_host(url: str) -> str:
    try:
        return (urlparse(url).hostname or "").lower()
    except ValueError:
        return ""


def _public_literal(host: str) -> bool:
    """False for an address literal that is not on the public internet."""
    try:
        return ipaddress.ip_address(host).is_global
    except ValueError:
        return bool(host) and host != "localhost" and not host.endswith(".localhost")
