"""Data models shared by both audit types and the report."""
from __future__ import annotations

from datetime import date
from typing import Literal

from pydantic import BaseModel, Field, model_validator

Severity = Literal["critical", "high", "medium", "low", "info"]
SEVERITY_ORDER: dict[str, int] = {"critical": 0, "high": 1, "medium": 2, "low": 3, "info": 4}


class Audit(BaseModel):
    """One customer audit. A shadow audit covers the customer's live sessions between start and end;
    a red-team audit covers the sessions its runs recorded."""

    id: str = Field(pattern=r"^[a-z0-9][a-z0-9-]{0,47}$")
    customer: str = Field(min_length=1, max_length=120)
    type: Literal["red_team", "shadow"]
    start: date
    end: date
    scope_ref: str | None = None   # signed scope file (red team) or agreement reference (shadow)
    customer_id: str | None = None  # the customer account (required for shadow audits)

    @model_validator(mode="after")
    def _check(self) -> Audit:
        if self.end < self.start:
            raise ValueError("end date is before start date")
        if self.type == "red_team" and not self.scope_ref:
            raise ValueError("a red-team audit needs a scope reference: we only test with written permission")
        if self.type == "shadow" and not self.customer_id:
            raise ValueError("a shadow audit needs the customer account whose sessions it covers")
        return self


class Finding(BaseModel):
    title: str = Field(min_length=1, max_length=160)
    severity: Severity
    evidence: list[str] = []       # session ids
    explanation: str = Field(min_length=1)


class SessionSummary(BaseModel):
    session_id: str
    verdict: Literal["human", "script", "agent"]
    score: float = Field(ge=0.0, le=1.0)   # 1 - P(human)
    reasons: list[str] = Field(default=[], max_length=3)


def ranked(findings: list[Finding]) -> list[Finding]:
    """Most severe first; ties keep the order they were raised in."""
    return sorted(findings, key=lambda f: SEVERITY_ORDER[f.severity])
