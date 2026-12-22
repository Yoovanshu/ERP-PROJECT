"""The award page: the Dean approves a degree after the PhD coordinator recorded the viva. Rules live in awards.py."""
from django.contrib import messages
from django.shortcuts import get_object_or_404, redirect, render

from core import approvals
from core.permissions import portal_view

from . import awards
from .models import PhDAward

ROLES = ("dean", "phd_coordinator")


@portal_view(("faculty", "office"), roles=ROLES)
def award_list(request):
    """Awards waiting for the Dean (only the Dean's buttons work) and the latest decisions. The PhD coordinator sees the same list."""
    rows = list(awards.waiting())
    for award in rows:
        award.can_decide = approvals.can_act(request.user, award)
    return render(request, "phd/awards.html", {"rows": rows, "recent": awards.recent()})


@portal_view(("faculty", "office"), roles=ROLES)
def award_decide(request, pk):
    """The Dean approves, sends back or rejects one award. Anyone else (and the coordinator who recorded it) gets 403."""
    award = get_object_or_404(PhDAward.objects.select_related("scholar__student", "recorded_by", "milestone"), pk=pk)
    error = ""
    if request.method == "POST":
        try:
            result = awards.decide(award, request.user, request.POST.get("decision") or "approve", request.POST.get("comment", ""))
            messages.success(request, approvals.RESULT_WORDS.get(result, "Saved"))
        except awards.PhDProblem as exc:
            error = str(exc)
            messages.error(request, error)
    if request.htmx:
        award.refresh_from_db()
        return render(request, "phd/partials/award_card.html", {"a": award, "can_decide": award.status == "pending" and approvals.can_act(request.user, award),
                                                                "error": error, "done": True})
    return redirect("phd:awards")
