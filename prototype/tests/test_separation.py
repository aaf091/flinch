"""One customer can never read, change or add to another customer's sessions."""
from __future__ import annotations

import re
from pathlib import Path

from tests.helpers import bearer, game_events, ingest, new_sid

ROOT = Path(__file__).resolve().parent.parent


def _seed(client, accounts) -> dict[str, list[str]]:
    sids = {}
    for cid in ("acme", "beta"):
        a = accounts[cid]
        sids[cid] = [new_sid() for _ in range(3)]
        for sid in sids[cid]:
            assert ingest(client, a["pk"], sid, game_events(2), a["origin"]).status_code == 204
    return sids


def test_listing_only_shows_your_own_sessions(client, accounts):
    sids = _seed(client, accounts)
    for me, other in (("acme", "beta"), ("beta", "acme")):
        listed = {r["sid"] for r in client.get("/v0/sessions", headers=bearer(accounts[me]["sk"])).json()}
        assert listed == set(sids[me]) and not listed & set(sids[other])


def test_reading_someone_elses_session_looks_like_it_does_not_exist(client, accounts):
    sids = _seed(client, accounts)
    theirs = client.get(f"/v0/sessions/{sids['beta'][0]}", headers=bearer(accounts["acme"]["sk"]))
    missing = client.get(f"/v0/sessions/{new_sid()}", headers=bearer(accounts["acme"]["sk"]))
    assert theirs.status_code == missing.status_code == 404 and theirs.json() == missing.json()
    assert client.get(f"/v0/sessions/{sids['acme'][0]}", headers=bearer(accounts["acme"]["sk"])).status_code == 200


def test_summary_counts_only_your_sessions(client, accounts):
    _seed(client, accounts)
    ingest(client, accounts["beta"]["pk"], new_sid(), game_events(2), accounts["beta"]["origin"])
    a = client.get("/v0/summary", headers=bearer(accounts["acme"]["sk"])).json()
    b = client.get("/v0/summary", headers=bearer(accounts["beta"]["sk"])).json()
    assert (a["customer"], a["sessions"]) == ("acme", 3) and (b["customer"], b["sessions"]) == ("beta", 4)


def test_you_cannot_add_events_to_someone_elses_session(client, app, accounts):
    sids = _seed(client, accounts)
    victim = sids["beta"][0]
    before = app.state.store.session("beta", victim)["n_events"]
    r = ingest(client, accounts["acme"]["pk"], victim, game_events(2), accounts["acme"]["origin"])
    assert r.status_code == 403
    assert app.state.store.session("beta", victim)["n_events"] == before


def test_a_key_only_works_from_its_own_customers_origins(client, accounts):
    r = ingest(client, accounts["beta"]["pk"], new_sid(), game_events(1), accounts["acme"]["origin"])
    assert r.status_code == 403


def test_store_reads_are_scoped_by_customer(app, client, accounts):
    sids = _seed(client, accounts)
    store = app.state.store
    assert store.session("acme", sids["beta"][0]) is None
    assert store.session("beta", sids["beta"][0]) is not None
    assert all(s["customer_id"] == "acme" for s in store.sessions("acme", 0, 1e12))
    assert not store.relabel("acme", sids["beta"][0], "agent")


def test_every_customer_facing_query_filters_by_customer():
    """Static check: the SQL behind customer reads always names customer_id."""
    src = (ROOT / "server" / "store.py").read_text()
    for name in ("session", "sessions", "recent", "relabel"):
        body = re.search(rf"    def {name}\(self, customer_id: str.*?(?=\n    def |\Z)", src, re.S)
        assert body, f"{name} must take customer_id first"
        assert "customer_id=?" in body.group(0), name
    app_src = (ROOT / "server" / "app.py").read_text()
    assert "_internal_session" not in app_src and "audit_sessions" not in app_src
