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
    assert all(w <= 375 - 2 * 24 + 1 for w in offers)               # stacked, inside the page gutters
    logo = page.evaluate("document.querySelector('.mark img').currentSrc")
    assert logo.endswith("flinch-wordmark-white.svg" if scheme == "dark" else "flinch-wordmark.svg")
    bg = page.evaluate("getComputedStyle(document.body).backgroundColor")
    assert bg == ("rgb(15, 22, 29)" if scheme == "dark" else "rgb(237, 240, 243)")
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
