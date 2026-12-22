"""Hall rules: reserve, release and find free halls.

Every module that puts something in a hall (timetable sessions, bookings, exams,
maintenance) calls reserve(). It checks for overlaps first and raises
HallTaken with a readable message; on PostgreSQL the database constraint
(migration 0002) is the final guarantee.
"""
import datetime

from django.db import IntegrityError, transaction
from django.db.models import Q
from django.utils import timezone

from core import events

from .models import Blackout, Venue, VenueOccupancy

ACTIVE = ("held", "confirmed")
# What the PUBLIC board and day grid may show: only confirmed uses (classes, approved bookings). A hall request still waiting for
# approval is "held": it blocks the slot, but its title and requester are not for the public.
PUBLIC = ("confirmed",)


class HallTaken(Exception):
    """Raised when a hall is already in use for part of the requested time."""

    def __init__(self, venue, clash):
        self.venue = venue
        self.clash = clash
        start = timezone.localtime(clash.starts_at)
        end = timezone.localtime(clash.ends_at)
        super().__init__(f"{venue.name} is taken from {start:%H:%M} to {end:%H:%M} on {start:%d %b} ({clash.title}).")


class HallBlocked(Exception):
    """Raised when a blackout period (for example exam weeks) covers the time."""


def clashes(venue, starts_at, ends_at, exclude_source=None):
    """Occupancies of `venue` that overlap [starts_at, ends_at). `exclude_source` is (type, id) to ignore."""
    rows = VenueOccupancy.objects.filter(venue=venue, status__in=ACTIVE, starts_at__lt=ends_at, ends_at__gt=starts_at)
    if exclude_source:
        rows = rows.exclude(source_type=exclude_source[0], source_id=str(exclude_source[1]))
    return rows


def blackout_for(venue, starts_at, ends_at, kind):
    """The first blackout that stops `kind` ("booking", "class_session"...) in this hall at this time."""
    rows = Blackout.objects.filter(Q(venue=venue) | Q(venue__isnull=True), starts_at__lt=ends_at, ends_at__gt=starts_at)
    for blackout in rows:
        if not blackout.applies_to or kind in blackout.applies_to:
            if kind == "class_session" and not blackout.applies_to:
                continue
            return blackout
    return None


@transaction.atomic
def reserve(venue, starts_at, ends_at, source_type, source_id, title, detail="", tone="", status="confirmed"):
    """Put something in a hall.

    Args: venue, aware datetimes, source_type (class_session | booking | exam | maintenance),
    source_id (the id of the thing), title and detail for boards, tone (programme colour),
    status "held" (waiting for approval) or "confirmed".
    Returns the VenueOccupancy. Raises HallTaken or HallBlocked.
    Publishes "hall.reserved".
    """
    if ends_at <= starts_at:
        raise ValueError("The end time must be after the start time.")
    Venue.objects.select_for_update().filter(pk=venue.pk).first()  # serialise reservations per hall
    clash = clashes(venue, starts_at, ends_at).first()
    if clash:
        raise HallTaken(venue, clash)
    blackout = blackout_for(venue, starts_at, ends_at, source_type)
    if blackout:
        raise HallBlocked(f"{venue.name} is not available then: {blackout.reason}.")
    try:
        with transaction.atomic():
            occupancy = VenueOccupancy.objects.create(
                venue=venue, starts_at=starts_at, ends_at=ends_at, source_type=source_type, source_id=str(source_id),
                title=title[:160], detail=detail[:160], tone=tone, status=status,
            )
    except IntegrityError as exc:  # the PostgreSQL exclusion constraint caught a race
        clash = clashes(venue, starts_at, ends_at).first()
        if clash:
            raise HallTaken(venue, clash) from exc
        raise
    events.publish("hall.reserved", occupancy_id=str(occupancy.id), venue_id=str(venue.id), source_type=source_type, source_id=str(source_id))
    return occupancy


def confirm(source_type, source_id):
    """Turn a hold into a confirmed reservation. Returns the number of rows changed."""
    return VenueOccupancy.objects.filter(source_type=source_type, source_id=str(source_id), status="held").update(status="confirmed")


def release(source_type, source_id):
    """Free the hall(s) held or confirmed for a thing. Rows are kept with status "released". Publishes "hall.released"."""
    rows = VenueOccupancy.objects.filter(source_type=source_type, source_id=str(source_id), status__in=ACTIVE)
    ids = list(rows.values_list("venue_id", flat=True))
    count = rows.update(status="released")
    for venue_id in set(ids):
        events.publish("hall.released", venue_id=str(venue_id), source_type=source_type, source_id=str(source_id))
    return count


@transaction.atomic
def move(source_type, source_id, venue, starts_at, ends_at, title=None, detail=None, tone=None):
    """Move an existing reservation to another hall or time (checks for clashes, ignoring itself)."""
    current = VenueOccupancy.objects.filter(source_type=source_type, source_id=str(source_id), status__in=ACTIVE).first()
    clash = clashes(venue, starts_at, ends_at, exclude_source=(source_type, source_id)).first()
    if clash:
        raise HallTaken(venue, clash)
    if current:
        current.status = "released"
        current.save(update_fields=["status", "updated_at"])
    return reserve(venue, starts_at, ends_at, source_type, source_id,
                   title if title is not None else (current.title if current else ""),
                   detail if detail is not None else (current.detail if current else ""),
                   tone if tone is not None else (current.tone if current else ""),
                   status=current.status if current and current.status != "released" else "confirmed")


def is_free(venue, starts_at, ends_at):
    return not clashes(venue, starts_at, ends_at).exists()


# --- a hall's own rules: how long, and who may use it ---------------------------------------------------------------------
# The rules a hall carries (Halls page: longest booking, notice, who may book it). Bookings and the timetable's extra and moved classes both ask
# here, so a rule is written once. Office staff are never held to a hall's "who may" or its duration; everyone else is.

def duration_problem(venue, starts_at, ends_at):
    """The sentence to show when the time asked for is longer than the hall's longest booking, else an empty string."""
    if (ends_at - starts_at) > datetime.timedelta(hours=venue.max_duration_hours):
        return f"{venue.name} can be booked for at most {venue.max_duration_hours} hours."
    return ""


def bookable_problem(venue, user):
    """The sentence to show when this person may not use this hall, else an empty string. An empty `bookable_by` means only the office."""
    if not user.has_role("office_staff") and not (venue.bookable_by and user.has_role(*venue.bookable_by)):
        return f"{venue.name} cannot be booked from your account."
    return ""


def booking_problems(venue, starts_at, ends_at, user):
    """Readable problems with a hall request: end after start, the notice the hall needs (not for office staff), the longest booking and who may
    book it. An empty list means the rules are met. Used by bookings; classes use `duration_problem` and `bookable_problem` with their own timing."""
    problems = []
    if ends_at <= starts_at:
        problems.append("The end time must be after the start time.")
    if starts_at < timezone.now() + datetime.timedelta(hours=venue.min_notice_hours) and not user.has_role("office_staff"):
        problems.append(f"{venue.name} needs {venue.min_notice_hours} hours' notice.")
    problems += [text for text in (duration_problem(venue, starts_at, ends_at), bookable_problem(venue, user)) if text]
    return problems


def free_venues(starts_at, ends_at, min_capacity=0, facilities=(), kinds=None, role_keys=None):
    """Active halls with nothing on between the two times, big enough, with the facilities asked for."""
    busy = VenueOccupancy.objects.filter(status__in=ACTIVE, starts_at__lt=ends_at, ends_at__gt=starts_at).values("venue_id")
    rows = Venue.objects.filter(is_active=True, capacity__gte=min_capacity).exclude(id__in=busy)
    if kinds:
        rows = rows.filter(kind__in=kinds)
    result = []
    for venue in rows:
        if facilities and not set(facilities).issubset(set(venue.facilities)):
            continue
        # An empty bookable_by means office only.
        if role_keys is not None and "office_staff" not in role_keys and not set(role_keys) & set(venue.bookable_by or []):
            continue
        result.append(venue)
    return result


def day_bounds(day):
    tz = timezone.get_current_timezone()
    start = timezone.make_aware(datetime.datetime.combine(day, datetime.time.min), tz)
    return start, start + datetime.timedelta(days=1)


def occupancy_for_day(day, venues=None):
    """{venue: [occupancies]} for one day, for grids and boards."""
    start, end = day_bounds(day)
    venues = list(venues if venues is not None else Venue.objects.filter(is_active=True))
    rows = VenueOccupancy.objects.filter(status__in=ACTIVE, starts_at__lt=end, ends_at__gt=start, venue__in=venues).order_by("starts_at")
    grid = {venue: [] for venue in venues}
    for row in rows:
        grid.setdefault(row.venue, []).append(row)
    return grid


def now_and_next(at=None, statuses=PUBLIC):
    """For the live board: each hall with what is on now and what is next today.

    By default only confirmed uses are listed, because the board is public: a request still waiting for approval (held) shows
    neither its title nor who asked. Pass `statuses=ACTIVE` for an office view that includes holds.
    """
    at = at or timezone.now()
    _, end_of_day = day_bounds(timezone.localtime(at).date())
    board = []
    for venue in Venue.objects.filter(is_active=True).order_by("order", "name"):
        rows = VenueOccupancy.objects.filter(venue=venue, status__in=statuses, ends_at__gt=at, starts_at__lt=end_of_day).order_by("starts_at")[:2]
        now = next((r for r in rows if r.starts_at <= at), None)
        upcoming = next((r for r in rows if r.starts_at > at), None)
        board.append({"venue": venue, "now": now, "next": upcoming})
    return board
