"""Attendance rules: standing arithmetic, registers, edit windows, class codes and leave."""
import datetime

import pytest
from django.core.exceptions import PermissionDenied
from django.utils import timezone

from modules.attendance import registers, services
from modules.attendance.models import AttendanceCode, AttendanceRecord


@pytest.fixture
def session(structure, faculty, aware):
    from modules.timetable.models import ClassSession

    item = ClassSession.objects.create(group=structure["group"], date=timezone.localdate(), starts_at=aware(0, "00:05"), ends_at=aware(0, "00:10"))
    item.faculty.add(faculty)
    return item


def test_standing_counts_what_can_be_missed_and_what_is_needed():
    assert services.standing(9, 10, 75)["can_miss"] == 2  # 9 of 12 is exactly 75%
    short = services.standing(6, 10, 75)
    assert short["state"] == "short" and short["need"] == 6  # 12 of 16 is 75%
    assert services.standing(0, 0, 75)["state"] == "none"
    assert services.standing(74.6, 100, 75)["pct"] == 74  # never rounded up across the line


def test_teacher_saves_register_everyone_else_present(session, student, faculty):
    counts = registers.save_register(session, {str(student.pk): "absent"}, faculty.user, topic="Regression")
    assert counts == {"absent": 1}
    session.refresh_from_db()
    assert session.status == "conducted" and session.topic == "Regression"
    with pytest.raises(services.AttendanceProblem):
        registers.save_register(session, {str(student.pk): "asleep"}, faculty.user)


def test_after_the_edit_window_the_teacher_cannot_change_the_register_until_the_coordinator_reopens_it(session, student, faculty, make_user, structure):
    registers.save_register(session, {}, faculty.user)
    type(session).objects.filter(pk=session.pk).update(ends_at=timezone.now() - datetime.timedelta(days=5))
    session.refresh_from_db()
    with pytest.raises(services.AttendanceProblem):
        registers.save_register(session, {str(student.pk): "absent"}, faculty.user)
    coordinator = make_user("coord@test.example", "faculty", "programme_coordinator",
                            scope={"programme_coordinator": ("programme", structure["programme"].pk)})
    with pytest.raises(PermissionDenied):
        registers.save_register(session, {str(student.pk): "absent"}, coordinator)  # the coordinator never marks
    registers.reopen_register(session, coordinator, "Teacher's correction by email")
    registers.save_register(session, {str(student.pk): "absent"}, faculty.user)
    assert AttendanceRecord.objects.get(session=session, student=student).status == "absent"


def on_now(session, started_minutes_ago=5, minutes_left=40):
    """Make the class one that is on now (the code only exists around the class time)."""
    now = timezone.now()
    type(session).objects.filter(pk=session.pk).update(starts_at=now - datetime.timedelta(minutes=started_minutes_ago),
                                                       ends_at=now + datetime.timedelta(minutes=minutes_left))
    session.refresh_from_db()
    return session


def test_class_code_marks_only_class_members(session, student, faculty, make_user):
    on_now(session)
    code = services.issue_code(session, faculty.user)
    record = services.check_in(student, code.code)
    assert record.status == "present" and record.method == "qr"
    outsider_user = make_user("outsider@test.example", "student")
    from modules.people.models import Student

    outsider = Student.objects.create(user=outsider_user, student_type_id="MCOM", programme=student.programme, batch=student.batch,
                                      full_name="Not In Class", status="active")
    with pytest.raises(services.AttendanceProblem):
        services.check_in(outsider, code.code)
    AttendanceCode.objects.update(expires_at=timezone.now() - datetime.timedelta(seconds=1))
    with pytest.raises(services.AttendanceProblem):
        services.check_in(student, code.code)


def test_approved_leave_marks_the_classes(session, student, faculty, make_user, structure):
    from core.seed import seed_policies
    from core import approvals

    seed_policies()
    registers.save_register(session, {str(student.pk): "absent"}, faculty.user)
    coordinator = make_user("coord2@test.example", "faculty", "programme_coordinator",
                            scope={"programme_coordinator": ("programme", structure["programme"].pk)})
    leave = services.submit_leave(student, "medical", session.date, session.date, "Fever", user=student.user)
    assert leave.status == "pending" and approvals.can_act(coordinator, leave)
    approvals.decide(coordinator, leave, "approve")
    record = AttendanceRecord.objects.get(session=session, student=student)
    assert record.status == "medical" and record.method == "leave"
    counts = registers.save_register(session, {}, faculty.user)  # a later save keeps the leave
    assert counts.get("medical") == 1


def test_student_summary_and_shortages(session, student, faculty, structure):
    registers.save_register(session, {str(student.pk): "absent"}, faculty.user)
    summary = services.student_summary(student, [structure["group"]])
    assert summary["rows"][0]["held"] == 1 and summary["rows"][0]["state"] == "short"
    assert services.shortages(structure["term"]) == []  # fewer than four classes: too early to list
