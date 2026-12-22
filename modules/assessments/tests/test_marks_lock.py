"""Locking and unlocking marks: who may, and that a lifted lock keeps its row."""
import pytest
from django.core.exceptions import PermissionDenied

from core.models import AuditEvent
from modules.assessments import selectors, services
from modules.assessments.models import ComponentRelease, MarkLock


@pytest.fixture
def offering(structure):
    return structure["offering"]


@pytest.fixture
def ready(offering, cast):
    """A course with one component worth 100%, marks entered in both groups, nothing released yet."""
    component = services.save_component(offering, cast.instructor.user, "Class test", 20, 100)
    services.save_grid(offering, cast.instructor.user, {(str(cast.student.pk), str(component.pk)): "18"})
    services.save_grid(offering, cast.other_teacher.user, {(str(cast.student2.pk), str(component.pk)): "10"})
    return component


def test_the_coordinator_of_the_programme_locks_and_students_see_their_totals(offering, cast, ready):
    lock = services.lock(offering, cast.coordinator, "Marks are final")
    assert services.is_locked(offering) and lock.locked_by == cast.coordinator
    assert ComponentRelease.objects.filter(component=ready).count() == 2  # locking releases the component to every group
    assert selectors.student_view(cast.student, offering)["total"] is not None
    assert selectors.student_view(cast.student2, offering)["total"] is not None


@pytest.mark.parametrize("who", ["other_coordinator", "ended_coordinator", "office", "dean", "admin", "outsider"])
def test_only_the_coordinator_in_scope_locks(offering, cast, ready, who):
    with pytest.raises(PermissionDenied):
        services.lock(offering, getattr(cast, who))
    assert not services.is_locked(offering)


@pytest.mark.parametrize("who", ["instructor", "tutor", "other_teacher"])
def test_teachers_cannot_lock_or_unlock(offering, cast, ready, who):
    person = getattr(cast, who).user
    with pytest.raises(PermissionDenied):
        services.lock(offering, person)
    services.lock(offering, cast.coordinator)
    with pytest.raises(PermissionDenied):
        services.unlock(offering, person, "I want to change a mark")
    assert services.is_locked(offering)


@pytest.mark.parametrize("who", ["other_coordinator", "ended_coordinator", "office", "dean", "admin", "outsider"])
def test_only_the_coordinator_in_scope_unlocks(offering, cast, ready, who):
    services.lock(offering, cast.coordinator)
    with pytest.raises(PermissionDenied):
        services.unlock(offering, getattr(cast, who), "Please")
    assert services.is_locked(offering)


def test_locking_needs_the_weights_to_reach_100(offering, cast):
    services.save_component(offering, cast.instructor.user, "Class test", 20, 60)
    with pytest.raises(services.MarksProblem, match="100%"):
        services.lock(offering, cast.coordinator)


def test_unlocking_keeps_the_lock_row_with_who_when_and_why(offering, cast, ready):
    first = services.lock(offering, cast.coordinator, "First lock")
    services.unlock(offering, cast.coordinator, "A mark was typed wrongly")
    first.refresh_from_db()
    assert MarkLock.objects.filter(pk=first.pk).exists()  # never deleted
    assert first.unlocked_by == cast.coordinator and first.unlocked_at is not None and first.unlock_reason == "A mark was typed wrongly"
    assert first.locked_by == cast.coordinator
    assert not services.is_locked(offering)
    services.save_grid(offering, cast.instructor.user, {(str(cast.student.pk), str(ready.pk)): "19"})  # teachers can correct again


def test_locking_again_makes_a_new_row_and_the_history_stays(offering, cast, ready):
    first = services.lock(offering, cast.coordinator)
    services.unlock(offering, cast.coordinator, "Correction")
    second = services.lock(offering, cast.coordinator, "Second lock")
    assert second.pk != first.pk and MarkLock.objects.filter(offering=offering).count() == 2
    assert MarkLock.objects.filter(offering=offering, unlocked_at__isnull=True).count() == 1  # one lock in force
    assert services.active_lock(offering).pk == second.pk


def test_locking_an_already_locked_course_returns_the_same_lock(offering, cast, ready):
    first = services.lock(offering, cast.coordinator)
    assert services.lock(offering, cast.coordinator).pk == first.pk
    assert MarkLock.objects.count() == 1


def test_unlocking_needs_a_reason_and_a_lock(offering, cast, ready):
    with pytest.raises(services.MarksProblem, match="not locked"):
        services.unlock(offering, cast.coordinator, "Because")
    services.lock(offering, cast.coordinator)
    with pytest.raises(services.MarksProblem, match="reason"):
        services.unlock(offering, cast.coordinator, "  ")
    assert services.is_locked(offering)


def test_locked_marks_cannot_be_changed_by_anyone(offering, cast, ready):
    services.lock(offering, cast.coordinator)
    with pytest.raises(services.MarksProblem, match="locked"):
        services.save_grid(offering, cast.instructor.user, {(str(cast.student.pk), str(ready.pk)): "5"})
    with pytest.raises(services.MarksProblem, match="locked"):
        services.save_component(offering, cast.instructor.user, "Renamed", 20, 100, component=ready)


def test_the_lock_and_the_unlock_are_both_in_the_audit_log(offering, cast, ready):
    services.lock(offering, cast.coordinator, "Final")
    services.unlock(offering, cast.coordinator, "Wrong mark")
    events = list(AuditEvent.objects.filter(object_type="academics.CourseOffering", object_id=str(offering.pk)).order_by("at"))
    locked, unlocked = events[-2], events[-1]
    assert locked.actor == cast.coordinator and locked.changes["before"] == {"locked": False} and locked.changes["after"]["locked"] is True
    assert unlocked.changes["before"]["locked"] is True and unlocked.changes["after"] == {"locked": False, "unlocked_by": cast.coordinator.email, "reason": "Wrong mark"}


def test_a_coordinator_who_also_teaches_edits_only_as_the_teacher_of_their_group(offering, cast, ready):
    person = cast.teaching_coordinator.user
    services.lock(offering, person)  # the coordinator side may lock
    services.unlock(offering, person, "Correct my own group")
    assert services.save_grid(offering, person, {(str(cast.student2.pk), str(ready.pk)): "9"}) == 1
    with pytest.raises(services.MarksProblem):
        services.save_grid(offering, person, {(str(cast.student.pk), str(ready.pk)): "9"})  # the other group is not theirs to edit
