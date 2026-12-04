// Who drew the map on screen. Every layer, terrain source and dataset that is
// drawn right now is named in the credit line, and nothing that is not: a base
// layer under an opaque close-up is out, and so are buildings before any load.
//
//   SDACredits.start(Cesium, viewer)   reads the globe twice a second
//   SDACredits.set(key, kind, text)    a source that is not an imagery layer
//                                      ('' takes it off), e.g. 'Buildings'
//   SDACredits.need(key, on)           Cesium's own box, with the Cesium ion and
//                                      Google logos, has to be on screen
//   SDACredits.barred('ai' | 'export') why this picture may not be sent or saved
//   SDACredits.list() / text()         what is named now
//
// The text goes to #basemap-credit, which the strip, the screenshot footer, the
// recorder and the share card all read. Cesium's box (#cesium-credits) shows
// whenever an ion token is in use or a module asks for it: both contracts
// require the logos in the main window.

(function (global) {
  'use strict';

  var EVERY_MS = 500;
  var m = { C: null, viewer: null, extra: {}, needs: {}, stale: false, last: null, timer: null };

  function plain(html) {
    return String(html || '').replace(/<[^>]*>/g, ' ').replace(/&copy;/g, '(c)').replace(/&amp;/g, '&')
      .replace(/\s+/g, ' ').trim();
  }

  function creditText(c) {
    if (!c) return '';
    return plain(typeof c === 'string' ? c : (c.html !== undefined ? c.html : c.text));
  }

  // Tiles the globe drew this frame; null when Cesium does not say.
  function drawnTiles(viewer) {
    try {
      var t = viewer.scene.globe._surface._tilesToRender;
      return t && t.length ? t : null;
    } catch (e) { return null; }
  }

  function touches(a, b) {
    return a.west < b.east && a.east > b.west && a.south < b.north && a.north > b.south;
  }

  // Inside both what the layer was cut to and what its source covers.
  function covers(layer, rect) {
    return [layer.rectangle, layer.imageryProvider.rectangle].every(function (r) {
      return !r || !rect || touches(r, rect);
    });
  }

  // Past 85 degrees the close-up has no picture, so what lies under it shows.
  function poleSeen(tiles) {
    return tiles.some(function (t) {
      return t.rectangle && Math.max(t.rectangle.north, -t.rectangle.south) > 1.4845;
    });
  }

  // The imagery layers that can be seen, bottom to top.
  function drawnLayers(viewer) {
    var all = viewer.imageryLayers;
    if (!all || (viewer.scene.globe && viewer.scene.globe.show === false)) return [];
    var tiles = drawnTiles(viewer);
    var out = [];
    for (var i = 0; i < all.length; i++) {
      var layer = all.get(i);
      if (!layer || layer.show === false || layer.alpha === 0 || !layer.imageryProvider) continue;
      var min = layer._minimumTerrainLevel;
      if (tiles) {
        var deep = min === undefined ? tiles : tiles.filter(function (t) { return t.level >= min; });
        if (!deep.length) continue;
        if (!deep.some(function (t) { return covers(layer, t.rectangle); })) continue;
        // An opaque close-up over every tile: nothing under it shows.
        if (min !== undefined && deep.length === tiles.length && !(layer.alpha < 1) &&
          !poleSeen(tiles)) out = [];
      }
      out.push(layer);
    }
    return out;
  }

  function list() {
    var out = [];
    var seen = {};
    function add(kind, text, full) {
      if (!text || seen[kind + text]) return;
      seen[kind + text] = true;
      out.push({ kind: kind, text: text, full: full || text });
    }
    if (m.viewer) {
      drawnLayers(m.viewer).forEach(function (l) { add('Imagery', creditText(l.imageryProvider.credit)); });
      var tp = m.viewer.terrainProvider;
      var globe = m.viewer.scene.globe;
      if (tp && !(globe && globe.show === false)) {
        var t = creditText(tp.credit);
        // Esri lists twenty agencies: the line carries the publisher, the card the whole list.
        if (t) add('Terrain', /GIS User Community|Esri/.test(t) ? 'Esri' : t.slice(0, 60), t);
        else if (m.C.Ion && m.C.Ion.defaultAccessToken && m.C.CesiumTerrainProvider &&
          bare(tp) instanceof m.C.CesiumTerrainProvider) add('Terrain', 'Cesium World Terrain');
      }
    }
    Object.keys(m.extra).forEach(function (k) { add(m.extra[k].kind, m.extra[k].text, m.extra[k].full); });
    return out;
  }

  function text() {
    var kinds = [];
    var by = {};
    list().forEach(function (c) {
      if (!by[c.kind]) { by[c.kind] = []; kinds.push(c.kind); }
      by[c.kind].push(c.text);
    });
    return kinds.map(function (k) { return k + ': ' + by[k].join('; '); }).join('. ');
  }

  // static/js/polarcaps.js wraps the terrain, and a wrapper is no CesiumTerrainProvider.
  function bare(tp) { return (tp && tp.sdaBase) || tp; }

  function logos() {
    if (Object.keys(m.needs).length) return true;
    return !!(m.C && m.C.Ion && m.C.Ion.defaultAccessToken);
  }

  // Cesium World Terrain is the only Cesium provider the page loads (worldview.html, maptools.js).
  function ionDrawn() {
    var tp = bare(m.viewer && m.viewer.terrainProvider);
    return !!(tp && m.C.CesiumTerrainProvider && tp instanceof m.C.CesiumTerrainProvider);
  }

  // Why the picture on screen may not be used, '' when it may. 'ai': sent to a model
  // (Cesium's terms bar its output and Google's there). 'export': saved as a file, printed
  // or filmed (Google's content may not leave the map).
  function barred(use) {
    if (m.needs.google || m.stale) {
      return use === 'ai'
        ? 'Google and Cesium do not allow their imagery to be sent to an AI model. Choose another basemap first.'
        : 'Google does not allow its 3D imagery to be saved, printed or recorded. Choose another basemap first.';
    }
    return use === 'ai' && ionDrawn()
      ? 'Cesium does not allow its terrain to be sent to an AI model. Turn terrain off first.' : '';
  }

  function update() {
    var doc = global.document;
    if (!doc || !m.viewer) return '';
    var now = text();
    var box = doc.getElementById('basemap-credit');
    if (box && now !== m.last) { box.textContent = now; m.last = now; }
    if (doc.body) {
      doc.body.classList.toggle('sda-logos', logos());
      doc.body.classList.toggle('sda-google', !!m.needs.google || m.stale);
    }
    return now;
  }

  function set(key, kind, textValue, full) {
    if (textValue) m.extra[key] = { kind: kind, text: textValue, full: full };
    else delete m.extra[key];
    update();
  }

  // Google is off, and the canvas still holds the frame it was in: that picture is barred
  // until the next one has been drawn.
  function lastFrame() {
    var scene = m.viewer && m.viewer.scene;
    if (!scene || !scene.postRender || m.stale) return;
    m.stale = true;
    var off = scene.postRender.addEventListener(function () {
      if (typeof off === 'function') off();
      m.stale = false;
      update();
    });
    if (typeof scene.requestRender === 'function') scene.requestRender();
  }

  function need(key, on) {
    var had = m.needs[key];
    if (on) m.needs[key] = true;
    else delete m.needs[key];
    if (key === 'google' && had && !on) lastFrame();
    update();
  }

  function start(C, viewer) {
    m.C = C;
    m.viewer = viewer;
    m.last = null;
    if (m.timer) global.clearInterval(m.timer);
    m.timer = global.setInterval(update, EVERY_MS);
    return update();
  }

  global.SDACredits = { start: start, set: set, need: need, list: list, text: text, logos: logos,
    barred: barred, update: update, plain: plain };
})(typeof window !== 'undefined' ? window : this);
