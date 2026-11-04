"""Helpers for red-team tests: signed scopes for a local demo server."""
from __future__ import annotations

from datetime import datetime, timedelta
from pathlib import Path

import yaml

from redteam.scope import generate_key, sig_path, sign
from server.config import ROOT

DEMO_KEY = (ROOT / "examples" / "demo-signing.key").read_text().strip()


def scope_dict(port: int, **over) -> dict:
    now = datetime.now().astimezone()
    d = {
        "customer": "Test Co",
        "origins": [f"http://127.0.0.1:{port}"],
        "paths": ["/envs/game.html", "/envs/quiz.html", "/sdk/*", "/store/*"],
        "window": {"start": (now - timedelta(minutes=5)).isoformat(), "end": (now + timedelta(hours=1)).isoformat()},
        "max_concurrent_agents": 3,
        "max_actions_per_minute": 600,
        "test_accounts": [],
        "forbidden_actions": [{"description": "No real-money purchases", "block_paths": ["/store/checkout*"],
                               "block_text": ["buy now"]}],
        "authorized_by": {"name": "Pat Example", "email": "pat@example.com"},
    }
    d.update(over)
    return d


def write_scope(tmp: Path, data: dict, key: str = DEMO_KEY, name: str = "scope.yaml") -> Path:
    p = tmp / name
    p.write_text(yaml.safe_dump(data, sort_keys=False))
    sig_path(p).write_text(sign(p.read_bytes(), key) + "\n")
    return p


def trusted_dir(tmp: Path, public: str, allowed_hosts: list[str] | None = None) -> Path:
    d = tmp / "trusted"
    d.mkdir(exist_ok=True)
    entry = {"name": "test", "public_key": public}
    if allowed_hosts is not None:
        entry["allowed_hosts"] = allowed_hosts
    (d / "test.yaml").write_text(yaml.safe_dump(entry))
    return d


def new_key() -> tuple[str, str]:
    return generate_key()
