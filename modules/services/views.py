"""Service Desk pages: students' requests and digital ID, the office queue, cards, settings, public checks.
Rules live in services.py; these views only read the request, call a service and pick a template."""
from django.contrib import messages
from django.core.paginator import Paginator
from django.db.models import Q
from django.http import HttpResponse
from django.shortcuts import get_object_or_404, redirect, render
from django.utils import timezone

from core import approvals, audit
from core.permissions import is_office, portal_view, require
from modules.people.models import Student

from . import access, selectors, services
from .forms import RequestForm, ServiceTypeForm, TemplateForm
from .models import DocumentTemplate, IssuedDocument, LibraryCard, ServiceRequest, ServiceType


def _student(request):
    student = getattr(request.user, "student", None)
    require(student is not None, "Your account is not linked to a student record yet.")
    return student


def _profile_status(student):
    try:
        from modules.profiles.selectors import status_for
    except ImportError:
        return "verified"
    return status_for(student)


# --- students ------------------------------------------------------------------------------

@portal_view("student")
def desk(request):
    student = _student(request)
    catalogue = [{"type": t, "missing": services.missing_for(student, t)} for t in services.catalogue_for(student)]
    rows = ServiceRequest.objects.filter(student=student).select_related("service_type", "document__file").order_by("-created_at")
    id_doc = selectors.id_card_for(student)
    card = services.card_context(student, id_doc, screen=True) if id_doc else {"student": student, "photo": services.photo_data_uri(student, services.SCREEN_PHOTO)}
    return render(request, "services/desk.html", {
        "catalogue": catalogue, "rows": rows, "student": student, "id_doc": id_doc, "card": card,
        "library": selectors.library_card_for(student), "profile_status": _profile_status(student),
        "open_count": sum(1 for r in rows if r.is_open),
        "letters": IssuedDocument.objects.filter(student=student, request__isnull=True, service_type__isnull=True, file__isnull=False),
    })


@portal_view("student")
def request_new(request, key):
    student = _student(request)
    stype = get_object_or_404(ServiceType, key=key, is_active=True)
    require(stype in services.catalogue_for(student), "This request is not available for your programme.")
    form = RequestForm(request.POST or None, service_type=stype)
    missing = services.missing_for(student, stype)
    if request.method == "POST" and form.is_valid():
        try:
            req = services.submit_request(student, stype, form.cleaned_data["purpose"], form.details(), request.user)
            if req.status == "issuing":
                messages.success(request, "Your document is being prepared. This page shows it as soon as it is ready.")
            else:
                messages.success(request, "Issued. Your document is ready to download." if req.status == "issued" else "Requested. You can follow it here.")
            return redirect("services:request", pk=req.pk)
        except services.DeskProblem as exc:
            messages.error(request, str(exc))
    steps = list(stype.approval_policy.steps.order_by("order")) if stype.approval_policy_id else []
    open_req = ServiceRequest.objects.filter(student=student, service_type=stype, status__in=ServiceRequest.OPEN).first()
    return render(request, "services/request_new.html", {"stype": stype, "form": form, "missing": missing, "steps": steps,
                                                         "open_req": open_req, "student": student})


@portal_view(("student", "office"))
def request_detail(request, pk):
    req = get_object_or_404(ServiceRequest.objects.select_related("service_type", "student__programme", "student__batch__programme"), pk=pk)
    require(is_office(request.user) or req.student.user_id == request.user.id, "This request belongs to someone else.")
    if request.method == "POST" and request.POST.get("action") == "cancel":
        try:
            services.cancel(req, request.user)
            messages.success(request, "Request cancelled.")
        except services.DeskProblem as exc:
            messages.error(request, str(exc))
        return redirect("services:request", pk=pk)
    doc = IssuedDocument.objects.filter(request=req).select_related("file").first()
    return render(request, "services/request_detail.html", {
        "req": req, "doc": doc, "mine": req.student.user_id == request.user.id,
        "verify_link": services.verify_url(doc.verify_token) if doc else "",
        "answers": [(q["label"], req.details.get(q["key"], "")) for q in req.service_type.questions or []],
    })


@portal_view(("student", "office"))
def request_status(request, pk):
    """Polled by the page of a request that is being prepared (every few seconds, by HTMX). Answers "nothing yet" (204) until the document is made,
    then tells the page to reload itself so it shows the download. Only the student it belongs to, or office staff, may ask."""
    req = get_object_or_404(ServiceRequest, pk=pk)
    require(is_office(request.user) or req.student.user_id == request.user.id, "This request belongs to someone else.")
    if req.status == "issuing":
        return HttpResponse(status=204)
    response = HttpResponse("")
    response["HX-Refresh"] = "true"
    return response


@portal_view("student")
def id_card(request):
    student = _student(request)
    doc = selectors.id_card_for(student)
    card = services.card_context(student, doc, screen=True) if doc else {"student": student, "photo": services.photo_data_uri(student, services.SCREEN_PHOTO)}
    return render(request, "services/id_card.html", {"card": card, "student": student, "doc": doc, "library": selectors.library_card_for(student),
                                                     "profile_status": _profile_status(student),
                                                     "verify_link": services.verify_url(doc.verify_token) if doc else ""})


# --- office -------------------------------------------------------------------------------

STATUS_TABS = [("open", "Open"), ("ready_to_collect", "To collect"), ("issued", "Issued"), ("returned", "Sent back"), ("", "All")]


@portal_view("office")
def queue(request):
    rows = ServiceRequest.objects.select_related("service_type", "student__programme", "student__batch__programme", "student__section", "assigned_to")
    status = request.GET.get("status", "open")
    if status == "open":
        rows = rows.filter(status__in=ServiceRequest.OPEN)
    elif status == "overdue":
        rows = rows.filter(status__in=ServiceRequest.OPEN, due_on__lt=timezone.localdate())
    elif status:
        rows = rows.filter(status=status)
    if request.GET.get("type"):
        rows = rows.filter(service_type__key=request.GET["type"])
    if request.GET.get("mine"):
        rows = rows.filter(assigned_to=request.user)
    q = request.GET.get("q", "").strip()
    if q:
        rows = rows.filter(Q(ref_no__icontains=q) | Q(student__full_name__icontains=q))
    order = ("due_on", "created_at") if status in ("open", "overdue") else ("-created_at",)
    page = Paginator(rows.order_by(*order), 40).get_page(request.GET.get("page"))
    template = "services/partials/queue_rows.html" if request.htmx and request.GET.get("partial") else "services/queue.html"
    return render(request, template, {
        "page": page, "status": status, "types": ServiceType.objects.filter(is_active=True), "q": q, "type": request.GET.get("type", ""),
        "today": timezone.localdate(), "tabs": STATUS_TABS, "stats": selectors.office_stats(), "by_type": selectors.open_by_type(),
        "mine": request.GET.get("mine", ""),
    })


@portal_view("office")
def office_request(request, pk):
    req = get_object_or_404(ServiceRequest.objects.select_related("service_type", "student__programme", "student__batch__programme", "student__section", "assigned_to"), pk=pk)
    doc = IssuedDocument.objects.filter(request=req).select_related("file").first()
    if request.method == "POST":
        access.require_staff(request.user)  # the Dean decides at the Dean step (decide below); everything else here is office staff
        action = request.POST.get("action")
        try:
            if action == "assign":
                services.assign(req, request.user)
                messages.success(request, "Assigned to you.")
            elif action == "collected" and req.status == "ready_to_collect":
                services.mark_collected(req, request.user)
                messages.success(request, "Marked as collected.")
            elif action == "revoke" and doc:
                services.revoke(doc, request.POST.get("reason", ""), request.user)
                messages.success(request, "Document withdrawn. Its QR code now says it is no longer valid, with the date and nothing else.")
            elif action == "issue" and req.status == "approved" and req.service_type.template_id:
                services.start_issue(req, request.user)
                messages.success(request, "Being prepared. The student is told when it is ready." if req.status == "issuing" else "Issued.")
        except (services.PdfEngineMissing, services.LetterProblem, services.DeskProblem) as problem:
            messages.error(request, str(problem))
        return redirect("services:office_request", pk=pk)
    values = services.profile_values(req.student)
    checks = [(label, services.long_date(values.get(key)) if key == "date_of_birth" else values.get(key))
              for key, label in (("fathers_name", "Father's or guardian's name"), ("date_of_birth", "Date of birth"),
                                 ("gender", "Gender"), ("full_name_records", "Name in University records"))]
    return render(request, "services/office_request.html", {
        "req": req, "doc": doc, "can_act": approvals.can_act(request.user, req), "checks": checks,
        "can_work": access.can_work_requests(request.user), "own": req.student.user_id == request.user.id,
        "profile_status": _profile_status(req.student), "library": selectors.library_card_for(req.student),
        "answers": [(q["label"], req.details.get(q["key"], "")) for q in req.service_type.questions or []],
        "history": ServiceRequest.objects.filter(student=req.student).exclude(pk=pk).select_related("service_type")[:6],
        "today": timezone.localdate(),
    })


@portal_view("office")
def decide(request, pk):
    req = get_object_or_404(ServiceRequest, pk=pk)
    result, error = approvals.decide_from_post(request, req)
    if error:
        messages.error(request, error)
    else:
        req.refresh_from_db()
        if result == "next" and req.status == "submitted":
            req.status = "in_review"
            req.save(update_fields=["status", "updated_at"])
        if req.status == "issuing":
            messages.success(request, "Approved. The letter is being prepared and the student is told when it is ready.")
        else:
            messages.success(request, "Issued." if req.status in ("issued", "ready_to_collect") else approvals.RESULT_WORDS.get(result, "Saved"))
    if request.htmx:
        response = HttpResponse("")
        response["HX-Refresh"] = "true"
        return response
    return redirect("services:office_request", pk=pk)


@portal_view("office")
def student_requests(request, student_pk):
    student = get_object_or_404(Student.objects.select_related("programme", "batch"), pk=student_pk)
    rows = ServiceRequest.objects.filter(student=student).select_related("service_type")
    return render(request, "services/student_requests.html", {
        "student": student, "rows": rows, "docs": IssuedDocument.objects.filter(student=student).select_related("service_type", "file"),
        "library": LibraryCard.objects.filter(student=student)})


@portal_view("office")
def types(request, pk=None):
    stype = get_object_or_404(ServiceType, pk=pk) if pk else None
    if stype is None and (request.method == "POST" or request.GET.get("new")):
        access.require_staff(request.user, "Only office staff add a kind of request. The Dean then sets its approval chain.")
    form = ServiceTypeForm(request.POST or None, instance=stype, user=request.user)
    before = form.snapshot() if stype else None  # taken before validation changes the row
    if request.method == "POST" and form.is_valid():
        saved = form.save()
        after = form.snapshot()
        changed = {k: v for k, v in after.items() if before is None or before.get(k) != v}
        audit.log("update" if stype else "create", saved, summary=f"Service type saved: {saved.name}", actor=request.user,
                  changes={"before": {k: before.get(k, "") for k in changed} if before else {}, "after": changed})
        messages.success(request, f"{saved.name} saved.")
        return redirect("services:types")
    return render(request, "services/types.html", {
        "rows": ServiceType.objects.select_related("template", "approval_policy").prefetch_related("eligible_types"),
        "form": form, "stype": stype, "templates": DocumentTemplate.objects.all(), "editing": bool(stype) or (bool(request.GET.get("new")) and access.is_staff(request.user)),
        "can_edit_chain": access.can_edit_chain(request.user), "can_edit_templates": access.can_edit_templates(request.user),
        "can_add": access.is_staff(request.user)})


@portal_view("office")
def template_edit(request, pk):
    access.require_staff(request.user, "Only office staff edit the wording of a letter.")
    template = get_object_or_404(DocumentTemplate, pk=pk)
    form = TemplateForm(request.POST or None, instance=template)
    candidates = Student.objects.filter(status="active", user__isnull=False).select_related("programme", "batch", "section").order_by("full_name")[:60]
    sample = next((s for s in candidates if services.profile_values(s).get("fathers_name")), None) or (candidates[0] if candidates else None)
    previewing = bool(request.POST.get("preview") or request.GET.get("preview"))
    if request.method == "POST" and form.is_valid() and not previewing:
        saved = form.save(commit=False)
        saved.version += 1
        saved.save()
        audit.log("update", saved, summary=f"Template {saved.name} saved as version {saved.version}", actor=request.user)
        messages.success(request, f"Saved as version {saved.version}. New documents use it from now on.")
        return redirect("services:template", pk=pk)
    preview, error = "", ""
    # The preview button swaps only the preview panel, so the reasons a letter is refused (see letters.py) are shown there too.
    refused = [message for errors in form.errors.values() for message in errors] if request.method == "POST" else []
    questions = [q for t in template.service_types.all() for q in (t.questions or [])]
    if refused:
        error = "This letter was not previewed or saved. " + " ".join(refused)
    elif sample:
        shown = form.instance if request.method == "POST" else template
        context = services.document_context(sample, None, "FCB/DEMO/2026-27/0001", "sample")
        context.update(purpose="Passport application", details={q["key"]: f"[{q['label'].lower()}]" for q in questions})
        try:
            preview = services.render_document(shown, context, for_screen=True)
        except Exception as exc:  # noqa: BLE001 - a typo in a merge field should show a message, not an error page
            error = f"The letter could not be filled in: {exc}"
    return render(request, "services/template_edit.html", {
        "template": template, "form": form, "preview": preview, "error": error, "sample": sample,
        "merge_fields": services.MERGE_FIELDS, "questions": questions, "templates": DocumentTemplate.objects.all()})
