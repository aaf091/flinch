"""Retention: raw events go after 7 days, summaries after 90, open audits keep what reports need."""
from __future__ import annotations

import time
from datetime import date

from audit.manage import close, create
from audit.models import Audit
from tests.helpers import bearer, game_events, ingest, new_sid

DAY = 86400


def _session(client, app, accounts, cid="acme", age_days=0.0, bot=False) -> str:
    a, sid = accounts[cid], new_sid()
    events = [e for e in game_events(20) if not (bot and e[1] == "mm")]
    ingest(client, a["pk"], sid, events, a["origin"], fp={"webdriver": bot})
    app.state.store.w("UPDATE sessions SET created=? WHERE sid=?", (time.time() - age_days * DAY, sid))
    return sid


def test_raw_events_deleted_after_retention_summary_kept(client, app, accounts):
    store = app.state.store
    old, new = _session(client, app, accounts, age_days=8), _session(client, app, accounts, age_days=1)
    store.score_stale()
    before = client.get(f"/v0/sessions/{old}", headers=bearer(accounts["acme"]["sk"])).json()
    assert store.purge()["raw_deleted"] == 1
    assert store.q("SELECT COUNT(*) FROM batches WHERE sid=?", (old,))[0][0] == 0
    assert store.q("SELECT COUNT(*) FROM batches WHERE sid=?", (new,))[0][0] > 0
    after = client.get(f"/v0/sessions/{old}", headers=bearer(accounts["acme"]["sk"])).json()
    assert {k: after[k] for k in ("verdict", "risk", "reasons", "n_events")} == \
        {k: before[k] for k in ("verdict", "risk", "reasons", "n_events")}
    late = ingest(client, accounts["acme"]["pk"], old, [[1.0, "mm", 1, 1, 1]], accounts["acme"]["origin"])
    assert late.status_code == 403                                   # closed sessions don't restart a raw log


def test_summaries_deleted_after_90_days(client, app, accounts):
    store = app.state.store
    ancient, recent = _session(client, app, accounts, age_days=95), _session(client, app, accounts, age_days=30)
    out = store.purge()
    assert out == {"raw_deleted": 2, "summaries_deleted": 1}
    assert store.session("acme", ancient) is None and store.session("acme", recent) is not None


def test_open_shadow_audit_keeps_paths_and_summaries_until_closed(client, app, accounts):
    store = app.state.store
    bot = _session(client, app, accounts, age_days=95, bot=True)
    other_customer = _session(client, app, accounts, cid="beta", age_days=95, bot=True)
    created = date.fromtimestamp(time.time() - 95 * DAY)
    create(store, Audit(id="acme-old", customer="Acme", customer_id="acme", type="shadow", start=created, end=created))
    store.purge()
    assert store.session("acme", bot) is not None                    # covered by the open audit
    assert store.q("SELECT audit_id FROM paths WHERE sid=?", (bot,)) == [("acme-old",)]
    assert store.session("beta", other_customer) is None             # another customer's: not covered
    assert close(store, "acme-old") == 1
    store.purge()
    assert store.session("acme", bot) is None and not store.q("SELECT 1 FROM paths")


def test_retention_cli_dry_run_changes_nothing(client, app, accounts, cfg, monkeypatch, capsys):
    import sys

    from server import retention
    sid = _session(client, app, accounts, age_days=8)
    monkeypatch.setenv("FLINCH_DB", str(cfg.db_path))
    monkeypatch.setattr(sys, "argv", ["server.retention", "--dry-run"])
    retention.main()
    assert "Would delete raw events of 1 session" in capsys.readouterr().out
    assert app.state.store.q("SELECT COUNT(*) FROM batches WHERE sid=?", (sid,))[0][0] > 0
