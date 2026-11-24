/* The Moon and Mars as 3D globes (page /bodies?b=moon|mars, templates/bodies.html).
 *
 * SDABodies.config(name) -> {name, label, radii: [x, y, z] metres, imagery, maxLevel, credit,
 *   sites: [{name, lat, lon, note, type, ...}]}, or null for a body there is no globe for.
 * SDABodies.start(name) builds the Cesium viewer on the body's own ellipsoid with NASA Trek
 * imagery, places every site as a named entity (properties.type "Landing site" or "Named
 * feature", detail_rows), and answers every click: a site opens its card, bare ground opens
 * a card with the point's coordinates and the nearest site, empty space closes the card.
 *
 * Coordinates are planetocentric, east longitude positive, the frame the Trek mosaics use.
 * Where each landing coordinate was checked is written in tests/test_globe_bodies.py.
 * Plain ES5, no innerHTML.
 */
(function () {
  'use strict';

  var TREK = 'https://trek.nasa.gov/tiles/';
  var IAU = 'IAU Gazetteer of Planetary Nomenclature (centre, rounded)';

  function landing(name, lat, lon, date, by, region, note, source) {
    return { name: name, lat: lat, lon: lon, type: 'Landing site', date: date, by: by,
      region: region, note: note, source: source };
  }
  function feature(name, lat, lon, kind, size, note, viewKm) {
    return { name: name, lat: lat, lon: lon, type: 'Named feature', kind: kind, size: size,
      note: note, source: IAU, view_km: viewKm };
  }

  var BODIES = {
    moon: {
      label: 'The Moon',
      radii: [1737400, 1737400, 1737400],
      imagery: TREK
        + 'Moon/EQ/LRO_WAC_Mosaic_Global_303ppd_v02/1.0.0/default/default028mm/{z}/{y}/{x}.jpg',
      maxLevel: 8,
      credit: 'Imagery: NASA Moon Trek, LRO Wide Angle Camera global mosaic, 303 px/deg '
        + '(NASA, GSFC, Arizona State University)',
      home: { lon: 10, lat: 8 },
      siteKm: 120,
      baseColor: '#2e2e2e',
      sites: [
        landing('Apollo 11', 0.67408, 23.47297, '1969-07-20', 'NASA (Armstrong, Aldrin)',
          'Mare Tranquillitatis', 'First people on the Moon; Tranquility Base.',
          'NASA, LRO-derived position'),
        landing('Apollo 12', -3.01239, -23.42157, '1969-11-19', 'NASA (Conrad, Bean)',
          'Oceanus Procellarum', 'Pinpoint landing 180 m from Surveyor 3.',
          'NASA, LRO-derived position'),
        landing('Apollo 14', -3.6453, -17.47136, '1971-02-05', 'NASA (Shepard, Mitchell)',
          'Fra Mauro', 'The highland target Apollo 13 never reached.',
          'NASA, LRO-derived position'),
        landing('Apollo 15', 26.13222, 3.63386, '1971-07-30', 'NASA (Scott, Irwin)',
          'Hadley-Apennine', 'First Lunar Roving Vehicle; the Genesis Rock.',
          'NASA, LRO-derived position'),
        landing('Apollo 16', -8.97301, 15.50019, '1972-04-21', 'NASA (Young, Duke)',
          'Descartes Highlands', 'The only landing in the central highlands.',
          'NASA, LRO-derived position'),
        landing('Apollo 17', 20.1908, 30.77168, '1972-12-11', 'NASA (Cernan, Schmitt)',
          'Taurus-Littrow', 'Last crewed landing; first geologist on the Moon.',
          'NASA, LRO-derived position'),
        landing('Luna 9', 7.1333, -64.3667, '1966-02-03', 'USSR', 'Oceanus Procellarum',
          'First soft landing on another world and the first pictures from its surface.',
          'NSSDCA'),
        landing('Surveyor 1', -2.474, -43.339, '1966-06-02', 'NASA', 'Flamsteed region',
          'First US soft landing on the Moon.', 'NSSDCA, LRO-located'),
        landing('Lunokhod 1 (Luna 17)', 38.2833, -35.0, '1970-11-17', 'USSR', 'Mare Imbrium',
          'First robotic rover on another world; drove 10.5 km.', 'NSSDCA'),
        landing('Chang\'e 3', 44.1214, -19.5116, '2013-12-14', 'CNSA', 'Mare Imbrium',
          'Lander and the Yutu rover.', 'CNSA'),
        landing('Chang\'e 4', -45.4446, 177.5991, '2019-01-03', 'CNSA', 'Von Karman crater',
          'First landing on the far side; Yutu-2 rover.', 'CNSA (Liu et al. 2019)'),
        landing('Chang\'e 5', 43.0575, -51.9161, '2020-12-01', 'CNSA', 'Mons Rumker region',
          'Returned 1.73 kg of young mare basalt to Earth.', 'CNSA'),
        landing('Chang\'e 6', -41.6386, -153.9853, '2024-06-01', 'CNSA', 'Apollo basin',
          'First samples returned from the far side.', 'CNSA'),
        landing('Chandrayaan-3 (Vikram)', -69.3731, 32.3189, '2023-08-23', 'ISRO',
          'South polar region', 'First landing near the lunar south pole; Pragyan rover.',
          'ISRO'),
        landing('SLIM', -13.3161, 25.2511, '2024-01-19', 'JAXA', 'Near Shioli crater',
          'Pinpoint landing within 100 m of its target.', 'JAXA'),
        feature('Tycho', -43.31, -11.36, 'Crater', '85 km across',
          'Young rayed crater; its rays cross much of the near side.', 600),
        feature('Copernicus', 9.62, -20.08, 'Crater', '96 km across',
          'Terraced walls and central peaks, about 800 million years old.', 600),
        feature('Aristarchus', 23.73, -47.49, 'Crater', '40 km across',
          'The brightest large feature on the Moon.', 400),
        feature('Shackleton', -89.67, 129.78, 'Crater', '21 km across',
          'At the south pole; its floor never sees the Sun.', 300),
        feature('Mare Imbrium', 32.8, -15.6, 'Mare', '1,146 km across',
          'Sea of Showers, the largest basin mare on the near side.', 2500),
        feature('Mare Tranquillitatis', 8.35, 30.83, 'Mare', '873 km across',
          'Sea of Tranquility, where Apollo 11 landed.', 2000),
        feature('Mare Serenitatis', 27.3, 18.4, 'Mare', '674 km across',
          'Sea of Serenity, east of the Apennine mountains.', 1800),
        feature('Oceanus Procellarum', 20.67, -56.67, 'Oceanus', '2,592 km across',
          'Ocean of Storms, the largest dark plain on the Moon.', 4000)
      ]
    },
    mars: {
      label: 'Mars',
      radii: [3396190, 3396190, 3376200],
      imagery: TREK
        + 'Mars/EQ/Mars_Viking_MDIM21_ClrMosaic_global_232m/1.0.0/default/default028mm/{z}/{y}/{x}.jpg',
      maxLevel: 7,
      credit: 'Imagery: NASA Mars Trek, Viking MDIM 2.1 colour mosaic, 232 m '
        + '(NASA, JPL, USGS Astrogeology)',
      home: { lon: 100, lat: 10 },
      siteKm: 450,
      baseColor: '#4a2a1a',
      sites: [
        landing('Viking 1', 22.27, -47.95, '1976-07-20', 'NASA', 'Chryse Planitia',
          'First US landing on Mars; worked for more than six years.',
          'NSSDCA; inside HiRISE PSP_001521_2025'),
        landing('Viking 2', 47.6673, 134.2809, '1976-09-03', 'NASA', 'Utopia Planitia',
          'Saw frost on the ground in its first winter.',
          'NSSDCA; inside HiRISE PSP_001501_2280'),
        landing('Mars Pathfinder', 19.13, -33.22, '1997-07-04', 'NASA', 'Ares Vallis',
          'Airbag landing with Sojourner, the first rover on Mars.',
          'NASA JPL; inside HiRISE PSP_001890_1995'),
        landing('Spirit', -14.5718, 175.4785, '2004-01-04', 'NASA', 'Gusev crater',
          'Rover that found silica left by ancient hot springs.', 'NSSDCA'),
        landing('Opportunity', -1.9462, -5.5266, '2004-01-25', 'NASA', 'Meridiani Planum',
          'Rover that drove 45 km over 14 years.', 'NSSDCA (IAU 2000)'),
        landing('Curiosity', -4.5895, 137.4417, '2012-08-06', 'NASA', 'Gale crater',
          'Nuclear-powered rover climbing Mount Sharp.', 'NASA JPL (Bradbury Landing)'),
        landing('InSight', 4.5024, 135.6234, '2018-11-26', 'NASA', 'Elysium Planitia',
          'Seismometer lander that recorded more than 1,300 marsquakes.',
          'Golombek et al. 2020, located on HiRISE'),
        landing('Perseverance', 18.4447, 77.4508, '2021-02-18', 'NASA', 'Jezero crater',
          'Sample-caching rover; brought the Ingenuity helicopter.',
          'NASA JPL (Octavia E. Butler Landing)'),
        landing('Zhurong', 25.066, 109.925, '2021-05-14', 'CNSA', 'Utopia Planitia',
          'China\'s first Mars rover, from Tianwen-1.', 'CNSA; near HiRISE ESP_069665_2055'),
        feature('Olympus Mons', 18.65, -133.8, 'Mons', '22 km high, 600 km across',
          'The tallest volcano in the Solar System.', 2500),
        feature('Arsia Mons', -8.26, -120.09, 'Mons', '435 km across',
          'Southernmost of the three Tharsis volcanoes.', 2200),
        feature('Elysium Mons', 25.02, 147.21, 'Mons', '401 km across',
          'Largest volcano of the Elysium rise.', 2000),
        feature('Valles Marineris', -13.9, -59.2, 'Chasma system', '4,000 km long',
          'Canyon system as long as the United States is wide.', 6000),
        feature('Hellas Planitia', -42.4, 70.5, 'Impact basin', '2,300 km across',
          'Deepest low on Mars, more than 7 km down.', 5000),
        feature('Gale crater', -5.4, 137.8, 'Crater', '154 km across',
          'Holds Mount Sharp, where Curiosity climbs.', 900),
        feature('Jezero crater', 18.38, 77.58, 'Crater', '45 km across',
          'Ancient lake with a river delta, explored by Perseverance.', 400)
      ]
    }
  };

  function clone(v) { return JSON.parse(JSON.stringify(v)); }

  function key(name) {
    if (name === null || name === undefined) return '';
    return String(name).replace(/^\s+|\s+$/g, '').toLowerCase();
  }

  function config(name) {
    var k = key(name);
    if (!Object.prototype.hasOwnProperty.call(BODIES, k)) return null;
    var b = BODIES[k];
    return { name: k, label: b.label, radii: b.radii.slice(), imagery: b.imagery,
      maxLevel: b.maxLevel, credit: b.credit, sites: clone(b.sites) };
  }

  function bodyNoun(name) { return key(name) === 'moon' ? 'the Moon' : BODIES[key(name)].label; }

  function fmtLatLon(lat, lon, digits) {
    function part(v, pos, neg) {
      var a = Math.abs(v);
      return (digits === undefined ? String(a) : a.toFixed(digits)) + ' ' + (v < 0 ? neg : pos);
    }
    return part(lat, 'N', 'S') + ', ' + part(lon, 'E', 'W');
  }

  function siteRows(s) {
    var rows = [['LAT / LON', fmtLatLon(s.lat, s.lon)]];
    if (s.type === 'Landing site') {
      rows.push(['WHERE', s.region], ['LANDED', s.date], ['BY', s.by]);
    } else {
      rows.push(['KIND', s.kind], ['SIZE', s.size]);
    }
    rows.push(['ABOUT', s.note], ['SOURCE', s.source]);
    return rows.filter(function (r) { return r[1] !== undefined && r[1] !== null && r[1] !== ''; });
  }

  function ellipsoid(name) {
    var r = BODIES[key(name)].radii;
    return new Cesium.Ellipsoid(r[0], r[1], r[2]);
  }

  function slug(s) { return String(s).toLowerCase().replace(/[^a-z0-9]+/g, '-')
    .replace(/^-|-$/g, ''); }

  function addSites(viewer, name, ell) {
    var cfg = config(name);
    ell = ell || ellipsoid(name);
    var ds = new Cesium.CustomDataSource('sda-bodies-' + cfg.name);
    // features first, so a landing site's point draws on top of the crater it sits in
    var features = cfg.sites.filter(function (s) { return s.type !== 'Landing site'; });
    var landings = cfg.sites.filter(function (s) { return s.type === 'Landing site'; });
    features.concat(landings).forEach(function (s) {
      var isSite = s.type === 'Landing site';
      var color = Cesium.Color.fromCssColorString(isSite ? '#ffb000' : '#7fd4ff');
      ds.entities.add({
        id: 'body-' + cfg.name + '-' + slug(s.name),
        name: s.name,
        position: Cesium.Cartesian3.fromDegrees(s.lon, s.lat, 0, ell),
        point: { pixelSize: isSite ? 8 : 6, color: color,
          outlineColor: Cesium.Color.BLACK, outlineWidth: 1.5 },
        label: { text: s.name, font: (isSite ? '600 ' : '') + '11px JetBrains Mono, monospace',
          fillColor: color, outlineColor: Cesium.Color.BLACK, outlineWidth: 3,
          style: Cesium.LabelStyle ? Cesium.LabelStyle.FILL_AND_OUTLINE : undefined,
          // sites label above their point, features below, so a rover and the crater
          // it landed in (Curiosity in Gale, Perseverance in Jezero) never print over each other
          verticalOrigin: Cesium.VerticalOrigin
            ? (isSite ? Cesium.VerticalOrigin.BOTTOM : Cesium.VerticalOrigin.TOP) : undefined,
          pixelOffset: new Cesium.Cartesian2(0, isSite ? -9 : 9) },
        properties: { type: s.type, detail_rows: siteRows(s), lat: s.lat, lon: s.lon }
      });
    });
    viewer.dataSources.add(ds);
    return ds;
  }

  function card(entity) {
    if (!entity || !entity.properties) return null;
    var p = entity.properties;
    function get(k) {
      var v = p[k];
      return v && typeof v.getValue === 'function' ? v.getValue() : v;
    }
    var type = get('type');
    if (!type) return null;
    return { name: String(entity.name || 'Unknown'), type: String(type),
      rows: (get('detail_rows') || []).map(function (r) { return [String(r[0]), String(r[1])]; }) };
  }

  function tileStatus(name, failures) {
    if (!failures || failures < 3) return '';
    var src = key(name) === 'moon' ? 'NASA Moon Trek' : 'NASA Mars Trek';
    return src + ' did not send ' + failures + ' imagery tiles. The landing sites and named '
      + 'features still work; the surface fills in when Trek answers again.';
  }

  // Great-circle distance in km on the body's mean radius.
  function distanceKm(name, lat1, lon1, lat2, lon2) {
    var r = BODIES[key(name)].radii;
    var R = (r[0] + r[1] + r[2]) / 3000;
    var d = Math.PI / 180;
    var a = Math.sin((lat2 - lat1) * d / 2), b = Math.sin((lon2 - lon1) * d / 2);
    var h = a * a + Math.cos(lat1 * d) * Math.cos(lat2 * d) * b * b;
    return 2 * R * Math.asin(Math.min(1, Math.sqrt(h)));
  }

  function nearest(name, lat, lon) {
    var best = null;
    BODIES[key(name)].sites.forEach(function (s) {
      var km = distanceKm(name, lat, lon, s.lat, s.lon);
      if (!best || km < best.km) best = { site: s, km: km };
    });
    return best;
  }

  function fmtKm(km) {
    return km < 10 ? km.toFixed(1) + ' km' : Math.round(km).toLocaleString('en-US') + ' km';
  }

  function $(id) { return document.getElementById(id); }

  function siteFromSearch(name) {
    var search = (window.location && window.location.search) || '';
    var m = /[?&]site=([^&]+)/.exec(search);
    if (!m) return null;
    var want = slug(decodeURIComponent(m[1]));
    return BODIES[key(name)].sites.filter(function (s) { return slug(s.name) === want; })[0]
      || null;
  }

  function start(name) {
    var cfg = config(name);
    var status = $('status');
    if (!cfg) {
      if (status) {
        status.textContent = 'There is no globe for \'' + key(name).slice(0, 32)
          + '\'. Try the Moon or Mars.';
      }
      return null;
    }
    var body = BODIES[cfg.name];
    var ell = ellipsoid(cfg.name);
    // Cesium 1.119 reads Ellipsoid.default wherever an ellipsoid is not passed in
    // (camera defaults, picking, entity geometry), so it is set before the viewer exists.
    Cesium.Ellipsoid.default = ell;
    var provider = new Cesium.UrlTemplateImageryProvider({
      url: cfg.imagery,
      tilingScheme: new Cesium.GeographicTilingScheme({ ellipsoid: ell }),
      maximumLevel: cfg.maxLevel,
      credit: cfg.credit
    });
    var viewer = new Cesium.Viewer('cesiumContainer', {
      ellipsoid: ell,
      globe: new Cesium.Globe(ell),
      baseLayer: new Cesium.ImageryLayer(provider),
      // the Moon has no air; Mars gets Cesium's sky scaled to its own ellipsoid
      skyAtmosphere: cfg.name === 'moon' ? false : new Cesium.SkyAtmosphere(ell),
      animation: false, timeline: false, baseLayerPicker: false, geocoder: false,
      homeButton: false, sceneModePicker: false, navigationHelpButton: false,
      fullscreenButton: false, infoBox: false, selectionIndicator: false,
      creditContainer: document.createElement('div')
    });
    var scene = viewer.scene;
    var globe = scene.globe;
    // Earth's moon and Earth's day-night terminator mean nothing on another body.
    if (scene.moon) scene.moon.show = false;
    globe.enableLighting = false;
    globe.showGroundAtmosphere = false;
    if (scene.fog) scene.fog.enabled = false;
    globe.baseColor = Cesium.Color.fromCssColorString(body.baseColor);
    if (scene.skyAtmosphere && cfg.name === 'mars') {
      // Earth's blue limb turned to a thin butterscotch haze
      scene.skyAtmosphere.hueShift = 0.45;
      scene.skyAtmosphere.saturationShift = -0.25;
      scene.skyAtmosphere.brightnessShift = -0.35;
    }
    var R = Math.max(cfg.radii[0], cfg.radii[1], cfg.radii[2]);
    viewer.camera.setView({ destination: Cesium.Cartesian3.fromDegrees(body.home.lon,
      body.home.lat, R * 2.3, ell) });

    var title = $('body-title');
    if (title) title.textContent = cfg.label.toUpperCase();
    ['moon', 'mars'].forEach(function (b) {
      var a = $('sw-' + b);
      if (a) a.className = b === cfg.name ? 'active' : '';
    });

    var failures = 0;
    provider.errorEvent.addEventListener(function () {
      failures += 1;
      if (status) status.textContent = tileStatus(cfg.name, failures);
    });

    var ds = addSites(viewer, cfg.name, ell);
    var byName = {};
    ds.entities.values.forEach(function (e) { byName[e.name] = e; });

    var cardEl = $('card');
    function showCard(c) {
      if (!c || !cardEl) return;
      $('card-name').textContent = c.name;
      $('card-type').textContent = c.type;
      var rows = $('card-rows');
      rows.replaceChildren();
      (c.rows || []).forEach(function (r) {
        var row = document.createElement('div');
        row.className = 'info-row';
        var l = document.createElement('span');
        l.className = 'info-label'; l.textContent = r[0];
        var v = document.createElement('span');
        v.className = 'info-value'; v.textContent = r[1];
        row.appendChild(l); row.appendChild(v);
        rows.appendChild(row);
      });
      cardEl.className = 'hud panel';
    }
    function hideCard() { if (cardEl) cardEl.className = 'hud panel hidden'; }

    function surfaceCard(lat, lon) {
      var near = nearest(cfg.name, lat, lon);
      return { name: 'Point on ' + bodyNoun(cfg.name), type: 'Surface point',
        rows: [['LAT / LON', fmtLatLon(lat, lon, 4)],
          ['NEAREST', near.site.name + ', ' + fmtKm(near.km)],
          ['IMAGERY', cfg.credit.replace(/^Imagery: /, '')]] };
    }

    function focusSite(s) {
      var km = s.view_km || body.siteKm;
      viewer.camera.flyTo({ destination: Cesium.Cartesian3.fromDegrees(s.lon, s.lat,
        km * 1000, ell), duration: 2.0 });
      showCard(card(byName[s.name]));
    }

    function surfaceAt(pos) {
      var c = viewer.camera.pickEllipsoid(pos, ell);
      if (!c) return null;
      var g = ell.cartesianToCartographic(c);
      if (!g) return null;
      return { lat: g.latitude * 180 / Math.PI, lon: g.longitude * 180 / Math.PI };
    }

    var handler = new Cesium.ScreenSpaceEventHandler(scene.canvas);
    handler.setInputAction(function (click) {
      var picked = scene.pick(click.position);
      var c = card(picked && picked.id);
      if (c) { showCard(c); return; }
      var at = surfaceAt(click.position);
      if (at) showCard(surfaceCard(at.lat, at.lon));
      else hideCard();
    }, Cesium.ScreenSpaceEventType.LEFT_CLICK);
    var readout = $('readout');
    handler.setInputAction(function (move) {
      if (!readout) return;
      var at = surfaceAt(move.endPosition);
      readout.textContent = at ? fmtLatLon(at.lat, at.lon, 3) : '';
    }, Cesium.ScreenSpaceEventType.MOUSE_MOVE);

    var close = $('card-close');
    if (close) close.addEventListener('click', hideCard);
    document.addEventListener('keydown', function (e) { if (e.key === 'Escape') hideCard(); });

    var list = $('site-list');
    if (list) {
      list.replaceChildren();
      [['Landing site', 'LANDING SITES'], ['Named feature', 'NAMED FEATURES']]
        .forEach(function (g) {
          var group = body.sites.filter(function (s) { return s.type === g[0]; });
          if (!group.length) return;
          var h = document.createElement('h3');
          h.textContent = g[1] + ' (' + group.length + ')';
          list.appendChild(h);
          group.forEach(function (s) {
            var b = document.createElement('button');
            b.type = 'button';
            b.className = 'site-btn';
            b.title = 'Fly to ' + s.name;
            var n = document.createElement('span');
            n.textContent = s.name;
            var sub = document.createElement('span');
            sub.className = 'sub';
            sub.textContent = s.date ? s.date.slice(0, 4) : s.kind;
            b.appendChild(n); b.appendChild(sub);
            b.addEventListener('click', function () { focusSite(s); });
            list.appendChild(b);
          });
        });
    }

    var linked = siteFromSearch(cfg.name);
    if (linked) focusSite(linked);

    return { viewer: viewer, dataSource: ds, provider: provider, showCard: showCard,
      hideCard: hideCard, focusSite: focusSite };
  }

  window.SDABodies = {
    config: config,
    siteRows: siteRows,
    addSites: addSites,
    card: card,
    fmtLatLon: fmtLatLon,
    tileStatus: tileStatus,
    distanceKm: distanceKm,
    start: start
  };
})();
