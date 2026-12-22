"""An extra or moved class holds only a hall its teacher may use, for a time that has not passed and no longer than the hall allows."""
import datetime

import pytest
from django.core.exceptions import PermissionDenied
from django.urls import reverse
from django.utils import timezone

from modules.spaces.models import Venue, VenueOccupancy
from modules.timetable import classes, services
from modules.timetable.models import ClassSession


@pytest.fixture
def auditorium(db):
    return Venue.objects.create(name="Auditorium", kind="auditorium", capacity=300, bookable_by=["faculty", "office_staff"], min_notice_hours=0,
                                max_duration_hours=12)


@pytest.fixture
def office_hall(db):
    return Venue.objects.create(name="Board room", kind="seminar_room", capacity=20, bookable_by=[], min_notice_hours=0)


@pytest.fixture
def tomorrow(structure, aware):
    return ClassSession.objects.create(group=structure["group"], date=timezone.localdate() + datetime.timedelta(days=1),
                                       starts_at=aware(1, "10:00"), ends_at=aware(1, "11:00"))


def extra(structure, cast, venue, aware, user=None, start=(20, "00:00"), end=(23, "00:00")):
    return classes.add_extra(structure["group"], aware(*start), aware(*end), venue, user or cast.instructor.user, "Revision")


def nothing_held(venue):
    return not VenueOccupancy.objects.filter(venue=venue).exists()


# --- an extra class ---------------------------------------------------------------------------------------------------

def test_a_teacher_cannot_hold_an_auditorium_for_an_extra_class(structure, cast, auditorium, aware):
    with pytest.raises(services.TimetableProblem, match="not a teaching hall"):
        extra(structure, cast, auditorium, aware, start=(20, "10:00"), end=(20, "11:00"))
    assert nothing_held(auditorium) and not ClassSession.objects.filter(status="extra").exists()


def test_a_teacher_cannot_hold_a_hall_kept_for_the_office(structure, cast, office_hall, aware):
    with pytest.raises(services.TimetableProblem, match="cannot be booked from your account"):
        extra(structure, cast, office_hall, aware, start=(20, "10:00"), end=(20, "11:00"))
    assert nothing_held(office_hall)


def test_a_teacher_cannot_hold_a_hall_for_days(structure, cast, venue, aware):
    with pytest.raises(services.TimetableProblem, match="at most 4 hours"):
        extra(structure, cast, venue, aware, start=(20, "00:00"), end=(23, "00:00"))
    assert nothing_held(venue)


def test_a_teacher_cannot_hold_a_hall_that_is_switched_off(structure, cast, venue, aware):
    Venue.objects.filter(pk=venue.pk).update(is_active=False)
    venue.refresh_from_db()
    with pytest.raises(services.TimetableProblem, match="not in use"):
        extra(structure, cast, venue, aware, start=(20, "10:00"), end=(20, "11:00"))


def test_a_teacher_cannot_set_an_extra_class_in_the_past_or_ending_before_it_starts(structure, cast, venue, aware):
    with pytest.raises(services.TimetableProblem, match="has not passed"):
        extra(structure, cast, venue, aware, start=(-2, "10:00"), end=(-2, "11:00"))
    with pytest.raises(services.TimetableProblem, match="end time must be after"):
        extra(structure, cast, venue, aware, start=(20, "11:00"), end=(20, "10:00"))
    assert nothing_held(venue)


def test_a_teacher_adds_an_extra_class_in_a_teaching_hall_their_role_may_use(structure, cast, venue, aware):
    session = extra(structure, cast, venue, aware, start=(20, "10:00"), end=(20, "11:00"))
    assert session.status == "extra" and VenueOccupancy.objects.filter(venue=venue, source_id=str(session.id), status="confirmed").exists()


def test_office_staff_still_place_an_extra_class_in_any_hall_for_any_length(structure, cast, auditorium, office_hall, aware):
    assert extra(structure, cast, auditorium, aware, user=cast.office, start=(20, "00:00"), end=(21, "00:00")).status == "extra"
    assert extra(structure, cast, office_hall, aware, user=cast.office, start=(22, "10:00"), end=(22, "11:00")).status == "extra"


def test_nobody_places_a_class_that_ends_before_it_starts_not_even_office_staff(structure, cast, venue, aware):
    with pytest.raises(services.TimetableProblem):
        extra(structure, cast, venue, aware, user=cast.office, start=(20, "11:00"), end=(20, "10:00"))
    with pytest.raises(services.TimetableProblem, match="start and an end"):
        classes.add_extra(structure["group"], None, aware(20, "10:00"), venue, cast.office)


def test_a_teacher_of_another_group_is_still_refused_before_anything_else(structure, cast, venue, aware):
    with pytest.raises(PermissionDenied):
        extra(structure, cast, venue, aware, user=cast.other_teacher.user, start=(20, "10:00"), end=(20, "11:00"))


# --- a moved class ------------------------------------------------------------------------------------------------------

def test_a_teacher_cannot_move_a_class_into_an_auditorium_and_the_class_stays_where_it_was(tomorrow, cast, auditorium, aware):
    with pytest.raises(services.TimetableProblem, match="not a teaching hall"):
        classes.reschedule(tomorrow, aware(2, "14:00"), aware(2, "15:00"), auditorium, cast.instructor.user, "x")
    tomorrow.refresh_from_db()
    assert tomorrow.status == "scheduled" and nothing_held(auditorium)
    assert ClassSession.objects.count() == 1


def test_a_teacher_cannot_move_a_class_to_a_multi_day_slot(tomorrow, cast, venue, aware):
    with pytest.raises(services.TimetableProblem, match="at most 4 hours"):
        classes.reschedule(tomorrow, aware(2, "09:00"), aware(5, "09:00"), venue, cast.instructor.user)
    tomorrow.refresh_from_db()
    assert tomorrow.status == "scheduled"


def test_a_teacher_moves_a_class_to_a_hall_they_may_use(tomorrow, cast, venue, aware):
    assert classes.reschedule(tomorrow, aware(2, "14:00"), aware(2, "15:00"), venue, cast.instructor.user).status == "scheduled"


# --- the pages show a message, never a server error ---------------------------------------------------------------------

def post_extra(client, structure, **fields):
    return client.post(reverse("timetable:extra") + f"?group={structure['group'].pk}", {"group": structure["group"].pk, "note": "x", **fields})


def test_the_extra_class_page_refuses_an_auditorium_with_a_message(client, structure, cast, auditorium, aware):
    client.force_login(cast.instructor.user)
    response = post_extra(client, structure, starts_at=aware(20, "10:00").isoformat(), ends_at=aware(20, "11:00").isoformat(), venue=auditorium.pk)
    assert response.status_code == 200 and "not a teaching hall" in response.content.decode()
    assert nothing_held(auditorium) and not ClassSession.objects.filter(status="extra").exists()


@pytest.mark.parametrize("fields", [
    {"starts_at": "not a date", "ends_at": "2026-12-01T11:00:00+05:30"},
    {"starts_at": "2026-13-45T10:00:00", "ends_at": "2026-12-01T11:00:00+05:30"},
    {"starts_at": "2026-12-01T10:00:00+05:30"},
])
def test_a_bad_time_on_the_extra_class_page_is_a_message_not_a_server_error(client, structure, cast, venue, fields):
    client.force_login(cast.instructor.user)
    response = post_extra(client, structure, venue=venue.pk, **fields)
    assert response.status_code == 200 and "Choose a start and an end time" in response.content.decode()


def test_a_missing_or_unknown_hall_is_a_message_not_a_server_error(client, structure, cast, aware):
    client.force_login(cast.instructor.user)
    times = {"starts_at": aware(20, "10:00").isoformat(), "ends_at": aware(20, "11:00").isoformat()}
    assert "Choose a hall" in post_extra(client, structure, **times).content.decode()
    assert "Choose a hall" in post_extra(client, structure, venue="not-a-hall", **times).content.decode()


def test_the_extra_class_page_adds_a_class_in_a_teaching_hall(client, structure, cast, venue, aware):
    client.force_login(cast.instructor.user)
    response = post_extra(client, structure, starts_at=aware(20, "10:00").isoformat(), ends_at=aware(20, "11:00").isoformat(), venue=venue.pk)
    assert response.status_code == 302 and ClassSession.objects.filter(status="extra").count() == 1


def test_the_session_page_refuses_a_bad_move_with_a_message(client, tomorrow, cast, auditorium, aware):
    client.force_login(cast.instructor.user)
    response = client.post(reverse("timetable:session", args=[tomorrow.pk]), {"action": "move", "note": "x", "venue": auditorium.pk,
                                                                              "starts_at": "garbage", "ends_at": aware(2, "15:00").isoformat()})
    assert response.status_code == 302 and response["Location"] == reverse("timetable:session", args=[tomorrow.pk])
    tomorrow.refresh_from_db()
    assert tomorrow.status == "scheduled"


# --- the slots offered match the rule -------------------------------------------------------------------------------------

def test_the_slots_offered_to_a_teacher_leave_out_halls_kept_for_the_office(structure, cast, venue, office_hall):
    from modules.timetable.models import Period

    Period.objects.create(label="P1", starts_at=datetime.time(10, 0), ends_at=datetime.time(11, 0), order=1)
    teacher = classes.suggest_slots(structure["group"], timezone.localdate(), days=10, user=cast.instructor.user)
    assert teacher and all(venue in slot["venues"] and office_hall not in slot["venues"] for slot in teacher)
    office = classes.suggest_slots(structure["group"], timezone.localdate(), days=10, user=cast.office)
    assert any(office_hall in slot["venues"] for slot in office)  # office staff are offered every teaching hall
