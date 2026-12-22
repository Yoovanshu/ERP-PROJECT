"""Hall booking rules: find a hall, request it (held while waiting), approve, lapse, report.

Events: booking.requested, booking.approved, booking.rejected, booking.returned,
booking.cancelled, booking.expired (payload: booking_id).
"""
import datetime

from django.conf import settings
from django.db import transaction
from django.urls import reverse
from django.utils import timezone

from core import approvals, audit, events
from core.notify import notify
from core.refs import next_ref
from core.services import assign_role, end_role
from modules.spaces import services as halls
from modules.spaces.models import Venue

from .models import BodyMembership, BookingRequest, EventReport, StudentBody


class BookingProblem(Exception):
    """A readable reason a booking cannot be made."""


def bodies_for(user):
    """Student bodies this person can book for (office bearer roles scoped to a body)."""
    ids = user.scope_ids("office_bearer", "student_body")
    return StudentBody.objects.filter(id__in=ids)


def advises(user, body):
    """True when this person is a faculty advisor of the body today: they hold the role `faculty_advisor` scoped to it, and the role's dates allow it.
    The name left in `StudentBody.faculty_advisor` does not count by itself, so a former advisor (role ended, by date or by hand) reads nothing of the body's."""
    return body is not None and str(body.pk) in user.scope_ids("faculty_advisor", "student_body")


def can_book(user):
    return user.has_role("office_bearer", "faculty", "office_staff")


def _occupied_window(starts_at, ends_at, setup, teardown):
    return starts_at - datetime.timedelta(minutes=setup), ends_at + datetime.timedelta(minutes=teardown)


def check_rules(venue, starts_at, ends_at, user):
    """Readable problems with the venue's booking rules (empty list means fine). The rules are the hall's own, kept in `spaces.services`."""
    return halls.booking_problems(venue, starts_at, ends_at, user)


def find_halls(user, starts_at, ends_at, attendance=0, facilities=()):
    """Halls free for the whole window (with each hall's buffer) that fit the rules. Returns [{venue, problems}]."""
    results = []
    for venue in Venue.objects.filter(is_active=True, capacity__gte=attendance).order_by("capacity", "order"):
        if facilities and not set(facilities).issubset(set(venue.facilities)):
            continue
        start, end = _occupied_window(starts_at, ends_at, venue.buffer_minutes, venue.buffer_minutes)
        if not halls.is_free(venue, start, end):
            continue
        results.append({"venue": venue, "problems": check_rules(venue, starts_at, ends_at, user)})
    return results


@transaction.atomic
def request_booking(user, venue, starts_at, ends_at, title, description="", kind="event", body=None, attendance=30,
                    equipment=(), guests=(), public_listing=False, setup=None, teardown=None):
    """Create a request and hold the hall while it is approved.

    Raises BookingProblem (rules, permissions, or an approval chain that is missing or has no steps: it never confirms by itself) or
    spaces.HallTaken. Publishes "booking.requested".
    """
    if body is not None and body not in bodies_for(user) and not user.has_role("office_staff"):
        raise BookingProblem("You are not an office bearer of this body.")
    if body is None and not user.has_role("faculty", "office_staff"):
        raise BookingProblem("Choose the student body you are booking for.")
    problems = check_rules(venue, starts_at, ends_at, user)
    if problems:
        raise BookingProblem(" ".join(problems))
    setup = venue.buffer_minutes if setup is None else setup
    teardown = venue.buffer_minutes if teardown is None else teardown
    booking = BookingRequest(
        ref_no=next_ref("BK"), requester=user, body=body, kind=kind, title=title.strip(), description=description.strip(),
        expected_attendance=attendance, venue=venue, starts_at=starts_at, ends_at=ends_at, setup_minutes=setup,
        teardown_minutes=teardown, equipment=list(equipment), external_guests=list(guests), public_listing=public_listing,
        hold_expires_at=timezone.now() + datetime.timedelta(hours=settings.FCB.get("BOOKING_HOLD_HOURS", 48)),
    )
    try:
        approvals.start(booking, policy_key="student-event" if body else "faculty-booking")
    except approvals.NoApprovalChain as exc:
        raise BookingProblem(str(exc)) from exc
    booking.save()
    start, end = _occupied_window(starts_at, ends_at, setup, teardown)
    who = body.name if body else user.full_name
    halls.reserve(venue, start, end, "booking", booking.id, booking.title, who, body.tone if body else "sky", status="held")
    audit.log("create", booking, summary=f"Hall requested: {booking.ref_no} {venue.name}", actor=user)
    events.publish("booking.requested", booking_id=str(booking.id))
    notify(approvals.approvers_for_current_step(booking), f"Hall request waiting: {booking.title}",
           f"{venue.name}, {_when(booking)}. Requested by {who}.", link=reverse("bookings:approvals"), kind="booking")
    return booking


def _when(booking):
    start = timezone.localtime(booking.starts_at)
    end = timezone.localtime(booking.ends_at)
    return f"{start:%a} {start.day} {start:%b}, {start:%H:%M} to {end:%H:%M}"


def _people_to_tell(booking):
    people = {booking.requester}
    if booking.body_id:
        for m in booking.body.memberships.filter(position__in=BodyMembership.OFFICE_BEARER_POSITIONS).select_related("student__user"):
            if m.student.user_id:
                people.add(m.student.user)
    return list(people)


def confirm(booking, actor):
    """Final approval: the hold becomes a confirmed reservation. Publishes "booking.approved"."""
    halls.confirm("booking", booking.id)
    booking.status = "approved"
    booking.decided_at = timezone.now()
    booking.hold_expires_at = None
    booking.save(update_fields=["status", "decided_at", "hold_expires_at", "updated_at"])
    notify(_people_to_tell(booking), f"Hall confirmed: {booking.title}", f"{booking.venue.name}, {_when(booking)}.",
           link=reverse("bookings:mine"), kind="booking")
    events.publish("booking.approved", booking_id=str(booking.id))


def close(booking, status, actor, comment=""):
    """Reject, send back, cancel or lapse: the hall is released. Publishes booking.<status>."""
    halls.release("booking", booking.id)
    booking.status = status
    booking.decision_note = comment
    booking.decided_at = timezone.now()
    booking.save(update_fields=["status", "decision_note", "decided_at", "updated_at"])
    words = {"rejected": "not approved", "returned": "sent back for changes", "cancelled": "cancelled", "expired": "lapsed"}
    notify([booking.requester], f"Hall request {words.get(status, status)}: {booking.title}", comment,
           link=reverse("bookings:mine"), kind="booking")
    events.publish(f"booking.{status}", booking_id=str(booking.id))


def cancel(booking, user):
    if booking.requester_id != user.id and not user.has_role("office_staff"):
        raise BookingProblem("Only the person who asked, or the office, can cancel this.")
    if booking.status not in ("pending", "returned", "approved"):
        raise BookingProblem("This request is already closed.")
    close(booking, "cancelled", user, "Cancelled by the requester" if booking.requester_id == user.id else "Cancelled by the office")
    audit.log("update", booking, summary=f"Booking cancelled: {booking.ref_no}", actor=user)


def expire_holds():
    """Scheduled job: pending requests nobody decided in time lapse and free the hall."""
    count = 0
    for booking in BookingRequest.objects.filter(status="pending", hold_expires_at__lt=timezone.now()):
        close(booking, "expired", None, "Nobody decided in time, so the hold lapsed. You can request again.")
        count += 1
    return count


def submit_report(booking, user, attendance, summary, photos=()):
    if booking.requester_id != user.id and not user.has_role("office_staff"):
        raise BookingProblem("Only the organisers can report on this event.")
    report, _ = EventReport.objects.update_or_create(booking=booking, defaults={
        "actual_attendance": attendance, "summary": summary, "submitted_by": user})
    report.photos.add(*photos)
    audit.log("create", report, summary=f"Event report for {booking.ref_no}", actor=user)
    return report


# --- bodies ---------------------------------------------------------------------

def add_member(body, student, position, by=None):
    membership, _ = BodyMembership.objects.update_or_create(body=body, student=student, defaults={"position": position, "until": None})
    if membership.is_office_bearer and student.user_id:
        assign_role(student.user, "office_bearer", "student_body", str(body.id), by=by)
    audit.log("update", body, summary=f"{student} joined {body} as {membership.get_position_display()}", actor=by)
    return membership


def end_membership(membership, by=None):
    membership.until = timezone.localdate()
    membership.save(update_fields=["until", "updated_at"])
    if membership.student.user_id:
        from core.models import RoleAssignment

        for row in RoleAssignment.objects.filter(user=membership.student.user, role_id="office_bearer", scope_type="student_body",
                                                 scope_id=str(membership.body_id)):
            end_role(row, by=by)
    audit.log("update", membership.body, summary=f"{membership.student} left {membership.body}", actor=by)


def set_advisor(body, faculty, by=None):
    from core.models import RoleAssignment

    if body.faculty_advisor_id and body.faculty_advisor.user_id:
        for row in RoleAssignment.objects.filter(user=body.faculty_advisor.user, role_id="faculty_advisor", scope_type="student_body", scope_id=str(body.id)):
            end_role(row, by=by)
    body.faculty_advisor = faculty
    body.save(update_fields=["faculty_advisor", "updated_at"])
    if faculty and faculty.user_id:
        assign_role(faculty.user, "faculty_advisor", "student_body", str(body.id), by=by)
    audit.log("update", body, summary=f"Advisor of {body} set to {faculty}", actor=by)
