// California snow depth for the WorldView globe: every named California peak with the
// snow depth of the SNODAS grid cell that holds its summit, the change over 7 days and
// the season's deepest value so far, in a table that is quick to scan, plus a coloured
// point per snowy peak on the globe.
//
//   GET /api/snow/california   (sda/routes/snow.py)
//   -> {date, stale_days, source, attribution, note, season_start, season_days,
//       columns: [gid, name, lat, lon, elev_m, depth_mm, swe_mm, change_7d_mm,
//                 season_max_mm, season_max_date], rows: [[...], ...], count, error}
// Any number may be null. A failure is HTTP 200 with error set to a sentence and rows
// empty; that sentence is shown in the panel. A non-2xx answer's detail is shown too.
//
// A row click flies to the peak and opens its summit conditions (SDASummit.open, id
// 'gn:' + GeoNames id). Globe points carry id {type: 'casnow', sdaPick} so the page's
// click handler opens the same peak.
//
//   SDACaSnow.init(ctx) / load(force) / setUnits('in'|'cm') / setFilter({...})
//   SDACaSnow.setLayer(on) / state()
//   SDACaSnow.records(body), filterSort(list, opts), binOf(mm), fmtDepth(mm, units) ...
//
// Page wiring: an EXTENSIONS entry { global: 'SDACaSnow', mount: 'ext-casnow' } with a
// mount div. The data loads the first time the panel opens (panel.sdaOnOpen, called by
// panels.js) or the layer is turned on, and is kept for the page session. Text is only
// ever set with textContent.
(function (global) {
  'use strict';

  var STYLE_ID = 'sda-casnow-style';
  var PANEL_TITLE = 'California snow depth';
  var STATIC_TEXT = 'California snow depth needs the live server.';
  var UNITS_KEY = 'sda.casnow.units';
  var PAGE_ROWS = 100;
  var STALE_AFTER_DAYS = 2;
  var MM_PER_IN = 25.4;
  var FT_PER_M = 3.28084;
  var COLUMNS = ['gid', 'name', 'lat', 'lon', 'elev_m', 'depth_mm', 'swe_mm', 'change_7d_mm',
    'season_max_mm', 'season_max_date'];
  var ELEV_STEPS = [
    { value: 0, label: 'Any elevation' },
    { value: 2000, label: 'Above 2000 m (6562 ft)' },
    { value: 3000, label: 'Above 3000 m (9843 ft)' },
    { value: 4000, label: 'Above 4000 m (13123 ft)' }
  ];
  var SORTS = [
    { id: 'depth', label: 'Deepest snow first' },
    { id: 'elev', label: 'Highest first' },
    { id: 'name', label: 'Name' },
    { id: 'change', label: 'Biggest 7-day gain first' }
  ];
  // Depth bins in millimetres (the edges are 30, 100, 200 and 300 cm).
  var BINS = [
    { upTo: 300, colour: '#cfe8ff' },
    { upTo: 1000, colour: '#7fb8ff' },
    { upTo: 2000, colour: '#3d7bff' },
    { upTo: 3000, colour: '#9b5cff' },
    { upTo: Infinity, colour: '#ff4dd2' }
  ];

  var current = null;

  // ------------------------------------------------------------------ pure parts

  function isNum(v) { return typeof v === 'number' && isFinite(v); }

  // The answer's rows as objects keyed by its column names (the contract's order when
  // columns is missing). Rows without a usable position are dropped.
  function records(body) {
    if (!body || !Array.isArray(body.rows)) return [];
    var cols = Array.isArray(body.columns) && body.columns.length ? body.columns : COLUMNS;
    var out = [];
    body.rows.forEach(function (row) {
      if (!Array.isArray(row)) return;
      var r = {};
      cols.forEach(function (c, i) { r[c] = row[i] === undefined ? null : row[i]; });
      if (!isNum(r.lat) || !isNum(r.lon)) return;
      r.name = typeof r.name === 'string' && r.name ? r.name : 'Unnamed peak';
      ['elev_m', 'depth_mm', 'swe_mm', 'change_7d_mm', 'season_max_mm'].forEach(function (k) {
        if (!isNum(r[k])) r[k] = null;
      });
      out.push(r);
    });
    return out;
  }

  function oneDecimalUnder10(v) {
    return Math.abs(v) < 10 ? String(Math.round(v * 10) / 10) : String(Math.round(v));
  }

  function fmtDepth(mm, units) {
    if (!isNum(mm)) return '--';
    return units === 'cm' ? oneDecimalUnder10(mm / 10) + ' cm'
      : oneDecimalUnder10(mm / MM_PER_IN) + ' in';
  }

  // A change with its sign: '+12 in', '-3 cm', '0 in'.
  function fmtChange(mm, units) {
    if (!isNum(mm)) return '--';
    var text = fmtDepth(Math.abs(mm), units);
    if (/^0(\.0)? /.test(text)) return '0 ' + (units === 'cm' ? 'cm' : 'in');
    return (mm > 0 ? '+' : '-') + text;
  }

  function fmtElev(m, units) {
    if (!isNum(m)) return '--';
    return units === 'cm' ? Math.round(m) + ' m' : Math.round(m * FT_PER_M) + ' ft';
  }

  // Bigger first with nulls last, then by name.
  function byDesc(key) {
    return function (a, b) {
      var x = a[key], y = b[key];
      if (x === null && y === null) return byName(a, b);
      if (x === null) return 1;
      if (y === null) return -1;
      return y - x || byName(a, b);
    };
  }

  function byName(a, b) {
    var x = a.name.toLowerCase(), y = b.name.toLowerCase();
    return x < y ? -1 : x > y ? 1 : 0;
  }

  // opts: {query, minElev, onlySnow, sort: 'depth'|'elev'|'name'|'change'}.
  function filterSort(list, opts) {
    opts = opts || {};
    var q = String(opts.query || '').trim().toLowerCase();
    var minElev = isNum(opts.minElev) ? opts.minElev : 0;
    var out = (list || []).filter(function (r) {
      if (q && r.name.toLowerCase().indexOf(q) < 0) return false;
      if (minElev > 0 && !(isNum(r.elev_m) && r.elev_m >= minElev)) return false;
      if (opts.onlySnow && !(isNum(r.depth_mm) && r.depth_mm > 0)) return false;
      return true;
    });
    var sort = opts.sort || 'depth';
    out.sort(sort === 'name' ? byName : sort === 'elev' ? byDesc('elev_m')
      : sort === 'change' ? byDesc('change_7d_mm') : byDesc('depth_mm'));
    return out;
  }

  // The depth bin of a depth in mm, or -1 when there is no snow or no value.
  function binOf(mm) {
    if (!isNum(mm) || mm <= 0) return -1;
    for (var i = 0; i < BINS.length; i++) if (mm < BINS[i].upTo) return i;
    return BINS.length - 1;
  }

  function binLabels(units) {
    var edges = [0, 300, 1000, 2000, 3000];
    function v(mm) {
      return units === 'cm' ? String(mm / 10) : String(Math.round(mm / MM_PER_IN));
    }
    var u = units === 'cm' ? ' cm' : ' in';
    return BINS.map(function (b, i) {
      if (i === 0) return 'under ' + v(edges[1]) + u;
      if (i === BINS.length - 1) return v(edges[i]) + u + ' and more';
      return v(edges[i]) + ' to ' + v(edges[i + 1]) + u;
    });
  }

  function headline(body) {
    if (!body) return '';
    var n = isNum(body.count) ? body.count : (Array.isArray(body.rows) ? body.rows.length : 0);
    var parts = ['Snow on ' + (body.date || 'an unknown date'), n + ' peaks'];
    if (isNum(body.stale_days) && body.stale_days > STALE_AFTER_DAYS) {
      parts.push('warning: the grid is ' + body.stale_days + ' days old');
    }
    return parts.join(', ');
  }

  function normUnits(u) { return u === 'cm' ? 'cm' : 'in'; }

  function readUnits() {
    try {
      var s = global.localStorage;
      return normUnits(s ? s.getItem(UNITS_KEY) : null);
    } catch (e) { return 'in'; }
  }

  function saveUnits(u) {
    try { if (global.localStorage) global.localStorage.setItem(UNITS_KEY, u); } catch (e) { /* private window */ }
  }

  // ------------------------------------------------------------------ module

  function el(tag, cls, text) {
    var e = global.document.createElement(tag);
    if (cls) e.className = cls;
    if (text !== undefined && text !== null) e.textContent = String(text);
    return e;
  }

  var STYLE_CSS = [
    '.csn-head { font-size: 9px; color: var(--hud-text, #8ab4f8); margin-bottom: 4px; ' +
      'line-height: 1.4; }',
    '.csn-head.csn-stale { color: #f0a35e; }',
    '.csn-row { display: flex; gap: 3px; margin-bottom: 4px; align-items: center; ' +
      'flex-wrap: wrap; font-size: 9px; }',
    '.csn-row .mode-btn { flex: 1; font-size: 8px; padding: 3px 2px; }',
    '.csn-select, .csn-input { flex: 1; min-width: 0; font-size: 9px; ' +
      'background: rgba(0,0,0,0.6); color: var(--hud-text, #8ab4f8); ' +
      'border: 1px solid rgba(138,180,248,0.35); padding: 2px; }',
    '.csn-check { display: flex; gap: 3px; align-items: center; cursor: pointer; }',
    '.csn-status { font-size: 9px; color: var(--hud-text, #8ab4f8); min-height: 11px; ' +
      'line-height: 1.4; }',
    '.csn-table { width: 100%; border-collapse: collapse; font-size: 9px; margin-top: 3px; }',
    '.csn-table th { text-align: left; color: var(--hud-dim, #a5abb3); font-weight: normal; ' +
      'border-bottom: 1px solid rgba(138,180,248,0.25); padding: 1px 2px; }',
    '.csn-table td { padding: 1px 2px; white-space: nowrap; }',
    '.csn-table td.csn-num, .csn-table th.csn-num { text-align: right; }',
    '.csn-table td.csn-name { white-space: normal; }',
    '.csn-table tbody tr { cursor: pointer; }',
    '.csn-table tbody tr:hover { background: rgba(138,180,248,0.12); }',
    '.csn-up { color: #7fd0ff; }',
    '.csn-down { color: #f0a35e; }',
    '.csn-legend { display: flex; flex-wrap: wrap; gap: 6px; font-size: 8px; margin: 2px 0 4px; }',
    '.csn-key { display: flex; gap: 3px; align-items: center; }',
    '.csn-dot { width: 7px; height: 7px; border-radius: 50%; flex: 0 0 7px; ' +
      'border: 1px solid #000; }',
    '.csn-credit { font-size: 8px; color: var(--hud-dim, #a5abb3); opacity: 0.8; ' +
      'margin-top: 5px; line-height: 1.3; }'
  ].join('\n');

  function injectStyle() {
    var doc = global.document;
    if (!doc || !doc.head || (doc.getElementById && doc.getElementById(STYLE_ID))) return;
    var s = doc.createElement('style');
    s.id = STYLE_ID;
    s.textContent = STYLE_CSS;
    doc.head.appendChild(s);
  }

  function createModule(ctx) {
    var viewer = ctx.viewer;
    var C = global.Cesium;
    var m = {
      body: null, list: [], error: '', loading: null, seq: 0, units: readUnits(),
      query: '', minElev: 0, onlySnow: true, sort: 'depth', limit: PAGE_ROWS, shown: [],
      layerOn: false, layer: null, destroyed: false
    };
    var ui = { unitBtns: {} };

    function setStatus(text) {
      m.status = text || '';
      if (ui.status) ui.status.textContent = m.status;
    }

    function button(label, title, fn) {
      var b = el('button', 'mode-btn', label);
      b.setAttribute('type', 'button');
      if (title) b.setAttribute('title', title);
      b.addEventListener('click', fn);
      return b;
    }

    function select(title, options, value, onChange) {
      var s = el('select', 'csn-select');
      s.setAttribute('title', title);
      s.setAttribute('aria-label', title);
      options.forEach(function (o) {
        var opt = el('option', null, o.label);
        opt.value = String(o.value);
        opt.setAttribute('value', String(o.value));
        s.appendChild(opt);
      });
      s.value = String(value);
      s.addEventListener('change', function (e) {
        onChange((e && e.target ? e.target : s).value);
      });
      return s;
    }

    function checkbox(label, title, on, onChange) {
      var wrap = el('label', 'csn-check');
      wrap.setAttribute('title', title);
      var box = el('input');
      box.setAttribute('type', 'checkbox');
      box.type = 'checkbox';
      box.checked = !!on;
      box.addEventListener('change', function (e) {
        onChange(!!(e && e.target ? e.target : box).checked);
      });
      wrap.appendChild(box);
      wrap.appendChild(el('span', null, label));
      return { wrap: wrap, box: box };
    }

    // -------- globe

    function flyTo(r) {
      try {
        viewer.camera.flyTo({
          destination: C.Cartesian3.fromDegrees(r.lon, r.lat, 30000),
          duration: 1.6
        });
      } catch (e) { /* keep going */ }
    }

    function openPeak(r, fly) {
      if (!r) return false;
      if (fly !== false) flyTo(r);
      var S = global.SDASummit;
      if (!S || typeof S.open !== 'function') {
        setStatus('Mountain conditions are not loaded on this page.');
        return false;
      }
      try {
        S.open({ id: 'gn:' + r.gid, name: r.name, lat: r.lat, lon: r.lon,
          elev_m: isNum(r.elev_m) ? r.elev_m : null, prom_m: null });
        return true;
      } catch (e) {
        setStatus('Conditions did not open for ' + r.name + '.');
        return false;
      }
    }

    function removeLayer() {
      if (!m.layer) return;
      try { viewer.scene.primitives.remove(m.layer); } catch (e) { /* gone */ }
      m.layer = null;
      if (viewer.scene.requestRender) viewer.scene.requestRender();
    }

    function drawLayer() {
      removeLayer();
      if (!m.layerOn || !m.list.length || !C || !C.PointPrimitiveCollection) return 0;
      var col = viewer.scene.primitives.add(new C.PointPrimitiveCollection());
      m.layer = col;
      // SNODAS and GeoNames points come from no map, so they may stay beside Google's tiles.
      if (global.SDAPhotoRule) global.SDAPhotoRule.own(col);
      var colours = BINS.map(function (b) { return C.Color.fromCssColorString(b.colour); });
      var n = 0;
      m.list.forEach(function (r) {
        var bin = binOf(r.depth_mm);
        if (bin < 0) return;
        col.add({
          position: C.Cartesian3.fromDegrees(r.lon, r.lat, (isNum(r.elev_m) ? r.elev_m : 0) + 30),
          pixelSize: 7, color: colours[bin], outlineColor: C.Color.BLACK, outlineWidth: 1,
          id: { type: 'casnow', gid: r.gid, name: r.name,
            sdaPick: function () { openPeak(r, false); } }
        });
        n++;
      });
      if (viewer.scene.requestRender) viewer.scene.requestRender();
      return n;
    }

    function setLayer(on) {
      m.layerOn = !!on;
      if (ui.layerBox) ui.layerBox.checked = m.layerOn;
      if (ui.legend) ui.legend.style.display = m.layerOn ? '' : 'none';
      if (!m.layerOn) { removeLayer(); return Promise.resolve(0); }
      if (ctx.isStatic) return Promise.resolve(0);
      return load(false).then(function () { return m.layerOn ? drawLayer() : 0; });
    }

    // -------- table

    function cell(text, cls) {
      var td = el('td', cls || null, text);
      return td;
    }

    function renderLegend() {
      if (!ui.legend) return;
      ui.legend.replaceChildren();
      binLabels(m.units).forEach(function (label, i) {
        var k = el('span', 'csn-key');
        var dot = el('span', 'csn-dot');
        dot.style.background = BINS[i].colour;
        k.appendChild(dot);
        k.appendChild(el('span', null, label));
        ui.legend.appendChild(k);
      });
    }

    function renderTable() {
      if (!ui.tbody) return;
      var rows = filterSort(m.list, { query: m.query, minElev: m.minElev, onlySnow: m.onlySnow,
        sort: m.sort });
      m.matched = rows.length;
      m.shown = rows.slice(0, m.limit);
      ui.tbody.replaceChildren();
      m.shown.forEach(function (r) {
        var tr = el('tr', 'csn-peak');
        tr.appendChild(cell(r.name, 'csn-name'));
        tr.appendChild(cell(fmtElev(r.elev_m, m.units), 'csn-num'));
        tr.appendChild(cell(fmtDepth(r.depth_mm, m.units), 'csn-num'));
        var ch = r.change_7d_mm;
        tr.appendChild(cell(fmtChange(ch, m.units),
          'csn-num' + (isNum(ch) && ch > 0 ? ' csn-up' : isNum(ch) && ch < 0 ? ' csn-down' : '')));
        var max = cell(fmtDepth(r.season_max_mm, m.units), 'csn-num');
        if (r.season_max_date) max.setAttribute('title', 'On ' + r.season_max_date);
        tr.appendChild(max);
        tr.setAttribute('title', r.name + ': fly there and open its summit conditions');
        tr.addEventListener('click', function () { openPeak(r); });
        ui.tbody.appendChild(tr);
      });
      ui.table.style.display = m.list.length ? '' : 'none';
      var more = rows.length - m.shown.length;
      ui.more.style.display = more > 0 ? '' : 'none';
      ui.more.textContent = 'Show ' + Math.min(PAGE_ROWS, more) + ' more (' + more + ' left)';
      if (!m.error && m.body) {
        setStatus(rows.length ? 'Showing ' + m.shown.length + ' of ' + rows.length +
          ' matching peaks. Click a row to fly there.' : 'No peak matches these filters.');
      }
    }

    function renderHead() {
      var body = m.body;
      ui.head.textContent = body ? headline(body) : '';
      ui.head.classList.toggle('csn-stale', !!(body && isNum(body.stale_days) &&
        body.stale_days > STALE_AFTER_DAYS));
      if (ui.maxHead) {
        ui.maxHead.setAttribute('title', body && body.season_start
          ? 'Deepest since ' + body.season_start + ' over ' + (isNum(body.season_days)
            ? body.season_days : 0) + ' cached days' : 'Deepest this season');
      }
      ui.credit.replaceChildren();
      if (body && body.attribution) ui.credit.appendChild(el('div', null, body.attribution));
      if (body && body.note) ui.credit.appendChild(el('div', null, body.note));
    }

    function render() {
      renderHead();
      renderTable();
      if (m.layerOn) drawLayer();
    }

    function resetPaging() { m.limit = PAGE_ROWS; }

    // -------- data

    function load(force) {
      if (ctx.isStatic) { setStatus(STATIC_TEXT); return Promise.resolve(null); }
      if (m.body && !force) return Promise.resolve(m.body);
      if (m.loading && !force) return m.loading;
      var seq = ++m.seq;
      setStatus('Loading snow depth for every California peak...');
      var url = (ctx.api || '') + '/api/snow/california';
      m.loading = global.fetch(url).then(function (r) {
        return r.json().catch(function () { return null; }).then(function (b) {
          if (!r.ok) {
            throw new Error((b && typeof b.detail === 'string' && b.detail) ||
              (b && typeof b.error === 'string' && b.error) || 'HTTP ' + r.status);
          }
          return b;
        });
      }).then(function (body) {
        if (seq !== m.seq || m.destroyed) return null;
        m.loading = null;
        if (!body || typeof body !== 'object') throw new Error('the answer was empty');
        if (!body.error && !Array.isArray(body.rows)) throw new Error('the answer had no rows');
        if (body.error) {
          m.error = String(body.error);
          setStatus(m.error);
          return null;
        }
        m.error = '';
        m.body = body;
        m.list = records(body);
        resetPaging();
        render();
        return body;
      }).catch(function (err) {
        if (seq !== m.seq || m.destroyed) return null;
        m.loading = null;
        m.error = (err && err.message) || 'no answer';
        setStatus('Snow depth did not load: ' + m.error);
        return null;
      });
      return m.loading;
    }

    // -------- settings

    function setUnits(u) {
      m.units = normUnits(u);
      saveUnits(m.units);
      Object.keys(ui.unitBtns).forEach(function (k) {
        var b = ui.unitBtns[k];
        b.classList.toggle('active', k === m.units);
        b.setAttribute('aria-pressed', k === m.units ? 'true' : 'false');
      });
      renderLegend();
      if (ui.tbody) renderTable();
      return m.units;
    }

    function setFilter(f) {
      f = f || {};
      if (f.query !== undefined) m.query = String(f.query || '');
      if (f.minElev !== undefined) m.minElev = Number(f.minElev) || 0;
      if (f.onlySnow !== undefined) m.onlySnow = !!f.onlySnow;
      if (f.sort !== undefined) {
        m.sort = SORTS.some(function (s) { return s.id === f.sort; }) ? f.sort : 'depth';
      }
      if (ui.query && ui.query.value !== m.query) ui.query.value = m.query;
      if (ui.elev) ui.elev.value = String(m.minElev);
      if (ui.snow) ui.snow.checked = m.onlySnow;
      if (ui.sort) ui.sort.value = m.sort;
      resetPaging();
      if (ui.tbody) renderTable();
      return { query: m.query, minElev: m.minElev, onlySnow: m.onlySnow, sort: m.sort };
    }

    function showMore() {
      m.limit += PAGE_ROWS;
      renderTable();
      return m.shown.length;
    }

    // -------- panel

    function buildPanel() {
      injectStyle();
      var root = el('div', 'panel collapsed');
      var body = el('div', 'panel-body');
      root.appendChild(el('h3', null, PANEL_TITLE));
      root.appendChild(body);
      ui.root = root;
      ui.body = body;
      if (ctx.isStatic) {
        ui.status = el('div', 'csn-status', STATIC_TEXT);
        body.appendChild(ui.status);
        ctx.mount.appendChild(root);
        return;
      }
      root.sdaOnOpen = function () { load(false); };

      ui.head = el('div', 'csn-head', 'Snow depth on every named California peak.');
      body.appendChild(ui.head);

      var urow = el('div', 'csn-row');
      ['in', 'cm'].forEach(function (u) {
        var b = button(u, u === 'in' ? 'Inches and feet' : 'Centimetres and metres',
          function () { setUnits(u); });
        ui.unitBtns[u] = b;
        urow.appendChild(b);
      });
      ui.refresh = button('Refresh', 'Ask the server for the latest grid again',
        function () { load(true); });
      urow.appendChild(ui.refresh);
      body.appendChild(urow);

      var frow = el('div', 'csn-row');
      ui.query = el('input', 'csn-input');
      ui.query.setAttribute('type', 'text');
      ui.query.setAttribute('placeholder', 'Filter by name');
      ui.query.setAttribute('aria-label', 'Filter by name');
      ui.query.addEventListener('input', function (e) {
        setFilter({ query: (e && e.target ? e.target : ui.query).value });
      });
      frow.appendChild(ui.query);
      ui.elev = select('Lowest summit elevation', ELEV_STEPS, m.minElev, function (v) {
        setFilter({ minElev: Number(v) });
      });
      frow.appendChild(ui.elev);
      body.appendChild(frow);

      var srow = el('div', 'csn-row');
      var snow = checkbox('Only with snow', 'Hide peaks with no snow or no value', m.onlySnow,
        function (on) { setFilter({ onlySnow: on }); });
      ui.snow = snow.box;
      srow.appendChild(snow.wrap);
      ui.sort = select('Sort order', SORTS.map(function (s) {
        return { value: s.id, label: s.label };
      }), m.sort, function (v) { setFilter({ sort: v }); });
      srow.appendChild(ui.sort);
      body.appendChild(srow);

      var lrow = el('div', 'csn-row');
      var layer = checkbox('Show on globe', 'A point on each snowy peak, coloured by depth',
        m.layerOn, function (on) { setLayer(on); });
      ui.layerBox = layer.box;
      lrow.appendChild(layer.wrap);
      body.appendChild(lrow);
      ui.legend = el('div', 'csn-legend');
      ui.legend.style.display = 'none';
      body.appendChild(ui.legend);

      ui.status = el('div', 'csn-status', '');
      ui.status.setAttribute('role', 'status');
      body.appendChild(ui.status);

      ui.table = el('table', 'csn-table');
      var thead = el('thead');
      var hr = el('tr');
      [['Peak', ''], ['Elev', 'csn-num'], ['Depth', 'csn-num'], ['7 d', 'csn-num'],
        ['Season max', 'csn-num']].forEach(function (h, i) {
        var th = el('th', h[1] || null, h[0]);
        if (i === 3) th.setAttribute('title', 'Change in depth over the last 7 days');
        if (i === 4) ui.maxHead = th;
        hr.appendChild(th);
      });
      thead.appendChild(hr);
      ui.table.appendChild(thead);
      ui.tbody = el('tbody');
      ui.table.appendChild(ui.tbody);
      ui.table.style.display = 'none';
      body.appendChild(ui.table);

      ui.more = button('Show more', 'Add the next 100 peaks', showMore);
      ui.more.style.display = 'none';
      body.appendChild(ui.more);

      ui.credit = el('div', 'csn-credit', '');
      body.appendChild(ui.credit);

      ctx.mount.appendChild(root);
      setUnits(m.units);
    }

    function destroy() {
      m.destroyed = true;
      m.seq++;
      removeLayer();
      if (ui.root && ui.root.parentNode) ui.root.parentNode.removeChild(ui.root);
    }

    buildPanel();
    return {
      m: m, ui: ui, load: load, setUnits: setUnits, setFilter: setFilter, setLayer: setLayer,
      showMore: showMore, openPeak: openPeak, drawLayer: drawLayer, destroy: destroy
    };
  }

  function init(ctx) {
    if (!ctx || !ctx.viewer || !ctx.viewer.scene || !ctx.mount || !global.Cesium) return false;
    if (current) { current.destroy(); current = null; }
    current = createModule(ctx);
    return true;
  }

  global.SDACaSnow = {
    init: init,
    load: function (force) { return current ? current.load(force) : Promise.resolve(null); },
    setUnits: function (u) { return current ? current.setUnits(u) : normUnits(u); },
    setFilter: function (f) { return current ? current.setFilter(f) : null; },
    setLayer: function (on) { return current ? current.setLayer(on) : Promise.resolve(0); },
    state: function () {
      if (!current) return { loaded: false, rows: 0, shown: 0, units: readUnits(), layer: false };
      var m = current.m;
      return { loaded: !!m.body, rows: m.list.length, matched: m.matched || 0,
        shown: m.shown.length, units: m.units, layer: !!m.layer, layerOn: m.layerOn,
        error: m.error, status: m.status || '', date: m.body ? m.body.date : null };
    },
    instance: function () { return current; },
    destroy: function () { if (current) current.destroy(); current = null; },

    records: records,
    filterSort: filterSort,
    binOf: binOf,
    binLabels: binLabels,
    headline: headline,
    fmtDepth: fmtDepth,
    fmtChange: fmtChange,
    fmtElev: fmtElev,
    BINS: BINS,
    COLUMNS: COLUMNS
  };
})(typeof window !== 'undefined' ? window : this);
