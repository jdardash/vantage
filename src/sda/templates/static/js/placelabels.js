// Place names that stand up. The reference tiles in reflayers.js are pictures
// of words lying on the ground: from above they read well, from a slope they
// smear along the mountainside. Below LOW_M with the camera tilted, the names
// come instead from OpenFreeMap's vector tiles (OpenMapTiles schema,
// OpenStreetMap data, no key) as labels that face the screen, and the raster
// names are hidden until the view is from above again.
//
// Only names in view, not behind a ridge and not overlapping a more important
// one are drawn. Names are drawn by Cesium as text; nothing reaches the page.
(function (global) {
  'use strict';

  var TILEJSON = 'https://tiles.openfreemap.org/planet';
  var CREDIT = 'OpenFreeMap (c) OpenMapTiles, data from OpenStreetMap';
  var LOW_M = 100000;
  var TILTED_DEG = -60;
  var NEAR_M = 60000;      // from here down at any tilt: sharper than the flat names
  var ROTATED_M = 400000;
  var ROTATED_DEG = 35;
  var MAX_LABELS = 80;
  var MAX_TILES = 64;
  var WAIT_MS = 300;
  // Choosing the names never holds the page longer than this at a stretch.
  var SLICE_MS = 8;
  // Cesium draws each letter of a label once per weight and keeps it (about 3 ms a letter,
  // most of it the distance field). These are drawn from the start, a few a frame, so the
  // first city's names do not bring fifty new letters to one frame: that frame took 145 ms.
  var PRIME_TEXT = 'ABCDEFGHIJKLMNOPQRSTUVWXYZabcdefghijklmnopqrstuvwxyz0123456789' +
    " .,'-&()/\u00e1\u00e9\u00ed\u00f3\u00fa\u00f1\u00fc\u00f6\u00e4\u00e7";
  var PRIME_SIZES = [16, 12];   // one of each weight fontOf() gives
  var PRIME_STEP = 3;           // letters a frame
  // Without ground.js a height costs about 10 ms, so only this many are asked for.
  var SLOW_HEIGHTS = MAX_LABELS * 4;
  var RETRY_MS = 5000;
  var LAYERS = ['place', 'mountain_peak', 'water_name', 'park', 'poi', 'transportation_name', 'aerodrome_label'];
  // Of the points of interest, the ones a person steers by, and the first few of each tile.
  var POI = { attraction: 1, museum: 1, stadium: 1, castle: 1, monument: 1, railway: 1, hospital: 1, college: 1,
    zoo: 1, theatre: 1, town_hall: 1, library: 1, harbor: 1, art_gallery: 1, park: 1, golf: 1, place_of_worship: 1, bus: 0 };
  var POI_RANK = 12;
  var ROADS = { motorway: 1, trunk: 1, primary: 1, secondary: 1, tertiary: 1, minor: 1 };
  // Smaller number wins a place on the screen; px is the text size.
  var STYLES = {
    city: [1, 17], town: [2, 15], village: [4, 13], peak: [5, 12], volcano: [5, 12], lake: [6, 12],
    suburb: [6, 12], quarter: [8, 12], hamlet: [8, 12], neighbourhood: [9, 12], isolated_dwelling: [11, 11],
    island: [5, 13], islet: [9, 11], airport: [6, 12], park: [10, 12], poi: [10, 12], station: [14, 11],
    motorway: [9, 12], trunk: [10, 12], primary: [11, 12], secondary: [13, 12], tertiary: [15, 11], minor: [16, 11]
  };
  var WATER = '#9cc9ee';
  var PEAK = '#f1e6cf';
  var INK = { water_name: WATER, mountain_peak: PEAK, park: '#c3e8b5', poi: '#ffe7c2', transportation_name: '#dfe3e8', aerodrome_label: '#cfe0ff' };

  // ---------------------------------------------------------------------
  // Mapbox Vector Tile reading: the parts a point with a name needs
  // ---------------------------------------------------------------------

  function Reader(bytes, pos, end) { this.b = bytes; this.p = pos || 0; this.e = end === undefined ? bytes.length : end; }
  Reader.prototype.varint = function () {
    var v = 0;
    var m = 1;
    var c;
    do {
      if (this.p >= this.e) throw new Error('truncated tile');
      c = this.b[this.p++];
      v += (c & 127) * m;
      m *= 128;
    } while (c > 127);
    return v;
  };
  // fn(field, reader) for each field; fn returns true when it consumed the value.
  Reader.prototype.each = function (fn) {
    while (this.p < this.e) {
      var tag = this.varint();
      var type = tag & 7;
      if (fn(Math.floor(tag / 8), this, type)) continue;
      if (type === 0) this.varint();
      else if (type === 2) { var n = this.varint(); this.p += n; }
      else if (type === 5) this.p += 4;
      else if (type === 1) this.p += 8;
      else throw new Error('bad tile');
    }
  };
  Reader.prototype.sub = function () {
    var n = this.varint();
    if (this.p + n > this.e) throw new Error('truncated tile');
    var r = new Reader(this.b, this.p, this.p + n);
    this.p += n;
    return r;
  };
  Reader.prototype.text = function () {
    var r = this.sub();
    return new global.TextDecoder().decode(this.b.subarray(r.p, r.e));
  };

  function zigzag(v) { return (v % 2) ? -(v + 1) / 2 : v / 2; }

  function readValue(r) {
    var out = null;
    r.each(function (f, rd, type) {
      if (f === 1 && type === 2) { out = rd.text(); return true; }
      if ((f === 4 || f === 5) && type === 0) { out = rd.varint(); return true; }
      if (f === 6 && type === 0) { out = zigzag(rd.varint()); return true; }
      return false;
    });
    return out;
  }

  // The vertices of a point or a line, in tile units.
  function readPath(g) {
    var out = [];
    var x = 0;
    var y = 0;
    while (g.p < g.e) {
      var head = g.varint();
      var cmd = head & 7;
      var n = Math.floor(head / 8);
      if (cmd !== 1 && cmd !== 2) continue;
      while (n-- > 0 && g.p < g.e) {
        x += zigzag(g.varint());
        y += zigzag(g.varint());
        out.push([x, y]);
      }
    }
    return out;
  }

  // What style a feature takes, or '' for one that is not named on the map.
  function styleOf(layer, cls, rank, z) {
    if (layer === 'transportation_name') return z >= 12 && ROADS[cls] ? cls : '';
    if (layer === 'poi') return z >= 13 && POI[cls] && rank <= POI_RANK ? (cls === 'railway' ? 'station' : 'poi') : '';
    if (layer === 'park') return 'park';
    if (layer === 'aerodrome_label') return 'airport';
    return STYLES[cls] && cls !== 'park' && cls !== 'poi' && !ROADS[cls] ? cls : '';
  }

  function readFeature(r, keys, values) {
    var f = { type: 0, props: {}, tags: [], x: null, y: null };
    r.each(function (id, rd, type) {
      if (id === 2 && type === 2) { var t = rd.sub(); while (t.p < t.e) f.tags.push(t.varint()); return true; }
      if (id === 3 && type === 0) { f.type = rd.varint(); return true; }
      if (id === 4 && type === 2) {
        var g = rd.sub();
        f.path = readPath(g);
        if (f.path.length) { f.x = f.path[0][0]; f.y = f.path[0][1]; }
        return true;
      }
      return false;
    });
    for (var i = 0; i + 1 < f.tags.length; i += 2) f.props[keys[f.tags[i]]] = values[f.tags[i + 1]];
    return f;
  }

  // Named points of one tile: [{ name, cls, rank, lon, lat }].
  function decode(bytes, z, x, y) {
    var out = [];
    new Reader(bytes).each(function (field, rd, type) {
      if (field !== 3 || type !== 2) return false;
      var layer = rd.sub();
      var start = layer.p;
      var name = '';
      var keys = [];
      var values = [];
      var feats = [];
      var extent = 4096;
      layer.each(function (f, r, t) {
        if (f === 1 && t === 2) { name = r.text(); return true; }
        if (f === 2 && t === 2) { feats.push(r.sub()); return true; }
        if (f === 3 && t === 2) { keys.push(r.text()); return true; }
        if (f === 4 && t === 2) { values.push(readValue(r.sub())); return true; }
        if (f === 5 && t === 0) { extent = r.varint(); return true; }
        return false;
      });
      if (LAYERS.indexOf(name) < 0 || start === layer.e) return true;
      feats.forEach(function (fr) {
        var ft = readFeature(fr, keys, values);
        var label = ft.props['name:en'] || ft.props['name:latin'] || ft.props.name;
        var road = name === 'transportation_name';
        if (ft.type !== (road ? 2 : 1) || ft.x === null || !label) return;
        if (road) { var mid = ft.path[Math.floor(ft.path.length / 2)]; ft.x = mid[0]; ft.y = mid[1]; }
        // Tiles overlap a little at the edges; the neighbour has this one.
        if (ft.x < 0 || ft.y < 0 || ft.x >= extent || ft.y >= extent) return;
        var cls = styleOf(name, String(ft.props['class'] || ''), Number(ft.props.rank) || 20, z);
        if (!cls) return;
        var n = Math.pow(2, z);
        var lat = Math.atan(Math.sinh(Math.PI * (1 - 2 * (y + ft.y / extent) / n))) * 180 / Math.PI;
        out.push({ name: String(label), cls: cls, layer: name, rank: Number(ft.props.rank) || 20,
          lon: (x + ft.x / extent) / n * 360 - 180, lat: lat });
      });
      return true;
    });
    return out;
  }

  // ---------------------------------------------------------------------

  // Tile zoom for a camera this many metres above the ground.
  // Looking down there is no distance to fill, so the nine tiles can be finer.
  function zoomFor(heightM, pitchDeg) {
    var z = Math.round(Math.log(4e7 / Math.max(200, heightM)) / Math.LN2) - (pitchDeg < -55 ? 0 : 2);
    return Math.max(6, Math.min(14, z));
  }

  function tileOf(lon, lat, z) {
    var n = Math.pow(2, z);
    var r = lat * Math.PI / 180;
    return { x: Math.floor((lon + 180) / 360 * n),
      y: Math.floor((1 - Math.log(Math.tan(r) + 1 / Math.cos(r)) / Math.PI) / 2 * n) };
  }

  // The tile under the target and the eight round it.
  function tilesAround(lon, lat, z) {
    var n = Math.pow(2, z);
    var t = tileOf(lon, Math.max(-85, Math.min(85, lat)), z);
    var out = [];
    for (var dy = -1; dy <= 1; dy++) {
      for (var dx = -1; dx <= 1; dx++) {
        var y = t.y + dy;
        if (y >= 0 && y < n) out.push({ z: z, x: ((t.x + dx) % n + n) % n, y: y });
      }
    }
    return out;
  }

  // The flat names lie on the ground, so they smear when the view leans and stand on
  // their heads when it is turned: either way these take over.
  function wantsLabels(heightM, pitchDeg, style, headingDeg) {
    if (!(heightM > 0) || style === 'clean') return false;
    if (heightM < NEAR_M) return true;
    if (heightM < LOW_M && pitchDeg > TILTED_DEG) return true;
    var turn = Math.abs(((Number(headingDeg) || 0) % 360 + 540) % 360 - 180);
    return heightM < ROTATED_M && turn > ROTATED_DEG;
  }

  function touches(a, b) { return a[0] < b[2] && a[2] > b[0] && a[1] < b[3] && a[3] > b[1]; }

  // Most important first, then whatever fits without touching one already
  // placed. rows: [{ order, box: [x0, y0, x1, y1] }] in pixels.
  function declutter(rows, limit) {
    var kept = [];
    rows.slice().sort(function (a, b) { return a.order - b.order; }).forEach(function (r) {
      if (kept.length >= limit) return;
      var hit = kept.some(function (k) { return touches(r.box, k.box); });
      if (!hit) kept.push(r);
    });
    return kept;
  }

  function create(ctx) {
    var C = global.Cesium;
    var viewer = ctx.viewer;
    var scene = viewer.scene;
    var m = { enabled: true, template: null, tiles: {}, order: [], labels: null, timer: null, seq: 0, shown: 0 };

    function refStyle() {
      var r = global.SDARefLayers;
      return r && typeof r.labelsWanted === 'function' && !r.labelsWanted() ? 'clean' : 'on';
    }

    function hideRaster(on) {
      var r = global.SDARefLayers;
      if (r && typeof r.hidePlaces === 'function') r.hidePlaces(on);
      var credits = global.SDACredits;
      if (credits && typeof credits.set === 'function') credits.set('names', 'Names', on ? CREDIT : '');
    }

    function template() {
      if (m.template) return m.template;
      m.template = global.fetch(TILEJSON).then(function (r) {
        if (!r.ok) throw new Error('HTTP ' + r.status);
        return r.json();
      }).then(function (j) {
        return String(j.tiles[0]);
      }).catch(function (e) { m.template = null; throw e; });
      return m.template;
    }

    function load(t) {
      var key = t.z + '/' + t.x + '/' + t.y;
      if (m.tiles[key]) return m.tiles[key];
      var p = template().then(function (url) {
        return global.fetch(url.replace('{z}', t.z).replace('{x}', t.x).replace('{y}', t.y));
      }).then(function (r) {
        if (r.status === 404 || r.status === 204) return [];
        if (!r.ok) throw new Error('HTTP ' + r.status);
        return r.arrayBuffer().then(function (b) { return decode(new Uint8Array(b), t.z, t.x, t.y); });
      }).catch(function () { delete m.tiles[key]; m.failed = true; return []; });
      m.tiles[key] = p;
      m.order.push(key);
      while (m.order.length > MAX_TILES) delete m.tiles[m.order.shift()];
      return p;
    }

    function middle() {
      var cv = scene.canvas;
      return new C.Cartesian2((cv.clientWidth || cv.width) / 2, (cv.clientHeight || cv.height) / 2);
    }

    function target() {
      var ray = viewer.camera.getPickRay(middle());
      var g = quick();
      var hit = g ? g.pick(scene, ray) : undefined;
      if (hit === undefined) hit = scene.globe.pick(ray, scene);
      var c = hit ? C.Cartographic.fromCartesian(hit) : viewer.camera.positionCartographic;
      return { lon: c.longitude * 180 / Math.PI, lat: c.latitude * 180 / Math.PI };
    }

    // static/js/ground.js reads the height off the tile's grid; Cesium's own
    // getHeight tests every triangle of the tile.
    function quick() {
      var g = global.SDAGround;
      return g && typeof g.usable === 'function' && g.usable(scene) ? g : null;
    }

    function groundAt(carto) {
      var g = quick();
      var h = g ? g.height(scene, carto) : scene.globe.getHeight(carto);
      return typeof h === 'number' && isFinite(h) ? h : undefined;
    }

    function aboveGround() {
      var c = viewer.camera.positionCartographic;
      var g = groundAt(c);
      return c.height - (g === undefined ? 0 : g);
    }

    function clock() {
      var p = global.performance;
      return p && typeof p.now === 'function' ? p.now() : Date.now();
    }

    function clear() {
      m.seq++;
      if (m.labels) m.labels.removeAll();
      m.shown = 0;
      hideRaster(false);
      if (scene.requestRender) scene.requestRender();
    }

    function hidden(pos) {
      var cam = viewer.camera.positionWC;
      var g = quick();
      var seen = g ? g.blocked(scene, cam, pos) : null;
      if (seen !== null) return seen;
      var dir = C.Cartesian3.subtract(pos, cam, new C.Cartesian3());
      var far = C.Cartesian3.magnitude(dir);
      C.Cartesian3.normalize(dir, dir);
      var hit = scene.globe.pick(new C.Ray(cam, dir), scene);
      return !!hit && C.Cartesian3.distance(hit, cam) < far * 0.97 - 60;
    }

    // The names that get a place, most important first: [{ p, pos, size }], or
    // null when the view moved on before the choosing ended. Every name gets
    // the cheap test (roughly on the screen); the ground under it and the line
    // of sight to it are asked only for a name that could still be drawn, and
    // the work stops every SLICE_MS to let a frame through.
    function choose(points, seq, at) {
      var cv = scene.canvas;
      var w = cv.clientWidth || cv.width;
      var h = cv.clientHeight || cv.height;
      var base = groundAt(C.Cartographic.fromDegrees(at.lon, at.lat)) || 0;
      var rows = [];
      points.forEach(function (p) {
        var st = STYLES[p.cls];
        // Relief moves a name up or down the screen, so this test is a loose one.
        var px = C.SceneTransforms.worldToWindowCoordinates(scene, C.Cartesian3.fromDegrees(p.lon, p.lat, base + 8));
        if (!px || px.x < -w || px.y < -h || px.x > 2 * w || px.y > 2 * h) return;
        rows.push({ p: p, size: st[1], order: st[0] * 100 + Math.min(99, p.rank) });
      });
      rows.sort(function (a, b) { return a.order - b.order; });
      var left = quick() ? Infinity : SLOW_HEIGHTS;
      var seen = {};
      var kept = [];
      var i = 0;

      function consider(r) {
        var key = r.p.name + '|' + r.p.cls;
        if (seen[key]) return;
        left--;
        var ground = groundAt(C.Cartographic.fromDegrees(r.p.lon, r.p.lat));
        r.pos = C.Cartesian3.fromDegrees(r.p.lon, r.p.lat, (ground === undefined ? 0 : ground) + 8);
        var px = C.SceneTransforms.worldToWindowCoordinates(scene, r.pos);
        if (!px || px.x < 0 || px.y < 0 || px.x > w || px.y > h) return;
        var half = r.p.name.length * r.size * 0.3 + 6;
        r.box = [px.x - half, px.y - r.size - 4, px.x + half, px.y + 4];
        // rows are in order of importance, so whatever is kept already outranks this one.
        if (kept.some(function (k) { return touches(r.box, k.box); })) return;
        if (hidden(r.pos)) return;
        seen[key] = true;
        kept.push(r);
      }

      return new Promise(function (resolve) {
        function step() {
          if (seq !== m.seq) { resolve(null); return; }
          var until = clock() + SLICE_MS;
          while (i < rows.length && kept.length < MAX_LABELS && left > 0) {
            consider(rows[i++]);
            if (clock() > until && i < rows.length) { global.setTimeout(step, 0); return; }
          }
          resolve(kept);
        }
        step();
      });
    }

    function fontOf(size) {
      return (size > 13 ? '600 ' : '500 ') + (size * 2) + "px 'Segoe UI', Roboto, Arial, sans-serif";
    }

    // Everything but the place, the text and its size is the same for every name, and for
    // the letters drawn ahead: Cesium keeps a letter by family, weight and vertical origin.
    function labelOf(pos, text, size, css) {
      return {
        position: pos, text: text, font: fontOf(size),
        scale: 0.5, style: C.LabelStyle.FILL_AND_OUTLINE, outlineWidth: 4,
        fillColor: C.Color.fromCssColorString(css), outlineColor: C.Color.fromCssColorString('rgba(0,0,0,0.75)'),
        horizontalOrigin: C.HorizontalOrigin.CENTER, verticalOrigin: C.VerticalOrigin.BOTTOM,
        disableDepthTestDistance: Number.POSITIVE_INFINITY
      };
    }

    function prime() {
      var ev = scene.postRender;
      if (!ev || typeof ev.addEventListener !== 'function') return null;
      var jobs = [];
      PRIME_SIZES.forEach(function (size) {
        for (var k = 0; k < PRIME_TEXT.length; k += PRIME_STEP) jobs.push([size, PRIME_TEXT.substr(k, PRIME_STEP)]);
      });
      var last = null;
      var at = C.Cartesian3.fromDegrees(0, 0, 0);
      var stop = ev.addEventListener(function () {
        try {
          // The one added last frame has been through the collection's update: its letters are kept.
          if (last && m.labels) m.labels.remove(last);
          last = null;
          var job = jobs.shift();
          if (!job) { stop(); return; }
          if (!m.labels) m.labels = scene.primitives.add(new C.LabelCollection());
          var o = labelOf(at, job[1], job[0], '#ffffff');
          o.show = false;
          last = m.labels.add(o);
          last.sdaSnap = true;
        } catch (e) { jobs.length = 0; }
      });
      return stop;
    }

    function draw(points, seq, at) {
      return choose(points, seq, at).then(function (kept) {
        if (!kept || seq !== m.seq) return m.shown;
        if (!m.labels) m.labels = scene.primitives.add(new C.LabelCollection());
        m.labels.removeAll();
        kept.forEach(function (r) {
          m.labels.add(labelOf(r.pos, r.p.name, r.size, INK[r.p.layer] || '#ffffff'));
          // Already on the ground, and not for groundsnap.js to move.
          m.labels.get(m.labels.length - 1).sdaSnap = true;
        });
        m.shown = kept.length;
        hideRaster(true);
        if (scene.requestRender) scene.requestRender();
        return m.shown;
      });
    }

    function run() {
      m.timer = null;
      // A retry set before destroy() must not draw names into a scene that has moved on.
      if (m.dead) return Promise.resolve(0);
      var h = aboveGround();
      var pitch = viewer.camera.pitch * 180 / Math.PI;
      var is3d = !C.SceneMode || scene.mode === C.SceneMode.SCENE3D;
      if (!m.enabled || !is3d || !scene.globe.show || !wantsLabels(h, pitch, refStyle(), viewer.camera.heading * 180 / Math.PI)) {
        if (m.shown || m.active) clear();
        m.active = false;
        return Promise.resolve(0);
      }
      // The flat names go at once: while the tiles load they would lie upside down.
      if (!m.active) hideRaster(true);
      m.active = true;
      var seq = ++m.seq;
      m.failed = false;
      var t = target();
      var z = zoomFor(Math.max(h, 300), pitch);
      return Promise.all(tilesAround(t.lon, t.lat, z).map(load)).then(function (lists) {
        if (seq !== m.seq) return 0;
        var all = [];
        lists.forEach(function (l) { all = all.concat(l); });
        // Nothing came (no network): the raster names stay as they were.
        if (!all.length) {
          clear();
          // A slow first answer is common; one that failed is asked for again.
          if (m.failed) { m.failed = false; global.setTimeout(queue, RETRY_MS); }
          return 0;
        }
        return draw(all, seq, t);
      });
    }

    function queue() {
      if (m.timer) global.clearTimeout(m.timer);
      m.timer = global.setTimeout(run, WAIT_MS);
    }

    var off = [];
    function listen(ev, fn) { if (ev && ev.addEventListener) off.push(ev.addEventListener(fn)); }
    listen(viewer.camera.moveEnd, queue);
    // Terrain still arriving changes what is hidden and how high a name sits.
    listen(scene.globe.tileLoadProgressEvent, function (n) { if (!n && m.active) queue(); });
    off.push(prime());

    m.run = run;
    m.clear = clear;
    m.destroy = function () {
      m.dead = true;
      off.forEach(function (f) { if (typeof f === 'function') f(); });
      if (m.timer) global.clearTimeout(m.timer);
      clear();
      if (m.labels) scene.primitives.remove(m.labels);
    };
    return m;
  }

  var instance = null;

  global.SDAPlaceLabels = {
    init: function (ctx) {
      try {
        if (!ctx || !ctx.viewer || !ctx.viewer.scene || !global.Cesium) return false;
        if (instance) instance.destroy();
        instance = create(ctx);
        return true;
      } catch (e) { instance = null; return false; }
    },
    setEnabled: function (on) {
      if (!instance) return;
      instance.enabled = !!on;
      instance.run();
    },
    refresh: function () { return instance ? instance.run() : Promise.resolve(0); },
    count: function () { return instance ? instance.shown : 0; },
    CREDIT: CREDIT,
    decode: decode,
    zoomFor: zoomFor,
    tilesAround: tilesAround,
    wantsLabels: wantsLabels, styleOf: styleOf, STYLES: STYLES,
    styleOf: styleOf,
    declutter: declutter
  };
})(typeof window !== 'undefined' ? window : this);
