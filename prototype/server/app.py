"""Flinch ingest + scoring API (prototype).

Run (from prototype/):
  python -m server.customers create --id flinch-lab --name "Flinch lab" --origin http://localhost:8000 --lab
  uvicorn server.app:create_app --factory --reload --port 8000
Then open:
  http://localhost:8000/envs/game.html?label=human&key=<lab pk_>
  http://localhost:8000/dashboard/          (asks for an admin key: python -m server.keys create --name me)

Customer endpoints
  POST /v0/ingest                 events from sdk/flinch.js. The pk_ key is in the body (sendBeacon can't
                                  send headers), and the Origin header must be one of the customer's origins.
  GET  /v0/sessions               the customer's own scored sessions      Authorization: Bearer sk_...
  GET  /v0/sessions/{sid}         one of them (404 for anyone else's)
  GET  /v0/summary                counts by verdict over a date range
Reads return each session's last saved score; scoring happens in a separate process (server/scorer.py).
  GET  /v0/flinch.js              the SDK
Internal (admin key in X-Flinch-Key): /api/sessions and /api/sessions/{sid}/label, for the dev dashboard.
"""
from __future__ import annotations

import json
import re
import threading
import time
from contextlib import asynccontextmanager
from datetime import date, timedelta

from fastapi import Depends, FastAPI, Header, HTTPException, Query, Request
from fastapi.responses import FileResponse, RedirectResponse, Response
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel

from .config import ROOT, Settings
from .customers import norm_origin
from .store import IngestError, Store, day_bounds

VALID_LABELS = {"human", "script", "agent"}
NAME_RE = re.compile(r"^[a-z0-9][a-z0-9_.-]{0,31}$")  # env and tier names
MAX_BODY = 256 * 1024        # bytes per batch (the SDK stays under the 64 KB beacon limit)
MAX_BATCH = 4000             # events per batch
MAX_SESSION_EVENTS = 200_000
POINTER, TOUCH, KEYS = {"mm", "md", "mu", "ml"}, {"tm", "td", "tu"}, {"kd", "ku"}   # ml: dx, dy under pointer lock
OTHER = {"sc", "fo", "bl", "vh", "vv"}
KEY_CLASSES = {"L", "D", "S", "E", "B", "O"}   # letter, digit, space, enter, backspace, other: never the key itself


class RateLimiter:
    """Fixed one-minute window per key. Small and in-process, like the rest of the prototype."""

    def __init__(self, per_min: int):
        self.per_min = per_min
        self.windows: dict[object, tuple[int, int]] = {}
        self.lock = threading.Lock()

    def allow(self, key, now: float | None = None, limit: int | None = None) -> bool:
        minute = int((time.time() if now is None else now) // 60)
        with self.lock:
            start, n = self.windows.get(key, (minute, 0))
            if start != minute:
                start, n = minute, 0
            self.windows[key] = (start, n + 1)
            return n < (limit or self.per_min)


def clean_name(v: str | None) -> str | None:
    if v is None:
        return None
    v = str(v).strip().lower()
    return v if NAME_RE.match(v) else None


def _num(x) -> bool:
    return isinstance(x, (int, float)) and not isinstance(x, bool)


def valid_event(e) -> bool:
    """[t, type, a, b, trusted] with the field types the feature code relies on."""
    if not (isinstance(e, list) and len(e) == 5 and _num(e[0]) and isinstance(e[1], str)):
        return False
    kind, a, b = e[1], e[2], e[3]
    if kind in POINTER or kind in TOUCH or kind == "vp":
        return _num(a) and _num(b)
    if kind in KEYS:
        return a in KEY_CLASSES
    if kind == "ge":
        return isinstance(a, str) and len(a) <= 40 and isinstance(b, dict)
    return kind in OTHER


def day_range(start: str | None, end: str | None) -> tuple[float, float]:
    try:
        d1 = date.fromisoformat(end) if end else date.today()
        d0 = date.fromisoformat(start) if start else d1 - timedelta(days=6)
    except ValueError:
        raise HTTPException(400, "dates are YYYY-MM-DD") from None
    if d1 < d0 or (d1 - d0).days > 92:
        raise HTTPException(400, "date range must be in order and at most 92 days")
    return day_bounds(d0, d1)


class Relabel(BaseModel):
    label: str


def create_app(cfg: Settings | None = None) -> FastAPI:
    cfg = cfg or Settings.from_env()
    store: Store = cfg.store()
    limiter = RateLimiter(cfg.rate_per_min)

    @asynccontextmanager
    async def lifespan(app: FastAPI):
        # Scoring runs in its own process so it never slows ingest (see server/scorer.py).
        worker = None
        if cfg.background_scorer:
            from . import scorer
            worker = scorer.start(cfg)
        yield
        if worker:
            proc, stop = worker
            stop.set()
            proc.join(5)
            if proc.is_alive():
                proc.terminate()

    app = FastAPI(title="Flinch", lifespan=lifespan)
    app.state.store, app.state.limiter = store, limiter

    # ------------------------------------------------------------ auth helpers
    def secret_customer(authorization: str | None = Header(None)) -> dict:
        raw = authorization[7:].strip() if authorization and authorization.lower().startswith("bearer ") else None
        cu = store.customer_by_key(raw, "sk")
        if not cu:
            raise HTTPException(401, "missing or invalid secret key (Authorization: Bearer sk_...)")
        if not limiter.allow(("sk", cu["id"]), limit=cu["rate_per_min"]):
            raise HTTPException(429, "rate limit reached", headers={"Retry-After": "60"})
        return cu

    def admin(x_flinch_key: str | None = Header(None)) -> int:
        found = store.check_key(x_flinch_key)
        if not found or found[1] != "admin":
            raise HTTPException(401, "admin key required (header X-Flinch-Key)")
        if not limiter.allow(("admin", found[0])):
            raise HTTPException(429, "rate limit reached", headers={"Retry-After": "60"})
        return found[0]

    def summary_row(s: dict) -> dict:
        """A session as the customer sees it: its last saved score, or pending if it hasn't been scored yet."""
        r = json.loads(s["result"]) if s["result"] else None
        row = {"sid": s["sid"], "env": s["env"], "created": s["created"], "n_events": s["n_events"] or 0,
               "scored_at": s["scored_at"] or s["purged"], "verdict": None, "risk": None, "p": None,
               "action": None, "reasons": []}
        if r:
            row.update(verdict=r["verdict"], risk=round(1 - r["p"]["human"], 4), p=r["p"], action=r["action"],
                       reasons=r["reasons"])
        return row

    # ------------------------------------------------------------ ingest (public key)
    @app.post("/v0/ingest", status_code=204)
    async def ingest(request: Request):
        raw = await request.body()
        if len(raw) > MAX_BODY:
            raise HTTPException(413, "batch too large")
        try:
            body = json.loads(raw)
            key, sid, events = body["key"], str(body["sid"]), body["events"]
        except (ValueError, KeyError, TypeError):
            raise HTTPException(400, "expected {key, sid, events}") from None
        cu = store.customer_by_key(key if isinstance(key, str) else None, "pk")
        if not cu:
            raise HTTPException(401, "unknown public key")
        if norm_origin(request.headers.get("origin")) not in cu["origins"]:
            raise HTTPException(403, "this page's origin is not allowed for this key")
        if not limiter.allow(("pk", cu["id"]), limit=cu["rate_per_min"]):
            raise HTTPException(429, "rate limit reached", headers={"Retry-After": "60"})
        if not isinstance(events, list) or len(events) > MAX_BATCH:
            raise HTTPException(400, f"events must be a list of at most {MAX_BATCH}")
        events = [e for e in events if valid_event(e)]
        label = body.get("label") if cfg.accept_labels and body.get("label") in VALID_LABELS else None
        try:
            store.ingest(cu, sid, events, clean_name(body.get("env")) or "web",
                         body.get("fp") if isinstance(body.get("fp"), dict) else {},
                         request.client.host if request.client else None, label, MAX_SESSION_EVENTS,
                         tier=clean_name(request.headers.get("x-flinch-tier")))   # zoo runs, lab customer only
        except IngestError as e:
            raise HTTPException(e.status, str(e)) from None
        store.maybe_purge()
        return Response(status_code=204)

    # ------------------------------------------------------------ results (secret key)
    @app.get("/v0/sessions")
    def list_sessions(cu: dict = Depends(secret_customer), start: str | None = Query(None, alias="from"),
                      end: str | None = Query(None, alias="to"), limit: int = 50):
        t0, t1 = day_range(start, end)
        return [summary_row(s) for s in store.sessions(cu["id"], t0, t1, limit=max(1, min(limit, 500)))]

    @app.get("/v0/sessions/{sid}")
    def get_session(sid: str, cu: dict = Depends(secret_customer)):
        s = store.session(cu["id"], sid)
        if not s:
            raise HTTPException(404, "no such session")   # same answer whether it doesn't exist or isn't yours
        return summary_row(s)

    @app.get("/v0/summary")
    def summary(cu: dict = Depends(secret_customer), start: str | None = Query(None, alias="from"),
                end: str | None = Query(None, alias="to")):
        t0, t1 = day_range(start, end)
        counts = {"sessions": 0, "human": 0, "script": 0, "agent": 0, "pending": 0}
        for s in store.sessions(cu["id"], t0, t1):
            counts["sessions"] += 1
            counts[summary_row(s)["verdict"] or "pending"] += 1
        return {"customer": cu["id"], **counts}

    # ------------------------------------------------------------ internal (admin key)
    @app.get("/api/sessions")
    def admin_sessions(customer: str = "flinch-lab", limit: int = 30, _: int = Depends(admin)):
        out = []
        for s in store.recent(customer, max(1, min(limit, 200))):
            out.append({**{k: s[k] for k in ("sid", "env", "label", "tier", "created")}, **store.score(s)})
        return out

    @app.post("/api/sessions/{sid}/label")
    def relabel(sid: str, body: Relabel, customer: str = "flinch-lab", _: int = Depends(admin)):
        if body.label not in VALID_LABELS:
            raise HTTPException(400, "label must be human, script or agent")
        if not store.relabel(customer, sid, body.label):
            raise HTTPException(404, "no such session")
        return {"ok": True}

    # ------------------------------------------------------------ static
    @app.get("/v0/flinch.js")
    def sdk():
        return FileResponse(ROOT / "sdk" / "flinch.js", media_type="text/javascript",
                            headers={"Cache-Control": "public, max-age=300"})

    app.mount("/sdk", StaticFiles(directory=ROOT / "sdk"), name="sdk")
    app.mount("/envs", StaticFiles(directory=ROOT / "envs"), name="envs")
    app.mount("/dashboard", StaticFiles(directory=ROOT / "dashboard", html=True), name="dashboard")

    @app.get("/")
    def root():
        return RedirectResponse("/dashboard/")

    return app
