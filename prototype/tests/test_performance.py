"""Features are cached per session, extraction is linear, and ingest never loads a session's events."""
from __future__ import annotations

import random
import time

import server.store as store_mod
from detector.features import extract
from tests.helpers import game_events, ingest, new_sid


def test_features_are_cached_until_new_events_arrive(client, accounts, monkeypatch):
    calls = []
    monkeypatch.setattr(store_mod, "extract", lambda ev, fp: calls.append(len(ev)) or extract(ev, fp))
    lab, sid = accounts["flinch-lab"], new_sid()
    ingest(client, lab["pk"], sid, game_events(3), lab["origin"])
    for _ in range(5):  # repeated dashboard polls
        client.get("/api/sessions", headers={"X-Flinch-Key": accounts["admin"]})
    assert len(calls) == 1
    ingest(client, lab["pk"], sid, [[99999.0, "mm", 5, 5, 1]], lab["origin"])
    client.get("/api/sessions", headers={"X-Flinch-Key": accounts["admin"]})
    assert len(calls) == 2 and calls[-1] == calls[0] + 1  # recomputed once, with the new event


def test_caches_are_bounded(app):
    store = app.state.store
    for i in range(store_mod.CACHE_SESSIONS + 50):
        store._events.put(f"s{i}", (0, []))
    assert len(store._events) == store_mod.CACHE_SESSIONS


def _time(events) -> float:
    best = float("inf")
    for _ in range(3):
        t0 = time.perf_counter()
        extract(events, {})
        best = min(best, time.perf_counter() - t0)
    return best


def test_extraction_is_linear_in_session_length():
    small, big = game_events(100, random.Random(1)), game_events(1600, random.Random(1))
    ratio = _time(big) / _time(small)
    # 16x the events: linear (with a sort) is ~16-20x; quadratic would be ~256x.
    assert ratio < 50, ratio
