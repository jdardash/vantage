"""Tests for the lidar half of the globe's solar site check (static/js/solar.js, task P5b).

The JavaScript runs under Node's `vm` with the stubs of tests/test_globe_solar.py;
/api/lidar/roof and /api/solar answer from the fake fetch table, nothing touches
the network.
"""

from __future__ import annotations

import re

import pytest

from tests.globe_vm import NODE, run_scenarios, value
from tests.test_globe_solar import PRELUDE as SOLAR_PRELUDE

pytestmark = pytest.mark.skipif(NODE is None, reason="node is not installed")

PRELUDE = SOLAR_PRELUDE + r"""
function grid(fn) {
  var out = [];
  for (var mi = 0; mi < 12; mi++) {
    var row = [];
    for (var hi = 0; hi < 24; hi++) row.push(fn(mi, hi));
    out.push(row);
  }
  return out;
}
var LIDAR = { available: true, tilt_deg: 27.0, azimuth_deg: 169.4, compass: 'S', flat: false,
  fit_rmse_m: 0.1, roof_cells: 124, face_cells: 17, face_area_m2: 28.5, building_height_m: 3.6,
  faces: [{ tilt_deg: 28.2, azimuth_deg: 357, compass: 'N', share: 0.446 },
    { tilt_deg: 27.0, azimuth_deg: 169, compass: 'S', share: 0.205 }],
  surround_m: 50, shading_loss_pct: 11.3,
  monthly_shading_pct: [28.9, 19.7, 11.8, 6.3, 3.4, 2.8, 2.3, 4.8, 9.6, 19.1, 26.3, 30.6],
  days: ['2025-01-17', '2025-02-16', '2025-03-16', '2025-04-15', '2025-05-15', '2025-06-11',
    '2025-07-17', '2025-08-16', '2025-09-15', '2025-10-15', '2025-11-14', '2025-12-10'],
  hourly_shade: grid(function (m, h) { return h < 7 || h > 16 ? null : (m === 11 ? 1 : 0); }),
  sun_elevation_deg: grid(function (m, h) { return h < 7 || h > 16 ? null : 20; }),
  horizon_at_sun_deg: grid(function (m, h) {
    return h < 7 || h > 16 ? null : (m === 11 ? 25 : 3); }),
  survey: 'USGS_LPC_CO_SoPlatteRiver_Lot2a_2013_LAS_2015', survey_year: 2013,
  product: 'DSM', product_text: 'USGS 3DEP lidar surface model (all returns: roofs, trees ' +
    'and walls kept), 2 m cells read at 1 m',
  method: 'Clear-sky sun hour by hour on one day a month.' };
// About 12 m by 9 m in Old Town Fort Collins, Colorado.
var FC = [[-105.07871, 40.57908], [-105.07857, 40.57908], [-105.07857, 40.57916],
  [-105.07871, 40.57916]];
var KANO = [[8.52, 12], [8.52 + D_LON, 12], [8.52 + D_LON, 12 + D_LAT], [8.52, 12 + D_LAT]];
function lidarCalls() {
  return REQUESTS.filter(function (u) { return u.indexOf('/api/lidar/roof') === 0; });
}
"""

SCENARIOS: dict[str, str] = {}


def scenario(name: str, body: str) -> None:
    assert name not in SCENARIOS
    SCENARIOS[name] = body


@pytest.fixture(scope="module")
def ran(tmp_path_factory) -> dict:
    return run_scenarios(tmp_path_factory.mktemp("solar_lidar"), ["solar.js"], SCENARIOS,
                         extra_prelude=PRELUDE)


def q_param(url: str, key: str) -> float | None:
    m = re.search(rf"[?&]{key}=([^&]+)", url)
    return float(m.group(1)) if m else None


scenario("helpers", r"""
var S = SDASolar;
return { us: [S.inUS(40.58, -105.08), S.inUS(21.3, -157.8), S.inUS(61.2, -149.9),
    S.inUS(12, 8.52), S.inUS(51.5, -0.1)],
  url: S.lidarUrl('', [[-105.1, 40.5], [-105.0, 40.5], [-105.0, 40.6], [-105.1, 40.5]]),
  sun: S.shadeColor(0), shade: S.shadeColor(1), none: S.shadeColor(null) };
""")


def test_helpers(ran):
    r = value(ran, "helpers")
    assert r["us"] == [True, True, True, False, False]
    # The closing corner is dropped; ',' and ';' are escaped.
    assert r["url"] == ("/api/lidar/roof?ring=-105.1%2C40.5%3B-105%2C40.5%3B-105%2C40.6")
    assert r["sun"] == "rgb(255,176,0)" and r["shade"] == "rgb(29,59,110)"
    assert r["none"].startswith("rgba(")


scenario("us_roof", r"""
route('/api/lidar/roof', LIDAR);
SDASolar.init(ctx);
await SDASolar.checkRoof({ ring: FC });
await settle();
var st = SDASolar.state();
var card = byClass(mount, 'solar-card')[0];
var roof = ents().filter(function (e) { return e.id === 'solar-roof'; })[0];
var inputs = byTag(mount, 'INPUT');
var rows = byClass(card, 'solar-shade-row');
var cells = byClass(card, 'solar-shade-cell');
var out = { order: REQUESTS.slice(), lidar: st.roof.lidar, note: st.roof.lidarNote,
  card: card.textContent, rows: rows.length, cells: cells.length,
  decNoon: cells[11 * 24 + 12].title, decNoonBg: cells[11 * 24 + 12].style.background,
  junNoonBg: cells[5 * 24 + 12].style.background, night: cells[0].title,
  detail: roof.properties.detail_rows, tilt: inputs[0].value, face: inputs[1].value,
  intel: INTEL.slice() };
// The next roof is in Nigeria: no lidar request, the boxes go back to the defaults.
await SDASolar.checkRoof({ ring: KANO });
await settle();
var st2 = SDASolar.state();
out.after = { tilt: inputs[0].value, face: inputs[1].value, note: st2.roof.lidarNote,
  lidarCalls: lidarCalls().length, last: solarCalls()[solarCalls().length - 1],
  card: byClass(mount, 'solar-card')[0].textContent };
return out;
""")


def test_us_roof_takes_pitch_facing_and_shade_from_lidar(ran):
    r = value(ran, "us_roof")
    # Lidar first, then one PVGIS request with its tilt, facing and shading loss.
    assert len(r["order"]) == 2
    assert r["order"][0].startswith("/api/lidar/roof?ring=-105.07871%2C40.57908%3B")
    solar = r["order"][1]
    assert solar.startswith("/api/solar?")
    assert q_param(solar, "tilt_deg") == 27 and q_param(solar, "azimuth_deg") == 169
    assert q_param(solar, "shading_loss_pct") == 11.3
    # Panels go on the south face only, not the whole roof.
    assert q_param(solar, "area_m2") == 28.5
    assert r["lidar"] == {"tilt_deg": 27.0, "azimuth_deg": 169.4, "shading_loss_pct": 11.3}
    assert r["note"] is None
    assert r["tilt"] == "27" and r["face"] == "169"
    card = r["card"]
    for text in ("27 deg pitch facing 169 deg S, 3.6 m tall",
                 "11.3% a year from trees and buildings within 50 m",
                 "N 28 deg 45%, S 27 deg 21%",
                 "Lidar: USGS 3D Elevation Program (public domain), surface model via "
                 "Microsoft Planetary Computer",
                 "USGS_LPC_CO_SoPlatteRiver_Lot2a_2013_LAS_2015 (2013)",
                 "roofs, trees and walls kept"):
        assert text in card
    # The month-by-hour grid: 12 rows of 24 hours, each cell says what it shows.
    assert r["rows"] == 12 and r["cells"] == 288
    assert r["decNoon"] == ("2025-12-10, 12:30 solar time: sun 20 deg, roof horizon 25 deg, "
                            "100% of the face in shade")
    assert r["decNoonBg"] == "rgb(29,59,110)" and r["junNoonBg"] == "rgb(255,176,0)"
    assert r["night"] == "2025-01-17, 0:30 solar time: sun down"
    # The roof on the globe says it too.
    rows = dict(r["detail"])
    assert rows["Roof (lidar)"].startswith("27 deg pitch facing 169 deg S")
    assert rows["Shading loss"].startswith("11.3% a year")
    assert rows["Lidar survey"] == "USGS_LPC_CO_SoPlatteRiver_Lot2a_2013_LAS_2015 (2013)"
    # PVGIS's echo here is the stub's 30 / 180, not the lidar's, so no "(lidar)" label.
    assert rows["Tilt / facing"] == "30 deg / 180 deg S"
    assert any("shading loss 11.3%" in t for t in r["intel"])
    after = r["after"]
    assert after["tilt"] == "30" and after["face"] == ""
    assert after["lidarCalls"] == 1
    assert q_param(after["last"], "tilt_deg") == 30
    assert q_param(after["last"], "azimuth_deg") == 180
    assert q_param(after["last"], "shading_loss_pct") is None
    assert q_param(after["last"], "area_m2") == pytest.approx(200, rel=0.02)
    assert after["note"].startswith("Lidar roof shading uses USGS 3DEP, which covers the United")
    assert "the tilt and facing stay manual." in after["card"]


scenario("lidar_facing_label", r"""
route('/api/lidar/roof', LIDAR);
route('/api/solar', Object.assign({}, ANSWER, { tilt_deg: 27, azimuth_deg: 169,
  shading_loss_pct: 11.3 }));
SDASolar.init(ctx);
await SDASolar.checkRoof({ ring: FC });
await settle();
var card = byClass(mount, 'solar-card')[0].textContent;
var roof = ents().filter(function (e) { return e.id === 'solar-roof'; })[0];
// Typing another tilt keeps the lidar shading loss but drops the "(lidar)" label.
var inputs = byTag(mount, 'INPUT');
inputs[0].value = '10';
inputs[0].fire('change');
await settle();
return { card: card, facing: dict(roof.properties.detail_rows)['Tilt / facing'],
  typed: solarCalls()[solarCalls().length - 1],
  card2: byClass(mount, 'solar-card')[0].textContent };
function dict(rows) { var o = {}; rows.forEach(function (r) { o[r[0]] = r[1]; }); return o; }
""")


def test_lidar_label_and_typed_tilt(ran):
    r = value(ran, "lidar_facing_label")
    assert "27 deg / 169 deg S (lidar)" in r["card"]
    assert "35 m2 of 50 m2 S face (roof " in r["card"]
    assert r["facing"] == "27 deg / 169 deg S (lidar)"
    assert q_param(r["typed"], "tilt_deg") == 10
    assert q_param(r["typed"], "shading_loss_pct") == 11.3


scenario("no_survey_and_failure", r"""
route('/api/lidar/roof', { available: false, reason: 'USGS 3DEP has no lidar surface model ' +
  'here yet (only bare-earth elevation, which leaves out buildings and trees); the tilt and ' +
  'facing stay manual.' });
SDASolar.init(ctx);
await SDASolar.checkRoof({ ring: FC });
await settle();
var a = { note: SDASolar.state().roof.lidarNote, card: byClass(mount, 'solar-card')[0].textContent,
  solar: solarCalls()[solarCalls().length - 1],
  rows: ents().filter(function (e) { return e.id === 'solar-roof'; })[0].properties.detail_rows };
route('/api/lidar/roof', null, 0);
await SDASolar.checkRoof({ ring: FC });
await settle();
var b = { note: SDASolar.state().roof.lidarNote, yearly: SDASolar.state().result.yearly_kwh };
route('/api/lidar/roof', { detail: 'A roof needs at least 3 corners.' }, 400);
await SDASolar.checkRoof({ ring: FC });
await settle();
var c = SDASolar.state().roof.lidarNote;
ctx.isStatic = true;
SDASolar.init(ctx);
var before = lidarCalls().length;
await SDASolar.checkRoof({ ring: FC });
var d = { calls: lidarCalls().length - before, note: SDASolar.state().roof.lidarNote,
  status: SDASolar.state().status };
ctx.isStatic = false;
return { a: a, b: b, c: c, d: d };
""")


def test_no_lidar_keeps_manual_tilt_with_one_sentence(ran):
    r = value(ran, "no_survey_and_failure")
    a = r["a"]
    assert a["note"].startswith("USGS 3DEP has no lidar surface model here yet")
    assert a["note"] in a["card"]
    assert q_param(a["solar"], "tilt_deg") == 30 and q_param(a["solar"], "azimuth_deg") == 180
    assert q_param(a["solar"], "shading_loss_pct") is None
    assert dict(a["rows"])["Lidar"] == a["note"]
    # The lidar server down: a sentence, and PVGIS still answers with the manual tilt.
    assert r["b"] == {"note": "The lidar check failed; the tilt and facing stay manual.",
                      "yearly": 11991.4}
    assert r["c"] == "A roof needs at least 3 corners."
    # The static demo asks nothing and says it needs the live server.
    assert r["d"]["calls"] == 0 and r["d"]["note"] is None
    assert r["d"]["status"].startswith("The solar estimate needs the live server")
