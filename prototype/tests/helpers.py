"""Synthetic sessions and API helpers shared by the tests."""
from __future__ import annotations

import json
import random
import secrets

ORIGINS = {"acme": "https://play.acme.test", "beta": "https://beta.example", "flinch-lab": "http://lab.test"}


def new_sid() -> str:
    return secrets.token_urlsafe(16)


def ingest(client, key: str, sid: str, events: list, origin: str | None = None, **extra):
    """POST a batch the way sdk/flinch.js does: text/plain, key in the body, Origin header from the page."""
    headers = {"Content-Type": "text/plain"}
    if origin:
        headers["Origin"] = origin
    return client.post("/v0/ingest", content=json.dumps({"key": key, "sid": sid, "events": events, **extra}),
                       headers=headers)


def bearer(sk: str) -> dict:
    return {"Authorization": f"Bearer {sk}"}


def game_events(rounds: int, rng: random.Random | None = None, period: float = 1000.0) -> list:
    """A synthetic game session: per round a target spawns, the pointer curves to it, a click.
    With rng=None every round is identical, so per-round statistics don't depend on round count."""
    ev, t = [[0.0, "ge", "game_start", {"rounds": rounds}, 1]], 100.0
    x, y = 200.0, 200.0
    for i in range(rounds):
        noise = (lambda s: rng.gauss(0, s)) if rng else (lambda s: 0.0)
        ev.append([t, "ge", "target_spawn", {"i": i}, 1])
        tx, ty = 600.0 + noise(40), 400.0 + noise(40)
        for k in range(1, 13):
            u = k / 12
            ev.append([t + 30 + 25 * k + noise(3), "mm", x + (tx - x) * u + 30 * u * (1 - u) + noise(1.5),
                       y + (ty - y) * u + noise(1.5), 1])
        down = t + 30 + 25 * 12 + 40 + abs(noise(60))
        ev.append([down, "md", tx, ty, 1])
        ev.append([down + 90 + abs(noise(20)), "mu", tx, ty, 1])
        t += period
        ev.append([t - 200, "mm", x, y, 1])  # pointer returns to the start, so rounds stay identical
    ev.append([t, "ge", "game_end", {"rounds": rounds}, 1])
    return ev


def quiz_events(rng: random.Random | None = None) -> list:
    ev, t = [], 0.0
    for i in range(6):
        ev.append([t, "ge", "question_shown", {"i": i}, 1])
        for k in range(5):
            ev.append([t + 2000 + 140 * k, "kd", "L", 0, 1])
            ev.append([t + 2080 + 140 * k, "ku", "L", 0, 1])
        ev.append([t + 2900, "mm", 300, 300, 1])
        ev.append([t + 3000, "mm", 320, 310, 1])
        ev.append([t + 3100, "md", 330, 315, 1])
        ev.append([t + 3180, "mu", 330, 315, 1])
        ms = 3100 + (rng.gauss(0, 600) if rng else 0)
        ev.append([t + 3200, "ge", "answer_submitted", {"i": i, "ms": ms, "len": 5}, 1])
        t += 4000
    ev.append([t, "ge", "quiz_end", {"n": 6}, 1])
    return ev
