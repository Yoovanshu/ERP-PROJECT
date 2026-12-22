"""The personal data held by Grievance: complaints and the messages in them, and research ethics applications.

An anonymous grievance stores no sender at all (no account, no address), so nothing in it can be reached from a person: that is by design.
For a named grievance the contact details are removed when a person is anonymised, but the case itself (subject, description, resolution)
stays for the retention period, because the committee may need it and it also concerns other people.
"""
from django.db.models import F, Q

from core.modules import STAFF_TEXT, PersonalData, keep, placeholder

CASE_SEES = ("The person who raised it. The grievance committee; office staff and the Dean read general cases; "
             "conduct cases are read by the committee and the Dean only (not the office).")
KEPT = "The case record is kept for the retention period; it also concerns other people."
CASE_NOTE = "To confirm by the university's lawyer: whether the free text of a case must also be redacted when its author is anonymised."

DECLARATIONS = [
    PersonalData("grievance.Grievance", ["name", "contact_email", "access_code"], "contact", "Reply to the person and let them follow the case.",
                 CASE_SEES, "grievance", "submitted_by",
                 {"name": placeholder("Former user"), "contact_email": "blank", "access_code": "blank"}, clock="resolved_at"),
    PersonalData("grievance.Grievance", ["category", "subject", "description", "attachment", "status", "resolution"], "grievance",
                 "Look into the complaint and decide it.", CASE_SEES, "grievance", "submitted_by",
                 {"category": keep(KEPT), "subject": keep(KEPT), "description": keep(KEPT), "status": keep(KEPT), "resolution": keep(STAFF_TEXT),
                  "attachment": keep("The case still points at the sealed attachment, so the record stays complete.")},
                 clock="resolved_at", note=CASE_NOTE),
    PersonalData("grievance.GrievanceMessage", ["body"], "grievance", "Carry the conversation between the person and the committee: here, what the person wrote in their own case.",
                 CASE_SEES, "grievance", "grievance__submitted_by", {"body": "scrub"}, clock="grievance__resolved_at",
                 where=Q(internal=False) & (Q(author__isnull=True) | Q(author=F("grievance__submitted_by"))),
                 note="The messages are found through the case the person raised, and only the ones the person wrote (not a reply, not an internal note) are "
                      "anonymised. Replies written by the committee or the office stay (they are staff text, see the exemptions). The person's download also "
                      "shows the replies to them (`GrievanceModule.export_personal_data`), but never the internal notes. A committee member's own download and "
                      "erasure leave the cases of other people alone."),
    PersonalData("grievance.EthicsApplication", ["title", "summary", "data_collection", "documents", "status", "decision_note"], "research",
                 "Review whether a research project may go ahead.", "The applicant, the ethics committee, the Dean and the named supervisor. Not office staff.",
                 "research_ethics", "applicant",
                 {"title": keep("The research record is kept for the retention period."), "summary": keep("The research record is kept for the retention period."),
                  "data_collection": keep("The research record is kept for the retention period."), "status": keep("The research record is kept for the retention period."),
                  "decision_note": keep(STAFF_TEXT),
                  "documents": keep("The application still points at the sealed documents, so the record stays complete.")},
                 clock="decided_at"),
]

EXEMPT = {
    "grievance.Grievance.assigned_to": "Who the case was given to is kept for accountability.",
    "grievance.GrievanceMessage.author": "Who wrote a message is kept for the case record. A reply or internal note written by a committee member is staff text, not that member's personal data.",
    "grievance.GrievanceMessage.grievance": "Replies and internal notes in a person's case that staff wrote: " + STAFF_TEXT + ".",
    "grievance.EthicsApplication.supervisor": "The named supervisor is kept as part of the research record.",
    "grievance.EthicsApplication.decided_by": "Who decided the application is kept for accountability.",
}
