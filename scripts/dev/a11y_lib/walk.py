"""Tab through a page and check what happened: the order, what could not be reached, traps, lost focus and the focus indicator (measured from pictures)."""
import io

from PIL import Image

from .report import FAIL, KNOWN, NOTE, PASS


def describe(stop):
    """"link: Notices" or "button: Open menu": the role and the words a person would hear or see."""
    name = stop["ariaLabel"] or stop["text"] or stop.get("imgAlt") or stop["title"] or ("(no name; " + (stop["href"] or stop["tag"]) + ")")
    return f"{stop['role']}: {name[:50]}"


MEDIA = ("video", "audio")
MEDIA_INNER_STOPS = 12  # the browser's own player controls (play, time, volume, more) are a handful of Tab stops inside ONE element


def tab_walk(page, limit=500):
    """Press Tab from the top of the page until the cycle closes. Returns the stops in order, plus what went wrong on the way.

    A video or audio player with controls is one element with several Tab stops inside it (they live in the browser's own shadow tree): Tab is allowed to
    stay on it for up to MEDIA_INNER_STOPS presses, and `problems["media"]` says how many it took to get out. More than that counts as a trap."""
    page.evaluate("() => window.__a11y.resetFocus()")  # start from the top of the page, whatever the page focused on its own
    stops, seen = [], {}
    problems = {"stuck": None, "lost": [], "cycle_without_start": None, "closed": False, "media": []}
    body_after = None
    inside = 0
    for _ in range(limit):
        page.keyboard.press("Tab")
        page.wait_for_timeout(25)
        stop = page.evaluate("() => window.__a11y.active()")
        if stop is None:
            if body_after is None:
                body_after = len(stops)
            continue
        if stops and stop["id"] == stops[-1]["id"]:
            if stop["tag"] in MEDIA and inside < MEDIA_INNER_STOPS:
                inside += 1
                continue
            problems["stuck"] = describe(stop) + (f" (Tab was pressed {inside + 1} times and focus never left it)" if stop["tag"] in MEDIA else "")
            break
        if inside and stops and stops[-1]["tag"] in MEDIA:
            problems["media"].append(f"{describe(stops[-1])} ({inside + 1} Tab stops inside the player, then on to the next control)")
        inside = 0
        if stop["id"] in seen:
            if stop["id"] == stops[0]["id"]:
                problems["closed"] = True
            else:
                problems["cycle_without_start"] = f"Tab went back to '{describe(stop)}' without reaching the start of the page again"
            break
        if body_after is not None and stops:  # focus was on nobody for a press, then came back to a new control: it was lost in the middle
            problems["lost"].append(f"after '{describe(stops[-1])}'")
        body_after = None
        seen[stop["id"]] = len(stops)
        stops.append(stop)
        if len(stops) >= limit:
            break
    if body_after is not None and stops and not problems["closed"]:
        problems["closed"] = True  # focus left the page after the last control: the browser's own controls come next, which is normal
    return stops, problems


def unreached(page, stops):
    """Controls that should take Tab but were never reached (a radio group counts once)."""
    reached = {s["id"] for s in stops}
    reached_groups = {s["group"] for s in stops if s["group"]}
    missing = []
    for item in page.evaluate("() => window.__a11y.census()"):
        if item["id"] in reached or (item["group"] and item["group"] in reached_groups):
            continue
        missing.append(item)
    return missing


def order_problems(stops):
    """Steps of the tab order that go back up the page and not to a new column on the right, inside one part of the page."""
    found = []
    for before, after in zip(stops, stops[1:]):
        if before["region"] != after["region"]:
            continue
        if after["pageY"] - before["pageY"] < -40 and after["x"] <= before["x"] + 40:
            found.append(f"'{describe(before)}' then '{describe(after)}' (up {before['pageY'] - after['pageY']} px)")
    return found


def luminance(rgb):
    def channel(v):
        v /= 255
        return v / 12.92 if v <= 0.03928 else ((v + 0.055) / 1.055) ** 2.4
    r, g, b = rgb
    return 0.2126 * channel(r) + 0.7152 * channel(g) + 0.0722 * channel(b)


def contrast(one, two):
    a, b = luminance(one), luminance(two)
    return (max(a, b) + 0.05) / (min(a, b) + 0.05)


def compare_pictures(focused, plain):
    """How many pixels changed when focus arrived, and the best contrast between a pixel before and after (WCAG 2.4.7 and 1.4.11)."""
    a = Image.open(io.BytesIO(focused)).convert("RGB")
    b = Image.open(io.BytesIO(plain)).convert("RGB")
    if a.size != b.size:
        return {"changed": 0, "strong": 0, "best": 1.0}
    changed = strong = 0
    best = 1.0
    for one, two in zip(a.getdata(), b.getdata()):
        if max(abs(one[0] - two[0]), abs(one[1] - two[1]), abs(one[2] - two[2])) > 16:
            changed += 1
            ratio = contrast(one, two)
            best = max(best, ratio)
            if ratio >= 3:
                strong += 1
    return {"changed": changed, "strong": strong, "best": round(best, 2)}


def measure_indicator(page, stop):
    """Take a picture of the control with focus and without, and compare. Focus is put back afterwards."""
    clip = page.evaluate("(id) => window.__a11y.clipOf(id, 8)", stop["id"])
    if clip["outside"] or clip["width"] < 2 or clip["height"] < 2:
        return {"outside": True, "changed": 0, "strong": 0, "best": 1.0}
    area = {k: clip[k] for k in ("x", "y", "width", "height")}
    focused = page.screenshot(clip=area)
    page.evaluate("(id) => window.__a11y.blurById(id)", stop["id"])
    plain = page.screenshot(clip=area)
    page.evaluate("(id) => window.__a11y.focusById(id)", stop["id"])
    result = compare_pictures(focused, plain)
    result["outside"] = False
    return result


def check_indicators(page, stops, theme, report, group):
    """The focus indicator of every stop in this theme: visible, 3 to 1 against what it replaces, not hidden behind a sticky bar."""
    weak, outside, hidden_by = [], [], []
    for stop in stops:
        page.evaluate("(id) => window.__a11y.focusById(id)", stop["id"])
        page.wait_for_timeout(20)
        now = page.evaluate("() => window.__a11y.active()") or stop
        measured = measure_indicator(page, now)
        if measured["outside"]:
            outside.append(describe(stop))
        elif measured["strong"] < 8:
            weak.append(f"{describe(stop)} (best {measured['best']}:1, {measured['changed']} px changed; {now['style']})")
        if now.get("obscured"):
            hidden_by.append(f"{describe(stop)} under {now['obscuredBy']}")
    report.ok(group, f"Focus indicator visible with 3 to 1 contrast, {theme} theme", not weak and not outside,
              f"all {len(stops)} stops", "; ".join(weak[:6] + [f"{o} is outside the screen" for o in outside[:6]]) + (f" (and {len(weak) + len(outside) - 12} more)" if len(weak) + len(outside) > 12 else ""))
    if theme == "light":
        report.add(group, "Focus not hidden behind a fixed bar (WCAG 2.2 advice)", NOTE if hidden_by else PASS, "; ".join(hidden_by[:4]))
