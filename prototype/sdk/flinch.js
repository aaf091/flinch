/*
 * Flinch capture SDK (prototype).
 *
 * Records raw interaction events in a compact array format and ships them to
 * the ingest API in batches. Environment-agnostic: the same SDK runs in the
 * game, the quiz, or any page a customer embeds it in.
 *
 * Event format: [t_ms, type, a, b, trusted]
 *   mm  mouse move        a=x, b=y
 *   md  mouse down        a=x, b=y
 *   mu  mouse up          a=x, b=y
 *   kd  key down          a=key class (L letter, D digit, S space, E enter, B backspace, O other)
 *   ku  key up            a=key class
 *   sc  scroll            a=scrollY
 *   fo  focus / bl blur / vh visibility hidden / vv visibility visible
 *   ge  app event         a=name, b=payload (object)   <- Flinch.track()
 *
 * Privacy posture: no key values are recorded (only a coarse class), no
 * identity template is built, and the server classifies sessions, not people.
 */
(function () {
  const S = {
    sid: null,
    token: null, // per-session write token: only this page can add events to its session
    buf: [],
    t0: performance.now(),
    endpoint: "",
    lastMove: 0,
    ready: null,
    onScore: [],
  };

  const now = () => Math.round((performance.now() - S.t0) * 10) / 10;
  const push = (e) => S.buf.push(e);

  function keyClass(k) {
    if (!k) return "O";
    if (k.length === 1 && /[a-z]/i.test(k)) return "L";
    if (k.length === 1 && /[0-9]/.test(k)) return "D";
    if (k === " ") return "S";
    if (k === "Enter") return "E";
    if (k === "Backspace") return "B";
    return "O";
  }

  function fingerprint() {
    const n = navigator;
    return {
      webdriver: n.webdriver === true,
      ua: n.userAgent,
      languages: (n.languages || []).length,
      plugins: (n.plugins || []).length,
      hwc: n.hardwareConcurrency || 0,
      screen: [screen.width, screen.height],
      inner: [innerWidth, innerHeight],
      outer: [outerWidth, outerHeight],
      tz: Intl.DateTimeFormat().resolvedOptions().timeZone,
      chrome_obj: typeof window.chrome !== "undefined",
      touch: n.maxTouchPoints || 0,
    };
  }

  function listen() {
    addEventListener("mousemove", (e) => {
      const t = now();
      if (t - S.lastMove < 8) return; // ~120 Hz cap
      S.lastMove = t;
      push([t, "mm", e.clientX, e.clientY, e.isTrusted ? 1 : 0]);
    }, { passive: true, capture: true });
    addEventListener("mousedown", (e) => push([now(), "md", e.clientX, e.clientY, e.isTrusted ? 1 : 0]), true);
    addEventListener("mouseup", (e) => push([now(), "mu", e.clientX, e.clientY, e.isTrusted ? 1 : 0]), true);
    addEventListener("keydown", (e) => push([now(), "kd", keyClass(e.key), 0, e.isTrusted ? 1 : 0]), true);
    addEventListener("keyup", (e) => push([now(), "ku", keyClass(e.key), 0, e.isTrusted ? 1 : 0]), true);
    addEventListener("scroll", () => push([now(), "sc", Math.round(scrollY), 0, 1]), { passive: true });
    addEventListener("focus", () => push([now(), "fo", 0, 0, 1]));
    addEventListener("blur", () => push([now(), "bl", 0, 0, 1]));
    document.addEventListener("visibilitychange", () =>
      push([now(), document.hidden ? "vh" : "vv", 0, 0, 1]));
  }

  async function flush(final) {
    if (!S.sid || S.buf.length === 0) return;
    const events = S.buf.splice(0, 2000); // the server caps batch size; the rest goes next tick
    const body = JSON.stringify({ sid: S.sid, token: S.token, events });
    if (final && navigator.sendBeacon) {
      navigator.sendBeacon(S.endpoint + "/api/events", new Blob([body], { type: "application/json" }));
      return;
    }
    try {
      await fetch(S.endpoint + "/api/events", {
        method: "POST", headers: { "Content-Type": "application/json" }, body,
      });
    } catch (_) {
      S.buf.unshift(...events); // retry next tick
    }
  }

  async function pollScore() {
    if (!S.sid || S.onScore.length === 0) return;
    try {
      const r = await fetch(S.endpoint + "/api/sessions/" + S.sid + "/score");
      const s = await r.json();
      S.onScore.forEach((fn) => fn(s));
    } catch (_) {}
  }

  window.Flinch = {
    /** init({env, label, endpoint}) -> Promise<sid> */
    init(opts) {
      S.endpoint = opts.endpoint || "";
      listen();
      S.ready = fetch(S.endpoint + "/api/session", {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ env: opts.env, label: opts.label || null, fp: fingerprint() }),
      })
        .then((r) => r.json())
        .then((j) => {
          S.sid = j.sid;
          S.token = j.token;
          setInterval(() => flush(false), 1000);
          setInterval(pollScore, 1500);
          addEventListener("pagehide", () => flush(true));
          return S.sid;
        });
      return S.ready;
    },
    /** Record an app-level event (target spawned, question shown, challenge...). */
    track(name, payload) {
      push([now(), "ge", name, payload || {}, 1]);
    },
    /** Subscribe to live risk scores. */
    onScore(fn) { S.onScore.push(fn); },
    flush: () => flush(false),
    get sid() { return S.sid; },
  };
})();
