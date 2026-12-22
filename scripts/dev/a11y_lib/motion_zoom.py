"""Reduced motion, 200 per cent zoom and the WCAG 1.4.12 text spacing, each in its own browser context."""
from .report import FAIL, NOTE, PASS

LONG_MS = 200  # a CSS animation or transition longer than this must not run when the person asked for reduced motion


def long_running(snapshot):
    return [f"{a['kind']} {a['name']} on {a['target']} ({a['duration']} ms, {a['iterations']})" for a in snapshot["running"]
            if a["playState"] == "running" and (a["duration"] > LONG_MS or a["iterations"] == "infinite")]


def endless(snapshot):
    """What runs by itself and does not stop soon: infinite, or longer than five seconds (the line WCAG 2.2.2 draws)."""
    return [f"{a['name']} on {a['target']}" for a in snapshot["running"] if a["playState"] == "running" and (a["iterations"] == "infinite" or a["duration"] > 5000)]


def check_pause(page, report, group="Reduced motion"):
    """On a page loaded WITHOUT the reduced motion preference: whatever moves by itself and does not stop must be pausable with a button that works from the keyboard."""
    movers = endless(page.evaluate("() => window.__a11y.motion()"))
    if not movers:
        return
    button = page.evaluate_handle("(() => { const b = document.querySelector('[data-motion-toggle]'); return b && window.__a11y.isVisible(b) ? b : null; })()").as_element()
    paused = False
    if button is not None:
        button.focus()
        page.keyboard.press("Enter")
        page.wait_for_timeout(500)
        paused = not endless(page.evaluate("() => window.__a11y.motion()"))
        page.keyboard.press("Enter")  # put it back
    report.ok(group, "Moving content that starts by itself can be paused with a button, and the button works with the keyboard (WCAG 2.2.2)", button is not None and paused,
              f"{len(movers)} things move by themselves; the footer button stops them",
              f"{len(movers)} things move by themselves ({'; '.join(movers[:3])}) and " + ("the button does not stop them" if button is not None else "there is no pause button"))


def check_motion(make_page, report, scene_page):
    """`make_page(reduce)` opens the page in a fresh context. Under "reduce": nothing long runs, nothing slides or scrolls by itself, smooth scrolling is off."""
    group = "Reduced motion"
    page, close = make_page(True)
    try:
        page.wait_for_timeout(1500)
        snap = page.evaluate("() => window.__a11y.motion()")
        report.ok(group, "No animation or transition longer than 0.2 s is running (WCAG 2.2.2, 2.3.3)", not long_running(snap), "none running", "; ".join(long_running(snap)[:5]))
        named = [f"{n['name']} on {n['target']} ({n['duration']})" for n in snap["named"]]
        report.ok(group, "No element is set to animate for longer than 0.2 s", not named, "", "; ".join(named[:5]))
        report.ok(group, "Smooth scrolling is off", snap["scrollBehavior"] in ("auto", ""), snap["scrollBehavior"] or "auto", snap["scrollBehavior"])
        if "no-motion" in snap["htmlClass"] or scene_page:
            report.ok(group, "The page switches its own motion off (class no-motion on the page)", "no-motion" in snap["htmlClass"], "no-motion", "class is: " + snap["htmlClass"])
        before = page.evaluate("() => window.__a11y.positions()")
        page.wait_for_timeout(1600)
        idle = page.evaluate("() => window.__a11y.positions()")
        moved = [k.split(":", 1)[1] for k in before if k in idle and before[k] != idle[k]]
        report.ok(group, "Marquees and strips stand still when nobody touches the page", not moved, f"{len(before)} moving candidates read twice", "moved by themselves: " + "; ".join(moved[:5]))
        if scene_page:
            page.evaluate("() => window.scrollTo(0, 0)")
            start = page.evaluate("() => window.__a11y.positions()")
            for _ in range(5):
                page.mouse.wheel(0, 700)
                page.wait_for_timeout(250)
            scrolled = page.evaluate("() => window.__a11y.positions()")
            changed = [k.split(":", 1)[1] for k in start if k in scrolled and (start[k][0] != scrolled[k][0] or start[k][3] != scrolled[k][3])]
            report.ok(group, "The home page scroll story does not move or fade when scrolled", not changed, "no transform or opacity changed", "changed while scrolling: " + "; ".join(changed[:5]))
            after = page.evaluate("() => window.__a11y.motion()")
            report.ok(group, "Nothing long starts running while scrolling", not long_running(after), "", "; ".join(long_running(after)[:4]))
    finally:
        close()
    page, close = make_page(False)
    try:
        page.wait_for_timeout(1500)
        free = page.evaluate("() => window.__a11y.motion()")
        count = len(long_running(free)) + len(free["named"])
        report.add(group, "For comparison: the same page without the preference", NOTE if count else PASS, f"{count} long animations (so the check can see motion)" if count else "no long animation here either")
        check_pause(page, report, group)
    finally:
        close()


def check_zoom(make_page, report, size_text, group="Zoom and text spacing"):
    """`make_page(width, scale)` opens the page in a fresh context of that size. 200 per cent zoom is 640 px wide at scale 2, 400 per cent is 320 px."""
    for width, scale, label in ((640, 2, "200 per cent zoom (640 px wide)"), (320, 2, "400 per cent zoom (320 px wide)")):
        page, close = make_page(width, scale)
        try:
            page.wait_for_timeout(900)
            over = page.evaluate("() => window.__a11y.overflowReport()")
            sideways = over["scrollWidth"] > over["clientWidth"] + 1
            report.ok(group, f"{label}: the page does not scroll sideways (WCAG 1.4.4, 1.4.10)", not sideways and not over["offenders"], f"width {over['scrollWidth']} of {over['clientWidth']}",
                      f"page is {over['scrollWidth']} px wide in {over['clientWidth']} px; " + "; ".join(over["offenders"][:4]))
            cut = page.evaluate("() => window.__a11y.clipped()")
            report.ok(group, f"{label}: no text is cut off", not cut, "", "; ".join(cut[:4]))
            if width == 640:
                menu_visible = page.evaluate("() => [...document.querySelectorAll('.topbar__menu, .site-menu-btn, .site-links a, .auth__card form')].some((el) => window.__a11y.isVisible(el))")
                report.ok(group, f"{label}: the way into the site (menu button, links or form) is still there", menu_visible, "", "no menu button, link or form is visible")
        finally:
            close()
    page, close = make_page(size_text, 1)
    try:
        page.wait_for_timeout(900)
        base_cut = set(page.evaluate("() => window.__a11y.clipped()"))
        base_over = page.evaluate("() => window.__a11y.overflowReport()")
        page.evaluate("() => window.__a11y.textSpacing(true)")
        page.wait_for_timeout(500)
        new_cut = [c for c in page.evaluate("() => window.__a11y.clipped()") if c not in base_cut]
        over = page.evaluate("() => window.__a11y.overflowReport()")
        report.ok(group, "Text spacing of WCAG 1.4.12 (line 1.5, letters 0.12, words 0.16, paragraphs 2): no text is clipped or spills out", not new_cut, "", "; ".join(new_cut[:5]))
        grew = over["scrollWidth"] > over["clientWidth"] + 1 and base_over["scrollWidth"] <= base_over["clientWidth"] + 1
        report.ok(group, "Text spacing does not make the page scroll sideways (advice: nothing is lost, it can be scrolled to)", not grew, "",
                  f"page became {over['scrollWidth']} px wide in {over['clientWidth']} px: " + "; ".join(over["offenders"][:3]), on_fail=NOTE)
    finally:
        close()
