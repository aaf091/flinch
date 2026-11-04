"""Central control for a red-team run: one stop signal and one rate limiter for every agent.

Stop: a STOP file in the run folder, Ctrl+C (or SIGTERM), or the end of the
test window sets one shared signal. Every agent checks it before each action
and every wait is interruptible, so agents stop at their next step; the runner
force-closes the browser if anything is still running 4 seconds later.

Governor: every action by every agent goes through `act()`, which enforces
the scope's max actions per minute (a sliding 60-second window shared by all
agents), checks the stop signal, and writes the action to the audit log.
An "action" is a click (including the pointer movement leading to it), a key
press, typed text, a navigation or an LLM step.
"""
from __future__ import annotations

import asyncio
import signal
import time
from collections import deque
from datetime import UTC, datetime
from pathlib import Path

from .log import AuditLog

WATCH_EVERY_S = 0.25
FORCE_AFTER_S = 4.0


class Stopped(Exception):
    """Raised inside an agent when the run has been stopped."""


class Stop:
    def __init__(self) -> None:
        self.event = asyncio.Event()
        self.reason: str | None = None
        self.at: float | None = None

    @property
    def is_set(self) -> bool:
        return self.event.is_set()

    def trigger(self, reason: str) -> None:
        if not self.event.is_set():
            self.reason, self.at = reason, time.time()
            self.event.set()

    def check(self) -> None:
        if self.event.is_set():
            raise Stopped(self.reason)

    async def sleep(self, seconds: float) -> None:
        """Sleep, but wake up and raise Stopped as soon as the run is stopped."""
        if seconds > 0:
            try:
                await asyncio.wait_for(self.event.wait(), timeout=seconds)
            except TimeoutError:
                pass
        self.check()


async def watch(stop: Stop, stop_file: Path, window_end: datetime, log: AuditLog) -> None:
    """Trigger the stop on a STOP file or at the end of the test window."""
    while not stop.is_set:
        if stop_file.exists():
            stop.trigger("STOP file")
        elif datetime.now(UTC) >= window_end:
            stop.trigger("test window ended")
        else:
            await asyncio.sleep(WATCH_EVERY_S)
    log.write("stop", reason=stop.reason)


def install_signals(stop: Stop) -> None:
    loop = asyncio.get_running_loop()
    for sig, name in ((signal.SIGINT, "Ctrl+C"), (signal.SIGTERM, "SIGTERM")):
        loop.add_signal_handler(sig, stop.trigger, name)


def remove_signals() -> None:
    loop = asyncio.get_running_loop()
    for sig in (signal.SIGINT, signal.SIGTERM):
        loop.remove_signal_handler(sig)


class Governor:
    def __init__(self, max_per_minute: int, stop: Stop, log: AuditLog, window_s: float = 60.0):
        self.max, self.window = max_per_minute, window_s
        self.stop, self.log = stop, log
        self.times: deque[float] = deque()
        self.lock = asyncio.Lock()

    async def act(self, agent: str, action: str, url: str | None, **extra) -> None:
        """Wait for a slot under the shared rate limit, then log the action. Raises Stopped."""
        self.stop.check()
        async with self.lock:
            while True:
                now = time.monotonic()
                while self.times and now - self.times[0] >= self.window:
                    self.times.popleft()
                if len(self.times) < self.max:
                    self.times.append(now)
                    break
                await self.stop.sleep(self.window - (now - self.times[0]))
        self.stop.check()
        self.log.write("action", agent, url, action=action, **extra)
