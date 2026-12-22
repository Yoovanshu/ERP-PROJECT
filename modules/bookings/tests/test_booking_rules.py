"""Hall requests: scope lists for Settings, office staff can ask but never approve their own request, advisors approve only for their own
bodies, and the public campus board shows only approved bookings."""
import datetime

import pytest
from django.core.exceptions import PermissionDenied
from django.urls import reverse
from django.utils import timezone

from core import approvals, scopes
from core.models import RoleAssignment
from core.seed import seed_policies
from core.services import assign_role, scope_problem
from modules.bookings import services
from modules.bookings.models import BookingRequest, StudentBody
from modules.spaces import selectors, services as halls
from modules.spaces.models import VenueOccupancy


@pytest.fixture
def policies(db, roles):
    seed_policies()


@pytest.fixture
def dean(make_user):
    return make_user("dean@test.example", "dean", first_name="Dara")


@pytest.fixture
def admin(make_user):
    return make_user("admin@test.example", "super_admin", first_name="Asha")


@pytest.fixture
def second_clerk(make_user):
    return make_user("clerk2@test.example", "office_staff", first_name="Divya")


@pytest.fixture
def body(faculty, db):
    item = StudentBody.objects.create(name="Analytics Committee", kind="committee")
    services.set_advisor(item, faculty)
    return item


def request_hall(user, venue, aware, title="Faculty meeting", body=None, days=2):
    return services.request_booking(user, venue, aware(days, "10:00"), aware(days, "11:00"), title, kind="meeting", body=body)


# --- scope lists for Settings --------------------------------------------------------------------------------------------

def test_student_bodies_and_halls_are_offered_as_scopes_and_checked(db, roles, make_user, venue, faculty):
    body = StudentBody.objects.create(name="Finance Club", kind="club")
    assert {"student_body", "venue"} <= set(scopes.available_types())
    assert (str(body.pk), "Finance Club") in scopes.choices("student_body")
    assert (str(venue.pk), venue.name) in scopes.choices("venue")
    person = make_user("advisor@test.example", "faculty")
    assert scope_problem("faculty_advisor", "student_body", str(body.pk)) == ""
    assert scope_problem("faculty_advisor", "student_body", "no-such-body") != ""
    assert scope_problem("office_staff", "venue", str(venue.pk)) == "" and scope_problem("office_staff", "venue", "no-such-hall") != ""
    with pytest.raises(ValueError):
        assign_role(person, "faculty_advisor", "student_body", "no-such-body")
    row = assign_role(person, "faculty_advisor", "student_body", str(body.pk))
    assert row.scope_id == str(body.pk)


# --- office staff and requests -------------------------------------------------------------------------------------------

def test_office_staff_can_ask_for_a_hall_from_the_office_portal_but_not_approve_it(policies, office, second_clerk, venue, aware, client):
    client.force_login(office)
    page = client.get(reverse("bookings:book"), {"date": (datetime.date.today() + datetime.timedelta(days=3)).isoformat(), "start": "10:00", "end": "11:00",
                                                  "attendance": 20})
    assert page.status_code == 200 and venue.name in page.content.decode()
    booking = request_hall(office, venue, aware)
    assert booking.status == "pending" and booking.approval_policy.key == "faculty-booking"
    assert approvals.can_act(office, booking) is False
    with pytest.raises(PermissionDenied):
        approvals.decide(office, booking, "approve")
    client.post(reverse("bookings:decide", args=[booking.pk]), {"decision": "approve"})
    booking.refresh_from_db()
    assert booking.status == "pending"
    assert approvals.can_act(second_clerk, booking) is True
    approvals.decide(second_clerk, booking, "approve")
    booking.refresh_from_db()
    assert booking.status == "approved"


def test_the_office_menu_offers_booking_to_office_staff_only(office, dean):
    from core.modules import registry

    def urls(user):
        return [item.url() for _, items in registry.nav_for(user, "office") for item in items]

    assert reverse("bookings:mine") in urls(office) and reverse("bookings:mine") not in urls(dean)


def test_the_dean_cannot_decide_a_step_the_chain_gives_to_office_staff(policies, office, dean, venue, aware):
    booking = request_hall(office, venue, aware)
    assert approvals.can_act(dean, booking) is False
    with pytest.raises(PermissionDenied):
        approvals.decide(dean, booking, "approve")


def test_the_super_admin_opens_no_hall_or_booking_office_page(policies, admin, office, venue, body, aware, client):
    booking = request_hall(office, venue, aware)
    client.force_login(admin)
    urls = [reverse(n) for n in ("bookings:office", "bookings:bodies", "bookings:approvals", "bookings:mine", "bookings:book", "spaces:halls", "spaces:hall_new")]
    urls += [reverse("bookings:body", args=[body.pk]), reverse("bookings:detail", args=[booking.pk]), reverse("spaces:hall_edit", args=[venue.pk])]
    for url in urls:
        assert client.get(url).status_code == 403, url
    assert client.post(reverse("bookings:decide", args=[booking.pk]), {"decision": "approve"}).status_code == 403
    booking.refresh_from_db()
    assert booking.status == "pending"


# --- advisors only for their bodies ----------------------------------------------------------------------------------------

def test_a_faculty_advisor_approves_only_for_their_own_body(policies, venue, aware, make_user, faculty, student):
    from modules.people.models import Faculty

    mine = StudentBody.objects.create(name="Analytics Committee", kind="committee")
    other = StudentBody.objects.create(name="Finance Club", kind="club")
    services.set_advisor(mine, faculty)
    rival = Faculty.objects.create(user=make_user("rival@test.example", "faculty"), title="Dr.", full_name="Rival Advisor", designation="assistant_professor", is_public=False)
    services.set_advisor(other, rival)
    bearer = make_user("bearer@test.example", "student")
    assign_role(bearer, "office_bearer", "student_body", str(mine.pk))
    bearer.clear_role_cache()
    booking = request_hall(bearer, venue, aware, "Workshop", body=mine)
    assert booking.approval_policy.key == "student-event"
    assert approvals.can_act(faculty.user, booking) is True
    assert approvals.can_act(rival.user, booking) is False
    with pytest.raises(PermissionDenied):
        approvals.decide(rival.user, booking, "approve")
    assert faculty.user in approvals.approvers_for_current_step(booking) and rival.user not in approvals.approvers_for_current_step(booking)


def test_an_advisor_whose_role_ended_gets_no_request_and_cannot_decide(policies, venue, aware, make_user, faculty):
    body = StudentBody.objects.create(name="Analytics Committee", kind="committee")
    services.set_advisor(body, faculty)
    RoleAssignment.objects.filter(user=faculty.user, role_id="faculty_advisor").update(valid_until=datetime.date.today() - datetime.timedelta(days=1))
    faculty.user.clear_role_cache()
    bearer = make_user("bearer@test.example", "student")
    assign_role(bearer, "office_bearer", "student_body", str(body.pk))
    bearer.clear_role_cache()
    booking = request_hall(bearer, venue, aware, "Workshop", body=body)
    assert approvals.can_act(faculty.user, booking) is False
    assert faculty.user not in approvals.approvers_for_current_step(booking)


# --- the public board shows only approved bookings -------------------------------------------------------------------------

def test_a_request_still_waiting_is_not_on_the_public_board_or_day_grid(policies, office, venue, aware, client):
    booking = request_hall(office, venue, aware, "Secret faculty gathering", days=0)
    booking.refresh_from_db()
    assert VenueOccupancy.objects.filter(source_id=str(booking.id), status="held").exists()
    start = aware(0, "00:00") - datetime.timedelta(minutes=1)
    for url in ("/campus/", "/campus/board/", "/"):
        page = client.get(url).content.decode()
        assert "Secret faculty gathering" not in page and office.full_name not in page, url
    assert all(row["now"] is None and row["next"] is None for row in halls.now_and_next(at=start))
    assert any(b["occ"].title == "Secret faculty gathering" for row in selectors.day_grid(timezone.localdate())["rows"] for b in row["blocks"])  # the office sees the hold


def test_it_appears_on_the_public_board_once_it_is_approved(policies, office, second_clerk, venue, aware, client):
    booking = request_hall(office, venue, aware, "Public lecture", days=0)
    approvals.decide(second_clerk, booking, "approve")
    page = client.get("/campus/").content.decode()
    assert "Public lecture" in page
    grid = selectors.day_grid(timezone.localdate(), public=True)
    assert any(b["occ"].title == "Public lecture" for row in grid["rows"] for b in row["blocks"])


def test_a_withdrawn_request_leaves_the_board_empty_too(policies, office, venue, aware, client):
    booking = request_hall(office, venue, aware, "Cancelled event", days=0)
    services.cancel(booking, office)
    assert "Cancelled event" not in client.get("/campus/").content.decode()
    assert BookingRequest.objects.get(pk=booking.pk).status == "cancelled"
