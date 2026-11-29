// Open land parcels and zoning on the globe, where governments publish them for free.
//
// Google Earth Pro draws parcel lines from a paid feed. This module asks the
// free official services the server keeps in its registry (sda/cadastre.py,
// routes/cadastre.py):
//
//   GET /api/cadastre/sources                      coverage boxes, licence, credit
//   GET /api/cadastre/at?lat=&lon=                 the parcel and zoning under a click
//   GET /api/cadastre/view?south=&west=&north=&east=&kind=parcel|zoning
//                                                  outlines in a small box
//
// With Parcels or Zoning on, a click anywhere on the ground asks for the
// parcel there and opens its card with the attributes as published (owner
// names and mailing addresses are left out by the server). Outside every
// service's coverage the card says "No open parcel data here". Below 2.5 km
// the outlines in view are drawn; above it the coverage boxes are drawn
// instead. Every line says what it is when clicked: a name, properties.type,
// detail_rows and an sdaPick that opens the same card through ctx.showInfoCard.
//
// No text is ever set as HTML; terms links must be https.

(function (global) {
  'use strict';

  var STYLE_ID = 'sda-cadastre-style';
  var VIEW_ALT_M = 2500;
  var MAX_SPAN_DEG = 0.012;
  var HALF_CAP_DEG = 0.0059;
  var MOVE_DEBOUNCE_MS = 500;
  var LABEL_ALT_M = 1500;
  var R2D = 180 / Math.PI;
  var NO_DATA = 'No open parcel data here';
  var ZOOM_IN = 'Zoom in below 2.5 km to see parcel lines; click anywhere for the parcel.';
  var STATIC_NOTE = 'Parcels and zoning need the live server; this static demo cannot ask.';
  var DOWN = 'The parcel service did not answer; move the map to try again.';
  var COLORS = { parcel: '#ffd54f', zoning: '#4dd0e1', hit: '#ff5252', cover: '#ffd54f' };
  var TYPES = { parcel: 'Land parcel', zoning: 'Zoning district' };
  var LINK_RE = /^https:\/\/[^\s"'<>]+$/;

  var STYLE_CSS = [
    '.cad-row { display: flex; gap: 3px; margin-bottom: 5px; }',
    '.cad-row .mode-btn { flex: 1; font-size: 8px; padding: 3px 2px; }',
    '.cad-status { font-size: 9px; color: var(--hud-text, #ffb000); min-height: 11px;',
    '  line-height: 1.4; }',
    '.cad-attr { font-size: 8px; color: var(--hud-dim, #7a5500); margin-top: 4px;',
    '  line-height: 1.3; opacity: 0.8; }',
    '.cad-card { margin-top: 6px; font-size: 9px; line-height: 1.4; }',
    '.cad-card a { color: #8ab4f8; text-decoration: none; margin-right: 8px; }',
    '.cad-card a:hover { text-decoration: underline; }'
  ].join('\n');

  // ---------------------------------------------------------------------
  // Pure helpers (exported for the tests)

  function isNum(v) { return typeof v === 'number' && isFinite(v); }

  function formatPosition(lat, lon) {
    return Math.abs(lat).toFixed(5) + (lat >= 0 ? ' N, ' : ' S, ') +
      Math.abs(lon).toFixed(5) + (lon >= 0 ? ' E' : ' W');
  }

  // The box asked for: what the camera sees (when Cesium can say), never more
  // than MAX_SPAN_DEG a side, centred on the middle of the view.
  function viewBox(centre, height, rect) {
    if (!centre || !isNum(centre.lat) || !isNum(centre.lon)) return null;
    var cos = Math.max(0.2, Math.cos(centre.lat / R2D));
    var halfLat = Math.min(HALF_CAP_DEG, 0.9 * (isNum(height) ? height : 1000) / 111320);
    var halfLon = Math.min(HALF_CAP_DEG, halfLat / cos);
    var box = { south: centre.lat - halfLat, north: centre.lat + halfLat,
      west: centre.lon - halfLon, east: centre.lon + halfLon };
    if (rect && isNum(rect.south) && isNum(rect.north) && isNum(rect.west) &&
        isNum(rect.east) && rect.west <= rect.east) {
      box.south = Math.max(box.south, rect.south);
      box.north = Math.min(box.north, rect.north);
      box.west = Math.max(box.west, rect.west);
      box.east = Math.min(box.east, rect.east);
    }
    if (box.west < -180) box.west += 360;
    if (box.east > 180) box.east -= 360;
    if (!(box.north > box.south)) return null;
    ['south', 'west', 'north', 'east'].forEach(function (k) {
      box[k] = Math.round(box[k] * 1e5) / 1e5;
    });
    return box;
  }

  function boxQuery(box, kind) {
    return '?south=' + box.south + '&west=' + box.west + '&north=' + box.north +
      '&east=' + box.east + '&kind=' + kind;
  }

  // Ask again when nothing was asked, the kind changed, or the box moved.
  function sameBox(a, b) {
    if (!a || !b) return false;
    return a.south === b.south && a.west === b.west && a.north === b.north && a.east === b.east;
  }

  function safeLink(u) { return typeof u === 'string' && LINK_RE.test(u) ? u : null; }

  // Card rows for a feature: its attributes as published, then where it came from.
  function featureRows(f) {
    var rows = [];
    (f && f.attributes || []).forEach(function (r) {
      if (r && r.length === 2 && r[1] !== null && r[1] !== undefined && r[1] !== '') {
        rows.push([String(r[0]), String(r[1])]);
      }
    });
    if (f && f.withheld) rows.push(['Owner fields', f.withheld + ' left out on purpose']);
    if (f && f.source) rows.push(['Source', String(f.source)]);
    if (f && f.licence) rows.push(['Licence', String(f.licence)]);
    if (f && f.credit) rows.push(['Credit', String(f.credit)]);
    return rows;
  }

  // The card for a /api/cadastre/at answer: the first parcel with the zoning
  // under it, or the zoning alone, or the sentence that says why there is none.
  function lookupCard(d, lat, lon) {
    var where = ['Position', formatPosition(lat, lon)];
    var notes = (d && d.notes || []).map(function (n) { return ['Note', String(n)]; });
    var zoning = (d && d.zoning || []);
    var zoneRows = zoning.map(function (z) {
      return ['Zoning', String(z.title) + ' (' + String(z.source) + ')'];
    });
    var parcel = d && d.parcels && d.parcels[0];
    if (parcel) {
      return { name: String(parcel.title || 'Land parcel'), type: TYPES.parcel,
        rows: [where].concat(zoneRows, featureRows(parcel), notes), feature: parcel };
    }
    if (zoning.length) {
      return { name: String(zoning[0].title || 'Zoning district'), type: TYPES.zoning,
        rows: [where].concat(featureRows(zoning[0]), notes), feature: zoning[0] };
    }
    var msg = d && d.message ? String(d.message) : NO_DATA;
    var rows = [where].concat(notes.filter(function (n) { return n[1] !== msg; }));
    if (!d || !d.covered) {
      rows.push(['Coverage', 'Open parcel layers cover New Zealand, parts of Australia, ' +
        'British Columbia, France, the Netherlands and many US states and cities.']);
    }
    return { name: msg, type: 'Parcel lookup', rows: rows, feature: null };
  }

  // Credits of the sources in an answer, one line.
  function creditLine(sources) {
    var seen = {};
    var parts = [];
    (sources || []).forEach(function (s) {
      var t = String(s.credit || s.name || '') + (s.licence ? ' (' + s.licence + ')' : '');
      if (t && !seen[t]) { seen[t] = 1; parts.push(t); }
    });
    return parts.length ? 'Data: ' + parts.join('; ') + '.' : '';
  }

  // The ring's mean point, for a zoning label.
  function ringCentre(ring) {
    var n = ring.length > 1 ? ring.length - 1 : ring.length;
    var x = 0, y = 0;
    for (var i = 0; i < n; i++) { x += ring[i][0]; y += ring[i][1]; }
    return n ? { lon: x / n, lat: y / n } : null;
  }

  // ---------------------------------------------------------------------
  // DOM helpers

  function el(tag, cls, text) {
    var e = document.createElement(tag);
    if (cls) e.className = cls;
    if (text !== undefined && text !== null) e.textContent = String(text);
    return e;
  }

  function injectStyle() {
    if (document.getElementById && document.getElementById(STYLE_ID)) return;
    var s = el('style');
    s.id = STYLE_ID;
    s.textContent = STYLE_CSS;
    (document.head || document.body).appendChild(s);
  }

  function getJson(api, path) {
    return fetch(api + path).then(function (r) {
      if (!r.ok) {
        return r.json().then(function (b) {
          var err = new Error(b && b.detail ? String(b.detail) : 'HTTP ' + r.status);
          err.status = r.status;
          throw err;
        }, function () { throw new Error('HTTP ' + r.status); });
      }
      return r.json();
    });
  }

  // ---------------------------------------------------------------------
  // The module

  function createModule(ctx) {
    var C = global.Cesium;
    var viewer = ctx.viewer;
    var m = { on: { parcel: false, zoning: false }, last: { parcel: null, zoning: null },
      seq: { parcel: 0, zoning: 0 }, msg: { parcel: '', zoning: '' }, sources: null,
      credits: { parcel: [], zoning: [] }, timer: null, handler: null, lookups: 0 };

    // -- panel ----------------------------------------------------------

    var root = el('div', 'panel');
    root.appendChild(el('h3', null, 'PARCELS AND ZONING'));
    var row = el('div', 'cad-row');
    function toggle(kind, label, title) {
      var b = el('button', 'mode-btn', label);
      b.setAttribute('aria-pressed', 'false');
      b.setAttribute('title', title);
      b.addEventListener('click', function () { setLayer(kind, !m.on[kind]); });
      row.appendChild(b);
      return b;
    }
    m.btn = {
      parcel: toggle('parcel', 'PARCELS', 'Land parcels from official open cadastres; ' +
        'click the ground for one parcel\'s record'),
      zoning: toggle('zoning', 'ZONING', 'Open zoning and planning zones where cities and ' +
        'states publish them')
    };
    var body = el('div', 'panel-body');
    body.appendChild(row);
    m.status = el('div', 'cad-status', '');
    body.appendChild(m.status);
    m.card = el('div', 'cad-card');
    body.appendChild(m.card);
    m.attr = el('div', 'cad-attr', '');
    body.appendChild(m.attr);
    root.appendChild(body);
    m.root = root;

    function setStatus(t) { m.status.textContent = t || ''; }
    function anyOn() { return m.on.parcel || m.on.zoning; }

    function showMessages() {
      var parts = [];
      if (m.on.parcel && m.msg.parcel) parts.push(m.msg.parcel);
      if (m.on.zoning && m.msg.zoning && m.msg.zoning !== m.msg.parcel) parts.push(m.msg.zoning);
      setStatus(parts.join(' '));
      var src = (m.on.parcel ? m.credits.parcel : []).concat(m.on.zoning ? m.credits.zoning : []);
      m.attr.textContent = creditLine(src);
    }

    // -- globe ----------------------------------------------------------

    m.ds = new C.CustomDataSource('sda-cadastre');
    viewer.dataSources.add(m.ds);

    function color(css, a) {
      var c = C.Color.fromCssColorString(css);
      return a === undefined ? c : c.withAlpha(a);
    }

    function clampRef() {
      return C.HeightReference ? C.HeightReference.CLAMP_TO_GROUND : undefined;
    }

    function positions(ring) {
      return ring.map(function (p) { return C.Cartesian3.fromDegrees(p[0], p[1], 0); });
    }

    function clearTag(tag) {
      m.ds.entities.values.slice().forEach(function (e) {
        if (e.sdaTag === tag) m.ds.entities.remove(e);
      });
    }

    function openFeature(f) {
      var card = { name: String(f.title || TYPES[f.kind] || 'Land parcel'),
        type: TYPES[f.kind] || 'Land parcel', rows: featureRows(f) };
      if (typeof ctx.showInfoCard === 'function') ctx.showInfoCard(card);
      showTerms(f);
      return card;
    }

    function showTerms(f) {
      m.card.replaceChildren();
      if (!f) return;
      var link = safeLink(f.terms_url);
      if (link) {
        var a = el('a', null, 'Terms of ' + String(f.source || 'the source'));
        a.setAttribute('href', link);
        a.setAttribute('target', '_blank');
        a.setAttribute('rel', 'noopener noreferrer');
        m.card.appendChild(a);
      }
    }

    function addOutline(tag, f, ring, css, width, idx) {
      var ent = m.ds.entities.add({
        id: 'cad-' + tag + '-' + f.service + '-' + idx,
        name: String(f.title || TYPES[f.kind]),
        polyline: { positions: positions(ring), width: width, material: color(css),
          clampToGround: true },
        properties: { type: TYPES[f.kind] || 'Land parcel', detail_rows: featureRows(f) }
      });
      ent.sdaTag = tag;
      ent.sdaPick = function () { return openFeature(f); };
      return ent;
    }

    function addLabel(tag, f, ring, idx) {
      var c = ringCentre(ring);
      if (!c) return null;
      var lab = { text: String(f.title).slice(0, 24), font: '12px sans-serif',
        fillColor: C.Color.WHITE, outlineColor: C.Color.BLACK, outlineWidth: 2,
        showBackground: true, backgroundColor: color('#004d57', 0.7),
        heightReference: clampRef(), disableDepthTestDistance: Number.POSITIVE_INFINITY };
      if (C.LabelStyle) lab.style = C.LabelStyle.FILL_AND_OUTLINE;
      if (C.DistanceDisplayCondition) {
        lab.distanceDisplayCondition = new C.DistanceDisplayCondition(0, LABEL_ALT_M);
      }
      var ent = m.ds.entities.add({
        id: 'cad-' + tag + '-label-' + f.service + '-' + idx,
        name: String(f.title), position: C.Cartesian3.fromDegrees(c.lon, c.lat, 0), label: lab,
        properties: { type: TYPES[f.kind] || 'Zoning district', detail_rows: featureRows(f) }
      });
      ent.sdaTag = tag;
      ent.sdaPick = function () { return openFeature(f); };
      return ent;
    }

    function draw(kind, features) {
      clearTag(kind);
      var n = 0;
      features.forEach(function (f) {
        (f.polygons || []).forEach(function (poly) {
          (poly || []).forEach(function (ring, ri) {
            if (!ring || ring.length < 4) return;
            addOutline(kind, f, ring, COLORS[kind], kind === 'zoning' ? 3 : 2, n++);
            if (kind === 'zoning' && ri === 0) addLabel(kind, f, ring, n);
          });
        });
      });
      try { viewer.scene.requestRender(); } catch (e) { /* keep going */ }
    }

    // Coverage boxes, drawn when the camera is too high for lines.
    function drawCoverage() {
      clearTag('cover');
      if (!m.sources || !anyOn()) return;
      m.sources.forEach(function (s) {
        if (!m.on[s.kind]) return;
        (s.bboxes || []).forEach(function (b, i) {
          var w = b[0], so = b[1], e = b[2], n = b[3];
          var ring = [[w, so], [e, so], [e, n], [w, n], [w, so]];
          var rows = [['Region', s.region], ['Licence', s.licence], ['Credit', s.credit]];
          if (s.needs_key && !s.available) {
            rows.push(['Key', 'Needs the free key ' + s.needs_key + ' on the server']);
          }
          var opts = {
            id: 'cad-cover-' + s.id + '-' + i,
            name: String(s.name),
            polyline: { positions: positions(ring), width: 2, clampToGround: true,
              material: color(s.kind === 'zoning' ? COLORS.zoning : COLORS.cover, 0.6) },
            properties: { type: s.kind === 'zoning' ? 'Open zoning coverage'
              : 'Open parcel coverage', detail_rows: rows }
          };
          if (C.DistanceDisplayCondition) {
            opts.polyline.distanceDisplayCondition =
              new C.DistanceDisplayCondition(VIEW_ALT_M, Number.MAX_VALUE);
          }
          var ent = m.ds.entities.add(opts);
          ent.sdaTag = 'cover';
          ent.sdaPick = function () {
            var card = { name: String(s.name), type: opts.properties.type, rows: rows };
            if (typeof ctx.showInfoCard === 'function') ctx.showInfoCard(card);
            showTerms({ terms_url: s.terms_url, source: s.name });
            return card;
          };
        });
      });
    }

    function loadSources() {
      if (m.sources) return Promise.resolve(m.sources);
      return getJson(ctx.api || '', '/api/cadastre/sources').then(function (d) {
        m.sources = (d && d.sources) || [];
        return m.sources;
      }, function () { m.sources = null; return []; });
    }

    // -- the view -------------------------------------------------------

    function centre() {
      var camera = viewer.camera;
      var c = camera.positionCartographic;
      if (!c || !isNum(c.height)) return null;
      var cv = viewer.scene.canvas;
      if (cv && typeof camera.pickEllipsoid === 'function' && C.Cartesian2) {
        try {
          var hit = camera.pickEllipsoid(new C.Cartesian2((cv.clientWidth || cv.width) / 2,
            (cv.clientHeight || cv.height) / 2));
          if (hit) {
            var g = C.Cartographic.fromCartesian(hit);
            if (g) return { lat: g.latitude * R2D, lon: g.longitude * R2D, height: c.height };
          }
        } catch (err) { /* fall through */ }
      }
      return { lat: c.latitude * R2D, lon: c.longitude * R2D, height: c.height };
    }

    function viewRect() {
      var camera = viewer.camera;
      if (typeof camera.computeViewRectangle !== 'function') return null;
      try {
        var r = camera.computeViewRectangle();
        return r ? { south: r.south * R2D, north: r.north * R2D, west: r.west * R2D,
          east: r.east * R2D } : null;
      } catch (e) { return null; }
    }

    function fetchKind(kind, box) {
      var seq = ++m.seq[kind];
      m.last[kind] = box;
      return getJson(ctx.api || '', '/api/cadastre/view' + boxQuery(box, kind)).then(function (d) {
        if (seq !== m.seq[kind] || !m.on[kind]) return;
        var feats = (d && d.features) || [];
        draw(kind, feats);
        m.credits[kind] = (d && d.sources) || [];
        var notes = (d && d.notes) || [];
        if (d && d.message) m.msg[kind] = String(d.message) + '.';
        else if (feats.length) {
          m.msg[kind] = feats.length + (kind === 'zoning' ? ' zoning areas' : ' parcels') +
            ' in view.' + (notes.length ? ' ' + notes.join(' ') : '');
        } else {
          m.msg[kind] = (notes.length ? notes.join(' ') : 'No ' +
            (kind === 'zoning' ? 'zoning' : 'parcels') + ' in view.');
        }
        if (notes.length && !feats.length) m.last[kind] = null;
        showMessages();
      }, function (err) {
        if (seq !== m.seq[kind]) return;
        m.last[kind] = null;
        m.msg[kind] = ctx.isStatic ? STATIC_NOTE : (err && err.status === 400 ? ZOOM_IN : DOWN);
        showMessages();
      });
    }

    function refresh(force) {
      if (!anyOn()) return Promise.resolve();
      if (ctx.isStatic) { setStatus(STATIC_NOTE); return Promise.resolve(); }
      var c = centre();
      if (!c) return Promise.resolve();
      if (c.height > VIEW_ALT_M) {
        ['parcel', 'zoning'].forEach(function (k) {
          clearTag(k); m.last[k] = null; m.msg[k] = '';
        });
        return loadSources().then(function () {
          drawCoverage();
          setStatus(ZOOM_IN);
          m.attr.textContent = 'Outlined: the areas with open parcel or zoning data.';
        });
      }
      clearTag('cover');
      var box = viewBox(c, c.height, viewRect());
      if (!box) return Promise.resolve();
      var tasks = [];
      ['parcel', 'zoning'].forEach(function (k) {
        if (!m.on[k]) { clearTag(k); return; }
        if (force || !sameBox(m.last[k], box)) tasks.push(fetchKind(k, box));
      });
      if (!tasks.length) showMessages();
      return Promise.all(tasks);
    }

    function scheduleRefresh() {
      if (!anyOn()) return;
      if (m.timer) global.clearTimeout(m.timer);
      m.timer = global.setTimeout(function () { m.timer = null; refresh(false); },
        MOVE_DEBOUNCE_MS);
    }

    viewer.camera.moveEnd.addEventListener(scheduleRefresh);

    // -- clicks on the ground ------------------------------------------

    function lookupAt(lat, lon) {
      if (ctx.isStatic) { setStatus(STATIC_NOTE); return Promise.resolve(null); }
      var seq = ++m.lookups;
      setStatus('Looking up the parcel at ' + formatPosition(lat, lon) + '...');
      return getJson(ctx.api || '', '/api/cadastre/at?lat=' + lat.toFixed(6) + '&lon=' +
        lon.toFixed(6)).then(function (d) {
        if (seq !== m.lookups) return null;
        var card = lookupCard(d, lat, lon);
        clearTag('hit');
        var f = card.feature;
        if (f) {
          (f.polygons || []).forEach(function (poly, pi) {
            (poly || []).forEach(function (ring, ri) {
              if (ring && ring.length >= 4) {
                addOutline('hit', f, ring, COLORS.hit, 4, pi + '-' + ri);
              }
            });
          });
        }
        if (typeof ctx.showInfoCard === 'function') {
          ctx.showInfoCard({ name: card.name, type: card.type, rows: card.rows });
        }
        showTerms(f);
        m.attr.textContent = creditLine((d && d.sources) || []);
        setStatus(f ? 'Parcel record opened.' : card.name);
        return card;
      }, function () {
        if (seq !== m.lookups) return null;
        setStatus(DOWN);
        return null;
      });
    }

    function onGlobeClick(click) {
      if (!anyOn() || ctx.isStatic) return null;
      if (global.SDAMapTools && typeof global.SDAMapTools.isActive === 'function' &&
          global.SDAMapTools.isActive()) return null;
      var picked = null;
      try { picked = viewer.scene.pick(click.position); } catch (e) { picked = null; }
      if (picked && picked.id) return null; // something drawn owns this click
      var hit = null;
      try {
        hit = viewer.camera.pickEllipsoid(click.position, viewer.scene.globe.ellipsoid);
      } catch (e) { hit = null; }
      if (!hit) return null;
      var g = C.Cartographic.fromCartesian(hit);
      return lookupAt(g.latitude * R2D, g.longitude * R2D);
    }

    function wireClicks() {
      if (m.handler || !C.ScreenSpaceEventHandler || !C.ScreenSpaceEventType) return;
      try {
        m.handler = new C.ScreenSpaceEventHandler(viewer.scene.canvas);
        m.handler.setInputAction(onGlobeClick, C.ScreenSpaceEventType.LEFT_CLICK);
      } catch (e) { m.handler = null; }
    }

    function setLayer(kind, on) {
      on = !!on;
      m.on[kind] = on;
      m.btn[kind].setAttribute('aria-pressed', on ? 'true' : 'false');
      if (m.btn[kind].classList) m.btn[kind].classList.toggle('active', on);
      if (!on) {
        clearTag(kind);
        m.last[kind] = null;
        m.msg[kind] = '';
        m.seq[kind]++;
        if (!anyOn()) { clearTag('cover'); clearTag('hit'); setStatus(''); m.attr.textContent = ''; }
        else drawCoverage();
        showMessages();
        return Promise.resolve();
      }
      wireClicks();
      if (typeof ctx.addIntelItem === 'function') {
        ctx.addIntelItem((kind === 'zoning' ? 'Zoning' : 'Parcels') + ' layer on');
      }
      return refresh(true);
    }

    m.setLayer = setLayer;
    m.refresh = refresh;
    m.lookupAt = lookupAt;
    m.onGlobeClick = onGlobeClick;
    return m;
  }

  var current = null;

  function init(ctx) {
    try {
      if (!ctx || !ctx.mount || typeof ctx.mount.appendChild !== 'function') return false;
      if (!ctx.viewer || !global.Cesium) return false;
      injectStyle();
      current = createModule(ctx);
      ctx.mount.appendChild(current.root);
      return true;
    } catch (err) {
      return false;
    }
  }

  global.SDACadastre = {
    init: init,
    setEnabled: function (on) { return current ? current.setLayer('parcel', on) : null; },
    setZoning: function (on) { return current ? current.setLayer('zoning', on) : null; },
    isEnabled: function () { return !!(current && current.on.parcel); },
    lookupAt: function (lat, lon) { return current ? current.lookupAt(lat, lon) : null; },
    refresh: function () { return current ? current.refresh(true) : null; },
    _state: function () { return current; },
    NO_DATA: NO_DATA,
    VIEW_ALT_M: VIEW_ALT_M,
    MAX_SPAN_DEG: MAX_SPAN_DEG,
    viewBox: viewBox,
    sameBox: sameBox,
    featureRows: featureRows,
    lookupCard: lookupCard,
    creditLine: creditLine,
    ringCentre: ringCentre,
    safeLink: safeLink,
    formatPosition: formatPosition
  };
})(typeof window !== 'undefined' ? window : this);
