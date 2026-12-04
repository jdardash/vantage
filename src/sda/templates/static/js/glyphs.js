/* glyphs.js: the letters of the map's labels are drawn without asking the graphics card back.
 *
 * Cesium 1.119 draws each new letter of a label on a 2D canvas of its own and reads the
 * pixels back three times (once to measure it, twice to make its distance field). A 2D
 * canvas lives on the graphics card unless it is told it will be read, so every read
 * waited for the card: about 2.5 ms a letter, and the 47 letters of a city's place names
 * arriving in one frame stopped the map for 120 ms (tools/trace.py in the brief,
 * 2026-11-29: 143 getImageData calls in one 264 ms frame).
 *
 * While a label collection is updating, a 2D context asked for with no options is asked
 * for with willReadFrequently, which keeps that canvas in memory. Later Cesium releases
 * ask for the same thing themselves. Nothing else on the page is touched: outside a label
 * collection's update the call goes through as it was made.
 */
(function (global) {
  'use strict';

  var state = null;

  function install() {
    if (state) return true;
    var C = global.Cesium;
    var H = global.HTMLCanvasElement;
    var labels = C && C.LabelCollection && C.LabelCollection.prototype;
    if (!labels || typeof labels.update !== 'function' || !H || !H.prototype ||
        typeof H.prototype.getContext !== 'function') return false;
    var s = state = { canvas: H.prototype, labels: labels, getContext: H.prototype.getContext,
      update: labels.update, depth: 0, kept: 0 };
    s.wrappedGet = H.prototype.getContext = function (type, options) {
      if (s.depth > 0 && type === '2d' && options === undefined) {
        s.kept++;
        return s.getContext.call(this, type, { willReadFrequently: true });
      }
      return s.getContext.apply(this, arguments);
    };
    s.wrappedUpdate = labels.update = function () {
      s.depth++;
      try { return s.update.apply(this, arguments); } finally { s.depth--; }
    };
    return true;
  }

  function uninstall() {
    var s = state;
    if (!s) return;
    state = null;
    if (s.canvas.getContext === s.wrappedGet) s.canvas.getContext = s.getContext;
    if (s.labels.update === s.wrappedUpdate) s.labels.update = s.update;
  }

  function stats() { return state ? { on: true, kept: state.kept } : { on: false }; }

  var api = { install: install, uninstall: uninstall, stats: stats };
  global.SDAGlyphs = api;
  if (typeof module !== 'undefined' && module.exports) module.exports = api;
})(typeof window !== 'undefined' ? window : globalThis);
