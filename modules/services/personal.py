"""The personal data held by Services: a student's requests for letters and cards, the documents issued to them, and library cards.

Issued documents are part of the permanent academic record. Each carries a public verification page (reached with a secret token) that shows
a snapshot of the name, programme and dates, so that an employer can check a letter is genuine. That snapshot is kept when a person is
anonymised, and flagged for the university's lawyer.
"""
from core.modules import PersonalData, keep

SEES = "The student. Office staff handle requests and issue documents; the Dean reads issued documents and decides some requests."
KEPT = "An issued document is part of the permanent academic record, and its verification page must keep working."

DECLARATIONS = [
    PersonalData("services.ServiceRequest", ["purpose", "status"], "academic", "Ask the office for a letter, certificate or card.", SEES,
                 "operational_requests", "student__user",
                 {"purpose": keep("Why a document was asked for explains the request record."), "status": keep("The request record shows what was done.")}),
    PersonalData("services.ServiceRequest", ["details", "decision_note"], "communication", "Give the office the extra details a request needs.", SEES,
                 "operational_requests", "student__user", {"details": "scrub", "decision_note": "scrub"}),
    PersonalData("services.IssuedDocument", ["title", "serial_no", "snapshot", "file", "valid_until"], "academic", "Prove what the university issued to the student.",
                 SEES + " Anyone with the secret verification link sees the snapshot (name, programme, dates).", "academic_record", "student__user",
                 {"title": keep(KEPT), "serial_no": keep(KEPT), "snapshot": keep(KEPT), "valid_until": keep(KEPT),
                  "file": keep("The document still points at the sealed copy, so the record stays complete.")},
                 note="To confirm by the university's lawyer: the verification page shows the name in the snapshot after a person is anonymised. "
                      "The issued copy is moved to the sealed folder."),
    PersonalData("services.IssuedDocument", ["revoke_reason"], "academic", "Record why a document was withdrawn (never shown publicly).",
                 "Office staff.", "academic_record", "student__user", {"revoke_reason": "scrub"}),
    PersonalData("services.LibraryCard", ["card_no", "issued_on", "valid_until", "status"], "academic", "Record the library card issued to the student.", SEES,
                 "operational_requests", "student__user",
                 {name: keep("The card record explains which card was issued and when.") for name in ["card_no", "issued_on", "valid_until", "status"]}),
]

EXEMPT = {
    "services.DocumentTemplate": "A letter template, not a person's data. The signatory's name and signature are the office holder's, printed on letters in an official capacity.",
    "services.ServiceType": "Not personal: the name of a kind of request.",
    "services.ServiceRequest.assigned_to": "Who the request was given to is kept for accountability.",
    "services.IssuedDocument.issued_by": "Who issued a document is kept for accountability.",
    "services.ServiceRequest.issuer": "Who the letter will be issued by (the last approver) is kept for accountability, like issued_by.",
    "services.CardSheet": "A print file of ID cards. It holds the name, photo and QR code of every student on the sheet and nothing of the office member who asked for it, "
                          "so it is not that person's data: the file has no owner, and it is sealed (never served again) when any student on the sheet is anonymised "
                          "(ServicesModule.anonymise_personal_data, `sheets.seal_sheets_of`). To confirm with the university's lawyer: how long a print file may be kept.",
    "services.CardSheet.requested_by": "Who asked for a print file is kept for accountability.",
}
