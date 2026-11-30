# ruff: noqa: E501
"""sda.overpass: the main server, then its mirrors, offline."""

from __future__ import annotations

import asyncio

import httpx
import pytest

from sda import buildings, hostthrottle, overpass, places

OK = {"elements": []}


@pytest.fixture
def servers(monkeypatch):
    """server host -> what it answers; every URL asked is recorded."""
    answers: dict[str, object] = {}
    asked: list[str] = []

    class FakeClient:
        def __init__(self, **kw) -> None:
            assert kw["headers"]["User-Agent"].startswith("vantage/0.2 (worldview ")

        async def __aenter__(self):
            return self

        async def __aexit__(self, *exc) -> None:
            return None

        async def post(self, url, data=None):
            asked.append(url.split("/")[2])
            answer = answers.get(asked[-1], httpx.ConnectTimeout("no answer"))
            if isinstance(answer, Exception):
                raise answer
            if isinstance(answer, int):
                return httpx.Response(answer, text="<html>")
            return httpx.Response(200, json=answer)

    async def no_wait(host, gap=1.0):
        return None

    monkeypatch.setattr(overpass.httpx, "AsyncClient", FakeClient)
    monkeypatch.setattr(hostthrottle, "wait_turn", no_wait)
    monkeypatch.delenv("SDA_OVERPASS_MIRRORS", raising=False)
    overpass.reset()
    yield answers, asked
    overpass.reset()


def ask():
    return asyncio.run(overpass.fetch("[out:json];", "vantage/0.2 (worldview test)"))


def test_the_main_server_alone_when_it_answers(servers):
    answers, asked = servers
    answers["overpass-api.de"] = OK
    assert ask() == (OK, "") and asked == ["overpass-api.de"]


def test_a_mirror_answers_and_the_failed_server_rests(servers, monkeypatch):
    answers, asked = servers
    answers.update({"overpass-api.de": 502, "overpass.private.coffee": OK})
    assert ask() == (OK, "")
    assert ask() == (OK, "")
    assert asked == ["overpass-api.de", "overpass.private.coffee", "overpass.private.coffee"]
    later = overpass.time.monotonic() + overpass.REST_S + 1
    monkeypatch.setattr(overpass.time, "monotonic", lambda: later)
    answers["overpass-api.de"] = OK
    ask()
    assert asked[-1] == "overpass-api.de"


def test_all_resting_only_while_every_server_has_just_failed(servers, monkeypatch):
    answers, asked = servers
    assert overpass.all_resting() is False
    answers["overpass-api.de"] = 502
    answers["overpass.private.coffee"] = OK
    ask()
    assert overpass.all_resting() is False            # the mirror answered
    answers["overpass.private.coffee"] = 429
    assert ask() == (None, "busy") and overpass.all_resting() is True
    later = overpass.time.monotonic() + overpass.REST_S + 1
    monkeypatch.setattr(overpass.time, "monotonic", lambda: later)
    assert overpass.all_resting() is False


@pytest.mark.parametrize("bad", [{"remark": "runtime error: Query timed out"}, [1], 504])
def test_partial_and_odd_answers_move_on(servers, bad):
    answers, asked = servers
    answers.update({"overpass-api.de": bad, "overpass.private.coffee": OK})
    assert ask() == (OK, "") and len(asked) == 2


def test_all_down_says_why_and_still_tries_next_time(servers):
    answers, asked = servers
    answers["overpass.private.coffee"] = 429
    assert ask() == (None, "busy") and len(asked) == 2
    assert ask() == (None, "unavailable") and asked[2:] == ["overpass-api.de"]


def test_no_other_server_is_told_what_is_on_screen_unless_named(servers, monkeypatch):
    answers, asked = servers
    assert ask() == (None, "unavailable")
    assert asked == ["overpass-api.de", "overpass.private.coffee"]
    monkeypatch.setenv("SDA_OVERPASS_MIRRORS", " https://mine.example/api , http://plain.example, x")
    answers["mine.example"] = OK
    overpass.reset()
    assert ask() == (OK, "") and asked[2:] == [
        "overpass-api.de", "overpass.private.coffee", "mine.example"]


def test_buildings_and_places_go_through_it(servers):
    answers, _ = servers
    answers["overpass.private.coffee"] = OK
    assert asyncio.run(buildings.fetch_overpass("q")) == OK
    assert asyncio.run(places.fetch_overpass("q")) == (OK, "")
    answers["overpass.private.coffee"] = 429
    overpass.reset()
    assert asyncio.run(buildings.fetch_overpass("q")) is None
    overpass.reset()
    assert asyncio.run(places.fetch_overpass("q")) == (None, places.RATE_LIMITED)
    assert asyncio.run(places.fetch_overpass("q")) == (None, places.UNAVAILABLE)
