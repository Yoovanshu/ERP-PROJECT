"""The results of a browser check as Markdown and as a few lines for the terminal."""
from collections import Counter

NAMES = {
    "rate_limits": "1. Rate limits and lockout", "two_step": "2. Two-step sign-in and recovery codes", "invites": "3. Welcome links (invites)",
    "google": "4. Sign in with Google (a pretend Google)", "passkeys": "5. Passkeys (a virtual authenticator)", "onboarding": "6. Bulk onboarding and leavers",
    "privacy": "7. Privacy rights", "audit_backup": "8. Audit log and backup", "refusals": "9. Pages that belong to other people and portals",
}


def cell(text):
    """Text safe inside a Markdown table cell."""
    return str(text).replace("|", "\\|").replace("\n", " ")


def layout_section(result):
    summary = result["summary"]
    kinds = ("console", "script", "csp", "request", "status", "overflow", "clipped", "image")
    counts = summary["kinds"]
    pages = sum(len(paths) for paths in result["pages"].values())
    proof = f"Before the crawl the detectors were tried on a page made to have each fault: {result['self_test']}." if result.get("self_test") else ""
    lines = ["## Layout of every page", "",
             f"{pages} addresses (public pages, and the menu and sidebar pages of the demo people with the pages they link to), each opened in light and dark at "
             f"1440, 768 and 390 px wide: {result['visits']} visits in {result['seconds'] / 60:.0f} minutes. {summary['failing_visits']} visits had a problem. {proof}", "",
             "| What is checked | Problems found |", "|---|---|"]
    meaning = {"console": "an error in the browser console", "script": "an uncaught script error", "csp": "a content security policy violation",
               "request": "a request that failed or was answered with 400 or more", "status": "the page itself failed, sent the person to sign in, or showed the wrong theme",
               "overflow": "the page scrolls sideways", "clipped": "header, menu, sidebar, button, chip or table-head text hidden or not held by its box",
               "image": "an image that did not load"}
    for kind in kinds:
        lines.append(f"| {kind}: {meaning[kind]} | {counts.get(kind, 0)} |")
    lines += ["", "| Kind of page | Addresses | Visits | Visits with a problem |", "|---|---|---|---|"]
    for label, row in sorted(summary["types"].items()):
        lines.append(f"| {label} | {row['pages']} | {row['visits']} | {row['failing visits']} |")
    per_person = Counter({(who or "public"): len(paths) for who, paths in result["pages"].items()})
    lines += ["", "Addresses for each visitor: " + ", ".join(f"{who} {count}" for who, count in per_person.items()) + ".", ""]
    groups = summary["groups"]
    if groups:
        lines += ["### Failures", "", "| Kind | Page | Width and theme | Person | What |", "|---|---|---|---|---|"]
        for (kind, pattern, detail), group in sorted(groups.items(), key=lambda item: (item[0][0], item[0][1])):
            variants = ", ".join(f"{width} {theme}" for theme, width in sorted(group["variants"], key=lambda v: (-v[1], v[0])))
            lines.append(f"| {kind} | `{pattern}` | {variants} | {', '.join(sorted(group['people']))} | {cell(detail)[:300]} |")
        lines.append("")
    else:
        lines += ["No failures.", ""]
    return lines


def features_section(ctx):
    lines = ["## Feature checks", "", "| Check | Steps | Passed | Failed | Seconds |", "|---|---|---|---|---|"]
    for name in ctx.ran:
        steps = [step for step in ctx.steps if step.check == name]
        bad = [step for step in steps if not step.ok]
        lines.append(f"| {NAMES.get(name, name)} | {len(steps)} | {len(steps) - len(bad)} | {len(bad)} | {ctx.timings.get(name, 0):.0f} |")
    for name in ctx.ran:
        lines += ["", f"### {NAMES.get(name, name)}", "", "| Check | What was done in the browser | Result | Evidence |", "|---|---|---|---|"]
        for number, step in enumerate([s for s in ctx.steps if s.check == name], start=1):
            lines.append(f"| {name.replace('_', ' ')} {number} | {cell(step.did)} | {'Passed' if step.ok else 'FAILED'} | {cell(step.evidence)} |")
    return lines + [""]


def render(layout_result, ctx, args, seconds):
    """The whole results page: what was run and with what, then the layout section, then one table for each feature check."""
    lines = [f"Run by `scripts/dev/browser_check.py` in {seconds / 60:.0f} minutes" + (f" with Chromium {ctx.browser_version}" if ctx and ctx.browser_version else "") + ".", ""]
    if layout_result:
        lines += layout_section(layout_result)
    if ctx and ctx.ran:
        lines += features_section(ctx)
    return "\n".join(lines)


def console_summary(layout_result, ctx):
    """A short closing block for the terminal."""
    out = ["", "Results"]
    if layout_result:
        summary = layout_result["summary"]
        out.append(f"  layout: {layout_result['visits']} visits, {summary['failing_visits']} with a problem; " + (", ".join(f"{k} {v}" for k, v in summary["kinds"].items()) or "no problems"))
        for (kind, pattern, detail), group in list(summary["groups"].items())[:25]:
            out.append(f"      {kind} {pattern} ({len(group['variants'])} variants): {detail[:160]}")
    if ctx:
        for name in ctx.ran:
            steps = [step for step in ctx.steps if step.check == name]
            bad = [step for step in steps if not step.ok]
            out.append(f"  {name}: {len(steps) - len(bad)} of {len(steps)} steps passed")
            for step in bad:
                out.append(f"      FAILED: {step.did} -> {step.evidence[:200]}")
    problems = (len(layout_result["findings"]) if layout_result else 0) + (len(ctx.failed()) if ctx else 0)
    out.append(f"PROBLEMS: {problems}")
    return "\n".join(out)
