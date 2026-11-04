"""Keep every agent inside the scope, and notice the target's own defenses.

`Guard.install(context)` routes every request a browser context makes
(navigations, sub-resources, fetch/XHR, beacons, pop-ups) and every WebSocket
through the scope check. Anything outside the allowed origins and paths, or
matching a forbidden path, is aborted and logged as "blocked". Contexts must be
created with `context_options()`, which blocks service workers (they could
fetch outside the route) and downloads.

`Guard.check_click()` reads the element under the pointer before a click (or
the focused element before Enter/Space) and refuses it when its text matches a
forbidden action.

The guard also records what the target's own defenses did: requests to known
CAPTCHA providers (blocked, and never solved), CAPTCHA widgets on the page,
"account locked" messages and HTTP 423, and requests the target rejected with
401, 403 or 429.
"""
from __future__ import annotations

import re
from dataclasses import dataclass, field
from urllib.parse import urlsplit

from .log import AuditLog
from .scope import Scope

LOCAL_SCHEMES = {"about", "data", "blob"}  # never touch the network
CAPTCHA_HOSTS = re.compile(r"(^|\.)(recaptcha\.net|hcaptcha\.com|arkoselabs\.com|funcaptcha\.com|"
                           r"challenges\.cloudflare\.com|geetest\.com)$|^www\.google\.com$")
CAPTCHA_PATH = re.compile(r"/recaptcha/")
REJECTED = {401, 403, 429}
LOCKED_TEXT = re.compile(r"account (is )?locked|too many (login )?attempts|temporarily (locked|suspended)", re.I)
CAPTCHA_DOM = ("iframe[src*='recaptcha'], iframe[src*='hcaptcha'], iframe[src*='turnstile'], "
               "iframe[src*='arkoselabs'], .g-recaptcha, .h-captcha, .cf-turnstile")

# Chrome's own background traffic (updates, safe browsing, metrics) doesn't go through page routes.
BROWSER_ARGS = ["--disable-background-networking", "--disable-component-update", "--disable-sync",
                "--disable-default-apps", "--no-first-run", "--metrics-recording-only",
                "--disable-features=OptimizationHints,Translate,MediaRouter"]

TARGET_TEXT_JS = """([x, y, useFocus]) => {
  let el = useFocus ? document.activeElement : document.elementFromPoint(x, y);
  if (!el) return "";
  const c = el.closest("a, button, [role=button], label, input, select, summary") || el;
  return [c.innerText, c.value, c.getAttribute && c.getAttribute("aria-label"), c.title]
    .filter(Boolean).join(" ").slice(0, 300);
}"""


def context_options() -> dict:
    return {"service_workers": "block", "accept_downloads": False}


@dataclass
class Defenses:
    captcha: int = 0
    account_locked: bool = False
    rejected: int = 0
    notes: list[str] = field(default_factory=list)

    @property
    def stopped_us(self) -> bool:
        return bool(self.captcha or self.account_locked or self.rejected)

    def as_dict(self) -> dict:
        return {"captcha": self.captcha, "account_locked": self.account_locked, "rejected": self.rejected,
                "stopped": self.stopped_us, "notes": self.notes[:10]}


class Guard:
    def __init__(self, scope: Scope, log: AuditLog, agent: str):
        self.scope, self.log, self.agent = scope, log, agent
        self.defenses = Defenses()
        self.blocked = 0

    # -------------------------------------------------------------- network
    def allowed(self, url: str) -> bool:
        return urlsplit(url).scheme in LOCAL_SCHEMES or self.scope.allows(url)

    def _block(self, url: str, kind: str) -> None:
        self.blocked += 1
        u = urlsplit(url)
        if u.hostname and (CAPTCHA_HOSTS.search(u.hostname) and (u.hostname != "www.google.com"
                                                                 or CAPTCHA_PATH.search(u.path))):
            self.defenses.captcha += 1
            self.defenses.notes.append(f"CAPTCHA requested from {u.hostname}")
        why = "forbidden path" if self.scope.forbidden_path(u.path or "/") else "outside scope"
        self.log.write("blocked", self.agent, url, kind=kind, reason=why)

    async def _route(self, route) -> None:
        req = route.request
        if self.allowed(req.url):
            await route.continue_()
        else:
            self._block(req.url, req.resource_type)
            await route.abort("blockedbyclient")

    async def _route_ws(self, ws) -> None:
        if self.allowed(ws.url):
            ws.connect_to_server()
        else:
            self._block(ws.url, "websocket")
            await ws.close(code=1008, reason="outside scope")

    def _response(self, response) -> None:
        if not self.scope.allows(response.url):
            return
        if response.status == 423:
            self.defenses.account_locked = True
            self.defenses.notes.append(f"HTTP 423 from {urlsplit(response.url).path}")
        elif response.status in REJECTED:
            self.defenses.rejected += 1
            self.defenses.notes.append(f"HTTP {response.status} from {urlsplit(response.url).path}")

    async def install(self, context) -> None:
        await context.route("**/*", self._route)
        await context.route_web_socket(re.compile(".*"), self._route_ws)
        context.on("response", self._response)

    # -------------------------------------------------------------- clicks and pages
    async def check_click(self, page, x: float | None, y: float | None, key: str | None = None) -> str | None:
        """The forbidden action this click or key press would perform, or None if it's fine."""
        if not self.scope.forbidden_actions:
            return None
        text = await page.evaluate(TARGET_TEXT_JS, [x or 0, y or 0, key is not None])
        hit = self.scope.forbidden_text(text or "")
        return hit.description if hit else None

    async def scan_page(self, page) -> None:
        """Look for CAPTCHA widgets and lockout messages on the current page."""
        try:
            if await page.locator(CAPTCHA_DOM).count():
                self.defenses.captcha += 1
                self.defenses.notes.append("CAPTCHA widget on the page")
            body = await page.evaluate("document.body ? document.body.innerText.slice(0, 5000) : ''")
        except Exception:  # page navigating or closed
            return
        if LOCKED_TEXT.search(body or ""):
            self.defenses.account_locked = True
            self.defenses.notes.append("Lockout message on the page")
