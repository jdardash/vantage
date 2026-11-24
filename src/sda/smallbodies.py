"""Comets and asteroids for the sky view.

Two reads, both display only (nothing here feeds Pc or risk):

* ``comets(max_mag)``: every comet in the Minor Planet Center's daily element
  file (``CometEls.txt``, osculating elements perturbed to a current epoch) with
  a magnitude. The magnitude is COBS's current estimate where COBS has one
  (fitted to observers' reports) and otherwise the MPC's H and n predicted for
  today's geometry, which is often a magnitude or two off for a comet. Each
  comet carries its elements so the browser can place it for any clock time.
* ``lookup(name)``: one named comet or asteroid on request. JPL's Small-Body
  Database resolves the name (and answers "which one?" when several match);
  JPL Horizons gives a 24 hour geocentric ephemeris, hourly. Lookups are cached
  an hour and go to JPL one at a time; nothing here walks JPL's catalogue.

Positions between Horizons samples, and every comet position, come from two-body
motion on osculating elements: a universal-variable Kepler solve (valid for
elliptic, parabolic and hyperbolic orbits), J2000 ecliptic rotated to J2000
equatorial, light time iterated twice. The Earth comes from the JPL
"Approximate Positions of the Planets" Keplerian elements for the Earth-Moon
barycentre (Standish, valid 1800 to 2050), within about 5e-5 AU of DE441 in 2026.
Measured against Horizons (2026-11-24, tests/test_smallbodies.py): 2P, 161P and
C/2024 J3 from MPC elements of epoch 2026-11-23 land within 5 arcseconds, one
day and sixty days after the epoch; Ceres from SBDB elements five months old
within 10 arcseconds. Perturbations by the planets and a comet's own outgassing
grow that with distance from the epoch, so the card says "osculating elements,
approximate" and gives the epoch.

Caches: ``SDA_SMALLBODIES_DIR`` (default ``%LOCALAPPDATA%/sda/smallbodies``)
holds the last good CometEls.txt (refreshed every 12 hours) and COBS list (every
6 hours). A failed refresh keeps the last good copy and says how old it is.
``SDA_COBS=0`` leaves COBS out (its data is CC BY-NC-SA 4.0; see THIRD_PARTY.md).
"""

from __future__ import annotations

import contextlib
import json
import math
import os
import re
import threading
import time
from dataclasses import asdict, dataclass
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Any

import httpx

USER_AGENT = "vantage/0.3 (sky view comets and asteroids)"
COMETELS_URL = "https://www.minorplanetcenter.net/iau/MPCORB/CometEls.txt"
COBS_URL = "https://cobs.si/api/comet_list.api"
SBDB_URL = "https://ssd-api.jpl.nasa.gov/sbdb.api"
HORIZONS_URL = "https://ssd.jpl.nasa.gov/api/horizons.api"
DIR_ENV = "SDA_SMALLBODIES_DIR"
COBS_ENV = "SDA_COBS"

COMETELS_MAX_AGE_S = 12 * 3600
COBS_MAX_AGE_S = 6 * 3600
LOOKUP_TTL_S = 3600
LOOKUP_CACHE_MAX = 64
TIMEOUT_S = 30.0

ATTRIBUTION_COMETS = ("Elements: IAU Minor Planet Center (CometEls.txt). "
                      "Magnitudes: COBS Comet Observation Database (cobs.si), CC BY-NC-SA 4.0")
ATTRIBUTION_LOOKUP = "NASA/JPL Small-Body Database and Horizons (ssd.jpl.nasa.gov)"
APPROXIMATE = "osculating elements, approximate"

GAUSS_K = 0.01720209895                 # AU^1.5 / day
OBLIQUITY_J2000_DEG = 23.4392911         # IAU 1976 mean obliquity at J2000
C_AU_PER_DAY = 173.1446326846693         # speed of light
TT_MINUS_UTC_S = 69.184                  # 32.184 s + 37 leap seconds (since 2017)
JD_UNIX_EPOCH = 2440587.5
NAME_RE = re.compile(r"^[A-Za-z0-9 /()'.,+-]{1,60}$")


class UpstreamError(Exception):
    """A fetch that failed; status is the HTTP code when there was one."""

    def __init__(self, msg: str, status: int | None = None) -> None:
        super().__init__(msg)
        self.status = status


class NotFound(Exception):
    """The name matched nothing in JPL's Small-Body Database."""


# --------------------------------------------------------------------------
# Time
# --------------------------------------------------------------------------


def jd_from_datetime(dt: datetime) -> float:
    """Julian date (UTC scale) of an aware datetime."""
    return dt.timestamp() / 86400.0 + JD_UNIX_EPOCH


def jd_tt_from_datetime(dt: datetime) -> float:
    return jd_from_datetime(dt) + TT_MINUS_UTC_S / 86400.0


def jd_from_calendar(year: int, month: int, day: float) -> float:
    """Julian date of a Gregorian calendar date with a fractional day (Meeus 7.1)."""
    if month <= 2:
        year -= 1
        month += 12
    a = year // 100
    b = 2 - a + a // 4
    return (math.floor(365.25 * (year + 4716)) + math.floor(30.6001 * (month + 1))
            + day + b - 1524.5)


def calendar_from_jd(jd: float) -> datetime:
    """UTC-labelled datetime for a Julian date (the scale is the caller's)."""
    return datetime(1970, 1, 1, tzinfo=UTC) + timedelta(days=jd - JD_UNIX_EPOCH)


# --------------------------------------------------------------------------
# Elements and two-body motion
# --------------------------------------------------------------------------


@dataclass(frozen=True)
class Elements:
    """Heliocentric osculating elements, J2000 ecliptic, angles in degrees."""

    designation: str
    name: str
    q: float            # perihelion distance, AU
    e: float
    i: float
    node: float
    peri: float         # argument of perihelion
    tp_jd: float        # perihelion time, TT
    epoch_jd: float | None
    h: float | None     # MPC total absolute magnitude
    n: float | None     # MPC slope: m = H + 5 log delta + 2.5 n log r
    ref: str = ""
    orbit_type: str = ""


def _stumpff(z: float) -> tuple[float, float]:
    if z > 1e-6:
        s = math.sqrt(z)
        return (1.0 - math.cos(s)) / z, (s - math.sin(s)) / (s * s * s)
    if z < -1e-6:
        s = math.sqrt(-z)
        return (math.cosh(s) - 1.0) / -z, (math.sinh(s) - s) / (s * s * s)
    return 0.5 - z / 24.0 + z * z / 720.0, 1.0 / 6.0 - z / 120.0 + z * z / 5040.0


def _perifocal(q: float, e: float, dt: float) -> tuple[float, float]:
    """Position in the orbit plane (x to perihelion), dt days after perihelion.

    Universal-variable Kepler equation started at perihelion, where the radial
    velocity is zero: sqrt(mu) dt = e chi^3 S(alpha chi^2) + q chi, alpha = (1-e)/q.
    The left side grows monotonically with chi, so Newton steps kept inside a
    bisection bracket always converge.
    """
    alpha = (1.0 - e) / q
    sqmu = GAUSS_K
    if alpha > 0:
        period = 2.0 * math.pi / (sqmu * alpha ** 1.5)
        dt = math.fmod(dt, period)
        if dt > period / 2:
            dt -= period
        elif dt < -period / 2:
            dt += period
    target = sqmu * dt
    sign = 1.0 if target >= 0 else -1.0
    target = abs(target)
    lo, hi = 0.0, target / q if q > 0 else 1.0
    chi = hi if alpha <= 0 else min(hi, target / q)
    for _ in range(200):
        z = alpha * chi * chi
        c, s = _stumpff(z)
        f = e * chi ** 3 * s + q * chi - target
        if abs(f) < 1e-14 * max(1.0, target):
            break
        if f > 0:
            hi = chi
        else:
            lo = chi
        fp = e * chi * chi * c + q
        step = chi - f / fp
        chi = step if lo < step < hi else 0.5 * (lo + hi)
        if hi - lo < 1e-15:
            break
    chi *= sign
    z = alpha * chi * chi
    c, s = _stumpff(z)
    f_lag = 1.0 - chi * chi * c / q
    g_lag = dt - chi ** 3 * s / sqmu
    v0 = sqmu * math.sqrt((1.0 + e) / q)
    return f_lag * q, g_lag * v0


def _to_equatorial(xp: float, yp: float, el_i: float, el_node: float,
                   el_peri: float) -> tuple[float, float, float]:
    i, o, w = (math.radians(a) for a in (el_i, el_node, el_peri))
    co, so, cw, sw, ci, si = (math.cos(o), math.sin(o), math.cos(w), math.sin(w),
                              math.cos(i), math.sin(i))
    x = (co * cw - so * sw * ci) * xp + (-co * sw - so * cw * ci) * yp
    y = (so * cw + co * sw * ci) * xp + (-so * sw + co * cw * ci) * yp
    z = (sw * si) * xp + (cw * si) * yp
    eps = math.radians(OBLIQUITY_J2000_DEG)
    ce, se = math.cos(eps), math.sin(eps)
    return x, y * ce - z * se, y * se + z * ce


def heliocentric(el: Elements, jd_tt: float) -> tuple[float, float, float]:
    """Heliocentric J2000 equatorial position (AU) by two-body motion."""
    xp, yp = _perifocal(el.q, el.e, jd_tt - el.tp_jd)
    return _to_equatorial(xp, yp, el.i, el.node, el.peri)


# JPL "Keplerian Elements for Approximate Positions of the Major Planets"
# (E. M. Standish), table 1, 1800 AD to 2050 AD, Earth-Moon barycentre:
# value at J2000 and rate per Julian century.
_EMB = {
    "a": (1.00000261, 0.00000562),
    "e": (0.01671123, -0.00004392),
    "i": (-0.00001531, -0.01294668),
    "L": (100.46457166, 35999.37244981),
    "varpi": (102.93768193, 0.32327364),
    "node": (0.0, 0.0),
}


def earth_heliocentric(jd_tt: float) -> tuple[float, float, float]:
    """The Earth's heliocentric J2000 equatorial position (AU), to about 20 arcsec."""
    t = (jd_tt - 2451545.0) / 36525.0
    a, e, inc, mean_lon, varpi, node = (v0 + v1 * t for v0, v1 in (
        _EMB["a"], _EMB["e"], _EMB["i"], _EMB["L"], _EMB["varpi"], _EMB["node"]))
    m = math.radians((mean_lon - varpi + 180.0) % 360.0 - 180.0)
    ecc_anom = m + e * math.sin(m)
    for _ in range(10):
        ecc_anom -= (ecc_anom - e * math.sin(ecc_anom) - m) / (1.0 - e * math.cos(ecc_anom))
    xp = a * (math.cos(ecc_anom) - e)
    yp = a * math.sqrt(1.0 - e * e) * math.sin(ecc_anom)
    return _to_equatorial(xp, yp, inc, node, varpi - node)


def geocentric(el: Elements, jd_tt: float,
               earth: tuple[float, float, float] | None = None) -> dict[str, float]:
    """Astrometric geocentric RA/Dec (deg, J2000), distances (AU), light time applied."""
    ex, ey, ez = earth if earth is not None else earth_heliocentric(jd_tt)
    tau = 0.0
    hx = hy = hz = dx = dy = dz = 0.0
    for _ in range(3):
        hx, hy, hz = heliocentric(el, jd_tt - tau)
        dx, dy, dz = hx - ex, hy - ey, hz - ez
        tau = math.sqrt(dx * dx + dy * dy + dz * dz) / C_AU_PER_DAY
    delta = math.sqrt(dx * dx + dy * dy + dz * dz)
    r = math.sqrt(hx * hx + hy * hy + hz * hz)
    ra = math.degrees(math.atan2(dy, dx)) % 360.0
    dec = math.degrees(math.asin(max(-1.0, min(1.0, dz / delta))))
    return {"ra_deg": ra, "dec_deg": dec, "r_au": r, "delta_au": delta}


def predicted_mag(h: float | None, n: float | None, r: float, delta: float) -> float | None:
    """MPC comet total magnitude, m = H + 5 log10(delta) + 2.5 n log10(r)."""
    if h is None or not (r > 0 and delta > 0):
        return None
    slope = 4.0 if n is None else n
    return h + 5.0 * math.log10(delta) + 2.5 * slope * math.log10(r)


def separation_deg(ra1: float, dec1: float, ra2: float, dec2: float) -> float:
    a1, d1, a2, d2 = (math.radians(v) for v in (ra1, dec1, ra2, dec2))
    c = math.sin(d1) * math.sin(d2) + math.cos(d1) * math.cos(d2) * math.cos(a1 - a2)
    return math.degrees(math.acos(max(-1.0, min(1.0, c))))


# --------------------------------------------------------------------------
# Parsers
# --------------------------------------------------------------------------


def _f(text: Any) -> float | None:
    try:
        value = float(text)
    except (TypeError, ValueError):
        return None
    return value if math.isfinite(value) else None


_NUMBERED = re.compile(r"^(\d+[PDI](?:-[A-Z]+)?)/")


def comet_key(designation: str) -> str:
    """'161P/Hartley-IRAS' -> '161P'; 'C/2026 A2 (Bok)' -> 'C/2026 A2'."""
    text = designation.strip()
    m = _NUMBERED.match(text)
    if m:
        return m.group(1).upper()
    return text.split(" (")[0].strip().upper()


def parse_cometels(text: str) -> list[Elements]:
    """MPC CometEls.txt, the fixed-column format of iau/info/CometOrbitFormat.html.

    Columns (1-based): 15-18 perihelion year, 20-21 month, 23-29 day (TT),
    31-39 q, 42-49 e, 52-59 argument of perihelion, 62-69 node, 72-79 inclination
    (all J2000), 82-89 epoch YYYYMMDD, 92-95 H, 97-100 slope n, 103-158 designation
    and name, 160-168 reference. A line that does not parse is skipped.
    """
    out: list[Elements] = []
    for raw in text.splitlines():
        line = raw.rstrip("\n").ljust(168)
        try:
            year, month = int(line[14:18]), int(line[19:21])
            day = float(line[22:29])
        except ValueError:
            continue
        q, e = _f(line[30:39]), _f(line[41:49])
        peri, node, inc = _f(line[51:59]), _f(line[61:69]), _f(line[71:79])
        if q is None or e is None or peri is None or node is None or inc is None or q <= 0:
            continue
        epoch_text = line[81:89].strip()
        epoch = None
        if len(epoch_text) == 8 and epoch_text.isdigit():
            epoch = jd_from_calendar(int(epoch_text[:4]), int(epoch_text[4:6]),
                                     float(epoch_text[6:8]))
        name = line[102:158].strip()
        if not name:
            continue
        out.append(Elements(
            designation=comet_key(name), name=name, q=q, e=e, i=inc, node=node, peri=peri,
            tp_jd=jd_from_calendar(year, month, day), epoch_jd=epoch,
            h=_f(line[91:95]), n=_f(line[96:100]), ref=line[159:168].strip(),
            orbit_type=(line[4:5].strip() or name[:1]),
        ))
    return out


def parse_cobs(payload: Any) -> dict[str, dict[str, Any]]:
    """COBS comet_list.api: key -> {mag, fullname, perihelion}, only rows with a magnitude."""
    out: dict[str, dict[str, Any]] = {}
    objects = payload.get("objects") if isinstance(payload, dict) else None
    for obj in objects or []:
        if not isinstance(obj, dict):
            continue
        mag = _f(obj.get("current_mag"))
        name = str(obj.get("name") or "").strip()
        if mag is None or not name:
            continue
        # COBS writes a numbered comet as "161P", the MPC as "161P/Hartley-IRAS".
        key = comet_key(name + "/") if _NUMBERED.match(name + "/") else comet_key(name)
        out[key] = {
            "mag": mag, "fullname": str(obj.get("fullname") or name),
            "perihelion": obj.get("perihelion_date")}
    return out


_SOE, _EOE = "$$SOE", "$$EOE"


def parse_horizons(result: str) -> list[dict[str, Any]]:
    """Rows of a Horizons OBSERVER table made with CSV_FORMAT=YES and ANG_FORMAT=DEG.

    Columns are found by their header names, so the quantities can change:
    R.A._(ICRF) and DEC_(ICRF) (astrometric), APmag or T-mag, r, delta, S-O-T.
    """
    if _SOE not in result or _EOE not in result:
        return []
    head_part, rest = result.split(_SOE, 1)
    body = rest.split(_EOE, 1)[0]
    header_line = ""
    for line in reversed(head_part.splitlines()):
        if "Date__" in line:
            header_line = line
            break
    cols = [c.strip() for c in header_line.split(",")]

    def idx(*names: str) -> int | None:
        for n in names:
            if n in cols:
                return cols.index(n)
        return None

    i_ra, i_dec = idx("R.A._(ICRF)", "R.A.__(ICRF)"), idx("DEC_(ICRF)", "DEC__(ICRF)")
    i_mag = idx("APmag", "T-mag")
    i_r, i_delta, i_elong = idx("r"), idx("delta"), idx("S-O-T")
    if i_ra is None or i_dec is None:
        return []
    rows: list[dict[str, Any]] = []
    for line in body.strip().splitlines():
        parts = [p.strip() for p in line.split(",")]
        if len(parts) <= max(i_ra, i_dec):
            continue
        try:
            when = datetime.strptime(parts[0], "%Y-%b-%d %H:%M").replace(tzinfo=UTC)
        except ValueError:
            continue
        ra, dec = _f(parts[i_ra]), _f(parts[i_dec])
        if ra is None or dec is None:
            continue

        def at(i: int | None, cells: list[str] = parts) -> float | None:
            return _f(cells[i]) if i is not None and i < len(cells) else None

        rows.append({"t": when.isoformat().replace("+00:00", "Z"), "ra_deg": ra,
                     "dec_deg": dec, "mag": at(i_mag), "r_au": at(i_r),
                     "delta_au": at(i_delta), "elong_deg": at(i_elong)})
    return rows


def horizons_matches(result: str) -> list[str]:
    """When Horizons answers a list instead of a table, the names it offers."""
    names: list[str] = []
    for line in result.splitlines():
        m = re.match(r"^\s*(\d{5,})\s+(\S.*?)\s{2,}", line)
        if m:
            names.append(m.group(2).strip())
    return names[:10]


# --------------------------------------------------------------------------
# HTTP and caches
# --------------------------------------------------------------------------

_TRANSPORT: httpx.BaseTransport | None = None


def set_transport(transport: httpx.BaseTransport | None) -> None:
    """Route every upstream call through this transport (tests pass a MockTransport)."""
    global _TRANSPORT
    _TRANSPORT = transport
    reset()


def _get(url: str, params: dict[str, str] | None = None) -> httpx.Response:
    try:
        with httpx.Client(transport=_TRANSPORT, timeout=TIMEOUT_S, follow_redirects=True,
                          headers={"User-Agent": USER_AGENT}) as client:
            r = client.get(url, params=params)
    except httpx.HTTPError as exc:
        raise UpstreamError(type(exc).__name__) from exc
    if r.status_code not in (200, 300):
        raise UpstreamError(f"HTTP {r.status_code}", r.status_code)
    return r


def cache_dir() -> Path:
    configured = os.environ.get(DIR_ENV, "").strip()
    if configured:
        return Path(configured)
    local = os.environ.get("LOCALAPPDATA", "").strip()
    if local:
        return Path(local) / "sda" / "smallbodies"
    xdg = os.environ.get("XDG_CACHE_HOME", "").strip()
    return (Path(xdg) if xdg else Path.home() / ".cache") / "sda" / "smallbodies"


def _cobs_on() -> bool:
    return os.environ.get(COBS_ENV, "").strip().lower() not in {"0", "false", "no", "off"}


@dataclass
class _Cached:
    text: str = ""
    fetched: float = 0.0     # unix seconds
    error: str = ""


_lock = threading.Lock()
_jpl_lock = threading.Lock()
_files: dict[str, _Cached] = {}
_lookups: dict[str, tuple[float, dict[str, Any]]] = {}


def reset() -> None:
    """Forget everything held in memory (tests)."""
    with _lock:
        _files.clear()
        _lookups.clear()


def _cached_text(key: str, url: str, max_age_s: float) -> _Cached:
    """Memory, then disk, then the network; a failed refresh keeps the old copy."""
    now = time.time()
    with _lock:
        held = _files.get(key)
    if held is None:
        held = _Cached()
        path = cache_dir() / key
        with contextlib.suppress(OSError):
            held = _Cached(text=path.read_text(encoding="utf-8"), fetched=path.stat().st_mtime)
    if held.text and now - held.fetched < max_age_s:
        with _lock:
            _files[key] = held
        return held
    try:
        text = _get(url).text
        if not text.strip():
            raise UpstreamError("empty answer")
        held = _Cached(text=text, fetched=now)
        with contextlib.suppress(OSError):
            d = cache_dir()
            d.mkdir(parents=True, exist_ok=True)
            (d / key).write_text(text, encoding="utf-8")
    except UpstreamError as exc:
        held = _Cached(text=held.text, fetched=held.fetched, error=str(exc))
    with _lock:
        _files[key] = held
    return held


def _age_h(fetched: float) -> float | None:
    return round((time.time() - fetched) / 3600.0, 2) if fetched else None


# --------------------------------------------------------------------------
# The two reads
# --------------------------------------------------------------------------


def comets(max_mag: float = 12.0, now: datetime | None = None) -> dict[str, Any]:
    """Comets brighter than max_mag now, with elements for drawing. Raises UpstreamError
    when no element file has ever been fetched."""
    when = now or datetime.now(UTC)
    els_file = _cached_text("CometEls.txt", COMETELS_URL, COMETELS_MAX_AGE_S)
    if not els_file.text:
        raise UpstreamError("The Minor Planet Center's comet elements could not be fetched "
                            f"({els_file.error or 'no answer'}) and no earlier copy is saved.")
    elements = parse_cometels(els_file.text)
    cobs: dict[str, dict[str, Any]] = {}
    cobs_note = "COBS left out (SDA_COBS=0); magnitudes predicted from MPC H and n."
    cobs_file = _Cached()
    if _cobs_on():
        cobs_file = _cached_text("cobs_comet_list.json", COBS_URL, COBS_MAX_AGE_S)
        try:
            cobs = parse_cobs(json.loads(cobs_file.text)) if cobs_file.text else {}
        except ValueError:
            cobs = {}
        cobs_note = ("" if cobs else "COBS did not answer; magnitudes are predicted from "
                     "MPC H and n and can be off by a magnitude or two.")
    jd_tt = jd_tt_from_datetime(when)
    earth = earth_heliocentric(jd_tt)
    out: list[dict[str, Any]] = []
    for el in elements:
        try:
            pos = geocentric(el, jd_tt, earth)
        except (ValueError, ZeroDivisionError, OverflowError):
            continue
        seen = cobs.get(el.designation)
        if seen is not None:
            mag, source = seen["mag"], "COBS"
        else:
            mag, source = predicted_mag(el.h, el.n, pos["r_au"], pos["delta_au"]), "MPC H, n"
        if mag is None or mag > max_mag:
            continue
        item = asdict(el)
        out.append({
            "designation": el.designation, "name": el.name, "mag": round(mag, 1),
            "mag_source": source,
            "elements": {k: item[k] for k in ("q", "e", "i", "node", "peri", "tp_jd",
                                              "epoch_jd", "h", "n", "ref")},
            "now": {k: round(v, 5) for k, v in pos.items()},
            "perihelion": calendar_from_jd(el.tp_jd).date().isoformat(),
        })
    out.sort(key=lambda c: (c["mag"], c["designation"]))
    epochs = sorted({e.epoch_jd for e in elements if e.epoch_jd})
    epoch_text = calendar_from_jd(epochs[-1]).date().isoformat() if epochs else None
    return {
        "comets": out,
        "count": len(out),
        "max_mag": max_mag,
        "at": when.isoformat().replace("+00:00", "Z"),
        "elements_epoch": epoch_text,
        "method": f"two-body from {APPROXIMATE} (MPC epoch {epoch_text}); geocentric",
        "label": APPROXIMATE,
        "elements_age_hours": _age_h(els_file.fetched),
        "elements_stale": bool(els_file.error),
        "cobs_age_hours": _age_h(cobs_file.fetched),
        "note": " ".join(x for x in (
            f"Comet elements could not be refreshed ({els_file.error}); using a copy "
            f"{_age_h(els_file.fetched)} h old." if els_file.error else "", cobs_note) if x),
        "attribution": ATTRIBUTION_COMETS,
    }


def _sbdb_elements(orbit: dict[str, Any]) -> dict[str, float] | None:
    vals: dict[str, float] = {}
    for item in orbit.get("elements") or []:
        v = _f(item.get("value"))
        if v is not None:
            vals[str(item.get("name"))] = v
    need = ("q", "e", "i", "om", "w", "tp")
    if any(k not in vals for k in need):
        return None
    return {"q": vals["q"], "e": vals["e"], "i": vals["i"], "node": vals["om"],
            "peri": vals["w"], "tp_jd": vals["tp"], "epoch_jd": _f(orbit.get("epoch")) or 0.0}


def lookup(name: str, now: datetime | None = None) -> dict[str, Any]:
    """A named comet or asteroid: what it is, its orbit, and 24 h of Horizons positions.

    Returns {"status": "ambiguous", "matches": [...]} when the name fits several
    bodies. Raises ValueError for a malformed name, NotFound for no match and
    UpstreamError when JPL does not answer.
    """
    clean = " ".join((name or "").split())
    if not NAME_RE.match(clean):
        raise ValueError("Give a comet or asteroid name or designation, such as Ceres, "
                         "Apophis, 433 or 12P (letters, digits, spaces and / ( ) ' . - only).")
    when = (now or datetime.now(UTC)).replace(minute=0, second=0, microsecond=0)
    key = f"{clean.lower()}|{when.isoformat()}"
    with _lock:
        hit = _lookups.get(key)
    if hit is not None and time.time() - hit[0] < LOOKUP_TTL_S:
        return hit[1]
    with _jpl_lock:
        sb = _get(SBDB_URL, {"sstr": clean, "phys-par": "1", "full-prec": "1"}).json()
        if str(sb.get("code")) == "300":
            result: dict[str, Any] = {
                "status": "ambiguous", "query": clean,
                "matches": [{"name": str(m.get("name")), "designation": str(m.get("pdes"))}
                            for m in (sb.get("list") or [])[:12]],
                "attribution": ATTRIBUTION_LOOKUP}
            with _lock:
                _lookups[key] = (time.time(), result)
            return result
        obj = sb.get("object")
        if not isinstance(obj, dict):
            raise NotFound(f"JPL's Small-Body Database has nothing called {clean!r}.")
        kind = str(obj.get("kind") or "")
        is_comet = kind.startswith("c")
        des = str(obj.get("des") or clean)
        command = f"DES={des};CAP;NOFRAG;" if is_comet else f"DES={obj.get('spkid') or des};"
        start = when
        stop = when + timedelta(hours=24)
        hz = _get(HORIZONS_URL, {
            "format": "json", "COMMAND": f"'{command}'", "OBJ_DATA": "'NO'",
            "MAKE_EPHEM": "'YES'", "EPHEM_TYPE": "'OBSERVER'", "CENTER": "'500@399'",
            "START_TIME": f"'{start:%Y-%m-%d %H:%M}'", "STOP_TIME": f"'{stop:%Y-%m-%d %H:%M}'",
            "STEP_SIZE": "'1 h'", "QUANTITIES": "'1,9,19,20,23'", "ANG_FORMAT": "'DEG'",
            "CSV_FORMAT": "'YES'"}).json()
    text = str(hz.get("result") or "")
    rows = parse_horizons(text)
    if not rows:
        offered = horizons_matches(text)
        detail = str(hz.get("error") or "")
        label = str(obj.get("fullname") or clean)
        raise UpstreamError(f"JPL Horizons gave no positions for {label}"
                            + (f" ({detail})" if detail else "")
                            + (f"; it offered {', '.join(offered)}" if offered else "") + ".")
    phys = {str(p.get("name")): p.get("value") for p in (sb.get("phys_par") or [])
            if isinstance(p, dict)}
    orbit_class = obj.get("orbit_class") or {}
    result = {
        "status": "ok", "query": clean,
        "name": str(obj.get("fullname") or clean),
        "designation": des,
        "kind": "comet" if is_comet else "asteroid",
        "orbit_class": str(orbit_class.get("name") or ""),
        "neo": bool(obj.get("neo")), "pha": bool(obj.get("pha")),
        "h": _f(phys.get("H")), "diameter_km": _f(phys.get("diameter")),
        "elements": _sbdb_elements(sb.get("orbit") or {}),
        "ephemeris": rows,
        "ephemeris_note": "JPL Horizons, geocentric astrometric RA/Dec (ICRF), hourly for 24 h",
        "elements_note": f"JPL SBDB {APPROXIMATE}, used outside the 24 h window",
        "attribution": ATTRIBUTION_LOOKUP,
    }
    with _lock:
        if len(_lookups) >= LOOKUP_CACHE_MAX:
            _lookups.pop(next(iter(_lookups)))
        _lookups[key] = (time.time(), result)
    return result
