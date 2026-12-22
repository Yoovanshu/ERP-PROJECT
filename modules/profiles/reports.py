"""What the Profile Builder adds to Reports: how many profiles are verified, per section and programme."""
from django.urls import reverse

from core.modules import Kpi, Report


def _counts(students):
    from django.db.models import Count

    from .models import FormResponse

    return dict(FormResponse.objects.filter(student__in=students).values_list("status").annotate(n=Count("id")))


def kpis(request):
    from modules.people.models import Student

    students = Student.objects.filter(status="active")
    total = students.count()
    counts = _counts(students)
    verified = counts.get("verified", 0)
    url = reverse("profiles:verification")
    return [
        Kpi("Profiles", "Verified", f"{round(verified * 100 / total) if total else 0}%", f"{verified} of {total} students", "neem", url, order=40),
        Kpi("Profiles", "Waiting for a check", counts.get("submitted", 0), "Submitted, not verified yet", "sky", url, order=41, alert=True),
    ]


def _section_rows(request):
    from .selectors import completion_by_section

    return [[str(r["section"]), r["total"], r["not_started"], r["draft"], r["submitted"], r["needs_correction"], r["verified"],
             round(r["verified"] * 100 / r["total"]) if r["total"] else 0] for r in completion_by_section()]


def reports():
    return [Report("profile-completion", "Profile completion by section", "Where every class stands with the student profile form.",
                   ("Section", "Students", "Not started", "Draft", "Submitted", "Needs correction", "Verified", "Verified %"), _section_rows, "Profiles", named=False)]


def programme_facts(programme):
    from modules.people.models import Student

    students = Student.objects.filter(status="active", programme=programme)
    total = students.count()
    pct = round(_counts(students).get("verified", 0) * 100 / total) if total else 0
    return [{"label": "Profiles verified", "value": pct, "display": f"{pct}%", "tone": "neem" if pct >= 60 else "marigold"}]
