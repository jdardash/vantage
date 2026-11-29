// Pass panel for the WorldView globe: when does the selected satellite rise,
// peak and set over an observer you pick.
//
// Everything shown comes from the server. POST /passes and POST /lookangles
// (sda.routes.passes) do the propagation in one frame; this file only builds
// the request bodies, turns the answers into display rows and draws them. There
// is deliberately no orbital math here, so the browser can never disagree with
// the server about where a satellite is.
//
// The pure helpers at the top need no DOM and are exported for the Node tests
// in tests/test_globe_passpanel.py. init() is the only part that touches the
// page.
//
// Each pass also gets a small polar sky chart (north up, east right, zenith in
// the centre, horizon on the rim) drawn from the samples /passes returns with
// include_samples. The idea comes from the polar plot in keeptrack.space and
// gpredict; the code is written here.
//
// Radio satellites (task B14): the panel also asks GET /api/radiosat/{norad}
// for the satellite's live transmitters (SatNOGS DB, CC BY-SA 4.0, credited
// under the table) and POST /passes with with_range_rate for a range rate
// every 10 s across each pass, computed by the server in ECI from the SGP4
// state. The one sum done here is the Doppler-corrected downlink,
// f * (1 - rate / c), the same formula and constant as sda.radiosat, so a
// click on another transmitter redraws the curve without a new request.

(function (global) {
  'use strict';

  // Limits mirror sda.passes.Observer so a request the panel sends never 422s
  // for a range reason. Altitude is typed in metres (what a person and the
  // browser's geolocation both think in); the route wants kilometres.
  var LAT_RANGE = [-90, 90];
  var LON_RANGE = [-360, 360];
  var ALT_M_RANGE = [-500, 100000];

  var MAX_MESSAGE_CHARS = 150;

  // ---------------------------------------------------------------------
  // Parsing and validation
  // ---------------------------------------------------------------------

  // A plain decimal, or NaN. Number('') is 0 and Number('1e3') is 1000, and
  // neither is what a person typing into a latitude box means, so the text is
  // checked against a strict pattern first.
  function parseNumber(value) {
    if (typeof value === 'number') return isFinite(value) ? value : NaN;
    if (typeof value !== 'string') return NaN;
    var text = value.replace(/^\s+|\s+$/g, '');
    if (!/^[+-]?(\d+\.?\d*|\.\d+)$/.test(text)) return NaN;
    return parseFloat(text);
  }

  function isBlank(value) {
    return value == null || (typeof value === 'string' && /^\s*$/.test(value));
  }

  // A NORAD id as a positive integer, or null. Accepts the digits-only string
  // the page keeps in some dataset attributes.
  function toNoradId(value) {
    var n = value;
    if (typeof n === 'string' && /^\s*\d+\s*$/.test(n)) n = parseInt(n, 10);
    if (typeof n !== 'number' || !isFinite(n) || n <= 0 || Math.floor(n) !== n) return null;
    return n;
  }

  function selectedNoradId(engine) {
    return toNoradId(engine ? engine.selectedId : null);
  }

  // Check the three input values and return either
  //   { ok: true, observer: { latitude_deg, longitude_deg, altitude_km } }
  // in the shape sda.passes.Observer takes, or { ok: false, error: '...' }.
  // `raw` is { lat, lon, alt } as typed (strings) or as filled in (numbers).
  // A blank altitude means ground level.
  function validateObserver(raw) {
    var r = raw || {};
    var lat = parseNumber(r.lat);
    if (isNaN(lat)) return { ok: false, error: 'Enter the latitude as a number of degrees.' };
    if (lat < LAT_RANGE[0] || lat > LAT_RANGE[1]) {
      return { ok: false, error: 'Latitude must be between -90 and 90 degrees.' };
    }
    var lon = parseNumber(r.lon);
    if (isNaN(lon)) return { ok: false, error: 'Enter the longitude as a number of degrees.' };
    if (lon < LON_RANGE[0] || lon > LON_RANGE[1]) {
      return { ok: false, error: 'Longitude must be between -360 and 360 degrees.' };
    }
    var altM = 0;
    if (!isBlank(r.alt)) {
      altM = parseNumber(r.alt);
      if (isNaN(altM)) return { ok: false, error: 'Enter the altitude as a number of metres.' };
      if (altM < ALT_M_RANGE[0] || altM > ALT_M_RANGE[1]) {
        return { ok: false, error: 'Altitude must be between -500 and 100000 metres.' };
      }
    }
    return {
      ok: true,
      observer: { latitude_deg: lat, longitude_deg: lon, altitude_km: altM / 1000 }
    };
  }

  // ---------------------------------------------------------------------
  // Request bodies
  // ---------------------------------------------------------------------

  function copyObserver(observer) {
    if (!observer) return null;
    var lat = observer.latitude_deg;
    var lon = observer.longitude_deg;
    var alt = observer.altitude_km == null ? 0 : observer.altitude_km;
    if (typeof lat !== 'number' || typeof lon !== 'number' || typeof alt !== 'number') return null;
    return { latitude_deg: lat, longitude_deg: lon, altitude_km: alt };
  }

  // Body for POST /passes. The window and elevation floor are left to the
  // route's defaults (24 h above 10 degrees) unless `opts` names them; the
  // response echoes what was used and the panel prints that echo.
  function buildPassRequest(noradId, observer, opts) {
    var id = toNoradId(noradId);
    var obs = copyObserver(observer);
    if (id === null || !obs) return null;
    var body = { observer: obs, norad_id: id };
    var o = opts || {};
    if (o.hours != null) body.hours = o.hours;
    if (o.minElevationDeg != null) body.min_elevation_deg = o.minElevationDeg;
    if (o.start != null) body.start = o.start;
    if (o.includeSamples) body.include_samples = true;
    if (o.withRangeRate) body.with_range_rate = true;
    return body;
  }

  // Body for POST /lookangles: the same observer, one object, now unless
  // `opts.time` pins an instant.
  function buildLookAnglesRequest(noradId, observer, opts) {
    var id = toNoradId(noradId);
    var obs = copyObserver(observer);
    if (id === null || !obs) return null;
    var body = { observer: obs, norad_ids: [id] };
    if (opts && opts.time != null) body.time = opts.time;
    return body;
  }

  // ---------------------------------------------------------------------
  // Formatting
  // ---------------------------------------------------------------------

  // toFixed without the "-0.0" artefact.
  function fixed(value, digits) {
    if (typeof value !== 'number' || !isFinite(value)) return '--';
    var text = value.toFixed(digits);
    return /^-0(\.0+)?$/.test(text) ? text.slice(1) : text;
  }

  function text(value) {
    return (typeof value === 'string' && value) ? value : '--';
  }

  // The server writes ISO 8601 with microseconds and a Z or +00:00 suffix.
  // Not every engine parses six fractional digits, and a string with no zone
  // would be read as local time, so both are normalised first.
  function parseTime(iso) {
    if (typeof iso !== 'string') return null;
    var s = iso.replace(/(\.\d{3})\d+/, '$1');
    if (!/(Z|[+-]\d\d:?\d\d)$/i.test(s)) s += 'Z';
    var d = new Date(s);
    return isNaN(d.getTime()) ? null : d;
  }

  // Local date and time of one instant in `timeZone` (the browser's zone when
  // omitted). hourCycle h23 keeps midnight at 00 instead of 24.
  function localParts(iso, timeZone) {
    var d = parseTime(iso);
    if (!d) return { date: '--', time: '--' };
    var fmt;
    var base = {
      hourCycle: 'h23', year: 'numeric', month: '2-digit', day: '2-digit',
      hour: '2-digit', minute: '2-digit', second: '2-digit'
    };
    try {
      fmt = new Intl.DateTimeFormat(
        'en-US', Object.assign({ timeZone: timeZone || undefined }, base));
    } catch (e) {
      fmt = new Intl.DateTimeFormat('en-US', base); // unknown zone name
    }
    var p = {};
    fmt.formatToParts(d).forEach(function (part) { p[part.type] = part.value; });
    return {
      date: p.year + '-' + p.month + '-' + p.day,
      time: p.hour + ':' + p.minute + ':' + p.second
    };
  }

  // "America/New_York (EDT)": the zone the times are shown in, with its
  // abbreviation for the date in question (it changes with daylight saving).
  function zoneLabel(timeZone, when) {
    var zone = timeZone;
    if (!zone) {
      try { zone = new Intl.DateTimeFormat().resolvedOptions().timeZone; } catch (e) { zone = ''; }
    }
    if (!zone) return 'local time';
    var abbr = '';
    try {
      new Intl.DateTimeFormat('en-US', { timeZone: zone, timeZoneName: 'short' })
        .formatToParts(when || new Date())
        .forEach(function (part) { if (part.type === 'timeZoneName') abbr = part.value; });
    } catch (e) { abbr = ''; }
    return (!abbr || abbr === zone) ? zone : zone + ' (' + abbr + ')';
  }

  // 405 -> "6m 45s", 59 -> "59s", 3725 -> "1h 02m". Anything that is not a
  // non-negative finite number is "--".
  function formatDuration(seconds) {
    if (typeof seconds !== 'number' || !isFinite(seconds) || seconds < 0) return '--';
    var total = Math.round(seconds);
    var h = Math.floor(total / 3600);
    var m = Math.floor((total % 3600) / 60);
    var s = total % 60;
    function two(n) { return (n < 10 ? '0' : '') + n; }
    if (h > 0) return h + 'h ' + two(m) + 'm';
    if (m > 0) return m + 'm ' + two(s) + 's';
    return s + 's';
  }

  // What the sunlit and visible flags on a pass add up to. `sunlit` is the
  // satellite outside Earth's shadow at its peak; `visible` is sunlit with the
  // sun far enough below the observer's horizon for a dark sky.
  function lightLabel(pass) {
    if (pass.visible === true) return 'Visible, sunlit against a dark sky';
    if (pass.sunlit === true) return 'Sunlit, bright sky';
    if (pass.sunlit === false) return 'In Earth shadow';
    return '';
  }

  // One display row per pass in a /passes response, in the order the server
  // sent them. Every value is a string ready to print; anything the response
  // lacks becomes "--" (or "" for the light label) instead of an exception.
  function passRows(response, opts) {
    var zone = opts ? opts.timeZone : undefined;
    var list = (response && Array.isArray(response.passes)) ? response.passes : [];
    var rows = [];
    list.forEach(function (p) {
      if (!p || typeof p !== 'object') return;
      var rise = localParts(p.rise_time, zone);
      var peak = localParts(p.culmination_time, zone);
      var set = localParts(p.set_time, zone);
      rows.push({
        rise: {
          date: rise.date, time: rise.time,
          compass: text(p.rise_compass), azimuth: fixed(p.rise_azimuth_deg, 0)
        },
        peak: {
          date: peak.date, time: peak.time,
          compass: text(p.culmination_compass), azimuth: fixed(p.culmination_azimuth_deg, 0),
          elevation: fixed(p.max_elevation_deg, 1), range: fixed(p.culmination_range_km, 0)
        },
        set: {
          date: set.date, time: set.time,
          compass: text(p.set_compass), azimuth: fixed(p.set_azimuth_deg, 0)
        },
        duration: formatDuration(p.duration_s),
        light: lightLabel(p),
        partial: p.partial === true,
        track: polarTrack(p.samples, POLAR_R),
        rangeRate: Array.isArray(p.range_rate_samples) ? p.range_rate_samples : [],
        rangeRateStep: isNum(p.range_rate_step_s) && p.range_rate_step_s > 0 ?
          p.range_rate_step_s : NaN,
        rangeRateSkipped: isNum(p.range_rate_skipped) && p.range_rate_skipped > 0 ?
          p.range_rate_skipped : 0
      });
    });
    return rows;
  }

  // The "where is it right now" line from a /lookangles response, or null when
  // the object is missing, errored, or the numbers are not there.
  function lookAnglesLine(response, noradId) {
    var id = toNoradId(noradId);
    var list = (response && Array.isArray(response.look_angles)) ? response.look_angles : [];
    var entry = null;
    for (var i = 0; i < list.length; i++) {
      if (list[i] && toNoradId(list[i].norad_id) === id) { entry = list[i]; break; }
    }
    if (!entry || entry.error) return null;
    var az = entry.azimuth_deg;
    var el = entry.elevation_deg;
    var range = entry.range_km;
    if ([az, el, range].some(function (v) { return typeof v !== 'number' || !isFinite(v); })) {
      return null;
    }
    var up = (typeof entry.above_horizon === 'boolean') ? entry.above_horizon : el > 0;
    var compass = (typeof entry.compass === 'string' && entry.compass) ? ' ' + entry.compass : '';
    return 'az ' + fixed(az, 1) + ' deg' + compass + ', el ' + fixed(el, 1) + ' deg (' +
      (up ? 'above' : 'below') + ' horizon), range ' + fixed(range, 0) + ' km';
  }

  // ---------------------------------------------------------------------
  // Error sentences
  // ---------------------------------------------------------------------

  // Collapse whitespace, cap the length and end on a full stop, so whatever
  // the server said fits on one line of the panel.
  function oneLine(message) {
    var t = String(message).replace(/\s+/g, ' ').replace(/^ | $/g, '');
    if (t.length > MAX_MESSAGE_CHARS) t = t.slice(0, MAX_MESSAGE_CHARS - 3) + '...';
    return /[.!?]$/.test(t) ? t : t + '.';
  }

  // One short sentence for a failed call. `status` is the HTTP status, or 0
  // when no response arrived; `body` is the parsed JSON body or null.
  // FastAPI sends 4xx as { detail: "text" } or, for a 422, a list of
  // { loc: [...], msg: "..." }.
  function describeError(status, body) {
    if (!status) return 'Could not reach the server.';
    if (status === 429) {
      var wait = body ? body.retry_after_seconds : null;
      return (typeof wait === 'number' && isFinite(wait))
        ? 'Too many requests, try again in ' + Math.ceil(wait) + ' s.'
        : 'Too many requests, try again shortly.';
    }
    var detail = body ? body.detail : null;
    if (status >= 400 && status < 500) {
      if (typeof detail === 'string' && detail) return oneLine(detail);
      if (Array.isArray(detail) && detail[0] && typeof detail[0].msg === 'string') {
        var loc = Array.isArray(detail[0].loc) ? detail[0].loc.slice() : [];
        if (loc[0] === 'body') loc.shift();
        var where = loc.length ? loc.join('.') : 'the request';
        return oneLine('The server rejected ' + where + ': ' + detail[0].msg);
      }
      return 'The server refused the request (HTTP ' + status + ').';
    }
    return 'The server failed to answer (HTTP ' + status + ').';
  }

  function geolocationMessage(code) {
    if (code === 1) return 'Location permission was denied.';
    if (code === 3) return 'The location request timed out.';
    return 'Your location is unavailable.';
  }

  // "2 passes of ISS (ZARYA) in the next 24 h above 10 deg". The window and
  // the elevation floor are read back from the response, which echoes what the
  // route used, so the panel never hard-codes the route's defaults.
  function tidy(n) { return String(Math.round(n * 10) / 10); }

  function summaryLine(response, name, count) {
    var r = response || {};
    var tail = '';
    if (typeof r.hours === 'number') tail += ' in the next ' + tidy(r.hours) + ' h';
    if (typeof r.min_elevation_deg === 'number') {
      tail += ' above ' + tidy(r.min_elevation_deg) + ' deg';
    }
    if (!count) return 'No passes of ' + name + tail + '.';
    return count + (count === 1 ? ' pass' : ' passes') + ' of ' + name + tail;
  }

  // Degrees for a text box: four decimals is about 10 m, and Math.round keeps
  // float noise like 29.999999999999996 out of the field.
  function degText(value) { return String(Math.round(value * 1e4) / 1e4); }

  function radToDeg(rad) { return rad * 180 / Math.PI; }

  function kmToMetres(km) { return Math.round(km * 1e6) / 1e3; }

  // ---------------------------------------------------------------------
  // Polar sky chart geometry
  // ---------------------------------------------------------------------

  var POLAR_R = 56;

  function round2(n) { return Math.round(n * 100) / 100; }

  // Chart coordinates of one look direction on a polar chart of radius r
  // centred on (r, r): elevation 90 is the centre, 0 is the rim, azimuth runs
  // clockwise from north at the top. Null below the horizon or for junk.
  function polarPoint(azimuthDeg, elevationDeg, r) {
    if (typeof azimuthDeg !== 'number' || typeof elevationDeg !== 'number' ||
        !isFinite(azimuthDeg) || !isFinite(elevationDeg) || elevationDeg < 0) {
      return null;
    }
    var rho = r * (90 - Math.min(90, elevationDeg)) / 90;
    var a = azimuthDeg * Math.PI / 180;
    return { x: round2(r + rho * Math.sin(a)), y: round2(r - rho * Math.cos(a)) };
  }

  // The above-horizon samples of one pass as chart points, in time order.
  function polarTrack(samples, r) {
    var points = [];
    (Array.isArray(samples) ? samples : []).forEach(function (s) {
      if (!s || typeof s !== 'object') return;
      var pt = polarPoint(s.azimuth_deg, s.elevation_deg, r);
      if (pt) points.push(pt);
    });
    return points;
  }

  // SVG path data through the points, or '' when there is no line to draw.
  function polarPath(points) {
    if (!Array.isArray(points) || points.length < 2) return '';
    return points.map(function (pt, i) {
      return (i ? 'L' : 'M') + pt.x + ' ' + pt.y;
    }).join(' ');
  }


  // ---------------------------------------------------------------------
  // Radio: transmitters and Doppler (pure)
  // ---------------------------------------------------------------------

  // Same constant as sda.radiosat.SPEED_OF_LIGHT_KM_S.
  var SPEED_OF_LIGHT_KM_S = 299792.458;
  var RADIO_CREDIT = 'Transmitters: SatNOGS DB (Libre Space Foundation), CC BY-SA 4.0';
  var RADIO_CREDIT_URL = 'https://db.satnogs.org/';

  function isNum(v) { return typeof v === 'number' && isFinite(v); }

  // Doppler shift in Hz, -f * rr / c: positive while the satellite approaches
  // (range rate below zero). NaN for anything that is not two finite numbers.
  function dopplerShiftHz(fHz, rangeRateKmS) {
    if (!isNum(fHz) || !isNum(rangeRateKmS)) return NaN;
    return -fHz * rangeRateKmS / SPEED_OF_LIGHT_KM_S;
  }

  // The frequency heard on the ground, f * (1 - rr / c).
  function receivedHz(fHz, rangeRateKmS) {
    var shift = dopplerShiftHz(fHz, rangeRateKmS);
    return isNaN(shift) ? NaN : fHz + shift;
  }

  // 437800000 -> "437.8000"; a tuning step of 100 Hz is enough to hear FM and
  // narrow enough to show the Doppler move.
  function formatMHz(hz, digits) {
    if (!isNum(hz) || hz <= 0) return '--';
    return (hz / 1e6).toFixed(digits == null ? 4 : digits);
  }

  // 10204 -> "+10.2 kHz", -850 -> "-0.9 kHz".
  function formatShift(hz) {
    if (!isNum(hz)) return '--';
    var text = fixed(Math.abs(hz) / 1e3, 1);
    return (text === '0.0' ? '' : (hz > 0 ? '+' : '-')) + text + ' kHz';
  }

  function bandText(band) {
    if (!band || typeof band !== 'object' || !isNum(band.low_hz)) return '--';
    if (isNum(band.high_hz) && band.high_hz !== band.low_hz) {
      return formatMHz(band.low_hz, 3) + '-' + formatMHz(band.high_hz, 3);
    }
    return formatMHz(band.low_hz);
  }

  // One display row per transmitter in a GET /api/radiosat/{norad} answer.
  // downlinkHz is the frequency the Doppler curve tunes (the low edge of a
  // passband), or null for an uplink-only entry.
  function transmitterRows(response) {
    var list = (response && Array.isArray(response.transmitters)) ? response.transmitters : [];
    var rows = [];
    list.forEach(function (t) {
      if (!t || typeof t !== 'object') return;
      var down = (t.downlink && isNum(t.downlink.low_hz) && t.downlink.low_hz > 0)
        ? t.downlink.low_hz : null;
      rows.push({
        description: text(t.description),
        mode: text(t.mode),
        downlink: bandText(t.downlink),
        uplink: bandText(t.uplink),
        baud: isNum(t.baud) && t.baud > 0 ? String(Math.round(t.baud)) : '',
        downlinkHz: down
      });
    });
    return rows;
  }

  // Index of the transmitter the curves tune by default: the first with a
  // downlink (the server lists them by downlink frequency), or -1.
  function defaultTransmitter(rows) {
    for (var i = 0; i < (rows || []).length; i++) {
      if (rows[i] && isNum(rows[i].downlinkHz)) return i;
    }
    return -1;
  }

  // The sentence under the radio table: the server's error or message, a
  // transport failure, or '' when the list speaks for itself.
  function radioNote(result) {
    if (!result) return '';
    if (!result.ok) return 'Transmitters: ' + describeError(result.status, result.body);
    var body = result.body || {};
    if (typeof body.error === 'string' && body.error) return oneLine(body.error);
    if (typeof body.message === 'string' && body.message) return oneLine(body.message);
    if (!Array.isArray(body.transmitters)) return 'No transmitter list came back.';
    return '';
  }

  // The Doppler track of one pass for one downlink: every range-rate sample
  // the server sent (stepS seconds apart), with the shift and the frequency
  // to tune. A point the server marked gap_before (SGP4 refused the instant
  // before it), or more than one and a half steps after the one before,
  // carries gap: true, so the curve breaks where instants are missing.
  function dopplerTrack(samples, fHz, stepS) {
    var out = [];
    if (!isNum(fHz)) return out;
    var maxGapMs = isNum(stepS) && stepS > 0 ? stepS * 1500 : NaN;
    (Array.isArray(samples) ? samples : []).forEach(function (s) {
      if (!s || typeof s !== 'object') return;
      var d = parseTime(s.time);
      var shift = dopplerShiftHz(fHz, s.range_rate_km_s);
      if (!d || isNaN(shift)) return;
      var prev = out.length ? out[out.length - 1] : null;
      out.push({
        gap: !!prev && (s.gap_before === true ||
          (!isNaN(maxGapMs) && d.getTime() - prev.ms > maxGapMs)),
        time: s.time, ms: d.getTime(), shiftHz: shift, hz: fHz + shift,
        elevation: isNum(s.elevation_deg) ? s.elevation_deg : NaN,
        azimuth: isNum(s.azimuth_deg) ? s.azimuth_deg : NaN
      });
    });
    return out;
  }

  // SVG path of shift against time in a width x height box, zero in the
  // middle and the largest shift at the edge; '' when there is no line. A
  // gap point starts a new subpath instead of drawing across the gap.
  function dopplerPath(track, width, height) {
    if (!Array.isArray(track) || track.length < 2) return '';
    var t0 = track[0].ms;
    var span = track[track.length - 1].ms - t0;
    var peak = 0;
    track.forEach(function (p) { peak = Math.max(peak, Math.abs(p.shiftHz)); });
    if (!(span > 0)) return '';
    var half = height / 2;
    return track.map(function (p, i) {
      var x = round2(width * (p.ms - t0) / span);
      var y = round2(half - (peak > 0 ? p.shiftHz / peak : 0) * (half - 2));
      return (i && !p.gap ? 'L' : 'M') + x + ' ' + y;
    }).join(' ');
  }

  // ---------------------------------------------------------------------
  // Panel (DOM)
  // ---------------------------------------------------------------------

  var STYLE_ID = 'passpanel-style';
  var MARKER_COLOR = '#8ab4f8';

  // Only what the page's own .panel and .mode-btn rules do not already give.
  var CSS = [
    '.passpanel-row { display: flex; align-items: center; gap: 6px; padding: 2px 0;',
    '  font-size: 10px; }',
    '.passpanel-row label { flex: 0 0 36px; font-size: 9px; letter-spacing: 1px;',
    '  color: var(--hud-dim, #a5abb3); }',
    '.passpanel-row input { flex: 1; min-width: 0; background: rgba(138,180,248,0.05);',
    '  border: 1px solid rgba(138,180,248,0.15); color: var(--hud-color, #8ab4f8);',
    '  padding: 3px 5px; font-size: 10px; font-family: inherit; border-radius: 2px;',
    '  outline: none; }',
    '.passpanel-row input:focus { border-color: var(--hud-color, #8ab4f8); }',
    '.passpanel-buttons { display: grid; grid-template-columns: 1fr 1fr; gap: 4px;',
    '  margin: 6px 0 4px; }',
    '.passpanel-go { width: 100%; }',
    '.passpanel-status, .passpanel-note, .passpanel-head, .passpanel-now {',
    '  font-size: 10px; margin-top: 6px; }',
    '.passpanel-error { color: #ff8800; }',
    '.passpanel-zone { font-size: 9px; margin-top: 2px; color: var(--hud-dim, #a5abb3); }',
    '.passpanel-list { margin-top: 6px; max-height: 320px; overflow-y: auto;',
    '  scrollbar-width: thin; scrollbar-color: rgba(138,180,248,0.3) transparent; }',
    '.passpanel-pass { padding: 6px 0; border-top: 1px solid rgba(138,180,248,0.06);',
    '  font-size: 10px; }',
    '.passpanel-pass-head { display: flex; justify-content: space-between;',
    '  font-weight: 600; }',
    '.passpanel-line { display: flex; gap: 6px; }',
    '.passpanel-k { flex: 0 0 34px; font-size: 9px; letter-spacing: 1px;',
    '  color: var(--hud-dim, #a5abb3); }',
    '.passpanel-light { margin-top: 2px; font-size: 9px; color: var(--hud-dim, #a5abb3); }',
    '.passpanel-polar { display: block; margin: 6px auto 0; }',
    '.passpanel-radio { margin-top: 6px; font-size: 10px; }',
    '.passpanel-radio-head { font-size: 9px; letter-spacing: 1px; font-weight: 600; }',
    '.passpanel-tx { display: grid; grid-template-columns: 1fr auto; gap: 0 6px;',
    '  padding: 2px 4px; border-left: 2px solid transparent; cursor: pointer; }',
    '.passpanel-tx:hover { background: rgba(138,180,248,0.06); }',
    '.passpanel-tx-on { border-left-color: var(--hud-color, #8ab4f8);',
    '  background: rgba(138,180,248,0.08); }',
    '.passpanel-tx-off { opacity: 0.5; cursor: default; }',
    '.passpanel-tx-sub { grid-column: 1 / 3; font-size: 9px; color: var(--hud-dim, #a5abb3); }',
    '.passpanel-txlist { max-height: 150px; overflow-y: auto; margin-top: 3px;',
    '  scrollbar-width: thin; scrollbar-color: rgba(138,180,248,0.3) transparent; }',
    '.passpanel-credit { font-size: 8px; margin-top: 3px; color: var(--hud-dim, #a5abb3); }',
    '.passpanel-credit a { color: inherit; }',
    '.passpanel-doppler { display: block; margin: 4px 0 0; }',
    '.passpanel-dtable { font-size: 9px; margin-top: 3px; }',
    '.passpanel-dtable summary { cursor: pointer; color: var(--hud-dim, #a5abb3); }',
    '.passpanel-drow { display: grid; grid-template-columns: 52px 40px 1fr; }'
  ].join('\n');

  function el(tag, className, content) {
    var node = global.document.createElement(tag);
    if (className) node.className = className;
    if (content != null) node.textContent = content;
    return node;
  }

  function injectStyle() {
    var doc = global.document;
    if (doc.getElementById(STYLE_ID)) return;
    var style = el('style', '', CSS);
    style.id = STYLE_ID;
    doc.head.appendChild(style);
  }

  var SVG_NS = 'http://www.w3.org/2000/svg';

  function svgEl(tag, attrs) {
    var node = global.document.createElementNS(SVG_NS, tag);
    Object.keys(attrs || {}).forEach(function (k) { node.setAttribute(k, String(attrs[k])); });
    return node;
  }

  // A small sky chart of one pass: rings at 0, 30 and 60 degrees elevation,
  // compass letters, the track, a filled dot where it rises and an open one
  // where it sets. Null when there is nothing to draw or no SVG support.
  function polarPlot(points) {
    var doc = global.document;
    if (!doc || typeof doc.createElementNS !== 'function' || !polarPath(points)) return null;
    var r = POLAR_R;
    var pad = 11;
    var size = 2 * (r + pad);
    var svg = svgEl('svg', {
      width: size, height: size, viewBox: (-pad) + ' ' + (-pad) + ' ' + size + ' ' + size,
      'class': 'passpanel-polar', role: 'img', 'aria-label': 'Sky track of this pass'
    });
    [0, 30, 60].forEach(function (elev) {
      svg.appendChild(svgEl('circle', {
        cx: r, cy: r, r: round2(r * (90 - elev) / 90), fill: 'none',
        stroke: elev ? 'rgba(138,180,248,0.16)' : 'rgba(138,180,248,0.4)', 'stroke-width': 1
      }));
    });
    svg.appendChild(svgEl('line', { x1: r, y1: 0, x2: r, y2: 2 * r,
      stroke: 'rgba(138,180,248,0.12)', 'stroke-width': 1 }));
    svg.appendChild(svgEl('line', { x1: 0, y1: r, x2: 2 * r, y2: r,
      stroke: 'rgba(138,180,248,0.12)', 'stroke-width': 1 }));
    [['N', r, -3], ['E', 2 * r + 6, r + 3], ['S', r, 2 * r + 9], ['W', -6, r + 3]]
      .forEach(function (c) {
        var t = svgEl('text', { x: c[1], y: c[2], 'text-anchor': 'middle',
          'font-size': 8, fill: '#a87800' });
        t.textContent = c[0];
        svg.appendChild(t);
      });
    svg.appendChild(svgEl('path', { d: polarPath(points), fill: 'none',
      stroke: MARKER_COLOR, 'stroke-width': 1.6, 'stroke-linecap': 'round',
      'stroke-linejoin': 'round' }));
    var first = points[0];
    var last = points[points.length - 1];
    svg.appendChild(svgEl('circle', { cx: first.x, cy: first.y, r: 2.6, fill: MARKER_COLOR }));
    svg.appendChild(svgEl('circle', { cx: last.x, cy: last.y, r: 2.6, fill: 'none',
      stroke: MARKER_COLOR, 'stroke-width': 1.2 }));
    return svg;
  }

  // The page's standard panel: <div class="panel"><h3>..</h3><div class="panel-body">..</div></div>
  function buildShell(title) {
    var panel = el('div', 'panel');
    panel.appendChild(el('h3', '', title));
    var body = el('div', 'panel-body');
    panel.appendChild(body);
    return { panel: panel, body: body };
  }

  function labelledInput(label, name, placeholder) {
    var row = el('div', 'passpanel-row');
    var id = 'passpanel-' + name;
    var lab = el('label', '', label);
    lab.htmlFor = id;
    var input = el('input', '');
    input.id = id;
    input.name = name;
    input.type = 'text';
    input.placeholder = placeholder;
    input.setAttribute('inputmode', 'decimal');
    input.setAttribute('autocomplete', 'off');
    input.setAttribute('aria-label', name);
    row.appendChild(lab);
    row.appendChild(input);
    return { row: row, input: input };
  }

  function lineRow(key, value) {
    var line = el('div', 'passpanel-line');
    line.appendChild(el('span', 'passpanel-k', key));
    line.appendChild(el('span', '', value));
    return line;
  }

  // Shift against time for one pass: a zero line, the curve, the largest
  // shift either side and AOS / LOS at the ends. Null without SVG support.
  function dopplerPlot(track) {
    var doc = global.document;
    var w = 186;
    var h = 56;
    var d = dopplerPath(track, w, h);
    if (!doc || typeof doc.createElementNS !== 'function' || !d) return null;
    var padX = 6;
    var padTop = 10;
    var svg = svgEl('svg', {
      width: w + 2 * padX, height: h + padTop + 12,
      viewBox: (-padX) + ' ' + (-padTop) + ' ' + (w + 2 * padX) + ' ' + (h + padTop + 12),
      'class': 'passpanel-doppler', role: 'img',
      'aria-label': 'Doppler shift of the downlink across this pass'
    });
    svg.appendChild(svgEl('line', { x1: 0, y1: h / 2, x2: w, y2: h / 2,
      stroke: 'rgba(138,180,248,0.25)', 'stroke-width': 1, 'stroke-dasharray': '3 3' }));
    svg.appendChild(svgEl('path', { d: d, fill: 'none', stroke: MARKER_COLOR,
      'stroke-width': 1.6, 'stroke-linejoin': 'round' }));
    var peak = 0;
    track.forEach(function (p) { peak = Math.max(peak, Math.abs(p.shiftHz)); });
    [['+' + fixed(peak / 1e3, 1) + ' kHz', 0, -2, 'start'],
     ['-' + fixed(peak / 1e3, 1) + ' kHz', 0, h + 9, 'start'],
     ['AOS', 0, h / 2 - 3, 'start'], ['LOS', w, h / 2 - 3, 'end']].forEach(function (c) {
      var t = svgEl('text', { x: c[1], y: c[2], 'text-anchor': c[3], 'font-size': 8,
        fill: '#a87800' });
      t.textContent = c[0];
      svg.appendChild(t);
    });
    return svg;
  }

  // A step in seconds as short text: 10 -> '10', 120.5 -> '120.5'.
  function stepText(s) {
    return String(Math.round(s * 10) / 10);
  }

  // The radio part of one pass card: where to point at AOS and LOS, the
  // downlink to tune at each end, the curve, and every sample folded away
  // under a summary line that names the step the server actually used.
  function radioBlock(row, tx) {
    var box = el('div', 'passpanel-radio');
    box.appendChild(lineRow('POINT', 'AOS az ' + row.rise.azimuth + ' ' + row.rise.compass +
      ', LOS az ' + row.set.azimuth + ' ' + row.set.compass));
    if (row.rangeRateSkipped > 0) {
      box.appendChild(el('div', 'passpanel-note', row.rangeRateSkipped +
        (row.rangeRateSkipped === 1 ? ' instant' : ' instants') +
        ' SGP4 could not propagate left out; ' + (row.rangeRate.length < 2 ?
          'too few samples are left to draw a Doppler curve.' : 'the curve breaks there.')));
    }
    if (!tx || !isNum(tx.downlinkHz)) return box;
    var track = dopplerTrack(row.rangeRate, tx.downlinkHz, row.rangeRateStep);
    if (track.length < 2) return box;
    var first = track[0];
    var last = track[track.length - 1];
    box.appendChild(lineRow('TUNE', formatMHz(first.hz) + ' (' + formatShift(first.shiftHz) +
      ') to ' + formatMHz(last.hz) + ' MHz (' + formatShift(last.shiftHz) + ')'));
    var plot = dopplerPlot(track);
    if (plot) box.appendChild(plot);
    var table = el('details', 'passpanel-dtable');
    var every = isNum(row.rangeRateStep) ? 'Every ' + stepText(row.rangeRateStep) + ' s: ' : '';
    table.appendChild(el('summary', '', every + tx.description + ' ' +
      formatMHz(tx.downlinkHz) + ' MHz'));
    track.forEach(function (p) {
      if (p.gap) table.appendChild(el('div', 'passpanel-drow', 'gap'));
      var line = el('div', 'passpanel-drow');
      line.appendChild(el('span', '', localParts(p.time).time));
      line.appendChild(el('span', '', 'el ' + fixed(p.elevation, 0)));
      line.appendChild(el('span', '', formatMHz(p.hz, 5) + ' MHz'));
      table.appendChild(line);
    });
    box.appendChild(table);
    return box;
  }

  // One pass as a small block: date and duration, then rise, max and set.
  function passBlock(row, tx) {
    var block = el('div', 'passpanel-pass');
    var head = el('div', 'passpanel-pass-head');
    head.appendChild(el('span', '', row.rise.date));
    head.appendChild(el('span', '', row.duration));
    block.appendChild(head);

    function when(leg) {
      return (leg.date !== row.rise.date ? leg.date + ' ' : '') + leg.time;
    }
    function az(leg) { return when(leg) + '  az ' + leg.azimuth + ' ' + leg.compass; }
    block.appendChild(lineRow('RISE', az(row.rise)));
    block.appendChild(lineRow('MAX', when(row.peak) + '  el ' + row.peak.elevation + ' ' +
      row.peak.compass));
    block.appendChild(lineRow('SET', az(row.set)));
    if (row.light) block.appendChild(el('div', 'passpanel-light', row.light));
    if (row.partial) {
      block.appendChild(el('div', 'passpanel-light', 'Partial: cut off by the search window.'));
    }
    var plot = polarPlot(row.track || []);
    if (plot) block.appendChild(plot);
    if (tx !== undefined) block.appendChild(radioBlock(row, tx));
    return block;
  }

  function init(ctx) {
    try {
      return mountPanel(ctx || {});
    } catch (e) {
      // The pass panel is optional; a fault in it must never reach the globe.
      if (global.console && global.console.warn) {
        global.console.warn('SDAPassPanel: init failed', e);
      }
      return null;
    }
  }

  function mountPanel(ctx) {
    var mount = ctx.mount;
    if (!mount) return null;
    var api = String(ctx.api || '');
    var shell = buildShell('PASSES');
    injectStyle();

    if (ctx.isStatic) {
      shell.body.appendChild(el('div', 'passpanel-note',
        'Passes need the live server; they are not available in the static demo.'));
      mount.appendChild(shell.panel);
      return { destroy: function () { mount.textContent = ''; } };
    }

    var lat = labelledInput('LAT', 'latitude', 'deg north');
    var lon = labelledInput('LON', 'longitude', 'deg east');
    var alt = labelledInput('ALT', 'altitude', 'metres, blank = 0');
    var viewBtn = el('button', 'mode-btn', 'VIEW CENTER');
    var gpsBtn = el('button', 'mode-btn', 'MY LOCATION');
    var goBtn = el('button', 'mode-btn passpanel-go', 'PASSES FOR SELECTED');
    var buttonRow = el('div', 'passpanel-buttons');
    buttonRow.appendChild(viewBtn);
    buttonRow.appendChild(gpsBtn);
    var status = el('div', 'passpanel-status');
    var now = el('div', 'passpanel-now');
    var radio = el('div', 'passpanel-radio');
    var list = el('div', 'passpanel-list');

    [lat.row, lon.row, alt.row, buttonRow, goBtn, status, now, radio, list]
      .forEach(function (node) { shell.body.appendChild(node); });
    mount.appendChild(shell.panel);

    var marker = null;
    var markerKey = '';
    var requestToken = 0;
    // The last answer drawn, so picking another transmitter redraws the
    // Doppler curves from what is already here.
    var shown = { response: null, rows: [], txRows: [], chosen: -1, headNodes: [] };

    function say(message, isError) {
      status.className = isError ? 'passpanel-status passpanel-error' : 'passpanel-status';
      status.textContent = message || '';
    }

    function clearResults() {
      now.textContent = '';
      radio.textContent = '';
      list.textContent = '';
      shown = { response: null, rows: [], txRows: [], chosen: -1, headNodes: [] };
    }

    function readFields() {
      return { lat: lat.input.value, lon: lon.input.value, alt: alt.input.value };
    }

    // The one globe entity this panel owns. It is replaced when the observer
    // changes and removed when the fields stop describing a valid observer.
    function setMarker(observer) {
      var key = observer
        ? [observer.latitude_deg, observer.longitude_deg, observer.altitude_km].join('|')
        : '';
      if (key === markerKey) return;
      var viewer = ctx.viewer;
      try {
        if (marker && viewer && viewer.entities) viewer.entities.remove(marker);
      } catch (e) { /* the entity is gone with the viewer */ }
      marker = null;
      markerKey = '';
      if (!observer || !viewer || !viewer.entities) return;
      try {
        var C = global.Cesium;
        var amber = C.Color.fromCssColorString(MARKER_COLOR);
        marker = viewer.entities.add({
          name: 'Pass observer',
          position: C.Cartesian3.fromDegrees(
            observer.longitude_deg, observer.latitude_deg, kmToMetres(observer.altitude_km)),
          point: {
            pixelSize: 9,
            color: amber,
            outlineColor: C.Color.fromCssColorString('#000000'),
            outlineWidth: 2,
            disableDepthTestDistance: Number.POSITIVE_INFINITY
          },
          label: {
            text: 'OBSERVER',
            font: '10px monospace',
            fillColor: amber,
            pixelOffset: new C.Cartesian2(0, -16),
            disableDepthTestDistance: Number.POSITIVE_INFINITY
          },
          // The page's click handler reads properties.type for entity info.
          properties: { type: 'observer' }
        });
        markerKey = key;
      } catch (e) {
        marker = null;
      }
    }

    function syncMarkerToFields() {
      var checked = validateObserver(readFields());
      setMarker(checked.ok ? checked.observer : null);
    }

    function setFields(latText, lonText, altText) {
      lat.input.value = latText;
      lon.input.value = lonText;
      alt.input.value = altText;
      syncMarkerToFields();
    }

    // The point under the middle of the screen, or the camera's own
    // sub-point when the middle of the screen is sky.
    function viewCenter() {
      var viewer = ctx.viewer;
      var C = global.Cesium;
      if (!viewer || !viewer.camera || !C) return null;
      try {
        var canvas = viewer.scene.canvas;
        var hit = viewer.camera.pickEllipsoid(
          new C.Cartesian2(canvas.clientWidth / 2, canvas.clientHeight / 2),
          viewer.scene.globe.ellipsoid);
        if (hit) {
          var c = C.Cartographic.fromCartesian(hit);
          return { lat: radToDeg(c.latitude), lon: radToDeg(c.longitude) };
        }
      } catch (e) { /* fall through to the camera position */ }
      var p = viewer.camera.positionCartographic;
      return p ? { lat: radToDeg(p.latitude), lon: radToDeg(p.longitude) } : null;
    }

    function useViewCenter() {
      var point = viewCenter();
      if (!point || !isFinite(point.lat) || !isFinite(point.lon)) {
        say('Could not read the view center.', true);
        return;
      }
      setFields(degText(point.lat), degText(point.lon), '0');
      say('');
    }

    function useMyLocation() {
      var geo = global.navigator ? global.navigator.geolocation : null;
      if (!geo || typeof geo.getCurrentPosition !== 'function') {
        say(geolocationMessage(2), true);
        return;
      }
      say('Waiting for your location...');
      try {
        geo.getCurrentPosition(function (position) {
          var c = position && position.coords;
          if (!c || !isFinite(c.latitude) || !isFinite(c.longitude)) {
            say(geolocationMessage(2), true);
            return;
          }
          var altitude = (typeof c.altitude === 'number' && isFinite(c.altitude))
            ? Math.round(c.altitude) : 0;
          setFields(degText(c.latitude), degText(c.longitude), String(altitude));
          say('');
        }, function (err) {
          say(geolocationMessage(err ? err.code : 0), true);
        }, { enableHighAccuracy: false, timeout: 10000, maximumAge: 300000 });
      } catch (e) {
        say(geolocationMessage(2), true);
      }
    }

    // POST JSON and resolve to { ok, status, body } whatever happens; a
    // thrown fetch, a dropped connection and a non-JSON body all land here
    // as plain values so no caller needs its own catch.
    function post(path, payload) {
      var request;
      try {
        request = fetch(api + path, {
          method: 'POST',
          headers: { 'Content-Type': 'application/json' },
          body: JSON.stringify(payload)
        });
      } catch (e) {
        return Promise.resolve({ ok: false, status: 0, body: null });
      }
      return request.then(function (resp) {
        return resp.json().then(
          function (data) { return { ok: resp.ok, status: resp.status, body: data }; },
          function () { return { ok: resp.ok, status: resp.status, body: null }; });
      }, function () {
        return { ok: false, status: 0, body: null };
      });
    }

    // GET JSON and resolve to { ok, status, body }, like post().
    function getJson(path) {
      var request;
      try {
        request = fetch(api + path);
      } catch (e) {
        return Promise.resolve({ ok: false, status: 0, body: null });
      }
      return request.then(function (resp) {
        return resp.json().then(
          function (data) { return { ok: resp.ok, status: resp.status, body: data }; },
          function () { return { ok: resp.ok, status: resp.status, body: null }; });
      }, function () {
        return { ok: false, status: 0, body: null };
      });
    }

    // The summary, the zone line, then one block per pass tuned to the chosen
    // transmitter (none chosen still gives the AOS and LOS pointing line).
    function drawPasses() {
      var tx = shown.chosen >= 0 ? shown.txRows[shown.chosen] : null;
      list.textContent = '';
      shown.headNodes.forEach(function (node) { list.appendChild(node); });
      shown.rows.forEach(function (row) { list.appendChild(passBlock(row, tx)); });
    }

    function drawRadio(radioResult) {
      radio.textContent = '';
      shown.txRows = (radioResult && radioResult.ok) ? transmitterRows(radioResult.body) : [];
      shown.chosen = defaultTransmitter(shown.txRows);
      radio.appendChild(el('div', 'passpanel-radio-head', 'RADIO'));
      var txList = el('div', 'passpanel-txlist');
      var items = [];
      function paint() {
        items.forEach(function (item, i) {
          item.className = 'passpanel-tx' + (i === shown.chosen ? ' passpanel-tx-on' : '') +
            (isNum(shown.txRows[i].downlinkHz) ? '' : ' passpanel-tx-off');
        });
      }
      shown.txRows.forEach(function (tx, i) {
        var item = el('div', 'passpanel-tx');
        item.appendChild(el('span', '', tx.description));
        item.appendChild(el('span', '', tx.downlink === '--' ? '' : tx.downlink));
        item.appendChild(el('span', 'passpanel-tx-sub', [
          tx.mode !== '--' ? tx.mode : '',
          tx.baud ? tx.baud + ' Bd' : '',
          tx.uplink !== '--' ? 'up ' + tx.uplink : ''
        ].filter(Boolean).join('  ')));
        item.setAttribute('title', isNum(tx.downlinkHz)
          ? 'Tune the Doppler curves to this downlink' : 'Uplink only, no downlink to tune');
        item.addEventListener('click', guard(function () {
          if (!isNum(tx.downlinkHz) || i === shown.chosen) return;
          shown.chosen = i;
          paint();
          drawPasses();
        }));
        items.push(item);
        txList.appendChild(item);
      });
      paint();
      if (items.length) {
        radio.appendChild(el('div', 'passpanel-zone',
          'Downlink MHz; click one to tune the Doppler curves below.'));
        radio.appendChild(txList);
      }
      var note = radioNote(radioResult);
      if (note) radio.appendChild(el('div', 'passpanel-light', note));
      var credit = el('div', 'passpanel-credit');
      var body = radioResult && radioResult.body;
      var link = el('a', '', (body && typeof body.source === 'string' && body.source)
        ? body.source : RADIO_CREDIT);
      link.setAttribute('href', RADIO_CREDIT_URL);
      link.setAttribute('target', '_blank');
      link.setAttribute('rel', 'noopener');
      credit.appendChild(link);
      radio.appendChild(credit);
    }

    function render(response, name, noradId, lookResult, radioResult) {
      var rows = passRows(response);
      var summary = summaryLine(response, name, rows.length);
      var first = parseTime(response && response.passes && response.passes[0]
        ? response.passes[0].rise_time : null);

      now.textContent = '';
      var lookLine = (lookResult && lookResult.ok)
        ? lookAnglesLine(lookResult.body, noradId) : null;
      if (lookLine) {
        now.appendChild(el('span', 'passpanel-k', 'NOW'));
        now.appendChild(el('span', '', lookLine));
      }

      var headNodes = [el('div', 'passpanel-head', summary)];
      if (rows.length) {
        headNodes.push(el('div', 'passpanel-zone',
          'Times in ' + zoneLabel(undefined, first || new Date())));
      }
      shown.response = response;
      shown.rows = rows;
      shown.headNodes = headNodes;
      drawRadio(radioResult);
      drawPasses();
      return summary;
    }

    // Read the selection and the fields right now, ask the server, draw the
    // answer. A newer click makes an older answer stale, so it is dropped.
    function run() {
      requestToken += 1;
      var token = requestToken;
      clearResults();

      var noradId = selectedNoradId(ctx.satEngine);
      if (noradId === null) {
        say('Select a satellite on the globe first.', true);
        return Promise.resolve();
      }
      var checked = validateObserver(readFields());
      if (!checked.ok) {
        say(checked.error, true);
        setMarker(null);
        return Promise.resolve();
      }
      setMarker(checked.observer);

      var sat = (ctx.satEngine && ctx.satEngine.byNoradId)
        ? ctx.satEngine.byNoradId[noradId] : null;
      var name = (sat && sat.name) ? sat.name : null;

      say('Loading passes...');
      var passCall = post('/passes', buildPassRequest(noradId, checked.observer,
        { includeSamples: true, withRangeRate: true }));
      // Look angles are a bonus line: if they fail the pass list still shows.
      var lookCall = post('/lookangles', buildLookAnglesRequest(noradId, checked.observer));
      // So are the transmitters: without them each pass still says where to point.
      var radioCall = getJson('/api/radiosat/' + noradId);

      return Promise.all([passCall, lookCall, radioCall]).then(function (results) {
        if (token !== requestToken) return;
        var passResult = results[0];
        if (!passResult.ok) {
          say(describeError(passResult.status, passResult.body), true);
          return;
        }
        var shownName = name;
        var body = passResult.body;
        if (!shownName && body && body.passes && body.passes[0]) {
          shownName = body.passes[0].satellite_name;
        }
        var summary = render(body, shownName || ('NORAD ' + noradId), noradId, results[1],
          results[2]);
        say('');
        if (typeof ctx.addIntelItem === 'function') ctx.addIntelItem('PASSES: ' + summary);
      }).then(null, function () {
        if (token === requestToken) say('The pass panel hit an error.', true);
      });
    }

    function guard(fn) {
      return function () {
        try {
          return fn.apply(null, arguments);
        } catch (e) {
          say('The pass panel hit an error.', true);
          return undefined;
        }
      };
    }

    viewBtn.addEventListener('click', guard(useViewCenter));
    gpsBtn.addEventListener('click', guard(useMyLocation));
    goBtn.addEventListener('click', guard(run));

    // Typing in a field must not trigger the page's global shortcuts (1-9, A,
    // E, S and so on), so every key event stops here. Enter runs the query.
    [lat.input, lon.input, alt.input].forEach(function (input) {
      input.addEventListener('keydown', guard(function (e) {
        e.stopPropagation();
        if (e.key === 'Enter') return run();
        return undefined;
      }));
      input.addEventListener('keyup', function (e) { e.stopPropagation(); });
      input.addEventListener('keypress', function (e) { e.stopPropagation(); });
      input.addEventListener('input', guard(syncMarkerToFields));
      input.addEventListener('change', guard(syncMarkerToFields));
    });

    return {
      destroy: function () {
        requestToken += 1;
        setMarker(null);
        mount.textContent = '';
      }
    };
  }

  global.SDAPassPanel = {
    init: init,
    validateObserver: validateObserver,
    buildPassRequest: buildPassRequest,
    buildLookAnglesRequest: buildLookAnglesRequest,
    selectedNoradId: selectedNoradId,
    passRows: passRows,
    formatDuration: formatDuration,
    lookAnglesLine: lookAnglesLine,
    describeError: describeError,
    geolocationMessage: geolocationMessage,
    zoneLabel: zoneLabel,
    polarPoint: polarPoint,
    polarTrack: polarTrack,
    polarPath: polarPath,
    dopplerShiftHz: dopplerShiftHz,
    receivedHz: receivedHz,
    formatMHz: formatMHz,
    formatShift: formatShift,
    transmitterRows: transmitterRows,
    defaultTransmitter: defaultTransmitter,
    radioNote: radioNote,
    dopplerTrack: dopplerTrack,
    dopplerPath: dopplerPath
  };
})(typeof window !== 'undefined' ? window : this);
