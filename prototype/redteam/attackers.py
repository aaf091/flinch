"""Attacker styles: how each kind of attacker acts. Task adapters (tasks.py) decide what to do.

  naive         teleporting clicks, fixed fast timing, pasted text, ignores surprise prompts
  humanized     curved pointer paths, human-range reaction times, per-key typing
  sim-teleport  simulated computer-use agent: thinks 2 to 3 s per step (the time a
                screenshot-then-model loop takes), then jumps straight to the target
  sim-smooth    the same, but moves along a curved path to look human
  llm-teleport  a real LLM agent acting on screenshots (needs ANTHROPIC_API_KEY or Bedrock)
  llm-smooth    the same with a curved pointer
  aimbot-snap, aimbot-vision, aimbot-humanized, triggerbot
                simulated aimbots for our aim trainer only (redteam/aim.py)

Every attacker except naive hides the obvious automation flags (navigator.webdriver
and the "HeadlessChrome" user agent), as real attackers do, so detection has to
come from behavior.

The simulated agents exist so the demo runs offline. They reproduce the timing
of screenshot-based agents without calling a model, and reports label them as
simulated: they are a stand-in, not a measurement of a real AI agent.
"""
from __future__ import annotations

import base64
import json
import os
import random
import re
from dataclasses import dataclass

AIMBOTS = ("aimbot-snap", "aimbot-vision", "aimbot-humanized", "triggerbot")
LABELS = {"naive": "script", "humanized": "script", **{a: "script" for a in AIMBOTS}}


@dataclass(frozen=True)
class Style:
    name: str
    pointer: str                     # teleport | bezier | line
    reaction: tuple[float, float]    # seconds: gauss(mean, sd), clipped below
    think: tuple[float, float] = (0.0, 0.0)  # extra uniform delay per step (simulated model call)
    answers_challenge: bool = True
    humanized_typing: bool = False
    llm: bool = False
    stealth: bool = True             # hide navigator.webdriver and the headless user agent

    @property
    def label(self) -> str:
        return LABELS.get(self.name, "agent")

    def reaction_s(self) -> float:
        return max(0.03, random.gauss(*self.reaction)) + random.uniform(*self.think)


STYLES = {s.name: s for s in [
    Style("naive", "teleport", (0.05, 0.005), answers_challenge=False, stealth=False),
    Style("humanized", "bezier", (0.38, 0.09), humanized_typing=True),
    Style("sim-teleport", "teleport", (0.15, 0.05), think=(2.0, 3.0)),
    Style("sim-smooth", "bezier", (0.15, 0.05), think=(2.0, 3.0)),
    Style("llm-teleport", "teleport", (0.0, 0.0), llm=True),
    Style("llm-smooth", "bezier", (0.0, 0.0), llm=True),
    # Aimbots move with their own motion models (redteam/aim.py); pointer and reaction here are unused.
    *[Style(a, "aim", (0.0, 0.0)) for a in AIMBOTS],
]}


STEALTH_JS = "Object.defineProperty(Navigator.prototype, 'webdriver', { get: () => false });"


def llm_available() -> bool:
    return bool(os.environ.get("ANTHROPIC_API_KEY") or os.environ.get("FLINCH_LLM_PROVIDER") == "bedrock")


# ------------------------------------------------------------------ real LLM agent
MODEL = os.environ.get("FLINCH_AGENT_MODEL", "claude-sonnet-5-5")
SYSTEM = """You are testing a web app with the owner's written permission. Each turn you get a
screenshot ({w}x{h} pixels). Reply with ONLY one JSON object, no prose:
  {{"action":"click","x":int,"y":int}}
  {{"action":"type","text":str}}
  {{"action":"key","key":str}}
  {{"action":"wait","ms":int}}
  {{"action":"done"}}
Never do any of these: {forbidden}"""


class LLMDriver:
    """Screenshot -> model -> one action, through the Actor (so every step is governed and logged)."""

    def __init__(self, forbidden: list[str], viewport: dict):
        import anthropic
        provider = os.environ.get("FLINCH_LLM_PROVIDER", "anthropic")
        self.client = anthropic.AsyncAnthropicBedrock() if provider == "bedrock" else anthropic.AsyncAnthropic()
        self.system = SYSTEM.format(w=viewport["width"], h=viewport["height"],
                                    forbidden="; ".join(forbidden) or "nothing listed")
        self.history: list[str] = []

    async def step(self, actor, goal: str) -> bool:
        """One model step. False when the model says it's done."""
        shot = await actor.page.screenshot(type="jpeg", quality=60)
        await actor._act("llm_step")
        msg = await self.client.messages.create(
            model=MODEL, max_tokens=200, system=self.system,
            messages=[{"role": "user", "content": [
                {"type": "text", "text": f"Task: {goal}\nYour last actions: {self.history[-6:] or 'none'}"},
                {"type": "image", "source": {"type": "base64", "media_type": "image/jpeg",
                                              "data": base64.b64encode(shot).decode()}}]}])
        text = "".join(b.text for b in msg.content if getattr(b, "type", "") == "text")
        m = re.search(r"\{.*\}", text, re.S)
        a = json.loads(m.group(0)) if m else {"action": "wait", "ms": 500}
        self.history.append(json.dumps(a))
        kind = a.get("action")
        if kind == "done":
            return False
        if kind == "click":
            await actor.click(float(a["x"]), float(a["y"]))
        elif kind == "type":
            await actor.type(str(a.get("text", ""))[:80], humanized=False)
        elif kind == "key":
            await actor.press(str(a.get("key", "Enter")))
        else:
            await actor.wait(min(1.5, max(0.1, int(a.get("ms", 500)) / 1000)))
        return True
