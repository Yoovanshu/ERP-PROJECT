"""What Bookings add to Reports: requests waiting and a table of this term's events."""
from django.urls import reverse

from core.modules import Kpi, Report


def kpis(request):
    from .models import BookingRequest

    waiting = BookingRequest.objects.filter(status="pending").count()
    return [Kpi("Halls", "Hall requests waiting", waiting, "For an advisor or the office", "sky" if waiting else "neem", reverse("bookings:office"),
                order=51, alert=True)]


def _rows(request):
    from .models import BookingRequest

    rows = BookingRequest.objects.select_related("venue", "body", "requester").order_by("-created_at")[:2000]
    return [[b.ref_no, b.title, b.body.name if b.body_id else "", b.venue.name, b.starts_at, b.ends_at, b.get_status_display(),
             b.requester.full_name] for b in rows]


def reports():
    return [Report("hall-bookings", "Hall booking requests", "Every request with its hall, body and decision, newest first.",
                   ("Reference", "Event", "Student body", "Hall", "Starts", "Ends", "Status", "Asked by"), _rows, "Halls")]
