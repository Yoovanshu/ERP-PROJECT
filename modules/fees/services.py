"""Fee and exam form rules. The University collects the money; this module records who paid,
checks proofs, reminds the rest and tracks exam forms and admit cards.

Events: "fee.submitted" (record_id), "fee.verified" (record_id, student_id), "fee.rejected" (record_id).
"""
import datetime
from decimal import Decimal

from django.db import transaction
from django.urls import reverse
from django.utils import timezone

from core import audit, events, roles
from core.models import StoredFile, User
from core.notify import notify
from modules.people.models import Student

from . import access
from .models import ExamRegistration, ExamSession, FeeRecord, FeeSchedule

REMIND_GAP = datetime.timedelta(hours=20)


class FeeProblem(Exception):
    """A readable reason an action cannot go ahead."""


def office_users():
    """Active office staff right now (a role that has ended is not included)."""
    return roles.holders("office_staff")


SCHEDULE_FIELDS = ("fee_head", "label", "programme", "batch", "term", "amount", "due_on", "payment_url", "note", "is_demo")


def schedule_snapshot(schedule):
    """The values of a fee schedule as plain text, for the before and after of an audit entry. Take it BEFORE a form changes the row."""
    values = {}
    for name in SCHEDULE_FIELDS:
        value = getattr(schedule, name, None) if schedule is not None and schedule.pk else None
        if isinstance(value, Decimal):
            value = format(value, ".2f")  # 50000 and 50000.00 are the same amount
        values[name] = "" if value is None else (value.isoformat() if hasattr(value, "isoformat") else str(value))
    return values


def audit_schedule(schedule, before, user):
    """Record a created or edited fee schedule with its before and after values (before is None for a new one). Office staff only."""
    access.require_write(user)
    after = schedule_snapshot(schedule)
    if before is None:
        audit.log("create", schedule, summary=f"Fee schedule created: {schedule}", actor=user, changes={"before": {}, "after": after})
        return
    changed = {k: v for k, v in after.items() if before.get(k) != v}
    audit.log("update", schedule, summary=f"Fee schedule changed: {schedule}", actor=user,
              changes={"before": {k: before.get(k) for k in changed}, "after": changed})


# --- schedules ---------------------------------------------------------------------------

def students_for(schedule):
    rows = Student.objects.filter(status="active", programme=schedule.programme)
    return rows.filter(batch=schedule.batch) if schedule.batch_id else rows


@transaction.atomic
def publish(schedule, user=None, notify_students=True):
    """Create a record for every student the schedule covers (new students too, if run again).
    Returns the number of records created. A person who publishes (`user`) must be office staff; a seed or job passes None."""
    if user is not None:
        access.require_write(user)
    existing = set(schedule.records.values_list("student_id", flat=True))
    new = [FeeRecord(student=s, schedule=schedule) for s in students_for(schedule) if s.pk not in existing]
    FeeRecord.objects.bulk_create(new)
    if schedule.published_at is None:
        schedule.published_at = timezone.now()
        schedule.save(update_fields=["published_at", "updated_at"])
    audit.log("publish", schedule, summary=f"Fee schedule published: {schedule} ({len(new)} students)", actor=user)
    if notify_students and new:
        users = User.objects.filter(student__in=[r.student_id for r in new])
        notify(users, f"{schedule.title}: due {schedule.due_on:%d %B %Y}", "See the amount and where to pay.", link=reverse("fees:mine"), kind="fees")
    return len(new)


def remind(schedule, user=None):
    """Notify everyone who has not paid. Refuses a second reminder within 20 hours. Office staff only."""
    if user is not None:
        access.require_write(user)
    if schedule.last_reminded_at and timezone.now() - schedule.last_reminded_at < REMIND_GAP:
        raise FeeProblem("A reminder already went out today.")
    open_records = schedule.records.filter(status__in=("pending", "rejected")).select_related("student__user")
    users = [r.student.user for r in open_records if r.student.user_id]
    late = schedule.is_past_due
    notify(users, f"Reminder: {schedule.title} {'is overdue' if late else 'is due ' + schedule.due_on.strftime('%d %B')}",
           "Pay on the University portal, then add the payment details in the portal.", link=reverse("fees:mine"), kind="fees")
    schedule.last_reminded_at = timezone.now()
    schedule.save(update_fields=["last_reminded_at", "updated_at"])
    audit.log("update", schedule, summary=f"Reminder sent to {len(users)} students for {schedule}", actor=user)
    return len(users)


# --- payments ------------------------------------------------------------------------------

@transaction.atomic
def record_payment(record, amount, paid_on, txn_ref, upload=None, user=None):
    """The student says they paid. Needs a transaction reference; a receipt is optional but helps.
    Publishes "fee.submitted"."""
    if record.status not in ("pending", "rejected"):
        raise FeeProblem("This fee is already recorded.")
    if paid_on > timezone.localdate():
        raise FeeProblem("The payment date cannot be in the future.")
    record.amount_paid = amount
    record.paid_on = paid_on
    record.txn_ref = txn_ref.strip()
    if upload:
        record.receipt = StoredFile.from_upload(upload, owner=user)
    record.status = "submitted"
    record.submitted_at = timezone.now()
    record.office_note = ""
    record.save()
    audit.log("update", record, summary=f"Payment details sent for {record.schedule}", actor=user)
    events.publish("fee.submitted", record_id=str(record.id))
    return record


def _tell(record, title, text=""):
    if record.student.user_id:
        notify([record.student.user], title, text, link=reverse("fees:mine"), kind="fees")


@transaction.atomic
def verify(record, user, reason=""):
    """Mark a fee as paid. Publishes "fee.verified".

    Inputs: the record, the office staff member, and a written `reason`.
    A record is marked paid only with an uploaded proof (the receipt the student sent) or a written reason, for example "Seen on the
    University statement". The audit log records what the proof was and that a reason was given, never the words (they stay on the record, where anonymising scrubs them).
    Errors: PermissionDenied (not office staff); FeeProblem (no proof and no reason, or the fee is already settled or has a waiver
    request waiting).
    """
    access.require_write(user)
    if record.status not in ("pending", "submitted", "rejected"):
        raise FeeProblem("This fee is already paid or waived, or has a waiver request waiting for the Dean.")
    reason = (reason or "").strip()
    if not record.receipt_id and not reason:
        raise FeeProblem("There is no receipt on this record. Write why it can be marked paid, for example that you saw the University statement.")
    before = {"status": record.status, "amount_paid": "" if record.amount_paid is None else str(record.amount_paid)}
    if record.amount_paid is None:
        record.amount_paid = record.schedule.amount
    record.status = "verified"
    record.verified_by = user
    record.verified_at = timezone.now()
    record.office_note = f"Marked paid without a receipt: {reason}" if not record.receipt_id else reason
    record.save(update_fields=["status", "amount_paid", "verified_by", "verified_at", "office_note", "updated_at"])
    proof = "receipt uploaded by the student" if record.receipt_id else "written reason"
    audit.log("approve", record, summary=f"Fee verified: {record} ({proof})", actor=user,
              changes={"before": before, "after": {"status": "verified", "amount_paid": str(record.amount_paid), "proof": proof, "reason_given": bool(reason)}})
    _tell(record, f"{record.schedule.title}: payment confirmed")
    events.publish("fee.verified", record_id=str(record.id), student_id=str(record.student_id))
    return record


def verify_many(records, user):
    """Mark many records paid in one go, but only those that have an uploaded proof and are waiting for a check.

    A record without a receipt is skipped (it needs a written reason, one at a time). Returns the number marked paid.
    Raises PermissionDenied unless the person is office staff.
    """
    access.require_write(user)
    done = 0
    for record in records:
        if record.status == "submitted" and record.receipt_id:
            verify(record, user)
            done += 1
    return done


@transaction.atomic
def reject(record, user, note):
    """The proof does not match. The student sees the note and can send details again. Office staff only."""
    access.require_write(user)
    if not note.strip():
        raise FeeProblem("Tell the student what is wrong with the proof.")
    if record.status != "submitted":
        raise FeeProblem("Only a payment waiting for a check can be sent back.")
    before = {"status": record.status}
    record.status = "rejected"
    record.office_note = note.strip()
    record.verified_by = user
    record.verified_at = timezone.now()
    record.save(update_fields=["status", "office_note", "verified_by", "verified_at", "updated_at"])
    audit.log("reject", record, summary=f"Fee proof not accepted: {record}", actor=user,
              changes={"before": before, "after": {"status": "rejected", "note_given": True}})
    _tell(record, f"{record.schedule.title}: proof not accepted", record.office_note)
    events.publish("fee.rejected", record_id=str(record.id))
    return record


# --- exam forms ------------------------------------------------------------------------

@transaction.atomic
def open_session(session, user=None):
    """Create a registration row for every active student the session covers. Returns how many were added. Office staff only."""
    if user is not None:
        access.require_write(user)
    rows = Student.objects.filter(status="active", batch__status="active")
    programmes = list(session.programmes.all())
    if programmes:
        rows = rows.filter(programme__in=programmes)
    have = set(session.registrations.values_list("student_id", flat=True))
    new = [ExamRegistration(session=session, student=s) for s in rows if s.pk not in have]
    ExamRegistration.objects.bulk_create(new)
    audit.log("publish", session, summary=f"Exam session opened: {session} ({len(new)} students)", actor=user)
    if new:
        users = User.objects.filter(student__in=[r.student_id for r in new])
        due = f" by {session.form_due_on:%d %B}" if session.form_due_on else ""
        notify(users, f"Exam forms: {session.label}", f"Fill the examination form on the University portal{due}, then tick it off here.",
               link=reverse("fees:mine"), kind="fees")
    return len(new)


def set_exam_flag(registration, flag, value, user):
    """flag: "form_submitted" or "admit_card_received"."""
    if flag not in ("form_submitted", "admit_card_received"):
        raise FeeProblem("Unknown item.")
    setattr(registration, flag, bool(value))
    if flag == "form_submitted":
        registration.form_submitted_at = timezone.now() if value else None
    registration.updated_by = user
    registration.save()
    audit.log("update", registration, summary=f"{flag.replace('_', ' ').capitalize()}: {'yes' if value else 'no'} for {registration.student}", actor=user)
    return registration


def remind_exam_forms(session, user=None):
    """Remind every student whose exam form is not ticked. Office staff only."""
    if user is not None:
        access.require_write(user)
    rows = session.registrations.filter(form_submitted=False).select_related("student__user")
    users = [r.student.user for r in rows if r.student.user_id]
    notify(users, f"Exam form reminder: {session.label}", "Fill the form on the University portal, then tick it off in the portal.",
           link=reverse("fees:mine"), kind="fees")
    audit.log("update", session, summary=f"Exam form reminder to {len(users)} students", actor=user)
    return len(users)


def exam_fee_status(student, term):
    """"verified", "submitted", "pending", "overdue", "waived" or "" when no exam fee is set for the term."""
    record = FeeRecord.objects.filter(student=student, schedule__term=term, schedule__fee_head__kind="examination").select_related("schedule").first()
    return record.state if record else ""


def open_sessions_for(student):
    return ExamSession.objects.filter(is_open=True, registrations__student=student).distinct()


def schedule_choices_for_office():
    return FeeSchedule.objects.select_related("fee_head", "programme", "batch", "term")
