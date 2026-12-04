// Flights to a place, the way a person expects of a globe: the view rises, turns to look
// straight down while it is high, crosses the ground along the great circle and comes down
// on the place, which is never out of the frame on the way.
//
// Cesium's own flight moves the camera and lets the place swing through the sky. Here the
// point the camera looks at moves instead, and the distance to it follows the smooth zoom
// and pan path of van Wijk and Nuij (2003), so near and far trips both look even. The
// camera is put where that says on every frame. Any press, wheel, key or touch stops it
// there, another flight replaces it, and with "reduce motion" set the view simply arrives.

(function (global) {
  'use strict';

  var RHO = 1.3;                // how much a trip climbs: van Wijk and Nuij's curve
  var SPEED = 1.15;             // path length per second before the limits below
  var MIN_S = 1.4;
  var MAX_S = 5.5;
  var MAX_RANGE = 1.5e7;        // the whole globe and some sky
  var LOOK_DOWN_FROM = 3e4;     // metres: from here the view starts to turn straight down
  var LOOK_DOWN_AT = 6e5;       // and by here it has
  var D2R = Math.PI / 180;

  function isNum(v) { return typeof v === 'number' && isFinite(v); }
  function clamp(v, a, b) { return Math.min(b, Math.max(a, v)); }
  function ease(t) { return t * t * t * (t * (t * 6 - 15) + 10); }
  function smooth(a, b, v) { var t = clamp((v - a) / (b - a), 0, 1); return t * t * (3 - 2 * t); }

  // The path from a view of width w0 to one of width w1, u1 metres of ground apart:
  // { length, at(s) -> { u: share of the way, w } } for s from 0 to 1.
  function path(w0, w1, u1) {
    if (u1 < 1e-3 * Math.min(w0, w1)) {
      var k = Math.log(w1 / w0);
      return { length: Math.abs(k) / RHO, at: function (s) { return { u: s, w: w0 * Math.exp(k * s) }; } };
    }
    function r(i) {
      var w = i ? w1 : w0;
      var b = (w1 * w1 - w0 * w0 + (i ? -1 : 1) * Math.pow(RHO, 4) * u1 * u1) / (2 * w * RHO * RHO * u1);
      return Math.log(-b + Math.sqrt(b * b + 1));
    }
    var r0 = r(0);
    var S = (r(1) - r0) / RHO;
    return { length: S, at: function (s) {
      var x = RHO * S * s + r0;
      var u = w0 / (RHO * RHO) * (Math.cosh(r0) * Math.tanh(x) - Math.sinh(r0));
      return { u: clamp(u / u1, 0, 1), w: w0 * Math.cosh(r0) / Math.cosh(x) };
    } };
  }

  function height(range) { return smooth(Math.log(LOOK_DOWN_FROM), Math.log(LOOK_DOWN_AT), Math.log(range)); }

  function unit(p) {
    var la = p.lat * D2R;
    var lo = p.lon * D2R;
    return [Math.cos(la) * Math.cos(lo), Math.cos(la) * Math.sin(lo), Math.sin(la)];
  }

  // A point a share of the way along the great circle.
  function between(a, b, s) {
    var p = unit(a);
    var q = unit(b);
    var dot = clamp(p[0] * q[0] + p[1] * q[1] + p[2] * q[2], -1, 1);
    var w = Math.acos(dot);
    if (w < 1e-9) return { lat: b.lat, lon: b.lon };
    if (Math.PI - w < 1e-6) { // opposite points: over the pole
      q = unit({ lat: 89.99, lon: a.lon });
      w = Math.acos(clamp(p[0] * q[0] + p[1] * q[1] + p[2] * q[2], -1, 1));
      if (s > 0.5) { p = q; q = unit(b); w = Math.PI - w; s = s * 2 - 1; } else s *= 2;
    }
    var i = Math.sin((1 - s) * w) / Math.sin(w);
    var j = Math.sin(s * w) / Math.sin(w);
    var v = [p[0] * i + q[0] * j, p[1] * i + q[1] * j, p[2] * i + q[2] * j];
    return { lat: Math.atan2(v[2], Math.sqrt(v[0] * v[0] + v[1] * v[1])) / D2R, lon: Math.atan2(v[1], v[0]) / D2R };
  }

  function groundM(a, b) {
    var p = unit(a);
    var q = unit(b);
    return 6371000 * Math.acos(clamp(p[0] * q[0] + p[1] * q[1] + p[2] * q[2], -1, 1));
  }

  function turn(a, b, s) {
    var d = ((b - a) % 360 + 540) % 360 - 180;
    return a + d * s;
  }

  // Everything about a trip that is arithmetic. from and to are { lat, lon, ground, range,
  // heading, pitch } in degrees and metres: what the camera looks at and from where.
  function plan(from, to) {
    var u = groundM(from, to);
    var way = path(Math.max(from.range, 1), Math.max(to.range, 1), u);
    var seconds = clamp(way.length / SPEED, MIN_S, MAX_S);
    return { seconds: seconds, at: function (t) {
      var s = ease(clamp(t, 0, 1));
      var p = way.at(s);
      var range = Math.min(p.w, Math.max(MAX_RANGE, from.range, to.range));
      var at = between(from, to, p.u);
      // How much higher this is than the two ends are, so both keep the pitch they asked for.
      var ends = height(from.range) + (height(to.range) - height(from.range)) * s;
      var down = ends > 0.999 ? 0 : clamp((height(range) - ends) / (1 - ends), 0, 1);
      var pitch = from.pitch + (to.pitch - from.pitch) * s;
      return { lat: at.lat, lon: at.lon, ground: from.ground + (to.ground - from.ground) * p.u,
        range: range, heading: turn(from.heading, to.heading, s), pitch: pitch + (-89.5 - pitch) * down };
    } };
  }

  // ---------------------------------------------------------------------

  var flying = null;

  // ---------------------------------------------------------------------
  // One flight at a time, and the newest wins. Whoever sends the camera somewhere takes a
  // ticket with begin(), and looks it up again (holds) after every wait: a place search, a
  // clear view or a terrain height may answer long after the person has gone elsewhere.
  // The camera's own flights are watched, so a module that only calls camera.flyTo counts
  // as newer too, and so does a press, a wheel, a touch or a key on the globe.
  // ---------------------------------------------------------------------

  var ticket = 1;
  var under = 0;        // the ticket whose trip is not over, 0 when none is
  var ours = 0;         // inside a camera call made for that ticket
  var pins = {};        // card and pin by owner: { lat, lon, drop, ticket }
  var watched = null;   // { cam, cancelFlight }
  var FAR_KM = 50;

  function drop(which) {
    Object.keys(pins).forEach(function (key) {
      var p = pins[key];
      if (!p || (which && !which(p))) return;
      delete pins[key];
      try { p.drop(); } catch (e) { /* its card is gone */ }
    });
  }

  function stopAll() {
    ticket++;
    under = 0;
    cancel();
  }

  function begin() {
    stopAll();
    drop();
    if (watched && watched.cam._currentFlight) run(watched.cancelFlight);
    under = ticket;
    return ticket;
  }

  function holds(t) { return t === ticket; }
  function done(t) { if (t === under) under = 0; }

  function run(fn) {
    ours++;
    try { return fn(); } finally { ours--; }
  }

  // The person took the camera: nothing on its way arrives, and what was opened for it goes.
  function interrupt() {
    var t = under;
    var waiting = !!t || !!flying;
    stopAll();
    if (t) drop(function (p) { return p.ticket === t; });
    var cam = watched && watched.cam;
    if (cam && cam._currentFlight) { run(watched.cancelFlight); waiting = true; }
    return waiting;
  }

  // Another module took the camera. A card about a place far from there goes as well.
  function taken(to) {
    if (ours) return;
    var t = under;
    stopAll();
    drop(function (p) { return (t && p.ticket === t) || (to && apart(p, to) > FAR_KM + to.heightKm * 2); });
  }

  function apart(a, b) {
    var h = Math.pow(Math.sin((b.lat - a.lat) * D2R / 2), 2) +
      Math.cos(a.lat * D2R) * Math.cos(b.lat * D2R) * Math.pow(Math.sin((b.lon - a.lon) * D2R / 2), 2);
    return 2 * 6371 * Math.asin(Math.min(1, Math.sqrt(h)));
  }

  function target(C, cartesian) {
    try {
      if (cartesian && isNum(cartesian.west)) {
        return { lat: (cartesian.south + cartesian.north) / 2 / D2R, lon: (cartesian.west + cartesian.east) / 2 / D2R,
          heightKm: 6371 * Math.abs(cartesian.north - cartesian.south) };
      }
      var c = C.Cartographic.fromCartesian(cartesian);
      return c && isNum(c.latitude) ? { lat: c.latitude / D2R, lon: c.longitude / D2R, heightKm: Math.max(0, c.height || 0) / 1000 } : null;
    } catch (e) { return null; }
  }

  function pin(owner, at, dropIt) {
    pins[owner] = { lat: at.lat, lon: at.lon, drop: dropIt, ticket: under };
  }

  function unpin(owner) { delete pins[owner]; }

  function typing(node) {
    return !!node && (/^(INPUT|TEXTAREA|SELECT)$/.test(node.tagName || '') || node.isContentEditable === true);
  }

  function onKey(e) {
    var k = e && e.key;
    if (!k || e.repeat || e.isComposing) return;
    if (k === 'Escape') { interrupt(); return; }
    if (e.ctrlKey || e.metaKey || e.altKey || /^(Tab|Shift|Control|Alt|AltGraph|Meta|CapsLock|F\d+)$/.test(k)) return;
    if (typing(e.target)) return;
    // Enter and Space on a button are that button's, and it says what it does itself.
    if ((k === 'Enter' || k === ' ') && e.target && /^(BUTTON|A|SUMMARY)$/.test(e.target.tagName || '')) return;
    interrupt();
  }

  function watch(C, viewer) {
    var cam = viewer && viewer.camera;
    if (!cam || (watched && watched.cam === cam)) return false;
    var was = {};
    ['flyTo', 'flyToBoundingSphere', 'flyHome', 'cancelFlight'].forEach(function (name) {
      was[name] = cam[name];
      if (typeof was[name] !== 'function') return;
      cam[name] = function (a) {
        var self = this, args = arguments;
        if (name === 'flyTo') taken(target(C, a && a.destination));
        else if (name === 'flyToBoundingSphere') taken(target(C, a && a.center));
        else taken(null);
        // Cesium's flights call each other; the inner call is the same trip.
        return run(function () { return was[name].apply(self, args); });
      };
    });
    watched = { cam: cam, cancelFlight: function () { if (was.cancelFlight) was.cancelFlight.call(cam); } };
    var canvas = viewer.scene && viewer.scene.canvas;
    if (canvas && typeof canvas.addEventListener === 'function') {
      ['pointerdown', 'wheel', 'touchstart'].forEach(function (t) {
        canvas.addEventListener(t, interrupt, { passive: true, capture: true });
      });
    }
    var doc = global.document;
    if (doc && typeof doc.addEventListener === 'function') {
      doc.addEventListener('keydown', onKey, true);
      doc.addEventListener('sda:satellite-selected', function () { if (!ours) { stopAll(); drop(); } });
    }
    return true;
  }

  function cancel() {
    var f = flying;
    if (!f) return false;
    flying = null;
    f.off();
    if (f.onCancel) f.onCancel();
    return true;
  }

  function hint(v, w) { return v === undefined || v === null ? w : v; }

  // What the camera looks at now, as the start of a trip.
  function now(C, viewer) {
    var cam = viewer.camera;
    var canvas = viewer.scene.canvas;
    var mid = new C.Cartesian2(canvas.clientWidth / 2, canvas.clientHeight / 2);
    var hit = null;
    try {
      var ray = cam.getPickRay(mid);
      hit = (ray && viewer.scene.globe.pick(ray, viewer.scene)) || cam.pickEllipsoid(mid, viewer.scene.globe.ellipsoid);
    } catch (e) { hit = null; }
    var me = cam.positionCartographic;
    if (!hit) {
      return { lat: me.latitude / D2R, lon: me.longitude / D2R, ground: 0, range: Math.max(me.height, 100),
        heading: cam.heading / D2R, pitch: -89.5 };
    }
    var c = C.Cartographic.fromCartesian(hit);
    // Heading and pitch in the frame of the point looked at, which on a round Earth is not
    // the frame of the camera.
    var toCam = C.Matrix4.multiplyByPointAsVector(
      C.Matrix4.inverse(C.Transforms.eastNorthUpToFixedFrame(hit), new C.Matrix4()),
      C.Cartesian3.subtract(cam.positionWC, hit, new C.Cartesian3()), new C.Cartesian3());
    var range = C.Cartesian3.magnitude(toCam);
    var flat = Math.sqrt(toCam.x * toCam.x + toCam.y * toCam.y);
    return { lat: c.latitude / D2R, lon: c.longitude / D2R, ground: c.height, range: range,
      heading: flat < range * 0.02 ? cam.heading / D2R : Math.atan2(-toCam.x, -toCam.y) / D2R,
      pitch: -Math.atan2(toCam.z, flat) / D2R };
  }

  function put(C, viewer, v, keep) {
    var cam = viewer.camera;
    cam.lookAt(C.Cartesian3.fromDegrees(v.lon, v.lat, v.ground),
      new C.HeadingPitchRange(v.heading * D2R, clamp(v.pitch, -89.9, -1) * D2R, Math.max(v.range, 10)));
    cam.lookAtTransform(C.Matrix4.IDENTITY);
    if (keep) keep(cam);
    if (viewer.scene.requestRender) viewer.scene.requestRender();
  }

  function calm() {
    try { return !!(global.matchMedia && global.matchMedia('(prefers-reduced-motion: reduce)').matches); }
    catch (e) { return false; }
  }

  // Fly to { lat, lon, ground, range, heading, pitch }. Returns the seconds it takes, 0 when
  // the view is already there, or null when this view cannot (a flat map, no globe).
  function go(viewer, to, opts) {
    var C = global.Cesium;
    var o = opts || {};
    if (!C || !viewer || !to || !isNum(to.lat) || !isNum(to.lon) || !isNum(to.range)) return null;
    cancel();
    var cam = viewer.camera;
    var scene = viewer.scene;
    if (!scene || !cam || typeof cam.lookAt !== 'function' || typeof global.requestAnimationFrame !== 'function') return null;
    if (C.SceneMode && scene.mode !== undefined && scene.mode !== C.SceneMode.SCENE3D) return null;
    run(function () { if (typeof cam.cancelFlight === 'function') cam.cancelFlight(); });
    viewer.trackedEntity = undefined;
    var end = { lat: to.lat, lon: to.lon, ground: hint(to.ground, 0), range: to.range,
      heading: hint(to.heading, 0), pitch: hint(to.pitch, -45) };
    if (calm() || o.jump) {
      put(C, viewer, end);
      if (o.complete) o.complete();
      return 0;
    }
    var trip = plan(now(C, viewer), end);
    var weight = 1;
    var was = { direction: C.Cartesian3.clone(cam.directionWC), up: C.Cartesian3.clone(cam.upWC) };
    var off = null;
    // The trip starts looking at the ground with no roll. Whatever the person's view had on
    // top of that (a roll, a look at the sky) is kept as a turn of the camera and eased out.
    function keep(c) {
      var axes = [c.right, c.up, c.direction];
      function parts(v) { return axes.map(function (a) { return C.Cartesian3.dot(v, a); }); }
      if (!off) off = { direction: parts(was.direction), up: parts(was.up) };
      if (weight <= 0 || off.direction[2] < -0.2 || (off.direction[2] > 0.99999 && off.up[1] > 0.99999)) return;
      function mix(p, axis) {
        var out = new C.Cartesian3();
        axes.forEach(function (a, i) {
          var k = p[i] * weight + (i === axis ? 1 - weight : 0);
          C.Cartesian3.add(out, C.Cartesian3.multiplyByScalar(a, k, new C.Cartesian3()), out);
        });
        return C.Cartesian3.normalize(out, out);
      }
      c.setView({ orientation: { direction: mix(off.direction, 2), up: mix(off.up, 1) } });
    }
    var canvas = scene.canvas;
    var stops = [[canvas, 'pointerdown'], [canvas, 'wheel'], [canvas, 'touchstart']];
    var f = { onCancel: o.cancel, off: function () {
      stops.forEach(function (s) { s[0].removeEventListener(s[1], stop); });
    } };
    function stop() { if (flying === f) cancel(); }
    stops.forEach(function (s) { s[0].addEventListener(s[1], stop, { passive: true }); });
    flying = f;
    var began = null;
    function frame(t) {
      if (flying !== f) return;
      if (cam._currentFlight) { cancel(); return; } // another module took the camera
      if (began === null) began = t;
      var k = Math.min(1, (t - began) / 1000 / trip.seconds);
      weight = 1 - smooth(0, 0.4, k);
      put(C, viewer, k >= 1 ? end : trip.at(k), keep);
      if (k < 1) { global.requestAnimationFrame(frame); return; }
      flying = null;
      f.off();
      if (o.complete) o.complete();
    }
    global.requestAnimationFrame(frame);
    return trip.seconds;
  }

  global.SDAFlight = { go: go, cancel: cancel, begin: begin, holds: holds, turn: function () { return ticket; }, done: done, run: run, interrupt: interrupt,
    watch: watch, pin: pin, unpin: unpin, waiting: function () { return !!under; }, plan: plan, path: path, between: between,
    flying: function () { return !!flying; }, MAX_S: MAX_S };
})(typeof window !== 'undefined' ? window : this);
