# ruff: noqa: E501  (fixture data tables read better one record a line)
"""Write the small import fixtures in this folder (one per kind static/js/importer.js reads).

Standard library only, so the bytes are reproducible:
python tests/data/importer/make_fixtures.py

* places.geojson   points, a line and a polygon with properties
* places.kml       placemarks with ExtendedData, a line and a polygon
* places.kmz       the same KML zipped as doc.kml
* districts.zip    a polygon shapefile (.shp, .shx, .dbf, .prj), three districts
* cities.csv       30 cities with Latitude and Longitude columns
* offices.csv      three rows with an Address column and no coordinates
* stations.tsv     tab separated, lat and lng columns
* kano_4326.tif    a 96 x 64 single-band uint8 GeoTIFF in EPSG:4326 over Kano
* kano_3857.tif    the same raster in EPSG:3857 (web mercator metres)
* utm_32632.tif    an 8 x 8 GeoTIFF in EPSG:32632, which does not drape
* tetra.glb        a 40 m tetrahedron as binary glTF 2.0
"""

from __future__ import annotations

import io
import json
import math
import struct
import zipfile
from pathlib import Path

HERE = Path(__file__).resolve().parent
FIXED_TIME = (2026, 11, 23, 0, 0, 0)


def zip_bytes(files: dict[str, bytes]) -> bytes:
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w", zipfile.ZIP_DEFLATED) as z:
        for name, data in files.items():
            info = zipfile.ZipInfo(name, date_time=FIXED_TIME)
            info.compress_type = zipfile.ZIP_DEFLATED
            z.writestr(info, data)
    return buf.getvalue()


# ---------------------------------------------------------------- GeoJSON and KML

GEOJSON = {
    "type": "FeatureCollection",
    "features": [
        {"type": "Feature", "properties": {"name": "Kano City Hall", "kind": "office", "staff": 120},
         "geometry": {"type": "Point", "coordinates": [8.5167, 12.0001]}},
        {"type": "Feature", "properties": {"name": "Kurmi Market", "kind": "market", "staff": 15},
         "geometry": {"type": "Point", "coordinates": [8.5122, 11.9922]}},
        {"type": "Feature", "properties": {"name": "Airport road", "kind": "road", "staff": 0},
         "geometry": {"type": "LineString", "coordinates": [[8.52, 12.0], [8.53, 12.03], [8.525, 12.047]]}},
        {"type": "Feature", "properties": {"name": "Old city", "kind": "district", "staff": 3},
         "geometry": {"type": "Polygon", "coordinates": [[[8.50, 11.99], [8.53, 11.99], [8.53, 12.01],
                                                          [8.50, 12.01], [8.50, 11.99]]]}},
    ],
}

KML = """<?xml version="1.0" encoding="UTF-8"?>
<kml xmlns="http://www.opengis.net/kml/2.2"><Document><name>Kano sites</name>
<Style id="red"><IconStyle><color>ff0000ff</color></IconStyle></Style>
<Placemark><name>Kano City Hall</name><styleUrl>#red</styleUrl>
<description>Open 08:00 to 16:00</description>
<ExtendedData><Data name="kind"><value>office</value></Data><Data name="staff"><value>120</value></Data></ExtendedData>
<Point><coordinates>8.5167,12.0001,0</coordinates></Point></Placemark>
<Placemark><name>Kurmi Market</name>
<ExtendedData><SchemaData schemaUrl="#s"><SimpleData name="kind">market</SimpleData><SimpleData name="staff">15</SimpleData></SchemaData></ExtendedData>
<Point><coordinates>8.5122,11.9922</coordinates></Point></Placemark>
<Placemark><name>Airport road</name><LineString><coordinates>8.52,12.0 8.53,12.03 8.525,12.047</coordinates></LineString></Placemark>
<Placemark><name>Old city</name><Polygon><outerBoundaryIs><LinearRing><coordinates>
8.50,11.99 8.53,11.99 8.53,12.01 8.50,12.01 8.50,11.99</coordinates></LinearRing></outerBoundaryIs></Polygon></Placemark>
</Document></kml>
"""


# ---------------------------------------------------------------- shapefile


def shapefile_polygons(polys: list[tuple[list[tuple[float, float]], dict]]) -> dict[str, bytes]:
    """A polygon shapefile (type 5), one ring per record, clockwise outer rings."""
    records = []
    for ring, _ in polys:
        xs = [p[0] for p in ring]
        ys = [p[1] for p in ring]
        content = struct.pack("<i4d2i", 5, min(xs), min(ys), max(xs), max(ys), 1, len(ring))
        content += struct.pack("<i", 0)
        for x, y in ring:
            content += struct.pack("<2d", x, y)
        records.append(content)
    allx = [p[0] for ring, _ in polys for p in ring]
    ally = [p[1] for ring, _ in polys for p in ring]
    bbox = (min(allx), min(ally), max(allx), max(ally))

    def header(length_bytes: int) -> bytes:
        h = struct.pack(">7i", 9994, 0, 0, 0, 0, 0, length_bytes // 2)
        h += struct.pack("<2i", 1000, 5)
        h += struct.pack("<8d", *bbox, 0.0, 0.0, 0.0, 0.0)
        return h

    body = b""
    index = b""
    offset = 100
    for i, content in enumerate(records, start=1):
        index += struct.pack(">2i", offset // 2, len(content) // 2)
        body += struct.pack(">2i", i, len(content) // 2) + content
        offset += 8 + len(content)
    shp = header(100 + len(body)) + body
    shx = header(100 + len(index)) + index

    fields = [("NAME", "C", 24, 0), ("POP", "N", 10, 0), ("ZONE", "C", 8, 0)]
    rec_len = 1 + sum(f[2] for f in fields)
    hdr_len = 32 + 32 * len(fields) + 1
    dbf = struct.pack("<B3BIHH20x", 0x03, 126, 11, 23, len(polys), hdr_len, rec_len)
    for name, kind, size, dec in fields:
        dbf += struct.pack("<11sc4xBB14x", name.encode("ascii"), kind.encode("ascii"), size, dec)
    dbf += b"\r"
    for _, attrs in polys:
        row = b" "
        row += str(attrs["NAME"]).ljust(24)[:24].encode("ascii")
        row += str(attrs["POP"]).rjust(10)[:10].encode("ascii")
        row += str(attrs["ZONE"]).ljust(8)[:8].encode("ascii")
        dbf += row
    dbf += b"\x1a"
    prj = (
        'GEOGCS["GCS_WGS_1984",DATUM["D_WGS_1984",SPHEROID["WGS_1984",6378137.0,298.257223563]],'
        'PRIMEM["Greenwich",0.0],UNIT["Degree",0.0174532925199433]]'
    ).encode("ascii")
    return {"districts.shp": shp, "districts.shx": shx, "districts.dbf": dbf, "districts.prj": prj}


def box(w: float, s: float, e: float, n: float) -> list[tuple[float, float]]:
    # Clockwise from the south-west corner: up, right, down, back.
    return [(w, s), (w, n), (e, n), (e, s), (w, s)]


DISTRICTS = [
    (box(8.46, 11.95, 8.51, 12.00), {"NAME": "Dala", "POP": 418759, "ZONE": "north"}),
    (box(8.51, 11.95, 8.56, 12.00), {"NAME": "Fagge", "POP": 200095, "ZONE": "north"}),
    (box(8.46, 11.90, 8.56, 11.95), {"NAME": "Tarauni", "POP": 221844, "ZONE": "south"}),
]


# ---------------------------------------------------------------- CSV and TSV

CITIES = [
    ("Kano", "Nigeria", 4103000, 12.0022, 8.5920), ("Lagos", "Nigeria", 15388000, 6.5244, 3.3792),
    ("Abuja", "Nigeria", 3840000, 9.0765, 7.3986), ("Accra", "Ghana", 2660000, 5.6037, -0.1870),
    ("Dakar", "Senegal", 3330000, 14.7167, -17.4677), ("Cairo", "Egypt", 22183000, 30.0444, 31.2357),
    ("Nairobi", "Kenya", 5325000, -1.2921, 36.8219), ("Addis Ababa", "Ethiopia", 5461000, 8.9806, 38.7578),
    ("Kinshasa", "DR Congo", 16316000, -4.4419, 15.2663), ("Luanda", "Angola", 9292000, -8.8390, 13.2894),
    ("Johannesburg", "South Africa", 6198000, -26.2041, 28.0473),
    ("Cape Town", "South Africa", 4890000, -33.9249, 18.4241),
    ("Casablanca", "Morocco", 3893000, 33.5731, -7.5898), ("Algiers", "Algeria", 2902000, 36.7538, 3.0588),
    ("Tunis", "Tunisia", 2475000, 36.8065, 10.1815), ("Khartoum", "Sudan", 6160000, 15.5007, 32.5599),
    ("Dar es Salaam", "Tanzania", 7776000, -6.7924, 39.2083), ("Kampala", "Uganda", 3846000, 0.3476, 32.5825),
    ("Abidjan", "Ivory Coast", 5866000, 5.3600, -4.0083), ("Bamako", "Mali", 2929000, 12.6392, -8.0029),
    ("Niamey", "Niger", 1437000, 13.5116, 2.1254), ("N'Djamena", "Chad", 1592000, 12.1348, 15.0557),
    ("Douala", "Cameroon", 4064000, 4.0511, 9.7679), ("Yaounde", "Cameroon", 4509000, 3.8480, 11.5021),
    ("Antananarivo", "Madagascar", 3871000, -18.8792, 47.5079), ("Lusaka", "Zambia", 3181000, -15.3875, 28.3228),
    ("Harare", "Zimbabwe", 1578000, -17.8252, 31.0335), ("Maputo", "Mozambique", 1191000, -25.9692, 32.5732),
    ("Mogadishu", "Somalia", 2846000, 2.0469, 45.3182), ("Ouagadougou", "Burkina Faso", 3204000, 12.3714, -1.5197),
]


def cities_csv() -> str:
    lines = ["City,Country,Population,Latitude,Longitude"]
    for name, country, pop, lat, lon in CITIES:
        lines.append(f'"{name}",{country},{pop},{lat},{lon}')
    return "\n".join(lines) + "\n"


OFFICES_CSV = (
    "Office,Address,Staff\n"
    'HQ,"1600 Pennsylvania Avenue NW, Washington DC",40\n'
    'North,"Kano City Hall, Kano, Nigeria",12\n'
    'Annex,"",3\n'
)

STATIONS_TSV = "station\tlat\tlng\televation\nKano\t12.05\t8.52\t481\nZaria\t11.11\t7.72\t660\n"


# ---------------------------------------------------------------- GeoTIFF


def geotiff(width: int, height: int, pixels: bytes, scale: tuple[float, float],
            origin: tuple[float, float], geokeys: list[int]) -> bytes:
    """A little-endian, uncompressed, single-strip, single-band uint8 GeoTIFF."""
    entries: list[tuple[int, int, int, bytes]] = []  # tag, type, count, value bytes

    def short(tag: int, *vals: int) -> None:
        entries.append((tag, 3, len(vals), struct.pack(f"<{len(vals)}H", *vals)))

    def long_(tag: int, *vals: int) -> None:
        entries.append((tag, 4, len(vals), struct.pack(f"<{len(vals)}I", *vals)))

    def double(tag: int, *vals: float) -> None:
        entries.append((tag, 12, len(vals), struct.pack(f"<{len(vals)}d", *vals)))

    n_tags = 15
    ifd_size = 2 + 12 * n_tags + 4
    data_at = 8 + ifd_size
    short(256, width)
    short(257, height)
    short(258, 8)
    short(259, 1)
    short(262, 1)
    long_(273, 0)  # patched below
    short(277, 1)
    short(278, height)
    long_(279, len(pixels))
    short(284, 1)
    short(339, 1)
    double(33550, scale[0], scale[1], 0.0)
    double(33922, 0.0, 0.0, 0.0, origin[0], origin[1], 0.0)
    short(34735, *geokeys)
    entries.append((42113, 2, 2, b"0\x00"))
    assert len(entries) == n_tags
    entries.sort(key=lambda t: t[0])

    extra = b""
    fixed: list[tuple[int, int, int, bytes]] = []
    for tag, typ, count, raw in entries:
        if len(raw) <= 4:
            fixed.append((tag, typ, count, raw.ljust(4, b"\x00")))
        else:
            if (data_at + len(extra)) % 2:
                extra += b"\x00"
            off = data_at + len(extra)
            extra += raw
            fixed.append((tag, typ, count, struct.pack("<I", off)))
    pix_at = data_at + len(extra)
    out = b"II" + struct.pack("<HI", 42, 8) + struct.pack("<H", n_tags)
    for tag, typ, count, raw in fixed:
        if tag == 273:
            raw = struct.pack("<I", pix_at)
        out += struct.pack("<HHI", tag, typ, count) + raw
    out += struct.pack("<I", 0)
    return out + extra + pixels


def kano_pixels(width: int, height: int) -> bytes:
    """A smooth hill: 1 at the edges, 255 at the middle."""
    rows = bytearray()
    for y in range(height):
        for x in range(width):
            dx = (x - width / 2) / (width / 2)
            dy = (y - height / 2) / (height / 2)
            v = math.exp(-2.0 * (dx * dx + dy * dy))
            rows.append(max(1, min(255, int(v * 255))))
    return bytes(rows)


def merc_x(lon: float) -> float:
    return 6378137.0 * math.radians(lon)


def merc_y(lat: float) -> float:
    return 6378137.0 * math.log(math.tan(math.pi / 4 + math.radians(lat) / 2))


GEO_4326 = [1, 1, 0, 3, 1024, 0, 1, 2, 1025, 0, 1, 1, 2048, 0, 1, 4326]
GEO_3857 = [1, 1, 0, 3, 1024, 0, 1, 1, 1025, 0, 1, 1, 3072, 0, 1, 3857]
GEO_32632 = [1, 1, 0, 3, 1024, 0, 1, 1, 1025, 0, 1, 1, 3072, 0, 1, 32632]


# ---------------------------------------------------------------- GLB


def tetra_glb() -> bytes:
    s = 40.0
    verts = [(0.0, 0.0, s), (s, 0.0, 0.0), (-s / 2, s * 0.866, 0.0), (-s / 2, -s * 0.866, 0.0)]
    idx = [0, 1, 2, 0, 2, 3, 0, 3, 1, 1, 3, 2]
    vbytes = b"".join(struct.pack("<3f", *v) for v in verts)
    ibytes = struct.pack(f"<{len(idx)}H", *idx)
    ibytes += b"\x00" * ((4 - len(ibytes) % 4) % 4)
    binary = vbytes + ibytes
    gltf = {
        "asset": {"version": "2.0", "generator": "sda importer fixtures"},
        "scene": 0, "scenes": [{"nodes": [0]}], "nodes": [{"mesh": 0, "name": "Tetrahedron"}],
        "materials": [{"pbrMetallicRoughness": {"baseColorFactor": [1.0, 0.69, 0.0, 1.0]}}],
        "meshes": [{"primitives": [{"attributes": {"POSITION": 0}, "indices": 1, "material": 0}]}],
        "buffers": [{"byteLength": len(binary)}],
        "bufferViews": [
            {"buffer": 0, "byteOffset": 0, "byteLength": len(vbytes), "target": 34962},
            {"buffer": 0, "byteOffset": len(vbytes), "byteLength": len(idx) * 2, "target": 34963},
        ],
        "accessors": [
            {"bufferView": 0, "componentType": 5126, "count": 4, "type": "VEC3",
             "min": [-s / 2, -s * 0.866, 0.0], "max": [s, s * 0.866, s]},
            {"bufferView": 1, "componentType": 5123, "count": len(idx), "type": "SCALAR"},
        ],
    }
    js = json.dumps(gltf, separators=(",", ":")).encode("ascii")
    js += b" " * ((4 - len(js) % 4) % 4)
    total = 12 + 8 + len(js) + 8 + len(binary)
    return (struct.pack("<4sII", b"glTF", 2, total) + struct.pack("<I4s", len(js), b"JSON") + js
            + struct.pack("<I4s", len(binary), b"BIN\x00") + binary)


def main() -> None:
    (HERE / "places.geojson").write_text(json.dumps(GEOJSON, indent=1) + "\n", encoding="utf-8")
    (HERE / "places.kml").write_text(KML, encoding="utf-8")
    (HERE / "places.kmz").write_bytes(zip_bytes({"doc.kml": KML.encode("utf-8")}))
    (HERE / "districts.zip").write_bytes(zip_bytes(shapefile_polygons(DISTRICTS)))
    (HERE / "cities.csv").write_text(cities_csv(), encoding="utf-8")
    (HERE / "offices.csv").write_text(OFFICES_CSV, encoding="utf-8")
    (HERE / "stations.tsv").write_text(STATIONS_TSV, encoding="utf-8")
    w, h = 96, 64
    west, south, east, north = 8.40, 11.90, 8.64, 12.06
    px = kano_pixels(w, h)
    (HERE / "kano_4326.tif").write_bytes(
        geotiff(w, h, px, ((east - west) / w, (north - south) / h), (west, north), GEO_4326))
    mw, ms, me, mn = merc_x(west), merc_y(south), merc_x(east), merc_y(north)
    (HERE / "kano_3857.tif").write_bytes(
        geotiff(w, h, px, ((me - mw) / w, (mn - ms) / h), (mw, mn), GEO_3857))
    (HERE / "utm_32632.tif").write_bytes(
        geotiff(8, 8, bytes(range(64)), (30.0, 30.0), (500000.0, 1330000.0), GEO_32632))
    (HERE / "tetra.glb").write_bytes(tetra_glb())


if __name__ == "__main__":
    main()
