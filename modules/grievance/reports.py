"""What Grievances add to Reports: open and overdue tickets, and a table without names."""
from django.urls import reverse

from core.modules import Kpi, Report


def kpis(request):
    from . import services

    rows = services.visible_to(request.user)
    if not request.user.has_role(*services.HANDLERS):
        return []
    s = services.queue_stats(rows)
    url = reverse("grievance:queue")
    return [
        Kpi("Grievances", "Open", s["open"], f"{s['new']} not taken up yet", "sky", url, order=60),
        Kpi("Grievances", "Overdue", s["overdue"], f"Past {services.RESPONSE_DAYS} working days", "alert" if s["overdue"] else "neem",
            url + "?status=overdue", order=61, alert=True),
        Kpi("Grievances", "Days to resolve", s["avg_days"] if s["avg_days"] is not None else "–", "Average, last 90 days", "lilac", url, order=62),
    ]


def _rows(request):
    from . import services

    rows = services.visible_to(request.user).select_related("assigned_to").order_by("-created_at")
    return [[g.ticket_no, g.get_category_display(), g.get_status_display(), g.created_at, g.due_on, g.resolved_at,
             (g.resolved_at - g.created_at).days if g.resolved_at else "", "Yes" if g.is_anonymous else "No",
             g.assigned_to.full_name if g.assigned_to else ""] for g in rows]


def reports():
    from .services import HANDLERS

    return [Report("grievances", "Grievances", "Every ticket you may see, without the person's name or what they wrote.",
                   ("Ticket", "About", "Status", "Received", "Due", "Resolved", "Days taken", "Anonymous", "With"), _rows, "Grievances", roles=HANDLERS, named=False)]
