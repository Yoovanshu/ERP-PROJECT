"""A request that is not waiting cannot be decided, and two decisions on two copies of the same request cannot both count.

The engine (core/approvals.py) is tested here with hall requests; each module that uses the engine has its own file of the same
kind next to its other tests (services, fee waivers, bookings, attendance leave, PhD awards).
"""
import pytest
from django.core.exceptions import PermissionDenied

from core import approvals
from core.seed import seed_policies
from modules.bookings import services as bookings
from modules.bookings.models import BookingRequest


@pytest.fixture
def policies(db, roles):
    seed_policies()


@pytest.fixture
def waiting(policies, make_user, venue, aware):
    clerk = make_user("clerk@test.example", "faculty", "office_staff")
    return bookings.request_booking(clerk, venue, aware(2, "10:00"), aware(2, "11:00"), "Faculty meeting", kind="meeting")


@pytest.fixture
def second_clerk(make_user):
    return make_user("clerk2@test.example", "office_staff")


@pytest.mark.parametrize("status", ["approved", "rejected", "returned", "cancelled", "expired"])
def test_can_act_is_false_once_the_request_is_no_longer_waiting(status, waiting, second_clerk):
    assert approvals.can_act(second_clerk, waiting) is True
    BookingRequest.objects.filter(pk=waiting.pk).update(status=status)
    waiting.refresh_from_db()
    assert approvals.can_act(second_clerk, waiting) is False
    assert approvals.is_waiting(waiting) is False


@pytest.mark.parametrize("status", ["approved", "rejected", "returned", "cancelled"])
def test_deciding_a_request_that_is_not_waiting_is_refused_and_records_nothing(status, waiting, second_clerk):
    BookingRequest.objects.filter(pk=waiting.pk).update(status=status)
    waiting.refresh_from_db()
    for decision in ("approve", "reject", "return"):
        with pytest.raises(PermissionDenied):
            approvals.decide(second_clerk, waiting, decision, "A reason")
    waiting.refresh_from_db()
    assert waiting.status == status and waiting.approval_history().count() == 0


def test_a_second_decision_on_an_old_copy_of_the_request_is_refused(waiting, second_clerk, make_user):
    """Two people open the same request. One approves. The other, still holding the copy that said "waiting", presses reject."""
    other = make_user("clerk3@test.example", "office_staff")
    first_copy = BookingRequest.objects.get(pk=waiting.pk)
    second_copy = BookingRequest.objects.get(pk=waiting.pk)
    assert approvals.decide(second_clerk, first_copy, "approve") == "approved"
    assert second_copy.status == "pending"  # the old copy still looks decidable
    with pytest.raises(PermissionDenied):
        approvals.decide(other, second_copy, "reject", "Changed my mind")
    waiting.refresh_from_db()
    assert waiting.status == "approved"
    assert [a.decision for a in waiting.approval_history()] == ["approve"]
    assert second_copy.status == "approved"  # the engine refreshed the copy it was handed


def test_the_same_person_pressing_approve_twice_records_one_decision(waiting, second_clerk):
    copy = BookingRequest.objects.get(pk=waiting.pk)
    assert approvals.decide(second_clerk, waiting, "approve") == "approved"
    with pytest.raises(PermissionDenied):
        approvals.decide(second_clerk, copy, "approve")
    assert waiting.approval_history().count() == 1


def test_a_waiting_request_is_still_decided_normally(waiting, second_clerk):
    assert approvals.can_act(second_clerk, waiting) is True
    assert approvals.decide(second_clerk, waiting, "return", "Please end by 19:30") == "returned"
    waiting.refresh_from_db()
    assert waiting.status == "returned"
