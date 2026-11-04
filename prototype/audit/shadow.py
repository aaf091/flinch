"""Shadow audit: score a customer's real sessions over a date range and build the report.

Usage (from prototype/):
  python -m audit.shadow --customer acme --from 2026-11-10 --to 2026-11-23 --out report.html
  python -m audit.shadow --customer acme --from 2026-11-10 --to 2026-11-23 --fpr 0.005 --out report.html

Run it once when the audit starts (without --out) as well: the open audit is what
keeps downsampled pointer paths of risky sessions past the 7-day raw-event
retention, so the report can replay them. Running it again reuses the audit.

The report shows the share of sessions flagged as script or agent at the chosen
false-positive threshold, the top patterns behind the flags, a time-of-day
chart in the customer's time zone, and sample sessions.
"""
from __future__ import annotations

import argparse
import json
from datetime import date
from pathlib import Path

from pydantic import TypeAdapter

from server.config import Settings
from server.store import Store

from .data import get_audit
from .manage import create
from .models import Audit, Finding
from .report import build


def shadow_audit(store: Store, customer_id: str, start: date, end: date, audit_id: str | None = None) -> Audit:
    """The shadow audit for this customer and date range, created if it doesn't exist yet."""
    cu = store.customer(customer_id)
    if not cu:
        raise SystemExit(f"No customer account {customer_id!r}. See python -m server.customers list.")
    aid = audit_id or f"shadow-{customer_id}-{start:%Y%m%d}-{end:%Y%m%d}"
    if store.q("SELECT 1 FROM audits WHERE id=?", (aid,)):
        a = get_audit(store, aid)
        if a.type != "shadow" or a.customer_id != customer_id or (a.start, a.end) != (start, end):
            raise SystemExit(f"Audit {aid!r} already exists with different settings.")
        return a
    a = Audit(id=aid, customer=cu["name"], customer_id=customer_id, type="shadow", start=start, end=end)
    create(store, a)
    return a


def main() -> None:
    ap = argparse.ArgumentParser(description="Build a shadow audit from a customer's real sessions.")
    ap.add_argument("--customer", required=True, help="customer account id")
    ap.add_argument("--from", dest="start", type=date.fromisoformat, required=True)
    ap.add_argument("--to", dest="end", type=date.fromisoformat, required=True)
    ap.add_argument("--fpr", type=float, default=0.01, help="human false-positive rate the threshold is set at")
    ap.add_argument("--out", type=Path, help="write the report here")
    ap.add_argument("--findings", type=Path, help="JSON list of extra findings written by an analyst")
    ap.add_argument("--id", help="audit id (default shadow-<customer>-<from>-<to>)")
    a = ap.parse_args()
    store = Settings.from_env().store()
    audit = shadow_audit(store, a.customer, a.start, a.end, a.id)
    print(f"Shadow audit {audit.id}: {audit.customer}, {audit.start} to {audit.end}.")
    if a.out:
        extra = TypeAdapter(list[Finding]).validate_python(json.loads(a.findings.read_text())) if a.findings else []
        a.out.write_text(build(store, audit.id, a.fpr, extra))
        print(f"Report: {a.out}")
    else:
        print("Audit is open: risky sessions keep a replayable path. Run again with --out to build the report.")


if __name__ == "__main__":
    main()
