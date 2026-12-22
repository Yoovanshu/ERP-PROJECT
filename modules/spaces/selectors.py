"""Read-only views of hall use: day grids, the live board, today's summary."""
import datetime

from django.utils import timezone

from .models import Venue, VenueOccupancy
from .services import ACTIVE, PUBLIC, day_bounds, now_and_next

GRID_START, GRID_END = 8, 20  # hours shown on day grids


def _fraction(moment, day):
    local = timezone.localtime(moment)
    if local.date() < day:
        return 0.0
    if local.date() > day:
        return 1.0
    hours = local.hour + local.minute / 60
    return max(0.0, min(1.0, (hours - GRID_START) / (GRID_END - GRID_START)))


def day_grid(day, venues=None, public=False):
    """Rows for the hall day view: [{venue, blocks: [{occ, left, width}]}], plus the 'now' marker.

    `public=True` (the campus page) lists only confirmed uses: holds for requests still waiting for approval are left out, with
    their titles and requesters. The office view (`public=False`) shows holds too, marked as held."""
    start, end = day_bounds(day)
    venues = list(venues if venues is not None else Venue.objects.filter(is_active=True).order_by("order", "name"))
    rows = {v.id: {"venue": v, "blocks": []} for v in venues}
    occupancies = VenueOccupancy.objects.filter(status__in=PUBLIC if public else ACTIVE, starts_at__lt=end, ends_at__gt=start, venue__in=venues)
    for occ in occupancies.order_by("starts_at"):
        left = _fraction(occ.starts_at, day)
        right = _fraction(occ.ends_at, day)
        if right <= left:
            continue
        rows[occ.venue_id]["blocks"].append({"occ": occ, "left": f"{left * 100:.2f}%", "width": f"{(right - left) * 100:.2f}%"})
    now = timezone.localtime()
    marker = None
    if now.date() == day and GRID_START <= now.hour < GRID_END:
        marker = f"{_fraction(now, day):.4f}"
    return {"rows": list(rows.values()), "hours": [f"{h:02d}:00" for h in range(GRID_START, GRID_END)], "now": marker, "day": day}


def today_summary():
    """Office widget: halls in use now and hours booked today per hall."""
    now = timezone.now()
    today = timezone.localdate()
    start, end = day_bounds(today)
    venues = list(Venue.objects.filter(is_active=True).order_by("order", "name"))
    if not venues:
        return None
    rows = []
    in_use = 0
    window = (GRID_END - GRID_START - 3) * 3600  # teaching day of about nine hours
    for venue in venues:
        occ = VenueOccupancy.objects.filter(venue=venue, status__in=ACTIVE, starts_at__lt=end, ends_at__gt=start)
        seconds = sum((min(o.ends_at, end) - max(o.starts_at, start)).total_seconds() for o in occ)
        busy_now = occ.filter(starts_at__lte=now, ends_at__gt=now).exists()
        in_use += busy_now
        rows.append({"label": venue.name, "value": round(seconds / 3600, 1), "display": f"{seconds / 3600:.1f} h",
                     "tone": "marigold" if busy_now else "sky"})
    return {"rows": rows, "in_use": in_use, "total": len(venues), "max_hours": window / 3600}


def board():
    return now_and_next()
