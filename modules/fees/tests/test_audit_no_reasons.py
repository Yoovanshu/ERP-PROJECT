"""The audit log says that a reason or note was given, never what it said: the words stay on the record, where anonymising a person scrubs them."""
import json

from core.models import AuditEvent
from core import personal_data
from modules.fees import services, waivers

SECRET = "mother in hospital with cancer"


def log_text():
    return " ".join(f"{e.summary} {json.dumps(e.changes)}" for e in AuditEvent.objects.all())


def test_asking_approving_and_rejecting_a_waiver_write_no_reason_or_note_to_the_audit_log(record, office, dean, waiver_chain):
    first = waivers.request_waiver(record, office, f"Family hardship: {SECRET}")
    assert SECRET not in log_text()
    waivers.decide(first, dean, "reject", f"Not enough proof. {SECRET}")
    second = waivers.request_waiver(record, office, f"Hardship again: {SECRET}")
    waivers.decide(second, dean, "approve")
    assert SECRET not in log_text()
    created = AuditEvent.objects.get(object_type="fees.FeeWaiver", object_id=str(first.pk), action="create")
    assert created.changes["after"]["reason_given"] is True
    rejected = AuditEvent.objects.filter(object_type="fees.FeeRecord", action="reject").latest("id")
    assert rejected.changes["after"]["note_given"] is True
    waived = AuditEvent.objects.filter(object_type="fees.FeeRecord", action="approve").latest("id")
    assert waived.changes["after"]["reason_given"] is True and waived.changes["after"]["approved_by"] == dean.full_name


def test_a_waiver_reason_is_still_on_the_waiver_and_scrubbed_when_the_student_is_anonymised(record, office, dean, waiver_chain, student, make_user):
    waiver = waivers.request_waiver(record, office, f"Family hardship: {SECRET}")
    waiver.refresh_from_db()
    assert SECRET in waiver.reason  # the record keeps it, for the Dean who decides
    personal_data.anonymise_person(student.user, "Rights request RR-1", make_user("dpo@test.example", "faculty", "data_protection_officer"))
    waiver.refresh_from_db()
    assert SECRET not in waiver.reason
    assert SECRET not in log_text()


def test_sending_a_payment_proof_back_and_marking_paid_without_a_receipt_write_no_words_to_the_audit_log(record, office, student):
    record.status = "submitted"
    record.save()
    services.reject(record, office, f"The receipt is blurred. {SECRET}")
    services.verify(record, office, f"Seen on the statement. {SECRET}")
    assert SECRET not in log_text()
    assert AuditEvent.objects.filter(object_type="fees.FeeRecord", action="reject").latest("id").changes["after"]["note_given"] is True
    assert AuditEvent.objects.filter(object_type="fees.FeeRecord", action="approve").latest("id").changes["after"]["reason_given"] is True
    record.refresh_from_db()
    assert SECRET in record.office_note  # the words stay on the record
