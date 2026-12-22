"""A student's own download shows only the marks the Marks page shows: a draft a teacher has not released is left out."""
import pytest

from core import personal_data
from modules.assessments import services
from modules.assessments.models import Mark


@pytest.fixture
def offering(structure):
    return structure["offering"]


@pytest.fixture
def component(offering, cast):
    item = services.save_component(offering, cast.instructor.user, "Class test", 20, 100)
    services.save_grid(offering, cast.instructor.user, {(str(cast.student.pk), str(item.pk)): "18"})
    return item


def _held(user):
    return personal_data.export_person(user)["modules"].get("assessments", {}).get("assessments.Mark", [])


def test_a_mark_the_teacher_has_not_released_is_not_in_the_students_download(cast, component):
    assert Mark.objects.filter(student=cast.student, component=component).exists()
    assert _held(cast.student.user) == []


def test_a_released_mark_is_in_the_students_download(offering, cast, component):
    services.release(component, cast.instructor.user, [cast.group])
    rows = _held(cast.student.user)
    assert [row["marks"] for row in rows] == ["18.0"]


def test_a_mark_released_to_another_group_is_not_in_the_download(offering, cast, component):
    services.save_grid(offering, cast.other_teacher.user, {(str(cast.student2.pk), str(component.pk)): "9"})
    services.release(component, cast.other_teacher.user, [cast.group2])
    assert _held(cast.student.user) == []  # released to the other group only
    assert len(_held(cast.student2.user)) == 1


def test_every_mark_is_in_the_download_once_the_course_is_locked(offering, cast, component):
    services.lock(offering, cast.coordinator, "Final")
    assert len(_held(cast.student.user)) == 1
