"""Aim trainer, aim features and aimbots: fixed length, lock-proof features, pixels-only bots."""
from __future__ import annotations

import json
import math
import random
import re
from pathlib import Path

import pytest
from playwright.sync_api import sync_playwright

from detector.aim import AIM_FEATURES
from detector.features import extract, normalize
from detector.score import heuristic
from detector.train import training_features
from redteam import demo_server
from redteam.aim import AIMS, FIND_JS, min_jerk
from server.app import valid_event
from tests.helpers import aim_events, game_events

ROOT = Path(__file__).resolve().parent.parent
AIM = (ROOT / "envs" / "aim.html").read_text()


# ------------------------------------------------------------------ the page
def test_every_session_has_the_same_length():
    assert re.search(r"const FLICKS = 30, GATES = 20, TRACKS = 8, TRACK_MS = 3000;", AIM)
    params = set(re.findall(r'params\.get\("(\w+)"\)', AIM))
    assert params <= {"label", "demo", "lock", "seed", "key", "sk"}, params   # nothing changes the length


def test_keys_are_removed_from_the_address_bar():
    assert 'for (const p of ["key", "sk"]) params.delete(p);' in AIM
    assert "history.replaceState" in AIM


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


def open_aim(browser, site, query="seed=7", **ctx):
    c = browser.new_context(**ctx)
    errors: list[str] = []
    page = c.new_page()
    page.on("pageerror", lambda e: errors.append(str(e)))
    page.add_init_script("window.__ev = []; window.addEventListener('DOMContentLoaded', () => {"
                         "  const t = Flinch.track; Flinch.track = (n, p) => { __ev.push([n, p]); t(n, p); }; });")
    page.goto(f"{site}/envs/aim.html?{query}")
    return c, page, errors


def test_schedule_comes_from_the_seed_alone(browser, site):
    c, page, _ = open_aim(browser, site)
    a = page.evaluate("JSON.stringify(buildSchedule(7))")
    b = page.evaluate("JSON.stringify(buildSchedule(7))")
    other = page.evaluate("JSON.stringify(buildSchedule(8))")
    assert a == b and a != other
    sched = page.evaluate("buildSchedule(7)")
    assert (len(sched["flick"]), len(sched["gate"]), len(sched["track"])) == (30, 20, 8)
    c.close()


def test_start_falls_back_to_the_cursor_and_records_targets(browser, site):
    c, page, errors = open_aim(browser, site)
    page.keyboard.press("Enter")              # Start has focus: playable from the keyboard to here
    page.wait_for_function("__ev.some(e => e[0] === 'target_spawn')", timeout=5000)
    names = page.evaluate("__ev.map(e => e[0])")
    assert names[:2] == ["game_start", "mode_start"]
    start = page.evaluate("__ev[0][1]")
    assert {"seed", "left", "top", "w", "h"} <= set(start) and start["seed"] == 7
    spawn = page.evaluate("__ev.find(e => e[0] === 'target_spawn')[1]")
    assert {"x", "y", "r", "cx", "cy", "mode", "i"} <= set(spawn)
    page.mouse.click(spawn["x"], spawn["y"])  # headless Chromium can't lock the pointer: cursor mode
    page.wait_for_function("__ev.some(e => e[0] === 'target_hit')", timeout=3000)
    hit = page.evaluate("__ev.find(e => e[0] === 'target_hit')[1]")
    assert hit["mode"] == "flick" and hit["off"] < 0.2
    assert not errors
    c.close()


def test_aimbots_can_only_see_target_pixels(browser, site):
    """The finder reads the canvas and nothing else: no game variables, no schedule."""
    for name in ("S.", "SCHED", "buildSchedule", "__ev", "Flinch"):
        assert name not in FIND_JS
    c, page, _ = open_aim(browser, site)
    assert page.evaluate(FIND_JS) is None     # nothing on screen before the game starts
    page.keyboard.press("Enter")
    page.wait_for_function("__ev.some(e => e[0] === 'target_spawn')", timeout=5000)
    page.wait_for_timeout(50)
    spawn = page.evaluate("__ev.find(e => e[0] === 'target_spawn')[1]")
    seen = page.evaluate(FIND_JS)
    assert math.hypot(seen["x"] - spawn["x"], seen["y"] - spawn["y"]) < 4
    assert abs(seen["r"] - spawn["r"]) < 4
    c.close()


def test_demo_panel_only_in_demo_mode(browser, site):
    c, page, _ = open_aim(browser, site)
    assert not page.locator("#demo").is_visible()
    c.close()
    c, page, _ = open_aim(browser, site, "seed=7&demo=1&sk=sk_test_123")
    assert page.locator("#demo").is_visible()
    assert "sk_" not in page.url
    c.close()


@pytest.mark.parametrize("scheme", ["light", "dark"])
def test_375_px_wide_without_sideways_scrolling(browser, site, scheme):
    c, page, errors = open_aim(browser, site, viewport={"width": 375, "height": 740}, color_scheme=scheme,
                               has_touch=True, is_mobile=True)
    assert page.evaluate("document.documentElement.scrollWidth") <= 375
    box = page.locator("#arena").bounding_box()
    assert box["x"] >= 0 and box["x"] + box["width"] <= 375 and box["height"] > 150
    assert page.locator("#ovBtn").is_visible()
    assert not errors
    c.close()


def test_sdk_sends_movement_deltas_under_pointer_lock(browser, site):
    c, page, _ = open_aim(browser, site, "seed=7&key=pk_test")
    page.evaluate("""() => {
      window.__beacons = [];
      navigator.sendBeacon = (url, blob) => { blob.text().then((t) => __beacons.push(t)); return true; };
      Object.defineProperty(document, 'pointerLockElement', { get: () => document.getElementById('arena') });
      for (let i = 0; i < 5; i++)
        dispatchEvent(new PointerEvent('pointermove', { clientX: 10, clientY: 10, movementX: 7, movementY: -3 }));
    }""")
    page.wait_for_timeout(40)
    page.evaluate("dispatchEvent(new PointerEvent('pointermove', { clientX: 10, clientY: 10, movementX: 1 }))")
    page.evaluate("Flinch.flush()")
    page.wait_for_timeout(100)
    ev = [e for b in page.evaluate("__beacons") for e in json.loads(b)["events"]]
    ml = [e for e in ev if e[1] == "ml"]
    assert ml and not any(e[1] == "mm" for e in ev)
    assert sum(e[2] for e in ml) == 5 * 7 + 1 and sum(e[3] for e in ml) == 5 * -3   # nothing lost between samples
    c.close()


# ------------------------------------------------------------------ features
def test_locked_and_unlocked_play_give_the_same_features():
    for kind in ("human", "snap", "trigger"):
        a = extract(aim_events(kind, random.Random(3), locked=False), {})
        b = extract(aim_events(kind, random.Random(3), locked=True), {})
        for n in a:
            assert (math.isnan(a[n]) and math.isnan(b[n])) or math.isclose(a[n], b[n], rel_tol=1e-6, abs_tol=1e-9), n


def test_lock_state_never_reaches_the_model():
    assert not any("lock" in n for n in training_features())
    locked = normalize(aim_events("human", random.Random(1), locked=True))
    assert not any(e[1] == "ml" for e in locked)


def test_aim_features_are_missing_outside_aim_games():
    f = extract(game_events(20), {})
    assert all(math.isnan(f[n]) for n in AIM_FEATURES)


def test_aim_features_tell_the_three_kinds_apart():
    h = extract(aim_events("human", random.Random(5)), {})
    s = extract(aim_events("snap", random.Random(5)), {})
    t = extract(aim_events("trigger", random.Random(5)), {})
    assert h["aim_fitts_r"] > 0.5 and h["aim_overshoot_frac"] > 0.15 and h["aim_settle_ms"] > 60
    assert s["aim_land_ms"] < 60 and s["gate_rt_min"] < 60 and s["aim_overshoot_frac"] == 0
    assert t["aim_settle_ms"] < 15 and t["aim_fitts_r"] > 0.5        # human-like aim, inhuman trigger
    hits = {cls for cls, *_ in heuristic(s)[1]}
    assert "script" in hits
    assert any(f == "aim_settle_ms" for *_, f, _ in heuristic(t)[1])
    assert not any(f == "aim_settle_ms" for *_, f, _ in heuristic(h)[1])


def test_ingest_accepts_pointer_lock_movement():
    assert valid_event([10.0, "ml", 5, -2, 1])
    assert not valid_event([10.0, "ml", "x", -2, 1])


# ------------------------------------------------------------------ aimbots
def test_hand_like_moves_end_exactly_on_the_aim_point():
    random.seed(1)
    pts = min_jerk(100, 100, 400, 300, 0.2, bend=0.05, tremor=1.0)
    assert pts[-1] == (400, 300) and len(pts) == 25
    steps = [math.hypot(b[0] - a[0], b[1] - a[1]) for a, b in zip(pts, pts[1:])]
    assert max(steps) > 3 * steps[0]                                   # slow, fast, slow


def test_every_aimbot_has_a_motion_model():
    assert set(AIMS) == {"aimbot-snap", "aimbot-vision", "aimbot-humanized", "triggerbot"}
