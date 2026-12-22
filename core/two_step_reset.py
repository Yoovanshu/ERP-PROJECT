"""Lost two-step device: a reset needs two people.

    reset = two_step_reset.request_reset(person, requested_by=person)          the person, stuck at the two-step page
    reset = two_step_reset.request_reset(person, requested_by=office, reason="Checked her ID card in person")
    two_step_reset.decide(dean, reset, approve=True)                           someone else approves; the effects follow

The rule that decides who may ask and who may decide is in `core/account_requests.py` (a Dean or the super admin who is neither the
person nor the requester). Approval changes the account like this, all in one step:
two-step sign-in is turned off and its secret cleared, every recovery code is retired, every session of the person ends, the sign-in
locks on the account are lifted, and the event `account.two_step_reset` (user_id) is published so another part of the system (the
passkeys) can retire what it holds. The password is NOT changed. Office staff, the Dean and the super admin are asked to set two-step up
again at their next sign-in, as always (`TwoStepMiddleware`). The person, the requester and the approver are all told.
"""
from django.conf import settings
from django.core.exceptions import PermissionDenied
from django.db import transaction
from django.urls import reverse
from django.utils import timezone

from . import account_requests as rules
from . import audit, events, recovery_codes, services, signin_guard
from .models import TwoStepReset, User
from .permissions import needs_two_step
from .signin_guard import mask_email
from .templatetags.core_tags import fulldate

EVENT = "account.two_step_reset"
SELF_REASON = "Lost the phone and the recovery codes."


def request_reset(person, requested_by, reason=""):
    """Ask for `person`'s two-step sign-in to be reset. Returns the TwoStepReset (status "pending", open for `ACCOUNT_REQUEST_DAYS`).

    Inputs: the person whose account it is, the person asking (the same person, from the two-step page, or someone who may manage
    the account) and, for someone else, a reason that says how they checked who the person is. Raises PermissionDenied when the
    asker may not ask for this account (`rules.request_problem`), and ValueError when two-step is not on, when a request for this
    account is already open, or when a reason is missing. Writes an audit entry, tells every Dean and super admin who may decide it
    (and the person, when someone else asked). Publishes nothing.
    """
    problem = rules.request_problem(requested_by, person)
    if problem:
        raise PermissionDenied(problem)
    reason = (reason or "").strip()
    if requested_by.pk != person.pk and not reason:
        raise ValueError("Write why, and how you checked who this person is.")
    if not person.two_step_enabled:
        raise ValueError("Two-step sign-in is not turned on for this account.")
    rules.expire_old(person)
    with transaction.atomic():
        if TwoStepReset.objects.filter(user=person, status="pending").exists():
            raise ValueError("A reset for this account is already waiting for a decision.")
        reset = TwoStepReset.objects.create(user=person, requested_by=requested_by, reason=reason or SELF_REASON, expires_at=rules.new_expiry())
        audit.log("create", reset, summary=f"Two-step reset asked for {mask_email(person.email)}", actor=requested_by,
                  changes=audit.diff({}, {"status": "pending", "user": person.pk, "requested_by": requested_by.pk, "reason": reset.reason}))
    queue = reverse("core:account_requests")
    who = "the person themselves" if requested_by.pk == person.pk else str(requested_by)
    rules.tell(rules.deciders(reset), "Two-step reset waiting for a decision",
               f"{who} asked to reset two-step sign-in for {person}. Reason: {reset.reason} Check who this is before you approve. "
               f"It stays open until {fulldate(reset.expires_at)}.", link=queue)
    if requested_by.pk != person.pk:
        rules.tell([person], "A two-step reset was asked for your account",
                   f"{requested_by} asked on {fulldate(timezone.now())} to reset two-step sign-in on your account. A Dean or the super admin "
                   "must approve it first. If you did not expect this, tell the department office.", link=reverse("core:account"))
    return reset


def decide(actor, reset, approve, note=""):
    """Approve or turn down a reset. Returns the request with its new status ("approved" or "rejected").

    Inputs: the person deciding, the request, `approve` (True or False) and a note (needed to turn it down; shown to the person and the
    requester). Raises PermissionDenied when `actor` may not decide it (the person, the requester, anyone who is not a Dean or super
    admin), and ValueError when it is no longer pending, has expired, or a turn-down has no reason.
    Approving: see the module text. Everything happens in one transaction; the emails go out after it. Writes the decision, the change
    to the account and the sessions ended to the audit log, with before and after values (never the secret).
    Publishes `account.two_step_reset` (user_id) on approval.
    """
    rules.check_decision(actor, reset, approve, note)
    person = User.objects.get(pk=reset.user_id)  # read again, so what is saved below starts from the account as it is now
    if not approve:
        with transaction.atomic():
            rules.claim(reset, "rejected", actor, note)
            audit.log("reject", reset, summary=f"Two-step reset turned down for {mask_email(person.email)}", actor=actor,
                      changes=audit.diff({"status": "pending"}, {"status": "rejected", "decision_note": reset.decision_note}))
        rules.tell([person, reset.requested_by], "Two-step reset turned down",
                   f"The request to reset two-step sign-in for {person} was turned down by {actor} on {fulldate(timezone.now())}. "
                   f"Reason: {reset.decision_note} Nothing was changed.", link=reverse("core:account"))
        return reset
    with transaction.atomic():
        rules.claim(reset, "approved", actor, note)
        was_on = person.two_step_enabled
        person.two_step_enabled, person.two_step_secret, person.two_step_last_counter = False, "", None
        person.save(update_fields=["two_step_enabled", "two_step_secret", "two_step_last_counter"])
        retired = recovery_codes.retire_all(person, by=actor)
        audit.log("approve", reset, summary=f"Two-step reset approved for {mask_email(person.email)}", actor=actor,
                  changes=audit.diff({"status": "pending"}, {"status": "approved"}))
        audit.log("update", person, summary=f"Two-step sign-in reset for {mask_email(person.email)}", actor=actor,
                  changes=audit.diff({"two_step_enabled": was_on, "recovery_codes_left": retired}, {"two_step_enabled": False, "recovery_codes_left": 0}))
        services.end_all_sessions(person, by=actor)
        signin_guard.clear_account(person.email)
        events.publish(EVENT, user_id=person.pk)
    reset.user = person
    _tell_done(reset, actor)
    return reset


def _tell_done(reset, actor):
    """After an approval: the person (by email at their registered address too), the requester and the approver are told."""
    person, when = reset.user, fulldate(timezone.now())
    again = " You will be asked to set up two-step sign-in again." if _must_set_up_again(person) else ""
    rules.tell([person], "Your two-step sign-in was reset",
               f"Two-step sign-in on your account was reset on {when}. {reset.requested_by} asked for it and {actor} approved it. "
               f"You were signed out on every device and your recovery codes no longer work. Your password was not changed. "
               f"Sign in with your password.{again} If this was not you, contact the department office. {rules.office_line()}",
               link=reverse("core:login"))
    if reset.requested_by_id != person.pk:
        rules.tell([reset.requested_by], "Two-step reset approved", f"{actor} approved the reset of two-step sign-in for {person} on {when}.",
                   link=reverse("core:settings_person", args=[person.pk]), email=False)
    rules.tell([actor], "You approved a two-step reset", f"You approved the reset of two-step sign-in for {person} on {when}.",
               link=reverse("core:settings_person", args=[person.pk]), email=False)


def _must_set_up_again(person):
    """True when this person must set two-step up again at their next sign-in (office staff, the Dean, the super admin, when the setting is on)."""
    return bool(settings.FCB.get("REQUIRE_TWO_STEP_FOR_STAFF") and needs_two_step(person))
