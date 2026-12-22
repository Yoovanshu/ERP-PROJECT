"""Requests about a person's own data (DPDP Act sections 11 to 14): opening one, the officer's queue, deciding, erasure, and the reminder job.

A person opens a request in My data. It gets a reference number and a date to be answered by (`RIGHTS_REQUEST_DAYS`, 30); the officer also sees the hard
limit of 90 days. Only a data protection officer takes or decides a request, never one about themselves. Erasure means ANONYMISING
(`core.personal_data.anonymise_person`): rows and history stay. Every step writes an audit entry that names the reference and the kind, never
what the person wrote, and every decision tells the person.

    open_request(user, kind, details)      a person asks; the officer is told and the person gets the reference and the date
    take(request, by)                      the officer takes it (open to in progress)
    route_correction(request, by)          send a correction to the office queue that makes it, with a link
    decide(request, by, outcome, note)     close as "completed" or "refused"; the person is told the officer's note
    approve_erasure(request, by, note)     close an erasure request by anonymising the person, then tell the Dean if restricted data or a PhD record was included
    remind_job()                           scheduled: remind the officers 7 days before a request is due

Events: "privacy.request_received" (request_id, kind), "privacy.request_decided" (request_id, status).
"""
import datetime

from django.conf import settings
from django.core.exceptions import PermissionDenied
from django.db import transaction
from django.urls import reverse
from django.utils import timezone

from core import audit, erasure_ledger, events, personal_data, roles
from core.notify import notify
from core.outbox import queue_email
from core.refs import next_ref

from . import plan
from .models import RightsRequest
from .services import OFFICER_ROLE, PrivacyProblem, require_officer

MAX_DETAILS = 2000
REMIND_DAYS = 7  # the officers are reminded this many days before the due date
NEEDS_WORDS = ("correction", "erasure", "grievance")  # kinds where the person must say what they want
FINISHED = {"completed": "Done", "refused": "Not granted"}


def open_requests():
    """Requests still waiting, soonest due date first (the officer's queue)."""
    return RightsRequest.objects.filter(status__in=("open", "in_progress")).select_related("user", "assigned_to").order_by("due_on", "received_at")


def requests_of(user):
    """A person's own requests, newest first, for the status list on My data."""
    return RightsRequest.objects.filter(user=user).order_by("-received_at")


def _officers_to_tell(request):
    return [u for u in roles.holders(OFFICER_ROLE) if u.pk != request.user_id]


def open_request(user, kind, details=""):
    """A person asks something about their own data. Returns the `RightsRequest` (status "open", with its reference and due date).

    Inputs: the person, a kind ("access", "correction", "erasure", "nomination", "grievance") and what they wrote (up to 2000 characters; required for
    a correction, an erasure and a complaint). Raises PrivacyProblem for an unknown kind, no words where words are needed, an account that is already
    anonymised, or a second open request of the same kind (the reference of the first is named). The person is told the reference and the date; every
    officer except the person is told there is a new request. Writes one audit entry (no words from the request). Publishes "privacy.request_received"."""
    if kind not in dict(RightsRequest.KINDS):
        raise PrivacyProblem("Choose what you want to ask for.")
    details = (details or "").strip()
    if len(details) > MAX_DETAILS:
        raise PrivacyProblem(f"Keep what you write under {MAX_DETAILS} characters. You can send more after the officer replies.")
    if kind in NEEDS_WORDS and not details:
        raise PrivacyProblem("Say what you want us to do, in a few words.")
    if personal_data.is_anonymised(user):
        raise PrivacyProblem("This account has already been anonymised.")
    same = RightsRequest.objects.filter(user=user, kind=kind, status__in=("open", "in_progress")).first()
    if same:
        raise PrivacyProblem(f"You already have an open request of this kind, {same.ref_no}. It is answered by {same.due_on:%d %B %Y}.")
    received = timezone.now()
    with transaction.atomic():
        row = RightsRequest.objects.create(ref_no=next_ref("RR"), user=user, kind=kind, details=details, received_at=received,
                                           due_on=timezone.localdate(received) + datetime.timedelta(days=settings.RIGHTS_REQUEST_DAYS))
        audit.log("create", row, summary=f"Rights request {row.ref_no} received", actor=user,
                  changes=audit.diff({}, {"due_on": row.due_on}))  # the kind of request is not written to the log
    notify([user], f"We have your request {row.ref_no}", f"We aim to answer by {row.due_on:%d %B %Y}. You can follow it in My data.",
           link=reverse("privacy:my_data"), kind="privacy")
    officers = _officers_to_tell(row)
    if officers:
        notify(officers, f"New request {row.ref_no}: {row.get_kind_display()}", f"Due {row.due_on:%d %B %Y}.",
               link=reverse("privacy:request_detail", args=[row.pk]), kind="privacy")
    else:  # nobody can answer it yet: the Dean is asked to name an officer
        notify(roles.holders("dean"), f"A request about personal data needs an officer ({row.ref_no})",
               "No data protection officer can take it. Give the role in Settings, People and roles.", link=reverse("core:settings_people"), kind="privacy")
    events.publish("privacy.request_received", request_id=str(row.pk), kind=kind)
    return row


def _check_can_act(request, by):
    """The officer may act on an open request that is not about themselves. Raises PermissionDenied or PrivacyProblem with a plain reason."""
    require_officer(by)
    if request.user_id == by.pk:
        raise PermissionDenied("This request is about you. Another data protection officer handles it; ask the Dean to name one.")
    if not request.is_open:
        raise PrivacyProblem("This request is already closed.")


@transaction.atomic
def take(request, by):
    """The officer takes a request: status "in progress", assigned to them. Returns the request. Safe to repeat. Audited."""
    _check_can_act(request, by)
    if request.assigned_to_id == by.pk and request.status == "in_progress":
        return request
    before = {"status": request.status, "assigned": bool(request.assigned_to_id)}
    request.status, request.assigned_to = "in_progress", by
    request.save(update_fields=["status", "assigned_to", "updated_at"])
    audit.log("update", request, summary=f"Rights request {request.ref_no} taken", actor=by, changes=audit.diff(before, {"status": "in_progress", "assigned": True}))
    return request


def route_target(user):
    """Where a correction for this person is made: (address, plain name of the queue) in the office, or None when the officer must decide it alone."""
    if getattr(user, "student", None) is not None:
        return reverse("people:student_detail", args=[user.student.pk]), "the student record (and the profile, if the answer is in it)"
    if getattr(user, "faculty", None) is not None:
        return reverse("people:faculty"), "the faculty and staff list"
    return None


@transaction.atomic
def route_correction(request, by):
    """Send a correction request to the office, which makes the change on the record it already looks after, with a link to it. Returns the request.

    Office staff are told what was asked (the person's own words, up to 500 characters) because they cannot make the change otherwise. The officer then
    closes the request with `decide` once the change is done. Raises PrivacyProblem for any other kind of request, or when this person has no record the
    office keeps. Audited (no words from the request)."""
    _check_can_act(request, by)
    if request.kind != "correction":
        raise PrivacyProblem("Only a correction is sent to the office.")
    target = route_target(request.user)
    if target is None:
        raise PrivacyProblem("This person has no student or faculty record for the office to correct. Decide it yourself and write the reply.")
    address, name = target
    notify(roles.holders("office_staff"), f"Correction asked for ({request.ref_no})",
           f"The person asks: {request.details[:500]} Open {name}, make the change, then tell the data protection officer.", link=address, kind="privacy")
    request.status, request.assigned_to, request.routed_at = "in_progress", by, timezone.now()
    request.save(update_fields=["status", "assigned_to", "routed_at", "updated_at"])
    audit.log("update", request, summary=f"Rights request {request.ref_no} sent to the office to correct", actor=by)
    return request


def _tell_person(request, text):
    notify([request.user], f"Your request {request.ref_no}: {FINISHED[request.status].lower()}", text, link=reverse("privacy:my_data"), kind="privacy")


def _close(request, by, outcome, note):
    before = request.status
    request.status, request.decided_by, request.decided_at, request.decision_note = outcome, by, timezone.now(), note
    request.save(update_fields=["status", "decided_by", "decided_at", "decision_note", "updated_at"])
    audit.log("approve" if outcome == "completed" else "reject", request, summary=f"Rights request {request.ref_no} {FINISHED[outcome].lower()}", actor=by,
              changes=audit.diff({"status": before}, {"status": outcome}))
    events.publish("privacy.request_decided", request_id=str(request.pk), status=outcome)


def _clean_note(note):
    note = (note or "").strip()
    if not note:
        raise PrivacyProblem("Write the reply to the person. It is shown to them, and it is kept with the request.")
    if len(note) > MAX_DETAILS:
        raise PrivacyProblem(f"Keep the reply under {MAX_DETAILS} characters.")
    return note


@transaction.atomic
def decide(request, by, outcome, note):
    """Close a request. `outcome` is "completed" or "refused"; `note` is the reply to the person (required, shown to them, kept with the request).

    Only an officer, never on a request about themselves (PermissionDenied). An erasure is closed with `approve_erasure` when it is granted (PrivacyProblem
    here). The person is told. Writes one audit entry (the reference and the outcome, not the note). Publishes "privacy.request_decided"."""
    _check_can_act(request, by)
    if outcome not in FINISHED:
        raise PrivacyProblem("Choose whether the request is done or not granted.")
    if request.kind == "erasure" and outcome == "completed":
        raise PrivacyProblem("Use Approve erasure to grant an erasure request. It anonymises the person.")
    note = _clean_note(note)
    _close(request, by, outcome, note)
    _tell_person(request, note)
    return request


@transaction.atomic
def approve_erasure(request, by, note):
    """Grant an erasure request: anonymise the person (`core.personal_data.anonymise_person`; rows and history stay) and close the request. Returns the summary.

    The officer reads `plan.erasure_plan(request.user)` first. The reason written to the audit log is only the reference number, never a detail. The person
    is told by email at the address they have now (the portal account is switched off by anonymising). If restricted answers or a PhD record were
    included, the Dean is told, with no name. Raises PermissionDenied (not an officer, or their own request) and PrivacyProblem (not an erasure request, no
    reply, or a refusal from the anonymiser, for example the last active super admin). A failure changes nothing."""
    _check_can_act(request, by)
    if request.kind != "erasure":
        raise PrivacyProblem("This is not an erasure request.")
    note = _clean_note(note)
    person = request.user
    address, big = person.email, plan.erasure_plan(person)
    try:
        summary = personal_data.anonymise_person(person, f"Rights request {request.ref_no}", by, reason_code="rights_request")
    except (ValueError, erasure_ledger.LedgerUnavailable) as problem:
        raise PrivacyProblem(str(problem)) from problem
    request.refresh_from_db()  # the anonymiser scrubbed the words the person wrote; closing writes only the decision columns
    _close(request, by, "completed", note)
    body = f"{note}\n\nYour request {request.ref_no} is done. Your sign-in account is now switched off."
    transaction.on_commit(lambda: queue_email(address, f"Your request {request.ref_no}: done", body, user=person))
    if big["restricted"] or big["phd"]:
        notify(roles.holders("dean"), f"Personal data anonymised ({request.ref_no})",
               "The data protection officer anonymised a person's data, including " + ("restricted answers" if big["restricted"] else "a PhD record")
               + ". No name is shown here. The reference is in the audit log.", link=reverse("core:settings_audit"), kind="privacy")
    return summary


def remind_job(today=None):
    """Scheduled job: remind the officers of each open request that is due within 7 days (or overdue) and has not been reminded yet.

    Reminds the officer who took the request, or every officer when nobody has (never the person the request is about). Each request is reminded once.
    Returns a short text for the job log."""
    today = today or timezone.localdate()
    due = open_requests().filter(reminded_at__isnull=True, due_on__lte=today + datetime.timedelta(days=REMIND_DAYS))
    sent = 0
    for request in due:
        who = [request.assigned_to] if request.assigned_to_id and request.assigned_to.is_active else _officers_to_tell(request)
        late = request.due_on < today
        notify([u for u in who if u.pk != request.user_id], f"Request {request.ref_no} is {'overdue' if late else 'due soon'}",
               f"Due {request.due_on:%d %B %Y}. The hard limit is {request.hard_limit_on:%d %B %Y}.",
               link=reverse("privacy:request_detail", args=[request.pk]), kind="privacy")
        RightsRequest.objects.filter(pk=request.pk).update(reminded_at=timezone.now())
        sent += 1
    return f"{sent} reminder(s) sent" if sent else "no request is due soon"
