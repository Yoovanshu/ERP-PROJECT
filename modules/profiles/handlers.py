"""Reactions to events and file access rules (see core/events.py and core/files.py).

Who may open what a student uploaded to their profile:
- the student (the owner);
- office staff, for every profile file (photo, documents, change-request evidence), restricted ones included;
- a teacher, for the profile photo only, of a student in one of their classes this term;
- a programme coordinator, for the profile photo only, of a student in a programme they coordinate now (the photos on the registers
  and class lists of their programme; the permission matrix gives a coordinator the programme's students).
Nobody else. Opening a restricted file is audited as `view_restricted`, any other as `view_file`.
"""
from core import files


def _student_of(stored_file):
    """The student who owns the file (a profile upload is owned by the student's account), or None."""
    from modules.people.models import Student

    return Student.objects.filter(user_id=stored_file.owner_id).first() if stored_file.owner_id else None


def _is_current_photo(student, stored_file):
    from .selectors import photo_file

    photo = photo_file(student)
    return photo is not None and photo.pk == stored_file.pk


def _is_profile_document(student, stored_file):
    """True if the file is one of this student's profile answers (restricted answers are looked up in memory only) or the evidence
    of one of their change requests."""
    from .models import FieldChangeRequest, FormResponse
    from .services import answers_of

    if student.photo_id == stored_file.pk or FieldChangeRequest.objects.filter(response__student=student, evidence=stored_file).exists():
        return True
    wanted = str(stored_file.pk)
    return any(wanted in {str(value) for value in answers_of(response).values() if isinstance(value, str)}
               for response in FormResponse.objects.filter(student=student))


@files.access_rule(routine=True)
def teachers_see_photos_of_their_students(user, stored_file):
    """A teacher may open the profile photo of a student in one of their classes this term
    (for rosters and attendance registers). Nothing else in the profile is shared this way."""
    faculty = getattr(user, "faculty", None)
    if faculty is None or not user.has_role("faculty") or not (stored_file.mime or "").startswith("image/") or not stored_file.owner_id:
        return False
    from django.db.models import Q

    from modules.academics.models import TeachingGroup, Term, current_assignment_q

    student = _student_of(stored_file)
    if student is None or not _is_current_photo(student, stored_file):
        return False
    return (TeachingGroup.objects.filter(current_assignment_q("assignments__"), assignments__faculty=faculty, offering__term=Term.current())
            .filter(Q(sections=student.section_id) | Q(memberships__student=student)).exists())


@files.access_rule(routine=True)
def coordinators_see_photos_of_their_programme_students(user, stored_file):
    """A programme coordinator may open the profile photo of a student in a programme they coordinate now (the role's scope names the
    programme; an ended role or another programme gives nothing). Routine, like the teacher rule: a register full of photos writes one
    audit row per photo per hour. Nothing else in the profile is shared this way. Returns the student, so the audit row says whose."""
    programmes = {str(pid) for pid in user.scope_ids("programme_coordinator", "programme")}
    if not programmes or not user.has_role("programme_coordinator") or not (stored_file.mime or "").startswith("image/"):
        return False
    student = _student_of(stored_file)
    if student is None or str(student.programme_id) not in programmes or not _is_current_photo(student, stored_file):
        return False
    return student


@files.access_rule(routine=True)
def office_staff_see_profile_photos(user, stored_file):
    """Office staff open a student's profile photo (the same photo that shows on rosters and registers). Routine: a page full of
    photos writes one audit row per photo per hour, not one per page load."""
    if not user.has_role("office_staff"):
        return False
    student = _student_of(stored_file)
    return (student if student is not None and _is_current_photo(student, stored_file) else False)


@files.access_rule
def office_staff_open_profile_documents(user, stored_file):
    """Office staff open the other files in a student's profile (documents, scans, change-request evidence). Returns the student's
    record, so the audit row says whose profile it was."""
    if not user.has_role("office_staff"):
        return False
    student = _student_of(stored_file)
    return student if student is not None and _is_profile_document(student, stored_file) else False
