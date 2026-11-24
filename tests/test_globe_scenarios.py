"""Tests for saved scenarios (static/js/scenarios.js) under Node's `vm`.

A scenario is the share-link hash (camera, time, layers, selected satellite, contacts,
catalog group) plus every `sda.` setting the globe modules keep in localStorage. The
storage here is a Web Storage stand-in with `length` and `key(i)`, which is how the
module enumerates the keys. Imported files are someone else's text, so the import
checks are the review focus: only `sda.` keys with string values, under 64 KB, never
the scenario list's own key, and names never through innerHTML.
"""

from __future__ import annotations

import pytest

from tests.globe_vm import JS_DIR, NODE, run_scenarios, value

pytestmark = pytest.mark.skipif(NODE is None, reason="node is not installed")

EXTRA = r"""
function Store() { this.data = {}; this.order = []; this.full = false; }
Store.prototype.getItem = function (k) { return k in this.data ? this.data[k] : null; };
Store.prototype.setItem = function (k, v) {
  if (this.full) throw new Error('QuotaExceededError');
  if (!(k in this.data)) this.order.push(k);
  this.data[k] = String(v);
};
Store.prototype.removeItem = function (k) {
  if (!(k in this.data)) return;
  delete this.data[k];
  this.order.splice(this.order.indexOf(k), 1);
};
Store.prototype.key = function (i) { return i < this.order.length ? this.order[i] : null; };
Object.defineProperty(Store.prototype, 'length', { get: function () {
  return this.order.length; } });
function bigText(n) { var s = ''; while (s.length < n) s += 'xxxxxxxxxxxxxxxx'; return s; }
function file(settings, extra) {
  var o = { v: 1, id: 'abc', name: 'Theirs', saved: '2026-11-20T21:00:00.000Z',
    hash: 'v=1&l=satellites', settings: settings || {} };
  Object.keys(extra || {}).forEach(function (k) { o[k] = extra[k]; });
  return JSON.stringify(o);
}
function mountPanel(storage, opened) {
  window.localStorage = storage;
  var mount = document.createElement('div');
  document.body.appendChild(mount);
  window.SDAScenarios.init({ mount: mount, addIntelItem: function () {},
    getShareHash: function () { return 'v=1&c=30.50000,50.45000,1200000,0.00,-90.00,0.00' +
      '&l=satellites,conflict&sel=25544&t=2026-11-20T21:00:00.000Z'; },
    openShareHash: function (h) { opened.push(h); } });
  return mount;
}
"""

SCENARIOS: dict[str, str] = {}


def scenario(name: str, body: str) -> None:
    assert name not in SCENARIOS
    SCENARIOS[name] = body


@pytest.fixture(scope="module")
def ran(tmp_path_factory):
    return run_scenarios(tmp_path_factory.mktemp("scenarios"), ["scenarios.js"], SCENARIOS,
                         extra_prelude=EXTRA)


scenario("roundtrip", r"""
  var S = window.SDAScenarios;
  var st = new Store();
  var store = S.createStore(st);
  var a = store.save('  Ukraine at night  ', '#v=1&l=conflict', { 'sda.x': '1' });
  store.save('', 'v=1&l=satellites', {});
  var names = store.list().map(function (s) { return s.name; });
  store.remove(a.scenario.id);
  return { names: names, after_remove: store.list().length };
""")

scenario("limit", r"""
  var store = window.SDAScenarios.createStore(new Store());
  for (var i = 0; i < 50; i++) store.save('s' + i, 'v=1', {});
  var r = store.save('one more', 'v=1', {});
  return r.ok ? 'saved' : r.error;
""")

scenario("capture", r"""
  var st = new Store();
  st.setItem('sda.orbitviz.colorMode', 'type');
  st.setItem('sda.scenarios.v1', '[]');
  st.setItem('other.key', 'x');
  st.setItem('sda.maptools.v1.prefs', '{"units":"metric"}');
  return Object.keys(window.SDAScenarios.captureSettings(st)).sort();
""")

scenario("rejects", r"""
  var store = window.SDAScenarios.createStore(new Store());
  var texts = [
    '{not json',
    file({}, { v: 2 }),
    file({ 'other.key': 'x' }),
    file({ 'sda.scenarios.v1': '[]' }),
    file({ 'sda.x': 5 }),
    file({ 'sda.big': bigText(70000) })
  ];
  var out = texts.map(function (t) { var r = store.importJson(t); return r.ok ? 'ok' : r.error; });
  if (store.list().length !== 0) throw new Error('a rejected file was stored');
  return out;
""")

scenario("reimport", r"""
  var store = window.SDAScenarios.createStore(new Store());
  var a = store.save('Kerch strait', 'v=1&l=maritime', { 'sda.maritime.v1': 'on' });
  var r = store.importJson(store.exportJson(a.scenario.id));
  return { ok: r.ok, same_name: r.scenario.name === 'Kerch strait',
    new_id: r.scenario.id !== a.scenario.id };
""")

scenario("restore", r"""
  var st = new Store();
  var opened = [];
  window.SDAScenarios.restore(st, { v: 1, id: 'a', name: 'n', saved: '', hash: 'v=1&l=satellites',
    settings: { 'sda.viewmode.v1': 'dark' } }, function (h) {
      opened.push({ h: h, written: st.getItem('sda.viewmode.v1') }); });
  return { written: opened[0].written, opened: opened[0].h };
""")

scenario("restore_refuses_tampered", r"""
  var st = new Store();
  var opened = [];
  var r = window.SDAScenarios.restore(st, { v: 1, id: 'a', name: 'n', saved: '', hash: 'v=1',
    settings: { 'sda.scenarios.v1': '[]' } }, function (h) { opened.push(h); });
  return { ok: r.ok, error: r.error, opened: opened.length, list: st.getItem('sda.scenarios.v1') };
""")

scenario("oversize_settings_left_out", r"""
  var store = window.SDAScenarios.createStore(new Store());
  var r = store.save('Big', 'v=1', { 'sda.maptools.v1.drawings': bigText(70000),
    'sda.visuals.v1': '{}' });
  return { ok: r.ok, skipped: r.skipped, kept: Object.keys(r.scenario.settings) };
""")

scenario("storage_full", r"""
  var st = new Store();
  var store = window.SDAScenarios.createStore(st);
  st.full = true;
  var r = store.save('x', 'v=1', {});
  return { ok: r.ok, error: r.error, listed: store.list().length };
""")

scenario("rename", r"""
  var store = window.SDAScenarios.createStore(new Store());
  var a = store.save('Old', 'v=1', {});
  return { blank: store.rename(a.scenario.id, '   '), ok: store.rename(a.scenario.id, 'New'),
    missing: store.rename('nope', 'x'), name: store.list()[0].name };
""")

scenario("describe", r"""
  return window.SDAScenarios.describe({ v: 1, id: 'a', name: 'n', saved: '',
    hash: 'v=1&c=30.50000,50.45000,1200000,0.00,-90.00,0.00&l=satellites,conflict' +
      '&sel=25544&r=25544,48274&g=stations&t=2026-11-20T21:00:00.000Z&x=60',
    settings: { 'sda.a': '1', 'sda.b': '2' } });
""")

scenario("panel", r"""
  var st = new Store();
  st.setItem('sda.orbitviz.colorMode', 'owner');
  var opened = [];
  var mount = mountPanel(st, opened);
  var input = byTag(mount, 'INPUT').filter(function (i) { return i.type === 'text'; })[0];
  input.value = '<img src=x onerror=alert(1)>';
  buttonNamed(mount, 'SAVE').fire('click');
  var rows = byClass(mount, 'sdascen-item');
  var nameText = byClass(rows[0], 'sdascen-name')[0].textContent;
  var meta = byClass(rows[0], 'sdascen-meta')[0].textContent;
  buttonNamed(rows[0], 'OPEN').fire('click');
  buttonNamed(byClass(mount, 'sdascen-item')[0], 'DELETE').fire('click');
  var afterOne = byClass(mount, 'sdascen-item').length;
  buttonNamed(byClass(mount, 'sdascen-item')[0], 'CONFIRM').fire('click');
  return { rows: rows.length, name: nameText, meta: meta, opened: opened,
    afterOneClick: afterOne, afterConfirm: byClass(mount, 'sdascen-item').length,
    status: byClass(mount, 'sdascen-status')[0].textContent };
""")

scenario("panel_rename", r"""
  var st = new Store();
  var mount = mountPanel(st, []);
  buttonNamed(mount, 'SAVE').fire('click');
  buttonNamed(byClass(mount, 'sdascen-item')[0], 'RENAME').fire('click');
  var box = byClass(mount, 'sdascen-rename')[0];
  box.value = 'Night over Kyiv';
  box.fire('keydown', { key: 'Enter' });
  return byClass(mount, 'sdascen-name')[0].textContent;
""")


def test_save_list_remove(ran):
    assert value(ran, "roundtrip") == {"names": ["Ukraine at night", "Scenario 2"],
                                       "after_remove": 1}


def test_fifty_is_the_limit(ran):
    assert value(ran, "limit") == "50 scenarios is the limit; delete one first."


def test_capture_skips_own_key_and_foreign_keys(ran):
    assert value(ran, "capture") == ["sda.maptools.v1.prefs", "sda.orbitviz.colorMode"]


def test_import_rejects_bad_files(ran):
    assert value(ran, "rejects") == [
        "Not a scenario file.",                         # not JSON
        "Not a scenario file.",                         # v is 2
        "Setting other.key is not one of this app's.",  # key without sda.
        "A scenario cannot replace the scenario list.", # key == STORE_KEY
        "Setting sda.x is not text.",                   # value is a number
        "The file is larger than 64 KB.",
    ]


def test_import_accepts_an_export_with_a_new_id(ran):
    assert value(ran, "reimport") == {"ok": True, "same_name": True, "new_id": True}


def test_restore_writes_then_opens(ran):
    assert value(ran, "restore") == {"written": "dark", "opened": "#v=1&l=satellites"}


def test_restore_refuses_a_tampered_scenario(ran):
    r = value(ran, "restore_refuses_tampered")
    assert r == {"ok": False, "error": "A scenario cannot replace the scenario list.",
                 "opened": 0, "list": None}


def test_a_setting_too_large_is_left_out_and_named(ran):
    r = value(ran, "oversize_settings_left_out")
    assert r == {"ok": True, "skipped": ["sda.maptools.v1.drawings"], "kept": ["sda.visuals.v1"]}


def test_storage_full_is_a_sentence(ran):
    r = value(ran, "storage_full")
    assert r["ok"] is False and r["listed"] == 0
    assert r["error"] == "The browser would not store it: its storage is full or blocked."


def test_rename(ran):
    assert value(ran, "rename") == {"blank": False, "ok": True, "missing": False, "name": "New"}


def test_describe_names_the_space_state(ran):
    assert value(ran, "describe") == (
        "50.45N 30.50E at 1200 km; 2 layers; satellite 25544; 2 contacts; group stations; "
        "2026-11-20 21:00 UTC at x60; 2 module settings")


def test_panel_saves_opens_and_deletes(ran):
    r = value(ran, "panel")
    assert r["rows"] == 1
    assert r["name"] == "<img src=x onerror=alert(1)>"
    assert "satellite 25544" in r["meta"] and "1 module setting" in r["meta"]
    assert r["opened"] == ["#v=1&c=30.50000,50.45000,1200000,0.00,-90.00,0.00"
                           "&l=satellites,conflict&sel=25544&t=2026-11-20T21:00:00.000Z"]
    assert r["afterOneClick"] == 1 and r["afterConfirm"] == 0
    assert r["status"] == 'Deleted "<img src=x onerror=alert(1)>".'


def test_panel_rename_in_place(ran):
    assert value(ran, "panel_rename") == "Night over Kyiv"


def test_names_never_go_through_innerhtml():
    src = (JS_DIR / "scenarios.js").read_text(encoding="utf-8")
    assert "innerHTML" not in src


def test_registered_on_the_page():
    page = (JS_DIR.parent.parent / "worldview.html").read_text(encoding="utf-8")
    assert "{ global: 'SDAScenarios', mount: 'ext-scenarios' }" in page
    assert '<div id="ext-scenarios"></div>' in page
    assert '<script src="static/js/scenarios.js"></script>' in page
    assert "getShareHash: function() { return encodeShareState(); }" in page
    assert "openShareHash: openShareHash" in page
    # Selecting the saved satellite flies to it; the saved camera must win.
    assert "keepShareCamera(q.c);" in page
