"""Manage API keys. Only the SHA-256 hash of a key is stored; the key is shown once.

Usage (from prototype/):
  python -m server.keys create --name aadit
  python -m server.keys list
  python -m server.keys revoke 3

These are internal admin keys for Flinch staff (the dev dashboard and relabeling).
Customers get pk_/sk_ keys instead: python -m server.customers.
"""
from __future__ import annotations

import argparse
import time

from .config import Settings
from .store import SCOPES


def main() -> None:
    ap = argparse.ArgumentParser()
    sub = ap.add_subparsers(dest="cmd", required=True)
    c = sub.add_parser("create")
    c.add_argument("--name", required=True)
    c.add_argument("--scope", choices=SCOPES, default="admin")
    sub.add_parser("list")
    r = sub.add_parser("revoke")
    r.add_argument("id", type=int)
    a = ap.parse_args()

    cfg = Settings.from_env()
    store = cfg.store()
    if a.cmd == "create":
        print(store.create_key(a.name, a.scope))
        print("Save this key now. Only its hash is stored, so it can't be shown again.")
    elif a.cmd == "list":
        for kid, name, prefix, scope, created, revoked in store.list_keys():
            state = "revoked" if revoked else "active"
            day = time.strftime("%Y-%m-%d", time.localtime(created))
            print(f"{kid:>3}  {prefix}...  {scope:<6}  {state:<7}  {name}  ({day})")
    elif a.cmd == "revoke":
        print("Revoked." if store.revoke_key(a.id) else "No active key with that id.")


if __name__ == "__main__":
    main()
