"""POST /api/assistant/area-search: Claude looks through an area's imagery (Task A5).

The owner only (:func:`sda.owner_gate.require_owner`), on the owner's Claude plan
through :func:`sda.claudecode.run_turn`, with the same trust boundaries as the
assistant chat in :mod:`sda.routes.assistant`: the child runs with no built-in
tools and a strict MCP config naming only this app's ``/mcp``, never ``--bare``,
and with every paid key stripped from its environment. The search logic is in
:mod:`sda.areasearch`.

Each Claude call takes the assistant's own one-turn-at-a-time lock, so a chat
question and an area search never run two children at once, and only one area
search runs at a time.

With ``"stream": true`` the answer is NDJSON, one event per line (plan,
searching, one per tile, done), so the page can show progress per tile; without
it the answer is the final ``done`` event as JSON.
"""

from __future__ import annotations

import json
import os
import threading
from collections.abc import AsyncIterator
from typing import Any

from fastapi import APIRouter, Depends, HTTPException, Request
from fastapi.concurrency import run_in_threadpool
from fastapi.responses import StreamingResponse
from pydantic import BaseModel, Field
from starlette.background import BackgroundTask

from sda import areasearch
from sda.claudecode import NOT_SIGNED_IN_MESSAGE, Turn, TurnFailed, probe, run_turn
from sda.owner_gate import require_owner
from sda.routes import assistant

router = APIRouter(tags=["Assistant"])

#: One call can carry nine images; haiku alone took up to 128 s for a text turn.
CALL_TIMEOUT_S = 240.0
#: How long a batch waits for a chat question to finish before giving up.
TURN_WAIT_S = 180.0

BUSY_MESSAGE = "An area search is already running; wait for it to finish."
CHAT_BUSY_MESSAGE = "The assistant stayed busy with another question, so this part was skipped."

_search_lock = threading.Lock()


class AreaSearchRequest(BaseModel):
    query: str = Field(min_length=1, max_length=areasearch.MAX_QUERY_CHARS,
                       description="What to look for, for example 'swimming pools'.")
    south: float = Field(ge=-90.0, le=90.0)
    west: float = Field(ge=-180.0, le=180.0)
    north: float = Field(ge=-90.0, le=90.0)
    east: float = Field(ge=-180.0, le=180.0)
    zoom: int = Field(default=areasearch.DEFAULT_ZOOM, ge=areasearch.MIN_ZOOM,
                      le=areasearch.MAX_ZOOM)
    stream: bool = Field(default=False, description="NDJSON progress events per tile.")


def _model() -> str:
    """SDA_AREA_SEARCH_MODEL, else the assistant's own model (SDA_ASSISTANT_MODEL)."""
    return os.environ.get("SDA_AREA_SEARCH_MODEL", "").strip() or assistant._model()


def _ask_blocking(content: list[dict[str, Any]], model: str, mcp_url: str) -> Turn:
    """One Claude call under the assistant's lock. Runs in a worker thread."""
    if not assistant._turn_lock.acquire(timeout=TURN_WAIT_S):
        raise TurnFailed(CHAT_BUSY_MESSAGE)
    try:
        return run_turn(
            content,
            model=model,
            system=areasearch.SYSTEM_PROMPT,
            mcp_url=mcp_url,
            mcp_secret=assistant.MCP_SECRET,
            timeout_s=CALL_TIMEOUT_S,
        )
    finally:
        assistant._turn_lock.release()


class _Once:
    """Release the search lock exactly once, from whichever path ends the search."""

    def __init__(self) -> None:
        self._done = False
        self._guard = threading.Lock()

    def __call__(self) -> None:
        with self._guard:
            if self._done:
                return
            self._done = True
        _search_lock.release()


async def _events(
    body: AreaSearchRequest, tiles: list[areasearch.Tile], mcp_url: str
) -> AsyncIterator[dict[str, Any]]:
    model = _model()

    async def ask(content: list[dict[str, Any]]) -> Turn:
        return await run_in_threadpool(_ask_blocking, content, model, mcp_url)

    async with areasearch.make_client() as client:
        async def fetch(tile: areasearch.Tile) -> tuple[bytes, str] | None:
            return await areasearch.fetch_tile(tile, client)

        async for event in areasearch.search_events(
            body.query, tiles, ask=ask, fetch=fetch, model=model
        ):
            yield event


@router.post(
    "/api/assistant/area-search",
    summary="Claude searches an area's Esri imagery and returns markers (owner only)",
    dependencies=[Depends(require_owner)],
    response_model=None,
)
async def area_search(body: AreaSearchRequest, request: Request) -> Any:
    """Up to 25 zoom-17 tiles, Claude on the owner's plan, markers with a confidence each."""
    try:
        tiles = areasearch.plan_tiles(body.south, body.west, body.north, body.east, body.zoom)
    except ValueError as exc:  # AreaTooLarge included: the sentence says "Zoom in"
        raise HTTPException(status_code=400, detail=str(exc)) from exc

    found = await run_in_threadpool(probe)
    if not found.get("cli"):
        raise HTTPException(status_code=503, detail=NOT_SIGNED_IN_MESSAGE)

    mcp_url = assistant._mcp_url(request)
    if not _search_lock.acquire(blocking=False):
        raise HTTPException(status_code=429, detail=BUSY_MESSAGE)
    release = _Once()

    if body.stream:
        async def lines() -> AsyncIterator[str]:
            try:
                async for event in _events(body, tiles, mcp_url):
                    yield json.dumps(event) + "\n"
            finally:
                release()

        # The background task covers a client that leaves before the stream starts.
        return StreamingResponse(lines(), media_type="application/x-ndjson",
                                 background=BackgroundTask(release))

    try:
        final: dict[str, Any] = {}
        async for event in _events(body, tiles, mcp_url):
            if event.get("type") == "done":
                final = event
        return final
    finally:
        release()
