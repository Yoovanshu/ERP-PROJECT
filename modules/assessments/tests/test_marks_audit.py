"""Every saved change to marks, components and releases is in the audit log with the old and the new value."""
import pytest

from core.models import AuditEvent
from modules.assessments import services


@pytest.fixture
def offering(structure):
    return structure["offering"]


@pytest.fixture
def component(offering, cast):
    return services.save_component(offering, cast.instructor.user, "Class test", 20, 100)


def events_for(component):
    return list(AuditEvent.objects.filter(object_type="assessments.AssessmentComponent", object_id=str(component.pk)).order_by("at"))


def test_a_save_records_the_old_and_new_value_of_each_student_whose_mark_changed(offering, cast, component):
    other = cast.student2
    services.save_grid(offering, cast.instructor.user, {(str(cast.student.pk), str(component.pk)): "12"})
    services.save_grid(offering, cast.other_teacher.user, {(str(other.pk), str(component.pk)): "AB"})
    # a later save: one mark changes, one stays the same
    services.save_grid(offering, cast.instructor.user, {(str(cast.student.pk), str(component.pk)): "15.5"})
    services.save_grid(offering, cast.other_teacher.user, {(str(other.pk), str(component.pk)): "AB"})
    saves = [e for e in events_for(component) if "marks saved" in e.summary]
    assert len(saves) == 3  # the last save changed nothing, so it wrote nothing
    assert saves[0].changes == {"before": {str(cast.student.pk): ""}, "after": {str(cast.student.pk): "12"}}
    assert saves[1].changes == {"before": {str(other.pk): ""}, "after": {str(other.pk): "AB"}}
    assert saves[2].changes == {"before": {str(cast.student.pk): "12"}, "after": {str(cast.student.pk): "15.5"}}
    assert saves[2].actor == cast.instructor.user


def test_only_the_students_whose_mark_changed_are_listed(offering, cast, component):
    from modules.people.models import Student

    # put a second student in the instructor's group, then change one of the two
    second = Student.objects.create(user=None, student_type_id="MBA", programme=cast.student.programme, batch=cast.student.batch,
                                    section=cast.student.section, full_name="Zed Second", status="active")
    cells = {(str(cast.student.pk), str(component.pk)): "10", (str(second.pk), str(component.pk)): "11"}
    services.save_grid(offering, cast.instructor.user, cells)
    services.save_grid(offering, cast.instructor.user, {**cells, (str(second.pk), str(component.pk)): "13"})
    last = [e for e in events_for(component) if "marks saved" in e.summary][-1]
    assert last.changes == {"before": {str(second.pk): "11"}, "after": {str(second.pk): "13"}}


def test_a_refused_save_writes_nothing(offering, cast, component):
    before = AuditEvent.objects.count()
    with pytest.raises(services.MarksProblem):
        services.save_grid(offering, cast.instructor.user, {(str(cast.student.pk), str(component.pk)): "99"})
    assert AuditEvent.objects.count() == before


def test_a_component_change_records_the_old_and_new_values(offering, cast, component):
    services.save_component(offering, cast.instructor.user, "Mid-term test", 25, 80, component=component)
    last = events_for(component)[-1]
    assert last.changes["before"] == {"name": "Class test", "max_marks": "20", "weight": "100"}
    assert last.changes["after"] == {"name": "Mid-term test", "max_marks": "25", "weight": "80"}


def test_a_release_records_who_and_which_groups(offering, cast, component):
    services.release(component, cast.instructor.user)
    last = events_for(component)[-1]
    assert last.action == "publish" and last.actor == cast.instructor.user
    assert last.changes["after"] == {"released_to": [str(cast.group)]}
