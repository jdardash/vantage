// Visual quality for the Vantage globe: sun lighting from the simulation
// clock, city lights on the night side with a soft glow, ground atmosphere,
// fog, FXAA, and a LOW / MEDIUM / HIGH preset whose render scale follows the
// measured frame rate.
//
// The sun: Cesium places it from the clock it renders with, and on this page
// that is the simulation clock (simNow), so scrubbing or speeding time sweeps
// the terminator; nothing here computes a sun position of its own. Lighting
// is re-asserted after every basemap change, because setBasemap() writes
// globe.enableLighting from its registry entry.
//
// The glow is a post-process composite of our own (bright pass, two blur
// passes at half resolution, a screen blend), modelled on the shape of
// Cesium's own bloom stage (PostProcessStageLibrary.createBloomStage, Apache
// 2.0). Cesium's built-in bloom stays with the page's detection-glow control.
// The bright pass keeps warm, bright pixels on the night side of the globe
// only: each pixel's view ray is intersected with a sphere and the surface
// normal compared with the sun direction, so desert sand by day and amber
// labels do not glow. A render error removes the stages and says so.
//
// Night never hides the view. Sun-driven atmosphere and fog come out black
// on the night side, and the sun as scene.light leaves models and 3D tiles
// black too. So below FADES.lightingOut ('sun-close') the atmosphere is lit
// from the camera and scene.light is a DirectionalLight that follows the
// camera (the "flashlight" of Cesium's lighting sandcastle); above 2,200 km
// ('sun-far') the sun lights everything as before. "Always daylight" (the
// DAY button) drops the night side at every height ('daylight').
//
// Shaders keep to constructs that compile under GLSL ES 1.00 and 3.00, as the
// page's styles.js does. Text is only ever set with textContent.

(function (global) {
  'use strict';

  var PANEL_TITLE = 'Visual quality';
  var STYLE_ID = 'sda-visuals-style';
  var STORE_KEY = 'sda.visuals.v1';
  var STORE_REV = 2;
  var FPS_WINDOW_MS = 2000;
  var BASEMAP_CHECK_MS = 1000;
  var MIN_SCALE = 0.5;
  var STEP_DOWN = 0.15;
  var STEP_UP = 0.1;
  var LOW_FPS = 28;
  var HIGH_FPS = 50;
  var LOW_WINDOWS = 2;
  var HIGH_WINDOWS = 3;

  // scale: resolutionScale ceiling; native: draw at device pixels (retina).
  var PRESETS = {
    low: { label: 'LOW', scale: 0.75, native: false, fxaa: false, glow: false, sse: 3,
      perFragment: false, models: 'low' },
    medium: { label: 'MEDIUM', scale: 1.0, native: false, fxaa: true, glow: true, sse: 2,
      perFragment: false, models: 'medium' },
    high: { label: 'HIGH', scale: 1.0, native: true, fxaa: true, glow: true, sse: 1.5,
      perFragment: true, models: 'high' }
  };

  // A view that stands still is drawn at the screen's own pixels, up to this many of them
  // and to a pixel for each half point: a phone at CSS pixels is a third of its screen.
  var REST_RATIO = 2;
  var REST_PIXELS = 3.5e6;
  var REST_SLOW_FPS = 8;
  var SLOW_CARD_WINDOWS = 5;      // 10 s under LOW_FPS while moving before built-in graphics are named
  var PAUSE_MS = 1000;            // a gap this long between frames is a tab that was away, not a slow card
  var CARD_TOLD_KEY = 'sda.visuals.cardtold';
  var CARD_SNACK_MS = 15000;

  function restScale(p, dpr, cssPixels) {
    if (p.native) return p.scale;
    var ratio = Math.min(REST_RATIO, dpr > 0 ? dpr : 1);
    if (cssPixels > 0) ratio = Math.min(ratio, Math.sqrt(REST_PIXELS / cssPixels));
    return Math.max(p.scale, Math.round(ratio * 100) / 100);
  }

  var STILL_MS = 350;
  var LOW_FOG = 0.6;
  var DETAIL_BELOW_M = 60000;
  var DETAIL_ABOVE_PITCH = -55 * Math.PI / 180;

  // Screen-space error for the globe: two thirds of the preset's when the view
  // is low, tilted and still.
  function detailSse(sse, still, heightM, pitch) {
    return still && heightM < DETAIL_BELOW_M && typeof pitch === 'number' && pitch > DETAIL_ABOVE_PITCH
      ? Math.max(1, sse * 2 / 3) : sse;
  }

  // Daylight is the default, as on any map: the night side is a choice, not something
  // that hides half the planet from whoever opens the page at 06:40 UTC.
  var DEFAULT_OPTS = { daylight: true, lighting: true, cityLights: true, atmosphere: true, fog: true,
    fxaa: true, glow: true, sunMoon: true };

  var OPTION_LABELS = [
    ['daylight', 'Always daylight',
      'Ignore the time of day: no night side, no dark haze; buildings and models lit from where you look'],
    ['lighting', 'Sun lighting from the sim clock',
      'Day and night follow the simulation time; close in, the ground stays lit'],
    ['cityLights', 'City lights on the night side', 'NASA Black Marble (GIBS) under the dark side'],
    ['atmosphere', 'Atmosphere', 'Ground atmosphere lit from the sun'],
    ['fog', 'Fog', 'Haze toward the horizon; also skips far tiles'],
    ['fxaa', 'Anti-aliasing (FXAA)', 'Smooths edges of orbits, lines and models'],
    ['glow', 'City-light glow', 'Soft bloom on bright city lights at night'],
    ['sunMoon', 'Sun and Moon', 'Drawn where they are at the sim time; click either to see what it is']
  ];

  // Lighting fades out below these camera heights so a close view stays lit.
  // The night pair is measured from the Earth's centre and works the other way: at
  // nightFadeOut the dark side shows its imagery and city lights in full, at
  // nightFadeIn only a twentieth of them. At 2,000 and 6,000 km the whole far view
  // sat past the dark end, so the night side was plain black.
  var FADES = { lightingOut: 2.0e6, lightingIn: 6.0e6, nightOut: 1.0e7, nightIn: 2.0e8 };
  var CITY_LIGHT_BRIGHTNESS = 3.0;
  // Coming back out, the sun takes over again only above lightingOut * this.
  var CLOSE_HYSTERESIS = 1.1;
  // Cesium's SunLight shines at 2.0; the flashlight matches it.
  var FLASHLIGHT_INTENSITY = 2.0;

  var BRIGHT_SHADER = [
    'uniform sampler2D colorTexture;',
    'uniform float threshold;',
    'uniform float nightOnly;',
    'in vec2 v_textureCoordinates;',
    'float sdaNightSide(vec2 uv) {',
    '  vec4 p = czm_inverseProjection * vec4(uv * 2.0 - 1.0, 1.0, 1.0);',
    '  vec3 dir = normalize(p.xyz / p.w);',
    '  vec3 c = (czm_view * vec4(0.0, 0.0, 0.0, 1.0)).xyz;',
    '  float b = dot(dir, c);',
    '  float disc = b * b - dot(c, c) + 6371000.0 * 6371000.0;',
    '  if (disc < 0.0) return 0.0;',
    '  float t = b - sqrt(disc);',
    '  if (t < 0.0) return 0.0;',
    '  vec3 n = normalize(dir * t - c);',
    '  return smoothstep(0.02, -0.12, dot(n, czm_sunDirectionEC));',
    '}',
    'void main() {',
    '  vec3 c = texture(colorTexture, v_textureCoordinates).rgb;',
    '  float l = dot(c, vec3(0.2126, 0.7152, 0.0722));',
    '  float warm = smoothstep(0.05, 0.25, c.r - c.b);',
    '  float k = smoothstep(threshold, threshold + 0.22, l) * warm;',
    '  k *= mix(1.0, sdaNightSide(v_textureCoordinates), nightOnly);',
    '  out_FragColor = vec4(c * k, 1.0);',
    '}'
  ].join('\n');

  var BLUR_SHADER = [
    'uniform sampler2D colorTexture;',
    'uniform vec2 colorTextureDimensions;',
    'uniform vec2 direction;',
    'uniform float spread;',
    'in vec2 v_textureCoordinates;',
    'void main() {',
    '  vec2 st = direction * spread / colorTextureDimensions;',
    '  vec2 uv = v_textureCoordinates;',
    '  vec3 c = texture(colorTexture, uv).rgb * 0.227027;',
    '  c += texture(colorTexture, uv + st * 1.384615).rgb * 0.316216;',
    '  c += texture(colorTexture, uv - st * 1.384615).rgb * 0.316216;',
    '  c += texture(colorTexture, uv + st * 3.230769).rgb * 0.070270;',
    '  c += texture(colorTexture, uv - st * 3.230769).rgb * 0.070270;',
    '  out_FragColor = vec4(c, 1.0);',
    '}'
  ].join('\n');

  var COMBINE_SHADER = [
    'uniform sampler2D colorTexture;',
    'uniform sampler2D glowTexture;',
    'uniform float strength;',
    'in vec2 v_textureCoordinates;',
    'void main() {',
    '  vec4 c = texture(colorTexture, v_textureCoordinates);',
    '  vec3 g = clamp(texture(glowTexture, v_textureCoordinates).rgb * strength, 0.0, 1.0);',
    '  out_FragColor = vec4(1.0 - (1.0 - c.rgb) * (1.0 - g), c.a);',
    '}'
  ].join('\n');

  var clockFn = function () { return Date.now(); };
  var listeners = [];

  // ---------------------------------------------------------------------
  // Pure helpers
  // ---------------------------------------------------------------------

  function presetFor(name) { return PRESETS[name] || PRESETS.medium; }

  // One frame-rate window in, the next render scale out. Two slow windows in
  // a row step down; three fast ones step back up toward the preset ceiling.
  function adaptScale(state, fps, ceiling) {
    var s = { scale: state.scale, low: state.low || 0, high: state.high || 0, changed: false };
    if (!(fps > 0)) return s;
    if (fps < LOW_FPS) {
      s.low += 1;
      s.high = 0;
      if (s.low >= LOW_WINDOWS && s.scale > MIN_SCALE) {
        s.scale = Math.max(MIN_SCALE, Math.round((s.scale - STEP_DOWN) * 100) / 100);
        s.low = 0;
        s.changed = true;
      }
    } else if (fps > HIGH_FPS) {
      s.high += 1;
      s.low = 0;
      if (s.high >= HIGH_WINDOWS && s.scale < ceiling) {
        s.scale = Math.min(ceiling, Math.round((s.scale + STEP_UP) * 100) / 100);
        s.high = 0;
        s.changed = true;
      }
    } else {
      s.low = 0;
      s.high = 0;
    }
    return s;
  }

  function statusText(st) {
    var parts = [];
    if (st.fps > 0) parts.push(Math.round(st.fps) + ' fps');
    parts.push('render scale ' + st.scale.toFixed(2));
    parts.push(presetFor(st.preset).label + (st.auto ? ' AUTO' : ''));
    var s = parts.join(' | ');
    if (st.note) s += '. ' + st.note;
    return s;
  }

  // Which card draws the globe (static/js/gpuname.js), and the advice once it is called for:
  // at once when the browser draws without a card, and for built-in graphics only after
  // the view has stayed slow while moving, since built-in graphics that keep up need no fixing.
  function cardAdviceDue(gpu, slowWindows) {
    if (!gpu || !gpu.advice) return false;
    return gpu.kind === 'software' || (gpu.kind === 'built-in' && slowWindows >= SLOW_CARD_WINDOWS);
  }

  function cardText(gpu, due) {
    if (!gpu) return '';
    if (due && gpu.advice) return gpu.advice;
    return gpu.name ? 'Drawn by ' + gpu.name : '';
  }

  function loadStored() {
    try {
      var raw = global.localStorage && global.localStorage.getItem(STORE_KEY);
      if (!raw) return null;
      var v = JSON.parse(raw);
      return v && typeof v === 'object' ? v : null;
    } catch (e) {
      return null;
    }
  }

  // Settings saved before rev 2 carry daylight: false because that was the default,
  // not because anyone chose it, so that one value is dropped once.
  function mergeOpts(stored) {
    var opts = Object.assign({}, DEFAULT_OPTS, (stored && stored.opts) || {});
    if (!stored || stored.rev !== STORE_REV) opts.daylight = DEFAULT_OPTS.daylight;
    return opts;
  }

  function saveStored(v) {
    try {
      if (global.localStorage) global.localStorage.setItem(STORE_KEY, JSON.stringify(v));
    } catch (e) { /* private mode: settings last for the session */ }
  }

  // ---------------------------------------------------------------------
  // DOM
  // ---------------------------------------------------------------------

  var CSS = [
    '.sdavis-row { display: flex; align-items: center; gap: 6px; margin: 4px 0; font-size: 10px; }',
    '.sdavis-row label { display: flex; align-items: center; gap: 6px; cursor: pointer; }',
    '.sdavis-row select { background: rgba(0,0,0,0.6); color: inherit; border: 1px solid rgba(138,180,248,0.3); font: inherit; font-size: 10px; }',
    '.sdavis-status { font-size: 9px; color: var(--hud-dim, #a5abb3); margin-top: 6px; min-height: 1.2em; }',
    '.sdavis-card { font-size: 9px; color: var(--hud-dim, #a5abb3); margin-top: 2px; }',
    '.sdavis-card.sdavis-warn { color: var(--hud-warn, #f0b429); line-height: 1.35; }'
  ].join('\n');

  function el(doc, tag, className, text) {
    var n = doc.createElement(tag);
    if (className) n.className = className;
    if (text !== undefined) n.textContent = text;
    return n;
  }

  // ---------------------------------------------------------------------
  // Module
  // ---------------------------------------------------------------------

  function createModule(ctx) {
    var C = global.Cesium;
    var doc = global.document;
    var viewer = ctx.viewer;
    var scene = viewer.scene;
    var globe = scene.globe;
    var stored = loadStored() || {};
    var m = {
      enabled: true,
      preset: PRESETS[stored.preset] ? stored.preset : 'medium',
      auto: stored.auto !== false,
      opts: mergeOpts(stored),
      scale: 1, low: 0, high: 0, fps: 0, frames: 0, winStart: 0,
      glow: null, glowBroken: false, night: null, lastBasemap: null, lastBasemapCheck: 0,
      note: '', lightMode: null, flashlight: null, hiddenNight: [], applied: null
    };

    var pp = scene.postProcessStages;
    var original = {
      lighting: globe.enableLighting,
      groundAtmosphere: globe.showGroundAtmosphere,
      dynAtmo: globe.dynamicAtmosphereLighting,
      dynAtmoSun: globe.dynamicAtmosphereLightingFromSun,
      fog: scene.fog ? scene.fog.enabled : undefined,
      fogDensity: scene.fog ? scene.fog.density : undefined,
      fxaa: pp && pp.fxaa ? pp.fxaa.enabled : undefined,
      resolutionScale: viewer.resolutionScale,
      browserRes: viewer.useBrowserRecommendedResolution,
      sse: globe.maximumScreenSpaceError,
      perFragment: scene.skyAtmosphere ? scene.skyAtmosphere.perFragmentAtmosphere : undefined,
      fades: [globe.lightingFadeOutDistance, globe.lightingFadeInDistance,
        globe.nightFadeOutDistance, globe.nightFadeInDistance],
      sun: scene.sun ? scene.sun.show : undefined,
      moon: scene.moon ? scene.moon.show : undefined,
      light: scene.light
    };

    function basemapLit() {
      var maps = global.BASEMAPS;
      var cur = global.currentBasemap;
      if (maps && cur && maps[cur]) return !!maps[cur].lighting;
      return !!original.lighting;
    }

    // ---- lighting, atmosphere, night lights -----------------------------

    function blackMarbleProvider() {
      if (typeof global.blackMarble === 'function') {
        try { return global.blackMarble(); } catch (e) { /* build our own below */ }
      }
      return new C.UrlTemplateImageryProvider({
        url: 'https://gibs.earthdata.nasa.gov/wmts/epsg3857/best/VIIRS_Black_Marble/default/' +
          '2016-01-01/GoogleMapsCompatible_Level8/{z}/{y}/{x}.png',
        maximumLevel: 8,
        credit: new C.Credit('NASA Black Marble, GIBS')
      });
    }

    function syncNightLayer() {
      var layers = viewer.imageryLayers;
      if (!layers || typeof C.ImageryLayer !== 'function') return;
      // The DAY / NIGHT basemap carries its own Black Marble layer.
      var want = m.enabled && m.opts.lighting && m.opts.cityLights && !m.opts.daylight &&
        global.currentBasemap !== 'daynight';
      if (want && !m.night) {
        try {
          var layer = new C.ImageryLayer(blackMarbleProvider());
          layer.dayAlpha = 0.0;
          layer.nightAlpha = 1.0;
          layer.brightness = CITY_LIGHT_BRIGHTNESS;
          var at = Array.isArray(global.basemapLayers) ? global.basemapLayers.length : 1;
          layers.add(layer, Math.min(at, layers.length));
          m.night = layer;
        } catch (e) { m.night = null; }
      } else if (!want && m.night) {
        try { layers.remove(m.night, true); } catch (e) { /* already gone */ }
        m.night = null;
      }
    }

    // ---- light mode: daylight, sun-close, sun-far, off ----------------------

    function cameraHeight() {
      try {
        var c = viewer.camera && viewer.camera.positionCartographic;
        return c && isFinite(c.height) ? c.height : NaN;
      } catch (e) { return NaN; }
    }

    // prev gives the hysteresis: between 2,000 and 2,200 km the mode stays.
    function computeMode(prev) {
      if (!m.enabled) return 'off';
      if (m.opts.daylight) return 'daylight';
      if (!m.opts.lighting) return 'off';
      var h = cameraHeight();
      if (!isFinite(h)) return prev === 'sun-close' ? prev : 'sun-far';
      if (h < FADES.lightingOut) return 'sun-close';
      if (h > FADES.lightingOut * CLOSE_HYSTERESIS) return 'sun-far';
      return prev === 'sun-close' ? prev : 'sun-far';
    }

    function cameraDirection() {
      var d = viewer.camera && viewer.camera.directionWC;
      if (d && (d.x || d.y || d.z)) return d;
      return new C.Cartesian3(0, 0, -1);
    }

    // The flashlight: a DirectionalLight pointed where the camera looks, so
    // whatever is in view is lit whatever the hour. The page's own light (the
    // sun) is kept and put back in every other mode.
    function applySceneLight(mode) {
      var want = m.enabled && (mode === 'daylight' || mode === 'sun-close');
      if (want) {
        if (!m.flashlight) {
          if (typeof C.DirectionalLight !== 'function') return;
          try {
            m.flashlight = new C.DirectionalLight({
              direction: C.Cartesian3.clone(cameraDirection()), intensity: FLASHLIGHT_INTENSITY });
          } catch (e) { m.flashlight = null; return; }
        }
        if (scene.light !== m.flashlight) scene.light = m.flashlight;
      } else if (m.flashlight && scene.light === m.flashlight) {
        scene.light = original.light;
      }
    }

    function onPreRender() {
      if (!m.flashlight || scene.light !== m.flashlight) return;
      var d = viewer.camera && viewer.camera.directionWC;
      if (d) m.flashlight.direction = C.Cartesian3.clone(d, m.flashlight.direction);
    }

    // The DAY / NIGHT basemap's Black Marble layer is shown only where it is
    // night (dayAlpha 0); with the globe unlit it would cover the day imagery,
    // so daylight hides it. The NIGHT basemap's layer keeps dayAlpha 1.
    function syncBasemapNight(hide) {
      var list = Array.isArray(global.basemapLayers) ? global.basemapLayers : [];
      if (hide) {
        list.forEach(function (l) {
          if (l && l.dayAlpha === 0 && l.show !== false) {
            l.show = false;
            m.hiddenNight.push(l);
          }
        });
      } else if (m.hiddenNight.length) {
        m.hiddenNight.forEach(function (l) {
          if (list.indexOf(l) >= 0) { try { l.show = true; } catch (e) { /* destroyed */ } }
        });
        m.hiddenNight = [];
      }
    }

    // What applyLighting last wrote to the globe, so a frame can tell when
    // something else (a basemap switch, the sky view closing) changed it.
    function globeFlags() {
      return [globe.enableLighting, globe.dynamicAtmosphereLighting,
        globe.dynamicAtmosphereLightingFromSun].join();
    }

    function applyLighting() {
      var mode = computeMode(m.lightMode);
      m.lightMode = mode;
      var on = m.enabled && m.opts.lighting;
      var atmo = m.enabled && m.opts.atmosphere;
      var fromCamera = mode === 'daylight' || mode === 'sun-close';
      globe.showGroundAtmosphere = atmo ? true : original.groundAtmosphere;
      // The sky view owns these three while it is open and puts back its own
      // copy when it closes; the per-frame check then re-applies this mode.
      if (!skyOpen()) {
        globe.enableLighting = mode === 'daylight' ? false : (on ? true : basemapLit());
        var sunAtmo = (on || atmo) && !fromCamera;
        globe.dynamicAtmosphereLighting = fromCamera ? false : (sunAtmo ? true : original.dynAtmo);
        globe.dynamicAtmosphereLightingFromSun = fromCamera ? false
          : (sunAtmo ? true : original.dynAtmoSun);
        m.applied = globeFlags();
      } else {
        m.applied = null;
      }
      if (scene.atmosphere && C.DynamicAtmosphereLightingType) {
        scene.atmosphere.dynamicLighting = ((on || atmo) && !fromCamera)
          ? C.DynamicAtmosphereLightingType.SUNLIGHT : C.DynamicAtmosphereLightingType.NONE;
      }
      applySceneLight(mode);
      syncBasemapNight(m.enabled && mode === 'daylight');
      if (on) {
        globe.lightingFadeOutDistance = FADES.lightingOut;
        globe.lightingFadeInDistance = FADES.lightingIn;
        globe.nightFadeOutDistance = FADES.nightOut;
        globe.nightFadeInDistance = FADES.nightIn;
      } else {
        globe.lightingFadeOutDistance = original.fades[0];
        globe.lightingFadeInDistance = original.fades[1];
        globe.nightFadeOutDistance = original.fades[2];
        globe.nightFadeInDistance = original.fades[3];
      }
      syncNightLayer();
      m.lastBasemap = global.currentBasemap;
    }

    // ---- the Sun and the Moon ---------------------------------------------
    // Cesium draws both where they are at the clock's time, so they agree with
    // the lit side of the globe. The sky view shows them whatever this says and
    // puts back what it found when it closes; the per-frame check below brings
    // them back to this setting a moment later.

    function skyOpen() {
      var sky = global.SDASkyView;
      return !!(sky && typeof sky.isActive === 'function' && sky.isActive());
    }

    // Off, or with the module off, each goes back to what the page set.
    function wantShown(pageValue) {
      return m.enabled && m.opts.sunMoon ? true : pageValue !== false;
    }

    function applySunMoon() {
      if (skyOpen()) return;
      if (scene.sun) scene.sun.show = wantShown(original.sun);
      if (scene.moon) scene.moon.show = wantShown(original.moon);
    }

    // ---- glow ------------------------------------------------------------

    function buildGlow() {
      if (m.glow || m.glowBroken || !pp || typeof pp.add !== 'function') return m.glow;
      if (typeof C.PostProcessStage !== 'function' ||
          typeof C.PostProcessStageComposite !== 'function') {
        m.glowBroken = true;
        m.note = 'Glow needs Cesium post-processing';
        return null;
      }
      try {
        var bright = new C.PostProcessStage({ name: 'sdaVisualsGlowBright',
          fragmentShader: BRIGHT_SHADER, uniforms: { threshold: 0.78, nightOnly: 1.0 },
          textureScale: 0.5 });
        var blurX = new C.PostProcessStage({ name: 'sdaVisualsGlowBlurX',
          fragmentShader: BLUR_SHADER, uniforms: { direction: new C.Cartesian2(1, 0), spread: 1.6 },
          textureScale: 0.5 });
        var blurY = new C.PostProcessStage({ name: 'sdaVisualsGlowBlurY',
          fragmentShader: BLUR_SHADER, uniforms: { direction: new C.Cartesian2(0, 1), spread: 1.6 },
          textureScale: 0.5 });
        var gen = new C.PostProcessStageComposite({ name: 'sdaVisualsGlowGenerate',
          stages: [bright, blurX, blurY] });
        var combine = new C.PostProcessStage({ name: 'sdaVisualsGlowCombine',
          fragmentShader: COMBINE_SHADER, uniforms: { glowTexture: gen.name, strength: 0.9 } });
        var glow = new C.PostProcessStageComposite({ name: 'sdaVisualsGlow',
          stages: [gen, combine], inputPreviousStageTexture: false });
        glow.enabled = false;
        pp.add(glow);
        m.glow = glow;
        m.glowParts = { bright: bright, combine: combine };
      } catch (err) {
        m.glow = null;
        m.glowBroken = true;
        m.note = 'Glow unavailable: ' + ((err && err.message) || 'stage rejected');
      }
      return m.glow;
    }

    function dropGlow(reason) {
      if (m.glow) {
        try { m.glow.enabled = false; } catch (e) { /* destroyed */ }
        try { pp.remove(m.glow); } catch (e) { /* already gone */ }
      }
      m.glow = null;
      m.glowBroken = true;
      m.note = reason;
      if (m.glowBox) m.glowBox.checked = false;
      setStatus();
    }

    function applyGlow() {
      var want = m.enabled && m.opts.glow && !m.glowBroken &&
        m.lightMode !== 'daylight' && m.lightMode !== 'sun-close';
      if (want) buildGlow();
      if (!m.glow) return;
      var in3d = !C.SceneMode || scene.mode === undefined || scene.mode === C.SceneMode.SCENE3D;
      m.glow.enabled = want && in3d;
    }

    // ---- render scale, fxaa, fog, preset ----------------------------------

    function rest(p) {
      var box = viewer.canvas || scene.canvas;
      return restScale(p, global.devicePixelRatio, box ? box.clientWidth * box.clientHeight : 0);
    }

    function applyScale() {
      var p = presetFor(m.preset);
      viewer.useBrowserRecommendedResolution = (m.enabled && p.native) ? false
        : (original.browserRes === undefined ? true : original.browserRes);
      // The adapted scale is for moving; a view that stands still is drawn in full.
      var want = m.enabled ? (m.still ? (m.restOff ? p.scale : rest(p)) : m.scale) : original.resolutionScale;
      if (viewer.resolutionScale !== want) viewer.resolutionScale = want;
    }

    // Finer terrain and imagery where a tilted view looks along the ground,
    // and only while it stands still.
    function applyDetail() {
      var p = presetFor(m.preset);
      if (!m.enabled) {
        globe.maximumScreenSpaceError = original.sse;
        if (scene.fog && typeof original.fogDensity === 'number') scene.fog.density = original.fogDensity;
        return;
      }
      var cam = viewer.camera;
      var h = cam && cam.positionCartographic ? cam.positionCartographic.height : Infinity;
      // Haze belongs on the horizon, not on the far side of the valley.
      if (scene.fog && typeof original.fogDensity === 'number') {
        scene.fog.density = h < DETAIL_BELOW_M ? original.fogDensity * LOW_FOG : original.fogDensity;
      }
      globe.maximumScreenSpaceError = detailSse(p.sse, m.still, h, cam ? cam.pitch : undefined);
    }

    function setStill(on) {
      if (m.stillTimer) { global.clearTimeout(m.stillTimer); m.stillTimer = null; }
      if (!!m.still === on) return;
      m.still = on;
      // A frame count that spans both scales says nothing about either.
      m.winStart = 0;
      applyScale();
      applyDetail();
      if (scene.requestRender) scene.requestRender();
    }

    function onMoveStart() { m.moving = true; m.lastView = null; setStill(false); }

    // moveEnd can be lost when frames take seconds (Cesium times it by the frame);
    // a view unchanged for a whole frame-rate window is standing still whatever
    // was heard.
    function checkStill() {
      var cam = viewer.camera;
      var p = cam && cam.positionCartographic;
      if (!m.moving || m.still || !p) return;
      var view = [p.longitude, p.latitude, p.height, cam.heading, cam.pitch].join();
      if (view === m.lastView) { m.moving = false; setStill(true); }
      m.lastView = view;
    }

    function onMoveEnd() {
      if (m.stillTimer) global.clearTimeout(m.stillTimer);
      m.stillTimer = global.setTimeout(function () { m.stillTimer = null; m.moving = false; setStill(true); }, STILL_MS);
    }

    function applyAll() {
      var p = presetFor(m.preset);
      applyLighting();
      if (scene.fog) scene.fog.enabled = m.enabled ? !!m.opts.fog : original.fog;
      if (pp && pp.fxaa) pp.fxaa.enabled = m.enabled ? !!m.opts.fxaa : original.fxaa;
      applyDetail();
      if (scene.skyAtmosphere && original.perFragment !== undefined) {
        scene.skyAtmosphere.perFragmentAtmosphere = m.enabled ? p.perFragment : original.perFragment;
      }
      applyScale();
      applyGlow();
      applySunMoon();
      if (m.enabled && global.SDAModels && typeof global.SDAModels.setBudget === 'function') {
        try { global.SDAModels.setBudget(p.models); } catch (e) { /* models module absent */ }
      }
      if (scene.requestRender) scene.requestRender();
      syncControls();
      setStatus();
      notify(!!m.opts.daylight);
    }

    function persist() {
      saveStored({ rev: STORE_REV, preset: m.preset, auto: m.auto, opts: m.opts });
    }

    function setPreset(name) {
      if (!PRESETS[name]) return;
      var p = PRESETS[name];
      m.preset = name;
      m.scale = p.scale;
      m.low = 0;
      m.high = 0;
      m.opts.fxaa = p.fxaa;
      m.opts.glow = p.glow;
      applyAll();
      persist();
    }

    function setOption(name, on) {
      if (!(name in DEFAULT_OPTS)) return;
      m.opts[name] = !!on;
      if (name === 'glow' && on) { m.glowBroken = false; m.note = ''; }
      applyAll();
      persist();
    }

    function setAuto(on) {
      m.auto = !!on;
      if (!m.auto) { m.scale = presetFor(m.preset).scale; applyScale(); }
      syncControls();
      setStatus();
      persist();
    }

    function setEnabled(on) {
      m.enabled = !!on;
      applyAll();
    }

    // ---- per-frame -------------------------------------------------------

    function onPostRender() {
      var t = clockFn();
      if (m.lastFrame && t - m.lastFrame > PAUSE_MS) m.paused = true;
      m.lastFrame = t;
      if (!m.winStart) { m.winStart = t; m.frames = 0; return; }
      m.frames += 1;
      var dt = t - m.winStart;
      if (dt < FPS_WINDOW_MS) return;
      m.fps = m.frames * 1000 / dt;
      m.frames = 0;
      m.winStart = t;
      checkStill();
      // Counted only while the camera is being moved, and not across a spell the tab was away.
      if (m.moving && !m.still && !m.paused && !(doc && doc.hidden)) {
        m.slowRun = m.fps < LOW_FPS ? m.slowRun + 1 : 0;
      }
      m.paused = false;
      if (!m.cardDue && cardAdviceDue(m.gpu, m.slowRun)) { m.cardDue = true; setCard(); }
      if (m.cardDue && !m.cardTold) tellCard();
      if (m.enabled && m.auto && !m.still && !(doc && doc.hidden)) {
        var s = adaptScale(m, m.fps, presetFor(m.preset).scale);
        m.scale = s.scale;
        m.low = s.low;
        m.high = s.high;
        if (s.changed) applyScale();
      } else if (m.enabled && m.still && !m.restOff && m.fps < REST_SLOW_FPS && rest(presetFor(m.preset)) > presetFor(m.preset).scale) {
        m.restOff = true; // too much for this machine even standing still
        applyScale();
      }
      setStatus();
    }

    function onPreUpdate() {
      // Every frame, as it costs one height read: crossing 2,000 km switches
      // between the sun and the flashlight before the next frame is drawn.
      if (m.enabled && !skyOpen() && computeMode(m.lightMode) !== m.lightMode) {
        applyLighting();
        applyGlow();
        if (scene.requestRender) scene.requestRender();
      }
      var t = clockFn();
      if (t - m.lastBasemapCheck < BASEMAP_CHECK_MS) return;
      m.lastBasemapCheck = t;
      if (global.currentBasemap !== m.lastBasemap) applyLighting();
      else if (m.enabled && !skyOpen() && globeFlags() !== m.applied) applyLighting();
      if (m.glow) applyGlow();
      if (scene.sun && scene.sun.show !== wantShown(original.sun)) applySunMoon();
    }

    // ---- panel ------------------------------------------------------------

    function setStatus() {
      if (!m.statusEl) return;
      m.statusEl.textContent = m.enabled ? statusText(m) : 'Off; the globe uses the page defaults.';
    }

    function setCard() {
      if (!m.cardEl) return;
      m.cardEl.textContent = cardText(m.gpu, m.cardDue);
      m.cardEl.className = 'sdavis-card' + (m.cardDue ? ' sdavis-warn' : '');
    }

    // Once a browser: the panel may be shut, so the advice also goes by on the snackbar.
    function tellCard() {
      var told = false;
      try { told = !!(global.localStorage && global.localStorage.getItem(CARD_TOLD_KEY)); } catch (e) { told = false; }
      if (!told) {
        var ui = global.SDAEarthUI;
        if (!ui || typeof ui.snack !== 'function' || !ui.snack(m.gpu.advice, CARD_SNACK_MS)) return;
        try { if (global.localStorage) global.localStorage.setItem(CARD_TOLD_KEY, '1'); } catch (e) { /* private mode */ }
      }
      m.cardTold = true;
    }

    function syncControls() {
      if (m.presetSel) m.presetSel.value = m.preset;
      if (m.autoBox) m.autoBox.checked = m.auto;
      Object.keys(m.boxes || {}).forEach(function (k) { m.boxes[k].checked = !!m.opts[k]; });
    }

    function buildPanel() {
      var root = el(doc, 'div', 'panel sdavisuals');
      var h = el(doc, 'h3', '', PANEL_TITLE);
      root.appendChild(h);
      var body = el(doc, 'div', 'panel-body');
      root.appendChild(body);

      var row = el(doc, 'div', 'sdavis-row');
      row.appendChild(el(doc, 'span', '', 'Preset'));
      var sel = el(doc, 'select', '');
      Object.keys(PRESETS).forEach(function (k) {
        var o = el(doc, 'option', '', PRESETS[k].label);
        o.value = k;
        sel.appendChild(o);
      });
      sel.addEventListener('change', function () { setPreset(sel.value); });
      m.presetSel = sel;
      row.appendChild(sel);
      body.appendChild(row);

      function check(label, value, onChange, title) {
        var r = el(doc, 'div', 'sdavis-row');
        var lab = el(doc, 'label', '');
        var box = el(doc, 'input', '');
        box.type = 'checkbox';
        box.checked = value;
        box.addEventListener('change', function () { onChange(!!box.checked); });
        lab.appendChild(box);
        lab.appendChild(doc.createTextNode(label));
        if (title) lab.title = title;
        r.appendChild(lab);
        body.appendChild(r);
        return box;
      }
      m.autoBox = check('Adapt render scale to frame rate', m.auto, setAuto,
        'Drops the render scale when the frame rate falls under ' + LOW_FPS +
        ' fps and raises it again above ' + HIGH_FPS);
      m.boxes = {};
      OPTION_LABELS.forEach(function (o) {
        m.boxes[o[0]] = check(o[1], !!m.opts[o[0]], function (on) { setOption(o[0], on); }, o[2]);
      });
      m.glowBox = m.boxes.glow;
      m.statusEl = el(doc, 'div', 'sdavis-status', '');
      body.appendChild(m.statusEl);
      m.cardEl = el(doc, 'div', 'sdavis-card', '');
      body.appendChild(m.cardEl);
      return root;
    }

    if (doc && !doc.getElementById(STYLE_ID)) {
      var s = doc.createElement('style');
      s.id = STYLE_ID;
      s.textContent = CSS;
      (doc.head || doc.body).appendChild(s);
    }
    m.gpu = global.SDAGpuName ? global.SDAGpuName.read(scene) : null;
    m.slowRun = 0;
    m.cardDue = false;
    m.cardTold = false;
    m.root = buildPanel();
    setCard();
    m.scale = presetFor(m.preset).scale;
    if (scene.postRender && scene.postRender.addEventListener) {
      scene.postRender.addEventListener(onPostRender);
    }
    var cam0 = viewer.camera;
    if (cam0 && cam0.moveStart && cam0.moveStart.addEventListener) {
      cam0.moveStart.addEventListener(onMoveStart);
      cam0.moveEnd.addEventListener(onMoveEnd);
    }
    if (scene.preUpdate && scene.preUpdate.addEventListener) {
      scene.preUpdate.addEventListener(onPreUpdate);
    }
    if (scene.preRender && scene.preRender.addEventListener) {
      scene.preRender.addEventListener(onPreRender);
    }
    if (scene.renderError && scene.renderError.addEventListener) {
      scene.renderError.addEventListener(function () {
        if (m.glow) dropGlow('Glow switched off after a render error');
      });
    }
    applyAll();

    m.setPreset = setPreset;
    m.setOption = setOption;
    m.setAuto = setAuto;
    m.setEnabled = setEnabled;
    m.onPostRender = onPostRender;
    m.onPreUpdate = onPreUpdate;
    m.state = function () {
      return { enabled: m.enabled, preset: m.preset, auto: m.auto, scale: m.scale, fps: m.fps,
        opts: Object.assign({}, m.opts), glow: !!(m.glow && m.glow.enabled),
        nightLayer: !!m.night, note: m.note, lightMode: m.lightMode,
        card: m.gpu ? { name: m.gpu.name, kind: m.gpu.kind, due: m.cardDue } : null };
    };
    return m;
  }

  var current = null;

  // The page's DAY button listens here to mirror the panel checkbox.
  function notify(on) {
    listeners.slice().forEach(function (fn) {
      try { fn(on); } catch (e) { /* a listener's error stays its own */ }
    });
  }

  function onChange(fn) {
    if (typeof fn !== 'function') return function () {};
    listeners.push(fn);
    return function () {
      var at = listeners.indexOf(fn);
      if (at >= 0) listeners.splice(at, 1);
    };
  }

  function init(ctx) {
    try {
      if (!ctx || !ctx.mount || typeof ctx.mount.appendChild !== 'function') return false;
      if (!ctx.viewer || !ctx.viewer.scene || !global.Cesium) return false;
      current = createModule(ctx);
      ctx.mount.appendChild(current.root);
      return true;
    } catch (err) {
      return false;
    }
  }

  global.SDAVisuals = {
    init: init,
    setEnabled: function (on) { if (current) current.setEnabled(on); },
    isEnabled: function () { return !!(current && current.enabled); },
    setPreset: function (name) { if (current) current.setPreset(name); },
    setOption: function (name, on) { if (current) current.setOption(name, on); },
    isDaylight: function () { return !!(current && current.opts.daylight); },
    onChange: onChange,
    setAuto: function (on) { if (current) current.setAuto(on); },
    state: function () { return current ? current.state() : null; },
    _postRender: function () { if (current) current.onPostRender(); },
    _preUpdate: function () { if (current) current.onPreUpdate(); },
    _setClock: function (fn) { clockFn = typeof fn === 'function' ? fn : function () { return Date.now(); }; },
    PRESETS: PRESETS,
    DEFAULT_OPTS: DEFAULT_OPTS,
    FADES: FADES,
    SHADERS: { bright: BRIGHT_SHADER, blur: BLUR_SHADER, combine: COMBINE_SHADER },
    adaptScale: adaptScale,
    detailSse: detailSse, restScale: restScale,
    statusText: statusText,
    cardAdviceDue: cardAdviceDue,
    cardText: cardText
  };
})(typeof window !== 'undefined' ? window : this);
