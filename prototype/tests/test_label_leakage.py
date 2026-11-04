"""Issue 1: every session type plays the same length, and length never reaches the model."""
from __future__ import annotations

import math
import re
from pathlib import Path

from detector.features import VOLUME_FEATURES, extract
from detector.train import training_features
from tests.helpers import game_events

ROOT = Path(__file__).resolve().parent.parent


def test_game_rounds_are_fixed_for_everyone():
    html = (ROOT / "envs" / "game.html").read_text()
    assert re.search(r"const ROUNDS = 20;", html)
    # The only URL parameters a page reads are label, key and risk: nothing can change the length.
    for page in ("game.html", "quiz.html"):
        params = set(re.findall(r'params\.get\("(\w+)"\)', (ROOT / "envs" / page).read_text()))
        assert params <= {"label", "key", "risk"}, (page, params)


def test_zoo_never_overrides_session_length():
    for py in (ROOT / "zoo").glob("*.py"):
        assert "rounds" not in py.read_text().lower(), py.name


def test_training_never_sees_length_or_counts():
    for behavior_only in (False, True):
        names = training_features(behavior_only)
        assert not set(VOLUME_FEATURES) & set(names)


def test_round_count_does_not_change_training_vector():
    # 20 vs 40 rounds, the 2x gap the old zoo had. Only the first and last
    # rounds differ (edge effects), so values match to within a few percent.
    short, long = extract(game_events(20), {}), extract(game_events(40), {})
    assert short["n_clicks"] != long["n_clicks"]  # the raw counts do differ...
    for n in training_features():  # ...but nothing the model trains on does
        a, b = short[n], long[n]
        assert (math.isnan(a) and math.isnan(b)) or math.isclose(a, b, rel_tol=0.05, abs_tol=1e-4), n
