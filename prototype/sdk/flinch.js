/*
 * Flinch SDK v0 (shadow mode). One drop-in file, no dependencies.
 *
 *   <script src="https://cdn.flinchhq.dev/v0/flinch.js" data-key="pk_..." async></script>
 *
 * Optional attributes:
 *   data-consent="required"   record nothing until the page calls Flinch.consent()
 *   data-env="lobby"          a short name for the page or game mode
 *   data-endpoint="https://…" where to send events (default https://api.flinchhq.dev)
 *
 * What it records: pointer and touch movement and taps, key timing as a coarse
 * class (letter, digit, space, enter, backspace, other) and never which key,
 * scroll, focus and visibility changes, viewport size, and four automation
 * flags. Nothing at all from password fields. No cookies, no storage, no
 * identifier that outlives the page: one random session id per page load.
 *
 * Shadow mode: nothing is shown to players and nothing is blocked or challenged.
 * Do Not Track and Global Privacy Control turn it off completely.
 * It never throws into the host page and does almost no work per event; events
 * are sent in batches every 2 seconds and when the page is hidden.
 *
 * Event format: [t_ms, type, a, b, trusted]
 *   mm/md/mu  mouse (or pen) move/down/up   a=x, b=y
 *   ml        mouse move under pointer lock  a=dx, b=dy (summed since the last ml; games
 *             that lock the pointer, like shooters, only report movement, not position)
 *   tm/td/tu  touch move/down/up            a=x, b=y
 *   kd/ku     key down/up                   a=key class
 *   sc        scroll                        a=scrollY
 *   vp        viewport size                 a=width, b=height
 *   fo/bl/vh/vv  focus, blur, page hidden, page visible
 *   ge        app event                     a=name, b=payload   (optional Flinch.track)
 */
(function () {
  "use strict";
  var VERSION = "0.1.0";
  var SEND_MS = 2000, MAX_BATCH = 1000, MAX_BUFFER = 20000, MAX_EVENTS = 200000, MOVE_MS = 16;
  var DEFAULT_ENDPOINT = "https://api.flinchhq.dev";

  function safe(fn) {
    return function () {
      try { return fn.apply(this, arguments); } catch (_) { /* never break the host page */ }
    };
  }

  var S = {
    key: "", env: "web", label: null, endpoint: DEFAULT_ENDPOINT,
    sid: null, buf: [], sent: 0, on: false, started: false, stopped: false,
    waitConsent: false, t0: 0, lastMove: 0, timer: null, listeners: [], dx: 0, dy: 0,
  };

  var now = function () { return Math.round((performance.now() - S.t0) * 10) / 10; };

  function push(e) {
    if (!S.on) return;
    if (S.buf.length >= MAX_BUFFER) S.buf.shift();
    S.buf.push(e);
  }

  function optedOut() {
    var n = navigator, w = window;
    return n.doNotTrack === "1" || n.doNotTrack === "yes" || w.doNotTrack === "1" || n.msDoNotTrack === "1" ||
      n.globalPrivacyControl === true;
  }

  function newSid() {
    var b = new Uint8Array(16);
    (window.crypto || window.msCrypto).getRandomValues(b);
    var s = "";
    for (var i = 0; i < b.length; i++) s += String.fromCharCode(b[i]);
    return btoa(s).replace(/\+/g, "-").replace(/\//g, "_").replace(/=+$/, "");
  }

  function keyClass(k) {
    if (!k) return "O";
    if (k.length === 1 && /[a-z]/i.test(k)) return "L";
    if (k.length === 1 && /[0-9]/.test(k)) return "D";
    if (k === " ") return "S";
    if (k === "Enter") return "E";
    if (k === "Backspace") return "B";
    return "O";
  }

  function isSecret(t) {
    return t && t.tagName === "INPUT" && (t.type === "password" || t.autocomplete === "one-time-code" ||
      t.autocomplete === "cc-number" || t.autocomplete === "cc-csc");
  }

  // Automation flags only: no user agent string, screen size, time zone or other identifying detail.
  function fingerprint() {
    var n = navigator;
    return {
      webdriver: n.webdriver === true,
      plugins: Math.min((n.plugins || []).length, 1),
      headless_ua: /headless/i.test(n.userAgent || ""),
      outer_zero: window.outerWidth === 0 || window.outerHeight === 0,
    };
  }

  function on(target, type, fn, opts) {
    var h = safe(fn);
    target.addEventListener(type, h, opts);
    S.listeners.push([target, type, h, opts]);
  }

  function pointerKind(e) { return e.pointerType === "touch" ? "t" : "m"; }

  function listen() {
    var cap = { capture: true, passive: true };
    on(window, "pointermove", function (e) {
      var t = now(), locked = !!document.pointerLockElement;
      if (locked) { S.dx += e.movementX || 0; S.dy += e.movementY || 0; }
      if (t - S.lastMove < MOVE_MS) return;     // about 60 per second is plenty
      S.lastMove = t;
      if (locked) {
        push([t, "ml", Math.round(S.dx), Math.round(S.dy), e.isTrusted ? 1 : 0]);
        S.dx = S.dy = 0;
        return;
      }
      push([t, pointerKind(e) + "m", Math.round(e.clientX), Math.round(e.clientY), e.isTrusted ? 1 : 0]);
    }, cap);
    on(window, "pointerdown", function (e) {
      push([now(), pointerKind(e) + "d", Math.round(e.clientX), Math.round(e.clientY), e.isTrusted ? 1 : 0]);
    }, cap);
    on(window, "pointerup", function (e) {
      push([now(), pointerKind(e) + "u", Math.round(e.clientX), Math.round(e.clientY), e.isTrusted ? 1 : 0]);
    }, cap);
    on(window, "keydown", function (e) {
      if (!isSecret(e.target)) push([now(), "kd", keyClass(e.key), 0, e.isTrusted ? 1 : 0]);
    }, cap);
    on(window, "keyup", function (e) {
      if (!isSecret(e.target)) push([now(), "ku", keyClass(e.key), 0, e.isTrusted ? 1 : 0]);
    }, cap);
    on(window, "scroll", function () { push([now(), "sc", Math.round(window.scrollY), 0, 1]); }, { passive: true });
    on(window, "resize", function () { push([now(), "vp", window.innerWidth, window.innerHeight, 1]); },
      { passive: true });
    on(window, "focus", function () { push([now(), "fo", 0, 0, 1]); });
    on(window, "blur", function () { push([now(), "bl", 0, 0, 1]); });
    on(document, "visibilitychange", function () {
      push([now(), document.hidden ? "vh" : "vv", 0, 0, 1]);
      if (document.hidden) flush(true);
    });
    on(window, "pagehide", function () { flush(true); });
  }

  function send(events, final) {
    var body = JSON.stringify({
      key: S.key, sid: S.sid, env: S.env, label: S.label, v: VERSION,
      fp: S.sent === 0 ? fingerprint() : undefined, events: events,
    });
    S.sent += events.length;
    var url = S.endpoint + "/v0/ingest";
    // text/plain keeps this a "simple" request: no CORS preflight, no custom headers.
    var blob = new Blob([body], { type: "text/plain" });
    if (navigator.sendBeacon && navigator.sendBeacon(url, blob)) return;
    if (window.fetch) {
      fetch(url, { method: "POST", body: body, mode: "no-cors", keepalive: !!final, credentials: "omit",
                   headers: { "Content-Type": "text/plain" } })["catch"](function () {});
    }
  }

  var flush = safe(function (final) {
    if (!S.on || !S.buf.length) return;
    // A few batches per flush at most; anything left goes next time.
    for (var i = 0; i < 4 && S.buf.length; i++) send(S.buf.splice(0, MAX_BATCH), final);
    if (S.sent >= MAX_EVENTS) stop();
  });

  var start = safe(function () {
    if (S.started || S.stopped || !S.key || optedOut()) return;
    S.started = S.on = true;
    S.sid = newSid();
    S.t0 = performance.now();
    listen();
    push([now(), "vp", window.innerWidth, window.innerHeight, 1]);
    S.timer = setInterval(function () { flush(false); }, SEND_MS);
  });

  function stop() {
    S.on = false;
    S.stopped = true;
    S.buf = [];
    if (S.timer) clearInterval(S.timer);
    for (var i = 0; i < S.listeners.length; i++) {
      var l = S.listeners[i];
      try { l[0].removeEventListener(l[1], l[2], l[3]); } catch (_) {}
    }
    S.listeners = [];
  }

  var configure = safe(function (o) {
    o = o || {};
    if (o.key) S.key = String(o.key);
    if (o.env) S.env = String(o.env).slice(0, 32);
    if (o.label) S.label = String(o.label);
    if (o.endpoint != null) S.endpoint = String(o.endpoint).replace(/\/+$/, "");
    if (o.consent === "required") S.waitConsent = true;
  });

  window.Flinch = {
    version: VERSION,
    /** For pages that start the SDK from code: init({key, env, label, endpoint, consent}). */
    init: safe(function (o) { configure(o); if (!S.waitConsent) start(); }),
    /** With data-consent="required": start recording after the player agrees. */
    consent: safe(function () { S.waitConsent = false; start(); }),
    /** Stop recording and sending for the rest of this page load. */
    stop: safe(stop),
    /** Optional: report an app event (a target appearing, a question shown). */
    track: safe(function (name, payload) {
      push([now(), "ge", String(name).slice(0, 40), payload && typeof payload === "object" ? payload : {}, 1]);
    }),
    flush: function () { flush(false); },
    get sid() { return S.sid; },
  };

  safe(function () {
    var tag = document.currentScript;
    if (!tag || !tag.getAttribute("data-key")) return;
    configure({
      key: tag.getAttribute("data-key"), env: tag.getAttribute("data-env"),
      endpoint: tag.getAttribute("data-endpoint"), consent: tag.getAttribute("data-consent"),
    });
    if (!S.waitConsent) start();
  })();
})();
