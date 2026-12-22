"""A kind of request with no approval chain steps never issues by itself. Only the Dean's explicit "issue at once" switch does."""
import pytest
from django.urls import reverse

from core.models import ApprovalPolicy
from modules.services import services
from modules.services.models import ServiceRequest


@pytest.fixture
def library_card(desk):
    return desk["library-card"]  # a kind of request with no letter template, so no PDF engine is needed


@pytest.mark.parametrize("state", ["no chain", "empty chain"])
def test_a_request_with_no_chain_steps_is_refused_and_nothing_is_issued(state, library_card, student):
    library_card.approval_policy = None if state == "no chain" else ApprovalPolicy.objects.create(key="empty-chain", name="Empty chain")
    library_card.save()
    with pytest.raises(services.DeskProblem, match="no approval chain"):
        services.submit_request(student, library_card, "New card", {}, student.user)
    assert not ServiceRequest.objects.exists()


def test_the_student_sees_the_reason_on_the_page_and_no_request_is_made(library_card, student, client):
    library_card.approval_policy = None
    library_card.save()
    client.force_login(student.user)
    page = client.post(reverse("services:request_new", args=[library_card.key]), {"purpose": "New card"}, follow=True).content.decode()
    assert "no approval chain" in page and not ServiceRequest.objects.exists()


def test_only_the_explicit_issue_at_once_switch_skips_the_chain(library_card, student):
    library_card.approval_policy = None
    library_card.auto_issue = True
    library_card.save()
    request = services.submit_request(student, library_card, "New card", {}, student.user)
    assert request.status == "approved" and request.approval_policy_id is None


def test_a_chain_with_steps_still_waits_for_a_person(library_card, student):
    request = services.submit_request(student, library_card, "New card", {}, student.user)
    assert request.status == "submitted" and request.current_step_def().role_id == "office_staff"
