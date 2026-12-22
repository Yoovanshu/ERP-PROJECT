"""The five pages the keyboard check covers, what is done on each, and the runner that applies every group of checks to one page and width."""
from pathlib import Path

import a11y_check

from . import interact
from .motion_zoom import check_motion, check_zoom
from .report import FAIL, KNOWN, NOTE, PASS, Report
from .structure import check_labels
from .walk import check_indicators, describe, order_problems, tab_walk, unreached

PROBES = (Path(__file__).parent / "probes.js").read_text(encoding="utf-8")
G = "Keyboard"


def pages_spec():
    """(title, who, path, what is done on the page). `who` is a demo email, or "" for a visitor."""
    return [
        ("Sign-in page", "", "/accounts/login/", {"form": "main form.form", "theme": True}),
        ("Student portal home", "student@fcb.example", "/portal/", {"theme": True, "menus": True, "finder": True, "portal_menu": True}),
        ("Form: Service Desk request", "student@fcb.example", "/portal/services/new/bonafide/", {"form": "main form.form"}),
        ("Table: office student list", "office@fcb.example", "/portal/people/students/", {"table": True}),
        ("Public home page", "", "/", {"theme": True, "public_menu": True, "scene": True}),
        ("Media page: gallery and videos", "", "/media-demo/", {"gallery": True, "optional": True}),
    ]


def opener(browser, base, who, path):
    """A function that opens the page in a new browser context and returns (page, close)."""
    def make(theme="light", reduce=True, width=1440, scale=1, bypass=False):
        context = browser.new_context(viewport={"width": width, "height": 900 if width > 600 else 844}, device_scale_factor=scale,
                                      reduced_motion="reduce" if reduce else "no-preference", bypass_csp=bypass)
        context.add_init_script(f"try {{ localStorage.setItem('fcb-theme', '{theme}'); }} catch (e) {{}}")
        context.add_init_script(PROBES)
        page = context.new_page()
        if who:
            a11y_check.sign_in(page, base, who)
        page.goto(base + path, wait_until="load")
        try:
            page.wait_for_load_state("networkidle", timeout=8000)
        except Exception:  # noqa: BLE001 - a page that keeps polling (the live board) never goes idle
            pass
        page.wait_for_timeout(500)
        return page, context.close
    return make


def walk_rows(page, report, stops, problems):
    """The rows that come from one pass of Tab over the page."""
    order = "; ".join(f"{i + 1}. {describe(s)}" for i, s in enumerate(stops[:14])) + (f"; ... {len(stops) - 14} more, last: {describe(stops[-1])}" if len(stops) > 14 else "")
    report.add(G, f"Tab order ({len(stops)} stops)", NOTE, order)
    missing = unreached(page, stops)
    report.ok(G, "Every control can be reached with Tab (WCAG 2.1.1)", not missing, f"all {len(stops)} reached", "not reached: " + "; ".join(describe(m) for m in missing[:6]))
    trap = problems["stuck"] or problems["cycle_without_start"]
    report.ok(G, "No keyboard trap (WCAG 2.1.2)", not trap and problems["closed"], "Tab leaves the page after the last control", trap or "Tab never came back to the start")
    if problems["media"]:
        report.add(G, "Video and audio players take Tab in and let it go (WCAG 2.1.2)", PASS, "; ".join(problems["media"][:3]))
    report.ok(G, "Focus is never lost to the page body in the middle of the page (WCAG 2.4.3)", not problems["lost"], "", "focus vanished " + "; ".join(problems["lost"][:4]))
    moves = order_problems(stops)
    report.ok(G, "Tab order follows the visual order (WCAG 2.4.3, 1.3.2)", not moves, "", "; ".join(moves[:4]))
    mouse = page.evaluate("() => window.__a11y.mouseOnly()")
    report.ok(G, "No control that only a mouse can use", not mouse, "", "; ".join(f"{m['tag']}.{m['cls']} '{m['text']}' ({m['why']})" for m in mouse[:5]))


def interactions(page, report, flags, width):
    if flags.get("theme"):
        interact.theme_switch(page, report)
    if flags.get("menus"):
        interact.menu(page, report, ".topbar__icon", "Notifications menu")
        interact.menu(page, report, ".topbar .menu:last-of-type > button", "Account menu")
    if flags.get("finder"):
        interact.quick_find(page, report)
    if flags.get("portal_menu") and width <= 900:
        interact.mobile_menu_portal(page, report)
    if flags.get("public_menu") and width <= 900:
        interact.mobile_menu_public(page, report)
    if flags.get("table"):
        interact.scroll_by_keyboard(page, report)
        if interact.focus(page, "select[name=batch]"):
            page.evaluate("() => { const s = document.querySelector('select[name=batch]'); s.selectedIndex = Math.min(1, s.options.length - 1); s.dispatchEvent(new Event('change', {bubbles: true})); }")
            page.wait_for_timeout(1200)
            live = page.evaluate("() => { const t = document.getElementById('student-rows'); const l = document.getElementById('fcb-live'); return !!(t && t.closest('[aria-live]')) || !!(l && l.textContent.trim()); }")
            report.ok("Screen reader", "Filtering tells a screen reader the new result (WCAG 4.1.3)", live, "a live region carries the result", "the table is swapped silently: no live region says what changed")
        interact.confirm_dialog(page, report, "form[data-confirm] button")
    if flags.get("form"):
        interact.failed_submit(page, report, flags["form"])
    if flags.get("gallery"):
        interact.gallery_viewer(page, report)


def run_page(browser, base, title, who, path, flags, width, axe_note=""):
    """Every group of checks for one page at one width. Returns the Report."""
    report = Report(title, path, who, width)
    make = opener(browser, base, who, path)
    page, close = make("light", width=width)
    try:
        interact.skip_link(page, report)
        stops, problems = tab_walk(page)
        walk_rows(page, report, stops, problems)
        check_indicators(page, stops, "light", report, "Visible focus")
        check_labels(page, report)
        interactions(page, report, flags, width)
    finally:
        close()
    page, close = make("dark", width=width)
    try:
        stops_dark, _ = tab_walk(page)
        report.ok(G, "Dark theme has the same tab order", [s["text"] + s["ariaLabel"] for s in stops_dark] == [s["text"] + s["ariaLabel"] for s in stops], "", "the order differs from the light theme")
        check_indicators(page, stops_dark, "dark", report, "Visible focus")
    finally:
        close()
    if width >= 1000:
        check_motion(lambda reduce: make("light", reduce=reduce, width=width), report, flags.get("scene", False))
    check_zoom(lambda w, scale: make("light", width=w, scale=scale, bypass=True), report, width)
    return report
