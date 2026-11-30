"""Every script and stylesheet a page takes from another host is pinned to a hash.

A pinned file that changes on its CDN is refused by the browser instead of run.
The hashes themselves are checked against the live files by hand when a version
is bumped (curl the address, ``openssl dgst -sha384 -binary | openssl base64 -A``);
these tests only hold the tags to the rule, offline.
"""

from __future__ import annotations

import re
from pathlib import Path

import pytest

TEMPLATES = Path(__file__).resolve().parents[1] / "src" / "sda" / "templates"
PAGES = sorted(TEMPLATES.glob("*.html"))
TAG = re.compile(r"<(script|link)\b[^>]*>", re.I)
OUTSIDE = re.compile(r"""\b(?:src|href)=["'](https://[^"']+)["']""", re.I)
HASH = re.compile(r"""\bintegrity=["'](sha384-[A-Za-z0-9+/]{64})["']""")


def outside_tags(page: Path) -> list[tuple[str, str]]:
    """(address, whole tag) for each outside script or stylesheet on the page."""
    found = []
    for match in TAG.finditer(page.read_text(encoding="utf-8")):
        tag = match.group(0)
        address = OUTSIDE.search(tag)
        if not address:
            continue
        if match.group(1).lower() == "link" and not re.search(r"""rel=["']stylesheet["']""", tag):
            continue                                   # preconnect and icons run nothing
        found.append((address.group(1), tag))
    return found


def test_the_globe_page_is_among_the_pages_checked():
    names = [p.name for p in PAGES]
    assert "worldview.html" in names and "bodies.html" in names
    assert len(outside_tags(TEMPLATES / "worldview.html")) >= 4


@pytest.mark.parametrize("page", PAGES, ids=lambda p: p.name)
def test_outside_scripts_and_stylesheets_carry_a_hash(page):
    for address, tag in outside_tags(page):
        assert HASH.search(tag), f"{page.name}: {address} has no sha384 integrity"
        assert 'crossorigin="anonymous"' in tag, f"{page.name}: {address} asked without CORS"
        assert re.search(r"@\d+\.\d+\.\d+/|-\d+\.\d+\.\d+\.min\.js$", address), (
            f"{page.name}: {address} names no exact version, so its hash cannot hold")


def test_one_address_has_one_hash_on_every_page():
    seen: dict[str, str] = {}
    for page in PAGES:
        for address, tag in outside_tags(page):
            pinned = HASH.search(tag)
            assert pinned
            assert seen.setdefault(address, pinned.group(1)) == pinned.group(1), address
    assert len(seen) >= 4


def test_the_worker_keeps_what_the_page_now_asks_for_with_cors():
    """A CORS answer is the kind sw.js stores for an offline area; an opaque one never was."""
    worker = (TEMPLATES / "static" / "sw.js").read_text(encoding="utf-8")
    assert "response.type === 'cors'" in worker
    for address, _ in outside_tags(TEMPLATES / "worldview.html"):
        assert any(prefix in worker for prefix in (address, address.rsplit("/", 1)[0] + "/",
                                                   re.sub(r"(@\d+\.\d+\.\d+/).*", r"\1", address)))
