// One rule while Google's 3D tiles are drawn: nothing from OpenStreetMap or Esri with them.
//
// Google's terms allow no other map with its own, so the rule is closed by default. Every
// data source, entity and primitive in the scene is hidden while Google is on, unless the
// code that made it said it is neither (own()). A module written later that forgets this
// file draws nothing beside Google, which is the safe way to be wrong. The globe surface,
// with every imagery layer and the terrain, is off by then (buildings3d.js).
//
// Nothing of the person's is changed. A module's own switch on a data source or an entity
// still reads and writes what it wants; only what reaches the screen is held off, and the
// last wish is put back when Google goes off.
//
//   SDAPhotoRule.own(thing)        drawn from neither map: it may stay (returns thing)
//   SDAPhotoRule.mark(entity)      from a map, inside a data source that is not
//   SDAPhotoRule.start(C, viewer)
//   SDAPhotoRule.set(on)           buildings3d.js, when Google's tiles show and go
//   SDAPhotoRule.on()              for what is not in the scene: lists, cards, requests
//   SDAPhotoRule.panel(name, el)   marks a sidebar panel that lists OpenStreetMap or Esri data
//   SDAPhotoRule.card(el)          marks a card or a list that does
//   SDAPhotoRule.SOURCES           what each module draws, checked by tests/test_globe_photorule.py

(function (global) {
  'use strict';

  // 'map': OpenStreetMap or Esri content, in the scene or in its panel. 'mixed': some of it is,
  // and the module itself marks what is not. 'own': none of it is. 'city': Google's own switch.
  var SOURCES = {
    aircraftcard: 'own', airportboard: 'own', areasearch: 'map', aurora: 'own', aviation: 'mixed', avwx: 'own',
    backcountry: 'map', bodies: 'own', buildings3d: 'city', cadastre: 'map', cameras: 'own', camview: 'map',
    camwall: 'own', casnow: 'own', clouds: 'own', conflict: 'mixed', conjactions: 'own', conjheat: 'own', datalayers: 'mixed',
    digest: 'own', directions: 'map', exporter: 'own', flightsim: 'mixed', forecast: 'own', imagehistory: 'map',
    importer: 'map', infra: 'map', intel: 'own', knowledge: 'own', landclassify: 'map', layers: 'mixed',
    loops: 'own', mapsoverlays: 'map', maptools: 'mixed', marine: 'mixed', maritime: 'own', models: 'own',
    mylocation: 'own', nasaimagery: 'own', observing: 'map', offline: 'mixed', omnisearch: 'map', orbitviz: 'own',
    passpanel: 'own', peakfinder: 'map', peaks: 'map', placelabels: 'map', places: 'map', playback: 'own',
    pointforecast: 'own', polarcaps: 'own', reflayers: 'map', sitewatch: 'own', skyevents: 'own', skyview: 'own',
    solar: 'map', streetlevel: 'map', summit: 'map', sunshadow: 'map', tactical: 'own', terrainviz: 'map',
    viewshed: 'map', visuals: 'own', watch: 'own', weather: 'own', whatshere: 'map'
  };

  // The page's own entities that come from no map: satellites, orbits, conjunctions, sensors.
  var OWN_TYPES = { orbit: true, satellite: true, conjunction: true, military: true, aircraft: true, earthquake: true,
    sensor: true, 'sensor-fov': true };

  var m = { C: null, viewer: null, on: false, mine: new WeakSet(), held: [], heldSet: new WeakSet(), unhook: [], marked: [] };

  function own(thing) {
    if (thing && typeof thing === 'object') m.mine.add(thing);
    return thing;
  }

  function mark(entity) {
    m.marked.push(entity);
    if (m.on) hold(entity);
    return entity;
  }

  function typeOf(entity) {
    try {
      var t = entity.properties && entity.properties.type;
      if (t && typeof t.getValue === 'function') t = t.getValue();
      return String(t || '');
    } catch (e) { return ''; }
  }

  function isOwn(entity) {
    if (m.mine.has(entity)) return true;
    if (OWN_TYPES[typeOf(entity)] !== true) return false;
    m.mine.add(entity);
    return true;
  }

  function inherited(thing, key) {
    for (var p = Object.getPrototypeOf(thing); p; p = Object.getPrototypeOf(p)) {
      var d = Object.getOwnPropertyDescriptor(p, key);
      if (d) return d.set ? d : null;
    }
    return null;
  }

  // Off the screen, with its module's own wish kept and answered where it can be.
  function hold(thing) {
    if (!thing || m.mine.has(thing) || m.heldSet.has(thing)) return;
    var h = { thing: thing, want: thing.show !== false, proto: inherited(thing, 'show') };
    var accessor = { configurable: true, enumerable: true, set: function (v) { h.want = v !== false; } };
    try {
      if (h.proto) {
        // A Cesium accessor: the value behind it is what is drawn.
        h.proto.set.call(thing, false);
        accessor.get = function () { return h.want; };
      } else {
        // A plain field, which the drawing code reads itself.
        accessor.get = function () { return false; };
      }
      Object.defineProperty(thing, 'show', accessor);
    } catch (e) {
      try { thing.show = false; } catch (err) { return; }
    }
    m.heldSet.add(thing);
    m.held.push(h);
  }

  function letGo(h) {
    try { delete h.thing.show; } catch (e) { /* sealed */ }
    try { h.thing.show = h.want; } catch (e) { /* destroyed meanwhile */ }
  }

  function eachOf(coll, fn) {
    if (!coll) return;
    for (var i = 0; i < coll.length; i++) {
      var x = coll.get(i);
      if (x) fn(x);
    }
  }

  function entities() {
    var list = m.viewer.entities && m.viewer.entities.values;
    for (var i = 0; list && i < list.length; i++) if (!isOwn(list[i])) hold(list[i]);
  }

  // Cesium's own collections (the viewer's entities, Google's tiles) are its business.
  function sweep() {
    if (!m.on || !m.viewer) return;
    var scene = m.viewer.scene;
    eachOf(m.viewer.dataSources, function (ds) { hold(ds); });
    entities();
    m.marked.forEach(hold);
    [scene.primitives, scene.groundPrimitives].forEach(function (coll) {
      eachOf(coll, function (p) { if (!cesiums(p)) hold(p); });
    });
  }

  // The collections Cesium's own data source display puts in the scene.
  function cesiums(p) {
    var display = m.viewer.dataSourceDisplay;
    return p === (display && display._primitives) || p === (display && display._groundPrimitives);
  }

  function hook(evt, fn) {
    if (!evt || typeof evt.addEventListener !== 'function') return;
    var off = evt.addEventListener(fn);
    m.unhook.push(typeof off === 'function' ? off : function () { evt.removeEventListener(fn); });
  }

  // With the rule, not in the theme's stylesheet: it holds in any look the page has.
  var STYLE = 'body.sda-photoreal [data-map-source="card"] { display: none !important; }' +
    'body.sda-photoreal [data-map-source="panel"] .panel-body > * { display: none !important; }' +
    'body.sda-photoreal [data-map-source="panel"] .panel-body::before {' +
    ' content: "Off while Google\'s 3D imagery is on: its terms allow no OpenStreetMap or Esri content with it.";' +
    ' display: block; padding: 4px 0; font-size: 12px; line-height: 1.4; opacity: 0.8; }';

  function style() {
    var doc = global.document;
    if (!doc || !doc.head || typeof doc.createElement !== 'function' || m.styled) return;
    m.styled = doc.createElement('style');
    m.styled.textContent = STYLE;
    doc.head.appendChild(m.styled);
  }

  function paint() {
    var body = global.document && global.document.body;
    style();
    if (body) body.classList.toggle('sda-photoreal', m.on);
  }

  function set(on) {
    on = !!on;
    if (on === m.on) return m.on;
    m.on = on;
    if (on && m.viewer) {
      sweep();
      // What is added meanwhile goes before it is drawn, not a frame later.
      hook(m.viewer.entities && m.viewer.entities.collectionChanged, entities);
      hook(m.viewer.dataSources && m.viewer.dataSources.dataSourceAdded, function (c, ds) { hold(ds); });
      hook(m.viewer.scene.preUpdate, sweep);
      hook(m.viewer.scene.preRender, sweep);
      if (typeof global.deselectEntity === 'function') {
        try { global.deselectEntity(); } catch (e) { /* no card was open */ }
      }
    }
    if (!on) {
      m.unhook.splice(0).forEach(function (off) { try { off(); } catch (e) { /* gone */ } });
      m.held.splice(0).forEach(letGo);
      m.heldSet = new WeakSet();
    }
    paint();
    return m.on;
  }

  function start(C, viewer) {
    var was = m.on;
    if (was) set(false);
    m.C = C;
    m.viewer = viewer;
    if (was) set(true);
    return true;
  }

  // 'ext-infra' and the like: the list in it is as much the map's as the dots.
  function panel(name, el) {
    var key = String(name || '').replace(/^SDA/, '').toLowerCase();
    if (SOURCES[key] !== 'map' || !el || typeof el.setAttribute !== 'function') return false;
    el.setAttribute('data-map-source', 'panel');
    return true;
  }

  function card(el) {
    if (el && typeof el.setAttribute === 'function') el.setAttribute('data-map-source', 'card');
    return el;
  }

  global.SDAPhotoRule = { own: own, mark: mark, start: start, set: set, panel: panel, card: card, SOURCES: SOURCES,
    ready: function () { return !!m.viewer; },
    on: function () { return m.on; }, held: function () { return m.held.length; } };
})(typeof window !== 'undefined' ? window : this);
