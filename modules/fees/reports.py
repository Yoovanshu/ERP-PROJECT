"""What Fees adds to Reports: proofs to check, overdue students, and a fee status table."""
from django.urls import reverse
from django.utils import timezone

from core.modules import Kpi, Report


def _term():
    from modules.academics.models import Term

    return Term.current()


def kpis(request):
    from .selectors import term_overview

    term = _term()
    if term is None:
        return []
    o = term_overview(term)
    url = reverse("fees:office")
    return [
        Kpi("Fees", "Proofs to check", o["proofs"], "Payment proofs waiting", "sky", url, order=20, alert=True),
        Kpi("Fees", "Students overdue", o["overdue_students"], "Past a due date", "alert" if o["overdue_students"] else "neem", url, order=21, alert=True),
        Kpi("Fees", "Paid this term", f"{o['pct']}%", "Records paid or waived", "neem", url, order=22),
    ]


def _status_rows(request):
    from .models import FeeRecord

    today = timezone.localdate()
    rows = (FeeRecord.objects.filter(schedule__term=_term()).select_related("student__programme", "student__batch__programme", "schedule__fee_head")
            .order_by("student__programme__order", "student__full_name"))
    out = []
    for r in rows:
        state = r.get_status_display()
        if r.status in ("pending", "rejected") and r.schedule.due_on < today:
            state = "Overdue"
        out.append([r.student.full_name, r.student.programme.short_name, r.student.batch.label, r.schedule.label or r.schedule.fee_head.name,
                    r.schedule.amount, r.schedule.due_on, state, r.amount_paid, r.paid_on, r.txn_ref])
    return out


def reports():
    return [Report("fee-status", "Fee status this term", "Every student's fee records for the current term, overdue marked.",
                   ("Student", "Programme", "Batch", "Fee", "Amount", "Due on", "Status", "Paid", "Paid on", "Transaction"), _status_rows, "Fees")]


def programme_facts(programme):
    from .models import FeeRecord

    today = timezone.localdate()
    n = (FeeRecord.objects.filter(schedule__term=_term(), student__programme=programme, status__in=("pending", "rejected"),
                                  schedule__due_on__lt=today).values("student").distinct().count())
    return [{"label": "Fees overdue", "value": n, "display": str(n), "tone": "alert" if n else "neem"}]
