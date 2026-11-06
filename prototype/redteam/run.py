"""Run the attacker zoo against a customer's web game, inside a signed scope.

Usage (from prototype/):
  python -m redteam.run --scope scope.yaml --plan plan.yaml [--report report.html]

The run refuses to start unless the scope file is validly signed, complete and
inside its test window (redteam/scope.py). While it runs:
  - every request goes through the scope guard (redteam/guard.py)
  - every action goes through one shared rate limiter and stop signal (redteam/control.py)
  - everything is written to runs/<audit-id>/actions.jsonl (redteam/log.py)
To stop all agents: create runs/<audit-id>/STOP, or press Ctrl+C.

Each attacker run records task success, time taken, what the target's own
defenses did, and a screenshot plus pointer trace at key steps. Every match is
also stored as a Flinch session under the audit's key and scored by the
detector, so the report can show what the target's defenses missed and what
Flinch would have flagged.
"""
from __future__ import annotations

import argparse
import asyncio
import json
import re
import threading
import time
from datetime import datetime
from pathlib import Path

import yaml
from playwright.async_api import async_playwright
from pydantic import BaseModel, ConfigDict, Field, ValidationError

from audit.manage import create
from audit.models import Audit
from server.config import ROOT, Settings
from server.store import Store, pointer_path
from zoo.common import VIEWPORT

from .actor import CAPTURE_JS, Actor
from .attackers import AIMBOTS, STEALTH_JS, STYLES, LLMDriver, llm_available
from .control import FORCE_AFTER_S, Governor, Stop, Stopped, install_signals, remove_signals, watch
from .guard import BROWSER_ARGS, Guard, context_options
from .log import AuditLog
from .scope import Scope, ScopeError, load_scope, scope_hash
from .tasks import ADAPTERS, Context, TargetBlocked

RUNS = ROOT / "runs"


class PlanRun(BaseModel):
    model_config = ConfigDict(extra="forbid")
    attacker: str
    count: int = Field(1, ge=1, le=20)
    task: str
    matches: int = Field(1, ge=1, le=50)   # matches, quizzes or other repeat units of the task


class Plan(BaseModel):
    model_config = ConfigDict(extra="forbid")
    audit_id: str | None = None
    customer_id: str | None = None       # the customer's account, if they have one with us
    target: str
    adapter: str = "flinch-demo"
    headless: bool = True
    runs: list[PlanRun] = Field(min_length=1)


def load_plan(path: Path) -> Plan:
    try:
        return Plan(**yaml.safe_load(Path(path).read_text()))
    except (yaml.YAMLError, ValidationError, TypeError) as e:
        raise SystemExit(f"Plan file is incomplete or malformed: {e}") from None


def check_plan(plan: Plan, scope: Scope) -> None:
    """Every page the plan will open must be inside the signed scope, before anything starts."""
    if plan.adapter not in ADAPTERS:
        raise ScopeError(f"No task adapter called {plan.adapter!r}. Known: {sorted(ADAPTERS)}")
    adapter = ADAPTERS[plan.adapter]
    for r in plan.runs:
        if r.attacker not in STYLES:
            raise ScopeError(f"Unknown attacker {r.attacker!r}. Known: {sorted(STYLES)}")
        if STYLES[r.attacker].llm and not llm_available():
            raise ScopeError(f"{r.attacker} needs ANTHROPIC_API_KEY (or FLINCH_LLM_PROVIDER=bedrock). "
                             "Offline, use sim-teleport or sim-smooth.")
        allowed = adapter.attackers
        if (r.attacker in AIMBOTS) if allowed is None else (r.attacker not in allowed):
            raise ScopeError(f"The {adapter.name} adapter can't run {r.attacker!r}. "
                             "Aimbots only run on flinch-aim, and flinch-aim only runs aimbots.")
        if r.task not in adapter.tasks:
            raise ScopeError(f"The {adapter.name} adapter can't do {r.task!r}. It can do: {sorted(adapter.tasks)}")
        url = plan.target.rstrip("/") + adapter.path(r.task)
        if not scope.allows(url):
            raise ScopeError(f"The plan would open {url}, which is outside the signed scope.")


class Recorder:
    """Screenshots and pointer traces at key steps, and one scored Flinch session per match."""

    def __init__(self, actor: Actor, store: Store, audit: Audit, run_dir: Path, attacker: str, label: str):
        self.actor, self.store = actor, store
        self.audit_id, self.customer_id = audit.id, audit.customer_id or "flinch-lab"
        self.dir = run_dir / actor.agent
        self.dir.mkdir(parents=True, exist_ok=True)
        self.attacker, self.label = attacker, label
        self.events: list = []
        self.fp: dict = {}
        self.steps: list[dict] = []
        self.sids: list[str] = []

    async def _pull(self) -> None:
        ev, fp = await self.actor.pull_events()
        self.events += ev
        self.fp = fp or self.fp

    async def step(self, name: str) -> None:
        try:
            await self._pull()
            shot = self.dir / f"{len(self.steps) + 1:02d}-{name}.jpg"
            await self.actor.page.screenshot(path=shot, type="jpeg", quality=55)
            trace = self.dir / f"{len(self.steps) + 1:02d}-{name}.trace.json"
            trace.write_text(json.dumps(pointer_path(self.events)))
        except Exception:  # page closed while stopping: keep what we have
            return
        self.steps.append({"name": name, "ts": time.time(), "url": self.actor.page.url, "sid": None,
                           "screenshot": str(shot.relative_to(self.dir.parent)),
                           "trace": str(trace.relative_to(self.dir.parent))})
        self.actor.gov.log.write("step", self.actor.agent, self.actor.page.url, step=name)

    async def end_session(self, env: str, done: bool) -> None:
        try:
            await self._pull()
        except Exception:
            pass
        if not self.events:
            return
        sid = self.store.new_session(self.customer_id, "redteam", env, self.label, self.attacker, self.fp, None,
                                     audit_id=self.audit_id)
        self.store.add_batch(sid, self.events)
        self.sids.append(sid)
        for s in self.steps:
            s["sid"] = s["sid"] or sid
        self.events = []


def stealth_ua(version: str) -> str:
    """A normal desktop Chrome user agent, without the "HeadlessChrome" giveaway."""
    return (f"Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7) AppleWebKit/537.36 (KHTML, like Gecko) "
            f"Chrome/{version} Safari/537.36")


async def run_agent(agent: str, entry: PlanRun, plan: Plan, scope: Scope, browser, gov: Governor, stop: Stop,
                    store: Store, audit: Audit, run_dir: Path) -> None:
    style, adapter = STYLES[entry.attacker], ADAPTERS[plan.adapter]
    extra = {"user_agent": stealth_ua(browser.version)} if style.stealth else {}
    context = await browser.new_context(viewport=VIEWPORT, **context_options(), **extra)
    guard = Guard(scope, gov.log, agent)
    await guard.install(context)
    if style.stealth:
        await context.add_init_script(STEALTH_JS)
    await context.add_init_script(CAPTURE_JS)
    actor = Actor(agent, await context.new_page(), gov, guard, stop, style.pointer)
    rec = Recorder(actor, store, audit, run_dir, entry.attacker, style.label)
    llm = LLMDriver([f.description for f in scope.forbidden_actions], VIEWPORT) if style.llm else None
    gov.log.write("agent_start", agent, None, attacker=entry.attacker, task=entry.task, units=entry.matches)
    t0, done, stopped = time.monotonic(), 0, None
    try:
        done = await adapter.run(entry.task, entry.matches,
                                 Context(actor=actor, style=style, base=plan.target.rstrip("/"), recorder=rec, llm=llm))
    except Stopped as e:
        stopped = f"run stopped ({e})"
    except TargetBlocked as e:
        stopped = f"blocked by the target ({e})"
    except asyncio.CancelledError:
        stopped = "force-stopped"
    except Exception as e:  # browser closed under us, page crashed, model error
        stopped = "run stopped" if stop.is_set else f"error: {type(e).__name__}: {str(e)[:200]}"
    finally:
        duration = time.monotonic() - t0
        store.w("INSERT INTO redteam_runs (audit_id, agent, attacker, task, success, units_done, units, duration_s, "
                "defenses, sids, steps, stopped, refused, blocked) VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?)",
                (audit.id, agent, entry.attacker, entry.task, int(done >= entry.matches), done, entry.matches,
                 round(duration, 2), json.dumps(guard.defenses.as_dict()), json.dumps(rec.sids),
                 json.dumps(rec.steps), stopped, len(actor.refused), guard.blocked))
        gov.log.write("agent_end", agent, None, success=done >= entry.matches, units_done=done,
                      duration_s=round(duration, 2), stopped=stopped)
        if stopped != "force-stopped":
            try:
                await context.close()
            except Exception:
                pass


def audit_id_for(plan: Plan, scope: Scope) -> str:
    if plan.audit_id:
        return plan.audit_id
    slug = re.sub(r"[^a-z0-9]+", "-", scope.customer.lower()).strip("-")[:24] or "customer"
    return f"rt-{slug}-{datetime.now():%Y%m%d-%H%M}"


async def run(scope_path: Path, plan_path: Path, *, cfg: Settings | None = None, runs_root: Path = RUNS) -> Audit:
    """Run a plan inside a scope and return the Audit (render it with audit.report)."""
    scope = load_scope(scope_path)
    plan = load_plan(plan_path)
    check_plan(plan, scope)
    cfg = cfg or Settings.from_env()
    store = cfg.store()
    audit = Audit(id=audit_id_for(plan, scope), customer=scope.customer, type="red_team", customer_id=plan.customer_id,
                  start=scope.window.start.date(), end=scope.window.end.date(),
                  scope_ref=f"{Path(scope_path).name} sha256:{scope_hash(Path(scope_path))[:16]}")
    create(store, audit)

    run_dir = runs_root / audit.id
    run_dir.mkdir(parents=True, exist_ok=True)
    log = AuditLog(run_dir / "actions.jsonl")
    log.write("start", None, plan.target, audit=audit.id, scope=Path(scope_path).name,
              scope_sha256=scope_hash(Path(scope_path)), customer=scope.customer,
              authorized_by=scope.authorized_by.model_dump(), window_end=scope.window.end.isoformat(),
              plan=plan.model_dump())
    stop = Stop()
    signals = threading.current_thread() is threading.main_thread()
    if signals:
        install_signals(stop)
    watcher = asyncio.create_task(watch(stop, run_dir / "STOP", scope.window.end, log))
    gov = Governor(scope.max_actions_per_minute, stop, log)
    slots = asyncio.Semaphore(scope.max_concurrent_agents)

    async with async_playwright() as p:
        browser = await p.chromium.launch(headless=plan.headless, args=BROWSER_ARGS)

        async def one(agent: str, entry: PlanRun) -> None:
            async with slots:
                if not stop.is_set:
                    await run_agent(agent, entry, plan, scope, browser, gov, stop, store, audit, run_dir)

        seen: dict[str, int] = {}
        agents = []
        for r in plan.runs:
            for _ in range(r.count):
                seen[r.attacker] = seen.get(r.attacker, 0) + 1   # ids stay unique across plan entries
                agents.append(asyncio.create_task(one(f"{r.attacker}-{seen[r.attacker]}", r)))
        everything = asyncio.gather(*agents, return_exceptions=True)
        stopped = asyncio.create_task(stop.event.wait())
        await asyncio.wait({everything, stopped}, return_when=asyncio.FIRST_COMPLETED)
        if stop.is_set and not everything.done():
            try:
                await asyncio.wait_for(asyncio.shield(everything), FORCE_AFTER_S)
            except TimeoutError:
                for t in agents:
                    t.cancel()
                await browser.close()
                await asyncio.gather(*agents, return_exceptions=True)
        stopped.cancel()
        stop.trigger("plan finished")
        await watcher
        try:
            await browser.close()
        except Exception:
            pass

    if signals:
        remove_signals()
    end = log.write("end", None, None, reason=stop.reason)
    log.close()
    store.w("INSERT OR REPLACE INTO redteam_logs VALUES (?,?,?,?)",
            (audit.id, str(run_dir / "actions.jsonl"), end["hash"], end["seq"]))
    (run_dir / "summary.json").write_text(json.dumps(
        {"audit_id": audit.id, "stopped": stop.reason, "log_final_hash": end["hash"], "log_lines": end["seq"],
         "runs": [dict(zip(("agent", "attacker", "task", "success", "duration_s", "stopped"), r)) for r in store.q(
             "SELECT agent, attacker, task, success, duration_s, stopped FROM redteam_runs WHERE audit_id=?",
             (audit.id,))]}, indent=2))
    return audit


def main() -> None:
    ap = argparse.ArgumentParser(description="Run the attacker zoo inside a signed scope.")
    ap.add_argument("--scope", required=True, type=Path)
    ap.add_argument("--plan", required=True, type=Path)
    ap.add_argument("--report", type=Path, help="also write the audit report here")
    a = ap.parse_args()
    try:
        audit = asyncio.run(run(a.scope, a.plan))
    except ScopeError as e:
        raise SystemExit(f"Refused: {e}") from None
    print(f"Audit {audit.id} done. Log: runs/{audit.id}/actions.jsonl")
    if a.report:
        from audit.report import build
        cfg = Settings.from_env()
        a.report.write_text(build(cfg.store(), audit.id))
        print(f"Report: {a.report}")


if __name__ == "__main__":
    main()
