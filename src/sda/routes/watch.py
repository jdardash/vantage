"""Watch lists, areas and alerts (static/js/watch.js, rules and loop in sda/watch.py).

* GET    /api/watch/rules              every rule, what is inside each, source health
* POST   /api/watch/rules              add a rule (422 with a sentence when it cannot be)
* DELETE /api/watch/rules/{rule_id}    remove a rule and what it held
* GET    /api/watch/events?since=      alerts after a sequence number, for the open page
* POST   /api/watch/run                evaluate now instead of waiting for the next minute

The page raises a browser notification for each new event. Webhooks go only to
the targets of ``sda.alerts`` (SDA_WEBHOOK_URLS) and only for rules created with
``webhook`` set. A rule naming an aircraft whose owner opted out of tracking (PIA
or LADD) is refused with 422.
"""

from __future__ import annotations

import time
from typing import Any

from fastapi import APIRouter, HTTPException, Query

from sda import watch

router = APIRouter(tags=["Watch"])

RUN_MIN_GAP_S = 10.0


def _known_aircraft() -> list[dict[str, Any]]:
    from sda import aviation

    return list(aviation.state().store.values())


def _summary(store: watch.WatchStore) -> dict[str, Any]:
    counts = store.inside_counts()
    rules = []
    for r in store.list_rules():
        rules.append({**r, "inside_count": counts.get(r["id"], 0),
                      "inside": store.inside_of(r["id"])[:50]})
    return {
        "rules": rules,
        "count": len(rules),
        "persistent": store.persistent,
        "storage_note": watch.FILE_NOTE if store.persistent else watch.MEMORY_NOTE,
        "error": store.error,
        "last_run": watch.iso(store.last_run) if store.last_run else None,
        "every_s": watch.EVAL_EVERY_S,
        "sources": store.sources,
        "limits": watch.LIMITS_NOTE,
        "credits": watch.CREDITS,
        "last_seq": store.seq,
    }


@router.get("/api/watch/rules", summary="Watch rules, what is inside each, and source health")
async def get_rules() -> dict[str, Any]:
    watch.ensure_loop()
    return _summary(watch.get_store())


@router.post("/api/watch/rules", status_code=201, summary="Add a watch rule")
async def add_rule(rule: watch.Rule) -> dict[str, Any]:
    """Any number of rules. A private aircraft's identity is refused with 422."""
    watch.ensure_loop()
    try:
        made = watch.make_rule(rule)
        watch.check_not_private(made, _known_aircraft())
    except ValueError as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from exc
    return watch.get_store().add_rule(made)


@router.delete("/api/watch/rules/{rule_id}", summary="Remove a watch rule")
async def delete_rule(rule_id: str) -> dict[str, Any]:
    if not watch.get_store().delete_rule(rule_id):
        raise HTTPException(status_code=404, detail="No watch rule has that id.")
    return {"deleted": rule_id}


@router.get("/api/watch/events", summary="Watch alerts after a sequence number")
async def get_events(
    since: int = Query(default=0, ge=0, description="Last sequence number already seen"),
    limit: int = Query(default=100, ge=1, le=500),
) -> dict[str, Any]:
    """Enter and leave (start and end) events, oldest first, each with a sentence."""
    watch.ensure_loop()
    store = watch.get_store()
    events = store.events_since(since, limit)
    return {
        "events": events,
        "count": len(events),
        "last_seq": store.seq,
        "last_run": watch.iso(store.last_run) if store.last_run else None,
        "server_time": watch.iso(time.time()),
    }


@router.post("/api/watch/run", summary="Evaluate every watch rule now")
async def run_now() -> dict[str, Any]:
    """At most once every ten seconds; a sooner call answers with the last run."""
    store = watch.get_store()
    since = watch.seconds_since_run()
    fresh = since is not None and since < RUN_MIN_GAP_S
    events = [] if fresh else await watch.run_once(store)
    return {**_summary(store), "ran": not fresh, "events": events, "new_events": len(events)}
