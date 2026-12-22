"""Changing the email someone signs in with: asked, approved by a second person, then confirmed from the new address.

    change = email_change.request_change(person, "new@example.org", requested_by=person)
    email_change.decide(dean, change, approve=True)      a link goes to the NEW address, a notice to the OLD one
    email_change.confirm(change, token)                  the new address opened the link: the email changes, every session ends

This is the only way to change a sign-in email. The Django admin shows the email read-only, the My account form and the Settings
person page do not offer it, and a staff record linked to an account keeps its email. The rule for who asks and who decides is in
`core/account_requests.py`. Nothing changes before the new address confirms, so a typing mistake can never lock someone out and an
address nobody controls can never be linked to an account. Emails are masked in audit summaries (`n***@example.org`); the full old
and new values go into the before and after of the entry, because an address is not a secret.
"""
import datetime

from django.conf import settings
from django.core.exceptions import PermissionDenied, ValidationError
from django.core.validators import validate_email
from django.db import IntegrityError, transaction
from django.urls import reverse
from django.utils import timezone

from . import account_requests as rules
from . import audit, events, services
from .models import EmailChange, User
from .signin_guard import mask_email, normalise
from .templatetags.core_tags import clock, fulldate
from .tokens import email_change_tokens

EVENT = "account.email_changed"
TAKEN = "That address cannot be used for this account. Choose a different one."


def _free(new_email, person):
    """True when no other account signs in with `new_email`."""
    return not User.objects.filter(email__iexact=new_email).exclude(pk=person.pk).exists()


def request_change(person, new_email, requested_by, reason=""):
    """Ask to change `person`'s sign-in email to `new_email`. Returns the EmailChange (status "pending", open for `ACCOUNT_REQUEST_DAYS`).

    Inputs: the account, the new address, the person asking (the same person, or someone who may manage the account) and, for someone
    else, a reason. Raises PermissionDenied when the asker may not ask for this account, and ValueError when the address is not a
    valid email, is the one already used, belongs to another account (said in general words, so the answer does not list who has an
    account), when a change for this account is already open, or when a reason is missing. Nothing changes on the account. Writes an
    audit entry and tells every Dean and super admin who may decide it (and the person, when someone else asked).
    """
    problem = rules.request_problem(requested_by, person)
    if problem:
        raise PermissionDenied(problem)
    new_email = normalise(new_email)
    try:
        validate_email(new_email)
    except ValidationError:
        raise ValueError("Type a full email address, such as name@example.org.") from None
    if new_email == normalise(person.email):
        raise ValueError("That is already the sign-in email for this account.")
    if not _free(new_email, person):
        raise ValueError(TAKEN)
    reason = (reason or "").strip()
    if requested_by.pk != person.pk and not reason:
        raise ValueError("Write why, and how you checked who this person is.")
    rules.expire_old(person)
    with transaction.atomic():
        if EmailChange.objects.filter(user=person, status__in=EmailChange.open_statuses).exists():
            raise ValueError("A change of sign-in email for this account is already open.")
        change = EmailChange.objects.create(user=person, requested_by=requested_by, reason=reason, old_email=person.email,
                                            new_email=new_email, expires_at=rules.new_expiry())
        audit.log("create", change, summary=f"Sign-in email change asked for {mask_email(person.email)}, to {mask_email(new_email)}",
                  actor=requested_by, changes=audit.diff({}, {"status": "pending", "old_email": person.email, "new_email": new_email,
                                                              "requested_by": requested_by.pk, "reason": reason}))
    who = "the person themselves" if requested_by.pk == person.pk else str(requested_by)
    rules.tell(rules.deciders(change), "Sign-in email change waiting for a decision",
               f"{who} asked to change the sign-in email for {person} to {mask_email(new_email)}. Reason: {reason or 'none given'}. "
               f"Check who this is before you approve. It stays open until {fulldate(change.expires_at)}.", link=reverse("core:account_requests"))
    if requested_by.pk != person.pk:
        rules.tell([person], "A change of your sign-in email was asked for",
                   f"{requested_by} asked on {fulldate(timezone.now())} to change your sign-in email to {mask_email(new_email)}. A Dean or the "
                   "super admin must approve it, and the new address must confirm it. If you did not expect this, tell the department office.",
                   link=reverse("core:account"))
    return change


def confirm_link(change):
    """The address the NEW email's owner opens to confirm. Only meaningful for an approved change."""
    return settings.SITE_URL + reverse("core:confirm_email", args=[change.pk, email_change_tokens.make_token(change)])


def decide(actor, change, approve, note=""):
    """Approve or turn down a change of sign-in email. Returns the request ("approved", waiting for the new address, or "rejected").

    Inputs: the person deciding, the request, `approve` and a note (needed to turn it down). Raises PermissionDenied when `actor` may not
    decide it (the person, the requester, anyone who is not a Dean or super admin) and ValueError when it is no longer pending, has
    expired, a turn-down has no reason, or the new address now belongs to another account. Approving does NOT change the email: it
    sends the confirmation link to the new address (valid `EMAIL_CHANGE_LINK_DAYS`, 3) and a notice to the old address, and tells the
    person and the requester. Writes the decision to the audit log (the link is never recorded).
    """
    rules.check_decision(actor, change, approve, note)
    person = change.user
    if not approve:
        with transaction.atomic():
            rules.claim(change, "rejected", actor, note)
            audit.log("reject", change, summary=f"Sign-in email change turned down for {mask_email(person.email)}", actor=actor,
                      changes=audit.diff({"status": "pending"}, {"status": "rejected", "decision_note": change.decision_note}))
        rules.tell([person, change.requested_by], "Sign-in email change turned down",
                   f"The request to change the sign-in email for {person} was turned down by {actor} on {fulldate(timezone.now())}. "
                   f"Reason: {change.decision_note} Nothing was changed.", link=reverse("core:account"))
        return change
    if not _free(change.new_email, person):
        raise ValueError("The new address now belongs to another account. Turn this request down.")
    days = settings.EMAIL_CHANGE_LINK_DAYS
    with transaction.atomic():
        rules.claim(change, "approved", actor, note, link_expires_at=timezone.now() + datetime.timedelta(days=days))
        audit.log("approve", change, summary=f"Sign-in email change approved for {mask_email(person.email)}", actor=actor,
                  changes=audit.diff({"status": "pending"}, {"status": "approved"}))
    rules.send_plain(
        change.new_email, "Confirm your new FCB Digital Campus sign-in email",
        f"Hello {person.get_short_name()},\n\nThe department approved a change of the sign-in email for your account to this address.\n"
        f"Open this link to confirm it. Nothing changes until you do:\n\n{confirm_link(change)}\n\n"
        f"The link works once and for {days} days. If you did not ask for this, ignore this email and contact the department office.\n"
        f"{rules.office_line()}\n", sensitive=True)
    rules.send_plain(
        change.old_email, "A change of your FCB Digital Campus sign-in email was approved",
        f"Hello {person.get_short_name()},\n\nA change of the sign-in email for your account to {mask_email(change.new_email)} was approved. "
        f"If you did not ask for this, contact the department office.\n{rules.office_line()}\n")
    when = fulldate(timezone.now())
    rules.tell([person], "A change of your sign-in email was approved",
               f"A change of the sign-in email for your account to {mask_email(change.new_email)} was approved on {when}. "
               "It happens only when the new address confirms it. If you did not ask for this, contact the department office.",
               link=reverse("core:account"), email=False)
    if change.requested_by_id != person.pk:
        rules.tell([change.requested_by], "Sign-in email change approved",
                   f"{actor} approved the change of the sign-in email for {person}. The new address must now confirm it.",
                   link=reverse("core:settings_person", args=[person.pk]), email=False)
    rules.tell([actor], "You approved a sign-in email change",
               f"You approved a change of the sign-in email for {person}. It happens when the new address confirms it.",
               link=reverse("core:settings_person", args=[person.pk]), email=False)
    return change


def link_problem(change, token):
    """"" when `token` is a good confirmation link for `change` right now, else a short reason (for the page and the tests).

    Good means: the change is approved and not past its time, the token was made for this change in this state, and it is not
    older than `EMAIL_CHANGE_LINK_DAYS`. Marks a change whose time ran out as expired. Never says anything about the account.
    """
    if change is None or change.status != "approved":
        return "This link does not work any more."
    if rules.expire(change):
        return "This link has expired."
    if not email_change_tokens.check_token(change, token):
        return "This link does not work."
    return ""


def confirm(change, token):
    """The new address opened the link: change the sign-in email now. Returns the account.

    Raises ValueError (with a plain reason) when the link is not good (`link_problem`), or when the new address now belongs to
    another account (the request is then cancelled). On success, in one transaction: the account's email becomes the new address, the
    request is "confirmed", every session of the person ends, and the audit log gets the old and new address (before and after).
    Both addresses are emailed and the person, the requester and the approver are notified. Publishes `account.email_changed`
    (user_id), for any part of the system that keeps a copy of the address.
    """
    problem = link_problem(change, token)
    if problem:
        raise ValueError(problem)
    person, old, new = change.user, change.old_email, change.new_email
    try:
        with transaction.atomic():
            if not _free(new, person):
                raise IntegrityError("taken")
            if EmailChange.objects.filter(pk=change.pk, status="approved").update(status="confirmed", confirmed_at=timezone.now()) != 1:
                raise ValueError("This link does not work any more.")
            person.email = new
            person.save(update_fields=["email"])
            audit.log("update", person, summary=f"Sign-in email changed from {mask_email(old)} to {mask_email(new)}", actor=person,
                      changes=audit.diff({"email": old}, {"email": new}))
            services.end_all_sessions(person, by=person)
            events.publish(EVENT, user_id=person.pk)
    except IntegrityError:
        EmailChange.objects.filter(pk=change.pk, status="approved").update(status="cancelled")
        audit.log("update", change, summary=f"Sign-in email change cancelled: the new address is taken ({mask_email(new)})", actor=person,
                  changes=audit.diff({"status": "approved"}, {"status": "cancelled"}))
        raise ValueError(TAKEN) from None
    change.refresh_from_db()
    _tell_done(change, old, new)
    return person


def _tell_done(change, old, new):
    """After a confirmation: an email to both addresses, and a notice to the person, the requester and the approver."""
    person, stamp = change.user, f"{fulldate(change.confirmed_at)} at {clock(change.confirmed_at)}"
    rules.send_plain(
        old, "Your FCB Digital Campus sign-in email was changed",
        f"Hello {person.get_short_name()},\n\nThe sign-in email for your account was changed to {mask_email(new)} on {stamp}. You were signed out "
        f"on every device. If this was not you, contact the department office.\n{rules.office_line()}\n")
    rules.send_plain(
        new, "Your FCB Digital Campus sign-in email is now this address",
        f"Hello {person.get_short_name()},\n\nThis address is now the sign-in email for your account (changed on {stamp}). Your password is "
        f"the same. Sign in at {settings.SITE_URL}{reverse('core:login')}.\n{rules.office_line()}\n")
    link = reverse("core:settings_person", args=[person.pk])
    rules.tell([person], "Your sign-in email was changed", f"Your sign-in email is now {mask_email(new)} (changed on {stamp}).",
               link=reverse("core:account"), email=False)
    rules.tell([u for u in (change.requested_by, change.decided_by) if u.pk != person.pk], "Sign-in email changed",
               f"The sign-in email for {person} was changed after the new address confirmed it.", link=link, email=False)
