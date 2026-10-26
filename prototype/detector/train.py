"""Train the three-class detector (human / script / agent) from labeled sessions.

Usage (from prototype/):
  python -m detector.train                        # all features, cross-validated
  python -m detector.train --behavior-only        # drop browser fingerprint flags
  python -m detector.train --no-volume            # drop raw counts and duration
  python -m detector.train --train-env game --test-env quiz   # does it generalize?

Only sessions that reached the end of their task are used (pass
--include-incomplete to override): an agent that runs out of steps halfway
would otherwise be recognizable just from being short.

Writes data/model.joblib; the API picks it up automatically on the next score.
"""
from __future__ import annotations

import argparse
import json
import math
import os
import sqlite3
from pathlib import Path

import joblib
import numpy as np
from sklearn.ensemble import HistGradientBoostingClassifier
from sklearn.inspection import permutation_importance
from sklearn.metrics import classification_report, confusion_matrix
from sklearn.model_selection import StratifiedKFold, cross_val_predict

from .features import FEATURES, FINGERPRINT_FEATURES, VOLUME_FEATURES, completed, extract, vector
from .score import MODEL_PATH

ROOT = Path(__file__).resolve().parent.parent
DB_PATH = Path(os.environ.get("FLINCH_DB", ROOT / "data" / "flinch.db"))
CLASSES = ["human", "script", "agent"]


def load(min_events: int, env: str | None = None, include_incomplete: bool = False):
    con = sqlite3.connect(DB_PATH)
    q = "SELECT sid, env, label, fp FROM sessions WHERE label IS NOT NULL"
    args = ()
    if env:
        q += " AND env=?"
        args = (env,)
    data, skipped = [], 0
    for sid, e, label, fp in con.execute(q, args).fetchall():
        events = []
        for (b,) in con.execute("SELECT events FROM batches WHERE sid=? ORDER BY id", (sid,)):
            events.extend(json.loads(b))
        if len(events) < min_events:
            continue
        if not include_incomplete and not completed(events):
            skipped += 1
            continue
        data.append((sid, e, label, extract(events, json.loads(fp or "{}"))))
    if skipped:
        print(f"Skipped {skipped} unfinished session(s){' in ' + env if env else ''}.")
    return data


def report(y_true, y_pred, labels):
    cm = confusion_matrix(y_true, y_pred, labels=labels)
    print("\nConfusion matrix (rows = truth, cols = predicted)")
    print(" " * 10 + "".join(f"{l:>9}" for l in labels))
    for l, row in zip(labels, cm):
        print(f"{l:>10}" + "".join(f"{v:>9}" for v in row))
    print()
    print(classification_report(y_true, y_pred, labels=labels, zero_division=0))


def present(rows, names) -> set[str]:
    """Features that have a value (not NaN) in at least one session."""
    return {n for n in names if any(not math.isnan(f[n]) for *_, f in rows)}


def model(n: int):
    # The default min_samples_leaf (20) means no splits at all on a small pilot
    # dataset, so scale it with the number of training sessions.
    return HistGradientBoostingClassifier(max_iter=200, learning_rate=0.08, max_depth=4,
                                          min_samples_leaf=max(2, min(20, n // 10)),
                                          l2_regularization=0.1, random_state=7)


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--behavior-only", action="store_true", help="exclude fingerprint features")
    ap.add_argument("--no-volume", action="store_true", help="exclude raw counts and duration")
    ap.add_argument("--min-events", type=int, default=20)
    ap.add_argument("--include-incomplete", action="store_true")
    ap.add_argument("--train-env")
    ap.add_argument("--test-env")
    ap.add_argument("--no-save", action="store_true")
    a = ap.parse_args()

    drop = set(FINGERPRINT_FEATURES if a.behavior_only else []) | set(VOLUME_FEATURES if a.no_volume else [])
    names = [f for f in FEATURES if f not in drop]

    if a.train_env and a.test_env:
        tr = load(a.min_events, a.train_env, a.include_incomplete)
        te = load(a.min_events, a.test_env, a.include_incomplete)
        if not tr or not te:
            raise SystemExit("Need labeled sessions in both environments.")
        shared = present(tr, names) & present(te, names)
        print(f"Train on {a.train_env}: {len(tr)} sessions · test on {a.test_env}: {len(te)} sessions")
        print(f"{len(shared)} of {len(names)} features exist in both environments; "
              f"the rest are missing (NaN) in one of them and can't transfer:")
        print("  " + ", ".join(sorted(set(names) - shared)))
        names = [n for n in names if n in shared]  # train only on what the test env also has
        Xtr = np.array([vector(f, names) for *_, f in tr]); ytr = np.array([r[2] for r in tr])
        Xte = np.array([vector(f, names) for *_, f in te]); yte = np.array([r[2] for r in te])
        clf = model(len(ytr)).fit(Xtr, ytr)
        report(yte, clf.predict(Xte), [c for c in CLASSES if c in set(ytr) | set(yte)])
        return

    data = load(a.min_events, include_incomplete=a.include_incomplete)
    if not data:
        raise SystemExit("No labeled sessions yet. Play the envs with ?label=human and run the zoo first.")
    names = [n for n in names if n in present(data, names)]  # an all-missing column can't be binned
    X = np.array([vector(f, names) for *_, f in data])
    y = np.array([r[2] for r in data])
    labels = [c for c in CLASSES if c in set(y)]
    counts = {c: int((y == c).sum()) for c in labels}
    flags = [s for s, on in ((" behavior only", a.behavior_only), (" no volume", a.no_volume)) if on]
    print(f"{len(y)} sessions · {counts} · {len(names)} features{' ·' + ','.join(flags) if flags else ''}")
    if len(labels) < 2:
        raise SystemExit("Need at least two classes to train.")

    k = min(5, min(counts.values()))
    if k >= 2:
        pred = cross_val_predict(model(len(y) * (k - 1) // k), X, y, cv=StratifiedKFold(k, shuffle=True, random_state=7))
        print(f"{k}-fold cross-validated results:")
        report(y, pred, labels)
    else:
        print("Too few sessions per class for cross-validation; training on everything.")

    clf = model(len(y)).fit(X, y)
    imp = permutation_importance(clf, X, y, n_repeats=5, random_state=7)
    top = sorted(zip(names, imp.importances_mean), key=lambda t: -t[1])[:10]
    print("Most useful features:")
    for n, v in top:
        print(f"  {n:<26} {v:.3f}")

    if not a.no_save:
        MODEL_PATH.parent.mkdir(parents=True, exist_ok=True)
        joblib.dump({"model": clf, "features": names, "classes": list(clf.classes_)}, MODEL_PATH)
        print(f"\nSaved {MODEL_PATH}")


if __name__ == "__main__":
    main()
