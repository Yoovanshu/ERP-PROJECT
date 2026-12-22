"""A class code exists only around the class time and never reaches an old register, and wrong codes are counted atomically."""
import datetime

import pytest
from django.core.cache import cache
from django.urls import reverse
from django.utils import timezone

from core import ratelimit
from modules.attendance import registers, services
from modules.attendance.models import AttendanceCode, AttendancePolicy, AttendanceRecord


@pytest.fixture(autouse=True)
def clean_counters():
    cache.clear()
    yield
    cache.clear()


@pytest.fixture
def session(structure, faculty):
    from modules.timetable.models import ClassSession

    item = ClassSession.objects.create(group=structure["group"], date=timezone.localdate(), starts_at=timezone.now(), ends_at=timezone.now())
    item.faculty.add(faculty)
    return item


def place(session, starts_in_minutes, ends_in_minutes):
    """Put the class `starts_in_minutes` from now (negative: in the past) to `ends_in_minutes` from now."""
    now = timezone.now()
    type(session).objects.filter(pk=session.pk).update(starts_at=now + datetime.timedelta(minutes=starts_in_minutes),
                                                       ends_at=now + datetime.timedelta(minutes=ends_in_minutes))
    session.refresh_from_db()
    return session


# --- only around the class time ----------------------------------------------------------------------------------------------

@pytest.mark.parametrize("starts, ends", [(-10, 40), (10, 60), (-60, -20)])  # on now, about to start, just over
def test_a_teacher_gets_a_code_while_the_class_is_on_just_before_it_and_just_after_it(session, faculty, starts, ends):
    place(session, starts, ends)
    assert services.code_problem(session) is None
    assert services.issue_code(session, faculty.user).session_id == session.pk


@pytest.mark.parametrize("starts, ends", [(-3 * 24 * 60, -3 * 24 * 60 + 50), (-240, -190), (180, 230)])  # days ago, hours ago, hours away
def test_a_teacher_cannot_get_a_code_for_a_class_that_is_over_or_far_away(session, faculty, starts, ends):
    place(session, starts, ends)
    assert services.code_problem(session)
    with pytest.raises(services.AttendanceProblem):
        services.issue_code(session, faculty.user)
    assert not AttendanceCode.objects.exists()


def test_a_cancelled_class_has_no_code(session, faculty):
    place(session, -10, 40)
    type(session).objects.filter(pk=session.pk).update(status="cancelled")
    session.refresh_from_db()
    with pytest.raises(services.AttendanceProblem, match="cancelled"):
        services.issue_code(session, faculty.user)


def test_a_code_issued_for_a_class_that_has_since_gone_out_of_time_marks_nobody(session, student, faculty):
    place(session, -10, 40)
    registers.save_register(session, {str(student.pk): "absent"}, faculty.user)
    code = services.issue_code(session, faculty.user)
    place(session, -3 * 24 * 60, -3 * 24 * 60 + 50)  # the register's own window is over too
    with pytest.raises(services.AttendanceProblem):
        services.check_in(student, code.code)
    assert AttendanceRecord.objects.get(session=session, student=student).status == "absent"  # an old register is untouched


def test_a_code_does_not_work_after_the_edit_window_even_within_the_grace_minutes(session, student, faculty):
    AttendancePolicy.objects.create(programme=None, edit_window_hours=0)
    place(session, -50, -10)  # over for 10 minutes: inside the code grace, outside the edit window
    code = AttendanceCode.objects.create(session=session, code="4821", created_by=faculty.user, expires_at=timezone.now() + datetime.timedelta(seconds=30))
    assert registers.editable_until(session) < timezone.now()
    with pytest.raises(services.AttendanceProblem):
        services.check_in(student, code.code)
    assert not AttendanceRecord.objects.filter(session=session, student=student).exists()


def test_a_student_checks_in_with_a_live_code_during_the_class(session, student, faculty):
    place(session, -10, 40)
    code = services.issue_code(session, faculty.user)
    assert services.check_in(student, code.code).status == "present"


def test_the_code_page_for_a_closed_class_sends_the_teacher_back_to_the_register_and_makes_no_code(client, session, faculty):
    place(session, -3 * 24 * 60, -3 * 24 * 60 + 50)
    client.force_login(faculty.user)
    url = reverse("attendance:code", args=[session.pk])
    response = client.get(url)
    assert response.status_code == 302 and response["Location"] == reverse("attendance:register", args=[session.pk])
    refreshed = client.get(url, HTTP_HX_REQUEST="true")
    assert refreshed["HX-Redirect"] == reverse("attendance:register", args=[session.pk])
    assert not AttendanceCode.objects.exists()


def test_the_code_page_opens_while_the_class_is_on(client, session, faculty):
    place(session, -10, 40)
    client.force_login(faculty.user)
    assert client.get(reverse("attendance:code", args=[session.pk])).status_code == 200
    assert AttendanceCode.objects.filter(session=session).count() == 1


def test_the_register_shows_the_code_button_only_around_the_class(client, session, faculty):
    client.force_login(faculty.user)
    url = reverse("attendance:code", args=[session.pk])
    place(session, -10, 40)
    assert url in client.get(reverse("attendance:register", args=[session.pk])).content.decode()
    place(session, -3 * 24 * 60, -3 * 24 * 60 + 50)
    assert url not in client.get(reverse("attendance:register", args=[session.pk])).content.decode()


# --- the wrong-code counter is the shared atomic one ----------------------------------------------------------------------------

def test_five_wrong_codes_lock_the_student_for_ten_minutes_even_for_the_right_code(session, student, faculty):
    place(session, -10, 40)
    code = services.issue_code(session, faculty.user)
    wrong = "0000" if code.code != "0000" else "1111"
    for _ in range(5):
        with pytest.raises(services.AttendanceProblem, match="not right"):
            services.check_in(student, wrong)
    assert ratelimit.locked_for("check_in", student.pk) > 0
    with pytest.raises(services.AttendanceProblem, match="Too many wrong codes"):
        services.check_in(student, code.code)
    assert not AttendanceRecord.objects.filter(session=session, student=student).exists()


def test_each_wrong_code_adds_exactly_one_to_the_shared_counter(student):
    for tries in (1, 2, 3):
        with pytest.raises(services.AttendanceProblem):
            services.check_in(student, "0000")
        assert ratelimit.count(f"rl:check_in:{student.pk}") == tries  # an atomic increment, not a read followed by a write


def test_one_students_wrong_codes_do_not_lock_another(session, student, faculty, make_user):
    from modules.people.models import Student

    other = Student.objects.create(user=make_user("other-s@test.example", "student"), student_type_id="MCOM", programme=student.programme,
                                   batch=student.batch, full_name="Other Student", status="active")
    for _ in range(5):
        with pytest.raises(services.AttendanceProblem):
            services.check_in(other, "0000")
    assert ratelimit.locked_for("check_in", other.pk) > 0 and ratelimit.locked_for("check_in", student.pk) == 0
