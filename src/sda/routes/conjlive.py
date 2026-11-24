"""Live conjunction screen routes: the socket that pushes screens to the globe.

``/ws/conjunctions`` sends a snapshot of the last good screen, then one update per
finished screen, each filtered for the client (its NORAD ids, or the most urgent
events of the whole screen). ``GET /api/live-screen`` reads the same state without a
socket, and ``POST /api/live-screen/run`` starts a screen by hand, which is the only
way one starts under SDA_OFFLINE.

The screen itself is ``sda.conjunction.find_conjunctions`` over the whole catalog,
mapped through the same ``_globe_event`` the globe's conjunction request uses, so a
pushed event carries exactly the risk, miss distance and Pc the pipeline reported.
"""

from __future__ import annotations

import asyncio
import contextlib
from collections.abc import Callable
from datetime import UTC, datetime
from typing import Any

from fastapi import APIRouter, HTTPException, Query, WebSocket, WebSocketDisconnect

from sda import livescreen
from sda.livescreen import (
    LiveScreen,
    diff_events,
    filter_for,
    get_live_screen,
    live_screen_automatic,
    live_screen_enabled,
    live_screen_hours,
    live_screen_km,
)
from sda.routes.worldview import parse_ws_subscription
from sda.tle_store import TLEStore

router = APIRouter()

SUBSCRIBE_WAIT_S = 2.0


def screen_window(store: TLEStore, start: datetime, hours: float, km: float) -> list[dict]:
    """One window of the live screen: find_conjunctions mapped through _globe_event.

    Module level so a worker process can run it (``livescreen.screen_in_windows``).
    """
    from sda.conjunction import find_conjunctions
    from sda.routes.worldview import _globe_event

    events = find_conjunctions(
        store,
        hours=hours,
        threshold_km=km,
        start=start,
        compute_probability=True,
        coarse_step_seconds=livescreen.COARSE_STEP_SECONDS,
    )
    out = []
    for event in events:
        globe_event = _globe_event(event, store)
        if globe_event is not None:
            # Docked and co-orbiting sets (the pipeline flags them, never drops
            # them) are marked so the page does not announce them as new threats.
            globe_event["formation_excluded"] = event.formation_excluded
            globe_event["formation_label"] = event.formation_label
            out.append(globe_event)
    return out


def live_screen_fn(store: TLEStore) -> Callable[[], list[dict]]:
    """The whole-catalog screen the live screen runs, read from the env on every run.

    The look-ahead is screened in half-hour windows spread over worker processes
    (SDA_LIVE_SCREEN_WORKERS), so the server stays responsive and no process holds
    more than one window's grid.
    """

    def screen() -> list[dict]:
        return livescreen.screen_in_windows(
            store,
            screen_window,
            datetime.now(UTC),
            live_screen_hours(),
            live_screen_km(),
            livescreen.live_screen_workers(),
        )

    return screen


def install_live_screen(store: TLEStore) -> LiveScreen | None:
    """Create the process live screen when SDA_LIVE_SCREEN allows it; None when off."""
    live = LiveScreen(live_screen_fn(store)) if live_screen_enabled() else None
    livescreen.set_live_screen(live)
    return live


def _catalog_label() -> str:
    """Where the screened elements came from, as /health names it, for the credit line."""
    try:
        from sda.api import catalog_source

        source = str(catalog_source().get("source") or "")
    except Exception:
        return "the server catalog"
    return {
        "bundled": "the bundled demo set",
        "cache": "the cached download",
        "": "the server catalog",
    }.get(source, source)


def _state(live: LiveScreen | None) -> dict[str, Any]:
    """What a page needs to word its status line and credit its source."""
    return {
        "enabled": live is not None,
        "automatic": live is not None and live_screen_automatic(),
        "hours": live_screen_hours(),
        "threshold_km": live_screen_km(),
        "catalog": _catalog_label(),
    }


def _snapshot_message(live: LiveScreen | None, ids: set[int] | None) -> tuple[dict, list[dict]]:
    if live is None:
        return {
            "type": "snapshot", "generated": None, "running": False,
            "error": None, "events": [], "total": 0, **_state(None),
        }, []
    snap = live.snapshot()
    view = filter_for(snap.events, ids)
    return {
        "type": "snapshot",
        "generated": snap.generated.isoformat() if snap.generated else None,
        "running": snap.running,
        "error": snap.error,
        "events": view,
        "total": len(snap.events),
        **_state(live),
    }, view


@router.websocket("/ws/conjunctions")
async def ws_conjunctions(websocket: WebSocket) -> None:
    """Push the live conjunction screen.

    The client sends ``{"norad_ids": [...] | null}`` (within 2 s, else it gets the whole
    screen). The server answers with a snapshot, then an update after every finished
    screen: new, changed and cleared events against what this client was last sent.
    A failed screen sends its error with no changes; the last good events stand. A new
    ``norad_ids`` message at any time gets a fresh snapshot.
    """
    await websocket.accept()
    ids: set[int] | None = None
    try:
        first = await asyncio.wait_for(websocket.receive_json(), timeout=SUBSCRIBE_WAIT_S)
        if isinstance(first, dict):
            ids = parse_ws_subscription(first.get("norad_ids"))
    except TimeoutError:
        pass
    except WebSocketDisconnect:
        return
    except Exception:
        # Unreadable JSON: treat it as no subscription.
        pass

    live = get_live_screen()
    if live is None:
        message, _ = _snapshot_message(None, ids)
        with contextlib.suppress(Exception):
            await websocket.send_json(message)
            await websocket.close()
        return

    queue = live.subscribe()
    receiver: asyncio.Task[Any] | None = None
    getter: asyncio.Task[dict] | None = None
    try:
        message, view = _snapshot_message(live, ids)
        await websocket.send_json(message)
        receiver = asyncio.create_task(websocket.receive_json())
        getter = asyncio.create_task(queue.get())
        while True:
            done, _ = await asyncio.wait(
                {receiver, getter}, return_when=asyncio.FIRST_COMPLETED
            )
            if receiver in done:
                try:
                    incoming = receiver.result()
                except WebSocketDisconnect:
                    break
                except Exception:
                    incoming = None
                    # A closed socket raises on every further read.
                    if websocket.client_state.name != "CONNECTED":
                        break
                if isinstance(incoming, dict) and "norad_ids" in incoming:
                    ids = parse_ws_subscription(incoming.get("norad_ids"))
                    message, view = _snapshot_message(live, ids)
                    await websocket.send_json(message)
                receiver = asyncio.create_task(websocket.receive_json())
            if getter in done:
                published = getter.result()
                current = filter_for(published.get("events", []), ids)
                diff = diff_events(view, current)
                view = current
                await websocket.send_json({
                    "type": "update",
                    "generated": published.get("generated"),
                    "error": published.get("error"),
                    "total": len(published.get("events", [])),
                    **diff,
                })
                getter = asyncio.create_task(queue.get())
    except WebSocketDisconnect:
        pass
    finally:
        live.unsubscribe(queue)
        for task in (receiver, getter):
            if task is not None and not task.done():
                task.cancel()
                with contextlib.suppress(BaseException):
                    await task


@router.get(
    "/api/live-screen",
    tags=["WorldView"],
    summary="The last live conjunction screen, without a socket",
)
def live_screen_status(
    norad_ids: str | None = Query(
        default=None, description="Comma-separated NORAD ids; events touching any of them"
    ),
    limit: int = Query(default=200, ge=1, le=1000),
) -> dict[str, Any]:
    """The live screen's state and its most urgent events (or those touching ``norad_ids``)."""
    ids: set[int] | None = None
    if norad_ids:
        ids = parse_ws_subscription(norad_ids.split(","))
    live = get_live_screen()
    if live is None:
        return {"generated": None, "running": False, "error": None, "count": 0,
                "events": [], "last_seconds": None, **_state(None)}
    snap = live.snapshot()
    events = filter_for(snap.events, ids, limit=limit)
    return {
        "generated": snap.generated.isoformat() if snap.generated else None,
        "running": snap.running,
        "error": snap.error,
        "count": len(snap.events),
        "events": events,
        "last_seconds": live.last_seconds,
        **_state(live),
    }


@router.post(
    "/api/live-screen/run",
    tags=["WorldView"],
    summary="Start a live conjunction screen now",
    status_code=202,
)
async def live_screen_run() -> dict[str, Any]:
    """Start one whole-catalog screen in the background; its result is pushed as usual."""
    live = get_live_screen()
    if live is None:
        raise HTTPException(
            status_code=503, detail="The live screen is off on this server (SDA_LIVE_SCREEN=0)."
        )
    if live.snapshot().running:
        raise HTTPException(
            status_code=409, detail="A screen is already running; its result will be pushed."
        )
    livescreen.kick(live)
    return {"started": True, **_state(live)}
