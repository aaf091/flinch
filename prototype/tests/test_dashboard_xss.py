"""Issue 2: client-supplied session fields can't inject markup into the dashboard."""
from __future__ import annotations

import json
import re
from pathlib import Path

import pytest

DASH = Path(__file__).resolve().parent.parent / "dashboard" / "index.html"
EVIL = '<img src=x onerror="window.pwned=1">'


def test_dashboard_never_assigns_inner_html():
    assert not re.search(r"\.(innerHTML|outerHTML)\s*=|insertAdjacentHTML|document\.write", DASH.read_text())


def test_hostile_fields_render_as_text():
    sync_api = pytest.importorskip("playwright.sync_api")
    rows = [{"sid": EVIL, "env": EVIL, "label": "human", "tier": EVIL, "created": 0, "n_events": EVIL,
             "p": {"human": 0.9, "script": 0.05, "agent": 0.05}, "verdict": EVIL, "action": EVIL,
             "source": EVIL, "reasons": [EVIL]}]
    try:
        pw = sync_api.sync_playwright().start()
        browser = pw.chromium.launch()
    except Exception as e:  # no browser installed
        pytest.skip(f"chromium not available: {e}")
    try:
        page = browser.new_page()
        page.route("http://flinch.test/dashboard/",
                   lambda r: r.fulfill(body=DASH.read_text(), content_type="text/html"))
        page.route("http://flinch.test/api/sessions?limit=30",
                   lambda r: r.fulfill(body=json.dumps(rows), content_type="application/json"))
        page.goto("http://flinch.test/dashboard/")
        page.wait_for_function("document.querySelectorAll('#rows tr').length === 1")
        assert page.evaluate("window.pwned") is None
        assert page.locator("#rows img, #hero img").count() == 0
        assert EVIL in page.locator("#rows").inner_text()
    finally:
        browser.close()
        pw.stop()
