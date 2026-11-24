// Aviation weather and airspace on the WorldView globe: METAR flight categories,
// SIGMET, AIRMET and G-AIRMET volumes, TFRs, GOES lightning, North Atlantic
// tracks, FIR outlines, US class airspace, runways and navaids. One panel, a
// toggle per layer, a card for everything drawn.
//
// Data (all through this server, which caches and spaces the requests):
//   /api/avwx/metar, /api/avwx/taf/<icao>, /api/avwx/hazards, /api/avwx/nat,
//   /api/avwx/lightning (sda/avwx.py, sda/lightning.py: aviationweather.gov,
//   tfr.faa.gov, FAA NOTAM Search, NOAA GOES GLM, all public domain), and
//   /api/airspace/firs, /fir, /runways, /navaids, /classes (sda/airspace.py:
//   VATSpy CC BY-SA 4.0, OurAirports public domain, FAA class airspace).
//
// Click contract: every entity carries name, properties.type and detail_rows,
// and an sdaPick that opens the shared info card; large volumes (SIGMETs,
// AIRMETs, class airspace) set sdaBackground so aircraft inside them still
// answer a click first. Lightning points are primitives whose id carries
// sdaPick. No text is ever set as HTML.
//
// Frames: geodetic degrees, heights in feet from the sources converted to
// metres for drawing. Volumes are drawn from floor to ceiling above the
// ellipsoid; AGL floors and ceilings are drawn above the terrain.

(function (global) {
  'use strict';

  var PANEL_TITLE = 'Aviation weather and airspace';
  var FT = 0.3048;

  var CATEGORY_COLOURS = { VFR: '#00c853', MVFR: '#2979ff', IFR: '#ff1744', LIFR: '#d500f9',
    UNKN: '#9e9e9e' };
  var CATEGORY_NOTES = {
    VFR: 'VFR: ceiling above 3,000 ft and visibility above 5 SM',
    MVFR: 'MVFR: ceiling 1,000 to 3,000 ft or visibility 3 to 5 SM',
    IFR: 'IFR: ceiling 500 to 999 ft or visibility 1 to under 3 SM',
    LIFR: 'LIFR: ceiling under 500 ft or visibility under 1 SM',
    UNKN: 'No ceiling or visibility in the report'
  };
  var HAZARD_COLOURS = {
    TS: '#ff5252', CONVECTIVE: '#ff5252', TURB: '#ffab00', 'TURB-HI': '#ffab00',
    'TURB-LO': '#ffd740', ICE: '#40c4ff', IFR: '#e040fb', MT_OBSC: '#bcaaa4',
    'MTN OBSCN': '#bcaaa4', 'IFR/MTN OBSCN': '#e040fb', FZLVL: '#80d8ff', M_FZLVL: '#80d8ff',
    LLWS: '#ff6e40', SFC_WND: '#ffcc80', VA: '#bdbdbd', ASH: '#bdbdbd', TC: '#ff4081',
    MTW: '#ffe57f', TFR: '#ff1744'
  };
  var DEFAULT_HAZARD_COLOUR = '#ffeb3b';
  var CLASS_COLOURS = { B: '#2962ff', C: '#d500f9', D: '#00b0ff', E: '#ec407a' };
  var NAT_COLOURS = { eastbound: '#ffd54f', westbound: '#4dd0e1' };
  var LIGHTNING_COLOUR = '#fff59d';
  var FIR_COLOUR = '#90a4ae';
  var RUNWAY_COLOUR = '#eceff1';
  var NAVAID_COLOUR = '#80cbc4';

  var LAYERS = [
    { key: 'metar', label: 'METAR flight categories' },
    { key: 'hazards', label: 'SIGMET, AIRMET, G-AIRMET' },
    { key: 'tfr', label: 'TFRs (US)' },
    { key: 'lightning', label: 'Lightning, last 10 min' },
    { key: 'nat', label: 'North Atlantic tracks' },
    { key: 'firs', label: 'FIR boundaries' },
    { key: 'classes', label: 'Class airspace (US)' },
    { key: 'runways', label: 'Runways' },
    { key: 'navaids', label: 'Navaids' }
  ];
  var DEFAULT_ON = ['metar', 'hazards', 'tfr'];
  var REFRESH_MS = { metar: 300000, hazards: 600000, tfr: 600000, lightning: 60000,
    nat: 1800000 };
  var MOVE_DEBOUNCE_MS = 600;
  var RUNWAY_SPAN_DEG = 3;
  var NAVAID_SPAN_DEG = 5;
  var CLASS_SPAN_DEG = 6;
  var LIGHTNING_WINDOW_S = 600;
  var FADE_TICK_MS = 5000;
  var NAT_HEIGHT_M = 11300; // FL370, the middle of the published levels
  var CREDIT = 'Weather: NOAA Aviation Weather Center. TFRs and NAT tracks: FAA. ' +
    'Lightning: NOAA GOES GLM. FIRs: VATSpy (VATSIM, CC BY-SA 4.0). Runways and navaids: ' +
    'OurAirports. Class airspace: FAA.';
  var LIGHTNING_COVERAGE = 'GOES-19 and GOES-18 cover the Americas, the Atlantic and the ' +
    'eastern Pacific; lightning elsewhere is not in this feed.';
  var STATIC_NOTE = 'Aviation weather needs the live server; the static demo has no backend.';

  // ---------------------------------------------------------------------
  // Pure helpers (exported for the Node tests)
  // ---------------------------------------------------------------------

  function isNum(x) { return typeof x === 'number' && isFinite(x); }

  function categoryColour(cat) {
    return CATEGORY_COLOURS[String(cat || '').toUpperCase()] || CATEGORY_COLOURS.UNKN;
  }

  function hazardColour(hazard, kind) {
    if (kind === 'tfr') return HAZARD_COLOURS.TFR;
    return HAZARD_COLOURS[String(hazard || '').toUpperCase()] || DEFAULT_HAZARD_COLOUR;
  }

  function classColour(cls) { return CLASS_COLOURS[String(cls || '').toUpperCase()] || '#b0bec5'; }

  function ftToM(ft) { return isNum(ft) ? ft * FT : null; }

  // Opacity of a flash of age a seconds in a window of w seconds: 1 when new,
  // 0.15 at the end of the window, nothing past it.
  function ageAlpha(a, w) {
    if (!isNum(a) || !isNum(w) || w <= 0 || a > w) return 0;
    if (a <= 0) return 1;
    return 1 - 0.85 * (a / w);
  }

  function fmtAge(s) {
    if (!isNum(s)) return '';
    if (s < 90) return Math.round(s) + ' s';
    if (s < 5400) return Math.round(s / 60) + ' min';
    return (s / 3600).toFixed(1) + ' h';
  }

  function query(pairs) {
    var parts = [];
    for (var i = 0; i < pairs.length; i++) {
      var v = pairs[i][1];
      if (v === null || v === undefined || v === '') continue;
      parts.push(encodeURIComponent(pairs[i][0]) + '=' + encodeURIComponent(String(v)));
    }
    return parts.length ? '?' + parts.join('&') : '';
  }

  function r3(x) { return Math.round(x * 1000) / 1000; }

  function boxQuery(box) {
    return query([['south', r3(box.south)], ['west', r3(box.west)], ['north', r3(box.north)],
      ['east', r3(box.east)]]);
  }

  // A view rectangle in radians to a box in degrees; null means the whole world.
  function boxFromRect(rect) {
    if (!rect || !isNum(rect.west) || !isNum(rect.south)) {
      return { south: -90, west: -180, north: 90, east: 180 };
    }
    var d = 180 / Math.PI;
    return { south: Math.max(-90, rect.south * d), west: rect.west * d,
      north: Math.min(90, rect.north * d), east: rect.east * d };
  }

  function boxSpan(box) {
    var lon = box.east >= box.west ? box.east - box.west : box.east + 360 - box.west;
    return Math.max(lon, box.north - box.south);
  }

  function flatRing(ring) {
    var flat = [];
    for (var i = 0; i < ring.length; i++) flat.push(ring[i][0], ring[i][1]);
    // Cesium closes the ring itself; a repeated first point is dropped.
    if (ring.length > 1 && ring[0][0] === ring[ring.length - 1][0] &&
        ring[0][1] === ring[ring.length - 1][1]) flat.length -= 2;
    return flat;
  }

  // Floor and ceiling in metres for a volume, and whether to draw it flat.
  function volumeHeights(item) {
    var base = ftToM(item.base_ft);
    var top = ftToM(item.top_ft);
    if (top === null || (base !== null && top <= base)) return { flat: true, base: 0, top: null };
    return { flat: false, base: base === null ? 0 : base, top: top };
  }

  function altText(item) {
    var b = isNum(item.base_ft) ? (item.base_ft === 0 ? 'surface' :
      Math.round(item.base_ft).toLocaleString('en-US') + ' ft') : '?';
    var t = isNum(item.top_ft) ? Math.round(item.top_ft).toLocaleString('en-US') + ' ft' : '?';
    return b + ' to ' + t;
  }

  function cleanRows(rows) {
    var out = [];
    (rows || []).forEach(function (r) {
      if (r && r.length === 2 && r[1] !== null && r[1] !== undefined && r[1] !== '') {
        out.push([String(r[0]), String(r[1])]);
      }
    });
    return out;
  }

  // ---------------------------------------------------------------------
  // Module
  // ---------------------------------------------------------------------

  var current = null;

  function createModule(ctx) {
    var C = global.Cesium;
    var doc = global.document;
    var viewer = ctx.viewer;
    var scene = viewer.scene;
    var base = typeof ctx.api === 'string' ? ctx.api : '';
    var m = { on: {}, data: {}, status: {}, timers: {}, gen: {}, destroyed: false,
      lastPick: null, moveTimer: null, fadeTimer: null, lightningAt: 0, box: null,
      firsLoaded: false };
    var ui = { checks: {}, notes: {} };
    var sources = {};
    var lightningPoints = null;

    LAYERS.forEach(function (l) {
      var ds = new C.CustomDataSource('sda-avwx-' + l.key);
      ds.show = false;
      viewer.dataSources.add(ds);
      sources[l.key] = ds;
    });

    function el(tag, cls, text) {
      var e = doc.createElement(tag);
      if (cls) e.className = cls;
      if (text != null) e.textContent = text;
      return e;
    }

    function intel(text) {
      if (typeof ctx.addIntelItem === 'function') {
        try { ctx.addIntelItem(text); } catch (err) { /* optional */ }
      }
    }

    function render() { if (typeof scene.requestRender === 'function') scene.requestRender(); }

    function showCard(name, type, rows) {
      if (typeof ctx.showInfoCard === 'function') {
        ctx.showInfoCard({ name: name, type: type, rows: cleanRows(rows) });
      }
    }

    function colour(css, alpha) {
      var c = C.Color.fromCssColorString(css);
      return alpha === undefined ? c : c.withAlpha(alpha);
    }

    function note(key, text, isError) {
      m.status[key] = { text: text || '', error: !!isError };
      var n = ui.notes[key];
      if (n) {
        n.textContent = text || '';
        n.style.color = isError ? '#ff8a80' : '';
      }
    }

    function getJson(path) {
      return global.fetch(base + path).then(function (r) {
        if (!r.ok) {
          return r.json().then(function (b) {
            var e = new Error((b && b.detail) || ('HTTP ' + r.status));
            e.status = r.status;
            throw e;
          }, function () { var e = new Error('HTTP ' + r.status); e.status = r.status; throw e; });
        }
        return r.json();
      });
    }

    function viewBox() {
      var rect = null;
      try {
        if (viewer.camera && typeof viewer.camera.computeViewRectangle === 'function') {
          rect = viewer.camera.computeViewRectangle(scene.globe && scene.globe.ellipsoid);
        }
      } catch (e) { rect = null; }
      return boxFromRect(rect);
    }

    function addPickable(ds, spec, name, type, rows, background) {
      spec.name = name;
      spec.properties = { type: type, detail_rows: cleanRows(rows) };
      var ent = ds.entities.add(spec);
      ent.sdaPick = function () { showCard(name, type, rows); };
      if (background) ent.sdaBackground = true;
      return ent;
    }

    // -------- METAR

    function drawMetars(ans) {
      var ds = sources.metar;
      ds.entities.removeAll();
      (ans.items || []).forEach(function (it) {
        if (!isNum(it.lat) || !isNum(it.lon)) return;
        var cat = it.category || 'UNKN';
        var name = (it.type || 'METAR') + ' ' + it.id;
        var ent = addPickable(ds, {
          id: 'avwx-metar-' + it.id,
          position: C.Cartesian3.fromDegrees(it.lon, it.lat, 0),
          point: { pixelSize: 8, color: colour(categoryColour(cat)),
            outlineColor: colour('#000000'), outlineWidth: 1,
            heightReference: C.HeightReference ? C.HeightReference.CLAMP_TO_GROUND : undefined }
        }, name, 'metar', it.rows || [], false);
        ent.sdaPick = function () { pickMetar(it); };
      });
      var cats = ans.categories || {};
      var parts = ['VFR', 'MVFR', 'IFR', 'LIFR'].map(function (c) {
        return c + ' ' + (cats[c] || 0);
      });
      var text = (ans.count || 0) + ' stations: ' + parts.join(', ');
      if (ans.left_out) text += '. ' + ans.left_out + ' VFR stations left out; zoom in.';
      if (ans.status && isNum(ans.status.age_s)) text += ' (' + fmtAge(ans.status.age_s) + ' old)';
      if (ans.error) text += ' ' + ans.error;
      note('metar', text, !!ans.error && !(ans.items || []).length);
      render();
    }

    function pickMetar(it) {
      var name = (it.type || 'METAR') + ' ' + it.id;
      m.lastPick = it.id;
      showCard(name, 'metar', it.rows || []);
      if (ctx.isStatic) return Promise.resolve(null);
      return getJson('/api/avwx/taf/' + encodeURIComponent(it.id)).then(function (t) {
        if (m.destroyed || m.lastPick !== it.id) return null;
        var extra = (t && t.rows && t.rows.length) ? t.rows :
          [['TAF', (t && (t.note || t.error)) || 'none issued']];
        showCard(name, 'metar', (it.rows || []).concat(extra));
        return t;
      }, function (e) {
        if (m.destroyed || m.lastPick !== it.id) return null;
        showCard(name, 'metar', (it.rows || []).concat([['TAF', 'could not load: ' +
          e.message]]));
        return null;
      });
    }

    // -------- hazards and TFRs

    function drawVolume(ds, it, type, background) {
      var col = type === 'class' ? classColour(it['class']) : hazardColour(it.hazard, it.kind);
      var h = volumeHeights(it);
      var rows = (it.rows || []).slice();
      if (h.flat && type !== 'class') rows.push(['Drawn', 'flat on the ground (no ceiling given)']);
      var refRel = C.HeightReference && (it.top_ref === 'AGL' || it.base_ref === 'AGL');
      (it.rings || []).forEach(function (ring, i) {
        if (!ring || ring.length < 3) return;
        var poly = {
          hierarchy: new C.PolygonHierarchy(C.Cartesian3.fromDegreesArray(flatRing(ring))),
          material: colour(col, type === 'tfr' ? 0.28 : 0.16),
          outline: true, outlineColor: colour(col, 0.9), height: h.base
        };
        if (!h.flat) poly.extrudedHeight = h.top;
        if (refRel) {
          poly.heightReference = C.HeightReference.RELATIVE_TO_GROUND;
          if (!h.flat) poly.extrudedHeightReference = C.HeightReference.RELATIVE_TO_GROUND;
        }
        addPickable(ds, { id: 'avwx-' + it.id + '-' + i, polygon: poly }, it.name, type, rows,
          background);
      });
      if (it.line && it.line.length >= 2) {
        var flat = [];
        it.line.forEach(function (p) { flat.push(p[0], p[1]); });
        var hM = ftToM(it.level_ft);
        var positions = [];
        for (var k = 0; k + 1 < flat.length; k += 2) {
          positions.push(C.Cartesian3.fromDegrees(flat[k], flat[k + 1], hM || 0));
        }
        addPickable(ds, { id: 'avwx-' + it.id + '-line', polyline: { positions: positions,
          width: 2, material: C.PolylineDashMaterialProperty ?
            new C.PolylineDashMaterialProperty({ color: colour(col) }) : colour(col) } },
          it.name, type, rows, false);
      }
    }

    function drawHazards(ans) {
      sources.hazards.entities.removeAll();
      sources.tfr.entities.removeAll();
      var n = { hazards: 0, tfr: 0 };
      (ans.items || []).forEach(function (it) {
        if (it.kind === 'tfr') { drawVolume(sources.tfr, it, 'tfr', false); n.tfr++; } else {
          drawVolume(sources.hazards, it, it.kind || 'sigmet', true); n.hazards++;
        }
      });
      var c = ans.counts || {};
      var t1 = n.hazards + ' areas: SIGMET ' + ((c.sigmet || 0) + (c.isigmet || 0)) +
        ', AIRMET ' + (c.airmet || 0) + ', G-AIRMET ' + (c.gairmet || 0) + '.';
      var unshaped = (ans.tfr_unshaped || []).length;
      var t2 = n.tfr + ' TFRs drawn' + (unshaped ? ', ' + unshaped +
        ' more without a published shape' : '') + '.';
      if (ans.error) { t1 += ' ' + ans.error; }
      note('hazards', t1, !!ans.error && !n.hazards);
      note('tfr', t2, false);
      render();
    }

    // -------- NAT tracks

    function drawNat(ans) {
      var ds = sources.nat;
      ds.entities.removeAll();
      (ans.tracks || []).forEach(function (t) {
        if (!t.line || t.line.length < 2) return;
        var col = NAT_COLOURS[t.direction] || NAT_COLOURS.eastbound;
        var positions = t.line.map(function (p) {
          return C.Cartesian3.fromDegrees(p[0], p[1], NAT_HEIGHT_M);
        });
        addPickable(ds, { id: 'avwx-nat-' + t.letter + '-' + (t.valid_from || ''),
          polyline: { positions: positions, width: 2, material: colour(col, 0.9) } },
        t.name, 'nat track', t.rows || [], false);
        addPickable(ds, { id: 'avwx-nat-label-' + t.letter + '-' + (t.valid_from || ''),
          position: positions[0],
          label: { text: t.letter, font: '13px sans-serif', fillColor: colour(col),
            outlineColor: colour('#000000'), outlineWidth: 2,
            style: C.LabelStyle ? C.LabelStyle.FILL_AND_OUTLINE : undefined } },
        t.name, 'nat track', t.rows || [], false);
      });
      var text = (ans.count || 0) + ' tracks';
      if (ans.note) text += '. ' + ans.note;
      if (ans.error) text += ' ' + ans.error;
      note('nat', text, !!ans.error && !ans.count);
      render();
    }

    // -------- lightning

    function lightningCollection() {
      if (lightningPoints) return lightningPoints;
      if (!C.PointPrimitiveCollection) return null;
      lightningPoints = scene.primitives.add(new C.PointPrimitiveCollection());
      lightningPoints.show = !!m.on.lightning;
      return lightningPoints;
    }

    function flashRows(f, ageNow) {
      return [['Age', fmtAge(ageNow) + ' ago'], ['Position', f[0].toFixed(3) + ', ' +
        f[1].toFixed(3)], ['Radiant energy', isNum(f[3]) ? f[3] + ' fJ' : 'not given'],
        ['Footprint', isNum(f[4]) ? f[4] + ' km2' : 'not given'],
        ['Seen by', f[5] === 'G18' ? 'GOES-18 (West)' : 'GOES-19 (East)'],
        ['Coverage', LIGHTNING_COVERAGE], ['Source', 'NOAA GOES GLM (public domain)']];
    }

    function drawLightning(ans) {
      var coll = lightningCollection();
      m.data.lightning = ans;
      m.lightningAt = Date.now();
      if (coll) {
        coll.removeAll();
        (ans.flashes || []).forEach(function (f) {
          var age = f[2];
          var p = coll.add({ position: C.Cartesian3.fromDegrees(f[1], f[0], 0), pixelSize: 5,
            color: colour(LIGHTNING_COLOUR, ageAlpha(age, LIGHTNING_WINDOW_S)) });
          p.id = { type: 'lightning', sdaPick: function () {
            var now = age + (Date.now() - m.lightningAt) / 1000;
            showCard('Lightning flash', 'lightning', flashRows(f, now));
          } };
          p.sdaAge = age;
        });
      }
      var text = (ans.count || 0) + ' flashes in ' + (ans.minutes || 10) + ' min.';
      if (ans.note) text += ' ' + ans.note + '.';
      text += ' ' + LIGHTNING_COVERAGE;
      if (ans.error) text += ' ' + ans.error;
      note('lightning', text, !!ans.error && !ans.count);
      render();
    }

    function fadeLightning() {
      if (!lightningPoints || !m.on.lightning) return;
      var dt = (Date.now() - m.lightningAt) / 1000;
      var n = typeof lightningPoints.length === 'number' ? lightningPoints.length : 0;
      for (var i = 0; i < n; i++) {
        var p = lightningPoints.get(i);
        p.color = colour(LIGHTNING_COLOUR, ageAlpha(p.sdaAge + dt, LIGHTNING_WINDOW_S));
      }
      render();
    }

    // -------- FIRs

    function drawFirs(doc) {
      var ds = sources.firs;
      ds.entities.removeAll();
      var labelled = {};
      (doc.features || []).forEach(function (f, fi) {
        var p = f.properties || {};
        var rows = [['FIR', p.id + (p.name && p.name !== p.id ? ' ' + p.name : '')],
          ['Kind', p.oceanic ? 'oceanic' : (p.sector ? 'sector of ' + p.parent : 'FIR or ARTCC')],
          ['Region', p.region || ''], ['Source', 'VATSpy data project (VATSIM, CC BY-SA 4.0)'],
          ['Note', doc.caveat || '']];
        var name = 'FIR ' + p.id + (p.name ? ' ' + p.name : '');
        ((f.geometry || {}).coordinates || []).forEach(function (poly, pi) {
          var ring = poly && poly[0];
          if (!ring || ring.length < 2) return;
          var positions = ring.map(function (q) { return C.Cartesian3.fromDegrees(q[0], q[1], 0); });
          addPickable(ds, { id: 'avwx-fir-' + fi + '-' + pi, polyline: { positions: positions,
            width: p.sector ? 1 : 1.5, material: colour(FIR_COLOUR, p.sector ? 0.45 : 0.8),
            clampToGround: false } }, name, 'fir', rows, false);
        });
        if (!p.sector && isNum(p.label_lat) && isNum(p.label_lon) && !labelled[p.id]) {
          labelled[p.id] = true;
          addPickable(ds, { id: 'avwx-fir-label-' + p.id,
            position: C.Cartesian3.fromDegrees(p.label_lon, p.label_lat, 0),
            label: { text: p.id, font: '11px sans-serif', fillColor: colour(FIR_COLOUR),
              distanceDisplayCondition: C.DistanceDisplayCondition ?
                new C.DistanceDisplayCondition(0, 9000000) : undefined } },
          name, 'fir', rows, false);
        }
      });
      m.firsLoaded = true;
      note('firs', (doc.features || []).length + ' outlines. ' + (doc.caveat || ''), false);
      render();
    }

    // -------- runways, navaids, class airspace

    function drawRunways(ans) {
      var ds = sources.runways;
      ds.entities.removeAll();
      (ans.items || []).forEach(function (r) {
        var positions = r.line.map(function (q) { return C.Cartesian3.fromDegrees(q[0], q[1], 0); });
        addPickable(ds, { id: 'avwx-' + r.id, polyline: { positions: positions, width: 4,
          material: colour(r.closed ? '#757575' : RUNWAY_COLOUR, 0.95),
          clampToGround: true } }, r.name, 'runway', r.rows || [], false);
      });
      note('runways', ans.error || ((ans.count || 0) + ' runways in view.'), !!ans.error);
      render();
    }

    function drawNavaids(ans) {
      var ds = sources.navaids;
      ds.entities.removeAll();
      (ans.items || []).forEach(function (n) {
        addPickable(ds, { id: 'avwx-' + n.id,
          position: C.Cartesian3.fromDegrees(n.lon, n.lat, 0),
          point: { pixelSize: 7, color: colour(NAVAID_COLOUR), outlineColor: colour('#004d40'),
            outlineWidth: 1 },
          label: { text: n.ident + ' ' + n.frequency, font: '10px sans-serif',
            fillColor: colour(NAVAID_COLOUR), pixelOffset: C.Cartesian2 ?
              new C.Cartesian2(0, -14) : undefined } }, n.name, 'navaid', n.rows || [], false);
      });
      note('navaids', ans.error || ((ans.count || 0) + ' navaids in view.'), !!ans.error);
      render();
    }

    function drawClasses(ans) {
      var ds = sources.classes;
      ds.entities.removeAll();
      (ans.items || []).forEach(function (it) {
        drawVolume(ds, it, 'class', true);
      });
      var msg;
      if (ans.error) msg = ans.error;
      else if (!(ans.items || []).length) msg = ans.note || 'None in view.';
      else msg = ans.count + ' class airspace areas in view. ' + (ans.note || '');
      note('classes', msg, !!ans.error);
      render();
    }

    // -------- loading

    var LOADERS = {
      metar: function () {
        var box = viewBox();
        return getJson('/api/avwx/metar' + boxQuery(box)).then(drawMetars);
      },
      hazards: function () { return getJson('/api/avwx/hazards').then(drawHazards); },
      tfr: function () { return getJson('/api/avwx/hazards').then(drawHazards); },
      lightning: function () {
        return getJson('/api/avwx/lightning?minutes=10').then(drawLightning);
      },
      nat: function () { return getJson('/api/avwx/nat').then(drawNat); },
      firs: function () {
        if (m.firsLoaded) return Promise.resolve(null);
        return getJson('/api/airspace/firs').then(drawFirs);
      },
      runways: function () {
        var box = viewBox();
        if (boxSpan(box) > RUNWAY_SPAN_DEG) {
          sources.runways.entities.removeAll();
          note('runways', 'Zoom in to see runways.', false);
          return Promise.resolve(null);
        }
        return getJson('/api/airspace/runways' + boxQuery(box)).then(drawRunways);
      },
      navaids: function () {
        var box = viewBox();
        if (boxSpan(box) > NAVAID_SPAN_DEG) {
          sources.navaids.entities.removeAll();
          note('navaids', 'Zoom in to see navaids.', false);
          return Promise.resolve(null);
        }
        return getJson('/api/airspace/navaids' + boxQuery(box)).then(drawNavaids);
      },
      classes: function () {
        var box = viewBox();
        if (boxSpan(box) > CLASS_SPAN_DEG) {
          sources.classes.entities.removeAll();
          note('classes', 'Zoom in (under six degrees across) to see class airspace.', false);
          return Promise.resolve(null);
        }
        return getJson('/api/airspace/classes' + boxQuery(box)).then(drawClasses);
      }
    };
    var VIEW_LAYERS = ['metar', 'runways', 'navaids', 'classes'];

    function load(key) {
      if (m.destroyed || !m.on[key]) return Promise.resolve(null);
      if (ctx.isStatic) { note(key, STATIC_NOTE, true); return Promise.resolve(null); }
      var gen = (m.gen[key] || 0) + 1;
      m.gen[key] = gen;
      if (!m.status[key] || !m.status[key].text) note(key, 'Loading ...', false);
      return LOADERS[key]().then(function (x) { return x; }, function (e) {
        if (m.gen[key] !== gen) return null;
        var msg = e.status === 404 && (key === 'firs' || key === 'runways' || key === 'navaids')
          ? e.message : 'Could not load: ' + e.message;
        note(key, msg, true);
        intel('Aviation weather: ' + msg);
        return null;
      });
    }

    function setLayer(key, on) {
      if (!sources[key]) return;
      on = !!on;
      m.on[key] = on;
      sources[key].show = on;
      if (key === 'lightning' && lightningPoints) lightningPoints.show = on;
      if (ui.checks[key]) ui.checks[key].checked = on;
      if (m.timers[key]) { global.clearInterval(m.timers[key]); m.timers[key] = null; }
      if (on) {
        load(key);
        if (REFRESH_MS[key]) {
          m.timers[key] = global.setInterval(function () { load(key); }, REFRESH_MS[key]);
        }
      } else {
        note(key, '', false);
      }
      if (key === 'lightning') {
        if (m.fadeTimer) { global.clearInterval(m.fadeTimer); m.fadeTimer = null; }
        if (on) m.fadeTimer = global.setInterval(fadeLightning, FADE_TICK_MS);
      }
      render();
    }

    function onMoveEnd() {
      if (m.moveTimer) global.clearTimeout(m.moveTimer);
      m.moveTimer = global.setTimeout(function () {
        m.moveTimer = null;
        VIEW_LAYERS.forEach(function (k) { if (m.on[k]) load(k); });
      }, MOVE_DEBOUNCE_MS);
    }
    var removeMove = null;
    if (viewer.camera && viewer.camera.moveEnd && viewer.camera.moveEnd.addEventListener) {
      removeMove = viewer.camera.moveEnd.addEventListener(onMoveEnd);
    }

    // -------- panel

    function buildPanel() {
      if (!ctx.mount || typeof ctx.mount.appendChild !== 'function') return;
      var root = el('div', 'panel collapsed');
      root.appendChild(el('h3', null, PANEL_TITLE));
      var body = el('div', 'panel-body');
      LAYERS.forEach(function (l) {
        var row = el('label', 'avwx-layer');
        row.style.display = 'flex';
        row.style.alignItems = 'center';
        row.style.gap = '6px';
        row.style.fontSize = '11px';
        row.style.marginTop = '4px';
        var box = el('input');
        box.type = 'checkbox';
        box.disabled = !!ctx.isStatic;
        box.addEventListener('change', function () { setLayer(l.key, box.checked); });
        ui.checks[l.key] = box;
        row.appendChild(box);
        row.appendChild(el('span', null, l.label));
        body.appendChild(row);
        var n = el('div', 'avwx-note');
        n.style.fontSize = '10px';
        n.style.opacity = '0.8';
        n.style.marginLeft = '20px';
        ui.notes[l.key] = n;
        body.appendChild(n);
      });
      var legend = el('div', 'avwx-legend');
      legend.style.marginTop = '6px';
      legend.style.fontSize = '10px';
      ['VFR', 'MVFR', 'IFR', 'LIFR'].forEach(function (c) {
        var item = el('div', 'avwx-legend-item');
        item.title = CATEGORY_NOTES[c];
        var sw = el('span', 'avwx-swatch');
        sw.style.display = 'inline-block';
        sw.style.width = '9px';
        sw.style.height = '9px';
        sw.style.borderRadius = '50%';
        sw.style.marginRight = '5px';
        sw.style.background = categoryColour(c);
        item.appendChild(sw);
        item.appendChild(el('span', null, CATEGORY_NOTES[c]));
        legend.appendChild(item);
      });
      body.appendChild(legend);
      if (ctx.isStatic) {
        var s = el('div', 'avwx-static', STATIC_NOTE);
        s.style.fontSize = '10px';
        s.style.marginTop = '4px';
        body.appendChild(s);
      }
      var credit = el('div', 'avwx-credit', CREDIT);
      credit.style.fontSize = '9px';
      credit.style.opacity = '0.7';
      credit.style.marginTop = '6px';
      body.appendChild(credit);
      root.appendChild(body);
      ctx.mount.appendChild(root);
      ui.root = root;
    }

    function destroy() {
      m.destroyed = true;
      Object.keys(m.timers).forEach(function (k) {
        if (m.timers[k]) global.clearInterval(m.timers[k]);
      });
      if (m.fadeTimer) global.clearInterval(m.fadeTimer);
      if (m.moveTimer) global.clearTimeout(m.moveTimer);
      if (typeof removeMove === 'function') removeMove();
      Object.keys(sources).forEach(function (k) { viewer.dataSources.remove(sources[k]); });
      if (lightningPoints) scene.primitives.remove(lightningPoints);
      if (ui.root) ui.root.remove();
    }

    buildPanel();

    return { m: m, ui: ui, sources: sources, setLayer: setLayer, load: load,
      pickMetar: pickMetar, destroy: destroy, onMoveEnd: onMoveEnd,
      lightning: function () { return lightningPoints; } };
  }

  function init(ctx) {
    if (!ctx || !ctx.viewer || !ctx.viewer.scene || !global.Cesium) return false;
    if (current) { current.destroy(); current = null; }
    current = createModule(ctx);
    return true;
  }

  function firName(lat, lon, apiBase) {
    var url = (apiBase || '') + '/api/airspace/fir' + query([['lat', lat], ['lon', lon]]);
    return global.fetch(url).then(function (r) { return r.ok ? r.json() : null; })
      .then(function (b) { return b && b.fir ? b.fir : null; }, function () { return null; });
  }

  global.SDAAvWx = {
    init: init,
    setEnabled: function (on) {
      if (!current) return false;
      DEFAULT_ON.forEach(function (k) { current.setLayer(k, on); });
      if (!on) LAYERS.forEach(function (l) { current.setLayer(l.key, false); });
      return !!on;
    },
    setLayer: function (key, on) { if (current) current.setLayer(key, on); },
    refresh: function (key) { return current ? current.load(key) : Promise.resolve(null); },
    state: function () {
      if (!current) return null;
      var counts = {};
      Object.keys(current.sources).forEach(function (k) {
        counts[k] = current.sources[k].entities.values.length;
      });
      var lp = current.lightning();
      counts.lightning = lp && typeof lp.length === 'number' ? lp.length : counts.lightning;
      return { on: current.m.on, counts: counts, status: current.m.status };
    },
    // For the aircraft card (task B1): the FIR at a point, or null.
    firName: firName,
    categoryColour: categoryColour,
    hazardColour: hazardColour,
    classColour: classColour,
    ageAlpha: ageAlpha,
    boxFromRect: boxFromRect,
    boxSpan: boxSpan,
    volumeHeights: volumeHeights,
    altText: altText,
    flatRing: flatRing,
    CATEGORY_COLOURS: CATEGORY_COLOURS,
    LAYERS: LAYERS,
    CREDIT: CREDIT
  };
})(typeof window !== 'undefined' ? window : this);
