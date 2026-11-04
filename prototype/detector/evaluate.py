"""Honest evaluation: leave one attacker family out, catch rate at fixed human false-positive rates.

Usage (from prototype/):
  python -m detector.evaluate                       # writes reports/eval-<date>.md and its ROC SVGs
  python -m detector.evaluate --bootstrap 2000 --folds 5

For each attacker family F (a zoo tier such as naive, humanized, sim-teleport):
  - humans are split into folds, grouped by salted IP hash so one person's
    sessions never sit on both sides of a split
  - each method is trained on the other human folds plus every family except F,
    then scores the held-out humans and all of F
  - so every human is scored by a model that never saw them, and F is always unseen
  - the threshold for each false-positive rate (0.1%, 0.5%, 1%) is picked on
    those held-out human scores and applied to F
  - 95% confidence intervals come from a bootstrap that resamples human groups
    and attack sessions and re-picks the threshold each time

With n held-out human sessions, a false-positive rate below 1/n can't be
measured; those cells say "not measurable" instead of showing a number.

Methods compared: rules only, anomaly only (Isolation Forest on humans),
boosting, boosting + anomaly, and boosting + weak labels (experimental).
Only labeled lab and red-team sessions are used, never customers' live sessions.
"""
from __future__ import annotations

import argparse
import json
import math
import sqlite3
from dataclasses import dataclass, field
from datetime import date
from pathlib import Path

import numpy as np
from sklearn.metrics import roc_curve
from sklearn.model_selection import GroupKFold

from .anomaly import ANOMALY, Anomaly, cross_fit
from .features import completed, extract
from .labeling import CLASSES, LatentClass, model_report, rule_report, votes
from .score import heuristic
from .train import FPRS, fit, present, risk, training_features

METHODS = ["rules", "anomaly", "boosting", "boosting + anomaly", "boosting + weak labels"]
COLORS = {"rules": "#9aa4b2", "anomaly": "#e89560", "boosting": "#2f5bea", "boosting + anomaly": "#b8561f",
          "boosting + weak labels": "#3fb37f"}
WEAK_MIN_CONF = 0.9
LABELED_SOURCES = ("lab", "redteam")


# ------------------------------------------------------------------ data
def load(db_path: Path, min_events: int = 20, include_incomplete: bool = False) -> tuple[list[dict], list[dict]]:
    """(labeled rows from lab and red-team sessions, unlabeled lab rows for weak supervision).
    Customers' live sessions are never used to train or evaluate."""
    con = sqlite3.connect(db_path)
    sql = ("SELECT sid, env, label, tier, fp, purged, features, n_events, done, ip_hash, source FROM sessions "
           f"WHERE source IN ({','.join('?' * len(LABELED_SOURCES))})")
    labeled, unlabeled = [], []
    for sid, env, label, tier, fp, purged, feats, n_events, done, ip_hash, source in con.execute(sql, LABELED_SOURCES):
        if purged:
            f, n, finished = json.loads(feats), n_events or 0, bool(done)
        else:
            events = [e for (b,) in con.execute("SELECT events FROM batches WHERE sid=? ORDER BY id", (sid,))
                      for e in json.loads(b)]
            f, n, finished = extract(events, json.loads(fp or "{}")), len(events), completed(events)
        if n < min_events or (not include_incomplete and not finished):
            continue
        row = {"sid": sid, "env": env, "label": label, "group": ip_hash or sid, "source": source, "f": f,
               "family": "human" if label == "human" else (tier or label)}
        (labeled if label in CLASSES else unlabeled).append(row)
    return labeled, unlabeled


# ------------------------------------------------------------------ methods
def m_rules(train, test, names, pool):
    return np.array([1 - heuristic(r["f"])[0]["human"] for r in test]), None


def m_anomaly(train, test, names, pool):
    humans = [r for r in train if r["family"] == "human"]
    if len(humans) < 2:
        return None, "needs at least 2 training humans"
    return Anomaly(names).fit(humans).score(test), None


def _has_attackers(train) -> bool:
    return any(r["family"] != "human" for r in train) and any(r["family"] == "human" for r in train)


def m_boost(train, test, names, pool):
    if not _has_attackers(train):
        return None, "no other attacker family to train on"
    return risk(fit(train, names), test, names), None


def m_boost_anomaly(train, test, names, pool):
    if not _has_attackers(train):
        return None, "no other attacker family to train on"
    fitted = cross_fit(train, test, names)
    if fitted is None:
        return None, "needs at least 2 training humans"
    tr, te, _ = fitted
    n2 = names + [ANOMALY]
    return risk(fit(tr, n2), te, n2), None


def m_boost_weak(train, test, names, pool):
    if not _has_attackers(train):
        return None, "no other attacker family to train on"
    if not pool:
        return None, "no unlabeled sessions to label"
    lc = LatentClass().fit(np.vstack([votes([r["f"] for r in train]), votes([r["f"] for r in pool])]))
    pred = lc.predict(votes([r["f"] for r in pool]), min_conf=WEAK_MIN_CONF)
    weak = [{**r, "label": CLASSES[p], "family": "weak"} for r, p in zip(pool, pred) if p >= 0]
    if not weak:
        return None, "no unlabeled session got a confident weak label"
    return risk(fit(train + weak, names), test, names), None


METHOD_FNS = {"rules": m_rules, "anomaly": m_anomaly, "boosting": m_boost, "boosting + anomaly": m_boost_anomaly,
              "boosting + weak labels": m_boost_weak}


# ------------------------------------------------------------------ the harness
@dataclass
class MethodResult:
    human: np.ndarray                 # out-of-fold scores of held-out humans
    attack: np.ndarray                # scores of the held-out family (averaged across folds)
    groups: np.ndarray                # human group per score, for the cluster bootstrap
    note: str | None = None


@dataclass
class FamilyResult:
    family: str
    n_attack: int
    n_humans: int
    n_groups: int
    methods: dict[str, MethodResult] = field(default_factory=dict)
    note: str | None = None


def evaluate_family(rows: list[dict], fam: str, names: list[str], pool: list[dict],
                    folds: int = 5, seed: int = 7) -> FamilyResult:
    humans = [r for r in rows if r["family"] == "human"]
    target = [r for r in rows if r["family"] == fam]
    others = [r for r in rows if r["family"] not in ("human", fam)]
    groups = np.array([r["group"] for r in humans])
    res = FamilyResult(fam, len(target), len(humans), len(set(groups)))
    k = min(folds, res.n_groups)
    if k < 2:
        res.note = f"not measurable: needs human sessions from at least 2 sources (has {res.n_groups})"
        return res
    h_scores = {m: np.full(len(humans), np.nan) for m in METHODS}
    a_scores = {m: np.zeros(len(target)) for m in METHODS}
    notes: dict[str, str] = {}
    for tr_idx, te_idx in GroupKFold(k, shuffle=True, random_state=seed).split(humans, groups=groups):
        train = [humans[i] for i in tr_idx] + others
        test = [humans[i] for i in te_idx] + target
        for m in METHODS:
            if m in notes:
                continue
            scores, note = METHOD_FNS[m](train, test, names, pool)
            if scores is None:
                notes[m] = note
                continue
            h_scores[m][te_idx] = scores[:len(te_idx)]
            a_scores[m] += scores[len(te_idx):] / k
    for m in METHODS:
        res.methods[m] = MethodResult(h_scores[m], a_scores[m], groups, notes.get(m))
    return res


def threshold(human: np.ndarray, fpr: float) -> float:
    """Score above which at most `fpr` of these humans are flagged."""
    hs = np.sort(human)[::-1]
    allowed = int(math.floor(fpr * len(hs)))
    return hs[allowed] if allowed < len(hs) else -np.inf


@dataclass
class Cell:
    value: float | None
    lo: float | None = None
    hi: float | None = None
    note: str | None = None


def catch_with_ci(r: MethodResult, fpr: float, boot: int = 1000, seed: int = 7) -> Cell:
    if r.note:
        return Cell(None, note=r.note)
    n = len(r.human)
    if n * fpr < 1:
        return Cell(None, note=f"not measurable with {n} human sessions (needs {math.ceil(1 / fpr)})")
    if len(r.attack) == 0:
        return Cell(None, note="no sessions in this family")
    value = float(np.mean(r.attack > threshold(r.human, fpr)))
    rng = np.random.default_rng(seed)
    uniq = np.unique(r.groups)
    by_group = {g: np.flatnonzero(r.groups == g) for g in uniq}
    stats = []
    for _ in range(boot):
        picked = rng.choice(uniq, size=len(uniq), replace=True)
        h = r.human[np.concatenate([by_group[g] for g in picked])]
        a = r.attack[rng.integers(0, len(r.attack), len(r.attack))]
        stats.append(np.mean(a > threshold(h, fpr)))
    lo, hi = np.percentile(stats, [2.5, 97.5])
    return Cell(value, float(lo), float(hi))


def roc_points(r: MethodResult) -> tuple[np.ndarray, np.ndarray] | None:
    if r.note or not len(r.attack) or not len(r.human):
        return None
    y = np.r_[np.zeros(len(r.human)), np.ones(len(r.attack))]
    fpr, tpr, _ = roc_curve(y, np.r_[r.human, r.attack])
    return fpr, tpr


# ------------------------------------------------------------------ output
def roc_svg(res: FamilyResult, title: str) -> str:
    """ROC curves on a log false-positive axis (0.1% to 100%): the low end is where audits operate."""
    W, H, L, R, T, B = 560, 380, 56, 170, 34, 46
    pw, ph = W - L - R, H - T - B
    lo = -3.0

    def x(f: float) -> float:
        return L + (max(math.log10(max(f, 10 ** lo)), lo) - lo) / -lo * pw

    def y(t: float) -> float:
        return T + (1 - t) * ph

    parts = [f'<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 {W} {H}" font-family="ui-monospace,Menlo,monospace"'
             ' font-size="11">', f'<rect width="{W}" height="{H}" fill="#f3f1ea"/>',
             f'<text x="{L}" y="20" font-size="13" font-weight="700" fill="#11161d">{title}</text>']
    for f, lab in ((0.001, "0.1%"), (0.005, "0.5%"), (0.01, "1%"), (0.1, "10%"), (1, "100%")):
        parts.append(f'<line x1="{x(f):.1f}" y1="{T}" x2="{x(f):.1f}" y2="{T + ph}" stroke="#d9d4c7"/>')
        parts.append(f'<text x="{x(f):.1f}" y="{T + ph + 16}" text-anchor="middle" fill="#5d6670">{lab}</text>')
    for t in (0, 0.25, 0.5, 0.75, 1):
        parts.append(f'<line x1="{L}" y1="{y(t):.1f}" x2="{L + pw}" y2="{y(t):.1f}" stroke="#d9d4c7"/>')
        parts.append(f'<text x="{L - 8}" y="{y(t) + 4:.1f}" text-anchor="end" fill="#5d6670">{t:.0%}</text>')
    parts.append(f'<text x="{L + pw / 2}" y="{H - 8}" text-anchor="middle" fill="#11161d">'
                 'human false-positive rate (log scale)</text>')
    parts.append(f'<text transform="translate(14 {T + ph / 2}) rotate(-90)" text-anchor="middle" fill="#11161d">'
                 'catch rate</text>')
    ly = T + 6
    for m in METHODS:
        pts = roc_points(res.methods[m]) if m in res.methods else None
        label = m if pts is not None else f"{m} (n/a)"
        parts.append(f'<rect x="{L + pw + 14}" y="{ly}" width="12" height="3" fill="{COLORS[m]}"/>'
                     f'<text x="{L + pw + 32}" y="{ly + 5}" fill="#11161d">{label}</text>')
        ly += 18
        if pts is None:
            continue
        fpr, tpr = pts
        d = " ".join(f"{x(f):.1f},{y(t):.1f}" for f, t in zip(fpr, tpr))
        parts.append(f'<polyline points="{d}" fill="none" stroke="{COLORS[m]}" stroke-width="2"/>')
    if not res.methods:
        parts.append(f'<text x="{L + 12}" y="{T + ph / 2}" fill="#b8561f">{res.note or "no data"}</text>')
    parts.append("</svg>")
    return "\n".join(parts)


def fmt(c: Cell) -> str:
    if c.value is None:
        return c.note or "n/a"
    return f"{c.value:.0%} ({c.lo:.0%} to {c.hi:.0%})"


def results_table(results: list[FamilyResult], boot: int) -> list[str]:
    lines = ["| Held-out family | Sessions | Method | " + " | ".join(f"Catch at {f:.1%} FPR" for f in FPRS) + " |",
             "|---|---|---|" + "---|" * len(FPRS)]
    for res in results:
        if res.note:
            lines.append(f"| {res.family} | {res.n_attack} | all | {res.note} |" + " |" * (len(FPRS) - 1))
            continue
        for m in METHODS:
            cells = [fmt(catch_with_ci(res.methods[m], f, boot)) for f in FPRS]
            lines.append(f"| {res.family} | {res.n_attack} | {m} | " + " | ".join(cells) + " |")
    return lines


def report(labeled: list[dict], unlabeled: list[dict], runs: dict[str, list[FamilyResult]], boot: int,
           out_dir: Path, day: date) -> Path:
    out_dir.mkdir(parents=True, exist_ok=True)
    fig_dir = out_dir / f"eval-{day.isoformat()}"
    fig_dir.mkdir(exist_ok=True)
    humans = [r for r in labeled if r["family"] == "human"]
    fams = sorted({r["family"] for r in labeled} - {"human"})
    need = {f: math.ceil(1 / f) for f in FPRS}
    lines = [f"# Flinch detector evaluation, {day:%B %d, %Y}", "",
             "Leave-one-attacker-family-out: every number below is for an attacker family the model never saw, "
             "at a threshold picked on human sessions it never saw. Confidence intervals are bootstrap 95% "
             f"({boot} resamples of human groups and attack sessions).", "", "## Summary", ""]
    if len(humans) < need[0.01]:
        lines.append(f"- **Human data is the bottleneck.** There are {len(humans)} labeled human sessions. Measuring "
                     f"a 1% false-positive rate needs at least {need[0.01]}, 0.5% needs {need[0.005]}, and 0.1% "
                     f"needs {need[0.001]}. Cells below those counts say \"not measurable\".")
    lines += [f"- {len(fams)} attacker families, all from our own zoo or red-team runs. There is no real-world "
              "labeled bot data yet.",
              "- Simulated AI agents are stand-ins that reproduce the timing of screenshot-based agents; they "
              "are not real AI agents.", ""]
    lines += ["## Data", "", "| Family | Sessions | Apps |", "|---|---|---|"]
    for fam in ["human", *fams]:
        rs = [r for r in labeled if r["family"] == fam]
        lines.append(f"| {fam} | {len(rs)} | {', '.join(sorted({r['env'] for r in rs}))} |")
    lines += ["", f"Human sessions come from {len({r['group'] for r in humans})} distinct sources (salted IP "
              f"hash). Unlabeled lab sessions available for weak labels: {len(unlabeled)}.", ""]
    for name, results in runs.items():
        lines += [f"## Catch rate on held-out families: {name}", "", *results_table(results, boot), ""]
        for res in results:
            svg = fig_dir / f"roc-{name.split()[0]}-{res.family}.svg"
            svg.write_text(roc_svg(res, f"{res.family} (held out), {name}"))
            lines.append(f"![ROC: {res.family}, {name}]({fig_dir.name}/{svg.name})")
        lines.append("")
    if labeled:
        lines += ["## Rules as labeling functions", "",
                  "Measured on labeled sessions. The rules were written against our own zoo, so these "
                  "accuracies are optimistic.", "",
                  "| Rule | Votes for | Fires on | Right when it fires (bot vs human) |", "|---|---|---|---|"]
        for r in rule_report([r["f"] for r in labeled], [r["label"] for r in labeled]):
            acc = "n/a" if math.isnan(r["accuracy"]) else f"{r['accuracy']:.0%}"
            lines.append(f"| {r['rule']} | {r['class']} | {r['coverage']:.0%} ({r['fired']}) | {acc} |")
        lines += ["", "| Label model | Coverage | 3-class accuracy | Bot vs human |", "|---|---|---|---|"]
        for m in model_report([r["f"] for r in labeled], [r["label"] for r in labeled],
                              [r["f"] for r in unlabeled]):
            acc = "n/a" if math.isnan(m["accuracy"]) else f"{m['accuracy']:.0%}"
            bvh = "n/a" if math.isnan(m["bot_vs_human"]) else f"{m['bot_vs_human']:.0%}"
            lines.append(f"| {m['model']} | {m['coverage']:.0%} | {acc} | {bvh} |")
        lines.append("")
    lines += ["## Limits", "",
              "- Every attacker here was written by us. Real attackers will differ, so these are upper bounds on "
              "what to expect against unseen automation, not guarantees.",
              "- Our humans are people we invited, playing our demo game and quiz, not a customer's real players.",
              "- Weak labels are an experiment: the rules that produce them are the same rules measured above, so "
              "training on them mostly teaches the model the rules. They are not part of the main model.",
              "- With few human sessions the thresholds, and so every catch rate, move a lot; read the intervals, "
              "not the point estimates.", ""]
    path = out_dir / f"eval-{day.isoformat()}.md"
    path.write_text("\n".join(lines))
    return path


def run(labeled: list[dict], unlabeled: list[dict], folds: int = 5, seed: int = 7) -> dict[str, list[FamilyResult]]:
    fams = sorted({r["family"] for r in labeled} - {"human"})
    out = {}
    for name, behavior_only in (("behavior only", True), ("with browser flags", False)):
        names = present(labeled, training_features(behavior_only)) if labeled else []
        out[name] = [evaluate_family(labeled, fam, names, unlabeled, folds, seed) for fam in fams]
    return out


def main() -> None:
    from server.config import ROOT, Settings

    ap = argparse.ArgumentParser(description="Leave-one-attacker-family-out evaluation with bootstrap intervals.")
    ap.add_argument("--folds", type=int, default=5)
    ap.add_argument("--bootstrap", type=int, default=1000)
    ap.add_argument("--min-events", type=int, default=20)
    ap.add_argument("--include-incomplete", action="store_true")
    ap.add_argument("--out", type=Path, default=ROOT / "reports")
    a = ap.parse_args()
    cfg = Settings.from_env()
    if not cfg.db_path.exists():
        raise SystemExit(f"No database at {cfg.db_path}. Collect sessions first (make eval-data, and human links).")
    labeled, unlabeled = load(cfg.db_path, a.min_events, a.include_incomplete)
    path = report(labeled, unlabeled, run(labeled, unlabeled, a.folds), a.bootstrap, a.out, date.today())
    print(f"Wrote {path}")


if __name__ == "__main__":
    main()
