/* gpuname.js: which graphics card is drawing the globe, and what to do when it is the slow one.
 *
 * A laptop with two graphics cards gives a browser the weak one unless Windows is told
 * otherwise, and a browser with hardware acceleration off draws on the processor. Either
 * way the globe runs at a fraction of what the machine can do and nothing on the page says
 * why (measured here on 2026-11-29: the same view at 9 fps on the built-in card and 60 on
 * the other). The browser does say which card it has: this reads that name once, off the
 * context the globe already draws with, and sorts it into software, built-in, separate or
 * unknown. Unknown says nothing: a phone's or a Mac's one card is the only card it has.
 *
 * Nothing is sent anywhere and nothing is kept but the fact that the advice was shown.
 */
(function (global) {
  'use strict';

  var SOFTWARE = /swiftshader|llvmpipe|softpipe|software|basic render|\bwarp\b/i;
  // Separate is tried first: Arc and Iris Xe MAX are Intel's cards, not its built-in graphics.
  var SEPARATE = /nvidia|geforce|\brtx\b|\bgtx\b|quadro|radeon(\(tm\))?\s+(rx|pro)\b|\barc\b|firepro|xe\s+max/i;
  var BUILT_IN = /intel|\buhd\b|\biris\b|hd graphics|radeon(\(tm\))?\s+(graphics|vega\s+\d|\d{3}m\b)/i;
  var NO_NAME = /^(webkit webgl|mozilla|)$/i;      // what a browser says when it will not say

  // The name the browser gives, or '' where it gives none.
  function raw(gl) {
    if (!gl || typeof gl.getParameter !== 'function') return '';
    var name = '';
    try {
      // Firefox names the card here and warns in the console when asked the other way.
      if (gl.RENDERER) name = gl.getParameter(gl.RENDERER);
      if (typeof name !== 'string' || NO_NAME.test(name.trim())) {
        var ext = typeof gl.getExtension === 'function' ? gl.getExtension('WEBGL_debug_renderer_info') : null;
        if (ext && ext.UNMASKED_RENDERER_WEBGL) name = gl.getParameter(ext.UNMASKED_RENDERER_WEBGL);
      }
    } catch (err) {
      name = '';
    }
    return typeof name === 'string' && !NO_NAME.test(name.trim()) ? name.slice(0, 300) : '';
  }

  // 'ANGLE (Intel, Intel(R) UHD Graphics (0x00009BC4) Direct3D11 vs_5_0 ps_5_0, D3D11)'
  // as 'Intel UHD Graphics'.
  function shortName(name) {
    var s = String(name || '').replace(/,\s*or similar\s*$/i, '').trim();
    var angle = /^ANGLE \((.*)\)$/.exec(s);
    if (angle) {
      // Maker first, then the card, then (not in Firefox) how it is driven. A maker's
      // own comma ("VMware, Inc.") leaves a word of it at the front of the card.
      var parts = angle[1].split(', ');
      if (parts.length > 2) parts.pop();
      if (parts.length > 1) parts.shift();
      s = parts.join(', ').replace(/^(Inc\.?|Corporation|Corp\.?|Ltd\.?),\s*/i, '');
    }
    var soft = /swiftshader|llvmpipe|softpipe|microsoft basic render driver/i.exec(s);
    if (soft) return soft[0];
    s = s.replace(/ANGLE Metal Renderer:\s*/i, '')
      .replace(/\s*\(0x[0-9a-f]+\)/ig, '')
      .replace(/\s+(Direct3D|OpenGL|Vulkan|D3D)\d*.*$/i, '')
      .replace(/\/(PCIe|SSE2).*$/i, '')
      .replace(/\((R|TM|C)\)/ig, '')
      .replace(/^Mesa\s+/i, '')
      .replace(/\s*\([^)]*\)\s*$/, '')
      .replace(/\s{2,}/g, ' ')
      .trim();
    return s.replace(/^(NVIDIA|AMD|Intel)\s+\1\b/i, '$1').slice(0, 60);
  }

  function kind(name) {
    var s = String(name || '');
    if (!s) return 'unknown';
    if (SOFTWARE.test(s)) return 'software';
    if (SEPARATE.test(s)) return 'separate';
    if (BUILT_IN.test(s)) return 'built-in';
    return 'unknown';
  }

  function onWindows() {
    var nav = global.navigator || {};
    return /windows/i.test(String(nav.userAgent || '') + ' ' + String(nav.platform || ''));
  }

  // What to tell the person, or '' when there is nothing to do.
  function advice(what, name, windows) {
    if (what === 'software') {
      return 'This browser is drawing the globe without the graphics card (' + (name || 'software') +
        '), so it will be slow. Turn on hardware acceleration in the browser\'s settings and restart it.';
    }
    if (what === 'built-in') {
      return 'The globe is running on this computer\'s built-in graphics (' + name + '). If it also has ' +
        'a separate graphics card, ' + (windows
          ? 'open Windows Settings, System, Display, Graphics, set this browser to High performance, ' +
            'then restart the browser.'
          : 'set this browser to use it, then restart the browser.');
    }
    return '';
  }

  function read(scene) {
    var gl = null;
    try {
      gl = scene && scene.context && scene.context._gl;
      if (!gl && scene && scene.canvas && typeof scene.canvas.getContext === 'function') {
        // The canvas hands back the context it already has; a second kind would be null.
        gl = scene.canvas.getContext('webgl2') || scene.canvas.getContext('webgl');
      }
    } catch (err) {
      gl = null;
    }
    var full = raw(gl);
    var what = kind(full);
    var name = shortName(full);
    return { raw: full, name: name, kind: what, advice: advice(what, name, onWindows()) };
  }

  global.SDAGpuName = { raw: raw, shortName: shortName, kind: kind, advice: advice, read: read };
})(typeof window !== 'undefined' ? window : globalThis);
