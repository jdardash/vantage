"""Tests for the globe's Wikipedia, photos and I'm Feeling Lucky module (static/js/knowledge.js).

The JavaScript runs under Node's `vm` with the DOM stub and vector fake Cesium from
tests/globe_vm.py; nothing touches the network. /api/wiki/* and /api/lucky answer
from the fake fetch table with rows shaped like sda.knowledge's.
"""

from __future__ import annotations

from pathlib import Path

import pytest

from tests.globe_vm import JS_DIR, NODE, run_scenarios, value

ROOT = Path(__file__).resolve().parent.parent
PAGE = ROOT / "src" / "sda" / "templates" / "worldview.html"
MODULE = JS_DIR / "knowledge.js"

pytestmark = pytest.mark.skipif(NODE is None, reason="node is not installed")

PRELUDE = r"""
Cesium.HeightReference = { NONE: 0, CLAMP_TO_GROUND: 1 };
Cesium.VerticalOrigin = { CENTER: 0, BOTTOM: 1 };
Cesium.LabelStyle = { FILL: 0, FILL_AND_OUTLINE: 2 };
Cesium.DistanceDisplayCondition = function (a, b) { this.near = a; this.far = b; };
var INTEL = [];
var CARDS = [];
var v = makeViewer();
var mount = new El('div');
document.body.appendChild(mount);
var info = new El('div'); info.id = 'entity-info'; document.body.appendChild(info);
var ctx = { viewer: v, mount: mount, api: '', isStatic: false,
  addIntelItem: function (t) { INTEL.push(t); },
  showInfoCard: function (c) { CARDS.push(c); info.replaceChildren(); } };
var THUMB = 'https://upload.wikimedia.org/wikipedia/commons/thumb/a/a8/Dala.jpg/330px-Dala.jpg';
var ARTICLES = { articles: [
  { title: 'Kano (city)', lat: 12, lon: 8.516667, dist_m: 3.6, pageid: 508782 },
  { title: 'Kurmi Market', lat: 12, lon: 8.516667, dist_m: 3.6, pageid: 12283343 },
  { title: 'Kano Emirate Council', lat: 12, lon: 8.516667, dist_m: 3.6, pageid: 42525724 },
  { title: 'Gidan Rumfa', lat: 11.9956, lon: 8.5197, dist_m: 600.2, pageid: 9 }
], count: 4, attribution: 'Wikipedia contributors, CC BY-SA 4.0' };
var SUMMARY = { title: 'Kano (city)', description: 'Capital city of Kano State, Nigeria',
  extract: 'Kano is a city in northern Nigeria and the capital of Kano State.',
  thumb_url: THUMB, page_url: 'https://en.wikipedia.org/wiki/Kano_(city)',
  attribution: 'Wikipedia contributors, CC BY-SA 4.0' };
var PHOTOS = { photos: [
  { title: 'Dala Hill', file: 'File:Dala Hill.jpg', lat: 12.01, lon: 8.51, dist_m: 1300,
    pageid: 5, thumb_url: THUMB,
    page_url: 'https://commons.wikimedia.org/wiki/File:Dala_Hill.jpg',
    author: 'Ann Example', license: 'CC BY-SA 4.0', description: 'View from the hill',
    taken: '2019-02-01' },
  { title: 'Bad link', file: 'File:Bad.jpg', lat: 12.02, lon: 8.52, dist_m: 2300, pageid: 6,
    thumb_url: 'https://evil.example/x.jpg', page_url: 'javascript:alert(1)',
    author: '', license: '', description: '', taken: '' }
], count: 2, attribution: 'Wikimedia Commons' };
route('/api/wiki/nearby', ARTICLES);
route('/api/wiki/summary', SUMMARY);
route('/api/wiki/photos', PHOTOS);
function calls(prefix) {
  return REQUESTS.filter(function (u) { return u.indexOf(prefix) === 0; });
}
function pins(kind) {
  var ds = v.dataSources.list.filter(function (d) { return d.name === 'sda-knowledge'; })[0];
  return ds ? ds.entities.values.filter(function (e) { return !kind || e.sdaKind === kind; })
    : [];
}
function statusText() { return byClass(mount, 'kn-status')[0].textContent; }
function wait(ms) { return new Promise(function (r) { setTimeout(r, ms); }); }
function near() { setCamera(v, 8.5167, 12.0, 3000); }
"""

SCENARIOS: dict[str, str] = {}


def scenario(name: str, body: str) -> None:
    assert name not in SCENARIOS
    SCENARIOS[name] = body


scenario("helpers", r"""
var K = SDAKnowledge;
var rows = K.spread([{ title: 'a', lat: 12, lon: 8.5 }, { title: 'b', lat: 12, lon: 8.5 },
  { title: 'c', lat: 12, lon: 8.5 }, { title: 'd', lat: 13, lon: 9 }]);
var spots = {};
rows.forEach(function (r) { spots[r.plat.toFixed(6) + ',' + r.plon.toFixed(6)] = 1; });
var far = rows.reduce(function (mx, r) {
  return Math.max(mx, Math.abs(r.plat - r.lat), Math.abs(r.plon - r.lon)); }, 0);
return {
  radius: [K.radiusForHeight(465), K.radiusForHeight(5000), K.radiusForHeight(30000),
    K.radiusForHeight(NaN)],
  fetch: [K.needsFetch(null, { lat: 0, lon: 0, radius: 1000 }),
    K.needsFetch({ lat: 0, lon: 0, radius: 1000 }, { lat: 0.001, lon: 0, radius: 1000 }),
    K.needsFetch({ lat: 0, lon: 0, radius: 1000 }, { lat: 0.005, lon: 0, radius: 1000 }),
    K.needsFetch({ lat: 0, lon: 0, radius: 1000 }, { lat: 0, lon: 0, radius: 2000 })],
  spots: Object.keys(spots).length, shared: rows.map(function (r) { return r.shared; }),
  single: [rows[3].plat, rows[3].plon], far: far < 0.001,
  labels: Object.keys(K.labelPicks([{ kind: 'event' }, { kind: 'city' }, { kind: 'landmark' },
    {}, { kind: 'edu' }, { kind: 'event' }, {}, {}, { title: '2013 Kano bus bombing' }, {}, {},
    {}, {}])).map(Number),
  kindRow: K.articleRows({ kind: 'landmark', lat: 1, lon: 2 })[0],
  dist: [K.formatDistance(3.6), K.formatDistance(1500), K.formatDistance(10000)],
  pos: K.formatPosition(-33.87, -77.04),
  safe: [K.safeImage('https://upload.wikimedia.org/x.jpg'), K.safeImage('https://evil.example/x'),
    K.safeLink('https://en.wikipedia.org/wiki/X'), K.safeLink('javascript:alert(1)')]
};
""")

scenario("far", r"""
SDAKnowledge.init(ctx);
await SDAKnowledge.setEnabled(true);
await settle();
return { requests: calls('/api/wiki').length, status: statusText(), pins: pins().length };
""")

scenario("near", r"""
near();
SDAKnowledge.init(ctx);
await SDAKnowledge.setEnabled(true);
await settle();
var ps = pins('wiki');
var spots = {};
ps.forEach(function (e) { spots[e.position.x.toFixed(1) + ',' + e.position.y.toFixed(1)] = 1; });
return {
  url: calls('/api/wiki/nearby')[0],
  count: ps.length, spots: Object.keys(spots).length,
  named: ps.every(function (e) { return !!e.name && e.properties.type === 'Wikipedia article' &&
    e.properties.detail_rows.length > 0 && typeof e.sdaPick === 'function'; }),
  clamped: ps[0].billboard.heightReference === 1 &&
    ps[0].billboard.disableDepthTestDistance === Infinity,
  label: !!ps[0].label && ps[0].label.distanceDisplayCondition.far,
  image: ps[0].billboard.image.indexOf('data:image/svg+xml') === 0,
  status: statusText(), enabled: SDAKnowledge.isEnabled(),
  pressed: byTag(mount, 'BUTTON')[0].getAttribute('aria-pressed')
};
""")

scenario("article_card", r"""
near();
SDAKnowledge.init(ctx);
await SDAKnowledge.setEnabled(true);
await settle();
pins('wiki')[0].sdaPick();
var loading = info.textContent;
await settle();
var img = byTag(info, 'IMG')[0];
var a = byTag(info, 'A')[0];
return { card: CARDS[0].name, type: CARDS[0].type,
  rows: CARDS[0].rows.map(function (r) { return r[0]; }),
  loading: loading.indexOf('Loading') >= 0,
  summaryUrl: calls('/api/wiki/summary')[0],
  img: img && img.getAttribute('src'), href: a && a.getAttribute('href'),
  target: a && a.getAttribute('target'),
  text: info.textContent };
""")

scenario("stale_card", r"""
near();
SDAKnowledge.init(ctx);
await SDAKnowledge.setEnabled(true);
await settle();
pins('wiki')[0].sdaPick();
pins('wiki')[3].sdaPick();   // a second card opens before the first summary lands
await settle();
return { cards: CARDS.length, imgs: byTag(info, 'IMG').length, last: CARDS[1].name };
""")

scenario("photos", r"""
near();
SDAKnowledge.init(ctx);
await SDAKnowledge.setPhotos(true);
await settle();
var ps = pins('photos');
ps[0].sdaPick();
var first = { img: byTag(info, 'IMG')[0].getAttribute('src'),
  href: byTag(info, 'A')[0].getAttribute('href'), text: info.textContent,
  rows: CARDS[0].rows };
ps[1].sdaPick();
return { count: ps.length, type: ps[0].properties.type, first: first,
  badImgs: byTag(info, 'IMG').length, badLinks: byTag(info, 'A').length,
  badText: info.textContent, wikiCalls: calls('/api/wiki/nearby').length,
  status: statusText() };
""")

scenario("error", r"""
route('/api/wiki/nearby', { articles: [], count: 0,
  error: 'Wikipedia did not answer (offline or busy); move the map to try again.' });
near();
SDAKnowledge.init(ctx);
await SDAKnowledge.setEnabled(true);
await settle();
var said = statusText();
v.camera.moveEnd.raiseEvent();
await wait(450);
await settle();
return { said: said, pins: pins().length, asked: calls('/api/wiki/nearby').length };
""")

scenario("offline", r"""
route('/api/wiki/nearby', {}, 503);
near();
SDAKnowledge.init(ctx);
await SDAKnowledge.setEnabled(true);
await settle();
return { status: statusText(), pins: pins().length };
""")

scenario("moves", r"""
near();
SDAKnowledge.init(ctx);
await SDAKnowledge.setEnabled(true);
await settle();
setCamera(v, 8.5170, 12.0, 3000);      // 30 m: the same answer still covers the view
v.camera.moveEnd.raiseEvent();
await wait(450); await settle();
var small = calls('/api/wiki/nearby').length;
setCamera(v, 8.60, 12.0, 3000);        // 9 km east
v.camera.moveEnd.raiseEvent();
await wait(450); await settle();
var moved = calls('/api/wiki/nearby').length;
setCamera(v, 8.60, 12.0, 900000);      // up past 50 km: pins go
v.camera.moveEnd.raiseEvent();
await wait(450); await settle();
return { small: small, moved: moved, high: pins().length, status: statusText(),
  last: calls('/api/wiki/nearby')[1] };
""")

scenario("off", r"""
near();
SDAKnowledge.init(ctx);
await SDAKnowledge.setEnabled(true);
await SDAKnowledge.setPhotos(true);
await settle();
var both = [pins('wiki').length, pins('photos').length];
await SDAKnowledge.setEnabled(false);
return { both: both, after: [pins('wiki').length, pins('photos').length],
  enabled: SDAKnowledge.isEnabled() };
""")

scenario("lucky", r"""
route('/api/lucky', { title: 'Kano (city)', lat: 12, lon: 8.516667, pageid: 508782,
  extract: SUMMARY.extract, thumb_url: THUMB, page_url: SUMMARY.page_url,
  description: SUMMARY.description, source: 'wikipedia',
  attribution: 'Wikipedia contributors, CC BY-SA 4.0' });
SDAKnowledge.init(ctx);
buttonNamed(mount, "I'M FEELING LUCKY").fire('click');
await settle();
var dest = v.camera.flown && v.camera.flown.destination;
var g = Cesium.Cartographic.fromCartesian(dest);
var pin = pins('lucky')[0];
return { lat: g.latitude * 180 / Math.PI, lon: g.longitude * 180 / Math.PI,
  alt: Math.round(g.height), card: CARDS[0] && CARDS[0].name,
  img: byTag(info, 'IMG').length, text: info.textContent, status: statusText(),
  pin: pin && [pin.name, pin.properties.type, typeof pin.sdaPick],
  summaryCalls: calls('/api/wiki/summary').length };
""")

scenario("lucky_fallback", r"""
route('/api/lucky', { title: 'London', lat: 51.51, lon: -0.12, wiki: 'London',
  page_url: 'https://en.wikipedia.org/wiki/London', source: 'fallback',
  note: 'Wikipedia did not answer, so this is one of the app\'s own places instead.' });
SDAKnowledge.init(ctx);
await SDAKnowledge.lucky();
await settle();
return { status: statusText(), card: CARDS[0].name, text: info.textContent };
""")

scenario("lucky_down", r"""
route('/api/lucky', {}, 503);
SDAKnowledge.init(ctx);
await SDAKnowledge.lucky();
var btn = buttonNamed(mount, "I'M FEELING LUCKY");
return { status: statusText(), flown: !!v.camera.flown,
  disabled: btn.getAttribute('disabled') };
""")

scenario("static", r"""
ctx.isStatic = true;
near();
SDAKnowledge.init(ctx);
await SDAKnowledge.setEnabled(true);
await SDAKnowledge.lucky();
await settle();
return { status: statusText(), requests: REQUESTS.length };
""")


@pytest.fixture(scope="module")
def ran(tmp_path_factory: pytest.TempPathFactory) -> dict:
    return run_scenarios(tmp_path_factory.mktemp("knowledge"), ["knowledge.js"], SCENARIOS,
                         PRELUDE)


def test_helpers(ran):
    r = value(ran, "helpers")
    assert r["radius"] == [1000, 5000, 10000, 10000]
    assert r["fetch"] == [True, False, True, True]
    assert r["spots"] == 4 and r["shared"] == [3, 3, 3, 1]
    assert r["single"] == [13, 9] and r["far"] is True
    # things to look at first; then the nearest area or event fills the tenth label
    assert r["labels"] == [0, 2, 3, 4, 6, 7, 9, 10, 11, 12]
    assert r["kindRow"] == ["KIND", "Landmark"]
    assert r["dist"] == ["4 m", "1.5 km", "10 km"]
    assert r["pos"] == "33.8700 S, 77.0400 W"
    assert r["safe"] == ["https://upload.wikimedia.org/x.jpg", None,
                         "https://en.wikipedia.org/wiki/X", None]


def test_nothing_asked_from_far_away(ran):
    r = value(ran, "far")
    assert r["requests"] == 0 and r["pins"] == 0
    assert "below 50 km" in r["status"]


def test_wikipedia_pins_say_what_they_are(ran):
    r = value(ran, "near")
    assert "lat=12.0000&lon=8.5167&radius_m=3000" in r["url"]
    assert r["count"] == 4 and r["spots"] == 4  # three articles on one point spread apart
    assert r["named"] is True and r["clamped"] is True
    assert r["label"] == 3000 and r["image"] is True
    assert r["status"] == "4 articles within 3.0 km."
    assert r["enabled"] is True and r["pressed"] == "true"


def test_article_card_has_extract_picture_and_link(ran):
    r = value(ran, "article_card")
    assert r["card"] == "Kano (city)" and r["type"] == "Wikipedia article"
    assert "SOURCE" in r["rows"] and "SHARED" in r["rows"]
    assert r["loading"] is True
    assert r["summaryUrl"] == "/api/wiki/summary?title=Kano%20(city)"
    assert r["img"].startswith("https://upload.wikimedia.org/")
    assert r["href"] == "https://en.wikipedia.org/wiki/Kano_(city)" and r["target"] == "_blank"
    assert "Kano is a city in northern Nigeria" in r["text"]
    assert "CC BY-SA 4.0" in r["text"]


def test_late_summary_never_lands_on_another_card(ran):
    r = value(ran, "stale_card")
    assert r["cards"] == 2 and r["last"] == "Gidan Rumfa"
    assert r["imgs"] == 1  # only the open card's picture


def test_photo_pins_and_card(ran):
    r = value(ran, "photos")
    assert r["count"] == 2 and r["type"] == "Photo (Wikimedia Commons)"
    assert r["first"]["img"].startswith("https://upload.wikimedia.org/")
    assert r["first"]["href"] == "https://commons.wikimedia.org/wiki/File:Dala_Hill.jpg"
    assert "Ann Example" in r["first"]["text"] and "CC BY-SA 4.0" in r["first"]["text"]
    assert ["LICENCE", "CC BY-SA 4.0"] in r["first"]["rows"]
    assert r["badImgs"] == 0 and r["badLinks"] == 0  # foreign or script URLs never reach the page
    assert "licence on the file page" in r["badText"]
    assert r["wikiCalls"] == 0
    assert r["status"] == "2 photos within 3.0 km."


def test_wikipedia_trouble_is_a_sentence(ran):
    r = value(ran, "error")
    assert r["said"].startswith("Wikipedia did not answer")
    assert r["pins"] == 0 and r["asked"] == 2  # asked again on the next move


def test_offline_server_is_a_sentence(ran):
    r = value(ran, "offline")
    assert r["status"] == "Wikipedia did not load (HTTP 503); move the map to try again."
    assert r["pins"] == 0


def test_camera_moves(ran):
    r = value(ran, "moves")
    assert r["small"] == 1 and r["moved"] == 2
    assert "lon=8.6000" in r["last"]
    assert r["high"] == 0 and "below 50 km" in r["status"]


def test_layers_turn_off(ran):
    r = value(ran, "off")
    assert r["both"] == [4, 2]
    assert r["after"] == [0, 2] and r["enabled"] is False


def test_feeling_lucky_flies_and_opens_the_card(ran):
    r = value(ran, "lucky")
    assert abs(r["lat"] - 12) < 1e-6 and abs(r["lon"] - 8.516667) < 1e-6
    assert r["alt"] == 2500
    assert r["card"] == "Kano (city)" and r["img"] == 1
    assert "Kano is a city" in r["text"] and r["summaryCalls"] == 0
    assert r["status"] == "Flying to Kano (city)."
    assert r["pin"] == ["Kano (city)", "Wikipedia article", "function"]


def test_feeling_lucky_fallback_says_so(ran):
    r = value(ran, "lucky_fallback")
    assert r["status"].startswith("Wikipedia did not answer") and "London" in r["status"]
    assert r["card"] == "London" and "own places" in r["text"]


def test_feeling_lucky_down_is_a_sentence(ran):
    r = value(ran, "lucky_down")
    assert "could not reach the server" in r["status"]
    assert r["flown"] is False and r["disabled"] is None


def test_static_build_says_so(ran):
    r = value(ran, "static")
    assert "live server" in r["status"] and r["requests"] == 0


def test_page_wiring():
    page = PAGE.read_text(encoding="utf-8")
    assert '<script src="static/js/knowledge.js"></script>' in page
    assert "{ global: 'SDAKnowledge', mount: 'ext-knowledge' }" in page
    assert '<div id="ext-knowledge"></div>' in page


def test_module_text_rules():
    text = MODULE.read_text(encoding="utf-8")
    assert all(ord(ch) < 128 for ch in text)
    assert ".innerHTML" not in text and "eval(" not in text
    assert "global.SDAKnowledge = " in text
    assert "Wikipedia contributors (CC BY-SA 4.0)" in text and "Wikimedia" in text
