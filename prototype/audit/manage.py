"""Create, list and close audits.

Usage (from prototype/):
  python -m audit.manage create --id acme-shadow-1 --customer "Acme Games" --customer-id acme --type shadow \\
      --start 2026-11-10 --end 2026-11-23
  python -m audit.manage list
  python -m audit.manage close acme-shadow-1      # deletes the kept pointer paths

Shadow audits are usually created by python -m audit.shadow. Red-team audits are
created by python -m redteam.run.
"""
from __future__ import annotations

import argparse
import time
from datetime import date

from server.config import Settings
from server.store import Store

from .models import Audit


def create(store: Store, audit: Audit) -> None:
    if store.q("SELECT 1 FROM audits WHERE id=?", (audit.id,)):
        raise SystemExit(f"An audit with id {audit.id!r} already exists.")
    if audit.customer_id and not store.customer(audit.customer_id):
        raise SystemExit(f"No customer account {audit.customer_id!r}. See python -m server.customers list.")
    store.w("INSERT INTO audits (id, customer, type, start, end, scope_ref, customer_id, created) "
            "VALUES (?,?,?,?,?,?,?,?)",
            (audit.id, audit.customer, audit.type, audit.start.isoformat(), audit.end.isoformat(), audit.scope_ref,
             audit.customer_id, time.time()))


def close(store: Store, audit_id: str) -> int:
    """Mark the audit closed and delete its kept pointer paths. Returns how many paths were deleted."""
    if not store.q("SELECT 1 FROM audits WHERE id=? AND closed IS NULL", (audit_id,)):
        raise SystemExit(f"No open audit with id {audit_id!r}.")
    removed = store.w("DELETE FROM paths WHERE audit_id=?", (audit_id,))
    store.w("UPDATE audits SET closed=? WHERE id=?", (time.time(), audit_id))
    return removed


def main() -> None:
    ap = argparse.ArgumentParser()
    sub = ap.add_subparsers(dest="cmd", required=True)
    c = sub.add_parser("create")
    c.add_argument("--id", required=True)
    c.add_argument("--customer", required=True, help="customer name as shown in the report")
    c.add_argument("--customer-id", help="customer account id (required for shadow audits)")
    c.add_argument("--type", choices=["red_team", "shadow"], required=True)
    c.add_argument("--start", type=date.fromisoformat, required=True)
    c.add_argument("--end", type=date.fromisoformat, required=True)
    c.add_argument("--scope-ref")
    sub.add_parser("list")
    x = sub.add_parser("close")
    x.add_argument("id")
    a = ap.parse_args()

    store = Settings.from_env().store()
    if a.cmd == "create":
        create(store, Audit(id=a.id, customer=a.customer, customer_id=a.customer_id, type=a.type, start=a.start,
                            end=a.end, scope_ref=a.scope_ref))
        print(f"Created audit {a.id}.")
    elif a.cmd == "list":
        for aid, cust, kind, start, end, closed in store.q(
                "SELECT id, customer, type, start, end, closed FROM audits ORDER BY created"):
            print(f"{aid:<24} {kind:<9} {start} to {end}  {'closed' if closed else 'open':<6}  {cust}")
    elif a.cmd == "close":
        print(f"Closed. Deleted {close(store, a.id)} kept pointer path(s).")


if __name__ == "__main__":
    main()
