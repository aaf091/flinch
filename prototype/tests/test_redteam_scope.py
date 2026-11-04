"""Scope files: the runner refuses to start without a valid, current, complete, signed scope."""
from __future__ import annotations

import asyncio
from datetime import datetime, timedelta

import pytest
import yaml

from redteam.run import run
from redteam.scope import ScopeError, load_scope, sig_path
from server.config import Settings
from tests.redteam_helpers import new_key, scope_dict, trusted_dir, write_scope

PORT = 8799


def test_valid_scope_loads(tmp_path):
    s = load_scope(write_scope(tmp_path, scope_dict(PORT)))
    assert s.customer == "Test Co" and s.origins == [f"http://127.0.0.1:{PORT}"]


def test_tampered_scope_is_refused(tmp_path):
    p = write_scope(tmp_path, scope_dict(PORT))
    p.write_text(p.read_text().replace("max_actions_per_minute: 600", "max_actions_per_minute: 6000"))
    with pytest.raises(ScopeError, match="signature is invalid"):
        load_scope(p)


def test_tampered_signature_is_refused(tmp_path):
    p = write_scope(tmp_path, scope_dict(PORT))
    sig = sig_path(p).read_text().strip()
    sig_path(p).write_text(("A" if sig[0] != "A" else "B") + sig[1:])
    with pytest.raises(ScopeError, match="signature is invalid"):
        load_scope(p)


def test_untrusted_key_is_refused(tmp_path):
    priv, _ = new_key()
    with pytest.raises(ScopeError, match="key we don't trust"):
        load_scope(write_scope(tmp_path, scope_dict(PORT), key=priv))


def test_unsigned_scope_is_refused(tmp_path):
    p = write_scope(tmp_path, scope_dict(PORT))
    sig_path(p).unlink()
    with pytest.raises(ScopeError, match="not signed"):
        load_scope(p)


def test_expired_scope_is_refused(tmp_path):
    now = datetime.now().astimezone()
    window = {"start": (now - timedelta(days=2)).isoformat(), "end": (now - timedelta(days=1)).isoformat()}
    with pytest.raises(ScopeError, match="window has ended"):
        load_scope(write_scope(tmp_path, scope_dict(PORT, window=window)))


def test_scope_before_its_window_is_refused(tmp_path):
    now = datetime.now().astimezone()
    window = {"start": (now + timedelta(days=1)).isoformat(), "end": (now + timedelta(days=2)).isoformat()}
    with pytest.raises(ScopeError, match="hasn't started"):
        load_scope(write_scope(tmp_path, scope_dict(PORT, window=window)))


@pytest.mark.parametrize("field", ["customer", "origins", "paths", "window", "max_concurrent_agents",
                                   "max_actions_per_minute", "test_accounts", "forbidden_actions", "authorized_by"])
def test_missing_field_is_refused(tmp_path, field):
    d = scope_dict(PORT)
    del d[field]
    with pytest.raises(ScopeError, match="incomplete or malformed"):
        load_scope(write_scope(tmp_path, d))


@pytest.mark.parametrize("change", [
    {"origins": ["http://127.0.0.1:8799/play"]},                       # an origin has no path
    {"window": {"start": "2026-11-01T09:00:00", "end": "2026-11-30T09:00:00"}},  # no time zone
    {"authorized_by": {"name": "Pat", "email": "not-an-email"}},
    {"surprise": "extra field"},
])
def test_malformed_scope_is_refused(tmp_path, change):
    with pytest.raises(ScopeError, match="incomplete or malformed"):
        load_scope(write_scope(tmp_path, scope_dict(PORT, **change)))


def test_demo_key_cannot_authorize_a_real_site(tmp_path):
    with pytest.raises(ScopeError, match="may only authorize"):
        load_scope(write_scope(tmp_path, scope_dict(PORT, origins=["https://game.example.com"])))


def test_production_key_can_authorize_a_real_site(tmp_path):
    priv, pub = new_key()
    p = write_scope(tmp_path, scope_dict(PORT, origins=["https://game.example.com"]), key=priv)
    s = load_scope(p, _trusted_dir=trusted_dir(tmp_path, pub))
    assert s.origins == ["https://game.example.com:443"]


def test_scope_matching_rules(tmp_path):
    s = load_scope(write_scope(tmp_path, scope_dict(PORT)))
    assert s.allows(f"http://127.0.0.1:{PORT}/envs/game.html?x=1")
    assert not s.allows(f"http://127.0.0.1:{PORT}/envs/other.html")        # path not listed
    assert not s.allows(f"http://127.0.0.1:{PORT + 1}/envs/game.html")     # other port
    assert not s.allows(f"https://127.0.0.1:{PORT}/envs/game.html")        # other scheme
    assert not s.allows(f"http://localhost:{PORT}/envs/game.html")         # other host, same machine
    assert not s.allows(f"http://127.0.0.1:{PORT}/store/checkout/1")       # forbidden path wins over allowed
    assert s.allows(f"http://127.0.0.1:{PORT}/store/items")


def test_runner_refuses_before_opening_a_browser(tmp_path, monkeypatch):
    now = datetime.now().astimezone()
    window = {"start": (now - timedelta(days=2)).isoformat(), "end": (now - timedelta(days=1)).isoformat()}
    scope = write_scope(tmp_path, scope_dict(PORT, window=window))
    plan = tmp_path / "plan.yaml"
    plan.write_text(yaml.safe_dump({"target": f"http://127.0.0.1:{PORT}",
                                    "runs": [{"attacker": "naive", "task": "finish_matches"}]}))
    launched = []
    monkeypatch.setattr("redteam.run.async_playwright", lambda: launched.append(1))
    cfg = Settings(db_path=tmp_path / "f.db", model_path=tmp_path / "m.joblib")
    with pytest.raises(ScopeError, match="window has ended"):
        asyncio.run(run(scope, plan, cfg=cfg, runs_root=tmp_path / "runs"))
    assert not launched and not (tmp_path / "runs").exists()


@pytest.mark.parametrize("plan_change, message", [
    ({"target": "http://127.0.0.1:9999"}, "outside the signed scope"),
    ({"runs": [{"attacker": "naive", "task": "claim_daily_reward"}]}, "can't do"),
    ({"runs": [{"attacker": "llm-teleport", "task": "finish_matches"}]}, "needs ANTHROPIC_API_KEY"),
])
def test_plan_must_fit_the_scope(tmp_path, monkeypatch, plan_change, message):
    monkeypatch.delenv("ANTHROPIC_API_KEY", raising=False)
    monkeypatch.delenv("FLINCH_LLM_PROVIDER", raising=False)
    scope = write_scope(tmp_path, scope_dict(PORT))
    plan = tmp_path / "plan.yaml"
    plan.write_text(yaml.safe_dump({"target": f"http://127.0.0.1:{PORT}",
                                    "runs": [{"attacker": "naive", "task": "finish_matches"}], **plan_change}))
    cfg = Settings(db_path=tmp_path / "f.db", model_path=tmp_path / "m.joblib")
    with pytest.raises(ScopeError, match=message):
        asyncio.run(run(scope, plan, cfg=cfg, runs_root=tmp_path / "runs"))
