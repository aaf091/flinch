"""Load an audit and everything the report needs about its sessions."""
from __future__ import annotations

import base64
import json
from dataclasses import dataclass, field
from datetime import date, datetime
from pathlib import Path

from server.store import Store, day_bounds, pointer_path

from .models import Audit, SessionSummary
from .reasons import explain

UNCALIBRATED_CUT = 0.5


@dataclass
class Calibration:
    """The score threshold behind every flag in the report, and where it came from."""

    threshold: float
    fpr: float | None = None      # human false-positive rate it was set at; None if uncalibrated
    n_humans: int = 0


@dataclass
class SessionRecord:
    summary: SessionSummary
    env: str
    family: str                   # zoo tier for red-team runs, else the label or "unlabeled"
    created: float
    p: dict
    f: dict
    done: bool
    hits: int | None
    rounds: int | None
    path: list | None             # [[t, kind, x, y], ...] or None if not kept
    shot: str | None = None       # data: URI of a red-team screenshot, if one was taken

    @property
    def flagged(self) -> bool:
        return self.summary.verdict != "human"


def calibration(store: Store, fpr: float) -> Calibration:
    store.scorer.maybe_reload()
    cal = store.scorer.calibration if store.scorer.model is not None else {}
    if not cal:
        return Calibration(threshold=UNCALIBRATED_CUT)
    thresholds = cal["thresholds"]
    if fpr not in thresholds:
        raise SystemExit(f"The model has thresholds for {sorted(thresholds)}, not {fpr}.")
    return Calibration(threshold=thresholds[fpr], fpr=fpr, n_humans=cal["n_humans"])


def get_audit(store: Store, audit_id: str) -> Audit:
    rows = store.q("SELECT id, customer, type, start, end, scope_ref, customer_id FROM audits WHERE id=?",
                   (audit_id,))
    if not rows:
        raise SystemExit(f"No audit with id {audit_id!r}. See python -m audit.manage list.")
    keys = ["id", "customer", "type", "start", "end", "scope_ref", "customer_id"]
    return Audit(**dict(zip(keys, rows[0])))


def audit_sessions(store: Store, a: Audit) -> list[dict]:
    """Shadow: the customer's live sessions in the date range. Red team: what its runs recorded."""
    if a.type == "shadow":
        return store.sessions(a.customer_id, *day_bounds(a.start, a.end))[::-1]
    return store.audit_sessions(a.id)


def _progress(events: list) -> tuple[bool, int | None, int | None]:
    for e in reversed(events):
        if e[1] == "ge" and e[2] in ("game_end", "quiz_end"):
            payload = e[3] if isinstance(e[3], dict) else {}
            return True, payload.get("hits"), payload.get("rounds") or payload.get("n")
    return False, None, None


def load_sessions(store: Store, a: Audit, cal: Calibration) -> list[SessionRecord]:
    kept = dict(store.q("SELECT sid, points FROM paths WHERE audit_id=?", (a.id,)))
    out = []
    for s in audit_sessions(store, a):
        sid = s["sid"]
        _, f, _ = store.features(s)
        p = store.score(s)["p"]
        risk = min(1.0, max(0.0, 1.0 - p["human"]))
        flagged = risk > cal.threshold if cal.fpr is not None else risk >= cal.threshold
        verdict = "human" if not flagged else ("agent" if p["agent"] > p["script"] else "script")
        if s["purged"]:
            done, hits, rounds = bool(s["done"]), None, None
            path = json.loads(kept[sid]) if sid in kept else None
        else:
            events = store.events(sid)[1]
            done, hits, rounds = _progress(events)
            path = pointer_path(events)
        out.append(SessionRecord(
            summary=SessionSummary(session_id=sid, verdict=verdict, score=round(risk, 4),
                                   reasons=explain(f, flagged, store.scorer)),
            env=s["env"], family=s["tier"] or s["label"] or "unlabeled", created=s["created"],
            p=p, f=f, done=done, hits=hits, rounds=rounds, path=path))
    return out


@dataclass
class RunRecord:
    """One red-team attacker run (redteam/run.py): one agent trying one task."""

    agent: str
    attacker: str
    task: str
    success: bool
    units_done: int
    units: int
    duration_s: float
    defenses: dict
    sids: list[str]
    stopped: str | None
    refused: int
    blocked: int
    shots: dict[str, str] = field(default_factory=dict)   # sid -> path of the last screenshot for it

    @property
    def stopped_by_target(self) -> bool:
        return bool(self.defenses.get("stopped"))


@dataclass
class RunLog:
    lines: int
    final_hash: str


def load_runs(store: Store, audit_id: str) -> tuple[list[RunRecord], RunLog | None]:
    log = store.q("SELECT path, final_hash, lines FROM redteam_logs WHERE audit_id=?", (audit_id,))
    run_dir = Path(log[0][0]).parent if log else None
    runs = []
    for row in store.q("SELECT agent, attacker, task, success, units_done, units, duration_s, defenses, sids, steps, "
                       "stopped, refused, blocked FROM redteam_runs WHERE audit_id=? ORDER BY id", (audit_id,)):
        agent, attacker, task, success, done, units, dur, defenses, sids, steps, stopped, refused, blocked = row
        shots = {}
        for s in json.loads(steps or "[]"):
            if s.get("sid") and run_dir and (run_dir / s["screenshot"]).exists():
                shots[s["sid"]] = str(run_dir / s["screenshot"])   # later steps win: the end of each match
        runs.append(RunRecord(agent, attacker, task, bool(success), done, units, dur, json.loads(defenses or "{}"),
                              json.loads(sids or "[]"), stopped, refused or 0, blocked or 0, shots))
    return runs, (RunLog(lines=log[0][2], final_hash=log[0][1]) if log else None)


def attach_shots(records: list[SessionRecord], runs: list[RunRecord]) -> None:
    shots = {sid: p for r in runs for sid, p in r.shots.items()}
    for rec in records:
        p = shots.get(rec.summary.session_id)
        if p:
            rec.shot = "data:image/jpeg;base64," + base64.b64encode(Path(p).read_bytes()).decode()


def day_of(ts: float) -> date:
    return datetime.fromtimestamp(ts).date()
