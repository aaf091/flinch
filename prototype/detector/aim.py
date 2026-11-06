"""Aim features: how the crosshair gets onto a target, for shooters and aim trainers.

They need the game to report when targets appear and are hit (envs/aim.html does,
through Flinch.track; a studio's match telemetry does too, see telemetry/). Every
feature is NaN for sessions without aim events, never 0.

What they capture, per flick target (from appearing to being hit):
  react      delay before the hand starts moving
  land       time until the crosshair is first on the target, and how much it varies
  fitts      people take longer for far, small targets (Fitts's law); many bots don't
  overshoot  people overshoot and come back; most bots land exactly
  submoves   corrective sub-movements; a hand makes one fast move and a few small ones
  peak_at    where in the move the peak speed comes; a hand speeds up then slows down
  settle     time from being on target to clicking; a triggerbot clicks the instant it is
  offset     how far from the center the shot landed
plus the reaction drill (pure reaction time), tracking error from the game, and how
often a raw movement step exactly repeats the previous one (synthetic input).

Positions are page coordinates. Under pointer lock the SDK only reports movement
deltas ("ml"); features.normalize() turns them into positions, anchored on the
crosshair position the game reports with each target.
"""
from __future__ import annotations

import math
from bisect import bisect_left, bisect_right
from statistics import mean, pstdev

NAN = float("nan")

AIM_FEATURES = [
    "aim_react_ms", "aim_react_cv", "aim_land_ms", "aim_land_cv", "aim_fitts_r",
    "aim_overshoot", "aim_overshoot_frac", "aim_submoves", "aim_peak_at", "aim_peak_at_sd",
    "aim_settle_ms", "aim_settle_cv", "aim_offset", "aim_offset_sd", "aim_hit_frac", "aim_step_repeat",
    "gate_rt_mean", "gate_rt_cv", "gate_rt_min", "gate_false_start",
    "track_err", "track_err_sd", "track_on",
]

MOVE_PX = 3.0          # the hand has started moving once the crosshair is this far from where it was
END_EVENTS = ("target_hit", "target_miss", "target_void")


def _cv(xs: list[float]) -> float:
    if len(xs) < 2:
        return NAN
    m = mean(xs)
    return pstdev(xs) / m if m > 0 else 0.0


def _m(xs: list[float]) -> float:
    return mean(xs) if xs else NAN


def _corr(a: list[float], b: list[float]) -> float:
    if len(a) < 5:
        return NAN
    ma, mb = mean(a), mean(b)
    sa, sb = pstdev(a), pstdev(b)
    if sa == 0 or sb == 0:
        return 0.0
    return sum((x - ma) * (y - mb) for x, y in zip(a, b)) / (len(a) * sa * sb)


def _payload(e) -> dict:
    return e[3] if isinstance(e[3], dict) else {}


def targets(ges: list) -> list[dict]:
    """Each target that appeared, with how it ended: {t0, t1, mode, x, y, r, cx, cy, hit, ms, off}."""
    out, open_ = [], {}
    for e in ges:
        name, p = e[2], _payload(e)
        key = (p.get("mode"), p.get("i"))
        if name == "target_spawn" and all(k in p for k in ("x", "y", "r")):
            open_[key] = {"t0": e[0], "t1": None, "mode": p.get("mode"), "x": p["x"], "y": p["y"], "r": p["r"],
                          "cx": p.get("cx"), "cy": p.get("cy"), "hit": False, "ms": None, "off": None}
        elif name in END_EVENTS and key in open_:
            t = open_.pop(key)
            t["t1"] = e[0]
            if name == "target_hit":
                t.update(hit=True, ms=p.get("ms"), off=p.get("off"))
            if name != "target_void":
                out.append(t)
    return out


def _flick(t: dict, moves: list, move_t: list[float]) -> dict | None:
    """Per-target measures from the crosshair path between appearing and being hit."""
    lo, hi = bisect_left(move_t, t["t0"]), bisect_right(move_t, t["t1"])
    if t["cx"] is not None:
        sx, sy = t["cx"], t["cy"]
    elif lo:
        sx, sy = moves[lo - 1][2], moves[lo - 1][3]
    else:
        return None
    pts = [(t["t0"], sx, sy)] + [(m[0], m[2], m[3]) for m in moves[lo:hi]]
    tx, ty, r = t["x"], t["y"], t["r"]
    dist = math.hypot(tx - sx, ty - sy)
    out: dict = {"dist": dist, "r": r}
    out["react"] = next((p[0] - t["t0"] for p in pts if math.hypot(p[1] - sx, p[2] - sy) > MOVE_PX), None)
    land = next((p[0] - t["t0"] for p in pts if math.hypot(p[1] - tx, p[2] - ty) <= r), None)
    if t["hit"] and t["ms"] is not None:
        land = t["ms"] if land is None else min(land, t["ms"])
        out["settle"] = max(0.0, t["ms"] - land)
    out["land"] = land
    if dist > 2 * r:
        ux, uy = (tx - sx) / dist, (ty - sy) / dist
        reach = max((p[1] - sx) * ux + (p[2] - sy) * uy for p in pts)
        out["overshoot"] = max(0.0, (reach - dist) / dist)
        out["overshot"] = reach > dist + 0.3 * r
    speeds = []
    for a, b in zip(pts, pts[1:]):
        dt = b[0] - a[0]
        if dt > 0:
            speeds.append((b[0], math.hypot(b[1] - a[1], b[2] - a[2]) / dt))
    if len(speeds) >= 4:
        v = [s for _, s in speeds]
        sm = [mean(v[max(0, i - 1):i + 2]) for i in range(len(v))]       # light smoothing
        peak = max(sm)
        if peak > 0:
            out["submoves"] = sum(1 for i in range(1, len(sm) - 1)
                                  if sm[i] >= sm[i - 1] and sm[i] > sm[i + 1] and sm[i] > 0.15 * peak) or 1
            i_peak = sm.index(peak)
            start = out["react"] if out["react"] is not None else 0.0
            end = (land if land is not None else speeds[-1][0] - t["t0"])
            if end > start:
                out["peak_at"] = min(1.0, max(0.0, (speeds[i_peak][0] - t["t0"] - start) / (end - start)))
    return out


def aim_features(events: list) -> dict[str, float]:
    """`events` sorted and normalized (features.normalize), so locked and unlocked play look the same."""
    f = {k: NAN for k in AIM_FEATURES}
    ges = [e for e in events if e[1] == "ge" and isinstance(e[2], str)]
    ts = targets(ges)
    if not ts and not any(e[2] == "track_end" for e in ges):
        return f
    moves = [e for e in events if e[1] == "mm"]
    move_t = [m[0] for m in moves]

    flicks = [x for x in (_flick(t, moves, move_t) for t in ts if t["mode"] == "flick") if x]
    react = [x["react"] for x in flicks if x["react"] is not None]
    land = [x["land"] for x in flicks if x.get("land") is not None]
    f["aim_react_ms"], f["aim_react_cv"] = _m(react), _cv(react)
    f["aim_land_ms"], f["aim_land_cv"] = _m(land), _cv(land)
    fitts = [(math.log2(x["dist"] / (2 * x["r"]) + 1), x["land"]) for x in flicks if x.get("land") is not None]
    f["aim_fitts_r"] = _corr([a for a, _ in fitts], [b for _, b in fitts])
    over = [x for x in flicks if "overshoot" in x]
    f["aim_overshoot"] = _m([x["overshoot"] for x in over])
    f["aim_overshoot_frac"] = sum(x["overshot"] for x in over) / len(over) if over else NAN
    f["aim_submoves"] = _m([x["submoves"] for x in flicks if "submoves" in x])
    peaks = [x["peak_at"] for x in flicks if "peak_at" in x]
    f["aim_peak_at"] = _m(peaks)
    f["aim_peak_at_sd"] = pstdev(peaks) if len(peaks) >= 2 else NAN
    settle = [x["settle"] for x in flicks if "settle" in x]
    f["aim_settle_ms"] = _m(settle)
    f["aim_settle_cv"] = _cv(settle)

    hits = [t for t in ts if t["hit"]]
    offs = [float(t["off"]) for t in hits if t["off"] is not None]
    f["aim_offset"] = _m(offs)
    f["aim_offset_sd"] = pstdev(offs) if len(offs) >= 2 else NAN
    shown = [t for t in ts if t["mode"] in ("flick", "gate")]
    f["aim_hit_frac"] = len([t for t in shown if t["hit"]]) / len(shown) if shown else NAN

    steps = [(b[2] - a[2], b[3] - a[3]) for a, b in zip(moves, moves[1:])]
    steps = [s for s in steps if s != (0, 0)]
    if len(steps) >= 20:
        f["aim_step_repeat"] = sum(1 for a, b in zip(steps, steps[1:]) if a == b) / (len(steps) - 1)

    gates = [t for t in ts if t["mode"] == "gate"]
    rts = [float(t["ms"]) for t in gates if t["hit"] and t["ms"] is not None]
    f["gate_rt_mean"], f["gate_rt_cv"] = _m(rts), _cv(rts)
    f["gate_rt_min"] = min(rts) if rts else NAN
    if gates:
        f["gate_false_start"] = sum(1 for e in ges if e[2] == "false_start") / len(gates)

    tracks = [_payload(e) for e in ges if e[2] == "track_end"]
    tracks = [p for p in tracks if all(isinstance(p.get(k), (int, float)) for k in ("err", "err_sd", "on"))]
    if tracks:
        f["track_err"] = mean(p["err"] for p in tracks)
        f["track_err_sd"] = mean(p["err_sd"] for p in tracks)
        f["track_on"] = mean(p["on"] for p in tracks)
    return f
