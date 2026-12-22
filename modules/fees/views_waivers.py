"""Fee waiver pages: the Dean decides requests that office staff asked for. Rules live in waivers.py."""
from django.contrib import messages
from django.shortcuts import get_object_or_404, redirect, render

from core import approvals
from core.permissions import portal_view

from . import access, waivers
from .models import FeeWaiver


def _card_context(request, waiver, **extra):
    waiver.refresh_from_db()
    return {"w": waiver, "can_decide": waiver.status == "pending" and approvals.can_act(request.user, waiver), **extra}


@portal_view("office")
def waiver_list(request):
    """Requests waiting (office staff see theirs and everyone's status; only the Dean's buttons work) and the latest decisions."""
    rows = list(waivers.waiting())
    for w in rows:
        w.can_decide = approvals.can_act(request.user, w)
    return render(request, "fees/waivers.html", {"rows": rows, "recent": waivers.recent(), "can_write": access.can_write(request.user)})


@portal_view("office")
def waiver_decide(request, pk):
    """The Dean approves, sends back or rejects one request. Anyone else, and the person who asked, is refused (403)."""
    waiver = get_object_or_404(FeeWaiver.objects.select_related("record__student", "record__schedule", "requested_by"), pk=pk)
    error = ""
    if request.method == "POST":
        try:
            result = waivers.decide(waiver, request.user, request.POST.get("decision") or "approve", request.POST.get("comment", ""))
            messages.success(request, approvals.RESULT_WORDS.get(result, "Saved"))
        except waivers.WaiverProblem as exc:
            error = str(exc)
            messages.error(request, error)
    if request.htmx:
        return render(request, "fees/partials/waiver_card.html", _card_context(request, waiver, error=error, done=True))
    return redirect("fees:waivers")
