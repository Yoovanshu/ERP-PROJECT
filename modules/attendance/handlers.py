"""Reactions to events published by other modules (see core/events.py), and who may open leave evidence (core/files.py)."""
from core import files


@files.access_rule
def approvers_open_leave_evidence(user, stored_file):
    """The letter or certificate attached to a leave request: the student who sent it (the owner), office staff, and the programme
    coordinator whose programme scope covers the student's programme (the person who decides the request). A coordinator of another
    programme, and a coordinator whose role has ended, cannot open it. Returns the leave request, so the audit row says which one."""
    if not user.has_role("office_staff", "programme_coordinator"):
        return False
    from .models import LeaveRequest

    leave = LeaveRequest.objects.filter(evidence=stored_file).select_related("student").first()
    if leave is None:
        return False
    if user.has_role("office_staff"):
        return leave
    return leave if str(leave.student.programme_id) in user.scope_ids("programme_coordinator", "programme") else False
