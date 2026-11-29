// Relative motion for the WorldView globe: the secondary's path around the primary in
// the primary's RIC frame (I-R and C-R plots), a Clohessy-Wiltshire tradespace of one
// impulsive burn on the primary, and a "Neighbours" search from the satellite card.
//
// Nothing orbital is computed here. POST /api/relative-motion, POST /api/cw-tradespace
// and GET /api/proximity/{id} do the work with SGP4 (WGS72) on the server; this file
// draws what comes back and repeats, word for word, how far CW drifts from SGP4 and
// whether the figures are only a guide.
//
// The panel follows ctx.getConjunction(): opening a conjunction loads its pair at its
// TCA. A click on a neighbour selects it on the globe and loads the primary and that
// neighbour at their closest approach.
//
// Idea source only (AGPL, no code taken): keeptrack.space shows a relative-motion
// view and a proximity list; the layout and wording here are ours.
//
// The pure helpers (plotBounds, cheapest, ...) need no DOM and are exported for
// tests/test_globe_relmotion.py.

(function (global) {
  'use strict';

  var STYLE_ID = 'relmotion-style';
  var REQUEST_TIMEOUT_MS = 90000;
  // The neighbours search screens the whole catalog; on a busy machine that is minutes.
  var PROX_TIMEOUT_MS = 300000;
  var SPAN_MINUTES = 30;
  var STEP_S = 10;
  var PROX_HOURS = 6;
  var PROX_RADIUS_KM = 50;
  var DEFAULT_TARGET_KM = 2;
  var MIN_HALF_RANGE_KM = 0.01;
  var PLOT_W = 440;
  var PLOT_H = 240;

  var CSS = [
    '.rm-pair{font-size:10px;font-weight:600;color:var(--hud-color,#8ab4f8);margin-bottom:4px}',
    '.rm-status{font-size:9px;color:var(--hud-dim, #a5abb3);margin:4px 0}',
    '.rm-canvas{width:100%;height:auto;display:block;background:rgba(138,180,248,0.03);',
    'border:1px solid rgba(138,180,248,0.1);border-radius:2px;cursor:crosshair}',
    '.rm-readout{font-size:9px;min-height:11px;color:var(--hud-color,#8ab4f8);margin:2px 0}',
    '.rm-cw{font-size:9px;margin:4px 0;line-height:1.4}',
    '.rm-cw.rm-guide{color:#ff8844}',
    '.rm-table{width:100%;border-collapse:collapse;font-size:9px;margin-top:4px}',
    '.rm-table th,.rm-table td{border:1px solid rgba(138,180,248,0.1);padding:2px 3px;',
    'text-align:right}',
    '.rm-table th{color:var(--hud-dim, #a5abb3);font-weight:600}',
    '.rm-table td.rm-guide{opacity:0.55;font-style:italic}',
    '.rm-row{display:flex;gap:6px;align-items:center;font-size:9px;margin-top:4px}',
    '.rm-row input{width:46px;background:rgba(0,0,0,0.4);color:inherit;',
    'border:1px solid rgba(138,180,248,0.2);font:inherit;padding:1px 3px}',
    '.rm-note{font-size:8px;color:var(--hud-dim, #a5abb3);margin-top:4px;line-height:1.4}',
    '.rm-hits{margin-top:4px;max-height:180px;overflow-y:auto}',
    '.rm-hit{display:block;width:100%;text-align:left;background:rgba(138,180,248,0.04);',
    'border:1px solid rgba(138,180,248,0.12);color:inherit;font:inherit;font-size:9px;',
    'padding:3px 4px;margin-bottom:2px;cursor:pointer;border-radius:2px}',
    '.rm-hit:hover{border-color:rgba(138,180,248,0.4)}',
    '.rm-btn{background:rgba(138,180,248,0.05);border:1px solid rgba(138,180,248,0.2);',
    'color:var(--hud-color,#8ab4f8);font:inherit;font-size:9px;letter-spacing:1px;',
    'padding:3px 6px;cursor:pointer;border-radius:2px}'
  ].join('');

  // ---- pure helpers ---------------------------------------------------------

  function isNum(v) { return typeof v === 'number' && isFinite(v); }

  // Symmetric plot ranges about the primary (zero), padded 10%, for r, i and c.
  function plotBounds(points) {
    var max = { r: 0, i: 0, c: 0 };
    (points || []).forEach(function (p) {
      ['r', 'i', 'c'].forEach(function (k) {
        if (p && isNum(p[k]) && Math.abs(p[k]) > max[k]) max[k] = Math.abs(p[k]);
      });
    });
    var out = {};
    ['r', 'i', 'c'].forEach(function (k) {
      var half = Math.max(max[k] * 1.1, MIN_HALF_RANGE_KM);
      half = Math.round(half * 1e9) / 1e9;
      out[k] = [-half, half];
    });
    return out;
  }

  // Per lead, the smallest burn whose miss reaches targetKm (ties: the larger miss).
  // Leads where no row reaches the target are left out.
  function cheapest(rows, targetKm) {
    var best = {};
    var order = [];
    (rows || []).forEach(function (row) {
      if (!row || !isNum(row.miss_km) || !isNum(row.dv_m_s) || !isNum(row.lead_hours)) return;
      if (row.miss_km < targetKm) return;
      var key = String(row.lead_hours);
      var seen = best[key];
      if (!seen) { order.push(row.lead_hours); best[key] = row; return; }
      if (row.dv_m_s < seen.dv_m_s ||
          (row.dv_m_s === seen.dv_m_s && row.miss_km > seen.miss_km)) best[key] = row;
    });
    order.sort(function (a, b) { return a - b; });
    return order.map(function (lead) { return best[String(lead)]; });
  }

  // Default target for the cheapest-burn line: 2 km, or double a miss already past it.
  function targetFor(missKm) {
    if (!isNum(missKm) || missKm < DEFAULT_TARGET_KM) return DEFAULT_TARGET_KM;
    return Math.ceil(missKm * 2);
  }

  function fmtKm(v) {
    if (!isNum(v)) return '--';
    var a = Math.abs(v);
    if (a >= 100) return v.toFixed(0);
    if (a >= 10) return v.toFixed(1);
    if (a >= 1) return v.toFixed(2);
    return v.toFixed(3);
  }

  function fmtLead(hours) {
    if (!isNum(hours)) return '--';
    return hours < 1 ? Math.round(hours * 60) + ' min' : hours + ' h';
  }

  function burnLabel(row) {
    return (row.sign > 0 ? '+' : '-') + row.axis + ' ' + row.dv_m_s + ' m/s';
  }

  function nearestPoint(points, key, value) {
    var best = null;
    var gap = Infinity;
    (points || []).forEach(function (p) {
      var d = Math.abs(p[key] - value);
      if (d < gap) { gap = d; best = p; }
    });
    return best;
  }

  // ---- DOM ------------------------------------------------------------------

  function el(tag, className, text) {
    var node = global.document.createElement(tag);
    if (className) node.className = className;
    if (text !== undefined && text !== null) node.textContent = text;
    return node;
  }

  function injectStyle() {
    var doc = global.document;
    if (!doc || !doc.head || doc.getElementById(STYLE_ID)) return;
    var style = el('style', '', CSS);
    style.id = STYLE_ID;
    doc.head.appendChild(style);
  }

  function withTimeout(promise, ms) {
    return new Promise(function (resolve, reject) {
      var timer = setTimeout(function () { reject(new Error('timed out')); }, ms);
      promise.then(function (v) { clearTimeout(timer); resolve(v); },
        function (e) { clearTimeout(timer); reject(e); });
    });
  }

  function request(url, body, ms) {
    var opts = body ? { method: 'POST', headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify(body) } : {};
    return withTimeout(global.fetch(url, opts), ms).then(function (resp) {
      return resp.json().then(function (data) {
        if (!resp.ok) {
          var detail = data && typeof data.detail === 'string' ? data.detail
            : 'The server answered ' + resp.status + '.';
          throw new Error(detail);
        }
        return data;
      }, function () { throw new Error('The server answered ' + resp.status + '.'); });
    });
  }

  function drawPlots(canvas, points, bounds) {
    var g = canvas && typeof canvas.getContext === 'function' ? canvas.getContext('2d') : null;
    if (!g) return false;
    var w = canvas.width;
    var h = canvas.height;
    var half = w / 2;
    g.clearRect(0, 0, w, h);
    g.font = '13px monospace';
    [['i', 'I in-track'], ['c', 'C cross-track']].forEach(function (pair, n) {
      var key = pair[0];
      var x0 = n * half + 10;
      var pw = half - 18;
      var y0 = 20;
      var ph = h - 44;
      var xs = function (v) { return x0 + (v - bounds[key][0]) / (bounds[key][1] - bounds[key][0]) * pw; };
      var ys = function (v) { return y0 + (bounds.r[1] - v) / (bounds.r[1] - bounds.r[0]) * ph; };
      g.strokeStyle = 'rgba(138,180,248,0.25)';
      g.lineWidth = 1;
      g.strokeRect(x0, y0, pw, ph);
      g.beginPath();
      g.moveTo(xs(0), y0); g.lineTo(xs(0), y0 + ph);
      g.moveTo(x0, ys(0)); g.lineTo(x0 + pw, ys(0));
      g.stroke();
      g.strokeStyle = '#8ab4f8';
      g.beginPath();
      points.forEach(function (p, k) {
        if (k === 0) g.moveTo(xs(p[key]), ys(p.r)); else g.lineTo(xs(p[key]), ys(p.r));
      });
      g.stroke();
      var centre = nearestPoint(points, 't', 0);
      if (centre) {
        g.fillStyle = '#ff4466';
        g.fillRect(xs(centre[key]) - 3, ys(centre.r) - 3, 7, 7);
      }
      g.fillStyle = '#ffffff';
      g.fillRect(xs(0) - 1, ys(0) - 1, 3, 3);
      g.fillStyle = 'rgba(138,180,248,0.8)';
      g.fillText(pair[1] + ' +/-' + fmtKm(bounds[key][1]) + ' km', x0, h - 4);
      g.fillText('R up +/-' + fmtKm(bounds.r[1]) + ' km', x0, y0 - 6);
    });
    return true;
  }

  // ---- panel ----------------------------------------------------------------

  var current = null;

  function createPanel(ctx) {
    var api = typeof ctx.api === 'string' ? ctx.api : '';
    var timeoutMs = isNum(ctx.timeoutMs) && ctx.timeoutMs > 0 ? ctx.timeoutMs : REQUEST_TIMEOUT_MS;
    var proxTimeoutMs = isNum(ctx.timeoutMs) && ctx.timeoutMs > 0 ? ctx.timeoutMs : PROX_TIMEOUT_MS;
    var ui = { ctx: ctx, seq: 0, proxSeq: 0, pair: null, motion: null, trade: null,
      selectedId: null, neighbourOf: null, target: DEFAULT_TARGET_KM };

    ui.root = el('div', 'panel');
    ui.root.appendChild(el('h3', null, 'Relative Motion'));
    var body = el('div', 'panel-body');
    ui.root.appendChild(body);
    ui.title = el('div', 'rm-pair', 'No pair yet');
    ui.status = el('div', 'rm-status', ctx.isStatic
      ? 'Relative motion needs the live server and is not available in the static demo.'
      : 'Open a conjunction, or press NEIGHBOURS on a satellite card and pick one.');
    ui.canvas = el('canvas', 'rm-canvas');
    ui.canvas.width = PLOT_W;
    ui.canvas.height = PLOT_H;
    ui.canvas.style.display = 'none';
    ui.readout = el('div', 'rm-readout');
    ui.cw = el('div', 'rm-cw');
    ui.tradeBox = el('div');
    ui.targetRow = el('div', 'rm-row');
    ui.targetRow.appendChild(el('span', null, 'Cheapest burn to reach'));
    ui.targetInput = el('input');
    ui.targetInput.type = 'number';
    ui.targetInput.value = String(DEFAULT_TARGET_KM);
    ui.targetRow.appendChild(ui.targetInput);
    ui.targetRow.appendChild(el('span', null, 'km'));
    ui.targetRow.style.display = 'none';
    ui.cheap = el('div', 'rm-note');
    ui.note = el('div', 'rm-note');
    ui.neighbours = el('div');
    ui.hits = el('div', 'rm-hits');
    ui.neighbours.appendChild(ui.hits);
    [ui.title, ui.status, ui.canvas, ui.readout, ui.cw, ui.tradeBox, ui.targetRow, ui.cheap,
      ui.note, ui.neighbours].forEach(function (n) { body.appendChild(n); });

    ui.targetInput.addEventListener('change', function () {
      var v = Number(ui.targetInput.value);
      if (isNum(v) && v > 0) { ui.target = v; renderCheapest(); }
    });

    ui.canvas.addEventListener('click', function (e) {
      if (!ui.motion) return;
      var rect = ui.canvas.getBoundingClientRect();
      var fx = (e.clientX - rect.left) / Math.max(rect.width, 1);
      var key = fx < 0.5 ? 'i' : 'c';
      var b = plotBounds(ui.motion.points);
      var local = (fx < 0.5 ? fx : fx - 0.5) * 2;
      var value = b[key][0] + local * (b[key][1] - b[key][0]);
      var p = nearestPoint(ui.motion.points, key, value);
      if (p) {
        ui.readout.textContent = 't ' + (p.t >= 0 ? '+' : '') + Math.round(p.t) + ' s: R ' +
          fmtKm(p.r) + ', I ' + fmtKm(p.i) + ', C ' + fmtKm(p.c) + ' km';
      }
    });

    function setStatus(text) { ui.status.textContent = text; }

    // Old elements make every figure a guide; the server says why in one sentence.
    function staleSentence(data) {
      var e = data && data.elements;
      return e && e.stale && e.sentence ? ' ' + e.sentence : '';
    }

    function renderMotion(data) {
      ui.motion = data;
      var points = data.points || [];
      ui.canvas.style.display = points.length ? 'block' : 'none';
      drawPlots(ui.canvas, points, plotBounds(points));
      var c = data.at_center || {};
      ui.readout.textContent = 'At the centre time: range ' + fmtKm(c.range_km) + ' km (R ' +
        fmtKm(c.r) + ', I ' + fmtKm(c.i) + ', C ' + fmtKm(c.c) + '). Red: centre, white: primary.';
      var cw = data.cw || {};
      ui.cw.textContent = (cw.sentence || '') + ' Path: SGP4 over ' + SPAN_MINUTES +
        ' minutes about the centre time.' + staleSentence(data);
      ui.cw.className = 'rm-cw' + (cw.valid && !data.guide ? '' : ' rm-guide');
    }

    function renderTrade(data) {
      ui.trade = data;
      ui.tradeBox.replaceChildren();
      var rows = data.rows || [];
      var leads = [];
      var sizes = [];
      rows.forEach(function (r) {
        if (leads.indexOf(r.lead_hours) < 0) leads.push(r.lead_hours);
        if (sizes.indexOf(r.dv_m_s) < 0) sizes.push(r.dv_m_s);
      });
      leads.sort(function (a, b) { return a - b; });
      sizes.sort(function (a, b) { return a - b; });
      var head = el('div', 'rm-cw' + (data.guide ? ' rm-guide' : ''),
        'Miss now ' + fmtKm(data.miss_km_before) + ' km. Best miss per burn size and lead ' +
        '(direction beside it). ' + ((data.cw && data.cw.sentence) || '') +
        (data.encounter && !data.encounter.valid
          ? ' The straight-line encounter does not hold over the TCA shift, so this is a guide only.'
          : '') + staleSentence(data));
      ui.tradeBox.appendChild(head);
      var table = el('table', 'rm-table');
      var tr = el('tr');
      tr.appendChild(el('th', null, 'dv \\ lead'));
      leads.forEach(function (l) { tr.appendChild(el('th', null, fmtLead(l))); });
      table.appendChild(tr);
      sizes.forEach(function (s) {
        var row = el('tr');
        row.appendChild(el('th', null, s + ' m/s'));
        leads.forEach(function (l) {
          var best = null;
          rows.forEach(function (r) {
            if (r.lead_hours === l && r.dv_m_s === s && (!best || r.miss_km > best.miss_km)) best = r;
          });
          var cell = el('td', best && !best.valid ? 'rm-guide' : null,
            best ? fmtKm(best.miss_km) + ' ' + (best.sign > 0 ? '+' : '-') + best.axis : '--');
          if (best) cell.setAttribute('title', burnLabel(best) + ' ' + fmtLead(l) + ' before TCA');
          row.appendChild(cell);
        });
        table.appendChild(row);
      });
      ui.tradeBox.appendChild(table);
      ui.targetRow.style.display = 'flex';
      // A pair already past the default target gets a target worth asking about:
      // double the present miss, rounded up.
      if (isNum(data.miss_km_before) && data.miss_km_before >= ui.target) {
        ui.target = targetFor(data.miss_km_before);
        ui.targetInput.value = String(ui.target);
      }
      ui.note.textContent = (data.note || '') + ' Italic cells: CW drifts too far from SGP4 ' +
        'there. R radial, I in-track, C cross-track; miss is the straight-line closest approach.';
      renderCheapest();
    }

    function renderCheapest() {
      if (!ui.trade) { ui.cheap.textContent = ''; return; }
      var picks = cheapest(ui.trade.rows, ui.target);
      if (!picks.length) {
        ui.cheap.textContent = 'No burn in the table reaches ' + ui.target + ' km.';
        return;
      }
      ui.cheap.textContent = picks.map(function (r) {
        return fmtLead(r.lead_hours) + ': ' + burnLabel(r) + ' -> ' + fmtKm(r.miss_km) + ' km' +
          (r.valid ? '' : ' (guide)');
      }).join('; ');
    }

    function loadPair(primary, secondary, when, label) {
      if (ctx.isStatic) return Promise.resolve(false);
      if (primary === null || secondary === null || primary === undefined ||
          secondary === undefined || !when) return Promise.resolve(false);
      var seq = ++ui.seq;
      ui.pair = { primary: primary, secondary: secondary, tca: when };
      ui.motion = null;
      ui.trade = null;
      ui.target = DEFAULT_TARGET_KM;
      ui.targetInput.value = String(DEFAULT_TARGET_KM);
      ui.title.textContent = label || (primary + ' and ' + secondary);
      ui.tradeBox.replaceChildren();
      ui.cheap.textContent = '';
      ui.cw.textContent = '';
      ui.readout.textContent = '';
      setStatus('Computing relative motion and the burn table from SGP4...');
      var motion = request(api + '/api/relative-motion', { primary: primary, secondary: secondary,
        center: when, span_minutes: SPAN_MINUTES, step_s: STEP_S }, timeoutMs);
      var trade = request(api + '/api/cw-tradespace', { primary: primary, secondary: secondary,
        tca: when }, timeoutMs);
      return motion.then(function (m) {
        if (seq !== ui.seq) return false;
        renderMotion(m);
        ui.title.textContent = label || (m.primary.name + ' and ' + m.secondary.name);
        setStatus('RIC frame of ' + m.primary.name + ', centred ' + m.center + '.');
        return trade.then(function (t) {
          if (seq !== ui.seq) return false;
          renderTrade(t);
          return true;
        }, function (err) {
          if (seq !== ui.seq) return false;
          ui.note.textContent = 'The burn table did not load: ' + err.message;
          return true;
        });
      }, function (err) {
        if (seq !== ui.seq) return false;
        ui.canvas.style.display = 'none';
        setStatus('Relative motion did not load: ' + err.message);
        trade.catch(function () { /* already reported */ });
        return false;
      });
    }

    function showHits(data) {
      ui.hits.replaceChildren();
      var head = el('div', 'rm-note', data.note || '');
      ui.hits.appendChild(head);
      if (!data.hits || !data.hits.length) {
        ui.hits.appendChild(el('div', 'rm-note', 'No object comes within ' +
          (isNum(data.radius_km) ? data.radius_km : PROX_RADIUS_KM) +
          ' km in that window.'));
        return;
      }
      data.hits.forEach(function (h) {
        var text = h.name + ' (' + h.norad_id + ') ' + fmtKm(h.range_km) + ' km at ' +
          String(h.tca).replace('T', ' ').slice(0, 19) + ' UTC, ' +
          fmtKm(h.relative_velocity_km_s) + ' km/s' +
          (h.co_located ? ', same elements (docked or catalogued together)' : '');
        var btn = el('button', 'rm-hit', text);
        btn.setAttribute('data-norad', String(h.norad_id));
        btn.addEventListener('click', function () {
          var primary = data.primary.norad_id;
          if (typeof ctx.selectSatellite === 'function') {
            try { ctx.selectSatellite(h.norad_id); } catch (e) { /* globe keeps going */ }
          }
          loadPair(primary, h.norad_id, h.tca, data.primary.name + ' and ' + h.name);
        });
        ui.hits.appendChild(btn);
      });
    }

    function findNeighbours(noradId) {
      if (ctx.isStatic) {
        setStatus('The neighbours search needs the live server.');
        return Promise.resolve(false);
      }
      if (noradId === null || noradId === undefined) {
        setStatus('Select a satellite first, then press NEIGHBOURS.');
        return Promise.resolve(false);
      }
      var seq = ++ui.proxSeq;
      ui.neighbourOf = noradId;
      var when = typeof ctx.simNow === 'function' ? ctx.simNow() : new Date();
      var start = when instanceof Date ? when.toISOString() : String(when);
      ui.hits.replaceChildren(el('div', 'rm-note', 'Searching the whole catalog for objects within ' +
        PROX_RADIUS_KM + ' km over ' + PROX_HOURS + ' h. This takes several seconds...'));
      if (ui.root.classList.contains('collapsed')) ui.root.classList.remove('collapsed');
      var url = api + '/api/proximity/' + encodeURIComponent(String(noradId)) + '?hours=' +
        PROX_HOURS + '&radius_km=' + PROX_RADIUS_KM + '&start=' + encodeURIComponent(start);
      return request(url, null, proxTimeoutMs).then(function (data) {
        if (seq !== ui.proxSeq) return false;
        showHits(data);
        return true;
      }, function (err) {
        if (seq !== ui.proxSeq) return false;
        ui.hits.replaceChildren(el('div', 'rm-note', 'The neighbours search failed: ' + err.message));
        return false;
      });
    }

    function followConjunction(ev) {
      if (!ev) return Promise.resolve(false);
      var p = Number(ev.primary);
      var s = Number(ev.secondary);
      if (!isNum(p) || !isNum(s) || !ev.tca) return Promise.resolve(false);
      var label = (ev.primary_name || p) + ' and ' + (ev.secondary_name || s) + ' (conjunction)';
      return loadPair(p, s, String(ev.tca), label);
    }

    // The NEIGHBOURS button on the satellite card, placed beside the pin button.
    function addCardButton() {
      var doc = global.document;
      var card = doc.getElementById('info-panel');
      if (!card || doc.getElementById('btn-neighbours')) return null;
      var btn = el('button', 'btn-dismiss', 'NEIGHBOURS');
      btn.id = 'btn-neighbours';
      btn.setAttribute('title', 'Objects that come within ' + PROX_RADIUS_KM + ' km in the next ' +
        PROX_HOURS + ' h (Relative Motion panel)');
      btn.addEventListener('click', function () {
        var id = ui.selectedId;
        if ((id === null || id === undefined) && ctx.satEngine) id = ctx.satEngine.selectedId;
        findNeighbours(id);
      });
      var pin = doc.getElementById('btn-pin');
      if (pin && pin.parentNode === card) card.insertBefore(btn, pin); else card.appendChild(btn);
      return btn;
    }

    ui.onOpen = function (e) {
      var ev = (e && e.detail) || (typeof ctx.getConjunction === 'function' ? ctx.getConjunction() : null);
      followConjunction(ev);
    };
    ui.onSelected = function (e) {
      if (e && e.detail && e.detail.noradId !== undefined) ui.selectedId = e.detail.noradId;
    };
    ui.onDeselected = function () { ui.selectedId = null; };
    ui.cardButton = addCardButton();
    ui.loadPair = loadPair;
    ui.findNeighbours = findNeighbours;
    ui.followConjunction = followConjunction;
    return ui;
  }

  function detach(ui) {
    var doc = global.document;
    if (!ui || !doc || typeof doc.removeEventListener !== 'function') return;
    doc.removeEventListener('sda:conjunction-open', ui.onOpen);
    doc.removeEventListener('sda:satellite-selected', ui.onSelected);
    doc.removeEventListener('sda:satellite-deselected', ui.onDeselected);
    if (ui.cardButton && ui.cardButton.parentNode) ui.cardButton.parentNode.removeChild(ui.cardButton);
    if (ui.root && ui.root.parentNode) ui.root.parentNode.removeChild(ui.root);
  }

  function init(ctx) {
    try {
      if (!ctx || !ctx.mount || typeof ctx.mount.appendChild !== 'function') return false;
      injectStyle();
      detach(current);
      var ui = createPanel(ctx);
      ctx.mount.appendChild(ui.root);
      var doc = global.document;
      if (doc && typeof doc.addEventListener === 'function') {
        doc.addEventListener('sda:conjunction-open', ui.onOpen);
        doc.addEventListener('sda:satellite-selected', ui.onSelected);
        doc.addEventListener('sda:satellite-deselected', ui.onDeselected);
      }
      current = ui;
      if (ctx.satEngine && ctx.satEngine.selectedId !== undefined) {
        ui.selectedId = ctx.satEngine.selectedId;
      }
      if (typeof ctx.getConjunction === 'function' && ctx.getConjunction()) {
        ui.followConjunction(ctx.getConjunction());
      }
      return true;
    } catch (err) {
      return false;
    }
  }

  function setEnabled(on) {
    if (current && current.root) current.root.style.display = on === false ? 'none' : '';
  }

  global.SDARelMotion = {
    init: init,
    setEnabled: setEnabled,
    plotBounds: plotBounds,
    cheapest: cheapest,
    targetFor: targetFor,
    fmtKm: fmtKm,
    fmtLead: fmtLead,
    burnLabel: burnLabel,
    loadPair: function (p, s, when, label) {
      return current ? current.loadPair(p, s, when, label) : Promise.resolve(false);
    },
    findNeighbours: function (id) {
      return current ? current.findNeighbours(id) : Promise.resolve(false);
    }
  };
})(typeof window !== 'undefined' ? window : this);
