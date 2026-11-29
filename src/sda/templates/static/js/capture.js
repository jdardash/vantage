// Movie maker and high-resolution capture for the Vantage globe (Google Earth
// Pro's Movie Maker and "Save high resolution image", free and in the browser).
//
// saveImage(scale): raises viewer.resolutionScale (1, 2 or 4 times the screen)
// and, for that render, asks the globe and any 3D tileset for proportionally
// finer tiles, so a 4x image carries real detail rather than an upsampled
// screen. The canvas is read inside scene.postRender (the WebGL buffer is not
// preserved between frames, the same approach as maptools.js screenshot()),
// the on-screen credits are drawn along the bottom edge, and every setting is
// restored before the promise settles, on failure too. A scale the GPU cannot
// draw is lowered to the largest that fits, and the panel says so.
//
// record(seconds, fps): MediaRecorder on captureStream(fps) of a 2D canvas the
// globe is copied into each frame, so the credits (and a running tour's
// caption) are burnt into the movie. WebM VP9 where the browser has it, VP8
// otherwise. At most 120 s; a red REC badge counts up and Esc stops early.
// Chrome writes WebM with no duration, so players cannot seek it; the file
// head gets a Duration element before it is saved (the approach of
// keeptrack.space's screen recorder, rewritten here, see THIRD_PARTY.md).
//
// "Record tour" plays tour.js's live tour while recording and stops with it,
// after one full loop, or at the 120 s cap.
//
// Files: vantage-<UTC time>-<lat>-<lon>.png or .webm, from fileName().
// Text is only ever set with textContent.

(function (global) {
  'use strict';

  var PANEL_TITLE = 'Movie and print';
  var STYLE_ID = 'sda-capture-style';
  var BADGE_ID = 'sda-rec-badge';
  var STORE_KEY = 'sda.capture.v1';
  var SCALES = [1, 2, 4];
  var FPS_CHOICES = [30, 60];
  var MAX_SECONDS = 120;
  var DEFAULT_SECONDS = 15;
  var MIME_ORDER = ['video/webm;codecs=vp9', 'video/webm;codecs=vp8', 'video/webm'];
  var SIZES = {
    screen: { label: 'Screen size', w: 0, h: 0 },
    hd: { label: '1280 x 720', w: 1280, h: 720 },
    fhd: { label: '1920 x 1080', w: 1920, h: 1080 }
  };
  var FALLBACK_MAX_PX = 8192;
  var HEAD_BYTES = 65536;
  var timing = { tilesMs: 15000, frameMs: 5000, badgeMs: 250, tourPollMs: 500, restartMs: 2000,
    startMs: 20000 };
  var clockFn = function () { return Date.now(); };

  function finite(v) { return typeof v === 'number' && isFinite(v); }
  function pad2(n) { return (n < 10 ? '0' : '') + n; }

  // ---------------------------------------------------------------------
  // Pure helpers
  // ---------------------------------------------------------------------

  // ISO 8601 basic form in UTC ('20261123T101500Z'): no colons, so the name is
  // valid on Windows too.
  function compactIso(timeIso) {
    var d = timeIso instanceof Date ? timeIso : new Date(timeIso);
    if (!finite(d.getTime())) return 'unknown-time';
    return d.getUTCFullYear() + pad2(d.getUTCMonth() + 1) + pad2(d.getUTCDate()) + 'T' +
      pad2(d.getUTCHours()) + pad2(d.getUTCMinutes()) + pad2(d.getUTCSeconds()) + 'Z';
  }

  // Hemisphere letters instead of a sign, so '-' only ever separates parts.
  function coordPart(v, pos, neg) {
    if (!finite(v)) return 'x';
    var a = Math.abs(v).toFixed(4);
    if (Number(a) === 0) return '0.0000' + pos;
    return a + (v < 0 ? neg : pos);
  }

  function fileName(timeIso, lat, lon, ext) {
    var e = String(ext || 'png').replace(/[^a-z0-9]/gi, '').toLowerCase() || 'png';
    var la = finite(lat) ? Math.max(-90, Math.min(90, lat)) : NaN;
    var lo = finite(lon) ? ((lon + 540) % 360) - 180 : NaN;
    if (finite(lon) && lo === -180 && lon > 0) lo = 180;
    return 'vantage-' + compactIso(timeIso) + '-' + coordPart(la, 'N', 'S') + '-' +
      coordPart(lo, 'E', 'W') + '.' + e;
  }

  function clampScale(s) {
    var n = Number(s);
    if (!finite(n) || n <= 1) return 1;
    if (n >= 4) return 4;
    return n >= 2 ? 2 : 1;
  }

  function clampSeconds(s) {
    var n = Number(s);
    if (!finite(n) || n <= 0) return DEFAULT_SECONDS;
    return Math.max(1, Math.min(MAX_SECONDS, Math.round(n)));
  }

  function clampFps(f) {
    var n = Number(f);
    if (!finite(n) || n <= 0) return 30;
    return Math.max(1, Math.min(60, Math.round(n)));
  }

  // The first WebM type the browser can encode, VP9 before VP8, or '' for none.
  function pickMimeType(isSupported) {
    if (typeof isSupported !== 'function') return '';
    for (var i = 0; i < MIME_ORDER.length; i++) {
      var ok = false;
      try { ok = !!isSupported(MIME_ORDER[i]); } catch (e) { ok = false; }
      if (ok) return MIME_ORDER[i];
    }
    return '';
  }

  function codecLabel(mime) {
    if (/vp9/.test(mime)) return 'WebM VP9';
    if (/vp8/.test(mime)) return 'WebM VP8';
    return mime ? 'WebM' : 'none';
  }

  // The largest scale at most `want` whose drawing buffer fits maxW x maxH.
  function fitScale(w, h, want, maxW, maxH) {
    var s = clampScale(want);
    var mw = finite(maxW) && maxW > 0 ? maxW : FALLBACK_MAX_PX;
    var mh = finite(maxH) && maxH > 0 ? maxH : FALLBACK_MAX_PX;
    if (!finite(w) || !finite(h) || w <= 0 || h <= 0) return { scale: s, capped: false };
    var limit = Math.min(mw / w, mh / h);
    if (s <= limit) return { scale: s, capped: false };
    return { scale: Math.max(1, Math.floor(limit * 100) / 100), capped: true };
  }

  // Source rectangle that fills dw x dh from sw x sh without stretching (cover).
  function coverRect(sw, sh, dw, dh) {
    if (!(sw > 0 && sh > 0 && dw > 0 && dh > 0)) return { sx: 0, sy: 0, sw: sw, sh: sh };
    var want = dw / dh;
    if (sw / sh > want) {
      var cw = sh * want;
      return { sx: (sw - cw) / 2, sy: 0, sw: cw, sh: sh };
    }
    var ch = sw / want;
    return { sx: 0, sy: (sh - ch) / 2, sw: sw, sh: ch };
  }

  function evenDown(n) { n = Math.max(2, Math.floor(n)); return n - (n % 2); }

  // Output size for the movie: the screen, or a fixed frame. Always even.
  function movieSize(sizeKey, srcW, srcH) {
    var s = SIZES[sizeKey] || SIZES.screen;
    if (!s.w) return { w: evenDown(srcW), h: evenDown(srcH) };
    return { w: s.w, h: s.h };
  }

  function bitrate(w, h, fps) {
    return Math.round(Math.max(2e6, Math.min(25e6, w * h * fps * 0.2)));
  }

  function formatClock(ms) {
    var s = Math.max(0, Math.floor((finite(ms) ? ms : 0) / 1000));
    return Math.floor(s / 60) + ':' + pad2(s % 60);
  }

  // Greedy wrap into at most maxLines lines; the last is cut with '...'.
  function wrapLines(measure, text, maxW, maxLines) {
    var words = String(text || '').split(/\s+/).filter(Boolean);
    var lines = [];
    var line = '';
    for (var i = 0; i < words.length; i++) {
      var next = line ? line + ' ' + words[i] : words[i];
      if (!line || measure(next) <= maxW) { line = next; continue; }
      lines.push(line);
      line = words[i];
      if (lines.length === maxLines) { line = ''; break; }
    }
    var cut = i < words.length;
    if (line) lines.push(line);
    var last = lines.length - 1;
    if (last >= 0 && (cut || measure(lines[last]) > maxW)) {
      var t = lines[last];
      while (t.length > 1 && measure(t + '...') > maxW) t = t.slice(0, -1);
      lines[last] = t + '...';
    }
    return lines;
  }

  // ---- WebM duration -------------------------------------------------------
  // EBML ids (with their marker bits).
  var EBML_ID = 0x1a45dfa3;
  var SEGMENT_ID = 0x18538067;
  var INFO_ID = 0x1549a966;
  var SEEKHEAD_ID = 0x114d9b74;
  var CUES_ID = 0x1c53bb6b;
  var CLUSTER_ID = 0x1f43b675;
  var TIMECODE_SCALE_ID = 0x2ad7b1;
  var DURATION_ID = 0x4489;

  // An EBML variable-length integer at pos. Ids keep their marker bit; sizes
  // drop it and report the all-ones "unknown size" value.
  function vint(b, pos, isId) {
    var first = b[pos];
    if (first === undefined || first === 0) return null;
    var len = 1;
    var mask = 0x80;
    while (!(first & mask)) { len += 1; mask >>= 1; }
    if ((isId && len > 4) || pos + len > b.length) return null;
    var low = first & (mask - 1);
    var value = isId ? first : low;
    var ones = low === mask - 1;
    for (var i = 1; i < len; i++) {
      value = value * 256 + b[pos + i];
      ones = ones && b[pos + i] === 0xff;
    }
    return { value: value, length: len, unknown: !isId && ones };
  }

  function sizeBytes(value, len) {
    if (len < 1 || len > 8 || value >= Math.pow(2, 7 * len) - 1) return null;
    var out = new Uint8Array(len);
    var rest = value;
    for (var i = len - 1; i >= 0; i--) { out[i] = rest % 256; rest = Math.floor(rest / 256); }
    out[0] |= 0x80 >> (len - 1);
    return out;
  }

  // Walk to the Segment's Info element: {segSizePos, segSize, infoPos, infoId,
  // infoSize, dataPos} or null when the head is not a plain MediaRecorder WebM.
  function findInfo(b) {
    var id = vint(b, 0, true);
    if (!id || id.value !== EBML_ID) return null;
    var size = vint(b, id.length, false);
    if (!size || size.unknown) return null;
    var pos = id.length + size.length + size.value;
    var seg = vint(b, pos, true);
    if (!seg || seg.value !== SEGMENT_ID) return null;
    var segSizePos = pos + seg.length;
    var segSize = vint(b, segSizePos, false);
    if (!segSize) return null;
    pos = segSizePos + segSize.length;
    while (pos < b.length) {
      var cid = vint(b, pos, true);
      var csize = cid ? vint(b, pos + cid.length, false) : null;
      if (!cid || !csize || csize.unknown) return null;
      // Byte offsets in these would shift with an insertion before them.
      if (cid.value === SEEKHEAD_ID || cid.value === CUES_ID || cid.value === CLUSTER_ID) return null;
      var dataPos = pos + cid.length + csize.length;
      if (cid.value === INFO_ID) {
        if (dataPos + csize.value > b.length) return null;
        return { segSizePos: segSizePos, segSize: segSize, infoPos: pos, infoId: cid,
          infoSize: csize, dataPos: dataPos };
      }
      pos = dataPos + csize.value;
    }
    return null;
  }

  function infoChildren(b, loc) {
    var end = loc.dataPos + loc.infoSize.value;
    var out = { scale: 1000000, duration: null };
    var pos = loc.dataPos;
    while (pos < end) {
      var id = vint(b, pos, true);
      var size = id ? vint(b, pos + id.length, false) : null;
      if (!id || !size || size.unknown) return null;
      var data = pos + id.length + size.length;
      if (data + size.value > end) return null;
      if (id.value === TIMECODE_SCALE_ID && size.value >= 1 && size.value <= 6) {
        var v = 0;
        for (var i = 0; i < size.value; i++) v = v * 256 + b[data + i];
        if (v > 0) out.scale = v;
      } else if (id.value === DURATION_ID) {
        out.duration = { pos: data, size: size.value };
      }
      pos = data + size.value;
    }
    return out;
  }

  // A copy of `head` (the first bytes of a WebM) with Info's Duration set to
  // durationMs, or null when it cannot be done without touching later bytes.
  function webmWithDuration(head, durationMs) {
    if (!head || !finite(durationMs) || durationMs <= 0) return null;
    var b = head instanceof Uint8Array ? head : new Uint8Array(head);
    var loc = findInfo(b);
    if (!loc) return null;
    var kids = infoChildren(b, loc);
    if (!kids) return null;
    var ticks = durationMs * 1000000 / kids.scale;
    var out;
    if (kids.duration) {
      if (kids.duration.size !== 8 && kids.duration.size !== 4) return null;
      out = b.slice();
      var dv = new DataView(out.buffer, out.byteOffset + kids.duration.pos, kids.duration.size);
      if (kids.duration.size === 8) dv.setFloat64(0, ticks); else dv.setFloat32(0, ticks);
      return out;
    }
    var el = new Uint8Array(11);
    el[0] = 0x44; el[1] = 0x89; el[2] = 0x88;
    new DataView(el.buffer).setFloat64(3, ticks);
    var newInfoSize = sizeBytes(loc.infoSize.value + 11, loc.infoSize.length);
    if (!newInfoSize) {
      for (var l = 1; l <= 8 && !newInfoSize; l++) newInfoSize = sizeBytes(loc.infoSize.value + 11, l);
    }
    if (!newInfoSize) return null;
    var growth = 11 + newInfoSize.length - loc.infoSize.length;
    var segBytes = null;
    if (!loc.segSize.unknown) {
      segBytes = sizeBytes(loc.segSize.value + growth, loc.segSize.length);
      if (!segBytes) return null;
    }
    var infoEnd = loc.dataPos + loc.infoSize.value;
    var parts = segBytes
      ? [b.subarray(0, loc.segSizePos), segBytes,
        b.subarray(loc.segSizePos + loc.segSize.length, loc.infoPos)]
      : [b.subarray(0, loc.infoPos)];
    parts.push(b.subarray(loc.infoPos, loc.infoPos + loc.infoId.length), newInfoSize,
      b.subarray(loc.dataPos, infoEnd), el, b.subarray(infoEnd));
    var total = 0;
    parts.forEach(function (p) { total += p.length; });
    out = new Uint8Array(total);
    var at = 0;
    parts.forEach(function (p) { out.set(p, at); at += p.length; });
    return out;
  }

  // Info's Duration in milliseconds, or null.
  function webmDurationMs(bytes) {
    var b = bytes instanceof Uint8Array ? bytes : new Uint8Array(bytes);
    var loc = findInfo(b);
    var kids = loc ? infoChildren(b, loc) : null;
    if (!kids || !kids.duration) return null;
    var dv = new DataView(b.buffer, b.byteOffset + kids.duration.pos, kids.duration.size);
    var ticks = kids.duration.size === 8 ? dv.getFloat64(0) : dv.getFloat32(0);
    return ticks * kids.scale / 1000000;
  }

  // ---------------------------------------------------------------------
  // Module
  // ---------------------------------------------------------------------

  var CSS = [
    '#' + BADGE_ID + ' { position: fixed; top: 54px; left: 50%; transform: translateX(-50%); z-index: 60;',
    '  display: none; align-items: center; gap: 8px; padding: 5px 12px; background: rgba(0,0,0,0.78);',
    '  border: 1px solid #ff2a2a; color: #fff; font: 12px Roboto, "Segoe UI", sans-serif; letter-spacing: 2px;',
    '  pointer-events: none; }',
    '#' + BADGE_ID + '.on { display: flex; }',
    '#' + BADGE_ID + ' .sdarec-dot { width: 10px; height: 10px; border-radius: 50%; background: #ff2a2a;',
    '  animation: sdarec-blink 1s steps(2, start) infinite; }',
    '#' + BADGE_ID + ' .sdarec-hint { color: #c8b8a0; font-size: 10px; letter-spacing: 1px; }',
    '@keyframes sdarec-blink { to { visibility: hidden; } }',
    '.sdacapture-row { display: flex; gap: 6px; align-items: center; margin: 4px 0; flex-wrap: wrap; }',
    '.sdacapture-row span { font-size: 9px; color: var(--hud-dim, #a5abb3); min-width: 44px; }',
    '.sdacapture-row button { background: rgba(138,180,248,0.08); color: inherit;',
    '  border: 1px solid rgba(138,180,248,0.35); font: inherit; font-size: 10px; padding: 3px 8px; cursor: pointer; }',
    '.sdacapture-row button.rec { border-color: rgba(255,42,42,0.6); color: #ff6a6a; }',
    '.sdacapture-row select, .sdacapture-row input { background: rgba(0,0,0,0.4); color: inherit;',
    '  border: 1px solid rgba(138,180,248,0.25); font: inherit; font-size: 10px; padding: 2px 4px; }',
    '.sdacapture-row input { width: 48px; }',
    '.sdacapture-status { font-size: 9px; color: var(--hud-dim, #a5abb3); margin-top: 6px; }'
  ].join('\n');

  function el(doc, tag, className, text) {
    var n = doc.createElement(tag);
    if (className) n.className = className;
    if (text !== undefined) n.textContent = text;
    return n;
  }

  function errText(e) { return String((e && e.message) || e || 'unknown error'); }

  function createModule(ctx) {
    var doc = global.document;
    var viewer = ctx.viewer;
    var scene = viewer.scene;
    var m = { busy: false, rec: null, lastFile: '', lastSaved: null, settings: loadSettings() };

    function loadSettings() {
      var s = { scale: 2, seconds: DEFAULT_SECONDS, fps: 30, size: 'screen' };
      try {
        var raw = global.localStorage && global.localStorage.getItem(STORE_KEY);
        var v = raw ? JSON.parse(raw) : null;
        if (v) {
          s.scale = clampScale(v.scale);
          s.seconds = clampSeconds(v.seconds);
          s.fps = FPS_CHOICES.indexOf(v.fps) >= 0 ? v.fps : 30;
          s.size = SIZES[v.size] ? v.size : 'screen';
        }
      } catch (e) { /* defaults */ }
      return s;
    }

    function saveSettings() {
      try { if (global.localStorage) global.localStorage.setItem(STORE_KEY, JSON.stringify(m.settings)); } catch (e) { /* private mode */ }
    }

    function setStatus(text) { if (m.statusEl) m.statusEl.textContent = text; }

    function canvasEl() { return scene.canvas || viewer.canvas; }

    function requestRender() {
      if (typeof scene.requestRender === 'function') scene.requestRender();
    }

    function sceneDate() {
      try {
        var d = typeof ctx.simNow === 'function' ? ctx.simNow() : null;
        if (d instanceof Date && finite(d.getTime())) return d;
      } catch (e) { /* wall clock */ }
      return new Date(clockFn());
    }

    // The ground point at the centre of the view, else under the camera.
    function viewCentre() {
      var C = global.Cesium;
      var cam = viewer.camera;
      try {
        var cv = canvasEl();
        if (C && C.Cartesian2 && cam && typeof cam.pickEllipsoid === 'function' && cv) {
          var hit = cam.pickEllipsoid(new C.Cartesian2((cv.clientWidth || cv.width) / 2,
            (cv.clientHeight || cv.height) / 2));
          if (hit && C.Cartographic) {
            var g = C.Cartographic.fromCartesian(hit);
            if (g) return { lat: g.latitude * 180 / Math.PI, lon: g.longitude * 180 / Math.PI };
          }
        }
      } catch (e) { /* fall back */ }
      var c = cam && cam.positionCartographic;
      if (c && finite(c.latitude)) return { lat: c.latitude * 180 / Math.PI, lon: c.longitude * 180 / Math.PI };
      return { lat: NaN, lon: NaN };
    }

    function nameFor(ext) {
      var p = viewCentre();
      return fileName(new Date(clockFn()).toISOString(), p.lat, p.lon, ext);
    }

    // Every source on screen, as one line: the share card's attribution when
    // presentation.js is loaded (it adds clouds and the data layers), else the
    // basemap and Cesium credit text.
    function creditText() {
      var line = '';
      try {
        var sp = global.SDAPresent && typeof global.SDAPresent.shareParts === 'function'
          ? global.SDAPresent.shareParts() : null;
        if (sp && sp.attribution) line = String(sp.attribution);
      } catch (e) { line = ''; }
      if (!line) {
        var parts = [];
        var bc = doc.getElementById('basemap-credit');
        if (bc && bc.textContent) parts.push(String(bc.textContent));
        var cw = viewer.cesiumWidget && viewer.cesiumWidget.creditContainer;
        if (cw && cw.textContent) parts.push(String(cw.textContent));
        parts.push('Rendered with CesiumJS');
        line = parts.map(function (p) { return p.replace(/\s+/g, ' ').trim(); })
          .filter(Boolean).join('. ');
      }
      // The page's credit box already starts with 'Imagery:'; say it once.
      line = line.replace(/(Imagery:\s*)+/g, 'Imagery: ');
      var d = sceneDate();
      var when = d.toISOString().slice(0, 16).replace('T', ' ') + ' UTC';
      return 'VANTAGE  ' + when + '  ' + line;
    }

    // A translucent strip inside the bottom edge with the credits; k scales the
    // type with the image.
    function drawCredits(g, W, H, text, k) {
      var fs = Math.max(10, Math.round(12 * k));
      var pad = Math.round(8 * k);
      g.font = fs + 'px monospace';
      var lines = wrapLines(function (t) { return g.measureText(t).width; }, text, W - 2 * pad, 3);
      var lh = Math.round(fs * 1.35);
      var band = lines.length * lh + 2 * pad;
      g.fillStyle = 'rgba(0,0,0,0.62)';
      g.fillRect(0, H - band, W, band);
      g.fillStyle = '#f2e6cc';
      g.textBaseline = 'top';
      lines.forEach(function (l, i) { g.fillText(l, pad, H - band + pad + i * lh); });
      return band;
    }

    // tour.js's caption is a DOM element, so it is drawn into movie frames here.
    function tourCaption() {
      var cap = doc.getElementById('sda-tour-caption');
      if (!cap || !cap.classList || !cap.classList.contains('on')) return null;
      var out = {};
      (function walk(n) {
        (n.children || []).forEach(function (c) {
          var m2 = /sdatour-(kicker|title|line|source)/.exec(c.className || '');
          if (m2) out[m2[1]] = String(c.textContent || '');
          walk(c);
        });
      })(cap);
      return out.title ? out : null;
    }

    function drawCaption(g, W, H, cap, bottomBand, k) {
      var pad = Math.round(14 * k);
      var rows = [
        [cap.kicker, Math.round(10 * k), '#e8eaed'],
        [cap.title, Math.round(20 * k), '#ffffff'],
        [cap.line, Math.round(13 * k), '#f2e6cc'],
        [cap.source, Math.round(10 * k), '#a89a7c']
      ].filter(function (r) { return r[0]; });
      var w = 0;
      var h = 0;
      rows.forEach(function (r) {
        g.font = (r[1] >= 20 * k ? 'bold ' : '') + r[1] + 'px monospace';
        w = Math.max(w, g.measureText(r[0]).width);
        h += Math.round(r[1] * 1.4);
      });
      w = Math.min(W - 4 * pad, w + 2 * pad);
      h += 2 * pad;
      var x = Math.round((W - w) / 2);
      var y = H - bottomBand - h - Math.round(30 * k);
      g.fillStyle = 'rgba(0,0,0,0.72)';
      g.fillRect(x, y, w, h);
      g.fillStyle = '#8ab4f8';
      g.fillRect(x, y, Math.max(2, Math.round(3 * k)), h);
      var yy = y + pad;
      g.textBaseline = 'top';
      rows.forEach(function (r) {
        g.font = (r[1] >= 20 * k ? 'bold ' : '') + r[1] + 'px monospace';
        g.fillStyle = r[2];
        g.fillText(r[0], x + pad, yy);
        yy += Math.round(r[1] * 1.4);
      });
    }

    function toBlob(cv, type) {
      return new Promise(function (resolve, reject) {
        if (typeof cv.toBlob === 'function') {
          cv.toBlob(function (b) { if (b) resolve(b); else reject(new Error('The browser made no image')); }, type);
          return;
        }
        try {
          var url = cv.toDataURL(type);
          var bin = global.atob(url.split(',')[1]);
          var bytes = new Uint8Array(bin.length);
          for (var i = 0; i < bin.length; i++) bytes[i] = bin.charCodeAt(i);
          resolve(new global.Blob([bytes], { type: type }));
        } catch (e) { reject(e); }
      });
    }

    function download(blob, name) {
      try {
        var url = global.URL.createObjectURL(blob);
        var a = el(doc, 'a');
        a.href = url;
        a.download = name;
        a.style.display = 'none';
        doc.body.appendChild(a);
        if (typeof a.click === 'function') a.click();
        doc.body.removeChild(a);
        global.setTimeout(function () { try { global.URL.revokeObjectURL(url); } catch (e) { /* gone */ } }, 10000);
        return true;
      } catch (e) {
        setStatus('Download failed: ' + errText(e));
        return false;
      }
    }

    function maxDims() {
      var L = global.Cesium && global.Cesium.ContextLimits;
      var w = L && finite(L.maximumViewportWidth) ? L.maximumViewportWidth : FALLBACK_MAX_PX;
      var h = L && finite(L.maximumViewportHeight) ? L.maximumViewportHeight : FALLBACK_MAX_PX;
      var rb = L && finite(L.maximumRenderbufferSize) ? L.maximumRenderbufferSize : 0;
      if (rb > 0) { w = Math.min(w, rb); h = Math.min(h, rb); }
      return { w: w, h: h };
    }

    // 3D tilesets in the scene (the photoreal city, OSM buildings).
    function tilesets() {
      var out = [];
      var p = scene.primitives;
      if (!p) return out;
      var n = typeof p.length === 'number' ? p.length : (p.list ? p.list.length : 0);
      for (var i = 0; i < n; i++) {
        var x = typeof p.get === 'function' ? p.get(i) : p.list[i];
        if (x && finite(x.maximumScreenSpaceError) && 'tilesLoaded' in x) out.push(x);
      }
      return out;
    }

    function tilesReady(sets) {
      var g = scene.globe;
      if (g && g.show !== false && g.tilesLoaded === false) return false;
      for (var i = 0; i < sets.length; i++) if (sets[i].show !== false && sets[i].tilesLoaded === false) return false;
      return true;
    }

    // ---- high-resolution image -------------------------------------------------

    function saveImage(scale, opts) {
      opts = opts || {};
      if (m.busy) return Promise.reject(new Error('A capture is already running'));
      if (m.rec) return Promise.reject(new Error('Stop the recording before saving an image'));
      if (barred()) { setStatus(barred()); return Promise.reject(new Error(barred())); }
      var src0 = canvasEl();
      if (!src0) return Promise.reject(new Error('The globe has no canvas'));
      var want = clampScale(scale);
      var dims = maxDims();
      var fit = fitScale(src0.width, src0.height, want, dims.w, dims.h);
      var s = fit.scale;
      var W0 = src0.width;
      var orig = { scale: viewer.resolutionScale, globeSse: scene.globe ? scene.globe.maximumScreenSpaceError : undefined };
      var sets = s > 1 && opts.fineTiles !== false ? tilesets() : [];
      var setSse = sets.map(function (t) { return t.maximumScreenSpaceError; });
      var wait = s > 1 && opts.fineTiles !== false ? (finite(opts.waitMs) ? opts.waitMs : timing.tilesMs) : 0;
      m.busy = true;
      setStatus(s > 1 ? 'Rendering at ' + s + 'x, loading finer tiles...' : 'Saving the view...');

      return new Promise(function (resolve, reject) {
        var remove = null;
        var done = false;
        var started = clockFn();
        var watchdog = null;

        function restore() {
          viewer.resolutionScale = orig.scale;
          if (scene.globe && orig.globeSse !== undefined) scene.globe.maximumScreenSpaceError = orig.globeSse;
          sets.forEach(function (t, i) { t.maximumScreenSpaceError = setSse[i]; });
          requestRender();
        }

        function finish(err, value) {
          if (done) return;
          done = true;
          if (typeof remove === 'function') remove();
          if (watchdog) global.clearTimeout(watchdog);
          restore();
          m.busy = false;
          if (err) {
            setStatus('Image failed: ' + errText(err));
            reject(err);
          } else {
            resolve(value);
          }
        }

        function grab() {
          if (done) return;
          if (barred()) { finish(new Error(barred())); return; }
          var src = canvasEl();
          var resized = s === 1 || src.width >= Math.floor(W0 * s * 0.98);
          var waited = clockFn() - started;
          // Another module (visuals.js's frame-rate governor) may lower the
          // scale while the big frames are slow; hold it until the grab.
          if (s > 1 && viewer.resolutionScale !== orig.scale * s) viewer.resolutionScale = orig.scale * s;
          if (!resized && waited < timing.frameMs) { requestRender(); return; }
          if (!tilesReady(sets) && waited < wait) { requestRender(); return; }
          var out;
          try {
            // Same tick as the render: the WebGL buffer is still valid here.
            out = doc.createElement('canvas');
            out.width = src.width;
            out.height = src.height;
            var g = out.getContext && out.getContext('2d');
            if (!g) throw new Error('2D canvas is not available');
            g.drawImage(src, 0, 0);
            drawCredits(g, out.width, out.height, creditText(), out.width / Math.max(1, W0));
          } catch (e) {
            finish(e);
            return;
          }
          var name = nameFor('png');
          var w = out.width;
          var h = out.height;
          var got = Math.round(w / Math.max(1, W0) * 100) / 100;
          var short = got < s * 0.98;
          // Restore before the slow PNG encode so the globe is back at once.
          if (typeof remove === 'function') { remove(); remove = null; }
          restore();
          toBlob(out, 'image/png').then(function (blob) {
            m.lastFile = name;
            m.lastSaved = { name: name, width: w, height: h, scale: got, bytes: blob.size };
            if (opts.download !== false) download(blob, name);
            setStatus('Saved ' + name + ' (' + w + ' x ' + h + ')' +
              (short ? '; the globe did not draw at ' + s + 'x in ' + Math.round(timing.frameMs / 1000) +
                ' s, so this is ' + got + 'x.'
                : fit.capped ? '; ' + want + 'x is over this graphics card\'s ' + dims.w +
                  ' px limit, so it was saved at ' + s + 'x.' : '.'));
            finish(null, blob);
          }, function (e) { finish(e); });
        }

        try {
          remove = scene.postRender.addEventListener(grab);
          if (s > 1) {
            viewer.resolutionScale = orig.scale * s;
            if (opts.fineTiles !== false) {
              if (scene.globe && finite(orig.globeSse)) scene.globe.maximumScreenSpaceError = orig.globeSse / s;
              sets.forEach(function (t, i) { t.maximumScreenSpaceError = setSse[i] / s; });
            }
          }
          requestRender();
          watchdog = global.setTimeout(function () {
            finish(new Error('the globe drew no frame in ' + Math.round((wait + timing.frameMs) / 1000) + ' s'));
          }, wait + timing.frameMs + 1000);
        } catch (e) {
          finish(e);
        }
      });
    }

    // ---- movie -------------------------------------------------------------------

    function showBadge(on) {
      var b = doc.getElementById(BADGE_ID);
      if (!b && on) {
        b = el(doc, 'div');
        b.id = BADGE_ID;
        b.appendChild(el(doc, 'span', 'sdarec-dot'));
        m.badgeText = el(doc, 'span', 'sdarec-text', 'REC');
        b.appendChild(m.badgeText);
        b.appendChild(el(doc, 'span', 'sdarec-hint', 'Esc stops'));
        doc.body.appendChild(b);
      }
      if (b) b.classList.toggle('on', !!on);
    }

    function updateBadge() {
      var r = m.rec;
      if (!r || !m.badgeText) return;
      m.badgeText.textContent = r.liveAt
        ? 'REC ' + formatClock(clockFn() - r.liveAt) + ' / ' + formatClock(r.plannedMs)
        : 'REC starting';
    }

    // Google's tiles may not leave the map (static/js/credits.js). No credits, no picture.
    function barred() {
      var credits = global.SDACredits;
      return credits && typeof credits.barred === 'function' ? credits.barred('export')
        : 'The credits did not load, so it is not known whose picture this is and nothing is saved.';
    }

    function record(seconds, opts) {
      opts = opts || {};
      if (barred()) { setStatus(barred()); return Promise.reject(new Error(barred())); }
      if (m.rec) return Promise.reject(new Error('Already recording'));
      if (m.busy) return Promise.reject(new Error('A capture is already running'));
      var MR = global.MediaRecorder;
      if (typeof MR !== 'function') {
        return Promise.reject(new Error('This browser cannot record video (no MediaRecorder); try Chrome, Edge or Firefox.'));
      }
      var mime = pickMimeType(MR.isTypeSupported ? function (t) { return MR.isTypeSupported(t); } : null);
      if (!mime) return Promise.reject(new Error('This browser records no WebM video.'));
      var src = canvasEl();
      if (!src) return Promise.reject(new Error('The globe has no canvas'));
      var secs = clampSeconds(seconds);
      var fps = clampFps(opts.fps || m.settings.fps);
      var size = movieSize(opts.size || m.settings.size, src.width, src.height);
      var out = doc.createElement('canvas');
      out.width = size.w;
      out.height = size.h;
      var g = out.getContext && out.getContext('2d');
      if (!g || typeof out.captureStream !== 'function') {
        return Promise.reject(new Error('This browser cannot record a canvas.'));
      }
      var r = { mime: mime, fps: fps, plannedMs: secs * 1000, startedAt: clockFn(), liveAt: 0,
        chunks: [], reason: '', width: size.w, height: size.h, credit: creditText(),
        creditAt: clockFn(), download: opts.download, name: nameFor('webm'), restarts: 0 };
      var stream;
      try {
        stream = out.captureStream(fps);
      } catch (e) {
        return Promise.reject(e);
      }
      var recOpts = { mimeType: mime, videoBitsPerSecond: bitrate(size.w, size.h, fps) };
      var k = size.w / 1280 > 1 ? size.w / 1280 : 1;

      function frame() {
        if (barred()) { stop('barred'); return; }
        var c = canvasEl();
        try {
          var cr = coverRect(c.width, c.height, size.w, size.h);
          g.drawImage(c, cr.sx, cr.sy, cr.sw, cr.sh, 0, 0, size.w, size.h);
          if (clockFn() - r.creditAt > 2000) { r.credit = creditText(); r.creditAt = clockFn(); }
          var band = drawCredits(g, size.w, size.h, r.credit, k);
          var cap = tourCaption();
          if (cap) drawCaption(g, size.w, size.h, cap, band, k);
          r.frames = (r.frames || 0) + 1;
        } catch (e) { /* skip this frame */ }
      }

      function onKey(evt) {
        if (evt && (evt.key === 'Escape' || evt.key === 'Esc')) {
          if (evt.preventDefault) evt.preventDefault();
          stop('esc');
        }
      }

      // The clock starts with the first encoded data, so a movie is as long as
      // asked even when the encoder is slow to come up.
      function goLive() {
        if (r.liveAt || r.stopping) return;
        r.liveAt = clockFn();
        if (r.startTimer) { global.clearTimeout(r.startTimer); r.startTimer = null; }
        r.stopTimer = global.setTimeout(function () { stop('time'); }, r.plannedMs);
        updateBadge();
      }

      // A recorder made before the browser's encoder is ready can stay empty for
      // good (seen in Chromium: nothing for the first few seconds of a page's
      // first recording), so an empty one is replaced every restartMs.
      function startRecorder() {
        var rec = new MR(stream, recOpts);
        rec.ondataavailable = function (e) {
          if (rec !== r.recorder || !e || !e.data || !e.data.size) return;
          r.chunks.push(e.data);
          goLive();
        };
        rec.onerror = function (e) {
          if (rec !== r.recorder) return;
          r.error = (e && e.error) || new Error('the recorder failed');
          stop('error');
        };
        rec.onstop = function () { if (rec === r.recorder) finishRecording(r); };
        r.recorder = rec;
        rec.start(1000);
      }

      function watchStart() {
        r.startTimer = global.setTimeout(function () {
          r.startTimer = null;
          if (r.liveAt || r.stopping) return;
          if (clockFn() - r.startedAt >= timing.startMs) {
            r.error = new Error('the browser\'s video encoder did not start; try again');
            stop('no data');
            return;
          }
          var old = r.recorder;
          r.recorder = null;
          try { old.stop(); } catch (e) { /* already stopped */ }
          r.restarts += 1;
          try { startRecorder(); } catch (e) { r.error = e; stop('error'); return; }
          watchStart();
        }, timing.restartMs);
      }

      var savedRenderMode = scene.requestRenderMode;
      return new Promise(function (resolve, reject) {
        r.resolve = resolve;
        r.reject = reject;
        m.rec = r;
        r.removeFrame = scene.postRender.addEventListener(frame);
        if (savedRenderMode) scene.requestRenderMode = false;   // every frame, not only on change
        r.restoreRenderMode = function () { if (savedRenderMode) scene.requestRenderMode = savedRenderMode; };
        doc.addEventListener('keydown', onKey, true);
        r.removeKey = function () { doc.removeEventListener('keydown', onKey, true); };
        frame();
        try {
          startRecorder();
        } catch (e) {
          cleanup(r);
          m.rec = null;
          reject(e);
          return;
        }
        if (!r.liveAt) watchStart();
        r.badgeTimer = global.setInterval(updateBadge, timing.badgeMs);
        showBadge(true);
        updateBadge();
        if (m.recBtn) m.recBtn.textContent = 'STOP';
        setStatus('Recording ' + codecLabel(mime) + ' at ' + size.w + ' x ' + size.h + ', ' + fps +
          ' fps, up to ' + secs + ' s. Esc stops.');
        if (typeof opts.onStart === 'function') opts.onStart(r);
      });
    }

    // A reload would throw the movie away (recover.js); stopping it here saves what there is.
    function keepRecording() {
      var r = m.rec;
      if (!r) return Promise.resolve();
      var was = r.resolve, no = r.reject;
      return new Promise(function (resolve, reject) {
        r.resolve = function (blob) { was(blob); resolve(); };
        r.reject = function (err) { no(err); reject(err); };
        stop('the globe stopped');
      });
    }
    if (global.SDARecover && global.SDARecover.unsaved) {
      global.SDARecover.unsaved('capture', function () { return m.rec ? { what: 'the recording' } : null; }, null, keepRecording);
    }

    function cleanup(r) {
      if (r.stopTimer) { global.clearTimeout(r.stopTimer); r.stopTimer = null; }
      if (r.startTimer) { global.clearTimeout(r.startTimer); r.startTimer = null; }
      if (r.badgeTimer) { global.clearInterval(r.badgeTimer); r.badgeTimer = null; }
      if (r.tourTimer) { global.clearInterval(r.tourTimer); r.tourTimer = null; }
      if (typeof r.removeFrame === 'function') { r.removeFrame(); r.removeFrame = null; }
      if (typeof r.removeKey === 'function') { r.removeKey(); r.removeKey = null; }
      if (typeof r.restoreRenderMode === 'function') { r.restoreRenderMode(); r.restoreRenderMode = null; }
      showBadge(false);
      if (m.recBtn) m.recBtn.textContent = 'RECORD';
    }

    function stop(reason) {
      var r = m.rec;
      if (!r || r.stopping) return false;
      r.stopping = true;
      r.reason = reason || 'stopped';
      r.endedAt = clockFn();
      cleanup(r);
      setStatus('Finishing the movie...');
      try {
        if (r.recorder && r.recorder.state !== 'inactive') r.recorder.stop(); else finishRecording(r);
      } catch (e) {
        r.error = e;
        finishRecording(r);
      }
      if (typeof r.onStop === 'function') { try { r.onStop(r.reason); } catch (e) { /* tour gone */ } }
      return true;
    }

    function finishRecording(r) {
      if (r.finished) return;
      r.finished = true;
      if (m.rec === r) m.rec = null;
      var ms = (r.endedAt || clockFn()) - (r.liveAt || r.startedAt);
      if (r.error && !r.chunks.length) {
        setStatus('Recording failed: ' + errText(r.error));
        r.reject(r.error);
        return;
      }
      if (!r.chunks.length) {
        var none = new Error('the browser produced no video data');
        setStatus('Recording failed: ' + none.message + '.');
        r.reject(none);
        return;
      }
      var raw = new global.Blob(r.chunks, { type: 'video/webm' });
      var name = r.name;   // where and when the recording started
      patchDuration(raw, ms).then(function (blob) {
        m.lastFile = name;
        m.lastSaved = { name: name, width: r.width, height: r.height, ms: ms, bytes: blob.size,
          codec: codecLabel(r.mime), reason: r.reason, seekable: blob !== raw };
        if (r.download !== false) download(blob, name);
        setStatus('Saved ' + name + ' (' + formatClock(ms) + ', ' + r.width + ' x ' + r.height + ', ' +
          codecLabel(r.mime) + ')' + (r.reason === 'esc' ? ', stopped with Esc.' : '.'));
        r.resolve(blob);
      });
    }

    // Duration in the file head so players can seek; the raw file if not.
    function patchDuration(blob, ms) {
      if (typeof blob.slice !== 'function') return Promise.resolve(blob);
      var head = blob.slice(0, HEAD_BYTES);
      var read = typeof head.arrayBuffer === 'function' ? head.arrayBuffer() : Promise.reject(new Error('no reader'));
      return read.then(function (buf) {
        var patched = webmWithDuration(new Uint8Array(buf), ms);
        if (!patched) return blob;
        return new global.Blob([patched, blob.slice(HEAD_BYTES)], { type: 'video/webm' });
      }).catch(function () { return blob; });
    }

    // Plays the live tour while recording; one full loop, the cap, Esc, or any
    // input that stops the tour ends the movie.
    function recordTour(opts) {
      opts = opts || {};
      var T = global.SDATour;
      if (!T || typeof T.start !== 'function') return Promise.reject(new Error('The tour is not loaded on this page.'));
      if (m.rec) return Promise.reject(new Error('Already recording'));
      var p = record(MAX_SECONDS, { fps: opts.fps, size: opts.size, onStart: function (r) {
        r.onStop = function () { if (T.isRunning && T.isRunning()) T.stop(); };
        var seen = false;
        r.tourTimer = global.setInterval(function () {
          var running = T.isRunning ? T.isRunning() : false;
          var st = typeof T.state === 'function' ? T.state() : null;
          if (running) seen = true;
          if ((seen && !running) || (st && st.cycle >= 1)) stop(running ? 'tour looped' : 'tour ended');
        }, timing.tourPollMs);
      } });
      if (m.rec) {
        m.rec.download = opts.download;
        var started = T.isRunning && T.isRunning() ? true : T.start();
        if (!started) { stop('no tour'); }
        setStatus('Recording the live tour, up to ' + MAX_SECONDS + ' s. Esc stops.');
      }
      return p;
    }

    // ---- panel -----------------------------------------------------------------

    function select(choices, value, onChange) {
      var s = el(doc, 'select');
      choices.forEach(function (c) {
        var o = el(doc, 'option', '', c[1]);
        o.value = String(c[0]);
        s.appendChild(o);
      });
      s.value = String(value);
      s.addEventListener('change', function () { onChange(s.value); });
      return s;
    }

    function button(text, title, fn, cls) {
      var b = el(doc, 'button', cls || '', text);
      b.type = 'button';
      b.title = title;
      b.addEventListener('click', function (evt) {
        if (evt && evt.stopPropagation) evt.stopPropagation();
        fn();
      });
      return b;
    }

    function report(p) {
      p.then(function () { /* status set */ }, function (e) { setStatus(errText(e)); });
    }

    function buildPanel() {
      var root = el(doc, 'div', 'panel collapsed sdacapture');
      root.appendChild(el(doc, 'h3', '', PANEL_TITLE));
      var body = el(doc, 'div', 'panel-body');
      root.appendChild(body);

      var r1 = el(doc, 'div', 'sdacapture-row');
      r1.appendChild(el(doc, 'span', '', 'Image'));
      m.scalePick = select(SCALES.map(function (s) { return [s, s + 'x screen']; }), m.settings.scale,
        function (v) { m.settings.scale = clampScale(v); saveSettings(); });
      r1.appendChild(m.scalePick);
      r1.appendChild(button('SAVE IMAGE', 'Save the view as a PNG at 1, 2 or 4 times the screen, with the credits along the bottom',
        function () { report(saveImage(m.settings.scale)); }));
      body.appendChild(r1);

      var r2 = el(doc, 'div', 'sdacapture-row');
      r2.appendChild(el(doc, 'span', '', 'Movie'));
      var secs = el(doc, 'input');
      secs.type = 'number';
      secs.min = '1';
      secs.max = String(MAX_SECONDS);
      secs.value = String(m.settings.seconds);
      secs.title = 'Length in seconds, at most ' + MAX_SECONDS;
      secs.addEventListener('change', function () {
        m.settings.seconds = clampSeconds(secs.value);
        secs.value = String(m.settings.seconds);
        saveSettings();
      });
      r2.appendChild(secs);
      r2.appendChild(el(doc, 'span', '', 's'));
      m.fpsPick = select(FPS_CHOICES.map(function (f) { return [f, f + ' fps']; }), m.settings.fps,
        function (v) { m.settings.fps = clampFps(v); saveSettings(); });
      r2.appendChild(m.fpsPick);
      m.sizePick = select(Object.keys(SIZES).map(function (k2) { return [k2, SIZES[k2].label]; }), m.settings.size,
        function (v) { m.settings.size = SIZES[v] ? v : 'screen'; saveSettings(); });
      r2.appendChild(m.sizePick);
      body.appendChild(r2);

      var r3 = el(doc, 'div', 'sdacapture-row');
      m.recBtn = button('RECORD', 'Record the globe as a WebM movie; fly it yourself while it records', function () {
        if (m.rec) { stop('button'); return; }
        report(record(m.settings.seconds));
      }, 'rec');
      r3.appendChild(m.recBtn);
      r3.appendChild(button('RECORD TOUR', 'Play the live tour and record it as a movie', function () {
        if (m.rec) { stop('button'); return; }
        report(recordTour());
      }, 'rec'));
      body.appendChild(r3);

      var mime = pickMimeType(global.MediaRecorder && global.MediaRecorder.isTypeSupported
        ? function (t) { return global.MediaRecorder.isTypeSupported(t); } : null);
      m.statusEl = el(doc, 'div', 'sdacapture-status', mime
        ? 'Images up to 4x the screen. Movies in ' + codecLabel(mime) + ', up to ' + MAX_SECONDS + ' s; Esc stops.'
        : 'Images up to 4x the screen. This browser cannot record video.');
      body.appendChild(m.statusEl);
      return root;
    }

    if (!doc.getElementById(STYLE_ID)) {
      var st = doc.createElement('style');
      st.id = STYLE_ID;
      st.textContent = CSS;
      (doc.head || doc.body).appendChild(st);
    }
    m.root = buildPanel();
    m.saveImage = saveImage;
    m.record = record;
    m.recordTour = recordTour;
    m.stop = stop;
    m.state = function () {
      var r = m.rec;
      return { busy: m.busy, recording: !!r, plannedMs: r ? r.plannedMs : 0, mime: r ? r.mime : '',
        fps: r ? r.fps : 0, size: r ? [r.width, r.height] : null, lastFile: m.lastFile,
        lastSaved: m.lastSaved, settings: m.settings };
    };
    return m;
  }

  var current = null;

  function init(ctx) {
    try {
      if (!ctx || !ctx.mount || typeof ctx.mount.appendChild !== 'function') return false;
      if (!ctx.viewer || !ctx.viewer.scene) return false;
      current = createModule(ctx);
      ctx.mount.appendChild(current.root);
      return true;
    } catch (err) {
      return false;
    }
  }

  function notReady() { return Promise.reject(new Error('Movie and print is not running')); }

  global.SDACapture = {
    init: init,
    // Draws no layer; off stops a recording in progress.
    setEnabled: function (on) { if (current && !on) current.stop('off'); },
    saveImage: function (scale, opts) { return current ? current.saveImage(scale, opts) : notReady(); },
    record: function (seconds, fps, opts) {
      if (!current) return notReady();
      var o = opts || {};
      if (fps !== undefined) o.fps = fps;
      return current.record(seconds, o);
    },
    recordTour: function (opts) { return current ? current.recordTour(opts) : notReady(); },    stop: function () { return current ? current.stop('api') : false; },
    state: function () { return current ? current.state() : null; },
    _setClock: function (fn) { clockFn = typeof fn === 'function' ? fn : function () { return Date.now(); }; },
    _setTiming: function (t) { Object.keys(t || {}).forEach(function (k) { if (k in timing) timing[k] = t[k]; }); },
    SCALES: SCALES,
    MAX_SECONDS: MAX_SECONDS,
    MIME_ORDER: MIME_ORDER,
    fileName: fileName,
    compactIso: compactIso,
    clampScale: clampScale,
    clampSeconds: clampSeconds,
    pickMimeType: pickMimeType,
    fitScale: fitScale,
    coverRect: coverRect,
    movieSize: movieSize,
    formatClock: formatClock,
    wrapLines: wrapLines,
    webmWithDuration: webmWithDuration,
    webmDurationMs: webmDurationMs
  };
})(typeof window !== 'undefined' ? window : this);
