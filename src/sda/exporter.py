"""Export any track, or the layers in view, as CSV, KML, GeoJSON or GPX (task B13).

What Flightradar24 (CSV and KML, 10 to 60 downloads a day), AirNav Radar Business,
ARGOS ATLAS and Liveuamap Pro sell as "export", with no daily cap:

* one object's track: an aircraft or a ship from the local track archive
  (``sda.trackstore``, B2), or a satellite's ground path computed here with SGP4;
* every archived track inside a box over a time span (the playback window);
* the layers in view now: aircraft, vessels, earthquakes, fires, verified
  conflict events and control of settlements, and the UCDP history.

Every exported feature carries ``source`` and ``licence``. A source whose terms
forbid passing its data on is left out, and the file says so (``excluded``):

* OpenSky Network: its terms of use say the user "will not distribute, disclose,
  transfer" the data, so OpenSky positions never leave in an export. The track
  archive keeps the feed of every fix (``pos.src``) for this reason; a fix
  recorded before that column existed has no feed and is left out as well.
* DeepStateMap: its licence (deepstatemap.live/license-en.html) prohibits
  "proxying, or other methods of transferring the API to third parties".
* ACLED: its EULA forbids providing "direct access to any of the Licensed
  Content".

Person tracking stays out. An aircraft flagged PIA or LADD (``aviation.is_private``,
or held private by the archive) is never exported, and neither is one whose
privacy adsb.lol has not confirmed (the rule of ``watch.privacy_confirmed``); a
count line says how many were withheld. A fix the archive took from adsb.lol was
checked against adsb.lol's flags when it was written, so it counts as confirmed.

KML tracks are ``gx:Track`` with one ``when`` per ``gx:coord``, so Google Earth
plays them on its time slider. Coordinates are geodetic degrees, altitudes
metres, speeds knots, times UTC.
"""

from __future__ import annotations

import asyncio
import csv
import io
import json
import math
import os
import time
from collections.abc import Iterable, Mapping, Sequence
from dataclasses import dataclass, field
from datetime import UTC, datetime, timedelta
from typing import Any
from xml.sax.saxutils import escape, quoteattr

FORMATS = ("csv", "kml", "geojson", "gpx")
MEDIA_TYPES = {
    "csv": "text/csv; charset=utf-8",
    "kml": "application/vnd.google-earth.kml+xml",
    "geojson": "application/geo+json",
    "gpx": "application/gpx+xml",
}
LAYERS = ("aircraft", "vessels", "quakes", "fires", "conflict", "history")
TRACK_KINDS = ("ac", "ship", "sat")

CSV_COLUMNS = ("layer", "id", "name", "time_utc", "unix_t", "lat", "lon", "alt_m",
               "speed_kn", "heading_deg", "on_ground", "detail", "source", "licence", "url")

#: An aircraft record older than this is not "in view now" (watch.py uses the same).
AIRCRAFT_MAX_AGE_S = 300.0
#: Satellite paths: at most this long, sampled at most this finely.
SAT_MAX_S = 2 * 86400.0
SAT_DEFAULT_S = 3 * 3600.0
SAT_MAX_POINTS = 5000
#: Archive box exports read at most this many rows.
ARCHIVE_ROW_LIMIT = 200_000
#: UCDP history: the deadliest events in view.
HISTORY_LIMIT = 2000

KM_TO_M = 1000.0
MS_TO_KN = 1.0 / 0.514444


@dataclass(frozen=True)
class Source:
    name: str
    licence: str
    url: str = ""


ADSBLOL = Source("adsb.lol (crowdsourced ADS-B)",
                 "ODbL 1.0: credit adsb.lol; a database made from this data stays under ODbL",
                 "https://www.adsb.lol/docs/open-data/api/")
AIS = Source("AISStream (aisstream.io), the ships' own AIS broadcasts",
             "No published terms: aisstream.io has no terms page (checked 2026-11-23); "
             "credit AISStream")
USGS = Source("USGS Earthquake Hazards Program", "Public domain (USGS); credit USGS",
              "https://earthquake.usgs.gov/")
FIRMS = Source("NASA FIRMS active fires",
               "NASA open data, free to share with credit to NASA FIRMS",
               "https://firms.modaps.eosdis.nasa.gov/")
GEOCONFIRMED = Source("GeoConfirmed (geoconfirmed.org), volunteer geolocation",
                      "No written licence; GeoConfirmed calls its API free to use "
                      "(checked 2026-11-23). Each event links to its own sources",
                      "https://geoconfirmed.org/")
UCDP = Source("UCDP Georeferenced Event Dataset, Uppsala Conflict Data Program",
              "CC BY 4.0; cite Sundberg and Melander 2013 and Davies et al. 2025",
              "https://ucdp.uu.se/downloads/")
WIKI_LICENCE = ("CC BY-SA 4.0: credit Wikipedia contributors; a work made from these "
                "marks carries the same licence")
SAT = Source("Public element set propagated with SGP4 (WGS72) by Vantage",
             "Computed here; free to share. Element sets: CelesTrak or Space-Track, credited",
             "https://celestrak.org/")

EXCLUDED_OPENSKY = {
    "source": "OpenSky Network",
    "reason": "OpenSky Network's terms of use forbid distributing or transferring its "
              "data, so its aircraft positions are not in this file.",
}
EXCLUDED_DEEPSTATE = {
    "source": "DeepStateMap",
    "reason": "DeepStateMap's licence forbids passing its map data to third parties, so "
              "the Ukraine front line and areas are not in this file.",
}
EXCLUDED_ACLED = {
    "source": "ACLED",
    "reason": "ACLED's terms forbid giving others access to its events, so ACLED events "
              "are not in this file.",
}
EXCLUDED_UNRECORDED = {
    "source": "Track archive fixes with no recorded feed",
    "reason": "Fixes archived before Vantage kept the feed of each fix may be OpenSky's, "
              "so they are not in this file.",
}


@dataclass
class Feature:
    """One exported thing: a point, or a track when ``points`` is set."""

    layer: str
    id: str
    name: str
    source: str
    licence: str
    url: str = ""
    lat: float | None = None
    lon: float | None = None
    alt_m: float | None = None
    t: float | None = None
    points: list[dict[str, Any]] | None = None
    props: dict[str, Any] = field(default_factory=dict)
    absolute: bool = False  # altitudes above sea level (aircraft, satellites)


@dataclass
class Export:
    title: str
    features: list[Feature] = field(default_factory=list)
    notes: list[str] = field(default_factory=list)
    withheld: dict[str, int] = field(default_factory=dict)
    excluded: list[dict[str, str]] = field(default_factory=list)
    generated: float = field(default_factory=time.time)

    def exclude(self, item: Mapping[str, str]) -> None:
        if all(e["source"] != item["source"] for e in self.excluded):
            self.excluded.append(dict(item))

    def withhold(self, key: str, n: int = 1) -> None:
        if n > 0:
            self.withheld[key] = self.withheld.get(key, 0) + n

    @property
    def count(self) -> int:
        return len(self.features)


# ---------------------------------------------------------------------------
# Small helpers
# ---------------------------------------------------------------------------


def iso(t: float | None) -> str:
    if t is None or not math.isfinite(t):
        return ""
    return datetime.fromtimestamp(t, tz=UTC).strftime("%Y-%m-%dT%H:%M:%SZ")


def _num(value: object) -> float | None:
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        return None
    f = float(value)
    return f if math.isfinite(f) else None


def withheld_lines(withheld: Mapping[str, int]) -> list[str]:
    """The count lines, e.g. "2 aircraft withheld at their owners' request"."""
    out: list[str] = []
    n = int(withheld.get("private", 0))
    if n:
        out.append(f"{n} aircraft withheld at their owners' request")
    n = int(withheld.get("unconfirmed", 0))
    if n:
        verb = "it is" if n == 1 else "they are"
        out.append(f"{n} aircraft withheld because adsb.lol has not confirmed {verb} "
                   "not private")
    return out


def all_notes(exp: Export) -> list[str]:
    """Withheld counts, then excluded sources, then everything else, as sentences."""
    return [*withheld_lines(exp.withheld), *(e["reason"] for e in exp.excluded), *exp.notes]


def lon_ranges(west: float, east: float) -> list[tuple[float, float]]:
    """One or two longitude ranges; west greater than east crosses the antimeridian."""
    return [(west, 180.0), (-180.0, east)] if west > east else [(west, east)]


def in_box(lat: float, lon: float, box: Sequence[float]) -> bool:
    south, west, north, east = box
    if not south <= lat <= north:
        return False
    return any(lo <= lon <= hi for lo, hi in lon_ranges(west, east))


def _detail(props: Mapping[str, Any]) -> str:
    return "; ".join(f"{k}={v}" for k, v in props.items()
                     if v is not None and v != "" and not isinstance(v, (list, dict)))


def filename(stem: str, fmt: str) -> str:
    safe = "".join(c if c.isalnum() or c in "-_" else "-" for c in stem)[:80].strip("-")
    return f"vantage-{safe or 'export'}-{datetime.now(UTC).strftime('%Y%m%d-%H%M')}.{fmt}"


def _sorted_points(points: Iterable[Mapping[str, Any]]) -> list[dict[str, Any]]:
    """Fixes oldest first, one per second (a repeated time would stall gx:Track)."""
    out: list[dict[str, Any]] = []
    seen: set[int] = set()
    for p in sorted((dict(p) for p in points if _num(p.get("t")) is not None),
                    key=lambda p: float(p["t"])):
        sec = int(math.floor(float(p["t"])))
        lat, lon = _num(p.get("lat")), _num(p.get("lon"))
        if sec in seen or lat is None or lon is None:
            continue
        seen.add(sec)
        out.append(p)
    return out


# ---------------------------------------------------------------------------
# Writers
# ---------------------------------------------------------------------------


def to_csv(exp: Export) -> str:
    """Header first, one row per point or per track fix, then ``# `` note lines."""
    buf = io.StringIO()
    w = csv.writer(buf, lineterminator="\n")
    w.writerow(CSV_COLUMNS)
    for f in exp.features:
        detail = _detail(f.props)
        if f.points is not None:
            for p in f.points:
                w.writerow([f.layer, f.id, f.name, iso(p.get("t")), _fmt(p.get("t"), 0),
                            _fmt(p.get("lat"), 5), _fmt(p.get("lon"), 5),
                            _fmt(p.get("alt_m"), 0), _fmt(p.get("spd"), 1),
                            _fmt(p.get("hdg"), 0), _flag(p.get("ground")), detail,
                            f.source, f.licence, f.url])
        else:
            w.writerow([f.layer, f.id, f.name, iso(f.t), _fmt(f.t, 0), _fmt(f.lat, 5),
                        _fmt(f.lon, 5), _fmt(f.alt_m, 0), _fmt(f.props.get("speed_kn"), 1),
                        _fmt(f.props.get("heading_deg"), 0), "", detail, f.source, f.licence,
                        f.url])
    for line in all_notes(exp):
        buf.write("# " + line.replace("\n", " ") + "\n")
    return buf.getvalue()


def _fmt(value: object, places: int) -> str:
    v = _num(value)
    if v is None:
        return ""
    return str(int(round(v))) if places == 0 else f"{v:.{places}f}"


def _flag(value: object) -> str:
    return "" if value is None else ("1" if value else "0")


def _position(lon: float, lat: float, alt: float | None) -> list[float]:
    pos = [round(lon, 6), round(lat, 6)]
    if alt is not None:
        pos.append(round(alt, 1))
    return pos


def to_geojson(exp: Export) -> str:
    """An RFC 7946 FeatureCollection; tracks are LineStrings with ``coordTimes``."""
    feats: list[dict[str, Any]] = []
    for f in exp.features:
        props: dict[str, Any] = {"layer": f.layer, "id": f.id, "name": f.name,
                                 "source": f.source, "licence": f.licence, "url": f.url}
        props.update({k: v for k, v in f.props.items() if k not in props})
        geom: dict[str, Any] | None
        if f.points is not None:
            pts = f.points
            three_d = bool(pts) and all(_num(p.get("alt_m")) is not None for p in pts)
            coords = [_position(float(p["lon"]), float(p["lat"]),
                                _num(p.get("alt_m")) if three_d else None) for p in pts]
            props["coordTimes"] = [iso(p.get("t")) for p in pts]
            props["fixes"] = len(pts)
            if pts:
                props["start"], props["end"] = iso(pts[0].get("t")), iso(pts[-1].get("t"))
            if len(coords) >= 2:
                geom = {"type": "LineString", "coordinates": coords}
            elif coords:
                geom = {"type": "Point", "coordinates": coords[0]}
            else:
                geom = None
        else:
            if f.lat is None or f.lon is None:
                continue
            geom = {"type": "Point", "coordinates": _position(f.lon, f.lat, f.alt_m)}
            props["time"] = iso(f.t)
        feats.append({"type": "Feature", "id": f"{f.layer}:{f.id}", "geometry": geom,
                      "properties": props})
    body = {"type": "FeatureCollection", "name": exp.title, "generated": iso(exp.generated),
            "notes": all_notes(exp), "withheld": dict(exp.withheld),
            "excluded_sources": list(exp.excluded), "features": feats}
    return json.dumps(body, ensure_ascii=False, separators=(",", ":"))


def _x(value: object) -> str:
    return escape(str(value if value is not None else ""))


def _kml_data(f: Feature) -> str:
    rows = [("layer", f.layer), ("id", f.id), ("source", f.source), ("licence", f.licence),
            ("url", f.url)]
    rows += [(k, v) for k, v in f.props.items()
             if v is not None and v != "" and not isinstance(v, (list, dict))]
    return "<ExtendedData>" + "".join(
        f"<Data name={quoteattr(str(k))}><value>{_x(v)}</value></Data>" for k, v in rows
    ) + "</ExtendedData>"


def to_kml(exp: Export) -> str:
    """KML 2.2 with Google's gx extension; each track is a ``gx:Track``."""
    out = ['<?xml version="1.0" encoding="UTF-8"?>',
           '<kml xmlns="http://www.opengis.net/kml/2.2" '
           'xmlns:gx="http://www.google.com/kml/ext/2.2">',
           "<Document>", f"<name>{_x(exp.title)}</name>",
           f"<description>{_x(' '.join(all_notes(exp)))}</description>",
           '<Style id="track"><IconStyle><scale>0.8</scale></IconStyle>'
           "<LineStyle><color>ff00c8ff</color><width>3</width></LineStyle></Style>",
           '<Style id="point"><IconStyle><scale>0.7</scale></IconStyle></Style>']
    by_layer: dict[str, list[Feature]] = {}
    for f in exp.features:
        by_layer.setdefault(f.layer, []).append(f)
    for layer, feats in by_layer.items():
        out.append(f"<Folder><name>{_x(layer)}</name>")
        for f in feats:
            if f.points is not None:
                pts = f.points
                mode = "absolute" if f.absolute else "clampToGround"
                whens = "".join(f"<when>{iso(p.get('t'))}</when>" for p in pts)
                coords = "".join(
                    "<gx:coord>{} {} {}</gx:coord>".format(
                        round(float(p["lon"]), 6), round(float(p["lat"]), 6),
                        round(_num(p.get("alt_m")) or 0.0, 1)) for p in pts)
                out.append(f"<Placemark><name>{_x(f.name)}</name>"
                           f"<description>{_x(_detail(f.props))}</description>"
                           f"<styleUrl>#track</styleUrl>{_kml_data(f)}"
                           f"<gx:Track><altitudeMode>{mode}</altitudeMode>{whens}{coords}"
                           "</gx:Track></Placemark>")
            elif f.lat is not None and f.lon is not None:
                when = f"<TimeStamp><when>{iso(f.t)}</when></TimeStamp>" if f.t else ""
                alt = f",{round(f.alt_m, 1)}" if f.alt_m is not None and f.absolute else ""
                mode = "<altitudeMode>absolute</altitudeMode>" if alt else ""
                out.append(f"<Placemark><name>{_x(f.name)}</name>{when}"
                           f"<description>{_x(_detail(f.props))}</description>"
                           f"<styleUrl>#point</styleUrl>{_kml_data(f)}"
                           f"<Point>{mode}<coordinates>{round(f.lon, 6)},{round(f.lat, 6)}{alt}"
                           "</coordinates></Point></Placemark>")
        out.append("</Folder>")
    out += ["</Document>", "</kml>"]
    return "\n".join(out) + "\n"


def _gpx_ext(f: Feature) -> str:
    return (f"<extensions><sda:layer>{_x(f.layer)}</sda:layer>"
            f"<sda:licence>{_x(f.licence)}</sda:licence></extensions>")


def to_gpx(exp: Export) -> str:
    """GPX 1.1: points as ``wpt``, tracks as ``trk``; licence in a namespaced extension."""
    out = ['<?xml version="1.0" encoding="UTF-8"?>',
           '<gpx version="1.1" creator="Vantage" xmlns="http://www.topografix.com/GPX/1/1" '
           'xmlns:sda="urn:vantage:export:1">',
           f"<metadata><name>{_x(exp.title)}</name>"
           f"<desc>{_x(' '.join(all_notes(exp)))}</desc><time>{iso(exp.generated)}</time>"
           "</metadata>"]
    tracks: list[str] = []
    for f in exp.features:
        link = f'<link href={quoteattr(f.url)}/>' if f.url else ""
        if f.points is not None:
            pts = "".join(
                f'<trkpt lat="{round(float(p["lat"]), 6)}" lon="{round(float(p["lon"]), 6)}">'
                + (f"<ele>{round(float(p['alt_m']), 1)}</ele>"
                   if _num(p.get("alt_m")) is not None else "")
                + f"<time>{iso(p.get('t'))}</time></trkpt>" for p in f.points)
            tracks.append(f"<trk><name>{_x(f.name)}</name><desc>{_x(_detail(f.props))}</desc>"
                          f"<src>{_x(f.source)}</src>{link}{_gpx_ext(f)}"
                          f"<trkseg>{pts}</trkseg></trk>")
        elif f.lat is not None and f.lon is not None:
            ele = f"<ele>{round(f.alt_m, 1)}</ele>" if f.alt_m is not None else ""
            when = f"<time>{iso(f.t)}</time>" if f.t else ""
            out.append(f'<wpt lat="{round(f.lat, 6)}" lon="{round(f.lon, 6)}">{ele}{when}'
                       f"<name>{_x(f.name)}</name><desc>{_x(_detail(f.props))}</desc>"
                       f"<src>{_x(f.source)}</src>{link}{_gpx_ext(f)}</wpt>")
    out += tracks
    out.append("</gpx>")
    return "\n".join(out) + "\n"


WRITERS = {"csv": to_csv, "kml": to_kml, "geojson": to_geojson, "gpx": to_gpx}


def render(exp: Export, fmt: str) -> str:
    return WRITERS[fmt](exp)


# ---------------------------------------------------------------------------
# One track
# ---------------------------------------------------------------------------


def _aircraft_record(hex_id: str) -> dict[str, Any] | None:
    from sda import aviation

    rec = aviation.state().store.get(hex_id)
    return dict(rec) if isinstance(rec, Mapping) else None


def _is_private_aircraft(hex_id: str, rec: Mapping[str, Any] | None) -> bool:
    from sda import aviation, trackstore

    s = trackstore.store()
    if s is not None and s.is_private_hex(hex_id):
        return True
    return rec is not None and (rec.get("private") is True or aviation.is_private(rec))


def split_sources(points: Iterable[Mapping[str, Any]], exp: Export) -> list[dict[str, Any]]:
    """Keep the adsb.lol fixes of an archived aircraft track; note what was left out."""
    from sda import trackstore

    kept: list[dict[str, Any]] = []
    opensky = unknown = 0
    for p in points:
        src = p.get("src")
        if src == trackstore.SRC_ADSBLOL:
            kept.append({k: v for k, v in p.items() if k != "src"})
        elif src == trackstore.SRC_OPENSKY:
            opensky += 1
        else:
            unknown += 1
    if opensky:
        exp.exclude(EXCLUDED_OPENSKY)
        exp.notes.append(f"{opensky} OpenSky Network fixes left out.")
    if unknown:
        exp.exclude(EXCLUDED_UNRECORDED)
        exp.notes.append(f"{unknown} fixes with no recorded feed left out.")
    return kept


def aircraft_track(hex_id: str, start: float, end: float) -> Export:
    from sda import trackstore

    exp = Export(title=f"Aircraft {hex_id.upper()} track, {iso(start)} to {iso(end)}")
    rec = _aircraft_record(hex_id)
    if _is_private_aircraft(hex_id, rec):
        exp.withhold("private")
        return exp
    if not trackstore.enabled():
        exp.notes.append(trackstore.OFF_NOTE)
        return exp
    rows = trackstore.track("ac", hex_id, start, end, sources=True)
    pts = _sorted_points(split_sources(rows, exp))
    if not pts:
        if rows and rec is None:
            # Only OpenSky saw it: adsb.lol never confirmed its privacy flags either.
            exp.withhold("unconfirmed")
        elif not rows:
            exp.notes.append("No fixes archived for this aircraft in that time.")
        return exp
    callsign = str((rec or {}).get("callsign") or "").strip()
    exp.features.append(Feature(
        layer="aircraft track", id=hex_id, name=callsign or hex_id.upper(),
        source="Local track archive: " + ADSBLOL.name, licence=ADSBLOL.licence,
        url=f"https://globe.adsb.lol/?icao={hex_id}", points=pts, absolute=True,
        props={"icao24": hex_id, "callsign": callsign}))
    return exp


def ship_track(mmsi: str, start: float, end: float) -> Export:
    from sda import trackstore, vesselinfo
    from sda.routes import worldview

    exp = Export(title=f"Ship MMSI {mmsi} track, {iso(start)} to {iso(end)}")
    rows, where = vesselinfo.positions(mmsi, start, end)
    pts = _sorted_points({"t": r["t"], "lat": r["lat"], "lon": r["lon"], "alt_m": None,
                          "spd": r.get("sog_kn", r.get("spd")), "hdg": r.get("hdg"),
                          "ground": r.get("ground")} for r in rows)
    if where != "archive":
        exp.notes.append("From the 12 hours of AISStream positions held in memory, one every "
                         "5 minutes.")
        if not trackstore.enabled():
            exp.notes.append(trackstore.OFF_NOTE)
    if not pts:
        exp.notes.append("No positions held for this ship in that time.")
        return exp
    live = worldview._ais_vessels().get(mmsi) or {}
    name = str(live.get("name") or "").strip()
    exp.features.append(Feature(
        layer="ship track", id=mmsi, name=name or f"MMSI {mmsi}", source=AIS.name,
        licence=AIS.licence, url=f"https://www.itu.int/mmsapp/ShipStation/list?mmsi={mmsi}",
        points=pts, props={"mmsi": mmsi, "ship_name": name}))
    return exp


def satellite_track(norad: int, start: float, end: float) -> Export:
    from sda import passes, propagator, transits
    from sda.api import store

    exp = Export(title=f"Satellite {norad} ground path, {iso(start)} to {iso(end)}")
    tle = store.get(norad)
    if tle is None:
        exp.notes.append(f"Satellite {norad} is not in the loaded catalog.")
        return exp
    span = max(0.0, end - start)
    step = max(30.0, math.ceil(span / SAT_MAX_POINTS))
    start_dt = datetime.fromtimestamp(start, tz=UTC)
    pts: list[dict[str, Any]] = []
    for sv in propagator.propagate_window(tle, start_dt, span / 3600.0, step):
        ef = passes.eci_to_earth_fixed(sv.position_km, passes.gmst_rad(sv.epoch))
        lat, lon, h_km = transits.earth_fixed_to_geodetic(ef)
        speed = math.sqrt(sum(v * v for v in sv.velocity_km_s)) * KM_TO_M * MS_TO_KN
        pts.append({"t": sv.epoch.timestamp(), "lat": lat, "lon": lon,
                    "alt_m": h_km * KM_TO_M, "spd": speed, "hdg": None, "ground": False})
    label = store.source_of(norad) or "loaded catalog"
    exp.notes.append(f"Positions computed with SGP4 every {int(step)} s from the element set "
                     f"of {tle.epoch.strftime('%Y-%m-%d %H:%M')} UTC ({label}); accuracy "
                     "falls the further the time is from that epoch.")
    if not pts:
        exp.notes.append("SGP4 returned no positions for that time.")
        return exp
    exp.features.append(Feature(
        layer="satellite path", id=str(norad), name=tle.name, source=SAT.name,
        licence=SAT.licence, url=f"https://celestrak.org/satcat/table-satcat.php?CATNR={norad}",
        points=pts, absolute=True,
        props={"norad_id": norad, "element_epoch": tle.epoch.strftime("%Y-%m-%dT%H:%M:%SZ"),
               "element_source": label}))
    return exp


def track_export(kind: str, obj_id: str, start: float, end: float) -> Export:
    if kind == "ac":
        return aircraft_track(obj_id, start, end)
    if kind == "ship":
        return ship_track(obj_id, start, end)
    return satellite_track(int(obj_id), start, end)


# ---------------------------------------------------------------------------
# Every archived track in a box (the playback window)
# ---------------------------------------------------------------------------


def archive_export(kind: str, start: float, end: float, box: Sequence[float]) -> Export:
    from sda import trackstore

    what = "aircraft" if kind == "ac" else "ships"
    exp = Export(title=f"Archived {what} tracks, {iso(start)} to {iso(end)}")
    if not trackstore.enabled():
        exp.notes.append(trackstore.OFF_NOTE)
        return exp
    south, west, north, east = box
    rows = trackstore.rows_in_box(kind, start, end, south, west, north, east,
                                  limit=ARCHIVE_ROW_LIMIT, sources=True)
    if len(rows) >= ARCHIVE_ROW_LIMIT:
        exp.notes.append(f"Stopped at {ARCHIVE_ROW_LIMIT:,} fixes; export a smaller box or a "
                         "shorter time for the rest.")
    by_id: dict[str, list[dict[str, Any]]] = {}
    for r in rows:
        by_id.setdefault(str(r["id"]), []).append(r)
    opensky_only = 0
    for obj, pts_in in by_id.items():
        if kind == "ac":
            rec = _aircraft_record(obj)
            if _is_private_aircraft(obj, rec):
                exp.withhold("private")
                continue
            sub = Export(title="")
            pts = _sorted_points(split_sources(pts_in, sub))
            for e in sub.excluded:
                exp.exclude(e)
            if not pts:
                opensky_only += 1
                continue
            name = str((rec or {}).get("callsign") or "").strip() or obj.upper()
            exp.features.append(Feature(
                layer="aircraft track", id=obj, name=name,
                source="Local track archive: " + ADSBLOL.name, licence=ADSBLOL.licence,
                points=pts, absolute=True, props={"icao24": obj}))
        else:
            pts = _sorted_points(pts_in)
            exp.features.append(Feature(
                layer="ship track", id=obj, name=f"MMSI {obj}", source=AIS.name,
                licence=AIS.licence, points=pts, props={"mmsi": obj}))
    if opensky_only:
        exp.withhold("unconfirmed", opensky_only)
    if not by_id:
        exp.notes.append("Nothing archived in this box in that time.")
    return exp


# ---------------------------------------------------------------------------
# The layers in view now
# ---------------------------------------------------------------------------


def _aircraft_in_view(exp: Export, box: Sequence[float], now: float) -> None:
    from sda import aviation
    from sda.routes import worldview

    known: set[str] = set()
    for rec in list(aviation.state().store.values()):
        hex_id = str(rec.get("hex") or "").lower()
        known.add(hex_id)
        lat, lon = _num(rec.get("lat")), _num(rec.get("lon"))
        if lat is None or lon is None or not in_box(lat, lon, box):
            continue
        if now - float(rec.get("seen_at") or 0) > AIRCRAFT_MAX_AGE_S:
            continue
        if _is_private_aircraft(hex_id, rec):
            exp.withhold("private")
            continue
        callsign = str(rec.get("callsign") or "").strip()
        exp.features.append(Feature(
            layer="aircraft", id=hex_id, name=callsign or hex_id.upper(), source=ADSBLOL.name,
            licence=ADSBLOL.licence, url=f"https://globe.adsb.lol/?icao={hex_id}",
            lat=lat, lon=lon, alt_m=_num(rec.get("alt_m")), t=_num(rec.get("seen_at")),
            absolute=not rec.get("on_ground"),
            props={"icao24": hex_id, "callsign": callsign,
                   "registration": rec.get("registration") or "", "type": rec.get("type") or "",
                   "military": bool(rec.get("military")), "squawk": rec.get("squawk") or "",
                   "speed_kn": _num(rec.get("gs_kt")), "heading_deg": _num(rec.get("track")),
                   "on_ground": bool(rec.get("on_ground"))}))
    cache = worldview._FLIGHTS_CACHE
    if cache is None or time.monotonic() - cache[0] > AIRCRAFT_MAX_AGE_S:
        return
    fields = list(cache[1].get("fields") or worldview.FLIGHT_FIELDS)
    try:
        i_hex, i_lat, i_lon = fields.index("icao24"), fields.index("lat"), fields.index("lon")
    except ValueError:
        return
    left_out = 0
    for row in cache[1].get("rows") or []:
        hex_id = str(row[i_hex] or "").lower()
        lat, lon = _num(row[i_lat]), _num(row[i_lon])
        if hex_id in known or lat is None or lon is None or not in_box(lat, lon, box):
            continue
        left_out += 1
    if left_out:
        exp.exclude(EXCLUDED_OPENSKY)
        # Seen only by OpenSky, so adsb.lol has not confirmed their privacy flags either.
        exp.withhold("unconfirmed", left_out)


def _vessels_in_view(exp: Export, box: Sequence[float], now: float) -> None:
    from sda.routes import worldview

    if not (os.environ.get("AISSTREAM_API_KEY") or "").strip():
        exp.notes.append("Vessels: AISSTREAM_API_KEY is not set on the server, so there "
                         "are none to export.")
        return
    cutoff = now - worldview.AIS_STALE_S
    n = 0
    for v in list(worldview._ais_vessels().values()):
        lat, lon = _num(v.get("lat")), _num(v.get("lon"))
        if lat is None or lon is None or float(v.get("received") or 0) < cutoff:
            continue
        if not in_box(lat, lon, box):
            continue
        mmsi = str(v.get("mmsi") or "")
        name = str(v.get("name") or "").strip()
        n += 1
        exp.features.append(Feature(
            layer="vessels", id=mmsi, name=name or f"MMSI {mmsi}", source=AIS.name,
            licence=AIS.licence, lat=lat, lon=lon, t=_num(v.get("received")),
            props={"mmsi": mmsi, "ship_name": name, "speed_kn": _num(v.get("sog_kn")),
                   "heading_deg": _num(v.get("heading_deg")),
                   "course_deg": _num(v.get("cog_deg")), "nav_status": v.get("nav_status"),
                   "reported_utc": v.get("time_utc") or ""}))
    if not n:
        exp.notes.append("Vessels: none held in this view (the AIS layer fills while it is on).")


def _quake_time(text: object) -> float | None:
    try:
        return datetime.strptime(str(text), "%Y-%m-%d %H:%M UTC").replace(tzinfo=UTC).timestamp()
    except ValueError:
        return None


async def _quakes_in_view(exp: Export, box: Sequence[float]) -> None:
    from sda.routes import worldview

    data = await worldview.proxy_earthquakes()
    if data.get("error"):
        exp.notes.append(f"Earthquakes: {data['error']}.")
        return
    for q in data.get("earthquakes") or []:
        lat, lon = _num(q.get("lat")), _num(q.get("lon"))
        if lat is None or lon is None or not in_box(lat, lon, box):
            continue
        qid = str(q.get("id") or "")
        exp.features.append(Feature(
            layer="quakes", id=qid, name=str(q.get("title") or q.get("place") or qid),
            source=USGS.name, licence=USGS.licence,
            url=f"https://earthquake.usgs.gov/earthquakes/eventpage/{qid}" if qid else USGS.url,
            lat=lat, lon=lon, t=_quake_time(q.get("time")),
            props={"magnitude": _num(q.get("magnitude")), "depth_km": _num(q.get("depth_km")),
                   "place": q.get("place") or ""}))


def _fire_time(date: object, hhmm: object) -> float | None:
    try:
        text = f"{date} {str(hhmm).zfill(4)}"
        return datetime.strptime(text, "%Y-%m-%d %H%M").replace(tzinfo=UTC).timestamp()
    except ValueError:
        return None


async def _fires_in_view(exp: Export, box: Sequence[float]) -> None:
    from sda.routes import worldview

    south, west, north, east = box
    if west > east:
        south, west, north, east = -90.0, -180.0, 90.0, 180.0
    source = "VIIRS_SNPP_NRT"
    data = await worldview.proxy_fires(days=1, source=source, south=south, west=west,
                                       north=north, east=east)
    if data.get("error"):
        exp.notes.append(f"Fires: {data['error']}.")
        return
    for i, r in enumerate(data.get("fires") or []):
        lat, lon = _num(r.get("lat")), _num(r.get("lon"))
        if lat is None or lon is None or not in_box(lat, lon, box):
            continue
        exp.features.append(Feature(
            layer="fires", id=f"{r.get('acq_date')}-{r.get('acq_time')}-{i}",
            name=f"Fire {r.get('acq_date')} {r.get('acq_time')}", source=f"{FIRMS.name} "
            f"({source})", licence=FIRMS.licence, url=FIRMS.url, lat=lat, lon=lon,
            t=_fire_time(r.get("acq_date"), r.get("acq_time")),
            props={"frp_mw": _num(r.get("frp_mw")), "brightness_k": _num(r.get("brightness_k")),
                   "confidence": r.get("confidence"), "satellite": r.get("satellite"),
                   "daynight": r.get("daynight")}))


def _theatre_near(th: Any, box: Sequence[float]) -> bool:
    half_deg = float(th.view_km) / 2.0 / 111.0
    south, west, north, east = box
    if th.lat + half_deg < south or th.lat - half_deg > north:
        return False
    return any(th.lon + half_deg >= lo and th.lon - half_deg <= hi
               for lo, hi in lon_ranges(west, east))


async def _conflict_in_view(exp: Export, box: Sequence[float]) -> None:
    from sda import conflict as cf

    exp.exclude(EXCLUDED_DEEPSTATE)
    exp.exclude(EXCLUDED_ACLED)
    data = await cf.geoconfirmed_events()
    if data.get("error"):
        exp.notes.append(f"Verified events: {data['error']}.")
    for e in data.get("events") or []:
        lat, lon = _num(e.get("lat")), _num(e.get("lon"))
        if lat is None or lon is None or not in_box(lat, lon, box):
            continue
        day = str(e.get("date") or "")
        t = _quake_time(f"{day} 00:00 UTC") if day else None
        exp.features.append(Feature(
            layer="conflict events", id=str(e.get("id") or ""),
            name=str(e.get("title") or e.get("place") or "Verified event"),
            source=GEOCONFIRMED.name, licence=GEOCONFIRMED.licence,
            url=str(e.get("url") or GEOCONFIRMED.url), lat=lat, lon=lon, t=t,
            props={"date": day, "conflict": e.get("conflict_name") or e.get("conflict") or "",
                   "faction": e.get("faction") or "", "media": e.get("media") or "",
                   "place": e.get("place") or "",
                   "evidence": " ".join(e.get("sources") or [])}))
    for th in cf.THEATRES:
        if not _theatre_near(th, box):
            continue
        ctl = await cf.control_map(th.slug)
        if ctl.get("error"):
            exp.notes.append(f"Control of settlements, {th.name}: {ctl['error']}.")
            continue
        legend = ctl.get("legend") or []
        src = f"Wikipedia contributors, {th.module}, revision {ctl.get('revid', '')}"
        for i, mk in enumerate(ctl.get("marks") or []):
            lat, lon = _num(mk.get("lat")), _num(mk.get("lon"))
            if lat is None or lon is None or not in_box(lat, lon, box):
                continue
            parties = [str(legend[p].get("party")) for p in mk.get("p") or []
                       if isinstance(p, int) and 0 <= p < len(legend)]
            exp.features.append(Feature(
                layer="control of settlements", id=f"{th.slug}-{i}",
                name=str(mk.get("name") or "Settlement"), source=src, licence=WIKI_LICENCE,
                url=str(ctl.get("url") or ""), lat=lat, lon=lon,
                props={"theatre": th.name, "kind": mk.get("kind") or "",
                       "held_by": "; ".join(parties),
                       "revised": str(ctl.get("revised_at") or "")[:10]}))


def _history_in_view(exp: Export, box: Sequence[float]) -> None:
    from sda import conflict as cf

    store = cf.get_store()
    south, west, north, east = box
    rows: list[dict[str, Any]] = []
    for lo, hi in lon_ranges(west, east):
        got, _total = store.events(lo, south, hi, north, 1989, 2100, (), HISTORY_LIMIT)
        rows.extend(got)
    if not rows:
        summary = store.summary()
        if not summary.get("available"):
            exp.notes.append("Conflict history: " + str(summary.get("hint") or
                                                         "the UCDP store is not imported."))
        return
    rows.sort(key=lambda r: -(r.get("best") or 0))
    if len(rows) >= HISTORY_LIMIT:
        exp.notes.append(f"Conflict history: the {HISTORY_LIMIT:,} deadliest UCDP events in "
                         "view; zoom in for more.")
    for r in rows[:HISTORY_LIMIT]:
        lat, lon = _num(r.get("lat")), _num(r.get("lon"))
        if lat is None or lon is None:
            continue
        day = str(r.get("date") or "")[:10]
        exp.features.append(Feature(
            layer="conflict history", id=str(r.get("id")),
            name=f"{r.get('type_name') or 'Event'}, {r.get('place') or r.get('country') or ''}",
            source=UCDP.name, licence=UCDP.licence, url=str(r.get("url") or UCDP.url),
            lat=lat, lon=lon, t=_quake_time(f"{day} 00:00 UTC") if day else None,
            props={"date": day, "deaths_best": r.get("best"), "side_a": r.get("side_a") or "",
                   "side_b": r.get("side_b") or "", "country": r.get("country") or "",
                   "dataset": r.get("dataset") or ""}))


async def view_export(layers: Sequence[str], box: Sequence[float],
                      now: float | None = None) -> Export:
    """What is in the box now, for each named layer; a failed layer is a sentence."""
    now = time.time() if now is None else now
    exp = Export(title="Vantage layers in view, " + iso(now), generated=now)
    for layer in layers:
        try:
            if layer == "aircraft":
                _aircraft_in_view(exp, box, now)
            elif layer == "vessels":
                _vessels_in_view(exp, box, now)
            elif layer == "quakes":
                await _quakes_in_view(exp, box)
            elif layer == "fires":
                await _fires_in_view(exp, box)
            elif layer == "conflict":
                await _conflict_in_view(exp, box)
            elif layer == "history":
                await asyncio.to_thread(_history_in_view, exp, box)
        except Exception as exc:  # noqa: BLE001 - one layer never sinks the export
            exp.notes.append(f"{layer}: did not load ({exc.__class__.__name__}).")
    return exp


def default_window(kind: str, start: float | None, end: float | None,
                   now: float | None = None) -> tuple[float, float]:
    """Archive tracks: the last 24 hours. A satellite: the next three hours."""
    now = time.time() if now is None else now
    if kind == "sat":
        begin = now if start is None else start
        stop = begin + SAT_DEFAULT_S if end is None else end
        return begin, stop
    stop = now if end is None else end
    begin = stop - timedelta(hours=24).total_seconds() if start is None else start
    return begin, stop
