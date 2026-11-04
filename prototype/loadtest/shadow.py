"""Load test for shadow-mode ingest: many concurrent sessions sending batches like sdk/flinch.js.

Usage (from prototype/):
  python -m loadtest.shadow --sessions 200 --minutes 10

Starts a local server (uvicorn, one worker) on a throwaway database, creates a
test customer, then runs N simulated sessions that each POST a batch of
realistic events every 2 seconds (text/plain, key in the body, Origin header),
while a reader polls the customer's results with the secret key. Reports p50,
p95 and p99 latency, error rate and throughput, and writes runs/loadtest.json.
Client and server share this machine, so this measures the prototype, not production.
"""
from __future__ import annotations

import argparse
import asyncio
import json
import math
import os
import random
import secrets
import socket
import subprocess
import sys
import tempfile
import time
from pathlib import Path

import httpx

from server.config import ROOT, Settings

ORIGIN = "https://play.loadtest.example"
SEND_EVERY_S = 2.0


def free_port() -> int:
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        return s.getsockname()[1]


def batch(t0: float, rng: random.Random) -> list:
    """About 2 seconds of play: pointer moves at ~30 Hz, a couple of clicks, some typing."""
    ev, x, y = [], rng.uniform(100, 1100), rng.uniform(100, 700)
    for i in range(60):
        x, y = x + rng.gauss(0, 12), y + rng.gauss(0, 12)
        ev.append([round(t0 + i * 33.3, 1), "mm", round(x), round(y), 1])
    for _ in range(2):
        t = t0 + rng.uniform(0, 1900)
        ev += [[round(t, 1), "md", round(x), round(y), 1], [round(t + 90, 1), "mu", round(x), round(y), 1]]
    if rng.random() < 0.3:
        for k in range(6):
            t = t0 + 200 + k * 140
            ev += [[t, "kd", "L", 0, 1], [t + 80, "ku", "L", 0, 1]]
    return sorted(ev, key=lambda e: e[0])


def pct(xs: list[float], p: float) -> float:
    if not xs:
        return math.nan
    xs = sorted(xs)
    return xs[min(len(xs) - 1, int(math.ceil(p / 100 * len(xs))) - 1)]


async def session_loop(client: httpx.AsyncClient, url: str, pk: str, until: float, out: dict, seed: int) -> None:
    rng = random.Random(seed)
    sid = secrets.token_urlsafe(16)
    await asyncio.sleep(rng.uniform(0, SEND_EVERY_S))      # sessions don't all fire on the same tick
    t_page, first = 0.0, True
    while time.monotonic() < until:
        body = {"key": pk, "sid": sid, "env": "game", "events": batch(t_page, rng)}
        if first:
            body["fp"] = {"webdriver": False, "plugins": 1}
            first = False
        t0 = time.perf_counter()
        try:
            r = await client.post(url, content=json.dumps(body), headers={"Origin": ORIGIN,
                                                                         "Content-Type": "text/plain"})
            ok = r.status_code == 204
            out["codes"][r.status_code] = out["codes"].get(r.status_code, 0) + 1
        except httpx.HTTPError as e:
            ok = False
            out["codes"][type(e).__name__] = out["codes"].get(type(e).__name__, 0) + 1
        out["lat"].append((time.perf_counter() - t0) * 1000)
        out["ok" if ok else "err"] += 1
        t_page += SEND_EVERY_S * 1000
        await asyncio.sleep(SEND_EVERY_S)


async def reader_loop(client: httpx.AsyncClient, base: str, sk: str, until: float, out: dict) -> None:
    h = {"Authorization": f"Bearer {sk}"}
    i = 0
    while time.monotonic() < until:
        path = "/v0/summary" if i % 3 == 2 else "/v0/sessions?limit=20"
        t0 = time.perf_counter()
        try:
            r = await client.get(base + path, headers=h, timeout=60)
            out["read_codes"][r.status_code] = out["read_codes"].get(r.status_code, 0) + 1
        except httpx.HTTPError as e:
            out["read_codes"][type(e).__name__] = out["read_codes"].get(type(e).__name__, 0) + 1
        out["read_lat"].setdefault(path.split("?")[0], []).append((time.perf_counter() - t0) * 1000)
        i += 1
        await asyncio.sleep(10)


async def drive(base: str, pk: str, sk: str, sessions: int, seconds: float, reads: bool = True) -> dict:
    out: dict = {"lat": [], "ok": 0, "err": 0, "codes": {}, "read_lat": {}, "read_codes": {}}
    until = time.monotonic() + seconds
    limits = httpx.Limits(max_connections=sessions + 20, max_keepalive_connections=sessions + 20)
    async with httpx.AsyncClient(limits=limits, timeout=10) as client:
        loops = [session_loop(client, base + "/v0/ingest", pk, until, out, i) for i in range(sessions)]
        if reads:
            loops.append(reader_loop(client, base, sk, until, out))
        await asyncio.gather(*loops)
    return out


def rss_mb(pid: int) -> float:
    try:
        return int(subprocess.check_output(["ps", "-o", "rss=", "-p", str(pid)]).strip()) / 1024
    except (subprocess.CalledProcessError, ValueError):
        return math.nan


def run(sessions: int, seconds: float, reads: bool = True) -> dict:
    tmp = Path(tempfile.mkdtemp(prefix="flinch-load-"))
    cfg = Settings(db_path=tmp / "load.db", model_path=tmp / "none.joblib", ip_salt="load")
    pk, sk = cfg.store().create_customer("loadtest", "Load test", [ORIGIN], rate_per_min=1_000_000)
    port = free_port()
    env = {**os.environ, "FLINCH_DB": str(cfg.db_path), "FLINCH_MODEL": str(cfg.model_path),
           "FLINCH_IP_SALT": "load"}
    server = subprocess.Popen([sys.executable, "-m", "uvicorn", "server.app:create_app", "--factory",
                               "--port", str(port), "--log-level", "warning"], cwd=ROOT, env=env)
    base = f"http://127.0.0.1:{port}"
    try:
        for _ in range(100):
            try:
                httpx.get(base + "/v0/flinch.js", timeout=1)
                break
            except httpx.HTTPError:
                time.sleep(0.1)
        rss0 = rss_mb(server.pid)
        t0 = time.monotonic()
        out = asyncio.run(drive(base, pk, sk, sessions, seconds, reads))
        elapsed = time.monotonic() - t0
        rss1 = rss_mb(server.pid)
        rows = cfg.store().q("SELECT updated, scored_at FROM sessions")
        lags = [u - s for u, s in rows if s]
    finally:
        server.terminate()
        server.wait(10)
    total = out["ok"] + out["err"]
    reads = {path: {"n": len(v), "p50_ms": round(pct(v, 50), 1), "p99_ms": round(pct(v, 99), 1),
                    "max_ms": round(max(v), 1)} for path, v in out["read_lat"].items()}
    return {
        "sessions": sessions, "seconds": round(elapsed, 1), "requests": total,
        "requests_per_s": round(total / elapsed, 1),
        "p50_ms": round(pct(out["lat"], 50), 1), "p95_ms": round(pct(out["lat"], 95), 1),
        "p99_ms": round(pct(out["lat"], 99), 1), "max_ms": round(max(out["lat"] or [math.nan]), 1),
        "error_rate": round(out["err"] / total, 5) if total else math.nan,
        "status_codes": {str(k): v for k, v in out["codes"].items()},
        "reads": reads, "read_codes": {str(k): v for k, v in out["read_codes"].items()},
        "server_rss_mb": {"start": round(rss0, 1), "end": round(rss1, 1)},
        "db_mb": round(cfg.db_path.stat().st_size / 1e6, 1),
        "scoring": {"sessions": len(rows), "scored": len(lags),
                    "median_lag_s": round(pct(lags, 50), 1) if lags else None,
                    "max_lag_s": round(max(lags), 1) if lags else None},
    }


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--sessions", type=int, default=200)
    ap.add_argument("--minutes", type=float, default=10)
    ap.add_argument("--no-reads", action="store_true", help="ingest only, no results reader")
    a = ap.parse_args()
    print(f"Running {a.sessions} sessions for {a.minutes:g} minutes...")
    r = run(a.sessions, a.minutes * 60, reads=not a.no_reads)
    out = ROOT / "runs" / "loadtest.json"
    out.parent.mkdir(exist_ok=True)
    out.write_text(json.dumps(r, indent=2))
    print(f"""
Ingest   {r['requests']:,} requests in {r['seconds']:g} s ({r['requests_per_s']:g}/s) from {r['sessions']} sessions
Latency  p50 {r['p50_ms']} ms · p95 {r['p95_ms']} ms · p99 {r['p99_ms']} ms · max {r['max_ms']} ms
Errors   {r['error_rate']:.3%}  {r['status_codes']}
Reads    {r['reads']}
Scores   {r['scoring']['scored']} of {r['scoring']['sessions']} sessions scored; saved score lags the newest events by \
{r['scoring']['median_lag_s']} s (median), {r['scoring']['max_lag_s']} s (max)
Server   memory {r['server_rss_mb']['start']} MB -> {r['server_rss_mb']['end']} MB · database {r['db_mb']} MB
Saved {out}""")


if __name__ == "__main__":
    main()
