/* Attendance register: tap a student to cycle present, absent, late. Everyone starts present.
   Loaded before Alpine starts (block module_scripts). */
document.addEventListener("alpine:init", function () {
  Alpine.data("register", function (initial) {
    return {
      marks: initial || {},
      order: ["present", "absent", "late"],
      cycle: function (id) {
        var i = this.order.indexOf(this.marks[id]);
        this.marks[id] = this.order[(i + 1) % this.order.length];
        if (navigator.vibrate) navigator.vibrate(8);
      },
      setAll: function (value) {
        var marks = this.marks;
        Object.keys(marks).forEach(function (k) { marks[k] = value; });
      },
      count: function (value) {
        var n = 0, marks = this.marks;
        Object.keys(marks).forEach(function (k) { if (marks[k] === value) n += 1; });
        return n;
      },
      label: function (value) {
        return { present: "Present", absent: "Absent", late: "Late" }[value] || "";
      },
      entries: function () {
        var marks = this.marks;
        return Object.keys(marks).map(function (k) { return [k, marks[k]]; });
      }
    };
  });
});
