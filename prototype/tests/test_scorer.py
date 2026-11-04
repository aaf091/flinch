"""Scoring happens outside the request path: reads return saved scores, the scorer keeps them fresh."""
from __future__ import annotations

import time

from server import scorer
from tests.helpers import bearer, game_events, ingest, new_sid


def test_reads_never_score_and_ingest_never_scores(client, app, accounts, monkeypatch):
    a, sid = accounts["acme"], new_sid()
    monkeypatch.setattr(app.state.store, "score", lambda s: (_ for _ in ()).throw(AssertionError("scored inline")))
    assert ingest(client, a["pk"], sid, game_events(3), a["origin"]).status_code == 204
    row = client.get(f"/v0/sessions/{sid}", headers=bearer(a["sk"])).json()
    assert row["verdict"] is None and row["scored_at"] is None                   # pending, not computed now
    assert client.get("/v0/summary", headers=bearer(a["sk"])).json()["pending"] == 1


def test_scorer_saves_scores_and_only_rescores_what_changed(client, app, accounts):
    store, a = app.state.store, accounts["acme"]
    sids = [new_sid() for _ in range(3)]
    for sid in sids:
        ingest(client, a["pk"], sid, game_events(3), a["origin"])
    assert store.score_stale() == 3 and store.score_stale() == 0
    row = client.get(f"/v0/sessions/{sids[0]}", headers=bearer(a["sk"])).json()
    assert row["verdict"] in ("human", "script", "agent") and row["scored_at"]
    time.sleep(0.01)
    ingest(client, a["pk"], sids[1], [[99999.0, "mm", 1, 1, 1]], a["origin"])
    assert store.stale() == [sids[1]]


def test_scorer_process_scores_in_the_background(cfg, accounts, app, client):
    a, sid = accounts["acme"], new_sid()
    ingest(client, a["pk"], sid, game_events(3), a["origin"])
    proc, stop = scorer.start(cfg)
    try:
        deadline = time.time() + 20
        while time.time() < deadline and not app.state.store.session("acme", sid)["scored_at"]:
            time.sleep(0.1)
        assert app.state.store.session("acme", sid)["scored_at"]
    finally:
        stop.set()
        proc.join(5)
    assert not proc.is_alive()
