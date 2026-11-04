"""sdk/flinch.js in a real browser: what it records, when it sends, and that it never bothers the host page."""
from __future__ import annotations

import gzip
import json
import socket
import threading
import time
from pathlib import Path

import pytest
import uvicorn
from playwright.sync_api import sync_playwright

from server.app import create_app
from server.config import Settings

SDK = (Path(__file__).resolve().parent.parent / "sdk" / "flinch.js").read_text()
HOST = "https://play.acme.test/"


def page_html(attrs: str = 'data-key="pk_test"', extra: str = "") -> str:
    return f"""<!doctype html><html><body>
<h1>Acme Arena</h1><input id="name"><input id="pw" type="password">
<script src="https://cdn.flinchhq.test/v0/flinch.js" {attrs} data-endpoint="https://api.flinchhq.test" async></script>
<script>window.hostOk = true;</script>{extra}
</body></html>"""


@pytest.fixture(scope="module")
def browser():
    with sync_playwright() as p:
        b = p.chromium.launch()
        yield b
        b.close()


def open_page(browser, html: str, init: str | None = None, fail_ingest: bool = False, **ctx_opts):
    ctx = browser.new_context(**ctx_opts)
    sent: list[dict] = []
    errors: list[str] = []

    def ingest(route):
        route.abort() if fail_ingest else route.fulfill(status=204)

    def seen(req):
        # Recorded from the request event, not the route: Playwright doesn't route beacons
        # sent by a page that is already unloading, but it still reports them.
        if req.method == "POST" and req.url == "https://api.flinchhq.test/v0/ingest":
            sent.append({"body": json.loads(req.post_data or "{}"), "headers": req.headers})

    ctx.route(HOST, lambda r: r.fulfill(body=html, content_type="text/html"))
    ctx.route("https://cdn.flinchhq.test/v0/flinch.js", lambda r: r.fulfill(body=SDK, content_type="text/javascript"))
    ctx.route("https://api.flinchhq.test/v0/ingest", ingest)
    ctx.on("request", seen)
    if init:
        ctx.add_init_script(init)
    page = ctx.new_page()
    page.on("pageerror", lambda e: errors.append(str(e)))
    page.goto(HOST)
    page.wait_for_function("window.Flinch !== undefined && window.hostOk === true")
    return ctx, page, sent, errors


def events(sent) -> list:
    return [e for s in sent for e in s["body"]["events"]]


def test_under_15_kb_gzipped():
    assert len(gzip.compress(SDK.encode())) < 15 * 1024


def test_sends_batches_every_2_seconds_with_key_session_and_flags(browser):
    ctx, page, sent, errors = open_page(browser, page_html())
    for i in range(20):
        page.mouse.move(100 + i * 10, 200 + i * 5)
    page.mouse.click(300, 300)
    page.wait_for_timeout(2600)
    assert sent, "nothing sent within 2.6 s"
    first = sent[0]["body"]
    assert first["key"] == "pk_test" and len(first["sid"]) >= 16 and first["fp"]["webdriver"] is True
    assert sent[0]["headers"]["content-type"].startswith("text/plain")    # simple request: no CORS preflight
    kinds = {e[1] for e in events(sent)}
    assert {"mm", "md", "mu", "vp"} <= kinds
    assert len({s["body"]["sid"] for s in sent}) == 1 and not errors
    ctx.close()


def test_key_values_are_never_recorded_and_password_fields_not_at_all(browser):
    ctx, page, sent, _ = open_page(browser, page_html())
    page.click("#name")
    page.keyboard.type("hi 7")
    page.click("#pw")
    page.keyboard.type("hunter2!")
    page.evaluate("Flinch.flush()")
    page.wait_for_timeout(300)
    keys = [e for e in events(sent) if e[1] in ("kd", "ku")]
    assert [e[2] for e in keys if e[1] == "kd"] == ["L", "L", "S", "D"]     # only the text field, only classes
    assert "hunter2" not in json.dumps([s["body"] for s in sent])
    ctx.close()


def test_touch_is_recorded_separately_from_mouse(browser):
    ctx, page, sent, _ = open_page(browser, page_html(), has_touch=True)
    page.touchscreen.tap(120, 140)
    page.evaluate("Flinch.flush()")
    page.wait_for_timeout(300)
    kinds = [e[1] for e in events(sent)]
    assert "td" in kinds and "tu" in kinds and "md" not in kinds
    ctx.close()


@pytest.mark.parametrize("signal", ["Object.defineProperty(Navigator.prototype, 'doNotTrack', {get: () => '1'})",
                                    "Object.defineProperty(Navigator.prototype, 'globalPrivacyControl', "
                                    "{get: () => true})"])
def test_do_not_track_and_gpc_turn_it_off(browser, signal):
    ctx, page, sent, _ = open_page(browser, page_html(), init=signal)
    page.mouse.move(10, 10)
    page.mouse.click(20, 20)
    page.wait_for_timeout(2400)
    page.evaluate("Flinch.consent(); Flinch.flush()")
    page.wait_for_timeout(200)
    assert sent == [] and page.evaluate("Flinch.sid") is None
    ctx.close()


def test_consent_mode_waits_for_the_host(browser):
    ctx, page, sent, _ = open_page(browser, page_html('data-key="pk_test" data-consent="required"'))
    page.mouse.move(10, 10)
    page.wait_for_timeout(2400)
    assert sent == [] and page.evaluate("Flinch.sid") is None
    page.evaluate("Flinch.consent()")
    page.mouse.move(30, 40)
    page.evaluate("Flinch.flush()")
    page.wait_for_timeout(300)
    assert sent and all(e[0] >= 0 for e in events(sent))
    page.evaluate("Flinch.stop()")
    page.mouse.move(80, 90)
    page.wait_for_timeout(2300)
    assert not any(e[1] == "mm" and e[2] == 80 for e in events(sent))
    ctx.close()


def test_never_throws_into_the_host_page(browser):
    sabotage = """
      Object.defineProperty(Navigator.prototype, 'sendBeacon', {value: undefined});
      window.fetch = () => { throw new Error('network down'); };
      const realStringify = JSON.stringify;
      JSON.stringify = function (v) {
        if (v && v.events) throw new Error('boom');
        return realStringify.apply(this, arguments);
      };
    """
    ctx, page, sent, errors = open_page(browser, page_html(), init=sabotage, fail_ingest=True)
    for i in range(30):
        page.mouse.move(10 + i, 20 + i)
    page.keyboard.type("abc")
    page.wait_for_timeout(2400)
    page.evaluate("Flinch.flush(); Flinch.track('x', null); Flinch.track(undefined); Flinch.init(); Flinch.stop()")
    page.goto("about:blank")
    assert errors == []        # nothing reached the host page, even with sending broken every way
    ctx.close()


def test_nothing_visible_is_added_to_the_page(browser):
    ctx, page, _, _ = open_page(browser, page_html())
    before = page.evaluate("document.body.querySelectorAll('*').length")
    page.mouse.move(100, 100)
    page.wait_for_timeout(2200)
    after = page.evaluate("[document.body.querySelectorAll('*').length, document.cookie, localStorage.length, "
                          "sessionStorage.length, Object.keys(window).filter(k => k.toLowerCase().includes('flinch'))]")
    assert after == [before, "", 0, 0, ["Flinch"]]
    ctx.close()


# ---------------------------------------------------------------- against the real server
def free_port() -> int:
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        return s.getsockname()[1]


@pytest.fixture(scope="module")
def live_server(tmp_path_factory):
    port = free_port()
    tmp = tmp_path_factory.mktemp("srv")
    app = create_app(Settings(db_path=tmp / "f.db", model_path=tmp / "m.joblib", ip_salt="x"))
    pk, _ = app.state.store.create_customer("flinch-lab", "Lab", [f"http://127.0.0.1:{port}"], lab=True)
    server = uvicorn.Server(uvicorn.Config(app, host="127.0.0.1", port=port, log_level="warning"))
    t = threading.Thread(target=server.run, daemon=True)
    t.start()
    while not server.started:
        time.sleep(0.05)
    yield app.state.store, port, pk
    server.should_exit = True
    t.join(5)


def batches(store, sid) -> int:
    return store.q("SELECT COUNT(*) FROM batches WHERE sid=?", (sid,))[0][0]


def test_real_server_receives_the_demo_game(live_server, browser):
    store, port, pk = live_server
    page = browser.new_page()
    page.goto(f"http://127.0.0.1:{port}/envs/game.html?label=human&key={pk}")
    assert "key=" not in page.url                                      # removed from the address bar
    page.click("#start")
    page.mouse.move(200, 300)
    page.wait_for_timeout(2600)
    sid = page.evaluate("Flinch.sid")
    page.close()
    s = store.session("flinch-lab", sid)
    assert s and s["label"] == "human" and s["source"] == "lab" and s["env"] == "game" and s["n_events"] > 0


def test_sends_the_rest_when_the_page_is_hidden(live_server, browser):
    store, port, pk = live_server
    page = browser.new_page()
    page.goto(f"http://127.0.0.1:{port}/envs/game.html?key={pk}")
    page.wait_for_timeout(2300)                 # the first scheduled batch has gone
    sid = page.evaluate("Flinch.sid")
    before = batches(store, sid)
    page.mouse.move(50, 50)
    page.mouse.move(70, 90)
    page.goto("about:blank")                    # pagehide: the beacon goes now, not at the next 2-second tick
    deadline = time.time() + 3
    while batches(store, sid) == before and time.time() < deadline:
        time.sleep(0.05)
    assert batches(store, sid) > before
    page.close()
