"""Session feature extraction.

Turns a session's raw event stream into a fixed-length feature vector.
Features are environment-agnostic (they work for the game, the quiz, or any
page running the SDK), so the same model can score any integration.

Feature groups
  motion      : how the pointer moves (speed, straightness, jitter)
  timing      : rhythm between actions (regularity, pauses, think-time)
  reaction    : time from an on-screen stimulus to the response
  keyboard    : key dwell / flight times (no key values are ever recorded)
  integrity   : untrusted events, clicks with no approach movement
  probes      : honeypots and active-challenge results
  fingerprint : automation flags from the browser environment
  aim         : flick, reaction and tracking measures for shooters (detector/aim.py)

Features that don't apply to a session (no stimuli in a quiz, no typing in the
game) are NaN, not 0, so "absent" is never confused with "zero milliseconds".
The gradient-boosting model handles NaN natively.
"""
from __future__ import annotations

import math
from bisect import bisect_left, bisect_right
from statistics import mean, pstdev

from .aim import AIM_FEATURES, aim_features

NAN = float("nan")

# Fingerprint features are easy wins today but are trivially spoofed by a
# careful attacker. Train with --behavior-only to see what survives without them.
FINGERPRINT_FEATURES = ["fp_webdriver", "fp_no_plugins", "fp_headless_ua", "fp_outer_zero"]

# Raw counts and length describe how long the task was (how many rounds were
# played), not who did it. They stay in the vector because the cold-start rules
# gate on them, but training never uses them: see detector.train.TRAIN_EXCLUDE.
VOLUME_FEATURES = ["duration_s", "n_moves", "n_clicks", "n_keys"]

# Counts that only make audit reasons concrete ("Reacted to 14 new targets in
# under 100 ms"). Like volume, they grow with session length, so they are never
# training features either.
COUNT_FEATURES = ["rt_fast_n", "teleport_n"]
FAST_RT_MS = 100

FEATURES = [
    # volume
    *VOLUME_FEATURES, "moves_per_click",
    # motion
    "speed_mean", "speed_std", "speed_max", "accel_std", "path_straightness_mean",
    "path_straightness_std", "jitter_frac", "teleport_click_frac",
    # timing
    "ici_mean", "ici_std", "ici_cv", "gap_long_frac", "gap_cv", "idle_frac",
    # reaction
    "rt_mean", "rt_std", "rt_min", "rt_cv", "think_mean", "think_cv",
    # keyboard
    "dwell_mean", "dwell_std", "flight_mean", "flight_cv",
    # integrity
    "untrusted_frac", "click_hold_mean", "click_hold_std",
    # probes
    "honeypot", "decoy_click_frac", "challenge_fail", "challenge_ms",
    # fingerprint
    *FINGERPRINT_FEATURES,
    # aim (NaN unless the game reports targets)
    *AIM_FEATURES,
    # counts for reason text only
    *COUNT_FEATURES,
]

APPROACH_MS = 1500  # pointer movement this close before a click counts as "approach"
MICRO_PX, MICRO_MS = 40, 60  # a step this short and quick can be a hand's micro-correction


def fingerprint_flags(fp: dict | None) -> dict[str, float]:
    """The only browser-environment facts Flinch keeps: four automation flags.

    Accepts the SDK payload or an already-reduced dict, so the server can store
    just these flags (no user agent, screen size or time zone) and score later.
    """
    fp = fp if isinstance(fp, dict) else {}
    if all(k in fp for k in FINGERPRINT_FEATURES):
        return {k: float(bool(fp[k])) for k in FINGERPRINT_FEATURES}
    outer = fp.get("outer")
    outer_zero = isinstance(outer, list) and len(outer) == 2 and 0 in outer
    return {
        "fp_webdriver": float(fp.get("webdriver") is True),
        "fp_no_plugins": float(fp.get("plugins", 1) == 0),
        "fp_headless_ua": float(fp.get("headless_ua") is True or "headless" in str(fp.get("ua") or "").lower()),
        "fp_outer_zero": float(fp.get("outer_zero") is True or outer_zero),
    }


def _cv(xs):
    if len(xs) < 2:
        return NAN if not xs else 0.0
    m = mean(xs)
    return pstdev(xs) / m if m > 0 else 0.0


def _stats(xs, fn):
    return fn(xs) if xs else NAN


BOX = ("left", "top", "w", "h")


def normalize(events: list) -> list:
    """Sorted events, with pointer-lock movement ("ml": dx, dy) turned into positions ("mm").

    Under pointer lock the browser reports only movement, and clicks carry a frozen
    cursor position. Positions are rebuilt by adding up the movement, re-anchored on
    the crosshair position the game reports with each target and kept inside the
    arena, so a locked session gives the same features as an unlocked one.
    """
    out, x, y, locked, box = [], None, None, False, None
    for e in sorted(events, key=lambda e: e[0]):
        kind = e[1]
        if kind == "ge" and isinstance(e[3], dict):
            p = e[3]
            if e[2] in ("game_start", "arena") and all(isinstance(p.get(k), (int, float)) for k in BOX):
                box = (p["left"], p["top"], p["left"] + p["w"], p["top"] + p["h"])
            elif e[2] in ("target_spawn", "track_start") and locked and isinstance(p.get("cx"), (int, float)):
                x, y = p["cx"], p["cy"]
            elif e[2] == "lock" and not p.get("on"):
                locked = False
            out.append(e)
        elif kind == "ml":
            if x is None:
                x, y = ((box[0] + box[2]) / 2, (box[1] + box[3]) / 2) if box else (0.0, 0.0)
            x, y = x + e[2], y + e[3]
            if box:
                x, y = min(max(x, box[0]), box[2]), min(max(y, box[1]), box[3])
            locked = True
            out.append([e[0], "mm", x, y, e[4]])
        elif kind == "mm":
            locked, x, y = False, e[2], e[3]
            out.append(e)
        elif kind in ("md", "mu") and locked:
            out.append([e[0], kind, x, y, e[4]])
        else:
            out.append(e)
    return out


def extract(events: list, fp: dict | None) -> dict:
    """Every loop below is linear in the number of events (plus one sort).
    Approach windows don't overlap, and lookups use bisect on sorted times."""
    events = normalize(events)
    f = {k: 0.0 for k in FEATURES}
    f.update({k: NAN for k in AIM_FEATURES})
    f.update(fingerprint_flags(fp))
    if not events:
        return f

    t_first, t_last = events[0][0], events[-1][0]
    f["duration_s"] = (t_last - t_first) / 1000.0

    moves = [e for e in events if e[1] == "mm"]
    downs = [e for e in events if e[1] == "md"]
    ups = [e for e in events if e[1] == "mu"]
    kds = [e for e in events if e[1] == "kd"]
    kus = [e for e in events if e[1] == "ku"]
    ges = [e for e in events if e[1] == "ge" and isinstance(e[2], str)]
    inputs = [e for e in events if e[1] in ("mm", "md", "mu", "kd", "ku", "sc")]
    move_t = [m[0] for m in moves]
    down_t = [d[0] for d in downs]
    up_t = [u[0] for u in ups]

    f["n_moves"], f["n_clicks"], f["n_keys"] = len(moves), len(downs), len(kds)
    f["moves_per_click"] = len(moves) / max(1, len(downs))

    # ---- motion -----------------------------------------------------------
    speeds, accels, jitter, prev_v, prev_dir = [], [], 0, None, None
    for a, b in zip(moves, moves[1:]):
        dt = max(b[0] - a[0], 1.0)
        dx, dy = b[2] - a[2], b[3] - a[3]
        dist = math.hypot(dx, dy)
        v = dist / dt  # px per ms
        speeds.append(v)
        if prev_v is not None:
            accels.append((v - prev_v) / dt)
        prev_v = v
        # Micro-corrections are small, quick wobbles of a hand. Long jumps
        # (teleports) change direction too, but they aren't jitter.
        if 0 < dist <= MICRO_PX and dt <= MICRO_MS:
            d = math.atan2(dy, dx)
            if prev_dir is not None:
                turn = abs((d - prev_dir + math.pi) % (2 * math.pi) - math.pi)
                if 0.05 < turn < 1.2:
                    jitter += 1
            prev_dir = d
        elif dist > 0:
            prev_dir = None
    f["speed_mean"] = _stats(speeds, mean)
    f["speed_std"] = _stats(speeds, pstdev)
    f["speed_max"] = max(speeds) if speeds else NAN
    f["accel_std"] = _stats(accels, pstdev)
    f["jitter_frac"] = jitter / max(1, len(speeds))

    # straightness of the approach path before each click: path length / chord
    # Only movement since the previous click counts, so one click's movement
    # can't make the next, teleported click look like it had an approach.
    straight, teleports = [], 0
    for j, d in enumerate(downs):
        start = d[0] - APPROACH_MS
        if j > 0:
            start = max(start, downs[j - 1][0] + 1)
        lo, hi = bisect_left(move_t, start), bisect_right(move_t, d[0])
        approach = moves[lo:hi]
        if len(approach) < 2:
            teleports += 1
            continue
        pts = [(m[2], m[3]) for m in approach] + [(d[2], d[3])]
        path = sum(math.hypot(q[0] - p[0], q[1] - p[1]) for p, q in zip(pts, pts[1:]))
        chord = math.hypot(pts[-1][0] - pts[0][0], pts[-1][1] - pts[0][1])
        if chord > 20:
            straight.append(path / chord)
    f["path_straightness_mean"] = _stats(straight, mean)
    f["path_straightness_std"] = _stats(straight, pstdev)
    f["teleport_click_frac"] = teleports / len(downs) if downs else NAN
    f["teleport_n"] = float(teleports)

    # ---- timing -----------------------------------------------------------
    ici = [b - a for a, b in zip(down_t, down_t[1:])]
    f["ici_mean"], f["ici_std"], f["ici_cv"] = _stats(ici, mean), _stats(ici, pstdev), _cv(ici)
    gaps = [b[0] - a[0] for a, b in zip(inputs, inputs[1:])]
    f["gap_long_frac"] = sum(g > 1500 for g in gaps) / max(1, len(gaps))
    f["gap_cv"] = _cv(gaps)
    f["idle_frac"] = sum(g for g in gaps if g > 1500) / max(1.0, t_last - t_first)

    # ---- reaction: fast stimulus (target appears) -> first click after it ----
    stimuli = [e[0] for e in ges if e[2] == "target_spawn"]
    rts = []
    for s in stimuli:
        i = bisect_right(down_t, s)
        if i < len(down_t) and down_t[i] - s < 30000:
            rts.append(down_t[i] - s)
    f["rt_mean"], f["rt_std"] = _stats(rts, mean), _stats(rts, pstdev)
    f["rt_min"] = min(rts) if rts else NAN
    f["rt_cv"] = _cv(rts)
    f["rt_fast_n"] = float(sum(r < FAST_RT_MS for r in rts))
    # think time: slow, deliberate tasks (question shown -> answer submitted)
    think = [e[3].get("ms", 0) for e in ges if e[2] == "answer_submitted" and isinstance(e[3], dict)]
    f["think_mean"], f["think_cv"] = _stats(think, mean), _cv(think)

    # ---- keyboard ---------------------------------------------------------
    # Pair each key-down with the next unused key-up of the same class.
    ups_by_class: dict[str, list[float]] = {}
    for u in kus:
        ups_by_class.setdefault(u[2], []).append(u[0])
    pos = {c: 0 for c in ups_by_class}
    dwell = []
    for k in kds:
        ts = ups_by_class.get(k[2])
        if not ts:
            continue
        i = pos[k[2]]
        while i < len(ts) and ts[i] < k[0]:
            i += 1
        if i < len(ts):
            dwell.append(ts[i] - k[0])
            i += 1
        pos[k[2]] = i
    flight = [b[0] - a[0] for a, b in zip(kds, kds[1:])]
    f["dwell_mean"], f["dwell_std"] = _stats(dwell, mean), _stats(dwell, pstdev)
    f["flight_mean"], f["flight_cv"] = _stats(flight, mean), _cv(flight)

    # ---- integrity --------------------------------------------------------
    f["untrusted_frac"] = sum(1 for e in inputs if not e[4]) / max(1, len(inputs))
    holds = []
    for d in downs:
        i = bisect_left(up_t, d[0])
        if i < len(up_t):
            holds.append(up_t[i] - d[0])
    f["click_hold_mean"], f["click_hold_std"] = _stats(holds, mean), _stats(holds, pstdev)

    # ---- probes -----------------------------------------------------------
    names = [e[2] for e in ges]
    f["honeypot"] = float(any(n in ("honeypot_click", "honeypot_fill") for n in names))
    spawns = names.count("target_spawn")
    f["decoy_click_frac"] = names.count("decoy_click") / spawns if spawns else NAN
    f["challenge_fail"] = float("challenge_fail" in names)
    ch = [e for e in ges if e[2] in ("challenge_pass", "challenge_fail")]
    f["challenge_ms"] = float(ch[-1][3].get("ms", 0)) if ch and isinstance(ch[-1][3], dict) else NAN

    f.update(aim_features(events))
    return f


def completed(events: list) -> bool:
    """True when the session reached the end of its task (game or quiz)."""
    return any(e[1] == "ge" and e[2] in ("game_end", "quiz_end") for e in events)


def vector(feats: dict, names: list[str]) -> list[float]:
    return [float(feats.get(n, NAN)) for n in names]
