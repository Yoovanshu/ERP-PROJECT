/* FCB Digital Campus: Alpine components that need more than a one-line expression.
 *
 * The site uses the CSP build of Alpine (vendor/alpine-csp.min.js) so that the content security policy does not need 'unsafe-eval'.
 * That build reads attributes with its own small parser. It handles property reads, method calls with simple arguments, !, && and ||,
 * comparisons, ?:, + and assignment. It does NOT handle arrow functions, template strings, "if", several statements joined by ";",
 * or browser globals (window, document, navigator, setTimeout, JSON). Anything like that lives here, as a named component:
 *     <div x-data="copier"> ... <button @click="copy($event)" data-copy="text to copy"> ... </div>
 * The page-specific components stay next to their pages (modules/<name>/static/<name>/<name>.js).
 * Loaded before Alpine starts, so each component is registered in time. Plain ES2019 (Safari 14 and newer).
 */
document.addEventListener("alpine:init", function () {
  /* The public site's top bar: shadow once the page scrolls, and the phone menu. The phone menu covers the page, so while it is open the page behind it
     is made inert (Tab cannot reach it), focus moves into the menu, and Escape or its close button closes it and gives focus back to the menu button. */
  Alpine.data("publicNav", function () {
    var BEHIND = "body > .skip-link, body > .ribbon, body > main, body > footer, body > aside, .site-nav > .wrap";
    function behind(on) {
      document.querySelectorAll(BEHIND).forEach(function (el) { el.inert = on; });
    }
    return {
      scrolled: false,
      open: false,
      init: function () {
        var self = this;
        var onScroll = function () { self.scrolled = window.scrollY > 8; };
        window.addEventListener("scroll", onScroll, { passive: true });
        window.addEventListener("resize", function () { if (self.open && window.innerWidth > 900) self.closeMenu(); });
        onScroll();
      },
      openMenu: function () {
        var sheet = this.$root.querySelector(".site-sheet");
        this.open = true;
        behind(true);
        var tries = 0;
        function focusFirst() {  // the menu is shown a frame or two after the click, and a hidden menu cannot take focus
          var first = sheet && sheet.querySelector("a[href], button");
          if (first) first.focus();
          if (sheet && !sheet.contains(document.activeElement) && ++tries < 12) requestAnimationFrame(focusFirst);
        }
        requestAnimationFrame(focusFirst);
      },
      closeMenu: function () {
        if (!this.open) return;
        var sheet = this.$root.querySelector(".site-sheet");
        var hadFocus = sheet && sheet.contains(document.activeElement);
        this.open = false;
        behind(false);
        if (hadFocus && this.$refs.menuButton) this.$refs.menuButton.focus();
      }
    };
  });

  /* A drop-down menu in the top bar (notifications, account): x-data="menu", the button has x-ref="trigger" @click="toggle" :aria-expanded="open".
     Escape closes it and puts focus back on the button, also when focus had moved into the panel (so it is never lost to the page body). */
  Alpine.data("menu", function () {
    return {
      open: false,
      toggle: function () { this.open = !this.open; },
      close: function () { this.open = false; },
      escape: function () {
        if (!this.open) return;
        this.open = false;
        if (this.$refs.trigger) this.$refs.trigger.focus();
      }
    };
  });

  /* Approve, send back or reject: the buttons open a reason box and move the cursor into it. */
  Alpine.data("approvalActions", function () {
    return {
      mode: "",
      ask: function (kind) {
        var self = this;
        this.mode = kind;
        this.$nextTick(function () { self.$refs.reason.focus(); });
      }
    };
  });

  /* A "select all" box in a table header ticks every box named in data-select-all (default "records"). */
  Alpine.data("selectAll", function () {
    return {
      toggle: function (event) {
        var box = event.target, name = box.getAttribute("data-select-all") || "records";
        this.$root.querySelectorAll('input[name="' + name + '"]').forEach(function (other) { other.checked = box.checked; });
      }
    };
  });

  /* Copy text from a button: data-copy holds the text, data-copy-key (optional) says which button was pressed.
     `copied` holds the key for about two seconds, so a page can show "Copied" next to the right one. */
  Alpine.data("copier", function () {
    return {
      copied: "",
      copy: function (event) {
        var self = this, button = event.currentTarget;
        var text = button.getAttribute("data-copy") || "", key = button.getAttribute("data-copy-key") || "yes";
        var done = function () {
          self.copied = key;
          setTimeout(function () { self.copied = ""; }, 1800);
        };
        if (navigator.clipboard && navigator.clipboard.writeText) {
          navigator.clipboard.writeText(text).then(done, function () {});
          return;
        }
        var area = document.createElement("textarea");  // older browsers and plain-HTTP addresses have no clipboard API
        area.value = text;
        area.setAttribute("readonly", "");
        area.style.position = "fixed";
        area.style.opacity = "0";
        document.body.appendChild(area);
        area.select();
        try { if (document.execCommand("copy")) done(); } catch (e) { /* nothing to do: the person can select the text */ }
        area.remove();
      }
    };
  });

  /* Letter preview: scales the A4 page (842 px wide) to the width of the box it sits in. */
  Alpine.data("letterFit", function () {
    return {
      s: 0.66,
      init: function () {
        var self = this, box = this.$el;
        var fit = function () { self.s = Math.min(1, box.clientWidth / 842); };
        fit();
        if (window.ResizeObserver) new ResizeObserver(fit).observe(box);
      }
    };
  });

  /* A form whose other parts depend on a few answers: x-data="formState({ kind: 'drc' })".
     Put @change="track($event)" on the form. The names are the names of the form's own fields; a tick box gives true or false. */
  Alpine.data("formState", function (initial) {
    var state = Object.assign({}, initial || {});
    state.track = function (event) {
      var field = event.target, name = field.name;
      if (!name || !Object.prototype.hasOwnProperty.call(initial || {}, name)) return;
      this[name] = field.type === "checkbox" ? field.checked : field.value;
    };
    return state;
  });
});
