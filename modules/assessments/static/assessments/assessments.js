/* Marks grid: paste rows from Excel. If the first column is a roll number, rows are matched by it;
   otherwise they fill the grid top to bottom. "AB" means absent. Loaded before Alpine starts. */
document.addEventListener("alpine:init", function () {
  Alpine.data("marksGrid", function () {
    return {
      pasting: false,
      text: "",
      filled: 0,
      fill: function () {
        var rows = this.$root.querySelectorAll("tbody tr[data-roll]");
        var byRoll = {};
        rows.forEach(function (tr) { byRoll[tr.getAttribute("data-roll")] = tr; });
        var lines = this.text.replace(/\r/g, "").split("\n").filter(function (l) { return l.trim() !== ""; });
        var filled = 0;
        lines.forEach(function (line, index) {
          var cells = line.split("\t");
          var tr = byRoll[cells[0].trim()];
          if (tr) { cells = cells.slice(1); } else { tr = rows[index]; }
          if (!tr) return;
          if (cells.length && isNaN(parseFloat(cells[0])) && !/^ab$/i.test(cells[0].trim()) && cells[0].trim() !== "") cells = cells.slice(1); // skip a name column
          var inputs = tr.querySelectorAll("input[data-mark]");
          cells.forEach(function (value, i) {
            if (inputs[i] && !inputs[i].disabled) { inputs[i].value = value.trim(); inputs[i].classList.add("flash-in"); filled += 1; }
          });
        });
        this.filled = filled;
        this.pasting = false;
        this.text = "";
      }
    };
  });
});
