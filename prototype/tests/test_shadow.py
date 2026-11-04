"""audit.shadow: a report from one customer's real sessions, and nothing else."""
from __future__ import annotations

import html
import random
import sys
from datetime import date, datetime, time, timedelta

import pytest

from audit import shadow as shadow_mod
from audit.data import calibration, get_audit, load_sessions
from audit.report import build
from server.store import Store
from tests.audit_fixtures import BOT_FP, session

START, END = date(2026, 10, 1), date(2026, 10, 7)


def _add(store, cid, source, kind, day, hour, rng):
    sid = store.new_session(cid, source, "game", None, None, {} if kind == "human" else BOT_FP, None)
    store.add_batch(sid, session(kind, rng))
    store.w("UPDATE sessions SET created=? WHERE sid=?",
            (datetime.combine(START + timedelta(days=day), time(hour=hour)).timestamp(), sid))
    return sid


@pytest.fixture
def store(tmp_path):
    st = Store(tmp_path / "f.db", tmp_path / "none.joblib")
    st.create_customer("acme", "Acme Games", ["https://play.acme.test"], tz="UTC")
    st.create_customer("beta", "Beta Co", ["https://beta.example"])
    rng = random.Random(4)
    mine = [_add(st, "acme", "live", k, i % 7, 9 + i % 12, rng)
            for i, k in enumerate(["human"] * 12 + ["naive"] * 4)]
    for i in range(5):                                          # must never appear in Acme's shadow audit
        _add(st, "beta", "live", "naive", i, 10, rng)
        _add(st, "acme", "redteam", "naive", i, 10, rng)
        _add(st, "acme", "lab", "naive", i, 10, rng)
    _add(st, "acme", "live", "naive", 30, 10, rng)               # outside the date range
    st.mine = mine
    return st


def test_shadow_audit_covers_only_the_customers_live_sessions_in_range(store):
    a = shadow_mod.shadow_audit(store, "acme", START, END)
    assert (a.type, a.customer, a.customer_id) == ("shadow", "Acme Games", "acme")
    records = load_sessions(store, a, calibration(store, 0.01))
    assert sorted(r.summary.session_id for r in records) == sorted(store.mine)


def test_report_has_share_patterns_time_of_day_and_samples(store):
    a = shadow_mod.shadow_audit(store, "acme", START, END)
    text = html.unescape(build(store, a.id))
    assert "We scored 16 real sessions on Acme Games" in text
    assert "look automated" in text and "Top patterns in flagged sessions" in text
    assert "Sessions by hour of day, UTC" in text and text.count('class="all"') == 24
    assert "Busiest hour:" in text and "reaction-time signals weren't available" not in text
    assert 'id="samples"' in text and "<svg" in text


def test_rerunning_reuses_the_audit_and_refuses_conflicts(store):
    a = shadow_mod.shadow_audit(store, "acme", START, END)
    assert shadow_mod.shadow_audit(store, "acme", START, END) == a
    with pytest.raises(SystemExit, match="different settings"):
        shadow_mod.shadow_audit(store, "beta", START, END, audit_id=a.id)
    with pytest.raises(SystemExit, match="No customer account"):
        shadow_mod.shadow_audit(store, "nobody", START, END)


def test_cli_builds_the_report(store, tmp_path, monkeypatch, capsys):
    out = tmp_path / "shadow.html"
    db = store.con.execute("PRAGMA database_list").fetchone()[2]
    monkeypatch.setenv("FLINCH_DB", db)
    monkeypatch.setenv("FLINCH_MODEL", str(tmp_path / "none.joblib"))
    monkeypatch.setattr(sys, "argv", ["audit.shadow", "--customer", "acme", "--from", START.isoformat(),
                                      "--to", END.isoformat(), "--out", str(out)])
    shadow_mod.main()
    assert out.read_text().startswith("<!doctype html>") and "Report:" in capsys.readouterr().out
    assert get_audit(store, f"shadow-acme-{START:%Y%m%d}-{END:%Y%m%d}").customer_id == "acme"
