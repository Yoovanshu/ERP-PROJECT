"""Pages that touch restricted answers: opening them with a reason, change requests, and exports. Rules live in restricted.py."""
from django.contrib import messages
from django.core.exceptions import PermissionDenied
from django.shortcuts import get_object_or_404, redirect, render

from core.exports import xlsx_response
from core.permissions import portal_view

from . import restricted, services
from .forms import ExportForm
from .models import FieldChangeRequest, FormResponse, FormSchema


@portal_view("office")
def reveal(request, pk):
    """Open one student's restricted answers. Office staff only; each look needs a written reason and is audited.

    GET shows the small reason form. POST with a reason shows the answers. The Dean and every other person get 403.
    """
    restricted.require_reader(request.user)
    response = get_object_or_404(FormResponse.objects.select_related("student", "schema"), pk=pk)
    context = {"response": response, "action_url": request.path, "min_reason": restricted.MIN_REASON}
    if request.method != "POST":
        return render(request, "profiles/partials/restricted_ask.html", context)
    try:
        fields, answers = restricted.reveal(response, request.user, request.POST.get("reason", ""))
    except restricted.RestrictedProblem as exc:
        return render(request, "profiles/partials/restricted_ask.html", {**context, "error": str(exc), "reason": request.POST.get("reason", "")})
    return render(request, "profiles/partials/restricted.html", {"fields": fields, "answers": answers})


@portal_view("office")
def change_reveal(request, pk):
    """Open the old and new answer of a restricted change request, with a reason, audited. Office staff only."""
    restricted.require_reader(request.user)
    change = get_object_or_404(FieldChangeRequest.objects.select_related("response__student", "response__schema"), pk=pk)
    context = {"change": change, "action_url": request.path, "min_reason": restricted.MIN_REASON}
    if request.method != "POST":
        return render(request, "profiles/partials/change_ask.html", context)
    try:
        label, old, new = restricted.reveal_change(change, request.user, request.POST.get("reason", ""))
    except restricted.RestrictedProblem as exc:
        return render(request, "profiles/partials/change_ask.html", {**context, "error": str(exc), "reason": request.POST.get("reason", "")})
    return render(request, "profiles/partials/change_values.html", {"change": change, "label": label, "old": old, "new": new})


@portal_view("office")
def changes(request):
    """Change requests waiting for the office. Office staff decide; the Dean reads. Restricted values are never printed here."""
    can_decide = restricted.can_open(request.user)
    if request.method == "POST":
        services.require_office_staff(request.user)
        change = get_object_or_404(FieldChangeRequest, pk=request.POST.get("change"), status="pending")
        try:
            services.decide_change(change, request.POST.get("decision") == "approve", request.user)
        except ValueError as problem:  # approving a value the question does not allow: nothing was changed, the office can reject it
            messages.error(request, f"Not approved: {problem}")
            return redirect("profiles:changes")
        messages.success(request, "Change approved." if change.status == "approved" else "Change not approved.")
        return redirect("profiles:changes")
    rows = FieldChangeRequest.objects.filter(status="pending").select_related("response__student")
    return render(request, "profiles/changes.html", {"rows": rows, "can_decide": can_decide})


@portal_view("office")
def export(request):
    """Excel export of profile answers. Plain answers: office staff and the Dean. With restricted columns: office staff only,
    with a reason; the audit entry lists the students (not their answers) and every current Dean is told."""
    lineages = FormSchema.objects.filter(status="published")
    schema = lineages.filter(pk=request.GET.get("schema") or request.POST.get("schema")).first() or lineages.first()
    form = ExportForm(request.POST or None)
    if schema and request.method == "POST" and form.is_valid():
        keys = request.POST.getlist("keys")
        responses = list(FormResponse.objects.filter(schema__lineage=schema.lineage).select_related("student__programme", "student__batch__programme", "student__section"))
        asked = [f.key for f in schema.fields(include_retired=False) if f.key in keys and f.restricted]
        if form.cleaned_data["include_restricted"] and asked:
            try:
                header, rows = restricted.export_with_restricted(request.user, schema, keys, responses, form.cleaned_data["reason"])
            except restricted.RestrictedProblem as exc:
                form.add_error("reason", str(exc))
            except PermissionDenied:
                form.add_error(None, "Only office staff can export restricted answers.")
            else:
                return xlsx_response(schema.lineage, header, rows, sheet="Profiles")
        else:
            from core import audit

            header, rows = services.export_rows(schema.lineage, keys, responses, include_restricted=False)
            audit.log("export", schema, summary=f"Exported {len(rows)} profiles ({len(keys)} fields, restricted answers left out)", actor=request.user,
                      changes={"count": len(rows), "fields": keys})
            return xlsx_response(schema.lineage, header, rows, sheet="Profiles")
    return render(request, "profiles/export.html", {"schemas": lineages, "schema": schema, "form": form, "can_restricted": restricted.can_open(request.user),
                                                    "sections": schema.sections.prefetch_related("fields") if schema else []})
