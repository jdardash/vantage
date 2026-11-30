"""Which graphics card draws the globe (static/js/gpuname.js), under Node.

The names below are ones browsers have reported: Chrome and Edge on Windows through
ANGLE, Firefox, Safari, Linux with Mesa and with NVIDIA's driver, and Android phones.
"""

from __future__ import annotations

import pytest

from tests.globe_vm import JS_DIR, NODE, run_scenarios, value

needs_node = pytest.mark.skipif(NODE is None, reason="node is not installed")

D3D = " Direct3D11 vs_5_0 ps_5_0, D3D11)"
RTX = "ANGLE (NVIDIA, NVIDIA GeForce RTX 5060 Laptop GPU (0x00002D19)" + D3D
UHD = "ANGLE (Intel, Intel(R) UHD Graphics (0x00009BC4)" + D3D
FIREFOX = "ANGLE (Intel, Intel(R) HD Graphics 400 Direct3D11 vs_5_0 ps_5_0), or similar"
SWIFT = ("ANGLE (Google, Vulkan 1.3.0 (SwiftShader Device (Subzero) (0x0000C0DE)), "
         "SwiftShader driver)")

NAMES = {
    RTX: ("NVIDIA GeForce RTX 5060 Laptop GPU", "separate"),
    UHD: ("Intel UHD Graphics", "built-in"),
    SWIFT: ("SwiftShader", "software"),
    "ANGLE (Intel, Intel(R) Iris(R) Xe Graphics (0x00009A49)" + D3D:
        ("Intel Iris Xe Graphics", "built-in"),
    "ANGLE (AMD, AMD Radeon(TM) Graphics (0x00001638)" + D3D:
        ("AMD Radeon Graphics", "built-in"),
    "ANGLE (AMD, AMD Radeon(TM) 780M (0x000015BF)" + D3D:
        ("AMD Radeon 780M", "built-in"),
    "ANGLE (AMD, AMD Radeon RX 6600M (0x000073FF)" + D3D:
        ("AMD Radeon RX 6600M", "separate"),
    "ANGLE (Intel, Intel(R) Arc(TM) A770 Graphics (0x000056A0)" + D3D:
        ("Intel Arc A770 Graphics", "separate"),
    "ANGLE (Microsoft, Microsoft Basic Render Driver (0x0000008C)" + D3D:
        ("Microsoft Basic Render Driver", "software"),
    "ANGLE (Intel, Mesa Intel(R) UHD Graphics 620 (KBL GT2), OpenGL 4.6)":
        ("Intel UHD Graphics 620", "built-in"),
    "ANGLE (NVIDIA Corporation, NVIDIA GeForce RTX 3080/PCIe/SSE2, OpenGL 4.5.0)":
        ("NVIDIA GeForce RTX 3080", "separate"),
    FIREFOX: ("Intel HD Graphics 400", "built-in"),
    "ANGLE (Apple, ANGLE Metal Renderer: Apple M2, Unspecified Version)":
        ("Apple M2", "unknown"),
    "llvmpipe (LLVM 15.0.7, 256 bits)": ("llvmpipe", "software"),
    "ANGLE (AMD, AMD Radeon Vega Frontier Edition (0x00006863)" + D3D:
        ("AMD Radeon Vega Frontier Edition", "unknown"),
    "ANGLE (AMD, AMD Radeon(TM) Vega 8 Graphics (0x000015D8)" + D3D:
        ("AMD Radeon Vega 8 Graphics", "built-in"),
    "ANGLE (Intel, Intel(R) Iris(R) Xe MAX Graphics (0x00004905)" + D3D:
        ("Intel Iris Xe MAX Graphics", "separate"),
    "ANGLE (VMware, Inc., VMware SVGA 3D (0x00000405)" + D3D:
        ("VMware SVGA 3D", "unknown"),
    "ANGLE (Intel, NVIDIA GeForce GTX 1650 (0x00001F99)" + D3D:
        ("NVIDIA GeForce GTX 1650", "separate"),
    "Apple GPU": ("Apple GPU", "unknown"),
    "Adreno (TM) 740": ("Adreno 740", "unknown"),
    "Mali-G78": ("Mali-G78", "unknown"),
    "": ("", "unknown"),
}

PRELUDE = r"""
function fakeGl(plain, unmasked, asked) {
  return { RENDERER: 7937,
    getParameter: function (k) { if (asked) asked.push(k);
      return k === 7937 ? plain : k === 37446 ? unmasked : null; },
    getExtension: function (n) { if (asked) asked.push(n);
      return n === 'WEBGL_debug_renderer_info' && unmasked !== undefined
        ? { UNMASKED_RENDERER_WEBGL: 37446 } : null; } };
}
"""

SCENARIOS = {
    "names": "var out = {}; NAMES.forEach(function (n) {"
             " out[n] = [SDAGpuName.shortName(n), SDAGpuName.kind(n)]; }); return out;",
    "raw": r"""
var asked = [];
var firefox = SDAGpuName.raw(fakeGl(FIREFOX, 'x', asked));
var chrome = SDAGpuName.raw(fakeGl('WebKit WebGL', RTX));
var hidden = SDAGpuName.raw(fakeGl('WebKit WebGL', undefined));
var throwing = SDAGpuName.raw({ RENDERER: 1,
  getParameter: function () { throw new Error('lost'); } });
var long = SDAGpuName.raw(fakeGl(new Array(500).join('x'), undefined));
return { firefox: firefox, askedForTheExtension: asked.indexOf('WEBGL_debug_renderer_info') >= 0,
  chrome: chrome === RTX, hidden: hidden, throwing: throwing,
  none: [SDAGpuName.raw(null), SDAGpuName.raw({})],
  odd: SDAGpuName.raw(fakeGl(42, undefined)), long: long.length };
""",
    "advice": r"""
var a = SDAGpuName.advice;
return { soft: a('software', 'SwiftShader', true), win: a('built-in', 'Intel UHD Graphics', true),
  other: a('built-in', 'Intel UHD Graphics', false),
  fine: [a('separate', 'x', true), a('unknown', 'x', true)] };
""",
    "read": r"""
var viaContext = SDAGpuName.read({ context: { _gl: fakeGl('WebKit WebGL', UHD) } });
var viaCanvas = SDAGpuName.read({ canvas: { getContext: function (kind) {
  return kind === 'webgl2' ? fakeGl('WebKit WebGL', RTX) : null; } } });
var broken = SDAGpuName.read({ canvas: { getContext: function () { throw new Error('no'); } } });
return { viaContext: viaContext, viaCanvas: [viaCanvas.name, viaCanvas.kind, viaCanvas.advice],
  broken: broken, nothing: SDAGpuName.read(null) };
""",
}


@pytest.fixture(scope="module")
def ran(tmp_path_factory):
    import json
    consts = (f"var NAMES = {json.dumps(list(NAMES))};\nvar RTX = {json.dumps(RTX)};\n"
              f"var UHD = {json.dumps(UHD)};\nvar FIREFOX = {json.dumps(FIREFOX)};\n")
    bodies = {k: PRELUDE + consts + body for k, body in SCENARIOS.items()}
    return run_scenarios(tmp_path_factory.mktemp("gpuname"), ["gpuname.js"], bodies)


@needs_node
def test_names_browsers_report_are_shortened_and_sorted(ran):
    got = value(ran, "names")
    for name, want in NAMES.items():
        assert tuple(got[name]) == want, name


@needs_node
def test_the_name_is_read_the_quiet_way_first_and_never_raises(ran):
    r = value(ran, "raw")
    assert r["firefox"].startswith("ANGLE (Intel, Intel(R) HD Graphics 400")
    assert r["askedForTheExtension"] is False        # Firefox warns in the console when asked
    assert r["chrome"] is True
    assert r["hidden"] == "" and r["throwing"] == "" and r["none"] == ["", ""] and r["odd"] == ""
    assert r["long"] == 300


@needs_node
def test_advice_is_given_only_where_there_is_something_to_do(ran):
    r = value(ran, "advice")
    assert "hardware acceleration" in r["soft"] and "SwiftShader" in r["soft"]
    assert "Windows Settings, System, Display, Graphics" in r["win"]
    assert "High performance" in r["win"] and "Intel UHD Graphics" in r["win"]
    assert "If it also has a separate graphics card" in r["win"]
    assert "Windows" not in r["other"] and "restart the browser" in r["other"]
    assert r["fine"] == ["", ""]
    for text in (r["soft"], r["win"], r["other"]):
        assert "\u2014" not in text and "\u2013" not in text


@needs_node
def test_the_card_is_read_off_the_globes_own_context(ran):
    r = value(ran, "read")
    got = r["viaContext"]
    assert got["name"] == "Intel UHD Graphics" and got["kind"] == "built-in"
    assert got["raw"] == UHD and got["advice"]
    assert r["viaCanvas"] == ["NVIDIA GeForce RTX 5060 Laptop GPU", "separate", ""]
    assert r["broken"] == {"raw": "", "name": "", "kind": "unknown", "advice": ""}
    assert r["nothing"] == r["broken"]


def test_registered_on_the_page_and_kept_for_offline():
    page = (JS_DIR.parent.parent / "worldview.html").read_text(encoding="utf-8")
    first = page.index('<script src="static/js/gpuname.js"></script>')
    assert first < page.index('<script src="static/js/visuals.js"></script>')
    assert "./static/js/gpuname.js" in (JS_DIR.parent / "sw.js").read_text(encoding="utf-8")
    text = (JS_DIR / "gpuname.js").read_text(encoding="utf-8")
    # The name stays in the page: nothing here sends or stores it.
    for word in ("fetch(", "XMLHttpRequest", "sendBeacon", "localStorage", "WebSocket"):
        assert word not in text
