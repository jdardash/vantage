// Elevation contours and slope shading on the WorldView globe.
//
// Contours: Cesium's ElevationContour globe material on the keyless terrain
// that maptools.js turns on (Esri World Elevation 3D, or Cesium World Terrain
// with an ion token). Two contour materials are layered so every fifth line is
// a thicker index contour, as on a printed topographic map. The spacing is 1,
// 5, 10, 50, 100 or 500 m: AUTO picks the smallest that keeps under 60 lines
// across the relief on screen. Turning contours on turns the terrain on if it
// is off, and says so.
//
// Slope: AWS Terrain Tiles (Mapzen Terrarium PNG, keyless, CORS open) decoded
// in the browser into slope colours, because the heightmap terrain carries no
// vertex normals for Cesium's SlopeRamp. The bands are the avalanche-terrain
// ones: 0-5 deg clear, 5-15 green, 15-30 yellow, 30-45 orange, above 45 red.
//
// A click on bare ground while either is on gives "Slope 32 deg, elevation
// 1,840 m" through ctx.showInfoCard, read from the same elevation tiles, with
// the elevation model the tile was built from.
//
// Aspect (plan task P3): the compass direction each slope faces, from the same
// tiles and the same central differences, in eight compass colours (the usual
// GIS aspect wheel: north red, east yellow, south cyan, west blue). Ground under
// 1 deg is flat and stays clear. One raster shading shows at a time.
//
// Extending: a new raster shading is one RASTER_MODES entry (a
// pixels(heights, width, metresPerPixel) -> RGBA function, a legend and a
// button label).
//
//   SDATerrainViz.terrariumHeight(r, g, b) -> metres
//   SDATerrainViz.slopeDeg(heights, width, metresPerPixel) -> Float32Array
//   SDATerrainViz.slopeColour(deg) -> [r, g, b, a]
//   SDATerrainViz.aspectDeg(heights, width, metresPerPixel) -> Float32Array
//     (0 is north, clockwise; flat cells are -1)
//   SDATerrainViz.aspectColour(deg) -> [r, g, b, a]
//   SDATerrainViz.contourSpacing(visibleReliefM) -> metres
//   SDATerrainViz.setContours(on) / setSlope(on) / setAspect(on) / setEnabled(on)
//
// The metres-per-pixel and Terrarium decode follow gods-eye-view's
// src/library/relief.js (MIT, Bilawal Sidhu); see THIRD_PARTY.md.
(function (global) {
  'use strict';

  var PANEL_TITLE = 'Contours, slope and aspect';
  var STYLE_ID = 'sda-terrainviz-style';
  var TERRARIUM_URL = 'https://s3.amazonaws.com/elevation-tiles-prod/terrarium/{z}/{x}/{y}.png';
  var DEM_HEADER = 'x-amz-meta-x-imagery-sources';
  var TILE_SIZE = 256;
  // Level 14 is about 9.5 m a pixel at the equator, 6.6 m in the Alps; most of
  // the source is 30 m SRTM or 25 m EU-DEM, so deeper levels add requests only.
  var SLOPE_MAX_LEVEL = 14;
  var CLICK_LEVEL = 14;
  var CLICK_CACHE = 8;
  var CONTOUR_SPACINGS = [1, 5, 10, 50, 100, 500];
  var MAX_CONTOUR_LINES = 60;
  var INDEX_EVERY = 5;
  var DEFAULT_SPACING = 50;
  var EARTH_CIRCUMFERENCE_M = 40075016.686;
  var R2D = 180 / Math.PI;

  var SLOPE_BANDS = [
    { name: 'clear', label: '0-5', rgba: [0, 0, 0, 0], text: 'clear, under 5 deg' },
    { name: 'green', label: '5-15', rgba: [67, 170, 72, 255], text: 'green, 5 to 15 deg' },
    { name: 'yellow', label: '15-30', rgba: [240, 220, 40, 255], text: 'yellow, 15 to 30 deg' },
    { name: 'orange', label: '30-45', rgba: [245, 140, 20, 255],
      text: 'orange, 30 to 45 deg: avalanche terrain' },
    { name: 'red', label: '45+', rgba: [220, 40, 40, 255],
      text: 'red, over 45 deg: steeper than most snow holds' }
  ];

  // Below this slope a cell has no meaningful facing: elevation-model noise on a
  // plain would otherwise paint it in every colour.
  var FLAT_SLOPE_DEG = 1;

  // Eight 45 deg sectors centred on the compass points, the facing of the slope
  // (the way water runs off it).
  var ASPECT_BANDS = [
    { name: 'flat', label: 'FLAT', rgba: [0, 0, 0, 0], text: 'flat, under 1 deg' },
    { name: 'north', label: 'N', rgba: [230, 40, 40, 255], text: 'north' },
    { name: 'north-east', label: 'NE', rgba: [245, 150, 20, 255], text: 'north-east' },
    { name: 'east', label: 'E', rgba: [245, 230, 40, 255], text: 'east' },
    { name: 'south-east', label: 'SE', rgba: [60, 200, 70, 255], text: 'south-east' },
    { name: 'south', label: 'S', rgba: [40, 215, 220, 255], text: 'south' },
    { name: 'south-west', label: 'SW', rgba: [40, 140, 245, 255], text: 'south-west' },
    { name: 'west', label: 'W', rgba: [50, 60, 230, 255], text: 'west' },
    { name: 'north-west', label: 'NW', rgba: [215, 60, 215, 255], text: 'north-west' }
  ];

  var CONTOUR_COLOURS = [
    { key: 'amber', label: 'AMBER', minor: '#ffd27a', index: '#ffb000' },
    { key: 'white', label: 'WHITE', minor: '#f2f2f2', index: '#ffffff' },
    { key: 'brown', label: 'BROWN', minor: '#9a5a2a', index: '#6b3510' }
  ];

  // Directory names in the tiles' x-amz-meta-x-imagery-sources header.
  var DEM_NAMES = {
    srtm: 'SRTM (NASA)', gmted: 'GMTED2010 (USGS)', etopo1: 'ETOPO1 (NOAA)',
    ned: 'NED (USGS 3DEP)', ned13: 'NED 1/3 arc-second (USGS 3DEP)',
    ned_topobathy: 'NED topobathy (USGS)', eudem: 'EU-DEM (Copernicus)',
    arcticdem: 'ArcticDEM (PGC)', cdem: 'CDEM (Natural Resources Canada)',
    linz: 'LINZ (New Zealand)', kartverket: 'Kartverket (Norway)',
    au: 'Geoscience Australia', austria: 'data.gv.at (Austria)', mx: 'INEGI (Mexico)',
    data_gov_uk: 'Environment Agency LIDAR (UK)', uk_lidar: 'Environment Agency LIDAR (UK)'
  };

  var TERRARIUM_CREDIT = 'Slope, aspect and click heights: AWS Terrain Tiles (Mapzen Terrarium), from ' +
    '3DEP, SRTM, GMTED2010 and ETOPO1 (USGS, NASA, NOAA), EU-DEM (Copernicus), ArcticDEM ' +
    '(PGC, NSF), CDEM (NRCan), LINZ, Kartverket, Geoscience Australia, INEGI, data.gv.at and ' +
    'the Environment Agency.';
  var CONTOUR_CREDIT = 'Contours: drawn on the globe terrain (Esri World Elevation 3D, or ' +
    'Cesium World Terrain with an ion token).';
  var PHOTOREAL_TEXT = 'PHOTOREAL 3D hides the globe surface, so contours and shading show again ' +
    'under any other basemap.';

  // ------------------------------------------------------------------ pure parts

  function isNum(v) { return typeof v === 'number' && isFinite(v); }

  function terrariumHeight(r, g, b) {
    return r * 256 + g + b / 256 - 32768;
  }

  function decodeTerrarium(rgba, width, height) {
    var n = width * height;
    var out = new Float32Array(n);
    for (var p = 0, i = 0; p < n; p++, i += 4) out[p] = terrariumHeight(rgba[i], rgba[i + 1], rgba[i + 2]);
    return out;
  }

  // Ground metres per pixel at a tile's centre (Web Mercator, as the tiles are).
  function metresPerPixel(level, y, tileSize) {
    var n = Math.pow(2, level);
    var lat = Math.atan(Math.sinh(Math.PI * (1 - (2 * (y + 0.5)) / n)));
    return EARTH_CIRCUMFERENCE_M * Math.cos(lat) / ((tileSize || TILE_SIZE) * n);
  }

  // Metres per pixel for every row of one tile: at low levels a tile spans tens
  // of degrees of latitude and the scale changes down it.
  function rowMetres(level, y, tileSize) {
    var size = tileSize || TILE_SIZE;
    var n = Math.pow(2, level);
    var out = new Float32Array(size);
    for (var row = 0; row < size; row++) {
      var lat = Math.atan(Math.sinh(Math.PI * (1 - (2 * (y + (row + 0.5) / size)) / n)));
      out[row] = EARTH_CIRCUMFERENCE_M * Math.cos(lat) / (size * n);
    }
    return out;
  }

  // East and north height gradients by central differences, neighbours clamped
  // at the edges (an edge pixel divides by the one-pixel span it has). Rows run
  // north to south, as image rows do. metresPerPixel is one number or one per row.
  function gradient(heights, width, metresPerPx, visit) {
    var w = Math.floor(width);
    if (!(w > 0) || !heights || !heights.length) return;
    var rows = Math.floor(heights.length / w);
    var perRow = typeof metresPerPx !== 'number';
    for (var y = 0; y < rows; y++) {
      var mpp = perRow ? Number(metresPerPx[y]) : metresPerPx;
      if (!(mpp > 0)) mpp = NaN;
      var y0 = y > 0 ? y - 1 : 0;
      var y1 = y < rows - 1 ? y + 1 : rows - 1;
      for (var x = 0; x < w; x++) {
        var x0 = x > 0 ? x - 1 : 0;
        var x1 = x < w - 1 ? x + 1 : w - 1;
        var east = x1 > x0 ? (heights[y * w + x1] - heights[y * w + x0]) / ((x1 - x0) * mpp) : 0;
        var north = y1 > y0 ? (heights[y0 * w + x] - heights[y1 * w + x]) / ((y1 - y0) * mpp) : 0;
        visit(y * w + x, east, north);
      }
    }
  }

  function slopeDeg(heights, width, metresPerPx) {
    var out = new Float32Array(heights ? heights.length : 0);
    gradient(heights, width, metresPerPx, function (p, east, north) {
      var s = Math.atan(Math.sqrt(east * east + north * north)) * R2D;
      out[p] = isNum(s) ? s : 0;
    });
    return out;
  }

  function slopeBand(deg) {
    if (!(deg >= 5)) return SLOPE_BANDS[0];
    if (deg < 15) return SLOPE_BANDS[1];
    if (deg < 30) return SLOPE_BANDS[2];
    if (deg <= 45) return SLOPE_BANDS[3];
    return SLOPE_BANDS[4];
  }

  function slopeColour(deg) {
    return slopeBand(deg).rgba.slice();
  }

  // The facing of the slope at each pixel: the downhill direction, degrees
  // clockwise from north (0 north, 90 east); flat cells (under 1 deg) are -1.
  function aspectFrom(east, north) {
    var slope = Math.atan(Math.sqrt(east * east + north * north)) * R2D;
    if (!(slope >= FLAT_SLOPE_DEG)) return -1;
    var a = Math.atan2(-east, -north) * R2D;
    return a < 0 ? a + 360 : a;
  }

  function aspectDeg(heights, width, metresPerPx) {
    var out = new Float32Array(heights ? heights.length : 0);
    gradient(heights, width, metresPerPx, function (p, east, north) {
      out[p] = aspectFrom(east, north);
    });
    return out;
  }

  function aspectBand(deg) {
    if (!isNum(deg) || deg < 0) return ASPECT_BANDS[0];
    return ASPECT_BANDS[1 + Math.floor(((deg % 360) + 22.5) / 45) % 8];
  }

  function aspectColour(deg) {
    return aspectBand(deg).rgba.slice();
  }

  function colourise(values, colourFn) {
    var out = new Uint8ClampedArray(values.length * 4);
    for (var p = 0; p < values.length; p++) {
      var c = colourFn(values[p]);
      var o = p * 4;
      out[o] = c[0]; out[o + 1] = c[1]; out[o + 2] = c[2]; out[o + 3] = c[3];
    }
    return out;
  }

  // Raster shadings drawn from the elevation tiles; one shows at a time.
  var RASTER_MODES = {
    slope: {
      label: 'SLOPE',
      title: 'Slope angle shading from AWS Terrain Tiles: the avalanche-terrain bands',
      legendTitle: 'SLOPE (DEG)',
      legend: SLOPE_BANDS,
      pixels: function (heights, width, metresPerPx) {
        return colourise(slopeDeg(heights, width, metresPerPx), slopeColour);
      }
    },
    aspect: {
      label: 'ASPECT',
      title: 'Aspect shading from AWS Terrain Tiles: which way each slope faces, in eight compass colours',
      legendTitle: 'ASPECT (FACING)',
      legend: ASPECT_BANDS,
      pixels: function (heights, width, metresPerPx) {
        return colourise(aspectDeg(heights, width, metresPerPx), aspectColour);
      }
    }
  };

  function shadePixels(mode, rgba, width, height, metresPerPx) {
    var spec = RASTER_MODES[mode];
    if (!spec) throw new Error('No shading called ' + mode);
    return spec.pixels(decodeTerrarium(rgba, width, height), width, metresPerPx);
  }

  function contourSpacing(visibleReliefM) {
    if (!isNum(visibleReliefM) || visibleReliefM < 0) return DEFAULT_SPACING;
    for (var i = 0; i < CONTOUR_SPACINGS.length; i++) {
      if (visibleReliefM / CONTOUR_SPACINGS[i] < MAX_CONTOUR_LINES) return CONTOUR_SPACINGS[i];
    }
    return CONTOUR_SPACINGS[CONTOUR_SPACINGS.length - 1];
  }

  // The Terrarium tile holding a point, and the pixel inside it.
  function tileAt(lon, lat, level) {
    var n = Math.pow(2, level);
    var clampLat = Math.max(-85.0511, Math.min(85.0511, lat));
    var xf = (((lon + 180) % 360 + 360) % 360) / 360 * n;
    var rad = clampLat / R2D;
    var yf = (1 - Math.log(Math.tan(rad) + 1 / Math.cos(rad)) / Math.PI) / 2 * n;
    var x = Math.min(n - 1, Math.floor(xf));
    var y = Math.min(n - 1, Math.max(0, Math.floor(yf)));
    return {
      level: level, x: x, y: y,
      px: Math.min(TILE_SIZE - 1, Math.floor((xf - x) * TILE_SIZE)),
      py: Math.min(TILE_SIZE - 1, Math.max(0, Math.floor((yf - y) * TILE_SIZE)))
    };
  }

  function tileUrl(level, x, y) {
    return TERRARIUM_URL.replace('{z}', String(level)).replace('{x}', String(x))
      .replace('{y}', String(y));
  }

  // Height and slope at one pixel of a decoded tile, by the same central
  // differences (edges clamped) the shading uses.
  function pointFromTile(heights, width, px, py, metresPerPx) {
    var rows = Math.floor(heights.length / width);
    var x0 = Math.max(0, px - 1);
    var x1 = Math.min(width - 1, px + 1);
    var y0 = Math.max(0, py - 1);
    var y1 = Math.min(rows - 1, py + 1);
    var east = x1 > x0 ? (heights[py * width + x1] - heights[py * width + x0]) / ((x1 - x0) * metresPerPx) : 0;
    var north = y1 > y0 ? (heights[y0 * width + px] - heights[y1 * width + px]) / ((y1 - y0) * metresPerPx) : 0;
    return {
      elevationM: heights[py * width + px],
      slopeDeg: Math.atan(Math.sqrt(east * east + north * north)) * R2D,
      aspectDeg: aspectFrom(east, north)
    };
  }

  function demSources(header) {
    var seen = {};
    var out = [];
    String(header || '').split(',').forEach(function (part) {
      var dir = part.trim().split('/')[0].toLowerCase();
      if (!dir) return;
      var name = DEM_NAMES[dir] || dir;
      if (!seen[name]) { seen[name] = true; out.push(name); }
    });
    return out;
  }

  function groupThousands(n) {
    var neg = n < 0;
    var s = String(Math.abs(Math.round(n)));
    var out = '';
    while (s.length > 3) { out = ',' + s.slice(-3) + out; s = s.slice(0, -3); }
    return (neg ? '-' : '') + s + out;
  }

  function fmtLatLon(lat, lon) {
    return Math.abs(lat).toFixed(4) + (lat >= 0 ? ' N, ' : ' S, ') +
      Math.abs(lon).toFixed(4) + (lon >= 0 ? ' E' : ' W');
  }

  // What a click on the ground shows.
  function pointCard(p) {
    var slope = Math.round(p.slopeDeg);
    var elev = groupThousands(p.elevationM);
    var rows = [
      ['ELEVATION', elev + ' m (' + groupThousands(p.elevationM * 3.28084) + ' ft)'],
      ['SLOPE', slope + ' deg, ' + slopeBand(p.slopeDeg).text],
      ['POSITION', fmtLatLon(p.lat, p.lon)]
    ];
    if (isNum(p.aspectDeg)) {
      rows.splice(2, 0, ['ASPECT', p.aspectDeg < 0 ? 'flat, under ' + FLAT_SLOPE_DEG + ' deg'
        : 'faces ' + aspectBand(p.aspectDeg).text + ' (' + Math.round(p.aspectDeg) % 360 + ' deg)']);
    }
    if (isNum(p.pixelM)) rows.push(['RESOLUTION', 'read from ' + Math.round(p.pixelM) + ' m pixels']);
    if (p.dem && p.dem.length) rows.push(['ELEVATION MODEL', p.dem.join(', ')]);
    if (isNum(p.contourM)) rows.push(['CONTOURS', 'every ' + p.contourM + ' m, index line every ' +
      p.contourM * INDEX_EVERY + ' m']);
    rows.push(['SOURCE', 'AWS Terrain Tiles (Mapzen Terrarium), keyless']);
    return { name: 'Slope ' + slope + ' deg, elevation ' + elev + ' m', type: 'Terrain point', rows: rows };
  }

  // ------------------------------------------------------------------ DOM helpers

  var STYLE_CSS = [
    '.tviz-note { font-size: 9px; color: var(--hud-dim, #7a5500); margin-bottom: 5px; line-height: 1.4; }',
    '.tviz-row { display: flex; gap: 3px; margin-bottom: 5px; }',
    '.tviz-row .mode-btn { flex: 1; font-size: 8px; padding: 3px 2px; }',
    '.tviz-label { font-size: 8px; color: var(--hud-dim, #7a5500); letter-spacing: 1px; margin: 2px 0; }',
    '.tviz-legend { display: flex; gap: 2px; margin-bottom: 5px; font-size: 8px; }',
    '.tviz-legend span { flex: 1; text-align: center; padding: 2px 0; color: #111; }',
    '.tviz-legend span.clear { color: var(--hud-dim, #7a5500); border: 1px solid rgba(255,176,0,0.3); }',
    '.tviz-range { width: 100%; margin: 0 0 5px 0; }',
    '.tviz-status { font-size: 9px; color: var(--hud-text, #ffb000); min-height: 11px; line-height: 1.4; }',
    '.tviz-credit { font-size: 8px; color: var(--hud-dim, #7a5500); opacity: 0.8; margin-top: 5px; line-height: 1.3; }'
  ].join('\n');

  function injectStyle() {
    var doc = global.document;
    if (!doc || !doc.head || (doc.getElementById && doc.getElementById(STYLE_ID))) return;
    var style = doc.createElement('style');
    style.id = STYLE_ID;
    style.textContent = STYLE_CSS;
    doc.head.appendChild(style);
  }

  function el(tag, cls, text) {
    var e = global.document.createElement(tag);
    if (cls) e.className = cls;
    if (text !== undefined && text !== null) e.textContent = String(text);
    return e;
  }

  function button(text, title, onClick) {
    var b = el('button', 'mode-btn', text);
    b.setAttribute('type', 'button');
    if (title) b.setAttribute('title', title);
    b.addEventListener('click', onClick);
    return b;
  }

  function setPressed(b, on) {
    if (!b) return;
    b.className = 'mode-btn' + (on ? ' active' : '');
    b.setAttribute('aria-pressed', on ? 'true' : 'false');
  }

  function errMsg(err) {
    return String((err && err.message) || err || 'unknown error');
  }

  // ------------------------------------------------------------------ browser tile reading

  function decodeBlob(blob) {
    var doc = global.document;
    if (typeof global.createImageBitmap !== 'function' || !doc) {
      return Promise.reject(new Error('this browser cannot decode image tiles'));
    }
    return global.createImageBitmap(blob, { premultiplyAlpha: 'none', colorSpaceConversion: 'none' })
      .then(function (bmp) {
        var canvas = doc.createElement('canvas');
        canvas.width = bmp.width;
        canvas.height = bmp.height;
        var g = canvas.getContext('2d', { willReadFrequently: true });
        g.drawImage(bmp, 0, 0);
        if (bmp.close) bmp.close();
        return { canvas: canvas, g: g, data: g.getImageData(0, 0, canvas.width, canvas.height).data };
      });
  }

  // One tile's heights for a click, with the elevation models it was built from.
  function fetchHeights(level, x, y) {
    var demHeader = '';
    return global.fetch(tileUrl(level, x, y)).then(function (r) {
      if (!r.ok) throw new Error('HTTP ' + r.status);
      try { demHeader = (r.headers && r.headers.get(DEM_HEADER)) || ''; } catch (e) { demHeader = ''; }
      return r.blob();
    }).then(decodeBlob).then(function (img) {
      var w = img.canvas.width;
      return { heights: decodeTerrarium(img.data, w, img.canvas.height), width: w,
        dem: demSources(demHeader) };
    });
  }

  var tileLoader = fetchHeights;   // tests swap in a fake

  // ------------------------------------------------------------------ module

  var current = null;
  var wanted = { contours: false, slope: false, aspect: false };

  function createModule(ctx) {
    var C = global.Cesium;
    var viewer = ctx.viewer;
    var scene = viewer.scene;
    var camera = viewer.camera;
    var unhook = [];
    var m = {
      contours: false, slope: false, spacingChoice: 'auto', spacing: DEFAULT_SPACING,
      relief: NaN, colour: 'amber', opacity: 0.55, material: null, layers: {},
      handler: null, status: '', tileErrors: 0, cache: [], gen: 0, destroyed: false,
      reliefTimer: null
    };
    var ui = {};

    function setStatus(text) {
      m.status = String(text || '');
      if (ui.status) ui.status.textContent = m.status;
    }

    function note(text) {
      setStatus(text);
      try { if (ctx.addIntelItem) ctx.addIntelItem(text); } catch (e) { /* keep going */ }
    }

    // -------- terrain

    function hasRealTerrain() {
      var tp = viewer.terrainProvider;
      if (!tp) return false;
      if (typeof C.EllipsoidTerrainProvider === 'function') return !(tp instanceof C.EllipsoidTerrainProvider);
      return true;
    }

    function terrainSourceName() {
      var tools = global.SDAMapTools;
      try {
        var inst = tools && tools.instance && tools.instance();
        var src = inst && inst.state && inst.state.terrainSource;
        if (src && src !== 'page') return src;
      } catch (e) { /* fall through */ }
      return 'keyless terrain';
    }

    // Contours draw on terrain heights; on the bare ellipsoid there are none.
    function ensureTerrain() {
      if (hasRealTerrain()) return Promise.resolve({ ok: true, turnedOn: false });
      var tools = global.SDAMapTools;
      var p;
      if (tools && typeof tools.setTerrain === 'function') {
        try { p = Promise.resolve(tools.setTerrain(true)); } catch (e) { p = Promise.reject(e); }
      } else if (C.ArcGISTiledElevationTerrainProvider && C.ArcGISTiledElevationTerrainProvider.fromUrl) {
        var url = 'https://elevation3d.arcgis.com/arcgis/rest/services/WorldElevation3D/Terrain3D/ImageServer';
        p = Promise.resolve(C.ArcGISTiledElevationTerrainProvider.fromUrl(url)).then(function (tp) {
          viewer.terrainProvider = tp;
          return true;
        });
      } else {
        p = Promise.reject(new Error('no terrain source on this page'));
      }
      return p.then(function (ok) {
        return { ok: !!ok && hasRealTerrain(), turnedOn: true };
      }, function (err) {
        return { ok: false, turnedOn: false, error: errMsg(err) };
      });
    }

    // -------- contours

    function colourSet() {
      for (var i = 0; i < CONTOUR_COLOURS.length; i++) {
        if (CONTOUR_COLOURS[i].key === m.colour) return CONTOUR_COLOURS[i];
      }
      return CONTOUR_COLOURS[0];
    }

    function makeMaterial() {
      var cs = colourSet();
      var minor = C.Color.fromCssColorString(cs.minor).withAlpha(0.85);
      var index = C.Color.fromCssColorString(cs.index);
      try {
        return new C.Material({
          fabric: {
            type: 'SDATerrainContours',
            materials: {
              minorLines: { type: 'ElevationContour',
                uniforms: { color: minor, spacing: m.spacing, width: 1.2 } },
              indexLines: { type: 'ElevationContour',
                uniforms: { color: index, spacing: m.spacing * INDEX_EVERY, width: 2.4 } }
            },
            components: {
              diffuse: 'indexLines.alpha > 0.0 ? indexLines.diffuse : minorLines.diffuse',
              alpha: 'max(minorLines.alpha, indexLines.alpha)'
            }
          },
          translucent: true
        });
      } catch (err) {
        // Plain lines if this Cesium cannot compose materials.
        var plain = C.Material.fromType('ElevationContour');
        plain.uniforms.color = index;
        plain.uniforms.spacing = m.spacing;
        plain.uniforms.width = 1.6;
        return plain;
      }
    }

    function applySpacing() {
      var mat = m.material;
      if (!mat) return;
      var subs = mat.materials || {};
      if (subs.minorLines && subs.indexLines) {
        subs.minorLines.uniforms.spacing = m.spacing;
        subs.indexLines.uniforms.spacing = m.spacing * INDEX_EVERY;
      } else if (mat.uniforms) {
        mat.uniforms.spacing = m.spacing;
      }
      if (scene.requestRender) scene.requestRender();
    }

    // Relief on screen from a 7 by 5 grid of terrain picks.
    function visibleRelief() {
      var cv = scene.canvas || viewer.canvas || {};
      var w = cv.clientWidth || cv.width || 0;
      var h = cv.clientHeight || cv.height || 0;
      var globe = scene.globe;
      if (!w || !h || !globe || typeof globe.pick !== 'function' || typeof camera.getPickRay !== 'function') return NaN;
      var exag = isNum(globe.terrainExaggeration) && globe.terrainExaggeration > 0 ? globe.terrainExaggeration : 1;
      var lo = Infinity;
      var hi = -Infinity;
      var hits = 0;
      for (var iy = 0; iy < 5; iy++) {
        for (var ix = 0; ix < 7; ix++) {
          try {
            var ray = camera.getPickRay(new C.Cartesian2((ix + 0.5) * w / 7, (iy + 0.5) * h / 5));
            var hit = ray ? globe.pick(ray, scene) : null;
            if (!hit) continue;
            var carto = C.Cartographic.fromCartesian(hit);
            if (!carto || !isNum(carto.height)) continue;
            var z = carto.height / exag;
            if (z < lo) lo = z;
            if (z > hi) hi = z;
            hits++;
          } catch (e) { /* skip the sample */ }
        }
      }
      return hits >= 2 ? hi - lo : NaN;
    }

    function spacingText() {
      var s = 'Contours every ' + m.spacing + ' m, index line every ' + m.spacing * INDEX_EVERY + ' m';
      if (m.spacingChoice === 'auto') {
        s += isNum(m.relief) ? ' (AUTO: ' + groupThousands(m.relief) + ' m of relief on screen).'
          : ' (AUTO: relief on screen not read yet).';
      } else {
        s += ' (fixed).';
      }
      return s;
    }

    function updateSpacing() {
      if (m.spacingChoice === 'auto') {
        m.relief = visibleRelief();
        if (isNum(m.relief)) m.spacing = contourSpacing(m.relief);
      } else {
        m.spacing = m.spacingChoice;
      }
      applySpacing();
      refreshButtons();
      if (m.contours && ui.spacingNote) ui.spacingNote.textContent = spacingText();
      return m.spacing;
    }

    function setMaterialOn(on) {
      var globe = scene.globe;
      if (!globe) return;
      if (on) {
        m.material = makeMaterial();
        globe.material = m.material;
      } else {
        // Leave a material another module set alone.
        if (m.material && globe.material === m.material) globe.material = undefined;
        m.material = null;
      }
      if (scene.requestRender) scene.requestRender();
    }

    function setContours(on) {
      var want = !!on;
      var gen = ++m.gen;
      if (!want) {
        m.contours = false;
        setMaterialOn(false);
        if (ui.spacingNote) ui.spacingNote.textContent = '';
        refreshButtons();
        syncClicks();
        setStatus('Contours off.');
        return Promise.resolve(false);
      }
      m.contours = true;
      refreshButtons();
      setStatus('Turning contours on...');
      return ensureTerrain().then(function (t) {
        if (m.destroyed || gen !== m.gen || !m.contours) return m.contours;
        if (!t.ok) {
          m.contours = false;
          refreshButtons();
          note('Contours need terrain, and it did not load' + (t.error ? ' (' + t.error + ')' : '') +
            '; try TERRAIN in Map tools again.');
          return false;
        }
        setMaterialOn(true);
        updateSpacing();
        syncClicks();
        var said = t.turnedOn
          ? 'Contours need terrain, so TERRAIN is now on (' + terrainSourceName() + ', keyless).'
          : 'Contours on.';
        note(said + (scene.globe && scene.globe.show === false ? ' ' + PHOTOREAL_TEXT : ''));
        // Terrain tiles stream in after a move; read the relief again once they have.
        scheduleRelief();
        return true;
      });
    }

    function scheduleRelief() {
      if (m.reliefTimer) clearTimeout(m.reliefTimer);
      m.reliefTimer = setTimeout(function () {
        m.reliefTimer = null;
        if (m.contours && !m.destroyed) updateSpacing();
      }, 1500);
    }

    function setSpacingChoice(choice) {
      m.spacingChoice = choice === 'auto' ? 'auto' : Number(choice);
      if (m.spacingChoice !== 'auto' && CONTOUR_SPACINGS.indexOf(m.spacingChoice) < 0) m.spacingChoice = 'auto';
      return updateSpacing();
    }

    function setColour(key) {
      m.colour = key;
      if (m.contours) setMaterialOn(true);
      refreshButtons();
    }

    // -------- raster shadings (slope; aspect from P3)

    function makeShadingProvider(mode) {
      var provider = new C.UrlTemplateImageryProvider({
        url: TERRARIUM_URL,
        maximumLevel: SLOPE_MAX_LEVEL,
        credit: 'AWS Terrain Tiles (Mapzen Terrarium)'
      });
      provider.requestImage = function (x, y, level, request) {
        var res = new C.Resource({ url: tileUrl(level, x, y), request: request });
        var p = res.fetchBlob();
        if (!p) return undefined;   // Cesium's request throttle: asked again next frame
        return Promise.resolve(p).then(decodeBlob).then(function (img) {
          var w = img.canvas.width;
          var h = img.canvas.height;
          var out = shadePixels(mode, img.data, w, h, rowMetres(level, y, h));
          var data = img.g.createImageData(w, h);
          data.data.set(out);
          img.g.putImageData(data, 0, 0);
          return img.canvas;
        });
      };
      if (provider.errorEvent && provider.errorEvent.addEventListener) {
        provider.errorEvent.addEventListener(function (e) {
          m.tileErrors++;
          if (m.tileErrors === 1 || m.tileErrors % 25 === 0) {
            setStatus('Some elevation tiles did not load from AWS Terrain Tiles (' +
              errMsg(e && (e.error || e.message)) + '); those areas stay unshaded.');
          }
        });
      }
      return provider;
    }

    function setRaster(mode, on) {
      var layers = viewer.imageryLayers;
      var want = !!on;
      if (want === !!m.layers[mode]) return Promise.resolve(want);
      if (!want) {
        try { layers.remove(m.layers[mode], true); } catch (e) { /* gone */ }
        delete m.layers[mode];
      } else {
        if (!layers) {
          setStatus('This globe has no imagery layers to shade.');
          return Promise.resolve(false);
        }
        // One shading at a time: two at once would mix their colours.
        Object.keys(m.layers).forEach(function (k) {
          try { layers.remove(m.layers[k], true); } catch (e) { /* gone */ }
          delete m.layers[k];
          if (k === 'slope') m.slope = false;
          if (wanted[k]) wanted[k] = false;
        });
        try {
          var layer = layers.addImageryProvider(makeShadingProvider(mode));
          layer.alpha = m.opacity;
          m.layers[mode] = layer;
        } catch (err) {
          setStatus(RASTER_MODES[mode].label + ' shading did not start: ' + errMsg(err));
          return Promise.resolve(false);
        }
      }
      if (mode === 'slope') m.slope = want;
      refreshButtons();
      syncClicks();
      if (want) {
        var msg = RASTER_MODES[mode].label.charAt(0) + RASTER_MODES[mode].label.slice(1).toLowerCase() +
          ' shading on. It reads true from about 20 km up and lower; farther out the tiles are ' +
          'coarser than the slopes.';
        if (scene.globe && scene.globe.show === false) msg += ' ' + PHOTOREAL_TEXT;
        note(msg);
      } else {
        setStatus(RASTER_MODES[mode].label.charAt(0) + RASTER_MODES[mode].label.slice(1).toLowerCase() +
          ' shading off.');
      }
      return Promise.resolve(want);
    }

    function setSlope(on) { return setRaster('slope', on); }

    function setAspect(on) { return setRaster('aspect', on); }

    function setOpacity(v) {
      m.opacity = Math.max(0.1, Math.min(1, Number(v) || 0.55));
      Object.keys(m.layers).forEach(function (k) { m.layers[k].alpha = m.opacity; });
    }

    // -------- clicks on bare ground

    function anyOn() { return m.contours || Object.keys(m.layers).length > 0; }

    function cachedHeights(level, x, y) {
      var key = level + '/' + x + '/' + y;
      for (var i = 0; i < m.cache.length; i++) {
        if (m.cache[i].key === key) return m.cache[i].p;
      }
      var p = tileLoader(level, x, y);
      m.cache.unshift({ key: key, p: p });
      if (m.cache.length > CLICK_CACHE) m.cache.length = CLICK_CACHE;
      Promise.resolve(p).catch(function () {
        m.cache = m.cache.filter(function (c) { return c.key !== key; });
      });
      return p;
    }

    function probe(lat, lon) {
      var t = tileAt(lon, lat, CLICK_LEVEL);
      return Promise.resolve(cachedHeights(t.level, t.x, t.y)).then(function (tile) {
        var mpp = EARTH_CIRCUMFERENCE_M * Math.cos(lat / R2D) / (TILE_SIZE * Math.pow(2, CLICK_LEVEL));
        var pt = pointFromTile(tile.heights, tile.width, t.px, t.py, mpp);
        return pointCard({ lat: lat, lon: lon, elevationM: pt.elevationM, slopeDeg: pt.slopeDeg,
          aspectDeg: pt.aspectDeg,
          pixelM: mpp, dem: tile.dem, contourM: m.contours ? m.spacing : null });
      });
    }

    function pickLatLon(pos) {
      var hit = null;
      var globe = scene.globe;
      try {
        if (globe && typeof globe.pick === 'function' && typeof camera.getPickRay === 'function') {
          var ray = camera.getPickRay(pos);
          if (ray) hit = globe.pick(ray, scene);
        }
        if (!hit && typeof camera.pickEllipsoid === 'function') {
          hit = camera.pickEllipsoid(pos, globe ? globe.ellipsoid : undefined);
        }
      } catch (e) { hit = null; }
      if (!hit) return null;
      var c = C.Cartographic.fromCartesian(hit);
      return c ? { lat: c.latitude * R2D, lon: c.longitude * R2D } : null;
    }

    function onClick(click) {
      if (!anyOn() || m.destroyed || !click) return null;
      if (scene.globe && scene.globe.show === false) return null;
      var tools = global.SDAMapTools;
      if (tools && typeof tools.isActive === 'function' && tools.isActive()) return null;
      var picked = null;
      try { picked = scene.pick ? scene.pick(click.position) : null; } catch (e) { picked = null; }
      if (picked && picked.id) return null;   // a satellite, ship or pin owns this click
      var ll = pickLatLon(click.position);
      if (!ll) return null;
      return probe(ll.lat, ll.lon).then(function (card) {
        if (ctx.showInfoCard) ctx.showInfoCard(card);
        return card;
      }, function (err) {
        setStatus('Could not read the slope there: elevation tile did not load (' + errMsg(err) + ').');
        return null;
      });
    }

    function syncClicks() {
      if (anyOn() && !m.handler && C.ScreenSpaceEventHandler && C.ScreenSpaceEventType) {
        try {
          m.handler = new C.ScreenSpaceEventHandler(scene.canvas);
          m.handler.setInputAction(onClick, C.ScreenSpaceEventType.LEFT_CLICK);
        } catch (e) { m.handler = null; }
      } else if (!anyOn() && m.handler) {
        try { m.handler.destroy(); } catch (e) { /* gone */ }
        m.handler = null;
      }
    }

    // -------- panel

    function refreshButtons() {
      setPressed(ui.contoursBtn, m.contours);
      Object.keys(RASTER_MODES).forEach(function (k) { setPressed(ui.rasterBtns && ui.rasterBtns[k], !!m.layers[k]); });
      if (ui.spacingBtns) {
        ui.spacingBtns.forEach(function (b) {
          setPressed(b.btn, b.value === m.spacingChoice);
        });
      }
      if (ui.colourBtns) {
        ui.colourBtns.forEach(function (b) { setPressed(b.btn, b.key === m.colour); });
      }
    }

    function buildPanel() {
      injectStyle();
      var root = el('div', 'panel collapsed');
      var head = el('h3', null, PANEL_TITLE);
      var body = el('div', 'panel-body');
      body.appendChild(el('div', 'tviz-note', 'Topographic contours on the 3D terrain, slope ' +
        'angle shading for avalanche and hiking terrain, and aspect: which way each slope faces. ' +
        'Click the ground for its slope, facing and height.'));

      var row = el('div', 'tviz-row');
      ui.contoursBtn = button('CONTOURS', 'Elevation contour lines on the terrain (turns TERRAIN on)',
        function () { setContours(!m.contours); });
      row.appendChild(ui.contoursBtn);
      ui.rasterBtns = {};
      Object.keys(RASTER_MODES).forEach(function (k) {
        var spec = RASTER_MODES[k];
        ui.rasterBtns[k] = button(spec.label, spec.title, function () { setRaster(k, !m.layers[k]); });
        row.appendChild(ui.rasterBtns[k]);
      });
      body.appendChild(row);

      body.appendChild(el('div', 'tviz-label', 'CONTOUR SPACING (M)'));
      var srow = el('div', 'tviz-row');
      ui.spacingBtns = [{ value: 'auto', label: 'AUTO' }].concat(CONTOUR_SPACINGS.map(function (s) {
        return { value: s, label: String(s) };
      })).map(function (o) {
        var b = button(o.label, o.value === 'auto'
          ? 'The smallest spacing that keeps under 60 lines across the relief on screen'
          : 'A line every ' + o.value + ' m', function () { setSpacingChoice(o.value); });
        srow.appendChild(b);
        return { value: o.value, btn: b };
      });
      body.appendChild(srow);

      var crow = el('div', 'tviz-row');
      ui.colourBtns = CONTOUR_COLOURS.map(function (c) {
        var b = button(c.label, 'Contour colour: ' + c.label.toLowerCase(), function () { setColour(c.key); });
        crow.appendChild(b);
        return { key: c.key, btn: b };
      });
      body.appendChild(crow);
      ui.spacingNote = el('div', 'tviz-note', '');
      body.appendChild(ui.spacingNote);

      Object.keys(RASTER_MODES).forEach(function (k) {
        var spec = RASTER_MODES[k];
        body.appendChild(el('div', 'tviz-label', spec.legendTitle));
        var legend = el('div', 'tviz-legend');
        spec.legend.forEach(function (b) {
          var s = el('span', b.rgba[3] ? null : 'clear', b.label);
          if (b.rgba[3]) s.style.background = 'rgb(' + b.rgba.slice(0, 3).join(',') + ')';
          s.setAttribute('title', b.text);
          legend.appendChild(s);
        });
        body.appendChild(legend);
      });
      ui.opacity = el('input', 'tviz-range');
      ui.opacity.setAttribute('type', 'range');
      ui.opacity.setAttribute('min', '10');
      ui.opacity.setAttribute('max', '100');
      ui.opacity.setAttribute('value', String(Math.round(m.opacity * 100)));
      ui.opacity.setAttribute('title', 'Slope or aspect shading opacity');
      ui.opacity.addEventListener('input', function (e) {
        var t = e && e.target ? e.target : ui.opacity;
        setOpacity(Number(t.value) / 100);
      });
      body.appendChild(ui.opacity);

      ui.status = el('div', 'tviz-status', '');
      ui.status.setAttribute('role', 'status');
      body.appendChild(ui.status);
      body.appendChild(el('div', 'tviz-credit', CONTOUR_CREDIT));
      body.appendChild(el('div', 'tviz-credit', TERRARIUM_CREDIT));

      root.appendChild(head);
      root.appendChild(body);
      ctx.mount.appendChild(root);
      ui.root = root;
      refreshButtons();
    }

    function onMoveEnd() {
      if (!m.contours) return;
      if (!hasRealTerrain()) {
        setStatus('TERRAIN is off, so the ground is flat and draws no contours; turn it on in Map tools.');
        return;
      }
      if (m.spacingChoice !== 'auto') return;
      updateSpacing();
      scheduleRelief();
    }

    function destroy() {
      m.destroyed = true;
      if (m.reliefTimer) clearTimeout(m.reliefTimer);
      setMaterialOn(false);
      Object.keys(m.layers).forEach(function (k) {
        try { viewer.imageryLayers.remove(m.layers[k], true); } catch (e) { /* gone */ }
      });
      m.layers = {};
      m.contours = false;
      syncClicks();
      unhook.forEach(function (fn) { try { fn(); } catch (e) { /* gone */ } });
      if (ui.root && ui.root.parentNode) ui.root.parentNode.removeChild(ui.root);
    }

    buildPanel();
    if (camera.moveEnd && typeof camera.moveEnd.addEventListener === 'function') {
      unhook.push(camera.moveEnd.addEventListener(onMoveEnd));
    }

    return {
      m: m,
      ui: ui,
      setContours: setContours,
      setSlope: setSlope,
      setAspect: setAspect,
      setRaster: setRaster,
      setSpacingChoice: setSpacingChoice,
      setColour: setColour,
      setOpacity: setOpacity,
      updateSpacing: updateSpacing,
      probe: probe,
      onClick: onClick,
      destroy: destroy
    };
  }

  function init(ctx) {
    if (!ctx || !ctx.viewer || !ctx.viewer.scene || !ctx.mount || !global.Cesium) return false;
    if (current) { current.destroy(); current = null; }
    current = createModule(ctx);
    if (wanted.contours) current.setContours(true);
    if (wanted.slope) current.setSlope(true);
    else if (wanted.aspect) current.setAspect(true);
    return true;
  }

  function setContours(on) {
    wanted.contours = !!on;
    return current ? current.setContours(wanted.contours) : Promise.resolve(false);
  }

  function setSlope(on) {
    wanted.slope = !!on;
    if (on) wanted.aspect = false;
    return current ? current.setSlope(wanted.slope) : Promise.resolve(false);
  }

  function setAspect(on) {
    wanted.aspect = !!on;
    if (on) wanted.slope = false;
    return current ? current.setAspect(wanted.aspect) : Promise.resolve(false);
  }

  global.SDATerrainViz = {
    init: init,
    setEnabled: function (on) {
      return Promise.all([setContours(on), on ? setSlope(true) : Promise.all([setSlope(false), setAspect(false)])]);
    },
    setContours: setContours,
    setSlope: setSlope,
    setAspect: setAspect,
    setSpacing: function (s) { return current ? current.setSpacingChoice(s) : null; },
    probe: function (lat, lon) { return current ? current.probe(lat, lon) : Promise.resolve(null); },
    state: function () {
      if (!current) return { contours: false, slope: false, aspect: false, spacing: null, status: '' };
      var m = current.m;
      return { contours: m.contours, slope: !!m.layers.slope, aspect: !!m.layers.aspect, spacing: m.spacing,
        spacingChoice: m.spacingChoice, relief: isNum(m.relief) ? m.relief : null, status: m.status };
    },
    instance: function () { return current; },
    destroy: function () { if (current) current.destroy(); current = null; },
    _setTileLoader: function (fn) { tileLoader = typeof fn === 'function' ? fn : fetchHeights; },

    terrariumHeight: terrariumHeight,
    decodeTerrarium: decodeTerrarium,
    metresPerPixel: metresPerPixel,
    rowMetres: rowMetres,
    gradient: gradient,
    slopeDeg: slopeDeg,
    slopeBand: slopeBand,
    slopeColour: slopeColour,
    aspectDeg: aspectDeg,
    aspectBand: aspectBand,
    aspectColour: aspectColour,
    colourise: colourise,
    shadePixels: shadePixels,
    contourSpacing: contourSpacing,
    tileAt: tileAt,
    tileUrl: tileUrl,
    pointFromTile: pointFromTile,
    pointCard: pointCard,
    demSources: demSources,
    groupThousands: groupThousands,

    RASTER_MODES: RASTER_MODES,
    SLOPE_BANDS: SLOPE_BANDS,
    ASPECT_BANDS: ASPECT_BANDS,
    FLAT_SLOPE_DEG: FLAT_SLOPE_DEG,
    CONTOUR_SPACINGS: CONTOUR_SPACINGS,
    CONTOUR_COLOURS: CONTOUR_COLOURS,
    MAX_CONTOUR_LINES: MAX_CONTOUR_LINES,
    INDEX_EVERY: INDEX_EVERY,
    TERRARIUM_URL: TERRARIUM_URL,
    TERRARIUM_CREDIT: TERRARIUM_CREDIT,
    PHOTOREAL_TEXT: PHOTOREAL_TEXT
  };
})(typeof window !== 'undefined' ? window : this);
