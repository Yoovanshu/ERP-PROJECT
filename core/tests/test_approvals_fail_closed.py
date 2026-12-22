"""An approval chain with nothing in it never approves by itself: starting one fails closed, and every caller turns that into a message.

The engine raises `NoApprovalChain` when the policy is missing or has no steps. Bookings and leave refuse the request with their own
problem class (so a page shows the words), and nothing is saved, held or applied. Fee waivers, PhD awards and the Service Desk are
checked in their own modules.
"""
import datetime

import pytest
from django.utils import timezone

from core import approvals
from core.models import ApprovalPolicy, ApprovalStep
from core.seed import seed_policies
from modules.attendance import services as attendance
from modules.attendance.models import AttendanceRecord, LeaveRequest
from modules.bookings import services as bookings
from modules.bookings.models import BookingRequest
from modules.spaces.models import VenueOccupancy


class Plain:
    """A request that has the two fields the engine sets, so `start` can be tried without a table."""

    approval_policy = None
    current_step = 0

    def approval_steps(self):
        return []


def test_starting_with_no_policy_an_unknown_key_or_an_empty_policy_is_refused_and_touches_nothing(db):
    empty = ApprovalPolicy.objects.create(key="empty-chain", name="Empty chain")
    for kwargs in ({}, {"policy_key": "no-such-chain"}, {"policy_key": "empty-chain"}, {"policy": empty}, {"policy": None}):
        request = Plain()
        with pytest.raises(approvals.NoApprovalChain, match="not set up"):
            approvals.start(request, **kwargs)
        assert request.approval_policy is None and request.current_step == 0  # left as it was


def test_a_chain_with_a_step_starts_on_step_one_and_returns_nothing_to_act_on(db, roles):
    policy = ApprovalPolicy.objects.create(key="one-step", name="One step")
    ApprovalStep.objects.create(policy=policy, order=1, label="Office", role_id="office_staff", scope="any")
    booking = BookingRequest()
    assert approvals.start(booking, policy=policy) is None
    assert booking.approval_policy == policy and booking.current_step == 1 and booking.current_step_def().label == "Office"


@pytest.mark.parametrize("state", ["missing", "empty"])
def test_a_hall_request_with_no_chain_is_refused_and_holds_no_hall(state, db, roles, faculty, venue, aware):
    if state == "empty":
        ApprovalPolicy.objects.create(key="faculty-booking", name="Faculty booking")
    with pytest.raises(bookings.BookingProblem, match="Settings, Approval chains"):
        bookings.request_booking(faculty.user, venue, aware(2, "10:00"), aware(2, "11:00"), "Faculty meeting", kind="meeting")
    assert not BookingRequest.objects.exists() and not VenueOccupancy.objects.exists()


@pytest.mark.parametrize("state", ["missing", "empty"])
def test_a_leave_request_with_no_chain_is_refused_and_changes_no_register(state, db, roles, student):
    if state == "empty":
        ApprovalPolicy.objects.create(key="leave", name="Duty or medical leave")
    today = timezone.localdate()
    with pytest.raises(attendance.AttendanceProblem, match="Settings, Approval chains"):
        attendance.submit_leave(student, "medical", today, today + datetime.timedelta(days=1), "Fever", user=student.user)
    assert not LeaveRequest.objects.exists() and not AttendanceRecord.objects.exists()


def test_the_seeded_chains_all_have_steps_so_every_request_can_still_be_made(db, roles, faculty, student, venue, aware):
    from modules.fees.seed import seed_policy as seed_fee_chain
    from modules.phd.seed import seed_policy as seed_phd_chain

    seed_policies()
    seed_fee_chain()
    seed_phd_chain()
    assert ApprovalPolicy.objects.count() >= 7
    assert [p.key for p in ApprovalPolicy.objects.all() if not p.steps.exists()] == []
    booking = bookings.request_booking(faculty.user, venue, aware(2, "10:00"), aware(2, "11:00"), "Faculty meeting", kind="meeting")
    assert booking.status == "pending" and booking.current_step_def().role_id == "office_staff"
    today = timezone.localdate()
    leave = attendance.submit_leave(student, "medical", today, today, "Fever", user=student.user)
    assert leave.status == "pending" and leave.current_step_def().role_id == "programme_coordinator"
