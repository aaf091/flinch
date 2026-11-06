"""Aimbots for our own aim trainer (envs/aim.html), run through the scoped red-team runner.

  aimbot-snap       finds the target and jumps the crosshair straight onto it, almost instantly.
                    The crude baseline, like a memory-reading aimbot with no smoothing.
  aimbot-vision     finds targets only from screen pixels (by color), then moves on a smooth,
                    slightly curved path of fixed length after a set reaction delay. A stand-in
                    for external computer-vision aimbots.
  aimbot-humanized  the vision aimbot plus human-like touches: reaction times drawn from a human
                    range, move time that grows with distance, overshoot and correction, hand
                    tremor and shots away from the exact center. The hard case.
  triggerbot        a simulated human does the aiming (the same human-like motion model, but
                    slower and less precise) and the bot fires the instant the crosshair is on
                    the target. Common in real cheating, and subtle.

All four are simulated: the motion models are ours, not recordings of real cheats, and
reports label them that way. Every one of them sees the game the same way: it reads the
trainer's canvas pixels and looks for the target color, the equivalent of a screen
capture. None reads game state, and the color finder only recognizes our trainer's
targets, so this is not a general-purpose cheat. It can only run against targets inside
a signed scope, like every other attacker (redteam/run.py).
"""
from __future__ import annotations

import math
import random
import time
from dataclasses import dataclass

from .actor import Actor

# Reads the trainer's canvas the way a screen capture would and returns the centroid of
# target-colored pixels in page coordinates. Nothing else on the page is read.
FIND_JS = """() => {
  const c = document.getElementById("arena");
  if (!c || !c.width) return null;
  const w = c.width, h = c.height, d = c.getContext("2d").getImageData(0, 0, w, h).data;
  let sx = 0, sy = 0, n = 0, x0 = 1e9, x1 = -1;
  for (let y = 0; y < h; y += 3) for (let x = 0; x < w; x += 3) {
    const i = (y * w + x) * 4;
    if (Math.abs(d[i] - 255) < 14 && Math.abs(d[i + 1] - 77) < 14 && Math.abs(d[i + 2] - 109) < 14) {
      sx += x; sy += y; n++; if (x < x0) x0 = x; if (x > x1) x1 = x;
    }
  }
  if (n < 4) return null;
  const b = c.getBoundingClientRect(), k = b.width / w;
  return { x: b.left + (sx / n) * k, y: b.top + (sy / n) * k, r: Math.max(4, ((x1 - x0) / 2 + 1.5) * k) };
}"""

STEP_S = 0.008          # one mouse move per 8 ms while moving (about 125 Hz, a common mouse rate)
POLL_S = 0.012          # how often a bot looks at the screen while waiting


@dataclass(frozen=True)
class Aim:
    """How one aimbot moves. Times in seconds."""

    reaction: tuple[float, float]        # gauss(mean, sd) before moving
    move: str                            # teleport | fixed | fitts
    move_s: tuple[float, float] = (0.12, 0.0)   # fixed: gauss duration; fitts: (a, b) in a + b * ID
    overshoot: tuple[float, float] = (0.0, 0.0)  # uniform share of the distance to overshoot by
    overshoot_p: float = 0.0             # chance of overshooting on a flick
    tremor_px: float = 0.0
    aim_spread: float = 0.0              # aim point anywhere within this share of the radius
    settle: tuple[float, float] = (0.0, 0.0)    # gauss pause between arriving and firing
    trigger: bool = False                # fire the instant the crosshair enters the target
    track_gain: float = 1.0              # share of the remaining tracking error closed per look
    track_lag_s: float = 0.0


AIMS = {
    "aimbot-snap": Aim(reaction=(0.03, 0.005), move="teleport"),
    "aimbot-vision": Aim(reaction=(0.16, 0.015), move="fixed", move_s=(0.12, 0.004), track_gain=0.8),
    "aimbot-humanized": Aim(reaction=(0.25, 0.05), move="fitts", move_s=(0.09, 0.07), overshoot=(0.04, 0.12),
                            overshoot_p=0.55, tremor_px=0.9, aim_spread=0.45, settle=(0.07, 0.03),
                            track_gain=0.45, track_lag_s=0.03),
    "triggerbot": Aim(reaction=(0.27, 0.06), move="fitts", move_s=(0.11, 0.09), overshoot=(0.05, 0.15),
                      overshoot_p=0.6, tremor_px=1.4, aim_spread=0.7, trigger=True,
                      track_gain=0.35, track_lag_s=0.05),
}


def _g(ms: tuple[float, float], low: float = 0.0) -> float:
    return max(low, random.gauss(*ms))


def min_jerk(x0: float, y0: float, x1: float, y1: float, dur: float, bend: float = 0.0,
             tremor: float = 0.0) -> list[tuple[float, float]]:
    """A hand-like reach: minimum-jerk speed profile (slow, fast, slow), slightly curved."""
    n = max(2, round(dur / STEP_S))
    dx, dy = x1 - x0, y1 - y0
    d = math.hypot(dx, dy) or 1.0
    nx, ny = -dy / d, dx / d
    pts = []
    for i in range(1, n + 1):
        s = i / n
        p = 10 * s ** 3 - 15 * s ** 4 + 6 * s ** 5
        off = bend * d * math.sin(math.pi * s)
        j = tremor if i < n else 0.0
        pts.append((x0 + dx * p + nx * off + random.gauss(0, j), y0 + dy * p + ny * off + random.gauss(0, j)))
    return pts


class Aimbot:
    def __init__(self, name: str, actor: Actor):
        self.name, self.a, self.p = name, actor, AIMS[name]

    async def find(self) -> dict | None:
        try:
            return await self.a.page.evaluate(FIND_JS)
        except Exception:      # page navigating
            return None

    def path(self, tx: float, ty: float, r: float) -> list[tuple[float, float]]:
        """The crosshair path onto a target at (tx, ty) with radius r."""
        p, x0, y0 = self.p, self.a.x, self.a.y
        ang, rad = random.uniform(0, 2 * math.pi), r * p.aim_spread * math.sqrt(random.random())
        ax, ay = tx + rad * math.cos(ang), ty + rad * math.sin(ang)
        if p.move == "teleport":
            return [(ax, ay)]
        d = math.hypot(ax - x0, ay - y0)
        if p.move == "fixed":
            return min_jerk(x0, y0, ax, ay, _g(p.move_s, 0.04), bend=random.uniform(-0.04, 0.04))
        ident = math.log2(d / (2 * r) + 1)
        dur = max(0.06, p.move_s[0] + p.move_s[1] * ident + random.gauss(0, 0.025))
        if random.random() < p.overshoot_p and d > 3 * r:
            k = 1 + random.uniform(*p.overshoot)
            ox, oy = x0 + (ax - x0) * k, y0 + (ay - y0) * k
            first = min_jerk(x0, y0, ox, oy, dur, bend=random.uniform(-0.08, 0.08), tremor=p.tremor_px)
            back = min_jerk(ox, oy, ax, ay, random.uniform(0.06, 0.13), tremor=p.tremor_px)
            return first + back
        return min_jerk(x0, y0, ax, ay, dur, bend=random.uniform(-0.08, 0.08), tremor=p.tremor_px)

    async def flick(self, t: dict) -> None:
        """React, move onto the target and fire."""
        p = self.p
        await self.a.wait(_g(p.reaction, 0.01))
        now = await self.find()                # look again: the target is where it is now
        if not now:                            # gone (timed out) while reacting
            return
        pts = self.path(now["x"], now["y"], now["r"])
        if p.trigger:                          # fire at the first point on the target
            for i, (x, y) in enumerate(pts):
                if math.hypot(x - now["x"], y - now["y"]) <= now["r"] * 0.9:
                    pts = pts[:i + 1]
                    break
        await self.a.aim(pts, STEP_S, fire=True, settle_s=_g(p.settle) if not p.trigger else 0.0)

    async def track(self, t: dict, until: float) -> None:
        """Hold the button and follow the moving target until it disappears."""
        p, missing = self.p, 0
        await self.a.wait(_g(p.reaction, 0.01))
        if not await self.a.hold(True):
            return
        try:
            while time.monotonic() < until and missing < 6:
                now = await self.find()
                if not now:
                    missing += 1
                    await self.a.wait(POLL_S)
                    continue
                missing = 0
                await self.a.wait(p.track_lag_s)
                await self.a.follow(self.a.x + (now["x"] - self.a.x) * p.track_gain + random.gauss(0, p.tremor_px * 2),
                                    self.a.y + (now["y"] - self.a.y) * p.track_gain + random.gauss(0, p.tremor_px * 2))
        finally:
            await self.a.hold(False)
