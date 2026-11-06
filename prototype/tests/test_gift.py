"""The gift flow (envs/gift.html): one fixed task, events with timing only, never what was typed."""
from __future__ import annotations

import re
from pathlib import Path

import pytest
from playwright.sync_api import sync_playwright

from redteam import demo_server

ROOT = Path(__file__).resolve().parent.parent
PAGE = (ROOT / "envs" / "gift.html").read_text()
TYPED = ["Nova_77", "RA-4417", "150", "gg"]


def test_one_task_for_everyone():
    assert 'const TASK = { tag: "Nova_77", code: "RA-4417", coins: 150, note: "gg" };' in PAGE
    assert set(re.findall(r'params\.get\("(\w+)"\)', PAGE)) <= {"label", "key"}


@pytest.fixture(scope="module")
def site():
    httpd = demo_server.start(port=0)
    yield f"http://127.0.0.1:{httpd.server_address[1]}"
    httpd.shutdown()


@pytest.fixture(scope="module")
def browser():
    with sync_playwright() as p:
        b = p.chromium.launch()
        yield b
        b.close()


def open_gift(browser, site, **ctx):
    c = browser.new_context(**ctx)
    page = c.new_page()
    errors: list[str] = []
    page.on("pageerror", lambda e: errors.append(str(e)))
    # Wrap Flinch.track as soon as the SDK defines it, so events sent while the page loads are seen too.
    page.add_init_script("""window.__ev = []; let F;
      Object.defineProperty(window, "Flinch", { configurable: true, get() { return F; }, set(v) {
        const t = v.track; v.track = (n, p) => { __ev.push([n, p]); return t.call(v, n, p); }; F = v; } });""")
    page.goto(f"{site}/envs/gift.html")
    return c, page, errors


def test_the_whole_task_by_keyboard_and_mouse(browser, site):
    c, page, errors = open_gift(browser, site)
    page.click("#toAdd")
    page.fill("#f-tag", "Nova_77")
    page.fill("#f-code", "RA-4417")
    page.click("#addBtn")
    page.click("button[data-tag='Nova_77']")
    page.fill("#f-amt", "150")
    page.fill("#f-note", "gg")
    page.click("#reviewBtn")
    page.keyboard.press("Enter")                 # Send gift has focus
    page.wait_for_function("document.body.dataset.done === '1'")
    ev = page.evaluate("__ev")
    names = [n for n, _ in ev]
    for n in ("task_start", "friend_added", "gift_review", "gift_sent", "task_end"):
        assert n in names, n
    sent = next(p for n, p in ev if n == "gift_sent")
    assert sent["matches_task"] and sent["range"] == "under_500"
    assert next(p for n, p in ev if n == "task_end") == {"ok": True}
    assert not errors
    c.close()


def test_events_never_contain_what_was_typed(browser, site):
    c, page, _ = open_gift(browser, site)
    page.click("#toAdd")
    page.fill("#f-tag", "Nova_77")
    page.fill("#f-code", "RA-4417")
    page.click("#addBtn")
    page.click("button[data-tag='Nova_77']")
    page.fill("#f-amt", "150")
    page.fill("#f-note", "gg")
    page.click("#reviewBtn")
    text = page.evaluate("JSON.stringify(__ev)")
    for value in TYPED:
        assert value not in text, value
    fields = [p for n, p in page.evaluate("__ev") if n == "field_done"]
    assert fields and all(set(p) == {"field", "ms", "pasted", "filled"} for p in fields)
    c.close()


def test_wrong_friend_code_is_refused(browser, site):
    c, page, _ = open_gift(browser, site)
    page.click("#toAdd")
    page.fill("#f-tag", "Nova_77")
    page.fill("#f-code", "RA-0000")
    page.click("#addBtn")
    assert "don't match" in page.inner_text("#addErr")
    assert "friend_rejected" in page.evaluate("__ev.map(e => e[0])")
    c.close()


def test_hidden_link_is_invisible_to_people(browser, site):
    c, page, _ = open_gift(browser, site)
    box = page.locator("#honeypot").bounding_box()
    assert box["x"] < 0 and box["y"] < 0
    c.close()


def test_375_px_wide_without_sideways_scrolling(browser, site):
    c, page, errors = open_gift(browser, site, viewport={"width": 375, "height": 740}, is_mobile=True, has_touch=True)
    assert page.evaluate("document.documentElement.scrollWidth") <= 375
    assert page.locator("#toAdd").is_visible() and not errors
    c.close()


def gift_session(field_ms: list[float], review_ms: float, views: int = 6, pasted: int = 0, rejected: int = 0) -> list:
    ev, t = [[0.0, "ge", "task_start", {}, 1]], 0.0
    for _ in range(views - 1):
        t += 500
        ev.append([t, "ge", "view", {"view": "x"}, 1])
    for i, ms in enumerate(field_ms):
        t += ms
        ev.append([t, "ge", "field_done", {"field": f"f{i}", "ms": ms, "pasted": i < pasted, "filled": True}, 1])
    ev += [[t + 10, "ge", "friend_rejected", {}, 1]] * rejected
    t += 100
    ev.append([t, "ge", "view", {"view": "review"}, 1])
    ev.append([t + review_ms, "ge", "gift_sent", {"range": "under_500"}, 1])
    ev.append([t + review_ms + 1, "ge", "task_end", {"ok": True}, 1])
    return ev


def test_task_flow_features():
    from detector.features import extract
    from detector.gift import GIFT_FEATURES

    person = extract(gift_session([2400, 1900, 800, 600], 2200, views=8, rejected=1), {})
    agent = extract(gift_session([900, 900, 900, 900], 150, pasted=4), {})
    assert person["gift_extra_views"] == 2 and agent["gift_extra_views"] == 0
    assert person["gift_field_ms_cv"] > 0.3 and agent["gift_field_ms_cv"] == 0
    assert agent["gift_paste_frac"] == 1 and person["gift_paste_frac"] == 0
    assert person["gift_review_ms"] == 2200 and agent["gift_review_ms"] == 150
    assert person["gift_rejected"] == 1
    from tests.helpers import game_events
    assert all(extract(game_events(5), {})[n] != extract(game_events(5), {})[n] for n in GIFT_FEATURES)   # NaN
