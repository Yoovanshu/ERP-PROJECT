"""Check five pages with the keyboard only, the way a person who cannot use a mouse or a screen would: sign-in, a portal home, a form, a table, the public home page.

What it runs, for each page at 1440 px and 390 px wide (all in Chromium through Playwright):
  Keyboard         Tab through the whole page and record the order; every control reachable; no keyboard trap; focus never lost to the page body; the order
                   follows the layout; no control that only a mouse can use; the skip link; the theme switch, menus, quick-find (its key), the phone menus and
                   the confirm dialog open and close with Enter, Space and Escape and give focus back; wide tables scroll with the arrow keys.
  Visible focus    for every stop, a picture with focus and one without: the change must be visible and reach 3 to 1 (WCAG 2.4.7, 1.4.11), in light and dark.
  Screen reader    names from Chromium's accessibility tree (every control named, the name contains the words on screen), landmarks, headings, fields and their
                   labels, errors tied to fields after a failed submit, tables, images and icons, references, language, title.
  Reduced motion   with "prefers-reduced-motion: reduce": no animation or transition longer than 0.2 s runs; marquees and the home page scroll story stand still.
  Zoom and spacing 200 and 400 per cent zoom (640 and 320 px wide at scale 2): no sideways scroll, nothing cut off; the text spacing of WCAG 1.4.12.

It starts its own copy of the site on a free port with a COPY of the demo database (the real db.sqlite3 is only read; the pages are signed in to and a form is
sent), and stops it at the end. The demo data must exist: `python manage.py migrate && python manage.py seed_demo`.

    .venv/bin/python scripts/dev/keyboard_check.py                         all five pages, both widths, about ten minutes
    .venv/bin/python scripts/dev/keyboard_check.py --page "Form"           only the pages whose title contains the word
    .venv/bin/python scripts/dev/keyboard_check.py --widths 1440           one width
    .venv/bin/python scripts/dev/keyboard_check.py --session               also test the warning before a sign-out on a second copy of the site with the limits
                                                                           shortened to one minute (it waits for real time: about three minutes)
    .venv/bin/python scripts/dev/keyboard_check.py --site                  also run the screen reader checks over every page of the crawl (about 300 pages, ten more minutes)
    .venv/bin/python scripts/dev/keyboard_check.py --markdown FILE         also write the tables as Markdown
    .venv/bin/python scripts/dev/keyboard_check.py --json FILE             also write every row as JSON
    .venv/bin/python scripts/dev/keyboard_check.py --base-url http://127.0.0.1:8000    use a site that is already running (use a COPY of its database)

Needs Playwright with Chromium and Pillow (requirements-dev.txt; set PLAYWRIGHT_BROWSERS_PATH to a folder that has the browser). Exit code: 1 when any check
fails, 0 when none does (notes and known gaps do not fail), 2 when it could not run. What a script cannot judge (how a screen reader sounds, whether alt text is
right, real Safari and iPhone) needs a person.
"""
import argparse
import json
import sys
import urllib.request
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
try:
    from playwright.sync_api import sync_playwright
except ImportError:
    raise SystemExit("Playwright is not installed. Run: .venv/bin/python -m pip install -r requirements-dev.txt")

from a11y_lib.pages import pages_spec, run_page  # noqa: E402
from a11y_lib.report import FAIL  # noqa: E402
from a11y_lib.server import own_server  # noqa: E402
from a11y_lib.session import SHORT_ENV, run_session_checks  # noqa: E402
from a11y_lib.sitewide import run_site, summarise  # noqa: E402


def page_exists(base, path):
    """True when a visitor can open the page (the media page exists only where the editor slots were filled)."""
    try:
        with urllib.request.urlopen(base + path, timeout=15):
            return True
    except Exception:  # noqa: BLE001 - a 404 or a refused connection: not there
        return False


def run_all(base, args):
    """Returns (the reports of the five pages, the reports of the whole-site pass or an empty list)."""
    reports, site_reports = [], []
    widths = [int(w) for w in args.widths.split(",") if w.strip()]
    with sync_playwright() as pw:
        browser = pw.chromium.launch()
        print(f"Chromium {browser.version}", flush=True)
        for title, who, path, flags in pages_spec():
            if args.page and args.page.lower() not in title.lower():
                continue
            if flags.get("optional") and not page_exists(base, path):
                print(f"  {title}: skipped (the page is not in this database; fill the video, gallery and banner slots and add a page with a gallery to include it)", flush=True)
                continue
            for width in widths:
                print(f"  {title} at {width} px ...", flush=True)
                report = run_page(browser, base, title, who, path, flags, width)
                reports.append(report)
                counts = report.counts()
                print(f"    {counts['pass']} pass, {counts['FAIL']} fail, {counts['note']} notes, {counts['known']} known gaps", flush=True)
        if args.session:
            print("  session warning (a second copy of the site, one minute of silence) ...", flush=True)
            with own_server(SHORT_ENV) as short_base:
                session_report = run_session_checks(browser, short_base)
            reports.append(session_report)
            counts = session_report.counts()
            print(f"    {counts['pass']} pass, {counts['FAIL']} fail, {counts['note']} notes", flush=True)
        if args.site:
            print("  whole site ...", flush=True)
            site_reports = run_site(browser, base)
            print(summarise(site_reports), flush=True)
        browser.close()
    return reports, site_reports


def main():
    parser = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    parser.add_argument("--base-url", help="use a site that is already running instead of starting a copy")
    parser.add_argument("--widths", default="1440,390")
    parser.add_argument("--page", default="", help="only pages whose title contains this word")
    parser.add_argument("--session", action="store_true", help="also test the warning before a sign-out (waits for real time, about three minutes)")
    parser.add_argument("--site", action="store_true", help="also run the screen reader checks over every page of the crawl")
    parser.add_argument("--markdown", metavar="FILE")
    parser.add_argument("--json", metavar="FILE")
    args = parser.parse_args()
    try:
        if args.base_url:
            reports, site_reports = run_all(args.base_url.rstrip("/"), args)
        else:
            with own_server() as base:
                reports, site_reports = run_all(base, args)
    except SystemExit:
        raise
    except Exception as error:  # noqa: BLE001 - say what stopped the run
        print(f"Could not run: {error}")
        return 2
    text = "\n\n".join(report.markdown() for report in reports)
    print("\n" + text)
    if args.markdown:
        Path(args.markdown).write_text(text + "\n", encoding="utf-8")
    if args.json:
        rows = [{"page": r.title, "path": r.path, "who": r.who, "width": r.width, "rows": r.rows} for r in reports]
        rows += [{"page": r.title, "path": r.path, "who": r.who, "width": r.width, "rows": r.failures()} for r in site_reports if r.failures()]  # the site pass: failures only
        Path(args.json).write_text(json.dumps(rows, indent=2), encoding="utf-8")
    failing = [(r, row) for r in reports + site_reports for row in r.failures()]
    print(f"\nPages run: {len(reports)} (and {len(site_reports)} in the whole-site pass)   FAILURES: {len(failing)}")
    for report, row in failing:
        print(f"  [{report.title}, {report.who or 'visitor'}, {report.width} px] {row['check']}: {row['detail'][:160]}")
    return 1 if failing else 0


if __name__ == "__main__":
    sys.exit(main())
