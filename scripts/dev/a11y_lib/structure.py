"""Screen reader checks: names from Chromium's own accessibility tree, landmarks, headings, fields, tables, images, references, language, title."""
import re
from collections import Counter

from .report import FAIL, NOTE, PASS

INTERACTIVE = {"button", "link", "textbox", "searchbox", "combobox", "checkbox", "radio", "switch", "menuitem", "tab", "spinbutton", "slider"}
LANDMARKS = ("banner", "navigation", "main", "contentinfo", "complementary", "search")
OWN_DATA_PAGES = ("/accounts/", "/grievance/", "/portal/profiles/", "/portal/account/")  # pages that ask the person using them for their own details
FACTS = "function () { const id = window.__a11y.idOf(this); return { id: id, visible: window.__a11y.isVisible(this), label: window.__a11y.visibleLabel(id), tag: this.tagName.toLowerCase(), href: this.getAttribute('href') || '', shadow: this.getRootNode() !== document }; }"


def squash(text):
    """Lower case letters and digits only, so "Sign in" and "sign-in" compare equal."""
    return re.sub(r"[^0-9a-zऀ-ॿ]+", "", (text or "").lower())


def ax_tree(page):
    """Chromium's accessibility tree: the interactive controls with their computed names, the landmarks and the headings, in page order."""
    cdp = page.context.new_cdp_session(page)
    try:
        cdp.send("Accessibility.enable")
        nodes = cdp.send("Accessibility.getFullAXTree")["nodes"]
        by_id = {n["nodeId"]: n for n in nodes}
        order = []
        stack = [nodes[0]["nodeId"]] if nodes else []
        while stack:  # depth first, children in order
            node = by_id[stack.pop()]
            order.append(node)
            stack.extend(reversed(node.get("childIds", [])))
        controls, landmarks, headings = [], [], []
        for node in order:
            role = (node.get("role") or {}).get("value", "")
            name = ((node.get("name") or {}).get("value") or "").strip()
            if node.get("ignored"):
                continue
            if role in LANDMARKS or (role in ("region", "form") and name):
                landmarks.append({"role": role, "name": name})
            elif role == "heading":
                level = next((p["value"]["value"] for p in node.get("properties", []) if p["name"] == "level"), 2)
                headings.append({"level": int(level), "name": name})
            if role in INTERACTIVE and node.get("backendDOMNodeId"):
                try:
                    obj = cdp.send("DOM.resolveNode", {"backendNodeId": node["backendDOMNodeId"]})["object"]["objectId"]
                    facts = cdp.send("Runtime.callFunctionOn", {"objectId": obj, "functionDeclaration": FACTS, "returnByValue": True})["result"]["value"]
                except Exception:  # noqa: BLE001 - a node that vanished while we read
                    continue
                if facts["visible"] and not facts["shadow"]:  # not the browser's own parts, such as the month, day and year boxes inside a date field
                    controls.append({"role": role, "name": name, **facts})
        return {"controls": controls, "landmarks": landmarks, "headings": headings}
    finally:
        cdp.detach()


def check_labels(page, report, group="Screen reader"):
    """Run every screen reader check on the page as it is now and add the rows to the report."""
    tree = ax_tree(page)
    dom = page.evaluate("() => window.__a11y.structure()")
    controls = tree["controls"]

    report.ok(group, "Page language set (WCAG 3.1.1)", bool(re.match(r"^[a-z]{2,3}(-[A-Za-z0-9]+)*$", dom["lang"])), f"lang=\"{dom['lang']}\"", f"lang=\"{dom['lang']}\"")
    report.ok(group, "Page title says what the page is (WCAG 2.4.2)", len(dom["title"].strip()) > 3 and not dom["title"].strip().startswith("|"), f"\"{dom['title']}\"", f"\"{dom['title']}\"")
    zoom_blocked = re.search(r"user-scalable\s*=\s*(no|0)", dom["viewport"] or "") or re.search(r"maximum-scale\s*=\s*([01](\.\d+)?)\b", dom["viewport"] or "")
    report.ok(group, "Zoom is allowed (WCAG 1.4.4)", not zoom_blocked, dom["viewport"], dom["viewport"])

    counts = Counter(l["role"] for l in tree["landmarks"])
    report.ok(group, "One main landmark", counts["main"] == 1, "1", f"{counts['main']} main landmarks")
    for role, wanted in (("banner", "once"), ("contentinfo", "once")):
        report.add(group, f"Landmark {role}", PASS if counts[role] == 1 else NOTE, f"{counts[role]} found" if counts[role] != 1 else "1")
    repeated = [r for r, n in counts.items() if n > 1]
    unnamed = [r for r in repeated if any(not l["name"] for l in tree["landmarks"] if l["role"] == r)]
    names = Counter((l["role"], l["name"]) for l in tree["landmarks"] if l["name"])
    twins = [f"{role} \"{name}\"" for (role, name), n in names.items() if n > 1 and role in repeated]
    report.ok(group, "Repeated landmarks have different names", not unnamed and not twins,
              ", ".join(f"{n} {r}" for r, n in counts.items() if n > 1) or "no repeated landmark",
              "unnamed: " + ", ".join(unnamed) + "; same name twice: " + ", ".join(twins))

    headings = tree["headings"]
    levels = [h["level"] for h in headings]
    report.ok(group, "Exactly one level 1 heading", levels.count(1) == 1, f"\"{next((h['name'] for h in headings if h['level'] == 1), '')}\"", f"{levels.count(1)} level 1 headings",
              on_fail=FAIL if levels.count(1) == 0 else NOTE)
    jumps = [f"h{a} then h{b} (\"{h['name'][:30]}\")" for (a, b), h in zip(zip(levels, levels[1:]), headings[1:]) if b > a + 1]
    report.ok(group, "Headings do not skip a level (WCAG 1.3.1)", not jumps, f"{len(headings)} headings", "; ".join(jumps[:5]))
    report.ok(group, "No empty heading", not any(h["empty"] for h in dom["headings"]), "", "an empty heading")

    nameless = [f"{c['role']} {c['tag']} {c['href'] or ''}".strip() for c in controls if not c["name"]]
    report.ok(group, "Every control has a name (WCAG 4.1.2)", not nameless, f"{len(controls)} controls", "; ".join(nameless[:8]))
    mismatched = [f"\"{c['label']}\" is not in \"{c['name']}\"" for c in controls if c["name"] and c["label"] and squash(c["label"]) and squash(c["label"]) not in squash(c["name"])]
    report.ok(group, "The name contains the words on screen (WCAG 2.5.3)", not mismatched, "", "; ".join(mismatched[:6]))
    twins = [f"\"{n}\" x{k}" for n, k in Counter(c["name"] for c in controls if c["role"] == "link" and c["name"]).items() if k >= 4 and len(n) < 14]
    report.add(group, "Links with the same short name", NOTE if twins else PASS, "; ".join(twins[:5]) or "none repeated four times or more")

    unlabelled = [f"{f['type']} {f['name'] or f['id']}" for f in dom["fields"] if not (f["label"] or f["ariaLabel"] or f["labelledby"])]
    report.ok(group, "Every field has a label (WCAG 3.3.2)", not unlabelled, f"{len(dom['fields'])} fields", "; ".join(unlabelled[:6]))
    about_the_person = report.path.startswith(OWN_DATA_PAGES)  # WCAG 1.3.5 is about fields that ask for the user's own details, not a nominee's or a new member's
    identity = [f for f in dom["fields"] if f["type"] in ("email", "password", "tel") or f["name"] in ("username", "email", "password")] if about_the_person else []
    missing = [f"{f['name'] or f['type']}" for f in identity if not f["autocomplete"]]
    if identity:
        report.ok(group, "Sign-in and contact fields say what they are for (autocomplete, WCAG 1.3.5)", not missing, "", "no autocomplete on " + ", ".join(missing))

    bad_describe = [f"{f['name']} -> {d['id']}" for f in dom["fields"] for d in f["describedby"] if not d["text"] and not d.get("live")]  # an empty live region is right: it is filled when something happens
    report.ok(group, "aria-describedby on fields points at text that exists", not bad_describe, "", "; ".join(bad_describe[:6]))
    report.ok(group, "Every aria and label reference finds its element", not dom["brokenRefs"], "", "; ".join(f"{r['attr']}=\"{r['id']}\" on {r['tag']}" for r in dom["brokenRefs"][:6]))
    report.ok(group, "No id used twice (WCAG 4.1.1)", not dom["duplicateIds"], "", ", ".join(dom["duplicateIds"][:6]))
    report.ok(group, "No positive tabindex", not dom["positiveTabindex"], "", ", ".join(dom["positiveTabindex"]))

    no_alt = [i["src"] for i in dom["images"] if i["alt"] is None and not i["ariaHidden"] and i["role"] not in ("presentation", "none")]
    report.ok(group, "Images have alt text or are marked decorative (WCAG 1.1.1)", not no_alt, f"{len(dom['images'])} images", "no alt on " + "; ".join(no_alt[:5]))
    svg_bad = [s["cls"] for s in dom["svgs"] if s["inControl"] and not s["hidden"] and not s["named"]]
    report.ok(group, "Icons inside controls are hidden from screen readers or named", not svg_bad, f"{len(dom['svgs'])} icons", ", ".join(svg_bad[:6]))
    loose = [s["cls"] or "svg" for s in dom["svgs"] if not s["inControl"] and not s["hidden"] and not s["named"] and s["role"] != "presentation"]
    report.add(group, "Pictures made with SVG are hidden or named", NOTE if loose else PASS, ", ".join(loose[:6]))

    for table in dom["tables"]:
        if table["presentation"]:
            continue
        label = table["caption"] or table["ariaLabel"] or table["regionName"] or table["headingBefore"] or table["cls"] or "table"
        report.ok(group, f"Table \"{label[:40]}\" has header cells (WCAG 1.3.1)", table["headers"] > 0, f"{table['headers']} headers, {table['rows']} rows", "no th cells")
        if table["headers"]:
            report.add(group, f"Table \"{label[:40]}\" header cells say which way they point (scope)", PASS if table["withScope"] == table["headers"] else NOTE,
                       f"{table['withScope']} of {table['headers']} have scope")
        report.add(group, f"Table \"{label[:40]}\" has a name", PASS if (table["caption"] or table["ariaLabel"] or table["labelledby"] or table["regionName"]) else NOTE,
                   table["caption"] or table["ariaLabel"] or table["regionName"] or "no caption or name")
        if table["emptyHeaders"]:
            report.add(group, f"Table \"{label[:40]}\" has no empty header cell", FAIL, f"{table['emptyHeaders']} empty th")
    return tree, dom
