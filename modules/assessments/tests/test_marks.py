"""Internal assessment rules: weights, the grid, release, lock and what students see."""
from decimal import Decimal

import pytest
from django.core.exceptions import PermissionDenied

from modules.assessments import selectors, services
from modules.assessments.models import Mark


@pytest.fixture
def offering(structure):
    return structure["offering"]


def test_weights_cannot_pass_100(offering, faculty):
    services.save_component(offering, faculty.user, "Class test", 20, 60)
    with pytest.raises(services.MarksProblem):
        services.save_component(offering, faculty.user, "Project", 20, 50)


def test_grid_saves_marks_absence_and_rejects_bad_cells(offering, faculty, student):
    test = services.save_component(offering, faculty.user, "Class test", 20, 50)
    project = services.save_component(offering, faculty.user, "Project", 40, 50)
    changed = services.save_grid(offering, faculty.user, {(str(student.pk), str(test.pk)): "15.5", (str(student.pk), str(project.pk)): "AB"})
    assert changed == 2
    assert Mark.objects.get(component=test).marks == Decimal("15.5") and Mark.objects.get(component=project).absent
    with pytest.raises(services.MarksProblem):
        services.save_grid(offering, faculty.user, {(str(student.pk), str(test.pk)): "25"})  # above the maximum
    assert selectors.total_for(student, offering) == Decimal("11.6")  # 15.5/20 x 50% of 30


def test_students_see_released_components_then_the_locked_total(offering, faculty, student, make_user, structure):
    test = services.save_component(offering, faculty.user, "Class test", 20, 100)
    services.save_grid(offering, faculty.user, {(str(student.pk), str(test.pk)): "18"})
    assert selectors.student_view(student, offering)["rows"] == []
    services.release(test, faculty.user)
    view = selectors.student_view(student, offering)
    assert view["rows"][0][1].marks == Decimal("18") and view["total"] is None
    with pytest.raises(PermissionDenied):
        services.lock(offering, faculty.user)  # teachers cannot lock
    coordinator = make_user("c@test.example", "faculty", "programme_coordinator",
                            scope={"programme_coordinator": ("programme", structure["programme"].pk)})
    services.lock(offering, coordinator)
    assert selectors.student_view(student, offering)["total"] == Decimal("27.0")
    with pytest.raises(services.MarksProblem):
        services.save_grid(offering, faculty.user, {(str(student.pk), str(test.pk)): "10"})


def test_parse_mark_accepts_commas_and_blank():
    class Component:
        max_marks, name = Decimal(20), "Test"

    assert services.parse_mark("12,5", Component) == (Decimal("12.5"), False)
    assert services.parse_mark(" ", Component) == (None, False)
    with pytest.raises(services.MarksProblem):
        services.parse_mark("twelve", Component)
