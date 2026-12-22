"""Fee waivers: office staff ask, the Dean decides, through the approval engine. The person who asked can never decide."""
import pytest
from django.core.exceptions import PermissionDenied
from django.urls import reverse

from core import approvals
from core.models import ApprovalPolicy, AuditEvent, Notification
from modules.fees import waivers
from modules.fees.models import FeeWaiver


@pytest.fixture
def asked(record, office, waiver_chain):
    """A waiver office staff (the `office` fixture) have asked for, waiting for the Dean."""
    return waivers.request_waiver(record, office, "Family hardship; the student's scholarship was delayed.")


def test_office_staff_ask_and_the_record_shows_waiver_requested(dean, asked, record):
    record.refresh_from_db()
    assert record.status == "waiver_requested"
    assert asked.status == "pending" and asked.previous_status == "pending" and asked.current_step_def().role_id == "dean"
    event = AuditEvent.objects.get(object_type="fees.FeeWaiver", object_id=str(asked.pk), action="create")
    assert event.changes["before"]["status"] == "pending" and event.changes["after"]["status"] == "waiver_requested"
    assert event.changes["after"]["reason_given"] is True and "scholarship" not in f"{event.summary} {event.changes}"  # the words stay on the waiver, not in the log
    assert Notification.objects.filter(user=dean, kind="fees", title__startswith="Fee waiver waiting").exists()


def test_a_waiver_needs_a_reason(record, office, waiver_chain):
    with pytest.raises(waivers.WaiverProblem):
        waivers.request_waiver(record, office, "  ")
    record.refresh_from_db()
    assert record.status == "pending" and not FeeWaiver.objects.exists()


def test_only_office_staff_ask_for_a_waiver(record, dean, admin, student, waiver_chain):
    for person in (dean, admin, student.user):
        with pytest.raises(PermissionDenied):
            waivers.request_waiver(record, person, "Please")
    assert not FeeWaiver.objects.exists()


def test_the_person_who_asked_can_never_decide_even_holding_the_dean_role(record, make_user, waiver_chain):
    both = make_user("both@test.example", "office_staff", "dean")
    waiver = waivers.request_waiver(record, both, "Hardship")
    assert approvals.can_act(both, waiver) is False
    with pytest.raises(PermissionDenied):
        waivers.decide(waiver, both, "approve")
    waiver.refresh_from_db()
    assert waiver.status == "pending"


def test_other_office_staff_cannot_decide_it(asked, second_clerk, record):
    assert approvals.can_act(second_clerk, asked) is False
    with pytest.raises(PermissionDenied):
        waivers.decide(asked, second_clerk, "approve")
    record.refresh_from_db()
    assert record.status == "waiver_requested"


def test_the_dean_approves_and_the_fee_is_waived_with_before_and_after_in_the_audit(dean, asked, record, office):
    assert waivers.decide(asked, dean, "approve") == "approved"
    record.refresh_from_db()
    asked.refresh_from_db()
    assert record.status == "waived" and record.verified_by == dean and "scholarship" in record.office_note
    assert asked.status == "approved" and asked.decided_by == dean
    event = AuditEvent.objects.get(object_type="fees.FeeRecord", object_id=str(record.pk), action="approve")
    assert event.changes["before"]["status"] == "waiver_requested" and event.changes["after"]["status"] == "waived"
    assert event.changes["after"]["asked_by"] == office.full_name and event.changes["after"]["approved_by"] == dean.full_name
    assert asked.approval_history().filter(decision="approve", actor=dean).exists()
    assert Notification.objects.filter(user=office, title__startswith="Waiver approved").exists()


def test_not_approving_puts_the_fee_back_as_it_was(asked, record, dean):
    with pytest.raises(waivers.WaiverProblem):
        waivers.decide(asked, dean, "reject", "")  # a reason is needed
    assert waivers.decide(asked, dean, "reject", "The scholarship has been paid.") == "rejected"
    record.refresh_from_db()
    asked.refresh_from_db()
    assert record.status == "pending" and asked.status == "rejected" and asked.decision_note
    again = waivers.request_waiver(record, asked.requested_by, "A new reason with evidence")  # may ask again after a rejection
    assert again.status == "pending"


def test_a_missing_or_empty_chain_refuses_the_request_instead_of_approving_it(record, office, roles):
    with pytest.raises(waivers.WaiverProblem):  # no chain at all
        waivers.request_waiver(record, office, "Hardship")
    policy = ApprovalPolicy.objects.create(key="fee-waiver", name="Fee waiver")  # a chain with no step would approve itself
    with pytest.raises(waivers.WaiverProblem):
        waivers.request_waiver(record, office, "Hardship")
    assert policy.steps.count() == 0
    record.refresh_from_db()
    assert record.status == "pending" and not FeeWaiver.objects.exists()


def test_a_fee_that_is_paid_or_already_waiting_cannot_be_asked_for_again(asked, record, office):
    with pytest.raises(waivers.WaiverProblem):
        waivers.request_waiver(record, office, "Second try")
    assert FeeWaiver.objects.count() == 1


def test_the_dean_decides_on_the_page_and_the_others_get_403(asked, record, dean, second_clerk, admin, office, client):
    url = reverse("fees:waiver_decide", args=[asked.pk])
    for person in (office, second_clerk, admin):
        client.force_login(person)
        assert client.post(url, {"decision": "approve"}).status_code == 403
    record.refresh_from_db()
    assert record.status == "waiver_requested"
    client.force_login(dean)
    assert client.get(reverse("fees:waivers")).status_code == 200
    assert client.post(url, {"decision": "approve"}).status_code == 302
    record.refresh_from_db()
    assert record.status == "waived"


def test_the_waiver_page_is_closed_to_the_super_admin_and_students(asked, admin, student, client):
    for person in (admin, student.user):
        client.force_login(person)
        assert client.get(reverse("fees:waivers")).status_code == 403


def test_the_fee_row_asks_for_a_waiver_and_never_waives_on_its_own(record, office, waiver_chain, client):
    client.force_login(office)
    client.post(reverse("fees:decide", args=[record.pk]), {"action": "waive", "note": "Hardship"})
    record.refresh_from_db()
    assert record.status == "waiver_requested" and FeeWaiver.objects.get().requested_by == office
