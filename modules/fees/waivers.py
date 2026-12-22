"""Fee waivers: office staff ask, the Dean decides, through the approval chain "fee-waiver" (one step, role dean).

While a request waits the fee record shows "waiver requested". Approved: the record becomes "waived". Not approved or sent back:
the record returns to the status it had. The person who asked can never decide (the approval engine refuses it).

Rows are never deleted: every request, decision and reason stays in `FeeWaiver` and in the audit log.
"""
from django.db import transaction
from django.urls import reverse
from django.utils import timezone

from core import approvals, audit
from core.models import ApprovalPolicy
from core.notify import notify

from . import access
from .models import FeeRecord, FeeWaiver

POLICY_KEY = "fee-waiver"
ASKABLE = ("pending", "submitted", "rejected")


class WaiverProblem(Exception):
    """A readable reason a waiver cannot be asked for or decided."""


def _tell_student(record, title, text=""):
    if record.student.user_id:
        notify([record.student.user], title, text, link=reverse("fees:mine"), kind="fees")


@transaction.atomic
def request_waiver(record, user, reason):
    """Ask the Dean to waive one student's fee.

    Inputs: the FeeRecord, the office staff member asking, and the reason in words (kept in the audit log).
    Output: the new FeeWaiver, waiting at the Dean's step; the record shows "waiver requested".
    Errors: PermissionDenied (not office staff); WaiverProblem (no reason, the fee is not open, or the chain is missing or has no step).
    The chain is never skipped: with no step set up the request is refused instead of approving itself.
    """
    access.require_write(user)
    reason = (reason or "").strip()
    if not reason:
        raise WaiverProblem("Add the reason for the waiver. The Dean reads it and it stays in the audit trail.")
    record = FeeRecord.objects.select_for_update(of=("self",)).select_related("student__user", "schedule").get(pk=record.pk)  # of=self: PostgreSQL refuses FOR UPDATE on the nullable side of a join
    if record.status not in ASKABLE:
        raise WaiverProblem("A waiver can only be asked for a fee that is still open: not paid, not waived, and with no request waiting.")
    policy = ApprovalPolicy.objects.filter(key=POLICY_KEY).first()
    if policy is None or not policy.steps.exists():
        raise WaiverProblem("The fee-waiver approval chain is not set up. The Dean can add its step in Settings, Approval chains.")
    waiver = FeeWaiver(record=record, reason=reason, requested_by=user, previous_status=record.status)
    approvals.start(waiver, policy=policy)
    waiver.save()
    record.status = "waiver_requested"
    record.save(update_fields=["status", "updated_at"])
    audit.log("create", waiver, summary=f"Fee waiver asked: {record}", actor=user,
              changes={"before": {"status": waiver.previous_status}, "after": {"status": "waiver_requested", "reason_given": True}})  # the reason stays on the waiver
    notify(approvals.approvers_for_current_step(waiver), f"Fee waiver waiting: {record.student.full_name}",
           f"{record.schedule.title}. Asked by {user.full_name}.", link=reverse("fees:waivers"), kind="fees")
    return waiver


def decide(waiver, user, decision, comment=""):
    """The Dean approves, rejects or sends back a request. Returns the engine's word ("approved", "rejected", "returned").

    Raises PermissionDenied when this person may not decide it (not the Dean, or the person who asked), WaiverProblem when a
    reject or send-back has no comment.
    """
    try:
        return approvals.decide(user, waiver, decision, comment)
    except ValueError as exc:
        raise WaiverProblem(str(exc)) from exc


def approved(waiver, actor):
    """Called by the engine when the Dean approves: the fee is waived. Writes before and after to the audit log."""
    record = waiver.record
    before = {"status": record.status}
    now = timezone.now()
    record.status, record.office_note, record.verified_by, record.verified_at = "waived", waiver.reason, actor, now
    record.save(update_fields=["status", "office_note", "verified_by", "verified_at", "updated_at"])
    waiver.status, waiver.decided_by, waiver.decided_at = "approved", actor, now
    waiver.save(update_fields=["status", "decided_by", "decided_at", "updated_at"])
    audit.log("approve", record, summary=f"Fee waived: {record}", actor=actor,
              changes={"before": before, "after": {"status": "waived", "reason_given": bool(waiver.reason), "asked_by": waiver.requested_by.full_name,
                                                   "approved_by": actor.full_name if actor else ""}})
    _tell_student(record, f"{record.schedule.title}: waived", waiver.reason)
    notify([waiver.requested_by], f"Waiver approved: {record.student.full_name}", record.schedule.title, link=reverse("fees:waivers"), kind="fees")


def closed(waiver, status, actor, comment=""):
    """Called by the engine when the Dean rejects or sends back: the fee returns to the status it had."""
    record = waiver.record
    before = {"status": record.status}
    record.status = waiver.previous_status
    record.save(update_fields=["status", "updated_at"])
    waiver.status, waiver.decided_by, waiver.decided_at, waiver.decision_note = status, actor, timezone.now(), comment
    waiver.save(update_fields=["status", "decided_by", "decided_at", "decision_note", "updated_at"])
    words = "not approved" if status == "rejected" else "sent back"
    audit.log("reject", record, summary=f"Fee waiver {words}: {record}", actor=actor,
              changes={"before": before, "after": {"status": record.status, "note_given": bool(comment)}})
    notify([waiver.requested_by], f"Waiver {words}: {record.student.full_name}", comment, link=reverse("fees:waivers"), kind="fees")


def waiting():
    """Requests waiting for a decision, oldest first."""
    return FeeWaiver.objects.filter(status="pending").select_related(
        "record__student__programme", "record__student__batch", "record__schedule__fee_head", "requested_by").order_by("created_at")


def recent(limit=15):
    """The latest decided requests, newest first."""
    return (FeeWaiver.objects.exclude(status="pending").select_related("record__student", "record__schedule", "requested_by", "decided_by")
            .order_by("-decided_at")[:limit])
