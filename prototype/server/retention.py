"""Retention job: delete raw events and old session summaries. Safe to run from cron.

Usage (from prototype/):
  python -m server.retention              # run it
  python -m server.retention --dry-run    # only say what would be deleted

Raw events go once a session is older than FLINCH_RETENTION_DAYS (default 7).
The session's summary (features, score, reasons, whether it finished) is kept
until FLINCH_SUMMARY_RETENTION_DAYS (default 90), longer only while an open
audit covers it. Sessions in an open audit keep a downsampled pointer path if
they look risky, plus a 1-in-10 sample of human sessions. The server also runs
this every 10 minutes while it receives events.
"""
from __future__ import annotations

import argparse
import time

from .config import Settings


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--dry-run", action="store_true")
    a = ap.parse_args()
    cfg = Settings.from_env()
    store = cfg.store()
    now = time.time()
    if a.dry_run:
        raw = store.q("SELECT COUNT(*) FROM sessions WHERE purged IS NULL AND created < ?",
                      (now - store.retention_s,))[0][0]
        old = store.q("SELECT COUNT(*) FROM sessions WHERE created < ?", (now - store.summary_s,))[0][0]
        print(f"Would delete raw events of {raw} session(s), and up to {old} session summaries "
              "(fewer if open audits cover them).")
        return
    r = store.purge(now)
    print(f"Deleted raw events of {r['raw_deleted']} session(s) and {r['summaries_deleted']} old session summaries.")


if __name__ == "__main__":
    main()
