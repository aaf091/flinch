"""Honest metrics: catch rate at a fixed human false-positive rate, per held-out attacker family."""
from __future__ import annotations

import random

import numpy as np

from detector.features import extract
from detector.train import catch_rates, held_out_family_eval, training_features
from tests.helpers import game_events


def test_catch_rate_respects_the_false_positive_budget():
    humans = np.linspace(0, 0.99, 1000)          # 1000 humans, scores 0..0.99
    attack = np.array([0.985, 0.995, 0.5, 0.2])
    r = catch_rates(humans, attack, (0.001, 0.01))
    # 0.1% of 1000 = 1 human may be flagged: threshold is the 2nd highest human (~0.989).
    assert r[0.001] == 0.25
    # 1% = 10 humans: threshold ~0.980, so two attackers clear it.
    assert r[0.01] == 0.5


def test_tiny_human_sample_never_flags_humans():
    r = catch_rates(np.array([0.1, 0.2, 0.3]), np.array([0.25, 0.35]), (0.001,))
    assert r[0.001] == 0.5  # threshold = highest human score, 0 humans flagged


def test_each_family_is_scored_by_a_model_that_never_saw_it():
    rng = random.Random(3)
    rows = []
    for _ in range(8):
        rows.append({"family": "human", "label": "human", "f": extract(game_events(20, rng), {})})
        naive = [e for e in game_events(20, rng) if e[1] != "mm"]
        rows.append({"family": "naive", "label": "script", "f": extract(naive, {})})
    results = held_out_family_eval(rows, training_features())
    # Only one attacker family: holding it out leaves nothing to train on, and we say so.
    assert results == [{"family": "naive", "n": 8, "n_humans": 8, "rates": None,
                        "note": "no other attacker family to train on"}]
