"""The personal data held by Profiles: the answers a student gives in the Profile Builder forms, the history of changes, and change requests.

The answers to restricted questions (category, disability, Aadhaar, bank) are stored encrypted in `restricted_blob`. The person's own download
shows them in clear (`ProfilesModule.export_personal_data`); anonymising empties them. Files a student uploaded in a form (a scan, a photo, a
signature) are private uploads owned by the student, so Core's declaration of `StoredFile` seals them.
"""
from core.modules import PersonalData, keep

CLOCK_END = "student__batch__expected_end_year"
ANSWERS_SEES = ("The student. Office staff and the Dean read the answers that are not restricted; a programme coordinator sees a short record without "
                "contact details. Teachers see name, roll and programme only.")
RESTRICTED_SEES = ("The student. Office staff only, with a written reason each time, and every look is in the audit log. Not the Dean, not the platform admin, "
                   "not the data protection officer.")

DECLARATIONS = [
    PersonalData("profiles.FormResponse", ["data", "office_comment"], "identity", "Hold what the student told the department about themselves (family, address, blood group).",
                 ANSWERS_SEES, "profile_answers", "student__user", {"data": "blank", "office_comment": "scrub"}, clock=CLOCK_END),
    PersonalData("profiles.FormResponse", ["restricted_blob"], "sensitive", "Hold the student's answers about category, disability, Aadhaar and bank details.",
                 RESTRICTED_SEES, "restricted_fields", "student__user", {"restricted_blob": "blank"}, clock=CLOCK_END,
                 note="Encrypted in the database. In the person's own download the answers appear in clear."),
    PersonalData("profiles.FormResponseRevision", ["data_before", "data_after", "note"], "identity", "Show what changed in a student's answers, and when.",
                 "Office staff.", "profile_answers", "response__student__user", {"data_before": "blank", "data_after": "blank", "note": "scrub"}, clock="response__" + CLOCK_END),
    PersonalData("profiles.FieldChangeRequest", ["field_key", "old_value", "new_value", "reason", "evidence"], "sensitive",
                 "Let a student ask for a verified answer to be corrected, and let the office decide.",
                 "The student; office staff decide. The old and new values of a restricted question are encrypted and shown only through the audited reveal step.",
                 "restricted_fields", "response__student__user",
                 {"field_key": keep("Which question was corrected is part of the record of changes. It holds no answer."), "old_value": "null", "new_value": "null",
                  "reason": "scrub", "evidence": "null"}, clock="response__" + CLOCK_END,
                 note="The evidence file is moved to the sealed folder."),
]

EXEMPT = {
    "profiles.FormSchema": "A form's design, not a person's answers. Its name is the form's name; who published it is kept for accountability.",
    "profiles.FormResponse.verified_by": "Who verified a profile is kept for accountability.",
    "profiles.FormResponseRevision.changed_by": "Who changed an answer is kept for accountability.",
    "profiles.FieldChangeRequest.decided_by": "Who decided a correction is kept for accountability.",
}
