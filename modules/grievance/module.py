"""Plugs Grievances and research ethics into the portals: menus, dashboard cards, quick-find,
the overdue job and demo data."""
from django.db.models import Q
from django.urls import reverse
from django.utils import timezone

from core.modules import FCBModule, NavItem, SearchResult, Widget, register


def _open_count(user):
    from . import services

    return services.visible_to(user).filter(status="open").count() or None


def _waiting_ethics(user):
    """Applications for this person to act on: new ones for the committee, ones under review for the Dean."""
    from .models import EthicsApplication

    status = "in_review" if user.has_role("dean") and not user.has_role("ethics_committee") else "submitted"
    return EthicsApplication.objects.filter(status=status).count() or None


def _is_student(user):
    """Any student may apply for ethics clearance (the page lets every student in), so every student sees the menu entry."""
    return getattr(user, "student", None) is not None


def _queue_card(request):
    from . import services

    rows = services.visible_to(request.user)
    oldest = rows.filter(status__in=("open", "in_progress")).order_by("due_on", "created_at")[:3]
    return {"stats": services.queue_stats(rows), "oldest": oldest, "today": timezone.localdate()}


def _mine_card(request):
    from .models import Grievance

    rows = list(Grievance.objects.filter(submitted_by=request.user).exclude(status="closed").order_by("-updated_at")[:3])
    return {"rows": rows} if rows else None


def _ethics_card(request):
    from .models import EthicsApplication

    rows = EthicsApplication.objects.filter(status__in=("submitted", "in_review")).select_related("applicant").order_by("created_at")[:4]
    return {"rows": rows}


@register
class GrievanceModule(FCBModule):
    key = "grievance"
    title = "Grievances and ethics"
    description = "Grievance tickets anyone can follow with a code, a committee queue with due dates, and research ethics clearance."
    depends_on = ("core", "people")

    def personal_data(self):
        from .personal import DECLARATIONS

        return DECLARATIONS

    def personal_data_exempt(self):
        from .personal import EXEMPT

        return EXEMPT

    def export_personal_data(self, user):
        """The generic export, plus the replies the committee wrote in the person's own cases (never the internal notes)."""
        from .models import GrievanceMessage

        held = super().export_personal_data(user)
        rows = held.setdefault("grievance.GrievanceMessage", [])
        known = {row["id"] for row in rows}
        replies = GrievanceMessage.objects.filter(grievance__submitted_by=user, internal=False).exclude(author=user).order_by("created_at")
        rows += [{"id": str(message.pk), "body": message.body} for message in replies if str(message.pk) not in known]
        if not rows:
            del held["grievance.GrievanceMessage"]
        return held

    def nav_items(self):
        from .services import HANDLERS

        return [
            NavItem("Help and grievance", "grievance:mine", "message-square", "student", order=350, section="Requests"),
            NavItem("Research ethics", "grievance:ethics", "microscope", "student", order=360, section="Requests", visible=_is_student),
            NavItem("Help and grievance", "grievance:mine", "message-square", "faculty", order=350, section="Requests"),
            NavItem("Grievances", "grievance:queue", "scale", "faculty", order=355, section="Requests", roles=("grievance_committee",), badge=_open_count),
            NavItem("Research ethics", "grievance:ethics", "microscope", "faculty", order=360, section="Requests"),
            NavItem("Ethics review", "grievance:ethics_queue", "shield-check", "faculty", order=365, section="Requests", roles=("ethics_committee",),
                    badge=_waiting_ethics),
            NavItem("Grievances", "grievance:queue", "scale", "office", order=370, section="Desk", roles=HANDLERS, badge=_open_count),
            NavItem("Ethics review", "grievance:ethics_queue", "shield-check", "office", order=375, section="Desk", roles=("dean",), badge=_waiting_ethics),
        ]

    def widgets(self):
        return [
            Widget("grievance/widgets/queue.html", "office", order=45, context=_queue_card),
            Widget("grievance/widgets/queue.html", "faculty", order=60, context=_queue_card, roles=("grievance_committee",)),
            Widget("grievance/widgets/ethics.html", "faculty", order=65, context=_ethics_card, roles=("ethics_committee",)),
            Widget("grievance/widgets/ethics.html", "office", order=65, context=_ethics_card, roles=("dean",)),
            Widget("grievance/widgets/mine.html", "student", order=90, context=_mine_card),
            Widget("grievance/widgets/mine.html", "faculty", order=90, context=_mine_card),
        ]

    def events_emitted(self):
        return ["grievance.submitted", "grievance.resolved", "ethics.submitted", "ethics.cleared"]

    def scheduled_jobs(self):
        from .services import escalate_overdue

        return [escalate_overdue]

    def portal_search(self, query, request):
        from . import services
        from .models import EthicsApplication, Grievance

        user = request.user
        match = Q(ticket_no__icontains=query) | Q(subject__icontains=query)
        rows = (services.visible_to(user) | Grievance.objects.filter(submitted_by=user)).filter(match).distinct()[:5]
        hits = [SearchResult(f"{g.ticket_no} {g.subject}", reverse("grievance:ticket", args=[g.pk]), "Grievance", g.get_status_display(), g.tone)
                for g in rows]
        apps = EthicsApplication.objects.filter(Q(ref_no__icontains=query) | Q(title__icontains=query))
        if not services.is_reviewer(user):
            apps = apps.filter(applicant=user)
        hits += [SearchResult(a.title, reverse("grievance:ethics_detail", args=[a.pk]), "Ethics", f"{a.ref_no}, {a.get_status_display().lower()}", a.tone)
                 for a in apps[:3]]
        return hits

    def public_search(self, query):
        words = {"grievance", "complaint", "complain", "ragging", "harassment", "problem"}
        if any(w in query.lower() for w in words):
            return [SearchResult("Raise a grievance", reverse("grievance:public"), "Help",
                                 "Get a ticket number at once and an answer within 7 working days. Anonymous if you prefer.", "bougainvillea")]
        return []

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
