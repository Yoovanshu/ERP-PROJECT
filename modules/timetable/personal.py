"""Timetable holds when classes happen and which teachers teach them. The teacher links are a record of teaching, not personal fields."""

from core.modules import STAFF_TEXT

DECLARATIONS = []

EXEMPT = {
    "timetable.ClassSession.topic": "What a teacher logged as covered in a class may mention a student: " + STAFF_TEXT + ".",
    "timetable.ClassSession.note": "A note shown to students about a class may mention a person: " + STAFF_TEXT + ".",
    "timetable.TimetableEntry.faculty": "Which teacher teaches a weekly slot is a record of teaching, like the teaching assignment in Academics. It names no one once the teacher is anonymised.",
    "timetable.ClassSession.faculty": "Which teacher took a class is a record of teaching. It names no one once the teacher is anonymised.",
    "timetable.TimetableVersion.published_by": "Who published a timetable is kept for accountability.",
    "timetable.TimetableVersion.created_by": "Who drafted a timetable is kept for accountability.",
}
