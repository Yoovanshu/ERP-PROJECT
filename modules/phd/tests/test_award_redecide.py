"""A PhD award that the Dean has already decided cannot be decided again: a rejected one is not turned into a degree later."""
import pytest
from django.core.exceptions import PermissionDenied
from django.urls import reverse

from core import approvals
from modules.phd import awards
from modules.phd.models import PhDAward, PhDScholar

from .test_phd_roles import chain, coordinator, dean, scholar, viva  # noqa: F401  (the fixtures these tests share)


def test_a_rejected_award_cannot_be_approved_afterwards(viva, scholar, coordinator, dean, chain, client):
    award = awards.record_viva(viva, coordinator, "Recommended for award")
    assert awards.decide(award, dean, "reject", "The examiners' report is missing.") == "rejected"
    assert approvals.can_act(dean, award) is False
    with pytest.raises(PermissionDenied):
        awards.decide(award, dean, "approve")
    client.force_login(dean)
    client.post(reverse("phd:award_decide", args=[award.pk]), {"decision": "approve"})
    award.refresh_from_db()
    assert award.status == "rejected" and PhDScholar.objects.get(pk=scholar.pk).stage == "research"


def test_an_approved_award_cannot_be_rejected_afterwards_and_the_degree_stands(viva, scholar, coordinator, dean, chain, client):
    award = awards.record_viva(viva, coordinator, "Recommended for award")
    assert awards.decide(award, dean, "approve") == "approved"
    client.force_login(dean)
    client.post(reverse("phd:award_decide", args=[award.pk]), {"decision": "reject", "comment": "Changed my mind"})
    award.refresh_from_db()
    assert award.status == "approved" and PhDScholar.objects.get(pk=scholar.pk).stage == "awarded"
    assert award.approval_history().count() == 1


def test_two_copies_of_the_same_award_cannot_both_be_decided(viva, scholar, coordinator, dean, chain):
    award = awards.record_viva(viva, coordinator)
    old_copy = PhDAward.objects.get(pk=award.pk)
    assert awards.decide(award, dean, "approve") == "approved"
    with pytest.raises(PermissionDenied):
        awards.decide(old_copy, dean, "reject", "No")
    assert PhDAward.objects.get(pk=award.pk).status == "approved"


def test_a_waiting_award_is_still_decided_by_the_dean(viva, scholar, coordinator, dean, chain):
    award = awards.record_viva(viva, coordinator)
    assert approvals.can_act(dean, award) is True
    assert awards.decide(award, dean, "approve") == "approved"
    assert PhDScholar.objects.get(pk=scholar.pk).stage == "awarded"


def test_rejecting_an_award_writes_no_note_to_the_audit_log(viva, scholar, coordinator, dean, chain):
    from core.models import AuditEvent

    award = awards.record_viva(viva, coordinator, "Recommended for award")
    awards.decide(award, dean, "reject", "The examiners' report is missing. The scholar's father is unwell.")
    event = AuditEvent.objects.filter(object_type="phd.PhDAward", action="reject").latest("id")
    assert event.changes["after"]["note_given"] is True
    assert "examiners" not in f"{event.summary} {event.changes}" and "father" not in f"{event.summary} {event.changes}"
    award.refresh_from_db()
    assert "examiners" in award.decision_note  # the words stay on the award
