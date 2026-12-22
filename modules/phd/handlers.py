"""File access rules (see core/files.py): who may open a scholar's progress report.

The scholar (the owner), the scholar's supervisors and the PhD coordinator. Not the office, not the Dean, not the platform admin: the
report is academic work in progress, and the matrix gives the office its status and schedule only. A supervisor or coordinator whose
role has ended cannot open it. Reactions to other modules' events would also go here.
"""
from core import files


@files.access_rule
def supervisors_read_reports(user, stored_file):
    """Progress report PDF: the scholar, a supervisor of that scholar (with a valid faculty role) or a valid `phd_coordinator`.
    Returns the milestone, so the audit row names it."""
    from . import services
    from .models import Milestone

    milestone = Milestone.objects.filter(document=stored_file).select_related("scholar__student").first()
    if milestone is None:
        return False
    scholar = milestone.scholar
    if scholar.student.user_id == user.id or user.has_role("phd_coordinator"):
        return milestone
    return milestone if user.has_role("faculty") and services.is_supervisor(user, scholar) else False
