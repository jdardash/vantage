// The ground and the picture beyond 85.05 degrees, where Web Mercator ends.
//
// Esri's elevation and every tiled basemap here are Web Mercator, so the globe had a
// round hole at each pole with terrain on and a fan of smeared pixels with it off.
// wrap() returns a terrain provider whose tile rows are the north cap, the original
// provider's own tiles and the south cap: level L has 2^L columns and 3 * 2^L rows. Every
// tile goes through Cesium's own globe, so light, haze and draping are the same on both
// sides of the line. A cap's ground runs from the provider's own heights along the edge to
// the height of the pole: sea level in the north, 2,835 m in the south.
// images() gives the two strips of NASA Blue Marble that cover the caps (static/data/polar,
// fetched once from GIBS in geographic projection, public domain).

(function (global) {
  'use strict';

  var EDGE_LEVEL = 4;              // the base tiles read for the heights along the edge
  var PER_TILE = 8;
  var CAP_SIZE = 33;               // posts on a side of a cap tile
  var CAP_MAX_LEVEL = 8;           // finer cap tiles are upsampled
  var POLE_HEIGHT = { north: 0, south: 2835 };
  var ALL = 15;

  // Which of the three rows of level-zero tiles y is in, and its row inside that one.
  function part(y, level) {
    var n = Math.pow(2, level);
    var k = Math.floor(y / n);
    return { zone: k <= 0 ? 'north' : k === 1 ? 'base' : 'south', y: y - Math.min(2, Math.max(0, k)) * n };
  }

  // Height of a cap at a longitude (radians): the edge's at 0, the pole's at 1.
  function capHeight(edge, pole, lon, t) {
    var n = edge.length;
    var at = ((lon / (2 * Math.PI) + 0.5) % 1 + 1) % 1 * n;
    var i = Math.floor(at) % n;
    var h = edge[i] + (edge[(i + 1) % n] - edge[i]) * (at - Math.floor(at));
    var s = Math.min(1, Math.max(0, t));
    s = s * s * (3 - 2 * s);
    return h + (pole - h) * s;
  }

  function scheme(C, base) {
    var max = C.WebMercatorProjection.MaximumLatitude;
    var merc = base.tilingScheme;
    function cap(south, north) {
      return new C.GeographicTilingScheme({ ellipsoid: merc.ellipsoid,
        rectangle: new C.Rectangle(-Math.PI, south, Math.PI, north),
        numberOfLevelZeroTilesX: 1, numberOfLevelZeroTilesY: 1 });
    }
    var parts = { north: cap(max, Math.PI / 2), base: merc, south: cap(-Math.PI / 2, -max) };
    return {
      parts: parts,
      max: max,
      ellipsoid: merc.ellipsoid,
      rectangle: new C.Rectangle(-Math.PI, -Math.PI / 2, Math.PI, Math.PI / 2),
      projection: merc.projection,
      getNumberOfXTilesAtLevel: function (level) { return merc.getNumberOfXTilesAtLevel(level); },
      getNumberOfYTilesAtLevel: function (level) { return 3 * merc.getNumberOfYTilesAtLevel(level); },
      tileXYToRectangle: function (x, y, level, result) {
        var p = part(y, level);
        return parts[p.zone].tileXYToRectangle(x, p.y, level, result);
      },
      tileXYToNativeRectangle: function (x, y, level, result) {
        var p = part(y, level);
        return parts[p.zone].tileXYToNativeRectangle(x, p.y, level, result);
      },
      rectangleToNativeRectangle: function (r, result) { return merc.rectangleToNativeRectangle(r, result); },
      positionToTileXY: function (pos, level, result) {
        var lat = pos.latitude;
        var zone = lat > max ? 'north' : lat < -max ? 'south' : 'base';
        var xy = parts[zone].positionToTileXY(pos, level, result);
        if (!xy) return undefined;
        xy.y += (zone === 'north' ? 0 : zone === 'base' ? 1 : 2) * Math.pow(2, level);
        return xy;
      }
    };
  }

  // Terrain data that answers in the numbering of scheme() and is built in its own part's.
  function dataFor(C, tiling, data) {
    var out = {
      createMesh: function (options) {
        var p = part(options.y, options.level);
        return data.createMesh(Object.assign({}, options, { tilingScheme: tiling.parts[p.zone], y: p.y }));
      },
      interpolateHeight: function (rectangle, lon, lat) { return data.interpolateHeight(rectangle, lon, lat); },
      upsample: function (ignored, x, y, level, dx, dy, dlevel) {
        var p = part(y, level);
        var made = data.upsample(tiling.parts[p.zone], x, p.y, level, dx, part(dy, dlevel).y, dlevel);
        return made && Promise.resolve(made).then(function (d) { return d && dataFor(C, tiling, d); });
      },
      isChildAvailable: function (x, y, cx, cy) { return data.isChildAvailable(x, y, cx, cy); },
      wasCreatedByUpsampling: function () { return data.wasCreatedByUpsampling(); }
    };
    ['credits', 'waterMask', 'canUpsample'].forEach(function (k) {
      Object.defineProperty(out, k, { get: function () { return data[k]; } });
    });
    return out;
  }

  // The base provider's heights along 85.05 degrees, read once. Zeros (or the pole's
  // height in the south) stand in when they cannot be had.
  function edgeHeights(C, base, zone, max) {
    var n = Math.pow(2, EDGE_LEVEL);
    var y = zone === 'north' ? 0 : n - 1;
    var lat = zone === 'north' ? max : -max;
    var jobs = [];
    for (var x = 0; x < n; x++) jobs.push(tile(x));
    function tile(x) {
      var rect = base.tilingScheme.tileXYToRectangle(x, y, EDGE_LEVEL);
      return Promise.resolve(base.requestTileGeometry(x, y, EDGE_LEVEL)).then(function (d) {
        if (!d) throw new Error('no tile');
        return Promise.resolve(d.createMesh({ tilingScheme: base.tilingScheme, x: x, y: y, level: EDGE_LEVEL,
          throttle: false })).then(function () { return d; });
      }).then(function (d) {
        var out = [];
        for (var i = 0; i < PER_TILE; i++) {
          out.push(d.interpolateHeight(rect, rect.west + (rect.east - rect.west) * i / PER_TILE, lat) || 0);
        }
        return out;
      }).catch(function () {
        return new Array(PER_TILE).fill(POLE_HEIGHT[zone]);
      });
    }
    return Promise.all(jobs).then(function (rows) { return Array.prototype.concat.apply([], rows); });
  }

  function wrap(C, base) {
    if (!base || !base.tilingScheme || !C.WebMercatorTilingScheme ||
        !(base.tilingScheme instanceof C.WebMercatorTilingScheme)) return base;
    var tiling = scheme(C, base);
    var edges = {};

    function capData(zone, x, y, level) {
      if (!edges[zone]) edges[zone] = edgeHeights(C, base, zone, tiling.max);
      return edges[zone].then(function (edge) {
        var r = tiling.parts[zone].tileXYToRectangle(x, y, level);
        var buffer = new Float32Array(CAP_SIZE * CAP_SIZE);
        for (var j = 0; j < CAP_SIZE; j++) {
          var lat = r.north + (r.south - r.north) * j / (CAP_SIZE - 1);
          var t = (Math.abs(lat) - tiling.max) / (Math.PI / 2 - tiling.max);
          for (var i = 0; i < CAP_SIZE; i++) {
            buffer[j * CAP_SIZE + i] = capHeight(edge, POLE_HEIGHT[zone],
              r.west + (r.east - r.west) * i / (CAP_SIZE - 1), t);
          }
        }
        return dataFor(C, tiling, new C.HeightmapTerrainData({ buffer: buffer, width: CAP_SIZE, height: CAP_SIZE,
          childTileMask: level < CAP_MAX_LEVEL ? ALL : 0 }));
      });
    }

    var provider = {
      sdaBase: base,
      tilingScheme: tiling,
      errorEvent: base.errorEvent,
      credit: base.credit,
      hasWaterMask: false,
      hasVertexNormals: false,
      requestTileGeometry: function (x, y, level, request) {
        var p = part(y, level);
        if (p.zone !== 'base') return capData(p.zone, x, p.y, level);
        var got = base.requestTileGeometry(x, p.y, level, request);
        return got && Promise.resolve(got).then(function (d) { return d && dataFor(C, tiling, d); });
      },
      getLevelMaximumGeometricError: function (level) { return base.getLevelMaximumGeometricError(level); },
      getTileDataAvailable: function (x, y, level) {
        var p = part(y, level);
        return p.zone === 'base' ? base.getTileDataAvailable(x, p.y, level) : level <= CAP_MAX_LEVEL;
      },
      loadTileDataAvailability: function (x, y, level) {
        var p = part(y, level);
        return p.zone === 'base' ? base.loadTileDataAvailability(x, p.y, level) : undefined;
      }
    };
    if (base.availability) {
      provider.availability = {
        computeMaximumLevelAtPosition: function (pos) {
          return Math.abs(pos.latitude) > tiling.max ? CAP_MAX_LEVEL
            : base.availability.computeMaximumLevelAtPosition(pos);
        },
        isTileAvailable: function (level, x, y) { return provider.getTileDataAvailable(x, y, level) === true; }
      };
    }
    return provider;
  }

  function plain(color) {
    var c = global.document.createElement('canvas');
    c.width = c.height = 16;
    var g = c.getContext('2d');
    g.fillStyle = color;
    g.fillRect(0, 0, 16, 16);
    return c.toDataURL();
  }

  // What covers the caps, for setBasemap to lay over its first layer: the strips, or on a
  // drawn map the plain colours it has along its north and its south edge.
  function images(C, colors) {
    var max = C.WebMercatorProjection.MaximumLatitude;
    return [['north', max, Math.PI / 2], ['south', -Math.PI / 2, -max]].map(function (z, i) {
      return C.ImageryLayer.fromProviderAsync(C.SingleTileImageryProvider.fromUrl(
        colors ? plain(colors[i]) : 'static/data/polar/' + z[0] + '.jpg',
        { rectangle: new C.Rectangle(-Math.PI, z[1], Math.PI, z[2]),
          credit: colors ? undefined : 'NASA Blue Marble, GIBS' }));
    });
  }

  global.SDAPolarCaps = { wrap: wrap, images: images, part: part, capHeight: capHeight,
    CAP_MAX_LEVEL: CAP_MAX_LEVEL };
})(typeof window !== 'undefined' ? window : this);
