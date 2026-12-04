"""Tests for the misspelled-city guess (src/sda/citynames.py) against the bundled list."""

from __future__ import annotations

import gzip
import importlib.util
import time
from pathlib import Path

import pytest

from sda import citynames

ROOT = Path(__file__).resolve().parents[1]

# What was typed, and the city meant. The first ten are the queries measured against
# Nominatim and Photon on 2026-11-30, less "pittsburg" (see LEFT_ALONE).
MEANT = {
    "los angelas": "Los Angeles", "san fransisco": "San Francisco", "pheonix": "Phoenix",
    "albequerque": "Albuquerque", "new yrok": "New York City", "tokio": "Tokyo",
    "cincinatti": "Cincinnati", "barcelna": "Barcelona",
    "amsterdm": "Amsterdam", "kuala lumpor": "Kuala Lumpur",
    "Philadelpia": "Philadelphia", "SEATLE": "Seattle", "Sao Paolo": "São Paulo",
    "mexico ctiy": "Mexico City", "johanesburg": "Johannesburg", "Edimburgh": "Edinburgh",
    "Düsseldorff": "Düsseldorf", "bankok": "Bangkok", "instanbul": "Istanbul",
    "milano": "Milan", "archangelsk": "Arkhangel\u2019sk",   # in an airport's name, and the city
}

# Read as meant: a city spelled right, the start of one still being typed, text too
# short to judge, things that are not places, and nonsense.
LEFT_ALONE = [
    "Phoenix", "phoenix", "new york", "New York City", "São Paulo", "sao paulo", "Paris",
    "phoen", "san franc", "los ang", "amsterd",
    "pittsburg", "Edinburg",                  # real towns, and the start of a city's name
    "teran", "anahim",                        # words of airports' names, a letter from a city
    "taian", "Tai'an", "ustkamenogorsk",      # a city's name with its mark left out
    "rome", "pari", "oslo", "iss", "",
    "hubble", "starlink", "zzqxj", "25544", "39.74, -104.99", "mount rainier",
    "x" * 60,
]

# One slip from a big city and still no slip: countries, states, regions, a mountain, two
# airports and ordinary words. ``nearest`` would correct each; the second list is why
# ``closest`` does not.
NOT_SLIPS = {
    "Kenya": "Konya", "maine": "Mainz", "Tonga": "Tanga",
    "haneda": "Handa", "Changi": "Changyi", "st helena": "St Helens",
    "africa": "Arica", "Atlantic": "Atlanta", "everest": "Everett", "kashmir": "Kāshmar",
    "parks": "Paris", "homes": "Homs", "naval": "Natal", "warning": "Wanning",
    "warnings": "Wanning", "camera": "Cametá", "plane": "Plano", "bases": "Basel",
}


def _build():
    spec = importlib.util.spec_from_file_location(
        "build_city_names", ROOT / "scripts" / "build_city_names.py")
    assert spec and spec.loader
    build = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(build)
    return build


def test_the_list_is_the_big_cities_most_people_first():
    with gzip.open(citynames.DATA_PATH, "rt", encoding="utf-8") as fh:
        cities = citynames.parse(fh.read())
    assert 5000 < len(cities) < 9000
    assert all(c.population >= 100_000 for c in cities)
    assert [c.population for c in cities] == sorted((c.population for c in cities), reverse=True)
    assert all(-90 <= c.lat <= 90 and -180 <= c.lon <= 180 for c in cities)
    phoenix = next(c for c in cities if c.name == "Phoenix")
    assert phoenix.full_name == "Phoenix, Arizona, United States"
    assert abs(phoenix.lat - 33.45) < 0.1 and abs(phoenix.lon + 112.07) < 0.1
    assert citynames.DATA_PATH.stat().st_size < 400_000


@pytest.mark.parametrize(("typed", "meant"), sorted(MEANT.items()))
def test_a_misspelled_city_is_the_city(typed, meant):
    found = citynames.closest(typed)
    assert found is not None and found.name == meant


@pytest.mark.parametrize("typed", LEFT_ALONE)
def test_text_that_reads_as_meant_gets_no_guess(typed):
    assert citynames.closest(typed) is None


@pytest.mark.parametrize(("typed", "city"), sorted(NOT_SLIPS.items()))
def test_a_country_a_region_or_an_ordinary_word_is_not_a_misspelled_city(typed, city):
    near = citynames.nearest(typed)
    assert near is not None and near.name == city
    assert citynames.closest(typed) is None


def test_the_second_list_holds_only_what_the_matcher_would_correct():
    # Built by scripts/build_city_names.py with the matcher as it then was. An entry the
    # matcher no longer acts on means the rules changed and the list was not rebuilt.
    with gzip.open(citynames.MEANT_PATH, "rt", encoding="utf-8") as fh:
        entries = fh.read().splitlines()
    assert 2000 < len(entries) < 40000 and entries == sorted(set(entries))
    assert all(citynames.fold(e) == e for e in entries)
    stale = [e for e in entries if citynames.nearest(e) is None]
    assert stale == []
    assert citynames.MEANT_PATH.stat().st_size < 120_000


def test_without_the_second_list_the_guess_still_works(tmp_path, monkeypatch):
    monkeypatch.setattr(citynames, "MEANT_PATH", tmp_path / "absent.txt.gz")
    citynames.reset()
    assert citynames.closest("pheonix").name == "Phoenix"
    assert citynames.closest("kenya").name == "Konya"        # the cost of losing it
    monkeypatch.undo()
    citynames.reset()
    assert citynames.closest("kenya") is None


def test_of_names_equally_near_the_city_with_the_most_people():
    # There are several Valencias of 100,000 people or more; the largest is the answer.
    with gzip.open(citynames.DATA_PATH, "rt", encoding="utf-8") as fh:
        named = [c for c in citynames.parse(fh.read()) if c.name == "Valencia"]
    found = citynames.closest("valemcia")
    assert len(named) > 1 and found is not None
    assert found.population == max(c.population for c in named)
    assert citynames.closest("xalencia") is None            # the first letter must be right


def test_slips_counts_a_swap_as_one_and_stops_at_the_cap():
    s = citynames.slips
    assert s("phoenix", "phoenix", 2) == 0
    assert s("pheonix", "phoenix", 2) == 1                  # two letters swapped
    assert s("barcelna", "barcelona", 2) == 1               # one missing
    assert s("cincinatti", "cincinnati", 2) == 2
    assert s("abcdef", "uvwxyz", 2) == 3 and s("a", "abcdef", 2) == 3
    assert s("", "ab", 2) == 2 and s("ab", "", 1) == 2
    assert [citynames.allowed(n) for n in (0, 4, 5, 7, 8, 40, 41)] == [0, 0, 1, 1, 2, 2, 0]


def test_a_missing_or_broken_list_means_no_guesses(tmp_path, monkeypatch):
    monkeypatch.setattr(citynames, "DATA_PATH", tmp_path / "absent.tsv.gz")
    citynames.reset()
    assert citynames.closest("pheonix") is None
    bad = tmp_path / "bad.tsv.gz"
    bad.write_bytes(b"not gzip at all")
    monkeypatch.setattr(citynames, "DATA_PATH", bad)
    citynames.reset()
    assert citynames.closest("pheonix") is None
    rows = "Phoenix\tArizona\tUnited States\t33.4\t-112.1\t1600000\nshort row\nA\tB\tC\tx\ty\tz\n"
    assert [c.name for c in citynames.parse(rows)] == ["Phoenix"]
    monkeypatch.undo()
    citynames.reset()
    assert citynames.closest("pheonix") is not None


def test_a_guess_is_quick_enough_for_every_search():
    citynames.closest("warm up")
    start = time.perf_counter()
    for typed in MEANT:
        citynames.closest(typed)
    assert (time.perf_counter() - start) / len(MEANT) < 0.05


def test_the_build_script_makes_the_same_rows_from_geonames_columns():
    build = _build()

    def row(name, lat, lon, cls, cc, admin1, people):
        cols = ["1", name, name, "", lat, lon, cls, "PPL", cc, "", admin1, "", "", "",
                people, "", "10", "UTC", "2024-01-01"]
        return "\t".join(cols)

    cities = "\n".join([
        row("Phoenix", "33.44838", "-112.07404", "P", "US", "AZ", "1608139"),
        row("Hamburg", "53.55073", "9.99302", "P", "DE", "04", "1845229"),
        row("Smallville", "1", "1", "P", "US", "AZ", "99999"),
        row("Lake Big", "1", "1", "H", "US", "AZ", "5000000"),
        row("Broken", "north", "1", "P", "US", "AZ", "500000"),
        "too\tfew\tcolumns",
    ])
    lines = build.rows(
        cities,
        build.regions("US.AZ\tArizona\tArizona\t5551752\nDE.04\tHamburg\tHamburg\t2911297\n"),
        build.countries(
            "# a comment\nUS\tUSA\t840\tUS\tUnited States\nDE\tDEU\t276\tGM\tGermany\n"),
    )
    assert lines == ["Hamburg\t\tGermany\t53.5507\t9.9930\t1845229",
                     "Phoenix\tArizona\tUnited States\t33.4484\t-112.0740\t1608139"]
    assert [c.full_name for c in citynames.parse("\n".join(lines))] == [
        "Hamburg, Germany", "Phoenix, Arizona, United States"]


def test_the_build_script_reads_dictionary_words_and_their_forms():
    build = _build()
    dic = "9\npark/MDGS\nwarn/JDGS\nMaine/M\nbake/DRSZG\ncity/SM\nfox/MS\ncarry/DRSZG\nit's\n3D\n"
    words = set(build.english(dic))
    assert {"park", "parks", "parked", "parking", "warnings", "Maine", "bake", "baked",
            "baking", "baker", "bakers", "cities", "foxes", "carried", "carrier",
            "carriers", "carrying"} <= words
    assert not {"it's", "3D", "9", "Maines", "citys", "foxs", "bakeing", "parkings"} & words


def test_the_build_script_reads_the_larger_airports_word_by_word():
    build = _build()
    text = ('"id","ident","type","name","municipality"\n'
            '1,"RJTT","large_airport","Tokyo Haneda International Airport","Tokyo"\n'
            '2,"WSSS","large_airport","Singapore Changi Airport","Singapore"\n'
            '3,"X1","small_airport","Handa Strip","Nowhere"\n'
            '4,"PHOG","medium_airport","Kahului/Maui (OGG)","Kahului"\n'
            '5,"X2","medium_airport","","Wailuku"\n')
    names = build.airports(text)
    assert {"Tokyo Haneda International Airport", "Haneda", "Changi", "Singapore",
            "Kahului/Maui (OGG)", "Kahului", "Maui", "OGG", "Wailuku"} <= set(names)
    assert not {"Handa", "Strip", "Nowhere", ""} & set(names)
    assert names == sorted(names)
    assert build.short_and_long(
        ["Saint Helena", "St. Gallen", "St Ives", "Saint", "Stone Town"]) == [
        "Saint Gallen", "Saint Ives", "St Helena"]


def test_a_name_with_an_apostrophe_or_a_hyphen_is_also_known_without_it():
    # "taian" is Tai'an spelled the way it is typed, not a slip for Tainan.
    assert citynames.nearest("taian") is None and citynames.nearest("tai an") is None
    assert citynames.nearest("ndjamena") is None
    assert citynames.closest("ndjamina").name == "N'Djamena"
    assert citynames.closest("winstonsalm").name == "Winston-Salem"
    # The joined form is a name, not something to correct towards.
    assert citynames.nearest("mouse") is None and citynames.nearest("began") is None


def test_the_build_script_keeps_the_names_and_words_the_matcher_would_correct(tmp_path):
    build = _build()

    def row(name, plain, people, others=""):
        return "\t".join(["1", name, plain, others, "1", "1", "P", "PPL", "TR", "", "71", "", "",
                          "", people, "", "10", "UTC", "2024-01-01"])

    cities = "\n".join([row("Konya", "Konya", "1390051", "Iconium,Konia,Конья"),
                        row("Çumra", "Cumra", "42308", "Tchumra"), "too\tfew"])
    names = build.known(cities, "TR.71\tKonya Province\tKonya Ili\t306569\n",
                        "# c\nKE\tKEN\t404\tKE\tKenya\tNairobi\t580367\n")
    assert {"Kenya", "Nairobi", "Konya Province", "Konya Ili", "Çumra", "Cumra",
            "Africa", "Indian Ocean"} <= set(names)
    assert "Konya" not in names and "Iconium" not in names   # a big city is in the other list
    # Only a big city's other names are read, each with the city it belongs to.
    assert build.other_names(cities) == {
        "Iconium": {"Konya"}, "Konia": {"Konya"}, "Конья": {"Konya"}}
    assert names == sorted(names)

    big = tmp_path / "cities.tsv.gz"
    build._write(big, ["Konya\t\tTurkey\t37.87\t32.48\t1390051",
                       "Paris\t\tFrance\t48.85\t2.35\t2138551"])
    before = citynames.DATA_PATH
    kept = build.meant(["Kenya", "parks", "Konya", "Nairobi", "zzqxj", "Parks", ""], big)
    assert kept == ["kenya", "parks"]
    # Another name of a big city: kept when the matcher would send it to a different city
    # (Parys is Paris in Afrikaans and a letter from it: correcting it is right), and kept
    # whatever it belongs to when it is also a word or a place in its own right.
    others = {"Konia": {"Konya"}, "Parys": {"Paris"}, "Kenya": {"Konya"}, "Koniya": {"Qonya"}}
    assert build.meant(["Kenya", "zzqxj"], big, others) == ["kenya", "koniya"]
    # An airport's word is kept the same way: not when it is the city under another name.
    assert build.meant(["Kenya"], big, others, also=["Konia", "Parys", "Parks", "Konya"]) == [
        "kenya", "koniya", "parks"]
    assert citynames.DATA_PATH is before and citynames.closest("pheonix") is not None


def test_the_source_is_recorded():
    text = (ROOT / "THIRD_PARTY.md").read_text(encoding="utf-8")
    assert "city_names.tsv.gz" in text and "cities15000" in text
    assert "spelled_as_meant.txt.gz" in text and "SCOWL" in text
    row = next(line for line in text.splitlines() if "spelled_as_meant.txt.gz" in line)
    assert "OurAirports" in row and "Public domain" in row
    notice = (citynames.MEANT_PATH.parent / "english_words.LICENSE.txt").read_text(
        encoding="utf-8")
    assert "Kevin Atkinson" in notice and "Permission to use, copy, modify" in notice
    assert "GeoNames" in citynames.ATTRIBUTION and "CC BY 4.0" in citynames.ATTRIBUTION
