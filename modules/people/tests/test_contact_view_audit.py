"""An ordinary view of a student's contact details leaves a routine audit entry: at most once an hour for each viewer and student."""
import datetime

import pytest
from django.urls import reverse

from core import audit
from core.models import AuditEvent


def views(student=None):
    rows = AuditEvent.objects.filter(action="view_restricted", object_type="people.Student")
    return rows.filter(object_id=str(student.pk)) if student is not None else rows


def test_opening_a_students_page_writes_one_entry_and_a_reload_in_the_hour_writes_none(client, cast):
    client.force_login(cast.office)
    url = reverse("people:student_detail", args=[cast.student.pk])
    for _ in range(3):
        assert client.get(url).status_code == 200
    [entry] = views(cast.student)
    assert entry.actor == cast.office and entry.summary == "Opened a student's contact details"
    assert cast.student.email not in f"{entry.summary} {entry.changes}" and cast.student.full_name not in f"{entry.summary} {entry.changes}"


def test_a_different_viewer_or_a_different_student_is_a_new_entry(client, cast):
    client.force_login(cast.office)
    client.get(reverse("people:student_detail", args=[cast.student.pk]))
    client.get(reverse("people:student_detail", args=[cast.student2.pk]))
    client.force_login(cast.dean)
    client.get(reverse("people:student_detail", args=[cast.student.pk]))
    assert views(cast.student).count() == 2 and views(cast.student2).count() == 1


def test_an_hour_later_the_same_viewer_leaves_another_entry(client, cast, monkeypatch):
    client.force_login(cast.office)
    url = reverse("people:student_detail", args=[cast.student.pk])
    client.get(url)
    monkeypatch.setattr(audit, "ROUTINE_WINDOW", datetime.timedelta(seconds=-1))  # "an hour later"
    client.get(url)
    assert views(cast.student).count() == 2


def test_a_coordinator_sees_the_short_record_with_no_contact_details_so_nothing_is_written(client, cast):
    client.force_login(cast.coordinator)
    assert client.get(reverse("people:student_detail", args=[cast.student.pk])).status_code == 200
    assert views().count() == 0


def test_a_page_that_is_refused_writes_nothing(client, cast):
    client.force_login(cast.instructor.user)
    assert client.get(reverse("people:student_detail", args=[cast.student.pk])).status_code == 403
    assert views().count() == 0


def test_the_files_routine_throttle_still_works_the_same_way(db, student):
    from core import file_access
    from core.models import StoredFile

    stored = StoredFile.objects.create(file="x.pdf", original_name="a.pdf", mime="application/pdf", owner=student.user)
    assert audit.seen_recently(student.user, "view_file", stored, datetime.timedelta(hours=1)) is False
    assert file_access.ROUTINE_WINDOW == datetime.timedelta(hours=1)
