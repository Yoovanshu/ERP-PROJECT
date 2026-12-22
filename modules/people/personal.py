"""The personal data held by People: the student record, the faculty directory and the staff directory.

Students are found through `Student.user`, faculty and staff through their own `user` link. A student record with no account is not
reachable by a person's request. Marks, attendance and the rest live in the modules that own them.
"""
from core.modules import PersonalData, keep, placeholder

STUDENT_SEES = ("The student. Office staff and the Dean read the full record. A teacher of the student's group sees name, roll and programme; "
                "a programme coordinator sees a short record without contact details.")
DIRECTORY_SEES = "Everyone, if the person is listed in the public directory. Office staff and the Dean see the internal list."
CLOCK_END = "batch__expected_end_year"  # the year the student's batch ends

DECLARATIONS = [
    PersonalData("people.Student", ["full_name", "date_of_birth", "gender"], "identity", "Name the student on registers, letters and cards.", STUDENT_SEES,
                 "academic_record", "user", {"full_name": placeholder("Former student"), "date_of_birth": "null", "gender": "blank"}),
    PersonalData("people.Student", ["email", "phone"], "contact", "Reach the student about studies, fees and requests.", STUDENT_SEES,
                 "contact_details", "user", {"email": "blank", "phone": "blank"}),
    PersonalData("people.Student", ["du_enrolment_no", "exam_roll_no", "status", "joined_on"], "academic",
                 "Tie the student to the University's records of enrolment, examinations and results.", STUDENT_SEES, "academic_record", "user",
                 {name: keep("University record numbers and the status are kept so the university can still verify a result or a degree.")
                  for name in ["du_enrolment_no", "exam_roll_no", "status", "joined_on"]},
                 note="To confirm by the university's lawyer: whether the enrolment and roll numbers may stay after a person is anonymised."),
    PersonalData("people.Student", ["photo"], "media", "Show the student's face on registers and the ID card.",
                 "The student, office staff, a teacher of the student's class this term and the programme coordinator.",
                 "profile_answers", "user", {"photo": "null"}, clock=CLOCK_END),
    PersonalData("people.StudentStatusHistory", ["from_status", "to_status", "reason"], "academic", "Keep the history of the student's status (active, on leave, graduated).",
                 "Office staff and the Dean.", "academic_record", "student__user",
                 {"from_status": keep("The history of the student's status is part of the academic record."),
                  "to_status": keep("The history of the student's status is part of the academic record."), "reason": "scrub"}),
    PersonalData("people.Faculty", ["title", "full_name", "slug", "role_note", "on_leave_note"], "identity",
                 "Name the teacher in the public faculty directory and on timetables.", DIRECTORY_SEES, "staff_directory", "user",
                 {"title": "blank", "full_name": placeholder("Former faculty member"), "slug": "hash", "role_note": "blank", "on_leave_note": "blank"},
                 note="The record is also taken out of the public directory and no longer marked as the Dean (PeopleModule.anonymise_personal_data)."),
    PersonalData("people.Faculty", ["email"], "contact", "Let students and the office write to the teacher.", DIRECTORY_SEES, "staff_directory", "user",
                 {"email": "blank"}),
    PersonalData("people.Faculty", ["orcid", "bio", "areas", "publications"], "research", "Describe the teacher's research on the public profile.",
                 DIRECTORY_SEES, "staff_directory", "user", {"orcid": "blank", "bio": "blank", "areas": "blank", "publications": "blank"}),
    PersonalData("people.Faculty", ["photo"], "media", "Show the teacher's photo on the public profile.", DIRECTORY_SEES, "staff_directory", "user",
                 {"photo": "blank"}, note="A public photo is moved out of the public folder into the sealed folder. The small WebP copies the public pages show "
                                          "(media/thumbs/, made by core/thumbs.py) are derived copies of the same photo with its metadata removed: they hold the "
                                          "same personal data, so they follow the same rule and are moved into the sealed folder with the original."),
    PersonalData("people.Staff", ["title", "full_name", "designation", "employment"], "identity", "Name the staff member in the directory.", DIRECTORY_SEES,
                 "staff_directory", "user",
                 {"title": "blank", "full_name": placeholder("Former staff member"),
                  "designation": keep("The post is kept so the history of the department's posts stays correct."),
                  "employment": keep("The kind of employment is not identifying on its own.")}),
    PersonalData("people.Staff", ["email"], "contact", "Let students and the office write to the staff member.", DIRECTORY_SEES, "staff_directory", "user",
                 {"email": "blank"}),
]

EXEMPT = {
    "people.StudentStatusHistory.changed_by": "Who changed a student's status is kept for accountability.",
    "people.ImportRun": "A list of the accounts in one import, kept as the history of that import. It holds account links only, and the officer who ran it "
                        "is kept for accountability.",
}
