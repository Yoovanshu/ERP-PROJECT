"""Academic structure rules: current term, offerings from the programme structure, batch promotion, teacher assignment.

Only office staff change the academic structure (docs/security/permission-matrix.md); the Dean reads it. Every function here that takes
`by` refuses anyone who is not office staff with PermissionDenied (a 403 page); `by=None` is a seed or a server command and is not checked.
Every change writes the audit log with the old and new values.
"""
from django.core.exceptions import PermissionDenied
from django.db import transaction
from django.urls import reverse
from django.utils import timezone

from core import audit, roles
from core.notify import notify

from . import access
from .models import AcademicYear, Batch, CourseOffering, ProgrammeCourse, Section, TeachingAssignment, TeachingGroup, Term


def require_office_staff(by):
    """Refuse anyone but office staff. `by=None` (a seed or a server command) is let through."""
    if by is not None and not access.is_office_staff(by):
        raise PermissionDenied("Only the office changes the academic structure.")


def _text(value):
    return "" if value is None else str(value)


def form_changes(form):
    """The old and new value of every field a saved form changed, as `{"before": {...}, "after": {...}}`, for the audit log."""
    changed = form.changed_data
    return {"before": {name: _text(form.initial.get(name)) for name in changed}, "after": {name: _text(form.cleaned_data.get(name)) for name in changed}}


@transaction.atomic
def set_current_term(term, by=None):
    """Make one term (and its academic year) current. Returns the term. Office staff only (PermissionDenied otherwise)."""
    require_office_staff(by)
    previous = Term.current()
    Term.objects.exclude(pk=term.pk).update(is_current=False)
    AcademicYear.objects.exclude(pk=term.academic_year_id).update(is_current=False)
    Term.objects.filter(pk=term.pk).update(is_current=True)
    AcademicYear.objects.filter(pk=term.academic_year_id).update(is_current=True)
    audit.log("update", term, summary=f"Current term set to {term}", actor=by,
              changes={"before": {"current_term": _text(previous)}, "after": {"current_term": _text(term)}})
    return term


@transaction.atomic
def create_offerings_from_structure(term, by=None):
    """For every active section, offer this semester's mandatory courses with one group per section.

    Safe to run twice: existing offerings and groups are reused. Returns (offerings, groups) created. Office staff only.
    """
    require_office_staff(by)
    made_offerings = made_groups = 0
    on = term.starts_on
    for section in Section.objects.filter(batch__status="active").select_related("batch__programme"):
        programme = section.batch.programme
        if programme.level == "doctoral" or not programme.has_timetable:
            continue
        semester = section.batch.current_semester(on)
        for pc in ProgrammeCourse.objects.filter(programme=programme, term_number=semester, is_mandatory=True).select_related("course"):
            offering, created = CourseOffering.objects.get_or_create(course=pc.course, term=term, programme=programme)
            made_offerings += created
            group, created = TeachingGroup.objects.get_or_create(offering=offering, label=str(section), defaults={"capacity": section.capacity})
            if created:
                group.sections.add(section)
                made_groups += 1
    audit.log("create", term, summary=f"Offerings created from structure: {made_offerings} offerings, {made_groups} groups", actor=by,
              changes={"before": None, "after": {"offerings": made_offerings, "groups": made_groups}})
    return made_offerings, made_groups


def promotion_preview(today=None):
    """Batches that have finished (expected end year reached by July) and would become alumni."""
    today = today or timezone.localdate()
    cutoff = today.year if today.month >= 7 else today.year - 1
    return list(Batch.objects.filter(status="active", expected_end_year__lte=cutoff).select_related("programme"))


@transaction.atomic
def promote_batches(by=None, today=None):
    """End of year: finished batches become alumni and their active students graduate. Returns batches changed. Office staff only."""
    from modules.people.models import Student, StudentStatusHistory

    require_office_staff(by)
    batches = promotion_preview(today)
    for batch in batches:
        graduating = list(Student.objects.filter(batch=batch, status="active"))
        for student in graduating:
            StudentStatusHistory.objects.create(student=student, from_status="active", to_status="graduated", reason="Batch completed", changed_by=by)
        Student.objects.filter(batch=batch, status="active").update(status="graduated")
        batch.status = "alumni"
        batch.save(update_fields=["status", "updated_at"])
        audit.log("update", batch, summary=f"{batch} moved to alumni", actor=by,
                  changes={"before": {"batch_status": "active", "students_active": len(graduating)}, "after": {"batch_status": "alumni", "students_graduated": len(graduating)}})
    return batches


@transaction.atomic
def add_batch(form, by=None):
    """Save a valid BatchForm and make its sections. Returns the batch. Office staff only. The audit log keeps the new values."""
    require_office_staff(by)
    batch = form.save()
    labels = [s.strip() for s in form.cleaned_data["sections"].split(",") if s.strip()] or [""]
    for label in labels:
        Section.objects.get_or_create(batch=batch, label=label)
    audit.log("create", batch, actor=by, changes={"before": None, "after": {"programme": str(batch.programme), "batch": batch.label, "sections": labels}})
    return batch


# --- teachers on groups ---------------------------------------------------------------------------------

def _tell_teacher_change(group, by, now_teaches=None, no_longer=None):
    """Tell the teacher who now teaches a group, the one who no longer does, and the coordinators of every programme the group belongs
    to (role dates honoured, `core.roles.holders`). The person who made the change is not told about their own act."""
    course = group.offering.course.title
    link = reverse("academics:my_teaching")
    for faculty, title in ((now_teaches, f"You now teach {course}"), (no_longer, f"You no longer teach {course}")):
        if faculty is not None and faculty.user_id and (by is None or faculty.user_id != by.pk):
            notify([faculty.user], title, f"{group}. Changed by the office.", link=link, kind="academics")
    coordinators = {}
    for programme_id in access.programme_ids_of_group(group):
        for person in roles.holders("programme_coordinator", "programme", programme_id):
            coordinators[person.pk] = person
    if by is not None:
        coordinators.pop(by.pk, None)
    new_name = now_teaches.display_name if now_teaches else "nobody"
    old_name = no_longer.display_name if no_longer else "nobody"
    notify(list(coordinators.values()), f"Teacher changed: {course}", f"{group}. Now: {new_name}. Before: {old_name}.", link=link, kind="academics")


@transaction.atomic
def assign_teacher(group, faculty, by=None):
    """Make `faculty` the instructor of a group, in place of whoever was. Returns the assignment. Office staff only.

    There is one current instructor row per group. The old instructor is taken off (their row gets an end date and stays as history;
    nothing is deleted). A tutor or co-instructor keeps their own row; if the new instructor already has one, it becomes the instructor
    row. A teacher who was taken off the group earlier and is put back gets the SAME row opened again (end date cleared, role set):
    each stint is kept, with its dates, in the group's audit log. The new and the old teacher and the coordinators of the group's
    programmes are told. Assigning the person who is the instructor already changes nothing.
    """
    require_office_staff(by)
    if faculty.user_id and not faculty.user.is_active:
        raise ValueError(f"{faculty.display_name}'s account is switched off, so they cannot be given a class.")
    today = timezone.localdate()
    current = TeachingAssignment.objects.current().filter(group=group, role="instructor").select_related("faculty").first()
    if current and current.faculty_id == faculty.pk:
        return current
    own = TeachingAssignment.objects.filter(group=group, faculty=faculty).first()  # any row, current or ended: one row per teacher and group
    reopened = own is not None and own.ended_on is not None and own.ended_on <= today
    before = {"instructor": current.faculty.display_name if current else "",
              "new_teacher_had_role": "" if own is None or reopened else own.role,
              "new_teacher_was_taken_off_on": own.ended_on.isoformat() if reopened else ""}
    old_faculty = current.faculty if current else None
    if current:
        current.ended_on = today
        current.save(update_fields=["ended_on", "updated_at"])
    if own is not None:  # on this group already: promote the current row, or open the ended one again
        own.role, own.ended_on = "instructor", None
        own.save(update_fields=["role", "ended_on", "updated_at"])
        row = own
    else:
        row = TeachingAssignment.objects.create(group=group, faculty=faculty, role="instructor")
    audit.log("update", group, summary=f"{faculty} now teaches {group}", actor=by,
              changes={"before": before, "after": {"instructor": faculty.display_name}})
    _tell_teacher_change(group, by, now_teaches=faculty, no_longer=old_faculty)
    return row


@transaction.atomic
def remove_teacher(group, by=None, faculty=None):
    """Take a teacher off a group (the instructor when `faculty` is not given). Returns True if someone was taken off. Office staff only.

    The assignment is ended, never deleted: its end date becomes today, so the teacher loses their rights on the group at once and the
    row stays as history. The audit log keeps the teacher, the role and the end date. The teacher and the coordinators of the group's
    programmes are told.
    """
    require_office_staff(by)
    rows = TeachingAssignment.objects.current().filter(group=group).select_related("faculty")
    row = rows.filter(faculty=faculty).first() if faculty else rows.filter(role="instructor").first()
    if row is None:
        return False
    today = timezone.localdate()
    person, role = row.faculty, row.role
    row.ended_on = today
    row.save(update_fields=["ended_on", "updated_at"])
    audit.log("update", group, summary=f"{person} no longer teaches {group}", actor=by,
              changes={"before": {"teacher": person.display_name, "role": role, "ended_on": ""}, "after": {"teacher": "", "ended_on": today.isoformat()}})
    _tell_teacher_change(group, by, no_longer=person)
    return True
