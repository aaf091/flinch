"""Issue 5: features that don't exist in an app are missing (NaN), never 0, and transfer is reported apart."""
from __future__ import annotations

import math
import random

from detector.features import extract
from detector.train import held_out_family_eval, present, training_features
from tests.helpers import game_events, quiz_events

GAME_ONLY = ["rt_mean", "rt_min", "rt_cv", "decoy_click_frac"]
QUIZ_ONLY = ["think_mean", "think_cv", "dwell_mean", "flight_mean"]


def test_app_specific_features_are_missing_not_zero():
    game, quiz = extract(game_events(5), {}), extract(quiz_events(), {})
    for n in GAME_ONLY:
        assert math.isnan(quiz[n]) and not math.isnan(game[n]), n
    for n in QUIZ_ONLY:
        assert math.isnan(game[n]) and not math.isnan(quiz[n]), n


def _rows(env: str, n: int, seed: int) -> list[dict]:
    rng = random.Random(seed)
    rows = []
    for i in range(n):
        for fam, label in (("human", "human"), ("naive", "script"), ("humanized", "script")):
            ev = game_events(20, rng) if env == "game" else quiz_events(rng)
            if fam == "naive":  # teleport clicks: drop all pointer moves
                ev = [e for e in ev if e[1] != "mm"]
            rows.append({"sid": f"{env}{fam}{i}", "env": env, "label": label, "family": fam, "f": extract(ev, {})})
    return rows


def test_transfer_uses_only_shared_features_and_test_app_humans():
    game, quiz = _rows("game", 6, 1), _rows("quiz", 6, 2)
    names = training_features()
    shared = set(present(game, names)) & set(present(quiz, names))
    assert not shared & set(GAME_ONLY + QUIZ_ONLY)
    results = held_out_family_eval(game, [n for n in names if n in shared], test_rows=quiz)
    assert {r["family"] for r in results} == {"naive", "humanized"}
    assert all(r["n_humans"] == 6 for r in results)  # thresholds come from the quiz's humans
