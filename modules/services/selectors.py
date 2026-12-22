"""Read-only queries for the Service Desk: counts for dashboards and the queue header.
Other modules may import these; keep the names stable."""
import datetime

from django.db.models import Count
from django.utils import timezone

from .models import IssuedDocument, LibraryCard, ServiceRequest


def office_stats(today=None):
    """Open, due today, overdue, waiting to be collected, issued in the last seven days, average days to issue."""
    today = today or timezone.localdate()
    open_rows = ServiceRequest.objects.filter(status__in=ServiceRequest.OPEN)
    recent = IssuedDocument.objects.filter(request__isnull=False, issued_at__date__gte=today - datetime.timedelta(days=30)).select_related("request")
    spans = [(d.issued_at - d.request.created_at).total_seconds() / 86400 for d in recent]
    return {
        "open": open_rows.count(),
        "due_today": open_rows.filter(due_on=today).count(),
        "overdue": open_rows.filter(due_on__lt=today).count(),
        "to_collect": ServiceRequest.objects.filter(status="ready_to_collect").count(),
        "issued_week": IssuedDocument.objects.filter(issued_at__date__gte=today - datetime.timedelta(days=7)).count(),
        "avg_days": round(sum(spans) / len(spans), 1) if spans else None,
    }


def open_by_type():
    """[{"name", "tone", "n"}] for the queue's bar chart."""
    rows = (ServiceRequest.objects.filter(status__in=ServiceRequest.OPEN)
            .values("service_type__name", "service_type__tone").annotate(n=Count("id")).order_by("-n"))
    return [{"label": r["service_type__name"], "value": r["n"], "tone": r["service_type__tone"]} for r in rows]


def id_card_for(student):
    return IssuedDocument.objects.filter(student=student, service_type__key="id-card", revoked_at__isnull=True).first()


def library_card_for(student):
    return LibraryCard.objects.filter(student=student, status="active").first()


def documents_for(student):
    """Issued documents a student can download (ID cards are shown on their own page)."""
    return IssuedDocument.objects.filter(student=student).exclude(service_type__key="id-card").select_related("file", "service_type")
