"""The data protection officer's pages: the queue of requests, one request, a new notice version, and the list of students under 18.

Only a person who holds the role `data_protection_officer` opens these (docs/security/permission-matrix.md, column DPO). The officer sees the
request, the person's name and email, their consents and an erasure plan of kinds and counts. Not their records, marks, files or restricted answers.
"""
from django.contrib import messages
from django.core.exceptions import PermissionDenied
from django.shortcuts import get_object_or_404, redirect, render
from django.utils import timezone

from core.permissions import portal_view, require

from . import markup, minors, nominees, plan, rights, services
from .forms import DecisionForm, PublishNoticeForm
from .models import ConsentRecord, PrivacyNotice, RightsRequest

OFFICER_PORTALS = ("faculty", "office", "admin")
officer = portal_view(OFFICER_PORTALS, roles=(services.OFFICER_ROLE,))


@officer
def queue(request):
    """Open requests soonest due first, overdue ones marked, then the latest closed ones; the notice in force; the count of students under 18."""
    today = timezone.localdate()
    open_rows = list(rights.open_requests())
    own = [r for r in open_rows if r.user_id == request.user.pk]
    return render(request, "privacy/queue.html", {
        "open_rows": open_rows, "own_ids": {r.pk for r in own}, "today": today,
        "overdue": sum(1 for r in open_rows if r.is_overdue(today)), "soon": sum(1 for r in open_rows if 0 <= r.days_left(today) <= rights.REMIND_DAYS),
        "closed": RightsRequest.objects.exclude(status__in=("open", "in_progress")).select_related("user", "decided_by").order_by("-decided_at")[:15],
        "notice": services.current_notice(), "minors": minors.counts(today)})


@officer
def request_detail(request, pk):
    """One request: what was asked, the dates, the person's consents and nominee, and the actions. A request about the officer is read-only."""
    row = get_object_or_404(RightsRequest.objects.select_related("user", "assigned_to", "decided_by"), pk=pk)
    own = row.user_id == request.user.pk
    form = DecisionForm(request.POST or None)
    if request.method == "POST":
        require(not own, "This request is about you. Another data protection officer handles it; ask the Dean to name one.")
        action = request.POST.get("action")
        try:
            if action == "take":
                rights.take(row, request.user)
                messages.success(request, "Taken. It is yours now.")
            elif action == "route":
                rights.route_correction(row, request.user)
                messages.success(request, "Sent to the office. Close this request when they have made the change.")
            elif action in ("done", "refuse", "erase"):
                if not form.is_valid():
                    raise services.PrivacyProblem("Write the reply to the person first.")
                note = form.cleaned_data["note"]
                if action == "erase":
                    summary = rights.approve_erasure(row, request.user, note)
                    messages.success(request, f"Done. The person was anonymised in {len(summary)} tables and their account is switched off.")
                else:
                    rights.decide(row, request.user, "completed" if action == "done" else "refused", note)
                    messages.success(request, "Closed. The person was told.")
            else:
                raise PermissionDenied("Unknown action.")
            return redirect("privacy:request_detail", pk=row.pk)
        except services.PrivacyProblem as problem:
            messages.error(request, str(problem))
    person = row.user
    return render(request, "privacy/request_detail.html", {
        "r": row, "person": person, "own": own, "form": form, "today": timezone.localdate(), "route": rights.route_target(person) if row.kind == "correction" else None,
        "plan": plan.erasure_plan(person) if row.kind == "erasure" and row.is_open else None,
        "consents": ConsentRecord.objects.filter(user=person).order_by("-given_at")[:30],
        "nominee": nominees.current(person) if row.kind == "nomination" else None, "young": minors.is_minor(person)})


@officer
def publish_notice(request):
    """Publish a new version of the privacy notice. A published version is never edited; this always adds a new one."""
    current = services.current_notice()
    form = PublishNoticeForm(request.POST or None)
    if request.method == "POST" and form.is_valid():
        data = form.cleaned_data
        try:
            notice = services.publish_notice(request.user, data["version"], data["title"], data["body"], is_draft=data["status"] == "draft")
        except services.PrivacyProblem as problem:
            form.add_error(None, str(problem))
        else:
            messages.success(request, f"Published version {notice.version}. Everyone sees it once, the next time they use the portal.")
            return redirect("privacy:queue")
    return render(request, "privacy/publish.html", {"form": form, "current": current, "versions": PrivacyNotice.objects.all()[:10],
                                                     "preview": markup.render(form.data.get("body", "")) if request.method == "POST" else ""})


@officer
def student_minors(request):
    """The students under 18 today: name, programme, the day they turn 18 and whether a guardian's consent is recorded. No contact details."""
    from modules.people.rules import turns_18_on

    rows = [{"student": s, "turns": turns_18_on(s.date_of_birth), "consents": minors.guardian_consents(s.user).count() if s.user_id else 0}
            for s in minors.students()]
    return render(request, "privacy/minors.html", {"rows": rows, "counts": minors.counts()})
