"""What Attendance adds to Reports: shortages, registers not marked, same-day marking, and tables."""
from django.db.models import Count, Q
from django.urls import reverse

from core.modules import Kpi, Report


def _term():
    from modules.academics.models import Term

    return Term.current()


def _short(term, programme=None):
    """Shortage rows, kept for five minutes: the dashboard, the Dean's table and the office home share them."""
    from django.core.cache import cache

    from . import services

    key = f"reports:shortages:{term.pk if term else ''}:{programme.pk if programme else ''}"
    return cache.get_or_set(key, lambda: [{**r, "student_id": r["student"].pk} for r in services.shortages(term, programme=programme)], 300)


def kpis(request):
    from . import services

    term = _term()
    if term is None:
        return []
    short = _short(term)
    same_day = services.same_day_share(term)
    unmarked = services.unmarked_sessions(days=7).count()
    url = reverse("attendance:office")
    return [
        Kpi("Attendance", "Students short", len({r["student"].pk for r in short}), f"In {len(short)} subject{'s' if len(short) != 1 else ''}",
            "alert" if short else "neem", url, order=30, alert=True),
        Kpi("Attendance", "Registers not marked", unmarked, "Classes in the last 7 days", "marigold" if unmarked else "neem", url, order=31, alert=True),
        Kpi("Attendance", "Marked the same day", f"{same_day}%" if same_day is not None else "–", "Registers saved on the day of class", "sky", url, order=32),
    ]


def _shortage_rows(request):
    from . import services

    return [[r["student"].full_name, r["student"].programme.short_name, r["student"].batch.label, r["group"].offering.course.title,
             r["present"], r["held"], r["pct"]] for r in _short(_term())]


def reports():
    return [Report("attendance-shortages", "Attendance shortages", "Every student below the minimum in a subject this term, lowest first.",
                   ("Student", "Programme", "Batch", "Subject", "Present", "Held", "Percent"), _shortage_rows, "Attendance")]


def programme_facts(programme):
    from . import services
    from .models import AttendanceRecord

    term = _term()
    agg = AttendanceRecord.objects.filter(session__group__offering__term=term, student__programme=programme).aggregate(
        total=Count("id"), present=Count("id", filter=Q(status__in=AttendanceRecord.COUNTS_AS_PRESENT)))
    pct = round(agg["present"] * 100 / agg["total"]) if agg["total"] else None
    short = len({r["student_id"] for r in _short(term, programme)})
    return [{"label": "Attendance", "value": pct or 0, "display": f"{pct}%" if pct is not None else "–",
             "tone": "neem" if (pct or 0) >= 85 else "marigold"},
            {"label": "Students short", "value": short, "display": str(short), "tone": "alert" if short else "neem"}]
