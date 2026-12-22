"""Plugs Fees and exam forms into the portals."""
from django.utils import timezone

from core.modules import FCBModule, NavItem, Widget, register


def _is_student(user):
    return getattr(user, "student", None) is not None


def _proofs(user):
    from .models import FeeRecord

    return FeeRecord.objects.filter(status="submitted").count() or None


def _waivers(user):
    from .models import FeeWaiver

    return FeeWaiver.objects.filter(status="pending").count() or None


def _student_card(request):
    from .models import ExamRegistration, FeeRecord

    student = getattr(request.user, "student", None)
    if student is None:
        return None
    records = list(FeeRecord.objects.filter(student=student).select_related("schedule__fee_head", "schedule__term").order_by("schedule__due_on"))
    if not records:
        return None
    upcoming = [r for r in records if r.is_open]
    reg = ExamRegistration.objects.filter(student=student, session__is_open=True).select_related("session").first()
    return {"next": upcoming[0] if upcoming else None, "waiting": sum(1 for r in records if r.status == "submitted"),
            "paid": sum(1 for r in records if r.status in ("verified", "waived")), "total": len(records), "reg": reg,
            "today": timezone.localdate()}


def _office(request):
    from modules.academics.models import Term

    from .selectors import open_sessions, term_overview

    term = Term.current()
    if term is None:
        return None
    overview = term_overview(term)
    if not overview["rows"]:
        return None
    return {"overview": overview, "term": term, "sessions": open_sessions()[:2]}


@register
class FeesModule(FCBModule):
    key = "fees"
    title = "Fees and exam forms"
    description = "Fee schedules, payment proofs, verification, reminders and exam form tracking. The University collects the money."
    depends_on = ("core", "academics", "people")

    def personal_data(self):
        from .personal import DECLARATIONS

        return DECLARATIONS

    def personal_data_exempt(self):
        from .personal import EXEMPT

        return EXEMPT

    def nav_items(self):
        return [
            NavItem("Fees and exams", "fees:mine", "wallet", "student", order=40, visible=_is_student),
            NavItem("Fees", "fees:office", "wallet", "office", order=340, section="Desk", badge=_proofs),
            NavItem("Fee waivers", "fees:waivers", "handshake", "office", order=345, section="Desk", badge=_waivers),
            NavItem("Exam forms", "fees:exams", "clipboard-list", "office", order=350, section="Desk"),
        ]

    def widgets(self):
        return [
            Widget("fees/widgets/student.html", "student", order=35, context=_student_card),
            Widget("fees/widgets/office.html", "office", order=12, context=_office),
        ]

    def events_emitted(self):
        return ["fee.submitted", "fee.verified", "fee.rejected"]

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
