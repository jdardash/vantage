"""The map keys (Cesium ion, Google Maps): held in memory, handed to one page.

`scripts/launch.ps1 -UseMapKeys` keeps the keys in a file only this Windows user can open
(DPAPI, under %LOCALAPPDATA%\\sda\\keys) and writes them, with a secret made for this one
run, as a line of JSON to the server's standard input. Nothing is put in an environment
variable or on a command line, so a child process, a crash report or a process listing
has nothing to show.

`take()` runs first thing in sda.api, before any other module of the app can start a
process. It also removes the two keys, and the older private name for the Google one,
from this process's environment, so a server started some other way with the old
user-wide variable does not pass it on to every child.

`for_page(secret)` gives the keys to a request that carries the run's secret, compared in
constant time. With no secret (no launcher, or one without -UseMapKeys) it gives nothing.

What this does not protect against: another program running as the same Windows user can
read this process's memory, open the DPAPI file (it is locked to the user, not to the
app), read the browser's memory, or read the page address the launcher opened while the
browser starts. Nothing here stops that; it stops other users, other machines, other
sites, tunnels, and programs that merely inherit an environment.
"""

from __future__ import annotations

import hmac
import json
import os
import sys
from collections.abc import MutableMapping
from typing import IO

NAMES = ("CESIUM_ION_TOKEN", "GOOGLE_MAPS_API_KEY")

#: Variables a map key has been saved under. All are taken out of the environment.
ENV_NAMES = NAMES + tuple(f"SDA_STORED_{name}" for name in NAMES)

#: "1" when the launcher writes one line of JSON to standard input.
STDIN_FLAG = "SDA_KEYS_STDIN"

#: The header the page sends the run's secret in. A custom header, so another site
#: cannot add it without a preflight this server does not grant.
HEADER = "X-Vantage-Launch"

#: A secret shorter than this is refused: the launcher makes 43 characters (256 bits).
MIN_SECRET = 32
MAX_LINE = 65536

_keys: dict[str, str] = {}
_secret: str | None = None


def _clean(value: object) -> str:
    return value.strip() if isinstance(value, str) else ""


def take(env: MutableMapping[str, str] | None = None, stream: IO[str] | None = None) -> None:
    """Move the map keys into memory and out of the environment."""
    global _secret
    env = os.environ if env is None else env
    for name in ENV_NAMES:
        env.pop(name, None)  # never used from here: see the module text
    if env.pop(STDIN_FLAG, None) != "1":
        return
    source = sys.stdin if stream is None else stream
    try:
        handed = json.loads(source.readline(MAX_LINE).lstrip("\ufeff"))
    except (AttributeError, OSError, ValueError):
        return
    if not isinstance(handed, dict):
        return
    secret = _clean(handed.get("launch"))
    if len(secret) < MIN_SECRET:
        return
    _secret = secret
    for name in NAMES:
        value = _clean(handed.get(name))
        if value:
            _keys[name] = value


def forget() -> None:
    """Drop everything held (tests)."""
    global _secret
    _secret = None
    _keys.clear()


def has(name: str) -> bool:
    """Whether this server was handed the key, never its value."""
    return name in _keys


def empty() -> dict[str, str | None]:
    """The answer to anyone who may not have the keys."""
    return {"cesium_ion_token": None, "google_maps_api_key": None}


def for_page(offered: str | None) -> dict[str, str | None]:
    """The keys, for a request that carries this run's secret."""
    if not _secret or not offered:
        return empty()
    if not hmac.compare_digest(offered.encode("utf-8"), _secret.encode("utf-8")):
        return empty()
    return {"cesium_ion_token": _keys.get("CESIUM_ION_TOKEN"),
            "google_maps_api_key": _keys.get("GOOGLE_MAPS_API_KEY")}


# On import, which sda.api does before anything else: no child exists yet.
take()
