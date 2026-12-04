"""Claude on the owner's own plan through the Claude Code CLI (src/sda/claudecode.py).

Offline: nothing here starts the real CLI. The fixture is one live turn captured
by hand on 2026-11-23 and trimmed (tests/data/claudecode_turn.jsonl).
"""

from __future__ import annotations

import json
import os
import re
import threading
from pathlib import Path
from typing import Any

import pytest

from sda import claudecode
from sda.claudecode import (
    PAID_KEY_VARS,
    SENSITIVE_VARS,
    ClaudeCodeUnavailable,
    PlanLimitError,
    Turn,
    TurnFailed,
    TurnTimeout,
    build_argv,
    check_quota,
    child_env,
    decode_turn,
    probe,
    run_turn,
)

DATA = Path(__file__).parent / "data"
FIXTURE = DATA / "claudecode_turn.jsonl"


@pytest.fixture(autouse=True)
def _no_path_scan(monkeypatch):
    """shutil.which walks PATH and PATHEXT on Windows; the fake spawns need no real path."""
    monkeypatch.setattr(claudecode, "_which", lambda name: None)


def _fixture_lines() -> list[str]:
    return FIXTURE.read_text(encoding="utf-8").splitlines()


# --- argv and environment ------------------------------------------------------


def test_argv_is_exact_and_never_bare():
    argv = build_argv("sonnet", "/tmp/sys.txt", "/tmp/mcp.json")
    assert argv == [
        "claude", "-p", "--input-format", "stream-json", "--output-format", "stream-json",
        "--verbose", "--model", "sonnet", "--system-prompt-file", "/tmp/sys.txt",
        "--tools", "", "--allowed-tools", "mcp__vantage", "--strict-mcp-config",
        "--mcp-config", "/tmp/mcp.json", "--setting-sources", "",
        "--settings", "{\"alwaysThinkingEnabled\":false}", "--no-session-persistence",
        "--disable-slash-commands",
    ]
    assert "--bare" not in argv
    assert "--dangerously-skip-permissions" not in argv
    assert build_argv("opus", "s", "m", cli="C:/bin/claude.exe")[0] == "C:/bin/claude.exe"


def test_child_env_strips_paid_and_sensitive_keys(monkeypatch):
    for name in (*PAID_KEY_VARS, *SENSITIVE_VARS):
        monkeypatch.setenv(name, "secret-value")
    monkeypatch.setenv("SDA_STORED_ANTHROPIC_API_KEY", "secret-value")
    monkeypatch.setenv("CLAUDE_CODE_USE_BEDROCK", "1")
    monkeypatch.setenv("PATH", os.environ.get("PATH", "") or "x")
    before = dict(os.environ)

    env = child_env()

    for name in (*PAID_KEY_VARS, *SENSITIVE_VARS, "SDA_STORED_ANTHROPIC_API_KEY",
                 "CLAUDE_CODE_USE_BEDROCK"):
        assert name not in env
    assert "secret-value" not in env.values()
    assert env.get("PATH") == os.environ.get("PATH")
    assert dict(os.environ) == before


def test_sensitive_vars_cover_every_launcher_key():
    launch_ps1 = Path(__file__).parent.parent / "scripts" / "launch.ps1"
    launcher = launch_ps1.read_text(encoding="utf-8")

    names = set(re.findall(r"@\{ Name = '([A-Z0-9_]+)'", launcher))
    assert names, "launch.ps1 key table not found"
    assert names <= set(SENSITIVE_VARS) | set(PAID_KEY_VARS)
    assert "OPENAI_API_KEY" in SENSITIVE_VARS
    assert PAID_KEY_VARS == ("ANTHROPIC_API_KEY", "ANTHROPIC_AUTH_TOKEN")


def test_child_env_matches_names_case_insensitively():
    env = child_env({"anthropic_api_key": "k", "Openai_Api_Key": "k", "PATH": "p"})
    assert env == {"PATH": "p"}


# --- quota ---------------------------------------------------------------------


def test_overage_refused():
    with pytest.raises(PlanLimitError):
        check_quota({"status": "allowed", "isUsingOverage": True})
    with pytest.raises(PlanLimitError):
        check_quota({"status": "rejected", "isUsingOverage": False})


def test_allowed_warning_serves():
    check_quota({"status": "allowed_warning", "isUsingOverage": False, "utilization": 0.9})
    check_quota({"status": "allowed"})


def test_plan_limit_message_says_nothing_charged():
    with pytest.raises(PlanLimitError, match="Nothing was charged"):
        check_quota({"status": "rejected"})


def test_overage_message_never_claims_nothing_was_charged():
    """The event follows a call already served, so overage may have billed that one call."""
    with pytest.raises(PlanLimitError) as caught:
        check_quota({"status": "allowed", "isUsingOverage": True})
    assert "Nothing was charged" not in str(caught.value)
    assert "may be billed as extra usage" in str(caught.value)


# --- decoding --------------------------------------------------------------------


def test_decode_turn_fixture():
    turn = decode_turn(_fixture_lines())
    assert isinstance(turn, Turn)
    assert turn.text.startswith("Flying to Kano now.")
    assert len(turn.tool_uses) == 1
    use = turn.tool_uses[0]
    assert set(use) == {"id", "name", "input"}
    assert use["name"] == "mcp__vantage__fly_to"
    assert use["input"]["latitude_deg"] == pytest.approx(12.0022)
    assert use["input"]["longitude_deg"] == pytest.approx(8.592)
    assert len(turn.tool_results) == 1
    result = turn.tool_results[0]
    assert result["tool_use_id"] == use["id"]
    assert result["is_error"] is False
    assert "client_action" in result["content"]
    assert turn.model == "claude-sonnet-5-5"
    assert turn.rate_limit is not None and turn.rate_limit["status"] == "allowed_warning"
    blob = json.dumps(turn.__dict__)
    assert "PRIVATE-REASONING" not in blob


def test_decode_turn_stops_at_result():
    lines = _fixture_lines()
    trailing = json.dumps({"type": "assistant", "message": {"content": [
        {"type": "text", "text": "AFTER-RESULT"}]}})
    turn = decode_turn([*lines, trailing])
    assert "AFTER-RESULT" not in turn.text


def test_decode_turn_overage_raises_as_soon_as_seen():
    seen: list[str] = []

    def lines():
        yield json.dumps({"type": "rate_limit_event",
                          "rate_limit_info": {"status": "allowed", "isUsingOverage": True}})
        seen.append("read past the event")
        yield json.dumps({"type": "result", "is_error": False, "result": "x"})

    with pytest.raises(PlanLimitError):
        decode_turn(lines())
    assert seen == []


def test_decode_turn_without_result_is_cut_off():
    with pytest.raises(TurnFailed):
        decode_turn(_fixture_lines()[:-1])


def test_decode_turn_auth_error_is_unavailable():
    lines = [
        json.dumps({"type": "assistant", "error": "authentication_failed", "message": {
            "content": [{"type": "text", "text": "Not logged in. Please run /login"}]}}),
        json.dumps({"type": "result", "is_error": True, "subtype": "success",
                    "result": "Not logged in. Please run /login"}),
    ]
    with pytest.raises(ClaudeCodeUnavailable):
        decode_turn(lines)


def test_decode_turn_other_error_is_a_sentence():
    lines = [json.dumps({"type": "result", "is_error": True, "subtype": "error_during_execution",
                         "result": "API Error: 529 overloaded"})]
    with pytest.raises(TurnFailed) as info:
        decode_turn(lines)
    assert str(info.value).endswith(".")
    assert not isinstance(info.value, ClaudeCodeUnavailable)


def test_decode_turn_skips_garbage_lines():
    turn = decode_turn(["", "not json", *_fixture_lines()])
    assert turn.text


# --- running a turn with a fake child ------------------------------------------


class _FakeStdin:
    def __init__(self) -> None:
        self.written: list[str] = []
        self.closed = False

    def write(self, text: str) -> int:
        self.written.append(text)
        return len(text)

    def flush(self) -> None:
        pass

    def close(self) -> None:
        self.closed = True


class _FakeProc:
    """Plays back stdout lines; `hang=True` blocks reading until killed."""

    def __init__(self, lines: list[str], hang: bool = False) -> None:
        self.stdin = _FakeStdin()
        self._lines = list(lines)
        self._hang = hang
        self._killed = threading.Event()
        self.killed = False
        self.returncode: int | None = None
        self.stdout = self._read()

    def _read(self):
        yield from (line + "\n" for line in self._lines)
        if self._hang:
            self._killed.wait(5)

    def poll(self) -> int | None:
        return self.returncode

    def kill(self) -> None:
        self.killed = True
        self.returncode = -9
        self._killed.set()

    def wait(self, timeout: float | None = None) -> int:
        if self.returncode is None:
            self.returncode = 0
        return self.returncode


class _Spawner:
    def __init__(self, proc: _FakeProc) -> None:
        self.proc = proc
        self.argv: list[str] = []
        self.kwargs: dict[str, Any] = {}
        self.seen_files: dict[str, str] = {}

    def __call__(self, argv, **kwargs):
        self.argv = list(argv)
        self.kwargs = kwargs
        sys_file = argv[argv.index("--system-prompt-file") + 1]
        mcp_file = argv[argv.index("--mcp-config") + 1]
        self.seen_files = {
            "system": Path(sys_file).read_text(encoding="utf-8"),
            "mcp": Path(mcp_file).read_text(encoding="utf-8"),
            "dir": str(Path(mcp_file).parent),
        }
        return self.proc


_CONTENT = [{"type": "text", "text": "Fly me to Kano, Nigeria."}]


def test_run_turn_deletes_secret_file(monkeypatch):
    monkeypatch.setenv("ANTHROPIC_API_KEY", "paid-key")
    spawn = _Spawner(_FakeProc(_fixture_lines()))
    turn = run_turn(_CONTENT, model="sonnet", system="SYSTEM PROMPT", mcp_url="http://127.0.0.1:8010/mcp",
                    mcp_secret="s3cret", spawn=spawn)
    assert turn.text.startswith("Flying to Kano")
    config = json.loads(spawn.seen_files["mcp"])
    assert config == {"mcpServers": {"vantage": {
        "type": "http", "url": "http://127.0.0.1:8010/mcp",
        "headers": {"Authorization": "Bearer s3cret"}}}}
    assert spawn.seen_files["system"] == "SYSTEM PROMPT"
    assert not Path(spawn.seen_files["dir"]).exists()
    assert "s3cret" not in " ".join(spawn.argv)
    assert "ANTHROPIC_API_KEY" not in spawn.kwargs["env"]
    assert "--bare" not in spawn.argv
    sent = json.loads("".join(spawn.proc.stdin.written))
    assert sent == {"type": "user", "message": {"role": "user", "content": _CONTENT}}
    assert spawn.proc.stdin.closed


def test_run_turn_timeout_kills_child():
    proc = _FakeProc(_fixture_lines()[:2], hang=True)
    spawn = _Spawner(proc)
    with pytest.raises(TurnTimeout):
        run_turn(_CONTENT, model="sonnet", system="s", mcp_url="http://127.0.0.1:8010/mcp",
                 mcp_secret="x", timeout_s=0.02, spawn=spawn)
    assert proc.killed
    assert not Path(spawn.seen_files["dir"]).exists()


def test_run_turn_deletes_files_when_decoding_fails():
    lines = [json.dumps({"type": "rate_limit_event", "rate_limit_info": {"status": "rejected"}})]
    spawn = _Spawner(_FakeProc(lines, hang=True))
    with pytest.raises(PlanLimitError):
        run_turn(_CONTENT, model="sonnet", system="s", mcp_url="http://127.0.0.1:8010/mcp",
                 mcp_secret="x", spawn=spawn)
    assert spawn.proc.killed
    assert not Path(spawn.seen_files["dir"]).exists()


def test_missing_cli_is_unavailable():
    made: list[str] = []

    def spawn(argv, **kwargs):
        made.append(str(Path(argv[argv.index("--mcp-config") + 1]).parent))
        raise FileNotFoundError(2, "not found")

    with pytest.raises(ClaudeCodeUnavailable):
        run_turn(_CONTENT, model="sonnet", system="s", mcp_url="http://127.0.0.1:8010/mcp",
                 mcp_secret="x", spawn=spawn)
    assert made and not Path(made[0]).exists()


def test_run_turn_rejects_unknown_blocks():
    with pytest.raises(ValueError):
        run_turn([{"type": "document", "source": {}}], model="sonnet", system="s",
                 mcp_url="http://127.0.0.1:8010/mcp", mcp_secret="x",
                 spawn=_Spawner(_FakeProc([])))


def test_run_turn_passes_an_image_block_through():
    source = {"type": "base64", "media_type": "image/jpeg", "data": "AAAA"}
    image = {"type": "image", "source": source}
    spawn = _Spawner(_FakeProc(_fixture_lines()))
    run_turn([*_CONTENT, image], model="sonnet", system="s", mcp_url="http://127.0.0.1:8010/mcp",
             mcp_secret="x", spawn=spawn)
    sent = json.loads("".join(spawn.proc.stdin.written))
    assert sent["message"]["content"][1] == image


# --- probe -----------------------------------------------------------------------


class _Done:
    def __init__(self, stdout: str, returncode: int = 0) -> None:
        self.stdout = stdout
        self.returncode = returncode


def test_probe_reports_version_and_caches(monkeypatch):
    calls: list[list[str]] = []

    def fake_run(argv, **kwargs):
        calls.append(list(argv))
        assert "ANTHROPIC_API_KEY" not in kwargs["env"]
        return _Done("2.1.328 (Claude Code)\n")

    monkeypatch.setenv("ANTHROPIC_API_KEY", "paid-key")
    monkeypatch.setattr(claudecode, "_which", lambda name: "C:/bin/claude.exe")
    monkeypatch.setattr(claudecode, "_run_cmd", fake_run)
    claudecode.clear_probe_cache()
    assert probe() == {"cli": True, "version": "2.1.328 (Claude Code)"}
    assert probe() == {"cli": True, "version": "2.1.328 (Claude Code)"}
    assert calls == [["C:/bin/claude.exe", "--version"]]
    claudecode.clear_probe_cache()


def test_probe_without_cli(monkeypatch):
    monkeypatch.setattr(claudecode, "_which", lambda name: None)
    claudecode.clear_probe_cache()
    assert probe("no-such-cli") == {"cli": False, "version": ""}
    claudecode.clear_probe_cache()


def test_probe_cli_that_fails(monkeypatch):
    def fake_run(argv, **kwargs):
        raise OSError("broken shim")

    monkeypatch.setattr(claudecode, "_which", lambda name: "C:/bin/claude.exe")
    monkeypatch.setattr(claudecode, "_run_cmd", fake_run)
    claudecode.clear_probe_cache()
    assert probe() == {"cli": False, "version": ""}
    claudecode.clear_probe_cache()


def test_probe_never_reads_credentials():
    source = Path(claudecode.__file__).read_text(encoding="utf-8")
    assert ".credentials" not in source
