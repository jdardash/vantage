"""CZML export of satellite tracks and conjunctions for any Cesium viewer.

CZML is the JSON packet stream Cesium reads (CzmlDataSource.load). A file
written here opens in Cesium ion, Cesium Sandcastle or any page built on
CesiumJS, and plays back the sampled window on Cesium's own clock.

Positions are display geographic (longitude and latitude in degrees, height in
metres) on purpose. CZML's ``INERTIAL`` frame is ICRF, not the TEME frame SGP4
produces, and the two differ by tens of kilometres in low orbit, so writing
TEME vectors as INERTIAL would misplace every object. The route converts each
SGP4 state with the app's one display conversion and hands the result here.

Longitudes are unwrapped before they are written: a track crossing the
antimeridian goes 179, 181, 183 rather than 179, -179, -177, so an
interpolating reader never sweeps a track the long way round the globe.
"""

from __future__ import annotations

import html
import math
from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from typing import Any

#: Seconds either side of TCA during which a conjunction marker is shown.
EVENT_WINDOW_S = 300.0
#: Trail drawn behind each satellite, in seconds (one LEO orbit, about 90 min).
TRAIL_S = 5400.0
#: Colour of a conjunction marker whose risk has no palette entry.
FALLBACK_HEX = "#aaaaaa"

_TRACK_RGBA = [0, 229, 255, 255]  # the globe's HUD cyan


@dataclass(frozen=True)
class CzmlTrack:
    """One object sampled on a time grid, offsets in seconds from the export start."""

    norad_id: int
    name: str
    offsets_s: list[float]
    lon_deg: list[float]
    lat_deg: list[float]
    alt_m: list[float]


def iso_utc(dt: datetime) -> str:
    """ISO 8601 in UTC with a trailing Z; a naive datetime is taken as UTC."""
    if dt.tzinfo is None:
        dt = dt.replace(tzinfo=UTC)
    dt = dt.astimezone(UTC)
    if dt.microsecond:
        return dt.strftime("%Y-%m-%dT%H:%M:%S.%f").rstrip("0") + "Z"
    return dt.strftime("%Y-%m-%dT%H:%M:%SZ")


def unwrap_longitudes(lon_deg: Sequence[float]) -> list[float]:
    """Longitudes made continuous: each step from the last is under 180 degrees.

    The first value is kept as given; every later one is shifted by a whole
    number of turns so it lies within half a turn of its predecessor.
    """
    out: list[float] = []
    for lon in lon_deg:
        value = float(lon)
        if out:
            prev = out[-1]
            value -= 360.0 * round((value - prev) / 360.0)
        out.append(value)
    return out


def hex_to_rgba(color: str, alpha: int = 255) -> list[int]:
    """'#rrggbb' to a CZML rgba list; anything unreadable becomes the fallback grey."""
    text = color.strip().lstrip("#") if isinstance(color, str) else ""
    if len(text) != 6:
        text = FALLBACK_HEX.lstrip("#")
    try:
        r, g, b = (int(text[i:i + 2], 16) for i in (0, 2, 4))
    except ValueError:
        r, g, b = (int(FALLBACK_HEX[i:i + 2], 16) for i in (1, 3, 5))
    return [r, g, b, alpha]


def _parse_time(value: Any) -> datetime | None:
    if isinstance(value, datetime):
        return value if value.tzinfo else value.replace(tzinfo=UTC)
    if not isinstance(value, str) or not value:
        return None
    try:
        parsed = datetime.fromisoformat(value.replace("Z", "+00:00"))
    except ValueError:
        return None
    return parsed if parsed.tzinfo else parsed.replace(tzinfo=UTC)


def _finite(value: Any) -> float | None:
    try:
        number = float(value)
    except (TypeError, ValueError):
        return None
    return number if math.isfinite(number) else None


def _document_packet(name: str, start: datetime, end: datetime) -> dict[str, Any]:
    return {
        "id": "document",
        "name": name,
        "version": "1.0",
        "clock": {
            "interval": f"{iso_utc(start)}/{iso_utc(end)}",
            "currentTime": iso_utc(start),
            "multiplier": 60,
        },
    }


def _track_packet(track: CzmlTrack, start: datetime, end: datetime) -> dict[str, Any]:
    lons = unwrap_longitudes(track.lon_deg)
    coords: list[float] = []
    for t, lon, lat, h in zip(track.offsets_s, lons, track.lat_deg, track.alt_m, strict=True):
        coords.extend((round(float(t), 3), round(lon, 6), round(float(lat), 6),
                       round(float(h), 1)))
    name = track.name or f"NORAD {track.norad_id}"
    first = start + timedelta(seconds=track.offsets_s[0]) if track.offsets_s else start
    last = start + timedelta(seconds=track.offsets_s[-1]) if track.offsets_s else end
    description = (
        f"<p><b>{html.escape(name)}</b>, NORAD {track.norad_id}</p>"
        f"<p>Sampled {len(track.offsets_s)} times from {iso_utc(first)} to {iso_utc(last)}.</p>"
        "<p>SGP4 (WGS72) from the current TLE, converted to display geographic "
        "coordinates by Vantage. Positions between samples are Lagrange interpolated.</p>"
    )
    return {
        "id": f"sat-{track.norad_id}",
        "name": name,
        "availability": f"{iso_utc(first)}/{iso_utc(last)}",
        "description": description,
        "position": {
            "epoch": iso_utc(start),
            "cartographicDegrees": coords,
            "interpolationAlgorithm": "LAGRANGE",
            "interpolationDegree": 5,
        },
        "point": {
            "pixelSize": 6,
            "color": {"rgba": _TRACK_RGBA},
            "outlineColor": {"rgba": [0, 0, 0, 255]},
            "outlineWidth": 1,
        },
        "path": {
            "leadTime": 0,
            "trailTime": TRAIL_S,
            "width": 1.5,
            "resolution": 60,
            "material": {"solidColor": {"color": {"rgba": [0, 229, 255, 160]}}},
        },
        "label": {
            "text": name,
            "font": "11px monospace",
            "fillColor": {"rgba": [220, 250, 255, 255]},
            "outlineColor": {"rgba": [0, 0, 0, 255]},
            "outlineWidth": 2,
            "style": "FILL_AND_OUTLINE",
            "horizontalOrigin": "LEFT",
            "pixelOffset": {"cartesian2": [8, 0]},
        },
    }


def event_key(event: Mapping[str, Any]) -> str:
    """Order-free key for one approach: '<lo>-<hi>-<YYYY-MM-DDTHH:MM>Z'.

    Ids sorted, TCA in UTC floored to the minute (the key task 1 gives live events).
    """
    a = int(event.get("primary_norad_id", 0))
    b = int(event.get("secondary_norad_id", 0))
    lo, hi = sorted((a, b))
    tca = _parse_time(event.get("tca"))
    stamp = tca.astimezone(UTC).strftime("%Y-%m-%dT%H:%M") + "Z" if tca else "unknown"
    return f"{lo}-{hi}-{stamp}"


def _event_packet(event: Mapping[str, Any]) -> dict[str, Any] | None:
    """A conjunction marker, or None when the event has no time or position."""
    tca = _parse_time(event.get("tca"))
    pos = event.get("primary_position")
    if tca is None or not isinstance(pos, Mapping):
        return None
    lat, lon, alt_km = _finite(pos.get("lat")), _finite(pos.get("lon")), _finite(pos.get("alt_km"))
    if lat is None or lon is None or alt_km is None:
        return None
    a_name = str(event.get("primary_name") or f"NORAD {event.get('primary_norad_id')}")
    b_name = str(event.get("secondary_name") or f"NORAD {event.get('secondary_norad_id')}")
    risk = str(event.get("risk") or "UNKNOWN")
    miss = _finite(event.get("miss_distance_km"))
    pc = _finite(event.get("pc"))
    miss_text = f"{miss:.3f}" if miss is not None else "?"
    pc_text = f"{pc:.2e}" if pc is not None else "n/a"
    if pc is None and event.get("co_orbiting"):
        # Docked or co-orbiting: no 2D Pc applies, and a 0 would read as safe.
        pc_text = f"n/a ({html.escape(str(event['co_orbiting']))})"
    window = timedelta(seconds=EVENT_WINDOW_S)
    return {
        "id": f"conj-{event_key(event)}",
        "name": f"{a_name} and {b_name}",
        "availability": f"{iso_utc(tca - window)}/{iso_utc(tca + window)}",
        "position": {"cartographicDegrees": [round(lon, 6), round(lat, 6),
                                             round(alt_km * 1000.0, 1)]},
        "point": {
            "color": {"rgba": hex_to_rgba(str(event.get("risk_color") or FALLBACK_HEX))},
            "pixelSize": 12,
            "outlineColor": {"rgba": [255, 255, 255, 255]},
            "outlineWidth": 1,
        },
        "description": f"{miss_text} km, {html.escape(risk)}, Pc {pc_text}",
    }


def build_czml(
    tracks: Sequence[CzmlTrack],
    start: datetime,
    end: datetime,
    events: Sequence[Mapping[str, Any]] = (),
    name: str = "Vantage export",
) -> list[dict[str, Any]]:
    """The CZML packet list: the document packet, one per track, one per event.

    Tracks with no samples are left out (Cesium cannot place them). ``events``
    are globe conjunction dicts (``primary_norad_id``, ``primary_name``,
    ``secondary_*``, ``tca``, ``risk``, ``risk_color``, ``miss_distance_km``,
    ``pc``, ``primary_position`` {lat, lon, alt_km}); one without a time or a
    position is left out.
    """
    packets: list[dict[str, Any]] = [_document_packet(name, start, end)]
    for track in tracks:
        if track.offsets_s:
            packets.append(_track_packet(track, start, end))
    for event in events:
        packet = _event_packet(event)
        if packet is not None:
            packets.append(packet)
    return packets


def export_filename(start: datetime) -> str:
    """'vantage-<YYYYMMDDTHHMMZ>.czml' for the export start."""
    if start.tzinfo is None:
        start = start.replace(tzinfo=UTC)
    return f"vantage-{start.astimezone(UTC):%Y%m%dT%H%M}Z.czml"
