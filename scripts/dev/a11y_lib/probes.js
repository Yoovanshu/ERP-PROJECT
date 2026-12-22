/* In-page probes for scripts/dev/keyboard_check.py. Added to every page load as an init script; reads the page, never changes it
 * (apart from the tab walk, which moves focus, and the text-spacing probe, which adds one style element that is removed again). */
(() => {
  if (window.__a11y) return;
  const els = [];
  const ids = new WeakMap();
  const idOf = (el) => { if (!ids.has(el)) { ids.set(el, els.length); els.push(el); } return ids.get(el); };
  const norm = (s) => (s || "").replace(/\s+/g, " ").trim();
  const short = (s, n) => norm(s).slice(0, n || 70);

  function isVisible(el) {
    if (!el.isConnected || el.closest("[hidden], [inert]")) return false;
    const dialog = el.closest("dialog");
    if (dialog && !dialog.open) return false;
    const details = el.closest("details:not([open])");
    if (details && !(el.tagName === "SUMMARY" && el.parentElement === details)) return false;
    if (el.checkVisibility && !el.checkVisibility({ checkVisibilityCSS: true, visibilityProperty: true })) return false;
    const r = el.getBoundingClientRect();
    return r.width > 0 || r.height > 0;
  }

  function implicitRole(el) {
    const explicit = el.getAttribute("role");
    if (explicit) return explicit;
    const tag = el.tagName.toLowerCase();
    if (tag === "a") return "link";
    if (tag === "button" || tag === "summary") return "button";
    if (tag === "select") return "combobox";
    if (tag === "textarea") return "textbox";
    if (tag === "input") {
      const type = (el.getAttribute("type") || "text").toLowerCase();
      return { checkbox: "checkbox", radio: "radio", range: "slider", search: "searchbox", button: "button", submit: "button", reset: "button", image: "button", file: "button" }[type] || "textbox";
    }
    return tag;
  }

  function labelText(el) {
    const parts = [];
    if (el.labels) el.labels.forEach((l) => parts.push(l.innerText));
    return short(parts.join(" "));
  }

  /* Where the element is in the content, not on the screen: the scroll of the page (unless the element is fixed or sticky) and of every box that scrolls on its own is added back. */
  function contentY(el) {
    let y = el.getBoundingClientRect().y, fixed = false;
    for (let p = el; p && p !== document.documentElement; p = p.parentElement) {
      const cs = getComputedStyle(p);
      if (cs.position === "fixed" || cs.position === "sticky") fixed = true;
      if (p !== el && (cs.overflowY === "auto" || cs.overflowY === "scroll")) y += p.scrollTop;
    }
    return fixed ? y : y + window.scrollY;
  }

  function info(el) {
    const r = el.getBoundingClientRect();
    return {
      id: idOf(el), tag: el.tagName.toLowerCase(), role: implicitRole(el), type: el.getAttribute("type") || "",
      text: short(el.tagName === "INPUT" || el.tagName === "TEXTAREA" || el.tagName === "SELECT" ? labelText(el) : el.innerText),
      ariaLabel: el.getAttribute("aria-label") || "", title: el.getAttribute("title") || "", href: el.getAttribute("href") || "",
      imgAlt: short((el.querySelector && el.querySelector("img[alt]") || {}).alt || "", 50),  // a picture link is named by its picture's alt text
      group: el.tagName === "INPUT" && el.type === "radio" && el.name ? "radio:" + el.name + ":" + (el.form ? idOf(el.form) : "") : "",
      cls: String(el.className && el.className.baseVal !== undefined ? el.className.baseVal : el.className || "").slice(0, 50),
      region: (el.closest("main") ? "main" : el.closest("header") ? "header" : el.closest("footer") ? "footer" : el.closest("aside, [role=complementary]") ? "aside" : el.closest("dialog") ? "dialog" : el.closest("nav") ? "nav" : "other"),
      x: Math.round(r.x), y: Math.round(r.y), w: Math.round(r.width), h: Math.round(r.height),
      pageY: Math.round(contentY(el)),
      inViewport: r.width > 0 && r.height > 0 && r.right > 0 && r.bottom > 0 && r.left < window.innerWidth && r.top < window.innerHeight,
    };
  }

  const FOCUSABLE = 'a[href], area[href], button, input:not([type="hidden"]), select, textarea, summary, iframe, [tabindex], [contenteditable]:not([contenteditable="false"]), audio[controls], video[controls]';

  /* Every control a person should be able to reach with Tab: visible, enabled, not tabindex="-1". */
  function census() {
    const out = [];
    document.querySelectorAll(FOCUSABLE).forEach((el) => {
      if (el.disabled) return;
      const tabindex = el.getAttribute("tabindex");
      if (tabindex !== null && parseInt(tabindex, 10) < 0) return;
      if (!isVisible(el)) return;
      out.push(info(el));
    });
    return out;
  }

  function styleSummary(el) {
    const cs = getComputedStyle(el);
    const parts = [];
    if (cs.outlineStyle !== "none" && parseFloat(cs.outlineWidth) > 0) parts.push(`outline ${cs.outlineWidth} ${cs.outlineStyle} ${cs.outlineColor} offset ${cs.outlineOffset}`);
    if (cs.boxShadow && cs.boxShadow !== "none") parts.push(`box-shadow ${cs.boxShadow.slice(0, 80)}`);
    return parts.join("; ") || "no outline or shadow";
  }

  /* The element that has focus now (null when focus is on the page body, i.e. nowhere). */
  function active() {
    let el = document.activeElement;
    while (el && el.shadowRoot && el.shadowRoot.activeElement) el = el.shadowRoot.activeElement;
    if (!el || el === document.body || el === document.documentElement) return null;
    const out = info(el);
    out.focusVisible = el.matches(":focus-visible");
    out.style = styleSummary(el);
    const dialog = el.closest("dialog");
    out.inModalDialog = !!(dialog && dialog.open && dialog.matches(":modal"));
    const cx = Math.min(Math.max(out.x + out.w / 2, 0), window.innerWidth - 1), cy = Math.min(Math.max(out.y + out.h / 2, 0), window.innerHeight - 1);
    const top = document.elementFromPoint(cx, cy);
    out.obscured = !!(top && top !== el && !el.contains(top) && !top.contains(el));
    out.obscuredBy = out.obscured ? (top.tagName.toLowerCase() + "." + String(top.className).slice(0, 30)) : "";
    return out;
  }

  /* A rectangle (CSS px, relative to the viewport) to take a picture of: the element plus a margin for its focus ring. */
  function clipOf(id, margin) {
    const r = els[id].getBoundingClientRect();
    const x = Math.max(0, Math.floor(r.x - margin)), y = Math.max(0, Math.floor(r.y - margin));
    const right = Math.min(window.innerWidth, Math.ceil(r.right + margin)), bottom = Math.min(window.innerHeight, Math.ceil(r.bottom + margin));
    return { x, y, width: Math.max(0, right - x), height: Math.max(0, bottom - y), outside: !(r.right > 0 && r.bottom > 0 && r.left < window.innerWidth && r.top < window.innerHeight) };
  }
  /* Put the "start of the page" back as the place Tab starts from, whatever the page focused on its own (an autofocus field). */
  function resetFocus() {
    const b = document.body, had = b.hasAttribute("tabindex");
    b.setAttribute("tabindex", "-1");
    b.focus();
    b.blur();
    if (!had) b.removeAttribute("tabindex");
    window.scrollTo(0, 0);
  }
  const focusById = (id) => { els[id].focus(); };
  const blurById = (id) => { els[id].blur(); };
  const styleById = (id) => styleSummary(els[id]);

  /* Controls that look clickable but cannot take focus: a mouse-only control. */
  function mouseOnly() {
    const found = [];
    const native = "a[href], button, input, select, textarea, summary, label, [tabindex], [contenteditable]";
    document.querySelectorAll("body *").forEach((el) => {
      if (!isVisible(el) || el.matches(native) || el.closest(native) || el.getAttribute("aria-hidden") === "true" || el.closest('[aria-hidden="true"], [data-keyboard-alternative]')) return;  // data-keyboard-alternative: a mouse shortcut with a real button next to it
      const role = el.getAttribute("role");
      const alpine = [...el.attributes].some((a) => (a.name.startsWith("@click") || a.name.startsWith("x-on:click")) && !a.name.includes(".outside") && !a.name.includes(".window"));
      const pointer = getComputedStyle(el).cursor === "pointer";
      if (role === "button" || role === "link" || role === "tab" || role === "menuitem" || alpine || el.hasAttribute("onclick") || pointer) {
        found.push({ tag: el.tagName.toLowerCase(), cls: short(String(el.className), 40), text: short(el.innerText, 40), why: role ? "role " + role : alpine ? "click handler" : "pointer cursor" });
      }
    });
    return found.slice(0, 20);
  }

  /* What a screen reader needs that is not in the accessibility tree: names, references, tables, images, fields. */
  function structure() {
    const out = { lang: document.documentElement.getAttribute("lang") || "", title: document.title, viewport: "", scale: "" };
    const meta = document.querySelector('meta[name="viewport"]');
    out.viewport = meta ? meta.getAttribute("content") : "";
    out.images = [];
    document.querySelectorAll("img").forEach((img) => {
      if (!isVisible(img)) return;
      out.images.push({ src: short(img.getAttribute("src") || "", 60), alt: img.getAttribute("alt"), role: img.getAttribute("role") || "", ariaHidden: img.getAttribute("aria-hidden") === "true", inLink: !!img.closest("a, button") });
    });
    out.svgs = [];
    document.querySelectorAll("svg").forEach((svg) => {
      if (!isVisible(svg)) return;
      const hidden = svg.getAttribute("aria-hidden") === "true" || !!svg.closest('[aria-hidden="true"]');
      const named = svg.hasAttribute("aria-label") || svg.hasAttribute("aria-labelledby") || !!svg.querySelector("title");
      out.svgs.push({ hidden, named, role: svg.getAttribute("role") || "", inControl: !!svg.closest("a, button"), cls: short(String(svg.getAttribute("class") || ""), 30) });
    });
    out.tables = [];
    document.querySelectorAll("table").forEach((t) => {
      if (!isVisible(t)) return;
      const ths = [...t.querySelectorAll("th")];
      const region = t.closest("[role=region][aria-label], [aria-labelledby]");
      out.tables.push({
        caption: short((t.querySelector("caption") || {}).innerText || "", 60), ariaLabel: t.getAttribute("aria-label") || "", labelledby: t.getAttribute("aria-labelledby") || "",
        regionName: region ? region.getAttribute("aria-label") || "" : "", presentation: ["presentation", "none"].includes(t.getAttribute("role") || ""),
        rows: t.rows.length, headers: ths.length, withScope: ths.filter((th) => th.hasAttribute("scope")).length, inThead: ths.filter((th) => th.closest("thead")).length,
        emptyHeaders: ths.filter((th) => !norm(th.innerText) && !th.querySelector("img, svg[aria-label], .sr-only, [aria-label], input, button")).length,
        cls: short(String(t.className), 30), headingBefore: (() => { let n = t; while (n && n !== document.body) { let p = n.previousElementSibling; while (p) { const h = p.matches("h1,h2,h3,h4") ? p : p.querySelector("h1,h2,h3,h4"); if (h) return short(h.innerText, 50); p = p.previousElementSibling; } n = n.parentElement; } return ""; })(),
      });
    });
    out.fields = [];
    document.querySelectorAll("input:not([type=hidden]):not([type=submit]):not([type=button]):not([type=reset]):not([type=image]), select, textarea").forEach((f) => {
      if (!isVisible(f)) return;
      const describedby = (f.getAttribute("aria-describedby") || "").split(/\s+/).filter(Boolean);
      out.fields.push({
        id: f.id, name: f.getAttribute("name") || "", type: f.getAttribute("type") || f.tagName.toLowerCase(), label: labelText(f), ariaLabel: f.getAttribute("aria-label") || "", labelledby: f.getAttribute("aria-labelledby") || "",
        placeholder: f.getAttribute("placeholder") || "", required: f.required || f.getAttribute("aria-required") === "true", autocomplete: f.getAttribute("autocomplete") || "",
        invalid: f.getAttribute("aria-invalid") === "true", describedby: describedby.map((d) => { const n = document.getElementById(d); return { id: d, text: short((n || {}).innerText || "", 80), live: !!n && (n.hasAttribute("aria-live") || ["status", "alert"].includes(n.getAttribute("role") || "")) }; }),
      });
    });
    const refs = [];
    ["aria-controls", "aria-labelledby", "aria-describedby", "aria-owns", "aria-activedescendant", "aria-errormessage", "list"].forEach((attr) => {
      document.querySelectorAll("[" + attr + "]").forEach((el) => {
        (el.getAttribute(attr) || "").split(/\s+/).filter(Boolean).forEach((id) => { if (!document.getElementById(id)) refs.push({ attr, id, tag: el.tagName.toLowerCase(), cls: short(String(el.className), 30) }); });
      });
    });
    document.querySelectorAll("label[for]").forEach((l) => { if (!document.getElementById(l.getAttribute("for"))) refs.push({ attr: "for", id: l.getAttribute("for"), tag: "label", cls: "" }); });
    out.brokenRefs = refs;
    const seen = {}, dupes = [];
    document.querySelectorAll("[id]").forEach((el) => { seen[el.id] = (seen[el.id] || 0) + 1; });
    Object.keys(seen).forEach((k) => { if (seen[k] > 1) dupes.push(k); });
    out.duplicateIds = dupes;
    out.positiveTabindex = [...document.querySelectorAll("[tabindex]")].filter((el) => parseInt(el.getAttribute("tabindex"), 10) > 0).map((el) => el.tagName.toLowerCase());
    out.headings = [];
    document.querySelectorAll("h1, h2, h3, h4, h5, h6, [role=heading]").forEach((h) => {
      if (!isVisible(h) || h.closest('[aria-hidden="true"]')) return;
      const level = h.getAttribute("aria-level") ? parseInt(h.getAttribute("aria-level"), 10) : /^H[1-6]$/.test(h.tagName) ? parseInt(h.tagName[1], 10) : 2;
      out.headings.push({ level, text: short(h.innerText, 60), empty: !norm(h.innerText) });
    });
    out.live = { alert: document.querySelectorAll('[role="alert"]').length, status: document.querySelectorAll('[role="status"]').length, polite: document.querySelectorAll("[aria-live]").length };
    out.invalid = [...document.querySelectorAll('[aria-invalid="true"]')].filter(isVisible).map((f) => idOf(f));
    out.errorBlocks = [...document.querySelectorAll('.field__error, .form-errors, [role="alert"]')].filter(isVisible).map((e) => short(e.innerText, 80));
    return out;
  }

  /* The text a person sees on a control (for the check that its name contains it). Images count by their alt text. */
  /* The words drawn on a control, as a person sees them: text that is hidden (display none, visibility hidden, an x-show that is off), words for screen readers
   * only, icons and things marked aria-hidden are left out; an image counts by its name. */
  function drawn(node) {
    if (node.nodeType === 3) return node.textContent;
    if (node.nodeType !== 1) return "";
    if (node.matches("svg, script, style, .sr-only, [aria-hidden='true'], [hidden]")) return "";
    const cs = getComputedStyle(node);
    if (cs.display === "none" || cs.visibility === "hidden") return "";
    if (node.getAttribute("role") === "img") return node.getAttribute("aria-label") || "";
    if (node.tagName === "IMG") return node.getAttribute("alt") || "";
    let out = "";
    node.childNodes.forEach((child) => { out += drawn(child) + (child.nodeType === 1 && getComputedStyle(child).display !== "inline" ? " " : ""); });
    return out;
  }
  function visibleLabel(id) {
    const el = els[id];
    if (!el) return "";
    if (el.tagName === "INPUT" || el.tagName === "SELECT" || el.tagName === "TEXTAREA") return labelText(el);
    return short(drawn(el));
  }

  /* What is moving: running animations and transitions, with their length. Elements that move by script are found by comparing positions. */
  function motion() {
    const running = [];
    (document.getAnimations ? document.getAnimations() : []).forEach((a) => {
      let timing;
      try { timing = a.effect.getComputedTiming(); } catch (e) { return; }
      const target = a.effect && a.effect.target;
      const name = a.animationName || a.transitionProperty || "script";
      running.push({
        kind: a.constructor.name, name, playState: a.playState, duration: Math.round(timing.duration), iterations: timing.iterations === Infinity ? "infinite" : timing.iterations,
        target: target ? target.tagName.toLowerCase() + "." + short(String(target.className), 30) + (a.effect.pseudoElement || "") : "?",
      });
    });
    const named = [];
    document.querySelectorAll("*").forEach((el) => {
      const cs = getComputedStyle(el);
      if (cs.animationName !== "none" && parseFloat(cs.animationDuration) > 0.2) named.push({ target: el.tagName.toLowerCase() + "." + short(String(el.className), 30), name: cs.animationName, duration: cs.animationDuration, iterations: cs.animationIterationCount });
    });
    return { running, named: named.slice(0, 30), htmlClass: document.documentElement.className, scrollBehavior: getComputedStyle(document.documentElement).scrollBehavior };
  }

  /* Where the things that could scroll or slide are now (their left edge and transform), so two readings can be compared. */
  function positions() {
    const out = {};
    document.querySelectorAll("[data-scene], [data-scene] *, [data-hscroll], [data-hscroll] *, .marquee__track, .photo-strip__track, .hero__stage, .hero__stage *").forEach((el, i) => {
      const cs = getComputedStyle(el);
      const r = el.getBoundingClientRect();
      out[i + ":" + el.tagName.toLowerCase() + "." + short(String(el.className), 24)] = [cs.transform, Math.round(r.x), Math.round(r.width), cs.opacity];
    });
    return out;
  }

  /* Elements wider than the screen that are not inside something that scrolls: what makes a page scroll sideways. */
  function overflowReport() {
    const width = document.documentElement.clientWidth;
    const offenders = [];
    document.querySelectorAll("body *").forEach((el) => {
      if (!isVisible(el)) return;
      const r = el.getBoundingClientRect();
      if (r.right <= width + 1) return;  // past the left edge nobody can scroll to it, so only the right edge makes a page scroll sideways
      for (let p = el.parentElement; p && p !== document.documentElement; p = p.parentElement) {
        const o = getComputedStyle(p).overflowX;
        if (o === "auto" || o === "scroll" || o === "hidden" || o === "clip") return;
      }
      const cs = getComputedStyle(el);
      if (cs.position === "fixed" && r.left >= -1) return;
      offenders.push(el.tagName.toLowerCase() + "." + short(String(el.className), 30) + " right=" + Math.round(r.right));
    });
    return { scrollWidth: document.documentElement.scrollWidth, clientWidth: width, offenders: offenders.slice(0, 8) };
  }

  /* Is any of the text inside `el` drawn outside the box of `el`? Decorative things that overflow (an absolute petal, a shadow) do not count, only words. */
  function textOutside(el) {
    const box = el.getBoundingClientRect();
    const walker = document.createTreeWalker(el, NodeFilter.SHOW_TEXT);
    const range = document.createRange();
    for (let node = walker.nextNode(); node; node = walker.nextNode()) {
      if (!norm(node.textContent) || node.parentElement.closest('.sr-only, [aria-hidden="true"], svg, script, style')) continue;
      range.selectNodeContents(node);
      for (const r of range.getClientRects()) {
        if (r.width < 1 || r.height < 1) continue;
        if (r.bottom > box.bottom + 1 || r.right > box.right + 1 || r.top < box.top - 1 || r.left < box.left - 1) return true;
      }
    }
    return false;
  }

  /* Text that is cut off or spills out of its box. Block boxes only; boxes the person can scroll are not "cut off"; words hidden for screen readers only are not text. */
  function clipped() {
    const out = [];
    document.querySelectorAll("body *").forEach((el) => {
      if (!isVisible(el) || el.closest(".sr-only, [aria-hidden=true], svg")) return;
      const cs = getComputedStyle(el);
      if (cs.display === "inline" || cs.display === "contents" || cs.position === "fixed") return;
      if (!norm(el.innerText) || el.clientHeight < 3 || el.clientWidth < 3) return;  // a 1 px box is a visually hidden label, not cut-off text
      if (cs.overflowY === "auto" || cs.overflowY === "scroll" || cs.overflowX === "auto" || cs.overflowX === "scroll") return;
      if (el.tagName === "TEXTAREA" || el.tagName === "SELECT" || el.tagName === "INPUT") return;
      const hiddenY = cs.overflowY === "hidden" || cs.overflowY === "clip" || cs.webkitLineClamp !== "none";
      const hiddenX = cs.overflowX === "hidden" || cs.overflowX === "clip";
      const tallerThanBox = el.scrollHeight > el.clientHeight + 2;
      const widerThanBox = el.scrollWidth > el.clientWidth + 2;
      const candidate = (hiddenY && tallerThanBox) || (hiddenX && widerThanBox && cs.textOverflow !== "ellipsis") || (!hiddenY && tallerThanBox && cs.height !== "auto" && el.style.height);
      if (candidate && textOutside(el)) out.push(el.tagName.toLowerCase() + "." + short(String(el.className), 30) + " :: " + short(el.innerText, 30));
    });
    return out;
  }

  const SPACING = "*:not(svg):not(svg *) { line-height: 1.5 !important; letter-spacing: 0.12em !important; word-spacing: 0.16em !important; } p, li, dd, blockquote { margin-bottom: 2em !important; }";
  function textSpacing(on) {
    let style = document.getElementById("__a11y_spacing");
    if (on && !style) { style = document.createElement("style"); style.id = "__a11y_spacing"; style.textContent = SPACING; document.head.appendChild(style); }
    if (!on && style) style.remove();
  }

  window.__a11y = { resetFocus, census, active, clipOf, focusById, blurById, styleById, mouseOnly, structure, visibleLabel, motion, positions, overflowReport, clipped, textSpacing, info, idOf, isVisible, el: (id) => els[id] };
})();
