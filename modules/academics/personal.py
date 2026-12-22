"""The personal data held by Academics: which students are enrolled in which courses and groups, and which teachers teach which group.

These tables hold no names or contact details of their own: only the link between a person and a course or group. The link is part of the
academic record, which the university keeps; it identifies no one once the person's name and email are anonymised in People and Core.
"""
from core.modules import PersonalData, keep

ENROLMENT_SEES = ("The student. Teachers of the course see their class lists; office staff and the Dean see enrolments; "
                  "a programme coordinator sees their own programme.")
KEPT = "The link is part of the academic record. It names no one once the person's name and email are anonymised."

DECLARATIONS = [
    PersonalData("academics.Enrollment", ["offering"], "academic", "Record which course offering the student is enrolled in.", ENROLMENT_SEES,
                 "academic_record", "student__user", {"offering": keep(KEPT)}),
    PersonalData("academics.GroupMembership", ["group"], "academic", "Record which teaching group the student belongs to, for timetables, registers and marks.",
                 ENROLMENT_SEES, "academic_record", "student__user", {"group": keep(KEPT)}),
    PersonalData("academics.TeachingAssignment", ["group", "role", "ended_on"], "academic", "Record which teacher teaches which group, and for how long.",
                 "The teacher, office staff and the Dean. Students see who teaches their class.", "academic_record", "faculty__user",
                 {name: keep("Who taught a group is part of the department's teaching record.") for name in ["group", "role", "ended_on"]}),
]

EXEMPT = {
    "academics.Programme": "Not personal: the name of a programme and the programme office's own contact email.",
    "academics.StudentType": "Not personal: the name of a kind of programme.",
    "academics.Specialisation": "Not personal: the name of a specialisation.",
}
