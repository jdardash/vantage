# ruff: noqa: E501  (embedded JavaScript)
"""What the globe costs when nothing is being followed, and while it is dragged.

With an empty contact list the page used to subscribe /ws/positions to nothing, which the
server read as the whole catalog: 5 MB of JSON every 2.6 s, thrown away on arrival. It
also asked the GPU what was under the mouse on every move of a drag.
"""

from __future__ import annotations

import json
import subprocess
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from sda.api import app
from sda.routes import worldview as wv
from tests.globe_vm import JS_DIR, NODE

PAGE = JS_DIR.parent.parent / "worldview.html"
needs_node = pytest.mark.skipif(NODE is None, reason="node is not installed")

HARNESS = r"""
const vm = require('vm');
const input = JSON.parse(require('fs').readFileSync(0, 'utf8'));
const socks = [];
function Sock(url) { this.readyState = 0; this.sent = []; this.closed = false; socks.push(this); }
Sock.prototype.send = function (t) { this.sent.push(JSON.parse(t)); };
Sock.prototype.close = function () { this.closed = true; this.readyState = 3; if (this.onclose) this.onclose(); };
const timers = [];
const box = { console, JSON, Math, Object, Array, Date, isFinite, parseFloat, WebSocket: Sock, IS_STATIC: false,
  document: { hidden: false }, window: { location: { protocol: 'http:', host: 'x' } }, $: () => null,
  roster: [], satEngine: { selectedId: null, byNoradId: {} }, layerState: { satellites: false },
  setTimeout: (f) => { timers.push(f); return timers.length; }, clearTimeout: () => {}, performance: { now: () => 0 },
  addIntelItem: () => {}, Cesium: {} };
vm.createContext(box);
vm.runInContext(input.source, box);
function open(s) { s.readyState = 1; s.onopen(); }
const out = {};
box.connectServerTrack();
out.atLoad = socks.length;
box.roster = [25544]; box.sendServerTrackSubscription();
out.pinnedLayerOff = socks.length;
box.layerState.satellites = true; box.sendServerTrackSubscription();
open(socks[0]);
out.pinned = [socks.length, socks[0].sent.slice()];
box.satEngine.selectedId = 20580; box.sendServerTrackSubscription();
out.selected = socks[0].sent[socks[0].sent.length - 1].norad_ids;
box.document.hidden = true; box.sendServerTrackSubscription();
out.hidden = [socks[0].closed, timers.length, box.serverTrack.state];
box.document.hidden = false; box.sendServerTrackSubscription(); open(socks[1]);
out.back = [socks.length, socks[1].sent[0].norad_ids];
box.roster = []; box.satEngine.selectedId = null; box.sendServerTrackSubscription();
out.emptied = [socks[1].closed, timers.length, box.serverTrack.state];
box.roster = [5]; box.sendServerTrackSubscription(); open(socks[2]); socks[2].close();
out.dropped = [timers.length, box.serverTrack.state];
out.empties = socks.reduce((n, s) => n + s.sent.filter(m => !m.norad_ids.length).length, 0);
process.stdout.write(JSON.stringify(out));
"""


@needs_node
def test_the_position_socket_is_open_only_while_something_drawn_is_followed() -> None:
    page = PAGE.read_text(encoding="utf-8")
    start = page.index("// ===== SERVER TRACK FEED")
    source = page[start:page.index("\n// =====", start + 10)]
    done = subprocess.run([NODE, "-e", HARNESS], input=json.dumps({"source": source}),
                          capture_output=True, text=True, timeout=60, check=False)
    assert done.returncode == 0, done.stderr
    r = json.loads(done.stdout)
    assert r["atLoad"] == 0 and r["pinnedLayerOff"] == 0
    assert r["pinned"] == [1, [{"norad_ids": [25544], "interval": 2}]]
    assert r["selected"] == [25544, 20580]
    assert r["hidden"] == [True, 0, "idle"]
    assert r["back"] == [2, [25544, 20580]]
    assert r["emptied"] == [True, 0, "idle"]
    assert r["dropped"] == [1, "retrying"]  # the server going away is still retried
    assert r["empties"] == 0


def test_an_empty_subscription_builds_and_sends_nothing(monkeypatch: pytest.MonkeyPatch) -> None:
    asked: list[object] = []

    def positions(store, norad_ids=None, **_):
        from datetime import UTC, datetime
        asked.append(norad_ids)
        return [], datetime.now(UTC)

    monkeypatch.setattr(wv, "_compute_geographic_positions", positions)
    with TestClient(app).websocket_connect("/ws/positions") as ws:
        ws.send_json({"norad_ids": []})
        ws.send_json({"norad_ids": [25544]})
        assert ws.receive_json()["subscribed"] == [25544]
    assert asked and None not in asked


@needs_node
def test_a_drag_never_asks_the_gpu_what_is_under_the_mouse() -> None:
    page = PAGE.read_text(encoding="utf-8")
    start = page.index("  var hoverTimer = null;")
    source = page[start:page.index("  initStyleEngine(scene);", start)]
    script = r"""
const vm = require('vm'); const source = require('fs').readFileSync(0, 'utf8');
let picks = 0; const timers = {}; let n = 0; let move; const L = {};
const box = { scene: { canvas: { style: {}, addEventListener: (t, f) => { L[t] = f; } }, pick: () => { picks++; } },
  window: { addEventListener: (t, f) => { L[t] = f; } }, setTimeout: (f) => { timers[++n] = f; return n; },
  clearTimeout: (i) => { delete timers[i]; }, HOVER_REST_MS: 70, satEngine: {},
  handler: { setInputAction: (f) => { move = f; } },
  Cesium: { defined: (v) => v != null, Cartesian2: { clone: (p) => p }, ScreenSpaceEventType: {} } };
vm.createContext(box); vm.runInContext(source, box);
const rest = () => Object.keys(timers).forEach(k => { const f = timers[k]; delete timers[k]; f(); });
for (let i = 0; i < 50; i++) move({ endPosition: { x: i, y: 0 } });
const moving = picks; rest(); const rested = picks;
L.pointerdown({}); for (let i = 0; i < 50; i++) { move({ endPosition: { x: i, y: 0 } }); rest(); }
const dragged = picks; L.pointerup({}); move({ endPosition: { x: 1, y: 1 } }); rest();
process.stdout.write(JSON.stringify([moving, rested, dragged, picks]));
"""
    done = subprocess.run([NODE, "-e", script], input=source, capture_output=True, text=True,
                          timeout=60, check=False)
    assert done.returncode == 0, done.stderr
    assert json.loads(done.stdout) == [0, 1, 1, 2]


def test_a_new_worker_fetches_only_what_changed() -> None:
    sw = (Path(JS_DIR).parent / "sw.js").read_text(encoding="utf-8")
    install = sw[sw.index("addEventListener('install'"):sw.index("addEventListener('activate'")]
    assert "cache: 'no-cache'" in install and "reload" not in install


def test_unchanged_files_answer_304(tmp_path: Path) -> None:
    client = TestClient(app)
    first = client.get("/static/js/earthui.js")
    tag = first.headers.get("etag")
    assert tag
    again = client.get("/static/js/earthui.js", headers={"If-None-Match": tag})
    assert again.status_code == 304 and not again.content
