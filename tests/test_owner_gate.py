"""The owner-only gate in front of the assistant (src/sda/owner_gate.py)."""

from __future__ import annotations

import pytest

from sda.owner_gate import REFUSAL, owner_check


@pytest.fixture(autouse=True)
def _assistant_on(monkeypatch):
    monkeypatch.delenv("SDA_ASSISTANT", raising=False)


@pytest.mark.parametrize(
    ("client", "headers", "expected"),
    [
        ("127.0.0.1", {"Host": "127.0.0.1:8010"}, None),
        ("::1", {"Host": "localhost:8010", "Origin": "http://localhost:8010"}, None),
        ("192.168.1.20", {"Host": "127.0.0.1:8010"}, REFUSAL),
        ("127.0.0.1", {"Host": "vantage.example.com"}, REFUSAL),
        ("127.0.0.1", {"Host": "127.0.0.1:8010", "X-Forwarded-For": "1.2.3.4"}, REFUSAL),
        ("127.0.0.1", {"Host": "127.0.0.1:8010", "Origin": "https://evil.example"}, REFUSAL),
        ("127.0.0.1", {"Host": "127.0.0.1:8010", "Sec-Fetch-Site": "cross-site"}, REFUSAL),
        ("testclient", {"Host": "testserver"}, REFUSAL),
    ],
    ids=[
        "loopback-no-origin",
        "ipv6-same-origin",
        "lan-client",
        "public-host-name",
        "forwarded-for",
        "foreign-origin",
        "cross-site-fetch",
        "testclient",
    ],
)
def test_owner_check_matrix(client, headers, expected):
    assert owner_check(client, headers) == expected


def test_switched_off_by_env(monkeypatch):
    monkeypatch.setenv("SDA_ASSISTANT", "0")
    assert owner_check("127.0.0.1", {"Host": "127.0.0.1:8010"}) == REFUSAL


def test_header_names_are_case_insensitive():
    forwarded = {"host": "127.0.0.1:8010", "x-forwarded-for": "1.2.3.4"}
    assert owner_check("127.0.0.1", forwarded) == REFUSAL
    mixed = {"HOST": "LocalHost:8010", "sec-fetch-site": "same-origin"}
    assert owner_check("127.0.0.1", mixed) is None


@pytest.mark.parametrize(
    "proxy_header",
    ["X-Forwarded-Host", "Forwarded", "X-Real-IP", "CF-Connecting-IP", "True-Client-IP",
     "Fly-Client-IP", "X-Client-IP", "Tailscale-User-Login"],
)
def test_every_proxy_header_refuses(proxy_header):
    assert owner_check("127.0.0.1", {"Host": "127.0.0.1:8010", proxy_header: ""}) == REFUSAL


@pytest.mark.parametrize(
    ("client", "headers", "expected"),
    [
        ("::ffff:127.0.0.1", {"Host": "127.0.0.1:8010"}, None),
        ("::1", {"Host": "[::1]:8010", "Origin": "http://[::1]:8010"}, None),
        ("127.0.0.1", {"Host": "localhost"}, None),
        ("127.0.0.1", {"Host": "127.0.0.1:8010", "Sec-Fetch-Site": "none"}, None),
        (None, {"Host": "127.0.0.1:8010"}, REFUSAL),
        ("127.0.0.1", {}, REFUSAL),
        ("127.0.0.1", {"Host": "127.0.0.1.nip.io:8010"}, REFUSAL),
        ("127.0.0.1", {"Host": "localhost.:8010"}, REFUSAL),
        ("127.0.0.1", {"Host": "127.0.0.1:80x"}, REFUSAL),
        ("127.0.0.1", {"Host": "127.0.0.1:8010", "Origin": "http://127.0.0.1:8011"}, REFUSAL),
        ("127.0.0.1", {"Host": "127.0.0.1:8010", "Origin": "null"}, REFUSAL),
        ("127.0.0.1", {"Host": "127.0.0.1:8010", "Sec-Fetch-Site": "same-site"}, REFUSAL),
        ("127.0.0.2", {"Host": "127.0.0.1:8010"}, REFUSAL),
    ],
)
def test_edges(client, headers, expected):
    assert owner_check(client, headers) == expected


def test_duplicate_host_headers_refuse():
    pairs = [("host", "127.0.0.1:8010"), ("host", "evil.example")]

    class Multi:
        def items(self):
            return list(pairs)

    assert owner_check("127.0.0.1", Multi()) == REFUSAL  # type: ignore[arg-type]
