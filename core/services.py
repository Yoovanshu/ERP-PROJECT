"""Account and role rules. Views and other modules call these; nothing else writes roles."""
import datetime

from django.conf import settings
from django.contrib.auth import update_session_auth_hash
from django.core.exceptions import PermissionDenied
from django.db import transaction
from django.db.models import F
from django.urls import reverse
from django.utils import timezone
from django.utils.encoding import force_bytes
from django.utils.http import urlsafe_base64_encode

from . import audit, events, role_notices, roles, scopes, signin_guard
from .models import Role, RoleAssignment, User
from .outbox import queue_email
from .roles import ORDINARY_ROLES, PRIVILEGED_ROLES, REQUIRED_SCOPE, SENSITIVE_ROLES  # noqa: F401  (the three tiers are read from here too)
from .tokens import invite_tokens


def invite_link(user):
    """The welcome link for `user`: a one-time address that lets the person choose a password.

    Built from `core.tokens.invite_tokens`, a token kind of its own, so a password reset link is never accepted as a welcome link and
    the other way round. It works once, for `settings.INVITE_LINK_DAYS` days, and only while `user.invite_version` is the one it was
    made with. This function only builds the link; `send_invite` raises the version first, which is what retires the older links.
    """
    uid = urlsafe_base64_encode(force_bytes(user.pk))
    token = invite_tokens.make_token(user)
    return settings.SITE_URL + reverse("core:welcome", args=[uid, token])


def send_invite(user, by=None):
    """Email the welcome link and return it (the office sees it on screen only in demo mode).

    Inputs: the person, and `by`, who sent it (None for the system, an import or a command). Raises `User.invite_version` first, so
    every link sent before this one stops working (only the newest link works). The email goes only to the account's own address and
    is queued in the outbox (core/outbox.py) and never raises, so a mail server problem cannot undo anything. Writes an audit entry with the version before and
    after; the link and its token are never written to the audit log.
    """
    before = user.invite_version
    User.objects.filter(pk=user.pk).update(invite_version=F("invite_version") + 1)
    user.refresh_from_db(fields=["invite_version"])
    link = invite_link(user)
    queue_email(
        user.email,
        "Your FCB Digital Campus account",
        (
            f"Hello {user.get_short_name()},\n\n"
            f"An account has been created for you on the {settings.FCB['INSTITUTION']} portal.\n"
            f"Open this link to choose your password and sign in:\n\n{link}\n\n"
            f"The link works once, for {settings.INVITE_LINK_DAYS} days, and only the newest link you were sent works. "
            "If it has stopped working, ask the department office for a new one."
        ),
        user=user,
        sensitive=True,  # the welcome link works once: the sent copy in the outbox is replaced
    )
    audit.log("update", user, summary=f"Sign-in link sent to {signin_guard.mask_email(user.email)}", actor=by,
              changes=audit.diff({"invite_version": before}, {"invite_version": user.invite_version}))
    return link


def invite_used(user):
    """The person chose their first password from the welcome link: write the audit entry (no token in it). Returns nothing."""
    audit.log("update", user, summary=f"Sign-in link used: first password chosen for {signin_guard.mask_email(user.email)}", actor=user)


@transaction.atomic
def get_or_create_user(email, first_name, last_name="", phone=""):
    """Find an account by email or create one with no password yet."""
    email = email.strip().lower()
    user = User.objects.filter(email=email).first()
    if user:
        return user, False
    user = User.objects.create_user(email=email, first_name=first_name.strip(), last_name=last_name.strip(), phone=phone)
    audit.log("create", user, summary=f"Account created for {email}")
    return user, True


def scope_problem(role_key, scope_type, scope_id, strict=False):
    """The readable reason a role may not be limited to this scope, or "" when it is fine.

    A scoped role must name a real object: a programme coordinator needs a programme that exists, and any scope type that has a
    list of choices (`core.scopes.choices`) accepts only an id from that list. There is no free text. `strict=True` is for the
    Settings forms: a scope type with no list to pick from (no module provides one yet) is refused there, because the person could
    only type an id by hand. Code that grants a role to a body or a hall from its own data (the bookings module) passes the real
    id itself and is not strict.
    """
    scope_type, scope_id = scope_type or "none", str(scope_id or "")
    known = dict(RoleAssignment.SCOPE_CHOICES)
    if scope_type not in known:
        return "That kind of limit does not exist."
    needed = REQUIRED_SCOPE.get(role_key)
    if needed and scope_type != needed:
        return f"This role must be limited to one {known[needed].lower()}."
    if scope_type == "none":
        return "A role that is not limited cannot name an object." if scope_id else ""
    if not scope_id:
        return "Pick which one this role applies to."
    options = {value for value, _ in scopes.choices(scope_type)}
    if options:
        return "" if scope_id in options else "That is not one of the choices on the list."
    if strict or scope_type in scopes.available_types():
        return "There is nothing to pick from for this kind of limit yet."
    return ""


def can_grant(actor, role_key, target=None):
    """May `actor` give `role_key` to `target`? Ending a role follows exactly the same rule.

    Three tiers (core/roles.py): office staff give ordinary roles; the Dean gives ordinary and sensitive roles; only the super admin
    gives everything, including the office staff, Dean and super admin roles. Nobody gives or ends a role on their own account
    (`target` is the actor), and a role that is in no tier is refused. `target=None` means "some other person", for the invite
    form before the account is known. Returns True or False; writes nothing.
    """
    if actor is None or not actor.is_authenticated:
        return False
    tier = roles.tier_of(role_key)
    if tier is None or (target is not None and target.pk == actor.pk):
        return False
    if actor.has_role("super_admin"):
        return True
    if actor.has_role("dean"):
        return tier in ("ordinary", "sensitive")
    if actor.has_role("office_staff"):
        return tier == "ordinary"
    return False


def grantable_roles(actor, target=None):
    """The role keys `actor` may give or end for `target`, for the role drop-down in Settings."""
    return [key for key in sorted(roles.ALL_ROLES) if can_grant(actor, key, target)]


def _require_may_change(by, role_key, person, giving):
    """Refuse (PermissionDenied) when the signed-in person `by` may not give or end `role_key` for `person`.

    The Settings pages already ask `can_grant` before they call the services; this is the same rule again, so that no other caller
    (another module, a script, a future view) can skip the tiers. `by=None` is the system itself (seed data, a data migration, an
    event handler) and is not checked. Writes nothing.
    """
    if by is None:
        return
    if by.pk == person.pk:
        raise PermissionDenied("Nobody gives a role to their own account." if giving else "Nobody ends a role on their own account.")
    if not can_grant(by, role_key, person):
        raise PermissionDenied(f"You may not {'give' if giving else 'end'} the role {role_key} for this person.")


def _snapshot(assignment):
    """The values of a role assignment as plain text, for the before and after of an audit entry."""
    return {"role": assignment.role_id, "scope_type": assignment.scope_type, "scope_id": assignment.scope_id,
            "valid_from": assignment.valid_from.isoformat() if assignment.valid_from else None,
            "valid_until": assignment.valid_until.isoformat() if assignment.valid_until else None}


def assign_role(user, role_key, scope_type="none", scope_id="", valid_from=None, valid_until=None, by=None):
    """Give someone a role (optionally limited to one programme, body, hall...). Idempotent: giving it twice changes nothing.

    Inputs: the person, the role key, the scope type and id, optional dates, and `by`, who does it (None for the system: seed
    data, a data migration, an event handler). Returns the RoleAssignment. Raises PermissionDenied when `by` is a person who may
    not give this role to this person: `by` is `user` (nobody gives themselves a role), or `can_grant` says no (the three tiers:
    office staff give ordinary roles, the Dean also sensitive ones, only the super admin privileged ones). Raises ValueError when
    the scope is not a real object (`scope_problem`). When a row is new or revived it writes an audit entry with before and after
    values, tells the right people about a sensitive or privileged role, and publishes the event `role.changed` (user_id, role).
    """
    _require_may_change(by, role_key, user, giving=True)
    problem = scope_problem(role_key, scope_type, scope_id)
    if problem:
        raise ValueError(problem)
    role = Role.objects.get(key=role_key)
    assignment, created = RoleAssignment.objects.get_or_create(
        user=user, role=role, scope_type=scope_type or "none", scope_id=str(scope_id or ""),
        defaults={"valid_from": valid_from, "valid_until": valid_until},
    )
    before = None
    if not created and (assignment.valid_until and assignment.valid_until < timezone.localdate()):
        before = _snapshot(assignment)
        assignment.valid_from, assignment.valid_until = valid_from, valid_until
        assignment.save(update_fields=["valid_from", "valid_until", "updated_at"])
        created = True
    if created:
        audit.log("role_granted", assignment, summary=f"{user} given role {role.name}", actor=by,
                  changes={"before": before, "after": _snapshot(assignment)})
        role_notices.announce(assignment, by, "given", timezone.localdate())
        events.publish("role.changed", user_id=user.pk, role=role_key)
    user.clear_role_cache()
    return assignment


def end_role(assignment, by=None):
    """End a role from today. Rows are kept, so the history stays in the audit trail.

    Inputs: the RoleAssignment and `by`, who does it (None for the system). Returns the assignment. Raises PermissionDenied when
    `by` is a person who may not end this role for this person: the role is on their own account (nobody ends a role on their own
    account), or `can_grant` says no (ending follows exactly the rule for giving, by tier). Raises ValueError when it is the last
    active super admin. Writes an audit entry with before and after values, tells the right people about a sensitive or privileged
    role, publishes `role.changed`.
    """
    _require_may_change(by, assignment.role_id, assignment.user, giving=False)
    today = timezone.localdate()
    was_valid = roles.assignments(assignment.role_id, today=today).filter(pk=assignment.pk).exists()
    if was_valid and assignment.role_id == "super_admin" and not [u for u in roles.holders("super_admin") if u.pk != assignment.user_id]:
        raise ValueError("This is the last active super admin. Give the role to someone else first.")
    before = _snapshot(assignment)
    assignment.valid_until = today - datetime.timedelta(days=1)
    assignment.save(update_fields=["valid_until", "updated_at"])
    audit.log("role_ended", assignment, summary=f"Role {assignment.role.name} ended for {assignment.user}", actor=by,
              changes={"before": before, "after": _snapshot(assignment)})
    if was_valid:
        role_notices.announce(assignment, by, "ended", today)
    events.publish("role.changed", user_id=assignment.user_id, role=assignment.role_id)
    assignment.user.clear_role_cache()
    return assignment


# --- sessions and passwords ---------------------------------------------------------------------

def end_all_sessions(user, by=None, keep_request=None):
    """Sign `user` out on every device by raising their session version (see `User._get_session_auth_hash`).

    Inputs: the person; `by` is who did it (the person themselves, or None for a server command);
    `keep_request` is the request of the browser that should stay signed in (the "sign out on other devices" button), which
    gets the new session value so it carries on. Writes a `sessions_ended` audit entry. Raises nothing, publishes no event.
    """
    User.objects.filter(pk=user.pk).update(session_version=F("session_version") + 1)
    user.refresh_from_db(fields=["session_version"])
    audit.log("sessions_ended", user, summary=f"Signed out everywhere: {user.email}", actor=by)
    if keep_request is not None:
        update_session_auth_hash(keep_request, user)
    return user


def end_every_session(by=None):
    """Sign everyone out (an incident). Raises every person's session version by one and writes one `sessions_ended` entry.

    Returns how many accounts were changed. People sign in again as usual; nothing else about them changes.
    """
    changed = User.objects.update(session_version=F("session_version") + 1)
    audit.log("sessions_ended", summary=f"Signed out everywhere: all {changed} accounts", actor=by)
    return changed


def password_changed(user, send_email=True):
    """A person's password was changed (by them, through a reset link, or chosen from a welcome link): write the audit
    entry and, unless `send_email` is False, email them that it happened.

    The email never contains the password. It is queued in the outbox and never raises, so a mail server problem cannot undo the change.
    The welcome page passes send_email=False: someone choosing a first password needs no warning.
    """
    audit.log("password_changed", user, summary=f"Password changed for {user.email}", actor=user)
    if not send_email:
        return
    queue_email(
        user.email,
        "Your FCB Digital Campus password was changed",
        (
            f"Hello {user.get_short_name()},\n\n"
            "Your password was changed. If this was not you, contact the department office.\n"
            f"Office email: {settings.FCB['OFFICE_EMAIL']}\n"
        ),
        user=user,
    )
