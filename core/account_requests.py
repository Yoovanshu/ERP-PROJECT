"""The two-person rule for requests about a sign-in: a reset of two-step sign-in (`core/two_step_reset.py`) and a change of sign-in
email (`core/email_change.py`). Both are decided here by the same rule, and nothing here can be edited in Settings.

Who asks (`request_problem`)
- The person themselves, for their own account.
- Someone else only when `core.accounts.can_manage` allows it (office staff for ordinary accounts, the Dean also for sensitive roles
  and office staff, the super admin for anyone but themselves), and only with a written reason. This is the same rule as switching an
  account off, so the person asking has checked who the person is.

Who decides (`decide_problem`): one other person who holds the Dean role or the super admin role today. Never the person the request
is about, and never the person who asked. Office staff never decide. A request nobody decides within `ACCOUNT_REQUEST_DAYS` (7) expires
and does nothing.

Why this is not the approvals engine (`core/approvals.py`). A step there holds one role and its chain is data the Dean edits in
Settings; this rule needs "a Dean or the super admin" and must not be editable, because a chain with a step added for office staff
would turn a recovery control into a convenience. The super admin never sits in an approval chain either (`ApprovalStepForm`).
So this is a small fixed rule with its own tables (`TwoStepReset`, `EmailChange`), its own audit entries and its own queue.
"""
import datetime

from django.conf import settings
from django.core.exceptions import PermissionDenied
from django.db.models import Q
from django.utils import timezone

from . import accounts, audit, roles
from .models import EmailChange, TwoStepReset
from .notify import notify
from .outbox import queue_email
from .signin_guard import mask_email

KINDS = {"two-step": TwoStepReset, "email": EmailChange}
LABELS = {"two-step": "Two-step reset", "email": "Sign-in email change"}


def request_problem(actor, person):
    """"" when `actor` may ask for a request about `person`'s account, else the reason in plain words. Writes nothing."""
    if actor is None or not actor.is_authenticated or not actor.is_active:
        return "Sign in first."
    if actor.pk == person.pk:
        return ""
    allowed, reason = accounts.can_manage(actor, person)
    return "" if allowed else reason


def decide_problem(actor, req):
    """"" when `actor` may approve or turn down `req`, else the reason in plain words. Writes nothing.

    The rule: someone who holds the Dean or super admin role today, who is neither the person the request is about nor the person
    who made it. An account that is switched off decides nothing.
    """
    if actor is None or not actor.is_authenticated or not actor.is_active:
        return "Sign in first."
    if actor.pk == req.user_id:
        return "Nobody decides a request about their own account."
    if actor.pk == req.requested_by_id:
        return "You made this request, so someone else must decide it."
    if not actor.has_role("dean", "super_admin"):
        return "Only the Dean or a super admin decides this."
    return ""


def can_decide(actor, req):
    """True when `decide_problem` finds nothing in the way."""
    return not decide_problem(actor, req)


def deciders(req=None):
    """Every active Dean and super admin, as a list; with `req`, only those who may decide that request."""
    found = {u.pk: u for u in roles.holders("dean") + roles.holders("super_admin")}.values()
    return [u for u in found if req is None or can_decide(u, req)]


# --- time ----------------------------------------------------------------------------------

def new_expiry():
    """When a request made now stops waiting: `ACCOUNT_REQUEST_DAYS` from now."""
    return timezone.now() + datetime.timedelta(days=settings.ACCOUNT_REQUEST_DAYS)


def _deadline(req):
    """The moment after which `req` does nothing any more, or None for a request that is over."""
    if req.status == "pending":
        return req.expires_at
    if req.status == "approved" and req.kind == "email":
        return req.link_expires_at
    return None


def is_lapsed(req):
    """True when `req` is still marked open but its time has run out."""
    deadline = _deadline(req)
    return bool(deadline and deadline <= timezone.now())


def expire(req):
    """Mark a request whose time has run out as expired and tell the person who asked. True when it changed, False when it did not need to.

    Safe to call twice and from two places at once: one conditional UPDATE decides who marks it. A request that is expired does
    nothing: it can no longer be approved, and an approved email change can no longer be confirmed.
    """
    if not is_lapsed(req):
        return False
    before = req.status
    if type(req).objects.filter(pk=req.pk, status=before).update(status="expired") != 1:
        req.refresh_from_db()
        return False
    req.status = "expired"
    audit.log("update", req, summary=f"{LABELS[req.kind]} for {mask_email(req.user.email)} expired", anonymous=True,
              changes=audit.diff({"status": before}, {"status": "expired"}))
    notify([req.requested_by], f"{LABELS[req.kind]} expired",
           f"The request for {req.user} was not decided in time, so it did nothing. Ask again if it is still needed.", kind="account")
    return True


def expire_old(person=None):
    """Mark every request past its time as expired (only those of `person` when given). Returns how many changed."""
    now = timezone.now()
    changed = 0
    for model in KINDS.values():
        lapsed = Q(status="pending", expires_at__lte=now)
        if model is EmailChange:
            lapsed |= Q(status="approved", link_expires_at__lte=now)
        rows = model.objects.filter(lapsed).select_related("user", "requested_by")
        for req in rows.filter(user=person) if person is not None else rows:
            changed += expire(req)
    return changed


def expire_job():
    """Scheduled job (`run_jobs`): expire requests nobody decided in time. Returns a short text for `run_jobs` to print."""
    return f"{expire_old()} account request(s) expired"


# --- reading ------------------------------------------------------------------------------

def waiting_for(actor):
    """The requests `actor` may decide now (a Dean or the super admin), oldest first, of both kinds. Expires the ones past their time first."""
    expire_old()
    rows = []
    for model in KINDS.values():
        rows += [r for r in model.objects.filter(status="pending").select_related("user", "requested_by") if can_decide(actor, r)]
    return sorted(rows, key=lambda r: r.created_at)


def waiting_count(actor):
    """How many requests wait for `actor` to decide, for the badge in the sidebar. 0 for anyone who is not a Dean or super admin."""
    if actor is None or not actor.is_authenticated or not actor.has_role("dean", "super_admin"):
        return 0
    now = timezone.now()
    return sum(model.objects.filter(status="pending", expires_at__gt=now).exclude(user=actor).exclude(requested_by=actor).count()
               for model in KINDS.values())


def open_for(person, also_by=None):
    """Requests still going on about `person` (and, with `also_by`, those that person made for others), newest first, past ones left out."""
    wanted = Q(user=person)
    if also_by is not None:
        wanted |= Q(requested_by=also_by)
    rows = []
    for model in KINDS.values():
        rows += [r for r in model.objects.filter(wanted, status__in=model.open_statuses).select_related("user", "requested_by", "decided_by")
                 if not is_lapsed(r)]
    return sorted(rows, key=lambda r: r.created_at, reverse=True)


# --- telling people --------------------------------------------------------------------------

def tell(users, title, body, link="", email=True):
    """Put a notice in each person's portal inbox and, unless `email` is False, send the same words by email to the address on the account.

    A person listed twice is told once. Emails are queued in the outbox (`core.notify.notify`), so a mail server problem never
    undoes the change that caused the message.
    """
    unique = list({u.pk: u for u in users if u is not None}.values())
    notify(unique, title, body, link=link, kind="account", email=email)


def send_plain(address, subject, body, sensitive=False):
    """One plain email to one address (used for the old and the new sign-in address). Queued in the outbox: never raises.
    `sensitive=True` when the body holds a one-time link (the confirmation of a new sign-in email): the sent copy is then replaced."""
    queue_email(address, subject, body, sensitive=sensitive)


def office_line():
    """The sentence that ends every security email: who to contact."""
    return f"Office email: {settings.FCB['OFFICE_EMAIL']}"


# --- the steps both kinds share -------------------------------------------------------------------

def check_decision(actor, req, approve, note):
    """The checks before any decision, in this order: may the actor decide (PermissionDenied), is it still pending, has it expired
    (it is marked expired), and a turn-down needs a reason. Raises ValueError with the words to show. Returns nothing.

    The request is read again first, so a page that was open a while cannot approve something already dealt with.
    """
    req.refresh_from_db()
    problem = decide_problem(actor, req)
    if problem:
        raise PermissionDenied(problem)
    if req.status != "pending":
        raise ValueError("This request has already been dealt with.")
    if expire(req):
        raise ValueError("This request has expired, so it did nothing. Ask again if it is still needed.")
    if not approve and not (note or "").strip():
        raise ValueError("Say why you are turning this down, so the person knows what to do next.")


def claim(req, status, actor, note="", **extra):
    """Record the decision with one conditional UPDATE (so two deciders at once cannot both win). Raises ValueError when it was no longer pending."""
    now = timezone.now()
    changed = type(req).objects.filter(pk=req.pk, status="pending").update(
        status=status, decided_by=actor, decided_at=now, decision_note=(note or "").strip(), updated_at=now, **extra)
    if changed != 1:
        raise ValueError("This request has already been dealt with.")
    req.refresh_from_db()


def cancel(actor, req):
    """The person who asked, or the person it is about, withdraws a request that is still open. Returns the request.

    Raises PermissionDenied for anyone else and ValueError when it is already over. For an email change that was approved, this also
    makes the confirmation link stop working (the link is tied to the status). Writes an audit entry; tells the other side.
    """
    if actor is None or not actor.is_authenticated or actor.pk not in (req.requested_by_id, req.user_id):
        raise PermissionDenied("Only the person who asked, or the person it is about, can cancel this.")
    req.refresh_from_db()
    before = req.status
    if before not in req.open_statuses or type(req).objects.filter(pk=req.pk, status=before).update(status="cancelled") != 1:
        raise ValueError("This request is no longer open.")
    req.status = "cancelled"
    audit.log("update", req, summary=f"{LABELS[req.kind]} for {mask_email(req.user.email)} cancelled", actor=actor,
              changes=audit.diff({"status": before}, {"status": "cancelled"}))
    tell([u for u in (req.requested_by, req.user) if u.pk != actor.pk], f"{LABELS[req.kind]} cancelled",
         f"{actor} cancelled the request for {req.user}. Nothing was changed.", email=False)
    return req


def cancel_for_leaver(person, by=None):
    """Close every open two-step reset or email change of a person who is being offboarded, so none can be approved later. Returns how many.

    Called by `core.lifecycle.complete`. `by` is the person doing the offboarding (None for a scheduled one); each closed request writes
    an audit entry and the person who asked is told.
    """
    closed = 0
    for model in KINDS.values():
        for req in model.objects.filter(user=person, status__in=model.open_statuses).select_related("user", "requested_by"):
            before = req.status
            if model.objects.filter(pk=req.pk, status=before).update(status="cancelled", updated_at=timezone.now()) != 1:
                continue
            closed += 1
            audit.log("update", req, summary=f"{LABELS[req.kind]} for {mask_email(person.email)} cancelled: the person has left", actor=by,
                      changes=audit.diff({"status": before}, {"status": "cancelled"}))
            notify([req.requested_by], f"{LABELS[req.kind]} cancelled",
                   f"The request for {person} was closed because the person has left. Nothing was changed.", kind="account")
    return closed
