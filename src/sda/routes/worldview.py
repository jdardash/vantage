"""WorldView globe, WebSocket live tracking, and proxy routes.

Static assets for the globe (the SGP4 web worker, the PWA manifest and the
service worker) live in ``src/sda/templates/static`` and are served by
``GET /static/{asset_path}`` below. The static demo build copies that tree
next to its ``index.html`` so the same relative paths resolve offline.
"""

from __future__ import annotations

import asyncio
import contextlib
import gzip
import hashlib
import json
import math
import os
import re
import time
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Any
from urllib.parse import quote

import httpx
import numpy as np
from fastapi import APIRouter, HTTPException, Query, WebSocket, WebSocketDisconnect
from fastapi.responses import FileResponse, HTMLResponse, JSONResponse
from fastapi.responses import Response as PlainResponse
from starlette.requests import Request
from starlette.responses import Response

from sda import __version__ as SDA_VERSION
from sda import mapkeys, owner_gate, spaceweather
from sda import warnings as weather_warnings
from sda.constants import EARTH_MU_KM3_S2, EARTH_RADIUS_KM
from sda.dashboard import DASHBOARD_HTML
from sda.models import ConjunctionEvent, ConjunctionRequest, TLERecord
from sda.propagator import build_satrec, datetime_to_jd, propagate_at
from sda.screening import GEO_BAND_HALF_WIDTH_KM
from sda.tle_store import TLEStore
from sda.worldview import WORLDVIEW_HTML

router = APIRouter()


# ---------------------------------------------------------------------------
# Orbit regime classification
# ---------------------------------------------------------------------------

_GEO_ALTITUDE_KM = 35786.0

REGIME_COLORS: dict[str, str] = {
    "LEO": "#00d4ff",
    "MEO": "#00ff88",
    "GEO": "#ffd700",
    "HEO": "#ff4466",
}


def _classify_regime(alt_km: float, eccentricity: float) -> str:
    """Classify orbit regime from altitude and TLE eccentricity.

    Rules
    -----
    HEO  eccentricity > 0.25, or above the GEO band
    GEO  within 300 km of 35786 km on either side (the band sda.screening uses)
    MEO  from 2000 km up to the GEO band
    LEO  below 2000 km

    The band used to be 35786 to 35800 km, which drew every geostationary
    satellite sitting a few km under the nominal altitude as MEO.
    """
    if eccentricity > 0.25 or alt_km > _GEO_ALTITUDE_KM + GEO_BAND_HALF_WIDTH_KM:
        return "HEO"
    if alt_km >= _GEO_ALTITUDE_KM - GEO_BAND_HALF_WIDTH_KM:
        return "GEO"
    if alt_km >= 2000.0:
        return "MEO"
    return "LEO"


# --- Dashboard ---

@router.get("/", response_class=HTMLResponse, include_in_schema=False)
def dashboard():
    return HTMLResponse(content=DASHBOARD_HTML)


# --- WorldView Dashboard ---

@router.get("/worldview", response_class=HTMLResponse, include_in_schema=False)
def worldview():
    # The version its modules have: static/sw.js never gives it another's.
    return HTMLResponse(content=WORLDVIEW_HTML, headers={"X-SDA-Build": static_tree_stamp()})


# --- Static assets for the globe (worker, PWA manifest, service worker) ---

STATIC_DIR: Path = Path(__file__).resolve().parent.parent / "templates" / "static"

#: Extension to Content-Type. Anything not listed here is refused rather than
#: served as an unknown type, which keeps the route from becoming a generic
#: file server for whatever ends up in the directory.
STATIC_CONTENT_TYPES: dict[str, str] = {
    ".js": "application/javascript; charset=utf-8",
    ".css": "text/css; charset=utf-8",
    ".json": "application/json",
    ".webmanifest": "application/manifest+json",
    ".svg": "image/svg+xml",
    ".png": "image/png",
    ".jpg": "image/jpeg",
    ".ico": "image/vnd.microsoft.icon",
    ".txt": "text/plain; charset=utf-8",
    # the 3D aircraft, ship and spacecraft models (static/models, from
    # scripts/build_globe_models.py); without this every model answered 404
    ".glb": "model/gltf-binary",
}


def resolve_static_asset(asset_path: str) -> Path:
    """Resolve *asset_path* inside STATIC_DIR, or raise HTTPException.

    Guards against directory traversal: the request path may not be absolute,
    may not contain a ``..`` segment, and the fully resolved candidate must
    still sit under the resolved static root. Symlinks are resolved before the
    containment check, so a link pointing out of the tree is refused too.
    """
    cleaned = asset_path.replace("\\", "/").strip("/")
    if not cleaned:
        raise HTTPException(status_code=404, detail="Not found")

    parts = [p for p in cleaned.split("/") if p not in ("", ".")]
    if any(p == ".." for p in parts):
        raise HTTPException(status_code=404, detail="Not found")

    root = STATIC_DIR.resolve()
    candidate = (root / "/".join(parts)).resolve()
    if candidate != root and root not in candidate.parents:
        raise HTTPException(status_code=404, detail="Not found")
    if not candidate.is_file():
        raise HTTPException(status_code=404, detail="Not found")
    if candidate.suffix.lower() not in STATIC_CONTENT_TYPES:
        raise HTTPException(status_code=404, detail="Not found")
    return candidate


@router.get("/static/{asset_path:path}", include_in_schema=False)
def worldview_static(asset_path: str, request: Request) -> Response:
    """Serve one bundled WorldView asset by relative path, or 304 when it has not changed.

    no-cache makes the browser ask on every load; without the 304 each ask was answered
    with the whole file, about 1.2 MB a load.
    """
    target = resolve_static_asset(asset_path)
    response = FileResponse(
        target,
        stat_result=target.stat(),
        media_type=STATIC_CONTENT_TYPES[target.suffix.lower()],
        headers={
            # The service worker must be allowed to control the whole origin,
            # not just /static/.
            "Service-Worker-Allowed": "/",
            "Cache-Control": "no-cache",
        },
    )
    tag = response.headers.get("etag")
    asked = [t.strip().removeprefix("W/")
             for t in (request.headers.get("if-none-match") or "").split(",")]
    if tag and tag in asked:
        return Response(status_code=304, headers={
            "ETag": tag, "Cache-Control": "no-cache", "Service-Worker-Allowed": "/"})
    return response


# --- PWA on the live app: the service worker at the root, and its manifest ---

SERVICE_WORKER_PATH: Path = STATIC_DIR / "sw.js"
_WORLDVIEW_TEMPLATE: Path = STATIC_DIR.parent / "worldview.html"
_SW_VERSION_LINE = re.compile(r"^(var CACHE_VERSION = ')([^']+)(';)$", re.MULTILINE)
_SW_GLOBE_LINE = re.compile(r"^var GLOBE_PAGE = '\./';$", re.MULTILINE)


def static_tree_stamp() -> str:
    """A short hash of the app version and every static file's size and mtime.

    Stamped onto the worker's cache name, so any changed asset makes the browser
    see a new worker, which deletes the old cache when it activates.
    """
    digest = hashlib.sha256(SDA_VERSION.encode("ascii"))
    files = [p for p in STATIC_DIR.rglob("*") if p.is_file()] + [_WORLDVIEW_TEMPLATE]
    for path in sorted(files):
        try:
            st = path.stat()
        except OSError:
            continue
        rel = path.relative_to(STATIC_DIR.parent).as_posix()
        digest.update(f"{rel}:{st.st_size}:{st.st_mtime_ns}\n".encode())
    return digest.hexdigest()[:12]


def live_service_worker() -> str:
    """templates/static/sw.js as the live app serves it from the origin root.

    Two lines change: the cache name gains the static tree stamp, and the globe
    page (where a notification click lands) becomes ./worldview, since the live
    scope is / and / is the dashboard. The demo build copies the file unchanged.
    """
    source = SERVICE_WORKER_PATH.read_text(encoding="utf-8")
    stamp = static_tree_stamp()
    source = _SW_VERSION_LINE.sub(
        lambda m: f"{m.group(1)}{m.group(2)}-{stamp}{m.group(3)}", source, count=1
    )
    return _SW_GLOBE_LINE.sub("var GLOBE_PAGE = './worldview';", source, count=1)


@router.get("/sw.js", include_in_schema=False)
def service_worker() -> PlainResponse:
    """The globe's service worker, served from the root so its scope covers /worldview."""
    return PlainResponse(
        content=live_service_worker(),
        media_type="application/javascript; charset=utf-8",
        headers={"Cache-Control": "no-cache", "Service-Worker-Allowed": "/"},
    )


def live_manifest() -> dict[str, Any]:
    """The demo's web manifest with the live app's start page, scope and icon paths."""
    manifest: dict[str, Any] = json.loads(
        (STATIC_DIR / "manifest.webmanifest").read_text(encoding="utf-8")
    )
    manifest.update(
        {
            "id": "/worldview",
            "start_url": "/worldview",
            "scope": "/",
            "description": (
                "Space-domain awareness on a live 3D globe: the satellite catalog, "
                "conjunction screening, pass alerts and live OSINT layers."
            ),
        }
    )
    for icon in manifest.get("icons", []):
        src = str(icon.get("src", ""))
        if src and not src.startswith("/"):
            icon["src"] = "/static/" + src
    return manifest


@router.get("/manifest.webmanifest", include_in_schema=False)
def web_manifest() -> PlainResponse:
    """The live app's web manifest: installs /worldview, not the dashboard at /."""
    return PlainResponse(
        content=json.dumps(live_manifest(), indent=2),
        media_type="application/manifest+json",
        headers={"Cache-Control": "no-cache"},
    )


# --- Coordinate conversion ---

def _teme_to_geographic(x_km: float, y_km: float, z_km: float, jd: float, fr: float):
    """Convert TEME position to geodetic lat/lon/alt for display.

    Uses GMST rotation (Vallado formulation) to transform from the
    True Equator Mean Equinox frame to a geographic reference, then
    Bowring's iterative method for geodetic latitude on WGS84 ellipsoid.
    """
    # Greenwich Mean Sidereal Time (radians)
    t_ut1 = ((jd - 2451545.0) + fr) / 36525.0
    gmst_sec = (
        67310.54841
        + (876600.0 * 3600.0 + 8640184.812866) * t_ut1
        + 0.093104 * t_ut1 ** 2
        - 6.2e-6 * t_ut1 ** 3
    )
    gmst_rad = math.fmod(gmst_sec * (2.0 * math.pi / 86400.0), 2.0 * math.pi)

    # Rotate to geographic frame
    cos_g = math.cos(gmst_rad)
    sin_g = math.sin(gmst_rad)
    x_geo = x_km * cos_g + y_km * sin_g
    y_geo = -x_km * sin_g + y_km * cos_g
    z_geo = z_km

    # Geodetic coordinates via Bowring's iterative method (WGS84 ellipsoid)
    a_wgs = 6378.137  # semi-major axis, km
    f = 1.0 / 298.257223563  # flattening
    e2 = 2 * f - f * f  # first eccentricity squared

    lon_deg = math.degrees(math.atan2(y_geo, x_geo))

    p = math.sqrt(x_geo ** 2 + y_geo ** 2)
    lat_rad = math.atan2(z_geo, p * (1.0 - e2))

    for _ in range(5):
        sin_lat = math.sin(lat_rad)
        N = a_wgs / math.sqrt(1.0 - e2 * sin_lat ** 2)
        lat_rad = math.atan2(z_geo + e2 * N * sin_lat, p)

    sin_lat = math.sin(lat_rad)
    cos_lat = math.cos(lat_rad)
    N = a_wgs / math.sqrt(1.0 - e2 * sin_lat ** 2)

    alt_km = p / cos_lat - N if abs(cos_lat) > 1e-10 else abs(z_geo) - N * (1.0 - e2)

    lat_deg = math.degrees(lat_rad)

    return lat_deg, lon_deg, alt_km


def _compute_geographic_positions(
    store,
    epoch_dt: datetime | None = None,
    norad_ids: set[int] | None = None,
):
    """Compute geographic positions for all tracked satellites.

    Parameters
    ----------
    store
        TLEStore singleton.
    epoch_dt
        UTC datetime to propagate to.  Defaults to the current time when None.
    norad_ids
        Restrict the result to these NORAD ids.  None means every object in
        the store.  The WebSocket uses this so a client watching a handful of
        tracked objects does not pay for the whole catalog every tick.

    Returns
    -------
    (satellites, timestamp)
        *satellites* is a list of dicts each including regime and
        regime_color fields.  *timestamp* is the UTC propagation epoch.
    """
    now = epoch_dt if epoch_dt is not None else datetime.now(UTC)
    jd, fr = datetime_to_jd(now)
    satellites = []

    for tle in store.get_all():
        if norad_ids is not None and tle.norad_id not in norad_ids:
            continue
        try:
            satrec = build_satrec(tle)
            sv = propagate_at(satrec, now)
            lat, lon, alt = _teme_to_geographic(
                sv.position_km[0], sv.position_km[1], sv.position_km[2], jd, fr
            )
            vel = math.sqrt(sum(v ** 2 for v in sv.velocity_km_s))
            eccentricity = satrec.ecco
            regime = _classify_regime(alt, eccentricity)
            satellites.append({
                "norad_id": tle.norad_id,
                "name": tle.name,
                "lat": round(lat, 4),
                "lon": round(lon, 4),
                "alt_km": round(alt, 1),
                "velocity_km_s": round(vel, 3),
                "regime": regime,
                "regime_color": REGIME_COLORS[regime],
            })
        except RuntimeError:
            continue

    return satellites, now


# --- WebSocket Live Tracking ---

#: Cap on how many NORAD ids one WebSocket client may subscribe to. The globe
#: only ever watches the selected object plus its tracked roster, so this is
#: generous while still bounding the per-tick work a single client can ask for.
WS_MAX_SUBSCRIPTION = 200


#: How long a new /ws/positions client has to say what it follows before it is sent
#: everything: building the whole catalog costs about 0.6 s, so it is not done on spec.
WS_FIRST_WAIT_S = 0.5


def parse_ws_subscription(raw: object) -> set[int] | None:
    """Turn a client ``norad_ids`` message field into a filter set.

    Returns None for "no filter" (null, absent, not a list, or nothing usable in
    it), so a malformed message degrades to the full-catalog stream rather than
    silently muting it.
    """
    if not isinstance(raw, list):
        return None
    ids: set[int] = set()
    for item in raw[:WS_MAX_SUBSCRIPTION]:
        try:
            ids.add(int(item))
        except (TypeError, ValueError):
            continue
    return ids or None


@router.websocket("/ws/positions")
async def websocket_positions(websocket: WebSocket):
    """Stream server-propagated satellite positions to the globe.

    The client may send ``{"interval": seconds}`` to retune the cadence and
    ``{"norad_ids": [...]}`` to follow a subset of the catalog. An empty list follows
    nothing and nothing is sent until the next message; null is the full catalog, and
    so is saying nothing for WS_FIRST_WAIT_S. Positions are geodetic lat/lon/alt derived
    from the server's own SGP4 run, which is what makes this stream a
    cross-check on the browser's propagation rather than a duplicate of it.
    """
    from sda.api import store

    await websocket.accept()
    interval = 2.0
    norad_ids: set[int] | None = None
    idle = False
    wait: float | None = WS_FIRST_WAIT_S

    try:
        while True:
            try:
                data = await asyncio.wait_for(websocket.receive_json(), timeout=wait)
            except WebSocketDisconnect:
                break
            except Exception:
                data = None
                if websocket.client_state.name != "CONNECTED":
                    break  # a closed socket raises on every further read
            wait = 0.01
            if isinstance(data, dict):
                if "interval" in data:
                    with contextlib.suppress(TypeError, ValueError):
                        interval = max(1.0, min(30.0, float(data["interval"])))
                if "norad_ids" in data:
                    idle = data["norad_ids"] == []
                    norad_ids = parse_ws_subscription(data["norad_ids"])
            if idle:
                wait = None
                continue

            satellites, now = _compute_geographic_positions(store, norad_ids=norad_ids)

            await websocket.send_json({
                "satellites": satellites,
                "count": len(satellites),
                "timestamp": now.isoformat(),
                "source": "server-sgp4",
                "interval_s": interval,
                "subscribed": sorted(norad_ids) if norad_ids else None,
            })

            await asyncio.sleep(interval)
    except WebSocketDisconnect:
        pass


# --- WorldView Data APIs ---

@router.get(
    "/api/satellite-positions",
    tags=["WorldView"],
    summary="All satellite positions as lat/lon/alt",
)
def satellite_positions(
    epoch: str | None = Query(
        default=None,
        description=(
            "ISO 8601 epoch for propagation (e.g. 2026-03-22T12:00:00Z). "
            "Defaults to the current UTC time."
        ),
    ),
):
    """Return geographic positions of all tracked satellites for globe display.

    Pass an optional epoch query parameter (ISO 8601) to propagate to a
    specific time instead of now. This enables the time-slider feature in the
    WorldView frontend.
    """
    from sda.api import store

    epoch_dt: datetime | None = None
    if epoch is not None:
        try:
            epoch_dt = datetime.fromisoformat(epoch)
            if epoch_dt.tzinfo is None:
                epoch_dt = epoch_dt.replace(tzinfo=UTC)
        except ValueError as exc:
            raise HTTPException(
                status_code=422,
                detail=(
                    f"Invalid epoch format {epoch!r}. "
                    "Expected ISO 8601, e.g. 2026-03-22T12:00:00Z"
                ),
            ) from exc

    satellites, now = _compute_geographic_positions(store, epoch_dt)

    return {
        "satellites": satellites,
        "count": len(satellites),
        "timestamp": now.isoformat(),
    }


def _catalog_entry(tle) -> dict | None:
    """Build one /api/tles row, or None when the TLE will not build a satrec."""
    try:
        satrec = build_satrec(tle)
    except (RuntimeError, ValueError):
        return None
    n_rad_s = satrec.no_kozai / 60.0
    if n_rad_s <= 0:
        return None
    a_km = (EARTH_MU_KM3_S2 / (n_rad_s ** 2)) ** (1.0 / 3.0)
    regime = _classify_regime(a_km - EARTH_RADIUS_KM, satrec.ecco)
    return {
        "norad_id": tle.norad_id,
        "name": tle.name,
        "line1": tle.line1,
        "line2": tle.line2,
        "regime": regime,
        "regime_color": REGIME_COLORS[regime],
    }


def _catalog_from_store(store) -> list[dict]:
    """Map every usable TLE in *store* to a /api/tles row."""
    rows = []
    for tle in store.get_all():
        entry = _catalog_entry(tle)
        if entry is not None:
            rows.append(entry)
    return rows


#: How long past the refresh interval the globe waits before it asks CelesTrak for
#: a group itself. A group may be asked for again from minute 120 and the
#: background refresh comes round at minute 125; if the globe took the group in
#: between, the refresh would find it resting and the screening catalog would go a
#: cycle without new elements. So the globe asks only when the refresh is overdue.
GROUP_SELF_FETCH_GRACE_S = 600.0

#: group name -> (time the download was taken, catalog rows built from it). Rows
#: for "active" are ~11k satrecs, so they are built once per download.
_GROUP_CACHE: dict[str, tuple[float, list[dict]]] = {}


def _allowed_groups() -> tuple[str, ...]:
    """CelesTrak groups the globe may request (mirrors the background seeder)."""
    from sda.api import CELESTRAK_GROUPS

    return tuple(CELESTRAK_GROUPS)


async def _fetch_group_catalog(group: str) -> list[dict]:
    """One CelesTrak group as /api/tles rows, from the last good download of it.

    The background refresh downloads every group the globe may ask for, so this
    normally sends nothing: it serves the text the refresh last got, from memory
    or from the cache directory after a restart. It used to download the group
    again itself, behind a 15-minute cache that a restart emptied, and a second
    download inside CelesTrak's two-hour window is refused and counted against
    the address. It asks only when no reply for the group is on record, or the
    refresh is overdue, and then through the same request and repeat window as
    the refresh.

    The text is parsed through a scratch :class:`TLEStore` so ingestion still goes
    through ``load_from_text`` (and its ``twoline2rv`` validation) and a request
    from the page never changes the process-wide catalog the conjunction engine
    screens.
    """
    import sda.api as api

    fetched: TLEStore | None = None
    age_s = api._asked_age_s(group)
    if age_s is None or age_s >= api.TLE_REFRESH_INTERVAL_S + GROUP_SELF_FETCH_GRACE_S:
        scratch = TLEStore()
        async with httpx.AsyncClient(timeout=30.0, follow_redirects=True) as client:
            if await api._fetch_celestrak_group(client, group, into=scratch) > 0:
                fetched = scratch

    held = api.last_group_download(group)
    if held is None:
        return []
    taken_at, text = held
    cached = _GROUP_CACHE.get(group)
    if cached is not None and cached[0] == taken_at:
        return cached[1]
    if fetched is None:
        fetched = TLEStore()
        fetched.load_from_text(text)
    rows = _catalog_from_store(fetched)
    if rows:
        _GROUP_CACHE[group] = (taken_at, rows)
    return rows


@router.get(
    "/api/tles",
    tags=["WorldView"],
    summary="Raw TLE catalog for client-side propagation",
)
async def tle_catalog(
    group: str | None = Query(
        default=None,
        description=(
            "Optional CelesTrak group to serve instead of the process catalog, "
            "for example 'active' for the full active list. Served from the last "
            "download the background refresh made; falls back to the process "
            "catalog when there is none."
        ),
    ),
):
    """Return raw TLE lines plus orbit regime for client-side propagation.

    The WorldView frontend propagates these in a web worker with satellite.js
    (WGS72 SGP4, matching the server) so satellite motion animates smoothly
    without polling the server for positions. Regime is classified from mean
    elements: semi-major-axis altitude derived from the Kozai mean motion, plus
    TLE eccentricity.

    ``settling`` is true while the catalog fetch that startup begins is still out: the
    rows are then the ones the process started with (the cache, or with no cache the
    bundled sets), and GET /api/tles/status says when to ask again.
    """
    from sda.api import catalog_settling, store

    if group:
        requested = group.strip().lower()
        allowed = _allowed_groups()
        if requested not in allowed:
            raise HTTPException(
                status_code=400,
                detail=f"Unknown group '{requested}'. Allowed: {', '.join(allowed)}",
            )
        try:
            rows = await _fetch_group_catalog(requested)
        except Exception:
            rows = []
        if rows:
            return {
                "satellites": rows,
                "count": len(rows),
                "group": requested,
                "source": "celestrak",
                "settling": catalog_settling(),
            }
        rows = _catalog_from_store(store)
        return {
            "satellites": rows,
            "count": len(rows),
            "group": requested,
            "source": "fallback-catalog",
            "settling": catalog_settling(),
        }

    rows = _catalog_from_store(store)
    return {
        "satellites": rows,
        "count": len(rows),
        "group": None,
        "source": "catalog",
        "settling": catalog_settling(),
    }


@router.get(
    "/api/tles/status",
    tags=["WorldView"],
    summary="Whether the first catalog fetch after startup is still out",
)
def tle_catalog_status():
    """How many element sets the process holds and whether more are on their way.

    A page that got ``settling: true`` from GET /api/tles asks here every few seconds,
    which costs nothing, where building the catalog rows again costs a satrec an
    object. When ``settling`` turns false it asks for the catalog once more.
    """
    import sda.api as api

    return {"count": api.store.count(), "settling": api.catalog_settling()}


@router.get(
    "/api/satellite-orbits",
    tags=["WorldView"],
    summary="Orbit paths for all tracked satellites",
)
def satellite_orbits(
    limit: int = Query(
        200, ge=1, le=1000,
        description="Most orbits to return, in catalog order. The globe asks for 200 and "
        "draws at most 150 of those in view.",
    ),
):
    """Return one-orbit path for up to ``limit`` tracked satellites as lat/lon/alt arrays.

    The page always sent ``limit=200`` but the route ignored it and walked the whole
    catalog: 32,878 objects at 100 points each took over two minutes, held a
    browser connection the whole time and starved the camera, peak and
    infrastructure layers of theirs (found by the click audit, 2026-11-20).
    """
    from sda.api import store

    now = datetime.now(UTC)
    orbits = []

    for tle in store.get_all()[:limit]:
        try:
            satrec = build_satrec(tle)
            n_rad_min = satrec.no_kozai
            period_min = (2 * math.pi / n_rad_min) if n_rad_min > 0 else 90.0
            period_min = min(period_min, 200.0)
            max_points = 100  # cap to prevent browser OOM on large catalogs
            step_sec = max(20.0, period_min * 60.0 / max_points)

            path = []
            n_steps = min(int(period_min * 60.0 / step_sec) + 1, max_points)
            for i in range(n_steps):
                dt = now + timedelta(seconds=i * step_sec)
                jd, fr = datetime_to_jd(dt)
                try:
                    sv = propagate_at(satrec, dt)
                    lat, lon, alt = _teme_to_geographic(
                        sv.position_km[0], sv.position_km[1], sv.position_km[2], jd, fr
                    )
                    path.append(
                        {"lat": round(lat, 3), "lon": round(lon, 3), "alt_km": round(alt, 1)}
                    )
                except RuntimeError:
                    continue

            orbits.append({
                "norad_id": tle.norad_id,
                "name": tle.name,
                "period_min": round(period_min, 1),
                "path": path,
            })
        except (RuntimeError, ValueError):
            continue

    return {"orbits": orbits, "count": len(orbits)}


#: OpenSky's API terms: "for non-profit research and educational use only", and use "in
#: any operational capacity", a running globe included, needs a written licence. So it is
#: off, anonymous calls too, unless the owner sets SDA_OPENSKY=1, and the Aircraft layer
#: is drawn from adsb.lol (sda.aviation), which is open data.
OPENSKY_ENV = "SDA_OPENSKY"


def opensky_enabled() -> bool:
    return (os.environ.get(OPENSKY_ENV) or "").strip() == "1"


#: OpenSky's OAuth2 client-credentials endpoint. Authenticated clients get a
#: far higher request allowance than the anonymous feed; the credentials are
#: read from the environment in this process and never reach the browser.
OPENSKY_TOKEN_URL = (
    "https://auth.opensky-network.org/auth/realms/opensky-network/"
    "protocol/openid-connect/token"
)
OPENSKY_STATES_URL = "https://opensky-network.org/api/states/all"

#: (token, monotonic expiry). Refreshed a minute before the stated expiry.
_OPENSKY_TOKEN: tuple[str, float] | None = None
_OPENSKY_TOKEN_SKEW_S = 60.0


async def _opensky_token() -> str | None:
    """Return a cached bearer token, or None when unauthenticated.

    Missing credentials, a refused grant and a network failure all return None,
    which drops the caller back to the anonymous feed instead of failing the
    layer.
    """
    global _OPENSKY_TOKEN

    client_id = (os.environ.get("OPENSKY_CLIENT_ID") or "").strip()
    client_secret = (os.environ.get("OPENSKY_CLIENT_SECRET") or "").strip()
    if not client_id or not client_secret:
        return None

    now = time.monotonic()
    if _OPENSKY_TOKEN is not None and now < _OPENSKY_TOKEN[1]:
        return _OPENSKY_TOKEN[0]

    try:
        async with httpx.AsyncClient(timeout=10.0) as client:
            resp = await client.post(
                OPENSKY_TOKEN_URL,
                data={
                    "grant_type": "client_credentials",
                    "client_id": client_id,
                    "client_secret": client_secret,
                },
            )
            if resp.status_code != 200:
                return None
            payload = resp.json()
    except Exception:
        return None

    token = payload.get("access_token") if isinstance(payload, dict) else None
    if not token:
        return None
    lifetime = float(payload.get("expires_in") or 1800.0)
    _OPENSKY_TOKEN = (str(token), now + max(60.0, lifetime - _OPENSKY_TOKEN_SKEW_S))
    return _OPENSKY_TOKEN[0]


def reset_opensky_token() -> None:
    """Forget the cached OpenSky token. Used by the tests."""
    global _OPENSKY_TOKEN
    _OPENSKY_TOKEN = None


#: OpenSky's anonymous feed moves on every 10 s, so one upstream answer serves every
#: caller inside that window. A slow answer is cut off at the deadline instead of
#: holding a browser connection: the all-layers click audit of 2026-11-20 saw one
#: take 72 s while the camera, peak and infrastructure layers queued behind it.
FLIGHTS_TTL_S = 10.0
FLIGHTS_DEADLINE_S = 20.0
#: How old a last good answer may be and still stand in for a failed fetch.
FLIGHTS_STALE_MAX_S = 300.0
_FLIGHTS_CACHE: tuple[float, dict[str, Any]] | None = None


def reset_flights_cache() -> None:
    """Forget the last OpenSky answer. Used by the tests."""
    global _FLIGHTS_CACHE
    _FLIGHTS_CACHE = None


async def _fetch_opensky_states(token: str | None) -> tuple[int, Any]:
    headers = {"Authorization": f"Bearer {token}"} if token else {}
    async with httpx.AsyncClient(timeout=10.0, headers=headers) as client:
        resp = await client.get(OPENSKY_STATES_URL, params={"extended": 1})
        return resp.status_code, (resp.json() if resp.status_code == 200 else None)


#: Column order of the packed /api/flights rows. Units: degrees, metres, m/s
#: (vertical_rate positive up), degrees true. ``source`` is adsb, mlat or other;
#: ``category`` the ADS-B emitter category (A1 to A7, B1 to B7, C1 to C5) or null;
#: ``type`` the ICAO type designator from the local aircraft registry, or "".
FLIGHT_FIELDS = (
    "icao24", "callsign", "country", "lat", "lon", "alt_m", "on_ground", "velocity",
    "heading", "vertical_rate", "squawk", "source", "category", "type", "military",
)

#: OpenSky's extended category index (state vector field 17) as ADS-B codes.
_OPENSKY_CATEGORY = {
    2: "A1", 3: "A2", 4: "A3", 5: "A4", 6: "A5", 7: "A6", 8: "A7",
    9: "B1", 10: "B2", 11: "B3", 12: "B4", 14: "B6", 15: "B7",
    16: "C1", 17: "C2", 18: "C3", 19: "C4", 20: "C5",
}
#: OpenSky position_source (field 16): 0 ADS-B, 1 ASTERIX, 2 MLAT, 3 FLARM.
_OPENSKY_SOURCE = {0: "adsb", 2: "mlat"}

#: (payload, gzip bytes) of the last compressed answer. The payload itself is held
#: (not its id) so the identity test can never match a different, newer dict.
_FLIGHTS_GZ: tuple[dict[str, Any], bytes] | None = None


def _round(v: Any, nd: int) -> float | None:
    return round(float(v), nd) if isinstance(v, (int, float)) and not isinstance(v, bool) else None


def pack_states(states: list[Any]) -> list[list[Any]]:
    """Every OpenSky state with a position as one packed row (FLIGHT_FIELDS order).

    No cap: the globe draws every aircraft. The aircraft type comes from the
    local registry when it is imported (sda.aircraftdb), and the military flag
    and privacy blanking from what adsb.lol has told this process.
    """
    from sda import aircraftdb, aviation

    hexes = [s[0] for s in states if isinstance(s, list) and len(s) > 6 and isinstance(s[0], str)]
    types = aircraftdb.types_for(hexes)
    store = aviation.state().store
    rows: list[list[Any]] = []
    for s in states:
        if not isinstance(s, list) or len(s) < 17 or s[5] is None or s[6] is None:
            continue
        hex_id = str(s[0] or "").strip().lower()
        if not hex_id:
            continue
        known = store.get(hex_id)
        private = bool(known and known.get("private"))
        on_ground = bool(s[8])
        alt = 0.0 if on_ground else (s[7] if s[7] is not None else s[13])
        cat = s[17] if len(s) > 17 else None
        rows.append([
            hex_id,
            "" if private else (s[1] or "").strip(),
            s[2] or "",
            _round(s[6], 4),
            _round(s[5], 4),
            _round(alt, 0),
            on_ground,
            _round(s[9], 1),
            _round(s[10], 0),
            _round(s[11], 1),
            s[14] if isinstance(s[14], str) else "",
            _OPENSKY_SOURCE.get(s[16], "other") if isinstance(s[16], int) else "other",
            _OPENSKY_CATEGORY.get(cat) if isinstance(cat, int) else None,
            types.get(hex_id, ""),
            bool(known and known.get("military")),
        ])
    return rows


def _flights_response(payload: dict[str, Any], request: Request | None) -> Response:
    """The JSON answer, gzipped once per payload when the client accepts it.

    Every aircraft is about 1 MB of JSON; gzip takes it to a fifth of that.
    """
    global _FLIGHTS_GZ
    body = json.dumps(payload, separators=(",", ":")).encode("utf-8")
    accepts = request is not None and "gzip" in (request.headers.get("accept-encoding") or "")
    if not accepts or len(body) < 1024:
        return Response(content=body, media_type="application/json")
    if _FLIGHTS_GZ is not None and _FLIGHTS_GZ[0] is payload:
        packed = _FLIGHTS_GZ[1]
    else:
        packed = gzip.compress(body, compresslevel=5)
        _FLIGHTS_GZ = (payload, packed)
    return Response(content=packed, media_type="application/json",
                    headers={"Content-Encoding": "gzip", "Vary": "Accept-Encoding"})


#: The last archive write started by archive_flights (a concurrent future), so
#: tests can wait for it. The flights answer never waits on the disk.
_ARCHIVE_JOB: Any = None


def archive_flights(states: list[Any], fallback_t: Any) -> None:
    """Hand the OpenSky states to the track archive (sda.trackstore) off the event loop.

    Only when SDA_TRACK_DIR is set. PIA and LADD aircraft are dropped inside
    trackstore.record_aircraft; an archive fault never touches the flights answer.
    """
    global _ARCHIVE_JOB
    from sda import trackstore

    if not trackstore.enabled() or not states:
        return

    def job() -> None:
        with contextlib.suppress(Exception):
            t = float(fallback_t) if isinstance(fallback_t, (int, float)) else None
            trackstore.record_aircraft(trackstore.from_opensky(states, t))

    with contextlib.suppress(RuntimeError):
        _ARCHIVE_JOB = asyncio.get_running_loop().run_in_executor(None, job)


@router.get("/api/flights", tags=["WorldView"], summary="Live aircraft around the view")
async def proxy_flights(
    request: Request,
    lat: float | None = Query(None, ge=-90.0, le=90.0),
    lon: float | None = Query(None, ge=-180.0, le=180.0),
) -> Response:
    """Live aircraft from adsb.lol, as packed rows for the globe.

    The area within 250 NM of ``lat``, ``lon`` is asked for (adsb.lol's keyless
    allowance is 500 requests a day, so each area every five minutes at most), and
    everything adsb.lol has told this process lately comes with it. A position over
    two minutes old is carried along its track and marked ``estimated`` in ``source``.
    With SDA_OPENSKY=1 the answer is every aircraft OpenSky Network reports instead,
    see OPENSKY_ENV.

    Answers ``{"time", "fields", "rows", "count", "stale", "authenticated"}``,
    one row per aircraft in FLIGHT_FIELDS order; nothing is capped. Authenticated
    when OPENSKY_CLIENT_ID and OPENSKY_CLIENT_SECRET are set, anonymous otherwise.
    Answers are held for FLIGHTS_TTL_S, and a fetch that fails or runs past
    FLIGHTS_DEADLINE_S falls back to the last good answer (``stale`` true) when
    there is one under five minutes old.
    """
    if not opensky_enabled():
        return _flights_response(await adsblol_payload(lat, lon), request)
    return _flights_response(await flights_payload(), request)


async def adsblol_payload(lat: float | None, lon: float | None) -> dict[str, Any]:
    """The /api/flights answer from adsb.lol: the area in view, then what is known."""
    from sda import aviation

    state = "" if lat is None or lon is None else await aviation.aircraft_near(lat, lon)
    rows = aviation.flight_rows(time.time())
    out: dict[str, Any] = {
        "time": round(time.time()), "fields": list(FLIGHT_FIELDS), "rows": rows,
        "count": len(rows), "stale": False, "authenticated": False,
        "source": aviation.ADSBLOL_SOURCE,
    }
    note = aviation.NEAR_NOTES.get(state, "")
    if note:
        out["note"] = note
    return out


async def flights_payload() -> dict[str, Any]:
    """The /api/flights answer as a dict (cached FLIGHTS_TTL_S)."""
    global _FLIGHTS_CACHE
    now = time.monotonic()
    if _FLIGHTS_CACHE is not None and now - _FLIGHTS_CACHE[0] < FLIGHTS_TTL_S:
        return _FLIGHTS_CACHE[1]

    token = await _opensky_token()
    error: str | None = None
    data: Any = None
    try:
        status, data = await asyncio.wait_for(_fetch_opensky_states(token), FLIGHTS_DEADLINE_S)
        if status != 200:
            error = "OpenSky unavailable"
    except Exception:
        error = "OpenSky request failed"
    if error is not None or not isinstance(data, dict):
        if _FLIGHTS_CACHE is not None and now - _FLIGHTS_CACHE[0] < FLIGHTS_STALE_MAX_S:
            return {**_FLIGHTS_CACHE[1], "stale": True}
        return {
            "time": None,
            "fields": list(FLIGHT_FIELDS),
            "rows": [],
            "count": 0,
            "stale": False,
            "authenticated": bool(token),
            "error": error or "OpenSky request failed",
        }

    # Off the event loop: the first registry read after a cold start can take
    # seconds on a cold disk cache, and nothing else should wait on it.
    rows = await asyncio.to_thread(pack_states, data.get("states") or [])
    archive_flights(data.get("states") or [], data.get("time"))
    result = {
        "time": data.get("time"),
        "fields": list(FLIGHT_FIELDS),
        "rows": rows,
        "count": len(rows),
        "stale": False,
        "authenticated": bool(token),
        "source": "OpenSky Network",
    }
    _FLIGHTS_CACHE = (time.monotonic(), result)
    return result


@router.get("/api/earthquakes", tags=["WorldView"], summary="Recent seismic activity from USGS")
async def proxy_earthquakes():
    """Proxy recent earthquake data from USGS for globe display."""
    try:
        async with httpx.AsyncClient(timeout=10.0) as client:
            resp = await client.get(
                "https://earthquake.usgs.gov/earthquakes/feed/v1.0/summary/2.5_day.geojson"
            )
            if resp.status_code != 200:
                return {"earthquakes": [], "count": 0, "error": "USGS unavailable"}
            data = resp.json()
    except Exception:
        return {"earthquakes": [], "count": 0, "error": "USGS request failed"}

    earthquakes = []
    for feature in data.get("features", []):
        props = feature.get("properties", {})
        coords = feature.get("geometry", {}).get("coordinates", [0, 0, 0])
        earthquakes.append({
            "id": feature.get("id", ""),
            "magnitude": props.get("mag", 0),
            "place": props.get("place", ""),
            "time": datetime.fromtimestamp(
                props.get("time", 0) / 1000, tz=UTC
            ).strftime("%Y-%m-%d %H:%M UTC"),
            "title": props.get("title", ""),
            "lon": coords[0],
            "lat": coords[1],
            "depth_km": coords[2],
        })

    return {"earthquakes": earthquakes, "count": len(earthquakes)}


# ---------------------------------------------------------------------------
# WorldView proxy endpoints: config, military ADS-B, traffic, CCTV, geocode
# ---------------------------------------------------------------------------

_KNOTS_TO_M_S = 0.514444
_FEET_TO_M = 0.3048

#: Road classes requested from Overpass, most important first.
_TRAFFIC_HIGHWAY_CLASSES = "motorway|trunk|primary|secondary"
_TRAFFIC_MAX_WAYS = 300
_TRAFFIC_MAX_SPAN_DEG = 0.5

#: Public open-data CCTV catalogs (image snapshots, no credentials).
_CCTV_CITIES = ("austin", "nyc", "london")
_AUSTIN_CAMERAS_URL = (
    "https://data.austintexas.gov/resource/b4k4-adkb.json?$limit=250"
)
_AUSTIN_IMAGE_URL = "https://cctv.austinmobility.io/image/{camera_id}.jpg"
_NYC_CAMERAS_URL = "https://webcams.nyctmc.org/api/cameras"
_LONDON_CAMERAS_URL = "https://api.tfl.gov.uk/Place/Type/JamCam"


@router.get(
    "/api/config",
    tags=["WorldView"],
    summary="Optional map-provider tokens for the WorldView frontend",
)
def worldview_config(request: Request) -> JSONResponse:
    """The map keys this server was handed, for the page the launcher opened.

    A Cesium ion token allows Cesium World Terrain and, on the 3D cities map, Google's
    Photorealistic 3D Tiles through ion (free monthly allowance); a Google Maps key loads
    the same tiles directly. Both are optional; without them the city view extrudes
    OpenStreetMap buildings from /api/buildings.

    Two things have to hold. The request comes from a page on this machine
    (owner_gate.local_request), and it carries this run's secret in X-Vantage-Launch
    (sda.mapkeys): a proxy on this machine that rewrites Host and adds no header of its
    own passes the first check and cannot pass the second. The answer is never stored.
    """
    client = request.client.host if request.client else None
    offered = request.headers.getlist(mapkeys.HEADER)
    found = mapkeys.empty()
    if len(offered) == 1 and owner_gate.local_request(client, request.headers):
        found = mapkeys.for_page(offered[0])
    return JSONResponse(found, headers={"Cache-Control": "no-store", "Vary": mapkeys.HEADER})


@router.get(
    "/api/military-flights",
    tags=["WorldView"],
    summary="Live military aircraft from crowdsourced ADS-B (adsb.lol)",
)
async def proxy_military_flights():
    """Proxy military aircraft positions from the adsb.lol /v2/mil feed.

    The request goes through sda.aviation, which meters adsb.lol's 500-a-day
    per-IP allowance for every caller on this server and caches each path for a
    minute, so this layer and the aviation overlay never spend it twice.
    """
    from sda import aviation

    data = await aviation.fetch_v2("/v2/mil", purpose="military flights layer")
    if not isinstance(data, dict):
        return {"flights": [], "count": 0, "error": "adsb.lol unavailable"}

    flights = []
    for ac in (data.get("ac") or [])[:500]:
        lat = ac.get("lat")
        lon = ac.get("lon")
        if lat is None or lon is None:
            continue
        alt_baro = ac.get("alt_baro")
        alt_m = (
            round(float(alt_baro) * _FEET_TO_M, 1)
            if isinstance(alt_baro, (int, float))
            else 0.0  # "ground" or missing
        )
        gs_kt = ac.get("gs")
        flights.append({
            "icao24": ac.get("hex", ""),
            "callsign": (ac.get("flight") or "").strip(),
            "lat": lat,
            "lon": lon,
            "alt_m": alt_m,
            "type": ac.get("t") or "MIL",
            "squawk": ac.get("squawk") or "",
            "velocity": (
                round(float(gs_kt) * _KNOTS_TO_M_S, 1)
                if isinstance(gs_kt, (int, float))
                else None
            ),
            "heading": ac.get("track"),
            "is_military": True,
        })

    return {"flights": flights, "count": len(flights)}


@router.get(
    "/api/traffic",
    tags=["WorldView"],
    summary="Road geometry in a bounding box from OpenStreetMap Overpass",
)
async def proxy_traffic(
    south: float = Query(..., ge=-90.0, le=90.0),
    west: float = Query(..., ge=-180.0, le=180.0),
    north: float = Query(..., ge=-90.0, le=90.0),
    east: float = Query(..., ge=-180.0, le=180.0),
):
    """Return major-road polylines inside the bbox for the traffic layer.

    The frontend spawns animated particles along these segments to emulate
    street traffic. Bbox spans are clamped server-side to keep Overpass
    queries cheap.
    """
    if north <= south or east <= west:
        raise HTTPException(status_code=422, detail="Empty bounding box")
    if (north - south) > _TRAFFIC_MAX_SPAN_DEG or (east - west) > _TRAFFIC_MAX_SPAN_DEG:
        raise HTTPException(
            status_code=422,
            detail=f"Bounding box span exceeds {_TRAFFIC_MAX_SPAN_DEG} degrees",
        )

    overpass_query = (
        f"[out:json][timeout:10];"
        f'way["highway"~"^({_TRAFFIC_HIGHWAY_CLASSES})$"]'
        f"({south},{west},{north},{east});"
        f"out geom {_TRAFFIC_MAX_WAYS};"
    )
    url = "https://overpass-api.de/api/interpreter?data=" + quote(overpass_query)
    # Overpass rejects generic library User-Agents with HTTP 406
    headers = {"User-Agent": "vantage/0.2 (worldview traffic layer)"}

    try:
        async with httpx.AsyncClient(timeout=15.0, headers=headers) as client:
            resp = await client.get(url)
            if resp.status_code != 200:
                return {"roads": [], "count": 0, "error": "Overpass unavailable"}
            data = resp.json()
    except Exception:
        return {"roads": [], "count": 0, "error": "Overpass request failed"}

    roads = []
    for element in data.get("elements", []):
        if element.get("type") != "way":
            continue
        geometry = element.get("geometry") or []
        if len(geometry) < 2:
            continue
        roads.append({
            "type": (element.get("tags") or {}).get("highway", "secondary"),
            "coords": [{"lat": g["lat"], "lon": g["lon"]} for g in geometry],
        })

    return {"roads": roads, "count": len(roads)}


def _parse_austin_cameras(rows: list) -> list[dict]:
    """Map Austin open-data camera rows to the WorldView camera schema.

    Handles both Socrata location shapes: a GeoJSON-style point in
    ``location`` and flat ``location_latitude``/``location_longitude``.
    """
    cameras = []
    for row in rows:
        camera_id = row.get("camera_id")
        if not camera_id:
            continue
        lat = lon = None
        location = row.get("location")
        if isinstance(location, dict):
            coords = location.get("coordinates")
            if isinstance(coords, list) and len(coords) >= 2:
                lon, lat = float(coords[0]), float(coords[1])
            elif location.get("latitude") and location.get("longitude"):
                lat = float(location["latitude"])
                lon = float(location["longitude"])
        if lat is None and row.get("location_latitude"):
            lat = float(row["location_latitude"])
            lon = float(row["location_longitude"])
        if lat is None or lon is None:
            continue
        cameras.append({
            "id": str(camera_id),
            "name": row.get("location_name", "").strip() or f"CAM {camera_id}",
            "lat": lat,
            "lon": lon,
            "image_url": _AUSTIN_IMAGE_URL.format(camera_id=camera_id),
            "city": "austin",
        })
    return cameras


def _parse_nyc_cameras(rows: list) -> list[dict]:
    """Map NYC TMC camera rows to the WorldView camera schema."""
    cameras = []
    for row in rows:
        cam_id = row.get("id")
        lat = row.get("latitude")
        lon = row.get("longitude")
        if not cam_id or lat is None or lon is None:
            continue
        if str(row.get("isOnline", "true")).lower() == "false":
            continue
        cameras.append({
            "id": str(cam_id),
            "name": row.get("name", "").strip() or f"CAM {cam_id}",
            "lat": float(lat),
            "lon": float(lon),
            "image_url": row.get("imageUrl", ""),
            "city": "nyc",
        })
    return cameras


def _parse_london_cameras(rows: list) -> list[dict]:
    """Map TfL JamCam places to the WorldView camera schema."""
    cameras = []
    for row in rows:
        cam_id = row.get("id")
        lat = row.get("lat")
        lon = row.get("lon")
        if not cam_id or lat is None or lon is None:
            continue
        image_url = ""
        available = True
        for prop in row.get("additionalProperties") or []:
            key = prop.get("key")
            if key == "imageUrl":
                image_url = prop.get("value") or ""
            elif key == "available" and str(prop.get("value")).lower() == "false":
                available = False
        if not available or not image_url:
            continue
        cameras.append({
            "id": str(cam_id),
            "name": (row.get("commonName") or "").strip() or f"CAM {cam_id}",
            "lat": float(lat),
            "lon": float(lon),
            "image_url": image_url,
            "city": "london",
        })
    return cameras


_CCTV_SOURCES = {
    "austin": (_AUSTIN_CAMERAS_URL, _parse_austin_cameras),
    "nyc": (_NYC_CAMERAS_URL, _parse_nyc_cameras),
    "london": (_LONDON_CAMERAS_URL, _parse_london_cameras),
}


@router.get(
    "/api/cctv",
    tags=["WorldView"],
    summary="Public traffic-camera locations and snapshot URLs",
)
async def proxy_cctv(
    city: str = Query(default="austin", description="One of: austin, nyc, london"),
):
    """Proxy public open-data traffic cameras for the CCTV layer.

    Sources: Austin Transportation open data (snapshot images served by
    cctv.austinmobility.io), NYC TMC webcams, and TfL JamCams. All are
    public feeds published by the respective city governments.
    """
    city = city.lower().strip()
    if city not in _CCTV_SOURCES:
        return {
            "cameras": [],
            "count": 0,
            "error": f"Unknown city {city!r}; supported: {', '.join(_CCTV_CITIES)}",
        }

    url, parser = _CCTV_SOURCES[city]
    try:
        async with httpx.AsyncClient(timeout=10.0) as client:
            resp = await client.get(url)
            if resp.status_code != 200:
                return {"cameras": [], "count": 0, "error": "CCTV source unavailable"}
            data = resp.json()
    except Exception:
        return {"cameras": [], "count": 0, "error": "CCTV request failed"}

    rows = data if isinstance(data, list) else []
    cameras = parser(rows)

    return {"cameras": cameras, "count": len(cameras)}


@router.get(
    "/api/geocode",
    tags=["WorldView"],
    summary="Place search via OpenStreetMap Nominatim",
)
async def proxy_geocode(
    q: str = Query(..., min_length=2, max_length=200, description="Free-text place query"),
):
    """Proxy place-name search to Nominatim for the WorldView search box."""
    # English names where OSM has them: without it Mount Everest comes back as
    # its Chinese and Tibetan name, which no Latin query matches.
    url = (
        "https://nominatim.openstreetmap.org/search"
        "?format=jsonv2&limit=8&accept-language=en&q=" + quote(q)
    )
    headers = {"User-Agent": "vantage/0.2 (worldview geocoder)"}

    try:
        async with httpx.AsyncClient(timeout=10.0, headers=headers) as client:
            resp = await client.get(url)
            if resp.status_code != 200:
                return {"results": [], "error": "Nominatim unavailable"}
            data = resp.json()
    except Exception:
        return {"results": [], "error": "Nominatim request failed"}

    results = []
    for row in data if isinstance(data, list) else []:
        try:
            results.append({
                "name": row.get("display_name", ""),
                "type": _nominatim_type(row),
                "lat": float(row["lat"]),
                "lon": float(row["lon"]),
                # Nominatim's 0 to 1 prominence of the place; None when absent.
                "importance": _finite_or_none(row.get("importance")),
                "bbox": _nominatim_bbox(row.get("boundingbox")),
            })
        except (KeyError, TypeError, ValueError):
            continue

    return {"results": results, "count": len(results)}


def _nominatim_type(row: dict[str, Any]) -> str:
    """What the place is. A town's outline is "administrative"; its addresstype says "town"."""
    kind = row.get("type") or row.get("category") or "place"
    if kind in ("administrative", "census", "political"):
        kind = row.get("addresstype") or kind
    return str(kind)


def _nominatim_bbox(box: object) -> list[float] | None:
    """Nominatim's ``[south, north, west, east]`` strings as ``[w, s, e, n]`` degrees."""
    if not isinstance(box, (list, tuple)) or len(box) != 4:
        return None
    try:
        south, north, west, east = (float(v) for v in box)
    except (TypeError, ValueError):
        return None
    if not all(math.isfinite(v) for v in (south, north, west, east)):
        return None
    return [west, south, east, north]


def _finite_or_none(value: object) -> float | None:
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        return None
    return float(value) if math.isfinite(value) else None


#: Reverse geocoding: Nominatim asks for at most one request a second and a
#: real User-Agent, so calls are serialised with a gap and answers are cached.
_REVERSE_GAP_S = 1.1
_REVERSE_TTL_S = 24 * 3600.0
_REVERSE_CACHE_MAX = 2048
_reverse_cache: dict[tuple[float, float, int], tuple[float, str]] = {}
_reverse_lock = asyncio.Lock()
_reverse_last = 0.0


@router.get(
    "/api/geocode/reverse",
    tags=["WorldView"],
    summary="Place name for a point via OpenStreetMap Nominatim",
)
async def proxy_reverse_geocode(
    lat: float = Query(..., ge=-90.0, le=90.0, description="Latitude, degrees"),
    lon: float = Query(..., ge=-180.0, le=180.0, description="Longitude, degrees"),
    zoom: int = Query(14, ge=3, le=18, description="Nominatim detail level"),
):
    """The place name for a right-clicked point on the globe (map tools popup)."""
    global _reverse_last
    key = (round(lat, 4), round(lon, 4), zoom)
    hit = _reverse_cache.get(key)
    if hit is not None and time.monotonic() - hit[0] < _REVERSE_TTL_S:
        return {"display_name": hit[1], "cached": True}
    url = (
        "https://nominatim.openstreetmap.org/reverse?format=jsonv2"
        f"&lat={lat:.6f}&lon={lon:.6f}&zoom={zoom}"
    )
    headers = {"User-Agent": "vantage/0.2 (worldview reverse geocoder)"}
    async with _reverse_lock:
        wait = _REVERSE_GAP_S - (time.monotonic() - _reverse_last)
        if wait > 0:
            await asyncio.sleep(wait)
        _reverse_last = time.monotonic()
        try:
            async with httpx.AsyncClient(timeout=10.0, headers=headers) as client:
                resp = await client.get(url)
        except Exception as exc:
            raise HTTPException(status_code=502, detail="Nominatim request failed") from exc
    if resp.status_code != 200:
        raise HTTPException(status_code=502, detail="Nominatim unavailable")
    try:
        data = resp.json()
    except ValueError as exc:
        raise HTTPException(status_code=502, detail="Nominatim sent no JSON") from exc
    name = data.get("display_name", "") if isinstance(data, dict) else ""
    name = name if isinstance(name, str) else ""
    if len(_reverse_cache) >= _REVERSE_CACHE_MAX:
        _reverse_cache.pop(next(iter(_reverse_cache)))
    _reverse_cache[key] = (time.monotonic(), name)
    return {"display_name": name, "cached": False}


# ---------------------------------------------------------------------------
# Conjunction globe data
# ---------------------------------------------------------------------------

#: Risk-level colour palette for CesiumJS rendering.
_RISK_COLORS: dict[str, str] = {
    "CRITICAL":   "#ff0000",
    "HIGH":       "#ff6600",
    "MODERATE":   "#ffcc00",
    "LOW":        "#66ff66",
    "NEGLIGIBLE": "#aaaaaa",
}


def _tle_age_hours(tle: TLERecord, at_dt: datetime) -> float:
    """Hours between a TLE epoch and *at_dt*, never negative.

    Used to size the position-uncertainty estimate drawn on the globe. A TLE
    whose epoch is after the requested time is treated as fresh (0 h) rather
    than as negatively aged.
    """
    epoch = tle.epoch
    if epoch.tzinfo is None:
        epoch = epoch.replace(tzinfo=UTC)
    return max(0.0, (at_dt - epoch).total_seconds() / 3600.0)


def _globe_event(event: ConjunctionEvent, store: TLEStore) -> dict | None:
    """One conjunction event as the globe draws it, or None when an object has no state.

    The dict ``/api/conjunction-globe-data`` returns per event and the live screen
    (``sda.routes.conjlive``) pushes: positions at TCA, B-plane miss, TLE-age
    covariance estimate and Pc, exactly as the pipeline reported them.
    """
    from sda.probability import _rotation_matrix_to_conjunction_plane, sigma_from_tle_age

    tca_dt = event.tca
    if tca_dt.tzinfo is None:
        tca_dt = tca_dt.replace(tzinfo=UTC)

    jd, fr = datetime_to_jd(tca_dt)

    primary_tle = store.get(event.primary)
    secondary_tle = store.get(event.secondary)
    if primary_tle is None or secondary_tle is None:
        return None

    try:
        satrec_p = build_satrec(primary_tle)
        satrec_s = build_satrec(secondary_tle)
        sv_p = propagate_at(satrec_p, tca_dt)
        sv_s = propagate_at(satrec_s, tca_dt)
    except RuntimeError:
        return None

    lat_p, lon_p, alt_p = _teme_to_geographic(
        sv_p.position_km[0], sv_p.position_km[1], sv_p.position_km[2], jd, fr
    )
    lat_s, lon_s, alt_s = _teme_to_geographic(
        sv_s.position_km[0], sv_s.position_km[1], sv_s.position_km[2], jd, fr
    )

    miss_vec = np.array(sv_p.position_km) - np.array(sv_s.position_km)
    rel_vel_vec = np.array(sv_p.velocity_km_s) - np.array(sv_s.velocity_km_s)
    rel_speed = float(np.linalg.norm(rel_vel_vec))
    miss_x_km = 0.0
    miss_y_km = 0.0
    if rel_speed > 1e-10:
        R = _rotation_matrix_to_conjunction_plane(rel_vel_vec)
        miss_rotated = R @ miss_vec
        miss_x_km = float(miss_rotated[0])
        miss_y_km = float(miss_rotated[1])

    pc_model = event.collision_probability
    sigma_combined_km = pc_model.combined_sigma_km if pc_model else 0.0
    # No Pc (docked, co-orbiting, or not computed) stays None: a 0 would read as safe.
    pc_value = pc_model.probability if pc_model else None

    age_p_hours = _tle_age_hours(primary_tle, tca_dt)
    age_s_hours = _tle_age_hours(secondary_tle, tca_dt)
    sigma_p_km = sigma_from_tle_age(age_p_hours)
    sigma_s_km = sigma_from_tle_age(age_s_hours)
    if sigma_combined_km <= 0.0:
        sigma_combined_km = float(math.sqrt(sigma_p_km ** 2 + sigma_s_km ** 2))

    risk_str = event.risk.value
    return {
        "primary_norad_id": event.primary,
        "primary_name": event.primary_name,
        "secondary_norad_id": event.secondary,
        "secondary_name": event.secondary_name,
        "tca": tca_dt.isoformat(),
        "risk": risk_str,
        "risk_color": _RISK_COLORS.get(risk_str, "#aaaaaa"),
        "miss_distance_km": round(event.miss_distance_km, 4),
        "relative_velocity_km_s": round(event.relative_velocity_km_s, 4),
        "primary_position": {
            "lat": round(lat_p, 4),
            "lon": round(lon_p, 4),
            "alt_km": round(alt_p, 1),
        },
        "secondary_position": {
            "lat": round(lat_s, 4),
            "lon": round(lon_s, 4),
            "alt_km": round(alt_s, 1),
        },
        "bplane": {
            "miss_x_km": round(miss_x_km, 6),
            "miss_y_km": round(miss_y_km, 6),
            "sigma_combined_km": round(sigma_combined_km, 6),
        },
        "covariance": {
            "source": "tle-age-estimate",
            "model": "sda.probability.sigma_from_tle_age (Vallado 2013 ch. 9)",
            "isotropic": True,
            "primary_sigma_km": round(sigma_p_km, 6),
            "secondary_sigma_km": round(sigma_s_km, 6),
            "combined_sigma_km": round(sigma_combined_km, 6),
            "primary_tle_age_hours": round(age_p_hours, 3),
            "secondary_tle_age_hours": round(age_s_hours, 3),
        },
        "pc": pc_value,
        "co_orbiting": event.co_orbiting,
        "pc_note": event.pc_note,
    }


@router.post(
    "/api/conjunction-globe-data",
    tags=["WorldView"],
    summary="Conjunction events formatted for CesiumJS globe rendering",
)
def conjunction_globe_data(request: ConjunctionRequest):
    """Run conjunction analysis, enriching each event with geographic
    positions, B-plane projection data and a position-uncertainty estimate
    for CesiumJS rendering.

    Response fields per conjunction: primary_position, secondary_position
    (lat/lon/alt_km at TCA), risk, risk_color, miss_distance_km,
    relative_velocity_km_s, tca (ISO 8601), bplane (miss_x_km, miss_y_km,
    sigma_combined_km), covariance, pc (collision probability).

    The ``covariance`` block is an isotropic 1-sigma position estimate per
    object derived from TLE epoch age (``sda.probability.sigma_from_tle_age``),
    not an operator-supplied covariance matrix. The globe labels the ellipsoids
    it draws from it as TLE-age estimates for exactly that reason.
    """
    from sda.api import store
    from sda.conjunction import find_conjunctions

    events = find_conjunctions(
        store,
        norad_ids=request.norad_ids,
        hours=request.hours,
        threshold_km=request.threshold_km,
        compute_probability=True,
    )

    results = []
    for event in events:
        globe_event = _globe_event(event, store)
        if globe_event is not None:
            results.append(globe_event)

    return {"conjunctions": results, "count": len(results)}

# ---------------------------------------------------------------------------
# Pc history endpoint
# ---------------------------------------------------------------------------

@router.post(
    "/api/conjunction-pc-history",
    tags=["WorldView"],
    summary="Pc evolution over lead times before TCA",
)
def conjunction_pc_history(
    primary_norad_id: int = Query(..., description="NORAD ID of the primary satellite"),
    secondary_norad_id: int = Query(
        ..., description="NORAD ID of the secondary satellite"
    ),
    tca: str = Query(..., description="Time of closest approach as ISO 8601 string"),
    n_points: int = Query(
        default=12,
        ge=2,
        le=48,
        description=(
            "Number of time samples evenly distributed over the 24 h window "
            "before TCA (includes TCA itself at 0 h lead time)"
        ),
    ),
):
    """Simulate Pc evolution by recomputing collision probability at multiple
    lead times before TCA. Returns data points for Pc trending plots.

    Samples are evenly spaced from 24 h before TCA through TCA itself (0 h).
    Each sample re-propagates both satellites and recomputes Pc, capturing
    the changing geometry over the approach window.

    Response items: hours_before_tca, pc, miss_distance_km,
    relative_velocity_km_s, timestamp, co_orbiting, pc_note.

    A docked or co-orbiting pair (``sda.conjunction.co_orbit_flag``, the test the
    screen applies) has no short-encounter 2D Pc: its samples carry pc null with
    pc_note saying why, never a 0 that reads as safe. The top-level co_orbiting and
    pc_note describe the sample nearest TCA.
    """
    from sda.api import store
    from sda.conjunction import co_orbit_flag
    from sda.probability import compute_pc_for_conjunction, sigma_from_tle_age

    try:
        tca_dt = datetime.fromisoformat(tca)
        if tca_dt.tzinfo is None:
            tca_dt = tca_dt.replace(tzinfo=UTC)
    except ValueError as exc:
        raise HTTPException(
            status_code=422,
            detail="Invalid tca format. Expected ISO 8601.",
        ) from exc

    primary_tle = store.get(primary_norad_id)
    secondary_tle = store.get(secondary_norad_id)

    if primary_tle is None:
        raise HTTPException(
            status_code=404,
            detail="Primary satellite " + str(primary_norad_id) + " not found",
        )
    if secondary_tle is None:
        raise HTTPException(
            status_code=404,
            detail="Secondary satellite " + str(secondary_norad_id) + " not found",
        )

    satrec_p = build_satrec(primary_tle)
    satrec_s = build_satrec(secondary_tle)

    max_lead_hours = 24.0
    step_hours = max_lead_hours / (n_points - 1)
    lead_times = [round(max_lead_hours - i * step_hours, 4) for i in range(n_points)]

    history = []
    for lead_h in lead_times:
        sample_dt = tca_dt - timedelta(hours=lead_h)
        try:
            sv_p = propagate_at(satrec_p, sample_dt)
            sv_s = propagate_at(satrec_s, sample_dt)
        except RuntimeError:
            continue

        rel_vel_mag = math.sqrt(
            sum(
                (a - b) ** 2
                for a, b in zip(sv_p.velocity_km_s, sv_s.velocity_km_s, strict=True)
            )
        )
        co_orbiting, pc_note = co_orbit_flag(
            primary_tle, secondary_tle, rel_vel_mag,
            sigma_from_tle_age(_tle_age_hours(primary_tle, sample_dt)),
            sigma_from_tle_age(_tle_age_hours(secondary_tle, sample_dt)),
        )
        try:
            pc_data = compute_pc_for_conjunction(
                pos_primary_km=sv_p.position_km,
                vel_primary_km_s=sv_p.velocity_km_s,
                pos_secondary_km=sv_s.position_km,
                vel_secondary_km_s=sv_s.velocity_km_s,
            )
        except Exception:
            continue

        history.append({
            "hours_before_tca": lead_h,
            "timestamp": sample_dt.isoformat(),
            # Docked or co-orbiting: no 2D Pc (null), never a 0 that reads as safe.
            "pc": None if co_orbiting else pc_data["probability"],
            "miss_distance_km": round(pc_data["miss_distance_km"], 4),
            "relative_velocity_km_s": round(rel_vel_mag, 4),
            "co_orbiting": co_orbiting,
            "pc_note": pc_note,
        })

    # The flag at TCA: the sample with the shortest lead (0 h unless SGP4 failed there).
    nearest = min(history, key=lambda h: h["hours_before_tca"]) if history else None
    return {
        "primary_norad_id": primary_norad_id,
        "secondary_norad_id": secondary_norad_id,
        "tca": tca_dt.isoformat(),
        "n_points": len(history),
        "co_orbiting": None if nearest is None else nearest["co_orbiting"],
        "pc_note": None if nearest is None else nearest["pc_note"],
        "history": history,
    }


# ---------------------------------------------------------------------------
# C3 layer proxies: shared TTL cache
# ---------------------------------------------------------------------------
#
# Every layer below follows one contract, borrowed from the proxies above and
# from gods-eye-view (https://github.com/bilawalsidhu/gods-eye-view, MIT), whose
# server keeps the third-party keys and hands the browser only the parsed rows:
#
#   * the response is always 200 with the layer's list key present,
#   * an upstream failure, a refusal or a missing API key sets ``error`` and
#     leaves the list empty, so the client renders "unavailable" instead of
#     throwing,
#   * successful payloads are cached for a per-layer TTL, because these feeds
#     are polled by every open tab and several of them ask for polite clients.
#
# API keys are read from the environment inside this process only. No handler
# below ever copies a key into a response body.

#: cache key -> (monotonic store time, payload).
_PROXY_CACHE: dict[str, tuple[float, dict]] = {}


def _cache_get(key: str, ttl_s: float) -> dict | None:
    """Return the cached payload for *key* while it is younger than *ttl_s*."""
    entry = _PROXY_CACHE.get(key)
    if entry is None:
        return None
    if time.monotonic() - entry[0] >= ttl_s:
        return None
    return entry[1]


def _cache_put(key: str, payload: dict) -> dict:
    """Store *payload* under *key* and return it unchanged."""
    _PROXY_CACHE[key] = (time.monotonic(), payload)
    return payload


def clear_proxy_caches() -> None:
    """Drop every cached proxy payload. Used by the tests and by /doctor."""
    _PROXY_CACHE.clear()


def _as_float(value: object) -> float:
    """``float()`` for values typed as ``Any | None``.

    Feed rows arrive as untyped JSON, so every coordinate has to be narrowed
    before it is used. Anything that is not a number or a numeric string raises
    TypeError, which every caller already catches alongside ValueError.
    """
    if isinstance(value, (int, float, str)):
        return float(value)
    raise TypeError(f"not a number: {value!r}")


def _as_int(value: object) -> int:
    """``int()`` for a counter held in an untyped state dict."""
    if isinstance(value, (int, float, str)):
        return int(value)
    return 0


def _browser_headers(purpose: str) -> dict[str, str]:
    """User-Agent several of these public APIs require of automated clients."""
    return {
        "User-Agent": f"vantage/0.2 (worldview {purpose})",
        "Accept": "application/json",
    }


async def _get_json(url: str, timeout_s: float = 10.0, purpose: str = "layer"):
    """GET *url* and return parsed JSON, or None on any failure at all.

    Returning None rather than raising keeps every caller's error branch to one
    shape, which is what makes the "empty list plus an error string" contract
    hold for feeds as different as a GeoJSON alert store and a CSV fire feed.
    """
    try:
        async with httpx.AsyncClient(
            timeout=timeout_s, follow_redirects=True, headers=_browser_headers(purpose)
        ) as client:
            resp = await client.get(url)
            if resp.status_code != 200:
                return None
            return resp.json()
    except Exception:
        return None


async def _get_text(url: str, timeout_s: float = 10.0, purpose: str = "layer") -> str | None:
    """GET *url* and return the body text, or None on any failure."""
    try:
        async with httpx.AsyncClient(
            timeout=timeout_s, follow_redirects=True, headers=_browser_headers(purpose)
        ) as client:
            resp = await client.get(url)
            if resp.status_code != 200:
                return None
            return resp.text
    except Exception:
        return None


# ---------------------------------------------------------------------------
# Keyless layer: upcoming launches (Launch Library 2)
# ---------------------------------------------------------------------------

_LAUNCH_URL = (
    "https://ll.thespacedevs.com/2.2.0/launch/upcoming/"
    "?limit=20&hide_recent_previous=true"
)
LAUNCH_CACHE_TTL_S = 900.0


def _parse_launches(data: dict) -> list[dict]:
    """Map Launch Library 2 results to pad-located rows for the globe."""
    rows: list[dict] = []
    for item in (data.get("results") or [])[:40]:
        pad = item.get("pad") or {}
        try:
            lat = _as_float(pad.get("latitude"))
            lon = _as_float(pad.get("longitude"))
        except (TypeError, ValueError):
            continue
        status = item.get("status") or {}
        provider = item.get("launch_service_provider") or {}
        mission = item.get("mission") or {}
        location = pad.get("location") or {}
        rows.append({
            "id": str(item.get("id") or ""),
            "name": item.get("name") or "",
            "net": item.get("net") or "",
            "window_start": item.get("window_start") or "",
            "status": status.get("abbrev") or status.get("name") or "",
            "provider": provider.get("name") or "",
            "mission": mission.get("name") or "",
            "orbit": ((mission.get("orbit") or {}) or {}).get("abbrev") or "",
            "pad": pad.get("name") or "",
            "site": location.get("name") or "",
            "lat": lat,
            "lon": lon,
        })
    return rows


@router.get(
    "/api/launches",
    tags=["WorldView"],
    summary="Upcoming orbital launches from Launch Library 2",
)
async def proxy_launches() -> dict:
    """Upcoming launches with pad coordinates for the launch layer.

    Source: Launch Library 2 (ll.thespacedevs.com), free and keyless. The
    client renders a countdown from ``net``; the server does not compute one so
    the value stays correct however long the response is cached.
    """
    cached = _cache_get("launches", LAUNCH_CACHE_TTL_S)
    if cached is not None:
        return cached

    data = await _get_json(_LAUNCH_URL, timeout_s=12.0, purpose="launches")
    if not isinstance(data, dict):
        return {"launches": [], "count": 0, "error": "Launch Library unavailable"}

    rows = _parse_launches(data)
    return _cache_put("launches", {
        "launches": rows,
        "count": len(rows),
        "source": "Launch Library 2 (thespacedevs)",
    })


# ---------------------------------------------------------------------------
# Keyless layer: NOAA SWPC space weather HUD strip
# ---------------------------------------------------------------------------

_SWPC_KP_URL = "https://services.swpc.noaa.gov/products/noaa-planetary-k-index.json"
# The products/solar-wind/plasma-*.json files were retired (404). Their successor
# is a one-minute list of objects, about 2.8 MB for a day, with several
# spacecraft interleaved in it.
_SWPC_WIND_URL = "https://services.swpc.noaa.gov/json/rtsw/rtsw_wind_1m.json"
_SWPC_WIND_TIMEOUT_S = 20.0
_SWPC_ALERTS_URL = "https://services.swpc.noaa.gov/products/alerts.json"
SPACE_WEATHER_CACHE_TTL_S = 300.0

#: Kp -> NOAA G-scale label. Kp is a quasi-logarithmic 0-9 index; the G scale
#: starts at Kp 5 (G1) and each further step is one more storm level.
def _g_scale(kp: float | None) -> str:
    """NOAA G level for the newest Kp, from the same table as the space weather
    panel (Kp comes in thirds and 5-, 4.67, is already G1); "" with no reading."""
    return spaceweather.g_label(spaceweather.g_from_kp(kp)) or ""


def _swpc_records(data: object) -> list[dict]:
    """SWPC product rows as dicts, from either shape the products have used.

    Current products are a JSON list of objects. Older ones were a header row
    followed by value rows. Anything else yields no rows.
    """
    if not isinstance(data, list):
        return []
    header = data[0] if data else None
    if isinstance(header, list) and all(isinstance(name, str) for name in header):
        return [dict(zip(header, row, strict=False)) for row in data[1:] if isinstance(row, list)]
    return [row for row in data if isinstance(row, dict)]


#: What a reading can physically be. SWPC marks a missing one with a fill value
#: (-9999.9, -99999 and the like), which is a finite number and reached the strip
#: as a reading until it was held to these.
_KP_RANGE = (0.0, 9.0)
_WIND_SPEED_RANGE_KM_S = (50.0, 5000.0)
_WIND_DENSITY_RANGE_P_CM3 = (0.0, 2000.0)

#: A standby spacecraft takes over once the active one's newest reading is this
#: much older than its own. Below that the two simply report a minute apart.
_SWPC_STANDBY_AFTER_S = 600.0


def _swpc_number(
    record: dict, *keys: str, within: tuple[float, float] = (-math.inf, math.inf)
) -> float | None:
    """First number inside *within* found under *keys* (JSON numbers or numeric strings)."""
    low, high = within
    for key in keys:
        value = record.get(key)
        if isinstance(value, bool):
            continue  # float(True) is 1.0, and a flag is not a reading
        try:
            number = _as_float(value)
        except (TypeError, ValueError):
            continue
        if math.isfinite(number) and low <= number <= high:
            return number
    return None


def _swpc_time(tag: str) -> datetime | None:
    """A product time tag as a datetime; both the T and the space forms are in use."""
    try:
        return datetime.fromisoformat(tag.strip().replace(" ", "T").removesuffix("Z"))
    except ValueError:
        return None


def _swpc_kp(data: object) -> tuple[float | None, str]:
    """Newest Kp and its time tag, whatever order the rows arrive in."""
    # Key fallback adapted from simplifaisoul/osiris (MIT),
    # src/app/api/space-weather/route.ts: the 1-minute product names it kp_index.
    rows = [
        (str(rec.get("time_tag") or ""), kp)
        for rec in _swpc_records(data)
        if (kp := _swpc_number(rec, "Kp", "kp_index", within=_KP_RANGE)) is not None
    ]
    if not rows:
        return None, ""
    stamp, kp = max(rows, key=lambda row: row[0])
    return kp, stamp


def _swpc_wind(data: object) -> tuple[float | None, float | None, str]:
    """Newest solar wind speed (km/s), density (p/cm3) and time tag.

    The one-minute product carries several spacecraft at once. Rows from the
    one flagged ``active`` are the ones SWPC publishes, so they win. A standby
    source is used when no active row has a speed, or when the active one has
    gone quiet and its newest reading is more than ten minutes behind the
    standby's. The older product had no ``active`` flag, so a row without one
    counts as active.
    """
    active: list[tuple[str, float, float | None]] = []
    standby: list[tuple[str, float, float | None]] = []
    for rec in _swpc_records(data):
        speed = _swpc_number(rec, "proton_speed", "speed", within=_WIND_SPEED_RANGE_KM_S)
        if speed is None:
            continue
        row = (
            str(rec.get("time_tag") or ""),
            speed,
            _swpc_number(rec, "proton_density", "density", within=_WIND_DENSITY_RANGE_P_CM3),
        )
        (standby if rec.get("active") is False else active).append(row)
    if not active and not standby:
        return None, None, ""
    newest = max(active or standby, key=lambda row: row[0])
    if active and standby:
        backup = max(standby, key=lambda row: row[0])
        primary_at, backup_at = _swpc_time(newest[0]), _swpc_time(backup[0])
        if primary_at is not None and backup_at is not None:
            with contextlib.suppress(TypeError):  # one tag with a zone, one without
                if (backup_at - primary_at).total_seconds() > _SWPC_STANDBY_AFTER_S:
                    newest = backup
    stamp, speed, density = newest
    return speed, density, stamp


@router.get(
    "/api/space-weather",
    tags=["WorldView"],
    summary="NOAA SWPC planetary K index, solar wind and active alerts",
)
async def proxy_space_weather() -> dict:
    """Space-weather HUD strip: Kp, solar wind speed and density, alerts.

    Source: NOAA Space Weather Prediction Center products, public domain and
    keyless. Each of the three products degrades on its own, so a failure of
    the alert feed still leaves Kp and the solar wind on the strip.
    """
    cached = _cache_get("space-weather", SPACE_WEATHER_CACHE_TTL_S)
    if cached is not None:
        return cached

    kp_data, wind_data, alert_data = await asyncio.gather(
        _get_json(_SWPC_KP_URL, purpose="space weather"),
        _get_json(_SWPC_WIND_URL, timeout_s=_SWPC_WIND_TIMEOUT_S, purpose="space weather"),
        _get_json(_SWPC_ALERTS_URL, purpose="space weather"),
    )

    kp, kp_time = _swpc_kp(kp_data)
    speed_km_s, density_p_cm3, wind_time = _swpc_wind(wind_data)

    alerts: list[dict] = []
    if isinstance(alert_data, list):
        for entry in alert_data[:8]:
            if not isinstance(entry, dict):
                continue
            message = str(entry.get("message") or "")
            alerts.append({
                "product_id": entry.get("product_id") or "",
                "issued": entry.get("issue_datetime") or "",
                # The full bulletin is several hundred characters of fixed-width
                # text; the strip shows the first line and links out for the rest.
                "headline": message.strip().splitlines()[0] if message.strip() else "",
            })

    degraded = kp is None and speed_km_s is None and not alerts
    payload = {
        "kp": kp,
        "kp_time": kp_time,
        "g_scale": _g_scale(kp),
        "solar_wind_speed_km_s": speed_km_s,
        "solar_wind_density_p_cm3": density_p_cm3,
        "solar_wind_time": wind_time,
        "alerts": alerts,
        "count": len(alerts),
        "source": "NOAA SWPC",
    }
    if degraded:
        payload["error"] = "SWPC unavailable"
        return payload
    return _cache_put("space-weather", payload)


# ---------------------------------------------------------------------------
# Keyless layer: Holocene volcanoes (Smithsonian GVP)
# ---------------------------------------------------------------------------

_VOLCANO_URL = (
    "https://webservices.volcano.si.edu/geoserver/GVP-VOTW/ows"
    "?service=WFS&version=1.0.0&request=GetFeature"
    "&typeName=GVP-VOTW:Smithsonian_VOTW_Holocene_Volcanoes"
    "&outputFormat=application/json&maxFeatures=1500"
)
VOLCANO_CACHE_TTL_S = 86400.0


def _parse_volcanoes(data: dict) -> list[dict]:
    """Map the Smithsonian GVP WFS GeoJSON to globe rows."""
    rows: list[dict] = []
    for feature in (data.get("features") or [])[:1500]:
        geometry = (feature or {}).get("geometry") or {}
        coords = geometry.get("coordinates")
        if not isinstance(coords, list) or len(coords) < 2:
            continue
        props = feature.get("properties") or {}
        try:
            lon = float(coords[0])
            lat = float(coords[1])
        except (TypeError, ValueError):
            continue
        rows.append({
            "name": props.get("Volcano_Name") or props.get("name") or "",
            "country": props.get("Country") or "",
            "type": props.get("Primary_Volcano_Type") or "",
            "elevation_m": props.get("Elevation") or 0,
            "last_eruption": str(props.get("Last_Eruption_Year") or ""),
            "lat": lat,
            "lon": lon,
        })
    return rows


@router.get(
    "/api/volcanoes",
    tags=["WorldView"],
    summary="Holocene volcanoes from the Smithsonian Global Volcanism Program",
)
async def proxy_volcanoes() -> dict:
    """Volcano locations for the geology layer.

    Source: Smithsonian Institution Global Volcanism Program WFS, keyless. The
    catalog changes on the order of once a year, so it is cached for a day.
    """
    cached = _cache_get("volcanoes", VOLCANO_CACHE_TTL_S)
    if cached is not None:
        return cached

    data = await _get_json(_VOLCANO_URL, timeout_s=20.0, purpose="volcanoes")
    if not isinstance(data, dict):
        return {"volcanoes": [], "count": 0, "error": "Smithsonian GVP unavailable"}

    rows = _parse_volcanoes(data)
    if not rows:
        return {"volcanoes": [], "count": 0, "error": "Smithsonian GVP returned no features"}
    return _cache_put("volcanoes", {
        "volcanoes": rows,
        "count": len(rows),
        "source": "Smithsonian Institution Global Volcanism Program",
    })


# ---------------------------------------------------------------------------
# Keyless layer: active US weather alerts (NWS)
# ---------------------------------------------------------------------------

# No limit parameter: since 2026-11 api.weather.gov answers HTTP 400 "Query parameter
# limit is not recognized" on this endpoint. The handler caps the features it keeps.
_NWS_ALERTS_URL = "https://api.weather.gov/alerts/active?status=actual"
WEATHER_ALERT_CACHE_TTL_S = 180.0

#: NWS severity -> a colour the client can use without a second lookup.
_NWS_SEVERITY_COLORS = {
    "Extreme": "#ff2d55",
    "Severe": "#ff8800",
    "Moderate": "#ffd24e",
    "Minor": "#4ea3ff",
}


def _alert_rings(geometry: object) -> list[list[float]]:
    """Flatten a GeoJSON Polygon or MultiPolygon into lon/lat ring arrays.

    Only outer rings are kept: an alert polygon's holes are rare and a hole
    drawn as a filled ring would read as a second alert.
    """
    if not isinstance(geometry, dict):
        return []
    kind = geometry.get("type")
    coords = geometry.get("coordinates")
    polygons: list = []
    if kind == "Polygon" and isinstance(coords, list):
        polygons = [coords]
    elif kind == "MultiPolygon" and isinstance(coords, list):
        polygons = list(coords)
    else:
        return []

    rings: list[list[float]] = []
    for polygon in polygons[:6]:
        if not isinstance(polygon, list) or not polygon:
            continue
        outer = polygon[0]
        if not isinstance(outer, list) or len(outer) < 3:
            continue
        flat: list[float] = []
        for point in outer[:400]:
            if not isinstance(point, list) or len(point) < 2:
                continue
            with contextlib.suppress(TypeError, ValueError):
                flat.extend([float(point[0]), float(point[1])])
        if len(flat) >= 6:
            rings.append(flat)
    return rings


@router.get(
    "/api/weather-alerts",
    tags=["WorldView"],
    summary="Active official weather warnings: US, Europe, Canada and Japan",
)
async def proxy_weather_alerts() -> dict:
    """Active warning areas from four official sources, each row tagged with its source.

    NOAA's National Weather Service (US), MeteoAlarm (38 European countries and Israel),
    Environment and Climate Change Canada and the Japan Meteorological Agency,
    all keyless (sda.warnings). ``sources`` gives each one's count, credit and
    error; ``error`` is set only when every source failed.
    """
    nws = await _nws_alerts()
    world = await weather_warnings.world_alerts()
    nws_rows = nws.get("alerts") or []
    nws_status: dict[str, Any] = {"name": _NWS_SOURCE, "count": len(nws_rows),
                                  "credit": "NOAA National Weather Service (public domain)"}
    if nws.get("error"):
        nws_status["error"] = nws["error"]
    rows = weather_warnings.merge_alerts([(_NWS_SOURCE, nws_rows)]) + world["alerts"]
    rows.sort(key=lambda r: -weather_warnings.severity_rank(str(r.get("severity") or "")))
    sources = [nws_status, *world["sources"]]
    out: dict[str, Any] = {
        "alerts": rows,
        "count": len(rows),
        "source": "; ".join(s["name"] for s in sources),
        "sources": sources,
        "notes": [*world["notes"], *(s["error"] for s in sources if s.get("error"))],
    }
    failed = [s["error"] for s in sources if s.get("error") and not s.get("count")]
    if not rows and len(failed) == len(sources):
        out["error"] = "No warning source answered: " + "; ".join(failed)
    return out


_NWS_SOURCE = "NOAA National Weather Service"


async def _nws_alerts() -> dict:
    """Active NWS alert polygons.

    Source: api.weather.gov, keyless, US coverage only. Alerts without a
    geometry (county-coded only) are dropped rather than placed at a guessed
    centroid.
    """
    cached = _cache_get("weather-alerts", WEATHER_ALERT_CACHE_TTL_S)
    if cached is not None:
        return cached

    data = await _get_json(_NWS_ALERTS_URL, timeout_s=15.0, purpose="weather alerts")
    if not isinstance(data, dict):
        return {"alerts": [], "count": 0, "error": "api.weather.gov unavailable"}

    rows: list[dict] = []
    for feature in (data.get("features") or [])[:300]:
        rings = _alert_rings((feature or {}).get("geometry"))
        if not rings:
            continue
        props = feature.get("properties") or {}
        severity = str(props.get("severity") or "")
        rows.append({
            "id": str(feature.get("id") or ""),
            "event": props.get("event") or "",
            "headline": props.get("headline") or "",
            "severity": severity,
            "urgency": props.get("urgency") or "",
            "area": props.get("areaDesc") or "",
            "expires": props.get("expires") or "",
            "color": _NWS_SEVERITY_COLORS.get(severity, "#8899aa"),
            "rings": rings,
            "onset": props.get("onset") or props.get("effective") or "",
            "sender": props.get("senderName") or "",
            "country": "US",
            "source": _NWS_SOURCE,
        })

    return _cache_put("weather-alerts", {
        "alerts": rows,
        "count": len(rows),
        "source": "NOAA National Weather Service (US only)",
    })


# ---------------------------------------------------------------------------
# Keyless layer: GDELT 2.0 event export, grouped by place
# ---------------------------------------------------------------------------
# The GEO 2.0 API this layer used to call (api.gdeltproject.org/api/v2/geo/geo)
# answers 404 since 2026-11. The 15-minute event export is read and cached by
# sda.intel; this route only groups its rows by place.

GDELT_CACHE_TTL_S = 120.0
GDELT_SLOT_MINUTES = 15
_GDELT_MAX_QUERY = 120
_GDELT_MAX_PLACES = 400


def gdelt_places(rows: list[dict], query: str = "", limit: int = _GDELT_MAX_PLACES) -> list[dict]:
    """Group located GDELT events by place, busiest first.

    ``count`` is the summed article count at the place (an event with no
    article count weighs 1), not a severity. ``tone`` is the article-weighted
    mean tone. ``event`` is the commonest CAMEO root at the place, and
    ``source_url`` is the most-cited event's article. ``query`` keeps only
    events whose place or event label contains it, case-insensitively.
    """
    needle = query.strip().lower()
    groups: dict[tuple[float, float, str], dict] = {}
    for r in rows:
        place = str(r.get("place") or "")
        label = str(r.get("event") or "")
        if needle and needle not in place.lower() and needle not in label.lower():
            continue
        try:
            lat = float(r["lat"])
            lon = float(r["lon"])
        except (KeyError, TypeError, ValueError):
            continue
        weight = max(1, int(r.get("articles") or 0))
        key = (round(lat, 3), round(lon, 3), place)
        g = groups.get(key)
        if g is None:
            g = groups[key] = {
                "name": place, "lat": lat, "lon": lon, "count": 0, "events": 0,
                "conflict": 0, "_tone": 0.0, "_labels": {}, "_best": -1,
                "source_url": "", "date": "",
            }
        g["count"] += weight
        g["events"] += 1
        g["_tone"] += float(r.get("tone") or 0.0) * weight
        if r.get("quad_class") in (3, 4):
            g["conflict"] += 1
        if label:
            g["_labels"][label] = g["_labels"].get(label, 0) + 1
        url = str(r.get("source_url") or "")
        if url and weight > g["_best"]:
            g["_best"] = weight
            g["source_url"] = url
        date = str(r.get("date") or "")
        if date > g["date"]:
            g["date"] = date

    out: list[dict] = []
    for g in groups.values():
        labels: dict[str, int] = g.pop("_labels")
        g["event"] = max(labels, key=lambda k: (labels[k], k)) if labels else ""
        g["tone"] = round(g.pop("_tone") / g["count"], 2)
        g.pop("_best")
        out.append(g)
    out.sort(key=lambda g: (-g["count"], -g["events"], g["name"]))
    return out[:limit]


@router.get(
    "/api/gdelt",
    tags=["WorldView"],
    summary="Geolocated news events from the GDELT 2.0 event export, grouped by place",
)
async def proxy_gdelt(
    q: str = Query(default="", max_length=_GDELT_MAX_QUERY),
    minutes: int = Query(default=60, ge=GDELT_SLOT_MINUTES, le=120),
) -> dict:
    """Places in the news over the last ``minutes``, as globe points.

    Source: GDELT Project 2.0 event export (15-minute files), keyless. Actor
    names are dropped upstream in sda.intel because they can name people.
    """
    from sda import intel  # imported here: sda.intel imports this module

    query = q.strip()
    slots = max(1, minutes // GDELT_SLOT_MINUTES)
    cache_key = f"gdelt:{query.lower()}:{slots}"
    cached = _cache_get(cache_key, GDELT_CACHE_TTL_S)
    if cached is not None:
        return cached

    rows = await intel.fetch_gdelt_events(max_age_slots=slots)
    if not rows:
        return {"events": [], "count": 0, "query": query, "error": "GDELT unavailable"}

    places = gdelt_places(rows, query)
    status = intel.gdelt_status()
    return _cache_put(cache_key, {
        "events": places,
        "count": len(places),
        "raw_events": len(rows),
        "query": query,
        "minutes": slots * GDELT_SLOT_MINUTES,
        "newest": status.get("newest", ""),
        "source": "GDELT Project 2.0 event export",
    })


# ---------------------------------------------------------------------------
# Keyless layer: Radio Browser stations near a point
# ---------------------------------------------------------------------------

_RADIO_URL = (
    "https://de1.api.radio-browser.info/json/stations/search"
    "?limit={limit}&hidebroken=true&has_geo_info=true&order=clickcount&reverse=true"
    "&geo_lat={lat}&geo_long={lon}&geo_distance={distance_m}"
)
RADIO_CACHE_TTL_S = 900.0


@router.get(
    "/api/radio",
    tags=["WorldView"],
    summary="Internet radio stations near a point (Radio Browser)",
)
async def proxy_radio(
    lat: float = Query(..., ge=-90.0, le=90.0),
    lon: float = Query(..., ge=-180.0, le=180.0),
    radius_km: float = Query(default=400.0, gt=0.0, le=5000.0),
    limit: int = Query(default=60, ge=1, le=200),
) -> dict:
    """Geolocated radio stations around the camera target.

    Source: Radio Browser community API, keyless. Stream URLs are passed
    straight through; the browser plays them, the server never proxies audio.
    """
    cache_key = f"radio:{round(lat, 1)}:{round(lon, 1)}:{int(radius_km)}:{limit}"
    cached = _cache_get(cache_key, RADIO_CACHE_TTL_S)
    if cached is not None:
        return cached

    url = _RADIO_URL.format(
        limit=limit, lat=lat, lon=lon, distance_m=int(radius_km * 1000.0)
    )
    data = await _get_json(url, timeout_s=12.0, purpose="radio")
    if not isinstance(data, list):
        return {"stations": [], "count": 0, "error": "Radio Browser unavailable"}

    rows: list[dict] = []
    for row in data[:limit]:
        if not isinstance(row, dict):
            continue
        try:
            station_lat = _as_float(row.get("geo_lat"))
            station_lon = _as_float(row.get("geo_long"))
        except (TypeError, ValueError):
            continue
        rows.append({
            "id": str(row.get("stationuuid") or ""),
            "name": (row.get("name") or "").strip(),
            "country": row.get("country") or "",
            "tags": row.get("tags") or "",
            "bitrate": row.get("bitrate") or 0,
            "url": row.get("url_resolved") or row.get("url") or "",
            "lat": station_lat,
            "lon": station_lon,
        })

    return _cache_put(cache_key, {
        "stations": rows,
        "count": len(rows),
        "source": "Radio Browser",
    })


# ---------------------------------------------------------------------------
# Keyless layer: GBFS bikeshare stations
# ---------------------------------------------------------------------------

#: city -> GBFS feed root. Every one of these publishes the General Bikeshare
#: Feed Specification openly; the list is configurable only in the sense that a
#: new city is one entry here plus one option in the client selector.
_GBFS_CITIES: dict[str, tuple[str, str]] = {
    "nyc": ("New York (Citi Bike)", "https://gbfs.citibikenyc.com/gbfs/en/"),
    "dc": ("Washington DC (Capital Bikeshare)", "https://gbfs.capitalbikeshare.com/gbfs/en/"),
    "chicago": ("Chicago (Divvy)", "https://gbfs.divvybikes.com/gbfs/en/"),
    "boston": ("Boston (Bluebikes)", "https://gbfs.bluebikes.com/gbfs/en/"),
    "sf": ("San Francisco (Bay Wheels)", "https://gbfs.baywheels.com/gbfs/en/"),
}
GBFS_CACHE_TTL_S = 120.0


def _merge_gbfs(info: dict, status: dict) -> list[dict]:
    """Join GBFS station_information with station_status on station_id."""
    by_id: dict[str, dict] = {}
    for station in ((info.get("data") or {}).get("stations") or [])[:2000]:
        if not isinstance(station, dict):
            continue
        station_id = str(station.get("station_id") or "")
        try:
            lat = _as_float(station.get("lat"))
            lon = _as_float(station.get("lon"))
        except (TypeError, ValueError):
            continue
        if not station_id:
            continue
        by_id[station_id] = {
            "id": station_id,
            "name": station.get("name") or "",
            "capacity": station.get("capacity") or 0,
            "lat": lat,
            "lon": lon,
            "bikes_available": None,
            "docks_available": None,
        }

    for row in ((status.get("data") or {}).get("stations") or [])[:2000]:
        if not isinstance(row, dict):
            continue
        entry = by_id.get(str(row.get("station_id") or ""))
        if entry is None:
            continue
        entry["bikes_available"] = row.get("num_bikes_available")
        entry["docks_available"] = row.get("num_docks_available")

    return list(by_id.values())


@router.get(
    "/api/bikeshare",
    tags=["WorldView"],
    summary="GBFS bikeshare stations and live availability",
)
async def proxy_bikeshare(
    city: str = Query(default="nyc", description="One of: " + ", ".join(_GBFS_CITIES)),
) -> dict:
    """Bikeshare docks with live bike and dock counts.

    Source: the operator's own GBFS feed, keyless and openly licensed. Both
    halves of the feed are fetched together; either one failing gives the
    empty-list answer rather than a half-populated map.
    """
    key = city.lower().strip()
    if key not in _GBFS_CITIES:
        return {
            "stations": [],
            "count": 0,
            "cities": sorted(_GBFS_CITIES),
            "error": f"Unknown city {city!r}",
        }

    cache_key = f"bikeshare:{key}"
    cached = _cache_get(cache_key, GBFS_CACHE_TTL_S)
    if cached is not None:
        return cached

    label, root = _GBFS_CITIES[key]
    info, status = await asyncio.gather(
        _get_json(root + "station_information.json", purpose="bikeshare"),
        _get_json(root + "station_status.json", purpose="bikeshare"),
    )
    if not isinstance(info, dict) or not isinstance(status, dict):
        return {
            "stations": [],
            "count": 0,
            "city": key,
            "cities": sorted(_GBFS_CITIES),
            "error": "GBFS feed unavailable",
        }

    rows = _merge_gbfs(info, status)
    return _cache_put(cache_key, {
        "stations": rows,
        "count": len(rows),
        "city": key,
        "city_label": label,
        "cities": sorted(_GBFS_CITIES),
        "source": "General Bikeshare Feed Specification",
    })


# ---------------------------------------------------------------------------
# Keyless layer: OSM military installations (Overpass)
# ---------------------------------------------------------------------------

_MILITARY_MAX_SPAN_DEG = 6.0
_MILITARY_MAX_FEATURES = 300


@router.get(
    "/api/military-sites",
    tags=["WorldView"],
    summary="Military installations in a bounding box from OpenStreetMap",
)
async def proxy_military_sites(
    south: float = Query(..., ge=-90.0, le=90.0),
    west: float = Query(..., ge=-180.0, le=180.0),
    north: float = Query(..., ge=-90.0, le=90.0),
    east: float = Query(..., ge=-180.0, le=180.0),
) -> dict:
    """Mapped military land use and installations inside the bbox.

    Source: OpenStreetMap via Overpass, ODbL, same proxy pattern and polite
    User-Agent as the traffic layer. ``out center`` collapses ways and
    relations to one point each, which is what the globe draws.
    """
    if north <= south or east <= west:
        raise HTTPException(status_code=422, detail="Empty bounding box")
    if (north - south) > _MILITARY_MAX_SPAN_DEG or (east - west) > _MILITARY_MAX_SPAN_DEG:
        raise HTTPException(
            status_code=422,
            detail=f"Bounding box span exceeds {_MILITARY_MAX_SPAN_DEG} degrees",
        )

    bbox = f"({south},{west},{north},{east})"
    overpass_query = (
        "[out:json][timeout:20];("
        f'node["military"]{bbox};'
        f'way["military"]{bbox};'
        f'way["landuse"="military"]{bbox};'
        f'relation["landuse"="military"]{bbox};'
        f");out center {_MILITARY_MAX_FEATURES};"
    )
    url = "https://overpass-api.de/api/interpreter?data=" + quote(overpass_query)
    headers = {"User-Agent": "vantage/0.2 (worldview military sites)"}

    try:
        async with httpx.AsyncClient(timeout=25.0, headers=headers) as client:
            resp = await client.get(url)
            if resp.status_code != 200:
                return {"sites": [], "count": 0, "error": "Overpass unavailable"}
            data = resp.json()
    except Exception:
        return {"sites": [], "count": 0, "error": "Overpass request failed"}

    rows: list[dict] = []
    for element in (data.get("elements") or [])[:_MILITARY_MAX_FEATURES]:
        if not isinstance(element, dict):
            continue
        center = element.get("center") or {}
        lat = element.get("lat", center.get("lat"))
        lon = element.get("lon", center.get("lon"))
        if lat is None or lon is None:
            continue
        tags = element.get("tags") or {}
        rows.append({
            "id": f"{element.get('type', 'node')}/{element.get('id', '')}",
            "name": tags.get("name") or tags.get("operator") or "UNNAMED",
            "kind": tags.get("military") or tags.get("landuse") or "military",
            "operator": tags.get("operator") or "",
            "lat": float(lat),
            "lon": float(lon),
        })

    return {
        "sites": rows,
        "count": len(rows),
        "source": "OpenStreetMap via Overpass (ODbL)",
    }


# ---------------------------------------------------------------------------
# Keyed layer: NASA FIRMS active fires (FIRMS_MAP_KEY)
# ---------------------------------------------------------------------------

_FIRMS_URL = (
    "https://firms.modaps.eosdis.nasa.gov/api/area/csv/"
    "{key}/{source}/{area}/{days}"
)
FIRMS_CACHE_TTL_S = 600.0
_FIRMS_SOURCES = ("VIIRS_SNPP_NRT", "VIIRS_NOAA20_NRT", "MODIS_NRT")
_FIRMS_MAX_ROWS = 3000


def _parse_firms_csv(text: str, max_rows: int = _FIRMS_MAX_ROWS) -> list[dict]:
    """Parse the FIRMS area CSV into fire rows.

    The header names differ between the VIIRS and MODIS products (bright_ti4
    against brightness), so columns are looked up by name and the brightness
    field is whichever of the known names is present.
    """
    lines = [line for line in text.splitlines() if line.strip()]
    if len(lines) < 2:
        return []
    header = [name.strip().lower() for name in lines[0].split(",")]
    index = {name: i for i, name in enumerate(header)}
    if "latitude" not in index or "longitude" not in index:
        return []

    def field(cells: list[str], name: str) -> str:
        position = index.get(name)
        if position is None or position >= len(cells):
            return ""
        return cells[position].strip()

    rows: list[dict] = []
    for line in lines[1:max_rows + 1]:
        cells = line.split(",")
        try:
            lat = float(field(cells, "latitude"))
            lon = float(field(cells, "longitude"))
        except ValueError:
            continue
        brightness = field(cells, "bright_ti4") or field(cells, "brightness")
        frp = field(cells, "frp")
        rows.append({
            "lat": lat,
            "lon": lon,
            "brightness_k": float(brightness) if brightness else 0.0,
            "frp_mw": float(frp) if frp else 0.0,
            "confidence": field(cells, "confidence"),
            "acq_date": field(cells, "acq_date"),
            "acq_time": field(cells, "acq_time"),
            "daynight": field(cells, "daynight"),
            "satellite": field(cells, "satellite"),
        })
    return rows


@router.get(
    "/api/fires",
    tags=["WorldView"],
    summary="NASA FIRMS active fire detections (needs FIRMS_MAP_KEY)",
)
async def proxy_fires(
    days: int = Query(default=1, ge=1, le=7),
    source: str = Query(default="VIIRS_SNPP_NRT"),
    south: float = Query(default=-90.0, ge=-90.0, le=90.0),
    west: float = Query(default=-180.0, ge=-180.0, le=180.0),
    north: float = Query(default=90.0, ge=-90.0, le=90.0),
    east: float = Query(default=180.0, ge=-180.0, le=180.0),
) -> dict:
    """Active fire detections for the fire layer.

    The FIRMS map key is read from ``FIRMS_MAP_KEY`` in this process and is
    never included in the response, so the browser never sees it. Without the
    key the endpoint answers 200 with an empty list and a setup hint, which is
    what makes the layer toggle degrade instead of erroring.
    """
    key = (os.environ.get("FIRMS_MAP_KEY") or "").strip()
    if not key:
        return {
            "fires": [],
            "count": 0,
            "key_configured": False,
            "error": "FIRMS_MAP_KEY is not set on the server",
        }
    if source not in _FIRMS_SOURCES:
        return {
            "fires": [],
            "count": 0,
            "key_configured": True,
            "error": f"Unknown source {source!r}; one of {', '.join(_FIRMS_SOURCES)}",
        }
    if north <= south or east <= west:
        raise HTTPException(status_code=422, detail="Empty bounding box")

    area = "world" if (south, west, north, east) == (-90.0, -180.0, 90.0, 180.0) else (
        f"{west},{south},{east},{north}"
    )
    cache_key = f"fires:{source}:{days}:{area}"
    cached = _cache_get(cache_key, FIRMS_CACHE_TTL_S)
    if cached is not None:
        return cached

    url = _FIRMS_URL.format(key=key, source=source, area=area, days=days)
    text = await _get_text(url, timeout_s=25.0, purpose="fires")
    if text is None:
        return {
            "fires": [],
            "count": 0,
            "key_configured": True,
            "error": "FIRMS unavailable",
        }
    if "Invalid" in text[:200] or text.lstrip().startswith("<"):
        # FIRMS answers a bad or exhausted key with prose, not an HTTP error.
        return {
            "fires": [],
            "count": 0,
            "key_configured": True,
            "error": "FIRMS refused the request (key invalid or transaction limit)",
        }

    rows = _parse_firms_csv(text)
    return _cache_put(cache_key, {
        "fires": rows,
        "count": len(rows),
        "key_configured": True,
        "source": f"NASA FIRMS {source}",
    })


# ---------------------------------------------------------------------------
# Keyed layer: AIS vessel positions over the AISStream WebSocket
# ---------------------------------------------------------------------------
#
# AISStream pushes vessel reports over a single authenticated WebSocket; there
# is no request/response endpoint to poll. So the server holds one subscription
# open, keeps the latest report per MMSI, and serves that cache over a plain
# GET with a bounding box. The API key stays in this process: it is sent to
# AISStream in the subscribe frame and never appears in a response.
#
# The reader stops itself once nobody has asked for AIS in AIS_IDLE_STOP_S, so
# a socket is only open while the layer is actually on, and no shutdown hook in
# api.py (which this package does not own) is needed.

AIS_WS_URL = "wss://stream.aisstream.io/v0/stream"
AIS_CACHE_LIMIT = 4000
AIS_STALE_S = 900.0
AIS_IDLE_STOP_S = 300.0
AIS_RECONNECT_MIN_S = 2.0
AIS_RECONNECT_MAX_S = 60.0

_AIS_STATE: dict[str, object] = {
    "vessels": {},          # mmsi -> row
    "task": None,           # asyncio.Task or None
    "connected": False,
    "error": None,
    "messages": 0,
    "last_request": 0.0,
}


def _ais_vessels() -> dict[str, dict]:
    """The per-MMSI cache, typed for mypy."""
    vessels = _AIS_STATE["vessels"]
    if not isinstance(vessels, dict):
        vessels = {}
        _AIS_STATE["vessels"] = vessels
    return vessels


def ais_subscribe_frame(api_key: str) -> str:
    """The AISStream subscribe frame: whole globe, positions plus static data.

    The two static types (ship particulars, destination, ETA) go to
    sda.vesselinfo; only PositionReport frames write the position cache.
    """
    from sda import vesselinfo

    return json.dumps({
        "APIKey": api_key,
        "BoundingBoxes": [[[-90.0, -180.0], [90.0, 180.0]]],
        "FilterMessageTypes": ["PositionReport", *vesselinfo.STATIC_TYPES],
    })


def ais_ingest(payload: object) -> bool:
    """Fold one AISStream frame into the per-MMSI cache.

    Returns True when a vessel row was written. Frames of other message types,
    frames without a position and malformed frames are ignored rather than
    raising, because one bad frame must not tear down the subscription.
    """
    if not isinstance(payload, dict):
        return False
    meta = payload.get("MetaData")
    if not isinstance(meta, dict):
        return False
    mmsi = meta.get("MMSI") or meta.get("MMSI_String")
    if mmsi is None:
        return False

    from sda import vesselinfo

    message = payload.get("Message")
    if (isinstance(message, dict) and "PositionReport" not in message
            and any(k in message for k in vesselinfo.STATIC_TYPES)):
        # Static data (particulars, destination, ETA): never a position row.
        vesselinfo.merge_static(str(mmsi), message)
        return False
    report = (message or {}).get("PositionReport") or {} if isinstance(message, dict) else {}
    lat = report.get("Latitude", meta.get("latitude"))
    lon = report.get("Longitude", meta.get("longitude"))
    try:
        lat_f = _as_float(lat)
        lon_f = _as_float(lon)
    except (TypeError, ValueError):
        return False
    if not (-90.0 <= lat_f <= 90.0 and -180.0 <= lon_f <= 180.0):
        return False

    vessels = _ais_vessels()
    vessels[str(mmsi)] = {
        "mmsi": str(mmsi),
        "name": str(meta.get("ShipName") or "").strip(),
        "lat": lat_f,
        "lon": lon_f,
        "sog_kn": report.get("Sog"),
        "cog_deg": report.get("Cog"),
        "heading_deg": report.get("TrueHeading"),
        "nav_status": report.get("NavigationalStatus"),
        "time_utc": str(meta.get("time_utc") or ""),
        "received": time.time(),
    }
    vesselinfo.record_position(str(mmsi), vessels[str(mmsi)]["received"], lat_f, lon_f,
                               report.get("Sog"))
    archive_ship(vessels[str(mmsi)])
    _AIS_STATE["messages"] = _as_int(_AIS_STATE.get("messages")) + 1

    # Oldest-first eviction keeps the cache bounded without a sweep on every
    # frame; dict order is insertion order and each write re-inserts.
    while len(vessels) > AIS_CACHE_LIMIT:
        vessels.pop(next(iter(vessels)), None)
    return True


def archive_ship(row: dict[str, Any]) -> None:
    """One AIS position to the track archive when SDA_TRACK_DIR is set.

    record_ships only buffers (the archive's own thread writes), so this is cheap
    on the event loop; a fault is swallowed so the subscription never drops.
    """
    from sda import trackstore

    if not trackstore.enabled():
        return
    with contextlib.suppress(Exception):
        trackstore.record_ships([{
            "mmsi": row["mmsi"], "t": row["received"], "lat": row["lat"], "lon": row["lon"],
            "sog_kn": row.get("sog_kn"), "hdg": row.get("heading_deg"),
            "cog": row.get("cog_deg"), "nav_status": row.get("nav_status"),
        }])


async def _open_ais_socket(url: str) -> Any:
    """Open the AISStream WebSocket. Split out so tests can substitute it."""
    from websockets.asyncio.client import connect

    return connect(url, open_timeout=10, close_timeout=5)


def _ais_idle() -> bool:
    """True once nothing has asked for AIS data for AIS_IDLE_STOP_S."""
    last = float(_AIS_STATE.get("last_request") or 0.0)  # type: ignore[arg-type]
    return (time.monotonic() - last) >= AIS_IDLE_STOP_S


async def _ais_reader(api_key: str) -> None:
    """Hold the AISStream subscription open until the layer goes idle."""
    backoff = AIS_RECONNECT_MIN_S
    try:
        while not _ais_idle():
            try:
                socket_cm = await _open_ais_socket(AIS_WS_URL)
                async with socket_cm as socket:
                    await socket.send(ais_subscribe_frame(api_key))
                    _AIS_STATE["connected"] = True
                    _AIS_STATE["error"] = None
                    backoff = AIS_RECONNECT_MIN_S
                    async for raw in socket:
                        with contextlib.suppress(ValueError, TypeError):
                            ais_ingest(json.loads(raw))
                        if _ais_idle():
                            break
            except asyncio.CancelledError:
                raise
            except Exception as exc:  # network, auth, protocol: all retryable
                _AIS_STATE["error"] = f"{type(exc).__name__}: {exc}"
            _AIS_STATE["connected"] = False
            if _ais_idle():
                break
            await asyncio.sleep(backoff)
            backoff = min(backoff * 2.0, AIS_RECONNECT_MAX_S)
    finally:
        _AIS_STATE["connected"] = False
        _AIS_STATE["task"] = None


def _ais_ensure_stream(api_key: str) -> None:
    """Start the reader task if one is not already running."""
    task = _AIS_STATE.get("task")
    if isinstance(task, asyncio.Task) and not task.done():
        return
    with contextlib.suppress(RuntimeError):
        _AIS_STATE["task"] = asyncio.get_running_loop().create_task(_ais_reader(api_key))


def stop_ais_stream() -> None:
    """Cancel the reader and drop the cache. Used by the tests."""
    task = _AIS_STATE.get("task")
    if isinstance(task, asyncio.Task):
        task.cancel()
    _AIS_STATE["task"] = None
    _AIS_STATE["connected"] = False
    _AIS_STATE["error"] = None
    _AIS_STATE["messages"] = 0
    _AIS_STATE["last_request"] = 0.0
    _ais_vessels().clear()


@router.get(
    "/api/ais",
    tags=["WorldView"],
    summary="AIS vessel positions in a bounding box (needs AISSTREAM_API_KEY)",
)
async def proxy_ais(
    south: float = Query(default=-90.0, ge=-90.0, le=90.0),
    west: float = Query(default=-180.0, ge=-180.0, le=180.0),
    north: float = Query(default=90.0, ge=-90.0, le=90.0),
    east: float = Query(default=180.0, ge=-180.0, le=180.0),
    limit: int = Query(default=2000, ge=1, le=5000),
) -> dict:
    """Latest cached vessel position per MMSI inside the bounding box.

    The first call starts the subscription, so it usually answers with a small
    or empty list and ``connected`` false; the layer polls and fills in. The
    key is read from ``AISSTREAM_API_KEY`` server-side and never returned.
    """
    if north <= south or east <= west:
        raise HTTPException(status_code=422, detail="Empty bounding box")

    key = (os.environ.get("AISSTREAM_API_KEY") or "").strip()
    if not key:
        return {
            "vessels": [],
            "count": 0,
            "key_configured": False,
            "connected": False,
            "error": "AISSTREAM_API_KEY is not set on the server",
        }

    _AIS_STATE["last_request"] = time.monotonic()
    _ais_ensure_stream(key)

    cutoff = time.time() - AIS_STALE_S
    rows: list[dict] = []
    for vessel in list(_ais_vessels().values()):
        if float(vessel["received"]) < cutoff:
            continue
        if not (south <= vessel["lat"] <= north):
            continue
        if not (west <= vessel["lon"] <= east):
            continue
        rows.append({k: v for k, v in vessel.items() if k != "received"})
        if len(rows) >= limit:
            break

    return {
        "vessels": rows,
        "count": len(rows),
        "key_configured": True,
        "connected": bool(_AIS_STATE.get("connected")),
        "cached_vessels": len(_ais_vessels()),
        "messages": _AIS_STATE.get("messages", 0),
        "error": _AIS_STATE.get("error"),
        "source": "AISStream",
    }
