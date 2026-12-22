"""Who opens a student's profile photo: the student, office staff, a teacher of the student's class, and a coordinator of the student's programme.

The register and the class list show the photo of every student, so every person who may open that page must be able to open the photos on it.
Each open by someone else is recorded once an hour (a "routine" rule), and everyone else is refused.
"""
import pytest
from django.urls import reverse

from core import file_access
from core.models import AuditEvent, StoredFile
from core.tests.samples import picture, upload
from modules.academics.tests.cast import make_cast


@pytest.fixture
def cast(structure, faculty, student, make_user):
    return make_cast(make_user, structure, faculty, student)


@pytest.fixture
def photo(cast):
    """The profile photo of the MBA (BA) student."""
    stored = StoredFile.from_upload(upload("me.png", picture("PNG"), "image/png"), owner=cast.student.user)
    cast.student.photo = stored
    cast.student.save(update_fields=["photo"])
    return stored


def opens(person, stored):
    person.clear_role_cache()
    return stored.can_view(person)


def audit_rows(stored, person):
    return AuditEvent.objects.filter(object_type="core.StoredFile", object_id=str(stored.pk), actor=person)


def test_the_coordinator_of_the_students_programme_opens_the_photo(cast, photo):
    assert opens(cast.coordinator, photo)
    assert opens(cast.teaching_coordinator.user, photo)  # a coordinator who also teaches (here, a different group) still counts as one


def test_a_coordinator_of_another_programme_and_one_whose_role_ended_are_refused(cast, photo):
    assert not opens(cast.other_coordinator, photo)
    assert not opens(cast.ended_coordinator, photo)


def test_the_second_programme_coordinator_opens_the_photo_of_a_student_in_that_programme_only(cast, photo):
    other = StoredFile.from_upload(upload("ravi.png", picture("PNG"), "image/png"), owner=cast.student2.user)
    cast.student2.photo = other
    cast.student2.save(update_fields=["photo"])
    assert opens(cast.other_coordinator, other) and not opens(cast.coordinator, other)


def test_a_coordinator_opens_only_the_photo_not_other_files_of_the_student(cast, photo):
    document = StoredFile.from_upload(upload("proof.png", picture("PNG"), "image/png"), owner=cast.student.user)  # not the current photo
    assert not opens(cast.coordinator, document)


def test_nobody_else_in_the_cast_gains_access(cast, photo):
    assert opens(cast.office, photo) and opens(cast.instructor.user, photo)  # office staff and the teacher of the class, as before
    for person in (cast.other_teacher.user, cast.dean, cast.admin, cast.outsider, cast.student2.user):
        assert not opens(person, photo), person


def test_a_switched_off_coordinator_opens_nothing(cast, photo):
    cast.coordinator.is_active = False
    cast.coordinator.save(update_fields=["is_active"])
    assert not opens(cast.coordinator, photo)


def test_the_open_is_recorded_once_an_hour_and_the_page_serves_the_file(cast, photo, client):
    client.force_login(cast.coordinator)
    url = reverse("core:stored_file", args=[photo.pk])
    for _ in range(3):
        response = client.get(url)
        assert response.status_code == 200
        b"".join(response.streaming_content)
    rows = audit_rows(photo, cast.coordinator)
    assert rows.count() == 1 and rows.get().action == "view_file"
    client.force_login(cast.other_coordinator)
    assert client.get(url).status_code == 403
    assert not audit_rows(photo, cast.other_coordinator).exists()


def test_the_rule_is_registered_as_a_routine_one():
    from modules.profiles.handlers import coordinators_see_photos_of_their_programme_students as rule

    assert rule in file_access._rules and rule.routine is True
