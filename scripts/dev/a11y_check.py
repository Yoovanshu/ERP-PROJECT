"""Run the axe-core accessibility checker over a handful of pages, in light and dark, on a wide screen and a phone.

Needs a running site with the demo data, Playwright with a browser (requirements-dev.txt), and the file axe.min.js from the
`axe-core` package. axe-core is NOT part of this project: fetch it once into any scratch folder and point the script at it.

    npm install axe-core                                        (in a scratch folder, not in the project)
    .venv/bin/python manage.py runserver 127.0.0.1:8020 --noreload      (one terminal; use a COPY of the database: it signs in)
    .venv/bin/python scripts/dev/a11y_check.py --axe /path/to/node_modules/axe-core/axe.min.js --base-url http://127.0.0.1:8020

The path to axe.min.js can also come from the environment variable AXE_CORE_JS. Other options:
    --details             list every failing element (the first selector of each rule is always shown)
    --json FILE           write every result as JSON
    --also EMAIL=PATH     one more page for one demo person (EMAIL empty for a public page), repeatable
    --crawl               also test every address in the public menu and footer and in the sidebar of each demo person (about 260 pages: allow 25 minutes)
    --detail              with --crawl: also one or two pages of every kind those pages link to beneath themselves (a student's record, one request,
                          one notice, the request forms): about 100 more pages
    --best-practice       also run axe's "best practice" rules (they are advice, not WCAG failures)
    --tags a,b            more axe tags to run, for example wcag22aa (advice only: WCAG 2.2 is not the target) or wcag2aaa
    --widths 1440,390     screen widths to test
    --people a@x,b@x      who the crawl signs in as (default: every demo person in core/demo.py)
    --report FILE         print the summary of a file written by --json (no browser, no site needed)

What it does. For each page it opens the page in Chromium at each width and in each theme (the site's own switch, kept in the browser's
localStorage as "fcb-theme"), with "reduce motion" on so that no animation is half way, waits for the page to settle and runs axe with the rules
of WCAG 2.0 and 2.1 levels A and AA. It prints the number of violations (rules) and elements per page and impact, and the rule ids.
Public pages are opened signed out; portal pages as the demo student, faculty, office person and so on (password from core/demo.py).
The summary splits what axe found into WCAG failures (rules tagged wcag2a, wcag2aa, wcag21a, wcag21aa: what the site is held to) and best-practice
advice (rules that carry only the best-practice tag), because only the first group is a failure of the standard.

What it cannot do. An automatic tool finds only part of the problems (the usual figure is about a third of WCAG's tests). It cannot judge
whether alt text is meaningful, whether the reading order makes sense, whether a keyboard can reach everything, how a screen reader sounds,
or whether the page works at 200 per cent zoom. Those need a person.

It exits with 1 when any violation was found, 0 when none, 2 when it could not run.
"""
import argparse
import json
import os
import sys
from collections import Counter
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))
from core.demo import DEMO_PASSWORD, PERSONAS  # noqa: E402  (plain data, needs no Django set-up)

try:
    from playwright.sync_api import sync_playwright
except ImportError:
    raise SystemExit("Playwright is not installed. Run: .venv/bin/python -m pip install -r requirements-dev.txt")

# (label, who, path). `who` is a demo email, or "" for a page anyone can open.
DEFAULT_PAGES = [
    ("Home", "", "/"),
    ("Notices", "", "/notices/"),
    ("People (faculty list)", "", "/people/"),
    ("Sign-in", "", "/accounts/login/"),
    ("Student portal home", "student@fcb.example", "/portal/"),
    ("Office portal home", "office@fcb.example", "/portal/"),
]
CRAWL_PEOPLE = [persona["email"] for persona in PERSONAS]  # every demo person: students, faculty, office staff, platform admin, Dean
CRAWL_SKIP = ("logout", "export", "download", "/files/", "/media/", ".pdf", ".csv", ".xlsx", "/cms", "/django-admin", "demo-login")
IMPACTS = ("critical", "serious", "moderate", "minor")
WCAG_TAGS = ["wcag2a", "wcag2aa", "wcag21a", "wcag21aa"]


def find_axe(argument):
    """The path of axe.min.js: the option, then the environment variable AXE_CORE_JS."""
    for candidate in (argument, os.environ.get("AXE_CORE_JS")):
        if candidate and Path(candidate).is_file():
            return Path(candidate)
    return None


NOTICE_PATH = "/portal/privacy/notice/"  # a signed-in person who has not read the current privacy notice is sent here once
# Demo people who have not acknowledged the notice yet are used first, one for each theme and width, so the page itself is checked too.
NOTICE_PEOPLE = ["mcom@fcb.example", "phd@fcb.example", "office2@fcb.example", "coordinator@fcb.example"]


def sign_in(page, base, email):
    """Sign in through the form. When the privacy notice page comes first (a demo person's first sign-in), say "I have read this"."""
    page.goto(base + "/accounts/login/")
    page.fill("input[name=username]", email)
    page.fill("input[name=password]", DEMO_PASSWORD)
    page.click("main button[type=submit], form button[type=submit]")
    page.wait_for_url(lambda url: "/accounts/login" not in url, timeout=8000)
    if NOTICE_PATH in page.url:
        page.click("main form button[type=submit]")
        page.wait_for_url(lambda url: NOTICE_PATH not in url, timeout=8000)


def audit_notice_pages(browser, base, axe_source, tags, widths):
    """Run axe over the privacy notice page that follows a first sign-in (it cannot be opened again once read), in each theme and width."""
    rows = []
    people = iter(NOTICE_PEOPLE)
    for theme in ("light", "dark"):
        for width in widths:
            who = next(people, None)
            if who is None:
                return rows
            context = browser.new_context(reduced_motion="reduce", bypass_csp=True, viewport={"width": width, "height": 900 if width > 600 else 844})
            context.add_init_script(f"try {{ localStorage.setItem('fcb-theme', '{theme}'); }} catch (e) {{}}")
            page = context.new_page()
            try:
                page.goto(base + "/accounts/login/")
                page.fill("input[name=username]", who)
                page.fill("input[name=password]", DEMO_PASSWORD)
                page.click("main button[type=submit], form button[type=submit]")
                page.wait_for_url(lambda url: "/accounts/login" not in url, timeout=8000)
                if NOTICE_PATH in page.url:
                    page.wait_for_load_state("networkidle", timeout=8000)
                    page.wait_for_timeout(600)
                    row = summarise(run_axe(page, axe_source, tags))
                    row.update({"page": "Privacy notice (first sign-in)", "path": NOTICE_PATH, "who": who, "theme": theme, "width": width})
                    rows.append(row)
            except Exception as error:
                print(f"Could not check the notice page as {who}: {str(error)[:100]}")
            context.close()
    return rows


def usable(href):
    return bool(href) and href.startswith("/") and not href.startswith("//") and not any(word in href for word in CRAWL_SKIP)


def details_of(page, base, parents, known, per_page=2):
    """One or two pages that each listed page links to from beneath its own address (a student's record under the student list, one notice under
    the notices list, the request form under the Service Desk): the kinds of page a menu never links to."""
    found = []
    for parent in parents:
        root = parent.split("?")[0]
        if root == "/":
            continue
        try:
            page.goto(base + parent, wait_until="load", timeout=20000)
            links = page.eval_on_selector_all("main a[href]", "els => els.map(a => a.getAttribute('href'))")
        except Exception:
            continue
        taken = 0
        for href in dict.fromkeys(links):
            clean = (href or "").split("#")[0].split("?")[0]
            if taken < per_page and usable(clean) and clean.startswith(root) and len(clean) > len(root) and clean not in known and clean not in found:
                found.append(clean)
                taken += 1
    return found


def discover(browser, base, people, detail=False):
    """The pages to crawl: what a visitor and each demo person can reach from the menu, footer and sidebar (never logging out or downloading).
    With `detail`, also a sample of every kind of page those pages link to beneath themselves (see details_of)."""
    found = []
    for who in [""] + list(people):
        context = browser.new_context(viewport={"width": 1440, "height": 900})
        page = context.new_page()
        try:
            if who:
                sign_in(page, base, who)
                page.goto(base + "/portal/")
                selector = "aside.sidebar a[href]"
            else:
                page.goto(base + "/")
                selector = "header.site-nav nav a[href], footer a[href]"
            listed = [href for href in dict.fromkeys(page.eval_on_selector_all(selector, "els => els.map(a => a.getAttribute('href'))")) if usable(href)]
            found += [(href, who, href) for href in listed]
            if detail:
                found += [(href, who, href) for href in details_of(page, base, listed, set(listed))]
        except Exception as error:
            print(f"Could not list the pages of {who or 'a visitor'}: {str(error)[:100]}")
        context.close()
    return found


def rule_tags(best_practice, extra=()):
    """The axe tags to run: WCAG 2.0 and 2.1 A and AA, then best practice and any extra tags."""
    return WCAG_TAGS + (["best-practice"] if best_practice else []) + [tag for tag in extra if tag not in WCAG_TAGS]


def run_axe(page, axe_source, tags):
    page.add_script_tag(content=axe_source)
    return page.evaluate("async (tags) => await axe.run(document, {runOnly: {type: 'tag', values: tags}, resultTypes: ['violations']})", tags)


def summarise(raw):
    """Turn axe's answer into the numbers and rule lines we print and store."""
    rules = []
    for violation in raw["violations"]:
        rules.append({
            "id": violation["id"], "impact": violation.get("impact") or "minor", "help": violation["help"], "tags": violation.get("tags", []),
            "elements": len(violation["nodes"]), "help_url": violation["helpUrl"],
            "targets": [" ".join(str(part) for part in node["target"]) for node in violation["nodes"]],
            "messages": [((node.get("any") or node.get("all") or node.get("none") or [{}])[0]).get("message", "") for node in violation["nodes"]],
        })
    impact_counts = Counter({name: 0 for name in IMPACTS})
    for rule in rules:
        impact_counts[rule["impact"]] += rule["elements"]
    return {"rules": rules, "violations": len(rules), "elements": sum(r["elements"] for r in rules), "impact": dict(impact_counts)}


def is_wcag(rule, wcag_tags=WCAG_TAGS):
    """True when a rule is part of the standard the site is held to (otherwise it is best-practice advice or an extra tag only)."""
    return any(tag in wcag_tags for tag in rule.get("tags", []))


def print_summary(results, axe_version, browser_version, tags, details=False):
    """Print the table per page, the totals by impact, the split between WCAG failures and best-practice advice, and the rules."""
    order = {}
    for r in results:
        order.setdefault(r["page"], len(order))
    results = sorted(results, key=lambda r: (order[r["page"]], r["who"], r["width"] * -1, r["theme"]))
    print(f"\naxe-core {axe_version}   browser: Chromium {browser_version}   rules: {', '.join(tags)}\n")
    print(f"{'Page':26} {'Width':>5} {'Theme':6} {'Rules':>5} {'Elements':>8}   critical serious moderate minor")
    total = Counter()
    rule_totals = Counter()
    split = {"WCAG": Counter(), "best practice only": Counter()}
    for r in results:
        i = r["impact"]
        print(f"{r['page'][:26]:26} {r['width']:>5} {r['theme']:6} {r['violations']:>5} {r['elements']:>8}   {i['critical']:>8} {i['serious']:>7} {i['moderate']:>8} {i['minor']:>5}")
        for name in IMPACTS:
            total[name] += i[name]
        for rule in r["rules"]:
            kind = "WCAG" if is_wcag(rule) else "best practice only"
            rule_totals[(rule["id"], rule["impact"], kind)] += rule["elements"]
            split[kind][rule["impact"]] += rule["elements"]
    print(f"{'All runs':26} {'':>5} {'':6} {sum(r['violations'] for r in results):>5} {sum(r['elements'] for r in results):>8}   "
          f"{total['critical']:>8} {total['serious']:>7} {total['moderate']:>8} {total['minor']:>5}")
    print("\nBy kind (elements over all runs):")
    for kind, counts in split.items():
        print(f"  {kind:18} {sum(counts.values()):>5}   critical {counts['critical']}, serious {counts['serious']}, moderate {counts['moderate']}, minor {counts['minor']}")
    pages_tested = {(r["who"], r["path"]) for r in results}
    pages_failing = {(r["who"], r["path"]) for r in results if r["violations"]}
    print(f"  pages with at least one violation: {len(pages_failing)} of {len(pages_tested)}")
    if rule_totals:
        print("\nRules that failed (elements over all runs):")
        for (rule_id, impact, kind), count in sorted(rule_totals.items(), key=lambda item: (IMPACTS.index(item[0][1]), -item[1])):
            print(f"  {impact:9} {rule_id}: {count}   ({kind})")
        print("\nWhere:")
        for r in results:
            for rule in r["rules"]:
                shown = rule["targets"] if details else rule["targets"][:1]
                extra = "" if details or len(rule["targets"]) <= 1 else f"  (+{len(rule['targets']) - 1} more)"
                print(f"  [{r['page']}, {r['who']}, {r['width']}, {r['theme']}] {rule['id']} x{rule['elements']}: {shown[0]}{extra}")
                if details:
                    for target, message in list(zip(rule["targets"], rule["messages"]))[1:]:
                        print(f"      {target}")
                        print(f"          {message}")
    print(f"\nRuns: {len(results)}   VIOLATIONS: {sum(r['violations'] for r in results)}")


def main():
    parser = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    parser.add_argument("--base-url", default="http://127.0.0.1:8020")
    parser.add_argument("--axe", help="path to axe.min.js (or set AXE_CORE_JS)")
    parser.add_argument("--widths", default="1440,390")
    parser.add_argument("--details", action="store_true")
    parser.add_argument("--json", metavar="FILE")
    parser.add_argument("--best-practice", action="store_true")
    parser.add_argument("--tags", default="", help="more axe tags, comma separated")
    parser.add_argument("--people", default="", help="who the crawl signs in as, comma separated (default: every demo person)")
    parser.add_argument("--report", metavar="FILE", help="print the summary of a file written by --json and stop")
    parser.add_argument("--also", action="append", default=[], metavar="EMAIL=PATH")
    parser.add_argument("--crawl", action="store_true")
    parser.add_argument("--detail", action="store_true", help="with --crawl: also one or two pages of every kind the pages link to beneath themselves")
    args = parser.parse_args()
    if args.report:
        saved = json.loads(Path(args.report).read_text(encoding="utf-8"))
        print_summary(saved["results"], saved.get("axe", "?"), saved.get("browser", "?"), saved.get("tags", []), args.details)
        return 1 if any(r["violations"] for r in saved["results"]) else 0
    axe_path = find_axe(args.axe)
    if axe_path is None:
        print("axe.min.js not found. Fetch it with `npm install axe-core` in a scratch folder and pass --axe <folder>/node_modules/axe-core/axe.min.js.")
        return 2
    axe_source = axe_path.read_text(encoding="utf-8")
    base = args.base_url.rstrip("/")
    tags = rule_tags(args.best_practice, [t.strip() for t in args.tags.split(",") if t.strip()])
    crawl_people = [e.strip() for e in args.people.split(",") if e.strip()] or CRAWL_PEOPLE
    pages = list(DEFAULT_PAGES) + [(path, who, path) for who, _, path in (item.partition("=") for item in args.also)]
    widths = [int(w) for w in args.widths.split(",") if w.strip()]
    results = []
    axe_version = "?"
    with sync_playwright() as pw:
        browser = pw.chromium.launch()
        version = browser.version
        if args.crawl:
            results += audit_notice_pages(browser, base, axe_source, tags, widths)  # first, before these people have read the notice
            known = {(who, path) for _, who, path in pages}
            pages += [page for page in discover(browser, base, crawl_people, args.detail) if (page[1], page[2]) not in known]
        print(f"{len(pages)} pages to test, as {len({who for _, who, _ in pages})} kinds of visitor", flush=True)
        for who in dict.fromkeys(who for _, who, _ in pages):  # one sign-in per person and theme
            for theme in ("light", "dark"):
                # bypass_csp: the site's content security policy refuses an injected script; this only lets axe in, the page itself is unchanged
                context = browser.new_context(reduced_motion="reduce", bypass_csp=True)
                context.add_init_script(f"try {{ localStorage.setItem('fcb-theme', '{theme}'); }} catch (e) {{}}")
                page = context.new_page()
                if who:
                    try:
                        sign_in(page, base, who)
                    except Exception as error:
                        print(f"Could not sign in as {who}: {str(error)[:100]}")
                        context.close()
                        continue
                for label, owner, path in pages:
                    if owner != who:
                        continue
                    for width in widths:
                        page.set_viewport_size({"width": width, "height": 900 if width > 600 else 844})
                        try:
                            page.goto(base + path, wait_until="load", timeout=20000)
                            page.wait_for_load_state("networkidle", timeout=8000)
                        except Exception as error:
                            print(f"Could not open {path} as {who or 'a visitor'}: {str(error)[:100]}")
                            continue
                        page.wait_for_timeout(600)
                        actual = page.evaluate("document.documentElement.getAttribute('data-theme')")
                        if actual != theme:
                            print(f"Note: {label} showed the {actual} theme when {theme} was asked for.")
                        row = summarise(run_axe(page, axe_source, tags))
                        axe_version = page.evaluate("axe.version")
                        row.update({"page": label, "path": path, "who": who or "visitor", "theme": theme, "width": width})
                        results.append(row)
                print(f"  done: {who or 'visitor'}, {theme} ({len(results)} runs so far)", flush=True)
                context.close()
        browser.close()

    print_summary(results, axe_version, version, tags, args.details)
    if args.json:
        Path(args.json).write_text(json.dumps({"browser": version, "axe": axe_version, "tags": tags, "results": results}, indent=2), encoding="utf-8")
    return 1 if any(r["violations"] for r in results) else 0


if __name__ == "__main__":
    sys.exit(main())
