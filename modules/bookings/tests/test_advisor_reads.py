"""A faculty advisor reads a body's hall requests only while they hold the advisor role for that body."""
import datetime

import pytest
from django.urls import reverse

from core.models import RoleAssignment
from core.seed import seed_policies
from core.services import assign_role
from modules.bookings import services
from modules.bookings.models import StudentBody
from modules.people.models import Faculty


@pytest.fixture
def policies(db, roles):
    seed_policies()


@pytest.fixture
def body(faculty, db):
    item = StudentBody.objects.create(name="Analytics Committee", kind="committee")
    services.set_advisor(item, faculty)
    return item


@pytest.fixture
def booking(policies, body, venue, aware, make_user):
    bearer = make_user("bearer@test.example", "student")
    assign_role(bearer, "office_bearer", "student_body", str(body.pk))
    bearer.clear_role_cache()
    return services.request_booking(bearer, venue, aware(2, "10:00"), aware(2, "11:00"), "Closed workshop", kind="workshop", body=body)


def url(booking):
    return reverse("bookings:detail", args=[booking.pk])


def test_the_current_advisor_of_the_body_reads_its_request(client, booking, faculty):
    client.force_login(faculty.user)
    response = client.get(url(booking))
    assert response.status_code == 200 and "Closed workshop" in response.content.decode()


def test_an_advisor_whose_role_ended_by_date_reads_nothing_even_though_the_body_still_names_them(client, booking, body, faculty):
    RoleAssignment.objects.filter(user=faculty.user, role_id="faculty_advisor").update(valid_until=datetime.date.today() - datetime.timedelta(days=1))
    body.refresh_from_db()
    assert body.faculty_advisor == faculty  # the name is still on the body
    client.force_login(faculty.user)
    assert client.get(url(booking)).status_code == 403


def test_an_advisor_whose_role_was_ended_by_hand_reads_nothing(client, booking, body, faculty):
    from core.services import end_role

    end_role(RoleAssignment.objects.get(user=faculty.user, role_id="faculty_advisor", scope_id=str(body.pk)))
    client.force_login(faculty.user)
    assert client.get(url(booking)).status_code == 403


def test_the_advisor_who_took_over_reads_it_and_the_one_replaced_does_not(client, booking, body, faculty, make_user):
    successor = Faculty.objects.create(user=make_user("successor@test.example", "faculty"), title="Dr.", full_name="New Advisor",
                                       designation="assistant_professor", is_public=False)
    services.set_advisor(body, successor)
    client.force_login(successor.user)
    assert client.get(url(booking)).status_code == 200
    client.force_login(faculty.user)
    assert client.get(url(booking)).status_code == 403


def test_an_advisor_of_another_body_reads_nothing(client, booking, make_user):
    other = StudentBody.objects.create(name="Finance Club", kind="club")
    rival = Faculty.objects.create(user=make_user("rival@test.example", "faculty"), title="Dr.", full_name="Rival Advisor",
                                   designation="assistant_professor", is_public=False)
    services.set_advisor(other, rival)
    client.force_login(rival.user)
    assert client.get(url(booking)).status_code == 403


def test_a_request_with_no_body_is_not_opened_by_an_advisor(client, policies, faculty, body, venue, aware, make_user):
    office = make_user("clerk@test.example", "office_staff", first_name="Neha")
    plain = services.request_booking(office, venue, aware(3, "10:00"), aware(3, "11:00"), "Staff meeting", kind="meeting")
    client.force_login(faculty.user)
    assert client.get(url(plain)).status_code == 403
