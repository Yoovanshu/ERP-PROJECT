"""Part 1 of the browser check: the LAYOUT of every page, in light and dark, at 1440, 768 and 390 px wide.

The pages are the ones the existing crawlers reach: `a11y_check.discover` (the public menu and footer and every demo person's sidebar) plus the
public start pages of `csp_check`, plus (with `--depth 1`) the pages those link to, a few of each kind (a detail page is one kind). For each
person and theme one browser signs in once, then opens each page at each width and records, for that visit only:

  console      an error in the browser console (a failed download is listed under `request` instead, with its address)
  script       an uncaught script error
  csp          a `securitypolicyviolation` event (the content security policy blocked something)
  request      a request that failed, or that the site answered with 400 or more (any page, image, style or script)
  status       the page itself answered 400 or more, or sent the person to the sign-in page
  overflow     the page scrolls sideways (`scrollWidth` wider than the window); the boxes that stick out are named
  clipped      header, menu, sidebar, button, chip or table-head text that its box hides or does not hold
  image        an image that was asked for and did not load

No screenshots unless `--screenshots DIR` is given (then one per failing page and variant). The work is split by person and theme over a few
browser processes (`--workers`).
"""
import re
import sys
import time
from collections import Counter, defaultdict
from concurrent.futures import ProcessPoolExecutor
from multiprocessing import get_context
from pathlib import Path
from urllib.parse import urlparse

from .layout_js import INSTALL_VIOLATION_LISTENER, LOAD_LAZY, PAGE_CHECK
from .site import BROWSER_ARGS

DEV = Path(__file__).resolve().parents[1]
if str(DEV) not in sys.path:
    sys.path.insert(0, str(DEV))
if str(DEV.parents[1]) not in sys.path:
    sys.path.insert(0, str(DEV.parents[1]))

WIDTHS = (1440, 768, 390)
HEIGHTS = {1440: 900, 768: 1024, 390: 844}
THEMES = ("light", "dark")
ID_SEGMENT = re.compile(r"/(?:\d+|[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}|[a-z0-9]+(?:-[a-z0-9]+)+)(?=/|$)")  # a number, a uuid, or a slug with hyphens (a notice, a person)
KINDS = ("console", "script", "csp", "request", "status", "overflow", "clipped", "image")


def pattern_of(path):
    """A path with its ids replaced, so that every detail page of one kind has the same pattern."""
    return ID_SEGMENT.sub("/{id}", urlparse(path).path)


DOWNLOADS = (".ics", ".pdf", ".xlsx", ".csv", ".txt", "format=xlsx", "format=csv", "format=pdf", "download", "export")  # an address that hands over a file, not a page


def is_download(address):
    """True for an address that is a file to save (a calendar entry, a spreadsheet, a PDF), which has no layout to check."""
    return any(word in address.lower() for word in DOWNLOADS)


ID_IN_TEXT = re.compile(r"[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}")


def plain_detail(text):
    """A problem's words without the parts that change from visit to visit (the port, an id in an address), so that the same problem groups together."""
    return re.sub(r"localhost:\d+", "localhost", ID_IN_TEXT.sub("{id}", text))


def page_type(who, persona_kinds):
    """The words the report uses for the kind of page: public, or the portal of the person's kind."""
    return "public pages" if not who else f"{persona_kinds.get(who, 'person').lower()} portal pages"


# --- finding the pages -----------------------------------------------------------------------------------------

def discover(browser, base, emails, depth, per_pattern, max_pages, include_public=True):
    """{email or "": [paths]}: the menu, footer and sidebar addresses of the visitor and each person, and with depth 1 the pages linked from them.

    Never opens a logout, download or export address. Pages of the page editor and the Django admin are left out: they are another product's layout.
    """
    import a11y_check
    import csp_check

    a11y_check.CRAWL_PEOPLE = list(emails)
    found = defaultdict(list)
    for path, who, _ in a11y_check.discover(browser, base, emails):
        if not is_download(path) and not path.startswith("/.well-known/"):
            found[who].append(path)
    found[""] += [path for path in csp_check.PUBLIC_START if path not in found[""]]
    pages = {}
    for who in (["", *emails] if include_public else list(emails)):
        known = list(dict.fromkeys(found.get(who, [])))
        if depth > 0 and known:
            context = browser.new_context(viewport={"width": 1440, "height": 900})
            page = context.new_page()
            try:
                if who:
                    a11y_check.sign_in(page, base, who)
                count = Counter(pattern_of(path) for path in known)
                for path in known:
                    try:
                        page.goto(base + path, wait_until="domcontentloaded", timeout=20000)
                        page.wait_for_timeout(250)
                        links = csp_check.links_on(page)
                    except Exception:  # noqa: BLE001 - a page that does not open is reported by the visit itself
                        continue
                    for link in links:
                        pattern = pattern_of(link)
                        if (link in known or count[pattern] >= per_pattern or pattern.startswith(("/cms", "/django-admin", "/accounts/logout"))
                                or (who and pattern.startswith("/accounts/")) or is_download(link)):
                            continue
                        known.append(link)
                        count[pattern] += 1
            finally:
                context.close()
        pages[who] = known[:max_pages]
    return pages


# --- one person, one theme -------------------------------------------------------------------------------------

def visit_person(task):
    """Open every page of one person (or of a visitor, `who` empty) in one theme at every width. Runs in its own process and browser.

    `task` is a dict: base, who, paths, theme, widths, settle (milliseconds), shots (a folder or None). Returns {"findings": [...], "visits": n, "seconds": s}.
    """
    from playwright.sync_api import sync_playwright

    import a11y_check

    base, who, theme = task["base"], task["who"], task["theme"]
    findings, bucket, started = [], [], time.time()
    shots = Path(task["shots"]) if task.get("shots") else None
    visits = 0
    with sync_playwright() as pw:
        browser = pw.chromium.launch(args=BROWSER_ARGS)
        context = browser.new_context(viewport={"width": 1440, "height": 900}, reduced_motion="reduce")
        context.add_init_script(f"try {{ localStorage.setItem('fcb-theme', '{theme}'); }} catch (e) {{}}")
        context.add_init_script(INSTALL_VIOLATION_LISTENER)
        context.expose_function("__reportViolation", lambda raw: bucket.append(("csp", raw)))
        page = context.new_page()
        page.on("console", lambda m: bucket.append(("console", m.text)) if m.type == "error" and not m.text.startswith("Failed to load resource") else None)
        page.on("pageerror", lambda e: bucket.append(("script", str(e)[:200])))
        page.on("requestfailed", lambda r: None if "ERR_ABORTED" in (r.failure or "") else bucket.append(("request", f"{r.url} {r.failure}")))
        page.on("response", lambda r: bucket.append(("request", f"{r.status} {r.url}")) if r.status >= 400 and not r.url.endswith("/favicon.ico") else None)
        try:
            if who:
                try:
                    a11y_check.sign_in(page, base, who)
                except Exception as error:  # noqa: BLE001
                    findings.append(dict(who=who, path="/accounts/login/", theme=theme, width=0, kind="status", detail=f"could not sign in: {str(error)[:120]}"))
                    return {"findings": findings, "visits": 0, "seconds": time.time() - started}
            for path in task["paths"]:
                for width in task["widths"]:
                    visits += 1
                    bucket.clear()
                    found = visit_page(page, base, path, width, theme, task["settle"], bucket, signed_in=bool(who))
                    for kind, detail in found:
                        findings.append(dict(who=who, path=path, theme=theme, width=width, kind=kind, detail=detail))
                    if found and shots:
                        shots.mkdir(parents=True, exist_ok=True)
                        name = re.sub(r"[^A-Za-z0-9]+", "-", f"{who or 'visitor'}-{path}-{theme}-{width}").strip("-")[:120]
                        try:
                            page.screenshot(path=str(shots / f"{name}.png"), full_page=False)
                        except Exception:  # noqa: BLE001 - a screenshot is a courtesy
                            pass
        finally:
            context.close()
            browser.close()
    return {"findings": findings, "visits": visits, "seconds": time.time() - started}


def visit_page(page, base, path, width, theme, settle, bucket, signed_in=True):
    """Open one page at one width and return [(kind, detail)] for everything wrong with it."""
    problems = []
    page.set_viewport_size({"width": width, "height": HEIGHTS[width]})
    try:
        response = page.goto(base + path, wait_until="domcontentloaded", timeout=25000)
    except Exception as error:  # noqa: BLE001
        if "Download is starting" in str(error):  # the address hands over a file: there is no page to look at
            return []
        return [("status", f"did not load: {str(error)[:100]}")]
    if response is not None and response.status >= 400:
        problems.append(("status", f"the page answered {response.status}"))
    if response is not None and not response.headers.get("content-type", "text/html").startswith("text/html"):
        return problems  # a text or data file: its status is checked, it has no layout
    if signed_in and "/accounts/login" in urlparse(page.url).path and "/accounts/login" not in path:
        problems.append(("status", "the person was sent to the sign-in page"))
    try:
        page.wait_for_load_state("load", timeout=4000)
    except Exception:  # noqa: BLE001 - something is still loading: the checks below look at what is there
        pass
    try:
        page.evaluate("document.fonts && document.fonts.ready ? document.fonts.ready.then(() => 1) : 1")
        page.evaluate(LOAD_LAZY)
        page.wait_for_timeout(settle)
        data = page.evaluate(PAGE_CHECK)
    except Exception as error:  # noqa: BLE001 - the page navigated away while it was being read
        return problems + [("status", f"could not be read: {str(error)[:100]}")]
    if data["theme"] != theme:
        problems.append(("status", f"showed the {data['theme'] or 'unknown'} theme when {theme} was asked for"))
    for box in data["over"]:
        problems.append(("overflow", f"scrolls sideways: {box['sel']} reaches {box['right']} px in a {data['innerWidth']} px window (it is {box['width']} px wide)"))
    for box in data["clipped"]:
        problems.append(("clipped", f"{box['sel']}: {box['why']} (\"{box['text']}\")"))
    for src in data["images"]:
        problems.append(("image", f"did not load: {src}"))
    for kind, detail in dict.fromkeys(bucket):
        problems.append((kind, detail[:300]))
    return problems


# --- proving the detectors ---------------------------------------------------------------------------------------

SELF_TEST_PAGE = """<!doctype html><html data-theme="light"><head><meta charset="utf-8"><title>Detector test</title></head><body>
<header><nav><a href="#" style="display:inline-block;width:50px;white-space:nowrap">A long menu entry</a></nav></header>
<button class="btn" style="width:60px;overflow:hidden;white-space:nowrap">A very long button label</button>
<div id="wide" style="width:700px;height:20px"></div><img src="data:image/png;base64,AAAA" alt="">
</body></html>"""


def self_test(browser):
    """Show that the detectors see what they are meant to see: a page with a 700 px box, a menu entry and a button label that do not fit, and a broken image.

    Returns (ok, one sentence). The crawl reports nothing for a clean site, so it is worth knowing the same page would have been reported."""
    context = browser.new_context(viewport={"width": 390, "height": 844})
    try:
        page = context.new_page()
        page.set_content(SELF_TEST_PAGE)
        data = page.evaluate(PAGE_CHECK)
    finally:
        context.close()
    over = any("wide" in box["sel"] for box in data["over"])
    clipped = {box["text"].split()[1] for box in data["clipped"]}  # "A long menu entry" and "A very long button label"
    broken = bool(data["images"])
    ok = over and {"long", "very"} <= clipped and broken
    return ok, (f"the detectors reported the 700 px box ({'yes' if over else 'NO'}), the menu entry and the button label that do not fit ({'yes' if {'long', 'very'} <= clipped else 'NO'}) "
                f"and the broken image ({'yes' if broken else 'NO'}) on a page made to have them")


# --- the whole run ---------------------------------------------------------------------------------------------

def run(site, emails, persona_kinds, include_public=True, depth=0, per_pattern=1, max_pages=80, workers=1, settle=150, shots=None, say=print):
    """Crawl the site that `site` serves and return a dict: pages (per person), visits, seconds, findings, and the counts the report needs."""
    from playwright.sync_api import sync_playwright

    started = time.time()
    with sync_playwright() as pw:
        browser = pw.chromium.launch(args=BROWSER_ARGS)
        try:
            proved, how = self_test(browser)
            say(f"  detector self-test: {how}")
            if not proved:
                raise RuntimeError("The layout detectors did not see the faults they are meant to see, so an empty crawl would mean nothing: " + how)
            pages = discover(browser, site.base, emails, depth, per_pattern, max_pages, include_public)
        finally:
            browser.close()
    total = sum(len(paths) for paths in pages.values())
    say(f"  {total} addresses found for {len(pages)} visitors ({', '.join(f'{(who or 'public')}: {len(paths)}' for who, paths in pages.items())})")
    tasks = [dict(base=site.base, who=who, paths=paths, theme=theme, widths=WIDTHS, settle=settle, shots=str(shots) if shots else None)
             for who, paths in pages.items() for theme in THEMES]
    findings, visits = [], 0
    with ProcessPoolExecutor(max_workers=max(1, workers), mp_context=get_context("spawn")) as pool:
        for done, result in enumerate(pool.map(visit_person, tasks), start=1):
            findings += result["findings"]
            visits += result["visits"]
            task = tasks[done - 1]
            say(f"  [{done}/{len(tasks)}] {task['who'] or 'public'} ({task['theme']}): {result['visits']} visits in {result['seconds']:.0f} s, {len(result['findings'])} findings")
    return {"pages": pages, "visits": visits, "seconds": time.time() - started, "findings": findings, "persona_kinds": persona_kinds, "self_test": how}


def summarise(result):
    """Counts for the report: by kind of problem, by kind of page, by width and theme; and the failures grouped (one line for the same problem
    on the same page seen at several widths and themes)."""
    findings = result["findings"]
    kinds = Counter(f["kind"] for f in findings)
    types = defaultdict(lambda: {"pages": 0, "visits": 0, "failing visits": 0})
    for who, paths in result["pages"].items():
        label = page_type(who, result["persona_kinds"])
        types[label]["pages"] += len(paths)
        types[label]["visits"] += len(paths) * len(WIDTHS) * len(THEMES)
    failing = {(f["who"], f["path"], f["theme"], f["width"]) for f in findings}
    for who, path, theme, width in failing:
        types[page_type(who, result["persona_kinds"])]["failing visits"] += 1
    grouped = defaultdict(lambda: {"variants": set(), "people": set()})
    for f in findings:
        key = (f["kind"], pattern_of(f["path"]), plain_detail(f["detail"]))
        grouped[key]["variants"].add((f["theme"], f["width"]))
        grouped[key]["people"].add(f["who"] or "visitor")
    return {"kinds": kinds, "types": dict(types), "failing_visits": len(failing), "groups": grouped}
