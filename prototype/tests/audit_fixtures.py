"""Fixture audits for the report tests: one red-team audit and one shadow audit.

Everything is seeded (including session ids), so the report structure is stable.
"""
from __future__ import annotations

import itertools
import random
from datetime import date, datetime, time, timedelta

import joblib

import server.store as store_mod
from audit.manage import create
from audit.models import Audit
from detector.features import extract
from detector.train import baseline, calibrate, fit, present, training_features
from server.store import Store

BOT_FP = {"webdriver": True, "plugins": 0, "headless_ua": True}


def session(kind: str, rng: random.Random, rounds: int = 20) -> list:
    """Game events for one session of a given attacker kind (or a human)."""
    reaction = {"human": (420, 90), "humanized": (380, 60), "naive": (50, 2),
                "llm-teleport": (2600, 400), "llm-smooth": (2400, 300)}[kind]
    moves = {"human": "curve", "humanized": "curve", "naive": "none",
             "llm-teleport": "none", "llm-smooth": "line"}[kind]
    ev, t, hits = [[0.0, "ge", "game_start", {"rounds": rounds}, 1]], 100.0, 0
    x, y = 300.0, 300.0
    for i in range(rounds):
        ev.append([t, "ge", "target_spawn", {"round": i}, 1])
        tx, ty = rng.uniform(150, 1100), rng.uniform(150, 650)
        rt = max(30.0, rng.gauss(*reaction))
        if moves != "none":
            steps = 14
            bend = rng.uniform(-60, 60) if moves == "curve" else 0.0
            for k in range(1, steps + 1):
                u = k / steps
                wob = rng.gauss(0, 2.0) if moves == "curve" else 0.0
                ev.append([t + rt * u * 0.9, "mm", x + (tx - x) * u + bend * u * (1 - u) * 4 + wob,
                           y + (ty - y) * u + wob, 1])
        ev.append([t + rt, "md", tx, ty, 1])
        ev.append([t + rt + rng.uniform(60, 120), "mu", tx, ty, 1])
        if i == 7:  # the live challenge
            failed = kind.startswith("llm") or kind == "naive"
            ev.append([t + rt + 300, "ge", "challenge_fail" if failed else "challenge_pass",
                       {"ms": 3000 if failed else rng.uniform(600, 1100)}, 1])
        hits += 1
        x, y, t = tx, ty, t + rt + rng.uniform(500, 900)
    ev.append([t, "ge", "game_end", {"hits": hits, "rounds": rounds}, 1])
    return ev


def _ts(day: date, hour: int) -> float:
    return datetime.combine(day, time(hour=hour)).timestamp()


def deterministic_ids(monkeypatch) -> None:
    counter = itertools.count(1)

    class _U:
        def __init__(self, n: int):
            self.hex = f"{n:012x}" + "0" * 20

    monkeypatch.setattr(store_mod.uuid, "uuid4", lambda: _U(next(counter)))


def _add(store: Store, kind: str, rng: random.Random, created: float, *, customer_id: str, source: str,
         audit_id: str | None = None) -> str:
    labeled = source != "live"
    label = ("human" if kind == "human" else "agent" if kind.startswith("llm") else "script") if labeled else None
    sid = store.new_session(customer_id, source, "game", label, None if kind == "human" or not labeled else kind,
                            {} if kind == "human" else BOT_FP, "203.0.113.7", audit_id=audit_id)
    store.add_batch(sid, session(kind, rng))
    store.w("UPDATE sessions SET created=? WHERE sid=?", (created, sid))
    return sid


ACME_ORIGIN = "https://play.acme.test"
RED_TEAM = Audit(id="acme-rt-1", customer="Acme Games", type="red_team", start=date(2026, 10, 5),
                 end=date(2026, 10, 6), scope_ref="scopes/acme-rt-1.signed.json")
SHADOW = Audit(id="acme-shadow-1", customer="Acme Games", customer_id="acme", type="shadow",
               start=date(2026, 10, 1), end=date(2026, 10, 12))


def train_model(path) -> None:
    """A small calibrated model from labeled sessions outside any audit."""
    rng = random.Random(11)
    rows = []
    for kind, n in (("human", 20), ("naive", 6), ("humanized", 6), ("llm-teleport", 6), ("llm-smooth", 6)):
        for _ in range(n):
            label = "human" if kind == "human" else "agent" if kind.startswith("llm") else "script"
            fp = {} if kind == "human" else BOT_FP
            rows.append({"family": kind, "label": label, "f": extract(session(kind, rng), fp)})
    names = present(rows, training_features(behavior_only=True))
    clf = fit(rows, names)
    joblib.dump({"model": clf, "features": names, "classes": list(clf.classes_),
                 "baseline": baseline(rows, names), "calibration": calibrate(rows, names)}, path)


def build_red_team(store: Store) -> str:
    create(store, RED_TEAM)
    rng = random.Random(5)
    for i, kind in enumerate(["naive"] * 4 + ["humanized"] * 4 + ["llm-teleport"] * 3 + ["llm-smooth"] * 3):
        _add(store, kind, rng, _ts(RED_TEAM.start, 9 + i % 8), customer_id="flinch-lab", source="redteam",
             audit_id=RED_TEAM.id)
    return RED_TEAM.id


def build_shadow(store: Store) -> str:
    """Unlabeled traffic over 12 days, mostly human, then aged past retention and purged."""
    store.create_customer("acme", "Acme Games", [ACME_ORIGIN], tz="America/New_York")
    create(store, SHADOW)
    rng = random.Random(9)
    kinds = ["human"] * 30 + ["naive"] * 5 + ["llm-teleport"] * 3
    rng.shuffle(kinds)
    for i, kind in enumerate(kinds):
        _add(store, kind, rng, _ts(SHADOW.start + timedelta(days=i % 12), 10 + i % 9), customer_id="acme",
             source="live")
    store.purge(now=_ts(SHADOW.end, 0) + 30 * 86400)
    return SHADOW.id
