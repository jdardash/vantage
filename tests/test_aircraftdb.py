"""Aircraft registry store, country blocks and photos behind the card (sda.aircraftdb).

Offline: the fixtures in tests/data/aircraftdb are trimmed from the live OpenSky
complete snapshot (aircraft-database-complete-2025-08.csv) and the FAA releasable
registry, both read on 2026-11-23. Two rows are fictitious on purpose: OpenSky
3ff5d7 with the owner "Jane Example" and FAA N999ZZ (A00002), a registrant typed as
an individual, so no real person's name sits in the tests. planespotters.net is
never called; its answer is faked in the shape its API documents.
"""

from __future__ import annotations

import asyncio
import io
import zipfile
from datetime import date
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

import sda.aviation as av
from sda import aircraftdb as adb
from sda.api import app

DATA = Path(__file__).resolve().parent / "data" / "aircraftdb"
TODAY = date(2026, 11, 23)

client = TestClient(app)


def _read(name: str) -> list[str]:
    return (DATA / name).read_text(encoding="utf-8").splitlines(keepends=True)


@pytest.fixture
def store(tmp_path, monkeypatch):
    monkeypatch.setenv("SDA_AIRCRAFTDB_DIR", str(tmp_path))
    monkeypatch.delenv("SDA_CONTACT_URL", raising=False)
    av.reset_state()
    adb.reset_photos()
    adb._TYPE_MEMO.clear()
    counts = adb.build_db(
        adb.db_path(),
        adb.parse_opensky(_read("opensky_trimmed.csv")),
        adb.parse_faa(_read("faa_master_trimmed.txt"), _read("faa_acftref_trimmed.txt")),
    )
    assert counts == {"opensky": 5, "faa": 2}
    yield tmp_path
    av.reset_state()
    adb.reset_photos()
    adb._TYPE_MEMO.clear()


def _public(hex_id: str, private: bool = False) -> None:
    """Put an adsb.lol record in the aviation store so the privacy flag is known."""
    av.state().store[hex_id] = {"hex": hex_id, "private": private, "military": False}


def test_lookup_fields(store):
    rec = adb.lookup("4CA7B4", today=TODAY)
    assert set(rec) >= {"registration", "serial", "built_year", "age_years", "manufacturer",
                        "model", "owner", "operator", "source"}
    assert rec["registration"] == "EI-EFY"
    assert rec["serial"] == "35020"
    assert rec["model"] == "BOEING 737-8AS" and rec["typecode"] == "B738"
    assert rec["owner"] == "Ryanair Designated Activity Company"
    assert rec["source"] == adb.OPENSKY_SOURCE
    faa = adb.lookup("a364ea", today=TODAY)
    assert faa["registration"] == "N318DX" and faa["serial"] == "7441"
    assert faa["built_year"] == 2017 and faa["age_years"] == 9
    assert (faa["manufacturer"], faa["model"]) == ("AIRBUS SAS", "A321-213")
    assert faa["owner"] == "DELTA AIR LINES INC"
    assert faa["source"] == adb.FAA_SOURCE
    assert adb.lookup("abcdef") is None
    assert adb.lookup("~123456") is None
    assert adb.types_for(["4ca7b4", "3c6444", "abcdef"]) == {
        "4ca7b4": "B738", "3c6444": "A319", "abcdef": ""}


def test_age_from_built(store):
    assert adb.age_years("2008-03", TODAY) == 18
    assert adb.age_years("2008-03-15", TODAY) == 18
    assert adb.age_years("2008-12-01", TODAY) == 17
    assert adb.age_years("", TODAY) is None
    assert adb.age_years("2030", TODAY) is None
    assert adb.parse_built("1999-7-4 00:00") == "1999-07-04"
    rec = adb.lookup("06a045", today=TODAY)
    assert rec["built_year"] == 2016 and rec["age_years"] == 10


def test_icao_country_blocks():
    assert adb.icao_country("a00001") == "United States"
    assert adb.icao_country("3c0001") == "Germany"
    assert adb.icao_country("400001") == "United Kingdom"
    assert adb.icao_country("7c0001") == "Australia"
    assert adb.icao_country("e00001") == "Argentina"
    assert adb.icao_country("000001") is None
    assert adb.icao_country("nothex") is None
    blocks = sorted(adb.ICAO_BLOCKS)
    assert all(a[1] < b[0] for a, b in zip(blocks, blocks[1:], strict=False)), "blocks overlap"


def test_private_drops_owner(store):
    assert adb.lookup("4ca7b4", private=True)["owner"] == ""
    # People are never stored as owners: OpenSky's named person, and an FAA
    # individual registrant even though the name carries an organisation word.
    assert adb.lookup("3ff5d7")["owner"] == ""
    assert adb.lookup("a00002")["owner"] == ""
    _public("4ca7b4", private=True)
    d = asyncio.run(adb.details("4ca7b4"))
    assert d["privacy"] == "private" and d["country"] == "Ireland"
    assert "Identity withheld" in d["note"]
    for key in ("registration", "serial", "owner", "operator"):
        assert key not in d
    assert d["photo"] is None


def test_photo_needs_contact_url(store):
    _public("4ca7b4")
    d = asyncio.run(adb.details("4ca7b4"))
    assert d["photo"] is None
    assert "SDA_CONTACT_URL" in d["photo_note"]
    assert d["registration"] == "EI-EFY" and d["country"] == "Ireland"


PHOTO_BODY = {"photos": [{
    "id": "1", "thumbnail": {"src": "https://t.plnspttrs.net/1/1_t.jpg"},
    "thumbnail_large": {"src": "https://t.plnspttrs.net/1/1_280.jpg"},
    "link": "https://www.planespotters.net/photo/1/ei-efy", "photographer": "A Spotter"}]}


def test_photo_with_contact_url_sends_it_and_credits(store, monkeypatch):
    seen = {}

    class Fake:
        def __init__(self, *a, headers=None, **k):
            seen["headers"] = headers

        async def __aenter__(self):
            return self

        async def __aexit__(self, *a):
            return False

        async def get(self, url, **k):
            seen["url"] = url

            class R:
                status_code = 200

                def json(self):
                    return PHOTO_BODY
            return R()

    monkeypatch.setattr(adb.httpx, "AsyncClient", Fake)
    monkeypatch.setenv("SDA_CONTACT_URL", "https://example.org/contact")
    _public("4ca7b4")
    d = asyncio.run(adb.details("4ca7b4"))
    assert seen["url"] == "https://api.planespotters.net/pub/photos/hex/4ca7b4"
    assert "(+https://example.org/contact)" in seen["headers"]["User-Agent"]
    assert d["photo"] == {"url": "https://t.plnspttrs.net/1/1_280.jpg",
                          "thumb": "https://t.plnspttrs.net/1/1_t.jpg",
                          "photographer": "A Spotter",
                          "link": "https://www.planespotters.net/photo/1/ei-efy",
                          "source": "planespotters.net"}
    assert any("A Spotter" in s for s in d["sources"])
    seen.clear()
    asyncio.run(adb.details("4ca7b4"))
    assert seen == {}  # cached


def test_contact_url_is_validated(monkeypatch):
    for bad in ("", "not a url", "ftp://x.org", "javascript:alert(1)"):
        monkeypatch.setenv("SDA_CONTACT_URL", bad)
        assert adb.contact_url() is None
    monkeypatch.setenv("SDA_CONTACT_URL", "ops@example.org")
    assert adb.contact_url() == "ops@example.org"


def test_photo_from_another_host_is_refused():
    body = {"photos": [{"thumbnail": {"src": "https://evil.example/x.jpg"},
                        "link": "https://www.planespotters.net/photo/1"}]}
    assert adb.parse_photo(body) is None
    body = {"photos": [{"thumbnail": {"src": "https://t.plnspttrs.net/x.jpg"},
                        "link": "http://www.planespotters.net/photo/1"}]}
    assert adb.parse_photo(body) is None
    assert adb.parse_photo(PHOTO_BODY)["photographer"] == "A Spotter"


def test_unknown_privacy_withholds_identity(store, monkeypatch):
    calls = []

    async def no_answer(path, purpose="lookup"):
        calls.append(path)
        return None

    monkeypatch.setattr(av, "fetch_v2", no_answer)
    d = asyncio.run(adb.details("a364ea"))
    assert calls == ["/v2/hex/a364ea"]
    assert d["privacy"] == "unknown" and d["country"] == "United States"
    assert d["registration"] == "" and d["serial"] == "" and d["owner"] == ""
    assert d["model"] == "A321-213" and d["built_year"] == 2017
    assert d["photo"] is None and "adsb.lol" in d["note"]


def test_details_route(store):
    _public("a364ea")
    body = client.get("/api/aircraft/A364EA/details").json()
    assert body["registration"] == "N318DX" and body["country"] == "United States"
    assert body["registry_loaded"] is True and body["found"] is True
    assert client.get("/api/aircraft/zzzzzz/details").status_code == 422
    assert client.get("/api/aircraft/~12345/details").status_code == 422


def test_registry_not_imported_says_so(tmp_path, monkeypatch):
    monkeypatch.setenv("SDA_AIRCRAFTDB_DIR", str(tmp_path / "empty"))
    monkeypatch.delenv("SDA_CONTACT_URL", raising=False)
    av.reset_state()
    _public("4ca7b4")
    d = asyncio.run(adb.details("4ca7b4"))
    assert d["found"] is False and d["registry_loaded"] is False
    assert "python -m sda.aircraftdb import" in d["registry_note"]
    assert adb.types_for(["4ca7b4"]) == {}
    av.reset_state()


def test_import_from_local_files(tmp_path, monkeypatch):
    monkeypatch.setenv("SDA_AIRCRAFTDB_DIR", str(tmp_path))
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w") as z:
        z.writestr("MASTER.txt", "".join(_read("faa_master_trimmed.txt")))
        z.writestr("ACFTREF.txt", "".join(_read("faa_acftref_trimmed.txt")))
    faa = tmp_path / "faa.zip"
    faa.write_bytes(buf.getvalue())
    res = adb.import_all(opensky_file=DATA / "opensky_trimmed.csv", faa_file=faa)
    assert (res["opensky"], res["faa"]) == (5, 2)
    info = adb.db_info()
    assert info["loaded"] is True and info["aircraft"] == 7
    assert adb.main(["status"]) == 0


def test_latest_snapshot_is_picked():
    xml = ("<Key>metadata/aircraft-database-complete-2024-10.csv</Key>"
           "<Key>metadata/aircraft-database-complete-2025-08.csv</Key>"
           "<Key>metadata/aircraft-database-complete-2025-02.csv</Key>")
    assert adb.latest_opensky_url(xml).endswith("aircraft-database-complete-2025-08.csv")
    assert adb.latest_opensky_url("") == adb.OPENSKY_FALLBACK_URL
