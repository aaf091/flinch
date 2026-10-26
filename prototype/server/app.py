"""Flinch ingest + scoring API (prototype).

Run (from prototype/):  uvicorn server.app:app --reload --port 8000
Then open:
  http://localhost:8000/envs/game.html?label=human     (play it yourself)
  http://localhost:8000/envs/quiz.html?label=human
  http://localhost:8000/dashboard/                      (live scores)

Environment
  FLINCH_DB              SQLite path (default data/flinch.db)
  FLINCH_ADMIN_TOKEN     if set, the dashboard list and relabel endpoints need
                         header x-flinch-admin: <token>. Set it before exposing
                         the server publicly.
  FLINCH_ACCEPT_LABELS   "1" (default) accepts ?label= and the zoo tier header
                         for data collection; set "0" on a public deployment.
"""
from __future__ import annotations

import hmac
import json
import os
import re
import secrets
import sqlite3
import threading
import time
import uuid
from pathlib import Path

from fastapi import FastAPI, Header, HTTPException, Request
from fastapi.responses import RedirectResponse
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel

from detector.score import Scorer

ROOT = Path(__file__).resolve().parent.parent
DB_PATH = Path(os.environ.get("FLINCH_DB", ROOT / "data" / "flinch.db"))
ADMIN_TOKEN = os.environ.get("FLINCH_ADMIN_TOKEN") or None
ACCEPT_LABELS = os.environ.get("FLINCH_ACCEPT_LABELS", "1") == "1"
VALID_LABELS = {"human", "script", "agent"}
NAME_RE = re.compile(r"^[a-z0-9][a-z0-9_.-]{0,31}$")  # env and tier names
MAX_BODY = 512 * 1024        # bytes per batch
MAX_BATCH = 4000             # events per batch
MAX_SESSION_EVENTS = 200_000

app = FastAPI(title="Flinch")
_lock = threading.Lock()
scorer = Scorer()


def db() -> sqlite3.Connection:
    DB_PATH.parent.mkdir(parents=True, exist_ok=True)
    con = sqlite3.connect(DB_PATH, check_same_thread=False)
    con.execute("PRAGMA journal_mode=WAL")
    return con


CON = db()
CON.executescript(
    """
    CREATE TABLE IF NOT EXISTS sessions (
        sid TEXT PRIMARY KEY, env TEXT, label TEXT, tier TEXT,
        fp TEXT, ip TEXT, created REAL, token TEXT
    );
    CREATE TABLE IF NOT EXISTS batches (
        id INTEGER PRIMARY KEY AUTOINCREMENT, sid TEXT, events TEXT, received REAL
    );
    CREATE INDEX IF NOT EXISTS idx_batches_sid ON batches(sid);
    """
)


def q(sql: str, args: tuple = ()) -> list:
    """All DB access goes through the lock: one connection is shared across threads."""
    with _lock:
        return CON.execute(sql, args).fetchall()


def w(sql: str, args: tuple = ()) -> None:
    with _lock:
        CON.execute(sql, args)
        CON.commit()


# ---------------------------------------------------------------- caching
# Events are loaded incrementally (only batches newer than the last one seen),
# and a session's score is reused until a new batch arrives or the model changes.
_events: dict[str, tuple[int, list]] = {}
_scores: dict[str, tuple[int, float | None, dict]] = {}


def load_events(sid: str) -> tuple[int, list]:
    last, events = _events.get(sid, (0, []))
    rows = q("SELECT id, events FROM batches WHERE sid=? AND id>? ORDER BY id", (sid, last))
    if rows:
        events = events + [e for _, b in rows for e in json.loads(b)]
        last = rows[-1][0]
        _events[sid] = (last, events)
    return last, events


def load_session(sid: str) -> dict:
    rows = q("SELECT sid, env, label, tier, fp, created, token FROM sessions WHERE sid=?", (sid,))
    if not rows:
        raise HTTPException(404, "unknown session")
    r = rows[0]
    return {"sid": r[0], "env": r[1], "label": r[2], "tier": r[3],
            "fp": json.loads(r[4] or "{}"), "created": r[5], "token": r[6]}


def score_session(s: dict) -> dict:
    last, events = load_events(s["sid"])
    scorer.maybe_reload()
    hit = _scores.get(s["sid"])
    if hit and hit[0] == last and hit[1] == scorer.mtime:
        return hit[2]
    result = scorer.score(events, s["fp"])
    _scores[s["sid"]] = (last, scorer.mtime, result)
    return result


def require_admin(token: str | None) -> None:
    if ADMIN_TOKEN and not (token and hmac.compare_digest(token, ADMIN_TOKEN)):
        raise HTTPException(401, "admin token required (header x-flinch-admin)")


def clean_name(v: str | None) -> str | None:
    if v is None:
        return None
    v = v.strip().lower()
    return v if NAME_RE.match(v) else None


def valid_event(e) -> bool:
    return (isinstance(e, list) and len(e) == 5 and isinstance(e[0], (int, float))
            and isinstance(e[1], str) and len(e[1]) <= 4)


# ---------------------------------------------------------------- API
class NewSession(BaseModel):
    env: str
    label: str | None = None
    tier: str | None = None  # bot tier (naive / humanized / llm) for zoo runs
    fp: dict = {}


@app.post("/api/session")
def new_session(body: NewSession, request: Request):
    env = clean_name(body.env)
    if not env:
        raise HTTPException(400, "env must be a short lowercase name")
    label = tier = None
    if ACCEPT_LABELS:
        label = body.label if body.label in VALID_LABELS else None
        # Zoo runners set a tier via header so labels stay honest and traceable.
        tier = clean_name(request.headers.get("x-flinch-tier") or body.tier)
    fp = json.dumps(body.fp)[:4000]
    sid = uuid.uuid4().hex[:12]
    token = secrets.token_urlsafe(18)
    w("INSERT INTO sessions VALUES (?,?,?,?,?,?,?,?)",
      (sid, env, label, tier, fp, request.client.host if request.client else None, time.time(), token))
    return {"sid": sid, "token": token}


@app.post("/api/events")
async def ingest(request: Request):
    raw = await request.body()
    if len(raw) > MAX_BODY:
        raise HTTPException(413, "batch too large")
    # sendBeacon posts with a Blob, so parse JSON manually.
    try:
        body = json.loads(raw)
        sid, token, events = body["sid"], body["token"], body["events"]
    except (ValueError, KeyError, TypeError):
        raise HTTPException(400, "expected {sid, token, events}")
    s = load_session(str(sid))
    if not (isinstance(token, str) and s["token"] and hmac.compare_digest(token, s["token"])):
        raise HTTPException(403, "bad session token")
    if not isinstance(events, list) or len(events) > MAX_BATCH:
        raise HTTPException(400, "events must be a list of at most %d" % MAX_BATCH)
    events = [e for e in events if valid_event(e)]
    if len(load_events(s["sid"])[1]) + len(events) > MAX_SESSION_EVENTS:
        raise HTTPException(413, "session event limit reached")
    w("INSERT INTO batches (sid, events, received) VALUES (?,?,?)",
      (s["sid"], json.dumps(events), time.time()))
    return {"ok": True, "n": len(events)}


@app.get("/api/sessions/{sid}/score")
def session_score(sid: str):
    return score_session(load_session(sid))


@app.get("/api/sessions")
def list_sessions(limit: int = 30, x_flinch_admin: str | None = Header(None)):
    require_admin(x_flinch_admin)
    limit = max(1, min(limit, 200))
    out = []
    for (sid,) in q("SELECT sid FROM sessions ORDER BY created DESC LIMIT ?", (limit,)):
        s = load_session(sid)
        out.append({**{k: s[k] for k in ("sid", "env", "label", "tier", "created")}, **score_session(s)})
    return out


class Relabel(BaseModel):
    label: str


@app.post("/api/sessions/{sid}/label")
def relabel(sid: str, body: Relabel, x_flinch_admin: str | None = Header(None)):
    require_admin(x_flinch_admin)
    if body.label not in VALID_LABELS:
        raise HTTPException(400, "label must be human, script or agent")
    load_session(sid)
    w("UPDATE sessions SET label=? WHERE sid=?", (body.label, sid))
    return {"ok": True}


# ---------------------------------------------------------------- static
app.mount("/sdk", StaticFiles(directory=ROOT / "sdk"), name="sdk")
app.mount("/envs", StaticFiles(directory=ROOT / "envs"), name="envs")
app.mount("/dashboard", StaticFiles(directory=ROOT / "dashboard", html=True), name="dashboard")


@app.get("/")
def root():
    return RedirectResponse("/dashboard/")
