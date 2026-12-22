"""Reactions to events published by other modules (see core/events.py), and who may open event report photos (core/files.py)."""
from core import files


@files.access_rule
def advisor_and_office_open_event_photos(user, stored_file):
    """A photo attached to an event report: the person who uploaded it (the owner), office staff, and the faculty advisor of the student
    body that held the event (the role's scope names the body). An advisor of another body, or one whose role has ended, cannot open
    it. Returns the booking, so the audit row says which event."""
    if not user.has_role("office_staff", "faculty_advisor"):
        return False
    from .models import EventReport

    report = EventReport.objects.filter(photos=stored_file).select_related("booking").first()
    if report is None:
        return False
    if user.has_role("office_staff"):
        return report.booking
    body_id = report.booking.body_id
    return report.booking if body_id and str(body_id) in user.scope_ids("faculty_advisor", "student_body") else False
