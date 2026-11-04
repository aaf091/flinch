"""Anomaly score: an Isolation Forest trained on human sessions only.

It knows nothing about bots, so it can flag automation unlike anything in our
zoo, which is the point. Missing features (NaN) are filled with the human
median, plus indicator columns saying which were missing, because Isolation
Forest can't take NaN. Higher score = less like the humans it was trained on.

Leakage guard: when the score is used as a classifier feature, training humans
must be scored by a forest that didn't see them (`cross_fit`); otherwise every
training human looks perfectly normal and the classifier learns a shortcut.
"""
from __future__ import annotations

import numpy as np
from sklearn.ensemble import IsolationForest
from sklearn.impute import SimpleImputer
from sklearn.model_selection import KFold
from sklearn.pipeline import make_pipeline

from .features import vector

ANOMALY = "anomaly"


class Anomaly:
    def __init__(self, names: list[str], seed: int = 7):
        self.names = names
        self.seed = seed
        self.pipe = None

    def fit(self, human_rows: list[dict]) -> Anomaly:
        X = np.array([vector(r["f"], self.names) for r in human_rows])
        keep = [i for i in range(X.shape[1]) if not np.all(np.isnan(X[:, i]))]
        self.names = [self.names[i] for i in keep]
        X = X[:, keep]
        self.pipe = make_pipeline(SimpleImputer(strategy="median", add_indicator=True),
                                  IsolationForest(n_estimators=200, random_state=self.seed))
        self.pipe.fit(X)
        return self

    def score_f(self, fs: list[dict]) -> np.ndarray:
        if not fs:
            return np.zeros(0)
        X = np.array([vector(f, self.names) for f in fs])
        return -self.pipe.score_samples(X)          # higher = more anomalous

    def score(self, rows: list[dict]) -> np.ndarray:
        return self.score_f([r["f"] for r in rows])


def with_anomaly(rows: list[dict], scores) -> list[dict]:
    """Copies of rows with the anomaly score added as a feature."""
    return [{**r, "f": {**r["f"], ANOMALY: float(s)}} for r, s in zip(rows, scores)]


def cross_fit(train: list[dict], test: list[dict], names: list[str], folds: int = 5, seed: int = 7):
    """Anomaly scores for train and test rows without leakage.

    Training humans are scored by forests fitted on the other training humans;
    training attackers and all test rows by a forest fitted on all training humans.
    Returns (train rows with scores, test rows with scores, the full forest).
    """
    humans = [i for i, r in enumerate(train) if r["family"] == "human"]
    if len(humans) < 2:
        return None
    full = Anomaly(names, seed).fit([train[i] for i in humans])
    scores = full.score(train)
    k = min(folds, len(humans))
    for tr, te in KFold(k, shuffle=True, random_state=seed).split(humans):
        part = Anomaly(names, seed).fit([train[humans[i]] for i in tr])
        held = [humans[i] for i in te]
        scores[held] = part.score([train[i] for i in held])
    return with_anomaly(train, scores), with_anomaly(test, full.score(test)), full
