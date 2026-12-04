// My location: the owner's own position on the globe, live, from this device.
//
// Google Earth Pro's GPS import and live tracking, in the browser:
//   - MY LOCATION asks the browser for the position (permission is asked only
//     when the button is pressed) and draws a blue dot with its accuracy circle
//     and the trail walked since; FOLLOW keeps the view on it.
//   - CONNECT GPS (NMEA) reads a USB or Bluetooth-serial GPS over Web Serial
//     (Chrome and Edge only): $GPGGA / $GPRMC sentences (and the GN, GL, GA
//     and BD talkers that newer receivers send), checksums checked.
//   - OPEN NMEA LOG draws a recorded NMEA file as a track the time bar plays.
//
// Privacy, by construction: this file makes no network request of any kind
// (no fetch, no XMLHttpRequest, no beacon, no socket) and stores nothing (no
// localStorage, no cookies). The position lives in this page's memory and is
// gone when the page closes or STOP is pressed. Person tracking stays out: this
// shows the owner's own device only, to the owner, in the owner's browser.
//
// parseNmea(line) -> {lat, lon, alt_m, time, ...} | null is pure. Written for
// this project; nothing adapted. Loaded by worldview.html and started from
// EXTENSIONS with mount 'ext-mylocation'.
(function (global) {
  'use strict';

  var TYPE = 'My location';
  var TRACK_TYPE = 'GPS track';
  var DOT = '#1a73e8';
  var MAX_TRAIL = 2000;
  var HDOP_UERE_M = 5;
  var STYLE_ID = 'sdamylocation-style';
  var BAUDS = [4800, 9600, 19200, 38400, 57600, 115200];
  var PRIVACY = 'Your position stays in this page: it is never sent to the server and nothing is kept after you close it.';

  var CSS = [
    '.ml-btns { display: flex; flex-wrap: wrap; gap: 4px; margin: 4px 0; }',
    '.ml-btn { background: none; border: 1px solid rgba(26,115,232,0.7); font: inherit; font-size: 9px;',
    '  color: var(--hud-color, #8ab4f8); padding: 2px 6px; cursor: pointer; border-radius: 2px; }',
    '.ml-btn[aria-pressed=true] { background: rgba(26,115,232,0.3); }',
    '.ml-row { display: flex; align-items: center; gap: 6px; font-size: 9px; margin: 3px 0; }',
    '.ml-row select { font: inherit; font-size: 9px; background: #111; color: var(--hud-color, #8ab4f8);',
    '  border: 1px solid rgba(138,180,248,0.3); }',
    '.ml-fix { font-size: 10px; margin-top: 4px; min-height: 12px; line-height: 1.4; }',
    '.ml-status { font-size: 9px; margin-top: 3px; min-height: 11px; }',
    '.ml-note { font-size: 8px; color: var(--hud-dim, #a5abb3); margin-top: 4px; line-height: 1.4; }'
  ].join('\n');

  function isNum(x) { return typeof x === 'number' && isFinite(x); }

  // ---------------------------------------------------------------- NMEA

  function checksumOk(body, given) {
    var sum = 0;
    for (var i = 0; i < body.length; i++) sum ^= body.charCodeAt(i);
    return sum === parseInt(given, 16);
  }

  // ddmm.mmmm (latitude) or dddmm.mmmm (longitude) and a hemisphere letter.
  function nmeaAngle(value, hemi, degDigits) {
    var v = String(value || '');
    if (!/^\d+(\.\d+)?$/.test(v)) return null;
    var dot = v.indexOf('.');
    var whole = dot < 0 ? v : v.slice(0, dot);
    if (whole.length < degDigits + 2) return null;
    var deg = Number(whole.slice(0, whole.length - 2));
    var min = Number(v.slice(whole.length - 2));
    if (!isFinite(deg) || !isFinite(min) || min >= 60) return null;
    var out = deg + min / 60;
    var h = String(hemi || '').toUpperCase();
    if (h === 'S' || h === 'W') out = -out;
    else if (h !== 'N' && h !== 'E') return null;
    return out;
  }

  function nmeaTime(hms) {
    var m = /^(\d{2})(\d{2})(\d{2}(?:\.\d+)?)$/.exec(String(hms || ''));
    if (!m) return null;
    if (Number(m[1]) > 23 || Number(m[2]) > 59 || Number(m[3]) >= 61) return null;
    return m[1] + ':' + m[2] + ':' + m[3];
  }

  // One NMEA 0183 sentence to a fix, or null for anything else (another
  // sentence, no fix yet, a bad checksum, junk). GGA has no date, so its time
  // is the UTC time of day "hh:mm:ss"; RMC carries the date, so its time is an
  // ISO instant "YYYY-MM-DDThh:mm:ssZ".
  function parseNmea(line) {
    var s = String(line == null ? '' : line).trim();
    var m = /^\$([A-Z]{2})(GGA|RMC),([^*]*)(?:\*([0-9A-Fa-f]{2}))?$/.exec(s);
    if (!m) return null;
    if (m[4] !== undefined && !checksumOk(s.slice(1, s.indexOf('*')), m[4])) return null;
    var f = m[3].split(',');
    var talker = m[1];
    if (m[2] === 'GGA') {
      var quality = Number(f[5]);
      if (!(quality > 0)) return null;
      var lat = nmeaAngle(f[1], f[2], 2);
      var lon = nmeaAngle(f[3], f[4], 3);
      if (lat === null || lon === null || Math.abs(lat) > 90 || Math.abs(lon) > 180) return null;
      var alt = f[8] === '' || f[8] === undefined ? null : Number(f[8]);
      var hdop = f[7] === '' || f[7] === undefined ? null : Number(f[7]);
      var sats = f[6] === '' || f[6] === undefined ? null : Number(f[6]);
      return { kind: 'GGA', talker: talker, lat: lat, lon: lon,
        alt_m: isNum(alt) ? alt : null, time: nmeaTime(f[0]),
        quality: quality, sats: isNum(sats) ? sats : null, hdop: isNum(hdop) ? hdop : null };
    }
    if (String(f[1]).toUpperCase() !== 'A') return null;
    var la = nmeaAngle(f[2], f[3], 2);
    var lo = nmeaAngle(f[4], f[5], 3);
    if (la === null || lo === null || Math.abs(la) > 90 || Math.abs(lo) > 180) return null;
    var t = nmeaTime(f[0]);
    var d = /^(\d{2})(\d{2})(\d{2})$/.exec(String(f[8] || ''));
    var time = t;
    if (t && d) {
      var yy = Number(d[3]);
      var year = yy < 80 ? 2000 + yy : 1900 + yy;
      time = year + '-' + d[2] + '-' + d[1] + 'T' + t + 'Z';
    }
    var kn = f[6] === '' ? null : Number(f[6]);
    var course = f[7] === '' ? null : Number(f[7]);
    return { kind: 'RMC', talker: talker, lat: la, lon: lo, alt_m: null, time: time,
      speed_kn: isNum(kn) ? kn : null, course_deg: isNum(course) ? course : null };
  }

  // A whole NMEA log to a track: one point per second with a date, GGA
  // heights joined to the RMC fix of the same second.
  function nmeaTrack(text) {
    var pts = [];
    var bySecond = {};
    var day = null;
    var alts = {};
    String(text || '').split(/\r?\n/).forEach(function (line) {
      var fix = parseNmea(line);
      if (!fix || !fix.time) return;
      if (fix.kind === 'GGA') {
        alts[fix.time.slice(0, 8)] = fix.alt_m;
        if (!day) return;
        var iso = day + 'T' + fix.time.slice(0, 8) + 'Z';
        var at = bySecond[iso];
        if (at !== undefined) { if (pts[at].alt_m === null) pts[at].alt_m = fix.alt_m; return; }
        bySecond[iso] = pts.length;
        pts.push({ lat: fix.lat, lon: fix.lon, alt_m: fix.alt_m, time: iso });
        return;
      }
      if (fix.time.length <= 10) return;
      day = fix.time.slice(0, 10);
      var key = fix.time.slice(0, 19) + 'Z';
      if (bySecond[key] !== undefined) return;
      bySecond[key] = pts.length;
      var a = alts[fix.time.slice(11, 19)];
      pts.push({ lat: fix.lat, lon: fix.lon, alt_m: isNum(a) ? a : null, time: key });
    });
    pts.sort(function (p, q) { return Date.parse(p.time) - Date.parse(q.time); });
    return pts;
  }

  function haversineM(a, b) {
    var r = Math.PI / 180;
    var dLat = (b.lat - a.lat) * r;
    var dLon = (b.lon - a.lon) * r;
    var h = Math.sin(dLat / 2) * Math.sin(dLat / 2) +
      Math.cos(a.lat * r) * Math.cos(b.lat * r) * Math.sin(dLon / 2) * Math.sin(dLon / 2);
    return 2 * 6371008.8 * Math.asin(Math.min(1, Math.sqrt(h)));
  }

  function fmtLatLon(lat, lon) {
    return Math.abs(lat).toFixed(6) + (lat >= 0 ? ' N, ' : ' S, ') +
      Math.abs(lon).toFixed(6) + (lon >= 0 ? ' E' : ' W');
  }

  function distText(m) {
    return m >= 1000 ? (Math.round(m / 10) / 100) + ' km' : Math.round(m) + ' m';
  }

  // ---------------------------------------------------------------- module

  function el(tag, cls, text) {
    var n = global.document.createElement(tag);
    if (cls) n.className = cls;
    if (text !== undefined && text !== null) n.textContent = String(text);
    return n;
  }

  function button(text, title) {
    var b = el('button', 'ml-btn', text);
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

  function geoError(err) {
    var code = err && err.code;
    if (code === 1) return 'Location permission was refused, so your position is not shown. To allow it, open the site settings beside the address bar, then press My location again.';
    if (code === 2) return 'This device could not work out its position (no GPS, Wi-Fi or network fix).';
    if (code === 3) return 'The position did not arrive in time. Press MY LOCATION to try again.';
    return 'The position could not be read: ' + ((err && err.message) || 'unknown error') + '.';
  }

  function createModule(ctx) {
    var C = global.Cesium;
    var viewer = ctx.viewer;
    var nav = global.navigator || {};
    var m = { fix: null, source: null, watchId: null, follow: false, trail: [], serial: null,
      flown: false, tracks: [] };

    m.ds = new C.CustomDataSource('mylocation');
    try { viewer.dataSources.add(m.ds); } catch (e) { /* the panel still says what happened */ }

    function render() { try { if (viewer.scene && viewer.scene.requestRender) viewer.scene.requestRender(); } catch (e) { /* next frame */ } }
    function setStatus(t) { if (m.statusEl) m.statusEl.textContent = t || ''; }

    // The panel may be closed (the round button on the globe does not open it), so a
    // problem is also said over the globe, where the press happened.
    function problem(t) {
      setStatus(t);
      var ui = global.SDAEarthUI;
      if (ui && typeof ui.snack === 'function' && ui.snack(t, 9000)) return;
      if (ctx.addIntelItem) ctx.addIntelItem(t);
    }

    function rows() {
      var f = m.fix;
      if (!f) return [];
      var out = [
        ['POSITION', fmtLatLon(f.lat, f.lon)],
        ['ACCURACY', isNum(f.accuracy_m) ? '+/- ' + Math.round(f.accuracy_m) + ' m' +
          (f.accuracyFromHdop ? ' (estimate from HDOP)' : '') : 'not given'],
        ['ALTITUDE', isNum(f.alt_m) ? Math.round(f.alt_m) + ' m' : 'not given'],
        ['SOURCE', m.source === 'serial' ? 'GPS over serial (NMEA)' : 'This browser (Geolocation API)'],
        ['TIME', f.time || '--']
      ];
      if (isNum(f.speed_ms)) out.push(['SPEED', (Math.round(f.speed_ms * 36) / 10) + ' km/h']);
      if (isNum(f.heading_deg)) out.push(['HEADING', Math.round(f.heading_deg) + ' deg']);
      if (m.trail.length > 1) out.push(['TRAIL', m.trail.length + ' fixes this session']);
      out.push(['PRIVACY', 'Shown in this page only; never sent to the server']);
      return out;
    }

    function ensureEntities() {
      if (m.dot) return;
      var blue = C.Color.fromCssColorString(DOT);
      var props = function () { return { type: TYPE, detail_rows: rows() }; };
      var posCb = typeof C.CallbackPositionProperty === 'function' ?
        new C.CallbackPositionProperty(function () { return m.fix ? C.Cartesian3.fromDegrees(m.fix.lon, m.fix.lat) : undefined; }, false) :
        new C.CallbackProperty(function () { return m.fix ? C.Cartesian3.fromDegrees(m.fix.lon, m.fix.lat) : undefined; }, false);
      m.dot = m.ds.entities.add({
        name: TYPE,
        position: posCb,
        point: { pixelSize: 14, color: blue, outlineColor: C.Color.WHITE, outlineWidth: 3,
          heightReference: C.HeightReference ? C.HeightReference.CLAMP_TO_GROUND : undefined,
          disableDepthTestDistance: Number.POSITIVE_INFINITY },
        properties: props()
      });
      var radius = new C.CallbackProperty(function () {
        return m.fix && isNum(m.fix.accuracy_m) ? Math.max(1, m.fix.accuracy_m) : 1;
      }, false);
      m.circle = m.ds.entities.add({
        name: TYPE + ' accuracy',
        position: posCb,
        ellipse: { semiMajorAxis: radius, semiMinorAxis: radius,
          material: blue.withAlpha ? blue.withAlpha(0.18) : blue,
          outline: false },
        properties: props()
      });
      m.trailEnt = m.ds.entities.add({
        name: TYPE + ' trail',
        polyline: { positions: new C.CallbackProperty(function () {
          return m.trail.map(function (p) { return C.Cartesian3.fromDegrees(p.lon, p.lat); });
        }, false), width: 3, clampToGround: true, material: blue.withAlpha ? blue.withAlpha(0.7) : blue },
        properties: props()
      });
    }

    // Card rows change with every fix; the entities carry the latest.
    function refreshProps() {
      [m.dot, m.circle, m.trailEnt].forEach(function (e) {
        if (e) e.properties = { type: TYPE, detail_rows: rows() };
      });
    }

    function paintFix() {
      if (!m.fixEl) return;
      if (!m.fix) { m.fixEl.textContent = ''; return; }
      var f = m.fix;
      m.fixEl.textContent = fmtLatLon(f.lat, f.lon) +
        (isNum(f.accuracy_m) ? ', +/- ' + Math.round(f.accuracy_m) + ' m' : '') +
        (isNum(f.alt_m) ? ', ' + Math.round(f.alt_m) + ' m up' : '') +
        (m.source === 'serial' ? ' (GPS)' : ' (browser)');
    }

    function flyTo(f, instant) {
      try {
        var c = viewer.camera.positionCartographic;
        var h = c && isNum(c.height) ? Math.max(300, Math.min(c.height, 20000)) : 2000;
        if (!m.flown) h = 1500;
        viewer.camera.flyTo({ destination: C.Cartesian3.fromDegrees(f.lon, f.lat, h), duration: instant ? 0.6 : 1.5 });
      } catch (e) { /* stay */ }
    }

    // Every fix, from either source, comes through here.
    function update(f, source) {
      if (!f || !isNum(f.lat) || !isNum(f.lon)) return null;
      var prev = m.fix;
      m.fix = f;
      m.source = source;
      var last = m.trail[m.trail.length - 1];
      if (!last || haversineM(last, f) > 2) {
        m.trail.push({ lat: f.lat, lon: f.lon });
        if (m.trail.length > MAX_TRAIL) m.trail.shift();
      }
      ensureEntities();
      refreshProps();
      paintFix();
      if (!m.flown) { if (stillHere()) flyTo(f, false); m.flown = true; } else if (m.follow && (!prev || haversineM(prev, f) > 3)) flyTo(f, true);
      render();
      return m.fix;
    }

    function fromBrowser(pos) {
      var c = pos && pos.coords;
      if (!c) return null;
      return update({ lat: c.latitude, lon: c.longitude, accuracy_m: c.accuracy,
        alt_m: isNum(c.altitude) ? c.altitude : null, speed_ms: isNum(c.speed) ? c.speed : null,
        heading_deg: isNum(c.heading) ? c.heading : null,
        time: new Date(isNum(pos.timestamp) ? pos.timestamp : Date.now()).toISOString().slice(0, 19) + 'Z' }, 'browser');
    }

    // A position that comes after the person has gone somewhere else is drawn, not flown to.
    function stillHere() {
      var FL = global.SDAFlight;
      return !m.turn || !FL || !FL.holds || FL.holds(m.turn);
    }

    function startBrowser() {
      if (m.watchId !== null) return true;
      if (global.isSecureContext === false) {
        problem('Browsers give the position only to secure pages: open Vantage on https or on localhost.');
        return false;
      }
      if (!nav.geolocation || typeof nav.geolocation.watchPosition !== 'function') {
        problem('This browser has no location service.');
        return false;
      }
      setStatus('Asking the browser for your position...');
      m.turn = global.SDAFlight && global.SDAFlight.turn ? global.SDAFlight.turn() : 0;
      m.watchId = nav.geolocation.watchPosition(function (pos) {
        fromBrowser(pos);
        setStatus('Live position from this browser.');
      }, function (err) {
        problem(geoError(err));
        if (err && err.code === 1) stopBrowser(true);
      }, { enableHighAccuracy: true, maximumAge: 5000, timeout: 30000 });
      if (m.locBtn) m.locBtn.setAttribute('aria-pressed', 'true');
      return true;
    }

    function stopBrowser(quiet) {
      if (m.watchId !== null && nav.geolocation && nav.geolocation.clearWatch) {
        try { nav.geolocation.clearWatch(m.watchId); } catch (e) { /* gone */ }
      }
      m.watchId = null;
      if (m.locBtn) m.locBtn.setAttribute('aria-pressed', 'false');
      if (!quiet) setStatus('Location stopped.');
    }

    // ---- Web Serial NMEA

    var gga = null;
    function feedLine(line) {
      var fix = parseNmea(line);
      if (!fix) return null;
      if (fix.kind === 'GGA') {
        gga = fix;
        return update({ lat: fix.lat, lon: fix.lon, alt_m: fix.alt_m,
          accuracy_m: isNum(fix.hdop) ? fix.hdop * HDOP_UERE_M : null, accuracyFromHdop: isNum(fix.hdop),
          time: fix.time + ' UTC', sats: fix.sats }, 'serial');
      }
      return update({ lat: fix.lat, lon: fix.lon, alt_m: gga ? gga.alt_m : null,
        accuracy_m: gga && isNum(gga.hdop) ? gga.hdop * HDOP_UERE_M : null, accuracyFromHdop: !!(gga && isNum(gga.hdop)),
        speed_ms: isNum(fix.speed_kn) ? fix.speed_kn * 0.514444 : null, heading_deg: fix.course_deg,
        time: fix.time }, 'serial');
    }

    function connectSerial() {
      if (m.serial) { disconnectSerial(); return Promise.resolve(false); }
      if (!nav.serial || typeof nav.serial.requestPort !== 'function') {
        setStatus('CONNECT GPS needs Web Serial, which only Chrome and Edge have.');
        return Promise.resolve(false);
      }
      var baud = m.baudSel ? Number(m.baudSel.value) : 4800;
      var state = { port: null, reader: null, closed: false };
      m.serial = state;
      if (m.gpsBtn) m.gpsBtn.setAttribute('aria-pressed', 'true');
      return Promise.resolve(nav.serial.requestPort()).then(function (port) {
        state.port = port;
        return port.open({ baudRate: baud });
      }).then(function () {
        setStatus('GPS connected at ' + baud + ' baud; waiting for a fix...');
        var decoder = typeof global.TextDecoderStream === 'function' ? new global.TextDecoderStream() : null;
        var stream = decoder ? state.port.readable.pipeThrough(decoder) : state.port.readable;
        state.reader = stream.getReader();
        var bytes = decoder ? null : new global.TextDecoder();
        var buf = '';
        var seen = 0;
        function pump() {
          return state.reader.read().then(function (r) {
            if (r.done || state.closed) return null;
            buf += bytes ? bytes.decode(r.value, { stream: true }) : r.value;
            var lines = buf.split(/\r?\n/);
            buf = lines.pop();
            if (buf.length > 4096) buf = '';
            lines.forEach(function (l) {
              if (feedLine(l)) {
                if (!seen) setStatus('Live position from the GPS (NMEA at ' + baud + ' baud).');
                seen++;
              }
            });
            return pump();
          });
        }
        return pump();
      }).catch(function (err) {
        var name = err && err.name;
        if (name === 'NotFoundError') setStatus('No GPS port was chosen.');
        else setStatus('The GPS could not be read: ' + ((err && err.message) || 'unknown error') + '.');
      }).then(function () {
        if (m.serial === state) disconnectSerial(true);
        return true;
      });
    }

    function disconnectSerial(quiet) {
      var s = m.serial;
      m.serial = null;
      if (m.gpsBtn) m.gpsBtn.setAttribute('aria-pressed', 'false');
      if (!s) return;
      s.closed = true;
      var done = s.reader ? Promise.resolve(s.reader.cancel()).catch(function () {}) : Promise.resolve();
      done.then(function () {
        try { if (s.reader && s.reader.releaseLock) s.reader.releaseLock(); } catch (e) { /* gone */ }
        if (s.port && s.port.close) return Promise.resolve(s.port.close()).catch(function () {});
        return null;
      });
      if (!quiet) setStatus('GPS disconnected.');
    }

    function stopAll() {
      stopBrowser(true);
      disconnectSerial(true);
      m.fix = null;
      m.source = null;
      m.trail = [];
      m.flown = false;
      m.turn = 0;
      [m.dot, m.circle, m.trailEnt].forEach(function (e) { try { if (e) m.ds.entities.remove(e); } catch (err) { /* gone */ } });
      m.dot = m.circle = m.trailEnt = null;
      paintFix();
      setStatus('Stopped. Your position is cleared from this page.');
      render();
    }

    function setFollow(on) {
      m.follow = on === undefined ? !m.follow : !!on;
      if (m.followBtn) m.followBtn.setAttribute('aria-pressed', m.follow ? 'true' : 'false');
      if (m.follow && m.fix) flyTo(m.fix, true);
      return m.follow;
    }

    // ---- NMEA log file to a track the time bar plays

    function loadLog(text, name) {
      var pts = nmeaTrack(text);
      if (pts.length < 2) {
        setStatus((name || 'That file') + ' has fewer than two dated fixes ($GPRMC with a date), so no track.');
        return null;
      }
      var dist = 0;
      for (var i = 1; i < pts.length; i++) dist += haversineM(pts[i - 1], pts[i]);
      var label = name || 'NMEA log';
      var trackRows = [
        ['FILE', label],
        ['FIXES', String(pts.length)],
        ['FROM', pts[0].time.replace('T', ' ')],
        ['TO', pts[pts.length - 1].time.replace('T', ' ')],
        ['DISTANCE', distText(dist)],
        ['PRIVACY', 'Read in this page; never uploaded']
      ];
      var col = C.Color.fromCssColorString(DOT);
      var positions = pts.map(function (p) { return C.Cartesian3.fromDegrees(p.lon, p.lat); });
      var line = m.ds.entities.add({
        name: TRACK_TYPE + ': ' + label,
        polyline: { positions: positions, width: 3, clampToGround: true, material: col },
        properties: { type: TRACK_TYPE, detail_rows: trackRows }
      });
      var mover = null;
      if (typeof C.SampledPositionProperty === 'function' && C.JulianDate && C.JulianDate.fromIso8601) {
        var sp = new C.SampledPositionProperty();
        pts.forEach(function (p) { sp.addSample(C.JulianDate.fromIso8601(p.time), C.Cartesian3.fromDegrees(p.lon, p.lat)); });
        var start = C.JulianDate.fromIso8601(pts[0].time);
        var stop = C.JulianDate.fromIso8601(pts[pts.length - 1].time);
        mover = m.ds.entities.add({
          name: TRACK_TYPE + ': ' + label + ' (position at the clock time)',
          availability: C.TimeIntervalCollection && C.TimeInterval ?
            new C.TimeIntervalCollection([new C.TimeInterval({ start: start, stop: stop })]) : undefined,
          position: sp,
          point: { pixelSize: 10, color: col, outlineColor: C.Color.WHITE, outlineWidth: 2,
            heightReference: C.HeightReference ? C.HeightReference.CLAMP_TO_GROUND : undefined,
            disableDepthTestDistance: Number.POSITIVE_INFINITY },
          properties: { type: TRACK_TYPE, detail_rows: trackRows }
        });
      }
      var t = { name: label, points: pts, line: line, mover: mover, distanceM: dist };
      m.tracks.push(t);
      try { viewer.flyTo ? viewer.flyTo(line) : flyTo(pts[0], false); } catch (e) { flyTo(pts[0], false); }
      setStatus('Track ' + label + ': ' + pts.length + ' fixes, ' + distText(dist) + ', ' +
        pts[0].time.replace('T', ' ') + ' to ' + pts[pts.length - 1].time.replace('T', ' ') +
        '. Set the time bar inside that span to see the moving dot.');
      render();
      return t;
    }

    function buildPanel() {
      var root = el('div', 'panel collapsed mylocation');
      root.appendChild(el('h3', '', 'MY LOCATION'));
      var body = el('div', 'panel-body');
      root.appendChild(body);
      var btns = el('div', 'ml-btns');
      m.locBtn = button('MY LOCATION', 'Show where this device is (the browser asks permission now)');
      m.locBtn.setAttribute('aria-pressed', 'false');
      m.locBtn.addEventListener('click', function () {
        if (m.watchId !== null) { if (m.fix) flyTo(m.fix, false); return; }
        startBrowser();
      });
      m.followBtn = button('FOLLOW', 'Keep the view on your position');
      m.followBtn.setAttribute('aria-pressed', 'false');
      m.followBtn.addEventListener('click', function () { setFollow(); });
      var stop = button('STOP', 'Stop and clear your position from this page');
      stop.addEventListener('click', stopAll);
      [m.locBtn, m.followBtn, stop].forEach(function (b) { btns.appendChild(b); });
      body.appendChild(btns);
      var row = el('div', 'ml-row');
      m.gpsBtn = button('CONNECT GPS (NMEA)', 'Read a USB or serial GPS over Web Serial (Chrome and Edge)');
      m.gpsBtn.setAttribute('aria-pressed', 'false');
      m.gpsBtn.addEventListener('click', function () { connectSerial(); });
      row.appendChild(m.gpsBtn);
      m.baudSel = el('select');
      m.baudSel.setAttribute('aria-label', 'GPS baud rate');
      m.baudSel.setAttribute('title', 'Baud rate: 4800 is the NMEA standard, many USB receivers use 9600');
      BAUDS.forEach(function (b) {
        var o = el('option', '', b + ' baud');
        o.value = String(b);
        m.baudSel.appendChild(o);
      });
      m.baudSel.value = '4800';
      row.appendChild(m.baudSel);
      body.appendChild(row);
      var row2 = el('div', 'ml-btns');
      var logBtn = button('OPEN NMEA LOG', 'Draw a recorded NMEA file as a track the time bar plays');
      m.file = el('input');
      m.file.type = 'file';
      m.file.setAttribute('accept', '.nmea,.txt,.log');
      m.file.style.display = 'none';
      m.file.addEventListener('change', function () {
        var f = m.file.files && m.file.files[0];
        if (!f) return;
        Promise.resolve(f.text()).then(function (t) { loadLog(t, f.name); },
          function (err) { setStatus('Could not read the file: ' + ((err && err.message) || 'unknown error') + '.'); });
        m.file.value = '';
      });
      logBtn.addEventListener('click', function () { m.file.click(); });
      row2.appendChild(logBtn);
      row2.appendChild(m.file);
      body.appendChild(row2);
      m.fixEl = el('div', 'ml-fix', '');
      body.appendChild(m.fixEl);
      m.statusEl = el('div', 'ml-status', '');
      body.appendChild(m.statusEl);
      body.appendChild(el('div', 'ml-note', PRIVACY));
      return root;
    }

    m.root = buildPanel();
    m.startBrowser = startBrowser;
    m.stopAll = stopAll;
    m.setFollow = setFollow;
    m.connectSerial = connectSerial;
    m.feedLine = feedLine;
    m.loadLog = loadLog;
    m.update = update;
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
      try { if (ctx && ctx.addIntelItem) ctx.addIntelItem('My location did not start: ' + err.message); } catch (e) { /* quiet */ }
      return false;
    }
  }

  global.SDAMyLocation = {
    init: init,
    setEnabled: function (on) { if (current && !on) current.stopAll(); },
    start: function () { return current ? current.startBrowser() : false; },
    stop: function () { if (current) current.stopAll(); },
    follow: function (on) { return current ? current.setFollow(on) : false; },
    connectGps: function () { return current ? current.connectSerial() : Promise.resolve(false); },
    feedNmea: function (line) { return current ? current.feedLine(line) : null; },
    loadNmeaLog: function (text, name) { return current ? current.loadLog(text, name) : null; },
    current: function () {
      var f = current && current.fix;
      return f ? { lat: f.lat, lon: f.lon, alt_m: f.alt_m, accuracy_m: f.accuracy_m, source: current.source } : null;
    },
    trail: function () { return current ? current.trail.slice() : []; },
    parseNmea: parseNmea,
    nmeaTrack: nmeaTrack,
    TYPE: TYPE
  };
})(typeof window !== 'undefined' ? window : this);
