"""Tests for sda.camera_sources: keyless agency cameras, the HLS CORS probe, live_video.

Offline: the parsers read trimmed live captures under tests/data/cameras (taken
2026-11-23), the probe runs against httpx.MockTransport, and the stream route's
lookup is monkeypatched.
"""

from __future__ import annotations

import json
import shutil
import subprocess
from pathlib import Path

import httpx
import pytest
from fastapi.testclient import TestClient

from sda import camera_sources, cameras
from sda.api import app
from sda.camera_sources import (
    EXTRA_SOURCES,
    ExtraSource,
    fetch_extra,
    locate_mdot,
    normalize_extra_url,
    probe_hls_url,
    select_sources,
    served_feed_path,
)
from sda.cameras import FEED_KINDS

FIXTURES = Path(__file__).resolve().parent / "data" / "cameras"
JS = Path(__file__).resolve().parent.parent / "src" / "sda" / "templates" / "static" / "js"


def _fixture(name: str):
    return json.loads((FIXTURES / f"{name}.json").read_text(encoding="utf-8"))


def _feature(cam_id, lat, lon, feed_type="image", feed_url="", stream_url="", source="argus_x",
             direct=True, name=None):
    return {
        "type": "Feature",
        "geometry": {"type": "Point", "coordinates": [lon, lat]},
        "properties": {
            "id": cam_id, "name": name or cam_id, "type": "traffic", "source": source,
            "feedType": feed_type, "feedUrl": feed_url, "streamUrl": stream_url,
            "directEligible": direct,
        },
    }


# --- parsers -----------------------------------------------------------------


@pytest.mark.parametrize("source", EXTRA_SOURCES, ids=lambda s: s.name)
def test_parser_reads_its_fixture(source):
    rows = list(source.parse(_fixture(source.name)))
    assert len(rows) == 3
    assert all(r.source == source.name and r.feed_kind in FEED_KINDS for r in rows)
    assert all(-90 <= r.lat <= 90 and -180 <= r.lon <= 180 for r in rows)
    assert len({r.id for r in rows}) == 3


def test_private_hosts_are_dropped():
    assert normalize_extra_url("http://cam1.ddns.net/video.mjpg") == ""
    assert normalize_extra_url("http://user:pw@example.gov/x.jpg") == ""
    assert normalize_extra_url("https://511.idaho.gov/map/Cctv/1") == "https://511.idaho.gov/map/Cctv/1"


def test_scotland_is_link_only():
    # Traffic Scotland's terms forbid linking to the images: a link, never a feed.
    rows = list(camera_sources.parse_scotland(_fixture("traffic-scotland")))
    assert {r.feed_kind for r in rows} == {"page"}
    assert not any(r.playable for r in rows)
    assert rows[0].name == "M8 Kingston Br" and rows[0].city == "Strathclyde, Scotland"
    assert rows[0].page_url.startswith("https://www.traffic.gov.scot/")


def test_mdot_rows_point_at_their_site():
    rows = list(camera_sources.parse_mdot(_fixture("mdot-mississippi")))
    first = rows[0]
    assert first.id == "mdot-mississippi:1" and first.feed_kind == "hls" and first.playable
    assert first.feed_url == "https://www.mdottraffic.com/mapbubbles/camerasite.aspx?site=1"
    assert first.name == "I-55 at Lakeland Dr"


def test_mdot_locates_the_stream_in_a_site_page():
    html = (FIXTURES / "mdot-site.html").read_text(encoding="utf-8")
    stream, still = locate_mdot(html)
    assert stream == "https://streamingjxn4.mdottraffic.com/rtplive/010406.stream/playlist.m3u8"
    assert still.startswith("https://streamingjxn4.mdottraffic.com/thumbnail?application=rtplive")
    assert locate_mdot("<html>no camera</html>") is None
    # another host never passes the pattern
    evil = "https://evil.example.com/thumbnail?application=a&streamname=b.stream"
    assert locate_mdot(evil) is None


def test_idaho_rows_have_place_names_and_skip_neighbours():
    payload = _fixture("idaho-511")
    rows = list(camera_sources.parse_idaho(payload))
    assert all(r.feed_url.startswith("https://511.idaho.gov/map/Cctv/") for r in rows)
    assert all(not r.name.startswith("ITD camera") for r in rows)
    payload["data"][0]["source"] = "UDOT"
    assert len(list(camera_sources.parse_idaho(payload))) == 2


def test_parsers_survive_junk():
    for src in EXTRA_SOURCES:
        assert list(src.parse(None)) == []
        assert list(src.parse({"results": "x", "d": 3, "data": [None, 1, "x"]})) == []


def test_select_sources():
    assert select_sources("all") == EXTRA_SOURCES
    assert [s.name for s in select_sources("idaho-511, mdot-mississippi")] == [
        "idaho-511", "mdot-mississippi"]
    assert select_sources("") == ()
    with pytest.raises(ValueError, match="unknown camera source"):
        select_sources("nowhere")


def test_ibi511_loader_pages_and_merges():
    template = _fixture("idaho-511")["data"][0]
    calls = []

    def handler(request: httpx.Request) -> httpx.Response:
        calls.append(str(request.url))
        start = json.loads(request.url.params["query"])["start"]
        ids = range(1, 101) if start == 0 else range(101, 102)
        return httpx.Response(200, json={"recordsTotal": 101,
                                         "data": [dict(template, id=i) for i in ids]})

    with httpx.Client(transport=httpx.MockTransport(handler)) as client:
        rows = fetch_extra(select_sources("idaho-511")[0], client)
    assert len(calls) == 2
    assert len(rows) == 101 and rows[-1].id == "idaho-511:101"


def test_ibi511_short_read_raises():
    def handler(request: httpx.Request) -> httpx.Response:
        return httpx.Response(200, json={"recordsTotal": 500, "data": []})

    with httpx.Client(transport=httpx.MockTransport(handler)) as client:
        assert camera_sources._load_ibi511(client, camera_sources.IDAHO_URL)["data"] == []

    page = _fixture("idaho-511")

    def short(request: httpx.Request) -> httpx.Response:
        start = json.loads(request.url.params["query"])["start"]
        return httpx.Response(200, json={"recordsTotal": 500,
                                         "data": page["data"] if start == 0 else []})

    with httpx.Client(transport=httpx.MockTransport(short)) as client, \
            pytest.raises(RuntimeError, match="short read"):
        camera_sources._load_ibi511(client, camera_sources.IDAHO_URL)


# --- building with extras and opened HLS -------------------------------------


def _summary_features():
    return [
        _feature("h1", 40.0, -75.0, "m3u8", stream_url="https://video.example.gov/a/playlist.m3u8",
                 direct=False),
        _feature("m1", 41.0, -75.0, "mjpeg", feed_url="https://cam.example.gov/video.mjpg"),
        _feature("i1", 42.0, -75.0, "image", feed_url="https://cam.example.gov/1.jpg"),
        _feature("p1", 43.0, -75.0, "iframe", feed_url="https://www.example.gov/camera/1"),
    ]


@pytest.fixture
def tmp_catalog(tmp_path):
    cat = cameras.CameraCatalog(tmp_path / cameras.DB_NAME)
    cameras.build_database(_summary_features(), cat.path, hls_hosts={"video.example.gov"})
    yield cat
    cat.close()


def test_summary_counts_live_video(tmp_catalog):
    # fixture db: one hls, one mjpeg, one image, one page
    assert tmp_catalog.summary()["live_video"] == 2


def test_hls_stays_closed_without_cors(tmp_path):
    cat = cameras.CameraCatalog(tmp_path / cameras.DB_NAME)
    report = cameras.build_database(_summary_features(), cat.path, hls_hosts=set())
    try:
        assert report.hls_opened == 0
        assert cat.summary()["live_video"] == 1
    finally:
        cat.close()


def test_hls_probe_receives_samples_per_host(tmp_path):
    seen = {}

    def probe(samples):
        seen.update(samples)
        return {"video.example.gov"}

    report = cameras.build_database(_summary_features(), tmp_path / "c.sqlite", hls_hosts=probe)
    assert report.hls_opened == 1
    assert seen == {"video.example.gov": ["https://video.example.gov/a/playlist.m3u8"]}


def test_bundled_cors_hosts_are_hostnames():
    assert len(camera_sources.CORS_HLS_HOSTS) > 50
    assert all(h == h.lower() and "/" not in h and h for h in camera_sources.CORS_HLS_HOSTS)
    assert not any(cameras.is_private_host(h) for h in camera_sources.CORS_HLS_HOSTS)


def test_extras_win_over_an_argus_copy(tmp_path):
    idaho = list(camera_sources.parse_idaho(_fixture("idaho-511")))
    copy = _feature("argus-id", idaho[0].lat, idaho[0].lon, feed_url=idaho[0].feed_url,
                    source="opencctv_state511", name="Idaho Camera 1")
    cat = cameras.CameraCatalog(tmp_path / cameras.DB_NAME)
    report = cameras.build_database([copy], cat.path, extra_rows=idaho)
    try:
        assert report.extra == 3 and report.copies == 1
        hits = cat.search(idaho[0].name)
        assert hits and hits[0]["name"] == idaho[0].name
        assert cat.summary()["count"] == 3
    finally:
        cat.close()


def test_import_cli_with_extras(tmp_path, monkeypatch, capsys):
    src = tmp_path / "argus.geojson"
    src.write_text(json.dumps({"type": "FeatureCollection", "features": [
        _feature("ms-old", 32.3, -90.1, "m3u8", source="opencctv_msdot",
                 stream_url="https://streamingshvn1.mdottraffic.com/rtplive/1.stream/playlist.m3u8"),
        *_summary_features(),
    ]}), encoding="utf-8")
    db = tmp_path / "cams.sqlite"

    def fake_fetch(source, client):
        if source.name == "idaho-511":
            raise httpx.ConnectError("refused")
        return list(source.parse(_fixture(source.name)))

    monkeypatch.setattr(camera_sources, "fetch_extra", fake_fetch)
    assert cameras.main(["import", "--from", str(src), "--db", str(db), "--extra", "all"]) == 0
    out = capsys.readouterr().out
    assert "idaho-511: not read" in out and "mdot-mississippi: 3 cameras" in out
    cat = cameras.CameraCatalog(db)
    try:
        s = cat.summary()
        # 4 Argus rows + 3 Scotland + 3 MDOT; the stale opencctv_msdot row is superseded
        assert s["count"] == 10
        assert s["extra_sources"] == ["traffic-scotland", "mdot-mississippi"]
        assert "Mississippi Department of Transportation" in s["attribution"]
    finally:
        cat.close()
    assert cameras.main(["import", "--from", str(src), "--db", str(db), "--extra", "nope"]) == 2


# --- the probe -------------------------------------------------------------------

ORIGIN = camera_sources.PROBE_ORIGIN


def _probe_client(segment_cors=True, playlist_cors="*", redirect_to=None):
    def handler(request: httpx.Request) -> httpx.Response:
        assert request.headers.get("origin") == ORIGIN
        if request.url.path == "/live/playlist.m3u8":
            if redirect_to:
                return httpx.Response(302, headers={"location": redirect_to})
            headers = {"access-control-allow-origin": playlist_cors} if playlist_cors else {}
            return httpx.Response(200, headers=headers,
                                  text="#EXTM3U\n#EXT-X-VERSION:3\nchunk_1.m3u8\n")
        if request.url.path == "/live/chunk_1.m3u8":
            headers = {"access-control-allow-origin": ORIGIN} if segment_cors else {}
            return httpx.Response(200, headers=headers, text="#EXTM3U\n")
        return httpx.Response(404)

    return httpx.Client(transport=httpx.MockTransport(handler))


URL = "https://video.example.gov/live/playlist.m3u8"


def test_probe_passes_cors_on_playlist_and_child():
    with _probe_client() as c:
        assert probe_hls_url(c, URL) is True


def test_probe_fails_without_cors_on_child_or_playlist():
    with _probe_client(segment_cors=False) as c:
        assert probe_hls_url(c, URL) is False
    with _probe_client(playlist_cors="https://someone.else") as c:
        assert probe_hls_url(c, URL) is False
    with _probe_client(playlist_cors="") as c:
        assert probe_hls_url(c, URL) is False


def test_probe_rechecks_every_redirect_hop():
    with _probe_client(redirect_to="http://192.168.1.10/live/playlist.m3u8") as c:
        assert probe_hls_url(c, URL) is False
    with _probe_client(redirect_to="https://cam.ddns.net/live/playlist.m3u8") as c:
        assert probe_hls_url(c, URL) is False
    with _probe_client(redirect_to="http://127.0.0.1/live/playlist.m3u8") as c:
        assert probe_hls_url(c, URL) is False


def test_probe_hls_hosts_any_sample_passes():
    with _probe_client() as c:
        ok = camera_sources.probe_hls_hosts(
            {"video.example.gov": ["https://video.example.gov/dead.m3u8", URL],
             "other.example.gov": ["https://other.example.gov/x.m3u8"]},
            client=c, workers=2)
    assert ok == {"video.example.gov"}


# --- routes -----------------------------------------------------------------------


@pytest.fixture
def mdot_client(tmp_path, monkeypatch):
    monkeypatch.setenv(cameras.CAMERA_DIR_ENV, str(tmp_path))
    cameras.reset_catalog()
    rows = list(camera_sources.parse_mdot(_fixture("mdot-mississippi")))
    cameras.build_database(_summary_features(), tmp_path / cameras.DB_NAME, extra_rows=rows)
    camera_sources._mdot_cache.clear()
    yield TestClient(app)
    cameras.reset_catalog()


def _rid(client, name):
    hits = client.get("/api/cameras/search", params={"q": name}).json()["cameras"]
    return hits[0]["rid"]


def test_detail_carries_feed_path_only_for_located_streams(mdot_client):
    rid = _rid(mdot_client, "I-55 at Lakeland")
    d = mdot_client.get(f"/api/cameras/{rid}").json()
    assert d["feed_path"] == f"/api/cameras/{rid}/stream"
    other = mdot_client.get(f"/api/cameras/{_rid(mdot_client, 'm1')}").json()
    assert other["feed_path"] == ""
    elsewhere = {"source": "mdot-mississippi", "feed_url": "https://x.org/", "rid": 1}
    assert served_feed_path(elsewhere) == ""


def test_stream_route_redirects_to_the_current_server(mdot_client, monkeypatch):
    rid = _rid(mdot_client, "I-55 at Lakeland")
    asked = []

    async def fake_locate(site_url, client=None):
        asked.append(site_url)
        return locate_mdot((FIXTURES / "mdot-site.html").read_text(encoding="utf-8"))

    monkeypatch.setattr("sda.routes.cameras.locate_mdot_stream", fake_locate)
    r = mdot_client.get(f"/api/cameras/{rid}/stream", follow_redirects=False)
    assert r.status_code == 302
    assert r.headers["location"].endswith("/rtplive/010406.stream/playlist.m3u8")
    assert asked == ["https://www.mdottraffic.com/mapbubbles/camerasite.aspx?site=1"]
    still = mdot_client.get(f"/api/cameras/{rid}/stream?still=1", follow_redirects=False)
    assert "thumbnail" in still.headers["location"]


def test_stream_route_failures_say_why(mdot_client, monkeypatch):
    rid = _rid(mdot_client, "I-55 at Lakeland")

    async def none(site_url, client=None):
        return None

    monkeypatch.setattr("sda.routes.cameras.locate_mdot_stream", none)
    r = mdot_client.get(f"/api/cameras/{rid}/stream", follow_redirects=False)
    assert r.status_code == 404 and "no live stream" in r.json()["detail"]
    other = _rid(mdot_client, "m1")
    assert mdot_client.get(f"/api/cameras/{other}/stream").status_code == 400
    assert mdot_client.get("/api/cameras/999999/stream").status_code == 404


@pytest.mark.anyio
async def test_locate_mdot_stream_refuses_other_urls_and_caches():
    calls = []

    def handler(request: httpx.Request) -> httpx.Response:
        calls.append(str(request.url))
        return httpx.Response(200, text=(FIXTURES / "mdot-site.html").read_text(encoding="utf-8"))

    camera_sources._mdot_cache.clear()
    async with httpx.AsyncClient(transport=httpx.MockTransport(handler)) as c:
        assert await camera_sources.locate_mdot_stream("https://evil.example.com/", c) is None
        site = "https://www.mdottraffic.com/mapbubbles/camerasite.aspx?site=1"
        first = await camera_sources.locate_mdot_stream(site, c)
        again = await camera_sources.locate_mdot_stream(site, c)
    assert first == again and first is not None
    assert calls == [site]
    camera_sources._mdot_cache.clear()


def test_summary_route_reports_live_video(mdot_client):
    s = mdot_client.get("/api/cameras/summary").json()
    # the three MDOT sites are live HLS, plus the fixture's mjpeg; the closed hls host
    # (video.example.gov) is not in the bundled CORS list
    assert s["live_video"] == 4


# --- the globe module ---------------------------------------------------------------

NODE = shutil.which("node")


@pytest.mark.skipif(NODE is None, reason="node is not installed")
def test_feed_plan_uses_the_served_path():
    script = r"""
const vm = require('vm'), fs = require('fs');
const box = { console };
box.window = box;
vm.createContext(box);
vm.runInContext(fs.readFileSync(process.argv[1], 'utf8'), box);
const P = box.SDACameras.feedPlan;
const out = [
  P({ rid: 7, feed: 'hls', feed_url: 'https://www.mdottraffic.com/mapbubbles/camerasite.aspx?site=1',
      feed_path: '/api/cameras/7/stream', page_url: '' }, 'http://h'),
  P({ rid: 7, feed: 'hls', feed_url: 'https://v.example.gov/a.m3u8',
      feed_path: 'https://evil.example.com/x', page_url: '' }, ''),
  P({ rid: 8, feed: 'hls', feed_url: 'https://v.example.gov/a.m3u8', page_url: '' }, '')
];
process.stdout.write(JSON.stringify(out));
"""
    res = subprocess.run([NODE, "-e", script, str(JS / "cameras.js")], capture_output=True,
                         text=True, timeout=20, check=True)
    served, bad, plain = json.loads(res.stdout)
    assert served["mode"] == "hls" and served["src"] == "http://h/api/cameras/7/stream"
    assert bad["src"] == "https://v.example.gov/a.m3u8"
    assert plain["src"] == "https://v.example.gov/a.m3u8"


def test_extra_source_shape():
    src = EXTRA_SOURCES[0]
    assert isinstance(src, ExtraSource) and src.url.startswith("https://") and src.publisher
    assert all(s.licence for s in EXTRA_SOURCES)
