"""What other modules may read from profiles. Keep these names stable: services (certificates,
ID cards) and analytics import them."""
from django.db.models import Count, Q

from .models import FormField, FormResponse


def _latest(student):
    return FormResponse.objects.filter(student=student).select_related("schema").order_by("-schema__version").first()


def status_for(student):
    """not_started, draft, submitted, needs_correction or verified."""
    response = _latest(student)
    if response is None:
        return "not_started"
    return response.status


def is_verified(student):
    return status_for(student) == "verified"


def profile_values(student):
    """Answers by key (never the restricted ones). The date of birth is the one on the student record when it has one (the single source)."""
    response = _latest(student)
    values = dict(response.data) if response else {}
    if student.date_of_birth:
        values["date_of_birth"] = student.date_of_birth.isoformat()
    return values


def missing_verified_keys(student, keys):
    """Labels of the required keys that are empty, or all of them when the profile is not verified yet."""
    response = _latest(student)
    if not keys:
        return [] if response and response.status == "verified" else ["Verified profile"]
    labels = dict(FormField.objects.filter(key__in=keys).values_list("key", "label"))
    if response is None or response.status != "verified":
        return [labels.get(k, k.replace("_", " ").capitalize()) for k in keys]
    answers = profile_values(student)
    return [labels.get(k, k) for k in keys if answers.get(k) in (None, "", [], {})]


def photo_file(student):
    """The student's profile photo as a StoredFile, or None. The photo answer is the id of a file the student uploaded, so it counts only when that file is
    the student's own (its owner is the student's account). An id that is not a file id, or points at somebody else's file, gives None, never an error
    and never another person's file. With no photo answer, the photo on the student record is used."""
    from django.core.exceptions import ValidationError

    from core.models import StoredFile

    values = profile_values(student)
    file_id = values.get("photo")
    if file_id:
        if not student.user_id:
            return None
        try:
            return StoredFile.objects.filter(pk=file_id, owner_id=student.user_id).first()
        except (ValidationError, ValueError, TypeError):
            return None
    return student.photo


def completion_by_section():
    """Counts per section: not started, draft, submitted, needs correction, verified. Three queries however many sections there are."""
    from collections import defaultdict

    from modules.academics.models import Section
    from modules.people.models import Student

    sections = list(Section.objects.filter(batch__status="active").select_related("batch__programme"))
    students = Student.objects.filter(section__in=sections, status="active")
    totals = dict(students.values_list("section_id").annotate(n=Count("id")))
    by_section = defaultdict(dict)
    for section_id, status, n in (FormResponse.objects.filter(student__in=students).values_list("student__section_id", "status").annotate(n=Count("id"))):
        by_section[section_id][status] = n
    rows = []
    for section in sections:
        total = totals.get(section.pk, 0)
        if not total:
            continue
        counts = by_section[section.pk]
        started = sum(counts.values())
        rows.append({"section": section, "total": total, "not_started": total - started, **{k: counts.get(k, 0) for k in
                     ("draft", "submitted", "needs_correction", "verified")}})
    return rows
