"""The personal data held by Attendance: each student's attendance, and their duty and medical leave requests.

Leave requests can hold health information (a medical reason, a doctor's note), so the reason and the evidence file are declared as
sensitive and are replaced or sealed when a person is anonymised. The dates and the kind of leave stay: they explain the attendance figures.
"""
from core.modules import STAFF_TEXT, PersonalData, keep

CLOCK_END = "student__batch__expected_end_year"
ATTENDANCE_SEES = ("The student. The group's teacher; the programme coordinator (summaries for their programme); "
                   "office staff and the Dean see summaries and shortage lists.")
LEAVE_SEES = "The student. The programme coordinator decides (their programme). Office staff and the Dean read requests; the evidence file only office staff and the coordinator open."
KEPT = "Attendance and leave history explain the attendance figures the university reports."

DECLARATIONS = [
    PersonalData("attendance.AttendanceRecord", ["status", "method", "note"], "attendance", "Record whether the student attended each class.",
                 ATTENDANCE_SEES, "attendance", "student__user",
                 {"status": keep(KEPT), "method": keep(KEPT), "note": "scrub"}, clock=CLOCK_END),
    PersonalData("attendance.LeaveRequest", ["kind", "from_date", "to_date", "booking_ref"], "attendance", "Excuse absences for duty or medical reasons.",
                 LEAVE_SEES, "attendance", "student__user",
                 {name: keep(KEPT) for name in ["kind", "from_date", "to_date", "booking_ref"]}, clock=CLOCK_END),
    PersonalData("attendance.LeaveRequest", ["reason", "evidence"], "sensitive", "Give the reason for the leave and the proof (a letter or a medical certificate).",
                 LEAVE_SEES, "attendance", "student__user", {"reason": "scrub", "evidence": "null"}, clock=CLOCK_END,
                 note="The evidence file is moved to the sealed folder."),
]

EXEMPT = {
    "attendance.AttendanceRecord.marked_by": "Who marked the register is kept for accountability.",
    "attendance.RegisterReopen.reopened_by": "Who reopened a register is kept for accountability.",
    "attendance.RegisterReopen.reason": "Why a register was reopened is " + STAFF_TEXT + ".",
    "attendance.AttendanceCode.created_by": "Who showed the attendance code is kept for accountability.",
}
