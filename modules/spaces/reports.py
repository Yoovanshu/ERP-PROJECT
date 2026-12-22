"""What Halls add to Reports: how busy the halls are this week, and a table per hall."""
import datetime

from django.urls import reverse
from django.utils import timezone

from core.modules import Kpi, Report

DAY_HOURS = 8  # teaching day, 9 am to 5 pm, Monday to Friday


def _week():
    today = timezone.localdate()
    start = today - datetime.timedelta(days=today.weekday())
    lo = timezone.make_aware(datetime.datetime.combine(start, datetime.time(0, 0)))
    return lo, lo + datetime.timedelta(days=7)


def _hours_by_venue():
    from .models import Venue, VenueOccupancy

    lo, hi = _week()
    hours = {}
    for occ in VenueOccupancy.objects.filter(starts_at__lt=hi, ends_at__gt=lo).exclude(status="released").only("venue_id", "starts_at", "ends_at", "source_type"):
        span = (min(occ.ends_at, hi) - max(occ.starts_at, lo)).total_seconds() / 3600
        row = hours.setdefault(occ.venue_id, {"class_session": 0.0, "booking": 0.0, "other": 0.0})
        row[occ.source_type if occ.source_type in row else "other"] += span
    return [(v, hours.get(v.pk, {"class_session": 0.0, "booking": 0.0, "other": 0.0})) for v in Venue.objects.filter(is_active=True).order_by("name")]


def kpis(request):
    rows = _hours_by_venue()
    if not rows:
        return []
    available = len(rows) * 5 * DAY_HOURS
    used = sum(sum(h.values()) for _, h in rows)
    busiest = max(rows, key=lambda r: sum(r[1].values()))
    return [Kpi("Halls", "Hall use this week", f"{min(100, round(used * 100 / available))}%", f"Busiest: {busiest[0].name}", "marigold",
                reverse("spaces:halls"), order=50)]


def _hall_rows(request):
    return [[v.name, v.get_kind_display(), v.capacity, round(h["class_session"], 1), round(h["booking"], 1), round(h["other"], 1),
             round(sum(h.values()) * 100 / (5 * DAY_HOURS))] for v, h in _hours_by_venue()]


def reports():
    return [Report("hall-use", "Hall use this week", "Hours booked per hall this week: classes, bookings and other uses.",
                   ("Hall", "Kind", "Seats", "Class hours", "Booking hours", "Other hours", "Busy %"), _hall_rows, "Halls", named=False)]
