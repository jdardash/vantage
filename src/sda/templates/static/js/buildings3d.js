// 3D cities on the WorldView globe.
//
// The 3D cities basemap turns this on. When the person has turned Google's 3D cities on
// in this tab (static/js/iongate.js), with a Google Maps key or a free Cesium ion token
// (CESIUM_ION_TOKEN: Cesium ion serves Google's Photorealistic 3D Tiles through its own
// Google asset, so no Google account is needed), it loads Google's photorealistic city
// mesh and hides the globe surface under it, and static/js/photorule.js keeps every other
// map off the screen. Otherwise, or when Google's tiles fail to load, it
// extrudes OpenStreetMap building footprints from GET /api/buildings, coloured
// by kind, whenever the camera is below 3,000 m.
//
// Imagery overlays drape on the globe surface, so they vanish under the
// photorealistic mesh; the module names the ones it hides instead of letting
// them disappear silently. Ground marks (pins, camera icons, labels at height
// 0) are clamped to the mesh while it is on, so they sit on the roofs and
// streets rather than inside them.
//
//   SDABuildings3D.chooseCityLayer(config) -> 'google-key' | 'google-ion' | 'osm'
//   SDABuildings3D.visibleAt(cameraHeightM) -> true below 3,000 m
//   SDABuildings3D.hiddenBy3D(layerState)  -> names of the imagery overlays hidden
//   SDABuildings3D.setConfig(config)        (what SDAIonGate.config() gives, null while off)
//   SDABuildings3D.setCityMode(on) / setEnabled(on)
(function (global) {
  'use strict';

  var PANEL_TITLE = '3D city';
  var VISIBLE_BELOW_M = 3000;
  var BOX_STEP_DEG = 0.005;   // box centres snap to this grid so nearby views share a box
  var BOX_HALF_DEG = 0.0075;  // a 0.015 degree box, inside the server's 0.02 limit
  var KEEP_BOXES = 4;
  // Google tiles that fail this many times with no tile loaded in between mean the
  // session or the network is gone; one stray failure does not end the mesh.
  var TILE_FAILS_TO_FALL_BACK = 3;
  var R2D = 180 / Math.PI;
  // On any basemap the city comes up by itself below VISIBLE_BELOW_M and goes
  // again above this, so hovering at the line does not flicker.
  var AUTO_LEAVE_M = 4000;
  var AUTO_KEY = 'sda.buildings3d.auto';
  var AUTO_COLOR = '#a39f97';
  var RETRY_MS = [6000, 20000, 60000];

  var FAIL_TEXT = 'Google 3D tiles did not load (free monthly allowance used, or no network); ' +
    'showing OpenStreetMap buildings.';
  var ASK_GOOGLE = 'Turn on Google\'s 3D cities in this tab';
  var ASK_TERRAIN = 'Turn on Cesium World Terrain in this tab';
  var TOKEN_TEXT = 'A free Cesium ion token (CESIUM_ION_TOKEN) adds Google\'s photorealistic 3D ' +
    'cities. Without one the buildings are OpenStreetMap footprints, raised by their height ' +
    'tag, else 3.2 m a level, else 8 m.';
  var OSM_CREDIT = 'OpenStreetMap contributors (ODbL)';
  // The server's second source, used while the Overpass servers are busy (sda.buildingtiles).
  var TILE_CREDIT = 'OpenFreeMap (c) OpenMapTiles, data from OpenStreetMap';
  var CREDITS = {
    'google-key': 'Google Photorealistic 3D Tiles',
    'google-ion': 'Google Photorealistic 3D Tiles through Cesium ion'
  };

  // Draped imagery overlays, under the names their own panels show.
  var IMAGERY_OVERLAYS = [
    { key: 'nasa_imagery', name: 'Dated imagery (NASA GIBS)' },
    { key: 'radar', name: 'Radar (RainViewer)' },
    { key: 'clouds', name: 'Live clouds' }
  ];

  var KINDS = [
    { group: 'Homes', color: '#d9c4a0', kinds: ['house', 'residential', 'apartments', 'detached',
      'semidetached_house', 'terrace', 'hut', 'bungalow', 'dormitory', 'farm', 'cabin'] },
    { group: 'Shops and offices', color: '#7fb0d6', kinds: ['commercial', 'retail', 'office', 'shop',
      'supermarket', 'kiosk', 'hotel', 'marketplace', 'bank', 'restaurant'] },
    { group: 'Industry and storage', color: '#a59cc6', kinds: ['industrial', 'warehouse', 'factory',
      'manufacture', 'storage_tank', 'hangar', 'garage', 'garages', 'shed', 'service', 'barn'] },
    { group: 'Worship', color: '#f0c75e', kinds: ['mosque', 'church', 'cathedral', 'chapel', 'temple',
      'shrine', 'synagogue', 'religious', 'place_of_worship'] },
    { group: 'Schools, health, public', color: '#e8926a', kinds: ['school', 'university', 'college',
      'kindergarten', 'hospital', 'clinic', 'public', 'government', 'civic', 'townhall',
      'fire_station', 'police', 'train_station', 'transportation', 'stadium'] },
    { group: 'Other buildings', color: '#c3c8cf', kinds: [] }
  ];

  function chooseCityLayer(config) {
    var c = config && typeof config === 'object' ? config : {};
    if (typeof c.google_maps_api_key === 'string' && c.google_maps_api_key) return 'google-key';
    if (typeof c.cesium_ion_token === 'string' && c.cesium_ion_token) return 'google-ion';
    return 'osm';
  }

  // Google may draw: a person turned it on in this tab, and everything that keeps its terms
  // (the credit and logos, the bar on saving, the rule on other maps) is there to do so.
  function googleMay() {
    var gate = global.SDAIonGate;
    var credits = global.SDACredits;
    var rule = global.SDAPhotoRule;
    return !!(gate && typeof gate.allows === 'function' && gate.allows('google') &&
      credits && typeof credits.set === 'function' && typeof credits.need === 'function' &&
      typeof credits.barred === 'function' && rule && typeof rule.set === 'function' &&
      typeof rule.ready === 'function' && rule.ready());
  }

  function routeNow(config) { return googleMay() ? chooseCityLayer(config) : 'osm'; }

  function visibleAt(cameraHeightM) {
    return typeof cameraHeightM === 'number' && isFinite(cameraHeightM) && cameraHeightM < VISIBLE_BELOW_M;
  }

  function hiddenBy3D(layerState) {
    var s = layerState && typeof layerState === 'object' ? layerState : {};
    return IMAGERY_OVERLAYS.filter(function (o) { return s[o.key] === true; })
      .map(function (o) { return o.name; });
  }

  function kindGroup(kind) {
    var k = String(kind || '').toLowerCase();
    for (var i = 0; i < KINDS.length - 1; i++) {
      if (KINDS[i].kinds.indexOf(k) >= 0) return KINDS[i];
    }
    return KINDS[KINDS.length - 1];
  }

  function round4(x) { return Math.round(x * 1e4) / 1e4; }

  // The box to ask for around a ground point: centred on a 0.005 degree grid.
  function boxAround(lat, lon) {
    var clat = Math.round(lat / BOX_STEP_DEG) * BOX_STEP_DEG;
    var clon = Math.round(lon / BOX_STEP_DEG) * BOX_STEP_DEG;
    var west = clon - BOX_HALF_DEG;
    var east = clon + BOX_HALF_DEG;
    if (west < -180) west += 360;   // east < west: the server splits it at the antimeridian
    if (east > 180) east -= 360;
    return {
      key: round4(clat) + ',' + round4(clon),
      south: round4(Math.max(-90, clat - BOX_HALF_DEG)), north: round4(Math.min(90, clat + BOX_HALF_DEG)),
      west: round4(west), east: round4(east)
    };
  }

  function joinNames(names) {
    if (names.length < 2) return names.join('');
    return names.slice(0, -1).join(', ') + ' and ' + names[names.length - 1];
  }

  function titleKind(kind) {
    var k = String(kind || 'building').replace(/_/g, ' ');
    return k.charAt(0).toUpperCase() + k.slice(1);
  }

  function fmtHeight(h) {
    return (Math.round(h * 10) / 10) + ' m';
  }

  function detailRows(b) {
    var h = Number(b.height_m);
    var how = b.height_from === 'height' ? ' (tagged)'
      : b.height_from === 'levels' ? ' (from ' + b.levels + ' levels)'
      : b.height_from === 'tiles' ? ' (from the map tiles)' : ' (not tagged, assumed)';
    // A footprint from the vector tiles has a height and nothing else: say so, not "not tagged".
    if (String(b.id).indexOf('tile/') === 0) {
      return [
        ['HEIGHT', fmtHeight(h) + how],
        ['SOURCE', TILE_CREDIT],
        ['NOTE', 'The Overpass servers were busy, so this came from the map tiles: no name, kind or level count.']
      ];
    }
    return [
      ['KIND', titleKind(b.kind)],
      ['HEIGHT', fmtHeight(h) + how],
      ['LEVELS', b.levels != null ? String(b.levels) : 'not tagged'],
      ['OSM ID', String(b.id)],
      ['SOURCE', 'OpenStreetMap contributors (ODbL)']
    ];
  }

  // ------------------------------------------------------------------ module

  var config = null;     // the page's /api/config answer, via setConfig
  var wanted = false;    // city mode asked for, possibly before init
  var current = null;
  var autoEnabled = readAuto();

  function readAuto() {
    try { return global.localStorage.getItem(AUTO_KEY) !== '0'; } catch (e) { return true; }
  }

  function createModule(ctx) {
    var C = global.Cesium;
    var doc = global.document;
    var viewer = ctx.viewer;
    var scene = viewer.scene;
    var camera = viewer.camera;
    var base = typeof ctx.api === 'string' ? ctx.api : '';
    // route: what this entry asked for; layer: what is on screen (osm after a fallback).
    // tileset is kept, hidden, between entries so each page spends one root load;
    // pending is a tileset still on its way.
    var m = { on: false, route: null, layer: null, gen: 0, tileset: null, tileRoute: null,
      tileFails: 0, tileUnhook: [], pending: null, ds: null, boxes: [], refs: {},
      loading: null, clamped: [], status: '', destroyed: false };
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

    function say(text) { setStatus(text); intel(text); }

    // The credit line (static/js/credits.js): buildings while any are drawn, and Google's
    // name with its logo box, which both contracts want on screen, while its tiles are.
    // Who the drawn boxes came from: Overpass, the vector tiles, or some of each.
    function creditText() {
      // A box is 'tiles', 'overpass' or 'both' (its two halves across the date line).
      var tiles = 0, overpass = 0;
      m.boxes.forEach(function (box) {
        if (box.from !== 'overpass') tiles++;
        if (box.from !== 'tiles') overpass++;
      });
      if (!tiles) return OSM_CREDIT;
      return overpass ? OSM_CREDIT + '; ' + TILE_CREDIT : TILE_CREDIT;
    }

    function creditBuildings() {
      var credits = global.SDACredits;
      if (!credits) return;
      var drawn = m.layer === 'osm' && m.ds && m.ds.show !== false && buildingCount() > 0;
      credits.set('buildings', 'Buildings', drawn ? creditText() : '');
    }

    function creditGoogle(on) {
      var credits = global.SDACredits;
      if (!credits) return;
      credits.set('google', 'Imagery', on ? CREDITS[m.tileRoute] : '');
      credits.need('google', !!on);
      var rule = global.SDAPhotoRule;
      if (rule && typeof rule.set === 'function') rule.set(!!on);
      // Google allows no other map with its own: the standing names are OpenStreetMap's.
      var names = global.SDAPlaceLabels;
      if (names && typeof names.refresh === 'function') names.refresh();
    }

    function snack(text) {
      var ui3 = global.SDAEarthUI;
      if (ui3 && typeof ui3.snack === 'function') ui3.snack(text);
    }

    function clearRetry() {
      if (m.retryTimer) global.clearTimeout(m.retryTimer);
      m.retryTimer = null;
    }

    // The free servers fail often and briefly: say so on the map, try again a
    // few times, then stop until the view moves somewhere new.
    function retryLater(key) {
      clearRetry();
      if (m.retryKey !== key) { m.retryKey = key; m.retries = 0; }
      var wait = RETRY_MS[m.retries];
      if (wait === undefined) {
        snack('Buildings could not be loaded here.');
        return;
      }
      m.retries += 1;
      snack('Buildings did not load. Trying again in ' + Math.round(wait / 1000) + ' s.');
      m.retryTimer = global.setTimeout(function () {
        m.retryTimer = null;
        if (!m.destroyed) refreshOsm();
      }, wait);
    }

    function setNote(on) { if (ui.note) ui.note.style.display = on ? '' : 'none'; }

    function buildPanel() {
      if (!ctx.mount || typeof ctx.mount.appendChild !== 'function') return;
      var root = el('div', 'panel');
      root.appendChild(el('h3', null, PANEL_TITLE));
      var body = el('div', 'panel-body');
      ui.status = el('div', 'b3d-status', 'Choose 3D cities under Basemap to see cities in 3D.');
      ui.status.style.fontSize = '10px';
      body.appendChild(ui.status);
      var lab = el('label', 'b3d-auto');
      var auto = el('input');
      auto.type = 'checkbox';
      auto.checked = autoEnabled;
      auto.addEventListener('change', function () { setAuto(!!auto.checked); });
      lab.appendChild(auto);
      lab.appendChild(el('span', null, ' Show buildings below 3 km on any map'));
      body.appendChild(lab);
      var legend = el('div', 'b3d-legend');
      legend.style.marginTop = '6px';
      KINDS.forEach(function (k) {
        var row = el('div', 'b3d-legend-row');
        row.style.fontSize = '9px';
        var swatch = el('span', 'b3d-swatch', ' ');
        swatch.style.display = 'inline-block';
        swatch.style.width = '8px';
        swatch.style.height = '8px';
        swatch.style.marginRight = '6px';
        swatch.style.background = k.color;
        row.appendChild(swatch);
        row.appendChild(el('span', null, k.group));
        legend.appendChild(row);
      });
      body.appendChild(legend);
      ui.note = el('div', 'b3d-note', TOKEN_TEXT);
      ui.note.style.fontSize = '9px';
      ui.note.style.opacity = '0.7';
      ui.note.style.marginTop = '6px';
      body.appendChild(ui.note);
      setNote(routeNow(config) === 'osm');
      body.appendChild(gateButtons());
      root.appendChild(body);
      ctx.mount.appendChild(root);
      ui.root = root;
    }

    // Cesium and Google content, off until a person presses one of these (iongate.js).
    function gateButtons() {
      var box = el('div', 'b3d-gate');
      box.style.marginTop = '6px';
      var gate = global.SDAIonGate;
      if (!gate || typeof gate.turnOn !== 'function' || ctx.isStatic) return box;
      ui.gate = {};
      [['google', ASK_GOOGLE, 'Turn off Google\'s 3D cities'],
        ['terrain', ASK_TERRAIN, 'Turn off Cesium World Terrain']].forEach(function (g) {
        var b = el('button', 'mini-btn', g[1]);
        b.type = 'button';
        b.style.display = 'block';
        b.style.marginTop = '4px';
        b.addEventListener('click', function (e) {
          if (gate.allows(g[0])) { gate.turnOff(g[0]); return; }
          gate.turnOn(g[0], e).then(function (r) { if (!r.ok && r.reason) setStatus(r.reason); });
        });
        box.appendChild(b);
        ui.gate[g[0]] = { b: b, ask: g[1], off: g[2] };
      });
      paintGate();
      return box;
    }

    function paintGate() {
      var gate = global.SDAIonGate;
      if (!ui.gate || !gate) return;
      Object.keys(ui.gate).forEach(function (k) {
        var on = gate.allows(k);
        ui.gate[k].b.textContent = on ? ui.gate[k].off : ui.gate[k].ask;
        ui.gate[k].b.setAttribute('aria-pressed', on ? 'true' : 'false');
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
          // Under real terrain the ellipsoid lies kilometres past the point in view.
          if (typeof camera.getPickRay === 'function' && typeof scene.globe.pick === 'function') {
            var seen = scene.globe.pick(camera.getPickRay(new C.Cartesian2((cv.clientWidth || cv.width) / 2,
              (cv.clientHeight || cv.height) / 2)), scene);
            var s = seen && C.Cartographic.fromCartesian(seen);
            if (s) return { lat: s.latitude * R2D, lon: s.longitude * R2D };
          }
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

    // -------- Google Photorealistic 3D Tiles

    function loadGoogle(route) {
      if (typeof C.createGooglePhotorealistic3DTileset !== 'function') {
        return Promise.reject(new Error('this Cesium build has no Google 3D tiles'));
      }
      if (!googleMay()) return Promise.reject(new Error('Google content is not turned on in this tab'));
      var key;
      if (route === 'google-key') {
        key = config.google_maps_api_key;
      } else if (C.Ion && !C.Ion.defaultAccessToken) {
        C.Ion.defaultAccessToken = config.cesium_ion_token;
      }
      try {
        return Promise.resolve(C.createGooglePhotorealistic3DTileset(key, { showCreditsOnScreen: true }));
      } catch (err) {
        return Promise.reject(err);
      }
    }

    function overlayState() {
      var s = {};
      var visible = typeof ctx.getVisibleLayers === 'function' ? ctx.getVisibleLayers() : [];
      (visible || []).forEach(function (k) { s[k] = true; });
      try {
        var nasa = global.SDANasaImagery;
        if (nasa && typeof nasa.isImageryOn === 'function') s.nasa_imagery = !!nasa.isImageryOn();
        var wx = global.SDAWeather;
        if (wx && typeof wx.isEnabled === 'function' && typeof wx.isLayerOn === 'function') {
          s.radar = !!(wx.isEnabled() && wx.isLayerOn('radar'));
        }
        var clouds = global.SDAClouds;
        if (clouds && typeof clouds.isEnabled === 'function') s.clouds = !!clouds.isEnabled();
      } catch (err) { /* a module that throws hides nothing we can name */ }
      return s;
    }

    // -------- ground marks on the mesh

    function eachEntity(fn) {
      var lists = [viewer.entities];
      var sources = viewer.dataSources;
      if (sources && typeof sources.get === 'function') {
        for (var i = 0; i < sources.length; i++) {
          var ds = sources.get(i);
          if (ds && ds !== m.ds && ds.entities) lists.push(ds.entities);
        }
      }
      lists.forEach(function (list) {
        if (list && list.values) list.values.forEach(fn);
      });
    }

    function groundLevel(e, time) {
      var p = e.position;
      if (!p) return false;
      try {
        if (typeof p.getValue === 'function') p = p.getValue(time);
        if (!p) return false;
        var g = C.Cartographic.fromCartesian(p);
        return !!g && Math.abs(g.height) < 1;
      } catch (err) { return false; }
    }

    function clampGround(on) {
      if (!on) {
        m.clamped.forEach(function (c) {
          c.g.heightReference = c.was;
          delete c.g.sdaClamped;
        });
        m.clamped = [];
        return;
      }
      if (!C.HeightReference) return;
      var time = viewer.clock ? viewer.clock.currentTime : undefined;
      eachEntity(function (e) {
        ['point', 'billboard', 'label'].forEach(function (k) {
          var g = e[k];
          if (!g || g.sdaClamped || !groundLevel(e, time)) return;
          m.clamped.push({ g: g, was: g.heightReference });
          g.sdaClamped = true;
          g.heightReference = C.HeightReference.CLAMP_TO_GROUND;
        });
      });
    }

    // -------- OpenStreetMap buildings

    function ensureSource() {
      if (m.ds) return m.ds;
      m.ds = new C.CustomDataSource('sda-buildings3d');
      viewer.dataSources.add(m.ds);
      return m.ds;
    }

    function buildingEntity(b) {
      var ring = Array.isArray(b.ring) ? b.ring : [];
      var flat = [];
      ring.forEach(function (p) { flat.push(Number(p[0]), Number(p[1])); });
      if (flat.length < 8 || !(Number(b.height_m) > 0)) return null;
      var group = kindGroup(b.kind);
      return m.ds.entities.add({
        id: 'bld-' + b.id,
        name: b.name || titleKind(b.kind),
        polygon: {
          hierarchy: new C.PolygonHierarchy(C.Cartesian3.fromDegreesArray(flat)),
          height: 0,
          heightReference: C.HeightReference.CLAMP_TO_GROUND,
          extrudedHeight: Number(b.height_m),
          extrudedHeightReference: C.HeightReference.RELATIVE_TO_GROUND,
          material: C.Color.fromCssColorString(m.autoOn ? AUTO_COLOR : group.color),
          outline: false
        },
        properties: { type: 'Building', detail_rows: detailRows(b) }
      });
    }

    function addBox(key, list, from) {
      var ids = [];
      (list || []).forEach(function (b) {
        if (!b || b.id == null) return;
        var id = 'bld-' + b.id;
        if (!m.refs[id]) {
          if (!buildingEntity(b)) return;
          m.refs[id] = 0;
        }
        m.refs[id] += 1;
        ids.push(id);
      });
      m.boxes.push({ key: key, ids: ids, from: from || 'overpass' });
      while (m.boxes.length > KEEP_BOXES) dropBox(m.boxes.shift());
    }

    function dropBox(box) {
      box.ids.forEach(function (id) {
        m.refs[id] -= 1;
        if (m.refs[id] > 0) return;
        delete m.refs[id];
        var e = m.ds.entities.getById(id);
        if (e) m.ds.entities.remove(e);
      });
    }

    function hasBox(key) {
      for (var i = 0; i < m.boxes.length; i++) if (m.boxes[i].key === key) return true;
      return false;
    }

    function buildingCount() { return Object.keys(m.refs).length; }

    function refreshOsm() {
      if (!m.on || m.layer !== 'osm' || !m.ds) return Promise.resolve(null);
      var h = cameraHeight();
      if (!visibleAt(h)) {
        m.ds.show = false;
        creditBuildings();
        setStatus('OpenStreetMap buildings appear below 3,000 m above the ground.');
        return Promise.resolve(null);
      }
      m.ds.show = true;
      creditBuildings();
      var target = viewTarget();
      if (!target) return Promise.resolve(null);
      var box = boxAround(target.lat, target.lon);
      if (hasBox(box.key) || m.loading === box.key) return Promise.resolve(null);
      if (ctx.isStatic) {
        setStatus('OpenStreetMap buildings need the live server.');
        return Promise.resolve(null);
      }
      m.loading = box.key;
      var gen = m.gen;
      var url = base + '/api/buildings?south=' + box.south + '&west=' + box.west +
        '&north=' + box.north + '&east=' + box.east;
      setStatus('Loading OpenStreetMap buildings...');
      return global.fetch(url).then(function (resp) {
        return resp.json().then(function (body) {
          if (!resp.ok) return { error: (body && body.detail) || 'The buildings request failed.' };
          return body;
        });
      }).then(function (data) {
        m.loading = null;
        if (gen !== m.gen || m.layer !== 'osm') return null;
        var list = data && Array.isArray(data.buildings) ? data.buildings : [];
        if (data && data.error && !list.length) {
          setStatus(String(data.error));
          retryLater(box.key);
          return null;
        }
        m.retryKey = null;
        clearRetry();
        var source = String((data && data.source) || '');
        var tiled = source.indexOf('openfreemap') !== -1;
        var from = !tiled ? 'overpass' : (source.indexOf('overpass') !== -1 ? 'both' : 'tiles');
        // Buildings sent with an error are the last this server had for the box: both
        // sources failed just now. They are drawn, and the status says how old they are.
        var old = !!(data && data.error);
        addBox(box.key, list, from);
        creditBuildings();
        var n = buildingCount();
        setStatus(n + ' OpenStreetMap buildings in view' +
          (data && data.truncated ? (tiled ? ' (the tallest 3,000 of a dense area)' : ' (the first 3,000 of a dense area)') : '') +
          (old ? ', as last received (the map servers are not answering just now)'
            : from === 'tiles' ? ', from the map tiles while the Overpass servers are busy'
              : from === 'both' ? ', some from the map tiles while the Overpass servers are busy' : '') +
          '. Click one for its height.');
        if (scene.requestRender) scene.requestRender();
        return n;
      }).catch(function () {
        m.loading = null;
        if (gen === m.gen) {
          setStatus('OpenStreetMap buildings did not load (no answer from this server).');
          retryLater(box.key);
        }
        return null;
      });
    }

    function startOsm() {
      m.layer = 'osm';
      scene.globe.show = true;
      ensureSource().show = true;
      setNote(routeNow(config) === 'osm');
      return refreshOsm();
    }

    // -------- the Google tileset's life

    function destroyTileset(t) {
      try {
        if (t && typeof t.destroy === 'function' &&
            !(typeof t.isDestroyed === 'function' && t.isDestroyed())) t.destroy();
      } catch (err) { /* already gone */ }
    }

    // Off the scene and destroyed, so the next entry asks Google for a new one.
    function dropTileset() {
      var t = m.tileset;
      if (!t) return;
      m.tileUnhook.forEach(function (fn) { try { fn(); } catch (err) { /* gone */ } });
      m.tileUnhook = [];
      m.tileset = null;
      m.tileRoute = null;
      m.tileFails = 0;
      // Cesium's primitive collection destroys what it removes; destroyTileset covers the rest.
      try { scene.primitives.remove(t); } catch (err) { /* never added */ }
      destroyTileset(t);
    }

    function listen(evt, fn) {
      if (!evt || typeof evt.addEventListener !== 'function') return;
      var off = evt.addEventListener(fn);
      m.tileUnhook.push(typeof off === 'function' ? off : function () {
        if (typeof evt.removeEventListener === 'function') evt.removeEventListener(fn);
      });
    }

    function adoptTileset(tileset, route) {
      m.tileset = tileset;
      m.tileRoute = route;
      m.tileFails = 0;
      listen(tileset.tileLoad, function () { m.tileFails = 0; });
      listen(tileset.tileFailed, function () { onTileFailed(tileset); });
      if (global.SDAPhotoRule) global.SDAPhotoRule.own(tileset);
      tileset.show = false;   // showGoogle turns it on, with its credit and the rule
      scene.primitives.add(tileset);
    }

    // A tile that fails after the root has loaded (network gone, Google's session
    // expired on a page left open, 429s) would leave black ground under a hidden
    // globe; past a few failures in a row the city goes back to OpenStreetMap.
    // Cesium can raise tileFailed from inside the tileset's own update, so the
    // tileset is dropped on the next turn rather than destroyed under its caller.
    function onTileFailed(tileset) {
      if (tileset !== m.tileset || m.tileFails >= TILE_FAILS_TO_FALL_BACK) return;
      m.tileFails++;
      if (m.tileFails < TILE_FAILS_TO_FALL_BACK) return;
      global.setTimeout(function () {
        if (tileset !== m.tileset) return;
        dropTileset();
        if (m.on && m.layer !== 'osm') fallBack();
      }, 0);
    }

    function fallBack() {
      creditGoogle(false);
      clampGround(false);
      say(FAIL_TEXT);
      return startOsm().then(function () {
        if (m.status.indexOf(FAIL_TEXT) < 0) setStatus(FAIL_TEXT + ' ' + m.status);
        return m.layer;
      });
    }

    function showGoogle() {
      var route = m.tileRoute;
      m.layer = route;
      creditGoogle(true);
      scene.globe.show = false;   // the tiles cover the ground; the globe under them would z-fight
      m.tileset.show = true;
      clampGround(true);
      setStatus(CREDITS[route] + '. Click two points with the map ' +
        'tools HGT measure for a height.');
      var hidden = hiddenBy3D(overlayState());
      if (hidden.length) {
        intel('Photorealistic 3D hides ' + joinNames(hidden) + ': draped imagery lies on the ' +
          'globe surface, which the 3D tiles replace.');
      }
      if (scene.requestRender) scene.requestRender();
      return route;
    }

    // One root request per page: a kept tileset is shown again, a load already on
    // its way is waited for, and a tileset that lands after the city was left is
    // destroyed rather than kept.
    function startGoogle(route) {
      if (m.tileset && m.tileRoute === route) return Promise.resolve(showGoogle());
      dropTileset();
      setStatus('Loading Google Photorealistic 3D Tiles...');
      if (m.pending && m.pending.route === route) return m.pending.done;
      var job = { route: route };
      job.done = loadGoogle(route).then(function (tileset) {
        if (m.pending === job) m.pending = null;
        if (m.destroyed || !m.on || m.route !== route || !googleMay()) {
          destroyTileset(tileset);
          return m.on && m.route === route && !m.destroyed ? enter('osm') : m.layer;
        }
        adoptTileset(tileset, route);
        return showGoogle();
      }, function () {
        if (m.pending === job) m.pending = null;
        if (m.destroyed || !m.on || m.route !== route) return m.layer;
        return fallBack();
      });
      m.pending = job;
      return job.done;
    }

    // -------- city mode on and off

    // Google's tiles and the ion allowance are for a person who chose 3D cities;
    // the buildings that come up by themselves pass 'osm'.
    function enter(only) {
      ++m.gen;
      m.on = true;
      var route = only || routeNow(config);
      m.route = route;
      setNote(routeNow(config) === 'osm');
      var gate = global.SDAIonGate;
      if (!only && route === 'osm' && gate && gate.available && gate.available() && !gate.allows('google')) {
        snack('Google\'s 3D cities are off. The 3D city panel has the button that turns them on in this tab.');
      }
      if (route === 'osm') return startOsm().then(function () { return m.layer; });
      return startGoogle(route);
    }

    function leave() {
      m.gen++;
      clearRetry();
      m.on = false;
      m.route = null;
      m.loading = null;
      if (m.tileset) m.tileset.show = false;   // kept for the next entry
      scene.globe.show = true;
      creditGoogle(false);
      clampGround(false);
      if (m.ds) {
        m.ds.entities.removeAll();
        m.ds.show = false;
      }
      m.boxes = [];
      m.refs = {};
      m.layer = null;
      creditBuildings();
      setStatus('Choose 3D cities under Basemap to see cities in 3D.');
      return Promise.resolve(null);
    }

    // Below 3 km the buildings are part of the ground, whatever the basemap.
    function checkAuto() {
      if (m.on && !m.autoOn) return false;   // the 3D cities basemap has it
      var h = cameraHeight();
      var want = autoEnabled && !ctx.isStatic && !(scene.mode !== undefined && C.SceneMode &&
        scene.mode !== C.SceneMode.SCENE3D) && (m.autoOn ? h <= AUTO_LEAVE_M : visibleAt(h));
      if (want === !!m.autoOn) return false;
      if (want) {
        m.autoOn = true;
        enter('osm');
      } else {
        leaveAuto();
      }
      return true;
    }

    function leaveAuto() {
      if (!m.autoOn) return;
      leave();
      m.autoOn = false;
    }

    function setCityMode(on) {
      if (on && m.autoOn) leaveAuto();
      if (!on && m.autoOn) return Promise.resolve(m.layer);
      if (on) return m.on ? Promise.resolve(m.layer) : enter();
      return m.on ? leave() : Promise.resolve(null);
    }

    function onMoveEnd() {
      if (checkAuto()) return;
      if (!m.on) return;
      if (m.layer === 'osm') refreshOsm();
      else if (m.layer) clampGround(true);
    }

    function destroy() {
      m.destroyed = true;
      leave();
      dropTileset();
      unhook.forEach(function (fn) { try { fn(); } catch (err) { /* gone */ } });
      if (m.ds) { try { viewer.dataSources.remove(m.ds, true); } catch (err) { /* gone */ } }
      if (ui.root && ui.root.parentNode) ui.root.parentNode.removeChild(ui.root);
    }

    buildPanel();
    if (camera.moveEnd && typeof camera.moveEnd.addEventListener === 'function') {
      unhook.push(camera.moveEnd.addEventListener(onMoveEnd));
    }

    return {
      m: m,
      setCityMode: setCityMode,
      refresh: refreshOsm,
      checkAuto: checkAuto,
      leaveAuto: leaveAuto,
      configChanged: function () {
        var route = routeNow(config);
        setNote(route === 'osm');
        paintGate();
        if (m.tileset && m.tileRoute !== route) {
          if (m.on && m.layer !== 'osm' && m.layer) { scene.globe.show = true; creditGoogle(false); }
          dropTileset();
        }
        if (!m.on) return Promise.resolve(null);
        // Buildings that came up by themselves are OpenStreetMap's, whatever turns up later.
        if (m.autoOn) return Promise.resolve(m.layer);
        // Same route as this entry asked for: nothing to redo (no second Overpass box).
        if (route === m.route) return Promise.resolve(m.layer);
        return leave().then(function () { return m.on ? m.layer : enter(); });
      },
      destroy: destroy
    };
  }

  function init(ctx) {
    if (!ctx || !ctx.viewer || !ctx.viewer.scene || !global.Cesium) return false;
    if (current) { current.destroy(); current = null; }
    current = createModule(ctx);
    if (wanted) current.setCityMode(true);
    else current.checkAuto();
    return true;
  }

  function setCityMode(on) {
    wanted = !!on;
    return current ? current.setCityMode(wanted) : Promise.resolve(null);
  }

  function setAuto(on) {
    autoEnabled = !!on;
    try { global.localStorage.setItem(AUTO_KEY, autoEnabled ? '1' : '0'); } catch (e) { /* private window */ }
    if (current) { if (autoEnabled) current.checkAuto(); else current.leaveAuto(); }
    return autoEnabled;
  }

  global.SDABuildings3D = {
    setAuto: setAuto,
    isAuto: function () { return autoEnabled; },
    init: init,
    setEnabled: setCityMode,
    setCityMode: setCityMode,
    setConfig: function (cfg) {
      config = cfg && typeof cfg === 'object' ? cfg : null;
      return current ? current.configChanged() : Promise.resolve(null);
    },
    isEnabled: function () { return wanted; },
    state: function () {
      if (!current) return { on: wanted, layer: null, buildings: 0, status: '' };
      var m = current.m;
      return { on: m.on, layer: m.layer, buildings: Object.keys(m.refs).length, status: m.status };
    },
    refresh: function () { return current ? current.refresh() : Promise.resolve(null); },
    chooseCityLayer: chooseCityLayer,
    visibleAt: visibleAt,
    hiddenBy3D: hiddenBy3D,
    kindGroup: kindGroup,
    boxAround: boxAround,
    FAIL_TEXT: FAIL_TEXT,
    VISIBLE_BELOW_M: VISIBLE_BELOW_M,
    IMAGERY_OVERLAYS: IMAGERY_OVERLAYS,
    KINDS: KINDS
  };
})(typeof window !== 'undefined' ? window : this);
