"""Timetable rules: build a weekly pattern (a draft), check clashes, publish it into dated class sessions.
Moving, cancelling and adding single classes afterwards is `classes.py`. Who may do what is `rules.py`: a coordinator builds drafts for
their own programmes, only office staff fill and publish, and a draft of one programme replaces only that programme's classes.

Events: "timetable.published" (version_id).
"""
import datetime
import uuid
from collections import defaultdict

from django.core.exceptions import PermissionDenied
from django.db import transaction
from django.db.models import Q
from django.utils import timezone

from core import audit, events
from modules.academics.models import CalendarEvent
from modules.spaces import services as halls
from modules.spaces.models import VenueOccupancy

from . import rules
from .models import ClassSession, TimetableEntry, TimetableVersion

TEACHING_KINDS = ["lecture_hall", "seminar_room", "lab"]


class TimetableProblem(Exception):
    """A readable reason a timetable action cannot go ahead."""


def aware(day, time):
    return timezone.make_aware(datetime.datetime.combine(day, time))


class GroupFacts:
    """Caches who is in each group (students, sections, faculty) for fast clash checks."""

    def __init__(self, groups=None):
        self._students, self._sections, self._faculty = {}, {}, {}
        for group in groups or []:
            self.load(group)

    def load(self, group):
        if group.id not in self._students:
            self._students[group.id] = set(group.student_ids())
            self._sections[group.id] = set(group.sections.values_list("id", flat=True))
            self._faculty[group.id] = set(group.assignments.current().values_list("faculty_id", flat=True))
        return group

    def students(self, group):
        return self._students[self.load(group).id]

    def sections(self, group):
        return self._sections[self.load(group).id]

    def faculty(self, group):
        return self._faculty[self.load(group).id]


def _context_entries(version):
    """The classes that stay as they are while a programme's draft is built: the published classes of the other programmes. They count
    in the clash check, so a coordinator sees a teacher, hall or student clash with another programme. Empty for a whole-department draft."""
    if not version.programme_id:
        return TimetableEntry.objects.none()
    return (TimetableEntry.objects.filter(version__term=version.term, version__status="published")
            .exclude(group__offering__programme_id=version.programme_id))


def entry_problems(version, weekday, period, group, venue=None, faculty_ids=None, exclude=None, facts=None):
    """Readable reasons an entry cannot go in this slot (empty list means it fits)."""
    facts = facts or GroupFacts()
    faculty_ids = set(faculty_ids if faculty_ids is not None else facts.faculty(group))
    problems = []
    others = (TimetableEntry.objects.filter(weekday=weekday, period=period).filter(Q(version=version) | Q(pk__in=_context_entries(version).values("pk")))
              .select_related("group__offering__course", "venue"))
    if exclude is not None:
        others = others.exclude(pk=exclude.pk)
    for other in others:
        if other.group_id == group.id:
            problems.append(f"{group} is already in this slot.")
            continue
        if venue and other.venue_id == venue.id:
            problems.append(f"{venue.name} already has {other.group.offering.course.code} then.")
        other_faculty = set(other.faculty.values_list("id", flat=True))
        if faculty_ids & other_faculty:
            problems.append(f"The same teacher already has {other.group.offering.course.code} then.")
        if facts.sections(group) & facts.sections(other.group):
            problems.append(f"This class already has {other.group.offering.course.code} then.")
        else:
            shared = facts.students(group) & facts.students(other.group)
            if shared:
                problems.append(f"{len(shared)} students are also in {other.group.offering.course.code} then.")
    size = len(facts.students(group))
    if venue and venue.capacity < size:
        problems.append(f"{venue.name} seats {venue.capacity}, but the class has {size} students.")
    return problems


def _version_state(version):
    return {"label": version.label, "status": version.status, "programme": str(version.programme) if version.programme_id else "Whole department",
            "effective_from": version.effective_from.isoformat(), "entries": version.entries.count()}


def _entry_text(entry):
    return f"{entry.get_weekday_display()} {entry.period.label}: {entry.group}" + (f", {entry.venue.name}" if entry.venue_id else "")


@transaction.atomic
def create_version(term, label, effective_from, copy_from=None, user=None, programme=None, notes=""):
    """Start a draft. Returns the TimetableVersion.

    Office staff may start any draft (with no programme it covers the whole department). A programme coordinator may start a draft only
    for one of their own programmes, and it then holds only that programme's classes. PermissionDenied for anyone else, the Dean included.
    `copy_from` copies the classes of another version (only those of `programme` when one is named); a coordinator may copy only a version
    they can see. Writes the audit log. `user=None` is a seed or a server command and is not checked.
    """
    if user is not None:
        if not rules.can_create_draft(user, programme):
            raise PermissionDenied("You cannot start a timetable draft for this programme.")
        if copy_from is not None and not rules.can_see_version(user, copy_from):
            raise PermissionDenied("You cannot copy a draft that is not yours.")
    version = TimetableVersion.objects.create(term=term, label=label, effective_from=effective_from, programme=programme, notes=notes, created_by=user)
    if copy_from:
        entries = copy_from.entries.all()
        if programme is not None:
            entries = entries.filter(group__offering__programme_id=programme.pk)
        for entry in entries:
            faculty = list(entry.faculty.all())
            entry.pk = None
            entry.id = uuid.uuid4()
            entry.version = version
            entry.save()
            entry.faculty.set(faculty)
    audit.log("create", version, actor=user, summary=f"Timetable draft started: {label}", changes={"before": None, "after": _version_state(version)})
    return version


def add_entry(version, weekday, period, group, venue=None, user=None, force=False):
    """Place a group in a slot of a draft. Returns (entry, problems). Nothing is saved if there are problems and not force.

    Only someone who may edit this draft, and only for a group the draft allows (a programme draft takes that programme's groups):
    PermissionDenied otherwise. Only office staff may force a class in over clashes. Raises ValueError for a draft that is not a draft.
    Writes the audit log.
    """
    if version.status != "draft":
        raise ValueError("Only drafts can be edited. Make a new version from this one.")
    if user is not None:
        if not rules.can_edit_draft(user, version) or not rules.editable_groups(user, version).filter(pk=group.pk).exists():
            raise PermissionDenied("This class is not in your programme.")
        force = force and rules.is_office_staff(user)
    facts = GroupFacts()
    problems = entry_problems(version, weekday, period, group, venue, facts=facts)
    if problems and not force:
        return None, problems
    entry = TimetableEntry.objects.create(version=version, weekday=weekday, period=period, group=group, venue=venue)
    entry.faculty.set(list(facts.faculty(group)))
    audit.log("update", version, actor=user, summary=f"Class placed in draft {version.label}: {_entry_text(entry)}",
              changes={"before": None, "after": {"entry": _entry_text(entry), "forced_over_clashes": bool(problems)}})
    return entry, problems


def remove_entry(entry, user=None):
    """Take a class out of a draft (a draft only: nothing has been made from the row yet). The audit log keeps what was removed.

    Only someone who may edit the draft, and only for a group the draft allows: PermissionDenied otherwise.
    """
    version = entry.version
    if version.status != "draft":
        raise ValueError("Only drafts can be edited.")
    if user is not None and (not rules.can_edit_draft(user, version) or not rules.editable_groups(user, version).filter(pk=entry.group_id).exists()):
        raise PermissionDenied("This class is not in your programme.")
    text = _entry_text(entry)
    audit.log("update", version, actor=user, summary=f"Class removed from draft {version.label}: {text}", changes={"before": {"entry": text}, "after": None})
    entry.delete()


def move_entry(entry, weekday, period, venue=None, force=False):
    facts = GroupFacts()
    problems = entry_problems(entry.version, weekday, period, entry.group, venue, exclude=entry, facts=facts)
    if problems and not force:
        return None, problems
    entry.weekday, entry.period, entry.venue = weekday, period, venue
    entry.save()
    return entry, problems


def _dates(start, end, weekday, skip):
    day = start + datetime.timedelta(days=(weekday - start.isoweekday()) % 7)
    while day <= end:
        if day not in skip:
            yield day
        day += datetime.timedelta(days=7)


def session_detail(group, faculty_names):
    names = faculty_names or group.faculty_names()
    return f"{names}, {group.label}" if names else group.label


@transaction.atomic
def publish(version, user=None):
    """Make a draft live: supersede the old version and create every dated session with its hall.

    Only office staff publish (PermissionDenied otherwise; `user=None` is a seed or a server command). A whole-department draft replaces
    the whole published timetable. A draft of one programme replaces only that programme's future classes and leaves every other
    programme's classes alone. Returns (sessions_created, warnings). Publishes "timetable.published".
    """
    if user is not None and not rules.can_publish(user):
        raise PermissionDenied("Only the office publishes a timetable.")
    if version.status == "published":
        return 0, []
    term = version.term
    start = max(version.effective_from, term.starts_on)
    now = timezone.now()
    for old in TimetableVersion.objects.filter(term=term, status="published").exclude(pk=version.pk):
        future = ClassSession.objects.filter(origin_entry__version=old, starts_at__gte=aware(start, datetime.time.min), status="scheduled")
        if version.programme_id:
            future = future.filter(origin_entry__group__offering__programme_id=version.programme_id)
        for session_id in future.values_list("id", flat=True):
            halls.release("class_session", session_id)
        future.update(status="cancelled", note="Replaced by the new timetable")
        if not version.programme_id or old.programme_id == version.programme_id:
            old.status = "superseded"
            old.save(update_fields=["status", "updated_at"])

    skip = CalendarEvent.holidays_between(start, term.ends_on)
    range_start, range_end = aware(start, datetime.time.min), aware(term.ends_on, datetime.time.max)
    busy = defaultdict(list)
    for occ in VenueOccupancy.objects.filter(status__in=halls.ACTIVE, starts_at__lt=range_end, ends_at__gt=range_start):
        busy[occ.venue_id].append((occ.starts_at, occ.ends_at))

    sessions, links, occupancies, warnings = [], [], [], []
    entries = version.entries.select_related("period", "venue", "group__offering__course", "group__offering__programme").prefetch_related("faculty")
    for entry in entries:
        faculty = list(entry.faculty.all())
        names = ", ".join(f.display_name for f in faculty)
        group = entry.group
        tone = group.colour
        for day in _dates(start, term.ends_on, entry.weekday, skip):
            s, e = aware(day, entry.period.starts_at), aware(day, entry.period.ends_at)
            session = ClassSession(id=uuid.uuid4(), group=group, date=day, starts_at=s, ends_at=e, venue=entry.venue,
                                   status="conducted" if e < now else "scheduled", origin_entry=entry)
            sessions.append(session)
            links += [ClassSession.faculty.through(classsession_id=session.id, faculty_id=f.id) for f in faculty]
            if entry.venue:
                if any(a < e and b > s for a, b in busy[entry.venue_id]):
                    warnings.append(f"{entry.venue.name} is taken on {day:%d %b} at {s:%H:%M}; {group} needs another hall that day.")
                    session.venue = None
                    continue
                busy[entry.venue_id].append((s, e))
                occupancies.append(VenueOccupancy(venue=entry.venue, starts_at=s, ends_at=e, source_type="class_session",
                                                  source_id=str(session.id), title=group.offering.course.title[:160],
                                                  detail=session_detail(group, names)[:160], tone=tone, status="confirmed"))
    ClassSession.objects.bulk_create(sessions, batch_size=500)
    ClassSession.faculty.through.objects.bulk_create(links, batch_size=1000)
    VenueOccupancy.objects.bulk_create(occupancies, batch_size=500)
    version.status = "published"
    version.published_at = timezone.now()
    version.published_by = user
    version.save(update_fields=["status", "published_at", "published_by", "updated_at"])
    audit.log("publish", version, summary=f"Timetable published: {version.label} ({len(sessions)} classes)", actor=user,
              changes={"before": {"status": "draft"}, "after": {"status": "published", "classes": len(sessions), "programme": str(version.programme) if version.programme_id else "Whole department"}})
    events.publish("timetable.published", version_id=str(version.id))
    return len(sessions), warnings
