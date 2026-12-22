"""File access rules (see core/files.py).

Grievance attachments and ethics documents are restricted private files. Each is opened by the people the matrix names for that kind
of file, and by nobody else: the platform admin never, and the general office only where noted. Every open by someone other than the
owner is written to the audit log as `view_restricted`.

- Conduct grievance (see `Grievance.SENSITIVE`): the grievance committee and the Dean.
- Any other grievance: the grievance committee, office staff and the Dean.
- An anonymous grievance's attachment has no owner at all (see `services.submit`), so the file never points back to the person.
- Ethics documents: the applicant (the owner), the ethics committee, the Dean and the supervisor named on the application.
"""
from core import files

CONDUCT_FILE_ROLES = ("grievance_committee", "dean")
GENERAL_FILE_ROLES = ("grievance_committee", "office_staff", "dean")
ETHICS_FILE_ROLES = ("ethics_committee", "dean")


@files.access_rule
def committees_open_grievance_files(user, stored_file):
    """Whoever handles a grievance can open its attachment (conduct: committee and Dean only). Returns the grievance, so the audit row
    names its ticket number."""
    from .models import Grievance

    item = Grievance.objects.filter(attachment=stored_file).first()
    if item is None:
        return False
    roles = CONDUCT_FILE_ROLES if item.category in Grievance.SENSITIVE else GENERAL_FILE_ROLES
    return item if user.has_role(*roles) else False


@files.access_rule
def reviewers_and_supervisors_open_ethics_documents(user, stored_file):
    """Ethics documents: the applicant, the ethics committee, the Dean, and the applicant's named supervisor while they hold the faculty
    role. Not office staff, not the platform admin. Returns the application, so the audit row names its reference."""
    from .models import EthicsApplication

    app = EthicsApplication.objects.filter(documents=stored_file).select_related("supervisor").first()
    if app is None:
        return False
    if app.applicant_id == user.id or user.has_role(*ETHICS_FILE_ROLES):
        return app
    return app if app.supervisor_id and app.supervisor.user_id == user.id and user.has_role("faculty") else False
