"""Reports: gathers numbers and tables that other modules declare through the module contract
(`kpis`, `reports`, `programme_facts` in core/modules.py). This module imports no other feature
module, so switching a module off simply removes its numbers.

Who sees what (docs/security/permission-matrix.md): office staff see the office reports (counts and tables); the Dean sees everything,
including "Programmes at a glance" for every programme; a programme coordinator sees only the summary of the programmes they
coordinate, and never a named person; the super admin sees none of it. A report that names people declares its own `roles`, so it
reaches only people whose role already lets them see those people's records.
"""
import datetime
from decimal import Decimal

from core.modules import registry
from core.templatetags.core_tags import fulldate, shortdate


def is_nonzero(value):
    if isinstance(value, (int, float, Decimal)):
        return value != 0
    text = str(value).strip().rstrip("%")
    try:
        return float(text) != 0
    except ValueError:
        return False


def dashboard(request):
    """KPIs grouped under their headings, the ones that need attention, and the reports list."""
    kpis = registry.kpis_for(request)
    groups = {}
    for k in kpis:
        groups.setdefault(k.group, []).append(k)
    attention = [k for k in kpis if k.alert and is_nonzero(k.value)]
    reports = {}
    for r in registry.reports_for(request.user):
        reports.setdefault(r.group or "Other", []).append((r, can_download(request.user, r)))
    return {"groups": list(groups.items()), "attention": attention, "reports": sorted(reports.items())}


def find_report(user, key):
    return next((r for r in registry.reports_for(user) if r.key == key), None)


def can_download(user, report):
    """May this person download the report as Excel? A table of figures, yes, for office staff and the Dean. A table that names people (a
    `Report` with `named` left on) is a copy of their records that can be kept and forwarded, so only office staff, who own those records, may download it:
    the Dean reads it on the screen."""
    return bool(user and user.is_authenticated and (not report.named or user.has_role("office_staff")))


def display(value):
    """A cell as text for the screen (downloads keep the real values)."""
    if value is None or value == "":
        return "–"
    if isinstance(value, datetime.datetime):
        return f"{shortdate(value)}"
    if isinstance(value, datetime.date):
        return shortdate(value)
    if isinstance(value, (list, tuple)):
        return "; ".join(str(v) for v in value) or "–"
    if isinstance(value, Decimal):
        return f"{value:,.2f}".rstrip("0").rstrip(".")
    return str(value)


def filter_rows(rows, query):
    query = (query or "").strip().lower()
    if not query:
        return rows
    return [r for r in rows if any(query in display(v).lower() for v in r)]


def programme_table(programme_ids=None):
    """One row per programme: students, then every fact modules add. Missing facts show as blanks.

    `programme_ids` limits the table to those programmes (a programme coordinator's own); None means every programme (the Dean's).
    """
    from modules.academics.models import Programme
    from modules.people.models import Student

    rows, labels = [], ["Students"]
    programmes = Programme.objects.filter(is_active=True).exclude(level="ug").order_by("order")
    if programme_ids is not None:
        programmes = programmes.filter(pk__in=list(programme_ids))
    for programme in programmes:
        students = Student.objects.filter(programme=programme, status="active").count()
        facts = {"Students": {"value": students, "display": str(students), "tone": programme.colour}}
        for fact in registry.programme_facts(programme):
            facts[fact["label"]] = fact
            if fact["label"] not in labels:
                labels.append(fact["label"])
        rows.append({"programme": programme, "facts": facts})
    for row in rows:
        row["cells"] = [row["facts"].get(label) for label in labels]
    return labels, rows


def today_label():
    return fulldate(datetime.date.today())
