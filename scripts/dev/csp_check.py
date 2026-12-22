"""Open the site in a real browser and report everything the content security policy (or a script error) breaks.

Needs a running site with the demo data, and the dev tools:  .venv/bin/python -m pip install -r requirements-dev.txt
(Chromium comes with Playwright: `playwright install chromium`, or set PLAYWRIGHT_BROWSERS_PATH to a folder that has it.)

    .venv/bin/python manage.py runserver 127.0.0.1:8000        (one terminal)
    .venv/bin/python scripts/dev/csp_check.py                  (another)
    .venv/bin/python scripts/dev/csp_check.py --base-url http://127.0.0.1:8917 --max-pages 25 --people student@fcb.example,office@fcb.example

What it does, for the public site and then for every demo person (signed in through the sign-in form, password from core/demo.py):
  1. Opens the main pages and follows links two levels deep (never logging out, downloading or posting). `--also EMAIL=PATH` adds a page
     for one person, to reach screens that sit deeper than the crawl (an attendance register, a letter template).
  2. On each page: clicks every visible button that has an Alpine @click, opens menus, uses the theme switch, quick-find (Ctrl+K),
     types into live filters, and changes one auto-submitting filter.
  3. Collects every `securitypolicyviolation` event, console error, Alpine expression error, script error and blocked request.
It ends with a summary and exits 1 when anything in 3 was found (failed page loads are listed but do not fail the run by themselves).
Run it against a COPY of the database: it clicks things.
"""
import argparse
import json
import sys
from collections import Counter, deque
from pathlib import Path
from urllib.parse import urldefrag, urlparse

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))
from core.demo import DEMO_PASSWORD, PERSONAS  # noqa: E402  (plain data, needs no Django set-up)

try:
    from playwright.sync_api import sync_playwright
except ImportError:
    raise SystemExit("Playwright is not installed. Run: .venv/bin/python -m pip install -r requirements-dev.txt")

PUBLIC_START = ["/", "/programmes/", "/people/", "/notices/", "/verify/", "/search/?q=finance", "/accounts/login/", "/security/",
                "/timetable/", "/campus/", "/events/", "/placements/", "/grievance/", "/about/"]
ADMIN_START = ["/cms/", "/cms/pages/", "/cms/images/", "/cms/documents/", "/cms/snippets/", "/django-admin/", "/django-admin/core/user/"]
SKIP = ("/accounts/logout", "/accounts/demo-login", "/files/", "/media/", "/static/", "/documents/", "export", "download", ".pdf", ".xlsx", ".csv")
INSTALL_LISTENER = """
window.addEventListener('securitypolicyviolation', function (e) {
  window.__reportViolation(JSON.stringify({directive: e.violatedDirective, blocked: e.blockedURI, sample: (e.sample || '').slice(0, 80), source: e.sourceFile || '', line: e.lineNumber}));
}, true);
"""
CLICKABLE = """
() => [...document.querySelectorAll('*')].filter(el => el.tagName !== 'A' && !(el.tagName === 'BUTTON' && el.type === 'submit')
  && [...el.attributes].some(a => (a.name.startsWith('@click') || a.name.startsWith('x-on:click')) && !a.name.includes('.outside'))
  && el.getClientRects().length > 0).slice(0, 10).map(el => { el.setAttribute('data-csp-probe', ''); return el.outerHTML.slice(0, 60); })
"""


class Findings:
    def __init__(self):
        self.items = Counter()
        self.pages = 0
        self.clicks = 0
        self.checks = 0

    def add(self, kind, who, url, message):
        self.items[(kind, who, urlparse(url).path, message[:240])] += 1

    def failing(self):
        return {k: v for k, v in self.items.items() if k[0] != "http"}


def watch(page, findings, who):
    page.on("console", lambda m: findings.add("console", who, page.url, m.text) if m.type == "error" and "status of 4" not in m.text else
            (findings.add("alpine", who, page.url, m.text) if m.type == "warning" and "Alpine" in m.text else None))
    page.on("pageerror", lambda e: findings.add("script", who, page.url, str(e)))
    # ERR_ABORTED is what a page leaving while a request is open looks like (Wagtail's "release this page" beacon): not a block.
    page.on("requestfailed", lambda r: None if "ERR_ABORTED" in (r.failure or "") else findings.add("blocked", who, page.url, f"{r.url} {r.failure}"))
    page.on("response", lambda r: findings.add("http", who, page.url, f"{r.status} {r.url}") if r.status >= 400 and urlparse(r.url).path != "/favicon.ico" else None)


def exercise(page, findings, who, state):
    """Use the page the way a person would, so that scripts and handlers actually run."""
    findings.checks += 1
    if not state.get("theme"):  # the theme switch, once per sign-in: it must flip the page and flip back
        toggle = page.query_selector("[data-theme-toggle]")
        if toggle and toggle.is_visible():
            before = page.evaluate("document.documentElement.dataset.theme")
            toggle.click()
            if page.evaluate("document.documentElement.dataset.theme") == before:
                findings.add("interaction", who, page.url, "theme switch did not change the theme")
            toggle.click()
            state["theme"] = True
    if page.query_selector("#finder"):  # quick-find opens with Ctrl+K, searches through htmx and closes with Escape
        page.keyboard.press("Control+k")
        page.wait_for_timeout(150)
        if not page.evaluate("document.getElementById('finder').open"):
            findings.add("interaction", who, page.url, "quick-find did not open with Ctrl+K")
        else:
            page.keyboard.type("ma")
            page.wait_for_timeout(700)
            page.keyboard.press("Escape")  # the first Escape empties a search box, the second closes the dialog
            page.keyboard.press("Escape")
            page.wait_for_timeout(150)
    for label in page.evaluate(CLICKABLE):  # every visible Alpine @click
        probe = page.query_selector("[data-csp-probe]")
        if probe is None:
            break
        probe.evaluate("el => el.removeAttribute('data-csp-probe')")
        if not (probe.is_visible() and probe.is_enabled()):
            continue  # an earlier click changed the page: this button is hidden or switched off now, as it should be
        try:
            probe.click(timeout=3000)
            findings.clicks += 1
        except Exception as error:
            findings.add("interaction", who, page.url, f"could not click {label}: {str(error)[:80]}")
        page.wait_for_timeout(80)
        page.evaluate("document.querySelectorAll('dialog[open]').forEach(d => d.close())")  # a click may have opened quick-find
        page.keyboard.press("Escape")  # ... or a menu, whose panel would cover the next button
    preview = page.query_selector('[data-side-panel-toggle="preview"]')  # the page editor's preview is a frame of our own page
    if preview and preview.is_visible():
        preview.click()
        page.wait_for_timeout(2500)
        if len(page.frames) < 2:
            findings.add("interaction", who, page.url, "the page editor's preview did not open")
    for opener in page.query_selector_all("[data-open-dialog]")[:1]:  # an htmx button that opens a dialog, then a button that closes it
        if opener.is_visible():
            opener.click()
            page.wait_for_timeout(500)
            dialog_id = opener.get_attribute("data-open-dialog")
            if not page.evaluate(f"document.getElementById('{dialog_id}').open"):
                findings.add("interaction", who, page.url, f"dialog {dialog_id} did not open after its request")
            else:
                page.click(f"#{dialog_id} [data-close-dialog]", timeout=1500)
    box = page.query_selector("form.filters input:not([type=hidden])")  # a live filter: typing sends an htmx request
    if box and box.is_visible():
        box.fill("a")
        page.wait_for_timeout(600)
    for menu in page.query_selector_all(".menu > button")[:2]:
        try:
            menu.click(timeout=1500)
        except Exception as error:
            findings.add("interaction", who, page.url, f"could not open a menu: {str(error)[:80]}")
        page.wait_for_timeout(150)
        page.keyboard.press("Escape")


def autosubmit(page, findings, who):
    """Change one auto-submitting filter. Last on the page, because it leaves the page."""
    select = page.query_selector("select[data-autosubmit]")
    if select is None or not select.is_visible() or len(select.query_selector_all("option")) < 2:
        return
    before = page.url
    try:
        with page.expect_navigation(timeout=4000):
            select.select_option(index=1)
    except Exception:
        findings.add("interaction", who, before, "an auto-submitting filter did not send its form")


def links_on(page):
    found = []
    for href in page.eval_on_selector_all("a[href]", "els => els.map(a => a.getAttribute('href'))"):
        href = urldefrag(href)[0]
        if not href.startswith("/") or href.startswith("//") or any(word in href for word in SKIP):
            continue
        found.append(href)
    return found


def crawl(page, base, start, findings, who, max_pages, depth=2, allow_admin=False):
    seen, queue, state = set(), deque((url, 0) for url in start), {}
    while queue and len(seen) < max_pages:
        url, level = queue.popleft()
        key = urlparse(url).path
        if key in seen or (not allow_admin and key.startswith(("/cms", "/django-admin"))):
            continue
        seen.add(key)
        try:
            page.goto(base + url, wait_until="load", timeout=15000)
            page.wait_for_load_state("networkidle", timeout=6000)
        except Exception as error:
            findings.add("http", who, url, f"did not load: {str(error)[:100]}")
            continue
        findings.pages += 1
        page.wait_for_timeout(250)
        exercise(page, findings, who, state)
        if level < depth:
            queue.extend((link, level + 1) for link in links_on(page) if urlparse(link).path not in seen)
        autosubmit(page, findings, who)
    return seen


def sign_in(page, base, email, findings):
    page.goto(base + "/accounts/login/")
    page.fill("input[name=username]", email)
    page.fill("input[name=password]", DEMO_PASSWORD)
    page.click("main button[type=submit], form button[type=submit]")
    try:
        page.wait_for_url(lambda url: "/accounts/login" not in url, timeout=8000)
        if "/portal/privacy/notice/" in page.url:  # a person who has not read the current privacy notice is shown it once (a new database)
            page.click("form button[type=submit]")
            page.wait_for_url(lambda url: "/portal/privacy/notice/" not in url, timeout=8000)
        return True
    except Exception:
        findings.add("interaction", email, page.url, "sign-in did not finish")
        return False


def main():
    parser = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    parser.add_argument("--base-url", default="http://127.0.0.1:8000")
    parser.add_argument("--max-pages", type=int, default=40, help="pages per person (default 40)")
    parser.add_argument("--depth", type=int, default=2, help="how many links deep to follow from the first pages (default 2)")
    parser.add_argument("--also", action="append", default=[], metavar="EMAIL=PATH",
                        help="a page that person must open as well, for example office@fcb.example=/portal/fees/office/proofs/ (repeatable)")
    parser.add_argument("--no-public", action="store_true", help="skip the public site")
    parser.add_argument("--people", default="", help="comma separated emails; default every demo person")
    args = parser.parse_args()
    base = args.base_url.rstrip("/")
    people = [p["email"] for p in PERSONAS if not args.people or p["email"] in args.people.split(",")]
    findings = Findings()
    with sync_playwright() as pw:
        browser = pw.chromium.launch()

        def new_context(width=1440, height=900):
            context = browser.new_context(viewport={"width": width, "height": height}, permissions=["clipboard-read", "clipboard-write"])
            context.expose_function("__reportViolation", lambda raw: findings.add("csp", who_now[0], json.loads(raw).get("source") or "", raw))
            context.add_init_script(INSTALL_LISTENER)
            return context

        who_now = ["public"]
        for label, size in (() if args.no_public else (("public", (1440, 900)), ("public, phone", (390, 844)))):
            who_now[0] = label
            context = new_context(*size)
            page = context.new_page()
            watch(page, findings, label)
            crawl(page, base, PUBLIC_START, findings, label, args.max_pages, depth=args.depth)
            if size[0] < 500:  # the phone menu on the public site is an Alpine sheet
                page.goto(base + "/")
                page.click(".site-menu-btn")
                page.wait_for_timeout(300)
                if not page.is_visible(".site-sheet"):
                    findings.add("interaction", label, page.url, "the phone menu did not open")
            context.close()
        for email in people:
            who_now[0] = email
            context = new_context()
            page = context.new_page()
            watch(page, findings, email)
            if sign_in(page, base, email, findings):
                mine = [path for who, _, path in (item.partition("=") for item in args.also) if who == email]
                crawl(page, base, ["/portal/"] + [path for path in mine if not path.startswith(("/cms", "/django-admin"))], findings, email,
                      args.max_pages, depth=args.depth)
                if email == "admin@fcb.example":  # the editor and the Django admin run under the looser policy
                    crawl(page, base, [path for path in mine if path.startswith(("/cms", "/django-admin"))] + ADMIN_START, findings,
                          email + " (admin areas)", 20, depth=1, allow_admin=True)
            context.close()
        browser.close()

    print(f"\nPages opened: {findings.pages}   pages exercised: {findings.checks}   Alpine clicks: {findings.clicks}")
    bad, http = findings.failing(), {k: v for k, v in findings.items.items() if k[0] == "http"}
    for kind in ("csp", "blocked", "script", "console", "alpine", "interaction"):
        rows = [(k, v) for k, v in bad.items() if k[0] == kind]
        print(f"  {kind:12} {sum(v for _, v in rows)}")
        for (_, who, path, message), count in rows[:12]:
            print(f"      x{count} [{who}] {path}: {message}")
    print(f"  http problems (listed, not counted as failures): {sum(http.values())}")
    for (_, who, path, message), count in list(http.items())[:10]:
        print(f"      x{count} [{who}] {path}: {message}")
    print("PROBLEMS:", sum(bad.values()))
    return 1 if bad else 0


if __name__ == "__main__":
    raise SystemExit(main())
