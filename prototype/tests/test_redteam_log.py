"""The audit log is append-only and tamper-evident."""
from __future__ import annotations

import json

import pytest

from redteam.log import AuditLog, read, verify


def _log(tmp_path, n: int = 5):
    log = AuditLog(tmp_path / "actions.jsonl")
    last = None
    for i in range(n):
        last = log.write("action", f"agent-{i % 2}", f"http://127.0.0.1/envs/game.html?{i}", action="click")
    log.close()
    return tmp_path / "actions.jsonl", last["hash"]


def test_entries_have_time_agent_and_url_and_the_chain_verifies(tmp_path):
    path, final = _log(tmp_path)
    entries = read(path)
    assert all(e["ts"] and e["agent"] and e["url"] for e in entries)
    assert verify(path, expect=final) == (True, 5, "")


def test_edited_line_is_detected(tmp_path):
    path, _ = _log(tmp_path)
    lines = path.read_text().splitlines()
    e = json.loads(lines[2])
    e["url"] = "http://127.0.0.1/somewhere-innocent"
    lines[2] = json.dumps(e, sort_keys=True)
    path.write_text("\n".join(lines) + "\n")
    ok, n, why = verify(path)
    assert not ok and n == 2 and "changed" in why


def test_deleted_line_is_detected(tmp_path):
    path, _ = _log(tmp_path)
    lines = path.read_text().splitlines()
    path.write_text("\n".join(lines[:2] + lines[3:]) + "\n")
    assert not verify(path)[0]


def test_cut_off_end_is_detected_with_the_recorded_final_hash(tmp_path):
    path, final = _log(tmp_path)
    path.write_text("\n".join(path.read_text().splitlines()[:3]) + "\n")
    assert verify(path)[0]                          # a shorter chain is still a valid chain...
    ok, _, why = verify(path, expect=final)          # ...but not the one the run recorded
    assert not ok and "cut off" in why


def test_appending_resumes_the_chain_and_refuses_a_tampered_log(tmp_path):
    path, _ = _log(tmp_path)
    log = AuditLog(path)
    log.write("action", "agent-9", "http://127.0.0.1/x")
    log.close()
    assert verify(path) == (True, 6, "")
    path.write_text(path.read_text().replace("agent-9", "agent-8"))
    with pytest.raises(ValueError, match="fails verification"):
        AuditLog(path)
