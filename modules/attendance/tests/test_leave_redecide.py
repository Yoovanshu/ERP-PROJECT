"""A leave request the coordinator has already decided cannot be decided again: an approved leave is not rejected after the classes were marked."""
import pytest
from django.core.exceptions import PermissionDenied
from django.urls import reverse
from django.utils import timezone

from core import approvals
from core.seed import seed_policies
from modules.attendance import services
from modules.attendance.models import LeaveRequest


@pytest.fixture
def leave(db, roles, cast):
    seed_policies()
    today = timezone.localdate()
    return services.submit_leave(cast.student, "medical", today, today, "Fever", user=cast.student.user)


def post_decision(client, who, request, decision, comment=""):
    client.force_login(who)
    return client.post(reverse("attendance:leave_decide", args=[request.pk]), {"decision": decision, "comment": comment})


def test_an_approved_leave_cannot_be_rejected_afterwards(leave, cast, client):
    assert approvals.decide(cast.coordinator, leave, "approve") == "approved"
    post_decision(client, cast.coordinator, leave, "reject", "Changed my mind")
    leave.refresh_from_db()
    assert leave.status == "approved" and leave.approval_history().count() == 1
    assert approvals.can_act(cast.coordinator, leave) is False
    with pytest.raises(PermissionDenied):
        approvals.decide(cast.coordinator, leave, "reject", "Again")


def test_a_rejected_leave_cannot_be_approved_later(leave, cast, client):
    approvals.decide(cast.coordinator, leave, "reject", "Not covered")
    post_decision(client, cast.coordinator, leave, "approve")
    leave.refresh_from_db()
    assert leave.status == "rejected" and leave.approval_history().count() == 1


def test_a_cancelled_leave_cannot_be_approved(leave, cast, client):
    services.cancel_leave(leave, cast.student.user)
    post_decision(client, cast.coordinator, leave, "approve")
    leave.refresh_from_db()
    assert leave.status == "cancelled" and leave.approval_history().count() == 0


def test_two_copies_of_the_same_leave_cannot_both_be_decided(leave, cast):
    old_copy = LeaveRequest.objects.get(pk=leave.pk)
    assert approvals.decide(cast.coordinator, leave, "approve") == "approved"
    with pytest.raises(PermissionDenied):
        approvals.decide(cast.coordinator, old_copy, "reject", "No")
    assert LeaveRequest.objects.get(pk=leave.pk).status == "approved"


def test_a_waiting_leave_is_still_decided_by_the_coordinator_of_the_programme(leave, cast, client):
    assert approvals.can_act(cast.coordinator, leave) is True
    post_decision(client, cast.coordinator, leave, "approve")
    leave.refresh_from_db()
    assert leave.status == "approved"
