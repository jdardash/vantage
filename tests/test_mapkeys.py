"""The map keys: out of the environment, in memory, and only for the launcher's own page.

Every key here is made up. Nothing reads or writes a real one.
"""

from __future__ import annotations

import io
import json
import os
import subprocess
import sys
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from sda import mapkeys
from sda.api import app

SRC = Path(__file__).resolve().parents[1] / "src"
ION = "made-up-ion-token"
GOOGLE = "made-up-google-key"
SECRET = "s" * 43
NOTHING = {"cesium_ion_token": None, "google_maps_api_key": None}
LOCAL = TestClient(app, base_url="http://127.0.0.1:8000", client=("127.0.0.1", 50000))


@pytest.fixture(autouse=True)
def _nothing_held():
    mapkeys.forget()
    yield
    mapkeys.forget()


def hand(launch: object = SECRET) -> dict[str, str]:
    """What the launcher does: one line on standard input, one flag in the environment."""
    line = {"CESIUM_ION_TOKEN": ION, "GOOGLE_MAPS_API_KEY": GOOGLE, "launch": launch}
    env = {mapkeys.STDIN_FLAG: "1", "PATH": "p"}
    mapkeys.take(env, io.StringIO("﻿" + json.dumps(line) + "\n"))
    return env


def ask(headers: dict[str, str] | None = None, http: TestClient = LOCAL):
    return http.get("/api/config", headers=headers or {})


def test_the_page_with_the_secret_gets_the_keys_and_nothing_stores_them():
    assert hand() == {"PATH": "p"}
    resp = ask({mapkeys.HEADER: SECRET})
    assert resp.json() == {"cesium_ion_token": ION, "google_maps_api_key": GOOGLE}
    assert resp.headers["cache-control"] == "no-store"


@pytest.mark.parametrize("headers", [
    {},                                              # a proxy that rewrote Host and added nothing
    {mapkeys.HEADER: "t" * 43},
    {mapkeys.HEADER: SECRET[:-1]},
    {mapkeys.HEADER: ""},
    {"Cookie": f"launch={SECRET}"},                  # no cookie opens it
    {mapkeys.HEADER: SECRET, "X-Forwarded-For": "203.0.113.9"},
    {mapkeys.HEADER: SECRET, "Host": "maps.example"},
    {mapkeys.HEADER: SECRET, "Origin": "https://other.example"},
    {mapkeys.HEADER: SECRET, "Sec-Fetch-Site": "cross-site"},
])
def test_anything_else_gets_nothing(headers):
    hand()
    resp = ask(headers)
    assert resp.status_code == 200 and resp.json() == NOTHING
    assert resp.headers["cache-control"] == "no-store"


def test_the_secret_is_not_read_from_the_address():
    hand()
    assert LOCAL.get(f"/api/config?launch={SECRET}").json() == NOTHING


def test_two_secrets_in_one_request_get_nothing():
    hand()
    resp = LOCAL.get("/api/config", headers=[(mapkeys.HEADER, SECRET), (mapkeys.HEADER, SECRET)])
    assert resp.json() == NOTHING


def test_a_peer_that_is_not_this_machine_gets_nothing():
    hand()
    assert ask({mapkeys.HEADER: SECRET}, TestClient(app)).json() == NOTHING


@pytest.mark.parametrize("launch", [None, "", "short", 7])
def test_a_server_without_a_proper_secret_refuses(launch):
    hand(launch)
    for offered in ("", "short", "None", SECRET):
        assert ask({mapkeys.HEADER: offered}).json() == NOTHING
    assert not mapkeys.has("CESIUM_ION_TOKEN")


def test_the_compare_is_constant_time(monkeypatch):
    seen = []

    def compare(a, b):
        seen.append((a, b))
        return False

    hand()
    monkeypatch.setattr(mapkeys.hmac, "compare_digest", compare)
    assert ask({mapkeys.HEADER: SECRET}).json() == NOTHING
    assert seen == [(SECRET.encode(), SECRET.encode())]


def test_a_key_left_in_the_environment_is_dropped_not_used():
    env = {"CESIUM_ION_TOKEN": ION, "GOOGLE_MAPS_API_KEY": GOOGLE,
           "SDA_STORED_GOOGLE_MAPS_API_KEY": GOOGLE, "PATH": "p"}
    mapkeys.take(env)
    assert env == {"PATH": "p"}
    assert not mapkeys.has("CESIUM_ION_TOKEN")
    assert ask({mapkeys.HEADER: SECRET}).json() == NOTHING


@pytest.mark.parametrize("line", ["", "not json\n", "[]\n", "7\n"])
def test_a_bad_line_holds_nothing(line):
    mapkeys.take({mapkeys.STDIN_FLAG: "1"}, io.StringIO(line))
    assert ask({mapkeys.HEADER: SECRET}).json() == NOTHING


def test_keys_panel_says_set_without_the_environment():
    def row() -> bool:
        keys = LOCAL.get("/api/keys").json()["keys"]
        return next(k["set"] for k in keys if k["env"] == ["CESIUM_ION_TOKEN"])

    assert row() is False
    hand()
    assert row() is True


# The grandchild names the variables it looks for, and prints names only.
CHILD = """
import subprocess, sys
import sda.api
from sda import mapkeys
looks = "import os; print([n for n in {names!r} if os.environ.get(n)])"
out = subprocess.run([sys.executable, "-c", looks.format(names=sys.argv[1:])],
                     capture_output=True, text=True)
print(out.stdout.strip(), mapkeys.has("CESIUM_ION_TOKEN"))
"""


def test_a_child_of_the_server_inherits_no_key():
    """The real module, in a real process handed the line the launcher writes."""
    keep = ("PATH", "SYSTEMROOT", "TEMP", "TMP", "USERPROFILE", "LOCALAPPDATA", "HOME")
    env = {name: os.environ[name] for name in keep if name in os.environ}
    env.update({"PYTHONPATH": str(SRC), "SDA_WEBHOOK_URLS": "", "CESIUM_ION_TOKEN": ION,
                "SDA_STORED_GOOGLE_MAPS_API_KEY": GOOGLE, mapkeys.STDIN_FLAG: "1"})
    line = json.dumps({"CESIUM_ION_TOKEN": ION, "launch": SECRET}) + "\n"
    out = subprocess.run(
        [sys.executable, "-c", CHILD, *mapkeys.ENV_NAMES, mapkeys.STDIN_FLAG],
        input=line, env=env, text=True, capture_output=True, timeout=120, check=False)
    assert out.stdout.strip() == "[] True", out.stderr
    assert ION not in out.stdout + out.stderr
