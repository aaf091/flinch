"""Shared helpers for the agent zoo."""
from __future__ import annotations

import math
import os
import random
import time
from urllib.parse import urlencode, urlsplit

from server.config import load_dotenv

BASE = "http://localhost:8000"
VIEWPORT = {"width": 1280, "height": 800}
LOCAL_HOSTS = {"localhost", "127.0.0.1", "::1"}


def check_target(base: str) -> None:
    """The zoo only attacks this machine's own Flinch server for now.

    Any other target will need a valid signed scope file (red-team runner,
    Prompt 2). There is deliberately no flag that skips this check.
    """
    host = urlsplit(base).hostname or ""
    if host not in LOCAL_HOSTS:
        raise SystemExit(f"Refusing to run against {host or base!r}: only local targets are allowed "
                         "until signed scope files are supported.")


def ingest_key() -> str:
    load_dotenv()
    key = os.environ.get("FLINCH_KEY", "")
    if not key:
        raise SystemExit("Set FLINCH_KEY to the lab customer's public key (see .env.example).")
    return key


def env_url(env: str, label: str, base: str = BASE, **extra) -> str:
    check_target(base)
    q = urlencode({"label": label, "key": ingest_key(), **extra})
    return f"{base}/envs/{env}.html?{q}"


def new_page(browser, tier: str):
    """Each zoo session tags its requests with its tier, so labels are traceable."""
    ctx = browser.new_context(viewport=VIEWPORT, extra_http_headers={"x-flinch-tier": tier})
    return ctx, ctx.new_page()


def is_done(page) -> bool:
    return page.evaluate("document.body.dataset.done === '1'")


def wait_flush(page, s: float = 1.6):
    """Give the SDK time to ship its last batch before the context closes."""
    page.evaluate("window.Flinch && Flinch.flush()")
    time.sleep(s)


def bezier_path(x0, y0, x1, y1, n=None):
    """Curved, eased pointer path with small noise, like a hand on a mouse."""
    dist = math.hypot(x1 - x0, y1 - y0)
    n = n or max(12, int(dist / 12))
    # two control points offset perpendicular to the chord
    dx, dy = x1 - x0, y1 - y0
    nx, ny = -dy / (dist + 1e-6), dx / (dist + 1e-6)
    bend = random.uniform(-0.25, 0.25) * dist
    c1 = (x0 + dx * 0.3 + nx * bend, y0 + dy * 0.3 + ny * bend)
    c2 = (x0 + dx * 0.7 + nx * bend * 0.5, y0 + dy * 0.7 + ny * bend * 0.5)
    pts = []
    for i in range(1, n + 1):
        t = i / n
        t = t * t * (3 - 2 * t)  # ease in/out
        x = (1 - t) ** 3 * x0 + 3 * (1 - t) ** 2 * t * c1[0] + 3 * (1 - t) * t ** 2 * c2[0] + t ** 3 * x1
        y = (1 - t) ** 3 * y0 + 3 * (1 - t) ** 2 * t * c1[1] + 3 * (1 - t) * t ** 2 * c2[1] + t ** 3 * y1
        jitter = 1.5 if i < n else 0
        pts.append((x + random.gauss(0, jitter), y + random.gauss(0, jitter)))
    return pts
