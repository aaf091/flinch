"""Turn detector features into short reasons a non-engineer can read.

Each model feature has two sentences: one for when the session's value is
unusually high and one for when it's unusually low, compared with typical
human sessions. Templates are filled from the session's own features (any
feature name can appear as a field, with a normal format spec).

Which features to explain comes from:
  - a trained model: occlusion. Each feature in turn is set to the typical
    human value, and the change in score says how much it pushed the score
    up or down. No extra dependency, and it explains the actual model.
  - no model yet: the cold-start rules that fired.
"""
from __future__ import annotations

import math
from string import Formatter

import numpy as np

from detector.features import vector
from detector.score import Scorer, heuristic

MIN_EFFECT = 0.01   # ignore features that move the score by less than this

# feature -> (when high, when low)
TEMPLATES: dict[str, tuple[str, str]] = {
    "moves_per_click": (
        "Moved the pointer a lot between clicks ({moves_per_click:.0f} movements per click)",
        "Barely moved the pointer between clicks ({moves_per_click:.1f} movements per click)",
    ),
    "speed_mean": (
        "Pointer moved faster than people usually do",
        "Pointer moved slower than people usually do",
    ),
    "speed_std": (
        "Pointer speed changed a lot from moment to moment",
        "Pointer kept an unusually steady speed",
    ),
    "speed_max": (
        "Pointer made sudden jumps faster than a hand can move",
        "Pointer never sped up the way a hand does on a quick move",
    ),
    "accel_std": (
        "Pointer sped up and slowed down unevenly, like a hand",
        "Pointer sped up and slowed down with machine-like smoothness",
    ),
    "path_straightness_mean": (
        "Pointer curved on its way to each target, like a hand",
        "Pointer moved in near-perfectly straight lines",
    ),
    "path_straightness_std": (
        "Pointer paths varied a lot from one click to the next",
        "Every pointer path had almost the same shape",
    ),
    "jitter_frac": (
        "Pointer made small wobbles and corrections, like a hand",
        "Pointer made none of the small wobbles a hand makes",
    ),
    "teleport_click_frac": (
        "{teleport_n:.0f} clicks ({teleport_click_frac:.0%}) landed with no pointer movement before them",
        "Almost every click came after a visible pointer movement",
    ),
    "ici_mean": (
        "Waited a long time between clicks ({ici_mean:.0f} ms on average)",
        "Clicked in very quick succession ({ici_mean:.0f} ms apart on average)",
    ),
    "ici_std": (
        "Time between clicks varied a lot",
        "Time between clicks barely varied",
    ),
    "ici_cv": (
        "Clicked with an irregular, human rhythm",
        "Clicked with a metronome-regular rhythm",
    ),
    "gap_long_frac": (
        "Often paused for more than 1.5 seconds between actions",
        "Almost never paused between actions",
    ),
    "gap_cv": (
        "Pauses between actions varied a lot",
        "Pauses between actions were unusually uniform",
    ),
    "idle_frac": (
        "Spent {idle_frac:.0%} of the session idle, in long pauses",
        "Was almost never idle",
    ),
    "rt_mean": (
        "Reacted slowly to new targets ({rt_mean:.0f} ms on average), like a screenshot-then-act loop",
        "Reacted to new targets unusually fast ({rt_mean:.0f} ms on average)",
    ),
    "rt_std": (
        "Reaction times varied a lot",
        "Reaction times were almost identical every time",
    ),
    "rt_min": (
        "Even the fastest reaction to a new target took {rt_min:.0f} ms",
        "Reacted to {rt_fast_n:.0f} new targets in under 100 ms (people rarely go under 150 ms)",
    ),
    "rt_cv": (
        "Reaction times varied the way people's do",
        "Reaction times were machine-consistent",
    ),
    "think_mean": (
        "Took a long time on each question ({think_mean:.0f} ms on average)",
        "Answered each question unusually fast ({think_mean:.0f} ms on average)",
    ),
    "think_cv": (
        "Time per question varied with difficulty, like a person",
        "Spent almost exactly the same time on every question",
    ),
    "dwell_mean": (
        "Held keys down longer than usual",
        "Held keys down for an unusually short time",
    ),
    "dwell_std": (
        "Key press length varied a lot",
        "Every key press lasted almost exactly the same time",
    ),
    "flight_mean": (
        "Typed slowly, with long gaps between keys",
        "Typed faster than people usually do",
    ),
    "flight_cv": (
        "Typing rhythm was uneven, like a person",
        "Typing rhythm was perfectly even",
    ),
    "untrusted_frac": (
        "{untrusted_frac:.0%} of input came from code, not from a real mouse or keyboard",
        "All input came from a real mouse or keyboard",
    ),
    "click_hold_mean": (
        "Held the mouse button down longer than usual",
        "Released the mouse button almost instantly after each click",
    ),
    "click_hold_std": (
        "Click length varied a lot",
        "Every click lasted almost exactly the same time",
    ),
    "honeypot": (
        "Clicked a hidden link that only automation can see",
        "Never touched the hidden link that only automation can see",
    ),
    "decoy_click_frac": (
        "Clicked red decoy targets {decoy_click_frac:.0%} of the time",
        "Avoided the red decoy targets",
    ),
    "challenge_fail": (
        "Failed a simple surprise prompt that people pass in about a second",
        "Passed the surprise prompt",
    ),
    "challenge_ms": (
        "Took {challenge_ms:.0f} ms to answer the surprise prompt",
        "Answered the surprise prompt in {challenge_ms:.0f} ms",
    ),
    "fp_webdriver": (
        "Browser announced that it was being controlled by automation software",
        "Browser did not announce automation",
    ),
    "fp_no_plugins": (
        "Browser reported no plugins at all, which is typical of automation",
        "Browser reported normal plugins",
    ),
    "fp_headless_ua": (
        "Browser identified itself as a headless (windowless) browser",
        "Browser did not identify itself as headless",
    ),
    "anomaly": (
        "Behaved unlike any of the human sessions we've seen",
        "Behaved like the human sessions we've seen",
    ),
    "fp_outer_zero": (
        "Browser window had zero size, which only happens without a screen",
        "Browser window had a normal size",
    ),
    # aim (detector/aim.py)
    "aim_react_ms": (
        "Waited {aim_react_ms:.0f} ms on average before starting to move toward a new target",
        "Started moving toward new targets after only {aim_react_ms:.0f} ms on average",
    ),
    "aim_react_cv": (
        "Time before starting to move varied the way people's does",
        "Started moving toward every target after almost the same delay",
    ),
    "aim_land_ms": (
        "Took {aim_land_ms:.0f} ms on average to get the crosshair onto a target",
        "Got the crosshair onto targets in {aim_land_ms:.0f} ms on average, faster than people usually do",
    ),
    "aim_land_cv": (
        "Time to get onto a target varied from shot to shot, like a person",
        "Took almost exactly the same time to get onto every target",
    ),
    "aim_fitts_r": (
        "Took longer for far and small targets, as people do",
        "Took the same time for near and far, big and small targets, which people don't",
    ),
    "aim_overshoot": (
        "Often went past the target and came back, like a hand",
        "Stopped exactly on the target instead of overshooting and correcting",
    ),
    "aim_overshoot_frac": (
        "Overshot and corrected on {aim_overshoot_frac:.0%} of flicks, like a hand",
        "Almost never overshot a target ({aim_overshoot_frac:.0%} of flicks)",
    ),
    "aim_submoves": (
        "Made several small corrections on the way to each target",
        "Reached each target in one clean movement, with no small corrections",
    ),
    "aim_peak_at": (
        "Moved slowly at first and fastest near the target, unlike a hand",
        "Moved fastest right at the start, then coasted onto the target",
    ),
    "aim_peak_at_sd": (
        "Speed profile varied from one flick to the next, like a hand",
        "Every flick had the same speed profile",
    ),
    "aim_settle_ms": (
        "Waited {aim_settle_ms:.0f} ms on average after reaching a target before shooting",
        "Fired {aim_settle_ms:.0f} ms on average after reaching a target, as a triggerbot does",
    ),
    "aim_settle_cv": (
        "Time between reaching a target and shooting varied, like a person",
        "Fired after almost the same delay on every target",
    ),
    "aim_offset": (
        "Shots landed away from the target's center, like a person",
        "Shots landed close to the exact center of the target every time",
    ),
    "aim_offset_sd": (
        "Where shots landed on the target varied a lot",
        "Shots landed in almost the same spot on every target",
    ),
    "aim_hit_frac": (
        "Hit {aim_hit_frac:.0%} of targets",
        "Hit only {aim_hit_frac:.0%} of targets",
    ),
    "aim_step_repeat": (
        "{aim_step_repeat:.0%} of mouse movement steps exactly repeated the step before, as synthetic input does",
        "Mouse movement steps varied the way a real mouse's do",
    ),
    "gate_rt_mean": (
        "Reacted slowly in the reaction drill ({gate_rt_mean:.0f} ms on average)",
        "Reacted in {gate_rt_mean:.0f} ms on average in the reaction drill, faster than people usually do",
    ),
    "gate_rt_cv": (
        "Reaction drill times varied the way people's do",
        "Reaction drill times were machine-consistent",
    ),
    "gate_rt_min": (
        "Even the fastest reaction in the reaction drill took {gate_rt_min:.0f} ms",
        "Reacted in {gate_rt_min:.0f} ms in the reaction drill (people rarely go under 150 ms)",
    ),
    "gate_false_start": (
        "Clicked before the target appeared in the reaction drill, as people sometimes do",
        "Never clicked early in the reaction drill",
    ),
    "track_err": (
        "Crosshair stayed far from the moving target",
        "Kept the crosshair closer to the moving target than people usually do",
    ),
    "track_err_sd": (
        "Distance from the moving target wobbled, like a hand",
        "Followed the moving target with machine-like steadiness",
    ),
    "track_on": (
        "Stayed on the moving target {track_on:.0%} of the time",
        "Stayed on the moving target only {track_on:.0%} of the time",
    ),
}


def sentence(feature: str, side: str, f: dict) -> str | None:
    """Fill the template for `feature` ('high' or 'low'), or None if it can't be filled honestly."""
    if feature not in TEMPLATES or math.isnan(f.get(feature, math.nan)):
        return None
    template = TEMPLATES[feature][0 if side == "high" else 1]
    fields = [name for _, name, _, _ in Formatter().parse(template) if name]
    if any(math.isnan(f.get(n, math.nan)) for n in fields):
        return None
    return template.format_map(f)


def contributions(f: dict, scorer: Scorer) -> list[tuple[str, float, str]]:
    """(feature, effect on score, 'high'/'low') by occlusion against the human baseline.
    A positive effect means the feature pushed the session toward automated."""
    names, base = scorer.names, scorer.baseline
    f = scorer.prepare(f)
    x = np.array(vector(f, names))
    idx = [i for i, n in enumerate(names) if n in base and not math.isnan(x[i]) and x[i] != base[n]]
    X = np.tile(x, (len(idx) + 1, 1))
    for row, i in enumerate(idx, start=1):
        X[row, i] = base[names[i]]
    proba = scorer.model.predict_proba(X)
    risk = 1.0 - proba[:, list(scorer.classes).index("human")]
    return [(names[i], float(risk[0] - risk[row]), "high" if x[i] > base[names[i]] else "low")
            for row, i in enumerate(idx, start=1)]


def explain(f: dict, flagged: bool, scorer: Scorer, limit: int = 3) -> list[str]:
    """Up to `limit` short reasons for why a session was (or wasn't) flagged."""
    if scorer.model is not None and scorer.baseline:
        effects = contributions(f, scorer)
        sign = 1.0 if flagged else -1.0
        ranked = sorted((e for e in effects if sign * e[1] >= MIN_EFFECT), key=lambda e: -sign * e[1])
        picks = [(feat, side) for feat, _, side in ranked]
    else:
        wanted = {"script", "agent"} if flagged else {"human"}
        picks = [(feat, side) for cls, _, feat, side in heuristic(f)[1] if cls in wanted and feat]
    out: list[str] = []
    for feat, side in picks:
        s = sentence(feat, side, f)
        if s and s not in out:
            out.append(s)
        if len(out) == limit:
            break
    return out
