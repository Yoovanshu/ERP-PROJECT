/* Elective ranking: tap an option to add it to your list, reorder with the arrows.
   Loaded before Alpine starts (block module_scripts). The page hands the component its data: the options and the saved order sit in two
   JSON blocks (elective-options, elective-chosen), and the limits and whether the window is open are data-* attributes on the form. */
document.addEventListener("alpine:init", function () {
  Alpine.data("ranker", function () {
    return {
      options: [],
      chosen: [],
      min: 0,
      max: 0,
      locked: true,
      init: function () {
        var form = this.$el;
        this.options = JSON.parse(document.getElementById("elective-options").textContent) || [];
        this.chosen = (JSON.parse(document.getElementById("elective-chosen").textContent) || []).slice();
        this.min = parseInt(form.getAttribute("data-min"), 10) || 0;
        this.max = parseInt(form.getAttribute("data-max"), 10) || 0;
        this.locked = form.getAttribute("data-open") !== "true";
      },
      byId: function (id) { return this.options.find(function (o) { return o.id === id; }) || {}; },
      place: function (id) { return this.chosen.indexOf(id) + 1; },
      toggle: function (id) {
        var i = this.chosen.indexOf(id);
        if (i >= 0) { this.chosen.splice(i, 1); return; }
        if (this.chosen.length < this.max) this.chosen.push(id);
      },
      move: function (i, step) {
        var j = i + step;
        if (j < 0 || j >= this.chosen.length) return;
        var item = this.chosen[i];
        this.chosen.splice(i, 1);
        this.chosen.splice(j, 0, item);
      },
      get ready() { return this.chosen.length >= this.min && this.chosen.length <= this.max; },
      get full() { return this.chosen.length >= this.max; }
    };
  });
});
