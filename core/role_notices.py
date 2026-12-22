"""The messages sent when a sensitive or privileged role is given or ended (called by `core.services.assign_role` and `end_role`).

Who is told, by tier (docs/security/permission-matrix.md):
- sensitive role (programme coordinator, PhD coordinator, grievance or ethics committee, website editor): the person, and the other
  side of the pair: every current super admin when the Dean did it, every current Dean when the super admin did it;
- privileged role (office staff, Dean, super admin): the person, every current Dean and every current super admin.
The person who made the change is never told about their own act. Each message also goes by email. "Current" means the role is
valid today and the account is active (`core.roles.holders`), so an ended role is told nothing.
"""
from django.urls import reverse

from . import roles, scopes
from .notify import notify
from .templatetags.core_tags import fulldate


def scope_text(assignment):
    """" (MBA (BA))" for a role limited to one programme, body or hall, and "" for a role that is not limited."""
    label = scopes.label(assignment.scope_type, assignment.scope_id) if assignment.scope_type != "none" else ""
    return f" ({label})" if label else ""


def recipients(tier, by, person):
    """The people to tell besides the person themselves: a list of users, without `by` and without `person`."""
    if tier == "privileged":
        found = roles.holders("dean") + roles.holders("super_admin")
    else:
        found = []
        if by.has_role("dean") or not by.has_role("super_admin"):
            found += roles.holders("super_admin")
        if by.has_role("super_admin") or not by.has_role("dean"):
            found += roles.holders("dean")
    return [u for u in {u.pk: u for u in found}.values() if u.pk not in (by.pk, person.pk)]


def announce(assignment, by, verb, today):
    """Tell the right people that a role was given (`verb` "given") or ended ("ended"). Returns nothing.

    Nothing is sent for an ordinary role, or when `by` is None (a seed or a server command: the audit log has it).
    """
    tier = roles.tier_of(assignment.role_id)
    if by is None or tier not in ("sensitive", "privileged"):
        return
    person = assignment.user
    role = f"{assignment.role.name}{scope_text(assignment)}"
    when = fulldate(today)
    if verb == "given":
        title = f"Role given: {assignment.role.name}"
        mine = f"You were given the role {role} by {by} on {when}."
        theirs = f"{person} was given the role {role} by {by} on {when}."
    else:
        title = f"Role ended: {assignment.role.name}"
        mine = f"Your role {role} was ended by {by} on {when}."
        theirs = f"The role {role} was ended for {person} by {by} on {when}."
    notify([person], title, mine, link=reverse("core:account"), kind="roles", email=True)
    notify(recipients(tier, by, person), title, theirs, link=reverse("core:settings_person", args=[person.pk]), kind="roles", email=True)
