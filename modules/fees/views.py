"""Fees and exam forms: the student's page, the office overview, proofs to check, schedules,
one student's fees, and the exam form tracker. Rules live in services.py."""
from django.contrib import messages
from django.core.paginator import Paginator
from django.db.models import Q
from django.shortcuts import get_object_or_404, redirect, render
from django.urls import reverse
from django.utils import timezone

from core import audit
from core.exports import xlsx_response
from core.permissions import portal_view, require
from modules.academics.models import Batch, Term
from modules.people.models import Student

from . import access, selectors, services, waivers
from .forms import ExamSessionForm, PaymentForm, ScheduleForm
from .models import ExamRegistration, ExamSession, FeeRecord, FeeSchedule


def _student(request):
    student = getattr(request.user, "student", None)
    require(student is not None, "Your account is not linked to a student record yet.")
    return student


def _back(request, fallback):
    target = request.POST.get("next") or request.GET.get("next") or ""
    return redirect(target if target.startswith("/portal/") else fallback)


# --- students ----------------------------------------------------------------------------

@portal_view("student")
def mine(request, bad_pk=None, bad_form=None):
    student = _student(request)
    records = list(selectors.student_fees(student))
    open_rows = [r for r in records if r.is_open]
    for r in open_rows:  # each open fee carries its own "I have paid" form (ids kept unique per card)
        if bad_form is not None and r.pk == bad_pk:
            bad_form.auto_id = f"fee-{r.pk}-%s"
            r.pay_form = bad_form
        else:
            r.pay_form = PaymentForm(initial={"amount": r.schedule.amount, "paid_on": timezone.localdate()}, auto_id=f"fee-{r.pk}-%s")
    registrations = (ExamRegistration.objects.filter(student=student, session__is_open=True)
                     .select_related("session__term").order_by("session__form_due_on"))
    return render(request, "fees/mine.html", {
        "records": records, "student": student, "bad_pk": bad_pk, "bad_form": bad_form, "today": timezone.localdate(),
        "due_total": sum(r.schedule.amount for r in open_rows), "next_due": min((r.schedule.due_on for r in open_rows), default=None),
        "waiting": sum(1 for r in records if r.status == "submitted"),
        "paid_total": sum(r.amount_paid or 0 for r in records if r.status == "verified"),
        "demo": any(r.schedule.is_demo for r in records),
        "exams": [{"reg": g, "fee": services.exam_fee_status(student, g.session.term)} for g in registrations],
    })


@portal_view("student")
def pay(request, pk):
    student = _student(request)
    record = get_object_or_404(FeeRecord.objects.select_related("schedule"), pk=pk, student=student)
    if request.method != "POST":
        return redirect("fees:mine")
    form = PaymentForm(request.POST, request.FILES)
    if form.is_valid():
        try:
            services.record_payment(record, form.cleaned_data["amount"], form.cleaned_data["paid_on"], form.cleaned_data["txn_ref"],
                                    form.cleaned_data.get("receipt"), request.user)
            messages.success(request, "Sent to the office for checking.")
            return redirect(reverse("fees:mine") + f"#fee-{record.pk}")
        except services.FeeProblem as exc:
            form.add_error(None, str(exc))
    return mine(request, bad_pk=record.pk, bad_form=form)


@portal_view("student")
def exam_flag(request, pk):
    student = _student(request)
    reg = get_object_or_404(ExamRegistration.objects.select_related("session__term"), pk=pk, student=student)
    if request.method == "POST":
        services.set_exam_flag(reg, request.POST.get("flag"), request.POST.get("value") == "1", request.user)
    if request.htmx:
        return render(request, "fees/partials/exam_card.html", {"item": {"reg": reg, "fee": services.exam_fee_status(student, reg.session.term)}})
    return redirect("fees:mine")


# --- office ------------------------------------------------------------------------------

@portal_view("office")
def office(request):
    terms = Term.objects.select_related("academic_year")
    term = terms.filter(pk=request.GET.get("term")).first() or Term.current()
    if request.method == "POST" and request.POST.get("action") == "remind":
        access.require_write(request.user)
        schedule = get_object_or_404(FeeSchedule, pk=request.POST.get("schedule"))
        try:
            messages.success(request, f"Reminder sent to {services.remind(schedule, request.user)} students.")
        except services.FeeProblem as exc:
            messages.error(request, str(exc))
        return redirect(reverse("fees:office") + (f"?term={term.pk}" if term else ""))
    return render(request, "fees/office.html", {"term": term, "terms": terms, "overview": selectors.term_overview(term) if term else None,
                                                "sessions": selectors.open_sessions(), "can_write": access.can_write(request.user),
                                                "waiting_waivers": waivers.waiting().count()})


STATUS_FILTERS = [("", "Everyone"), ("verified", "Paid"), ("submitted", "Waiting for check"), ("pending", "Not paid"),
                  ("overdue", "Overdue"), ("rejected", "Proof not accepted"), ("waived", "Waived")]


def _filter_records(rows, status, q):
    today = timezone.localdate()
    if status == "overdue":
        rows = rows.filter(status__in=("pending", "rejected"), schedule__due_on__lt=today)
    elif status == "pending":
        rows = rows.filter(status="pending")
    elif status:
        rows = rows.filter(status=status)
    if q:
        rows = rows.filter(Q(student__full_name__icontains=q) | Q(txn_ref__icontains=q) | Q(student__exam_roll_no__icontains=q))
    return rows


@portal_view("office")
def schedule_detail(request, pk):
    schedule = get_object_or_404(FeeSchedule.objects.select_related("fee_head", "programme", "batch", "term"), pk=pk)
    status, q = request.GET.get("status", ""), request.GET.get("q", "").strip()
    rows = _filter_records(schedule.records.select_related("student__programme", "student__batch__programme", "student__section", "receipt"), status, q)
    rows = rows.order_by("student__full_name")
    if request.GET.get("export"):
        audit.log("export", schedule, summary=f"Exported fee records for {schedule}", actor=request.user)
        header = ["Name", "Exam roll", "DU enrolment", "Programme", "Batch", "Section", "Amount due", "Amount paid", "Paid on",
                  "Transaction reference", "Status", "Office note"]
        return xlsx_response(f"fees-{schedule.programme.code}", header, (
            [r.student.full_name, r.student.exam_roll_no, r.student.du_enrolment_no, r.student.programme.short_name, r.student.batch.label,
             r.student.section.label if r.student.section else "", schedule.amount, r.amount_paid, r.paid_on, r.txn_ref,
             "Overdue" if r.is_overdue else r.get_status_display(), r.office_note] for r in rows), sheet="Fees")
    page = Paginator(rows, 50).get_page(request.GET.get("page"))
    return render(request, "fees/schedule.html", {"schedule": schedule, "summary": selectors.schedule_summary(schedule), "page": page,
                                                  "status": status, "q": q, "filters": STATUS_FILTERS, "today": timezone.localdate(),
                                                  "can_write": access.can_write(request.user)})


@portal_view("office")
def schedule_form(request, pk=None):
    access.require_write(request.user)
    schedule = get_object_or_404(FeeSchedule, pk=pk) if pk else None
    before = services.schedule_snapshot(schedule) if schedule else None  # taken before the form changes the row
    initial = {"term": Term.current()} if not schedule else None
    form = ScheduleForm(request.POST or None, instance=schedule, initial=initial)
    if request.method == "POST" and form.is_valid():
        saved = form.save()
        services.audit_schedule(saved, before, request.user)
        if schedule is None:
            count = services.publish(saved, request.user)
            messages.success(request, f"{saved.title} published to {count} students.")
        else:
            added = services.publish(saved, request.user, notify_students=False)
            messages.success(request, "Saved." + (f" {added} new students added." if added else ""))
        return redirect("fees:schedule", pk=saved.pk)
    return render(request, "fees/schedule_form.html", {"form": form, "schedule": schedule,
                                                       "batches": Batch.objects.filter(status="active").select_related("programme")})


@portal_view("office")
def proofs(request):
    rows = FeeRecord.objects.filter(status="submitted").select_related("student__programme", "student__batch__programme", "schedule__fee_head",
                                                                      "schedule__term", "receipt").order_by("submitted_at")
    if request.method == "POST" and request.POST.get("action") == "verify_selected":
        access.require_write(request.user)
        chosen = list(rows.filter(pk__in=request.POST.getlist("records")))
        done = services.verify_many(chosen, request.user)
        messages.success(request, f"{done} payment{'s' if done != 1 else ''} marked as paid.")
        if len(chosen) > done:
            skipped = len(chosen) - done
            messages.error(request, f"{skipped} {'had' if skipped != 1 else 'has'} no receipt, so {'were' if skipped != 1 else 'was'} left for you to check one by one with a reason.")
        return redirect("fees:proofs")
    return render(request, "fees/proofs.html", {"rows": rows, "today": timezone.localdate(), "can_write": access.can_write(request.user)})


@portal_view("office")
def decide(request, pk):
    record = get_object_or_404(FeeRecord.objects.select_related("schedule__fee_head", "schedule__term", "student__programme",
                                                                "student__batch", "receipt"), pk=pk)
    if request.method == "POST":
        access.require_write(request.user)
        action, note = request.POST.get("action"), request.POST.get("note", "")
        try:
            if action == "verify":
                services.verify(record, request.user, note)
            elif action == "reject":
                services.reject(record, request.user, note)
            elif action == "waive":
                waivers.request_waiver(record, request.user, note)
                messages.success(request, "Waiver asked. The Dean will decide.")
            record.refresh_from_db()
        except (services.FeeProblem, waivers.WaiverProblem) as exc:
            messages.error(request, str(exc))
    if request.htmx:
        return render(request, "fees/partials/record_row.html", {"r": record, "mode": request.POST.get("mode", "schedule"),
                                                                 "today": timezone.localdate(), "flash": True,
                                                                 "can_write": access.can_write(request.user)})
    return _back(request, reverse("fees:schedule", args=[record.schedule_id]))


@portal_view("office")
def student(request, student_pk):
    person = get_object_or_404(Student.objects.select_related("programme", "batch", "section"), pk=student_pk)
    return render(request, "fees/student.html", {"person": person, "records": selectors.student_fees(person), "today": timezone.localdate(),
                                                 "registrations": ExamRegistration.objects.filter(student=person).select_related("session__term"),
                                                 "can_write": access.can_write(request.user)})


# --- exam forms (office) -----------------------------------------------------------------

@portal_view("office")
def exams(request):
    sessions = ExamSession.objects.select_related("term").order_by("-is_open", "-term__starts_on")
    session = sessions.filter(pk=request.GET.get("session")).first() or sessions.first()
    if session is None:
        return render(request, "fees/exams.html", {"sessions": [], "session": None, "can_write": access.can_write(request.user)})
    if request.method == "POST" and request.POST.get("action") == "remind":
        access.require_write(request.user)
        messages.success(request, f"Reminder sent to {services.remind_exam_forms(session, request.user)} students.")
        return redirect(reverse("fees:exams") + f"?session={session.pk}")
    rows = session.registrations.select_related("student__programme", "student__batch__programme", "student__section")
    batch, show, q = request.GET.get("batch", ""), request.GET.get("show", ""), request.GET.get("q", "").strip()
    if batch:
        rows = rows.filter(student__batch_id=batch)
    if show == "no_form":
        rows = rows.filter(form_submitted=False)
    elif show == "no_card":
        rows = rows.filter(admit_card_received=False)
    if q:
        rows = rows.filter(Q(student__full_name__icontains=q) | Q(student__exam_roll_no__icontains=q))
    if request.GET.get("export"):
        audit.log("export", session, summary=f"Exported exam form tracker for {session}", actor=request.user)
        header = ["Name", "Exam roll", "DU enrolment", "Programme", "Batch", "Section", "Form submitted", "Admit card", "Exam fee"]
        return xlsx_response("exam-forms", header, ([r.student.full_name, r.student.exam_roll_no, r.student.du_enrolment_no,
                                                     r.student.programme.short_name, r.student.batch.label, r.student.section.label if r.student.section else "",
                                                     "Yes" if r.form_submitted else "No", "Yes" if r.admit_card_received else "No",
                                                     services.exam_fee_status(r.student, session.term) or "None set"] for r in rows), sheet="Exam forms")
    page = Paginator(rows, 60).get_page(request.GET.get("page"))
    batches = Batch.objects.filter(students__exam_registrations__session=session).distinct().select_related("programme")
    return render(request, "fees/exams.html", {"sessions": sessions, "session": session, "summary": selectors.session_summary(session),
                                               "page": page, "batches": batches, "batch": batch, "show": show, "q": q,
                                               "can_write": access.can_write(request.user)})


@portal_view("office")
def session_form(request, pk=None):
    access.require_write(request.user)
    session = get_object_or_404(ExamSession, pk=pk) if pk else None
    form = ExamSessionForm(request.POST or None, instance=session, initial=None if session else {"term": Term.current()})
    if request.method == "POST" and form.is_valid():
        saved = form.save()
        added = services.open_session(saved, request.user) if saved.is_open else 0
        messages.success(request, f"{saved.label} saved." + (f" {added} students added to the tracker." if added else ""))
        return redirect(reverse("fees:exams") + f"?session={saved.pk}")
    return render(request, "fees/session_form.html", {"form": form, "session": session})


@portal_view("office")
def exam_toggle(request, pk):
    access.require_write(request.user)
    reg = get_object_or_404(ExamRegistration.objects.select_related("student__programme", "student__batch__programme", "session"), pk=pk)
    if request.method == "POST":
        services.set_exam_flag(reg, request.POST.get("flag"), request.POST.get("value") == "1", request.user)
    if request.htmx:
        return render(request, "fees/partials/exam_row.html", {"r": reg, "can_write": True})
    return redirect(reverse("fees:exams") + f"?session={reg.session_id}")
