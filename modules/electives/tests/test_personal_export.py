"""A student's own download lists an elective allocation only once the results are published, as the Electives page does."""
import datetime

import pytest
from django.utils import timezone

from core import personal_data
from modules.academics.models import Course, CourseOffering
from modules.electives import services
from modules.electives.models import ElectiveOption, ElectiveWindow


@pytest.fixture
def allocated(structure, student):
    window = ElectiveWindow.objects.create(title="Semester IV electives", term=structure["term"], programme=structure["programme"],
                                           opens_at=timezone.now() - datetime.timedelta(days=2), closes_at=timezone.now() + datetime.timedelta(days=1),
                                           status="open", picks=1, min_choices=1, max_choices=1)
    window.batches.set([structure["batch"]])
    course = Course.objects.create(code="MBABAEC10", title="Elective ten", course_type="programme_elective")
    option = ElectiveOption.objects.create(window=window, offering=CourseOffering.objects.create(course=course, term=structure["term"]), capacity=5)
    services.save_preferences(window, student, [str(option.pk)])
    ElectiveWindow.objects.filter(pk=window.pk).update(status="closed", closes_at=timezone.now())
    window.refresh_from_db()
    services.allocate(window)
    window.refresh_from_db()
    return window


def _allocations(user):
    return personal_data.export_person(user)["modules"].get("electives", {}).get("electives.ElectiveAllocation", [])


def test_an_allocation_not_yet_published_is_not_in_the_students_download(allocated, student):
    assert allocated.status == "allocated" and allocated.allocations.filter(student=student).exists()
    assert _allocations(student.user) == []


def test_a_published_allocation_is_in_the_students_download(allocated, student):
    services.publish(allocated)
    assert len(_allocations(student.user)) == 1
