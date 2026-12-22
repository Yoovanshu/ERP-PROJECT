/* Profile form: conditional questions ("show only if") and the saved indicator.
   Loaded before Alpine starts (block module_scripts). */

/* Yes and No answers are radio buttons drawn as a switch: mark the chosen label (this was an inline onchange). */
document.addEventListener("change", function (event) {
  var radio = event.target;
  if (!radio.matches || !radio.matches(".pf-yesno input[type=radio]")) return;
  radio.closest(".pf-yesno").querySelectorAll("label").forEach(function (label) {
    label.classList.toggle("is-active", label.contains(radio));
  });
});

document.addEventListener("alpine:init", function () {
  Alpine.data("profileForm", function (answers) {
    return {
      answers: answers || {},
      record: function (key, event) {
        var el = event.target;
        if (el.type === "checkbox") {
          var box = el.closest("[data-key]");
          this.answers[key] = Array.prototype.map.call(box.querySelectorAll("input[type=checkbox]:checked"), function (i) { return i.value; });
        } else if (el.type !== "file") {
          this.answers[key] = el.value;
        }
      },
      show: function (key, equals) {
        var value = this.answers[key];
        if (Array.isArray(value)) return value.indexOf(equals) !== -1;
        return String(value || "") === String(equals || "");
      }
    };
  });
});
