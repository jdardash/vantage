// Backcountry vector layers: the part of task B10 a tile catalog entry cannot do.
//
// The Data Layers panel (static/js/datalayers.js) lists every backcountry layer.
// Its "kind": "vector" entries (US public land from PAD-US, wildfire perimeters
// now and in history, avalanche danger zones) are drawn here from the server's
// GeoJSON (sda/routes/backcountry.py) as ground-clamped polygons, one
// CustomDataSource per layer. This module has no panel of its own: it registers
// itself as the 'vector' driver with SDADataLayers.registerKind when it loads.
//
// Layers whose entry has "box": true load for the current view, at most 2 by 2
// degrees, again after each camera move; a wider view gets a "Zoom in" sentence
// on the layer's row, never a blank layer. Fire history has a year filter.
// Every polygon answers a click: its entity carries properties.type and
// detail_rows (manager and designation for land, year and size for fires,
// danger, travel advice and the forecast link for avalanche zones). A click on
// open ground lists, in the Data Layers card, what each layer has at that spot.
//
// Driver interface used by datalayers.js:
//   add(entry, opacity, ctx, onChange) -> handle
//   remove(handle)   setAlpha(handle, a)   read(handle, lat, lon) -> text
//   detail(handle, box, el)   the status line and, for fire history, the years
//
// Page wiring: one <script> tag after datalayers.js; no EXTENSIONS entry.

(function (global) {
  'use strict';

  var MAX_SPAN = 2.0;
  var PAD = 0.1;
  var MOVE_DELAY_MS = 700;
  var OUTLINE_MAX = 800;
  var FILL = 0.6;

  var TYPES = {
    public_land_us: 'public land',
    fires_current_us: 'wildfire',
    fire_history_us: 'fire history',
    avalanche_us: 'avalanche zone'
  };
  var NONE = {
    public_land_us: 'No public land mapped here (private or unmapped)',
    fires_current_us: 'No fire perimeter here this season',
    fire_history_us: 'No fire recorded here in the years shown',
    avalanche_us: 'Outside every US avalanche forecast zone'
  };
  var WHAT = {
    public_land_us: 'public land',
    fire_history_us: 'fire history'
  };

  function isNum(x) { return typeof x === 'number' && isFinite(x); }
  function thisYear() { return new Date().getUTCFullYear(); }

  // -- geometry -------------------------------------------------------------

  function inRing(lat, lon, ring) {
    var inside = false;
    for (var i = 0, j = ring.length - 1; i < ring.length; j = i++) {
      var xi = ring[i][0], yi = ring[i][1], xj = ring[j][0], yj = ring[j][1];
      if (((yi > lat) !== (yj > lat)) && (lon < (xj - xi) * (lat - yi) / ((yj - yi) || 1e-12) + xi)) {
        inside = !inside;
      }
    }
    return inside;
  }

  function polygons(geom) {
    if (!geom) return [];
    if (geom.type === 'Polygon') return [geom.coordinates];
    if (geom.type === 'MultiPolygon') return geom.coordinates;
    return [];
  }

  function contains(geom, lat, lon) {
    return polygons(geom).some(function (rings) {
      if (!rings.length || !inRing(lat, lon, rings[0])) return false;
      for (var h = 1; h < rings.length; h++) { if (inRing(lat, lon, rings[h])) return false; }
      return true;
    });
  }

  function positions(ring) {
    var C = global.Cesium;
    var pts = ring.slice(0, ring.length > 1 && ring[0][0] === ring[ring.length - 1][0] &&
      ring[0][1] === ring[ring.length - 1][1] ? ring.length - 1 : ring.length);
    return pts.map(function (p) { return C.Cartesian3.fromDegrees(p[0], p[1]); });
  }

  function hierarchy(rings) {
    var C = global.Cesium;
    var holes = rings.slice(1).map(function (r) { return new C.PolygonHierarchy(positions(r)); });
    return new C.PolygonHierarchy(positions(rings[0]), holes);
  }

  function colour(css, a) {
    var C = global.Cesium;
    var c = C.Color.fromCssColorString(css || '#ffffff');
    return typeof c.withAlpha === 'function' ? c.withAlpha(a) : c;
  }

  // -- view box -------------------------------------------------------------

  function view(viewer) {
    var cam = viewer && viewer.camera;
    if (!cam || typeof cam.computeViewRectangle !== 'function') return null;
    var r = null;
    try { r = cam.computeViewRectangle(viewer.scene && viewer.scene.globe ? viewer.scene.globe.ellipsoid : undefined); } catch (e) { r = null; }
    if (!r || !isNum(r.west)) return null;
    var d = 180 / Math.PI;
    return { s: r.south * d, w: r.west * d, n: r.north * d, e: r.east * d };
  }

  // The box to ask for: the view grown by 10% when that stays within 2 by 2,
  // or null with the sentence to show when the view is too wide.
  function askBox(v, name) {
    if (!v) return { box: null, why: 'Point the camera at the ground to load ' + name + '.' };
    var dLat = v.n - v.s;
    var dLon = v.e >= v.w ? v.e - v.w : v.e + 360 - v.w;
    if (dLat > MAX_SPAN || dLon > MAX_SPAN || v.e < v.w) {
      return { box: null, why: 'Zoom in to see ' + name + ': the view is ' + dLat.toFixed(1) + ' by ' +
        dLon.toFixed(1) + ' degrees and this layer loads up to 2 by 2.' };
    }
    var gLat = Math.min(dLat * PAD, (MAX_SPAN - dLat) / 2);
    var gLon = Math.min(dLon * PAD, (MAX_SPAN - dLon) / 2);
    return { box: { s: Math.max(-90, v.s - gLat), w: Math.max(-180, v.w - gLon),
      n: Math.min(90, v.n + gLat), e: Math.min(180, v.e + gLon) }, why: null };
  }

  function within(inner, outer) {
    return !!outer && inner.s >= outer.s && inner.n <= outer.n && inner.w >= outer.w && inner.e <= outer.e;
  }

  // -- drawing --------------------------------------------------------------

  function draw(h) {
    var C = global.Cesium;
    var ents = h.ds.entities;
    ents.removeAll();
    h.drawn = [];
    var outline = h.features.length <= OUTLINE_MAX;
    var type = TYPES[h.e.id] || 'map feature';
    h.features.forEach(function (f, i) {
      var p = f.properties || {};
      polygons(f.geometry).forEach(function (rings, k) {
        if (!rings.length || rings[0].length < 4) return;
        var spec = {
          id: 'dl-' + h.e.id + '-' + (p.id || i) + '-' + k,
          name: p.name || type,
          polygon: { hierarchy: hierarchy(rings), material: colour(p.colour, h.alpha * FILL) },
          properties: { type: type, detail_rows: (p.rows || []).slice(), layer: h.e.id }
        };
        if (outline) {
          spec.polyline = { positions: positions(rings[0]).concat([positions(rings[0])[0]]),
            clampToGround: true, width: 1.5, material: colour(p.colour, Math.min(1, h.alpha + 0.2)) };
        }
        var ent = ents.add(spec);
        h.drawn.push({ ent: ent, css: p.colour });
      });
    });
    try { if (h.ctx.viewer.scene.requestRender) h.ctx.viewer.scene.requestRender(); } catch (e) { /* no frame */ }
  }

  function setAlpha(h, a) {
    h.alpha = a;
    h.drawn.forEach(function (d) {
      if (d.ent.polygon) d.ent.polygon.material = colour(d.css, a * FILL);
      if (d.ent.polyline) d.ent.polyline.material = colour(d.css, Math.min(1, a + 0.2));
    });
    try { if (h.ctx.viewer.scene.requestRender) h.ctx.viewer.scene.requestRender(); } catch (e) { /* no frame */ }
  }

  // -- loading --------------------------------------------------------------

  function status(h, kind, text) {
    h.status = kind;
    h.message = text;
    if (typeof h.onChange === 'function') { try { h.onChange(); } catch (e) { /* panel gone */ } }
  }

  function summary(h, j) {
    var n = h.features.length;
    var unit = { public_land_us: 'areas', avalanche_us: 'zones' }[h.e.id] || 'perimeters';
    var text = n.toLocaleString('en-US') + ' ' + unit + (h.e.box ? ' in view' : '') + '.';
    if (j.truncated) text += ' More exist here than one answer holds (' + n + '); zoom in for the rest.';
    if (h.e.id === 'fire_history_us') text = 'Years ' + h.years[0] + ' to ' + h.years[1] + ': ' + text;
    return text;
  }

  function url(h, box) {
    var base = typeof h.ctx.api === 'string' ? h.ctx.api : '';
    var q = [];
    if (box) {
      q.push('south=' + box.s.toFixed(4), 'west=' + box.w.toFixed(4), 'north=' + box.n.toFixed(4),
        'east=' + box.e.toFixed(4));
    }
    if (h.e.years) q.push('year_from=' + h.years[0], 'year_to=' + h.years[1]);
    return base + h.e.api + (q.length ? '?' + q.join('&') : '');
  }

  function load(h, force) {
    if (h.dead) return Promise.resolve(null);
    var box = null;
    var name = WHAT[h.e.id] || h.e.name;
    if (h.e.box) {
      var v = view(h.ctx.viewer);
      var ask = askBox(v, name);
      if (!ask.box) { status(h, 'zoom', ask.why); return Promise.resolve(null); }
      if (!force && v && within(v, h.loaded) && h.status === 'ok') return Promise.resolve(null);
      box = ask.box;
    } else if (!force && h.status === 'ok') {
      return Promise.resolve(null);
    }
    if (typeof global.fetch !== 'function') {
      status(h, 'error', 'This browser cannot load ' + name + '.');
      return Promise.resolve(null);
    }
    var seq = ++h.seq;
    status(h, 'loading', 'Loading ' + name + '...');
    return global.fetch(url(h, box)).then(function (r) {
      return r.json().catch(function () { return {}; }).then(function (j) {
        if (!r.ok) throw new Error((j && j.detail) || ('the server answered HTTP ' + r.status));
        return j;
      });
    }).then(function (j) {
      if (h.dead || seq !== h.seq) return null;
      h.features = Array.isArray(j.features) ? j.features : [];
      h.loaded = box;
      draw(h);
      var text = summary(h, j);
      if (j.error) text += ' ' + j.error;
      status(h, j.error && !h.features.length ? 'error' : 'ok', text);
      return j;
    }).catch(function (err) {
      if (h.dead || seq !== h.seq) return null;
      status(h, 'error', h.e.name + ' did not load: ' + String((err && err.message) || err) + '.');
      return null;
    });
  }

  function schedule(h) {
    if (h.timer) clearTimeout(h.timer);
    h.timer = setTimeout(function () { h.timer = null; load(h, false); }, MOVE_DELAY_MS);
  }

  // -- the driver -----------------------------------------------------------

  function add(e, opacity, ctx, onChange) {
    var C = global.Cesium;
    var viewer = ctx && ctx.viewer;
    if (!C || !viewer || !viewer.dataSources || !e || !e.api) return null;
    var ds = new C.CustomDataSource('datalayer-' + e.id);
    viewer.dataSources.add(ds);
    var h = { e: e, ds: ds, ctx: ctx, onChange: onChange, alpha: opacity, features: [], drawn: [],
      status: 'loading', message: '', seq: 0, loaded: null, timer: null, unlisten: null, dead: false,
      years: [1900, thisYear()] };
    var moved = e.box && viewer.camera && viewer.camera.moveEnd;
    if (moved && typeof moved.addEventListener === 'function') {
      h.unlisten = moved.addEventListener(function () { schedule(h); });
    }
    h.ready = load(h, true);
    return h;
  }

  function remove(h) {
    if (!h || h.dead) return;
    h.dead = true;
    if (h.timer) clearTimeout(h.timer);
    if (h.unlisten) { try { h.unlisten(); } catch (e) { /* gone */ } }
    var ds = h.ctx.viewer && h.ctx.viewer.dataSources;
    if (ds) { try { ds.remove(h.ds, true); } catch (e) { /* gone */ } }
    h.drawn = [];
    try { if (h.ctx.viewer.scene.requestRender) h.ctx.viewer.scene.requestRender(); } catch (e) { /* no frame */ }
  }

  function read(h, lat, lon) {
    if (!h) return null;
    var hits = h.features.filter(function (f) { return contains(f.geometry, lat, lon); })
      .map(function (f) { return (f.properties && f.properties.name) || TYPES[h.e.id]; });
    if (hits.length) return hits.slice(0, 3).join('; ') + (hits.length > 3 ? '; and ' + (hits.length - 3) + ' more' : '');
    if (h.status === 'zoom' || h.status === 'error') return h.message;
    if (h.status === 'loading') return 'still loading';
    if (h.e.box && h.loaded && !(lat >= h.loaded.s && lat <= h.loaded.n && lon >= h.loaded.w && lon <= h.loaded.e)) {
      return 'not loaded here yet';
    }
    return NONE[h.e.id] || 'Nothing here';
  }

  function setYears(h, from, to) {
    var y = thisYear();
    var a = Math.round(Number(from));
    var b = Math.round(Number(to));
    if (!isFinite(a)) a = 1900;
    if (!isFinite(b)) b = y;
    a = Math.max(1900, Math.min(y, a));
    b = Math.max(1900, Math.min(y, b));
    h.years = a <= b ? [a, b] : [b, a];
    return load(h, true);
  }

  function detail(h, box, el) {
    if (!h) return;
    if (h.e.years) {
      var row = el('div', 'bc-years');
      row.appendChild(el('span', null, 'Years '));
      var from = el('input', 'bc-year-from');
      var to = el('input', 'bc-year-to');
      [from, to].forEach(function (inp, i) {
        inp.type = 'number';
        inp.setAttribute('min', '1900');
        inp.setAttribute('max', String(thisYear()));
        inp.setAttribute('aria-label', i ? 'Last year' : 'First year');
        inp.style.width = '58px';
        inp.value = String(h.years[i]);
        inp.addEventListener('change', function () { setYears(h, from.value, to.value); });
      });
      row.appendChild(from);
      row.appendChild(el('span', null, ' to '));
      row.appendChild(to);
      box.appendChild(row);
    }
    if (h.message) box.appendChild(el('div', h.status === 'ok' || h.status === 'loading' ? 'dl-about bc-status' : 'dl-note bc-status', h.message));
  }

  var driver = { add: add, remove: remove, setAlpha: setAlpha, read: read, detail: detail };

  global.SDABackcountry = {
    driver: driver,
    load: load,
    setYears: setYears,
    askBox: askBox,
    contains: contains,
    TYPES: TYPES,
    MAX_SPAN: MAX_SPAN
  };
  if (global.SDADataLayers && typeof global.SDADataLayers.registerKind === 'function') {
    global.SDADataLayers.registerKind('vector', driver);
  }
})(typeof window !== 'undefined' ? window : this);
