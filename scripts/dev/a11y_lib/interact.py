"""Things done with the keyboard only: the skip link, the theme switch, menus, quick-find, the phone menus, dialogs and a failed form."""
from .report import FAIL, NOTE, PASS
from .walk import describe, measure_indicator

G = "Keyboard"


def active(page):
    return page.evaluate("() => window.__a11y.active()")


def first_visible(page, selector):
    """The first element matching `selector` that a person can see, or None."""
    return page.evaluate_handle("(sel) => [...document.querySelectorAll(sel)].find((el) => window.__a11y.isVisible(el)) || null", selector).as_element()


def focus(page, selector):
    handle = first_visible(page, selector)
    if handle is None:
        return False
    handle.focus()
    return True


def settle(page, ms=250):
    page.wait_for_timeout(ms)


def skip_link(page, report):
    """First Tab lands on "Skip to content"; Enter moves the next Tab into the page's main part."""
    page.evaluate("() => window.__a11y.resetFocus()")
    page.keyboard.press("Tab")
    first = active(page)
    on_link = bool(first and "skip" in (first["cls"] + first["text"]).lower())
    report.ok(G, "First Tab stop is the skip link (WCAG 2.4.1)", on_link, describe(first) if first else "", describe(first) if first else "nothing took focus")
    if not on_link:
        return
    page.keyboard.press("Enter")
    settle(page, 150)
    page.keyboard.press("Tab")
    after = active(page)
    report.ok(G, "Enter on the skip link moves the next Tab into the main part", bool(after and after["region"] == "main"),
              describe(after) if after else "", f"next stop is {describe(after) if after else 'nothing'} in the {after['region'] if after else '?'} part")


def theme_switch(page, report):
    """The light and dark switch works with Enter and with Space, and is put back as it was."""
    if not focus(page, "[data-theme-toggle]"):
        report.add(G, "Theme switch with Enter and Space", FAIL, "not found on the page")
        return
    state = "document.querySelector('[data-theme-toggle]').getAttribute('aria-pressed')"
    before = page.evaluate("document.documentElement.dataset.theme")
    start_pressed = page.evaluate(state)
    page.keyboard.press("Enter")
    settle(page, 150)
    after_enter = page.evaluate("document.documentElement.dataset.theme")
    enter_pressed = page.evaluate(state)
    page.keyboard.press("Space")
    settle(page, 150)
    after_space = page.evaluate("document.documentElement.dataset.theme")
    report.ok(G, "Theme switch works with Enter and with Space", after_enter != before and after_space == before, f"{before} to {after_enter} to {after_space}",
              f"{before}, then {after_enter} after Enter, then {after_space} after Space")
    follows = start_pressed == ("true" if before == "dark" else "false") and enter_pressed == ("true" if after_enter == "dark" else "false")
    report.ok(G, "Theme switch says whether dark is on (aria-pressed, WCAG 4.1.2)", follows, f"aria-pressed {start_pressed} in {before}, {enter_pressed} in {after_enter}",
              f"aria-pressed was {start_pressed} in {before} and {enter_pressed} in {after_enter}")


def menu(page, report, trigger, label):
    """A drop-down menu: Enter opens it, Escape closes it with focus back on the button, also when focus had moved into the menu."""
    if not focus(page, trigger):
        report.add(G, f"{label} opens and closes with the keyboard", FAIL, "button not found")
        return
    page.keyboard.press("Enter")
    settle(page, 500)
    expanded = page.evaluate("(sel) => document.querySelector(sel) && document.querySelector(sel).getAttribute('aria-expanded')", trigger)
    page.keyboard.press("Tab")
    inside = active(page)
    page.keyboard.press("Escape")
    settle(page, 300)
    back = active(page)
    still_open = page.evaluate("(sel) => document.querySelector(sel).getAttribute('aria-expanded')", trigger)
    ok = expanded == "true" and still_open == "false" and back is not None and back["id"] == page.evaluate("(sel) => window.__a11y.idOf(document.querySelector(sel))", trigger)
    report.ok(G, f"{label}: Enter opens, Tab goes in, Escape closes and focus returns to the button", ok,
              f"expanded={expanded}, Tab went to {describe(inside) if inside else 'nothing'}",
              f"expanded={expanded}, after Escape expanded={still_open}, focus is on {describe(back) if back else 'nothing (the page body)'}")


def quick_find(page, report):
    """Quick-find: its key opens it, focus goes to the box, the box has a name, arrows choose a hit, Escape closes and returns focus."""
    focus(page, ".topbar__find")
    page.keyboard.press("Enter")
    settle(page, 300)
    opened = page.evaluate("document.getElementById('finder').open")
    now = active(page)
    named = bool(now and (now["ariaLabel"] or now["text"] or page.evaluate("() => (document.querySelector('#finder input').labels || []).length")))
    report.ok(G, "Quick-find opens from its button with Enter and focus moves to the box", opened and now is not None and now["tag"] == "input",
              describe(now) if now else "", f"open={opened}, focus on {describe(now) if now else 'nothing'}")
    report.ok(G, "Quick-find search box has a name (WCAG 4.1.2)", named, "", "the box has no label or aria-label (only a placeholder)")
    page.keyboard.type("fees")
    settle(page, 900)
    hits = page.evaluate("document.querySelectorAll('#finder .finder__hit').length")
    page.keyboard.press("ArrowDown")
    marked = page.evaluate("document.querySelectorAll('#finder .finder__hit.is-active').length")
    report.ok(G, "Quick-find: typing shows hits and the arrow keys choose one", hits > 0 and marked == 1, f"{hits} hits", f"{hits} hits, {marked} marked")
    chosen = page.evaluate("() => { const i = document.querySelector('#finder input'); const id = i.getAttribute('aria-activedescendant'); const el = id && document.getElementById(id); return !!(el && el.classList.contains('is-active')); }")
    report.ok(G, "Quick-find tells a screen reader which hit is chosen (aria-activedescendant)", chosen, "", "the box does not say which hit the arrow keys chose")
    live = page.evaluate("() => !!document.querySelector('#finder [aria-live]')")
    report.ok(G, "Quick-find results are in a live region, so a screen reader hears that they appeared (WCAG 4.1.3)", live, "", "no live region")
    typed = active(page)
    shown = measure_indicator(page, typed) if typed else {"strong": 0, "best": 0, "changed": 0, "outside": True}
    report.ok("Visible focus", "Quick-find box shows where the cursor is (focus indicator, 3 to 1)", shown["strong"] >= 8, f"best {shown['best']}:1", f"best contrast {shown['best']}:1, {shown['changed']} px changed")
    page.keyboard.press("Escape")
    settle(page, 300)
    closed = not page.evaluate("document.getElementById('finder').open")
    back = active(page)
    report.ok(G, "Quick-find: Escape closes it and focus goes back to its button", closed and back is not None and "topbar__find" in back["cls"],
              "", f"closed={closed}, focus is on {describe(back) if back else 'nothing (the page body)'}")
    page.keyboard.press("Control+k")
    settle(page, 300)
    report.ok(G, "Quick-find opens with Ctrl+K", page.evaluate("document.getElementById('finder').open"), "", "Ctrl+K did nothing")
    page.keyboard.press("Escape")
    settle(page, 200)


def mobile_menu_portal(page, report):
    """The portal menu on a phone: the button opens it, focus moves into it, Escape closes it and focus returns to the button."""
    if not focus(page, ".topbar__menu"):
        report.add(G, "Phone menu opens and closes with the keyboard", FAIL, "menu button not found")
        return
    page.keyboard.press("Enter")
    settle(page, 600)
    opened = page.evaluate("document.querySelector('.app').classList.contains('nav-open')")
    now = active(page)
    in_menu = bool(now and now["region"] in ("aside", "nav") and page.evaluate("(id) => !!window.__a11y.el(id).closest('#sidebar')", now["id"]))
    report.ok(G, "Phone menu: Enter opens it and focus moves into it", opened and in_menu, describe(now) if now else "",
              f"open={opened}, focus is on {describe(now) if now else 'nothing'}, not inside the menu")
    page.keyboard.press("Escape")
    settle(page, 600)
    closed = not page.evaluate("document.querySelector('.app').classList.contains('nav-open')")
    back = active(page)
    report.ok(G, "Phone menu: Escape closes it and focus returns to its button", closed and back is not None and "topbar__menu" in back["cls"], "",
              f"closed={closed}, focus is on {describe(back) if back else 'nothing (the page body)'}")


def mobile_menu_public(page, report):
    """The public phone menu: open with Enter, focus moves inside, Tab cannot reach the page behind it, Escape closes and returns focus."""
    if not focus(page, ".site-menu-btn"):
        report.add(G, "Public phone menu opens and closes with the keyboard", FAIL, "menu button not found")
        return
    page.keyboard.press("Enter")
    settle(page, 500)
    opened = page.evaluate("[...document.querySelectorAll('.site-sheet')].some((el) => getComputedStyle(el).display !== 'none')")
    now = active(page)
    in_sheet = bool(now and page.evaluate("(id) => !!window.__a11y.el(id).closest('.site-sheet')", now["id"]))
    report.ok(G, "Public phone menu: Enter opens it and focus moves into it", opened and in_sheet, describe(now) if now else "",
              f"open={opened}, focus is on {describe(now) if now else 'nothing'}, not inside the menu")
    behind = []
    for _ in range(14):
        page.keyboard.press("Tab")
        item = active(page)
        if item and not page.evaluate("(id) => !!window.__a11y.el(id).closest('.site-sheet')", item["id"]):
            behind.append(describe(item))
    report.ok(G, "Public phone menu: Tab stays inside it while it is open", not behind, "", "Tab reached the page behind the menu: " + "; ".join(dict.fromkeys(behind[:4])))
    focus(page, ".site-sheet a, .site-sheet button")
    page.keyboard.press("Escape")
    settle(page, 400)
    closed = not page.evaluate("[...document.querySelectorAll('.site-sheet')].some((el) => getComputedStyle(el).display !== 'none')")
    back = active(page)
    report.ok(G, "Public phone menu: Escape closes it and focus returns to its button", closed and back is not None and "site-menu-btn" in back["cls"], "",
              f"closed={closed}, focus is on {describe(back) if back else 'nothing (the page body)'}")


def confirm_dialog(page, report, opener_selector):
    """A "Are you sure?" dialog: Enter on the button opens it, focus is inside, Tab stays inside, Escape closes it and focus returns."""
    if not focus(page, opener_selector):
        report.add(G, "Confirm dialog opens and closes with the keyboard", NOTE, "no button that asks for confirmation on this page")
        return
    opener = active(page)
    page.keyboard.press("Enter")
    settle(page, 300)
    opened = page.evaluate("document.getElementById('confirm-dialog').open")
    now = active(page)
    report.ok(G, "Confirm dialog: Enter opens it and focus moves into it", opened and now is not None and now["inModalDialog"], describe(now) if now else "",
              f"open={opened}, focus is on {describe(now) if now else 'nothing'}")
    escaped = []
    for _ in range(6):
        page.keyboard.press("Tab")
        item = active(page)
        if item is not None and not item["inModalDialog"]:
            escaped.append(describe(item))
    report.ok(G, "Confirm dialog: Tab stays inside it (no way out, no trap: Escape works)", not escaped, "", "Tab left the dialog for " + "; ".join(escaped[:3]))
    page.keyboard.press("Escape")
    settle(page, 300)
    back = active(page)
    report.ok(G, "Confirm dialog: Escape closes it and focus returns to the button that opened it", not page.evaluate("document.getElementById('confirm-dialog').open") and back is not None and opener is not None and back["id"] == opener["id"],
              "", f"focus is on {describe(back) if back else 'nothing (the page body)'}")
    report.add(G, "Confirm dialog starts with focus on the confirming button", NOTE, "pressing Enter at once confirms the action; the safer choice (Go back) could take focus first (to decide)")


def scroll_by_keyboard(page, report):
    """A table that scrolls sideways can be focused and scrolled with the arrow keys."""
    found = page.evaluate_handle("() => [...document.querySelectorAll('.table-wrap')].find((el) => el.scrollWidth > el.clientWidth + 1) || null").as_element()
    if found is None:
        report.add(G, "Wide table scrolls with the keyboard", PASS, "this table fits the screen")
        return
    found.focus()
    before = page.evaluate("(el) => el.scrollLeft", found)
    page.keyboard.press("ArrowRight")
    page.keyboard.press("ArrowRight")
    settle(page, 150)
    after = page.evaluate("(el) => el.scrollLeft", found)
    report.ok(G, "Wide table takes focus and scrolls with the arrow keys (WCAG 2.1.1)", after > before and page.evaluate("(el) => el.tabIndex === 0", found), f"scrolled {after - before} px", f"scrollLeft {before} to {after}")


def failed_submit(page, report, form_selector):
    """Send the form empty with the keyboard. Each error must be tied to its field, and a person must be told: focus on the first error or a live region."""
    if not focus(page, form_selector + " button[type=submit], " + form_selector + " input[type=submit]"):
        report.add("Forms", "Failed submit", FAIL, "no submit button")
        return
    try:
        with page.expect_navigation(wait_until="load", timeout=8000):
            page.keyboard.press("Enter")
    except Exception:  # noqa: BLE001 - a form that answers without leaving the page (htmx)
        pass
    settle(page, 500)
    dom = page.evaluate("() => window.__a11y.structure()")
    invalid = dom["invalid"]
    report.ok("Forms", "A failed submit marks the wrong fields (aria-invalid)", bool(invalid), f"{len(invalid)} fields marked", "no field has aria-invalid after sending the form empty")
    broken = [f"{f['name']}" for f in dom["fields"] if f["invalid"] and not any(d["text"] for d in f["describedby"])]
    report.ok("Forms", "Each wrong field points at its error message (aria-describedby, WCAG 3.3.1)", bool(invalid) and not broken, "", "no error text linked to " + ", ".join(broken or ["any field"]))
    now = active(page)
    on_error = bool(now and now["id"] in invalid)
    live = dom["live"]["alert"] > 0 or dom["live"]["polite"] > 0
    report.ok("Forms", "A person is told about the errors (focus moved to the first one, or a live region)", on_error or live,
              ("focus is on the first wrong field" if on_error else "role=alert present (read only if added after load)"),
              "focus did not move to an error and there is no alert region")
    report.add("Forms", "Focus after a failed submit", PASS if on_error else NOTE, describe(now) if now else "on the page body: a keyboard user starts again at the top")


def gallery_viewer(page, report):
    """The photo viewer of a gallery: Enter on a thumbnail opens it with focus inside, arrows move, Tab stays inside, Escape closes it and focus goes back."""
    thumb = first_visible(page, ".photo-gallery__link")
    if thumb is None:
        report.add(G, "Photo viewer opens and closes with the keyboard", FAIL, "no gallery on the page")
        return
    thumb.scroll_into_view_if_needed()
    thumb.focus()
    opener = active(page)
    page.keyboard.press("Enter")
    settle(page, 400)
    now = active(page)
    opened = page.evaluate("!!document.querySelector('dialog.lightbox[open]')")
    report.ok(G, "Photo viewer: Enter on a thumbnail opens it and focus moves inside", opened and bool(now and now["inModalDialog"]), describe(now) if now else "",
              f"open={opened}, focus is on {describe(now) if now else 'nothing'}")
    before = page.evaluate("document.querySelector('[data-lightbox-count]').innerText")
    page.keyboard.press("ArrowRight")
    settle(page, 300)
    after = page.evaluate("document.querySelector('[data-lightbox-count]').innerText")
    report.ok(G, "Photo viewer: the arrow keys move to the next photo and the count is read out politely", before != after and bool(page.evaluate("!!document.querySelector('.lightbox__info[aria-live]')")),
              f"{before} then {after}", f"count stayed {before}")
    outside = []
    for _ in range(6):
        page.keyboard.press("Tab")
        item = active(page)
        if item is not None and not item["inModalDialog"]:
            outside.append(describe(item))
    report.ok(G, "Photo viewer: Tab stays inside it", not outside, "", "Tab reached " + "; ".join(outside[:3]))
    page.keyboard.press("Escape")
    settle(page, 300)
    back = active(page)
    report.ok(G, "Photo viewer: Escape closes it and focus goes back to the thumbnail", not page.evaluate("!!document.querySelector('dialog.lightbox[open]')") and bool(back and opener and back["id"] == opener["id"]),
              "", f"focus is on {describe(back) if back else 'nothing (the page body)'}")
    alt_missing = page.evaluate("[...document.querySelectorAll('.photo-gallery__link img')].filter((i) => !i.getAttribute('alt')).length")
    report.ok("Screen reader", "Every photo in the gallery has alt text (WCAG 1.1.1)", alt_missing == 0, "", f"{alt_missing} photos without alt text")
