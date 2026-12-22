"""Read-only queries for internal marks: who is in a course, what each person may see, totals, the grid.

What a person sees follows `rules.py`: teachers see their groups' marks (drafts included), coordinators see their programmes'
courses, office staff and the Dean see only marks that were released to the student's group (or every mark once the course is locked).
"""
from decimal import ROUND_HALF_UP, Decimal

from django.db.models import Count

from modules.academics import access
from modules.academics.models import TeachingGroup
from modules.academics.selectors import students_in_groups
from modules.people.models import Student

from . import rules
from .models import AssessmentComponent, ComponentRelease, Mark, MarkLock
from .services import active_lock, enterable_students, internal_max, is_locked


def students_for(offering, user=None):
    """Everyone this person may see in the course: all groups for a coordinator, the office and the Dean, else the groups they teach."""
    groups = offering.groups.all()
    if user is not None and rules.teaches(user, offering) and not rules.coordinates(user, offering):
        groups = access.groups_taught(user, offering)
    ids = set()
    for group in groups:
        ids |= group.student_ids()
    return Student.objects.filter(pk__in=ids).select_related("programme", "batch", "section").order_by("full_name")


def _released_groups(offering):
    """{component_id: set of group ids the component was released to}."""
    found = {}
    for component_id, group_id in ComponentRelease.objects.filter(component__offering=offering).values_list("component_id", "group_id"):
        found.setdefault(component_id, set()).add(group_id)
    return found


def _groups_of_students(offering):
    """{student_id: set of group ids} for the students of the course."""
    found = {}
    for group in offering.groups.all():
        for student_id in group.student_ids():
            found.setdefault(student_id, set()).add(group.pk)
    return found


def visible_component_ids(student, offering):
    """The components whose marks this student may see: all of them once locked, else those released to a group they are in."""
    if is_locked(offering):
        return {c.pk for c in offering.components.all()}
    groups = _groups_of_students(offering).get(student.pk, set())
    return {cid for cid, released in _released_groups(offering).items() if released & groups}


def released_mark_ids(student):
    """The ids of the student's marks that the student may see (the component was released to their group, or the course is locked).

    The rest are drafts a teacher has typed but not released. Used by the student's own download, so it shows what the Marks page shows."""
    shown, ids = {}, set()
    for mark in Mark.objects.filter(student=student).select_related("component__offering"):
        offering = mark.component.offering
        if offering.pk not in shown:
            shown[offering.pk] = visible_component_ids(student, offering)
        if mark.component_id in shown[offering.pk]:
            ids.add(mark.pk)
    return ids


# --- totals ---------------------------------------------------------------------------------------

def _weighted(marks_by_component, components):
    score, any_mark = Decimal(0), False
    for component in components:
        mark = marks_by_component.get(component.pk)
        if mark is None:
            continue
        if mark.marks is not None:
            score += mark.marks / component.max_marks * component.weight
            any_mark = True
        elif mark.absent:
            any_mark = True
    if not any_mark:
        return None
    return (score * internal_max() / 100).quantize(Decimal("0.1"), rounding=ROUND_HALF_UP)


def total_for(student, offering, released_only=False):
    """Internal total out of INTERNAL_MAX_MARKS, or None if nothing is entered (or released)."""
    components = list(offering.components.all())
    if released_only:
        visible = visible_component_ids(student, offering)
        components = [c for c in components if c.pk in visible]
    marks = {m.component_id: m for m in Mark.objects.filter(student=student, component__in=components)}
    return _weighted(marks, components)


def student_views(student, groups):
    """`student_view` for every course the student is in, from their teaching groups, in five queries however many courses there are
    (the marks page and the subjects page used to ask the database about each course in turn): {offering id: the dict `student_view` gives}.

    `groups` are the teaching groups the student sits in (`academics.selectors.groups_for_student`), each with its offering loaded."""
    groups = list(groups)
    offerings = {group.offering_id: group.offering for group in groups}
    ids = list(offerings)
    components = {}
    for component in AssessmentComponent.objects.filter(offering_id__in=ids):
        components.setdefault(component.offering_id, []).append(component)
    locked = set(MarkLock.objects.filter(offering_id__in=ids, unlocked_at__isnull=True).values_list("offering_id", flat=True))
    my_groups = {}
    for group in groups:
        my_groups.setdefault(group.offering_id, set()).add(group.pk)
    released = {}
    for component_id, group_id in ComponentRelease.objects.filter(component__offering_id__in=ids).values_list("component_id", "group_id"):
        released.setdefault(component_id, set()).add(group_id)
    marks = {m.component_id: m for m in Mark.objects.filter(student=student, component__offering_id__in=ids)}
    views = {}
    for offering_id, offering in offerings.items():
        mine = sorted(components.get(offering_id, []), key=lambda c: (c.order, c.name))
        is_locked_now = offering_id in locked
        shown = mine if is_locked_now else [c for c in mine if released.get(c.pk, set()) & my_groups[offering_id]]
        shown_marks = {c.pk: marks[c.pk] for c in shown if c.pk in marks}
        views[offering_id] = {"offering": offering, "locked": is_locked_now, "rows": [(c, shown_marks.get(c.pk)) for c in shown],
                              "total": _weighted(shown_marks, shown) if is_locked_now else None, "pending": len(mine) - len(shown)}
    return views


def student_view(student, offering):
    """What a student may see for one course: released components with their marks, and the total (once locked).

    For one course. A page that shows several uses `student_views`, which gives the same answers in far fewer queries."""
    locked = is_locked(offering)
    visible = visible_component_ids(student, offering)
    components = [c for c in offering.components.all() if c.pk in visible]
    marks = {m.component_id: m for m in Mark.objects.filter(student=student, component__in=components)}
    return {"offering": offering, "locked": locked, "rows": [(c, marks.get(c.pk)) for c in components],
            "total": _weighted(marks, components) if locked else None, "pending": offering.components.count() - len(components)}


# --- the course page --------------------------------------------------------------------------------

def component_rows(offering, user):
    """Each component with how many groups it is released to, and whether this person may release it to more."""
    released = _released_groups(offering)
    groups = list(offering.groups.all())
    instructed = {g.pk for g in access.groups_instructed(user, offering)}
    return [{"component": c, "released": len(released.get(c.pk, ())), "groups": len(groups),
             "can_release": bool(instructed - released.get(c.pk, set()))} for c in offering.components.all()]


def grid(offering, user):
    """Rows for the marks grid: [{"student", "marks": {component_id: Mark}, "total", "editable"}] for the students this person may see.

    A teacher or coordinator sees entered marks, drafts included, and a teacher can change the rows of their own groups
    (`editable`). Office staff and the Dean see only the marks released to the student's group, until the course is locked.
    """
    components = list(offering.components.all())
    full = rules.sees_draft_marks(user, offering)
    editable_ids = {s.pk for s in enterable_students(offering, user)} if rules.teaches(user, offering) else set()
    marks = {}
    for mark in Mark.objects.filter(component__offering=offering):
        marks.setdefault(mark.student_id, {})[mark.component_id] = mark
    rows = []
    for student in students_for(offering, user):
        mine = marks.get(student.pk, {})
        if not full:
            visible = visible_component_ids(student, offering)
            mine = {cid: m for cid, m in mine.items() if cid in visible}
        total = _weighted(mine, components)
        rows.append({"student": student, "marks": mine, "total": total, "editable": student.pk in editable_ids})
    return components, rows


def statuses(offerings):
    """`status` for many courses at once: components, weights, how much is entered, locked, released. Six queries, however many courses.

    A list page (every course of the term) used to ask the database about each course in turn: its components, its groups, the members of each
    group, the marks of each component and its lock. With a hundred courses that was seven hundred queries."""
    offerings = list(offerings)
    ids = [offering.pk for offering in offerings]
    components = {}
    for component in AssessmentComponent.objects.filter(offering_id__in=ids):
        components.setdefault(component.offering_id, []).append(component)
    entered = {row["component__offering"]: row["n"] for row in Mark.objects.filter(component__offering_id__in=ids)
               .exclude(marks__isnull=True, absent=False).values("component__offering").annotate(n=Count("id"))}
    locks = {lock.offering_id: lock for lock in MarkLock.objects.filter(offering_id__in=ids, unlocked_at__isnull=True)}
    groups = list(TeachingGroup.objects.filter(offering_id__in=ids))
    members = students_in_groups(groups)
    class_size = {}
    for group in groups:
        class_size.setdefault(group.offering_id, set()).update(members[group.pk])
    rows = []
    for offering in offerings:
        mine = components.get(offering.pk, [])
        rows.append({"offering": offering, "components": len(mine), "weights": sum(c.weight for c in mine), "entered": entered.get(offering.pk, 0),
                     "expected": len(class_size.get(offering.pk, ())) * len(mine), "locked": offering.pk in locks,
                     "released": sum(1 for c in mine if c.released_at), "lock": locks.get(offering.pk)})
    return rows


def status(offering):
    """A summary of one course for the lists (see `statuses`)."""
    return statuses([offering])[0]
