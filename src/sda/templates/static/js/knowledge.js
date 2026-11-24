// Wikipedia articles and Wikimedia Commons photos on the globe, and I'm Feeling Lucky.
//
// Google Earth's knowledge layers, from free sources through the server
// (sda/knowledge.py, routes/knowledge.py):
//
//   GET /api/wiki/nearby?lat=&lon=&radius_m=   geotagged articles near the view (W pins)
//   GET /api/wiki/photos?lat=&lon=&radius_m=   Commons photos near the view (camera pins)
//   GET /api/wiki/summary?title=               the article card: extract, picture, link
//   GET /api/lucky                             a random geotagged article to fly to
//
// Pins are drawn only below 50 km, for the point at the centre of the view and
// a radius that follows the camera height (1 to 10 km). Articles that share one
// position (a city's default coordinate) are spread in a small ring so each can
// be clicked. Every pin says what it is: it carries a name, properties.type and
// detail_rows, and an sdaPick that opens the card through ctx.showInfoCard, to
// which the picture, the extract and the link are added under the rows.
//
// No text is ever set as HTML; picture and link URLs must be Wikimedia's own.

(function (global) {
  'use strict';

  var PANEL_TITLE = 'Wikipedia and photos';
  var STYLE_ID = 'sda-knowledge-style';
  var MAX_ALT_M = 50000;
  var MIN_RADIUS_M = 1000;
  var MAX_RADIUS_M = 10000;
  var MOVE_DEBOUNCE_MS = 400;
  var LUCKY_ALT_M = 2500;
  var LABEL_ALT_M = 3000;
  var LABEL_MAX = 10;
  var SPREAD_DEG = 0.00035;
  var R2D = 180 / Math.PI;
  var ATTRIBUTION = 'Articles: Wikipedia contributors (CC BY-SA 4.0). Photos: Wikimedia ' +
    'Commons, each under the licence named on its card.';
  var ZOOM_IN = 'Zoom in below 50 km to see Wikipedia articles and photos here.';
  var STATIC_NOTE = 'Wikipedia and photos need the live server; this static demo cannot ask.';
  var LUCKY_DOWN = 'I\'m Feeling Lucky could not reach the server; try again in a moment.';

  // Wikipedia coordinate types that name an area or an event rather than a
  // thing to look at; their pins stay but their names are labelled last.
  // The list follows gods-eye-view-free (MIT), server/providers/places/keyless.js.
  var AREA_KINDS = ['country', 'satellite', 'state', 'adm1st', 'adm2nd', 'adm3rd', 'city',
    'isle', 'waterbody', 'mountain', 'forest', 'glacier', 'event'];
  var KIND_NAMES = { landmark: 'Landmark', city: 'City or town', edu: 'School or university',
    event: 'Event', adm1st: 'Region', adm2nd: 'District', adm3rd: 'Area', railwaystation:
    'Railway station', airport: 'Airport', waterbody: 'Water', mountain: 'Mountain',
    isle: 'Island', river: 'River', camera: 'Viewpoint', country: 'Country', state: 'State',
    forest: 'Forest', glacier: 'Glacier', pass: 'Mountain pass' };
  // Titles of events rather than places (most event articles carry no type).
  var EVENT_TITLE = new RegExp('\\b(19|20)\\d{2}\\b|\\b(attack|bombing|shooting|disaster|' +
    'crash|riot|protest|election|massacre|incident)\\b|\\(disambiguation\\)', 'i');

  var IMAGE_RE = /^https:\/\/(upload|thumb)\.wikimedia\.org\//;
  var LINK_RE = /^https:\/\/(en\.wikipedia|commons\.wikimedia)\.org\//;

  function svgUri(svg) { return 'data:image/svg+xml;charset=utf-8,' + encodeURIComponent(svg); }

  // A white disc with a serif W for articles; a blue disc with a camera for photos.
  var PINS = {
    wiki: svgUri('<svg xmlns="http://www.w3.org/2000/svg" width="28" height="28">' +
      '<circle cx="14" cy="14" r="12" fill="#ffffff" stroke="#202122" stroke-width="2"/>' +
      '<text x="14" y="19.5" font-family="Georgia,Times,serif" font-size="15" ' +
      'text-anchor="middle" fill="#202122">W</text></svg>'),
    photo: svgUri('<svg xmlns="http://www.w3.org/2000/svg" width="28" height="28">' +
      '<circle cx="14" cy="14" r="12" fill="#3366cc" stroke="#ffffff" stroke-width="2"/>' +
      '<rect x="7" y="10" width="14" height="10" rx="2" fill="#ffffff"/>' +
      '<rect x="11" y="8" width="6" height="3" rx="1" fill="#ffffff"/>' +
      '<circle cx="14" cy="15" r="3" fill="#3366cc"/></svg>'),
    lucky: svgUri('<svg xmlns="http://www.w3.org/2000/svg" width="34" height="34">' +
      '<circle cx="17" cy="17" r="15" fill="#fbbc04" stroke="#202122" stroke-width="2"/>' +
      '<text x="17" y="23" font-family="Georgia,Times,serif" font-size="18" ' +
      'text-anchor="middle" fill="#202122">W</text></svg>')
  };

  var STYLE_CSS = [
    '.kn-row { display: flex; gap: 3px; margin-bottom: 5px; }',
    '.kn-row .mode-btn { flex: 1; font-size: 8px; padding: 3px 2px; }',
    '.kn-lucky { width: 100%; font-size: 9px; padding: 4px 2px; margin-bottom: 5px; }',
    '.kn-status { font-size: 9px; color: var(--hud-text, #ffb000); min-height: 11px;',
    '  line-height: 1.4; }',
    '.kn-attr { font-size: 8px; color: var(--hud-dim, #7a5500); margin-top: 4px;',
    '  line-height: 1.3; opacity: 0.8; }',
    '.kn-card { margin-top: 6px; font-size: 10px; line-height: 1.45;',
    '  color: var(--hud-text, #e8e8e8); }',
    '.kn-card img { display: block; width: 100%; max-height: 190px; object-fit: cover;',
    '  border: 1px solid rgba(255,255,255,0.15); margin-bottom: 5px; cursor: pointer; }',
    '.kn-desc { font-style: italic; opacity: 0.8; margin-bottom: 3px; }',
    '.kn-extract { margin-bottom: 4px; max-height: 160px; overflow-y: auto; }',
    '.kn-card a { color: #8ab4f8; text-decoration: none; margin-right: 8px; }',
    '.kn-card a:hover { text-decoration: underline; }',
    '.kn-credit { font-size: 8px; opacity: 0.65; margin-top: 3px; }'
  ].join('\n');

  // ---------------------------------------------------------------------
  // Pure helpers (exported for the tests)

  function isNum(v) { return typeof v === 'number' && isFinite(v); }

  // Radius asked for at a camera height: the height itself, 1 to 10 km, in 100 m steps.
  function radiusForHeight(h) {
    if (!isNum(h)) return MAX_RADIUS_M;
    var r = Math.round(h / 100) * 100;
    return Math.max(MIN_RADIUS_M, Math.min(MAX_RADIUS_M, r));
  }

  function distanceM(a, b) {
    var p1 = a.lat / R2D, p2 = b.lat / R2D;
    var dp = p2 - p1, dl = (b.lon - a.lon) / R2D;
    var h = Math.sin(dp / 2) * Math.sin(dp / 2) +
      Math.cos(p1) * Math.cos(p2) * Math.sin(dl / 2) * Math.sin(dl / 2);
    return 2 * 6371000 * Math.asin(Math.min(1, Math.sqrt(h)));
  }

  // Ask again when nothing was asked yet, the radius changed, or the centre
  // moved by more than a third of the radius.
  function needsFetch(last, view) {
    if (!last) return true;
    if (last.radius !== view.radius) return true;
    return distanceM(last, view) > view.radius / 3;
  }

  // Rows that share a position are placed in a ring around it so each can be
  // clicked; every row gets plat/plon (where the pin goes) and shared (how many
  // rows sit at that position).
  function spread(rows) {
    var groups = {};
    var order = [];
    rows.forEach(function (r) {
      var key = r.lat.toFixed(4) + ',' + r.lon.toFixed(4);
      if (!groups[key]) { groups[key] = []; order.push(key); }
      groups[key].push(r);
    });
    var out = [];
    order.forEach(function (key) {
      var g = groups[key];
      g.forEach(function (r, i) {
        var copy = {};
        Object.keys(r).forEach(function (k) { copy[k] = r[k]; });
        copy.shared = g.length;
        if (g.length === 1) {
          copy.plat = r.lat; copy.plon = r.lon;
        } else {
          var ring = SPREAD_DEG * (1 + Math.floor(i / 8));
          var ang = 2 * Math.PI * (i % 8) / Math.min(8, g.length);
          var cosLat = Math.max(0.05, Math.cos(r.lat / R2D));
          copy.plat = r.lat + ring * Math.sin(ang);
          copy.plon = r.lon + ring * Math.cos(ang) / cosLat;
        }
        out.push(copy);
      });
    });
    return out;
  }

  // Indexes of the rows to label: things to look at before areas and events,
  // nearest first within each, at most LABEL_MAX.
  function labelPicks(rows) {
    var idx = rows.map(function (r, i) { return i; });
    function rank(r) {
      return AREA_KINDS.indexOf(String(r.kind || '')) >= 0 ||
        EVENT_TITLE.test(String(r.title || '')) ? 1 : 0;
    }
    idx.sort(function (a, b) { return (rank(rows[a]) - rank(rows[b])) || (a - b); });
    var out = {};
    idx.slice(0, LABEL_MAX).forEach(function (i) { out[i] = true; });
    return out;
  }

  function formatDistance(m) {
    if (!isNum(m)) return '';
    if (m < 1000) return Math.round(m) + ' m';
    return (m / 1000).toFixed(m < 10000 ? 1 : 0) + ' km';
  }

  function formatPosition(lat, lon) {
    return Math.abs(lat).toFixed(4) + (lat >= 0 ? ' N, ' : ' S, ') +
      Math.abs(lon).toFixed(4) + (lon >= 0 ? ' E' : ' W');
  }

  function safeImage(u) { return typeof u === 'string' && IMAGE_RE.test(u) ? u : null; }
  function safeLink(u) { return typeof u === 'string' && LINK_RE.test(u) ? u : null; }

  function articleRows(a) {
    var rows = [];
    if (a.kind) rows.push(['KIND', KIND_NAMES[a.kind] || String(a.kind)]);
    if (isNum(a.dist_m)) rows.push(['DISTANCE', formatDistance(a.dist_m) + ' from the view centre']);
    if (isNum(a.lat) && isNum(a.lon)) rows.push(['POSITION', formatPosition(a.lat, a.lon)]);
    if (a.shared > 1) {
      rows.push(['SHARED', a.shared + ' articles give this same point; pins spread to click']);
    }
    rows.push(['SOURCE', 'Wikipedia (CC BY-SA 4.0)']);
    return rows;
  }

  function photoRows(p) {
    var rows = [];
    if (p.taken) rows.push(['TAKEN', p.taken]);
    if (p.author) rows.push(['BY', p.author]);
    rows.push(['LICENCE', p.license || 'see the file page']);
    if (isNum(p.dist_m)) rows.push(['DISTANCE', formatDistance(p.dist_m) + ' from the view centre']);
    if (isNum(p.lat) && isNum(p.lon)) rows.push(['POSITION', formatPosition(p.lat, p.lon)]);
    rows.push(['SOURCE', 'Wikimedia Commons']);
    return rows;
  }

  // ---------------------------------------------------------------------
  // DOM helpers

  function el(tag, className, text) {
    var node = global.document.createElement(tag);
    if (className) node.className = className;
    if (text != null) node.textContent = text;
    return node;
  }

  function button(className, text, title) {
    var node = el('button', className, text);
    node.setAttribute('type', 'button');
    if (title) node.setAttribute('title', title);
    return node;
  }

  function link(href, text) {
    var a = el('a', null, text);
    a.setAttribute('href', href);
    a.setAttribute('target', '_blank');
    a.setAttribute('rel', 'noopener noreferrer');
    return a;
  }

  function injectStyle() {
    var doc = global.document;
    if (doc.getElementById(STYLE_ID)) return;
    var style = doc.createElement('style');
    style.id = STYLE_ID;
    style.textContent = STYLE_CSS;
    doc.head.appendChild(style);
  }

  // ---------------------------------------------------------------------
  // The module

  function createModule(ctx) {
    var C = global.Cesium;
    var viewer = ctx.viewer;
    var api = ctx.api || '';
    var m = {
      on: { wiki: false, photos: false }, last: { wiki: null, photos: null },
      seq: { wiki: 0, photos: 0 }, msg: { wiki: '', photos: '' },
      rows: { wiki: [], photos: [] }, timer: null, cardSeq: 0, luckyBusy: false,
      lucky: null, view: null
    };

    function note(msg) { try { ctx.addIntelItem(msg); } catch (e) { /* keep going */ } }

    function getJson(path) {
      if (ctx.isStatic) return Promise.reject(new Error('static build'));
      return global.fetch(api + path).then(function (r) {
        if (!r.ok) throw new Error('HTTP ' + r.status);
        return r.json();
      });
    }

    // -- panel ----------------------------------------------------------

    m.root = el('div', 'panel');
    var head = el('h3', null, PANEL_TITLE);
    var body = el('div', 'panel-body');
    var row = el('div', 'kn-row');
    m.wikiBtn = button('mode-btn', 'WIKIPEDIA', 'Wikipedia articles near the view (below 50 km)');
    m.photoBtn = button('mode-btn', 'PHOTOS', 'Wikimedia Commons photos near the view');
    m.wikiBtn.setAttribute('aria-pressed', 'false');
    m.photoBtn.setAttribute('aria-pressed', 'false');
    row.appendChild(m.wikiBtn);
    row.appendChild(m.photoBtn);
    m.luckyBtn = button('mode-btn kn-lucky', 'I\'M FEELING LUCKY',
      'Fly to a random place that has a Wikipedia article');
    m.status = el('div', 'kn-status', 'Turn on Wikipedia or Photos, or try your luck.');
    m.status.setAttribute('role', 'status');
    m.attr = el('div', 'kn-attr', ATTRIBUTION);
    [row, m.luckyBtn, m.status, m.attr].forEach(function (n) { body.appendChild(n); });
    m.root.appendChild(head);
    m.root.appendChild(body);
    head.addEventListener('click', function (e) {
      try { e.stopImmediatePropagation(); } catch (err) { /* keep going */ }
      m.root.classList.toggle('collapsed');
    });
    m.wikiBtn.addEventListener('click', function () { setLayer('wiki', !m.on.wiki); });
    m.photoBtn.addEventListener('click', function () { setLayer('photos', !m.on.photos); });
    m.luckyBtn.addEventListener('click', function () { lucky(); });

    function setStatus(text) { m.status.textContent = text; }

    function showMessages() {
      var parts = [];
      if (m.on.wiki && m.msg.wiki) parts.push(m.msg.wiki);
      if (m.on.photos && m.msg.photos) parts.push(m.msg.photos);
      if (parts.length) setStatus(parts.join(' '));
      else if (!m.on.wiki && !m.on.photos) setStatus('Turn on Wikipedia or Photos, or try your luck.');
    }

    // -- globe ----------------------------------------------------------

    m.ds = new C.CustomDataSource('sda-knowledge');
    viewer.dataSources.add(m.ds);

    function clampRef() {
      return C.HeightReference ? C.HeightReference.CLAMP_TO_GROUND : undefined;
    }

    function labelFor(text) {
      var lab = {
        text: text.length > 40 ? text.slice(0, 38) + '...' : text,
        font: '12px sans-serif',
        fillColor: C.Color.WHITE,
        outlineColor: C.Color.BLACK,
        outlineWidth: 2,
        showBackground: true,
        backgroundColor: C.Color.BLACK.withAlpha(0.55),
        pixelOffset: new C.Cartesian2(0, -27),
        heightReference: clampRef(),
        disableDepthTestDistance: Number.POSITIVE_INFINITY
      };
      if (C.LabelStyle) lab.style = C.LabelStyle.FILL_AND_OUTLINE;
      if (C.DistanceDisplayCondition) {
        lab.distanceDisplayCondition = new C.DistanceDisplayCondition(0, LABEL_ALT_M);
      }
      return lab;
    }

    function addPin(kind, r, rows, label, pick, image, size) {
      var opts = {
        id: 'kn-' + kind + '-' + (r.pageid != null ? r.pageid : r.title) + '-' +
          r.plat.toFixed(5) + ',' + r.plon.toFixed(5),
        name: r.title,
        position: C.Cartesian3.fromDegrees(r.plon, r.plat, 0),
        billboard: {
          image: image, width: size, height: size,
          heightReference: clampRef(),
          disableDepthTestDistance: Number.POSITIVE_INFINITY
        },
        properties: {
          type: kind === 'photos' ? 'Photo (Wikimedia Commons)' : 'Wikipedia article',
          detail_rows: rows
        }
      };
      if (C.VerticalOrigin) opts.billboard.verticalOrigin = C.VerticalOrigin.BOTTOM;
      if (label) opts.label = labelFor(r.title);
      var ent = m.ds.entities.add(opts);
      ent.sdaKind = kind;
      ent.sdaPick = pick;
      return ent;
    }

    function clearKind(kind) {
      m.ds.entities.values.slice().forEach(function (e) {
        if (e.sdaKind === kind) m.ds.entities.remove(e);
      });
    }

    function draw(kind) {
      clearKind(kind);
      if (!m.on[kind]) return;
      var placed = spread(m.rows[kind]);
      var labelled = kind === 'wiki' ? labelPicks(placed) : {};
      placed.forEach(function (r, i) {
        if (kind === 'wiki') {
          addPin('wiki', r, articleRows(r), !!labelled[i],
            function () { openArticle(r); }, PINS.wiki, 22);
        } else {
          addPin('photos', r, photoRows(r), false,
            function () { openPhoto(r); }, PINS.photo, 22);
        }
      });
      requestRender();
    }

    function requestRender() {
      try { viewer.scene.requestRender(); } catch (e) { /* keep going */ }
    }

    // -- the view -------------------------------------------------------

    function view() {
      var camera = viewer.camera;
      var c = camera.positionCartographic;
      if (!c || !isNum(c.height)) return null;
      var centre = null;
      var cv = viewer.scene.canvas;
      if (cv && typeof camera.pickEllipsoid === 'function' && C.Cartesian2) {
        try {
          var hit = camera.pickEllipsoid(new C.Cartesian2((cv.clientWidth || cv.width) / 2,
            (cv.clientHeight || cv.height) / 2));
          if (hit) {
            var g = C.Cartographic.fromCartesian(hit);
            if (g) centre = { lat: g.latitude * R2D, lon: g.longitude * R2D };
          }
        } catch (err) { centre = null; }
      }
      if (!centre) centre = { lat: c.latitude * R2D, lon: c.longitude * R2D };
      return { lat: centre.lat, lon: centre.lon, height: c.height,
        radius: radiusForHeight(c.height) };
    }

    function query(v) {
      return '?lat=' + v.lat.toFixed(4) + '&lon=' + v.lon.toFixed(4) + '&radius_m=' + v.radius;
    }

    function fetchKind(kind, v) {
      var seq = ++m.seq[kind];
      m.last[kind] = { lat: v.lat, lon: v.lon, radius: v.radius };
      var path = kind === 'wiki' ? '/api/wiki/nearby' : '/api/wiki/photos';
      return getJson(path + query(v)).then(function (d) {
        if (seq !== m.seq[kind] || !m.on[kind]) return;
        var list = (kind === 'wiki' ? d.articles : d.photos) || [];
        m.rows[kind] = list.filter(function (r) { return isNum(r.lat) && isNum(r.lon); });
        if (d.error) {
          m.msg[kind] = String(d.error);
          m.last[kind] = null; // ask again on the next move
        } else {
          var n = m.rows[kind].length;
          var noun = kind === 'wiki' ? (n === 1 ? 'article' : 'articles')
            : (n === 1 ? 'photo' : 'photos');
          m.msg[kind] = n
            ? n + ' ' + noun + ' within ' + formatDistance(v.radius) + '.'
            : 'No geotagged ' + noun + ' within ' + formatDistance(v.radius) + '.';
        }
        draw(kind);
        showMessages();
      }, function (err) {
        if (seq !== m.seq[kind]) return;
        m.last[kind] = null;
        m.msg[kind] = ctx.isStatic ? STATIC_NOTE : (kind === 'wiki' ? 'Wikipedia' : 'Photos') +
          ' did not load (' + (err && err.message || 'no answer') + '); move the map to try again.';
        showMessages();
      });
    }

    function refresh(force) {
      var v = view();
      m.view = v;
      var tasks = [];
      if (!v) return Promise.resolve();
      if (v.height > MAX_ALT_M) {
        ['wiki', 'photos'].forEach(function (k) {
          m.rows[k] = []; m.last[k] = null; m.msg[k] = ''; clearKind(k);
        });
        if (m.on.wiki || m.on.photos) setStatus(ZOOM_IN);
        return Promise.resolve();
      }
      ['wiki', 'photos'].forEach(function (k) {
        if (m.on[k] && (force || needsFetch(m.last[k], v))) tasks.push(fetchKind(k, v));
      });
      if (!tasks.length) showMessages();
      return Promise.all(tasks);
    }

    function scheduleRefresh() {
      if (!m.on.wiki && !m.on.photos) return;
      if (m.timer) global.clearTimeout(m.timer);
      m.timer = global.setTimeout(function () { m.timer = null; refresh(false); },
        MOVE_DEBOUNCE_MS);
    }

    viewer.camera.moveEnd.addEventListener(scheduleRefresh);

    function setLayer(kind, on) {
      on = !!on;
      m.on[kind] = on;
      var btn = kind === 'wiki' ? m.wikiBtn : m.photoBtn;
      btn.classList.toggle('active', on);
      btn.setAttribute('aria-pressed', on ? 'true' : 'false');
      if (!on) {
        m.seq[kind]++;
        m.rows[kind] = []; m.last[kind] = null; m.msg[kind] = '';
        clearKind(kind);
        showMessages();
        return Promise.resolve();
      }
      if (ctx.isStatic) { setStatus(STATIC_NOTE); return Promise.resolve(); }
      note((kind === 'wiki' ? 'Wikipedia articles' : 'Commons photos') + ' layer on');
      return refresh(false);
    }

    // -- cards ----------------------------------------------------------

    // Open the card with its rows, then add a block under them for the
    // picture, the extract and the links. The block fills in place when the
    // summary arrives; if another card has opened since, it is detached and
    // filling it shows nothing.
    function cardBlock(card) {
      var seq = ++m.cardSeq;
      if (typeof ctx.showInfoCard === 'function') ctx.showInfoCard(card);
      var block = el('div', 'kn-card');
      var info = global.document.getElementById('entity-info');
      if (info) info.appendChild(block);
      return { el: block, seq: seq };
    }

    function fillArticle(block, s, fallbackTitle) {
      block.replaceChildren();
      var img = safeImage(s.thumb_url);
      var page = safeLink(s.page_url);
      if (img) {
        var pic = el('img');
        pic.setAttribute('src', img);
        pic.setAttribute('alt', String(s.title || fallbackTitle || 'Article picture'));
        pic.setAttribute('loading', 'lazy');
        if (page) pic.addEventListener('click', function () { global.open(page, '_blank', 'noopener'); });
        block.appendChild(pic);
      }
      if (s.description) block.appendChild(el('div', 'kn-desc', String(s.description)));
      if (s.extract) block.appendChild(el('div', 'kn-extract', String(s.extract)));
      else if (s.error) block.appendChild(el('div', 'kn-extract', String(s.error)));
      if (s.note) block.appendChild(el('div', 'kn-extract', String(s.note)));
      var links = el('div');
      if (page) links.appendChild(link(page, 'Read on Wikipedia'));
      if (links.children.length) block.appendChild(links);
      block.appendChild(el('div', 'kn-credit',
        'Text: Wikipedia contributors, CC BY-SA 4.0' + (img ? '; picture via Wikimedia Commons' : '')));
    }

    function openArticle(a, preloaded) {
      var b = cardBlock({ name: a.title, type: 'Wikipedia article', rows: articleRows(a) });
      if (preloaded) { fillArticle(b.el, preloaded, a.title); return Promise.resolve(); }
      b.el.appendChild(el('div', 'kn-extract', 'Loading the article...'));
      return getJson('/api/wiki/summary?title=' + encodeURIComponent(a.title)).then(function (s) {
        if (b.seq === m.cardSeq) fillArticle(b.el, s, a.title);
      }, function () {
        if (b.seq !== m.cardSeq) return;
        fillArticle(b.el, { title: a.title, error: 'The article summary did not load.',
          page_url: 'https://en.wikipedia.org/wiki/' + encodeURIComponent(a.title.replace(/ /g, '_')) },
          a.title);
      });
    }

    function openPhoto(p) {
      var b = cardBlock({ name: p.title, type: 'Photo (Wikimedia Commons)', rows: photoRows(p) });
      var img = safeImage(p.thumb_url);
      var page = safeLink(p.page_url);
      if (img) {
        var pic = el('img');
        pic.setAttribute('src', img);
        pic.setAttribute('alt', String(p.title));
        if (page) pic.addEventListener('click', function () { global.open(page, '_blank', 'noopener'); });
        b.el.appendChild(pic);
      }
      if (p.description) b.el.appendChild(el('div', 'kn-extract', String(p.description)));
      if (page) {
        var links = el('div');
        links.appendChild(link(page, 'Open on Wikimedia Commons'));
        b.el.appendChild(links);
      }
      b.el.appendChild(el('div', 'kn-credit', 'Photo: ' + (p.author || 'see the file page') +
        ', ' + (p.license || 'licence on the file page') + ', via Wikimedia Commons'));
    }

    // -- I'm Feeling Lucky ----------------------------------------------

    function lucky() {
      if (m.luckyBusy) return Promise.resolve(null);
      if (ctx.isStatic) { setStatus(STATIC_NOTE); return Promise.resolve(null); }
      m.luckyBusy = true;
      m.luckyBtn.setAttribute('disabled', 'disabled');
      setStatus('Finding somewhere...');
      return getJson('/api/lucky').then(function (d) {
        m.luckyBusy = false;
        m.luckyBtn.removeAttribute('disabled');
        if (!d || !isNum(d.lat) || !isNum(d.lon)) { setStatus(LUCKY_DOWN); return null; }
        var place = { title: String(d.title || 'Somewhere'), lat: d.lat, lon: d.lon,
          pageid: d.pageid, plat: d.lat, plon: d.lon, shared: 1 };
        if (m.lucky) { m.ds.entities.remove(m.lucky); m.lucky = null; }
        m.lucky = addPin('lucky', place, articleRows(place), true,
          function () { openArticle(place, d); }, PINS.lucky, 32);
        setStatus(d.source === 'fallback' ? String(d.note || '') + ' Flying to ' + place.title + '.'
          : 'Flying to ' + place.title + '.');
        note('I\'m Feeling Lucky: ' + place.title);
        viewer.camera.flyTo({
          destination: C.Cartesian3.fromDegrees(d.lon, d.lat, LUCKY_ALT_M),
          duration: 3,
          complete: function () { openArticle(place, d); }
        });
        return d;
      }, function () {
        m.luckyBusy = false;
        m.luckyBtn.removeAttribute('disabled');
        setStatus(LUCKY_DOWN);
        return null;
      });
    }

    m.setLayer = setLayer;
    m.refresh = refresh;
    m.luckyFn = lucky;
    m.openArticle = openArticle;
    m.openPhoto = openPhoto;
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

  global.SDAKnowledge = {
    init: init,
    // The page's layer toggle (if any) drives the Wikipedia layer.
    setEnabled: function (on) { return current ? current.setLayer('wiki', on) : null; },
    setPhotos: function (on) { return current ? current.setLayer('photos', on) : null; },
    isEnabled: function () { return !!(current && current.on.wiki); },
    lucky: function () { return current ? current.luckyFn() : null; },
    refresh: function () { return current ? current.refresh(true) : null; },
    _state: function () { return current; },
    MAX_ALT_M: MAX_ALT_M,
    PINS: PINS,
    radiusForHeight: radiusForHeight,
    needsFetch: needsFetch,
    spread: spread,
    labelPicks: labelPicks,
    formatDistance: formatDistance,
    formatPosition: formatPosition,
    safeImage: safeImage,
    safeLink: safeLink,
    articleRows: articleRows,
    photoRows: photoRows
  };
})(typeof window !== 'undefined' ? window : this);
