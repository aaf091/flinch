"""Kill switch, window end and the central rate limit."""
from __future__ import annotations

import asyncio
import os
import signal
import threading
import time
from datetime import UTC, datetime, timedelta

import yaml

from redteam import demo_server
from redteam.control import Governor, Stop, Stopped, install_signals, remove_signals, watch
from redteam.log import AuditLog, read, verify
from redteam.run import run
from server.config import Settings
from tests.redteam_helpers import scope_dict, write_scope


async def _agents(gov: Governor, stop: Stop, n: int = 3, per_agent: int = 10_000) -> list[float]:
    """Fake agents that act as fast as they're allowed. Returns when each one stopped."""
    ended: list[float] = []

    async def agent(i: int) -> None:
        try:
            for _ in range(per_agent):
                await gov.act(f"agent-{i}", "click", "http://127.0.0.1/envs/game.html")
                await stop.sleep(0.01)
        except Stopped:
            pass
        ended.append(time.time())

    await asyncio.gather(*(agent(i) for i in range(n)))
    return ended


def test_stop_file_stops_every_agent_within_5_seconds(tmp_path):
    log = AuditLog(tmp_path / "actions.jsonl")
    stop_file = tmp_path / "STOP"

    async def main():
        stop = Stop()
        gov = Governor(100_000, stop, log)
        watcher = asyncio.create_task(watch(stop, stop_file, datetime.now(UTC) + timedelta(hours=1), log))
        asyncio.get_running_loop().call_later(1.0, stop_file.touch)
        ended = await _agents(gov, stop)
        await watcher
        return stop, ended

    stop, ended = asyncio.run(main())
    log.close()
    assert stop.reason == "STOP file"
    assert max(ended) - stop.at < 5.0
    actions = [e for e in read(tmp_path / "actions.jsonl") if e["event"] == "action"]
    assert actions and max(e["ts"] for e in actions) <= stop.at + 0.05   # nothing acted after the stop


def test_ctrl_c_stops_every_agent(tmp_path):
    log = AuditLog(tmp_path / "actions.jsonl")

    async def main():
        stop = Stop()
        install_signals(stop)
        try:
            asyncio.get_running_loop().call_later(0.5, os.kill, os.getpid(), signal.SIGINT)
            ended = await _agents(Governor(100_000, stop, log), stop)
        finally:
            remove_signals()
        return stop, ended

    stop, ended = asyncio.run(main())
    assert stop.reason == "Ctrl+C" and max(ended) - stop.at < 5.0


def test_agents_stop_when_the_window_ends(tmp_path):
    log = AuditLog(tmp_path / "actions.jsonl")

    async def main():
        stop = Stop()
        watcher = asyncio.create_task(watch(stop, tmp_path / "STOP", datetime.now(UTC) + timedelta(seconds=1), log))
        ended = await _agents(Governor(100_000, stop, log), stop)
        await watcher
        return stop, ended

    stop, ended = asyncio.run(main())
    assert stop.reason == "test window ended" and max(ended) - stop.at < 5.0
    assert read(tmp_path / "actions.jsonl")[-1]["event"] == "stop"


def test_rate_limit_is_shared_by_all_agents(tmp_path):
    log = AuditLog(tmp_path / "actions.jsonl")

    async def main():
        stop = Stop()
        gov = Governor(5, stop, log, window_s=1.0)   # 5 actions per second, for everyone together
        asyncio.get_running_loop().call_later(2.5, stop.trigger, "test over")
        await _agents(gov, stop, n=3)

    asyncio.run(main())
    ts = sorted(e["ts"] for e in read(tmp_path / "actions.jsonl") if e["event"] == "action")
    # Per-agent limits would allow 3 x 5 = 15 in any second; the shared limit allows 5.
    assert 10 <= len(ts) <= 15
    assert all(sum(t0 <= t < t0 + 0.999 for t in ts) <= 5 for t0 in ts)
    assert len({e["agent"] for e in read(tmp_path / "actions.jsonl") if e["event"] == "action"}) == 3


def test_stop_file_stops_a_real_browser_run_within_5_seconds(tmp_path):
    httpd = demo_server.start(port=0)
    port = httpd.server_address[1]
    try:
        scope = write_scope(tmp_path, scope_dict(port))
        plan = tmp_path / "plan.yaml"
        plan.write_text(yaml.safe_dump({"audit_id": "kill-test", "target": f"http://127.0.0.1:{port}", "runs": [
            {"attacker": "humanized", "count": 2, "task": "finish_matches", "matches": 5}]}))
        stop_file = tmp_path / "runs" / "kill-test" / "STOP"
        created: list[float] = []
        timer = threading.Timer(6.0, lambda: (stop_file.touch(), created.append(time.time())))
        timer.start()
        cfg = Settings(db_path=tmp_path / "f.db", model_path=tmp_path / "m.joblib")
        asyncio.run(run(scope, plan, cfg=cfg, runs_root=tmp_path / "runs"))
        finished = time.time()
    finally:
        timer.cancel()
        httpd.shutdown()
    assert created and finished - created[0] < 5.0
    entries = read(tmp_path / "runs" / "kill-test" / "actions.jsonl")
    stop_at = next(e["ts"] for e in entries if e["event"] == "stop")
    assert not [e for e in entries if e["event"] == "action" and e["ts"] > stop_at + 0.05]
    ends = [e for e in entries if e["event"] == "agent_end"]
    assert len(ends) == 2 and all(e["stopped"] and "STOP file" in e["stopped"] for e in ends)
    assert verify(tmp_path / "runs" / "kill-test" / "actions.jsonl")[0]
