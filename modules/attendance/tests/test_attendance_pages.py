"""The attendance pages as each role meets them: who is let in, and that a refused POST changes nothing."""
import datetime

import pytest
from django.urls import reverse
from django.utils import timezone

from core.seed import seed_policies
from modules.attendance import services
from modules.attendance.models import AttendanceRecord, RegisterReopen


@pytest.fixture
def session(structure, aware):
    from modules.timetable.models import ClassSession

    return ClassSession.objects.create(group=structure["group"], date=timezone.localdate(), starts_at=aware(0, "00:05"), ends_at=aware(0, "00:10"))


def user_of(person):
    return getattr(person, "user", person)


def register_url(session):
    return reverse("attendance:register", args=[session.pk])


def aged(session, days=5):
    type(session).objects.filter(pk=session.pk).update(starts_at=timezone.now() - datetime.timedelta(days=days, hours=2),
                                                       ends_at=timezone.now() - datetime.timedelta(days=days))
    session.refresh_from_db()
    return session


@pytest.mark.parametrize("who", ["instructor", "tutor", "coordinator"])
def test_the_teachers_and_the_coordinator_open_the_register(client, session, cast, who):
    client.force_login(user_of(getattr(cast, who)))
    assert client.get(register_url(session)).status_code == 200


@pytest.mark.parametrize("who", ["office", "dean", "admin", "outsider", "other_teacher", "other_coordinator", "ended_coordinator"])
def test_office_staff_the_dean_the_super_admin_and_everyone_else_are_refused_the_register(client, session, cast, who):
    client.force_login(user_of(getattr(cast, who)))
    assert client.get(register_url(session)).status_code == 403


@pytest.mark.parametrize("who", ["coordinator", "office", "dean", "admin", "other_teacher", "other_coordinator", "outsider"])
def test_a_refused_register_post_changes_nothing(client, session, cast, who):
    client.force_login(user_of(getattr(cast, who)))
    response = client.post(register_url(session), {f"s_{cast.student.pk}": "absent"})
    assert response.status_code == 403
    assert not AttendanceRecord.objects.exists()


def test_the_teacher_saves_the_register_through_the_page(client, session, cast):
    client.force_login(cast.instructor.user)
    assert client.post(register_url(session), {f"s_{cast.student.pk}": "absent"}).status_code == 302
    assert AttendanceRecord.objects.get(student=cast.student).status == "absent"


def test_the_coordinator_reopens_through_the_page_and_the_teacher_then_saves(client, session, cast):
    aged(session)
    client.force_login(cast.instructor.user)
    assert client.post(register_url(session), {"action": "reopen", "reason": "I reopen my own"}).status_code == 403  # a teacher never reopens
    client.post(register_url(session), {f"s_{cast.student.pk}": "absent"})
    assert not AttendanceRecord.objects.exists()  # past the window: refused with a message
    client.force_login(cast.coordinator)
    assert "Reopen for the teacher" in client.get(register_url(session)).content.decode()
    assert client.post(register_url(session), {"action": "reopen", "reason": "Correction"}).status_code == 302
    assert RegisterReopen.objects.filter(session=session, reopened_by=cast.coordinator).count() == 1
    client.force_login(cast.instructor.user)
    assert client.post(register_url(session), {f"s_{cast.student.pk}": "absent"}).status_code == 302
    assert AttendanceRecord.objects.get(student=cast.student).status == "absent"


def test_the_register_page_shows_the_teacher_no_reopen_form(client, session, cast):
    aged(session)
    client.force_login(cast.instructor.user)
    assert "Reopen for the teacher" not in client.get(register_url(session)).content.decode()


@pytest.mark.parametrize("who,expected", [("instructor", 200), ("coordinator", 200), ("office", 200), ("dean", 200), ("admin", 403),
                                          ("outsider", 403), ("other_teacher", 403), ("other_coordinator", 403)])
def test_the_class_report_is_for_its_teachers_its_coordinator_and_the_office(client, structure, cast, who, expected):
    client.force_login(user_of(getattr(cast, who)))
    assert client.get(reverse("attendance:group", args=[structure["group"].pk])).status_code == expected


def test_the_class_report_links_to_registers_only_for_those_who_may_open_them(client, session, structure, cast):
    url = reverse("attendance:group", args=[structure["group"].pk])
    client.force_login(cast.office)
    assert register_url(session) not in client.get(url).content.decode()
    client.force_login(cast.coordinator)
    assert register_url(session) in client.get(url).content.decode()


@pytest.mark.parametrize("name", ["attendance:office"])
def test_the_shortage_summary_is_for_office_staff_and_the_dean_only(client, cast, name):
    for person, expected in ((cast.office, 200), (cast.dean, 200), (cast.admin, 403), (cast.coordinator, 403), (cast.instructor.user, 403), (cast.outsider, 403)):
        client.force_login(person)
        assert client.get(reverse(name)).status_code == expected


def test_one_students_attendance_is_for_office_staff_and_the_dean_only(client, cast):
    url = reverse("attendance:office_student", args=[cast.student.pk])
    for person, expected in ((cast.office, 200), (cast.dean, 200), (cast.admin, 403), (cast.coordinator, 403), (cast.instructor.user, 403)):
        client.force_login(person)
        assert client.get(url).status_code == expected


def test_the_coordinator_overview_is_for_coordinators(client, cast, session):
    url = reverse("attendance:programme")
    client.force_login(cast.coordinator)
    response = client.get(url)
    assert response.status_code == 200 and "Artificial Intelligence" in response.content.decode()
    client.force_login(cast.other_coordinator)
    assert "Artificial Intelligence" not in client.get(url).content.decode()  # another programme
    for person in (cast.office, cast.dean, cast.admin, cast.instructor.user, cast.outsider, cast.ended_coordinator):
        client.force_login(person)
        assert client.get(url).status_code == 403


def test_the_leave_page_is_for_the_coordinator_the_office_and_the_dean(client, cast, db, roles):
    seed_policies()
    url = reverse("attendance:leave_approvals")
    for person in (cast.coordinator, cast.office, cast.dean):
        client.force_login(person)
        assert client.get(url).status_code == 200
    for person in (cast.admin, cast.instructor.user, cast.outsider, cast.student.user):
        client.force_login(person)
        assert client.get(url).status_code == 403


def test_the_recently_decided_list_on_the_page_follows_the_programme(client, cast, db, roles):
    from core import approvals

    seed_policies()
    today = timezone.localdate()
    mba = services.submit_leave(cast.student, "medical", today, today, "Fever", user=cast.student.user)
    mcom = services.submit_leave(cast.student2, "on_duty", today, today, "Debate", user=cast.student2.user)
    approvals.decide(cast.coordinator, mba, "approve")
    approvals.decide(cast.other_coordinator, mcom, "approve")
    url = reverse("attendance:leave_approvals")
    client.force_login(cast.coordinator)
    html = client.get(url).content.decode()
    assert "Asha Rao" in html and "Ravi Nair" not in html
    client.force_login(cast.office)
    html = client.get(url).content.decode()
    assert "Asha Rao" in html and "Ravi Nair" in html


def test_the_class_code_screen_is_only_for_the_teacher_of_the_class(client, session, cast):
    now = timezone.now()
    type(session).objects.filter(pk=session.pk).update(starts_at=now - datetime.timedelta(minutes=5), ends_at=now + datetime.timedelta(minutes=40))
    url = reverse("attendance:code", args=[session.pk])
    client.force_login(cast.coordinator)
    assert client.get(url).status_code == 403
    client.force_login(cast.other_teacher.user)
    assert client.get(url).status_code == 403
    client.force_login(cast.instructor.user)
    assert client.get(url).status_code == 200


def test_the_sidebar_offers_each_role_only_what_its_views_open(cast):
    from core.modules import registry

    def labels(person, portal):
        return {item.label for _, items in registry.nav_for(person, portal) for item in items}

    assert "Registers" in labels(cast.coordinator, "faculty") and "Leave requests" in labels(cast.coordinator, "faculty")
    assert "Registers" not in labels(cast.instructor.user, "faculty") and "Leave requests" not in labels(cast.instructor.user, "faculty")
    assert {"Attendance", "Leave requests"} <= labels(cast.office, "office") and {"Attendance", "Leave requests"} <= labels(cast.dean, "office")


def test_the_named_lists_are_downloaded_by_office_staff_teachers_and_coordinators_but_not_by_the_dean(client, structure, cast):
    group_sheet = reverse("attendance:group", args=[structure["group"].pk]) + "?export=1"
    shortage_sheet = reverse("attendance:office") + "?export=1"
    for person, expected in ((cast.office, 200), (cast.coordinator, 200), (cast.instructor.user, 200), (cast.dean, 403), (cast.admin, 403)):
        client.force_login(person)
        assert client.get(group_sheet).status_code == expected
    for person, expected in ((cast.office, 200), (cast.dean, 403), (cast.coordinator, 403)):
        client.force_login(person)
        assert client.get(shortage_sheet).status_code == expected
    client.force_login(cast.dean)
    assert "?export=1" not in client.get(reverse("attendance:office")).content.decode()
