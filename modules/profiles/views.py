"""Profile Builder pages: the student's form, the office form builder, verification and exports."""
import json

from django.contrib import messages
from django.core.paginator import Paginator
from django.http import HttpResponse
from django.shortcuts import get_object_or_404, redirect, render
from django.utils import timezone
from django.utils.text import slugify

from core import audit, roles
from core.files import photo_max_mb, upload_problem
from core.models import StoredFile
from core.notify import notify
from core.permissions import portal_view, require
from modules.people.models import Student
from modules.privacy import services as privacy

from . import restricted, selectors, services
from .forms import FieldForm, SchemaForm, SectionForm
from .models import FieldChangeRequest, FormField, FormResponse, FormSchema, FormSection


# --- student -------------------------------------------------------------------------

def _student(request):
    student = getattr(request.user, "student", None)
    require(student is not None, "Your account is not linked to a student record yet.")
    return student


@portal_view("student")
def mine(request):
    student = _student(request)
    if not student.classifier_confirmed:
        if request.method == "POST":
            if request.POST.get("action") == "confirm":
                student.classifier_confirmed = True
                student.save(update_fields=["classifier_confirmed", "updated_at"])
                messages.success(request, "Confirmed. Next, a word on how your data is used.")
            else:
                notify(roles.holders("office_staff"), f"{student} says their programme details are wrong", request.POST.get("note", ""), kind="profile")
                messages.success(request, "Sent to the office. They will fix it and let you know.")
            return redirect("profiles:mine")
        return render(request, "profiles/classifier.html", {"student": student})
    response = services.response_for(student)
    if response is None:
        return render(request, "profiles/no_form.html", {"student": student})
    if response.consent_given_at is None:
        notice = privacy.current_notice()  # the consent is recorded with the version of the privacy notice the student was shown
        if request.method == "POST" and request.POST.get("action") == "consent":
            response.consent_given_at = timezone.now()
            response.consent_notice_version = notice.version if notice else ""
            response.save(update_fields=["consent_given_at", "consent_notice_version", "updated_at"])
            return redirect("profiles:mine")
        return render(request, "profiles/consent.html", {"response": response, "notice": notice})
    if request.method == "POST" and request.POST.get("action") == "submit":
        missing = services.submit(response, request.user)
        if missing:
            messages.error(request, "A few required questions are still empty: " + ", ".join(f.label for f in missing[:5]) + ("." if len(missing) <= 5 else ", and more."))
        else:
            messages.success(request, "Submitted. The office will check it and let you know.")
        return redirect("profiles:mine")
    answers = services.answers_of(response)
    sections = []
    for section in response.schema.sections.all():
        fields = [f for f in section.fields.filter(retired=False) if services.applies(f, student.student_type_id)]
        if fields:
            sections.append({"section": section, "fields": fields})
    locked = response.status == "verified"
    changes = response.change_requests.filter(status="pending")
    return render(request, "profiles/mine.html", {
        "response": response, "sections": sections, "answers": answers, "locked": locked,
        "answers_json": json.dumps({k: v for k, v in answers.items() if isinstance(v, (str, list))}),
        "pending_changes": {c.field_key for c in changes}, "readonly": response.status == "submitted",
        "no_request": {f.key for s in sections for f in s["fields"] if f.field_type in services.FILE_TYPES},
        "address_parts": services.ADDRESS_PARTS,
    })


@portal_view("student")
def answer(request):
    student = _student(request)
    response = services.response_for(student)
    require(response is not None and request.method == "POST")
    field = get_object_or_404(FormField, section__schema=response.schema, key=request.POST.get("key"), retired=False)
    if response.status == "submitted":
        return render(request, "profiles/partials/saved.html", {"error": "Your profile is with the office. Wait for their reply to change it."})
    if field.field_type in services.FILE_TYPES:
        upload = request.FILES.get("file")
        if not upload:
            return render(request, "profiles/partials/saved.html", {"error": "Choose a file first."})
        problem = upload_problem(upload, kinds=("photo",) if field.field_type in ("photo", "signature") else ("pdf", "image"), max_mb=photo_max_mb())
        if problem:
            return render(request, "profiles/partials/saved.html", {"error": problem})
        value, error = str(StoredFile.from_upload(upload, owner=request.user, restricted=field.restricted).pk), None
    else:
        value, error = services.clean_value(field, request.POST)
    if error:
        return render(request, "profiles/partials/saved.html", {"error": error})
    try:
        services.save_answer(response, field, value, request.user)
    except PermissionError as exc:
        return render(request, "profiles/partials/saved.html", {"error": str(exc)})
    return render(request, "profiles/partials/saved.html", {"response": response, "field": field, "value": value})


@portal_view("student")
def change_request(request):
    student = _student(request)
    response = services.response_for(student)
    require(response is not None and request.method == "POST", "Open your profile first.")
    field = get_object_or_404(FormField, section__schema=response.schema, key=request.POST.get("key"))
    reason = request.POST.get("reason", "").strip()
    if not reason:
        messages.error(request, "Say why the answer should change.")
    else:
        try:
            services.request_change(response, field, request.POST.get("new_value", "").strip(), reason, request.user)
            messages.success(request, f"Change to {field.label} sent to the office.")
        except ValueError as problem:
            messages.error(request, str(problem))
    return redirect("profiles:mine")


# --- office: forms ------------------------------------------------------------------------

@portal_view("office")
def forms_list(request):
    form = SchemaForm(request.POST or None)
    if request.method == "POST" and form.is_valid():
        schema = form.save(commit=False)
        schema.lineage = slugify(schema.name)[:80] or "form"
        while FormSchema.objects.filter(lineage=schema.lineage).exists():
            schema.lineage += "-2"
        schema.save()
        form.save_m2m()
        FormSection.objects.create(schema=schema, title="About you", order=1)
        messages.success(request, "Form created. Add its questions.")
        return redirect("profiles:builder", pk=schema.pk)
    lineages = {}
    for schema in FormSchema.objects.prefetch_related("audience_types").order_by("lineage", "-version"):
        lineages.setdefault(schema.lineage, []).append(schema)
    counts = {}
    for schema_id, status in FormResponse.objects.values_list("schema_id", "status"):
        counts.setdefault(schema_id, {}).setdefault(status, 0)
        counts[schema_id][status] += 1
    return render(request, "profiles/forms.html", {"lineages": lineages, "form": form, "counts": counts})


@portal_view("office")
def builder(request, pk):
    schema = get_object_or_404(FormSchema, pk=pk)
    editable = schema.status == "draft"
    if request.method == "POST":
        require(editable, "Published forms cannot change. Make a new draft.")
        action = request.POST.get("action")
        if action == "section":
            section_form = SectionForm(request.POST)
            if section_form.is_valid():
                section = section_form.save(commit=False)
                section.schema = schema
                section.order = schema.sections.count() + 1
                section.save()
        elif action == "settings":
            settings_form = SchemaForm(request.POST, instance=schema)
            if settings_form.is_valid():
                settings_form.save()
                messages.success(request, "Form settings saved.")
        elif action in ("up", "down"):
            field = get_object_or_404(FormField, pk=request.POST.get("field"), section__schema=schema)
            siblings = list(field.section.fields.order_by("order"))
            index = siblings.index(field)
            swap = index - 1 if action == "up" else index + 1
            if 0 <= swap < len(siblings):
                siblings[index], siblings[swap] = siblings[swap], siblings[index]
                for order, item in enumerate(siblings, start=1):
                    FormField.objects.filter(pk=item.pk).update(order=order)
        elif action == "retire":
            FormField.objects.filter(pk=request.POST.get("field"), section__schema=schema).update(retired=request.POST.get("retired") == "1")
        return redirect("profiles:builder", pk=pk)
    sections = schema.sections.prefetch_related("fields")
    return render(request, "profiles/builder.html", {"schema": schema, "sections": sections, "editable": editable,
                                                     "settings_form": SchemaForm(instance=schema), "section_form": SectionForm(),
                                                     "versions": FormSchema.objects.filter(lineage=schema.lineage).order_by("-version")})


@portal_view("office")
def field_edit(request, pk, field_pk=None):
    schema = get_object_or_404(FormSchema, pk=pk)
    field = get_object_or_404(FormField, pk=field_pk, section__schema=schema) if field_pk else None
    require(schema.status == "draft", "Published forms cannot change. Make a new draft.")
    published_before = FormSchema.objects.filter(lineage=schema.lineage, version__lt=schema.version).exists()
    locked_key = bool(field and published_before and FormField.objects.filter(section__schema__lineage=schema.lineage, key=field.key).exclude(section__schema=schema).exists())
    form = FieldForm(request.POST or None, instance=field, schema=schema, locked_key=locked_key,
                     initial={"section": request.GET.get("section")} if not field else None)
    if request.method == "POST" and form.is_valid():
        form.save()
        audit.log("update", schema, summary=f"Question saved: {form.instance.label}")
        response = HttpResponse("")
        response["HX-Refresh"] = "true"
        messages.success(request, "Question saved.")
        return response
    return render(request, "profiles/partials/field_form.html", {"form": form, "schema": schema, "field": field})


@portal_view("office")
def schema_action(request, pk):
    schema = get_object_or_404(FormSchema, pk=pk)
    if request.method == "POST":
        action = request.POST.get("action")
        if action == "publish" and schema.status == "draft":
            services.publish(schema, request.user)
            messages.success(request, "Published. Students see the new version the next time they open their profile.")
        elif action == "new_draft":
            draft = services.new_draft(schema, request.user)
            messages.success(request, f"Draft version {draft.version} ready to edit.")
            return redirect("profiles:builder", pk=draft.pk)
    return redirect("profiles:builder", pk=pk)


@portal_view("office")
def preview(request, pk):
    schema = get_object_or_404(FormSchema, pk=pk)
    sections = [{"section": s, "fields": list(s.fields.filter(retired=False))} for s in schema.sections.all()]
    return render(request, "profiles/preview.html", {"schema": schema, "sections": sections, "answers": {}, "answers_json": "{}",
                                                     "address_parts": services.ADDRESS_PARTS})


# --- office: verification --------------------------------------------------------------------

@portal_view("office")
def verification(request):
    rows = FormResponse.objects.select_related("student__programme", "student__batch__programme", "student__section", "schema")
    status = request.GET.get("status", "submitted")
    if status:
        rows = rows.filter(status=status)
    if request.GET.get("programme"):
        rows = rows.filter(student__programme_id=request.GET["programme"])
    if request.method == "POST" and request.POST.get("action") == "bulk_verify":
        services.require_office_staff(request.user)
        chosen = FormResponse.objects.filter(pk__in=request.POST.getlist("ids"), status="submitted")
        for response in chosen:
            services.verify(response, request.user)
        messages.success(request, f"{chosen.count()} profiles verified.")
        return redirect(request.get_full_path())
    from modules.academics.models import Programme

    page = Paginator(rows.order_by("submitted_at", "student__full_name"), 40).get_page(request.GET.get("page"))
    return render(request, "profiles/verification.html", {"page": page, "status": status, "statuses": FormResponse.STATUSES, "can_write": restricted.can_open(request.user),
                                                          "programmes": Programme.objects.filter(is_active=True),
                                                          "programme": request.GET.get("programme", ""),
                                                          "completion": selectors.completion_by_section(),
                                                          "change_count": FieldChangeRequest.objects.filter(status="pending").count()})


@portal_view("office")
def review(request, pk):
    response = get_object_or_404(FormResponse.objects.select_related("student__programme", "student__batch__programme", "schema"), pk=pk)
    if request.method == "POST":
        services.require_office_staff(request.user)
        try:
            if request.POST.get("action") == "verify":
                services.verify(response, request.user)
                messages.success(request, "Verified.")
            else:
                services.send_back(response, request.user, request.POST.get("comment", ""))
                messages.success(request, "Sent back to the student.")
        except ValueError as exc:
            messages.error(request, str(exc))
        return redirect("profiles:verification")
    sections = []
    for section in response.schema.sections.all():
        fields = [f for f in section.fields.filter(retired=False) if services.applies(f, response.student.student_type_id)]
        if fields:
            sections.append({"section": section, "fields": fields})
    return render(request, "profiles/review.html", {"response": response, "sections": sections, "answers": response.data,
                                                    "revisions": response.revisions.select_related("changed_by")[:8],
                                                    "can_write": restricted.can_open(request.user)})


@portal_view("office")
def review_student(request, student_pk):
    student = get_object_or_404(Student, pk=student_pk)
    response = FormResponse.objects.filter(student=student).order_by("-schema__version").first()
    if response is None:
        messages.error(request, f"{student} has not started their profile yet.")
        return redirect("people:student_detail", pk=student_pk)
    return redirect("profiles:review", pk=response.pk)


@portal_view("office")
def remind(request):
    if request.method == "POST":
        services.require_office_staff(request.user)
        from modules.academics.models import Section

        section = get_object_or_404(Section, pk=request.POST.get("section"))
        done = FormResponse.objects.filter(status__in=["submitted", "verified"]).values("student_id")
        students = Student.objects.filter(section=section, status="active").exclude(id__in=done).select_related("user")
        count = notify([s.user for s in students if s.user_id], "Please complete your student profile",
                       "The office needs your profile to issue certificates and your ID card.", link="/portal/profiles/", kind="profile")
        messages.success(request, f"Reminder sent to {count} students in {section}.")
    return redirect("profiles:verification")
