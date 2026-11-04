"""The evaluation harness: grouped held-out humans, unseen families, honest intervals and 'not measurable'."""
from __future__ import annotations

import random
import xml.etree.ElementTree as ET
from datetime import date

import joblib
import numpy as np
import pytest

from audit.reasons import explain
from detector import evaluate as ev
from detector.anomaly import Anomaly, cross_fit
from detector.features import extract
from detector.labeling import ABSTAIN, LatentClass, majority, model_report, votes
from detector.score import RULES, Scorer
from detector.train import build_bundle, present, training_features
from tests.audit_fixtures import BOT_FP, session

FAMILIES = {"naive": 12, "humanized": 12, "llm-teleport": 10, "llm-smooth": 10}


def rows(n_groups: int = 40, per_group: int = 3, seed: int = 1) -> list[dict]:
    rng = random.Random(seed)
    out = []
    for g in range(n_groups):
        for k in range(per_group):
            out.append({"sid": f"h{g}-{k}", "env": "game", "label": "human", "family": "human", "group": f"g{g}",
                        "f": extract(session("human", rng), {})})
    for fam, n in FAMILIES.items():
        label = "agent" if fam.startswith("llm") else "script"
        for i in range(n):
            out.append({"sid": f"{fam}{i}", "env": "game", "label": label, "family": fam, "group": f"{fam}{i}",
                        "f": extract(session(fam, rng), BOT_FP)})
    return out


@pytest.fixture(scope="module")
def data():
    r = rows()
    return r, present(r, training_features(behavior_only=True))


@pytest.fixture(scope="module")
def llm_result(data):
    r, names = data
    return ev.evaluate_family(r, "llm-teleport", names, [], folds=4)


def test_held_out_humans_never_share_a_source_with_training_humans(data, monkeypatch):
    r, names = data
    seen = []

    def spy(train, test, names, pool):
        tr = {x["group"] for x in train if x["family"] == "human"}
        te = {x["group"] for x in test if x["family"] == "human"}
        seen.append(tr & te)
        assert not any(x["family"] == "llm-teleport" for x in train)        # the family is never trained on
        return np.zeros(len(test)), None

    monkeypatch.setitem(ev.METHOD_FNS, "rules", spy)
    ev.evaluate_family(r, "llm-teleport", names, [], folds=4)
    assert len(seen) == 4 and all(not s for s in seen)


def test_every_method_produces_out_of_fold_scores(llm_result):
    for m in ["rules", "anomaly", "boosting", "boosting + anomaly"]:
        res = llm_result.methods[m]
        assert res.note is None and not np.isnan(res.human).any() and len(res.attack) == FAMILIES["llm-teleport"]
    assert llm_result.methods["boosting + weak labels"].note == "no unlabeled sessions to label"


def test_catch_rate_has_a_bootstrap_interval_and_honest_limits(llm_result):
    res = llm_result.methods["boosting"]
    one = ev.catch_with_ci(res, 0.01, boot=300)                 # 120 humans: 1% is measurable
    assert one.value is not None and one.lo <= one.value <= one.hi
    tenth = ev.catch_with_ci(res, 0.001, boot=300)              # 0.1% needs 1000 humans
    assert tenth.value is None and "not measurable with 120 human sessions (needs 1000)" == tenth.note
    assert ev.catch_with_ci(res, 0.01, boot=300).value == one.value   # same seed, same answer


def test_too_few_human_sources_is_not_measurable(data):
    r, names = data
    humans = [{**x, "group": "same"} for x in r if x["family"] == "human"]
    one_source = [x for x in r if x["family"] != "human"] + humans
    res = ev.evaluate_family(one_source, "naive", names, [])
    assert res.note.startswith("not measurable") and not res.methods


def test_threshold_respects_the_false_positive_budget():
    humans = np.linspace(0, 0.99, 1000)
    assert np.mean(humans > ev.threshold(humans, 0.01)) <= 0.01
    assert np.mean(humans > ev.threshold(humans, 0.001)) <= 0.001


def test_anomaly_cross_fit_scores_training_humans_as_if_unseen(data):
    r, names = data
    train, test = r[:90] + r[120:], r[90:120]                       # test: 30 held-out humans
    tr, te, full = cross_fit(train, test, names, folds=4)
    in_sample = full.score([x for x in train if x["family"] == "human"])
    crossed = np.array([x["f"]["anomaly"] for x in tr if x["family"] == "human"])
    held_out = np.array([x["f"]["anomaly"] for x in te])
    assert crossed.mean() > in_sample.mean()                      # in-sample scores flatter the humans
    assert abs(crossed.mean() - held_out.mean()) < abs(in_sample.mean() - held_out.mean())


def test_anomaly_trained_on_humans_scores_bots_higher(data):
    r, names = data
    a = Anomaly(names).fit([x for x in r if x["family"] == "human"][:60])
    h = a.score([x for x in r if x["family"] == "human"][60:])
    b = a.score([x for x in r if x["family"] == "naive"])
    assert np.median(b) > np.median(h)


def test_label_models(data):
    r, _ = data
    V = votes([x["f"] for x in r])
    assert V.shape == (len(r), len(RULES))
    tie = np.zeros((1, len(RULES)), dtype=int)
    tie[0, [i for i, x in enumerate(RULES) if x.cls == "human"][0]] = 1
    tie[0, [i for i, x in enumerate(RULES) if x.cls == "script"][0]] = 1
    assert majority(tie)[0] == ABSTAIN and majority(np.zeros_like(tie))[0] == ABSTAIN
    pred = LatentClass().fit(V).predict(V)
    assert set(pred) <= {ABSTAIN, 0, 1, 2}
    rep = {m["model"]: m for m in model_report([x["f"] for x in r], [x["label"] for x in r])}
    assert set(rep) == {"majority vote", "latent class"} and 0 < rep["majority vote"]["coverage"] <= 1


def test_roc_svg_and_report(data, tmp_path):
    r, _ = data
    runs = ev.run(r, [], folds=3)
    path = ev.report(r, [], runs, boot=100, out_dir=tmp_path, day=date(2026, 11, 5))
    text = path.read_text()
    assert path.name == "eval-2026-11-05.md" and "—" not in text
    assert "not measurable with 120 human sessions (needs 1000)" in text
    assert "## Catch rate on held-out families: behavior only" in text and "with browser flags" in text
    svgs = sorted((tmp_path / "eval-2026-11-05").glob("*.svg"))
    assert len(svgs) == 2 * len(FAMILIES)
    root = ET.fromstring(svgs[0].read_text())
    assert root.tag.endswith("svg") and len(root.findall("{http://www.w3.org/2000/svg}polyline")) == 4
    assert all(f"({svg.parent.name}/{svg.name})" in text for svg in svgs)


def test_saved_model_carries_anomaly_and_thresholds_audits_use(data, tmp_path):
    r, names = data
    bundle = build_bundle(r, names, use_anomaly=True, folds=4)
    cal = bundle["calibration"]
    assert bundle["anomaly"] is not None and "anomaly" in bundle["features"]
    assert cal["n_humans"] == 120 and cal["n_groups"] == 40 and set(cal["thresholds"]) == {0.001, 0.005, 0.01}
    joblib.dump(bundle, tmp_path / "model.joblib")
    scorer = Scorer(tmp_path / "model.joblib")
    bot = extract(session("llm-teleport", random.Random(9)), BOT_FP)
    assert "anomaly" in scorer.prepare(bot)
    assert scorer.score_features(bot, 100)["source"] == "model"
    assert len(explain(bot, flagged=True, scorer=scorer)) <= 3
