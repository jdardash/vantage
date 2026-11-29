// Sky events for the WorldView globe (task B15): an events calendar for one place, and
// ISS (or any object's) transits of the Sun and the Moon with a centre line to drive to.
//
// Calendar: astronomy-engine (Don Cross, MIT), the copy skyview.js already loads from the
// same pinned URL, finds local solar eclipses (and names the ones seen only elsewhere),
// lunar eclipses with whether the Moon is up, Moon phases, oppositions of the outer
// planets, greatest elongations of Mercury and Venus, close pairings of two planets or of
// the Moon and a planet (topocentric, so the Moon's parallax is in), and meteor shower
// peaks with the Moon's light. Shower facts are typed from the IMO 2026 Meteor Shower
// Calendar, Table 5 "Working List of Visual Meteor Showers" (J. Rendtel, ed.); a peak is
// the moment the Sun reaches the listed J2000 solar longitude, which IMO gives to hours.
//
// Transits: GET /api/transits does the orbital work on the server (SGP4, WGS72, ECI).
// This file lists the answer, draws the centre line and the strip's width on the globe,
// and repeats the TLE epoch and the accuracy sentence the server sends.
//
// Every event opens the sky view (SDASkyView) at its moment and place.
// The pure helpers need no DOM and are exported for tests/test_globe_skyevents.py.

(function (global) {
  'use strict';

  var STYLE_ID = 'skyevents-style';
  var DEFAULT_DAYS = 60;
  var MAX_DAYS = 400;
  var TRANSIT_DAYS = 14;
  var PAIR_PLANET_DEG = 3.0;
  var PAIR_MOON_DEG = 2.0;
  var PLANETS = ['Mercury', 'Venus', 'Mars', 'Jupiter', 'Saturn'];
  var OUTER = ['Mars', 'Jupiter', 'Saturn', 'Uranus', 'Neptune'];
  var QUARTERS = ['New Moon', 'First quarter', 'Full Moon', 'Third quarter'];
  var IMO_SOURCE = 'IMO 2026 Meteor Shower Calendar, Table 5 (J. Rendtel, ed.)';
  var CREDIT = 'Events: astronomy-engine (Don Cross, MIT). Meteor showers: ' + IMO_SOURCE +
    '. Transits: SGP4 on the loaded element set.';
  // Precession of the equinox, deg per Julian century: IMO's J2000 solar longitudes are
  // moved to the equinox of date that astronomy-engine's SearchSunLongitude uses.
  var PRECESSION_DEG_PER_CENTURY = 1.39697;

  // IMO working list, showers with ZHR 5 or more or a variable rate. lon: solar longitude
  // of maximum (J2000, deg); ra, dec: radiant at maximum (deg); v: km/s.
  var METEOR_SHOWERS = [
    { code: 'QUA', name: 'Quadrantids', lon: 283.15, zhr: 80, ra: 230, dec: 49, v: 41, active: 'Dec 28 - Jan 12' },
    { code: 'ACE', name: 'alpha-Centaurids', lon: 319.4, zhr: 6, ra: 211, dec: -58, v: 58, active: 'Jan 31 - Feb 20' },
    { code: 'LYR', name: 'April Lyrids', lon: 32.32, zhr: 18, ra: 271, dec: 34, v: 49, active: 'Apr 14 - Apr 30' },
    { code: 'PPU', name: 'pi-Puppids', lon: 33.5, zhr: null, ra: 110, dec: -45, v: 18, active: 'Apr 15 - Apr 28' },
    { code: 'ETA', name: 'eta-Aquariids', lon: 45.5, zhr: 50, ra: 338, dec: -1, v: 66, active: 'Apr 19 - May 28' },
    { code: 'ARI', name: 'Daytime Arietids', lon: 76.7, zhr: 30, ra: 43, dec: 24, v: 38, active: 'May 14 - Jun 24', daytime: true },
    { code: 'JBO', name: 'June Bootids', lon: 90.3, zhr: null, ra: 221, dec: 48, v: 18, active: 'Jun 22 - Jul 02' },
    { code: 'GDR', name: 'July gamma-Draconids', lon: 125.13, zhr: 5, ra: 280, dec: 51, v: 27, active: 'Jul 25 - Jul 31' },
    { code: 'SDA', name: 'Southern delta-Aquariids', lon: 128, zhr: 25, ra: 340, dec: -16, v: 41, active: 'Jul 12 - Aug 23' },
    { code: 'CAP', name: 'alpha-Capricornids', lon: 128, zhr: 5, ra: 307, dec: -10, v: 23, active: 'Jul 03 - Aug 15' },
    { code: 'PER', name: 'Perseids', lon: 140.0, zhr: 100, ra: 48, dec: 58, v: 59, active: 'Jul 17 - Aug 24' },
    { code: 'AUR', name: 'Aurigids', lon: 158.6, zhr: 6, ra: 91, dec: 39, v: 66, active: 'Aug 28 - Sep 05' },
    { code: 'SPE', name: 'September epsilon-Perseids', lon: 166.7, zhr: 8, ra: 48, dec: 40, v: 64, active: 'Sep 05 - Sep 21' },
    { code: 'OCT', name: 'October Camelopardalids', lon: 192.58, zhr: 5, ra: 164, dec: 79, v: 47, active: 'Oct 05 - Oct 06' },
    { code: 'DRA', name: 'Draconids', lon: 195.4, zhr: 5, ra: 262, dec: 54, v: 20, active: 'Oct 06 - Oct 10' },
    { code: 'ORI', name: 'Orionids', lon: 208, zhr: 20, ra: 95, dec: 16, v: 66, active: 'Oct 02 - Nov 07' },
    { code: 'STA', name: 'Southern Taurids', lon: 223, zhr: 7, ra: 52, dec: 15, v: 27, active: 'Sep 20 - Nov 20' },
    { code: 'NTA', name: 'Northern Taurids', lon: 230, zhr: 5, ra: 58, dec: 22, v: 29, active: 'Oct 20 - Dec 10' },
    { code: 'LEO', name: 'Leonids', lon: 235.27, zhr: 15, ra: 152, dec: 22, v: 71, active: 'Nov 06 - Nov 30' },
    { code: 'AMO', name: 'alpha-Monocerotids', lon: 239.32, zhr: null, ra: 117, dec: 1, v: 65, active: 'Nov 15 - Nov 25' },
    { code: 'PHO', name: 'Phoenicids', lon: 249.5, zhr: null, ra: 8, dec: -27, v: 15, active: 'Dec 01 - Dec 05' },
    { code: 'PUP', name: 'Puppid-Velids', lon: 255, zhr: 10, ra: 123, dec: -45, v: 44, active: 'Dec 01 - Dec 15', reference: true },
    { code: 'HYD', name: 'sigma-Hydrids', lon: 257, zhr: 7, ra: 125, dec: 2, v: 58, active: 'Dec 03 - Dec 20' },
    { code: 'GEM', name: 'Geminids', lon: 262.2, zhr: 150, ra: 112, dec: 33, v: 35, active: 'Dec 04 - Dec 20' },
    { code: 'URS', name: 'Ursids', lon: 270.7, zhr: 10, ra: 217, dec: 76, v: 33, active: 'Dec 17 - Dec 26' }
  ];

  var CSS = [
    '.se-row{display:flex;gap:4px;align-items:center;flex-wrap:wrap;font-size:9px;margin:3px 0}',
    '.se-row input,.se-row select{width:58px;background:rgba(0,0,0,0.4);color:inherit;',
    'border:1px solid rgba(138,180,248,0.2);font:inherit;font-size:9px;padding:1px 3px}',
    '.se-btn{background:rgba(138,180,248,0.05);border:1px solid rgba(138,180,248,0.2);',
    'color:var(--hud-color,#8ab4f8);font:inherit;font-size:9px;letter-spacing:1px;',
    'padding:3px 6px;cursor:pointer;border-radius:2px}',
    '.se-status{font-size:9px;color:var(--hud-dim, #a5abb3);margin:4px 0;min-height:11px}',
    '.se-list{max-height:260px;overflow-y:auto;margin-top:4px}',
    '.se-ev{display:block;width:100%;text-align:left;background:rgba(138,180,248,0.04);',
    'border:1px solid rgba(138,180,248,0.12);color:inherit;font:inherit;font-size:9px;',
    'padding:3px 4px;margin-bottom:2px;cursor:pointer;border-radius:2px;line-height:1.35}',
    '.se-ev:hover{border-color:rgba(138,180,248,0.45)}',
    '.se-ev b{color:var(--hud-color,#8ab4f8);font-weight:600}',
    '.se-ev .se-when{color:var(--hud-dim, #a5abb3)}',
    '.se-ev.se-far{opacity:0.6}',
    '.se-ev.se-ind{border-style:dashed}',
    '.se-sub{font-size:9px;font-weight:600;letter-spacing:1px;margin-top:8px}',
    '.se-note{font-size:8px;color:var(--hud-dim, #a5abb3);margin-top:4px;line-height:1.4}'
  ].join('');

  // ---- pure helpers ---------------------------------------------------------

  function isNum(v) { return typeof v === 'number' && isFinite(v); }
  function pad(n) { return (n < 10 ? '0' : '') + n; }

  /** "2026-12-14 05:20 UTC". */
  function utcText(ms) {
    var d = new Date(ms);
    return d.getUTCFullYear() + '-' + pad(d.getUTCMonth() + 1) + '-' + pad(d.getUTCDate()) +
      ' ' + pad(d.getUTCHours()) + ':' + pad(d.getUTCMinutes()) + ' UTC';
  }

  function compass(az) {
    var pts = ['N', 'NNE', 'NE', 'ENE', 'E', 'ESE', 'SE', 'SSE', 'S', 'SSW', 'SW', 'WSW', 'W',
      'WNW', 'NW', 'NNW'];
    return pts[Math.round((((az % 360) + 360) % 360) / 22.5) % 16];
  }

  /** IMO's J2000 solar longitude moved to the equinox of date at time ms. */
  function lonOfDate(lonJ2000, ms) {
    var centuries = (ms - Date.UTC(2000, 0, 1, 12)) / (36525 * 86400000);
    return (((lonJ2000 + PRECESSION_DEG_PER_CENTURY * centuries) % 360) + 360) % 360;
  }

  /** Highest the radiant climbs at latitude lat (deg), or a negative number if never up. */
  function radiantCulmination(lat, dec) { return 90 - Math.abs(lat - dec); }

  function astro() {
    var A = global.Astronomy;
    if (!A || typeof A.SearchMoonQuarter !== 'function') {
      throw new Error('astronomy-engine is not loaded');
    }
    return A;
  }

  function altitudeOf(A, body, ms, obs) {
    var when = new Date(ms);
    var eq = A.Equator(body, when, obs, true, true);
    return A.Horizon(when, obs, eq.ra, eq.dec, 'normal').altitude;
  }

  function pct(f) { return Math.round(f * 100) + '%'; }

  function solarEclipses(A, obs, fromMs, toMs) {
    var out = [];
    var seen = [];
    var e = A.SearchLocalSolarEclipse(new Date(fromMs), obs);
    for (var guard = 0; guard < 40 && e.peak.time.date.getTime() < toMs; guard++) {
      var t = e.peak.time.date.getTime();
      seen.push(t);
      var kind = e.kind.charAt(0).toUpperCase() + e.kind.slice(1);
      var detail = kind + ' solar eclipse seen from here: ' + pct(e.obscuration) +
        ' of the Sun covered at ' + utcText(t) + ', Sun ' + Math.round(e.peak.altitude) +
        ' deg up. Partial from ' + utcText(e.partial_begin.time.date.getTime()) + ' to ' +
        utcText(e.partial_end.time.date.getTime()) + '.';
      if (e.total_begin && e.total_end) {
        detail += ' ' + (e.kind === 'annular' ? 'Ring' : 'Totality') + ' lasts ' +
          Math.round((e.total_end.time.date - e.total_begin.time.date) / 1000) + ' s.';
      }
      out.push({ kind: 'solar-eclipse', t: t, title: kind + ' solar eclipse', detail: detail,
        visible: true, body: 'Sun' });
      e = A.NextLocalSolarEclipse(e.peak.time, obs);
    }
    var g = A.SearchGlobalSolarEclipse(new Date(fromMs));
    for (guard = 0; guard < 40 && g.peak.date.getTime() < toMs; guard++) {
      var gt = g.peak.date.getTime();
      var local = seen.some(function (s) { return Math.abs(s - gt) < 86400000; });
      if (!local) {
        var where = isNum(g.latitude) ? ' Greatest at ' + g.latitude.toFixed(1) + ', ' +
          g.longitude.toFixed(1) + '.' : '';
        out.push({ kind: 'solar-eclipse', t: gt, visible: false, body: 'Sun',
          title: g.kind.charAt(0).toUpperCase() + g.kind.slice(1) + ' solar eclipse (elsewhere)',
          detail: 'Not seen from here.' + where });
      }
      g = A.NextGlobalSolarEclipse(g.peak);
    }
    return out;
  }

  function lunarEclipses(A, obs, fromMs, toMs) {
    var out = [];
    var e = A.SearchLunarEclipse(new Date(fromMs));
    for (var guard = 0; guard < 40 && e.peak.date.getTime() < toMs; guard++) {
      var t = e.peak.date.getTime();
      var alt = altitudeOf(A, 'Moon', t, obs);
      var kind = e.kind.charAt(0).toUpperCase() + e.kind.slice(1);
      var detail = kind + ' lunar eclipse, greatest at ' + utcText(t) + '. ' +
        (alt > 0 ? 'The Moon is ' + Math.round(alt) + ' deg up here.' :
          'The Moon is below the horizon here at mid-eclipse.');
      if (e.sd_total > 0) detail += ' Totality lasts ' + Math.round(2 * e.sd_total) + ' min.';
      else if (e.sd_partial > 0) detail += ' The partial phase lasts ' + Math.round(2 * e.sd_partial) + ' min.';
      out.push({ kind: 'lunar-eclipse', t: t, title: kind + ' lunar eclipse', detail: detail,
        visible: alt > 0, body: 'Moon' });
      e = A.NextLunarEclipse(e.peak);
    }
    return out;
  }

  function moonPhases(A, fromMs, toMs) {
    var out = [];
    var q = A.SearchMoonQuarter(new Date(fromMs));
    for (var guard = 0; guard < 200 && q.time.date.getTime() < toMs; guard++) {
      out.push({ kind: 'moon-phase', t: q.time.date.getTime(), title: QUARTERS[q.quarter],
        detail: QUARTERS[q.quarter] + ' at ' + utcText(q.time.date.getTime()) + '.',
        visible: true, body: 'Moon' });
      q = A.NextMoonQuarter(q);
    }
    return out;
  }

  function oppositions(A, obs, fromMs, toMs) {
    var out = [];
    OUTER.forEach(function (body) {
      var t = fromMs;
      for (var guard = 0; guard < 5; guard++) {
        var r = A.SearchRelativeLongitude(body, 0, new Date(t));
        var ms = r.date.getTime();
        if (ms >= toMs) break;
        out.push({ kind: 'opposition', t: ms, title: body + ' at opposition', body: body,
          visible: true, detail: body + ' opposite the Sun at ' + utcText(ms) +
            ': up all night and at its closest and brightest.' });
        t = ms + 86400000;
      }
    });
    return out;
  }

  function elongations(A, fromMs, toMs) {
    var out = [];
    ['Mercury', 'Venus'].forEach(function (body) {
      var t = fromMs;
      for (var guard = 0; guard < 10; guard++) {
        var e = A.SearchMaxElongation(body, new Date(t));
        var ms = e.time.date.getTime();
        if (ms >= toMs) break;
        out.push({ kind: 'elongation', t: ms, body: body, visible: true,
          title: body + ' at greatest ' + e.visibility + ' elongation',
          detail: body + ' ' + e.elongation.toFixed(1) + ' deg from the Sun in the ' +
            e.visibility + ' sky at ' + utcText(ms) + '.' });
        t = ms + 86400000;
      }
    });
    return out;
  }

  function separationDeg(A, a, b, ms, obs) {
    var when = new Date(ms);
    var va = A.Equator(a, when, obs, true, true).vec;
    var vb = A.Equator(b, when, obs, true, true).vec;
    return A.AngleBetween(va, vb);
  }

  /** Unit vectors of one body every step ms over [fromMs - step, toMs + 2 step]. */
  function bodyTrack(A, body, obs, fromMs, toMs, step) {
    var t0 = fromMs - step;
    var vecs = [];
    for (var t = t0; t <= toMs + 2 * step; t += step) {
      var v = A.Equator(body, new Date(t), obs, true, true).vec;
      var m = Math.sqrt(v.x * v.x + v.y * v.y + v.z * v.z);
      vecs.push([v.x / m, v.y / m, v.z / m]);
    }
    return { t0: t0, step: step, vecs: vecs };
  }

  /** Linear between nodes; a planet's path bends far less than 0.01 deg in a day. */
  function trackAt(track, ms) {
    var f = (ms - track.t0) / track.step;
    var i = Math.max(0, Math.min(track.vecs.length - 2, Math.floor(f)));
    var u = f - i;
    var a = track.vecs[i];
    var b = track.vecs[i + 1];
    return [a[0] + u * (b[0] - a[0]), a[1] + u * (b[1] - a[1]), a[2] + u * (b[2] - a[2])];
  }

  function angleDeg(a, b) {
    var cx = a[1] * b[2] - a[2] * b[1];
    var cy = a[2] * b[0] - a[0] * b[2];
    var cz = a[0] * b[1] - a[1] * b[0];
    var dot = a[0] * b[0] + a[1] * b[1] + a[2] * b[2];
    return Math.atan2(Math.sqrt(cx * cx + cy * cy + cz * cz), dot) * 180 / Math.PI;
  }

  /**
   * Close pairings seen from here: two planets within PAIR_PLANET_DEG, the Moon and a planet
   * within PAIR_MOON_DEG. Planets are sampled daily, the Moon every 3 h (it moves half a
   * degree an hour); each minimum is refined to a minute on the library directly.
   */
  function pairings(A, obs, fromMs, toMs) {
    var DAY = 86400000;
    var MOON_STEP = 3 * 3600000;
    var tracks = { Moon: bodyTrack(A, 'Moon', obs, fromMs, toMs, MOON_STEP) };
    PLANETS.concat(['Sun']).forEach(function (b) {
      tracks[b] = bodyTrack(A, b, obs, fromMs, toMs, DAY);
    });
    var pairs = [];
    for (var i = 0; i < PLANETS.length; i++) {
      pairs.push(['Moon', PLANETS[i], MOON_STEP, PAIR_MOON_DEG]);
      for (var j = i + 1; j < PLANETS.length; j++) {
        pairs.push([PLANETS[i], PLANETS[j], DAY, PAIR_PLANET_DEG]);
      }
    }
    var out = [];
    pairs.forEach(function (p) {
      var step = p[2];
      var g = function (ms) { return angleDeg(trackAt(tracks[p[0]], ms), trackAt(tracks[p[1]], ms)); };
      var f = function (ms) { return separationDeg(A, p[0], p[1], ms, obs); };
      var prev2 = g(fromMs - step);
      var prev = g(fromMs);
      for (var t = fromMs + step; t <= toMs + step; t += step) {
        var cur = g(t);
        if (prev <= prev2 && prev <= cur && prev < p[3] + 0.5) {
          var lo = t - 2 * step;
          var hi = t;
          for (var k = 0; k < 40 && hi - lo > 60000; k++) {
            var m1 = lo + (hi - lo) / 3;
            var m2 = hi - (hi - lo) / 3;
            if (f(m1) < f(m2)) hi = m2; else lo = m1;
          }
          var best = (lo + hi) / 2;
          var sep = f(best);
          if (sep < p[3] && best >= fromMs && best < toMs) {
            var sunA = angleDeg(trackAt(tracks.Sun, best), trackAt(tracks[p[1]], best));
            out.push({ kind: 'conjunction', t: best, body: p[1], visible: sunA > 15,
              title: p[0] + ' and ' + p[1] + ' ' + sep.toFixed(1) + ' deg apart',
              detail: p[0] + ' and ' + p[1] + ' closest at ' + utcText(best) + ', ' +
                sep.toFixed(2) + ' deg apart as seen from here, ' + Math.round(sunA) +
                ' deg from the Sun' + (sunA > 15 ? '.' : ', too close to the Sun to see.') });
          }
        }
        prev2 = prev;
        prev = cur;
      }
    });
    return out;
  }

  function meteorPeaks(A, lat, fromMs, toMs) {
    var out = [];
    METEOR_SHOWERS.forEach(function (s) {
      var target = lonOfDate(s.lon, fromMs);
      var limit = Math.max(1, (toMs - fromMs) / 86400000);
      var hit = A.SearchSunLongitude(target, new Date(fromMs), Math.min(limit, 366));
      if (!hit) return;
      var t = hit.date.getTime();
      if (t >= toMs) return;
      var lit = A.Illumination('Moon', new Date(t)).phase_fraction;
      var top = radiantCulmination(lat, s.dec);
      var rate = s.zhr == null ? 'a variable rate' : 'ZHR ' + s.zhr;
      var radiant = top > 0 ? 'The radiant (RA ' + s.ra + ', Dec ' + (s.dec >= 0 ? '+' : '') +
        s.dec + ') climbs to ' + Math.round(top) + ' deg here.' :
        'The radiant never rises here.';
      var moon = 'Moon ' + pct(lit) + ' lit' + (lit < 0.3 ? ', a dark sky.' :
        lit > 0.7 ? ', which hides the fainter meteors.' : '.');
      out.push({ kind: 'meteor', t: t, body: s.code, visible: top > 0 && !s.daytime,
        title: s.name + ' peak (' + s.code + ')',
        detail: s.name + ' peak near ' + utcText(t) + (s.reference ? ' (a reference date, ' +
          'not a sharp maximum)' : '') + ', ' + rate + ', ' + s.v + ' km/s, active ' + s.active +
          '. ' + (s.daytime ? 'A daytime shower: radio and radar only. ' : '') + radiant + ' ' +
          moon + ' IMO gives the peak to within hours.', moon_lit: lit, zhr: s.zhr,
        ra: s.ra, dec: s.dec });
    });
    return out;
  }

  /**
   * Every event at (lat, lon) from fromMs for days: [{kind, t, title, detail, visible, body}],
   * sorted by time. kind is solar-eclipse, lunar-eclipse, moon-phase, opposition,
   * elongation, conjunction or meteor. Needs astronomy-engine loaded.
   */
  function list(lat, lon, fromMs, days) {
    if (!isNum(lat) || !isNum(lon) || lat < -90 || lat > 90) throw new Error('bad position');
    var A = astro();
    var span = Math.max(1, Math.min(isNum(days) ? days : DEFAULT_DAYS, MAX_DAYS));
    var from = isNum(fromMs) ? fromMs : Date.now();
    var to = from + span * 86400000;
    var obs = new A.Observer(lat, lon, 0);
    var out = [].concat(
      solarEclipses(A, obs, from, to), lunarEclipses(A, obs, from, to),
      moonPhases(A, from, to), oppositions(A, obs, from, to), elongations(A, from, to),
      pairings(A, obs, from, to), meteorPeaks(A, lat, from, to));
    out.sort(function (a, b) { return a.t - b.t; });
    return out;
  }

  /** Transit, Near miss, or Indicative transit / near miss (element set over 14 days away). */
  function kindName(ev) {
    var crosses = (ev.geometric_kind || ev.kind) === 'transit';
    if (ev.kind === 'indicative') return 'Indicative ' + (crosses ? 'transit' : 'near miss');
    return crosses ? 'Transit' : 'Near miss';
  }

  /** One line for a transit from /api/transits. */
  function transitLine(ev) {
    var body = ev.body === 'moon' ? 'Moon' : 'Sun';
    var head = (ev.geometric_kind || ev.kind) === 'transit'
      ? body + ' transit, ' + ev.duration_s.toFixed(2) + ' s'
      : 'Near miss, ' + ev.sep_deg.toFixed(2) + ' deg from the ' + body + "'s centre";
    if (ev.kind === 'indicative') {
      head = 'Indicative only, the element set is ' + Math.abs(ev.tle_age_days).toFixed(0) +
        ' days from this, so it may not happen here. ' + head;
    }
    var line = '';
    if (isNum(ev.centreline_km)) {
      line = ev.centreline_km < 0.05 ? 'You are on the centre line'
        : 'Centre line ' + ev.centreline_km.toFixed(1) + ' km ' + ev.centreline_compass;
      if (isNum(ev.path_width_km)) line += ', path ' + ev.path_width_km.toFixed(1) + ' km wide';
    } else {
      line = 'The centre line passes more than 50 km away';
    }
    return head + '. ' + line + '.';
  }

  /** Rows for the info card of a drawn centre line. */
  function transitRows(ev, answer) {
    var rows = [
      ['Time', ev.t.replace('T', ' ').replace('+00:00', ' UTC')],
      ['Object', answer.name + ' (' + answer.norad_id + ')'],
      ['Body', ev.body === 'moon' ? 'Moon' : 'Sun'],
      ['Kind', kindName(ev)],
      ['Separation', ev.sep_deg.toFixed(4) + ' deg (disc radius ' + ev.body_radius_deg.toFixed(3) + ' deg)'],
      ['Duration', ev.duration_s.toFixed(2) + ' s'],
      ['Seen at', 'az ' + ev.sat_az_deg.toFixed(1) + ', el ' + ev.sat_el_deg.toFixed(1) + ' deg, ' +
        Math.round(ev.range_km) + ' km away']
    ];
    if (isNum(ev.path_width_km)) rows.push(['Path width', ev.path_width_km.toFixed(2) + ' km']);
    if (isNum(ev.centreline_km)) {
      rows.push(['From you', ev.centreline_km.toFixed(2) + ' km ' + (ev.centreline_compass || '')]);
    }
    rows.push(['TLE epoch', answer.tle_epoch + ' (' + ev.tle_age_days + ' d from the event)']);
    if (ev.kind === 'indicative') {
      rows.push(['Warning', 'Indicative only: the element set is over 14 days from the event, ' +
        'so the time and the line can be off by many path widths. Search again with a fresh one.']);
    } else if (ev.stale) {
      rows.push(['Warning', 'Element set over 3 days from the event; check again nearer the time.']);
    }
    rows.push(['Accuracy', answer.accuracy]);
    return rows;
  }

  // ---- panel ------------------------------------------------------------------

  function el(tag, cls, text) {
    var e = global.document.createElement(tag);
    if (cls) e.className = cls;
    if (text != null) e.textContent = text;
    return e;
  }

  function button(label, title) {
    var b = el('button', 'se-btn', label);
    b.type = 'button';
    if (title) b.title = title;
    return b;
  }

  function field(row, label, value, width) {
    row.appendChild(el('span', null, label));
    var i = el('input');
    i.value = value;
    if (width) i.style.width = width;
    row.appendChild(i);
    return i;
  }

  var astroLoading = null;

  function loadAstronomy() {
    if (global.Astronomy) return Promise.resolve(global.Astronomy);
    if (astroLoading) return astroLoading;
    var sky = global.SDASkyView;
    if (!sky || !sky.ASTRO_SRC || !global.document || !global.document.head) {
      return Promise.reject(new Error('astronomy-engine is not available'));
    }
    astroLoading = new Promise(function (resolve, reject) {
      var s = global.document.createElement('script');
      s.src = sky.ASTRO_SRC;
      s.integrity = sky.ASTRO_SRI;
      s.crossOrigin = 'anonymous';
      s.onload = function () {
        if (global.Astronomy) resolve(global.Astronomy); else reject(new Error('no Astronomy'));
      };
      s.onerror = function () { astroLoading = null; reject(new Error('astronomy-engine did not load')); };
      global.document.head.appendChild(s);
    });
    return astroLoading;
  }

  var ctx = null;
  var ui = {};
  var drawn = [];

  function say(node, text) { node.textContent = text || ''; }

  function position() {
    var lat = parseFloat(ui.lat.value);
    var lon = parseFloat(ui.lon.value);
    if (!isNum(lat) || !isNum(lon) || lat < -90 || lat > 90 || lon < -180 || lon > 180) return null;
    return { lat: lat, lon: lon };
  }

  function viewCentre() {
    var C = global.Cesium;
    var v = ctx.viewer;
    try {
      var pt = v.camera.pickEllipsoid(new C.Cartesian2(v.canvas.clientWidth / 2,
        v.canvas.clientHeight / 2), v.scene.globe.ellipsoid);
      if (pt) {
        var c = C.Cartographic.fromCartesian(pt);
        return { lat: c.latitude * 180 / Math.PI, lon: c.longitude * 180 / Math.PI };
      }
    } catch (e) { /* fall back to the camera */ }
    var p = v.camera.positionCartographic;
    return p ? { lat: p.latitude * 180 / Math.PI, lon: p.longitude * 180 / Math.PI } : null;
  }

  function setPosition(p) {
    if (!p) return;
    ui.lat.value = p.lat.toFixed(4);
    ui.lon.value = p.lon.toFixed(4);
  }

  function nowMs() {
    try { return ctx.simNow ? ctx.simNow().getTime() : Date.now(); } catch (e) { return Date.now(); }
  }

  /** Azimuth and altitude (deg) of the event's body, or its meteor radiant, at ms from p. */
  function aimFor(ev, p) {
    var A = global.Astronomy;
    if (!A || !ev) return null;
    try {
      var obs = new A.Observer(p.lat, p.lon, 0);
      var when = new Date(ev.t);
      var hor;
      if (isNum(ev.ra) && isNum(ev.dec)) {
        hor = A.Horizon(when, obs, ev.ra / 15, ev.dec, 'normal');
      } else if (ev.body) {
        var eq = A.Equator(ev.body, when, obs, true, true);
        hor = A.Horizon(when, obs, eq.ra, eq.dec, 'normal');
      }
      return hor ? { az: hor.azimuth, el: hor.altitude } : null;
    } catch (e) {
      return null;
    }
  }

  /** Set the globe clock to ms and stand in the sky view at p, facing aim when given. */
  function openSky(ms, p, name, aim) {
    var C = global.Cesium;
    try {
      // The page's own setter leaves live mode, which would pin the clock back to now.
      if (typeof ctx.setSimTime === 'function') ctx.setSimTime(new Date(ms));
      else ctx.viewer.clock.currentTime = C.JulianDate.fromDate(new Date(ms));
    } catch (e) { /* the clock is optional */ }
    var sky = global.SDASkyView;
    if (!sky || typeof sky.enter !== 'function') {
      say(ui.status, 'The sky view is not loaded; the clock is set to ' + utcText(ms) + '.');
      return Promise.resolve(false);
    }
    var o = { lat: p.lat, lon: p.lon, name: name };
    if (aim && isNum(aim.az) && isNum(aim.el)) { o.az = aim.az; o.el = Math.max(aim.el, 5); }
    return sky.enter(o);
  }

  function renderEvents(events, p) {
    ui.list.replaceChildren();
    events.forEach(function (ev) {
      var b = el('button', 'se-ev' + (ev.visible ? '' : ' se-far'));
      b.type = 'button';
      b.appendChild(el('b', null, ev.title));
      b.appendChild(el('span', 'se-when', ' ' + utcText(ev.t)));
      b.appendChild(el('div', null, ev.detail));
      b.title = 'Open the sky view here at ' + utcText(ev.t);
      b.addEventListener('click', function () { openSky(ev.t, p, ev.title, aimFor(ev, p)); });
      ui.list.appendChild(b);
    });
  }

  function runList() {
    var p = position();
    if (!p) { say(ui.status, 'Give a latitude (-90 to 90) and a longitude (-180 to 180).'); return Promise.resolve([]); }
    var days = parseFloat(ui.days.value);
    if (!isNum(days) || days < 1 || days > MAX_DAYS) {
      say(ui.status, 'Days must be between 1 and ' + MAX_DAYS + '.');
      return Promise.resolve([]);
    }
    say(ui.status, 'Working out the sky...');
    return loadAstronomy().then(function () {
      var events = list(p.lat, p.lon, nowMs(), days);
      renderEvents(events, p);
      say(ui.status, events.length + ' events in ' + days + ' days from ' + utcText(nowMs()) +
        '. Click one to see the sky then.');
      return events;
    }).catch(function (e) {
      say(ui.status, 'The events calendar needs astronomy-engine, which did not load (' +
        e.message + '). It comes from cdn.jsdelivr.net.');
      return [];
    });
  }

  function clearDrawn() {
    drawn.forEach(function (e) { try { ctx.viewer.entities.remove(e); } catch (x) { /* gone */ } });
    drawn = [];
  }

  function drawTransit(ev, answer, p) {
    var C = global.Cesium;
    clearDrawn();
    var rows = transitRows(ev, answer);
    var type = kindName(ev) + ' centre line';
    var colour = ev.kind === 'indicative' ? '#9aa4b2' : '#ffd24a';
    var flat = [];
    (ev.centreline || []).forEach(function (q) { flat.push(q[1], q[0]); });
    var props = { type: type, name: answer.name + ' ' + type.toLowerCase(), detail_rows: rows };
    if (flat.length >= 4) {
      if (isNum(ev.path_width_km) && ev.path_width_km > 0 && C.CorridorGraphics !== undefined) {
        drawn.push(ctx.viewer.entities.add({
          name: answer.name + ' transit path',
          corridor: { positions: C.Cartesian3.fromDegreesArray(flat), width: ev.path_width_km * 1000,
            material: C.Color.fromCssColorString(colour).withAlpha(0.22) },
          properties: props }));
      }
      drawn.push(ctx.viewer.entities.add({
        name: answer.name + ' centre line',
        polyline: { positions: C.Cartesian3.fromDegreesArray(flat), width: 3, clampToGround: true,
          material: C.Color.fromCssColorString(colour) },
        properties: props }));
    }
    drawn.push(ctx.viewer.entities.add({
      name: 'Transit observer',
      position: C.Cartesian3.fromDegrees(p.lon, p.lat, 0),
      point: { pixelSize: 8, color: C.Color.fromCssColorString('#ffffff'),
        outlineColor: C.Color.fromCssColorString('#ffd24a'), outlineWidth: 2 },
      properties: { type: 'Transit observer', detail_rows: rows }
    }));
    try {
      ctx.viewer.camera.flyTo({ destination: C.Cartesian3.fromDegrees(p.lon, p.lat, 90000), duration: 1.2 });
    } catch (e) { /* stay */ }
    if (ctx.showInfoCard) {
      try { ctx.showInfoCard({ name: answer.name + ' ' + type.toLowerCase(), type: type, rows: rows }); } catch (e) { /* optional */ }
    }
  }

  function renderTransits(answer, p) {
    ui.tlist.replaceChildren();
    var evs = answer.transits || [];
    evs.forEach(function (ev) {
      var b = el('button', 'se-ev' + (ev.kind === 'transit' ? '' : ' se-far') +
        (ev.kind === 'indicative' ? ' se-ind' : ''));
      b.type = 'button';
      b.appendChild(el('b', null, ev.t.replace('T', ' ').replace('+00:00', ' UTC') +
        (ev.kind === 'indicative' ? '  INDICATIVE' : '')));
      b.appendChild(el('div', null, transitLine(ev) +
        (ev.stale && ev.kind !== 'indicative' ? ' Element set is over 3 days old for this.' : '')));
      b.title = 'Draw the centre line on the globe';
      b.addEventListener('click', function () { drawTransit(ev, answer, p); });
      var sky = button('SKY', 'Open the sky view at this moment');
      sky.addEventListener('click', function (e) {
        if (e && e.stopPropagation) e.stopPropagation();
        openSky(Date.parse(ev.t), p, answer.name + ' transit',
          { az: ev.body_az_deg, el: ev.body_el_deg });
      });
      b.appendChild(sky);
      ui.tlist.appendChild(b);
    });
    say(ui.tnote, (answer.warning ? answer.warning + ' ' : '') + 'TLE epoch ' + answer.tle_epoch +
      '. ' + answer.accuracy);
  }

  function runTransits() {
    if (ctx.isStatic) {
      say(ui.tstatus, 'Transit search needs the server: this static build has no SGP4 service.');
      return Promise.resolve(null);
    }
    var p = position();
    if (!p) { say(ui.tstatus, 'Give a latitude and a longitude first.'); return Promise.resolve(null); }
    var norad = parseInt(ui.norad.value, 10);
    var days = parseFloat(ui.tdays.value);
    if (!(norad > 0)) { say(ui.tstatus, 'Give a catalog number (the ISS is 25544).'); return Promise.resolve(null); }
    if (!isNum(days) || days <= 0 || days > 30) { say(ui.tstatus, 'Days must be between 1 and 30.'); return Promise.resolve(null); }
    var body = ui.body.value === 'moon' ? 'moon' : 'sun';
    var url = (ctx.api || '') + '/api/transits?norad=' + norad + '&lat=' + p.lat + '&lon=' + p.lon +
      '&days=' + days + '&body=' + body + '&start=' + encodeURIComponent(new Date(nowMs()).toISOString());
    say(ui.tstatus, 'Searching ' + days + ' days...');
    return global.fetch(url).then(function (r) {
      return r.json().then(function (j) { return { ok: r.ok, body: j }; },
        function () { return { ok: false, body: {} }; });
    }).then(function (res) {
      if (!res.ok) {
        var d = res.body && res.body.detail;
        say(ui.tstatus, typeof d === 'string' ? d : 'The transit search failed; try again.');
        return null;
      }
      var a = res.body;
      if (!a || !Array.isArray(a.transits)) {
        say(ui.tstatus, 'The transit search sent an answer this panel cannot read.');
        return null;
      }
      var count = function (k) { return a.transits.filter(function (e) { return e.kind === k; }).length; };
      var n = count('transit'), near = count('near_miss'), ind = count('indicative');
      say(ui.tstatus, a.name + ': ' + n + ' ' + (body === 'moon' ? 'Moon' : 'Sun') + ' transit' +
        (n === 1 ? '' : 's') + ' and ' + near + ' near miss' + (near === 1 ? '' : 'es') +
        ' (under ' + a.near_miss_deg + ' deg) within ' + days + ' days.' +
        (ind ? ' ' + ind + ' more ' + (ind === 1 ? 'is' : 'are') +
          ' indicative only: the element set is over 14 days from ' + (ind === 1 ? 'it' : 'them') + '.' : '') +
        (n + near + ind === 0 ? ' Try the other body, more days, or a place on a centre line.' : ''));
      renderTransits(a, p);
      return a;
    }).catch(function () {
      say(ui.tstatus, 'The server did not answer the transit search.');
      return null;
    });
  }

  function init(c) {
    ctx = c;
    var doc = global.document;
    if (doc && !doc.getElementById(STYLE_ID)) {
      var st = el('style');
      st.id = STYLE_ID;
      st.textContent = CSS;
      (doc.head || doc.body).appendChild(st);
    }
    var root = el('div', 'panel');
    root.appendChild(el('h3', null, 'Sky Events'));
    var body = el('div', 'panel-body');
    root.appendChild(body);

    var r1 = el('div', 'se-row');
    ui.lat = field(r1, 'Lat', '', '58px');
    ui.lon = field(r1, 'Lon', '', '62px');
    body.appendChild(r1);
    var r2 = el('div', 'se-row');
    var here = button('VIEW CENTRE', 'Use the middle of the view');
    here.addEventListener('click', function () { setPosition(viewCentre()); });
    r2.appendChild(here);
    var me = button('MY LOCATION', 'Use where this browser is (never sent anywhere)');
    me.addEventListener('click', function () {
      var geo = global.navigator && global.navigator.geolocation;
      if (!geo) { say(ui.status, 'This browser does not share a location.'); return; }
      geo.getCurrentPosition(function (pos) {
        setPosition({ lat: pos.coords.latitude, lon: pos.coords.longitude });
      }, function () { say(ui.status, 'The browser did not give a location.'); });
    });
    r2.appendChild(me);
    body.appendChild(r2);

    var r3 = el('div', 'se-row');
    ui.days = field(r3, 'Days', String(DEFAULT_DAYS), '40px');
    ui.listBtn = button('LIST EVENTS', 'Eclipses, Moon phases, planets and meteor showers');
    ui.listBtn.addEventListener('click', function () {
      if (!position()) setPosition(viewCentre());
      runList();
    });
    r3.appendChild(ui.listBtn);
    body.appendChild(r3);
    ui.status = el('div', 'se-status');
    body.appendChild(ui.status);
    ui.list = el('div', 'se-list');
    body.appendChild(ui.list);

    body.appendChild(el('div', 'se-sub', 'TRANSITS OF THE SUN AND MOON'));
    var r4 = el('div', 'se-row');
    ui.norad = field(r4, 'Object', '25544', '52px');
    ui.body = el('select');
    [['sun', 'Sun'], ['moon', 'Moon']].forEach(function (o) {
      var opt = el('option', null, o[1]);
      opt.value = o[0];
      ui.body.appendChild(opt);
    });
    ui.body.value = 'sun';
    r4.appendChild(ui.body);
    ui.tdays = field(r4, 'Days', String(TRANSIT_DAYS), '32px');
    ui.findBtn = button('FIND', 'Search for transits and near misses over this place');
    ui.findBtn.addEventListener('click', function () {
      if (!position()) setPosition(viewCentre());
      runTransits();
    });
    r4.appendChild(ui.findBtn);
    body.appendChild(r4);
    ui.tstatus = el('div', 'se-status', ctx.isStatic
      ? 'Transit search needs the server: this static build has no SGP4 service.' : '');
    body.appendChild(ui.tstatus);
    ui.tlist = el('div', 'se-list');
    body.appendChild(ui.tlist);
    ui.tnote = el('div', 'se-note');
    body.appendChild(ui.tnote);
    body.appendChild(el('div', 'se-note', CREDIT));
    c.mount.appendChild(root);
    ui.root = root;
  }

  global.SDASkyEvents = {
    init: init,
    list: list,
    runList: function () { return runList(); },
    runTransits: function () { return runTransits(); },
    setPosition: function (p) { setPosition(p); },
    openSky: function (ms, p, name, aim) { return openSky(ms, p, name, aim); },
    aimFor: aimFor,
    drawTransit: function (ev, answer, p) { drawTransit(ev, answer, p); },
    drawn: function () { return drawn.slice(); },
    METEOR_SHOWERS: METEOR_SHOWERS,
    IMO_SOURCE: IMO_SOURCE,
    CREDIT: CREDIT,
    lonOfDate: lonOfDate,
    radiantCulmination: radiantCulmination,
    transitLine: transitLine,
    kindName: kindName,
    transitRows: transitRows,
    utcText: utcText,
    compass: compass
  };
})(typeof window !== 'undefined' ? window : this);
