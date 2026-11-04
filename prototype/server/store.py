"""Storage for the Flinch server: customers, sessions, event batches, admin keys.

Data separation: every session belongs to one customer. Every method that
serves customer-facing reads takes a `customer_id` (no default) and filters on
it in SQL; methods named `_internal...` are for our own jobs (scoring,
retention, the dev dashboard) and are never reachable with a customer key.

Sources: "live" sessions come from a customer's real players, "lab" from our own
labeled test pages, "redteam" from red-team runs. Shadow audits count only "live".

Privacy rules enforced here:
  - IP addresses are stored only as a salted hash.
  - Browser fingerprints are reduced to four automation flags before storage.
  - Raw events are deleted once a session is older than the retention window
    (FLINCH_RETENTION_DAYS). The session summary (features, score, reasons,
    whether it finished) is kept, and deleted after FLINCH_SUMMARY_RETENTION_DAYS.
  - Exception, for audit reports: sessions in an open audit keep a downsampled
    pointer path (at most 300 points of x, y and time) when they look risky, plus a
    1-in-10 sample of human sessions. Paths are deleted when the audit is closed.
"""
from __future__ import annotations

import hashlib
import hmac
import json
import re
import secrets
import sqlite3
import threading
import time
import uuid
from collections import OrderedDict
from datetime import date, datetime, timedelta
from pathlib import Path

from detector.features import completed, extract, fingerprint_flags
from detector.score import Scorer

SCOPES = ("admin",)        # internal keys; customers use pk_/sk_ keys
SOURCES = ("live", "lab", "redteam")
PURGE_EVERY_S = 600
PATH_POINTS = 300
HUMAN_PATH_SAMPLE = 10     # keep 1 in this many human paths
PATH_KEEP_RISK = 0.2       # keep paths for anything this risky: a calibrated threshold can sit below 0.5
CACHE_SESSIONS = 1000      # sessions whose events/features/scores stay in memory
SID_RE = re.compile(r"^[A-Za-z0-9_-]{12,40}$")
CUSTOMER_RE = re.compile(r"^[a-z0-9][a-z0-9-]{1,39}$")

SCHEMA = """
CREATE TABLE IF NOT EXISTS customers (
    id TEXT PRIMARY KEY, name TEXT, origins TEXT, tz TEXT, rate_per_min INTEGER, lab INTEGER,
    pk_hash TEXT UNIQUE, pk_prefix TEXT, sk_hash TEXT UNIQUE, sk_prefix TEXT, created REAL
);
CREATE TABLE IF NOT EXISTS sessions (
    sid TEXT PRIMARY KEY, customer_id TEXT, source TEXT, audit_id TEXT, env TEXT, label TEXT, tier TEXT,
    fp TEXT, ip_hash TEXT, created REAL, updated REAL, n_events INTEGER,
    features TEXT, done INTEGER, result TEXT, purged REAL, scored_at REAL
);
CREATE TABLE IF NOT EXISTS batches (
    id INTEGER PRIMARY KEY AUTOINCREMENT, sid TEXT, events TEXT, received REAL
);
CREATE INDEX IF NOT EXISTS idx_batches_sid ON batches(sid);
CREATE INDEX IF NOT EXISTS idx_sessions_created ON sessions(created);
CREATE TABLE IF NOT EXISTS audits (
    id TEXT PRIMARY KEY, customer TEXT, type TEXT, start TEXT, end TEXT, scope_ref TEXT,
    key_id INTEGER, created REAL, closed REAL, customer_id TEXT
);
CREATE TABLE IF NOT EXISTS paths (sid TEXT PRIMARY KEY, audit_id TEXT, points TEXT);
CREATE TABLE IF NOT EXISTS redteam_runs (
    id INTEGER PRIMARY KEY AUTOINCREMENT, audit_id TEXT, agent TEXT, attacker TEXT, task TEXT,
    success INTEGER, units_done INTEGER, units INTEGER, duration_s REAL, defenses TEXT, sids TEXT,
    steps TEXT, stopped TEXT, refused INTEGER, blocked INTEGER
);
CREATE TABLE IF NOT EXISTS redteam_logs (audit_id TEXT PRIMARY KEY, path TEXT, final_hash TEXT, lines INTEGER);
CREATE TABLE IF NOT EXISTS api_keys (
    id INTEGER PRIMARY KEY AUTOINCREMENT, name TEXT, prefix TEXT, hash TEXT UNIQUE,
    scope TEXT, created REAL, revoked REAL
);
"""
SESSION_COLS = ["sid", "customer_id", "source", "audit_id", "env", "label", "tier", "fp", "ip_hash", "created",
                "updated", "n_events", "features", "done", "result", "purged", "scored_at"]
CUSTOMER_COLS = ["id", "name", "origins", "tz", "rate_per_min", "lab", "pk_prefix", "sk_prefix", "created"]


class IngestError(Exception):
    def __init__(self, status: int, message: str):
        super().__init__(message)
        self.status = status


class LRU(OrderedDict):
    """A dict that forgets the least recently used entries beyond `cap`."""

    def __init__(self, cap: int):
        super().__init__()
        self.cap = cap

    def get(self, key, default=None):
        if key in self:
            self.move_to_end(key)
            return self[key]
        return default

    def put(self, key, value) -> None:
        self[key] = value
        self.move_to_end(key)
        while len(self) > self.cap:
            self.popitem(last=False)


def pointer_path(events: list, max_points: int = PATH_POINTS) -> list[list]:
    """[t, kind, x, y] for pointer events, moves evenly thinned, every click kept."""
    pts = sorted(([e[0], e[1], e[2], e[3]] for e in events if e[1] in ("mm", "md", "mu")), key=lambda p: p[0])
    clicks = [p for p in pts if p[1] != "mm"]
    moves = [p for p in pts if p[1] == "mm"]
    room = max(0, max_points - len(clicks))
    if len(moves) > room:
        step = len(moves) / room if room else float("inf")
        moves = [moves[int(i * step)] for i in range(room)]
    return sorted(moves + clicks[:max_points], key=lambda p: p[0])[:max_points]


def keep_human_path(sid: str) -> bool:
    return int(hashlib.sha256(sid.encode()).hexdigest()[:8], 16) % HUMAN_PATH_SAMPLE == 0


def hash_key(raw: str) -> str:
    # Keys are at least 192 random bits, so a plain SHA-256 is enough (no salt or KDF needed).
    return hashlib.sha256(raw.encode()).hexdigest()


def day_bounds(start: date, end: date) -> tuple[float, float]:
    """Local-time timestamps from the start of `start` to the end of `end`."""
    return (datetime.combine(start, datetime.min.time()).timestamp(),
            datetime.combine(end + timedelta(days=1), datetime.min.time()).timestamp())


class Store:
    def __init__(self, db_path: Path, model_path: Path, retention_days: float = 7.0, ip_salt: str = "",
                 summary_days: float = 90.0):
        db_path.parent.mkdir(parents=True, exist_ok=True)
        self.con = sqlite3.connect(db_path, check_same_thread=False)
        self.con.execute("PRAGMA journal_mode=WAL")
        self.con.execute("PRAGMA synchronous=NORMAL")   # safe with WAL; one fsync per checkpoint, not per batch
        # Overwrite deleted rows on disk, so purged raw events don't linger in free pages.
        self.con.execute("PRAGMA secure_delete=ON")
        self.con.executescript(SCHEMA)
        self._migrate()
        self.lock = threading.Lock()
        self.scorer = Scorer(model_path)
        self.retention_s = retention_days * 86400
        self.summary_s = summary_days * 86400
        self.ip_salt = (ip_salt or secrets.token_hex(32)).encode()
        self.last_purge = 0.0
        # Caches, keyed by the id of the newest batch seen for the session: events
        # load incrementally, features are reused until a new batch arrives, and
        # scores until a new batch arrives or the model changes.
        self._events: LRU = LRU(CACHE_SESSIONS)
        self._feats: LRU = LRU(CACHE_SESSIONS)
        self._scores: LRU = LRU(CACHE_SESSIONS)

    def _migrate(self) -> None:
        """Bring an older prototype database up to the current schema."""
        for table, cols in (("sessions", SESSION_COLS), ("audits", ["customer_id"])):
            have = {r[1] for r in self.con.execute(f"PRAGMA table_info({table})")}
            for col in cols:
                if col not in have:
                    self.con.execute(f"ALTER TABLE {table} ADD COLUMN {col}")
        have = {r[1] for r in self.con.execute("PRAGMA table_info(sessions)")}
        if "ip" in have:  # older versions stored raw IPs; never keep them
            self.con.execute("UPDATE sessions SET ip=NULL")
        self.con.execute("UPDATE sessions SET customer_id='flinch-lab', source='lab' WHERE customer_id IS NULL")
        self.con.commit()

    def q(self, sql: str, args: tuple = ()) -> list:
        """All DB access goes through the lock: one connection is shared across threads."""
        with self.lock:
            return self.con.execute(sql, args).fetchall()

    def w(self, sql: str, args: tuple = ()) -> int:
        with self.lock:
            cur = self.con.execute(sql, args)
            self.con.commit()
            return cur.rowcount

    # ------------------------------------------------------------ admin keys (Flinch staff)
    def create_key(self, name: str, scope: str = "admin") -> str:
        if scope not in SCOPES:
            raise ValueError(f"scope must be one of {SCOPES}")
        raw = "fk_" + secrets.token_urlsafe(24)
        self.w("INSERT INTO api_keys (name, prefix, hash, scope, created) VALUES (?,?,?,?,?)",
               (name, raw[:8], hash_key(raw), scope, time.time()))
        return raw

    def check_key(self, raw: str | None) -> tuple[int, str] | None:
        if not raw:
            return None
        rows = self.q("SELECT id, scope, hash FROM api_keys WHERE hash=? AND revoked IS NULL", (hash_key(raw),))
        if rows and hmac.compare_digest(rows[0][2], hash_key(raw)):
            return rows[0][0], rows[0][1]
        return None

    def list_keys(self) -> list[tuple]:
        return self.q("SELECT id, name, prefix, scope, created, revoked FROM api_keys ORDER BY id")

    def revoke_key(self, key_id: int) -> bool:
        return self.w("UPDATE api_keys SET revoked=? WHERE id=? AND revoked IS NULL", (time.time(), key_id)) > 0

    # ------------------------------------------------------------ customers
    def create_customer(self, cid: str, name: str, origins: list[str], tz: str = "UTC",
                        rate_per_min: int = 20_000, lab: bool = False) -> tuple[str, str]:
        """Returns (pk_, sk_). They are shown once; only hashes are stored."""
        if not CUSTOMER_RE.match(cid):
            raise ValueError("customer id: 2 to 40 lowercase letters, digits or dashes")
        pk, sk = "pk_" + secrets.token_urlsafe(24), "sk_" + secrets.token_urlsafe(32)
        self.w("INSERT INTO customers VALUES (?,?,?,?,?,?,?,?,?,?,?)",
               (cid, name, json.dumps(origins), tz, rate_per_min, int(lab), hash_key(pk), pk[:10],
                hash_key(sk), sk[:10], time.time()))
        return pk, sk

    def rotate_keys(self, cid: str) -> tuple[str, str]:
        pk, sk = "pk_" + secrets.token_urlsafe(24), "sk_" + secrets.token_urlsafe(32)
        if not self.w("UPDATE customers SET pk_hash=?, pk_prefix=?, sk_hash=?, sk_prefix=? WHERE id=?",
                      (hash_key(pk), pk[:10], hash_key(sk), sk[:10], cid)):
            raise ValueError(f"no customer {cid!r}")
        return pk, sk

    def set_origins(self, cid: str, origins: list[str]) -> None:
        self.w("UPDATE customers SET origins=? WHERE id=?", (json.dumps(origins), cid))

    def _customer_row(self, rows: list) -> dict | None:
        if not rows:
            return None
        c = dict(zip(CUSTOMER_COLS, rows[0]))
        c["origins"], c["lab"] = json.loads(c["origins"] or "[]"), bool(c["lab"])
        return c

    def customer(self, cid: str) -> dict | None:
        return self._customer_row(self.q(f"SELECT {', '.join(CUSTOMER_COLS)} FROM customers WHERE id=?", (cid,)))

    def customer_by_key(self, raw: str | None, kind: str) -> dict | None:
        """The customer a pk_ (kind="pk") or sk_ (kind="sk") key belongs to. A key never works as the other kind."""
        if not raw or not raw.startswith(kind + "_") or kind not in ("pk", "sk"):
            return None
        col = f"{kind}_hash"
        return self._customer_row(self.q(f"SELECT {', '.join(CUSTOMER_COLS)} FROM customers WHERE {col}=?",
                                         (hash_key(raw),)))

    def list_customers(self) -> list[dict]:
        return [self._customer_row([r]) for r in
                self.q(f"SELECT {', '.join(CUSTOMER_COLS)} FROM customers ORDER BY created")]

    # ------------------------------------------------------------ sessions: writes
    def hash_ip(self, ip: str | None) -> str | None:
        return hmac.new(self.ip_salt, ip.encode(), hashlib.sha256).hexdigest()[:16] if ip else None

    def new_session(self, customer_id: str, source: str, env: str, label: str | None, tier: str | None,
                    fp: dict, ip: str | None, sid: str | None = None, audit_id: str | None = None) -> str:
        if source not in SOURCES:
            raise ValueError(f"source must be one of {SOURCES}")
        sid = sid or uuid.uuid4().hex[:16]
        now = time.time()
        self.w("INSERT INTO sessions (sid, customer_id, source, audit_id, env, label, tier, fp, ip_hash, created, "
               "updated, n_events) VALUES (?,?,?,?,?,?,?,?,?,?,?,0)",
               (sid, customer_id, source, audit_id, env, label, tier, json.dumps(fingerprint_flags(fp)),
                self.hash_ip(ip), now, now))
        return sid

    def add_batch(self, sid: str, events: list) -> None:
        with self.lock:
            self.con.execute("INSERT INTO batches (sid, events, received) VALUES (?,?,?)",
                             (sid, json.dumps(events), time.time()))
            self.con.execute("UPDATE sessions SET n_events=COALESCE(n_events,0)+?, updated=? WHERE sid=?",
                             (len(events), time.time(), sid))
            self.con.commit()

    def ingest(self, customer: dict, sid: str, events: list, env: str, fp: dict, ip: str | None,
               label: str | None, max_events: int, tier: str | None = None) -> None:
        """Store one batch for `customer`. The first batch creates the session; a session id
        belonging to anyone else, or already closed by retention, is refused."""
        if not SID_RE.match(sid):
            raise IngestError(400, "bad session id")
        rows = self.q("SELECT customer_id, n_events, purged FROM sessions WHERE sid=?", (sid,))
        if not rows:
            source = "lab" if customer["lab"] else "live"
            try:
                lab = customer["lab"]
                self.new_session(customer["id"], source, env, label if lab else None, tier if lab else None,
                                 fp, ip, sid)
            except sqlite3.IntegrityError:   # two first batches raced; the loser re-checks ownership below
                pass
            rows = self.q("SELECT customer_id, n_events, purged FROM sessions WHERE sid=?", (sid,))
        owner, n, purged = rows[0]
        if owner != customer["id"]:
            raise IngestError(403, "session belongs to another key")
        if purged:
            raise IngestError(403, "session is closed")
        if (n or 0) + len(events) > max_events:
            raise IngestError(413, "session event limit reached")
        if events:
            self.add_batch(sid, events)

    def relabel(self, customer_id: str, sid: str, label: str) -> bool:
        return self.w("UPDATE sessions SET label=? WHERE sid=? AND customer_id=?", (label, sid, customer_id)) > 0

    # ------------------------------------------------------------ sessions: reads
    def _row(self, rows: list) -> dict | None:
        if not rows:
            return None
        s = dict(zip(SESSION_COLS, rows[0]))
        s["fp"] = json.loads(s["fp"] or "{}")
        return s

    def session(self, customer_id: str, sid: str) -> dict | None:
        """A session, only if it belongs to `customer_id`."""
        return self._row(self.q(f"SELECT {', '.join(SESSION_COLS)} FROM sessions WHERE sid=? AND customer_id=?",
                                (sid, customer_id)))

    def sessions(self, customer_id: str, start: float, end: float, source: str = "live",
                 limit: int | None = None) -> list[dict]:
        """A customer's sessions created in [start, end), newest first."""
        sql = (f"SELECT {', '.join(SESSION_COLS)} FROM sessions WHERE customer_id=? AND source=? "
               "AND created>=? AND created<? ORDER BY created DESC")
        args: tuple = (customer_id, source, start, end)
        if limit:
            sql += " LIMIT ?"
            args += (limit,)
        return [self._row([r]) for r in self.q(sql, args)]

    def recent(self, customer_id: str, limit: int) -> list[dict]:
        return [self._row([r]) for r in self.q(
            f"SELECT {', '.join(SESSION_COLS)} FROM sessions WHERE customer_id=? ORDER BY created DESC LIMIT ?",
            (customer_id, limit))]

    def _internal_session(self, sid: str) -> dict | None:
        """Unscoped lookup for our own jobs (scoring, retention, red-team runs). Never call it from a customer API."""
        return self._row(self.q(f"SELECT {', '.join(SESSION_COLS)} FROM sessions WHERE sid=?", (sid,)))

    def audit_sessions(self, audit_id: str) -> list[dict]:
        """Sessions recorded by a red-team run."""
        return [self._row([r]) for r in self.q(
            f"SELECT {', '.join(SESSION_COLS)} FROM sessions WHERE audit_id=? ORDER BY created", (audit_id,))]

    # ------------------------------------------------------------ scoring
    def events(self, sid: str) -> tuple[int, list]:
        last, events = self._events.get(sid, (0, []))
        rows = self.q("SELECT id, events FROM batches WHERE sid=? AND id>? ORDER BY id", (sid, last))
        if rows:
            events = events + [e for _, b in rows for e in json.loads(b)]
            last = rows[-1][0]
        self._events.put(sid, (last, events))
        return last, events

    def features(self, s: dict) -> tuple[int, dict, int]:
        """(newest batch id, features, event count), recomputed only when new events arrive."""
        if s["purged"]:
            return -1, json.loads(s["features"]), s["n_events"]
        last, events = self.events(s["sid"])
        hit = self._feats.get(s["sid"])
        if hit and hit[0] == last:
            return hit
        out = (last, extract(events, s["fp"]), len(events))
        self._feats.put(s["sid"], out)
        return out

    def score(self, s: dict) -> dict:
        """Score a session (cached until new events arrive or the model changes)."""
        hit = self._scores.get(s["sid"])
        last, f, n = self.features(s)
        self.scorer.maybe_reload()
        if hit and hit[0] == last and hit[1] == self.scorer.mtime:
            return hit[2]
        result = self.scorer.score_features(f, n)
        self._scores.put(s["sid"], (last, self.scorer.mtime, result))
        return result

    # ------------------------------------------------------------ background scoring
    def stale(self, limit: int = 500) -> list[str]:
        """Sessions with events newer than their saved score (internal: the scorer process)."""
        return [r[0] for r in self.q(
            "SELECT sid FROM sessions WHERE purged IS NULL AND (scored_at IS NULL OR updated > scored_at) "
            "ORDER BY COALESCE(scored_at, 0) LIMIT ?", (limit,))]

    def score_stale(self, limit: int = 500) -> int:
        """Score sessions that changed since their last saved score, and save the results."""
        sids = self.stale(limit)
        for sid in sids:
            s = self._internal_session(sid)
            if not s:
                continue
            started = time.time()           # events arriving while we score keep the session stale
            result = self.score(s)
            self.w("UPDATE sessions SET result=?, scored_at=? WHERE sid=? AND purged IS NULL",
                   (json.dumps(result), started, sid))
        return len(sids)

    # ------------------------------------------------------------ retention
    def _open_audit_for(self, s: dict, shadow: list[tuple], redteam: set[str]) -> str | None:
        if s["audit_id"] and s["audit_id"] in redteam:
            return s["audit_id"]
        for aid, cid, start, end in shadow:
            if cid == s["customer_id"] and start <= s["created"] < end:
                return aid
        return None

    def purge(self, now: float | None = None) -> dict:
        """Score, then delete raw events older than the retention window, and session
        summaries older than the summary window. Returns counts."""
        now = time.time() if now is None else now
        shadow, redteam = [], set()
        for aid, kind, cid, start, end in self.q("SELECT id, type, customer_id, start, end FROM audits "
                                                 "WHERE closed IS NULL"):
            if kind == "shadow" and cid:
                shadow.append((aid, cid, *day_bounds(date.fromisoformat(start), date.fromisoformat(end))))
            else:
                redteam.add(aid)
        old = self.q("SELECT sid FROM sessions WHERE purged IS NULL AND created < ?", (now - self.retention_s,))
        for (sid,) in old:
            s = self._internal_session(sid)
            _, events = self.events(sid)
            _, f, n = self.features(s)
            result = self.score(s)
            audit_id = self._open_audit_for(s, shadow, redteam)
            risky = 1.0 - result["p"]["human"] >= PATH_KEEP_RISK
            with self.lock:
                if audit_id and (risky or keep_human_path(sid)):
                    self.con.execute("INSERT OR REPLACE INTO paths VALUES (?,?,?)",
                                     (sid, audit_id, json.dumps(pointer_path(events))))
                self.con.execute("UPDATE sessions SET features=?, n_events=?, done=?, result=?, purged=? WHERE sid=?",
                                 (json.dumps(f), n, int(completed(events)), json.dumps(result), now, sid))
                self.con.execute("DELETE FROM batches WHERE sid=?", (sid,))
                self.con.commit()
            for cache in (self._events, self._feats):
                cache.pop(sid, None)
        # Summaries: kept for the summary window, longer only while an open audit covers them.
        expired = [sid for (sid,) in self.q("SELECT sid FROM sessions WHERE created < ?", (now - self.summary_s,))
                   if not self._open_audit_for(self._internal_session(sid), shadow, redteam)]
        with self.lock:
            for sid in expired:
                self.con.execute("DELETE FROM batches WHERE sid=?", (sid,))
                self.con.execute("DELETE FROM paths WHERE sid=?", (sid,))
                self.con.execute("DELETE FROM sessions WHERE sid=?", (sid,))
            self.con.commit()
        for sid in expired:
            for cache in (self._events, self._feats, self._scores):
                cache.pop(sid, None)
        self.last_purge = now
        return {"raw_deleted": len(old), "summaries_deleted": len(expired)}

    def maybe_purge(self) -> None:
        if time.time() - self.last_purge > PURGE_EVERY_S:
            self.purge()
