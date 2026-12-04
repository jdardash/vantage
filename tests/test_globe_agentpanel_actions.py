"""The assistant panel's new hands (Task A4): set_layer, set_basemap, set_time, look and
show_route in static/js/agentpanel.js.

The responses come from the real route (sda.routes.assistant with run_turn replaced),
so the panel is checked against what the server sends. The Node harness and the fake
document are the ones in test_globe_agentpanel.py. Skips without Node.
"""

from __future__ import annotations

from typing import Any

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

from sda import assistant_tools, datalayers
from sda.claudecode import Turn
from sda.owner_gate import require_owner
from sda.routes import assistant
from tests.test_globe_agentpanel import NODE, _adom, _demo_store, afx, run_js

pytestmark = pytest.mark.skipif(NODE is None, reason="node is not installed")

__all__ = ["afx"]  # the shared fixture, imported for the DOM scenarios

POP = datalayers.search("population")[0]
ROUTE_ARGS = {"mode": "drive", "from": "Dhaka", "to": "Gazipur"}


def _answer(uses: list[tuple[str, dict[str, Any]]], text: str = "Done.") -> dict[str, Any]:
    """{status, body} from the real route for a turn that made these tool calls."""
    store = _demo_store()
    with pytest.MonkeyPatch.context() as mp:
        mp.setattr(assistant, "_live_store", lambda: store)
        mp.setattr(assistant, "probe", lambda: {"cli": True, "version": "2.1.0"})
        tool_uses = [{"id": f"t{i}", "name": "mcp__vantage__" + name, "input": args}
                     for i, (name, args) in enumerate(uses)]
        results = [{"tool_use_id": u["id"], "is_error": False} for u in tool_uses]
        turn = Turn(text=text, tool_uses=tool_uses, tool_results=results,
                    model="claude-haiku-4-5")
        mp.setattr(assistant, "run_turn", lambda content, **kw: turn)
        app = FastAPI()
        app.include_router(assistant.router)
        app.dependency_overrides[require_owner] = lambda: None
        res = TestClient(app).post("/api/assistant/chat", json={"message": "go"})
        assistant.clear_sessions()
    return {"status": res.status_code, "body": res.json()}


@pytest.fixture(scope="module")
def answers() -> dict[str, Any]:
    assistant_tools.clear_routes()
    assistant_tools._remember_route(assistant_tools._route_key(ROUTE_ARGS), {
        "type": "show_route", "mode": "drive",
        "from": {"name": "Dhaka, Bangladesh", "lat": 23.8103, "lon": 90.4125},
        "to": {"name": "Gazipur, Bangladesh", "lat": 23.9999, "lon": 90.4203}})
    out = {
        "all": _answer([("set_layer", {"id": POP}), ("set_layer", {"id": "quakes", "on": False}),
                        ("set_basemap", {"name": "hires"}),
                        ("set_time", {"iso": "2026-06-21T12:00:00Z"}),
                        ("directions", ROUTE_ARGS)]),
        "live": _answer([("set_time", {"iso": "live"})]),
        "look": _answer([("fly_to", {"latitude_deg": 23.81, "longitude_deg": 90.41}),
                         ("look", {})], "Let me look."),
        "seen": _answer([("look", {})], "I see Dhaka; looking again."),
    }
    assistant_tools.clear_routes()
    return out


def test_the_route_sends_the_actions_the_panel_knows(answers: dict[str, Any]) -> None:
    types = [a["type"] for a in answers["all"]["body"]["actions"]]
    assert types == ["set_layer", "set_layer", "set_basemap", "set_time", "show_route"]
    kept = run_js("""
        return P.extractActions(P.normalizeAssistantResponse(input.body)).map((a) => a.type);
    """, answers["all"])
    assert kept == types


def test_each_action_reads_as_one_line(answers: dict[str, Any]) -> None:
    out = run_js("""
        const r = P.normalizeAssistantResponse(input.all.body);
        const live = P.normalizeAssistantResponse(input.live.body);
        return P.extractActions(r).concat(P.extractActions(live), [{ type: 'look' }])
          .map(P.describeAnyAction);
    """, {"all": answers["all"], "live": answers["live"]})
    name = datalayers.get_layer(POP)["name"]
    assert out == [
        f"Layer on: {name}",
        "Layer off: quakes",
        "Basemap: Hi-res",
        "Time: 2026-06-21 12:00:00 UTC",
        "Route by drive: Dhaka to Gazipur",
        "Time: live",
        "Look at the view",
    ]


_FAKE_PAGE = """
  const calls = [];
  const boxes = { quakes: { checked: true }, flights: { checked: false } };
  const page = {
    dataLayers: { setLayer: function (id, on) { calls.push(['data', id, on]);
                                                return id !== 'gone'; } },
    layerBox: function (id) { return boxes[id] || null; },
    toggleLayer: function (id, on) { calls.push(['toggle', id, on]); },
    setBasemap: function (n) { calls.push(['basemap', n]); },
    goLive: function () { calls.push(['live']); },
    setClockDate: function (d) { calls.push(['clock', d.toISOString()]); },
    timeState: { live: true },
    updateTimeDisplay: function () { calls.push(['display']); },
    directions: {
      setEnabled: function (on) { calls.push(['dir-on', on]); },
      setMode: function (m) { calls.push(['dir-mode', m]); },
      setFrom: function (p) { calls.push(['dir-from', p.name, p.lat, p.lon]); return true; },
      setTo: function (p) { calls.push(['dir-to', p.name]); return true; },
      go: function () { calls.push(['dir-go']); }
    }
  };
"""


def test_page_actions_use_the_pages_own_functions(answers: dict[str, Any]) -> None:
    out = run_js(_FAKE_PAGE + """
        const r = P.normalizeAssistantResponse(input.body);
        const plans = P.extractActions(r).map((a) => P.applyPageAction(a, page));
        return { plans: plans.map((p) => p.ok), calls: calls,
                 live: page.timeState.live, boxes: boxes,
                 window: page.timeState.windowStart.toISOString() };
    """, answers["all"])
    assert out["plans"] == [True] * 5
    assert out["calls"] == [
        ["data", POP, True],
        ["toggle", "quakes", False],
        ["basemap", "hires"],
        ["clock", "2026-06-21T12:00:00.000Z"],
        ["display"],
        ["dir-on", True], ["dir-mode", "drive"],
        ["dir-from", "Dhaka, Bangladesh", 23.8103, 90.4125],
        ["dir-to", "Gazipur, Bangladesh"], ["dir-go"],
    ]
    assert out["live"] is False
    assert out["boxes"]["quakes"]["checked"] is False
    assert out["window"] == "2026-06-21T00:00:00.000Z"


def test_page_actions_that_cannot_happen_say_why() -> None:
    out = run_js(_FAKE_PAGE + """
        const go = (a, pg) => P.applyPageAction(a, pg === undefined ? page : pg);
        return {
          same: go({ type: 'set_layer', id: 'flights', on: false, kind: 'page' }),
          calls: calls.slice(),
          gone: go({ type: 'set_layer', id: 'gone', on: true, kind: 'data', name: 'Old map' }),
          nocat: go({ type: 'set_layer', id: 'x', kind: 'data' }, {}),
          nolayer: go({ type: 'set_layer', id: 'nope', kind: 'page' }, {}),
          live: go({ type: 'set_time', live: true }),
          badtime: go({ type: 'set_time', live: false, iso: 'soon' }),
          noroute: go({ type: 'show_route', from: { lat: 1, lon: 1 },
                        to: { lat: 2, lon: 2 } }, {}),
          badroute: go({ type: 'show_route', from: { lat: 100, lon: 1 }, to: {} }),
          garbage: go(null, null),
          throws: go({ type: 'set_basemap', name: 'x' }, { setBasemap: function () {
            throw new Error('boom'); } })
        };
    """)
    assert out["same"]["ok"] is True and out["calls"] == []   # already off: nothing toggled
    assert out["gone"] == {"ok": False, "verb": "switch on the layer",
                           "reason": '"Old map" is not available on this page.'}
    assert out["nocat"]["reason"] == "the data layer catalog is not loaded on this page."
    assert out["nolayer"]["reason"] == 'this page has no "nope" layer.'
    assert out["live"]["ok"] is True
    assert out["badtime"]["reason"] == "the action had no readable time."
    assert out["noroute"]["reason"] == "the directions panel is not on this page."
    assert out["badroute"]["reason"] == "the route had no usable start or end."
    assert out["garbage"]["ok"] is False
    assert out["throws"] == {"ok": False, "verb": 'carry out "set_basemap"',
                             "reason": "the page failed (boom)."}


_PAGE_GLOBALS = """
  const seen = [];
  window.SDADataLayers = { setLayer: function (id, on) {
    seen.push(['data', id, on]); return true; } };
  window.toggleLayer = function (id, on) { seen.push(['toggle', id, on]); };
  window.setBasemap = function (n) { seen.push(['basemap', n]); };
  window.setClockDate = function (d) { seen.push(['clock', d.toISOString()]); };
  window.timeState = { live: true };
  window.updateTimeDisplay = function () {};
  window.SDADirections = { setEnabled: function () {}, setMode: function () {},
    setFrom: function () { return true; }, setTo: function () { return true; },
    go: function () { seen.push(['route']); } };
"""


def test_the_panel_carries_out_the_actions_and_lists_them(
    afx: dict[str, Any], answers: dict[str, Any]
) -> None:
    out = _adom(_PAGE_GLOBALS + """
        await ready();
        ask('Show me population near Dhaka on the satellite map at noon');
        await idle();
        return { seen: seen, actions: h.text(t.mount, 'agentpanel-action'),
                 notes: h.text(t.mount, 'agentpanel-note'), intel: t.rec.intel };
    """, afx, chatRoute=answers["all"])
    assert out["seen"] == [["data", POP, True], ["toggle", "quakes", False],
                           ["basemap", "hires"], ["clock", "2026-06-21T12:00:00.000Z"],
                           ["route"]]
    assert len(out["actions"]) == 5 and out["notes"] == []
    assert out["intel"][2] == "Claude: Basemap: Hi-res"


def test_a_failed_page_action_is_a_note_not_a_crash(
    afx: dict[str, Any], answers: dict[str, Any]
) -> None:
    out = _adom("""
        await ready();
        ask('population');
        await idle();
        return { notes: h.text(t.mount, 'agentpanel-note'),
                 answers: h.text(t.mount, 'agentpanel-answer') };
    """, afx, chatRoute=answers["all"])
    assert out["answers"] == ["Done."]
    assert out["notes"][0] == ("Could not switch on the layer: the data layer catalog is not "
                               "loaded on this page.")
    assert "Could not draw the route: the directions panel is not on this page." in out["notes"]


def test_look_sends_one_picture_back_as_the_next_turn(
    afx: dict[str, Any], answers: dict[str, Any]
) -> None:
    out = _adom("""
        t.ctx.viewer.scene = { canvas: { width: 1600, height: 900 },
                               globe: { tilesLoaded: true } };
        t.ctx.viewer.render = function () {};
        t.ctx.lookWaitMs = 30;
        let n = 0;
        h.routes['POST /api/assistant/chat'] = () => (n++ === 0 ? h.input.look : h.input.seen);
        await ready();
        ask('What does Dhaka look like from above?');
        await h.waitFor(() => h.posts().length === 2 && !sendBtn().disabled);
        await new Promise((r) => setTimeout(r, 120));
        return { posts: h.posts().map((p) => ({ message: p.body.message, image: !!p.body.image,
                                                session: p.body.session_id || '' })),
                 notes: h.text(t.mount, 'agentpanel-note'),
                 users: h.text(t.mount, 'agentpanel-user'), flights: t.rec.flights.length };
    """, afx, look=answers["look"], seen=answers["seen"])
    assert [p["message"] for p in out["posts"]] == [
        "What does Dhaka look like from above?", "Here is the picture of the globe you asked "
        "for with look(), taken after your changes. Use it to answer my question."]
    assert [p["image"] for p in out["posts"]] == [False, True]
    assert out["posts"][1]["session"]                      # the same conversation
    assert out["flights"] == 1
    # The second answer asked to look again: no third request, a note instead.
    assert out["notes"] == ["Could not look at the view: Claude already had one picture for "
                            "this question; press Look to send another."]
    assert out["users"][1].endswith("[with a picture of the view]")


def test_no_picture_of_ion_or_google_content_goes_to_a_model(
    afx: dict[str, Any], answers: dict[str, Any]
) -> None:
    out = _adom("""
        let reads = 0;
        t.ctx.viewer.scene = { canvas: { get width() { reads++; return 1600; }, height: 900 },
                               globe: { tilesLoaded: true } };
        t.ctx.viewer.render = function () {};
        t.ctx.lookWaitMs = 30;
        (typeof window !== 'undefined' ? window : globalThis).SDACredits = {
            barred: (use) => use === 'ai' ? 'Not to an AI model.' : '' };
        h.routes['POST /api/assistant/chat'] = () => h.input.look;
        await ready();
        ask('What does Dhaka look like from above?');
        await h.waitFor(() => h.text(t.mount, 'agentpanel-note').length > 0);
        await idle();
        h.one(t.mount, 'agentpanel-look').dispatch('click', {});
        await new Promise((r) => setTimeout(r, 60));
        return { images: h.posts().filter((p) => p.body.image).length, reads: reads,
                 notes: h.text(t.mount, 'agentpanel-note'),
                 status: t.mount.textContent.indexOf('Not to an AI model.') >= 0 };
    """, afx, look=answers["look"])
    assert out["images"] == 0 and out["reads"] == 0
    assert out["notes"] == ["Not to an AI model."] and out["status"] is True


def test_the_server_agent_cannot_look(afx: dict[str, Any], answers: dict[str, Any]) -> None:
    out = _adom("""
        await ready();
        ask('look');
        await idle();
        return { notes: h.text(t.mount, 'agentpanel-note'), posts: h.posts().length };
    """, afx, statusRoute=afx["status_missing"],
        agentChat={"status": 200, "body": {"text": "ok", "actions": [{"type": "look"}]}},
        health={"status": 200, "body": {"status": "ready", "providers": []}})
    assert out["posts"] == 1
    assert out["notes"] == ["Could not look at the view: only Claude on your plan can see "
                            "the globe."]


def test_the_page_refuses_google_and_ion_from_a_model() -> None:
    out = run_js(_FAKE_PAGE + """
        const go = (a, pg) => P.applyPageAction(a, pg || page);
        const r = {};
        ['photoreal', '3D cities', 'google'].forEach(function (n) {
          r[n] = go({ type: 'set_basemap', name: n, label: 'Dark' }); });
        r.layer = go({ type: 'set_layer', id: 'google_tiles', kind: 'page' });
        r.data = go({ type: 'set_layer', id: 'x', kind: 'data' }, { dataLayers: {
          get: function () { return { url: 'https://assets.ion.cesium.com/1' }; },
          setLayer: function (id) { calls.push(['data', id]); return true; } } });
        r.refused = go({ type: 'set_basemap', name: 'dark' },
          { setBasemap: function () { return false; } });
        return { r: r, calls: calls };
    """)
    assert out["calls"] == []
    assert all(x["ok"] is False for x in out["r"].values())
    assert "by a person" in out["r"]["photoreal"]["reason"]
