"""What an agent can do in the browser. Every action goes through the Governor
(rate limit, stop signal, audit log) and the Guard (forbidden clicks).

Input events are captured in the page by an injected script with the same
listeners as sdk/flinch.js but no network calls: the runner reads them out of
the page, so we add no traffic to the customer's site and the route guard never
needs to allow our servers. If the page reports app events through
`Flinch.track` (our demo game does), those are captured too.
"""
from __future__ import annotations

import math
import random
import time

from zoo.common import bezier_path

from .control import Governor, Stop
from .guard import Guard

CAPTURE_JS = """(() => {
  if (window.__flinch) return;
  const t0 = performance.now();
  const cap = window.__flinch = { ev: [], fp: null };
  const now = () => Math.round((performance.now() - t0) * 10) / 10;
  const push = (e) => cap.ev.push(e);
  const cls = (k) => !k ? "O" : (k.length === 1 && /[a-z]/i.test(k)) ? "L" : (k.length === 1 && /[0-9]/.test(k)) ? "D"
    : k === " " ? "S" : k === "Enter" ? "E" : k === "Backspace" ? "B" : "O";
  // Same sampling as sdk/flinch.js (one move per 16 ms, deltas under pointer lock), so
  // red-team sessions and real ones are recorded the same way.
  let last = 0, dx = 0, dy = 0;
  addEventListener("mousemove", (e) => { const t = now(), locked = !!document.pointerLockElement;
    if (locked) { dx += e.movementX || 0; dy += e.movementY || 0; }
    if (t - last < 16) return; last = t;
    if (locked) { push([t, "ml", Math.round(dx), Math.round(dy), e.isTrusted ? 1 : 0]); dx = dy = 0; return; }
    push([t, "mm", e.clientX, e.clientY, e.isTrusted ? 1 : 0]); }, { passive: true, capture: true });
  addEventListener("mousedown", (e) => push([now(), "md", e.clientX, e.clientY, e.isTrusted ? 1 : 0]), true);
  addEventListener("mouseup", (e) => push([now(), "mu", e.clientX, e.clientY, e.isTrusted ? 1 : 0]), true);
  addEventListener("keydown", (e) => push([now(), "kd", cls(e.key), 0, e.isTrusted ? 1 : 0]), true);
  addEventListener("keyup", (e) => push([now(), "ku", cls(e.key), 0, e.isTrusted ? 1 : 0]), true);
  addEventListener("scroll", () => push([now(), "sc", Math.round(scrollY), 0, 1]), { passive: true });
  const n = navigator;
  cap.fp = { webdriver: n.webdriver === true, plugins: Math.min((n.plugins || []).length, 1),
             headless_ua: /headless/i.test(n.userAgent), outer_zero: outerWidth === 0 || outerHeight === 0 };
  let F;
  Object.defineProperty(window, "Flinch", { configurable: true, get() { return F; }, set(v) {
    if (v && typeof v.track === "function") {
      const track = v.track;
      v.track = function (name, payload) { push([now(), "ge", String(name), payload || {}, 1]);
                                           return track.call(this, name, payload); };
    }
    F = v;
  }});
})();"""


class Actor:
    def __init__(self, agent: str, page, governor: Governor, guard: Guard, stop: Stop, pointer: str):
        self.agent, self.page, self.gov, self.guard, self.stop = agent, page, governor, guard, stop
        self.pointer = pointer                     # teleport | bezier | line
        self.x, self.y = random.uniform(300, 900), random.uniform(200, 600)
        self.actions = 0
        self.refused: list[str] = []

    async def _act(self, action: str, **extra) -> None:
        await self.gov.act(self.agent, action, self.page.url, **extra)
        self.actions += 1

    async def goto(self, url: str) -> None:
        self.stop.check()
        await self.gov.act(self.agent, "navigate", url)
        self.actions += 1
        await self.page.goto(url)

    async def click(self, x: float, y: float, hold_s: float = 0.08) -> bool:
        """Move (in this agent's pointer style) and click. False if the click was refused."""
        self.stop.check()
        forbidden = await self.guard.check_click(self.page, x, y)
        if forbidden:
            self.refused.append(forbidden)
            self.gov.log.write("refused", self.agent, self.page.url, action="click", x=round(x), y=round(y),
                               rule=forbidden)
            return False
        await self._act("click", x=round(x), y=round(y))
        if self.pointer == "teleport":
            await self.page.mouse.click(x, y)
        else:
            if self.pointer == "line":
                n = max(8, int(math.hypot(x - self.x, y - self.y) / 14))
                pts = [(self.x + (x - self.x) * i / n, self.y + (y - self.y) * i / n) for i in range(1, n + 1)]
            else:
                pts = bezier_path(self.x, self.y, x, y)
            for px, py in pts:
                self.stop.check()
                await self.page.mouse.move(px, py)
                await self.stop.sleep(random.uniform(0.004, 0.012))
            await self.page.mouse.down()
            await self.stop.sleep(hold_s)
            await self.page.mouse.up()
        self.x, self.y = x, y
        return True

    async def aim(self, pts: list[tuple[float, float]], step_s: float, fire: bool = False, settle_s: float = 0.0,
                  action: str = "aim") -> bool:
        """Move along `pts` (one mouse move per point, `step_s` apart) and optionally fire at the end.
        One governed action, like a click. False if the shot was refused."""
        self.stop.check()
        x, y = pts[-1]
        if fire:
            forbidden = await self.guard.check_click(self.page, x, y)
            if forbidden:
                self.refused.append(forbidden)
                self.gov.log.write("refused", self.agent, self.page.url, action="shoot", x=round(x), y=round(y),
                                   rule=forbidden)
                return False
        await self._act("shoot" if fire else action, x=round(x), y=round(y))
        # Keep to wall-clock time: a mouse move takes about one frame in the browser, so when
        # we fall behind, skip points (never the last) instead of stretching the movement.
        t0 = time.monotonic()
        for i, (px, py) in enumerate(pts):
            self.stop.check()
            due, last = (i + 1) * step_s, i == len(pts) - 1
            if not last and time.monotonic() - t0 > due + step_s:
                continue
            await self.page.mouse.move(px, py)
            await self.stop.sleep(due - (time.monotonic() - t0))
        self.x, self.y = x, y
        if fire:
            await self.stop.sleep(settle_s)
            await self.page.mouse.down()
            await self.stop.sleep(max(0.03, random.gauss(0.07, 0.015)))
            await self.page.mouse.up()
        return True

    async def hold(self, down: bool) -> bool:
        """Press or release the mouse button where the pointer is (tracking drills).
        Releasing always works, even while stopping. False if the press was refused."""
        if not down:
            await self.page.mouse.up()
            return True
        self.stop.check()
        forbidden = await self.guard.check_click(self.page, self.x, self.y)
        if forbidden:
            self.refused.append(forbidden)
            self.gov.log.write("refused", self.agent, self.page.url, action="hold", rule=forbidden)
            return False
        await self._act("hold", x=round(self.x), y=round(self.y))
        await self.page.mouse.down()
        return True

    async def follow(self, x: float, y: float) -> None:
        """One mouse move while the button is held. Only between hold(True) and hold(False):
        the hold is the governed action, as a drag is one action for a person."""
        self.stop.check()
        await self.page.mouse.move(x, y)
        self.x, self.y = x, y

    async def click_el(self, locator, jitter: bool = True) -> bool:
        b = await locator.bounding_box()
        if not b:
            return False
        fx, fy = (random.uniform(0.3, 0.7), random.uniform(0.3, 0.7)) if jitter else (0.5, 0.5)
        return await self.click(b["x"] + b["width"] * fx, b["y"] + b["height"] * fy)

    async def press(self, key: str) -> bool:
        self.stop.check()
        if key in ("Enter", " "):
            forbidden = await self.guard.check_click(self.page, None, None, key=key)
            if forbidden:
                self.refused.append(forbidden)
                self.gov.log.write("refused", self.agent, self.page.url, action="press", key=key, rule=forbidden)
                return False
        await self._act("press", key=key if len(key) > 1 else "character")
        await self.page.keyboard.press(key)
        return True

    async def type(self, text: str, humanized: bool) -> None:
        """Typed text is logged by length only."""
        await self._act("type", chars=len(text))
        if not humanized:
            await self.page.keyboard.insert_text(text)
            return
        for ch in text:
            await self.page.keyboard.down(ch)
            await self.stop.sleep(max(0.03, random.gauss(0.09, 0.03)))
            await self.page.keyboard.up(ch)
            await self.stop.sleep(max(0.02, random.gauss(0.12, 0.06)))

    async def wait(self, seconds: float) -> None:
        await self.stop.sleep(seconds)

    async def pull_events(self) -> tuple[list, dict]:
        """Events captured since the last pull, and the browser's automation flags."""
        try:
            got = await self.page.evaluate(
                "window.__flinch ? [window.__flinch.ev.splice(0), window.__flinch.fp] : [[], {}]")
        except Exception:
            return [], {}
        return got[0], got[1] or {}

