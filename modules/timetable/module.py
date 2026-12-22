"""Plugs Timetable into the portals: week views, today cards, next-class facts, demo timetable."""
from django.urls import NoReverseMatch, reverse
from django.utils import timezone

from core.modules import FCBModule, NavItem, Widget, register


def _today(request):
    from . import selectors

    today = timezone.localdate()
    if request.portal == "faculty":
        person = getattr(request.user, "faculty", None)
        sessions = selectors.sessions_for_faculty(person, today, today) if person else []
    else:
        person = getattr(request.user, "student", None)
        sessions = selectors.sessions_for_student(person, today, today) if person else []
    if person is None:
        return None
    rows = selectors.today_rows(sessions)
    for row in rows:
        try:
            row["register"] = reverse("attendance:register", args=[row["session"].id]) if request.portal == "faculty" else None
        except NoReverseMatch:
            row["register"] = None
    return {"rows": rows, "today": today, "is_faculty": request.portal == "faculty"}


def _office(request):
    import datetime

    from modules.academics.models import Term

    from .models import ClassSession
    from .selectors import current_version, monday_of

    term = Term.current()
    if term is None:
        return None
    monday = monday_of(timezone.localdate())
    week = ClassSession.objects.filter(date__gte=monday, date__lte=monday + datetime.timedelta(days=6))
    return {"version": current_version(term), "total": week.count(), "moved": week.filter(status="rescheduled").count(),
            "cancelled": week.filter(status="cancelled").count(), "extra": week.filter(status="extra").count()}


@register
class TimetableModule(FCBModule):
    key = "timetable"
    title = "Timetable"
    description = "Periods, weekly timetables, publishing into dated class sessions, moves and cancellations."
    depends_on = ("core", "academics", "people", "spaces")

    def personal_data(self):
        from .personal import DECLARATIONS

        return DECLARATIONS

    def personal_data_exempt(self):
        from .personal import EXEMPT

        return EXEMPT

    def nav_items(self):
        teaches = lambda u: hasattr(u, "faculty")  # noqa: E731
        return [
            NavItem("My timetable", "timetable:mine", "calendar-days", "student", order=10),
            NavItem("My timetable", "timetable:mine", "calendar-days", "faculty", order=10, visible=teaches),
            NavItem("Timetable", "timetable:versions", "calendar-clock", "office", order=200, section="Teaching"),
            NavItem("Timetable drafts", "timetable:versions", "calendar-clock", "faculty", order=510, section="Programme",
                    roles=("programme_coordinator",)),
        ]

    def widgets(self):
        return [
            Widget("timetable/widgets/today.html", "student", order=10, context=_today, span=2),
            Widget("timetable/widgets/today.html", "faculty", order=10, context=_today, span=2),
            Widget("timetable/widgets/office.html", "office", order=40, context=_office),
        ]

    def events_emitted(self):
        return ["timetable.published", "session.rescheduled", "session.cancelled", "session.added"]

    def subject_facts(self, student, group):
        from .selectors import next_session

        session = next_session(group)
        if not session:
            return []
        local = timezone.localtime(session.starts_at)
        where = f", {session.venue.name}" if session.venue_id else ""
        return [{"label": "Next class", "value": f"{local:%a} {local.day} {local:%b}, {local:%H:%M}{where}", "tone": group.colour,
                 "url": reverse("timetable:mine")}]

    def scheduled_jobs(self):
        from .classes import mark_past_conducted

        return [mark_past_conducted]

    def seed_demo(self, ctx):
        from .seed import seed_demo

        return seed_demo(ctx)
