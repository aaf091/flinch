"""Risk scoring: model if one is trained, transparent heuristics otherwise.

Output (same shape either way):
  {"p": {"human": .., "script": .., "agent": ..},
   "verdict": "human" | "script" | "agent",
   "action": "allow" | "challenge" | "restrict" | "review",
   "source": "model" | "heuristics",
   "reasons": [short strings]}

Reasons always come from the heuristic rules (the model has no per-session
explanation yet). When the model decides, only reasons that point the same
way as its verdict are shown, so the two never contradict each other.
"""
from __future__ import annotations

import math
from pathlib import Path

from .features import extract, vector

CLASSES = ["human", "script", "agent"]
MODEL_PATH = Path(__file__).resolve().parent.parent / "data" / "model.joblib"


def _softmax(d: dict) -> dict:
    m = max(d.values())
    ex = {k: math.exp(v - m) for k, v in d.items()}
    s = sum(ex.values())
    return {k: v / s for k, v in ex.items()}


def heuristic(f: dict) -> tuple[dict, list[tuple[str, str]]]:
    """Cold-start rules. Used before any model exists, and as a sanity check.

    Comparisons against NaN (feature not applicable) are always False, so a
    rule simply doesn't fire when its feature is missing.
    """
    s = {"human": 0.0, "script": 0.0, "agent": 0.0}
    why: list[tuple[str, str]] = []

    def hit(cls, w, reason):
        s[cls] += w
        why.append((cls, reason))

    if f["fp_webdriver"]:
        hit("script", 1.0, "automation flag (navigator.webdriver)"); s["agent"] += 0.8
    if f["honeypot"]:
        hit("script", 1.5, "touched a honeypot"); s["agent"] += 1.0
    if f["untrusted_frac"] > 0.1:
        hit("script", 2.0, "synthetic (untrusted) input events")
    if f["n_clicks"] >= 3 and f["teleport_click_frac"] > 0.5:
        hit("script", 1.5, "clicks with no approach movement")
    if f["n_clicks"] >= 5 and f["ici_cv"] < 0.12:
        hit("script", 1.2, "metronome-regular click timing")
    if 0 < f["rt_min"] < 130:
        hit("script", 1.2, "superhuman reaction time")

    if f["rt_mean"] > 2500:
        hit("agent", 1.5, "slow, think-then-act reactions")
    if f["idle_frac"] > 0.45 and f["rt_mean"] > 1500:
        hit("agent", 1.0, "long uniform pauses between actions")
    if f["challenge_fail"]:
        hit("agent", 1.6, "failed the live challenge"); s["script"] += 1.2
    if f["think_mean"] > 0 and f["think_cv"] < 0.15 and f["n_clicks"] >= 6:
        hit("agent", 0.8, "suspiciously uniform time per question")
    if f["n_clicks"] >= 3 and f["path_straightness_mean"] < 1.02 and f["jitter_frac"] < 0.05:
        hit("agent", 0.6, "ruler-straight pointer paths")

    if f["jitter_frac"] > 0.15:
        hit("human", 1.0, "natural pointer micro-corrections")
    if 1.05 < f["path_straightness_mean"] < 2.0:
        hit("human", 0.8, "curved approach paths")
    if 180 < f["rt_mean"] < 1200 and f["rt_cv"] > 0.15:
        hit("human", 1.2, "human-range, variable reactions")
    if f["n_clicks"] >= 5 and f["ici_cv"] > 0.25:
        hit("human", 0.6, "irregular rhythm")

    if not why:
        s["human"] += 0.3
    return _softmax(s), why


def tier(p: dict) -> str:
    risk = 1.0 - p["human"]
    if risk < 0.4:
        return "allow"
    if risk < 0.7:
        return "challenge"
    if risk < 0.9:
        return "restrict"
    return "review"


class Scorer:
    def __init__(self):
        self.model = None
        self.names = None
        self.classes = None
        self.mtime = None
        self.maybe_reload()

    def maybe_reload(self):
        if not MODEL_PATH.exists():
            self.model, self.mtime = None, None
            return
        mt = MODEL_PATH.stat().st_mtime
        if mt == self.mtime:
            return
        import joblib
        bundle = joblib.load(MODEL_PATH)
        self.model, self.names, self.classes = bundle["model"], bundle["features"], bundle["classes"]
        self.mtime = mt

    def score(self, events: list, fp: dict | None) -> dict:
        self.maybe_reload()
        f = extract(events, fp)
        hp, why = heuristic(f)
        if self.model is not None and f["n_clicks"] + f["n_keys"] >= 3:
            proba = self.model.predict_proba([vector(f, self.names)])[0]
            p = {c: 0.0 for c in CLASSES}
            for c, v in zip(self.classes, proba):
                p[c] = float(v)
            source = "model"
        else:
            p, source = hp, "heuristics"
        verdict = max(p, key=p.get)
        reasons = [r for c, r in why if source == "heuristics" or c == verdict]
        return {
            "p": {k: round(v, 4) for k, v in p.items()},
            "verdict": verdict,
            "action": tier(p),
            "source": source,
            "reasons": reasons[:4],
            "n_clicks": int(f["n_clicks"]),
            "n_events": len(events),
        }
