"""The personal data held by Privacy: consent records, requests about a person's own data, and the nominee a person names (section 14).

These records are about the person's rights, so they are kept as evidence that the university did what it said. When a person is anonymised the
words they wrote (the request, the guardian's name, the nominee's details) are replaced; the dates, the kinds and the decisions stay.
The privacy notice itself holds no personal data.
"""
from core.modules import STAFF_TEXT, PersonalData, keep, placeholder

EVIDENCE = "Kept as evidence of what the person agreed to and which notice they saw."
ANSWERED = "Kept as the record that the university answered, and when."

DECLARATIONS = [
    PersonalData("privacy.ConsentRecord", ["purpose", "notice_version", "given_at", "withdrawn_at", "how"], "account",
                 "Show what the person agreed to, when, and which version of the privacy notice they saw.",
                 "The person, in My data. Office staff see a guardian's consent for a student under 18. The data protection officer sees a person's consents inside that person's request.",
                 "consent_records", "user", {name: keep(EVIDENCE) for name in ["purpose", "notice_version", "given_at", "withdrawn_at", "how"]},
                 clock="withdrawn_at"),
    PersonalData("privacy.ConsentRecord", ["guardian_name"], "identity", "Say which parent or guardian agreed for a person under 18.",
                 "Office staff, who record it, and the data protection officer inside a request.", "consent_records", "user", {"guardian_name": "blank"},
                 clock="withdrawn_at", note="The guardian is another person. Their name is removed when the student is anonymised."),
    PersonalData("privacy.RightsRequest", ["kind", "status", "received_at", "due_on", "decided_at", "decision_note"], "account",
                 "Show that the university answered a request about personal data, by when, and what it decided.",
                 "The person. The data protection officer. Nobody else.", "rights_requests", "user",
                 {"kind": keep(ANSWERED), "status": keep(ANSWERED), "received_at": keep(ANSWERED), "due_on": keep(ANSWERED), "decided_at": keep(ANSWERED),
                  "decision_note": keep(STAFF_TEXT)}, clock="decided_at"),
    PersonalData("privacy.RightsRequest", ["details"], "communication", "Say what the person asked for.", "The person. The data protection officer.",
                 "rights_requests", "user", {"details": "scrub"}, clock="decided_at"),
    PersonalData("privacy.Nominee", ["name", "email"], "contact", "Know who may use the person's rights if they die or cannot act (section 14 of the Act).",
                 "The person, and the data protection officer when someone claims to be the nominee.", "rights_requests", "user",
                 {"name": placeholder("Former nominee"), "email": "blank"}, clock="ended_at",
                 note="The nominee is another person. Their details are removed when the person who named them is anonymised."),
    PersonalData("privacy.Nominee", ["named_at", "ended_at"], "account", "Keep the history of who was named and when.", "The person.",
                 "rights_requests", "user", {"named_at": keep("The history of nominations is kept with the request record."),
                                             "ended_at": keep("The history of nominations is kept with the request record.")}, clock="ended_at"),
]

EXEMPT = {
    "privacy.PrivacyNotice": "Not personal: the text of a version of the privacy notice, the same for everyone.",
    "privacy.PrivacyNotice.published_by": "Who published a notice version is kept for accountability.",
    "privacy.ConsentRecord.recorded_by": "Which staff member recorded a guardian's consent is kept for accountability.",
    "privacy.RightsRequest.assigned_to": "Which officer took a request is kept for accountability.",
    "privacy.RightsRequest.decided_by": "Which officer decided a request is kept for accountability.",
}
