"""Fee rules from the permission matrix: proof or reason before "paid", bulk checks only with a proof, audited schedule changes,
office staff write, the Dean reads, the super admin never opens these pages, and a student sees only their own records."""
from decimal import Decimal

import pytest
from django.core.exceptions import PermissionDenied
from django.urls import reverse
from django.utils import timezone

from core.models import AuditEvent
from modules.fees import services
from modules.fees.models import FeeRecord, FeeSchedule

OFFICE_PAGES = ["fees:office", "fees:proofs", "fees:exams", "fees:waivers", "fees:session_new", "fees:schedule_new"]


def audit_for(record, action):
    return AuditEvent.objects.filter(object_type="fees.FeeRecord", object_id=str(record.pk), action=action).first()


# --- proof or reason --------------------------------------------------------------------------------------

def test_marking_paid_with_no_receipt_and_no_reason_is_refused(record, office):
    with pytest.raises(services.FeeProblem):
        services.verify(record, office)
    with pytest.raises(services.FeeProblem):
        services.verify(record, office, "   ")
    record.refresh_from_db()
    assert record.status == "pending"


def test_a_written_reason_marks_it_paid_and_the_audit_keeps_before_and_after(record, office):
    services.verify(record, office, "Seen on the University statement of 3 September")
    record.refresh_from_db()
    assert record.status == "verified" and record.verified_by == office and record.amount_paid == Decimal("50000")
    event = audit_for(record, "approve")
    assert event.actor == office
    assert event.changes["before"]["status"] == "pending"
    assert event.changes["after"]["status"] == "verified"
    assert event.changes["after"]["proof"] == "written reason"
    assert event.changes["after"]["reason_given"] is True and "University statement" not in f"{event.summary} {event.changes}"  # the words stay on the record, not in the log


def test_an_uploaded_receipt_is_enough_and_the_audit_names_the_proof(paid_with_receipt, office):
    services.verify(paid_with_receipt, office)
    paid_with_receipt.refresh_from_db()
    assert paid_with_receipt.status == "verified"
    assert audit_for(paid_with_receipt, "approve").changes["after"]["proof"] == "receipt uploaded by the student"


def test_a_paid_or_waived_fee_cannot_be_marked_paid_again(paid_with_receipt, office):
    services.verify(paid_with_receipt, office)
    with pytest.raises(services.FeeProblem):
        services.verify(paid_with_receipt, office, "Again")
    FeeRecord.objects.filter(pk=paid_with_receipt.pk).update(status="waiver_requested")
    paid_with_receipt.refresh_from_db()
    with pytest.raises(services.FeeProblem):
        services.verify(paid_with_receipt, office, "While a waiver waits")


def test_bulk_verify_only_acts_on_records_with_a_receipt(paid_with_receipt, schedule, structure, make_user, office):
    from modules.people.models import Student

    other = Student.objects.create(user=make_user("other@test.example", "student"), student_type_id="MBA", programme=structure["programme"],
                                   batch=structure["batch"], section=structure["section"], full_name="Ira Sen", status="active")
    services.publish(schedule, notify_students=False)  # adds Ira's record
    bare = FeeRecord.objects.get(student=other, schedule=schedule)
    services.record_payment(bare, Decimal("50000"), timezone.localdate(), "DU999", user=other.user)  # no receipt uploaded
    done = services.verify_many([paid_with_receipt, bare], office)
    paid_with_receipt.refresh_from_db()
    bare.refresh_from_db()
    assert done == 1
    assert paid_with_receipt.status == "verified" and bare.status == "submitted"


def test_the_proofs_page_leaves_a_record_with_no_receipt_for_a_reason(paid_with_receipt, student, office, client):
    FeeRecord.objects.filter(pk=paid_with_receipt.pk).update(receipt=None)
    client.force_login(office)
    client.post(reverse("fees:proofs"), {"action": "verify_selected", "records": [str(paid_with_receipt.pk)]})
    paid_with_receipt.refresh_from_db()
    assert paid_with_receipt.status == "submitted"
    client.post(reverse("fees:decide", args=[paid_with_receipt.pk]), {"action": "verify", "note": "Seen at the counter"})
    paid_with_receipt.refresh_from_db()
    assert paid_with_receipt.status == "verified"


# --- who may change fees --------------------------------------------------------------------------------

def test_the_dean_and_the_super_admin_cannot_verify_reject_or_remind(paid_with_receipt, schedule, dean, admin):
    for person in (dean, admin):
        with pytest.raises(PermissionDenied):
            services.verify(paid_with_receipt, person)
        with pytest.raises(PermissionDenied):
            services.reject(paid_with_receipt, person, "No")
        with pytest.raises(PermissionDenied):
            services.verify_many([paid_with_receipt], person)
        with pytest.raises(PermissionDenied):
            services.remind(schedule, person)
    paid_with_receipt.refresh_from_db()
    assert paid_with_receipt.status == "submitted"


def test_the_dean_reads_fees_but_every_change_is_refused(paid_with_receipt, schedule, dean, client):
    client.force_login(dean)
    for name in ("fees:office", "fees:proofs", "fees:exams", "fees:waivers"):
        assert client.get(reverse(name)).status_code == 200, name
    assert client.get(reverse("fees:schedule", args=[schedule.pk])).status_code == 200
    assert client.get(reverse("fees:schedule_new")).status_code == 403
    assert client.get(reverse("fees:schedule_edit", args=[schedule.pk])).status_code == 403
    assert client.post(reverse("fees:decide", args=[paid_with_receipt.pk]), {"action": "verify"}).status_code == 403
    assert client.post(reverse("fees:proofs"), {"action": "verify_selected", "records": [str(paid_with_receipt.pk)]}).status_code == 403
    assert client.post(reverse("fees:office"), {"action": "remind", "schedule": str(schedule.pk)}).status_code == 403
    assert client.get(reverse("fees:session_new")).status_code == 403
    paid_with_receipt.refresh_from_db()
    assert paid_with_receipt.status == "submitted"


def test_the_super_admin_opens_none_of_the_office_fee_pages(record, schedule, admin, client):
    client.force_login(admin)
    for name in OFFICE_PAGES:
        assert client.get(reverse(name)).status_code == 403, name
    assert client.get(reverse("fees:schedule", args=[schedule.pk])).status_code == 403
    assert client.get(reverse("fees:student", args=[record.student_id])).status_code == 403
    assert client.post(reverse("fees:decide", args=[record.pk]), {"action": "verify", "note": "x"}).status_code == 403
    record.refresh_from_db()
    assert record.status == "pending"


def test_a_student_sees_only_their_own_fee_records(record, schedule, student, structure, make_user, client):
    from modules.people.models import Student

    other = Student.objects.create(user=make_user("other@test.example", "student"), student_type_id="MBA", programme=structure["programme"],
                                   batch=structure["batch"], section=structure["section"], full_name="Ira Sen", status="active")
    services.publish(schedule, notify_students=False)
    client.force_login(other.user)
    page = client.get(reverse("fees:mine")).content.decode()
    assert page.count("Semester III fee") == 1  # one card, hers
    assert client.get(reverse("fees:schedule", args=[schedule.pk])).status_code == 403  # the office pages are not for students
    assert client.post(reverse("fees:pay", args=[record.pk]), {"amount": "1", "paid_on": "2026-01-01", "txn_ref": "x"}).status_code == 404


# --- schedules are audited with before and after ----------------------------------------------------------

def schedule_post(schedule, **changes):
    data = {"fee_head": str(schedule.fee_head_id), "label": schedule.label, "programme": str(schedule.programme_id), "batch": str(schedule.batch_id),
            "term": str(schedule.term_id), "amount": str(schedule.amount), "due_on": schedule.due_on.isoformat(), "payment_url": "", "note": ""}
    data.update(changes)
    return data


def test_creating_a_schedule_is_audited_and_students_get_records(schedule, student, office, client):
    FeeSchedule.objects.filter(pk=schedule.pk).delete()
    client.force_login(office)
    client.post(reverse("fees:schedule_new"), schedule_post(schedule))
    created = FeeSchedule.objects.get()
    event = AuditEvent.objects.get(object_type="fees.FeeSchedule", object_id=str(created.pk), action="create")
    assert event.actor == office
    assert event.changes["before"] == {} and event.changes["after"]["amount"] == "50000.00"
    assert FeeRecord.objects.filter(schedule=created, student=student).exists()


def test_editing_a_schedule_records_what_changed_with_before_and_after(schedule, student, office, client):
    client.force_login(office)
    response = client.post(reverse("fees:schedule_edit", args=[schedule.pk]), schedule_post(schedule, amount="52500", note="Revised by the University"))
    assert response.status_code == 302
    event = AuditEvent.objects.get(object_type="fees.FeeSchedule", object_id=str(schedule.pk), action="update")
    assert event.changes["before"]["amount"] == "50000.00" and event.changes["after"]["amount"] == "52500.00"
    assert event.changes["after"]["note"] == "Revised by the University"
    assert "label" not in event.changes["after"]  # only what changed is listed


def test_the_dean_cannot_change_a_schedule(schedule, dean, client):
    client.force_login(dean)
    assert client.post(reverse("fees:schedule_edit", args=[schedule.pk]), schedule_post(schedule, amount="1")).status_code == 403
    schedule.refresh_from_db()
    assert schedule.amount == Decimal("50000")
    assert not AuditEvent.objects.filter(object_type="fees.FeeSchedule", action="update").exists()
