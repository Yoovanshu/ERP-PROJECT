"""Plugs the Profile Builder into the portals."""
from core.modules import FCBModule, NavItem, Widget, register


def _submitted(user):
    from .models import FormResponse

    return FormResponse.objects.filter(status="submitted").count()


def _student_card(request):
    from . import services

    student = getattr(request.user, "student", None)
    if student is None:
        return None
    response = services.response_for(student, create=False)
    return {"response": response, "student": student}


def _office_card(request):
    from .models import FieldChangeRequest, FormResponse
    from .selectors import completion_by_section

    rows = completion_by_section()
    total = sum(r["total"] for r in rows) or 1
    verified = sum(r["verified"] for r in rows)
    oldest = FormResponse.objects.filter(status="submitted").order_by("submitted_at").first()
    return {"waiting": FormResponse.objects.filter(status="submitted").count(), "oldest": oldest,
            "verified_pct": round(verified * 100 / total), "changes": FieldChangeRequest.objects.filter(status="pending").count()}


@register
class ProfilesModule(FCBModule):
    key = "profiles"
    title = "Profile Builder"
    description = "Student data forms designed by the office, per student type, with verification and exports."
    depends_on = ("core", "academics", "people", "privacy")

    def personal_data(self):
        from .personal import DECLARATIONS

        return DECLARATIONS

    def personal_data_exempt(self):
        from .personal import EXEMPT

        return EXEMPT

    def export_personal_data(self, user):
        """The generic export, then the restricted answers in clear (they are the person's own data) and file answers as file entries."""
        from .personal_export import enrich

        return enrich(super().export_personal_data(user))

    def nav_items(self):
        return [
            NavItem("My profile", "profiles:mine", "id-card", "student", order=870, section="You"),
            NavItem("Profile forms", "profiles:forms", "form-input", "office", order=130, section="Records"),
            NavItem("Verification", "profiles:verification", "badge-check", "office", order=140, section="Records", badge=_submitted),
        ]

    def widgets(self):
        return [
            Widget("profiles/widgets/student.html", "student", order=20, context=_student_card, tone="lilac"),
            Widget("profiles/widgets/office.html", "office", order=10, context=_office_card),
        ]

    def events_emitted(self):
        return ["profile.submitted", "profile.verified", "profile.returned"]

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
