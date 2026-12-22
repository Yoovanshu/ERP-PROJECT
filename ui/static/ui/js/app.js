/* FCB Digital Campus: small behaviours shared by every page.
 *
 * - htmx settings (view transitions, CSRF header is set on <body>)
 * - toasts: Django messages, plus HX-Trigger {"toast": {"message": "...", "kind": "success"}}
 * - confirm: any <form data-confirm="Question?"> asks in a dialog before submitting
 * - rings and counters animate when they scroll into view
 * - Alpine components: shell (portal layout) and finder (Cmd/Ctrl + K); the others are in components.js
 * - data-autosubmit, data-print, data-close-dialog, data-open-dialog: what inline onclick and onchange used to do
 * - theme: Light (default), Dark or System, kept in this browser (localStorage "fcb-theme")
 * - scrolling tables and grids take keyboard focus when they overflow
 *
 * No build step. Plain ES2019 so it runs on Safari 14 and newer.
 */
(function () {
  "use strict";

  var reduceMotion = window.matchMedia && window.matchMedia("(prefers-reduced-motion: reduce)").matches;

  /* ---------- Theme ----------
   * The first paint is handled by the small script in ui/base.html. This keeps the choice in sync
   * afterwards: buttons with data-theme-toggle flip light and dark; buttons with data-theme-set="light|dark|system"
   * pick one; "system" follows the device and updates when the device changes. Storage can be blocked (private
   * windows), so every read and write is wrapped and the page simply stays light. */
  var THEME_KEY = "fcb-theme";
  var THEME_COLOURS = { light: "#FBFCFE", dark: "#14121C" };
  var darkQuery = window.matchMedia ? window.matchMedia("(prefers-color-scheme: dark)") : null;
  function storedTheme() {
    try { return localStorage.getItem(THEME_KEY) || "light"; } catch (e) { return "light"; }
  }
  function resolveTheme(choice) {
    return choice === "dark" || (choice === "system" && darkQuery && darkQuery.matches) ? "dark" : "light";
  }
  function applyTheme(choice) {
    var theme = resolveTheme(choice), root = document.documentElement;
    root.setAttribute("data-theme", theme);
    root.setAttribute("data-theme-choice", choice);
    var meta = document.querySelector('meta[name="theme-color"]');
    if (meta) meta.setAttribute("content", THEME_COLOURS[theme]);
    document.querySelectorAll("[data-theme-toggle]").forEach(function (btn) {
      btn.setAttribute("aria-pressed", theme === "dark" ? "true" : "false");
    });
    document.querySelectorAll("[data-theme-set]").forEach(function (btn) {
      btn.setAttribute("aria-pressed", btn.getAttribute("data-theme-set") === choice ? "true" : "false");
    });
  }
  window.fcbTheme = {
    get: storedTheme,
    set: function (choice) {
      try { localStorage.setItem(THEME_KEY, choice); } catch (e) { /* blocked: the choice lasts for this page only */ }
      applyTheme(choice);
    },
  };
  document.addEventListener("click", function (e) {
    var toggle = e.target.closest("[data-theme-toggle]");
    if (toggle) {
      window.fcbTheme.set(document.documentElement.getAttribute("data-theme") === "dark" ? "light" : "dark");
      return;
    }
    var pick = e.target.closest("[data-theme-set]");
    if (pick) window.fcbTheme.set(pick.getAttribute("data-theme-set"));
  });
  if (darkQuery && darkQuery.addEventListener) {
    darkQuery.addEventListener("change", function () { if (storedTheme() === "system") applyTheme("system"); });
  }
  applyTheme(storedTheme());

  /* ---------- Scrolling areas can be reached with the keyboard ----------
   * A table, week grid or day grid that scrolls has to take focus, or a person who cannot use a mouse can never scroll it (WCAG 2.1.1).
   * Only areas that really overflow get a tab stop (so a wide screen has none), and each is named after the heading or caption above it. */
  var SCROLLERS = ".table-wrap, .weekgrid, .daygrid, .notice-scroll";
  function scrollerName(el) {
    var caption = el.querySelector("caption");
    if (caption && caption.textContent.trim()) return caption.textContent.trim();
    var node = el;
    while (node && node !== document.body) {
      var before = node.previousElementSibling;
      while (before) {
        var heading = before.matches("h1, h2, h3, h4") ? before : before.querySelector("h1, h2, h3, h4");
        if (heading && heading.textContent.trim()) return heading.textContent.trim();
        before = before.previousElementSibling;
      }
      node = node.parentElement;
    }
    return "Scrollable table";
  }
  function focusableScrollers(root) {
    (root || document).querySelectorAll(SCROLLERS).forEach(function (el) {
      var overflows = el.scrollWidth > el.clientWidth + 1 || el.scrollHeight > el.clientHeight + 1;
      if (!overflows || el.hasAttribute("tabindex")) return;
      el.setAttribute("tabindex", "0");
      if (!el.hasAttribute("role")) el.setAttribute("role", "region");
      if (!el.hasAttribute("aria-label") && !el.hasAttribute("aria-labelledby")) el.setAttribute("aria-label", scrollerName(el));
    });
  }
  var scrollerTimer = null;
  function soon() { clearTimeout(scrollerTimer); scrollerTimer = setTimeout(focusableScrollers, 150); }
  window.addEventListener("load", soon);
  window.addEventListener("resize", soon);
  document.addEventListener("htmx:afterSettle", soon);

  /* ---------- htmx ---------- */
  if (window.htmx) {
    htmx.config.globalViewTransitions = !reduceMotion;
    htmx.config.scrollIntoViewOnBoost = false;
    htmx.config.defaultSettleDelay = 40;
  }

  /* ---------- Toasts ---------- */
  function dismiss(toast) {
    if (!toast || toast.classList.contains("is-leaving")) return;
    toast.classList.add("is-leaving");
    setTimeout(function () { toast.remove(); }, 280);
  }
  /* A message goes by itself after 8 seconds, but never while the pointer or the keyboard is on it, and an error stays until it is dismissed
   * (WCAG 2.2.1: a person must be able to read it in their own time). */
  function arm(toast) {
    if (toast.classList.contains("toast--error") || toast.getAttribute("role") === "alert") return;
    var timer = null;
    function start() { clearTimeout(timer); timer = setTimeout(function () { dismiss(toast); }, 8000); }
    function stop() { clearTimeout(timer); }
    toast.addEventListener("mouseenter", stop);
    toast.addEventListener("mouseleave", start);
    toast.addEventListener("focusin", stop);
    toast.addEventListener("focusout", start);
    start();
  }
  var ICONS = { success: "circle-check", error: "circle-alert", info: "info", warning: "triangle-alert" };
  function spriteUrl() {
    var any = document.querySelector("svg.icon use");
    return any ? any.getAttribute("href").split("#")[0] : "/static/ui/icons.svg";
  }
  window.fcbToast = function (message, kind) {
    kind = kind || "success";
    var box = document.getElementById("toasts");
    if (!box || !message) return;
    var el = document.createElement("div");
    el.className = "toast toast--" + kind;
    el.setAttribute("role", kind === "error" ? "alert" : "status");  // an error is announced at once
    el.innerHTML = '<svg class="icon" width="18" height="18" aria-hidden="true"><use href="' + spriteUrl() + "#" + (ICONS[kind] || "info") + '"></use></svg><span></span><button type="button" aria-label="Dismiss" data-dismiss><svg class="icon" width="16" height="16" aria-hidden="true"><use href="' + spriteUrl() + '#x"></use></svg></button>';
    el.querySelector("span").textContent = message;
    box.appendChild(el);
    arm(el);
  };
  document.addEventListener("click", function (e) {
    var btn = e.target.closest("[data-dismiss]");
    if (btn) dismiss(btn.closest(".toast"));
  });
  document.body.addEventListener("toast", function (e) {
    var d = e.detail || {};
    window.fcbToast(d.message || d.value, d.kind);
  });

  /* ---------- Confirm before submit (no browser alert boxes) ---------- */
  document.addEventListener("submit", function (e) {
    var form = e.target;
    if (!form.matches || !form.matches("form[data-confirm]") || form.dataset.confirmed === "yes") return;
    var dialog = document.getElementById("confirm-dialog");
    if (!dialog || typeof dialog.showModal !== "function") return;
    e.preventDefault();
    e.stopImmediatePropagation();
    var submitter = e.submitter || null;
    dialog.querySelector("[data-confirm-title]").textContent = form.dataset.confirmTitle || "Please confirm";
    dialog.querySelector("[data-confirm-text]").textContent = form.dataset.confirm;
    dialog.querySelector("[data-confirm-ok]").textContent = form.dataset.confirmOk || "Confirm";
    dialog.returnValue = "";
    dialog.showModal();
    dialog.addEventListener("close", function onClose() {
      dialog.removeEventListener("close", onClose);
      if (dialog.returnValue === "ok") {
        form.dataset.confirmed = "yes";
        if (form.requestSubmit) { form.requestSubmit(submitter || undefined); } else { form.submit(); }
        setTimeout(function () { delete form.dataset.confirmed; }, 400);
      }
    });
  }, true);

  /* ---------- Rings and counters animate once when visible ---------- */
  function animateNumber(el) {
    var target = parseFloat(el.getAttribute("data-count"));
    if (isNaN(target)) return;
    var suffix = el.getAttribute("data-suffix") || "";
    var grouping = el.getAttribute("data-grouping") !== "none";
    var decimals = parseInt(el.getAttribute("data-decimals") || "0", 10) || 0;
    if (reduceMotion) { el.textContent = format(target) + suffix; return; }
    var start = performance.now(), dur = 1400;
    function format(n) {
      if (decimals) return n.toFixed(decimals);
      var v = Math.round(n);
      return grouping ? v.toLocaleString("en-IN") : String(v);
    }
    function tick(now) {
      var t = Math.min(1, (now - start) / dur);
      var eased = 1 - Math.pow(1 - t, 4);
      el.textContent = format(target * eased) + suffix;
      if (t < 1) requestAnimationFrame(tick);
    }
    requestAnimationFrame(tick);
  }
  function reveal(root) {
    var items = (root || document).querySelectorAll("[data-ring], [data-count]");
    if (!items.length) return;
    if (!("IntersectionObserver" in window)) {
      items.forEach(function (el) { show(el); });
      return;
    }
    var io = new IntersectionObserver(function (entries) {
      entries.forEach(function (entry) {
        if (entry.isIntersecting) { show(entry.target); io.unobserve(entry.target); }
      });
    }, { threshold: 0.3 });
    items.forEach(function (el) { io.observe(el); });
  }
  function show(el) {
    if (el.hasAttribute("data-ring")) {
      var v = Math.max(0, Math.min(100, parseFloat(el.getAttribute("data-ring")) || 0));
      requestAnimationFrame(function () { el.style.strokeDashoffset = String(100 - v); });
    }
    if (el.hasAttribute("data-count")) animateNumber(el);
  }
  document.addEventListener("DOMContentLoaded", function () {
    reveal(document);
    document.querySelectorAll(".toast").forEach(arm);
  });
  document.body.addEventListener("htmx:afterSwap", function (e) { reveal(e.target); });

  /* ---------- Behaviours that were inline handlers (the content security policy blocks onclick and onchange) ----------
   * data-autosubmit on a select or input sends its form when it changes; data-autosubmit-clear="go" empties that field of the form first.
   * data-print opens the print dialog. data-close-dialog closes the dialog the button sits in.
   * data-open-dialog="id" on an htmx button opens that dialog once the request has loaded its content. */
  document.addEventListener("change", function (e) {
    var el = e.target;
    if (!el.matches || !el.matches("[data-autosubmit]") || !el.form) return;
    var clear = el.getAttribute("data-autosubmit-clear");
    if (clear && el.form.elements[clear]) el.form.elements[clear].value = "";
    el.form.submit();
  });
  document.addEventListener("click", function (e) {
    if (e.target.closest("[data-print]")) { window.print(); return; }
    var close = e.target.closest("[data-close-dialog]");
    if (close && close.closest("dialog")) close.closest("dialog").close();
  });
  document.body.addEventListener("htmx:afterRequest", function (e) {
    var id = e.target && e.target.getAttribute ? e.target.getAttribute("data-open-dialog") : null;
    var dialog = id ? document.getElementById(id) : null;
    if (dialog && e.detail.successful && typeof dialog.showModal === "function") dialog.showModal();
  });

  /* ---------- A filter that changes the list tells a screen reader what it now shows (WCAG 4.1.3) ----------
   * The swapped list is replaced as a whole, so it cannot be a live region itself. Instead the page has one quiet live region (#fcb-live, in base.html)
   * and this says a short sentence in it: the text of an element marked data-announce in the new content, else the number of table rows or cards. */
  window.fcbAnnounce = function (text) {
    var live = document.getElementById("fcb-live");
    if (!live || !text) return;
    live.textContent = "";
    setTimeout(function () { live.textContent = text; }, 60);
  };
  function resultsSentence(target) {
    var marked = target.querySelector("[data-announce]");
    if (marked) return marked.textContent.replace(/\s+/g, " ").trim();
    var rows = target.querySelectorAll("tbody tr"), count = 0;
    rows.forEach(function (tr) { if (!tr.querySelector("td[colspan]")) count++; });
    if (rows.length) return count === 0 ? "No results" : count + (count === 1 ? " result" : " results");
    var cards = target.querySelectorAll(".people-grid > *");
    if (cards.length) return cards.length + (cards.length === 1 ? " person" : " people");
    return "Results updated";
  }
  document.body.addEventListener("htmx:afterSettle", function (e) {
    var source = e.detail && e.detail.requestConfig && e.detail.requestConfig.elt;
    if (source && source.closest && source.closest("form.filters")) window.fcbAnnounce(resultsSentence(e.detail.target || e.target));
  });

  /* ---------- A form that comes back with errors puts focus on the first wrong field ----------
   * So a keyboard user and a screen reader start at the problem, and the message (tied to the field with aria-describedby) is read out (WCAG 3.3.1, 3.3.3).
   * After an htmx swap it only does so when the swap took focus away, so it never pulls the cursor out of a field somebody is typing in. */
  function focusFirstError(root, onlyIfLost) {
    var bad = root.querySelector('[aria-invalid="true"]');
    if (!bad || typeof bad.focus !== "function") return;
    var dialog = bad.closest("dialog");
    if (dialog && !dialog.open) return;
    if (onlyIfLost && document.activeElement && document.activeElement !== document.body) return;
    bad.focus();
  }
  document.addEventListener("DOMContentLoaded", function () { focusFirstError(document, false); });
  /* A form sent from an address that still carries "#main" (the person used the skip link first) comes back with the browser scrolling to that target after load,
   * which drops focus on the page body. Once the page has loaded, put it back on the first wrong field if nothing holds it. */
  window.addEventListener("load", function () { if (!document.activeElement || document.activeElement === document.body) focusFirstError(document, false); });
  document.body.addEventListener("htmx:afterSettle", function (e) { if (e.target && e.target.querySelector) focusFirstError(e.target, true); });

  /* ---------- Cmd/Ctrl + K opens quick-find ---------- */
  document.addEventListener("keydown", function (e) {
    if ((e.metaKey || e.ctrlKey) && (e.key === "k" || e.key === "K")) {
      if (document.getElementById("finder")) {
        e.preventDefault();
        window.dispatchEvent(new CustomEvent("open-finder"));
      }
    }
  });

  /* ---------- Alpine components ---------- */
  document.addEventListener("alpine:init", function () {
    /* The portal shell. On a phone the sidebar is a drawer: opening it moves focus into it and makes the page behind it inert, Escape or the dark
     * layer closes it and gives focus back to the menu button (so a keyboard never wanders into a hidden menu or off the screen). */
    Alpine.data("shell", function () {
      return {
        navOpen: false,
        scrolled: false,
        init: function () {
          var self = this;
          var onScroll = function () { self.scrolled = window.scrollY > 4; };
          window.addEventListener("scroll", onScroll, { passive: true });
          window.addEventListener("resize", function () { if (self.navOpen && window.innerWidth > 900) self.closeNav(); });
          onScroll();
        },
        openNav: function () {
          var main = this.$root.querySelector(".main"), side = document.getElementById("sidebar");
          this.navOpen = true;
          if (main) main.inert = true;
          // A hidden drawer cannot take focus, and it is shown a frame or two after the click: try again on each frame until focus is inside it.
          var tries = 0;
          function focusFirst() {
            var first = side && side.querySelector("a[href], button");
            if (first) first.focus();
            if (side && !side.contains(document.activeElement) && ++tries < 12) requestAnimationFrame(focusFirst);
          }
          requestAnimationFrame(focusFirst);
        },
        closeNav: function () {
          if (!this.navOpen) return;
          var main = this.$root.querySelector(".main"), side = document.getElementById("sidebar");
          var hadFocus = side && side.contains(document.activeElement);
          this.navOpen = false;
          if (main) main.inert = false;
          if (hadFocus && this.$refs.menuButton) this.$refs.menuButton.focus();
        }
      };
    });

    /* Quick-find. Arrow keys choose a hit without moving focus out of the box, so the box says which hit is chosen (aria-activedescendant)
     * and says whether there are hits (aria-expanded). `$root` is the dialog: `$el` would be the element the handler sits on. */
    Alpine.data("finder", function () {
      return {
        index: -1,
        show: function () {
          this.$el.showModal();
          var input = this.$refs.input;
          setTimeout(function () { input.focus(); input.select(); }, 30);
        },
        close: function () { this.$root.close(); },
        reset: function () { this.sync(); },
        hits: function () { return Array.prototype.slice.call(this.$root.querySelectorAll(".finder__hit")); },
        sync: function () {
          var input = this.$refs.input, hits = this.hits();
          this.index = -1;
          hits.forEach(function (h, i) { h.id = "finder-hit-" + i; h.classList.remove("is-active"); h.setAttribute("aria-selected", "false"); });
          input.setAttribute("aria-expanded", hits.length ? "true" : "false");
          input.removeAttribute("aria-activedescendant");
        },
        move: function (step) {
          var hits = this.hits();
          if (!hits.length) return;
          this.index = (this.index + step + hits.length) % hits.length;
          hits.forEach(function (h, i) {
            h.classList.toggle("is-active", i === this.index);
            h.setAttribute("aria-selected", i === this.index ? "true" : "false");
          }, this);
          this.$refs.input.setAttribute("aria-activedescendant", hits[this.index].id);
          hits[this.index].scrollIntoView({ block: "nearest" });
        },
        go: function () {
          var hits = this.hits();
          var target = hits[this.index >= 0 ? this.index : 0];
          if (target) window.location.href = target.getAttribute("href");
        }
      };
    });
  });
})();
