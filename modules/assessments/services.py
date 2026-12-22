"""Internal assessment rules: components that add up to 100%, the marks grid (with paste from Excel),
releasing a component to the students of a group, locking and unlocking an offering.

Who may do each of these is `rules.py`. A person who may not gets `PermissionDenied` (a 403 page); a reason that is about the
state of the marks (locked, weights, a bad mark) is a `MarksProblem`, which the page shows as a message. Reading is in `selectors.py`.

Events: "marks.released" (component_id), "marks.locked" (offering_id).
"""
from decimal import Decimal, InvalidOperation

from django.conf import settings
from django.core.exceptions import PermissionDenied
from django.db import transaction
from django.urls import reverse
from django.utils import timezone

from core import audit, events
from core.models import User
from core.notify import notify
from modules.academics import access
from modules.academics.models import TeachingGroup

from . import rules
from .models import AssessmentComponent, ComponentRelease, Mark, MarkLock


class MarksProblem(Exception):
    """A readable reason a marks action cannot go ahead."""


def internal_max():
    return settings.FCB.get("INTERNAL_MAX_MARKS", 30)


def active_lock(offering):
    """The lock that is in force on the offering's marks, or None. A lock that was lifted is history, not a lock."""
    return MarkLock.objects.filter(offering=offering, unlocked_at__isnull=True).first()


def is_locked(offering):
    return MarkLock.objects.filter(offering=offering, unlocked_at__isnull=True).exists()


def teaches(user, offering):
    return rules.teaches(user, offering)


def weight_total(offering):
    return sum((c.weight for c in offering.components.all()), Decimal(0))


def _text(value):
    """A number as plain text with no trailing zeros ("12", "15.5"), the same whether it was just typed or read back; "" when empty."""
    return "" if value is None else format(Decimal(value).normalize(), "f")


# --- components -------------------------------------------------------------------------------

@transaction.atomic
def save_component(offering, user, name, max_marks, weight, component=None):
    """Add or change an assessment component (name, maximum, weight).

    Inputs: the course, the person, the values, and the component when changing one. Only an instructor of a group of the course
    may do it. Raises PermissionDenied for anyone else and MarksProblem when marks are locked, the component belongs to another
    course, or the weights would pass 100%. Writes the audit log with the old and new values.
    """
    if not rules.can_set_components(user, offering):
        raise PermissionDenied("Only an instructor of this course sets its components.")
    if component is not None and component.offering_id != offering.pk:
        raise MarksProblem("That component belongs to another course.")
    if is_locked(offering):
        raise MarksProblem("Marks are locked for this course.")
    others = sum((c.weight for c in offering.components.exclude(pk=getattr(component, "pk", None))), Decimal(0))
    if others + Decimal(weight) > 100:
        raise MarksProblem(f"The weights would add up to more than 100% ({others + Decimal(weight)}%).")
    before = {"name": component.name, "max_marks": _text(component.max_marks), "weight": _text(component.weight)} if component else None
    component = component or AssessmentComponent(offering=offering, order=offering.components.count())
    component.name, component.max_marks, component.weight = name.strip(), Decimal(max_marks), Decimal(weight)
    component.save()
    audit.log("update" if before else "create", component, summary=f"Assessment component saved: {component}", actor=user,
              changes={"before": before, "after": {"name": component.name, "max_marks": _text(component.max_marks), "weight": _text(component.weight)}})
    return component


# --- marks ----------------------------------------------------------------------------------------

def parse_mark(raw, component):
    """"18", "18.5", "AB" (absent) or "" (not entered). Returns (value, absent). Raises MarksProblem."""
    text = (raw or "").strip().upper()
    if text in ("", "-"):
        return None, False
    if text in ("AB", "A", "ABSENT"):
        return None, True
    try:
        value = Decimal(text.replace(",", "."))
    except InvalidOperation:
        raise MarksProblem(f"“{raw}” is not a mark. Use a number, or AB for absent.")
    if value < 0 or value > component.max_marks:
        raise MarksProblem(f"{value} is outside 0 to {component.max_marks} for {component.name}.")
    return value.quantize(Decimal("0.1")), False


def enterable_students(offering, user):
    """The students whose marks this person may enter: everyone in the groups they are assigned to (instructor, co-instructor or tutor)."""
    from modules.people.models import Student

    ids = set()
    for group in access.groups_taught(user, offering):
        ids |= group.student_ids()
    return Student.objects.filter(pk__in=ids).select_related("programme", "batch", "section").order_by("full_name")


@transaction.atomic
def save_grid(offering, user, cells):
    """Save many marks at once. `cells` maps (student_id, component_id) to the typed text.

    Only a teacher of a group may enter marks, and only for that group's students. Raises PermissionDenied for anyone else,
    and MarksProblem when marks are locked, when a cell is for a student outside the person's groups or a component of another
    course, or when a mark is not valid. All or nothing: one bad cell stops the save and names the cell. Returns how many marks
    changed. Writes one audit entry per component with the old and new value for each student whose mark changed
    (`changes={"before": {student_id: old}, "after": {student_id: new}}`); `Mark.entered_by` is the latest editor.
    """
    allowed = {str(s.pk): s for s in enterable_students(offering, user)}
    if not allowed and not access.teaches_offering(user, offering):
        raise PermissionDenied("Only the teachers of a group enter its marks.")
    if is_locked(offering):
        raise MarksProblem("Marks are locked for this course. Ask the programme coordinator to unlock them.")
    components = {str(c.pk): c for c in offering.components.all()}
    existing = {(str(m.student_id), str(m.component_id)): m for m in Mark.objects.filter(component__offering=offering)}
    before, after, changed = {}, {}, 0
    for (student_id, component_id), raw in cells.items():
        if component_id not in components:
            raise MarksProblem("A mark was sent for a component that is not part of this course.")
        if student_id not in allowed:
            raise MarksProblem("A mark was sent for a student who is not in a group you teach. Nothing was saved.")
        component = components[component_id]
        try:
            value, absent = parse_mark(raw, component)
        except MarksProblem as exc:
            raise MarksProblem(f"{allowed[student_id].full_name}, {component.name}: {exc}")
        mark = existing.get((student_id, component_id))
        old = "AB" if mark and mark.absent else _text(mark.marks) if mark else ""
        new = "AB" if absent else _text(value)
        if mark is None:
            if value is None and not absent:
                continue
            Mark.objects.create(component=component, student=allowed[student_id], marks=value, absent=absent, entered_by=user)
        elif mark.marks != value or mark.absent != absent:
            mark.marks, mark.absent, mark.entered_by = value, absent, user
            mark.save(update_fields=["marks", "absent", "entered_by", "updated_at"])
        else:
            continue
        changed += 1
        before.setdefault(component_id, {})[student_id] = old
        after.setdefault(component_id, {})[student_id] = new
    for component_id in after:
        audit.log("update", components[component_id], actor=user, summary=f"{len(after[component_id])} marks saved for {components[component_id]}",
                  changes={"before": before[component_id], "after": after[component_id]})
    return changed


# --- release, lock, unlock ------------------------------------------------------------------------

def _release_to_groups(component, groups, user):
    """Release `component` to each group that does not have it yet. Returns the groups newly released. Tells their students."""
    newly = []
    for group in groups:
        _, created = ComponentRelease.objects.get_or_create(component=component, group=group, defaults={"released_by": user})
        if created:
            newly.append(group)
    if not newly:
        return newly
    if component.released_at is None:
        component.released_at = timezone.now()
        component.save(update_fields=["released_at", "updated_at"])
    ids = set()
    for group in newly:
        ids |= group.student_ids()
    users = User.objects.filter(student__in=ids, student__marks__component=component).distinct()
    notify(users, f"Marks out: {component.offering.course.title}", component.name, link=reverse("assessments:mine"), kind="marks")
    audit.log("publish", component, summary=f"Marks released: {component} to {', '.join(str(g) for g in newly)}", actor=user,
              changes={"before": {"released_to": []}, "after": {"released_to": [str(g) for g in newly]}})
    events.publish("marks.released", component_id=str(component.id))
    return newly


def release(component, user, groups=None):
    """Let the students of some groups see this component's marks. Returns the groups newly released (empty when already out).

    Only the instructor (or co-instructor) of a group releases that group's marks: a tutor cannot, and a teacher of one group
    cannot release another group of the same course. With no `groups` the person releases every group they instruct. Raises
    PermissionDenied when they instruct none of the groups asked for. Notifies the students and writes the audit log.
    """
    offering = component.offering
    if groups is None:
        groups = list(access.groups_instructed(user, offering))
    else:
        groups = list(groups)
        if any(g.offering_id != offering.pk or not rules.can_release(user, g) for g in groups):
            raise PermissionDenied("Only the instructor of a group releases its marks.")
    if not groups:
        raise PermissionDenied("Only the instructor of a group releases its marks.")
    return _release_to_groups(component, groups, user)


@transaction.atomic
def lock(offering, user, note=""):
    """Final: every component is released to every group and nothing can change until the coordinator unlocks it.

    Only the coordinator of a programme the course belongs to may lock. Raises PermissionDenied for anyone else and MarksProblem
    when the weights do not add up to 100%. Locking an already locked course returns the lock. Writes the audit log, publishes
    "marks.locked".
    """
    if not rules.can_lock(user, offering):
        raise PermissionDenied("Only the coordinator of this programme locks marks.")
    current = active_lock(offering)
    if current:
        return current
    if weight_total(offering) != 100:
        raise MarksProblem("The component weights must add up to 100% before locking.")
    groups = list(TeachingGroup.objects.filter(offering=offering))
    for component in offering.components.all():
        _release_to_groups(component, groups, user)
    lock_row = MarkLock.objects.create(offering=offering, locked_by=user, note=note[:200])
    audit.log("approve", offering, summary=f"Marks locked for {offering}", actor=user,
              changes={"before": {"locked": False}, "after": {"locked": True, "locked_by": user.email, "note": note[:200]}})
    events.publish("marks.locked", offering_id=str(offering.id))
    return lock_row


@transaction.atomic
def unlock(offering, user, reason):
    """Lift the lock so teachers can correct marks. The lock row is kept: who locked, who unlocked, when and why.

    Only the coordinator of a programme the course belongs to may unlock. Raises PermissionDenied for anyone else and MarksProblem
    when no reason is given or the marks are not locked. Locking again later makes a new lock row. Writes the audit log.
    """
    if not rules.can_lock(user, offering):
        raise PermissionDenied("Only the coordinator of this programme unlocks marks.")
    if not reason.strip():
        raise MarksProblem("Give a reason for unlocking; it is kept in the audit log.")
    current = active_lock(offering)
    if current is None:
        raise MarksProblem("These marks are not locked.")
    current.unlocked_at, current.unlocked_by, current.unlock_reason = timezone.now(), user, reason.strip()[:200]
    current.save(update_fields=["unlocked_at", "unlocked_by", "unlock_reason", "updated_at"])
    audit.log("update", offering, summary=f"Marks unlocked for {offering}: {reason.strip()}"[:255], actor=user,
              changes={"before": {"locked": True, "locked_by": current.locked_by.email if current.locked_by_id else ""},
                       "after": {"locked": False, "unlocked_by": user.email, "reason": reason.strip()[:200]}})
    return current
