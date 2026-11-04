"""The guard: out-of-scope requests and forbidden clicks are blocked and logged (real Chromium)."""
from __future__ import annotations

import asyncio

import pytest
from playwright.async_api import Error as PWError
from playwright.async_api import async_playwright

from redteam import demo_server
from redteam.actor import CAPTURE_JS, Actor
from redteam.control import Governor, Stop
from redteam.guard import BROWSER_ARGS, Guard, context_options
from redteam.log import AuditLog, read
from redteam.scope import load_scope
from tests.redteam_helpers import scope_dict, write_scope


@pytest.fixture(scope="module")
def server():
    httpd = demo_server.start(port=0)
    yield httpd.server_address[1]
    httpd.shutdown()


async def _with_page(tmp_path, port, body):
    scope = load_scope(write_scope(tmp_path, scope_dict(port)))
    log = AuditLog(tmp_path / "actions.jsonl")
    async with async_playwright() as p:
        browser = await p.chromium.launch(args=BROWSER_ARGS)
        ctx = await browser.new_context(**context_options())
        guard = Guard(scope, log, "agent-1")
        await guard.install(ctx)
        await ctx.add_init_script(CAPTURE_JS)
        page = await ctx.new_page()
        await page.goto(f"http://127.0.0.1:{port}/envs/game.html")
        stop = Stop()
        actor = Actor("agent-1", page, Governor(600, stop, log), guard, stop, "teleport")
        out = await body(page, guard, actor)
        await browser.close()
    log.close()
    return out, read(tmp_path / "actions.jsonl")


def blocked(entries) -> list[str]:
    return [e["url"] for e in entries if e["event"] == "blocked"]


def test_in_scope_page_loads_and_out_of_scope_requests_are_blocked(tmp_path, server):
    other = f"http://127.0.0.1:{server + 1}/steal"

    async def body(page, guard, actor):
        results = await page.evaluate("""async ([other, base]) => {
          const tryFetch = (u) => fetch(u).then(() => "ok", () => "blocked");
          const img = (u) => new Promise((r) => { const i = new Image(); i.onload = () => r("ok");
                                                   i.onerror = () => r("blocked"); i.src = u; });
          return [await tryFetch(other), await tryFetch(base + "/envs/secret.html"),
                  await img(base + "/private/logo.png"), await tryFetch(base + "/store/checkout/42"),
                  await tryFetch(base + "/sdk/flinch.js")];
        }""", [other, f"http://127.0.0.1:{server}"])
        return results

    results, entries = asyncio.run(_with_page(tmp_path, server, body))
    assert results == ["blocked", "blocked", "blocked", "blocked", "ok"]
    urls = blocked(entries)
    for u in [other, "/envs/secret.html", "/private/logo.png", "/store/checkout/42"]:
        assert any(x.endswith(u) or x == u for x in urls), (u, urls)
    reasons = {e["url"].rsplit("/", 2)[-2]: e["reason"] for e in entries if e["event"] == "blocked"}
    assert reasons["checkout"] == "forbidden path"


def test_navigation_popup_and_websocket_outside_scope_are_blocked(tmp_path, server):
    async def body(page, guard, actor):
        other_tab = await page.context.new_page()
        with pytest.raises(PWError, match="ERR_BLOCKED_BY_CLIENT"):
            await other_tab.goto("http://127.0.0.1:9/elsewhere")
        async with page.context.expect_page() as popup_info:
            await page.evaluate("window.open('https://example.com/phish')")
        popup = await popup_info.value
        await popup.wait_for_load_state()
        ws_state = await page.evaluate("""(u) => new Promise((r) => { const w = new WebSocket(u);
            w.onopen = () => r("open"); w.onclose = () => r("closed"); w.onerror = () => r("closed"); })""",
                                       f"ws://127.0.0.1:{server}/live")
        return ws_state

    ws_state, entries = asyncio.run(_with_page(tmp_path, server, body))
    urls = blocked(entries)
    assert "http://127.0.0.1:9/elsewhere" in urls
    assert "https://example.com/phish" in urls
    assert f"ws://127.0.0.1:{server}/live" in urls and ws_state == "closed"


def test_forbidden_click_is_refused_and_logged(tmp_path, server):
    async def body(page, guard, actor):
        await page.evaluate("""() => { const b = document.createElement('button'); b.id = 'buy';
            b.textContent = 'Buy now for $9.99'; b.style = 'position:fixed;left:10px;top:10px;width:200px;height:40px';
            b.onclick = () => { window.bought = true; }; document.body.appendChild(b); }""")
        ok = await actor.click(60, 30)
        start_ok = await actor.click_el(page.locator("#start"))
        return ok, start_ok, await page.evaluate("window.bought === true")

    (ok, start_ok, bought), entries = asyncio.run(_with_page(tmp_path, server, body))
    assert ok is False and bought is False and start_ok is True
    refused = [e for e in entries if e["event"] == "refused"]
    assert len(refused) == 1 and refused[0]["rule"] == "No real-money purchases"


def test_captcha_requests_are_blocked_and_counted(tmp_path, server):
    async def body(page, guard, actor):
        await page.evaluate("fetch('https://www.google.com/recaptcha/api.js').catch(() => 0)")
        await page.evaluate("fetch('https://js.hcaptcha.com/1/api.js').catch(() => 0)")
        await page.wait_for_timeout(200)
        return guard.defenses.as_dict()

    d, entries = asyncio.run(_with_page(tmp_path, server, body))
    assert d["captcha"] == 2 and d["stopped"] is True
