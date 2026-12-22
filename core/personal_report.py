"""The data inventory as a Markdown page, written from the declarations of every module.

`scripts/dev/gen_docs.py` calls `inventory_markdown()`. Nothing here reads the database: the page lists what the code declares, so it can never say
something the code does not do. It shows the SHIPPED retention schedule, not the changes an office made in its settings.
"""
from collections import defaultdict

from . import personal_data
from .personal_engine import rule_parts
from .retention import SCHEDULE

WORDS = {  # what each rule does, in plain words
    "blank": "emptied", "null": "set to nothing", "hash": "replaced by a stand-in code", "scrub": "text replaced by the standard sentence",
    "filename": "file name replaced by file and its extension",
}


def _cell(text):
    return str(text).replace("|", "/").replace("\n", " ").strip()


def _anonymise_cell(item):
    """What happens to each field, grouped by rule, one group per line."""
    groups = defaultdict(list)
    for name in item.fields:
        groups[item.anonymise.get(name, "keep")].append(f"`{name}`")
    lines = []
    for rule, names in groups.items():
        kind, argument = rule_parts(rule)
        if kind == "keep":
            lines.append(f"kept ({argument}): {', '.join(names)}")
        elif kind == "placeholder":
            lines.append(f"replaced by \"{argument or 'Removed'}\": {', '.join(names)}")
        else:
            lines.append(f"{WORDS[kind]}: {', '.join(names)}")
    return "<br>".join(lines)


def _period(key):
    return f"{SCHEDULE[key].period} (`{key}`)"


def inventory_markdown():
    """The whole page as text (without the generated-page note, which `gen_docs.py` adds)."""
    lines = [
        "# Personal data inventory\n",
        "What personal data FCB Digital Campus holds, why, who sees it, how long it is kept and what happens to it when a person is anonymised "
        "(DPDP Act 2023). Written from `personal_data()` in each module's `personal.py` and from the schedule in `core/retention.py`. "
        "Anonymising never deletes a row. Fields marked \"kept\" stay on purpose, with the reason. Every period is a proposal that the university "
        "must confirm. The audit log is not in the tables below: it is left as it is (see \"Left as it is on purpose\").\n",
        "## Retention schedule\n",
        "| Rule | What it covers | Kept | Legal note | To confirm |", "|---|---|---|---|---|",
    ]
    lines += [f"| `{rule.key}` | {_cell(rule.description)} | {_cell(rule.period)} | {_cell(rule.legal_note)} | To confirm: {_cell(rule.confirm)} |"
              for rule in SCHEDULE.values()]
    notes = []
    by_module = defaultdict(list)
    for module, item in personal_data.declarations():
        by_module[module].append(item)
    for module, items in by_module.items():
        lines += ["", f"## {module.title} (`{module.key}`)\n",
                  "| Table | Fields | Category | Purpose | Who sees it | Kept | When a person is anonymised |", "|---|---|---|---|---|---|---|"]
        for item in items:
            fields = ", ".join(f"`{name}`" for name in item.fields)
            lines.append(f"| `{item.model}` | {fields} | {item.category} | {_cell(item.purpose)} | {_cell(item.who_sees)} | {_period(item.retention)} | "
                         f"{_cell(_anonymise_cell(item))} |")
            if item.note:
                notes.append(f"- `{item.model}` ({', '.join(item.fields)}): {item.note}")
    lines += ["", "## Left as it is on purpose\n",
              "Tables and links that point at a person, or have a column that looks personal, and are NOT declared above. Each has its reason. "
              "A test fails for any other one.\n", "| Module | Table or column | Reason |", "|---|---|---|"]
    for key, (module_key, reason) in sorted(personal_data.exemptions().items(), key=lambda pair: (pair[1][0], pair[0])):
        lines.append(f"| `{module_key}` | `{key}` | {_cell(reason)} |")
    lines += ["", "## To confirm by the university\n",
              "Notes on single tables. The periods above carry their own \"To confirm\" line.\n"] + notes
    return "\n".join(lines)
