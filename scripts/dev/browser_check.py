"""Prove the site works as a real person uses it: drive it in a real browser (Chromium, through Playwright) and report what happened.

Needs the dev tools (`.venv/bin/python -m pip install -r requirements-dev.txt`) and Chromium (`playwright install chromium`, or set PLAYWRIGHT_BROWSERS_PATH
to a folder that has it), and a database with the demo data (`manage.py migrate` then `manage.py seed_demo`). Nothing else has to run: the script
makes a COPY of the database in a temporary folder, starts its own development server on a free port against that copy, and stops it at the end.
The real database, uploads and keys are never opened for writing.

    .venv/bin/python scripts/dev/browser_check.py                     everything: the layout of every page, then the nine feature checks
    .venv/bin/python scripts/dev/browser_check.py --only rate_limits  one check (repeat --only, or name several with commas)
    .venv/bin/python scripts/dev/browser_check.py --list              the names
    .venv/bin/python scripts/dev/browser_check.py --keep --screenshots shots --report results.md

Two parts.
  layout    Every address the other crawlers reach (the public menu and footer and every demo person's sidebar, and the pages those link to), in light and
            dark at 1440, 768 and 390 px wide: console errors, content security policy violations, failed requests, sideways scrolling (with the box that
            sticks out), text a box hides or does not hold, images that did not load. `--depth 0` opens only the menu and sidebar addresses.
  features  Eight checks that use the features the way a person does: sign-in limits and lockout, two-step and recovery codes, welcome links, Google sign-in
            (against a pretend Google), passkeys (with Chromium's virtual authenticator), bulk onboarding and leavers, privacy rights, and the audit log and
            backup; and one that types the address of pages that belong to other people and portals, as every demo person.

Options:
    --only NAME        run only these checks (layout, rate_limits, two_step, invites, google, passkeys, onboarding, privacy, audit_backup, refusals)
    --keep             keep the temporary folder (the copy of the database, the server log, the mail the site "sent") and print where it is
    --screenshots DIR  a picture of every failing page of the layout crawl, and of every open page when a check stops with an error
    --report FILE      write the results table (Markdown) to FILE
    --source-db FILE   the database to copy (default: db.sqlite3 in the project folder)
    --depth N          layout: 0 opens the menu and sidebar addresses only, 1 (the default) also the pages they link to, one of each kind
    --per-pattern N    layout, with --depth 1: how many pages of one kind (say, student records) to open for each person (default 1)
    --max-pages N      layout: most addresses to open for one person, the menu and sidebar addresses first (default 80)
    --workers N        layout: browsers working at once (default 1: the computer may be busy with other work)
    --headed           show the browser (to watch a check)
    --self-test        only prove the layout detectors: open a page made to have a 700 px box, a menu entry and a button label that do not fit and a broken image,
                       and check that each is reported (about three seconds; needs no site and no database). The layout part also does this first.
Exit code: 0 when every step passed, 1 when any failed, 2 when it could not run.
"""
import argparse
import sys
import time
from pathlib import Path

HERE = Path(__file__).resolve().parent
ROOT = HERE.parents[1]
for folder in (str(HERE), str(ROOT)):
    if folder not in sys.path:
        sys.path.insert(0, folder)

from browser_lib import site as site_module  # noqa: E402
from browser_lib.site import BROWSER_ARGS  # noqa: E402
from core.demo import PERSONAS  # noqa: E402  (plain data, needs no Django set-up)

try:
    from playwright.sync_api import sync_playwright
except ImportError:
    sync_playwright = None  # --help, --list and a wrong name are answered without it; main() stops before anything that opens a browser

FEATURES = ["rate_limits", "two_step", "invites", "google", "passkeys", "onboarding", "privacy", "audit_backup", "refusals"]
NAMES = ["layout"] + FEATURES


CHECKS = {  # name: (module in scripts/dev/browser_lib, function, one line); a module is loaded only when its check runs
    "rate_limits": ("checks_signin", "rate_limits", "Wrong passwords until the lockout, the security log, unlock_account"),
    "two_step": ("checks_signin", "two_step", "Two-step on from My account, a code works once, recovery codes, office staff sent to set it up"),
    "invites": ("checks_welcome", "invites", "Invite a student, open the welcome link, the link twice, an expired link"),
    "google": ("checks_welcome", "google", "Sign in with Google against a pretend Google: allowed, other domain, no account"),
    "passkeys": ("checks_passkeys", "passkeys", "Passkeys with a virtual authenticator, and the pages without WebAuthn"),
    "onboarding": ("checks_onboarding", "onboarding", "Bulk onboarding from a CSV, the queue sent by the worker, leavers"),
    "privacy": ("checks_privacy", "privacy", "My data, download, correction, erasure, the officer anonymises"),
    "audit_backup": ("checks_audit", "audit_backup", "verify_audit_log, the audit page, a backup that holds no secret"),
    "refusals": ("checks_refusals", "refusals", "Pages of other people and portals, as every demo person, and each sidebar"),
}


def load_check(name):
    """The function of the check `name` (its module is imported now, so `--help` and `--list` need no browser)."""
    import importlib

    module, function, _ = CHECKS[name]
    return getattr(importlib.import_module(f"browser_lib.{module}"), function)


def parse(argv=None):
    parser = argparse.ArgumentParser(description=__doc__.split("\n")[0], formatter_class=argparse.RawDescriptionHelpFormatter, epilog=__doc__.split("\n", 1)[1])
    parser.add_argument("--only", action="append", default=[], metavar="NAME", help="run only these checks (see --list)")
    parser.add_argument("--list", action="store_true", help="print the names of the checks and stop")
    parser.add_argument("--keep", action="store_true", help="keep the temporary folder and print where it is")
    parser.add_argument("--screenshots", metavar="DIR", help="pictures of failing pages")
    parser.add_argument("--report", metavar="FILE", help="write the results table (Markdown) to FILE")
    parser.add_argument("--source-db", metavar="FILE", default=str(ROOT / "db.sqlite3"))
    parser.add_argument("--depth", type=int, default=1, choices=(0, 1))
    parser.add_argument("--per-pattern", type=int, default=1, help="layout, with --depth 1: how many pages of one kind (for example student records) to open for each person")
    parser.add_argument("--max-pages", type=int, default=80, help="layout: most addresses to open for one person (the menu and sidebar addresses come first)")
    parser.add_argument("--workers", type=int, default=1)
    parser.add_argument("--headed", action="store_true")
    parser.add_argument("--self-test", action="store_true", help="only prove that the layout detectors see a page made to have each fault")
    args = parser.parse_args(argv)
    args.only = [name.strip() for item in args.only for name in item.split(",") if name.strip()]
    unknown = [name for name in args.only if name not in NAMES]
    if unknown:
        parser.error(f"unknown check {', '.join(unknown)}; choose from {', '.join(NAMES)}")
    return args


def run_layout(work, args, say):
    from browser_lib import layout

    site = site_module.Site(work)
    say("== layout: starting the site on a copy of the database")
    site.start()
    try:
        emails = [persona["email"] for persona in PERSONAS]
        kinds = {persona["email"]: persona["kind"] for persona in PERSONAS}
        result = layout.run(site, emails, kinds, depth=args.depth, per_pattern=args.per_pattern, max_pages=args.max_pages, workers=args.workers, shots=args.screenshots, say=say)
    finally:
        site.stop()
    result["summary"] = layout.summarise(result)
    return result


def run_features(work, args, selected, say):
    from browser_lib.context import Ctx

    site = site_module.Site(work, require_two_step=True, async_tasks=True, google=True)
    say("== features: starting the site (two-step required for staff, mail sent by the worker, a pretend Google) on a copy of the database")
    site.start()
    site.django_setup()
    ctx = None
    try:
        with sync_playwright() as pw:
            browser = pw.chromium.launch(headless=not args.headed, args=BROWSER_ARGS)
            ctx = Ctx(site, browser, shots=args.screenshots, say=say)
            ctx.browser_version = browser.version
            for name in selected:
                ctx.begin(name)
                started = time.time()
                try:
                    load_check(name)(ctx)
                except Exception as error:  # noqa: BLE001 - one check failing must not stop the others
                    ctx.step(f"The check stopped with an error ({type(error).__name__})", False, str(error)[:1500])
                    ctx.snapshot_pages(f"{name}-error")
                finally:
                    ctx.close_contexts()
                ctx.timings[name] = time.time() - started
            browser.close()
    finally:
        site.stop()
    return site, ctx


def main(argv=None):
    args = parse(argv)
    if args.list:
        for name in NAMES:
            print(f"  {name:13} {'the layout of every page, light and dark, at 1440, 768 and 390 px wide' if name == 'layout' else CHECKS[name][2]}")
        return 0
    if sync_playwright is None:
        raise SystemExit("Playwright is not installed. Run: .venv/bin/python -m pip install -r requirements-dev.txt")
    say = lambda text="": print(text, flush=True)  # noqa: E731
    if args.self_test:
        from browser_lib import layout

        with sync_playwright() as pw:
            browser = pw.chromium.launch(args=BROWSER_ARGS)
            ok, how = layout.self_test(browser)
            browser.close()
        say(f"Detector self-test: {how}")
        say("PROBLEMS: 0" if ok else "PROBLEMS: 1")
        return 0 if ok else 1
    selected = args.only or NAMES
    try:
        work = site_module.make_work_folder(args.source_db)
    except site_module.SourceMissing as error:
        print(error)
        return 2
    say(f"Working folder (a copy of the database): {work}")
    layout_result, ctx, features_site, failed = None, None, None, False
    try:
        started = time.time()
        if "layout" in selected:
            layout_result = run_layout(work, args, say)
        chosen = [name for name in FEATURES if name in selected]
        if chosen:
            features_site, ctx = run_features(work, args, chosen, say)
        from browser_lib import report

        text = report.render(layout_result, ctx, args, time.time() - started)
        if args.report:
            Path(args.report).write_text(text, encoding="utf-8", newline="\n")
            say(f"Results written to {args.report}")
        problems = len(layout_result["findings"]) if layout_result else 0
        problems += len(ctx.failed()) if ctx else 0
        say(report.console_summary(layout_result, ctx))
        failed = bool(problems)
    except Exception as error:  # noqa: BLE001 - the script itself could not run
        print(f"The browser check could not run: {type(error).__name__}: {error}")
        failed = True  # keeps the temporary folder, which holds the server log
        return 2
    finally:
        if args.keep or failed:
            print(f"The temporary folder was kept: {work}")
        else:
            import shutil

            shutil.rmtree(work, ignore_errors=True)
    return 1 if failed else 0


if __name__ == "__main__":
    raise SystemExit(main())
