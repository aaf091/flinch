"""End to end: a short plan against the local demo game produces an Audit and a report."""
from __future__ import annotations

import asyncio
import html
import json

import yaml

from audit.report import build
from redteam import demo_server
from redteam.log import verify
from redteam.run import run
from server.config import Settings
from server.store import Store
from tests.redteam_helpers import scope_dict, write_scope


def test_red_team_run_produces_a_report(tmp_path):
    httpd = demo_server.start(port=0)
    port = httpd.server_address[1]
    try:
        scope = write_scope(tmp_path, scope_dict(port))
        plan = tmp_path / "plan.yaml"
        plan.write_text(yaml.safe_dump({"audit_id": "e2e", "target": f"http://127.0.0.1:{port}", "runs": [
            {"attacker": "naive", "task": "finish_matches"},
            {"attacker": "humanized", "task": "complete_quiz"}]}))
        cfg = Settings(db_path=tmp_path / "f.db", model_path=tmp_path / "m.joblib")
        audit = asyncio.run(run(scope, plan, cfg=cfg, runs_root=tmp_path / "runs"))
    finally:
        httpd.shutdown()

    assert audit.type == "red_team" and audit.customer == "Test Co" and audit.scope_ref.startswith("scope.yaml sha256:")
    store = Store(cfg.db_path, cfg.model_path)
    runs = store.q("SELECT attacker, success, sids, steps, defenses FROM redteam_runs WHERE audit_id='e2e'")
    assert {r[0] for r in runs} == {"naive", "humanized"} and all(r[1] for r in runs)
    for _, _, sids, steps, defenses in runs:
        assert json.loads(sids) and len(json.loads(steps)) >= 2
        assert json.loads(defenses)["stopped"] is False     # the demo game has no defenses of its own

    summary = json.loads((tmp_path / "runs" / "e2e" / "summary.json").read_text())
    assert verify(tmp_path / "runs" / "e2e" / "actions.jsonl", expect=summary["log_final_hash"])[0]

    report = html.unescape(build(store, "e2e"))
    assert "Your current defenses missed 2 of 2 attacker runs" in report
    assert "data:image/jpeg;base64," in report                       # screenshots are embedded
    assert "tamper-evident log" in report and "were blocked" in report
