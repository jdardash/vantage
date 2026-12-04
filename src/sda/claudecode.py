"""Claude on the owner's own subscription, through the Claude Code CLI.

The assistant answers with `claude -p`, signed in to the owner's Claude plan,
so a question costs plan allowance, not an API bill. Four properties carry
that, all taken from the owner's diakrisis project (core/claudecode.py and its
subscription-billed provider spec; see THIRD_PARTY.md):

- The paid-key variables (ANTHROPIC_API_KEY, ANTHROPIC_AUTH_TOKEN) are removed
  from the child's environment. With either present the CLI bills the key.
  The app's other keys are removed too, since the child has no use for them,
  and so are the switches that would send the CLI to a cloud provider's bill.
- `--bare` is never passed: its own help says auth becomes strictly an API key.
- Every rate_limit_event goes through check_quota, which stops the turn when
  the plan reports overage or is not serving. The CLI emits that event after
  the API has answered the call it describes, so the check reacts to a call
  already served: if the owner has paid extra usage turned on, the one call
  that first reports overage may be billed as extra usage before the turn
  stops; the child is killed as soon as the event is read. With extra usage
  off the plan refuses instead of billing, and nothing is charged.
- The child gets no built-in tools (`--tools ""`), no settings files, no MCP
  server but this app's own (`--strict-mcp-config`), and may call only those
  (`--allowed-tools mcp__vantage`). It cannot read or write files or run a shell.

The MCP secret and the system prompt are written to a fresh temporary
directory that is deleted when the turn ends, whatever the outcome. Nothing in
this module prints or logs a secret, and probe() runs only `claude --version`:
it never opens the CLI's credential store.
"""

from __future__ import annotations

import json
import os
import shutil
import subprocess
import sys
import tempfile
import threading
import time
from collections.abc import Callable, Iterable, Iterator, Mapping
from dataclasses import dataclass, field
from typing import Any

CLI_NAME = "claude"

#: Variables that switch the CLI from the subscription to metered API billing.
PAID_KEY_VARS = ("ANTHROPIC_API_KEY", "ANTHROPIC_AUTH_TOKEN")

#: Every key scripts/launch.ps1 manages, plus the other providers' keys and the
#: free keys later tasks add. The child is a model with tools; nothing it does
#: needs any of these, so none of them is one `env` away from its context.
SENSITIVE_VARS = (
    "GOOGLE_MAPS_API_KEY",
    "CESIUM_ION_TOKEN",
    "ANTHROPIC_API_KEY",
    "OPENAI_API_KEY",
    "GEMINI_API_KEY",
    "FIRMS_MAP_KEY",
    "AISSTREAM_API_KEY",
    "ADSBLOL_API_KEY",
    "ACLED_EMAIL",
    "ACLED_PASSWORD",
    "OPENSKY_CLIENT_ID",
    "OPENSKY_CLIENT_SECRET",
    "SDA_SPACETRACK_USER",
    "SDA_SPACETRACK_PASS",
    "SDA_WEBHOOK_URLS",
    "MAPILLARY_TOKEN",
    "TOMTOM_API_KEY",
    "LINZ_API_KEY",
    # An email or URL that reaches Josh; personal, so the agent never sees it.
    "SDA_CONTACT_URL",
)

#: Variables that would move the CLI's billing to a cloud account or another
#: endpoint, and the ones that retune its reasoning from outside this module.
_BILLING_SWITCH_VARS = (
    "CLAUDE_CODE_USE_BEDROCK",
    "CLAUDE_CODE_USE_VERTEX",
    "CLAUDE_CODE_USE_FOUNDRY",
    "ANTHROPIC_BASE_URL",
    "AWS_BEARER_TOKEN_BEDROCK",
)
_TUNING_VARS = ("CLAUDE_CODE_EFFORT_LEVEL", "MAX_THINKING_TOKENS")

#: launch.ps1 saves paid keys under SDA_STORED_<name>; a server started some
#: other way may still inherit them from the user environment.
_STORED_PREFIX = "SDA_STORED_"

#: Plan states in which a request is still served for free. allowed_warning is
#: the high-utilisation notice and still serves.
SERVING_STATUSES = frozenset({"allowed", "allowed_warning"})

_NO_THINKING = '{"alwaysThinkingEnabled":false}'
_MCP_SERVER = "vantage"

PROBE_TTL_S = 600.0
PROBE_TIMEOUT_S = 5.0

#: Windows: run the console-subsystem CLI without flashing a console window.
_CREATE_NO_WINDOW = 0x08000000

#: Indirection so tests replace them without touching the real CLI.
_which: Callable[[str], str | None] = shutil.which
_run_cmd: Callable[..., Any] = subprocess.run

PLAN_LIMIT_MESSAGE = (
    "Your Claude plan is at its limit, so the assistant is paused until it "
    "resets. Nothing was charged."
)
#: The plan answered on extra usage. The call that reported it was already served,
#: so "nothing was charged" would not be true.
OVERAGE_MESSAGE = (
    "Your Claude plan is at its limit and answered on extra usage, so the assistant "
    "stopped. The one request that reported it may be billed as extra usage; no "
    "further request was made."
)
NOT_SIGNED_IN_MESSAGE = "Claude Code is not installed or not signed in on this computer."
_TIMEOUT_MESSAGE = "Claude took too long to answer, so the question was stopped."
_UNREAD_MESSAGE = "Claude Code stopped before it read the question; ask again."


class PlanLimitError(RuntimeError):
    """The plan reported overage or stopped serving; the turn was not answered."""


class ClaudeCodeUnavailable(RuntimeError):
    """The CLI is missing, will not start, or is not signed in."""


class TurnFailed(RuntimeError):
    """The CLI ran but the turn did not finish. The message is a sentence for the user."""


class TurnTimeout(TurnFailed):
    """The turn ran past its deadline and the child was killed."""


@dataclass
class Turn:
    """One answered turn. Thinking is never kept."""

    text: str
    tool_uses: list[dict[str, Any]] = field(default_factory=list)
    tool_results: list[dict[str, Any]] = field(default_factory=list)
    model: str = ""
    rate_limit: dict[str, Any] | None = None


def _no_window_kwargs() -> dict[str, Any]:
    if sys.platform == "win32":
        return {"creationflags": _CREATE_NO_WINDOW}
    return {}


def child_env(base: Mapping[str, str] | None = None) -> dict[str, str]:
    """A copy of `base` (default os.environ) with every key the child must not hold.

    Never mutates os.environ: the parent may still need its own keys. Names are
    compared case-insensitively because Windows environment names are.
    """
    names = (*PAID_KEY_VARS, *SENSITIVE_VARS, *_BILLING_SWITCH_VARS, *_TUNING_VARS)
    strip = {name.upper() for name in names}
    source = os.environ if base is None else base
    return {
        name: value
        for name, value in source.items()
        if name.upper() not in strip and not name.upper().startswith(_STORED_PREFIX)
    }


def build_argv(
    model: str, system_file: str, mcp_config_file: str, cli: str = CLI_NAME
) -> list[str]:
    """The CLI invocation for one turn. Never `--bare`, which bills an API key."""
    return [
        cli, "-p",
        "--input-format", "stream-json",
        "--output-format", "stream-json",
        "--verbose",  # the CLI requires it for stream-json with -p
        "--model", model,
        "--system-prompt-file", system_file,
        "--tools", "",  # no built-in tools: no files, no shell, no web
        "--allowed-tools", "mcp__" + _MCP_SERVER,
        "--strict-mcp-config", "--mcp-config", mcp_config_file,
        "--setting-sources", "",  # ignore user, project and local settings
        "--settings", _NO_THINKING,
        "--no-session-persistence",
        "--disable-slash-commands",
    ]


def check_quota(info: Mapping[str, Any]) -> None:
    """Raise PlanLimitError when the plan reports overage or is not serving.

    The event describes a call the API has already answered, so an overage raised
    here ends the turn but cannot unbill that call.
    """
    if info.get("isUsingOverage"):
        raise PlanLimitError(OVERAGE_MESSAGE)
    if info.get("status") not in SERVING_STATUSES:
        raise PlanLimitError(PLAN_LIMIT_MESSAGE)


# --- decoding the CLI's stream ----------------------------------------------------

#: Phrases the CLI uses when it has no usable sign-in.
_AUTH_MARKERS = (
    "/login",
    "not logged in",
    "invalid api key",
    "authentication",
    "oauth token",
    "credit balance",
)
_LIMIT_MARKERS = ("usage limit", "hit your limit", "rate limit")


def _events(lines: Iterable[str]) -> Iterator[dict[str, Any]]:
    """JSON objects from the CLI's stdout, skipping blank or unparseable lines."""
    for line in lines:
        text = line.strip()
        if not text:
            continue
        try:
            event = json.loads(text)
        except ValueError:
            continue
        if isinstance(event, dict):
            yield event


def _blocks(event: Mapping[str, Any]) -> list[dict[str, Any]]:
    message = event.get("message")
    content = message.get("content") if isinstance(message, dict) else None
    if not isinstance(content, list):
        return []
    return [block for block in content if isinstance(block, dict)]


def _result_text(content: Any) -> str:
    """A tool_result's content as plain text."""
    if isinstance(content, str):
        return content
    if isinstance(content, list):
        return "\n".join(
            str(block.get("text", ""))
            for block in content
            if isinstance(block, dict) and block.get("type") == "text"
        )
    return ""


def _failed(event: Mapping[str, Any], auth_seen: bool) -> Exception:
    """The exception for an is_error result: a sentence, never the CLI's raw text."""
    text = event.get("result")
    lowered = text.lower() if isinstance(text, str) else ""
    if auth_seen or any(marker in lowered for marker in _AUTH_MARKERS):
        return ClaudeCodeUnavailable(NOT_SIGNED_IN_MESSAGE)
    if any(marker in lowered for marker in _LIMIT_MARKERS):
        return PlanLimitError(PLAN_LIMIT_MESSAGE)
    if event.get("stop_reason") == "refusal":
        return TurnFailed("Claude declined to answer that question.")
    return TurnFailed("Claude could not finish this answer; ask again in a moment.")


def decode_turn(lines: Iterable[str]) -> Turn:
    """Read one turn from the CLI's stream-json output, stopping at `result`.

    Keeps the assistant's text and tool_use blocks and the tool_result blocks
    the CLI reports back as a user message. Thinking blocks are dropped. A
    rate_limit_event is checked the moment it arrives, so an overage stops the
    read before another line is consumed and run_turn kills the child. A stream
    that ends without a result raises TurnFailed: the answer was cut off.
    """
    texts: list[str] = []
    tool_uses: list[dict[str, Any]] = []
    tool_results: list[dict[str, Any]] = []
    model = ""
    rate_limit: dict[str, Any] | None = None
    auth_seen = False

    for event in _events(lines):
        kind = event.get("type")
        if kind == "rate_limit_event":
            info = event.get("rate_limit_info")
            info = info if isinstance(info, dict) else {}
            check_quota(info)
            rate_limit = dict(info)
            continue
        if kind == "system" and event.get("subtype") == "init":
            model = model or str(event.get("model") or "")
            continue
        if event.get("parent_tool_use_id"):
            continue  # a sub-agent's traffic; this child has none, but never mix it in
        if kind == "assistant":
            if event.get("error") == "authentication_failed":
                auth_seen = True
            message = event.get("message")
            if isinstance(message, dict) and message.get("model"):
                model = str(message["model"])
            for block in _blocks(event):
                btype = block.get("type")
                if btype == "text" and not auth_seen:
                    text = str(block.get("text") or "").strip()
                    if text:
                        texts.append(text)
                elif btype == "tool_use":
                    args = block.get("input")
                    tool_uses.append({
                        "id": str(block.get("id") or ""),
                        "name": str(block.get("name") or ""),
                        "input": dict(args) if isinstance(args, dict) else {},
                    })
                # thinking and redacted_thinking blocks fall through and are dropped
            continue
        if kind == "user":
            for block in _blocks(event):
                if block.get("type") == "tool_result":
                    tool_results.append({
                        "tool_use_id": str(block.get("tool_use_id") or ""),
                        "is_error": bool(block.get("is_error", False)),
                        "content": _result_text(block.get("content")),
                    })
            continue
        if kind == "result":
            if event.get("is_error") or auth_seen:
                raise _failed(event, auth_seen)
            text = "\n\n".join(texts)
            if not text and isinstance(event.get("result"), str):
                text = event["result"].strip()
            return Turn(text=text, tool_uses=tool_uses, tool_results=tool_results,
                        model=model, rate_limit=rate_limit)

    raise TurnFailed("Claude's answer was cut off before it finished; ask again.")


# --- running one turn -------------------------------------------------------------

_BLOCK_TYPES = frozenset({"text", "image"})


def _check_content(content: list[dict[str, Any]]) -> None:
    if not isinstance(content, list) or not content:
        raise ValueError("content must be a non-empty list of Messages API blocks")
    for block in content:
        if not isinstance(block, dict) or block.get("type") not in _BLOCK_TYPES:
            raise ValueError("content blocks must be text or a base64 image")
        if block["type"] == "image":
            source = block.get("source")
            if not isinstance(source, dict) or source.get("type") != "base64":
                raise ValueError("an image block must carry base64 data")


def _terminate(proc: Any) -> None:
    """Kill the child if it is still running. Never raises; it runs in teardown."""
    try:
        if proc.poll() is None:
            proc.kill()
        proc.wait(timeout=5)
    except Exception:  # noqa: BLE001 - teardown must not hide the real error
        pass


def _remove_dir(path: str) -> None:
    """Delete the turn's temp directory, retrying briefly while a dying child lets go."""
    for _ in range(10):
        shutil.rmtree(path, ignore_errors=True)
        if not os.path.exists(path):
            return
        time.sleep(0.05)


def run_turn(
    content: list[dict[str, Any]],
    *,
    model: str,
    system: str,
    mcp_url: str,
    mcp_secret: str,
    timeout_s: float = 120.0,
    spawn: Callable[..., Any] = subprocess.Popen,
    cli: str = CLI_NAME,
) -> Turn:
    """Ask Claude one question on the owner's plan and return the decoded turn.

    `content` is a list of Messages API user blocks: text, and optionally one
    base64 image. The child reaches this app's tools only through `mcp_url`
    with `mcp_secret` as a bearer token, written to a config file in a fresh
    temp directory that is removed before this returns or raises.

    Raises ClaudeCodeUnavailable (CLI missing or not signed in), PlanLimitError
    (overage or the plan not serving), TurnTimeout (past `timeout_s`, child
    killed) or TurnFailed (any other unfinished turn).
    """
    _check_content(content)
    workdir = tempfile.mkdtemp(prefix="sda-claude-")
    proc: Any = None
    timer: threading.Timer | None = None
    timed_out = threading.Event()
    try:
        system_file = os.path.join(workdir, "system.txt")
        config_file = os.path.join(workdir, "mcp.json")
        with open(system_file, "w", encoding="utf-8") as handle:
            handle.write(system)
        config = {"mcpServers": {_MCP_SERVER: {
            "type": "http",
            "url": mcp_url,
            "headers": {"Authorization": "Bearer " + mcp_secret},
        }}}
        with open(config_file, "w", encoding="utf-8") as handle:
            json.dump(config, handle)

        exe = _which(cli) or cli
        argv = build_argv(model, system_file, config_file, cli=exe)
        try:
            proc = spawn(
                argv,
                stdin=subprocess.PIPE,
                stdout=subprocess.PIPE,
                stderr=subprocess.DEVNULL,
                text=True,
                encoding="utf-8",
                errors="replace",
                env=child_env(),
                cwd=workdir,
                **_no_window_kwargs(),
            )
        except OSError as exc:
            raise ClaudeCodeUnavailable(NOT_SIGNED_IN_MESSAGE) from exc

        def _expire() -> None:
            timed_out.set()
            _terminate(proc)

        # Armed before the write: a large screenshot fills the pipe, so the
        # write itself blocks until the child reads, and a hung child must
        # still be killed.
        timer = threading.Timer(timeout_s, _expire)
        timer.daemon = True
        timer.start()

        message = {"type": "user", "message": {"role": "user", "content": content}}
        try:
            proc.stdin.write(json.dumps(message) + "\n")
            proc.stdin.flush()
            proc.stdin.close()
        except (OSError, ValueError) as exc:
            if timed_out.is_set():
                raise TurnTimeout(_TIMEOUT_MESSAGE) from exc
            raise TurnFailed(_UNREAD_MESSAGE) from exc

        try:
            return decode_turn(proc.stdout)
        except TurnFailed as exc:
            if timed_out.is_set():
                raise TurnTimeout(_TIMEOUT_MESSAGE) from exc
            raise
    finally:
        if timer is not None:
            timer.cancel()
        if proc is not None:
            _terminate(proc)
        _remove_dir(workdir)


# --- probe ------------------------------------------------------------------------

_probe_cache: dict[str, tuple[float, dict[str, Any]]] = {}
_probe_lock = threading.Lock()


def clear_probe_cache() -> None:
    """Forget cached probe answers (tests, or after installing the CLI)."""
    with _probe_lock:
        _probe_cache.clear()


def probe(cli: str = CLI_NAME) -> dict[str, Any]:
    """{"cli": bool, "version": str}: is the CLI present and does it start.

    Runs only `<cli> --version`, cached for ten minutes. It cannot tell
    whether the CLI is signed in, because the only test of that is a question,
    which would spend the plan; a signed-out CLI surfaces as
    ClaudeCodeUnavailable from run_turn instead.
    """
    now = time.monotonic()
    with _probe_lock:
        hit = _probe_cache.get(cli)
        if hit is not None and now - hit[0] < PROBE_TTL_S:
            return dict(hit[1])

    answer: dict[str, Any] = {"cli": False, "version": ""}
    exe = _which(cli)
    if exe:
        try:
            done = _run_cmd(
                [exe, "--version"],
                capture_output=True,
                text=True,
                encoding="utf-8",
                errors="replace",
                timeout=PROBE_TIMEOUT_S,
                env=child_env(),
                **_no_window_kwargs(),
            )
        except (OSError, subprocess.SubprocessError):
            done = None
        if done is not None and done.returncode == 0:
            first = (done.stdout or "").strip().splitlines()
            answer = {"cli": True, "version": (first[0] if first else "")[:80]}

    with _probe_lock:
        _probe_cache[cli] = (now, answer)
    return dict(answer)
