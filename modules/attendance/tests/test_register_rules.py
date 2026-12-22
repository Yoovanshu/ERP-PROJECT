"""Registers: only the teachers of the class mark them, the coordinator reopens one after the window, and every change is audited."""
import datetime

import pytest
from django.core.exceptions import PermissionDenied
from django.utils import timezone

from core.models import AuditEvent, Notification
from modules.attendance import registers, rules, services
from modules.attendance.models import AttendancePolicy, AttendanceRecord, RegisterReopen


@pytest.fixture
def session(structure, aware):
    from modules.timetable.models import ClassSession

    return ClassSession.objects.create(group=structure["group"], date=timezone.localdate(), starts_at=aware(0, "00:05"), ends_at=aware(0, "00:10"))


def age(session, days):
    """Make the class end `days` days ago (so its edit window has passed after three)."""
    type(session).objects.filter(pk=session.pk).update(starts_at=timezone.now() - datetime.timedelta(days=days, hours=2),
                                                       ends_at=timezone.now() - datetime.timedelta(days=days))
    session.refresh_from_db()


def audit_for(session):
    return list(AuditEvent.objects.filter(object_type="timetable.ClassSession", object_id=str(session.pk)).order_by("at"))


# --- who marks ------------------------------------------------------------------------------------

@pytest.mark.parametrize("who", ["instructor", "tutor"])
def test_the_instructor_and_the_tutor_of_the_group_mark_the_register(session, cast, who):
    counts = registers.save_register(session, {str(cast.student.pk): "absent"}, getattr(cast, who).user)
    assert counts == {"absent": 1}


def test_a_teacher_of_another_group_cannot_mark_this_register(session, cast):
    with pytest.raises(PermissionDenied):
        registers.save_register(session, {str(cast.student.pk): "absent"}, cast.other_teacher.user)
    assert not AttendanceRecord.objects.exists()


@pytest.mark.parametrize("who", ["coordinator", "other_coordinator", "ended_coordinator", "office", "dean", "admin", "outsider"])
def test_nobody_else_marks_a_register(session, cast, who):
    with pytest.raises(PermissionDenied):
        registers.save_register(session, {str(cast.student.pk): "absent"}, getattr(cast, who))
    assert not AttendanceRecord.objects.exists()


def test_a_teacher_who_is_also_a_coordinator_marks_only_their_own_group(session, cast, structure):
    from modules.timetable.models import ClassSession

    person = cast.teaching_coordinator.user
    with pytest.raises(PermissionDenied):
        registers.save_register(session, {}, person)  # session of group, which they only coordinate
    own = ClassSession.objects.create(group=cast.group2, date=session.date, starts_at=session.starts_at, ends_at=session.ends_at)
    assert registers.save_register(own, {}, person) == {"present": 1}


def test_a_name_left_on_the_class_does_not_make_a_teacher_after_they_are_taken_off_the_group(session, cast):
    session.faculty.add(cast.other_teacher)  # the dated class still lists them
    with pytest.raises(PermissionDenied):
        registers.save_register(session, {}, cast.other_teacher.user)
    assert not rules.teaches(cast.other_teacher.user, session)


def test_a_class_that_has_not_started_cannot_be_marked(structure, cast, aware):
    from modules.timetable.models import ClassSession

    later = ClassSession.objects.create(group=structure["group"], date=timezone.localdate(), starts_at=timezone.now() + datetime.timedelta(hours=3),
                                        ends_at=timezone.now() + datetime.timedelta(hours=4))
    with pytest.raises(services.AttendanceProblem):
        registers.save_register(later, {}, cast.instructor.user)


# --- the edit window and the reopening ------------------------------------------------------------

def test_the_teacher_edits_inside_the_window_and_not_after_it(session, cast):
    registers.save_register(session, {}, cast.instructor.user)
    age(session, 2)
    registers.save_register(session, {str(cast.student.pk): "late"}, cast.instructor.user)  # 72 hours by default
    age(session, 5)
    with pytest.raises(services.AttendanceProblem, match="reopen"):
        registers.save_register(session, {str(cast.student.pk): "absent"}, cast.instructor.user)


def test_the_coordinator_reopens_one_register_with_a_reason(session, cast):
    registers.save_register(session, {}, cast.instructor.user)
    age(session, 5)
    row = registers.reopen_register(session, cast.coordinator, "Teacher was ill; correction sent by email")
    assert row.reason.startswith("Teacher was ill") and row.reopened_by == cast.coordinator
    assert row.expires_at > timezone.now() + datetime.timedelta(hours=47)  # the default is 48 hours
    assert registers.reopening(session) == row
    registers.save_register(session, {str(cast.student.pk): "absent"}, cast.instructor.user)  # the teacher can edit again
    assert AttendanceRecord.objects.get(student=cast.student).status == "absent"


def test_the_reopening_time_is_a_setting(session, cast):
    AttendancePolicy.objects.create(min_percent=75, edit_window_hours=72, reopen_hours=24)
    age(session, 5)
    row = registers.reopen_register(session, cast.coordinator, "Short reopening")
    assert datetime.timedelta(hours=23) < row.expires_at - timezone.now() <= datetime.timedelta(hours=24)


def test_a_reopening_ends_and_the_register_closes_again(session, cast):
    registers.save_register(session, {}, cast.instructor.user)
    age(session, 5)
    row = registers.reopen_register(session, cast.coordinator, "Correction")
    RegisterReopen.objects.filter(pk=row.pk).update(expires_at=timezone.now() - datetime.timedelta(minutes=1))
    with pytest.raises(services.AttendanceProblem):
        registers.save_register(session, {str(cast.student.pk): "absent"}, cast.instructor.user)
    registers.reopen_register(session, cast.coordinator, "Second correction")  # a new reopening is a new row; the first stays
    assert RegisterReopen.objects.filter(session=session).count() == 2


def test_a_register_cannot_be_reopened_twice_at_once(session, cast):
    age(session, 5)
    registers.reopen_register(session, cast.coordinator, "First")
    with pytest.raises(services.AttendanceProblem, match="already open"):
        registers.reopen_register(session, cast.coordinator, "Second")


def test_a_register_inside_its_window_is_not_reopened(session, cast):
    with pytest.raises(services.AttendanceProblem, match="without help"):
        registers.reopen_register(session, cast.coordinator, "Not needed")


def test_reopening_needs_a_reason(session, cast):
    age(session, 5)
    with pytest.raises(services.AttendanceProblem, match="why"):
        registers.reopen_register(session, cast.coordinator, "   ")
    assert not RegisterReopen.objects.exists()


@pytest.mark.parametrize("who", ["instructor", "tutor", "other_coordinator", "ended_coordinator", "office", "dean", "admin", "outsider"])
def test_only_the_coordinator_of_the_programme_reopens(session, cast, who):
    age(session, 5)
    person = getattr(cast, who)
    with pytest.raises(PermissionDenied):
        registers.reopen_register(session, getattr(person, "user", person), "Please")
    assert not RegisterReopen.objects.exists()


def test_reopening_is_audited_with_the_old_and_new_closing_time_and_the_teacher_is_told(session, cast):
    age(session, 5)
    registers.reopen_register(session, cast.coordinator, "Correction")
    event = audit_for(session)[-1]
    assert event.actor == cast.coordinator and "Correction" in event.summary
    assert set(event.changes["before"]) == {"editable_until"} and event.changes["after"]["reason"] == "Correction"
    assert event.changes["before"]["editable_until"] < event.changes["after"]["editable_until"]
    assert Notification.objects.filter(user=cast.instructor.user, title__startswith="Register reopened").exists()
    assert Notification.objects.filter(user=cast.tutor.user, title__startswith="Register reopened").exists()
    assert not Notification.objects.filter(user=cast.other_teacher.user, title__startswith="Register reopened").exists()


# --- the audit log --------------------------------------------------------------------------------

def test_the_first_save_writes_counts_and_every_later_save_writes_before_and_after_per_student(session, cast):
    from modules.people.models import Student

    second = Student.objects.create(user=None, student_type_id="MBA", programme=cast.student.programme, batch=cast.student.batch,
                                    section=cast.student.section, full_name="Zed Second", status="active")
    registers.save_register(session, {str(cast.student.pk): "absent"}, cast.instructor.user)
    first = audit_for(session)[-1]
    assert first.action == "create" and "1 absent" in first.summary and "1 present" in first.summary
    registers.save_register(session, {str(cast.student.pk): "present", str(second.pk): "late"}, cast.tutor.user)
    later = audit_for(session)[-1]
    assert later.action == "update" and later.actor == cast.tutor.user
    assert later.changes == {"before": {str(cast.student.pk): "absent", str(second.pk): "present"},
                             "after": {str(cast.student.pk): "present", str(second.pk): "late"}}
    registers.save_register(session, {str(cast.student.pk): "present", str(second.pk): "absent"}, cast.instructor.user)
    last = audit_for(session)[-1]
    assert last.changes == {"before": {str(second.pk): "late"}, "after": {str(second.pk): "absent"}}  # only the student who changed


def test_the_latest_editor_is_kept_on_the_record(session, cast):
    registers.save_register(session, {str(cast.student.pk): "absent"}, cast.instructor.user)
    registers.save_register(session, {str(cast.student.pk): "late"}, cast.tutor.user)
    assert AttendanceRecord.objects.get(student=cast.student).marked_by == cast.tutor.user


def test_a_coordinator_cannot_reopen_the_register_of_a_class_they_teach_themselves(session, cast, structure):
    from modules.academics.models import TeachingAssignment

    TeachingAssignment.objects.create(group=structure["group"], faculty=cast.teaching_coordinator, role="co_instructor")
    age(session, 5)
    with pytest.raises(PermissionDenied):
        registers.reopen_register(session, cast.teaching_coordinator.user, "For myself")
    registers.reopen_register(session, cast.coordinator, "Another coordinator can")  # a coordinator who does not teach it
    assert RegisterReopen.objects.count() == 1
