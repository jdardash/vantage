"""The Moon and Mars globes: ``GET /bodies?b=moon|mars``.

A page of its own, so the Earth globe's state is never torn down to show another body.
The page is ``templates/bodies.html`` with the body's name, title, imagery URL and
on-screen credit filled in; each body's page is rendered once, at import, the way
``WORLDVIEW_HTML`` is read once. The globe itself, its landing sites and named features
live in ``templates/static/js/bodies.js``; ``tests/test_bodies.py`` checks that both sides
name the same NASA Trek tile URLs.

Imagery is NASA's Solar System Treks WMTS (keyless, public, geographic 2 x 1 tiling).
The browser asks trek.nasa.gov for tiles directly; nothing here calls out.
"""

from __future__ import annotations

from html import escape
from pathlib import Path

from fastapi import APIRouter, HTTPException, Query
from fastapi.responses import HTMLResponse

router = APIRouter()

TREK = "https://trek.nasa.gov/tiles/"

BODIES: dict[str, dict[str, str]] = {
    "moon": {
        "title": "The Moon",
        "imagery": TREK + "Moon/EQ/LRO_WAC_Mosaic_Global_303ppd_v02/1.0.0/"
        "default/default028mm/{z}/{y}/{x}.jpg",
        "credit": "Imagery: NASA Moon Trek, LRO Wide Angle Camera global mosaic, "
        "303 px/deg (NASA, GSFC, Arizona State University)",
        "portal": "https://trek.nasa.gov/moon/",
    },
    "mars": {
        "title": "Mars",
        "imagery": TREK + "Mars/EQ/Mars_Viking_MDIM21_ClrMosaic_global_232m/1.0.0/"
        "default/default028mm/{z}/{y}/{x}.jpg",
        "credit": "Imagery: NASA Mars Trek, Viking MDIM 2.1 colour mosaic, 232 m "
        "(NASA, JPL, USGS Astrogeology)",
        "portal": "https://trek.nasa.gov/mars/",
    },
}

_TEMPLATE_PATH = Path(__file__).resolve().parent.parent / "templates" / "bodies.html"


def render(name: str, template: str) -> str:
    """Fill the page template for one body; every value is HTML-escaped."""
    body = BODIES[name]
    values = {
        "{{BODY}}": name,
        "{{TITLE}}": body["title"],
        "{{IMAGERY}}": body["imagery"],
        "{{CREDIT}}": body["credit"],
        "{{PORTAL}}": body["portal"],
    }
    page = template
    for key, val in values.items():
        page = page.replace(key, escape(val, quote=True))
    return page


PAGES: dict[str, str] = {
    name: render(name, _TEMPLATE_PATH.read_text(encoding="utf-8")) for name in BODIES
}


@router.get("/bodies", response_class=HTMLResponse, include_in_schema=False)
def bodies(b: str = Query("moon", max_length=32)) -> HTMLResponse:
    """The Moon or Mars as a 3D globe with NASA Trek imagery and landing sites."""
    name = b.strip().lower()
    page = PAGES.get(name)
    if page is None:
        raise HTTPException(
            status_code=404,
            detail=f"There is no globe for '{name[:32]}'. "
            "Try the Moon (/bodies?b=moon) or Mars (/bodies?b=mars).",
        )
    return HTMLResponse(content=page)
