"""The audit report: structure snapshots for both audit types, plus the rules every report must follow.

Snapshots compare the report's outline (sections, headings, counts of findings,
rows, figures and replays), not exact HTML or pixels. To accept a deliberate
change: UPDATE_SNAPSHOTS=1 pytest tests/test_audit_report.py
"""
from __future__ import annotations

import html
import json
import os
import re
import sys
from datetime import date
from html.parser import HTMLParser
from pathlib import Path

import pytest

from audit import manage
from audit import report as report_mod
from audit.models import SEVERITY_ORDER, Finding
from server.store import Store
from tests import audit_fixtures as fx

SNAPSHOTS = Path(__file__).resolve().parent / "snapshots"
COUNTED = ("li", "tr", "figure", "svg", "h3", "table")


class Outline(HTMLParser):
    def __init__(self):
        super().__init__()
        self.sections: list[dict] = []
        self.stack: list[str] = []
        self.capture: str | None = None
        self.text = ""

    def handle_starttag(self, tag, attrs):
        a = dict(attrs)
        cls = (a.get("class") or "").split()
        if tag == "section":
            self.sections.append({"id": a.get("id"), "heading": "", "sentences": 0, "badges": [],
                                  **{t: 0 for t in COUNTED}})
        elif self.sections:
            s = self.sections[-1]
            if tag in COUNTED:
                s[tag] += 1
            if "sentence" in cls:
                s["sentences"] += 1
            if tag == "h2" or "badge" in cls:
                self.capture, self.text = ("h2" if tag == "h2" else "badge"), ""

    def handle_data(self, data):
        if self.capture:
            self.text += data

    def handle_endtag(self, tag):
        if self.capture and tag in ("h2", "span"):
            s = self.sections[-1]
            if self.capture == "h2":
                s["heading"] = self.text.strip()
            else:
                s["badges"].append(self.text.strip())
            self.capture = None


def outline(html_text: str) -> list[dict]:
    p = Outline()
    p.feed(html_text)
    return p.sections


def check_snapshot(name: str, data) -> None:
    path = SNAPSHOTS / f"{name}.json"
    if os.environ.get("UPDATE_SNAPSHOTS") == "1" or not path.exists():
        path.write_text(json.dumps(data, indent=2) + "\n")
    expected = json.loads(path.read_text())
    assert data == expected, f"report structure changed; rerun with UPDATE_SNAPSHOTS=1 if intended ({path})"


@pytest.fixture
def red_team(tmp_path, monkeypatch):
    fx.deterministic_ids(monkeypatch)
    fx.train_model(tmp_path / "model.joblib")
    store = Store(tmp_path / "rt.db", tmp_path / "model.joblib")
    return store, fx.build_red_team(store)


@pytest.fixture
def shadow(tmp_path, monkeypatch):
    fx.deterministic_ids(monkeypatch)
    store = Store(tmp_path / "sh.db", tmp_path / "no-model.joblib")
    return store, fx.build_shadow(store)


def render(store_and_id, **kw) -> str:
    store, audit_id = store_and_id
    return report_mod.build(store, audit_id, generated=date(2026, 10, 20), **kw)


# ---------------------------------------------------------------- snapshots
def test_red_team_report_structure(red_team):
    check_snapshot("report_red_team", outline(render(red_team)))


def test_shadow_report_structure(shadow):
    check_snapshot("report_shadow", outline(render(shadow)))


# ---------------------------------------------------------------- rules for every report
@pytest.fixture(params=["red_team", "shadow"])
def any_report(request) -> str:
    return render(request.getfixturevalue(request.param))


def test_sections_in_order(any_report):
    ids = [s["id"] for s in outline(any_report)]
    common = ["summary", "numbers", "findings", "samples", "method", "next"]
    assert ids in (common, common[:2] + ["patterns"] + common[2:])   # shadow audits add patterns


def test_summary_is_three_sentences(any_report):
    assert outline(any_report)[0]["sentences"] == 3


def test_self_contained_no_external_requests(any_report):
    assert not re.search(r"""(src|href)\s*=\s*["']?(https?:)?//""", any_report, re.I)
    assert "@import" not in any_report
    for url in re.findall(r"url\(([^)]*)\)", any_report):
        assert url.strip("'\"").startswith("data:"), url
    assert "<script" not in any_report.lower()


def test_prints_cleanly(any_report):
    assert "@media print" in any_report and "@page" in any_report
    assert "font-family:'JetBrains Mono'" in any_report  # embedded, not fetched


def test_no_em_dashes(any_report):
    assert "—" not in any_report


def test_findings_are_ranked_by_severity(any_report):
    badges = next(s for s in outline(any_report) if s["id"] == "findings")["badges"]
    assert badges and [SEVERITY_ORDER[b] for b in badges] == sorted(SEVERITY_ORDER[b] for b in badges)


def test_scores_are_not_proof(any_report):
    assert "Scores are evidence for review, not proof" in any_report
    assert "never blocks or bans" in any_report


def test_replays_drawn_as_svg(any_report):
    samples = next(s for s in outline(any_report) if s["id"] == "samples")
    assert samples["svg"] >= 2 and samples["figure"] >= samples["svg"]


# ---------------------------------------------------------------- calibration honesty
def test_calibrated_report_states_the_false_positive_rate(red_team):
    html_text = html.unescape(render(red_team))
    assert "threshold set to flag 1.0% of real people" in html_text
    assert re.search(r"set so that 1\.0% of real human sessions would be flagged, measured on \d+ human sessions",
                     html_text)
    assert "can't be measured precisely" in html_text  # 20 humans can't resolve 1%


def test_uncalibrated_report_says_so(shadow):
    html_text = html.unescape(render(shadow))
    assert "not yet calibrated on human data" in html_text and "can't state a false-positive rate" in html_text
    assert "of real people" not in html_text


def test_unknown_false_positive_rate_is_refused(red_team):
    with pytest.raises(SystemExit, match="thresholds"):
        render(red_team, fpr=0.2)


# ---------------------------------------------------------------- data handling
def test_hostile_fields_are_escaped(red_team):
    store, audit_id = red_team
    evil = '<img src=x onerror="alert(1)">'
    store.w("UPDATE audits SET customer=? WHERE id=?", (evil, audit_id))
    extra = [Finding(title=evil, severity="critical", evidence=[evil], explanation=evil)]
    html_text = render(red_team, extra=extra)
    assert "<img" not in html_text and "&lt;img src=x onerror=&quot;alert(1)&quot;&gt;" in html_text


def test_shadow_replays_survive_raw_event_deletion(shadow):
    store, audit_id = shadow
    assert store.q("SELECT COUNT(*) FROM batches")[0][0] == 0      # raw events are gone
    samples = next(s for s in outline(render(shadow)) if s["id"] == "samples")
    assert samples["svg"] >= 3                                     # flagged sessions kept a path


def test_closing_an_audit_deletes_its_paths(shadow):
    store, audit_id = shadow
    assert manage.close(store, audit_id) > 0
    assert store.q("SELECT COUNT(*) FROM paths")[0][0] == 0
    assert store.q("SELECT closed FROM audits WHERE id=?", (audit_id,))[0][0] is not None


def test_cli_writes_the_report(red_team, tmp_path, monkeypatch):
    store, audit_id = red_team
    findings = tmp_path / "extra.json"
    findings.write_text(json.dumps([{"title": "Analyst note", "severity": "low", "explanation": "Checked by hand."}]))
    out = tmp_path / "report.html"
    monkeypatch.setenv("FLINCH_DB", str(tmp_path / "rt.db"))
    monkeypatch.setenv("FLINCH_MODEL", str(tmp_path / "model.joblib"))
    monkeypatch.setattr(sys, "argv", ["audit.report", "--audit-id", audit_id, "--out", str(out),
                                      "--findings", str(findings)])
    report_mod.main()
    assert "Analyst note" in out.read_text() and out.read_text().startswith("<!doctype html>")
