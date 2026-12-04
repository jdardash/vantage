"""The owner's assistant: Claude Code on the owner's own plan, driving the globe.

Endpoints:

* ``POST /mcp``                   this app's tools over MCP (streamable HTTP, JSON answers),
                                  for the Claude Code child that ``run_turn`` starts. It needs
                                  the per-process bearer secret and a loopback, owner-only
                                  request; the secret exists only in this process and in the
                                  child's temporary MCP config.
* ``GET  /api/assistant/status``  whether the assistant can answer, for the owner only.
* ``POST /api/assistant/chat``    one question, answered by Claude with the app's tools.

Trust boundaries, all enforced here or in :mod:`sda.owner_gate`:

* Everything except the status answer is refused unless ``owner_check`` passes: loopback
  peer, loopback ``Host``, no proxy headers, same-origin browser requests only.
* ``/mcp`` additionally needs ``Authorization: Bearer <MCP_SECRET>``, compared in constant
  time. The secret is never logged, never returned, never placed in a URL.
* The child gets no built-in tools (no shell, no file access); see
  :func:`sda.claudecode.build_argv`. Through ``/mcp`` it reaches only the tools
  ``GET /agent/tools`` already publishes, and the one client tool (fly_to) is re-validated
  here before it reaches the browser as an action.
* ``/mcp`` also lists the assistant-only tools of :mod:`sda.assistant_tools` (Task A4):
  set_layer, set_basemap, set_time and look become actions only after the same
  re-validation; search_place, nearby, directions, wiki_nearby and find_layers read the
  free sources the globe already uses. None of them exists outside this owner-only route.

``sda.agent`` is imported, never edited (ruling R11).
"""

from __future__ import annotations

import base64
import binascii
import hmac
import json
import logging
import os
import re
import secrets
import threading
from collections import OrderedDict
from typing import Any

from fastapi import APIRouter, Depends, HTTPException, Request, Response
from fastapi.concurrency import run_in_threadpool
from fastapi.responses import JSONResponse
from pydantic import BaseModel, Field

from sda import assistant_tools, mcp_server
from sda.agent import SYSTEM_PROMPT, ToolContext, execute_tool
from sda.claudecode import (
    NOT_SIGNED_IN_MESSAGE,
    OVERAGE_MESSAGE,
    PLAN_LIMIT_MESSAGE,
    ClaudeCodeUnavailable,
    PlanLimitError,
    Turn,
    TurnFailed,
    TurnTimeout,
    probe,
    run_turn,
)
from sda.owner_gate import REFUSAL, owner_check, require_owner
from sda.tle_store import TLEStore

logger = logging.getLogger(__name__)

router = APIRouter(tags=["Assistant"])

#: Made once per process. Only this module and the child's temp MCP config hold it.
MCP_SECRET = secrets.token_urlsafe(32)
_EXPECTED_AUTH = ("Bearer " + MCP_SECRET).encode("ascii")

BACKEND = "claude-code"
DEFAULT_MODEL = "sonnet"
TURN_TIMEOUT_S = 120.0
MAX_MESSAGE_CHARS = 4000
MAX_IMAGE_CHARS = 2_000_000
MAX_MCP_BODY_BYTES = 1_000_000
MAX_SESSIONS = 64
MAX_EXCHANGES = 10

BUSY_MESSAGE = "The assistant is answering another question; ask again in a moment."
FAILED_MESSAGE = "The assistant could not answer that question; ask again."

#: The agent's own prompt plus the two sentences the globe needs.
ASSISTANT_SYSTEM_PROMPT = (
    SYSTEM_PROMPT
    + "\n\nThe last line of each question, starting \"Camera:\", describes what the user is "
    "looking at on the globe: latitude, longitude, camera height, heading, pitch and the "
    "simulation time. An attached image is a screenshot of the globe as the user sees it. "
    "Rule 1 covers orbital numbers; general facts about places on Earth may come from "
    "your own knowledge, said plainly as such."
)
ASSISTANT_SYSTEM_PROMPT += "\n\n" + assistant_tools.SYSTEM_NOTE

_MCP_PREFIX = "mcp__vantage__"
_IMAGE_RE = re.compile(r"^data:image/(jpeg|png);base64,([A-Za-z0-9+/]*={0,2})$")
_SESSION_RE = r"^[A-Za-z0-9_-]{1,64}$"

#: One turn at a time per process: one child, one plan, one answer.
_turn_lock = threading.Lock()
_sessions_lock = threading.Lock()
#: session id -> list of (question, reply), newest last.
_sessions: OrderedDict[str, list[tuple[str, str]]] = OrderedDict()


# --- helpers --------------------------------------------------------------------------

def _live_store() -> TLEStore:
    """The running app's catalog (imported late: sda.api imports this module)."""
    from sda.api import store

    return store


def _tool_context() -> ToolContext:
    return ToolContext(store=_live_store())


def _model() -> str:
    return os.environ.get("SDA_ASSISTANT_MODEL", "").strip() or DEFAULT_MODEL


def owner_refusal(request: Request) -> str | None:
    """Dependency for the status route: None for the owner, else REFUSAL (never raises)."""
    client = request.client
    return owner_check(client.host if client else None, request.headers)


def require_mcp_secret(request: Request) -> None:
    """401 unless the request carries the per-process bearer secret."""
    given = request.headers.get("authorization", "").encode("latin-1", "replace")
    if not hmac.compare_digest(given, _EXPECTED_AUTH):
        raise HTTPException(status_code=401, detail="Unauthorized")


def _mcp_url(request: Request) -> str:
    """Where the child reaches /mcp: this server's own loopback socket, never the Host header."""
    server = request.scope.get("server") or ("127.0.0.1", 8000)
    host, port = server[0], server[1]
    loop_host = "[::1]" if host == "::1" else "127.0.0.1"
    return f"http://{loop_host}:{int(port)}/mcp"


def clear_sessions() -> int:
    """Forget every conversation. Returns how many were dropped."""
    with _sessions_lock:
        count = len(_sessions)
        _sessions.clear()
    return count


def _history(session_id: str) -> list[tuple[str, str]]:
    with _sessions_lock:
        return list(_sessions.get(session_id, []))


def _remember(session_id: str, question: str, reply: str) -> None:
    with _sessions_lock:
        exchanges = _sessions.get(session_id, [])
        exchanges = [*exchanges, (question, reply)][-MAX_EXCHANGES:]
        _sessions[session_id] = exchanges
        _sessions.move_to_end(session_id)
        while len(_sessions) > MAX_SESSIONS:
            _sessions.popitem(last=False)


# --- payloads -------------------------------------------------------------------------

class ViewContext(BaseModel):
    """What the user is looking at when they ask."""

    lat: float = Field(ge=-90.0, le=90.0)
    lon: float = Field(ge=-360.0, le=360.0)
    height_m: float = Field(ge=-1000.0, le=1.0e9)
    heading_deg: float = Field(ge=-720.0, le=720.0)
    pitch_deg: float = Field(ge=-180.0, le=180.0)
    time_iso: str = Field(max_length=64)


class AssistantChatRequest(BaseModel):
    message: str = Field(min_length=1, max_length=MAX_MESSAGE_CHARS)
    session_id: str | None = Field(default=None, pattern=_SESSION_RE)
    view: ViewContext | None = None
    image: str | None = Field(
        default=None,
        max_length=MAX_IMAGE_CHARS,
        description="A data:image/jpeg;base64, or data:image/png;base64, URL of the globe.",
    )


class TraceEntry(BaseModel):
    tool: str
    input: dict[str, Any]
    ok: bool


class AssistantChatResponse(BaseModel):
    reply: str
    actions: list[dict[str, Any]] = Field(default_factory=list)
    trace: list[TraceEntry] = Field(default_factory=list)
    session_id: str
    model: str


class AssistantStatus(BaseModel):
    available: bool
    backend: str | None
    reason: str


# --- turn assembly --------------------------------------------------------------------

def _clean(text: str) -> str:
    """One line: the transcript format is line-based."""
    return " ".join(text.split())


def _camera_line(view: ViewContext) -> str:
    return (
        f"Camera: lat {view.lat:.5f}, lon {view.lon:.5f}, height {view.height_m:.0f} m, "
        f"heading {view.heading_deg:.1f}, pitch {view.pitch_deg:.1f}, "
        f"sim time {_clean(view.time_iso)}"
    )


def _question_text(
    message: str, history: list[tuple[str, str]], view: ViewContext | None
) -> str:
    lines: list[str] = []
    if history:
        lines.append("Earlier in this conversation:")
        for question, reply in history:
            lines.append("User: " + _clean(question))
            lines.append("Assistant: " + _clean(reply))
        lines.append("")
    lines.append("User: " + message.strip())
    if view is not None:
        lines.append(_camera_line(view))
    return "\n".join(lines)


def _image_block(image: str) -> dict[str, Any]:
    match = _IMAGE_RE.match(image)
    if match is None:
        raise HTTPException(
            status_code=422,
            detail="The image must be a data:image/jpeg;base64, or data:image/png;base64, URL.",
        )
    data = match.group(2)
    try:
        base64.b64decode(data, validate=True)
    except (binascii.Error, ValueError) as exc:
        raise HTTPException(status_code=422, detail="The image is not valid base64.") from exc
    return {
        "type": "image",
        "source": {"type": "base64", "media_type": "image/" + match.group(1), "data": data},
    }


def _short_name(name: str) -> str:
    return name[len(_MCP_PREFIX):] if name.startswith(_MCP_PREFIX) else name


def _actions_and_trace(
    turn: Turn, ctx: ToolContext
) -> tuple[list[dict[str, Any]], list[TraceEntry]]:
    errors = {r.get("tool_use_id"): bool(r.get("is_error")) for r in turn.tool_results}
    actions: list[dict[str, Any]] = []
    trace: list[TraceEntry] = []
    for use in turn.tool_uses:
        name = str(use.get("name") or "")
        raw = use.get("input")
        arguments: dict[str, Any] = raw if isinstance(raw, dict) else {}
        ok = not errors.get(use.get("id"), False)
        if name.endswith("fly_to"):
            # The model's arguments are re-validated here; only a clean action reaches
            # the browser, whatever the child reported.
            invocation = execute_tool("fly_to", dict(arguments), ctx)
            ok = invocation.ok
            if invocation.ok and isinstance(invocation.result, dict):
                action = invocation.result.get("client_action")
                if isinstance(action, dict):
                    actions.append(action)
        elif _short_name(name) in assistant_tools.TOOL_NAMES:
            extra, ok = assistant_tools.action_for(_short_name(name), dict(arguments), ok)
            if extra is not None:
                actions.append(extra)
        trace.append(TraceEntry(tool=_short_name(name), input=dict(arguments), ok=ok))
    return actions, trace


# --- MCP over HTTP --------------------------------------------------------------------

def _mcp_answer(message: Any) -> dict[str, Any] | None:
    mcp_server.set_context(_tool_context())
    return assistant_tools.handle(message, mcp_server.handle_message)


@router.post(
    "/mcp",
    summary="This app's tools over MCP for the owner's Claude Code child (bearer secret)",
    dependencies=[Depends(require_mcp_secret), Depends(require_owner)],
    include_in_schema=False,
)
async def mcp_endpoint(request: Request) -> Response:
    """One JSON-RPC message (or a batch) in, its answer out as application/json."""
    body = await request.body()
    if len(body) > MAX_MCP_BODY_BYTES:
        raise HTTPException(status_code=413, detail="Request too large")
    try:
        message = json.loads(body)
    except ValueError:
        return JSONResponse(
            status_code=400,
            content={"jsonrpc": "2.0", "id": None,
                     "error": {"code": mcp_server.PARSE_ERROR, "message": "invalid JSON"}},
        )

    # Tools can take seconds (a conjunction screen); keep the event loop free.
    if isinstance(message, list):
        batch = await run_in_threadpool(lambda: [_mcp_answer(m) for m in message])
        answers = [a for a in batch if a is not None]
        if not answers:
            return Response(status_code=202)
        return JSONResponse(answers)

    answer = await run_in_threadpool(_mcp_answer, message)
    if answer is None:
        return Response(status_code=202)
    return JSONResponse(answer)


# --- assistant routes -----------------------------------------------------------------

@router.get(
    "/api/assistant/status",
    response_model=AssistantStatus,
    summary="Whether the owner's Claude assistant can answer on this computer",
)
def assistant_status(refusal: str | None = Depends(owner_refusal)) -> AssistantStatus:
    """For anyone but the owner the answer is the refusal, with no backend named."""
    if refusal is not None:
        return AssistantStatus(available=False, backend=None, reason=REFUSAL)
    found = probe()
    if not found.get("cli"):
        return AssistantStatus(available=False, backend=BACKEND, reason=NOT_SIGNED_IN_MESSAGE)
    return AssistantStatus(available=True, backend=BACKEND, reason="")


@router.post(
    "/api/assistant/chat",
    response_model=AssistantChatResponse,
    summary="Ask the owner's Claude about the globe; it may fly the view",
    dependencies=[Depends(require_owner)],
)
def assistant_chat(body: AssistantChatRequest, request: Request) -> AssistantChatResponse:
    """One question, one Claude Code turn on the owner's plan, the app's tools over MCP.

    Runs in the threadpool: the child calls back into ``/mcp`` on this same server while
    the turn is open, so the event loop must stay free.
    """
    content: list[dict[str, Any]] = []
    if body.image is not None:
        content.append(_image_block(body.image))

    if not probe().get("cli"):
        raise HTTPException(status_code=503, detail=NOT_SIGNED_IN_MESSAGE)

    if not _turn_lock.acquire(blocking=False):
        raise HTTPException(status_code=429, detail=BUSY_MESSAGE)
    try:
        session_id = body.session_id or secrets.token_hex(16)
        text = _question_text(body.message, _history(session_id), body.view)
        content.insert(0, {"type": "text", "text": text})
        model = _model()
        try:
            turn = run_turn(
                content,
                model=model,
                system=ASSISTANT_SYSTEM_PROMPT,
                mcp_url=_mcp_url(request),
                mcp_secret=MCP_SECRET,
                timeout_s=TURN_TIMEOUT_S,
            )
        except PlanLimitError as exc:
            # The overage sentence says one request may be billed; anything else is
            # the plain limit sentence.
            detail = OVERAGE_MESSAGE if str(exc) == OVERAGE_MESSAGE else PLAN_LIMIT_MESSAGE
            raise HTTPException(status_code=503, detail=detail) from exc
        except ClaudeCodeUnavailable as exc:
            raise HTTPException(status_code=503, detail=NOT_SIGNED_IN_MESSAGE) from exc
        except TurnTimeout as exc:
            raise HTTPException(status_code=504, detail=str(exc)) from exc
        except TurnFailed as exc:
            raise HTTPException(status_code=503, detail=str(exc)) from exc
        except Exception as exc:
            # Type name only: nothing from the turn, its config or its secret is logged.
            logger.warning("assistant turn failed: %s", type(exc).__name__)
            raise HTTPException(status_code=503, detail=FAILED_MESSAGE) from exc

        actions, trace = _actions_and_trace(turn, _tool_context())
        reply = turn.text
        _remember(session_id, body.message, reply)
        return AssistantChatResponse(
            reply=reply,
            actions=actions,
            trace=trace,
            session_id=session_id,
            model=turn.model or model,
        )
    finally:
        _turn_lock.release()
