"""The owner's assistant route and its MCP endpoint (Task A2).

TestClient's peer is "testclient", which owner_check refuses, so owner cases override
the owner dependencies; refusal cases leave them in place. Claude Code never runs:
run_turn and probe are replaced.
"""

from __future__ import annotations

from typing import Any

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

from sda import assistant_tools, mcp_server
from sda.claudecode import OVERAGE_MESSAGE, PlanLimitError, Turn, TurnFailed, TurnTimeout
from sda.demo_tles import DEMO_TLE_TEXT
from sda.owner_gate import REFUSAL, require_owner
from sda.routes import agent as agent_routes
from sda.routes import assistant
from sda.tle_store import TLEStore


@pytest.fixture
def demo_store() -> TLEStore:
    store = TLEStore()
    store.load_from_text(DEMO_TLE_TEXT)
    return store


@pytest.fixture
def app(monkeypatch: pytest.MonkeyPatch, demo_store: TLEStore) -> FastAPI:
    monkeypatch.setattr(assistant, "_live_store", lambda: demo_store)
    monkeypatch.setattr(assistant, "probe", lambda: {"cli": True, "version": "2.1.0"})
    assistant.clear_sessions()
    application = FastAPI()
    application.include_router(assistant.router)
    application.include_router(agent_routes.router)
    yield application
    assistant.clear_sessions()
    mcp_server.set_context(None)


@pytest.fixture
def client(app: FastAPI) -> TestClient:
    return TestClient(app)


@pytest.fixture
def owner(app: FastAPI) -> TestClient:
    app.dependency_overrides[require_owner] = lambda: None
    app.dependency_overrides[assistant.owner_refusal] = lambda: None
    return TestClient(app)


def _auth() -> dict[str, str]:
    return {"Authorization": "Bearer " + assistant.MCP_SECRET}


def _fake_turn(monkeypatch: pytest.MonkeyPatch, turn: Turn | Exception) -> list[dict[str, Any]]:
    calls: list[dict[str, Any]] = []

    def fake(content: list[dict[str, Any]], **kwargs: Any) -> Turn:
        calls.append({"content": content, **kwargs})
        if isinstance(turn, Exception):
            raise turn
        return turn

    monkeypatch.setattr(assistant, "run_turn", fake)
    return calls


# --- /mcp ------------------------------------------------------------------------------

def test_mcp_needs_the_secret(owner: TestClient) -> None:
    body = {"jsonrpc": "2.0", "id": 1, "method": "tools/list"}
    assert owner.post("/mcp", json=body).status_code == 401
    wrong = {"Authorization": "Bearer " + "x" * len(assistant.MCP_SECRET)}
    assert owner.post("/mcp", json=body, headers=wrong).status_code == 401
    bare = {"Authorization": assistant.MCP_SECRET}
    assert owner.post("/mcp", json=body, headers=bare).status_code == 401


def test_mcp_with_secret_still_refuses_others(client: TestClient) -> None:
    body = {"jsonrpc": "2.0", "id": 1, "method": "tools/list"}
    response = client.post("/mcp", json=body, headers=_auth())
    assert response.status_code == 403
    assert response.json()["detail"] == REFUSAL


def test_mcp_tools_list(owner: TestClient) -> None:
    response = owner.post(
        "/mcp", json={"jsonrpc": "2.0", "id": 7, "method": "tools/list"}, headers=_auth()
    )
    assert response.status_code == 200
    assert response.headers["content-type"].startswith("application/json")
    names = {tool["name"] for tool in response.json()["result"]["tools"]}
    published = {tool["name"] for tool in owner.get("/agent/tools").json()["tools"]}
    # The agent's tools plus the assistant-only ones (Task A4, sda.assistant_tools).
    assert names == published | set(assistant_tools.TOOL_NAMES)
    assert "fly_to" in names


def test_mcp_tools_call_uses_the_live_catalog(owner: TestClient, demo_store: TLEStore) -> None:
    body = {"jsonrpc": "2.0", "id": 2, "method": "tools/call",
            "params": {"name": "list_satellites", "arguments": {"limit": 3}}}
    response = owner.post("/mcp", json=body, headers=_auth())
    assert response.status_code == 200
    result = response.json()["result"]
    assert result["isError"] is False
    assert mcp_server.get_context().store is demo_store


def test_mcp_notification_is_202(owner: TestClient) -> None:
    response = owner.post(
        "/mcp", json={"jsonrpc": "2.0", "method": "notifications/initialized"}, headers=_auth()
    )
    assert response.status_code == 202
    assert response.content == b""


def test_mcp_get_is_405(owner: TestClient) -> None:
    assert owner.get("/mcp", headers=_auth()).status_code == 405


def test_mcp_bad_json_is_a_parse_error(owner: TestClient) -> None:
    response = owner.post("/mcp", content=b"{not json", headers=_auth())
    assert response.status_code == 400
    assert response.json()["error"]["code"] == mcp_server.PARSE_ERROR


def test_secret_never_in_a_response(
    owner: TestClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    _fake_turn(monkeypatch, Turn(text="Hello."))
    bodies = [
        owner.get("/api/assistant/status").text,
        owner.post("/api/assistant/chat", json={"message": "hi"}).text,
        owner.post("/mcp", json={"jsonrpc": "2.0", "id": 1, "method": "initialize"},
                   headers=_auth()).text,
    ]
    assert all(assistant.MCP_SECRET not in body for body in bodies)


# --- status ----------------------------------------------------------------------------

def test_status_hides_backend_from_others(client: TestClient) -> None:
    response = client.get("/api/assistant/status")
    assert response.status_code == 200
    assert response.json() == {"available": False, "backend": None, "reason": REFUSAL}


def test_status_for_the_owner(
    owner: TestClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    assert owner.get("/api/assistant/status").json() == {
        "available": True, "backend": "claude-code", "reason": ""}
    monkeypatch.setattr(assistant, "probe", lambda: {"cli": False, "version": ""})
    body = owner.get("/api/assistant/status").json()
    assert body["available"] is False
    assert body["reason"] == "Claude Code is not installed or not signed in on this computer."


# --- chat ------------------------------------------------------------------------------

def test_chat_refuses_others(client: TestClient, monkeypatch: pytest.MonkeyPatch) -> None:
    calls = _fake_turn(monkeypatch, Turn(text="never"))
    response = client.post("/api/assistant/chat", json={"message": "hi"})
    assert response.status_code == 403
    assert response.json()["detail"] == REFUSAL
    assert calls == []


def test_chat_maps_fly_to(
    owner: TestClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    turn = Turn(
        text="Kano is the second largest city in Nigeria.",
        tool_uses=[{"id": "tu1", "name": "mcp__vantage__fly_to",
                    "input": {"latitude_deg": 12.0095, "longitude_deg": 8.5872}}],
        tool_results=[{"tool_use_id": "tu1", "is_error": False, "content": "{}"}],
        model="claude-sonnet",
    )
    calls = _fake_turn(monkeypatch, turn)
    response = owner.post("/api/assistant/chat", json={
        "message": "Fly me to Kano",
        "view": {"lat": 10.0, "lon": 7.0, "height_m": 465.0, "heading_deg": 12.0,
                 "pitch_deg": -30.0, "time_iso": "2026-11-23T10:00:00Z"},
    })
    assert response.status_code == 200
    body = response.json()
    assert body["reply"] == turn.text
    assert len(body["actions"]) == 1
    action = body["actions"][0]
    assert action["type"] == "fly_to"
    assert action["latitude_deg"] == pytest.approx(12.0095)
    assert action["longitude_deg"] == pytest.approx(8.5872)
    assert body["trace"] == [{"tool": "fly_to", "input": {"latitude_deg": 12.0095,
                                                          "longitude_deg": 8.5872}, "ok": True}]
    assert body["model"] == "claude-sonnet"
    assert body["session_id"]

    kwargs = calls[0]
    assert kwargs["mcp_secret"] == assistant.MCP_SECRET
    assert kwargs["mcp_url"].endswith("/mcp")
    assert kwargs["mcp_url"].startswith(("http://127.0.0.1:", "http://[::1]:"))
    assert kwargs["model"] == "sonnet"
    assert "Camera:" in kwargs["system"]
    text = kwargs["content"][0]["text"]
    assert text.splitlines()[-1].startswith("Camera: lat 10.00000, lon 7.00000, height 465 m")


def test_invalid_fly_to_is_not_an_action(
    owner: TestClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    turn = Turn(text="ok", tool_uses=[{"id": "a", "name": "mcp__vantage__fly_to",
                                       "input": {"latitude_deg": 12.0}}])
    _fake_turn(monkeypatch, turn)
    body = owner.post("/api/assistant/chat", json={"message": "go"}).json()
    assert body["actions"] == []
    assert body["trace"][0]["ok"] is False


def test_history_is_flattened_and_capped(
    owner: TestClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    calls = _fake_turn(monkeypatch, Turn(text="answer"))
    session = None
    for i in range(12):
        payload: dict[str, Any] = {"message": f"question {i}"}
        if session:
            payload["session_id"] = session
        session = owner.post("/api/assistant/chat", json=payload).json()["session_id"]
    text = calls[-1]["content"][0]["text"]
    assert "User: question 0\n" not in text
    assert "User: question 1\n" in text
    assert text.count("Assistant: answer") == 10
    assert text.splitlines()[-1] == "User: question 11"


def test_image_becomes_a_block(
    owner: TestClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    calls = _fake_turn(monkeypatch, Turn(text="A city."))
    response = owner.post("/api/assistant/chat", json={
        "message": "What am I looking at?", "image": "data:image/jpeg;base64,/9j/4AAQ"})
    assert response.status_code == 200
    blocks = calls[0]["content"]
    assert blocks[0]["type"] == "text"
    assert blocks[1] == {"type": "image", "source": {
        "type": "base64", "media_type": "image/jpeg", "data": "/9j/4AAQ"}}


def test_image_too_large_is_422(
    owner: TestClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    calls = _fake_turn(monkeypatch, Turn(text="never"))
    image = "data:image/jpeg;base64," + "A" * 2_000_000
    response = owner.post("/api/assistant/chat", json={"message": "look", "image": image})
    assert response.status_code == 422
    bad = owner.post("/api/assistant/chat", json={"message": "look",
                                                  "image": "data:image/gif;base64,AAAA"})
    assert bad.status_code == 422
    assert calls == []


def test_message_length_is_checked(owner: TestClient) -> None:
    assert owner.post("/api/assistant/chat", json={"message": ""}).status_code == 422
    assert owner.post("/api/assistant/chat", json={"message": "x" * 4001}).status_code == 422


def test_plan_limit_is_a_sentence(
    owner: TestClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    _fake_turn(monkeypatch, PlanLimitError("overage"))
    response = owner.post("/api/assistant/chat", json={"message": "hi"})
    assert response.status_code == 503
    assert "Nothing was charged" in response.json()["detail"]


def test_overage_is_a_sentence_that_does_not_promise_nothing_was_charged(
    owner: TestClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    _fake_turn(monkeypatch, PlanLimitError(OVERAGE_MESSAGE))
    response = owner.post("/api/assistant/chat", json={"message": "hi"})
    assert response.status_code == 503
    assert response.json()["detail"] == OVERAGE_MESSAGE
    assert "Nothing was charged" not in OVERAGE_MESSAGE


def test_turn_failures_are_sentences(
    owner: TestClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    _fake_turn(monkeypatch, TurnTimeout("Claude took too long to answer."))
    response = owner.post("/api/assistant/chat", json={"message": "hi"})
    assert response.status_code == 504
    assert response.json()["detail"].startswith("Claude took too long")

    _fake_turn(monkeypatch, TurnFailed("Claude's answer was cut off; ask again."))
    assert owner.post("/api/assistant/chat", json={"message": "hi"}).status_code == 503

    _fake_turn(monkeypatch, RuntimeError("boom with " + assistant.MCP_SECRET))
    response = owner.post("/api/assistant/chat", json={"message": "hi"})
    assert response.status_code == 503
    assert assistant.MCP_SECRET not in response.text


def test_missing_cli_is_503(
    owner: TestClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    calls = _fake_turn(monkeypatch, Turn(text="never"))
    monkeypatch.setattr(assistant, "probe", lambda: {"cli": False, "version": ""})
    response = owner.post("/api/assistant/chat", json={"message": "hi"})
    assert response.status_code == 503
    assert response.json()["detail"].startswith("Claude Code is not installed")
    assert calls == []


def test_one_turn_at_a_time(
    owner: TestClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    calls = _fake_turn(monkeypatch, Turn(text="never"))
    assert assistant._turn_lock.acquire(blocking=False)
    try:
        response = owner.post("/api/assistant/chat", json={"message": "hi"})
    finally:
        assistant._turn_lock.release()
    assert response.status_code == 429
    assert response.json()["detail"].startswith("The assistant is answering another question")
    assert calls == []


def test_model_from_env(
    owner: TestClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    calls = _fake_turn(monkeypatch, Turn(text="ok"))
    monkeypatch.setenv("SDA_ASSISTANT_MODEL", "haiku")
    body = owner.post("/api/assistant/chat", json={"message": "hi"}).json()
    assert calls[0]["model"] == "haiku"
    assert body["model"] == "haiku"


def test_registered_in_the_app() -> None:
    from sda.api import app as real_app

    real = TestClient(real_app)  # no lifespan: nothing is fetched
    assert real.get("/mcp").status_code == 405
    assert real.post("/mcp", json={}).status_code == 401
    assert real.get("/api/assistant/status").json()["reason"] == REFUSAL
    assert real.post("/api/assistant/chat", json={"message": "hi"}).status_code == 403
