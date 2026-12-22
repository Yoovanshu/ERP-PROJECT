/* FCB Digital Campus: the warning before a sign-out for silence (WCAG 2.2.1, Timing Adjustable).
 *
 * The page carries the dialog #session-warning (ui/components/session_warning.html) only for a signed-in person. Its data attributes hold what the
 * SERVER worked out when the page was made: the seconds left before the server signs this person out (the smaller of the silence limit and the fixed
 * total time), and which of the two that is. This script only counts down from there and shows the dialog a few minutes (data-warn, default 2) before.
 *   - "Stay signed in" POSTs to data-extend-url (core/views_session.py). The server restarts the silence clock and answers with the new seconds left;
 *     it never extends the fixed total time. If the total time is what ends the session, there is nothing to extend and the dialog only says so.
 *   - "Sign out now" is the ordinary sign-out form.
 *   - When the time is up the dialog says so and offers the sign-in page. The server has the last word: it signs the person out on their next request.
 * Other tabs of the same sign-in share the newest deadline through localStorage, so a tab left in the background does not warn too early.
 * The dialog takes focus when it opens (on "Stay signed in"), Tab stays inside it, Escape closes it, and focus goes back to where it was.
 * No inline script, no eval: this file is loaded by ui/base.html. Plain ES2019 (Safari 14 and newer).
 */
(function () {
  "use strict";
  var dialog = document.getElementById("session-warning");
  if (!dialog || typeof dialog.showModal !== "function") return;

  var STORE = "fcb-session-deadline";
  var warnMs = (parseInt(dialog.getAttribute("data-warn"), 10) || 120) * 1000;
  var session = dialog.getAttribute("data-session") || "";
  var endsBy = dialog.getAttribute("data-ends-by") || "idle";
  var deadline = Date.now() + (parseFloat(dialog.getAttribute("data-left")) || 0) * 1000;
  var stay = dialog.querySelector("[data-stay]"), closeButton = dialog.querySelector("[data-close]"), signIn = dialog.querySelector("[data-sign-in]");
  var errorBox = dialog.querySelector("[data-error]");
  var showTimer = null, tickTimer = null, opener = null, ended = false, closingForExtend = false;

  function show(name) {
    ["idle", "absolute", "ended"].forEach(function (key) {
      var part = dialog.querySelector('[data-when="' + key + '"]');
      if (part) part.hidden = key !== name;
    });
  }
  function words(ms) {
    var seconds = Math.max(0, Math.ceil(ms / 1000)), minutes = Math.floor(seconds / 60), rest = seconds % 60;
    if (minutes >= 1) return minutes + (minutes === 1 ? " minute" : " minutes") + (rest ? " " + rest + (rest === 1 ? " second" : " seconds") : "");
    return seconds + (seconds === 1 ? " second" : " seconds");
  }
  function remember() {
    try { localStorage.setItem(STORE, JSON.stringify({ session: session, deadline: deadline, by: endsBy })); } catch (e) { /* storage blocked: the tabs just do not share */ }
  }

  function finish() {
    ended = true;
    clearInterval(tickTimer);
    show("ended");
    stay.hidden = true;
    closeButton.hidden = true;
    errorBox.hidden = true;
    signIn.hidden = false;
    signIn.setAttribute("href", signIn.getAttribute("href").split("?")[0] + "?next=" + encodeURIComponent(window.location.pathname + window.location.search));
    if (!dialog.open) { try { dialog.showModal(); } catch (e) { return; } }
    signIn.focus();
  }

  function tick() {
    var left = deadline - Date.now();
    if (left <= 0) { finish(); return; }
    dialog.querySelectorAll("[data-countdown]").forEach(function (el) { el.textContent = words(left); });
  }

  function open() {
    if (dialog.open || ended) return;
    opener = document.activeElement && document.activeElement !== document.body ? document.activeElement : null;
    show(endsBy === "absolute" ? "absolute" : "idle");
    stay.hidden = endsBy === "absolute";
    closeButton.hidden = endsBy !== "absolute";
    errorBox.hidden = true;
    stay.disabled = false;
    tick();
    if (ended) return;
    try { dialog.showModal(); } catch (e) { return; }
    (stay.hidden ? closeButton : stay).focus();
    clearInterval(tickTimer);
    tickTimer = setInterval(tick, 1000);
  }

  /* The warning time: now if it has come, else a timer for it. A timer can run late after a laptop sleeps, so it is re-checked when the tab is shown. */
  function schedule() {
    clearTimeout(showTimer);
    if (dialog.open || ended) return;
    var wait = deadline - Date.now() - warnMs;
    if (wait <= 0) { open(); return; }
    showTimer = setTimeout(open, Math.min(wait, 2147483000));
  }

  /* Dismissed without pressing "Stay signed in": remind once more 30 seconds before the end, and at the end say that it is over. */
  function remind() {
    clearTimeout(showTimer);
    var wait = deadline - Date.now() - 30000;
    showTimer = setTimeout(open, wait > 0 ? wait : Math.max(0, deadline - Date.now()));
  }

  function extend() {
    var token = dialog.querySelector("input[name=csrfmiddlewaretoken]");
    stay.disabled = true;
    errorBox.hidden = true;
    fetch(dialog.getAttribute("data-extend-url"), {
      method: "POST", credentials: "same-origin",
      headers: { "X-CSRFToken": token ? token.value : "", "Accept": "application/json" }
    }).then(function (response) {
      var json = (response.headers.get("content-type") || "").indexOf("json") >= 0;
      if (response.ok && json) return response.json();
      throw new Error(response.status === 429 ? "busy" : "gone");  // a sign-in page where JSON should be means the session is already over
    }).then(function (data) {
      deadline = Date.now() + data.left * 1000;
      endsBy = data.ends_by;
      remember();
      clearInterval(tickTimer);
      closingForExtend = true;
      dialog.close();
      if (window.fcbAnnounce) window.fcbAnnounce("You will stay signed in.");
      if (opener && document.contains(opener)) opener.focus();
      schedule();
    }).catch(function (error) {
      stay.disabled = false;
      if (error && error.message === "gone") { finish(); return; }
      errorBox.hidden = false;
    });
  }

  stay.addEventListener("click", extend);
  closeButton.addEventListener("click", function () { dialog.close(); });
  dialog.addEventListener("cancel", function (event) { if (ended) event.preventDefault(); });
  dialog.addEventListener("close", function () {
    clearInterval(tickTimer);
    if (closingForExtend) { closingForExtend = false; return; }
    if (ended) return;
    if (opener && document.contains(opener)) opener.focus();
    remind();
  });
  document.addEventListener("visibilitychange", function () { if (!document.hidden) schedule(); });

  /* Several tabs of one sign-in: the newest deadline wins, and an extension in one tab closes the warning in the others. */
  window.addEventListener("storage", function (event) {
    if (event.key !== STORE || !event.newValue) return;
    var other;
    try { other = JSON.parse(event.newValue); } catch (e) { return; }
    if (String(other.session) !== session || other.deadline <= deadline) return;
    deadline = other.deadline;
    endsBy = other.by;
    if (dialog.open && !ended) { closingForExtend = true; dialog.close(); }
    schedule();
  });
  remember();  // this page was made by the server just now, so its figure is the freshest there is: tell the other tabs
  schedule();
})();
