"""A short version of the load test (the full one is python -m loadtest.shadow --sessions 200 --minutes 10)."""
from __future__ import annotations

from loadtest.shadow import run


def test_short_load_run_has_no_errors():
    r = run(sessions=20, seconds=6)
    assert r["requests"] >= 40 and r["error_rate"] == 0
    assert r["p99_ms"] < 500
