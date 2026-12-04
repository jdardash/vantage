"""Areas of interest and their local digest (static/js/digest.js, logic in sda/digest.py).

* GET  /api/digest?since=&area=&format=      the digest: an HTML page by default,
                                             ``format=json`` for the panel, ``md`` for text
* GET  /api/digest/areas                     every watch area, with its digest flag
* POST /api/digest/areas/{rule_id}           mark a watch area as an area of interest or not
* POST /api/digest/write?since=              write digest-YYYY-MM-DD.md to SDA_DIGEST_DIR

An area of interest is a watch area rule with ``digest: true``; a new one is added
through POST /api/watch/rules. Nothing here emails, posts or sends anything: the
digest is the page, the panel and a file on this machine.
"""

from __future__ import annotations

import time
from typing import Any, Literal

from fastapi import APIRouter, HTTPException, Query
from fastapi.responses import HTMLResponse, PlainTextResponse, Response
from pydantic import BaseModel

from sda import digest, watch

router = APIRouter(tags=["Digest"])


class DigestFlag(BaseModel):
    digest: bool


def _since(text: str | None, now: float) -> float:
    try:
        return digest.parse_since(text, now)
    except ValueError as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from exc


def _known_area(area: str | None) -> None:
    if area is None:
        return
    if not any(r["id"] == area for r in digest.areas_of_interest(
            watch.get_store().list_rules())):
        raise HTTPException(status_code=404, detail="No area of interest has that id.")


@router.get("/api/digest", summary="Digest of the areas of interest since a time",
            response_model=None)
async def get_digest(
    since: str | None = Query(default=None, description="ISO 8601 time or epoch seconds; "
                              "default a day ago, at most 90 days back"),
    area: str | None = Query(default=None, max_length=40,
                             description="One area of interest's rule id; default all"),
    format: Literal["html", "json", "md"] = Query(default="html"),
) -> Response | dict[str, Any]:
    """Counts, items and changes per area. Each request is also a reading for the
    change column, kept in SDA_DIGEST_DIR (one per 10 minutes)."""
    now = time.time()
    start = _since(since, now)
    _known_area(area)
    watch.ensure_loop()
    report = await digest.digest_report(start, now, area_id=area)
    if format == "json":
        return report
    if format == "md":
        return PlainTextResponse(digest.render_markdown(report),
                                 media_type="text/markdown; charset=utf-8")
    return HTMLResponse(digest.render_html(report))


@router.get("/api/digest/areas", summary="Watch areas and which are areas of interest")
async def get_areas() -> dict[str, Any]:
    rules = [r for r in watch.get_store().list_rules() if r.get("kind") == "area"]
    return {
        "areas": [{"id": r["id"], "label": r.get("label") or watch.describe(r),
                   "filter": r.get("filter"), "targets": r.get("targets"),
                   "polygon": r.get("polygon") or [], "digest": bool(r.get("digest")),
                   "enabled": r.get("enabled", True)} for r in rules],
        "count": len(rules),
        "of_interest": sum(1 for r in rules if r.get("digest")),
        "dir": str(digest.digest_dir()),
        "local_note": digest.LOCAL_NOTE,
    }


@router.post("/api/digest/areas/{rule_id}", summary="Mark a watch area as an area of interest")
async def set_area(rule_id: str, body: DigestFlag) -> dict[str, Any]:
    store = watch.get_store()
    rule = next((r for r in store.list_rules() if r["id"] == rule_id), None)
    if rule is None:
        raise HTTPException(status_code=404, detail="No watch rule has that id.")
    if rule.get("kind") != "area":
        raise HTTPException(status_code=422,
                            detail="Only a watch area can be an area of interest.")
    try:
        made = watch.make_rule({**rule, "digest": body.digest})
    except ValueError as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from exc
    return store.add_rule(made)


@router.post("/api/digest/write", summary="Write today's digest file on this machine")
async def write_now(
    since: str | None = Query(default=None, description="ISO 8601 time or epoch seconds; "
                              "default a day ago"),
) -> dict[str, Any]:
    """Writes digest-YYYY-MM-DD.md (UTC date) to SDA_DIGEST_DIR. Nothing is sent."""
    now = time.time()
    start = _since(since, now)
    report = await digest.digest_report(start, now)
    try:
        path = digest.write_digest_file(digest.render_markdown(report), now)
    except OSError as exc:
        raise HTTPException(status_code=500, detail=(
            f"The digest could not be written to {digest.digest_dir()}: "
            f"{exc.strerror or exc}.")) from exc
    return {"path": str(path), "name": path.name, "areas": report["count"],
            "local_note": digest.LOCAL_NOTE}
