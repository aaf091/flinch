"""Settings, read from the environment and an optional prototype/.env file.

See .env.example for every variable. Real environment variables win over .env.
"""
from __future__ import annotations

import os
from dataclasses import dataclass
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent


def load_dotenv(path: Path = ROOT / ".env") -> None:
    """Minimal .env reader: KEY=value lines, # comments. No dependency needed."""
    if not path.exists():
        return
    for line in path.read_text().splitlines():
        line = line.strip()
        if not line or line.startswith("#") or "=" not in line:
            continue
        k, v = line.split("=", 1)
        os.environ.setdefault(k.strip(), v.strip().strip("'\""))


def _path(value: str) -> Path:
    p = Path(value)
    return p if p.is_absolute() else ROOT / p


@dataclass
class Settings:
    """Server settings. `store()` opens the database with them."""

    db_path: Path = ROOT / "data" / "flinch.db"
    model_path: Path = ROOT / "data" / "model.joblib"
    accept_labels: bool = True     # accept ?label= and the zoo tier header (data collection)
    retention_days: float = 7.0    # raw events are deleted this long after a session starts
    summary_days: float = 90.0     # session summaries (features, score, reasons) are deleted after this
    ip_salt: str = ""              # empty: a random salt per process (hashes don't link across restarts)
    rate_per_min: int = 3000       # requests per minute per admin key (customers have their own limit)
    background_scorer: bool = True  # score sessions in a separate process (server/scorer.py)

    def store(self):
        from .store import Store
        return Store(self.db_path, self.model_path, self.retention_days, self.ip_salt, self.summary_days)

    @classmethod
    def from_env(cls) -> Settings:
        load_dotenv()
        e = os.environ.get
        return cls(
            db_path=_path(e("FLINCH_DB", "data/flinch.db")),
            model_path=_path(e("FLINCH_MODEL", "data/model.joblib")),
            accept_labels=e("FLINCH_ACCEPT_LABELS", "1") == "1",
            retention_days=float(e("FLINCH_RETENTION_DAYS", "7")),
            summary_days=float(e("FLINCH_SUMMARY_RETENTION_DAYS", "90")),
            ip_salt=e("FLINCH_IP_SALT", ""),
            rate_per_min=int(e("FLINCH_RATE_LIMIT", "3000")),
            background_scorer=e("FLINCH_BACKGROUND_SCORER", "1") == "1",
        )
