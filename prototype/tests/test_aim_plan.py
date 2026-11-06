"""Aimbots run only on the aim trainer, and only inside a signed scope that lists it."""
from __future__ import annotations

import asyncio

import pytest
import yaml

from redteam.run import run
from redteam.scope import ScopeError
from server.config import Settings
from tests.redteam_helpers import scope_dict, write_scope


@pytest.mark.parametrize("adapter, attacker", [("flinch-demo", "aimbot-snap"), ("flinch-aim", "naive")])
def test_aimbots_only_run_on_the_aim_trainer(tmp_path, adapter, attacker):
    data = scope_dict(8765)
    data["paths"] = [*data["paths"], "/envs/aim.html"]
    scope = write_scope(tmp_path, data)
    plan = tmp_path / "plan.yaml"
    task = "aim_session" if adapter == "flinch-aim" else "finish_matches"
    plan.write_text(yaml.safe_dump({"target": "http://127.0.0.1:8765", "adapter": adapter,
                                    "runs": [{"attacker": attacker, "task": task}]}))
    cfg = Settings(db_path=tmp_path / "f.db", model_path=tmp_path / "m.joblib")
    with pytest.raises(ScopeError, match="Aimbots only run on flinch-aim"):
        asyncio.run(run(scope, plan, cfg=cfg, runs_root=tmp_path / "runs"))


def test_aim_trainer_must_be_in_the_scope(tmp_path):
    scope = write_scope(tmp_path, scope_dict(8765))       # game and quiz only
    plan = tmp_path / "plan.yaml"
    plan.write_text(yaml.safe_dump({"target": "http://127.0.0.1:8765", "adapter": "flinch-aim",
                                    "runs": [{"attacker": "aimbot-vision", "task": "aim_session"}]}))
    cfg = Settings(db_path=tmp_path / "f.db", model_path=tmp_path / "m.joblib")
    with pytest.raises(ScopeError, match="outside the signed scope"):
        asyncio.run(run(scope, plan, cfg=cfg, runs_root=tmp_path / "runs"))
