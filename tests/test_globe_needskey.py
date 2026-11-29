# ruff: noqa: E501  (embedded JavaScript)
"""Keys: GET /api/keys says which are set and never a value; the page links to where they come from."""

from __future__ import annotations

import pytest
from fastapi.testclient import TestClient

from sda.api import app
from sda.routes import keys
from tests.globe_vm import JS_DIR, NODE, run_scenarios, value

needs_node = pytest.mark.skipif(NODE is None, reason="node is not installed")


def test_keys_are_yes_or_no_and_never_a_value(monkeypatch):
    for names, *_ in keys.KEYS:
        for n in names:
            monkeypatch.delenv(n, raising=False)
    monkeypatch.setenv("TOMTOM_API_KEY", "a-secret-value")
    monkeypatch.setenv("ACLED_EMAIL", "half-of-a-pair")
    res = TestClient(app).get("/api/keys")
    assert res.status_code == 200
    assert "a-secret-value" not in res.text and "half-of-a-pair" not in res.text
    rows = {tuple(r["env"]): r for r in res.json()["keys"]}
    assert [k for k, r in rows.items() if r["set"]] == [("TOMTOM_API_KEY",)]
    assert all(r["page"].startswith("https://") and r["adds"] for r in rows.values())


@needs_node
def test_a_line_that_names_a_key_gets_a_link_and_the_panel_lists_them(tmp_path):
    js = r"""
  var N = window.SDANeedsKey;
  var line = document.createElement('div');
  line.textContent = 'Set TOMTOM_API_KEY for live traffic.';
  var once = N.mark(line), twice = N.mark(line);
  var plain = document.createElement('div'); plain.textContent = 'Loaded.';
  var btn = document.createElement('button'); btn.textContent = 'TOMTOM_API_KEY';
  route('/api/keys', { keys: [
    { env: ['TOMTOM_API_KEY'], adds: 'Live road traffic', page: 'https://developer.tomtom.com', cost: 'free', set: false },
    { env: ['FIRMS_MAP_KEY'], adds: 'Fires', page: 'https://firms.example', cost: 'free', set: true },
    { env: ['X'], adds: 'Odd', page: 'javascript:alert(1)', cost: 'free', set: false }] });
  var mount = document.createElement('div');
  N.init({ mount: mount, api: '' });
  await N.load(); var again = await N.load();
  return { once: once, twice: twice, href: line.children[0].getAttribute('href'), text: line.children[0].textContent,
    env: N.mark(byClass(mount, 'nk-env')[0]), plain: N.mark(plain), btn: N.mark(btn), states: byClass(mount, 'nk-state').map(function (e) { return e.textContent; }),
    links: byClass(mount, 'nk-link').map(function (e) { return e.getAttribute('href'); }),
    say: byClass(mount, 'nk-say')[0].textContent, again: again };
"""
    r = value(run_scenarios(tmp_path, ["needskey.js"], {"keys": js}), "keys")
    assert r["once"] is True and r["twice"] is False
    assert r["href"] == "https://developer.tomtom.com" and "developer.tomtom.com" in r["text"]
    assert r["plain"] is False and r["btn"] is False
    assert r["env"] is False  # the row has its own link
    assert r["states"] == ["Needs a key", "Set", "Needs a key"]
    assert r["links"] == ["https://developer.tomtom.com"]
    assert r["say"].startswith("1 of 3 optional keys") and r["again"] is False


def test_registered_on_the_page():
    page = (JS_DIR.parent.parent / "worldview.html").read_text(encoding="utf-8")
    assert "{ global: 'SDANeedsKey', mount: 'ext-needskey' }" in page
    assert '<div id="ext-needskey"></div>' in page
    assert "./static/js/needskey.js" in (JS_DIR.parent / "sw.js").read_text(encoding="utf-8")
