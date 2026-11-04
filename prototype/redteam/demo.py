"""`make demo-redteam` and `make eval-data`: red-team runs against our own demo game, fully offline.

Serves envs/ on 127.0.0.1:8765, writes a copy of examples/scope.example.yaml with a
one-hour window starting now, signs it with the demo key (trusted for localhost
only), and runs a plan.

  python -m redteam.demo                      # demo: fresh runs/demo/flinch.db, writes runs/demo/report.html
  python -m redteam.demo --plan examples/plan.eval.yaml --db data/flinch.db --no-report
                                              # eval data: adds labeled attacker sessions to the main database
"""
from __future__ import annotations

import argparse
import asyncio
import secrets
import shutil
from datetime import datetime, timedelta
from pathlib import Path

from audit.report import build
from server.config import ROOT, Settings

from . import demo_server
from .run import RUNS, run
from .scope import sig_path, sign

EXAMPLES = ROOT / "examples"
OUT = RUNS / "demo"


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--plan", type=Path, default=EXAMPLES / "plan.example.yaml")
    ap.add_argument("--db", type=Path, help="add sessions to this database instead of a fresh demo one")
    ap.add_argument("--no-report", action="store_true")
    a = ap.parse_args()
    env = Settings.from_env()
    if a.db:
        out = RUNS / "eval-data"
        out.mkdir(parents=True, exist_ok=True)
        cfg = Settings(db_path=a.db.resolve(), model_path=env.model_path, ip_salt=env.ip_salt or secrets.token_hex(16))
    else:
        out = OUT
        if out.exists():
            shutil.rmtree(out)
        out.mkdir(parents=True)
        cfg = Settings(db_path=out / "flinch.db", model_path=env.model_path, ip_salt=secrets.token_hex(16))
    now = datetime.now().astimezone().replace(microsecond=0)
    text = (EXAMPLES / "scope.example.yaml").read_text()
    text = text.replace('"WINDOW_START"', (now - timedelta(minutes=1)).isoformat())
    text = text.replace('"WINDOW_END"', (now + timedelta(hours=1)).isoformat())
    scope = out / "scope.yaml"
    scope.write_text(text)
    sig_path(scope).write_text(sign(scope.read_bytes(), (EXAMPLES / "demo-signing.key").read_text().strip()) + "\n")

    try:
        server = demo_server.start()
    except OSError as e:
        raise SystemExit(f"Can't serve the demo game on 127.0.0.1:8765 ({e}). Is something else using it?") from None
    print("Serving the demo game on http://127.0.0.1:8765 and running the plan (a few minutes)...")
    try:
        audit = asyncio.run(run(scope, a.plan, cfg=cfg, runs_root=out))
    finally:
        server.shutdown()
    print(f"Done. Audit {audit.id}, log {out / audit.id / 'actions.jsonl'}")
    if not a.no_report:
        report = out / "report.html"
        report.write_text(build(cfg.store(), audit.id))
        print(f"  Report: {report}")


if __name__ == "__main__":
    main()
