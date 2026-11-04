"""Append-only, hash-chained JSONL audit log of everything a red-team run does.

Each line: {"seq", "ts", "agent", "event", "url", ..., "prev", "hash"}.
`hash` is SHA-256 over the line's other fields plus the previous line's hash,
so editing, reordering or deleting any line breaks the chain from that point.
Cutting lines off the end leaves a valid shorter chain, so the runner also
records the final hash outside the log (summary.json and the database), and
`verify --expect` checks the log still ends there.
The file is only ever opened for appending, and every line is synced to disk.

Usage (from prototype/):
  python -m redteam.log verify runs/<audit-id>/actions.jsonl [--expect <final hash>]
"""
from __future__ import annotations

import argparse
import hashlib
import json
import os
import threading
import time
from pathlib import Path

GENESIS = "0" * 64


def _digest(entry: dict) -> str:
    body = {k: v for k, v in entry.items() if k != "hash"}
    return hashlib.sha256(json.dumps(body, sort_keys=True, separators=(",", ":")).encode()).hexdigest()


class AuditLog:
    def __init__(self, path: Path):
        self.path = Path(path)
        self.path.parent.mkdir(parents=True, exist_ok=True)
        self.lock = threading.Lock()
        self.seq, self.prev = 0, GENESIS
        if self.path.exists() and self.path.stat().st_size:
            ok, n, why = verify(self.path)
            if not ok:
                raise ValueError(f"Refusing to append to a log that fails verification: {why}")
            last = json.loads(self.path.read_text().splitlines()[-1])
            self.seq, self.prev = last["seq"], last["hash"]
        self.f = open(self.path, "a", encoding="utf-8")  # noqa: SIM115 (kept open for the run)

    def write(self, event: str, agent: str | None = None, url: str | None = None, **extra) -> dict:
        with self.lock:
            self.seq += 1
            entry = {"seq": self.seq, "ts": round(time.time(), 3), "agent": agent, "event": event, "url": url,
                     **extra, "prev": self.prev}
            entry["hash"] = _digest(entry)
            self.f.write(json.dumps(entry, sort_keys=True) + "\n")
            self.f.flush()
            os.fsync(self.f.fileno())
            self.prev = entry["hash"]
            return entry

    def close(self) -> None:
        self.f.close()


def read(path: Path) -> list[dict]:
    return [json.loads(line) for line in Path(path).read_text().splitlines() if line.strip()]


def verify(path: Path, expect: str | None = None) -> tuple[bool, int, str]:
    """(ok, lines checked, reason if not ok). `expect` is the final hash recorded at the end of the run."""
    prev, n = GENESIS, 0
    for i, line in enumerate(Path(path).read_text().splitlines(), start=1):
        try:
            e = json.loads(line)
        except ValueError:
            return False, n, f"line {i} is not valid JSON"
        if e.get("seq") != i:
            return False, n, f"line {i} has sequence number {e.get('seq')}: a line was removed or moved"
        if e.get("prev") != prev:
            return False, n, f"line {i} does not follow line {i - 1}: the chain is broken"
        if e.get("hash") != _digest(e):
            return False, n, f"line {i} was changed after it was written"
        prev, n = e["hash"], i
    if expect and prev != expect:
        return False, n, "the log does not end where the run ended: lines were cut off the end"
    return True, n, ""


def main() -> None:
    ap = argparse.ArgumentParser()
    sub = ap.add_subparsers(dest="cmd", required=True)
    v = sub.add_parser("verify")
    v.add_argument("path", type=Path)
    v.add_argument("--expect", help="final hash from the run's summary.json")
    a = ap.parse_args()
    ok, n, why = verify(a.path, a.expect)
    print(f"OK: {n} lines, chain intact." if ok else f"FAILED after {n} good lines: {why}")
    raise SystemExit(0 if ok else 1)


if __name__ == "__main__":
    main()
