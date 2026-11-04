"""Audit data models."""
from __future__ import annotations

from datetime import date

import pytest
from pydantic import ValidationError

from audit.models import Audit, Finding, SessionSummary, ranked


def test_red_team_audit_needs_a_scope_reference():
    with pytest.raises(ValidationError, match="written permission"):
        Audit(id="x", customer="Acme", type="red_team", start=date(2026, 1, 1), end=date(2026, 1, 2))
    Audit(id="x", customer="Acme", type="red_team", start=date(2026, 1, 1), end=date(2026, 1, 2), scope_ref="s.json")


def test_shadow_audit_dates_must_be_in_order():
    with pytest.raises(ValidationError, match="before start"):
        Audit(id="x", customer="Acme", type="shadow", start=date(2026, 1, 5), end=date(2026, 1, 2))


def test_session_summary_limits():
    with pytest.raises(ValidationError):
        SessionSummary(session_id="a", verdict="human", score=1.5)
    with pytest.raises(ValidationError):
        SessionSummary(session_id="a", verdict="human", score=0.1, reasons=["a", "b", "c", "d"])
    with pytest.raises(ValidationError):
        SessionSummary(session_id="a", verdict="bot", score=0.1)


def test_findings_rank_by_severity_keeping_order_within_a_level():
    fs = [Finding(title=t, severity=s, explanation="x") for t, s in
          [("a", "low"), ("b", "critical"), ("c", "info"), ("d", "high"), ("e", "critical")]]
    assert [f.title for f in ranked(fs)] == ["b", "e", "d", "a", "c"]
