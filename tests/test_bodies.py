"""Tests for the Moon and Mars page (GET /bodies, src/sda/routes/bodies.py).

Step 1 of plan task G12, checked live on 2026-11-23 (the tests stay offline):

- NASA Moon Trek, LRO WAC global mosaic:
  https://trek.nasa.gov/tiles/Moon/EQ/LRO_WAC_Mosaic_Global_303ppd_v02/1.0.0/default/default028mm/{z}/{y}/{x}.jpg
  answered 200 image/jpeg for 0/0/0, 0/0/1 and 1/1/3. Its WMTSCapabilities.xml gives a
  geographic tile matrix set: TopLeftCorner -180 90, 256 px tiles, 2 x 1 tiles at level 0
  (Cesium's GeographicTilingScheme), levels 0 to 8.
- NASA Mars Trek, Viking MDIM 2.1 colour mosaic:
  https://trek.nasa.gov/tiles/Mars/EQ/Mars_Viking_MDIM21_ClrMosaic_global_232m/1.0.0/default/default028mm/{z}/{y}/{x}.jpg
  answered 200 image/jpeg; the same 2 x 1 geographic matrix set, levels 0 to 7.

The Mars landing coordinates (planetocentric, east positive, the frame the Trek mosaics
use) are pinned in tests/test_globe_bodies.py with the source each one was checked against.
"""

from __future__ import annotations

import re
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from sda.api import app
from sda.routes import bodies as bodies_route

ROOT = Path(__file__).resolve().parent.parent
JS = ROOT / "src" / "sda" / "templates" / "static" / "js" / "bodies.js"
WORLDVIEW = ROOT / "src" / "sda" / "templates" / "worldview.html"

MOON_TILES = (
    "https://trek.nasa.gov/tiles/Moon/EQ/LRO_WAC_Mosaic_Global_303ppd_v02/1.0.0/"
    "default/default028mm/{z}/{y}/{x}.jpg"
)
MARS_TILES = (
    "https://trek.nasa.gov/tiles/Mars/EQ/Mars_Viking_MDIM21_ClrMosaic_global_232m/1.0.0/"
    "default/default028mm/{z}/{y}/{x}.jpg"
)


@pytest.fixture
def client() -> TestClient:
    return TestClient(app)


def test_bodies_page(client):
    r = client.get("/bodies", params={"b": "moon"})
    assert r.status_code == 200 and "trek.nasa.gov/tiles/Moon" in r.text


def test_unknown_body(client):
    assert client.get("/bodies", params={"b": "venus"}).status_code == 404


def test_unknown_body_says_which_bodies_exist(client):
    r = client.get("/bodies", params={"b": "venus"})
    assert "b=moon" in r.json()["detail"] and "b=mars" in r.json()["detail"]


def test_mars_page_names_mars_tiles_only(client):
    r = client.get("/bodies", params={"b": "mars"})
    assert r.status_code == 200
    assert "trek.nasa.gov/tiles/Mars" in r.text
    assert "trek.nasa.gov/tiles/Moon" not in r.text
    assert 'data-body="mars"' in r.text


def test_no_body_is_the_moon_and_case_does_not_matter(client):
    assert 'data-body="moon"' in client.get("/bodies").text
    assert 'data-body="mars"' in client.get("/bodies", params={"b": " MARS "}).text


def test_page_credits_nasa_trek_on_screen(client):
    moon = client.get("/bodies", params={"b": "moon"}).text
    mars = client.get("/bodies", params={"b": "mars"}).text
    assert "NASA Moon Trek" in moon and "Arizona State University" in moon
    assert "NASA Mars Trek" in mars and "Viking" in mars
    for page in (moon, mars):
        assert "CesiumJS" in page
        assert "IAU" in page  # named features come from the IAU gazetteer


def test_page_has_a_way_back_to_earth(client):
    page = client.get("/bodies", params={"b": "moon"}).text
    assert 'href="/worldview"' in page
    assert 'href="/bodies?b=mars"' in page


def test_page_loads_bodies_js_and_the_asset_is_served(client):
    page = client.get("/bodies", params={"b": "moon"}).text
    assert "/static/js/bodies.js" in page
    r = client.get("/static/js/bodies.js")
    assert r.status_code == 200 and "SDABodies" in r.text


def test_server_and_globe_module_agree_on_tile_urls():
    js = JS.read_text(encoding="utf-8")
    assert bodies_route.BODIES["moon"]["imagery"] == MOON_TILES
    assert bodies_route.BODIES["mars"]["imagery"] == MARS_TILES
    # bodies.js builds each URL from the same Trek prefix
    for url in (MOON_TILES, MARS_TILES):
        tail = url.split("https://trek.nasa.gov/tiles/")[1]
        assert tail in js


def test_pages_are_rendered_once_at_import():
    assert set(bodies_route.PAGES) == {"moon", "mars"}
    assert "{{" not in bodies_route.PAGES["moon"]


def test_worldview_links_to_the_moon_and_mars():
    html = WORLDVIEW.read_text(encoding="utf-8")
    assert re.search(r'href="/bodies\?b=moon"[^>]*>\s*MOON AND MARS', html)
