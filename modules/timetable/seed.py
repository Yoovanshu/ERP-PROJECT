"""Demo timetable: periods, one published version for the current term with no clashes,
and a live-looking week (classes today for the personas, one moved and one cancelled class)."""
import datetime

from django.utils import timezone

from modules.academics.models import TeachingGroup

from . import autofill, classes, services
from .models import ClassSession, Period, TimetableVersion

PERIODS = [("P1", "09:30", "11:00"), ("P2", "11:15", "12:45"), ("P3", "13:45", "15:15"), ("P4", "15:30", "17:00")]


def _time(text):
    hour, minute = map(int, text.split(":"))
    return datetime.time(hour, minute)


def seed_demo(ctx):
    for order, (label, start, end) in enumerate(PERIODS, start=1):
        Period.objects.update_or_create(label=label, defaults={"starts_at": _time(start), "ends_at": _time(end), "order": order})
    term = ctx["term"]
    if TimetableVersion.objects.filter(term=term, status="published").exists():
        return "Timetable already published"
    periods = list(Period.objects.order_by("order"))
    groups = list(TeachingGroup.objects.filter(offering__term=term).select_related("offering__course", "offering__programme"))
    version = TimetableVersion.objects.create(term=term, label="Odd semester 2026 (revised August)", effective_from=term.starts_on,
                                              notes="Demo timetable built with the automatic filler.")

    today = timezone.localdate()
    weekday = today.isoweekday() if today.isoweekday() <= 5 else 1
    pins = []
    aarav = ctx.get("persona_students", {}).get("student")
    meera = ctx.get("persona_faculty", {}).get("faculty")
    if aarav:
        mine = [g for g in groups if aarav.section_id in set(g.sections.values_list("id", flat=True))]
        mine.sort(key=lambda g: 0 if meera and g.assignments.current().filter(faculty=meera).exists() else 1)
        if mine:
            pins.append((mine[0], weekday, periods[1]))  # 11:15 to 12:45 today
        if len(mine) > 1:
            pins.append((mine[1], weekday, periods[2]))
    if meera:
        taught = [g for g in groups if g.assignments.current().filter(faculty=meera).exists() and all(g != p[0] for p in pins)]
        if taught:
            pins.append((taught[0], weekday, periods[0]))
    placed, unplaced = autofill.auto_fill(version, per_week=2, groups=groups, pins=pins)
    count, warnings = services.publish(version)

    # One moved and one cancelled class later this week, so the change notes show up.
    later = ClassSession.objects.filter(date__gt=today, date__lte=today + datetime.timedelta(days=4), status="scheduled").order_by("starts_at")
    if aarav:
        aarav_later = later.filter(group__sections=aarav.section).first()
        if aarav_later:
            slots = classes.suggest_slots(aarav_later.group, aarav_later.date, days=3)
            if slots:
                slot = slots[0]
                classes.reschedule(aarav_later, slot["starts_at"], slot["ends_at"], slot["venues"][0], note="Moved because the faculty member is at a conference.")
    other = later.exclude(group__sections=getattr(aarav, "section", None)).filter(group__offering__programme__code="mcom").first()
    if other:
        classes.cancel(other, note="Cancelled for a departmental meeting. A make-up class will be announced.")
    ctx["timetable_version"] = version
    return f"{placed} weekly slots, {count} dated classes, {len(unplaced)} unplaced, {len(warnings)} hall warnings"
