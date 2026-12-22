"""The personal data held by Electives: a student's ranked choices, and the electives they were given. Both explain the student's enrolments."""
from core.modules import PersonalData, keep

SEES = "The student. The programme coordinator (their programme) and office staff; the Dean reads the windows and results."

DECLARATIONS = [
    PersonalData("electives.ElectivePreference", ["rankings", "submitted_at"], "academic", "Collect the student's ranked choices of electives.", SEES,
                 "operational_requests", "student__user",
                 {name: keep("The choices explain how the allocation was made. They name no one once the student is anonymised.") for name in ["rankings", "submitted_at"]}),
    PersonalData("electives.ElectiveAllocation", ["option", "method", "rank_given"], "academic", "Record which elective the student was given and how.", SEES,
                 "academic_record", "student__user",
                 {name: keep("The allocation created the student's enrolment, which is part of the academic record.") for name in ["option", "method", "rank_given"]},
                 export_where={"window__status": "published"}),
]

EXEMPT = {}
