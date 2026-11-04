"""Train the three-class detector (human / script / agent) and report honest metrics.

Usage (from prototype/):
  python -m detector.train                        # all behavior + fingerprint features
  python -m detector.train --behavior-only        # drop browser fingerprint flags
  python -m detector.train --train-env game --test-env quiz   # does it transfer across apps?

Metric: catch rate at a fixed human false-positive rate (0.1%, 0.5%, 1%), on
attacker families held out of training. For each family (the zoo tier, such as
naive, humanized, llm-teleport), the model is trained on humans and every
other family, then the threshold is set so that at most that share of held-out
humans would be flagged, and we count how many sessions of the unseen family
score above it. Plain accuracy is never reported: with few attackers it says
nothing about how many real people get flagged.

Session length and counts (duration, number of clicks, moves and keys) are never
training features. They mostly encode how many rounds were played, which once
differed by label. Only sessions that reached the end of their task are used
(--include-incomplete overrides this).

Writes data/model.joblib (trained on everything); the API reloads it automatically.
The bundle also stores, for audit reports, the score threshold at each false-positive
rate (set on out-of-fold human scores) and the typical human value of each feature.
"""
from __future__ import annotations

import argparse
import json
import math
import sqlite3
from pathlib import Path

import joblib
import numpy as np
from sklearn.ensemble import HistGradientBoostingClassifier
from sklearn.model_selection import KFold

from .features import COUNT_FEATURES, FEATURES, FINGERPRINT_FEATURES, VOLUME_FEATURES, completed, extract, vector

CLASSES = ["human", "script", "agent"]
FPRS = (0.001, 0.005, 0.01)
TRAIN_EXCLUDE = set(VOLUME_FEATURES) | set(COUNT_FEATURES)


def training_features(behavior_only: bool = False) -> list[str]:
    drop = TRAIN_EXCLUDE | (set(FINGERPRINT_FEATURES) if behavior_only else set())
    return [f for f in FEATURES if f not in drop]


def load(db_path: Path, min_events: int, env: str | None = None, include_incomplete: bool = False) -> list[dict]:
    """Labeled sessions as {sid, env, label, family, f}. Sessions whose raw events
    were already deleted (retention) use the features stored at purge time."""
    con = sqlite3.connect(db_path)
    sql = "SELECT sid, env, label, tier, fp, purged, features, n_events, done FROM sessions WHERE label IS NOT NULL"
    args: tuple = ()
    if env:
        sql += " AND env=?"
        args = (env,)
    rows, skipped = [], 0
    for sid, e, label, tier, fp, purged, feats, n_events, done in con.execute(sql, args).fetchall():
        if purged:
            f, n, finished = json.loads(feats), n_events or 0, bool(done)
        else:
            events = [ev for (b,) in con.execute("SELECT events FROM batches WHERE sid=? ORDER BY id", (sid,))
                      for ev in json.loads(b)]
            f, n, finished = extract(events, json.loads(fp or "{}")), len(events), completed(events)
        if n < min_events:
            continue
        if not include_incomplete and not finished:
            skipped += 1
            continue
        family = "human" if label == "human" else (tier or label)
        rows.append({"sid": sid, "env": e, "label": label, "family": family, "f": f})
    if skipped:
        print(f"Skipped {skipped} unfinished session(s){' in ' + env if env else ''}.")
    return rows


def present(rows: list[dict], names: list[str]) -> list[str]:
    """Features that have a value (not NaN) in at least one session."""
    return [n for n in names if any(not math.isnan(r["f"][n]) for r in rows)]


def model(n: int) -> HistGradientBoostingClassifier:
    # The default min_samples_leaf (20) means no splits at all on a small pilot
    # dataset, so scale it with the number of training sessions.
    return HistGradientBoostingClassifier(max_iter=200, learning_rate=0.08, max_depth=4,
                                          min_samples_leaf=max(2, min(20, n // 10)),
                                          l2_regularization=0.1, random_state=7)


def risk(clf, rows: list[dict], names: list[str]) -> np.ndarray:
    """Attack score: 1 - P(human)."""
    proba = clf.predict_proba(np.array([vector(r["f"], names) for r in rows]))
    return 1.0 - proba[:, list(clf.classes_).index("human")]


def catch_rates(human: np.ndarray, attack: np.ndarray, fprs=FPRS) -> dict[float, float | None]:
    """Share of attack sessions flagged at thresholds that flag at most `fpr` of humans.

    With n humans, rates below 1/n can't be measured: the threshold then sits at
    the highest human score (0 humans flagged), which is stricter than asked.
    """
    if len(human) == 0 or len(attack) == 0:
        return {f: None for f in fprs}
    hs = np.sort(human)[::-1]
    out = {}
    for fpr in fprs:
        allowed = int(math.floor(fpr * len(hs)))  # humans we may flag
        thr = hs[allowed] if allowed < len(hs) else -np.inf
        out[fpr] = float(np.mean(attack > thr))
    return out


def thresholds(human: np.ndarray, fprs=FPRS) -> dict[float, float]:
    """Score above which at most `fpr` of these humans would be flagged (see catch_rates)."""
    hs = np.sort(human)[::-1]
    return {fpr: float(hs[int(math.floor(fpr * len(hs)))]) for fpr in fprs}


def calibrate(rows: list[dict], names: list[str], folds: int = 5) -> dict:
    """Thresholds from out-of-fold human scores: each human is scored by a model
    that didn't train on them, so the false-positive rate isn't flattered."""
    humans = [r for r in rows if r["family"] == "human"]
    attackers = [r for r in rows if r["family"] != "human"]
    k = min(folds, len(humans))
    if k < 2 or not attackers:
        return {}
    scores = np.zeros(len(humans))
    for tr_idx, te_idx in KFold(k, shuffle=True, random_state=7).split(humans):
        clf = fit([humans[i] for i in tr_idx] + attackers, names)
        scores[te_idx] = risk(clf, [humans[i] for i in te_idx], names)
    return {"thresholds": thresholds(scores), "n_humans": len(humans)}


def baseline(rows: list[dict], names: list[str]) -> dict[str, float]:
    """Median human value per feature, ignoring sessions where it's missing."""
    out = {}
    for n in names:
        vals = [r["f"][n] for r in rows if r["family"] == "human" and not math.isnan(r["f"][n])]
        if vals:
            out[n] = float(np.median(vals))
    return out


def build_bundle(rows: list[dict], names: list[str], use_anomaly: bool = True, folds: int = 5) -> dict:
    """The model saved for scoring and audits: boosting (+ the anomaly feature), a human
    baseline for explanations, and thresholds per false-positive rate.

    Thresholds come from grouped out-of-fold human scores: humans are split by source
    (salted IP hash), and each fold's humans are scored by a model trained without them.
    """
    from sklearn.model_selection import GroupKFold

    from .anomaly import ANOMALY, cross_fit

    def train_and_score(train, test):
        if use_anomaly:
            fitted = cross_fit(train, test, names, folds)
            if fitted:
                tr, te, forest = fitted
                n2 = names + [ANOMALY]
                return fit(tr, n2), te, n2, forest, tr
        return fit(train, names), test, names, None, train

    humans = [r for r in rows if r["family"] == "human"]
    groups = np.array([r.get("group", r.get("sid", i)) for i, r in enumerate(humans)])
    clf, _, feats, forest, train_rows = train_and_score(rows, [])
    calibration = {}
    k = min(folds, len(set(groups)))
    attackers = [r for r in rows if r["family"] != "human"]
    if k >= 2 and attackers:
        oof = np.zeros(len(humans))
        for tr_idx, te_idx in GroupKFold(k, shuffle=True, random_state=7).split(humans, groups=groups):
            c, te, f2, _, _ = train_and_score([humans[i] for i in tr_idx] + attackers, [humans[i] for i in te_idx])
            oof[te_idx] = risk(c, te, f2)
        calibration = {"thresholds": thresholds(oof), "n_humans": len(humans), "n_groups": len(set(groups)),
                       "method": "grouped out-of-fold human scores"}
    return {"model": clf, "features": feats, "classes": list(clf.classes_), "baseline": baseline(train_rows, feats),
            "calibration": calibration, "anomaly": forest}


def fit(train: list[dict], names: list[str]):
    y = [r["label"] for r in train]
    return model(len(y)).fit(np.array([vector(r["f"], names) for r in train]), np.array(y))


def held_out_family_eval(rows: list[dict], names: list[str], test_rows: list[dict] | None = None,
                         folds: int = 5) -> list[dict]:
    """Catch rate per attacker family, with that family left out of training.

    Without test_rows: humans are split into folds so each human is scored by a
    model that never saw them. With test_rows (cross-app): train on `rows`, set
    thresholds on the humans in `test_rows` and score that app's attackers.
    """
    test = test_rows if test_rows is not None else rows
    humans = [r for r in rows if r["family"] == "human"]
    test_humans = [r for r in test if r["family"] == "human"]
    results = []
    for fam in sorted({r["family"] for r in test} - {"human"}):
        target = [r for r in test if r["family"] == fam]
        others = [r for r in rows if r["family"] not in ("human", fam)]
        res = {"family": fam, "n": len(target), "n_humans": len(test_humans), "rates": None, "note": ""}
        if not others:
            res["note"] = "no other attacker family to train on"
        elif not humans or not test_humans:
            res["note"] = "no human sessions"
        elif test_rows is not None:
            clf = fit(humans + others, names)
            res["rates"] = catch_rates(risk(clf, test_humans, names), risk(clf, target, names))
        else:
            k = min(folds, len(humans))
            if k < 2:
                res["note"] = "need at least 2 human sessions"
            else:
                h_scores, a_scores = np.zeros(len(humans)), np.zeros(len(target))
                for tr_idx, te_idx in KFold(k, shuffle=True, random_state=7).split(humans):
                    clf = fit([humans[i] for i in tr_idx] + others, names)
                    h_scores[te_idx] = risk(clf, [humans[i] for i in te_idx], names)
                    a_scores += risk(clf, target, names) / k
                res["rates"] = catch_rates(h_scores, a_scores)
        results.append(res)
    return results


def print_results(title: str, results: list[dict]) -> None:
    print(f"\n{title}")
    print(f"{'held-out family':<18}{'n':>5}" + "".join(f"{'catch @' + format(f, '.1%') + ' FPR':>20}" for f in FPRS))
    for r in results:
        cells = ("".join(f"{v:>20.0%}" if v is not None else f"{'n/a':>20}" for v in r["rates"].values())
                 if r["rates"] else f"   {r['note']}")
        print(f"{r['family']:<18}{r['n']:>5}{cells}")
    n_h = max((r["n_humans"] for r in results), default=0)
    if n_h:
        print(f"Thresholds come from {n_h} held-out human session(s), so false-positive rates below "
              f"{1 / n_h:.1%} can't be resolved: those columns use 0 humans flagged.")


def main() -> None:
    from server.config import Settings  # settings live with the server; train reads the same DB

    ap = argparse.ArgumentParser()
    ap.add_argument("--behavior-only", action="store_true", help="exclude fingerprint features")
    ap.add_argument("--min-events", type=int, default=20)
    ap.add_argument("--include-incomplete", action="store_true")
    ap.add_argument("--train-env")
    ap.add_argument("--test-env")
    ap.add_argument("--no-save", action="store_true")
    ap.add_argument("--no-anomaly", action="store_true", help="leave the Isolation Forest score out of the model")
    a = ap.parse_args()
    cfg = Settings.from_env()
    names = training_features(a.behavior_only)

    if a.train_env and a.test_env:
        tr = load(cfg.db_path, a.min_events, a.train_env, a.include_incomplete)
        te = load(cfg.db_path, a.min_events, a.test_env, a.include_incomplete)
        if not tr or not te:
            raise SystemExit("Need labeled sessions in both environments.")
        shared = set(present(tr, names)) & set(present(te, names))
        print(f"Train on {a.train_env}: {len(tr)} sessions · test on {a.test_env}: {len(te)} sessions")
        print(f"{len(shared)} of {len(names)} features exist in both environments. The rest are missing "
              f"(NaN) in one of them, so they are left out instead of counted as zero:")
        print("  " + ", ".join(sorted(set(names) - shared)))
        names = [n for n in names if n in shared]
        print_results(f"Cross-app transfer ({a.train_env} -> {a.test_env}), reported separately from "
                      f"within-app results", held_out_family_eval(tr, names, test_rows=te))
        return

    from .evaluate import load as load_grouped
    data, _ = load_grouped(cfg.db_path, a.min_events, a.include_incomplete)
    if not data:
        raise SystemExit("No labeled sessions yet. Play the envs with ?label=human and run the zoo first.")
    names = present(data, names)  # an all-missing column can't be binned
    fams: dict[str, int] = {}
    for r in data:
        fams[r["family"]] = fams.get(r["family"], 0) + 1
    print(f"{len(data)} sessions · {fams} · {len(names)} features{' · behavior only' if a.behavior_only else ''}")
    if len({r['label'] for r in data}) < 2:
        raise SystemExit("Need at least two classes to train.")
    print("Full evaluation with confidence intervals and ROC curves: python -m detector.evaluate")

    bundle = build_bundle(data, names, use_anomaly=not a.no_anomaly)
    cal = bundle["calibration"]
    if cal:
        print(f"Thresholds from {cal['n_humans']} held-out human sessions ({cal['n_groups']} sources): "
              + ", ".join(f"{f:.1%} -> {t:.3f}" for f, t in cal["thresholds"].items()))
    else:
        print("Not enough human sessions to set thresholds; audits will say the model is uncalibrated.")
    if not a.no_save:
        cfg.model_path.parent.mkdir(parents=True, exist_ok=True)
        joblib.dump(bundle, cfg.model_path)
        print(f"Saved {cfg.model_path} ({len(bundle['features'])} features"
              f"{', with anomaly score' if bundle['anomaly'] else ''})")


if __name__ == "__main__":
    main()
