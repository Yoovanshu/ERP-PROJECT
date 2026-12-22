"""A fee waiver the Dean has already decided cannot be decided again: an approved waiver is not undone, a rejected one is not applied later."""
import pytest
from django.core.exceptions import PermissionDenied
from django.urls import reverse

from core import approvals
from modules.fees import waivers
from modules.fees.models import FeeWaiver


def test_an_approved_waiver_cannot_be_rejected_afterwards_and_the_fee_stays_waived(record, office, dean, waiver_chain, client):
    waiver = waivers.request_waiver(record, office, "Hardship")
    assert waivers.decide(waiver, dean, "approve") == "approved"
    client.force_login(dean)
    client.post(reverse("fees:waiver_decide", args=[waiver.pk]), {"decision": "reject", "comment": "changed my mind"})
    record.refresh_from_db()
    waiver.refresh_from_db()
    assert record.status == "waived" and waiver.status == "approved"
    assert waiver.approval_history().count() == 1
    with pytest.raises(PermissionDenied):
        waivers.decide(waiver, dean, "reject", "again")


def test_a_rejected_waiver_cannot_be_sent_back_or_approved_over_a_newer_request(record, office, dean, waiver_chain, client):
    old = waivers.request_waiver(record, office, "Hardship")
    waivers.decide(old, dean, "reject", "No")
    newer = waivers.request_waiver(record, office, "Hardship again")
    client.force_login(dean)
    for decision in ("return", "approve"):
        client.post(reverse("fees:waiver_decide", args=[old.pk]), {"decision": decision, "comment": "x"})
    record.refresh_from_db()
    newer.refresh_from_db()
    old.refresh_from_db()
    assert old.status == "rejected" and newer.status == "pending" and record.status == "waiver_requested"
    assert approvals.can_act(dean, old) is False and approvals.can_act(dean, newer) is True


def test_a_waiver_decided_on_another_copy_is_refused(record, office, dean, waiver_chain):
    waiver = waivers.request_waiver(record, office, "Hardship")
    old_copy = FeeWaiver.objects.get(pk=waiver.pk)
    assert waivers.decide(waiver, dean, "approve") == "approved"
    with pytest.raises(PermissionDenied):
        waivers.decide(old_copy, dean, "reject", "No")
    record.refresh_from_db()
    assert record.status == "waived"


def test_a_waiting_waiver_is_still_approved_by_the_dean(record, office, dean, waiver_chain):
    waiver = waivers.request_waiver(record, office, "Hardship")
    assert waivers.decide(waiver, dean, "approve") == "approved"
    record.refresh_from_db()
    assert record.status == "waived"
