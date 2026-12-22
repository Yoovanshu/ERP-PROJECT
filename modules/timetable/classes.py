"""Single dated classes after a timetable is published: move one, cancel one, add an extra one, find free slots.

A teacher may move or cancel only a class of a group they are assigned to; office staff may change any class (`rules.py`). Everyone else,
the Dean and the programme coordinator included, only reads. Every move or cancel is written to the audit log with the old and new state,
the students of the group are told, and so are the group's teachers when someone else made the change.

Events: "session.rescheduled" (session_id, new_session_id), "session.cancelled" (session_id), "session.added" (session_id).
"""
import datetime

from django.core.exceptions import PermissionDenied
from django.db import transaction
from django.urls import reverse
from django.utils import timezone

from core import audit, events
from core.notify import notify
from modules.academics.models import CalendarEvent, TeachingAssignment
from modules.spaces import services as halls

from . import rules
from .models import ClassSession, Period
from .services import TEACHING_KINDS, GroupFacts, TimetableProblem, aware, session_detail


def _students_users(group):
    from modules.people.models import Student

    return [s.user for s in Student.objects.filter(id__in=group.student_ids()).select_related("user") if s.user_id]


def _teachers_except(group, user):
    """The group's teachers who have an account, without the person who made the change (they know)."""
    rows = TeachingAssignment.objects.current().filter(group=group).select_related("faculty__user")
    return [a.faculty.user for a in rows if a.faculty.user_id and (user is None or a.faculty.user_id != user.pk)]


def _who(user):
    return (user.full_name or user.email) if user is not None else "the office"


def _when(moment):
    local = timezone.localtime(moment)
    return f"{local:%a} {local.day} {local:%b}, {local:%H:%M}"


def _state(session):
    return {"status": session.status, "starts_at": session.starts_at.isoformat(), "ends_at": session.ends_at.isoformat(),
            "venue": session.venue.name if session.venue_id else ""}


def _check_change(session, user):
    """Who may change this class, and whether it can still be changed. `user=None` is a seed or a server command."""
    if user is not None and not rules.can_change_class(user, session):
        raise PermissionDenied("You do not teach this class.")
    if session.status not in ("scheduled", "extra") or session.starts_at <= timezone.now():
        raise TimetableProblem("This class has already happened, or it was moved or cancelled.")


def _check_hall(venue, starts_at, ends_at, user):
    """Raise TimetableProblem, in plain words, when this time or hall is not allowed for a moved or extra class.

    Everyone: a start and an end, the end after the start. Office staff (and a server job, `user=None`) place a class in any hall. A teacher only
    for a time that has not passed, and only in a hall that is in use, a teaching hall, not longer than its longest booking, and one their role
    may use (the hall's own rules, `spaces.services`: so a teacher cannot hold an auditorium or a hall kept for the office). No hall is fine."""
    if starts_at is None or ends_at is None:
        raise TimetableProblem("Choose a start and an end time.")
    if ends_at <= starts_at:
        raise TimetableProblem("The end time must be after the start time.")
    if user is None or rules.is_office_staff(user):
        return
    problems = []
    if starts_at <= timezone.now():
        problems.append("Choose a time that has not passed.")
    if venue is not None:
        if not venue.is_active:
            problems.append(f"{venue.name} is not in use.")
        if venue.kind not in TEACHING_KINDS:
            problems.append(f"{venue.name} is not a teaching hall.")
        problems += [text for text in (halls.duration_problem(venue, starts_at, ends_at), halls.bookable_problem(venue, user)) if text]
    if problems:
        raise TimetableProblem(" ".join(problems))


@transaction.atomic
def reschedule(session, starts_at, ends_at, venue, user=None, note=""):
    """Move one class. The old session is marked "rescheduled" and linked from the new one.

    Inputs: the dated class, the new times and hall, the person and a note for students. Only office staff and the teachers of the
    class may (PermissionDenied otherwise). Raises TimetableProblem for a class that has passed or was already changed, or for a time or hall a teacher may not use (`_check_hall`), and spaces
    HallTaken or HallBlocked if the new hall is busy. Tells the students (and the other teachers), writes the audit log with the old and
    new time and hall, publishes "session.rescheduled".
    """
    _check_change(session, user)
    _check_hall(venue, starts_at, ends_at, user)
    group = session.group
    before = _state(session)
    new = ClassSession.objects.create(group=group, date=timezone.localtime(starts_at).date(), starts_at=starts_at, ends_at=ends_at,
                                      venue=venue, status="scheduled", rescheduled_from=session, note=note)
    new.faculty.set(session.faculty.all())
    halls.release("class_session", session.id)
    if venue:
        halls.reserve(venue, starts_at, ends_at, "class_session", new.id, group.offering.course.title,
                      session_detail(group, ", ".join(f.display_name for f in session.faculty.all())), group.colour)
    session.status = "rescheduled"
    session.note = note or f"Moved to {_when(starts_at)}"
    session.save(update_fields=["status", "note", "updated_at"])
    notify(_students_users(group), f"{group.offering.course.code} moved to {_when(starts_at)}",
           f"{group.offering.course.title}{', ' + venue.name if venue else ''}. {note}".strip(), link=reverse("timetable:mine"), kind="timetable")
    notify(_teachers_except(group, user), f"{group.offering.course.code} moved to {_when(starts_at)}",
           f"{group.offering.course.title}. Changed by {_who(user)}. {note}".strip(), link=reverse("timetable:mine"), kind="timetable")
    audit.log("update", session, summary=f"Class moved: {group} to {_when(starts_at)}", actor=user,
              changes={"before": before, "after": {"status": "rescheduled", "starts_at": starts_at.isoformat(), "ends_at": ends_at.isoformat(),
                                                   "venue": venue.name if venue else "", "note": session.note}})
    events.publish("session.rescheduled", session_id=str(session.id), new_session_id=str(new.id))
    return new


@transaction.atomic
def cancel(session, user=None, note=""):
    """Cancel one class, free its hall and tell the students. Publishes "session.cancelled".

    Only office staff and the teachers of the class may (PermissionDenied otherwise). Raises TimetableProblem for a class that has
    passed or was already changed. The other teachers are told when someone else cancelled, and the audit log keeps the old and new state.
    """
    _check_change(session, user)
    before = _state(session)
    halls.release("class_session", session.id)
    session.status = "cancelled"
    session.note = note or "Class cancelled"
    session.save(update_fields=["status", "note", "updated_at"])
    group = session.group
    notify(_students_users(group), f"{group.offering.course.code} on {_when(session.starts_at)} is cancelled",
           note, link=reverse("timetable:mine"), kind="timetable")
    notify(_teachers_except(group, user), f"{group.offering.course.code} on {_when(session.starts_at)} is cancelled",
           f"Cancelled by {_who(user)}. {note}".strip(), link=reverse("timetable:mine"), kind="timetable")
    audit.log("update", session, summary=f"Class cancelled: {group} on {_when(session.starts_at)}", actor=user,
              changes={"before": before, "after": {**before, "status": "cancelled", "note": session.note}})
    events.publish("session.cancelled", session_id=str(session.id))
    return session


@transaction.atomic
def add_extra(group, starts_at, ends_at, venue, user=None, note="", faculty=None):
    """Add a one-off class. Only office staff and the teachers of the group may (PermissionDenied otherwise). A teacher may use only a time that has not
    passed and a teaching hall their role may use, for no longer than its longest booking (TimetableProblem otherwise: `_check_hall`). Publishes "session.added"."""
    if user is not None and not rules.can_add_extra(user, group):
        raise PermissionDenied("You do not teach this class.")
    _check_hall(venue, starts_at, ends_at, user)
    session = ClassSession.objects.create(group=group, date=timezone.localtime(starts_at).date(), starts_at=starts_at,
                                          ends_at=ends_at, venue=venue, status="extra", note=note or "Extra class")
    people = faculty or [a.faculty for a in group.assignments.current().select_related("faculty")]
    session.faculty.set(people)
    if venue:
        halls.reserve(venue, starts_at, ends_at, "class_session", session.id, group.offering.course.title,
                      session_detail(group, ", ".join(f.display_name for f in people)), group.colour)
    notify(_students_users(group), f"Extra {group.offering.course.code} class on {_when(starts_at)}",
           f"{venue.name if venue else 'Hall to be announced'}. {note}".strip(), link=reverse("timetable:mine"), kind="timetable")
    audit.log("create", session, summary=f"Extra class: {group} on {_when(starts_at)}", actor=user,
              changes={"before": None, "after": _state(session)})
    events.publish("session.added", session_id=str(session.id))
    return session


def suggest_slots(group, date_from=None, days=7, limit=8, user=None):
    """Slots in the next `days` days when the group, its teachers and a big-enough hall are all free. For a teacher (`user` who is not office staff)
    only the halls their role may use are offered, the same rule `add_extra` and `reschedule` check."""
    role_keys = None if user is None or rules.is_office_staff(user) else user.role_keys
    facts = GroupFacts([group])
    size = max(len(facts.students(group)), 1)
    date_from = date_from or timezone.localdate()
    skip = CalendarEvent.holidays_between(date_from, date_from + datetime.timedelta(days=days))
    now = timezone.now()
    results = []
    for offset in range(days + 1):
        day = date_from + datetime.timedelta(days=offset)
        if day.isoweekday() == 7 or day in skip:
            continue
        for period in Period.objects.order_by("order"):
            s, e = aware(day, period.starts_at), aware(day, period.ends_at)
            if s <= now:
                continue
            clash = False
            for other in ClassSession.objects.filter(status__in=["scheduled", "extra"], starts_at__lt=e, ends_at__gt=s).select_related("group"):
                if other.group_id == group.id or facts.faculty(group) & facts.faculty(other.group) \
                        or facts.sections(group) & facts.sections(other.group) or facts.students(group) & facts.students(other.group):
                    clash = True
                    break
            if clash:
                continue
            free = halls.free_venues(s, e, min_capacity=size, kinds=TEACHING_KINDS, role_keys=role_keys)
            if free:
                results.append({"starts_at": s, "ends_at": e, "period": period, "venues": free[:4]})
            if len(results) >= limit:
                return results
    return results


def mark_past_conducted():
    """Scheduled job: sessions that have ended become "conducted"."""
    return ClassSession.objects.filter(status="scheduled", ends_at__lt=timezone.now()).update(status="conducted")
