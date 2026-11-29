"""Tests for the areas-of-interest digest panel (static/js/digest.js), under Node."""

from __future__ import annotations

import pytest

from tests import globe_ux_harness as h

pytestmark = pytest.mark.skipif(h.NODE is None, reason="node is not installed")

EXTRA = r"""
var CALLS = [];
var OPENED = [];
var _fetch = fetch;
fetch = function (url, init) {
  CALLS.push({ url: String(url), method: (init && init.method) || 'GET',
    body: init && init.body ? JSON.parse(init.body) : null });
  return _fetch(url, init);
};
window.open = function (u) { OPENED.push(u); };
window.localStorage = new FakeStorage();
var NOWMS = Date.now();
var AREAS = { areas: [
  { id: 'aoi1', label: 'Donbas', filter: 'any', polygon: [[36, 47.5], [38.5, 47.5], [38.5, 49.5],
    [36, 49.5]], digest: true, enabled: true },
  { id: 'w2', label: 'Strait', filter: 'sanctioned', polygon: [[56, 26], [57, 26], [57, 27]],
    digest: false, enabled: true }
], count: 2, of_interest: 1, dir: 'C:/digest', local_note: 'Kept locally.' };
var REPORT = { since: '2026-11-17T11:06:40Z', until: '2026-11-18T11:06:40Z', count: 1,
  credits: 'Conflict: GeoConfirmed.', notes: [], areas: [{
    area: { id: 'aoi1', label: 'Donbas', polygon: AREAS.areas[0].polygon },
    countries: [{ iso3: 'UKR', name: 'Ukraine' }],
    counts: { conflict: 2, earthquake: 0, fire: 1, outage: 1, weather: 0, military: 3,
      emergency: 0, sanctioned: 0, aircraft: 0, vessels: 0, total: 7 },
    changes: [{ what: 'instability', text: 'Ukraine instability 41.5 (elevated), up 11.5' }],
    items: [
      { kind: 'event', source: 'conflict', key: 'conflict:c1', title: 'Strike on depot',
        lat: 48.0, lon: 37.8, time: '2026-11-18 10:06 UTC', lasting: false, new: true,
        url: 'https://geoconfirmed.org/ukraine/c1', detail: '' },
      { kind: 'event', source: 'outage', key: 'outage:UKR', title: 'Internet outage in Ukraine',
        lat: null, lon: null, time: '', lasting: true, new: true, url: '', detail: '' }
    ],
    notes: ['Fires: no fire feed answered'] }] };
function serve() {
  route('/api/digest/areas', AREAS);
  route('/api/digest?', REPORT);
}
function withView(k) {
  k.ctx.viewer.camera.computeViewRectangle = function () {
    var r = Math.PI / 180;
    return { west: 30 * r, south: 45 * r, east: 40 * r, north: 50 * r };
  };
  var added = [];
  k.ctx.viewer.entities.add = function (e) { added.push(e); return e; };
  k.ctx.viewer.entities.remove = function (e) {
    var at = added.indexOf(e); if (at >= 0) added.splice(at, 1); };
  return added;
}
"""

SCENARIOS: dict[str, str] = {}


def scenario(name: str, body: str) -> None:
    assert name not in SCENARIOS
    SCENARIOS[name] = body


@pytest.fixture(scope="module")
def ran(tmp_path_factory) -> h.Ran:
    return h.run(tmp_path_factory.mktemp("digest"), ["digest.js"], SCENARIOS,
                 extra_prelude=EXTRA)


scenario("helpers", r"""
  var D = window.SDADigest;
  var now = 1795000000000;
  var hour = 3600000;
  return {
    first: D.visitWindow(null, now),
    same: D.visitWindow({ prev: now - 5 * hour, current: now - 10 * 60000 }, now),
    next: D.visitWindow({ prev: now - 50 * hour, current: now - 2 * hour }, now),
    since: [D.sinceFor('visit', now - 2 * hour, now), D.sinceFor('visit', null, now),
      D.sinceFor('24h', now - 2 * hour, now), D.sinceFor('7d', null, now),
      D.sinceFor('visit', now - 200 * 24 * hour, now)],
    text: [D.windowText('visit', now - 2 * hour, now - 2 * hour, now),
      D.windowText('visit', null, now - 24 * hour, now),
      D.windowText('7d', null, now - 7 * 24 * hour, now)],
    chips: D.countChips({ conflict: 2, earthquake: 0, military: 1, total: 3 }),
    url: D.digestUrl('', now - hour, 'json', 'a b'),
    rect: D.rectPolygon(30.123456, 45, 40, 50.000004)
  };
""")


def test_helpers(ran):
    r = ran["helpers"]
    now, hour = 1795000000000, 3600000
    assert r["first"] == {"since": None, "store": {"prev": None, "current": now}}
    # A reload within 30 minutes is the same visit: the window does not move.
    assert r["same"] == {"since": now - 5 * hour, "store": {"prev": now - 5 * hour,
                                                             "current": now}}
    assert r["next"] == {"since": now - 2 * hour, "store": {"prev": now - 2 * hour,
                                                             "current": now}}
    assert r["since"] == [now - 2 * hour, now - 24 * hour, now - 24 * hour,
                          now - 7 * 24 * hour, now - 90 * 24 * hour]
    assert r["text"][0] == "Since your last visit (2026-11-18 09:06 UTC, 2 h ago)"
    assert r["text"][1].startswith("First visit: the last 24 hours (")
    assert r["text"][2] == "Since 2026-11-11 11:06 UTC, 7 days ago"
    assert r["chips"] == [["conflict", "Conflict", 2], ["military", "Military", 1]]
    assert r["url"] == "/api/digest?since=2026-11-18T10%3A06%3A40Z&format=json&area=a%20b"
    assert r["rect"] == [[30.12346, 45], [40, 45], [40, 50], [30.12346, 50]]


scenario("static", r"""
  var k = makeCtx({ isStatic: true });
  window.SDADigest.init(k.ctx);
  return { text: k.ctx.mount.textContent, calls: CALLS.length };
""")


def test_static_demo_says_why(ran):
    r = ran["static"]
    assert "needs the live server" in r["text"] and r["calls"] == 0


scenario("lazy_then_render", r"""
  serve();
  var k = makeCtx({});
  var cards = [];
  k.ctx.showInfoCard = function (c) { cards.push(c); };
  window.SDADigest.init(k.ctx);
  await settle();
  var beforeOpen = requested('/api/digest?').length;
  var areasAsked = requested('/api/digest/areas').length;
  var panel = byClass(k.ctx.mount, 'panel')[0];
  var h3 = byTag(k.ctx.mount, 'H3')[0];
  panel.classList.remove('collapsed');
  panel.sdaOnOpen();
  await wait(5);
  await settle();
  var status = byClass(k.ctx.mount, 'dg-status')[0].textContent;
  var chips = byClass(k.ctx.mount, 'dg-chip').map(function (c) { return c.textContent; });
  var changes = byClass(k.ctx.mount, 'dg-change').map(function (c) { return c.textContent; });
  var items = byClass(k.ctx.mount, 'dg-item');
  var news = byClass(k.ctx.mount, 'dg-new').length;
  items[0].fire('click');
  var stored = JSON.parse(window.localStorage.getItem('sda.digest.visit'));
  var areaNames = byClass(k.ctx.mount, 'dg-areaitem').map(function (a) { return a.textContent; });
  var boxes = byTag(byClass(k.ctx.mount, 'dg-areaitem')[0], 'INPUT').map(function (b) {
    return b.checked; });
  return { beforeOpen: beforeOpen, areasAsked: areasAsked, after: requested('/api/digest?'),
    status: status, chips: chips, changes: changes, items: items.length, news: news,
    card: cards[0], flown: k.ctx.viewer.camera.flown.destination, stored: stored,
    areaNames: areaNames, boxes: boxes,
    notes: byClass(k.ctx.mount, 'dg-note').map(function (n) { return n.textContent; }),
    credits: byClass(k.ctx.mount, 'dg-source')[0].textContent,
    local: CALLS.every(function (c) { return c.url.indexOf('/api/') === 0; }) };
""")


def test_digest_reads_on_first_open_and_renders(ran):
    r = ran["lazy_then_render"]
    # Nothing heavy until the panel is opened: only the cheap areas list.
    assert r["beforeOpen"] == 0 and r["areasAsked"] == 1
    assert len(r["after"]) == 1 and "format=json" in r["after"][0]
    assert r["status"].startswith("First visit: the last 24 hours (")
    assert r["status"].endswith("1 area of interest.")
    assert r["chips"] == ["Conflict 2", "Fires 1", "Outages 1", "Military 3"]
    assert r["changes"] == ["Ukraine instability 41.5 (elevated), up 11.5"]
    assert r["items"] == 2 and r["news"] == 1
    assert r["card"]["type"] == "digest item" and r["card"]["name"] == "Strike on depot"
    assert ["SOURCE", "https://geoconfirmed.org/ukraine/c1"] in r["card"]["rows"]
    assert r["flown"]["lon"] == 37.8 and r["flown"]["lat"] == 48.0
    assert r["stored"]["prev"] is None and isinstance(r["stored"]["current"], (int, float))
    assert r["areaNames"][0].startswith("Donbas") and r["boxes"] == [True]
    assert "Fires: no fire feed answered" in r["notes"]
    assert "Nothing is emailed or posted" in " ".join(r["notes"])
    assert r["credits"] == "Conflict: GeoConfirmed."
    assert r["local"] is True  # every request goes to this server, nowhere else


scenario("since_last_visit", r"""
  serve();
  var two = NOWMS - 2 * 3600000;
  window.localStorage.setItem('sda.digest.visit', JSON.stringify({ prev: NOWMS - 50 * 3600000,
    current: two }));
  var k = makeCtx({});
  window.SDADigest.init(k.ctx);
  await window.SDADigest.refresh();
  var url = requested('/api/digest?')[0];
  var since = decodeURIComponent(url.split('since=')[1].split('&')[0]);
  await window.SDADigest.refresh();  // a second read in the same visit keeps the window
  var again = decodeURIComponent(requested('/api/digest?')[1].split('since=')[1].split('&')[0]);
  return { since: since, again: again, want: new Date(two).toISOString().slice(0, 19) + 'Z',
    status: byClass(k.ctx.mount, 'dg-status')[0].textContent };
""")


def test_since_your_last_visit(ran):
    r = ran["since_last_visit"]
    assert r["since"] == r["want"] and r["again"] == r["want"]
    assert r["status"].startswith("Since your last visit (") and "2 h ago" in r["status"]


scenario("actions", r"""
  serve();
  route('/api/watch/rules', { id: 'n1', label: 'Kyiv view', kind: 'area', digest: true });
  route('/api/digest/areas/', { id: 'w2', digest: true });
  route('/api/digest/write', { name: 'digest-2026-11-18.md',
    path: 'C:/Users/x/AppData/Local/sda/digest/digest-2026-11-18.md', areas: 1 });
  var k = makeCtx({});
  var added = withView(k);
  window.SDADigest.init(k.ctx);
  await settle();
  byTag(k.ctx.mount, 'INPUT').filter(function (i) { return i.type === 'text'; })[0].value =
    'Kyiv view';
  byText(k.ctx.mount, 'ADD VIEW AS AREA')[0].fire('click');
  await settle(20);
  var addCall = CALLS.filter(function (c) { return c.url === '/api/watch/rules'; })[0];
  var formNote = byClass(k.ctx.mount, 'dg-note').map(function (n) { return n.textContent; })
    .filter(function (t) { return t.indexOf('Added') === 0; })[0];
  var box = byTag(byClass(k.ctx.mount, 'dg-areaitem')[1], 'INPUT')[0];
  box.checked = true;
  box.fire('change');
  await settle(20);
  var flagCall = CALLS.filter(function (c) { return c.url === '/api/digest/areas/w2'; })[0];
  byText(k.ctx.mount, 'SAVE FILE')[0].fire('click');
  await settle(20);
  var writeCall = CALLS.filter(function (c) { return c.url.indexOf('/api/digest/write') === 0;
    })[0];
  var saved = byClass(k.ctx.mount, 'dg-status')[0].textContent;
  byText(k.ctx.mount, 'OPEN PAGE')[0].fire('click');
  byText(k.ctx.mount, 'SHOW AREAS ON MAP')[0].fire('click');
  return { addCall: addCall, formNote: formNote, flagCall: flagCall, writeCall: writeCall,
    saved: saved, opened: OPENED, drawn: added.map(function (e) {
      return [e.name, e.properties.type, e.properties.detail_rows[0]]; }),
    hideLabel: byText(k.ctx.mount, 'HIDE AREAS ON MAP').length };
""")


def test_add_view_flag_save_and_draw(ran):
    r = ran["actions"]
    add = r["addCall"]
    assert add["method"] == "POST"
    assert add["body"] == {"kind": "area", "polygon": [[30, 45], [40, 45], [40, 50], [30, 50]],
                           "digest": True, "filter": "military", "targets": "both",
                           "label": "Kyiv view"}
    assert r["formNote"] == ("Added Kyiv view. It is also a watch area, checked every "
                             "minute.")
    assert r["flagCall"]["method"] == "POST" and r["flagCall"]["body"] == {"digest": True}
    assert r["writeCall"]["method"] == "POST"
    assert r["saved"] == ("Saved digest-2026-11-18.md in C:/Users/x/AppData/Local/sda/digest. "
                          "Nothing was sent.")
    assert len(r["opened"]) == 1 and r["opened"][0].startswith("/api/digest?since=")
    assert "format" not in r["opened"][0]
    # Only areas of interest are drawn, and each says what it is when clicked.
    assert r["drawn"] == [["Donbas", "area of interest",
                           ["TYPE", "area of interest (a watch area marked IN DIGEST)"]]]
    assert r["hideLabel"] == 1


scenario("server_error", r"""
  route('/api/digest/areas', AREAS);
  route('/api/digest?', { detail: 'since is in the future.' }, 422);
  var k = makeCtx({});
  window.SDADigest.init(k.ctx);
  var got = await window.SDADigest.refresh();
  var status = byClass(k.ctx.mount, 'dg-status')[0];
  return { got: got, text: status.textContent, error: status.has('dg-error'),
    refreshEnabled: !byText(k.ctx.mount, 'REFRESH')[0].disabled };
""")


def test_server_error_is_a_sentence(ran):
    r = ran["server_error"]
    assert r["got"] is None and r["error"] is True and r["refreshEnabled"] is True
    assert r["text"] == "The digest did not load: since is in the future."


scenario("no_areas", r"""
  route('/api/digest/areas', { areas: [], count: 0 });
  route('/api/digest?', { since: 'a', until: 'b', count: 0, areas: [], notes: ['none'] });
  var k = makeCtx({});
  window.SDADigest.init(k.ctx);
  await window.SDADigest.refresh();
  return byClass(k.ctx.mount, 'dg-note').map(function (n) { return n.textContent; });
""")


def test_no_areas_says_how_to_add_one(ran):
    notes = ran["no_areas"]
    assert any(n.startswith("No areas of interest yet.") for n in notes)
    assert any(n.startswith("No watch areas yet.") for n in notes)
