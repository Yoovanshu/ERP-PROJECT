"""Plugs Attendance into the portals: menus, dashboard cards, subject facts and jobs."""
from django.urls import reverse
from django.utils import timezone

from core.modules import FCBModule, NavItem, Widget, register


def _is_student(user):
    return getattr(user, "student", None) is not None


def _teaches(user):
    faculty = getattr(user, "faculty", None)
    return faculty is not None and faculty.assignments.current().exists()


def _unmarked(user):
    from .services import unmarked_sessions

    faculty = getattr(user, "faculty", None)
    if faculty is None:
        return None
    today = timezone.localdate()
    return sum(1 for s in unmarked_sessions(faculty, days=7) if s.date < today) or None


def _leave_waiting(user):
    from core.approvals import waiting_for

    from .models import LeaveRequest

    return len(waiting_for(user, LeaveRequest.objects.filter(status="pending").select_related("student"))) or None


def _student_card(request):
    from modules.academics.selectors import groups_for_student

    from .services import student_summary

    student = getattr(request.user, "student", None)
    if student is None:
        return None
    summary = student_summary(student, list(groups_for_student(student)))
    rows = [r for r in summary["rows"] if r["pct"] is not None]
    if not rows:
        return None
    return {"summary": summary, "lowest": min(rows, key=lambda r: r["pct"])}


def _faculty_card(request):
    from modules.timetable.selectors import sessions_for_faculty

    from .services import unmarked_sessions

    faculty = getattr(request.user, "faculty", None)
    if faculty is None or not faculty.assignments.current().exists():
        return None
    today = timezone.localdate()
    todays = list(sessions_for_faculty(faculty, today, today))
    marked = {s.pk for s in todays if s.attendance.exists()}
    return {"todays": [{"session": s, "marked": s.pk in marked, "started": s.starts_at <= timezone.now()} for s in todays],
            "late": [s for s in unmarked_sessions(faculty, days=7) if s.date < today]}


def _office_card(request):
    from modules.academics.models import Term

    from .models import LeaveRequest
    from .services import same_day_share, shortages, unmarked_sessions

    term = Term.current()
    if term is None:
        return None
    rows = shortages(term)
    return {"same_day": same_day_share(term), "students_short": len({r["student"].pk for r in rows}),
            "unmarked": unmarked_sessions(days=7).count(), "leave": LeaveRequest.objects.filter(status="pending").count()}


@register
class AttendanceModule(FCBModule):
    key = "attendance"
    title = "Attendance"
    description = "Registers per class, class codes, leave requests, per-subject standing and shortage lists."
    depends_on = ("core", "academics", "people", "timetable", "electives")  # electives first, so demo registers include elective classes

    def personal_data(self):
        from .personal import DECLARATIONS

        return DECLARATIONS

    def personal_data_exempt(self):
        from .personal import EXEMPT

        return EXEMPT

    def nav_items(self):
        return [
            NavItem("Attendance", "attendance:mine", "clipboard-check", "student", order=25, visible=_is_student),
            NavItem("Attendance", "attendance:faculty", "clipboard-check", "faculty", order=25, visible=_teaches, badge=_unmarked),
            NavItem("Leave requests", "attendance:leave_approvals", "inbox", "faculty", order=320, section="Requests",
                    roles=("programme_coordinator",), badge=_leave_waiting),
            NavItem("Registers", "attendance:programme", "clipboard-check", "faculty", order=525, section="Programme", roles=("programme_coordinator",)),
            NavItem("Attendance", "attendance:office", "clipboard-check", "office", order=240, section="Teaching"),
            NavItem("Leave requests", "attendance:leave_approvals", "inbox", "office", order=250, section="Teaching", badge=_leave_waiting),
        ]

    def widgets(self):
        return [
            Widget("attendance/widgets/student.html", "student", order=25, context=_student_card),
            Widget("attendance/widgets/faculty.html", "faculty", order=12, context=_faculty_card, tone="neem"),
            Widget("attendance/widgets/office.html", "office", order=30, context=_office_card),
        ]

    @staticmethod
    def _fact(present, total, minimum):
        """The "Attendance" fact for one subject from its counts, or nothing when no class has been marked yet."""
        from .services import standing

        if not total:
            return []
        info = standing(present, total, minimum)
        if info["state"] == "short":
            value = f"{info['pct']}%, attend the next {info['need']}"
        else:
            value = f"{info['pct']}%, can miss {info['can_miss']}"
        return [{"label": "Attendance", "value": value, "tone": {"good": "neem", "close": "marigold"}.get(info["state"], "alert"),
                 "url": reverse("attendance:mine")}]

    def subject_facts(self, student, group):
        return self.subject_facts_for(student, [group])[group.pk]

    def subject_facts_for(self, student, groups):
        """Attendance of every subject from one grouped count and one policy lookup, not three queries for each subject."""
        from .services import policy_for, student_counts

        counts = student_counts(student, groups)
        minimum = policy_for(student.programme).min_percent if counts else 0
        return {group.pk: self._fact(*counts.get(group.pk, (0, 0)), minimum) for group in groups}

    def events_emitted(self):
        return ["attendance.marked", "leave.requested", "leave.approved"]

    def scheduled_jobs(self):
        from .services import remind_unmarked

        return [remind_unmarked]

    def seed_reference(self):
        from .seed import seed_reference

        return seed_reference()

    def seed_demo(self, ctx):
        from .seed import seed_demo

        return seed_demo(ctx)

    # Reports (see modules/<key>/reports.py and core.modules.Kpi / Report)
    def kpis(self, request):
        from .reports import kpis

        return kpis(request)

    def reports(self):
        from .reports import reports

        return reports()

    def programme_facts(self, programme):
        from .reports import programme_facts

        return programme_facts(programme)
