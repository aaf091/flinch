"""The public landing page (repo root index.html): audit section, request form, sample report, no tracking."""
from __future__ import annotations

import re
from pathlib import Path
from urllib.parse import parse_qs, unquote, urlsplit

import pytest
from playwright.sync_api import sync_playwright

REPO = Path(__file__).resolve().parent.parent.parent
PAGE = REPO / "index.html"
SAMPLE = REPO / "sample-report.html"
FONT_HOSTS = ("https://fonts.googleapis.com", "https://fonts.gstatic.com", "https://www.flinchhq.dev/")


def test_no_scripts_or_trackers_from_elsewhere():
    html = PAGE.read_text()
    assert not re.search(r"<script[^>]+src=", html), "only inline scripts"
    for tag, url in re.findall(r"<(link|img|iframe|source)[^>]+(?:href|src|srcset)=\"(https?://[^\"]+)\"", html):
        assert url.startswith(FONT_HOSTS), (tag, url)
    assert not re.search(r"googletagmanager|google-analytics|gtag\(|plausible|segment|hotjar", html, re.I)


def test_private_repo_is_not_linked():
    html = PAGE.read_text()
    assert "See the prototype code" not in html and "github.com" not in html


def test_sample_report_is_self_contained_and_linked():
    html = SAMPLE.read_text()
    assert html.startswith("<!doctype html>") and "Flinch Agent Audit" in html
    # The canonical link names the page's own address for search engines; browsers never fetch it.
    loads = re.sub(r'<link rel="canonical" href="https://www\.flinchhq\.dev/sample-report\.html">', "", html)
    assert not re.search(r"""(src|href)\s*=\s*["']?(https?:)?//""", loads)
    assert all(u.strip("'\"").startswith("data:") for u in re.findall(r"url\(([^)]*)\)", html))
    assert 'href="/sample-report.html"' in PAGE.read_text()
    assert "—" not in html


@pytest.fixture(scope="module")
def browser():
    with sync_playwright() as p:
        b = p.chromium.launch()
        yield b
        b.close()


def open_page(browser, width=1280, scheme="light", endpoint: str | None = None, endpoint_status: int = 200):
    ctx = browser.new_context(viewport={"width": width, "height": 900}, color_scheme=scheme)
    ctx.route(re.compile(r"https://fonts\.(googleapis|gstatic)\.com/.*"), lambda r: r.abort())
    posted = []
    if endpoint:
        def handle(route):
            posted.append(route.request.post_data or "")
            route.fulfill(status=endpoint_status, body="{}", content_type="application/json")
        ctx.route(endpoint, handle)
    page = ctx.new_page()
    errors = []
    page.on("pageerror", lambda e: errors.append(str(e)))
    page.goto(PAGE.as_uri())
    page.evaluate("window.__mail = []; window.flinchOpenMail = (u) => { window.__mail.push(u); }; 0")
    if endpoint:
        page.evaluate(f"document.getElementById('req').dataset.endpoint = {endpoint!r}")
    return ctx, page, posted, errors


def fill(page, url="play.acme.test"):
    page.fill("#f-name", "Pat Example")
    page.fill("#f-email", "pat@acme.test")
    page.fill("#f-studio", "Acme Games")
    page.fill("#f-url", url)
    page.check('input[name="audit_type"][value="shadow"]')
    page.select_option("#f-players", "10,000 to 100,000")
    page.fill("#f-notes", "Gold farming bots, mostly at night.")


def test_every_field_has_a_label(browser):
    ctx, page, _, _ = open_page(browser)
    unlabeled = page.evaluate("""[...document.querySelectorAll('#req input, #req select, #req textarea')]
      .filter(el => !el.closest('.hp') && !(el.labels && el.labels.length)).map(el => el.id || el.name)""")
    assert unlabeled == []
    ctx.close()


def test_empty_submit_explains_every_problem_and_focuses_the_first(browser):
    ctx, page, _, errors = open_page(browser)
    page.click("#req button[type=submit]")
    assert page.inner_text("#req-alert") == "Please fix 5 fields below."
    assert page.evaluate("document.activeElement.id") == "f-name"
    for fid in ("f-name", "f-email", "f-studio", "f-url", "f-type"):
        assert page.get_attribute(f"#{fid}", "aria-invalid") == "true"
        assert page.inner_text(f"#{fid}-err")
    assert page.evaluate("window.__mail") == [] and not errors
    page.fill("#f-email", "pat@")                                   # live re-validation after the first try
    assert "doesn't look complete" in page.inner_text("#f-email-err")
    page.fill("#f-email", "pat@acme.test")
    assert page.inner_text("#f-email-err") == "" and page.inner_text("#req-alert") == "Please fix 4 fields below."
    ctx.close()


def test_valid_request_opens_email_with_the_details(browser):
    ctx, page, _, errors = open_page(browser)
    fill(page)
    page.focus("#f-studio")
    page.keyboard.press("Enter")                                    # Enter in a field submits, like any form
    mails = page.evaluate("window.__mail")
    assert mails and mails[-1].startswith("mailto:aadit@flinchhq.dev?")
    q = parse_qs(urlsplit(mails[-1]).query)
    assert q["subject"] == ["Flinch agent audit request: Acme Games"]
    body = unquote(q["body"][0])
    for part in ("Audit type: Shadow audit", "Work email: pat@acme.test", "Game URL: https://play.acme.test/",
                 "Rough monthly players: 10,000 to 100,000", "Gold farming bots"):
        assert part in body
    assert "Press send there" in page.inner_text("#req-done") and not errors
    ctx.close()


def test_form_service_when_configured_and_email_if_it_fails(browser):
    ctx, page, posted, _ = open_page(browser, endpoint="https://forms.example.test/f/abc")
    fill(page)
    page.click("#req button[type=submit]")
    page.wait_for_function("document.getElementById('req-done').textContent.length > 0")
    assert "we got your request" in page.inner_text("#req-done") and page.evaluate("window.__mail") == []
    assert "Acme Games" in posted[0]
    ctx.close()
    ctx, page, posted, _ = open_page(browser, endpoint="https://forms.example.test/f/abc", endpoint_status=500)
    fill(page)
    page.click("#req button[type=submit]")
    page.wait_for_function("window.__mail.length > 0")
    ctx.close()


def test_hidden_bot_field_blocks_sending(browser):
    ctx, page, _, _ = open_page(browser)
    fill(page)
    page.evaluate("document.getElementById('f-website').value = 'spam'")
    page.click("#req button[type=submit]")
    assert page.evaluate("window.__mail") == []
    ctx.close()


def test_offer_buttons_pick_the_audit_type(browser):
    ctx, page, _, _ = open_page(browser)
    page.click('[data-pick="red_team"]')
    assert page.is_checked('input[name="audit_type"][value="red_team"]')
    assert page.evaluate("document.activeElement.id") == "f-name"
    ctx.close()


@pytest.mark.parametrize("scheme", ["light", "dark"])
def test_375_px_wide_without_sideways_scrolling(browser, scheme):
    ctx, page, _, errors = open_page(browser, width=375, scheme=scheme)
    assert page.evaluate("document.documentElement.scrollWidth") <= 375
    offers = page.evaluate("[...document.querySelectorAll('.offer')].map(e => e.getBoundingClientRect().width)")
    assert all(w <= 375 - 2 * 20 + 1 for w in offers)               # stacked, inside the 20 px phone gutters
    logo = page.evaluate("document.querySelector('.mark img').currentSrc")
    assert logo.endswith("flinch-wordmark-white.svg" if scheme == "dark" else "flinch-wordmark.svg")
    bg = page.evaluate("getComputedStyle(document.body).backgroundColor")
    assert bg == ("rgb(11, 13, 17)" if scheme == "dark" else "rgb(242, 243, 241)")   # --paper, see DESIGN.md
    assert not errors
    ctx.close()


def test_no_insecure_form_targets():
    """A form whose action is mailto: or http: makes Chrome mark the whole page "not fully secure"."""
    for page in (REPO / "index.html", REPO / "sample-report.html"):
        for action in re.findall(r'<form[^>]*\saction="([^"]*)"', page.read_text()):
            assert action.startswith("https://"), (page.name, action)


FOUNDER_PHOTO = REPO / "brand" / "aadit-fadia.jpg"


def test_founder_photo_is_small_and_carries_no_metadata():
    """The published photo is a 400 px square under 60 KB with no EXIF, XMP or Photoshop blocks.

    Those blocks can carry the camera, the date and a location, none of which belongs on a public page.
    """
    data = FOUNDER_PHOTO.read_bytes()
    assert data[:2] == b"\xff\xd8" and len(data) < 60_000
    for marker in (b"Exif\x00", b"http://ns.adobe.com/xap", b"Photoshop 3.0", b"GPS"):
        assert marker not in data, marker


def test_founder_section_has_photo_bio_and_no_em_dashes():
    html = PAGE.read_text()
    section = re.search(r'<section class="band" id="founder".*?</section>', html, re.S)
    assert section, "founder section missing"
    s = section.group(0)
    assert 'src="brand/aadit-fadia.jpg"' in s and 'alt="Aadit Fadia, founder of Flinch"' in s
    assert 'width="200" height="200"' in s                                # reserves space, no layout jump
    assert "—" not in s
    assert html.index('id="founder"') < html.index('id="contact"')        # sits just before the closing call to action
    assert 'href="#founder"' in html


@pytest.mark.parametrize("width", [375, 1280])
def test_founder_photo_loads_and_fits(browser, width):
    ctx, page, _, errors = open_page(browser, width=width)
    img = page.locator("#founder img")
    img.scroll_into_view_if_needed()
    page.wait_for_function("document.querySelector('#founder img').complete")
    assert page.evaluate("document.querySelector('#founder img').naturalWidth") == 400
    box = img.bounding_box()
    assert box["width"] <= (160 if width == 375 else 200) + 0.5
    assert page.evaluate("document.documentElement.scrollWidth") <= width
    assert not errors
    ctx.close()


# --- Search and answer-engine metadata (SEO and GEO) ---

import json  # noqa: E402  (kept beside the tests that use it)
import xml.etree.ElementTree as ET  # noqa: E402

SITE = "https://www.flinchhq.dev/"


def _ld(html: str) -> dict:
    """The page's one JSON-LD block, parsed; fails if it is missing or is not valid JSON."""
    blocks = re.findall(r'<script type="application/ld\+json">(.*?)</script>', html, re.S)
    assert len(blocks) == 1
    return json.loads(blocks[0])


def test_title_and_description_fit_search_snippets():
    """Google truncates titles past about 60 characters and descriptions past about 160."""
    html = PAGE.read_text()
    title = re.search(r"<title>([^<]+)</title>", html).group(1)
    desc = re.search(r'<meta name="description" content="([^"]+)">', html).group(1)
    assert 30 <= len(title) <= 60 and "Flinch" in title
    assert 70 <= len(desc) <= 160
    assert re.search(r'<meta property="og:description" content="([^"]+)">', html).group(1) == desc
    assert "—" not in title + desc


def test_structured_data_matches_the_visible_faq():
    """FAQPage answers must be on the page itself, word for word, or search engines treat them as spam."""
    html = PAGE.read_text()
    graph = {n["@type"]: n for n in _ld(html)["@graph"]}
    assert graph["Organization"]["url"] == SITE and graph["Organization"]["founder"]["name"] == "Aadit Fadia"
    questions = graph["FAQPage"]["mainEntity"]
    assert len(questions) >= 4
    for q in questions:
        assert f"<summary>{q['name']}</summary>" in html
        assert f"<p>{q['acceptedAnswer']['text']}</p>" in html
    assert "—" not in json.dumps(graph, ensure_ascii=False)


def test_structured_data_claims_nothing_unearned():
    """No ratings, reviews, prices or customer counts until they are real (honest metrics, honest copy)."""
    def keys(node):
        """Every property name anywhere in the graph (answer text may say "review"; a property may not)."""
        if isinstance(node, dict):
            for k, v in node.items():
                yield k
                yield from keys(v)
        elif isinstance(node, list):
            for v in node:
                yield from keys(v)

    found = set(keys(_ld(PAGE.read_text())))
    assert not found & {"aggregateRating", "review", "offers", "price", "numberOfEmployees"}


def test_structured_data_images_exist():
    for node in _ld(PAGE.read_text())["@graph"]:
        for url in (node.get("logo"), node.get("founder", {}).get("image")):
            if url:
                assert url.startswith(SITE) and (REPO / url.removeprefix(SITE)).is_file(), url


def test_sitemap_lists_every_public_page_and_nothing_private():
    urls = [e.text for e in ET.parse(REPO / "sitemap.xml").getroot().iter("{http://www.sitemaps.org/schemas/sitemap/0.9}loc")]
    assert SITE in urls and SITE + "sample-report.html" in urls
    for url in urls:
        rel = url.removeprefix(SITE) or "index.html"
        assert url.startswith(SITE) and (REPO / rel).is_file(), url
        assert not rel.startswith("prototype"), url                 # the detector is never public


def test_robots_allows_crawling_and_points_to_the_sitemap():
    robots = (REPO / "robots.txt").read_text()
    assert "User-agent: *" in robots and "Allow: /" in robots
    assert f"Sitemap: {SITE}sitemap.xml" in robots
    assert not re.search(r"^Disallow:\s*/\s*$", robots, re.M)      # one stray line would delist the whole site


def test_llms_txt_is_plain_and_honest():
    text = (REPO / "llms.txt").read_text()
    assert text.startswith("# Flinch") and "aadit@flinchhq.dev" in text
    assert "—" not in text and "customers" not in text.lower()       # no traction claims we cannot back


def test_crawler_files_and_pages_are_published_not_excluded():
    """_config.yml keeps prototype/ private; it must not swallow the files crawlers need."""
    config = (REPO / "_config.yml").read_text()
    for name in ("robots.txt", "sitemap.xml", "llms.txt", "sample-report.html", "index.html"):
        assert f"- {name}" not in config
    assert "- prototype/" in config


def test_sample_report_has_its_own_title_description_and_canonical():
    html = SAMPLE.read_text()
    assert "<title>Sample Flinch Agent Audit report" in html
    assert '<link rel="canonical" href="https://www.flinchhq.dev/sample-report.html">' in html
    desc = re.search(r'<meta name="description" content="([^"]+)">', html).group(1)
    assert 70 <= len(desc) <= 160


def test_faq_opens_with_keyboard_and_no_errors(browser):
    ctx, page, _, errors = open_page(browser)
    first = page.locator("#faq summary").first
    first.focus()
    page.keyboard.press("Enter")
    assert page.evaluate("document.querySelector('#faq details').open")
    assert page.evaluate("document.documentElement.scrollWidth") <= 1280
    assert not errors
    ctx.close()


# --- Redesign guardrails: design tokens, contrast, motion, honesty of the readout ---
# The page's visual system is documented in DESIGN.md (repo root, never published). These tests keep the
# promises that document makes: tokens other UIs can reuse, readable contrast, motion that never hides
# content from people who turn it off, and a hero readout that only shows what the sample report says.

def _root_tokens(html: str, dark: bool = False) -> dict[str, str]:
    """The custom properties set in the light :root block, or in the dark-mode :root block."""
    blocks = re.findall(r":root\s*\{(.*?)\}", html, re.S)
    block = blocks[1] if dark else blocks[0]                       # first :root is light, second is dark mode
    return dict(re.findall(r"(--[\w-]+):\s*([^;]+);", block))


def _contrast(fg: str, bg: str) -> float:
    """WCAG 2 contrast ratio between two #rrggbb colours."""
    def lum(hex_colour: str) -> float:
        channels = [int(hex_colour.lstrip("#")[i:i + 2], 16) / 255 for i in (0, 2, 4)]
        lin = [c / 12.92 if c <= 0.03928 else ((c + 0.055) / 1.055) ** 2.4 for c in channels]
        return 0.2126 * lin[0] + 0.7152 * lin[1] + 0.0722 * lin[2]
    hi, lo = sorted((lum(fg), lum(bg)), reverse=True)
    return (hi + 0.05) / (lo + 0.05)


def test_design_tokens_exist_for_reuse():
    """The dashboard, demo game and quiz will copy these names, so they must not quietly disappear."""
    tokens = _root_tokens(PAGE.read_text())
    for name in ("--paper", "--ink", "--signal", "--muted", "--font-display", "--font-body", "--font-mono",
                 "--ease-out", "--dur-press", "--dur-ui", "--dur-reveal", "--space-1", "--space-10",
                 "--step--1", "--step-5"):
        assert name in tokens, name
    assert tokens["--ease-out"] == "cubic-bezier(0.16, 1, 0.3, 1)"


@pytest.mark.parametrize("dark", [False, True])
def test_text_colours_meet_aa_contrast(dark):
    """Body text, secondary text and the accent all reach 4.5:1 on the base, in light and dark mode."""
    html = PAGE.read_text()
    light = _root_tokens(html)
    tokens = {**light, **_root_tokens(html, dark=True)} if dark else light
    for fg in ("--ink", "--muted", "--signal"):
        assert _contrast(tokens[fg], tokens["--paper"]) >= 4.5, (fg, dark)
    # The ink surface (readout panel and closing band) keeps its own text colours.
    for fg in ("--on-ink", "--on-ink-muted", "--signal-on-ink"):
        assert _contrast(light[fg], "#0e1116") >= 4.5, fg
        assert _contrast(light[fg], "#151a21") >= 4.5, fg          # the panel colour in dark mode


def _keyframes(html: str) -> dict[str, str]:
    """Each @keyframes block's name and body, matched by counting braces."""
    found = {}
    for m in re.finditer(r"@keyframes\s+([\w-]+)\s*\{", html):
        depth, i = 1, m.end()
        while depth:
            depth += {"{": 1, "}": -1}.get(html[i], 0)
            i += 1
        found[m.group(1)] = html[m.end():i - 1]
    return found


def test_animations_move_only_cheap_properties():
    """Keyframes may change transform, opacity or an SVG stroke offset, never layout properties."""
    frames = _keyframes(PAGE.read_text())
    assert frames, "the page should have its load and draw-on keyframes"
    for name, body in frames.items():
        props = set(re.findall(r"([\w-]+)\s*:", body))
        assert props <= {"transform", "opacity", "stroke-dashoffset"}, (name, props)


def test_motion_is_switched_off_for_reduced_motion():
    """Every hidden starting state sits inside a no-preference block, so reduced motion never hides content."""
    html = PAGE.read_text()
    assert "@media (prefers-reduced-motion: no-preference)" in html
    style = re.search(r"<style>(.*?)</style>", html, re.S).group(1)
    outside = re.sub(r"@media \(prefers-reduced-motion: no-preference\)\s*\{.*?\n  \}\n", "", style, flags=re.S)
    assert "[data-reveal] { opacity: 0" not in outside and "animation:" not in outside.replace("animation: none", "")


def _ctx_page(browser, **ctx_args):
    """A page with fonts blocked (tests stay offline) and page errors collected."""
    ctx = browser.new_context(**ctx_args)
    ctx.route(re.compile(r"https://fonts\.(googleapis|gstatic)\.com/.*"), lambda r: r.abort())
    page = ctx.new_page()
    errors = []
    page.on("pageerror", lambda e: errors.append(str(e)))
    return ctx, page, errors


def test_reduced_motion_shows_everything_without_animating(browser):
    ctx, page, errors = _ctx_page(browser, viewport={"width": 1280, "height": 900}, reduced_motion="reduce")
    page.goto(PAGE.as_uri())
    hidden = page.evaluate("[...document.querySelectorAll('[data-reveal], [data-load]')]"
                           ".filter(e => getComputedStyle(e).opacity !== '1').length")
    assert hidden == 0
    assert page.evaluate("document.getAnimations().length") == 0
    assert not errors
    ctx.close()


def test_without_javascript_every_section_is_visible(browser):
    ctx, page, _ = _ctx_page(browser, viewport={"width": 1280, "height": 900}, java_script_enabled=False)
    page.goto(PAGE.as_uri())
    hidden = page.evaluate("[...document.querySelectorAll('[data-reveal], [data-load]')]"
                           ".filter(e => getComputedStyle(e).opacity !== '1').length")
    assert hidden == 0
    ctx.close()


def test_sections_reveal_as_they_scroll_in_and_on_anchor_jumps(browser):
    ctx, page, errors = _ctx_page(browser, viewport={"width": 1280, "height": 900}, reduced_motion="no-preference")
    page.goto(PAGE.as_uri())
    faq = page.locator("#faq [data-reveal]")
    assert "in" not in (faq.get_attribute("class") or "")           # far down the page: not yet revealed
    page.locator("#faq").scroll_into_view_if_needed()
    page.wait_for_function("document.querySelector('#faq [data-reveal]').classList.contains('in')")
    page.evaluate("location.hash = '#founder'")                   # a nav link jump reveals its target at once
    page.wait_for_function("document.querySelector('#founder [data-reveal]').classList.contains('in')")
    assert not errors
    ctx.close()


@pytest.mark.parametrize("width", [390, 1440])
@pytest.mark.parametrize("scheme", ["light", "dark"])
def test_no_sideways_scrolling_from_phone_to_desktop(browser, width, scheme):
    ctx, page, errors = _ctx_page(browser, viewport={"width": width, "height": 900}, color_scheme=scheme)
    page.goto(PAGE.as_uri())
    assert page.evaluate("document.documentElement.scrollWidth") <= width
    assert not errors
    ctx.close()


BANNED_COPY = ("unleash", "elevate", "revolutioniz", "seamless", "cutting-edge", "next-gen", "game-chang",
               "supercharge", "empower", "leverage", "robust", "world-class", "trusted by")


def test_visible_copy_has_no_em_dashes_or_buzzwords(browser):
    ctx, page, _ = _ctx_page(browser, viewport={"width": 1280, "height": 900})
    page.goto(PAGE.as_uri())
    text = page.inner_text("body")
    assert "—" not in text
    for word in BANNED_COPY:
        assert word not in text.lower(), word
    ctx.close()


def test_readout_only_shows_what_the_sample_report_says():
    """The hero readout is a real session: its id, score and every reason appear in the published report."""
    html, report = PAGE.read_text(), SAMPLE.read_text()
    readout = re.search(r'<figure class="readout".*?</figure>', html, re.S).group(0)
    assert "6bc47213fb0849b7" in report and "Session 6bc47213" in readout
    assert "Agent · score 0.99" in report and ">0.99<" in readout
    reasons = re.findall(r'<button class="reason"[^>]*><span class="n">\d</span><span>([^<]+)</span>', readout)
    assert len(reasons) == 3
    for reason in reasons:
        assert reason in report, reason
    assert 'href="/sample-report.html"' in readout and "<title id=" in readout


def test_readout_reasons_light_their_evidence(browser):
    ctx, page, errors = _ctx_page(browser, viewport={"width": 1280, "height": 900})
    page.goto(PAGE.as_uri())
    ro = "document.getElementById('readout')"
    page.focus('.reason[data-ev="timing"]')                       # keyboard focus lights the timing rows
    assert page.evaluate(f"{ro}.dataset.ev") == "timing"
    assert page.get_attribute('.reason[data-ev="timing"]', "aria-pressed") == "true"
    page.click('.reason[data-ev="clicks"]')                       # a click pins a reason
    page.mouse.move(5, 5)
    assert page.evaluate(f"{ro}.dataset.ev") == "clicks"
    page.click('.reason[data-ev="clicks"]')                       # a second click unpins it
    page.focus("#start")                                          # moving focus away clears the highlight
    assert page.evaluate(f"{ro}.dataset.ev || ''") == ""
    assert not errors
    ctx.close()


def test_design_notes_are_never_published():
    """DESIGN.md, PRODUCT.md and .impeccable/ are working files for us, not pages for visitors."""
    config = (REPO / "_config.yml").read_text()
    for name in ("DESIGN.md", "PRODUCT.md", ".impeccable/"):
        assert f"- {name}" in config, name
    assert "DESIGN" not in (REPO / "sitemap.xml").read_text()
