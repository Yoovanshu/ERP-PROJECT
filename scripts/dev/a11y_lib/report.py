"""Collect the result of each check and print it as a table per page (Markdown, so it can be pasted into the statement)."""
PASS, FAIL, NOTE, KNOWN = "pass", "FAIL", "note", "known"
LABELS = {PASS: "Pass", FAIL: "FAIL", NOTE: "Note", KNOWN: "Known gap"}


class Report:
    """The rows for one page: (group, check, status, detail). FAIL rows make the script exit with 1; NOTE and KNOWN rows do not."""

    def __init__(self, title, path, who, width):
        self.title, self.path, self.who, self.width = title, path, who, width
        self.rows = []

    def add(self, group, check, status, detail=""):
        self.rows.append({"group": group, "check": check, "status": status, "detail": str(detail)})

    def ok(self, group, check, passed, detail_pass="", detail_fail="", on_fail=FAIL):
        """Add a pass, or `on_fail` (FAIL by default) with the explanation."""
        self.add(group, check, PASS if passed else on_fail, detail_pass if passed else detail_fail)
        return passed

    def failures(self):
        return [row for row in self.rows if row["status"] == FAIL]

    def counts(self):
        counts = {PASS: 0, FAIL: 0, NOTE: 0, KNOWN: 0}
        for row in self.rows:
            counts[row["status"]] += 1
        return counts

    def markdown(self):
        who = self.who or "a visitor"
        lines = [f"### {self.title} ({self.path}, {who}, {self.width} px)", "", "| Group | Check | Result | What was found |", "|---|---|---|---|"]
        for row in self.rows:
            detail = row["detail"].replace("|", "/").replace("\n", " ")
            lines.append(f"| {row['group']} | {row['check']} | {LABELS[row['status']]} | {detail} |")
        counts = self.counts()
        lines.append("")
        lines.append(f"{counts[PASS]} pass, {counts[FAIL]} fail, {counts[NOTE]} notes, {counts[KNOWN]} known gaps.")
        return "\n".join(lines)
