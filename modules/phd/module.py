"""Plugs the doctoral programme into the portals: menus, dashboard cards, quick-find, the report
reminder job and demo data."""
from django.db.models import Q
from django.urls import reverse
from django.utils import timezone

from core.modules import FCBModule, NavItem, SearchResult, Widget, register

OVERVIEW = ("phd_coordinator", "office_staff", "dean")


def _is_scholar(user):
    from .services import scholar_for

    return scholar_for(user) is not None


def _supervises(user):
    from .services import supervised_by

    return supervised_by(user).exists()


def _to_sign(user):
    from .models import Milestone
    from .services import supervised_by

    return Milestone.objects.filter(scholar__in=supervised_by(user), status="submitted").count() or None


def _awards_waiting(user):
    from .models import PhDAward

    return PhDAward.objects.filter(status="pending").count() or None


def _scholar_card(request):
    from . import services

    scholar = services.scholar_for(request.user)
    if scholar is None:
        return None
    upcoming = services.next_milestone(scholar)
    days = (upcoming.when - timezone.localdate()).days if upcoming and upcoming.when else None
    return {"scholar": scholar, "upcoming": upcoming, "days": days, "days_abs": abs(days) if days is not None else None,
            "waiting": scholar.milestones.filter(status="submitted").count()}


def _supervisor_card(request):
    from .models import Milestone
    from .services import supervised_by

    scholars = supervised_by(request.user)
    count = scholars.count()
    if not count:
        return None
    to_sign = Milestone.objects.filter(scholar__in=scholars, status="submitted").select_related("scholar__student").order_by("submitted_at")[:4]
    return {"count": count, "to_sign": to_sign}


def _office_card(request):
    from . import services
    from .models import Milestone

    events = Milestone.objects.filter(status="scheduled", scheduled_at__gte=timezone.now()).select_related("scholar__student").order_by("scheduled_at")[:3]
    return {"stats": services.office_stats(), "events": events}


@register
class PhdModule(FCBModule):
    key = "phd"
    title = "Doctoral programme"
    description = "Scholars' research journeys, progress reports with supervisor sign-off, public seminars and vivas."
    depends_on = ("core", "academics", "people")

    def personal_data(self):
        from .personal import DECLARATIONS

        return DECLARATIONS

    def personal_data_exempt(self):
        from .personal import EXEMPT

        return EXEMPT

    def nav_items(self):
        return [
            NavItem("My research", "phd:mine", "graduation-cap", "student", order=22, visible=_is_scholar),
            NavItem("My scholars", "phd:supervision", "graduation-cap", "faculty", order=30, visible=_supervises, badge=_to_sign),
            NavItem("Doctoral programme", "phd:office", "graduation-cap", "faculty", order=540, section="Programme", roles=("phd_coordinator",)),
            NavItem("Doctoral programme", "phd:office", "graduation-cap", "office", order=238, section="Teaching"),
            NavItem("PhD awards", "phd:awards", "award", "faculty", order=545, section="Programme", roles=("phd_coordinator",), badge=_awards_waiting),
            NavItem("PhD awards", "phd:awards", "award", "office", order=239, section="Teaching", roles=("dean",), badge=_awards_waiting),
        ]

    def widgets(self):
        return [
            Widget("phd/widgets/scholar.html", "student", order=12, context=_scholar_card, tone="lilac"),
            Widget("phd/widgets/supervisor.html", "faculty", order=40, context=_supervisor_card),
            Widget("phd/widgets/office.html", "office", order=50, context=_office_card),
            Widget("phd/widgets/office.html", "faculty", order=70, context=_office_card, roles=("phd_coordinator",)),
        ]

    def events_emitted(self):
        return ["phd.report_submitted", "phd.report_signed_off", "phd.milestone_scheduled", "phd.award_approved"]

    def scheduled_jobs(self):
        from .services import remind_due_reports

        return [remind_due_reports]

    def portal_search(self, query, request):
        from . import services
        from .models import PhDScholar

        user = request.user
        if services.can_see_all(user):
            rows = PhDScholar.objects.all()
        else:
            rows = services.supervised_by(user)
        rows = rows.filter(Q(student__full_name__icontains=query) | Q(tentative_title__icontains=query)).select_related("student")[:5]
        return [SearchResult(s.student.full_name, reverse("phd:scholar", args=[s.pk]), "Scholar", s.tentative_title[:80], "lilac") for s in rows]

    def public_search(self, query):
        from .models import Milestone

        words = {"phd", "viva", "doctoral", "thesis", "seminar", "scholar"}
        if not any(w in query.lower() for w in words):
            return []
        hits = [SearchResult("Doctoral research", reverse("phd:public"), "PhD", "Upcoming pre-submission seminars and vivas, research areas.", "lilac")]
        for m in Milestone.objects.filter(is_public=True, status="scheduled", scheduled_at__gte=timezone.now()).select_related("scholar__student")[:3]:
            hits.append(SearchResult(f"{m.get_kind_display()}: {m.scholar.student.full_name}", reverse("phd:public") + "#coming-up", "PhD",
                                     m.scholar.tentative_title[:100], "lilac"))
        return hits

    def seed_reference(self):
        from .seed import seed_policy

        return "the phd-award chain" if seed_policy() else None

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
