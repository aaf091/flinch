"""Plain-English reasons: every model feature has a template, and they read well."""
from __future__ import annotations

import math
import random
from string import Formatter

from audit.reasons import TEMPLATES, explain, sentence
from detector.features import FEATURES, extract
from detector.score import Scorer
from detector.train import training_features
from tests.audit_fixtures import BOT_FP, session, train_model


def test_every_model_feature_has_a_high_and_low_template():
    names = training_features()
    assert set(names) <= set(TEMPLATES), sorted(set(names) - set(TEMPLATES))
    for feat in names:
        high, low = TEMPLATES[feat]
        assert high and low and high != low, feat


def test_templates_are_plain_short_sentences():
    f = {n: 0.42 for n in [*FEATURES, "anomaly"]}
    for feat, pair in TEMPLATES.items():
        for t, side in zip(pair, ("high", "low")):
            prose = "".join(literal for literal, *_ in Formatter().parse(t))
            assert "—" not in prose and "_" not in prose, (feat, t)  # no em dashes or raw feature names
            for _, field, _, _ in Formatter().parse(t):
                assert field is None or field in FEATURES, (feat, field)
            s = sentence(feat, side, f)
            assert (s[0].isupper() or s[0].isdigit()) and not s.endswith("."), (feat, s)
            assert len(s) <= 110, (feat, s)


def test_every_template_fills_from_feature_values():
    f = {n: 0.42 for n in [*FEATURES, "anomaly"]}
    for feat in TEMPLATES:
        for side in ("high", "low"):
            s = sentence(feat, side, f)
            assert s and "{" not in s and "nan" not in s.lower(), (feat, side, s)


def test_missing_features_are_never_explained():
    f = {n: math.nan for n in FEATURES}
    assert all(sentence(feat, side, f) is None for feat in TEMPLATES for side in ("high", "low"))


def test_cold_start_reasons_describe_a_teleporting_bot(tmp_path):
    f = extract(session("naive", random.Random(1)), BOT_FP)
    reasons = explain(f, flagged=True, scorer=Scorer(tmp_path / "none.joblib"))
    assert 1 <= len(reasons) <= 3
    assert any("no pointer movement" in r for r in reasons), reasons


def test_model_reasons_come_from_feature_contributions(tmp_path):
    path = tmp_path / "model.joblib"
    train_model(path)
    scorer = Scorer(path)
    bot = explain(extract(session("llm-teleport", random.Random(2)), BOT_FP), flagged=True, scorer=scorer)
    human = explain(extract(session("human", random.Random(3)), {}), flagged=False, scorer=scorer)
    assert 1 <= len(bot) <= 3 and len(human) <= 3
    assert not set(bot) & set(human)
