"""Who may read and who may act on a grievance or an ethics application (docs/security/permission-matrix.md).

Reading and acting are different:
- the grievance committee reads and answers every grievance, conduct complaints included;
- the Dean reads every grievance, and takes one up only once it is overdue and escalated to them;
- office staff read general grievances (never conduct complaints) and pass them to a committee member, nothing more;
- nobody else, the super admin included.
Ethics: the ethics committee reviews (takes an application up, sends it back); the Dean decides (clears or refuses). Nobody reviews or
decides an application of their own, or of a scholar they supervise. Only roles that hold today count (`core.roles`), for access
and for messages; `services.py` re-exports these names, so `services.can_act(...)` and `access.can_act(...)` are the same function.
"""
from core import roles

from .models import Grievance

HANDLERS = ("grievance_committee", "office_staff", "dean")  # may open the queue and read a grievance (conduct: SENSITIVE_HANDLERS)
SENSITIVE_HANDLERS = ("grievance_committee", "dean")
REVIEWERS = ("ethics_committee",)


def is_handler(user, grievance):
    """Committee, office or Dean for this kind of grievance (conduct: committee and Dean only). Reading, not acting: see `can_act`."""
    keys = SENSITIVE_HANDLERS if grievance.category in Grievance.SENSITIVE else HANDLERS
    return bool(user and user.is_authenticated and user.has_role(*keys))


def can_act(user, grievance):
    """May this person take it up, answer the person, write committee notes, resolve or close it?

    The grievance committee, yes. The Dean, only once the ticket is overdue and was escalated to them. Office staff never (they route).
    Nobody acts on a grievance they raised themselves.
    """
    if not (user and user.is_authenticated) or grievance.submitted_by_id == user.id:
        return False
    return user.has_role("grievance_committee") or (user.has_role("dean") and grievance.escalated_at is not None)


def can_route(user, grievance):
    """May this person hand the ticket to a committee member? Office staff for general grievances, and anyone who can act."""
    if can_act(user, grievance):
        return True
    return bool(user and user.is_authenticated and grievance.submitted_by_id != user.id and user.has_role("office_staff")
                and grievance.category not in Grievance.SENSITIVE)


def can_read_notes(user, grievance):
    """Committee-only notes are read by the committee and the Dean, not by the office staff who route a ticket."""
    return bool(user and user.is_authenticated and user.has_role("grievance_committee", "dean") and grievance.submitted_by_id != user.id)


def can_see(user, grievance):
    if not (user and user.is_authenticated):
        return False
    return grievance.submitted_by_id == user.id or is_handler(user, grievance)


def visible_to(user):
    """Every grievance this person handles."""
    if not user.has_role(*HANDLERS):
        return Grievance.objects.none()
    rows = Grievance.objects.all()
    if not user.has_role(*SENSITIVE_HANDLERS):
        rows = rows.exclude(category__in=Grievance.SENSITIVE)
    return rows


def committee_members():
    """People who hold the committee role today (an ended role, or an account switched off, is not here)."""
    return roles.holders("grievance_committee")


def handlers_for(category):
    """Who is told about a new ticket or a new message from the person: current committee members, plus office staff for a general
    grievance (they route it) or the Dean for a conduct complaint. Dates of each role are honoured."""
    keys = SENSITIVE_HANDLERS if category in Grievance.SENSITIVE else ("grievance_committee", "office_staff")
    seen, people = set(), []
    for key in keys:
        for person in roles.holders(key):
            if person.pk not in seen:
                seen.add(person.pk)
                people.append(person)
    return people


def reviewers():
    """Current members of the ethics committee."""
    return roles.holders("ethics_committee")


def is_reviewer(user):
    """May this person READ every ethics application? The ethics committee and the Dean. (Reviewing and deciding are narrower:
    see `can_review` and `can_decide`.)"""
    return bool(user and user.is_authenticated and user.has_role(*REVIEWERS, "dean"))


def _conflicted(user, app):
    """True when the person is the applicant, or supervises the applicant's study: they never review or decide it."""
    return app.applicant_id == user.id or bool(app.supervisor_id and app.supervisor.user_id == user.id)


def can_review(user, app):
    """May this person take the application up for review or send it back for changes? An ethics committee member who is not the
    applicant or the supervisor."""
    return bool(user and user.is_authenticated and user.has_role(*REVIEWERS) and not _conflicted(user, app))


def can_decide(user, app):
    """May this person clear or refuse it? The Dean, who is not the applicant or the supervisor."""
    return bool(user and user.is_authenticated and user.has_role("dean") and not _conflicted(user, app))


def can_see_application(user, app):
    if not (user and user.is_authenticated):
        return False
    if app.applicant_id == user.id or is_reviewer(user):
        return True
    return bool(app.supervisor_id and app.supervisor.user_id == user.id)
