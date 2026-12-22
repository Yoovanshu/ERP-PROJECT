"""The personal data held by PhD: a scholar's research, supervisors, milestones with their documents, and the award.

The doctoral journey is part of the academic record and is kept. The free-text notes on a milestone are removed. Some milestones are public by
design (a viva or a pre-submission seminar is announced on the public PhD page); the scholar's name there follows the student record.
"""
from core.modules import STAFF_TEXT, PersonalData, keep

SCHOLAR_SEES = ("The scholar. The scholar's supervisors and the PhD coordinator read everything; office staff and the Dean read the status and the schedule. "
                "Public milestones (vivas, pre-submission seminars) are on the public PhD page.")
KEPT = "The doctoral journey is part of the academic record, which the university keeps."

DECLARATIONS = [
    PersonalData("phd.PhDScholar", ["registration_date", "research_area", "tentative_title", "fellowship", "coursework_phase", "stage"], "research",
                 "Follow a doctoral scholar from registration to award.", SCHOLAR_SEES, "academic_record", "student__user",
                 {name: keep(KEPT) for name in ["registration_date", "research_area", "tentative_title", "fellowship", "coursework_phase", "stage"]}),
    PersonalData("phd.Supervision", ["external_name", "external_institution", "role"], "identity", "Record who supervises the scholar.", SCHOLAR_SEES,
                 "academic_record", "scholar__student__user",
                 {"external_name": keep("An outside supervisor's name belongs to that supervisor, not the scholar, and is part of the doctoral record."),
                  "external_institution": keep(KEPT), "role": keep(KEPT)},
                 note="To confirm by the university's lawyer: whether outside supervisors must be told that their name is held."),
    PersonalData("phd.Milestone", ["title", "kind", "due_on", "scheduled_at", "status", "supervisor_signed_off", "document"], "research",
                 "Track the scholar's milestones, reports and sign-offs.", SCHOLAR_SEES, "academic_record", "scholar__student__user",
                 {"title": keep(KEPT), "kind": keep(KEPT), "due_on": keep(KEPT), "scheduled_at": keep(KEPT), "status": keep(KEPT),
                  "supervisor_signed_off": keep(KEPT), "document": keep("The milestone still points at the sealed document, so the record stays complete.")},
                 note="The document (for example a progress report) is moved to the sealed folder."),
    PersonalData("phd.Milestone", ["notes"], "research", "Let supervisors and the coordinator note how a milestone went.", "The scholar's supervisors and the PhD coordinator.",
                 "academic_record", "scholar__student__user", {"notes": "scrub"}),
    PersonalData("phd.PhDAward", ["outcome", "decision_note"], "research", "Record what the examiners recommended and the Dean's decision.",
                 "The PhD coordinator records it; the Dean decides; office staff and the scholar's supervisors read the status.", "academic_record", "scholar__student__user",
                 {"outcome": keep(STAFF_TEXT), "decision_note": keep(STAFF_TEXT)}),
]

EXEMPT = {
    "phd.Supervision.faculty": "The supervisor link is part of the doctoral record; the teacher's own data is held in People.",
    "phd.Milestone.venue_name": "Not personal: the name of a room.",
    "phd.PhDAward.recorded_by": "Who recorded the viva is kept for accountability (two people must act).",
    "phd.PhDAward.decided_by": "Who approved the award is kept for accountability (two people must act).",
}
