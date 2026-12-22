"""What the system holds about a person, in plain words (My data), and the erasure plan the officer reads (a dry run that changes nothing).

Both are written from the declarations of every module (core/personal_data.py), so they can only say what the code declares. They show kinds of data,
the columns' plain names and counts of rows. They never show what a record says.

    held_by(user)         [{"category", "title", "items": [...]}] for My data: only the tables the person has rows in
    erasure_plan(user)    what anonymising the person would replace and what it would keep, with the reasons, table by table
"""
from collections import defaultdict

from core import personal_data
from core.personal_engine import model_of, person_rows, rule_parts
from core.personal_report import WORDS
from core.retention import rules as retention_rules

CATEGORIES = [  # (key, heading in plain words), in the order My data shows them
    ("identity", "Who you are"), ("contact", "How to reach you"), ("academic", "Your studies"), ("attendance", "Attendance and leave"),
    ("financial", "Fees and payments"), ("sensitive", "Restricted answers"), ("grievance", "Complaints you raised"), ("research", "Research"),
    ("media", "Photographs and signatures"), ("communication", "Messages and requests"), ("account", "Your account and sign-in"), ("location", "Places"),
]
HEADINGS = dict(CATEGORIES)


def _name(label, column):
    """The plain name of a column: its label with a capital letter ("Date of birth")."""
    text = str(model_of(label)._meta.get_field(column).verbose_name)
    return text[:1].upper() + text[1:]


def _table_name(label):
    text = str(model_of(label)._meta.verbose_name_plural)
    return text[:1].upper() + text[1:]


def held_by(user):
    """What the system holds about `user`, grouped by category: [{"category", "title", "items"}] with the empty groups left out.

    An item is {"table", "module", "fields", "rows", "why", "who", "kept"}: the kind of record, the columns, how many rows, why it is held, who sees it and for
    how long. A table with no row for this person is left out. One table declared twice is one item."""
    schedule = retention_rules()
    merged = {}
    for module, item in personal_data.declarations():
        rows = person_rows(item, user).count()
        if not rows:
            continue
        entry = merged.setdefault((item.category, item.model), {"table": _table_name(item.model), "module": module.title, "fields": [], "rows": 0,
                                                                 "why": item.purpose, "who": item.who_sees, "kept": schedule[item.retention].period})
        entry["rows"] = max(entry["rows"], rows)
        entry["fields"] += [_name(item.model, name) for name in item.fields if _name(item.model, name) not in entry["fields"]]
    grouped = defaultdict(list)
    for (category, _), entry in merged.items():
        grouped[category].append(entry)
    return [{"category": key, "title": title, "items": sorted(grouped[key], key=lambda e: e["table"])} for key, title in CATEGORIES if grouped.get(key)]


def _action(rule):
    kind, argument = rule_parts(rule)
    if kind == "placeholder":
        return f"replaced by \"{argument or 'Removed'}\""
    return WORDS[kind]


def erasure_plan(user):
    """The erasure plan for one person: what anonymising them would do, table by table, with no record content. Changes nothing.

    Returns {"done": True when the account is already anonymised, "items": [{"module", "table", "category", "rows", "replaced": [(column, what happens)],
    "kept": [(column, reason)]}], "tables": n, "rows": n, "restricted": True when restricted answers are included, "phd": True when a PhD record is}.
    A column that points at a private file is also sealed (moved to the sealed folder), whatever its rule."""
    items, restricted, phd = {}, False, False
    for module, item in personal_data.declarations():
        rows = person_rows(item, user).count()
        if not rows:
            continue
        entry = items.setdefault(item.model, {"module": module.title, "table": _table_name(item.model), "category": HEADINGS.get(item.category, item.category),
                                              "rows": 0, "replaced": [], "kept": []})
        entry["rows"] = max(entry["rows"], rows)
        for name in item.fields:
            rule = item.anonymise.get(name, "keep")
            if rule_parts(rule)[0] == "keep":
                entry["kept"].append((_name(item.model, name), rule_parts(rule)[1]))
            else:
                entry["replaced"].append((_name(item.model, name), _action(rule)))
        restricted = restricted or item.category == "sensitive"
        phd = phd or module.key == "phd"
    listed = sorted(items.values(), key=lambda e: (e["module"], e["table"]))
    return {"done": personal_data.is_anonymised(user), "items": listed, "tables": len(listed), "rows": sum(e["rows"] for e in listed),
            "restricted": restricted, "phd": phd}
