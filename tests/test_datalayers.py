"""Tests for the server-side data layer catalog (sda/datalayers.py).

The catalog is read from static/js/datalayers.js, so the browser and the
assistant share one list. Search here must rank exactly as the browser does.
"""

from __future__ import annotations

import base64
import json
import subprocess

import pytest

from sda import datalayers
from tests.globe_vm import NODE

QUERIES = ["water", "people", "Population", "heat", "forest", "census tract", "zip", "flood",
           "canopy", "hillshade", "land surface temperature", "Fl\u00f6od", "us", "night lights",
           "elevation", "", "zzzz"]


def test_catalog_parses_with_stable_ids():
    cat = datalayers.catalog()
    assert len(cat) >= 25
    ids = datalayers.layer_ids()
    assert len(set(ids)) == len(ids)
    for e in cat:
        assert e["name"] and e["credit"] and e["legend"] and e["tags"]


def test_search_finds_the_obvious_layer():
    assert datalayers.search("water")[0] == "surface_water"
    assert datalayers.search("people")[0] == "population_density"
    assert datalayers.search("census tract")[0] == "census_tracts"
    assert datalayers.search("Fl\u00f6od") == datalayers.search("flood")
    assert datalayers.search("") == [] and datalayers.search("zzzz") == []
    assert datalayers.search("water", limit=1) == ["surface_water"]


def test_get_layer_is_a_copy_and_unknown_is_none():
    e = datalayers.get_layer("hillshade")
    assert e is not None and e["id"] == "hillshade"
    e["name"] = "changed"
    again = datalayers.get_layer("hillshade")
    assert again is not None and again["name"] == "Hillshade"
    assert datalayers.get_layer("nope") is None
    assert datalayers.get_layer("__proto__") is None


def test_find_layers_shape():
    got = datalayers.find_layers("forest", limit=3)
    assert 1 <= len(got) <= 3
    for r in got:
        assert set(r) == {"id", "name", "group", "region", "date", "about", "credit"}
        assert r["credit"] and r["name"]
    assert datalayers.find_layers("zzzz") == []


def test_fold_matches_omnisearch():
    assert datalayers.fold("Z\u00fcrich  Hbf.") == "zurich hbf"
    assert datalayers.fold(None) == ""


def test_parse_rejects_a_non_list():
    src = datalayers.BEGIN + " var CATALOG = {}; " + datalayers.END
    with pytest.raises(ValueError):
        datalayers._parse(src)


@pytest.mark.skipif(NODE is None, reason="node is not installed")
def test_python_and_browser_agree(tmp_path):
    script = tmp_path / "run.js"
    script.write_text(
        "var vm = require('vm'); var fs = require('fs');\n"
        "var box = {}; vm.createContext(box);\n"
        "vm.runInContext(fs.readFileSync(process.argv[2], 'utf8'), box);\n"
        "var qs = JSON.parse(process.argv[3]);\n"
        "var out = { catalog: box.SDADataLayers.CATALOG, hits: qs.map(function (q) {\n"
        "  return box.SDADataLayers.search(q); }) };\n"
        "process.stdout.write(Buffer.from(JSON.stringify(out), 'utf8').toString('base64'));\n",
        encoding="utf-8")
    proc = subprocess.run([NODE, str(script), str(datalayers.JS_PATH), json.dumps(QUERIES)],
                          capture_output=True, text=True, timeout=60, check=True)
    got = json.loads(base64.b64decode(proc.stdout).decode("utf-8"))
    assert got["catalog"] == list(datalayers.catalog())
    assert got["hits"] == [datalayers.search(q) for q in QUERIES]
