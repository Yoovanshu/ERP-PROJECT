"""The screen reader checks of keyboard_check.py over every page of the crawl (the pages a visitor and each demo person reach from the menus, and a
sample of what those pages link to), one load per page: names, landmarks, headings, fields, tables, images, references, language, title, controls that
only a mouse can use. It finds the structure problems that axe's rules do not cover on pages the five-page check does not visit."""
from collections import Counter, defaultdict

import a11y_check

from .motion_zoom import check_pause
from .pages import PROBES
from .report import FAIL, Report
from .structure import check_labels


def run_site(browser, base, people=None, detail=True):
    """Return the Reports of every page (public pages and every demo person's pages), at 1440 px in the light theme."""
    people = people or a11y_check.CRAWL_PEOPLE
    pages = [("/", "", "/"), ("/accounts/login/", "", "/accounts/login/")]
    known = {(who, path) for _, who, path in pages}
    pages += [p for p in a11y_check.discover(browser, base, people, detail) if (p[1], p[2]) not in known]
    reports = []

    def open_page(who):
        """A new browser context for this person (signed in), or (None, None) when they cannot sign in."""
        context = browser.new_context(viewport={"width": 1440, "height": 900}, reduced_motion="reduce")
        context.add_init_script("try { localStorage.setItem('fcb-theme', 'light'); } catch (e) {}")
        context.add_init_script(PROBES)
        page = context.new_page()
        if who:
            try:
                a11y_check.sign_in(page, base, who)
            except Exception as error:  # noqa: BLE001
                print(f"Could not sign in as {who}: {str(error)[:100]}", flush=True)
                context.close()
                return None, None
        return context, page

    for who in dict.fromkeys(who for _, who, _ in pages):
        context, page = open_page(who)
        if context is None:
            continue
        for _, owner, path in pages:
            if owner != who:
                continue
            report = Report(path, path, who, 1440)
            try:
                try:
                    page.goto(base + path, wait_until="load", timeout=20000)
                    page.wait_for_load_state("networkidle", timeout=6000)
                except Exception:  # noqa: BLE001 - a page that keeps polling never goes idle; use what is there
                    pass
                page.wait_for_timeout(300)
                check_labels(page, report)
                mouse = page.evaluate("() => window.__a11y.mouseOnly()")
                report.ok("Keyboard", "No control that only a mouse can use", not mouse, "", "; ".join(f"{m['tag']}.{m['cls']} '{m['text']}' ({m['why']})" for m in mouse[:4]))
            except Exception as error:  # noqa: BLE001 - say so, and carry on with a fresh page if this one died
                report.add("Run", "The page could be read", FAIL, f"{path}: {str(error)[:120]}")
                if "closed" in str(error):
                    try:
                        context.close()
                    except Exception:  # noqa: BLE001
                        pass
                    context, page = open_page(who)
                    if context is None:
                        break
            reports.append(report)
        print(f"  site pass: {who or 'visitor'} done ({len(reports)} pages so far)", flush=True)
        if context is not None:
            context.close()
    for path in ("/", "/campus/", "/placements/", "/grievance/"):  # the public pages whose art moves by itself: each needs the pause button
        context = browser.new_context(viewport={"width": 1440, "height": 900}, reduced_motion="no-preference")
        context.add_init_script(PROBES)
        page = context.new_page()
        page.goto(base + path, wait_until="load")
        page.wait_for_timeout(2000)
        report = Report(path + " (moving content)", path, "", 1440)
        check_pause(page, report)
        reports.append(report)
        context.close()
    return reports


def summarise(reports):
    """Text for the console: how many pages, and each failing check with the pages it failed on (pages that look alike are counted, not repeated)."""
    by_check = defaultdict(list)
    for report in reports:
        for row in report.failures():
            by_check[row["check"]].append((report.who or "visitor", report.path, row["detail"]))
    lines = [f"Whole site: {len(reports)} pages read, {sum(len(v) for v in by_check.values())} failing checks on {len({(r.who, r.path) for r in reports if r.failures()})} pages."]
    for check, items in sorted(by_check.items(), key=lambda item: -len(item[1])):
        shape = Counter(path.rstrip("/").rsplit("/", 1)[0] or "/" for _, path, _ in items)
        lines.append(f"  {check}: {len(items)} pages (for example {items[0][1]} as {items[0][0]}: {items[0][2][:140]}); groups: " + ", ".join(f"{k} x{v}" for k, v in shape.most_common(4)))
    return "\n".join(lines)
