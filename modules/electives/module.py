"""Plugs Electives into the portals."""
from django.utils import timezone

from core.modules import FCBModule, NavItem, Widget, register


def _has_windows(user):
    from .models import ElectiveWindow

    student = getattr(user, "student", None)
    return student is not None and ElectiveWindow.objects.filter(batches=student.batch_id).exclude(status="draft").exists()


def _student_card(request):
    from .models import ElectivePreference
    from .services import is_open, windows_for

    student = getattr(request.user, "student", None)
    if student is None:
        return None
    for window in windows_for(student):
        if is_open(window):
            pref = ElectivePreference.objects.filter(window=window, student=student, submitted_at__isnull=False).first()
            return {"window": window, "pref": pref, "left": window.closes_at - timezone.now()}
    return None


def _office_card(request):
    from .models import ElectiveWindow
    from .services import students_for

    rows = []
    for window in ElectiveWindow.objects.filter(status__in=("open", "closed", "allocated")).order_by("closes_at")[:3]:
        rows.append({"window": window, "eligible": students_for(window).count(),
                     "ranked": window.preferences.filter(submitted_at__isnull=False).count()})
    return {"rows": rows} if rows else None


@register
class ElectivesModule(FCBModule):
    key = "electives"
    title = "Electives"
    description = "Elective windows, ranked preferences, allocation into teaching groups and the M.Com PG Diploma credit check."
    depends_on = ("core", "academics", "people")

    def personal_data(self):
        from .personal import DECLARATIONS

        return DECLARATIONS

    def personal_data_exempt(self):
        from .personal import EXEMPT

        return EXEMPT

    def nav_items(self):
        return [
            NavItem("Electives", "electives:mine", "list-ordered", "student", order=35, visible=_has_windows),
            NavItem("Electives", "electives:windows", "list-ordered", "faculty", order=520, section="Programme", roles=("programme_coordinator",)),
            NavItem("Electives", "electives:windows", "list-ordered", "office", order=235, section="Teaching"),
        ]

    def widgets(self):
        return [
            Widget("electives/widgets/student.html", "student", order=15, context=_student_card, tone="lilac"),
            Widget("electives/widgets/office.html", "office", order=40, context=_office_card),
        ]

    def events_emitted(self):
        return ["electives.published"]

    def seed_demo(self, ctx):
        from .seed import seed_demo

        return seed_demo(ctx)
