"""The city that was meant, for a place name spelled wrong.

The geocoders behind the search box match what was typed. "pheonix" finds
Pheonix Park in Korea and no Phoenix, "cincinatti" three streets in South
America, "barcelna" nothing at all (measured 2026-11-30 against Nominatim and
Photon: of twelve misspelled big cities, Nominatim led with the city once and
Photon four times). ``closest`` compares the typed text with the names of the
6,287 places of 100,000 people or more in ``data/city_names.tsv.gz`` (GeoNames,
CC BY 4.0, built by ``scripts/build_city_names.py``) and returns the one it
most likely stands for, or None.

A second list, ``data/spelled_as_meant.txt.gz`` (same script), holds what is one
slip from a city and still no slip: countries, capitals, states, regions, places of
15,000 to 100,000 people, other languages' names for the big cities, the words of the
larger airports' names (OurAirports) and of an English dictionary (SCOWL). Without it
"Kenya" becomes Konya, "Maine" Mainz, "Tonga" Tanga, "Haneda" Handa, "parks" Paris
and "warning" Wanning.
The script keeps only the entries ``nearest`` would act on, so the list must be
rebuilt when the rules below change.

It is deliberately hard to trigger, since a wrong "did you mean" is worse than
none:

- the typed text is at least ``MIN_LENGTH`` letters and is not itself the name,
  or the start of the name, of a city in the list, nor a name in the second list;
- the first letter matches (misspellings rarely miss it);
- one slip (a letter wrong, missing, extra, or two swapped) up to
  ``ONE_SLIP_MAX`` letters, two slips beyond;
- of several names equally near, the city with the most people.

The caller decides whether to show it: the search routes leave it out when
anything matched what was typed exactly, when a satellite, camera or other
non-place row starts with it, and when the geocoder already found the city.

Positions are geodetic degrees (WGS84) for display.
"""

from __future__ import annotations

import gzip
import re
import unicodedata
from dataclasses import dataclass
from functools import lru_cache
from pathlib import Path

DATA_PATH = Path(__file__).resolve().parent / "data" / "city_names.tsv.gz"
MEANT_PATH = Path(__file__).resolve().parent / "data" / "spelled_as_meant.txt.gz"
ATTRIBUTION = "City names: GeoNames (CC BY 4.0)"
MIN_LENGTH = 5
MAX_LENGTH = 40
ONE_SLIP_MAX = 7

_NON_WORD = re.compile(r"[\W_]+", re.UNICODE)
#: Words GeoNames adds that nobody types: "New York City", "Mexico City" stay findable
#: by the whole name and by the name without the word.
_TAIL_WORDS = (" city",)
#: Marks inside a name that are left out as often as typed. "taian" is Tai'an spelled as
#: meant and no slip for Tainan; the joined form is known as a name and is not a target
#: for corrections, or "mouse" would be one letter from Mu-se and "began" from Bei'an.
_JOINS = ("'", "\u2019", "-")


@dataclass(frozen=True)
class City:
    name: str
    region: str
    country: str
    lat: float
    lon: float
    population: int

    @property
    def full_name(self) -> str:
        return ", ".join(part for part in (self.name, self.region, self.country) if part)


def fold(text: str) -> str:
    """Lower case, accents dropped, every run of punctuation one space."""
    decomposed = unicodedata.normalize("NFKD", text)
    plain = "".join(ch for ch in decomposed if not unicodedata.combining(ch))
    return _NON_WORD.sub(" ", plain.lower()).strip()


def parse(text: str) -> list[City]:
    """Rows of name, region, country, lat, lon, population; a bad row is skipped."""
    out = []
    for line in text.splitlines():
        cols = line.split("\t")
        if len(cols) != 6 or not cols[0]:
            continue
        try:
            out.append(City(cols[0], cols[1], cols[2], float(cols[3]), float(cols[4]),
                            int(cols[5])))
        except ValueError:
            continue
    return out


@lru_cache(maxsize=1)
def _index() -> tuple[dict[str, list[tuple[str, City]]], frozenset[str]]:
    """(folded names by first letter, most people first; every folded name, joined too)."""
    try:
        with gzip.open(DATA_PATH, "rt", encoding="utf-8") as fh:
            cities = parse(fh.read())
    except (OSError, EOFError, UnicodeDecodeError):
        cities = []
    by_letter: dict[str, list[tuple[str, City]]] = {}
    names: set[str] = set()
    joined: set[str] = set()
    for city in cities:                       # the file is sorted, most people first
        whole = fold(city.name)
        spellings = [whole] + [whole[: -len(t)] for t in _TAIL_WORDS
                               if whole.endswith(t) and len(whole) > len(t)]
        for spelled in spellings:
            if spelled and spelled not in names:
                names.add(spelled)
                by_letter.setdefault(spelled[0], []).append((spelled, city))
        if any(mark in city.name for mark in _JOINS):
            joined.add(whole.replace(" ", ""))
    return by_letter, frozenset(names | joined)


@lru_cache(maxsize=1)
def _meant() -> frozenset[str]:
    """Folded names and words that are spelled as meant. Empty when the file is missing."""
    try:
        with gzip.open(MEANT_PATH, "rt", encoding="utf-8") as fh:
            return frozenset(line for line in fh.read().splitlines() if line)
    except (OSError, EOFError, UnicodeDecodeError):
        return frozenset()


def reset() -> None:
    """Forget the loaded lists. Used by the tests."""
    _index.cache_clear()
    _meant.cache_clear()


def slips(a: str, b: str, most: int) -> int:
    """Edits from *a* to *b*, counting two swapped neighbours as one; ``most + 1`` if more.

    Optimal string alignment distance, cut off once every path costs more than *most*.
    """
    if abs(len(a) - len(b)) > most:
        return most + 1
    before: list[int] = []
    prev = list(range(len(b) + 1))
    for i in range(1, len(a) + 1):
        row = [i] + [0] * len(b)
        for j in range(1, len(b) + 1):
            cost = 0 if a[i - 1] == b[j - 1] else 1
            best = min(prev[j] + 1, row[j - 1] + 1, prev[j - 1] + cost)
            if i > 1 and j > 1 and a[i - 1] == b[j - 2] and a[i - 2] == b[j - 1]:
                best = min(best, before[j - 2] + 1)
            row[j] = best
        if min(row) > most:
            return most + 1
        before, prev = prev, row
    return min(prev[len(b)], most + 1)


def allowed(length: int) -> int:
    """How many slips a typed name of this many letters may hold."""
    if length < MIN_LENGTH or length > MAX_LENGTH:
        return 0
    return 1 if length <= ONE_SLIP_MAX else 2


def closest(typed: str) -> City | None:
    """The big city *typed* most likely stands for, or None when it reads as meant."""
    city = nearest(typed)
    if city is None or fold(typed) in _meant():
        return None
    return city


def nearest(typed: str) -> City | None:
    """``closest`` before the list of names and words that are spelled as meant is asked."""
    query = fold(typed)
    most = allowed(len(query))
    if most == 0 or not query[0].isalpha():
        return None
    by_letter, names = _index()
    if query in names:
        return None
    rows = by_letter.get(query[0], ())
    if any(name.startswith(query) for name, _ in rows):
        return None                           # still being typed
    best: tuple[int, int, City] | None = None
    for name, city in rows:
        found = slips(query, name, most)
        if found > most:
            continue
        if best is None or (found, -city.population) < (best[0], -best[1]):
            best = (found, city.population, city)
            if found == 1:
                break                         # rows run from most people: no nearer, bigger one
    return best[2] if best else None
