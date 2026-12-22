/* FCB Digital Campus: media on public pages. Two small jobs. Both are extras: the page works without this file.
 *
 * 1. Click to load video. A YouTube or Vimeo video is first only a poster and a play button (a link to the video on its own site). When a visitor
 *    presses it, this script builds the player (an iframe on youtube-nocookie.com or player.vimeo.com) from the provider and id that the page holds.
 *    Nothing is requested from those companies before that. The content security policy allows exactly those two hosts for frames (core/security.py).
 *    The player is not started for the visitor: they press play inside it.
 *
 *      <div data-video-embed data-provider="youtube" data-video-id="..." data-video-title="..."><a data-video-play href="...">...</a></div>
 *
 * 2. The photo viewer. Each gallery (data-gallery) holds a grid of thumbnails that are links to the full pictures, and a native <dialog data-lightbox>.
 *    Click, Enter or Space on a thumbnail opens it. Left and Right arrows (or a swipe on a phone) move, Tab stays inside, Escape or the close button closes,
 *    and focus goes back to the thumbnail that opened it. The picture number, its description and its caption sit in an aria-live region, so they are read out.
 *    Pinch zoom is not blocked (the CSS says touch-action: pan-y pinch-zoom). With no <dialog> support the thumbnails stay plain links.
 *
 * No inline handlers and no inline script, as the content security policy requires. Works in Safari 14 and later, Chrome and Firefox.
 */
(function () {
  "use strict";

  /* ---------- 1. Click to load video ---------- */
  var PLAYERS = {
    youtube: { base: "https://www.youtube-nocookie.com/embed/", id: /^[A-Za-z0-9_-]{11}$/, query: "rel=0&playsinline=1" },
    vimeo: { base: "https://player.vimeo.com/video/", id: /^\d{6,12}$/, query: "dnt=1" }
  };
  var VIMEO_HASH = /^[A-Fa-f0-9]{6,24}$/;

  function playerAddress(box) {
    var player = PLAYERS[box.getAttribute("data-provider")];
    var id = box.getAttribute("data-video-id") || "";
    if (!player || !player.id.test(id)) return "";
    var hash = box.getAttribute("data-video-hash") || "";
    var query = player.query;
    if (hash && VIMEO_HASH.test(hash) && box.getAttribute("data-provider") === "vimeo") query = "h=" + hash + "&" + query;
    return player.base + id + "?" + query;
  }

  function loadVideo(box) {
    var address = playerAddress(box);
    var play = box.querySelector("[data-video-play]");
    if (!address || !play) return false;
    var frame = document.createElement("iframe");
    frame.src = address;
    frame.title = box.getAttribute("data-video-title") || "Video";
    frame.setAttribute("allow", "encrypted-media; fullscreen; picture-in-picture");
    frame.setAttribute("referrerpolicy", "strict-origin-when-cross-origin");
    play.parentNode.replaceChild(frame, play);
    box.classList.add("is-loaded");
    frame.focus();
    return true;
  }

  function startVideos() {
    document.querySelectorAll("[data-video-play]").forEach(function (link) { link.setAttribute("role", "button"); });
    document.addEventListener("click", function (event) {
      var link = event.target.closest ? event.target.closest("[data-video-play]") : null;
      if (!link || event.button || event.ctrlKey || event.metaKey || event.shiftKey) return;
      var box = link.closest("[data-video-embed]");
      if (box && loadVideo(box)) event.preventDefault();
    });
    document.addEventListener("keydown", function (event) {
      var link = event.target.closest ? event.target.closest("[data-video-play]") : null;
      if (link && (event.key === " " || event.key === "Spacebar")) { event.preventDefault(); link.click(); }
    });
  }

  /* ---------- 2. The photo viewer ---------- */
  function Viewer(root) {
    var dialog = root.querySelector("[data-lightbox]");
    var links = Array.prototype.slice.call(root.querySelectorAll(".photo-gallery__link"));
    if (!dialog || typeof dialog.showModal !== "function" || !links.length) return;
    var stage = dialog.querySelector("[data-lightbox-stage]");
    var image = document.createElement("img");  // made here, not in the page, so that no picture without an address is ever in the markup
    image.className = "lightbox__image";
    image.alt = "";
    image.decoding = "async";
    var count = dialog.querySelector("[data-lightbox-count]");
    var describe = dialog.querySelector("[data-lightbox-alt]");
    var caption = dialog.querySelector("[data-lightbox-caption]");
    var closeButton = dialog.querySelector("[data-lightbox-close]");
    var prev = dialog.querySelector("[data-lightbox-prev]");
    var next = dialog.querySelector("[data-lightbox-next]");
    stage.insertBefore(image, next);
    var index = 0;
    var opener = null;
    var touch = null;

    function show(i) {
      index = (i + links.length) % links.length;
      var link = links[index];
      var thumb = link.querySelector("img");
      image.src = link.getAttribute("href");
      image.alt = thumb ? thumb.alt : "";
      count.textContent = (index + 1) + " of " + links.length;
      if (describe) describe.textContent = image.alt;
      caption.textContent = link.getAttribute("data-caption") || "";
      [index + 1, index - 1].forEach(function (n) { new Image().src = links[(n + links.length) % links.length].getAttribute("href"); });
    }

    function open(i, from) {
      opener = from;
      show(i);
      prev.hidden = next.hidden = links.length < 2;
      document.documentElement.classList.add("lightbox-open");
      dialog.showModal();
      closeButton.focus();
    }

    function step(by) { if (links.length > 1) show(index + by); }

    function keepFocusInside(event) {
      var inside = [closeButton, prev, next].filter(function (button) { return !button.hidden; });
      var first = inside[0];
      var last = inside[inside.length - 1];
      if (event.shiftKey && document.activeElement === first) { event.preventDefault(); last.focus(); }
      else if (!event.shiftKey && document.activeElement === last) { event.preventDefault(); first.focus(); }
    }

    links.forEach(function (link, i) {
      link.setAttribute("role", "button");
      link.setAttribute("aria-haspopup", "dialog");
      link.addEventListener("click", function (event) {
        if (event.button || event.ctrlKey || event.metaKey || event.shiftKey) return;  // open in a new tab as usual
        event.preventDefault();
        open(i, link);
      });
      link.addEventListener("keydown", function (event) {
        if (event.key === " " || event.key === "Spacebar") { event.preventDefault(); open(i, link); }
      });
    });
    closeButton.addEventListener("click", function () { dialog.close(); });
    prev.addEventListener("click", function () { step(-1); });
    next.addEventListener("click", function () { step(1); });
    dialog.addEventListener("click", function (event) { if (event.target === dialog || event.target === stage) dialog.close(); });
    dialog.addEventListener("keydown", function (event) {
      if (event.key === "ArrowLeft") { event.preventDefault(); step(-1); }
      else if (event.key === "ArrowRight") { event.preventDefault(); step(1); }
      else if (event.key === "Tab") keepFocusInside(event);
    });
    dialog.addEventListener("close", function () {  // Escape, the close button or a tap outside: focus goes back to the thumbnail
      document.documentElement.classList.remove("lightbox-open");
      if (opener) opener.focus();
    });
    stage.addEventListener("touchstart", function (event) {
      var zoomed = window.visualViewport && window.visualViewport.scale > 1.05;  // a pinch-zoomed picture is panned, not swiped
      touch = event.touches.length === 1 && !zoomed ? { x: event.touches[0].clientX, y: event.touches[0].clientY } : null;
    }, { passive: true });
    stage.addEventListener("touchend", function (event) {
      if (!touch || !event.changedTouches.length) return;
      var dx = event.changedTouches[0].clientX - touch.x;
      var dy = event.changedTouches[0].clientY - touch.y;
      touch = null;
      if (Math.abs(dx) > 48 && Math.abs(dx) > Math.abs(dy) * 1.5) step(dx < 0 ? 1 : -1);
    }, { passive: true });
  }

  function start() {
    startVideos();
    document.querySelectorAll("[data-gallery]").forEach(Viewer);
  }

  if (document.readyState === "loading") document.addEventListener("DOMContentLoaded", start);
  else start();
})();
