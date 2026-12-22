"""Read-only timetable queries: whose classes, which week, laid out as a grid."""
import datetime

from django.db.models import Q
from django.utils import timezone

from modules.academics.models import TeachingGroup, current_assignment_q

from .models import WEEKDAYS, ClassSession, Period, TimetableEntry

SHOWN = ["scheduled", "conducted", "extra", "cancelled", "rescheduled"]


def monday_of(day):
    return day - datetime.timedelta(days=day.isoweekday() - 1)


def groups_for_student(student, term=None):
    rows = TeachingGroup.objects.filter(Q(sections=student.section_id) | Q(memberships__student=student)) if student.section_id \
        else TeachingGroup.objects.filter(memberships__student=student)
    if term is not None:
        rows = rows.filter(offering__term=term)
    return rows.distinct()


def sessions_for_student(student, start, end):
    return (ClassSession.objects.filter(group__in=groups_for_student(student), date__gte=start, date__lte=end, status__in=SHOWN)
            .select_related("group__offering__course", "group__offering__programme", "venue").prefetch_related("faculty", "group__sections__batch__programme")
            .order_by("starts_at"))


def sessions_for_faculty(faculty, start, end):
    return (ClassSession.objects.filter(Q(faculty=faculty) | (Q(group__assignments__faculty=faculty) & current_assignment_q("group__assignments__")), date__gte=start, date__lte=end, status__in=SHOWN)
            .select_related("group__offering__course", "group__offering__programme", "venue").prefetch_related("faculty", "group__sections__batch__programme")
            .distinct().order_by("starts_at"))


def sessions_for_section(section, start, end):
    return (ClassSession.objects.filter(Q(group__sections=section), date__gte=start, date__lte=end, status__in=SHOWN)
            .select_related("group__offering__course", "group__offering__programme", "venue").prefetch_related("faculty")
            .distinct().order_by("starts_at"))


def sessions_for_venue(venue, start, end):
    return (ClassSession.objects.filter(venue=venue, date__gte=start, date__lte=end, status__in=["scheduled", "conducted", "extra"])
            .select_related("group__offering__course", "group__offering__programme", "venue").prefetch_related("faculty").order_by("starts_at"))


def _period_for(moment, periods):
    local = timezone.localtime(moment).time()
    best = periods[0]
    for period in periods:
        if period.starts_at <= local:
            best = period
    return best


def week_matrix(sessions, monday, include_saturday=True):
    """{"days": [date...], "rows": [{"period": p, "cells": [[session...] per day]}]} for a week grid."""
    periods = list(Period.objects.order_by("order"))
    days = [monday + datetime.timedelta(days=i) for i in range(6 if include_saturday else 5)]
    index = {d: i for i, d in enumerate(days)}
    rows = [{"period": p, "cells": [[] for _ in days]} for p in periods]
    if not periods:
        return {"days": days, "rows": [], "today": timezone.localdate()}
    lookup = {p.id: r for p, r in zip(periods, rows)}
    for session in sessions:
        if session.date in index:
            lookup[_period_for(session.starts_at, periods).id]["cells"][index[session.date]].append(session)
    return {"days": days, "rows": rows, "today": timezone.localdate()}


def entry_matrix(version, entries):
    periods = list(Period.objects.order_by("order"))
    rows = [{"period": p, "cells": [[] for _ in WEEKDAYS]} for p in periods]
    lookup = {p.id: r for p, r in zip(periods, rows)}
    for entry in entries:
        if entry.period_id in lookup:
            lookup[entry.period_id]["cells"][entry.weekday - 1].append(entry)
    return {"days": WEEKDAYS, "rows": rows}


def today_rows(sessions):
    """Rows for the .today list: each session with a state (now, past, next, cancelled)."""
    now = timezone.now()
    rows, next_marked = [], False
    for s in sessions:
        if s.status in ("cancelled", "rescheduled"):
            state = "cancelled"
        elif s.starts_at <= now < s.ends_at:
            state = "now"
        elif s.ends_at <= now:
            state = "past"
        else:
            state = "next" if not next_marked else "later"
            next_marked = True
        rows.append({"session": s, "state": state})
    return rows


def next_session(group):
    return (ClassSession.objects.filter(group=group, starts_at__gt=timezone.now(), status__in=["scheduled", "extra"])
            .select_related("venue").order_by("starts_at").first())


def current_version(term):
    from .models import TimetableVersion

    published = TimetableVersion.objects.filter(term=term, status="published")
    return published.filter(programme__isnull=True).first() or published.first()
