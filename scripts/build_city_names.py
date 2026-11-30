"""Build the two lists a misspelled search is checked against: big cities, and what is not a slip.

The geocoders behind the search box match what was typed: "pheonix" finds Pheonix
Park and no Phoenix, "cincinatti" finds three streets. ``sda.citynames`` compares a
query that found nothing good with the names of the world's large cities, and this
script makes that list from three GeoNames files (https://download.geonames.org/export/dump/,
CC BY 4.0):

- cities15000.zip: every populated place of 15,000 people or more;
- admin1CodesASCII.txt: the name of each state, province or region;
- countryInfo.txt: the name of each country;

one word list, the en_US Hunspell dictionary made from SCOWL (index.dic, version
2020.12.07, http://wordlist.sourceforge.net, fetched from the wooorm/dictionaries
mirror; its license travels with the output as english_words.LICENSE.txt), and
OurAirports' airports.csv (public domain, the file ``sda.infra`` already imports).

    python scripts/build_city_names.py                       # downloads the five
    python scripts/build_city_names.py --cities F --admin1 F --countries F --words F --airports F

It takes a few minutes: every name and word is run through the matcher once.

Two files come out, both under src/sda/data:

- city_names.tsv.gz: places of ``MIN_POPULATION`` people or more, as name, region,
  country, latitude, longitude and population, tab separated, most people first.
  These are the cities a misspelling is corrected to.
- spelled_as_meant.txt.gz: one entry a line, sorted, folded the way the matcher
  folds a query. Each is a country, capital, state, province, region, smaller place,
  continent, ocean, another language's name for a big city, a word of an airport's
  name or English dictionary word that the matcher would otherwise correct to a city:
  "Kenya" (not Konya), "Maine" (not Mainz), "Praha" (not Praia), "Haneda" (not Handa),
  "parks" (not Paris), "warning" (not Wanning).
  A query that is one of these is never corrected. A big city's other name that the
  matcher sends to that same city ("Tokio", "Cincinatti") is left out, so it still
  is. Only the entries the matcher would act on are kept, about one in fifty, so
  the file stays small; it has to be rebuilt when ``sda.citynames`` changes how it
  matches, and tests/test_citynames.py fails until it is.

The output is deterministic (fixed gzip header), so a rebuild from the same inputs
changes nothing.
"""

from __future__ import annotations

import argparse
import csv
import gzip
import io
import re
import sys
import urllib.request
import zipfile
from pathlib import Path

BASE = "https://download.geonames.org/export/dump/"
WORDS_URL = "https://raw.githubusercontent.com/wooorm/dictionaries/main/dictionaries/en/index.dic"
AIRPORTS_URL = "https://davidmegginson.github.io/ourairports-data/airports.csv"
AIRPORT_TYPES = ("large_airport", "medium_airport")
USER_AGENT = "vantage/0.3 (build_city_names.py)"
MIN_POPULATION = 100_000
DATA = Path(__file__).resolve().parents[1] / "src" / "sda" / "data"
OUT = DATA / "city_names.tsv.gz"
MEANT_OUT = DATA / "spelled_as_meant.txt.gz"
#: Names GeoNames' three files do not hold.
BY_HAND = (
    "Africa", "Antarctica", "Asia", "Europe", "North America", "South America", "Oceania",
    "Australasia", "Atlantic", "Pacific", "Arctic", "Antarctic", "Atlantic Ocean",
    "Pacific Ocean", "Indian Ocean", "Arctic Ocean", "Southern Ocean", "Mediterranean",
    "Caribbean",
)
_PLAIN_WORD = re.compile(r"[A-Za-z]+")
_NAME_BREAK = re.compile(r"[\s/(),.-]+")
_VOWELS = "aeiou"
MAX_BYTES = 40_000_000


def _read(path: str | None, name: str) -> bytes:
    if path:
        return Path(path).read_bytes()
    url = name if name.startswith("https://") else BASE + name
    req = urllib.request.Request(url, headers={"User-Agent": USER_AGENT})
    with urllib.request.urlopen(req, timeout=120) as resp:  # noqa: S310 - fixed https address
        return resp.read(MAX_BYTES)


def _cities_text(blob: bytes) -> str:
    if blob[:2] == b"PK":
        with zipfile.ZipFile(io.BytesIO(blob)) as packed:
            info = packed.getinfo("cities15000.txt")
            if info.file_size > MAX_BYTES:
                raise ValueError("cities15000.txt is larger than expected")
            blob = packed.read(info)
    return blob.decode("utf-8")


def regions(text: str) -> dict[str, str]:
    """"US.AZ" -> "Arizona"."""
    out = {}
    for line in text.splitlines():
        cols = line.split("\t")
        if len(cols) >= 2 and cols[0]:
            out[cols[0]] = cols[1].strip()
    return out


def countries(text: str) -> dict[str, str]:
    """"US" -> "United States"."""
    out = {}
    for line in text.splitlines():
        if line.startswith("#"):
            continue
        cols = line.split("\t")
        if len(cols) >= 5 and cols[0]:
            out[cols[0]] = cols[4].strip()
    return out


def capitals(text: str) -> list[str]:
    """The capital of each country in countryInfo.txt."""
    out = []
    for line in text.splitlines():
        if line.startswith("#"):
            continue
        cols = line.split("\t")
        if len(cols) >= 6 and cols[5].strip():
            out.append(cols[5].strip())
    return out


def known(cities: str, admin1: str, country_text: str) -> list[str]:
    """Names that are spelled as meant: countries, capitals, regions, smaller places."""
    names = set(countries(country_text).values()) | set(capitals(country_text))
    for line in admin1.splitlines():
        cols = line.split("\t")
        names.update(c.strip() for c in cols[1:3])        # name and its plain-letter form
    for line in cities.splitlines():
        cols = line.split("\t")
        if len(cols) < 15 or cols[6] != "P":
            continue
        try:
            people = int(cols[14] or 0)
        except ValueError:
            continue
        if people < MIN_POPULATION:
            names.update(c.strip() for c in cols[1:3])
    names.update(BY_HAND)
    return sorted(n for n in names if n and "\n" not in n and "\r" not in n)


def other_names(cities: str) -> dict[str, set[str]]:
    """What the big cities are also called: other name -> the cities it is a name of.

    GeoNames lists other languages' names (Praha, Lisboa, Warszawa) and, among them,
    common misspellings (Cincinatti, Bankok, San Fransisco).
    """
    out: dict[str, set[str]] = {}
    for line in cities.splitlines():
        cols = line.split("\t")
        if len(cols) < 15 or cols[6] != "P":
            continue
        try:
            people = int(cols[14] or 0)
        except ValueError:
            continue
        if people < MIN_POPULATION:
            continue
        for other in cols[3].split(","):
            if other.strip():
                out.setdefault(other.strip(), set()).add(cols[1].strip())
    return out


def airports(text: str) -> list[str]:
    """What the larger airports are called: each name whole and word by word, and its town.

    "Tokyo Haneda International Airport" is typed as "haneda"; "Singapore Changi Airport"
    as "changi". Small airfields are left out: there are 80,000 and they are named after
    places the other lists hold.
    """
    out: set[str] = set()
    for row in csv.DictReader(io.StringIO(text)):
        if row.get("type") not in AIRPORT_TYPES:
            continue
        name = (row.get("name") or "").strip()
        out.add(name)
        out.update(_NAME_BREAK.split(name))
        out.add((row.get("municipality") or "").strip())
    return sorted(n for n in out if n and "\n" not in n and "\r" not in n)


def short_and_long(names: list[str]) -> list[str]:
    """ "Saint Helena" as it is also typed, "St Helena", and the other way round."""
    out: set[str] = set()
    for name in names:
        first, _, rest = name.partition(" ")
        if not rest:
            continue
        if first.lower() == "saint":
            out.add("St " + rest)
        elif first.lower() in ("st", "st."):
            out.add("Saint " + rest)
    return sorted(out)


def _plural(word: str) -> str:
    if word.endswith("y") and len(word) > 1 and word[-2] not in _VOWELS:
        return word[:-1] + "ies"
    if word.endswith(("s", "x", "z", "ch", "sh")):
        return word + "es"
    return word + "s"


def _past(word: str) -> str:
    if word.endswith("e"):
        return word + "d"
    if word.endswith("y") and len(word) > 1 and word[-2] not in _VOWELS:
        return word[:-1] + "ied"
    return word + "ed"


def _doer(word: str) -> str:
    if word.endswith("e"):
        return word + "r"
    if word.endswith("y") and len(word) > 1 and word[-2] not in _VOWELS:
        return word[:-1] + "ier"
    return word + "er"


def english(dic: str) -> list[str]:
    """The words of a Hunspell .dic, names included, with their plain inflections.

    The flags read are S (plural), D (past), G (-ing), J (-ings), R (-er) and Z (-ers):
    the forms people type into a search. Entries with an apostrophe or a digit are skipped.
    """
    out: set[str] = set()
    for line in dic.splitlines()[1:]:                    # the first line is a count
        word, _, flags = line.strip().partition("/")
        if not _PLAIN_WORD.fullmatch(word):
            continue
        out.add(word)
        doing = (word[:-1] if word.endswith("e") else word) + "ing"
        if "S" in flags:
            out.add(_plural(word))
        if "D" in flags:
            out.add(_past(word))
        if "G" in flags:
            out.add(doing)
        if "J" in flags:
            out.add(doing + "s")
        if "R" in flags:
            out.add(_doer(word))
        if "Z" in flags:
            out.add(_doer(word) + "s")
    return sorted(out)


def meant(candidates: list[str], cities_file: Path,
          others: dict[str, set[str]] | None = None, also: list[str] | None = None) -> list[str]:
    """The folded candidates the matcher would correct to a city in *cities_file*.

    *others* (from ``other_names``) are candidates too, with one exception: a name
    the matcher corrects to the very city it is a name of is left out, so it stays
    corrected. "Praha" must not become Praia; "Cincinatti" should become Cincinnati.
    A name that is also a candidate in its own right (a word, a smaller place) is kept.

    *also* (airport names) are candidates with the same exception: "Milano" is in an
    airport's name and is Milan all the same.
    """
    src = str(Path(__file__).resolve().parents[1] / "src")
    if src not in sys.path:
        sys.path.insert(0, src)
    from sda import citynames

    before = citynames.DATA_PATH
    citynames.DATA_PATH = cities_file
    citynames.reset()
    try:
        folded = {citynames.fold(c) for c in candidates}
        owners: dict[str, set[str]] = {}
        for other, cities in (others or {}).items():
            owners.setdefault(citynames.fold(other), set()).update(
                citynames.fold(c) for c in cities)
        weak = {citynames.fold(c) for c in also or ()}
        kept = []
        for f in sorted((folded | weak | set(owners)) - {""}):
            city = citynames.nearest(f)
            if city is None:
                continue
            if f not in folded and citynames.fold(city.name) in owners.get(f, ()):
                continue
            kept.append(f)
        return kept
    finally:
        citynames.DATA_PATH = before
        citynames.reset()


def _write(out: Path, lines: list[str]) -> None:
    out.parent.mkdir(parents=True, exist_ok=True)
    body = ("\n".join(lines) + "\n").encode("utf-8")
    with open(out, "wb") as raw, gzip.GzipFile(filename="", fileobj=raw, mode="wb", mtime=0) as z:
        z.write(body)


def rows(cities: str, region_of: dict[str, str], country_of: dict[str, str]) -> list[str]:
    kept = []
    for line in cities.splitlines():
        cols = line.split("\t")
        if len(cols) < 15 or cols[6] != "P":
            continue
        try:
            people = int(cols[14] or 0)
            lat, lon = float(cols[4]), float(cols[5])
        except ValueError:
            continue
        name = cols[1].strip()
        if people < MIN_POPULATION or not name or "\t" in name:
            continue
        region = region_of.get(f"{cols[8]}.{cols[10]}", "")
        if region == name:
            region = ""                      # Tokyo, Tokyo; Hamburg, Hamburg
        kept.append((-people, name, region, country_of.get(cols[8], cols[8]), lat, lon))
    kept.sort()
    return [f"{name}\t{region}\t{country}\t{lat:.4f}\t{lon:.4f}\t{-neg}"
            for neg, name, region, country, lat, lon in kept]


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("--cities", help="cities15000.zip or cities15000.txt")
    ap.add_argument("--admin1", help="admin1CodesASCII.txt")
    ap.add_argument("--countries", help="countryInfo.txt")
    ap.add_argument("--out", default=str(OUT))
    ap.add_argument("--words", help="index.dic of the en_US Hunspell dictionary")
    ap.add_argument("--airports", help="airports.csv of OurAirports")
    ap.add_argument("--meant-out", default=str(MEANT_OUT))
    args = ap.parse_args(argv)
    cities = _cities_text(_read(args.cities, "cities15000.zip"))
    admin1 = _read(args.admin1, "admin1CodesASCII.txt").decode("utf-8")
    country_text = _read(args.countries, "countryInfo.txt").decode("utf-8")
    lines = rows(cities, regions(admin1), countries(country_text))
    names = known(cities, admin1, country_text)
    words = english(_read(args.words, WORDS_URL).decode("utf-8"))
    fields = airports(_read(args.airports, AIRPORTS_URL).decode("utf-8-sig"))
    if len(lines) < 3000 or len(names) < 10000 or len(words) < 30000 or len(fields) < 3000:
        print(f"only {len(lines)} cities, {len(names)} other names, {len(words)} words and "
              f"{len(fields)} airport names: the input looks wrong", file=sys.stderr)
        return 1
    out, meant_out = Path(args.out), Path(args.meant_out)
    _write(out, lines)
    others = other_names(cities)
    kept = meant(names + words + short_and_long(names), out, others,
                 also=fields + short_and_long(fields))
    _write(meant_out, kept)
    print(f"{len(lines)} cities of {MIN_POPULATION:,} people or more -> {out} "
          f"({out.stat().st_size:,} bytes)")
    print(f"{len(kept)} of {len(names)} names, {len(others)} other names of big cities, "
          f"{len(fields)} airport names and {len(words)} words are not slips -> "
          f"{meant_out} ({meant_out.stat().st_size:,} bytes)")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
