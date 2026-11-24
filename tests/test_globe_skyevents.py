"""Tests for the sky events panel (static/js/skyevents.js), run under Node (task B15).

The calendar runs on the real astronomy-engine 2.1.19, the file the browser loads, kept
in tests/data/astronomy-engine (its SHA-384 is checked against skyview.js's pin), so the
eclipse and meteor dates below are the library's own answers. The transit list is fed a
recorded-shape /api/transits answer through the fake fetch. Offline.
"""

from __future__ import annotations

import base64
import hashlib
import re
from pathlib import Path

import pytest

from tests.globe_vm import JS_DIR, NODE, run_scenarios, value

pytestmark = pytest.mark.skipif(NODE is None, reason="node is not installed")

ROOT = Path(__file__).resolve().parent.parent
ASTRO = ROOT / "tests" / "data" / "astronomy-engine" / "astronomy.browser.min.js"
MODULES = [str(ASTRO), "skyevents.js"]

PRELUDE = r"""
Cartesian3.fromDegreesArray = function (a) {
  var out = [];
  for (var i = 0; i + 1 < a.length; i += 2) out.push(Cartesian3.fromDegrees(a[i], a[i + 1], 0));
  return out;
};
var ENTERED = [];
window.SDASkyView = { ASTRO_SRC: 'x', ASTRO_SRI: 'y',
  enter: function (o) { ENTERED.push(o); return Promise.resolve(true); } };
var TRANSITS = {
  norad_id: 25544, name: 'ISS (ZARYA)', body: 'sun', days: 14, near_miss_deg: 1.0,
  tle_epoch: '2026-03-22T03:54:40+00:00', tle_age_days: 0.0,
  warning: 'The element set\'s epoch is 9.0 days before the start of this search.',
  accuracy: 'Geometry: ... The limit is the TLE ... Check again with a fresh element set.',
  transits: [
    { t: '2026-03-22T10:09:40.386+00:00', kind: 'transit', body: 'sun', sep_deg: 0.0412,
      body_radius_deg: 0.2675, duration_s: 0.59, range_km: 431.2, sat_az_deg: 141.2,
      sat_el_deg: 72.4, body_az_deg: 141.0, body_el_deg: 72.4, centreline_km: 2.31,
      centreline_bearing_deg: 47.0, centreline_compass: 'NE', path_width_km: 4.23,
      centreline: [[8.90, 43.10], [8.95, 43.15], [9.00, 43.20]], tle_age_days: 0.26,
      stale: false },
    { t: '2026-03-25T11:00:00.000+00:00', kind: 'near_miss', body: 'sun', sep_deg: 0.62,
      body_radius_deg: 0.2675, duration_s: 0, range_km: 900.1, sat_az_deg: 200,
      sat_el_deg: 25, body_az_deg: 199, body_el_deg: 25, centreline_km: null,
      centreline_bearing_deg: null, centreline_compass: null, path_width_km: null,
      centreline: [], tle_age_days: 3.3, stale: true },
    { t: '2026-04-12T09:00:00.000+00:00', kind: 'indicative', geometric_kind: 'transit',
      body: 'sun', sep_deg: 0.1, body_radius_deg: 0.2675, duration_s: 0.5, range_km: 450,
      sat_az_deg: 150, sat_el_deg: 60, body_az_deg: 150, body_el_deg: 60, centreline_km: 4.0,
      centreline_bearing_deg: 90, centreline_compass: 'E', path_width_km: 4.4,
      centreline: [[9.0, 43.2], [9.1, 43.3]], tle_age_days: 21.2, stale: true }
  ]
};
function ctxFor(mount, extra) {
  var v = makeViewer();
  var cards = [];
  var c = { viewer: v, mount: mount, api: '', isStatic: false,
    simNow: function () { return new Date(Date.UTC(2026, 2, 22, 0, 0, 0)); },
    showInfoCard: function (o) { cards.push(o); } };
  Object.keys(extra || {}).forEach(function (k) { c[k] = extra[k]; });
  c.cards = cards;
  return c;
}
function textOf(e) {
  var s = e._text || e.textContent || '';
  (e.children || []).forEach(function (c) { s += ' ' + textOf(c); });
  return s;
}
function findAll(e, pred, out) {
  out = out || [];
  if (pred(e)) out.push(e);
  (e.children || []).forEach(function (c) { findAll(c, pred, out); });
  return out;
}
function click(b) {
  (b.listeners.click || []).forEach(function (fn) {
    fn({ stopPropagation: function () {} });
  });
}
"""

SCENARIOS = {
    "eclipse_2027": r"""
      var ev = SDASkyEvents.list(25.69, 32.64, Date.UTC(2027, 6, 1), 60);
      return ev.filter(function (e) { return e.kind === 'solar-eclipse'; })
        .map(function (e) {
          return { t: e.t, title: e.title, visible: e.visible, detail: e.detail };
        });
    """,
    "meteors_2026": r"""
      var ev = SDASkyEvents.list(51.5, 0, Date.UTC(2026, 6, 1), 184);
      return ev.filter(function (e) { return e.kind === 'meteor'; })
        .map(function (e) { return { code: e.body, t: e.t, lit: e.moon_lit, detail: e.detail }; });
    """,
    "year_2026": r"""
      var ev = SDASkyEvents.list(34.05, -118.25, Date.UTC(2026, 0, 1), 365);
      return ev.map(function (e) { return { kind: e.kind, t: e.t, title: e.title,
        visible: e.visible }; });
    """,
    "refuses": r"""
      var out = [];
      try { SDASkyEvents.list(95, 0, 0, 10); } catch (e) { out.push(e.message); }
      var keep = window.Astronomy; delete window.Astronomy;
      try { SDASkyEvents.list(10, 0, 0, 10); } catch (e) { out.push(e.message); }
      window.Astronomy = keep;
      return out;
    """,
    "panel_list_and_open": r"""
      var mount = document.createElement('div');
      var c = ctxFor(mount);
      var times = [];
      c.setSimTime = function (d) { times.push(d.getTime()); };
      SDASkyEvents.init(c);
      SDASkyEvents.setPosition({ lat: 51.5, lon: -0.1 });
      var days = findAll(mount, function (e) {
        return e.tagName === 'INPUT' && e.value === '60';
      })[0];
      days.value = '20';
      var evs = await SDASkyEvents.runList();
      var buttons = findAll(mount, function (e) { return e.className.indexOf('se-ev') === 0; });
      click(buttons[0]);
      await settle();
      return { n: evs.length, buttons: buttons.length, text: textOf(mount), entered: ENTERED,
        times: times, firstT: evs[0].t };
    """,
    "aims": r"""
      var p = { lat: 25.69, lon: 32.64 };
      var ev = SDASkyEvents.list(p.lat, p.lon, Date.UTC(2027, 6, 1), 60);
      var ecl = ev.filter(function (e) { return e.kind === 'solar-eclipse' && e.visible; })[0];
      var gem = SDASkyEvents.list(p.lat, p.lon, Date.UTC(2026, 11, 1), 20)
        .filter(function (e) { return e.body === 'GEM'; })[0];
      return { eclipse: SDASkyEvents.aimFor(ecl, p), gem: SDASkyEvents.aimFor(gem, p),
        none: SDASkyEvents.aimFor({ t: 0, title: 'x' }, p) };
    """,
    "panel_bad_days": r"""
      var mount = document.createElement('div');
      SDASkyEvents.init(ctxFor(mount));
      SDASkyEvents.setPosition({ lat: 51.5, lon: -0.1 });
      var days = findAll(mount, function (e) {
        return e.tagName === 'INPUT' && e.value === '60';
      })[0];
      days.value = '9000';
      await SDASkyEvents.runList();
      return textOf(mount);
    """,
    "transits_listed_and_drawn": r"""
      route('/api/transits', TRANSITS);
      var mount = document.createElement('div');
      var c = ctxFor(mount);
      SDASkyEvents.init(c);
      SDASkyEvents.setPosition({ lat: 9.0, lon: 43.2 });
      var a = await SDASkyEvents.runTransits();
      var rows = findAll(mount, function (e) { return e.className.indexOf('se-ev') === 0; });
      function described() {
        return SDASkyEvents.drawn().map(function (e) {
          return { type: e.properties.type, rows: e.properties.detail_rows,
            line: !!e.polyline, n: e.polyline ? e.polyline.positions.length : 0,
            colour: e.polyline ? e.polyline.material : null }; });
      }
      click(rows[0]);
      var drawn = described();
      var cards = c.cards.length;
      click(rows[2]);
      var indicative = described();
      return { req: REQUESTS.filter(function (u) { return u.indexOf('/api/transits') === 0; }),
        text: textOf(mount), drawn: drawn, cards: cards, flown: !!c.viewer.camera.flown,
        indicative: indicative, rowClasses: rows.map(function (r) { return r.className; }) };
    """,
    "transits_errors": r"""
      var out = {};
      route('/api/transits', { detail: 'Satellite 99999 is not in the loaded catalog, so its ' +
        'transits cannot be worked out. Load its element set or pick another object.' }, 404);
      var mount = document.createElement('div');
      SDASkyEvents.init(ctxFor(mount));
      SDASkyEvents.setPosition({ lat: 9.0, lon: 43.2 });
      await SDASkyEvents.runTransits();
      out.missing = textOf(mount);
      route('/api/transits', {});
      await SDASkyEvents.runTransits();
      out.unreadable = textOf(mount);
      window.fetch = function () { return Promise.reject(new Error('offline')); };
      await SDASkyEvents.runTransits();
      out.offline = textOf(mount);
      var m2 = document.createElement('div');
      SDASkyEvents.init(ctxFor(m2, { isStatic: true }));
      out.isStatic = textOf(m2);
      return out;
    """,
}


@pytest.fixture(scope="module")
def ran(tmp_path_factory):
    return run_scenarios(tmp_path_factory.mktemp("skyevents"), MODULES, SCENARIOS, PRELUDE)


def _iso(ms: float) -> str:
    from datetime import UTC, datetime

    return datetime.fromtimestamp(ms / 1000, UTC).isoformat()


def test_vendored_library_is_the_one_the_browser_loads():
    sky = (JS_DIR / "skyview.js").read_text(encoding="utf-8")
    pinned = re.search(r"ASTRO_SRI = '(sha384-[^']+)'", sky).group(1)
    digest = base64.b64encode(hashlib.sha384(ASTRO.read_bytes()).digest()).decode()
    assert pinned == "sha384-" + digest
    assert "astronomy-engine@2.1.19" in sky


def test_eclipse_2027_08_02_found(ran):
    found = value(ran, "eclipse_2027")
    total = [e for e in found if e["visible"]]
    assert len(total) == 1
    # Luxor's maximum: 10:05 UTC (NASA puts greatest eclipse at 10:07 TD, 25.5 N 33.2 E).
    assert _iso(total[0]["t"]).startswith("2027-08-02T10:0")
    assert total[0]["title"] == "Total solar eclipse"
    assert "100% of the Sun covered" in total[0]["detail"]
    assert "Totality lasts" in total[0]["detail"]


def test_meteor_peaks_2026(ran):
    peaks = {m["code"]: m for m in value(ran, "meteors_2026")}
    gem = _iso(peaks["GEM"]["t"])
    assert "2026-12-12" <= gem[:10] <= "2026-12-14"
    assert _iso(peaks["PER"]["t"])[:10] in ("2026-08-12", "2026-08-13")
    assert _iso(peaks["ORI"]["t"])[:10] in ("2026-10-21", "2026-10-22")
    # Every peak carries the Moon's light, and the shower facts come from IMO's table.
    assert all(0 <= m["lit"] <= 1 for m in peaks.values())
    assert "ZHR 150" in peaks["GEM"]["detail"] and "Moon" in peaks["GEM"]["detail"]
    assert "radio and radar only" not in peaks["GEM"]["detail"]


def test_year_has_each_kind_on_published_dates(ran):
    ev = value(ran, "year_2026")
    kinds = {e["kind"] for e in ev}
    assert kinds == {"solar-eclipse", "lunar-eclipse", "moon-phase", "opposition",
                     "elongation", "conjunction", "meteor"}
    assert ev == sorted(ev, key=lambda e: e["t"])

    def day(title):
        return [_iso(e["t"])[:10] for e in ev if e["title"] == title]

    assert day("Jupiter at opposition") == ["2026-01-10"]
    assert day("Saturn at opposition") == ["2026-10-04"]
    assert "2026-06-09" in day("Venus and Jupiter 1.6 deg apart")
    # Los Angeles sees the 2026-03-03 total lunar eclipse; the 2026-08-12 total solar
    # eclipse (Greenland, Iceland, Spain) is not seen there.
    lunar = [e for e in ev if e["kind"] == "lunar-eclipse" and _iso(e["t"])[:10] == "2026-03-03"]
    assert lunar and lunar[0]["visible"] and lunar[0]["title"] == "Total lunar eclipse"
    aug = [e for e in ev if e["kind"] == "solar-eclipse" and _iso(e["t"])[:10] == "2026-08-12"]
    assert aug and aug[0]["visible"] is False


def test_refuses_a_bad_position_and_a_missing_library(ran):
    assert value(ran, "refuses") == ["bad position", "astronomy-engine is not loaded"]


def test_panel_lists_and_opens_the_sky_at_the_event(ran):
    got = value(ran, "panel_list_and_open")
    assert got["n"] > 0 and got["buttons"] == got["n"]
    assert "events in 20 days" in got["text"]
    assert got["entered"][0]["lat"] == 51.5 and got["entered"][0]["lon"] == -0.1
    assert got["times"] == [got["firstT"]]  # through the page's setter, out of live mode
    assert "IMO 2026 Meteor Shower Calendar" in got["text"]
    assert "astronomy-engine (Don Cross, MIT)" in got["text"]


def test_panel_says_why_it_refuses(ran):
    assert "Days must be between 1 and 400" in value(ran, "panel_bad_days")


def test_transits_listed_and_drawn(ran):
    got = value(ran, "transits_listed_and_drawn")
    assert len(got["req"]) == 1
    assert "norad=25544" in got["req"][0] and "body=sun" in got["req"][0]
    assert "lat=9&lon=43.2" in got["req"][0]
    text = got["text"]
    assert "1 Sun transit and 1 near miss" in text
    assert "Sun transit, 0.59 s. Centre line 2.3 km NE, path 4.2 km wide." in text
    assert "The centre line passes more than 50 km away" in text
    assert "over 3 days old" in text
    assert "TLE epoch 2026-03-22T03:54:40+00:00" in text
    assert "9.0 days before the start of this search" in text
    # Every drawn entity says what it is when clicked.
    assert got["drawn"] and all(d["type"] and d["rows"] for d in got["drawn"])
    line = [d for d in got["drawn"] if d["line"]][0]
    assert line["type"] == "Transit centre line" and line["n"] == 3
    labels = [r[0] for r in line["rows"]]
    assert "TLE epoch" in labels and "Accuracy" in labels and "Path width" in labels
    assert got["cards"] == 1 and got["flown"]


def test_old_element_set_events_read_as_indicative(ran):
    got = value(ran, "transits_listed_and_drawn")
    text = got["text"]
    # counted apart from real transits, flagged on the row, and explained
    assert "1 Sun transit and 1 near miss" in text
    assert "1 more is indicative only: the element set is over 14 days from it." in text
    assert "INDICATIVE" in text
    assert "Indicative only, the element set is 21 days from this" in text
    assert got["rowClasses"][2].endswith("se-ind") and "se-ind" not in got["rowClasses"][0]
    line = [d for d in got["indicative"] if d["line"]][0]
    assert line["type"] == "Indicative transit centre line"
    rows = dict(line["rows"])
    assert rows["Kind"] == "Indicative transit"
    assert rows["Warning"].startswith("Indicative only: the element set is over 14 days")
    drawn = [d for d in got["drawn"] if d["line"]][0]
    assert line["colour"] != drawn["colour"]


def test_transit_failures_give_a_sentence(ran):
    got = value(ran, "transits_errors")
    assert "not in the loaded catalog" in got["missing"]
    assert "an answer this panel cannot read" in got["unreadable"]
    assert "The server did not answer the transit search." in got["offline"]
    assert "needs the server" in got["isStatic"]


def test_meteor_table_matches_imo():
    text = (JS_DIR / "skyevents.js").read_text(encoding="utf-8")
    for row in ("code: 'GEM', name: 'Geminids', lon: 262.2, zhr: 150, ra: 112, dec: 33",
                "code: 'PER', name: 'Perseids', lon: 140.0, zhr: 100, ra: 48, dec: 58",
                "code: 'QUA', name: 'Quadrantids', lon: 283.15, zhr: 80, ra: 230, dec: 49"):
        assert row in text


def test_page_mounts_the_module():
    page = (ROOT / "src" / "sda" / "templates" / "worldview.html").read_text(encoding="utf-8")
    assert '<div id="ext-skyevents"></div>' in page
    assert '<script src="static/js/skyevents.js"></script>' in page
    assert page.count("{ global: 'SDASkyEvents', mount: 'ext-skyevents' }") == 1


def test_events_aim_the_sky_at_their_body(ran):
    got = value(ran, "aims")
    # The Sun at Luxor's 2027 totality stands 82 deg up (astronomy-engine's own local answer).
    assert got["eclipse"]["el"] == pytest.approx(81.8, abs=0.5)
    assert 0 <= got["gem"]["az"] < 360 and -90 <= got["gem"]["el"] <= 90
    assert got["none"] is None
