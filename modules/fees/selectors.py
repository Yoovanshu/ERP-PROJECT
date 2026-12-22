"""Read-only fee and exam form queries for pages, dashboards and other modules (analytics).
Keep these names stable."""
from collections import Counter, defaultdict
from decimal import Decimal

from django.db.models import Count, Q, Sum
from django.utils import timezone

from .models import ExamSession, FeeRecord, FeeSchedule

BUCKETS = ["verified", "waived", "submitted", "pending", "overdue", "rejected", "waiver_requested"]


def counts(records):
    """Counter by display state (overdue split out of pending)."""
    today = timezone.localdate()
    tally = Counter()
    for status, due_on in records.values_list("status", "schedule__due_on"):
        tally["overdue" if status in ("pending", "rejected") and due_on < today else status] += 1
    return tally


def schedule_summary(schedule, tally=None, collected=None):
    """Counts, amounts and bar widths for one schedule. A list of schedules passes `tally` and `collected` it worked out for all of them at once
    (`term_overview`); one schedule on its own asks the database itself."""
    if tally is None:
        tally = counts(schedule.records.all())
    total = sum(tally.values()) or 0
    paid = tally["verified"] + tally["waived"]
    if collected is None:
        collected = schedule.records.filter(status="verified").aggregate(s=Sum("amount_paid"))["s"] or Decimal(0)
    return {
        "schedule": schedule, "total": total, "paid": paid, "submitted": tally["submitted"],
        "pending": tally["pending"] + tally["rejected"] + tally["waiver_requested"], "overdue": tally["overdue"], "waived": tally["waived"],
        "waiver_requested": tally["waiver_requested"],
        "pct": round(paid * 100 / total) if total else 0, "collected": collected,
        "bars": [(k, round(v * 100 / total, 1)) for k, v in (("verified", tally["verified"] + tally["waived"]), ("submitted", tally["submitted"]),
                                                          ("pending", tally["pending"] + tally["rejected"] + tally["waiver_requested"]), ("overdue", tally["overdue"])) if v and total],
    }


def term_overview(term):
    """Every schedule of the term with its numbers, in four queries however many schedules there are (not two for each schedule)."""
    schedules = list(FeeSchedule.objects.filter(term=term).select_related("fee_head", "programme", "batch", "term"))
    records = FeeRecord.objects.filter(schedule__term=term)
    today = timezone.localdate()
    per_schedule = defaultdict(Counter)
    for schedule_id, status, due_on, n in records.values_list("schedule_id", "status", "schedule__due_on").annotate(n=Count("id")):
        per_schedule[schedule_id]["overdue" if status in ("pending", "rejected") and due_on < today else status] += n
    money = dict(records.filter(status="verified").values_list("schedule_id").annotate(s=Sum("amount_paid")))
    rows = [schedule_summary(s, per_schedule[s.pk], money.get(s.pk) or Decimal(0)) for s in schedules]
    tally = sum(per_schedule.values(), Counter())
    total = sum(tally.values())
    return {
        "rows": rows, "proofs": tally["submitted"], "overdue_students": records.filter(
            status__in=("pending", "rejected"), schedule__due_on__lt=timezone.localdate()).values("student").distinct().count(),
        "collected": sum((r["collected"] for r in rows), Decimal(0)),
        "pct": round((tally["verified"] + tally["waived"]) * 100 / total) if total else 0,
        "demo": any(s.is_demo for s in schedules),
    }


def student_fees(student):
    return FeeRecord.objects.filter(student=student).select_related("schedule__fee_head", "schedule__term", "receipt").order_by("-schedule__due_on")


def session_summary(session):
    agg = session.registrations.aggregate(total=Count("id"), forms=Count("id", filter=Q(form_submitted=True)),
                                          cards=Count("id", filter=Q(admit_card_received=True)))
    total = agg["total"] or 0
    return {"session": session, **agg, "forms_pct": round(agg["forms"] * 100 / total) if total else 0,
            "cards_pct": round(agg["cards"] * 100 / total) if total else 0}


def open_sessions():
    return [session_summary(s) for s in ExamSession.objects.filter(is_open=True).select_related("term")]
