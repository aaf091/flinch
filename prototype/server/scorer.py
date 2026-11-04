"""Background scorer: keeps saved scores up to date, in its own process.

Feature extraction is CPU-heavy Python. Doing it inside the API process starves
the ingest handlers (the load test showed p99 ingest latency of 4 seconds while
results were being read). So the API never scores customer sessions on request:
this process rescores sessions whose events changed since their last score and
saves the result, and the read endpoints only read saved scores.

The API starts it automatically (FLINCH_BACKGROUND_SCORER=1, the default).
To run it on its own:  python -m server.scorer
"""
from __future__ import annotations

import multiprocessing as mp
import signal
import time

from .config import Settings

IDLE_S = 2.0


def loop(cfg: Settings, stop=None) -> None:
    store = cfg.store()
    while not (stop and stop.is_set()):
        try:
            done = store.score_stale()
        except Exception as e:   # keep scoring; one bad session shouldn't stop the worker
            print(f"scorer: {type(e).__name__}: {e}", flush=True)
            done = 0
        if not done:
            time.sleep(IDLE_S)


def _child(cfg: Settings, stop) -> None:
    signal.signal(signal.SIGINT, signal.SIG_IGN)   # Ctrl+C goes to the API, which stops us
    loop(cfg, stop)


def start(cfg: Settings):
    """Start the scorer in a separate process. Returns (process, stop event)."""
    ctx = mp.get_context("spawn")
    stop = ctx.Event()
    proc = ctx.Process(target=_child, args=(cfg, stop), name="flinch-scorer", daemon=True)
    proc.start()
    return proc, stop


def main() -> None:
    print("Scoring sessions in the background. Ctrl+C to stop.")
    try:
        loop(Settings.from_env())
    except KeyboardInterrupt:
        pass


if __name__ == "__main__":
    main()
