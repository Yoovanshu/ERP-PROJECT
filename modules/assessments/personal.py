"""The personal data held by Assessments: each student's internal marks. Marks are part of the academic record and are kept."""
from core.modules import STAFF_TEXT, PersonalData, keep

DECLARATIONS = [
    PersonalData("assessments.Mark", ["marks", "absent"], "academic", "Record the student's internal assessment marks.",
                 "The student, once the teacher releases a component. The group's teacher; the programme coordinator (their programme); "
                 "office staff and the Dean see released marks and summaries.",
                 "academic_record", "student__user",
                 {"marks": keep("Marks are part of the academic record, which the university keeps. They name no one once the student is anonymised."),
                  "absent": keep("Whether a student was absent is part of the same record.")}),
]

EXEMPT = {
    "assessments.AssessmentComponent": "Not personal: the name of a test or assignment.",
    "assessments.Mark.entered_by": "Who last entered a mark is kept for accountability; the audit log keeps every change.",
    "assessments.ComponentRelease.released_by": "Who released a component is kept for accountability.",
    "assessments.MarkLock.note": "The note on a lock of marks is " + STAFF_TEXT + ".",
    "assessments.MarkLock.unlock_reason": "The reason a lock of marks was lifted is " + STAFF_TEXT + ".",
    "assessments.MarkLock.locked_by": "Who locked the marks is kept for accountability.",
    "assessments.MarkLock.unlocked_by": "Who unlocked the marks is kept for accountability.",
}
