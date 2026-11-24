/* Sky view: stand anywhere on the globe and look up.
 *
 * Parks the Cesium camera two metres above a ground point and aims it at the
 * sky. Drawn on top of Cesium's own star backdrop: the 2,851 stars brighter
 * than magnitude 5.5 (coloured by B-V, faded by the Sun's altitude the way the
 * real sky fades), 156 named stars, constellation figures and names, the Sun,
 * the Moon with its phase, the seven other planets, an altitude-azimuth grid
 * with compass points, and the names of satellites above the horizon, which
 * the globe already draws where they are. A reticle names whatever sits under
 * the centre of the view.
 *
 * Positions: astronomy-engine (Don Cross, MIT) gives topocentric J2000
 * directions for the Sun, Moon and planets and the J2000-to-horizon rotation
 * for the observer and time (precession, nutation and sidereal time included).
 * Star and constellation data come from d3-celestial (Olaf Frohn, BSD-3) via
 * scripts/build_sky_data.py into static/data/sky.json. Every sky object sits
 * in one collection whose model matrix is that rotation, so the whole sky
 * turns with the simulation clock by updating one matrix, not 3,000 points.
 *
 * Camera handling follows satvis (Florian Mauracher, MIT,
 * src/modules/SkyView.ts and skyGeometry.ts at d7fe933): the basis is set
 * directly rather than through heading/pitch/roll, which goes wrong within a
 * few degrees of the zenith, and both enableInputs and
 * enableCollisionDetection come off while the module owns the camera.
 *
 * Deeper sky (B16): zoomed in under 30 deg, the stars between magnitude 5.5
 * and 8 load from static/data/sky8.json (d3-celestial stars.8.json, BSD-3) and
 * the limit rises 2.5 magnitudes, as binoculars give. Deep-sky objects (all 110
 * Messier objects, NGC and IC to magnitude 10, named ones to 12) come from
 * static/data/dso.json, an OpenNGC extract (CC BY-SA 4.0), and are drawn as
 * ellipses at their catalogued size and angle, coloured by type; Messier ones
 * always, the rest once zoomed in. Comets come from /api/smallbodies/comets
 * (MPC osculating elements, COBS magnitudes) and are placed here for the clock
 * time by two-body motion (a universal-variable Kepler solve, light time
 * applied) against astronomy-engine's Earth; asteroids and comets by name come
 * from /api/smallbodies/lookup (JPL Horizons hourly positions for 24 h, JPL
 * SBDB elements outside that window). Every card says where the position came
 * from and how approximate it is.
 *
 * Contract: window.SDASkyView.init(ctx) with ctx.viewer, ctx.mount,
 * ctx.satEngine, ctx.addIntelItem; enter({lat, lon}) / exit() / isActive().
 * Every string from data reaches the page through textContent, never as markup.
 */
(function (global) {
  'use strict';

  var ASTRO_SRC = 'https://cdn.jsdelivr.net/npm/astronomy-engine@2.1.19/astronomy.browser.min.js';
  var ASTRO_SRI = 'sha384-LTVHvxfbG3XHla4Lu0C0s9U18B2sBOuzJIeOoVHm2t05SOOORvMbBMEVjXrGau9g';
  var SKY_DATA_PATH = 'static/data/sky.json';
  var SKY8_DATA_PATH = 'static/data/sky8.json';
  var DSO_DATA_PATH = 'static/data/dso.json';
  var COMETS_PATH = 'api/smallbodies/comets?max_mag=14';
  var LOOKUP_PATH = 'api/smallbodies/lookup?name=';
  /** Under this vertical field of view the sky goes deeper: stars to mag 8, all deep sky. */
  var DEEP_FOVY = 30;
  var MAX_FOUND = 5;
  var STYLE_ID = 'sda-skyview-style';
  var PANEL_TITLE = 'Sky view';

  var D2R = Math.PI / 180;
  var R2D = 180 / Math.PI;
  /** Where stars and planets are drawn: beyond GEO, inside the default far plane. */
  var SKY_RADIUS_M = 2.0e8;
  var EYE_HEIGHT_M = 2;
  var DEFAULT_FOVY = 75;
  var MIN_FOVY = 4;
  var MAX_FOVY = 110;
  var DEFAULT_PITCH = 30;
  var MAX_SAT_LABELS = 40;
  var SAT_LABEL_MIN_EL = 10;
  var TARGET_RADIUS_DEG = 4;
  var DIVE_ALT_M = 15000;

  // Cesium draws the real Sun and Moon discs; those two get a ring, not a dot.
  var BODIES = [
    { key: 'Sun', label: 'Sun', color: '#ffd84a', size: 30, ring: true },
    { key: 'Moon', label: 'Moon', color: '#f2f2e6', size: 26, ring: true },
    { key: 'Mercury', label: 'Mercury', color: '#c9b8a6', size: 6 },
    { key: 'Venus', label: 'Venus', color: '#fff6d8', size: 9 },
    { key: 'Mars', label: 'Mars', color: '#ff7a4d', size: 7 },
    { key: 'Jupiter', label: 'Jupiter', color: '#ffe2b8', size: 9 },
    { key: 'Saturn', label: 'Saturn', color: '#f3d58f', size: 8 },
    { key: 'Uranus', label: 'Uranus', color: '#aef0ff', size: 5 },
    { key: 'Neptune', label: 'Neptune', color: '#7ea8ff', size: 5 }
  ];

  /** What each body is, for the card a click opens (NASA planetary fact sheets). */
  var BODY_FACTS = {
    Sun: { kind: 'Star', fact: 'G-type main-sequence star, about 1.39 million km across' },
    Moon: { kind: 'Moon of Earth', fact: '3,475 km across, goes round Earth every 27.3 days' },
    Mercury: { kind: 'Planet', fact: 'Rocky, 4,879 km across, a year of 88 days' },
    Venus: { kind: 'Planet', fact: 'Rocky, 12,104 km across, a year of 225 days' },
    Mars: { kind: 'Planet', fact: 'Rocky, 6,792 km across, a year of 687 days' },
    Jupiter: { kind: 'Planet', fact: 'Gas giant, 142,984 km across, a year of 11.9 years' },
    Saturn: { kind: 'Planet', fact: 'Gas giant, 120,536 km across, a year of 29.4 years' },
    Uranus: { kind: 'Planet', fact: 'Ice giant, 51,118 km across, a year of 84 years' },
    Neptune: { kind: 'Planet', fact: 'Ice giant, 49,528 km across, a year of 165 years' }
  };

  var AU_KM = 149597870.7;
  var LIGHT_MIN_PER_AU = 8.3167;

  /** Phone pointing: low-pass share per reading, and how long to wait for a first one. */
  var FOLLOW_SMOOTH = 0.2;
  var FOLLOW_WAIT_MS = 4000;
  var FOLLOW_ON = 'Following the phone: hold it up and point it at the sky.';
  var FOLLOW_REFUSED = 'Motion access was refused; the view stays where you put it.';
  var FOLLOW_SILENT = 'No compass or tilt readings came from this device (phones send them ' +
    'only to https pages); the view stays where you put it.';
  var FOLLOW_RELATIVE = 'This browser gives tilt but no compass north: up and down follow ' +
    'the phone, the heading may be off.';

  var COMPASS = ['N', 'NNE', 'NE', 'ENE', 'E', 'ESE', 'SE', 'SSE',
                 'S', 'SSW', 'SW', 'WSW', 'W', 'WNW', 'NW', 'NNW'];

  // ---------------------------------------------------------------------
  // Pure helpers (exported for tests)
  // ---------------------------------------------------------------------

  /** Unit vector in east-north-up for an azimuth (from north, clockwise) and elevation. */
  function enuDirection(azDeg, elDeg) {
    var az = azDeg * D2R;
    var el = elDeg * D2R;
    var c = Math.cos(el);
    return [Math.sin(az) * c, Math.cos(az) * c, Math.sin(el)];
  }

  /** Camera up and right in ENU for an aim, defined at the zenith too (satvis levelBasis). */
  function levelBasis(azDeg, elDeg) {
    var az = azDeg * D2R;
    var el = elDeg * D2R;
    var sa = Math.sin(az);
    var ca = Math.cos(az);
    var se = Math.sin(el);
    return { up: [-sa * se, -ca * se, Math.cos(el)], right: [ca, -sa, 0] };
  }

  /** Azimuth (0..360, from north) and elevation of an ENU vector. */
  function azElOf(enu) {
    var e = enu[0];
    var n = enu[1];
    var u = enu[2];
    var len = Math.sqrt(e * e + n * n + u * u) || 1;
    var az = Math.atan2(e, n) * R2D;
    if (az < 0) az += 360;
    return { az: az, el: Math.asin(Math.max(-1, Math.min(1, u / len))) * R2D };
  }

  /** J2000 equatorial unit vector for right ascension and declination in degrees. */
  function eqjVector(raDeg, decDeg) {
    var ra = raDeg * D2R;
    var dec = decDeg * D2R;
    var c = Math.cos(dec);
    return [c * Math.cos(ra), c * Math.sin(ra), Math.sin(dec)];
  }

  /**
   * astronomy-engine's RotateVector: out[j] = sum_i rot[i][j] * v[i]. Its
   * horizontal frame has x north, y west, z zenith.
   */
  function rotate(rot, v) {
    return [0, 1, 2].map(function (j) {
      return rot[0][j] * v[0] + rot[1][j] * v[1] + rot[2][j] * v[2];
    });
  }

  /** astronomy-engine horizontal (x north, y west, z up) to east-north-up. */
  function horToEnu(h) {
    return [-h[1], h[0], h[2]];
  }

  /**
   * Row-major 3x3 taking a J2000 vector straight to ENU: horToEnu after rotate.
   * ENU row e = -(HOR row y), n = HOR row x, u = HOR row z.
   */
  function eqjToEnuRows(rot) {
    function horRow(j) { return [rot[0][j], rot[1][j], rot[2][j]]; }
    var x = horRow(0);
    var y = horRow(1);
    var z = horRow(2);
    return [[-y[0], -y[1], -y[2]], x, z];
  }

  /** Cesium's fov is horizontal on a landscape viewport, vertical otherwise (satvis). */
  function fovFromFovy(fovyRad, aspect) {
    if (!isFinite(aspect) || aspect <= 1) return fovyRad;
    return 2 * Math.atan(Math.tan(fovyRad / 2) * aspect);
  }

  function compassPoint(azDeg) {
    var i = Math.round((((azDeg % 360) + 360) % 360) / 22.5) % 16;
    return COMPASS[i];
  }

  /**
   * Faintest magnitude the eye picks out with the Sun at this altitude. Given a
   * field of view under DEEP_FOVY the view counts as binoculars: 2.5 magnitudes
   * deeper, to the 8.0 that sky8.json holds (a day sky stays a day sky).
   */
  function limitingMag(sunAltDeg, noDaylight, fovyDeg) {
    var base;
    if (noDaylight || sunAltDeg <= -18) base = 5.5;
    else if (sunAltDeg <= -12) base = 4.5;
    else if (sunAltDeg <= -6) base = 3.0;
    else if (sunAltDeg <= -0.8) base = 1.5;
    else base = -1.5;
    if (isFinite(fovyDeg) && fovyDeg < DEEP_FOVY && base > 0) return Math.min(8, base + 2.5);
    return base;
  }

  /** Which star file the view needs: 6 (sky.json, to 5.5) wide, 8 (plus sky8.json) zoomed. */
  function starTier(fovyDeg) {
    return isFinite(fovyDeg) && fovyDeg < DEEP_FOVY ? 8 : 6;
  }

  function skyState(sunAltDeg) {
    if (sunAltDeg > -0.8) return 'Day';
    if (sunAltDeg > -6) return 'Civil twilight';
    if (sunAltDeg > -12) return 'Nautical twilight';
    if (sunAltDeg > -18) return 'Astronomical twilight';
    return 'Night';
  }

  function moonPhaseName(deg) {
    var d = ((deg % 360) + 360) % 360;
    if (d < 11.25 || d >= 348.75) return 'New moon';
    if (d < 78.75) return 'Waxing crescent';
    if (d < 101.25) return 'First quarter';
    if (d < 168.75) return 'Waxing gibbous';
    if (d < 191.25) return 'Full moon';
    if (d < 258.75) return 'Waning gibbous';
    if (d < 281.25) return 'Last quarter';
    return 'Waning crescent';
  }

  /** Pixel size for a star of this magnitude. */
  function starSize(mag) {
    return Math.max(1.4, Math.min(7.5, 5.2 - 0.85 * mag));
  }

  /** Approximate star colour from the B-V colour index. */
  function starColor(bv) {
    if (!isFinite(bv)) return '#f8f7ff';
    if (bv < 0.0) return '#9bb0ff';
    if (bv < 0.3) return '#cad7ff';
    if (bv < 0.6) return '#f8f7ff';
    if (bv < 1.0) return '#fff4ea';
    if (bv < 1.4) return '#ffd2a1';
    return '#ffb56c';
  }

  /** Angle in degrees between two unit-ish vectors. */
  function angleDeg(a, b) {
    var la = Math.sqrt(a[0] * a[0] + a[1] * a[1] + a[2] * a[2]) || 1;
    var lb = Math.sqrt(b[0] * b[0] + b[1] * b[1] + b[2] * b[2]) || 1;
    var c = (a[0] * b[0] + a[1] * b[1] + a[2] * b[2]) / (la * lb);
    return Math.acos(Math.max(-1, Math.min(1, c))) * R2D;
  }

  /**
   * The labelled object nearest the view direction, within maxDeg, or null.
   * targets: [{name, enu, kind, priority}], a lower priority wins a near tie.
   * A near tie is 5% of the reach per priority step. It was a flat half degree
   * a step, which let a satellite a degree off take a click made dead on a
   * star (Betelgeuse answered as GEESAT 6-03 in a browser check, 2026-11-20).
   */
  function nearestTarget(targets, dirEnu, maxDeg) {
    var best = null;
    var bestScore = Infinity;
    var step = 0.05 * (maxDeg || 0);
    (targets || []).forEach(function (t) {
      if (!t || !t.enu) return;
      var a = angleDeg(t.enu, dirEnu);
      if (a > maxDeg) return;
      var score = a + (t.priority || 0) * step;
      if (score < bestScore) { bestScore = score; best = { name: t.name, kind: t.kind, angle: a, target: t }; }
    });
    return best;
  }

  /**
   * ENU unit vector under a pixel for the sky camera: aimed at (az, el), vertical
   * field of view fovy, dx and dy in pixels from the canvas centre (y grows down).
   * applyCamera builds the same pinhole from enuDirection and levelBasis.
   */
  function screenDirection(azDeg, elDeg, fovyDeg, dx, dy, heightPx) {
    var f = enuDirection(azDeg, elDeg);
    var b = levelBasis(azDeg, elDeg);
    var k = Math.tan(fovyDeg * D2R / 2) / Math.max(1, heightPx / 2);
    var v = [0, 1, 2].map(function (i) { return f[i] + b.right[i] * dx * k - b.up[i] * dy * k; });
    var len = Math.sqrt(v[0] * v[0] + v[1] * v[1] + v[2] * v[2]) || 1;
    return [v[0] / len, v[1] / len, v[2] / len];
  }

  /** Right ascension (hours) and declination (degrees) of a J2000 unit vector. */
  function raDecOf(v) {
    var ra = Math.atan2(v[1], v[0]) * R2D / 15;
    if (ra < 0) ra += 24;
    return { ra: ra, dec: Math.asin(Math.max(-1, Math.min(1, v[2]))) * R2D };
  }

  /** "14:05 UTC, in 3 h 20 min" for a time after now, "14:05 UTC" otherwise. */
  function whenText(date, now) {
    if (!date || !isFinite(date.getTime())) return '--';
    var hhmm = date.toISOString().slice(11, 16) + ' UTC';
    var mins = Math.round((date.getTime() - now.getTime()) / 60000);
    if (mins <= 0) return hhmm;
    var h = Math.floor(mins / 60);
    return hhmm + ', in ' + (h ? h + ' h ' : '') + (mins % 60) + ' min';
  }

  function fmt(n, digits) {
    return isFinite(n) ? n.toFixed(digits) : '--';
  }

  /**
   * Where the back of a phone points, from a W3C deviceorientation reading.
   * The device frame is x right, y up the screen, z out of the screen; the
   * reading rotates it into east-north-up as R = Rz(alpha) Rx(beta) Ry(gamma).
   * The back of the device is -z, so the aim is R (0, 0, -1):
   *   east  = -sin g cos a - cos g sin b sin a
   *   north = -sin g sin a + cos g sin b cos a
   *   up    = -cos b cos g
   * az is null when the phone points straight up or down (no heading there).
   * The screen's own orientation (portrait or landscape) does not move the
   * back of the device, so it is not an input.
   */
  function lookFromOrientation(alphaDeg, betaDeg, gammaDeg) {
    var a = alphaDeg * D2R;
    var b = betaDeg * D2R;
    var g = gammaDeg * D2R;
    var sa = Math.sin(a);
    var ca = Math.cos(a);
    var sb = Math.sin(b);
    var cb = Math.cos(b);
    var sg = Math.sin(g);
    var cg = Math.cos(g);
    var east = -sg * ca - cg * sb * sa;
    var north = -sg * sa + cg * sb * ca;
    var up = -cb * cg;
    var el = Math.asin(Math.max(-1, Math.min(1, up))) * R2D;
    if (Math.sqrt(east * east + north * north) < 1e-9) return { az: null, el: el };
    var az = Math.atan2(east, north) * R2D;
    if (az < 0) az += 360;
    if (az >= 360) az -= 360;
    return { az: az + 0, el: el };
  }

  /**
   * The compass angle alpha of a deviceorientation event, or null. iOS Safari
   * gives a relative alpha and the true heading as webkitCompassHeading
   * (clockwise from north), so alpha = 360 - heading there.
   */
  function orientationAlpha(ev) {
    if (!ev) return null;
    var h = ev.webkitCompassHeading;
    if (typeof h === 'number' && isFinite(h) && h >= 0) return (360 - h) % 360;
    return typeof ev.alpha === 'number' && isFinite(ev.alpha) ? ev.alpha : null;
  }

  /** True when the event's alpha is measured from north rather than an arbitrary start. */
  function orientationIsNorth(ev) {
    if (!ev) return false;
    var h = ev.webkitCompassHeading;
    return (typeof h === 'number' && isFinite(h) && h >= 0) || ev.absolute === true ||
      ev.type === 'deviceorientationabsolute';
  }

  /**
   * One low-pass step from prev towards next ({az, el}), k of the way, the short
   * way round in azimuth. A null azimuth (straight up) keeps the previous one.
   */
  function smoothLook(prev, next, k) {
    if (!next || !isFinite(next.el)) return prev;
    if (!prev) return { az: next.az == null ? 0 : next.az, el: next.el };
    var az = prev.az;
    if (next.az != null && isFinite(next.az)) {
      var d = ((((next.az - prev.az) % 360) + 540) % 360) - 180;
      az = (((prev.az + k * d) % 360) + 360) % 360;
    }
    return { az: az, el: prev.el + k * (next.el - prev.el) };
  }

  /** A touch device whose browser has the orientation API (a desktop has the API, no sensor). */
  function canFollow() {
    try {
      if (!('DeviceOrientationEvent' in global)) return false;
      var nav = global.navigator;
      return !!((nav && nav.maxTouchPoints > 0) || 'ontouchstart' in global);
    } catch (e) {
      return false;
    }
  }

  // ---------------------------------------------------------------------
  // Deep sky and small bodies (pure, exported for tests)
  // ---------------------------------------------------------------------

  /** OpenNGC types: what the card calls them and the colour they are drawn in. */
  var DSO_TYPES = {
    G: { label: 'Galaxy', color: '#ff8f8f' },
    GPair: { label: 'Galaxy pair', color: '#ff8f8f' },
    GTrpl: { label: 'Galaxy triplet', color: '#ff8f8f' },
    GGroup: { label: 'Galaxy group', color: '#ff8f8f' },
    OCl: { label: 'Open cluster', color: '#ffd84a' },
    GCl: { label: 'Globular cluster', color: '#ffb347' },
    'Cl+N': { label: 'Cluster with nebula', color: '#8dffb0' },
    PN: { label: 'Planetary nebula', color: '#5ee0ff' },
    Neb: { label: 'Nebula', color: '#8dffb0' },
    HII: { label: 'Emission nebula (H II region)', color: '#8dffb0' },
    EmN: { label: 'Emission nebula', color: '#8dffb0' },
    RfN: { label: 'Reflection nebula', color: '#9fc4ff' },
    SNR: { label: 'Supernova remnant', color: '#c9a0ff' },
    DrkN: { label: 'Dark nebula', color: '#9a9a9a' },
    '*Ass': { label: 'Star cloud or association', color: '#ffd84a' },
    '**': { label: 'Double star', color: '#f8f7ff' },
    Other: { label: 'Asterism', color: '#f8f7ff' }
  };

  function dsoType(code) {
    return DSO_TYPES[code] || { label: 'Deep-sky object', color: '#cfe3ff' };
  }

  /** sky8.json's packed integers back to [[ra, dec, mag, bv], ...]. */
  function unpackFaint(data) {
    var out = [];
    if (!data || !data.stars || !data.scale) return out;
    var s = data.scale;
    var flat = data.stars;
    for (var i = 0; i + 3 < flat.length; i += 4) {
      out.push([flat[i] / s[0], flat[i + 1] / s[1], flat[i + 2] / s[2], flat[i + 3] / s[3]]);
    }
    return out;
  }

  /** dso.json rows to objects, using its own field list. */
  function parseDso(data) {
    if (!data || !data.objects || !data.fields) return [];
    var f = data.fields;
    return data.objects.map(function (row) {
      var o = {};
      f.forEach(function (name, i) { o[name] = row[i]; });
      return {
        ra: +o.ra, dec: +o.dec, type: String(o.type || ''), mag: o.mag == null ? null : +o.mag,
        maj: o.maj_arcmin == null ? null : +o.maj_arcmin,
        min: o.min_arcmin == null ? null : +o.min_arcmin,
        pa: o.pa_deg == null ? null : +o.pa_deg, id: String(o.id || ''),
        messier: +o.messier || 0, name: String(o.name || ''), cons: String(o.const || '')
      };
    }).filter(function (o) { return isFinite(o.ra) && isFinite(o.dec); });
  }

  /** "M31 Andromeda Galaxy", "NGC 7000 North America Nebula", "NGC 6543". */
  function dsoTitle(o) {
    var head = o.messier ? 'M' + o.messier : o.id;
    return o.name ? head + ' ' + o.name : head;
  }

  /**
   * J2000 unit vectors round a deep-sky object's outline: semi-axes from the
   * catalogued size (arcmin), the major axis at pa degrees from north through
   * east. A missing size is drawn as a 2 arcmin circle.
   */
  function dsoEllipse(raDeg, decDeg, majArcmin, minArcmin, paDeg, steps) {
    var n = steps || 24;
    var maj = (isFinite(majArcmin) && majArcmin > 0 ? majArcmin : 2) / 120 * D2R;
    var mi = (isFinite(minArcmin) && minArcmin > 0 ? minArcmin : maj / D2R * 120) / 120 * D2R;
    var pa = (isFinite(paDeg) ? paDeg : 0) * D2R;
    var ra = raDeg * D2R;
    var dec = decDeg * D2R;
    var c = eqjVector(raDeg, decDeg);
    var east = [-Math.sin(ra), Math.cos(ra), 0];
    var north = [-Math.sin(dec) * Math.cos(ra), -Math.sin(dec) * Math.sin(ra), Math.cos(dec)];
    var u = [0, 1, 2].map(function (k) { return north[k] * Math.cos(pa) + east[k] * Math.sin(pa); });
    var w = [0, 1, 2].map(function (k) { return -north[k] * Math.sin(pa) + east[k] * Math.cos(pa); });
    var pts = [];
    for (var i = 0; i <= n; i++) {
      var t = 2 * Math.PI * i / n;
      var a = Math.tan(maj) * Math.cos(t);
      var b = Math.tan(mi) * Math.sin(t);
      var p = [c[0] + a * u[0] + b * w[0], c[1] + a * u[1] + b * w[1], c[2] + a * u[2] + b * w[2]];
      var len = Math.sqrt(p[0] * p[0] + p[1] * p[1] + p[2] * p[2]);
      pts.push([p[0] / len, p[1] / len, p[2] / len]);
    }
    return pts;
  }

  var GAUSS_K = 0.01720209895;
  var OBLIQUITY_RAD_J2000 = 23.4392911 * D2R;
  var C_AU_PER_DAY = 173.1446326846693;
  var TT_MINUS_UTC_S = 69.184;

  /** Julian date on the TT scale for a JS Date (UTC + 69.184 s since 2017). */
  function jdTT(date) {
    return date.getTime() / 86400000 + 2440587.5 + TT_MINUS_UTC_S / 86400;
  }

  function stumpff(z) {
    var s;
    if (z > 1e-6) { s = Math.sqrt(z); return [(1 - Math.cos(s)) / z, (s - Math.sin(s)) / (s * s * s)]; }
    if (z < -1e-6) { s = Math.sqrt(-z); return [(Math.cosh(s) - 1) / -z, (Math.sinh(s) - s) / (s * s * s)]; }
    return [0.5 - z / 24 + z * z / 720, 1 / 6 - z / 120 + z * z / 5040];
  }

  /**
   * Orbit-plane position (AU, x towards perihelion) dt days after perihelion, by
   * the universal-variable Kepler equation (any eccentricity), as
   * sda.smallbodies._perifocal: e chi^3 S(alpha chi^2) + q chi = k dt.
   */
  function perifocal(q, e, dt) {
    var alpha = (1 - e) / q;
    if (alpha > 0) {
      var period = 2 * Math.PI / (GAUSS_K * Math.pow(alpha, 1.5));
      dt = dt % period;
      if (dt > period / 2) dt -= period; else if (dt < -period / 2) dt += period;
    }
    var target = GAUSS_K * dt;
    var sign = target >= 0 ? 1 : -1;
    target = Math.abs(target);
    var lo = 0;
    var hi = target / q;
    var chi = hi;
    for (var it = 0; it < 200; it++) {
      var cs = stumpff(alpha * chi * chi);
      var f = e * chi * chi * chi * cs[1] + q * chi - target;
      if (Math.abs(f) < 1e-14 * Math.max(1, target)) break;
      if (f > 0) hi = chi; else lo = chi;
      var step = chi - f / (e * chi * chi * cs[0] + q);
      chi = (step > lo && step < hi) ? step : 0.5 * (lo + hi);
      if (hi - lo < 1e-15) break;
    }
    chi *= sign;
    var c2 = stumpff(alpha * chi * chi);
    var fl = 1 - chi * chi * c2[0] / q;
    var gl = dt - chi * chi * chi * c2[1] / GAUSS_K;
    return [fl * q, gl * GAUSS_K * Math.sqrt((1 + e) / q)];
  }

  /** Heliocentric J2000 equatorial position (AU) from {q, e, i, node, peri, tp_jd}. */
  function helioPosition(el, jd) {
    var p = perifocal(el.q, el.e, jd - el.tp_jd);
    var i = el.i * D2R;
    var o = el.node * D2R;
    var w = el.peri * D2R;
    var co = Math.cos(o);
    var so = Math.sin(o);
    var cw = Math.cos(w);
    var sw = Math.sin(w);
    var ci = Math.cos(i);
    var si = Math.sin(i);
    var x = (co * cw - so * sw * ci) * p[0] + (-co * sw - so * cw * ci) * p[1];
    var y = (so * cw + co * sw * ci) * p[0] + (-so * sw + co * cw * ci) * p[1];
    var z = (sw * si) * p[0] + (cw * si) * p[1];
    var ce = Math.cos(OBLIQUITY_RAD_J2000);
    var se = Math.sin(OBLIQUITY_RAD_J2000);
    return [x, y * ce - z * se, y * se + z * ce];
  }

  /**
   * Geocentric astrometric place of a body on osculating elements: earth is the
   * Earth's heliocentric J2000 equatorial position (AU) at jd (TT). Light time
   * is iterated. Returns the unit vector, RA (deg), Dec, r and delta (AU).
   */
  function smallBodyPlace(el, jd, earth) {
    var tau = 0;
    var h = null;
    var d = null;
    for (var k = 0; k < 3; k++) {
      h = helioPosition(el, jd - tau);
      d = [h[0] - earth[0], h[1] - earth[1], h[2] - earth[2]];
      tau = Math.sqrt(d[0] * d[0] + d[1] * d[1] + d[2] * d[2]) / C_AU_PER_DAY;
    }
    var delta = Math.sqrt(d[0] * d[0] + d[1] * d[1] + d[2] * d[2]);
    var v = [d[0] / delta, d[1] / delta, d[2] / delta];
    var ra = Math.atan2(v[1], v[0]) * R2D;
    if (ra < 0) ra += 360;
    return { v: v, ra: ra, dec: Math.asin(Math.max(-1, Math.min(1, v[2]))) * R2D,
      r: Math.sqrt(h[0] * h[0] + h[1] * h[1] + h[2] * h[2]), delta: delta, helio: h, geo: d };
  }

  /**
   * RA/Dec (deg) and magnitude between two hourly Horizons rows for a time in
   * ms, or null outside the table. RA is interpolated the short way round.
   */
  function ephemAt(rows, ms) {
    if (!rows || rows.length < 2 || !isFinite(ms)) return null;
    for (var i = 0; i + 1 < rows.length; i++) {
      var t0 = Date.parse(rows[i].t);
      var t1 = Date.parse(rows[i + 1].t);
      if (ms >= t0 && ms <= t1 && t1 > t0) {
        var f = (ms - t0) / (t1 - t0);
        var dra = ((((rows[i + 1].ra_deg - rows[i].ra_deg) % 360) + 540) % 360) - 180;
        var ra = (((rows[i].ra_deg + f * dra) % 360) + 360) % 360;
        var m0 = rows[i].mag;
        var m1 = rows[i + 1].mag;
        return { ra: ra, dec: rows[i].dec_deg + f * (rows[i + 1].dec_deg - rows[i].dec_deg),
          mag: (isFinite(m0) && isFinite(m1) && m0 !== null && m1 !== null) ? m0 + f * (m1 - m0) : null,
          delta: rows[i].delta_au };
      }
    }
    return null;
  }

  // ---------------------------------------------------------------------
  // Loading
  // ---------------------------------------------------------------------

  var astroLoading = null;

  function loadAstronomy() {
    if (global.Astronomy) return Promise.resolve(global.Astronomy);
    if (astroLoading) return astroLoading;
    astroLoading = new Promise(function (resolve, reject) {
      var s = global.document.createElement('script');
      s.src = ASTRO_SRC;
      s.integrity = ASTRO_SRI;
      s.crossOrigin = 'anonymous';
      s.onload = function () {
        if (global.Astronomy) resolve(global.Astronomy); else reject(new Error('no Astronomy'));
      };
      s.onerror = function () { astroLoading = null; reject(new Error('astronomy-engine did not load')); };
      global.document.head.appendChild(s);
    });
    return astroLoading;
  }

  var skyLoading = null;

  function loadSky(base) {
    if (skyLoading) return skyLoading;
    skyLoading = global.fetch((base || '') + SKY_DATA_PATH).then(function (r) {
      if (!r.ok) throw new Error('HTTP ' + r.status);
      return r.json();
    }).catch(function (e) { skyLoading = null; throw e; });
    return skyLoading;
  }

  /** One fetch per bundled file (sky8.json, dso.json); a failure can be retried. */
  var extraLoading = {};

  function loadExtra(base, path) {
    if (extraLoading[path]) return extraLoading[path];
    extraLoading[path] = global.fetch((base || '') + path).then(function (r) {
      if (!r.ok) throw new Error('HTTP ' + r.status);
      return r.json();
    }).catch(function (e) { extraLoading[path] = null; throw e; });
    return extraLoading[path];
  }

  /** JSON from the server's own API, with its sentence (FastAPI "detail") on failure. */
  function getApi(url) {
    return global.fetch(url).then(function (r) {
      return r.json().catch(function () { return {}; }).then(function (body) {
        if (!r.ok) {
          var why = body && typeof body.detail === 'string' ? body.detail : 'HTTP ' + r.status;
          throw new Error(why);
        }
        return body;
      });
    });
  }

  // ---------------------------------------------------------------------
  // DOM
  // ---------------------------------------------------------------------

  var STYLE_CSS = [
    '.sky-note { font-size: 9px; color: var(--hud-dim, #7a5500); line-height: 1.4;',
    '  margin-bottom: 6px; }',
    '.sky-row { display: flex; gap: 3px; margin-bottom: 5px; }',
    '.sky-row .mode-btn { flex: 1; font-size: 8px; padding: 3px 2px; }',
    '.sky-status { font-size: 9px; min-height: 11px; color: var(--hud-color, #ffb000); }',
    '.sky-find { display: flex; gap: 3px; margin-bottom: 5px; }',
    '.sky-find input { flex: 1; min-width: 0; background: rgba(0,0,0,0.5); font: inherit;',
    '  font-size: 9px; color: var(--hud-color, #ffb000); border: 1px solid rgba(255,176,0,0.35);',
    '  padding: 3px 5px; }',
    '.sky-find .mode-btn { flex: 0 0 auto; font-size: 8px; padding: 3px 6px; }',
    '.sky-matches { display: flex; flex-wrap: wrap; gap: 3px; margin-bottom: 5px; }',
    '.sky-matches .mode-btn { font-size: 8px; padding: 2px 5px; }',
    '.sky-reticle { position: fixed; left: 50%; top: 50%; width: 34px; height: 34px;',
    '  margin: -17px 0 0 -17px; border: 1px solid rgba(255,176,0,0.55); border-radius: 50%;',
    '  pointer-events: none; z-index: 44; display: none; }',
    '.sky-reticle::before, .sky-reticle::after { content: ""; position: absolute;',
    '  background: rgba(255,176,0,0.55); }',
    '.sky-reticle::before { left: 16px; top: -8px; width: 1px; height: 50px; }',
    '.sky-reticle::after { top: 16px; left: -8px; height: 1px; width: 50px; }',
    '.sky-hud { position: fixed; left: 50%; bottom: 74px; transform: translateX(-50%);',
    '  z-index: 45; display: none; align-items: center; gap: 10px; padding: 6px 10px;',
    '  background: rgba(0,0,0,0.78); border: 1px solid rgba(255,176,0,0.45); border-radius: 4px;',
    '  font-size: 10px; letter-spacing: 1px; color: var(--hud-color, #ffb000);',
    '  max-width: max(320px, calc(100vw - 620px)); }',
    '.sky-hud .sky-read { white-space: nowrap; overflow: hidden; text-overflow: ellipsis; }',
    '.sky-hud .sky-target { color: #fff; font-weight: 700; }',
    '.sky-hud .sky-dim { color: var(--hud-dim, #7a5500); }',
    '.sky-hud button { background: none; border: 1px solid rgba(255,176,0,0.35);',
    '  color: var(--hud-color, #ffb000); font: inherit; font-size: 9px; padding: 2px 7px;',
    '  border-radius: 2px; cursor: pointer; }',
    '.sky-hud button.on { background: rgba(255,176,0,0.18); }',
    '.sky-card { position: fixed; z-index: 46; display: none; width: 270px; padding: 8px 10px;',
    '  background: rgba(0,0,0,0.86); border: 1px solid rgba(255,176,0,0.55); border-radius: 4px;',
    '  font-size: 10px; color: var(--hud-color, #ffb000); }',
    '.sky-card .sky-card-title { font-size: 13px; font-weight: 700; color: #fff; margin-right: 18px; }',
    '.sky-card .sky-card-kind { color: var(--hud-dim, #7a5500); letter-spacing: 1px;',
    '  text-transform: uppercase; margin: 2px 0 6px; }',
    '.sky-card .sky-card-fact { color: #cfe3ff; margin-bottom: 6px; line-height: 1.35; }',
    '.sky-card .sky-card-row { display: flex; justify-content: space-between; gap: 8px; padding: 1px 0; }',
    '.sky-card .sky-card-row span:first-child { color: var(--hud-dim, #7a5500); }',
    '.sky-card .sky-card-row span:last-child { text-align: right; }',
    '.sky-card .sky-card-x { position: absolute; right: 6px; top: 4px; background: none; border: 0;',
    '  color: var(--hud-color, #ffb000); font: inherit; font-size: 13px; cursor: pointer; }',
    '.sky-card .sky-card-act { margin-top: 6px; width: 100%; background: none; font: inherit;',
    '  border: 1px solid rgba(255,176,0,0.4); color: var(--hud-color, #ffb000); padding: 3px;',
    '  cursor: pointer; font-size: 9px; letter-spacing: 1px; }',
    'body.sky-active #cesiumContainer canvas { cursor: grab; }',
    // The globe's own cursor readout, zoom column and 2D/3D switch do nothing
    // while the sky view owns the camera, and on a phone they sat over the HUD.
    'body.sky-active .mt-readout, body.sky-active .mt-nav, body.sky-active .vm-float {',
    '  display: none !important; }',
    '.sky-msg { position: fixed; left: 50%; bottom: 112px; transform: translateX(-50%);',
    '  z-index: 45; display: none; max-width: min(420px, calc(100vw - 24px)); padding: 5px 9px;',
    '  background: rgba(0,0,0,0.78); border: 1px solid rgba(255,176,0,0.35); border-radius: 4px;',
    '  font-size: 10px; line-height: 1.4; color: var(--hud-color, #ffb000); text-align: center; }',
    '@media (max-width: 700px) {',
    '  .sky-hud { flex-wrap: wrap; justify-content: center; gap: 5px 8px; bottom: 96px;',
    '    max-width: calc(100vw - 16px); width: max-content; padding: 6px 8px;',
    '    background: rgba(0,0,0,0.88); }',
    '  .sky-hud .sky-read { flex-basis: 100%; text-align: center; }',
    '  .sky-hud .sky-target:empty { display: none; }',
    '  .sky-hud button { font-size: 10px; padding: 6px 9px; }',
    '  .sky-msg { bottom: 196px; }',
    '}'
  ].join('\n');

  function injectStyle() {
    var doc = global.document;
    if (doc.getElementById(STYLE_ID)) return;
    var style = doc.createElement('style');
    style.id = STYLE_ID;
    style.textContent = STYLE_CSS;
    doc.head.appendChild(style);
  }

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

  // ---------------------------------------------------------------------
  // The module
  // ---------------------------------------------------------------------

  function createModule(ctx) {
    var C = global.Cesium;
    var viewer = ctx.viewer;
    var scene = viewer.scene;
    var m = {
      active: false, entering: false, observer: null, aim: { az: 180, el: DEFAULT_PITCH },
      fovy: DEFAULT_FOVY, saved: null, sky: null, astro: null, layers: null,
      noDaylight: false, showLines: true, showLabels: true, limit: null,
      targets: [], lastSkyUpdate: 0, picking: false, pickHandler: null, drag: null,
      listeners: [], removePreRender: null, enuRot: null,
      zoomed: false, faintState: null, dso: [], comets: [], cometInfo: null, found: [],
      smallTargets: [],
      follow: { on: false, asking: false, type: null, fn: null, started: 0, got: false,
                warned: false }
    };

    function note(msg) { try { ctx.addIntelItem(msg); } catch (e) { /* keep going */ } }

    // -- panel ------------------------------------------------------------

    m.root = el('div', 'panel');
    var head = el('h3', null, PANEL_TITLE);
    var body = el('div', 'panel-body');
    body.appendChild(el('div', 'sky-note',
      'Stand anywhere on Earth and look up: stars, constellations, the Sun, Moon and ' +
      'planets where they are now, comets, Messier and NGC objects, and the satellites ' +
      'passing overhead. Drag to look around, click anything to see what it is, scroll ' +
      'to zoom (under 30 deg: stars to magnitude 8 and every deep-sky object), Esc to ' +
      'come back.'));
    var row1 = el('div', 'sky-row');
    m.hereBtn = button('mode-btn', 'LOOK UP HERE', 'Sky above the centre of the view');
    m.pickBtn = button('mode-btn', 'PICK A SPOT', 'Click the globe to choose where to stand');
    row1.appendChild(m.hereBtn);
    row1.appendChild(m.pickBtn);
    var row2 = el('div', 'sky-row');
    m.meBtn = button('mode-btn', 'MY LOCATION', 'Sky above you (asks the browser for your location)');
    m.satBtn = button('mode-btn', 'UNDER SAT', 'Stand under the selected satellite');
    row2.appendChild(m.meBtn);
    row2.appendChild(m.satBtn);
    var row3 = el('div', 'sky-find');
    m.findInput = el('input');
    m.findInput.setAttribute('type', 'text');
    m.findInput.setAttribute('maxlength', '60');
    m.findInput.setAttribute('placeholder', 'Comet or asteroid: Ceres, 12P');
    m.findInput.setAttribute('aria-label', 'Comet or asteroid name');
    m.findBtn = button('mode-btn', 'FIND', 'Ask JPL Horizons where it is (on request only)');
    row3.appendChild(m.findInput);
    row3.appendChild(m.findBtn);
    m.matches = el('div', 'sky-matches');
    m.status = el('div', 'sky-status');
    m.status.setAttribute('role', 'status');
    body.appendChild(row1);
    body.appendChild(row2);
    body.appendChild(row3);
    body.appendChild(m.matches);
    body.appendChild(m.status);
    m.root.appendChild(head);
    m.root.appendChild(body);

    function setStatus(msg) { m.status.textContent = msg; }

    // -- HUD (reticle and readout) -----------------------------------------

    m.reticle = el('div', 'sky-reticle');
    m.hud = el('div', 'sky-hud');
    m.read = el('span', 'sky-read');
    m.target = el('span', 'sky-target');
    m.sunRead = el('span', 'sky-read sky-dim');
    m.dayBtn = button(null, 'DAYLIGHT', 'Show or remove the daytime sky');
    m.dayBtn.classList.add('on');
    m.linesBtn = button(null, 'LINES', 'Constellation figures');
    m.linesBtn.classList.add('on');
    m.labelsBtn = button(null, 'LABELS', 'Names of stars, constellations and satellites');
    m.labelsBtn.classList.add('on');
    m.exitBtn = button(null, 'EXIT [ESC]', 'Back to the globe');
    // Only a touch device with an orientation API can aim the sky by pointing.
    m.followBtn = canFollow() ? button(null, 'FOLLOW PHONE',
      'Aim the sky by pointing the phone (compass and tilt)') : null;
    [m.read, m.target, m.sunRead, m.dayBtn, m.linesBtn, m.labelsBtn, m.followBtn, m.exitBtn]
      .forEach(function (n) { if (n) m.hud.appendChild(n); });
    m.msg = el('div', 'sky-msg');
    m.msg.setAttribute('role', 'status');
    global.document.body.appendChild(m.reticle);
    global.document.body.appendChild(m.hud);
    global.document.body.appendChild(m.msg);

    /** A sentence over the HUD (and in the panel), or nothing for an empty one. */
    function say(text) {
      m.msg.textContent = text || '';
      m.msg.style.display = text ? 'block' : 'none';
      if (text) setStatus(text);
    }

    // -- card for whatever a click lands on ---------------------------------

    m.card = el('div', 'sky-card');
    m.card.setAttribute('role', 'dialog');
    m.card.setAttribute('aria-label', 'Sky object');
    global.document.body.appendChild(m.card);

    function hideCard() {
      m.card.style.display = 'none';
      m.card.textContent = '';
      m.cardInfo = null;
    }

    /** Title, kind, fact and rows for a hit from nearestTarget, at the sky clock. */
    function describe(hit) {
      var A = m.astro;
      var t = hit.target || {};
      var date = C.JulianDate.toDate(viewer.clock.currentTime);
      var obs = new A.Observer(m.observer.lat, m.observer.lon, 0);
      var ae = azElOf(t.enu);
      var info = { title: hit.name, kind: '', fact: '', rows: [], norad: null };
      function row(label, fn) {
        try {
          var v = fn();
          if (v !== null && v !== undefined && v !== '') info.rows.push([label, String(v)]);
        } catch (e) { /* a row astronomy-engine cannot answer is left out */ }
      }
      function constellation(raH, decD) { return A.Constellation(raH, decD).name; }
      row('Position', function () {
        return 'alt ' + fmt(ae.el, 1) + ' deg, az ' + fmt(ae.az, 0) + ' ' + compassPoint(ae.az);
      });
      if (t.kind === 'body') {
        var facts = BODY_FACTS[t.key] || {};
        var body = A.Body[t.key];
        info.title = t.key;
        info.kind = facts.kind || 'Solar system body';
        info.fact = facts.fact || '';
        var eq = null;
        try { eq = A.Equator(body, date, obs, false, true); } catch (e) { eq = null; }
        if (t.key === 'Moon') {
          row('Phase', function () { return moonPhaseName(A.MoonPhase(date)); });
        }
        if (t.key !== 'Sun') {
          row('Lit', function () { return Math.round(A.Illumination(body, date).phase_fraction * 100) + '%'; });
        }
        row('Brightness', function () {
          var mag = A.Illumination(body, date).mag;
          return isFinite(mag) ? 'magnitude ' + (mag >= 0 ? '+' : '') + fmt(mag, 1) : null;
        });
        row('Distance', function () {
          if (!eq || !isFinite(eq.dist)) return null;
          if (t.key === 'Moon') return Math.round(eq.dist * AU_KM).toLocaleString('en-US') + ' km';
          return fmt(eq.dist, 3) + ' AU, light takes ' + fmt(eq.dist * LIGHT_MIN_PER_AU, 1) + ' min';
        });
        row('In', function () { return eq ? constellation(eq.ra, eq.dec) : null; });
        row('Rises', function () {
          var r = A.SearchRiseSet(body, obs, +1, date, 2);
          return r ? whenText(r.date, date) : 'not in the next 2 days';
        });
        row('Sets', function () {
          var s = A.SearchRiseSet(body, obs, -1, date, 2);
          return s ? whenText(s.date, date) : 'not in the next 2 days';
        });
        if (t.key === 'Sun') row('Sky', function () { return skyState(ae.el); });
      } else if (t.kind === 'star') {
        info.kind = 'Star';
        info.fact = t.mag <= 1.5 ? 'One of the brightest stars in the sky' :
          'Visible to the naked eye under a dark sky';
        row('Brightness', function () { return 'magnitude ' + (t.mag >= 0 ? '+' : '') + fmt(t.mag, 2); });
        row('In', function () { var rd = raDecOf(t.v); return constellation(rd.ra, rd.dec); });
        row('RA / Dec', function () {
          var rd = raDecOf(t.v);
          return fmt(rd.ra, 2) + ' h / ' + (rd.dec >= 0 ? '+' : '') + fmt(rd.dec, 1) + ' deg';
        });
      } else if (t.kind === 'constellation') {
        info.kind = 'Constellation';
        info.fact = 'One of the 88 constellations recognised by the IAU';
      } else if (t.kind === 'dso') {
        var o = t.dso;
        info.title = dsoTitle(o);
        info.kind = dsoType(o.type).label;
        info.fact = o.messier ? 'Number ' + o.messier + ' in the catalogue Charles Messier finished in 1781' :
          'In the New General Catalogue or its Index Catalogues';
        row('Brightness', function () {
          return o.mag == null ? 'not catalogued' : 'magnitude ' + fmt(o.mag, 1);
        });
        row('Size', function () {
          if (!(o.maj > 0)) return null;
          return fmt(o.maj, 1) + (o.min > 0 && o.min !== o.maj ? ' x ' + fmt(o.min, 1) : '') + ' arcmin';
        });
        row('Catalogue', function () { return o.id + (o.messier ? ', M' + o.messier : ''); });
        if (o.messier === 102) {
          row('Note', function () {
            return 'M102 is taken to be NGC 5866; OpenNGC files it as a second sighting of M101';
          });
        }
        row('In', function () { return constellation(o.ra / 15, o.dec); });
        row('RA / Dec', function () {
          return fmt(o.ra / 15, 2) + ' h / ' + (o.dec >= 0 ? '+' : '') + fmt(o.dec, 1) + ' deg';
        });
        row('Source', function () { return 'OpenNGC (CC BY-SA 4.0)'; });
      } else if (t.kind === 'comet' || t.kind === 'found') {
        var b = t.body;
        var p = t.place || {};
        info.title = b.name;
        if (t.kind === 'comet') {
          var ci = m.cometInfo || {};
          info.kind = 'Comet';
          info.fact = 'Placed by two-body motion on MPC osculating elements (epoch ' +
            (ci.elements_epoch || 'unknown') + '): approximate, within about 10 arcsec of JPL ' +
            'Horizons near the epoch, drifting further from it.';
          row('Brightness', function () {
            return 'magnitude ' + fmt(b.mag, 1) + (b.mag_source === 'COBS' ? ' (COBS estimate)' :
              ' (predicted from MPC H and n, often off by 1 to 2)');
          });
          row('Perihelion', function () {
            return b.perihelion + ', ' + fmt(b.elements.q, 2) + ' AU from the Sun';
          });
          row('Source', function () { return 'IAU Minor Planet Center; COBS (CC BY-NC-SA 4.0)'; });
        } else {
          info.kind = (b.kind === 'comet' ? 'Comet' : 'Asteroid') +
            (b.orbit_class ? ', ' + b.orbit_class : '');
          info.fact = p.fromEphem ?
            'Position from JPL Horizons, hourly for 24 h, interpolated to the clock.' :
            'Outside the 24 h Horizons window: placed by two-body motion on JPL SBDB ' +
            'osculating elements, approximate. Look it up again for Horizons positions.';
          row('Brightness', function () {
            return isFinite(p.mag) && p.mag !== null ? 'magnitude ' + fmt(p.mag, 1) : null;
          });
          row('Diameter', function () {
            return isFinite(b.diameter_km) && b.diameter_km !== null ? fmt(b.diameter_km, 1) + ' km' : null;
          });
          row('Flags', function () {
            return [b.neo ? 'near-Earth object' : '', b.pha ? 'potentially hazardous' : '']
              .filter(Boolean).join(', ') || null;
          });
          row('Source', function () { return 'NASA/JPL SBDB and Horizons'; });
        }
        row('From Earth', function () { return isFinite(p.delta) ? fmt(p.delta, 3) + ' AU' : null; });
        row('From the Sun', function () { return isFinite(p.r) ? fmt(p.r, 3) + ' AU' : null; });
        row('In', function () { return constellation(p.ra / 15, p.dec); });
        row('RA / Dec', function () {
          return fmt(p.ra / 15, 2) + ' h / ' + (p.dec >= 0 ? '+' : '') + fmt(p.dec, 1) + ' deg';
        });
      } else if (t.kind === 'satellite') {
        info.title = t.label || hit.name;
        info.kind = 'Satellite overhead';
        info.norad = t.norad != null ? t.norad : null;
        row('NORAD', function () { return t.norad; });
        row('Range', function () { return isFinite(t.range) ? Math.round(t.range / 1000) + ' km' : null; });
      }
      return info;
    }

    function showCard(info, x, y) {
      var card = m.card;
      card.textContent = '';
      var close = el('button', 'sky-card-x', 'x');
      close.setAttribute('type', 'button');
      close.setAttribute('aria-label', 'Close');
      close.addEventListener('click', hideCard);
      card.appendChild(close);
      card.appendChild(el('div', 'sky-card-title', info.title));
      card.appendChild(el('div', 'sky-card-kind', info.kind));
      if (info.fact) card.appendChild(el('div', 'sky-card-fact', info.fact));
      info.rows.forEach(function (r) {
        var line = el('div', 'sky-card-row');
        line.appendChild(el('span', null, r[0]));
        line.appendChild(el('span', null, r[1]));
        card.appendChild(line);
      });
      if (info.norad != null && typeof ctx.selectSatellite === 'function') {
        var open = el('button', 'sky-card-act', 'OPEN SATELLITE CARD');
        open.setAttribute('type', 'button');
        open.addEventListener('click', function () {
          try { ctx.selectSatellite(info.norad); } catch (e) { /* keep going */ }
        });
        card.appendChild(open);
      }
      var vw = global.innerWidth || 1600;
      var vh = global.innerHeight || 900;
      card.style.left = Math.max(8, Math.min(x + 16, vw - 290)) + 'px';
      card.style.top = Math.max(8, Math.min(y + 16, vh - 260)) + 'px';
      card.style.display = 'block';
      m.cardInfo = info;
    }

    /** What sits under a click in the sky, as a card; null when nothing is near. */
    function identifyAt(clientX, clientY) {
      if (!m.active || !m.astro || !isFinite(clientX) || !isFinite(clientY)) return null;
      var canvas = viewer.canvas;
      var r = null;
      try { r = canvas.getBoundingClientRect ? canvas.getBoundingClientRect() : null; } catch (e) { r = null; }
      var w = canvas.clientWidth || 1;
      var h = canvas.clientHeight || 1;
      var dx = clientX - ((r && r.left) || 0) - w / 2;
      var dy = clientY - ((r && r.top) || 0) - h / 2;
      var dir = screenDirection(m.aim.az, m.aim.el, m.fovy, dx, dy, h);
      var reach = Math.max(0.6, Math.min(4, m.fovy / 18));
      var hit = nearestTarget((m.satTargets || []).concat(m.targets), dir, reach);
      if (!hit) { hideCard(); return null; }
      var info = describe(hit);
      showCard(info, clientX, clientY);
      return info;
    }

    // -- geometry --------------------------------------------------------

    function enuToFixedRotation(position) {
      var m4 = C.Transforms.eastNorthUpToFixedFrame(position);
      return C.Matrix4.getMatrix3(m4, new C.Matrix3());
    }

    function toFixed(enu) {
      return C.Matrix3.multiplyByVector(m.enuRot, new C.Cartesian3(enu[0], enu[1], enu[2]),
        new C.Cartesian3());
    }

    function applyCamera() {
      var cam = viewer.camera;
      var dir = enuDirection(m.aim.az, m.aim.el);
      var basis = levelBasis(m.aim.az, m.aim.el);
      cam.lookAtTransform(C.Matrix4.IDENTITY);
      cam.position = C.Cartesian3.clone(m.eye);
      cam.direction = toFixed(dir);
      cam.up = toFixed(basis.up);
      cam.right = toFixed(basis.right);
      try {
        var aspect = viewer.canvas.clientWidth / Math.max(1, viewer.canvas.clientHeight);
        cam.frustum.fov = fovFromFovy(m.fovy * D2R, aspect);
      } catch (e) { /* keep going */ }
    }

    // -- sky layers --------------------------------------------------------

    function buildLayers(sky) {
      var L = {
        stars: scene.primitives.add(new C.PointPrimitiveCollection()),
        bodies: scene.primitives.add(new C.PointPrimitiveCollection()),
        lines: scene.primitives.add(new C.PolylineCollection()),
        labels: scene.primitives.add(new C.LabelCollection()),
        grid: scene.primitives.add(new C.PolylineCollection()),
        gridLabels: scene.primitives.add(new C.LabelCollection()),
        satLabels: scene.primitives.add(new C.LabelCollection()),
        // B16, added after the original seven so their order stays put
        faint: scene.primitives.add(new C.PointPrimitiveCollection()),
        dsoLines: scene.primitives.add(new C.PolylineCollection()),
        dsoPoints: scene.primitives.add(new C.PointPrimitiveCollection()),
        dsoLabels: scene.primitives.add(new C.LabelCollection()),
        small: scene.primitives.add(new C.PointPrimitiveCollection()),
        smallLabels: scene.primitives.add(new C.LabelCollection()),
        tails: scene.primitives.add(new C.PolylineCollection()),
        starPoints: [], bodyPoints: {}, bodyLabels: {}, starLabels: [], conLabels: [],
        satPool: [], faintPoints: [], dsoItems: [], smallItems: []
      };
      for (var k = 0; k < MAX_SAT_LABELS; k++) {
        L.satPool.push(L.satLabels.add({
          position: C.Cartesian3.ZERO, text: '', show: false,
          font: '10px "JetBrains Mono", Consolas, monospace',
          fillColor: C.Color.fromCssColorString('#5ee0ff'),
          outlineColor: C.Color.BLACK, outlineWidth: 2, style: C.LabelStyle.FILL_AND_OUTLINE,
          pixelOffset: new C.Cartesian2(9, 0),
          horizontalOrigin: C.HorizontalOrigin.LEFT, verticalOrigin: C.VerticalOrigin.CENTER
        }));
      }
      sky.stars.forEach(function (s) {
        var v = eqjVector(s[0], s[1]);
        var p = L.stars.add({
          position: new C.Cartesian3(v[0] * SKY_RADIUS_M, v[1] * SKY_RADIUS_M, v[2] * SKY_RADIUS_M),
          pixelSize: starSize(s[2]),
          color: C.Color.fromCssColorString(starColor(s[3]))
        });
        p.sdaMag = s[2];
        L.starPoints.push(p);
      });
      var labelFont = '11px "JetBrains Mono", Consolas, monospace';
      sky.named.forEach(function (s) {
        var v = eqjVector(s[0], s[1]);
        var lab = L.labels.add({
          position: new C.Cartesian3(v[0] * SKY_RADIUS_M, v[1] * SKY_RADIUS_M, v[2] * SKY_RADIUS_M),
          text: String(s[3]), font: labelFont,
          fillColor: C.Color.fromCssColorString('#cfe3ff').withAlpha(0.85),
          pixelOffset: new C.Cartesian2(8, -8),
          horizontalOrigin: C.HorizontalOrigin.LEFT, verticalOrigin: C.VerticalOrigin.CENTER
        });
        lab.sdaMag = s[2];
        L.starLabels.push({ label: lab, name: String(s[3]), v: v, mag: s[2] });
      });
      var lineColor = C.Color.fromCssColorString('#5f8fd6').withAlpha(0.45);
      sky.lines.forEach(function (flat) {
        var pts = [];
        for (var i = 0; i + 1 < flat.length; i += 2) {
          var v = eqjVector(flat[i], flat[i + 1]);
          pts.push(new C.Cartesian3(v[0] * SKY_RADIUS_M, v[1] * SKY_RADIUS_M, v[2] * SKY_RADIUS_M));
        }
        L.lines.add({ positions: pts, width: 1.0,
          material: C.Material.fromType('Color', { color: lineColor }) });
      });
      sky.constellations.forEach(function (c) {
        if (c[3] > 2) return;
        var v = eqjVector(c[0], c[1]);
        var lab = L.labels.add({
          position: new C.Cartesian3(v[0] * SKY_RADIUS_M, v[1] * SKY_RADIUS_M, v[2] * SKY_RADIUS_M),
          text: String(c[2]).toUpperCase(), font: '10px "JetBrains Mono", Consolas, monospace',
          fillColor: C.Color.fromCssColorString('#6f9be0').withAlpha(0.7),
          horizontalOrigin: C.HorizontalOrigin.CENTER, verticalOrigin: C.VerticalOrigin.CENTER
        });
        L.conLabels.push({ label: lab, name: String(c[2]), v: v });
      });
      BODIES.forEach(function (b) {
        var color = C.Color.fromCssColorString(b.color);
        L.bodyPoints[b.key] = L.bodies.add({
          position: C.Cartesian3.ZERO, pixelSize: b.size,
          color: b.ring ? color.withAlpha(0.0) : color,
          outlineColor: color.withAlpha(b.ring ? 0.8 : 0.25), outlineWidth: b.ring ? 1.5 : 3
        });
        L.bodyLabels[b.key] = L.labels.add({
          position: C.Cartesian3.ZERO, text: b.label, font: 'bold 12px "JetBrains Mono", Consolas, monospace',
          fillColor: C.Color.fromCssColorString(b.color),
          outlineColor: C.Color.BLACK, outlineWidth: 2, style: C.LabelStyle.FILL_AND_OUTLINE,
          pixelOffset: new C.Cartesian2(12, -12),
          horizontalOrigin: C.HorizontalOrigin.LEFT, verticalOrigin: C.VerticalOrigin.CENTER
        });
      });
      return L;
    }

    function skyPos(v, scale) {
      var r = SKY_RADIUS_M * (scale || 1);
      return new C.Cartesian3(v[0] * r, v[1] * r, v[2] * r);
    }

    /** The stars from sky8.json, drawn only while zoomed in. */
    function buildFaint(stars) {
      var L = m.layers;
      stars.forEach(function (s) {
        var p = L.faint.add({
          position: skyPos(eqjVector(s[0], s[1])), pixelSize: starSize(s[2]),
          color: C.Color.fromCssColorString(starColor(s[3]))
        });
        p.sdaMag = s[2];
        L.faintPoints.push(p);
      });
      m.limit = null;
    }

    /** Deep-sky objects: an outline at catalogue size, a ring that stays visible, a label. */
    function buildDso(list) {
      var L = m.layers;
      var font = '10px "JetBrains Mono", Consolas, monospace';
      list.forEach(function (o) {
        var ty = dsoType(o.type);
        var color = C.Color.fromCssColorString(ty.color);
        var v = eqjVector(o.ra, o.dec);
        var line = null;
        if (o.maj > 0) {
          line = L.dsoLines.add({
            positions: dsoEllipse(o.ra, o.dec, o.maj, o.min, o.pa, 36).map(function (u) {
              return skyPos(u, 0.995); }),
            width: 1.0, material: C.Material.fromType('Color', { color: color.withAlpha(0.7) })
          });
        }
        var ring = L.dsoPoints.add({
          position: skyPos(v, 0.995), pixelSize: o.messier ? 9 : 7,
          color: color.withAlpha(0.0), outlineColor: color.withAlpha(0.85), outlineWidth: 1.2
        });
        var label = L.dsoLabels.add({
          position: skyPos(v, 0.995), text: o.messier ? 'M' + o.messier : o.id, font: font,
          fillColor: color.withAlpha(0.9), pixelOffset: new C.Cartesian2(7, 7),
          horizontalOrigin: C.HorizontalOrigin.LEFT, verticalOrigin: C.VerticalOrigin.CENTER
        });
        L.dsoItems.push({ o: o, v: v, line: line, ring: ring, label: label });
      });
      m.limit = null;
    }

    function buildGrid() {
      var L = m.layers;
      L.grid.removeAll();
      L.gridLabels.removeAll();
      var r = SKY_RADIUS_M * 0.999;
      function ring(el, color, width) {
        var pts = [];
        for (var az = 0; az <= 360; az += 3) {
          var d = enuDirection(az, el);
          pts.push(new C.Cartesian3(d[0] * r, d[1] * r, d[2] * r));
        }
        L.grid.add({ positions: pts, width: width,
          material: C.Material.fromType('Color', { color: color }) });
      }
      ring(0, C.Color.fromCssColorString('#ffb000').withAlpha(0.7), 1.5);
      ring(30, C.Color.fromCssColorString('#ffb000').withAlpha(0.18), 1.0);
      ring(60, C.Color.fromCssColorString('#ffb000').withAlpha(0.18), 1.0);
      for (var az = 0; az < 360; az += 45) {
        var d = enuDirection(az, 1.2);
        L.gridLabels.add({
          position: new C.Cartesian3(d[0] * r, d[1] * r, d[2] * r),
          text: compassPoint(az), font: 'bold 13px "JetBrains Mono", Consolas, monospace',
          fillColor: C.Color.fromCssColorString(az === 0 ? '#ff5a4d' : '#ffb000'),
          outlineColor: C.Color.BLACK, outlineWidth: 2, style: C.LabelStyle.FILL_AND_OUTLINE,
          horizontalOrigin: C.HorizontalOrigin.CENTER, verticalOrigin: C.VerticalOrigin.BOTTOM
        });
      }
      [30, 60].forEach(function (alt) {
        var d = enuDirection(180, alt);
        L.gridLabels.add({
          position: new C.Cartesian3(d[0] * r, d[1] * r, d[2] * r),
          text: alt + ' deg', font: '9px "JetBrains Mono", Consolas, monospace',
          fillColor: C.Color.fromCssColorString('#ffb000').withAlpha(0.5),
          horizontalOrigin: C.HorizontalOrigin.LEFT, verticalOrigin: C.VerticalOrigin.BOTTOM
        });
      });
      var enuMatrix = C.Matrix4.fromRotationTranslation(m.enuRot, m.eye);
      L.grid.modelMatrix = enuMatrix;
      L.gridLabels.modelMatrix = enuMatrix;
    }

    function setLayersShown(on) {
      var L = m.layers;
      if (!L) return;
      L.stars.show = on;
      L.bodies.show = on;
      L.lines.show = on && m.showLines;
      L.labels.show = on && m.showLabels;
      L.grid.show = on;
      L.gridLabels.show = on;
      L.satLabels.show = on && m.showLabels;
      L.faint.show = on && m.zoomed;
      L.dsoLines.show = on;
      L.dsoPoints.show = on;
      L.dsoLabels.show = on && m.showLabels;
      L.small.show = on;
      L.smallLabels.show = on && m.showLabels;
      L.tails.show = on;
    }

    /** Recompute the sky for the clock: one model matrix plus nine bodies. */
    function updateSky(force) {
      var A = m.astro;
      if (!A || !m.active) return;
      var date = C.JulianDate.toDate(viewer.clock.currentTime);
      var t = date.getTime();
      if (!force && Math.abs(t - m.lastSkyUpdate) < 500) return;
      m.lastSkyUpdate = t;
      var obs = new A.Observer(m.observer.lat, m.observer.lon, 0);
      var rot = A.Rotation_EQJ_HOR(date, obs).rot;
      var rows = eqjToEnuRows(rot);
      var eqjToEnu = new C.Matrix3(
        rows[0][0], rows[0][1], rows[0][2],
        rows[1][0], rows[1][1], rows[1][2],
        rows[2][0], rows[2][1], rows[2][2]);
      var total = C.Matrix3.multiply(m.enuRot, eqjToEnu, new C.Matrix3());
      var model = C.Matrix4.fromRotationTranslation(total, m.eye);
      var L = m.layers;
      L.stars.modelMatrix = model;
      L.bodies.modelMatrix = model;
      L.lines.modelMatrix = model;
      L.labels.modelMatrix = model;
      [L.faint, L.dsoLines, L.dsoPoints, L.dsoLabels, L.small, L.smallLabels, L.tails]
        .forEach(function (c) { c.modelMatrix = model; });

      function toEnu(v) {
        return [rows[0][0] * v[0] + rows[0][1] * v[1] + rows[0][2] * v[2],
                rows[1][0] * v[0] + rows[1][1] * v[1] + rows[1][2] * v[2],
                rows[2][0] * v[0] + rows[2][1] * v[1] + rows[2][2] * v[2]];
      }

      var targets = [];
      var sunAlt = -90;
      BODIES.forEach(function (b) {
        try {
          var eq = A.Equator(A.Body[b.key], date, obs, false, true);
          var v = eqjVector(eq.ra * 15, eq.dec);
          var pos = new C.Cartesian3(v[0] * SKY_RADIUS_M * 0.98, v[1] * SKY_RADIUS_M * 0.98,
            v[2] * SKY_RADIUS_M * 0.98);
          L.bodyPoints[b.key].position = pos;
          L.bodyLabels[b.key].position = pos;
          var enu = toEnu(v);
          var ae = azElOf(enu);
          var text = b.label;
          if (b.key === 'Sun') {
            sunAlt = ae.el;
          } else if (b.key === 'Moon') {
            var ill = A.Illumination(A.Body.Moon, date);
            text = 'Moon ' + Math.round(ill.phase_fraction * 100) + '% ' +
              moonPhaseName(A.MoonPhase(date)).toLowerCase();
          } else {
            var mag = A.Illumination(A.Body[b.key], date).mag;
            text = b.label + ' ' + (mag >= 0 ? '+' : '') + fmt(mag, 1);
          }
          L.bodyLabels[b.key].text = text;
          targets.push({ name: text, enu: enu, kind: 'body', priority: 0, key: b.key });
        } catch (e) { /* one body failing must not stop the rest */ }
      });

      var limit = limitingMag(sunAlt, m.noDaylight, m.fovy);
      // Deep-sky objects need a dark sky: astronomical twilight or the daylight switched off.
      var dark = limitingMag(sunAlt, m.noDaylight) >= 4.5;
      var visKey = limit + '|' + m.zoomed + '|' + dark;
      if (limit !== m.limit || visKey !== m.visKey) {
        m.limit = limit;
        m.visKey = visKey;
        L.starPoints.forEach(function (p) { p.show = p.sdaMag <= limit; });
        L.starLabels.forEach(function (s) { s.label.show = s.mag <= Math.min(limit, 2.5); });
        L.faintPoints.forEach(function (p) { p.show = p.sdaMag <= limit; });
        L.dsoItems.forEach(function (it) {
          var on = dark && (it.o.messier > 0 || m.zoomed);
          it.shown = on;
          it.ring.show = on;
          it.label.show = on;
          if (it.line) it.line.show = on;
        });
      }
      if (m.zoomed && !m.faintState) loadFaint();
      L.starLabels.forEach(function (s) {
        if (s.mag <= limit) {
          targets.push({ name: s.name, enu: toEnu(s.v), kind: 'star', priority: 1, mag: s.mag, v: s.v });
        }
      });
      L.conLabels.forEach(function (c) {
        targets.push({ name: c.name, enu: toEnu(c.v), kind: 'constellation', priority: 3 });
      });
      L.dsoItems.forEach(function (it) {
        if (it.shown) {
          targets.push({ name: dsoTitle(it.o), enu: toEnu(it.v), kind: 'dso', priority: 2, dso: it.o });
        }
      });
      updateSmallBodies(date, toEnu, targets);
      m.targets = targets;
      m.sunAlt = sunAlt;
      // Past astronomical twilight the sky has no glow left to draw.
      try { scene.skyAtmosphere.show = !m.noDaylight && sunAlt > -18; } catch (e) { /* keep going */ }
      m.sunRead.textContent = 'Sun ' + fmt(sunAlt, 1) + ' deg, ' + skyState(sunAlt) +
        ' | stars to mag ' + fmt(limit, 1);
    }

    /** Where a comet or a looked-up body is at this time, or null. */
    function placeOf(entry, jd, date, earth) {
      var b = entry.body;
      if (entry.kind === 'found') {
        var e = ephemAt(b.ephemeris, date.getTime());
        if (e) {
          return { v: eqjVector(e.ra, e.dec), ra: e.ra, dec: e.dec, mag: e.mag, delta: e.delta,
            fromEphem: true };
        }
      }
      if (!earth || !b.elements) return null;
      var p = smallBodyPlace(b.elements, jd, earth);
      p.mag = entry.kind === 'comet' ? b.mag : null;
      p.fromEphem = false;
      return p;
    }

    /** Comets and looked-up bodies for the clock time, with a tail drawn away from the Sun. */
    function updateSmallBodies(date, toEnu, targets) {
      var L = m.layers;
      var A = m.astro;
      var list = (m.comets || []).map(function (c) { return { kind: 'comet', body: c }; })
        .concat(m.found.map(function (f) { return { kind: 'found', body: f }; }));
      if (!list.length && !L.smallItems.length) { m.smallTargets = []; return; }
      var earth = null;
      try {
        var ev = A.HelioVector(A.Body.Earth, date);
        earth = [ev.x, ev.y, ev.z];
      } catch (err) { earth = null; }
      var jd = jdTT(date);
      var font = '10px "JetBrains Mono", Consolas, monospace';
      while (L.smallItems.length < list.length) {
        L.smallItems.push({
          point: L.small.add({ position: C.Cartesian3.ZERO, pixelSize: 6,
            color: C.Color.fromCssColorString('#9cff6b') }),
          label: L.smallLabels.add({ position: C.Cartesian3.ZERO, text: '', font: font,
            fillColor: C.Color.fromCssColorString('#9cff6b'), outlineColor: C.Color.BLACK,
            outlineWidth: 2, style: C.LabelStyle.FILL_AND_OUTLINE, pixelOffset: new C.Cartesian2(8, 8),
            horizontalOrigin: C.HorizontalOrigin.LEFT, verticalOrigin: C.VerticalOrigin.CENTER })
        });
      }
      L.tails.removeAll();
      var small = [];
      L.smallItems.forEach(function (it, i) {
        var entry = list[i];
        var place = null;
        if (entry) {
          try { place = placeOf(entry, jd, date, earth); } catch (err) { place = null; }
        }
        if (!place) { it.point.show = false; it.label.show = false; return; }
        var css = entry.kind === 'comet' || entry.body.kind === 'comet' ? '#9cff6b' : '#c9a0ff';
        var pos = skyPos(place.v, 0.97);
        it.point.position = pos;
        it.point.color = C.Color.fromCssColorString(css);
        it.point.show = true;
        it.label.position = pos;
        it.label.fillColor = C.Color.fromCssColorString(css);
        var short = entry.kind === 'comet' ? entry.body.designation :
          String(entry.body.name).replace(/\s*\(.*\)\s*$/, '');
        it.label.text = short + (isFinite(place.mag) && place.mag !== null ?
          ' ' + fmt(place.mag, 1) : '');
        it.label.show = true;
        if (place.geo && place.helio && (entry.kind === 'comet' || entry.body.kind === 'comet')) {
          var hl = Math.sqrt(place.helio[0] * place.helio[0] + place.helio[1] * place.helio[1] +
            place.helio[2] * place.helio[2]) || 1;
          // A schematic tail 0.03 AU long, pointing away from the Sun.
          var end = [0, 1, 2].map(function (k) { return place.geo[k] + 0.03 * place.helio[k] / hl; });
          var el2 = Math.sqrt(end[0] * end[0] + end[1] * end[1] + end[2] * end[2]) || 1;
          L.tails.add({ positions: [pos, skyPos([end[0] / el2, end[1] / el2, end[2] / el2], 0.97)],
            width: 2.0, material: C.Material.fromType('Color',
              { color: C.Color.fromCssColorString(css).withAlpha(0.55) }) });
        }
        var tgt = { name: it.label.text, enu: toEnu(place.v), kind: entry.kind, priority: 0,
          body: entry.body, place: place };
        targets.push(tgt);
        small.push(tgt);
      });
      m.smallTargets = small;
    }

    function loadFaint() {
      m.faintState = 'loading';
      loadExtra(ctx.api ? ctx.api + '/' : '', SKY8_DATA_PATH).then(function (data) {
        m.faintState = 'loaded';
        if (m.layers) buildFaint(unpackFaint(data));
        if (m.layers) m.layers.faint.show = m.active && m.zoomed;
        updateSky(true);
      }).catch(function (e) {
        m.faintState = 'failed';
        say('Stars fainter than magnitude 5.5 did not load (' + (e && e.message ? e.message : 'error') +
          '); the brighter ones stay.');
      });
    }

    function loadComets() {
      var base = ctx.api ? ctx.api + '/' : '';
      return getApi(base + COMETS_PATH).then(function (body) {
        m.comets = (body && body.comets) || [];
        m.cometInfo = body || null;
        updateSky(true);
        if (body && body.note) setStatus(body.note);
        return m.comets.length;
      }).catch(function (e) {
        m.comets = [];
        setStatus('Comets did not load: ' + (e && e.message ? e.message : 'error') + '.');
        return 0;
      });
    }

    /** Ask the server (JPL SBDB, then Horizons) for one body by name. */
    function findBody(name) {
      var q = String(name || '').trim();
      if (!q) { setStatus('Type a comet or asteroid name first, such as Ceres or 12P.'); return Promise.resolve(null); }
      m.matches.textContent = '';
      setStatus('Asking JPL Horizons for ' + q + '...');
      var base = ctx.api ? ctx.api + '/' : '';
      return getApi(base + LOOKUP_PATH + encodeURIComponent(q)).then(function (body) {
        if (body.status === 'ambiguous') {
          setStatus('Several bodies are called that. Pick one:');
          (body.matches || []).forEach(function (mt) {
            var b = button('mode-btn', String(mt.name), 'Look up ' + String(mt.name));
            b.addEventListener('click', function () { findBody(mt.designation); });
            m.matches.appendChild(b);
          });
          return body;
        }
        m.found = m.found.filter(function (f) { return f.designation !== body.designation; });
        m.found.unshift(body);
        if (m.found.length > MAX_FOUND) m.found.length = MAX_FOUND;
        var now = viewer.clock && viewer.clock.currentTime ?
          C.JulianDate.toDate(viewer.clock.currentTime) : new Date();
        var e = ephemAt(body.ephemeris, now.getTime()) || (body.ephemeris && body.ephemeris[0] ?
          { ra: body.ephemeris[0].ra_deg, dec: body.ephemeris[0].dec_deg, mag: body.ephemeris[0].mag } : null);
        var where = e ? 'RA ' + fmt(e.ra / 15, 2) + ' h, Dec ' + (e.dec >= 0 ? '+' : '') + fmt(e.dec, 1) +
          ' deg' + (isFinite(e.mag) && e.mag !== null ? ', magnitude ' + fmt(e.mag, 1) : '') : 'no position';
        if (m.active && e && m.astro) {
          updateSky(true);
          var rows = eqjToEnuRows(m.astro.Rotation_EQJ_HOR(now,
            new m.astro.Observer(m.observer.lat, m.observer.lon, 0)).rot);
          var v = eqjVector(e.ra, e.dec);
          var ae = azElOf(rows.map(function (r) { return r[0] * v[0] + r[1] * v[1] + r[2] * v[2]; }));
          if (ae.el > -2) {
            m.aim = { az: ae.az, el: Math.max(-20, Math.min(90, ae.el)) };
            m.fovy = Math.min(m.fovy, 20);
            setStatus(body.name + ': ' + where + '. Centred in the view.');
          } else {
            setStatus(body.name + ': ' + where + '. Below the horizon from here (' + fmt(ae.el, 0) +
              ' deg).');
          }
        } else {
          setStatus(body.name + ': ' + where + '. Enter the sky view to see it among the stars.');
        }
        return body;
      }).catch(function (e) {
        setStatus(e && e.message ? e.message : 'The lookup failed.');
        return null;
      });
    }

    m.findBtn.addEventListener('click', function () { findBody(m.findInput.value); });
    m.findInput.addEventListener('keydown', function (e) {
      if (e && e.key === 'Enter') findBody(m.findInput.value);
    });

    /** Satellite names above the horizon, nearest first, every frame. */
    function updateSatLabels() {
      var L = m.layers;
      if (!L || !m.showLabels) return;
      var eng = ctx.satEngine;
      var list = [];
      try {
        var ids = Object.keys((eng && eng.byNoradId) || {});
        var inv = C.Matrix3.transpose(m.enuRot, new C.Matrix3());
        var rel = new C.Cartesian3();
        var enu = new C.Cartesian3();
        for (var i = 0; i < ids.length; i++) {
          var s = eng.byNoradId[ids[i]];
          if (!s || !s.point || !s.point.position || s.point.show === false) continue;
          C.Cartesian3.subtract(s.point.position, m.eye, rel);
          C.Matrix3.multiplyByVector(inv, rel, enu);
          var range = C.Cartesian3.magnitude(enu);
          if (!(range > 0)) continue;
          var el = Math.asin(enu.z / range) * R2D;
          if (el < SAT_LABEL_MIN_EL) continue;
          list.push({ s: s, id: ids[i], range: range, el: el, az: azElOf([enu.x, enu.y, enu.z]).az });
        }
      } catch (e) { list = []; }
      list.sort(function (a, b) { return a.range - b.range; });
      list = list.slice(0, MAX_SAT_LABELS);
      L.satPool.forEach(function (lab, i) {
        var it = list[i];
        if (!it) { lab.show = false; return; }
        var text = String(it.s.name || 'SAT') + '  ' + Math.round(it.range / 1000) + ' km';
        lab.position = it.s.point.position;
        if (lab.text !== text) lab.text = text;
        lab.show = true;
      });
      m.satTargets = list.map(function (it) {
        return { name: String(it.s.name || 'SAT') + ' (' + Math.round(it.range / 1000) + ' km)',
          enu: enuDirection(it.az, it.el), kind: 'satellite', priority: -1,
          label: String(it.s.name || 'SAT'), norad: it.s.noradId != null ? it.s.noradId : Number(it.id),
          range: it.range };
      });
    }

    function hideSatLabels() {
      if (m.layers) m.layers.satPool.forEach(function (lab) { lab.show = false; });
      m.satTargets = [];
    }

    function updateHud() {
      var dir = enuDirection(m.aim.az, m.aim.el);
      m.read.textContent = 'AZ ' + fmt(m.aim.az, 1) + ' ' + compassPoint(m.aim.az) +
        '  EL ' + fmt(m.aim.el, 1) + '  FOV ' + Math.round(m.fovy);
      var hit = nearestTarget((m.satTargets || []).concat(m.targets), dir,
        Math.max(1.5, Math.min(TARGET_RADIUS_DEG, m.fovy / 15)));
      m.target.textContent = hit ? hit.name : '';
    }

    // -- following the phone ---------------------------------------------

    function onOrientation(ev) {
      var f = m.follow;
      if (!m.active || !f.on) return;
      var alpha = orientationAlpha(ev);
      if (alpha === null || !isFinite(ev.beta) || !isFinite(ev.gamma) ||
          ev.beta === null || ev.gamma === null) return;
      var look = lookFromOrientation(alpha, ev.beta, ev.gamma);
      var target = { az: look.az, el: Math.max(-20, Math.min(90, look.el)) };
      if (!f.got) {
        // The first reading jumps straight there; smoothing starts after it.
        f.got = true;
        m.aim = { az: target.az == null ? m.aim.az : target.az, el: target.el };
        say('');
      } else {
        m.aim = smoothLook(m.aim, target, FOLLOW_SMOOTH);
      }
      if (!f.warned && !orientationIsNorth(ev)) {
        f.warned = true;
        say(FOLLOW_RELATIVE);
      }
    }

    function attachFollow() {
      var f = m.follow;
      f.asking = false;
      if (!m.active) return;
      f.type = ('ondeviceorientationabsolute' in global) ? 'deviceorientationabsolute' :
        'deviceorientation';
      f.fn = onOrientation;
      global.addEventListener(f.type, f.fn);
      f.on = true;
      f.got = false;
      f.warned = false;
      f.started = Date.now();
      if (m.followBtn) m.followBtn.classList.add('on');
      say(FOLLOW_ON);
    }

    function stopFollow(text) {
      var f = m.follow;
      if (f.fn && f.type) {
        try { global.removeEventListener(f.type, f.fn); } catch (e) { /* keep going */ }
      }
      f.on = false;
      f.fn = null;
      f.type = null;
      if (m.followBtn) m.followBtn.classList.remove('on');
      say(text || '');
    }

    function startFollow() {
      var f = m.follow;
      if (f.on || f.asking) return Promise.resolve(f.on);
      var DOE = global.DeviceOrientationEvent;
      if (DOE && typeof DOE.requestPermission === 'function') {
        // iOS asks once, and only from a tap: this runs inside the click.
        f.asking = true;
        var asked;
        try { asked = Promise.resolve(DOE.requestPermission()); } catch (e) { asked = Promise.reject(e); }
        return asked.then(function (state) {
          if (state === 'granted') { attachFollow(); return true; }
          f.asking = false;
          say(FOLLOW_REFUSED);
          return false;
        }, function () {
          f.asking = false;
          say(FOLLOW_REFUSED);
          return false;
        });
      }
      attachFollow();
      return Promise.resolve(true);
    }

    function checkFollow() {
      var f = m.follow;
      if (f.on && !f.got && Date.now() - f.started > FOLLOW_WAIT_MS) stopFollow(FOLLOW_SILENT);
    }

    if (m.followBtn) {
      m.followBtn.addEventListener('click', function () {
        if (m.follow.on) stopFollow(''); else startFollow();
      });
    }

    function onPreRender() {
      if (!m.active) return;
      checkFollow();
      applyCamera();
      var zoomed = m.fovy < DEEP_FOVY;
      if (zoomed !== m.zoomed) {
        m.zoomed = zoomed;
        setLayersShown(true);
        updateSky(true);
      } else {
        updateSky(false);
      }
      updateSatLabels();
      updateHud();
    }

    // -- input -------------------------------------------------------------

    function listen(target, type, fn, opts) {
      target.addEventListener(type, fn, opts);
      m.listeners.push(function () { target.removeEventListener(type, fn, opts); });
    }

    function degPerPixel() {
      return m.fovy / Math.max(1, viewer.canvas.clientHeight);
    }

    function look(daz, del) {
      m.aim.az = (((m.aim.az + daz) % 360) + 360) % 360;
      m.aim.el = Math.max(-20, Math.min(90, m.aim.el + del));
    }

    function zoom(factor) {
      m.fovy = Math.max(MIN_FOVY, Math.min(MAX_FOVY, m.fovy * factor));
    }

    function bindInput() {
      var canvas = viewer.canvas;
      listen(canvas, 'pointerdown', function (e) {
        m.drag = { x: e.clientX, y: e.clientY };
        m.press = { x: e.clientX, y: e.clientY, t: Date.now() };
      });
      listen(global, 'pointermove', function (e) {
        if (!m.drag) return;
        // While the phone aims the view a drag would fight it; a tap still names things.
        if (m.follow.on && m.follow.got) { m.drag = { x: e.clientX, y: e.clientY }; return; }
        var k = degPerPixel();
        look(-(e.clientX - m.drag.x) * k, (e.clientY - m.drag.y) * k);
        m.drag = { x: e.clientX, y: e.clientY };
      });
      listen(global, 'pointerup', function (e) {
        m.drag = null;
        var p = m.press;
        m.press = null;
        // A press that barely moved is a click: say what is under it.
        if (p && e && Math.abs(e.clientX - p.x) + Math.abs(e.clientY - p.y) < 6 &&
            Date.now() - p.t < 800) {
          identifyAt(e.clientX, e.clientY);
        }
      });
      listen(canvas, 'wheel', function (e) {
        zoom(e.deltaY > 0 ? 1.1 : 1 / 1.1);
        if (e.preventDefault) e.preventDefault();
      }, { passive: false });
      listen(global.document, 'keydown', function (e) {
        var tag = (e.target && e.target.tagName) || '';
        if (tag === 'INPUT' || tag === 'TEXTAREA') return;
        var step = Math.max(0.5, m.fovy / 20);
        var used = true;
        if (e.key === 'Escape') { if (m.cardInfo) hideCard(); else exit(); }
        else if (e.key === 'ArrowLeft') look(-step, 0);
        else if (e.key === 'ArrowRight') look(step, 0);
        else if (e.key === 'ArrowUp') look(0, step);
        else if (e.key === 'ArrowDown') look(0, -step);
        else if (e.key === '+' || e.key === '=') zoom(1 / 1.15);
        else if (e.key === '-' || e.key === '_') zoom(1.15);
        else used = false;
        if (used && e.stopImmediatePropagation) e.stopImmediatePropagation();
      }, true);
    }

    // -- enter / exit ------------------------------------------------------

    function saveState() {
      var cam = viewer.camera;
      var ssc = scene.screenSpaceCameraController;
      return {
        position: C.Cartesian3.clone(cam.positionWC),
        direction: C.Cartesian3.clone(cam.directionWC),
        up: C.Cartesian3.clone(cam.upWC),
        fov: cam.frustum.fov,
        enableInputs: ssc.enableInputs,
        collision: ssc.enableCollisionDetection,
        skyAtmosphere: scene.skyAtmosphere.show,
        sun: scene.sun.show,
        moon: scene.moon.show,
        tracked: viewer.trackedEntity,
        lighting: globeFlags(),
        pageLabels: pageLabels() ? pageLabels().show : null
      };
    }

    // The globe's lighting flags. Without sun-driven lighting Cesium paints the
    // sky as if the Sun stood behind the camera, so a midnight sky came out grey.
    function globeFlags() {
      var g = scene.globe;
      if (!g) return null;
      return { enable: g.enableLighting, dyn: g.dynamicAtmosphereLighting,
               fromSun: g.dynamicAtmosphereLightingFromSun };
    }

    function setGlobeFlags(f) {
      var g = scene.globe;
      if (!g || !f) return;
      try {
        g.enableLighting = f.enable;
        g.dynamicAtmosphereLighting = f.dyn;
        g.dynamicAtmosphereLightingFromSun = f.fromSun;
      } catch (e) { /* keep going */ }
    }

    // The page's own satellite name labels. The sky view draws its own (with the
    // range), so the page's are hidden while it is up instead of doubling every name.
    function pageLabels() {
      var eng = ctx.satEngine;
      return eng && eng.labels ? eng.labels : null;
    }

    function begin(observer) {
      m.observer = observer;
      var base = C.Cartesian3.fromDegrees(observer.lon, observer.lat, 0);
      m.enuRot = enuToFixedRotation(base);
      var ground = 0;
      try {
        var gh = scene.globe.getHeight(C.Cartographic.fromDegrees(observer.lon, observer.lat));
        // An unloaded tile can return garbage (satvis saw -36990 m): keep only plausible heights.
        if (isFinite(gh) && gh > -500 && gh < 9000) ground = gh;
      } catch (e) { ground = 0; }
      m.eye = C.Cartesian3.fromDegrees(observer.lon, observer.lat, ground + EYE_HEIGHT_M);
      m.aim = { az: isFinite(observer.az) ? observer.az : (observer.lat >= 0 ? 180 : 0),
        el: isFinite(observer.el) ? Math.max(-20, Math.min(90, observer.el)) : DEFAULT_PITCH };
      m.fovy = DEFAULT_FOVY;
      m.zoomed = false;
      m.limit = null;
      m.lastSkyUpdate = 0;
      var ssc = scene.screenSpaceCameraController;
      ssc.enableInputs = false;
      ssc.enableCollisionDetection = false;
      try { viewer.trackedEntity = undefined; } catch (e) { /* keep going */ }
      try { scene.moon.show = true; scene.sun.show = true; } catch (e) { /* keep going */ }
      setGlobeFlags({ enable: true, dyn: true, fromSun: true });
      if (pageLabels()) pageLabels().show = false;
      m.active = true;
      buildGrid();
      setLayersShown(true);
      m.reticle.style.display = 'block';
      m.hud.style.display = 'flex';
      try { global.document.body.classList.add('sky-active'); } catch (e) { /* keep going */ }
      bindInput();
      m.removePreRender = scene.preRender.addEventListener(onPreRender);
      applyCamera();
      updateSky(true);
      updateHud();
      var where = fmt(Math.abs(observer.lat), 3) + (observer.lat >= 0 ? ' N ' : ' S ') +
        fmt(Math.abs(observer.lon), 3) + (observer.lon >= 0 ? ' E' : ' W');
      setStatus('Standing at ' + where + (observer.name ? ' (' + observer.name + ')' : '') + '.');
      note('Sky view: ' + where + ', ' + skyState(m.sunAlt) + (observer.name ? ', ' + observer.name : ''));
    }

    function enter(observer) {
      if (!observer || !isFinite(observer.lat) || !isFinite(observer.lon)) {
        setStatus('No position to stand on.');
        return Promise.resolve(false);
      }
      if (m.entering) return Promise.resolve(false);
      if (m.active) exit(true);
      m.entering = true;
      setStatus('Loading the sky...');
      var base = ctx.api ? ctx.api + '/' : '';
      var dsoLoad = loadExtra(base, DSO_DATA_PATH).catch(function () { return null; });
      return Promise.all([loadAstronomy(), loadSky(base), dsoLoad]).then(function (res) {
        m.astro = res[0];
        if (!m.layers) {
          m.layers = buildLayers(res[1]);
          if (res[2]) { m.dso = parseDso(res[2]); buildDso(m.dso); }
        }
        if (!res[2] && !m.dso.length) note('Sky view: the deep-sky catalogue did not load.');
        m.saved = saveState();
        return new Promise(function (resolve) {
          var done = false;
          function go() {
            if (done) return;
            done = true;
            m.entering = false;
            begin(observer);
            loadComets();
            resolve(true);
          }
          try {
            viewer.camera.flyTo({
              destination: C.Cartesian3.fromDegrees(observer.lon, observer.lat, DIVE_ALT_M),
              duration: 1.6, complete: go, cancel: go
            });
          } catch (e) { go(); }
        });
      }).catch(function (e) {
        m.entering = false;
        setStatus('The sky did not load: ' + (e && e.message ? e.message : 'error') + '.');
        return false;
      });
    }

    function exit(quiet) {
      if (!m.active) return;
      m.active = false;
      m.drag = null;
      m.press = null;
      hideCard();
      stopFollow('');
      if (m.removePreRender) { m.removePreRender(); m.removePreRender = null; }
      m.listeners.forEach(function (off) { try { off(); } catch (e) { /* keep going */ } });
      m.listeners = [];
      setLayersShown(false);
      hideSatLabels();
      m.reticle.style.display = 'none';
      m.hud.style.display = 'none';
      try { global.document.body.classList.remove('sky-active'); } catch (e) { /* keep going */ }
      var s = m.saved;
      if (s) {
        var ssc = scene.screenSpaceCameraController;
        ssc.enableInputs = s.enableInputs;
        ssc.enableCollisionDetection = s.collision;
        scene.skyAtmosphere.show = s.skyAtmosphere;
        scene.moon.show = s.moon;
        scene.sun.show = s.sun;
        setGlobeFlags(s.lighting);
        if (pageLabels() && s.pageLabels !== null) pageLabels().show = s.pageLabels;
        try { viewer.camera.frustum.fov = s.fov; } catch (e) { /* keep going */ }
        if (!quiet) {
          try {
            viewer.camera.flyTo({ destination: s.position,
              orientation: { direction: s.direction, up: s.up }, duration: 1.2 });
          } catch (e) { /* keep going */ }
        }
      }
      if (!quiet) setStatus('');
    }

    // -- panel actions -----------------------------------------------------

    function viewCentre() {
      try {
        var pt = viewer.camera.pickEllipsoid(
          new C.Cartesian2(viewer.canvas.clientWidth / 2, viewer.canvas.clientHeight / 2),
          scene.globe.ellipsoid);
        var carto = pt ? C.Cartographic.fromCartesian(pt) : viewer.camera.positionCartographic;
        return { lat: carto.latitude * R2D, lon: carto.longitude * R2D };
      } catch (e) {
        return null;
      }
    }

    m.hereBtn.addEventListener('click', function () { enter(viewCentre()); });

    m.meBtn.addEventListener('click', function () {
      var geo = global.navigator && global.navigator.geolocation;
      if (!geo) { setStatus('This browser does not share a location.'); return; }
      setStatus('Asking the browser for your location...');
      geo.getCurrentPosition(function (p) {
        enter({ lat: p.coords.latitude, lon: p.coords.longitude, name: 'your location' });
      }, function () {
        setStatus('The location was not shared. Use LOOK UP HERE or PICK A SPOT.');
      }, { enableHighAccuracy: false, timeout: 10000, maximumAge: 600000 });
    });

    m.satBtn.addEventListener('click', function () {
      try {
        var eng = ctx.satEngine;
        var id = eng && eng.selectedId;
        var s = (id !== null && id !== undefined && eng.byNoradId) ? eng.byNoradId[id] : null;
        if (!s || !s.point || !s.point.position) { setStatus('Select a satellite on the globe first.'); return; }
        var carto = C.Cartographic.fromCartesian(s.point.position);
        enter({ lat: carto.latitude * R2D, lon: carto.longitude * R2D,
          name: 'under ' + String(s.name || 'the satellite') });
      } catch (e) {
        setStatus('The satellite has no position yet.');
      }
    });

    m.pickBtn.addEventListener('click', function () {
      if (m.picking) return;
      m.picking = true;
      setStatus('Click the globe where you want to stand.');
      var handler = new C.ScreenSpaceEventHandler(viewer.canvas);
      m.pickHandler = handler;
      handler.setInputAction(function (click) {
        var pt = viewer.camera.pickEllipsoid(click.position, scene.globe.ellipsoid);
        handler.destroy();
        m.pickHandler = null;
        m.picking = false;
        if (!pt) { setStatus('That click missed the globe.'); return; }
        var carto = C.Cartographic.fromCartesian(pt);
        enter({ lat: carto.latitude * R2D, lon: carto.longitude * R2D });
      }, C.ScreenSpaceEventType.LEFT_CLICK);
    });

    m.dayBtn.addEventListener('click', function () {
      m.noDaylight = !m.noDaylight;
      m.dayBtn.classList.toggle('on', !m.noDaylight);
      updateSky(true);
    });
    m.linesBtn.addEventListener('click', function () {
      m.showLines = !m.showLines;
      m.linesBtn.classList.toggle('on', m.showLines);
      setLayersShown(m.active);
    });
    m.labelsBtn.addEventListener('click', function () {
      m.showLabels = !m.showLabels;
      m.labelsBtn.classList.toggle('on', m.showLabels);
      setLayersShown(m.active);
      if (!m.showLabels) hideSatLabels();
    });
    m.exitBtn.addEventListener('click', function () { exit(); });

    m.enter = enter;
    m.exit = exit;
    m.identifyAt = identifyAt;
    m.findBody = findBody;
    m.loadComets = loadComets;
    m.isFollowing = function () { return m.follow.on; };
    return m;
  }

  // ---------------------------------------------------------------------
  // The Sun and the Moon on the globe's own space view. Cesium draws both but
  // does not make them pickable, so a click that misses the Earth is tested
  // against their directions here and the page shows what was clicked.
  // ---------------------------------------------------------------------

  var OBLIQUITY_RAD = 23.4393 * Math.PI / 180;
  var SPACE_BODIES = {
    Sun: { radiusKm: 695700, minDeg: 2.5, name: 'The Sun' },
    Moon: { radiusKm: 1737.4, minDeg: 1.2, name: 'The Moon' }
  };

  function norm3(v) { return Math.sqrt(v[0] * v[0] + v[1] * v[1] + v[2] * v[2]); }

  /** Ecliptic longitude in degrees of an Earth-centred equatorial (inertial) vector. */
  function eclipticLongitude(v) {
    var y = v[1] * Math.cos(OBLIQUITY_RAD) + v[2] * Math.sin(OBLIQUITY_RAD);
    var lon = Math.atan2(y, v[0]) * 180 / Math.PI;
    return (lon + 360) % 360;
  }

  /** Moon minus Sun ecliptic longitude: 0 new, 90 first quarter, 180 full. */
  function moonPhaseDeg(sunI, moonI) {
    return ((eclipticLongitude(moonI) - eclipticLongitude(sunI)) % 360 + 360) % 360;
  }

  /** Lit share of the disc for a phase angle from moonPhaseDeg, 0 to 1. */
  function litFraction(phaseDeg) {
    return (1 - Math.cos(phaseDeg * Math.PI / 180)) / 2;
  }

  /** Latitude and longitude where a body (Earth-fixed vector) is straight overhead. */
  function subPoint(v) {
    var r = norm3(v);
    if (!(r > 0)) return null;
    return { lat: Math.asin(v[2] / r) * 180 / Math.PI, lon: Math.atan2(v[1], v[0]) * 180 / Math.PI };
  }

  function latLonText(p) {
    if (!p) return '--';
    return Math.abs(p.lat).toFixed(1) + (p.lat >= 0 ? ' N, ' : ' S, ') +
      Math.abs(p.lon).toFixed(1) + (p.lon >= 0 ? ' E' : ' W');
  }

  /**
   * The body a view ray points at, or null. dir is the ray direction, cam the
   * camera position and bodies [{key, pos}] in the same frame (metres). A body
   * counts when the ray passes within max(minDeg, 1.6 x its angular radius).
   */
  function bodyUnderRay(dir, cam, bodies) {
    var dn = norm3(dir);
    if (!(dn > 0)) return null;
    var best = null;
    (bodies || []).forEach(function (b) {
      var spec = SPACE_BODIES[b.key];
      if (!spec || !b.pos) return;
      var v = [b.pos[0] - cam[0], b.pos[1] - cam[1], b.pos[2] - cam[2]];
      var vn = norm3(v);
      if (!(vn > 0)) return;
      var c = (dir[0] * v[0] + dir[1] * v[1] + dir[2] * v[2]) / (dn * vn);
      var angle = Math.acos(Math.max(-1, Math.min(1, c))) * 180 / Math.PI;
      var radiusDeg = Math.asin(Math.min(1, spec.radiusKm * 1000 / vn)) * 180 / Math.PI;
      var reach = Math.max(spec.minDeg, 1.6 * radiusDeg);
      if (angle <= reach && (!best || angle < best.angle)) {
        best = { key: b.key, angle: angle, rangeKm: vn / 1000 };
      }
    });
    return best;
  }

  /** The card for a clicked Sun or Moon (vectors in metres, Earth-centred). */
  function describeSpaceBody(key, sunI, moonI, fixedPos) {
    var facts = BODY_FACTS[key] || {};
    var rows = [['WHAT', facts.fact || '']];
    if (key === 'Moon') {
      var ph = moonPhaseDeg(sunI, moonI);
      rows.push(['PHASE', moonPhaseName(ph) + ', ' + Math.round(litFraction(ph) * 100) + '% lit']);
      rows.push(['DISTANCE', Math.round(norm3(moonI) / 1000).toLocaleString('en-US') +
        ' km from the centre of the Earth']);
    } else {
      var au = norm3(sunI) / 1000 / AU_KM;
      rows.push(['DISTANCE', fmt(au, 3) + ' AU, light takes ' + fmt(au * LIGHT_MIN_PER_AU, 1) + ' min']);
    }
    rows.push(['OVERHEAD AT', latLonText(subPoint(fixedPos))]);
    rows.push(['SKY VIEW', 'stand anywhere and look up for the planets and stars too']);
    return { name: SPACE_BODIES[key].name, type: facts.kind || key, rows: rows };
  }

  function cartArray(c) { return [c.x, c.y, c.z]; }

  /** What lies under a click on the globe's space view, as an info card, or null. */
  function spaceBodyAt(viewer, windowPos) {
    var C = global.Cesium;
    try {
      if (!C || !viewer || !windowPos || (current && current.active)) return null;
      var scene = viewer.scene;
      if (scene.mode !== C.SceneMode.SCENE3D) return null;
      var cam = viewer.camera;
      if (cam.pickEllipsoid(windowPos, scene.globe.ellipsoid)) return null; // the Earth is in the way
      var ray = cam.getPickRay(windowPos);
      if (!ray) return null;
      var time = viewer.clock.currentTime;
      var P = C.Simon1994PlanetaryPositions;
      var sunI = P.computeSunPositionInEarthInertialFrame(time, new C.Cartesian3());
      var moonI = P.computeMoonPositionInEarthInertialFrame(time, new C.Cartesian3());
      var m = C.Transforms.computeIcrfToFixedMatrix(time) ||
        C.Transforms.computeTemeToPseudoFixedMatrix(time);
      var sunF = C.Matrix3.multiplyByVector(m, sunI, new C.Cartesian3());
      var moonF = C.Matrix3.multiplyByVector(m, moonI, new C.Cartesian3());
      var bodies = [];
      if (!scene.sun || scene.sun.show !== false) bodies.push({ key: 'Sun', pos: cartArray(sunF) });
      if (!scene.moon || scene.moon.show !== false) bodies.push({ key: 'Moon', pos: cartArray(moonF) });
      var hit = bodyUnderRay(cartArray(ray.direction), cartArray(cam.positionWC), bodies);
      if (!hit) return null;
      return describeSpaceBody(hit.key, cartArray(sunI), cartArray(moonI),
        cartArray(hit.key === 'Sun' ? sunF : moonF));
    } catch (e) {
      return null;
    }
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

  global.SDASkyView = {
    init: init,
    enter: function (observer) { return current ? current.enter(observer) : Promise.resolve(false); },
    exit: function () { if (current) current.exit(); },
    isActive: function () { return !!(current && current.active); },
    identifyAt: function (x, y) { return current ? current.identifyAt(x, y) : null; },
    findBody: function (name) { return current ? current.findBody(name) : Promise.resolve(null); },
    isFollowing: function () { return !!(current && current.isFollowing()); },
    lookFromOrientation: lookFromOrientation,
    orientationAlpha: orientationAlpha,
    orientationIsNorth: orientationIsNorth,
    smoothLook: smoothLook,
    canFollow: canFollow,
    FOLLOW_REFUSED: FOLLOW_REFUSED,
    FOLLOW_SILENT: FOLLOW_SILENT,
    FOLLOW_RELATIVE: FOLLOW_RELATIVE,
    ASTRO_SRC: ASTRO_SRC,
    ASTRO_SRI: ASTRO_SRI,
    SKY_DATA_PATH: SKY_DATA_PATH,
    SKY8_DATA_PATH: SKY8_DATA_PATH,
    DSO_DATA_PATH: DSO_DATA_PATH,
    DEEP_FOVY: DEEP_FOVY,
    starTier: starTier,
    unpackFaint: unpackFaint,
    parseDso: parseDso,
    dsoTitle: dsoTitle,
    dsoType: dsoType,
    dsoEllipse: dsoEllipse,
    jdTT: jdTT,
    perifocal: perifocal,
    helioPosition: helioPosition,
    smallBodyPlace: smallBodyPlace,
    ephemAt: ephemAt,
    enuDirection: enuDirection,
    levelBasis: levelBasis,
    azElOf: azElOf,
    eqjVector: eqjVector,
    rotate: rotate,
    horToEnu: horToEnu,
    eqjToEnuRows: eqjToEnuRows,
    fovFromFovy: fovFromFovy,
    compassPoint: compassPoint,
    limitingMag: limitingMag,
    skyState: skyState,
    moonPhaseName: moonPhaseName,
    starSize: starSize,
    starColor: starColor,
    nearestTarget: nearestTarget,
    screenDirection: screenDirection,
    raDecOf: raDecOf,
    whenText: whenText,
    spaceBodyAt: spaceBodyAt,
    bodyUnderRay: bodyUnderRay,
    describeSpaceBody: describeSpaceBody,
    eclipticLongitude: eclipticLongitude,
    moonPhaseDeg: moonPhaseDeg,
    litFraction: litFraction,
    subPoint: subPoint,
    BODY_FACTS: BODY_FACTS
  };
})(typeof window !== 'undefined' ? window : this);
