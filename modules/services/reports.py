"""What the Service Desk adds to Reports: queue numbers and two downloadable tables."""
from django.urls import reverse

from core.modules import Kpi, Report


def kpis(request):
    from .selectors import office_stats

    s = office_stats()
    queue = reverse("services:queue")
    return [
        Kpi("Service desk", "Requests open", s["open"], "Letters, cards and receipts", "sky", queue, order=10),
        Kpi("Service desk", "Overdue", s["overdue"], "Past the promised date", "alert" if s["overdue"] else "neem", queue + "?status=overdue", order=11,
            alert=True),
        Kpi("Service desk", "Days to issue", s["avg_days"] if s["avg_days"] is not None else "–", "Average, last 30 days", "lilac", queue, order=12),
        Kpi("Service desk", "To hand over", s["to_collect"], "Signed copies and cards", "marigold", queue + "?status=ready_to_collect", order=13),
    ]


def _open_rows(request):
    from .models import ServiceRequest

    rows = (ServiceRequest.objects.filter(status__in=ServiceRequest.OPEN | {"ready_to_collect"})
            .select_related("service_type", "student__programme", "student__batch__programme", "assigned_to").order_by("due_on", "created_at"))
    return [[r.ref_no, r.student.full_name, r.student.programme.short_name, r.student.batch.label, r.service_type.name, r.purpose,
             r.get_status_display(), r.created_at, r.due_on, r.assigned_to.full_name if r.assigned_to else ""] for r in rows]


def _issued_rows(request):
    from .models import IssuedDocument

    rows = IssuedDocument.objects.select_related("student__programme").order_by("-issued_at")[:5000]
    return [[d.serial_no, d.title, d.student.full_name, d.student.programme.short_name, d.issued_at, d.valid_until,
             "Withdrawn" if d.revoked_at else "Valid" if d.is_valid else "Expired"] for d in rows]


def reports():
    return [
        Report("open-requests", "Open service requests", "Every request waiting for the office, the oldest due first.",
               ("Reference", "Student", "Programme", "Batch", "Request", "Purpose", "Status", "Asked on", "Due", "With"), _open_rows, "Service desk"),
        Report("documents-issued", "Documents issued", "Every numbered letter and card, with its validity.",
               ("Serial", "Document", "Student", "Programme", "Issued", "Valid until", "State"), _issued_rows, "Service desk"),
    ]
