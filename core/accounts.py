"""What the people who run accounts may do to someone else's account: switch it off or on, and send the sign-in link again.

The rules (docs/security/permission-matrix.md), the same for both powers. The roles of the account being judged are all the ones it has not lost:
those valid today and those that start later (a Dean role that begins tomorrow already counts); only an ended role does not:
- nobody does either to their own account;
- office staff only for accounts that hold no sensitive or privileged role (students, faculty, office bearers, advisors);
- the Dean also for accounts that hold sensitive roles and for office staff, but not for another Dean or a super admin;
- the super admin for anyone, except that the last active super admin is never switched off.
Nobody can set another person's password, here or anywhere else: the sign-in link goes only to the account's own email address
and lets that person choose their own password. The link is shown on screen only when `DEMO_MODE` is on.
"""
from django.conf import settings
from django.core.exceptions import PermissionDenied

from . import audit, roles, services
from .roles import SENSITIVE_ROLES


def _holds(user, keys):
    """True if the account holds one of these roles today or has one that has not started yet. Only a role that has ended does not count,
    so an appointment that begins tomorrow cannot be switched off or offboarded by someone who may not touch that role."""
    return user.holds_or_will_hold(*keys)


def can_manage(actor, target):
    """Returns (True, "") when `actor` may switch `target` off or on and resend their link, else (False, the reason in plain words)."""
    if actor is None or not actor.is_authenticated:
        return False, "Sign in first."
    if actor.pk == target.pk:
        return False, "You cannot do this to your own account."
    if actor.has_role("super_admin"):
        return True, ""
    if actor.has_role("dean"):
        if _holds(target, ("dean", "super_admin")):
            return False, "Only a super admin can do this to the Dean or a super admin."
        return True, ""
    if actor.has_role("office_staff"):
        if _holds(target, SENSITIVE_ROLES | {"office_staff", "dean", "super_admin"}):
            return False, "Office staff can do this only for accounts without a committee, coordinator, office, Dean or admin role."
        return True, ""
    return False, "You do not have access to this."


def last_admin_problem(target):
    """The reason `target` cannot be switched off because they are the last active super admin, or "" when others remain."""
    if target.has_role("super_admin") and not [u for u in roles.holders("super_admin") if u.pk != target.pk]:
        return "This is the last active super admin. Give the role to someone else first."
    return ""


def switch_active(actor, target):
    """Switch `target`'s account off if it is on, or on if it is off. Returns the new state (True for on).

    Raises PermissionDenied with a plain reason when the rules above refuse it, and ValueError when the account is the last active
    super admin. An account that is off cannot sign in, and Django treats every open session of it as signed out. Writes an audit
    entry with the before and after state.
    """
    ok, reason = can_manage(actor, target)
    if not ok:
        raise PermissionDenied(reason)
    if target.is_active:
        reason = last_admin_problem(target)
        if reason:
            raise ValueError(reason)
    before = target.is_active
    target.is_active = not before
    target.save(update_fields=["is_active"])
    audit.log("update", target, summary=f"Account {'switched on' if target.is_active else 'switched off'}: {target.email}", actor=actor,
              changes={"before": {"is_active": before}, "after": {"is_active": target.is_active}})
    return target.is_active


def resend_link(actor, target):
    """Email `target` a new one-time sign-in link, to their own address only. Returns the link when `DEMO_MODE` is on, else None.

    Raises PermissionDenied with a plain reason when the rules above refuse it. The link is never returned outside demo mode, so
    nobody who runs accounts can use it to sign in as someone else. Writes an audit entry (the link is not recorded).
    Each send makes the older links stop working (`send_invite`).
    """
    ok, reason = can_manage(actor, target)
    if not ok:
        raise PermissionDenied(reason)
    link = services.send_invite(target, by=actor)  # writes the audit entry itself (the link is not recorded)
    return link if settings.FCB.get("DEMO_MODE") else None
