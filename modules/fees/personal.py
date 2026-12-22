"""The personal data held by Fees: what a student owes and paid, the payment proof, fee waiver requests and exam form tracking.

The University collects the money, so no card or bank details are held here: only the amount, the date, the transaction reference the
student typed and the receipt file. Financial records are kept for the retention period (8 years, to confirm) because audits ask for them.
"""
from core.modules import PersonalData, keep

STUDENT_AND_OFFICE = "The student. Office staff record and verify; the Dean reads the records but not the proof files."
FINANCIAL = "Fee records are financial records, kept for audit for the retention period."

DECLARATIONS = [
    PersonalData("fees.FeeRecord", ["amount_paid", "paid_on", "txn_ref", "status", "receipt"], "financial",
                 "Track what the student owes and has paid, and check the payment proof.", STUDENT_AND_OFFICE, "fees", "student__user",
                 {"amount_paid": keep(FINANCIAL), "paid_on": keep(FINANCIAL), "txn_ref": keep(FINANCIAL), "status": keep(FINANCIAL),
                  "receipt": keep("The record still points at the sealed receipt, so the audit trail stays complete.")},
                 note="To confirm by the university: whether the transaction reference may stay after a person is anonymised. The receipt file is sealed."),
    PersonalData("fees.FeeRecord", ["office_note"], "financial", "Let office staff note why a proof was not accepted.", "Office staff.", "fees",
                 "student__user", {"office_note": "scrub"}),
    PersonalData("fees.FeeWaiver", ["reason", "decision_note"], "financial", "Explain why a fee should be waived and why it was or was not.",
                 "Office staff ask; the Dean decides.", "fees", "record__student__user", {"reason": "scrub", "decision_note": "scrub"}),
    PersonalData("fees.ExamRegistration", ["form_submitted", "form_submitted_at", "admit_card_received", "note"], "academic",
                 "Track whether the student filled the exam form and received the admit card.", "The student. Office staff and the Dean.",
                 "operational_requests", "student__user",
                 {"form_submitted": keep("Explains whether the student could sit the exam."), "form_submitted_at": keep("Explains whether the student could sit the exam."),
                  "admit_card_received": keep("Explains whether the student could sit the exam."), "note": "scrub"}),
]

EXEMPT = {
    "fees.FeeHead": "Not personal: the name of a kind of fee.",
    "fees.FeeRecord.verified_by": "Who verified a payment is kept for accountability.",
    "fees.FeeWaiver.requested_by": "Who asked for a waiver is kept for accountability (two people must act).",
    "fees.FeeWaiver.decided_by": "Who decided a waiver is kept for accountability (two people must act).",
    "fees.ExamRegistration.updated_by": "Who updated the tracking is kept for accountability.",
}
