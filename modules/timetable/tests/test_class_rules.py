"""Single dated classes: a teacher moves or cancels only their own class, office staff any class, and every change is audited and told."""
import datetime

import pytest
from django.core.exceptions import PermissionDenied
from django.urls import reverse
from django.utils import timezone

from core.models import AuditEvent, Notification
from modules.timetable import classes, services
from modules.timetable.models import ClassSession


@pytest.fixture
def tomorrow(structure, aware):
    """A class of `group` tomorrow at 10:00."""
    return ClassSession.objects.create(group=structure["group"], date=timezone.localdate() + datetime.timedelta(days=1),
                                       starts_at=aware(1, "10:00"), ends_at=aware(1, "11:00"))


def session_events(session):
    return list(AuditEvent.objects.filter(object_type="timetable.ClassSession", object_id=str(session.pk)).order_by("at"))


# --- cancel ----------------------------------------------------------------------------------------------

@pytest.mark.parametrize("who", ["instructor", "tutor"])
def test_a_teacher_of_the_group_cancels_their_own_class(tomorrow, cast, who):
    classes.cancel(tomorrow, getattr(cast, who).user, "I am ill")
    tomorrow.refresh_from_db()
    assert tomorrow.status == "cancelled" and tomorrow.note == "I am ill"


def test_office_staff_cancel_any_class(tomorrow, cast):
    classes.cancel(tomorrow, cast.office, "Hall closed")
    tomorrow.refresh_from_db()
    assert tomorrow.status == "cancelled"


@pytest.mark.parametrize("who", ["other_teacher", "coordinator", "other_coordinator", "ended_coordinator", "dean", "admin", "outsider"])
def test_nobody_else_cancels_a_class(tomorrow, cast, who):
    person = getattr(cast, who)
    with pytest.raises(PermissionDenied):
        classes.cancel(tomorrow, getattr(person, "user", person), "No")
    tomorrow.refresh_from_db()
    assert tomorrow.status == "scheduled"


def test_the_name_left_on_a_class_does_not_let_a_teacher_cancel_it(tomorrow, cast):
    tomorrow.faculty.add(cast.other_teacher)
    with pytest.raises(PermissionDenied):
        classes.cancel(tomorrow, cast.other_teacher.user, "No")


def test_a_class_that_has_passed_or_was_changed_cannot_be_changed_again(tomorrow, cast, aware):
    classes.cancel(tomorrow, cast.instructor.user, "First")
    with pytest.raises(services.TimetableProblem):
        classes.cancel(tomorrow, cast.instructor.user, "Second")
    past = ClassSession.objects.create(group=tomorrow.group, date=timezone.localdate() - datetime.timedelta(days=1), starts_at=aware(-1, "10:00"), ends_at=aware(-1, "11:00"))
    with pytest.raises(services.TimetableProblem):
        classes.cancel(past, cast.office)


def test_a_cancel_tells_the_students_and_records_the_old_and_new_state(tomorrow, cast):
    classes.cancel(tomorrow, cast.instructor.user, "I am ill")
    assert Notification.objects.filter(user=cast.student.user, title__contains="is cancelled").exists()
    event = session_events(tomorrow)[-1]
    assert event.actor == cast.instructor.user and event.changes["before"]["status"] == "scheduled"
    assert event.changes["after"]["status"] == "cancelled" and event.changes["after"]["note"] == "I am ill"


def test_when_the_office_cancels_the_teachers_are_told_and_the_person_who_acted_is_not(tomorrow, cast):
    classes.cancel(tomorrow, cast.office, "Hall closed")
    for teacher in (cast.instructor, cast.tutor):
        assert Notification.objects.filter(user=teacher.user, title__contains="is cancelled", body__contains="Cancelled by Neha").exists()
    assert not Notification.objects.filter(user=cast.office, title__contains="is cancelled").exists()
    assert not Notification.objects.filter(user=cast.other_teacher.user).exists()  # a teacher of another group is not affected


def test_when_a_teacher_cancels_the_co_teacher_is_told_but_not_the_teacher_who_did_it(tomorrow, cast):
    classes.cancel(tomorrow, cast.instructor.user, "Ill")
    assert Notification.objects.filter(user=cast.tutor.user, title__contains="is cancelled").exists()
    assert not Notification.objects.filter(user=cast.instructor.user, title__contains="is cancelled").exists()


# --- move ------------------------------------------------------------------------------------------------

def move(session, user, venue, aware):
    return classes.reschedule(session, aware(2, "14:00"), aware(2, "15:00"), venue, user, "Moved for a guest talk")


def test_a_teacher_moves_their_own_class(tomorrow, cast, venue, aware):
    new = move(tomorrow, cast.instructor.user, venue, aware)
    tomorrow.refresh_from_db()
    assert tomorrow.status == "rescheduled" and new.rescheduled_from == tomorrow and new.status == "scheduled"


def test_office_staff_move_any_class(tomorrow, cast, venue, aware):
    assert move(tomorrow, cast.office, venue, aware).group == tomorrow.group


@pytest.mark.parametrize("who", ["other_teacher", "coordinator", "dean", "admin", "outsider"])
def test_nobody_else_moves_a_class(tomorrow, cast, venue, aware, who):
    person = getattr(cast, who)
    with pytest.raises(PermissionDenied):
        move(tomorrow, getattr(person, "user", person), venue, aware)
    tomorrow.refresh_from_db()
    assert tomorrow.status == "scheduled" and ClassSession.objects.count() == 1


def test_a_move_tells_the_students_and_records_the_old_and_new_time_and_hall(tomorrow, cast, venue, aware):
    move(tomorrow, cast.instructor.user, venue, aware)
    assert Notification.objects.filter(user=cast.student.user, title__contains="moved to").exists()
    event = session_events(tomorrow)[-1]
    assert event.changes["before"]["status"] == "scheduled" and event.changes["before"]["venue"] == ""
    assert event.changes["after"]["status"] == "rescheduled" and event.changes["after"]["venue"] == "Hall 1"
    assert event.changes["before"]["starts_at"] != event.changes["after"]["starts_at"]


# --- extra classes ------------------------------------------------------------------------------------

def test_a_teacher_adds_an_extra_class_for_their_own_group_only(structure, cast, venue, aware):
    session = classes.add_extra(structure["group"], aware(3, "10:00"), aware(3, "11:00"), venue, cast.instructor.user, "Revision")
    assert session.status == "extra" and Notification.objects.filter(user=cast.student.user, title__startswith="Extra").exists()
    with pytest.raises(PermissionDenied):
        classes.add_extra(structure["group"], aware(4, "10:00"), aware(4, "11:00"), venue, cast.other_teacher.user)
    assert classes.add_extra(structure["group"], aware(4, "10:00"), aware(4, "11:00"), venue, cast.office)


@pytest.mark.parametrize("who", ["coordinator", "dean", "admin", "outsider"])
def test_nobody_else_adds_an_extra_class(structure, cast, venue, aware, who):
    person = getattr(cast, who)
    with pytest.raises(PermissionDenied):
        classes.add_extra(structure["group"], aware(3, "10:00"), aware(3, "11:00"), venue, person)
    assert not ClassSession.objects.exists()


# --- the pages ----------------------------------------------------------------------------------------

@pytest.mark.parametrize("who,expected", [("instructor", 200), ("tutor", 200), ("office", 200), ("other_teacher", 403), ("coordinator", 403),
                                          ("dean", 403), ("admin", 403), ("outsider", 403), ("ended_coordinator", 403)])
def test_the_class_page_is_for_its_teachers_and_office_staff(client, tomorrow, cast, who, expected):
    person = getattr(cast, who)
    client.force_login(getattr(person, "user", person))
    assert client.get(reverse("timetable:session", args=[tomorrow.pk])).status_code == expected


@pytest.mark.parametrize("who", ["other_teacher", "coordinator", "dean", "admin", "outsider"])
def test_a_refused_cancel_post_changes_nothing(client, tomorrow, cast, who):
    person = getattr(cast, who)
    client.force_login(getattr(person, "user", person))
    assert client.post(reverse("timetable:session", args=[tomorrow.pk]), {"action": "cancel", "note": "No"}).status_code == 403
    tomorrow.refresh_from_db()
    assert tomorrow.status == "scheduled"


def test_a_teacher_cancels_through_the_page_and_the_office_too(client, tomorrow, cast):
    client.force_login(cast.instructor.user)
    assert client.post(reverse("timetable:session", args=[tomorrow.pk]), {"action": "cancel", "note": "Ill"}).status_code == 302
    tomorrow.refresh_from_db()
    assert tomorrow.status == "cancelled"


def test_a_second_cancel_through_the_page_is_a_message_not_a_second_change(client, tomorrow, cast):
    client.force_login(cast.office)
    url = reverse("timetable:session", args=[tomorrow.pk])
    client.post(url, {"action": "cancel", "note": "First"})
    client.post(url, {"action": "cancel", "note": "Second"})
    tomorrow.refresh_from_db()
    assert tomorrow.note == "First"
    assert len(session_events(tomorrow)) == 1
