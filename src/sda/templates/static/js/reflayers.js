// Roads, borders and place names over the imagery, in Google Earth's three map
// styles:
//
//   Clean        the imagery alone
//   Exploration  country and state borders, place names (the default, as in
//                Google Earth)
//   Everything   the same plus roads, road names and shields
//
// Both overlays are Esri's keyless ArcGIS Online reference services: transparent
// 256 px PNG tiles on the same Web Mercator {z}/{y}/{x} grid as Esri World
// Imagery, made to be drawn over imagery. Their terms ask for the credit line
// this panel shows under the buttons.
//
// The overlays sit directly above the basemap (and above a night-lights layer,
// which is part of the ground picture) and below every data overlay: radar,
// dated NASA imagery, clouds. Roads go under place names, as in Esri's own
// hybrid map, so a road line never crosses out a town's name. They lay over
// whichever basemap is active; the basemaps that already carry their own labels
// (HYBRID, STREETS, TOPO, DARK) get none, so nothing is drawn twice. HYBRID
// stays as a basemap for share links (ruling R5).
//
// A label is raster text, not a feature: Esri's tiled reference services do not
// answer identify, so clicking a name says nothing of its own. The name is the
// label; a right-click on it opens "What's here?" (whatshere.js) with the place.
//
// The choice is kept in localStorage under 'sda.reflayers.v1'.
//
// Page wiring: listed in EXTENSIONS with the mount div 'ext-reflayers' inside
// the basemap panel; setBasemap() calls SDARefLayers.basemapChanged(name, layers).

(function (global) {
  'use strict';

  var STORE_KEY = 'sda.reflayers.v1';
  var ESRI = 'https://services.arcgisonline.com/ArcGIS/rest/services/Reference/';
  var URLS = {
    places: ESRI + 'World_Boundaries_and_Places/MapServer/tile/{z}/{y}/{x}',
    roads: ESRI + 'World_Transportation/MapServer/tile/{z}/{y}/{x}'
  };
  // Each service's copyrightText, as its MapServer?f=json reports it.
  var CREDITS = {
    places: 'Esri, HERE, Garmin, (c) OpenStreetMap contributors, and the GIS user community',
    roads: 'Esri, HERE, Garmin, (c) OpenStreetMap contributors'
  };
  var CREDIT_LINE = 'Labels, borders and roads: Esri, HERE, Garmin, ' +
    '(c) OpenStreetMap contributors, and the GIS user community';
  // Bottom to top: roads under place names.
  var ORDER = ['roads', 'places'];
  var MAX_LEVEL = 19;
  var STYLES = ['clean', 'exploration', 'everything'];
  var DEFAULT_STYLE = 'exploration';
  var PRESETS = {
    clean: { places: false, roads: false },
    exploration: { places: true, roads: false },
    everything: { places: true, roads: true }
  };
  var LABELS = { clean: 'CLEAN', exploration: 'EXPLORATION', everything: 'EVERYTHING' };
  var TITLES = {
    clean: 'Imagery only, no labels',
    exploration: 'Borders and place names over the imagery',
    everything: 'Borders, place names, roads and road names over the imagery'
  };
  // Basemaps whose own tiles already carry names and roads.
  var OWN_LABELS = { hybrid: true, streets: true, topo: true, dark: true };

  var m = {
    ctx: null, viewer: null, style: DEFAULT_STYLE,
    basemap: null, basemapLayers: [],
    layers: { places: null, roads: null },
    placesHidden: false,
    ui: null
  };

  function own(obj, key) { return Object.prototype.hasOwnProperty.call(obj, key); }

  // The overlay switches for a style name; an unknown name (a stale store, a
  // hostile link) is Clean.
  function preset(name) {
    var p = own(PRESETS, name) ? PRESETS[name] : PRESETS.clean;
    return { places: p.places, roads: p.roads };
  }

  function loadStyle() {
    try {
      var raw = global.localStorage && global.localStorage.getItem(STORE_KEY);
      var j = raw ? JSON.parse(raw) : null;
      if (j && own(PRESETS, j.style)) return j.style;
    } catch (e) { /* private window or bad JSON: the default */ }
    return DEFAULT_STYLE;
  }

  function saveStyle(name) {
    try {
      if (global.localStorage) global.localStorage.setItem(STORE_KEY, JSON.stringify({ style: name }));
    } catch (e) { /* storage full or blocked: the choice lasts this page only */ }
  }

  function makeLayer(kind) {
    var C = global.Cesium;
    var provider = new C.UrlTemplateImageryProvider({
      url: URLS[kind],
      maximumLevel: MAX_LEVEL,
      credit: new C.Credit(CREDITS[kind])
    });
    var layer = new C.ImageryLayer(provider);
    // Labels stay at full strength on the night side of a lit globe.
    layer.dayAlpha = 1.0;
    layer.nightAlpha = 1.0;
    layer._sdaRef = kind;
    return layer;
  }

  // Index just above the ground picture: the basemap's own layers and any
  // night-only city lights layer (dayAlpha 0) that visuals.js lays over it.
  function groundTop(coll) {
    var top = -1;
    for (var i = 0; i < coll.length; i++) {
      var layer = coll.get(i);
      if (!layer || layer._sdaRef) continue;
      if (m.basemapLayers.indexOf(layer) >= 0 || layer.dayAlpha === 0) top = i;
    }
    if (top < 0 && !m.basemapLayers.length && coll.length) top = 0;
    return top + 1;
  }

  function wanted(state) {
    var skip = !!(m.basemap && OWN_LABELS[m.basemap]);
    return { places: !!(state && state.places) && !skip, roads: !!(state && state.roads) && !skip };
  }

  // Lays the overlays the state asks for directly above the basemap and below
  // every data overlay; drops the ones it does not. Returns what is drawn.
  function apply(viewer, state) {
    var coll = viewer && viewer.imageryLayers;
    if (!coll || !global.Cesium) return { places: false, roads: false };
    var want = wanted(state);
    ORDER.forEach(function (kind) {
      var layer = m.layers[kind];
      if (!layer) return;
      if (coll.contains(layer)) coll.remove(layer, !want[kind]);
      if (!want[kind]) m.layers[kind] = null;
    });
    var at = groundTop(coll);
    ORDER.forEach(function (kind) {
      if (!want[kind]) return;
      if (!m.layers[kind]) m.layers[kind] = makeLayer(kind);
      coll.add(m.layers[kind], Math.min(at, coll.length));
      if (kind === 'places') m.layers.places.show = !m.placesHidden;
      at += 1;
    });
    return want;
  }

  function render() {
    if (!m.ui) return;
    m.ui.buttons.forEach(function (b) {
      b.classList.toggle('active', b.getAttribute('data-mapstyle') === m.style);
    });
    var drawn = !!(m.layers.places || m.layers.roads);
    if (m.style !== 'clean' && m.basemap && OWN_LABELS[m.basemap]) {
      m.ui.note.textContent = 'This basemap draws its own names and roads.';
    } else {
      m.ui.note.textContent = drawn ? CREDIT_LINE : '';
    }
  }

  function setStyle(name, quiet) {
    if (!own(PRESETS, name)) return false;
    m.style = name;
    saveStyle(name);
    if (m.viewer) apply(m.viewer, preset(name));
    render();
    if (!quiet && m.ctx && m.ctx.addIntelItem) m.ctx.addIntelItem('Map style: ' + LABELS[name]);
    return true;
  }

  // Called by the page's setBasemap() after it swaps the basemap layers. The
  // overlays already sit above the new basemap (it is inserted from index 0);
  // this drops or restores them for basemaps that carry their own labels.
  function basemapChanged(name, layers) {
    m.basemap = name || null;
    m.basemapLayers = Array.isArray(layers) ? layers.slice() : [];
    if (m.viewer) apply(m.viewer, preset(m.style));
    render();
  }

  // placelabels.js draws standing names over a tilted view and hides these
  // flat ones meanwhile; the layer and the chosen style stay as they are.
  function hidePlaces(on) {
    m.placesHidden = !!on;
    if (m.layers.places) m.layers.places.show = !m.placesHidden;
    if (m.ui && m.layers.places) {
      var pl = global.SDAPlaceLabels;
      m.ui.note.textContent = CREDIT_LINE + (m.placesHidden && pl ? '. ' + pl.CREDIT : '');
    }
  }

  function buildUi(mount) {
    var doc = global.document;
    while (mount.children && mount.children.length) mount.removeChild(mount.children[0]);
    var head = doc.createElement('div');
    head.textContent = 'MAP STYLE';
    head.style.cssText = 'margin-top: 8px; font-size: 9px; letter-spacing: 1px; opacity: 0.7;';
    var row = doc.createElement('div');
    row.className = 'mode-buttons';
    row.style.gridTemplateColumns = '1fr 1fr 1fr';
    var buttons = STYLES.map(function (name) {
      var b = doc.createElement('button');
      b.className = 'mode-btn';
      b.setAttribute('data-mapstyle', name);
      b.title = TITLES[name];
      b.textContent = LABELS[name];
      b.addEventListener('click', function () { setStyle(name); });
      row.appendChild(b);
      return b;
    });
    var note = doc.createElement('div');
    note.style.cssText = 'margin-top: 4px; font-size: 9px; opacity: 0.6;';
    mount.appendChild(head);
    mount.appendChild(row);
    mount.appendChild(note);
    return { buttons: buttons, note: note };
  }

  function init(ctx) {
    m.ctx = ctx || null;
    m.viewer = ctx && ctx.viewer ? ctx.viewer : null;
    m.layers = { places: null, roads: null };
    m.style = loadStyle();
    m.ui = ctx && ctx.mount ? buildUi(ctx.mount) : null;
    if (m.viewer) apply(m.viewer, preset(m.style));
    render();
  }

  function setEnabled(on) { setStyle(on ? (m.style === 'clean' ? DEFAULT_STYLE : m.style) : 'clean', true); }

  global.SDARefLayers = {
    URLS: URLS,
    STORE_KEY: STORE_KEY,
    STYLES: STYLES.slice(),
    preset: preset,
    apply: apply,
    init: init,
    setEnabled: setEnabled,
    setStyle: setStyle,
    style: function () { return m.style; },
    hidePlaces: hidePlaces,
    labelsWanted: function () { return wanted(preset(m.style)).places; },
    basemapChanged: basemapChanged,
    drawn: function () { return { places: !!m.layers.places, roads: !!m.layers.roads }; }
  };
})(typeof window !== 'undefined' ? window : this);
