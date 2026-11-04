"""Tier 0 (naive) and Tier 1 (humanized) scripted bots.

  naive      : teleporting clicks, fixed timing, fill() for text. The lazy bot.
  humanized  : Bezier mouse paths, Gaussian reaction times, per-key typing
               delays. The bot that's trying to look human.

Both are labeled "script" in the dataset.

Usage:
  python -m zoo.scripted_bots --tier naive --env game --n 5
  python -m zoo.scripted_bots --tier humanized --env quiz --n 5 --headed
"""
from __future__ import annotations

import argparse
import random
import time

from playwright.sync_api import TimeoutError as PWTimeout
from playwright.sync_api import sync_playwright

from .common import BASE, bezier_path, check_target, env_url, is_done, new_page, wait_flush

ANSWERS = ["race conditions", "1024", "Raft", "Paxos", "deadlock", "ordering"]


class Pointer:
    """Tracks the pointer so humanized moves start where the last one ended."""

    def __init__(self, page, humanized: bool):
        self.page, self.h = page, humanized
        self.x, self.y = random.uniform(300, 900), random.uniform(200, 600)
        if humanized:
            page.mouse.move(self.x, self.y)

    def click(self, x, y):
        if self.h:
            # occasional overshoot then correction
            if random.random() < 0.3:
                ox, oy = x + random.uniform(-18, 18), y + random.uniform(-18, 18)
                for px, py in bezier_path(self.x, self.y, ox, oy):
                    self.page.mouse.move(px, py)
                    time.sleep(random.uniform(0.004, 0.012))
                self.x, self.y = ox, oy
            for px, py in bezier_path(self.x, self.y, x, y):
                self.page.mouse.move(px, py)
                time.sleep(random.uniform(0.004, 0.012))
            self.page.mouse.down()
            time.sleep(random.uniform(0.05, 0.13))
            self.page.mouse.up()
        else:
            self.page.mouse.click(x, y)  # teleport + instant click
        self.x, self.y = x, y

    def click_el(self, locator):
        b = locator.bounding_box()
        if not b:
            return
        if self.h:
            x = b["x"] + b["width"] * random.uniform(0.3, 0.7)
            y = b["y"] + b["height"] * random.uniform(0.3, 0.7)
        else:
            x, y = b["x"] + b["width"] / 2, b["y"] + b["height"] / 2
        self.click(x, y)


def type_text(page, text: str, humanized: bool, locator):
    if not humanized:
        locator.fill(text)  # no key events at all
        return
    for ch in text:
        page.keyboard.down(ch)
        time.sleep(max(0.03, random.gauss(0.09, 0.03)))
        page.keyboard.up(ch)
        time.sleep(max(0.02, random.gauss(0.12, 0.06)))


def reaction(humanized: bool):
    if humanized:
        time.sleep(min(1.2, max(0.18, random.gauss(0.38, 0.09))))
    else:
        time.sleep(0.05)


def answer_challenge(page, humanized: bool) -> bool:
    """A DOM-reading bot can read the challenge text, so the humanized tier does.
    The naive tier ignores it, like most scripts written against the game alone."""
    if not humanized or not page.locator("#challenge").is_visible():
        return False
    key = page.locator("#chText").inner_text().replace("Press", "").strip()
    time.sleep(min(1.6, max(0.35, random.gauss(0.7, 0.2))))
    page.keyboard.press(key)
    return True


def play_game(page, ptr: Pointer, humanized: bool):
    ptr.click_el(page.locator("#start"))
    while not is_done(page):
        if answer_challenge(page, humanized):
            continue
        try:
            page.wait_for_selector("#target, #challenge[style*=flex]", timeout=5000)
        except PWTimeout:
            continue
        if page.locator("#challenge").is_visible():
            time.sleep(0.1)  # naive tier: wait the challenge out
            continue
        reaction(humanized)
        t = page.locator("#target")
        if t.count():
            ptr.click_el(t)
        if not humanized:
            time.sleep(0.05)


def take_quiz(page, ptr: Pointer, humanized: bool):
    while not is_done(page):
        reaction(humanized)
        if humanized:
            time.sleep(random.uniform(1.0, 3.0))  # "reading" the question
        radios = page.locator("input[name=a]")
        if radios.count():
            ptr.click_el(page.locator("label.opt").nth(random.randrange(radios.count())))
        else:
            box = page.locator("#answer")
            ptr.click_el(box)
            type_text(page, random.choice(ANSWERS), humanized, box)
        reaction(humanized)
        ptr.click_el(page.locator("#next"))
        time.sleep(0.2)


def run(tier: str, env: str, n: int, headed: bool, base: str):
    check_target(base)
    humanized = tier == "humanized"
    with sync_playwright() as p:
        browser = p.chromium.launch(headless=not headed)
        for i in range(n):
            ctx, page = new_page(browser, tier)
            page.goto(env_url(env, "script", base))
            page.wait_for_function("window.Flinch && Flinch.sid")
            ptr = Pointer(page, humanized)
            (play_game if env == "game" else take_quiz)(page, ptr, humanized)
            wait_flush(page)
            print(f"[{tier}] {env} session {i + 1}/{n}: {page.evaluate('Flinch.sid')}")
            ctx.close()
        browser.close()


if __name__ == "__main__":
    ap = argparse.ArgumentParser()
    ap.add_argument("--tier", choices=["naive", "humanized"], required=True)
    ap.add_argument("--env", choices=["game", "quiz"], default="game")
    ap.add_argument("--n", type=int, default=3)
    ap.add_argument("--headed", action="store_true")
    ap.add_argument("--base", default=BASE)
    a = ap.parse_args()
    run(a.tier, a.env, a.n, a.headed, a.base)
