// Agent chat panel for the WorldView globe: a transcript and an input that talk
// to the server's agent (POST /agent/chat), show the tool calls it made, and
// carry out the view actions it returns (fly_to).
//
// Two backends, chosen once from GET /api/assistant/status when the panel starts:
//
//   claude-code  the owner's own Claude plan through the Claude Code CLI
//                (sda/routes/assistant.py). Questions go to POST
//                /api/assistant/chat with the camera view, and the Look button
//                adds a JPEG of the globe. Title "Claude (your plan)".
//   agent        the server's agent (POST /agent/chat) exactly as before: the
//                status route is missing, unreadable, or says Claude Code is not
//                set up on this computer (that sentence stays on screen).
//   none         the status route answered with the owner-only refusal, or this
//                is the static build. The sentence is shown and the chat box is
//                not.
//
// Everything that does not need a DOM is a plain function on window.SDAAgentPanel
// so it can be tested under Node: request body, transcript entries, client
// actions, error sentences, health text. The DOM layer below only wires those to
// elements. Model output and tool results are untrusted text, so every string
// reaches the page through textContent and nothing here uses an HTML parser.
//
// Request shape (sda/routes/agent.py, AgentChatRequest): the server keeps the
// conversation under session_id and appends "messages" to it, so after the first
// answer the panel sends only the new user turn plus the session id. Resending
// the whole transcript would put every earlier turn into the model's context
// twice.
//
// Units: the scene sent to the server uses geodetic degrees and kilometres, the
// same names as the agent's scene schema (camera.latitude_deg, longitude_deg,
// altitude_km). Camera heights handed to Cesium are metres above the ellipsoid.

(function (global) {
  'use strict';

  var DEG = Math.PI / 180.0;

  // One agent turn is up to six provider round trips (MAX_ITERATIONS in
  // sda/agent.py), each capped by SDA_LLM_TIMEOUT_S, 60 s by default. The client
  // waits for all of that plus a minute, so the panel never gives up on a turn
  // the server is still legitimately working on.
  var REQUEST_TIMEOUT_MS = 420000;
  var HEALTH_TIMEOUT_MS = 8000;
  var MAX_ITERATIONS_LIMIT = 12;      // le=12 on AgentChatRequest.max_iterations

  var DEFAULT_FLY_HEIGHT_KM = 3000;   // camera standoff when fly_to names no altitude
  var MIN_FLY_HEIGHT_KM = 0.1;
  var MAX_FLY_HEIGHT_KM = 500000;     // the fly_to schema's own ceiling
  var FLY_DURATION_S = 2.5;

  var ARG_VALUE_CHARS = 32;
  var ARG_LINE_CHARS = 90;
  var TOOL_ERROR_CHARS = 140;
  var HINT_CHARS = 300;

  // The owner's Claude (sda/routes/assistant.py). The server stops a turn at
  // 120 s (TURN_TIMEOUT_S); the client waits a minute longer.
  var ASSISTANT_TIMEOUT_MS = 180000;
  var ASSISTANT_TITLE = 'Claude (your plan)';
  var ASSISTANT_PROVIDER = 'Claude Code';
  var ASSISTANT_MAX_CHARS = 4000;     // max_length on AssistantChatRequest.message
  var MAX_IMAGE_CHARS = 2000000;      // max_length on AssistantChatRequest.image
  var SNAPSHOT_MAX_WIDTH = 1280;
  var SNAPSHOT_QUALITY = 0.8;
  var LOOK_PROMPT = 'What am I looking at?';
  var OWNER_ONLY = "The assistant runs only on the owner's own computer.";

  // One-click prompts. Each names the tools it leans on, and the tests check
  // those names against the server's real tool catalogue (GET /agent/tools), so
  // a starter can never promise something the agent does not have.
  var STARTERS = [
    {
      label: 'What am I looking at',
      prompt: 'Summarize what I am looking at on the globe right now.',
      tools: ['summarize_scene']
    },
    {
      label: 'Close approaches today',
      prompt: 'Run a conjunction screen for the next 24 hours with a 5 km threshold ' +
        'and list the closest approaches.',
      tools: ['run_conjunction_screen']
    },
    {
      label: 'Show me the ISS',
      prompt: 'Show me the ISS and give me its current altitude and speed.',
      tools: ['list_satellites', 'get_satellite_state', 'fly_to']
    },
    {
      label: 'ISS passes over Austin',
      prompt: 'When does the ISS next pass over Austin, Texas (30.27 N, 97.74 W) ' +
        'in the next 24 hours?',
      tools: ['predict_passes']
    },
    {
      label: 'Decay of selected sat',
      prompt: 'How long will the satellite I have selected stay in orbit?',
      tools: ['summarize_scene', 'estimate_decay']
    }
  ];

  // ---------------------------------------------------------------------
  // Small helpers
  // ---------------------------------------------------------------------

  function isNum(v) {
    return typeof v === 'number' && isFinite(v);
  }

  function isObject(v) {
    return v !== null && typeof v === 'object' && !Array.isArray(v);
  }

  function round(v, places) {
    var f = Math.pow(10, places);
    return Math.round(v * f) / f;
  }

  function clip(text, limit) {
    var s = String(text);
    return s.length > limit ? s.slice(0, limit - 3) + '...' : s;
  }

  // A satellite record from satEngine.byNoradId, or null. The map is a plain
  // object keyed by NORAD id and is replaced wholesale when the catalogue
  // reloads, so callers pass the live map each time rather than keeping one.
  function lookupSat(byNoradId, noradId) {
    if (!byNoradId || noradId == null) return null;
    if (typeof byNoradId.get === 'function') return byNoradId.get(noradId) || null;
    return Object.prototype.hasOwnProperty.call(byNoradId, noradId) ? byNoradId[noradId] : null;
  }

  // "7 s" or "1 min 12 s". Anything that is not a non-negative number is 0.
  function formatElapsed(seconds) {
    var n = Number(seconds);
    if (!isFinite(n) || n < 0) n = 0;
    var s = Math.floor(n);
    if (s < 60) return s + ' s';
    return Math.floor(s / 60) + ' min ' + (s % 60) + ' s';
  }

  // ---------------------------------------------------------------------
  // Request
  // ---------------------------------------------------------------------

  // The JSON body for POST /agent/chat. `conversation.sessionId` is null until
  // the first answer comes back; after that only the new turn is sent.
  function buildRequestBody(conversation, text, scene, maxIterations) {
    var body = {};
    var sid = conversation && conversation.sessionId;
    if (typeof sid === 'string' && sid) body.session_id = sid;
    body.messages = [{ role: 'user', content: String(text == null ? '' : text).trim() }];
    if (isObject(scene)) body.scene = scene;
    if (isNum(maxIterations) && maxIterations === Math.floor(maxIterations) &&
        maxIterations >= 1 && maxIterations <= MAX_ITERATIONS_LIMIT) {
      body.max_iterations = maxIterations;
    }
    return body;
  }

  // The scene description the agent's summarize_scene tool reads. Inputs are the
  // raw pieces so this stays testable: camera in radians and metres (a Cesium
  // Cartographic), the selected id and live satellite map, layer names, and an
  // ISO time. Whatever is unknown is left out rather than guessed.
  function buildScene(parts) {
    var p = parts || {};
    var scene = {};
    var cam = p.camera;
    if (cam && isNum(cam.latitude) && isNum(cam.longitude) && isNum(cam.height)) {
      scene.camera = {
        latitude_deg: round(cam.latitude / DEG, 4),
        longitude_deg: round(cam.longitude / DEG, 4),
        altitude_km: round(cam.height / 1000.0, 1)
      };
    }
    if (Array.isArray(p.visibleLayers)) {
      scene.visible_layers = p.visibleLayers.map(function (name) { return String(name); });
    }
    var selected = [];
    if (p.selectedId != null) {
      var sat = lookupSat(p.byNoradId, p.selectedId);
      var id = Number(p.selectedId);
      selected.push({
        norad_id: isFinite(id) ? id : null,
        name: sat && sat.name ? String(sat.name) : ''
      });
    }
    scene.selected = selected;
    if (typeof p.timeIso === 'string' && p.timeIso) scene.time_utc = p.timeIso;
    return scene;
  }

  // ---------------------------------------------------------------------
  // Response to transcript
  // ---------------------------------------------------------------------

  // One short line for a tool call's arguments: key=value pairs, long values cut.
  function summarizeArgs(args) {
    if (!isObject(args)) return '';
    var parts = [];
    for (var key in args) {
      if (!Object.prototype.hasOwnProperty.call(args, key)) continue;
      var v = args[key];
      var shown;
      if (v === null || v === undefined) shown = 'null';
      else if (typeof v === 'object') shown = JSON.stringify(v);
      else shown = String(v);
      shown = shown.replace(/\s+/g, ' ');
      parts.push(key + '=' + clip(shown, ARG_VALUE_CHARS));
    }
    return clip(parts.join(', '), ARG_LINE_CHARS);
  }

  function readCoords(action) {
    var lat = action.latitude_deg;
    var lon = action.longitude_deg;
    if (!isNum(lat) || !isNum(lon)) return null;
    if (lat < -90 || lat > 90 || lon < -180 || lon > 180) return null;
    return { lat: lat, lon: lon };
  }

  function readNorad(action) {
    if (action.norad_id == null) return null;
    var n = Number(action.norad_id);
    return (isFinite(n) && n === Math.floor(n) && n > 0) ? n : null;
  }

  function trimNumber(n) {
    return String(round(n, 4));
  }

  // The words for one client action, with no knowledge of what the globe holds.
  function describeAction(action) {
    var a = isObject(action) ? action : {};
    var label = (typeof a.label === 'string' && a.label) ? a.label : '';
    var norad = readNorad(a);
    var coords = readCoords(a);
    var subject;
    if (norad !== null) {
      var name = (typeof a.name === 'string' && a.name) ? a.name : '';
      subject = name ? name + ' (NORAD ' + norad + ')' : 'NORAD ' + norad;
      return 'Fly to ' + subject + (label ? ', "' + label + '"' : '');
    }
    if (coords) {
      var where = trimNumber(coords.lat) + ', ' + trimNumber(coords.lon);
      return 'Fly to ' + (label ? label + ' (' + where + ')' : where);
    }
    return 'Fly to ' + (label ? label : '(no target)');
  }

  // Every client action this panel knows, by type: the words for the transcript.
  // Carrying one out is the DOM layer's matching entry in its own table
  // (actionHandlers in buildPanel). A new action type is one entry in each.
  var ACTION_TYPES = {
    fly_to: { describe: describeAction }
  };

  function isKnownAction(item) {
    return isObject(item) && typeof item.type === 'string' &&
      Object.prototype.hasOwnProperty.call(ACTION_TYPES, item.type);
  }

  function describeAnyAction(action) {
    return isKnownAction(action) ? ACTION_TYPES[action.type].describe(action) : '';
  }

  // ---------------------------------------------------------------------
  // More hands (Task A4): layers, basemap, time, look and routes
  // ---------------------------------------------------------------------
  //
  // The owner's assistant (sda/assistant_tools.py) can also return
  //   set_layer   {id, on, kind: 'data'|'page', name}  a P1 data layer through
  //               SDADataLayers.setLayer, or a page layer through its
  //               layer-<id> checkbox and the page's toggleLayer
  //   set_basemap {name, label}                         the page's setBasemap
  //   set_time    {live: true} or {live: false, iso}    the simulation clock
  //   look        {}                                    a picture of the globe
  //                                                     goes back as the next turn
  //   show_route  {mode, from: {name, lat, lon}, to}    the directions panel
  //                                                     (SDADirections) draws it
  // The server has already checked each one; the page checks again here.

  var LOOK_REPLY = 'Here is the picture of the globe you asked for with look(), taken ' +
    'after your changes. Use it to answer my question.';
  var LOOK_MIN_WAIT_MS = 3500;   // a fly_to takes FLY_DURATION_S, then tiles load
  var LOOK_MAX_WAIT_MS = 12000;

  function textOf(v, fallback) {
    return (typeof v === 'string' && v) ? v : fallback;
  }

  function placeWords(p) {
    var q = isObject(p) ? p : {};
    var name = textOf(q.name, '');
    if (name) return name.split(',')[0].trim() || name;
    return isNum(q.lat) && isNum(q.lon) ? trimNumber(q.lat) + ', ' + trimNumber(q.lon) : '?';
  }

  function describeSetLayer(a) {
    return 'Layer ' + (a.on === false ? 'off' : 'on') + ': ' + textOf(a.name, textOf(a.id, '?'));
  }

  function describeSetBasemap(a) {
    var label = textOf(a.label, textOf(a.name, '?'));
    return 'Basemap: ' + label.split(' (')[0];
  }

  function describeSetTime(a) {
    if (a.live === true) return 'Time: live';
    return 'Time: ' + textOf(a.iso, '?').replace('T', ' ').replace(/Z$/, '') + ' UTC';
  }

  function describeLook() {
    return 'Look at the view';
  }

  function describeShowRoute(a) {
    return 'Route by ' + textOf(a.mode, 'road') + ': ' + placeWords(a.from) + ' to ' + placeWords(a.to);
  }

  ACTION_TYPES.set_layer = { describe: describeSetLayer };
  ACTION_TYPES.set_basemap = { describe: describeSetBasemap };
  ACTION_TYPES.set_time = { describe: describeSetTime };
  ACTION_TYPES.look = { describe: describeLook };
  ACTION_TYPES.show_route = { describe: describeShowRoute };

  function readPoint(p) {
    if (!isObject(p) || !isNum(p.lat) || !isNum(p.lon)) return null;
    if (p.lat < -90 || p.lat > 90 || p.lon < -180 || p.lon > 180) return null;
    return { lat: p.lat, lon: p.lon, name: textOf(p.name, '') };
  }

  // Carry out a set_layer, set_basemap, set_time or show_route action through
  // the page's own functions, passed in as `page` so Node tests can stand in:
  //   {dataLayers, layerBox(id), toggleLayer(id, on), setBasemap(name), goLive(),
  //    setClockDate(date), timeState, updateTimeDisplay(), directions}
  // Returns {ok, text} or {ok: false, verb, reason}; never throws.
  // Google and Cesium ion content is a person's to turn on (iongate.js), whatever a model
  // or the server behind it asks for.
  var PERSONS_ONLY = /photo\W*real|\b3d cities\b|google|cesium|(\b|_)ion(\b|_)/i;
  var PERSONS_HOSTS = /(?:tile|maps|mts?\d*|khms?\d*)\.(?:googleapis|google)\.com|\bcesium\.com/i;
  var PERSONS_ONLY_TEXT = 'Google and Cesium ion content is turned on by a person, not by the assistant.';

  function personsOnly() {
    for (var i = 0; i < arguments.length; i++) {
      var w = arguments[i];
      if (isObject(w) ? PERSONS_HOSTS.test(JSON.stringify(w)) || personsOnly(w.id, w.name)
        : PERSONS_ONLY.test(textOf(w, ''))) return true;
    }
    return false;
  }

  function applyPageAction(action, page) {
    var a = isObject(action) ? action : {};
    var pg = isObject(page) ? page : {};
    var type = a.type;
    var text = isKnownAction(a) ? describeAnyAction(a) : '';
    function fail(verb, reason) { return { ok: false, verb: verb, reason: reason }; }
    try {
      if (type === 'set_layer') {
        var id = textOf(a.id, '');
        var on = a.on !== false;
        var verb = 'switch ' + (on ? 'on' : 'off') + ' the layer';
        if (!id) return fail(verb, 'the action named no layer.');
        var entry = pg.dataLayers && typeof pg.dataLayers.get === 'function' ? pg.dataLayers.get(id) : null;
        if (personsOnly(id, entry)) return fail(verb, PERSONS_ONLY_TEXT);
        if (a.kind === 'data') {
          var dl = pg.dataLayers;
          if (!dl || typeof dl.setLayer !== 'function') {
            return fail(verb, 'the data layer catalog is not loaded on this page.');
          }
          if (!dl.setLayer(id, on)) {
            return fail(verb, '"' + textOf(a.name, id) + '" is not available on this page.');
          }
          return { ok: true, text: text };
        }
        var box = typeof pg.layerBox === 'function' ? pg.layerBox(id) : null;
        if (!box && typeof pg.toggleLayer !== 'function') {
          return fail(verb, 'this page has no "' + id + '" layer.');
        }
        var was = box ? !!box.checked : null;
        if (box) box.checked = on;
        if (was !== on && typeof pg.toggleLayer === 'function') pg.toggleLayer(id, on);
        return { ok: true, text: text };
      }
      if (type === 'set_basemap') {
        if (typeof pg.setBasemap !== 'function') return fail('change the basemap', 'this page cannot change its basemap.');
        if (personsOnly(a.name)) return fail('change the basemap', PERSONS_ONLY_TEXT);
        if (pg.setBasemap(textOf(a.name, '')) === false) {
          return fail('change the basemap', 'this page has no such basemap for the assistant.');
        }
        return { ok: true, text: text };
      }
      if (type === 'set_time') {
        if (a.live === true) {
          if (typeof pg.goLive !== 'function') return fail('set the time', 'this page has no live clock.');
          pg.goLive();
          return { ok: true, text: text };
        }
        var when = new Date(textOf(a.iso, ''));
        if (isNaN(when.getTime())) return fail('set the time', 'the action had no readable time.');
        if (typeof pg.setClockDate !== 'function') return fail('set the time', 'this page has no clock to set.');
        var ts = isObject(pg.timeState) ? pg.timeState : null;
        if (ts) ts.live = false;
        pg.setClockDate(when);
        if (ts) ts.windowStart = new Date(when.getTime() - 12 * 3600000);
        if (typeof pg.updateTimeDisplay === 'function') pg.updateTimeDisplay();
        return { ok: true, text: text };
      }
      if (type === 'show_route') {
        var d = pg.directions;
        var from = readPoint(a.from);
        var to = readPoint(a.to);
        if (!from || !to) return fail('draw the route', 'the route had no usable start or end.');
        if (!d || typeof d.setFrom !== 'function' || typeof d.setTo !== 'function') {
          return fail('draw the route', 'the directions panel is not on this page.');
        }
        if (typeof d.setEnabled === 'function') d.setEnabled(true);
        if (typeof d.setMode === 'function' && typeof a.mode === 'string') d.setMode(a.mode);
        if (!d.setFrom(from) || !d.setTo(to)) {
          return fail('draw the route', 'the directions panel did not take the points.');
        }
        if (typeof d.go === 'function') d.go();
        return { ok: true, text: text };
      }
    } catch (err) {
      return fail('carry out "' + String(type) + '"', 'the page failed (' + ((err && err.message) || 'error') + ').');
    }
    return fail('carry out the action', 'this page has no "' + String(type) + '" action.');
  }

  // The client actions a response carries, in order. Types this panel does not
  // know are dropped, so a newer server can add one without breaking an older page.
  function extractActions(resp) {
    var out = [];
    if (!resp || !Array.isArray(resp.actions)) return out;
    for (var i = 0; i < resp.actions.length; i++) {
      if (isKnownAction(resp.actions[i])) out.push(resp.actions[i]);
    }
    return out;
  }

  function disclaimerOf(resp) {
    return (resp && typeof resp.disclaimer === 'string') ? resp.disclaimer : '';
  }

  // AgentChatResponse -> transcript entries, in display order: the answer, the
  // tool calls, the view actions, a note when the loop was cut short, and which
  // provider and model answered (with the client-measured wait when known).
  function responseToEntries(resp, elapsedSeconds) {
    var r = isObject(resp) ? resp : {};
    var entries = [];

    var text = typeof r.text === 'string' ? r.text.trim() : '';
    entries.push(text ? { kind: 'answer', text: text }
                      : { kind: 'note', text: 'The model returned no text.' });

    var trace = Array.isArray(r.trace) ? r.trace : [];
    for (var i = 0; i < trace.length; i++) {
      var call = trace[i];
      if (!isObject(call) || typeof call.name !== 'string' || !call.name) continue;
      var ok = call.ok === true;
      var line = call.name + '(' + summarizeArgs(call.arguments) + ')';
      if (!ok) line += ' failed: ' + clip(call.error || 'unknown error', TOOL_ERROR_CHARS);
      entries.push({ kind: 'tool', name: call.name, ok: ok, text: line });
    }

    var actions = extractActions(r);
    for (var j = 0; j < actions.length; j++) {
      entries.push({ kind: 'action', text: describeAnyAction(actions[j]), action: actions[j] });
    }

    if (r.stop_reason === 'max_iterations') {
      entries.push({
        kind: 'note',
        text: 'Stopped at the tool-call limit before the model finished; ' +
          'the tool calls above hold what was computed.'
      });
    }

    var provider = typeof r.provider === 'string' ? r.provider : '';
    var model = typeof r.model === 'string' ? r.model : '';
    var who = provider && model ? provider + ' / ' + model : (provider || model);
    if (who) {
      if (isNum(elapsedSeconds)) who += ', ' + formatElapsed(elapsedSeconds);
      entries.push({ kind: 'meta', text: who });
    }
    return entries;
  }

  // ---------------------------------------------------------------------
  // Client actions
  // ---------------------------------------------------------------------

  function satPosition(sat) {
    if (!sat || !isNum(sat.lastLat) || !isNum(sat.lastLon)) return null;
    return { lat: sat.lastLat, lon: sat.lastLon, altKm: isNum(sat.lastAlt) ? sat.lastAlt : 0 };
  }

  function clampHeightKm(km) {
    return Math.max(MIN_FLY_HEIGHT_KM, Math.min(MAX_FLY_HEIGHT_KM, km));
  }

  // Decide what a fly_to action means for this globe. The server's action
  // (sda/agent.py, _tool_fly_to) can carry norad_id (with a name when the server
  // knows it), latitude_deg and longitude_deg, altitude_km (camera standoff) and
  // a label, in any combination that has a norad_id or both coordinates.
  //
  //   satellite on the globe  select it; the page's own selection already frames
  //                           it, so a camera flight is added only when the
  //                           action gave an explicit standoff
  //   satellite not on globe  fall back to the coordinates, if it sent any
  //   coordinates only        fly the camera there
  //
  // The returned plan is data; applying it is the DOM layer's job.
  function planFlyTo(action, byNoradId) {
    var a = isObject(action) ? action : {};
    var plan = {
      ok: false, noradId: null, select: false, flight: null,
      label: (typeof a.label === 'string') ? a.label : '',
      reason: '', text: describeAction(a)
    };

    var norad = readNorad(a);
    var coords = readCoords(a);
    var standoff = isNum(a.altitude_km) ? a.altitude_km : null;
    var sat = norad !== null ? lookupSat(byNoradId, norad) : null;

    if (sat) {
      plan.ok = true;
      plan.noradId = norad;
      plan.select = true;
      if (standoff !== null) {
        var pos = satPosition(sat);
        if (pos) {
          plan.flight = { lat: pos.lat, lon: pos.lon, heightKm: clampHeightKm(pos.altKm + standoff) };
        } else if (coords) {
          plan.flight = { lat: coords.lat, lon: coords.lon, heightKm: clampHeightKm(standoff) };
        }
      }
      return plan;
    }

    if (coords) {
      plan.ok = true;
      plan.flight = {
        lat: coords.lat, lon: coords.lon,
        heightKm: clampHeightKm(standoff !== null ? standoff : DEFAULT_FLY_HEIGHT_KM)
      };
      return plan;
    }

    if (norad !== null) {
      plan.reason = 'NORAD ' + norad + ' is not on the globe, and the action had no coordinates.';
    } else if (a.norad_id != null) {
      plan.reason = 'The satellite id in the action is not a valid NORAD number.';
    } else {
      plan.reason = 'The action named no satellite and no usable coordinates.';
    }
    return plan;
  }

  // ---------------------------------------------------------------------
  // Failures
  // ---------------------------------------------------------------------

  // What a thrown value means. Structured failures from the request code carry a
  // kind already and pass through; a timer-driven abort is a timeout; anything
  // else (fetch rejects with a TypeError when the server is down) is the network.
  function classifyThrown(err, timedOut, timeoutMs) {
    if (err && typeof err === 'object' && typeof err.kind === 'string') return err;
    if (timedOut) return { kind: 'timeout', timeoutMs: timeoutMs || REQUEST_TIMEOUT_MS };
    return { kind: 'network', message: (err && err.message) ? String(err.message) : '' };
  }

  function providerNames(detail) {
    var list = isObject(detail) && Array.isArray(detail.providers) ? detail.providers : [];
    var failed = [];
    var configured = [];
    for (var i = 0; i < list.length; i++) {
      var p = list[i];
      if (!isObject(p) || !p.configured || typeof p.name !== 'string') continue;
      configured.push(p.name);
      if (p.last_error) failed.push(p.name);
    }
    return (failed.length ? failed : configured).join(', ');
  }

  // A failure as one plain sentence plus an optional quieter hint line. `err` is
  // {kind: 'http', status, body} for a server answer (body is the parsed JSON,
  // FastAPI's {detail: ...}), or {kind: 'timeout' | 'network' | 'parse'}.
  function describeError(err) {
    var e = isObject(err) ? err : {};
    var out = { message: 'Something went wrong.', hint: '' };

    if (e.kind === 'timeout') {
      var ms = isNum(e.timeoutMs) ? e.timeoutMs : REQUEST_TIMEOUT_MS;
      out.message = 'No answer after ' + formatElapsed(ms / 1000) + '. ' +
        'The model may still be working on it; wait a minute and try again.';
      return out;
    }
    if (e.kind === 'network') {
      out.message = 'Could not reach the server. Check that it is running, then try again.';
      return out;
    }
    if (e.kind === 'parse') {
      out.message = 'The server sent a reply the panel could not read (HTTP ' + e.status + ').';
      return out;
    }
    if (e.kind !== 'http') {
      if (e.message) out.message = 'Something went wrong: ' + e.message;
      return out;
    }

    var status = e.status;
    var body = isObject(e.body) ? e.body : {};
    var detail = body.detail;
    var code = isObject(detail) ? detail.error : '';

    if (status === 503 && code === 'no_llm_provider_configured') {
      out.message = 'The agent has no language model set up on this server.';
      out.hint = typeof detail.setup === 'string' ? detail.setup : '';
    } else if (status === 502 && code === 'llm_providers_failed') {
      var names = providerNames(detail);
      out.message = 'The language model' + (names ? ' (' + names + ')' : '') +
        ' could not answer that. Try again in a moment.';
      out.hint = typeof detail.message === 'string' ? clip(detail.message, HINT_CHARS) : '';
    } else if (status === 422 && typeof detail === 'string') {
      out.message = 'The server rejected the message: ' + detail.replace(/\.$/, '') + '.';
    } else if (status === 422 && Array.isArray(detail) && isObject(detail[0])) {
      var loc = Array.isArray(detail[0].loc) ? detail[0].loc.filter(function (part) {
        return part !== 'body';
      }).join('.') : '';
      out.message = 'The server rejected the request (' + (loc ? loc + ': ' : '') +
        String(detail[0].msg || 'invalid') + ').';
    } else if (status === 429) {
      var wait = isNum(body.retry_after_seconds) ? body.retry_after_seconds : 0;
      out.message = 'Too many requests just now. ' +
        (wait > 0 ? 'Wait ' + wait + ' s and try again.' : 'Wait a few seconds and try again.');
    } else if (status === 404) {
      out.message = 'This server has no agent endpoint. It may be an older build.';
    } else {
      out.message = 'The server answered with an error (HTTP ' + status + ').';
      out.hint = typeof detail === 'string' ? clip(detail, HINT_CHARS) : '';
    }
    return out;
  }

  // GET /agent/health -> {state, text, hint}. States: ready (a provider will
  // answer), cooling (configured but backing off after a failure), unconfigured
  // (the server's own setup text goes in hint), unreachable.
  function describeHealth(health) {
    if (!isObject(health) || !Array.isArray(health.providers)) {
      return { state: 'unreachable', text: 'The agent status could not be read from the server.', hint: '' };
    }
    if (!health.configured) {
      return {
        state: 'unconfigured',
        text: 'No language model is configured on this server.',
        hint: typeof health.setup === 'string' ? health.setup : ''
      };
    }

    var active = health.active_provider;
    var cooling = [];
    var soonest = Infinity;
    var lastError = '';
    for (var i = 0; i < health.providers.length; i++) {
      var p = health.providers[i];
      if (!isObject(p) || typeof p.name !== 'string') continue;
      if (active && p.name === active) {
        return {
          state: 'ready',
          text: 'Answers from ' + p.name + (p.model ? ' (' + p.model + ')' : '') + '.',
          hint: ''
        };
      }
      if (p.configured && !p.available) {
        cooling.push(p.name);
        if (isNum(p.cooldown_remaining_s)) soonest = Math.min(soonest, p.cooldown_remaining_s);
        if (!lastError && typeof p.last_error === 'string') lastError = p.last_error;
      }
    }
    if (active) {
      return { state: 'ready', text: 'Answers from ' + active + '.', hint: '' };
    }
    if (!cooling.length) {
      return { state: 'cooling', text: 'No provider is ready right now.', hint: '' };
    }
    var secs = isFinite(soonest) ? Math.ceil(soonest) : 0;
    var text = cooling.length === 1
      ? cooling[0] + ' is cooling down after a failure (' + secs + ' s left).'
      : cooling.join(', ') + ' are cooling down after failures (' + secs + ' s until the first retries).';
    return { state: 'cooling', text: text, hint: clip(lastError, HINT_CHARS) };
  }

  // ---------------------------------------------------------------------
  // The owner's Claude (sda/routes/assistant.py)
  // ---------------------------------------------------------------------

  // GET /api/assistant/status -> {backend, text, note, chat}.
  //   available                     claude-code, chat on
  //   backend null (anyone else)    none: the refusal sentence, no chat box
  //   backend named, not available  agent, with the reason kept as a note
  //   unreadable                    agent, as the panel always worked
  function describeAssistantStatus(status) {
    if (!isObject(status) || typeof status.available !== 'boolean') {
      return { backend: 'agent', text: '', note: '', chat: true };
    }
    var reason = typeof status.reason === 'string' ? status.reason.trim() : '';
    if (status.available === true) {
      return {
        backend: 'claude-code',
        text: 'Answers from Claude on your own plan, through Claude Code on this computer.',
        note: '', chat: true
      };
    }
    if (status.backend == null) {
      return { backend: 'none', text: reason || OWNER_ONLY, note: '', chat: false };
    }
    return {
      backend: 'agent', text: '',
      note: 'Claude: ' + (reason || 'not available on this computer.') +
        ' Using the server agent instead.',
      chat: true
    };
  }

  // The camera as the assistant's view object (AssistantChatRequest.view):
  // degrees, metres, and the simulation time. Inputs are the raw pieces so
  // this is testable: a Cesium Cartographic (radians, metres), heading and
  // pitch in radians, and the simulation Date. Null when the camera is unknown.
  function buildViewContext(parts) {
    var p = parts || {};
    var cam = p.camera;
    if (!cam || !isNum(cam.latitude) || !isNum(cam.longitude) || !isNum(cam.height)) return null;
    var heading = isNum(p.heading) ? p.heading / DEG : 0;
    heading = ((heading % 360) + 360) % 360;
    var pitch = isNum(p.pitch) ? p.pitch / DEG : -90;
    var lon = ((cam.longitude / DEG + 180) % 360 + 360) % 360 - 180;
    var when = (p.time instanceof Date && isFinite(p.time.getTime())) ? p.time : new Date();
    return {
      lat: round(Math.max(-90, Math.min(90, cam.latitude / DEG)), 5),
      lon: round(lon, 5),
      height_m: round(Math.max(-1000, cam.height), 1),
      heading_deg: round(heading, 1),
      pitch_deg: round(Math.max(-90, Math.min(90, pitch)), 1),
      time_iso: when.toISOString()
    };
  }

  // The JSON body for POST /api/assistant/chat. The server keeps the last ten
  // exchanges under session_id, so only the new question is sent.
  function buildAssistantBody(conversation, text, view, image) {
    var body = { message: clip(String(text == null ? '' : text).trim(), ASSISTANT_MAX_CHARS) };
    var sid = conversation && conversation.sessionId;
    if (typeof sid === 'string' && sid) body.session_id = sid;
    if (isObject(view)) body.view = view;
    if (typeof image === 'string' && /^data:image\/(jpeg|png);base64,/.test(image) &&
        image.length <= MAX_IMAGE_CHARS) {
      body.image = image;
    }
    return body;
  }

  // Claude writes markdown. The panel never parses it into elements: an image
  // or link element would load a URL the model chose (and could leak the
  // conversation in its query string). The marks are taken out of the text
  // instead, and every URL stays visible as plain text the owner can copy.
  function tidyReply(text) {
    return String(text == null ? '' : text)
      .replace(/!\[([^\]\n]*)\]\(([^)\s]*)[^)\n]*\)/g, function (m, alt, url) {
        return (alt ? 'image "' + alt + '"' : 'image') + ' (' + url + ')';
      })
      .replace(/\[([^\]\n]+)\]\(([^)\s]*)[^)\n]*\)/g, function (m, label, url) {
        return label === url ? url : label + ' (' + url + ')';
      })
      .replace(/^#{1,6}[ \t]+/gm, '')
      .replace(/\*\*([^*\n]+)\*\*/g, '$1')
      .replace(/__([^_\n]+)__/g, '$1')
      .replace(/`([^`\n]+)`/g, '$1');
  }

  // AssistantChatResponse ({reply, actions, trace: [{tool, input, ok}],
  // session_id, model}) in the agent's shape, so one renderer shows both.
  function normalizeAssistantResponse(resp) {
    var r = isObject(resp) ? resp : {};
    var trace = [];
    var list = Array.isArray(r.trace) ? r.trace : [];
    for (var i = 0; i < list.length; i++) {
      var t = list[i];
      if (!isObject(t) || typeof t.tool !== 'string' || !t.tool) continue;
      trace.push({
        name: t.tool,
        arguments: isObject(t.input) ? t.input : {},
        ok: t.ok === true,
        error: t.ok === true ? '' : 'the tool reported an error'
      });
    }
    return {
      text: typeof r.reply === 'string' ? tidyReply(r.reply) : '',
      trace: trace,
      actions: Array.isArray(r.actions) ? r.actions : [],
      session_id: typeof r.session_id === 'string' ? r.session_id : '',
      provider: ASSISTANT_PROVIDER,
      model: typeof r.model === 'string' ? r.model : ''
    };
  }

  // The assistant's failures are already sentences written by the server (the
  // owner-only refusal, the plan limit, not signed in, busy, too slow), so a
  // string detail is shown as it is. Everything else reads as for the agent.
  function describeAssistantError(err) {
    var e = isObject(err) ? err : {};
    var body = isObject(e.body) ? e.body : {};
    if (e.kind === 'http' && typeof body.detail === 'string' && body.detail &&
        !isNum(body.retry_after_seconds) && e.status !== 422) {
      return { message: body.detail, hint: '' };
    }
    if (e.kind === 'http' && e.status === 404) {
      return { message: 'This server has no assistant endpoint. It may be an older build.', hint: '' };
    }
    return describeError(err);
  }

  // A JPEG data URL of what the canvas shows, at most maxWidth pixels wide,
  // through an offscreen canvas made with doc.createElement. Too large for the
  // route (MAX_IMAGE_CHARS) means a lower quality, then half the width. '' when
  // the canvas cannot be read.
  function snapshotCanvas(canvas, maxWidth, doc) {
    if (!canvas || !isNum(canvas.width) || !isNum(canvas.height) ||
        canvas.width <= 0 || canvas.height <= 0) return '';
    var limit = (isNum(maxWidth) && maxWidth >= 64) ? Math.floor(maxWidth) : SNAPSHOT_MAX_WIDTH;
    var tries = [[limit, SNAPSHOT_QUALITY], [limit, 0.6], [Math.floor(limit / 2), 0.6]];
    for (var i = 0; i < tries.length; i++) {
      var width = Math.min(canvas.width, tries[i][0]);
      var url;
      if (width === canvas.width) {
        url = canvas.toDataURL('image/jpeg', tries[i][1]);
      } else {
        var height = Math.max(1, Math.round(canvas.height * width / canvas.width));
        var small = doc.createElement('canvas');
        small.width = width;
        small.height = height;
        small.getContext('2d').drawImage(canvas, 0, 0, width, height);
        url = small.toDataURL('image/jpeg', tries[i][1]);
      }
      if (typeof url === 'string' && url.length <= MAX_IMAGE_CHARS &&
          /^data:image\/(jpeg|png);base64,/.test(url)) return url;
    }
    return '';
  }

  // ---------------------------------------------------------------------
  // Panel (DOM layer)
  // ---------------------------------------------------------------------

  var STYLE = [
    '.agentpanel-health { font-size: 10px; margin-bottom: 4px; opacity: 0.9; }',
    '.agentpanel-health.agentpanel-bad { color: #ff8800; }',
    '.agentpanel-hint { font-size: 9px; color: var(--hud-dim, #a5abb3); white-space: pre-wrap;',
    '  overflow-wrap: anywhere; margin: 2px 0 6px; line-height: 1.35; }',
    '.agentpanel-hint:empty { display: none; }',
    '.agentpanel-starters { display: flex; flex-direction: column; gap: 3px; margin-bottom: 6px; }',
    '.agentpanel .agentpanel-starter, .agentpanel .agentpanel-action {',
    '  text-align: left; padding: 4px 6px; letter-spacing: 0.5px; }',
    '.agentpanel .mode-btn:disabled { opacity: 0.4; cursor: default; }',
    '.agentpanel-log { max-height: 260px; overflow-y: auto; margin-bottom: 6px;',
    '  scrollbar-width: thin; scrollbar-color: rgba(138,180,248,0.3) transparent; }',
    '.agentpanel-log:empty { display: none; }',
    '.agentpanel-entry { margin: 0 0 6px; font-size: 11px; line-height: 1.35;',
    '  white-space: pre-wrap; overflow-wrap: anywhere; }',
    '.agentpanel-user { color: var(--hud-dim, #a5abb3); border-left: 2px solid rgba(138,180,248,0.4);',
    '  padding-left: 6px; }',
    '.agentpanel-tool, .agentpanel-meta, .agentpanel-note { font-size: 9px; opacity: 0.6; }',
    '.agentpanel-tool.agentpanel-failed { color: #ff8800; opacity: 0.85; }',
    '.agentpanel .agentpanel-action { display: block; width: 100%; margin: 0 0 3px; font-size: 9px; }',
    '.agentpanel-error { font-size: 10px; color: #ff6050; border: 1px solid rgba(255,80,60,0.3);',
    '  padding: 4px 6px; border-radius: 2px; }',
    '.agentpanel-status { font-size: 10px; color: var(--hud-dim, #a5abb3); min-height: 12px; }',
    '.agentpanel-input { width: 100%; box-sizing: border-box; resize: vertical; font-size: 11px;',
    '  font-family: inherit; padding: 5px 6px; border-radius: 2px; color: var(--hud-color, #8ab4f8);',
    '  background: rgba(138,180,248,0.05); border: 1px solid rgba(138,180,248,0.2); }',
    '.agentpanel-input:focus { outline: none; border-color: var(--hud-color, #8ab4f8); }',
    '.agentpanel-row { display: flex; gap: 4px; margin-top: 4px; }',
    '.agentpanel-row .mode-btn { flex: 1 1 auto; }',
    '.agentpanel-disclaimer { font-size: 8px; color: var(--hud-dim, #a5abb3); line-height: 1.3;',
    '  margin-top: 6px; }',
    '.agentpanel-disclaimer:empty { display: none; }',
    '.agentpanel-claude-note { font-size: 9px; color: #ff8800; margin: 0 0 6px; line-height: 1.35; }',
    '.agentpanel-claude-note:empty { display: none; }',
    '.agentpanel [hidden] { display: none !important; }'
  ].join('\n');

  var MAX_LOG_ENTRIES = 300;

  var styleAdded = false;
  var active = null; // the panel built by the latest init(), for focus()

  function addStyles() {
    if (styleAdded || !document.head) return;
    styleAdded = true;
    var style = document.createElement('style');
    style.textContent = STYLE;
    document.head.appendChild(style);
  }

  function el(tag, className, text) {
    var node = document.createElement(tag);
    if (className) node.className = className;
    if (text != null) node.textContent = text;
    return node;
  }

  function button(label, className, onClick) {
    var b = el('button', 'mode-btn ' + className, label);
    b.type = 'button';
    b.addEventListener('click', onClick);
    return b;
  }

  // Run a call into the page. Anything the page's callbacks throw stays here:
  // the globe matters more than the chat.
  function guard(fn) {
    try {
      return fn();
    } catch (err) {
      if (global.console && console.warn) console.warn('agent panel: ' + (err && err.message));
      return undefined;
    }
  }

  // fetch with a timer, reduced to a promise of {status, body} (2xx and JSON) or
  // a rejection that is always a structured failure ({kind: http | parse |
  // timeout | network}), never a bare Error.
  function request(url, options, timeoutMs) {
    return new Promise(function (resolve, reject) {
      var timedOut = false;
      var controller = (typeof AbortController === 'function') ? new AbortController() : null;
      var timer = setTimeout(function () {
        timedOut = true;
        if (controller) controller.abort();
        else reject(classifyThrown(null, true, timeoutMs));
      }, timeoutMs);
      function done() { clearTimeout(timer); }
      if (controller) options.signal = controller.signal;

      var pending;
      try {
        pending = fetch(url, options);
      } catch (err) {
        done();
        reject(classifyThrown(err, false, timeoutMs));
        return;
      }
      pending.then(function (res) {
        return res.text().then(function (raw) {
          done();
          var body = null;
          var readable = true;
          try { body = raw ? JSON.parse(raw) : null; } catch (err) { readable = false; }
          if (!res.ok) reject({ kind: 'http', status: res.status, body: body });
          else if (!readable || !isObject(body)) reject({ kind: 'parse', status: res.status });
          else resolve({ status: res.status, body: body });
        });
      }).then(null, function (err) {
        done();
        reject(classifyThrown(err, timedOut, timeoutMs));
      });
    });
  }

  function buildPanel(ctx) {
    addStyles();
    var api = (typeof ctx.api === 'string' ? ctx.api : '').replace(/\/+$/, '');
    var timeoutMs = (isNum(ctx.timeoutMs) && ctx.timeoutMs > 0) ? ctx.timeoutMs : REQUEST_TIMEOUT_MS;

    var root = el('div', 'panel agentpanel');
    var title = el('h3', '', 'Agent');
    var body = el('div', 'panel-body');
    root.appendChild(title);
    root.appendChild(body);
    ctx.mount.appendChild(root);


    var health = el('div', 'agentpanel-health');
    body.appendChild(health);

    if (ctx.isStatic) {
      // The static build never asks for the assistant or the agent.
      health.textContent = 'The agent needs the live server, so it is off in this static demo.';
      return {
        focus: function () { return false; },
        backend: function () { return 'none'; },
        viewContext: function () { return null; },
        snapshot: function () { return ''; }
      };
    }

    health.textContent = 'Checking the agent...';
    var healthHint = el('div', 'agentpanel-hint');
    var claudeNote = el('div', 'agentpanel-claude-note');
    var starters = el('div', 'agentpanel-starters');
    var log = el('div', 'agentpanel-log');
    log.setAttribute('role', 'log');
    log.setAttribute('aria-live', 'polite');
    var status = el('div', 'agentpanel-status');
    var input = el('textarea', 'agentpanel-input');
    input.rows = 2;
    input.maxLength = 2000;
    input.placeholder = 'Ask about the satellites on screen';
    input.setAttribute('aria-label', 'Message to the agent');
    var row = el('div', 'agentpanel-row');
    var disclaimer = el('div', 'agentpanel-disclaimer');

    var controls = []; // buttons that sit idle while a request is in flight
    var state = { busy: false, timer: null, startedAt: 0, conversation: { sessionId: null },
                  backend: 'pending' };
    var backendReady = null; // a promise of the backend, set by checkBackend()

    body.appendChild(healthHint);
    body.appendChild(claudeNote);
    body.appendChild(starters);
    body.appendChild(log);
    body.appendChild(status);
    body.appendChild(input);
    body.appendChild(row);
    body.appendChild(disclaimer);

    function showStatus(text) { status.textContent = text; }

    function showHealth(info) {
      health.className = 'agentpanel-health' + (info.state === 'ready' ? '' : ' agentpanel-bad');
      health.textContent = info.text;
      healthHint.textContent = info.hint;
    }

    function checkHealth() {
      request(api + '/agent/health', { method: 'GET', headers: { Accept: 'application/json' } },
              HEALTH_TIMEOUT_MS)
        .then(function (res) { showHealth(describeHealth(res.body)); },
              function () { showHealth(describeHealth(null)); });
    }

    // The chat box and everything that only makes sense with it.
    var chatParts = [starters, log, status, input, row, disclaimer];

    function useBackend(info) {
      state.backend = info.backend;
      if (info.backend === 'claude-code') {
        title.textContent = ASSISTANT_TITLE;
        health.className = 'agentpanel-health';
        health.textContent = info.text;
        input.placeholder = 'Ask Claude about anything on the globe';
        input.setAttribute('aria-label', 'Message to Claude');
        lookBtn.hidden = false;
      } else if (info.backend === 'none') {
        health.className = 'agentpanel-health agentpanel-bad';
        health.textContent = info.text;
        healthHint.textContent = '';
        chatParts.forEach(function (node) { node.hidden = true; });
      } else {
        claudeNote.textContent = info.note;
        checkHealth();
      }
      return state.backend;
    }

    // Ask the server once which backend answers. Anything but a readable status
    // keeps the agent, which is how the panel worked before the assistant.
    function checkBackend() {
      backendReady = request(api + '/api/assistant/status',
                             { method: 'GET', headers: { Accept: 'application/json' } },
                             HEALTH_TIMEOUT_MS)
        .then(function (res) { return describeAssistantStatus(res.body); },
              function () { return describeAssistantStatus(null); })
        .then(useBackend)
        .then(null, function () { state.backend = 'agent'; return 'agent'; });
      return backendReady;
    }

    function viewNow() {
      return guard(function () {
        var camera = ctx.viewer && ctx.viewer.camera;
        if (!camera) return null;
        var when = (typeof ctx.simNow === 'function') ? ctx.simNow() : null;
        return buildViewContext({
          camera: camera.positionCartographic,
          heading: camera.heading,
          pitch: camera.pitch,
          time: when
        });
      }) || null;
    }

    // preserveDrawingBuffer is false, so the canvas is only readable in the
    // tick it was drawn: render, then read, with nothing in between.
    // Why the picture on screen may not go to a model (static/js/credits.js); '' when it may.
    function pictureBarred() {
      var credits = global.SDACredits;
      return credits && typeof credits.barred === 'function' ? credits.barred('ai')
        : 'The credits did not load, so it is not known whose picture this is and nothing is sent.';
    }

    function snapshotNow(maxWidth) {
      if (pictureBarred()) return '';
      return guard(function () {
        var viewer = ctx.viewer;
        if (!viewer || !viewer.scene || !viewer.scene.canvas) return '';
        if (typeof viewer.render === 'function') viewer.render();
        if (pictureBarred()) return ''; // a late tileset showed itself in that frame
        return snapshotCanvas(viewer.scene.canvas, maxWidth, document);
      }) || '';
    }

    // ---- Page access -------------------------------------------------------

    function liveSats() {
      return ctx.satEngine ? ctx.satEngine.byNoradId : null;
    }

    function sceneTimeIso() {
      var C = global.Cesium;
      var iso = guard(function () {
        if (C && C.JulianDate && ctx.viewer && ctx.viewer.clock) {
          return C.JulianDate.toDate(ctx.viewer.clock.currentTime).toISOString();
        }
        return null;
      });
      return iso || new Date().toISOString();
    }

    function currentScene() {
      return guard(function () {
        var cart = ctx.viewer && ctx.viewer.camera && ctx.viewer.camera.positionCartographic;
        var layers = (typeof ctx.getVisibleLayers === 'function') ? ctx.getVisibleLayers() : null;
        return buildScene({
          camera: cart ? { latitude: cart.latitude, longitude: cart.longitude, height: cart.height } : null,
          selectedId: ctx.satEngine ? ctx.satEngine.selectedId : null,
          byNoradId: liveSats(),
          visibleLayers: layers,
          timeIso: sceneTimeIso()
        });
      }) || null;
    }

    function feed(text) {
      if (typeof ctx.addIntelItem === 'function') guard(function () { ctx.addIntelItem(text); });
    }

    function flyCamera(flight) {
      var camera = ctx.viewer && ctx.viewer.camera;
      var C = global.Cesium;
      if (!camera || typeof camera.flyTo !== 'function' || !C || !C.Cartesian3) return;
      guard(function () {
        camera.flyTo({
          destination: C.Cartesian3.fromDegrees(flight.lon, flight.lat, flight.heightKm * 1000.0),
          orientation: { heading: 0, pitch: -Math.PI / 2, roll: 0 },
          duration: FLY_DURATION_S
        });
      });
    }

    // One handler per client action type (ACTION_TYPES holds their words). Each
    // returns {ok, reason, text} so the caller can report what did not happen.
    var actionHandlers = {
      fly_to: function (action) {
        var plan = planFlyTo(action, liveSats());
        if (!plan.ok) return plan;
        if (plan.select && typeof ctx.selectSatellite === 'function') {
          guard(function () { ctx.selectSatellite(plan.noradId); });
        }
        if (plan.flight) flyCamera(plan.flight);
        feed((state.backend === 'claude-code' ? 'Claude: ' : 'Agent: ') + plan.text);
        return plan;
      }
    };


    // A4: the page's own functions are globals of worldview.html (toggleLayer,
    // setBasemap, goLive, setClockDate, timeState, updateTimeDisplay), as the
    // other modules that switch layers already use them.
    function pageHooks() {
      var doc = global.document;
      return {
        dataLayers: global.SDADataLayers || null,
        layerBox: function (id) {
          return doc && typeof doc.getElementById === 'function' ? doc.getElementById('layer-' + id) : null;
        },
        toggleLayer: global.toggleLayer,
        setBasemap: global.setBasemap,
        goLive: global.goLive,
        setClockDate: global.setClockDate,
        timeState: global.timeState,
        updateTimeDisplay: global.updateTimeDisplay,
        directions: global.SDADirections || null
      };
    }

    ['set_layer', 'set_basemap', 'set_time', 'show_route'].forEach(function (type) {
      actionHandlers[type] = function (action) {
        var plan = applyPageAction(action, pageHooks());
        if (plan.ok) feed((state.backend === 'claude-code' ? 'Claude: ' : 'Agent: ') + plan.text);
        return plan;
      };
    });

    // look: once the view has settled, a picture goes back to Claude as the next
    // turn. One automatic picture per question, so a model that keeps asking
    // cannot loop; the Look button and the action chip still send another.
    function sendLookPicture() {
      if (state.busy) {
        showStatus('Claude asked to see the view; press Look to send it.');
        return;
      }
      var picture = snapshotNow(SNAPSHOT_MAX_WIDTH);
      if (!picture) {
        addEntry({ kind: 'note', text: pictureBarred() ||
          'The globe view could not be captured, so Claude did not get its picture.' });
        return;
      }
      state.autoLook = true;
      submit(LOOK_REPLY, false, picture);
    }

    actionHandlers.look = function () {
      var verb = 'look at the view';
      if (state.backend !== 'claude-code') return { ok: false, verb: verb, reason: 'only Claude on your plan can see the globe.' };
      if (state.lookSent) {
        return { ok: false, verb: verb, reason: 'Claude already had one picture for this question; press Look to send another.' };
      }
      state.lookSent = true;
      var started = Date.now();
      (function wait() {
        var loaded = guard(function () { return ctx.viewer.scene.globe.tilesLoaded; });
        var waited = Date.now() - started;
        // ctx.lookWaitMs shortens both waits in tests, keeping their ratio.
        var least = isNum(ctx.lookWaitMs) ? ctx.lookWaitMs : LOOK_MIN_WAIT_MS;
        var most = least * (LOOK_MAX_WAIT_MS / LOOK_MIN_WAIT_MS);
        if (waited >= most || (waited >= least && loaded !== false)) {
          sendLookPicture();
        } else {
          if (!state.busy) showStatus('Taking a picture for Claude once the view settles...');
          global.setTimeout(wait, Math.min(400, least));
        }
      })();
      return { ok: true, text: describeLook() };
    };

    // Carry out one client action. Returns the plan so the caller can report a
    // view that could not be moved.
    function applyAction(action) {
      var type = isObject(action) ? action.type : '';
      if (typeof type !== 'string' || !Object.prototype.hasOwnProperty.call(actionHandlers, type)) {
        return { ok: false, reason: 'this page has no "' + String(type) + '" action.' };
      }
      return actionHandlers[type](action);
    }

    function replay(action) {
      if (isObject(action) && action.type === 'look') state.lookSent = false;
      var plan = applyAction(action);
      if (!plan.ok) addEntry({ kind: 'note', text: 'Could not ' + (plan.verb || 'move the view') + ': ' + plan.reason });
    }

    // ---- Transcript --------------------------------------------------------

    function addEntry(entry) {
      var node;
      if (entry.kind === 'action') {
        node = button(entry.text, 'agentpanel-action', function () { replay(entry.action); });
      } else if (entry.kind === 'error') {
        node = el('div', 'agentpanel-entry agentpanel-error', entry.text);
        if (entry.hint) node.appendChild(el('div', 'agentpanel-hint', entry.hint));
        if (entry.retryText) {
          node.appendChild(button('Retry', 'agentpanel-retry', function () {
            if (state.busy) return;
            if (node.parentNode) node.parentNode.removeChild(node);
            submit(entry.retryText, true, entry.retryImage);
          }));
        }
      } else {
        var classes = 'agentpanel-entry agentpanel-' + entry.kind;
        if (entry.kind === 'tool' && entry.ok === false) classes += ' agentpanel-failed';
        node = el('div', classes, entry.text);
      }
      log.appendChild(node);
      while (log.children.length > MAX_LOG_ENTRIES) log.removeChild(log.children[0]);
      log.scrollTop = log.scrollHeight;
      return node;
    }

    // ---- One request at a time --------------------------------------------

    function setBusy(on) {
      for (var i = 0; i < controls.length; i++) controls[i].disabled = on;
    }

    function workingText(seconds) {
      if (state.backend === 'claude-code') return 'Claude is working... ' + formatElapsed(seconds);
      return 'Working... ' + formatElapsed(seconds) +
        (seconds >= 15 ? ' (a local model can take a minute or more)' : '');
    }

    function finish() {
      state.busy = false;
      if (state.timer !== null) clearInterval(state.timer);
      state.timer = null;
      showStatus('');
      setBusy(false);
    }

    function onAnswer(resp, elapsed) {
      try {
        if (typeof resp.session_id === 'string' && resp.session_id) {
          state.conversation.sessionId = resp.session_id;
        }
        var notes = [];
        extractActions(resp).forEach(function (action) {
          var plan = applyAction(action);
          if (!plan.ok) notes.push({ kind: 'note', text: 'Could not ' + (plan.verb || 'move the view') + ': ' + plan.reason });
        });
        var entries = responseToEntries(resp, elapsed);
        var last = entries[entries.length - 1];
        var at = (last && last.kind === 'meta') ? entries.length - 1 : entries.length;
        entries.splice.apply(entries, [at, 0].concat(notes));
        entries.forEach(addEntry);
        var legal = disclaimerOf(resp);
        if (legal) disclaimer.textContent = legal;
      } finally {
        finish();
      }
    }

    function onFailure(err, message, image) {
      try {
        if (state.backend === 'claude-code') {
          var said = describeAssistantError(err);
          addEntry({ kind: 'error', text: said.message, hint: said.hint,
                     retryText: message, retryImage: image });
          // Not signed in or the plan at its limit: the status line says so too,
          // so the panel never looks ready when it is not.
          if (err && err.kind === 'http' && err.status === 503) {
            health.className = 'agentpanel-health agentpanel-bad';
            health.textContent = said.message;
          }
          finish();
          return;
        }
        var info = describeError(err);
        addEntry({ kind: 'error', text: info.message, hint: info.hint, retryText: message });
      } finally {
        if (state.busy) {
          finish();
          checkHealth(); // the status line may have changed (a provider now cooling down)
        }
      }
    }

    // POST the question to whichever backend answers and render the result.
    function send(message, image) {
      var assistant = state.backend === 'claude-code';
      var payload = assistant
        ? buildAssistantBody(state.conversation, message, viewNow(), image)
        : buildRequestBody(state.conversation, message, currentScene(), ctx.maxIterations);
      request(api + (assistant ? '/api/assistant/chat' : '/agent/chat'), {
        method: 'POST',
        headers: { 'Content-Type': 'application/json', Accept: 'application/json' },
        body: JSON.stringify(payload)
      }, assistant && !isNum(ctx.timeoutMs) ? ASSISTANT_TIMEOUT_MS : timeoutMs).then(function (res) {
        var answer = assistant ? normalizeAssistantResponse(res.body) : res.body;
        onAnswer(answer, (Date.now() - state.startedAt) / 1000);
      }, function (err) {
        onFailure(err, message, image);
      }).then(null, function (err) {
        // Rendering itself failed. The globe and the panel stay usable.
        if (global.console && console.warn) console.warn('agent panel: ' + (err && err.message));
        finish();
      });
    }

    // Send `text` (default: the input box), with an optional picture of the
    // view for the assistant. A retry resends without adding a second copy of
    // the user's message to the transcript. A question asked before the panel
    // knows its backend waits for it rather than guessing.
    function submit(text, isRetry, image) {
      if (state.busy) return;
      var message = String(text == null ? input.value : text).trim();
      if (!message) return;
      if (state.autoLook) state.autoLook = false; else if (!isRetry) state.lookSent = false;

      state.busy = true;
      setBusy(true);
      if (!isRetry) {
        addEntry({ kind: 'user', text: image ? message + ' [with a picture of the view]' : message });
        if (text == null) input.value = '';
      }
      state.startedAt = Date.now();
      showStatus(workingText(0));
      state.timer = setInterval(function () {
        showStatus(workingText((Date.now() - state.startedAt) / 1000));
      }, 1000);

      Promise.resolve(backendReady).then(function () {
        if (state.backend === 'none') {
          finish();
          return;
        }
        send(message, state.backend === 'claude-code' ? image : undefined);
      });
    }

    // ---- Controls ----------------------------------------------------------

    for (var i = 0; i < STARTERS.length; i++) {
      (function (starter) {
        var b = button(starter.label, 'agentpanel-starter', function () { submit(starter.prompt); });
        b.title = starter.prompt;
        starters.appendChild(b);
        controls.push(b);
      })(STARTERS[i]);
    }

    // Keys typed here must not reach the page's global handler, where "i" is the
    // basemap toggle and space is play/pause.
    function stop(e) { e.stopPropagation(); }
    input.addEventListener('keydown', function (e) {
      e.stopPropagation();
      if (e.key === 'Enter' && !e.shiftKey && !e.isComposing && e.keyCode !== 229) {
        e.preventDefault();
        submit();
      } else if (e.key === 'Escape') {
        input.blur();
      }
    });
    input.addEventListener('keypress', stop);
    input.addEventListener('keyup', stop);
    // Space on a focused button would otherwise also pause the simulation clock.
    ['keydown', 'keypress', 'keyup'].forEach(function (type) {
      root.addEventListener(type, function (e) {
        if (e.key === ' ' || e.key === 'Spacebar') e.stopPropagation();
      });
    });

    var sendBtn = button('Send', 'agentpanel-send', function () { submit(); });
    row.appendChild(sendBtn);
    controls.push(sendBtn);

    // Look: a picture of the globe as it is now goes with the question, to the
    // owner's Claude only. The box's own text is the question when it has any.
    var lookBtn = button('Look', 'agentpanel-look', function () {
      if (state.busy || state.backend !== 'claude-code') return;
      var typed = input.value.trim();
      var picture = snapshotNow(SNAPSHOT_MAX_WIDTH);
      if (!picture) {
        showStatus(pictureBarred() || 'The globe view could not be captured, so nothing was sent.');
        return;
      }
      if (typed) input.value = '';
      submit(typed || LOOK_PROMPT, false, picture);
    });
    lookBtn.title = 'Send Claude a picture of the globe as it is now';
    lookBtn.hidden = true;
    row.appendChild(lookBtn);
    controls.push(lookBtn);

    // Dictation uses the browser's own SpeechRecognition where it exists. In
    // Chrome that sends audio to the browser vendor's speech service; nothing
    // else is called and no key is needed. Hidden where the API is missing.
    var Recognition = global.SpeechRecognition || global.webkitSpeechRecognition;
    if (typeof Recognition === 'function') {
      var listening = null;
      var micBtn = button('Mic', 'agentpanel-mic', function () {
        if (state.busy) return;
        if (listening) {
          guard(function () { listening.stop(); });
          return;
        }
        try {
          var rec = new Recognition();
          rec.lang = (global.navigator && global.navigator.language) || 'en-US';
          rec.interimResults = false;
          rec.continuous = false;
          rec.maxAlternatives = 1;
          rec.onresult = function (ev) {
            var said = '';
            var results = (ev && ev.results) || [];
            for (var r = (ev && ev.resultIndex) || 0; r < results.length; r++) {
              var res = results[r];
              if (res && res.isFinal === false) continue;
              if (res && res[0] && typeof res[0].transcript === 'string') said += res[0].transcript;
            }
            said = said.trim();
            if (said) input.value = input.value ? input.value.replace(/\s+$/, '') + ' ' + said : said;
          };
          rec.onerror = function (ev) {
            var code = ev && ev.error;
            showStatus(code === 'not-allowed' || code === 'service-not-allowed'
              ? 'Microphone access was refused by the browser.'
              : code === 'no-speech' ? 'No speech was heard.'
              : 'Microphone dictation failed' + (code ? ' (' + code + ')' : '') + '.');
          };
          rec.onend = function () {
            listening = null;
            micBtn.classList.remove('active');
            if (status.textContent === 'Listening...') showStatus('');
          };
          listening = rec;
          micBtn.classList.add('active');
          showStatus('Listening...');
          rec.start();
        } catch (err) {
          listening = null;
          micBtn.classList.remove('active');
          showStatus('Microphone dictation could not start.');
        }
      });
      micBtn.title = "Dictate with the browser's built-in speech recognition";
      row.appendChild(micBtn);
      controls.push(micBtn);
    }

    var clearBtn = button('New chat', 'agentpanel-clear', function () {
      if (state.busy) return;
      state.conversation = { sessionId: null };
      while (log.firstChild) log.removeChild(log.firstChild);
      showStatus('');
    });
    row.appendChild(clearBtn);
    controls.push(clearBtn);

    checkBackend();

    return {
      focus: function () {
        if (state.backend === 'none') return false;
        root.classList.remove('collapsed');
        guard(function () { if (root.scrollIntoView) root.scrollIntoView({ block: 'nearest' }); });
        input.focus();
        return true;
      },
      backend: function () { return state.backend === 'pending' ? 'agent' : state.backend; },
      viewContext: viewNow,
      snapshot: snapshotNow
    };
  }

  // Build the panel inside ctx.mount. Called once, after the globe and the
  // satellite layer are up. Never throws: a broken chat panel must not take the
  // globe with it.
  function init(ctx) {
    try {
      if (!ctx || !ctx.mount || typeof document === 'undefined') return;
      active = buildPanel(ctx);
    } catch (err) {
      if (global.console && console.warn) console.warn('agent panel failed to start: ' + (err && err.message));
    }
  }

  // Put the cursor in the input (opening the panel if it is collapsed). The page
  // decides which key calls this; the panel registers no shortcut of its own.
  function focus() {
    if (!active) return false;
    return guard(function () { return active.focus(); }) === true;
  }

  // Which backend answers: 'claude-code' (the owner's plan), 'agent' (the
  // server's agent) or 'none' (not the owner, or the static build). Before the
  // status answer arrives it is 'agent', what the panel used before.
  function backend() {
    if (!active) return 'none';
    return guard(function () { return active.backend(); }) || 'none';
  }

  // {lat, lon, height_m, heading_deg, pitch_deg, time_iso} for the camera now.
  function viewContext() {
    if (!active) return null;
    return guard(function () { return active.viewContext(); }) || null;
  }

  // A JPEG data URL of the globe, at most maxWidth (default 1280) pixels wide.
  function snapshot(maxWidth) {
    if (!active) return '';
    var width = isNum(maxWidth) ? maxWidth : SNAPSHOT_MAX_WIDTH;
    return guard(function () { return active.snapshot(width); }) || '';
  }

  global.SDAAgentPanel = {
    init: init,
    focus: focus,
    backend: backend,
    viewContext: viewContext,
    snapshot: snapshot,
    REQUEST_TIMEOUT_MS: REQUEST_TIMEOUT_MS,
    ASSISTANT_TIMEOUT_MS: ASSISTANT_TIMEOUT_MS,
    ASSISTANT_TITLE: ASSISTANT_TITLE,
    LOOK_PROMPT: LOOK_PROMPT,
    ACTION_TYPES: ACTION_TYPES,
    DEFAULT_FLY_HEIGHT_KM: DEFAULT_FLY_HEIGHT_KM,
    STARTERS: STARTERS,
    lookupSat: lookupSat,
    formatElapsed: formatElapsed,
    buildRequestBody: buildRequestBody,
    buildScene: buildScene,
    summarizeArgs: summarizeArgs,
    describeAction: describeAction,
    extractActions: extractActions,
    disclaimerOf: disclaimerOf,
    responseToEntries: responseToEntries,
    planFlyTo: planFlyTo,
    classifyThrown: classifyThrown,
    describeError: describeError,
    describeHealth: describeHealth,
    describeAnyAction: describeAnyAction,
    describeAssistantStatus: describeAssistantStatus,
    buildViewContext: buildViewContext,
    buildAssistantBody: buildAssistantBody,
    normalizeAssistantResponse: normalizeAssistantResponse,
    tidyReply: tidyReply,
    describeAssistantError: describeAssistantError,
    snapshotCanvas: snapshotCanvas
  };
  global.SDAAgentPanel.applyPageAction = applyPageAction;
  global.SDAAgentPanel.LOOK_REPLY = LOOK_REPLY;
})(typeof window !== 'undefined' ? window : this);
