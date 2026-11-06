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


ARENA = {"left": 100.0, "top": 120.0, "w": 960.0, "h": 600.0}


def aim_events(kind: str = "human", rng: random.Random | None = None, locked: bool = False,
               flicks: int = 30, gates: int = 20) -> list:
    """A synthetic aim-trainer session (envs/aim.html event format).

    kind: human (reaction, Fitts-law move time, overshoot, pause before firing),
          snap (jumps onto each target and fires at once) or trigger (human-like aim,
          fires the instant it is on target). Positions are whole pixels, so a locked
          session (movement deltas, frozen click positions) carries exactly the same
          path as an unlocked one.
    """
    import math

    rng = rng or random.Random(0)
    a = ARENA
    ev = [[0.0, "ge", "game_start", {"seed": 1, "flicks": flicks, "gates": gates, "tracks": 2, **a}, 1]]
    if locked:
        ev.append([5.0, "ge", "lock", {"on": True}, 1])
    t, x, y = 200.0, a["left"] + a["w"] / 2, a["top"] + a["h"] / 2
    path: list[tuple[float, float, float]] = []

    def inside(px: float, py: float) -> tuple[int, int]:
        """The game keeps the crosshair inside the arena."""
        return (round(min(max(px, a["left"]), a["left"] + a["w"])), round(min(max(py, a["top"]), a["top"] + a["h"])))

    def move_to(t0: float, tx: float, ty: float, dur: float, over: float) -> float:
        nonlocal x, y
        n = max(2, int(dur / 16))
        ox, oy = x + (tx - x) * (1 + over), y + (ty - y) * (1 + over)
        sx, sy = x, y
        for i in range(1, n + 1):
            s = i / n
            p = 10 * s ** 3 - 15 * s ** 4 + 6 * s ** 5
            px, py = sx + (ox - sx) * p, sy + (oy - sy) * p
            path.append((t0 + 16 * i, *inside(px + rng.gauss(0, 0.8), py + rng.gauss(0, 0.8))))
        t1 = t0 + 16 * n
        if over:
            for i in range(1, 6):
                path.append((t1 + 16 * i, *inside(ox + (tx - ox) * i / 5, oy + (ty - oy) * i / 5)))
            t1 += 80
        path.append((t1 + 16, *inside(tx, ty)))
        x, y = path[-1][1], path[-1][2]
        return t1 + 16

    def target(i: int, mode: str, tx: float, ty: float, r: float) -> None:
        nonlocal t, x, y
        ev.append([t, "ge", "target_spawn", {"i": i, "mode": mode, "x": tx, "y": ty, "r": r, "cx": x, "cy": y}, 1])
        d = math.hypot(tx - x, ty - y)
        if kind == "snap":
            hit_t = t + max(20.0, rng.gauss(35, 4))
            path.append((hit_t - 1, *inside(tx, ty)))
            x, y = path[-1][1], path[-1][2]
        else:
            react = max(140.0, rng.gauss(230 if kind == "human" else 260, 40))
            dur = max(60.0, 100 + 110 * math.log2(d / (2 * r) + 1) + rng.gauss(0, 30))
            over = rng.uniform(0.04, 0.12) if mode == "flick" and rng.random() < 0.45 and d > 3 * r else 0.0
            start = len(path)
            arrive = move_to(t + react, tx + rng.uniform(-0.4, 0.4) * r, ty + rng.uniform(-0.4, 0.4) * r, dur, over)
            if kind == "human":
                hit_t = arrive + max(30.0, rng.gauss(120, 40))
            else:   # trigger: fire the moment the crosshair is first on the target
                j = next(k for k in range(start, len(path)) if math.hypot(path[k][1] - tx, path[k][2] - ty) <= r)
                del path[j + 1:]
                x, y = path[-1][1], path[-1][2]
                hit_t = path[-1][0] + rng.uniform(1, 8)
        off = round(math.hypot(x - tx, y - ty) / r, 3)
        ev.append([hit_t, "ge", "target_hit", {"i": i, "mode": mode, "ms": round(hit_t - t), "off": off}, 1])
        ev.append([hit_t, "md", x, y, 1])
        ev.append([hit_t + 70, "mu", x, y, 1])
        t = hit_t + rng.uniform(250, 700)

    ev.append([t - 10, "ge", "mode_start", {"mode": "flick"}, 1])
    for i in range(flicks):
        r = rng.choice([14, 20, 28])
        target(i, "flick", a["left"] + rng.uniform(0.08, 0.92) * a["w"], a["top"] + rng.uniform(0.12, 0.9) * a["h"], r)
    ev.append([t - 10, "ge", "mode_start", {"mode": "gate"}, 1])
    for i in range(gates):
        t += rng.uniform(1000, 3500)
        target(i, "gate", *inside(x + rng.uniform(-50, 50), y + rng.uniform(-50, 50)), 26)
    for i in range(2):
        err = rng.uniform(0.6, 1.2) if kind != "snap" else 0.1
        ev.append([t, "ge", "track_end", {"i": i, "on": 0.6, "held": 0.98, "err": err, "err_sd": err / 2, "n": 180}, 1])
        t += 3500
    ev.append([t, "ge", "game_end", {"hits": flicks + gates}, 1])

    if locked:
        # The SDK under pointer lock: movement deltas only, clicks keep the frozen cursor position.
        px, py = ARENA["left"] + ARENA["w"] / 2, ARENA["top"] + ARENA["h"] / 2
        for pt, mx, my in path:
            ev.append([pt, "ml", mx - px, my - py, 1])
            px, py = mx, my
        ev = [e if e[1] not in ("md", "mu") else [e[0], e[1], 640, 400, 1] for e in ev]
    else:
        ev += [[pt, "mm", mx, my, 1] for pt, mx, my in path]
    return sorted(ev, key=lambda e: e[0])
