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
  var MAX_LABELS = 60;
  var MAX_TILES = 64;
  var WAIT_MS = 300;
  var RETRY_MS = 5000;
  var LAYERS = ['place', 'mountain_peak', 'water_name'];
  // Smaller number wins a place on the screen; px is the text size.
  var STYLES = {
    city: [1, 17], town: [2, 15], village: [4, 13], peak: [5, 12], volcano: [5, 12], lake: [6, 12],
    suburb: [6, 12], quarter: [8, 12], hamlet: [8, 12], neighbourhood: [9, 11], isolated_dwelling: [11, 11],
    island: [5, 13], islet: [9, 11]
  };
  var WATER = '#9cc9ee';
  var PEAK = '#f1e6cf';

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

  function readFeature(r, keys, values) {
    var f = { type: 0, props: {}, tags: [], x: null, y: null };
    r.each(function (id, rd, type) {
      if (id === 2 && type === 2) { var t = rd.sub(); while (t.p < t.e) f.tags.push(t.varint()); return true; }
      if (id === 3 && type === 0) { f.type = rd.varint(); return true; }
      if (id === 4 && type === 2) {
        var g = rd.sub();
        if (g.p < g.e && (g.varint() & 7) === 1) { f.x = zigzag(g.varint()); f.y = zigzag(g.varint()); }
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
        if (ft.type !== 1 || ft.x === null || !label) return;
        // Tiles overlap a little at the edges; the neighbour has this one.
        if (ft.x < 0 || ft.y < 0 || ft.x >= extent || ft.y >= extent) return;
        var cls = String(ft.props['class'] || '');
        if (!STYLES[cls]) return;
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
  function zoomFor(heightM) {
    var z = Math.round(Math.log(4e7 / Math.max(200, heightM)) / Math.LN2) - 2;
    return Math.max(6, Math.min(13, z));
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

  function wantsLabels(heightM, pitchDeg, style) {
    return heightM > 0 && heightM < LOW_M && pitchDeg > TILTED_DEG && style !== 'clean';
  }

  // Most important first, then whatever fits without touching one already
  // placed. rows: [{ order, box: [x0, y0, x1, y1] }] in pixels.
  function declutter(rows, limit) {
    var kept = [];
    rows.slice().sort(function (a, b) { return a.order - b.order; }).forEach(function (r) {
      if (kept.length >= limit) return;
      var hit = kept.some(function (k) {
        return r.box[0] < k.box[2] && r.box[2] > k.box[0] && r.box[1] < k.box[3] && r.box[3] > k.box[1];
      });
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
      var hit = scene.globe.pick(viewer.camera.getPickRay(middle()), scene);
      var c = hit ? C.Cartographic.fromCartesian(hit) : viewer.camera.positionCartographic;
      return { lon: c.longitude * 180 / Math.PI, lat: c.latitude * 180 / Math.PI };
    }

    function aboveGround() {
      var c = viewer.camera.positionCartographic;
      var g = scene.globe.getHeight(c);
      return c.height - (typeof g === 'number' && isFinite(g) ? g : 0);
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
      var dir = C.Cartesian3.subtract(pos, cam, new C.Cartesian3());
      var far = C.Cartesian3.magnitude(dir);
      C.Cartesian3.normalize(dir, dir);
      var hit = scene.globe.pick(new C.Ray(cam, dir), scene);
      return !!hit && C.Cartesian3.distance(hit, cam) < far * 0.97 - 60;
    }

    function draw(points) {
      var cv = scene.canvas;
      var w = cv.clientWidth || cv.width;
      var h = cv.clientHeight || cv.height;
      var seen = {};
      var rows = [];
      points.forEach(function (p) {
        var key = p.name + '|' + p.cls;
        if (seen[key]) return;
        var carto = C.Cartographic.fromDegrees(p.lon, p.lat);
        var ground = scene.globe.getHeight(carto);
        var pos = C.Cartesian3.fromDegrees(p.lon, p.lat, (typeof ground === 'number' ? ground : 0) + 8);
        var px = C.SceneTransforms.worldToWindowCoordinates(scene, pos);
        if (!px || px.x < 0 || px.y < 0 || px.x > w || px.y > h) return;
        seen[key] = true;
        var st = STYLES[p.cls];
        var half = p.name.length * st[1] * 0.3 + 6;
        rows.push({ p: p, pos: pos, size: st[1], order: st[0] * 100 + Math.min(99, p.rank),
          box: [px.x - half, px.y - st[1] - 4, px.x + half, px.y + 4] });
      });
      var kept = declutter(rows, MAX_LABELS * 2).filter(function (r) { return !hidden(r.pos); }).slice(0, MAX_LABELS);
      if (!m.labels) m.labels = scene.primitives.add(new C.LabelCollection());
      m.labels.removeAll();
      kept.forEach(function (r) {
        var css = r.p.layer === 'water_name' ? WATER : r.p.layer === 'mountain_peak' ? PEAK : '#ffffff';
        m.labels.add({
          position: r.pos, text: r.p.name,
          font: (r.size > 13 ? '600 ' : '500 ') + (r.size * 2) + "px 'Segoe UI', Roboto, Arial, sans-serif",
          scale: 0.5, style: C.LabelStyle.FILL_AND_OUTLINE, outlineWidth: 4,
          fillColor: C.Color.fromCssColorString(css), outlineColor: C.Color.fromCssColorString('rgba(0,0,0,0.75)'),
          horizontalOrigin: C.HorizontalOrigin.CENTER, verticalOrigin: C.VerticalOrigin.BOTTOM,
          disableDepthTestDistance: Number.POSITIVE_INFINITY
        });
        // Already on the ground, and not for groundsnap.js to move.
        m.labels.get(m.labels.length - 1).sdaSnap = true;
      });
      m.shown = kept.length;
      hideRaster(true);
      if (scene.requestRender) scene.requestRender();
    }

    function run() {
      m.timer = null;
      var h = aboveGround();
      var pitch = viewer.camera.pitch * 180 / Math.PI;
      var is3d = !C.SceneMode || scene.mode === C.SceneMode.SCENE3D;
      if (!m.enabled || !is3d || !scene.globe.show || !wantsLabels(h, pitch, refStyle())) {
        if (m.shown || m.active) clear();
        m.active = false;
        return Promise.resolve(0);
      }
      m.active = true;
      var seq = ++m.seq;
      m.failed = false;
      var t = target();
      var z = zoomFor(Math.max(h, 300));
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
        draw(all);
        return m.shown;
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

    m.run = run;
    m.clear = clear;
    m.destroy = function () {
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
    wantsLabels: wantsLabels,
    declutter: declutter
  };
})(typeof window !== 'undefined' ? window : this);
