/* FCB Digital Campus: scroll-driven motion for the public site.
 *
 * A "scene" is a tall section with a sticky stage inside. As the visitor scrolls
 * through it, this script writes the scene's progress (0 to 1) into the CSS
 * variable --p. CSS does the rest, so each effect is a few lines of calc().
 *
 *   <section data-scene style="height: 260vh">
 *     <div class="stage">                 position: sticky; top: 0; height: 100vh
 *       <h1 data-range="0 0.5">...</h1>   gets --t from 0 to 1 while --p goes 0 to 0.5
 *     </div>
 *   </section>
 *
 *   data-words      split text into words that light up one by one with progress
 *   data-hscroll    horizontal track moved by progress (sets --dist in pixels)
 *   .reveal         fades in once when it enters the viewport
 *
 * Works in Safari 14+, Chrome and Firefox. People who ask for reduced motion get
 * the finished state straight away (html.no-motion).
 */
(function () {
  "use strict";
  var root = document.documentElement;
  var reduce = window.matchMedia && window.matchMedia("(prefers-reduced-motion: reduce)").matches;
  if (reduce) root.classList.add("no-motion");

  function clamp(v) { return v < 0 ? 0 : v > 1 ? 1 : v; }

  /* ---------- A way to pause moving content (WCAG 2.2.2) ----------
   * Things that start by themselves and never stop (the faculty and recruiter marquees, the pulsing "live" dot, the scroll hint, the grievance
   * page art) need a control to pause them. The footer has one button, [data-motion-toggle], hidden until something is really moving. It adds
   * html.motion-paused (public.css freezes every animation) and remembers the choice in this browser. With reduced motion nothing moves by itself. */
  function setupPause() {
    var button = document.querySelector("[data-motion-toggle]");
    if (!button || reduce) return;
    function apply(paused) {
      root.classList.toggle("motion-paused", paused);
      button.setAttribute("aria-pressed", paused ? "true" : "false");
    }
    function movingNow() {
      return (document.getAnimations ? document.getAnimations() : []).some(function (a) {
        var t = a.playState === "running" && a.effect && a.effect.getComputedTiming();
        return t && (t.iterations === Infinity || t.duration > 5000);
      });
    }
    var saved = null;
    try { saved = localStorage.getItem("fcb-motion"); } catch (e) { /* storage blocked: it is only a memory of the choice */ }
    if (saved === "paused") apply(true);
    button.addEventListener("click", function () {
      var paused = !root.classList.contains("motion-paused");
      apply(paused);
      try { localStorage.setItem("fcb-motion", paused ? "paused" : "playing"); } catch (e) { /* the choice lasts for this page only */ }
    });
    window.addEventListener("load", function () {
      setTimeout(function () { if (root.classList.contains("motion-paused") || movingNow()) button.hidden = false; }, 400);
    });
  }

  function splitWords(el) {
    if (el.dataset.split === "done") return;
    var words = el.textContent.trim().split(/\s+/);
    el.textContent = "";
    words.forEach(function (w, i) {
      var span = document.createElement("span");
      span.className = "w";
      span.textContent = w;
      span.style.setProperty("--i", i);
      el.appendChild(span);
      if (i < words.length - 1) el.appendChild(document.createTextNode(" "));
    });
    el.style.setProperty("--n", words.length);
    el.dataset.split = "done";
  }

  function init() {
    setupPause();
    var scenes = Array.prototype.slice.call(document.querySelectorAll("[data-scene]"));
    var reveals = document.querySelectorAll(".reveal");
    document.querySelectorAll("[data-words]").forEach(splitWords);

    if ("IntersectionObserver" in window && !reduce) {
      var io = new IntersectionObserver(function (entries) {
        entries.forEach(function (e) {
          if (e.isIntersecting) { e.target.classList.add("is-in"); io.unobserve(e.target); }
        });
      }, { threshold: 0.15, rootMargin: "0px 0px -8% 0px" });
      reveals.forEach(function (el) { io.observe(el); });
    } else {
      reveals.forEach(function (el) { el.classList.add("is-in"); });
    }

    if (!scenes.length) return;

    var items = scenes.map(function (scene) {
      return {
        el: scene,
        ranges: Array.prototype.slice.call(scene.querySelectorAll("[data-range]")).map(function (el) {
          var parts = el.getAttribute("data-range").split(/\s+/).map(parseFloat);
          return { el: el, a: parts[0] || 0, b: parts[1] || 1 };
        }),
        words: Array.prototype.slice.call(scene.querySelectorAll("[data-words]")),
        tracks: Array.prototype.slice.call(scene.querySelectorAll("[data-hscroll]")),
        last: -1
      };
    });

    function measure() {
      items.forEach(function (item) {
        item.tracks.forEach(function (track) {
          var parent = track.parentElement;
          var pad = parseFloat(window.getComputedStyle(parent).paddingLeft) || 0;
          var dist = Math.max(0, track.scrollWidth + pad * 2 - parent.clientWidth);
          track.style.setProperty("--dist", dist + "px");
        });
        item.last = -1;
      });
    }

    function update() {
      var vh = window.innerHeight;
      items.forEach(function (item) {
        var rect = item.el.getBoundingClientRect();
        var span = rect.height - vh;
        var p = reduce ? 1 : clamp(span > 0 ? -rect.top / span : (rect.top < vh ? 1 : 0));
        // Skip scenes far off screen, and frames where nothing moved. With reduced motion every scene is set to its end state at once, so nothing
        // changes later as the page is scrolled (the decorative petals used to jump when their scene came near).
        if (!reduce && (rect.bottom < -vh || rect.top > vh * 2)) return;
        if (Math.abs(p - item.last) < 0.0005) return;
        item.last = p;
        item.el.style.setProperty("--p", p.toFixed(4));
        item.ranges.forEach(function (r) {
          r.el.style.setProperty("--t", clamp((p - r.a) / (r.b - r.a || 1)).toFixed(4));
        });
        item.words.forEach(function (el) {
          var a = parseFloat(el.getAttribute("data-from") || "0.1");
          var b = parseFloat(el.getAttribute("data-to") || "0.8");
          el.style.setProperty("--lit", clamp((p - a) / (b - a)).toFixed(4));
        });
      });
    }

    var queued = false;
    function onScroll() {
      if (queued) return;
      queued = true;
      requestAnimationFrame(function () { queued = false; update(); });
    }
    measure();
    update();
    window.addEventListener("scroll", onScroll, { passive: true });
    window.addEventListener("resize", function () { measure(); update(); });
    window.addEventListener("load", function () { measure(); update(); });
    if (document.fonts && document.fonts.ready) document.fonts.ready.then(function () { measure(); update(); });
  }

  if (document.readyState === "loading") document.addEventListener("DOMContentLoaded", init);
  else init();
})();
