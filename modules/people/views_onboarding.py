"""Bulk onboarding pages for the office: import students, import faculty, one import with its sign-in links, invite a batch, and the
"New academic year" checklist. Who may do what is `rules.py`; the work is in `services.py` and `onboarding.py`. A refusal is a 403 page."""
import math

from django.conf import settings
from django.contrib import messages
from django.core.exceptions import PermissionDenied
from django.core.paginator import Paginator
from django.http import HttpResponse
from django.shortcuts import get_object_or_404, redirect, render
from django.urls import reverse

from core import invitations
from core.permissions import portal_view, require
from modules.academics.models import Batch

from . import onboarding, rules, services
from .forms import FacultyImportForm, ImportForm
from .models import ImportRun

SHOWN_PROBLEMS, SHOWN_READY = 300, 100  # rows drawn in a preview: every problem first, then a sample of the good rows


def _preview(checked):
    """The preview of a checked file: the rows to draw (problems first), how many are ready, how many have problems, how many are not drawn."""
    problems = [row for row in checked if row["errors"]]
    ready = [row for row in checked if not row["errors"]]
    shown = problems[:SHOWN_PROBLEMS] + ready[:SHOWN_READY]
    return {"checked": shown, "good": len(ready), "bad": len(problems), "hidden": len(checked) - len(shown)}


def _import_page(request, *, kind, form_class, session_key, check, commit, template, template_csv, template_name):
    """The shared steps of both imports: upload, preview with a problem per row, confirm. Nothing is saved until the person confirms.

    `kind` is "students" or "faculty". `check(rows, by)` returns the checked rows and `commit(checked, send_invites, by)` saves them and
    returns the `ImportRun`. The rows wait in the session between the preview and the confirmation, and are checked again before saving."""
    require(rules.can_change_records(request.user), f"Only the office imports {kind}.")
    if request.GET.get("template"):
        response = HttpResponse(template_csv(), content_type="text/csv")
        response["Content-Disposition"] = f'attachment; filename="{template_name}"'
        return response
    form = form_class(request.POST or None, request.FILES or None)
    context = {"form": form, "checked": None, "send_invites": False}
    if request.method == "POST" and request.POST.get("confirm"):
        raw = request.session.pop(session_key, None)
        invites = request.POST.get("send_invites") == "on"
        if raw:
            run = commit(check(raw, request.user), invites, request.user)
            messages.success(request, f"Imported: {run.created_count} new, {run.updated_count} {'linked' if kind == 'faculty' else 'updated'}."
                                      + (" The sign-in links are on their way." if invites else ""))
            return redirect("people:import_run", pk=run.pk)
        messages.error(request, "The preview expired. Upload the file again.")
    elif request.method == "POST" and form.is_valid():
        try:
            raw = services.read_rows(form.cleaned_data["file"])
        except ValueError as problem:
            form.add_error("file", str(problem))
        else:
            if not raw:
                form.add_error("file", "That file has no rows. Check that the first row holds the column names, then upload it again.")
            else:
                request.session[session_key] = raw
                context.update(_preview(check(raw, request.user)), send_invites=form.cleaned_data["send_invites"])
    context["runs"] = ImportRun.objects.filter(kind=kind)[:8]
    return render(request, template, context)


@portal_view("office")
def import_students(request):
    return _import_page(request, kind="students", form_class=ImportForm, session_key="import_rows", check=lambda rows, by: services.check_rows(rows),
                        commit=lambda checked, invites, by: services.commit_import(checked, invites, by), template="people/import.html",
                        template_csv=services.template_csv, template_name="student-import-template.csv")


@portal_view("office")
def import_faculty(request):
    return _import_page(request, kind="faculty", form_class=FacultyImportForm, session_key="import_faculty_rows", check=onboarding.check_faculty_rows,
                        commit=lambda checked, invites, by: onboarding.commit_faculty_rows(checked, by, invites), template="people/import_faculty.html",
                        template_csv=onboarding.faculty_template_csv, template_name="faculty-import-template.csv")


@portal_view("office")
def import_run(request, pk):
    """One import: who was in it, who has set a password, who has been sent a link. A button asks for links for everyone still waiting."""
    require(rules.can_change_records(request.user), "Only the office opens an import.")
    run = get_object_or_404(ImportRun, pk=pk)
    if request.method == "POST":
        if request.POST.get("action") != "invite":
            raise PermissionDenied("Unknown action.")
        counts = services.invite_run(run, request.user)
        messages.success(request, f"Sign-in links asked for: {counts.get('queued', 0)} people. They go out in the background, "
                                  f"{invitations.per_run()} at a time. {counts.get('joined', 0)} already have a password.")
        return redirect("people:import_run", pk=pk)
    people = list(run.users.order_by("first_name", "last_name", "email"))
    status = invitations.statuses(people)
    counts = {code: 0 for code in invitations.STATUS_LABELS}
    for code, _ in status.values():
        counts[code] += 1
    page = Paginator([{"user": user, "code": status[user.pk][0], "label": status[user.pk][1], "tone": invitations.STATUS_TONES[status[user.pk][0]]} for user in people], 100).get_page(request.GET.get("page"))
    return render(request, "people/import_run.html", {
        "run": run, "page": page, "counts": counts, "total": len(people), "needing": len(people) - counts["joined"],
        "waiting": invitations.waiting(), "per_run": invitations.per_run()})


@portal_view("office")
def invite_batch(request):
    """Ask for a sign-in link for every student of one batch who has not set a password yet (a button on the Students list)."""
    require(rules.can_change_records(request.user), "Only the office invites students.")
    require(request.method == "POST", "Use the button on the Students page.")
    batch = get_object_or_404(Batch, pk=request.POST.get("batch"))
    counts = onboarding.invite_batch(batch, request.user)
    messages.success(request, f"Sign-in links asked for: {counts.get('queued', 0)} students of {batch}. They go out in the background. "
                              f"{counts.get('joined', 0)} already have a password.")
    return redirect(reverse("people:students") + f"?batch={batch.pk}")


@portal_view("office")
def new_year(request):
    """The checklist for the start of the academic year, top to bottom, with a link to each page. It reads the numbers; it changes nothing."""
    require(rules.can_change_records(request.user), "The checklist is for the office.")
    return render(request, "people/new_year.html", {
        "per_run": invitations.per_run(), "waiting": invitations.waiting(), "not_yet_in": onboarding.not_yet_in(),
        "grace": settings.FCB.get("GRADUATE_GRACE_DAYS", 90), "notice": settings.FCB.get("OFFBOARD_NOTICE_DAYS", 14),
        "minutes_per_thousand": math.ceil(1000 / invitations.per_run()) * 5})
