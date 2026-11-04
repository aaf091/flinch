"""`make demo-redteam`: the whole red-team flow against our own demo game, fully offline.

Serves envs/ on 127.0.0.1:8765, writes a copy of examples/scope.example.yaml with a
one-hour window starting now, signs it with the demo key (trusted for localhost
only), runs examples/plan.example.yaml and writes runs/demo/report.html.
"""
from __future__ import annotations

import asyncio
import secrets
import shutil
from datetime import datetime, timedelta

from audit.report import build
from server.config import ROOT, Settings

from . import demo_server
from .run import RUNS, run
from .scope import sig_path, sign

EXAMPLES = ROOT / "examples"
OUT = RUNS / "demo"


def main() -> None:
    if OUT.exists():
        shutil.rmtree(OUT)
    OUT.mkdir(parents=True)
    env = Settings.from_env()
    cfg = Settings(db_path=OUT / "flinch.db", model_path=env.model_path, ip_salt=secrets.token_hex(16))
    now = datetime.now().astimezone().replace(microsecond=0)
    text = (EXAMPLES / "scope.example.yaml").read_text()
    text = text.replace('"WINDOW_START"', (now - timedelta(minutes=1)).isoformat())
    text = text.replace('"WINDOW_END"', (now + timedelta(hours=1)).isoformat())
    scope = OUT / "scope.yaml"
    scope.write_text(text)
    sig_path(scope).write_text(sign(scope.read_bytes(), (EXAMPLES / "demo-signing.key").read_text().strip()) + "\n")

    try:
        server = demo_server.start()
    except OSError as e:
        raise SystemExit(f"Can't serve the demo game on 127.0.0.1:8765 ({e}). Is something else using it?") from None
    print("Serving the demo game on http://127.0.0.1:8765 and running the plan (a few minutes)...")
    try:
        audit = asyncio.run(run(scope, EXAMPLES / "plan.example.yaml", cfg=cfg, runs_root=OUT))
    finally:
        server.shutdown()
    report = OUT / "report.html"
    report.write_text(build(cfg.store(), audit.id))
    print(f"Done.\n  Report: {report}\n  Log:    {OUT / audit.id / 'actions.jsonl'}")


if __name__ == "__main__":
    main()
