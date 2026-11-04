"""Risk scoring: model if one is trained, transparent heuristics otherwise.

Output (same shape either way):
  {"p": {"human": .., "script": .., "agent": ..},
   "verdict": "human" | "script" | "agent",
   "action": "allow" | "challenge" | "restrict" | "review",
   "source": "model" | "heuristics",
   "reasons": [short strings]}

Reasons here come from the heuristic rules. When the model decides, only
reasons that point the same way as its verdict are shown, so the two never
contradict each other. Audit reports explain model scores per feature instead
(audit/reasons.py).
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


# A rule that fired: (class it points to, dev-facing reason, feature, "high" or "low")
Hit = tuple[str, str, str, str]


def heuristic(f: dict) -> tuple[dict, list[Hit]]:
    """Cold-start rules. Used before any model exists, and as a sanity check.

    Comparisons against NaN (feature not applicable) are always False, so a
    rule simply doesn't fire when its feature is missing. Each hit names the
    feature behind it and whether that feature was unusually high or low.
    """
    s = {"human": 0.0, "script": 0.0, "agent": 0.0}
    why: list[Hit] = []

    def hit(cls, w, reason, feature="", side="high"):
        s[cls] += w
        why.append((cls, reason, feature, side))

    if f["fp_webdriver"]:
        hit("script", 1.0, "automation flag (navigator.webdriver)", "fp_webdriver"); s["agent"] += 0.8
    if f["honeypot"]:
        hit("script", 1.5, "touched a honeypot", "honeypot"); s["agent"] += 1.0
    if f["untrusted_frac"] > 0.1:
        hit("script", 2.0, "synthetic (untrusted) input events", "untrusted_frac")
    if f["n_clicks"] >= 3 and f["teleport_click_frac"] > 0.5:
        hit("script", 1.5, "clicks with no approach movement", "teleport_click_frac")
    if f["n_clicks"] >= 5 and f["ici_cv"] < 0.12:
        hit("script", 1.2, "metronome-regular click timing", "ici_cv", "low")
    if 0 < f["rt_min"] < 130:
        hit("script", 1.2, "superhuman reaction time", "rt_min", "low")

    if f["rt_mean"] > 2500:
        hit("agent", 1.5, "slow, think-then-act reactions", "rt_mean")
    if f["idle_frac"] > 0.45 and f["rt_mean"] > 1500:
        hit("agent", 1.0, "long uniform pauses between actions", "idle_frac")
    if f["challenge_fail"]:
        hit("agent", 1.6, "failed the live challenge", "challenge_fail"); s["script"] += 1.2
    if f["think_mean"] > 0 and f["think_cv"] < 0.15 and f["n_clicks"] >= 6:
        hit("agent", 0.8, "suspiciously uniform time per question", "think_cv", "low")
    if f["n_clicks"] >= 3 and f["path_straightness_mean"] < 1.02 and f["jitter_frac"] < 0.05:
        hit("agent", 0.6, "ruler-straight pointer paths", "path_straightness_mean", "low")

    if f["jitter_frac"] > 0.15:
        hit("human", 1.0, "natural pointer micro-corrections", "jitter_frac")
    if 1.05 < f["path_straightness_mean"] < 2.0:
        hit("human", 0.8, "curved approach paths", "path_straightness_mean")
    if 180 < f["rt_mean"] < 1200 and f["rt_cv"] > 0.15:
        hit("human", 1.2, "human-range, variable reactions", "rt_cv")
    if f["n_clicks"] >= 5 and f["ici_cv"] > 0.25:
        hit("human", 0.6, "irregular rhythm", "ici_cv")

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
    def __init__(self, model_path: Path = MODEL_PATH):
        self.path = Path(model_path)
        self.model = None
        self.baseline: dict[str, float] = {}
        self.calibration: dict = {}
        self.names: list[str] = []
        self.classes: list[str] = []
        self.mtime: float | None = None
        self.maybe_reload()

    def maybe_reload(self) -> None:
        if not self.path.exists():
            self.model, self.mtime, self.baseline, self.calibration = None, None, {}, {}
            return
        mt = self.path.stat().st_mtime
        if mt == self.mtime:
            return
        import joblib
        bundle = joblib.load(self.path)
        self.model, self.names, self.classes = bundle["model"], bundle["features"], bundle["classes"]
        # Saved by detector.train: human median per feature (for audit explanations) and
        # thresholds per human false-positive rate. Older bundles have neither.
        self.baseline: dict[str, float] = bundle.get("baseline", {})
        self.calibration: dict = bundle.get("calibration", {})
        self.mtime = mt

    def score(self, events: list, fp: dict | None) -> dict:
        return self.score_features(extract(events, fp), len(events))

    def score_features(self, f: dict, n_events: int) -> dict:
        """Score precomputed features, so callers can cache extraction."""
        self.maybe_reload()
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
        reasons = [r for c, r, *_ in why if source == "heuristics" or c == verdict]
        return {
            "p": {k: round(v, 4) for k, v in p.items()},
            "verdict": verdict,
            "action": tier(p),
            "source": source,
            "reasons": reasons[:4],
            "n_clicks": int(f["n_clicks"]),
            "n_events": n_events,
        }
