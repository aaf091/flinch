"""Public-key ingest, Origin checks and secret-key reads."""
from __future__ import annotations

from fastapi.testclient import TestClient

from server.app import RateLimiter, create_app
from server.customers import norm_origin
from server.store import hash_key
from tests.helpers import bearer, game_events, ingest, new_sid

MOVE = [[1.0, "mm", 10, 20, 1]]


def test_ingest_with_public_key_from_an_allowed_origin(client, accounts):
    a = accounts["acme"]
    r = ingest(client, a["pk"], new_sid(), game_events(3), a["origin"], env="lobby", fp={"webdriver": False})
    assert r.status_code == 204
    rows = client.get("/v0/sessions", headers=bearer(a["sk"])).json()
    assert len(rows) == 1 and rows[0]["env"] == "lobby" and rows[0]["n_events"] == len(game_events(3))


def test_ingest_is_refused_from_other_origins(client, accounts):
    a = accounts["acme"]
    for origin in ("https://evil.example", "https://play.acme.test.evil.example", "http://play.acme.test", "null",
                   None):
        assert ingest(client, a["pk"], new_sid(), MOVE, origin).status_code == 403, origin


def test_unknown_or_wrong_kind_of_key_is_refused(client, accounts):
    a = accounts["acme"]
    assert ingest(client, "pk_nope", new_sid(), MOVE, a["origin"]).status_code == 401
    assert ingest(client, a["sk"], new_sid(), MOVE, a["origin"]).status_code == 401     # sk can't ingest
    assert client.get("/v0/sessions", headers=bearer(a["pk"])).status_code == 401      # pk can't read
    assert client.get("/v0/sessions").status_code == 401


def test_keys_are_stored_only_as_hashes(app, accounts):
    dump = repr(app.state.store.q("SELECT * FROM customers"))
    for cid in ("acme", "beta"):
        for k in ("pk", "sk"):
            raw = accounts[cid][k]
            assert raw not in dump and hash_key(raw) in dump


def test_rotated_keys_replace_the_old_ones(client, app, accounts):
    a = accounts["acme"]
    pk, sk = app.state.store.rotate_keys("acme")
    assert ingest(client, a["pk"], new_sid(), MOVE, a["origin"]).status_code == 401
    assert client.get("/v0/sessions", headers=bearer(a["sk"])).status_code == 401
    assert ingest(client, pk, new_sid(), MOVE, a["origin"]).status_code == 204
    assert client.get("/v0/sessions", headers=bearer(sk)).status_code == 200


def test_labels_only_count_for_our_lab(client, app, accounts):
    sid_live, sid_lab = new_sid(), new_sid()
    ingest(client, accounts["acme"]["pk"], sid_live, MOVE, accounts["acme"]["origin"], label="human")
    ingest(client, accounts["flinch-lab"]["pk"], sid_lab, MOVE, accounts["flinch-lab"]["origin"], label="human")
    store = app.state.store
    live, lab = store.session("acme", sid_live), store.session("flinch-lab", sid_lab)
    assert (live["label"], live["source"]) == (None, "live")
    assert (lab["label"], lab["source"]) == ("human", "lab")


def test_malformed_batches(client, accounts):
    a = accounts["acme"]
    bad = client.post("/v0/ingest", content="not json", headers={"Origin": a["origin"]})
    assert bad.status_code == 400
    assert ingest(client, a["pk"], "x", MOVE, a["origin"]).status_code == 400            # bad session id
    sid = new_sid()
    events = [[1.0, "mm", 1, 2, 1], [2.0, "mm", "x", 2, 1], [3.0, "kd", "Enter", 0, 1], [4.0, "ge", "x", "no", 1],
              "junk", [5.0, "zz", 0, 0, 1], [6.0, "tm", 5, 5, 1], [7.0, "vp", 1280, 800, 1]]
    assert ingest(client, a["pk"], sid, events, a["origin"]).status_code == 204
    assert client.get(f"/v0/sessions/{sid}", headers=bearer(a["sk"])).json()["n_events"] == 3


def test_per_session_event_cap_without_loading_events(client, app, accounts, monkeypatch):
    import server.app as app_mod
    monkeypatch.setattr(app_mod, "MAX_SESSION_EVENTS", 5)
    monkeypatch.setattr(app.state.store, "events", lambda sid: (_ for _ in ()).throw(AssertionError("loaded events")))
    a, sid = accounts["acme"], new_sid()
    assert ingest(client, a["pk"], sid, MOVE * 4, a["origin"]).status_code == 204
    assert ingest(client, a["pk"], sid, MOVE * 2, a["origin"]).status_code == 413


def test_rate_limit_per_customer(cfg):
    app = create_app(cfg)
    client = TestClient(app)
    pk, _ = app.state.store.create_customer("tiny", "Tiny", ["https://tiny.test"], rate_per_min=3)
    pk2, _ = app.state.store.create_customer("other", "Other", ["https://other.test"])
    codes = [ingest(client, pk, new_sid(), MOVE, "https://tiny.test").status_code for _ in range(4)]
    assert codes == [204, 204, 204, 429]
    assert ingest(client, pk2, new_sid(), MOVE, "https://other.test").status_code == 204


def test_rate_limit_window_resets():
    rl = RateLimiter(2)
    assert [rl.allow(1, now=0), rl.allow(1, now=1), rl.allow(1, now=2)] == [True, True, False]
    assert rl.allow(1, now=61)


def test_origins_are_normalized_like_browsers_send_them():
    assert norm_origin("https://Play.Acme.test:443") == "https://play.acme.test"
    assert norm_origin("http://localhost:8000/") == "http://localhost:8000"
    assert norm_origin("null") is None and norm_origin("https://a.test/path") is None


def test_sdk_is_served_at_v0(client):
    r = client.get("/v0/flinch.js")
    assert r.status_code == 200 and "Flinch SDK v0" in r.text
    assert r.headers["content-type"].startswith("text/javascript")


def test_admin_endpoints_need_an_admin_key(client, accounts):
    assert client.get("/api/sessions").status_code == 401
    assert client.get("/api/sessions", headers={"X-Flinch-Key": accounts["acme"]["sk"]}).status_code == 401
    assert client.get("/api/sessions", headers={"X-Flinch-Key": accounts["admin"]}).status_code == 200


def test_zoo_tier_header_only_counts_for_our_lab(client, app, accounts):
    import json
    store = app.state.store
    for cid in ("acme", "flinch-lab"):
        a, sid = accounts[cid], new_sid()
        client.post("/v0/ingest", content=json.dumps({"key": a["pk"], "sid": sid, "events": MOVE}),
                    headers={"Origin": a["origin"], "x-flinch-tier": "humanized"})
        assert store.session(cid, sid)["tier"] == ("humanized" if cid == "flinch-lab" else None)
