// Import anything, then see it as a table: Google Earth's data import, free.
//
// Reads KML, KMZ, GeoJSON, zipped shapefiles, CSV and TSV (a latitude and
// longitude pair, or an address column geocoded through POST /api/geocode/batch),
// GeoTIFF (draped when it is EPSG:4326 or 3857) and GLB models (placed at the
// next globe click, with scale and heading). Files are read in this browser
// and never uploaded; only addresses go to the server, which asks OpenStreetMap's
// Nominatim at one a second.
//
// KML goes through static/js/maptools.js's XML reader (SDAMapTools.parseXml)
// and its placemark description reader; GPX files are handed to Map tools'
// own import, and so is KML or KMZ with a NetworkLink, TimeSpan, TimeStamp,
// gx:Track or PhotoOverlay (SDAMapTools.loadKml, a Cesium.KmlDataSource layer
// the time bar plays). Zipped shapefiles use shpjs, GeoTIFF uses geotiff.js and KMZ uses
// JSZip, all MIT and vendored under static/js/vendor/ (NOTICE.txt there), each
// loaded only when a file of its kind arrives.
//
// Every layer opens as a data table: sortable columns, a filter box, row
// selection, a colour for the selected rows, and colour by any column (viridis
// for numbers, a 10-colour set for categories). Above 20,000 features the
// points become one clustered primitive collection and the layer is read-only.
// Everything drawn answers a click with its own rows.
//
// Public surface (window.SDAImporter):
//   init(ctx) / setEnabled(on) / isActive()
//   sniff(name, bytes) -> 'geojson'|'kml'|'kmz'|'shp'|'csv'|'tsv'|'geotiff'|'glb'|null
//   csvColumns(header) -> {lat, lon} | {address} | null (header names as given)
//   importBytes(name, bytes) -> Promise<layer summary>   importUrl(url) -> Promise
//   layers() / table(id) / openTable(id) / setFilter(text) / sortBy(column)
//   selectRows(indices) / colorSelected(css) / colorByColumn(column) / geocode(id)
//   parseDelimited / geotiffProjection / planDraw / clusterPoints / cellDegForHeight
//   viridis / categoricalColor / colorBy / sortRows / filterRows / sheetsCsvUrl
(function (global) {
  'use strict';

  var MAX_ENTITIES = 20000;
  var MAX_GEOCODE = 500;
  var GEOCODE_CHUNK = 25;
  var MAX_FILE_BYTES = 250 * 1024 * 1024;
  var MAX_TABLE_ROWS = 300;
  var MAX_RASTER_PX = 2048;
  var MAX_LABELS = 300;
  var MAX_CARD_ROWS = 30;
  var PANEL_TITLE = 'Import Data';
  var VENDOR = 'static/js/vendor/';
  var CREDIT = 'Readers: shpjs, geotiff.js and JSZip (MIT). Addresses: Nominatim, ' +
    '(c) OpenStreetMap contributors, ODbL.';
  var HINT = 'KML, KMZ, GeoJSON, zipped shapefile, CSV or TSV (latitude and longitude, or an ' +
    'address column), GeoTIFF (EPSG:4326 or 3857) or GLB. Or drop files on the globe. Files ' +
    'stay in this browser.';
  var KINDS = ['geojson', 'kml', 'kmz', 'shp', 'csv', 'tsv', 'geotiff', 'glb'];
  var KIND_NAMES = { geojson: 'GeoJSON', kml: 'KML', kmz: 'KMZ', shp: 'Shapefile', csv: 'CSV',
    tsv: 'TSV', geotiff: 'GeoTIFF', glb: 'GLB model' };
  var UNKNOWN = 'is not a file the importer reads. It reads KML, KMZ, GeoJSON, zipped ' +
    'shapefiles, CSV, TSV, GeoTIFF and GLB.';
  var LAYER_COLORS = ['#ffb000', '#4e79a7', '#59a14f', '#e15759', '#b07aa1', '#76b7b2'];

  // Viridis (matplotlib, CC0), ten stops from 0 to 1.
  var VIRIDIS = ['#440154', '#482878', '#3e4989', '#31688e', '#26828e', '#1f9e89', '#35b779',
    '#6ece58', '#b5de2b', '#fde725'];
  // Tableau 10, the ten-colour categorical set.
  var CATEGORICAL = ['#4e79a7', '#f28e2b', '#e15759', '#76b7b2', '#59a14f', '#edc948', '#b07aa1',
    '#ff9da7', '#9c755f', '#bab0ac'];

  var LAT_NAMES = ['lat', 'latitude', 'y'];
  var LON_NAMES = ['lon', 'lng', 'long', 'longitude', 'x'];
  var ADDRESS_NAMES = ['address', 'addr', 'fulladdress', 'streetaddress', 'mailingaddress',
    'location', 'place'];

  // ---------------------------------------------------------------- bytes and text

  // Nothing is measured on, or read off, Google's 3D tiles (photorule.js).
  function onGoogle() { return !!(global.SDAPhotoRule && global.SDAPhotoRule.on()); }

  function toBytes(data) {
    if (data == null) return new Uint8Array(0);
    if (data instanceof Uint8Array) return data;
    if (typeof ArrayBuffer !== 'undefined' && data instanceof ArrayBuffer) return new Uint8Array(data);
    if (data && data.buffer && typeof data.byteLength === 'number') {
      return new Uint8Array(data.buffer, data.byteOffset || 0, data.byteLength);
    }
    if (Array.isArray(data)) return new Uint8Array(data);
    if (typeof data === 'string') {
      var out = new Uint8Array(data.length);
      for (var i = 0; i < data.length; i++) out[i] = data.charCodeAt(i) & 0xff;
      return out;
    }
    return new Uint8Array(0);
  }

  function arrayBufferOf(bytes) {
    var b = toBytes(bytes);
    if (b.byteOffset === 0 && b.byteLength === b.buffer.byteLength) return b.buffer;
    return b.buffer.slice(b.byteOffset, b.byteOffset + b.byteLength);
  }

  // UTF-8 to a string; TextDecoder when the page has one.
  function decodeText(data, limit) {
    var b = toBytes(data);
    if (limit != null && b.length > limit) b = b.subarray(0, limit);
    if (typeof global.TextDecoder === 'function') {
      try { return new global.TextDecoder('utf-8').decode(b); } catch (err) { /* fall through */ }
    }
    var out = [];
    var i = 0;
    while (i < b.length) {
      var c = b[i++];
      if (c < 0x80) out.push(c);
      else if (c >= 0xc0 && c < 0xe0 && i < b.length) out.push(((c & 0x1f) << 6) | (b[i++] & 0x3f));
      else if (c >= 0xe0 && c < 0xf0 && i + 1 < b.length) {
        out.push(((c & 0x0f) << 12) | ((b[i] & 0x3f) << 6) | (b[i + 1] & 0x3f));
        i += 2;
      } else if (c >= 0xf0 && i + 2 < b.length) {
        var cp = ((c & 0x07) << 18) | ((b[i] & 0x3f) << 12) | ((b[i + 1] & 0x3f) << 6) | (b[i + 2] & 0x3f);
        i += 3;
        cp -= 0x10000;
        out.push(0xd800 + (cp >> 10), 0xdc00 + (cp & 0x3ff));
      } else out.push(0xfffd);
    }
    var s = '';
    for (var j = 0; j < out.length; j += 4096) s += String.fromCharCode.apply(null, out.slice(j, j + 4096));
    return s;
  }

  function startsWith(b, sig) {
    if (b.length < sig.length) return false;
    for (var i = 0; i < sig.length; i++) if (b[i] !== sig[i]) return false;
    return true;
  }

  // File names inside a zip, read from its central directory (the end of the file).
  function zipNames(b) {
    var names = [];
    var from = Math.max(0, b.length - 4 * 1024 * 1024);
    for (var i = from; i + 46 <= b.length; i++) {
      if (b[i] === 0x50 && b[i + 1] === 0x4b && b[i + 2] === 0x01 && b[i + 3] === 0x02) {
        var len = b[i + 28] | (b[i + 29] << 8);
        var name = '';
        for (var k = 0; k < len && i + 46 + k < b.length; k++) name += String.fromCharCode(b[i + 46 + k]);
        names.push(name);
        i += 45 + len;
      }
    }
    return names;
  }

  function extOf(name) {
    var m = /\.([a-z0-9]+)$/i.exec(String(name || '').split(/[?#]/)[0]);
    return m ? m[1].toLowerCase() : '';
  }

  function sniff(name, bytes) {
    var b = toBytes(bytes);
    var ext = extOf(name);
    if (!b.length) return null;
    if (startsWith(b, [0x50, 0x4b, 0x03, 0x04]) || startsWith(b, [0x50, 0x4b, 0x05, 0x06])) {
      var names = zipNames(b).map(function (n) { return n.toLowerCase(); });
      var hasShp = names.some(function (n) { return /\.shp$/.test(n); });
      var hasKml = names.some(function (n) { return /\.kml$/.test(n); });
      if (ext === 'kmz' && (hasKml || !names.length)) return 'kmz';
      if (hasShp) return 'shp';
      if (hasKml) return 'kmz';
      return null;
    }
    if (startsWith(b, [0x49, 0x49, 0x2a, 0x00]) || startsWith(b, [0x4d, 0x4d, 0x00, 0x2a]) ||
        startsWith(b, [0x49, 0x49, 0x2b, 0x00]) || startsWith(b, [0x4d, 0x4d, 0x00, 0x2b])) {
      return 'geotiff';
    }
    if (startsWith(b, [0x67, 0x6c, 0x54, 0x46])) return 'glb';
    if (startsWith(b, [0x00, 0x00, 0x27, 0x0a])) return 'shp';
    var head = decodeText(b, 8192).replace(/^﻿/, '');
    var trimmed = head.replace(/^\s+/, '');
    var c0 = trimmed.charAt(0);
    if (c0 === '{' || c0 === '[') return 'geojson';
    if (c0 === '<') {
      if (/<kml[\s>]/i.test(trimmed)) return 'kml';
      return null;
    }
    if (ext === 'geojson' || ext === 'json' || ext === 'kml' || ext === 'kmz' || ext === 'tif' ||
        ext === 'tiff' || ext === 'glb' || ext === 'shp' || ext === 'zip' || ext === 'gpx') {
      return null;
    }
    var first = trimmed.split(/\r?\n/)[0] || '';
    if (!first || /[\x00-\x08]/.test(head)) return null;
    var tabs = first.split('\t').length - 1;
    var commas = first.split(',').length - 1;
    var semis = first.split(';').length - 1;
    if (ext === 'tsv' || ext === 'tab') return 'tsv';
    if (ext === 'csv') return 'csv';
    if (tabs > 0 && tabs >= commas) return 'tsv';
    if (commas > 0 || semis > 0) return 'csv';
    return null;
  }

  // ---------------------------------------------------------------- CSV and TSV

  function normName(h) {
    return String(h == null ? '' : h).toLowerCase().replace(/\([^)]*\)|\[[^\]]*\]/g, '')
      .replace(/[^a-z0-9]/g, '');
  }

  function findColumn(header, names) {
    for (var n = 0; n < names.length; n++) {
      for (var i = 0; i < header.length; i++) {
        if (normName(header[i]) === names[n]) return header[i];
      }
    }
    return null;
  }

  function csvColumns(header) {
    var h = (header || []).map(function (x) { return String(x == null ? '' : x); });
    var lat = findColumn(h, LAT_NAMES);
    var lon = findColumn(h, LON_NAMES);
    if (lat !== null && lon !== null && lat !== lon) return { lat: lat, lon: lon };
    var address = findColumn(h, ADDRESS_NAMES);
    if (address !== null) return { address: address };
    return null;
  }

  // RFC 4180 rows: quoted fields, doubled quotes, CR LF. The delimiter is
  // ',' ';' or a tab; for CSV a semicolon wins when the header has more of them.
  function parseDelimited(text, delim) {
    var src = String(text == null ? '' : text).replace(/^﻿/, '');
    if (!delim) {
      var first = src.split(/\r?\n/)[0] || '';
      delim = first.split('\t').length > first.split(',').length ? '\t' :
        first.split(';').length > first.split(',').length ? ';' : ',';
    }
    var rows = [];
    var row = [];
    var field = '';
    var quoted = false;
    var i = 0;
    var n = src.length;
    while (i < n) {
      var c = src.charAt(i);
      if (quoted) {
        if (c === '"') {
          if (src.charAt(i + 1) === '"') { field += '"'; i += 2; continue; }
          quoted = false; i++; continue;
        }
        field += c; i++; continue;
      }
      if (c === '"' && field === '') { quoted = true; i++; continue; }
      if (c === delim) { row.push(field); field = ''; i++; continue; }
      if (c === '\r' || c === '\n') {
        row.push(field); field = '';
        if (row.length > 1 || row[0] !== '') rows.push(row);
        row = [];
        if (c === '\r' && src.charAt(i + 1) === '\n') i++;
        i++;
        continue;
      }
      field += c; i++;
    }
    if (field !== '' || row.length) {
      row.push(field);
      if (row.length > 1 || row[0] !== '') rows.push(row);
    }
    var header = (rows.shift() || []).map(function (h, k) {
      var t = String(h).trim();
      return t || 'column ' + (k + 1);
    });
    return { header: dedupeHeader(header), rows: rows, delimiter: delim };
  }

  function dedupeHeader(header) {
    var seen = {};
    return header.map(function (h) {
      var key = h;
      var k = 2;
      while (Object.prototype.hasOwnProperty.call(seen, key)) key = h + ' ' + (k++);
      seen[key] = true;
      return key;
    });
  }

  function num(v) {
    if (typeof v === 'number') return isFinite(v) ? v : NaN;
    var s = String(v == null ? '' : v).trim();
    if (!s) return NaN;
    var x = Number(s);
    if (!isFinite(x) && /^-?\d+,\d+$/.test(s)) x = Number(s.replace(',', '.'));
    return isFinite(x) ? x : NaN;
  }

  function delimitedToFeatures(text, delim) {
    var t = parseDelimited(text, delim);
    var cols = csvColumns(t.header);
    var features = [];
    var skipped = 0;
    t.rows.forEach(function (r) {
      var props = {};
      t.header.forEach(function (h, k) { props[h] = r[k] == null ? '' : String(r[k]).trim(); });
      if (cols && cols.lat) {
        var lat = num(props[cols.lat]);
        var lon = num(props[cols.lon]);
        if (!(lat >= -90 && lat <= 90 && lon >= -180 && lon <= 180)) { skipped++; return; }
        features.push({ geometry: { type: 'Point', coordinates: [lon, lat] }, properties: props });
      } else {
        features.push({ geometry: null, properties: props });
      }
    });
    if (!cols) {
      throw new Error('it has no latitude and longitude columns (lat, latitude or y with lon, lng, ' +
        'longitude or x) and no address column.');
    }
    return { features: features, columns: t.header, skipped: skipped,
      address: cols.address || null, latColumn: cols.lat || null, lonColumn: cols.lon || null };
  }

  // A Google Sheets link becomes its CSV export; anything else is left alone.
  function sheetsCsvUrl(url) {
    var s = String(url || '').trim();
    var m = /^https:\/\/docs\.google\.com\/spreadsheets\/d\/([A-Za-z0-9_-]+)/.exec(s);
    if (!m || m[1] === 'e') return s;
    var gid = /[#&?]gid=(\d+)/.exec(s);
    return 'https://docs.google.com/spreadsheets/d/' + m[1] + '/export?format=csv' +
      (gid ? '&gid=' + gid[1] : '');
  }

  // ---------------------------------------------------------------- GeoJSON

  function looksProjected(coords) {
    var bad = false;
    (function walk(c) {
      if (bad || !Array.isArray(c)) return;
      if (typeof c[0] === 'number') {
        if (Math.abs(c[0]) > 180.0001 || Math.abs(c[1]) > 90.0001) bad = true;
        return;
      }
      for (var i = 0; i < c.length && !bad; i++) walk(c[i]);
    })(coords);
    return bad;
  }

  function geojsonToFeatures(input) {
    var obj = input;
    if (typeof input === 'string') {
      try { obj = JSON.parse(input); } catch (err) { throw new Error('it is not valid JSON.'); }
    }
    if (!obj || typeof obj !== 'object') throw new Error('it has no features.');
    var crs = obj.crs && obj.crs.properties && String(obj.crs.properties.name || '');
    if (crs && !/CRS84|4326/i.test(crs)) {
      throw new Error('it uses ' + crs + '; save it as longitude and latitude (EPSG:4326) and ' +
        'import again.');
    }
    var list = Array.isArray(obj) ? obj : obj.type === 'FeatureCollection' ? obj.features :
      obj.type === 'Feature' ? [obj] : obj.type ? [{ type: 'Feature', properties: {}, geometry: obj }] : null;
    if (!Array.isArray(list)) throw new Error('it has no features.');
    var features = [];
    var skipped = 0;
    var projected = false;
    list.forEach(function (f) {
      if (!f || typeof f !== 'object' || !f.geometry || typeof f.geometry !== 'object') { skipped++; return; }
      if (looksProjected(f.geometry.coordinates)) { projected = true; skipped++; return; }
      var props = f.properties && typeof f.properties === 'object' ? flatProps(f.properties) : {};
      features.push({ geometry: f.geometry, properties: props });
    });
    if (!features.length && projected) {
      throw new Error('its coordinates are not longitude and latitude; save it as EPSG:4326 and ' +
        'import again.');
    }
    return { features: features, columns: columnsOf(features), skipped: skipped };
  }

  function flatProps(p) {
    var out = {};
    Object.keys(p).forEach(function (k) {
      var v = p[k];
      if (v == null) out[k] = '';
      else if (typeof v === 'object') {
        try { out[k] = JSON.stringify(v).slice(0, 500); } catch (err) { out[k] = ''; }
      } else out[k] = v;
    });
    return out;
  }

  function columnsOf(features) {
    var seen = {};
    var cols = [];
    for (var i = 0; i < features.length && i < 5000; i++) {
      var p = features[i].properties || {};
      for (var k in p) {
        if (Object.prototype.hasOwnProperty.call(p, k) && !seen[k]) { seen[k] = true; cols.push(k); }
      }
    }
    return cols;
  }

  // ---------------------------------------------------------------- KML

  function kids(node, name) {
    return (node && node.children || []).filter(function (c) { return c.name === name; });
  }
  function kid(node, name) { return kids(node, name)[0] || null; }
  function descendants(node, name, out) {
    out = out || [];
    (node && node.children || []).forEach(function (c) {
      if (c.name === name) out.push(c);
      descendants(c, name, out);
    });
    return out;
  }
  function textOf(node) {
    if (!node) return '';
    return (node.text || '') + (node.children || []).map(textOf).join('');
  }

  function kmlCoords(text) {
    var out = [];
    String(text || '').trim().split(/\s+/).forEach(function (t) {
      var p = t.split(',');
      if (p.length < 2) return;
      var lon = Number(p[0]);
      var lat = Number(p[1]);
      if (isFinite(lon) && isFinite(lat)) out.push([lon, lat]);
    });
    return out;
  }

  // KML colours are aabbggrr.
  function kmlColor(text) {
    var s = String(text || '').trim().replace(/^#/, '');
    if (!/^[0-9a-f]{8}$/i.test(s)) return '';
    return '#' + s.slice(6, 8) + s.slice(4, 6) + s.slice(2, 4);
  }

  function kmlStyleColor(style) {
    if (!style) return '';
    var order = ['iconstyle', 'linestyle', 'polystyle', 'labelstyle'];
    for (var i = 0; i < order.length; i++) {
      var c = kmlColor(textOf(kid(kid(style, order[i]), 'color')));
      if (c) return c;
    }
    return '';
  }

  function kmlGeometry(g) {
    switch (g.name) {
      case 'point': {
        var p = kmlCoords(textOf(kid(g, 'coordinates')))[0];
        return p ? { type: 'Point', coordinates: p } : null;
      }
      case 'linestring': {
        var l = kmlCoords(textOf(kid(g, 'coordinates')));
        return l.length >= 2 ? { type: 'LineString', coordinates: l } : null;
      }
      case 'linearring': {
        var r = kmlCoords(textOf(kid(g, 'coordinates')));
        return r.length >= 3 ? { type: 'Polygon', coordinates: [r] } : null;
      }
      case 'polygon': {
        var outer = kmlCoords(textOf(kid(kid(kid(g, 'outerboundaryis'), 'linearring'), 'coordinates')));
        if (outer.length < 3) return null;
        var rings = [outer];
        kids(g, 'innerboundaryis').forEach(function (ib) {
          var inner = kmlCoords(textOf(kid(kid(ib, 'linearring'), 'coordinates')));
          if (inner.length >= 3) rings.push(inner);
        });
        return { type: 'Polygon', coordinates: rings };
      }
      case 'track': {
        var t = kids(g, 'coord').map(function (c) {
          var parts = textOf(c).trim().split(/\s+/);
          return [Number(parts[0]), Number(parts[1])];
        }).filter(function (q) { return isFinite(q[0]) && isFinite(q[1]); });
        return t.length >= 2 ? { type: 'LineString', coordinates: t } : null;
      }
      case 'multigeometry':
      case 'multitrack': {
        var parts2 = g.children.map(kmlGeometry).filter(Boolean);
        if (!parts2.length) return null;
        return parts2.length === 1 ? parts2[0] : { type: 'GeometryCollection', geometries: parts2 };
      }
      default:
        return null;
    }
  }

  function kmlToFeatures(text) {
    var tools = global.SDAMapTools;
    if (!tools || typeof tools.parseXml !== 'function') {
      throw new Error('the KML reader (static/js/maptools.js) is not loaded.');
    }
    var root = tools.parseXml(text);
    var kml = descendants(root, 'kml')[0] || root;
    var styles = {};
    descendants(kml, 'style').forEach(function (s) { if (s.attrs.id) styles[s.attrs.id] = kmlStyleColor(s); });
    var maps = {};
    descendants(kml, 'stylemap').forEach(function (sm) {
      if (!sm.attrs.id) return;
      kids(sm, 'pair').forEach(function (p) {
        if (textOf(kid(p, 'key')).trim() === 'normal') maps[sm.attrs.id] = textOf(kid(p, 'styleurl')).trim();
      });
    });
    function resolve(url, depth) {
      var id = String(url || '').trim().replace(/^.*#/, '');
      if (!id || depth > 3) return '';
      if (styles[id]) return styles[id];
      if (maps[id]) return resolve(maps[id], depth + 1);
      return '';
    }
    var placemarks = descendants(kml, 'placemark');
    if (!placemarks.length && !descendants(kml, 'document').length && kml === root) {
      throw new Error('it has no <kml> document.');
    }
    var features = [];
    var skipped = 0;
    placemarks.forEach(function (pm) {
      var geom = null;
      for (var i = 0; i < pm.children.length && !geom; i++) geom = kmlGeometry(pm.children[i]);
      if (!geom) { skipped++; return; }
      var props = { name: textOf(kid(pm, 'name')).trim() };
      var rawDesc = textOf(kid(pm, 'description'));
      if (rawDesc.trim()) {
        var note = typeof tools.descriptionFromHtml === 'function' ? tools.descriptionFromHtml(rawDesc)
          : { description: rawDesc.trim(), photo: '' };
        props.description = note.description;
        if (note.photo) props.photo = note.photo;
      }
      var ext = kid(pm, 'extendeddata');
      if (ext) {
        kids(ext, 'data').forEach(function (d) {
          if (d.attrs.name) props[d.attrs.name] = textOf(kid(d, 'value')).trim();
        });
        descendants(ext, 'simpledata').forEach(function (sd) {
          if (sd.attrs.name) props[sd.attrs.name] = textOf(sd).trim();
        });
      }
      var color = kmlStyleColor(kid(pm, 'style')) || resolve(textOf(kid(pm, 'styleurl')), 0);
      features.push({ geometry: geom, properties: props, color: color || '' });
    });
    var overlays = descendants(kml, 'groundoverlay').length + descendants(kml, 'networklink').length;
    return { features: features, columns: columnsOf(features), skipped: skipped + overlays,
      note: overlays ? overlays + ' ground overlays or network links are not drawn.' : '' };
  }

  // ---------------------------------------------------------------- GeoTIFF

  var MERCATOR_CODES = [3857, 3785, 900913, 102100, 102113];

  function geotiffProjection(keys) {
    var k = keys || {};
    var projected = Number(k.ProjectedCSTypeGeoKey);
    var geographic = Number(k.GeographicTypeGeoKey);
    var model = Number(k.GTModelTypeGeoKey);
    var epsg = null;
    if (isFinite(projected) && projected > 0 && projected !== 32767) epsg = projected;
    else if (model !== 1 && isFinite(geographic) && geographic > 0 && geographic !== 32767) epsg = geographic;
    if (epsg !== null && MERCATOR_CODES.indexOf(epsg) >= 0) {
      return { epsg: 3857, drape: true, sentence: '' };
    }
    if (epsg === 4326 || (epsg === null && model === 2)) {
      return { epsg: 4326, drape: true, sentence: '' };
    }
    if (epsg === null) {
      return { epsg: null, drape: false,
        sentence: 'This GeoTIFF names no EPSG code; only 4326 and 3857 drape.' };
    }
    return { epsg: epsg, drape: false,
      sentence: 'This GeoTIFF uses EPSG:' + epsg + '; only 4326 and 3857 drape.' };
  }

  var R_MERC = 6378137;
  function mercToLon(x) { return x / R_MERC * 180 / Math.PI; }
  function mercToLat(y) { return (2 * Math.atan(Math.exp(y / R_MERC)) - Math.PI / 2) * 180 / Math.PI; }
  function latToMerc(lat) { return R_MERC * Math.log(Math.tan(Math.PI / 4 + lat * Math.PI / 360)); }

  // ---------------------------------------------------------------- colour

  function hexToRgb(hex) {
    var s = String(hex || '').replace('#', '');
    if (s.length === 3) s = s.charAt(0) + s.charAt(0) + s.charAt(1) + s.charAt(1) + s.charAt(2) + s.charAt(2);
    var n = parseInt(s, 16);
    return [(n >> 16) & 255, (n >> 8) & 255, n & 255];
  }
  function rgbToHex(r, g, b) {
    function h(v) { var t = Math.max(0, Math.min(255, Math.round(v))).toString(16); return t.length < 2 ? '0' + t : t; }
    return '#' + h(r) + h(g) + h(b);
  }

  function viridisRgb(t) {
    var x = Math.max(0, Math.min(1, isFinite(t) ? t : 0)) * (VIRIDIS.length - 1);
    var i = Math.min(VIRIDIS.length - 2, Math.floor(x));
    var f = x - i;
    var a = hexToRgb(VIRIDIS[i]);
    var b = hexToRgb(VIRIDIS[i + 1]);
    return [a[0] + (b[0] - a[0]) * f, a[1] + (b[1] - a[1]) * f, a[2] + (b[2] - a[2]) * f];
  }
  function viridis(t) { var c = viridisRgb(t); return rgbToHex(c[0], c[1], c[2]); }
  function categoricalColor(i) { return CATEGORICAL[((i % 10) + 10) % 10]; }

  function isNumericColumn(values) {
    var filled = 0;
    var numeric = 0;
    values.forEach(function (v) {
      if (v === '' || v == null) return;
      filled++;
      if (isFinite(num(v))) numeric++;
    });
    return filled > 0 && numeric / filled >= 0.9;
  }

  function fmtNum(v) {
    if (!isFinite(v)) return '';
    var a = Math.abs(v);
    if (a >= 1e6 || (a > 0 && a < 1e-3)) return v.toExponential(2);
    if (a >= 100) return String(Math.round(v));
    return String(Math.round(v * 100) / 100);
  }

  // Colour for each feature by one column: viridis over the numeric range, or
  // the ten categorical colours (the nine commonest values, then "Other").
  function colorBy(features, column) {
    var values = features.map(function (f) { var p = f.properties || {}; return p[column]; });
    if (isNumericColumn(values)) {
      var nums = values.map(num);
      var lo = Infinity;
      var hi = -Infinity;
      nums.forEach(function (v) { if (isFinite(v)) { lo = Math.min(lo, v); hi = Math.max(hi, v); } });
      var span = hi > lo ? hi - lo : 1;
      var colors = nums.map(function (v) { return isFinite(v) ? viridis((v - lo) / span) : '#808080'; });
      var legend = [0, 0.25, 0.5, 0.75, 1].map(function (t) { return [viridis(t), fmtNum(lo + t * (hi - lo))]; });
      return { kind: 'numeric', column: column, colors: colors, legend: legend, min: lo, max: hi };
    }
    var counts = {};
    values.forEach(function (v) { var k = v == null ? '' : String(v); counts[k] = (counts[k] || 0) + 1; });
    var order = Object.keys(counts).sort(function (a, b) { return counts[b] - counts[a] || (a < b ? -1 : 1); });
    var many = order.length > 10;
    var top = many ? order.slice(0, 9) : order;
    var index = {};
    top.forEach(function (k, i) { index[k] = i; });
    var cats = values.map(function (v) {
      var k = v == null ? '' : String(v);
      return Object.prototype.hasOwnProperty.call(index, k) ? categoricalColor(index[k]) : CATEGORICAL[9];
    });
    var leg = top.map(function (k, i) { return [categoricalColor(i), k === '' ? '(empty)' : k]; });
    if (many) leg.push([CATEGORICAL[9], 'Other (' + (order.length - 9) + ' values)']);
    return { kind: 'categorical', column: column, colors: cats, legend: leg };
  }

  // ---------------------------------------------------------------- table helpers

  function sortRows(rows, features, column, dir) {
    var sign = dir === 'desc' ? -1 : 1;
    var vals = rows.map(function (i) { var p = features[i].properties || {}; return p[column]; });
    var numeric = isNumericColumn(vals);
    var keyed = rows.map(function (i, k) { return { i: i, v: vals[k] }; });
    keyed.sort(function (a, b) {
      var ae = a.v === '' || a.v == null;
      var be = b.v === '' || b.v == null;
      if (ae !== be) return ae ? 1 : -1;
      var c;
      if (numeric) c = num(a.v) - num(b.v);
      else {
        var x = String(a.v).toLowerCase();
        var y = String(b.v).toLowerCase();
        c = x < y ? -1 : x > y ? 1 : 0;
      }
      return c ? c * sign : a.i - b.i;
    });
    return keyed.map(function (k) { return k.i; });
  }

  function filterRows(features, text) {
    var q = String(text || '').trim().toLowerCase();
    var out = [];
    for (var i = 0; i < features.length; i++) {
      if (!q) { out.push(i); continue; }
      var p = features[i].properties || {};
      for (var k in p) {
        if (Object.prototype.hasOwnProperty.call(p, k) && String(p[k]).toLowerCase().indexOf(q) >= 0) {
          out.push(i);
          break;
        }
      }
    }
    return out;
  }

  // ---------------------------------------------------------------- size rules

  function isPoint(f) { return !!(f.geometry && f.geometry.type === 'Point'); }

  function planDraw(features) {
    var n = features.length;
    if (n <= MAX_ENTITIES) return { mode: 'entities', readOnly: false, sentence: '' };
    var points = 0;
    features.forEach(function (f) { if (isPoint(f)) points++; });
    var others = n - points;
    var dropped = Math.max(0, others - MAX_ENTITIES);
    var s = n.toLocaleString('en-US') + ' features, over the ' + MAX_ENTITIES.toLocaleString('en-US') +
      ' drawn one by one: the points are one clustered layer and the layer is read-only (no restyle).';
    if (dropped) s += ' ' + dropped.toLocaleString('en-US') + ' lines and shapes past the first 20,000 are left out.';
    return { mode: 'primitives', readOnly: true, sentence: s };
  }

  // Grid clusters of [lon, lat, index] points: one entry per occupied cell, at
  // the mean position, with the count and the first index. cellDeg 0 keeps all.
  function clusterPoints(points, cellDeg) {
    if (!(cellDeg > 0)) {
      return points.map(function (p) { return { lon: p[0], lat: p[1], count: 1, index: p[2] }; });
    }
    var cells = {};
    var order = [];
    points.forEach(function (p) {
      var key = Math.floor((p[0] + 180) / cellDeg) + ':' + Math.floor((p[1] + 90) / cellDeg);
      var c = cells[key];
      if (!c) { c = cells[key] = { sx: 0, sy: 0, count: 0, index: p[2] }; order.push(key); }
      c.sx += p[0]; c.sy += p[1]; c.count++;
    });
    return order.map(function (k) {
      var c = cells[k];
      return { lon: c.sx / c.count, lat: c.sy / c.count, count: c.count, index: c.index };
    });
  }

  // Cluster cell size for a camera height in metres: none below 50 km.
  function cellDegForHeight(h) {
    if (!(h > 50000)) return 0;
    return Math.max(0.02, Math.min(10, h / 2e6));
  }

  function featureBounds(features) {
    var w = Infinity;
    var s = Infinity;
    var e = -Infinity;
    var n = -Infinity;
    function walk(c) {
      if (!Array.isArray(c)) return;
      if (typeof c[0] === 'number') {
        if (isFinite(c[0]) && isFinite(c[1])) {
          w = Math.min(w, c[0]); e = Math.max(e, c[0]); s = Math.min(s, c[1]); n = Math.max(n, c[1]);
        }
        return;
      }
      c.forEach(walk);
    }
    function geom(g) {
      if (!g) return;
      if (g.type === 'GeometryCollection') (g.geometries || []).forEach(geom);
      else walk(g.coordinates);
    }
    features.forEach(function (f) { geom(f.geometry); });
    return isFinite(w) ? [w, s, e, n] : null;
  }

  function cardRows(layerName, props) {
    var rows = [['LAYER', layerName]];
    var keys = Object.keys(props || {});
    keys.slice(0, MAX_CARD_ROWS).forEach(function (k) {
      var v = props[k];
      if (v === '' || v == null) return;
      rows.push([String(k).toUpperCase().slice(0, 40), String(v).slice(0, 300)]);
    });
    if (keys.length > MAX_CARD_ROWS) rows.push(['MORE', (keys.length - MAX_CARD_ROWS) + ' more columns in the table']);
    return rows;
  }

  function featureName(props, fallback) {
    var p = props || {};
    var keys = ['name', 'Name', 'NAME', 'title', 'Title', 'label', 'City', 'city', 'id', 'ID'];
    for (var i = 0; i < keys.length; i++) {
      if (p[keys[i]] !== undefined && p[keys[i]] !== '') return String(p[keys[i]]).slice(0, 120);
    }
    return fallback;
  }

  // ---------------------------------------------------------------- vendor loading

  var loading = {};
  function loadScript(file, globalName) {
    if (global[globalName]) return Promise.resolve(global[globalName]);
    if (loading[file]) return loading[file];
    var doc = global.document;
    loading[file] = new Promise(function (resolve, reject) {
      if (!doc || typeof doc.createElement !== 'function') { reject(new Error('no document')); return; }
      var s = doc.createElement('script');
      s.src = VENDOR + file;
      s.async = true;
      s.onload = function () {
        if (global[globalName]) resolve(global[globalName]);
        else reject(new Error(file + ' loaded but did not define ' + globalName));
      };
      s.onerror = function () { reject(new Error(VENDOR + file + ' did not load')); };
      (doc.head || doc.body).appendChild(s);
    });
    loading[file].catch(function () { delete loading[file]; });
    return loading[file];
  }

  // ---------------------------------------------------------------- the module

  var current = null;

  function createModule(ctx) {
    var C = global.Cesium;
    var doc = global.document;
    var viewer = ctx.viewer;
    var scene = viewer.scene;
    var camera = viewer.camera;
    var base = typeof ctx.api === 'string' ? ctx.api : '';
    var m = { layers: [], seq: 0, status: '', open: null, filter: '', sort: null, pendingGlb: null,
      destroyed: false, busy: false };
    var ui = {};
    var cleanup = [];

    function el(tag, cls, text) {
      var e = doc.createElement(tag);
      if (cls) e.className = cls;
      if (text != null) e.textContent = text;
      return e;
    }
    function button(text, title, fn) {
      var b = el('button', 'mode-btn', text);
      if (title) b.title = title;
      b.addEventListener('click', function (ev) {
        if (ev && typeof ev.stopPropagation === 'function') ev.stopPropagation();
        fn();
      });
      return b;
    }
    function intel(text) {
      if (typeof ctx.addIntelItem === 'function') {
        try { ctx.addIntelItem(text); } catch (err) { /* the feed is optional */ }
      }
    }
    function setStatus(text) {
      m.status = text || '';
      if (ui.status) ui.status.textContent = m.status;
    }
    function render() {
      if (scene && typeof scene.requestRender === 'function') scene.requestRender();
    }
    function color(css, alpha) {
      var c = C.Color.fromCssColorString(css);
      return alpha == null ? c : c.withAlpha(alpha);
    }
    function layerById(id) {
      for (var i = 0; i < m.layers.length; i++) if (m.layers[i].id === id) return m.layers[i];
      return null;
    }

    // -------- panel

    function buildPanel() {
      if (!ctx.mount || typeof ctx.mount.appendChild !== 'function') return;
      var root = el('div', 'panel');
      root.appendChild(el('h3', null, PANEL_TITLE));
      var body = el('div', 'panel-body');
      var buttons = el('div', 'mode-buttons');
      ui.file = el('input');
      ui.file.type = 'file';
      ui.file.multiple = true;
      ui.file.accept = '.kml,.kmz,.geojson,.json,.zip,.shp,.csv,.tsv,.tab,.txt,.tif,.tiff,.glb,.gpx';
      ui.file.style.display = 'none';
      ui.file.addEventListener('change', function () {
        var files = Array.prototype.slice.call(ui.file.files || []);
        importFiles(files);
        ui.file.value = '';
      });
      buttons.appendChild(button('OPEN FILE', 'Import files from this computer', function () { ui.file.click(); }));
      buttons.appendChild(button('FROM LINK', 'Import from a link (a public Google Sheet, a CSV, ' +
        'GeoJSON or KML URL)', function () {
        ui.linkRow.style.display = ui.linkRow.style.display === 'none' ? 'flex' : 'none';
      }));
      body.appendChild(buttons);
      body.appendChild(ui.file);
      ui.linkRow = el('div', 'importer-link');
      ui.linkRow.style.display = 'none';
      ui.linkRow.style.gap = '4px';
      ui.linkRow.style.marginTop = '4px';
      ui.link = el('input');
      ui.link.type = 'url';
      ui.link.placeholder = 'https://... (Google Sheet, CSV, GeoJSON, KML)';
      ui.link.style.flex = '1';
      ui.link.style.minWidth = '0';
      ui.linkRow.appendChild(ui.link);
      ui.linkRow.appendChild(button('GO', 'Fetch and import', function () { importUrl(ui.link.value); }));
      body.appendChild(ui.linkRow);
      ui.status = el('div', 'importer-status', HINT);
      ui.status.style.fontSize = '10px';
      ui.status.style.margin = '5px 0';
      ui.status.style.opacity = '0.85';
      m.status = HINT;
      body.appendChild(ui.status);
      ui.list = el('div', 'importer-layers');
      body.appendChild(ui.list);
      ui.glb = el('div', 'importer-glb');
      ui.glb.style.display = 'none';
      ui.glb.style.fontSize = '10px';
      ui.scale = numberField(ui.glb, 'Scale', '1', '0.01', function () { updateModels(); });
      ui.heading = numberField(ui.glb, 'Heading (degrees)', '0', '1', function () { updateModels(); });
      body.appendChild(ui.glb);
      var credit = el('div', 'importer-credit', CREDIT);
      credit.style.fontSize = '8px';
      credit.style.opacity = '0.6';
      credit.style.marginTop = '5px';
      body.appendChild(credit);
      root.appendChild(body);
      ctx.mount.appendChild(root);
      ui.root = root;
    }

    function numberField(parent, label, value, step, onChange) {
      var line = el('label');
      line.style.display = 'flex';
      line.style.justifyContent = 'space-between';
      line.style.alignItems = 'center';
      line.style.margin = '3px 0';
      line.appendChild(el('span', null, label));
      var input = el('input');
      input.type = 'number';
      input.step = step;
      input.value = value;
      input.style.width = '64px';
      input.addEventListener('change', onChange);
      line.appendChild(input);
      parent.appendChild(line);
      return input;
    }

    function renderList() {
      if (!ui.list) return;
      ui.list.replaceChildren();
      m.layers.forEach(function (layer) {
        var row = el('div', 'importer-layer');
        row.style.display = 'flex';
        row.style.alignItems = 'center';
        row.style.gap = '4px';
        row.style.fontSize = '10px';
        row.style.margin = '3px 0';
        var show = el('input');
        show.type = 'checkbox';
        show.checked = layer.visible;
        show.title = 'Show or hide this layer';
        show.addEventListener('change', function () { setVisible(layer, !!show.checked); });
        row.appendChild(show);
        var swatch = el('span');
        swatch.style.display = 'inline-block';
        swatch.style.width = '8px';
        swatch.style.height = '8px';
        swatch.style.background = layer.color;
        row.appendChild(swatch);
        var label = el('span', 'importer-layer-name', layer.name);
        label.style.flex = '1';
        label.style.overflow = 'hidden';
        label.style.textOverflow = 'ellipsis';
        label.style.whiteSpace = 'nowrap';
        label.title = layer.name + ' (' + KIND_NAMES[layer.kind] + ')';
        row.appendChild(label);
        row.appendChild(el('span', 'count', layer.countText));
        if (layer.features) row.appendChild(smallButton('TABLE', 'Open the data table', function () { openTable(layer.id); }));
        row.appendChild(smallButton('ZOOM', 'Fly to this layer', function () { zoomTo(layer); }));
        row.appendChild(smallButton('X', 'Remove this layer', function () { removeLayer(layer.id); }));
        ui.list.appendChild(row);
        if (layer.address && layer.ungeocoded > 0) {
          var g = el('div', 'importer-geocode');
          g.style.fontSize = '10px';
          g.style.margin = '2px 0 6px 16px';
          var n = Math.min(layer.ungeocoded, MAX_GEOCODE);
          g.appendChild(el('div', null, layer.ungeocoded + ' rows have an address in "' + layer.address +
            '" and no coordinates.' + (layer.ungeocoded > MAX_GEOCODE ? ' The first ' + MAX_GEOCODE +
            ' are geocoded (Nominatim fair use).' : '')));
          g.appendChild(smallButton(layer.geocoding ? 'GEOCODING...' : 'GEOCODE ' + n + ' (about ' +
            fmtDuration(n) + ')', 'Place them with OpenStreetMap Nominatim, one a second',
          function () { geocode(layer.id); }));
          ui.list.appendChild(g);
        }
      });
      var models = m.layers.some(function (l) { return l.kind === 'glb'; }) || m.pendingGlb;
      if (ui.glb) ui.glb.style.display = models ? 'block' : 'none';
    }

    function smallButton(text, title, fn) {
      var b = button(text, title, fn);
      b.style.padding = '2px 5px';
      b.style.fontSize = '9px';
      return b;
    }

    function fmtDuration(n) {
      if (n < 90) return n + ' s';
      return Math.round(n / 60) + ' min';
    }

    // -------- drawing

    function newLayer(name, kind, extra) {
      var id = 'imp' + (++m.seq);
      var layer = { id: id, name: String(name || 'Imported').slice(0, 120), kind: kind, visible: true,
        color: LAYER_COLORS[(m.seq - 1) % LAYER_COLORS.length], ds: null, prims: null,
        features: null, columns: [], mode: 'entities', readOnly: false, sentence: '', entityMap: [],
        colors: null, legend: null, selected: {}, countText: '', note: '' };
      Object.keys(extra || {}).forEach(function (k) { layer[k] = extra[k]; });
      layer.ds = new C.CustomDataSource('sda-import-' + id);
      viewer.dataSources.add(layer.ds);
      m.layers.push(layer);
      return layer;
    }

    function positions(coords) {
      var flat = [];
      coords.forEach(function (p) { flat.push(p[0], p[1]); });
      return C.Cartesian3.fromDegreesArray(flat);
    }

    function addEntity(layer, fi, spec) {
      var f = layer.features[fi];
      spec.name = featureName(f.properties, layer.name + ' #' + (fi + 1));
      spec.properties = { type: 'Imported feature', detail_rows: cardRows(layer.name, f.properties),
        sda_import: layer.id, sda_feature: fi };
      var e = layer.ds.entities.add(spec);
      (layer.entityMap[fi] = layer.entityMap[fi] || []).push(e);
      return e;
    }

    function drawGeometry(layer, fi, g, css, labelled) {
      if (!g) return;
      var H = C.HeightReference || {};
      switch (g.type) {
        case 'Point': {
          var c = g.coordinates;
          if (!Array.isArray(c) || !isFinite(c[0]) || !isFinite(c[1])) return;
          var spec = { position: C.Cartesian3.fromDegrees(c[0], c[1], 0),
            point: { pixelSize: 9, color: color(css), outlineColor: C.Color.BLACK, outlineWidth: 1,
              heightReference: H.CLAMP_TO_GROUND, disableDepthTestDistance: Number.POSITIVE_INFINITY } };
          if (labelled) {
            var name = featureName(layer.features[fi].properties, '');
            if (name) {
              spec.label = { text: name, font: '11px sans-serif', fillColor: C.Color.WHITE,
                outlineColor: C.Color.BLACK, outlineWidth: 2, style: C.LabelStyle && C.LabelStyle.FILL_AND_OUTLINE,
                pixelOffset: new C.Cartesian2(10, -4), horizontalOrigin: C.HorizontalOrigin && C.HorizontalOrigin.LEFT,
                heightReference: H.CLAMP_TO_GROUND, disableDepthTestDistance: Number.POSITIVE_INFINITY,
                distanceDisplayCondition: C.DistanceDisplayCondition ? new C.DistanceDisplayCondition(0, 4e5) : undefined };
            }
          }
          addEntity(layer, fi, spec);
          return;
        }
        case 'MultiPoint':
          (g.coordinates || []).forEach(function (p) { drawGeometry(layer, fi, { type: 'Point', coordinates: p }, css, false); });
          return;
        case 'LineString':
          if (!Array.isArray(g.coordinates) || g.coordinates.length < 2) return;
          addEntity(layer, fi, { polyline: { positions: positions(g.coordinates), width: 2.5,
            material: color(css), clampToGround: true } });
          return;
        case 'MultiLineString':
          (g.coordinates || []).forEach(function (l) { drawGeometry(layer, fi, { type: 'LineString', coordinates: l }, css, false); });
          return;
        case 'Polygon': {
          var rings = g.coordinates || [];
          if (!Array.isArray(rings[0]) || rings[0].length < 3) return;
          var holes = rings.slice(1).filter(function (r) { return Array.isArray(r) && r.length >= 3; })
            .map(function (r) { return new C.PolygonHierarchy(positions(r)); });
          addEntity(layer, fi, { polygon: { hierarchy: new C.PolygonHierarchy(positions(rings[0]), holes),
            material: color(css, 0.4) } });
          addEntity(layer, fi, { polyline: { positions: positions(rings[0]), width: 2,
            material: color(css), clampToGround: true } });
          return;
        }
        case 'MultiPolygon':
          (g.coordinates || []).forEach(function (p) { drawGeometry(layer, fi, { type: 'Polygon', coordinates: p }, css, false); });
          return;
        case 'GeometryCollection':
          (g.geometries || []).forEach(function (p) { drawGeometry(layer, fi, p, css, labelled); });
          return;
        default:
          return;
      }
    }

    function featureColor(layer, fi) {
      var f = layer.features[fi];
      if (layer.colors && layer.colors[fi]) return layer.colors[fi];
      return f.color || layer.color;
    }

    function drawFeatures(layer) {
      layer.ds.entities.removeAll();
      layer.entityMap = [];
      if (layer.prims) {
        try { scene.primitives.remove(layer.prims); } catch (err) { /* gone */ }
        layer.prims = null;
      }
      var plan = planDraw(layer.features);
      layer.mode = plan.mode;
      layer.readOnly = plan.readOnly;
      layer.sentence = plan.sentence;
      var points = 0;
      layer.features.forEach(function (f) { if (isPoint(f)) points++; });
      var labelled = points <= MAX_LABELS;
      if (plan.mode === 'entities') {
        layer.features.forEach(function (f, fi) {
          drawGeometry(layer, fi, f.geometry, featureColor(layer, fi), labelled);
        });
      } else {
        var drawn = 0;
        layer.points = [];
        layer.features.forEach(function (f, fi) {
          if (isPoint(f)) {
            var c = f.geometry.coordinates;
            if (isFinite(c[0]) && isFinite(c[1])) layer.points.push([c[0], c[1], fi]);
          } else if (f.geometry && drawn < MAX_ENTITIES) {
            drawn++;
            drawGeometry(layer, fi, f.geometry, featureColor(layer, fi), false);
          }
        });
        layer.prims = scene.primitives.add(new C.PointPrimitiveCollection());
        layer.prims.sdaReadOnly = true;
        layer.prims.show = layer.visible;
        drawClusters(layer);
      }
      render();
    }

    function cameraHeight() {
      var g = camera.positionCartographic;
      return g && isFinite(g.height) ? g.height : 2e7;
    }

    function drawClusters(layer) {
      if (!layer.prims || !layer.points) return;
      var cell = cellDegForHeight(cameraHeight());
      var clusters = clusterPoints(layer.points, cell);
      layer.prims.removeAll();
      layer.clusterCount = clusters.length;
      var base = color(layer.color);
      clusters.forEach(function (cl) {
        var size = cl.count > 1 ? Math.min(26, 7 + 3 * Math.log(cl.count) / Math.LN2) : 7;
        layer.prims.add({ position: C.Cartesian3.fromDegrees(cl.lon, cl.lat, 0), pixelSize: size,
          color: base, outlineColor: C.Color.BLACK, outlineWidth: 1,
          disableDepthTestDistance: Number.POSITIVE_INFINITY,
          id: { sdaPick: function () { pickCluster(layer, cl); } } });
      });
      render();
    }

    function pickCluster(layer, cl) {
      if (typeof ctx.showInfoCard !== 'function') return;
      if (cl.count === 1) {
        var f = layer.features[cl.index];
        ctx.showInfoCard({ name: featureName(f.properties, layer.name + ' #' + (cl.index + 1)),
          type: 'Imported point (read-only layer)', rows: cardRows(layer.name, f.properties) });
        return;
      }
      ctx.showInfoCard({ name: cl.count.toLocaleString('en-US') + ' points', type: 'Imported points (cluster)',
        rows: [['LAYER', layer.name], ['POINTS', String(cl.count)],
          ['CENTRE', cl.lat.toFixed(4) + ', ' + cl.lon.toFixed(4)],
          ['NOTE', 'Zoom in to split the cluster; the table lists every row.']] });
    }

    function setVisible(layer, on) {
      layer.visible = on;
      if (layer.ds) layer.ds.show = on;
      if (layer.prims) layer.prims.show = on;
      render();
    }

    function zoomTo(layer) {
      var b = layer.bounds;
      if (!b || typeof camera.flyTo !== 'function') return;
      var padW = Math.max(0.005, (b[2] - b[0]) * 0.15);
      var padH = Math.max(0.005, (b[3] - b[1]) * 0.15);
      var w = Math.max(-180, b[0] - padW);
      var s = Math.max(-89.9, b[1] - padH);
      var e = Math.min(180, b[2] + padW);
      var n = Math.min(89.9, b[3] + padH);
      try {
        camera.flyTo({ destination: C.Rectangle.fromDegrees(w, s, e, n), duration: 1.5 });
      } catch (err) { /* a camera mid-flight keeps going */ }
    }

    function finishVectorLayer(layer, res) {
      layer.features = res.features;
      layer.columns = res.columns && res.columns.length ? res.columns : columnsOf(res.features);
      drawFeatures(layer);
      layer.bounds = featureBounds(layer.features);
      var placed = 0;
      layer.features.forEach(function (f) { if (f.geometry) placed++; });
      layer.ungeocoded = layer.address ? layer.features.length - placed : 0;
      layer.countText = layer.features.length.toLocaleString('en-US');
      var parts = [layer.name + ': ' + layer.features.length.toLocaleString('en-US') + ' features (' +
        KIND_NAMES[layer.kind] + ')'];
      if (res.skipped) parts.push(res.skipped + ' rows or placemarks without a usable location were skipped');
      if (res.note) parts.push(res.note);
      if (layer.sentence) parts.push(layer.sentence);
      if (layer.ungeocoded) parts.push('press GEOCODE to place the addresses');
      setStatus(parts.join('. ') + '.');
      intel('Imported ' + layer.name + ' (' + layer.features.length + ' features)');
      renderList();
      if (layer.bounds) zoomTo(layer);
      openTable(layer.id);
      return summary(layer);
    }

    function summary(layer) {
      return { id: layer.id, name: layer.name, kind: layer.kind, features: layer.features ? layer.features.length : 0,
        mode: layer.mode, readOnly: layer.readOnly, sentence: layer.sentence, columns: layer.columns.slice(),
        address: layer.address || null, ungeocoded: layer.ungeocoded || 0, bounds: layer.bounds || null,
        epsg: layer.epsg || null, status: m.status };
    }

    // -------- readers per kind

    // KML with a NetworkLink, a time element or a PhotoOverlay plays through
    // Map tools' Cesium.KmlDataSource layer with the page clock; plain KML
    // stays here as a data table. Null when it is plain or Map tools is absent.
    function liveKml(name, text, source) {
      var mt = global.SDAMapTools;
      if (!mt || typeof mt.kmlNeedsDataSource !== 'function' || typeof mt.loadKml !== 'function') return null;
      if (typeof mt.instance === 'function' && !mt.instance()) return null;
      var live = mt.kmlNeedsDataSource(text);
      if (!live.needs) return null;
      setStatus(name + ' has ' + live.reasons.join(', ') + ': it opens in Map tools as a live KML layer on the time bar.');
      return Promise.resolve(mt.loadKml(source, name)).then(function (res) {
        if (!res) return { error: name + ' could not be opened as a live KML layer.', handedTo: 'maptools' };
        setStatus(name + ' went to Map tools as a live KML layer (' + live.reasons.join(', ') + ').');
        return { handedTo: 'maptools', live: live.reasons, layer: res, status: m.status };
      });
    }

    function readVector(name, kind, bytes) {
      var res;
      if (kind === 'kml') {
        var kmlText = decodeText(bytes);
        var handed = liveKml(name, kmlText, kmlText);
        if (handed) return handed;
      }
      if (kind === 'geojson') res = geojsonToFeatures(decodeText(bytes));
      else if (kind === 'kml') res = kmlToFeatures(decodeText(bytes));
      else res = delimitedToFeatures(decodeText(bytes), kind === 'tsv' ? '\t' : null);
      var layer = newLayer(name, kind, { address: res.address || null });
      return finishVectorLayer(layer, res);
    }

    function readKmz(name, bytes) {
      return loadScript('jszip.min.js', 'JSZip').then(function (JSZip) {
        return JSZip.loadAsync(arrayBufferOf(bytes));
      }).then(function (zip) {
        var names = Object.keys(zip.files).filter(function (n) { return /\.kml$/i.test(n); });
        if (!names.length) throw new Error('it holds no .kml file.');
        var pick = names.filter(function (n) { return /(^|\/)doc\.kml$/i.test(n); })[0] || names[0];
        return zip.file(pick).async('string');
      }).then(function (text) {
        var BlobCtor = global.Blob;
        var handed = typeof BlobCtor === 'function' ?
          liveKml(name, text, new BlobCtor([arrayBufferOf(bytes)], { type: 'application/vnd.google-earth.kmz' })) : null;
        if (handed) return handed;
        var res = kmlToFeatures(text);
        return finishVectorLayer(newLayer(name, 'kmz'), res);
      });
    }

    function readShp(name, bytes) {
      var b = toBytes(bytes);
      var bare = startsWith(b, [0x00, 0x00, 0x27, 0x0a]);
      return loadScript('shp.min.js', 'shp').then(function (shp) {
        if (bare) {
          var geoms = shp.parseShp(arrayBufferOf(b));
          return { type: 'FeatureCollection', features: (geoms || []).map(function (g) {
            return { type: 'Feature', properties: {}, geometry: g };
          }) };
        }
        return shp(arrayBufferOf(b));
      }).then(function (out) {
        var collections = Array.isArray(out) ? out : [out];
        var all = [];
        collections.forEach(function (fc) {
          (fc && fc.features || []).forEach(function (f) {
            if (f && f.geometry) {
              var props = flatProps(f.properties || {});
              if (collections.length > 1 && fc.fileName) props.layer = fc.fileName;
              all.push({ geometry: f.geometry, properties: props });
            }
          });
        });
        var res = { features: all, columns: columnsOf(all), skipped: 0,
          note: bare ? 'A bare .shp has no attribute table; zip it with its .dbf, .shx and .prj for columns' : '' };
        return finishVectorLayer(newLayer(name, 'shp'), res);
      });
    }

    function readGeotiff(name, bytes) {
      return loadScript('geotiff.min.js', 'GeoTIFF').then(function (GeoTIFF) {
        return GeoTIFF.fromArrayBuffer(arrayBufferOf(bytes));
      }).then(function (tiff) {
        return tiff.getImage();
      }).then(function (image) {
        var keys = typeof image.getGeoKeys === 'function' ? image.getGeoKeys() : {};
        var proj = geotiffProjection(keys);
        if (!proj.drape) throw new Error(proj.sentence);
        var w = image.getWidth();
        var h = image.getHeight();
        var scale = Math.min(1, MAX_RASTER_PX / Math.max(w, h));
        var ow = Math.max(1, Math.round(w * scale));
        var oh = Math.max(1, Math.round(h * scale));
        var bbox = image.getBoundingBox();
        var spp = image.getSamplesPerPixel ? image.getSamplesPerPixel() : 1;
        var nodata = typeof image.getGDALNoData === 'function' ? image.getGDALNoData() : null;
        return image.readRasters({ width: ow, height: oh, interleave: false }).then(function (bands) {
          return drapeRaster(name, { bands: bands, w: ow, h: oh, srcW: w, srcH: h, bbox: bbox,
            epsg: proj.epsg, spp: spp, nodata: nodata, bits: image.getBitsPerSample ? image.getBitsPerSample(0) : 8 });
        });
      });
    }

    function drapeRaster(name, r) {
      var west = r.bbox[0];
      var south = r.bbox[1];
      var east = r.bbox[2];
      var north = r.bbox[3];
      if (r.epsg === 3857) {
        west = mercToLon(west); east = mercToLon(east); south = mercToLat(south); north = mercToLat(north);
      }
      if (!(isFinite(west) && isFinite(south) && isFinite(east) && isFinite(north) && east > west && north > south)) {
        throw new Error('its bounds could not be read.');
      }
      var canvas = doc.createElement('canvas');
      canvas.width = r.w;
      canvas.height = r.h;
      var g = canvas.getContext && canvas.getContext('2d');
      if (!g) throw new Error('this browser cannot draw it (no canvas).');
      var img = g.createImageData(r.w, r.h);
      var px = img.data;
      var rgb = r.spp >= 3 && r.bits <= 8;
      var band = r.bands[0];
      var lo = Infinity;
      var hi = -Infinity;
      var nd = r.nodata == null ? null : Number(r.nodata);
      if (!rgb) {
        for (var i = 0; i < band.length; i++) {
          var v = band[i];
          if (!isFinite(v) || (nd !== null && v === nd)) continue;
          if (v < lo) lo = v;
          if (v > hi) hi = v;
        }
      }
      var span = hi > lo ? hi - lo : 1;
      // Rows of a 3857 raster are evenly spaced in mercator metres; each output
      // row (evenly spaced in latitude) takes the source row at its latitude.
      var mN = r.epsg === 3857 ? latToMerc(north) : 0;
      var mS = r.epsg === 3857 ? latToMerc(south) : 0;
      for (var y = 0; y < r.h; y++) {
        var sy = y;
        if (r.epsg === 3857) {
          var lat = north - (y + 0.5) / r.h * (north - south);
          sy = Math.min(r.h - 1, Math.max(0, Math.floor((mN - latToMerc(lat)) / (mN - mS) * r.h)));
        }
        for (var x = 0; x < r.w; x++) {
          var si = sy * r.w + x;
          var o = (y * r.w + x) * 4;
          if (rgb) {
            px[o] = r.bands[0][si]; px[o + 1] = r.bands[1][si]; px[o + 2] = r.bands[2][si];
            px[o + 3] = r.spp >= 4 ? r.bands[3][si] : 255;
          } else {
            var val = band[si];
            if (!isFinite(val) || (nd !== null && val === nd)) { px[o + 3] = 0; continue; }
            var c = viridisRgb((val - lo) / span);
            px[o] = c[0]; px[o + 1] = c[1]; px[o + 2] = c[2]; px[o + 3] = 210;
          }
        }
      }
      g.putImageData(img, 0, 0);
      var layer = newLayer(name, 'geotiff', { epsg: r.epsg });
      layer.bounds = [west, south, east, north];
      var rows = [['LAYER', layer.name], ['PROJECTION', 'EPSG:' + r.epsg + (r.epsg === 3857 ? ' (web mercator)' : ' (longitude and latitude)')],
        ['SIZE', r.srcW + ' x ' + r.srcH + ' px' + (r.w !== r.srcW ? ', drawn at ' + r.w + ' x ' + r.h : '')],
        ['BOUNDS', south.toFixed(4) + ' to ' + north.toFixed(4) + ' N, ' + west.toFixed(4) + ' to ' + east.toFixed(4) + ' E']];
      if (!rgb && isFinite(lo)) rows.push(['VALUES', fmtNum(lo) + ' to ' + fmtNum(hi) + ' (viridis, low dark, high yellow)']);
      if (rgb) rows.push(['BANDS', 'RGB' + (r.spp >= 4 ? 'A' : '')]);
      var e = layer.ds.entities.add({
        name: layer.name,
        rectangle: { coordinates: C.Rectangle.fromDegrees(west, south, east, north),
          material: new C.ImageMaterialProperty({ image: canvas, transparent: true }) },
        properties: { type: 'Imported GeoTIFF', detail_rows: rows, sda_import: layer.id }
      });
      e.sdaBackground = true;
      layer.legend = rgb ? null : [0, 0.5, 1].map(function (t) { return [viridis(t), fmtNum(lo + t * (hi - lo))]; });
      layer.countText = r.srcW + 'x' + r.srcH;
      setStatus(layer.name + ': GeoTIFF draped (EPSG:' + r.epsg + ', ' + r.srcW + ' x ' + r.srcH + ' px).');
      intel('Imported GeoTIFF ' + layer.name);
      renderList();
      zoomTo(layer);
      render();
      return summary(layer);
    }

    function readGlb(name, bytes) {
      var blobUrl = null;
      try {
        if (typeof global.Blob === 'function' && global.URL && typeof global.URL.createObjectURL === 'function') {
          blobUrl = global.URL.createObjectURL(new global.Blob([toBytes(bytes)], { type: 'model/gltf-binary' }));
        }
      } catch (err) { blobUrl = null; }
      if (!blobUrl) throw new Error('this browser cannot hold it (no Blob URLs).');
      m.pendingGlb = { name: name, uri: blobUrl, bytes: toBytes(bytes).length };
      setStatus('Click the globe where ' + name + ' goes. Scale and heading below apply to it.');
      renderList();
      return Promise.resolve({ id: null, name: name, kind: 'glb', pending: true, status: m.status });
    }

    function modelOrientation(lon, lat, headingDeg) {
      var pos = C.Cartesian3.fromDegrees(lon, lat, 0);
      var hpr = new C.HeadingPitchRoll(headingDeg * Math.PI / 180, 0, 0);
      return C.Transforms.headingPitchRollQuaternion(pos, hpr);
    }

    function readScale() {
      var v = Number(ui.scale && ui.scale.value);
      return isFinite(v) && v > 0 ? Math.min(v, 10000) : 1;
    }
    function readHeading() {
      var v = Number(ui.heading && ui.heading.value);
      return isFinite(v) ? ((v % 360) + 360) % 360 : 0;
    }

    function placeGlb(lon, lat) {
      var p = m.pendingGlb;
      if (!p) return null;
      m.pendingGlb = null;
      var layer = newLayer(p.name, 'glb', { lon: lon, lat: lat, uri: p.uri });
      var scale = readScale();
      var heading = readHeading();
      layer.model = layer.ds.entities.add({
        name: layer.name,
        position: C.Cartesian3.fromDegrees(lon, lat, 0),
        orientation: modelOrientation(lon, lat, heading),
        model: { uri: p.uri, scale: scale, minimumPixelSize: 48,
          heightReference: (C.HeightReference || {}).CLAMP_TO_GROUND },
        properties: { type: 'Imported 3D model', detail_rows: modelRows(layer, scale, heading, p.bytes),
          sda_import: layer.id }
      });
      layer.bytes = p.bytes;
      layer.bounds = [lon - 0.002, lat - 0.002, lon + 0.002, lat + 0.002];
      layer.countText = 'GLB';
      setStatus(layer.name + ' placed at ' + lat.toFixed(5) + ', ' + lon.toFixed(5) + '.');
      intel('Placed model ' + layer.name);
      renderList();
      render();
      return summary(layer);
    }

    function modelRows(layer, scale, heading, bytes) {
      return [['LAYER', layer.name], ['POSITION', layer.lat.toFixed(5) + ', ' + layer.lon.toFixed(5)],
        ['SCALE', String(scale)], ['HEADING', Math.round(heading) + ' degrees'],
        ['SIZE', Math.round(bytes / 1024) + ' KB']];
    }

    function updateModels() {
      var scale = readScale();
      var heading = readHeading();
      m.layers.forEach(function (l) {
        if (l.kind !== 'glb' || !l.model) return;
        l.model.model.scale = scale;
        l.model.orientation = modelOrientation(l.lon, l.lat, heading);
        l.model.properties = { type: 'Imported 3D model', detail_rows: modelRows(l, scale, heading, l.bytes),
          sda_import: l.id };
      });
      render();
    }

    // -------- import entry points

    function fail(name, err) {
      var text = err && err.message ? err.message : String(err || 'unknown error');
      var sentence = /^This GeoTIFF/.test(text) ? text : name + ' could not be read: ' + text;
      if (!/[.!?]$/.test(sentence)) sentence += '.';
      setStatus(sentence);
      return { error: sentence };
    }

    function importBytes(name, bytes) {
      var b = toBytes(bytes);
      var label = String(name || 'file');
      if (b.length > MAX_FILE_BYTES) return Promise.resolve(fail(label, new Error('it is over 250 MB, more than the browser can hold.')));
      var kind = sniff(label, b);
      if (!kind && extOf(label) === 'gpx' && global.SDAMapTools && typeof global.SDAMapTools.importText === 'function') {
        try {
          global.SDAMapTools.importText(decodeText(b), label);
          setStatus(label + ' went to Map tools (GPX tracks and waypoints become drawings).');
          return Promise.resolve({ handedTo: 'maptools', status: m.status });
        } catch (err) { return Promise.resolve(fail(label, err)); }
      }
      if (!kind) {
        setStatus(label + ' ' + UNKNOWN);
        return Promise.resolve({ error: m.status });
      }
      setStatus('Reading ' + label + ' (' + KIND_NAMES[kind] + ')...');
      var work;
      try {
        if (kind === 'kmz') work = readKmz(label, b);
        else if (kind === 'shp') work = readShp(label, b);
        else if (kind === 'geotiff') work = readGeotiff(label, b);
        else if (kind === 'glb') work = readGlb(label, b);
        else work = Promise.resolve(readVector(label, kind, b));
      } catch (err) {
        return Promise.resolve(fail(label, err));
      }
      return work.then(null, function (err) { return fail(label, err); });
    }

    function readFile(file) {
      if (file && typeof file.arrayBuffer === 'function') return file.arrayBuffer();
      return new Promise(function (resolve, reject) {
        var r = new global.FileReader();
        r.onload = function () { resolve(r.result); };
        r.onerror = function () { reject(r.error || new Error('the browser could not read it')); };
        r.readAsArrayBuffer(file);
      });
    }

    function importFiles(files) {
      var chain = Promise.resolve([]);
      (files || []).forEach(function (file) {
        chain = chain.then(function (acc) {
          if (file.size > MAX_FILE_BYTES) { acc.push(fail(file.name, new Error('it is over 250 MB, more than the browser can hold.'))); return acc; }
          return readFile(file).then(function (buf) { return importBytes(file.name, buf); },
            function (err) { return fail(file.name, err); }).then(function (r) { acc.push(r); return acc; });
        });
      });
      return chain;
    }

    function importUrl(url) {
      var raw = String(url || '').trim();
      if (!/^https?:\/\//i.test(raw)) {
        setStatus('Paste a link starting with https://.');
        return Promise.resolve({ error: m.status });
      }
      var target = sheetsCsvUrl(raw);
      var name = target !== raw ? 'Google Sheet.csv' : decodeURIComponent(raw.split(/[?#]/)[0].split('/').pop() || 'link');
      setStatus('Fetching ' + name + '...');
      var fetchFn = global.fetch;
      if (typeof fetchFn !== 'function') return Promise.resolve(fail(name, new Error('this browser cannot fetch')));
      return fetchFn(target).then(function (resp) {
        if (!resp.ok) throw new Error('the server answered ' + resp.status + (target !== raw ? ' (is the Sheet shared publicly?)' : ''));
        return resp.arrayBuffer ? resp.arrayBuffer() : resp.text();
      }).then(function (buf) {
        if (!/\.[a-z0-9]{2,7}$/i.test(name)) {
          var kind = sniff('', buf);
          if (kind) name += '.' + (kind === 'geotiff' ? 'tif' : kind === 'shp' ? 'zip' : kind);
        }
        return importBytes(name, buf);
      }, function (err) {
        return fail(name, new Error(err && /answered/.test(err.message) ? err.message :
          'the page was not allowed to read that link (the server does not share it with other sites, or it is not public); download the file and open it instead'));
      });
    }

    function removeLayer(id) {
      var layer = layerById(id);
      if (!layer) return false;
      try { viewer.dataSources.remove(layer.ds); } catch (err) { /* gone */ }
      if (layer.prims) { try { scene.primitives.remove(layer.prims); } catch (err) { /* gone */ } }
      if (layer.uri && global.URL && typeof global.URL.revokeObjectURL === 'function') {
        try { global.URL.revokeObjectURL(layer.uri); } catch (err) { /* gone */ }
      }
      m.layers.splice(m.layers.indexOf(layer), 1);
      if (m.open === id) closeTable();
      renderList();
      render();
      return true;
    }

    // -------- geocoding

    function geocode(id) {
      var layer = layerById(id);
      if (!layer || !layer.address || layer.geocoding) return Promise.resolve(null);
      if (ctx.isStatic) {
        setStatus('Geocoding addresses needs the live server (it asks Nominatim from there).');
        return Promise.resolve({ error: m.status });
      }
      var todo = [];
      layer.features.forEach(function (f, fi) {
        if (!f.geometry && todo.length < MAX_GEOCODE) todo.push(fi);
      });
      if (!todo.length) return Promise.resolve(summary(layer));
      layer.geocoding = true;
      renderList();
      var done = 0;
      var placed = 0;
      var misses = 0;
      var lastError = '';
      var chunks = [];
      for (var i = 0; i < todo.length; i += GEOCODE_CHUNK) chunks.push(todo.slice(i, i + GEOCODE_CHUNK));
      var chain = Promise.resolve();
      chunks.forEach(function (chunk) {
        chain = chain.then(function () {
          if (m.destroyed || lastError) return null;
          setStatus('Geocoding ' + layer.name + ': ' + done + ' of ' + todo.length + ' (Nominatim, one a second)...');
          var addresses = chunk.map(function (fi) { return String(layer.features[fi].properties[layer.address] || ''); });
          return global.fetch(base + '/api/geocode/batch', {
            method: 'POST', headers: { 'Content-Type': 'application/json' },
            body: JSON.stringify({ addresses: addresses })
          }).then(function (resp) {
            return resp.json().catch(function () { return null; }).then(function (body) {
              if (!resp.ok || !Array.isArray(body)) {
                lastError = body && typeof body.detail === 'string' ? body.detail : 'The geocoder answered ' + resp.status + '.';
                return;
              }
              body.forEach(function (item, k) {
                var fi = chunk[k];
                var f = layer.features[fi];
                if (item && isFinite(item.lat) && isFinite(item.lon)) {
                  f.geometry = { type: 'Point', coordinates: [Number(item.lon), Number(item.lat)] };
                  f.properties['geocoded match'] = String(item.match || '');
                  placed++;
                } else {
                  f.properties['geocode error'] = String(item && item.error || 'No answer.');
                  misses++;
                  if (item && /busy|did not answer/.test(String(item.error))) lastError = String(item.error);
                }
              });
              done += chunk.length;
            });
          }, function () { lastError = 'The geocoding request failed (is the server running?).'; });
        });
      });
      return chain.then(function () {
        layer.geocoding = false;
        if (layer.columns.indexOf('geocoded match') < 0) layer.columns.push('geocoded match');
        if (misses && layer.columns.indexOf('geocode error') < 0) layer.columns.push('geocode error');
        drawFeatures(layer);
        layer.bounds = featureBounds(layer.features);
        layer.ungeocoded = layer.features.filter(function (f) { return !f.geometry; }).length;
        setStatus(layer.name + ': ' + placed + ' addresses placed, ' + misses + ' not found' +
          (lastError ? '. ' + lastError.replace(/\.$/, '') : '') + '. Geocoding: Nominatim, (c) OpenStreetMap contributors.');
        renderList();
        if (m.open === layer.id) renderTable();
        if (layer.bounds) zoomTo(layer);
        return summary(layer);
      });
    }

    // -------- the data table

    function closeTable() {
      m.open = null;
      if (ui.dock) ui.dock.style.display = 'none';
    }

    function buildDock() {
      if (ui.dock || !doc.body) return;
      var d = el('div', 'importer-table');
      d.id = 'sda-import-table';
      var st = d.style;
      st.position = 'fixed'; st.left = '300px'; st.right = '300px'; st.bottom = '34px';
      st.maxHeight = '42vh'; st.zIndex = '40'; st.display = 'none'; st.flexDirection = 'column';
      st.background = 'rgba(0,0,0,0.86)'; st.border = '1px solid rgba(138,180,248,0.3)';
      st.borderRadius = '4px'; st.padding = '6px 8px'; st.fontSize = '10px';
      st.color = 'var(--hud-color, #8ab4f8)'; st.backdropFilter = 'blur(8px)';
      var bar = el('div', 'importer-table-bar');
      bar.style.display = 'flex'; bar.style.flexWrap = 'wrap'; bar.style.alignItems = 'center';
      bar.style.gap = '6px'; bar.style.marginBottom = '4px';
      ui.tTitle = el('span', 'importer-table-title');
      ui.tTitle.style.fontWeight = '600'; ui.tTitle.style.letterSpacing = '1px';
      bar.appendChild(ui.tTitle);
      ui.tFilter = el('input');
      ui.tFilter.type = 'search';
      ui.tFilter.placeholder = 'Filter rows';
      ui.tFilter.style.width = '120px';
      ui.tFilter.addEventListener('input', function () { setFilter(ui.tFilter.value); });
      bar.appendChild(ui.tFilter);
      ui.tColorBy = el('select');
      ui.tColorBy.title = 'Colour every feature by this column';
      bar.appendChild(el('span', null, 'Colour by'));
      bar.appendChild(ui.tColorBy);
      ui.tColorByBtn = smallButton('APPLY', 'Viridis for numbers, ten colours for categories', function () {
        colorByColumn(ui.tColorBy.value);
      });
      bar.appendChild(ui.tColorByBtn);
      ui.tPick = el('input');
      ui.tPick.type = 'color';
      ui.tPick.value = '#e15759';
      ui.tPick.title = 'Colour for the selected rows';
      bar.appendChild(ui.tPick);
      ui.tColorSel = smallButton('COLOUR SELECTED', 'Give the ticked rows this colour', function () {
        colorSelected(ui.tPick.value);
      });
      bar.appendChild(ui.tColorSel);
      ui.tReset = smallButton('RESET', 'Back to the layer colour', function () { resetColors(); });
      bar.appendChild(ui.tReset);
      bar.appendChild(smallButton('CLOSE', 'Close the table', function () { closeTable(); }));
      d.appendChild(bar);
      ui.tNote = el('div', 'importer-table-note');
      ui.tNote.style.opacity = '0.8'; ui.tNote.style.marginBottom = '3px';
      d.appendChild(ui.tNote);
      ui.tLegend = el('div', 'importer-legend');
      ui.tLegend.style.display = 'flex'; ui.tLegend.style.flexWrap = 'wrap'; ui.tLegend.style.gap = '8px';
      ui.tLegend.style.marginBottom = '3px';
      d.appendChild(ui.tLegend);
      var scroll = el('div', 'importer-table-scroll');
      scroll.style.overflow = 'auto'; scroll.style.flex = '1'; scroll.style.minHeight = '0';
      ui.tTable = el('table');
      ui.tTable.style.borderCollapse = 'collapse';
      ui.tTable.style.width = '100%';
      scroll.appendChild(ui.tTable);
      d.appendChild(scroll);
      doc.body.appendChild(d);
      ui.dock = d;
      cleanup.push(function () { if (d.parentNode) d.parentNode.removeChild(d); });
    }

    function openTable(id) {
      var layer = layerById(id);
      if (!layer || !layer.features) return false;
      buildDock();
      if (m.open !== id) { m.filter = ''; m.sort = null; if (ui.tFilter) ui.tFilter.value = ''; }
      m.open = id;
      if (ui.dock) ui.dock.style.display = 'flex';
      if (ui.tColorBy) {
        ui.tColorBy.replaceChildren();
        layer.columns.forEach(function (c) {
          var o = el('option', null, c);
          o.value = c;
          ui.tColorBy.appendChild(o);
        });
      }
      renderTable();
      return true;
    }

    function visibleRows(layer) {
      var rows = filterRows(layer.features, m.filter);
      if (m.sort && layer.columns.indexOf(m.sort.column) >= 0) rows = sortRows(rows, layer.features, m.sort.column, m.sort.dir);
      return rows;
    }

    function renderTable() {
      var layer = layerById(m.open);
      if (!layer || !ui.tTable) return;
      var rows = visibleRows(layer);
      layer.shown = rows;
      ui.tTitle.textContent = layer.name.toUpperCase() + '  ' + rows.length.toLocaleString('en-US') + ' of ' +
        layer.features.length.toLocaleString('en-US') + ' rows';
      var notes = [];
      if (layer.readOnly) notes.push('Read-only: ' + layer.sentence);
      if (rows.length > MAX_TABLE_ROWS) notes.push('Showing the first ' + MAX_TABLE_ROWS + '; filter or sort to see others.');
      notes.push('Click a row to fly to it; tick rows to colour them.');
      ui.tNote.textContent = notes.join(' ');
      [ui.tColorBy, ui.tColorByBtn, ui.tPick, ui.tColorSel, ui.tReset].forEach(function (x) {
        if (x) x.disabled = !!layer.readOnly;
      });
      ui.tLegend.replaceChildren();
      (layer.legend || []).forEach(function (pair) {
        var item = el('span');
        var sw = el('span');
        sw.style.display = 'inline-block'; sw.style.width = '10px'; sw.style.height = '10px';
        sw.style.background = pair[0]; sw.style.marginRight = '3px';
        item.appendChild(sw);
        item.appendChild(doc.createTextNode(pair[1]));
        ui.tLegend.appendChild(item);
      });
      if (layer.colorColumn) ui.tLegend.insertBefore(el('span', null, layer.colorColumn + ':'), ui.tLegend.children[0] || null);
      ui.tTable.replaceChildren();
      var head = el('tr');
      var allBox = el('input');
      allBox.type = 'checkbox';
      allBox.title = 'Tick every row the filter shows';
      allBox.checked = rows.length > 0 && rows.every(function (i) { return layer.selected[i]; });
      allBox.addEventListener('change', function () {
        if (allBox.checked) selectRows(rows); else selectRows([]);
      });
      var th0 = el('th');
      th0.appendChild(allBox);
      head.appendChild(th0);
      layer.columns.forEach(function (c) {
        var arrow = m.sort && m.sort.column === c ? (m.sort.dir === 'asc' ? ' ^' : ' v') : '';
        var th = el('th', null, c + arrow);
        th.title = 'Sort by ' + c;
        th.style.cursor = 'pointer'; th.style.textAlign = 'left'; th.style.padding = '2px 6px';
        th.style.borderBottom = '1px solid rgba(138,180,248,0.3)'; th.style.whiteSpace = 'nowrap';
        th.style.position = 'sticky'; th.style.top = '0'; th.style.background = 'rgba(0,0,0,0.95)';
        th.addEventListener('click', function () { sortBy(c); });
        head.appendChild(th);
      });
      ui.tTable.appendChild(head);
      rows.slice(0, MAX_TABLE_ROWS).forEach(function (fi) {
        var f = layer.features[fi];
        var tr = el('tr');
        tr.style.cursor = 'pointer';
        var box = el('input');
        box.type = 'checkbox';
        box.checked = !!layer.selected[fi];
        box.addEventListener('click', function (ev) { if (ev && ev.stopPropagation) ev.stopPropagation(); });
        box.addEventListener('change', function () {
          if (box.checked) layer.selected[fi] = true; else delete layer.selected[fi];
        });
        var td0 = el('td');
        var sw = el('span');
        sw.style.display = 'inline-block'; sw.style.width = '7px'; sw.style.height = '7px';
        sw.style.marginLeft = '3px'; sw.style.background = featureColor(layer, fi);
        td0.appendChild(box);
        td0.appendChild(sw);
        tr.appendChild(td0);
        layer.columns.forEach(function (c) {
          var v = f.properties[c];
          var td = el('td', null, v == null ? '' : String(v).slice(0, 120));
          td.style.padding = '1px 6px'; td.style.whiteSpace = 'nowrap';
          td.style.borderBottom = '1px solid rgba(138,180,248,0.07)';
          tr.appendChild(td);
        });
        if (!f.geometry) tr.style.opacity = '0.55';
        tr.addEventListener('click', function () { flyToFeature(layer, fi); });
        ui.tTable.appendChild(tr);
      });
    }

    function flyToFeature(layer, fi) {
      var f = layer.features[fi];
      var b = f && featureBounds([f]);
      if (!b) { setStatus('Row ' + (fi + 1) + ' has no location yet.'); return; }
      var pad = 0.01;
      try {
        camera.flyTo({ destination: C.Rectangle.fromDegrees(b[0] - pad, b[1] - pad, b[2] + pad, b[3] + pad), duration: 1.2 });
      } catch (err) { /* keep the view */ }
      if (typeof ctx.showInfoCard === 'function') {
        ctx.showInfoCard({ name: featureName(f.properties, layer.name + ' #' + (fi + 1)), type: 'Imported feature',
          rows: cardRows(layer.name, f.properties) });
      }
    }

    function setFilter(text) {
      m.filter = String(text || '');
      renderTable();
      var layer = layerById(m.open);
      return layer && layer.shown ? layer.shown.length : 0;
    }

    function sortBy(column) {
      if (m.sort && m.sort.column === column) m.sort = { column: column, dir: m.sort.dir === 'asc' ? 'desc' : 'asc' };
      else m.sort = { column: column, dir: 'asc' };
      renderTable();
      var layer = layerById(m.open);
      return layer && layer.shown ? layer.shown.slice() : [];
    }

    function selectRows(indices) {
      var layer = layerById(m.open);
      if (!layer) return 0;
      layer.selected = {};
      (indices || []).forEach(function (i) { if (layer.features[i]) layer.selected[i] = true; });
      renderTable();
      return Object.keys(layer.selected).length;
    }

    function recolor(layer) {
      layer.features.forEach(function (f, fi) {
        var css = featureColor(layer, fi);
        (layer.entityMap[fi] || []).forEach(function (e) {
          if (e.point) e.point.color = color(css);
          if (e.polyline) e.polyline.material = color(css);
          if (e.polygon) e.polygon.material = color(css, 0.4);
        });
      });
      render();
    }

    function colorSelected(css) {
      var layer = layerById(m.open);
      if (!layer) return false;
      if (layer.readOnly) { setStatus('This layer is read-only (over 20,000 features), so it keeps one colour.'); return false; }
      var keys = Object.keys(layer.selected);
      if (!keys.length) { setStatus('Tick some rows first.'); return false; }
      if (!layer.colors) layer.colors = layer.features.map(function (f, fi) { return featureColor(layer, fi); });
      keys.forEach(function (k) { layer.colors[Number(k)] = css; });
      recolor(layer);
      renderTable();
      setStatus(keys.length + ' rows of ' + layer.name + ' coloured ' + css + '.');
      return true;
    }

    function colorByColumn(column) {
      var layer = layerById(m.open);
      if (!layer) return null;
      if (layer.readOnly) { setStatus('This layer is read-only (over 20,000 features), so it keeps one colour.'); return null; }
      if (layer.columns.indexOf(column) < 0) return null;
      var res = colorBy(layer.features, column);
      layer.colors = res.colors;
      layer.legend = res.legend;
      layer.colorColumn = column;
      recolor(layer);
      renderTable();
      setStatus(layer.name + ' coloured by ' + column + (res.kind === 'numeric' ? ' (viridis, ' + fmtNum(res.min) +
        ' to ' + fmtNum(res.max) + ').' : ' (' + res.legend.length + ' colours).'));
      return { kind: res.kind, legend: res.legend };
    }

    function resetColors() {
      var layer = layerById(m.open);
      if (!layer || layer.readOnly) return false;
      layer.colors = null;
      layer.legend = null;
      layer.colorColumn = null;
      recolor(layer);
      renderTable();
      return true;
    }

    // -------- events

    var T = C.ScreenSpaceEventType;
    var handler = C.ScreenSpaceEventHandler && T ? new C.ScreenSpaceEventHandler(scene.canvas) : null;
    if (handler) {
      cleanup.push(function () { try { handler.destroy(); } catch (err) { /* gone */ } });
      handler.setInputAction(function (ev) {
        if (!m.pendingGlb) return;
        var p = pickLatLon(ev && ev.position);
        if (!p) { setStatus('That click missed the globe; click the ground where the model goes.'); return; }
        placeGlb(p[0], p[1]);
      }, T.LEFT_CLICK);
    }

    function pickLatLon(pos) {
      if (!pos || onGoogle()) return null;
      var hit = null;
      if (scene.globe && scene.globe.show !== false && typeof scene.globe.pick === 'function' &&
          typeof camera.getPickRay === 'function') {
        try { hit = scene.globe.pick(camera.getPickRay(pos), scene); } catch (err) { hit = null; }
      }
      if (!hit && scene.pickPositionSupported && typeof scene.pickPosition === 'function') {
        try { hit = scene.pickPosition(pos); } catch (err) { hit = null; }
      }
      if (!hit && typeof camera.pickEllipsoid === 'function') {
        try { hit = camera.pickEllipsoid(pos); } catch (err) { hit = null; }
      }
      if (!hit) return null;
      var g = C.Cartographic.fromCartesian(hit);
      return g ? [g.longitude * 180 / Math.PI, g.latitude * 180 / Math.PI] : null;
    }

    if (camera.moveEnd && typeof camera.moveEnd.addEventListener === 'function') {
      var off = camera.moveEnd.addEventListener(function () {
        m.layers.forEach(function (l) { if (l.prims) drawClusters(l); });
      });
      cleanup.push(function () { if (typeof off === 'function') off(); });
    }

    function hasFiles(ev) {
      var dt = ev && ev.dataTransfer;
      if (!dt) return false;
      var types = dt.types ? Array.prototype.slice.call(dt.types) : [];
      return types.indexOf('Files') >= 0 || (dt.files && dt.files.length > 0);
    }
    function onDragOver(ev) {
      if (!hasFiles(ev)) return;
      ev.preventDefault();
      if (ev.dataTransfer) ev.dataTransfer.dropEffect = 'copy';
    }
    function onDrop(ev) {
      if (!hasFiles(ev)) return;
      var target = ev.target;
      if (target && (target.tagName === 'INPUT' || target.tagName === 'TEXTAREA')) return;
      ev.preventDefault();
      importFiles(Array.prototype.slice.call(ev.dataTransfer.files || []));
    }
    if (doc && typeof doc.addEventListener === 'function') {
      doc.addEventListener('dragover', onDragOver);
      doc.addEventListener('drop', onDrop);
      cleanup.push(function () {
        doc.removeEventListener('dragover', onDragOver);
        doc.removeEventListener('drop', onDrop);
      });
    }

    buildPanel();

    // Files stay on the person's disk, and what was opened from them does not survive a reload.
    if (global.SDARecover && global.SDARecover.unsaved) {
      global.SDARecover.unsaved('importer', function () {
        var n = m.layers.length;
        return n ? { what: n === 1 ? 'the file opened in Import' : n + ' files opened in Import' } : null;
      });
    }

    function destroy() {
      m.destroyed = true;
      m.layers.slice().forEach(function (l) { removeLayer(l.id); });
      cleanup.forEach(function (fn) { try { fn(); } catch (err) { /* gone */ } });
      if (ui.root && ui.root.parentNode) ui.root.parentNode.removeChild(ui.root);
    }

    return {
      m: m, ui: ui, importBytes: importBytes, importFiles: importFiles, importUrl: importUrl,
      removeLayer: removeLayer, geocode: geocode, openTable: openTable, closeTable: closeTable,
      setFilter: setFilter, sortBy: sortBy, selectRows: selectRows, colorSelected: colorSelected,
      colorByColumn: colorByColumn, resetColors: resetColors, placeGlb: placeGlb, destroy: destroy,
      summary: summary, layerById: layerById, setVisible: setVisible, featureColor: featureColor
    };
  }

  function init(ctx) {
    if (!ctx || !ctx.viewer || !ctx.viewer.scene || !global.Cesium) return false;
    if (current) { current.destroy(); current = null; }
    current = createModule(ctx);
    return true;
  }

  function need(fn) {
    return function () {
      if (!current) return Promise.reject(new Error('The importer is not running'));
      return fn.apply(null, arguments);
    };
  }

  global.SDAImporter = {
    init: init,
    // On shows every imported layer; off hides them all (they stay in the list).
    setEnabled: function (on) {
      if (!current) return false;
      current.m.layers.forEach(function (l) { current.setVisible(l, !!on); });
      return !!on;
    },
    isActive: function () { return !!(current && current.m.pendingGlb); },
    importBytes: need(function (name, bytes) { return current.importBytes(name, bytes); }),
    importFiles: need(function (files) { return current.importFiles(files); }),
    importUrl: need(function (url) { return current.importUrl(url); }),
    geocode: need(function (id) { return current.geocode(id); }),
    removeLayer: function (id) { return current ? current.removeLayer(id) : false; },
    openTable: function (id) { return current ? current.openTable(id) : false; },
    closeTable: function () { if (current) current.closeTable(); },
    setFilter: function (t) { return current ? current.setFilter(t) : 0; },
    sortBy: function (c) { return current ? current.sortBy(c) : []; },
    selectRows: function (rows) { return current ? current.selectRows(rows) : 0; },
    colorSelected: function (css) { return current ? current.colorSelected(css) : false; },
    colorByColumn: function (c) { return current ? current.colorByColumn(c) : null; },
    resetColors: function () { return current ? current.resetColors() : false; },
    placeModelAt: function (lon, lat) { return current ? current.placeGlb(lon, lat) : null; },
    layers: function () { return current ? current.m.layers.map(current.summary) : []; },
    table: function (id) {
      var l = current && current.layerById(id || current.m.open);
      if (!l || !l.features) return null;
      return { id: l.id, columns: l.columns.slice(), shown: (l.shown || []).slice(), open: current.m.open === l.id,
        selected: Object.keys(l.selected).map(Number), readOnly: l.readOnly, legend: l.legend,
        colors: l.features.map(function (f, fi) { return current.featureColor(l, fi); }) };
    },
    status: function () { return current ? current.m.status : ''; },

    sniff: sniff,
    csvColumns: csvColumns,
    parseDelimited: parseDelimited,
    delimitedToFeatures: delimitedToFeatures,
    geojsonToFeatures: geojsonToFeatures,
    kmlToFeatures: kmlToFeatures,
    geotiffProjection: geotiffProjection,
    planDraw: planDraw,
    clusterPoints: clusterPoints,
    cellDegForHeight: cellDegForHeight,
    viridis: viridis,
    categoricalColor: categoricalColor,
    colorBy: colorBy,
    sortRows: sortRows,
    filterRows: filterRows,
    sheetsCsvUrl: sheetsCsvUrl,
    decodeText: decodeText,
    KINDS: KINDS,
    MAX_ENTITIES: MAX_ENTITIES,
    MAX_GEOCODE: MAX_GEOCODE,
    VIRIDIS: VIRIDIS,
    CATEGORICAL: CATEGORICAL,
    CREDIT: CREDIT
  };
})(typeof window !== 'undefined' ? window : this);
