# ruff: noqa: E501  (the scenarios are JavaScript in raw strings, run in Node)
"""Tests for the globe importer and its data table (static/js/importer.js).

The JavaScript runs under Node's `vm` with the DOM stub and vector fake Cesium from
tests/globe_vm.py, plus static/js/maptools.js for its KML reader; nothing touches the
network. The fixtures in tests/data/importer/ (written by make_fixtures.py there) are
passed in as bytes. The vendored readers (shpjs, geotiff.js, JSZip) need browser
globals the vm sandbox lacks, so inside the vm they are small fakes, and
test_vendored_readers_parse_fixtures runs the real vendored files in plain Node
against the same fixtures.
"""

from __future__ import annotations

import json
import subprocess
from pathlib import Path

import pytest

from tests.globe_vm import JS_DIR, NODE, run_scenarios, value

ROOT = Path(__file__).resolve().parent.parent
PAGE = ROOT / "src" / "sda" / "templates" / "worldview.html"
FIX = ROOT / "tests" / "data" / "importer"
VENDOR = JS_DIR / "vendor"

pytestmark = pytest.mark.skipif(NODE is None, reason="node is not installed")


def js_bytes(name: str) -> str:
    return "new Uint8Array(" + json.dumps(list((FIX / name).read_bytes())) + ")"


FIXTURE_JS = "var FX = {\n" + ",\n".join(
    f"  {json.dumps(n)}: {js_bytes(n)}" for n in (
        "places.geojson", "places.kml", "places.kmz", "districts.zip", "cities.csv",
        "offices.csv", "stations.tsv", "kano_4326.tif", "kano_3857.tif", "utm_32632.tif",
        "tetra.glb")
) + "\n};\nvar KML_TEXT = " + json.dumps((FIX / "places.kml").read_text(encoding="utf-8")) + ";\n"

PRELUDE = FIXTURE_JS + r"""
var self = this;
Cesium.HeightReference = { NONE: 0, CLAMP_TO_GROUND: 1, RELATIVE_TO_GROUND: 2 };
Cesium.LabelStyle = { FILL_AND_OUTLINE: 2 };
Cesium.HorizontalOrigin = { LEFT: 1 };
Cesium.DistanceDisplayCondition = function (a, b) { this.near = a; this.far = b; };
Cesium.PolygonHierarchy = function (positions, holes) { this.positions = positions; this.holes = holes || []; };
Cesium.Cartesian3.fromDegreesArray = function (flat) {
  var out = [];
  for (var i = 0; i + 1 < flat.length; i += 2) out.push(Cesium.Cartesian3.fromDegrees(flat[i], flat[i + 1], 0));
  return out;
};
Cesium.Rectangle = { fromDegrees: function (w, s, e, n) { return { west: w, south: s, east: e, north: n }; } };
Cesium.ImageMaterialProperty = function (o) { this.image = o.image; this.transparent = o.transparent; };
Cesium.PointPrimitiveCollection = function () { this.list = []; this.show = true; };
Cesium.PointPrimitiveCollection.prototype.add = function (o) { this.list.push(o); return o; };
Cesium.PointPrimitiveCollection.prototype.removeAll = function () { this.list = []; };
Cesium.ScreenSpaceEventType = { LEFT_CLICK: 'lc', LEFT_DOUBLE_CLICK: 'ldc', RIGHT_CLICK: 'rc', MOUSE_MOVE: 'mm' };
var HANDLERS = [];
Cesium.ScreenSpaceEventHandler = function () { this.actions = {}; HANDLERS.push(this); };
Cesium.ScreenSpaceEventHandler.prototype.setInputAction = function (fn, t) { this.actions[t] = fn; };
Cesium.ScreenSpaceEventHandler.prototype.destroy = function () { this.destroyed = true; };
El.prototype.getContext = function () {
  var canvas = this;
  return { createImageData: function (w, h) { return { width: w, height: h, data: new Uint8ClampedArray(w * h * 4) }; },
    putImageData: function (img) { canvas.img = img; } };
};
var BLOBS = [];
this.Blob = function (parts, opts) { this.parts = parts; this.type = opts && opts.type; };
URL.createObjectURL = function (b) { BLOBS.push(b); return 'blob:fake/' + BLOBS.length; };
URL.revokeObjectURL = function () {};

var v = makeViewer();
v.camera.pickEllipsoid = function (pos) { return Cesium.Cartesian3.fromDegrees(pos.x, pos.y, 0); };
var mount = new El('div');
document.body.appendChild(mount);
var INTEL = [];
var CARDS = [];
var ctx = { viewer: v, mount: mount, api: '', isStatic: false,
  addIntelItem: function (t) { INTEL.push(t); },
  showInfoCard: function (c) { CARDS.push(c); } };
function h() { return HANDLERS[HANDLERS.length - 1]; }
function layerDs(id) {
  return v.dataSources.list.filter(function (d) { return d.name === 'sda-import-' + id; })[0];
}
function ents(id) { var ds = layerDs(id); return ds ? ds.entities.values : []; }
function colorOf(e) {
  var c = e.point ? e.point.color : e.polyline ? e.polyline.material : e.polygon.material;
  return c && c.css;
}
"""

SCENARIOS: dict[str, str] = {}


def scenario(name: str, body: str) -> None:
    assert name not in SCENARIOS
    SCENARIOS[name] = body


@pytest.fixture(scope="module")
def ran(tmp_path_factory) -> dict:
    return run_scenarios(tmp_path_factory.mktemp("importer"), ["maptools.js", "importer.js"],
                         SCENARIOS, extra_prelude=PRELUDE)


# ---------------------------------------------------------------- sniff and CSV columns

scenario("sniff", r"""
var S = SDAImporter;
var out = {};
Object.keys(FX).forEach(function (n) { out[n] = S.sniff(n, FX[n]); });
// Without a helpful name the bytes alone decide.
out.anon_geojson = S.sniff('upload', FX['places.geojson']);
out.anon_kml = S.sniff('upload', FX['places.kml']);
out.anon_kmz = S.sniff('upload', FX['places.kmz']);
out.anon_shp = S.sniff('upload', FX['districts.zip']);
out.anon_tif = S.sniff('upload', FX['kano_4326.tif']);
out.anon_glb = S.sniff('upload', FX['tetra.glb']);
out.anon_csv = S.sniff('upload', FX['cities.csv']);
out.anon_tsv = S.sniff('upload', FX['stations.tsv']);
out.bare_shp = S.sniff('a.shp', new Uint8Array([0, 0, 39, 10, 0, 0, 0, 0]));
out.text = S.sniff('notes.txt', 'just some words');
out.empty = S.sniff('x.csv', new Uint8Array(0));
out.gpx = S.sniff('t.gpx', '<?xml version="1.0"?><gpx></gpx>');
out.html = S.sniff('page.html', '<html><body></body></html>');
out.zip_other = S.sniff('pics.zip', new Uint8Array([0x50, 0x4b, 0x05, 0x06, 0, 0, 0, 0, 0, 0, 0, 0, 0, 0, 0, 0, 0, 0, 0, 0, 0, 0]));
return out;
""")


def test_sniff_kinds(ran):
    r = value(ran, "sniff")
    assert r["places.geojson"] == "geojson"
    assert r["places.kml"] == "kml"
    assert r["places.kmz"] == "kmz"
    assert r["districts.zip"] == "shp"
    assert r["cities.csv"] == "csv" and r["offices.csv"] == "csv"
    assert r["stations.tsv"] == "tsv"
    assert r["kano_4326.tif"] == r["kano_3857.tif"] == r["utm_32632.tif"] == "geotiff"
    assert r["tetra.glb"] == "glb"
    assert [r["anon_" + k] for k in ("geojson", "kml", "kmz", "shp", "tif", "glb", "csv", "tsv")] == [
        "geojson", "kml", "kmz", "shp", "geotiff", "glb", "csv", "tsv"]
    assert r["bare_shp"] == "shp"
    for k in ("text", "empty", "gpx", "html", "zip_other"):
        assert r[k] is None, k


scenario("csv_columns", r"""
var c = SDAImporter.csvColumns;
return {
  plain: c(['name', 'lat', 'lon']),
  long_names: c(['City', 'Latitude', 'Longitude']),
  lng: c(['LAT', 'LNG', 'x']),
  xy: c(['id', 'X', 'Y']),
  units: c(['Latitude (deg)', 'Longitude (deg)']),
  prefer_named: c(['x', 'y', 'latitude', 'longitude']),
  address: c(['Office', 'Address', 'Staff']),
  street: c(['Street Address', 'Zip']),
  none: c(['a', 'b']),
  only_lat: c(['lat', 'name']),
  empty: c([])
};
""")


def test_csv_columns(ran):
    r = value(ran, "csv_columns")
    assert r["plain"] == {"lat": "lat", "lon": "lon"}
    assert r["long_names"] == {"lat": "Latitude", "lon": "Longitude"}
    assert r["lng"] == {"lat": "LAT", "lon": "LNG"}
    assert r["xy"] == {"lat": "Y", "lon": "X"}
    assert r["units"] == {"lat": "Latitude (deg)", "lon": "Longitude (deg)"}
    assert r["prefer_named"] == {"lat": "latitude", "lon": "longitude"}
    assert r["address"] == {"address": "Address"}
    assert r["street"] == {"address": "Street Address"}
    assert r["none"] is None and r["only_lat"] is None and r["empty"] is None


scenario("parse_delimited", r"""
var p = SDAImporter.parseDelimited('a,b,c\r\n1,"two, with comma",3\n4,"say ""hi"" ok",\n\n', ',');
var semi = SDAImporter.parseDelimited('name;lat;lon\nx;1,5;2\n');
var dup = SDAImporter.parseDelimited('a,a,\n1,2,3\n', ',');
return { header: p.header, rows: p.rows, semi: semi.delimiter, semiRows: semi.rows, dup: dup.header };
""")


def test_parse_delimited(ran):
    r = value(ran, "parse_delimited")
    assert r["header"] == ["a", "b", "c"]
    assert r["rows"] == [["1", "two, with comma", "3"], ["4", 'say "hi" ok', ""]]
    assert r["semi"] == ";" and r["semiRows"] == [["x", "1,5", "2"]]
    assert r["dup"] == ["a", "a 2", "column 3"]


# ---------------------------------------------------------------- CSV import and the table

scenario("csv_table", r"""
SDAImporter.init(ctx);
var s = await SDAImporter.importBytes('cities.csv', FX['cities.csv']);
var t0 = SDAImporter.table(s.id);
var e = ents(s.id);
var points = e.filter(function (x) { return x.point; });
var asc = SDAImporter.sortBy('Population');
var desc = SDAImporter.sortBy('Population');
var byName = SDAImporter.sortBy('City');
var nigeria = SDAImporter.setFilter('nigeria');
var shown = SDAImporter.table(s.id).shown;
SDAImporter.setFilter('');
var dock = document.getElementById('sda-import-table');
var first = e[0];
return { s: s, open: t0.open, columns: t0.columns, points: points.length, labels: points.filter(function (x) { return x.label; }).length,
  firstAsc: asc[0], firstDesc: desc[0], firstName: byName[0], nigeria: nigeria, shown: shown,
  dockShown: dock && dock.style.display, dockText: dock && dock.textContent.slice(0, 200),
  card: { name: first.name, type: first.properties.type, rows: first.properties.detail_rows },
  layers: SDAImporter.layers().length, intel: INTEL, flown: !!v.camera.flown };
""")


def test_csv_import_and_table(ran):
    r = value(ran, "csv_table")
    s = r["s"]
    assert s["kind"] == "csv" and s["features"] == 30 and s["mode"] == "entities"
    assert s["readOnly"] is False and s["ungeocoded"] == 0
    assert r["open"] is True and r["dockShown"] == "flex"
    assert r["columns"] == ["City", "Country", "Population", "Latitude", "Longitude"]
    assert r["points"] == 30 and r["labels"] == 30
    # Row 27 is Maputo (1,191,000, smallest), row 5 Cairo (largest), row 18 Abidjan (first by name).
    assert r["firstAsc"] == 27 and r["firstDesc"] == 5 and r["firstName"] == 18
    # The filter keeps the current sort (by City): Abuja, Kano, Lagos.
    assert r["nigeria"] == 3 and r["shown"] == [2, 0, 1]
    assert "CITIES.CSV" in r["dockText"] and "30 of 30 rows" in r["dockText"]
    assert r["card"]["name"] == "Kano" and r["card"]["type"] == "Imported feature"
    assert ["COUNTRY", "Nigeria"] in r["card"]["rows"]
    assert r["flown"] is True and r["layers"] == 1


scenario("tsv", r"""
SDAImporter.init(ctx);
var s = await SDAImporter.importBytes('stations.tsv', FX['stations.tsv']);
return { s: s, n: ents(s.id).length };
""")


def test_tsv_import(ran):
    r = value(ran, "tsv")
    assert r["s"]["features"] == 2 and r["s"]["kind"] == "tsv" and r["n"] == 2
    assert r["s"]["columns"] == ["station", "lat", "lng", "elevation"]


scenario("restyle", r"""
SDAImporter.init(ctx);
var s = await SDAImporter.importBytes('cities.csv', FX['cities.csv']);
var num = SDAImporter.colorByColumn('Population');
var cairo = colorOf(ents(s.id)[5]);
var maputo = colorOf(ents(s.id)[27]);
var cat = SDAImporter.colorByColumn('Country');
var kano = colorOf(ents(s.id)[0]);
var picked = SDAImporter.selectRows([3, 4]);
var ok = SDAImporter.colorSelected('#123456');
var t = SDAImporter.table(s.id);
var after = [colorOf(ents(s.id)[3]), colorOf(ents(s.id)[4]), colorOf(ents(s.id)[0])];
var status = SDAImporter.status();
var reset = SDAImporter.resetColors();
return { num: num, cairo: cairo, maputo: maputo, cat: cat, kano: kano, picked: picked, ok: ok,
  selected: t.selected, after: after, reset: reset, resetColor: colorOf(ents(s.id)[3]),
  viridis: [SDAImporter.viridis(0), SDAImporter.viridis(1)], status: status };
""")


def test_restyle_numeric_categorical_and_selected(ran):
    r = value(ran, "restyle")
    assert r["num"]["kind"] == "numeric"
    assert r["viridis"] == ["#440154", "#fde725"]
    assert r["cairo"] == "#fde725" and r["maputo"] == "#440154"
    assert r["num"]["legend"][0][0] == "#440154" and r["num"]["legend"][-1][0] == "#fde725"
    assert r["cat"]["kind"] == "categorical"
    # Nigeria is the commonest country (3 rows), so it takes the first colour.
    assert r["cat"]["legend"][0] == ["#4e79a7", "Nigeria"] and r["kano"] == "#4e79a7"
    assert len(r["cat"]["legend"]) == 10 and r["cat"]["legend"][-1][1].startswith("Other")
    assert r["picked"] == 2 and r["ok"] is True and r["selected"] == [3, 4]
    assert r["after"][:2] == ["#123456", "#123456"] and r["after"][2] == "#4e79a7"
    assert r["reset"] is True and r["resetColor"] == "#ffb000"
    assert "2 rows" in r["status"]


# ---------------------------------------------------------------- addresses

scenario("geocode", r"""
SDAImporter.init(ctx);
var s = await SDAImporter.importBytes('offices.csv', FX['offices.csv']);
route('/api/geocode/batch', [
  { address: '1600 Pennsylvania Avenue NW, Washington DC', lat: 38.8976387, lon: -77.0365525, match: 'White House' },
  { address: 'Kano City Hall, Kano, Nigeria', error: 'Nominatim found no place for this address.' },
  { address: '', error: 'Empty address.' }]);
var g = await SDAImporter.geocode(s.id);
var posts = REQUESTS.filter(function (u) { return u.indexOf('/api/geocode/batch') === 0; });
var t = SDAImporter.table(s.id);
return { s: s, g: g, posts: posts.length, n: ents(s.id).length, columns: t.columns, status: SDAImporter.status() };
""")


def test_address_csv_geocodes(ran):
    r = value(ran, "geocode")
    assert r["s"]["address"] == "Address" and r["s"]["ungeocoded"] == 3 and r["s"]["features"] == 3
    assert r["posts"] == 1 and r["n"] == 1
    assert r["g"]["ungeocoded"] == 2
    assert "geocoded match" in r["columns"] and "geocode error" in r["columns"]
    assert "1 addresses placed, 2 not found" in r["status"] and "OpenStreetMap" in r["status"]


scenario("geocode_static", r"""
ctx.isStatic = true;
SDAImporter.init(ctx);
var s = await SDAImporter.importBytes('offices.csv', FX['offices.csv']);
var g = await SDAImporter.geocode(s.id);
return { g: g, asked: REQUESTS.length };
""")


def test_static_demo_says_geocoding_needs_the_server(ran):
    r = value(ran, "geocode_static")
    assert "needs the live server" in r["g"]["error"] and r["asked"] == 0


# ---------------------------------------------------------------- GeoJSON, KML, KMZ, shapefile

scenario("geojson", r"""
SDAImporter.init(ctx);
var s = await SDAImporter.importBytes('places.geojson', FX['places.geojson']);
var e = ents(s.id);
var bad = await SDAImporter.importBytes('utm.geojson', JSON.stringify({ type: 'FeatureCollection',
  features: [{ type: 'Feature', properties: {}, geometry: { type: 'Point', coordinates: [500000, 1330000] } }] }));
var crs = await SDAImporter.importBytes('c.geojson', JSON.stringify({ type: 'FeatureCollection',
  crs: { type: 'name', properties: { name: 'urn:ogc:def:crs:EPSG::32632' } }, features: [] }));
var unknown = await SDAImporter.importBytes('notes.txt', 'just words');
return { s: s, kinds: e.map(function (x) { return x.point ? 'point' : x.polygon ? 'polygon' : 'line'; }),
  everyCard: e.every(function (x) { return x.name && x.properties.type && x.properties.detail_rows.length > 1; }),
  staff: e[0].properties.detail_rows, bad: bad.error, crs: crs.error, unknown: unknown.error };
""")


def test_geojson_import(ran):
    r = value(ran, "geojson")
    assert r["s"]["features"] == 4 and r["s"]["columns"] == ["name", "kind", "staff"]
    assert r["kinds"] == ["point", "point", "line", "polygon", "line"]
    assert r["everyCard"] is True and ["STAFF", "120"] in r["staff"]
    assert "not longitude and latitude" in r["bad"]
    assert "EPSG::32632" in r["crs"]
    assert r["unknown"] == ("notes.txt is not a file the importer reads. It reads KML, KMZ, GeoJSON, "
                            "zipped shapefiles, CSV, TSV, GeoTIFF and GLB.")


scenario("kml", r"""
SDAImporter.init(ctx);
var s = await SDAImporter.importBytes('places.kml', FX['places.kml']);
var e = ents(s.id);
return { s: s, rows: e[0].properties.detail_rows, color: colorOf(e[0]), market: e[1].properties.detail_rows };
""")


def test_kml_import_uses_maptools_reader(ran):
    r = value(ran, "kml")
    assert r["s"]["features"] == 4 and r["s"]["kind"] == "kml"
    assert {"name", "description", "kind", "staff"} <= set(r["s"]["columns"])
    assert ["KIND", "office"] in r["rows"] and ["DESCRIPTION", "Open 08:00 to 16:00"] in r["rows"]
    assert ["STAFF", "15"] in r["market"]
    assert r["color"] == "#ff0000"


scenario("kmz", r"""
var opened = [];
this.JSZip = { loadAsync: function (buf) {
  opened.push(buf.byteLength);
  return Promise.resolve({ files: { 'files/icon.png': {}, 'doc.kml': {} },
    file: function (n) { return { async: function () { return Promise.resolve(n === 'doc.kml' ? KML_TEXT : ''); } }; } });
} };
SDAImporter.init(ctx);
var s = await SDAImporter.importBytes('places.kmz', FX['places.kmz']);
return { s: s, opened: opened };
""")


def test_kmz_import(ran):
    r = value(ran, "kmz")
    assert r["s"]["kind"] == "kmz" and r["s"]["features"] == 4
    assert r["opened"] == [590]


scenario("shp", r"""
var given = [];
this.shp = function (buf) {
  given.push(buf.byteLength);
  return Promise.resolve({ type: 'FeatureCollection', fileName: 'districts', features: [
    { type: 'Feature', properties: { NAME: 'Dala', POP: 418759, ZONE: 'north' },
      geometry: { type: 'Polygon', coordinates: [[[8.46, 11.95], [8.46, 12], [8.51, 12], [8.51, 11.95], [8.46, 11.95]]] } },
    { type: 'Feature', properties: { NAME: 'Fagge', POP: 200095, ZONE: 'north' },
      geometry: { type: 'Polygon', coordinates: [[[8.51, 11.95], [8.51, 12], [8.56, 12], [8.56, 11.95], [8.51, 11.95]]] } }] });
};
SDAImporter.init(ctx);
var s = await SDAImporter.importBytes('districts.zip', FX['districts.zip']);
var col = SDAImporter.colorByColumn('POP');
return { s: s, given: given, n: ents(s.id).length, col: col.kind };
""")


def test_zipped_shapefile_import(ran):
    r = value(ran, "shp")
    assert r["given"] == [836]
    assert r["s"]["kind"] == "shp" and r["s"]["features"] == 2
    assert r["s"]["columns"] == ["NAME", "POP", "ZONE"] and r["n"] == 4 and r["col"] == "numeric"


# ---------------------------------------------------------------- GeoTIFF

FAKE_GEOTIFF = r"""
function fakeTiff(keys, bbox, w, h) {
  return { fromArrayBuffer: function () { return Promise.resolve({ getImage: function () {
    return Promise.resolve({ getGeoKeys: function () { return keys; }, getWidth: function () { return w; },
      getHeight: function () { return h; }, getBoundingBox: function () { return bbox; },
      getSamplesPerPixel: function () { return 1; }, getBitsPerSample: function () { return 8; },
      getGDALNoData: function () { return 0; },
      readRasters: function (o) {
        var band = new Uint8Array(o.width * o.height);
        for (var i = 0; i < band.length; i++) band[i] = i % 255;
        return Promise.resolve([band]);
      } });
  } }); } };
}
"""

scenario("geotiff_projection", FAKE_GEOTIFF + r"""
var P = SDAImporter.geotiffProjection;
var pure = {
  wgs: P({ GTModelTypeGeoKey: 2, GeographicTypeGeoKey: 4326 }),
  merc: P({ GTModelTypeGeoKey: 1, ProjectedCSTypeGeoKey: 3857 }),
  old_merc: P({ GTModelTypeGeoKey: 1, ProjectedCSTypeGeoKey: 900913 }),
  utm: P({ GTModelTypeGeoKey: 1, ProjectedCSTypeGeoKey: 32632 }),
  nad83: P({ GTModelTypeGeoKey: 2, GeographicTypeGeoKey: 4269 }),
  none: P({})
};
this.GeoTIFF = fakeTiff({ GTModelTypeGeoKey: 1, ProjectedCSTypeGeoKey: 32632 }, [500000, 1329760, 500240, 1330000], 8, 8);
SDAImporter.init(ctx);
var r = await SDAImporter.importBytes('utm_32632.tif', FX['utm_32632.tif']);
return { pure: pure, r: r, status: SDAImporter.status(), layers: SDAImporter.layers().length };
""")


def test_geotiff_projection_sentence(ran):
    r = value(ran, "geotiff_projection")
    p = r["pure"]
    assert p["wgs"] == {"epsg": 4326, "drape": True, "sentence": ""}
    assert p["merc"]["epsg"] == 3857 and p["merc"]["drape"] is True
    assert p["old_merc"]["epsg"] == 3857
    assert p["utm"] == {"epsg": 32632, "drape": False,
                        "sentence": "This GeoTIFF uses EPSG:32632; only 4326 and 3857 drape."}
    assert p["nad83"]["sentence"] == "This GeoTIFF uses EPSG:4269; only 4326 and 3857 drape."
    assert p["none"]["drape"] is False
    assert r["r"]["error"] == "This GeoTIFF uses EPSG:32632; only 4326 and 3857 drape."
    assert r["status"] == r["r"]["error"] and r["layers"] == 0


scenario("geotiff_drape", FAKE_GEOTIFF + r"""
SDAImporter.init(ctx);
this.GeoTIFF = fakeTiff({ GTModelTypeGeoKey: 2, GeographicTypeGeoKey: 4326 }, [8.40, 11.90, 8.64, 12.06], 96, 64);
var a = await SDAImporter.importBytes('kano_4326.tif', FX['kano_4326.tif']);
var e = ents(a.id)[0];
var R = 6378137;
function mx(lon) { return R * lon * Math.PI / 180; }
function my(lat) { return R * Math.log(Math.tan(Math.PI / 4 + lat * Math.PI / 360)); }
this.GeoTIFF = fakeTiff({ GTModelTypeGeoKey: 1, ProjectedCSTypeGeoKey: 3857 }, [mx(8.40), my(11.90), mx(8.64), my(12.06)], 96, 64);
var b = await SDAImporter.importBytes('kano_3857.tif', FX['kano_3857.tif']);
var img = e.rectangle.material.image.img;
return { a: a, b: b, rect: e.rectangle.coordinates, bg: e.sdaBackground === true, type: e.properties.type,
  rows: e.properties.detail_rows, transparentNoData: img.data[3], alpha: img.data[7] };
""")


def test_geotiff_drapes_4326_and_3857(ran):
    r = value(ran, "geotiff_drape")
    assert r["a"]["epsg"] == 4326 and r["a"]["kind"] == "geotiff"
    assert r["rect"] == {"west": 8.40, "south": 11.90, "east": 8.64, "north": 12.06}
    assert r["b"]["epsg"] == 3857
    assert r["b"]["bounds"] == pytest.approx([8.40, 11.90, 8.64, 12.06], abs=1e-9)
    assert r["bg"] is True and r["type"] == "Imported GeoTIFF"
    assert ["SIZE", "96 x 64 px"] in r["rows"]
    # Value 0 is the GDAL no-data value: transparent. Others are opaque viridis.
    assert r["transparentNoData"] == 0 and r["alpha"] == 210


# ---------------------------------------------------------------- GLB

scenario("glb", r"""
SDAImporter.init(ctx);
var p = await SDAImporter.importBytes('tetra.glb', FX['tetra.glb']);
var active = SDAImporter.isActive();
var ui = mount.children[0];
h().actions.lc({ position: { x: 8.52, y: 12.0 } });
var layers = SDAImporter.layers();
var e = ents(layers[0].id)[0];
var inputs = [];
(function walk(n) { if (n.tagName === 'INPUT' && n.type === 'number') inputs.push(n); n.children.forEach(walk); })(ui);
inputs[0].value = '3'; inputs[0].fire('change');
inputs[1].value = '90'; inputs[1].fire('change');
return { p: p, active: active, after: SDAImporter.isActive(), kind: layers[0].kind, uri: e.model.uri,
  scale: e.model.scale, heading: e.orientation.hpr.heading, type: e.properties.type,
  rows: e.properties.detail_rows, blobType: BLOBS[0].type };
""")


def test_glb_placed_at_next_click(ran):
    r = value(ran, "glb")
    assert r["p"]["pending"] is True and r["active"] is True and r["after"] is False
    assert r["kind"] == "glb" and r["uri"] == "blob:fake/1" and r["blobType"] == "model/gltf-binary"
    assert r["scale"] == 3 and r["heading"] == pytest.approx(1.5707963, abs=1e-6)
    assert r["type"] == "Imported 3D model" and ["POSITION", "12.00000, 8.52000"] in r["rows"]


# ---------------------------------------------------------------- size rules

scenario("cluster", r"""
var feats = [];
for (var i = 0; i < 25000; i++) {
  feats.push({ type: 'Feature', properties: { n: i },
    geometry: { type: 'Point', coordinates: [-10 + (i % 250) * 0.08, 40 + Math.floor(i / 250) * 0.05] } });
}
SDAImporter.init(ctx);
var s = await SDAImporter.importBytes('big.geojson', JSON.stringify({ type: 'FeatureCollection', features: feats }));
var coll = v.scene.primitives.list[v.scene.primitives.list.length - 1];
var far = coll.list.length;
coll.list[0].id.sdaPick();
var restyle = SDAImporter.colorByColumn('n');
var status = SDAImporter.status();
setCamera(v, -5, 42, 20000);
v.camera.moveEnd.raiseEvent();
var near = coll.list.length;
var single = coll.list.filter(function (p) { return p.pixelSize === 7; })[0];
single.id.sdaPick();
var t = SDAImporter.table(s.id);
var dock = document.getElementById('sda-import-table');
return { s: s, ents: ents(s.id).length, far: far, near: near, readOnlyFlag: coll.sdaReadOnly,
  card: CARDS[0], single: CARDS[1], restyle: restyle, status: status, tableReadOnly: t.readOnly,
  dockText: dock.textContent.slice(0, 400),
  plan: [SDAImporter.planDraw(new Array(20000).fill({ geometry: { type: 'Point' } })).mode,
         SDAImporter.planDraw(new Array(20001).fill({ geometry: { type: 'Point' } })).mode],
  cells: SDAImporter.clusterPoints([[0, 0, 0], [0.1, 0.1, 1], [5, 5, 2]], 1).map(function (c) { return c.count; }),
  heights: [SDAImporter.cellDegForHeight(20000), SDAImporter.cellDegForHeight(2e7)] };
""")


def test_cluster_above_limit(ran):
    r = value(ran, "cluster")
    s = r["s"]
    assert s["features"] == 25000 and s["mode"] == "primitives" and s["readOnly"] is True
    assert "read-only" in s["sentence"] and "clustered" in s["sentence"]
    assert r["ents"] == 0 and r["readOnlyFlag"] is True
    assert 0 < r["far"] < 25000 and r["near"] == 25000
    assert r["card"]["type"] == "Imported points (cluster)"
    assert r["single"]["type"] == "Imported point (read-only layer)"
    assert r["restyle"] is None and "read-only" in r["status"]
    assert r["tableReadOnly"] is True and "Read-only" in r["dockText"]
    assert r["plan"] == ["entities", "primitives"]
    assert r["cells"] == [2, 1]
    assert r["heights"][0] == 0 and r["heights"][1] == 10


# ---------------------------------------------------------------- helpers, page wiring, vendored readers

scenario("helpers", r"""
var S = SDAImporter;
return {
  sheet: S.sheetsCsvUrl('https://docs.google.com/spreadsheets/d/AbC_123-x/edit#gid=42'),
  sheetPlain: S.sheetsCsvUrl('https://docs.google.com/spreadsheets/d/AbC/edit'),
  published: S.sheetsCsvUrl('https://docs.google.com/spreadsheets/d/e/2PACX-1/pub?output=csv'),
  other: S.sheetsCsvUrl('https://example.org/a.csv'),
  utf8: S.decodeText(new Uint8Array([0x4b, 0xc3, 0xa9, 0xe2, 0x82, 0xac])).split('').map(function (c) { return c.charCodeAt(0); }),
  filter: S.filterRows([{ properties: { a: 'Kano' } }, { properties: { a: 'Lagos' } }], 'kan'),
  sortEmptyLast: S.sortRows([0, 1, 2], [{ properties: { v: '' } }, { properties: { v: '10' } }, { properties: { v: '9' } }], 'v', 'asc')
};
""")


def test_helpers(ran):
    r = value(ran, "helpers")
    assert r["sheet"] == "https://docs.google.com/spreadsheets/d/AbC_123-x/export?format=csv&gid=42"
    assert r["sheetPlain"] == "https://docs.google.com/spreadsheets/d/AbC/export?format=csv"
    assert r["published"].endswith("pub?output=csv") and r["other"] == "https://example.org/a.csv"
    assert r["utf8"] == [0x4B, 0xE9, 0x20AC]  # K, e acute, euro sign
    assert r["filter"] == [0]
    assert r["sortEmptyLast"] == [2, 1, 0]


def test_page_wiring():
    html = PAGE.read_text(encoding="utf-8")
    assert "{ global: 'SDAImporter', mount: 'ext-importer' }" in html
    assert '<div id="ext-importer"></div>' in html
    assert '<script src="static/js/importer.js"></script>' in html
    src = (JS_DIR / "importer.js").read_text(encoding="utf-8")
    assert "innerHTML" not in src
    assert "\u2014" not in src
    for name in ("shp.min.js", "geotiff.min.js", "jszip.min.js"):
        assert (VENDOR / name).is_file(), name
        assert name in src, name
    notice = (VENDOR / "NOTICE.txt").read_text(encoding="utf-8")
    assert "shpjs 6.2.0" in notice and "geotiff 3.0.5" in notice and "JSZip 3.10.2" in notice


NODE_CHECK = r"""
globalThis.self = globalThis;
const fs = require('fs');
const [dir, vend] = process.argv.slice(2);
const shp = require(vend + '/shp.min.js');
const GeoTIFF = require(vend + '/geotiff.min.js');
const JSZip = require(vend + '/jszip.min.js');
const buf = (n) => { const b = fs.readFileSync(dir + '/' + n); return b.buffer.slice(b.byteOffset, b.byteOffset + b.byteLength); };
(async () => {
  const out = {};
  const fc = await shp(buf('districts.zip'));
  out.shp = fc.features.map((f) => [f.properties.NAME, f.properties.POP, f.geometry.type]);
  out.tif = {};
  for (const n of ['kano_4326.tif', 'kano_3857.tif', 'utm_32632.tif']) {
    const im = await (await GeoTIFF.fromArrayBuffer(buf(n))).getImage();
    out.tif[n] = { w: im.getWidth(), h: im.getHeight(), keys: im.getGeoKeys(), bbox: im.getBoundingBox() };
  }
  const zip = await JSZip.loadAsync(buf('places.kmz'));
  out.kmz = Object.keys(zip.files);
  out.kml = (await zip.file('doc.kml').async('string')).indexOf('<Placemark>') >= 0;
  process.stdout.write(JSON.stringify(out));
})().catch((e) => { process.stderr.write(String(e && e.stack || e)); process.exit(1); });
"""


def test_vendored_readers_parse_fixtures(tmp_path):
    script = tmp_path / "check.js"
    script.write_text(NODE_CHECK, encoding="utf-8")
    out = subprocess.run([NODE, str(script), str(FIX), str(VENDOR)], capture_output=True,
                         text=True, timeout=60, check=False)
    assert out.returncode == 0, out.stderr
    r = json.loads(out.stdout)
    assert r["shp"] == [["Dala", 418759, "Polygon"], ["Fagge", 200095, "Polygon"],
                        ["Tarauni", 221844, "Polygon"]]
    t = r["tif"]
    assert t["kano_4326.tif"]["keys"]["GeographicTypeGeoKey"] == 4326
    assert t["kano_4326.tif"]["bbox"] == pytest.approx([8.40, 11.90, 8.64, 12.06])
    assert t["kano_3857.tif"]["keys"]["ProjectedCSTypeGeoKey"] == 3857
    assert t["utm_32632.tif"]["keys"]["ProjectedCSTypeGeoKey"] == 32632
    assert r["kmz"] == ["doc.kml"] and r["kml"] is True


# ---------------------------------------------------------------- KML with time goes to Map tools (B20)

TIME_KML = ('<kml xmlns="http://www.opengis.net/kml/2.2"><Document><Placemark><name>Day 1</name>'
            '<TimeSpan><begin>2026-01-01</begin><end>2026-01-02</end></TimeSpan>'
            '<Point><coordinates>7.1,46.2</coordinates></Point></Placemark></Document></kml>')

scenario("kml_time_handed_to_maptools", r"""
var CALLS = [];
SDAMapTools.instance = function () { return {}; };
SDAMapTools.loadKml = function (src, name) {
  CALLS.push({ name: name, text: typeof src === 'string' ? src.slice(0, 4) : (src && src.type) });
  return Promise.resolve({ id: 'k1', name: name, features: 1 });
};
SDAImporter.init(ctx);
var src = %s;
var bytes = new Uint8Array(src.length);
for (var i = 0; i < src.length; i++) bytes[i] = src.charCodeAt(i);
var live = await SDAImporter.importBytes('trip.kml', bytes);
var plain = await SDAImporter.importBytes('places.kml', FX['places.kml']);
return { live: live, calls: CALLS, plainKind: plain.kind, plainFeatures: plain.features };
""".replace("%s", json.dumps(TIME_KML)))


def test_kml_with_time_goes_to_maptools_and_plain_kml_stays(ran):
    r = value(ran, "kml_time_handed_to_maptools")
    assert r["live"]["handedTo"] == "maptools" and r["live"]["live"] == ["time"]
    assert r["calls"] == [{"name": "trip.kml", "text": "<kml"}]
    assert "live KML layer" in r["live"]["status"]
    assert r["plainKind"] == "kml" and r["plainFeatures"] == 4
