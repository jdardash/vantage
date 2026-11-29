// Explore nearby on the WorldView globe, as Google Maps does it.
//
// A row of categories (restaurants and cafes, fuel, health, hotels, groceries,
// ATMs, transit, things to do, parks). Choosing one asks GET /api/places for a
// box of about 10 km around the view centre once the camera is below 20 km,
// draws a point per place, lists the nearest ones in the panel, and opens a
// place card on click: kind, open now or closed now (only when the hours read
// cleanly), hours as written, phone, website, cuisine, address, wheelchair
// access, and with a Wikidata id the Wikidata description and a Wikimedia
// Commons photo, both looked up from the browser (keyless).
//
// The local time zone for "open now" comes from Open-Meteo (keyless, the same
// call static/js/whatshere.js makes); without it the card shows the hours and
// says the zone did not load, never an open or closed claim.
//
// A second row, Street infrastructure (task G10), holds layers rather than one
// choice: fire hydrants, street lights, traffic lights, stop, give way and speed
// signs, storm drains, maintenance covers, EV chargers, public toilets and
// defibrillators. Any number can be on at once; each draws small points below
// 5 km camera height from boxes of 0.03 degrees, and a click opens a card with
// the readable tags first (hydrant type and diameter, lamp mount, signal sound,
// speed limit, sockets) and then every OSM tag as mapped. Each point names its
// source ("OSM tag" here; Mapillary detections, task G10b, share the kinds).
//
// With the free MAPILLARY_TOKEN on the server (task G10b), the same layers add
// Mapillary's computer-vision map features: hydrants, street lights, manholes,
// catch basins, traffic lights, stop, give way and speed signs seen in street
// photos. A detection within 10 m of an OSM point of the same kind is merged by
// the server and the OSM card says "Also seen by Mapillary" with its dates; the
// rest draw with a white ring, source "Mapillary detection", first and last
// seen. Without the token the status says, once, what the token adds.
//
// New categories are one CATEGORIES entry here (key, label, icon, colour, row,
// belowM) and one entry in src/sda/places.py CATEGORIES; a new row title makes
// a new row of buttons in the panel.
//
//   SDAPlaces.icon(category)          -> short text label ('EAT'), never an emoji
//   SDAPlaces.cardRows(place, nowOpen) -> [[label, value], ...]
//   SDAPlaces.choose(category | null)  -> Promise (the category shown, or none)
//   SDAPlaces.openCard(place)          (the card for one place)
//   SDAPlaces.toggle(key, on?)         -> Promise (a street layer on or off)
//   SDAPlaces.tagRows(tags)            -> [[label, value], ...] readable street tags
//   SDAPlaces.seenRows(place)          -> [[label, value], ...] Mapillary seen dates
(function (global) {
  'use strict';

  var PANEL_TITLE = 'Explore nearby';
  var ROW_EXPLORE = 'Explore nearby';
  var ROW_STREET = 'Street infrastructure';
  var STREET_BELOW_M = 5000;
  var STREET_BOX_HALF_DEG = 0.015;  // a 0.03 degree box, inside the server's 0.04 limit
  var STREET_BOX_STEP_DEG = 0.02;
  var STREET_KEEP_BOXES = 4;
  var BOX_STEP_DEG = 0.03;   // box centres snap to this grid so nearby views share a box
  var BOX_HALF_DEG = 0.045;  // a 0.09 degree box, inside the server's 0.1 limit
  var KEEP_BOXES = 3;
  var LIST_MAX = 12;
  var LABEL_BELOW_M = 2000;  // names only close in, so a dense centre stays readable
  var ZONE_STEP_DEG = 0.5;
  var R2D = 180 / Math.PI;
  var STYLE_ID = 'sda-places-style';
  var METEO = 'https://api.open-meteo.com/v1/forecast';
  var WIKIDATA_API = 'https://www.wikidata.org/w/api.php';
  var COMMONS = 'https://commons.wikimedia.org/wiki/';

  var CATEGORIES = [
    { key: 'food', label: 'Restaurants and cafes', short: 'Food', icon: 'EAT', color: '#ff8a3d',
      row: ROW_EXPLORE, belowM: 20000 },
    { key: 'fuel', label: 'Fuel and charging', short: 'Fuel', icon: 'FUEL', color: '#6fb1ff',
      row: ROW_EXPLORE, belowM: 20000 },
    { key: 'health', label: 'Hospitals, clinics, pharmacies', short: 'Health', icon: 'MED',
      color: '#ff5d6c', row: ROW_EXPLORE, belowM: 20000 },
    { key: 'lodging', label: 'Hotels', short: 'Hotels', icon: 'BED', color: '#b38cff',
      row: ROW_EXPLORE, belowM: 20000 },
    { key: 'groceries', label: 'Groceries', short: 'Groceries', icon: 'SHOP', color: '#7bd88f',
      row: ROW_EXPLORE, belowM: 20000 },
    { key: 'money', label: 'ATMs and banks', short: 'ATMs', icon: 'ATM', color: '#ffd166',
      row: ROW_EXPLORE, belowM: 20000 },
    { key: 'transit', label: 'Transit stops', short: 'Transit', icon: 'BUS', color: '#4dd0e1',
      row: ROW_EXPLORE, belowM: 20000 },
    { key: 'sights', label: 'Things to do', short: 'Sights', icon: 'SEE', color: '#f78fb3',
      row: ROW_EXPLORE, belowM: 20000 },
    { key: 'parks', label: 'Parks', short: 'Parks', icon: 'PARK', color: '#5cb85c',
      row: ROW_EXPLORE, belowM: 20000 },
    { key: 'hydrants', label: 'Fire hydrants', short: 'Hydrants', icon: 'HYD', color: '#ff3b30',
      row: ROW_STREET, belowM: STREET_BELOW_M, street: true },
    { key: 'lamps', label: 'Street lights', short: 'Lights', icon: 'LAMP', color: '#ffe45c',
      row: ROW_STREET, belowM: STREET_BELOW_M, street: true },
    { key: 'signals', label: 'Traffic lights', short: 'Signals', icon: 'SIG', color: '#2ee66b',
      row: ROW_STREET, belowM: STREET_BELOW_M, street: true },
    { key: 'signs', label: 'Stop, give way and speed signs', short: 'Signs', icon: 'SIGN',
      color: '#e056fd', row: ROW_STREET, belowM: STREET_BELOW_M, street: true },
    { key: 'drains', label: 'Storm drains', short: 'Drains', icon: 'DRN', color: '#3d9bff',
      row: ROW_STREET, belowM: STREET_BELOW_M, street: true },
    { key: 'covers', label: 'Maintenance covers', short: 'Covers', icon: 'MH', color: '#b0b8c0',
      row: ROW_STREET, belowM: STREET_BELOW_M, street: true },
    { key: 'chargers', label: 'EV chargers', short: 'EV', icon: 'EV', color: '#00e5ff',
      row: ROW_STREET, belowM: STREET_BELOW_M, street: true },
    { key: 'toilets', label: 'Public toilets', short: 'Toilets', icon: 'WC', color: '#d9a066',
      row: ROW_STREET, belowM: STREET_BELOW_M, street: true },
    { key: 'defibrillators', label: 'Defibrillators', short: 'AED', icon: 'AED', color: '#ff6fb5',
      row: ROW_STREET, belowM: STREET_BELOW_M, street: true }
  ];

  var CREDIT = 'Places: OpenStreetMap contributors (ODbL), via Overpass. Descriptions: ' +
    'Wikidata (CC0). Photos: Wikimedia Commons. Time zones: Open-Meteo. Street detections: ' +
    'Mapillary contributors (CC BY-SA 4.0), with a MAPILLARY_TOKEN.';
  var MAPILLARY_CREDIT = 'Mapillary contributors (CC BY-SA 4.0)';

  var KIND_NAMES = {
    fast_food: 'Fast food', guest_house: 'Guest house', charging_station: 'EV charger',
    bus_stop: 'Bus stop', tram_stop: 'Tram stop', station: 'Railway station',
    doctors: 'Doctor', atm: 'ATM', fuel: 'Fuel station', attraction: 'Attraction',
    // The street kinds, the same words as src/sda/places.py STREET_KINDS.
    fire_hydrant: 'Fire hydrant', street_lamp: 'Street light', traffic_signals: 'Traffic lights',
    stop_sign: 'Stop sign', give_way_sign: 'Give way sign', speed_sign: 'Speed limit sign',
    storm_drain: 'Storm drain', manhole: 'Maintenance cover', toilets: 'Public toilets',
    defibrillator: 'Defibrillator (AED)'
  };

  var SOURCE_NAMES = { osm: 'OSM tag', mapillary: 'Mapillary detection' };

  // Street tags worth a readable row, in card order; every tag also appears as mapped.
  var TAG_LABELS = [
    ['ref', 'Reference'], ['fire_hydrant:ref', 'Reference'],
    ['fire_hydrant:type', 'Hydrant type'], ['fire_hydrant:position', 'Position'],
    ['fire_hydrant:diameter', 'Diameter (mm)'], ['fire_hydrant:pressure', 'Pressure'],
    ['couplings', 'Couplings'], ['water_source', 'Water source'], ['flow_rate', 'Flow rate'],
    ['lamp_mount', 'Lamp mount'], ['light:method', 'Lamp'], ['lamp_type', 'Lamp'],
    ['light:count', 'Lamps'], ['light:colour', 'Light colour'], ['support', 'Mounted on'],
    ['traffic_signals', 'Signal type'], ['traffic_signals:direction', 'Faces traffic'],
    ['traffic_signals:sound', 'Sound signal'], ['traffic_signals:vibration', 'Vibration signal'],
    ['button_operated', 'Push button'], ['crossing', 'Crossing'],
    ['maxspeed', 'Speed limit'], ['traffic_sign', 'Sign code'], ['direction', 'Direction'],
    ['manhole', 'Cover type'], ['utility', 'Utility'], ['substance', 'Carries'],
    ['capacity', 'Charging points'], ['defibrillator:location', 'Where'],
    ['indoor', 'Indoors'], ['level', 'Floor'], ['access', 'Access'], ['fee', 'Fee'],
    ['charge', 'Charge'], ['unisex', 'Unisex'], ['changing_table', 'Changing table'],
    ['colour', 'Colour'], ['operator', 'Operator'], ['network', 'Network']
  ];

  var STYLE_CSS = [
    '.pl-row-title { font-size: 8px; letter-spacing: 1px; color: var(--hud-dim, #a5abb3);',
    '  margin: 4px 0 3px; text-transform: uppercase; }',
    '.pl-cats { display: grid; grid-template-columns: 1fr 1fr 1fr; gap: 3px; }',
    '.pl-cats.pl-cats-street { grid-template-columns: 1fr 1fr; }',
    '.pl-cat { background: none; border: 1px solid rgba(138,180,248,0.25); color: var(--hud-color, #8ab4f8);',
    '  font: inherit; font-size: 9px; padding: 3px 2px; cursor: pointer; border-radius: 2px;',
    '  white-space: nowrap; overflow: hidden; text-overflow: ellipsis; }',
    '.pl-cat.active { background: rgba(138,180,248,0.18); border-color: var(--hud-color, #8ab4f8); }',
    '.pl-tag { display: inline-block; font-size: 8px; font-weight: 700; padding: 0 3px; margin-right: 4px;',
    '  border-radius: 2px; color: #000; letter-spacing: 0.5px; }',
    '.pl-status { font-size: 9px; margin-top: 5px; line-height: 1.4; }',
    '.pl-list { margin-top: 4px; }',
    '.pl-item { display: block; width: 100%; text-align: left; background: none; border: 0;',
    '  border-bottom: 1px solid rgba(138,180,248,0.08); color: var(--hud-text, #8ab4f8); font: inherit;',
    '  font-size: 9px; padding: 3px 0; cursor: pointer; }',
    '.pl-item:hover { background: rgba(138,180,248,0.08); }',
    '.pl-item-kind { color: var(--hud-dim, #a5abb3); margin-left: 4px; }',
    '.pl-open { color: #5ee08a; } .pl-closed { color: #ff6b6b; }',
    '.pl-credit { font-size: 8px; opacity: 0.6; margin-top: 5px; line-height: 1.35; }',
    '.pl-card { position: fixed; right: 10px; top: 52px; z-index: 47; width: 300px; max-width: 92vw;',
    '  max-height: 76vh; overflow-y: auto; box-sizing: border-box; background: rgba(0,0,0,0.92);',
    '  border: 1px solid var(--hud-color, #8ab4f8); border-radius: 4px; padding: 8px 10px 9px;',
    '  font-family: Roboto, "Segoe UI", sans-serif; color: var(--hud-text, #8ab4f8); font-size: 10px; }',
    '.pl-card-head { display: flex; align-items: center; gap: 6px; }',
    '.pl-card-name { flex: 1; font-size: 13px; font-weight: 700; line-height: 1.25; }',
    '.pl-card-close { background: none; border: 1px solid rgba(138,180,248,0.3); color: inherit;',
    '  font: inherit; font-size: 9px; cursor: pointer; padding: 1px 6px; border-radius: 2px; }',
    '.pl-card-kind { color: var(--hud-dim, #a5abb3); margin: 2px 0 4px; }',
    '.pl-card-state { font-weight: 700; margin-bottom: 4px; }',
    '.pl-card-img { display: block; width: 100%; max-height: 170px; object-fit: cover; margin: 4px 0;',
    '  border-radius: 2px; }',
    '.pl-card-desc { margin: 3px 0 5px; line-height: 1.4; }',
    '.pl-card-row { display: flex; gap: 8px; padding: 2px 0; border-bottom: 1px solid rgba(138,180,248,0.06); }',
    '.pl-card-label { color: var(--hud-dim, #a5abb3); min-width: 72px; }',
    '.pl-card-value { flex: 1; word-break: break-word; }',
    '.pl-card a { color: var(--hud-color, #8ab4f8); }',
    '.pl-card-links { margin-top: 6px; display: flex; gap: 10px; flex-wrap: wrap; }',
    '.pl-card-foot { margin-top: 6px; font-size: 8px; color: var(--hud-dim, #a5abb3); line-height: 1.4; }',
    '.pl-card-sub { margin: 7px 0 2px; font-size: 8px; letter-spacing: 1px; text-transform: uppercase;',
    '  color: var(--hud-dim, #a5abb3); }',
    '.pl-card-tag .pl-card-label { min-width: 0; flex: 0 0 46%; word-break: break-all; }'
  ].join('\n');

  // ------------------------------------------------------------------ pure helpers

  function category(key) {
    for (var i = 0; i < CATEGORIES.length; i++) if (CATEGORIES[i].key === key) return CATEGORIES[i];
    return null;
  }

  function icon(key) {
    var c = category(key);
    return c ? c.icon : 'POI';
  }

  function visibleAt(cameraHeightM, key) {
    var c = category(key);
    return !!c && typeof cameraHeightM === 'number' && isFinite(cameraHeightM) &&
      cameraHeightM < c.belowM;
  }

  function kindName(kind) {
    var k = String(kind || '');
    if (KIND_NAMES[k]) return KIND_NAMES[k];
    k = k.replace(/_/g, ' ');
    return k ? k.charAt(0).toUpperCase() + k.slice(1) : 'Place';
  }

  function wheelchairText(v) {
    var w = String(v || '').toLowerCase();
    if (w === 'yes') return 'Accessible';
    if (w === 'limited') return 'Partly accessible';
    if (w === 'no') return 'Not accessible';
    return String(v || '');
  }

  function cardRows(place, nowOpen) {
    var p = place || {};
    var rows = [];
    if (p.hours) {
      var hours = String(p.hours);
      if (nowOpen === true) hours = 'Open now (' + hours + ')';
      else if (nowOpen === false) hours = 'Closed now (' + hours + ')';
      rows.push(['Hours', hours]);
    }
    if (p.phone) rows.push(['Phone', String(p.phone)]);
    if (p.website) rows.push(['Website', String(p.website)]);
    if (p.cuisine) rows.push(['Cuisine', String(p.cuisine)]);
    if (p.address) rows.push(['Address', String(p.address)]);
    if (p.wheelchair) rows.push(['Wheelchair', wheelchairText(p.wheelchair)]);
    return rows;
  }

  function sourceName(source) {
    return SOURCE_NAMES[String(source || 'osm')] || String(source);
  }

  // "2023-08-14T07:42:05Z" -> "2023-08-14"; anything else -> "".
  function seenDate(iso) {
    var m = /^(\d{4}-\d{2}-\d{2})T/.exec(String(iso || ''));
    return m ? m[1] : '';
  }

  // When Mapillary's photos showed a point: its own dates for a detection, the
  // merged detections' dates for an OSM point also seen by Mapillary.
  function seenRows(place) {
    var p = place || {};
    var rows = [];
    if (p.source === 'mapillary') {
      if (seenDate(p.first_seen)) rows.push(['First seen', seenDate(p.first_seen)]);
      if (seenDate(p.last_seen)) rows.push(['Last seen', seenDate(p.last_seen)]);
      if (p.detected_as) rows.push(['Detected as', String(p.detected_as)]);
      var faces = Number(p.faces_deg);
      if (p.faces_deg != null && isFinite(faces)) rows.push(['Faces', Math.round(faces) + ' deg']);
      return rows;
    }
    var a = p.also_seen;
    if (a && typeof a === 'object') {
      var parts = [];
      if (seenDate(a.first_seen)) parts.push('first seen ' + seenDate(a.first_seen));
      if (seenDate(a.last_seen)) parts.push('last seen ' + seenDate(a.last_seen));
      var n = Number(a.detections) || 1;
      parts.push(n === 1 ? '1 detection' : n + ' detections');
      rows.push(['Also seen by Mapillary', parts.join(', ')]);
    }
    return rows;
  }

  function tagText(v) { return String(v).replace(/;/g, ', '); }

  // Readable rows for the tags a street point carries; sockets become one row.
  function tagRows(tags) {
    var t = tags || {};
    var rows = [];
    var seen = {};
    TAG_LABELS.forEach(function (pair) {
      var v = t[pair[0]];
      if (v == null || String(v).trim() === '' || seen[pair[1]]) return;
      seen[pair[1]] = true;
      rows.push([pair[1], tagText(v)]);
    });
    var sockets = Object.keys(t).filter(function (k) { return /^socket:[^:]+$/.test(k); })
      .sort().map(function (k) {
        var n = String(t[k]);
        return k.slice(7).replace(/_/g, ' ') + (/^\d+$/.test(n) ? ' x' + n : ' (' + n + ')');
      });
    if (sockets.length) rows.push(['Sockets', sockets.join(', ')]);
    return rows;
  }

  // Every OSM tag as mapped, sorted by key.
  function osmTagRows(tags) {
    var t = tags || {};
    return Object.keys(t).sort().map(function (k) { return [k, String(t[k])]; });
  }

  function round4(x) { return Math.round(x * 1e4) / 1e4; }

  // The box to ask for around a ground point: centred on a grid (0.03 degrees for
  // Explore nearby, 0.02 for street infrastructure) so nearby views share a box.
  function boxAround(lat, lon, halfDeg, stepDeg) {
    var half = halfDeg || BOX_HALF_DEG;
    var step = stepDeg || BOX_STEP_DEG;
    var clat = Math.round(lat / step) * step;
    var clon = Math.round(lon / step) * step;
    var west = clon - half;
    var east = clon + half;
    if (west < -180) west += 360;   // east < west: the server splits it at the antimeridian
    if (east > 180) east -= 360;
    return {
      key: round4(clat) + ',' + round4(clon),
      south: round4(Math.max(-90, clat - half)),
      north: round4(Math.min(90, clat + half)),
      west: round4(west), east: round4(east)
    };
  }

  function placesUrl(base, key, box, offsetMin) {
    return (base || '') + '/api/places?category=' + encodeURIComponent(key) +
      '&south=' + box.south + '&west=' + box.west + '&north=' + box.north +
      '&east=' + box.east +
      (typeof offsetMin === 'number' && isFinite(offsetMin) ? '&utc_offset_min=' + offsetMin : '');
  }

  function zoneUrl(lat, lon) {
    return METEO + '?latitude=' + lat.toFixed(2) + '&longitude=' + lon.toFixed(2) +
      '&current=is_day&timezone=auto&forecast_days=1';
  }

  function validQid(q) { return typeof q === 'string' && /^Q[1-9]\d{0,11}$/.test(q); }

  function wikidataUrl(qid) {
    return WIKIDATA_API + '?action=wbgetentities&ids=' + qid +
      '&props=descriptions%7Cclaims&languages=en&format=json&origin=*';
  }

  function commonsFile(name) { return String(name).replace(/ /g, '_'); }

  function commonsImageUrl(name, width) {
    return COMMONS + 'Special:FilePath/' + encodeURIComponent(commonsFile(name)) +
      '?width=' + (width || 480);
  }

  // The English description and the P18 image file name of a wbgetentities answer.
  function readWikidata(body, qid) {
    var ent = body && body.entities && body.entities[qid];
    if (!ent || ent.missing !== undefined) return null;
    var desc = ent.descriptions && ent.descriptions.en ? String(ent.descriptions.en.value || '') : '';
    var image = '';
    var p18 = ent.claims && ent.claims.P18;
    if (p18 && p18.length && p18[0].mainsnak && p18[0].mainsnak.datavalue) {
      image = String(p18[0].mainsnak.datavalue.value || '');
    }
    return { description: desc, image: image };
  }

  function osmUrl(id) {
    var m = /^(node|way|relation)\/(\d+)$/.exec(String(id || ''));
    return m ? 'https://www.openstreetmap.org/' + m[1] + '/' + m[2] : '';
  }

  function safeLink(url) {
    var u = String(url || '').trim();
    if (/^www\./i.test(u)) u = 'https://' + u;
    return /^https?:\/\/[^\s]+$/i.test(u) ? u : '';
  }

  function distanceKm(lat1, lon1, lat2, lon2) {
    var d2r = Math.PI / 180;
    var dlat = (lat2 - lat1) * d2r;
    var dlon = (lon2 - lon1) * d2r;
    var a = Math.sin(dlat / 2) * Math.sin(dlat / 2) + Math.cos(lat1 * d2r) * Math.cos(lat2 * d2r) *
      Math.sin(dlon / 2) * Math.sin(dlon / 2);
    return 6371.0088 * 2 * Math.atan2(Math.sqrt(a), Math.sqrt(1 - a));
  }

  function fmtKm(km) {
    return km < 1 ? Math.round(km * 1000) + ' m' : (Math.round(km * 10) / 10) + ' km';
  }

  // ------------------------------------------------------------------ module

  var current = null;

  function createModule(ctx) {
    var C = global.Cesium;
    var doc = global.document;
    var viewer = ctx.viewer;
    var scene = viewer.scene;
    var camera = viewer.camera;
    var base = typeof ctx.api === 'string' ? ctx.api : '';
    // m is also the Explore nearby layer: ds, boxes, byId, loading and gen. Each street
    // layer in m.street has the same fields (see streetLayer).
    var m = { cat: null, gen: 0, ds: null, boxes: [], byId: {}, loading: null, status: '',
      zones: {}, wiki: {}, card: null, cardPlace: null, lastTarget: null, error: '',
      zoneKnown: null, zoneLabel: '', street: {} };
    var ui = {};
    var unhook = [];

    function el(tag, cls, text) {
      var e = doc.createElement(tag);
      if (cls) e.className = cls;
      if (text != null) e.textContent = text;
      return e;
    }

    function intel(text) {
      if (typeof ctx.addIntelItem === 'function') {
        try { ctx.addIntelItem(text); } catch (err) { /* the feed is optional */ }
      }
    }

    function setStatus(text) {
      m.status = text || '';
      if (ui.status) ui.status.textContent = m.status;
    }

    function injectStyle() {
      if (!doc.head || (doc.getElementById && doc.getElementById(STYLE_ID))) return;
      var style = doc.createElement('style');
      style.id = STYLE_ID;
      style.textContent = STYLE_CSS;
      doc.head.appendChild(style);
    }

    function tag(c) {
      var t = el('span', 'pl-tag', c.icon);
      t.style.background = c.color;
      return t;
    }

    function buildPanel() {
      if (!ctx.mount || typeof ctx.mount.appendChild !== 'function') return;
      injectStyle();
      var root = el('div', 'panel');
      root.appendChild(el('h3', null, PANEL_TITLE));
      var body = el('div', 'panel-body');
      var rows = [];
      CATEGORIES.forEach(function (c) { if (rows.indexOf(c.row) < 0) rows.push(c.row); });
      ui.buttons = {};
      rows.forEach(function (row) {
        if (rows.length > 1) body.appendChild(el('div', 'pl-row-title', row));
        var grid = el('div', row === ROW_STREET ? 'pl-cats pl-cats-street' : 'pl-cats');
        CATEGORIES.forEach(function (c) {
          if (c.row !== row) return;
          var b = el('button', 'pl-cat');
          b.setAttribute('type', 'button');
          b.setAttribute('title', c.label);
          b.setAttribute('data-category', c.key);
          b.appendChild(tag(c));
          b.appendChild(el('span', null, c.short));
          b.addEventListener('click', function () {
            if (c.street) toggle(c.key);
            else choose(m.cat === c.key ? null : c.key);
          });
          ui.buttons[c.key] = b;
          grid.appendChild(b);
        });
        body.appendChild(grid);
        if (row === ROW_STREET) {
          ui.streetStatus = el('div', 'pl-status', 'Turn on any number of these, then zoom in on a street.');
          body.appendChild(ui.streetStatus);
        }
      });
      ui.status = el('div', 'pl-status', 'Choose a category, then zoom in on a town.');
      body.appendChild(ui.status);
      ui.list = el('div', 'pl-list');
      body.appendChild(ui.list);
      body.appendChild(el('div', 'pl-credit', CREDIT));
      root.appendChild(body);
      ctx.mount.appendChild(root);
      ui.root = root;
    }

    function markButtons() {
      Object.keys(ui.buttons || {}).forEach(function (k) {
        ui.buttons[k].classList.toggle('active', k === m.cat || !!m.street[k]);
      });
    }

    // -------- where the camera is

    function cameraHeight() {
      var c = camera.positionCartographic;
      if (!c || typeof c.height !== 'number') return NaN;
      var ground = 0;
      try {
        if (scene.globe && typeof scene.globe.getHeight === 'function') {
          var g = scene.globe.getHeight(c);
          if (typeof g === 'number' && isFinite(g)) ground = g;
        }
      } catch (err) { ground = 0; }
      return c.height - ground;
    }

    function viewTarget() {
      var cv = scene.canvas;
      if (cv && typeof camera.pickEllipsoid === 'function' && C.Cartesian2) {
        try {
          var hit = camera.pickEllipsoid(new C.Cartesian2((cv.clientWidth || cv.width) / 2,
            (cv.clientHeight || cv.height) / 2));
          if (hit) {
            var g = C.Cartographic.fromCartesian(hit);
            if (g) return { lat: g.latitude * R2D, lon: g.longitude * R2D };
          }
        } catch (err) { /* fall through to the point under the camera */ }
      }
      var c = camera.positionCartographic;
      return c ? { lat: c.latitude * R2D, lon: c.longitude * R2D } : null;
    }

    // -------- the local time zone, for "open now"

    function zoneOffset(lat, lon) {
      var key = (Math.round(lat / ZONE_STEP_DEG) * ZONE_STEP_DEG).toFixed(1) + ',' +
        (Math.round(lon / ZONE_STEP_DEG) * ZONE_STEP_DEG).toFixed(1);
      if (Object.prototype.hasOwnProperty.call(m.zones, key)) return Promise.resolve(m.zones[key]);
      return global.fetch(zoneUrl(lat, lon)).then(function (resp) {
        if (!resp.ok) return null;
        return resp.json().then(function (j) {
          var s = j && j.utc_offset_seconds;
          var min = typeof s === 'number' && isFinite(s) ? Math.round(s / 60) : null;
          if (min !== null) m.zones[key] = min;
          return min;
        });
      }).catch(function () { return null; });
    }

    // -------- markers

    function ensureSource(L) {
      L = L || m;
      if (L.ds) return L.ds;
      L.ds = new C.CustomDataSource(L === m ? 'sda-places' : 'sda-street-' + L.key);
      viewer.dataSources.add(L.ds);
      return L.ds;
    }

    function streetRows(p) {
      if (p.source === 'mapillary') {
        return seenRows(p).concat([
          ['Source', sourceName(p.source) + ' (Mapillary contributors, CC BY-SA 4.0)'],
          ['Mapillary ID', String(p.id).replace(/^mapillary\//, '')]]);
      }
      return cardRows(p, p.open_now).concat(tagRows(p.tags)).concat(seenRows(p)).concat([
        ['Source', sourceName(p.source) + ' (OpenStreetMap contributors, ODbL)'],
        ['OSM ID', String(p.id)]]);
    }

    function streetEntity(L, p, c) {
      var clamp = C.HeightReference ? C.HeightReference.CLAMP_TO_GROUND : undefined;
      var name = String(p.name || kindName(p.kind));
      var e = L.ds.entities.add({
        id: 'street-' + p.id,
        name: name,
        position: C.Cartesian3.fromDegrees(Number(p.lon), Number(p.lat), 0),
        point: {
          pixelSize: 7,
          color: C.Color.fromCssColorString(c.color),
          // A white ring marks a Mapillary detection, a black one an OSM point.
          outlineColor: p.source === 'mapillary' ? C.Color.WHITE : C.Color.BLACK,
          outlineWidth: p.source === 'mapillary' ? 2 : 1,
          heightReference: clamp,
          disableDepthTestDistance: Number.POSITIVE_INFINITY
        },
        properties: { type: 'Street: ' + kindName(p.kind), detail_rows: streetRows(p) }
      });
      e.sdaPick = function () { openCard(p); };
      return e;
    }

    function placeEntity(L, p, c) {
      var lon = Number(p.lon);
      var lat = Number(p.lat);
      if (!isFinite(lon) || !isFinite(lat)) return null;
      if (c.street) return streetEntity(L, p, c);
      var clamp = C.HeightReference ? C.HeightReference.CLAMP_TO_GROUND : undefined;
      var name = String(p.name || kindName(p.kind));
      var label = {
        text: name,
        font: '11px Roboto, "Segoe UI", sans-serif',
        fillColor: C.Color.WHITE,
        showBackground: true,
        backgroundColor: C.Color.BLACK.withAlpha(0.65),
        pixelOffset: new C.Cartesian2(0, -14),
        heightReference: clamp,
        disableDepthTestDistance: Number.POSITIVE_INFINITY
      };
      if (C.DistanceDisplayCondition) {
        label.distanceDisplayCondition = new C.DistanceDisplayCondition(0, LABEL_BELOW_M);
      }
      var e = L.ds.entities.add({
        id: 'place-' + p.id,
        name: name,
        position: C.Cartesian3.fromDegrees(lon, lat, 0),
        point: {
          pixelSize: 10,
          color: C.Color.fromCssColorString(c.color),
          outlineColor: C.Color.BLACK,
          outlineWidth: 1.5,
          heightReference: clamp,
          disableDepthTestDistance: Number.POSITIVE_INFINITY
        },
        label: label,
        properties: {
          type: 'Place: ' + kindName(p.kind),
          detail_rows: cardRows(p, p.open_now).concat([
            ['Category', c.label], ['OSM ID', String(p.id)],
            ['Source', 'OpenStreetMap contributors (ODbL)']])
        }
      });
      // The page's click handler calls sdaPick before its generic entity card.
      e.sdaPick = function () { openCard(p); };
      return e;
    }

    function clearMarkers(L) {
      L = L || m;
      if (L.ds) L.ds.entities.removeAll();
      L.boxes = [];
      L.byId = {};
    }

    function addBox(L, key, list, c) {
      var ids = [];
      (list || []).forEach(function (p) {
        if (!p || p.id == null) return;
        var id = String(p.id);
        if (!L.byId[id]) {
          if (!placeEntity(L, p, c)) return;
          L.byId[id] = { place: p, refs: 0 };
        }
        L.byId[id].refs += 1;
        ids.push(id);
      });
      L.boxes.push({ key: key, ids: ids });
      var keep = c.street ? STREET_KEEP_BOXES : KEEP_BOXES;
      while (L.boxes.length > keep) dropBox(L, L.boxes.shift(), c);
    }

    function dropBox(L, box, c) {
      var prefix = c && c.street ? 'street-' : 'place-';
      box.ids.forEach(function (id) {
        var held = L.byId[id];
        if (!held) return;
        held.refs -= 1;
        if (held.refs > 0) return;
        delete L.byId[id];
        var e = L.ds.entities.getById(prefix + id);
        if (e) L.ds.entities.remove(e);
      });
    }

    function hasBox(L, key) {
      for (var i = 0; i < L.boxes.length; i++) if (L.boxes[i].key === key) return true;
      return false;
    }

    function placeCount(L) { return Object.keys((L || m).byId).length; }

    // -------- the list beside the map

    function openText(p) {
      if (p.open_now === true) return { text: 'Open', cls: 'pl-open' };
      if (p.open_now === false) return { text: 'Closed', cls: 'pl-closed' };
      return null;
    }

    function flyTo(p) {
      try {
        camera.flyTo({ destination: C.Cartesian3.fromDegrees(Number(p.lon), Number(p.lat), 1200),
          duration: 1.4 });
      } catch (err) { /* keep the card */ }
    }

    function renderList() {
      if (!ui.list) return;
      ui.list.replaceChildren();
      var c = category(m.cat);
      var t = m.lastTarget;
      if (!c || !t || (m.ds && m.ds.show === false)) return;
      var near = Object.keys(m.byId).map(function (id) {
        var p = m.byId[id].place;
        return { p: p, km: distanceKm(t.lat, t.lon, Number(p.lat), Number(p.lon)) };
      });
      near.sort(function (a, b) { return a.km - b.km; });
      near.slice(0, LIST_MAX).forEach(function (row) {
        var b = el('button', 'pl-item');
        b.setAttribute('type', 'button');
        b.appendChild(tag(c));
        b.appendChild(el('span', null, String(row.p.name || kindName(row.p.kind))));
        b.appendChild(el('span', 'pl-item-kind', kindName(row.p.kind) + ', ' + fmtKm(row.km)));
        var o = openText(row.p);
        if (o) {
          b.appendChild(el('span', null, ' '));
          b.appendChild(el('span', o.cls, o.text));
        }
        b.addEventListener('click', function () { flyTo(row.p); openCard(row.p); });
        ui.list.appendChild(b);
      });
    }

    // -------- the place card

    function closeCard() {
      if (m.card && m.card.parentNode) m.card.parentNode.removeChild(m.card);
      m.card = null;
      m.cardPlace = null;
    }

    function link(parent, href, text) {
      var a = el('a', null, text);
      a.setAttribute('href', href);
      a.setAttribute('target', '_blank');
      a.setAttribute('rel', 'noopener noreferrer');
      parent.appendChild(a);
      return a;
    }

    function cardRow(parent, label, value, href, cls) {
      var r = el('div', 'pl-card-row' + (cls ? ' ' + cls : ''));
      r.appendChild(el('span', 'pl-card-label', label));
      var v = el('span', 'pl-card-value');
      var target = safeLink(href);
      if (target) link(v, target, value);
      else v.textContent = value;
      r.appendChild(v);
      parent.appendChild(r);
    }

    function addWikidata(card, p) {
      var qid = p.wikidata;
      if (!validQid(qid)) return Promise.resolve(null);
      var slot = el('div', 'pl-card-wiki');
      card.insertBefore(slot, card.rowsEl);
      var cached = m.wiki[qid];
      var got = cached ? Promise.resolve(cached) : global.fetch(wikidataUrl(qid)).then(function (resp) {
        if (!resp.ok) return null;
        return resp.json().then(function (body) {
          var w = readWikidata(body, qid);
          if (w) m.wiki[qid] = w;
          return w;
        });
      }).catch(function () { return null; });
      return got.then(function (w) {
        if (m.card !== card) return null;
        if (!w) {
          slot.appendChild(el('div', 'pl-card-foot', 'The Wikidata description did not load.'));
          return null;
        }
        if (w.image) {
          var img = el('img', 'pl-card-img');
          img.setAttribute('src', commonsImageUrl(w.image, 480));
          img.setAttribute('alt', String(p.name || '') + ' (Wikimedia Commons)');
          img.setAttribute('loading', 'lazy');
          slot.appendChild(img);
        }
        if (w.description) {
          var d = w.description.charAt(0).toUpperCase() + w.description.slice(1);
          slot.appendChild(el('div', 'pl-card-desc', d));
        }
        var credits = [];
        if (w.description) credits.push('Description: Wikidata (CC0)');
        if (w.image) credits.push('photo: Wikimedia Commons');
        if (credits.length) {
          var foot = el('div', 'pl-card-foot');
          foot.appendChild(el('span', null, credits.join(', ') + '. '));
          if (w.image) link(foot, COMMONS + 'File:' + encodeURIComponent(commonsFile(w.image)),
            'Photo author and licence');
          slot.appendChild(foot);
        }
        return w;
      });
    }

    function openCard(place) {
      var p = place || {};
      var c = category(p.category) || category(m.cat) ||
        { label: 'Places', icon: 'POI', color: '#ffb000' };
      closeCard();
      injectStyle();
      var card = el('div', 'pl-card');
      card.setAttribute('role', 'dialog');
      var head = el('div', 'pl-card-head');
      head.appendChild(tag(c));
      head.appendChild(el('span', 'pl-card-name', String(p.name || kindName(p.kind))));
      var close = el('button', 'pl-card-close', 'X');
      close.setAttribute('type', 'button');
      close.setAttribute('title', 'Close');
      close.addEventListener('click', closeCard);
      head.appendChild(close);
      card.appendChild(head);
      var mly = p.source === 'mapillary';
      card.appendChild(el('div', 'pl-card-kind', c.street
        ? kindName(p.kind) + '. Source: ' + sourceName(p.source) +
          (p.also_seen ? ', also seen by Mapillary' : '')
        : kindName(p.kind) + ', ' + c.label.toLowerCase()));
      var o = openText(p);
      if (o) card.appendChild(el('div', 'pl-card-state ' + o.cls, o.text + ' now'));
      var rows = el('div', 'pl-card-rows');
      card.rowsEl = rows;
      cardRows(p, p.open_now).forEach(function (r) {
        cardRow(rows, r[0], r[1], r[0] === 'Website' ? p.website : null);
      });
      if (c.street) {
        tagRows(p.tags).forEach(function (r) { cardRow(rows, r[0], r[1], null); });
        seenRows(p).forEach(function (r) { cardRow(rows, r[0], r[1], null); });
        var all = osmTagRows(p.tags);
        if (all.length) {
          rows.appendChild(el('div', 'pl-card-sub', 'OSM tags (' + all.length + ')'));
          all.forEach(function (r) { cardRow(rows, r[0], r[1], null, 'pl-card-tag'); });
        }
      }
      card.appendChild(rows);
      var links = el('div', 'pl-card-links');
      var osm = osmUrl(p.id);
      if (osm) link(links, osm, 'On OpenStreetMap');
      var mlyPage = mly ? safeLink(p.page_url) : '';
      if (mlyPage) link(links, mlyPage, 'On Mapillary');
      if (validQid(p.wikidata)) link(links, 'https://www.wikidata.org/wiki/' + p.wikidata, 'Wikidata');
      card.appendChild(links);
      var notes = [mly ? 'Data: ' + MAPILLARY_CREDIT + ', detected by computer vision in ' +
        'street-level photos.' : 'Data: OpenStreetMap contributors (ODbL).'];
      if (p.also_seen) notes.push('Also seen: ' + MAPILLARY_CREDIT + '.');
      if (p.hours && p.open_now == null) {
        notes.push(m.zoneKnown === false
          ? 'Open now is not shown: the local time zone did not load.'
          : 'Open now is not shown: these hours are not in a form this card reads.');
      } else if (p.hours && m.zoneLabel) {
        notes.push('Hours read in local time, ' + m.zoneLabel + '.');
      }
      card.appendChild(el('div', 'pl-card-foot', notes.join(' ')));
      (doc.body || ctx.mount).appendChild(card);
      m.card = card;
      m.cardPlace = p;
      intel((c.street ? 'Street: ' : 'Place: ') + String(p.name || kindName(p.kind)));
      return addWikidata(card, p);
    }

    // -------- loading

    // -------- street layers

    function streetLayer(c) {
      return { key: c.key, c: c, ds: null, boxes: [], byId: {}, loading: null, gen: 0,
        status: '', error: '', counted: false, note: '' };
    }

    function streetKeys() {
      return CATEGORIES.filter(function (c) { return !!m.street[c.key]; })
        .map(function (c) { return c.key; });
    }

    function renderStreetStatus() {
      var keys = streetKeys();
      var parts = [];
      var notes = [];
      var any = false;
      keys.forEach(function (k) {
        var L = m.street[k];
        if (L.status && parts.indexOf(L.status) < 0) parts.push(L.status);
        // The Mapillary sentence (no token, or it failed) once, however many layers say it.
        if (L.note && notes.indexOf(L.note) < 0) notes.push(L.note);
        if (L.counted && placeCount(L) > 0) any = true;
      });
      var text = keys.length ? parts.join(' ') + (any ? ' Click a point for its OSM tags.' : '') +
        (notes.length ? ' ' + notes.join(' ') : '')
        : 'Turn on any number of these, then zoom in on a street.';
      if (ui.streetStatus) ui.streetStatus.textContent = text;
      m.streetStatus = text;
    }

    function streetReport(L) {
      return function (text, counted) {
        L.status = text || '';
        L.counted = !!counted;
        renderStreetStatus();
      };
    }

    function toggle(key, on) {
      var c = category(key);
      if (!c || !c.street) return Promise.resolve(null);
      var L = m.street[key];
      var want = on === undefined ? !L : !!on;
      if (!want) {
        if (L) {
          L.gen += 1;
          if (L.ds) { try { viewer.dataSources.remove(L.ds, true); } catch (err) { /* gone */ } }
          delete m.street[key];
        }
        markButtons();
        renderStreetStatus();
        if (scene.requestRender) scene.requestRender();
        return Promise.resolve(null);
      }
      if (!L) L = m.street[key] = streetLayer(c);
      markButtons();
      return refreshLayer(L, c, streetReport(L));
    }

    function streetOff() {
      Object.keys(m.street).forEach(function (k) { toggle(k, false); });
    }

    // -------- loading, for the Explore layer (L = m) and each street layer

    function refreshLayer(L, c, report) {
      var explore = L === m;
      ensureSource(L);
      var h = cameraHeight();
      if (!visibleAt(h, c.key)) {
        L.ds.show = false;
        if (explore) renderList();
        report(explore ? c.label + ' appear below ' + Math.round(c.belowM / 1000) +
          ' km. Zoom in on a town to explore.'
          : 'Street infrastructure appears below ' + Math.round(c.belowM / 1000) +
          ' km. Zoom in on a street.');
        return Promise.resolve(null);
      }
      L.ds.show = true;
      var target = viewTarget();
      if (!target) return Promise.resolve(null);
      if (explore) m.lastTarget = target;
      var box = c.street ? boxAround(target.lat, target.lon, STREET_BOX_HALF_DEG, STREET_BOX_STEP_DEG)
        : boxAround(target.lat, target.lon);
      if (hasBox(L, box.key) || L.loading === box.key) {
        if (explore) renderList();
        return Promise.resolve(null);
      }
      if (ctx.isStatic) {
        report(explore ? 'Explore nearby needs the live server.'
          : 'Street infrastructure needs the live server.');
        return Promise.resolve(null);
      }
      L.loading = box.key;
      var gen = L.gen;
      report('Looking for ' + c.label.toLowerCase() + '...');
      return zoneOffset(target.lat, target.lon).then(function (offset) {
        if (gen !== L.gen) return null;
        m.zoneKnown = offset !== null && offset !== undefined;
        return global.fetch(placesUrl(base, c.key, box, offset)).then(function (resp) {
          return resp.json().then(function (body) {
            if (!resp.ok) return { error: (body && body.detail) || 'The places request failed.' };
            return body;
          });
        });
      }).then(function (data) {
        if (gen !== L.gen || !data) return null;
        L.loading = null;
        var list = Array.isArray(data.places) ? data.places : [];
        m.zoneLabel = data.hours_zone || '';
        if (!explore) {
          // Mapillary's sentence; and Overpass's, when only Mapillary's points came back.
          L.note = [list.length && data.error ? String(data.error) : '',
            data.mapillary_note ? String(data.mapillary_note) : ''].filter(Boolean).join(' ');
        }
        if (data.error && !list.length) {
          L.error = String(data.error);
          report(L.error);
          intel(L.error);
          return null;
        }
        L.error = '';
        addBox(L, box.key, list, c);
        if (explore) renderList();
        var n = placeCount(L);
        var first = data.truncated ? ' (the first ' + (data.limit || 500) + ' of a dense area)' : '';
        if (explore) {
          report(n ? n + ' ' + c.label.toLowerCase() + ' near the view' + first +
            '. Click one for its card.'
            : 'No ' + c.label.toLowerCase() + ' mapped in OpenStreetMap near the view.');
        } else {
          report(n ? n + ' ' + c.label.toLowerCase() + first + mapillaryText(L) + '.'
            : 'No ' + c.label.toLowerCase() + ' mapped in OpenStreetMap near the view.', n > 0);
        }
        if (scene.requestRender) scene.requestRender();
        return n;
      }).catch(function () {
        if (gen !== L.gen) return null;
        L.loading = null;
        report('Places did not load (no answer from this server).');
        return null;
      });
    }

    // ", 2 from Mapillary detections, 3 also seen by Mapillary" over the points drawn.
    function mapillaryText(L) {
      var own = 0;
      var also = 0;
      Object.keys(L.byId).forEach(function (id) {
        var p = L.byId[id].place;
        if (p.source === 'mapillary') own += 1;
        else if (p.also_seen) also += 1;
      });
      var parts = [];
      if (own) parts.push(own + ' from Mapillary detections');
      if (also) parts.push(also + ' also seen by Mapillary');
      return parts.length ? ' (' + parts.join(', ') + ')' : '';
    }

    function refreshExplore() {
      var c = category(m.cat);
      if (!c) return Promise.resolve(null);
      return refreshLayer(m, c, setStatus);
    }

    function refresh() {
      var jobs = streetKeys().map(function (k) {
        var L = m.street[k];
        return refreshLayer(L, L.c, streetReport(L));
      });
      return Promise.all([refreshExplore()].concat(jobs)).then(function (r) { return r[0]; });
    }

    function choose(key) {
      var c = key ? category(key) : null;
      if (c && c.street) return toggle(c.key, true);
      m.gen += 1;
      m.loading = null;
      m.cat = c ? c.key : null;
      clearMarkers();
      markButtons();
      if (!c) {
        if (m.ds) m.ds.show = false;
        if (ui.list) ui.list.replaceChildren();
        setStatus('Choose a category, then zoom in on a town.');
        return Promise.resolve(null);
      }
      return refreshExplore();
    }

    function off() {
      streetOff();
      return choose(null);
    }

    function onMoveEnd() { if (m.cat || streetKeys().length) refresh(); }

    function destroy() {
      unhook.forEach(function (fn) { try { fn(); } catch (err) { /* gone */ } });
      closeCard();
      streetOff();
      if (m.ds) { try { viewer.dataSources.remove(m.ds, true); } catch (err) { /* gone */ } }
      if (ui.root && ui.root.parentNode) ui.root.parentNode.removeChild(ui.root);
    }

    buildPanel();
    if (camera.moveEnd && typeof camera.moveEnd.addEventListener === 'function') {
      unhook.push(camera.moveEnd.addEventListener(onMoveEnd));
    }

    return { m: m, choose: choose, toggle: toggle, off: off, refresh: refresh, openCard: openCard,
      closeCard: closeCard, destroy: destroy, streetKeys: streetKeys };
  }

  function init(ctx) {
    if (!ctx || !ctx.viewer || !ctx.viewer.scene || !global.Cesium) return false;
    if (current) { current.destroy(); current = null; }
    current = createModule(ctx);
    return true;
  }

  global.SDAPlaces = {
    init: init,
    setEnabled: function (on) {
      if (!current) return Promise.resolve(null);
      if (!on) return current.off();
      return current.m.cat || current.streetKeys().length ? current.refresh()
        : current.choose('food');
    },
    choose: function (key) { return current ? current.choose(key) : Promise.resolve(null); },
    toggle: function (key, on) { return current ? current.toggle(key, on) : Promise.resolve(null); },
    refresh: function () { return current ? current.refresh() : Promise.resolve(null); },
    openCard: function (p) { return current ? current.openCard(p) : Promise.resolve(null); },
    closeCard: function () { if (current) current.closeCard(); },
    state: function () {
      if (!current) {
        return { category: null, places: 0, status: '', card: null, shown: false, street: {},
          streetStatus: '' };
      }
      var m = current.m;
      var street = {};
      current.streetKeys().forEach(function (k) {
        var L = m.street[k];
        street[k] = { points: Object.keys(L.byId).length, shown: !!(L.ds && L.ds.show) };
      });
      return { category: m.cat, places: Object.keys(m.byId).length, status: m.status,
        card: m.cardPlace ? m.cardPlace.id : null, shown: !!(m.ds && m.ds.show), street: street,
        streetStatus: m.streetStatus || '' };
    },
    icon: icon,
    cardRows: cardRows,
    tagRows: tagRows,
    seenRows: seenRows,
    osmTagRows: osmTagRows,
    sourceName: sourceName,
    visibleAt: visibleAt,
    boxAround: boxAround,
    placesUrl: placesUrl,
    zoneUrl: zoneUrl,
    wikidataUrl: wikidataUrl,
    commonsImageUrl: commonsImageUrl,
    readWikidata: readWikidata,
    kindName: kindName,
    osmUrl: osmUrl,
    safeLink: safeLink,
    CATEGORIES: CATEGORIES,
    CREDIT: CREDIT
  };
})(typeof window !== 'undefined' ? window : this);
