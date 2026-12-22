"""Service Desk pages for cards: print ID cards for a class, print replacements, library cards, and the print files the worker makes.
Rules live in services.py and background.py; these views only read the request, call a service and pick a template."""
import datetime

from django.contrib import messages
from django.http import HttpResponse
from django.shortcuts import get_object_or_404, redirect, render

from core import audit
from core.permissions import portal_view
from modules.academics.models import Batch, Section
from modules.people.models import Student

from . import access, background, services
from .models import CardSheet, LibraryCard, ServiceRequest


def _pdf_response(data, name):
    response = HttpResponse(data, content_type="application/pdf")
    response["Content-Disposition"] = f'attachment; filename="{name}"'
    return response


@portal_view("office")
def cards(request):
    access.require_staff(request.user, "Only office staff print and hand out cards.")
    if request.method == "POST":
        action = request.POST.get("action")
        if action == "print":
            students = Student.objects.filter(status="active").select_related("programme", "batch", "section")
            if request.POST.get("section"):
                students = students.filter(section_id=request.POST["section"])
            elif request.POST.get("batch"):
                students = students.filter(batch_id=request.POST["batch"])
            if request.POST.get("new_only"):
                students = students.exclude(documents__service_type__key="id-card")
            students = list(students.order_by("full_name")[:120])
            if not students:
                messages.error(request, "No students to print in that selection.")
                return redirect("services:cards")
            if services.async_enabled():
                waiting_for = {sid for sheet in CardSheet.objects.filter(status="queued", kind="print") for sid in sheet.selection.get("student_ids", [])}
                if waiting_for & {str(s.pk) for s in students}:
                    messages.error(request, "A print file for some of these students is already being made. Wait for it, then ask again.")
                    return redirect("services:cards")
                background.queue_card_sheet("print", request.user, student_ids=[s.pk for s in students])
                messages.success(request, f"Making the print file for {len(students)} students. It appears under Print files when it is ready.")
                return redirect("services:cards")
            return _pdf_response(services.id_cards_pdf(students, request.user), f"id-cards-{datetime.date.today():%Y-%m-%d}.pdf")
        if action == "replacements":
            pending = list(ServiceRequest.objects.filter(service_type__key="id-card", status="approved").select_related("student__batch__programme", "student__programme"))
            if not pending:
                messages.error(request, "No approved replacement requests.")
                return redirect("services:cards")
            if services.async_enabled():
                background.queue_card_sheet("replacements", request.user, requests=pending)
                messages.success(request, f"Making the print file for {len(pending)} replacement{'s' if len(pending) != 1 else ''}. It appears under Print files when it is ready.")
                return redirect("services:cards")
            data = services.print_replacements(pending, request.user)
            return _pdf_response(data, f"replacement-id-cards-{datetime.date.today():%Y-%m-%d}.pdf")
        if action == "library":
            student = get_object_or_404(Student, pk=request.POST.get("student"))
            card = services.issue_library_card(student, request.user)
            messages.success(request, f"Library card {card.card_no} is active for {student}.")
        if action in ("lost", "returned"):
            card = get_object_or_404(LibraryCard, pk=request.POST.get("card"))
            card.status = action
            card.save(update_fields=["status", "updated_at"])
            audit.log("update", card, summary=f"Library card {card.card_no} marked {action}", actor=request.user)
            messages.success(request, f"Library card {card.card_no} marked {card.get_status_display().lower()}.")
        return redirect("services:cards")
    active = Student.objects.filter(status="active")
    with_card = active.filter(documents__service_type__key="id-card", documents__revoked_at__isnull=True).distinct().count()
    return render(request, "services/cards.html", {
        "batches": Batch.objects.filter(status="active").select_related("programme"),
        "sections": Section.objects.filter(batch__status="active").select_related("batch__programme"),
        "library": LibraryCard.objects.select_related("student__programme").order_by("-issued_on", "-created_at")[:8],
        "students": active.order_by("full_name").select_related("programme")[:400],
        "total": active.count(), "with_card": with_card,
        "replacements": ServiceRequest.objects.filter(service_type__key="id-card", status="approved").select_related("student__programme"),
        "library_active": LibraryCard.objects.filter(status="active").count(),
        "sheets": CardSheet.objects.select_related("file", "requested_by")[:8],
        "sheets_waiting": CardSheet.objects.filter(status="queued").exists(),
    })


@portal_view("office")
def sheets_status(request):
    """Polled by the cards page while a print file is being made: 204 until none is waiting, then a reload. Office staff only (the cards page's rule)."""
    access.require_staff(request.user, "Only office staff print and hand out cards.")
    if CardSheet.objects.filter(status="queued").exists():
        return HttpResponse(status=204)
    response = HttpResponse("")
    response["HX-Refresh"] = "true"
    return response
