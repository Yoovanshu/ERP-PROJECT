"""The Leavers list in Settings: leavings the office has scheduled, and those that are done, with filters.

Open to the office portal and the admin portal, like the People page. Who may offboard someone is `core.accounts.can_manage`, checked in
`core.lifecycle`; this page only reads. Each person links to their page in Settings, where the leaving can be called off or reversed.
"""
from django.core.paginator import Paginator
from django.db.models import Q
from django.shortcuts import render

from .models import Offboarding
from .permissions import portal_view

PORTALS = ("office", "admin")
STATES = [("scheduled", "Scheduled"), ("done", "Done"), ("reactivated", "Switched on again"), ("cancelled", "Called off")]


def _state_label(row):
    """(chip word, text, tone) for one leaving."""
    if row.cancelled_at:
        return "cancelled", "Called off", "neutral"
    if row.reactivated_at:
        return "reactivated", "Switched on again", "lilac"
    if row.done_at:
        return "done", "Done", "good"
    return "scheduled", "Scheduled", "info"


@portal_view(PORTALS)
def leavers(request):
    rows = Offboarding.objects.select_related("user", "by")
    state, source, q = request.GET.get("state", ""), request.GET.get("source", ""), request.GET.get("q", "").strip()
    if state == "scheduled":
        rows = rows.filter(done_at__isnull=True, cancelled_at__isnull=True)
    elif state == "done":
        rows = rows.filter(done_at__isnull=False)
    elif state == "reactivated":
        rows = rows.filter(reactivated_at__isnull=False)
    elif state == "cancelled":
        rows = rows.filter(cancelled_at__isnull=False)
    if source in dict(Offboarding.SOURCES):
        rows = rows.filter(source=source)
    if q:
        rows = rows.filter(Q(user__email__icontains=q) | Q(user__first_name__icontains=q) | Q(user__last_name__icontains=q) | Q(reason__icontains=q))
    page = Paginator(rows, 50).get_page(request.GET.get("page"))
    for row in page.object_list:
        row.chip = _state_label(row)
    scheduled = Offboarding.objects.filter(done_at__isnull=True, cancelled_at__isnull=True).count()
    return render(request, "core/settings/leavers.html", {
        "page": page, "state": state, "source": source, "q": q, "states": STATES, "sources": Offboarding.SOURCES, "scheduled": scheduled})
