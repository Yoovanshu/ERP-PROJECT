"""Leavers: switch an account off, end every role, keep every record, and bring an account back on purpose.

The flow of `offboard`, top to bottom:
1. Check the rules: only someone who may switch this account off (`core.accounts.can_manage`), never your own account, never the last
   active super admin. A system caller (`by=None`: a scheduled job) is not checked for the first two, but the last super admin is
   always kept.
2. A leaving date in the future only writes a scheduled `Offboarding` row. The job `run_due_offboardings` does the rest on that day.
3. Otherwise, in one transaction: end every current role (`end_role`), switch the account off, sign the person out on every device,
   call off any sign-in link still waiting, and mark the row done.
4. Write one audit entry with before and after. Marks, attendance, letters, grievances and every other record stay exactly as they were.

`reactivate` switches the account on again. It never brings the old roles back: roles are given again on purpose. Nothing is deleted.
"""
import logging

from django.core.exceptions import PermissionDenied
from django.db import transaction
from django.db.models import Q
from django.utils import timezone

from . import accounts, audit, role_notices, roles
from .models import Invitation, Offboarding, RoleAssignment
from .services import can_grant, end_all_sessions, end_role
from .templatetags.core_tags import fulldate

logger = logging.getLogger("fcb.lifecycle")


def _clean_reason(reason):
    reason = " ".join((reason or "").split())
    if not reason:
        raise ValueError("Write a reason. It is kept with the record.")
    if len(reason) > 255:
        raise ValueError("The reason is too long. Keep it under 255 characters.")
    return reason


def pending(user):
    """The scheduled (not yet done, not called off) leaving of this person, or None."""
    return Offboarding.objects.filter(user=user, done_at__isnull=True, cancelled_at__isnull=True).first()


def current_roles(user, today=None):
    """The role assignments of a person that have not ended (running now, or still to start), as a list."""
    today = today or timezone.localdate()
    rows = RoleAssignment.objects.filter(user=user).filter(Q(valid_until__isnull=True) | Q(valid_until__gte=today))
    return list(rows.select_related("role"))


def _check_allowed(by, user):
    """Refuse (PermissionDenied or ValueError, with a plain reason) when `by` may not offboard `user`. Writes nothing."""
    if by is not None:
        allowed, reason = accounts.can_manage(by, user)
        if not allowed:
            raise PermissionDenied(reason)
    problem = accounts.last_admin_problem(user)
    if problem:
        raise ValueError(problem)


@transaction.atomic
def offboard(user, by, reason, leaving_on=None, source="manual"):
    """Offboard a person now, or schedule it for `leaving_on`. Returns the `Offboarding` row.

    Inputs: the person, `by` (who does it; None is the system, for a scheduled job), a reason in plain words (required), the leaving
    date (today when not given; a past date is recorded as given and done now) and `source` ("manual" or "graduation").
    Raises PermissionDenied with a plain reason when `by` may not switch this account off (their own account, or one the rules keep
    from them: `core.accounts.can_manage`), and ValueError when the reason is missing, a leaving is already scheduled for this person,
    or this is the last active super admin. A future date writes the row and one audit entry; nothing else changes until that day.
    A date of today or earlier does everything in `complete`. Publishes no event.
    """
    reason = _clean_reason(reason)
    today = timezone.localdate()
    leaving_on = leaving_on or today
    _check_allowed(by, user)
    waiting = pending(user)
    if waiting is not None:
        raise ValueError(f"A leaving is already scheduled for {fulldate(waiting.leaving_on)}. Call it off first to change it.")
    row = Offboarding.objects.create(user=user, by=by, reason=reason, leaving_on=leaving_on, source=source)
    if leaving_on > today:
        audit.log("create", row, summary=f"Leaving scheduled for {user.email} on {fulldate(leaving_on)}", actor=by,
                  changes=audit.diff({}, {"account": user.email, "leaving_on": leaving_on, "reason_given": True, "source": source}))  # the reason stays on the Offboarding row, which anonymising scrubs
        return row
    return complete(row, by)


def _end_roles(user, by, today):
    """End every role that has not ended. Returns the role keys. A role `by` could not end in Settings (the Dean ending the office staff
    role, for one) is ended by the system instead, because the switch-off itself was allowed; the people who would have been told are told."""
    ended = []
    for assignment in current_roles(user, today):
        actor = by if by is not None and can_grant(by, assignment.role_id, user) else None
        end_role(assignment, by=actor)
        if actor is None and by is not None:
            role_notices.announce(assignment, by, "ended", today)
        ended.append(assignment.role_id)
    user.clear_role_cache()
    return sorted(set(ended))


@transaction.atomic
def complete(row, by=None):
    """Do a leaving now: end every role, switch the account off, sign the person out everywhere, mark the row done. Returns the row.

    Raises ValueError when the person is the last active super admin (nothing is changed). Cancels any sign-in link still waiting for
    the person. Writes one audit entry with before (active, roles) and after (switched off, no roles), plus the entries `end_role` and
    `end_all_sessions` write. Rows of marks, attendance, letters and grievances are not touched. Used by `offboard` and by the jobs.
    """
    user = row.user
    problem = accounts.last_admin_problem(user)
    if problem:
        raise ValueError(problem)
    today = timezone.localdate()
    before = {"is_active": user.is_active, "roles": sorted({a.role_id for a in current_roles(user, today)})}
    ended = _end_roles(user, by, today)
    user.is_active = False
    user.save(update_fields=["is_active"])
    end_all_sessions(user, by=by)
    from . import passkeys

    for key in passkeys.active_for(user):  # a passkey counts as both steps: it must not come back if the account is switched on again
        passkeys.retire(key, by=by, reason="left the department", send_email=False)
    Invitation.objects.filter(user=user, status="queued").update(status="skipped", last_error="The person has left.", updated_at=timezone.now())
    from .account_requests import cancel_for_leaver

    cancel_for_leaver(user, by=by)  # an open two-step reset or email change must not be approved after the person has left
    row.done_at, row.roles_ended = timezone.now(), ended
    row.save(update_fields=["done_at", "roles_ended", "updated_at"])
    audit.log("update", user, summary=f"Offboarded {user.email} (leaving {fulldate(row.leaving_on)})", actor=by,
              changes=audit.diff(before, {"is_active": False, "roles": [], "leaving_on": row.leaving_on, "reason_given": True}))
    return row


def reactivate(user, by, reason):
    """Switch an offboarded (or switched off) account on again. Returns the user. The old roles are NOT brought back.

    Inputs: the person, `by` (None for the system) and a reason in plain words (required). Raises PermissionDenied when `by` may not
    switch this account on (`core.accounts.can_manage`: not their own account, and the same limits as switching off), and ValueError
    when the reason is missing or the account is already on. The latest done leaving is marked switched on again. Roles are given again
    on purpose, one by one, by someone who may give them; the person asks for a new sign-in link if they need one. Writes one audit entry.
    """
    reason = _clean_reason(reason)
    if by is not None:
        allowed, why = accounts.can_manage(by, user)
        if not allowed:
            raise PermissionDenied(why)
    if user.is_active:
        raise ValueError("This account is already switched on.")
    with transaction.atomic():
        user.is_active = True
        user.save(update_fields=["is_active"])
        row = Offboarding.objects.filter(user=user, done_at__isnull=False, reactivated_at__isnull=True).order_by("-done_at").first()
        if row is not None:
            row.reactivated_at, row.note = timezone.now(), f"Switched on again: {reason}"[:255]
            row.save(update_fields=["reactivated_at", "note", "updated_at"])
        audit.log("update", user, summary=f"Account switched on again: {user.email}", actor=by,
                  changes=audit.diff({"is_active": False}, {"is_active": True, "reason_given": True, "roles": "none brought back"}))
    return user


def cancel_scheduled(row, by, note=""):
    """Call off a scheduled leaving. Returns the row. Raises PermissionDenied when `by` may not manage the account, ValueError when it is
    no longer scheduled. The row is kept, marked cancelled, with the note. Writes one audit entry."""
    if by is not None:
        allowed, why = accounts.can_manage(by, row.user)
        if not allowed:
            raise PermissionDenied(why)
    if row.done_at or row.cancelled_at:
        raise ValueError("This leaving is not scheduled any more.")
    row.cancelled_at, row.note = timezone.now(), (note or "Called off.")[:255]
    row.save(update_fields=["cancelled_at", "note", "updated_at"])
    audit.log("update", row.user, summary=f"Scheduled leaving called off for {row.user.email} ({fulldate(row.leaving_on)})", actor=by,
              changes=audit.diff({"leaving_on": row.leaving_on, "state": "scheduled"}, {"leaving_on": "", "state": "called off"}))
    return row


def run_due_offboardings(today=None):
    """Scheduled job: do each leaving the office scheduled whose day has come. Returns a short text for the job log.

    A leaving that cannot be done (the person became the last active super admin, say) is marked cancelled with the reason in its note,
    so it shows in the Leavers list and is not tried again every five minutes. Leavings that come from a finished course
    (`source="graduation"`) are done by `modules.people.graduates`, which checks the batch first. One person's failure never stops the rest.
    """
    today = today or timezone.localdate()
    done = failed = 0
    due = Offboarding.objects.filter(done_at__isnull=True, cancelled_at__isnull=True, leaving_on__lte=today, source="manual")
    for row in due.select_related("user", "by").order_by("leaving_on"):
        who = row.by if row.by is not None and row.by.is_active and accounts.can_manage(row.by, row.user)[0] else None
        try:
            complete(row, who)
            done += 1
        except ValueError as problem:
            row.cancelled_at, row.note = timezone.now(), f"Could not be done on the day: {problem}"[:255]
            row.save(update_fields=["cancelled_at", "note", "updated_at"])
            audit.log("update", row.user, summary=f"Scheduled leaving could not be done for {row.user.email}: {problem}",
                      changes=audit.diff({"state": "scheduled"}, {"state": "could not be done"}))
            failed += 1
        except Exception:  # noqa: BLE001 - one person's failure must not stop the others
            logger.exception("Scheduled leaving failed for account #%s", row.user_id)  # the account number, never the address
            failed += 1
    return f"{done} done, {failed} could not be done" if done or failed else "nothing due"
