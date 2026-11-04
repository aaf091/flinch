"""Weak supervision: the cold-start rules as labeling functions, and two label models.

Each rule in detector.score.RULES becomes a labeling function that votes for
its class (script, agent or human) or abstains. Two ways to combine the votes:

  majority vote   the class with the most votes; ties and no votes abstain
  latent class    a small naive-Bayes latent-class model fitted with EM
                  (Dawid-Skene for one-class voters): it learns how often each
                  rule fires for each true class from how the rules agree, with
                  no labels, so trustworthy rules end up weighing more

Honest limits: the rules were written against our own zoo, so their accuracy
on zoo sessions is optimistic, and there is no real-world ground truth to check
them on yet. Weak labels are an experiment in detector.evaluate, never part of
the headline model.
"""
from __future__ import annotations

import numpy as np

from .score import RULES

CLASSES = ["human", "script", "agent"]
ABSTAIN = -1


def votes(fs: list[dict]) -> np.ndarray:
    """(sessions x rules) matrix: 1 where a rule fired, 0 where it abstained."""
    return np.array([[int(r.fires(f)) for r in RULES] for f in fs], dtype=int).reshape(len(fs), len(RULES))


RULE_CLASS = np.array([CLASSES.index(r.cls) for r in RULES])


def majority(V: np.ndarray) -> np.ndarray:
    """Class index per session, or ABSTAIN."""
    out = np.full(len(V), ABSTAIN)
    for i, row in enumerate(V):
        counts = np.bincount(RULE_CLASS[row == 1], minlength=len(CLASSES))
        if counts.max() > 0 and (counts == counts.max()).sum() == 1:
            out[i] = int(counts.argmax())
    return out


class LatentClass:
    """P(rule j fires | true class k) and class priors, fitted by EM on unlabeled votes."""

    def __init__(self, iters: int = 100, smooth: float = 1.0):
        self.iters, self.smooth = iters, smooth
        self.prior = np.full(len(CLASSES), 1 / len(CLASSES))
        self.theta = None

    def fit(self, V: np.ndarray) -> LatentClass:
        n, J = V.shape
        K = len(CLASSES)
        # Start from majority vote (abstains spread evenly), so classes keep their meaning.
        mv = majority(V)
        post = np.full((n, K), 1 / K)
        post[mv >= 0] = 0
        post[mv >= 0, mv[mv >= 0]] = 1
        for _ in range(self.iters):
            self.prior = (post.sum(0) + self.smooth) / (n + K * self.smooth)
            self.theta = (post.T @ V + self.smooth) / (post.sum(0)[:, None] + 2 * self.smooth)   # K x J
            new = self.posterior(V)
            if np.allclose(new, post, atol=1e-6):
                break
            post = new
        return self

    def posterior(self, V: np.ndarray) -> np.ndarray:
        logp = np.log(self.prior)[None, :] + V @ np.log(self.theta).T + (1 - V) @ np.log(1 - self.theta).T
        logp -= logp.max(1, keepdims=True)
        p = np.exp(logp)
        return p / p.sum(1, keepdims=True)

    def predict(self, V: np.ndarray, min_conf: float = 0.0) -> np.ndarray:
        p = self.posterior(V)
        out = p.argmax(1)
        out[(p.max(1) < min_conf) | (V.sum(1) == 0)] = ABSTAIN
        return out


def rule_report(fs: list[dict], labels: list[str]) -> list[dict]:
    """Per rule: how often it fires, and how often it's right when it does (on labeled sessions).
    'Right' is judged bot-versus-human, since script and agent rules overlap by design."""
    V = votes(fs)
    bot = np.array([lab != "human" for lab in labels])
    out = []
    for j, r in enumerate(RULES):
        fired = V[:, j] == 1
        says_bot = r.cls != "human"
        right = (bot[fired] == says_bot).mean() if fired.any() else float("nan")
        out.append({"rule": r.reason, "class": r.cls, "coverage": float(fired.mean()) if len(V) else 0.0,
                    "fired": int(fired.sum()), "accuracy": float(right)})
    return out


def model_report(fs: list[dict], labels: list[str], unlabeled: list[dict] | None = None) -> list[dict]:
    """Coverage and accuracy of both label models on labeled sessions (3-class and bot-vs-human).
    The latent-class model is fitted on labeled plus unlabeled votes, without using the labels."""
    V = votes(fs)
    y = np.array([CLASSES.index(lab) for lab in labels])
    fitV = np.vstack([V, votes(unlabeled)]) if unlabeled else V
    preds = {"majority vote": majority(V), "latent class": LatentClass().fit(fitV).predict(V)}
    out = []
    for name, p in preds.items():
        covered = p >= 0
        out.append({"model": name, "coverage": float(covered.mean()) if len(p) else 0.0,
                    "accuracy": float((p[covered] == y[covered]).mean()) if covered.any() else float("nan"),
                    "bot_vs_human": float(((p[covered] != 0) == (y[covered] != 0)).mean())
                    if covered.any() else float("nan")})
    return out
