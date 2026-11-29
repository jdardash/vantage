// Sunlight and shadows: Google Earth Pro's sun animation, with shadows cast by
// terrain, 3D tiles and the OpenStreetMap buildings.
//
// One toggle turns Cesium's shadow map on (viewer.shadows and terrainShadows),
// a "sun at" slider sets the time of day at the view centre (local solar time,
// the UTC time beside it) on the page clock, and ANIMATE DAY plays the day at
// an hour a second. The sun's height and bearing at the view centre are shown
// beside the slider. Shadows cost frame rate: the panel says so, and the module
// turns them off by itself when the globe holds below 30 frames a second for
// three seconds in a row (the first three seconds after turning them on, while
// the shaders build, do not count).
//
// "Always daylight" (static/js/visuals.js) lights the globe from the camera, so
// shadows would point away from the viewer instead of from the sun: turning
// shadows on turns it off, and turning shadows off turns it back on.
//
// The sun position comes from static/js/maptools.js (SDAMapTools.subsolarPoint,
// Astronomical Almanac low-precision coordinates). Written for this project;
// nothing adapted. Loaded by worldview.html and started from EXTENSIONS with
// mount 'ext-sunshadow'.
(function (global) {
  'use strict';

  var FPS_FLOOR = 30;
  var GRACE_MS = 3000;
  var WINDOW_MS = 1000;
  var STRIKES = 3;
  var GAP_MS = 1000;
  var DAY_SPEED = 3600;
  var SHADOW_SIZE = 2048;
  var BUILDINGS_DS = 'sda-buildings3d';
  var STYLE_ID = 'sdasunshadow-style';
  var D2R = Math.PI / 180;
  var R2D = 180 / Math.PI;
  var WARNING = 'Shadows cost frame rate. They turn themselves off if the globe stays below ' +
    FPS_FLOOR + ' frames a second.';
  var CREDIT = 'Sun position: Astronomical Almanac low-precision formulae. Shadows: Cesium shadow map.';

  var CSS = [
    '.ss-row { display: flex; align-items: center; gap: 6px; margin: 4px 0; font-size: 10px; }',
    '.ss-lab { flex: 0 0 46px; color: var(--hud-dim, #a5abb3); }',
    '.ss-row input[type=range] { flex: 1; min-width: 0; accent-color: var(--hud-color, #8ab4f8); }',
    '.ss-val { flex: 0 0 92px; text-align: right; font-size: 9px; }',
    '.ss-btns { display: flex; flex-wrap: wrap; gap: 4px; margin: 4px 0; }',
    '.ss-btn { background: none; border: 1px solid rgba(138,180,248,0.35); font: inherit; font-size: 9px;',
    '  color: var(--hud-color, #8ab4f8); padding: 2px 6px; cursor: pointer; border-radius: 2px; }',
    '.ss-btn[aria-pressed=true] { background: rgba(138,180,248,0.2); }',
    '.ss-warn { font-size: 9px; color: var(--hud-dim, #a5abb3); line-height: 1.4; }',
    '.ss-sun, .ss-status { font-size: 9px; margin-top: 3px; min-height: 11px; }',
    '.ss-credit { font-size: 8px; color: var(--hud-dim, #a5abb3); margin-top: 4px; }'
  ].join('\n');

  function isNum(x) { return typeof x === 'number' && isFinite(x); }
  function pad2(n) { return (n < 10 ? '0' : '') + n; }

  // ---------------------------------------------------------------- pure

  // Frame-rate watch. frame(nowMs) for every rendered frame; it answers the
  // last whole-second rate and whether the floor has been missed STRIKES
  // seconds running. A gap longer than a second (a hidden tab) starts over.
  function fpsMonitor(opts) {
    var o = opts || {};
    var floor = isNum(o.floor) ? o.floor : FPS_FLOOR;
    var grace = isNum(o.graceMs) ? o.graceMs : GRACE_MS;
    var win = isNum(o.windowMs) ? o.windowMs : WINDOW_MS;
    var need = isNum(o.strikes) ? o.strikes : STRIKES;
    var started = null;
    var winStart = null;
    var frames = 0;
    var last = null;
    var strikes = 0;
    var fps = null;
    return {
      frame: function (now) {
        if (started === null) started = now;
        if (last !== null && now - last > GAP_MS) { winStart = null; frames = 0; strikes = 0; }
        last = now;
        if (now - started < grace) return { fps: fps, trip: false };
        if (winStart === null) { winStart = now; frames = 0; return { fps: fps, trip: false }; }
        frames++;
        if (now - winStart >= win) {
          fps = frames * 1000 / (now - winStart);
          strikes = fps < floor ? strikes + 1 : 0;
          winStart = now;
          frames = 0;
        }
        return { fps: fps, trip: strikes >= need };
      },
      fps: function () { return fps; }
    };
  }

  // Sun elevation and azimuth (degrees) at lat/lon from the subsolar point.
  function sunAngles(lat, lon, sub) {
    if (!sub || !isNum(lat) || !isNum(lon)) return null;
    var p1 = lat * D2R;
    var p2 = sub.lat * D2R;
    var dl = (sub.lon - lon) * D2R;
    var c = Math.sin(p1) * Math.sin(p2) + Math.cos(p1) * Math.cos(p2) * Math.cos(dl);
    var zen = Math.acos(Math.max(-1, Math.min(1, c))) * R2D;
    var y = Math.sin(dl) * Math.cos(p2);
    var x = Math.cos(p1) * Math.sin(p2) - Math.sin(p1) * Math.cos(p2) * Math.cos(dl);
    var az = (Math.atan2(y, x) * R2D + 360) % 360;
    return { elevation: 90 - zen, azimuth: az };
  }

  // The instant on the local solar day of `date` at longitude lon when the
  // local solar clock reads `hours`.
  function solarHourToDate(date, lon, hours) {
    var off = (isNum(lon) ? lon : 0) / 15 * 3600000;
    var local = date.getTime() + off;
    var dayStart = Math.floor(local / 86400000) * 86400000;
    return new Date(dayStart + hours * 3600000 - off);
  }

  function solarHourOf(date, lon) {
    var off = (isNum(lon) ? lon : 0) / 15 * 3600000;
    var local = date.getTime() + off;
    return ((local % 86400000) + 86400000) % 86400000 / 3600000;
  }

  function hhmm(hours) {
    var m = Math.round(hours * 60) % 1440;
    return pad2(Math.floor(m / 60)) + ':' + pad2(m % 60);
  }

  // ---------------------------------------------------------------- module

  function el(tag, cls, text) {
    var n = global.document.createElement(tag);
    if (cls) n.className = cls;
    if (text !== undefined && text !== null) n.textContent = String(text);
    return n;
  }

  function button(text, title) {
    var b = el('button', 'ss-btn', text);
    b.setAttribute('type', 'button');
    if (title) b.setAttribute('title', title);
    return b;
  }

  function injectStyle() {
    var doc = global.document;
    if (!doc || !doc.head || (doc.getElementById && doc.getElementById(STYLE_ID))) return;
    var s = doc.createElement('style');
    s.id = STYLE_ID;
    s.textContent = CSS;
    doc.head.appendChild(s);
  }

  function createModule(ctx) {
    var C = global.Cesium;
    var viewer = ctx.viewer;
    var scene = viewer.scene;
    var m = { on: false, monitor: null, unhook: null, saved: null, daylightWasOn: false,
      marked: [], animating: false };
    var now = typeof ctx.now === 'function' ? ctx.now : function () {
      return global.performance && global.performance.now ? global.performance.now() : Date.now();
    };

    function render() { try { if (scene && scene.requestRender) scene.requestRender(); } catch (e) { /* next frame */ } }
    function setStatus(t) { if (m.statusEl) m.statusEl.textContent = t || ''; }
    function intel(t) { try { if (ctx.addIntelItem) ctx.addIntelItem(t); } catch (e) { /* quiet */ } }

    function simDate() {
      try { if (ctx.simNow) { var d = ctx.simNow(); if (d instanceof Date) return d; } } catch (e) { /* below */ }
      try { return C.JulianDate.toDate(viewer.clock.currentTime); } catch (e) { return new Date(); }
    }

    function viewCentre() {
      try {
        var canvas = scene.canvas;
        var ray = viewer.camera.getPickRay(new C.Cartesian2(canvas.clientWidth / 2, canvas.clientHeight / 2));
        var hit = scene.globe.pick(ray, scene);
        if (hit) {
          var c = C.Cartographic.fromCartesian(hit);
          return { lat: c.latitude * R2D, lon: c.longitude * R2D };
        }
      } catch (e) { /* below */ }
      var cc = viewer.camera && viewer.camera.positionCartographic;
      return cc ? { lat: cc.latitude * R2D, lon: cc.longitude * R2D } : { lat: 0, lon: 0 };
    }

    function subsolar(d) {
      var mt = global.SDAMapTools;
      return mt && typeof mt.subsolarPoint === 'function' ? mt.subsolarPoint(d) : null;
    }

    function paintSun() {
      var d = simDate();
      var c = viewCentre();
      var h = solarHourOf(d, c.lon);
      if (m.slider && !m.dragging) m.slider.value = String(Math.round(h * 4) / 4);
      if (m.timeOut) m.timeOut.textContent = hhmm(h) + ' solar (' + d.toISOString().slice(11, 16) + ' UTC)';
      var a = sunAngles(c.lat, c.lon, subsolar(d));
      if (!m.sunEl) return a;
      if (!a) m.sunEl.textContent = 'Sun position needs Map tools (static/js/maptools.js).';
      else if (a.elevation <= 0) m.sunEl.textContent = 'Sun below the horizon at the view centre: night, no shadows.';
      else m.sunEl.textContent = 'Sun ' + Math.round(a.elevation) + ' deg up, bearing ' + Math.round(a.azimuth) +
        ' deg, at ' + Math.abs(c.lat).toFixed(2) + (c.lat >= 0 ? ' N ' : ' S ') +
        Math.abs(c.lon).toFixed(2) + (c.lon >= 0 ? ' E' : ' W') + '.';
      return a;
    }

    // The OpenStreetMap building boxes (static/js/buildings3d.js) cast too.
    function castFromBuildings() {
      var list = viewer.dataSources && viewer.dataSources.list ? viewer.dataSources.list : null;
      var n = viewer.dataSources ? viewer.dataSources.length : 0;
      for (var i = 0; i < n; i++) {
        var ds = list ? list[i] : viewer.dataSources.get(i);
        if (!ds || ds.name !== BUILDINGS_DS || !ds.entities) continue;
        ds.entities.values.forEach(function (e) {
          if (!e.polygon || e._sdaShadowMarked) return;
          e._sdaShadowMarked = true;
          m.marked.push({ e: e, was: e.polygon.shadows });
          e.polygon.shadows = C.ShadowMode.ENABLED;
        });
      }
    }

    function setDaylight(on) {
      var v = global.SDAVisuals;
      if (v && typeof v.setOption === 'function') { try { v.setOption('daylight', on); } catch (e) { /* stays */ } }
    }

    function setOn(on, why) {
      on = !!on;
      if (on === m.on) return m.on;
      if (on) {
        m.saved = { shadows: viewer.shadows, terrain: viewer.terrainShadows };
        viewer.shadows = true;
        viewer.terrainShadows = C.ShadowMode.ENABLED;
        var sm = viewer.shadowMap || scene.shadowMap;
        if (sm) {
          try { sm.softShadows = true; sm.size = SHADOW_SIZE; sm.darkness = 0.35; } catch (e) { /* defaults */ }
        }
        var v = global.SDAVisuals;
        m.daylightWasOn = !!(v && v.isDaylight && v.isDaylight());
        if (m.daylightWasOn) setDaylight(false);
        castFromBuildings();
        m.monitor = fpsMonitor();
        var onFrame = function () {
          if (!m.on) return;
          var r = m.monitor.frame(now());
          if (m.fpsEl && isNum(r.fps)) m.fpsEl.textContent = Math.round(r.fps) + ' fps with shadows';
          if (r.trip) {
            setOn(false, 'Shadows turned off: the globe held at ' + Math.round(r.fps) + ' fps, below ' + FPS_FLOOR + '.');
          }
        };
        m.unhook = scene.postRender.addEventListener(onFrame);
        m.tick = global.setInterval(function () { if (m.on) { castFromBuildings(); paintSun(); } }, 1000);
        m.on = true;
        setStatus(m.daylightWasOn ? 'Shadows on. Always daylight is off so the shadows follow the sun.' : 'Shadows on.');
        intel('Sun shadows on');
      } else {
        if (typeof m.unhook === 'function') { try { m.unhook(); } catch (e) { /* gone */ } }
        m.unhook = null;
        if (m.tick) global.clearInterval(m.tick);
        m.tick = null;
        viewer.shadows = m.saved ? m.saved.shadows : false;
        viewer.terrainShadows = m.saved && m.saved.terrain !== undefined ? m.saved.terrain : C.ShadowMode.RECEIVE_ONLY;
        m.marked.forEach(function (x) {
          try { x.e.polygon.shadows = x.was; x.e._sdaShadowMarked = false; } catch (e) { /* gone */ }
        });
        m.marked = [];
        if (m.daylightWasOn) setDaylight(true);
        m.daylightWasOn = false;
        m.on = false;
        if (m.fpsEl) m.fpsEl.textContent = '';
        setStatus(why || 'Shadows off.');
        if (why) intel(why);
      }
      if (m.toggle) {
        m.toggle.setAttribute('aria-pressed', m.on ? 'true' : 'false');
        m.toggle.textContent = m.on ? 'SHADOWS ON' : 'SHADOWS OFF';
      }
      render();
      return m.on;
    }

    // Move the page clock to `hours` local solar time at the view centre.
    function setSunHour(hours) {
      var h = Math.max(0, Math.min(24, Number(hours) || 0));
      var c = viewCentre();
      var d = solarHourToDate(simDate(), c.lon, h);
      if (typeof global.setClockDate === 'function' && global.timeState) {
        global.timeState.live = false;
        global.setClockDate(d);
        if (typeof global.updateTimeDisplay === 'function') { try { global.updateTimeDisplay(); } catch (e) { /* display only */ } }
      } else {
        viewer.clock.currentTime = C.JulianDate.fromDate(d);
      }
      paintSun();
      render();
      return d;
    }

    function animateDay(on) {
      m.animating = on === undefined ? !m.animating : !!on;
      var speed = m.animating ? DAY_SPEED : 1;
      if (typeof global.setClockSpeed === 'function') {
        try { global.setClockSpeed(speed); } catch (e) { viewer.clock.multiplier = speed; }
      } else {
        viewer.clock.multiplier = speed;
      }
      if (m.animating) {
        if (global.timeState) global.timeState.live = false;
        viewer.clock.shouldAnimate = true;
      }
      if (m.animBtn) m.animBtn.setAttribute('aria-pressed', m.animating ? 'true' : 'false');
      setStatus(m.animating ? 'The day plays at an hour a second.' : 'Day animation stopped; the clock runs at normal speed.');
      return m.animating;
    }

    function buildPanel() {
      var root = el('div', 'panel collapsed sunshadow');
      root.appendChild(el('h3', '', 'SUN AND SHADOWS'));
      var body = el('div', 'panel-body');
      root.appendChild(body);
      body.appendChild(el('div', 'ss-warn', WARNING));
      var btns = el('div', 'ss-btns');
      m.toggle = button('SHADOWS OFF', 'Cast shadows from the sun on terrain, buildings and 3D tiles');
      m.toggle.setAttribute('aria-pressed', 'false');
      m.toggle.addEventListener('click', function () { setOn(!m.on); });
      m.animBtn = button('ANIMATE DAY', 'Play the day at an hour a second');
      m.animBtn.setAttribute('aria-pressed', 'false');
      m.animBtn.addEventListener('click', function () { animateDay(); });
      btns.appendChild(m.toggle);
      btns.appendChild(m.animBtn);
      body.appendChild(btns);
      var row = el('div', 'ss-row');
      row.appendChild(el('span', 'ss-lab', 'SUN AT'));
      m.slider = el('input');
      m.slider.type = 'range';
      m.slider.min = '0';
      m.slider.max = '24';
      m.slider.step = '0.25';
      m.slider.value = '12';
      m.slider.setAttribute('aria-label', 'Sun at, local solar time at the view centre');
      m.slider.addEventListener('input', function () { m.dragging = true; setSunHour(Number(m.slider.value)); m.dragging = false; });
      row.appendChild(m.slider);
      m.timeOut = el('span', 'ss-val', '--:--');
      row.appendChild(m.timeOut);
      body.appendChild(row);
      m.sunEl = el('div', 'ss-sun', '');
      body.appendChild(m.sunEl);
      m.fpsEl = el('div', 'ss-status', '');
      body.appendChild(m.fpsEl);
      m.statusEl = el('div', 'ss-status', '');
      body.appendChild(m.statusEl);
      body.appendChild(el('div', 'ss-credit', CREDIT));
      return root;
    }

    m.root = buildPanel();
    try { paintSun(); } catch (e) { /* the first tick paints */ }
    m.setOn = setOn;
    m.setSunHour = setSunHour;
    m.animateDay = animateDay;
    m.paintSun = paintSun;
    m.isOn = function () { return m.on; };
    return m;
  }

  var current = null;

  function init(ctx) {
    try {
      if (!ctx || !ctx.viewer || !global.Cesium) return false;
      injectStyle();
      current = createModule(ctx);
      if (ctx.mount && typeof ctx.mount.appendChild === 'function') ctx.mount.appendChild(current.root);
      return true;
    } catch (err) {
      try { if (ctx && ctx.addIntelItem) ctx.addIntelItem('Sun and shadows did not start: ' + err.message); } catch (e) { /* quiet */ }
      return false;
    }
  }

  global.SDASunShadow = {
    init: init,
    setEnabled: function (on) { if (current && !on) current.setOn(false); },
    setOn: function (on) { return current ? current.setOn(on) : false; },
    isOn: function () { return !!(current && current.isOn()); },
    setSunHour: function (h) { return current ? current.setSunHour(h) : null; },
    animateDay: function (on) { return current ? current.animateDay(on) : false; },
    fpsMonitor: fpsMonitor,
    sunAngles: sunAngles,
    solarHourToDate: solarHourToDate,
    solarHourOf: solarHourOf,
    FPS_FLOOR: FPS_FLOOR
  };
})(typeof window !== 'undefined' ? window : this);
