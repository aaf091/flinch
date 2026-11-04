"""Manage customers and their keys.

Usage (from prototype/):
  python -m server.customers create --id acme --name "Acme Games" --origin https://play.acme.com --tz America/New_York
  python -m server.customers create --id flinch-lab --name "Flinch lab" --origin http://localhost:8000 --lab
  python -m server.customers list
  python -m server.customers rotate acme              # new pk_ and sk_; the old ones stop working
  python -m server.customers origins acme https://play.acme.com https://beta.acme.com

pk_ (public) goes in the customer's script tag and only allows sending events,
from the customer's allowed origins. sk_ (secret) only allows reading the
customer's own results. Both are shown once; only hashes are stored.
A --lab customer is ours: its pages may label sessions (human/script/agent).
"""
from __future__ import annotations

import argparse
from urllib.parse import urlsplit

from .config import Settings

DEFAULT_PORTS = {"http": 80, "https": 443}


def norm_origin(origin: str | None) -> str | None:
    """scheme://host[:port], lowercase, default port dropped: the form browsers send in Origin."""
    if not origin or origin == "null":
        return None
    u = urlsplit(origin.strip())
    if u.scheme not in DEFAULT_PORTS or not u.hostname or u.path not in ("", "/") or u.query:
        return None
    host = f"[{u.hostname}]" if ":" in u.hostname else u.hostname
    port = "" if u.port in (None, DEFAULT_PORTS[u.scheme]) else f":{u.port}"
    return f"{u.scheme}://{host}{port}"


def clean_origins(origins: list[str]) -> list[str]:
    out = []
    for o in origins:
        n = norm_origin(o)
        if not n:
            raise SystemExit(f"Not an origin (scheme and host, no path): {o!r}")
        out.append(n)
    return out


def _print_keys(pk: str, sk: str) -> None:
    print(f"pk (public, goes in the script tag): {pk}")
    print(f"sk (secret, for reading results):    {sk}")
    print("Save both now. Only their hashes are stored, so they can't be shown again.")


def main() -> None:
    ap = argparse.ArgumentParser()
    sub = ap.add_subparsers(dest="cmd", required=True)
    c = sub.add_parser("create")
    c.add_argument("--id", required=True)
    c.add_argument("--name", required=True)
    c.add_argument("--origin", action="append", required=True, help="allowed origin; repeat for several")
    c.add_argument("--tz", default="UTC", help="time zone for reports, e.g. America/New_York")
    c.add_argument("--rate", type=int, default=20_000, help="requests per minute")
    c.add_argument("--lab", action="store_true", help="our own test pages: labels are accepted")
    sub.add_parser("list")
    r = sub.add_parser("rotate")
    r.add_argument("id")
    o = sub.add_parser("origins")
    o.add_argument("id")
    o.add_argument("origin", nargs="+")
    a = ap.parse_args()

    store = Settings.from_env().store()
    if a.cmd == "create":
        _print_keys(*store.create_customer(a.id, a.name, clean_origins(a.origin), a.tz, a.rate, a.lab))
    elif a.cmd == "list":
        for cu in store.list_customers():
            print(f"{cu['id']:<20} {cu['pk_prefix']}...  {'lab ' if cu['lab'] else ''}{', '.join(cu['origins'])}"
                  f"  ({cu['name']}, {cu['tz']})")
    elif a.cmd == "rotate":
        _print_keys(*store.rotate_keys(a.id))
    elif a.cmd == "origins":
        store.set_origins(a.id, clean_origins(a.origin))
        print("Updated.")


if __name__ == "__main__":
    main()
