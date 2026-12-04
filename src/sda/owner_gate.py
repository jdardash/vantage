"""Owner-only gate for the assistant that runs on the owner's own Claude plan.

The assistant spends the owner's Claude subscription, so only the owner, at
this computer, may reach it. Every rule here is about where the request came
from, and every one must pass:

1. The TCP peer is loopback. A request from the LAN or a container bridge is
   refused even when the server is bound to 0.0.0.0.
2. The Host header names loopback (127.0.0.1, localhost or [::1]). A page on a
   rebinding domain (evil.example resolving to 127.0.0.1) still carries its
   own name in Host, and a tunnel that forwards the public name does too.
3. No proxy or tunnel header is present. ngrok, Cloudflare Tunnel, Tailscale
   Serve, fly.io and most reverse proxies connect from loopback and add one of
   these, so their presence means the real client is somewhere else.
4. Origin, when the browser sends one, is this same host and port. Another
   site, or another local server on a different port, cannot post to the
   assistant from the owner's own browser.
5. Sec-Fetch-Site, when sent, is same-origin or none (typed in the address
   bar). Browsers set it and page script cannot forge it.
6. SDA_ASSISTANT is not "0", the owner's off switch.

Adapted from the owner's own diakrisis project (see THIRD_PARTY.md). Nothing
about the request is logged here.
"""

from __future__ import annotations

import os
from collections.abc import Iterable, Mapping
from typing import Any
from urllib.parse import urlsplit

from fastapi import HTTPException, Request

REFUSAL = "The assistant runs only on the owner's own computer."

#: TCP peers that are this machine. "::ffff:127.0.0.1" is IPv4 loopback seen
#: through a dual-stack socket.
LOOPBACK_CLIENTS = frozenset({"127.0.0.1", "::1", "::ffff:127.0.0.1"})

#: Host header names (port stripped, lowercased) that mean this machine.
LOOPBACK_HOSTS = frozenset({"127.0.0.1", "localhost", "[::1]"})

#: Headers a proxy or tunnel adds. The plan's nine, plus the other common
#: forwarding headers (X-Forwarded-Proto, X-Forwarded-Port, Via and the
#: original-client variants), because any of them means the request did not
#: start on this machine's own browser.
PROXY_HEADERS = frozenset(
    name.lower()
    for name in (
        "X-Forwarded-For",
        "X-Forwarded-Host",
        "Forwarded",
        "X-Real-IP",
        "CF-Connecting-IP",
        "True-Client-IP",
        "Fly-Client-IP",
        "X-Client-IP",
        "Tailscale-User-Login",
        "X-Forwarded-Proto",
        "X-Forwarded-Port",
        "X-Original-Forwarded-For",
        "Via",
    )
)

SAFE_FETCH_SITES = frozenset({"same-origin", "none"})

_DEFAULT_PORTS = {"http": 80, "https": 443}


def _header_lists(headers: Mapping[str, str] | Any) -> dict[str, list[str]]:
    """Every header value by lowercased name.

    Starlette's Headers.items() yields each raw header, repeats included, so a
    request carrying two Host headers is seen as two values, not the last one.
    """
    found: dict[str, list[str]] = {}
    items: Iterable[tuple[str, str]] = headers.items()
    for name, value in items:
        found.setdefault(str(name).lower(), []).append(str(value))
    return found


def _split_host(value: str) -> tuple[str, int | None] | None:
    """('hostname', port or None) from a Host header, or None when malformed.

    IPv6 keeps its brackets ("[::1]") so it compares against LOOPBACK_HOSTS.
    """
    value = value.strip().lower()
    if not value:
        return None
    if value.startswith("["):
        end = value.find("]")
        if end < 0:
            return None
        name, rest = value[: end + 1], value[end + 1 :]
    else:
        name, sep, port_text = value.partition(":")
        if ":" in port_text:
            return None  # a bare IPv6 address without brackets is not a valid Host
        rest = sep + port_text
    if not rest:
        return name, None
    if not rest.startswith(":") or not rest[1:].isdigit():
        return None
    port = int(rest[1:])
    if not 0 < port < 65536:
        return None
    return name, port


def _same_origin(origin: str, host: tuple[str, int | None]) -> bool:
    """True when the Origin header names the same host and port as Host."""
    try:
        parts = urlsplit(origin.strip())
        origin_port = parts.port
    except ValueError:
        return False
    scheme = parts.scheme.lower()
    if scheme not in _DEFAULT_PORTS or not parts.hostname:
        return False
    if parts.path not in ("", "/") or parts.query or parts.username or parts.password:
        return False
    origin_host = parts.hostname.lower()
    if ":" in origin_host:
        origin_host = f"[{origin_host}]"
    default = _DEFAULT_PORTS[scheme]
    host_name, host_port = host
    return origin_host == host_name and (origin_port or default) == (host_port or default)


def owner_check(client_host: str | None, headers: Mapping[str, str]) -> str | None:
    """None when the request is the owner's own, else REFUSAL.

    `client_host` is the TCP peer (request.client.host in Starlette), and
    `headers` the request headers; names are matched case-insensitively. The
    refusal is the same sentence whichever rule failed, so a caller learns
    nothing about which one to work around.
    """
    if os.environ.get("SDA_ASSISTANT", "").strip() == "0":
        return REFUSAL
    return None if local_request(client_host, headers) else REFUSAL


def local_request(client_host: str | None, headers: Mapping[str, str]) -> bool:
    """Rules 1 to 5: a page on this machine asking its own server."""
    return _local_refusal(client_host, headers) is None


def _local_refusal(client_host: str | None, headers: Mapping[str, str]) -> str | None:
    if client_host not in LOOPBACK_CLIENTS:
        return REFUSAL

    found = _header_lists(headers)
    if any(name in PROXY_HEADERS for name in found):
        return REFUSAL

    host_values = found.get("host", [])
    if len(host_values) != 1:
        return REFUSAL
    host = _split_host(host_values[0])
    if host is None or host[0] not in LOOPBACK_HOSTS:
        return REFUSAL

    origins = found.get("origin", [])
    if len(origins) > 1:
        return REFUSAL
    if origins and not _same_origin(origins[0], host):
        return REFUSAL

    sites = found.get("sec-fetch-site", [])
    if len(sites) > 1:
        return REFUSAL
    if sites and sites[0].strip().lower() not in SAFE_FETCH_SITES:
        return REFUSAL

    return None


def require_owner(request: Request) -> None:
    """FastAPI dependency: raise 403 with REFUSAL unless owner_check passes.

    A route uses it as
    `Depends(require_owner)`, and a test overrides it through
    app.dependency_overrides, since TestClient's peer is "testclient".
    """
    client = request.client
    refused = owner_check(client.host if client else None, request.headers)
    if refused is not None:
        raise HTTPException(status_code=403, detail=refused)
