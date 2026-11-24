"""Areas of interest and the local digest (sda.digest, sda.routes.digest).

``build_digest`` is pure, so most tests hand it a sources dict. The routes run on a
bare FastAPI app with ``gather_common`` replaced, so nothing here reaches a network.
"""

from __future__ import annotations

import re
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

from sda import aviation, digest, watch
from sda.routes.digest import router as digest_router
from sda.routes.watch import router as watch_router

NOW = 1_795_000_000.0  # 2026-11-18 11:06:40 UTC
SINCE = NOW - 86400.0
SRC = Path(__file__).resolve().parent.parent / "src" / "sda"

# A box over eastern Ukraine, [lon, lat].
BOX = [[36.0, 47.5], [38.5, 47.5], [38.5, 49.5], [36.0, 49.5]]


@pytest.fixture(autouse=True)
def _clean(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> Any:
    monkeypatch.delenv(watch.WATCH_FILE_ENV, raising=False)
    monkeypatch.setenv(digest.DIGEST_DIR_ENV, str(tmp_path / "digest"))
    monkeypatch.setattr(watch, "ensure_loop", lambda: None)
    watch.reset()
    aviation.reset_state()
    yield
    watch.reset()
    aviation.reset_state()


def area(**extra: Any) -> dict[str, Any]:
    raw = {"id": "aoi1", "kind": "area", "label": "Donbas", "polygon": BOX,
           "filter": "any", "targets": "both", "digest": True}
    raw.update(extra)
    return watch.make_rule(raw, now=NOW)


def ok_status() -> dict[str, Any]:
    return {k: {"ok": True, "note": ""} for k in digest.EVENT_SOURCES}


def sources(**extra: Any) -> dict[str, Any]:
    base: dict[str, Any] = {"now": NOW, "events": [], "entries": [], "countries": {},
                            "scores": {}, "history": [], "status": ok_status()}
    base.update(extra)
    return base


EVENTS = [
    # inside, in the window
    {"source": "conflict", "id": "c1", "lat": 48.0, "lon": 37.8, "time": NOW - 3600,
     "day": True, "title": "Russo-Ukrainian War: strike",
     "url": "https://geoconfirmed.org/ukraine/c1"},
    {"source": "earthquake", "id": "q1", "lat": 48.5, "lon": 37.0, "time": NOW - 7200,
     "title": "M4.6 near X"},
    {"source": "fire", "id": "firms:1", "lat": 49.0, "lon": 38.0, "time": NOW - 600,
     "title": "Hotspot"},
    # a perimeter that pokes into the box: lasting, counted while it is there
    {"source": "fire", "id": "nifc:9", "lasting": True, "title": "Big fire perimeter",
     "rings": [[[38.3, 49.3], [39.5, 49.3], [39.5, 50.0], [38.3, 50.0]]]},
    {"source": "outage", "id": "UKR", "iso3": "UKR", "lasting": True,
     "title": "Internet outage in Ukraine"},
    {"source": "weather", "id": "w1", "lasting": True, "title": "Wind warning [Severe]",
     "rings": [[[35.0, 47.0], [36.5, 47.0], [36.5, 48.0], [35.0, 48.0]]]},
    # outside the box
    {"source": "conflict", "id": "c2", "lat": 50.4, "lon": 30.5, "time": NOW - 3600,
     "title": "far away"},
    {"source": "outage", "id": "POL", "iso3": "POL", "lasting": True, "title": "Poland"},
    {"source": "weather", "id": "w2", "lasting": True, "title": "elsewhere",
     "rings": [[[10.0, 10.0], [11.0, 10.0], [11.0, 11.0]]]},
    # inside, but before the window
    {"source": "earthquake", "id": "q0", "lat": 48.5, "lon": 37.0, "time": SINCE - 60,
     "title": "old quake"},
    # inside, no time: an instantaneous event that cannot be placed in the window
    {"source": "conflict", "id": "c3", "lat": 48.0, "lon": 37.0, "title": "undated"},
]


def entry(key: str, label: str, t: float = NOW - 1800, **extra: Any) -> dict[str, Any]:
    row = {"rule_id": "aoi1", "transition": "enter", "key": key, "label": label,
           "lat": 48.0, "lon": 37.0, "t": t}
    row.update(extra)
    return row


ENTRIES = [
    entry("ac:ae1234", "RCH123 (C17)", military=True),
    entry("ac:abc123", "N1 (B738), squawking 7700 (emergency)"),
    entry("ship:273000001", "TANKER (MMSI 273000001), on a sanctions list"),
    entry("ac:400001", "BAW1 (A320)"),
    entry("ship:273000002", "CARGO (MMSI 273000002)"),
    entry("ac:a1b2c3", "hex a1b2c3", private=True),            # opted out: dropped
    entry("ac:400002", "BAW2 (A320)", t=SINCE - 10),            # before the window
    entry("ac:400003", "BAW3 (A320)", rule_id="other"),         # another rule
    entry("ac:400004", "BAW4 (A320)", transition="leave"),      # a leave, not an entry
    entry("more", ""),                                          # the watch's summary line
]


def test_counts_by_source():
    d = digest.build_digest(area(), SINCE, sources(events=EVENTS, entries=ENTRIES,
                                                   countries={"UKR": "Ukraine"}))
    c = d["counts"]
    assert (c["conflict"], c["earthquake"], c["fire"], c["outage"], c["weather"]) == (
        1, 1, 2, 1, 1)
    assert (c["military"], c["emergency"], c["sanctioned"], c["aircraft"], c["vessels"]) == (
        1, 1, 1, 1, 1)
    assert c["total"] == 11
    titles = [i["title"] for i in d["items"]]
    assert "far away" not in titles and "old quake" not in titles and "undated" not in titles
    assert not any("a1b2c3" in t for t in titles)
    # Newest first, lasting items (no time) after them.
    assert d["items"][0]["title"] == "Hotspot"
    assert all(i["lasting"] for i in d["items"][-3:])
    assert d["items"][0]["time"] == "2026-11-18 10:56 UTC"
    c1 = next(i for i in d["items"] if i["key"] == "conflict:c1")
    assert c1["url"] == "https://geoconfirmed.org/ukraine/c1"
    assert c1["time"] == "2026-11-18"  # dated by day upstream: no invented hour
    assert any("held back" in n for n in d["notes"])


def test_area_filter_names_the_entry():
    mil = area(filter="military")
    d = digest.build_digest(mil, SINCE, sources(entries=[entry("ac:ae0001", "RCH9 (C17)")]))
    assert d["counts"]["military"] == 1 and d["counts"]["aircraft"] == 0


def test_changes_since():
    history = [
        {"t": SINCE - 3600, "scores": {"UKR": 30.0},
         "lasting": {"outage:UKR": "Internet outage in Ukraine", "weather:w0": "Old warning",
                     "fire:eonet:7": "Old fire"}},
        {"t": SINCE + 600, "scores": {"UKR": 99.0}, "lasting": {}},  # after since: not used
    ]
    status = ok_status()
    status["fire"] = {"ok": False, "note": "no fire feed answered"}
    d = digest.build_digest(area(), SINCE, sources(
        events=EVENTS, countries={"UKR": "Ukraine"}, history=history, status=status,
        scores={"UKR": {"score": 41.5, "level": "elevated"}}))
    assert d["baseline"] == watch.iso(SINCE - 3600)
    inst = [c for c in d["changes"] if c["what"] == "instability"]
    assert inst == [{"what": "instability", "iso3": "UKR", "country": "Ukraine", "from": 30.0,
                     "to": 41.5, "delta": 11.5, "level": "elevated",
                     "text": "Ukraine instability 41.5 (elevated), up 11.5 from 30.0 since "
                             "2026-11-17 10:06 UTC"}]
    started = {c["key"] for c in d["changes"] if c["what"] == "started"}
    ended = {c["key"] for c in d["changes"] if c["what"] == "ended"}
    assert started == {"fire:nifc:9", "weather:w1"}
    # The old warning ended; the old fire's feed is down, so it is not called ended.
    assert ended == {"weather:w0"}
    new = {i["key"]: i["new"] for i in d["items"] if i["lasting"]}
    assert new == {"fire:nifc:9": True, "outage:UKR": False, "weather:w1": True}
    assert any(n.startswith("Fires: no fire feed answered") for n in d["notes"])
    assert d["reading"] == {"t": NOW, "scores": {"UKR": 41.5}, "lasting": {
        "fire:nifc:9": "Big fire perimeter", "outage:UKR": "Internet outage in Ukraine",
        "weather:w1": "Wind warning [Severe]"}}


def test_first_digest_has_no_baseline_and_says_so():
    d = digest.build_digest(area(), SINCE, sources(
        events=EVENTS, countries={"UKR": "Ukraine"}, scores={"UKR": {"score": 12.0}}))
    assert d["baseline"] is None
    assert [c["what"] for c in d["changes"]] == ["instability"]
    assert d["changes"][0]["delta"] is None
    assert "no earlier reading" in d["changes"][0]["text"]
    assert all(i["new"] is None for i in d["items"] if i["lasting"])
    assert any("No earlier reading for this area" in n for n in d["notes"])


def test_digest_flag_is_kept_on_a_watch_area():
    made = area()
    assert made["digest"] is True
    plain = watch.make_rule({"kind": "area", "polygon": BOX}, now=NOW)
    assert plain["digest"] is False
    point = watch.make_rule({"kind": "event", "lat": 1.0, "lon": 1.0, "digest": True}, now=NOW)
    assert [r["id"] for r in digest.areas_of_interest([made, plain, point])] == ["aoi1"]


@pytest.mark.parametrize(("text", "want"), [
    ("", NOW - 86400.0),
    (str(NOW - 100), NOW - 100),
    (str((NOW - 100) * 1000), NOW - 100),
    ("2026-11-18T10:00:00Z", datetime(2026, 11, 18, 10, tzinfo=UTC).timestamp()),
    ("2026-11-18T12:00:00+02:00", datetime(2026, 11, 18, 10, tzinfo=UTC).timestamp()),
    ("2020-01-01T00:00:00Z", NOW - 90 * 86400.0),
])
def test_parse_since(text, want):
    assert digest.parse_since(text, NOW) == pytest.approx(want)


@pytest.mark.parametrize("text", ["yesterday", str(NOW + 3600), "nan"])
def test_parse_since_refuses(text):
    with pytest.raises(ValueError):
        digest.parse_since(text, NOW)


def test_thin_history():
    rows = [{"t": NOW - s, "scores": {}} for s in range(0, 3000, 60)]  # every minute, 50 min
    rows += [{"t": NOW - 3 * 86400 - s, "scores": {}} for s in range(0, 7200, 600)]  # 2 h
    rows += [{"t": NOW - 100 * 86400, "scores": {}}]  # too old
    kept = digest.thin_history(rows, NOW)
    recent = [r for r in kept if NOW - r["t"] < 86400]
    middle = [r for r in kept if 86400 <= NOW - r["t"] < 7 * 86400]
    assert 5 <= len(recent) <= 7 and 2 <= len(middle) <= 3
    assert all(NOW - r["t"] < 90 * 86400 for r in kept)
    assert [r["t"] for r in kept] == sorted(r["t"] for r in kept)


def test_html_escapes_and_credits():
    d = digest.build_digest(area(label="<b>x</b>"), SINCE, sources(events=[
        {"source": "conflict", "id": "c9", "lat": 48.0, "lon": 37.0, "time": NOW - 60,
         "title": "<script>alert(1)</script>", "url": "javascript:alert(1)"}]))
    d.pop("reading")
    page = digest.render_html({"since": "a", "until": "b", "areas": [d]})
    assert "<script>" not in page and "&lt;script&gt;" in page
    assert "&lt;b&gt;x&lt;/b&gt;" in page
    assert "javascript:" not in page
    assert "GeoConfirmed" in page and "Nothing is emailed or posted" in page


# ---------------------------------------------------------------------------
# Local files and the routes
# ---------------------------------------------------------------------------


def fake_common(events: list[dict[str, Any]] | None = None) -> Any:
    class Index:
        def locate(self, lat: float, lon: float, memo: bool = False) -> Any:
            class C:
                iso3, name = "UKR", "Ukraine"
            return C() if 44 < lat < 53 and 22 < lon < 41 else None

    async def gather(now: float) -> dict[str, Any]:
        return {"now": now, "events": EVENTS if events is None else events,
                "scores": {"UKR": {"score": 20.0, "level": "low"}}, "index": Index(),
                "status": ok_status()}

    return gather


def add_area(**extra: Any) -> dict[str, Any]:
    return watch.get_store().add_rule(area(**extra))


def test_digest_file_written_locally(monkeypatch, tmp_path, capsys):
    monkeypatch.setattr(digest, "gather_common", fake_common())
    add_area()
    assert digest.main(["write", "--hours", "24"]) == 0
    files = sorted((tmp_path / "digest").glob("digest-*.md"))
    assert len(files) == 1
    assert re.fullmatch(r"digest-\d{4}-\d{2}-\d{2}\.md", files[0].name)
    text = files[0].read_text(encoding="utf-8")
    assert "## Donbas" in text and "Nothing is emailed or posted" in text
    assert "Ukraine instability 20.0 (low)" in text
    assert (tmp_path / "digest" / digest.STATE_NAME).exists()
    assert "Nothing was sent" in capsys.readouterr().out


def test_cli_refuses_a_bad_since(capsys):
    assert digest.main(["write", "--since", "soon"]) == 2
    assert "ISO 8601" in capsys.readouterr().err


def test_readings_make_the_next_digest_compare(monkeypatch):
    import asyncio

    monkeypatch.setattr(digest, "gather_common", fake_common())
    add_area()
    first = asyncio.run(digest.digest_report(NOW - 7200, NOW))
    assert first["areas"][0]["baseline"] is None
    second = asyncio.run(digest.digest_report(NOW + 60, NOW + 1800))
    assert second["areas"][0]["baseline"] == watch.iso(NOW)
    assert digest.load_history("aoi1")[-1]["t"] == NOW + 1800


@pytest.fixture()
def api(monkeypatch: pytest.MonkeyPatch) -> TestClient:
    monkeypatch.setattr(digest, "gather_common", fake_common())
    app = FastAPI()
    app.include_router(digest_router)
    app.include_router(watch_router)
    return TestClient(app)


def test_route_renders_a_page_and_json(api):
    add_area()
    page = api.get("/api/digest")
    assert page.status_code == 200 and page.headers["content-type"].startswith("text/html")
    assert "VANTAGE DIGEST" in page.text and "Donbas" in page.text
    data = api.get("/api/digest", params={"format": "json", "since": "2026-11-18T00:00:00Z"})
    assert data.status_code == 200
    body = data.json()
    assert body["count"] == 1 and body["areas"][0]["area"]["id"] == "aoi1"
    assert body["since"] == "2026-11-18T00:00:00Z"
    assert "reading" not in body["areas"][0]
    md = api.get("/api/digest", params={"format": "md"})
    assert md.text.startswith("# Vantage digest")


def test_route_with_no_areas_says_how(api):
    body = api.get("/api/digest", params={"format": "json"}).json()
    assert body["count"] == 0 and body["notes"][0] == digest.NO_AREAS


def test_route_refuses_bad_since_and_unknown_area(api):
    r = api.get("/api/digest", params={"since": "tomorrow"})
    assert r.status_code == 422 and "ISO 8601" in r.json()["detail"]
    assert api.get("/api/digest", params={"area": "nope"}).status_code == 404


def test_area_flag_route(api):
    plain = watch.get_store().add_rule(watch.make_rule({"id": "w1", "kind": "area",
                                                        "polygon": BOX}, now=NOW))
    point = watch.get_store().add_rule(watch.make_rule(
        {"id": "p1", "kind": "event", "lat": 1.0, "lon": 1.0}, now=NOW))
    listed = api.get("/api/digest/areas").json()
    assert [(a["id"], a["digest"]) for a in listed["areas"]] == [("w1", False)]
    r = api.post(f"/api/digest/areas/{plain['id']}", json={"digest": True})
    assert r.status_code == 200 and r.json()["digest"] is True
    assert api.get("/api/digest/areas").json()["of_interest"] == 1
    assert api.post(f"/api/digest/areas/{point['id']}", json={"digest": True}).status_code == 422
    assert api.post("/api/digest/areas/none", json={"digest": True}).status_code == 404


def test_new_area_of_interest_through_the_watch_route(api):
    r = api.post("/api/watch/rules", json={"kind": "area", "polygon": BOX, "digest": True,
                                           "filter": "military", "label": "View"})
    assert r.status_code == 201 and r.json()["digest"] is True
    assert api.get("/api/digest/areas").json()["of_interest"] == 1


def test_write_route_writes_the_file(api, tmp_path):
    add_area()
    r = api.post("/api/digest/write")
    assert r.status_code == 200
    body = r.json()
    assert Path(body["path"]).parent == tmp_path / "digest"
    assert Path(body["path"]).read_text(encoding="utf-8").startswith("# Vantage digest")


def test_private_aircraft_entry_dropped():
    aviation.ingest({"now": NOW * 1000, "ac": [
        {"hex": "a1b2c3", "dbFlags": 8, "lat": 48.0, "lon": 37.0, "seen_pos": 1},
        {"hex": "ae0001", "dbFlags": 1, "flight": "RCH9", "lat": 48.0, "lon": 37.0,
         "seen_pos": 1}]}, now_s=NOW)
    store = watch.get_store()
    store.add_rule(area())
    store.commit([entry("ac:a1b2c3", "hex a1b2c3"), entry("ac:ae0001", "RCH9")], {"inside": {}},
                 ["aoi1"])
    rows = {r["key"]: r for r in digest.area_entries("aoi1", SINCE)}
    assert rows["ac:a1b2c3"]["private"] is True
    assert rows["ac:ae0001"]["military"] is True and rows["ac:ae0001"]["private"] is False
    d = digest.build_digest(area(), SINCE, sources(entries=list(rows.values())))
    assert d["counts"]["military"] == 1 and d["counts"]["aircraft"] == 0


def test_no_network_send_in_module():
    """The digest never mails or posts: no smtplib, no HTTP client, no webhook."""
    for path in (SRC / "digest.py", SRC / "routes" / "digest.py",
                 SRC / "templates" / "static" / "js" / "digest.js"):
        text = path.read_text(encoding="utf-8")
        for banned in ("smtplib", "email.mime", "sendmail", "httpx", "requests",
                       "urllib.request", "alerts.deliver", "SDA_WEBHOOK_URLS", "sendBeacon",
                       "mailto:"):
            assert banned not in text, (path.name, banned)
        posts = re.findall(r"[\w.]*\.post\(", text)
        assert all(p == "router.post(" for p in posts), (path.name, posts)
