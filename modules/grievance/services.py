"""Grievance and research ethics rules.

Grievances get a ticket number and an access code, so anyone can follow one without an account.
Who handles what (docs/security/permission-matrix.md):
- the grievance committee reads and answers every grievance, conduct complaints included;
- the Dean reads every grievance, and takes one up only when it is overdue and has been escalated to them;
- office staff read general grievances (never conduct complaints) and route them to a committee member, nothing more;
- nobody else, the super admin included. Only people whose role holds today count (`core.roles`), for access and for messages.
Anonymous grievances keep the person out of every page, message and audit entry, and a NEW anonymous grievance does not even store the
account that sent it: the person follows it with the ticket number and access code. Overdue tickets go to the Dean once.

Ethics applications: the ethics committee reviews (takes up, sends back for changes); the Dean decides (clears or does not clear),
after the committee has taken it up. Nobody reviews or decides an application of their own, or of a scholar they supervise.
Clearance publishes "ethics.cleared"; the Service Desk then issues a numbered letter with a QR code to student applicants.

Events: "grievance.submitted" (grievance_id, category), "grievance.resolved" (grievance_id),
"ethics.submitted" (application_id), "ethics.cleared" (application_id, applicant_user_id, ref_no,
title, decided_by_id).
"""
import datetime
import secrets

from django.conf import settings
from django.contrib.auth.hashers import check_password, make_password
from django.core.exceptions import PermissionDenied
from django.db import transaction
from django.urls import reverse
from django.utils import timezone

from core import audit, events, roles
from core.models import StoredFile
from core.notify import notify
from core.outbox import queue_email
from core.refs import next_ref

from .access import (HANDLERS, REVIEWERS, SENSITIVE_HANDLERS, can_act, can_decide, can_read_notes, can_review, can_route, can_see,  # noqa: F401
                     can_see_application, committee_members, handlers_for, is_handler, is_reviewer, reviewers, visible_to, _conflicted)
from .models import EthicsApplication, Grievance, GrievanceMessage

RESPONSE_DAYS = 7  # working days the committee aims to answer in
# 32 letters and digits, with no look-alikes (no I, O, 0 or 1). Ten of them are 50 bits: too many to guess even if every try were free.
CODE_ALPHABET = "ABCDEFGHJKLMNPQRSTUVWXYZ23456789"
CODE_LENGTH = 10


class GrievanceProblem(Exception):
    """A readable reason a grievance or ethics action cannot go ahead."""


def working_days_after(start, days):
    day, added = start, 0
    while added < days:
        day += datetime.timedelta(days=1)
        if day.isoweekday() < 6:
            added += 1
    return day


def new_access_code():
    """A fresh access code: ten characters from a 32-letter alphabet (50 bits of chance). Older six-character codes still work."""
    return "".join(secrets.choice(CODE_ALPHABET) for _ in range(CODE_LENGTH))


def normal_code(code):
    """A typed code as it is compared: no spaces or dashes, capitals ("abc12-def34" and "ABC12DEF34" are the same code)."""
    return "".join((code or "").split()).replace("-", "").upper()


def hash_code(code):
    """The access code as it is stored: a salted PBKDF2 hash made by Django's password hasher, the same kind that protects passwords.

    Why not a keyed HMAC of SECRET_KEY: that would be faster, but changing SECRET_KEY (which the incident plan may require) would silently lock every
    person out of their open ticket, and an anonymous person has no other way back in. A salted hash does not depend on any key, and a copy of the database
    shows nothing that can be typed on the tracking page. The code is shown to the person once, when they submit (`submit` sets `plain_access_code`)."""
    return make_password(normal_code(code))


def code_matches(code, stored):
    """True when the typed `code` is the one whose hash is `stored`. An empty or unreadable stored value never matches."""
    code = normal_code(code)
    return bool(code and stored and "$" in stored and check_password(code, stored))


def _email_person(grievance, title, text):
    """People without an account hear about replies by email, if they gave one. The email never
    carries the access code: they type it on the tracking page."""
    if grievance.submitted_by_id or not grievance.contact_email:
        return
    link = settings.SITE_URL + reverse("grievance:track") + f"?ticket={grievance.ticket_no}"
    # match_user is off: a person who wrote anonymously must not be tied to an account by the address they gave
    queue_email(grievance.contact_email, title, f"{text}\n\nRead it and reply here (you need your access code): {link}", match_user=False)


# --- grievances -----------------------------------------------------------------------------------

@transaction.atomic
def submit(category, subject, description, user=None, name="", email="", anonymous=False, upload=None):
    """Open a ticket. Returns the grievance. The access code is stored only as a hash; the plain code is on the returned object as `plain_access_code`
    (not saved anywhere) so the view can show it once to the person.
    Publishes "grievance.submitted"."""
    if category not in dict(Grievance.CATEGORIES):
        raise GrievanceProblem("Choose what the grievance is about.")
    if not subject.strip() or len(description.strip()) < 20:
        raise GrievanceProblem("Tell us what happened in a few sentences, so the committee can act on it.")
    signed_in = user is not None and user.is_authenticated
    plain = new_access_code()
    item = Grievance(ticket_no=next_ref("GR"), access_code=hash_code(plain), category=category, subject=subject.strip()[:160],
                     description=description.strip(), is_anonymous=anonymous, due_on=working_days_after(timezone.localdate(), RESPONSE_DAYS))
    item.plain_access_code = plain  # not a column: it exists only on this object, for the receipt page
    if signed_in:
        # A new anonymous grievance does not store the account at all: the person follows it with the ticket number and access code.
        item.submitted_by = None if anonymous else user
        item.name = "" if anonymous else (name or user.full_name)
        item.contact_email = "" if anonymous else (email or user.email)
    else:
        item.name, item.contact_email = ("", "") if anonymous else (name.strip(), email.strip())
    if upload:
        # An anonymous grievance's attachment has no owner, so nothing on the file points back to the person. The committee opens it through
        # the grievance rule (grievance/handlers.py), which does not need an owner.
        item.attachment = StoredFile.from_upload(upload, owner=user if signed_in and not anonymous else None, restricted=True)
    item.save()
    audit.log("create", item, summary=f"Grievance {item.ticket_no} received",
              actor=user if signed_in and not anonymous else None, anonymous=anonymous or not signed_in)
    notify(handlers_for(category), f"New grievance {item.ticket_no}", item.get_category_display(),
           link=reverse("grievance:ticket", args=[item.pk]), kind="grievance")
    events.publish("grievance.submitted", grievance_id=str(item.id), category=category)
    return item


def find(ticket_no, code):
    """A ticket for public tracking, or None. Both the number and the code must match (capitals and spaces do not matter)."""
    ticket_no = (ticket_no or "").strip()
    if not ticket_no or not normal_code(code):
        return None
    item = Grievance.objects.filter(ticket_no__iexact=ticket_no).first()
    return item if item is not None and code_matches(code, item.access_code) else None


def reply(grievance, body, user=None, internal=False):
    """Add to the conversation. `user` is None for someone following a ticket without an account.
    Committee replies reach the person; the person's messages reach the committee. Internal notes
    stay with the committee. On an anonymous ticket the person's messages carry no name."""
    body = (body or "").strip()
    if not body:
        raise GrievanceProblem("Write a message first.")
    if grievance.status == "closed":
        raise GrievanceProblem("This grievance is closed. Raise a new one if something is still wrong.")
    signed_in = user is not None and user.is_authenticated
    if signed_in and user.id != grievance.submitted_by_id and not can_act(user, grievance):
        raise PermissionDenied("Only the grievance committee answers a grievance.")
    from_committee = signed_in and can_act(user, grievance)
    author = user if from_committee or (signed_in and not grievance.is_anonymous) else None
    message = GrievanceMessage.objects.create(grievance=grievance, author=author, body=body, internal=bool(internal and from_committee))
    if from_committee and not message.internal:
        if grievance.status == "open":
            grievance.status = "in_progress"
            grievance.save(update_fields=["status", "updated_at"])
        if grievance.submitted_by_id:
            notify([grievance.submitted_by], f"Reply on {grievance.ticket_no}", body[:140], link=reverse("grievance:ticket", args=[grievance.pk]),
                   kind="grievance")
        _email_person(grievance, f"Reply on your grievance {grievance.ticket_no}", body[:600])
    elif not from_committee:
        notify(handlers_for(grievance.category), f"New message on {grievance.ticket_no}", body[:140],
               link=reverse("grievance:ticket", args=[grievance.pk]), kind="grievance")
    return message


def assign(grievance, user):
    """A committee member (or the Dean, once it is escalated) takes the ticket on. Raises PermissionDenied for anyone else."""
    if not can_act(user, grievance):
        raise PermissionDenied("Only the grievance committee takes a grievance on.")
    before = {"assigned_to": grievance.assigned_to.full_name if grievance.assigned_to_id else "", "status": grievance.status}
    grievance.assigned_to = user
    if grievance.status == "open":
        grievance.status = "in_progress"
    grievance.save(update_fields=["assigned_to", "status", "updated_at"])
    audit.log("update", grievance, summary=f"{grievance.ticket_no} taken by {user.full_name}", actor=user,
              changes={"before": before, "after": {"assigned_to": user.full_name, "status": grievance.status}})


def route(grievance, assignee, by):
    """Office staff (or the committee) hand a ticket to one committee member, who is told. Raises PermissionDenied when `by` may not
    route it (a conduct complaint is never routed by office staff), GrievanceProblem when `assignee` does not hold the committee role today."""
    if not can_route(by, grievance):
        raise PermissionDenied("You cannot route this grievance.")
    if assignee is None or assignee.pk not in {m.pk for m in committee_members()}:
        raise GrievanceProblem("Choose a current member of the grievance committee.")
    before = {"assigned_to": grievance.assigned_to.full_name if grievance.assigned_to_id else ""}
    grievance.assigned_to = assignee
    grievance.save(update_fields=["assigned_to", "updated_at"])
    audit.log("update", grievance, summary=f"{grievance.ticket_no} routed to {assignee.full_name}", actor=by,
              changes={"before": before, "after": {"assigned_to": assignee.full_name}})
    notify([assignee], f"Grievance {grievance.ticket_no} routed to you", grievance.get_category_display(),
           link=reverse("grievance:ticket", args=[grievance.pk]), kind="grievance")


@transaction.atomic
def resolve(grievance, user, resolution):
    """Record what was done. The person can still reopen it if it is not fixed. Publishes "grievance.resolved"."""
    if not can_act(user, grievance):
        raise PermissionDenied("Only the grievance committee resolves a grievance.")
    resolution = (resolution or "").strip()
    if not resolution:
        raise GrievanceProblem("Write what was done, in words the person will understand.")
    if grievance.status == "closed":
        raise GrievanceProblem("This grievance is already closed.")
    grievance.status = "resolved"
    grievance.resolution = resolution
    grievance.resolved_at = timezone.now()
    grievance.save(update_fields=["status", "resolution", "resolved_at", "updated_at"])
    audit.log("update", grievance, summary=f"{grievance.ticket_no} resolved", actor=user)
    if grievance.submitted_by_id:
        notify([grievance.submitted_by], f"{grievance.ticket_no} resolved", resolution[:140], link=reverse("grievance:ticket", args=[grievance.pk]),
               kind="grievance")
    _email_person(grievance, f"Your grievance {grievance.ticket_no} is resolved", resolution[:600])
    events.publish("grievance.resolved", grievance_id=str(grievance.id))
    return grievance


def reopen(grievance, body, user=None):
    """The person says it is not fixed. Back to the committee, with their reason as a message."""
    if grievance.status != "resolved":
        raise GrievanceProblem("Only a resolved grievance can be reopened.")
    if not (body or "").strip():
        raise GrievanceProblem("Tell the committee what is still wrong.")
    grievance.status = "in_progress"
    grievance.resolved_at = None
    grievance.due_on = working_days_after(timezone.localdate(), RESPONSE_DAYS)
    grievance.escalated_at = None
    grievance.save(update_fields=["status", "resolved_at", "due_on", "escalated_at", "updated_at"])
    audit.log("update", grievance, summary=f"{grievance.ticket_no} reopened", actor=None if grievance.is_anonymous else user,
              anonymous=grievance.is_anonymous)
    return reply(grievance, body, user)


def close(grievance, user=None):
    """Close a resolved grievance: the committee, or the person who raised it. Raises PermissionDenied for anyone else."""
    if user is not None and grievance.submitted_by_id != user.id and not can_act(user, grievance):
        raise PermissionDenied("Only the grievance committee, or the person who raised it, closes a grievance.")
    grievance.status = "closed"
    grievance.save(update_fields=["status", "updated_at"])
    audit.log("update", grievance, summary=f"{grievance.ticket_no} closed", actor=user)


def escalate_overdue():
    """Scheduled job: tell the Dean about each overdue ticket, once."""
    rows = Grievance.objects.filter(status__in=("open", "in_progress"), due_on__lt=timezone.localdate(), escalated_at__isnull=True)
    deans = roles.holders("dean")
    count = 0
    for item in rows:
        notify(deans, f"Overdue grievance {item.ticket_no}", f"{item.get_category_display()}, due {item.due_on:%d %b}",
               link=reverse("grievance:ticket", args=[item.pk]), kind="grievance")
        item.escalated_at = timezone.now()
        item.save(update_fields=["escalated_at", "updated_at"])
        count += 1
    return count


def progress(grievance):
    """Where a grievance is, top to bottom, for the tracking and ticket pages."""
    from core.templatetags.core_tags import fulldate

    order = ["open", "in_progress", "resolved", "closed"]
    reached = order.index(grievance.status) if grievance.status in order else 0
    rows = [
        ("Received", f"On {fulldate(grievance.created_at)}"),
        ("Being looked into", f"An answer is due by {fulldate(grievance.due_on)}" if grievance.is_open and grievance.due_on else "The committee took it up"),
        ("Resolved", f"On {fulldate(grievance.resolved_at)}" if grievance.resolved_at else "You will see what was done"),
        ("Closed", "Nothing more to do" if grievance.status == "closed" else "After you confirm, or when the committee closes it"),
    ]
    result = []
    for index, (label, meta) in enumerate(rows):
        if index == 0 or index < max(reached, 1) or (index == reached and grievance.status in ("resolved", "closed")):
            state = "done"
        elif index == max(reached, 1):
            state = "current"
        else:
            state = "todo"
        result.append({"label": label, "meta": meta, "state": state})
    return result


def queue_stats(rows):
    """Numbers for the committee's queue and dashboard card. `rows` is already limited to what they see."""
    today = timezone.localdate()
    open_rows = rows.filter(status__in=("open", "in_progress"))
    since = timezone.now() - datetime.timedelta(days=90)
    done = [(g.resolved_at - g.created_at).days for g in rows.filter(resolved_at__gte=since).only("created_at", "resolved_at")]
    return {
        "open": open_rows.count(),
        "new": rows.filter(status="open").count(),
        "overdue": open_rows.filter(due_on__lt=today).count(),
        "week": rows.filter(created_at__gte=timezone.now() - datetime.timedelta(days=7)).count(),
        "resolved_90": len(done),
        "avg_days": round(sum(done) / len(done), 1) if done else None,
    }


# --- research ethics ------------------------------------------------------------------------------

@transaction.atomic
def apply_for_ethics(user, title, summary, human, data_collection, supervisor=None, uploads=()):
    """Send a research ethics application to the committee. Publishes "ethics.submitted"."""
    if not title.strip() or len(summary.strip()) < 40:
        raise GrievanceProblem("Describe the study in a few sentences: its aim, its method and who takes part.")
    app = EthicsApplication.objects.create(ref_no=next_ref("ETH"), applicant=user, supervisor=supervisor, title=title.strip(),
                                           summary=summary.strip(), involves_human_participants=human, data_collection=data_collection.strip())
    for upload in uploads:
        if upload:
            app.documents.add(StoredFile.from_upload(upload, owner=user, restricted=True))
    audit.log("create", app, summary=f"Ethics application {app.ref_no}", actor=user)
    notify(reviewers(), f"Ethics application {app.ref_no}", title[:120], link=reverse("grievance:ethics_detail", args=[app.pk]), kind="ethics")
    if supervisor and supervisor.user_id:
        notify([supervisor.user], f"{user.full_name} applied for ethics clearance", title[:120],
               link=reverse("grievance:ethics_detail", args=[app.pk]), kind="ethics")
    events.publish("ethics.submitted", application_id=str(app.id))
    return app


@transaction.atomic
def resubmit(app, user, summary, data_collection, uploads=()):
    """After the committee sent it back: the applicant changes it and sends it again."""
    if app.status != "returned":
        raise GrievanceProblem("Only an application sent back for changes can be sent again.")
    app.summary, app.data_collection, app.status = summary.strip(), data_collection.strip(), "submitted"
    app.save(update_fields=["summary", "data_collection", "status", "updated_at"])
    for upload in uploads:
        if upload:
            app.documents.add(StoredFile.from_upload(upload, owner=user, restricted=True))
    audit.log("update", app, summary=f"Ethics {app.ref_no} sent again after changes", actor=user)
    notify(reviewers(), f"Ethics {app.ref_no} sent again", "The applicant made the changes you asked for.",
           link=reverse("grievance:ethics_detail", args=[app.pk]), kind="ethics")
    return app


@transaction.atomic
def decide_ethics(app, user, decision, note=""):
    """decision: "in_review", "approved", "returned" or "rejected". Returning or rejecting needs a note.

    Who: the ethics committee takes an application up ("in_review") and may send it back ("returned"); the Dean may also send it back
    and alone clears ("approved") or refuses ("rejected"), after the committee has taken it up. Nobody decides an application of
    their own or of a scholar they supervise. Raises PermissionDenied for the wrong person, GrievanceProblem for the wrong state.
    Clearance publishes "ethics.cleared" (the Service Desk issues the letter to students).
    """
    words = {"approved": "cleared", "returned": "sent back for changes", "rejected": "not cleared", "in_review": "taken up for review"}
    if decision not in words:
        raise GrievanceProblem("Unknown decision.")
    if app.status in ("approved", "rejected"):
        raise GrievanceProblem("This application is already decided.")
    allowed = {"in_review": can_review(user, app), "returned": can_review(user, app) or can_decide(user, app),
               "approved": can_decide(user, app), "rejected": can_decide(user, app)}[decision]
    if not allowed:
        raise PermissionDenied("The ethics committee reviews an application; the Dean decides it.")
    if decision in ("approved", "rejected") and app.status != "in_review":
        raise GrievanceProblem("The ethics committee must take the application up for review before it is decided.")
    note = (note or "").strip()
    if decision in ("returned", "rejected") and not note:
        raise GrievanceProblem("Tell the applicant what to change, or why it was not cleared.")
    app.status = decision
    if decision != "in_review":
        app.decision_note, app.decided_by, app.decided_at = note, user, timezone.now()
    app.save(update_fields=["status", "decision_note", "decided_by", "decided_at", "updated_at"])
    audit.log("approve" if decision == "approved" else "update", app, summary=f"Ethics {app.ref_no}: {words[decision]}", actor=user)
    notify([app.applicant], f"Ethics application {words[decision]}", note[:140] or app.title[:140],
           link=reverse("grievance:ethics_detail", args=[app.pk]), kind="ethics")
    if decision == "in_review":  # the Dean decides once the committee has read it
        notify([dean for dean in roles.holders("dean") if not _conflicted(dean, app)], f"Ethics application {app.ref_no} is under review",
               "The committee is reading it. You decide it afterwards.", link=reverse("grievance:ethics_detail", args=[app.pk]), kind="ethics")
    if decision == "approved":
        events.publish("ethics.cleared", application_id=str(app.id), applicant_user_id=app.applicant_id, ref_no=app.ref_no,
                       title=app.title, decided_by_id=user.id if user else None)
    return app
