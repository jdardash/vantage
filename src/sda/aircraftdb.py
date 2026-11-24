"""Aircraft details for the globe's aircraft card: serial, age, country, photo.

What Flightradar24 Silver and Gold sell on the card (serial number, aircraft age,
country of registration, a photo), built from free sources:

* the OpenSky Network aircraft database: the newest complete monthly snapshot
  (``aircraft-database-complete-YYYY-MM.csv``) listed in OpenSky's public
  ``data-samples`` bucket, else the older daily ``aircraftDatabase.csv``. Its
  columns include registration, manufacturer, model, typecode, serial number,
  operator, owner and the build date. Crowdsourced, provided as is;
* the FAA releasable aircraft registry (``ReleasableAircraft.zip``, US public
  domain): serial and year of manufacture for every N-number, keyed by the
  Mode S hex. Where both sources know an aircraft the FAA wins;
* the country an ICAO 24-bit address was allocated to, from the allocation
  table in ICAO Annex 10 Volume III, Chapter 9 (facts typed in below);
* photos from planespotters.net (``/pub/photos/hex/{hex}``), shown with the
  photographer's credit and a link back, as the planespotters terms ask.
  planespotters refuses a User-Agent without a contact URL or email, so photos
  are only asked for when ``SDA_CONTACT_URL`` is set. Without it the card says
  so in one sentence. No contact address is ever made up here.

``python -m sda.aircraftdb import`` downloads both registries into
``SDA_AIRCRAFTDB_DIR`` (default ``%LOCALAPPDATA%/sda/aircraftdb``) and builds
``aircraft.sqlite`` keyed by lower-case hex. A download younger than 30 days is
reused, so the registries are fetched at most monthly.

Privacy. Person tracking stays out:

* owners that are people are never stored. Only names that
  ``aviation.public_operator`` would show (organisations) are kept, and an FAA
  registrant typed as an individual or co-owners is dropped whatever the name;
* an aircraft adsb.lol flags as PIA or LADD (``aviation.is_private``) gets no
  registration, serial, owner, operator or photo on the card, only the country
  of its address block: "Identity withheld";
* when no current adsb.lol record exists to check that flag, the identity
  fields and the photo are withheld too, and the card says why.
"""

from __future__ import annotations

import argparse
import csv
import io
import os
import re
import sqlite3
import sys
import threading
import time
import zipfile
from collections.abc import Iterable, Iterator, Mapping
from datetime import UTC, date, datetime
from pathlib import Path
from typing import Any
from urllib.parse import urlparse

import httpx

from sda import aviation

DIR_ENV = "SDA_AIRCRAFTDB_DIR"
CONTACT_ENV = "SDA_CONTACT_URL"
DB_NAME = "aircraft.sqlite"
OPENSKY_FILE = "opensky-aircraft.csv"
FAA_FILE = "faa-releasable.zip"

OPENSKY_BUCKET = "https://s3.opensky-network.org/data-samples"
OPENSKY_LIST_URL = OPENSKY_BUCKET + "?prefix=metadata/aircraft-database-complete&list-type=2"
OPENSKY_FALLBACK_URL = OPENSKY_BUCKET + "/metadata/aircraftDatabase.csv"
FAA_URL = "https://registry.faa.gov/database/ReleasableAircraft.zip"
PHOTO_URL = "https://api.planespotters.net/pub/photos/hex/{hex}"

OPENSKY_SOURCE = "OpenSky Network aircraft database (crowdsourced)"
FAA_SOURCE = "FAA releasable aircraft registry (US public domain)"
ICAO_SOURCE = "ICAO Annex 10 Vol III address allocations"
PHOTO_SOURCE = "planespotters.net"

USER_AGENT = "vantage/0.2 (worldview aircraft registry)"
#: A download younger than this is reused: the registries refresh at most monthly.
REFRESH_S = 30 * 86400.0
PHOTO_TTL_S = 24 * 3600.0
PHOTO_ERROR_TTL_S = 900.0
PHOTO_CACHE_MAX = 5000
TYPE_MEMO_MAX = 200_000

_HEX_RE = re.compile(r"^[0-9a-f]{6}$")
_COMPLETE_KEY_RE = re.compile(r"metadata/aircraft-database-complete-(\d{4})-(\d{2})\.csv")
_EMAIL_RE = re.compile(r"^[^@\s<>()]+@[^@\s<>()]+\.[A-Za-z]{2,}$")
_BUILT_RE = re.compile(r"^\s*(\d{4})(?:-(\d{1,2}))?(?:-(\d{1,2}))?")

#: FAA TYPE REGISTRANT codes for people: 1 individual, 4 co-owned.
_FAA_PERSON_TYPES = {"1", "4"}

PHOTO_NOTE_NO_CONTACT = (
    "No photo: planespotters.net only answers servers that name a contact URL or "
    "email, so set SDA_CONTACT_URL to one of yours to show photos."
)

# ---------------------------------------------------------------------------
# ICAO 24-bit address blocks (Annex 10 Vol III, Chapter 9, Table 9-1)
# ---------------------------------------------------------------------------

#: (first address, last address, state). Facts from the ICAO allocation table,
#: typed in; national blocks only (no sub-allocations inside a state's block).
ICAO_BLOCKS: tuple[tuple[int, int, str], ...] = (
    (0x004000, 0x0047FF, "Zimbabwe"),
    (0x006000, 0x006FFF, "Mozambique"),
    (0x008000, 0x00FFFF, "South Africa"),
    (0x010000, 0x017FFF, "Egypt"),
    (0x018000, 0x01FFFF, "Libya"),
    (0x020000, 0x027FFF, "Morocco"),
    (0x028000, 0x02FFFF, "Tunisia"),
    (0x030000, 0x0307FF, "Botswana"),
    (0x032000, 0x032FFF, "Burundi"),
    (0x034000, 0x034FFF, "Cameroon"),
    (0x035000, 0x0357FF, "Comoros"),
    (0x036000, 0x036FFF, "Congo"),
    (0x038000, 0x038FFF, "Cote d'Ivoire"),
    (0x03E000, 0x03EFFF, "Gabon"),
    (0x040000, 0x040FFF, "Ethiopia"),
    (0x042000, 0x042FFF, "Equatorial Guinea"),
    (0x044000, 0x044FFF, "Ghana"),
    (0x046000, 0x046FFF, "Guinea"),
    (0x048000, 0x0487FF, "Guinea-Bissau"),
    (0x04A000, 0x04A7FF, "Lesotho"),
    (0x04C000, 0x04CFFF, "Kenya"),
    (0x050000, 0x050FFF, "Liberia"),
    (0x054000, 0x054FFF, "Madagascar"),
    (0x058000, 0x058FFF, "Malawi"),
    (0x05A000, 0x05A7FF, "Maldives"),
    (0x05C000, 0x05CFFF, "Mali"),
    (0x05E000, 0x05E7FF, "Mauritania"),
    (0x060000, 0x0607FF, "Mauritius"),
    (0x062000, 0x062FFF, "Niger"),
    (0x064000, 0x064FFF, "Nigeria"),
    (0x068000, 0x068FFF, "Uganda"),
    (0x06A000, 0x06AFFF, "Qatar"),
    (0x06C000, 0x06CFFF, "Central African Republic"),
    (0x06E000, 0x06EFFF, "Rwanda"),
    (0x070000, 0x070FFF, "Senegal"),
    (0x074000, 0x0747FF, "Seychelles"),
    (0x076000, 0x0767FF, "Sierra Leone"),
    (0x078000, 0x078FFF, "Somalia"),
    (0x07A000, 0x07A7FF, "Eswatini"),
    (0x07C000, 0x07CFFF, "Sudan"),
    (0x080000, 0x080FFF, "Tanzania"),
    (0x084000, 0x084FFF, "Chad"),
    (0x088000, 0x088FFF, "Togo"),
    (0x08A000, 0x08AFFF, "Zambia"),
    (0x08C000, 0x08CFFF, "Democratic Republic of the Congo"),
    (0x090000, 0x090FFF, "Angola"),
    (0x094000, 0x0947FF, "Benin"),
    (0x096000, 0x0967FF, "Cabo Verde"),
    (0x098000, 0x0987FF, "Djibouti"),
    (0x09A000, 0x09AFFF, "Gambia"),
    (0x09C000, 0x09CFFF, "Burkina Faso"),
    (0x09E000, 0x09E7FF, "Sao Tome and Principe"),
    (0x0A0000, 0x0A7FFF, "Algeria"),
    (0x0A8000, 0x0A8FFF, "Bahamas"),
    (0x0AA000, 0x0AA7FF, "Barbados"),
    (0x0AB000, 0x0AB7FF, "Belize"),
    (0x0AC000, 0x0ADFFF, "Colombia"),
    (0x0AE000, 0x0AEFFF, "Costa Rica"),
    (0x0B0000, 0x0B0FFF, "Cuba"),
    (0x0B2000, 0x0B2FFF, "El Salvador"),
    (0x0B4000, 0x0B4FFF, "Guatemala"),
    (0x0B6000, 0x0B6FFF, "Guyana"),
    (0x0B8000, 0x0B8FFF, "Haiti"),
    (0x0BA000, 0x0BAFFF, "Honduras"),
    (0x0BC000, 0x0BC7FF, "Saint Vincent and the Grenadines"),
    (0x0BE000, 0x0BEFFF, "Jamaica"),
    (0x0C0000, 0x0C0FFF, "Nicaragua"),
    (0x0C2000, 0x0C2FFF, "Panama"),
    (0x0C4000, 0x0C4FFF, "Dominican Republic"),
    (0x0C6000, 0x0C6FFF, "Trinidad and Tobago"),
    (0x0C8000, 0x0C8FFF, "Suriname"),
    (0x0CA000, 0x0CA7FF, "Antigua and Barbuda"),
    (0x0CC000, 0x0CC7FF, "Grenada"),
    (0x0D0000, 0x0D7FFF, "Mexico"),
    (0x0D8000, 0x0DFFFF, "Venezuela"),
    (0x100000, 0x1FFFFF, "Russia"),
    (0x201000, 0x2017FF, "Namibia"),
    (0x202000, 0x2027FF, "Eritrea"),
    (0x300000, 0x33FFFF, "Italy"),
    (0x340000, 0x37FFFF, "Spain"),
    (0x380000, 0x3BFFFF, "France"),
    (0x3C0000, 0x3FFFFF, "Germany"),
    (0x400000, 0x43FFFF, "United Kingdom"),
    (0x440000, 0x447FFF, "Austria"),
    (0x448000, 0x44FFFF, "Belgium"),
    (0x450000, 0x457FFF, "Bulgaria"),
    (0x458000, 0x45FFFF, "Denmark"),
    (0x460000, 0x467FFF, "Finland"),
    (0x468000, 0x46FFFF, "Greece"),
    (0x470000, 0x477FFF, "Hungary"),
    (0x478000, 0x47FFFF, "Norway"),
    (0x480000, 0x487FFF, "Netherlands"),
    (0x488000, 0x48FFFF, "Poland"),
    (0x490000, 0x497FFF, "Portugal"),
    (0x498000, 0x49FFFF, "Czechia"),
    (0x4A0000, 0x4A7FFF, "Romania"),
    (0x4A8000, 0x4AFFFF, "Sweden"),
    (0x4B0000, 0x4B7FFF, "Switzerland"),
    (0x4B8000, 0x4BFFFF, "Turkey"),
    (0x4C0000, 0x4C7FFF, "Serbia"),
    (0x4C8000, 0x4C87FF, "Cyprus"),
    (0x4CA000, 0x4CAFFF, "Ireland"),
    (0x4CC000, 0x4CCFFF, "Iceland"),
    (0x4D0000, 0x4D07FF, "Luxembourg"),
    (0x4D2000, 0x4D27FF, "Malta"),
    (0x4D4000, 0x4D47FF, "Monaco"),
    (0x500000, 0x5007FF, "San Marino"),
    (0x501000, 0x5017FF, "Albania"),
    (0x501800, 0x501FFF, "Croatia"),
    (0x502800, 0x502FFF, "Latvia"),
    (0x503800, 0x503FFF, "Lithuania"),
    (0x504800, 0x504FFF, "Moldova"),
    (0x505800, 0x505FFF, "Slovakia"),
    (0x506800, 0x506FFF, "Slovenia"),
    (0x507800, 0x507FFF, "Uzbekistan"),
    (0x508000, 0x50FFFF, "Ukraine"),
    (0x510000, 0x5107FF, "Belarus"),
    (0x511000, 0x5117FF, "Estonia"),
    (0x512000, 0x5127FF, "North Macedonia"),
    (0x513000, 0x5137FF, "Bosnia and Herzegovina"),
    (0x514000, 0x5147FF, "Georgia"),
    (0x515000, 0x5157FF, "Tajikistan"),
    (0x516000, 0x5167FF, "Montenegro"),
    (0x600000, 0x6007FF, "Armenia"),
    (0x600800, 0x600FFF, "Azerbaijan"),
    (0x601000, 0x6017FF, "Kyrgyzstan"),
    (0x601800, 0x601FFF, "Turkmenistan"),
    (0x680000, 0x6807FF, "Bhutan"),
    (0x681000, 0x6817FF, "Micronesia"),
    (0x682000, 0x6827FF, "Mongolia"),
    (0x683000, 0x6837FF, "Kazakhstan"),
    (0x684000, 0x6847FF, "Palau"),
    (0x700000, 0x700FFF, "Afghanistan"),
    (0x702000, 0x702FFF, "Bangladesh"),
    (0x704000, 0x704FFF, "Myanmar"),
    (0x706000, 0x706FFF, "Kuwait"),
    (0x708000, 0x708FFF, "Laos"),
    (0x70A000, 0x70AFFF, "Nepal"),
    (0x70C000, 0x70C7FF, "Oman"),
    (0x70E000, 0x70EFFF, "Cambodia"),
    (0x710000, 0x717FFF, "Saudi Arabia"),
    (0x718000, 0x71FFFF, "South Korea"),
    (0x720000, 0x727FFF, "North Korea"),
    (0x728000, 0x72FFFF, "Iraq"),
    (0x730000, 0x737FFF, "Iran"),
    (0x738000, 0x73FFFF, "Israel"),
    (0x740000, 0x747FFF, "Jordan"),
    (0x748000, 0x74FFFF, "Lebanon"),
    (0x750000, 0x757FFF, "Malaysia"),
    (0x758000, 0x75FFFF, "Philippines"),
    (0x760000, 0x767FFF, "Pakistan"),
    (0x768000, 0x76FFFF, "Singapore"),
    (0x770000, 0x777FFF, "Sri Lanka"),
    (0x778000, 0x77FFFF, "Syria"),
    (0x780000, 0x7BFFFF, "China"),
    (0x7C0000, 0x7FFFFF, "Australia"),
    (0x800000, 0x83FFFF, "India"),
    (0x840000, 0x87FFFF, "Japan"),
    (0x880000, 0x887FFF, "Thailand"),
    (0x888000, 0x88FFFF, "Viet Nam"),
    (0x890000, 0x890FFF, "Yemen"),
    (0x894000, 0x894FFF, "Bahrain"),
    (0x895000, 0x8957FF, "Brunei"),
    (0x896000, 0x896FFF, "United Arab Emirates"),
    (0x897000, 0x8977FF, "Solomon Islands"),
    (0x898000, 0x898FFF, "Papua New Guinea"),
    (0x899000, 0x8997FF, "Taiwan"),
    (0x8A0000, 0x8A7FFF, "Indonesia"),
    (0x900000, 0x9007FF, "Marshall Islands"),
    (0x901000, 0x9017FF, "Cook Islands"),
    (0x902000, 0x9027FF, "Samoa"),
    (0xA00000, 0xAFFFFF, "United States"),
    (0xC00000, 0xC3FFFF, "Canada"),
    (0xC80000, 0xC87FFF, "New Zealand"),
    (0xC88000, 0xC88FFF, "Fiji"),
    (0xC8A000, 0xC8A7FF, "Nauru"),
    (0xC8C000, 0xC8C7FF, "Saint Lucia"),
    (0xC8D000, 0xC8D7FF, "Tonga"),
    (0xC8E000, 0xC8E7FF, "Kiribati"),
    (0xC90000, 0xC907FF, "Vanuatu"),
    (0xC91000, 0xC917FF, "Andorra"),
    (0xC92000, 0xC927FF, "Dominica"),
    (0xC93000, 0xC937FF, "Saint Kitts and Nevis"),
    (0xC94000, 0xC947FF, "South Sudan"),
    (0xC95000, 0xC957FF, "Timor-Leste"),
    (0xC97000, 0xC977FF, "Tuvalu"),
    (0xE00000, 0xE3FFFF, "Argentina"),
    (0xE40000, 0xE7FFFF, "Brazil"),
    (0xE80000, 0xE80FFF, "Chile"),
    (0xE84000, 0xE84FFF, "Ecuador"),
    (0xE88000, 0xE88FFF, "Paraguay"),
    (0xE8C000, 0xE8CFFF, "Peru"),
    (0xE90000, 0xE90FFF, "Uruguay"),
    (0xE94000, 0xE94FFF, "Bolivia"),
)


def normalize_hex(value: object) -> str | None:
    """Lower-case six-digit ICAO address, or None (``~`` non-ICAO ids included)."""
    if not isinstance(value, str):
        return None
    text = value.strip().lower()
    return text if _HEX_RE.match(text) else None


def icao_country(hex_id: object) -> str | None:
    """The state an ICAO 24-bit address block was allocated to, or None."""
    h = normalize_hex(hex_id)
    if h is None:
        return None
    n = int(h, 16)
    for lo, hi, name in ICAO_BLOCKS:
        if lo <= n <= hi:
            return name
    return None


# ---------------------------------------------------------------------------
# Field helpers
# ---------------------------------------------------------------------------


def _clean(value: object, limit: int = 80) -> str:
    if not isinstance(value, str):
        return ""
    text = " ".join(value.replace("\x00", " ").split())
    if text.lower() in ("unknow", "unknown", "none", "null", "n/a", "-"):
        return ""
    return text[:limit]


def parse_built(value: object) -> str:
    """'YYYY', 'YYYY-MM' or 'YYYY-MM-DD' from a registry build date, else ''."""
    if not isinstance(value, str):
        return ""
    m = _BUILT_RE.match(value)
    if not m:
        return ""
    year = int(m.group(1))
    if year < 1900 or year > 2100:
        return ""
    out = f"{year:04d}"
    if m.group(2):
        month = int(m.group(2))
        if 1 <= month <= 12:
            out += f"-{month:02d}"
            if m.group(3) and 1 <= int(m.group(3)) <= 31:
                out += f"-{int(m.group(3)):02d}"
    return out


def built_year(built: object) -> int | None:
    text = parse_built(built) if isinstance(built, str) else ""
    return int(text[:4]) if text else None


def age_years(built: object, today: date | None = None) -> int | None:
    """Whole years since the build date (the first of the month when only a month is known).

    A build date known only to the year counts from 1 January of that year.
    """
    text = parse_built(built) if isinstance(built, str) else ""
    if not text:
        return None
    parts = [int(p) for p in text.split("-")]
    year, month, day = parts[0], (parts[1] if len(parts) > 1 else 1), (
        parts[2] if len(parts) > 2 else 1)
    today = today or datetime.now(UTC).date()
    years = today.year - year - (1 if (today.month, today.day) < (month, day) else 0)
    return years if years >= 0 else None


def public_name(name: object) -> str:
    """An owner or operator name only when it names an organisation."""
    return aviation.public_operator(_clean(name), False)


# ---------------------------------------------------------------------------
# Parsing the two registries
# ---------------------------------------------------------------------------


def parse_opensky(lines: Iterable[str]) -> Iterator[dict[str, str]]:
    """Rows of an OpenSky aircraft database CSV, either dump format.

    The daily ``aircraftDatabase.csv`` quotes with double quotes and lower-case
    headers; the monthly complete snapshots quote with single quotes and use
    camelCase. Headers are compared lower-cased, so both read the same.
    """
    it = iter(lines)
    try:
        header_line = next(it)
    except StopIteration:
        return
    header_line = header_line.lstrip("\ufeff")
    quote = "'" if header_line.lstrip().startswith("'") else '"'

    def chain() -> Iterator[str]:
        yield header_line
        yield from it

    reader = csv.reader(chain(), quotechar=quote)
    header = [h.strip().strip("'\"").lower() for h in next(reader)]
    col = {name: i for i, name in enumerate(header)}

    def get(row: list[str], name: str) -> str:
        i = col.get(name)
        return row[i] if i is not None and i < len(row) else ""

    for row in reader:
        hex_id = normalize_hex(get(row, "icao24"))
        if hex_id is None:
            continue
        rec = {
            "hex": hex_id,
            "registration": _clean(get(row, "registration"), 16),
            "serial": _clean(get(row, "serialnumber"), 40),
            "built": parse_built(get(row, "built")) or parse_built(get(row, "firstflightdate")),
            "manufacturer": _clean(get(row, "manufacturername"), 60),
            "model": _clean(get(row, "model"), 60),
            "typecode": _clean(get(row, "typecode"), 8).upper(),
            "owner": public_name(get(row, "owner")),
            "operator": public_name(get(row, "operator")),
        }
        if any(rec[k] for k in ("registration", "serial", "built", "model", "typecode")):
            yield rec


def _faa_rows(text: Iterable[str]) -> Iterator[dict[str, str]]:
    it = iter(text)
    try:
        first = next(it)
    except StopIteration:
        return

    def chain() -> Iterator[str]:
        yield first.lstrip("\ufeff")
        yield from it

    reader = csv.reader(chain())
    header = [h.strip().upper() for h in next(reader)]
    for row in reader:
        yield {header[i]: (row[i].strip() if i < len(row) else "")
               for i in range(len(header)) if header[i]}


def parse_faa(master: Iterable[str], acftref: Iterable[str]) -> Iterator[dict[str, str]]:
    """Rows of the FAA MASTER file joined to ACFTREF for maker and model."""
    models: dict[str, tuple[str, str]] = {}
    for r in _faa_rows(acftref):
        code = r.get("CODE", "")
        if code:
            models[code] = (_clean(r.get("MFR"), 60), _clean(r.get("MODEL"), 60))
    for r in _faa_rows(master):
        hex_id = normalize_hex(r.get("MODE S CODE HEX", ""))
        nnum = _clean(r.get("N-NUMBER"), 6)
        if hex_id is None or not nnum:
            continue
        mfr, model = models.get(r.get("MFR MDL CODE", ""), ("", ""))
        person = r.get("TYPE REGISTRANT", "").strip() in _FAA_PERSON_TYPES
        yield {
            "hex": hex_id,
            "registration": "N" + nnum.upper(),
            "serial": _clean(r.get("SERIAL NUMBER"), 40),
            "built": parse_built(r.get("YEAR MFR", "")),
            "manufacturer": mfr,
            "model": model,
            "typecode": "",
            "owner": "" if person else public_name(r.get("NAME")),
            "operator": "",
        }


# ---------------------------------------------------------------------------
# The SQLite store
# ---------------------------------------------------------------------------


def db_dir() -> Path:
    """SDA_AIRCRAFTDB_DIR, else the user cache dir."""
    configured = os.environ.get(DIR_ENV, "").strip()
    if configured:
        return Path(configured)
    local = os.environ.get("LOCALAPPDATA", "").strip()
    if local:
        return Path(local) / "sda" / "aircraftdb"
    xdg = os.environ.get("XDG_CACHE_HOME", "").strip()
    base = Path(xdg) if xdg else Path.home() / ".cache"
    return base / "sda" / "aircraftdb"


def db_path() -> Path:
    return db_dir() / DB_NAME


_FIELDS = ("registration", "serial", "built", "manufacturer", "model", "typecode",
           "owner", "operator")

_SCHEMA = """
CREATE TABLE aircraft (
  hex TEXT PRIMARY KEY,
  registration TEXT, serial TEXT, built TEXT, manufacturer TEXT, model TEXT,
  typecode TEXT, owner TEXT, operator TEXT, source TEXT
) WITHOUT ROWID;
CREATE TABLE meta (key TEXT PRIMARY KEY, value TEXT);
"""


def build_db(
    out: Path,
    opensky: Iterable[Mapping[str, str]],
    faa: Iterable[Mapping[str, str]],
    meta: Mapping[str, str] | None = None,
) -> dict[str, int]:
    """Write *out* from the parsed rows. FAA fields win where both have a value.

    Built into a temporary file and moved over *out*, so a reader never sees a
    half-built table.
    """
    out.parent.mkdir(parents=True, exist_ok=True)
    tmp = out.with_suffix(".building")
    if tmp.exists():
        tmp.unlink()
    conn = sqlite3.connect(tmp)
    counts = {"opensky": 0, "faa": 0}
    try:
        conn.executescript(_SCHEMA)
        cols = ", ".join(("hex",) + _FIELDS + ("source",))
        marks = ", ".join("?" * (len(_FIELDS) + 2))
        batch: list[tuple[str, ...]] = []
        for r in opensky:
            batch.append((r["hex"],) + tuple(r.get(k, "") for k in _FIELDS) + ("opensky",))
            counts["opensky"] += 1
            if len(batch) >= 5000:
                conn.executemany(f"INSERT OR REPLACE INTO aircraft ({cols}) VALUES ({marks})",
                                 batch)
                batch.clear()
        if batch:
            conn.executemany(f"INSERT OR REPLACE INTO aircraft ({cols}) VALUES ({marks})", batch)
            batch.clear()
        updates = ", ".join(
            f"{k} = CASE WHEN excluded.{k} != '' THEN excluded.{k} ELSE aircraft.{k} END"
            for k in _FIELDS if k != "owner"
        )
        # The FAA owner replaces OpenSky's even when blank: a blank FAA owner is a
        # person whose name was dropped, and OpenSky's copy may carry the same name.
        upsert = (
            f"INSERT INTO aircraft ({cols}) VALUES ({marks}) ON CONFLICT(hex) DO UPDATE SET "
            f"{updates}, owner = excluded.owner, source = 'faa+opensky'"
        )
        for r in faa:
            batch.append((r["hex"],) + tuple(r.get(k, "") for k in _FIELDS) + ("faa",))
            counts["faa"] += 1
            if len(batch) >= 5000:
                conn.executemany(upsert, batch)
                batch.clear()
        if batch:
            conn.executemany(upsert, batch)
        info = dict(meta or {})
        info["built_at"] = datetime.now(UTC).isoformat(timespec="seconds")
        info["opensky_rows"] = str(counts["opensky"])
        info["faa_rows"] = str(counts["faa"])
        conn.executemany("INSERT OR REPLACE INTO meta (key, value) VALUES (?, ?)",
                         sorted(info.items()))
        conn.commit()
    finally:
        conn.close()
    os.replace(tmp, out)
    _TYPE_MEMO.clear()
    return counts


_LOCK = threading.Lock()
_TYPE_MEMO: dict[str, str] = {}


def _connect() -> sqlite3.Connection | None:
    path = db_path()
    if not path.is_file():
        return None
    try:
        return sqlite3.connect(f"file:{path.as_posix()}?mode=ro", uri=True)
    except sqlite3.Error:
        return None


def db_info() -> dict[str, Any]:
    conn = _connect()
    if conn is None:
        return {"loaded": False, "path": str(db_path())}
    try:
        meta = dict(conn.execute("SELECT key, value FROM meta").fetchall())
        rows = conn.execute("SELECT COUNT(*) FROM aircraft").fetchone()[0]
    except sqlite3.Error:
        return {"loaded": False, "path": str(db_path())}
    finally:
        conn.close()
    return {"loaded": True, "path": str(db_path()), "aircraft": rows,
            "built_at": meta.get("built_at"), "opensky_file": meta.get("opensky_file")}


def _row_dict(row: tuple[Any, ...], today: date | None) -> dict[str, Any]:
    rec = dict(zip(("hex",) + _FIELDS + ("source",), row, strict=True))
    built = rec.pop("built") or ""
    src = rec.pop("source") or ""
    sources = []
    if "faa" in src:
        sources.append(FAA_SOURCE)
    if "opensky" in src:
        sources.append(OPENSKY_SOURCE)
    return {
        "registration": rec["registration"] or "",
        "serial": rec["serial"] or "",
        "built": built,
        "built_year": built_year(built),
        "age_years": age_years(built, today),
        "manufacturer": rec["manufacturer"] or "",
        "model": rec["model"] or "",
        "typecode": rec["typecode"] or "",
        "owner": rec["owner"] or "",
        "operator": rec["operator"] or "",
        "source": "; ".join(sources),
    }


def lookup(
    hex_id: object, private: bool = False, today: date | None = None
) -> dict[str, Any] | None:
    """Registry facts for one address, or None when it is not in the store.

    Returns registration, serial, built_year, age_years, manufacturer, model,
    owner, operator and source (plus built and typecode). ``owner`` is blank
    for a private aircraft and for any registrant who is a person.
    """
    h = normalize_hex(hex_id)
    if h is None:
        return None
    conn = _connect()
    if conn is None:
        return None
    try:
        row = conn.execute(
            "SELECT hex, " + ", ".join(_FIELDS) + ", source FROM aircraft WHERE hex = ?", (h,)
        ).fetchone()
    except sqlite3.Error:
        row = None
    finally:
        conn.close()
    if row is None:
        return None
    rec = _row_dict(row, today)
    if private:
        rec["owner"] = ""
    return rec


def types_for(hexes: Iterable[str]) -> dict[str, str]:
    """ICAO type designators for many addresses at once ('' when unknown).

    Memoised per address, so the flights layer pays for each aircraft once.
    Empty when the store has not been imported.
    """
    wanted = {h for h in hexes if isinstance(h, str) and _HEX_RE.match(h)}
    with _LOCK:
        missing = [h for h in wanted if h not in _TYPE_MEMO]
    if missing:
        conn = _connect()
        if conn is None:
            return {}
        found: dict[str, str] = {}
        try:
            for i in range(0, len(missing), 500):
                chunk = missing[i:i + 500]
                marks = ",".join("?" * len(chunk))
                q = f"SELECT hex, typecode FROM aircraft WHERE hex IN ({marks})"
                for hx, tc in conn.execute(q, chunk):
                    found[hx] = tc or ""
        except sqlite3.Error:
            return {}
        finally:
            conn.close()
        with _LOCK:
            if len(_TYPE_MEMO) > TYPE_MEMO_MAX:
                _TYPE_MEMO.clear()
            for h in missing:
                _TYPE_MEMO[h] = found.get(h, "")
    with _LOCK:
        return {h: _TYPE_MEMO.get(h, "") for h in wanted}


# ---------------------------------------------------------------------------
# Photos (planespotters.net)
# ---------------------------------------------------------------------------


def contact_url() -> str | None:
    """SDA_CONTACT_URL when it is an http(s) URL or an email address, else None."""
    raw = os.environ.get(CONTACT_ENV, "").strip()
    if not raw or any(c.isspace() for c in raw) or len(raw) > 200:
        return None
    if _EMAIL_RE.match(raw):
        return raw
    parsed = urlparse(raw)
    if parsed.scheme in ("http", "https") and parsed.netloc:
        return raw
    return None


def _host_ok(url: object, hosts: tuple[str, ...]) -> bool:
    if not isinstance(url, str) or len(url) > 500:
        return False
    p = urlparse(url)
    host = (p.hostname or "").lower()
    return p.scheme == "https" and any(host == h or host.endswith("." + h) for h in hosts)


_IMAGE_HOSTS = ("plnspttrs.net", "planespotters.net")
_LINK_HOSTS = ("planespotters.net",)


def parse_photo(body: object) -> dict[str, Any] | None:
    """The first usable photo of a planespotters answer: {url, thumb, photographer, link}."""
    if not isinstance(body, dict):
        return None
    for p in body.get("photos") or []:
        if not isinstance(p, dict):
            continue
        thumb = (p.get("thumbnail") or {}).get("src") if isinstance(p.get("thumbnail"), dict) \
            else None
        large = (p.get("thumbnail_large") or {}).get("src") \
            if isinstance(p.get("thumbnail_large"), dict) else None
        link = p.get("link")
        if not _host_ok(link, _LINK_HOSTS):
            continue
        url = large if _host_ok(large, _IMAGE_HOSTS) else thumb
        if not _host_ok(url, _IMAGE_HOSTS):
            continue
        return {
            "url": url,
            "thumb": thumb if _host_ok(thumb, _IMAGE_HOSTS) else url,
            "photographer": _clean(p.get("photographer"), 80) or "unknown photographer",
            "link": link,
            "source": PHOTO_SOURCE,
        }
    return None


#: hex -> (monotonic expiry, photo, note).
_PHOTOS: dict[str, tuple[float, dict[str, Any] | None, str | None]] = {}


def reset_photos() -> None:
    _PHOTOS.clear()


async def _get_photo(hex_id: str, contact: str) -> tuple[int, Any]:
    headers = {"User-Agent": f"vantage/0.2 (+{contact})", "Accept": "application/json"}
    async with httpx.AsyncClient(timeout=8.0, headers=headers, follow_redirects=True) as client:
        resp = await client.get(PHOTO_URL.format(hex=hex_id))
        return resp.status_code, (resp.json() if resp.status_code == 200 else None)


async def photo(hex_id: str) -> tuple[dict[str, Any] | None, str | None]:
    """(photo, note). A photo is None with a note saying why when there is none."""
    contact = contact_url()
    if contact is None:
        return None, PHOTO_NOTE_NO_CONTACT
    hit = _PHOTOS.get(hex_id)
    if hit is not None and time.monotonic() < hit[0]:
        return hit[1], hit[2]
    try:
        status, body = await _get_photo(hex_id, contact)
    except Exception:
        status, body = 0, None
    if status == 200:
        found = parse_photo(body)
        result: tuple[dict[str, Any] | None, str | None] = (
            (found, None) if found else (None, "No photo of this aircraft on planespotters.net.")
        )
    elif status == 0:
        result = (None, "planespotters.net did not answer.")
    else:
        result = (None, f"planespotters.net answered {status}.")
    if len(_PHOTOS) > PHOTO_CACHE_MAX:
        _PHOTOS.clear()
    ttl = PHOTO_TTL_S if status == 200 else PHOTO_ERROR_TTL_S
    _PHOTOS[hex_id] = (time.monotonic() + ttl, result[0], result[1])
    return result


# ---------------------------------------------------------------------------
# The details answer behind GET /api/aircraft/{hex}/details
# ---------------------------------------------------------------------------

PRIVATE_NOTE = ("Identity withheld: the owner asked for privacy (FAA LADD or a PIA "
                "address), so registration, serial, owner and photo are not shown.")
UNKNOWN_NOTE = ("Registration, serial, owner and photo are withheld because adsb.lol has "
                "no current record of this aircraft to check its privacy flag against.")


async def privacy_of(hex_id: str) -> str:
    """'private', 'public' or 'unknown', from adsb.lol's flags for this address.

    Reads the aviation store first; only when it has no record is adsb.lol asked
    (one ``/v2/hex`` request through the shared daily budget, cached a minute).
    """
    rec = aviation.state().store.get(hex_id)
    if rec is None:
        await aviation.fetch_v2(f"/v2/hex/{hex_id}", "lookup")
        rec = aviation.state().store.get(hex_id)
    if rec is None:
        return "unknown"
    return "private" if rec.get("private") else "public"


async def details(hex_id: str, today: date | None = None) -> dict[str, Any]:
    """Lookup plus ``country`` and ``photo`` (or ``photo_note``), privacy applied."""
    privacy = await privacy_of(hex_id)
    country = icao_country(hex_id)
    info = db_info()
    out: dict[str, Any] = {
        "hex": hex_id,
        "country": country,
        "privacy": privacy,
        "registry_loaded": bool(info.get("loaded")),
        "found": False,
        "photo": None,
        "photo_note": None,
        "sources": [ICAO_SOURCE],
    }
    if privacy == "private":
        out["note"] = PRIVATE_NOTE
        out["photo_note"] = "Identity withheld."
        return out
    rec = lookup(hex_id, private=False, today=today)
    if rec is not None:
        out["found"] = True
        out.update(rec)
        if rec["source"]:
            out["sources"].append(rec["source"])
    elif not info.get("loaded"):
        out["registry_note"] = ("The aircraft registry is not imported on this server "
                                "(python -m sda.aircraftdb import).")
    if privacy == "unknown":
        for k in ("registration", "serial", "owner", "operator"):
            if k in out:
                out[k] = ""
        out["note"] = UNKNOWN_NOTE
        out["photo_note"] = "Photo withheld until the privacy flag can be checked."
        return out
    pic, note = await photo(hex_id)
    out["photo"] = pic
    out["photo_note"] = note
    if pic is not None:
        out["sources"].append(f"Photo: {pic['photographer']} via {PHOTO_SOURCE}")
    return out


# ---------------------------------------------------------------------------
# Download and import
# ---------------------------------------------------------------------------


def latest_opensky_url(listing_xml: str) -> str:
    """The newest complete monthly snapshot in a bucket listing, else the daily dump."""
    best: tuple[int, int] | None = None
    for m in _COMPLETE_KEY_RE.finditer(listing_xml or ""):
        ym = (int(m.group(1)), int(m.group(2)))
        if best is None or ym > best:
            best = ym
    if best is None:
        return OPENSKY_FALLBACK_URL
    return f"{OPENSKY_BUCKET}/metadata/aircraft-database-complete-{best[0]:04d}-{best[1]:02d}.csv"


def _fresh(path: Path, max_age_s: float = REFRESH_S) -> bool:
    return path.is_file() and path.stat().st_size > 0 and (
        time.time() - path.stat().st_mtime) < max_age_s


def _download(url: str, dest: Path) -> None:
    tmp = dest.with_suffix(dest.suffix + ".part")
    with httpx.stream("GET", url, timeout=120.0, follow_redirects=True,
                      headers={"User-Agent": USER_AGENT}) as resp:
        resp.raise_for_status()
        with open(tmp, "wb") as fh:
            for chunk in resp.iter_bytes(1 << 20):
                fh.write(chunk)
    os.replace(tmp, dest)


def _open_text(path: Path) -> io.TextIOWrapper:
    return open(path, encoding="utf-8", errors="replace", newline="")


def import_all(force: bool = False, opensky_file: Path | None = None,
               faa_file: Path | None = None, out: Path | None = None) -> dict[str, Any]:
    """Download (unless fresh) and build the store. Returns counts and paths."""
    d = db_dir()
    d.mkdir(parents=True, exist_ok=True)
    meta: dict[str, str] = {}
    if opensky_file is None:
        opensky_file = d / OPENSKY_FILE
        if force or not _fresh(opensky_file):
            listing = httpx.get(OPENSKY_LIST_URL, timeout=30.0,
                                headers={"User-Agent": USER_AGENT}).text
            url = latest_opensky_url(listing)
            print(f"downloading {url}", file=sys.stderr)
            _download(url, opensky_file)
            meta["opensky_file"] = url.rsplit("/", 1)[-1]
    if faa_file is None:
        faa_file = d / FAA_FILE
        if force or not _fresh(faa_file):
            print(f"downloading {FAA_URL}", file=sys.stderr)
            _download(FAA_URL, faa_file)
    out = out or db_path()
    with zipfile.ZipFile(faa_file) as z, _open_text(opensky_file) as os_fh:
        names = {n.upper(): n for n in z.namelist()}
        with z.open(names["MASTER.TXT"]) as mf, z.open(names["ACFTREF.TXT"]) as af:
            master = io.TextIOWrapper(mf, encoding="utf-8", errors="replace", newline="")
            acftref = io.TextIOWrapper(af, encoding="utf-8", errors="replace", newline="")
            counts = build_db(out, parse_opensky(os_fh), parse_faa(master, acftref), meta)
    return {"path": str(out), **counts}


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(prog="python -m sda.aircraftdb",
                                     description="Aircraft registry store for the aircraft card.")
    sub = parser.add_subparsers(dest="cmd", required=True)
    imp = sub.add_parser("import", help="download the registries and build aircraft.sqlite")
    imp.add_argument("--force", action="store_true", help="download even when fresh")
    imp.add_argument("--opensky", type=Path, help="use this OpenSky CSV instead of downloading")
    imp.add_argument("--faa", type=Path, help="use this FAA zip instead of downloading")
    sub.add_parser("status", help="show what is imported")
    args = parser.parse_args(argv)
    if args.cmd == "import":
        started = time.monotonic()
        res = import_all(args.force, args.opensky, args.faa)
        print(f"built {res['path']}: {res['opensky']} OpenSky rows, {res['faa']} FAA rows, "
              f"{time.monotonic() - started:.0f} s")
        return 0
    info = db_info()
    if not info["loaded"]:
        print(f"not imported ({info['path']}); run python -m sda.aircraftdb import")
        return 1
    print(f"{info['aircraft']} aircraft, built {info['built_at']}, {info['path']}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
