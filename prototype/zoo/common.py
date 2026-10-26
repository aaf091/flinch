"""Shared helpers for the agent zoo."""
from __future__ import annotations

import math
import random
import time

BASE = "http://localhost:8000"
VIEWPORT = {"width": 1280, "height": 800}


def env_url(env: str, label: str, base: str = BASE, **extra) -> str:
    q = "&".join(f"{k}={v}" for k, v in {"label": label, **extra}.items())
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
