"""Who may enter, set up, release, lock and read internal marks (docs/security/permission-matrix.md).

The right person can; the others are refused with a 403 (PermissionDenied) or a readable message, never a silent success.
"""
from decimal import Decimal

import pytest
from django.core.exceptions import PermissionDenied

from modules.assessments import rules, selectors, services
from modules.assessments.models import ComponentRelease, Mark


@pytest.fixture
def offering(structure):
    return structure["offering"]


@pytest.fixture
def component(offering, cast):
    return services.save_component(offering, cast.instructor.user, "Class test", 20, 100)


def cell(student, component, text):
    return {(str(student.pk), str(component.pk)): text}


# --- entering marks ---------------------------------------------------------------------------

def test_the_instructor_and_the_tutor_of_a_group_enter_its_marks(offering, cast, component):
    assert services.save_grid(offering, cast.instructor.user, cell(cast.student, component, "15")) == 1
    assert services.save_grid(offering, cast.tutor.user, cell(cast.student, component, "16")) == 1
    mark = Mark.objects.get(student=cast.student, component=component)
    assert mark.marks == Decimal("16.0") and mark.entered_by == cast.tutor.user  # the latest editor


def test_a_teacher_of_another_group_cannot_enter_marks_for_this_group(offering, cast, component):
    with pytest.raises(services.MarksProblem, match="not in a group you teach"):
        services.save_grid(offering, cast.other_teacher.user, cell(cast.student, component, "15"))
    assert not Mark.objects.exists()
    assert services.save_grid(offering, cast.other_teacher.user, cell(cast.student2, component, "12")) == 1  # their own group is fine


def test_one_bad_cell_from_a_wrong_group_stops_the_whole_save(offering, cast, component):
    cells = {**cell(cast.student2, component, "12"), **cell(cast.student, component, "15")}
    with pytest.raises(services.MarksProblem):
        services.save_grid(offering, cast.other_teacher.user, cells)
    assert not Mark.objects.exists()  # all or nothing


@pytest.mark.parametrize("who", ["coordinator", "office", "dean", "admin", "outsider", "other_coordinator", "ended_coordinator"])
def test_nobody_else_enters_marks(offering, cast, component, who):
    with pytest.raises(PermissionDenied):
        services.save_grid(offering, getattr(cast, who), cell(cast.student, component, "15"))
    assert not Mark.objects.exists()


def test_a_coordinator_who_also_teaches_enters_marks_only_as_a_teacher(offering, cast, component):
    person = cast.teaching_coordinator.user
    assert services.save_grid(offering, person, cell(cast.student2, component, "11")) == 1  # their own group
    with pytest.raises(services.MarksProblem):
        services.save_grid(offering, person, cell(cast.student, component, "11"))  # a group they only coordinate


def test_a_teacher_cannot_save_marks_for_a_component_of_another_course(offering, cast, component, structure):
    from modules.academics.models import Course, CourseOffering, TeachingAssignment, TeachingGroup

    other = CourseOffering.objects.create(course=Course.objects.create(code="OTHER101", title="Other"), term=structure["term"], programme=structure["programme"])
    TeachingAssignment.objects.create(group=TeachingGroup.objects.create(offering=other, label="Other group"), faculty=cast.instructor)
    with pytest.raises(services.MarksProblem):
        services.save_grid(other, cast.instructor.user, cell(cast.student, component, "15"))


# --- components ---------------------------------------------------------------------------------

@pytest.mark.parametrize("who", ["instructor", "other_teacher"])
def test_an_instructor_of_any_group_of_the_course_sets_components(offering, cast, who):
    assert services.save_component(offering, getattr(cast, who).user, "Quiz", 10, 20).name == "Quiz"


@pytest.mark.parametrize("who", ["tutor", "coordinator", "office", "dean", "admin", "outsider"])
def test_a_tutor_and_everyone_who_does_not_instruct_cannot_set_components(offering, cast, who):
    person = getattr(cast, who)
    with pytest.raises(PermissionDenied):
        services.save_component(offering, getattr(person, "user", person), "Quiz", 10, 20)
    assert not offering.components.exists()


def test_a_component_of_another_course_cannot_be_changed_through_this_one(offering, cast, component, structure):
    from modules.academics.models import Course, CourseOffering, TeachingAssignment, TeachingGroup

    other = CourseOffering.objects.create(course=Course.objects.create(code="OTHER101", title="Other"), term=structure["term"], programme=structure["programme"])
    group = TeachingGroup.objects.create(offering=other, label="Other group")
    TeachingAssignment.objects.create(group=group, faculty=cast.instructor)
    with pytest.raises(services.MarksProblem):
        services.save_component(other, cast.instructor.user, "Renamed", 20, 50, component=component)


# --- release ------------------------------------------------------------------------------------

def test_a_tutor_cannot_release_marks(offering, cast, component):
    services.save_grid(offering, cast.tutor.user, cell(cast.student, component, "15"))
    with pytest.raises(PermissionDenied):
        services.release(component, cast.tutor.user)
    assert not ComponentRelease.objects.exists()


def test_a_teacher_of_one_group_cannot_release_another_group(offering, cast, component):
    with pytest.raises(PermissionDenied):
        services.release(component, cast.other_teacher.user, groups=[cast.group])
    assert not ComponentRelease.objects.exists()


def test_the_instructor_releases_only_their_own_group(offering, cast, component):
    services.save_grid(offering, cast.instructor.user, cell(cast.student, component, "15"))
    services.save_grid(offering, cast.other_teacher.user, cell(cast.student2, component, "12"))
    released = services.release(component, cast.instructor.user)
    assert released == [cast.group]
    assert [row[1].marks for row in selectors.student_view(cast.student, offering)["rows"]] == [Decimal("15.0")]
    assert selectors.student_view(cast.student2, offering)["rows"] == []  # the other group has not been released
    services.release(component, cast.other_teacher.user)
    assert len(selectors.student_view(cast.student2, offering)["rows"]) == 1


def test_releasing_twice_changes_nothing(offering, cast, component):
    services.release(component, cast.instructor.user)
    assert services.release(component, cast.instructor.user) == []
    assert ComponentRelease.objects.count() == 1


@pytest.mark.parametrize("who", ["coordinator", "office", "dean", "admin", "outsider"])
def test_nobody_else_releases_marks(offering, cast, component, who):
    person = getattr(cast, who)
    with pytest.raises(PermissionDenied):
        services.release(component, person)


# --- what each role reads ------------------------------------------------------------------------

def test_office_staff_and_the_dean_read_only_released_marks(offering, cast, component):
    services.save_grid(offering, cast.instructor.user, cell(cast.student, component, "15"))
    services.save_grid(offering, cast.other_teacher.user, cell(cast.student2, component, "12"))
    for viewer in (cast.office, cast.dean):
        _, rows = selectors.grid(offering, viewer)
        assert {r["student"].pk: r["marks"] for r in rows} == {cast.student.pk: {}, cast.student2.pk: {}}  # drafts stay hidden
        assert not any(r["editable"] for r in rows)
    services.release(component, cast.instructor.user)
    _, rows = selectors.grid(offering, cast.office)
    by_student = {r["student"].pk: r for r in rows}
    assert by_student[cast.student.pk]["marks"][component.pk].marks == Decimal("15.0")
    assert by_student[cast.student2.pk]["marks"] == {}  # the other group is still a draft


def test_teachers_and_coordinators_read_draft_marks(offering, cast, component):
    services.save_grid(offering, cast.instructor.user, cell(cast.student, component, "15"))
    _, rows = selectors.grid(offering, cast.coordinator)
    assert {r["student"].pk for r in rows} == {cast.student.pk, cast.student2.pk}
    assert next(r for r in rows if r["student"].pk == cast.student.pk)["marks"][component.pk].marks == Decimal("15.0")
    assert not any(r["editable"] for r in rows)  # the coordinator reads, never edits
    _, rows = selectors.grid(offering, cast.instructor.user)
    assert {r["student"].pk for r in rows} == {cast.student.pk}  # a teacher sees only their own group
    assert all(r["editable"] for r in rows)


def test_the_rules_say_the_same_thing(offering, cast):
    assert rules.can_lock(cast.coordinator, offering) and not rules.can_lock(cast.office, offering)
    assert rules.can_open(cast.office, offering) and rules.can_open(cast.dean, offering) and not rules.can_open(cast.admin, offering)
    assert rules.can_export(cast.office, offering) and not rules.can_export(cast.dean, offering)
    assert not rules.can_open(cast.other_coordinator, offering) and not rules.can_open(cast.outsider, offering)
