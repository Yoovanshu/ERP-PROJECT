"""The personal data held by Bookings: who asked for a hall, which student bodies a student leads, and event reports with photos.

A hall request can name outside guests (`external_guests`). They are not users of the site, so they cannot ask for anything themselves; their
names are kept with the event record and are flagged for the university's lawyer.
"""
from core.modules import PersonalData, keep

BOOKING_SEES = ("The person who asked, the faculty advisor of the student body, office staff and the Dean. "
                "The public board shows approved bookings only (title, hall, time).")
KEPT = "The booking is the record of how a hall was used; it explains the hall's timetable."

DECLARATIONS = [
    PersonalData("bookings.BookingRequest", ["title", "description", "kind", "expected_attendance", "decision_note"], "communication",
                 "Ask for a hall for an event or a meeting.", BOOKING_SEES, "operational_requests", "requester",
                 {**{name: keep(KEPT) for name in ["title", "description", "kind", "expected_attendance"]}, "decision_note": "scrub"}),
    PersonalData("bookings.BookingRequest", ["external_guests"], "identity", "Tell the office who from outside will attend.", BOOKING_SEES,
                 "operational_requests", "requester",
                 {"external_guests": keep("The guests' names belong to the guests, not to the person who asked, and the event record needs them.")},
                 note="To confirm by the university's lawyer: whether outside guests must be told, and whether their names may stay on the record."),
    PersonalData("bookings.BodyMembership", ["position", "since", "until"], "identity", "Show who leads or belongs to a student body.",
                 "Office staff, the Dean and the body's faculty advisor. Office bearers see their own body's members.", "operational_requests", "student__user",
                 {name: keep("Who held a post in a student body is part of the body's history.") for name in ["position", "since", "until"]}),
    PersonalData("bookings.EventReport", ["summary"], "communication", "Report how an event went.", "The person who wrote it, the faculty advisor, office staff.",
                 "operational_requests", "submitted_by", {"summary": keep(KEPT)}),
    PersonalData("bookings.EventReport", ["photos"], "media", "Show the event in photographs.", "The person who uploaded them; office staff and the faculty advisor open them.",
                 "operational_requests", "submitted_by", {"photos": keep("The report still points at the sealed photos, so the record stays complete.")},
                 note="The photo files are moved to the sealed folder."),
]

EXEMPT = {
    "bookings.StudentBody": "A student body is an organisation: its name and email are the body's, not a person's. The faculty advisor link is a record of its governance.",
}
