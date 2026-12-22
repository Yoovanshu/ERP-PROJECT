"""Attendance pages: the student's subjects and check-in, leave, the teacher's registers and code
screen, group reports, leave approvals and the office overview. Rules live in services.py."""
import datetime
import json

from django.contrib import messages
from django.http import HttpResponse
from django.shortcuts import get_object_or_404, redirect, render
from django.urls import reverse
from django.utils import timezone

from core import approvals, audit
from core.exports import xlsx_response
from core.permissions import is_office, portal_view, require
from modules.academics import access
from modules.academics.models import Batch, Programme, TeachingGroup, Term, current_assignments_prefetch
from modules.academics.selectors import groups_for_faculty, groups_for_student
from modules.people.models import Student
from modules.timetable.models import ClassSession
from modules.timetable.selectors import sessions_for_faculty

from . import registers, rules, services
from .forms import CodeForm, LeaveForm
from .models import AttendanceCode, LeaveRequest, RegisterReopen


def _student(request):
    student = getattr(request.user, "student", None)
    require(student is not None, "Your account is not linked to a student record yet.")
    return student


def _faculty(request):
    faculty = getattr(request.user, "faculty", None)
    require(faculty is not None, "Your account is not linked to a faculty record yet.")
    return faculty


def _photo_url(student, user):
    """The address of the student's profile photo, or "" when they have none or `user` may not open it (the page then draws initials,
    never a broken picture)."""
    try:
        from modules.profiles.selectors import photo_file
    except ImportError:
        return ""
    photo = photo_file(student)
    return reverse("core:stored_file", args=[photo.pk]) if photo and photo.can_view(user) else ""


# --- students ------------------------------------------------------------------------------

@portal_view("student")
def mine(request):
    student = _student(request)
    groups = list(groups_for_student(student))
    summary = services.student_summary(student, groups)
    return render(request, "attendance/mine.html", {"summary": summary, "trend": [v for v in services.weekly_trend(student) if v is not None], "student": student,
                                                    "code_form": CodeForm(), "leaves": LeaveRequest.objects.filter(student=student)[:3]})


@portal_view("student")
def check_in(request):
    student = _student(request)
    form = CodeForm(request.POST or None, initial={"code": request.GET.get("code", "")})
    if request.method == "POST" and form.is_valid():
        try:
            record = services.check_in(student, form.cleaned_data["code"])
            messages.success(request, f"Marked present in {record.session.group.course.title}.")
            return redirect("attendance:mine")
        except services.AttendanceProblem as exc:
            form.add_error("code", str(exc))
    return render(request, "attendance/check_in.html", {"form": form})


@portal_view("student")
def leave(request):
    student = _student(request)
    form = LeaveForm(request.POST or None, request.FILES or None, initial={"from_date": timezone.localdate(), "to_date": timezone.localdate()})
    if request.method == "POST":
        if request.POST.get("action") == "cancel":
            item = get_object_or_404(LeaveRequest, pk=request.POST.get("leave"), student=student)
            try:
                services.cancel_leave(item, request.user)
                messages.success(request, "Leave request cancelled.")
            except services.AttendanceProblem as exc:
                messages.error(request, str(exc))
            return redirect("attendance:leave")
        if form.is_valid():
            try:
                item = services.submit_leave(student, form.cleaned_data["kind"], form.cleaned_data["from_date"], form.cleaned_data["to_date"],
                                             form.cleaned_data["reason"], form.cleaned_data.get("evidence"), request.user)
                messages.success(request, f"Sent to your programme coordinator. Reference {item.ref_no}.")
                return redirect("attendance:leave")
            except services.AttendanceProblem as exc:
                form.add_error(None, str(exc))
    return render(request, "attendance/leave.html", {"form": form, "rows": LeaveRequest.objects.filter(student=student)})


# --- teachers ------------------------------------------------------------------------------

@portal_view("faculty")
def faculty(request):
    person = _faculty(request)
    today = timezone.localdate()
    todays = list(sessions_for_faculty(person, today, today))
    marked = set(ClassSession.objects.filter(pk__in=[s.pk for s in todays], attendance__isnull=False).values_list("pk", flat=True))
    groups = list(groups_for_faculty(person))
    unmarked = [s for s in services.unmarked_sessions(person) if s.date < today][:12]
    for session in unmarked:
        session.open_for_me = registers.edit_rights(request.user, session)
    return render(request, "attendance/faculty.html", {
        "today_rows": [{"session": s, "marked": s.pk in marked, "started": s.starts_at <= timezone.now(), "code_open": services.code_problem(s) is None} for s in todays],
        "unmarked": unmarked, "groups": groups, "today": today})


@portal_view("faculty")
def register(request, pk):
    session = get_object_or_404(ClassSession.objects.select_related("group__offering__course", "group__offering__programme", "venue"), pk=pk)
    require(rules.can_open_register(request.user, session), "This is not one of your classes.")
    if request.method == "POST":
        try:
            if request.POST.get("action") == "reopen":
                row = registers.reopen_register(session, request.user, request.POST.get("reason", ""))
                messages.success(request, f"Reopened. The teacher can change it until {timezone.localtime(row.expires_at):%d %b, %H:%M}.")
                return redirect("attendance:register", pk=pk)
            counts = registers.save_register(session, {key[2:]: value for key, value in request.POST.items() if key.startswith("s_")},
                                             request.user, request.POST.get("topic", ""))
            messages.success(request, "Saved: " + ", ".join(f"{n} {k.replace('_', ' ')}" for k, n in sorted(counts.items())) + ".")
            target = request.POST.get("next", "")
            return redirect(target if target.startswith("/portal/") else reverse("attendance:faculty"))
        except services.AttendanceProblem as exc:
            messages.error(request, str(exc))
    rows = registers.roster(session)
    marks = {str(s.pk): (r.status if r and r.status in services.MARKABLE else "present") for s, r in rows
             if not (r and r.status in services.LOCKED_BY_LEAVE and r.method == "leave")}
    can_edit = registers.edit_rights(request.user, session)
    reopen = registers.reopening(session)
    window_open = timezone.now() <= registers.window_ends(session)
    return render(request, "attendance/register.html", {
        "session": session, "rows": [{"student": s, "record": r, "photo": _photo_url(s, request.user),
                                      "locked": bool(r and r.status in services.LOCKED_BY_LEAVE and r.method == "leave")} for s, r in rows],
        "marks_json": json.dumps(marks), "can_edit": can_edit, "has_register": registers.has_register(session), "reopen": reopen,
        "can_reopen": rules.can_reopen(request.user, session) and session.starts_at <= timezone.now() and not window_open and reopen is None,
        "teaches": rules.teaches(request.user, session), "closes": registers.editable_until(session),
        "code_open": services.code_problem(session) is None})


@portal_view("faculty")
def code(request, pk):
    session = get_object_or_404(ClassSession.objects.select_related("group__offering__course", "venue"), pk=pk)
    require(rules.teaches(request.user, session), "Only the teacher of this class can show its code.")
    problem = services.code_problem(session)
    if problem:  # a code exists only around the class time (a closed class cannot change its register this way)
        messages.error(request, problem)
        if request.htmx:
            response = HttpResponse("")
            response["HX-Redirect"] = reverse("attendance:register", args=[pk])
            return response
        return redirect("attendance:register", pk=pk)
    # A code younger than 15 seconds is shown again; otherwise a new one (older codes stay valid a little longer for slow typers).
    item = AttendanceCode.objects.filter(session=session, expires_at__gt=timezone.now() + datetime.timedelta(seconds=45)).first()
    item = item or services.issue_code(session, request.user)
    url = request.build_absolute_uri(reverse("attendance:check_in") + f"?code={item.code}")
    import segno

    context = {"session": session, "item": item, "qr": segno.make(url, error="m").svg_data_uri(scale=6, dark="#1F1B2D", border=1),
               "checked": session.attendance.filter(method="qr").count(), "size": len(session.group.student_ids())}
    if request.htmx:
        return render(request, "attendance/partials/code_block.html", context)
    return render(request, "attendance/code.html", context)


@portal_view(("faculty", "office"))
def group(request, pk):
    item = get_object_or_404(TeachingGroup.objects.select_related("offering__course", "offering__programme"), pk=pk)
    teaches, coordinates = access.teaches_group(request.user, item), rules.coordinates_group(request.user, item)
    require(teaches or coordinates or is_office(request.user), "This is not one of your classes.")
    report, minimum = services.group_report(item)
    can_export = teaches or coordinates or access.is_office_staff(request.user)  # the Dean reads the page but does not download the named list
    if request.GET.get("export"):
        require(can_export, "You cannot download this list.")
        audit.log("export", item, summary=f"Exported attendance for {item}", actor=request.user)
        return xlsx_response(f"attendance-{item.course.code}", ["Name", "Roll number", "Class", "Attended", "Held", "Percent", "Below minimum"],
                             ([r["student"].full_name, r["student"].exam_roll_no, r["student"].class_label, r["present"], r["held"], r["pct"],
                               "Yes" if r["state"] == "short" else ""] for r in report), sheet="Attendance")
    sessions = ClassSession.objects.filter(group=item, ends_at__lt=timezone.now(), status__in=("scheduled", "conducted", "extra")).order_by("-starts_at")[:12]
    marked = set(ClassSession.objects.filter(pk__in=[s.pk for s in sessions], attendance__isnull=False).values_list("pk", flat=True))
    return render(request, "attendance/group.html", {"group": item, "report": report, "minimum": minimum, "short": sum(1 for r in report if r["state"] == "short"),
                                                     "sessions": [{"session": s, "marked": s.pk in marked} for s in sessions], "can_open": teaches or coordinates, "teaches": teaches, "can_export": can_export})


@portal_view(("faculty", "office"), roles=("programme_coordinator", "office_staff", "dean"))
def leave_approvals(request):
    rows, watching, recent = services.leave_queue(request.user)
    return render(request, "attendance/leave_approvals.html", {"rows": rows, "watching": watching, "recent": recent, "office_read": is_office(request.user)})


@portal_view(("faculty", "office"), roles=("programme_coordinator", "office_staff", "dean"))
def leave_decide(request, pk):
    item = get_object_or_404(LeaveRequest, pk=pk)
    result, error = approvals.decide_from_post(request, item)
    if error:
        messages.error(request, error)
    else:
        messages.success(request, approvals.RESULT_WORDS.get(result, "Saved"))
    if request.htmx:
        response = HttpResponse("")
        response["HX-Refresh"] = "true"
        return response
    return redirect("attendance:leave_approvals")


@portal_view("faculty", roles=("programme_coordinator",))
def programme(request):
    """The coordinator's overview: this term's classes in their programmes, with registers still missing, and the registers reopened lately."""
    term = Term.current()
    wanted = access.coordinator_programmes(request.user)
    groups = [g for g in TeachingGroup.objects.filter(offering__term=term).select_related("offering__course", "offering__programme")
              .prefetch_related(current_assignments_prefetch()).order_by("offering__course__code", "label") if access.programme_ids_of_group(g) & wanted]
    missing = {}
    for session in services.unmarked_sessions(days=14):
        missing[session.group_id] = missing.get(session.group_id, 0) + 1
    reopened = RegisterReopen.objects.filter(session__group__in=groups).select_related("session__group__offering__course", "reopened_by")[:8]
    return render(request, "attendance/programme.html", {"rows": [{"group": g, "missing": missing.get(g.pk, 0)} for g in groups], "reopened": reopened, "term": term})


# --- office -----------------------------------------------------------------------------------

@portal_view("office")
def office(request):
    term = Term.current()
    programme = Programme.objects.filter(pk=request.GET.get("programme")).first() if request.GET.get("programme") else None
    batch = Batch.objects.filter(pk=request.GET.get("batch")).first() if request.GET.get("batch") else None
    rows = services.shortages(term, programme, batch) if term else []
    if request.GET.get("export"):
        require(access.is_office_staff(request.user), "Only the office downloads the shortage list.")
        audit.log("export", summary=f"Exported {len(rows)} attendance shortages", actor=request.user)
        return xlsx_response("attendance-shortages", ["Name", "Roll number", "Class", "Course", "Title", "Attended", "Held", "Percent", "Classes needed"],
                             ([r["student"].full_name, r["student"].exam_roll_no, r["student"].class_label, r["group"].course.code, r["group"].course.title,
                               r["present"], r["held"], r["pct"], r["need"]] for r in rows), sheet="Shortages")
    by_student = {}
    for r in rows:  # rows are sorted lowest first, so each student's first row is their worst subject
        by_student.setdefault(r["student"].pk, {"student": r["student"], "worst": r["pct"], "subjects": []})["subjects"].append(r)
    people = list(by_student.values())
    return render(request, "attendance/office.html", {
        "people": people[:120], "total_people": len(people), "students_short": len(people), "subjects_short": len(rows), "term": term,
        "same_day": services.same_day_share(term) if term else None, "unmarked": services.unmarked_sessions(days=7).count(),
        "leave_waiting": LeaveRequest.objects.filter(status="pending").count(), "programmes": Programme.objects.filter(is_active=True),
        "batches": Batch.objects.filter(status="active").select_related("programme"), "programme": programme, "batch": batch,
        "policy": services.policy_for(), "can_export": access.is_office_staff(request.user)})


@portal_view("office")
def office_student(request, student_pk):
    student = get_object_or_404(Student.objects.select_related("programme", "batch", "section"), pk=student_pk)
    summary = services.student_summary(student, list(groups_for_student(student)))
    return render(request, "attendance/office_student.html", {"student": student, "summary": summary, "trend": [v for v in services.weekly_trend(student) if v is not None],
                                                              "leaves": LeaveRequest.objects.filter(student=student)})
