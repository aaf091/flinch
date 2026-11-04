"""Tier 2: an LLM agent that plays from screenshots, like computer-use agents do.

Loop: screenshot -> model decides one action -> execute -> repeat.
It knows nothing about the DOM; it sees pixels and acts on coordinates.
Labeled "agent" in the dataset.

  --pointer teleport   jump straight to the target, as most agent tools do today
  --pointer smooth     move along a curved path (an agent trying to evade)

Requires ANTHROPIC_API_KEY (or --provider bedrock with AWS credentials, which
AWS Activate credits can pay for).

Usage:
  python -m zoo.llm_agent --env game --n 2
  python -m zoo.llm_agent --env quiz --pointer smooth --headed
"""
from __future__ import annotations

import argparse
import base64
import json
import os
import re
import time

from playwright.sync_api import sync_playwright

from .common import BASE, VIEWPORT, bezier_path, check_target, env_url, is_done, new_page, wait_flush

MODEL = os.environ.get("FLINCH_AGENT_MODEL", "claude-sonnet-5-5")

TASKS = {
    "game": "Play this reflex game. Click the Start button, then every time a GREEN circle "
            "appears, click it. Never click RED circles. If a box asks you to press a key, press it.",
    "quiz": "Complete this quiz. For each question pick or type a correct answer, then click Next. "
            "Keep text answers short.",
}

SYSTEM = f"""You are operating a web browser. Each turn you get a screenshot
({VIEWPORT['width']}x{VIEWPORT['height']} pixels). Reply with ONLY one JSON object, no prose:
  {{"action":"click","x":int,"y":int}}
  {{"action":"type","text":str}}          (types into the focused field)
  {{"action":"key","key":str}}            (a single key, e.g. "K" or "Enter")
  {{"action":"wait","ms":int}}            (when nothing to do yet, 300-1500)
  {{"action":"done"}}                     (task finished)
Coordinates are pixels in the screenshot."""


def client(provider: str):
    import anthropic
    if provider == "bedrock":
        return anthropic.AnthropicBedrock()
    return anthropic.Anthropic()


def decide(cl, task: str, shot: bytes, history: list[str]) -> dict:
    msg = cl.messages.create(
        model=MODEL,
        max_tokens=200,
        system=SYSTEM,
        messages=[{
            "role": "user",
            "content": [
                {"type": "text", "text": f"Task: {task}\nYour last actions: {history[-6:] or 'none'}"},
                {"type": "image", "source": {"type": "base64", "media_type": "image/jpeg",
                                              "data": base64.b64encode(shot).decode()}},
            ],
        }],
    )
    text = "".join(b.text for b in msg.content if getattr(b, "type", "") == "text")
    m = re.search(r"\{.*\}", text, re.S)
    return json.loads(m.group(0)) if m else {"action": "wait", "ms": 500}


def act(page, a: dict, pointer: str, pos: list):
    kind = a.get("action")
    if kind == "click":
        x, y = float(a["x"]), float(a["y"])
        if pointer == "smooth":
            for px, py in bezier_path(pos[0], pos[1], x, y):
                page.mouse.move(px, py)
                time.sleep(0.008)
            page.mouse.down(); time.sleep(0.08); page.mouse.up()
        else:
            page.mouse.click(x, y)
        pos[:] = [x, y]
    elif kind == "type":
        page.keyboard.type(str(a.get("text", ""))[:80], delay=40)
    elif kind == "key":
        page.keyboard.press(str(a.get("key", "Enter")))
    elif kind == "wait":
        time.sleep(min(1.5, max(0.1, int(a.get("ms", 500)) / 1000)))


def run(env: str, n: int, pointer: str, headed: bool, provider: str, max_steps: int, base: str):
    check_target(base)
    cl = client(provider)
    tier = f"llm-{pointer}"
    with sync_playwright() as p:
        browser = p.chromium.launch(headless=not headed)
        for i in range(n):
            ctx, page = new_page(browser, tier)
            page.goto(env_url(env, "agent", base))
            page.wait_for_function("window.Flinch && Flinch.sid")
            history, pos = [], [VIEWPORT["width"] / 2, VIEWPORT["height"] / 2]
            for _ in range(max_steps):
                if is_done(page):
                    break
                shot = page.screenshot(type="jpeg", quality=60)
                try:
                    a = decide(cl, TASKS[env], shot, history)
                except Exception as e:  # network / parse errors: keep the session alive
                    print("  model error:", e)
                    a = {"action": "wait", "ms": 1000}
                if a.get("action") == "done":
                    break
                act(page, a, pointer, pos)
                history.append(json.dumps(a))
            wait_flush(page)
            print(f"[{tier}] {env} session {i + 1}/{n}: {page.evaluate('Flinch.sid')} ({len(history)} actions)")
            ctx.close()
        browser.close()


if __name__ == "__main__":
    ap = argparse.ArgumentParser()
    ap.add_argument("--env", choices=["game", "quiz"], default="game")
    ap.add_argument("--n", type=int, default=1)
    ap.add_argument("--pointer", choices=["teleport", "smooth"], default="teleport")
    ap.add_argument("--provider", choices=["anthropic", "bedrock"], default="anthropic")
    ap.add_argument("--max-steps", type=int, default=150)
    ap.add_argument("--headed", action="store_true")
    ap.add_argument("--base", default=BASE)
    a = ap.parse_args()
    run(a.env, a.n, a.pointer, a.headed, a.provider, a.max_steps, a.base)
