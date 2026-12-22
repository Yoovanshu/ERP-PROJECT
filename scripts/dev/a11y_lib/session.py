"""The warning before a sign-out, driven with a keyboard against a site whose limits are shortened (one minute of silence, warning 45 seconds before).

keyboard_check.py --session starts that site itself (settings through the environment, on a copy of the database), so the real limits are not touched.
It proves what the unit tests cannot: that the dialog opens at the time the server gave, takes focus, keeps Tab inside, closes with Escape and comes
back, that "Stay signed in" really extends the session on the server, and that doing nothing really ends it at the limit.
"""
import time

import a11y_check

from .pages import PROBES
from .report import FAIL, NOTE, PASS, Report
from .walk import describe

G = "Session warning"
SHORT_ENV = {"SESSION_IDLE_MINUTES": "1", "SESSION_IDLE_MINUTES_STAFF": "1", "SESSION_WARNING_SECONDS": "45"}


def fresh(browser, base, who):
    context = browser.new_context(viewport={"width": 1440, "height": 900}, reduced_motion="reduce")
    context.add_init_script(PROBES)
    page = context.new_page()
    a11y_check.sign_in(page, base, who)
    started = time.time()
    page.goto(base + "/portal/", wait_until="load")
    return context, page, started


def is_open(page):
    return page.evaluate("document.getElementById('session-warning') && document.getElementById('session-warning').open")


def wait_open(page, seconds):
    try:
        page.wait_for_function("() => document.getElementById('session-warning') && document.getElementById('session-warning').open", timeout=seconds * 1000)
        return True
    except Exception:  # noqa: BLE001
        return False


def run_session_checks(browser, base):
    """Two sign-ins: one presses "Stay signed in" (and is still signed in after the original limit), one does nothing (and is signed out)."""
    report = Report("Session warning dialog", "/portal/", "student@fcb.example, mcom@fcb.example", 1440)
    context, page, started = fresh(browser, base, "student@fcb.example")
    try:
        left = int(page.evaluate("document.getElementById('session-warning').dataset.left"))
        ends_by = page.evaluate("document.getElementById('session-warning').dataset.endsBy")
        report.ok(G, "The page is given the seconds left by the server (one minute of silence in this test)", 0 < left <= 60 and ends_by == "idle", f"{left} seconds, ends by {ends_by}", f"data-left={left}, data-ends-by={ends_by}")
        loaded = time.time() - started
        opened = wait_open(page, 40)
        after = round(time.time() - started, 1)
        expected = round(loaded + left - 45, 1)
        report.ok(G, "The dialog opens 45 seconds before the end, without any request to the server", opened and abs(after - expected) <= 6, f"opened at {after} s (about {expected} s expected)",
                  f"opened={opened} at {after} s, about {expected} s expected")
        dialog = page.evaluate("""() => { const d = document.getElementById('session-warning'); return {role: d.getAttribute('role'), title: (document.getElementById(d.getAttribute('aria-labelledby')) || {}).innerText || '', text: (document.getElementById(d.getAttribute('aria-describedby')) || {}).innerText || '', modal: d.matches(':modal')}; }""")
        report.ok(G, "It is an alert dialog with a title and a message", dialog["role"] == "alertdialog" and dialog["modal"] and "signed out soon" in dialog["title"] and "signed out in" in dialog["text"], dialog["text"][:70], str(dialog))
        now = page.evaluate("() => window.__a11y.active()")
        report.ok(G, "Focus moves into the dialog, onto Stay signed in", bool(now and now["inModalDialog"] and now["text"] == "Stay signed in"), describe(now) if now else "", describe(now) if now else "focus is on the page body")
        outside = []
        for _ in range(6):
            page.keyboard.press("Tab")
            item = page.evaluate("() => window.__a11y.active()")
            if item is not None and not item["inModalDialog"]:  # nobody (the browser's own controls) is how a modal dialog wraps; a page control is the failure
                outside.append(describe(item))
        report.ok(G, "Tab stays inside the dialog", not outside, "", "Tab reached " + "; ".join(outside[:3]))
        stay = page.evaluate_handle("document.querySelector('#session-warning [data-stay]')").as_element()
        stay.focus()
        page.keyboard.press("Escape")
        page.wait_for_timeout(400)
        report.ok(G, "Escape closes it", not is_open(page), "", "the dialog is still open")
        returned = wait_open(page, 30)
        report.ok(G, "After Escape it comes back 30 seconds before the end", returned, f"reopened at {round(time.time() - started, 1)} s", "it did not come back")
        if returned:
            page.evaluate_handle("document.querySelector('#session-warning [data-stay]')").as_element().focus()
            pressed = round(time.time() - started, 1)
            page.keyboard.press("Enter")
            page.wait_for_timeout(1200)
            report.ok(G, "Stay signed in (with Enter) closes the dialog and says so to screen readers", not is_open(page) and bool(page.evaluate("document.getElementById('fcb-live').textContent.trim()")), page.evaluate("document.getElementById('fcb-live').textContent"), "the dialog stayed open or nothing was announced")
            wait_for = 66 - (time.time() - started)
            if wait_for > 0:
                page.wait_for_timeout(int(wait_for * 1000))
            response = page.goto(base + "/portal/", wait_until="load")
            still = "/accounts/login" not in page.url
            report.ok(G, "The server really extended the session (still signed in after the original limit)", still, f"pressed at {pressed} s, signed in at {round(time.time() - started, 1)} s (limit was 60 s)", f"signed out: {page.url}")
            fresh_left = int(page.evaluate("document.getElementById('session-warning').dataset.left")) if still else -1
            report.ok(G, "The new page is given a new figure, not the old one", still and fresh_left > 0, f"{fresh_left} seconds left", f"data-left={fresh_left}")
    finally:
        context.close()

    context, page, started = fresh(browser, base, "mcom@fcb.example")
    try:
        opened = wait_open(page, 40)
        if not opened:
            report.add(G, "The second person's dialog opens", FAIL, "it did not open")
            return report
        try:
            page.wait_for_function("() => { const p = document.querySelector('#session-warning [data-when=ended]'); return p && !p.hidden; }", timeout=70000)
            ended = True
        except Exception:  # noqa: BLE001
            ended = False
        sign_in = page.evaluate("() => { const a = document.querySelector('#session-warning [data-sign-in]'); return {hidden: a.hidden, href: a.getAttribute('href'), focused: document.activeElement === a}; }")
        report.ok(G, "With no answer, the dialog says the session has ended and offers the sign-in page", ended and not sign_in["hidden"] and "/accounts/login/" in sign_in["href"], sign_in["href"], f"ended={ended} {sign_in}")
        report.ok(G, "Focus goes to the sign-in link when the time is up", sign_in["focused"], "", "focus is elsewhere")
        page.keyboard.press("Escape")
        page.wait_for_timeout(300)
        report.ok(G, "Escape does not hide the message that the session has ended", is_open(page), "", "the dialog closed")
        page.goto(base + "/portal/", wait_until="load")
        report.ok(G, "The server really ended the session at the limit", "/accounts/login" in page.url and "signed out after" in page.content(), page.url, f"still at {page.url}")
    finally:
        context.close()
    return report
