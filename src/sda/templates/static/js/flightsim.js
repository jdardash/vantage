// Flight simulator over the globe (Google parity plan, Task G11).
//
// Google Earth's flight simulator, free and in the browser: start from wherever the
// camera is, fly a light aircraft or a jet over the imagery and terrain, crash into a
// hill and be told where. W and S pitch (S lifts the nose, as in Google Earth), A and D
// roll, Shift and Ctrl (or Page Up and Page Down) throttle, C swaps cockpit and chase
// views, P pauses, H hides the HUD, Esc ends. Ctrl+Alt+A starts a flight, the Google
// Earth shortcut.
//
// The physics is one pure function, SDAFlightSim.step(state, input, dtS, aircraft):
// a coordinated turn at g tan(roll) / v, climb at v sin(pitch), speed eased 2% a step
// toward the throttle target, roll and pitch held within 60 and 30 degrees, position
// advanced on a sphere of the mean Earth radius. The frame loop runs it at a fixed
// 60 Hz with interpolation between steps, so the flight is equally smooth at 30, 60 or
// 144 frames a second, and the camera, the model and the HUD all read the same state
// inside the scene's preUpdate, so nothing lags a frame behind anything else.
//
// Ground contact uses the globe's terrain (globe.getHeight) and, a few times a second,
// scene.sampleHeight for 3D tiles (Google's photorealistic city or OSM buildings), with
// the aircraft itself excluded so the ray does not hit the aeroplane. A flat globe has
// the keyless terrain switched on through map tools first, and the panel says so.
//
// Donor: gev-worldcams src/flightSim (MIT, Copyright (c) 2026 Bilawal Sidhu, commit
// 5804ba8): the damped chase camera, the sampleHeight exclusion and its throttling,
// the edges-only HUD written at about 12 Hz. Rewritten here as an ES5 module on the
// plan's simpler flight model. Aircraft models: static/models/NOTICE.txt (CC BY 4.0).
(function (global) {
  'use strict';

  var G = 9.80665;
  var EARTH_RADIUS_M = 6371008.8;
  var D2R = Math.PI / 180;
  var R2D = 180 / Math.PI;
  var EASE_PER_STEP = 0.02;
  var STEP_S = 1 / 60;
  var MAX_FRAME_S = 0.25;
  var MAX_STEPS = 15;
  var ROLL_LIMIT_DEG = 60;
  var PITCH_LIMIT_DEG = 30;
  var CONTROL_RAMP_PER_S = 6;      // a key moves the stick to full in a sixth of a second
  var THROTTLE_SWEEP_S = 5;        // holding throttle runs the target from min to max in 5 s
  var GRACE_S = 1.5;               // terrain still loading under a new flight lifts it
  var MIN_AGL_M = 150;
  var WARN_AGL_M = 150;
  var SAMPLE_EVERY_S = 0.25;
  var TILE_SAMPLE_AGL_M = 600;   // 3D tiles are sampled only this low: a pick pass is not free
  var CHASE_DAMPING = 2.4;
  var HUD_TEXT_S = 0.08;
  var MPS_TO_KT = 1.943844;
  var M_TO_FT = 3.28084;
  var MPS_TO_FPM = 196.850394;
  var MODEL_BASE = 'static/models/';
  // The gev-worldcams aircraft lie nose toward the model's -Y once Cesium has turned
  // glTF Y-up into Z-up (static/js/models.js adds 180 to the heading for them). Their
  // lateral axis is therefore the model's X: Cesium's pitch (about Y) banks them and
  // Cesium's roll (about X) lifts or drops the nose. Checked in the browser on c172.glb.
  var MODEL_BANK_FROM_PITCH = 1;
  var MODEL_NOSE_FROM_ROLL = -1;
  var STYLE_ID = 'sdafs-style';
  var HUD_ID = 'sdafs-hud';
  var CRASH_ID = 'sdafs-crash';
  var PANEL_TITLE = 'FLIGHT SIMULATOR';

  var AIRCRAFT = {
    light: {
      cruiseMs: 70, minMs: 30, maxMs: 90,
      label: 'Light aircraft', modelName: 'Cessna 172', model: 'c172.glb', scale: 1.0,
      offsetDeg: 180, rollRateDeg: 45, pitchRateDeg: 12, startMaxM: 3000,
      chase: { back: 24, up: 6 },
      credit: '"Cessna 172" by e737, CC BY 4.0'
    },
    jet: {
      cruiseMs: 250, minMs: 70, maxMs: 600,
      label: 'Jet', modelName: 'Private jet', model: 'jet.glb', scale: 0.5,
      offsetDeg: 180, rollRateDeg: 60, pitchRateDeg: 10, startMaxM: 9000,
      chase: { back: 46, up: 11 },
      credit: '"Private Jet" by Nick the Name, CC BY 4.0'
    }
  };

  // ---------------------------------------------------------------- pure helpers

  function isNum(v) { return typeof v === 'number' && isFinite(v); }
  function num(v, d) { return isNum(v) ? v : d; }
  function clamp(v, lo, hi) { return v < lo ? lo : (v > hi ? hi : v); }
  function unit(v) { return isNum(v) ? clamp(v, -1, 1) : 0; }
  function wrap360(h) {
    var w = ((h % 360) + 360) % 360;
    return w >= 360 ? 0 : w;
  }
  function wrap180(lon) {
    if (lon >= -180 && lon < 180) return lon;
    return ((((lon + 180) % 360) + 360) % 360) - 180;
  }
  function angleDiff(from, to) {
    var d = wrap360(to - from);
    return d > 180 ? d - 360 : d;
  }
  function aircraftOf(a) {
    if (typeof a === 'string') return AIRCRAFT[a] || AIRCRAFT.light;
    return a && isNum(a.cruiseMs) ? a : AIRCRAFT.light;
  }

  // Great-circle destination from (lat, lon) along bearing for distM, on the sphere.
  function advance(latDeg, lonDeg, bearingDeg, distM) {
    if (!distM) return { lat: latDeg, lon: lonDeg };
    var d = distM / EARTH_RADIUS_M;
    var lat1 = latDeg * D2R;
    var lon1 = lonDeg * D2R;
    var th = bearingDeg * D2R;
    var sinLat2 = Math.sin(lat1) * Math.cos(d) + Math.cos(lat1) * Math.sin(d) * Math.cos(th);
    var lat2 = Math.asin(clamp(sinLat2, -1, 1));
    var lon2 = lon1 + Math.atan2(Math.sin(th) * Math.sin(d) * Math.cos(lat1),
      Math.cos(d) - Math.sin(lat1) * sinLat2);
    return { lat: lat2 * R2D, lon: wrap180(lon2 * R2D) };
  }

  // One step of the flight model. Pure: returns a new state, never touches its input.
  // state: {lon, lat, altM, headingDeg, pitchDeg, rollDeg, speedMs, targetMs?}
  // input: {pitch, roll, throttle}, each -1..1 (+1 is nose up, right roll, faster).
  function step(state, input, dtS, aircraft) {
    var a = aircraftOf(aircraft);
    var s = state || {};
    var inp = input || {};
    var dt = isNum(dtS) && dtS > 0 ? dtS : 0;
    var speed = clamp(num(s.speedMs, a.cruiseMs), a.minMs, a.maxMs);
    var roll = clamp(num(s.rollDeg, 0) + unit(inp.roll) * a.rollRateDeg * dt,
      -ROLL_LIMIT_DEG, ROLL_LIMIT_DEG);
    var pitch = clamp(num(s.pitchDeg, 0) + unit(inp.pitch) * a.pitchRateDeg * dt,
      -PITCH_LIMIT_DEG, PITCH_LIMIT_DEG);
    var sweep = (a.maxMs - a.minMs) / THROTTLE_SWEEP_S;
    var target = clamp(num(s.targetMs, speed) + unit(inp.throttle) * sweep * dt,
      a.minMs, a.maxMs);
    var turnDegS = G * Math.tan(roll * D2R) / speed * R2D;
    var heading = wrap360(num(s.headingDeg, 0) + turnDegS * dt);
    var climbMs = speed * Math.sin(pitch * D2R);
    var pos = advance(num(s.lat, 0), num(s.lon, 0), heading,
      speed * Math.cos(pitch * D2R) * dt);
    return {
      lon: pos.lon, lat: pos.lat, altM: num(s.altM, 0) + climbMs * dt,
      headingDeg: heading, pitchDeg: pitch, rollDeg: roll,
      speedMs: speed + (target - speed) * EASE_PER_STEP,
      targetMs: target, vsMs: climbMs
    };
  }

  // Earth's surface lies between the Dead Sea shore and Everest's summit; a pick ray
  // that misses everything can come back from the far side of the planet instead.
  function plausible(h) { return isNum(h) && h > -1000 && h < 9000; }

  function lerp(a, b, t) { return a + (b - a) * t; }

  function interp(a, b, t) {
    if (!a || t >= 1) return b;
    if (t <= 0) t = 0;
    return {
      lon: Math.abs(b.lon - a.lon) > 180 ? b.lon : lerp(a.lon, b.lon, t),
      lat: lerp(a.lat, b.lat, t), altM: lerp(a.altM, b.altM, t),
      headingDeg: wrap360(a.headingDeg + angleDiff(a.headingDeg, b.headingDeg) * t),
      pitchDeg: lerp(a.pitchDeg, b.pitchDeg, t), rollDeg: lerp(a.rollDeg, b.rollDeg, t),
      speedMs: lerp(a.speedMs, b.speedMs, t), targetMs: b.targetMs,
      vsMs: lerp(num(a.vsMs, 0), num(b.vsMs, 0), t)
    };
  }

  // ---------------------------------------------------------------- HUD text

  function commas(n) {
    var neg = n < 0;
    var s = String(Math.abs(n)).replace(/\B(?=(\d{3})+(?!\d))/g, ',');
    return (neg ? '-' : '') + s;
  }
  var HUD = {
    knots: function (ms) { return String(Math.round(num(ms, 0) * MPS_TO_KT)); },
    feet: function (m) { return commas(Math.round(num(m, 0) * M_TO_FT)); },
    fpm: function (ms) {
      var v = Math.round(num(ms, 0) * MPS_TO_FPM);
      if (v === 0) return '0';
      return (v > 0 ? '+' : '-') + commas(Math.abs(v));
    },
    heading: function (deg) {
      var h = Math.round(wrap360(num(deg, 0)));
      if (h === 0 || h === 360) return '360';
      return (h < 10 ? '00' : (h < 100 ? '0' : '')) + h;
    }
  };

  function coordText(lat, lon) {
    return Math.abs(lat).toFixed(4) + (lat >= 0 ? ' N, ' : ' S, ') +
      Math.abs(lon).toFixed(4) + (lon >= 0 ? ' E' : ' W');
  }
  function shortPlace(name) {
    if (typeof name !== 'string' || !name.trim()) return '';
    return name.split(',').map(function (p) { return p.trim(); }).filter(Boolean)
      .slice(0, 3).join(', ').slice(0, 120);
  }
  function durationText(s) {
    var t = Math.round(num(s, 0));
    var min = Math.floor(t / 60);
    return min ? min + ' min ' + (t % 60) + ' s' : t + ' s';
  }
  function distanceText(m) {
    return m >= 1000 ? (m / 1000).toFixed(1) + ' km' : Math.round(m) + ' m';
  }

  var CSS = [
    '.sdafs-row { display: flex; gap: 6px; align-items: center; margin: 4px 0; }',
    '.sdafs-row select, .sdafs-row button { background: rgba(255,176,0,0.08); color: var(--hud-color, #ffb000);',
    '  border: 1px solid rgba(255,176,0,0.35); font: inherit; font-size: 10px; padding: 3px 8px; cursor: pointer; }',
    '.sdafs-row select { flex: 1; }',
    '.sdafs-status { font-size: 9px; color: var(--hud-dim, #7a5500); margin-top: 6px; line-height: 1.4; }',
    '.sdafs-note { font-size: 9px; color: #a89a7c; margin-top: 3px; line-height: 1.4; }',
    // In flight the page's own panels and floats step aside, as Google Earth's do; the
    // globe (with its credits) and the view-mode overlays stay.
    'body.sdafs-flying > :not(#cesiumContainer):not(#' + HUD_ID + '):not(#' + CRASH_ID + ')' +
      ':not(.filter-overlay):not(script):not(style) { visibility: hidden !important; }',
    '#' + HUD_ID + ' { position: fixed; inset: 0; z-index: 45; pointer-events: none; overflow: hidden;',
    '  color: #9dffb0; font: 13px "JetBrains Mono", "Courier New", monospace; letter-spacing: 1px;',
    '  text-shadow: 0 0 3px rgba(0,0,0,0.9), 0 0 8px rgba(0,0,0,0.6); }',
    '#' + HUD_ID + '.off > :not(.sdafs-keep) { display: none; }',
    '#' + HUD_ID + ' .sdafs-ladder { position: absolute; left: 50%; top: 50%; width: 0; height: 0; }',
    '#' + HUD_ID + ' .sdafs-rung { position: absolute; left: -150px; width: 300px; height: 0;',
    '  border-top: 1.5px solid rgba(157,255,176,0.85); }',
    '#' + HUD_ID + ' .sdafs-rung.neg { border-top-style: dashed; }',
    '#' + HUD_ID + ' .sdafs-rung.zero { left: -420px; width: 840px; border-top-width: 2px; }',
    '#' + HUD_ID + ' .sdafs-rung span { position: absolute; top: -8px; font-size: 11px; }',
    '#' + HUD_ID + ' .sdafs-rung span.l { left: -30px; } #' + HUD_ID + ' .sdafs-rung span.r { right: -30px; }',
    '#' + HUD_ID + ' .sdafs-rung.zero span { display: none; }',
    '#' + HUD_ID + ' .sdafs-bore { position: absolute; left: 50%; top: 50%; width: 64px; height: 14px;',
    '  margin: -7px 0 0 -32px; border-bottom: 2px solid #9dffb0; }',
    '#' + HUD_ID + ' .sdafs-bore::after { content: ""; position: absolute; left: 26px; top: 3px; width: 10px; height: 10px;',
    '  border: 2px solid #9dffb0; border-radius: 50%; background: transparent; }',
    '#' + HUD_ID + ' .sdafs-top { position: absolute; top: 58px; left: 50%; width: 400px; margin-left: -200px;',
    '  text-align: center; }',
    '#' + HUD_ID + ' .sdafs-tape { position: relative; height: 26px; overflow: hidden;',
    '  border-bottom: 1px solid rgba(157,255,176,0.6); }',
    '#' + HUD_ID + ' .sdafs-strip { position: absolute; left: 0; top: 0; height: 26px; will-change: transform; }',
    '#' + HUD_ID + ' .sdafs-tick { position: absolute; bottom: 0; width: 0; height: 6px; border-left: 1px solid #9dffb0; }',
    '#' + HUD_ID + ' .sdafs-tick.major { height: 10px; }',
    '#' + HUD_ID + ' .sdafs-tick span { position: absolute; bottom: 11px; left: -14px; width: 28px;',
    '  text-align: center; font-size: 11px; }',
    '#' + HUD_ID + ' .sdafs-hdg { display: inline-block; margin-top: 4px; padding: 1px 8px;',
    '  border: 1px solid #9dffb0; background: rgba(0,0,0,0.35); font-size: 15px; }',
    '#' + HUD_ID + ' .sdafs-box { position: absolute; top: 50%; margin-top: -60px; width: 170px;',
    '  padding: 8px 10px; background: rgba(0,0,0,0.28); border: 1px solid rgba(157,255,176,0.55); }',
    '#' + HUD_ID + ' .sdafs-box.l { left: calc(50% - 470px); text-align: right; }',
    '#' + HUD_ID + ' .sdafs-box.r { right: calc(50% - 470px); }',
    '#' + HUD_ID + ' .sdafs-k { font-size: 10px; opacity: 0.8; letter-spacing: 3px; }',
    '#' + HUD_ID + ' .sdafs-v { font-size: 26px; font-weight: 600; margin: 2px 0 4px; }',
    '#' + HUD_ID + ' .sdafs-s { font-size: 12px; margin-top: 2px; }',
    '#' + HUD_ID + ' .sdafs-bar { height: 5px; margin-top: 6px; border: 1px solid rgba(157,255,176,0.6); }',
    '#' + HUD_ID + ' .sdafs-bar i { display: block; height: 100%; background: #9dffb0; }',
    '#' + HUD_ID + ' .sdafs-warn { position: absolute; top: 62%; left: 0; right: 0; text-align: center;',
    '  font-size: 22px; font-weight: 700; color: #ff5a4a; letter-spacing: 6px; display: none;',
    '  animation: sdafs-blink 0.6s steps(2, start) infinite; }',
    '#' + HUD_ID + ' .sdafs-warn.on { display: block; }',
    '@keyframes sdafs-blink { to { visibility: hidden; } }',
    '#' + HUD_ID + ' .sdafs-pause { position: absolute; top: 38%; left: 0; right: 0; text-align: center;',
    '  font-size: 28px; letter-spacing: 10px; display: none; }',
    '#' + HUD_ID + ' .sdafs-pause.on { display: block; }',
    '#' + HUD_ID + ' .sdafs-foot { position: absolute; bottom: 44px; left: 0; right: 0; text-align: center;',
    '  font-size: 11px; }',
    '#' + HUD_ID + ' .sdafs-keys { opacity: 0.85; margin-top: 4px; }',
    '#' + HUD_ID + ' .sdafs-credit { font-size: 9px; opacity: 0.7; margin-top: 4px; }',
    '#' + CRASH_ID + ' { position: fixed; left: 50%; top: 38%; transform: translate(-50%, -50%); z-index: 46;',
    '  min-width: 320px; max-width: min(560px, calc(100vw - 24px)); padding: 16px 20px;',
    '  background: linear-gradient(90deg, rgba(40,0,0,0.88), rgba(0,0,0,0.75)); border-left: 3px solid #ff5a4a;',
    '  color: #f2e6cc; font: 12px "JetBrains Mono", monospace; letter-spacing: 1px; }',
    '#' + CRASH_ID + ' .sdafs-ck { font-size: 10px; letter-spacing: 4px; color: #ff8a7a; }',
    '#' + CRASH_ID + ' .sdafs-ct { font-size: 17px; font-weight: 600; margin: 6px 0; color: #fff; }',
    '#' + CRASH_ID + ' .sdafs-cs { font-size: 11px; color: #c8b99a; }',
    '#' + CRASH_ID + ' .sdafs-row button { color: #ffd0c8; border-color: rgba(255,90,74,0.6); background: rgba(255,90,74,0.12); }'
  ].join('\n');

  function el(doc, tag, className, text) {
    var n = doc.createElement(tag);
    if (className) n.className = className;
    if (text !== undefined) n.textContent = text;
    return n;
  }

  // Key codes (layout independent) to stick, throttle and command names.
  var KEYMAP = {
    KeyW: 'down', ArrowUp: 'down', KeyS: 'up', ArrowDown: 'up',
    KeyA: 'left', ArrowLeft: 'left', KeyD: 'right', ArrowRight: 'right',
    ShiftLeft: 'faster', ShiftRight: 'faster', PageUp: 'faster', Equal: 'faster',
    NumpadAdd: 'faster', ControlLeft: 'slower', ControlRight: 'slower', PageDown: 'slower',
    Minus: 'slower', NumpadSubtract: 'slower'
  };
  var KEY_FALLBACK = {
    w: 'KeyW', s: 'KeyS', a: 'KeyA', d: 'KeyD', c: 'KeyC', p: 'KeyP', h: 'KeyH',
    shift: 'ShiftLeft', control: 'ControlLeft', '+': 'Equal', '=': 'Equal', '-': 'Minus',
    escape: 'Escape', esc: 'Escape', pageup: 'PageUp', pagedown: 'PageDown',
    arrowup: 'ArrowUp', arrowdown: 'ArrowDown', arrowleft: 'ArrowLeft', arrowright: 'ArrowRight'
  };
  function codeOf(e) {
    if (e && typeof e.code === 'string' && e.code) return e.code;
    var k = e && typeof e.key === 'string' ? e.key.toLowerCase() : '';
    return KEY_FALLBACK[k] || '';
  }
  function typing(e) {
    var t = e && e.target;
    var tag = t && t.tagName;
    return tag === 'INPUT' || tag === 'TEXTAREA' || tag === 'SELECT' || !!(t && t.isContentEditable);
  }

  // ---------------------------------------------------------------- module

  function createModule(ctx) {
    var viewer = ctx.viewer;
    var C = global.Cesium;
    var doc = global.document;
    var scene = viewer.scene;
    var m = {
      flying: false, paused: false, view: 'cockpit', hudOn: true, aircraftKey: 'light',
      state: null, prev: null, acc: 0, t: 0, keys: {}, ctrl: { pitch: 0, roll: 0, throttle: 0 },
      lastGround: 0, ground: null, tileH: null, lastSample: -1, model: null, modelSeq: 0,
      hud: null, hudAge: Infinity, chaseHeading: null, stats: null, startSpot: null,
      message: '', savedInputs: null, crashSite: null, crashSeq: 0, lastFrameT: null,
      matrix: null
    };
    var ui = {};

    function ac() { return AIRCRAFT[m.aircraftKey] || AIRCRAFT.light; }
    function setStatus(t) { if (ui.status) ui.status.textContent = t; }
    function setNote(t) { if (ui.note) ui.note.textContent = t; }
    function nowS() {
      var p = global.performance;
      return (p && typeof p.now === 'function' ? p.now() : Date.now()) / 1000;
    }

    function cartoOf(lon, lat) {
      if (C.Cartographic && typeof C.Cartographic.fromDegrees === 'function') {
        return C.Cartographic.fromDegrees(lon, lat, 0);
      }
      return { longitude: lon * D2R, latitude: lat * D2R, height: 0 };
    }

    // Ground (or roof) height under the aircraft, metres above the ellipsoid.
    function groundHeight(lon, lat, altM) {
      var globe = scene && scene.globe;
      var carto = cartoOf(lon, lat);
      var h = null;
      if (globe && globe.show !== false && typeof globe.getHeight === 'function') {
        try { var g = globe.getHeight(carto); if (plausible(g)) h = g; } catch (e) { /* tile gone */ }
      }
      if (scene && scene.sampleHeightSupported && typeof scene.sampleHeight === 'function') {
        if (m.lastSample < 0 || m.t - m.lastSample >= SAMPLE_EVERY_S) {
          m.lastSample = m.t;
          m.tileH = null;
          if (h === null || altM - h < TILE_SAMPLE_AGL_M) {
            try {
              var sh = scene.sampleHeight(carto, m.model ? [m.model] : undefined);
              if (plausible(sh)) m.tileH = sh;
            } catch (e2) { m.tileH = null; }
          }
        }
        if (m.tileH !== null && (h === null || m.tileH > h)) h = m.tileH;
      }
      if (h === null) return m.lastGround;
      m.lastGround = h;
      return h;
    }

    // ---- panel

    function buildPanel() {
      var root = el(doc, 'div', 'panel sdafs');
      var h = el(doc, 'h3', '', PANEL_TITLE);
      root.appendChild(h);
      var body = el(doc, 'div', 'panel-body');
      root.appendChild(body);
      var row = el(doc, 'div', 'sdafs-row');
      var sel = el(doc, 'select');
      sel.title = 'Aircraft';
      Object.keys(AIRCRAFT).forEach(function (k) {
        var o = el(doc, 'option', '', AIRCRAFT[k].label + ' (' + AIRCRAFT[k].modelName + ')');
        o.value = k;
        sel.appendChild(o);
      });
      sel.value = m.aircraftKey;
      sel.addEventListener('change', function () {
        if (AIRCRAFT[sel.value]) m.aircraftKey = sel.value;
      });
      var btn = el(doc, 'button', '', 'FLY HERE');
      btn.type = 'button';
      btn.title = 'Take off from where the camera is (Ctrl+Alt+A)';
      btn.addEventListener('click', function (evt) {
        if (evt && evt.stopPropagation) evt.stopPropagation();
        if (m.flying) end('button'); else start({});
      });
      row.appendChild(sel);
      row.appendChild(btn);
      body.appendChild(row);
      ui.select = sel;
      ui.btn = btn;
      ui.status = el(doc, 'div', 'sdafs-status',
        'Flies from where the camera is. W/S pitch, A/D roll, Shift/Ctrl throttle, C view, ' +
        'Esc ends. Ctrl+Alt+A starts.');
      ui.note = el(doc, 'div', 'sdafs-note', '');
      body.appendChild(ui.status);
      body.appendChild(ui.note);
      h.addEventListener('click', function () { root.classList.toggle('collapsed'); });
      return root;
    }

    // ---- HUD

    function buildHud() {
      removeHud();
      var a = ac();
      var hud = el(doc, 'div');
      hud.id = HUD_ID;
      var r = {};
      r.root = hud;
      r.ladder = el(doc, 'div', 'sdafs-ladder');
      [-20, -10, 0, 10, 20].forEach(function (d) {
        var rung = el(doc, 'div', 'sdafs-rung' + (d === 0 ? ' zero' : (d < 0 ? ' neg' : '')));
        rung.setAttribute('data-deg', d);
        rung.appendChild(el(doc, 'span', 'l', String(d)));
        rung.appendChild(el(doc, 'span', 'r', String(d)));
        r.ladder.appendChild(rung);
      });
      r.rungs = r.ladder.children.slice ? r.ladder.children.slice() :
        Array.prototype.slice.call(r.ladder.children);
      hud.appendChild(r.ladder);
      r.bore = el(doc, 'div', 'sdafs-bore');
      hud.appendChild(r.bore);

      var top = el(doc, 'div', 'sdafs-top');
      var tape = el(doc, 'div', 'sdafs-tape');
      r.strip = el(doc, 'div', 'sdafs-strip');
      for (var d = -60; d <= 420; d += 5) {
        var t = el(doc, 'div', 'sdafs-tick' + (d % 10 === 0 ? ' major' : ''));
        t.style.left = ((d + 60) * 4) + 'px';
        if (d % 10 === 0) {
          var w = wrap360(d);
          var lab = w === 0 ? 'N' : w === 90 ? 'E' : w === 180 ? 'S' : w === 270 ? 'W'
            : String(w / 10);
          t.appendChild(el(doc, 'span', '', lab));
        }
        r.strip.appendChild(t);
      }
      tape.appendChild(r.strip);
      top.appendChild(tape);
      r.hdg = el(doc, 'div', 'sdafs-hdg', 'HDG ---');
      top.appendChild(r.hdg);
      hud.appendChild(top);

      var left = el(doc, 'div', 'sdafs-box l');
      left.appendChild(el(doc, 'div', 'sdafs-k', 'SPEED'));
      r.spd = el(doc, 'div', 'sdafs-v', '--- KT');
      left.appendChild(r.spd);
      r.thr = el(doc, 'div', 'sdafs-s', 'THR --%');
      left.appendChild(r.thr);
      var bar = el(doc, 'div', 'sdafs-bar');
      r.thrBar = el(doc, 'i');
      bar.appendChild(r.thrBar);
      left.appendChild(bar);
      hud.appendChild(left);

      var right = el(doc, 'div', 'sdafs-box r');
      right.appendChild(el(doc, 'div', 'sdafs-k', 'ALTITUDE'));
      r.alt = el(doc, 'div', 'sdafs-v', '--- FT');
      right.appendChild(r.alt);
      r.vs = el(doc, 'div', 'sdafs-s', 'VS 0 FPM');
      right.appendChild(r.vs);
      r.agl = el(doc, 'div', 'sdafs-s', 'AGL --- FT');
      right.appendChild(r.agl);
      hud.appendChild(right);

      r.warn = el(doc, 'div', 'sdafs-warn', 'TERRAIN  PULL UP');
      hud.appendChild(r.warn);
      r.pause = el(doc, 'div', 'sdafs-pause', 'PAUSED');
      hud.appendChild(r.pause);

      var foot = el(doc, 'div', 'sdafs-foot sdafs-keep');
      r.mode = el(doc, 'div', '', '');
      foot.appendChild(r.mode);
      foot.appendChild(el(doc, 'div', 'sdafs-keys',
        'W/S pitch  A/D roll  Shift/Ctrl or PgUp/PgDn throttle  C view  P pause  H HUD  Esc end'));
      foot.appendChild(el(doc, 'div', 'sdafs-credit', 'Model: ' + a.credit));
      hud.appendChild(foot);
      doc.body.appendChild(hud);
      m.hud = r;
      m.hudAge = Infinity;
    }

    function removeHud() {
      var old = doc.getElementById(HUD_ID);
      if (old && old.parentNode) old.parentNode.removeChild(old);
      m.hud = null;
    }

    function pxPerDeg() {
      var cv = viewer.canvas || (scene && scene.canvas);
      var hgt = cv ? (cv.clientHeight || cv.height || 900) : 900;
      var f = viewer.camera && viewer.camera.frustum;
      var fovy = f && isNum(f.fovy) ? f.fovy * R2D : 36;
      return hgt / fovy;
    }

    function drawHud(s, dt) {
      var r = m.hud;
      if (!r) return;
      var a = ac();
      if (r.root.classList.toggle) r.root.classList.toggle('off', !m.hudOn);
      var ppd = pxPerDeg();
      var cockpit = m.view === 'cockpit';
      r.ladder.style.display = cockpit ? '' : 'none';
      r.bore.style.display = cockpit ? '' : 'none';
      if (cockpit) {
        r.ladder.style.transform = 'rotate(' + (-s.rollDeg).toFixed(2) + 'deg)';
        for (var i = 0; i < r.rungs.length; i++) {
          var d = Number(r.rungs[i].getAttribute('data-deg'));
          r.rungs[i].style.top = ((s.pitchDeg - d) * ppd).toFixed(1) + 'px';
        }
      }
      r.strip.style.transform = 'translateX(' + (200 - (s.headingDeg + 60) * 4).toFixed(1) + 'px)';
      r.pause.className = 'sdafs-pause' + (m.paused ? ' on' : '');

      m.hudAge += dt;
      if (m.hudAge < HUD_TEXT_S) return;
      m.hudAge = 0;
      var agl = s.altM - num(m.ground, m.lastGround);
      r.hdg.textContent = 'HDG ' + HUD.heading(s.headingDeg);
      r.spd.textContent = HUD.knots(s.speedMs) + ' KT';
      var thr = (num(s.targetMs, s.speedMs) - a.minMs) / (a.maxMs - a.minMs);
      thr = clamp(thr, 0, 1);
      r.thr.textContent = 'THR ' + Math.round(thr * 100) + '%  TGT ' + HUD.knots(s.targetMs) + ' KT';
      r.thrBar.style.width = Math.round(thr * 100) + '%';
      r.alt.textContent = HUD.feet(s.altM) + ' FT';
      r.vs.textContent = 'VS ' + HUD.fpm(s.vsMs) + ' FPM';
      r.agl.textContent = 'AGL ' + HUD.feet(Math.max(0, agl)) + ' FT';
      var warn = m.t > GRACE_S && ((agl < WARN_AGL_M && num(s.vsMs, 0) < -1) || agl < 60);
      r.warn.className = 'sdafs-warn' + (warn ? ' on' : '');
      r.mode.textContent = a.label.toUpperCase() + ' (' + a.modelName.toUpperCase() + ')  |  ' +
        (cockpit ? 'COCKPIT' : 'CHASE') + '  |  ' + coordText(s.lat, s.lon);
    }

    // ---- camera and model

    function placeCamera(s, dt) {
      var cam = viewer.camera;
      var pos = C.Cartesian3.fromDegrees(s.lon, s.lat, s.altM);
      if (m.view === 'cockpit') {
        cam.setView({ destination: pos, orientation: {
          heading: s.headingDeg * D2R, pitch: s.pitchDeg * D2R, roll: s.rollDeg * D2R } });
        return;
      }
      var a = ac();
      m.chaseHeading = m.chaseHeading === null ? s.headingDeg
        : wrap360(m.chaseHeading + angleDiff(m.chaseHeading, s.headingDeg) *
          Math.min(1, CHASE_DAMPING * dt));
      var h = m.chaseHeading * D2R;
      var p = s.pitchDeg * D2R;
      var fwd = -a.chase.back * Math.cos(p);
      var up = a.chase.up - a.chase.back * Math.sin(p);
      var enu = C.Transforms.eastNorthUpToFixedFrame(pos);
      var camPos = C.Matrix4.multiplyByPoint(enu,
        new C.Cartesian3(fwd * Math.sin(h), fwd * Math.cos(h), up), new C.Cartesian3());
      var dir = C.Cartesian3.normalize(C.Cartesian3.subtract(pos, camPos, new C.Cartesian3()),
        new C.Cartesian3());
      var upV = C.Cartesian3.normalize(camPos, new C.Cartesian3());
      cam.setView({ destination: camPos, orientation: { direction: dir, up: upV } });
    }

    function placeModel(s) {
      var model = m.model;
      if (!model) return;
      model.show = m.view === 'chase';
      if (!model.show || !C.Transforms.headingPitchRollToFixedFrame) return;
      var a = ac();
      var pos = C.Cartesian3.fromDegrees(s.lon, s.lat, s.altM);
      var hpr = new C.HeadingPitchRoll((s.headingDeg + a.offsetDeg) * D2R,
        MODEL_BANK_FROM_PITCH * s.rollDeg * D2R, MODEL_NOSE_FROM_ROLL * s.pitchDeg * D2R);
      m.matrix = C.Transforms.headingPitchRollToFixedFrame(pos, hpr, undefined, undefined,
        m.matrix || undefined);
      model.modelMatrix = m.matrix;
    }

    var pickTarget = { sdaPick: function () {
      if (typeof ctx.showInfoCard === 'function') ctx.showInfoCard(pickInfo());
    } };

    function pickInfo() {
      var a = ac();
      var s = m.state || {};
      return {
        name: a.label + ' (' + a.modelName + ')', type: 'Your aircraft',
        rows: [
          ['Model', a.modelName + ', ' + a.credit],
          ['Speed', HUD.knots(s.speedMs) + ' kt'],
          ['Altitude', HUD.feet(s.altM) + ' ft'],
          ['Heading', HUD.heading(s.headingDeg)],
          ['Position', isNum(s.lat) ? coordText(s.lat, s.lon) : '']
        ]
      };
    }

    function loadModel() {
      var a = ac();
      var seq = ++m.modelSeq;
      if (!C.Model || typeof C.Model.fromGltfAsync !== 'function') return;
      var p;
      try {
        p = C.Model.fromGltfAsync({ url: MODEL_BASE + a.model, scale: a.scale, id: pickTarget,
          show: false });
      } catch (err) { p = Promise.reject(err); }
      Promise.resolve(p).then(function (model) {
        if (seq !== m.modelSeq || !m.flying) {
          try { if (model && model.destroy) model.destroy(); } catch (e) { /* gone */ }
          return;
        }
        m.model = model;
        scene.primitives.add(model);
      }, function (err) {
        if (seq !== m.modelSeq) return;
        setNote('The aircraft model did not load (' + ((err && err.message) || 'unknown error') +
          '); the chase view flies without it.');
      });
    }

    function removeModel() {
      m.modelSeq++;
      if (m.model) {
        try { scene.primitives.remove(m.model); } catch (e) { /* already gone */ }
      }
      m.model = null;
      m.matrix = null;
    }

    // ---- terrain

    function ensureTerrain() {
      var tp = viewer.terrainProvider;
      var flat = !tp || (typeof C.EllipsoidTerrainProvider === 'function' &&
        tp instanceof C.EllipsoidTerrainProvider);
      if (!flat) return;
      var mt = global.SDAMapTools;
      if (!mt || typeof mt.setTerrain !== 'function') {
        setNote('No terrain is loaded, so the ground is the smooth globe: hills will not stop you.');
        return;
      }
      setNote('Turning the free terrain on for the flight...');
      var p;
      try { p = mt.setTerrain(true); } catch (err) { p = Promise.reject(err); }
      Promise.resolve(p).then(function (ok) {
        var src = '';
        try {
          var inst = mt.instance && mt.instance();
          src = inst && inst.state && inst.state.terrainSource ? inst.state.terrainSource : '';
        } catch (e) { src = ''; }
        setNote(ok ? 'Terrain on for the flight' + (src ? ' (' + src + ')' : '') +
          '. Turn it off under Map tools.' : 'Terrain did not load: flying over the smooth globe.');
      }, function () {
        setNote('Terrain did not load: flying over the smooth globe.');
      });
    }

    // ---- flight

    function removeCrash() {
      m.crashSeq++;
      var card = doc.getElementById(CRASH_ID);
      if (card && card.parentNode) card.parentNode.removeChild(card);
      if (m.crashSite) {
        try { viewer.entities.remove(m.crashSite); } catch (e) { /* gone */ }
        m.crashSite = null;
      }
    }

    function start(opts) {
      opts = opts || {};
      if (m.flying) end('restart', true);
      if (opts.aircraft && AIRCRAFT[opts.aircraft]) m.aircraftKey = opts.aircraft;
      else if (ui.select && AIRCRAFT[ui.select.value]) m.aircraftKey = ui.select.value;
      if (ui.select) ui.select.value = m.aircraftKey;
      var a = ac();
      var cam = viewer.camera;
      var cc = cam.positionCartographic || {};
      var lon = isNum(opts.lon) ? opts.lon : num(cc.longitude, 0) * R2D;
      var lat = isNum(opts.lat) ? opts.lat : num(cc.latitude, 0) * R2D;
      var heading = isNum(opts.headingDeg) ? opts.headingDeg : num(cam.heading, 0) * R2D;
      m.t = 0;
      m.lastSample = -1;
      m.tileH = null;
      m.lastGround = 0;
      var ground = groundHeight(lon, lat, Infinity);
      var alt = isNum(opts.altM) ? opts.altM
        : Math.min(num(cc.height, ground + a.startMaxM), ground + a.startMaxM);
      alt = Math.max(alt, ground + MIN_AGL_M);
      m.state = { lon: wrap180(lon), lat: clamp(lat, -89.9, 89.9), altM: alt,
        headingDeg: wrap360(heading),
        pitchDeg: clamp(num(opts.pitchDeg, 0), -PITCH_LIMIT_DEG, PITCH_LIMIT_DEG),
        rollDeg: clamp(num(opts.rollDeg, 0), -ROLL_LIMIT_DEG, ROLL_LIMIT_DEG), speedMs: a.cruiseMs,
        targetMs: a.cruiseMs, vsMs: 0 };
      m.ground = ground;
      m.startSpot = { aircraft: m.aircraftKey, lon: m.state.lon, lat: m.state.lat,
        altM: alt, headingDeg: m.state.headingDeg };
      m.prev = null;
      m.acc = 0;
      m.keys = {};
      m.ctrl = { pitch: 0, roll: 0, throttle: 0 };
      m.paused = false;
      m.chaseHeading = null;
      m.stats = { distM: 0, topM: alt };
      m.lastFrameT = null;

      var sscc = scene.screenSpaceCameraController;
      if (sscc) { m.savedInputs = sscc.enableInputs; sscc.enableInputs = false; }
      try { if (cam.cancelFlight) cam.cancelFlight(); } catch (e) { /* none */ }
      try { viewer.trackedEntity = undefined; } catch (e2) { /* read-only in a stub */ }
      try {
        if (global.camState && global.camState.mode !== 'free' &&
            typeof global.setCameraMode === 'function') global.setCameraMode('free');
      } catch (e3) { /* page camera modes are optional */ }
      try {
        var act = doc.activeElement;
        if (act && act !== doc.body && typeof act.blur === 'function') act.blur();
      } catch (e4) { /* nothing focused */ }

      removeCrash();
      doc.body.classList.add('sdafs-flying');
      buildHud();
      m.flying = true;
      loadModel();
      ensureTerrain();
      if (scene.preUpdate && scene.preUpdate.addEventListener) {
        scene.preUpdate.addEventListener(onPreUpdate);
      }
      render(0);
      if (ui.btn) ui.btn.textContent = 'END FLIGHT';
      m.message = 'Flying the ' + a.label.toLowerCase() + ' (' + a.modelName + ') from ' +
        coordText(m.state.lat, m.state.lon) + '. Esc ends.';
      setStatus(m.message);
      return true;
    }

    function overview(s, crashed) {
      var cam = viewer.camera;
      var ground = num(m.ground, m.lastGround);
      try {
        if (crashed) {
          var back = advance(s.lat, s.lon, s.headingDeg + 180, 900);
          cam.setView({ destination: C.Cartesian3.fromDegrees(back.lon, back.lat, ground + 520),
            orientation: { heading: s.headingDeg * D2R, pitch: -30 * D2R, roll: 0 } });
        } else {
          cam.setView({ destination: C.Cartesian3.fromDegrees(s.lon, s.lat, s.altM),
            orientation: { heading: s.headingDeg * D2R, pitch: -15 * D2R, roll: 0 } });
        }
      } catch (e) { /* camera left where it was */ }
    }

    function end(reason, quiet) {
      if (!m.flying) return false;
      m.flying = false;
      m.paused = false;
      m.keys = {};
      if (scene.preUpdate && scene.preUpdate.removeEventListener) {
        scene.preUpdate.removeEventListener(onPreUpdate);
      }
      var sscc = scene.screenSpaceCameraController;
      if (sscc) sscc.enableInputs = m.savedInputs === false ? false : true;
      removeModel();
      removeHud();
      doc.body.classList.remove('sdafs-flying');
      if (ui.btn) ui.btn.textContent = 'FLY HERE';
      var s = m.state;
      if (!quiet && s) overview(s, reason === 'crash');
      if (!quiet && reason !== 'crash' && s) {
        m.message = 'Flight ended: ' + distanceText(m.stats.distM) + ' in ' + durationText(m.t) +
          ', top altitude ' + HUD.feet(m.stats.topM) + ' ft.';
        setStatus(m.message);
      }
      if (scene.requestRender) scene.requestRender();
      return true;
    }

    function crash() {
      var s = m.state;
      var a = ac();
      var where = coordText(s.lat, s.lon);
      var flightS = m.t;
      var dist = m.stats.distM;
      end('crash');
      m.message = 'Crashed at ' + where;
      setStatus(m.message);
      var rows = [['Place', where], ['Aircraft', a.label + ' (' + a.modelName + ')'],
        ['Speed at impact', HUD.knots(s.speedMs) + ' kt'],
        ['Vertical speed', HUD.fpm(s.vsMs) + ' ft/min'],
        ['Flight time', durationText(flightS)], ['Distance flown', distanceText(dist)],
        ['Position', where]];
      var ground = num(m.ground, m.lastGround);
      try {
        m.crashSite = viewer.entities.add({
          name: 'Crash site',
          position: C.Cartesian3.fromDegrees(s.lon, s.lat, ground),
          point: { pixelSize: 11, color: C.Color.fromCssColorString('#ff5a4a'),
            outlineColor: C.Color.fromCssColorString('#ffffff'), outlineWidth: 2,
            disableDepthTestDistance: Number.POSITIVE_INFINITY },
          properties: { type: 'Crash site', detail_rows: rows }
        });
      } catch (e) { m.crashSite = null; }
      showCrashCard(rows);
      var seq = ++m.crashSeq;
      if (ctx.isStatic || typeof global.fetch !== 'function') return;
      var url = (ctx.api || '') + '/api/geocode/reverse?lat=' + s.lat.toFixed(5) +
        '&lon=' + s.lon.toFixed(5) + '&zoom=10';
      global.fetch(url).then(function (r) { return r && r.ok ? r.json() : null; })
        .then(function (j) {
          var name = shortPlace(j && j.display_name);
          if (!name || seq !== m.crashSeq) return;
          m.message = 'Crashed at ' + name;
          setStatus(m.message);
          rows[0] = ['Place', name];
          if (m.crashSite && m.crashSite.properties) {
            try { m.crashSite.properties.detail_rows = rows.slice(); } catch (e) { /* frozen */ }
          }
          if (ui.crashTitle) ui.crashTitle.textContent = m.message;
        }).catch(function () { /* the coordinates stay */ });
    }

    function showCrashCard(rows) {
      var card = el(doc, 'div');
      card.id = CRASH_ID;
      card.appendChild(el(doc, 'div', 'sdafs-ck', 'CRASHED'));
      ui.crashTitle = el(doc, 'div', 'sdafs-ct', m.message);
      card.appendChild(ui.crashTitle);
      card.appendChild(el(doc, 'div', 'sdafs-cs', rows[2][1] + ' at impact, ' +
        rows[4][1] + ' in the air, ' + rows[5][1] + ' flown.'));
      var row = el(doc, 'div', 'sdafs-row');
      var again = el(doc, 'button', '', 'FLY AGAIN');
      again.type = 'button';
      again.addEventListener('click', function () {
        var sp = m.startSpot || {};
        start({ aircraft: sp.aircraft, lon: sp.lon, lat: sp.lat, altM: sp.altM,
          headingDeg: sp.headingDeg });
      });
      var close = el(doc, 'button', '', 'CLOSE');
      close.type = 'button';
      close.addEventListener('click', function () {
        if (card.parentNode) card.parentNode.removeChild(card);
      });
      row.appendChild(again);
      row.appendChild(close);
      card.appendChild(row);
      doc.body.appendChild(card);
    }

    function approach(v, target, maxDelta) {
      return v + clamp(target - v, -maxDelta, maxDelta);
    }

    function updateControls(dt) {
      var k = m.keys;
      var ramp = CONTROL_RAMP_PER_S * dt;
      m.ctrl.pitch = approach(m.ctrl.pitch, (k.up ? 1 : 0) - (k.down ? 1 : 0), ramp);
      m.ctrl.roll = approach(m.ctrl.roll, (k.right ? 1 : 0) - (k.left ? 1 : 0), ramp);
      m.ctrl.throttle = (k.faster ? 1 : 0) - (k.slower ? 1 : 0);
    }

    function checkGround() {
      var s = m.state;
      var g = groundHeight(s.lon, s.lat, s.altM);
      m.ground = g;
      if (m.t < GRACE_S) {
        if (s.altM < g + MIN_AGL_M) {
          s.altM = g + MIN_AGL_M;
          m.prev = null;
        }
        return false;
      }
      if (s.altM <= g + 0.5) { crash(); return true; }
      return false;
    }

    function frame(dtS) {
      if (!m.flying) return;
      var dt = clamp(num(dtS, 0), 0, MAX_FRAME_S);
      if (!m.paused) {
        m.acc += dt;
        var n = 0;
        while (m.acc >= STEP_S - 1e-9 && n < MAX_STEPS) {
          m.acc -= STEP_S;
          n++;
          updateControls(STEP_S);
          m.prev = m.state;
          m.state = step(m.state, m.ctrl, STEP_S, ac());
          m.t += STEP_S;
          m.stats.distM += m.state.speedMs * Math.cos(m.state.pitchDeg * D2R) * STEP_S;
          if (m.state.altM > m.stats.topM) m.stats.topM = m.state.altM;
          if (checkGround()) return;
        }
        if (n >= MAX_STEPS) m.acc = 0;
      }
      render(dt);
    }

    function render(dt) {
      var s = interp(m.prev, m.state, m.paused ? 1 : m.acc / STEP_S);
      placeCamera(s, dt);
      placeModel(s);
      drawHud(s, dt);
    }

    function onPreUpdate() {
      if (!m.flying) return;
      var t = nowS();
      var dt = m.lastFrameT === null ? 0 : t - m.lastFrameT;
      m.lastFrameT = t;
      frame(dt);
    }

    function toggleView() {
      m.view = m.view === 'cockpit' ? 'chase' : 'cockpit';
      m.chaseHeading = null;
      m.hudAge = Infinity;
      if (m.state) render(0);
    }

    // ---- keys (window, capture phase: before every page shortcut)

    function onKeyDown(e) {
      if (!e) return;
      if (!m.flying) {
        if (e.ctrlKey && e.altKey && codeOf(e) === 'KeyA' && !typing(e)) {
          if (e.preventDefault) e.preventDefault();
          start({});
        }
        return;
      }
      if (e.stopImmediatePropagation) e.stopImmediatePropagation();
      if (e.stopPropagation) e.stopPropagation();
      var code = codeOf(e);
      var handled = true;
      if (code === 'Escape') end('esc');
      else if (code === 'KeyC') { if (!e.repeat) toggleView(); }
      else if (code === 'KeyP') { if (!e.repeat) { m.paused = !m.paused; m.lastFrameT = null; render(0); } }
      else if (code === 'KeyH') { if (!e.repeat) { m.hudOn = !m.hudOn; m.hudAge = Infinity; render(0); } }
      else if (KEYMAP[code]) m.keys[KEYMAP[code]] = true;
      else handled = false;
      if (handled && e.preventDefault) e.preventDefault();
    }

    function onKeyUp(e) {
      if (!e || !m.flying) return;
      var code = codeOf(e);
      if (KEYMAP[code]) {
        m.keys[KEYMAP[code]] = false;
        if (e.preventDefault) e.preventDefault();
      }
      if (e.stopPropagation) e.stopPropagation();
    }

    function onBlur() { m.keys = {}; }

    if (!doc.getElementById(STYLE_ID)) {
      var st = doc.createElement('style');
      st.id = STYLE_ID;
      st.textContent = CSS;
      (doc.head || doc.body).appendChild(st);
    }
    m.root = buildPanel();
    if (typeof global.addEventListener === 'function') {
      global.addEventListener('keydown', onKeyDown, true);
      global.addEventListener('keyup', onKeyUp, true);
      global.addEventListener('blur', onBlur);
    }

    m.start = start;
    m.end = end;
    m.frame = frame;
    m.pickInfo = pickInfo;
    m.destroy = function () {
      end('destroy', true);
      removeCrash();
      if (typeof global.removeEventListener === 'function') {
        global.removeEventListener('keydown', onKeyDown, true);
        global.removeEventListener('keyup', onKeyUp, true);
        global.removeEventListener('blur', onBlur);
      }
    };
    return m;
  }

  var current = null;

  function init(ctx) {
    try {
      if (!ctx || !ctx.mount || typeof ctx.mount.appendChild !== 'function') return false;
      if (!ctx.viewer || !ctx.viewer.scene || !global.Cesium || !global.document) return false;
      if (current) current.destroy();
      current = createModule(ctx);
      ctx.mount.appendChild(current.root);
      return true;
    } catch (err) {
      current = null;
      if (ctx && typeof ctx.addIntelItem === 'function') {
        try { ctx.addIntelItem('Flight simulator did not start: ' + err.message); } catch (e) { /* feed only */ }
      }
      return false;
    }
  }

  global.SDAFlightSim = {
    init: init,
    start: function (opts) { return current ? current.start(opts) : false; },
    end: function () { return current ? current.end('api') : false; },
    isFlying: function () { return !!(current && current.flying); },
    state: function () { return current && current.state ? JSON.parse(JSON.stringify(current.state)) : null; },
    lastMessage: function () { return current ? current.message : ''; },
    pickInfo: function () { return current ? current.pickInfo() : null; },
    // No layer of its own: switching the module off ends a flight.
    setEnabled: function (on) { if (current && !on) current.end('api'); },
    _frame: function (dtS) { if (current) current.frame(dtS); },
    step: step,
    advance: advance,
    AIRCRAFT: AIRCRAFT,
    HUD: HUD,
    G: G,
    EARTH_RADIUS_M: EARTH_RADIUS_M
  };
})(typeof window !== 'undefined' ? window : this);
