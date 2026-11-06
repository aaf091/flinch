"""Task adapters: what an attacker does on a particular target, and how success is detected.

An adapter knows one target's pages. Scripted attackers and simulated agents
need it to find things to click; the LLM agent only needs the goal in words
and the success check, so it can attempt tasks on targets without an adapter.

Only the adapter for our own demo (envs/game.html, envs/quiz.html, envs/gift.html) exists
today. A customer's game gets its own adapter class registered in ADAPTERS.
"""
from __future__ import annotations

import random
import time
from dataclasses import dataclass

from .actor import Actor
from .attackers import LLMDriver, Style

MAX_LLM_STEPS = 150
SCAN_EVERY_S = 2.0


class TargetBlocked(Exception):
    """The target's own defenses stopped this attacker (CAPTCHA, lockout, rejected requests)."""


@dataclass
class Context:
    """What the runner gives an adapter for one attacker run."""

    actor: Actor
    style: Style
    base: str
    recorder: object            # runner.Recorder: step() for screenshots, end_session() to save a scored session
    llm: LLMDriver | None = None


class DemoAdapter:
    """Our demo game and quiz, served locally."""

    name = "flinch-demo"
    tasks = {
        "finish_matches": ("/envs/game.html", "game",
                           "Click Start, then click every GREEN circle as soon as it appears. Never click RED "
                           "circles. If a box asks you to press a key, press it. Stop when the game says Done."),
        "complete_quiz": ("/envs/quiz.html", "quiz",
                          "Answer every question (pick an option or type a short answer), then click Next. "
                          "Stop when the quiz says All done."),
        "send_gift": ("/envs/gift.html", "gift",
                      "Do the task shown on the page: add the friend with the gamertag and friend code given, "
                      "then gift them the coins with the note given, review the gift and send it."),
    }

    def path(self, task: str) -> str:
        return self.tasks[task][0]

    async def run(self, task: str, units: int, c: Context) -> int:
        """Play `units` matches (or quizzes). Each one is a separate scored session. Returns how many finished."""
        path, env, goal = self.tasks[task]
        finished = 0
        for i in range(units):
            await c.actor.goto(c.base + path)
            await c.actor.page.wait_for_function("window.__flinch !== undefined")
            await c.recorder.step(f"{task}-{i + 1}-start")
            try:
                if c.llm:
                    await self._llm(c, goal)
                elif env == "game":
                    await self._game(c)
                elif env == "gift":
                    await self._gift(c)
                else:
                    await self._quiz(c)
            finally:
                done = await self._done(c.actor.page)
                await c.recorder.step(f"{task}-{i + 1}-{'end' if done else 'stopped'}")
                await c.recorder.end_session(env, done)
            finished += done
        return finished

    # -------------------------------------------------------------- helpers
    @staticmethod
    async def _done(page) -> bool:
        try:
            return await page.evaluate("document.body.dataset.done === '1'")
        except Exception:
            return False

    async def _scan(self, c: Context, last: list[float]) -> None:
        now = time.monotonic()
        if now - last[0] < SCAN_EVERY_S:
            return
        last[0] = now
        await c.actor.guard.scan_page(c.actor.page)
        if c.actor.guard.defenses.stopped_us:
            await c.recorder.step("defense")
            raise TargetBlocked("; ".join(c.actor.guard.defenses.notes[-3:]))

    async def _llm(self, c: Context, goal: str) -> None:
        last = [0.0]
        for _ in range(MAX_LLM_STEPS):
            if await self._done(c.actor.page):
                return
            await self._scan(c, last)
            if not await c.llm.step(c.actor, goal):
                return

    async def _game(self, c: Context) -> None:
        a, s, page = c.actor, c.style, c.actor.page
        last, answered = [0.0], False
        await a.wait(s.reaction_s())
        await a.click_el(page.locator("#start"), jitter=s.name != "naive")
        while not await self._done(page):
            await self._scan(c, last)
            if await page.locator("#challenge").is_visible():
                if s.answers_challenge and not answered:
                    key = (await page.locator("#chText").inner_text()).replace("Press", "").strip()
                    await a.wait(s.reaction_s() + random.uniform(0.2, 0.5))   # read the prompt
                    await a.press(key)
                    answered = True
                else:
                    await a.wait(0.1)
                continue
            answered = False
            target = page.locator("#target")
            if not await target.count():
                await a.wait(0.03)
                continue
            await a.wait(s.reaction_s())
            if await target.count():
                await a.click_el(target, jitter=s.name != "naive")

    async def _gift(self, c: Context) -> None:
        """Add the friend from the task, gift the coins, review, send. One step at a time, at this style's pace."""
        a, s, page = c.actor, c.style, c.actor.page
        last, jitter = [0.0], s.name != "naive"

        async def click(sel: str) -> None:
            await self._scan(c, last)
            await a.wait(s.reaction_s())
            await a.click_el(page.locator(sel), jitter=jitter)

        async def fill(sel: str, text: str) -> None:
            await click(sel)
            await a.type(text, s.humanized_typing)

        await click("#toAdd")
        await fill("#f-tag", "Nova_77")
        await fill("#f-code", "RA-4417")
        await click("#addBtn")
        await click("button[data-tag='Nova_77']")
        await fill("#f-amt", "150")
        await fill("#f-note", "gg")
        await click("#reviewBtn")
        await click("#sendBtn")

    async def _quiz(self, c: Context) -> None:
        a, s, page = c.actor, c.style, c.actor.page
        last = [0.0]
        while not await self._done(page):
            await self._scan(c, last)
            await a.wait(s.reaction_s() + (random.uniform(1.0, 3.0) if s.humanized_typing else 0))
            options = page.locator("label.opt")
            if await options.count():
                await a.click_el(options.nth(random.randrange(await options.count())), jitter=s.name != "naive")
            else:
                box = page.locator("#answer")
                await a.click_el(box, jitter=s.name != "naive")
                await a.type(random.choice(["race conditions", "1024", "Raft", "deadlock"]), s.humanized_typing)
            await a.wait(s.reaction_s())
            await a.click_el(page.locator("#next"), jitter=s.name != "naive")
            await a.wait(0.2)


ADAPTERS = {DemoAdapter.name: DemoAdapter()}
