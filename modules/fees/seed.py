"""Fee heads (reference), and demo schedules with placeholder amounts for the current term.

Every demo schedule is flagged `is_demo`, and the pages say so, until the office enters the
published fee structure. Payment details and receipts are fictional.
"""
import datetime
import io
import random
from decimal import Decimal

from django.core.files.uploadedfile import SimpleUploadedFile
from django.utils import timezone

from core.models import StoredFile

from . import services
from .models import ExamRegistration, ExamSession, FeeHead, FeeRecord, FeeSchedule

HEADS = [("Programme fee", "programme"), ("Examination fee", "examination"), ("Hostel fee", "hostel"), ("Other charges", "other")]
# Placeholder amounts per semester (not the published structure).
DEMO_AMOUNTS = {"mba-ba": 50000, "mba-ib": 50000, "mba-hrd": 50000, "mcom": 10000, "phd": 7500}
EXAM_FEE = 1500
ROMAN = {1: "I", 2: "II", 3: "III", 4: "IV"}


def seed_policy():
    """The approval chain for fee waivers: one step, the Dean. Never overwrites a step the Dean already edited.

    The data migration `fees.0004` makes the same chain on every database. This function is for tests, and for a database where the
    Role rows were added after the migration ran (`seed_reference` calls it, so it is safe in production). Returns True if it made a step.
    """
    from core.models import ApprovalPolicy, ApprovalStep

    policy, _ = ApprovalPolicy.objects.get_or_create(
        key="fee-waiver", defaults={"name": "Fee waiver", "description": "Office staff ask; the Dean decides whether a student's fee is waived."})
    if policy.steps.exists():
        return False
    ApprovalStep.objects.create(policy=policy, order=1, label="Dean", role_id="dean", scope="any")
    return True


def seed_reference():
    made = 0
    for order, (name, kind) in enumerate(HEADS):
        _, created = FeeHead.objects.get_or_create(name=name, defaults={"kind": kind, "order": order})
        made += created
    chain = seed_policy()
    return f"{made} fee heads" + (", the fee-waiver chain" if chain else "") if made or chain else None


def _receipt(student, amount, rng):
    """A plain image standing in for a scanned University receipt."""
    from PIL import Image, ImageDraw, ImageFont

    image = Image.new("RGB", (620, 380), (255, 255, 255))
    draw = ImageDraw.Draw(image)
    try:
        big, small = ImageFont.load_default(size=26), ImageFont.load_default(size=18)
    except TypeError:
        big = small = ImageFont.load_default()
    draw.rectangle([0, 0, 620, 60], fill=(31, 27, 45))
    draw.text((24, 16), "Payment receipt (demo)", fill=(255, 255, 255), font=big)
    lines = [f"Name: {student.full_name}", f"Programme: {student.programme.short_name} {student.batch.label}",
             f"Amount: Rs {amount:,.0f}", f"Reference: DU{rng.randint(10**9, 10**10 - 1)}", "Status: SUCCESS"]
    for i, line in enumerate(lines):
        draw.text((24, 90 + i * 48), line, fill=(31, 27, 45), font=small)
    buffer = io.BytesIO()
    image.save(buffer, "PNG")
    return StoredFile.from_upload(SimpleUploadedFile(f"receipt-{student.pk}.png", buffer.getvalue(), content_type="image/png"), owner=student.user)


def _settle(record, rng, status, when, receipt=False, amount=None):
    record.status = status
    if status in ("submitted", "verified", "rejected"):
        record.amount_paid = amount if amount is not None else record.schedule.amount
        record.paid_on = when
        record.txn_ref = f"DU{rng.randint(10**9, 10**10 - 1)}"
        record.submitted_at = timezone.make_aware(datetime.datetime.combine(when, datetime.time(rng.randint(9, 21), rng.randint(0, 59))))
        if receipt and record.student.user_id:
            record.receipt = _receipt(record.student, record.amount_paid, rng)
    if status == "rejected":
        record.office_note = "The reference number does not match the University statement. Check it and send again."
    if status == "waived":
        record.office_note = "Fee concession approved by the committee."
    record.save()


def seed_demo(ctx):
    seed_reference()
    if FeeSchedule.objects.exists():
        return "Fee schedules already present"
    from modules.academics.models import Batch, Programme, Term

    term = ctx.get("term") or Term.current()
    office = ctx["users"]["office"]
    personas = ctx.get("persona_students", {})
    rng = random.Random(1922)
    heads = {h.kind: h for h in FeeHead.objects.all()}
    year = term.starts_on.year
    schedules = []
    for batch in Batch.objects.filter(status="active").select_related("programme"):
        code = batch.programme.code
        if code == "phd":
            continue
        semester = batch.current_semester(term.starts_on + datetime.timedelta(days=30))
        due = datetime.date(year, 8, 5) if batch.intake_year == year else datetime.date(year, 8, 20)
        schedules.append(FeeSchedule.objects.create(
            fee_head=heads["programme"], label=f"Semester {ROMAN.get(semester, semester)} fee", programme=batch.programme, batch=batch,
            term=term, amount=Decimal(DEMO_AMOUNTS[code]), due_on=due, is_demo=True, note="Placeholder amount for the demo."))
    phd = Programme.objects.filter(code="phd").first()
    if phd:
        schedules.append(FeeSchedule.objects.create(fee_head=heads["programme"], label="Semester fee, odd semester", programme=phd, term=term,
                                                    amount=Decimal(DEMO_AMOUNTS["phd"]), due_on=datetime.date(year, 8, 31), is_demo=True))
    session_label = f"November-December {year}"
    for programme in Programme.objects.exclude(code="phd"):
        schedules.append(FeeSchedule.objects.create(
            fee_head=heads["examination"], label=f"Examination fee, {session_label}", programme=programme, term=term,
            amount=Decimal(EXAM_FEE), due_on=timezone.localdate() + datetime.timedelta(days=21), is_demo=True))
    for schedule in schedules:
        services.publish(schedule, office, notify_students=False)

    aarav, sana, rohan = personas.get("student"), personas.get("mcom"), personas.get("phd")
    persona_ids = {p.pk for p in (aarav, sana, rohan) if p}
    receipts = 0
    for record in FeeRecord.objects.select_related("schedule__fee_head", "student__programme", "student__batch", "student__user"):
        schedule = record.schedule
        before = schedule.due_on - datetime.timedelta(days=rng.randint(1, 20))
        if record.student_id in persona_ids:
            if record.student_id == (rohan.pk if rohan else None):
                _settle(record, rng, "submitted", before, receipt=True)
            elif schedule.fee_head.kind == "programme":
                _settle(record, rng, "verified", before)
            continue  # exam fee stays unpaid so the demo shows the "I have paid" step
        roll = rng.random()
        if schedule.fee_head.kind == "programme":
            status = "verified" if roll < 0.87 else "submitted" if roll < 0.92 else "pending" if roll < 0.97 else "rejected" if roll < 0.99 else "waived"
        else:
            status = "verified" if roll < 0.35 else "submitted" if roll < 0.5 else "pending"
            before = timezone.localdate() - datetime.timedelta(days=rng.randint(0, 6))
        wants_receipt = status == "submitted" and receipts < 14
        receipts += wants_receipt
        _settle(record, rng, status, before, receipt=wants_receipt)
    odd = FeeRecord.objects.filter(status="submitted", schedule__fee_head__kind="examination").order_by("submitted_at").first()
    if odd:  # one payment that does not match the fee, so the flag shows in the demo
        FeeRecord.objects.filter(pk=odd.pk).update(amount_paid=Decimal(1000))
    FeeRecord.objects.filter(status__in=("verified", "waived")).update(verified_by=office, verified_at=timezone.now() - datetime.timedelta(days=5))
    for schedule in schedules:
        FeeSchedule.objects.filter(pk=schedule.pk).update(published_at=timezone.now() - datetime.timedelta(days=45))

    session = ExamSession.objects.create(term=term, label=session_label, form_due_on=timezone.localdate() + datetime.timedelta(days=17))
    session.programmes.set(Programme.objects.exclude(code="phd"))
    services.open_session(session, office)
    rows = list(ExamRegistration.objects.filter(session=session).exclude(student_id__in=persona_ids))
    for reg in rows:
        if rng.random() < 0.42:
            reg.form_submitted = True
            reg.form_submitted_at = timezone.now() - datetime.timedelta(days=rng.randint(0, 9), hours=rng.randint(0, 12))
    ExamRegistration.objects.bulk_update(rows, ["form_submitted", "form_submitted_at"])
    return f"{len(schedules)} demo fee schedules, {FeeRecord.objects.count()} records, exam session {session_label}"
