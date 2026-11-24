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
// New categories are one CATEGORIES entry here (key, label, icon, colour, row,
// belowM) and one entry in src/sda/places.py CATEGORIES; a new row title makes
// a new row of buttons in the panel.
//
//   SDAPlaces.icon(category)          -> short text label ('EAT'), never an emoji
//   SDAPlaces.cardRows(place, nowOpen) -> [[label, value], ...]
//   SDAPlaces.choose(category | null)  -> Promise (the category shown, or none)
//   SDAPlaces.openCard(place)          (the card for one place)
(function (global) {
  'use strict';

  var PANEL_TITLE = 'Explore nearby';
  var ROW_EXPLORE = 'Explore nearby';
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
      row: ROW_EXPLORE, belowM: 20000 }
  ];

  var CREDIT = 'Places: OpenStreetMap contributors (ODbL), via Overpass. Descriptions: ' +
    'Wikidata (CC0). Photos: Wikimedia Commons. Time zones: Open-Meteo.';

  var KIND_NAMES = {
    fast_food: 'Fast food', guest_house: 'Guest house', charging_station: 'Charging station',
    bus_stop: 'Bus stop', tram_stop: 'Tram stop', station: 'Railway station',
    doctors: 'Doctor', atm: 'ATM', fuel: 'Fuel station', attraction: 'Attraction'
  };

  var STYLE_CSS = [
    '.pl-row-title { font-size: 8px; letter-spacing: 1px; color: var(--hud-dim, #7a5500);',
    '  margin: 4px 0 3px; text-transform: uppercase; }',
    '.pl-cats { display: grid; grid-template-columns: 1fr 1fr 1fr; gap: 3px; }',
    '.pl-cat { background: none; border: 1px solid rgba(255,176,0,0.25); color: var(--hud-color, #ffb000);',
    '  font: inherit; font-size: 9px; padding: 3px 2px; cursor: pointer; border-radius: 2px;',
    '  white-space: nowrap; overflow: hidden; text-overflow: ellipsis; }',
    '.pl-cat.active { background: rgba(255,176,0,0.18); border-color: var(--hud-color, #ffb000); }',
    '.pl-tag { display: inline-block; font-size: 8px; font-weight: 700; padding: 0 3px; margin-right: 4px;',
    '  border-radius: 2px; color: #000; letter-spacing: 0.5px; }',
    '.pl-status { font-size: 9px; margin-top: 5px; line-height: 1.4; }',
    '.pl-list { margin-top: 4px; }',
    '.pl-item { display: block; width: 100%; text-align: left; background: none; border: 0;',
    '  border-bottom: 1px solid rgba(255,176,0,0.08); color: var(--hud-text, #ffb000); font: inherit;',
    '  font-size: 9px; padding: 3px 0; cursor: pointer; }',
    '.pl-item:hover { background: rgba(255,176,0,0.08); }',
    '.pl-item-kind { color: var(--hud-dim, #7a5500); margin-left: 4px; }',
    '.pl-open { color: #5ee08a; } .pl-closed { color: #ff6b6b; }',
    '.pl-credit { font-size: 8px; opacity: 0.6; margin-top: 5px; line-height: 1.35; }',
    '.pl-card { position: fixed; right: 10px; top: 52px; z-index: 47; width: 300px; max-width: 92vw;',
    '  max-height: 76vh; overflow-y: auto; box-sizing: border-box; background: rgba(0,0,0,0.92);',
    '  border: 1px solid var(--hud-color, #ffb000); border-radius: 4px; padding: 8px 10px 9px;',
    '  font-family: "JetBrains Mono", monospace; color: var(--hud-text, #ffb000); font-size: 10px; }',
    '.pl-card-head { display: flex; align-items: center; gap: 6px; }',
    '.pl-card-name { flex: 1; font-size: 13px; font-weight: 700; line-height: 1.25; }',
    '.pl-card-close { background: none; border: 1px solid rgba(255,176,0,0.3); color: inherit;',
    '  font: inherit; font-size: 9px; cursor: pointer; padding: 1px 6px; border-radius: 2px; }',
    '.pl-card-kind { color: var(--hud-dim, #7a5500); margin: 2px 0 4px; }',
    '.pl-card-state { font-weight: 700; margin-bottom: 4px; }',
    '.pl-card-img { display: block; width: 100%; max-height: 170px; object-fit: cover; margin: 4px 0;',
    '  border-radius: 2px; }',
    '.pl-card-desc { margin: 3px 0 5px; line-height: 1.4; }',
    '.pl-card-row { display: flex; gap: 8px; padding: 2px 0; border-bottom: 1px solid rgba(255,176,0,0.06); }',
    '.pl-card-label { color: var(--hud-dim, #7a5500); min-width: 72px; }',
    '.pl-card-value { flex: 1; word-break: break-word; }',
    '.pl-card a { color: var(--hud-color, #ffb000); }',
    '.pl-card-links { margin-top: 6px; display: flex; gap: 10px; flex-wrap: wrap; }',
    '.pl-card-foot { margin-top: 6px; font-size: 8px; color: var(--hud-dim, #7a5500); line-height: 1.4; }'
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

  function round4(x) { return Math.round(x * 1e4) / 1e4; }

  // The box to ask for around a ground point: centred on a 0.03 degree grid.
  function boxAround(lat, lon) {
    var clat = Math.round(lat / BOX_STEP_DEG) * BOX_STEP_DEG;
    var clon = Math.round(lon / BOX_STEP_DEG) * BOX_STEP_DEG;
    var west = clon - BOX_HALF_DEG;
    var east = clon + BOX_HALF_DEG;
    if (west < -180) west += 360;   // east < west: the server splits it at the antimeridian
    if (east > 180) east -= 360;
    return {
      key: round4(clat) + ',' + round4(clon),
      south: round4(Math.max(-90, clat - BOX_HALF_DEG)),
      north: round4(Math.min(90, clat + BOX_HALF_DEG)),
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
    var m = { cat: null, gen: 0, ds: null, boxes: [], byId: {}, loading: null, status: '',
      zones: {}, wiki: {}, card: null, cardPlace: null, lastTarget: null, error: '',
      zoneKnown: null, zoneLabel: '' };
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
        var grid = el('div', 'pl-cats');
        CATEGORIES.forEach(function (c) {
          if (c.row !== row) return;
          var b = el('button', 'pl-cat');
          b.setAttribute('type', 'button');
          b.setAttribute('title', c.label);
          b.setAttribute('data-category', c.key);
          b.appendChild(tag(c));
          b.appendChild(el('span', null, c.short));
          b.addEventListener('click', function () { choose(m.cat === c.key ? null : c.key); });
          ui.buttons[c.key] = b;
          grid.appendChild(b);
        });
        body.appendChild(grid);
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
        ui.buttons[k].classList.toggle('active', k === m.cat);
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

    function ensureSource() {
      if (m.ds) return m.ds;
      m.ds = new C.CustomDataSource('sda-places');
      viewer.dataSources.add(m.ds);
      return m.ds;
    }

    function placeEntity(p, c) {
      var lon = Number(p.lon);
      var lat = Number(p.lat);
      if (!isFinite(lon) || !isFinite(lat)) return null;
      var clamp = C.HeightReference ? C.HeightReference.CLAMP_TO_GROUND : undefined;
      var name = String(p.name || kindName(p.kind));
      var label = {
        text: name,
        font: '11px "JetBrains Mono", monospace',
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
      var e = m.ds.entities.add({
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

    function clearMarkers() {
      if (m.ds) m.ds.entities.removeAll();
      m.boxes = [];
      m.byId = {};
    }

    function addBox(key, list, c) {
      var ids = [];
      (list || []).forEach(function (p) {
        if (!p || p.id == null) return;
        var id = String(p.id);
        if (!m.byId[id]) {
          if (!placeEntity(p, c)) return;
          m.byId[id] = { place: p, refs: 0 };
        }
        m.byId[id].refs += 1;
        ids.push(id);
      });
      m.boxes.push({ key: key, ids: ids });
      while (m.boxes.length > KEEP_BOXES) dropBox(m.boxes.shift());
    }

    function dropBox(box) {
      box.ids.forEach(function (id) {
        var held = m.byId[id];
        if (!held) return;
        held.refs -= 1;
        if (held.refs > 0) return;
        delete m.byId[id];
        var e = m.ds.entities.getById('place-' + id);
        if (e) m.ds.entities.remove(e);
      });
    }

    function hasBox(key) {
      for (var i = 0; i < m.boxes.length; i++) if (m.boxes[i].key === key) return true;
      return false;
    }

    function placeCount() { return Object.keys(m.byId).length; }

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

    function cardRow(parent, label, value, href) {
      var r = el('div', 'pl-card-row');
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
      card.appendChild(el('div', 'pl-card-kind', kindName(p.kind) + ', ' + c.label.toLowerCase()));
      var o = openText(p);
      if (o) card.appendChild(el('div', 'pl-card-state ' + o.cls, o.text + ' now'));
      var rows = el('div', 'pl-card-rows');
      card.rowsEl = rows;
      cardRows(p, p.open_now).forEach(function (r) {
        cardRow(rows, r[0], r[1], r[0] === 'Website' ? p.website : null);
      });
      card.appendChild(rows);
      var links = el('div', 'pl-card-links');
      var osm = osmUrl(p.id);
      if (osm) link(links, osm, 'On OpenStreetMap');
      if (validQid(p.wikidata)) link(links, 'https://www.wikidata.org/wiki/' + p.wikidata, 'Wikidata');
      card.appendChild(links);
      var notes = ['Data: OpenStreetMap contributors (ODbL).'];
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
      intel('Place: ' + String(p.name || kindName(p.kind)));
      return addWikidata(card, p);
    }

    // -------- loading

    function refresh() {
      var c = category(m.cat);
      if (!c) return Promise.resolve(null);
      ensureSource();
      var h = cameraHeight();
      if (!visibleAt(h, c.key)) {
        m.ds.show = false;
        renderList();
        setStatus(c.label + ' appear below ' + Math.round(c.belowM / 1000) +
          ' km. Zoom in on a town to explore.');
        return Promise.resolve(null);
      }
      m.ds.show = true;
      var target = viewTarget();
      if (!target) return Promise.resolve(null);
      m.lastTarget = target;
      var box = boxAround(target.lat, target.lon);
      if (hasBox(box.key) || m.loading === box.key) { renderList(); return Promise.resolve(null); }
      if (ctx.isStatic) {
        setStatus('Explore nearby needs the live server.');
        return Promise.resolve(null);
      }
      m.loading = box.key;
      var gen = m.gen;
      setStatus('Looking for ' + c.label.toLowerCase() + '...');
      return zoneOffset(target.lat, target.lon).then(function (offset) {
        if (gen !== m.gen) return null;
        m.zoneKnown = offset !== null && offset !== undefined;
        return global.fetch(placesUrl(base, c.key, box, offset)).then(function (resp) {
          return resp.json().then(function (body) {
            if (!resp.ok) return { error: (body && body.detail) || 'The places request failed.' };
            return body;
          });
        });
      }).then(function (data) {
        if (gen !== m.gen || !data) return null;
        m.loading = null;
        var list = Array.isArray(data.places) ? data.places : [];
        m.zoneLabel = data.hours_zone || '';
        if (data.error && !list.length) {
          m.error = String(data.error);
          setStatus(m.error);
          intel(m.error);
          return null;
        }
        m.error = '';
        addBox(box.key, list, c);
        renderList();
        var n = placeCount();
        setStatus(n ? n + ' ' + c.label.toLowerCase() + ' near the view' +
          (data.truncated ? ' (the first 500 of a dense area)' : '') + '. Click one for its card.'
          : 'No ' + c.label.toLowerCase() + ' mapped in OpenStreetMap near the view.');
        if (scene.requestRender) scene.requestRender();
        return n;
      }).catch(function () {
        if (gen !== m.gen) return null;
        m.loading = null;
        setStatus('Places did not load (no answer from this server).');
        return null;
      });
    }

    function choose(key) {
      var c = key ? category(key) : null;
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
      return refresh();
    }

    function onMoveEnd() { if (m.cat) refresh(); }

    function destroy() {
      unhook.forEach(function (fn) { try { fn(); } catch (err) { /* gone */ } });
      closeCard();
      if (m.ds) { try { viewer.dataSources.remove(m.ds, true); } catch (err) { /* gone */ } }
      if (ui.root && ui.root.parentNode) ui.root.parentNode.removeChild(ui.root);
    }

    buildPanel();
    if (camera.moveEnd && typeof camera.moveEnd.addEventListener === 'function') {
      unhook.push(camera.moveEnd.addEventListener(onMoveEnd));
    }

    return { m: m, choose: choose, refresh: refresh, openCard: openCard, closeCard: closeCard,
      destroy: destroy };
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
      if (!on) return current.choose(null);
      return current.m.cat ? current.refresh() : current.choose('food');
    },
    choose: function (key) { return current ? current.choose(key) : Promise.resolve(null); },
    refresh: function () { return current ? current.refresh() : Promise.resolve(null); },
    openCard: function (p) { return current ? current.openCard(p) : Promise.resolve(null); },
    closeCard: function () { if (current) current.closeCard(); },
    state: function () {
      if (!current) return { category: null, places: 0, status: '', card: null, shown: false };
      var m = current.m;
      return { category: m.cat, places: Object.keys(m.byId).length, status: m.status,
        card: m.cardPlace ? m.cardPlace.id : null, shown: !!(m.ds && m.ds.show) };
    },
    icon: icon,
    cardRows: cardRows,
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
