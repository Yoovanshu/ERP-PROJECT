"""A hall request that is decided, withdrawn or lapsed cannot be decided again: a rejected request never takes the hall back."""
import pytest
from django.core.exceptions import PermissionDenied
from django.urls import reverse

from core import approvals
from core.seed import seed_policies
from modules.bookings import services
from modules.bookings.models import BookingRequest
from modules.spaces.models import VenueOccupancy


@pytest.fixture
def booking(db, roles, make_user, venue, aware):
    seed_policies()
    requester = make_user("faculty-host@test.example", "faculty")
    return services.request_booking(requester, venue, aware(2, "10:00"), aware(2, "11:00"), "Guest talk", kind="guest_lecture")


@pytest.fixture
def clerk(make_user):
    return make_user("clerk2@test.example", "office_staff")


def post_decision(client, who, booking, decision, comment=""):
    client.force_login(who)
    return client.post(reverse("bookings:decide", args=[booking.pk]), {"decision": decision, "comment": comment})


def test_a_rejected_request_cannot_be_approved_and_the_hall_stays_free(booking, clerk, client):
    approvals.decide(clerk, booking, "reject", "The hall is closed that day")
    assert not VenueOccupancy.objects.filter(source_id=str(booking.pk), status__in=("held", "confirmed")).exists()
    post_decision(client, clerk, booking, "approve")
    booking.refresh_from_db()
    assert booking.status == "rejected" and booking.approval_history().count() == 1
    assert not VenueOccupancy.objects.filter(source_id=str(booking.pk), status__in=("held", "confirmed")).exists()


def test_an_approved_request_cannot_be_rejected_afterwards(booking, clerk, client):
    assert approvals.decide(clerk, booking, "approve") == "approved"
    post_decision(client, clerk, booking, "reject", "Changed my mind")
    booking.refresh_from_db()
    assert booking.status == "approved" and booking.approval_history().count() == 1
    with pytest.raises(PermissionDenied):
        approvals.decide(clerk, booking, "reject", "Again")


def test_a_withdrawn_request_cannot_be_approved(booking, clerk, client):
    services.close(booking, "cancelled", booking.requester)
    booking.refresh_from_db()
    post_decision(client, clerk, booking, "approve")
    booking.refresh_from_db()
    assert booking.status == "cancelled" and approvals.can_act(clerk, booking) is False


def test_two_copies_of_the_same_request_cannot_both_be_decided(booking, clerk):
    old_copy = BookingRequest.objects.get(pk=booking.pk)
    assert approvals.decide(clerk, booking, "approve") == "approved"
    with pytest.raises(PermissionDenied):
        approvals.decide(clerk, old_copy, "return", "Please end earlier")
    assert BookingRequest.objects.get(pk=booking.pk).status == "approved"


def test_a_waiting_request_is_still_approved_by_office_staff(booking, clerk, client):
    assert approvals.can_act(clerk, booking) is True
    post_decision(client, clerk, booking, "approve")
    booking.refresh_from_db()
    assert booking.status == "approved"
