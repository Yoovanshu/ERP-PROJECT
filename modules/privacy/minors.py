"""Students under 18.

The ONE source of a student's date of birth is `Student.date_of_birth` (the student import, or the office on the student record; a verified profile
fills it only when it is empty). Whether a student is under 18 is worked out from it every time, so the flag ends by itself on the 18th birthday.

    minors.is_minor(user)         True for a student whose date of birth says under 18
    minors.students()             the students under 18, youngest first (for the officer's list and the check command)
    minors.counts()               {"total": n, "with_guardian_consent": n} for the quarterly report: counts, never names
"""
from modules.people import rules
from modules.people.models import Student

from .models import ConsentRecord


def is_minor(user, today=None):
    """True when `user` has a student record whose date of birth says under 18. A person with no student record, or no date of birth, is not flagged."""
    student = getattr(user, "student", None)
    return student is not None and rules.is_under_18(student.date_of_birth, today)


def students(today=None):
    """The student records of people under 18 today, youngest first, with what the officer's list shows."""
    return Student.objects.filter(date_of_birth__gt=rules.adult_cutoff(today)).select_related("programme", "batch", "user").order_by("-date_of_birth", "full_name")


def guardian_consents(user):
    """The consents a parent or guardian gave for this person that are still in force, newest first."""
    return ConsentRecord.objects.filter(user=user, how="guardian", withdrawn_at__isnull=True).order_by("-given_at")


def counts(today=None):
    """Numbers for the officer's quarterly report: how many students are under 18 and how many of them have a guardian's consent in force."""
    found = students(today)
    with_consent = ConsentRecord.objects.filter(user__student__in=found, how="guardian", withdrawn_at__isnull=True).values("user").distinct().count()
    return {"total": found.count(), "with_guardian_consent": with_consent}
